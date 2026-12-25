"""CSS selector extractor — pick text content via CSS selector."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from tracker.extractors.base import BaseExtractor
from tracker.models import FetchResult, ExtractResult


class CssSelectorExtractor(BaseExtractor):
    name = "css_selector"

    @staticmethod
    def _is_xpath(selector: str) -> bool:
        """Detect if a selector is XPath rather than CSS."""
        s = selector.strip()
        return s.startswith("//") or s.startswith("/") or s.startswith("xpath:")

    async def extract(self, fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
        config = config or {}
        selector = config.get("selector", "")
        regex = config.get("regex")

        if not selector or not fetch_result.html:
            return ExtractResult(extractor_used=self.name)

        if self._is_xpath(selector):
            text, raw_match, soup = self._extract_xpath(fetch_result.html, selector)
            if text is None:
                return ExtractResult(extractor_used=self.name)
        else:
            soup = BeautifulSoup(fetch_result.html, "html.parser")
            matches = soup.select(selector)
            if not matches:
                return ExtractResult(extractor_used=self.name)
            el = matches[0]
            # Prefer content attribute on microdata elements (itemprop)
            if el.get("itemprop") and el.get("content"):
                text = el["content"]
            else:
                text = el.get_text(strip=True)
            raw_match = el.get_text(strip=True)

        # Apply optional regex to isolate a number
        if regex:
            m = re.search(regex, text)
            if m:
                text = m.group(1) if m.lastindex else m.group(0)

        extra = {}

        # Price-cleaning and currency detection — skip for content mode
        if config.get("tracking_mode") != "content":
            # Try to clean price-like text
            cleaned = re.sub(r"[^\d.,\-]", "", text)
            if cleaned:
                # Normalize: handle 1.234,56 (EU) and 1,234.56 (US) formats
                if "," in cleaned and "." in cleaned:
                    if cleaned.rindex(",") > cleaned.rindex("."):
                        cleaned = cleaned.replace(".", "").replace(",", ".")
                    else:
                        cleaned = cleaned.replace(",", "")
                elif "," in cleaned and "." not in cleaned:
                    # Could be 1,234 (US thousands) or 12,34 (EU decimal)
                    parts = cleaned.split(",")
                    if len(parts[-1]) == 2:
                        cleaned = cleaned.replace(",", ".")
                    else:
                        cleaned = cleaned.replace(",", "")
                text = cleaned

            # Detect currency from original text before it was cleaned
            from tracker.extractors.currency import detect_currency
            currency = detect_currency(raw_match)
            if currency:
                extra["currency"] = currency

        stock_selector = config.get("stock_selector")
        if stock_selector:
            if self._is_xpath(stock_selector):
                stock_text, _, _ = self._extract_xpath(fetch_result.html, stock_selector)
                if stock_text:
                    extra["stock"] = stock_text
            elif soup:
                stock_matches = soup.select(stock_selector)
                if stock_matches:
                    extra["stock"] = stock_matches[0].get_text(strip=True)

        return ExtractResult(
            value=text, raw_match=raw_match,
            extractor_used=self.name, confidence=0.7,
            extra=extra,
        )

    @staticmethod
    def _extract_xpath(html: str, selector: str):
        """Extract text using an XPath expression. Returns (text, raw_match, None)."""
        try:
            from lxml import html as lxml_html
        except ImportError:
            return None, None, None

        xpath = selector.strip()
        if xpath.startswith("xpath:"):
            xpath = xpath[6:].strip()

        try:
            tree = lxml_html.fromstring(html)
            matches = tree.xpath(xpath)
            if not matches:
                return None, None, None
            el = matches[0]
            if hasattr(el, "text_content"):
                text = el.text_content().strip()
            else:
                text = str(el).strip()
            return text, text, None
        except Exception:
            return None, None, None
