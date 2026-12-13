"""Real membership check through the official Bot API.

A bot can call ``getChatMember`` for itself only while it is inside the chat;
Telegram answers ``400 chat not found`` / ``403`` otherwise. That is exactly the
signal needed: each bot asks about its **own** numeric id with its **own**
token, so no token is ever shared and no group administrator rights are needed
beyond the bot being a member.

An answer that is neither "member" nor a clear "not there" is reported as
``unknown``: it never closes a task, because a false success would reward a
volunteer for nothing.

Phase 2 adds :meth:`BotMembershipVerifier.verify_bot`, which keeps the raw
answer (error code, Flood-Wait delay, token verdict) so the matrix engine can
classify a cell without guessing. :meth:`verify_group` keeps its old, narrower
vocabulary so the existing callers and tests do not change behaviour.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

# getChatMember statuses that mean "this bot is inside the group".
PRESENT_STATUSES = {"creator", "administrator", "member"}
# statuses that mean "the bot is not inside" (a clear answer, not an error).
ABSENT_STATUSES = {"left", "kicked"}


class BotMembershipVerifier:
    """Check bot presence with per-bot Bot API calls.

    ``call`` is injectable for tests: ``call(token, method, fields) -> payload``.
    """

    def __init__(
        self,
        credentials=None,
        *,
        api_base: str = "https://api.telegram.org",
        proxy_url: str = "",
        call: Callable[[str, str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.credentials = credentials
        self.api_base = api_base.rstrip("/")
        self.proxy_url = proxy_url or ""
        self._call = call

    # ------------------------------------------------------------------ token
    def _token(self, bot: dict[str, Any]) -> str:
        account_id = bot.get("account_id")
        if self.credentials is None or not account_id:
            return ""
        try:
            return self.credentials.get_bot_token(int(account_id)) or ""
        except Exception:  # noqa: BLE001 - an unreadable token is "no token"
            log.debug("cooperation: token for account %s unreadable", account_id)
            return ""

    def _request(self, token: str, method: str, fields: dict[str, Any]) -> dict[str, Any]:
        if self._call is not None:
            return self._call(token, method, fields)
        # Imported lazily so a test never needs the network stack.
        from ..platforms.telegram_bot import TelegramBotAdapter

        adapter = TelegramBotAdapter(
            token, self.api_base, proxy_url=self.proxy_url
        )
        return adapter.call(method, fields)

    def get_me(self, bot: dict[str, Any]) -> dict[str, Any]:
        """The bot's own identity: numeric id, @username and display name."""
        token = self._token(bot)
        if not token:
            return {}
        try:
            payload = self._request(token, "getMe", {}) or {}
        except Exception:  # noqa: BLE001 - the stored values stay in force
            log.debug("cooperation: getMe failed for bot %s", bot.get("id"))
            return {}
        result = payload.get("result") or {}
        return result if isinstance(result, dict) else {}

    def check_chat(self, external_id: str, bot: dict[str, Any]) -> dict[str, Any]:
        """Does the chat still exist, and may this bot see it? (``getChat``)

        ``getChatMember`` alone cannot tell a deleted group from a bot that was
        removed: both answer ``400``. Asking for the chat itself first gives the
        owner the right reason (group gone, no rights, or a dead token) before
        every cell is marked missing for the wrong cause.

        Returns ``{"status": ok|gone|forbidden|unknown, "type", "error",
        "error_code"}``.
        """
        answer: dict[str, Any] = {
            "status": "unknown", "type": "", "error": "", "error_code": "",
        }
        token = self._token(bot)
        if not token:
            answer["error"] = "توکن ربات در دسترس نیست"
            answer["error_code"] = "no_token"
            return answer
        try:
            payload = self._request(token, "getChat", {"chat_id": external_id})
        except Exception as exc:  # noqa: BLE001 - classified here
            code = getattr(exc, "code", None)
            text = str(getattr(exc, "description", None) or exc)
            lowered = text.lower()
            answer["error"] = text[:180]
            answer["error_code"] = str(code or type(exc).__name__)
            if _is_network(exc):
                answer["error_code"] = "network"
            elif code == 403 or "not enough rights" in lowered or "forbidden" in lowered:
                answer["status"] = "forbidden"
            elif code in (400, 404) or "chat not found" in lowered or "invalid" in lowered:
                answer["status"] = "gone"
            return answer
        chat = (payload or {}).get("result") or {}
        answer["status"] = "ok"
        answer["type"] = str(chat.get("type") or "")
        return answer

    # -------------------------------------------------------------- one answer
    def verify_bot(self, external_id: str, bot: dict[str, Any]) -> dict[str, Any]:
        """Ask Telegram about **one** bot in **one** chat, with that bot's token.

        Returns ``{"status", "error", "error_code", "retry_after", "raw_status",
        "token_invalid", "admin"}``. ``status`` is one of ``verified``,
        ``missing``, ``needs_review``, ``unknown``.
        """
        answer: dict[str, Any] = {
            "status": "unknown",
            "error": "",
            "error_code": "",
            "retry_after": None,
            "raw_status": "",
            "token_invalid": False,
            "admin": False,
        }
        token = self._token(bot)
        if not token:
            answer["error"] = "توکن ربات در دسترس نیست"
            answer["error_code"] = "no_token"
            answer["token_invalid"] = True
            return answer
        user_id = str(bot.get("bot_user_id") or "").strip()
        if not user_id:
            try:
                me = (self._request(token, "getMe", {}) or {}).get("result") or {}
                user_id = str(me.get("id") or "")
            except Exception as exc:  # noqa: BLE001 - reported to the owner
                return _classify(exc, answer)
            if not user_id:
                answer["error"] = "شناسهٔ عددی ربات مشخص نیست"
                answer["error_code"] = "no_user_id"
                return answer
        try:
            payload = self._request(
                token,
                "getChatMember",
                {"chat_id": external_id, "user_id": int(user_id)},
            )
        except Exception as exc:  # noqa: BLE001 - classified below
            return _classify(exc, answer)
        member = (payload or {}).get("result") or {}
        status = str(member.get("status") or "")
        answer["raw_status"] = status
        if status in PRESENT_STATUSES or (
            status == "restricted" and bool(member.get("is_member"))
        ):
            answer["status"] = "verified"
            answer["admin"] = status in {"creator", "administrator"}
        elif status in ABSENT_STATUSES:
            answer["status"] = "missing"
            answer["error"] = "ربات در گروه نیست"
        else:
            answer["status"] = "unknown"
            answer["error"] = f"وضعیت عضویت نامشخص: {status or 'خالی'}"
        return answer

    # ------------------------------------------------------------------- api
    def verify_group(
        self, external_id: str, bots: list[dict[str, Any]]
    ) -> dict[int, dict[str, Any]]:
        """Return ``{coop_bot_id: {"status": ..., "error": ...}}`` for every bot.

        The vocabulary stays ``verified`` / ``missing`` / ``unknown`` /
        ``denied`` so existing callers keep working; the richer per-bot answer
        is available from :meth:`verify_bot`.
        """
        results: dict[int, dict[str, Any]] = {}
        for bot in bots:
            bot_id = int(bot.get("id") or 0)
            if not bot_id:
                continue
            answer = self.verify_bot(external_id, bot)
            status = answer["status"]
            results[bot_id] = {
                "status": status if status in {"verified", "missing"} else (
                    "denied" if status == "needs_review" else "unknown"
                ),
                "error": answer["error"],
                "error_code": answer["error_code"],
                "retry_after": answer["retry_after"],
                "token_invalid": answer["token_invalid"],
            }
        return results


