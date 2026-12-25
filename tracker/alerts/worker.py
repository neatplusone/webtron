"""Alert delivery worker — background task that processes the queue."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone, timedelta

from tracker import db
from tracker.models import AlertEvent
from tracker.alerts.queue import BACKOFF_SCHEDULE

log = logging.getLogger(__name__)

MAX_RETRIES = 5
POLL_INTERVAL = 5  # seconds


def rule_config(rules: list, backend_name: str, rule_id: str | None) -> dict | None:
    """The destination config of the rule that queued the alert, or None if that rule is gone.

    Queue rows from before rule ids fall back to the first rule using the backend.
    """
    if rule_id:
        for rule in rules:
            if rule.get("id") == rule_id:
                if rule.get("backend", "ntfy") != backend_name:
                    return None  # switched backend: this alert's destination no longer exists
                return rule.get("config") or {}
        return None  # rule removed: don't guess another destination
    for rule in rules:
        if rule.get("backend", "ntfy") == backend_name:
            return rule.get("config") or {}
    return {}


def missing_fields(backend, config: dict) -> list[str]:
    """Labels of required destination fields the config leaves empty."""
    return [spec.get("label", name) for name, spec in backend.config_schema.items()
            if spec.get("required") and not str(config.get(name) or "").strip()]


class AlertWorker:
    """Background worker that polls alert_queue and delivers alerts."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._running = False

    def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._loop())
        log.info("Alert worker started")

    def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._process_pending()
            except Exception as e:
                log.error("Alert worker error: %s", e)
            await asyncio.sleep(POLL_INTERVAL)

    async def _process_pending(self) -> None:
        pending = await db.get_pending_alerts(limit=20)
        if not pending:
            return

        from tracker.alerts.backends import BACKENDS

        for row in pending:
            try:
                backend_name = row["backend_name"]
                backend = BACKENDS.get(backend_name)
                if not backend:
                    log.error("Unknown backend '%s' for queue %d", backend_name, row["id"])
                    await db.mark_alert_dead(row["id"], f"Unknown backend: {backend_name}")
                    continue

                event = AlertEvent.from_json(row["event"])

                item = await db.get_item(row["item_id"])
                config = rule_config(item.alert_rules if item else [], backend_name,
                                     row.get("rule_id"))
                if config is None:
                    await db.mark_alert_dead(
                        row["id"], "The alert rule was changed or removed before it could be sent")
                    continue
                missing = missing_fields(backend, config)
                if missing:
                    await db.mark_alert_dead(
                        row["id"], f"{backend_name} alert has no {', '.join(missing)} set")
                    continue

                success = await backend.send(event, config)

                if success:
                    await db.mark_alert_sent(row["id"])
                    log.info("Alert %d sent via %s", row["id"], backend_name)
                else:
                    await self._handle_failure(row, "Backend returned false")

            except Exception as e:
                log.error("Alert %d delivery failed: %s", row["id"], e)
                await self._handle_failure(row, str(e))

    async def _handle_failure(self, row: dict, error: str) -> None:
        retry_count = row.get("retry_count", 0)
        if retry_count >= MAX_RETRIES:
            await db.mark_alert_dead(row["id"], error)
            log.warning("DEAD ALERT: queue_id=%d item_id=%d error=%s",
                        row["id"], row["item_id"], error)
            return

        # Exponential backoff
        delay_idx = min(retry_count, len(BACKOFF_SCHEDULE) - 1)
        delay = BACKOFF_SCHEDULE[delay_idx]
        next_retry = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
        await db.mark_alert_retry(row["id"], next_retry)
        log.info("Alert %d retry scheduled in %ds", row["id"], delay)
