"""jq extractor — apply jq filter expressions to JSON responses."""

from __future__ import annotations

import json

from tracker.extractors.base import BaseExtractor
from tracker.models import FetchResult, ExtractResult


class JqExtractor(BaseExtractor):
    name = "jq"

    async def extract(
        self, fetch_result: FetchResult, config: dict | None = None,
    ) -> ExtractResult:
        config = config or {}
        filter_expr = config.get("filter", ".").strip()

        source = fetch_result.json_data or fetch_result.html
        if not source or not filter_expr:
            return ExtractResult(extractor_used=self.name)

        try:
            data = json.loads(source)
        except (json.JSONDecodeError, ValueError):
            return ExtractResult(extractor_used=self.name)

        try:
            import jq

            # Shadow env/$ENV so a filter can't read the server's environment (secrets).
            program = "def env: {}; {} as $ENV | (" + filter_expr + "\n)"
            result = jq.first(program, data)

            if result is None:
                return ExtractResult(extractor_used=self.name)

            if isinstance(result, (dict, list)):
                value = json.dumps(result, ensure_ascii=False)
            else:
                value = str(result)

            return ExtractResult(
                value=value,
                raw_match=value[:500],
                extractor_used=self.name,
                confidence=0.85,
            )
        except Exception as e:
            return ExtractResult(
                extractor_used=self.name,
                extra={"error": f"jq filter error: {e}"},
            )
