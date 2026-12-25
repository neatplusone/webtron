import asyncio
import http.server
import threading

import pytest

from tracker import netguard
from tracker.fetchers import http as http_fetcher
from tracker.fetchers.base import require_web_url
from tracker.fetchers.playwright import PlaywrightFetcher


@pytest.mark.parametrize("url", ["file:///etc/passwd", "data:text/html,x", "javascript:alert(1)",
                                 "http://", "", "ftp://example.com/"])
def test_require_web_url_rejects(url):
    with pytest.raises(ValueError):
        require_web_url(url)


@pytest.mark.parametrize("url", ["https://example.com/x", "HTTP://example.com"])
def test_require_web_url_accepts(url):
    require_web_url(url)


def test_browser_fetcher_refuses_file_url_before_launch():
    r = asyncio.run(PlaywrightFetcher().fetch("file:///etc/passwd", {}))
    assert r.error and not r.html


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/big":
            self.send_response(200)
            self.end_headers()
            try:
                for _ in range(4):
                    self.wfile.write(b"x" * 1024)
            except OSError:
                pass
        else:
            body = "héllo".encode("latin-1")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=iso-8859-1")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _fetch(url):
    async def run():
        f = http_fetcher.HttpFetcher()
        try:
            return await f.fetch(url, {})
        finally:
            await f.close()
    return asyncio.run(run())


@pytest.fixture(autouse=True)
def _allow_loopback(monkeypatch):
    monkeypatch.setattr(netguard, "ALLOW_PRIVATE", True)


def test_http_body_cap(server, monkeypatch):
    monkeypatch.setattr(http_fetcher, "MAX_BODY_BYTES", 2048)
    r = _fetch(server + "/big")
    assert r.error and "exceeds" in r.error


def test_http_decodes_declared_charset(server):
    r = _fetch(server + "/small")
    assert r.status_code == 200 and r.html == "héllo"
