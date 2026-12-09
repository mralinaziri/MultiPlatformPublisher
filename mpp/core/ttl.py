"""How old a delivery may be before the queue retires it (K-086 / stale queue).

A message that sat in the queue for two days must not go out when the engine
wakes up: it is stale for the customer and it wastes an account's send budget.
The limit lives in ``config/settings.toml`` under ``[scheduler]``
(``delivery_ttl_hours``) and can be overridden per machine with the environment
variable ``MPP_DELIVERY_TTL_HOURS`` — handy for a one-off run without editing
the file. ``0`` disables the sweep (the old "nothing ever expires" behaviour).
"""

from __future__ import annotations

import os

DEFAULT_TTL_HOURS = 48.0
ENV_NAME = "MPP_DELIVERY_TTL_HOURS"


def delivery_ttl_hours(config=None) -> float:
    """Hours a pending delivery may wait; 0 means "never expire"."""
    raw = os.environ.get(ENV_NAME, "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    scheduler = getattr(config, "scheduler", None)
    value = getattr(scheduler, "delivery_ttl_hours", DEFAULT_TTL_HOURS)
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return DEFAULT_TTL_HOURS
