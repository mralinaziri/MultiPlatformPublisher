from __future__ import annotations

import asyncio
import json
import logging

from ..database.clock import utcnow

log = logging.getLogger(__name__)

OFFSET_KEY = "telegram_update_offset"
LAST_POLL_KEY = "telegram_last_poll"
LAST_ERROR_KEY = "telegram_last_poll_error"
POLL_FAILURES_KEY = "telegram_poll_failures"

# ``getUpdates`` only returns the kinds listed here, so the membership update is
# named explicitly: without it Telegram never tells a bot that an admin removed
# it, and the matrix would wait for the next scheduled scan (phase 3, item 1).
ALLOWED_UPDATES = ["message", "callback_query", "channel_post", "my_chat_member"]


def apply_membership_update(app, payload: dict, *, source: str = "collector") -> dict:
    """Route one ``my_chat_member`` payload into the cooperation matrix.

    Telegram sends this update to the bot whose own membership changed, and this
    poller runs with that bot's token, so the answer is trustworthy without any
    extra call. A missing module or a broken answer is logged and ignored: the
    update loop must keep running.
    """
    matrix = getattr(getattr(app, "cooperation", None), "matrix", None)
    apply = getattr(matrix, "apply_chat_member", None)
    if not callable(apply) or not payload:
        return {"applied": False, "reason": "no_matrix"}
    try:
        return apply({"my_chat_member": payload}, source=source) or {}
    except Exception:  # noqa: BLE001 - one bad update never stops polling
        log.exception("membership update could not be stored")
        return {"applied": False, "reason": "error"}


