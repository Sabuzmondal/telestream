from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".m4v", ".mov", ".avi", ".ts", ".m2ts"}

NOISE_TOKENS = re.compile(
    r"\b("
    r"2160p|1080p|720p|480p|360p|4k|uhd|hdr|hdr10|hdr10\+|dv|dovi|dolby\.?vision|"
    r"bluray|blu-ray|bdrip|brrip|web-?dl|webrip|hdtv|dvdrip|hdrip|remux|"
    r"x264|x265|h\.?264|h\.?265|hevc|avc|av1|xvid|divx|10bit|8bit|"
    r"aac|ac3|eac3|ddp?5\.?1|dts|dts-hd|truehd|atmos|flac|mp3|opus|"
    r"proper|repack|extended|unrated|directors\.?cut|remastered|imax|"
    r"dual\.?audio|multi|eng|english|hindi|tamil|telugu|esub|msub|sub"
    r")\b",
    re.IGNORECASE,
)

QUALITY_RE = re.compile(r"\b(2160p|4k|uhd|1080p|720p|480p|360p)\b", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
EPISODE_PATTERNS = [
    re.compile(r"\bS(\d{1,2})[\s._-]*E(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2})x(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\bSeason[\s._-]*(\d{1,2})[\s._-]+Episode[\s._-]*(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\bEp(?:isode)?[\s._-]*(\d{1,3})\b", re.IGNORECASE),
]
CODEC_RE = re.compile(r"\b(x265|h\.?265|hevc|av1|x264|h\.?264|avc|xvid|divx)\b", re.IGNORECASE)
AUDIO_INCOMPAT_RE = re.compile(r"\b(dts|dts-hd|truehd|ac3|eac3|ddp?5\.?1)\b", re.IGNORECASE)


@dataclass
class ParsedMedia:
    media_type: str  # "movie" or "tv"
    title: str
    year: Optional[int]
    season: Optional[int]
    episode: Optional[int]
    quality: Optional[str]
    codec: Optional[str]
    container: str
    browser_friendly: bool
    compat_note: Optional[str]


def _clean_title(raw: str) -> str:
    text = raw.replace(".", " ").replace("_", " ")
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", text)
    text = re.sub(r"[-–—]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -_.")
    return text or "Untitled Video"


def parse_filename(file_name: str, caption: Optional[str] = None, mime_type: Optional[str] = None) -> ParsedMedia:
    name = (file_name or "").strip()
    if not name and caption:
        name = caption.splitlines()[0].strip()

    ext = Path(name).suffix.lower()
    if not ext and mime_type:
        mime_map = {
            "video/mp4": ".mp4",
            "video/webm": ".webm",
            "video/x-matroska": ".mkv",
            "video/quicktime": ".mov",
            "video/x-msvideo": ".avi",
        }
        ext = mime_map.get(mime_type.lower(), ".mp4")
    stem = Path(name).stem if ext else name

    # Detect quality and codec from filename + caption fallback
    probe_text = f"{stem} {caption or ''}"
    quality_match = QUALITY_RE.search(probe_text)
    quality = quality_match.group(1).upper() if quality_match else None
    if quality in {"4K", "UHD"}:
        quality = "4K"

    codec_match = CODEC_RE.search(probe_text)
    codec = None
    if codec_match:
        c = codec_match.group(1).lower().replace(".", "")
        if c in {"x265", "h265", "hevc"}:
            codec = "HEVC"
        elif c in {"x264", "h264", "avc"}:
            codec = "H.264"
        elif c == "av1":
            codec = "AV1"
        else:
            codec = c.upper()

    # Check browser compatibility
    compat_reasons = []
    container = ext.lstrip(".").upper() or "MP4"
    if ext not in {".mp4", ".webm", ".m4v", ".mov", ""}:
        compat_reasons.append(f"{container} container")
    if codec == "HEVC":
        compat_reasons.append("HEVC/H.265 video")
    if AUDIO_INCOMPAT_RE.search(probe_text):
        compat_reasons.append("AC3/DTS audio")

    browser_friendly = len(compat_reasons) == 0
    compat_note = (
        f"May need VLC/Kodi ({', '.join(compat_reasons)})" if compat_reasons else None
    )

    # Try TV episode detection
    media_type = "movie"
    season: Optional[int] = None
    episode: Optional[int] = None
    title_cut = stem

    for idx, pattern in enumerate(EPISODE_PATTERNS):
        match = pattern.search(stem)
        if match:
            media_type = "tv"
            if idx < 3:
                season = int(match.group(1))
                episode = int(match.group(2))
            else:
                season = 1
                episode = int(match.group(1))
            prefix = stem[: match.start()].strip()
            if prefix:
                title_cut = prefix
            break

    # Extract year
    year: Optional[int] = None
    year_matches = list(YEAR_RE.finditer(title_cut))
    if year_matches:
        # Take the last plausible year in the prefix (avoids titles like "2001 A Space Odyssey")
        last_y = year_matches[-1]
        if last_y.start() > 0 or len(year_matches) > 1:
            year = int(last_y.group(1))
            title_cut = title_cut[: last_y.start()].strip()
    else:
        full_year = YEAR_RE.search(stem)
        if full_year and media_type == "movie":
            year = int(full_year.group(1))

    # Strip release noise tokens from title
    noise_match = NOISE_TOKENS.search(title_cut)
    if noise_match and noise_match.start() > 2:
        title_cut = title_cut[: noise_match.start()]

    title = _clean_title(title_cut)

    # If filename was generic (e.g., "video_123.mp4") and caption exists, prefer first caption line
    if caption and re.fullmatch(r"(video|movie|file|doc|document|img|clip)[\s._-]*\d*", title, re.IGNORECASE):
        first_line = caption.splitlines()[0].strip()
        if first_line and first_line != name:
            return parse_filename(first_line + ext, caption=None, mime_type=mime_type)

    return ParsedMedia(
        media_type=media_type,
        title=title,
        year=year,
        season=season,
        episode=episode,
        quality=quality,
        codec=codec,
        container=container,
        browser_friendly=browser_friendly,
        compat_note=compat_note,
    )


def format_bytes(size: int) -> str:
    if size <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit not in {"B", "KB"} else f"{int(value)} {unit}"
        value /= 1024.0
    return f"{size} B"
