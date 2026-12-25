"""Digest — scheduled summary reports across tracked items."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta

from tracker import db
from tracker.models import AlertEvent

log = logging.getLogger(__name__)


async def run_digest(frequency: str = "weekly") -> None:
    """Collect digest-enabled items, build summary, send via backend."""
    items = await db.list_items(active_only=True)

    digest_items = [
        i for i in items
        if i.digest_config.get("enabled")
        and i.digest_config.get("frequency") == frequency
    ]

    if not digest_items:
        log.info("No items for %s digest", frequency)
        return

    # Determine time range
    now = datetime.now(timezone.utc)
    if frequency == "weekly":
        since = (now - timedelta(days=7)).isoformat()
    else:
        since = (now - timedelta(days=30)).isoformat()

    # Build summary lines
    lines = []
    item_ids = []
    for item in digest_items:
        summary = await db.get_price_range_summary(item.id, since)
        item_ids.append(item.id)

        name = (item.name or item.url)[:30].ljust(30)
        open_v = summary.get("open")
        close_v = summary.get("close")
        pct = summary.get("pct_change")

        if open_v is None or close_v is None:
            lines.append(f"  {name}  (no data)")
            continue

        if pct is not None and pct > 0.3:
            arrow = "\u2191"
        elif pct is not None and pct < -0.3:
            arrow = "\u2193"
        else:
            arrow = "\u2192"

        if pct is not None and abs(pct) >= 0.3:
            lines.append(f"{arrow} {name} {open_v:>8.2f} \u2192 {close_v:>8.2f}  ({pct:+.1f}%)")
        else:
            lines.append(f"{arrow} {name} {close_v:>8.2f}           (no change)")

    # Format message
    date_str = now.strftime("%d %b %Y")
    title = f"{'Weekly' if frequency == 'weekly' else 'Monthly'} price digest \u2014 {date_str}"
    message = f"{title}\n\n" + "\n".join(lines)

    # Send via first digest item's backend config
    backend_name = digest_items[0].digest_config.get("backend", "smtp")
    backend_config = digest_items[0].digest_config.get("backend_config", {})

    try:
        from tracker.alerts.backends import BACKENDS
        from tracker.alerts.worker import missing_fields
        backend = BACKENDS.get(backend_name)
        missing = missing_fields(backend, backend_config) if backend else []
        if missing:
            backend = None
            log.error("Digest via %s has no %s set; not sent", backend_name, ", ".join(missing))
        if backend:
            event = AlertEvent(
                item_id=0,
                item_name=title,
                item_url="",
                alert_type="digest",
                new_value=message,
                triggered_at=now.isoformat(),
            )
            success = await backend.send(event, backend_config)
            status = "sent" if success else "failed"
        else:
            status = "failed"
            if not missing:
                log.error("Digest backend '%s' not found", backend_name)
    except Exception as e:
        status = "failed"
        log.error("Digest delivery failed: %s", e)

    await db.save_digest_log(item_ids, backend_name, status)
    log.info("Digest %s: %s (%d items)", frequency, status, len(item_ids))
