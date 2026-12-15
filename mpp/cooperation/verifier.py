"""Real membership check through the official Bot API.

A bot can call ``getChatMember`` for itself only while it is inside the chat;
Telegram answers ``400 chat not found`` / ``403`` otherwise. That is exactly the
signal needed: each bot asks about its **own** numeric id with its **own**
token, so no token is ever shared and no group administrator rights are needed
beyond the bot being a member.

An answer that is neither "member" nor a clear "not there" is reported as
``unknown``: it never closes a task, because a false success would reward a
volunteer for nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

# getChatMember statuses that mean "this bot is inside the group".
PRESENT_STATUSES = {"creator", "administrator", "member"}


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

    # ------------------------------------------------------------------- api
    def verify_group(
        self, external_id: str, bots: list[dict[str, Any]]
    ) -> dict[int, dict[str, Any]]:
        """Return ``{coop_bot_id: {"status": ..., "error": ...}}`` for every bot."""
        results: dict[int, dict[str, Any]] = {}
        for bot in bots:
            bot_id = int(bot.get("id") or 0)
            if not bot_id:
                continue
            token = self._token(bot)
            if not token:
                results[bot_id] = {
                    "status": "unknown",
                    "error": "توکن ربات در دسترس نیست",
                }
                continue
            user_id = str(bot.get("bot_user_id") or "").strip()
            if not user_id:
                try:
                    me = (self._request(token, "getMe", {}) or {}).get("result") or {}
                    user_id = str(me.get("id") or "")
                except Exception as exc:  # noqa: BLE001 - reported to the owner
                    results[bot_id] = {
                        "status": "unknown",
                        "error": f"getMe ناموفق: {_safe_error(exc)}",
                    }
                    continue
            if not user_id:
                results[bot_id] = {
                    "status": "unknown",
                    "error": "شناسهٔ عددی ربات مشخص نیست",
                }
                continue
            try:
                payload = self._request(
                    token,
                    "getChatMember",
                    {"chat_id": external_id, "user_id": int(user_id)},
                )
            except Exception as exc:  # noqa: BLE001 - classified below
                code = _error_code(exc)
                if _is_absent(exc, code):
                    results[bot_id] = {
                        "status": "missing",
                        "error": "ربات در این گروه نیست",
                    }
                else:
                    results[bot_id] = {
                        "status": "unknown",
                        "error": _safe_error(exc),
                    }
                continue
            member = (payload or {}).get("result") or {}
            status = str(member.get("status") or "")
            if status in PRESENT_STATUSES or (
                status == "restricted" and bool(member.get("is_member"))
            ):
                is_admin = status in {"creator", "administrator"}
                results[bot_id] = {
                    "status": "verified",
                    "error": "",
                    "admin": is_admin,
                }
            elif status in {"left", "kicked"}:
                results[bot_id] = {"status": "missing", "error": "ربات در گروه نیست"}
            else:
                results[bot_id] = {
                    "status": "unknown",
                    "error": f"وضعیت عضویت نامشخص: {status or 'خالی'}",
                }
        return results


def _error_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    return int(code) if isinstance(code, int) else None


def _is_absent(exc: Exception, code: int | None) -> bool:
    if code in {400, 403, 404}:
        return True
    text = str(getattr(exc, "description", "") or exc).lower()
    return any(
        marker in text
        for marker in ("chat not found", "user not found", "not a member", "bot was kicked")
    )


def _safe_error(exc: Exception) -> str:
    """Never echo a token: the description of a Bot API error has none."""
    description = getattr(exc, "description", None)
    text = str(description or exc)
    return text[:180]
