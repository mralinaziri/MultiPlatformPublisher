"""Tell the owner when the local tunnel is down — and when it comes back.

Sending to Telegram goes through the SOCKS listener (``127.0.0.1:10808`` in the
owner's setup). When that listener dies every send fails with a ``Connection
refused`` / ``WinError 10061``-style error, and until now the only trace was a
log line. This module turns that into one clear chat message, at most once every
``THROTTLE_SECONDS``, plus one "back online" message when the listener answers
again.

Only tunnel-shaped failures count: a 403 from a group, a bad token or a timeout
that came from the Bot API itself must not be reported as "your tunnel is off".
"""

from __future__ import annotations

import json
import logging
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.error import URLError

log = logging.getLogger(__name__)

DEFAULT_PORT = 10808
THROTTLE_SECONDS = 30 * 60

# Text markers seen on Windows/macOS/Linux when the listener is not there.
_MARKERS = (
    "10061",           # WinError 10061 — connection actively refused
    "connection refused",
    "actively refused",
    "econnrefused",
    "socks",
    "proxy",
)


def is_tunnel_failure(exc: BaseException) -> bool:
    """True only for "the local tunnel is not answering" style errors."""
    seen: set[int] = set()
    current: Any = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ConnectionRefusedError):
            return True
        if isinstance(current, (socket.timeout, TimeoutError)):
            return True
        if isinstance(current, OSError):
            if getattr(current, "winerror", None) == 10061:
                return True
            if getattr(current, "errno", None) in (61, 111, 10061):
                return True
        if isinstance(current, URLError):
            current = current.reason
            continue
        current = getattr(current, "reason", None) or getattr(current, "__cause__", None)
    text = str(exc).lower()
    return any(marker in text for marker in _MARKERS)


def outage_text(port: int, since: str, waiting: int) -> str:
    """The one message the owner gets when the tunnel dies."""
    stuck = f"{waiting}" if waiting else "چند"
    return (
        "🔌 تونل قطع است\n\n"
        f"• چه چیزی: شنوندهٔ پروکسی/تونل روی پورت {port} جواب نمی‌دهد "
        "(اتصال به تلگرام از همین راه می‌رود).\n"
        f"• از ساعت: {since}\n"
        f"• ارسال‌های معطل‌شده: {stuck}\n\n"
        "چه کاری لازم است: v2rayN (یا برنامهٔ تونل) را روشن کن و مطمئن شو "
        f"پورت {port} در حالت listen است. اجرای بعدی خودش به تلگرام وصل می‌شود "
        "و یک پیام «برگشت» همین‌جا می‌آید."
    )


def recovered_text(port: int, since: str, waiting: int) -> str:
    return (
        "✅ تونل برگشت\n\n"
        f"• پورت {port} دوباره جواب می‌دهد (قطعی از {since}).\n"
        f"• ارسال‌هایی که در این مدت معطل مانده بودند: {waiting}\n\n"
        "صف خودش دوباره راه می‌افتد؛ اگر ارسالی جا افتاد در صف تحویل دیده می‌شود."
    )


class TunnelWatch:
    """State + throttling for the tunnel notice (one JSON file, no DB rows)."""

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        *,
        throttle_seconds: float = THROTTLE_SECONDS,
        state_path: Path | str | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.port = int(port or DEFAULT_PORT)
        self.throttle_seconds = float(throttle_seconds)
        self.state_path = Path(state_path) if state_path else None
        self._clock = clock
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.down_since = ""
        self.waiting = 0
        self.outages = 0
        self.last_notice_at = 0.0
        self._load()

    # ------------------------------------------------------------------ state
    def _load(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.debug("tunnel_watch: unreadable state file", exc_info=True)
            return
        if not isinstance(data, dict):
            return
        self.down_since = str(data.get("down_since") or "")
        self.waiting = int(data.get("waiting") or 0)
        self.outages = int(data.get("outages") or 0)

    def save(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(
                    {
                        "down_since": self.down_since,
                        "waiting": self.waiting,
                        "outages": self.outages,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            log.debug("tunnel_watch: could not write the state file", exc_info=True)

    def snapshot(self) -> dict[str, Any]:
        return {
            "port": self.port,
            "down": bool(self.down_since),
            "down_since": self.down_since,
            "waiting": self.waiting,
            "outages": self.outages,
        }

    # ---------------------------------------------------------------- events
    def record_failure(self, exc: BaseException | None = None) -> str | None:
        """Count one failed send; return the notice text only when it is due."""
        if exc is not None and not is_tunnel_failure(exc):
            return None
        self.waiting += 1
        if not self.down_since:
            self.down_since = self._now().strftime("%H:%M")
            self.last_notice_at = 0.0
        now = self._clock()
        if self.last_notice_at and now - self.last_notice_at < self.throttle_seconds:
            self.save()
            return None
        self.last_notice_at = now
        self.save()
        return outage_text(self.port, self.down_since, self.waiting)

    def record_success(self) -> str | None:
        """A send/listener worked; returns the recovery text after an outage."""
        if not self.down_since:
            if self.waiting:
                self.waiting = 0
                self.save()
            return None
        since = self.down_since
        waiting = self.waiting
        self.down_since = ""
        self.waiting = 0
        self.last_notice_at = 0.0
        self.outages += 1
        self.save()
        return recovered_text(self.port, since, waiting)

    def probe(self, host: str = "127.0.0.1", timeout: float = 2.0) -> str | None:
        """Check the listener itself and feed the same state machine."""
        try:
            with socket.create_connection((host, self.port), timeout=timeout):
                pass
        except OSError as exc:
            return self.record_failure(exc)
        return self.record_success()
