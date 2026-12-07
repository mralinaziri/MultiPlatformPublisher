"""AI client routing: every model call must use the configured local tunnel.

The tunnel is mocked with a real loopback SOCKS5 server, so these tests prove
the request *physically* leaves through the proxy (the API host is
``llm.invalid`` and nothing can resolve or reach it directly), and that a
missing listener fails closed instead of connecting direct.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from dataclasses import replace

import httpx
import pytest

from mpp.ai.assistant import AiAssistantClient, AiAssistantSettings
from mpp.ai.transport import (
    AsyncProxiedTransport,
    ProxiedTransport,
    proxy_status,
    socks_dialer,
)
from mpp.config import ProxyConfig, telegram_proxy_url


def _read_exact(conn: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise EOFError("peer closed")
        data += chunk
    return data


class MockSocks5Proxy:
    """Loopback SOCKS5 listener that answers the tunnelled HTTP request itself.

    It behaves like the owner's local tunnel: it accepts the CONNECT for any
    destination (including names this machine cannot resolve) and then serves a
    canned OpenAI-compatible chat completion.
    """

    def __init__(self, body: dict | None = None, status: int = 200) -> None:
        self.body = body or {
            "model": "gpt-4o-mini",
            "choices": [{"message": {"content": "سلام! از تونل پاسخ دادم."}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 4},
        }
        self.status = status
        self.requests: list[str] = []
        self.targets: list[tuple[str, int]] = []
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(8)
        self.port = int(self._server.getsockname()[1])
        threading.Thread(target=self._accept_loop, daemon=True).start()

    # ----------------------------------------------------------------- server
    @property
    def url(self) -> str:
        return f"socks5://127.0.0.1:{self.port}"

    def close(self) -> None:
        try:
            self._server.close()
        except OSError:  # pragma: no cover - already closed
            pass

    def _accept_loop(self) -> None:
        while True:
            try:
                conn, _addr = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            try:
                self._handshake(conn)
            except (EOFError, OSError):
                # A readiness probe connects and hangs up: not a request.
                return

    def _handshake(self, conn: socket.socket) -> None:
        _read_exact(conn, 2)               # version + nmethods
        _read_exact(conn, 1)               # methods
        conn.sendall(b"\x05\x00")          # no auth
        head = _read_exact(conn, 4)        # ver, cmd, rsv, atyp
        if head[3] == 0x01:
            host = socket.inet_ntoa(_read_exact(conn, 4))
        elif head[3] == 0x04:
            host = socket.inet_ntop(socket.AF_INET6, _read_exact(conn, 16))
        else:
            host = _read_exact(conn, _read_exact(conn, 1)[0]).decode("idna")
        port = int.from_bytes(_read_exact(conn, 2), "big")
        self.targets.append((host, port))
        conn.sendall(b"\x05\x00\x00\x01" + b"\x00" * 4 + b"\x00" * 2)

        request = _read_exact(conn, 4)
        while b"\r\n\r\n" not in request:
            request += _read_exact(conn, 1)
        head_bytes, _, body_bytes = request.partition(b"\r\n\r\n")
        self.requests.append(head_bytes.split(b"\r\n", 1)[0].decode("latin-1"))
        length = 0
        for line in head_bytes.split(b"\r\n")[1:]:
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                length = int(value.strip() or 0)
        missing = length - len(body_bytes)
        if missing > 0:
            _read_exact(conn, missing)

        payload = json.dumps(self.body).encode("utf-8")
        conn.sendall(
            f"HTTP/1.1 {self.status} OK\r\n".encode("ascii")
            + b"Content-Type: application/json\r\nContent-Length: "
            + str(len(payload)).encode("ascii")
            + b"\r\nConnection: close\r\n\r\n"
            + payload
        )


@pytest.fixture
def tunnel():
    proxy = MockSocks5Proxy()
    yield proxy
    proxy.close()


def _client(app, proxy_url: str, base_url: str = "http://llm.invalid/v1") -> AiAssistantClient:
    app.ai_assistant.set_api_key("sk-tunnel-test-0001")
    app.ai_assistant.set_base_url(base_url)
    return AiAssistantClient(app.ai_assistant, proxy_url=proxy_url, timeout=10)


def _closed_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = int(probe.getsockname()[1])
    probe.close()
    return port


# ------------------------------------------------------------------ routing


def test_answer_travels_through_the_mock_socks5_tunnel(app, tunnel):
    reply = asyncio.run(_client(app, tunnel.url).answer("تعرفه چیه؟"))

    assert reply.ok is True, reply.error_text
    assert reply.text.startswith("سلام")
    assert reply.prompt_tokens == 7 and reply.completion_tokens == 4
    # The DNS name went to the proxy (remote DNS) and the call was tunnelled.
    assert tunnel.targets == [("llm.invalid", 80)]
    assert tunnel.requests == ["POST /v1/chat/completions HTTP/1.1"]


def test_connection_test_also_uses_the_tunnel(app, tunnel):
    reply = asyncio.run(_client(app, tunnel.url).test_connection())
    assert reply.ok is True
    assert len(tunnel.targets) == 1


def test_missing_tunnel_fails_closed_instead_of_connecting_directly(app):
    port = _closed_port()
    reply = asyncio.run(_client(app, f"socks5://127.0.0.1:{port}").answer("سلام"))
    assert reply.ok is False
    assert reply.error_code == "PROXY_UNAVAILABLE"
    assert "not reachable" in reply.error_text
    assert reply.latency_ms == 0


def test_ai_settings_expose_the_tunnel_route_for_the_panel(app, config):
    # The default fixture has no tunnel: the panel must say so.
    assert app.ai_assistant.public()["proxy_active"] is False
    assert app.ai_assistant.public()["proxy_url"] == ""

    proxy = ProxyConfig(enabled=True, required=True, host="127.0.0.1", socks_port=10808)
    configured = replace(
        config,
        proxy=proxy,
        telegram=replace(config.telegram, proxy_url=telegram_proxy_url(proxy)),
    )
    settings = AiAssistantSettings(app.db, app.crypto, app.state, config=configured)
    public = settings.public()
    assert public["proxy_active"] is True
    assert public["proxy_required"] is True
    # socks5h, not socks5: the tunnel must resolve api.telegram.org itself. A
    # local resolver returns a poisoned address behind censorship.
    assert public["proxy_url"] == "socks5h://127.0.0.1:10808"
    assert settings.proxy_url() == "socks5h://127.0.0.1:10808"
    assert settings.proxy_status().listener == "127.0.0.1:10808"


def test_client_reads_the_tunnel_from_settings(app, config, tunnel):
    proxy = ProxyConfig(enabled=True, required=True, host="127.0.0.1", socks_port=tunnel.port)
    configured = replace(
        config,
        proxy=proxy,
        telegram=replace(config.telegram, proxy_url=telegram_proxy_url(proxy)),
    )
    settings = AiAssistantSettings(app.db, app.crypto, app.state, config=configured)
    settings.set_api_key("sk-settings-route-1")
    settings.set_base_url("http://llm.invalid/v1")
    reply = asyncio.run(AiAssistantClient(settings, timeout=10).answer("سلام"))
    assert reply.ok is True, reply.error_text
    assert tunnel.requests == ["POST /v1/chat/completions HTTP/1.1"]


# ---------------------------------------------------------------- transport


def test_socks5_routes_are_dialed_with_remote_dns():
    dialer = socks_dialer("socks5://127.0.0.1:10808")
    assert dialer.remote_dns is True
    hidden = socks_dialer("socks5h://user:p%40ss@10.0.0.2:1081")
    assert (hidden.host, hidden.port) == ("10.0.0.2", 1081)
    assert (hidden.username, hidden.password) == ("user", "p@ss")


def test_client_builds_the_right_transport_for_each_route(app, tunnel):
    async def transport_for(proxy_url: str):
        client = AiAssistantClient(app.ai_assistant, proxy_url=proxy_url)
        async with client._client() as http:
            return http._transport

    socks_transport = asyncio.run(transport_for(tunnel.url))
    assert isinstance(socks_transport, AsyncProxiedTransport)
    assert socks_transport.proxy_url == tunnel.url

    http_transport = asyncio.run(transport_for("http://127.0.0.1:10809"))
    assert isinstance(http_transport, httpx.AsyncHTTPTransport)


def test_proxy_url_never_leaks_credentials_in_the_panel(app):
    status = proxy_status("socks5://owner:secret@127.0.0.1:10808", probe=False)
    assert status.display == "socks5://***@127.0.0.1:10808"
    assert "secret" not in status.display


def test_bad_proxy_setting_does_not_break_the_assistant(app):
    client = AiAssistantClient(app.ai_assistant, proxy_url="ftp://127.0.0.1:21")
    assert client.proxy_url() == ""


def test_proxied_transport_rejects_a_non_socks_url():
    with pytest.raises(ValueError):
        ProxiedTransport("http://127.0.0.1:8080")
