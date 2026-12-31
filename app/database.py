from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .parser import format_bytes


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS media_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    file_name TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    mime_type TEXT NOT NULL DEFAULT 'video/mp4',
                    duration INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    media_type TEXT NOT NULL DEFAULT 'movie',
                    title TEXT NOT NULL,
                    year INTEGER,
                    season INTEGER,
                    episode INTEGER,
                    quality TEXT,
                    language TEXT,
                    codec TEXT,
                    container TEXT,
                    browser_friendly INTEGER NOT NULL DEFAULT 1,
                    compat_note TEXT,
                    tmdb_id INTEGER,
                    poster_url TEXT,
                    backdrop_url TEXT,
                    overview TEXT,
                    rating REAL,
                    genres TEXT,
                    caption TEXT,
                    has_thumb INTEGER NOT NULL DEFAULT 0,
                    is_demo INTEGER NOT NULL DEFAULT 0,
                    added_at TEXT NOT NULL,
                    UNIQUE(chat_id, message_id)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_media_type_title
                ON media_items (media_type, title)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sync_state (
                    chat_id INTEGER PRIMARY KEY,
                    last_message_id INTEGER NOT NULL DEFAULT 0,
                    last_synced_at TEXT
                )
                """
            )
            # Safe migration for existing databases created before `language` column existed
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            if "language" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN language TEXT")
            if "has_thumb" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN has_thumb INTEGER NOT NULL DEFAULT 0")
            conn.commit()

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        item = dict(row)
        item["browser_friendly"] = bool(item.get("browser_friendly"))
        item["has_thumb"] = bool(item.get("has_thumb"))
        item["is_demo"] = bool(item.get("is_demo"))
        item["human_size"] = format_bytes(int(item.get("file_size") or 0))
        raw_genres = item.get("genres")
        if raw_genres:
            try:
                item["genres"] = json.loads(raw_genres)
            except json.JSONDecodeError:
                item["genres"] = [g.strip() for g in str(raw_genres).split(",") if g.strip()]
        else:
            item["genres"] = []
        return item

    def upsert_item(self, data: Dict[str, Any]) -> Dict[str, Any]:
        genres_val = data.get("genres")
        if isinstance(genres_val, list):
            genres_json = json.dumps(genres_val)
        elif isinstance(genres_val, str):
            genres_json = genres_val
        else:
            genres_json = json.dumps([])

        added_at = data.get("added_at") or _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO media_items (
                    chat_id, message_id, file_name, file_size, mime_type,
                    duration, width, height, media_type, title, year,
                    season, episode, quality, language, codec, container,
                    browser_friendly, compat_note, tmdb_id, poster_url,
                    backdrop_url, overview, rating, genres, caption,
                    has_thumb, is_demo, added_at
                )
                VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?
                )
                ON CONFLICT(chat_id, message_id) DO UPDATE SET
                    file_name=excluded.file_name,
                    file_size=excluded.file_size,
                    mime_type=excluded.mime_type,
                    duration=excluded.duration,
                    width=excluded.width,
                    height=excluded.height,
                    media_type=excluded.media_type,
                    title=excluded.title,
                    year=excluded.year,
                    season=excluded.season,
                    episode=excluded.episode,
                    quality=excluded.quality,
                    language=excluded.language,
                    codec=excluded.codec,
                    container=excluded.container,
                    browser_friendly=excluded.browser_friendly,
                    compat_note=excluded.compat_note,
                    tmdb_id=COALESCE(excluded.tmdb_id, media_items.tmdb_id),
                    poster_url=COALESCE(excluded.poster_url, media_items.poster_url),
                    backdrop_url=COALESCE(excluded.backdrop_url, media_items.backdrop_url),
                    overview=COALESCE(excluded.overview, media_items.overview),
                    rating=COALESCE(excluded.rating, media_items.rating),
                    genres=CASE
                        WHEN excluded.genres != '[]' THEN excluded.genres
                        ELSE media_items.genres
                    END,
                    caption=excluded.caption,
                    has_thumb=excluded.has_thumb,
                    is_demo=excluded.is_demo
                """,
                (
                    int(data["chat_id"]),
                    int(data["message_id"]),
                    data["file_name"],
                    int(data.get("file_size") or 0),
                    data.get("mime_type") or "video/mp4",
                    int(data.get("duration") or 0),
                    int(data.get("width") or 0),
                    int(data.get("height") or 0),
                    data.get("media_type") or "movie",
                    data["title"],
                    data.get("year"),
                    data.get("season"),
                    data.get("episode"),
                    data.get("quality"),
                    data.get("language"),
                    data.get("codec"),
                    data.get("container") or "MP4",
                    1 if data.get("browser_friendly", True) else 0,
                    data.get("compat_note"),
                    data.get("tmdb_id"),
                    data.get("poster_url"),
                    data.get("backdrop_url"),
                    data.get("overview"),
                    data.get("rating"),
                    genres_json,
                    data.get("caption"),
                    1 if data.get("has_thumb", False) else 0,
                    1 if data.get("is_demo", False) else 0,
                    added_at,
                ),
            )
            row = conn.execute(
                "SELECT * FROM media_items WHERE chat_id = ? AND message_id = ?",
                (int(data["chat_id"]), int(data["message_id"])),
            ).fetchone()
            # Safe migration for existing databases created before `language` column existed
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            if "language" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN language TEXT")
            if "has_thumb" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN has_thumb INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            return self._row_to_dict(row)

    def get_item(self, item_id: int) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def delete_item(self, item_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM media_items WHERE id = ?", (item_id,))
            # Safe migration for existing databases created before `language` column existed
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            if "language" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN language TEXT")
            if "has_thumb" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN has_thumb INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            return cur.rowcount > 0

    def list_items(
        self,
        media_type: Optional[str] = None,
        search: Optional[str] = None,
        genre: Optional[str] = None,
        sort: str = "recent",
        include_demo: bool = True,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []

        if not include_demo:
            clauses.append("is_demo = 0")
        if media_type in {"movie", "tv"}:
            clauses.append("media_type = ?")
            params.append(media_type)
        if search:
            q = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR file_name LIKE ? OR COALESCE(overview, '') LIKE ?)")
            params.extend([q, q, q])
        if genre:
            clauses.append("COALESCE(genres, '') LIKE ?")
            params.append(f"%{genre.strip()}%")

        order_map = {
            "recent": "added_at DESC, id DESC",
            "title": "LOWER(title) ASC, COALESCE(season, 0) ASC, COALESCE(episode, 0) ASC",
            "year": "COALESCE(year, 0) DESC, LOWER(title) ASC",
            "rating": "COALESCE(rating, 0) DESC, LOWER(title) ASC",
            "size": "file_size DESC",
        }
        order_by = order_map.get(sort, order_map["recent"])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM media_items {where_sql} ORDER BY {order_by}"

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def group_tv_shows(self, items: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        source = items if items is not None else self.list_items(media_type="tv")
        groups: Dict[str, Dict[str, Any]] = {}

        for ep in source:
            if ep.get("media_type") != "tv":
                continue
            key = (
                f"tmdb:{ep['tmdb_id']}"
                if ep.get("tmdb_id")
                else f"title:{ep['title'].strip().lower()}"
            )
            if key not in groups:
                groups[key] = {
                    "key": key,
                    "title": ep["title"],
                    "year": ep.get("year"),
                    "tmdb_id": ep.get("tmdb_id"),
                    "poster_url": ep.get("poster_url"),
                    "backdrop_url": ep.get("backdrop_url"),
                    "overview": ep.get("overview"),
                    "rating": ep.get("rating"),
                    "genres": ep.get("genres") or [],
                    "language": ep.get("language"),
                    "quality": ep.get("quality"),
                    "has_thumb": bool(ep.get("has_thumb")),
                    "thumb_path": ep.get("thumb_path"),
                    "is_demo": ep.get("is_demo", False),
                    "latest_added_at": ep.get("added_at"),
                    "seasons": {},
                    "episode_count": 0,
                }
            g = groups[key]
            # Prefer populated metadata from any episode
            for field in ("poster_url", "backdrop_url", "overview", "rating", "year", "language", "quality", "thumb_path"):
                if not g.get(field) and ep.get(field):
                    g[field] = ep[field]
            if ep.get("has_thumb"):
                g["has_thumb"] = True
            if not g["genres"] and ep.get("genres"):
                g["genres"] = ep["genres"]
            if ep.get("added_at") and ep["added_at"] > (g.get("latest_added_at") or ""):
                g["latest_added_at"] = ep["added_at"]

            season_num = str(int(ep.get("season") or 1))
            g["seasons"].setdefault(season_num, []).append(ep)
            g["episode_count"] += 1

        result: List[Dict[str, Any]] = []
        for g in groups.values():
            sorted_seasons = {}
            lang_set = []
            qual_set = []
            for s_num in sorted(g["seasons"].keys(), key=lambda x: int(x)):
                eps = sorted(
                    g["seasons"][s_num],
                    key=lambda e: (int(e.get("episode") or 0), e.get("id") or 0),
                )
                for e in eps:
                    if e.get("language") and e["language"] not in lang_set:
                        lang_set.append(e["language"])
                    if e.get("quality") and e["quality"] not in qual_set:
                        qual_set.append(e["quality"])
                sorted_seasons[s_num] = eps
            g["seasons"] = sorted_seasons
            g["season_count"] = len(sorted_seasons)
            if not g.get("language") and lang_set:
                g["language"] = lang_set[0]
            if not g.get("quality") and qual_set:
                g["quality"] = qual_set[0]
            result.append(g)

        result.sort(key=lambda s: s.get("latest_added_at") or "", reverse=True)
        return result

    def get_stats(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_items,
                    SUM(CASE WHEN media_type = 'movie' THEN 1 ELSE 0 END) AS movies,
                    SUM(CASE WHEN media_type = 'tv' THEN 1 ELSE 0 END) AS episodes,
                    SUM(CASE WHEN is_demo = 1 THEN 1 ELSE 0 END) AS demo_items,
                    SUM(CASE WHEN is_demo = 0 THEN file_size ELSE 0 END) AS total_bytes
                FROM media_items
                """
            ).fetchone()
        tv_shows = len(self.group_tv_shows())
        return {
            "total_items": int(row["total_items"] or 0),
            "movies": int(row["movies"] or 0),
            "episodes": int(row["episodes"] or 0),
            "tv_shows": tv_shows,
            "demo_items": int(row["demo_items"] or 0),
            "total_bytes": int(row["total_bytes"] or 0),
            "total_size_human": format_bytes(int(row["total_bytes"] or 0)),
        }

    def get_sync_state(self, chat_id: int) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sync_state WHERE chat_id = ?", (int(chat_id),)
            ).fetchone()
            if not row:
                return {"chat_id": int(chat_id), "last_message_id": 0, "last_synced_at": None}
            return dict(row)

    def update_sync_state(self, chat_id: int, last_message_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_state (chat_id, last_message_id, last_synced_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    last_message_id = MAX(sync_state.last_message_id, excluded.last_message_id),
                    last_synced_at = excluded.last_synced_at
                """,
                (int(chat_id), int(last_message_id), _utc_now()),
            )
            # Safe migration for existing databases created before `language` column existed
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            if "language" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN language TEXT")
            if "has_thumb" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN has_thumb INTEGER NOT NULL DEFAULT 0")
            conn.commit()

    def clear_demo_items(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM media_items WHERE is_demo = 1")
            # Safe migration for existing databases created before `language` column existed
            cols = {r[1] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            if "language" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN language TEXT")
            if "has_thumb" not in cols:
                conn.execute("ALTER TABLE media_items ADD COLUMN has_thumb INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            return cur.rowcount

    def has_real_items(self) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM media_items WHERE is_demo = 0").fetchone()
            return int(row["c"] or 0) > 0

    def seed_demo_items(self) -> None:
        if self.has_real_items():
            return
        stats = self.get_stats()
        if stats["total_items"] > 0:
            return

        demo_chat = -9999999999
        demos = [
            {
                "chat_id": demo_chat,
                "message_id": 1,
                "file_name": "Signal.Beyond.2025.1080p.WEB-DL.x264.mp4",
                "file_size": 1_840_000_000,
                "mime_type": "video/mp4",
                "duration": 7380,
                "width": 1920,
                "height": 1080,
                "media_type": "movie",
                "title": "Signal Beyond",
                "year": 2025,
                "quality": "1080P",
                "codec": "H.264",
                "container": "MP4",
                "browser_friendly": True,
                "overview": "Sample movie entry. Connect your private Telegram channel in .env to replace demo cards with your real videos and stream directly over MTProto.",
                "rating": 8.4,
                "genres": ["Sci-Fi", "Thriller"],
                "is_demo": True,
            },
            {
                "chat_id": demo_chat,
                "message_id": 2,
                "file_name": "Midnight.Expressway.2024.4K.HEVC.mkv",
                "file_size": 3_420_000_000,
                "mime_type": "video/x-matroska",
                "duration": 6840,
                "width": 3840,
                "height": 2160,
                "media_type": "movie",
                "title": "Midnight Expressway",
                "year": 2024,
                "quality": "4K",
                "codec": "HEVC",
                "container": "MKV",
                "browser_friendly": False,
                "compat_note": "May need VLC/Kodi (MKV container, HEVC/H.265 video)",
                "overview": "Example 4K MKV entry showing how TeleStream flags browser-incompatible codecs and offers a one-click VLC/Kodi stream URL.",
                "rating": 7.9,
                "genres": ["Action", "Crime"],
                "is_demo": True,
            },
            {
                "chat_id": demo_chat,
                "message_id": 3,
                "file_name": "Harbor.Lights.2023.1080p.BluRay.x264.mp4",
                "file_size": 1_510_000_000,
                "mime_type": "video/mp4",
                "duration": 6420,
                "width": 1920,
                "height": 1080,
                "media_type": "movie",
                "title": "Harbor Lights",
                "year": 2023,
                "quality": "1080P",
                "codec": "H.264",
                "container": "MP4",
                "browser_friendly": True,
                "overview": "Sample drama movie demonstrating clean TMDB-ready metadata, genres, ratings, and instant playback cards.",
                "rating": 8.1,
                "genres": ["Drama", "Mystery"],
                "is_demo": True,
            },
            {
                "chat_id": demo_chat,
                "message_id": 4,
                "file_name": "The.Glass.Horizon.2025.720p.WEB-DL.mp4",
                "file_size": 980_000_000,
                "mime_type": "video/mp4",
                "duration": 5940,
                "width": 1280,
                "height": 720,
                "media_type": "movie",
                "title": "The Glass Horizon",
                "year": 2025,
                "quality": "720P",
                "codec": "H.264",
                "container": "MP4",
                "browser_friendly": True,
                "overview": "Sample adventure film showing automatic quality badges parsed straight from filenames.",
                "rating": 7.6,
                "genres": ["Adventure", "Sci-Fi"],
                "is_demo": True,
            },
            {
                "chat_id": demo_chat,
                "message_id": 101,
                "file_name": "Northern.Station.S01E01.1080p.WEB-DL.x264.mp4",
                "file_size": 760_000_000,
                "mime_type": "video/mp4",
                "duration": 3120,
                "width": 1920,
                "height": 1080,
                "media_type": "tv",
                "title": "Northern Station",
                "year": 2025,
                "season": 1,
                "episode": 1,
                "quality": "1080P",
                "codec": "H.264",
                "container": "MP4",
                "browser_friendly": True,
                "overview": "Episodes with S01E01 naming are automatically grouped into TV series with season selectors and next-episode playback.",
                "rating": 8.7,
                "genres": ["Sci-Fi", "Mystery"],
                "is_demo": True,
            },
            {
                "chat_id": demo_chat,
                "message_id": 102,
                "file_name": "Northern.Station.S01E02.1080p.WEB-DL.x264.mp4",
                "file_size": 790_000_000,
                "mime_type": "video/mp4",
                "duration": 3240,
                "width": 1920,
                "height": 1080,
                "media_type": "tv",
                "title": "Northern Station",
                "year": 2025,
                "season": 1,
                "episode": 2,
                "quality": "1080P",
                "codec": "H.264",
                "container": "MP4",
                "browser_friendly": True,
                "overview": "Episodes with S01E02 naming are automatically grouped into TV series with season selectors and next-episode playback.",
                "rating": 8.7,
                "genres": ["Sci-Fi", "Mystery"],
                "is_demo": True,
            },
            {
                "chat_id": demo_chat,
                "message_id": 103,
                "file_name": "Northern.Station.S02E01.1080p.WEB-DL.x264.mp4",
                "file_size": 840_000_000,
                "mime_type": "video/mp4",
                "duration": 3360,
                "width": 1920,
                "height": 1080,
                "media_type": "tv",
                "title": "Northern Station",
                "year": 2026,
                "season": 2,
                "episode": 1,
                "quality": "1080P",
                "codec": "H.264",
                "container": "MP4",
                "browser_friendly": True,
                "overview": "Multiple seasons are detected and displayed cleanly inside the show detail drawer.",
                "rating": 8.8,
                "genres": ["Sci-Fi", "Mystery"],
                "is_demo": True,
            },
        ]
        for entry in demos:
            self.upsert_item(entry)
