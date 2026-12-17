from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..database.models import Account, Customer, Setting, SubBotConfig
from .client import CloudClient, CloudClientError
from .engine import HybridEngine

log = logging.getLogger(__name__)

MANAGED_KEY = "hybrid_managed_accounts"
CUSTOMERS_DIGEST_KEY = "hybrid_customers_digest"
WEBHOOK_ALLOWED = ["message", "callback_query", "channel_post", "my_chat_member"]


class HybridService:
    """Owner-side half of the hybrid architecture.

    Enabled only when ``[cloud] enabled = true`` plus a URL and the shared
    secret. With any of those missing, every method is inert and the app behaves
    exactly like the local-only installation it was before.
    """

    def __init__(self, app) -> None:
        self.app = app
        self.config = app.config.cloud
        self.base_url = (self.config.base_url or "").rstrip("/")
        self.enabled = bool(
            self.config.enabled and self.base_url and self.config.engine_secret
        )
        self.engine_id = self._load_engine_id() if self.enabled else ""
        self.client = (
            CloudClient(
                self.base_url,
                self.engine_id,
                self.config.engine_secret,
                admin_token=self.config.admin_token,
                timeout=self.config.request_timeout,
                proxy_url=self._telegram_proxy_url(),
            )
            if self.enabled
            else None
        )
        self._managed: set[int] = self._load_managed() if self.enabled else set()
        self._lock = threading.RLock()
        self.last_sync_at = 0.0
        # The attempt stamp (success or failure) drives the retry schedule: a
        # failed sync must not be retried on every three-second loop turn.
        self.last_sync_attempt_at = 0.0
        self.sync_failures = 0
        self._sync_error_logged_at = 0.0
        self.last_heartbeat_at = 0.0
        self.pending_jobs = 0
        self.last_error = ""
        # Keys whose cloud edit still waits for this engine (K-074).
        self._pending_settings: list[str] = []
        self._webhook_warned: dict[int, float] = {}
        self._webhook_ok: set[int] = set()
        self.cloud_state = "unknown" if self.enabled else "disabled"
        self._engine = HybridEngine(self) if self.enabled else None
        self._started = False

    def _telegram_proxy_url(self) -> str:
        """The Bot API proxy doubles as the cloud DNS fallback (see CloudClient)."""
        try:
            return str(self.app.config.telegram.proxy_url or "")
        except AttributeError:
            return ""

    # ------------------------------------------------------------------ identity

    def _load_engine_id(self) -> str:
        path: Path = self.app.config.data_dir / "engine-id.txt"
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            pass
        value = uuid.uuid4().hex
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value + "\n", encoding="utf-8")
        except OSError:
            log.warning("could not persist the engine id; using a volatile one")
        return value

    def _load_managed(self) -> set[int]:
        try:
            with self.app.db.session() as session:
                row = session.get(Setting, MANAGED_KEY)
                if row is None or not row.value_json:
                    return set()
                value = json.loads(row.value_json)
                return {int(item) for item in value} if isinstance(value, list) else set()
        except Exception:  # noqa: BLE001 - a bad row is not a startup failure
            log.debug("_load_managed: ignored error", exc_info=True)
            return set()

    def _customers_digest(self) -> str:
        try:
            with self.app.db.session() as session:
                row = session.get(Setting, CUSTOMERS_DIGEST_KEY)
                if row is None or not row.value_json:
                    return ""
                value = json.loads(row.value_json)
                return str(value) if isinstance(value, str) else ""
        except Exception:  # noqa: BLE001
            log.debug("_customers_digest: ignored error", exc_info=True)
            return ""

    def _save_customers_digest(self, digest: str) -> None:
        try:
            payload = json.dumps(digest)
            with self.app.db.session() as session:
                row = session.get(Setting, CUSTOMERS_DIGEST_KEY)
                if row is None:
                    session.add(Setting(key=CUSTOMERS_DIGEST_KEY, value_json=payload))
                else:
                    row.value_json = payload
                session.commit()
        except Exception:  # noqa: BLE001
            log.warning("could not persist the customer mirror digest")

    def _save_managed(self) -> None:
        try:
            payload = json.dumps(sorted(self._managed))
            with self.app.db.session() as session:
                row = session.get(Setting, MANAGED_KEY)
                if row is None:
                    session.add(Setting(key=MANAGED_KEY, value_json=payload))
                else:
                    row.value_json = payload
                session.commit()
        except Exception:  # noqa: BLE001
            log.warning("could not persist the webhook-managed bot list")

    # -------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if not self.enabled or self._started:
            return
        self._started = True
        self._engine.start()

    def stop(self) -> None:
        if self._engine is not None:
            self._engine.stop()
        self._started = False

    def cloud_manages(self, account_id: Any) -> bool:
        """True when this bot's updates arrive through the Worker webhook.

        The local poller must stand down, otherwise Telegram answers both with
        a 409 until one of them deletes the webhook.
        """
        if not (self.enabled and self.config.webhook_managed):
            return False
        try:
            return int(account_id or 0) in self._managed
        except (TypeError, ValueError):
            return False

    # ----------------------------------------------------------------- payload

    def _bots_payload(self) -> list[dict[str, Any]]:
        manager_id = 0
        try:
            manager_id = int(self.app.manager_bot_account_id() or 0)
        except Exception:  # noqa: BLE001
            log.debug("_bots_payload: ignored error", exc_info=True)
            manager_id = 0
        with self.app.db.session() as session:
            accounts = (
                session.query(Account)
                .filter(
                    Account.platform == "telegram",
                    Account.kind == "bot",
                    Account.enabled.is_(True),
                )
                .order_by(Account.id)
                .all()
            )
            sub_rows = {int(row.account_id): row for row in session.query(SubBotConfig)}
            bots: list[dict[str, Any]] = []
            for account in accounts:
                account_id = int(account.id)
                row = sub_rows.get(account_id)
                if row is not None and not row.enabled:
                    continue
                token = self.app.credentials.get_bot_token(account_id)
                if not token:
                    continue
                config: dict[str, Any] = {}
                if row is not None and row.config_json:
                    try:
                        config = json.loads(row.config_json) or {}
                    except (TypeError, ValueError):
                        config = {}
                bots.append(
                    {
                        "account_id": account_id,
                        "username": str(
                            (row.username if row is not None else "")
                            or account.label
                            or ""
                        ),
                        # Sent over TLS and stored AES-GCM encrypted by the
                        # Worker; it never appears in logs or the repository.
                        "token": token,
                        "enabled": True,
                        "manager": account_id == manager_id,
                        "config": {
                            # The cloud admin panel authorises its owner with the
                            # same ids the local panel trusts.
                            "admin_ids": [
                                int(value)
                                for value in (
                                    getattr(self.app.config.telegram, "admin_ids", None) or []
                                )
                            ],
                            "manager": account_id == manager_id,
                            "welcome": str(config.get("welcome") or ""),
                            "title": str(config.get("title") or ""),
                            "menus": config.get("menus") or [],
                            "buttons": config.get("buttons") or [],
                            "require_membership": bool(
                                config.get("require_membership", True)
                            ),
                        },
                    }
                )
        return bots

    def _plans_payload(self) -> list[dict[str, Any]]:
        try:
            plans = self.app.plans.list_plans(include_inactive=False)
        except Exception:  # noqa: BLE001 - the mirror is optional
            log.warning("could not read plans for the cloud mirror")
            return []
        result = []
        for index, plan in enumerate(plans):
            result.append(
                {
                    "code": str(plan.get("code") or ""),
                    "name": str(plan.get("name") or ""),
                    "price_toman": int(plan.get("price_toman") or 0),
                    "group_limit": int(plan.get("group_limit") or 0),
                    "duration_days": int(plan.get("duration_days") or 0),
                    "active": bool(plan.get("active", True)),
                    "sort": index,
                }
            )
        return result

    def _payments_payload(self) -> dict[str, Any]:
        settings: dict[str, Any] = {}
        try:
            settings = self.app.payments.settings()
        except Exception:  # noqa: BLE001
            log.warning("could not read the card settings for the cloud mirror")
        support_url = ""
        try:
            from ..sub_bots import SUPPORT_URL

            support_url = str(SUPPORT_URL or "")
        except Exception:  # noqa: BLE001
            log.debug("_payments_payload: ignored error", exc_info=True)
            support_url = ""
        return {
            "card_number": str(settings.get("card_number") or ""),
            "card_owner": str(settings.get("card_owner") or ""),
            "instructions": str(settings.get("instructions") or ""),
            "support_url": support_url,
            "configured": bool(settings.get("configured")),
        }

    def _customers_payload(self) -> list[dict[str, Any]]:
        try:
            with self.app.db.session() as session:
                rows = session.query(Customer).all()
                return [
                    {
                        "telegram_user_id": str(row.telegram_user_id or ""),
                        "code": row.code or "",
                        "display_name": row.display_name or "",
                        "status": row.status or "",
                        "balance": int(row.balance or 0),
                        "plan_code": row.plan_code or "",
                        "group_limit": int(row.group_limit or 0),
                        "daily_limit": int(row.daily_limit or 0),
                        "daily_used": int(row.daily_used or 0),
                    }
                    for row in rows
                    if row.telegram_user_id
                ]
        except Exception:  # noqa: BLE001
            log.warning("could not read customers for the cloud mirror")
            return []

    # -------------------------------------------------------------------- sync

    @staticmethod
    def _payload_hash(value: Any) -> str:
        """Stable content hash of a sync section (order and spacing free)."""
        try:
            blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            blob = repr(value)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _log_sync_failure(self, exc: Exception) -> None:
        """One line per outage, then at most one every ten minutes."""
        now = time.monotonic()
        if self.sync_failures == 1 or now - self._sync_error_logged_at >= 600:
            self._sync_error_logged_at = now
            log.warning(
                "cloud sync failed (%s in a row): %s", self.sync_failures, exc
            )
        else:
            log.debug(
                "cloud sync still failing (%s in a row): %s",
                self.sync_failures,
                exc,
            )

    def sync(self) -> dict[str, Any]:
        if not self.enabled or self.client is None:
            return {"ok": False, "reason": "cloud layer is disabled"}
        with self._lock:
            self.last_sync_attempt_at = time.time()
            customers = self._customers_payload()
            digest = hashlib.sha256(
                json.dumps(customers, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            # Only push the customer mirror when it changed: D1's free plan
            # allows 100k rows written per day, so a blind rewrite every five
            # minutes would exhaust it.
            changed = digest != self._customers_digest()
            plans = self._plans_payload()
            payments = self._payments_payload()
            payload = {
                "bots": self._bots_payload(),
                "plans": plans,
                "payments": payments,
                # K-074: the cloud holds these. While an owner edit waits for
                # this engine, it refuses the local copy and keeps its value;
                # once we send the same content back, it accepts us again.
                "plans_hash": self._payload_hash(plans),
                "payments_hash": self._payload_hash(payments),
                "customers": customers if changed else [],
                "customers_included": changed,
            }
            try:
                answer = self.client.sync(payload)
            except CloudClientError as exc:
                self.cloud_state = "offline"
                self.last_error = str(exc)[:300]
                self.sync_failures += 1
                self._log_sync_failure(exc)
                raise
            previous_failures = self.sync_failures
            self.last_sync_at = time.time()
            self.sync_failures = 0
            self.cloud_state = "online"
            self.last_error = ""
            pending = sorted(
                key
                for key, value in (answer.get("settings") or {}).items()
                if isinstance(value, dict) and value.get("pending")
            )
            if pending != self._pending_settings:
                self._pending_settings = pending
                log.info(
                    "cloud settings waiting for this engine, local write skipped: %s",
                    ", ".join(pending) if pending else "none",
                )
            # One line per successful sync makes recovery visible in mpp.log;
            # a failure storm used to be the only trace the mirror left behind.
            log.info(
                "cloud sync ok%s: %s bot(s), %s pending job(s), settings pending: %s",
                f" after {previous_failures} failure(s)" if previous_failures else "",
                len(answer.get("bots") or []),
                answer.get("pending_jobs", 0),
                ", ".join(pending) if pending else "none",
            )
            if changed:
                self._save_customers_digest(digest)
            if self.config.webhook_managed:
                self._apply_webhooks(answer.get("bots") or [])
            return answer

    def _adapter(self, account_id: int):
        token = self.app.credentials.get_bot_token(int(account_id))
        if not token:
            return None
        from ..platforms.telegram_bot import TelegramBotAdapter

        telegram = self.app.config.telegram
        proxy = self.app.config.proxy
        return TelegramBotAdapter(
            token,
            telegram.api_base,
            proxy_url=telegram.proxy_url,
            require_proxy=bool(proxy.enabled and proxy.required),
            proxy_host=proxy.host,
            proxy_port=(
                proxy.socks_port if proxy.kind == "socks5" else proxy.http_port
            ),
        )

    @staticmethod
    def _call_with_retry(adapter, method: str, fields: dict[str, Any]) -> Any:
        """A freshly started tunnel can drop the first TLS handshake.

        Registering a webhook is idempotent, so a short bounded retry is safe
        and avoids leaving a bot on local polling after a transient EOF.
        """
        last: Exception | None = None
        for attempt in range(3):
            try:
                return adapter.call(method, fields)
            except Exception as exc:  # noqa: BLE001 - retried below
                last = exc
                time.sleep(1.5 * (attempt + 1))
        assert last is not None
        raise last

    def _apply_webhooks(self, bots: list[dict[str, Any]]) -> None:
        managed: set[int] = set()
        for item in bots:
            if item.get("enabled") is False:
                continue
            try:
                account_id = int(item.get("account_id") or 0)
            except (TypeError, ValueError):
                continue
            url = str(item.get("webhook_url") or "")
            secret = str(item.get("secret_token") or "")
            if not account_id or not url or not secret:
                continue
            adapter = self._adapter(account_id)
            if adapter is None:
                continue
            fields = {
                "url": url,
                "secret_token": secret,
                "allowed_updates": WEBHOOK_ALLOWED,
                "drop_pending_updates": False,
            }
            try:
                self._call_with_retry(adapter, "setWebhook", fields)
            except Exception as exc:  # noqa: BLE001 - stays on local polling
                # Every sync retries six webhooks: one warning per bot per hour
                # keeps the log readable while the tunnel is unavailable. A
                # real failure still produces a warning; the repeated retries
                # that fail the same way stay at debug level.
                self._webhook_ok.discard(account_id)
                now = time.monotonic()
                last_warned = self._webhook_warned.get(account_id)
                # A fresh boot starts monotonic near zero, so "last warning
                # plus an hour" must not be compared against zero to mean
                # "already warned": the first real failure must always log.
                if last_warned is None or now - last_warned >= 3600:
                    self._webhook_warned[account_id] = now
                    log.warning(
                        "could not set the webhook for bot #%s (%s); local polling "
                        "keeps running",
                        account_id,
                        exc,
                    )
                else:
                    log.debug(
                        "webhook for bot #%s still unavailable: %s", account_id, exc
                    )
                # Keep a previously managed bot managed: its webhook is still
                # registered at Telegram, so polling it would steal updates.
                if account_id in self._managed:
                    managed.add(account_id)
                continue
            managed.add(account_id)
            # A working sync must not write six lines every five minutes:
            # announce each bot once per process and again after a recovery.
            recovered = self._webhook_warned.pop(account_id, None) is not None
            if recovered or account_id not in self._webhook_ok:
                self._webhook_ok.add(account_id)
                log.info("bot #%s answers through the cloud webhook", account_id)

        for account_id in sorted(self._managed - managed):
            adapter = self._adapter(account_id)
            if adapter is None:
                continue
            try:
                adapter.call(
                    "deleteWebhook", {"drop_pending_updates": False}
                )
                log.info("bot #%s returned to local polling", account_id)
            except Exception:  # noqa: BLE001
                log.warning("could not delete the webhook of bot #%s", account_id)

        self._managed = managed
        self._save_managed()

    def set_webhooks_via_cloud(self, enabled: bool = True) -> dict[str, Any]:
        """Let Cloudflare register the webhooks with the encrypted tokens.

        This is the bootstrap path: the local tunnel may be down or the PC off,
        but the Worker can still reach api.telegram.org. Without it, a broken
        tunnel would also make the always-on layer impossible to switch on.
        """
        if not (self.enabled and self.client is not None and self.config.admin_token):
            return {
                "ok": False,
                "reason": "cloud layer or admin token is not configured",
            }
        answer = self.client.admin_post("/api/webhooks", {"enabled": enabled})
        if enabled:
            self._managed = {
                int(item.get("account_id") or 0)
                for item in answer.get("results") or []
                if item.get("ok")
            }
        else:
            self._managed = set()
        self._save_managed()
        return answer

    def clear_webhooks(self) -> dict[str, Any]:
        """Owner-initiated return to fully local long polling."""
        with self._lock:
            removed: list[int] = []
            for account_id in sorted(self._managed):
                adapter = self._adapter(account_id)
                if adapter is None:
                    continue
                try:
                    adapter.call(
                        "deleteWebhook", {"drop_pending_updates": False}
                    )
                    removed.append(account_id)
                except Exception as exc:  # noqa: BLE001
                    log.warning(
                        "could not delete the webhook of bot #%s: %s",
                        account_id,
                        exc,
                    )
            self._managed = set()
            self._save_managed()
            return {"ok": True, "removed": removed}

    # ------------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        queue: dict[str, Any] = {}
        try:
            queue = self.app.queue.stats()
        except Exception:  # noqa: BLE001
            log.debug("status: ignored error", exc_info=True)
            queue = {}
        return {
            "enabled": self.enabled,
            "cloud_url": self.base_url,
            "engine_id": self.engine_id,
            "webhook_managed": bool(self.config.webhook_managed),
            "managed_accounts": sorted(self._managed),
            "cloud_state": self.cloud_state,
            "last_sync_at": self.last_sync_at,
            "last_heartbeat_at": self.last_heartbeat_at,
            "last_error": self.last_error,
            "engine": self._engine.stats() if self._engine is not None else {},
            "tunnel": self._tunnel_state(),
            "local_queue": {
                "pending": int(queue.get("pending", 0) or 0),
                "publishing": int(queue.get("publishing", 0) or 0),
                "active_jobs": int(queue.get("active_jobs", 0) or 0),
            },
        }

    def _tunnel_state(self) -> dict[str, Any]:
        """Tunnel health as the owner report last saw it (empty = not yet)."""
        try:
            from ..ops.report import tunnel_snapshot

            return tunnel_snapshot(self.app)
        except Exception:  # noqa: BLE001 - status must never fail
            log.debug("status: tunnel state unavailable", exc_info=True)
            return {}

    def snapshot(self) -> dict[str, Any]:
        """Status + the cloud's own view (owner token only, read-only)."""
        info = self.status()
        if self.enabled and self.client is not None and self.config.admin_token:
            try:
                info["cloud"] = self.client.infra()
            except Exception as exc:  # noqa: BLE001 - shown in the panel
                info["cloud_error"] = str(exc)[:300]
                info["cloud_state"] = "error"
        return info
