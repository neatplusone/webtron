"""JSON path extractor — dot-notation traversal for JSON responses."""

from __future__ import annotations

import json

from tracker.extractors.base import BaseExtractor
from tracker.models import FetchResult, ExtractResult


class JsonPathExtractor(BaseExtractor):
    name = "json_path"

    async def extract(self, fetch_result: FetchResult, config: dict | None = None) -> ExtractResult:
        config = config or {}
        paths = config.get("paths", [])
        if isinstance(paths, str):
            paths = [paths]

        if not paths or not fetch_result.html:
            return ExtractResult(extractor_used=self.name)

        try:
            data = json.loads(fetch_result.html)
        except (json.JSONDecodeError, ValueError):
            return ExtractResult(extractor_used=self.name)

        for path in paths:
            value = self._traverse(data, path)
            if value is not None:
                return ExtractResult(
                    value=str(value), raw_match=str(value),
                    extractor_used=self.name, confidence=0.85,
                )

        return ExtractResult(extractor_used=self.name)

    def _traverse(self, data, path: str):
        """Navigate a dot-notation path like 'product.variants.0.price'."""
        parts = path.split(".")
        current = data
        for part in parts:
            if current is None:
                return None
            if isinstance(current, dict):
                current = current.get(part)
            elif isinstance(current, list):
                try:
                    current = current[int(part)]
                except (ValueError, IndexError):
                    return None
            else:
                return None
        return current
