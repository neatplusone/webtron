"""Universal availability sniffer — language-agnostic stock detection from HTML."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

# Substrings to match in class names, IDs, and data-* attribute names
_ATTR_HINTS = (
    "stock", "avail", "inventory", "qty", "quantity",
    "instock", "outofstock", "in-stock", "out-of-stock",
)


def _has_hint(tag: Tag) -> bool:
    """Check if a tag's class, id, or data-* attributes contain a stock hint."""
    # Check class list
    for cls in tag.get("class", []):
        lower = cls.lower()
        if any(h in lower for h in _ATTR_HINTS):
            return True
    # Check id
    tag_id = (tag.get("id") or "").lower()
    if tag_id and any(h in tag_id for h in _ATTR_HINTS):
        return True
    # Check data-* attributes
    for attr in tag.attrs:
        if attr.startswith("data-"):
            if any(h in attr.lower() for h in _ATTR_HINTS):
                return True
    return False


def sniff_availability(html: str) -> dict | None:
    """Scan HTML for stock/availability signals.

    Only returns results from reliable sources: microdata (itemprop) and
    numeric stock counts from text content.  CSS class-name inference
    (e.g. "sold-out", "out-of-stock") is intentionally excluded because
    it produces false positives on Shopify themes and similar frameworks
    where hidden variant elements carry those classes.
    """
    soup = BeautifulSoup(html, "html.parser")

    # 1. Elements with itemprop="availability" (microdata — reliable)
    for tag in soup.find_all(attrs={"itemprop": "availability"}):
        href = tag.get("href", "") or tag.get("content", "")
        if href:
            status = href.rsplit("/", 1)[-1]
            return {"availability": status}

    # 2. Collect candidate elements with stock-related class/id/data-*
    candidates: list[Tag] = []
    for tag in soup.find_all(True):
        if _has_hint(tag):
            candidates.append(tag)

    if not candidates:
        return None

    # 3. Look for a numeric stock count in candidate text
    for tag in candidates:
        text = tag.get_text(strip=True)
        if not text or len(text) > 200:
            continue
        m = re.search(r"\d+", text)
        if m:
            return {"stock": m.group(0)}

    return None
