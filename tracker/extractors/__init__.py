"""Extractor registry and auto-extraction."""

from __future__ import annotations

import json

from tracker.extractors.base import BaseExtractor
from tracker.extractors.ld_json import LdJsonExtractor, find_ld_json_blocks
from tracker.extractors.css_selector import CssSelectorExtractor
from tracker.extractors.json_path import JsonPathExtractor
from tracker.extractors.shopify import ShopifyExtractor
from tracker.extractors.woocommerce import WooCommerceExtractor
from tracker.extractors.availability import sniff_availability
from tracker.models import FetchResult, ExtractResult

EXTRACTORS: dict[str, type[BaseExtractor]] = {
    "ld_json": LdJsonExtractor,
    "css_selector": CssSelectorExtractor,
    "json_path": JsonPathExtractor,
    "shopify": ShopifyExtractor,
    "woocommerce": WooCommerceExtractor,
}

try:
    from tracker.extractors.pdf import PdfExtractor
    EXTRACTORS["pdf"] = PdfExtractor
except ImportError:
    pass

try:
    from tracker.extractors.jq import JqExtractor
    EXTRACTORS["jq"] = JqExtractor
except ImportError:
    pass


def _enrich_currency(result: ExtractResult, html: str) -> None:
    """If the extractor didn't find currency, try sniffing HTML meta tags."""
    if "currency" in result.extra:
        return
    from tracker.extractors.currency import sniff_currency
    currency = sniff_currency(html)
    if currency:
        result.extra["currency"] = currency


def _find_ld_product(html: str) -> dict | None:
    """Parse LD+JSON blocks in HTML and return the first Product schema found."""
    _ld = LdJsonExtractor()
    for block in find_ld_json_blocks(html):
        try:
            data = json.loads(block.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        product = _ld._find_product(data)
        if product:
            return product
    return None


def _enrich_availability(result: ExtractResult, html: str) -> None:
    """Enrich with stock/availability from reliable sources only."""
    if "stock" in result.extra:
        return

    # 1. HTML sniffer — microdata and numeric stock counts (reliable)
    sniffed = sniff_availability(html)
    if sniffed:
        if "stock" in sniffed:
            result.extra["stock"] = sniffed["stock"]
            return
        if "availability" in sniffed and "availability" not in result.extra:
            result.extra["availability"] = sniffed["availability"]
            return

    # 2. LD+JSON offers.availability (structured fallback)
    if "availability" not in result.extra:
        product = _find_ld_product(html)
        if product:
            avail = LdJsonExtractor()._extract_availability(product)
            if avail:
                result.extra["availability"] = avail


async def auto_extract(fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
    """Try LD+JSON first, then fall back to configured extractor."""
    config = config or {}
    extractor_type = config.get("type", "")
    currency_override = config.get("currency_override")

    # Always try LD+JSON first unless explicitly using another type
    # Skip for shopify — it has its own structured JSON with variant_index support
    # Skip for content mode — we want full page text, not structured product data
    if extractor_type not in ("ld_json", "shopify", "woocommerce") and config.get("tracking_mode") != "content":
        ld = LdJsonExtractor()
        result = await ld.extract(fetch_result, config)
        if result.value is not None:
            if fetch_result.html:
                _enrich_availability(result, fetch_result.html)
                _enrich_currency(result, fetch_result.html)
            if currency_override:
                result.extra["currency"] = currency_override
            return result

    # Use configured extractor
    if extractor_type in EXTRACTORS:
        ext = EXTRACTORS[extractor_type]()
        result = await ext.extract(fetch_result, config)
        if result.value is not None and fetch_result.html:
            _enrich_availability(result, fetch_result.html)
            if config.get("tracking_mode") != "content":
                _enrich_currency(result, fetch_result.html)
        if currency_override:
            result.extra["currency"] = currency_override
        return result

    # Content mode fallback — extract full visible page text
    if config.get("tracking_mode") == "content" and fetch_result.html:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(fetch_result.html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)
        if text:
            return ExtractResult(value=text, extractor_used="content_text", confidence=0.5)

    # If no type configured, we already tried ld_json
    return ExtractResult(extractor_used="auto")


def get_extractor(name: str) -> BaseExtractor:
    cls = EXTRACTORS.get(name)
    if cls is None:
        raise ValueError(f"Unknown extractor: {name}")
    return cls()


__all__ = ["EXTRACTORS", "auto_extract", "get_extractor", "BaseExtractor"]
