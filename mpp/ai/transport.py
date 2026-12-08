"""Proxy routing for the AI assistant's HTTP client.

On an owner machine where the LLM endpoint is only reachable through the local
tunnel, the assistant must travel the same route as Telegram: the SOCKS5 (or
HTTP) listener configured in ``[proxy]``. This module builds that transport.

Two constraints shape it:

* ``socksio`` is deliberately not a dependency (this host cannot install it),
  so ``httpx``'s built-in ``proxy="socks5://..."`` support is unavailable.
  :class:`_Socks5Backend` dials through the *existing*
  :class:`mpp.platforms.proxy.Socks5Proxy` — the same socket code the Bot API
  uses — and hands the socket to ``httpcore`` as a network backend.
* ``httpx.AsyncClient`` needs an async transport while that dialer is
  synchronous, so each request runs in a worker thread
  (:class:`AsyncProxiedTransport`).

A configured proxy is used fail-closed: :func:`proxy_status` reports an
unreachable listener so the caller can refuse instead of connecting directly.
"""

from __future__ import annotations

import logging
import socket
import ssl
import time
import urllib.parse
from dataclasses import dataclass

import anyio
import httpcore
import httpx

from ..platforms.proxy import (
    Socks5Proxy,
    listener_ready,
    normalize_proxy_url,
    redact_proxy_url,
)

log = logging.getLogger(__name__)

SOCKS_SCHEMES = ("socks5://", "socks5h://")
HTTP_SCHEMES = ("http://", "https://")

# httpcore 1.x exceptions have no httpx ancestor; the client speaks httpx, so
# every failure is translated before it leaves the transport.
_HTTPX_ERRORS: dict[str, type[httpx.HTTPError]] = {
    "ConnectError": httpx.ConnectError,
    "ConnectTimeout": httpx.ConnectTimeout,
    "ReadError": httpx.ReadError,
    "ReadTimeout": httpx.ReadTimeout,
    "WriteError": httpx.WriteError,
    "WriteTimeout": httpx.WriteTimeout,
    "PoolTimeout": httpx.PoolTimeout,
    "RemoteProtocolError": httpx.RemoteProtocolError,
    "LocalProtocolError": httpx.LocalProtocolError,
    "ProxyError": httpx.ProxyError,
}


def _as_httpx_error(exc: Exception) -> httpx.HTTPError:
    cls = _HTTPX_ERRORS.get(type(exc).__name__, httpx.TransportError)
    return cls(str(exc))


