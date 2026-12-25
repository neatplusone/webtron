"""FastAPI app — thin wrapper over tracker/ engine."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

load_dotenv()

from tracker.alerts.base import ensure_rule_ids
from tracker.core import Tracker
from tracker.config import validate as validate_config
from tracker import db
from tracker.fetchers.base import require_web_url
from tracker.fetchers.http import read_capped
from tracker.netguard import (
    BlockedAddressError, close_guard_proxies, public_client, validate_upstream_proxy,
)
from tracker.models import Item

tracker = Tracker()


log = logging.getLogger("webtron")

# ── Auth ─────────────────────────────────────────────────────────────────────
_WEBTRON_PASSWORD = os.environ.get("WEBTRON_PASSWORD", "").strip()
_API_KEY = os.environ.get("WEBTRON_API_KEY", "").strip()
_AUTH_ENABLED = bool(_WEBTRON_PASSWORD)
# Running without a password must be a deliberate choice (local, single-user setups).
_AUTH_DISABLED_OK = os.environ.get("WEBTRON_AUTH_DISABLED", "").strip() == "1"
_AUTH_SALT = secrets.token_bytes(16) if _AUTH_ENABLED else b""
_AUTH_HASH = (
    hashlib.pbkdf2_hmac("sha256", _WEBTRON_PASSWORD.encode(), _AUTH_SALT, 100_000)
    if _AUTH_ENABLED
    else b""
)
_active_tokens: set[str] = set()
_login_slots = asyncio.Semaphore(2)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Config warnings
    for w in validate_config():
        log.warning(w)
    if not _AUTH_ENABLED:
        if not _AUTH_DISABLED_OK:
            raise RuntimeError(
                "WEBTRON_PASSWORD is empty. Set a password in .env, or set "
                "WEBTRON_AUTH_DISABLED=1 to run without authentication (local use only)."
            )
        log.warning(
            "WEBTRON_AUTH_DISABLED=1: authentication is DISABLED and anyone who can reach "
            "this port has full API access. Bind to 127.0.0.1."
        )
        if _API_KEY:
            log.warning("WEBTRON_API_KEY is set but has no effect while WEBTRON_PASSWORD is empty.")
    db_path = os.environ.get("DATABASE_PATH", "data/tracker.db")
    os.makedirs(os.path.dirname(db_path) or "data", exist_ok=True)
    await tracker.start(db_path)
    yield
    await tracker.stop()
    await close_guard_proxies()


app = FastAPI(title="Webtron", version="0.1.0", lifespan=lifespan)

# The SPA calls the API same-origin, so no CORS is needed by default. Cross-origin
# browser access is opt-in via a comma-separated WEBTRON_CORS_ORIGINS allowlist.
_CORS_ORIGINS = [o.strip() for o in os.environ.get("WEBTRON_CORS_ORIGINS", "").split(",") if o.strip()]


# ── Auth endpoints & middleware ──────────────────────────────────────────────

_AUTH_EXEMPT = {"/auth/login", "/auth/check"}
_FRONTEND_DIR = os.path.realpath("frontend")


def _is_public_frontend_file(path: str) -> bool:
    """True only for files that actually exist in the frontend tree (never /data/ or API routes)."""
    target = os.path.realpath(os.path.join(_FRONTEND_DIR, path.lstrip("/")))
    return target.startswith(_FRONTEND_DIR + os.sep) and os.path.isfile(target)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    if not _AUTH_ENABLED:
        return await call_next(request)

    path = request.url.path
    # Allow auth endpoints
    if path in _AUTH_EXEMPT or path.startswith("/auth/"):
        return await call_next(request)
    # Serve index.html at root, and the SPA's own static assets
    if path == "/" or path == "" or _is_public_frontend_file(path):
        return await call_next(request)

    # Check x-api-key header (API token auth)
    if _API_KEY and secrets.compare_digest(request.headers.get("x-api-key", ""), _API_KEY):
        return await call_next(request)

    # Check Authorization header
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        if token in _active_tokens:
            return await call_next(request)

    return JSONResponse(status_code=401, content={"detail": "Unauthorized"})


# Added after the auth middleware so it wraps it: preflights carry no token and must be
# answered by CORS before auth runs.
if _CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS, allow_methods=["*"],
        allow_headers=["*"],
    )


@app.post("/auth/login")
async def auth_login(request: Request):
    if not _AUTH_ENABLED:
        return {"token": "disabled", "auth_enabled": False}

    body = await _json_object(request)
    password = body.get("password", "")
    if not isinstance(password, str):
        raise HTTPException(400, "Invalid request")
    # PBKDF2 is CPU-bound: run it off the event loop and cap concurrent attempts so
    # unauthenticated login traffic can't stall the API and scheduler.
    async with _login_slots:
        candidate = await asyncio.to_thread(
            hashlib.pbkdf2_hmac, "sha256", password.encode(), _AUTH_SALT, 100_000
        )
    if not secrets.compare_digest(candidate, _AUTH_HASH):
        raise HTTPException(401, "Invalid password")

    token = secrets.token_hex(32)
    _active_tokens.add(token)
    return {"token": token}


@app.get("/auth/check")
async def auth_check(request: Request):
    if not _AUTH_ENABLED:
        return {"authenticated": True, "auth_enabled": False}

    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        if token in _active_tokens:
            return {"authenticated": True, "auth_enabled": True}

    raise HTTPException(401, "Unauthorized")


@app.post("/auth/logout")
async def auth_logout(request: Request):
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        _active_tokens.discard(token)
    return {"ok": True}


# ── Groups ────────────────────────────────────────────────────────────────────

@app.get("/groups")
async def list_groups():
    return await db.list_groups()


@app.post("/groups", status_code=201)
async def create_group(request: Request):
    body = await _json_object(request)
    name = body.get("name", "")
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        raise HTTPException(400, "Group name is required")
    return await db.save_group(name)


@app.get("/groups/{group_id}")
async def get_group(group_id: int):
    group = await db.get_group(group_id)
    if not group:
        raise HTTPException(404, "Group not found")
    return group


@app.patch("/groups/{group_id}")
async def update_group(group_id: int, request: Request):
    body = await _json_object(request)
    name = body.get("name", "")
    name = name.strip() if isinstance(name, str) else ""
    if not name:
        raise HTTPException(400, "Group name is required")
    group = await db.update_group(group_id, name)
    if not group:
        raise HTTPException(404, "Group not found")
    return group


@app.delete("/groups/{group_id}")
async def delete_group(group_id: int):
    if not await db.delete_group(group_id):
        raise HTTPException(404, "Group not found")
    return {"ok": True}


# ── Items CRUD ────────────────────────────────────────────────────────────────

@app.get("/items")
async def list_items(
    active: bool | None = None,
    tracking_mode: str | None = None,
    has_alerts: bool | None = None,
    group_id: int | None = None,
):
    items = await db.list_items(
        active_only=bool(active),
        tracking_mode=tracking_mode,
        has_alerts=has_alerts,
        group_id=group_id,
    )
    return [i.to_dict() for i in items]


def _validated_url(url) -> str:
    """Item URLs must be http(s): browser fetchers would otherwise read local files."""
    try:
        require_web_url(url if isinstance(url, str) else "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return url


# Fields a client may set via PATCH /items/{id}; internal state (last_*, consecutive_errors,
# id, created_at) is written only by the checker.
_CLIENT_WRITABLE_ITEM_FIELDS = frozenset({
    "url", "name", "fetcher_mode", "tracking_mode", "extractor_config",
    "check_schedule", "active", "group_id", "alert_rules", "digest_config",
    "schedule_review",
})


def _validated_group_id(group_id):
    """group_id is rendered into HTML attributes, so accept only an int or null."""
    if group_id is not None and (isinstance(group_id, bool) or not isinstance(group_id, int)):
        raise HTTPException(400, "group_id must be an integer or null")
    return group_id


def _validated_extractor_config(config):
    if not isinstance(config, dict):
        raise HTTPException(400, "extractor_config must be an object")
    if config.get("proxy"):
        try:
            validate_upstream_proxy(str(config["proxy"]))
        except ValueError as e:
            raise HTTPException(400, str(e))
    return config


def _validated_schedule(schedule):
    """check_schedule must be '' (manual only) or a cron expression the scheduler accepts."""
    if schedule is None:
        return ""
    if not isinstance(schedule, str):
        raise HTTPException(400, "check_schedule must be a string")
    schedule = schedule.strip()
    if schedule:
        from tracker.scheduler import canonical_cron
        try:
            # Stored with weekday names, so its meaning can't shift with numbering rules.
            schedule = canonical_cron(schedule)
        except Exception as e:
            raise HTTPException(400, f"Invalid schedule: {e or 'cannot be parsed'}")
    return schedule


def _resolve_schedule_review(existing: Item, body: dict) -> None:
    """Apply the user's choice for a schedule awaiting weekday review (mutates body)."""
    choice = body.get("schedule_review")
    if "schedule_review" in body:
        if existing.schedule_review != "pending":
            raise HTTPException(400, "This item has no schedule awaiting review")
        if choice == "used_standard":
            from tracker.scheduler import legacy_weekday_review
            review = legacy_weekday_review(existing.schedule_legacy or "")
            if not review or not review["standard"]:
                raise HTTPException(400, "The original schedule has no valid standard reading")
            chosen = review["standard"]
        elif choice == "kept_legacy":
            chosen = existing.check_schedule
        else:
            raise HTTPException(400, "schedule_review must be 'kept_legacy' or 'used_standard'")
        # The choice decides the schedule; a different one in the same request is a conflict.
        if "check_schedule" in body and body["check_schedule"] != chosen:
            raise HTTPException(400, "schedule_review and check_schedule disagree; send one")
        body["check_schedule"] = chosen
    elif (existing.schedule_review == "pending" and "check_schedule" in body
          and body["check_schedule"] != existing.check_schedule):
        # Picking a new schedule settles the question; saving the form unchanged doesn't.
        body["schedule_review"] = "replaced"


