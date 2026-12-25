"""Alerts must say where they go, and each alert is sent to its own rule's destination."""


import pytest

from tracker import db
from tracker.alerts import worker as worker_mod
from tracker.alerts.queue import enqueue_alerts
from tracker.models import AlertEvent

URL = "https://shop.example/products/thing"


@pytest.fixture(autouse=True)
def no_live_delivery(client, monkeypatch):
    """Stop the app's alert worker and fake every backend, so no test reaches a real server."""
    import api
    import tracker.alerts.backends as backends

    sent = []

    class Fake:
        def __init__(self, real):
            self.name, self.config_schema = real.name, real.config_schema

        async def send(self, event, config):
            sent.append((self.name, event.alert_type, dict(config)))
            return config.get("topic") != "broken"

    for name, real in list(backends.BACKENDS.items()):
        monkeypatch.setitem(backends.BACKENDS, name, Fake(real))
    worker = api.tracker.alert_worker
    if worker:
        client.portal.call(worker.stop)
    yield sent

    async def drop_undelivered():
        # Undelivered test alerts would otherwise go out through the real backends,
        # which monkeypatch restores after this fixture ends.
        conn = await db.get_db()
        await conn.execute("UPDATE alert_queue SET status = 'dead', last_error = 'test cleanup' "
                           "WHERE status IN ('pending', 'failed')")
        await conn.commit()
    client.portal.call(drop_undelivered)
    if worker:
        client.portal.call(worker.start)


def _item(client, auth, **fields):
    r = client.post("/items", json={"url": URL, "name": "thing", **fields}, headers=auth)
    return r


@pytest.mark.parametrize("rule", [
    {"backend": "ntfy", "config": {}},
    {"backend": "ntfy", "config": {"topic": "  "}},
    {"backend": "smtp", "config": {"title_template": "x"}},
    {"backend": "webhook"},
    {"backend": "apprise", "config": {"url": ""}},
])
def test_rule_without_destination_is_rejected(client, auth, rule):
    r = _item(client, auth, alert_rules=[{**rule, "conditions": {"on": ["price_drop"]}}])
    assert r.status_code == 400 and "required" in r.json()["detail"]


def test_rule_without_destination_rejected_on_update(client, auth):
    item = _item(client, auth).json()
    for path, body in [(f"/items/{item['id']}", {"alert_rules": [{"backend": "ntfy", "config": {}}]}),
                       (f"/items/{item['id']}", {"digest_config": {"enabled": True, "backend": "smtp"}})]:
        assert client.patch(path, json=body, headers=auth).status_code == 400
    r = client.put(f"/items/{item['id']}/alerts", json=[{"backend": "webhook", "config": {}}], headers=auth)
    assert r.status_code == 400


def test_rules_with_destinations_are_saved(client, auth):
    rules = [{"backend": "ntfy", "config": {"topic": "deals"}, "conditions": {"on": ["price_drop"]}}]
    digest = {"enabled": True, "backend": "smtp", "backend_config": {"to": "me@example.com"}}
    r = _item(client, auth, alert_rules=rules, digest_config=digest)
    assert r.status_code == 201
    got = r.json()
    assert got["alert_rules"][0]["config"]["topic"] == "deals"
    assert got["digest_config"]["backend_config"]["to"] == "me@example.com"
    # A disabled digest needs no destination.
    r = client.patch(f"/items/{got['id']}", json={"digest_config": {"enabled": False, "backend": "smtp"}},
                     headers=auth)
    assert r.status_code == 200


def _deliver(client):
    client.portal.call(worker_mod.AlertWorker()._process_pending)


def _queue(client, auth, item_id):
    """Every queued alert of the item, delivered or dead ones included."""
    async def rows():
        conn = await db.get_db()
        cur = await conn.execute("SELECT * FROM alert_queue WHERE item_id = ? ORDER BY id", (item_id,))
        return [dict(r) for r in await cur.fetchall()]
    return client.portal.call(rows)


def test_each_alert_goes_to_its_own_rule(client, auth, no_live_delivery):
    rules = [{"backend": "ntfy", "config": {"topic": "first"}, "conditions": {"on": ["price_drop"]}},
             {"backend": "ntfy", "config": {"topic": "second"}, "conditions": {"on": ["price_drop"]}}]
    item_id = _item(client, auth, alert_rules=rules).json()["id"]

    async def enqueue():
        item = await db.get_item(item_id)
        ev = AlertEvent(item_id=item_id, item_name="thing", alert_type="price_drop")
        await enqueue_alerts(item, [(ev, item.alert_rules[0]), (ev, item.alert_rules[1])])
    client.portal.call(enqueue)
    _deliver(client)
    assert sorted(c["topic"] for _, _, c in no_live_delivery) == ["first", "second"]


