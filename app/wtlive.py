"""Async client for the undocumented WT Live JSON API.

Everything the official frontend does goes through POST endpoints under
https://live.warthunder.com/api/.  The useful ones for us:

  /api/feed/get_regular/   feed/search  (content=camouflage, vehicle=<unit id>,
                                         sort=date|rating|downloads|comments,
                                         period=<days>, searchString=#tag, page=N)
  /api/posts/get/          single post  (lang_group=<id>, language=en)

Post objects carry description HTML, images (CDN), the file (zip link + size)
and counters.  The `vehicle=` filter is what the site UI never exposes (only the
wiki links to it) and is the backbone of this app.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

log = logging.getLogger("wtlive.client")

BASE = "https://live.warthunder.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class WTLiveError(Exception):
    pass


class WTLive:
    def __init__(self, request_interval: float = 0.25) -> None:
        self.request_interval = float(request_interval)
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._next_slot = 0.0
        self.requests = 0
        self.errors = 0

    async def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers={
                    "User-Agent": UA,
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": BASE + "/feed/camouflages/",
                    "Origin": BASE,
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Accept-Language": "en",
                },
                timeout=httpx.Timeout(60.0, connect=20.0),
                follow_redirects=True,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    async def _throttle(self) -> None:
        loop = asyncio.get_running_loop()
        async with self._lock:
            now = loop.time()
            wait = max(0.0, self._next_slot - now)
            self._next_slot = max(now, self._next_slot) + self.request_interval
        if wait > 0:
            await asyncio.sleep(wait)

    async def _post(self, path: str, data: dict[str, Any]) -> Any:
        client = await self.client()
        backoff = 2.0
        for attempt in range(5):
            await self._throttle()
            self.requests += 1
            try:
                r = await client.post(BASE + path, data=data)
            except httpx.HTTPError as e:
                self.errors += 1
                log.warning("WT Live %s network error: %s", path, e)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                self.errors += 1
                retry_after = r.headers.get("Retry-After")
                delay = float(retry_after) if retry_after and retry_after.isdigit() else backoff
                log.warning("WT Live %s -> %s, sleeping %.0fs", path, r.status_code, delay)
                await asyncio.sleep(delay)
                backoff = min(backoff * 2, 90)
                continue
            if r.status_code >= 400:
                self.errors += 1
                raise WTLiveError(f"{path} -> HTTP {r.status_code}")
            try:
                return r.json()
            except ValueError as e:
                self.errors += 1
                raise WTLiveError(f"{path} -> non-JSON response ({r.text[:80]!r})") from e
        raise WTLiveError(f"{path} -> giving up after retries")

    async def feed(
        self,
        *,
        content: str = "camouflage",
        vehicle: str | None = None,
        sort: str = "date",
        period: int | None = None,
        page: int = 0,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        data = {
            "content": content,
            "sort": sort,
            "user": "",
            "period": "" if period is None else int(period),
            "searchString": search or "",
            "page": int(page),
            "featured": "false",
            "subtype": "all",
        }
        if vehicle:
            data["vehicle"] = vehicle
        res = await self._post("/api/feed/get_regular/", data)
        if not isinstance(res, dict) or res.get("status") != "OK":
            msg = res.get("msg") if isinstance(res, dict) else res
            raise WTLiveError(f"feed error: {msg}")
        lst = (res.get("data") or {}).get("list") or []
        return lst if isinstance(lst, list) else []

    async def post(self, lang_group: int | str, language: str = "en") -> dict[str, Any]:
        res = await self._post("/api/posts/get/", {"lang_group": int(lang_group), "language": language})
        if not isinstance(res, dict) or res.get("hidden"):
            raise WTLiveError("post unavailable")
        return res