class BotUpdatePoller:
    """Single long-polling loop for the manager bot.

    Only ONE consumer may call getUpdates for a token; a second loop would steal
    updates and corrupt the offset. This poller therefore handles both the admin
    panel commands and the source-channel collector. The offset is persisted
    before it is acknowledged so a restart re-delivers rather than loses posts;
    Telegram itself only retains updates for 24 hours.
    """

    def __init__(self, app, *, adapter=None, admin_bot=None, prefix: str = "",
                 allowed_updates: list[str] | None = None,
                 label: str = "", account_id: int | None = None) -> None:
        self.app = app
        # Telegram allows exactly one getUpdates consumer PER TOKEN, so a second
        # bot account gets its own poller (its own offset) instead of sharing
        # the manager bot's. The manager bot keeps the default adapter/panel.
        self.adapter = adapter if adapter is not None else app.adapters.get("telegram:bot")
        self.admin_bot = (
            admin_bot if admin_bot is not None else getattr(app, "admin_bot", None)
        )
        self.prefix = prefix
        self.allowed_updates = list(allowed_updates or ALLOWED_UPDATES)
        self.label = label or "manager bot"
        # Set for a second bot account: a chat it joins becomes its destination.
        self.account_id = account_id
        self._stop = asyncio.Event()
        # Exposed so an update delivered by the cloud can be run ON this loop
        # instead of starting a second one in the hybrid engine thread.
        self.loop: asyncio.AbstractEventLoop | None = None

    def _key(self, key: str) -> str:
        """Per-bot setting rows: two pollers must never share an offset."""
        return f"{self.prefix}{key}"

    def request_stop(self) -> None:
        self._stop.set()

    def _get_setting(self, key: str, default=None):
        with self.app.db.session() as session:
            from ..database.models import Setting

            row = session.get(Setting, key)
            if row is None:
                return default
            try:
                return json.loads(row.value_json)
            except (TypeError, ValueError):
                return default

    def _set_setting(self, key: str, value) -> None:
        with self.app.db.session() as session:
            from ..database.models import Setting

            row = session.get(Setting, key)
            payload = json.dumps(value)
            if row is None:
                session.add(Setting(key=key, value_json=payload))
            else:
                row.value_json = payload
                row.updated_at = utcnow()
            session.commit()

    async def _bootstrap_offset(self) -> int:
        """First run: anchor at the newest pending update, never backfill history."""
        stored = self._get_setting(self._key(OFFSET_KEY))
        if stored is not None:
            return int(stored)
        try:
            payload = await self.adapter.get_updates(
                offset=-1, timeout=0, limit=1, allowed_updates=self.allowed_updates
            )
        except Exception as exc:
            if getattr(exc, "code", None) == 409:
                try:
                    await self.adapter.delete_webhook(drop_pending_updates=False)
                    log.warning("removed an existing bot webhook before anchoring")
                except Exception as delete_exc:  # noqa: BLE001
                    log.warning("could not remove bot webhook: %s", delete_exc)
            log.warning("bot offset bootstrap failed: %s", exc)
            raise RuntimeError("bot offset bootstrap failed") from exc
        updates = payload.get("result") or []
        offset = int(updates[-1]["update_id"]) + 1 if updates else 0
        self._set_setting(self._key(OFFSET_KEY), offset)
        log.info(
            "bot offset anchored at %s (%s); historical posts are not processed",
            offset, "after newest update" if updates else "empty queue",
        )
        return offset

    async def poll_once(self, timeout: int | None = None) -> int:
        """Fetch one batch, persist channel posts, dispatch admin commands.

        Returns the number of updates handled. The offset is advanced only after
        channel posts are committed by the collector.
        """
        if self.adapter is None or not self.adapter.enabled:
            return 0
        hybrid = getattr(self.app, "hybrid", None)
        if hybrid is not None:
            account_id = self.account_id
            if account_id is None:
                try:
                    account_id = self.app.manager_bot_account_id()
                except Exception:  # noqa: BLE001
                    log.debug("poll_once: ignored error", exc_info=True)
                    account_id = None
            if hybrid.cloud_manages(account_id):
                # The Cloudflare webhook owns this token while the hybrid layer
                # is active; getUpdates would get a 409 and delete the webhook.
                await asyncio.sleep(2)
                return 0
        try:
            offset = await self._bootstrap_offset()
        except RuntimeError:
            return 0
        poll_timeout = int(timeout if timeout is not None else getattr(
            self.app.config.telegram, "update_poll_timeout", 25
        ))
        try:
            payload = await self.adapter.get_updates(
                offset=offset, timeout=poll_timeout, limit=100,
                allowed_updates=self.allowed_updates,
            )
        except Exception as exc:  # noqa: BLE001 - network/API outage
            # A webhook set elsewhere makes getUpdates fail with 409. This is a
            # local long-polling service, so remove the webhook once and retry.
            if getattr(exc, "code", None) == 409:
                try:
                    await self.adapter.delete_webhook(drop_pending_updates=False)
                    log.warning("removed an existing bot webhook; long polling resumed")
                except Exception as delete_exc:  # noqa: BLE001
                    log.warning("could not remove bot webhook: %s", delete_exc)
                return 0
            failures = int(self._get_setting(self._key(POLL_FAILURES_KEY), 0) or 0) + 1
            self._set_setting(self._key(POLL_FAILURES_KEY), failures)
            self._set_setting(self._key(LAST_ERROR_KEY), f"{type(exc).__name__}: {exc}")
            self.app.metrics.incr("bot_poll_failures")
            log.warning("bot getUpdates failed (%s); retrying in 5s", exc)
            await asyncio.sleep(5)
            return 0

        updates = payload.get("result") or []
        for update in updates:
            try:
                update_id = int(update.get("update_id"))
            except (TypeError, ValueError):
                continue
            if "my_chat_member" in update:
                # Telegram tells a bot every time it is added to or removed from
                # a chat. Logging it makes "is the bot in this group?" answerable
                # without guessing at usernames or chat ids.
                self._log_membership(update.get("my_chat_member") or {})
            elif "channel_post" in update:
                await asyncio.to_thread(self.app.bot_collector.record_update, update)
            elif self.admin_bot is not None:
                try:
                    await self.admin_bot.handle_update(update)
                except Exception:
                    log.exception("admin command failed for update %s", update_id)
            offset = max(offset, update_id + 1)
            self._set_setting(self._key(OFFSET_KEY), offset)

        # The collector loop flushes pending rows after the album debounce;
        # polling keeps running so late album parts are persisted first.
        self._set_setting(self._key(LAST_POLL_KEY), utcnow().isoformat())
        self._set_setting(self._key(LAST_ERROR_KEY), "")
        self._set_setting(self._key(POLL_FAILURES_KEY), 0)
        if updates:
            self.app.metrics.incr("bot_updates_received", float(len(updates)))
        return len(updates)

    def _log_membership(self, payload: dict) -> None:
        chat = payload.get("chat") or {}
        new = (payload.get("new_chat_member") or {}).get("status", "")
        old = (payload.get("old_chat_member") or {}).get("status", "")
        chat_id = chat.get("id")
        title = chat.get("title") or chat.get("username") or ""
        log.info(
            "%s membership changed: chat_id=%s title=%s %s -> %s",
            self.label, chat_id, title, old or "?", new or "?",
        )
        # The live path: the matrix is written now, not at the next scan.
        if self.app is not None:
            apply_membership_update(
                self.app, payload, source=f"collector:{self.label}"[:24]
            )
        # A membership row is also a durable breadcrumb for the operator.
        if self.app is None or chat_id is None:
            return
        try:
            from ..database.clock import utcnow
            from ..database.models import Setting

            key = f"{self.prefix}membership_log"
            with self.app.db.session() as session:
                row = session.get(Setting, key)
                try:
                    items = json.loads(row.value_json) if row is not None else []
                except (TypeError, ValueError):
                    items = []
                items.append(
                    {
                        "chat_id": str(chat_id),
                        "title": title,
                        "old": old,
                        "new": new,
                        "at": utcnow().isoformat(),
                    }
                )
                payload_json = json.dumps(items[-500:], ensure_ascii=False)
                if row is None:
                    session.add(Setting(key=key, value_json=payload_json))
                else:
                    row.value_json = payload_json
                    row.updated_at = utcnow()
                session.commit()
        except Exception:
            log.exception("could not store the membership row")
        self._assign_destination(str(chat_id), title, new)

    def _assign_destination(self, chat_id: str, title: str, status: str) -> None:
        """Point an existing destination at the bot that just joined it.

        Sending is still gated by a live permission check, so this only records
        the correct owner; nothing is published here.
        """
        if status not in {"member", "administrator", "creator"} or not self.account_id:
            return
        try:
            from ..database.models import Destination

            with self.app.db.session() as session:
                candidates = [chat_id]
                if chat_id.startswith("-100"):
                    candidates.append(chat_id[4:])
                destination = (
                    session.query(Destination)
                    .filter(Destination.external_id.in_(candidates))
                    .first()
                )
                if destination is None:
                    # A chat this bot was just added to becomes a destination of
                    # its own, so no manual bookkeeping is needed. The source
                    # channel is never turned into a destination.
                    from ..database.models import Source

                    variants = [chat_id]
                    if chat_id.startswith("-100"):
                        variants.append(chat_id[4:])
                    is_source = (
                        session.query(Source)
                        .filter(Source.external_id.in_(variants))
                        .first()
                        is not None
                    )
                    if is_source:
                        log.info(
                            "account #%s was added to the source channel (%s); "
                            "it is not a destination",
                            self.account_id, chat_id,
                        )
                        return
                    created = Destination(
                        platform="telegram",
                        external_id=chat_id,
                        title=title or chat_id,
                        kind="group",
                        assigned_account_id=self.account_id,
                        enabled=True,
                    )
                    session.add(created)
                    session.commit()
                    log.info(
                        "new destination #%s created for '%s' and bound to account #%s",
                        created.id, created.title, self.account_id,
                    )
                    return
                if destination.assigned_account_id == self.account_id:
                    return
                destination.assigned_account_id = self.account_id
                session.commit()
                log.info(
                    "destination #%s (%s) now sends through account #%s",
                    destination.id, destination.title or chat_id, self.account_id,
                )
        except Exception:
            log.exception("could not assign destination %s", chat_id)

    async def run_forever(self) -> None:
        self.loop = asyncio.get_running_loop()
        log.info("%s polling started (channel_post + admin panel)", self.label)
        try:
            if self.admin_bot is not None:
                # Replace any older command menu with the fresh one on startup.
                await self.admin_bot.register_commands()
            while not self._stop.is_set():
                handled = await self.poll_once()
                if handled == 0:
                    # poll_once already sleeps on failures; a successful empty long
                    # poll returns immediately, so add a tiny guard against a busy loop.
                    await asyncio.sleep(0.2)
        finally:
            self.loop = None

    async def handle_webhook_update(self, update: dict) -> None:
        """Process one update delivered by the cloud layer (no polling)."""
        if not isinstance(update, dict) or not update:
            return
        if "my_chat_member" in update:
            self._log_membership(update.get("my_chat_member") or {})
            return
        if "channel_post" in update:
            await asyncio.to_thread(self.app.bot_collector.record_update, update)
            return
        if self.admin_bot is not None:
            await self.admin_bot.handle_update(update)

    def status(self) -> dict:
        return {
            "enabled": bool(self.adapter is not None and self.adapter.enabled),
            "label": self.label,
            "offset": self._get_setting(self._key(OFFSET_KEY)),
            "last_poll": self._get_setting(self._key(LAST_POLL_KEY)),
            "last_error": self._get_setting(self._key(LAST_ERROR_KEY), ""),
            "failures": self._get_setting(self._key(POLL_FAILURES_KEY), 0),
            "collector": self.app.bot_collector.stats(),
        }
