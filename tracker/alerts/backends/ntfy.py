"""ntfy alert backend — push notifications via ntfy.sh."""

from __future__ import annotations

import os

import httpx

from tracker.alerts.base import BaseAlertBackend, render_template
from tracker.models import AlertEvent

PRIORITY_MAP = {
    "back_in_stock": "urgent",
    "threshold_below": "urgent",
    "price_drop": "high",
    "price_rise": "default",
    "content_changed": "default",
    "error": "low",
}


class NtfyBackend(BaseAlertBackend):
    name = "ntfy"
    config_schema = {
        "topic": {"type": "text", "required": True, "label": "Topic"},
        "server": {"type": "url", "required": False, "default": "", "label": "Server (default: ntfy.sh)"},
        "priority": {"type": "text", "required": False, "default": "", "label": "Priority override"},
    }

    async def send(self, event: AlertEvent, config: dict) -> bool:
        topic = config.get("topic")
        if not topic:
            return False

        server = config.get("server") or os.environ.get("NTFY_SERVER", "https://ntfy.sh")
        server = server.rstrip("/")
        priority = config.get("priority") or PRIORITY_MAP.get(event.alert_type, "default")

        title_tpl = config.get("title_template")
        body_tpl = config.get("body_template")

        if title_tpl:
            title = render_template(title_tpl, event)
        else:
            title = f"[{event.alert_type.replace('_', ' ').title()}] {event.item_name}"

        if body_tpl:
            body = render_template(body_tpl, event)
        else:
            body = f"{event.old_value or '\u2014'} \u2192 {event.new_value or '\u2014'}"
            if event.metadata.get("pct_change") is not None:
                body += f" ({event.metadata['pct_change']:+.1f}%)"
            body += f"\n{event.item_url}"

        headers = {
            "Title": title,
            "Priority": priority,
            "Tags": event.alert_type,
        }

        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{server}/{topic}", content=body, headers=headers,
            )
            return 200 <= resp.status_code < 300
