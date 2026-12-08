"""Shared state for the studio window: one read-only snapshot + safe actions.

Every database or network read happens on a worker thread, so the UI never
freezes while the console payload collects tunnel probes and bot states.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class StudioContext(QObject):
    data_ready = Signal(dict)
    busy_changed = Signal(bool)
    notify = Signal(str, str, str)  # title, message, kind (ok|warn|bad|info)
    chat_ready = Signal(dict)  # the diagnostic assistant's reply

    def __init__(self, app: Any) -> None:
        super().__init__()
        self.app = app
        self.snapshot: dict[str, Any] = {}
        self._loading = False
        self._active_actions = 0
        # Set by the main window: pages use it for cross-page buttons.
        self.navigate: Callable[[str], None] | None = None

    # ------------------------------------------------------------- reading
    @property
    def console(self) -> dict[str, Any]:
        return self.snapshot.get("console") or {}

    @property
    def ai(self) -> dict[str, Any]:
        return self.snapshot.get("ai") or {}

    @property
    def quota(self) -> dict[str, Any]:
        return self.snapshot.get("quota") or {}

    def refresh(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.busy_changed.emit(True)
        threading.Thread(target=self._load, name="studio-load", daemon=True).start()

    def _load(self) -> None:
        try:
            from mpp.dashboard import _console_payload

            snapshot: dict[str, Any] = {}
            try:
                snapshot["console"] = _console_payload(self.app)
            except Exception as exc:  # noqa: BLE001 - show the failure, keep the UI
                log.warning("console payload failed: %s", type(exc).__name__)
                snapshot["console"] = {"errors": {"console": str(exc)[:200]}}
            try:
                snapshot["ai"] = self.app.ai_assistant.public()
            except Exception:  # noqa: BLE001
                log.debug("_load: ignored error", exc_info=True)
                snapshot["ai"] = {}
            try:
                snapshot["quota"] = self.app.ai_quota.snapshot()
            except Exception:  # noqa: BLE001
                log.debug("_load: ignored error", exc_info=True)
                snapshot["quota"] = {}
            snapshot["at"] = datetime.now().isoformat()
            self.snapshot = snapshot
            self.data_ready.emit(snapshot)
        finally:
            self._loading = False
            self.busy_changed.emit(False)

    # ------------------------------------------------------------- actions
    def run_action(self, label: str, action: Callable[[], Any]) -> None:
        """Run a write/network action off the UI thread, then refresh."""
        self._active_actions += 1
        self.busy_changed.emit(True)
        self.notify.emit(label, "در حال انجام…", "info")

        def worker() -> None:
            try:
                result = action()
            except Exception as exc:  # noqa: BLE001 - surfaced to the manager
                log.warning("studio action %s failed: %s", label, type(exc).__name__)
                self.notify.emit(label, f"انجام نشد: {str(exc)[:200]}", "bad")
            else:
                message = _describe(result)
                self.notify.emit(label, message or "انجام شد.", "ok")
            finally:
                self._active_actions -= 1
                if self._active_actions <= 0:
                    self.busy_changed.emit(False)
                self.refresh()

        threading.Thread(target=worker, name="studio-action", daemon=True).start()

    # ------------------------------------------------------- healer chat
    def ask_healer(self, question: str, history: list[dict[str, str]] | None = None) -> None:
        """Ask the self-healing assistant without blocking the window."""
        self.busy_changed.emit(True)

        def worker() -> None:
            try:
                from ..ai.healer import HealerChat

                reply = HealerChat(self.app).ask(question, history or [])
            except Exception as exc:  # noqa: BLE001 - panel must survive
                log.warning("healer chat failed: %s", type(exc).__name__)
                reply = {
                    "ok": False,
                    "answer": f"خطای داخلی دستیار عیب‌یاب: {type(exc).__name__}",
                    "actions": [],
                }
            reply = dict(reply)
            reply["question"] = question
            self.chat_ready.emit(reply)
            self.busy_changed.emit(False)
            # A repair changes state; refresh so the pages show the result.
            self.refresh()

        threading.Thread(target=worker, name="studio-healer", daemon=True).start()

    def test_ai(self) -> None:
        def call() -> Any:
            return asyncio.run(self.app.ai.test_connection())

        def finish(reply: Any) -> None:
            pass

        self._active_actions += 1
        self.busy_changed.emit(True)
        self.notify.emit("تست دستیار", "در حال ارسال یک پیام کوتاه به API…", "info")

        def worker() -> None:
            try:
                reply = call()
                if getattr(reply, "ok", False):
                    self.notify.emit(
                        "تست دستیار",
                        f"سالم — پینگ {reply.latency_ms} میلی‌ثانیه · مدل {reply.model}",
                        "ok",
                    )
                else:
                    self.notify.emit(
                        "تست دستیار",
                        f"{reply.error_code}: {str(reply.error_text)[:160]}",
                        "bad",
                    )
            except Exception as exc:  # noqa: BLE001
                self.notify.emit("تست دستیار", f"خطا: {type(exc).__name__}", "bad")
            finally:
                self._active_actions -= 1
                if self._active_actions <= 0:
                    self.busy_changed.emit(False)

        threading.Thread(target=worker, name="studio-ai-test", daemon=True).start()


def _describe(result: Any) -> str:
    if isinstance(result, dict):
        for key in ("error", "error_text"):
            value = result.get(key)
            if isinstance(value, str) and value and result.get("ok") is False:
                return value[:200]
        if result.get("ok") is True:
            return "با موفقیت انجام شد."
        if result.get("removed"):
            return "حذف شد."
    return ""