def test_alert_for_a_removed_rule_is_dropped_not_redirected(client, auth, no_live_delivery):
    rules = [{"backend": "ntfy", "config": {"topic": "a"}, "conditions": {"on": ["price_drop"]}},
             {"backend": "ntfy", "config": {"topic": "b"}, "conditions": {"on": ["price_drop"]}}]
    item_id = _item(client, auth, alert_rules=rules).json()["id"]

    async def enqueue():
        item = await db.get_item(item_id)
        ev = AlertEvent(item_id=item_id, item_name="thing", alert_type="price_drop")
        await enqueue_alerts(item, [(ev, item.alert_rules[0])])
    client.portal.call(enqueue)
    # Rule "a" is deleted while its alert waits in the queue.
    client.put(f"/items/{item_id}/alerts", json=[rules[1]], headers=auth)
    _deliver(client)
    assert no_live_delivery == []
    (row,) = _queue(client, auth, item_id)
    assert row["status"] == "dead" and "removed" in row["last_error"]


def test_old_rule_without_destination_dies_with_reason(client, auth, no_live_delivery):
    item_id = _item(client, auth).json()["id"]

    async def setup():
        # Saved before destinations were required (bypasses the API's check).
        await db.update_item(item_id, alert_rules=[{"backend": "ntfy", "config": {}}])
        item = await db.get_item(item_id)
        ev = AlertEvent(item_id=item_id, item_name="thing", alert_type="price_drop")
        await enqueue_alerts(item, [(ev, item.alert_rules[0])])
    client.portal.call(setup)
    _deliver(client)
    (row,) = _queue(client, auth, item_id)
    assert row["status"] == "dead" and "Topic" in row["last_error"] and no_live_delivery == []


def test_rule_without_backend_key_is_saved_as_ntfy(client, auth):
    r = _item(client, auth, alert_rules=[{"config": {"topic": "x"}, "conditions": {"on": ["any"]}}])
    assert r.status_code == 201 and r.json()["alert_rules"][0]["backend"] == "ntfy"


def test_rule_lookup():
    from tracker.alerts.backends import BACKENDS
    assert worker_mod.missing_fields(BACKENDS["ntfy"], {}) == ["Topic"]
    rules = [{"id": "e", "backend": "smtp", "config": {"to": "a@x"}},
             {"id": "n", "backend": "ntfy", "config": {"topic": "t"}}]
    assert worker_mod.rule_config(rules, "ntfy", "n") == {"topic": "t"}
    assert worker_mod.rule_config(rules, "ntfy", "e") is None      # rule switched backend
    assert worker_mod.rule_config(rules, "ntfy", "gone") is None   # rule removed
    assert worker_mod.rule_config(rules, "ntfy", None) == {"topic": "t"}  # queued before ids


def test_saved_rules_get_stable_ids(client, auth):
    rules = [{"backend": "ntfy", "config": {"topic": "x"}}, {"backend": "ntfy", "config": {"topic": "y"}}]
    saved = _item(client, auth, alert_rules=rules).json()
    ids = [r["id"] for r in saved["alert_rules"]]
    assert len(set(ids)) == 2 and all(ids)
    again = client.patch(f"/items/{saved['id']}", json={"alert_rules": saved["alert_rules"]},
                         headers=auth).json()
    assert [r["id"] for r in again["alert_rules"]] == ids


def test_send_test_notification(client, auth, no_live_delivery):
    ok = client.post("/backends/ntfy/test", json={"config": {"topic": "deals"}}, headers=auth).json()
    bad = client.post("/backends/ntfy/test", json={"config": {"topic": "broken"}}, headers=auth).json()
    assert ok == {"ok": True, "error": None} and bad["ok"] is False and bad["error"]
    assert client.post("/backends/ntfy/test", json={"config": {}}, headers=auth).status_code == 400
    assert [(t, c["topic"]) for _, t, c in no_live_delivery] == [("test", "deals"), ("test", "broken")]


