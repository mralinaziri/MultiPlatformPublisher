from __future__ import annotations

import json
import socket
import threading

import pytest

from mpp.config import load_config
from mpp.platforms.proxy import (
    ProxyConfigError,
    Socks5Proxy,
    build_opener,
    normalize_proxy_url,
    redact_proxy_url,
    resolve_proxy_url,
)
from mpp.platforms.telegram_bot import TelegramBotAdapter


def _read_exact(conn: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise RuntimeError("peer closed")
        data += chunk
    return data


def _start_fake_socks5_server() -> tuple[int, dict]:
    """Minimal SOCKS5 server: accepts one CONNECT and answers like the Bot API."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    seen: dict = {}

    def serve() -> None:
        try:
            conn, _addr = server.accept()
            with conn:
                _read_exact(conn, 2)          # version + nmethods
                _read_exact(conn, 1)          # methods
                conn.sendall(b"\x05\x00")     # no auth
                head = _read_exact(conn, 4)   # ver, cmd, rsv, atyp
                if head[3] == 0x01:
                    _read_exact(conn, 4)
                elif head[3] == 0x04:
                    _read_exact(conn, 16)
                else:
                    _read_exact(conn, _read_exact(conn, 1)[0])
                seen["port"] = int.from_bytes(_read_exact(conn, 2), "big")
                conn.sendall(b"\x05\x00\x00\x01" + b"\x00" * 4 + b"\x00" * 2)

                request = _read_exact(conn, 4)
                while b"\r\n\r\n" not in request:
                    request += _read_exact(conn, 1)
                head_bytes, _, body_bytes = request.partition(b"\r\n\r\n")
                seen["request"] = head_bytes.split(b"\r\n", 1)[0].decode("latin-1")
                # Drain the body: closing with unread data makes Windows send a
                # RST, which can discard the response we just wrote.
                length = 0
                for line in head_bytes.split(b"\r\n")[1:]:
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"content-length":
                        length = int(value.strip() or 0)
                missing = length - len(body_bytes)
                if missing > 0:
                    _read_exact(conn, missing)

                body = json.dumps({"ok": True, "result": {"id": 42}}).encode()
                conn.sendall(
                    b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
                )
        finally:
            server.close()

    threading.Thread(target=serve, daemon=True).start()
    return port, seen


def test_normalize_proxy_url_defaults_to_socks5():
    assert normalize_proxy_url("") == ""
    assert normalize_proxy_url("none") == ""
    assert normalize_proxy_url(" 127.0.0.1:1080 ") == "socks5://127.0.0.1:1080"
    assert normalize_proxy_url("socks5h://10.0.0.2:1081") == "socks5h://10.0.0.2:1081"
    assert normalize_proxy_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"


def test_normalize_proxy_url_rejects_unknown_scheme():
    with pytest.raises(ProxyConfigError):
        normalize_proxy_url("ftp://127.0.0.1:21")


def test_resolve_proxy_url_prefers_settings_then_env():
    assert resolve_proxy_url("socks5://1.2.3.4:1080", {}) == "socks5://1.2.3.4:1080"
    assert (
        resolve_proxy_url("", {"MPP_TELEGRAM_PROXY": "http://127.0.0.1:9"})
        == "http://127.0.0.1:9"
    )
    assert (
        resolve_proxy_url("", {"MPP_PROXY_URL": "127.0.0.1:1080"})
        == "socks5://127.0.0.1:1080"
    )
    # Ambient http(s) proxy env vars are urllib's job, not ours.
    assert resolve_proxy_url("", {"HTTPS_PROXY": "http://127.0.0.1:8080"}) == ""
    assert (
        resolve_proxy_url("", {"ALL_PROXY": "socks5://127.0.0.1:1080"})
        == "socks5://127.0.0.1:1080"
    )
    assert resolve_proxy_url("", {}) == ""


def test_redact_proxy_url_hides_credentials():
    assert redact_proxy_url("socks5://user:pass@10.0.0.2:1080") == "socks5://***@10.0.0.2:1080"


def test_proxy_errors_never_echo_the_stored_password():
    with pytest.raises(ProxyConfigError) as wrong_scheme:
        Socks5Proxy.from_url("http://user:topsecret@10.0.0.2:1080")
    assert "topsecret" not in str(wrong_scheme.value)
    with pytest.raises(ProxyConfigError) as no_host:
        normalize_proxy_url("socks5://user:topsecret@")
    assert "topsecret" not in str(no_host.value)


def test_socks5_proxy_parsing():
    proxy = Socks5Proxy.from_url("socks5h://user:p%40ss@10.0.0.2:1081")
    assert (proxy.host, proxy.port) == ("10.0.0.2", 1081)
    assert proxy.remote_dns is True
    assert (proxy.username, proxy.password) == ("user", "p@ss")
    with pytest.raises(ProxyConfigError):
        Socks5Proxy.from_url("http://10.0.0.2:1080")


def test_build_opener_http_proxy_installs_proxy_handler():
    opener = build_opener("http://127.0.0.1:8080")
    proxies = [h for h in opener.handlers if h.__class__.__name__ == "ProxyHandler"]
    assert any(h.proxies.get("https") == "http://127.0.0.1:8080" for h in proxies)


def test_build_opener_socks5_uses_tunnel_handler():
    opener = build_opener("socks5://127.0.0.1:1080")
    assert any(h.__class__.__name__ == "_SocksHandler" for h in opener.handlers)


def test_adapter_without_proxy_keeps_plain_urlopen(monkeypatch):
    adapter = TelegramBotAdapter("123:abc", proxy_url="")
    assert adapter.proxy_url == ""
    assert adapter._opener is None

    calls: list = []

    def fake_urlopen(request, timeout=None):
        calls.append((request.full_url, timeout))

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"ok": true, "result": {}}'

        return Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert adapter._request("getMe")["ok"] is True
    assert len(calls) == 1


def test_adapter_request_goes_through_socks5_proxy():
    port, seen = _start_fake_socks5_server()
    adapter = TelegramBotAdapter(
        "123:abc",
        api_base="http://127.0.0.1:9",
        proxy_url=f"socks5://127.0.0.1:{port}",
        timeout=10,
    )
    assert adapter._opener is not None
    payload = adapter._request("getMe")
    assert payload["result"]["id"] == 42
    assert seen["port"] == 9
    assert "POST /bot123%3Aabc/getMe" in seen["request"]


def test_adapter_survives_bad_proxy_configuration(caplog):
    adapter = TelegramBotAdapter("123:abc", proxy_url="ftp://127.0.0.1:21")
    assert adapter.proxy_url == ""
    assert adapter._opener is None
    assert any("proxy configuration is invalid" in record.message for record in caplog.records)


def test_config_reads_proxy_url_from_settings_and_env(tmp_path, monkeypatch):
    monkeypatch.delenv("MPP_TELEGRAM_PROXY", raising=False)
    monkeypatch.delenv("MPP_PROXY_URL", raising=False)
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "settings.toml").write_text(
        '[telegram]\nproxy_url = "socks5://127.0.0.1:1080"\n', encoding="utf-8"
    )
    config = load_config(root=tmp_path)
    assert config.telegram.proxy_url == "socks5://127.0.0.1:1080"

    monkeypatch.setenv("MPP_TELEGRAM_PROXY", "http://127.0.0.1:8080")
    assert load_config(root=tmp_path).telegram.proxy_url == "http://127.0.0.1:8080"
