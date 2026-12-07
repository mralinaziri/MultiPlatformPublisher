from __future__ import annotations

import time
from dataclasses import replace

import mpp.hybrid.engine as engine_module
from mpp.hybrid.engine import HybridEngine, local_result, local_state, mark_job
from mpp.hybrid.service import HybridService


class FakeClient:
    def __init__(self) -> None:
        self.results = []
        self.claims = []

    def claim(self, limit: int = 10, wait_seconds: float = 0):
        self.claims.append((limit, wait_seconds))
        return {"jobs": []}

    def result(self, job_id, state, result=None, error=""):
        self.results.append((job_id, state, result or {}, error))
        return {"ok": True}

    def heartbeat(self, payload):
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


def test_the_service_is_inert_without_cloud_settings(app):
    service = HybridService(app)
    assert service.enabled is False
    assert service.cloud_manages(5) is False
    status = service.status()
    assert status["enabled"] is False
    assert status["cloud_state"] == "disabled"
