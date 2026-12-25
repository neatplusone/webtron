"""Database access layer — all SQL lives here exclusively."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import aiosqlite

from tracker.models import Item, Snapshot, row_to_item, row_to_snapshot

_db: aiosqlite.Connection | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    fetcher_mode TEXT NOT NULL DEFAULT 'http',
    tracking_mode TEXT NOT NULL DEFAULT 'price',
    extractor_config TEXT NOT NULL DEFAULT '{}',
    check_schedule TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_checked_at TEXT,
    last_value TEXT,
    last_extra TEXT NOT NULL DEFAULT '{}',
    alert_rules TEXT NOT NULL DEFAULT '[]',
    digest_config TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    fetched_at TEXT NOT NULL,
    raw_value TEXT,
    extracted_value TEXT,
    extracted_extra TEXT NOT NULL DEFAULT '{}',
    fetch_status TEXT NOT NULL DEFAULT 'ok',
    error_message TEXT,
    screenshot_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_snapshots_item ON snapshots(item_id, fetched_at DESC);

CREATE TABLE IF NOT EXISTS alert_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    event TEXT NOT NULL,
    backend_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alert_queue_status ON alert_queue(status, next_retry_at);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    queue_id INTEGER REFERENCES alert_queue(id),
    triggered_at TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    acknowledged BOOLEAN NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_alerts_item ON alerts(item_id, triggered_at DESC);

CREATE TABLE IF NOT EXISTS digest_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at TEXT NOT NULL,
    items_included TEXT NOT NULL DEFAULT '[]',
    backend_name TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _migrate_tracking_mode(conn: aiosqlite.Connection) -> None:
    """Add tracking_mode column if missing (handles pre-existing databases)."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "tracking_mode" not in columns:
        await conn.execute(
            "ALTER TABLE items ADD COLUMN tracking_mode TEXT NOT NULL DEFAULT 'price'"
        )
        await conn.commit()


async def _migrate_extra_fields(conn: aiosqlite.Connection) -> None:
    """Add extracted_extra / last_extra columns if missing."""
    cursor = await conn.execute("PRAGMA table_info(snapshots)")
    snap_cols = {row[1] for row in await cursor.fetchall()}
    if "extracted_extra" not in snap_cols:
        await conn.execute(
            "ALTER TABLE snapshots ADD COLUMN extracted_extra TEXT NOT NULL DEFAULT '{}'"
        )

    cursor = await conn.execute("PRAGMA table_info(items)")
    item_cols = {row[1] for row in await cursor.fetchall()}
    if "last_extra" not in item_cols:
        await conn.execute(
            "ALTER TABLE items ADD COLUMN last_extra TEXT NOT NULL DEFAULT '{}'"
        )

    await conn.commit()


async def _migrate_group_id(conn: aiosqlite.Connection) -> None:
    """Add group_id column to items if missing."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "group_id" not in columns:
        await conn.execute("ALTER TABLE items ADD COLUMN group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL")
        await conn.commit()


async def _migrate_consecutive_errors(conn: aiosqlite.Connection) -> None:
    """Add consecutive_errors column to items if missing."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "consecutive_errors" not in columns:
        await conn.execute(
            "ALTER TABLE items ADD COLUMN consecutive_errors INTEGER NOT NULL DEFAULT 0"
        )
        await conn.commit()


