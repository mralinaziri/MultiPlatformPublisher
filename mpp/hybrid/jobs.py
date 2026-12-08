from __future__ import annotations

import asyncio
import logging
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

log = logging.getLogger(__name__)


class UnsupportedKind(RuntimeError):
    """The cloud asked for work this engine does not implement."""


def _manager_account(app) -> int:
    """The manager bot's account id; its panel is not a sub-bot."""
    telegram = getattr(getattr(app, "config", None), "telegram", None)
    return int(getattr(telegram, "admin_bot_account_id", 0) or 0)


# One admin update may run an AI answer or a receipt flow. It still has to end:
# a command that never returned used to hold the engine thread forever, so the
# heartbeat stopped and the cloud reported the engine as offline while the
# process was perfectly alive.
ADMIN_UPDATE_TIMEOUT = 120.0


def _hand_to_admin_panel(app, update: dict[str, Any]) -> None:
    poller = getattr(app, "bot_poller", None)
    if poller is None or not hasattr(poller, "handle_webhook_update"):
        raise UnsupportedKind("the manager bot poller is not running")
    loop = getattr(poller, "loop", None)
    if loop is None or loop.is_closed():
        # No poller loop is running (startup, tests, a disabled poller): running
        # the coroutine here cannot compete with a live loop.
        asyncio.run(poller.handle_webhook_update(update))
        return
    future = asyncio.run_coroutine_threadsafe(
        poller.handle_webhook_update(update), loop
    )
    try:
        future.result(timeout=ADMIN_UPDATE_TIMEOUT)
    except FutureTimeout as exc:
        future.cancel()
        raise UnsupportedKind(
            "the manager bot did not answer within "
            f"{int(ADMIN_UPDATE_TIMEOUT)}s"
        ) from exc


def _bot_update(app, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """One Telegram update that needs the local database / MTProto / AI."""
    # Imported lazily: the hybrid layer must not create import cycles with the
    # app, and a metadata-only run (panel, CLI status) stays light.
    from ..sub_bots import MembershipGate, arm_payment, handle_update

    account_id = int(payload.get("account_id") or 0)
    update = payload.get("update") or {}
    if not account_id or not isinstance(update, dict) or not update:
        raise UnsupportedKind("bot_update needs account_id and update")

    if account_id == _manager_account(app):
        # The cloud queues every bot's update as bot_update, and the manager bot
        # is deliberately not a sub-bot (no sub_bot_configs row); its commands
        # belong to the admin panel.
        _hand_to_admin_panel(app, update)
        return "done", {"account_id": account_id, "route": "admin"}

    transport = app.sub_bots.transport_for(account_id)
    if transport is None:
        raise UnsupportedKind(f"bot #{account_id} has no stored token")
    config = app.sub_bots.config_for(account_id)
    username = app.sub_bots.username_for(account_id)

    plan_code = str(payload.get("plan_code") or "").strip()
    if plan_code:
        # The card screen was shown by the Worker while this PC may have been
        # offline; the armed plan travels with the job so the photo is filed
        # against the right price.
        try:
            plan = app.plans.get(plan_code)
        except Exception:  # noqa: BLE001 - an unknown code is not a receipt
            log.debug("_bot_update: ignored error", exc_info=True)
            plan = None
        sender = ((update.get("message") or {}).get("from") or {})
        if plan:
            arm_payment(account_id, sender.get("id"), plan)

    replies = handle_update(
        config,
        update,
        transport,
        app=app,
        account_id=account_id,
        bot_username=username,
        gate=MembershipGate(transport),
    )
    return "done", {"replies": len(replies or [])}


def _channel_post(app, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    update = payload.get("update") or {}
    post = update.get("channel_post") if isinstance(update, dict) else None
    if not post:
        raise UnsupportedKind("channel_post without a post")
    # The collector is idempotent per (source, chat, message) and writes the
    # same row the local poller would have written, so a replay is harmless.
    app.bot_collector.record_update(update)
    return "done", {"message_id": post.get("message_id")}


def _admin_update(app, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    update = payload.get("update") or {}
    _hand_to_admin_panel(app, update)
    return "done", {}


def _admin_command(app, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A write the cloud panel accepted while this computer was away."""
    from .commands import apply as apply_command

    result = apply_command(app, payload)
    return "done", result


HANDLERS = {
    "ping": lambda app, payload: ("done", {"pong": True}),
    "bot_update": _bot_update,
    "channel_post": _channel_post,
    "admin_update": _admin_update,
    "admin_command": _admin_command,
}


def execute(app, job: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Run one claimed job and return ``(state, result)``.

    Raising is safe: the caller records ``failed`` and reports it. No job is
    re-executed automatically after an exception (ADR-007).
    """
    kind = str(job.get("kind") or "")
    handler = HANDLERS.get(kind)
    if handler is None:
        raise UnsupportedKind(f"unknown job kind: {kind or '<empty>'}")
    payload = job.get("payload") or {}
    if not isinstance(payload, dict):
        raise UnsupportedKind("job payload is not an object")
    return handler(app, payload)
