"""Shared test setup: dummy credentials and a throwaway DB, set before api.py is imported."""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)  # api.py resolves frontend/ relative to the working directory

_tmp = tempfile.mkdtemp(prefix="webtron-tests-")
os.environ.update(
    WEBTRON_PASSWORD="test-password",
    WEBTRON_API_KEY="test-api-key",
    WEBTRON_CORS_ORIGINS="http://allowed.example",
    DATABASE_PATH=os.path.join(_tmp, "tracker.db"),
    # Nothing a test queues may reach the public ntfy.sh; this port refuses connections.
    NTFY_SERVER="http://127.0.0.1:9",
)

import pytest  # noqa: E402

from tracker.models import FetchResult  # noqa: E402


def page(html: str) -> FetchResult:
    return FetchResult(url="http://example.test/", status_code=200, html=html, fetched_at="")


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    import api

    with TestClient(api.app) as c:
        yield c


@pytest.fixture(scope="session")
def auth(client):
    token = client.post("/auth/login", json={"password": "test-password"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}
