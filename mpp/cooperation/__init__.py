"""Cooperation module: volunteers add the owner's bots to destination groups.

A Telegram bot can never add another bot to a group by itself. So this module
never pretends otherwise: it hands one group link at a time to a volunteer,
lists the bots of the collection that are not verified in that group yet, and
only marks the task done after the Bot API confirms those bots are inside.

Everything lives in its own ``coop_*`` tables, so the forwarding engine, the
HELP-2026 helper queue and the customer module are untouched.

Phase 2 adds the membership engine: the group x bot matrix
(``bot_group_memberships``), its append-only history (``membership_checks``),
change events (``membership_events``), a priority-scored hand-out and a periodic
health pass that releases expired missions without a volunteer asking.
"""

from .health import CooperationHealth
from .matrix import MembershipMatrix, upsert_presence
from .models import (
    CELL_STATUSES,
    COOP_MODELS,
    BotGroupMembership,
    CooperationBot,
    CooperationEvent,
    CooperationGroup,
    CooperationGroupBot,
    CooperationHelper,
    CooperationNotification,
    CooperationReport,
    CooperationTask,
    MembershipCheck,
    MembershipEvent,
    id_kind_of,
)
from .notify import CooperationNotifier
from .service import CooperationError, CooperationService
from .verifier import BotMembershipVerifier

__all__ = [
    "BotGroupMembership",
    "BotMembershipVerifier",
    "CELL_STATUSES",
    "COOP_MODELS",
    "CooperationBot",
    "CooperationError",
    "CooperationEvent",
    "CooperationGroup",
    "CooperationGroupBot",
    "CooperationHealth",
    "CooperationHelper",
    "CooperationNotification",
    "CooperationNotifier",
    "CooperationReport",
    "CooperationService",
    "CooperationTask",
    "MembershipCheck",
    "MembershipEvent",
    "MembershipMatrix",
    "id_kind_of",
    "upsert_presence",
]
