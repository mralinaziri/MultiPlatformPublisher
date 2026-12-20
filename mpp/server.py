"""Unified hosted entry point: Telegram engine + web console + /health.

``python -m mpp run`` stays the local Windows engine (one process, no HTTP).
``python -m mpp serve`` is for a Linux host/panel: it runs the same engine and
also starts the web console and a public, secret-free ``/health`` endpoint in
the same process. The panel supervisor restarts the process if it exits.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from sqlalchemy import text

from . import __version__
from .config import AppConfig

log = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_loopback_host(host: str) -> bool:
    value = (host or "").strip().lower().strip("[]")
    return value in _LOOPBACK_HOSTS or value.startswith("127.")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def web_enabled_for_serve() -> bool:
    """``serve`` starts the web service unless MPP_WEB_ENABLED is false."""
    return _env_bool("MPP_WEB_ENABLED", True)


def heartbeat_snapshot(data_dir: Path, max_age_seconds: float = 120.0) -> dict[str, Any]:
    """Read the engine breadcrumb without exposing paths or secrets."""
    path = data_dir / "engine-alive.json"
    now = time.time()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        return {
            "present": False,
            "fresh": False,
            "stalled": False,
            "age_seconds": None,
            "state": "starting",
        }
    updated = raw.get("updated_at")
    try:
        age = max(0.0, now - float(updated))
    except (TypeError, ValueError):
        return {
            "present": False,
            "fresh": False,
            "stalled": False,
            "age_seconds": None,
            "state": "starting",
        }
    stalled = bool(raw.get("stalled"))
    fresh = age <= max_age_seconds
    return {
        "present": True,
        "fresh": fresh,
        "stalled": stalled,
        "age_seconds": round(age, 1),
        "state": "stalled" if stalled else ("online" if fresh else "stale"),
    }


def health_payload(
    app: Any,
    *,
    require_heartbeat: bool = False,
    max_age_seconds: float = 120.0,
) -> tuple[int, dict[str, Any]]:
    """Return ``(http_status, payload)`` for ``/health``.

    The payload has only operational booleans, version and timing. No token,
    customer, chat id, path or database URL is ever included.
    """
    db_ok = False
    try:
        with app.db.session() as session:
            session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # noqa: BLE001 - a broken database is a health result
        log.warning("health check: database probe failed")
    heartbeat = heartbeat_snapshot(app.config.data_dir, max_age_seconds)
    stopped = False
    try:
        stopped = bool(app.state.is_global_stop())
    except Exception:  # noqa: BLE001 - status must still answer
        stopped = False
    engine_ok = (
        not heartbeat["stalled"]
        and heartbeat["fresh"]
        if require_heartbeat
        else not heartbeat["stalled"]
    )
    ok = bool(db_ok and engine_ok and not stopped)
    if ok:
        status = "ok"
    elif not db_ok:
        status = "database_unavailable"
    elif stopped:
        status = "global_stop"
    elif heartbeat["stalled"]:
        status = "engine_stalled"
    else:
        status = "engine_heartbeat_stale"
    coordination: dict[str, Any] = {}
    try:
        from .coordination import helper_queue_stats

        coordinator = getattr(app, "coordination", None)
        is_helper = bool(coordinator is not None and coordinator.helper)
        heavy = getattr(getattr(app, "config", None), "heavy_work", None)
        coordination = {
            "role": "helper" if is_helper else "primary",
            "accepts_helpers": not is_helper,
            "heavy_mode": heavy.effective_mode if heavy is not None else "full",
            "helper_tasks": helper_queue_stats(app.db),
        }
    except Exception:  # noqa: BLE001 - an optional status block
        coordination = {}
    payload = {
        "ok": ok,
        "status": status,
        "version": __version__,
        "database": {"ok": db_ok},
        "engine": {
            "required": bool(require_heartbeat),
            "state": heartbeat["state"],
            "fresh": heartbeat["fresh"],
            "stalled": heartbeat["stalled"],
            "heartbeat_age_seconds": heartbeat["age_seconds"],
        },
        "coordination": coordination,
        "global_stop": stopped,
        "time": int(time.time()),
    }
    return (200 if ok else 503), payload


def cleanup_runtime_files(app: Any, *, max_age_seconds: float = 3600.0) -> dict[str, int]:
    """Bounded housekeeping for a small host: temp files, downloads, backups.

    Only disposable artefacts are removed. Queued work, messages, media rows,
    audit logs and the database itself are never touched here.
    """
    result = {"temp": 0, "downloads": 0, "backups": 0, "stale_tmp": 0}
    try:
        result["temp"] = int(app.temp.cleanup(older_than_seconds=int(max_age_seconds)))
    except Exception:  # noqa: BLE001 - cleanup must never block startup
        log.warning("temp cleanup failed", exc_info=True)
    try:
        result["downloads"] = int(app.downloader.prune())
    except Exception:  # noqa: BLE001
        log.warning("download cleanup failed", exc_info=True)
    try:
        result["backups"] = int(app.backups.apply_retention())
    except Exception:  # noqa: BLE001
        log.warning("backup retention failed", exc_info=True)
    cutoff = time.time() - max(60.0, float(max_age_seconds))
    removed = 0
    for folder in (app.config.data_dir, app.config.data_dir / "media"):
        try:
            entries = list(folder.glob("*.tmp"))
        except OSError:
            continue
        for path in entries:
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    result["stale_tmp"] = removed
    return result


def _local_heartbeat(app: Any, stop: threading.Event) -> None:
    """Keep engine-alive.json fresh when the cloud hybrid loop is disabled."""
    path = app.config.data_dir / "engine-alive.json"
    while not stop.is_set():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "updated_at": time.time(),
                "heartbeat_ok_at": time.time(),
                "stalled": False,
                "running_jobs": 0,
                "source": "serve",
            }
            temp = path.with_name(path.name + ".tmp")
            temp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            log.warning("could not write the local heartbeat file")
        stop.wait(10.0)


def serve_engine(config: AppConfig, *, live_confirmed: bool = False) -> int:
    """Run engine + optional web console in one process (used by ``mpp serve``)."""
    from .app import App
    from .cli import _run_app
    from .dashboard import DashboardServer
    from .security import SingleInstance, SingleInstanceError

    # The default mutex name is the same one the local Windows engine uses, so
    # a hosted copy cannot share the machine with the live local install. The
    # override exists only for staging/tests on a separate data directory.
    # Worker threads only need a small stack; the 8 MB Linux default is a large
    # virtual reservation on a 512 MB host. Best-effort: the call is process-wide.
    try:
        if threading.stack_size() == 0:
            threading.stack_size(512 * 1024)
    except (ValueError, RuntimeError):
        pass
    instance_name = (
        os.environ.get("MPP_SINGLE_INSTANCE_NAME", "").strip()
        or "Global\\MultiPlatformPublisher"
    )
    instance = SingleInstance(
        instance_name,
        lock_path=config.data_dir / "mpp.lock",
    )
    try:
        acquired = instance.acquire()
    except SingleInstanceError as exc:
        print(f"single-instance lock failed: {exc}")
        return 1
    if not acquired:
        print("another instance is already running")
        return 1

    app: App | None = None
    dashboard: DashboardServer | None = None
    local_heartbeat_stop = threading.Event()
    local_heartbeat_thread: threading.Thread | None = None
    try:
        app = App(config, live_confirmed=bool(live_confirmed))
        # Schema migrations ran in App.__init__; seeding and defaults run here.
        app.init_defaults()
        try:
            cleaned = cleanup_runtime_files(app)
            if any(cleaned.values()):
                log.info("startup cleanup removed %s", cleaned)
        except Exception:  # noqa: BLE001 - cleanup is best-effort
            log.warning("startup cleanup failed", exc_info=True)
        if not app.hybrid.enabled:
            local_heartbeat_thread = threading.Thread(
                target=_local_heartbeat,
                args=(app, local_heartbeat_stop),
                name="mpp-local-heartbeat",
                daemon=True,
            )
            local_heartbeat_thread.start()
        print(f"mode: {app.mode_banner()}", flush=True)
        if not app.config.mock_mode and not app.live_confirmed:
            print(
                "live sending is NOT confirmed: zero sends and no Telegram "
                "polling. Re-run with --confirm-live to publish for real.",
                flush=True,
            )

        if web_enabled_for_serve():
            host = config.web.host
            token = config.web.token
            # DashboardServer enforces the token rule; fail before engine start
            # so a misconfigured public port never runs without protection.
            dashboard = DashboardServer(
                app,
                host=host,
                port=config.web.port,
                access_token=token,
                require_heartbeat=True,
                max_workers=config.web.max_workers,
            )
            base_url = dashboard.start_background().rstrip("/")
            print(f"health: {base_url}/health", flush=True)
            if dashboard.access_token:
                print(
                    f"dashboard: {base_url}/ (open / and sign in with MPP_WEB_TOKEN; "
                    "the token is never printed)",
                    flush=True,
                )
            else:
                print(
                    f"dashboard: {base_url}/ (loopback only, no login token configured)",
                    flush=True,
                )
        else:
            log.info("web console is disabled by MPP_WEB_ENABLED=false")

        print("running... Ctrl+C to stop", flush=True)
        import asyncio

        asyncio.run(_run_app(app))
    except KeyboardInterrupt:
        pass
    finally:
        local_heartbeat_stop.set()
        if local_heartbeat_thread is not None:
            local_heartbeat_thread.join(timeout=2.0)
        if dashboard is not None:
            try:
                dashboard.shutdown()
            except Exception:  # noqa: BLE001 - shutdown must not hide the exit
                log.warning("could not stop the web server cleanly")
        if app is not None:
            app.close()
        instance.release()
    print("stopped", flush=True)
    return 0
