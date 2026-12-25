"""Auto-refresh scheduling: cron parsing, validation, pause reasons and /schedule/status."""

from datetime import datetime

import pytest

from tracker.scheduler import _standard_dow, preview_schedule, validate_cron


def _status(client, auth, item_id):
    body = client.get("/schedule/status", headers=auth).json()
    return next(i for i in body["items"] if i["item_id"] == item_id)


def _create(client, auth, **fields):
    body = {"url": "https://example.invalid/p", "name": "t", **fields}
    r = client.post("/items", json=body, headers=auth)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("field,expected", [
    ("*", "*"),
    ("1", "mon"),
    ("0", "sun"),
    ("7", "sun"),
    ("1-5", "mon,tue,wed,thu,fri"),
    ("*/2", "sun,tue,thu,sat"),
    ("mon-fri", "mon-fri"),
    ("1,wed", "mon,wed"),
    ("7,mon", "sun,mon"),
    ("1/2", "sun,mon,wed,fri"),
    ("0-7", "sun,mon,tue,wed,thu,fri,sat"),
])
def test_weekdays_use_standard_cron_numbering(field, expected):
    assert _standard_dow(field) == expected


@pytest.mark.parametrize("cron,weekday", [("0 9 * * 1", 0), ("0 9 * * 7", 6), ("0 9 * * sun", 6)])
def test_preview_lands_on_requested_weekday(cron, weekday):
    runs = [datetime.fromisoformat(t) for t in preview_schedule(cron, 3)]
    assert runs and all(r.weekday() == weekday for r in runs)


def test_preview_times_are_distinct_and_increasing():
    runs = preview_schedule("*/15 * * * *", 5)
    assert len(runs) == 5
    parsed = [datetime.fromisoformat(t) for t in runs]
    assert all(b > a for a, b in zip(parsed, parsed[1:]))


@pytest.mark.parametrize("cron", ["bad", "61 * * * *", "0 9 * * 8", "* * * *",
                                  "0 9 * * mon-5", "0 9 * * 1/0"])
def test_invalid_cron_reported(cron):
    assert validate_cron(cron)


def test_create_and_patch_reject_invalid_schedule(client, auth):
    r = client.post("/items", json={"url": "https://example.invalid/", "check_schedule": "nope"},
                    headers=auth)
    assert r.status_code == 400
    item = _create(client, auth)
    r = client.patch(f"/items/{item['id']}", json={"check_schedule": "0 9 * * 8"}, headers=auth)
    assert r.status_code == 400
    r = client.patch(f"/items/{item['id']}", json={"check_schedule": 5}, headers=auth)
    assert r.status_code == 400


def test_status_states(client, auth):
    scheduled = _create(client, auth, check_schedule="*/15 * * * *")
    manual = _create(client, auth)
    paused = _create(client, auth, check_schedule="0 * * * *")
    client.patch(f"/items/{paused['id']}", json={"active": False}, headers=auth)

    body = client.get("/schedule/status", headers=auth).json()
    assert body["scheduler_running"] is True
    assert body["timezone"]
    by_id = {i["item_id"]: i for i in body["items"]}
    assert by_id[scheduled["id"]]["state"] == "scheduled"
    assert by_id[scheduled["id"]]["next_run_at"]
    assert by_id[manual["id"]]["state"] == "manual"
    assert by_id[manual["id"]]["next_run_at"] is None
    assert by_id[paused["id"]]["state"] == "paused"


def test_invalid_schedule_from_import_is_flagged(client, auth):
    data = {"version": 1, "groups": [], "items": [
        {"url": "https://example.invalid/imported-bad-cron", "check_schedule": "every day"},
    ]}
    r = client.post("/import", json=data, headers=auth)
    assert r.status_code == 200
    assert r.json()["items_created"] == 1
    items = client.get("/items", headers=auth).json()
    item = next(i for i in items if i["url"].endswith("imported-bad-cron"))
    st = _status(client, auth, item["id"])
    assert st["state"] == "invalid_schedule"
    assert st["schedule_error"]


def test_pause_reason_manual_then_cleared(client, auth):
    item = _create(client, auth, check_schedule="0 * * * *")
    r = client.patch(f"/items/{item['id']}", json={"active": False}, headers=auth)
    assert r.json()["paused_reason"] == "manual"
    r = client.patch(f"/items/{item['id']}", json={"active": True}, headers=auth)
    assert r.json()["paused_reason"] == ""
    assert _status(client, auth, item["id"])["state"] == "scheduled"


