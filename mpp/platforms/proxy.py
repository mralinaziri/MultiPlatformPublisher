"""Proxy support for the Telegram Bot API transport.

The Bot API is plain HTTPS, so a Telegram MTProto proxy does not help here.
What works is an HTTP(S) proxy (CONNECT tunnel) or a SOCKS5 proxy. SOCKS5 is
implemented locally with `socket` so the project keeps its "no third-party
dependency" rule (no PySocks/requests).

Proxy resolution order:
    1. explicit value (settings.toml `[telegram] proxy_url` or constructor arg)
    2. ``MPP_TELEGRAM_PROXY`` / ``MPP_PROXY_URL`` environment variables
    3. ``ALL_PROXY`` / ``HTTPS_PROXY`` environment variables, but only when
       they carry a SOCKS scheme (http proxies are already honoured by urllib)

A value without a scheme is treated as ``socks5://`` (local VPN proxies are
almost always SOCKS5).
"""

from __future__ import annotations

import base64
import functools
import http.client
import ipaddress
import logging
import os
import socket
import struct
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

DEFAULT_PROXY_SCHEME = "socks5"
SOCKS_SCHEMES = {"socks5", "socks5h"}
HTTP_SCHEMES = {"http", "https"}
ENV_KEYS = ("MPP_TELEGRAM_PROXY", "MPP_PROXY_URL")
STANDARD_ENV_KEYS = ("ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy")


class ProxyConfigError(RuntimeError):
    """The configured proxy cannot be used (bad scheme, missing host, ...)."""


class ProxyUnavailable(ProxyConfigError):
    """The required local listener is not reachable (fail closed, never direct)."""


def listener_ready(host: str, port: int, timeout: float = 1.5) -> bool:
    """True when something accepts TCP connections on host:port."""
    if not host or not port:
        return False
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def normalize_proxy_url(value: str) -> str:
    """Return a usable proxy URL or ``""`` (no proxy)."""
    text = (value or "").strip()
    if not text:
        return ""
    if text.lower() == "none":
        return ""
    if "://" not in text:
        text = f"{DEFAULT_PROXY_SCHEME}://{text}"
    parsed = urllib.parse.urlparse(text)
    if not parsed.hostname:
        raise ProxyConfigError(f"proxy URL has no host: {redact_proxy_url(text)!r}")
    scheme = parsed.scheme.lower()
    if scheme not in SOCKS_SCHEMES | HTTP_SCHEMES:
        raise ProxyConfigError(
            f"unsupported proxy scheme '{scheme}' "
            "(use socks5://, socks5h://, http:// or https://)"
        )
    return text


def resolve_proxy_url(configured: str = "", env: dict[str, str] | None = None) -> str:
    """Pick the proxy URL from settings, then environment variables."""
    environ = os.environ if env is None else env
    if (configured or "").strip():
        return normalize_proxy_url(configured)
    for key in ENV_KEYS:
        value = (environ.get(key) or "").strip()
        if value:
            return normalize_proxy_url(value)
    for key in STANDARD_ENV_KEYS:
        value = (environ.get(key) or "").strip()
        if not value:
            continue
        # http(s) proxy env vars are already handled by urllib itself; only
        # pull them in here when they need the SOCKS transport.
        if value.lower().startswith(("socks5://", "socks5h://")):
            return normalize_proxy_url(value)
    return ""