def _backend(name):
    from tracker.alerts.backends import BACKENDS
    backend = BACKENDS.get(name)
    if not backend:
        raise HTTPException(400, f"Unknown notification backend: {name!r}")
    return backend


def _check_destination(backend, config, where: str) -> None:
    from tracker.alerts.worker import missing_fields
    if not isinstance(config, dict):
        raise HTTPException(400, f"{where}: config must be an object")
    missing = missing_fields(backend, config)
    if missing:
        raise HTTPException(400, f"{where}: {', '.join(missing)} is required")


def _validated_alert_rules(rules):
    """Every rule must say where to send it; without that the alert can never arrive."""
    if not isinstance(rules, list):
        raise HTTPException(400, "alert_rules must be a list")
    for n, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            raise HTTPException(400, f"Alert rule {n} must be an object")
        rule.setdefault("backend", "ntfy")  # what delivery assumes when it's left out
        backend = _backend(rule["backend"])
        _check_destination(backend, rule.get("config") or {}, f"Alert rule {n} ({backend.name})")
    return ensure_rule_ids(rules)


def _validated_digest_config(config):
    if not isinstance(config, dict):
        raise HTTPException(400, "digest_config must be an object")
    if config.get("enabled"):
        backend = _backend(config.get("backend", "smtp"))
        _check_destination(backend, config.get("backend_config") or {}, f"Digest ({backend.name})")
    return config


