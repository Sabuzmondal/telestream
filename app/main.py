from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import BASE_DIR, settings
from .database import Database
from .telegram_service import TelegramService
from .tmdb import TMDBClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("telestream")

STATIC_DIR = BASE_DIR / "static"
THUMBS_DIR = settings.db_path.parent / "thumbs"
AUTH_COOKIE = "telestream_session"

db = Database(settings.db_path)
tmdb = TMDBClient(settings.tmdb_api_key)
telegram = TelegramService(settings, db, tmdb)


# ---------------------------------------------------------------------------
# Security helpers (optional ACCESS_PIN + signed tokens for VLC/M3U links)
# ---------------------------------------------------------------------------


def _sign(payload: str) -> str:
    return hmac.new(
        settings.stream_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def make_session_token() -> str:
    payload = "telestream-auth-v1"
    return f"{payload}.{_sign(payload)}"


def make_stream_token(item_id: int) -> str:
    payload = f"stream:{item_id}"
    return _sign(payload)[:32]


def make_playlist_token() -> str:
    return _sign("playlist:m3u")[:32]


def is_cookie_valid(request: Request) -> bool:
    if not settings.auth_required:
        return True
    expected = make_session_token()
    cookie_tok = request.cookies.get(AUTH_COOKIE, "")
    if cookie_tok and hmac.compare_digest(cookie_tok, expected):
        return True
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer_tok = auth_header[7:].strip()
        if bearer_tok and hmac.compare_digest(bearer_tok, expected):
            return True
    return False


def require_auth(request: Request) -> None:
    if not is_cookie_valid(request):
        raise HTTPException(status_code=401, detail="Authentication required.")


def require_stream_auth(item_id: int, request: Request, token: Optional[str] = Query(None)) -> None:
    if not settings.auth_required:
        return
    if is_cookie_valid(request):
        return
    if token and hmac.compare_digest(token, make_stream_token(item_id)):
        return
    raise HTTPException(status_code=401, detail="Invalid or missing stream token.")


def get_base_url(request: Request) -> str:
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    forwarded_host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    if forwarded_proto or forwarded_host:
        scheme = forwarded_proto or request.url.scheme
        host = forwarded_host or request.headers.get("host") or request.url.netloc
        return f"{scheme}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def attach_stream_urls(item: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    out = dict(item)
    rel = f"/api/stream/{item['id']}"
    aac_rel = f"/api/stream/{item['id']}/aac"
    thumb_rel: Optional[str] = None
    if not item.get("is_demo") and item.get("has_thumb"):
        thumb_rel = f"/api/thumb/{item['id']}"
    if settings.auth_required:
        tok = make_stream_token(int(item["id"]))
        rel = f"{rel}?token={tok}"
        aac_rel = f"{aac_rel}?token={tok}"
        if thumb_rel:
            thumb_rel = f"{thumb_rel}?token={tok}"
    out["stream_path"] = rel
    out["aac_stream_path"] = aac_rel
    out["stream_url"] = f"{base_url.rstrip('/')}{rel}"
    out["thumb_path"] = thumb_rel
    return out


# ---------------------------------------------------------------------------
# HTTP Range parsing
# ---------------------------------------------------------------------------

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def parse_range_header(range_header: Optional[str], file_size: int) -> Tuple[int, int, bool]:
    """Return (start, end, is_partial). Raises HTTPException(416) on invalid range."""
    if not range_header or file_size <= 0:
        return 0, max(0, file_size - 1), False

    match = RANGE_RE.match(range_header.strip())
    if not match:
        raise HTTPException(
            status_code=416,
            detail="Malformed Range header.",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    start_s, end_s = match.groups()
    if start_s == "" and end_s == "":
        raise HTTPException(
            status_code=416,
            detail="Empty Range header.",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    if start_s == "":
        # Suffix range: bytes=-N
        suffix = int(end_s)
        if suffix <= 0:
            raise HTTPException(
                status_code=416,
                detail="Invalid suffix range.",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_s)
        # Always honor full open-ended range so TV browsers don't treat a capped chunk as movie EOF
        end = int(end_s) if end_s else file_size - 1

    if start >= file_size or start < 0 or end < start:
        raise HTTPException(
            status_code=416,
            detail="Requested range not satisfiable.",
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    end = min(end, file_size - 1)
    return start, end, True


def safe_content_disposition(file_name: str) -> str:
    clean = re.sub(r"[\r\n\"]+", "_", file_name or "video.mp4")
    ascii_fallback = clean.encode("ascii", "ignore").decode("ascii") or "video.mp4"
    utf8_quoted = quote(clean, safe="")
    return f"inline; filename=\"{ascii_fallback}\"; filename*=UTF-8''{utf8_quoted}"


# ---------------------------------------------------------------------------
# FastAPI Lifecycle
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.demo_mode and not settings.has_telegram_credentials:
        db.seed_demo_items()
    await telegram.start()
    sync_task: Optional[asyncio.Task[Any]] = None
    if settings.auto_sync_on_start and telegram.connected and telegram.can_sync_history:
        logger.info("AUTO_SYNC_ON_START enabled; syncing up to %d messages in background.", settings.auto_sync_limit)
        sync_task = asyncio.create_task(
            telegram.sync_history(limit=settings.auto_sync_limit, full_rescan=False)
        )
    yield
    if sync_task and not sync_task.done():
        sync_task.cancel()
    await telegram.stop()


app = FastAPI(title="TeleStream", version="1.0.0", lifespan=lifespan)

# Allow packaged Smart TV apps (e.g. Samsung Tizen file:// origin) to call the API with Bearer token auth
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "HEAD", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "Content-Type"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class LoginBody(BaseModel):
    pin: str


class SyncBody(BaseModel):
    limit: int = 500
    full_rescan: bool = False


# ---------------------------------------------------------------------------
# Routes: Auth & Status
# ---------------------------------------------------------------------------


@app.get("/healthz", include_in_schema=False)
async def healthz() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/auth/status")
async def auth_status(request: Request) -> Dict[str, Any]:
    return {
        "auth_required": settings.auth_required,
        "authenticated": is_cookie_valid(request),
    }


@app.post("/api/auth/login")
async def auth_login(body: LoginBody, response: Response) -> Dict[str, Any]:
    if not settings.auth_required:
        return {"ok": True, "authenticated": True, "session_token": ""}
    if not hmac.compare_digest(body.pin.strip(), settings.access_pin):
        raise HTTPException(status_code=403, detail="Incorrect PIN.")
    token = make_session_token()
    response.set_cookie(
        key=AUTH_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return {"ok": True, "authenticated": True, "session_token": token}


@app.post("/api/auth/logout")
async def auth_logout(response: Response) -> Dict[str, Any]:
    response.delete_cookie(AUTH_COOKIE)
    return {"ok": True}


@app.get("/api/status")
async def get_status(request: Request) -> Dict[str, Any]:
    base_url = get_base_url(request)
    playlist_path = "/api/playlist.m3u"
    if settings.auth_required and is_cookie_valid(request):
        playlist_path = f"{playlist_path}?token={make_playlist_token()}"

    return {
        "connected": telegram.connected,
        "mode": telegram.mode,
        "has_credentials": settings.has_telegram_credentials,
        "can_sync_history": telegram.can_sync_history,
        "worker_count": telegram.worker_count,
        "tmdb_enabled": tmdb.enabled,
        "auth_required": settings.auth_required,
        "channel_configured": settings.channel_id is not None,
        "last_error": telegram.last_error,
        "stats": db.get_stats(),
        "playlist_url": f"{base_url}{playlist_path}",
    }


# ---------------------------------------------------------------------------
# Routes: Library & Metadata
# ---------------------------------------------------------------------------


@app.get("/api/library", dependencies=[Depends(require_auth)])
async def get_library(request: Request) -> Dict[str, Any]:
    base_url = get_base_url(request)
    all_items = [attach_stream_urls(i, base_url) for i in db.list_items(sort="recent")]
    movies = [i for i in all_items if i.get("media_type") == "movie"]
    tv_episodes = [i for i in all_items if i.get("media_type") == "tv"]
    shows = db.group_tv_shows(tv_episodes)

    genres = sorted(
        {
            g
            for item in all_items
            for g in (item.get("genres") or [])
            if isinstance(g, str) and g.strip()
        }
    )

    # Pick the richest title for the cinematic Hero (prefer real TMDB backdrop + rating)
    hero: Optional[Dict[str, Any]] = None
    hero_candidates = [{"kind": "movie", **m} for m in movies] + [{"kind": "tv", **s} for s in shows]
    if hero_candidates:
        hero = max(
            hero_candidates,
            key=lambda x: (
                1 if x.get("backdrop_url") else 0,
                1 if x.get("poster_url") else 0,
                1 if x.get("thumb_path") else 0,
                float(x.get("rating") or 0),
                int(x.get("year") or 0),
            ),
        )

    # Top 10 ranked unique titles (sorted by TMDB rating, then poster/quality/year)
    seen_titles = set()
    ranked_pool = sorted(
        hero_candidates,
        key=lambda x: (
            float(x.get("rating") or 0),
            1 if x.get("poster_url") else 0,
            1 if x.get("quality") in {"4K", "1080p"} else 0,
            int(x.get("year") or 0),
        ),
        reverse=True,
    )
    top10: List[Dict[str, Any]] = []
    for entry in ranked_pool:
        key = str(entry.get("title") or "").strip().lower()
        if not key or key in seen_titles:
            continue
        seen_titles.add(key)
        top10.append(entry)
        if len(top10) >= 10:
            break

    return {
        "hero": hero,
        "top10": top10,
        "recent": all_items[:16],
        "movies": movies,
        "shows": shows,
        "genres": genres,
        "stats": db.get_stats(),
        "is_demo": all(i.get("is_demo") for i in all_items) if all_items else (not telegram.connected),
    }


@app.get("/api/items", dependencies=[Depends(require_auth)])
async def list_items(
    request: Request,
    media_type: Optional[str] = Query(None, pattern="^(movie|tv)$"),
    q: Optional[str] = Query(None),
    genre: Optional[str] = Query(None),
    sort: str = Query("recent", pattern="^(recent|title|year|rating|size)$"),
) -> Dict[str, Any]:
    base_url = get_base_url(request)
    items = [
        attach_stream_urls(i, base_url)
        for i in db.list_items(media_type=media_type, search=q, genre=genre, sort=sort)
    ]
    return {"items": items, "count": len(items)}


@app.get("/api/items/{item_id}", dependencies=[Depends(require_auth)])
async def get_item(item_id: int, request: Request) -> Dict[str, Any]:
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found.")
    return attach_stream_urls(item, get_base_url(request))


@app.delete("/api/items/{item_id}", dependencies=[Depends(require_auth)])
async def delete_item(item_id: int) -> Dict[str, Any]:
    ok = db.delete_item(item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Media item not found.")
    return {"ok": True}


@app.post("/api/sync", dependencies=[Depends(require_auth)])
async def trigger_sync(body: SyncBody) -> Dict[str, Any]:
    limit = max(1, min(body.limit, 5000))
    return await telegram.sync_history(limit=limit, full_rescan=body.full_rescan)


# ---------------------------------------------------------------------------
# Routes: M3U Playlist (for VLC, Kodi, Nova Video Player on Smart TVs)
# ---------------------------------------------------------------------------


@app.get("/api/playlist.m3u")
async def export_m3u(request: Request, token: Optional[str] = Query(None)) -> PlainTextResponse:
    if settings.auth_required and not is_cookie_valid(request):
        if not token or not hmac.compare_digest(token, make_playlist_token()):
            raise HTTPException(status_code=401, detail="Invalid or missing playlist token.")

    base_url = get_base_url(request)
    items = db.list_items(sort="title", include_demo=False)

    lines: List[str] = ["#EXTM3U"]
    for item in items:
        with_url = attach_stream_urls(item, base_url)
        label = item["title"]
        if item.get("media_type") == "tv" and item.get("season") and item.get("episode"):
            label = f"{label} S{int(item['season']):02d}E{int(item['episode']):02d}"
        elif item.get("year"):
            label = f"{label} ({item['year']})"
        duration = int(item.get("duration") or -1)
        group = "TV Shows" if item.get("media_type") == "tv" else "Movies"
        logo = item.get("poster_url") or ""
        lines.append(f'#EXTINF:{duration} tvg-logo="{logo}" group-title="{group}",{label}')
        lines.append(with_url["stream_url"])

    content = "\n".join(lines) + "\n"
    return PlainTextResponse(
        content=content,
        media_type="audio/x-mpegurl",
        headers={"Content-Disposition": 'inline; filename="telestream.m3u"'},
    )


@app.get(
    "/api/thumb/{item_id}",
    dependencies=[Depends(require_stream_auth)],
)
async def get_thumbnail(item_id: int) -> Response:
    item = db.get_item(item_id)
    if not item or item.get("is_demo"):
        raise HTTPException(status_code=404, detail="Thumbnail not found.")

    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = THUMBS_DIR / f"{int(item['chat_id'])}_{int(item['message_id'])}.jpg"
    if cache_path.exists() and cache_path.stat().st_size > 0:
        return Response(
            content=cache_path.read_bytes(),
            media_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    data = await telegram.get_thumbnail(int(item["chat_id"]), int(item["message_id"]))
    if not data:
        raise HTTPException(status_code=404, detail="Thumbnail unavailable.")

    try:
        cache_path.write_bytes(data)
    except OSError:
        pass

    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# ---------------------------------------------------------------------------
# Routes: Direct HTTP Range Streaming from Telegram MTProto
# ---------------------------------------------------------------------------


@app.get(
    "/api/stream/{item_id}/aac",
    dependencies=[Depends(require_stream_auth)],
)
async def stream_media_aac(
    item_id: int,
    request: Request,
    start: float = Query(0.0, ge=0.0),
) -> Response:
    """Copy video stream unchanged and transcode AC3/DD5.1/EAC3/DTS audio -> stereo AAC for silent browser movies."""
    if not shutil.which("ffmpeg"):
        raise HTTPException(
            status_code=503,
            detail="FFmpeg is not installed on this server. Redeploy with updated Dockerfile or use VLC.",
        )

    item = db.get_item(item_id)
    if not item or item.get("is_demo"):
        raise HTTPException(status_code=404, detail="Media item not found.")
    if not telegram.connected:
        raise HTTPException(status_code=503, detail="Telegram streaming backend is not connected.")

    listen_port = int(os.getenv("PORT", str(settings.port)) or settings.port)
    src_url = f"http://127.0.0.1:{listen_port}/api/stream/{item_id}"
    if settings.auth_required:
        src_url = f"{src_url}?token={make_stream_token(item_id)}"

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    if start > 0.5:
        cmd.extend(["-ss", f"{start:.2f}"])
    cmd.extend([
        "-i",
        src_url,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-b:a",
        "128k",
        "-f",
        "mp4",
        "-movflags",
        "frag_keyframe+empty_moov+default_base_moof",
        "pipe:1",
    ])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def aac_iterator():
        try:
            assert proc.stdout is not None
            while True:
                if await request.is_disconnected():
                    break
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await proc.wait()
                except Exception:
                    pass

    return StreamingResponse(
        aac_iterator(),
        media_type="video/mp4",
        headers={
            "Content-Type": "video/mp4",
            "Cache-Control": "no-store",
            "Content-Disposition": safe_content_disposition(
                f"{item.get('title') or 'video'}.mp4"
            ),
        },
    )


@app.api_route(
    "/api/stream/{item_id}",
    methods=["GET", "HEAD"],
    dependencies=[Depends(require_stream_auth)],
)
async def stream_media(item_id: int, request: Request) -> Response:
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found.")

    if item.get("is_demo"):
        return JSONResponse(
            status_code=409,
            content={
                "detail": "This is a demo preview item. Connect your Telegram channel in .env to stream real videos."
            },
        )

    if not telegram.connected:
        raise HTTPException(
            status_code=503,
            detail="Telegram streaming backend is not connected.",
        )

    file_size = int(item.get("file_size") or 0)
    if file_size <= 0:
        raise HTTPException(status_code=500, detail="Video file size is unknown.")

    range_header = request.headers.get("range")
    start, end, is_partial = parse_range_header(range_header, file_size)
    content_length = end - start + 1

    mime_type = item.get("mime_type") or "video/mp4"
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Content-Type": mime_type,
        "Content-Disposition": safe_content_disposition(item.get("file_name") or "video.mp4"),
        "Cache-Control": "no-store",
    }
    if is_partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    status_code = 206 if is_partial else 200
    if request.method == "HEAD":
        return Response(status_code=status_code, headers=headers)

    async def body_iterator():
        stream = telegram.stream_range(
            chat_id=int(item["chat_id"]),
            message_id=int(item["message_id"]),
            start=start,
            end=end,
        )
        try:
            async for chunk in stream:
                # Immediately abort the old Telegram download if the TV seeks or disconnects
                if await request.is_disconnected():
                    break
                yield chunk
        finally:
            await stream.aclose()

    return StreamingResponse(
        body_iterator(),
        status_code=status_code,
        headers=headers,
        media_type=mime_type,
    )
