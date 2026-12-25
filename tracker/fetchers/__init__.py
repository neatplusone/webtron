"""Fetcher registry."""

from __future__ import annotations

from tracker.fetchers.base import BaseFetcher
from tracker.fetchers.http import HttpFetcher
from tracker.fetchers.playwright import PlaywrightFetcher
from tracker.fetchers.shopify import ShopifyFetcher
from tracker.fetchers.woocommerce import WooCommerceFetcher

FETCHERS: dict[str, type[BaseFetcher]] = {
    "http": HttpFetcher,
    "playwright": PlaywrightFetcher,
    "shopify": ShopifyFetcher,
    "woocommerce": WooCommerceFetcher,
}

try:
    from tracker.fetchers.puppeteer import PuppeteerFetcher
    FETCHERS["puppeteer"] = PuppeteerFetcher
except ImportError:
    pass

try:
    from tracker.fetchers.selenium import SeleniumFetcher
    FETCHERS["selenium"] = SeleniumFetcher
except ImportError:
    pass

_instances: dict[str, BaseFetcher] = {}


def get_fetcher(mode: str) -> BaseFetcher:
    """Return a singleton fetcher instance for the given mode."""
    if mode not in _instances:
        cls = FETCHERS.get(mode)
        if cls is None:
            raise ValueError(f"Unknown fetcher mode: {mode}")
        _instances[mode] = cls()
    return _instances[mode]


__all__ = ["FETCHERS", "get_fetcher", "BaseFetcher"]