def redact_proxy_url(value: str) -> str:
    """Proxy URL safe for logs (credentials removed)."""
    if not value:
        return ""
    parsed = urllib.parse.urlparse(value)
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    auth = "***@" if parsed.username else ""
    return f"{parsed.scheme}://{auth}{host}"


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ProxyConfigError("socks5 proxy closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


@dataclass(frozen=True)
class Socks5Proxy:
    host: str
    port: int
    username: str = ""
    password: str = ""
    remote_dns: bool = False

    @classmethod
    def from_url(cls, proxy_url: str) -> Socks5Proxy:
        parsed = urllib.parse.urlparse(normalize_proxy_url(proxy_url))
        scheme = parsed.scheme.lower()
        if scheme not in SOCKS_SCHEMES:
            raise ProxyConfigError(f"not a SOCKS5 proxy URL: {redact_proxy_url(proxy_url)!r}")
        if not parsed.hostname:
            raise ProxyConfigError(f"proxy URL has no host: {redact_proxy_url(proxy_url)!r}")
        return cls(
            host=parsed.hostname,
            port=parsed.port or 1080,
            username=urllib.parse.unquote(parsed.username or ""),
            password=urllib.parse.unquote(parsed.password or ""),
            remote_dns=scheme == "socks5h",
        )

    def connect(self, host: str, port: int, timeout: float | None = None) -> socket.socket:
        """Open a TCP stream to host:port through the proxy (SOCKS5 CONNECT)."""
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        try:
            sock.settimeout(timeout)
            self._handshake(sock, host, int(port))
        except BaseException:
            sock.close()
            raise
        return sock

    def _handshake(self, sock: socket.socket, host: str, port: int) -> None:
        methods = b"\x00\x02" if self.username else b"\x00"
        sock.sendall(b"\x05" + bytes([len(methods)]) + methods)
        version, method = _recv_exact(sock, 2)
        if version != 0x05:
            raise ProxyConfigError(
                f"{self.host}:{self.port} is not a SOCKS5 proxy (version={version})"
            )
        if method == 0x02:
            if not self.username:
                raise ProxyConfigError("socks5 proxy requires authentication")
            user = self.username.encode("utf-8")
            password = self.password.encode("utf-8")
            sock.sendall(
                b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password
            )
            _ver, status = _recv_exact(sock, 2)
            if status != 0x00:
                raise ProxyConfigError("socks5 authentication failed")
        elif method != 0x00:
            raise ProxyConfigError(f"socks5 proxy rejected auth methods (0x{method:02x})")

        sock.sendall(b"\x05\x01\x00" + self._address(host) + struct.pack("!H", port))
        _ver, reply, _rsv, atyp = _recv_exact(sock, 4)
        if reply != 0x00:
            raise ProxyConfigError(f"socks5 connect failed (reply code {reply})")
        if atyp == 0x01:
            _recv_exact(sock, 4)
        elif atyp == 0x04:
            _recv_exact(sock, 16)
        elif atyp == 0x03:
            _recv_exact(sock, _recv_exact(sock, 1)[0])
        _recv_exact(sock, 2)

    def _address(self, host: str) -> bytes:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
            if not self.remote_dns:
                try:
                    ip = ipaddress.ip_address(socket.gethostbyname(host))
                except OSError:
                    # A filtered/poisoned local resolver must not kill an
                    # otherwise working tunnel: fall back to letting the
                    # proxy resolve the name (SOCKS5 ATYP=domain).
                    ip = None
        if ip is not None:
            return (b"\x01" if ip.version == 4 else b"\x04") + ip.packed
        encoded = host.encode("idna")
        if len(encoded) > 255:
            raise ProxyConfigError(f"hostname too long for socks5: {host!r}")
        return b"\x03" + bytes([len(encoded)]) + encoded


class _SocksHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
                 source_address=None, *, proxy: Socks5Proxy) -> None:
        super().__init__(host, port, timeout=timeout, source_address=source_address)
        self._proxy = proxy

    def connect(self) -> None:
        self.sock = self._proxy.connect(self.host, self.port, self.timeout)


class _SocksHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
                 source_address=None, *, context=None, proxy: Socks5Proxy) -> None:
        super().__init__(
            host, port, timeout=timeout, source_address=source_address,
            context=context,
        )
        self._proxy = proxy

    def connect(self) -> None:
        sock = self._proxy.connect(self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _SocksHandler(urllib.request.HTTPSHandler):
    """urllib handler that tunnels every request through a SOCKS5 proxy."""

    handler_order = 480

    def __init__(self, proxy: Socks5Proxy) -> None:
        super().__init__()
        self._proxy = proxy

    def http_open(self, req):
        return self.do_open(functools.partial(_SocksHTTPConnection, proxy=self._proxy), req)

    def https_open(self, req):
        return self.do_open(
            functools.partial(_SocksHTTPSConnection, proxy=self._proxy),
            req,
            context=self._context,
        )


class _ProxyAuthHandler(urllib.request.BaseHandler):
    """Adds Proxy-Authorization for http(s) proxies with credentials in the URL."""

    handler_order = 490

    def __init__(self, header: str) -> None:
        self._header = header

    def http_request(self, req):
        req.add_unredirected_header("Proxy-Authorization", self._header)
        return req

    https_request = http_request


def build_opener(proxy_url: str) -> urllib.request.OpenerDirector:
    """Build a urllib opener bound to the proxy (raises for bad configuration)."""
    url = normalize_proxy_url(proxy_url)
    if not url:
        raise ProxyConfigError("no proxy configured")
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme.lower()

    if scheme in HTTP_SCHEMES:
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        clean = f"{parsed.scheme}://{host}"
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.ProxyHandler({"http": clean, "https": clean})
        ]
        if parsed.username:
            credentials = f"{urllib.parse.unquote(parsed.username)}:{urllib.parse.unquote(parsed.password or '')}"
            token = base64.b64encode(credentials.encode("utf-8")).decode("ascii")
            handlers.append(_ProxyAuthHandler(f"Basic {token}"))
        return urllib.request.build_opener(*handlers)

    # SOCKS5: ignore any ambient http(s) proxy env vars.
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _SocksHandler(Socks5Proxy.from_url(url)),
    )
