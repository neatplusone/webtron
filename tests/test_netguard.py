"""Fetches of tracked pages must not reach loopback, LAN or other non-public addresses."""

import asyncio
import base64
import http.server
import os
import re
import socket
import socketserver
import struct
import threading
import types

import pytest

from tracker import netguard
from tracker.netguard import BlockedAddressError, is_public_ip, public_client, require_public_url


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
    "0.0.0.0", "224.0.0.1", "::1", "::", "fe80::1", "fc00::1",
    "::ffff:192.168.1.1",            # IPv4-mapped
    "64:ff9b::a9fe:a9fe",            # NAT64 of 169.254.169.254
    "64:ff9b:1::1",                  # local-use NAT64 prefix
    "2002:c0a8:0101::1",             # 6to4 of 192.168.1.1
    "2001:0:4136:e378:8000:63bf:3f57:fefe",  # Teredo of 192.168.1.1 (client bits inverted)
])
def test_non_public_ips(ip):
    assert not is_public_ip(ip)


@pytest.mark.parametrize("ip", ["93.184.216.34", "1.1.1.1", "2606:4700:4700::1111",
                                "64:ff9b::5db8:d822"])  # NAT64 of a public address
def test_public_ips(ip):
    assert is_public_ip(ip)


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost:8000/", "http://[::1]/",
                                 "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/",
                                 "http://2130706433/", "http://0x7f.1/", "http://127.1/",
                                 "http://localhost./", "file:///etc/passwd"])
def test_require_public_url_blocks(url):
    with pytest.raises((ValueError, OSError)):
        asyncio.run(require_public_url(url))


@pytest.mark.parametrize("proxy", ["https://p.example:443", "socks4://p.example:1080", "p.example:8080",
                                   "http://", "http://p.example:abc", "http://p.example:99999",
                                   "http://p.example:0", "socks5://" + "%C3%BC" * 200 + ":x@p.example:1"])
def test_upstream_proxy_scheme_validated(proxy):
    with pytest.raises(ValueError):
        netguard.validate_upstream_proxy(proxy)


@pytest.mark.parametrize("proxy", ["http://p.example", "http://u:p@p.example:3128", "socks5h://p.example",
                                   "SOCKS5://p.example:1080"])
def test_upstream_proxy_accepted(proxy):
    netguard.validate_upstream_proxy(proxy)


# ── Live checks ──────────────────────────────────────────────────────────────
# 127.0.0.2 ("attacker.test") stands in for a public, attacker-controlled site;
# 127.0.0.1 ("internal.test") is the internal service it tries to reach.

class _Secret(http.server.BaseHTTPRequestHandler):
    hits = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).hits += 1
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(b"TOPSECRET")


def _serve(host, handler, server_cls=http.server.ThreadingHTTPServer):
    srv = server_cls((host, 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def servers():
    secret = _serve("127.0.0.1", _Secret)
    sport = secret.server_address[1]
    secret_urls = [f"http://127.0.0.1:{sport}/s", f"http://internal.test:{sport}/s"]

    class Attacker(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keep-alive unless told to close
        seen_connection = []
        seen_paths = []

        def log_message(self, *a):
            pass

        def do_GET(self):
            type(self).seen_connection.append(self.headers.get("Connection"))
            type(self).seen_paths.append(self.path)
            if self.path.startswith("/redir"):
                target = secret_urls[1] if "name" in self.path else secret_urls[0]
                self.send_response(302)
                self.send_header("Location", target)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            fetches = "".join(f'go(fetch("{u}").then(r => r.text()).then(t => out.textContent += t));'
                              for u in secret_urls)
            body = f"""<html><body><div id=out></div><img src="{secret_urls[0]}">
<script>
let pending = 0;
const finish = () => {{ if (--pending === 0) document.body.insertAdjacentHTML('beforeend', '<p id=done>done</p>'); }};
const go = p => {{ pending++; p.catch(() => {{}}).finally(finish); }};
{fetches}
go(new Promise(res => {{
  const ws = new WebSocket("ws://127.0.0.1:{sport}/ws");
  ws.onopen = () => {{ out.textContent += 'WSOPEN'; res(); }};
  ws.onerror = ws.onclose = () => res();
}}));
</script></body></html>""".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    attacker = _serve("127.0.0.2", Attacker)
    yield types.SimpleNamespace(
        attacker=f"http://attacker.test:{attacker.server_address[1]}",
        attacker_port=attacker.server_address[1], secret_port=sport, Attacker=Attacker)
    secret.shutdown()
    attacker.shutdown()


@pytest.fixture
def fake_net(monkeypatch):
    """Fake DNS for *.test names and treat 127.0.0.2 as a public address."""
    real_public, real_resolve = netguard.is_public_ip, netguard._getaddrinfo
    names = {"attacker.test": "127.0.0.2", "internal.test": "127.0.0.1"}

    async def fake_getaddrinfo(host, port):
        if host in names:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (names[host], port))]
        return await real_resolve(host, port)

    monkeypatch.setattr(netguard, "is_public_ip", lambda ip: ip == "127.0.0.2" or real_public(ip))
    monkeypatch.setattr(netguard, "_getaddrinfo", fake_getaddrinfo)
    _Secret.hits = 0
    return names


def _get(url, **client_kwargs):
    async def run():
        async with public_client(timeout=5, **client_kwargs) as c:
            return await c.get(url)
    return asyncio.run(run())


def test_http_client_allows_public(servers, fake_net):
    assert _get(servers.attacker + "/page").status_code == 200


@pytest.mark.parametrize("path", ["/redir", "/redir-name"])
def test_http_client_blocks_redirect_to_internal(servers, fake_net, path):
    with pytest.raises(BlockedAddressError):
        _get(servers.attacker + path, follow_redirects=True)
    assert _Secret.hits == 0


def test_http_client_blocks_dns_rebinding(servers, fake_net, monkeypatch):
    """The pre-request check sees a public answer, the connect-time check a private one."""
    answers = iter(["127.0.0.2", "127.0.0.1", "127.0.0.1"])

    async def rebinding(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), port))]

    monkeypatch.setattr(netguard, "_getaddrinfo", rebinding)
    with pytest.raises(BlockedAddressError):
        _get(f"http://rebind.test:{servers.secret_port}/s")
    assert _Secret.hits == 0


