"""Shared HTTP client: identifies itself, spaces requests per host, retries transient failures with backoff."""
from __future__ import annotations

import logging
import random
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .config import settings

log = logging.getLogger(__name__)

RETRYABLE = {408, 425, 429, 500, 502, 503, 504}
MIN_INTERVAL = {  # seconds between requests to one host, well under each provider's published limit
    "gamma-api.polymarket.com": 0.1,  # published limit: 500 requests per 10 seconds
    "api.pandascore.co": 4.0,  # free plan: 1,000 requests/hour
    "www.kaggle.com": 2.0,
}


class SourceError(RuntimeError):
    """An upstream feed failed or returned something we will not trust."""


class Http:
    def __init__(self, transport: httpx.BaseTransport | None = None, sleep=time.sleep):
        self._client = httpx.Client(timeout=settings.http_timeout, follow_redirects=True, transport=transport,
                                    headers={"User-Agent": settings.user_agent, "Accept-Encoding": "gzip"})
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _wait_turn(self, host: str) -> None:
        with self._lock:
            gap = MIN_INTERVAL.get(host, 0.5) - (time.monotonic() - self._last.get(host, -1e9))
            if gap > 0:
                self._sleep(gap)
            self._last[host] = time.monotonic()

    def _attempts(self, url: str, call):
        host = urlsplit(url).netloc
        for attempt in range(settings.http_retries + 1):
            self._wait_turn(host)
            wait = min(60.0, 1.5 * 2 ** attempt) * random.uniform(0.8, 1.2)
            try:
                return call()
            except httpx.HTTPStatusError as e:
                code = e.response.status_code
                if code not in RETRYABLE or attempt == settings.http_retries:
                    raise SourceError(f"{host} answered HTTP {code}") from e
                retry_after = e.response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    wait = min(300.0, float(retry_after))
                reason = f"HTTP {code}"
            except httpx.TransportError as e:
                if attempt == settings.http_retries:
                    raise SourceError(f"{host} unreachable: {type(e).__name__}") from e
                reason = type(e).__name__
            log.warning("%s: %s, retry %d in %.1fs", host, reason, attempt + 1, wait)
            self._sleep(wait)

    def json(self, url: str, params: dict | None = None, headers: dict | None = None):
        def call():
            r = self._client.get(url, params=params, headers=headers)
            r.raise_for_status()
            try:
                return r.json()
            except ValueError as e:
                raise SourceError(f"{urlsplit(url).netloc} returned invalid JSON") from e
        return self._attempts(url, call)

    def download(self, url: str, dest: Path) -> None:
        """Download to a temporary name first, so a broken transfer never replaces a good file."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")

        def call():
            with self._client.stream("GET", url) as r:
                r.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
        self._attempts(url, call)
        tmp.replace(dest)
