from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

DATA_API = "https://data-api.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"

USER_AGENT = "super-duper-meme/0.1 (+https://github.com/sugarbeargamez/super-duper-meme)"


class PolymarketError(Exception):
    pass


class _Throttle:
    """Token-bucket throttle, ~rate req/s with small burst."""

    def __init__(self, rate: float = 25.0, burst: int = 10) -> None:
        self.rate = rate
        self.capacity = burst
        self._tokens = float(burst)
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last
            self._last = now
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
            if self._tokens < 1.0:
                wait = (1.0 - self._tokens) / self.rate
                await asyncio.sleep(wait)
                self._tokens = 0.0
            else:
                self._tokens -= 1.0


class PolymarketClient:
    """Shared async HTTP client with throttling, retries, and on-disk JSON cache.

    Cache key is sha256 of `(method, url, sorted-query)`. TTL is per-call.
    """

    def __init__(
        self,
        cache_dir: Path,
        *,
        no_cache: bool = False,
        rate_per_second: float = 25.0,
        concurrency: int = 10,
        timeout: float = 30.0,
    ) -> None:
        self.cache_dir = cache_dir
        self.no_cache = no_cache
        if not no_cache:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        self._throttle = _Throttle(rate=rate_per_second, burst=10)
        self._sem = asyncio.Semaphore(concurrency)

    async def __aenter__(self) -> "PolymarketClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    def _cache_path(self, method: str, url: str, params: dict[str, Any] | None) -> Path:
        norm = json.dumps(
            {"m": method.upper(), "u": url, "p": _normalize_params(params)},
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, path: Path, ttl: int) -> Any | None:
        if self.no_cache or ttl <= 0:
            return None
        try:
            stat = path.stat()
        except FileNotFoundError:
            return None
        if (time.time() - stat.st_mtime) > ttl:
            return None
        try:
            with path.open("r", encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, json.JSONDecodeError):
            return None

    def _write_cache(self, path: Path, payload: Any) -> None:
        if self.no_cache:
            return
        tmp = path.with_suffix(".json.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            tmp.replace(path)
        except OSError:
            pass

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        cache_ttl: int = 0,
    ) -> Any:
        cache_path = self._cache_path("GET", url, params)
        cached = self._read_cache(cache_path, cache_ttl)
        if cached is not None:
            return cached

        async def _do() -> Any:
            await self._throttle.acquire()
            async with self._sem:
                resp = await self._client.get(url, params=_clean_params(params))
            if resp.status_code == 429 or resp.status_code >= 500:
                resp.raise_for_status()
            if resp.status_code >= 400:
                raise PolymarketError(
                    f"GET {url} -> {resp.status_code}: {resp.text[:200]}"
                )
            return resp.json()

        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(5),
            wait=wait_exponential_jitter(initial=1, max=16),
            retry=retry_if_exception_type((httpx.HTTPError,)),
            reraise=True,
        ):
            with attempt:
                payload = await _do()

        self._write_cache(cache_path, payload)
        return payload

    async def paginate(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        cache_ttl: int = 0,
        page_size: int = 500,
        max_records: int = 2000,
    ) -> list[Any]:
        """GET an endpoint that uses limit/offset pagination."""
        out: list[Any] = []
        offset = 0
        while len(out) < max_records:
            page_params = dict(params or {})
            page_params["limit"] = page_size
            page_params["offset"] = offset
            page = await self.get_json(url, params=page_params, cache_ttl=cache_ttl)
            if not isinstance(page, list):
                # Some endpoints wrap results: try .data / .results
                if isinstance(page, dict):
                    for key in ("data", "results", "items"):
                        if key in page and isinstance(page[key], list):
                            page = page[key]
                            break
                    else:
                        return out
                else:
                    return out
            if not page:
                break
            out.extend(page)
            if len(page) < page_size:
                break
            offset += page_size
        return out[:max_records]


def _normalize_params(params: dict[str, Any] | None) -> list[list[Any]]:
    if not params:
        return []
    return sorted(
        [k, v] for k, v in params.items() if v is not None
    )


def _clean_params(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    return {k: v for k, v in params.items() if v is not None}
