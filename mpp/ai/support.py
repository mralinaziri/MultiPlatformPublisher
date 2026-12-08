"""One AI support path for every customer-facing bot.

A subscriber writes to whichever bot it met first: usually one of its own
sub-bots, not the manager bot. Support must therefore behave identically on
both surfaces — same prompt, same daily caps, same human-support button, same
wording — so this module owns the whole decision:

    enabled? -> daily cap? -> ask the model -> count the spend -> audit

The manager bot's customer panel awaits :meth:`AiSupportFlow.ask`; the sub-bot
poller is a blocking thread and calls :meth:`AiSupportFlow.ask_for_chat`, which
bridges to the async client. Nothing here sends a message: each surface keeps
its own transport (and its own typing indicator).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .assistant import SUPPORT_HANDLE, SUPPORT_URL
from .quota import QuotaVerdict

log = logging.getLogger(__name__)

# Same window as the manager panel: the last three messages of context.
HISTORY_MESSAGES = 3
MAX_MEMORY_KEYS = 500

SUPPORT_BUTTON = f"💬 ارتباط با پشتیبان انسانی: {SUPPORT_HANDLE}"
ANSWER_PREFIX = "🤖 دستیار هوشمند:\n\n"
FAILURE_TEXT = (
    "🙏 شرمنده، همین حالا نتوانستم به سرویس هوش مصنوعی وصل شوم.\n"
    "لطفاً چند لحظه بعد دوباره بپرس یا مستقیم با پشتیبان انسانی در ارتباط باش:"
)

_QUOTA_LABELS = {
    "user_request": "سقف درخواست روزانهٔ شما",
    "chat_request": "سقف درخواست روزانهٔ این گفتگو",
    "user_tokens": "سهمیهٔ توکن امروز شما",
}


def support_markup() -> dict[str, Any]:
    """The one inline keyboard every support answer carries."""
    return {"inline_keyboard": [[{"text": SUPPORT_BUTTON, "url": SUPPORT_URL}]]}


def quota_text(verdict: QuotaVerdict) -> str:
    """Customer-facing text for an exhausted daily cap."""
    label = _QUOTA_LABELS.get(str(getattr(verdict, "reason", "")), "سقف مصرف روزانه")
    limit = int(getattr(verdict, "limit", 0) or 0)
    used = int(getattr(verdict, "used", 0) or 0)
    return (
        f"⏳ {label} پر شده است.\n"
        f"سقف: {limit:,} | مصرف: {used:,}\n"
        "این سقف هر شب از نو محاسبه می‌شود و به اعتبار API شما آسیبی نمی‌زند.\n"
        "برای موضوع فوری همین حالا با پشتیبان انسانی در تماس باش:"
    )


@dataclass(frozen=True)
class SupportReply:
    """What a surface has to send (and what to remember)."""

    ok: bool
    text: str
    markup: dict[str, Any] = field(default_factory=support_markup)
    answer_text: str = ""
    error_code: str = ""
    blocked: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0


class AiSupportFlow:
    """Shared assistant behaviour, independent of the bot that renders it."""

    def __init__(self, app: Any) -> None:
        self.app = app
        # Bounded per-chat memory for surfaces that have no panel instance
        # (sub-bots). The manager panel keeps its own ``_history``.
        self._memory: OrderedDict[str, list[dict[str, str]]] = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------- state
    def enabled(self) -> bool:
        try:
            state = self.app.ai_assistant.public()
        except Exception:  # noqa: BLE001 - an unreadable row means "off"
            log.debug("enabled: ignored error", exc_info=True)
            return False
        return bool(state.get("enabled") and state.get("api_key_present"))

    def history(self, key: str) -> list[dict[str, str]]:
        with self._lock:
            return list(self._memory.get(key, []))

    @staticmethod
    def remember(
        history: Iterable[dict[str, str]], question: str, answer: str
    ) -> list[dict[str, str]]:
        """The last three messages, newest last (same rule as the panel)."""
        items = list(history) + [
            {"role": "user", "content": str(question or "")[:2000]},
            {"role": "assistant", "content": str(answer or "")[:2000]},
        ]
        return items[-HISTORY_MESSAGES:]

    # ------------------------------------------------------------------- answer
    async def ask(
        self,
        user_id: Any,
        chat_id: Any,
        question: str,
        *,
        history: Iterable[dict[str, str]] = (),
    ) -> SupportReply:
        """Cap check, model call, spend accounting and audit in one place."""
        quota = getattr(self.app, "ai_quota", None)
        if quota is not None:
            verdict = quota.check(user_id, chat_id)
            if not verdict.allowed:
                quota.record_blocked(user_id, chat_id, verdict.reason)
                quota.audit_blocked(
                    user_id, chat_id, verdict, actor=f"customer:{user_id}"
                )
                log.info(
                    "ai quota blocked: reason=%s used=%s limit=%s",
                    verdict.reason, verdict.used, verdict.limit,
                )
                return SupportReply(
                    ok=False, text=quota_text(verdict), blocked=True,
                    error_code="QUOTA_EXCEEDED",
                )

        try:
            reply = await self.app.ai.answer(question, history)
        except Exception as exc:  # noqa: BLE001 - a bot must never die here
            log.warning("ai assistant raised: %s", type(exc).__name__)
            reply = None

        usage = None
        if quota is not None:
            # Every attempt is counted (a failing call still costs a round trip);
            # tokens come from the model and stay zero on failure.
            usage = quota.record(
                user_id, chat_id,
                prompt_tokens=int(getattr(reply, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(reply, "completion_tokens", 0) or 0),
                ok=bool(reply is not None and reply.ok),
            )
        self._audit(user_id, chat_id, reply, usage)

        if reply is not None and reply.ok:
            return SupportReply(
                ok=True,
                text=ANSWER_PREFIX + reply.text,
                answer_text=reply.text,
                prompt_tokens=int(getattr(reply, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(reply, "completion_tokens", 0) or 0),
            )
        return SupportReply(
            ok=False, text=FAILURE_TEXT,
            error_code=str(getattr(reply, "error_code", "") or "ASSISTANT_ERROR"),
        )

    def ask_sync(self, user_id: Any, chat_id: Any, question: str, *,
                 history: Iterable[dict[str, str]] = ()) -> SupportReply:
        """Blocking bridge for the sub-bot poller thread."""
        factory = lambda: self.ask(user_id, chat_id, question, history=history)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(factory())
        # Called from inside a loop: run the request on its own loop in a
        # worker thread instead of nesting loops.
        outcome: dict[str, Any] = {}

        def worker() -> None:
            try:
                outcome["value"] = asyncio.run(factory())
            except BaseException as exc:  # noqa: BLE001 - re-raised below
                outcome["error"] = exc

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        thread.join()
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("value") or SupportReply(
            ok=False, text=FAILURE_TEXT, error_code="ASSISTANT_ERROR"
        )

    def ask_for_chat(
        self, key: str, user_id: Any, chat_id: Any, question: str
    ) -> SupportReply:
        """Blocking answer with this module's own memory (sub-bot surface)."""
        history = self.history(key)
        reply = self.ask_sync(user_id, chat_id, question, history=history)
        if reply.ok:
            with self._lock:
                self._memory[key] = self.remember(history, question, reply.answer_text)
                self._memory.move_to_end(key)
                while len(self._memory) > MAX_MEMORY_KEYS:
                    self._memory.popitem(last=False)
        return reply

    def forget(self, key: str) -> None:
        with self._lock:
            self._memory.pop(key, None)

    # -------------------------------------------------------------------- audit
    def _audit(
        self, user_id: Any, chat_id: Any, reply: Any, usage: Any
    ) -> None:
        """Record one assistant call (never the question/answer text)."""
        state = getattr(self.app, "state", None)
        if state is None:  # pragma: no cover - always wired in App
            return
        detail = {
            "ok": bool(getattr(reply, "ok", False)),
            "chat_id": str(chat_id),
            "model": str(getattr(reply, "model", "") or ""),
            "latency_ms": int(getattr(reply, "latency_ms", 0) or 0),
            "prompt_tokens": int(getattr(reply, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(reply, "completion_tokens", 0) or 0),
            "error_code": str(getattr(reply, "error_code", "") or ""),
        }
        if isinstance(usage, dict):
            detail["requests_today"] = int(usage.get("requests") or 0)
            detail["tokens_today"] = int(usage.get("tokens") or 0)
        try:
            state.audit(
                f"customer:{user_id}", "ai_assistant_answered",
                "ai_assistant", str(user_id), detail,
            )
        except Exception:  # audit must not break an answer
            log.debug("AI support audit failed", exc_info=True)


__all__ = [
    "ANSWER_PREFIX",
    "FAILURE_TEXT",
    "SUPPORT_BUTTON",
    "AiSupportFlow",
    "SupportReply",
    "quota_text",
    "support_markup",
]
