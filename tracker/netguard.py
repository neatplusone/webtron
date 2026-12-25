"""Keep tracked-page fetches on the public internet.

Item URLs (and /proxy, PDF downloads, redirects, browser subresources) must not reach
loopback, private LAN, link-local/cloud-metadata or other non-global addresses.

Every connection is checked when it is opened, against the address actually dialled:
- direct httpx clients use a network backend that resolves, checks, then connects to
  the checked IP (covers redirects and DNS rebinding);
- browsers, and httpx clients with an item proxy, go through a local guard proxy that
  does the same and, for item proxies, asks the upstream proxy to connect to the
  checked IP so the upstream never resolves names itself.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import socket
import struct
from urllib.parse import unquote, urlparse, urlsplit

import httpcore
import httpx

from tracker.fetchers.base import require_web_url

# Tests flip this to reach their own loopback servers.
ALLOW_PRIVATE = False

CONNECT_TIMEOUT = 15
DNS_TIMEOUT = 10

# NAT64 prefixes (RFC 6052, RFC 8215): the embedded IPv4 address is the real destination.
_NAT64_WKP = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


class BlockedAddressError(ValueError):
    pass


def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address):
        if addr in _NAT64_LOCAL:
            return False
        if addr in _NAT64_WKP:
            addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
        elif addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        elif addr.sixtofour:
            addr = addr.sixtofour
        elif addr.teredo:
            addr = addr.teredo[1]
    return addr.is_global and not addr.is_multicast


def _check_addresses(host: str, infos) -> list[str]:
    ips = list(dict.fromkeys(info[4][0] for info in infos))
    if not ips:
        raise BlockedAddressError(f"{host} did not resolve")
    if not ALLOW_PRIVATE:
        bad = [ip for ip in ips if not is_public_ip(ip)]
        if bad:
            raise BlockedAddressError(f"{host} resolves to a non-public address ({bad[0]})")
    return ips


async def _getaddrinfo(host: str, port: int):
    # Separate so tests can simulate DNS answers (e.g. rebinding).
    return await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)


async def resolve_public(host: str, port: int) -> list[str]:
    """Resolve host and return its addresses, refusing if any is non-public."""
    host = host.strip("[]")
    infos = await asyncio.wait_for(_getaddrinfo(host, port), DNS_TIMEOUT)
    return _check_addresses(host, infos)


def resolve_public_sync(host: str, port: int) -> list[str]:
    host = host.strip("[]")
    return _check_addresses(host, socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))


def _host_port(url: str) -> tuple[str, int]:
    p = urlparse(url)
    return p.hostname or "", p.port or (443 if p.scheme.lower() == "https" else 80)


async def require_public_url(url: str) -> None:
    """Raise ValueError unless url is http(s) and its host resolves only to public IPs."""
    require_web_url(url)
    await resolve_public(*_host_port(url))


def require_public_url_sync(url: str) -> None:
    require_web_url(url)
    resolve_public_sync(*_host_port(url))


async def _first_connect(ips: list[str], connect):
    """Try each checked address in turn (e.g. IPv6 first, then IPv4) until one connects."""
    last_error: Exception | None = None
    for ip in ips:
        try:
            return await connect(ip)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError, httpcore.ConnectError, httpcore.ConnectTimeout) as e:
            last_error = e
    raise last_error or OSError("no address to connect to")


class _PublicOnlyBackend(httpcore.AsyncNetworkBackend):
    """Resolves and checks at connect time, then connects to a checked IP.

    TLS still verifies against the original hostname (httpcore passes it separately).
    """

    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ips = await resolve_public(host, port)
        return await _first_connect(ips, lambda ip: self._inner.connect_tcp(
            ip, port, timeout=timeout, local_address=local_address, socket_options=socket_options))

    async def connect_unix_socket(self, *args, **kwargs):
        raise BlockedAddressError("Unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


async def _check_request(request: httpx.Request) -> None:
    # Early, readable error for every request and redirect hop; the connect-time
    # checks in the backend / guard proxy are what actually enforce the rule.
    if request.url.scheme not in ("http", "https"):
        raise BlockedAddressError("Only http(s) URLs are allowed")
    await resolve_public(request.url.host, request.url.port or
                         (443 if request.url.scheme == "https" else 80))


def public_client(*, guard_proxy: str | None = None, **kwargs) -> httpx.AsyncClient:
    """An httpx.AsyncClient that refuses to connect to non-public addresses.

    For an item proxy, pass guard_proxy=await guard_proxy_url(item_proxy).
    """
    hooks = kwargs.pop("event_hooks", {})
    hooks = {**hooks, "request": [_check_request, *hooks.get("request", [])]}
    if guard_proxy:
        return httpx.AsyncClient(proxy=guard_proxy, event_hooks=hooks, **kwargs)
    limits = kwargs.pop("limits", httpx.Limits())
    transport = httpx.AsyncHTTPTransport(limits=limits)
    # httpx doesn't expose the network backend; test_netguard's rebinding test fails if
    # this stops taking effect.
    transport._pool._network_backend = _PublicOnlyBackend()
    return httpx.AsyncClient(transport=transport, event_hooks=hooks, **kwargs)


# ── Guard proxy ──────────────────────────────────────────────────────────────
# Chromium skips proxies for loopback unless the bypass list contains "<-loopback>".

BROWSER_PROXY_BYPASS = "<-loopback>"
_MAX_HEAD = 64 * 1024
_MAX_CONNECTIONS = 128
_IDLE_TIMEOUT = 120
_HOP_HEADERS = {"proxy-connection", "connection", "keep-alive", "proxy-authorization"}


def _proxy_credentials(up) -> tuple[bytes, bytes]:
    return unquote(up.username or "").encode(), unquote(up.password or "").encode()


def _proxy_port(up) -> int:
    port = up.port  # raises ValueError for non-numeric or out-of-range ports
    if port is None:
        return 1080 if up.scheme.startswith("socks") else 80
    if port == 0:
        raise ValueError("Proxy port must be 1-65535")
    return port


def validate_upstream_proxy(proxy: str) -> None:
    """Item proxies must be http:// or socks5(h):// (they are chained, see module doc)."""
    p = urlsplit(proxy)
    scheme = p.scheme.lower()
    if scheme not in ("http", "socks5", "socks5h") or not p.hostname:
        raise ValueError("Proxy must be http://host:port or socks5://host:port")
    try:
        _proxy_port(p._replace(scheme=scheme))
    except ValueError:
        raise ValueError("Proxy port must be a number from 1 to 65535")
    user, pw = _proxy_credentials(p)
    if scheme.startswith("socks") and (len(user) > 255 or len(pw) > 255):
        raise ValueError("SOCKS5 username and password must be at most 255 bytes")


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await asyncio.wait_for(reader.read(65536), _IDLE_TIMEOUT):
            writer.write(data)
            await asyncio.wait_for(writer.drain(), _IDLE_TIMEOUT)
    except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
        pass
    finally:
        writer.close()


