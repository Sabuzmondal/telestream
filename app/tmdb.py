from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMG_W500 = "https://image.tmdb.org/t/p/w500"
TMDB_IMG_W1280 = "https://image.tmdb.org/t/p/w1280"

GENRE_MAP_CACHE: Dict[str, Dict[int, str]] = {}


class TMDBClient:
    def __init__(self, api_key: str) -> None:
        self.api_key = (api_key or "").strip()
        self._cache: Dict[Tuple[str, str, Optional[int]], Optional[Dict[str, Any]]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def _load_genres(self, client: httpx.AsyncClient, media_type: str) -> Dict[int, str]:
        if media_type in GENRE_MAP_CACHE:
            return GENRE_MAP_CACHE[media_type]
        endpoint = "movie" if media_type == "movie" else "tv"
        try:
            resp = await client.get(
                f"{TMDB_BASE_URL}/genre/{endpoint}/list",
                params={"api_key": self.api_key},
            )
            resp.raise_for_status()
            data = resp.json()
            mapping = {int(g["id"]): g["name"] for g in data.get("genres", [])}
            GENRE_MAP_CACHE[media_type] = mapping
            return mapping
        except Exception as exc:
            logger.debug("Failed to fetch TMDB genres for %s: %s", media_type, exc)
            return {}

    async def lookup(
        self, media_type: str, title: str, year: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        if not self.enabled or not title:
            return None

        norm_type = "tv" if media_type == "tv" else "movie"
        cache_key = (norm_type, title.strip().lower(), year)
        if cache_key in self._cache:
            return self._cache[cache_key]

        params: Dict[str, Any] = {
            "api_key": self.api_key,
            "query": title.strip(),
            "include_adult": "false",
        }
        if year:
            params["year" if norm_type == "movie" else "first_air_date_year"] = year

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(f"{TMDB_BASE_URL}/search/{norm_type}", params=params)
                resp.raise_for_status()
                results = resp.json().get("results") or []

                # Retry once without year constraint if no exact hit
                if not results and year:
                    params.pop("year", None)
                    params.pop("first_air_date_year", None)
                    resp = await client.get(f"{TMDB_BASE_URL}/search/{norm_type}", params=params)
                    resp.raise_for_status()
                    results = resp.json().get("results") or []

                if not results:
                    self._cache[cache_key] = None
                    return None

                top = results[0]
                genre_map = await self._load_genres(client, norm_type)
                genres: List[str] = [
                    genre_map[gid] for gid in top.get("genre_ids", []) if gid in genre_map
                ]

                release = top.get("release_date") or top.get("first_air_date") or ""
                parsed_year = int(release[:4]) if len(release) >= 4 and release[:4].isdigit() else year
                vote = top.get("vote_average")
                rating = round(float(vote), 1) if vote else None

                enriched = {
                    "tmdb_id": int(top["id"]),
                    "title": top.get("title") or top.get("name") or title,
                    "year": parsed_year,
                    "overview": top.get("overview") or None,
                    "rating": rating,
                    "genres": genres,
                    "poster_url": (
                        f"{TMDB_IMG_W500}{top['poster_path']}" if top.get("poster_path") else None
                    ),
                    "backdrop_url": (
                        f"{TMDB_IMG_W1280}{top['backdrop_path']}"
                        if top.get("backdrop_path")
                        else None
                    ),
                }
                self._cache[cache_key] = enriched
                return enriched
        except Exception as exc:
            logger.warning("TMDB lookup failed for '%s': %s", title, exc)
            return None
