"""Daily usage caps for the AI support assistant.

One customer must not be able to burn the owner's API credit by repeating the
same question (or by pasting a huge prompt), so every answered message is
counted against three caps that reset at UTC midnight:

* **per user** — requests per day (the abuse vector: repeated messages),
* **per chat** — requests per day (a group chat full of customers still has one
  bill),
* **per user** — tokens per day (a few very long prompts cost more than many
  short ones).

``0`` disables a cap. Limits live in the same ``ai_assistant.settings`` row as
the key/model (owner edits them from the panel); the counters live in their own
``ai_assistant.usage`` row so a settings save never erases them.

Every attempt is written to the audit log and to the metrics store
(``ai_requests``, ``ai_*_tokens``, ``ai_requests_blocked``), which is what makes
the spend visible in ``mpp metrics`` and the panel.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select

from ..database.clock import utcnow
from ..database.models import Setting

log = logging.getLogger(__name__)

USAGE_KEY = "ai_assistant.usage"

DEFAULT_USER_DAILY_REQUESTS = 40
DEFAULT_CHAT_DAILY_REQUESTS = 60
DEFAULT_USER_DAILY_TOKENS = 40_000

MAX_REQUESTS_LIMIT = 10_000
MAX_TOKENS_LIMIT = 2_000_000
# The usage row is a per-day cache, not a ledger for the year: keep it small.
MAX_TRACKED_KEYS = 500

# kind -> (settings field, default value, hard ceiling)
LIMIT_FIELDS: dict[str, tuple[str, int, int]] = {
    "user": ("daily_user_limit", DEFAULT_USER_DAILY_REQUESTS, MAX_REQUESTS_LIMIT),
    "chat": ("daily_chat_limit", DEFAULT_CHAT_DAILY_REQUESTS, MAX_REQUESTS_LIMIT),
    "token": ("daily_token_limit", DEFAULT_USER_DAILY_TOKENS, MAX_TOKENS_LIMIT),
}


@dataclass(frozen=True)
class QuotaLimits:
    """Effective caps for today (``0`` = no cap)."""

    user_requests: int = DEFAULT_USER_DAILY_REQUESTS
    chat_requests: int = DEFAULT_CHAT_DAILY_REQUESTS
    user_tokens: int = DEFAULT_USER_DAILY_TOKENS

    @classmethod
    def from_settings(cls, data: dict[str, Any] | None) -> QuotaLimits:
        source = data or {}
        return cls(
            user_requests=_clamp(
                source.get("daily_user_limit"),
                DEFAULT_USER_DAILY_REQUESTS, MAX_REQUESTS_LIMIT,
            ),
            chat_requests=_clamp(
                source.get("daily_chat_limit"),
                DEFAULT_CHAT_DAILY_REQUESTS, MAX_REQUESTS_LIMIT,
            ),
            user_tokens=_clamp(
                source.get("daily_token_limit"),
                DEFAULT_USER_DAILY_TOKENS, MAX_TOKENS_LIMIT,
            ),
        )


@dataclass(frozen=True)
class QuotaVerdict:
    """Answer of :meth:`AiUsageQuota.check`: may this message reach the model?"""

    allowed: bool
    reason: str = ""
    limit: int = 0
    used: int = 0
    user_requests: int = 0
    chat_requests: int = 0
    user_tokens: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "limit": self.limit,
            "used": self.used,
            "user_requests": self.user_requests,
            "chat_requests": self.chat_requests,
            "user_tokens": self.user_tokens,
        }


def _clamp(value: Any, default: int, ceiling: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number < 0:
        return default
    return min(number, ceiling)


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


class AiUsageQuota:
    """Today's per-user/per-chat counters for the AI assistant."""

    def __init__(
        self,
        db,
        settings,
        *,
        metrics=None,
        state=None,
        clock: Callable[[], Any] = utcnow,
    ) -> None:
        self.db = db
        self.settings = settings
        self.metrics = metrics
        self.state = state
        self._clock = clock
        # The bot polls on one loop, but the panel (desktop/web) can ask at the
        # same time: read-modify-write of the usage row must not interleave.
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ storage
    def _day(self) -> str:
        moment = self._clock()
        value: date = moment.date() if hasattr(moment, "date") else moment
        return value.isoformat()

    def _load(self) -> dict[str, Any]:
        with self.db.session() as session:
            row = session.scalar(select(Setting).where(Setting.key == USAGE_KEY))
            if row is None or not row.value_json:
                return {}
            try:
                data = json.loads(row.value_json)
            except (TypeError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}

    def _save(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False)
        with self.db.session() as session:
            row = session.get(Setting, USAGE_KEY)
            if row is None:
                row = Setting(key=USAGE_KEY, value_json=payload)
                session.add(row)
            else:
                row.value_json = payload
            session.commit()

    def _today(self) -> dict[str, Any]:
        """The usage document, rolled over when the UTC date changed."""
        day = self._day()
        data = self._load()
        if str(data.get("date") or "") != day or not isinstance(data.get("users"), dict):
            return {"date": day, "users": {}, "chats": {}}
        data.setdefault("chats", {})
        return data

    # -------------------------------------------------------------------- reads
    def limits(self) -> QuotaLimits:
        try:
            raw = self.settings.raw()
        except Exception:  # noqa: BLE001 - a cap must never break the panel
            log.debug("limits: ignored error", exc_info=True)
            raw = {}
        return QuotaLimits.from_settings(raw)

    def check(self, user_id: Any, chat_id: Any) -> QuotaVerdict:
        """Decide before the API call; never mutates the counters."""
        limits = self.limits()
        with self._lock:
            data = self._today()
        user = data["users"].get(str(user_id)) or {}
        chat = data["chats"].get(str(chat_id)) or {}
        used_requests = _as_int(user.get("requests"))
        used_tokens = _as_int(user.get("tokens"))
        chat_requests = _as_int(chat.get("requests"))
        verdict = QuotaVerdict(
            allowed=True,
            user_requests=used_requests,
            chat_requests=chat_requests,
            user_tokens=used_tokens,
        )
        if limits.user_requests and used_requests >= limits.user_requests:
            return QuotaVerdict(
                **{**verdict.as_dict(), "allowed": False, "reason": "user_request",
                   "limit": limits.user_requests, "used": used_requests}
            )
        if limits.chat_requests and chat_requests >= limits.chat_requests:
            return QuotaVerdict(
                **{**verdict.as_dict(), "allowed": False, "reason": "chat_request",
                   "limit": limits.chat_requests, "used": chat_requests}
            )
        if limits.user_tokens and used_tokens >= limits.user_tokens:
            return QuotaVerdict(
                **{**verdict.as_dict(), "allowed": False, "reason": "user_tokens",
                   "limit": limits.user_tokens, "used": used_tokens}
            )
        return verdict

    def usage(self, user_id: Any = None, chat_id: Any = None) -> dict[str, Any]:
        """Counters a screen may show (no text of any conversation)."""
        with self._lock:
            data = self._today()
        user = (data["users"].get(str(user_id)) or {}) if user_id is not None else {}
        chat = (data["chats"].get(str(chat_id)) or {}) if chat_id is not None else {}
        return {
            "date": data["date"],
            "user_requests": _as_int(user.get("requests")),
            "user_tokens": _as_int(user.get("tokens")),
            "user_blocked": _as_int(user.get("blocked")),
            "chat_requests": _as_int(chat.get("requests")),
        }

    def snapshot(self) -> dict[str, Any]:
        """Today's totals across every customer (panel/metrics view)."""
        with self._lock:
            data = self._today()
        users = data["users"]
        return {
            "date": data["date"],
            "users": len(users),
            "requests": sum(_as_int(item.get("requests")) for item in users.values()),
            "prompt_tokens": sum(
                _as_int(item.get("prompt_tokens")) for item in users.values()
            ),
            "completion_tokens": sum(
                _as_int(item.get("completion_tokens")) for item in users.values()
            ),
            "tokens": sum(_as_int(item.get("tokens")) for item in users.values()),
            "blocked": sum(_as_int(item.get("blocked")) for item in users.values()),
        }

    # ------------------------------------------------------------------- writes
    def record(
        self,
        user_id: Any,
        chat_id: Any,
        *,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        ok: bool = True,
    ) -> dict[str, Any]:
        """Count one attempt (successful or not) and its tokens."""
        prompt_tokens = _as_int(prompt_tokens)
        completion_tokens = _as_int(completion_tokens)
        with self._lock:
            data = self._today()
            user = data["users"].setdefault(str(user_id), {})
            chat = data["chats"].setdefault(str(chat_id), {})
            user["requests"] = _as_int(user.get("requests")) + 1
            chat["requests"] = _as_int(chat.get("requests")) + 1
            user["prompt_tokens"] = _as_int(user.get("prompt_tokens")) + prompt_tokens
            user["completion_tokens"] = (
                _as_int(user.get("completion_tokens")) + completion_tokens
            )
            user["tokens"] = user["prompt_tokens"] + user["completion_tokens"]
            self._trim(data)
            self._save(data)
            total = user["requests"]
        self._metric("ai_requests")
        if prompt_tokens:
            self._metric("ai_prompt_tokens", prompt_tokens)
        if completion_tokens:
            self._metric("ai_completion_tokens", completion_tokens)
        if not ok:
            self._metric("ai_requests_failed")
        return {
            "requests": total,
            "tokens": user["tokens"],
            "chat_requests": chat["requests"],
        }

    def record_blocked(self, user_id: Any, chat_id: Any, reason: str = "") -> None:
        """A message refused before the API call; still visible in the audit."""
        with self._lock:
            data = self._today()
            user = data["users"].setdefault(str(user_id), {})
            chat = data["chats"].setdefault(str(chat_id), {})
            user["blocked"] = _as_int(user.get("blocked")) + 1
            chat["blocked"] = _as_int(chat.get("blocked")) + 1
            if reason:
                user["last_block"] = reason
            self._trim(data)
            self._save(data)
        self._metric("ai_requests_blocked")

    def reset(self) -> None:
        """Clear today's counters (owner action / tests)."""
        with self._lock:
            self._save({"date": self._day(), "users": {}, "chats": {}})

    # ------------------------------------------------------------------ helpers
    def _trim(self, data: dict[str, Any]) -> None:
        for key in ("users", "chats"):
            bucket = data.get(key) or {}
            if len(bucket) <= MAX_TRACKED_KEYS:
                continue
            kept = sorted(
                bucket.items(),
                key=lambda item: _as_int((item[1] or {}).get("requests")),
                reverse=True,
            )[:MAX_TRACKED_KEYS]
            data[key] = dict(kept)

    def _metric(self, name: str, value: float = 1.0) -> None:
        if self.metrics is None:
            return
        try:
            self.metrics.incr(name, float(value))
        except Exception:  # a counter must never block an answer
            log.debug("AI quota metric failed", exc_info=True)

    def audit_blocked(
        self, user_id: Any, chat_id: Any, verdict: QuotaVerdict, actor: str = ""
    ) -> None:
        if self.state is None:
            return
        try:
            self.state.audit(
                actor or f"customer:{user_id}",
                "ai_assistant_quota_blocked",
                "ai_assistant",
                str(user_id),
                {
                    "reason": verdict.reason,
                    "limit": verdict.limit,
                    "used": verdict.used,
                    "chat_id": str(chat_id),
                    "date": self._day(),
                },
            )
        except Exception:  # audit must never block the fallback
            log.debug("AI quota audit failed", exc_info=True)


__all__ = [
    "DEFAULT_CHAT_DAILY_REQUESTS",
    "DEFAULT_USER_DAILY_REQUESTS",
    "DEFAULT_USER_DAILY_TOKENS",
    "LIMIT_FIELDS",
    "MAX_REQUESTS_LIMIT",
    "MAX_TOKENS_LIMIT",
    "USAGE_KEY",
    "AiUsageQuota",
    "QuotaLimits",
    "QuotaVerdict",
]
