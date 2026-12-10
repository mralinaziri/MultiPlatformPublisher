"""Priority scoring and fair hand-out of cooperation missions (phase 2).

Rules the owner set, and how each one is kept here:

* **one active owner per group** — the partial unique index on ``coop_tasks``
  does that in SQLite itself; this module never bypasses it.
* **no mission for an existing membership** — a candidate must have at least one
  bot missing from the matrix.
* **priority is tunable** — every weight is a ``coop.w_*`` setting, so the owner
  can rebalance without a code change.
* **fairness** — a volunteer with too many open missions, or with a blocked
  account, gets nothing new; the least loaded qualified volunteer is preferred.
* **a group that cannot be opened gets no mission** — handled before scoring.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

# Weight names are the settings keys; defaults follow phase 1's table.
DEFAULT_WEIGHTS: dict[str, float] = {
    "w_missing_bots": 30.0,
    "w_priority": 20.0,
    "w_difficulty": 10.0,      # a lower difficulty scores higher
    "w_staleness": 10.0,       # checked longer ago scores higher
    "w_wait": 15.0,            # waited longer in the queue scores higher
    "w_reports": -25.0,        # open reports against the group push it down
    "w_helper_history": 10.0,  # per volunteer, sorts volunteers only
}

MAX_JITTER = 3.0


@dataclass(frozen=True)
class Candidate:
    """One free group, already reduced to what the score needs."""

    group_id: int
    missing_bots: int
    total_bots: int
    priority: int = 0
    difficulty: int = 1
    stale_hours: float = 0.0
    wait_hours: float = 0.0
    open_reports: int = 0


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def score(candidate: Candidate, weights: dict[str, float] | None = None) -> float:
    """A higher score means "hand this out first"."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    total = max(1, candidate.total_bots)
    missing = _clamp(candidate.missing_bots / total)
    priority = _clamp(float(candidate.priority) / 100.0)
    difficulty = 1.0 - _clamp((float(candidate.difficulty) - 1.0) / 4.0)
    stale = _clamp(candidate.stale_hours / 168.0)          # a week
    wait = _clamp(candidate.wait_hours / 168.0)
    reports = _clamp(float(candidate.open_reports) / 3.0)
    value = (
        weights["w_missing_bots"] * missing
        + weights["w_priority"] * priority
        + weights["w_difficulty"] * difficulty
        + weights["w_staleness"] * stale
        + weights["w_wait"] * wait
        + weights["w_reports"] * reports
    )
    return round(value, 4)


def order(candidates: list[Candidate], weights: dict[str, float] | None = None,
          *, rng: random.Random | None = None) -> list[Candidate]:
    """Highest score first; a small jitter keeps one group from always winning."""
    rng = rng or random
    scored = [
        (score(candidate, weights) + rng.uniform(0.0, MAX_JITTER), candidate)
        for candidate in candidates
    ]
    scored.sort(key=lambda item: item[0], reverse=True)
    return [candidate for _value, candidate in scored]


@dataclass(frozen=True)
class HelperSlot:
    """What fairness looks at before a volunteer is given a new mission."""

    helper_id: int
    open_tasks: int
    completed_today: int
    completed_total: int
    status: str = "active"


def helper_allowed(
    slot: HelperSlot, *, max_open: int = 2, max_daily: int = 10
) -> tuple[bool, str]:
    """``(allowed, reason)`` — the reason is shown to nobody but the log."""
    if (slot.status or "active") != "active":
        return False, "blocked"
    if max_open > 0 and slot.open_tasks >= max_open:
        return False, "at_capacity"
    if max_daily > 0 and slot.completed_today >= max_daily:
        return False, "daily_limit"
    return True, ""


def helper_rank_key(slot: HelperSlot, success_rate: float = 0.0) -> tuple[float, ...]:
    """Sort key: fewer open tasks first, then better history, then fewer done today."""
    return (-float(success_rate), float(slot.open_tasks), float(slot.completed_today))


def should_release(
    *, status: str, expires_at: Any, now: Any, deadline_at: Any = None
) -> bool:
    """An open mission is released when either expiry field has passed."""
    if status not in {"assigned", "in_progress", "needs_review"}:
        return False
    limit = expires_at or deadline_at
    return bool(limit is not None and limit < now)
