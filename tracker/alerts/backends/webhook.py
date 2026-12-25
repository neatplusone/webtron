"""Webhook alert backend — POST JSON with HMAC signature."""

from __future__ import annotations

import hashlib
import hmac
import math
import json

import httpx

from tracker.alerts.base import BaseAlertBackend
from tracker.models import AlertEvent


class WebhookBackend(BaseAlertBackend):
    name = "webhook"
    config_schema = {
        "url": {"type": "url", "required": True, "label": "Webhook URL"},
        "secret": {"type": "password", "required": False, "label": "HMAC Secret"},
        "timeout": {"type": "number", "required": False, "default": 10, "label": "Timeout (s)"},
    }

    async def send(self, event: AlertEvent, config: dict) -> bool:
        url = config.get("url")
        if not url:
            return False

        secret = config.get("secret", "")
        try:
            timeout = float(config.get("timeout") or 10)
        except (TypeError, ValueError):
            timeout = 10.0
        timeout = min(max(timeout, 1), 30) if math.isfinite(timeout) else 10.0

        from tracker.alerts.base import render_template

        title_tpl = config.get("title_template")
        body_tpl = config.get("body_template")

        payload_dict = {
            "item_id": event.item_id,
            "item_name": event.item_name,
            "item_url": event.item_url,
            "alert_type": event.alert_type,
            "old_value": event.old_value,
            "new_value": event.new_value,
            "diff": event.diff,
            "triggered_at": event.triggered_at,
            "metadata": event.metadata,
        }
        if title_tpl:
            payload_dict["title"] = render_template(title_tpl, event)
        if body_tpl:
            payload_dict["body"] = render_template(body_tpl, event)

        payload = json.dumps(payload_dict)

        headers = {"Content-Type": "application/json"}
        if secret:
            sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
            headers["X-Tracker-Signature"] = sig

        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, content=payload, headers=headers)
            return 200 <= resp.status_code < 300
