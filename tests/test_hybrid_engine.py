from __future__ import annotations

import time
import urllib.request
from dataclasses import replace

import mpp.hybrid.engine as engine_module
from mpp.hybrid.engine import HybridEngine, local_result, local_state, mark_job
from mpp.hybrid.client import direct_opener
from mpp.hybrid.service import HybridService


class FakeClient:
    def __init__(self) -> None:
        self.results = []
        self.claims = []
        self.beats = []

    def claim(self, limit: int = 10, wait_seconds: float = 0):
        self.claims.append((limit, wait_seconds))
        return {"jobs": []}

    def result(self, job_id, state, result=None, error=""):
        self.results.append((job_id, state, result or {}, error))
        return {"ok": True}

    def heartbeat(self, payload):
        self.beats.append(dict(payload))
        return {"ok": True, "pending_jobs": 0}


class FakeService:
    def __init__(self, app) -> None:
        self.app = app
        self.config = app.config.cloud
        self.enabled = True
        self.client = FakeClient()
        self.engine_id = "eng-test"
        self.base_url = "https://hybrid.test"
        self.last_sync_at = 0.0
        self.last_heartbeat_at = 0.0
        self.pending_jobs = 0
        self.last_error = ""
        self.cloud_state = "unknown"

    def sync(self):
        return {"ok": True}

    def cloud_manages(self, account_id):
        return False


def test_a_finished_job_is_never_executed_twice(app, monkeypatch):
    service = FakeService(app)
    engine = HybridEngine(service)
    runs = []
    monkeypatch.setattr(
        engine_module,
        "execute",
        lambda app_, job: (runs.append(job["job_id"]), ("done", {"pong": True}))[1],
    )
    engine._execute({"job_id": "j1", "kind": "ping", "payload": {}})
    engine._execute({"job_id": "j1", "kind": "ping", "payload": {}})
    assert runs == ["j1"]
    assert [item[0] for item in service.client.results] == ["j1", "j1"]
    assert local_state(app, "j1") == "done"
    assert local_result(app, "j1")["pong"] is True


def test_an_interrupted_side_effect_becomes_unknown_result(app, monkeypatch):
    service = FakeService(app)
    engine = HybridEngine(service)
    monkeypatch.setattr(
        engine_module,
        "execute",
        lambda app_, job: (_ for _ in ()).throw(AssertionError("must not re-run")),
    )
    mark_job(app, "j2", "bot_update", "running")
    engine._execute({"job_id": "j2", "kind": "bot_update", "payload": {}})
    assert local_state(app, "j2") == "unknown_result"
    assert service.client.results[0][1] == "unknown_result"


def test_an_interrupted_idempotent_job_is_retried(app, monkeypatch):
    service = FakeService(app)
    engine = HybridEngine(service)
    calls = []
    monkeypatch.setattr(
        engine_module,
        "execute",
        lambda app_, job: (calls.append(job["job_id"]), ("done", {}))[1],
    )
    mark_job(app, "j3", "channel_post", "running")
    engine._execute({"job_id": "j3", "kind": "channel_post", "payload": {}})
    assert calls == ["j3"]
    assert local_state(app, "j3") == "done"


def test_a_failing_job_is_reported_as_failed_and_not_retried(app, monkeypatch):
    service = FakeService(app)
    engine = HybridEngine(service)

    def explode(app_, job):
        raise RuntimeError("telegram is down")

    monkeypatch.setattr(engine_module, "execute", explode)
    engine._execute({"job_id": "j4", "kind": "bot_update", "payload": {}})
    assert local_state(app, "j4") == "failed"
    assert service.client.results[0][1] == "failed"
    assert "telegram is down" in service.client.results[0][2]["error"]


