"""Local tunnel tests: no network, no real Telegram call.

The only sockets are a fake SOCKS5/HTTP proxy on 127.0.0.1 and a free-port
probe used to simulate a listener that is down.
"""

from __future__ import annotations

import argparse
import base64
import json
import socket
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mpp.config import load_config
from mpp.platforms.proxy import listener_ready
from mpp.platforms.telegram_bot import TelegramBotAdapter
from mpp.tunnel import store
from mpp.tunnel.importer import import_tunnel_config
from tests.conftest import make_config

VLESS = (
    "vless://11111111-2222-3333-4444-555555555555@example.invalid:443"
    "?type=ws&security=tls&sni=example.invalid&path=%2Fws&host=example.invalid#demo"
)
TROJAN = "trojan://s3cret@example.invalid:443?sni=example.invalid#demo"
SS = "ss://" + base64.urlsafe_b64encode(b"aes-256-gcm:s3cret").decode() + "@example.invalid:8388#demo"
VMESS = "vmess://" + base64.urlsafe_b64encode(
    json.dumps(
        {
            "v": "2",
            "add": "example.invalid",
            "port": "443",
            "id": "11111111-2222-3333-4444-555555555555",
            "aid": "0",
            "net": "ws",
            "host": "example.invalid",
            "path": "/ws",
            "tls": "tls",
        }
    ).encode()
).decode()
MTPROTO = "tg://proxy?server=example.invalid&port=443&secret=dd0123456789abcdef0123456789abcdef"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _write_settings(tmp_path, extra: str = "") -> None:
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "settings.toml").write_text(
        "[app]\nmock_mode = true\n\n[telegram]\n"
        'api_id = 12345\napi_hash = "abc123"\nuser_phone = "+10000000000"\n'
        'user_session_path = "data/user.session"\n'
        + extra,
        encoding="utf-8",
    )


# --------------------------------------------------------------------- config


def test_config_loads_personal_account_and_proxy(tmp_path, monkeypatch):
    monkeypatch.delenv("MPP_TELEGRAM_PROXY", raising=False)
    monkeypatch.delenv("MPP_PROXY_URL", raising=False)
    _write_settings(
        tmp_path,
        "\n[proxy]\nenabled = true\nrequired = true\ntype = \"socks5\"\n"
        "host = \"127.0.0.1\"\nsocks_port = 10808\nhttp_port = 10809\n",
    )
    config = load_config(root=tmp_path)
    assert config.telegram.api_id == 12345
    assert config.telegram.api_hash == "abc123"
    assert config.telegram.user_phone == "+10000000000"
    assert config.telegram.user_session_path == "data/user.session"
    assert config.proxy.enabled is True
    assert config.proxy.required is True
    # The single [proxy] setting drives every Bot API call.
    # Remote DNS: the proxy resolves the host, never the censored local resolver.
    assert config.telegram.proxy_url == "socks5h://127.0.0.1:10808"


def test_explicit_telegram_proxy_url_still_wins(tmp_path, monkeypatch):
    monkeypatch.delenv("MPP_TELEGRAM_PROXY", raising=False)
    monkeypatch.delenv("MPP_PROXY_URL", raising=False)
    _write_settings(
        tmp_path,
        "\nproxy_url = \"http://127.0.0.1:18080\"\n\n[proxy]\nenabled = true\n",
    )
    assert load_config(root=tmp_path).telegram.proxy_url == "http://127.0.0.1:18080"


def test_proxy_disabled_means_no_proxy_url(tmp_path, monkeypatch):
    monkeypatch.delenv("MPP_TELEGRAM_PROXY", raising=False)
    monkeypatch.delenv("MPP_PROXY_URL", raising=False)
    _write_settings(tmp_path)
    config = load_config(root=tmp_path)
    assert config.proxy.enabled is False
    assert config.telegram.proxy_url == ""


def test_set_proxy_and_proxy_commands_share_one_setting(tmp_path, monkeypatch, capsys):
    """`mpp set-proxy` and `mpp proxy *` must never fight over two settings."""
    monkeypatch.delenv("MPP_TELEGRAM_PROXY", raising=False)
    monkeypatch.delenv("MPP_PROXY_URL", raising=False)
    _write_settings(tmp_path)
    from mpp import cli
    from mpp.tunnel import tunnel_status

    settings = tmp_path / "config" / "settings.toml"
    config = load_config(root=tmp_path)

    assert (
        cli.cmd_set_proxy(
            argparse.Namespace(
                url="http://127.0.0.1:18111", off=False, file=str(settings)
            ),
            config,
        )
        == 0
    )
    http_config = load_config(root=tmp_path)
    assert http_config.proxy.enabled is True
    assert http_config.proxy.kind == "http"
    assert http_config.proxy.http_port == 18111
    assert http_config.telegram.proxy_url == "http://127.0.0.1:18111"

    assert (
        cli.cmd_set_proxy(
            argparse.Namespace(
                url="socks5://127.0.0.1:18080", off=False, file=str(settings)
            ),
            http_config,
        )
        == 0
    )
    socks_config = load_config(root=tmp_path)
    assert socks_config.proxy.kind == "socks5"
    assert socks_config.proxy.socks_port == 18080
    assert socks_config.telegram.proxy_url == "socks5h://127.0.0.1:18080"
    # `mpp proxy status` reads exactly the same [proxy] section.
    status = tunnel_status(socks_config)
    assert status["listener"] == "127.0.0.1:18080"
    assert status["kind"] == "socks5"

    # `--off` is the single way back to a direct connection.
    assert (
        cli.cmd_set_proxy(
            argparse.Namespace(url="", off=True, file=str(settings)), socks_config
        )
        == 0
    )
    off_config = load_config(root=tmp_path)
    assert off_config.proxy.enabled is False
    assert off_config.telegram.proxy_url == ""