def _split_host_port(target: str, default_port: int) -> tuple[str, int]:
    if target.startswith("["):
        host, _, rest = target[1:].partition("]")
        return host, int(rest[1:]) if rest.startswith(":") else default_port
    host, sep, port = target.rpartition(":")
    return (host, int(port)) if sep else (target, default_port)


def _ip_host(ip: str) -> str:
    return f"[{ip}]" if ":" in ip else ip


async def _open_upstream(up):
    # The item's own proxy may be on the LAN or loopback (e.g. a local SOCKS client):
    # that address is the operator's choice, not the tracked page's.
    return await asyncio.open_connection(up.hostname, _proxy_port(up))


async def _handshake(up, negotiate):
    """Connect to the item proxy and run negotiate(r, w) under one deadline.

    The connection is closed on any failure (including timeout and cancellation).
    """
    async def run():
        r, w = await _open_upstream(up)
        try:
            await negotiate(r, w)
        except BaseException:
            w.close()
            raise
        return r, w
    return await asyncio.wait_for(run(), CONNECT_TIMEOUT)


async def _tunnel_via_http_proxy(up, ip: str, port: int):
    async def negotiate(r, w):
        auth = ""
        user, pw = _proxy_credentials(up)
        if user:
            auth = f"Proxy-Authorization: Basic {base64.b64encode(user + b':' + pw).decode()}\r\n"
        target = f"{_ip_host(ip)}:{port}"
        w.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n{auth}\r\n".encode())
        await w.drain()
        status = (await r.readuntil(b"\r\n\r\n")).split(b"\r\n", 1)[0].split(b" ")
        if len(status) < 2 or status[1] != b"200":
            raise OSError(f"upstream proxy refused CONNECT ({b' '.join(status[1:]).decode('latin-1')})")
    return await _handshake(up, negotiate)


async def _tunnel_via_socks5(up, ip: str, port: int):
    async def negotiate(r, w):
        user, pw = _proxy_credentials(up)
        w.write(b"\x05\x01" + (b"\x02" if user else b"\x00"))
        await w.drain()
        ver, method = await r.readexactly(2)
        if ver != 5 or method != (2 if user else 0):
            raise OSError("SOCKS5 proxy offered no usable auth method")
        if user:
            w.write(b"\x01" + bytes([len(user)]) + user + bytes([len(pw)]) + pw)
            await w.drain()
            if (await r.readexactly(2))[1] != 0:
                raise OSError("SOCKS5 authentication failed")
        addr = ipaddress.ip_address(ip)
        w.write(b"\x05\x01\x00" + (b"\x01" if addr.version == 4 else b"\x04")
                + addr.packed + struct.pack("!H", port))
        await w.drain()
        ver, rep, rsv, atyp = await r.readexactly(4)
        if ver != 5 or rsv != 0:
            raise OSError("malformed SOCKS5 reply")
        if rep != 0:
            raise OSError(f"SOCKS5 connect failed (code {rep})")
        if atyp == 1:
            await r.readexactly(4 + 2)
        elif atyp == 4:
            await r.readexactly(16 + 2)
        elif atyp == 3:
            await r.readexactly((await r.readexactly(1))[0] + 2)
        else:
            raise OSError("malformed SOCKS5 reply")
    return await _handshake(up, negotiate)


