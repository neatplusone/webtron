"""Filtering step — subtractive selectors and ignore-text patterns.

Inserted between extraction and diff in the pipeline:
  fetch → extract → **filter** → diff → save → alert
"""

from __future__ import annotations

import re


def apply_filters(
    value: str | None,
    raw_html: str | None,
    subtractive_selectors: list[str] | None = None,
    ignore_text: list[str] | None = None,
    sort_lines: bool = False,
    remove_duplicates: bool = False,
    trim_whitespace: bool = False,
) -> str | None:
    """Apply subtractive selectors, ignore-text patterns, and text transforms.

    Args:
        value: The extracted text value.
        raw_html: The raw HTML from the fetch result (needed for subtractive selectors).
        subtractive_selectors: CSS selectors whose matching elements are removed
            from the HTML before re-extracting text.
        ignore_text: Line patterns to exclude. Literal strings match as-is;
            patterns wrapped in /.../ are treated as regex.
        sort_lines: Sort lines alphabetically.
        remove_duplicates: Remove duplicate lines (preserves first occurrence).
        trim_whitespace: Strip leading/trailing whitespace from each line.

    Returns:
        Filtered text value.
    """
    if value is None:
        return None

    # Step 1: Subtractive selectors — remove HTML elements, re-extract text
    if subtractive_selectors and raw_html:
        value = _apply_subtractive(raw_html, subtractive_selectors, value)

    # Step 2: Ignore text — remove matching lines
    if ignore_text:
        value = _apply_ignore_text(value, ignore_text)

    # Step 3: Text transformations
    if trim_whitespace:
        value = "\n".join(line.strip() for line in value.split("\n"))

    if remove_duplicates:
        seen = set()
        value = "\n".join(
            l for l in value.split("\n")
            if l not in seen and not seen.add(l)
        )

    if sort_lines:
        value = "\n".join(sorted(value.split("\n")))

    return value


def _apply_subtractive(
    raw_html: str, selectors: list[str], fallback_value: str
) -> str:
    """Remove elements matching CSS selectors from HTML, return cleaned text."""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(raw_html, "html.parser")
        for sel in selectors:
            sel = sel.strip()
            if not sel:
                continue
            for el in soup.select(sel):
                el.decompose()
        return soup.get_text(separator="\n", strip=True)
    except Exception:
        return fallback_value


def _apply_ignore_text(value: str, patterns: list[str]) -> str:
    """Remove lines matching literal or regex patterns."""
    compiled = []
    for pat in patterns:
        pat = pat.strip()
        if not pat:
            continue
        # /regex/ syntax
        if pat.startswith("/") and pat.endswith("/") and len(pat) > 2:
            try:
                compiled.append(("regex", re.compile(pat[1:-1])))
            except re.error:
                # Treat as literal if regex is invalid
                compiled.append(("literal", pat[1:-1]))
        else:
            compiled.append(("literal", pat))

    if not compiled:
        return value

    lines = value.split("\n")
    filtered = []
    for line in lines:
        skip = False
        for kind, matcher in compiled:
            if kind == "regex":
                if matcher.search(line):
                    skip = True
                    break
            else:
                if matcher in line:
                    skip = True
                    break
        if not skip:
            filtered.append(line)

    return "\n".join(filtered)
