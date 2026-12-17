"""Async client for the public kichole.com API (no authentication needed for reads)."""
from __future__ import annotations

import asyncio
from typing import Any, Optional

import httpx

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class ApiError(Exception):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status
        self.message = message


class KicholeClient:
    """Thin, resilient read-only wrapper around api.kichole.com."""

    def __init__(self, base_url: str, timeout_seconds: float = 25.0):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = float(timeout_seconds)
        self._client: Optional[httpx.AsyncClient] = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout_seconds, connect=10.0),
                headers={"User-Agent": BROWSER_UA, "Accept": "application/json"},
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
                follow_redirects=True,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def _get(self, path: str, params: Optional[dict] = None, retries: int = 1) -> Any:
        last_err = "request failed"
        for attempt in range(retries + 1):
            try:
                resp = await self._get_client().get(path, params=params)
            except httpx.HTTPError as exc:
                last_err = f"{type(exc).__name__}: {exc}"
            else:
                if resp.status_code == 200:
                    try:
                        return resp.json()
                    except ValueError as exc:
                        raise ApiError(f"Invalid JSON from {path}: {exc}", resp.status_code)
                snippet = (resp.text or "").strip().replace("\n", " ")[:160]
                last_err = f"HTTP {resp.status_code}" + (f" — {snippet}" if snippet else "")
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                    await asyncio.sleep(0.8 * (attempt + 1))
                    continue
                raise ApiError(last_err, resp.status_code)
            if attempt < retries:
                await asyncio.sleep(0.8 * (attempt + 1))
        raise ApiError(last_err)

    # ----- public read endpoints -------------------------------------------------
    async def shows(self, movie_id: str) -> list:
        """All scheduled shows for a movie.

        NOTE: the API ignores venueId when movieId is supplied, so we always fetch by
        movie and filter the venue client-side. This unfiltered-by-horizon view also
        reveals future dates (e.g. 12/19) as soon as they are created.
        """
        try:
            data = await self._get("/inventory/api/shows", params={"movieId": movie_id})
            if isinstance(data, list):
                return data
        except ApiError:
            pass
        data = await self._get("/inventory/api/shows")
        return data if isinstance(data, list) else []

    async def availability(self, show_id: str) -> dict:
        data = await self._get(f"/inventory/api/shows/{show_id}/availability")
        return data if isinstance(data, dict) else {}

    async def hold_policy(self, show_id: str) -> dict:
        data = await self._get(f"/inventory/api/shows/{show_id}/hold-policy")
        return data if isinstance(data, dict) else {}

    async def queue_active(self, show_id: str) -> dict:
        data = await self._get(f"/inventory/api/queue/{show_id}/active")
        return data if isinstance(data, dict) else {}

    async def movies(self) -> list:
        data = await self._get("/catalog/api/movies")
        return data if isinstance(data, list) else []

    async def venues(self) -> list:
        data = await self._get("/catalog/api/venues")
        return data if isinstance(data, list) else []
