# TeleStream

A custom self-hosted streaming web app for your **movies & TV shows stored in a private Telegram channel** — streaming directly via Telegram's **MTProto API** using HTTP `Range` (`206 Partial Content`) so playback starts immediately and supports seeking without downloading full files to disk.

## Features

- **Direct MTProto Streaming:** Uses Telethon with 512 KB chunk alignment, `FileReferenceExpiredError` recovery, and `FloodWait` handling.
- **Multi-Bot Worker Pool (optional):** Add multiple bot tokens (`TELEGRAM_BOT_TOKENS`) as channel admins to load-balance streaming chunks.
- **Full History Sync + Live Watcher:** Use a one-time `TELEGRAM_USER_SESSION` to scan existing channel history; new uploads/forwards auto-index live.
- **Automatic Library Grouping:** Parses movie titles, years, qualities (`4K`/`1080P`/`720P`), codecs, and TV episodes (`S01E02`, `1x02`, etc.) into seasons.
- **TMDB Enrichment (optional):** Fetches posters, backdrops, ratings, genres, and descriptions.
- **TV-Friendly Dark Web UI:** Zero build step (served straight from FastAPI), responsive hero banner, shelves, Continue Watching (`localStorage`), built-in HTML5 player with keyboard controls, and Next Episode auto-play.
- **Native TV Player Fallback:** Detects `.mkv` / `HEVC` / `AC3` / `DTS` files that browsers struggle with and provides:
  - 1-click **Copy VLC URL** (works in VLC, MPV, Kodi, Nova Video Player)
  - Auto-generated **M3U playlist** at `/api/playlist.m3u`
- **Optional PIN Lock:** Protect your app with `ACCESS_PIN` using signed cookies and signed VLC/M3U stream tokens.

## Quick Start (Windows)

1. **Install Python 3.11 or 3.12** (if not installed):
   ```powershell
   winget install Python.Python.3.12
   ```
   *(Close and reopen your terminal afterward so `python` is on PATH.)*
2. **Start the app:**
   Double-click `start.bat` (or run it in PowerShell):
   ```powershell
   .\start.bat
   ```
3. Open **http://localhost:8000** — it opens immediately in **Demo Mode** so you can preview the interface before plugging in Telegram keys.

## Connecting Your Private Telegram Channel

1. Go to **https://my.telegram.org** → *API development tools* and copy your `api_id` and `api_hash`.
2. Put them into `.env` (copied from `.env.example`):
   ```env
   TELEGRAM_API_ID=12345678
   TELEGRAM_API_HASH=your_api_hash_here
   ```
3. Run the one-time login helper to get your session string and list your channels:
   ```powershell
   .venv\Scripts\python.exe login.py
   ```
4. Paste `TELEGRAM_USER_SESSION=...` and `TELEGRAM_CHANNEL_ID=-100...` into `.env`.
5. *(Optional)* Add:
   - `TELEGRAM_BOT_TOKENS=token1,token2` (bots added as admins to your channel to spread streaming load)
   - `TMDB_API_KEY=...` (free v3 key from themoviedb.org for automatic posters & backdrops)
   - `ACCESS_PIN=1234` (recommended before exposing on a network/VPS)
   - `STREAM_SECRET=long-random-string` (keeps signed VLC/M3U links valid across restarts)
6. Restart TeleStream and click the **Sync** button in the top bar.

## Watching on Your TV

- **Same Wi-Fi / LAN:** Open `http://<your-pc-ip>:8000` on your Smart TV browser or phone/tablet.
- **4K MKV / HEVC / Surround Audio:** Click **Setup → Copy TV Playlist (M3U)** and open that URL inside **Kodi**, **VLC**, or **Nova Video Player** on Android TV / Apple TV for native codec playback.

## Docker Deployment

```bash
cp .env.example .env
# edit .env
docker compose up -d --build
```

## Notes

- Keep `.env` and `TELEGRAM_USER_SESSION` private (both are in `.gitignore`).
- Only use this for personal/legally owned media backups and follow Telegram's Terms of Service.
