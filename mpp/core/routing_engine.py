from __future__ import annotations

import json
from dataclasses import dataclass

from ..database.clock import utcnow
from ..database.models import Destination, Message, Setting


@dataclass(frozen=True)
class Route:
    destination_id: int
    operation_type: str


class RoutingEngine:
    """Matches a message to the destinations allowed for its source.

    Only `channel_post` routes are generated. Story routes are never created:
    the Telegram Bot API has no story publishing method, so a story route would
    only produce permanent `needs_manager_review` noise.
    """

    # Per-source round-robin position, so consecutive posts do not all land on
    # the same groups and one busy source cannot consume another's turn.
    CURSOR_KEY = "routing_cursor"

    def __init__(self, db, blocked_keywords: list[str] | None = None,
                 limit: int = 0, publish_routes=None) -> None:
        self.db = db
        # 0 = route to every allowed destination (historical behaviour).
        self.limit = max(0, int(limit or 0))
        # New mixed-platform routes. When an active route matches the source,
        # it owns the routing decision; otherwise the legacy accepted-source
        # rules below run exactly as before (backward compatibility).
        self.publish_routes = publish_routes
        # Safety standard: destinations whose title carries these words are
        # never routed (gold/currency price groups, signal channels, ...).
        self.blocked_keywords = tuple(
            str(word).strip().lower()
            for word in (blocked_keywords or [])
            if str(word).strip()
        )

    def _blocked(self, destination: Destination) -> bool:
        if not self.blocked_keywords:
            return False
        title = (destination.title or "").lower()
        return any(word in title for word in self.blocked_keywords)

    def routes_for(self, message_id: int) -> list[Route]:
        with self.db.session() as session:
            message = session.get(Message, message_id)
            if message is None:
                return []

            # Route-driven mode: a subscriber explicitly ticked the targets, so
            # do not apply the legacy "all groups" limit or its keyword filter.
            if self.publish_routes is not None:
                source_ref = message.source.external_id if message.source is not None else ""
                matched = self.publish_routes.destinations_for_source(
                    int(message.source_id), source_ref
                )
                if matched:
                    routes: list[Route] = []
                    seen: set[tuple[int, str]] = set()
                    for item in matched:
                        key = (int(item["destination_id"]), str(item["operation_type"]))
                        if key in seen:
                            continue
                        seen.add(key)
                        routes.append(Route(*key))
                    return routes

            destinations = (
                session.query(Destination)
                .filter(Destination.enabled.is_(True))
                .order_by(Destination.id)
                .all()
            )

            source = message.source
            source_ref = source.external_id if source is not None else ""
            source_platform = source.platform if source is not None else ""
            routes: list[Route] = []
            for destination in destinations:
                if self._blocked(destination):
                    continue
                # A channel that is also a source must never receive a forward
                # of its own post: that would feed the same post straight back
                # into the source and loop forever.
                if (
                    source_ref
                    and destination.platform == source_platform
                    and destination.external_id == source_ref
                ):
                    continue
                accepted = self._accepted_sources(destination)
                if accepted and message.source_id not in accepted:
                    continue
                routes.append(Route(destination.id, "channel_post"))
            return self._apply_limit(session, routes, int(message.source_id))

    def _cursor_key(self, source_id: int) -> str:
        return f"{self.CURSOR_KEY}:{int(source_id)}"

    def _apply_limit(
        self, session, routes: list[Route], source_id: int
    ) -> list[Route]:
        """Cap a post at `limit` destinations, rotating for fairness.

        Without rotation the first N destinations would receive every post and
        the rest would never be used. The cursor is the last destination id
        used, so the next post starts right after it and wraps around. It is
        keyed by source: each source gets its own fair round-robin instead of
        sharing one global position (which let a busy source starve others).
        """
        if self.limit <= 0 or len(routes) <= self.limit:
            return routes

        cursor_key = self._cursor_key(source_id)
        row = session.get(Setting, cursor_key)
        cursor = 0
        if row is not None:
            try:
                cursor = int(json.loads(row.value_json))
            except (TypeError, ValueError):
                cursor = 0

        ordered = sorted(routes, key=lambda route: route.destination_id)
        start = 0
        for index, route in enumerate(ordered):
            if route.destination_id > cursor:
                start = index
                break

        chosen = [
            ordered[(start + offset) % len(ordered)] for offset in range(self.limit)
        ]
        payload = json.dumps(chosen[-1].destination_id)
        if row is None:
            session.add(Setting(key=cursor_key, value_json=payload))
        else:
            row.value_json = payload
            row.updated_at = utcnow()
        # routes_for() owns no other writes, so persisting the cursor here is
        # safe and keeps the next post rotating to different destinations.
        session.commit()
        return chosen

    @staticmethod
    def _accepted_sources(destination: Destination) -> list[int]:
        try:
            raw = json.loads(destination.accepted_source_ids_json or "[]")
            return [int(x) for x in raw]
        except (TypeError, ValueError):
            return []
