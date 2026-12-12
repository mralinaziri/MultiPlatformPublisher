"""The working domain of the membership engine (phase 5).

The owner narrowed the domain on 2026-12-10: only the cooperation groups that
carry an invite link are worked on. The other groups stay stored (their history
is not deleted) but they take no part in counters, the matrix, the queue or the
periodic scan.

One switch, one place: ``coop.domain_invite_only`` (default on). Every reader
that must respect the domain asks this module, so the panel, the scan and the
counters can never disagree.
"""

from __future__ import annotations

from typing import Any

from .models import CooperationGroup

SETTING = "domain_invite_only"
SCOPE_LABEL_FA = "فقط گروه‌های دارای لینک دعوت"
ALL_LABEL_FA = "همهٔ گروه‌های همکاری"


def invite_only(service) -> bool:
    """True when the owner's narrowed domain is in force (the default)."""
    if service is None:
        return True
    try:
        value = service.setting(SETTING, True)
    except Exception:  # noqa: BLE001 - a broken setting means the safe default
        return True
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", ""}
    return bool(value)


def scope_condition(invite_only_scope: bool):
    """A SQLAlchemy condition tuple for ``CooperationGroup`` in the domain."""
    conditions = [
        CooperationGroup.deleted_at.is_(None),
        CooperationGroup.enabled.is_(True),
    ]
    if invite_only_scope:
        conditions.append(CooperationGroup.invite_link.isnot(None))
        conditions.append(CooperationGroup.invite_link != "")
    return conditions


def scoped_group_ids(session, invite_only_scope: bool) -> list[int]:
    query = session.query(CooperationGroup.id).filter(
        *scope_condition(invite_only_scope)
    )
    return [int(row[0]) for row in query.all()]


def in_scope(group: CooperationGroup, invite_only_scope: bool) -> bool:
    if group is None or group.deleted_at is not None or not group.enabled:
        return False
    if invite_only_scope and not (group.invite_link or "").strip():
        return False
    return True


def scope_state(service) -> dict[str, Any]:
    """What the panel shows about the domain switch."""
    narrowed = invite_only(service)
    return {
        "setting": SETTING,
        "invite_only": narrowed,
        "label_fa": SCOPE_LABEL_FA if narrowed else ALL_LABEL_FA,
    }