def test_a_worker_that_answers_at_once_falls_back_to_the_plain_interval(app):
    """An edge without long polling must not turn into a one-second poll loop."""
    service = FakeService(app)
    engine = HybridEngine(service)
    engine.cfg = replace(
        app.config.cloud, claim_wait_seconds=2.0, request_timeout=15.0
    )
    assert engine._claim_wait() == 2.0
    assert engine._drain() is False
    assert engine._held is False
    assert engine._pause() >= 1.0


def test_a_held_claim_keeps_the_short_pause(app):
    """A request the edge held open earns the short gap between claims."""
    service = FakeService(app)
    engine = HybridEngine(service)
    engine.cfg = replace(
        app.config.cloud, claim_wait_seconds=0.4, request_timeout=15.0
    )
    inner = service.client.claim

    def slow_claim(limit: int = 10, wait_seconds: float = 0):
        time.sleep(0.3)
        return inner(limit, wait_seconds)

    service.client.claim = slow_claim  # type: ignore[method-assign]
    assert engine._drain() is False
    assert engine._held is True
    assert engine._pause() == engine.cfg.claim_interval_seconds


def test_the_cloud_client_never_uses_the_windows_system_proxy():
    """A dead local tunnel proxy must not make the Worker look unreachable."""
    opener = direct_opener()
    # Either the handler is gone entirely (a direct connection) or it carries
    # an empty proxy map; both mean the registry proxy is never consulted.
    handlers = [
        item for item in opener.handlers if isinstance(item, urllib.request.ProxyHandler)
    ]
    assert all(not item.proxies for item in handlers)


def test_the_heartbeat_keeps_beating_while_a_claim_blocks(app):
    """Presence lives on its own thread: a blocked job cannot hide the engine."""
    service = FakeService(app)
    engine = HybridEngine(service)
    engine.cfg = replace(
        app.config.cloud,
        heartbeat_seconds=1.0,
        claim_interval_seconds=0.1,
        claim_wait_seconds=0.0,
    )
    import threading

    release = threading.Event()

    def blocking_claim(limit: int = 10, wait_seconds: float = 0):
        release.wait(1.0)
        return {"jobs": []}

    service.client.claim = blocking_claim  # type: ignore[method-assign]
    engine.start()
    try:
        time.sleep(2.6)
        assert len(service.client.beats) >= 2
        assert engine.stats()["running"] is True
    finally:
        release.set()
        engine.stop()


def test_a_slow_first_sync_never_blocks_the_engine_loop(app):
    """A cloud that stalls at boot must not look like a hung engine.

    Owner's PC: six webhook calls time out for about five minutes at startup;
    the loop then never wrote ``data/engine-alive.json`` and the five-minute
    Windows watchdog killed a healthy engine over and over.
    """
    import threading

    service = FakeService(app)
    engine = HybridEngine(service)
    engine.cfg = replace(
        app.config.cloud, heartbeat_seconds=30.0, claim_interval_seconds=0.05
    )
    release = threading.Event()

    def blocked_sync():
        release.wait(5.0)
        return {"ok": True}

    service.sync = blocked_sync  # type: ignore[method-assign]
    engine.start()
    try:
        alive = app.config.data_dir / "engine-alive.json"
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not alive.exists():
            time.sleep(0.05)
        assert alive.exists()
        assert engine.stats()["running"] is True
    finally:
        release.set()
        engine.stop()


def test_a_cycle_that_never_returns_is_reported_as_stalled(app):
    service = FakeService(app)
    engine = HybridEngine(service)
    engine.cfg = replace(app.config.cloud, heartbeat_seconds=5.0)
    engine._last_cycle_at -= 1000.0
    engine._watchdog()
    assert engine._stalled_since is not None
    assert service.last_error == "engine cycle stalled"
    # A later healthy cycle clears the flag again.
    engine._last_cycle_at = time.monotonic()
    engine._watchdog()
    assert engine._stalled_since is None


def test_the_service_is_inert_without_cloud_settings(app):
    service = HybridService(app)
    assert service.enabled is False
    assert service.cloud_manages(5) is False
    status = service.status()
    assert status["enabled"] is False
    assert status["cloud_state"] == "disabled"


