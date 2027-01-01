from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".m4v", ".mov", ".avi", ".ts", ".m2ts"}

# Channel/uploader tags commonly prepended to Telegram video filenames
PREFIX_TAG_RE = re.compile(
    r"^\s*(?:"
    r"telegram\s*@\S+|"
    r"@[\w.-]+|"
    r"\[[^\]]{1,24}\]|"
    r"cinedoze(?:\s+com)?|"
    r"mlsbd(?:\s+shop)?|"
    r"moviesadda24\s*7|"
    r"filmy4cab(?:\s+in)?|"
    r"hdhub4u(?:\s+tv)?|"
    r"villa\s+original|"
    r"rokom|"
    r"hdt|"
    r"msz|"
    r"mm(?=\s)|"
    r"hub\s*\||"
    r"[~•|｜–—-]+"
    r")[\s._-]*",
    re.IGNORECASE,
)

# Noise tokens marking the start of release/encoding metadata
NOISE_TOKENS = re.compile(
    r"\b("
    r"2160p|1080p|720p|640p|480p|360p|4k|uhd|hdr|hdr10|dv|dovi|dolby|"
    r"bluray|blu-ray|bdrip|brrip|web-?dl|webrip|web\s+dl|hdtv|dvdrip|hdrip|hdtc|hdts|camrip|predvd|remux|imax|"
    r"x264|x265|h\s*264|h\s*265|hevc|avc|av1|xvid|divx|10bit|8bit|"
    r"aac|aac2|ac3|eac3|ddp?5|dd5|dd|dts|truehd|atmos|flac|mp3|opus|"
    r"dual\s+audio|multi\s+audio|multi|combined|completed|complete|full\s+movie|web\s+series|"
    r"proper|repack|extended|unrated|uncut|directors\s+cut|remastered|line|org|dub|dubbed|"
    r"esub|esubs|msub|sub|hc|nf|amzn|dsnp|jiocinema|sonyliv|zee5|hotstar|"
    r"yts|yify|hdhub4u|mkvcinemas|mkvcage|galaxyrg|1xbet|worldfree4|chitramoola|themoviesboss|"
    r"hindi|english|bengali|bangla|tamil|telugu|malayalam|kannada|marathi|gujarati|punjabi|"
    r"korean|japanese|spanish|french|chinese|urdu|arabic|hin|eng|ben|tam|tel|mal|kan|mar|guj|pun|kor|jap|jpn"
    r")\b",
    re.IGNORECASE,
)

