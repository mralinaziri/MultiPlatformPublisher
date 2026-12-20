"""Server primary + Windows PC helper coordination.

The Linux server owns the queue and database. When the owner's PC starts with
``MPP_PRIMARY_URL`` set it becomes a helper:

* it pauses its own forwarding, bot polling and cloud engine, so no post is
  forwarded twice and two engines never poll the same bot token;
* it claims heavy downloader tasks that the server's safe mode refused or
  queued, downloads the file on the PC and sends it to the owner chat through
  the same bot token;
* the claim is atomic in the server database, so one task runs on one helper.

The helper token is the server's web token (``MPP_WEB_TOKEN``) and is sent only
in the ``X-MPP-Token`` header. It is never logged.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import text

from .config import CoordinationConfig
from .database.clock import utcnow
from .database.models import HeavyDownloadTask

log = logging.getLogger(__name__)

_MAX_ERROR = 400


# --------------------------------------------------------------- task store
def enqueue_helper_task(
    db, url: str, chat_id: int | str, *, audio_only: bool = False
) -> int:
    """Queue one heavy download for the owner PC; returns the task id."""
    now = utcnow()
    with db.session() as session:
        task = HeavyDownloadTask(
            url=str(url or "").strip(),
            chat_id=str(chat_id or ""),
            audio_only=bool(audio_only),
            status="queued",
            attempts=0,
            created_at=now,
            updated_at=now,
        )
        session.add(task)
        session.commit()
        session.refresh(task)
        return int(task.id)


def claim_helper_task(
    db, worker: str = "pc", *, lease_seconds: int = 180
) -> dict[str, Any] | None:
    """Atomically lease the oldest queued task to one helper."""
    now = utcnow()
    lease = now + timedelta(seconds=max(30, int(lease_seconds)))
    with db.session() as session:
        # A helper that died mid-download releases its task after the lease.
        session.execute(
            text(
                "UPDATE heavy_download_tasks SET status = 'queued', updated_at = :now "
                "WHERE status = 'running' AND lease_until IS NOT NULL "
                "AND lease_until < :now"
            ),
            {"now": now},
        )
        row = session.execute(
            text(
                "UPDATE heavy_download_tasks SET status = 'running', worker = :worker, "
                "attempts = attempts + 1, lease_until = :lease, updated_at = :now "
                "WHERE id = ("
                "  SELECT id FROM heavy_download_tasks WHERE status = 'queued' "
                "  ORDER BY id ASC LIMIT 1"
                ") RETURNING id, url, chat_id, audio_only, attempts"
            ),
            {
                "worker": str(worker or "pc")[:80],
                "lease": lease,
                "now": now,
            },
        ).first()
        session.commit()
        if row is None:
            return None
        return {
            "id": int(row[0]),
            "url": str(row[1] or ""),
            "chat_id": str(row[2] or ""),
            "audio_only": bool(row[3]),
            "attempts": int(row[4] or 0),
        }


def finish_helper_task(
    db,
    task_id: int,
    *,
    ok: bool,
    size_bytes: int = 0,
    error: str = "",
) -> bool:
    """Record the helper's outcome for one task."""
    now = utcnow()
    with db.session() as session:
        task = session.get(HeavyDownloadTask, int(task_id))
        if task is None:
            return False
        task.status = "done" if ok else "failed"
        task.size_bytes = max(0, int(size_bytes or 0))
        task.error = "" if ok else str(error or "")[:_MAX_ERROR]
        task.lease_until = None
        task.updated_at = now
        task.finished_at = now
        session.commit()
        return True


def helper_queue_stats(db) -> dict[str, int]:
    counts = {"queued": 0, "running": 0, "done": 0, "failed": 0}
    try:
        with db.session() as session:
            rows = session.execute(
                text("SELECT status, COUNT(*) FROM heavy_download_tasks GROUP BY status")
            ).all()
        for status, count in rows:
            if status in counts:
                counts[status] = int(count or 0)
    except Exception:  # noqa: BLE001 - an optional status block
        log.debug("helper queue stats unavailable", exc_info=True)
    return counts