def test_http_client_tries_next_address(servers, fake_net, monkeypatch):
    """An unreachable first address (e.g. IPv6 without a route) must not fail the fetch."""
    async def two_answers(host, port):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.2", port))]

    monkeypatch.setattr(netguard, "_getaddrinfo", two_answers)
    monkeypatch.setattr(netguard, "is_public_ip", lambda ip: True)
    assert _get(f"http://multi.test:{servers.attacker_port}/page").status_code == 200


def test_proxy_endpoint_blocks_internal(client, auth):
    r = client.get("/proxy", params={"url": "http://127.0.0.1:9/"}, headers=auth)
    assert r.status_code == 400


# ── Guard proxy (used by browsers and item proxies) ──────────────────────────

async def _proxy_roundtrip(request: bytes, upstream=None, read_all=False):
    proxy = await netguard.guard_proxy_url(upstream)
    reader, writer = await asyncio.open_connection("127.0.0.1", int(proxy.rsplit(":", 1)[1]))
    writer.write(request)
    await writer.drain()
    data = await asyncio.wait_for(reader.read() if read_all else reader.readline(), 5)
    writer.close()
    return data


@pytest.mark.parametrize("target,expected", [("attacker.test", b"200"), ("127.0.0.2", b"200"),
                                             ("internal.test", b"403"), ("127.0.0.1", b"403"),
                                             ("192.168.1.1", b"403"), ("[::1]", b"403")])
def test_guard_proxy_connect(servers, fake_net, target, expected):
    port = servers.attacker_port
    line = asyncio.run(_proxy_roundtrip(f"CONNECT {target}:{port} HTTP/1.1\r\nHost: x\r\n\r\n".encode()))
    assert expected in line


def test_guard_proxy_plain_http_closes_after_one_response(servers, fake_net):
    servers.Attacker.seen_connection.clear()
    req = (f"GET {servers.attacker}/page HTTP/1.1\r\nHost: attacker.test\r\n"
           f"Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\n\r\n"
           # A reused connection asking for an internal host must not get there.
           f"GET http://internal.test:{servers.secret_port}/s HTTP/1.1\r\nHost: internal.test\r\n\r\n")
    data = asyncio.run(_proxy_roundtrip(req.encode(), read_all=True))
    assert b"<div id=out>" in data
    assert servers.Attacker.seen_connection[0] == "close"
    assert b"TOPSECRET" not in data and _Secret.hits == 0


def test_guard_proxy_plain_http_blocks_internal(servers, fake_net):
    req = f"GET http://internal.test:{servers.secret_port}/s HTTP/1.1\r\nHost: x\r\n\r\n".encode()
    assert asyncio.run(_proxy_roundtrip(req)).startswith(b"HTTP/1.1 403")
    assert _Secret.hits == 0


# ── Item proxies are chained behind the guard and asked for checked IPs only ─

def _relay(a, b):
    def copy(src, dst):
        try:
            while data := src.recv(65536):
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
    t = threading.Thread(target=copy, args=(b, a), daemon=True)
    t.start()
    copy(a, b)
    t.join(5)


