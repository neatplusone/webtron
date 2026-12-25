"""Shopify fetcher — detect Shopify stores, use product JSON endpoint."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from tracker.fetchers.base import BaseFetcher
from tracker.fetchers.http import HttpFetcher, http_status_error
from tracker.netguard import public_client
from tracker.models import FetchResult

_http_fetcher = HttpFetcher()

# Statuses Shopify's bot protection answers plain HTTP clients with (430 is Shopify's
# "security rejection"). A real browser usually gets through, so retry in one.
_BLOCKED_STATUSES = {403, 429, 430}


class ShopifyFetcher(BaseFetcher):
    name = "shopify"

    async def detect(self, url: str) -> bool:
        """Check if URL is a Shopify store."""
        try:
            from urllib.parse import urlparse
            parsed = urlparse(url)
            base = f"{parsed.scheme}://{parsed.netloc}"
            async with public_client(timeout=10, follow_redirects=True) as client:
                resp = await client.get(f"{base}/meta.json")
                if resp.status_code == 200:
                    data = resp.json()
                    return "shopify" in str(data).lower()
        except Exception:
            pass
        return False

    async def _fetch_product_json(self, url: str, config: dict | None = None) -> FetchResult | None:
        """Try to fetch /products/{handle}.json directly."""
        from urllib.parse import urlparse
        parsed = urlparse(url)
        path = parsed.path.rstrip("/")

        # Extract handle from URL like /products/some-product
        if "/products/" in path:
            handle = path.split("/products/")[-1].split("/")[0].split("?")[0]
        else:
            return None

        json_url = f"{parsed.scheme}://{parsed.netloc}/products/{handle}.json"
        now = datetime.now(timezone.utc).isoformat()

        try:
            async with public_client(timeout=15, follow_redirects=True) as client:
                resp = await client.get(json_url)
                if resp.status_code == 200:
                    return FetchResult(
                        url=json_url, status_code=200,
                        html=resp.text, headers=dict(resp.headers),
                        fetched_at=now,
                    )
                status = resp.status_code
        except Exception as e:
            return FetchResult(url=json_url, status_code=0, fetched_at=now,
                               error=f"Product data: {e}")

        error = f"Product data: {http_status_error(status) or f'HTTP {status}'}"
        if status in _BLOCKED_STATUSES:
            browser = await self._fetch_json_in_browser(url, json_url, config or {})
            if browser.html:
                return browser
            error += f"; browser retry: {browser.error}"
        return FetchResult(url=json_url, status_code=status, fetched_at=now, error=error)

    @staticmethod
    async def _fetch_json_in_browser(url: str, json_url: str, config: dict) -> FetchResult:
        """Load the product page in headless Chromium, then request the JSON from it."""
        from tracker.fetchers import get_fetcher  # late: the registry imports this module
        result = await get_fetcher("playwright").fetch(url, {
            "item_id": config.get("item_id"), "proxy": config.get("proxy"),
            "in_page_fetch": json_url,
        })
        if result.error:
            return FetchResult(url=json_url, status_code=result.status_code,
                               fetched_at=result.fetched_at, error=result.error)
        return FetchResult(url=json_url, status_code=200, html=result.json_data,
                           fetched_at=result.fetched_at, page_html=result.html,
                           error=None if result.json_data else "no product data")

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        config = config or {}

        # Fetch JSON and HTML in parallel so the extractor gets structured
        # variant data (from JSON) while the universal sniffer can find stock
        # counts in the real HTML page.
        json_result, html_result = await asyncio.gather(
            self._fetch_product_json(url, config),
            _http_fetcher.fetch(url, config),
            return_exceptions=True,
        )

        if isinstance(json_result, Exception):
            json_result = None
        if isinstance(html_result, Exception):
            html_result = None

        # Both succeeded — combine: HTML in .html, JSON in .json_data
        if json_result and not json_result.error and html_result and not html_result.error:
            html_result.json_data = json_result.html
            return html_result

        # JSON only — keep current behaviour (JSON in .html) + copy to .json_data
        if json_result and not json_result.error:
            json_result.json_data = json_result.html
            if json_result.page_html:  # the browser fallback loaded the real page too
                json_result.html = json_result.page_html
            return json_result

        # HTML only: the extractor falls back to the page's LD+JSON, unless a variant is
        # pinned (the page price is the default variant's, so it would be the wrong one).
        if html_result and not html_result.error:
            return html_result

        errors = [r.error for r in (json_result, html_result) if r is not None and r.error]
        now = datetime.now(timezone.utc).isoformat()
        return FetchResult(url=url, status_code=0, fetched_at=now,
                           error="; ".join(errors) or "Both JSON and HTML fetches failed")