async def _migrate_paused_reason(conn: aiosqlite.Connection) -> None:
    """Add paused_reason column ('' | 'manual' | 'errors') to items if missing."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "paused_reason" not in columns:
        await conn.execute("ALTER TABLE items ADD COLUMN paused_reason TEXT NOT NULL DEFAULT ''")
        await conn.commit()


async def _migrate_first_ok_at(conn: aiosqlite.Connection) -> None:
    """Add first_ok_at (time of the item's first successful check), backfilled from history."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "first_ok_at" not in columns:
        await conn.execute("ALTER TABLE items ADD COLUMN first_ok_at TEXT")
        await conn.execute(
            """UPDATE items SET first_ok_at = (
                   SELECT MIN(fetched_at) FROM snapshots
                   WHERE snapshots.item_id = items.id AND fetch_status IN ('ok', 'unchanged'))""")
        # History trimmed away, but the item clearly was checked before.
        await conn.execute(
            """UPDATE items SET first_ok_at = COALESCE(last_checked_at, created_at)
               WHERE first_ok_at IS NULL AND last_value IS NOT NULL""")
        await conn.commit()


async def _migrate_alert_rule_id(conn: aiosqlite.Connection) -> None:
    """Record which alert rule (by id) a queued alert belongs to, and give saved rules ids."""
    cursor = await conn.execute("PRAGMA table_info(alert_queue)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "rule_id" not in columns:
        await conn.execute("ALTER TABLE alert_queue ADD COLUMN rule_id TEXT")
        await conn.commit()
    # Idempotent: only rewrites items that still have a rule without an id.
    from tracker.alerts.base import ensure_rule_ids
    cursor = await conn.execute("SELECT id, alert_rules FROM items")
    for item_id, raw in await cursor.fetchall():
        try:
            rules = json.loads(raw or "[]")
        except ValueError:
            continue
        if isinstance(rules, list) and any(isinstance(r, dict) and not r.get("id") for r in rules):
            await conn.execute("UPDATE items SET alert_rules = ? WHERE id = ?",
                               (json.dumps(ensure_rule_ids(rules)), item_id))
    await conn.commit()


async def _migrate_schedule_semantics(conn: aiosqlite.Connection) -> None:
    """One-time: pin schedules written under APScheduler's weekday numbering (0=Mon).

    Cron weekday numbers now follow standard cron (0/7=Sun). Saved schedules with numeric
    weekdays are rewritten to names that keep the days they actually ran on (or left off,
    if APScheduler rejected them), the original goes to schedule_legacy, and the item is
    marked for review so the user picks old or standard days. The schedule_review column
    doubles as the marker: it is added in the same transaction as the rewrite, so the
    rewrite never runs twice.
    """
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "schedule_review" in columns:
        return
    from tracker.scheduler import adopt_legacy_schedule

    await conn.execute("BEGIN")
    try:
        await conn.execute("ALTER TABLE items ADD COLUMN schedule_legacy TEXT")
        await conn.execute("ALTER TABLE items ADD COLUMN schedule_review TEXT NOT NULL DEFAULT ''")
        rows = await conn.execute("SELECT id, check_schedule FROM items WHERE check_schedule != ''")
        for row in await rows.fetchall():
            fields = adopt_legacy_schedule(row["check_schedule"])
            if fields == {"check_schedule": row["check_schedule"]}:
                continue
            sets = ", ".join(f'"{k}" = ?' for k in fields)
            await conn.execute(f"UPDATE items SET {sets} WHERE id = ?", (*fields.values(), row["id"]))
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise


async def _migrate_last_changed_at(conn: aiosqlite.Connection) -> None:
    """Add last_changed_at column and backfill from snapshot history."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "last_changed_at" not in columns:
        await conn.execute("ALTER TABLE items ADD COLUMN last_changed_at TEXT")
        # Backfill: for each item, find the most recent snapshot where the value
        # differs from the previous snapshot (i.e. the last actual change).
        rows = await conn.execute(
            """SELECT s.item_id, s.fetched_at, s.extracted_value
               FROM snapshots s
               WHERE s.fetch_status = 'ok' AND s.extracted_value IS NOT NULL
               ORDER BY s.item_id, s.fetched_at DESC"""
        )
        all_snaps = await rows.fetchall()
        last_changed: dict[int, str] = {}
        prev: dict[int, tuple[str, str]] = {}  # item_id -> (value, fetched_at)
        for snap in all_snaps:
            iid, fat, val = snap[0], snap[1], snap[2]
            if iid in last_changed:
                continue  # already found the change point
            if iid not in prev:
                prev[iid] = (val, fat)
                continue
            if val != prev[iid][0]:
                # prev entry is the more recent one; that's when the change happened
                last_changed[iid] = prev[iid][1]
            else:
                # same value — walk prev back to the oldest consecutive occurrence
                prev[iid] = (val, fat)
        # Items with snapshots but no detected change: use their earliest snapshot
        for iid, (_, fat) in prev.items():
            if iid not in last_changed:
                last_changed[iid] = fat
        for iid, ts in last_changed.items():
            await conn.execute(
                "UPDATE items SET last_changed_at = ? WHERE id = ?", (ts, iid)
            )
        await conn.commit()


async def _migrate_last_pct_change(conn: aiosqlite.Connection) -> None:
    """Add last_pct_change column and backfill from snapshot history."""
    cursor = await conn.execute("PRAGMA table_info(items)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "last_pct_change" not in columns:
        await conn.execute("ALTER TABLE items ADD COLUMN last_pct_change REAL")
        # Backfill: compute pct_change from last two differing snapshots per item
        rows = await conn.execute(
            """SELECT s.item_id, s.extracted_value
               FROM snapshots s
               WHERE s.fetch_status = 'ok' AND s.extracted_value IS NOT NULL
               ORDER BY s.item_id, s.fetched_at DESC"""
        )
        all_snaps = await rows.fetchall()
        pct_changes: dict[int, float] = {}
        prev_val: dict[int, str] = {}
        for snap in all_snaps:
            iid, val = snap[0], snap[1]
            if iid in pct_changes:
                continue
            if iid not in prev_val:
                prev_val[iid] = val
                continue
            if val != prev_val[iid]:
                try:
                    new_f, old_f = float(prev_val[iid]), float(val)
                    if old_f:
                        pct_changes[iid] = round((new_f - old_f) / old_f * 100, 2)
                except (ValueError, TypeError):
                    pass
        for iid, pct in pct_changes.items():
            await conn.execute(
                "UPDATE items SET last_pct_change = ? WHERE id = ?", (pct, iid)
            )
        await conn.commit()


async def init_db(path: str = "data/tracker.db") -> aiosqlite.Connection:
    """Initialize database, create tables, enable WAL. Returns connection."""
    global _db
    conn = await aiosqlite.connect(path)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA foreign_keys=ON")
    await conn.executescript(_SCHEMA)
    await conn.commit()
    await _migrate_tracking_mode(conn)
    await _migrate_extra_fields(conn)
    await _migrate_group_id(conn)
    await _migrate_consecutive_errors(conn)
    await _migrate_last_changed_at(conn)
    await _migrate_last_pct_change(conn)
    await _migrate_paused_reason(conn)
    await _migrate_alert_rule_id(conn)
    await _migrate_first_ok_at(conn)
    await _migrate_schedule_semantics(conn)
    _db = conn
    return conn


async def get_db() -> aiosqlite.Connection:
    """Return the singleton connection, raising if not initialized."""
    if _db is None:
        raise RuntimeError("Database not initialized — call init_db() first")
    return _db


async def close_db() -> None:
    global _db
    if _db:
        await _db.close()
        _db = None


# ── Items ─────────────────────────────────────────────────────────────────────

async def get_item(item_id: int) -> Item | None:
    db = await get_db()
    row = await db.execute("SELECT * FROM items WHERE id = ?", (item_id,))
    row = await row.fetchone()
    return row_to_item(row) if row else None


async def list_items(
    active_only: bool = False,
    tracking_mode: str | None = None,
    has_alerts: bool | None = None,
    group_id: int | None = None,
) -> list[Item]:
    db = await get_db()
    clauses, params = [], []
    if active_only:
        clauses.append("active = 1")
    if tracking_mode is not None:
        clauses.append("tracking_mode = ?")
        params.append(tracking_mode)
    if group_id is not None:
        clauses.append("group_id = ?")
        params.append(group_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM items{where} ORDER BY id"
    rows = await db.execute(sql, params)
    items = [row_to_item(r) for r in await rows.fetchall()]
    if has_alerts is not None:
        if has_alerts:
            items = [i for i in items if len(i.alert_rules) > 0]
        else:
            items = [i for i in items if len(i.alert_rules) == 0]
    return items


async def save_item(item: Item) -> Item:
    db = await get_db()
    now = _now()
    cur = await db.execute(
        """INSERT INTO items (url, name, fetcher_mode, tracking_mode,
           extractor_config, check_schedule, active, created_at,
           last_checked_at, last_value, last_extra, alert_rules, digest_config, group_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            item.url, item.name, item.fetcher_mode, item.tracking_mode,
            json.dumps(item.extractor_config), item.check_schedule,
            int(item.active), now, item.last_checked_at, item.last_value,
            json.dumps(item.last_extra),
            json.dumps(item.alert_rules), json.dumps(item.digest_config),
            item.group_id,
        ),
    )
    await db.commit()
    item.id = cur.lastrowid
    item.created_at = now
    return item


# Column names can't be bound as SQL parameters, so only these may be interpolated.
ITEM_UPDATABLE_COLUMNS = frozenset({
    "url", "name", "fetcher_mode", "tracking_mode", "extractor_config",
    "check_schedule", "active", "last_checked_at", "last_changed_at",
    "last_value", "last_extra", "last_pct_change", "consecutive_errors",
    "alert_rules", "digest_config", "group_id", "paused_reason", "first_ok_at",
    "schedule_legacy", "schedule_review",
})


async def update_item(item_id: int, **fields) -> Item | None:
    db = await get_db()
    json_fields = {"extractor_config", "alert_rules", "digest_config", "last_extra"}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in ITEM_UPDATABLE_COLUMNS:
            raise ValueError(f"Unknown item field: {k!r}")
        if k in json_fields:
            v = json.dumps(v)
        sets.append(f'"{k}" = ?')
        vals.append(v)
    if not sets:
        return await get_item(item_id)
    vals.append(item_id)
    await db.execute(f"UPDATE items SET {', '.join(sets)} WHERE id = ?", vals)
    await db.commit()
    return await get_item(item_id)


async def delete_item(item_id: int) -> bool:
    db = await get_db()
    cur = await db.execute("DELETE FROM items WHERE id = ?", (item_id,))
    await db.commit()
    return cur.rowcount > 0


# ── Groups ────────────────────────────────────────────────────────────────────

async def list_groups() -> list[dict]:
    db = await get_db()
    rows = await db.execute("SELECT * FROM groups ORDER BY name")
    return [dict(r) for r in await rows.fetchall()]


async def get_group(group_id: int) -> dict | None:
    db = await get_db()
    row = await db.execute("SELECT * FROM groups WHERE id = ?", (group_id,))
    row = await row.fetchone()
    return dict(row) if row else None


async def save_group(name: str) -> dict:
    db = await get_db()
    now = _now()
    cur = await db.execute(
        "INSERT INTO groups (name, created_at) VALUES (?, ?)", (name, now)
    )
    await db.commit()
    return {"id": cur.lastrowid, "name": name, "created_at": now}


async def update_group(group_id: int, name: str) -> dict | None:
    db = await get_db()
    await db.execute("UPDATE groups SET name = ? WHERE id = ?", (name, group_id))
    await db.commit()
    return await get_group(group_id)


async def delete_group(group_id: int) -> bool:
    db = await get_db()
    cur = await db.execute("DELETE FROM groups WHERE id = ?", (group_id,))
    await db.commit()
    return cur.rowcount > 0


# ── Snapshots ─────────────────────────────────────────────────────────────────

async def save_snapshot(
    item_id: int,
    raw_value: str | None = None,
    extracted_value: str | None = None,
    extracted_extra: dict | None = None,
    fetch_status: str = "ok",
    error_message: str | None = None,
    screenshot_path: str | None = None,
    fetched_at: str | None = None,
) -> Snapshot:
    db = await get_db()
    now = fetched_at or _now()
    extra = extracted_extra or {}
    cur = await db.execute(
        """INSERT INTO snapshots (item_id, fetched_at, raw_value, extracted_value,
           extracted_extra, fetch_status, error_message, screenshot_path)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (item_id, now, raw_value, extracted_value, json.dumps(extra),
         fetch_status, error_message, screenshot_path),
    )
    await db.commit()
    return Snapshot(
        id=cur.lastrowid, item_id=item_id, fetched_at=now,
        raw_value=raw_value, extracted_value=extracted_value,
        extracted_extra=extra,
        fetch_status=fetch_status, error_message=error_message,
        screenshot_path=screenshot_path,
    )


async def trim_snapshots(item_id: int, max_count: int) -> int:
    """Delete oldest snapshots beyond max_count for an item. Returns count deleted."""
    conn = await get_db()
    cur = await conn.execute(
        """DELETE FROM snapshots WHERE item_id = ? AND id NOT IN (
            SELECT id FROM snapshots WHERE item_id = ?
            ORDER BY fetched_at DESC LIMIT ?
        )""",
        (item_id, item_id, max_count),
    )
    await conn.commit()
    return cur.rowcount


async def delete_error_snapshots(item_id: int) -> int:
    """Delete all non-ok snapshots for an item. Returns count deleted."""
    conn = await get_db()
    cur = await conn.execute(
        "DELETE FROM snapshots WHERE item_id = ? AND fetch_status != 'ok'",
        (item_id,),
    )
    await conn.commit()
    return cur.rowcount


async def get_snapshots(
    item_id: int, limit: int = 50, offset: int = 0,
) -> list[Snapshot]:
    db = await get_db()
    rows = await db.execute(
        """SELECT * FROM snapshots WHERE item_id = ?
           ORDER BY fetched_at DESC LIMIT ? OFFSET ?""",
        (item_id, limit, offset),
    )
    return [row_to_snapshot(r) for r in await rows.fetchall()]


async def get_snapshot_by_id(snapshot_id: int) -> Snapshot | None:
    conn = await get_db()
    row = await conn.execute(
        "SELECT * FROM snapshots WHERE id = ?", (snapshot_id,),
    )
    r = await row.fetchone()
    return row_to_snapshot(r) if r else None


async def export_snapshots(item_id: int) -> list[Snapshot]:
    db = await get_db()
    rows = await db.execute(
        """SELECT id, item_id, fetched_at, NULL AS raw_value,
                  extracted_value, extracted_extra, fetch_status,
                  error_message, NULL AS screenshot_path
           FROM snapshots WHERE item_id = ?
           ORDER BY fetched_at ASC""",
        (item_id,),
    )
    return [row_to_snapshot(r) for r in await rows.fetchall()]


async def get_price_at(item_id: int, dt: str) -> Snapshot | None:
    db = await get_db()
    row = await db.execute(
        """SELECT * FROM snapshots WHERE item_id = ? AND fetched_at <= ?
           ORDER BY fetched_at DESC LIMIT 1""",
        (item_id, dt),
    )
    row = await row.fetchone()
    return row_to_snapshot(row) if row else None


async def get_price_range_summary(item_id: int, since: str) -> dict:
    db = await get_db()
    rows = await db.execute(
        """SELECT extracted_value, fetched_at FROM snapshots
           WHERE item_id = ? AND fetched_at >= ? AND fetch_status = 'ok'
             AND extracted_value IS NOT NULL
           ORDER BY fetched_at ASC""",
        (item_id, since),
    )
    rows = await rows.fetchall()
    if not rows:
        return {"open": None, "close": None, "min": None, "max": None, "pct_change": None}

    values = []
    for r in rows:
        try:
            values.append((float(r["extracted_value"]), r["fetched_at"]))
        except (ValueError, TypeError):
            continue

    if not values:
        return {"open": None, "close": None, "min": None, "max": None, "pct_change": None}

    open_v = values[0][0]
    close_v = values[-1][0]
    min_v = min(v[0] for v in values)
    max_v = max(v[0] for v in values)
    pct = ((close_v - open_v) / open_v * 100) if open_v else None

    return {
        "open": open_v, "close": close_v,
        "min": min_v, "max": max_v,
        "pct_change": round(pct, 2) if pct is not None else None,
    }


async def get_bulk_price_summaries(since: str) -> dict[int, dict]:
    db = await get_db()
    rows = await db.execute(
        """SELECT item_id, extracted_value, fetched_at FROM snapshots
           WHERE fetched_at >= ? AND fetch_status = 'ok'
             AND extracted_value IS NOT NULL
           ORDER BY fetched_at ASC""",
        (since,),
    )
    rows = await rows.fetchall()

    # Group by item_id
    by_item: dict[int, list[float]] = {}
    for r in rows:
        try:
            v = float(r["extracted_value"])
        except (ValueError, TypeError):
            continue
        by_item.setdefault(r["item_id"], []).append(v)

    result = {}
    for item_id, values in by_item.items():
        open_v = values[0]
        close_v = values[-1]
        diff = round(close_v - open_v, 2)
        pct = round((close_v - open_v) / open_v * 100, 2) if open_v else None
        result[item_id] = {"open": open_v, "close": close_v, "diff": diff, "pct_change": pct}
    return result


async def get_last_ok_times() -> dict[int, str]:
    """Most recent successful fetch time per item (an HTTP 304 counts as success)."""
    db = await get_db()
    rows = await db.execute(
        """SELECT item_id, MAX(fetched_at) AS last_ok FROM snapshots
           WHERE fetch_status IN ('ok', 'unchanged') GROUP BY item_id"""
    )
    return {r["item_id"]: r["last_ok"] for r in await rows.fetchall()}


# ── Alert queue ───────────────────────────────────────────────────────────────

async def enqueue_alert(item_id: int, event: str, backend_name: str,
                        rule_id: str | None = None) -> int:
    db = await get_db()
    now = _now()
    cur = await db.execute(
        """INSERT INTO alert_queue (item_id, event, backend_name, rule_id, status,
           retry_count, next_retry_at, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, ?)""",
        (item_id, event, backend_name, rule_id, now, now, now),
    )
    await db.commit()
    return cur.lastrowid


async def get_pending_alerts(limit: int = 20) -> list[dict]:
    db = await get_db()
    now = _now()
    rows = await db.execute(
        """SELECT * FROM alert_queue
           WHERE status IN ('pending', 'failed')
             AND (next_retry_at IS NULL OR next_retry_at <= ?)
           ORDER BY created_at ASC LIMIT ?""",
        (now, limit),
    )
    return [dict(r) for r in await rows.fetchall()]


async def mark_alert_sent(queue_id: int) -> None:
    db = await get_db()
    now = _now()
    await db.execute(
        "UPDATE alert_queue SET status = 'sent', updated_at = ? WHERE id = ?",
        (now, queue_id),
    )
    await db.commit()


async def mark_alert_retry(queue_id: int, next_retry_at: str) -> None:
    db = await get_db()
    now = _now()
    await db.execute(
        """UPDATE alert_queue SET status = 'failed',
           retry_count = retry_count + 1, next_retry_at = ?, updated_at = ?
           WHERE id = ?""",
        (next_retry_at, now, queue_id),
    )
    await db.commit()


async def mark_alert_dead(queue_id: int, error: str = "") -> None:
    db = await get_db()
    now = _now()
    await db.execute(
        """UPDATE alert_queue SET status = 'dead', last_error = ?,
           updated_at = ? WHERE id = ?""",
        (error, now, queue_id),
    )
    await db.commit()


# ── Alert history ─────────────────────────────────────────────────────────────

async def save_alert_history(
    item_id: int, queue_id: int, alert_type: str,
    old_value: str | None, new_value: str | None,
) -> int:
    db = await get_db()
    now = _now()
    cur = await db.execute(
        """INSERT INTO alerts (item_id, queue_id, triggered_at, alert_type,
           old_value, new_value) VALUES (?, ?, ?, ?, ?, ?)""",
        (item_id, queue_id, now, alert_type, old_value, new_value),
    )
    await db.commit()
    return cur.lastrowid


async def get_alerts(
    item_id: int | None = None,
    acknowledged: bool | None = None,
    alert_type: str | None = None,
    limit: int = 50, offset: int = 0,
) -> list[dict]:
    db = await get_db()
    clauses, params = [], []
    if item_id is not None:
        clauses.append("item_id = ?")
        params.append(item_id)
    if acknowledged is not None:
        clauses.append("acknowledged = ?")
        params.append(int(acknowledged))
    if alert_type is not None:
        clauses.append("alert_type = ?")
        params.append(alert_type)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.extend([limit, offset])
    rows = await db.execute(
        f"SELECT * FROM alerts{where} ORDER BY triggered_at DESC LIMIT ? OFFSET ?",
        params,
    )
    return [dict(r) for r in await rows.fetchall()]


async def acknowledge_alert(alert_id: int) -> bool:
    db = await get_db()
    cur = await db.execute(
        "UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,),
    )
    await db.commit()
    return cur.rowcount > 0


async def get_queue(limit: int = 50) -> list[dict]:
    db = await get_db()
    rows = await db.execute(
        """SELECT * FROM alert_queue
           WHERE status IN ('pending', 'failed')
           ORDER BY created_at DESC LIMIT ?""",
        (limit,),
    )
    return [dict(r) for r in await rows.fetchall()]


async def retry_queue_item(queue_id: int) -> bool:
    db = await get_db()
    now = _now()
    cur = await db.execute(
        """UPDATE alert_queue SET status = 'pending', next_retry_at = ?,
           updated_at = ? WHERE id = ? AND status IN ('failed', 'dead')""",
        (now, now, queue_id),
    )
    await db.commit()
    return cur.rowcount > 0


# ── Digest log ────────────────────────────────────────────────────────────────

async def save_digest_log(
    items_included: list[int], backend_name: str, status: str,
) -> int:
    db = await get_db()
    now = _now()
    cur = await db.execute(
        """INSERT INTO digest_log (ran_at, items_included, backend_name, status)
           VALUES (?, ?, ?, ?)""",
        (now, json.dumps(items_included), backend_name, status),
    )
    await db.commit()
    return cur.lastrowid
