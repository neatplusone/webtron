import asyncio

from tracker.alerts.backends import smtp
from tracker.models import AlertEvent


def test_smtp_html_body_escapes_values(monkeypatch):
    sent = {}

    async def fake_send(msg, **kwargs):
        sent["msg"] = msg

    monkeypatch.setattr(smtp.aiosmtplib, "send", fake_send)
    monkeypatch.setenv("SMTP_HOST", "localhost")
    event = AlertEvent(item_name="<img src=x onerror=alert(1)>", item_url='" onmouseover="x',
                       alert_type="price_drop", old_value="<b>1</b>", new_value="2")
    asyncio.run(smtp.SmtpBackend().send(event, {"to": "ops@example.test"}))

    html = sent["msg"].get_payload()[1].get_payload(decode=True).decode()
    assert "<img" not in html and "&lt;img" in html
    assert 'href="&quot;' in html
    assert "<b>1" not in html
