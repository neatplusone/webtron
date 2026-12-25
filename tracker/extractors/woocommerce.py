"""WooCommerce-specific extractor — companion to WooCommerceFetcher."""

from __future__ import annotations

import json

from tracker.extractors.base import BaseExtractor
from tracker.extractors.ld_json import LdJsonExtractor
from tracker.models import FetchResult, ExtractResult

_ld_json = LdJsonExtractor()


def _format_price(prices: dict) -> str | None:
    """Convert WC Store API minor-unit price to decimal string."""
    raw = prices.get("price")
    if raw is None:
        return None
    try:
        minor_unit = int(prices.get("currency_minor_unit", 2))
        return str(int(raw) / (10 ** minor_unit))
    except (ValueError, TypeError):
        return str(raw)


class WooCommerceExtractor(BaseExtractor):
    name = "woocommerce"

    async def extract(self, fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
        config = config or {}
        raw = fetch_result.json_data or fetch_result.html
        if not raw:
            return ExtractResult(extractor_used=self.name)

        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return await _ld_json.extract(fetch_result, config)

        # Variable product with fetched variation details
        variation_details = data.get("_variation_details", [])
        if variation_details:
            variant_idx = config.get("variant_index", 0)
            variant = variation_details[min(variant_idx, len(variation_details) - 1)]
            return self._extract_from_product(variant, data)

        # Simple product or no variations fetched
        return self._extract_from_product(data, data)

    def _extract_from_product(self, product: dict, parent: dict) -> ExtractResult:
        """Extract price/currency/availability from a WC Store API product or variation."""
        prices = product.get("prices", {})
        price = _format_price(prices)
        if price is None:
            return ExtractResult(extractor_used=self.name)

        extra = {}
        currency = prices.get("currency_code")
        if currency:
            from tracker.extractors.currency import normalize_currency
            iso = normalize_currency(currency)
            if iso:
                extra["currency"] = iso

        if product.get("is_in_stock") is False:
            extra["availability"] = "OutOfStock"
        elif product.get("is_in_stock") is True:
            extra["availability"] = "InStock"

        low_stock = product.get("low_stock_remaining")
        if low_stock is not None:
            extra["stock"] = str(low_stock)

        # Include variation label if present
        variation_label = product.get("variation")
        if variation_label:
            extra["variant"] = variation_label

        return ExtractResult(
            value=price,
            raw_match=json.dumps(product.get("prices", {}))[:500],
            extractor_used=self.name,
            confidence=0.95,
            extra=extra,
        )
