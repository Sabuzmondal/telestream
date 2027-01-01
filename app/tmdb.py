from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_IMG_W500 = "https://image.tmdb.org/t/p/w500"
TMDB_IMG_W1280 = "https://image.tmdb.org/t/p/w1280"

GENRE_MAP_CACHE: Dict[str, Dict[int, str]] = {}


class TMDBClient:
    """Fast pooled TMDB v3 client for official HD vertical posters, backdrops, ratings & plots."""

    def __init__(self, api_key: str) -> None:
        self.api_key = (api_key or "").strip()
        self._cache: Dict[Tuple[str, str, Optional[int]], Optional[Dict[str, Any]]] = {}
        self._http: Optional[httpx.AsyncClient] = None
        self._sem = asyncio.Semaphore(5)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def _get_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                timeout=10.0,
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._http

    async def close(self) -> None:
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
            self._http = None

    async def _get_json(self, path: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        client = self._get_client()
        for attempt in range(2):
            resp = await client.get(f"{TMDB_BASE_URL}{path}", params=params)
            if resp.status_code == 429 and attempt == 0:
                await asyncio.sleep(1.5)
                continue
            resp.raise_for_status()
            return resp.json()
        return None

    async def _load_genres(self, media_type: str) -> Dict[int, str]:
        if media_type in GENRE_MAP_CACHE:
            return GENRE_MAP_CACHE[media_type]
        endpoint = "movie" if media_type == "movie" else "tv"
        try:
            data = await self._get_json(f"/genre/{endpoint}/list", {"api_key": self.api_key})
            if not data:
                return {}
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

        clean_title = title.strip()
        if len(clean_title) < 2:
            return None

        norm_type = "tv" if media_type == "tv" else "movie"
        cache_key = (norm_type, clean_title.lower(), year)
        if cache_key in self._cache:
            return self._cache[cache_key]

        params: Dict[str, Any] = {
            "api_key": self.api_key,
            "query": clean_title,
            "include_adult": "false",
        }
        if year:
            params["year" if norm_type == "movie" else "first_air_date_year"] = year

        async with self._sem:
            if cache_key in self._cache:
                return self._cache[cache_key]
            try:
                data = await self._get_json(f"/search/{norm_type}", params)
                results = (data or {}).get("results") or []

                # Retry once without year constraint if no exact hit
                if not results and year:
                    params.pop("year", None)
                    params.pop("first_air_date_year", None)
                    data = await self._get_json(f"/search/{norm_type}", params)
                    results = (data or {}).get("results") or []

                # Fallback across movie/tv search if misclassified (common with combined series)
                if not results:
                    alt_type = "movie" if norm_type == "tv" else "tv"
                    alt_params = {"api_key": self.api_key, "query": clean_title, "include_adult": "false"}
                    data = await self._get_json(f"/search/{alt_type}", alt_params)
                    results = (data or {}).get("results") or []
                    if results:
                        norm_type = alt_type

                if not results:
                    self._cache[cache_key] = None
                    return None

                top = results[0]
                genre_map = await self._load_genres(norm_type)
                genres: List[str] = [
                    genre_map[gid] for gid in top.get("genre_ids", []) if gid in genre_map
                ]

                release = top.get("release_date") or top.get("first_air_date") or ""
                parsed_year = int(release[:4]) if len(release) >= 4 and release[:4].isdigit() else year
                vote = top.get("vote_average")
                rating = round(float(vote), 1) if vote else None

                enriched = {
                    "tmdb_id": int(top["id"]),
                    "title": top.get("title") or top.get("name") or clean_title,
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
                logger.warning("TMDB lookup failed for '%s': %s", clean_title, exc)
                return None