@app.post("/items", status_code=201)
async def create_item(request: Request):
    body = await _json_object(request)
    item = Item(
        url=_validated_url(body.get("url")),
        name=body.get("name", ""),
        fetcher_mode=body.get("fetcher_mode", "http"),
        tracking_mode=body.get("tracking_mode", "price"),
        extractor_config=_validated_extractor_config(body.get("extractor_config", {})),
        check_schedule=_validated_schedule(body.get("check_schedule", "")),
        active=body.get("active", True),
        alert_rules=_validated_alert_rules(body.get("alert_rules", [])),
        digest_config=_validated_digest_config(body.get("digest_config", {})),
        group_id=_validated_group_id(body.get("group_id")),
    )
    item = await db.save_item(item)
    if not item.active:
        item = await db.update_item(item.id, paused_reason="manual")
    # Register with scheduler if configured
    if tracker.scheduler and item.check_schedule and item.active:
        tracker.scheduler.add_job(item)
    return item.to_dict()


@app.get("/items/price-summaries")
async def bulk_price_summaries(since: str = Query("")):
    if not since:
        from datetime import datetime, timedelta, timezone
        since = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    return await db.get_bulk_price_summaries(since)


@app.get("/items/{item_id}")
async def get_item(item_id: int):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    return item.to_dict()


@app.patch("/items/{item_id}")
async def update_item(item_id: int, request: Request):
    existing = await db.get_item(item_id)
    if not existing:
        raise HTTPException(404, "Item not found")
    body = await _json_object(request)
    unknown = set(body) - _CLIENT_WRITABLE_ITEM_FIELDS
    if unknown:
        raise HTTPException(400, f"Unknown or read-only fields: {sorted(unknown)}")
    if "url" in body:
        _validated_url(body["url"])
    if "group_id" in body:
        _validated_group_id(body["group_id"])
    if "extractor_config" in body:
        _validated_extractor_config(body["extractor_config"])
    if "check_schedule" in body:
        body["check_schedule"] = _validated_schedule(body["check_schedule"])
    if "alert_rules" in body:
        _validated_alert_rules(body["alert_rules"])
    if "digest_config" in body:
        _validated_digest_config(body["digest_config"])
    _resolve_schedule_review(existing, body)
    if "active" in body:
        if body["active"]:
            body["paused_reason"] = ""
        elif existing.active:
            body["paused_reason"] = "manual"
    item = await db.update_item(item_id, **body)
    # Update scheduler
    if tracker.scheduler:
        if item.check_schedule and item.active:
            tracker.scheduler.add_job(item)
        else:
            tracker.scheduler.remove_job(item_id)
    return item.to_dict()


