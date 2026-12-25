"""Alert queue — enqueue alerts for async delivery."""

from __future__ import annotations

from tracker import db
from tracker.models import Item, AlertEvent

# Backoff schedule (seconds): 30s, 5min, 30min, 2h
BACKOFF_SCHEDULE = [30, 300, 1800, 7200, 7200]


async def enqueue_alerts(item: Item, events: list[tuple[AlertEvent, dict]]) -> list[int]:
    """Enqueue alert events for delivery, return queue IDs."""
    queue_ids = []
    from tracker.alerts.base import ensure_rule_ids
    ensure_rule_ids(item.alert_rules)  # rules saved before ids existed; persisted below
    for event, rule in events:
        backend_name = rule.get("backend", "ntfy")
        queue_id = await db.enqueue_alert(
            item_id=item.id,
            event=event.to_json(),
            backend_name=backend_name,
            rule_id=rule.get("id"),
        )
        queue_ids.append(queue_id)

        # Save to alert history
        await db.save_alert_history(
            item_id=item.id,
            queue_id=queue_id,
            alert_type=event.alert_type,
            old_value=event.old_value,
            new_value=event.new_value,
        )

    # Update item's alert_rules with last_alerted_value changes
    await db.update_item(item.id, alert_rules=item.alert_rules)

    return queue_ids