def test_auto_pause_stops_the_job(client, auth):
    import api

    # .invalid never resolves, so every check fails; pause after the first error.
    item = _create(client, auth, check_schedule="*/15 * * * *",
                   extractor_config={"error_pause_threshold": 1})
    assert api.tracker.scheduler.next_run_time(item["id"]) is not None
    r = client.post(f"/items/{item['id']}/check", headers=auth)
    assert r.json()["diff_type"] == "error"

    got = client.get(f"/items/{item['id']}", headers=auth).json()
    assert got["active"] is False and got["paused_reason"] == "errors"
    assert api.tracker.scheduler.next_run_time(item["id"]) is None
    assert _status(client, auth, item["id"])["state"] == "auto_paused"

    # Resuming by hand puts it back on the schedule.
    client.patch(f"/items/{item['id']}", json={"active": True}, headers=auth)
    assert _status(client, auth, item["id"])["state"] == "scheduled"


def test_scheduled_run_skips_item_paused_behind_its_back(client, auth):
    import api
    from tracker import db

    item = _create(client, auth, check_schedule="*/15 * * * *")
    client.portal.call(lambda: db.update_item(item["id"], active=False))
    client.portal.call(api.tracker.scheduler._run_check, item["id"])

    assert api.tracker.scheduler.next_run_time(item["id"]) is None
    snaps = client.get(f"/items/{item['id']}/snapshots", headers=auth).json()
    assert snaps == []


def test_unchanged_304_counts_as_last_success(client, auth):
    data = {"version": 1, "groups": [], "items": [{
        "url": "https://example.invalid/etag-item", "check_schedule": "0 * * * *",
        "snapshots": [
            {"fetched_at": "2026-01-01T00:00:00+00:00", "extracted_value": "5", "fetch_status": "ok"},
            {"fetched_at": "2026-01-02T00:00:00+00:00", "extracted_value": "5", "fetch_status": "unchanged"},
        ],
    }]}
    client.post("/import", json=data, headers=auth)
    item = next(i for i in client.get("/items", headers=auth).json() if i["url"].endswith("etag-item"))
    assert _status(client, auth, item["id"])["last_ok_at"].startswith("2026-01-02")


def test_export_import_keeps_auto_pause_reason(client, auth):
    data = {"version": 1, "groups": [], "items": [
        {"url": "https://example.invalid/was-auto-paused", "active": False, "paused_reason": "errors"},
        {"url": "https://example.invalid/old-export-paused", "active": False},
    ]}
    client.post("/import", json=data, headers=auth)
    items = {i["url"]: i for i in client.get("/items", headers=auth).json()}
    auto = items["https://example.invalid/was-auto-paused"]
    old = items["https://example.invalid/old-export-paused"]
    assert auto["paused_reason"] == "errors"
    assert _status(client, auth, auto["id"])["state"] == "auto_paused"
    assert old["paused_reason"] == "manual"
    exported = client.get("/export", headers=auth).json()
    row = next(i for i in exported["items"] if i["url"] == auto["url"])
    assert row["paused_reason"] == "errors"


# ── Schedules saved under the old weekday numbering ──────────────────────────

def test_new_schedules_are_stored_with_day_names(client, auth):
    item = _create(client, auth, check_schedule="0 9 * * 1-5")
    assert item["check_schedule"] == "0 9 * * mon,tue,wed,thu,fri"
    assert item["schedule_review"] == ""