@app.delete("/items/{item_id}")
async def delete_item(item_id: int):
    if tracker.scheduler:
        tracker.scheduler.remove_job(item_id)
    ok = await db.delete_item(item_id)
    if not ok:
        raise HTTPException(404, "Item not found")
    return {"ok": True}


# ── Item actions ──────────────────────────────────────────────────────────────

@app.post("/items/check-all")
async def check_all_items():
    items = await db.list_items(active_only=True)
    from dataclasses import asdict
    results = []
    for item in items:
        try:
            diff = await tracker.check_item(item.id)
            results.append({"item_id": item.id, **asdict(diff)})
        except Exception as e:
            results.append({"item_id": item.id, "error": str(e)})
    return results


@app.post("/items/check-selected")
async def check_selected_items(payload: dict):
    ids = payload.get("ids", [])
    from dataclasses import asdict
    results = []
    for item_id in ids:
        try:
            diff = await tracker.check_item(item_id)
            results.append({"item_id": item_id, **asdict(diff)})
        except Exception as e:
            results.append({"item_id": item_id, "error": str(e)})
    return results


@app.post("/items/{item_id}/check")
async def check_item(item_id: int):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    from dataclasses import asdict
    diff = await tracker.check_item(item_id)
    return asdict(diff)


@app.post("/items/{item_id}/detect")
async def detect_extractor(item_id: int):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    result = await tracker.detect_extractor(item.url)
    return result


# ── Snapshots & history ──────────────────────────────────────────────────────