class _UpstreamHTTP(socketserver.StreamRequestHandler):
    targets = []
    auth = []

    def handle(self):
        line = self.rfile.readline().decode()
        while (h := self.rfile.readline()) not in (b"\r\n", b""):
            if h.lower().startswith(b"proxy-authorization:"):
                type(self).auth.append(h.split(b":", 1)[1].strip().decode())
        method, target, _ = line.split(" ", 2)
        type(self).targets.append(target)
        if method != "CONNECT":
            self.wfile.write(b"HTTP/1.1 405 No\r\n\r\n")
            return
        host, port = target.rsplit(":", 1)
        out = socket.create_connection((host.strip("[]"), int(port)), timeout=5)
        self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
        self.wfile.flush()
        _relay(self.connection, out)


class _UpstreamSocks5(socketserver.StreamRequestHandler):
    targets = []

    def handle(self):
        r = self.rfile
        _, n = r.read(2)
        methods = r.read(n)
        if 2 in methods:  # username/password
            self.wfile.write(b"\x05\x02")
            r.read(1)
            user = r.read(r.read(1)[0])
            pw = r.read(r.read(1)[0])
            ok = (user, pw) == ("ü".encode(), b"p w")
            self.wfile.write(b"\x01" + (b"\x00" if ok else b"\x01"))
            if not ok:
                return
        else:
            self.wfile.write(b"\x05\x00")
        _, cmd, _, atyp = r.read(4)
        if atyp != 1:  # the guard must only ever send IPv4/IPv6 literals, never names
            type(self).targets.append(f"atyp={atyp}")
            self.wfile.write(b"\x05\x08\x00\x01" + bytes(6))
            return
        ip = socket.inet_ntoa(r.read(4))
        port = struct.unpack("!H", r.read(2))[0]
        type(self).targets.append(f"{ip}:{port}")
        out = socket.create_connection((ip, port), timeout=5)
        self.wfile.write(b"\x05\x00\x00\x01" + bytes(6))
        self.wfile.flush()
        _relay(self.connection, out)


@pytest.fixture(scope="module", params=["http", "http-auth", "socks5", "socks5-auth"])
def item_proxy(request):
    handler = _UpstreamHTTP if request.param.startswith("http") else _UpstreamSocks5
    srv = _serve("127.0.0.1", handler, socketserver.ThreadingTCPServer)
    port = srv.server_address[1]
    creds = "%C3%BC:p%20w@"  # non-ASCII user "ü", password "p w"
    url = {"http": f"http://127.0.0.1:{port}", "http-auth": f"http://{creds}127.0.0.1:{port}",
           "socks5": f"socks5://127.0.0.1:{port}",
           "socks5-auth": f"socks5://{creds}127.0.0.1:{port}"}[request.param]
    yield types.SimpleNamespace(url=url, targets=handler.targets, kind=request.param)
    srv.shutdown()


def test_item_proxy_gets_checked_ip_not_hostname(servers, fake_net, item_proxy):
    item_proxy.targets.clear()

    async def run():
        guard = await netguard.guard_proxy_url(item_proxy.url)
        async with public_client(guard_proxy=guard, timeout=5) as c:
            return await c.get(servers.attacker + "/page")
    _UpstreamHTTP.auth.clear()
    assert asyncio.run(run()).status_code == 200
    assert item_proxy.targets == [f"127.0.0.2:{servers.attacker_port}"]
    if item_proxy.kind == "http-auth":
        assert _UpstreamHTTP.auth == ["Basic " + base64.b64encode("ü:p w".encode()).decode()]


def test_item_proxy_keeps_path_params(servers, fake_net, item_proxy):
    servers.Attacker.seen_paths.clear()

    async def run():
        guard = await netguard.guard_proxy_url(item_proxy.url)
        async with public_client(guard_proxy=guard, timeout=5) as c:
            return await c.get(servers.attacker + "/page;variant=1?q=2")
    assert asyncio.run(run()).status_code == 200
    assert servers.Attacker.seen_paths == ["/page;variant=1?q=2"]


class _StallingSocks5(socketserver.StreamRequestHandler):
    def handle(self):
        self.rfile.read(3)
        self.wfile.write(b"\x05\x00")
        self.rfile.read(10)
        self.wfile.write(b"\x05\x00\x00\x01")  # reply header, then never the address
        self.wfile.flush()
        self.rfile.read(1)  # hold the connection until the client gives up