def _classify(exc: Exception, answer: dict[str, Any]) -> dict[str, Any]:
    """Map one exception to a cell verdict, keeping the raw facts."""
    code = getattr(exc, "code", None)
    try:
        number = int(code) if code is not None else None
    except (TypeError, ValueError):
        number = None
    retry_after = getattr(exc, "retry_after", None)
    if isinstance(retry_after, int) and retry_after > 0:
        answer["retry_after"] = retry_after
    description = getattr(exc, "description", None)
    text = str(description or exc)
    answer["error"] = text[:180]
    answer["error_code"] = str(number or type(exc).__name__)
    lowered = text.lower()
    if _is_network(exc):
        # No answer is not an answer: the cell stays unknown, the cycle stops.
        answer["status"] = "unknown"
        answer["error_code"] = "network"
        return answer
    if number == 429 or "too many requests" in lowered or "flood" in lowered:
        answer["status"] = "unknown"
        return answer
    if number == 401 or "unauthorized" in lowered or "token" in lowered:
        answer["status"] = "unknown"
        answer["token_invalid"] = True
        return answer
    if number in (400, 404) or "chat not found" in lowered or "bot was kicked" in lowered:
        answer["status"] = "missing"
        return answer
    if number == 403 or "not enough rights" in lowered or "forbidden" in lowered:
        answer["status"] = "needs_review"
        return answer
    answer["status"] = "unknown"
    return answer


def _is_network(exc: Exception) -> bool:
    """A transport/API outage, not a verdict about the group."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    name = type(exc).__name__.lower()
    if any(word in name for word in ("connect", "timeout", "url", "network")):
        return True
    text = str(getattr(exc, "description", None) or exc).lower()
    return any(
        word in text
        for word in (
            "timed out", "timeout", "connection", "temporary failure",
            "name resolution", "unreachable", "ssl", "proxy",
        )
    )


def _safe_error(exc: Exception) -> str:
    """Never echo a token: the description of a Bot API error has none."""
    description = getattr(exc, "description", None)
    text = str(description or exc)
    return text[:180]
