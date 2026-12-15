"""The hard line between cooperation groups and customer groups (phase 6).

Two collections exist and they never mix:

* **customer groups** — rows in ``destinations`` with a ``customer_id``. They
  are the groups a paying customer selected, and they consume that customer's
  group quota.
* **cooperation groups** — rows in ``coop_groups``. Volunteers add the owner's
  bots to them. They are not sold, not counted in any quota and never forward
  a customer's post.

The installed database also keeps the 139 cooperation groups as destination
rows with ``helper_pool = 1`` (the older help pool). That is history, not a
customer link: those rows have no ``customer_id``.

This module is the one reader that proves the line: a destination that belongs
to a cooperation group must not gain a ``customer_id``. The customers service
asks :func:`is_cooperation_destination` before it writes, and the panel shows
the report from :func:`separation_report`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func

from ..database.models import Destination, Helper, HelperTask
from .models import CooperationGroup, CooperationHelper


def cooperation_external_ids(session) -> set[str]:
    """Every chat id/username the cooperation module owns."""
    rows = session.query(CooperationGroup.external_id).all()
    return {(str(row[0]) or "").strip() for row in rows if (str(row[0]) or "").strip()}


def is_cooperation_destination(session, destination: Destination | None) -> bool:
    """True when this destination row is a cooperation/help group, not a product.

    Two independent signals, either one is enough:

    * it sits in the legacy help pool (``helper_pool``), the pool the owner
      imported for volunteers before ``coop_groups`` existed;
    * its external id is the same chat as a ``coop_groups`` row.
    """
    if destination is None:
        return False
    if bool(getattr(destination, "helper_pool", False)):
        return True
    external_id = (destination.external_id or "").strip()
    if not external_id:
        return False
    return (
        session.query(CooperationGroup.id)
        .filter(CooperationGroup.external_id == external_id)
        .first()
        is not None
    )


def separation_report(db) -> dict[str, Any]:
    """Count both sides and list any row where the line was crossed.

    Only internal ids leave this function; no chat id, username or group title.
    """
    with db.session() as session:
        coop_total = session.query(func.count(CooperationGroup.id)).scalar() or 0
        coop_domain = (
            session.query(func.count(CooperationGroup.id))
            .filter(CooperationGroup.deleted_at.is_(None))
            .filter(CooperationGroup.enabled.is_(True))
            .filter(CooperationGroup.invite_link.isnot(None))
            .filter(CooperationGroup.invite_link != "")
            .scalar()
            or 0
        )
        destinations_total = session.query(func.count(Destination.id)).scalar() or 0
        customer_owned = (
            session.query(func.count(Destination.id))
            .filter(Destination.customer_id.isnot(None))
            .scalar()
            or 0
        )
        helper_pool = (
            session.query(func.count(Destination.id))
            .filter(Destination.helper_pool.is_(True))
            .scalar()
            or 0
        )
        coop_ids = cooperation_external_ids(session)
        violations: list[int] = []
        if coop_ids:
            rows = (
                session.query(Destination.id, Destination.external_id)
                .filter(Destination.customer_id.isnot(None))
                .all()
            )
            violations = [
                int(row[0])
                for row in rows
                if (str(row[1]) or "").strip() in coop_ids
            ]
        legacy_helpers = session.query(func.count(Helper.id)).scalar() or 0
        legacy_tasks = session.query(func.count(HelperTask.id)).scalar() or 0
        coop_helpers = session.query(func.count(CooperationHelper.id)).scalar() or 0
    return {
        "coop_groups": int(coop_total),
        "coop_in_domain": int(coop_domain),
        "destinations": int(destinations_total),
        "customer_owned_destinations": int(customer_owned),
        "cooperation_pool_destinations": int(helper_pool),
        "cooperation_helpers": int(coop_helpers),
        "legacy_helpers": int(legacy_helpers),
        "legacy_helper_tasks": int(legacy_tasks),
        "violations": len(violations),
        "violation_destination_ids": violations,
        "clean": not violations,
    }
