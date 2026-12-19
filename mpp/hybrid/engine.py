from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from .. import __version__
from ..database.clock import utcnow
from ..database.models import ProcessedCloudJob
from .jobs import execute

log = logging.getLogger(__name__)

# Jobs that can be safely re-run after an interrupted attempt. Everything else
# is parked as `unknown_result` instead of risking a duplicate side effect
# (ADR-007).
SAFE_RETRY_KINDS = {"ping", "channel_post"}


def local_state(app, job_id: str) -> str:
    with app.db.session() as session:
        row = session.get(ProcessedCloudJob, str(job_id))
        return row.state if row is not None else ""


def local_result(app, job_id: str) -> dict[str, Any]:
    with app.db.session() as session:
        row = session.get(ProcessedCloudJob, str(job_id))
        if row is None or not row.result_json:
            return {}
        try:
            value = json.loads(row.result_json)
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}


def mark_job(
    app,
    job_id: str,
    kind: str,
    state: str,
    result: dict[str, Any] | None = None,
    attempts: int = 0,
) -> None:
    """Local idempotency record: one job_id can only have one real effect."""
    with app.db.session() as session:
        row = session.get(ProcessedCloudJob, str(job_id))
        payload = json.dumps(result or {}, ensure_ascii=False)
        if row is None:
            row = ProcessedCloudJob(
                job_id=str(job_id),
                kind=str(kind or ""),
                state=state,
                attempts=int(attempts or 0),
                result_json=payload,
                finished_at=utcnow() if state in {"done", "failed", "unknown_result"} else None,
            )
            session.add(row)
        else:
            row.state = state
            row.kind = str(kind or row.kind or "")
            row.result_json = payload
            if attempts:
                row.attempts = int(attempts)
            if state in {"done", "failed", "unknown_result"}:
                row.finished_at = utcnow()
        session.commit()


def resources() -> tuple[float, float]:
    """(cpu %, memory %) when psutil exists, otherwise zeros.

    The heartbeat contract allows zeros; the panel labels them as unavailable
    instead of inventing numbers.
    """
    try:
        import psutil  # type: ignore
    except Exception:  # noqa: BLE001 - an optional dependency
        log.debug("resources: ignored error", exc_info=True)
        return 0.0, 0.0
    try:
        return float(psutil.cpu_percent(interval=None)), float(
            psutil.virtual_memory().percent
        )
    except Exception:  # noqa: BLE001
        log.debug("resources: ignored error", exc_info=True)
        return 0.0, 0.0