def test_a_failed_sync_backs_off_instead_of_retrying_every_loop_turn(app):
    """The 3-second loop must not hammer an unreachable Worker."""
    service = FakeService(app)
    engine = HybridEngine(service)
    service.last_sync_at = 0.0
    service.last_sync_attempt_at = time.time()
    service.sync_failures = 3
    assert engine._sync_due() is False
    # After the stretched gap (300s interval, 30*2^3 = 240s -> 300s) it is due.
    service.last_sync_attempt_at = time.time() - 301
    assert engine._sync_due() is True
    # A healthy sync returns to the normal interval.
    service.sync_failures = 0
    service.last_sync_attempt_at = time.time() - 10
    assert engine._sync_due() is False


def test_sync_failures_are_counted_and_reset_on_success(app, monkeypatch):
    from mpp.hybrid.client import CloudClientError

    service = HybridService(app)
    service.enabled = True
    service.client = FakeClient()

    def boom(_payload):
        raise CloudClientError("/engine/sync unreachable: getaddrinfo failed")

    service.client.sync = boom
    for _ in range(3):
        try:
            service.sync()
        except CloudClientError:
            pass
    assert service.sync_failures == 3
    assert service.cloud_state == "offline"
    assert service.last_sync_attempt_at > 0

    service.client.sync = lambda _payload: {"ok": True, "bots": []}
    service.sync()
    assert service.sync_failures == 0
    assert service.cloud_state == "online"


def test_webhook_failures_are_cooled_down_but_a_real_failure_stays_logged(
    app, monkeypatch
):
    """A healthy sync stays quiet; a real setWebhook failure still warns once."""
    import mpp.hybrid.service as service_module

    class _Log:
        def __init__(self) -> None:
            self.messages: list[tuple[str, str]] = []

        def warning(self, message, *args):
            self.messages.append(("warning", message % args if args else message))

        def info(self, message, *args):
            self.messages.append(("info", message % args if args else message))

        def debug(self, message, *args):
            self.messages.append(("debug", message % args if args else message))

        def exception(self, message, *args):
            self.messages.append(("exception", message % args if args else message))

    fake_log = _Log()
    monkeypatch.setattr(service_module, "log", fake_log)
    service = HybridService(app)
    bots = [
        {
            "account_id": 5,
            "webhook_url": "https://hybrid.test/tg/abc/webhook",
            "secret_token": "secret",
            "enabled": True,
        }
    ]

    class _Adapter:
        def call(self, method, fields=None):
            return {"ok": True}

    monkeypatch.setattr(service, "_adapter", lambda account_id: _Adapter())
    monkeypatch.setattr(service, "_save_managed", lambda: None)

    def fail(_adapter, _method, _fields):
        raise RuntimeError("the required local tunnel listener is not reachable")

    monkeypatch.setattr(service, "_call_with_retry", fail)
    service._apply_webhooks(bots)
    service._apply_webhooks(bots)
    warnings = [
        text for level, text in fake_log.messages
        if level == "warning" and "could not set the webhook" in text
    ]
    assert len(warnings) == 1, "the same failure must not repeat every sync"

    fake_log.messages.clear()
    monkeypatch.setattr(
        service, "_call_with_retry", lambda adapter, method, fields: {"ok": True}
    )
    service._apply_webhooks(bots)
    service._apply_webhooks(bots)
    assert not [
        text for _level, text in fake_log.messages
        if "could not set the webhook" in text
    ]
    ok_lines = [
        text for _level, text in fake_log.messages
        if "answers through the cloud webhook" in text
    ]
    assert len(ok_lines) == 1, "a healthy sync must not log a line every five minutes"

    fake_log.messages.clear()
    monkeypatch.setattr(service, "_call_with_retry", fail)
    service._apply_webhooks(bots)
    assert len([
        text for level, text in fake_log.messages
        if level == "warning" and "could not set the webhook" in text
    ]) == 1
