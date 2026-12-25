"""Base extractor interface."""

from __future__ import annotations

from tracker.models import FetchResult, ExtractResult


class BaseExtractor:
    """Abstract extractor — subclasses implement extract()."""

    name: str = "base"

    async def extract(self, fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
        raise NotImplementedError