# --------------------------------------------------------------------- import


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (VLESS, "vless"),
        (VMESS, "vmess"),
        (TROJAN, "trojan"),
        (SS, "ss"),
        (MTPROTO, "mtproto"),
        ('{"outbounds": [{"protocol": "freedom", "tag": "direct"}]}', "xray-json"),
        ('{"outbounds": [{"type": "direct", "tag": "direct"}]}', "sing-box-json"),
    ],
)
def test_detect_kind(text, kind):
    assert store.detect_kind(text) == kind


def test_import_vless_writes_loopback_listeners_without_printing_secrets(tmp_path, capsys):
    _write_settings(tmp_path, "\n[proxy]\nenabled = true\nsocks_port = 10808\nhttp_port = 10809\n")
    config = load_config(root=tmp_path)
    result = import_tunnel_config(config, VLESS)
    assert result["ok"] is True
    assert result["kind"] == "vless"
    folder = tmp_path / "config" / "proxy"
    generated = json.loads((folder / store.XRAY_NAME).read_text(encoding="utf-8"))
    inbound_ports = {item["port"] for item in generated["inbounds"]}
    assert inbound_ports == {10808, 10809}
    assert all(item["listen"] == "127.0.0.1" for item in generated["inbounds"])
    # The uuid must never appear in the non-secret metadata or on stdout.
    meta = (folder / store.META_NAME).read_text(encoding="utf-8")
    assert "11111111-2222-3333-4444-555555555555" not in meta
    assert "11111111-2222-3333-4444-555555555555" not in capsys.readouterr().out
    # The secret source itself is stored, owner-only, for regeneration.
    assert (folder / store.SOURCE_NAME).exists()


def test_import_mtproto_is_read_back_for_the_user_session(tmp_path):
    _write_settings(tmp_path, "\n[proxy]\nenabled = true\ntype = \"mtproto\"\n")
    config = load_config(root=tmp_path)
    result = import_tunnel_config(config, MTPROTO)
    assert result["ok"] is True and result["core"] == "mtproto"
    assert store.mtproto_endpoint(config) == (
        "example.invalid",
        443,
        "dd0123456789abcdef0123456789abcdef",
    )
    # An MTProto tunnel cannot carry the Bot API.
    assert config.telegram.proxy_url == ""


def test_import_rejects_unknown_configuration(tmp_path):
    _write_settings(tmp_path)
    config = load_config(root=tmp_path)
    result = import_tunnel_config(config, "not a tunnel configuration")
    assert result["ok"] is False
    assert "unrecognised" in result["error"]


# ------------------------------------------------------------------ fail closed


def test_required_proxy_blocks_every_request_when_listener_is_down(monkeypatch):
    port = _free_port()
    adapter = TelegramBotAdapter(
        "123:abc",
        api_base="http://127.0.0.1:9",
        proxy_url=f"http://127.0.0.1:{port}",
        require_proxy=True,
        proxy_host="127.0.0.1",
        proxy_port=port,
    )
    assert listener_ready("127.0.0.1", port) is False
    assert adapter.wire_ready() is False

    direct_calls: list = []
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *a, **k: direct_calls.append(a)
    )
    from mpp.platforms.proxy import ProxyUnavailable

    with pytest.raises(ProxyUnavailable):
        adapter._request("getMe")
    assert direct_calls == []


def test_required_proxy_without_configuration_never_connects_directly():
    adapter = TelegramBotAdapter("123:abc", proxy_url="", require_proxy=True)
    assert adapter.wire_ready() is False


