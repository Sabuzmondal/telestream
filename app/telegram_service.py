from __future__ import annotations

import asyncio
import logging
import mimetypes
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from telethon import TelegramClient, events
from telethon.errors import FileReferenceExpiredError, FloodWaitError
from telethon.sessions import MemorySession, StringSession
from telethon.tl.types import DocumentAttributeFilename, DocumentAttributeVideo, Message

from .config import Settings
from .database import Database
from .parser import VIDEO_EXTENSIONS, parse_filename
from .tmdb import TMDBClient

logger = logging.getLogger(__name__)


def extract_video_metadata(message: Message) -> Optional[Dict[str, Any]]:
    """Extract video/file info if a Telegram message contains a streamable video."""
    if not message or not message.document:
        return None

    doc = message.document
    mime = (doc.mime_type or "").lower()
    file_name = ""
    duration = 0
    width = 0
    height = 0

    for attr in doc.attributes or []:
        if isinstance(attr, DocumentAttributeFilename):
            file_name = attr.file_name or ""
        elif isinstance(attr, DocumentAttributeVideo):
            duration = int(getattr(attr, "duration", 0) or 0)
            width = int(getattr(attr, "w", 0) or 0)
            height = int(getattr(attr, "h", 0) or 0)

    ext = Path(file_name).suffix.lower()
    is_video = mime.startswith("video/") or ext in VIDEO_EXTENSIONS
    if not is_video:
        return None

    if not file_name:
        guessed_ext = mimetypes.guess_extension(mime) or ".mp4"
        file_name = f"video_{message.id}{guessed_ext}"

    if not mime or mime == "application/octet-stream":
        guessed_mime, _ = mimetypes.guess_type(file_name)
        mime = guessed_mime or "video/mp4"

    return {
        "file_name": file_name,
        "file_size": int(doc.size or 0),
        "mime_type": mime,
        "duration": duration,
        "width": width,
        "height": height,
        "has_thumb": bool(getattr(doc, "thumbs", None)),
    }


