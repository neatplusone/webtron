"""Base fetcher interface."""

from __future__ import annotations

from urllib.parse import urlparse

from tracker.models import FetchResult


def require_web_url(url: str) -> None:
    """Raise ValueError unless url is http(s) with a host (blocks file:, data:, etc.)."""
    p = urlparse(url or "")
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise ValueError("Only http(s) URLs are allowed")


class BaseFetcher:
    """Abstract fetcher — subclasses implement fetch()."""

    name: str = "base"

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        raise NotImplementedError
