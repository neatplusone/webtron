"""API auth, input validation and CORS."""

import pytest


@pytest.mark.parametrize("path", ["/items", "/data/screenshots/1_fail.png", "/data/tracker.db",
                                  "/frontend/../api.py", "/%2e%2e/api.py"])
def test_unauthenticated_requests_rejected(client, path):
    assert client.get(path).status_code in (401, 404)
    assert client.get(path).status_code != 200


def test_frontend_assets_public(client):
    assert client.get("/").status_code == 200
    assert client.get("/lib.js").status_code == 200


def test_api_key(client):
    assert client.get("/items", headers={"x-api-key": "test-api-key"}).status_code == 200
    assert client.get("/items", headers={"x-api-key": "wrong"}).status_code == 401


def test_login(client):
    assert client.post("/auth/login", json={"password": "nope"}).status_code == 401
    assert client.post("/auth/login", json={"password": 123}).status_code == 400
    assert client.post("/auth/login", json=["x"]).status_code in (400, 401)


@pytest.fixture
def item_id(client, auth):
    r = client.post("/items", json={"url": "https://example.invalid/p", "name": "t"}, headers=auth)
    assert r.status_code == 201
    return r.json()["id"]


@pytest.mark.parametrize("url", ["file:///etc/passwd", "data:text/html,x", "javascript:alert(1)", "http://"])
def test_create_rejects_non_web_urls(client, auth, url):
    assert client.post("/items", json={"url": url}, headers=auth).status_code == 400


@pytest.mark.parametrize("body", [
    {"last_value": "1"},                       # server-managed column
    {'name" = 1, "url': "x"},                  # SQL injection via column name
    {"url": "file:///etc/passwd"},
    {"group_id": '1" onmouseover="x'},
    {"group_id": True},
])
def test_patch_rejects_bad_fields(client, auth, item_id, body):
    assert client.patch(f"/items/{item_id}", json=body, headers=auth).status_code == 400


def test_patch_allowed_fields(client, auth, item_id):
    r = client.patch(f"/items/{item_id}", json={"name": "renamed", "active": False, "group_id": None},
                     headers=auth)
    assert r.status_code == 200
    assert r.json()["name"] == "renamed"


def test_create_rejects_bad_group_id(client, auth):
    r = client.post("/items", json={"url": "https://example.invalid/", "group_id": "x"}, headers=auth)
    assert r.status_code == 400


def test_proxy_rejects_non_web_url(client, auth):
    assert client.get("/proxy", params={"url": "file:///etc/passwd"}, headers=auth).status_code == 400


def test_import_urls_skips_non_web(client, auth):
    r = client.post("/import/urls", json={"urls": "file:///etc/passwd\nhttps://example.invalid/q"},
                    headers=auth)
    body = r.json()
    assert (body["created"], body["skipped"]) == (1, 1)
    assert (body["skipped_invalid"], body["skipped_duplicate"]) == (1, 0)
    assert len(body["created_ids"]) == 1


def test_cors_allowlist(client, auth):
    pre = client.options("/items", headers={"Origin": "http://allowed.example",
                                            "Access-Control-Request-Method": "GET",
                                            "Access-Control-Request-Headers": "authorization"})
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == "http://allowed.example"
    other = client.get("/items", headers={**auth, "Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    assert client.get("/items", headers={"Origin": "http://allowed.example"}).status_code == 401


@pytest.mark.parametrize("path,body", [
    ("/import/urls", {"urls": ["https://example.invalid/a"]}),
])
def test_import_urls_accepts_list(client, auth, path, body):
    assert client.post(path, json=body, headers=auth).status_code == 200


@pytest.mark.parametrize("path,body", [
    ("/import/urls", {"urls": 5}),
    ("/import/urls", ["x"]),
    ("/import", ["x"]),
    ("/import", {"version": 1, "items": "nope"}),
    ("/items", "string"),
    ("/groups", {"name": 5}),
    ("/import", {"version": 1, "items": [{"url": "https://example.invalid/g", "group_name": ["x"]}]}),
    ("/import", {"version": 1, "items": [{"url": "https://example.invalid/s", "snapshots": None}]}),
    ("/import", {"version": 1, "items": [{"url": "https://example.invalid/s", "snapshots": [7]}]}),
    ("/import", {"version": 1, "items": [{"url": "https://example.invalid/s",
                                          "snapshots": [{"extracted_value": []}]}]}),
    ("/import", {"version": 1, "items": [{"url": "https://example.invalid/s", "name": ["x"]}]}),
    ("/items", {"url": "https://example.invalid/", "extractor_config": {"proxy": "ftp://x:1"}}),
    ("/items", {"url": "https://example.invalid/", "extractor_config": []}),
])
def test_malformed_bodies_get_400(client, auth, path, body):
    assert client.post(path, json=body, headers=auth).status_code == 400


def test_invalid_json_gets_400(client, auth):
    r = client.post("/items", content=b"{not json", headers={**auth, "Content-Type": "application/json"})
    assert r.status_code == 400


def test_import_tolerates_bad_entries(client, auth):
    body = {"version": 1, "groups": [5, {"name": None}], "items": [7, {"url": None}]}
    r = client.post("/import", json=body, headers=auth)
    assert r.status_code == 200
    assert r.json()["items_created"] == 0


def test_bad_import_writes_nothing(client, auth):
    before = len(client.get("/items", headers=auth).json())
    body = {"version": 1, "items": [{"url": "https://example.invalid/ok-first"},
                                    {"url": "https://example.invalid/bad",
                                     "snapshots": [{"extracted_value": {"x": 1}}]}]}
    assert client.post("/import", json=body, headers=auth).status_code == 400
    assert len(client.get("/items", headers=auth).json()) == before


def test_item_proxy_accepted(client, auth):
    r = client.post("/items", json={"url": "https://example.invalid/px",
                                    "extractor_config": {"proxy": "socks5://127.0.0.1:9050"}}, headers=auth)
    assert r.status_code == 201


def _start_app(env_overrides):
    """Start the app's lifespan in a fresh interpreter (auth settings are read at import)."""
    import os
    import subprocess
    import sys
    import tempfile
    env = {k: v for k, v in os.environ.items() if not k.startswith("WEBTRON_")}
    env.update(DATABASE_PATH=os.path.join(tempfile.mkdtemp(), "t.db"), **env_overrides)
    code = "from fastapi.testclient import TestClient\nimport api\nwith TestClient(api.app): print('started')"
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)


def test_refuses_to_start_without_password():
    # Empty values so load_dotenv() can't fill them from a developer's .env.
    r = _start_app({"WEBTRON_PASSWORD": "", "WEBTRON_AUTH_DISABLED": ""})
    assert r.returncode != 0 and "WEBTRON_PASSWORD is empty" in r.stderr


def test_explicit_no_auth_opt_out_starts():
    r = _start_app({"WEBTRON_PASSWORD": "", "WEBTRON_AUTH_DISABLED": "1"})
    assert r.returncode == 0 and "started" in r.stdout