class HybridEngine:
    """Background loop: heartbeat, sync, claim, execute, report."""

    def __init__(self, service) -> None:
        self.service = service
        self.app = service.app
        self.cfg = service.config
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._syncing = False
        # True while the edge holds a claim request open. An older deployment
        # answers at once, and then the plain interval keeps us from polling in
        # a tight loop and burning the daily request allowance.
        self._held = True
        self._started_at = time.monotonic()
        self._beat_at = 0.0
        self._running = 0
        self._jobs_done = 0
        self._jobs_failed = 0
        self._last_job_at = ""
        self._last_job_kind = ""
        # Presence is reported by its own thread. A job that blocks (a Telegram
        # call through a dead tunnel, a slow admin answer) used to starve the
        # heartbeat, so a healthy process looked offline in the cloud panel.
        self._beat_thread: threading.Thread | None = None
        self._last_cycle_at = time.monotonic()
        self._last_beat_ok_at = 0.0
        self.heavy_work = bool(
            getattr(getattr(self.app.config, "heavy_work", None), "enabled", True)
        )
        self._stalled_since: float | None = None
        self._beat_warned_at = 0.0
        self._alive_at = 0.0

    # ------------------------------------------------------------------ control

    def start(self) -> None:
        if self._thread is not None or not self.service.enabled:
            return
        self._thread = threading.Thread(
            target=self._run, name="hybrid-engine", daemon=True
        )
        self._thread.start()
        self._beat_thread = threading.Thread(
            target=self._beat_loop, name="hybrid-heartbeat", daemon=True
        )
        self._beat_thread.start()
        log.info(
            "hybrid engine started (id=%s, cloud=%s)",
            self.service.engine_id,
            self.service.base_url,
        )

    def stop(self) -> None:
        self._stop.set()

    def stats(self) -> dict[str, Any]:
        running = self._thread is not None and self._thread.is_alive()
        return {
            "running": running,
            "running_jobs": self._running,
            "jobs_done": self._jobs_done,
            "jobs_failed": self._jobs_failed,
            "last_job_at": self._last_job_at,
            "last_job_kind": self._last_job_kind,
            "last_heartbeat_at": self.service.last_heartbeat_at,
            "last_sync_at": self.service.last_sync_at,
            "uptime_seconds": int(time.monotonic() - self._started_at) if running else 0,
            "stalled_seconds": int(self._stalled_for()) if self._stalled_since else 0,
        }

    # --------------------------------------------------------------------- loop

    def _run(self) -> None:
        # The first sync switches the bots to webhook mode. Start it at once but
        # do not wait for it here: with a slow cloud the six webhook calls can
        # time out for minutes, and an engine that has not reached its first
        # loop turn writes no ``engine-alive.json``. The Windows watchdog reads
        # that breadcrumb and killed a healthy engine again and again after the
        # boot (log: "no cycle breadcrumb after 516s").
        if self.heavy_work:
            self._schedule_sync()
        else:
            log.info("cloud sync is off on this host (MPP_HEAVY_WORK=0); heartbeat and queue drain stay on")
        while not self._stop.is_set():
            busy = False
            try:
                if self.heavy_work and self._sync_due():
                    self._schedule_sync()
                busy = self._drain()
            except Exception:  # noqa: BLE001 - the loop must survive one bad cycle
                log.exception("hybrid engine cycle failed")
            self._last_cycle_at = time.monotonic()
            self._touch_alive(self._last_cycle_at)
            # A queue that just handed out work is usually not empty; claim
            # again at once instead of sleeping a whole interval per tap.
            self._stop.wait(0.05 if busy else self._pause())

    def _pause(self) -> float:
        gap = max(0.25, float(self.cfg.claim_interval_seconds))
        return gap if self._held else max(1.0, gap)

    def _claim_wait(self) -> float:
        """Seconds the edge may hold the claim open.

        The HTTP timeout has to stay above the hold, otherwise every idle claim
        would end in a read timeout.
        """
        configured = float(getattr(self.cfg, "claim_wait_seconds", 0.0) or 0.0)
        return max(0.0, min(configured, float(self.cfg.request_timeout) - 4.0))

    def _sync_due(self) -> bool:
        """When to try the cloud again: the interval, stretched by failures."""
        service = self.service
        base = max(
            float(getattr(service, "last_sync_at", 0.0) or 0.0),
            float(getattr(service, "last_sync_attempt_at", 0.0) or 0.0),
        )
        gap = float(self.cfg.sync_interval_seconds)
        failures = int(getattr(service, "sync_failures", 0) or 0)
        if failures:
            gap = min(900.0, max(gap, 30.0 * (2 ** min(failures, 5))))
        return time.time() - base > gap

    def _schedule_sync(self) -> None:
        """Mirror data and re-register webhooks off the update loop.

        ``sync`` talks to the cloud and sets up to one webhook per bot; running
        it inline held claimed updates back for seconds every sync interval.
        """
        if not self.heavy_work:
            return
        if self._syncing:
            return
        self._syncing = True

        def run() -> None:
            try:
                self.service.sync()
            except Exception:  # noqa: BLE001 - retried on the next interval
                # The service already logged this failure once; a traceback per
                # attempt is what filled the log with 2000+ CloudClientError lines.
                log.debug("cloud sync failed", exc_info=True)
            finally:
                self._syncing = False

        threading.Thread(target=run, name="hybrid-sync", daemon=True).start()

    def _beat_loop(self) -> None:
        """Report presence on its own cadence, independent of job execution."""
        every = max(1.0, float(self.cfg.heartbeat_seconds))
        while not self._stop.is_set():
            stalled = self._stalled_for()
            self._heartbeat("stalled" if stalled > self._stall_limit() else "online")
            self._watchdog()
            self._stop.wait(every)

    def _stall_limit(self) -> float:
        return max(90.0, float(self.cfg.heartbeat_seconds) * 4)

    def _stalled_for(self) -> float:
        return time.monotonic() - self._last_cycle_at

    def _watchdog(self) -> None:
        """A cycle that never returns is a bug, not a quiet idle engine."""
        if self._stalled_for() <= self._stall_limit():
            if self._stalled_since is not None:
                log.warning(
                    "hybrid engine recovered after %.0fs without a completed cycle",
                    time.monotonic() - self._stalled_since,
                )
                self._stalled_since = None
            return
        if self._stalled_since is None:
            self._stalled_since = time.monotonic()
            log.error(
                "hybrid engine stalled: no completed cycle for %.0fs "
                "(engine thread alive=%s, running jobs=%s); the heartbeat keeps "
                "the cloud panel truthful and the watchdog restarts the process",
                self._stalled_for(),
                self._thread is not None and self._thread.is_alive(),
                self._running,
            )
            self.service.last_error = "engine cycle stalled"

    def _alive_path(self):
        return self.app.config.data_dir / "engine-alive.json"

    def _touch_alive(self, cycle_at: float) -> None:
        """Breadcrumb for the Windows watchdog (a hung thread still has a PID)."""
        now = time.monotonic()
        if now - self._alive_at < 10.0:
            return
        self._alive_at = now
        payload = {
            "updated_at": time.time(),
            "monotonic": cycle_at,
            "heartbeat_ok_at": self._last_beat_ok_at,
            "stalled": self._stalled_since is not None,
            "running_jobs": self._running,
        }
        try:
            path = self._alive_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:  # a read-only data dir must not stop the engine
            pass

    def _heartbeat(self, status: str = "online") -> None:
        try:
            queue = self.app.queue.stats()
        except Exception:  # noqa: BLE001
            log.debug("_heartbeat: ignored error", exc_info=True)
            queue = {}
        cpu, memory = resources()
        tunnel: dict[str, Any] = {}
        try:
            from ..ops.report import tunnel_snapshot

            tunnel = tunnel_snapshot(self.app)
        except Exception:  # noqa: BLE001 - a heartbeat never fails on this
            log.debug("_heartbeat: tunnel state unavailable", exc_info=True)
        try:
            answer = self.service.client.heartbeat(
                {
                    "status": status,
                    "version": __version__,
                    "running_jobs": self._running,
                    "pending_jobs": int(queue.get("pending", 0) or 0),
                    "internet": "online",
                    "telegram": "ok"
                    if getattr(self.app, "kill_switch", None) is not None
                    else "unknown",
                    "cpu_percent": cpu,
                    "memory_percent": memory,
                    "uptime_seconds": int(time.monotonic() - self._started_at),
                    "tunnel_down": bool(tunnel.get("down")),
                    "tunnel_port": int(tunnel.get("port") or 0),
                }
            )
            self.service.last_heartbeat_at = time.time()
            self.service.cloud_state = "online"
            self.service.last_error = ""
            self._last_beat_ok_at = time.time()
            if answer.get("pending_jobs"):
                self.service.pending_jobs = int(answer["pending_jobs"])
        except Exception as exc:  # noqa: BLE001 - offline is a normal state
            self.service.cloud_state = "offline"
            self.service.last_error = str(exc)[:300]
            # Once every five minutes is enough to identify the cause without
            # flooding the log while the network is away.
            now = time.monotonic()
            if now - self._beat_warned_at > 300.0:
                self._beat_warned_at = now
                log.warning(
                    "heartbeat failed (retrying every %.0fs): %s",
                    max(2.0, float(self.cfg.heartbeat_seconds)),
                    exc,
                )

    def _drain(self) -> bool:
        """Claim and run one batch; ``True`` when the queue had work."""
        wait = self._claim_wait()
        started = time.monotonic()
        try:
            answer = self.service.client.claim(self.cfg.claim_batch, wait_seconds=wait)
        except Exception as exc:  # noqa: BLE001
            self.service.cloud_state = "offline"
            self.service.last_error = str(exc)[:300]
            return False
        self.service.cloud_state = "online"
        jobs = answer.get("jobs") or []
        # A request that came back long before the deadline was held open by the
        # edge; one that answered at once was not, so fall back to a 1s pause.
        self._held = wait <= 0 or (time.monotonic() - started) >= wait * 0.5
        for job in jobs:
            if self._stop.is_set():
                return False
            self._execute(job)
        return bool(jobs)

    def _execute(self, job: dict[str, Any]) -> None:
        job_id = str(job.get("job_id") or "").strip()
        kind = str(job.get("kind") or "")
        if not job_id:
            return
        previous = local_state(self.app, job_id)
        if previous in {"done", "unknown_result"}:
            # The result call failed last time; nothing is executed twice.
            self._report(job_id, previous, local_result(self.app, job_id), "")
            return
        if previous == "running" and kind not in SAFE_RETRY_KINDS:
            self._report(
                job_id,
                "unknown_result",
                {"error": "previous attempt was interrupted; result is ambiguous"},
                "interrupted before a result was recorded",
            )
            mark_job(
                self.app,
                job_id,
                kind,
                "unknown_result",
                {"error": "interrupted before a result was recorded"},
                int(job.get("attempts") or 0),
            )
            return

        mark_job(self.app, job_id, kind, "running", attempts=int(job.get("attempts") or 0))
        self._running += 1
        try:
            state, result = execute(self.app, job)
        except Exception as exc:  # noqa: BLE001 - reported, never re-run blindly
            log.warning("cloud job %s (%s) failed", job_id, kind, exc_info=True)
            state = "failed"
            result = {"error": f"{type(exc).__name__}: {str(exc)[:280]}"}
        finally:
            self._running = max(0, self._running - 1)

        if state == "done":
            self._jobs_done += 1
        else:
            self._jobs_failed += 1
        self._last_job_at = utcnow().isoformat()
        self._last_job_kind = kind
        mark_job(self.app, job_id, kind, state, result, int(job.get("attempts") or 0))
        self._report(job_id, state, result, str(result.get("error") or ""))

    def _report(
        self, job_id: str, state: str, result: dict[str, Any], error: str
    ) -> None:
        try:
            self.service.client.result(job_id, state, result, error)
        except Exception as exc:  # noqa: BLE001 - the lease retry re-sends it
            log.debug("could not report job %s: %s", job_id, exc)