def test_the_readiness_probe_follows_an_explicit_proxy_url():
    """An explicit [telegram] proxy_url wins over the [proxy] section, so the
    fail-closed probe has to watch that listener, not the section's port."""
    port, _seen, server = _start_fake_http_proxy()
    dead = _free_port()
    try:
        adapter = TelegramBotAdapter(
            "123:abc",
            api_base="http://api.telegram.invalid",
            proxy_url=f"http://127.0.0.1:{port}",
            require_proxy=True,
            proxy_host="127.0.0.1",
            proxy_port=dead,
        )
        assert listener_ready("127.0.0.1", dead) is False
        assert adapter.wire_ready() is True
    finally:
        server.shutdown()
        server.server_close()


def _start_fake_http_proxy() -> tuple[int, list[str], ThreadingHTTPServer]:
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            seen.append(self.path)
            body = json.dumps(
                {"ok": True, "result": {"id": 4242, "username": "demo_bot"}}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # silence the test server
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return int(server.server_address[1]), seen, server


def test_requests_go_through_the_configured_proxy():
    port, seen, server = _start_fake_http_proxy()
    try:
        adapter = TelegramBotAdapter(
            "123:abc",
            api_base="http://api.telegram.invalid",
            proxy_url=f"http://127.0.0.1:{port}",
            require_proxy=True,
            proxy_host="127.0.0.1",
            proxy_port=port,
        )
        assert adapter.wire_ready() is True
        payload = adapter._request("getMe")
    finally:
        server.shutdown()
        server.server_close()
    assert payload["result"]["id"] == 4242
    assert len(seen) == 1
    # urllib sends the absolute URL to an HTTP proxy: proof it went the right way.
    assert seen[0].startswith("http://api.telegram.invalid/bot")
    assert seen[0].endswith("/getMe")


# ------------------------------------------------------------------ user flow


def _parked_fixture(tmp_path):
    from mpp.app import App
    from mpp.database import (
        Account,
        Delivery,
        Destination,
        Message,
        PublicationJob,
        Source,
    )

    base = make_config(tmp_path)
    config = replace(
        base,
        telegram=replace(base.telegram, api_id=12345, api_hash="abc123"),
    )
    app = App(config, configure_logs=False)
    app.init_defaults()
    session = config.root / "data" / "user.session"
    session.parent.mkdir(parents=True, exist_ok=True)
    session.write_bytes(b"test-session")

    with app.db.session() as db:
        user = Account(platform="telegram", label="personal", kind="user", enabled=True)
        db.add(user)
        db.commit()
        source = db.query(Source).filter(Source.platform == "mock").first()
        message = Message(
            source_id=source.id, source_message_id="tg-1", text="سلام"
        )
        db.add(message)
        db.commit()
        job = PublicationJob(message_id=message.id, status="running")
        db.add(job)
        db.commit()
        destination = Destination(
            platform="telegram",
            external_id="-1001234567890",
            title="گروه بسته",
            kind="group",
            assigned_account_id=user.id,
            enabled=True,
        )
        db.add(destination)
        db.commit()
        delivery = Delivery(
            job_id=job.id,
            destination_id=destination.id,
            status="needs_manager_review",
            last_error_code="BOT_NOT_MEMBER",
            last_error_text="bot is not a member",
        )
        db.add(delivery)
        db.commit()
        ids = (user.id, destination.id, delivery.id)
    app.close()
    return config, ids


def test_switch_destinations_to_user_requeues_parked_deliveries(tmp_path, capsys):
    from mpp.app import App
    from mpp.cli import cmd_switch_destinations_to_user
    from mpp.database import Account, Delivery, Destination

    config, (user_id, destination_id, delivery_id) = _parked_fixture(tmp_path)

    args = argparse.Namespace(codes="BOT_NOT_MEMBER", apply=False)
    assert cmd_switch_destinations_to_user(args, config) == 0
    assert "dry run" in capsys.readouterr().out

    args = argparse.Namespace(codes="BOT_NOT_MEMBER,PERMISSION_DENIED", apply=True)
    assert cmd_switch_destinations_to_user(args, config) == 0

    app = App(config, configure_logs=False)
    try:
        with app.db.session() as db:
            destination = db.get(Destination, destination_id)
            delivery = db.get(Delivery, delivery_id)
            other = (
                db.query(Account)
                .filter(Account.platform == "telegram", Account.kind == "bot")
                .first()
            )
            assert destination.assigned_account_id == user_id
            assert delivery.status == "pending"
            assert delivery.last_error_code is None
            assert delivery.not_before is None
            assert other is None or other.id != user_id
    finally:
        app.close()


def test_add_bot_to_groups_is_a_dry_run_by_default(tmp_path, capsys):
    from mpp.cli import cmd_add_bot_to_groups

    config, _ids = _parked_fixture(tmp_path)
    args = argparse.Namespace(
        codes="BOT_NOT_MEMBER",
        all_destinations=False,
        apply=False,
        delay=8.0,
        bot_username="alinaziribot",
        phone="",
    )
    assert cmd_add_bot_to_groups(args, config) == 0
    out = capsys.readouterr().out
    assert "dry run" in out
    assert "adding @" not in out
