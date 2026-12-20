"""Memory/disk limits for the 512 MB / 1 GB Linux panel profile."""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from sqlalchemy import text

from mpp.config import load_config
from mpp.dashboard import BoundedThreadingHTTPServer, DashboardServer
from mpp.database import Database
from mpp.logging_setup import configure_logging, prune_rotated_logs
from mpp.server import cleanup_runtime_files

ROOT = Path(__file__).resolve().parents[1]


def test_config_reads_optimization_env_and_clamps_values(tmp_path, monkeypatch):
    for name in ("MPP_LOG_LEVEL", "MPP_LOG_MAX_BYTES", "MPP_LOG_BACKUP_COUNT",
                 "MPP_BACKUP_KEEP_DAILY", "MPP_BACKUP_KEEP_WEEKLY",
                 "MPP_WEB_MAX_WORKERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MPP_WEB_TOKEN", "test-web-token-0123456789abcdef")
    monkeypatch.setenv("MPP_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("MPP_LOG_MAX_BYTES", "2000000")
    monkeypatch.setenv("MPP_LOG_BACKUP_COUNT", "2")
    monkeypatch.setenv("MPP_BACKUP_KEEP_DAILY", "2")
    monkeypatch.setenv("MPP_BACKUP_KEEP_WEEKLY", "1")
    monkeypatch.setenv("MPP_WEB_MAX_WORKERS", "6")
    config = load_config(root=tmp_path)
    assert config.heavy_work.enabled is True
    assert config.logging.max_bytes == 2_000_000
    assert config.logging.backup_count == 2
    assert config.backup.keep_daily == 2
    assert config.backup.keep_weekly == 1
    assert config.web.max_workers == 6

    monkeypatch.setenv("MPP_LOG_MAX_BYTES", "10")
    monkeypatch.setenv("MPP_LOG_BACKUP_COUNT", "999")
    monkeypatch.setenv("MPP_BACKUP_KEEP_DAILY", "0")
    monkeypatch.setenv("MPP_BACKUP_KEEP_WEEKLY", "999")
    monkeypatch.setenv("MPP_WEB_MAX_WORKERS", "999")
    clamped = load_config(root=tmp_path)
    assert clamped.logging.max_bytes == 250_000
    assert clamped.logging.backup_count == 20
    assert clamped.backup.keep_daily == 1
    assert clamped.backup.keep_weekly == 52
    assert clamped.web.max_workers == 32
    monkeypatch.setenv("MPP_WEB_MAX_WORKERS", "0")
    assert load_config(root=tmp_path).web.max_workers == 1


def test_prune_rotated_logs_removes_only_extra_numbered_files(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    for name in ("mpp.log", "mpp.log.1", "mpp.log.2", "mpp.log.5", "mpp.log.old", "other.log"):
        (log_dir / name).write_text("x", encoding="utf-8")
    removed = prune_rotated_logs(log_dir, 2)
    assert removed == 1
    remaining = {p.name for p in log_dir.iterdir()}
    assert "mpp.log.5" not in remaining
    assert {"mpp.log", "mpp.log.1", "mpp.log.2", "mpp.log.old", "other.log"} <= remaining


def test_rotating_log_is_bounded_by_max_bytes_and_backup_count(tmp_path):
    log_dir = tmp_path / "logs"
    redaction = configure_logging("INFO", log_dir, 64_000, 1, secrets=[])
    logger = logging.getLogger("mpp.test.rotation")
    try:
        logger.info("line %s", "x" * 500)
        for index in range(1200):
            logger.info("entry %d %s", index, "y" * 300)
        for handler in logging.getLogger().handlers:
            handler.flush()
    finally:
        root = logging.getLogger()
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
    files = sorted(p.name for p in log_dir.glob("mpp.log*"))
    assert files == ["mpp.log", "mpp.log.1"]
    assert all((log_dir / name).stat().st_size <= 64_000 for name in files)
    assert redaction is not None


def test_sqlite_uses_small_bounded_pool_and_cache(tmp_path):
    db = Database(f"sqlite:///{(tmp_path / 'x.db').as_posix()}")
    try:
        with db.session() as session:
            cache = session.execute(text("PRAGMA cache_size")).scalar()
            temp_store = session.execute(text("PRAGMA temp_store")).scalar()
        assert int(cache) == -2048
        assert int(temp_store) == 1  # FILE
        assert db.engine.pool.size() == 4
        assert db.engine.pool._max_overflow == 6
        assert db.engine.pool.size() + db.engine.pool._max_overflow == 10
    finally:
        db.dispose()


def test_bounded_http_server_rejects_extra_workers_with_503():
    release = threading.Event()

    class SlowHandler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            release.wait(2.0)
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = BoundedThreadingHTTPServer(("127.0.0.1", 0), SlowHandler, max_workers=1)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def first_request() -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            chunks = []
            while True:
                part = sock.recv(4096)
                if not part:
                    break
                chunks.append(part)
            return b"".join(chunks)

    first = []
    worker = threading.Thread(target=lambda: first.append(first_request()), daemon=True)
    worker.start()
    try:
        time.sleep(0.2)
        with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            response = sock.recv(4096)
        assert response.startswith(b"HTTP/1.1 503")
        release.set()
        worker.join(timeout=3)
        assert first
        assert first[0].startswith((b"HTTP/1.0 200", b"HTTP/1.1 200"))
    finally:
        release.set()
        httpd.shutdown()
        httpd.server_close()


def test_dashboard_uses_configured_worker_cap(app):
    server = DashboardServer(app, host="127.0.0.1", port=0, max_workers=3)
    assert server.max_workers == 3
    httpd = server._make_server()
    try:
        assert isinstance(httpd, BoundedThreadingHTTPServer)
        assert httpd.max_workers == 3
    finally:
        httpd.server_close()


def test_cleanup_runtime_files_removes_only_stale_artifacts(app, tmp_path):
    # Older than the 12-hour download TTL and the 1-hour temp/backup rules.
    old = time.time() - 14 * 3600
    temp_dir = app.temp.root
    stale_temp = temp_dir / "old.tmp"
    fresh_temp = temp_dir / "new.tmp"
    stale_temp.write_bytes(b"old")
    fresh_temp.write_bytes(b"new")
    os.utime(stale_temp, (old, old))

    download_dir = app.downloader.directory
    download_dir.mkdir(parents=True, exist_ok=True)
    stale_dl = download_dir / "dl-old.bin"
    stale_dl.write_bytes(b"old")
    os.utime(stale_dl, (old, old))

    app.backups.keep_daily = 1
    app.backups.keep_weekly = 0
    backup_dir = app.config.backup.dir
    backup_dir.mkdir(parents=True, exist_ok=True)
    for index in range(3):
        path = backup_dir / f"mpp-2026010{index}-000000-old.enc"
        path.write_bytes(b"enc")
        os.utime(path, (old + index, old + index))

    stale_root_tmp = app.config.data_dir / "leftover.tmp"
    stale_root_tmp.write_bytes(b"tmp")
    os.utime(stale_root_tmp, (old, old))

    removed = cleanup_runtime_files(app)
    assert removed["temp"] == 1
    assert removed["downloads"] == 1
    assert removed["backups"] == 2
    assert removed["stale_tmp"] == 1
    assert not stale_temp.exists()
    assert fresh_temp.exists()
    assert not stale_dl.exists()
    assert not stale_root_tmp.exists()
    assert len(list(backup_dir.glob("mpp-*.enc"))) == 1


def test_panel_script_sets_memory_and_disk_limits():
    script = (ROOT / "deploy/panel/start-panel.sh").read_text(encoding="utf-8")
    for needle in (
        'MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"',
        "PYTHONDONTWRITEBYTECODE=1",
        "ulimit -c 0",
        'MPP_WEB_MAX_WORKERS="${MPP_WEB_MAX_WORKERS:-6}"',
        'MPP_LOG_MAX_BYTES="${MPP_LOG_MAX_BYTES:-2000000}"',
        'MPP_LOG_BACKUP_COUNT="${MPP_LOG_BACKUP_COUNT:-2}"',
        'MPP_BACKUP_KEEP_DAILY="${MPP_BACKUP_KEEP_DAILY:-2}"',
        'MPP_BACKUP_KEEP_WEEKLY="${MPP_BACKUP_KEEP_WEEKLY:-1}"',
        'MPP_HEAVY_WORK="${MPP_HEAVY_WORK:-safe}"',
        "CODE\" -eq 137",
        "restarting in ${BACKOFF}s",
        "${PORT:-${SERVER_PORT:-8765}}",
    ):
        assert needle in script


def test_heavy_work_defaults_on_and_env_can_disable_it(tmp_path, monkeypatch):
    monkeypatch.delenv("MPP_HEAVY_WORK", raising=False)
    assert load_config(root=tmp_path).heavy_work.enabled is True
    monkeypatch.setenv("MPP_HEAVY_WORK", "0")
    assert load_config(root=tmp_path).heavy_work.enabled is False
    monkeypatch.setenv("MPP_HEAVY_WORK", "1")
    assert load_config(root=tmp_path).heavy_work.enabled is True


def test_media_downloader_is_blocked_in_light_mode(tmp_path):
    import asyncio

    from mpp.config import DownloaderConfig
    from mpp.downloader import DownloadError, MediaDownloader

    downloader = MediaDownloader(
        tmp_path,
        DownloaderConfig(enabled=True, directory=str(tmp_path / "dl")),
        heavy_work=False,
    )
    try:
        asyncio.run(downloader.fetch("https://example.com/a.jpg"))
    except DownloadError as exc:
        assert "MPP_HEAVY_WORK" in str(exc)
    else:
        raise AssertionError("light mode must refuse media downloads")
    assert not (tmp_path / "dl").exists()


def test_story_image_processing_is_disabled_in_light_mode():
    from mpp.platforms.contract import ContentPayload
    from mpp.platforms.engines import TelegramPlatformAdapter

    adapter = TelegramPlatformAdapter(heavy_work=False)
    media = adapter.transform_media(ContentPayload(text="hello"), "story")
    assert media.paths == ()
    assert media.note == "heavy-work-disabled"
    assert media.operation == "story"


def test_hybrid_auto_sync_is_skipped_in_light_mode():
    from types import SimpleNamespace

    from mpp.config import HeavyWorkConfig
    from mpp.hybrid.engine import HybridEngine

    class FakeService:
        def __init__(self, app):
            self.app = app
            self.config = SimpleNamespace()
            self.synced = 0

        def sync(self):
            self.synced += 1

    app = SimpleNamespace(
        config=SimpleNamespace(heavy_work=HeavyWorkConfig(enabled=False))
    )
    service = FakeService(app)
    engine = HybridEngine(service)
    assert engine.heavy_work is False
    engine._schedule_sync()
    assert service.synced == 0
    assert engine._syncing is False


def test_auto_backup_is_skipped_in_light_mode(app):
    from dataclasses import replace

    from mpp.config import HeavyWorkConfig

    app.config = replace(app.config, heavy_work=HeavyWorkConfig(enabled=False))
    assert app.maybe_auto_backup() is None


def test_panel_bundle_skips_desktop_and_studio_code(tmp_path):
    import importlib.util
    import tarfile

    from tests.test_linux_deploy import _make_trees

    module_path = ROOT / "scripts/linux/make_server_bundle.py"
    spec = importlib.util.spec_from_file_location("mpp_bundle_opt_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    project, live = _make_trees(tmp_path)
    (project / "mpp" / "studio").mkdir(parents=True)
    (project / "mpp" / "studio" / "window.py").write_text("# gui\n", encoding="utf-8")
    (project / "mpp" / "admin" / "assets").mkdir(parents=True)
    (project / "mpp" / "admin" / "assets" / "banner.png").write_bytes(b"png")
    (project / "mpp" / "admin" / "desktop.py").write_text("# desktop\n", encoding="utf-8")
    (project / "mpp" / "admin" / "control_panel.py").write_text("# bot menu\n", encoding="utf-8")
    (project / "deploy" / "panel").mkdir(parents=True)
    (project / "deploy" / "panel" / "start-panel.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (project / "deploy" / "panel" / "requirements.txt").write_text("SQLAlchemy==2.1.9\n", encoding="utf-8")
    (project / "deploy" / "linux" / "prepare_settings.py").write_text(
        (ROOT / "deploy" / "linux" / "prepare_settings.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    out = tmp_path / "panel-opt.tar.gz"
    module.build_bundle(project, live, out, profile="panel")
    with tarfile.open(out) as archive:
        names = set(archive.getnames())
    assert "app/mpp/admin/control_panel.py" in names
    assert "app/mpp/admin/assets/banner.png" in names
    assert not any(n.startswith("app/mpp/studio/") for n in names)
    assert "app/mpp/admin/desktop.py" not in names
