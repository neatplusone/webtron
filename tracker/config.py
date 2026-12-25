"""Centralized config — loads .env, provides typed values."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Load .env from project root
_root = Path(__file__).resolve().parent.parent
load_dotenv(_root / ".env")


def get(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


def get_int(key: str, default: int = 0) -> int:
    try:
        return int(os.environ.get(key, str(default)))
    except ValueError:
        return default


DATABASE_PATH = get("DATABASE_PATH", "data/tracker.db")
SMTP_HOST = get("SMTP_HOST")
SMTP_PORT = get_int("SMTP_PORT", 587)
SMTP_USER = get("SMTP_USER")
SMTP_PASS = get("SMTP_PASS")
SMTP_FROM = get("SMTP_FROM", "tracker@localhost")
NTFY_SERVER = get("NTFY_SERVER", "https://ntfy.sh")
WEBHOOK_TIMEOUT = get_int("WEBHOOK_TIMEOUT", 10)


def validate() -> list[str]:
    """Check config on startup, return list of warnings."""
    warnings = []
    if not SMTP_HOST:
        warnings.append("SMTP_HOST not set — email alerts disabled")
    return warnings