class _TunnelStream(httpcore.NetworkStream):
    """One TCP/TLS stream that came out of the SOCKS5 tunnel."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        try:
            self._sock.settimeout(timeout)
            return self._sock.recv(max_bytes)
        except TimeoutError as exc:
            raise httpcore.ReadTimeout(str(exc)) from exc
        except OSError as exc:
            raise httpcore.ReadError(str(exc)) from exc

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        try:
            self._sock.settimeout(timeout)
            self._sock.sendall(buffer)
        except TimeoutError as exc:
            raise httpcore.WriteTimeout(str(exc)) from exc
        except OSError as exc:
            raise httpcore.WriteError(str(exc)) from exc

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:  # pragma: no cover - already gone
            pass

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        try:
            self._sock.settimeout(timeout)
            tls = ssl_context.wrap_socket(self._sock, server_hostname=server_hostname)
        except OSError as exc:
            raise httpcore.ConnectError(str(exc)) from exc
        return _TunnelStream(tls)

    def get_extra_info(self, info: str) -> object:
        if info == "ssl_object":
            return getattr(self._sock, "_sslobj", None)
        if info == "client_addr":
            try:
                return self._sock.getsockname()
            except OSError:  # pragma: no cover - closed socket
                return None
        return None


class _Socks5Backend(httpcore.NetworkBackend):
    """httpcore network backend whose every TCP connect goes through SOCKS5."""

    def __init__(self, proxy: Socks5Proxy) -> None:
        self.proxy = proxy

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: object | None = None,
    ) -> httpcore.NetworkStream:
        try:
            sock = self.proxy.connect(host, port, timeout)
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout(str(exc)) from exc
        except OSError as exc:
            # A dead loopback listener lands here: the caller renders
            # PROXY_UNAVAILABLE, never a silent direct connection.
            raise httpcore.ConnectError(str(exc)) from exc
        return _TunnelStream(sock)

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: object | None = None,
    ) -> httpcore.NetworkStream:  # pragma: no cover - never used by the API
        raise httpcore.ConnectError("unix sockets cannot be proxied")

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def socks_dialer(proxy_url: str) -> Socks5Proxy:
    """SOCKS5 dialer for the tunnel, always with remote (proxy-side) DNS.

    The local resolver on a filtered network cannot be trusted to answer for an
    API host, so the name is sent to the tunnel (SOCKS5 ATYP=domain) even when
    the configured scheme is plain ``socks5://``.
    """
    proxy = Socks5Proxy.from_url(proxy_url)
    return Socks5Proxy(
        host=proxy.host,
        port=proxy.port,
        username=proxy.username,
        password=proxy.password,
        remote_dns=True,
    )


class ProxiedTransport(httpx.BaseTransport):
    """Synchronous httpx transport that tunnels through a SOCKS5 listener."""

    def __init__(self, proxy_url: str, *, verify: bool = True) -> None:
        url = normalize_proxy_url(proxy_url)
        if not url.lower().startswith(SOCKS_SCHEMES):
            raise ValueError("ProxiedTransport needs a socks5:// or socks5h:// URL")
        self.proxy_url = url
        context = ssl.create_default_context() if verify else ssl._create_unverified_context()
        self._pool = httpcore.ConnectionPool(
            ssl_context=context,
            network_backend=_Socks5Backend(socks_dialer(url)),
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        core_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            # The assistant only ever sends small JSON bodies.
            content=request.read(),
            extensions=request.extensions,
        )
        try:
            response = self._pool.handle_request(core_request)
        except httpcore.TimeoutException as exc:
            raise _as_httpx_error(exc) from exc
        except httpcore.NetworkError as exc:
            raise _as_httpx_error(exc) from exc
        except httpcore.ProtocolError as exc:
            raise _as_httpx_error(exc) from exc
        try:
            body = b"".join(response.stream)
        finally:
            response.stream.close()
        return httpx.Response(
            status_code=response.status,
            headers=[(name, value) for name, value in response.headers],
            content=body,
            extensions=response.extensions,
        )

    def close(self) -> None:
        self._pool.close()


class AsyncProxiedTransport(httpx.AsyncBaseTransport):
    """Async wrapper: the sync SOCKS5 dialer runs in a worker thread."""

    def __init__(self, proxy_url: str, *, verify: bool = True) -> None:
        self._inner = ProxiedTransport(proxy_url, verify=verify)
        self.proxy_url = self._inner.proxy_url

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await anyio.to_thread.run_sync(self._inner.handle_request, request)

    async def aclose(self) -> None:
        await anyio.to_thread.run_sync(self._inner.close)


@dataclass(frozen=True)
class ProxyStatus:
    """What a screen may show about the assistant's network route."""

    url: str = ""
    display: str = ""
    kind: str = ""
    listener: str = ""
    reachable: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.url)

    @property
    def direct(self) -> bool:
        return not self.url


def _default_port(url: str) -> int:
    lowered = url.lower()
    if lowered.startswith(SOCKS_SCHEMES):
        return 1080
    return 8080


def proxy_status(proxy_url: str, *, probe: bool = True) -> ProxyStatus:
    """Describe (and optionally probe) the configured proxy without leaking it."""
    try:
        url = normalize_proxy_url(proxy_url)
    except Exception:  # noqa: BLE001 - a bad setting must not break a screen
        log.debug("proxy_status: unparsable proxy setting", exc_info=True)
        return ProxyStatus()
    if not url:
        return ProxyStatus()
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or _default_port(url)
    return ProxyStatus(
        url=url,
        display=redact_proxy_url(url),
        kind="socks5" if url.lower().startswith(SOCKS_SCHEMES) else "http",
        listener=f"{host}:{port}",
        reachable=listener_ready(host, port) if probe else False,
    )
