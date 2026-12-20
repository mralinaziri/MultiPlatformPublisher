"""Safe heavy-work limits for the 512 MB server and PC-helper coordination."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from mpp.config import (
    CoordinationConfig,
    DownloaderConfig,
    HeavyWorkConfig,
    load_config,
)
from mpp.coordination import (
    Coordinator,
    claim_helper_task,
    enqueue_helper_task,
    finish_helper_task,
    helper_queue_stats,
)
from mpp.downloader import (
    DownloadedFile,
    HeavyWorkDeferred,
    MediaDownloader,
)
from mpp.heavy_work import HeavyWorkGate, story_limit_problem


def _clean_heavy_env(monkeypatch):
    for name in (
        "MPP_HEAVY_WORK",
        "MPP_HEAVY_MAX_CONCURRENT",
        "MPP_HEAVY_MAX_DOWNLOAD_MB",
        "MPP_HEAVY_DOWNLOAD_TIMEOUT_SECONDS",
        "MPP_HEAVY_MAX_STORY_MB",
        "MPP_HEAVY_MAX_STORY_PIXELS",
        "MPP_HEAVY_STORY_TIMEOUT_SECONDS",
        "MPP_PRIMARY_URL",
        "MPP_HELPER_TOKEN",
        "MPP_HELPER_POLL_SECONDS",
        "MPP_HELPER_LEASE_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


# ------------------------------------------------------------------- config
def test_safe_mode_is_parsed_and_limits_are_clamped(tmp_path, monkeypatch):
    _clean_heavy_env(monkeypatch)
    monkeypatch.setenv("MPP_HEAVY_WORK", "safe")
    monkeypatch.setenv("MPP_HEAVY_MAX_DOWNLOAD_MB", "999")
    monkeypatch.setenv("MPP_HEAVY_MAX_CONCURRENT", "0")
    monkeypatch.setenv("MPP_HEAVY_DOWNLOAD_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("MPP_HEAVY_MAX_STORY_MB", "999")
    monkeypatch.setenv("MPP_HEAVY_MAX_STORY_PIXELS", "5")
    monkeypatch.setenv("MPP_HEAVY_STORY_TIMEOUT_SECONDS", "9999")
    config = load_config(root=tmp_path)
    assert config.heavy_work.enabled is True
    assert config.heavy_work.effective_mode == "safe"
    assert config.heavy_work.max_download_mb == 50
    assert config.heavy_work.max_concurrent == 1
    assert config.heavy_work.download_timeout_seconds == 5.0
    assert config.heavy_work.max_story_mb == 50.0
    assert config.heavy_work.max_story_pixels == 100_000
    assert config.heavy_work.story_timeout_seconds == 300.0

    monkeypatch.setenv("MPP_HEAVY_WORK", "off")
    assert load_config(root=tmp_path).heavy_work.effective_mode == "off"
    monkeypatch.setenv("MPP_HEAVY_WORK", "full")
    assert load_config(root=tmp_path).heavy_work.effective_mode == "full"


def test_coordination_env_is_read(tmp_path, monkeypatch):
    _clean_heavy_env(monkeypatch)
    monkeypatch.setenv("MPP_PRIMARY_URL", "http://78.154.103.30:13182/")
    monkeypatch.setenv("MPP_HELPER_TOKEN", "token-value-not-logged")
    monkeypatch.setenv("MPP_HELPER_POLL_SECONDS", "2")
    monkeypatch.setenv("MPP_HELPER_LEASE_SECONDS", "99999")
    config = load_config(root=tmp_path)
    assert config.coordination.primary_url == "http://78.154.103.30:13182"
    assert config.coordination.helper_token == "token-value-not-logged"
    assert config.coordination.poll_seconds == 2.0
    assert config.coordination.claim_lease_seconds == 900


def test_panel_script_defaults_to_safe_mode_not_off():
    root = Path(__file__).resolve().parents[1]
    script = (root / "deploy/panel/start-panel.sh").read_text(encoding="utf-8")
    assert 'export MPP_HEAVY_WORK="${MPP_HEAVY_WORK:-safe}"' in script
    assert "MPP_HEAVY_MAX_DOWNLOAD_MB" in script


# --------------------------------------------------------------- downloader
def test_safe_mode_refuses_a_download_over_the_size_cap(tmp_path):
    heavy = HeavyWorkConfig(mode="safe", max_download_mb=1)
    config = DownloaderConfig(directory=str(tmp_path / "dl"), max_mb=50)
    downloader = MediaDownloader(tmp_path, config, heavy_config=heavy)
    downloader._http = lambda url: iter([b"x" * (2 * 1024 * 1024)])
    with pytest.raises(HeavyWorkDeferred) as failure:
        asyncio.run(downloader.fetch("https://example.com/big.mp4"))
    assert "سقف امن" in str(failure.value)
    assert list((tmp_path / "dl").glob("*")) == []


def test_safe_mode_refuses_while_the_single_slot_is_busy(tmp_path):
    heavy = HeavyWorkConfig(mode="safe", max_download_mb=10)
    gate = HeavyWorkGate(heavy)
    assert gate.try_acquire() is True
    downloader = MediaDownloader(
        tmp_path,
        DownloaderConfig(directory=str(tmp_path / "dl")),
        heavy_config=heavy,
        heavy_gate=gate,
    )
    downloader._http = lambda url: iter([b"data"])
    with pytest.raises(HeavyWorkDeferred) as failure:
        asyncio.run(downloader.fetch("https://example.com/a.jpg"))
    assert "کار سنگین دیگر" in str(failure.value)
    gate.release()
    assert gate.active == 0


def test_safe_mode_stops_a_download_that_exceeds_the_time_limit(tmp_path):
    import time as time_module

    def slow_stream(url):
        def iterator():
            time_module.sleep(1.3)
            yield b"late"

        return iterator()

    heavy = HeavyWorkConfig(
        mode="safe", max_download_mb=10, download_timeout_seconds=1.0
    )
    downloader = MediaDownloader(
        tmp_path,
        DownloaderConfig(directory=str(tmp_path / "dl"), timeout_seconds=60.0),
        heavy_config=heavy,
    )
    downloader._http = slow_stream
    with pytest.raises(HeavyWorkDeferred) as failure:
        asyncio.run(downloader.fetch("https://example.com/slow.jpg"))
    assert "سقف زمان" in str(failure.value)
    assert downloader.heavy_gate.active == 0


def test_full_mode_keeps_the_configured_limit(tmp_path):
    downloader = MediaDownloader(
        tmp_path,
        DownloaderConfig(directory=str(tmp_path / "dl"), max_mb=50),
        heavy_config=HeavyWorkConfig(mode="full", max_download_mb=10),
    )
    assert downloader.effective_max_mb == 50
    downloader._http = lambda url: iter([b"hello"])
    item = asyncio.run(downloader.fetch("https://example.com/a.jpg"))
    assert item.size == 5


# -------------------------------------------------------------------- story
def test_story_size_and_pixel_limits(tmp_path):
    media = tmp_path / "big.jpg"
    with media.open("wb") as handle:
        handle.truncate(2 * 1024 * 1024)
    heavy = HeavyWorkConfig(mode="safe", max_story_mb=1.0)
    reason = story_limit_problem(
        [(str(media), "image/jpeg", 2 * 1024 * 1024, 10, 10)], heavy
    )
    assert reason and "MB" in reason

    pixel_heavy = HeavyWorkConfig(mode="safe", max_story_pixels=1_000_000)
    reason = story_limit_problem(
        [(str(media), "image/jpeg", 100, 2000, 1999)], pixel_heavy
    )
    assert reason and "pixels" in reason

    # Full mode has no safe ceiling and off mode is refused earlier.
    assert story_limit_problem(
        [(str(media), "image/jpeg", 2 * 1024 * 1024, 2000, 1999)],
        HeavyWorkConfig(mode="full"),
    ) is None


def test_story_over_the_safe_limit_goes_to_review_and_busy_slot_stays_pending(
    app, source_id, tmp_path
):
    from mpp.core import Route
    from mpp.core.content_engine import IncomingMedia
    from mpp.database import Account, Delivery, Destination

    with app.db.session() as session:
        account = (
            session.query(Account).filter(Account.platform == "mock").first()
        )
        destination = (
            session.query(Destination)
            .filter(Destination.external_id == "@mock-channel")
            .first()
        )
        assert account is not None and destination is not None
        account_id, destination_id = account.id, destination.id

    blob = b"x" * 4096
    result = app.content.ingest(
        __import__("mpp.core", fromlist=["IncomingMessage"]).IncomingMessage(
            source_id=source_id,
            source_message_id="heavy-story-1",
            date=__import__("mpp.database.clock", fromlist=["utcnow"]).utcnow(),
            text="story",
            media=[IncomingMedia(blob, "s.jpg", "image/jpeg", 10, 10)],
        )
    )
    app.queue.enqueue(result.message_id, [Route(destination_id, "story")])
    claimed = app.queue.claim_next(account_id)
    assert claimed is not None
    heavy = HeavyWorkConfig(mode="safe", max_story_mb=0.001)
    app.delivery.heavy_limits = heavy
    app.delivery.heavy_gate = HeavyWorkGate(heavy)
    assert asyncio.run(app.delivery.process(claimed)) == "needs_manager_review"
    with app.db.session() as session:
        delivery = session.get(Delivery, claimed.delivery_id)
        assert delivery.status == "needs_manager_review"
        assert delivery.last_error_code == "HEAVY_WORK_LIMIT"

    # A busy heavy slot puts a normal story back into the queue.
    result2 = app.content.ingest(
        __import__("mpp.core", fromlist=["IncomingMessage"]).IncomingMessage(
            source_id=source_id,
            source_message_id="heavy-story-2",
            date=__import__("mpp.database.clock", fromlist=["utcnow"]).utcnow(),
            text="story two",
            media=[IncomingMedia(blob, "s.jpg", "image/jpeg", 10, 10)],
        )
    )
    app.queue.enqueue(result2.message_id, [Route(destination_id, "story")])
    claimed2 = app.queue.claim_next(account_id)
    assert claimed2 is not None
    safe = HeavyWorkConfig(mode="safe")
    gate = HeavyWorkGate(safe)
    app.delivery.heavy_limits = safe
    app.delivery.heavy_gate = gate
    assert gate.try_acquire() is True
    assert asyncio.run(app.delivery.process(claimed2)) == "pending"
    gate.release()
    with app.db.session() as session:
        delivery = session.get(Delivery, claimed2.delivery_id)
        assert delivery.status == "pending"


# ----------------------------------------------------------- helper queue
def test_helper_tasks_are_claimed_once_by_one_worker(app):
    first = enqueue_helper_task(app.db, "https://example.com/a.mp4", 123)
    second = enqueue_helper_task(app.db, "https://example.com/b.mp3", 456, audio_only=True)
    assert first != second

    claimed_a = claim_helper_task(app.db, "pc-a")
    claimed_b = claim_helper_task(app.db, "pc-b")
    assert claimed_a is not None and claimed_b is not None
    assert {claimed_a["id"], claimed_b["id"]} == {first, second}
    assert claim_helper_task(app.db, "pc-c") is None

    assert finish_helper_task(app.db, first, ok=True, size_bytes=2048) is True
    stats = helper_queue_stats(app.db)
    assert stats["done"] == 1
    assert stats["running"] == 1
    assert stats["queued"] == 0


def test_helper_claim_lease_returns_a_dead_workers_task(app):
    from mpp.database.clock import utcnow
    from datetime import timedelta

    from mpp.database.models import HeavyDownloadTask

    task_id = enqueue_helper_task(app.db, "https://example.com/a.jpg", 1)
    claimed = claim_helper_task(app.db, "pc-dead")
    assert claimed and claimed["id"] == task_id
    with app.db.session() as session:
        row = session.get(HeavyDownloadTask, task_id)
        row.lease_until = utcnow() - timedelta(seconds=10)
        session.commit()
    again = claim_helper_task(app.db, "pc-new")
    assert again and again["id"] == task_id
    assert again["attempts"] == 2


def test_admin_bot_defers_a_heavy_download_to_the_helper_queue(app, tmp_path):
    from mpp.admin import AdminBot

    class _Deferring:
        config = DownloaderConfig(directory=str(tmp_path))

        async def fetch(self, url, *, audio_only=False):
            raise HeavyWorkDeferred("حجم فایل از سقف امن سرور بیشتر است")

    app.downloader = _Deferring()
    bot = AdminBot("token", [1], app)
    sent: list[str] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        sent.append(text)

    bot.send = fake_send  # type: ignore[method-assign]
    asyncio.run(bot.handle_update({
        "message": {
            "chat": {"id": 1}, "from": {"id": 1},
            "text": "https://example.com/big.mp4",
        }
    }))
    stats = helper_queue_stats(app.db)
    assert stats["queued"] == 1
    assert any("کامپیوتر" in text for text in sent)


# ---------------------------------------------------------- helper mode
def test_pc_helper_pauses_local_forwarding_but_server_stays_primary(app):
    from mpp.core import Route
    from mpp.database import Destination
    from mpp.coordination import Coordinator as Coord
    from tests.conftest import ingest

    app.coordination = Coord(
        CoordinationConfig(primary_url="http://primary.test"), app=app
    )
    assert app.coordination.helper is True
    assert app._publish_allowed() is False

    with app.db.session() as session:
        destination = session.query(Destination).first()
        account_id = destination.assigned_account_id
        destination_id = destination.id
    # A pending delivery on the PC copy is never claimed while the server owns
    # the queue, so the same post cannot be forwarded twice.
    result = ingest(app, _first_source(app), text="hello", suffix="helper-1")
    app.queue.enqueue(result.message_id, [Route(destination_id, "channel_post")])
    assert asyncio.run(app.scheduler.run_tick()) == 0
    claimed = app.queue.claim_next(account_id)
    assert claimed is not None

    # The server (no primary_url) still publishes.
    server = replace(app.config, coordination=CoordinationConfig())
    app.config = server
    app.coordination = Coord(server.coordination, app=app)
    assert app.coordination.helper is False
    assert app._publish_allowed() is True


def _first_source(app) -> int:
    from mpp.database import Source

    with app.db.session() as session:
        return int(session.query(Source).first().id)


def test_helper_step_downloads_sends_and_reports(tmp_path):
    file_path = tmp_path / "clip.mp4"
    file_path.write_bytes(b"video")

    class _Downloader:
        heavy_work = True

        async def fetch(self, url, *, audio_only=False):
            return DownloadedFile(
                path=file_path, title="clip", kind="video",
                mime="video/mp4", size=5,
            )

    sent: list[tuple] = []

    class _Bot:
        async def send_media(self, chat_id, path, *, kind="document", caption=""):
            sent.append((chat_id, Path(path).name, kind, caption))
            return 1

    fake_app = SimpleNamespace(
        downloader=_Downloader(),
        admin_bot=_Bot(),
    )
    coord = Coordinator(CoordinationConfig(primary_url="http://primary.test"), fake_app)
    calls: list[tuple] = []
    responses = [
        {"ok": True, "task": {
            "id": 7, "url": "https://example.com/clip.mp4",
            "chat_id": "123", "audio_only": False,
        }},
        {"ok": True, "updated": True},
    ]

    def fake_request(method, path, payload=None):
        calls.append((method, path, payload))
        return responses.pop(0)

    coord._request = fake_request  # type: ignore[method-assign]
    assert coord._step() is True
    assert sent == [("123", "clip.mp4", "video", "clip\n1 KB")]
    assert calls[1][1] == "/api/helper/result"
    assert calls[1][2]["ok"] is True
    assert calls[1][2]["size_bytes"] == 5
    assert not file_path.exists()


def test_health_reports_role_and_safe_heavy_mode(app):
    from mpp.server import health_payload

    app.config = replace(
        app.config, heavy_work=HeavyWorkConfig(mode="safe")
    )
    status, payload = health_payload(app)
    assert status == 200
    assert payload["coordination"]["role"] == "primary"
    assert payload["coordination"]["accepts_helpers"] is True
    assert payload["coordination"]["heavy_mode"] == "safe"
    assert "token" not in str(payload["coordination"]).lower()

    app.coordination = Coordinator(
        CoordinationConfig(primary_url="http://primary.test"), app=app
    )
    _, payload = health_payload(app)
    assert payload["coordination"]["role"] == "helper"
    assert payload["coordination"]["accepts_helpers"] is False
