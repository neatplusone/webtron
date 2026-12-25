"""HTTP fetcher — httpx async client with ETag/304 and cookie persistence."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import httpx

from tracker.fetchers.base import BaseFetcher
from tracker.netguard import guard_proxy_url, public_client
from tracker.models import FetchResult

COOKIE_DIR = "data/cookies"


# Remote pages are fully buffered in memory, so refuse anything larger than this.
MAX_BODY_BYTES = 20 * 1024 * 1024


async def read_capped(resp: httpx.Response) -> bytes:
    """Read a streamed body, failing once it (decompressed) exceeds MAX_BODY_BYTES."""
    declared = resp.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ValueError(f"Response too large ({declared} bytes)")
    chunks, size = [], 0
    async for chunk in resp.aiter_bytes():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise ValueError(f"Response exceeds {MAX_BODY_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def http_status_error(status: int) -> str | None:
    """Error for responses that carry no usable page: rate limits and server errors.

    Recording these as successful checks stores the error page (or no value at all),
    which then shows up as fake price or stock changes.
    """
    if status == 429:
        return "Rate limited by the site (HTTP 429 Too Many Requests)"
    if status >= 500:
        return f"Site error (HTTP {status})"
    return None


class HttpFetcher(BaseFetcher):
    name = "http"

    def __init__(self) -> None:
        self._clients: dict[str, httpx.AsyncClient] = {}

    async def _get_client(
        self, item_id: str | None = None, proxy: str | None = None,
    ) -> httpx.AsyncClient:
        key = f"{item_id or '_default'}|{proxy or ''}"
        if key not in self._clients:
            cookies = self._load_cookies(item_id)
            kwargs: dict = dict(
                cookies=cookies,
                follow_redirects=True,
                timeout=30.0,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=5),
            )
            # An item proxy is chained behind the guard proxy, which checks destinations.
            guard = await guard_proxy_url(proxy) if proxy else None
            self._clients[key] = public_client(guard_proxy=guard, **kwargs)
        return self._clients[key]

    def _cookie_path(self, item_id: str | None) -> str | None:
        if not item_id:
            return None
        return os.path.join(COOKIE_DIR, f"{item_id}.json")

    def _load_cookies(self, item_id: str | None) -> httpx.Cookies:
        path = self._cookie_path(item_id)
        if path and os.path.exists(path):
            try:
                with open(path) as f:
                    data = json.load(f)
                cookies = httpx.Cookies()
                if isinstance(data, list):
                    for entry in data:
                        cookies.set(entry["name"], entry["value"],
                                    domain=entry.get("domain", ""), path=entry.get("path", "/"))
                elif isinstance(data, dict):
                    for name, value in data.items():
                        cookies.set(name, value)
                return cookies
            except (json.JSONDecodeError, KeyError, TypeError, OSError):
                pass
        return httpx.Cookies()

    def _save_cookies(self, item_id: str | None, client: httpx.AsyncClient) -> None:
        path = self._cookie_path(item_id)
        if not path:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        jar = [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
            for c in client.cookies.jar
        ]
        with open(path, "w") as f:
            json.dump(jar, f)

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        config = config or {}
        item_id = config.get("item_id")
        proxy_url = config.get("proxy")
        try:
            client = await self._get_client(item_id, proxy=proxy_url)
        except ValueError as e:
            return FetchResult(url=url, status_code=0, error=str(e) or type(e).__name__,
                               fetched_at=datetime.now(timezone.utc).isoformat())

        headers = {"User-Agent": config.get("user_agent", "Webtron/0.1")}
        headers.update(config.get("headers", {}))
        # Merge per-item request_headers (Key: Value dict)
        headers.update(config.get("request_headers", {}))

        # ETag / Last-Modified support
        if config.get("etag"):
            headers["If-None-Match"] = config["etag"]
        if config.get("last_modified"):
            headers["If-Modified-Since"] = config["last_modified"]

        method = config.get("request_method", "GET").upper()
        body = config.get("request_body", "") or None

        now = datetime.now(timezone.utc).isoformat()
        try:
            async with client.stream(method, url, headers=headers, content=body) as resp:
                self._save_cookies(item_id, client)

                if resp.status_code == 304:
                    return FetchResult(
                        url=url, status_code=304, html="",
                        headers=dict(resp.headers), fetched_at=now,
                    )

                raw = await read_capped(resp)
                try:
                    text = raw.decode(resp.charset_encoding or "utf-8", errors="replace")
                except LookupError:
                    text = raw.decode("utf-8", errors="replace")

            return FetchResult(
                url=url, status_code=resp.status_code,
                html=text, headers=dict(resp.headers), fetched_at=now,
                error=http_status_error(resp.status_code),
            )
        except Exception as e:
            return FetchResult(url=url, status_code=0, fetched_at=now, error=str(e) or type(e).__name__)

    async def close(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()
