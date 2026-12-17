"""Owner-facing operational reports: the tunnel notice and the daily digest.

One entry point, ``run_due_report(app)``, is called from the maintenance loop.
It probes the local tunnel (only when a proxy is configured), sends the outage /
recovery message directly — bypassing the tunnel, since that is the thing that
is broken — and sends the daily digest when its hour has come.

Nothing here raises into the engine: a failed report is a log line, and the
state files keep the next attempt honest.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.request
from pathlib import Path
from typing import Any
import urllib.parse
from urllib.parse import urlparse

from .daily_digest import DailyDigest
from .tunnel_watch import DEFAULT_PORT, TunnelWatch

log = logging.getLogger(__name__)

_REPORTS: dict[int, "OpsReport"] = {}


def _proxy_url(app) -> str:
    try:
        return str(getattr(app.config.telegram, "proxy_url", "") or "").strip()
    except AttributeError:
        return ""


def _tunnel_port(app) -> tuple[str, int]:
    parsed = urlparse(_proxy_url(app))
    host = parsed.hostname or "127.0.0.1"
    port = int(parsed.port or DEFAULT_PORT)
    return host, port


def _state_dir(app) -> Path:
    try:
        return Path(app.config.data_dir) / "ops"
    except AttributeError:
        return Path("data") / "ops"


class OpsReport:
    """Per-app state holder for the two reports."""

    def __init__(self, app) -> None:
        self.app = app
        directory = _state_dir(app)
        _, port = _tunnel_port(app)
        self.watch = TunnelWatch(
            port, throttle_seconds=30 * 60, state_path=directory / "tunnel-watch.json"
        )
        self.digest = DailyDigest(app, state_path=directory / "daily-digest.json")
        self._last_error = ""
        # A failed send must not be retried every minute: each try waits for a
        # network timeout, so a quarter of an hour between tries is enough.
        self._digest_attempt_at = 0.0

    # ------------------------------------------------------------------ sends
    def admin_ids(self) -> list[int]:
        bot = getattr(self.app, "admin_bot", None)
        ids: list[int] = []
        if bot is not None:
            ids = [int(value) for value in (getattr(bot, "admin_ids", set()) or [])]
        if not ids:
            try:
                ids = [int(value) for value in self.app.config.telegram.admin_ids]
            except AttributeError:
                ids = []
        return sorted(set(ids))

    def _send_direct(self, chat_id: int, text: str) -> bool:
        """Send with no tunnel and no system proxy.

        ``urlopen`` silently honours the Windows system proxy; when that proxy
        is a dead loopback port every "direct" send failed with WinError 10061.
        A no-proxy opener is the only honest direct path: it works exactly when
        Telegram itself is reachable.
        """
        bot = getattr(self.app, "admin_bot", None)
        token = str(getattr(bot, "token", "") or "")
        api_base = str(getattr(bot, "api_base", "") or "https://api.telegram.org")
        if not token:
            return False
        body = json.dumps(
            {
                "chat_id": chat_id,
                "text": text[:4096],
                "disable_web_page_preview": True,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{api_base.rstrip('/')}/bot{urllib.parse.quote(token, safe='')}/sendMessage",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=12) as response:
                reply = json.loads(response.read().decode("utf-8", "replace") or "{}")
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            self._last_error = str(exc)[:200]
            log.warning("ops report: direct send failed: %s", exc)
            return False
        return bool((reply or {}).get("ok"))

    @staticmethod
    def _proxy_listener_ready(proxy_url: str) -> bool:
        """True only when the configured tunnel listener accepts connections."""
        try:
            from ..platforms.proxy import listener_ready

            parsed = urlparse(proxy_url)
            host = parsed.hostname or "127.0.0.1"
            port = int(parsed.port or 0)
            return bool(port and listener_ready(host, port, timeout=1.0))
        except Exception:  # noqa: BLE001 - an unusable proxy means "not ready"
            return False

    def _send_via_bot(self, chat_id: int, text: str) -> bool:
        """Send through the normal bot transport (the configured proxy)."""
        bot = getattr(self.app, "admin_bot", None)
        if bot is None:
            return False
        try:
            from ..platforms.telegram_bot import TelegramBotAdapter

            token = str(getattr(bot, "token", "") or "")
            api_base = str(getattr(bot, "api_base", "") or "https://api.telegram.org")
            if not token:
                return False
            adapter = TelegramBotAdapter(
                token,
                api_base,
                timeout=20,
                proxy_url=getattr(bot, "proxy_url", ""),
                require_proxy=bool(getattr(bot, "require_proxy", False)),
            )
            reply = adapter._request(
                "sendMessage",
                {"chat_id": chat_id, "text": text[:4096], "disable_web_page_preview": True},
            )
        except Exception as exc:  # noqa: BLE001 - reported, never raised
            self._last_error = str(exc)[:200]
            log.warning("ops report: proxied send failed: %s", exc)
            return False
        return bool((reply or {}).get("ok"))

    def _send_preferred(self, chat_id: int, text: str) -> bool:
        """Use the configured proxy first when its listener is healthy.

        On a filtered network the direct route waits for a full timeout and
        logs a failure every day even though the proxy works. Direct stays the
        fallback, and the first choice for a tunnel-outage notice when the
        listener is down.
        """
        bot = getattr(self.app, "admin_bot", None)
        proxy_url = str(getattr(bot, "proxy_url", "") or "") if bot is not None else ""
        proxy_ready = bool(proxy_url and self._proxy_listener_ready(proxy_url))
        if proxy_ready and self._send_via_bot(chat_id, text):
            self._last_error = ""
            return True
        if self._send_direct(chat_id, text):
            self._last_error = ""
            return True
        if not proxy_ready and self._send_via_bot(chat_id, text):
            self._last_error = ""
            return True
        return False

    async def notify(self, text: str | None) -> bool:
        if not text:
            return False
        ids = self.admin_ids()
        if not ids:
            log.warning("ops report: no owner id, notice kept in the log only")
            log.info("ops report notice:\n%s", text)
            return False
        sent = False
        for chat_id in ids:
            if await asyncio.to_thread(self._send_preferred, chat_id, text):
                sent = True
        if not sent:
            log.warning("ops report: notice could not be delivered to the owner")
        return sent

    # ------------------------------------------------------------------- tick
    def _probe(self) -> str | None:
        if not _proxy_url(self.app):
            # No tunnel configured: a closed 10808 is not our business.
            self.watch.record_success()
            return None
        host, _port = _tunnel_port(self.app)
        return self.watch.probe(host=host)

    async def tick(self) -> dict[str, Any]:
        result: dict[str, Any] = {"notice": "", "digest": False, "error": ""}
        # Mock mode (tests, dry runs) has no real bot to talk to and must not
        # produce network calls or hour-long probes.
        if getattr(self.app.config, "mock_mode", False):
            result["skipped"] = "mock mode"
            return result
        try:
            was_down = bool(self.watch.down_since)
            notice = self._probe()
            if notice:
                result["notice"] = "recovered" if was_down else "outage"
                await self.notify(notice)
            if self.digest.due() and time.monotonic() - self._digest_attempt_at >= 900:
                self._digest_attempt_at = time.monotonic()
                text = await asyncio.to_thread(self.digest.build)
                if await self.notify(text):
                    self.digest.mark_sent()
                    result["digest"] = True
                    log.info("daily digest sent to the owner")
                else:
                    # Silent loss was the bug: the digest looked "done" in the
                    # docs while the owner never received it.
                    log.warning(
                        "daily digest could not be delivered; the next attempt "
                        "waits 15 minutes"
                    )
        except Exception as exc:  # noqa: BLE001 - the loop must keep going
            result["error"] = str(exc)[:200]
            log.exception("ops report failed")
        result["tunnel"] = self.watch.snapshot()
        return result


def ops_report(app) -> OpsReport:
    entry = _REPORTS.get(id(app))
    if entry is None:
        entry = _REPORTS[id(app)] = OpsReport(app)
    return entry


async def run_due_report(app) -> dict[str, Any]:
    """The one call the maintenance loop makes."""
    return await ops_report(app).tick()


def tunnel_snapshot(app) -> dict[str, Any]:
    """Tunnel state for ``/status``; empty when no report ran yet."""
    entry = _REPORTS.get(id(app))
    return entry.watch.snapshot() if entry is not None else {}


def tunnel_line(app) -> str:
    """One Persian line for ``/status``: healthy, down, or not yet checked."""
    state = tunnel_snapshot(app)
    if not state:
        return "نامعلوم (هنوز بررسی نشده)"
    port = state.get("port") or ""
    if state.get("down"):
        return (
            f"🔴 قطع از {state.get('down_since') or '—'} "
            f"(پورت {port}، {state.get('waiting', 0)} ارسال معطل)"
        )
    return f"🟢 سالم (پورت {port})"
