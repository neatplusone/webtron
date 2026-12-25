"""Alert backend registry."""

from tracker.alerts.backends.webhook import WebhookBackend
from tracker.alerts.backends.ntfy import NtfyBackend
from tracker.alerts.backends.smtp import SmtpBackend
from tracker.alerts.backends.apprise_backend import AppriseBackend

BACKENDS = {
    "webhook": WebhookBackend(),
    "ntfy": NtfyBackend(),
    "smtp": SmtpBackend(),
    "apprise": AppriseBackend(),
}

__all__ = ["BACKENDS"]
