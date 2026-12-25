"""Alert rule evaluation and base backend."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from tracker.models import Item, DiffResult, AlertEvent


class BaseAlertBackend:
    """Abstract alert backend — subclasses implement send()."""

    name: str = "base"
    config_schema: dict = {}

    async def send(self, event: AlertEvent, config: dict) -> bool:
        raise NotImplementedError

    async def validate_config(self, config: dict) -> bool:
        for field, spec in self.config_schema.items():
            if spec.get("required") and not config.get(field):
                return False
        return True


def ensure_rule_ids(rules: list) -> list:
    """Give every rule a stable id, so a queued alert can find its own rule later."""
    for rule in rules:
        if isinstance(rule, dict) and not rule.get("id"):
            rule["id"] = uuid.uuid4().hex[:12]
    return rules


def render_template(template: str, event: AlertEvent) -> str:
    """Render a notification template with variable substitution."""
    try:
        return template.format(
            item_name=event.item_name,
            item_url=event.item_url,
            alert_type=event.alert_type.replace("_", " ").title(),
            old_value=event.old_value or "\u2014",
            new_value=event.new_value or "\u2014",
            diff=event.diff or "",
            pct_change=event.metadata.get("pct_change", ""),
        )
    except (KeyError, IndexError):
        return template


def evaluate_rules(item: Item, diff: DiffResult) -> list[tuple[AlertEvent, dict]]:
    """Evaluate alert rules against a diff, return (event, rule) pairs to fire."""
    if not item.alert_rules or not diff.changed:
        return []

    events = []
    now = datetime.now(timezone.utc).isoformat()

    for rule in item.alert_rules:
        conditions = rule.get("conditions", {})
        on_events = conditions.get("on", [])

        # Check if diff type matches any event trigger
        if "any" not in on_events and diff.diff_type not in on_events:
            continue

        should_fire = False

        # Always fire for matching event types
        if "any" in on_events:
            should_fire = True
        elif diff.diff_type in on_events:
            should_fire = True

        # Threshold checks
        if diff.diff_type == "price_drop" and diff.pct_change is not None:
            # price_below crossing check
            price_below = conditions.get("price_below")
            if price_below is not None and diff.new_value:
                try:
                    new_f = float(diff.new_value)
                    old_f = float(diff.old_value) if diff.old_value else None
                    last_alerted = rule.get("last_alerted_value")
                    if new_f < price_below:
                        if old_f is None or old_f >= price_below:
                            should_fire = True
                        elif last_alerted is not None and float(last_alerted) >= price_below:
                            should_fire = True
                except (ValueError, TypeError):
                    pass

            # pct threshold check
            pct_threshold = conditions.get("price_drop_pct")
            if pct_threshold is not None:
                if abs(diff.pct_change) < pct_threshold:
                    should_fire = False

        if diff.diff_type == "price_rise" and diff.pct_change is not None:
            pct_threshold = conditions.get("price_rise_pct")
            if pct_threshold is not None:
                if abs(diff.pct_change) < pct_threshold:
                    should_fire = False

        if should_fire:
            event = AlertEvent(
                item_id=item.id,
                item_name=item.name,
                item_url=item.url,
                alert_type=diff.diff_type,
                old_value=diff.old_value,
                new_value=diff.new_value,
                diff=diff.diff_text,
                triggered_at=now,
                metadata={
                    "pct_change": diff.pct_change,
                },
            )
            events.append((event, rule))

            # Track last alerted value
            if diff.new_value is not None:
                rule["last_alerted_value"] = diff.new_value

    return events
