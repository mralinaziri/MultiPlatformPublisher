from __future__ import annotations

import json

import pytest

from mpp.hybrid import CloudClient
from mpp.hybrid.auth import sign_headers, verify_headers
from mpp.hybrid.jobs import UnsupportedKind, execute


# ------------------------------------------------------------------- signing


def test_signature_matches_the_worker_canonical_string():
    body = b'{"limit":5}'
    headers = sign_headers("s3cret", "eng-1", "POST", "/engine/claim", body, timestamp=1000)
    assert headers["x-mpp-engine"] == "eng-1"
    assert headers["x-mpp-timestamp"] == "1000"
    assert verify_headers(
        "s3cret", headers, "POST", "/engine/claim", body, now=1000
    )


def test_a_tampered_body_or_stale_timestamp_is_rejected():
    body = b'{"limit":5}'
    headers = sign_headers("s3cret", "eng-1", "POST", "/engine/claim", body, timestamp=1000)
    assert not verify_headers(
        "s3cret", headers, "POST", "/engine/claim", b'{"limit":9}', now=1000
    )
    assert not verify_headers(
        "s3cret", headers, "POST", "/engine/claim", body, now=2000
    )
    assert not verify_headers(
        "wrong", headers, "POST", "/engine/claim", body, now=1000
    )


# -------------------------------------------------------------------- client


def test_client_signs_every_engine_call_and_parses_the_answer():
    seen = []

    def transport(method, path, body, headers):
        seen.append((method, path, body, headers))
        return {"ok": True, "jobs": []}

    client = CloudClient(
        "https://hybrid.example", "eng-1", "s3cret", transport=transport
    )
    assert client.claim(3)["jobs"] == []
    method, path, body, headers = seen[0]
    assert (method, path) == ("POST", "/engine/claim")
    assert json.loads(body) == {"limit": 3, "wait_seconds": 0.0}
    assert verify_headers(
        "s3cret",
        headers,
        method,
        path,
        body,
        now=int(headers["x-mpp-timestamp"]),
    )


def test_a_refused_call_raises_instead_of_looking_successful():
    client = CloudClient(
        "https://hybrid.example",
        "eng-1",
        "s3cret",
        transport=lambda *_: {"ok": False, "error": "bad signature"},
    )
    with pytest.raises(Exception) as excinfo:
        client.heartbeat({"status": "online"})
    assert "bad signature" in str(excinfo.value)


# ---------------------------------------------------------------------- jobs


class FakeBotCollector:
    def __init__(self):
        self.updates = []

    def record_update(self, update):
        self.updates.append(update)


class FakePlans:
    def get(self, code):
        return {"code": code, "price_toman": 250000, "active": True}


class FakePoller:
    def __init__(self):
        self.updates = []

    async def handle_webhook_update(self, update):
        self.updates.append(update)


class FakeTelegram:
    admin_bot_account_id = 2


class FakeConfig:
    def __init__(self):
        self.telegram = FakeTelegram()


class FakeApp:
    def __init__(self):
        self.bot_collector = FakeBotCollector()
        self.plans = FakePlans()
        self.config = FakeConfig()
        self.bot_poller = FakePoller()


def test_channel_post_job_reaches_the_collector():
    app = FakeApp()
    state, result = execute(
        app,
        {
            "kind": "channel_post",
            "payload": {"update": {"channel_post": {"message_id": 7}}},
        },
    )
    assert state == "done"
    assert result["message_id"] == 7
    assert app.bot_collector.updates[0]["channel_post"]["message_id"] == 7


def test_a_manager_bot_update_goes_to_the_admin_panel():
    """The manager bot has no sub_bot_configs row; its commands are the panel."""
    app = FakeApp()
    update = {"message": {"text": "/panel", "chat": {"id": 5}, "from": {"id": 5}}}
    state, result = execute(
        app,
        {"kind": "bot_update", "payload": {"account_id": 2, "update": update}},
    )
    assert state == "done"
    assert result["route"] == "admin"
    assert app.bot_poller.updates == [update]


def test_an_unknown_job_kind_fails_instead_of_silently_passing():
    with pytest.raises(UnsupportedKind):
        execute(FakeApp(), {"kind": "mtproto-forward", "payload": {}})


def test_ping_is_a_harmless_round_trip():
    state, result = execute(FakeApp(), {"kind": "ping", "payload": {}})
    assert state == "done" and result["pong"] is True
