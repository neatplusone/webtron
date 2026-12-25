"""SMTP alert backend — email via aiosmtplib."""

from __future__ import annotations

import html
import os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

import aiosmtplib

from tracker.alerts.base import BaseAlertBackend, render_template
from tracker.models import AlertEvent


class SmtpBackend(BaseAlertBackend):
    name = "smtp"
    config_schema = {
        "to": {"type": "email", "required": True, "label": "Recipient email"},
    }

    def _get_smtp_config(self) -> dict:
        """Get SMTP credentials from environment only."""
        return {
            "hostname": os.environ.get("SMTP_HOST", ""),
            "port": int(os.environ.get("SMTP_PORT", "587")),
            "username": os.environ.get("SMTP_USER", ""),
            "password": os.environ.get("SMTP_PASS", ""),
            "sender": os.environ.get("SMTP_FROM", "tracker@localhost"),
        }

    async def send(self, event: AlertEvent, config: dict) -> bool:
        to_addr = config.get("to")
        if not to_addr:
            return False

        smtp_config = self._get_smtp_config()
        if not smtp_config["hostname"]:
            return False

        title_tpl = config.get("title_template")
        body_tpl = config.get("body_template")

        if title_tpl:
            subject = render_template(title_tpl, event)
        else:
            subject = f"[Webtron] {event.alert_type.replace('_', ' ').title()}: {event.item_name}"

        if body_tpl:
            body_text = render_template(body_tpl, event)
        else:
            body_text = (
                f"Item: {event.item_name}\n"
                f"URL: {event.item_url}\n"
                f"Type: {event.alert_type}\n"
                f"Change: {event.old_value or '\u2014'} \u2192 {event.new_value or '\u2014'}\n"
            )
            if event.metadata.get("pct_change") is not None:
                body_text += f"Change: {event.metadata['pct_change']:+.1f}%\n"
            if event.diff:
                body_text += f"\nDiff:\n{event.diff}\n"

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = smtp_config["sender"]
        msg["To"] = to_addr
        msg.attach(MIMEText(body_text, "plain"))

        # HTML version
        # Values come from tracked pages and item settings, so escape them for HTML.
        e = lambda v: html.escape(str(v), quote=True)
        body_html = f"""<div style="font-family:sans-serif;max-width:600px;margin:0 auto;">
<h2 style="color:#e8440a;">{e(event.alert_type.replace('_', ' ').title())}</h2>
<p><strong>{e(event.item_name)}</strong></p>
<p>{e(event.old_value or '—')} &rarr; <strong>{e(event.new_value or '—')}</strong></p>
{'<p style="color:#666;">Change: ' + f"{event.metadata['pct_change']:+.1f}%" + '</p>' if event.metadata.get('pct_change') is not None else ''}
<p><a href="{e(event.item_url)}" style="color:#e8440a;">View product</a></p>
</div>"""
        msg.attach(MIMEText(body_html, "html"))

        await aiosmtplib.send(
            msg,
            hostname=smtp_config["hostname"],
            port=smtp_config["port"],
            username=smtp_config["username"] or None,
            password=smtp_config["password"] or None,
            use_tls=smtp_config["port"] == 465,
            start_tls=smtp_config["port"] == 587,
        )
        return True

    async def validate_config(self, config: dict) -> bool:
        if not config.get("to"):
            return False
        smtp = self._get_smtp_config()
        return bool(smtp["hostname"])