async def _connect_checked(host: str, port: int, up):
    """Open a byte stream to host:port, dialling only addresses that passed the check."""
    ips = await resolve_public(host, port)
    if up is None:
        dial = lambda ip: asyncio.wait_for(asyncio.open_connection(ip, port), CONNECT_TIMEOUT)
    elif up.scheme == "http":
        dial = lambda ip: _tunnel_via_http_proxy(up, ip, port)
    else:
        dial = lambda ip: _tunnel_via_socks5(up, ip, port)
    return await _first_connect(ips, dial)


def _make_handler(up, active: set):
    slots = asyncio.Semaphore(_MAX_CONNECTIONS)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if slots.locked():
            writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
            writer.close()
            return
        task = asyncio.current_task()
        active.add(task)
        try:
            async with slots:
                await _handle_proxy_client(reader, writer, up)
        finally:
            active.discard(task)
    return handle


async def _handle_proxy_client(reader, writer, up) -> None:
    upstream = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        request_line, *headers = head.decode("latin-1").split("\r\n")
        method, target, version = request_line.split(" ", 2)
        if method == "CONNECT":
            upstream = await _connect_checked(*_split_host_port(target, 443), up)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
        else:
            p = urlsplit(target)  # urlsplit keeps ";params" in the path
            if p.scheme != "http" or not p.hostname:
                raise BlockedAddressError("Only absolute http URLs are proxied")
            # Through an HTTP item proxy this is a CONNECT tunnel to port 80 as well;
            # proxies that only allow CONNECT to 443 will refuse plain-http pages.
            upstream = await _connect_checked(p.hostname, p.port or 80, up)
            path = (p.path or "/") + (f"?{p.query}" if p.query else "")
            # Chromium may reuse a proxy connection for another host. Asking upstream to
            # close after one response makes it open a new (re-checked) connection; any
            # bytes it sends before that still only reach the host checked here.
            kept = [h for h in headers if h and h.split(":", 1)[0].strip().lower() not in _HOP_HEADERS]
            upstream[1].write(f"{method} {path} {version}\r\n".encode("latin-1")
                              + "".join(f"{h}\r\n" for h in kept + ["Connection: close"]).encode("latin-1")
                              + b"\r\n")
        await asyncio.gather(_pipe(reader, upstream[1]), _pipe(upstream[0], writer))
    except (BlockedAddressError, OSError, ValueError, asyncio.TimeoutError,
            asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        try:
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        except OSError:
            pass
    finally:
        writer.close()
        if upstream:
            upstream[1].close()


# One server per (event loop, upstream proxy). The app has one loop; tests create several.
# Values resolve to (server, set of active handler tasks).
_proxy_servers: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Future] = {}


async def _start_guard(up):
    active: set = set()
    server = await asyncio.start_server(_make_handler(up, active), "127.0.0.1", 0, limit=_MAX_HEAD)
    return server, active


async def guard_proxy_url(upstream: str | None = None) -> str:
    """Start the guard proxy for this loop (chained to upstream if given) and return its URL."""
    if upstream:
        validate_upstream_proxy(upstream)
    loop = asyncio.get_running_loop()
    for key in [k for k in _proxy_servers if k[0].is_closed()]:
        del _proxy_servers[key]
    key = (loop, upstream or "")
    if key not in _proxy_servers:
        up = urlsplit(upstream) if upstream else None
        if up is not None:
            up = up._replace(scheme=up.scheme.lower().replace("socks5h", "socks5"))
        _proxy_servers[key] = loop.create_task(_start_guard(up))
    try:
        server, _ = await asyncio.shield(_proxy_servers[key])
    except Exception:
        _proxy_servers.pop(key, None)  # let a later call retry
        raise
    return f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


async def close_guard_proxies() -> None:
    """Stop this loop's guard proxies and their open tunnels (app shutdown)."""
    loop = asyncio.get_running_loop()
    for key in [k for k in _proxy_servers if k[0] is loop]:
        try:
            server, active = await _proxy_servers.pop(key)
        except Exception:
            continue
        server.close()
        for task in list(active):
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)
