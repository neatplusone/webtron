"""LD+JSON extractor — parse structured data from Product schema."""

from __future__ import annotations

import json
import re

from tracker.extractors.base import BaseExtractor
from tracker.models import FetchResult, ExtractResult

_LD_TYPE_RE = re.compile(r'type\s*=\s*["\']application/ld\+json["\']', re.IGNORECASE)
_SCRIPT_OPEN_RE = re.compile(r"<script", re.IGNORECASE)
_SCRIPT_CLOSE_RE = re.compile(r"</script", re.IGNORECASE)


def find_ld_json_blocks(html: str) -> list[str]:
    """Return the bodies of <script type="application/ld+json"> blocks.

    A forward-only scan instead of a regex: the old pattern rescanned to the end of
    the page from every unterminated '<script', which is quadratic on hostile HTML.
    """
    blocks, pos = [], 0
    while True:
        m_open = _SCRIPT_OPEN_RE.search(html, pos)
        if not m_open:
            break
        tag_end = html.find(">", m_open.end())
        if tag_end == -1:
            break
        m_close = _SCRIPT_CLOSE_RE.search(html, tag_end)
        if not m_close:
            break
        if _LD_TYPE_RE.search(html, m_open.start(), tag_end):
            blocks.append(html[tag_end + 1:m_close.start()])
        pos = m_close.end()
    return blocks


class LdJsonExtractor(BaseExtractor):
    name = "ld_json"

    async def extract(self, fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
        html = fetch_result.html
        if not html:
            return ExtractResult(extractor_used=self.name)

        for block in find_ld_json_blocks(html):
            try:
                data = json.loads(block.strip())
            except (json.JSONDecodeError, ValueError):
                continue

            product = self._find_product(data)
            if product:
                price = self._extract_price(product)
                if price is not None:
                    availability = self._extract_availability(product)
                    currency = self._extract_currency(product)
                    extra = {}
                    if availability:
                        extra["availability"] = availability
                    if currency:
                        extra["currency"] = currency
                    return ExtractResult(
                        value=str(price),
                        raw_match=json.dumps(product)[:500],
                        extractor_used=self.name,
                        confidence=0.9,
                        extra=extra,
                    )

        return ExtractResult(extractor_used=self.name)

    def _find_product(self, data) -> dict | None:
        """Recursively search for Product schema."""
        if isinstance(data, list):
            for item in data:
                result = self._find_product(item)
                if result:
                    return result
            return None
        if isinstance(data, dict):
            t = data.get("@type", "")
            types = t if isinstance(t, list) else [t]
            if "Product" in types:
                return data
            # Check @graph
            if "@graph" in data:
                return self._find_product(data["@graph"])
        return None

    def _extract_availability(self, product: dict) -> str | None:
        """Extract availability status from Product schema offers."""
        offers = product.get("offers", product)
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if isinstance(offers, dict):
            avail = offers.get("availability", "")
            if avail:
                # Strip schema.org URL prefix, e.g. "https://schema.org/InStock" -> "InStock"
                return avail.rsplit("/", 1)[-1]
        return None

    def _extract_currency(self, product: dict) -> str | None:
        """Extract currency code from Product schema offers."""
        from tracker.extractors.currency import normalize_currency
        offers = product.get("offers", product)
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if isinstance(offers, dict):
            code = offers.get("priceCurrency", "")
            if code:
                return normalize_currency(code)
        return None

    def _extract_price(self, product: dict) -> float | None:
        """Extract price from Product schema offers."""
        offers = product.get("offers", product)
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if isinstance(offers, dict):
            for key in ("price", "lowPrice", "highPrice"):
                val = offers.get(key)
                if val is not None:
                    try:
                        return float(val)
                    except (ValueError, TypeError):
                        continue
        return None
