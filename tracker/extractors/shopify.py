"""Shopify-specific extractor — companion to ShopifyFetcher."""

from __future__ import annotations

import json

from tracker.extractors.base import BaseExtractor
from tracker.extractors.ld_json import LdJsonExtractor
from tracker.models import FetchResult, ExtractResult

_ld_json = LdJsonExtractor()


def pinned_variant(config: dict) -> bool:
    """True when the item tracks one specific variant rather than the product's default."""
    return bool(config.get("variant_id")) or int(config.get("variant_index") or 0) > 0


def _variant_label(config: dict) -> str:
    return config.get("variant_title") or (
        f"variant {config['variant_id']}" if config.get("variant_id")
        else f"variant #{int(config.get('variant_index') or 0) + 1}")


def _select_variant(variants: list, config: dict) -> tuple[dict | None, str | None]:
    """The configured variant, or an error. Never substitutes a different variant."""
    variant_id = config.get("variant_id")
    if variant_id:
        for v in variants:
            if str(v.get("id")) == str(variant_id):
                return v, None
        return None, f"{_variant_label(config)} is no longer listed for this product"
    idx = int(config.get("variant_index") or 0)
    if 0 <= idx < len(variants):
        return variants[idx], None
    return None, f"{_variant_label(config)} is no longer listed for this product"


class ShopifyExtractor(BaseExtractor):
    name = "shopify"

    async def extract(self, fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
        config = config or {}
        data_text = fetch_result.json_data
        if not data_text and fetch_result.html.lstrip().startswith("{"):
            data_text = fetch_result.html  # older callers put the JSON in .html

        product = None
        if data_text:
            try:
                data = json.loads(data_text)
                product = data.get("product", data) if isinstance(data, dict) else None
            except (json.JSONDecodeError, ValueError):
                product = None

        if product is None:
            if pinned_variant(config):
                # The page's own price (LD+JSON) belongs to the default variant, so using
                # it would silently swap in another product configuration.
                return ExtractResult(
                    extractor_used=self.name,
                    error=f"Product data unavailable; can't read {_variant_label(config)}",
                )
            return await _ld_json.extract(fetch_result, config)

        variants = product.get("variants") or []
        if variants:
            variant, error = _select_variant(variants, config)
            if error:
                return ExtractResult(extractor_used=self.name, error=error)
            price = variant.get("price")
            if price is None:
                return ExtractResult(extractor_used=self.name,
                                     error=f"No price for {_variant_label(config)}")
            extra = {"variant": str(variant.get("title") or ""), "variant_id": str(variant.get("id") or "")}
            stock = variant.get("inventory_quantity")
            if stock is not None:
                extra["stock"] = str(stock)
            currency = product.get("currency") or variant.get("price_currency")
            if currency:
                from tracker.extractors.currency import normalize_currency
                iso = normalize_currency(currency)
                if iso:
                    extra["currency"] = iso
            return ExtractResult(
                value=str(price),
                raw_match=json.dumps(variant)[:500],
                extractor_used=self.name,
                confidence=0.95,
                extra=extra,
            )

        if pinned_variant(config):
            return ExtractResult(extractor_used=self.name,
                                 error=f"Product data lists no variants; can't read {_variant_label(config)}")
        # Top-level price fields (no variant list)
        for key in ("price", "price_min", "compare_at_price"):
            val = product.get(key)
            if val is not None:
                return ExtractResult(
                    value=str(val), raw_match=str(val),
                    extractor_used=self.name, confidence=0.9,
                )
        return await _ld_json.extract(fetch_result, config)