def test_migration_keeps_old_days_and_flags_review(tmp_path):
    import asyncio
    import sqlite3
    from tracker import db

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '', fetcher_mode TEXT NOT NULL DEFAULT 'http',
            tracking_mode TEXT NOT NULL DEFAULT 'price', extractor_config TEXT NOT NULL DEFAULT '{}',
            check_schedule TEXT NOT NULL DEFAULT '', active BOOLEAN NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL, last_checked_at TEXT, last_value TEXT,
            last_extra TEXT NOT NULL DEFAULT '{}', alert_rules TEXT NOT NULL DEFAULT '[]',
            digest_config TEXT NOT NULL DEFAULT '{}');
    """)
    rows = [("a", "0 9 * * 1-5", 1), ("b", "0 9 * * 7", 1), ("c", "*/15 * * * *", 1),
            ("d", "0 9 * * 0-6", 1), ("e", "30 8 * * 1,3,5", 0)]
    old.executemany("INSERT INTO items (url, check_schedule, active, created_at) VALUES (?, ?, ?, 'x')", rows)
    old.commit()
    old.close()

    async def run():
        await db.init_db(str(path))
        try:
            first = {i.url: i for i in await db.list_items()}
        finally:
            await db.close_db()
        await db.init_db(str(path))  # a second start must not reinterpret anything
        try:
            second = {i.url: i for i in await db.list_items()}
        finally:
            await db.close_db()
        return first, second

    saved = db._db  # the app's connection from the API tests
    try:
        first, second = asyncio.run(run())
    finally:
        db._db = saved

    # What APScheduler actually ran (0=Mon), pinned with names, original kept for review.
    assert first["a"].check_schedule == "0 9 * * tue,wed,thu,fri,sat"
    assert (first["a"].schedule_legacy, first["a"].schedule_review) == ("0 9 * * 1-5", "pending")
    # Rejected before (7): stays off rather than starting to run.
    assert first["b"].check_schedule == "" and first["b"].schedule_review == "pending"
    # No weekday numbers / both readings agree: nothing to ask.
    assert first["c"].check_schedule == "*/15 * * * *" and first["c"].schedule_review == ""
    assert first["d"].check_schedule == "0 9 * * *" and first["d"].schedule_review == ""
    # Inactive items are migrated too.
    assert first["e"].check_schedule == "30 8 * * tue,thu,sat" and first["e"].schedule_review == "pending"
    assert {k: (v.check_schedule, v.schedule_review) for k, v in second.items()} == \
           {k: (v.check_schedule, v.schedule_review) for k, v in first.items()}


def _import_old(client, auth, url, schedule, **extra):
    data = {"version": 1, "groups": [], "items": [{"url": url, "check_schedule": schedule, **extra}]}
    stats = client.post("/import", json=data, headers=auth).json()
    item = next(i for i in client.get("/items", headers=auth).json() if i["url"] == url)
    return item, stats


def test_old_export_import_is_pinned_and_reviewed(client, auth):
    item, stats = _import_old(client, auth, "https://example.invalid/old-weekdays", "0 9 * * 1-5")
    assert stats["schedules_to_review"] == 1
    assert item["check_schedule"] == "0 9 * * tue,wed,thu,fri,sat"
    st = _status(client, auth, item["id"])
    assert st["state"] == "scheduled"
    assert st["review"] == {"original": "0 9 * * 1-5",
                            "legacy": "0 9 * * tue,wed,thu,fri,sat",
                            "standard": "0 9 * * mon,tue,wed,thu,fri"}
    assert datetime.fromisoformat(st["next_run_at"]).weekday() in (1, 2, 3, 4, 5)


def test_review_choices(client, auth):
    keep, _ = _import_old(client, auth, "https://example.invalid/keep-old", "0 9 * * 1")
    use, _ = _import_old(client, auth, "https://example.invalid/use-std", "0 9 * * 1")
    off, _ = _import_old(client, auth, "https://example.invalid/was-rejected", "0 9 * * 7")

    r = client.patch(f"/items/{keep['id']}", json={"schedule_review": "kept_legacy"}, headers=auth)
    assert (r.json()["check_schedule"], r.json()["schedule_review"]) == ("0 9 * * tue", "kept_legacy")
    r = client.patch(f"/items/{use['id']}", json={"schedule_review": "used_standard"}, headers=auth)
    assert (r.json()["check_schedule"], r.json()["schedule_review"]) == ("0 9 * * mon", "used_standard")
    assert _status(client, auth, use["id"])["state"] == "scheduled"
    assert _status(client, auth, use["id"])["review"] is None

    assert _status(client, auth, off["id"])["state"] == "manual"
    r = client.patch(f"/items/{off['id']}", json={"schedule_review": "used_standard"}, headers=auth)
    assert r.json()["check_schedule"] == "0 9 * * sun"

    # Only pending items can be resolved, and only with the two choices.
    assert client.patch(f"/items/{keep['id']}", json={"schedule_review": "kept_legacy"},
                        headers=auth).status_code == 400
    other, _ = _import_old(client, auth, "https://example.invalid/bad-choice", "0 9 * * 2")
    assert client.patch(f"/items/{other['id']}", json={"schedule_review": "pending"},
                        headers=auth).status_code == 400


def test_unrelated_edit_does_not_resolve_review(client, auth):
    item, _ = _import_old(client, auth, "https://example.invalid/form-save", "0 9 * * 3")
    # The edit form re-sends the unchanged schedule along with other fields.
    r = client.patch(f"/items/{item['id']}", json={"name": "renamed",
                     "check_schedule": item["check_schedule"]}, headers=auth)
    assert r.json()["schedule_review"] == "pending"
    r = client.patch(f"/items/{item['id']}", json={"check_schedule": "0 * * * *"}, headers=auth)
    assert r.json()["schedule_review"] == "replaced"


def test_export_round_trip_keeps_pending_review(client, auth):
    item, _ = _import_old(client, auth, "https://example.invalid/round-trip", "0 9 * * 4")
    exported = next(i for i in client.get("/export", headers=auth).json()["items"]
                    if i["url"] == item["url"])
    exported["url"] = "https://example.invalid/round-trip-2"
    data = {"version": 1, "groups": [], "items": [exported]}
    client.post("/import", json=data, headers=auth)
    again = next(i for i in client.get("/items", headers=auth).json() if i["url"].endswith("round-trip-2"))
    assert (again["check_schedule"], again["schedule_legacy"], again["schedule_review"]) == \
           ("0 9 * * fri", "0 9 * * 4", "pending")


def test_resolution_conflicts_rejected_and_job_moves(client, auth):
    import api

    item, _ = _import_old(client, auth, "https://example.invalid/conflict", "0 9 * * 1")
    r = client.patch(f"/items/{item['id']}", json={"schedule_review": "kept_legacy",
                     "check_schedule": "0 9 * * fri"}, headers=auth)
    assert r.status_code == 400
    assert api.tracker.scheduler.next_run_time(item["id"]).weekday() == 1  # still Tuesday

    r = client.patch(f"/items/{item['id']}", json={"schedule_review": "used_standard"}, headers=auth)
    assert r.status_code == 200
    assert api.tracker.scheduler.next_run_time(item["id"]).weekday() == 0  # now Monday


def test_canonical_keeps_day_of_month():
    from tracker.scheduler import canonical_cron
    assert canonical_cron("0 9 1 * 1") == "0 9 1 * mon"


def test_failed_migration_rolls_back_and_retries(tmp_path, monkeypatch):
    import asyncio
    import sqlite3
    from tracker import db, scheduler

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '', fetcher_mode TEXT NOT NULL DEFAULT 'http',
            tracking_mode TEXT NOT NULL DEFAULT 'price', extractor_config TEXT NOT NULL DEFAULT '{}',
            check_schedule TEXT NOT NULL DEFAULT '', active BOOLEAN NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL, last_checked_at TEXT, last_value TEXT,
            last_extra TEXT NOT NULL DEFAULT '{}', alert_rules TEXT NOT NULL DEFAULT '[]',
            digest_config TEXT NOT NULL DEFAULT '{}');
        INSERT INTO items (url, check_schedule, created_at) VALUES ('a', '0 9 * * 1', 'x');
        INSERT INTO items (url, check_schedule, created_at) VALUES ('b', '0 9 * * 2', 'x');
    """)
    old.commit()
    old.close()

    real = scheduler.adopt_legacy_schedule
    calls = []

    def flaky(expr):
        calls.append(expr)
        if len(calls) == 2:
            raise RuntimeError("boom")  # after the first row was already rewritten
        return real(expr)

    async def start():
        await db.init_db(str(path))
        try:
            return {i.url: (i.check_schedule, i.schedule_review) for i in await db.list_items()}
        finally:
            await db.close_db()

    saved = db._db  # the app's connection from the API tests: set aside, never closed here
    db._db = None
    try:
        monkeypatch.setattr(scheduler, "adopt_legacy_schedule", flaky)
        with pytest.raises(RuntimeError):
            asyncio.run(start())
        if db._db is not None:
            asyncio.run(db._db.close())
            db._db = None
        cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(items)")}
        assert "schedule_review" not in cols  # nothing half-applied
        rows = dict(sqlite3.connect(path).execute("SELECT url, check_schedule FROM items"))
        assert rows == {"a": "0 9 * * 1", "b": "0 9 * * 2"}

        monkeypatch.setattr(scheduler, "adopt_legacy_schedule", real)
        assert asyncio.run(start()) == {"a": ("0 9 * * tue", "pending"), "b": ("0 9 * * wed", "pending")}
    finally:
        db._db = saved