class TelegramService:
    def __init__(self, settings: Settings, db: Database, tmdb: TMDBClient) -> None:
        self.settings = settings
        self.db = db
        self.tmdb = tmdb

        self.user_client: Optional[TelegramClient] = None
        self.bot_clients: List[TelegramClient] = []
        self._stream_clients: List[TelegramClient] = []
        self._rr_index = 0
        self._rr_lock = asyncio.Lock()

        # Cache (client_id, chat_id, message_id) -> Message to avoid redundant get_messages calls
        self._msg_cache: Dict[Tuple[int, int, int], Message] = {}
        self._thumb_sem = asyncio.Semaphore(4)
        self._resolved_chat_id: Optional[int] = None
        self._sync_lock = asyncio.Lock()
        self.connected = False
        self.last_error: Optional[str] = None
        self.mode = "demo"

    @property
    def worker_count(self) -> int:
        return len(self._stream_clients)

    @property
    def can_sync_history(self) -> bool:
        return self.user_client is not None and self.user_client.is_connected()

    async def start(self) -> None:
        if not self.settings.has_telegram_credentials:
            self.mode = "demo" if self.settings.demo_mode else "unconfigured"
            self.connected = False
            logger.info("Telegram credentials not configured; running in %s mode.", self.mode)
            return

        # 1. Optional user session (allows indexing full channel history)
        if self.settings.user_session:
            try:
                client = TelegramClient(
                    StringSession(self.settings.user_session),
                    self.settings.api_id,
                    self.settings.api_hash,
                )
                await client.connect()
                if not await client.is_user_authorized():
                    await client.disconnect()
                    raise RuntimeError("TELEGRAM_USER_SESSION is invalid or expired. Re-run login.py.")
                self.user_client = client
                logger.info("Telegram user session connected.")
            except Exception as exc:
                self.last_error = str(exc)
                logger.error("Failed to connect user session: %s", exc)

        # 2. Optional bot worker pool (load-balances Range chunk downloads)
        for idx, token in enumerate(self.settings.bot_tokens, start=1):
            try:
                bot = TelegramClient(
                    MemorySession(),
                    self.settings.api_id,
                    self.settings.api_hash,
                )
                await bot.start(bot_token=token)
                self.bot_clients.append(bot)
                logger.info("Telegram bot worker #%d connected.", idx)
            except Exception as exc:
                self.last_error = str(exc)
                logger.error("Failed to start bot worker #%d: %s", idx, exc)

        # Prefer bots for streaming chunks when available; fall back to user client
        self._stream_clients = list(self.bot_clients)
        if self.user_client:
            if not self._stream_clients:
                self._stream_clients.append(self.user_client)

        if not self._stream_clients and not self.user_client:
            self.connected = False
            self.mode = "error"
            return

        self.connected = True
        if self.user_client and self.bot_clients:
            self.mode = "hybrid"
        elif self.user_client:
            self.mode = "user"
        else:
            self.mode = "bot"

        # Resolve target channel entity once
        primary = self.user_client or self.bot_clients[0]
        try:
            entity = await primary.get_entity(self.settings.channel_id)
            self._resolved_chat_id = int(getattr(entity, "id", 0)) or None
            # Prefer full peer/chat_id style (-100...) matching Telethon event.chat_id
            from telethon.utils import get_peer_id

            self._resolved_chat_id = int(get_peer_id(entity))
            logger.info("Resolved Telegram channel id: %s", self._resolved_chat_id)
        except Exception as exc:
            self.last_error = f"Could not access channel {self.settings.channel_id}: {exc}"
            logger.warning("%s", self.last_error)

        # Register live listener for newly uploaded/forwarded videos
        watcher_client = self.user_client or (self.bot_clients[0] if self.bot_clients else None)
        if watcher_client and self.settings.channel_id is not None:
            chat_filter = self._resolved_chat_id or self.settings.channel_id
            watcher_client.add_event_handler(
                self._handle_new_message, events.NewMessage(chats=chat_filter)
            )
            logger.info("Watching channel %s for new video uploads.", chat_filter)

        # Ensure bots warm up entity cache if possible
        if self._resolved_chat_id:
            for bot in self.bot_clients:
                try:
                    await bot.get_entity(self._resolved_chat_id)
                except Exception as exc:
                    logger.debug("Bot entity pre-warm skipped: %s", exc)

    async def stop(self) -> None:
        await self.tmdb.close()
        clients: List[TelegramClient] = []
        if self.user_client:
            clients.append(self.user_client)
        clients.extend(self.bot_clients)
        for client in clients:
            try:
                if client.is_connected():
                    await client.disconnect()
            except Exception as exc:
                logger.debug("Error disconnecting Telegram client: %s", exc)
        self.connected = False
        self._stream_clients.clear()
        self.bot_clients.clear()
        self.user_client = None
        self._msg_cache.clear()

    async def _pick_stream_client(self) -> TelegramClient:
        if not self._stream_clients:
            raise RuntimeError("No connected Telegram streaming workers available.")
        async with self._rr_lock:
            client = self._stream_clients[self._rr_index % len(self._stream_clients)]
            self._rr_index += 1
            return client

    async def _get_message(
        self, client: TelegramClient, chat_id: int, message_id: int, force_refresh: bool = False
    ) -> Message:
        cache_key = (id(client), int(chat_id), int(message_id))
        if not force_refresh and cache_key in self._msg_cache:
            return self._msg_cache[cache_key]

        msg = await client.get_messages(int(chat_id), ids=int(message_id))
        if not msg or not msg.document:
            raise FileNotFoundError(
                f"Video message {message_id} not found or inaccessible in chat {chat_id}."
            )
        # Keep cache bounded
        if len(self._msg_cache) > 512:
            self._msg_cache.clear()
        self._msg_cache[cache_key] = msg
        return msg

    async def _index_message(self, message: Message) -> Optional[Dict[str, Any]]:
        meta = extract_video_metadata(message)
        if not meta:
            return None

        caption = (message.message or "").strip() or None
        parsed = parse_filename(meta["file_name"], caption=caption, mime_type=meta["mime_type"])
        tmdb_info = await self.tmdb.lookup(parsed.media_type, parsed.title, parsed.year)

        chat_id = int(message.chat_id or self._resolved_chat_id or self.settings.channel_id or 0)
        added_at = message.date.isoformat() if getattr(message, "date", None) else None

        quality = parsed.quality
        if not quality and meta["height"]:
            if meta["height"] >= 2000:
                quality = "4K"
            elif meta["height"] >= 1000:
                quality = "1080p"
            elif meta["height"] >= 700:
                quality = "720p"
            elif meta["height"] >= 400:
                quality = "480p"

        entry = {
            "chat_id": chat_id,
            "message_id": int(message.id),
            "file_name": meta["file_name"],
            "file_size": meta["file_size"],
            "mime_type": meta["mime_type"],
            "duration": meta["duration"],
            "width": meta["width"],
            "height": meta["height"],
            "media_type": parsed.media_type,
            "title": tmdb_info["title"] if tmdb_info else parsed.title,
            "year": tmdb_info["year"] if tmdb_info else parsed.year,
            "season": parsed.season,
            "episode": parsed.episode,
            "quality": quality,
            "language": parsed.language,
            "codec": parsed.codec,
            "container": parsed.container,
            "browser_friendly": parsed.browser_friendly,
            "compat_note": parsed.compat_note,
            "tmdb_id": tmdb_info["tmdb_id"] if tmdb_info else None,
            "poster_url": tmdb_info["poster_url"] if tmdb_info else None,
            "backdrop_url": tmdb_info["backdrop_url"] if tmdb_info else None,
            "overview": (tmdb_info["overview"] if tmdb_info else None) or caption,
            "rating": tmdb_info["rating"] if tmdb_info else None,
            "genres": tmdb_info["genres"] if tmdb_info else [],
            "caption": caption,
            "has_thumb": bool(meta.get("has_thumb", False)),
            "is_demo": False,
            "added_at": added_at,
        }
        return self.db.upsert_item(entry)

    async def _handle_new_message(self, event: events.NewMessage.Event) -> None:
        try:
            indexed = await self._index_message(event.message)
            if indexed:
                self.db.clear_demo_items()
                if event.chat_id:
                    self.db.update_sync_state(int(event.chat_id), int(event.message.id))
                logger.info("Auto-indexed new Telegram video: %s", indexed["title"])
        except Exception as exc:
            logger.warning("Failed to auto-index new message %s: %s", event.id, exc)

    async def sync_history(self, limit: int = 500, full_rescan: bool = False) -> Dict[str, Any]:
        if not self.connected:
            return {
                "ok": False,
                "indexed": 0,
                "message": "Telegram is not connected. Add credentials to .env and restart.",
            }
        if not self.user_client:
            return {
                "ok": False,
                "indexed": 0,
                "message": (
                    "Bot-only mode cannot scan past channel history (Telegram API restriction). "
                    "Forward/upload new videos to your channel for auto-indexing, or run "
                    "`python login.py` to add TELEGRAM_USER_SESSION."
                ),
            }

        if self._sync_lock.locked():
            return {"ok": False, "indexed": 0, "message": "A sync is already in progress."}

        async with self._sync_lock:
            target = self._resolved_chat_id or self.settings.channel_id
            state = self.db.get_sync_state(int(self._resolved_chat_id or 0)) if self._resolved_chat_id else {"last_message_id": 0}
            min_id = 0 if full_rescan else int(state.get("last_message_id") or 0)

            indexed_count = 0
            scanned_count = 0
            max_msg_id = min_id
            resolved_chat_id = self._resolved_chat_id

            try:
                async for message in self.user_client.iter_messages(
                    target, limit=limit, min_id=min_id
                ):
                    scanned_count += 1
                    if message.id > max_msg_id:
                        max_msg_id = message.id
                    if message.chat_id:
                        resolved_chat_id = int(message.chat_id)
                    item = await self._index_message(message)
                    if item:
                        indexed_count += 1

                if indexed_count > 0:
                    self.db.clear_demo_items()
                if resolved_chat_id and max_msg_id > 0:
                    self.db.update_sync_state(resolved_chat_id, max_msg_id)

                return {
                    "ok": True,
                    "scanned": scanned_count,
                    "indexed": indexed_count,
                    "message": (
                        f"Scanned {scanned_count} message(s) and indexed {indexed_count} video(s)."
                    ),
                }
            except FloodWaitError as exc:
                return {
                    "ok": False,
                    "indexed": indexed_count,
                    "message": f"Telegram rate limit hit. Please retry in {exc.seconds} seconds.",
                }
            except Exception as exc:
                self.last_error = str(exc)
                logger.exception("Channel history sync failed")
                return {
                    "ok": False,
                    "indexed": indexed_count,
                    "message": f"Sync failed: {exc}",
                }

    async def get_thumbnail(self, chat_id: int, message_id: int) -> Optional[bytes]:
        """Download embedded Telegram video thumbnail bytes (small JPEG) with concurrency limit."""
        if not self.connected:
            return None

        async with self._thumb_sem:
            client = await self._pick_stream_client()
            refreshed = False
            for _attempt in range(2):
                try:
                    msg = await self._get_message(client, chat_id, message_id, force_refresh=refreshed)
                    refreshed = False
                    if not msg.document or not getattr(msg.document, "thumbs", None):
                        return None
                    data = await client.download_media(msg.document, file=bytes, thumb=-1)
                    if isinstance(data, (bytes, bytearray)) and len(data) > 0:
                        return bytes(data)
                    return None
                except FileReferenceExpiredError:
                    refreshed = True
                    continue
                except FloodWaitError as exc:
                    if exc.seconds <= 5:
                        await asyncio.sleep(exc.seconds + 1)
                        continue
                    return None
                except Exception as exc:
                    if self.user_client and client is not self.user_client:
                        client = self.user_client
                        refreshed = True
                        continue
                    logger.debug("Thumbnail fetch skipped for msg %s: %s", message_id, exc)
                    return None
        return None

    async def stream_range(
        self, chat_id: int, message_id: int, start: int, end: int
    ) -> AsyncGenerator[bytes, None]:
        """Yield exact byte range [start, end] (inclusive) from Telegram MTProto."""
        if not self.connected:
            raise RuntimeError("Telegram is not connected.")

        fast_chunk = 131072  # 128 KB for snappy first chunk after seek
        bulk_chunk = self.settings.chunk_size  # 512 KB for steady throughput
        client = await self._pick_stream_client()
        pos = start
        total_remaining = end - start + 1
        refreshed = False
        first_read = True
        retries = 0
        max_retries = 6

        while total_remaining > 0:
            # Use a small 128 KB aligned read first so seeking starts fast, then switch to 512 KB
            req_size = fast_chunk if (first_read and bulk_chunk > fast_chunk) else bulk_chunk
            aligned_offset = (pos // req_size) * req_size
            skip = pos - aligned_offset
            sent_this_pass = 0
            switched_to_bulk = False
            dl_iter = None

            try:
                msg = await self._get_message(client, chat_id, message_id, force_refresh=refreshed)
                refreshed = False

                dl_iter = client.iter_download(
                    msg.document,
                    offset=aligned_offset,
                    request_size=req_size,
                )
                async for chunk in dl_iter:
                    if not chunk:
                        break
                    if skip > 0:
                        if len(chunk) <= skip:
                            skip -= len(chunk)
                            continue
                        chunk = chunk[skip:]
                        skip = 0

                    if len(chunk) > total_remaining:
                        chunk = chunk[:total_remaining]

                    yield chunk
                    chunk_len = len(chunk)
                    pos += chunk_len
                    total_remaining -= chunk_len
                    sent_this_pass += chunk_len

                    if total_remaining <= 0:
                        return

                    # After the quick first 128 KB response lands on a 512 KB boundary, ramp to bulk 512 KB
                    if first_read and bulk_chunk > fast_chunk and (pos % bulk_chunk == 0):
                        first_read = False
                        switched_to_bulk = True
                        break

                if switched_to_bulk:
                    continue

                # If Telegram closed the stream early while bytes remain, retry from exact pos
                if sent_this_pass > 0 and total_remaining > 0 and retries < max_retries:
                    retries += 1
                    logger.warning(
                        "Telegram stream paused early at %d (%d bytes left); resuming (retry %d/%d).",
                        pos,
                        total_remaining,
                        retries,
                        max_retries,
                    )
                    refreshed = True
                    await asyncio.sleep(0.5)
                    continue
                return
            except FileReferenceExpiredError:
                if retries >= max_retries:
                    raise
                retries += 1
                logger.info("File reference expired for msg %s; refreshing.", message_id)
                refreshed = True
                continue
            except FloodWaitError as exc:
                wait_for = min(int(exc.seconds) + 1, 30)
                logger.warning("FloodWait during stream: sleeping %ds", wait_for)
                await asyncio.sleep(wait_for)
                continue
            except (asyncio.CancelledError, GeneratorExit):
                return
            except Exception as exc:
                if retries < max_retries:
                    retries += 1
                    logger.warning(
                        "Stream error (%s) at %d; resuming (retry %d/%d).",
                        exc,
                        pos,
                        retries,
                        max_retries,
                    )
                    if len(self._stream_clients) > 1:
                        client = await self._pick_stream_client()
                    elif self.user_client and client is not self.user_client:
                        client = self.user_client
                    refreshed = True
                    await asyncio.sleep(0.75)
                    continue
                raise
            finally:
                if dl_iter is not None:
                    aclose = getattr(dl_iter, "aclose", None)
                    if callable(aclose):
                        try:
                            await aclose()
                        except Exception:
                            pass
