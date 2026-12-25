"""Apprise alert backend — 80+ notification services via one library."""

from __future__ import annotations

from tracker.alerts.base import BaseAlertBackend, render_template
from tracker.models import AlertEvent


class AppriseBackend(BaseAlertBackend):
    name = "apprise"
    config_schema = {
        "url": {
            "type": "text",
            "required": True,
            "label": "Apprise URL",
            "placeholder": "discord://webhook_id/webhook_token",
            "help": "Supports Discord, Telegram, Slack, Gotify, Matrix, and 80+ more. See https://github.com/caronc/apprise/wiki",
        },
        "title_template": {
            "type": "text",
            "required": False,
            "label": "Title template (optional)",
            "placeholder": "[{alert_type}] {item_name}",
        },
    }

    async def send(self, event: AlertEvent, config: dict) -> bool:
        import apprise

        url = config.get("url")
        if not url:
            return False

        title_tpl = config.get("title_template") or "[{alert_type}] {item_name}"
        title = render_template(title_tpl, event)

        body_tpl = config.get("body_template")
        if body_tpl:
            body = render_template(body_tpl, event)
        else:
            body = f"{event.old_value or '\u2014'} \u2192 {event.new_value or '\u2014'}"
            if event.metadata.get("pct_change") is not None:
                body += f" ({event.metadata['pct_change']:+.1f}%)"
            body += f"\n{event.item_url}"

        ap = apprise.Apprise()
        ap.add(url)
        return ap.notify(title=title, body=body)
