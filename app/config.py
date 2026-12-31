from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Union

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: Optional[str], default: int = 0) -> int:
    if value is None or value.strip() == "":
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _parse_channel_id(value: Optional[str]) -> Optional[Union[int, str]]:
    if not value or not value.strip():
        return None
    raw = value.strip()
    if raw.lstrip("-").isdigit():
        return int(raw)
    return raw


def _parse_tokens(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [tok.strip() for tok in value.split(",") if tok.strip()]


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    channel_id: Optional[Union[int, str]]
    user_session: str
    bot_tokens: List[str]
    tmdb_api_key: str
    access_pin: str
    stream_secret: str
    host: str
    port: int
    db_path: Path
    chunk_size: int
    demo_mode: bool
    auto_sync_on_start: bool
    auto_sync_limit: int

    @property
    def has_telegram_credentials(self) -> bool:
        return bool(
            self.api_id
            and self.api_hash
            and (self.user_session or self.bot_tokens)
            and self.channel_id is not None
        )

    @property
    def can_sync_history(self) -> bool:
        return bool(self.api_id and self.api_hash and self.user_session and self.channel_id is not None)

    @property
    def auth_required(self) -> bool:
        return bool(self.access_pin)


def load_settings() -> Settings:
    raw_db = os.getenv("DB_PATH", "data/telestream.db").strip() or "data/telestream.db"
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    chunk_size = _parse_int(os.getenv("CHUNK_SIZE"), 524288)
    # Telegram MTProto upload.getFile limits: multiple of 4096, max 524288 (512 KB)
    chunk_size = max(4096, min(524288, (chunk_size // 4096) * 4096))

    stream_secret = os.getenv("STREAM_SECRET", "").strip() or secrets.token_hex(32)

    return Settings(
        api_id=_parse_int(os.getenv("TELEGRAM_API_ID"), 0),
        api_hash=os.getenv("TELEGRAM_API_HASH", "").strip(),
        channel_id=_parse_channel_id(os.getenv("TELEGRAM_CHANNEL_ID")),
        user_session=os.getenv("TELEGRAM_USER_SESSION", "").strip(),
        bot_tokens=_parse_tokens(os.getenv("TELEGRAM_BOT_TOKENS")),
        tmdb_api_key=os.getenv("TMDB_API_KEY", "").strip(),
        access_pin=os.getenv("ACCESS_PIN", "").strip(),
        stream_secret=stream_secret,
        host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_parse_int(os.getenv("PORT"), 8000),
        db_path=db_path,
        chunk_size=chunk_size,
        demo_mode=_parse_bool(os.getenv("DEMO_MODE"), default=True),
        auto_sync_on_start=_parse_bool(os.getenv("AUTO_SYNC_ON_START"), default=False),
        auto_sync_limit=max(1, min(_parse_int(os.getenv("AUTO_SYNC_LIMIT"), 2000), 5000)),
    )


settings = load_settings()