@app.get("/items/{item_id}/snapshots")
async def get_snapshots(
    item_id: int,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    from dataclasses import asdict
    snaps = await db.get_snapshots(item_id, limit, offset)
    return [asdict(s) for s in snaps]


@app.delete("/items/{item_id}/snapshots/errors")
async def delete_error_snapshots(item_id: int):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    count = await db.delete_error_snapshots(item_id)
    return {"deleted": count}


@app.get("/items/{item_id}/diff")
async def get_diff(
    item_id: int,
    old_snapshot_id: int | None = Query(None),
    new_snapshot_id: int | None = Query(None),
    source: str | None = Query(None),
):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")

    if old_snapshot_id and new_snapshot_id:
        old_snap = await db.get_snapshot_by_id(old_snapshot_id)
        new_snap = await db.get_snapshot_by_id(new_snapshot_id)
        if not old_snap or not new_snap:
            raise HTTPException(404, "Snapshot not found")
        if old_snap.item_id != item_id or new_snap.item_id != item_id:
            raise HTTPException(400, "Snapshots do not belong to this item")
    else:
        snaps = await db.get_snapshots(item_id, limit=2)
        if len(snaps) < 2:
            return {"changed": False, "diff_type": "insufficient_data"}
        new_snap = snaps[0]
        old_snap = snaps[1]

    from tracker.diff import compute_diff
    from dataclasses import asdict
    if source == "full_page":
        old_val = old_snap.raw_value or old_snap.extracted_value
        new_val = new_snap.raw_value or new_snap.extracted_value
    else:
        old_val = old_snap.extracted_value
        new_val = new_snap.extracted_value
    diff = await asyncio.to_thread(
        compute_diff, old_val, new_val,
        diff_mode=item.tracking_mode,
    )
    result = asdict(diff)
    result["old_snapshot_id"] = old_snap.id
    result["old_snapshot_date"] = old_snap.fetched_at
    result["new_snapshot_id"] = new_snap.id
    result["new_snapshot_date"] = new_snap.fetched_at
    return result


@app.get("/items/{item_id}/price-summary")
async def price_summary(item_id: int, since: str = Query("")):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    if not since:
        since = "2000-01-01T00:00:00"
    return await db.get_price_range_summary(item_id, since)


# ── Scheduling ────────────────────────────────────────────────────────────────

@app.post("/schedule/preview")
async def schedule_preview(request: Request):
    body = await _json_object(request)
    cron_expr = body.get("cron", "")
    if not cron_expr:
        raise HTTPException(400, "Missing cron expression")
    try:
        from tracker.scheduler import preview_schedule
        times = preview_schedule(cron_expr, count=body.get("count", 5))
        return {"next_runs": times}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/schedule/status")
async def schedule_status():
    """Per-item auto-refresh state, so the UI can show what is (and isn't) checked on its own."""
    from tracker.scheduler import validate_cron
    sched = tracker.scheduler
    running = bool(sched and sched.running)
    items = await db.list_items()
    last_ok = await db.get_last_ok_times()
    out = []
    for item in items:
        schedule = (item.check_schedule or "").strip()
        error = validate_cron(schedule) if schedule else None
        next_run = sched.next_run_time(item.id) if sched else None
        if not item.active:
            state = "auto_paused" if item.paused_reason == "errors" else "paused"
        elif not schedule:
            state = "manual"
        elif error:
            state = "invalid_schedule"
        elif not running or next_run is None:
            state = "not_registered"
        else:
            state = "scheduled"
        review = None
        if item.schedule_review == "pending":
            from tracker.scheduler import legacy_weekday_review
            r = legacy_weekday_review(item.schedule_legacy or "") or {}
            review = {"original": item.schedule_legacy, "legacy": r.get("legacy"),
                      "standard": r.get("standard")}
        out.append({
            "item_id": item.id,
            "state": state,
            "review": review,
            "next_run_at": next_run.isoformat() if next_run and state == "scheduled" else None,
            "last_ok_at": last_ok.get(item.id),
            "schedule_error": error,
        })
    return {
        "scheduler_running": running,
        "timezone": sched.timezone if sched else None,
        "now": datetime.now(timezone.utc).isoformat(),
        "items": out,
    }


# ── Alert rules ───────────────────────────────────────────────────────────────

@app.get("/items/{item_id}/alerts")
async def get_item_alerts(item_id: int):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    return item.alert_rules


@app.put("/items/{item_id}/alerts")
async def set_item_alerts(item_id: int, request: Request):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    rules = _validated_alert_rules(await request.json())
    await db.update_item(item_id, alert_rules=rules)
    return rules


# ── Digest config ─────────────────────────────────────────────────────────────

@app.get("/items/{item_id}/digest")
async def get_item_digest(item_id: int):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    return item.digest_config


@app.put("/items/{item_id}/digest")
async def set_item_digest(item_id: int, request: Request):
    item = await db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Item not found")
    config = _validated_digest_config(await request.json())
    await db.update_item(item_id, digest_config=config)
    return config


# ── Alert history & queue ─────────────────────────────────────────────────────

@app.get("/alerts")
async def list_alerts(
    item_id: int | None = None,
    acknowledged: bool | None = None,
    type: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    return await db.get_alerts(item_id, acknowledged, type, limit, offset)


@app.post("/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(alert_id: int):
    ok = await db.acknowledge_alert(alert_id)
    if not ok:
        raise HTTPException(404, "Alert not found")
    return {"ok": True}


@app.get("/queue")
async def get_queue(limit: int = Query(50, ge=1)):
    return await db.get_queue(limit)


@app.post("/queue/{queue_id}/retry")
async def retry_queue(queue_id: int):
    ok = await db.retry_queue_item(queue_id)
    if not ok:
        raise HTTPException(404, "Queue item not found or not retryable")
    return {"ok": True}


# ── Backends ──────────────────────────────────────────────────────────────────

@app.get("/backends")
async def list_backends():
    try:
        from tracker.alerts.backends import BACKENDS
        return {name: {"name": name, "config_schema": b.config_schema}
                for name, b in BACKENDS.items()}
    except ImportError:
        return {}


@app.post("/backends/{name}/validate")
async def validate_backend(name: str, request: Request):
    try:
        from tracker.alerts.backends import BACKENDS
        backend = BACKENDS.get(name)
        if not backend:
            raise HTTPException(404, f"Backend '{name}' not found")
        config = await request.json()
        ok = await backend.validate_config(config)
        return {"valid": ok}
    except ImportError:
        raise HTTPException(404, "Alert backends not available")


@app.post("/backends/{name}/test")
async def test_backend(name: str, request: Request):
    """Send a sample notification so the destination can be checked before saving."""
    from tracker.models import AlertEvent
    backend = _backend(name)
    body = await _json_object(request)
    config = body.get("config") or {}
    _check_destination(backend, config, name)
    if name == "smtp" and not os.environ.get("SMTP_HOST"):
        return {"ok": False, "error": "Email isn't set up on the server (SMTP_HOST is empty)"}
    event = AlertEvent(
        item_id=0, item_name=str(body.get("item_name") or "Webtron test"),
        item_url=str(body.get("item_url") or ""), alert_type="test",
        old_value="100.00", new_value="90.00", diff="Test notification from Webtron",
        triggered_at=datetime.now(timezone.utc).isoformat(), metadata={"pct_change": -10.0},
    )
    try:
        ok = await backend.send(event, config)
    except Exception as e:
        return {"ok": False, "error": str(e) or type(e).__name__}
    return {"ok": bool(ok), "error": None if ok else f"{name} didn't accept the notification"}


# ── Proxy (for selector picker) ──────────────────────────────────────────────

@app.get("/proxy")
async def proxy_url(url: str = Query(...)):
    _validated_url(url)
    try:
        async with public_client(timeout=15, follow_redirects=True) as client:
            async with client.stream("GET", url, headers={"User-Agent": "Webtron/0.1"}) as resp:
                raw = await read_capped(resp)
                html = raw.decode(resp.charset_encoding or "utf-8", errors="replace")
                return {"html": html, "status": resp.status_code}
    except BlockedAddressError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Proxy error: {e}")


# ── Export / Import ──────────────────────────────────────────────────────────

@app.get("/export")
async def export_data():
    groups = await db.list_groups()
    items = await db.list_items()
    group_map = {g["id"]: g["name"] for g in groups}

    result = {
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "groups": [{"name": g["name"], "created_at": g["created_at"]} for g in groups],
        "items": [],
    }

    for item in items:
        snapshots = await db.export_snapshots(item.id)
        result["items"].append({
            "url": item.url,
            "name": item.name,
            "fetcher_mode": item.fetcher_mode,
            "tracking_mode": item.tracking_mode,
            "extractor_config": item.extractor_config,
            "check_schedule": item.check_schedule,
            "active": item.active,
            "paused_reason": item.paused_reason,
            "schedule_legacy": item.schedule_legacy,
            "schedule_review": item.schedule_review,
            "alert_rules": item.alert_rules,
            "digest_config": item.digest_config,
            "group_name": group_map.get(item.group_id),
            "snapshots": [
                {
                    "fetched_at": s.fetched_at,
                    "extracted_value": s.extracted_value,
                    "extracted_extra": s.extracted_extra,
                    "fetch_status": s.fetch_status,
                    "error_message": s.error_message,
                }
                for s in snapshots
            ],
        })

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return Response(
        content=json.dumps(result, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="webtron-export-{date_str}.json"'},
    )


async def _json_object(request: Request) -> dict:
    """Parse the request body, answering 400 instead of 500 when it isn't a JSON object."""
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "Body must be valid JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "Body must be a JSON object")
    return body


def _imported_schedule(item_data: dict) -> dict:
    """Schedule fields for an imported item.

    Exports don't record which weekday numbering their cron used. Ones from before standard
    numbering may hold numeric weekdays in APScheduler's meaning, so numbers are treated the
    way the startup migration treats saved schedules: keep the old days and ask.
    """
    from tracker.scheduler import adopt_legacy_schedule
    schedule = (item_data.get("check_schedule") or "").strip()
    legacy, review = item_data.get("schedule_legacy"), item_data.get("schedule_review")
    names_only = not any(ch.isdigit() for ch in (schedule.split() or [""])[-1])
    if (isinstance(legacy, str) and legacy.strip()
            and review in ("pending", "kept_legacy", "used_standard", "replaced") and names_only):
        # A newer export: the schedule is already names-based; carry the review state over.
        return {"check_schedule": schedule, "schedule_legacy": legacy, "schedule_review": review}
    return adopt_legacy_schedule(schedule) if schedule else {"check_schedule": ""}


@app.post("/import")
async def import_data(request: Request):
    body = await _json_object(request)
    if body.get("version") != 1:
        raise HTTPException(400, "Unsupported export version")

    existing_groups = await db.list_groups()
    existing_items = await db.list_items()
    existing_group_names = {g["name"] for g in existing_groups}
    existing_urls = {i.url for i in existing_items}
    group_name_to_id = {g["name"]: g["id"] for g in existing_groups}

    stats = {
        "groups_created": 0, "groups_skipped": 0,
        "items_created": 0, "items_skipped": 0,
        "snapshots_created": 0, "schedules_to_review": 0,
    }

    groups, items = body.get("groups", []), body.get("items", [])
    if not isinstance(groups, list) or not isinstance(items, list):
        raise HTTPException(400, "groups and items must be lists")
    # Check nested types up front so a bad entry can't fail halfway through the writes.
    for n, item_data in enumerate(items):
        if not isinstance(item_data, dict):
            continue  # skipped below
        gname = item_data.get("group_name")
        snaps = item_data.get("snapshots", [])
        if gname is not None and not isinstance(gname, str):
            raise HTTPException(400, f"items[{n}].group_name must be a string")
        if not isinstance(snaps, list) or not all(isinstance(x, dict) for x in snaps):
            raise HTTPException(400, f"items[{n}].snapshots must be a list of objects")
        for field in ("fetched_at", "extracted_value", "fetch_status", "error_message"):
            if any(not isinstance(x.get(field), (str, int, float, type(None))) for x in snaps):
                raise HTTPException(400, f"items[{n}].snapshots[].{field} must be a string")
        if any(not isinstance(x.get("extracted_extra") or {}, dict) for x in snaps):
            raise HTTPException(400, f"items[{n}].snapshots[].extracted_extra must be an object")
        for field in ("schedule_legacy", "schedule_review", "paused_reason"):
            if not isinstance(item_data.get(field), (str, type(None))):
                raise HTTPException(400, f"items[{n}].{field} must be a string")
        for field in ("name", "fetcher_mode", "tracking_mode", "check_schedule"):
            if not isinstance(item_data.get(field, ""), str):
                raise HTTPException(400, f"items[{n}].{field} must be a string")
        if not isinstance(item_data.get("active", True), (bool, int)):
            raise HTTPException(400, f"items[{n}].active must be a boolean")
        if not isinstance(item_data.get("alert_rules", []), list):
            raise HTTPException(400, f"items[{n}].alert_rules must be a list")
        if not isinstance(item_data.get("digest_config", {}), dict):
            raise HTTPException(400, f"items[{n}].digest_config must be an object")
        _validated_extractor_config(item_data.get("extractor_config", {}))

    for g in groups:
        name = g.get("name", "") if isinstance(g, dict) else ""
        name = name.strip() if isinstance(name, str) else ""
        if not name or name in existing_group_names:
            stats["groups_skipped"] += 1
            continue
        new_group = await db.save_group(name)
        group_name_to_id[name] = new_group["id"]
        existing_group_names.add(name)
        stats["groups_created"] += 1

    for item_data in items:
        url = item_data.get("url", "") if isinstance(item_data, dict) else ""
        url = url.strip() if isinstance(url, str) else ""
        if not url or url in existing_urls:
            stats["items_skipped"] += 1
            continue
        try:
            require_web_url(url)
        except ValueError:
            stats["items_skipped"] += 1
            continue

        gname = item_data.get("group_name")
        group_id = group_name_to_id.get(gname) if gname else None
        sched = _imported_schedule(item_data)

        item = Item(
            url=url,
            name=item_data.get("name", ""),
            fetcher_mode=item_data.get("fetcher_mode", "http"),
            tracking_mode=item_data.get("tracking_mode", "price"),
            extractor_config=item_data.get("extractor_config", {}),
            check_schedule=sched["check_schedule"],
            active=item_data.get("active", True),
            alert_rules=ensure_rule_ids(item_data.get("alert_rules", [])),
            digest_config=item_data.get("digest_config", {}),
            group_id=group_id,
        )
        item = await db.save_item(item)
        stats["items_created"] += 1
        if "schedule_review" in sched:
            item = await db.update_item(item.id, schedule_legacy=sched["schedule_legacy"],
                                        schedule_review=sched["schedule_review"])
            stats["schedules_to_review"] += sched["schedule_review"] == "pending"
        if not item.active:
            reason = item_data.get("paused_reason")
            await db.update_item(
                item.id, paused_reason=reason if reason in ("manual", "errors") else "manual")

        if tracker.scheduler and item.check_schedule and item.active:
            tracker.scheduler.add_job(item)

        snapshots = item_data.get("snapshots", [])
        for snap in snapshots:
            await db.save_snapshot(
                item_id=item.id,
                extracted_value=snap.get("extracted_value"),
                extracted_extra=snap.get("extracted_extra"),
                fetch_status=snap.get("fetch_status", "ok"),
                error_message=snap.get("error_message"),
                fetched_at=snap.get("fetched_at"),
            )
            stats["snapshots_created"] += 1

        if snapshots:
            last = max(snapshots, key=lambda s: s.get("fetched_at") or "")
            ok_times = [s.get("fetched_at") for s in snapshots
                        if s.get("fetch_status", "ok") in ("ok", "unchanged") and s.get("fetched_at")]
            await db.update_item(item.id,
                last_checked_at=last.get("fetched_at"),
                last_value=last.get("extracted_value"),
                last_extra=last.get("extracted_extra", {}),
                # Checked before, even if it was sold out when exported: a price later is a return.
                first_ok_at=min(ok_times) if ok_times else None,
            )

        existing_urls.add(url)

    return stats


@app.get("/export/snapshots/csv")
async def export_snapshots_csv(item_id: int | None = None):
    if item_id is not None:
        item = await db.get_item(item_id)
        if not item:
            raise HTTPException(404, "Item not found")
        items = [item]
    else:
        items = await db.list_items()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["item_url", "item_name", "fetched_at", "extracted_value",
                      "extracted_extra", "fetch_status", "error_message"])

    for item in items:
        snapshots = await db.export_snapshots(item.id)
        for s in snapshots:
            writer.writerow([
                item.url,
                item.name,
                s.fetched_at,
                s.extracted_value or "",
                json.dumps(s.extracted_extra) if s.extracted_extra else "",
                s.fetch_status,
                s.error_message or "",
            ])

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    slug = item.name.replace(" ", "-").lower()[:30] + "-" if item_id and items else ""
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="webtron-snapshots-{slug}{date_str}.csv"'},
    )


@app.post("/import/snapshots/csv")
async def import_snapshots_csv(request: Request):
    body = await request.body()
    text = body.decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))

    items = await db.list_items()
    url_to_item = {i.url: i for i in items}

    stats = {"snapshots_created": 0, "rows_skipped": 0}
    affected_items = {}

    for row in reader:
        url = row.get("item_url", "").strip()
        item = url_to_item.get(url)
        if not item:
            stats["rows_skipped"] += 1
            continue

        extra = {}
        if row.get("extracted_extra"):
            try:
                extra = json.loads(row["extracted_extra"])
            except json.JSONDecodeError:
                pass

        await db.save_snapshot(
            item_id=item.id,
            extracted_value=row.get("extracted_value") or None,
            extracted_extra=extra,
            fetch_status=row.get("fetch_status", "ok"),
            error_message=row.get("error_message") or None,
            fetched_at=row.get("fetched_at"),
        )
        stats["snapshots_created"] += 1

        fetched_at = row.get("fetched_at", "")
        if item.id not in affected_items or fetched_at > affected_items[item.id]:
            affected_items[item.id] = fetched_at

    for item_id, latest_at in affected_items.items():
        item = await db.get_item(item_id)
        if item and (not item.last_checked_at or latest_at > item.last_checked_at):
            snaps = await db.get_snapshots(item_id, limit=1)
            if snaps:
                await db.update_item(item_id,
                    last_checked_at=snaps[0].fetched_at,
                    last_value=snaps[0].extracted_value,
                    last_extra=snaps[0].extracted_extra,
                )

    return stats


