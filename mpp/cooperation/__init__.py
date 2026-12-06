"""Cooperation module: volunteers add the owner's bots to destination groups.

A Telegram bot can never add another bot to a group by itself. So this module
never pretends otherwise: it hands one group link at a time to a volunteer,
lists the bots of the collection that are not verified in that group yet, and
only marks the task done after the Bot API confirms those bots are inside.

Everything lives in its own ``coop_*`` tables, so the forwarding engine, the
HELP-2026 helper queue and the customer module are untouched.
"""

from .models import (
    COOP_MODELS,
    CooperationBot,
    CooperationEvent,
    CooperationGroup,
    CooperationGroupBot,
    CooperationHelper,
    CooperationTask,
)
from .service import CooperationError, CooperationService
from .verifier import BotMembershipVerifier

__all__ = [
    "BotMembershipVerifier",
    "COOP_MODELS",
    "CooperationBot",
    "CooperationError",
    "CooperationEvent",
    "CooperationGroup",
    "CooperationGroupBot",
    "CooperationHelper",
    "CooperationService",
    "CooperationTask",
]
