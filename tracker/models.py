"""Data models — plain dataclasses, no DB dependency."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any


@dataclass
class Item:
    id: int | None = None
    url: str = ""
    name: str = ""
    fetcher_mode: str = "http"
    tracking_mode: str = "price"
    extractor_config: dict = field(default_factory=dict)
    check_schedule: str = ""
    active: bool = True
    created_at: str = ""
    last_checked_at: str | None = None
    last_changed_at: str | None = None
    last_value: str | None = None
    last_extra: dict = field(default_factory=dict)
    alert_rules: list[dict] = field(default_factory=list)
    digest_config: dict = field(default_factory=dict)
    group_id: int | None = None
    consecutive_errors: int = 0
    last_pct_change: float | None = None
    paused_reason: str = ""
    first_ok_at: str | None = None  # first successful check; before it, a value is new, not "back"
    # Set when a schedule saved under the old weekday numbering awaits the user's choice.
    schedule_legacy: str | None = None
    schedule_review: str = ""  # '' | 'pending' | 'kept_legacy' | 'used_standard'

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Snapshot:
    id: int | None = None
    item_id: int = 0
    fetched_at: str = ""
    raw_value: str | None = None
    extracted_value: str | None = None
    extracted_extra: dict = field(default_factory=dict)
    fetch_status: str = "ok"
    error_message: str | None = None
    screenshot_path: str | None = None


@dataclass
class FetchResult:
    url: str = ""
    status_code: int = 0
    html: str = ""
    json_data: str = ""
    headers: dict = field(default_factory=dict)
    fetched_at: str = ""
    error: str | None = None
    screenshot_path: str | None = None
    # The product page a browser loaded alongside a JSON fetch (Shopify fallback).
    page_html: str = ""


@dataclass
class ExtractResult:
    value: str | None = None
    raw_match: str | None = None
    extractor_used: str = ""
    confidence: float = 0.0
    extra: dict = field(default_factory=dict)
    # Set when the configured value can't be read and no value must be recorded
    # (e.g. a pinned Shopify variant is unavailable); the check counts as failed.
    error: str | None = None


@dataclass
class DiffResult:
    changed: bool = False
    diff_type: str = ""
    old_value: str | None = None
    new_value: str | None = None
    pct_change: float | None = None
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    diff_text: str = ""
    error_message: str | None = None
    side_by_side: list[dict] = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    image_similarity: float | None = None


@dataclass
class AlertEvent:
    item_id: int = 0
    item_name: str = ""
    item_url: str = ""
    alert_type: str = ""
    old_value: str | None = None
    new_value: str | None = None
    diff: str | None = None
    triggered_at: str = ""
    metadata: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, s: str) -> AlertEvent:
        return cls(**json.loads(s))


# ── Row converters ────────────────────────────────────────────────────────────

def row_to_item(row: Any) -> Item:
    """Convert a sqlite3.Row to an Item."""
    d = dict(row)
    d["active"] = bool(d.get("active", 1))
    d["extractor_config"] = json.loads(d.get("extractor_config") or "{}")
    d["last_extra"] = json.loads(d.get("last_extra") or "{}")
    d["alert_rules"] = json.loads(d.get("alert_rules") or "[]")
    d["digest_config"] = json.loads(d.get("digest_config") or "{}")
    d.setdefault("consecutive_errors", 0)
    d.setdefault("last_changed_at", None)
    d.setdefault("last_pct_change", None)
    d["paused_reason"] = d.get("paused_reason") or ""
    d.setdefault("schedule_legacy", None)
    d["schedule_review"] = d.get("schedule_review") or ""
    return Item(**d)


def row_to_snapshot(row: Any) -> Snapshot:
    """Convert a sqlite3.Row to a Snapshot."""
    d = dict(row)
    d["extracted_extra"] = json.loads(d.get("extracted_extra") or "{}")
    return Snapshot(**d)
