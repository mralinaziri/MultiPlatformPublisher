"""The group x bot membership matrix (phase 2).

Everything here answers one question with a real Bot API call: *is this bot
inside this group right now?* A volunteer's click is never evidence. The engine
writes three things for every answer:

* ``bot_group_memberships`` — the current cell,
* ``membership_checks`` — the append-only record (bot, chat, verdict, source,
  raw error, attempt, time),
* ``membership_events`` — only when something changed in a way the owner must
  see (a bot that was removed, a refused group, a rate limit, a dead token).

A group stays blocked until **all** active bots are verified. A group nobody can
open (no username, no invite link) never enters the mission queue: it is listed
as "needs fix" instead, because handing out a link that does not open wastes a
volunteer's time and can never be verified.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import func

from ..database.clock import utcnow
from . import scope as coop_scope
from .models import (
    CELL_STATUSES,
    BotGroupMembership,
    CooperationBot,
    CooperationGroup,
    CooperationGroupBot,
    MembershipCheck,
    MembershipEvent,
    id_kind_of,
)
from .recovery import Recovery, classify, classify_chat

log = logging.getLogger(__name__)

ASSIGNABLE_KINDS = ("username", "chat_id")
# getChatMember statuses that mean "inside the chat".
VERIFIED_STATUSES = {"creator", "administrator", "member"}
# Legacy ``coop_group_bots`` values, so the desktop panel keeps working.
LEGACY_STATUS = {
    "verified": "verified",
    "missing": "missing",
    "bot_removed": "missing",
    "unaddable": "unknown",
    "needs_review": "denied",
    "unknown": "unknown",
}


def upsert_presence(
    session,
    *,
    group_id: int,
    bot_id: int,
    status: str,
    source: str,
    error_code: str = "",
    error_text: str = "",
    now: datetime | None = None,
) -> BotGroupMembership:
    """Write one cell in the canonical table and mirror it to the legacy one.

    The mirror keeps ``mpp/admin/desktop.py`` and older readers working without
    a second source of truth: the canonical row is written first and the legacy
    row is derived from it.
    """
    status = status if status in CELL_STATUSES else "unknown"
    now = now or utcnow()
    cell = (
        session.query(BotGroupMembership)
        .filter(
            BotGroupMembership.group_id == int(group_id),
            BotGroupMembership.bot_id == int(bot_id),
        )
        .first()
    )
    if cell is None:
        cell = BotGroupMembership(group_id=int(group_id), bot_id=int(bot_id))
        session.add(cell)
    was_verified = cell.status == "verified" or cell.last_verified_at is not None
    cell.status = status
    cell.source = source
    cell.checked_at = now
    cell.attempt_count = int(cell.attempt_count or 0) + 1
    cell.error_code = (error_code or "")[:64]
    cell.last_error = (error_text or "")[:300]
    if status == "verified":
        cell.last_verified_at = now
        cell.first_seen_missing_at = None
    elif was_verified or status in {"missing", "bot_removed"}:
        cell.first_seen_missing_at = cell.first_seen_missing_at or now
    session.flush()

    legacy = (
        session.query(CooperationGroupBot)
        .filter(
            CooperationGroupBot.group_id == int(group_id),
            CooperationGroupBot.bot_id == int(bot_id),
        )
        .first()
    )
    if legacy is None:
        legacy = CooperationGroupBot(group_id=int(group_id), bot_id=int(bot_id))
        session.add(legacy)
    legacy.status = LEGACY_STATUS.get(status, "unknown")
    legacy.checked_at = now
    legacy.checked_by = source[:64]
    legacy.note = (error_text or "")[:300]
    if status == "verified":
        legacy.verified_at = legacy.verified_at or now
    return cell


class MembershipMatrix:
    """Scan groups and keep the matrix, the history and the need list honest."""

    def __init__(
        self,
        db,
        verifier,
        *,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        settings=None,
    ) -> None:
        self.db = db
        self.verifier = verifier
        self.clock = clock or utcnow
        self.sleep = sleep
        self._settings = settings or (lambda key, default=None: default)

    # ------------------------------------------------------------------ setup
    def _now(self) -> datetime:
        return self.clock()

    def setting_int(self, key: str, default: int) -> int:
        try:
            value = self._settings(key, default)
            return int(value)
        except (TypeError, ValueError):
            return int(default)

    def setting_bool(self, key: str, default: bool) -> bool:
        """Read one switch; any unreadable value falls back to ``default``."""
        try:
            value = self._settings(key, default)
        except Exception:  # noqa: BLE001 - a broken setting keeps the default
            return default
        if isinstance(value, str):
            return value.strip().lower() not in {"0", "false", "no", "off", ""}
        return bool(value)

    def invite_scope(self) -> bool:
        """The owner's narrowed domain (phase 5)."""
        return self.setting_bool("domain_invite_only", True)

    @staticmethod
    def is_assignable(group: CooperationGroup) -> bool:
        kind = (group.id_kind or "").strip() or id_kind_of(
            group.external_id or "", group.invite_link or ""
        )
        return kind in ASSIGNABLE_KINDS

    def active_bots(self, session) -> list[dict[str, Any]]:
        # Phase 5: a bot whose token Telegram rejected takes no new mission
        # until the owner replaces the token. Its rows and history stay.
        rows = (
            session.query(CooperationBot)
            .filter(CooperationBot.active.is_(True))
            .filter(CooperationBot.token_state != "invalid")
            .order_by(CooperationBot.id)
            .all()
        )
        return [
            {
                "id": int(bot.id),
                "account_id": bot.account_id,
                "username": bot.username,
                "bot_user_id": bot.bot_user_id,
            }
            for bot in rows
        ]

    # ------------------------------------------------------------------- scan
    def _ask(self, bot: dict[str, Any], external_id: str) -> dict[str, Any]:
        """One bot, one chat. Uses the richer API when the verifier has it."""
        answer = None
        verify_bot = getattr(self.verifier, "verify_bot", None)
        if callable(verify_bot):
            answer = verify_bot(external_id, bot)
        else:
            group_answer = self.verifier.verify_group(external_id, [bot]) or {}
            answer = group_answer.get(int(bot["id"])) or {
                "status": "unknown", "error": "پاسخی از بررسی نیامد"
            }
        if not isinstance(answer, dict):
            answer = {"status": "unknown", "error": "پاسخ نامعتبر"}
        answer.setdefault("error_code", "")
        answer.setdefault("retry_after", None)
        answer.setdefault("token_invalid", False)
        answer.setdefault("error", "")
        return answer

    def _chat_state(self, bots: list[dict[str, Any]], external_id: str) -> dict[str, Any]:
        """Ask ``getChat`` once for the group, with the first token that answers.

        A verifier that cannot do it (a test double) simply answers "skipped",
        so the per-bot scan runs exactly as before.
        """
        check = getattr(self.verifier, "check_chat", None)
        if not callable(check):
            return {"status": "skipped"}
        for bot in bots:
            try:
                answer = check(external_id, bot)
            except Exception:  # noqa: BLE001 - an unreadable answer is "unknown"
                log.debug("cooperation: getChat failed for group %s", external_id)
                return {"status": "unknown"}
            if not isinstance(answer, dict):
                return {"status": "unknown"}
            if answer.get("status") in {"ok", "gone", "forbidden"}:
                return answer
            if answer.get("error_code") == "network":
                return answer
        return {"status": "unknown"}

    # ------------------------------------------------------ live update stream
    def apply_chat_member(
        self, update: dict[str, Any], *, source: str = "webhook"
    ) -> dict[str, Any]:
        """Record one ``my_chat_member`` update the moment it arrives.

        Telegram sends this to a bot whose own membership changed, so it is the
        fastest real signal: a bot removed by a group admin flips its cell to
        ``bot_removed`` without waiting for the next scan. The function is pure
        apart from the database write, and returns what it did, so a caller can
        log it. Phase 2 has no update source wired to it yet (that is the
        webhook of phase 3); the scan in :meth:`scan_group` stays the fallback.
        """
        body = (update or {}).get("my_chat_member") or {}
        chat = body.get("chat") or {}
        member = body.get("new_chat_member") or {}
        user = member.get("user") or {}
        chat_id = str(chat.get("id") or "").strip()
        username = str(chat.get("username") or "").strip()
        bot_user_id = str(user.get("id") or "").strip()
        status = str(member.get("status") or "").strip()
        if not chat_id or not bot_user_id or not status:
            return {"applied": False, "reason": "incomplete_update"}
        refs = [chat_id]
        if username:
            refs.extend([f"@{username}", f"@{username.lower()}"])
        with self.db.session() as session:
            bot = (
                session.query(CooperationBot)
                .filter(CooperationBot.bot_user_id == bot_user_id)
                .first()
            )
            group = (
                session.query(CooperationGroup)
                .filter(
                    CooperationGroup.deleted_at.is_(None),
                    CooperationGroup.external_id.in_(refs),
                )
                .first()
            )
            if bot is None or group is None:
                return {"applied": False, "reason": "not_tracked"}
            previous = (
                session.query(BotGroupMembership)
                .filter(
                    BotGroupMembership.group_id == int(group.id),
                    BotGroupMembership.bot_id == int(bot.id),
                )
                .first()
            )
            was_verified = bool(
                previous is not None
                and (previous.status == "verified" or previous.last_verified_at)
            )
            now = self._now()
            if status in VERIFIED_STATUSES:
                cell_status, reason = "verified", "verified"
            elif was_verified:
                cell_status, reason = "bot_removed", "bot_removed"
            else:
                cell_status, reason = "missing", "missing"
            cell = upsert_presence(
                session, group_id=int(group.id), bot_id=int(bot.id),
                status=cell_status, source=source, now=now,
                error_code=reason if cell_status != "verified" else "",
                error_text=f"my_chat_member: {status}",
            )
            session.add(
                MembershipCheck(
                    group_id=int(group.id),
                    bot_id=int(bot.id),
                    external_id=str(group.external_id or "")[:256],
                    status=cell_status,
                    source=source,
                    error_code=status[:64],
                    error_text="my_chat_member",
                    attempt=int(cell.attempt_count or 1),
                    created_at=now,
                )
            )
            if reason == "bot_removed":
                session.add(
                    MembershipEvent(
                        kind="bot_removed", group_id=int(group.id),
                        bot_id=int(bot.id), actor=source,
                        detail_json=json.dumps(
                            {"chat": chat_id, "status": status},
                            ensure_ascii=False,
                        ),
                        created_at=now,
                    )
                )
            session.commit()
            return {
                "applied": True,
                "group_id": int(group.id),
                "bot_id": int(bot.id),
                "status": cell_status,
                "reason": reason,
            }

    def scan_group(self, group_id: int, *, source: str = "scheduler") -> dict[str, Any]:
        """Check every active bot in one group and record the answers."""
    def scan_group(
        self,
        group_id: int,
        *,
        source: str = "scheduler",
        bots: list[dict[str, Any]] | None = None,
        enforce_scope: bool = True,
    ) -> dict[str, Any]:
        """Check every bot in one group and record the answers.

        ``bots`` overrides the active list (the phase-5 health pass checks every
        bot with a stored token, not only the enabled ones). ``enforce_scope``
        keeps the owner's narrowed domain: a group without an invite link is
        not scanned while ``coop.domain_invite_only`` is on.
        """
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None:
                return {"group_id": int(group_id), "error": "not found"}
            if group.deleted_at is not None:
                return {"group_id": int(group_id), "skipped": "deleted"}
            if enforce_scope and not coop_scope.in_scope(group, self.invite_scope()):
                return {"group_id": int(group_id), "skipped": "out_of_scope"}
            bots = list(bots) if bots is not None else self.active_bots(session)
            external_id = str(group.external_id or "").strip()
            kind = (group.id_kind or "").strip() or id_kind_of(
                external_id, group.invite_link or ""
            )
            group.id_kind = kind
            now = self._now()
            if not bots:
                group.last_checked_at = now
                session.commit()
                return {"group_id": int(group_id), "checked": 0, "no_bots": True}
            if kind not in ASSIGNABLE_KINDS:
                # Nobody can open this group: no mission, only an owner action.
                for bot in bots:
                    upsert_presence(
                        session, group_id=int(group.id), bot_id=bot["id"],
                        status="unaddable", source=source, now=now,
                        error_code="unaddable",
                        error_text="گروه لینک ورود ندارد؛ مأموریت ساخته نمی‌شود",
                    )
                group.status = "needs_review"
                group.last_checked_at = now
                group.next_check_at = now + timedelta(days=7)
                group.last_error = "گروه لینک ورود ندارد (نیازمند اصلاح)"
                session.commit()
                return {
                    "group_id": int(group_id), "checked": 0,
                    "reason": "unaddable", "bots": len(bots),
                }

            chat_answer = self._chat_state(bots, external_id)
            chat_decision = classify_chat(chat_answer)
            if chat_decision.reason in {"group_gone", "no_rights"}:
                # The group itself is unreachable: no bot can be checked, and
                # the owner must fix the row. Every cell says why.
                for bot in bots:
                    upsert_presence(
                        session, group_id=int(group.id), bot_id=bot["id"],
                        status=chat_decision.cell_status, source=source, now=now,
                        error_code=chat_decision.reason,
                        error_text=chat_decision.label_fa,
                    )
                session.add(
                    MembershipEvent(
                        kind=chat_decision.reason, group_id=int(group.id),
                        bot_id=None, actor=source,
                        detail_json=json.dumps(
                            {
                                "chat": external_id,
                                "code": chat_answer.get("error_code"),
                            },
                            ensure_ascii=False,
                        ),
                        created_at=now,
                    )
                )
                group.status = "needs_review"
                group.last_error = chat_decision.label_fa
                group.last_checked_at = now
                group.next_check_at = now + timedelta(
                    hours=self.setting_int("check_interval_hours", 24)
                )
                session.commit()
                return {
                    "group_id": int(group_id), "checked": 0,
                    "reason": chat_decision.reason, "bots": len(bots),
                    "owner_action": chat_decision.action_fa,
                }
            if chat_decision.stop_cycle:
                # Network outage or a dead token: nothing is recorded as a
                # verdict, the group is retried after the delay.
                group.last_checked_at = now
                group.next_check_at = now + timedelta(
                    seconds=int(chat_decision.retry_after or 60)
                )
                session.commit()
                return {
                    "group_id": int(group_id), "checked": 0,
                    "reason": chat_decision.reason,
                    "retry_after": chat_decision.retry_after,
                }

            results: list[tuple[dict[str, Any], dict[str, Any], Recovery, bool]] = []
            for bot in bots:
                previous = (
                    session.query(BotGroupMembership)
                    .filter(
                        BotGroupMembership.group_id == int(group.id),
                        BotGroupMembership.bot_id == int(bot["id"]),
                    )
                    .first()
                )
                was_verified = bool(
                    previous is not None
                    and (previous.status == "verified" or previous.last_verified_at)
                )
                answer = self._ask(bot, external_id)
                decision = classify(answer, was_verified=was_verified)
                results.append((bot, answer, decision, was_verified))

            verified = missing = unknown = 0
            stop = False
            retry_after = 0
            for bot, answer, decision, was_verified in results:
                cell = upsert_presence(
                    session, group_id=int(group.id), bot_id=bot["id"],
                    status=decision.cell_status, source=source, now=now,
                    error_code=str(answer.get("error_code") or ""),
                    error_text=str(answer.get("error") or decision.label_fa),
                )
                session.add(
                    MembershipCheck(
                        group_id=int(group.id),
                        bot_id=bot["id"],
                        external_id=external_id[:256],
                        status=decision.cell_status,
                        source=source,
                        error_code=str(answer.get("error_code") or "")[:64],
                        error_text=str(answer.get("error") or "")[:300],
                        attempt=int(cell.attempt_count or 1),
                        created_at=now,
                    )
                )
                if decision.cell_status == "verified":
                    verified += 1
                elif decision.cell_status in {"missing", "bot_removed"}:
                    missing += 1
                else:
                    unknown += 1
                if decision.reason == "bot_removed" and was_verified:
                    session.add(
                        MembershipEvent(
                            kind="bot_removed", group_id=int(group.id),
                            bot_id=bot["id"], actor=source,
                            detail_json=json.dumps(
                                {"chat": external_id, "code": answer.get("error_code")},
                                ensure_ascii=False,
                            ),
                            created_at=now,
                        )
                    )
                elif decision.reason in {"flood_wait", "token_invalid"}:
                    session.add(
                        MembershipEvent(
                            kind=decision.reason, group_id=int(group.id),
                            bot_id=bot["id"], actor=source,
                            detail_json=json.dumps(
                                {"chat": external_id, "retry_after": decision.retry_after},
                                ensure_ascii=False,
                            ),
                            created_at=now,
                        )
                    )
                if decision.reason == "token_invalid":
                    coop_bot = session.get(CooperationBot, int(bot["id"]))
                    if coop_bot is not None:
                        coop_bot.token_state = "invalid"
                        coop_bot.last_error_code = str(answer.get("error_code") or "")[:64]
                if decision.stop_cycle:
                    stop = True
                    retry_after = max(retry_after, int(decision.retry_after or 0))

            total = len(results)
            group.last_checked_at = now
            group.next_check_at = now + timedelta(
                hours=self.setting_int("check_interval_hours", 24)
            )
            if stop and retry_after:
                group.next_check_at = now + timedelta(seconds=retry_after)
            if verified == total and total:
                group.status = "completed"
                group.completed_at = group.completed_at or now
                group.assigned_helper_id = None
                group.last_error = None
            elif unknown and not missing:
                group.status = "needs_review"
                group.last_error = "بررسی خودکار ممکن نشد؛ منتظر بررسی مدیر"
            elif missing:
                if group.status in {"disabled", "needs_review"}:
                    group.status = "waiting"
                elif group.status not in {"assigned", "in_progress"}:
                    group.status = "waiting"
                group.last_error = ""
            session.commit()
            final_status = group.status
        return {
            "group_id": int(group_id),
            "checked": total,
            "verified": verified,
            "missing": missing,
            "unknown": unknown,
            "stop_cycle": stop,
            "retry_after": retry_after,
            "status": final_status,
        }

    def scan_due(self, *, limit: int = 20, source: str = "scheduler") -> dict[str, Any]:
        """Check the groups that are due, respecting a per-minute budget."""
        limit = max(1, int(limit))
        narrowed = self.invite_scope()
        budget = max(1, self.setting_int("scan_budget_per_minute", 60))
        interval = 60.0 / budget
        checked = 0
        stop = False
        retry_after = 0
        with self.db.session() as session:
            rows = (
                session.query(CooperationGroup.id)
                .filter(*coop_scope.scope_condition(narrowed))
                .filter(
                    (CooperationGroup.next_check_at.is_(None))
                    | (CooperationGroup.next_check_at <= self._now())
                )
                .order_by(
                    CooperationGroup.priority.desc(),
                    CooperationGroup.last_checked_at.asc(),
                )
                .limit(limit)
                .all()
            )
            group_ids = [int(row[0]) for row in rows]
        for index, group_id in enumerate(group_ids):
            outcome = self.scan_group(group_id, source=source)
            checked += 1
            if outcome.get("stop_cycle"):
                stop = True
                retry_after = int(outcome.get("retry_after") or 0)
                break
            if index + 1 < len(group_ids) and interval:
                self.sleep(interval)
        return {
            "groups": checked,
            "remaining": len(group_ids) - checked,
            "stopped": stop,
            "retry_after": retry_after,
        }

    # ------------------------------------------------------------------ reads
    def matrix(
        self, *, limit: int = 200, only: str = "all", group_id: int | None = None
    ) -> list[dict[str, Any]]:
        """The grid the owner reads: one row per group, one cell per bot."""
        with self.db.session() as session:
            query = session.query(CooperationGroup).filter(
                *coop_scope.scope_condition(self.invite_scope())
            )
            if group_id is not None:
                query = query.filter(CooperationGroup.id == int(group_id))
            groups = query.order_by(CooperationGroup.id.desc()).limit(int(limit)).all()
            bots = self.active_bots(session)
            cells = {
                (int(row.group_id), int(row.bot_id)): row
                for row in session.query(BotGroupMembership)
                .filter(BotGroupMembership.group_id.in_([int(g.id) for g in groups]))
                .all()
            }
            rows: list[dict[str, Any]] = []
            for group in groups:
                cells_row = []
                missing = 0
                unknown = 0
                for bot in bots:
                    cell = cells.get((int(group.id), bot["id"]))
                    status = cell.status if cell else "missing"
                    if status != "verified":
                        missing += 1
                    if status in {"unknown", "needs_review"}:
                        unknown += 1
                    cells_row.append(
                        {
                            "bot_id": bot["id"],
                            "username": bot["username"],
                            "status": status,
                            "checked_at": cell.checked_at if cell else None,
                            "attempts": int(cell.attempt_count or 0) if cell else 0,
                            "error": cell.last_error if cell else "",
                            "error_code": cell.error_code if cell else "",
                        }
                    )
                if only == "missing" and not missing:
                    continue
                if only == "unknown" and not unknown:
                    continue
                if only == "verified" and missing:
                    continue
                rows.append(
                    {
                        "id": int(group.id),
                        "title": group.title or group.external_id,
                        "external_id": group.external_id,
                        "status": group.status,
                        "id_kind": group.id_kind,
                        "assignable": self.is_assignable(group),
                        "blocked": missing > 0,
                        "priority": int(group.priority or 0),
                        "bots_total": len(bots),
                        "bots_verified": len(bots) - missing,
                        "bots_missing": missing,
                        "last_checked_at": group.last_checked_at,
                        "next_check_at": group.next_check_at,
                        "cells": cells_row,
                    }
                )
            return rows

    def needs_fix(self, *, limit: int = 500) -> list[dict[str, Any]]:
        """Groups that cannot be worked on until the owner adds a way in."""
        with self.db.session() as session:
            rows = (
                session.query(CooperationGroup)
                .filter(
                    CooperationGroup.deleted_at.is_(None),
                    CooperationGroup.id_kind.in_(("invite", "unknown", "")),
                )
                .order_by(CooperationGroup.id.desc())
                .limit(int(limit))
                .all()
            )
            return [
                {
                    "id": int(group.id),
                    "title": group.title or group.external_id,
                    "external_id": group.external_id,
                    "id_kind": group.id_kind or "unknown",
                    "status": group.status,
                    "reason_fa": "لینک ورود ندارد؛ مأموریت ساخته نمی‌شود",
                }
                for group in rows
            ]

    def counts(self) -> dict[str, Any]:
        with self.db.session() as session:
            group_ids = coop_scope.scoped_group_ids(session, self.invite_scope())
            cells = {}
            if group_ids:
                cells = dict(
                    session.query(BotGroupMembership.status, func.count())
                    .filter(BotGroupMembership.group_id.in_(group_ids))
                    .group_by(BotGroupMembership.status)
                    .all()
                )
            checked_groups = (
                session.query(CooperationGroup)
                .filter(*coop_scope.scope_condition(self.invite_scope()))
                .filter(CooperationGroup.last_checked_at.isnot(None))
                .count()
            )
            return {
                "cells": {str(key): int(value) for key, value in cells.items()},
                "groups_checked": int(checked_groups),
                "groups_needing_fix": len(self.needs_fix(limit=1000)),
            }