def test_email_test_reports_missing_smtp_server(client, auth, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    r = client.post("/backends/smtp/test", json={"config": {"to": "me@example.com"}}, headers=auth).json()
    assert r["ok"] is False and "SMTP_HOST" in r["error"]


def _price_item(client, auth, monkeypatch, page, **fields):
    import tracker.core as core
    from tracker.models import FetchResult

    class FakeFetcher:
        async def fetch(self, url, config=None):
            return FetchResult(url=url, status_code=200, html=page["html"])

    monkeypatch.setattr(core, "get_fetcher", lambda mode: FakeFetcher())
    rule = {"backend": "ntfy", "config": {"topic": "t"}, "conditions": {"on": ["back_in_stock"]}}
    item = _item(client, auth, alert_rules=[rule],
                 extractor_config={"type": "css_selector", "selector": ".p", **fields}).json()
    return lambda: client.post(f"/items/{item['id']}/check", headers=auth).json(), item["id"]


IN_STOCK = '<span class="p">10.00</span>'
SOLD_OUT = "<p>Sold out</p>"


def test_first_value_is_not_back_in_stock(client, auth, monkeypatch):
    from tracker.diff import compute_diff
    assert compute_diff(None, "10", checked_before=False).diff_type == "first_value"
    assert compute_diff(None, "10", checked_before=False).changed is False
    assert compute_diff(None, "10").diff_type == "back_in_stock"

    page = {"html": IN_STOCK}
    check, item_id = _price_item(client, auth, monkeypatch, page)
    first = check()
    assert first["diff_type"] == "first_value" and first["changed"] is False
    assert _queue(client, auth, item_id) == []

    page["html"] = SOLD_OUT
    check()
    page["html"] = IN_STOCK
    back = check()
    assert back["diff_type"] == "back_in_stock" and back["changed"] is True
    assert len(_queue(client, auth, item_id)) == 1


def test_item_added_while_sold_out_alerts_when_back(client, auth, monkeypatch):
    page = {"html": SOLD_OUT}
    check, item_id = _price_item(client, auth, monkeypatch, page)
    assert check()["diff_type"] == "no_data"
    page["html"] = IN_STOCK
    assert check()["diff_type"] == "back_in_stock"
    assert len(_queue(client, auth, item_id)) == 1


def test_trimmed_history_still_knows_item_was_checked(client, auth, monkeypatch):
    page = {"html": IN_STOCK}
    check, item_id = _price_item(client, auth, monkeypatch, page, max_snapshots=1)
    check()
    page["html"] = SOLD_OUT
    check()  # with max_snapshots=1 this trims the only snapshot that had a value
    page["html"] = IN_STOCK
    assert check()["diff_type"] == "back_in_stock"


def test_digest_without_destination_is_not_sent(client, monkeypatch, no_live_delivery):
    from tracker import digest
    from tracker.models import Item

    item = Item(id=1, name="x", url=URL, digest_config={"enabled": True, "frequency": "weekly",
                                                        "backend": "ntfy", "backend_config": {}})
    logged = []

    async def list_items(**kw):
        return [item]

    async def save_digest_log(ids, backend, status):
        logged.append(status)

    monkeypatch.setattr(db, "list_items", list_items)
    monkeypatch.setattr(db, "save_digest_log", save_digest_log)
    client.portal.call(digest.run_digest, "weekly")
    assert no_live_delivery == [] and logged == ["failed"]


def test_import_keeps_checked_before_and_gives_rules_ids(client, auth):
    export = {"version": 1, "items": [{
        "url": "https://shop.example/products/imported", "name": "imp",
        "alert_rules": [{"backend": "ntfy", "config": {"topic": "x"}}],
        "snapshots": [{"extracted_value": "10.00", "fetch_status": "ok", "fetched_at": "2026-01-01T00:00:00+00:00"},
                      {"extracted_value": None, "fetch_status": "ok", "fetched_at": "2026-02-01T00:00:00+00:00"}],
    }]}
    assert client.post("/import", json=export, headers=auth).status_code == 200
    item = next(i for i in client.get("/items", headers=auth).json() if i["name"] == "imp")
    assert item["last_value"] is None and item["first_ok_at"] == "2026-01-01T00:00:00+00:00"
    assert item["alert_rules"][0]["id"]


def test_migration_gives_saved_rules_ids(client, auth):
    item_id = _item(client, auth).json()["id"]

    async def run():
        await db.update_item(item_id, alert_rules=[{"backend": "ntfy", "config": {"topic": "x"}}])
        await db._migrate_alert_rule_id(await db.get_db())
        first = (await db.get_item(item_id)).alert_rules[0]["id"]
        await db._migrate_alert_rule_id(await db.get_db())   # running again changes nothing
        return first, (await db.get_item(item_id)).alert_rules[0]["id"]
    first, second = client.portal.call(run)
    assert first and first == second


@pytest.mark.parametrize("given,used", [(None, 10), (5, 5), (0.1, 1), (999, 30),
                                         ("nan", 10), ("inf", 10), ("abc", 10)])
def test_webhook_timeout_is_bounded(monkeypatch, given, used):
    import asyncio
    from tracker.alerts.backends import webhook

    seen = []

    class Client:
        def __init__(self, timeout):
            seen.append(timeout)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, **kw):
            class R:
                status_code = 200
            return R()

    monkeypatch.setattr(webhook.httpx, "AsyncClient", Client)
    ev = AlertEvent(item_id=1, item_name="x", alert_type="test")
    assert asyncio.run(webhook.WebhookBackend().send(ev, {"url": "http://h/", "timeout": given}))
    assert seen == [used]


def test_first_response_304_counts_as_checked(client, auth, monkeypatch):
    import tracker.core as core
    from tracker.models import FetchResult

    resp = {"status": 304, "html": ""}

    class FakeFetcher:
        async def fetch(self, url, config=None):
            return FetchResult(url=url, status_code=resp["status"], html=resp["html"])

    item = _item(client, auth, extractor_config={"type": "css_selector", "selector": ".p"}).json()
    monkeypatch.setattr(core, "get_fetcher", lambda mode: FakeFetcher())
    check = lambda: client.post(f"/items/{item['id']}/check", headers=auth).json()
    check()
    resp.update(status=200, html=IN_STOCK)
    assert check()["diff_type"] == "back_in_stock"
