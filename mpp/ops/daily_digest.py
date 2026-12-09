"""One short owner report a day: what happened in the last 24 hours.

The text is deliberately tiny — a handful of numbers and one line per problem.
If the engine was off at the configured hour, the first run afterwards sends it
(the "already sent today" marker lives in a small JSON file, so a restart does
not send it twice).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_HOUR = 9
DEFAULT_TZ_MINUTES = 210  # Asia/Tehran, no DST since 2022

_SUCCESS = ("sent", "delivered", "done", "ok", "success", "completed", "published")
_FAILED = ("fail", "error", "ambiguous", "parked", "blocked", "rejected", "denied")


def _bucket(status: str) -> str:
    value = str(status or "").strip().lower()
    if any(value.startswith(prefix) for prefix in _SUCCESS):
        return "ok"
    if any(value.startswith(prefix) for prefix in _FAILED):
        return "failed"
    return "pending"


def configured_hour(default: int = DEFAULT_HOUR) -> int:
    raw = os.environ.get("MPP_DIGEST_HOUR", "").strip()
    try:
        hour = int(raw)
    except ValueError:
        return default
    return hour if 0 <= hour <= 23 else default


def configured_tz_minutes() -> int:
    raw = os.environ.get("MPP_DIGEST_TZ_MINUTES", "").strip()
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_TZ_MINUTES


class DailyDigest:
    """Builds and schedules the owner summary."""

    def __init__(
        self,
        app,
        *,
        hour: int | None = None,
        tz_minutes: int | None = None,
        state_path: Path | str | None = None,
        now: Any = None,
    ) -> None:
        self.app = app
        self.hour = configured_hour() if hour is None else int(hour)
        self.tz_minutes = configured_tz_minutes() if tz_minutes is None else int(tz_minutes)
        self.state_path = Path(state_path) if state_path else None
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.last_sent_day = ""
        self._load()

    # ------------------------------------------------------------------ state
    def _load(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.debug("daily_digest: unreadable state file", exc_info=True)
            return
        if isinstance(data, dict):
            self.last_sent_day = str(data.get("last_sent_day") or "")

    def mark_sent(self, now: datetime | None = None) -> None:
        self.last_sent_day = self.local_now(now).strftime("%Y-%m-%d")
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"last_sent_day": self.last_sent_day}), encoding="utf-8"
            )
        except OSError:
            log.debug("daily_digest: could not write the state file", exc_info=True)

    # ------------------------------------------------------------------- time
    def local_now(self, now: datetime | None = None) -> datetime:
        moment = now or self._now()
        return (moment + timedelta(minutes=self.tz_minutes)).replace(tzinfo=None)

    def due(self, now: datetime | None = None) -> bool:
        local = self.local_now(now)
        if local.hour < self.hour:
            return False
        return local.strftime("%Y-%m-%d") != self.last_sent_day

    # ------------------------------------------------------------------- data
    def _delivery_counts(self) -> dict[str, int]:
        counts = {"ok": 0, "failed": 0, "pending": 0}
        try:
            from ..database.models import Delivery

            since = self._now() - timedelta(hours=24)
            with self.app.db.session() as session:
                rows = (
                    session.query(Delivery.status)
                    .filter(Delivery.created_at >= since)
                    .all()
                )
            for (status,) in rows:
                counts[_bucket(str(status))] += 1
        except Exception:  # noqa: BLE001 - a digest never breaks the engine
            log.debug("daily_digest: delivery counts unavailable", exc_info=True)
        return counts

    def _top_errors(self, limit: int = 3) -> list[tuple[str, int]]:
        try:
            from sqlalchemy import func

            from ..database.models import Delivery

            since = self._now() - timedelta(hours=24)
            with self.app.db.session() as session:
                rows = (
                    session.query(Delivery.last_error_code, func.count())
                    .filter(Delivery.created_at >= since)
                    .filter(Delivery.last_error_code.isnot(None))
                    .group_by(Delivery.last_error_code)
                    .order_by(func.count().desc())
                    .limit(limit)
                    .all()
                )
            return [(str(code), int(total)) for code, total in rows if code]
        except Exception:  # noqa: BLE001 - the digest stays short on failure
            log.debug("daily_digest: error codes unavailable", exc_info=True)
            return []

    def _pending_receipts(self) -> int | None:
        try:
            return int(self.app.payments.pending_count())
        except Exception:  # noqa: BLE001
            log.debug("daily_digest: receipt count unavailable", exc_info=True)
            return None

    def _queue(self) -> dict[str, int]:
        try:
            stats = self.app.queue.stats() or {}
        except Exception:  # noqa: BLE001
            log.debug("daily_digest: queue stats unavailable", exc_info=True)
            return {}
        return {
            "pending": int(stats.get("pending", 0) or 0),
            "publishing": int(stats.get("publishing", 0) or 0),
        }

    def _tunnel(self) -> dict[str, Any]:
        try:
            from .report import ops_report

            return ops_report(self.app).watch.snapshot()
        except Exception:  # noqa: BLE001
            log.debug("daily_digest: tunnel state unavailable", exc_info=True)
            return {}

    def _heartbeat(self) -> str:
        try:
            path = Path(self.app.config.data_dir) / "engine-alive.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            stamp = str(data.get("at") or data.get("updated_at") or "")
        except (OSError, ValueError, TypeError):
            return ""
        return stamp[:19].replace("T", " ")

    # ------------------------------------------------------------------ text
    def build(self, now: datetime | None = None) -> str:
        counts = self._delivery_counts()
        receipts = self._pending_receipts()
        queue = self._queue()
        tunnel = self._tunnel()
        errors = self._top_errors()
        heartbeat = self._heartbeat()
        day = self.local_now(now).strftime("%Y-%m-%d")

        unhealthy = (
            counts["failed"]
            or (receipts or 0)
            or tunnel.get("down")
            or tunnel.get("outages")
            or errors
        )
        if not unhealthy:
            return (
                f"📋 گزارش {day}\n"
                f"✅ همه‌چیز سالم است: {counts['ok']} تحویل موفق، "
                f"{queue.get('pending', 0)} در صف، بدون خطا."
            )

        lines = [f"📋 گزارش ۲۴ ساعت گذشته — {day}", ""]
        lines.append(
            f"• تحویل: {counts['ok']} موفق — {counts['failed']} ناموفق — "
            f"{counts['pending']} در انتظار"
        )
        lines.append(
            "• صف محلی: "
            f"{queue.get('pending', 0)} منتظر، {queue.get('publishing', 0)} در حال ارسال"
        )
        if receipts is not None:
            lines.append(f"• رسیدهای تاییدنشده: {receipts}")
        if tunnel:
            if tunnel.get("down"):
                lines.append(
                    f"• تونل: 🔴 قطع از {tunnel.get('down_since') or '—'} "
                    f"({tunnel.get('waiting', 0)} ارسال معطل)"
                )
            else:
                lines.append(f"• تونل: 🟢 سالم (قطعی‌های ۲۴ ساعت: {tunnel.get('outages', 0)})")
        if errors:
            summary = "، ".join(f"{code}×{total}" for code, total in errors)
            lines.append(f"• خطاهای پرتکرار: {summary}")
        lines.append(f"• موتور: 🟢 روشن{f' — آخرین ضربان {heartbeat}' if heartbeat else ''}")
        lines.append("")
        lines.append("برای جزئیات: /status")
        return "\n".join(lines)
