"""Currency symbol detection and normalization."""

from __future__ import annotations

import re

# Symbol / short-code → ISO 4217
_SYMBOL_MAP = {
    "€": "EUR", "$": "USD", "£": "GBP", "¥": "JPY",
    "₩": "KRW", "₹": "INR", "₽": "RUB", "₺": "TRY",
    "₿": "BTC", "zł": "PLN", "R$": "BRL", "Fr": "CHF",
    "kr": "SEK",
}

# Multi-char symbols must be tried before single-char (R$ before $)
_SYMBOLS_BY_LEN = sorted(_SYMBOL_MAP.keys(), key=len, reverse=True)


def _escape_symbol(sym: str) -> str:
    """Escape a currency symbol for regex, adding letter boundaries if needed.

    Letter-only symbols (kr, Fr, zł) get negative lookarounds so they
    don't match inside regular words (e.g. 'kr' inside 'skraidyti'),
    while still matching after digits ('299kr') or whitespace ('299 kr').
    """
    escaped = re.escape(sym)
    if all(c.isalpha() for c in sym):
        return r"(?<![^\W\d_])" + escaped + r"(?![^\W\d_])"
    return escaped


# Quick regex: known symbols OR 3-letter uppercase ISO code
_SYMBOL_RE = re.compile(
    r"(" + "|".join(_escape_symbol(s) for s in _SYMBOLS_BY_LEN) + r"|[A-Z]{3})"
)

# Strict regex: only known symbols (no 3-letter catch-all)
_SYMBOL_ONLY_RE = re.compile(
    r"(" + "|".join(_escape_symbol(s) for s in _SYMBOLS_BY_LEN) + r")"
)


def detect_currency(text: str, symbols_only: bool = False) -> str | None:
    """Detect a currency code from price text. Returns ISO code or None.

    When symbols_only=True, only match known symbols (€, $, £, etc.),
    skip the 3-letter uppercase catch-all to avoid false positives on body text.
    """
    if not text:
        return None
    pattern = _SYMBOL_ONLY_RE if symbols_only else _SYMBOL_RE
    m = pattern.search(text)
    if not m:
        return None
    token = m.group(1)
    # Already a known symbol → map it
    if token in _SYMBOL_MAP:
        return _SYMBOL_MAP[token]
    # 3-letter uppercase → assume ISO code as-is
    if len(token) == 3 and token.isalpha() and token.isupper():
        return token
    return None


def normalize_currency(code: str) -> str | None:
    """Normalize a currency symbol or code to ISO. Pass-through for valid codes."""
    if not code:
        return None
    code = code.strip()
    if code in _SYMBOL_MAP:
        return _SYMBOL_MAP[code]
    if len(code) == 3 and code.isalpha():
        return code.upper()
    return None


def sniff_currency(html: str) -> str | None:
    """Detect currency from HTML meta tags and structured data."""
    if not html:
        return None
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")

    # 1. Meta tags: itemprop, og, product
    for meta in soup.find_all("meta"):
        prop = meta.get("property", "") or meta.get("itemprop", "") or meta.get("name", "")
        if "currency" in prop.lower():
            code = meta.get("content", "").strip()
            if code:
                result = normalize_currency(code)
                if result:
                    return result

    # 2. Elements with currency-related class/id/data attributes
    for el in soup.find_all(attrs=True):
        attrs_str = " ".join(str(v) for v in el.attrs.values() if isinstance(v, str))
        if "currency" in attrs_str.lower():
            text = el.get_text(strip=True)
            result = detect_currency(text) or normalize_currency(text)
            if result:
                return result

    # 3. Scan visible page text for currency symbols
    body = soup.find("body")
    if body:
        text = body.get_text(" ", strip=True)
        return detect_currency(text, symbols_only=True)

    return None