QUALITY_RE = re.compile(r"\b(2160p|4k|uhd|1080p|720p|480p|360p)\b", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")

# TV episode & season detection (checked on normalized space-separated text)
EPISODE_PATTERNS = [
    re.compile(r"\bS(\d{1,2})\s*E(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2})x(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\bSeason\s*(\d{1,2})\s*Episode\s*(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"\bEp(?:isode)?\s*(\d{1,3})\b", re.IGNORECASE),
]
SEASON_ONLY_PATTERNS = [
    re.compile(r"\bS(\d{1,2})\b", re.IGNORECASE),
    re.compile(r"\bSeason\s*(\d{1,2})\b", re.IGNORECASE),
]

CODEC_RE = re.compile(r"\b(x265|h\s*265|hevc|av1|x264|h\s*264|avc|xvid|divx)\b", re.IGNORECASE)
AUDIO_INCOMPAT_RE = re.compile(r"\b(dts|truehd|ac3|eac3|ddp?5|dd5|ddplus|dd\+)\b", re.IGNORECASE)

# Map regex patterns -> clean display language name (order preserved)
LANGUAGE_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("Hindi", re.compile(r"\b(hindi|hin)\b", re.IGNORECASE)),
    ("English", re.compile(r"\b(english|eng)\b", re.IGNORECASE)),
    ("Bengali", re.compile(r"\b(bengali|bangla|ben)\b", re.IGNORECASE)),
    ("Tamil", re.compile(r"\b(tamil|tam)\b", re.IGNORECASE)),
    ("Telugu", re.compile(r"\b(telugu|tel)\b", re.IGNORECASE)),
    ("Malayalam", re.compile(r"\b(malayalam|mal)\b", re.IGNORECASE)),
    ("Kannada", re.compile(r"\b(kannada|kan)\b", re.IGNORECASE)),
    ("Marathi", re.compile(r"\b(marathi|mar)\b", re.IGNORECASE)),
    ("Gujarati", re.compile(r"\b(gujarati|guj)\b", re.IGNORECASE)),
    ("Punjabi", re.compile(r"\b(punjabi|pun)\b", re.IGNORECASE)),
    ("Korean", re.compile(r"\b(korean|kor)\b", re.IGNORECASE)),
    ("Japanese", re.compile(r"\b(japanese|jap|jpn)\b", re.IGNORECASE)),
    ("Spanish", re.compile(r"\b(spanish|spa)\b", re.IGNORECASE)),
    ("French", re.compile(r"\b(french|fre)\b", re.IGNORECASE)),
    ("Urdu", re.compile(r"\b(urdu)\b", re.IGNORECASE)),
]
DUAL_AUDIO_RE = re.compile(r"\bdual\s+audio\b", re.IGNORECASE)
MULTI_AUDIO_RE = re.compile(r"\bmulti(?:\s+audio)?\b", re.IGNORECASE)


@dataclass
class ParsedMedia:
    media_type: str  # "movie" or "tv"
    title: str
    year: Optional[int]
    season: Optional[int]
    episode: Optional[int]
    quality: Optional[str]
    language: Optional[str]
    codec: Optional[str]
    container: str
    browser_friendly: bool
    compat_note: Optional[str]


def _normalize_separators(raw: str) -> str:
    """Replace dots, underscores, and stray separators with spaces so \\b regexes work reliably."""
    text = raw.replace("_", " ").replace(".", " ").replace("~", " ")
    text = re.sub(r"[-–—]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _strip_prefix_tags(text: str) -> str:
    """Strip leading @ChannelName, Telegram@..., [Tag], and common uploader tags."""
    cur = text.strip()
    for _ in range(5):
        # Handle glued "Telegram@APDBackupSquid Game" -> drop backup channel prefix
        m_glued = re.match(r"^telegram\s*@[a-z0-9_]*?(?:backup|movies|channel|hub|films|hd|series)(?=[A-Z])", cur, re.IGNORECASE)
        if m_glued and m_glued.end() > 0:
            cur = cur[m_glued.end():].strip()
            continue
        m_tg = re.match(r"^telegram\s*@\S*?(?=[A-Z][a-z])", cur, re.IGNORECASE)
        if m_tg and m_tg.end() > 0:
            cur = cur[m_tg.end():].strip()
            continue
        m = PREFIX_TAG_RE.match(cur)
        if m and m.end() > 0 and len(cur[m.end():].strip()) >= 2:
            cur = cur[m.end():].strip()
            continue
        break
    return cur


def _extract_language(text: str) -> Optional[str]:
    langs: List[str] = []
    for label, pat in LANGUAGE_PATTERNS:
        if pat.search(text):
            langs.append(label)
    if langs:
        return " · ".join(langs[:3])
    if DUAL_AUDIO_RE.search(text):
        return "Dual Audio"
    if MULTI_AUDIO_RE.search(text):
        return "Multi Audio"
    return None


def _clean_title(raw: str) -> str:
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", raw)
    # Strip YouTube-style "｜ Full Film ｜ Cast..." tails
    text = re.split(r"[|｜]\s*(?:full\s+(?:film|movie)|official|trailer)", text, flags=re.IGNORECASE)[0]
    text = re.sub(r"\s*:\s*", ": ", text)
    # Collapse spaced acronyms like "K G F" -> "KGF"
    text = re.sub(r"\b([A-Z])\s+([A-Z])\s+([A-Z])\b", r"\1\2\3", text)
    text = re.sub(r"[-–—~|｜]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -_.~:|｜()[]")
    return text or "Untitled"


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

    # Normalize underscores/dots to spaces FIRST so every regex matches cleanly
    norm_stem = _strip_prefix_tags(_normalize_separators(stem))
    norm_caption = _normalize_separators(caption or "")
    probe_text = f"{norm_stem} {norm_caption}".strip()

    # Quality (clean display: 4K, 1080p, 720p, 480p, 360p)
    quality_match = QUALITY_RE.search(probe_text)
    quality: Optional[str] = None
    if quality_match:
        q = quality_match.group(1).lower()
        quality = "4K" if q in {"4k", "uhd", "2160p"} else q

    # Language (clean display: Hindi, Hindi · English, Marathi, Dual Audio, etc.)
    language = _extract_language(norm_stem) or _extract_language(norm_caption)

    # Codec & browser compatibility
    codec_match = CODEC_RE.search(probe_text)
    codec = None
    if codec_match:
        c = codec_match.group(1).lower().replace(" ", "")
        if c in {"x265", "h265", "hevc"}:
            codec = "HEVC"
        elif c in {"x264", "h264", "avc"}:
            codec = "H.264"
        elif c == "av1":
            codec = "AV1"
        else:
            codec = c.upper()

    compat_reasons = []
    container = ext.lstrip(".").upper() or "MP4"
    if ext not in {".mp4", ".webm", ".m4v", ".mov", ""}:
        compat_reasons.append(f"{container} container")
    if codec == "HEVC":
        compat_reasons.append("HEVC/H.265 video")
    if AUDIO_INCOMPAT_RE.search(probe_text):
        compat_reasons.append("AC3/DTS audio")
    browser_friendly = len(compat_reasons) == 0
    compat_note = f"May need VLC/Kodi ({', '.join(compat_reasons)})" if compat_reasons else None

    # 1) Try explicit TV episode patterns (S01E02, S01 E02, 1x02, Season 1 Episode 2)
    media_type = "movie"
    season: Optional[int] = None
    episode: Optional[int] = None
    title_cut = norm_stem

    for idx, pattern in enumerate(EPISODE_PATTERNS):
        match = pattern.search(norm_stem)
        if match:
            media_type = "tv"
            if idx < 3:
                season = int(match.group(1))
                episode = int(match.group(2))
            else:
                season = 1
                episode = int(match.group(1))
            prefix = norm_stem[: match.start()].strip()
            if prefix:
                title_cut = prefix
            else:
                # Handle leading "S01E01 Show Name 720p"
                title_cut = norm_stem[match.end():].strip()
            break

    # 2) Fallback: full-season packs like "Abar Proloy (2026) S02 720p" or "Wednesday S01 COMBINED"
    if media_type == "movie":
        for pat in SEASON_ONLY_PATTERNS:
            m = pat.search(norm_stem)
            if m and m.start() > 2:
                # Skip "Official Trailer"
                if re.search(r"\btrailer\b", norm_stem, re.IGNORECASE):
                    break
                media_type = "tv"
                season = int(m.group(1))
                episode = None
                title_cut = norm_stem[: m.start()].strip()
                break

    # Extract year
    year: Optional[int] = None
    year_matches = list(YEAR_RE.finditer(title_cut))
    if year_matches:
        last_y = year_matches[-1]
        if last_y.start() > 0 or len(year_matches) > 1:
            year = int(last_y.group(1))
            title_cut = title_cut[: last_y.start()].strip()
    else:
        full_year = YEAR_RE.search(norm_stem)
        if full_year:
            year = int(full_year.group(1))

    # Strip release noise tokens from title
    noise_match = NOISE_TOKENS.search(title_cut)
    if noise_match and noise_match.start() > 2:
        title_cut = title_cut[: noise_match.start()]

    title = _clean_title(title_cut)

    # If filename was generic ("video_123.mp4") and caption exists, prefer first caption line
    if caption and re.fullmatch(r"(video|movie|file|doc|document|img|clip)\s*\d*", title, re.IGNORECASE):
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
        language=language,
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