# ---------------------------------------------------------------- PC helper
class Coordinator:
    """PC-side helper loop; inert unless ``primary_url`` is configured."""

    def __init__(self, config: CoordinationConfig, app: Any = None) -> None:
        self.config = config
        self.app = app
        url = str(getattr(config, "primary_url", "") or "").strip().rstrip("/")
        if url.endswith("/health"):
            url = url[: -len("/health")]
        self.base_url = url
        self.enabled = bool(url)
        self.worker_id = f"pc-{uuid.uuid4().hex[:8]}"
        self.primary_online = False
        self.last_ok_at = 0.0
        self.last_error = ""
        self.tasks_done = 0
        self.tasks_failed = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_warn_at = 0.0

    @property
    def helper(self) -> bool:
        """True when this process must not own forwarding or polling."""
        return self.enabled

    def status(self) -> dict[str, Any]:
        return {
            "mode": "helper" if self.enabled else "primary",
            "primary_url": self.base_url,
            "primary_online": self.primary_online,
            "last_ok_at": self.last_ok_at,
            "last_error": self.last_error[:200],
            "tasks_done": self.tasks_done,
            "tasks_failed": self.tasks_failed,
        }

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._loop, name="mpp-helper", daemon=True
        )
        self._thread.start()
        log.info(
            "PC helper started: primary=%s, local forwarding and bot polling are paused",
            self.base_url,
        )

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------- transport
    def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        from .hybrid.client import direct_opener

        body = (
            json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
            if method != "GET"
            else None
        )
        headers = {"Content-Type": "application/json", "User-Agent": "MPP-Helper/3.0"}
        token = str(getattr(self.config, "helper_token", "") or "").strip()
        if token:
            headers["X-MPP-Token"] = token
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with direct_opener().open(
                request, timeout=float(self.config.timeout_seconds)
            ) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"{path} returned HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"{path} unreachable: {exc}") from exc
        try:
            answer = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{path} returned invalid JSON") from exc
        if not isinstance(answer, dict):
            raise RuntimeError(f"{path} returned an unexpected payload")
        if answer.get("ok") is False:
            raise RuntimeError(str(answer.get("error") or f"{path} refused"))
        return answer

    # ------------------------------------------------------------------ loop
    def _loop(self) -> None:
        while not self._stop.is_set():
            busy = False
            try:
                busy = self._step()
            except Exception as exc:  # noqa: BLE001 - the helper must survive
                self.primary_online = False
                self.last_error = str(exc)[:200]
                now = time.monotonic()
                if now - self._last_warn_at >= 300.0:
                    self._last_warn_at = now
                    log.warning("helper cycle failed (retrying): %s", exc)
            self._stop.wait(1.0 if busy else float(self.config.poll_seconds))

    def _step(self) -> bool:
        answer = self._request(
            "POST", "/api/helper/claim", {"worker": self.worker_id}
        )
        self.primary_online = True
        self.last_ok_at = time.time()
        self.last_error = ""
        task = answer.get("task")
        if not isinstance(task, dict) or not task.get("id"):
            return False
        task_id = int(task["id"])
        ok = False
        size = 0
        error = ""
        try:
            size = int(self._run_task(task) or 0)
            ok = True
            self.tasks_done += 1
            log.info("helper task #%s finished (%s bytes)", task_id, size)
        except Exception as exc:  # noqa: BLE001 - reported to the server
            error = f"{type(exc).__name__}: {str(exc)[:250]}"
            self.tasks_failed += 1
            log.warning("helper task #%s failed: %s", task_id, error)
        try:
            self._request(
                "POST",
                "/api/helper/result",
                {
                    "id": task_id,
                    "ok": ok,
                    "size_bytes": size,
                    "error": error,
                },
            )
        except Exception as exc:  # noqa: BLE001 - lease expiry retries it
            log.warning("could not report helper task #%s: %s", task_id, exc)
        return True

    def _run_task(self, task: dict[str, Any]) -> int:
        import asyncio
        from pathlib import Path

        downloader = getattr(self.app, "downloader", None)
        if downloader is None or not downloader.heavy_work:
            raise RuntimeError("the downloader is off on this computer")
        url = str(task.get("url") or "")
        if not url:
            raise RuntimeError("task has no url")

        async def run() -> int:
            item = await downloader.fetch(
                url, audio_only=bool(task.get("audio_only"))
            )
            try:
                bot = getattr(self.app, "admin_bot", None)
                if bot is None:
                    raise RuntimeError("the admin bot is not configured on this computer")
                chat_id = str(task.get("chat_id") or "")
                caption = (
                    f"{item.title}\n{item.size_label}" if item.title else item.size_label
                )
                sent = await bot.send_media(
                    chat_id, item.path, kind=item.kind, caption=caption
                )
                if sent is None:
                    raise RuntimeError(
                        "Telegram rejected the upload (the bot limit is 50 MB)"
                    )
                return int(item.size or 0)
            finally:
                try:
                    Path(str(item.path)).unlink(missing_ok=True)
                except OSError:
                    pass

        return int(asyncio.run(run()) or 0)


__all__ = [
    "Coordinator",
    "claim_helper_task",
    "enqueue_helper_task",
    "finish_helper_task",
    "helper_queue_stats",
]