# ── Bulk URL import ──────────────────────────────────────────────────────────

@app.post("/import/urls")
async def import_urls(request: Request):
    body = await _json_object(request)
    raw = body.get("urls", "")
    if isinstance(raw, str):
        raw = raw.split("\n")
    if not isinstance(raw, list):
        raise HTTPException(400, "urls must be a string or a list of strings")
    urls = [u.strip() for u in raw if isinstance(u, str) and u.strip()]
    if not urls:
        raise HTTPException(400, "No URLs provided")

    existing = await db.list_items()
    existing_urls = {i.url for i in existing}

    stats = {"created": 0, "skipped": 0, "skipped_duplicate": 0, "skipped_invalid": 0,
             "created_ids": []}
    for url in urls:
        if url in existing_urls:
            stats["skipped"] += 1
            stats["skipped_duplicate"] += 1
            continue
        try:
            require_web_url(url)
        except ValueError:
            stats["skipped"] += 1
            stats["skipped_invalid"] += 1
            continue
        item = Item(url=url, name="", fetcher_mode="http", tracking_mode="price")
        item = await db.save_item(item)
        existing_urls.add(url)
        stats["created"] += 1
        stats["created_ids"].append(item.id)

    return stats


# ── Static files (frontend + screenshots) ────────────────────────────────────

os.makedirs("data/screenshots", exist_ok=True)
app.mount("/data/screenshots", StaticFiles(directory="data/screenshots"), name="screenshots")

if os.path.isdir("frontend"):
    app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")
