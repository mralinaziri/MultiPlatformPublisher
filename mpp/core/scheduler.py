from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from .delivery_manager import DeliveryManager
from .queue_manager import QueueManager

log = logging.getLogger(__name__)

# A manual tick (demo/tests) will wait through normal spacing, but never
# through a long FloodWait penalty; it reports the pause instead.
MANUAL_PACING_MAX_WAIT = 60.0


def _parse_hhmm(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


class Scheduler:
    """Strictly serial delivery inside the activity window.

    Enforces:
    - Local activity window (default 10:00–22:00)
    - Exactly one send at a time system-wide (no parallel accounts)
    - Graceful Drain at window close & shutdown (waits up to drain_grace_seconds
      for in-flight sends to finish without aborting wire requests)
    - Global batching: batch_gap_seconds between real sends, and
      inter_batch_gap_seconds after every full batch of batch_size sends
    """

    def __init__(self, db, queue: QueueManager, delivery_manager: DeliveryManager,
                 config, clock: Callable[[], datetime] | None = None,
                 kill_switch: Callable[[], bool] | None = None,
                 metrics=None, on_drain: Callable[[dict], None] | None = None,
                 publish_gate: Callable[[], bool] | None = None,
                 rate_limiter=None) -> None:
        self.db = db
        self.queue = queue
        self.delivery_manager = delivery_manager
        self.config = config
        self.clock = clock or datetime.now
        self.kill_switch = kill_switch
        self.metrics = metrics
        self.on_drain = on_drain
        # Extra gate (e.g. "first real run not yet approved by the manager").
        self.publish_gate = publish_gate
        # Serial + paced: the limiter is the single authority on send spacing.
        self.rate_limiter = rate_limiter
        self._stop = asyncio.Event()
        self._drained = asyncio.Event()
        self._drained.set()
        self._inflight = 0
        self._batches_sent = 0

    @property
    def inflight_count(self) -> int:
        return self._inflight

    def in_window(self, now: datetime | None = None) -> bool:
        if not getattr(self.config, "window_enabled", True):
            return True
        now = now or self.clock()
        start = _parse_hhmm(self.config.window_start)
        end = _parse_hhmm(self.config.window_end)
        current = now.hour * 60 + now.minute
        if start <= end:
            return start <= current < end
        return current >= start or current < end

    def _kill_switch_ok(self) -> bool:
        return self.kill_switch() if self.kill_switch else True

    def _publishing_allowed(self) -> bool:
        return self.publish_gate() if self.publish_gate else True

    async def run_tick(self, *, manual: bool = False) -> int:
        """Process at most ONE delivery per tick (strict global serial order)."""
        if not self._kill_switch_ok():
            return 0
        if not self._publishing_allowed():
            return 0
        accounts = await asyncio.to_thread(self.queue.account_ids_with_work)
        if not accounts:
            return 0

        # Never claim/send before the conservative pacing policy allows it.
        waited = await self._wait_for_rate_limit(
            MANUAL_PACING_MAX_WAIT if manual else None
        )
        if not waited:
            return 0
        if self._stop.is_set():
            return 0

        for account_id in accounts:
            claimed = await asyncio.to_thread(self.queue.claim_next, account_id)
            if claimed is None:
                continue
            self._inflight += 1
            self._drained.clear()
            try:
                await self.delivery_manager.process(claimed)
            except Exception:
                log.exception(
                    "delivery %s crashed; marking the result ambiguous",
                    claimed.delivery_id,
                )
                try:
                    self.queue.finish(
                        claimed.delivery_id, "unknown_result",
                        error_code="ADAPTER_EXCEPTION",
                        error_text="engine exception while processing; result is ambiguous",
                        error_class="ambiguous",
                    )
                except Exception:
                    log.exception("could not park crashed delivery")
            finally:
                self._inflight = max(0, self._inflight - 1)
                if self._inflight == 0:
                    self._drained.set()
            if self.metrics is not None:
                self.metrics.incr("scheduler_processed", 1.0)
            return 1
        return 0

    async def _wait_for_rate_limit(self, max_wait: float | None = None) -> bool:
        """Respect pacing; return False when a manual tick should not wait."""
        if self.rate_limiter is None:
            return True
        delay = float(self.rate_limiter.delay_seconds())
        if delay <= 0:
            return True
        if max_wait is not None and delay > max_wait:
            log.warning(
                "send pacing is active (%.0fs); manual tick skipped instead of sleeping",
                delay,
            )
            return False
        log.info("send pacing: waiting %.1fs before the next delivery", delay)
        await self._sleep_interruptible(delay)
        return True

    async def run_once(self, force: bool = False) -> int:
        if not force and not self.in_window():
            return 0
        # A manual/demo tick returns promptly instead of sleeping out a long
        # FloodWait penalty; normal short spacing is still enforced.
        return await self.run_tick(manual=True)

    async def _sleep_interruptible(self, seconds: float) -> None:
        if seconds <= 0:
            return
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except TimeoutError:  # the nap finished; not an error
            pass

    async def graceful_window_drain(self, reason: str = "window_closed") -> dict:
        """Wait up to drain_grace_seconds for in-flight sends, then checkpoint."""
        timed_out = False
        if self._inflight > 0:
            try:
                await asyncio.wait_for(
                    self._drained.wait(),
                    timeout=max(0.1, float(self.config.drain_grace_seconds)),
                )
            except TimeoutError:
                timed_out = True
                log.warning(
                    "graceful drain (%s) reached %ss with %d in-flight",
                    reason, self.config.drain_grace_seconds, self._inflight,
                )
        expired = 0
        if self.queue is not None:
            expired = await asyncio.to_thread(self.queue.expire_due)
            expired_jobs = int(expired or 0)
        summary = {
            "reason": reason,
            "inflight_remaining": self._inflight,
            "timed_out": timed_out,
            "expired_jobs": expired_jobs,
        }
        if self.on_drain is not None:
            try:
                self.on_drain(summary)
            except Exception:
                log.exception("on_drain callback failed")
        return summary

    async def run_forever(self) -> None:
        log.info(
            "scheduler started (window %s-%s)",
            self.config.window_start, self.config.window_end,
        )
        was_in_window = self.in_window()
        arm_warned = False
        while not self._stop.is_set():
            if not self._publishing_allowed():
                if not arm_warned:
                    log.warning(
                        "publication is paused until the manager approves the "
                        "first real run (panel: /arm or mpp arm)"
                    )
                    arm_warned = True
                await self._sleep_interruptible(self.config.poll_interval_seconds)
                continue
            arm_warned = False
            now_in_window = self.in_window()
            if not now_in_window:
                if was_in_window:
                    log.info("activity window closed; starting graceful drain")
                    await self.graceful_window_drain("window_closed")
                    self._batches_sent = 0
                was_in_window = False
                await self._sleep_interruptible(self.config.poll_interval_seconds)
                continue

            was_in_window = True
            if not self._kill_switch_ok():
                log.warning("kill switch active; publishing paused")
                await self._sleep_interruptible(self.config.poll_interval_seconds)
                continue

            processed = await self.run_tick()
            if processed:
                # Count REAL sends (not ticks) so a batch is exactly batch_size forwards.
                self._batches_sent += max(1, processed)
                if (
                    self.config.batch_size > 0
                    and self._batches_sent % self.config.batch_size == 0
                ):
                    await self._sleep_interruptible(self.config.inter_batch_gap_seconds)
                else:
                    await self._sleep_interruptible(self.config.batch_gap_seconds)
            else:
                await self._sleep_interruptible(self.config.poll_interval_seconds)

        await self.graceful_window_drain("shutdown")

    def request_stop(self) -> None:
        self._stop.set()

    async def drain(self) -> dict:
        """Stop accepting new sends and wait up to drain_grace_seconds for in-flight."""
        self.request_stop()
        return await self.graceful_window_drain("drain")
