"""Bot account management: add by token, remove, enable/disable, verify.

Every operation talks to the real Bot API when a verifier is available. The
token is encrypted by ``CredentialStore`` (AES-GCM) and never appears in a row,
a log line or an API response; listings only say whether a token is stored.

Offline behaviour is explicit, never fake: if Telegram cannot be reached the
account is stored as ``unverified`` with the real error text, and the panel
shows that instead of a green "connected" badge.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from ..database.models import Account, Bot, Destination
from .proxy import ProxyConfigError, build_opener

log = logging.getLogger(__name__)

BotVerifier = Callable[[str], dict[str, Any]]


class BotAdminError(ValueError):
    """Owner-facing validation error."""


def _default_verifier(api_base: str = "https://api.telegram.org",
                      proxy_url: str = "") -> BotVerifier:
    """``getMe`` over the same transport the engine uses.

    When Telegram is only reachable through the owner's local tunnel, a direct
    call reports ``network: URLError`` for a perfectly valid token. The proxy
    is therefore applied here too, not only to sending and polling.
    """

    def verify(token: str) -> dict[str, Any]:
        url = f"{api_base.rstrip('/')}/bot{token}/getMe"
        try:
            opener = build_opener(proxy_url) if (proxy_url or "").strip() else None
            if opener is not None:
                with opener.open(url, timeout=8) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            else:
                with urllib.request.urlopen(url, timeout=8) as response:
                    payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError, ProxyConfigError) as exc:
            return {"ok": False, "error": f"network: {type(exc).__name__}"}
        if not payload.get("ok"):
            return {"ok": False, "error": str(payload.get("description") or "not ok")}
        result = payload.get("result") or {}
        return {
            "ok": True,
            "username": str(result.get("username") or ""),
            "id": str(result.get("id") or ""),
            "first_name": str(result.get("first_name") or ""),
        }

    return verify


class BotAdminService:
    def __init__(self, db, credentials, state=None, verifier: BotVerifier | None = None,
                 proxy_url: str = "") -> None:
        self.db = db
        self.credentials = credentials
        self.state = state
        self.proxy_url = proxy_url or ""
        self.verifier = verifier or _default_verifier(proxy_url=self.proxy_url)
        # Called with the new account id after a token is stored, so the app can
        # enrol the bot as a managed sub-bot without this service knowing how.
        self.on_added: Callable[[int], None] | None = None

    # ------------------------------------------------------------------ utils

    def _audit(self, action: str, target: Any, detail: dict[str, Any] | None = None,
               actor: str = "manager") -> None:
        if self.state is not None:
            self.state.audit(actor, action, "bot_account", target, detail or {})

    @staticmethod
    def _token_check(token: str) -> str:
        token = (token or "").strip()
        if not token or ":" not in token:
            raise BotAdminError("توکن ربات معتبر نیست (قالب: <id>:<secret>)")
        return token

    @staticmethod
    def _row(account: Account, bot: Bot | None, destinations: int) -> dict[str, Any]:
        return {
            "id": int(account.id),
            "label": account.label or (bot.username if bot is not None else ""),
            "username": bot.username if bot is not None else "",
            "enabled": bool(account.enabled),
            "status": account.status,
            "has_token": bool(bot is not None and bot.token_ciphertext),
            "last_verified_at": account.last_verified_at,
            "last_error": account.last_error or "",
            "destinations": destinations,
        }

    # ------------------------------------------------------------------ reads

    def list_bots(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(Account)
                .filter(Account.platform == "telegram", Account.kind == "bot")
                .order_by(Account.id)
                .all()
            )
            result = []
            for account in rows:
                bot = session.query(Bot).filter(Bot.account_id == account.id).first()
                destinations = (
                    session.query(Destination)
                    .filter(Destination.assigned_account_id == account.id)
                    .count()
                )
                result.append(self._row(account, bot, destinations))
            return result

    # ----------------------------------------------------------------- writes

    def add(self, name: str, token: str, *, actor: str = "manager",
            verification: dict[str, Any] | None = None) -> dict[str, Any]:
        token = self._token_check(token)
        label = (name or "").strip()[:256] or "bot"
        # A caller that already ran getMe (the onboarding checklist) passes the
        # result in, so one submitted token is checked exactly once.
        verification = verification or self.verifier(token)
        username = str(verification.get("username") or "")
        with self.db.session() as session:
            account = Account(
                platform="telegram",
                label=label,
                kind="bot",
                status="active" if verification.get("ok") else "unverified",
                enabled=bool(verification.get("ok")),
                last_error=None if verification.get("ok") else str(verification.get("error") or ""),
            )
            session.add(account)
            session.flush()
            account_id = int(account.id)
            session.commit()
        self.credentials.set_bot_token(account_id, username or label, token)
        with self.db.session() as session:
            account = session.get(Account, account_id)
            if verification.get("ok"):
                account.last_verified_at = account.created_at
                account.last_error = None
            session.commit()
        self._audit(
            "bot_added", account_id,
            {"label": label, "username": username, "verified": bool(verification.get("ok"))},
            actor=actor,
        )
        if verification.get("ok") and self.on_added is not None:
            try:
                self.on_added(int(account_id))
            except Exception:  # enrolment must not lose the stored token
                log.exception("post-add hook failed for account #%s", account_id)
        return {
            "id": account_id,
            "label": label,
            "username": username,
            "verified": bool(verification.get("ok")),
            "error": str(verification.get("error") or ""),
        }

    def toggle(self, account_id: int, enabled: bool, *, actor: str = "manager") -> dict[str, Any]:
        with self.db.session() as session:
            account = session.get(Account, int(account_id))
            if account is None or account.kind != "bot":
                raise BotAdminError("ربات پیدا نشد")
            previous = bool(account.enabled)
            account.enabled = bool(enabled)
            account.status = "active" if enabled else "disabled"
            session.commit()
        self._audit("bot_toggled", account_id, {"previous": previous, "now": bool(enabled)},
                    actor=actor)
        return {"id": int(account_id), "enabled": bool(enabled)}

    def remove(self, account_id: int, *, actor: str = "manager") -> bool:
        with self.db.session() as session:
            account = session.get(Account, int(account_id))
            if account is None or account.kind != "bot":
                return False
            label = account.label
            in_use = (
                session.query(Destination)
                .filter(Destination.assigned_account_id == account.id)
                .count()
            )
            if in_use:
                raise BotAdminError(
                    f"این ربات به {in_use} گروه مقصد تخصیص داده شده است؛ اول آن گروه‌ها را "
                    "به ربات دیگری منتقل کنید"
                )
            bot = session.query(Bot).filter(Bot.account_id == account.id).first()
            if bot is not None:
                session.delete(bot)
                # Flush before the account delete, otherwise the relationship
                # cascade tries to delete the same bot row a second time.
                session.flush()
            session.delete(account)
            session.commit()
        self._audit("bot_removed", account_id, {"label": label}, actor=actor)
        return True

    def set_label(self, account_id: int, label: str, *,
                  actor: str = "manager") -> dict[str, Any]:
        """Rename a bot account: the label every panel and report shows.

        The token is untouched, so editing a name never needs the secret and
        never re-runs a network check.
        """
        text = (label or "").strip()[:256]
        if not text:
            raise BotAdminError("نام ربات خالی است")
        with self.db.session() as session:
            account = session.get(Account, int(account_id))
            if account is None or account.kind != "bot":
                raise BotAdminError("ربات پیدا نشد")
            previous = account.label
            account.label = text
            session.commit()
        self._audit("bot_label", account_id, {"previous": previous, "now": text},
                    actor=actor)
        return {"id": int(account_id), "label": text}

    def verify(self, account_id: int, *, actor: str = "manager") -> dict[str, Any]:
        """Real ``getMe`` check; the outcome is persisted, never assumed."""
        token = self.credentials.get_bot_token(int(account_id))
        if not token:
            raise BotAdminError("برای این ربات توکنی ذخیره نشده است")
        result = self.verifier(token)
        with self.db.session() as session:
            account = session.get(Account, int(account_id))
            if account is None:
                raise BotAdminError("ربات پیدا نشد")
            account.last_verified_at = None
            if result.get("ok"):
                account.status = "active"
                account.enabled = True
                account.last_error = None
            else:
                account.status = "error"
                account.last_error = str(result.get("error") or "")[:512]
            session.commit()
            account.last_verified_at = None
        if result.get("ok"):
            with self.db.session() as session:
                account = session.get(Account, int(account_id))
                from ..database.clock import utcnow

                account.last_verified_at = utcnow()
                session.commit()
        self._audit("bot_verified", account_id,
                    {"ok": bool(result.get("ok")),
                     "error": "" if result.get("ok") else str(result.get("error") or "")},
                    actor=actor)
        return {
            "id": int(account_id),
            "ok": bool(result.get("ok")),
            "username": str(result.get("username") or ""),
            "error": "" if result.get("ok") else str(result.get("error") or ""),
        }