def test_stalled_item_proxy_releases_slot(servers, fake_net, monkeypatch):
    monkeypatch.setattr(netguard, "_MAX_CONNECTIONS", 1)
    monkeypatch.setattr(netguard, "CONNECT_TIMEOUT", 0.3)
    srv = _serve("127.0.0.1", _StallingSocks5, socketserver.ThreadingTCPServer)
    upstream = f"socks5://127.0.0.1:{srv.server_address[1]}"
    req = f"CONNECT attacker.test:{servers.attacker_port} HTTP/1.1\r\nHost: x\r\n\r\n".encode()

    async def run():
        # The second request would get 503 if the first one still held the only slot.
        return [await _proxy_roundtrip(req, upstream=upstream) for _ in range(2)]
    try:
        assert all(b"403" in line for line in asyncio.run(run()))
    finally:
        srv.shutdown()


def test_shutdown_closes_open_tunnels(servers, fake_net):
    async def run():
        proxy = await netguard.guard_proxy_url()
        reader, writer = await asyncio.open_connection("127.0.0.1", int(proxy.rsplit(":", 1)[1]))
        writer.write(f"CONNECT attacker.test:{servers.attacker_port} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        await writer.drain()
        assert b"200" in await asyncio.wait_for(reader.readline(), 5)
        await reader.readline()
        await asyncio.wait_for(netguard.close_guard_proxies(), 5)
        rest = await asyncio.wait_for(reader.read(), 5)  # EOF instead of hanging
        writer.close()
        return rest
    assert asyncio.run(run()) == b""


def test_item_proxy_cannot_reach_internal(servers, fake_net, item_proxy):
    item_proxy.targets.clear()
    req = f"CONNECT internal.test:{servers.secret_port} HTTP/1.1\r\nHost: x\r\n\r\n".encode()
    assert b"403" in asyncio.run(_proxy_roundtrip(req, upstream=item_proxy.url))
    assert item_proxy.targets == [] and _Secret.hits == 0


# ── Headless browser ─────────────────────────────────────────────────────────

def _playwright_available():
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return bool(os.environ.get("PLAYWRIGHT_BROWSERS_PATH")) or os.path.isdir(
        os.path.expanduser("~/.cache/ms-playwright"))


def _browser_fetch(url, config=None):
    from tracker.fetchers.playwright import PlaywrightFetcher

    async def run():
        f = PlaywrightFetcher()
        try:
            return await f.fetch(url, config or {})
        finally:
            await f.close()
    return asyncio.run(run())


needs_browser = pytest.mark.skipif(not _playwright_available(), reason="Playwright Chromium not installed")


@pytest.fixture
def guard_log(monkeypatch):
    """Record every destination the guard proxy is asked to connect to."""
    seen = []
    real = netguard._connect_checked

    async def spy(host, port, up):
        seen.append((host, port))
        return await real(host, port, up)
    monkeypatch.setattr(netguard, "_connect_checked", spy)
    return seen


@needs_browser
def test_playwright_page_cannot_reach_internal(servers, fake_net, guard_log):
    r = _browser_fetch(servers.attacker + "/page", {"wait_selector": "#done"})
    # The loopback probes went through the guard (not Chromium's default loopback bypass)
    # and were refused there.
    assert ("127.0.0.1", servers.secret_port) in guard_log
    assert ("internal.test", servers.secret_port) in guard_log
    assert r.error is None, r.error  # the public page loads and its probes all settled
    out = re.search(r'<div id="out">(.*?)</div>', r.html).group(1)
    assert out == ""  # no fetch body, no websocket open
    assert _Secret.hits == 0


@needs_browser
@pytest.mark.parametrize("path", ["/redir", "/redir-name"])
def test_playwright_blocks_redirect_to_internal(servers, fake_net, path):
    r = _browser_fetch(servers.attacker + path)
    assert "TOPSECRET" not in (r.html or "")
    assert _Secret.hits == 0


@needs_browser
@pytest.mark.parametrize("host", ["127.0.0.1", "internal.test", "localhost"])
def test_playwright_refuses_internal_url(servers, fake_net, host):
    r = _browser_fetch(f"http://{host}:{servers.secret_port}/s")
    assert r.error and _Secret.hits == 0


@needs_browser
def test_playwright_through_item_proxy(servers, fake_net):
    srv = _serve("127.0.0.1", _UpstreamHTTP, socketserver.ThreadingTCPServer)
    _UpstreamHTTP.targets.clear()
    try:
        r = _browser_fetch(servers.attacker + "/page",
                           {"wait_selector": "#done", "proxy": f"http://127.0.0.1:{srv.server_address[1]}"})
    finally:
        srv.shutdown()
    assert r.error is None, r.error
    assert re.search(r'<div id="out">(.*?)</div>', r.html).group(1) == "" and _Secret.hits == 0
    assert _UpstreamHTTP.targets and all(t.startswith("127.0.0.2:") for t in _UpstreamHTTP.targets)
