"""WooCommerce fetcher — detect WC stores, use Store API for product data."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from tracker.fetchers.base import BaseFetcher
from tracker.fetchers.http import HttpFetcher
from tracker.netguard import public_client
from tracker.models import FetchResult

_http_fetcher = HttpFetcher()

# Common WooCommerce product URL patterns
_PRODUCT_SLUG_RE = re.compile(r'/(?:product|produktas|produit|produkt|producto|prodotto)/([^/?#]+)')


class WooCommerceFetcher(BaseFetcher):
    name = "woocommerce"

    async def detect(self, url: str) -> bool:
        """Check if URL belongs to a WooCommerce store."""
        try:
            parsed = urlparse(url)
            base = f"{parsed.scheme}://{parsed.netloc}"
            # Find the wp-json base — may be behind a subdirectory
            # Try common prefixes: the path up to /product or just the netloc
            prefixes = [base]
            path = parsed.path
            # e.g. /elparduotuve/produktas/11601/ → try /elparduotuve as prefix
            slug_match = _PRODUCT_SLUG_RE.search(path)
            if slug_match:
                prefix_path = path[:slug_match.start()]
                if prefix_path and prefix_path != '/':
                    prefixes.insert(0, base + prefix_path.rstrip('/'))

            async with public_client(timeout=10, follow_redirects=True) as client:
                for prefix in prefixes:
                    try:
                        resp = await client.get(f"{prefix}/wp-json/wc/store/v1")
                        if resp.status_code == 200:
                            data = resp.json()
                            if isinstance(data, dict) and data.get("routes"):
                                return True
                    except Exception:
                        continue
        except Exception:
            pass
        return False

    def _find_api_base(self, url: str) -> list[str]:
        """Return candidate Store API base URLs."""
        parsed = urlparse(url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        candidates = []
        slug_match = _PRODUCT_SLUG_RE.search(parsed.path)
        if slug_match:
            prefix_path = parsed.path[:slug_match.start()]
            if prefix_path and prefix_path != '/':
                candidates.append(base + prefix_path.rstrip('/') + '/wp-json/wc/store/v1')
        candidates.append(base + '/wp-json/wc/store/v1')
        return candidates

    def _extract_slug(self, url: str) -> str | None:
        """Extract product slug from URL."""
        m = _PRODUCT_SLUG_RE.search(url)
        return m.group(1) if m else None

    @staticmethod
    def _extract_product_id_from_html(html: str) -> int | None:
        """Extract WooCommerce product ID from page HTML."""
        # data-product_id="NNN"
        m = re.search(r'data-product_id=["\'](\d+)', html)
        if m:
            return int(m.group(1))
        # "productId":NNN or "product_id":NNN
        m = re.search(r'"product(?:_id|Id)"\s*:\s*(\d+)', html)
        if m:
            return int(m.group(1))
        # body class with postid-NNN or post-NNN
        m = re.search(r'class="[^"]*\bpostid-(\d+)', html)
        if m:
            return int(m.group(1))
        m = re.search(r'class="[^"]*\bpost-(\d+)', html)
        if m:
            return int(m.group(1))
        return None

    async def _fetch_store_api(self, api_bases: list[str], product_id: int) -> dict | None:
        """Fetch product JSON from WC Store API."""
        async with public_client(timeout=15, follow_redirects=True) as client:
            for api_base in api_bases:
                try:
                    resp = await client.get(f"{api_base}/products/{product_id}")
                    if resp.status_code == 200:
                        return resp.json()
                except Exception:
                    continue
        return None

    async def _fetch_variations(self, api_bases: list[str], variation_ids: list[int]) -> list[dict]:
        """Fetch variation details in parallel."""
        async with public_client(timeout=15, follow_redirects=True) as client:
            async def _get(vid: int) -> dict | None:
                for api_base in api_bases:
                    try:
                        resp = await client.get(f"{api_base}/products/{vid}")
                        if resp.status_code == 200:
                            return resp.json()
                    except Exception:
                        continue
                return None

            results = await asyncio.gather(*[_get(vid) for vid in variation_ids],
                                           return_exceptions=True)
            return [r for r in results if isinstance(r, dict)]

    async def fetch(self, url: str, config: dict | None = None) -> FetchResult:
        config = config or {}
        now = datetime.now(timezone.utc).isoformat()
        api_bases = self._find_api_base(url)
        slug = self._extract_slug(url)

        # Fetch HTML page to get product ID and for availability sniffing
        html_result = await _http_fetcher.fetch(url, config)

        product_id = None
        if html_result and not html_result.error and html_result.html:
            product_id = self._extract_product_id_from_html(html_result.html)

        # If slug looks numeric, try it directly
        if not product_id and slug:
            try:
                product_id = int(slug)
            except ValueError:
                pass

        if not product_id:
            # Return HTML result as fallback — LD+JSON extractor can still work
            return html_result or FetchResult(
                url=url, status_code=0, fetched_at=now,
                error="Could not determine WooCommerce product ID",
            )

        # Fetch product data from Store API
        product_data = await self._fetch_store_api(api_bases, product_id)
        if not product_data:
            return html_result or FetchResult(
                url=url, status_code=0, fetched_at=now,
                error="WooCommerce Store API unavailable",
            )

        # Fetch variation details if product has variations
        variations = product_data.get("variations", [])
        if variations:
            variation_ids = [v["id"] for v in variations if "id" in v]
            variation_details = await self._fetch_variations(api_bases, variation_ids)
            product_data["_variation_details"] = variation_details

        # Combine: HTML for page content, json_data for structured product data
        result = html_result or FetchResult(url=url, status_code=200, fetched_at=now)
        result.json_data = json.dumps(product_data)
        return result
