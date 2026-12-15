"""One button router for the cooperation module (phase 3).

Both surfaces — the owner's manager bot and every customer sub-bot — render the
same flow. Instead of writing the same ``if data.startswith(...)`` tree twice,
they both call :func:`handle` and send whatever text and keyboard come back.

The router is synchronous and pure apart from the service calls it makes: it
never talks to Telegram itself. That is why the tests can drive every button
with a simulated sender and no network.
"""

from __future__ import annotations

import logging
from typing import Any

from . import texts

log = logging.getLogger(__name__)

# Callback prefix -> report reason. One button, one reason, one row.
REPORT_PREFIXES: dict[str, str] = {
    "co:reject:": "refuses_bots",
    "co:badlink:": "bad_link",
    "co:denied:": "admin_denied",
}


def _full_name(user: dict[str, Any]) -> str:
    return " ".join(
        part for part in (user.get("first_name"), user.get("last_name")) if part
    ).strip()


def _text(text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
    return {"kind": "text", "text": text[:4000], "markup": markup}


def _alert(text: str) -> dict[str, Any]:
    return {"kind": "alert", "alert": text[:200]}


def _task_id(data: str) -> int:
    return int(data.rsplit(":", 1)[-1])


def _request(service, user_id: str, user: dict[str, Any], *, next_task: bool
             ) -> dict[str, Any]:
    outcome = service.request_task(
        user_id, next_task=next_task,
        username=str(user.get("username") or ""),
        full_name=_full_name(user), actor="helper",
    )
    state = str(outcome.get("state") or "")
    if state == "task":
        text, markup = texts.task_view(outcome["task"])
        return _text(text, markup)
    if state == "open":
        text, markup = texts.waiting_view(outcome["task"])
        return _text(text, markup)
    if state == "cooldown":
        text, markup = texts.cooldown_view(int(outcome.get("seconds") or 3))
        return _text(text, markup)
    if state == "no_bots":
        text, markup = texts.no_bots_view()
        return _text(text, markup)
    if state == "blocked":
        return _text(
            "⛔ حساب همکاری تو مسدود است. با مدیریت تماس بگیر.",
            {"inline_keyboard": [[{"text": "🔙 بازگشت", "callback_data": "co:back"}]]},
        )
    if state in {"at_capacity", "daily_limit"}:
        text, markup = texts.no_task_view(service.stats())
        return _text(text, markup)
    text, markup = texts.no_task_view(service.stats())
    return _text(text, markup)


def _report(service, user_id: str, data: str, reason: str) -> dict[str, Any]:
    outcome = service.report_issue(user_id, _task_id(data), reason)
    text, markup = texts.report_result_view(outcome)
    return _text(text, markup)


def handle_admin_text(service, user_id: str, text: str):
    """The owner's next plain message after «✏️ اصلاح» is the new identifier.

    Returns ``(text, markup)`` when a repair was in progress, ``None`` when the
    message belongs to some other owner flow (the caller keeps its own path).
    """
    uid = str(user_id or "").strip()
    if not uid.isdigit():
        return None
    try:
        group_id = service.pending_fix(uid)
    except Exception:  # noqa: BLE001 - no pending state is the normal case
        log.debug("cooperation router: pending fix unreadable", exc_info=True)
        return None
    if not group_id:
        return None
    try:
        outcome = service.fix_identifier(group_id, text, actor="manager")
    except ValueError as exc:
        # The prompt stays open: one bad paste must not lose the group.
        return f"⛔ {exc}\n\nشناسهٔ درست را بفرست یا «بازگشت» را بزن.", texts.fix_prompt_view(group_id)[1]
    service.clear_pending_fix(uid)
    return texts.fix_result_view(outcome)


def handle(service, *, user: dict[str, Any], data: str,
           is_admin: bool = False) -> dict[str, Any]:
    """Answer one cooperation callback. Never raises for a user-facing error."""
    data = str(data or "").strip()
    user_id = str((user or {}).get("id") or "").strip()

    if data in {"co:menu", "co:start:welcome"}:
        text, markup = texts.welcome_view(is_admin=is_admin)
        return _text(text, markup)
    if data == "co:back":
        return {"kind": "back"}
    if data == "co:guide":
        text, markup = texts.guide_view()
        return _text(text, markup)
    if data == "co:contact":
        text, markup = texts.contact_view()
        return _text(text, markup)

    # Needs-fix queue: a group no bot can check until the owner fixes its id.
    if data == "co:fix" or data.startswith("co:fixone:"):
        if not is_admin:
            return _alert("این بخش فقط برای مدیر است.")
        if data == "co:fix":
            text, markup = texts.fix_list_view(service.needs_fix(limit=10))
            return _text(text, markup)
        try:
            group_id = _task_id(data)
        except ValueError:
            return _alert("شناسهٔ گروه نامعتبر است.")
        service.set_pending_fix(user_id, group_id)
        text, markup = texts.fix_prompt_view(group_id)
        return _text(text, markup)

    # The owner's review queue. It is not a volunteer screen.
    if data == "co:reports" or data.startswith("co:accept:") or data.startswith("co:dismiss:"):
        if not is_admin:
            return _alert("این بخش فقط برای مدیر است.")
        if data == "co:reports":
            text, markup = texts.reports_view(service.report_rows())
            return _text(text, markup)
        try:
            report_id = _task_id(data)
        except ValueError:
            return _alert("شناسهٔ گزارش نامعتبر است.")
        decision = "accepted" if data.startswith("co:accept:") else "dismissed"
        try:
            outcome = service.decide_report(report_id, decision, actor="manager")
        except ValueError as exc:
            return _alert(str(exc))
        text, markup = texts.reports_view(service.report_rows())
        note = "ثبت شد." if outcome.get("state") == "decided" else "این گزارش قبلاً بسته شده است."
        return _text(f"{note}\n\n{text}", markup)

    if not user_id.isdigit():
        return _alert("برای ثبت همکاری، ربات را از منوی اصلی باز کن.")

    if data == "co:guide":
        text, markup = texts.guide_view()
        return _text(text, markup)
    if data == "co:history":
        rows = service.helper_history(user_id)
        text, markup = texts.history_view(rows)
        return _text(text, markup)
    if data == "co:status":
        text, markup = texts.status_view(service.helper_status(user_id))
        return _text(text, markup)
    if data == "co:rank":
        rows = service.leaderboard(10)
        text, markup = texts.rank_view(rows, me_id=user_id)
        return _text(text, markup)
    if data == "co:start":
        return _request(service, user_id, user, next_task=False)
    if data == "co:next":
        return _request(service, user_id, user, next_task=True)
    if data == "co:tasks":
        return _request(service, user_id, user, next_task=False)

    if data.startswith("co:ok:"):
        try:
            outcome = service.submit_done(user_id, _task_id(data))
        except ValueError as exc:
            return _alert(str(exc))
        text, markup = texts.result_view(outcome)
        return _text(text, markup)

    for prefix, reason in REPORT_PREFIXES.items():
        if data.startswith(prefix):
            try:
                return _report(service, user_id, data, reason)
            except ValueError as exc:
                return _alert(str(exc))

    if data.startswith("co:skip:"):
        try:
            outcome = service.skip_task(user_id, _task_id(data))
        except ValueError as exc:
            return _alert(str(exc))
        text, markup = texts.report_result_view(outcome)
        return _text(text, markup)

    text, markup = texts.welcome_view(is_admin=is_admin)
    return _text(text, markup)
