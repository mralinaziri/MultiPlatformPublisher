"""Subscriber-owned publish routes: mixed destinations behind one source.

A route is deliberately thin. The durable queue still works with
``Destination`` rows and ``Delivery`` rows, so every route destination is
materialised as a real destination the moment it is added. That keeps retries,
permission checks, error classification and the existing panels working, while
the route above it answers the product question: *which source post should go
to which mix of Telegram groups, Instagram Stories and Rubika channels?*

Failure isolation comes for free: one ``PublicationJob`` has one ``Delivery``
per destination, and ``DeliveryManager`` finishes each independently. A blocked
Instagram publish therefore never rolls back a successful Telegram group post.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import func

from ..database.clock import utcnow
from ..database.models import (
    Account,
    Customer,
    Delivery,
    Destination,
    Message,
    PublishRoute,
    RouteDestination,
    Source,
)

log = logging.getLogger(__name__)

PLATFORMS = ("telegram", "instagram", "rubika")
DESTINATION_TYPES = ("channel", "group", "story")
PUBLICATION_TYPES = ("channel_post", "story")

# Human labels used by the three panels; kept here so they cannot drift apart.
PLATFORM_FA = {"telegram": "تلگرام", "instagram": "اینستاگرام", "rubika": "روبیکا"}
TYPE_FA = {"channel": "کانال", "group": "گروه", "story": "استوری"}


def _clean_channel(value: str) -> str:
    text = str(value or "").strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    text = text.strip().strip("/")
    if text and not text.startswith("@") and not text.lstrip("-").isdigit():
        text = "@" + text
    return text


def _channel_key(value: str) -> str:
    text = _clean_channel(value).lower()
    text = text.removeprefix("-100")
    return text.lstrip("@")


def _clean_external(platform: str, value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("شناسهٔ مقصد خالی است")
    if platform == "telegram":
        text = _clean_channel(text)
    elif platform == "instagram":
        text = text.lstrip("@").strip()
        if text != "me" and not text.isdigit():
            raise ValueError(
                "برای اینستاگرام شناسهٔ عددی IG User ID یا me را وارد کنید"
            )
    elif platform == "rubika":
        text = text.strip()
    return text


class PublishRouteService:
    """CRUD + routing reads for ``publish_routes`` / ``route_destinations``."""

    def __init__(self, db, state=None, default_account_id=None) -> None:
        self.db = db
        self.state = state
        # Callable(platform) -> telegram account id, supplied by App so the
        # manager bot is preferred over a newly created synthetic account.
        self.default_account_id = default_account_id

    # ------------------------------------------------------------------ audit
    def _audit(self, actor: str, action: str, route_id: int | None,
               detail: dict[str, Any] | None = None) -> None:
        if self.state is None:
            return
        try:
            self.state.audit(
                actor, action, "publish_route", route_id or "", detail or {}
            )
        except Exception:  # audit must not break a save
            log.debug("route audit failed", exc_info=True)

    # --------------------------------------------------------------- sources
    def _resolve_source(self, session, source_id: int | None,
                        source_channel: str) -> tuple[int | None, str]:
        cleaned = _clean_channel(source_channel)
        row = None
        if source_id:
            row = session.get(Source, int(source_id))
        if row is None and cleaned:
            key = _channel_key(cleaned)
            for candidate in session.query(Source).filter(Source.platform == "telegram"):
                if _channel_key(candidate.external_id) == key:
                    row = candidate
                    break
        if row is None and cleaned:
            # A route may be prepared before the source row exists; the
            # collector still matches by channel text, and a later ingest
            # resolves it. Do not create a half-configured source here.
            return None, cleaned
        if row is None:
            raise ValueError("کانال مبدأ را انتخاب کنید")
        return int(row.id), cleaned or row.external_id

    # ---------------------------------------------------------------- routes
    def create(self, title: str, *, source_id: int | None = None,
               source_channel: str = "", customer_id: int | None = None,
               publication_type: str = "channel_post", enabled: bool = True,
               actor: str = "manager") -> dict[str, Any]:
        publication_type = str(publication_type or "channel_post").strip()
        if publication_type not in PUBLICATION_TYPES:
            raise ValueError("نوع انتشار باید channel_post یا story باشد")
        with self.db.session() as session:
            resolved_id, resolved_channel = self._resolve_source(
                session, source_id, source_channel
            )
            if customer_id is not None and session.get(Customer, int(customer_id)) is None:
                raise ValueError("مشتری انتخاب‌شده پیدا نشد")
            route = PublishRoute(
                title=str(title or "").strip() or "مسیر بدون نام",
                customer_id=int(customer_id) if customer_id else None,
                source_id=resolved_id,
                source_channel=resolved_channel,
                publication_type=publication_type,
                enabled=bool(enabled),
            )
            session.add(route)
            session.commit()
            route_id = int(route.id)
        self._audit(actor, "publish_route_created", route_id, {"title": title})
        return self.get(route_id) or {}

    def update(self, route_id: int, **fields: Any) -> dict[str, Any]:
        allowed = {"title", "publication_type", "enabled", "customer_id"}
        with self.db.session() as session:
            route = session.get(PublishRoute, int(route_id))
            if route is None:
                raise ValueError("مسیر پیدا نشد")
            if "title" in fields:
                route.title = str(fields["title"] or "").strip() or route.title
            if "publication_type" in fields:
                value = str(fields["publication_type"])
                if value not in PUBLICATION_TYPES:
                    raise ValueError("نوع انتشار نامعتبر است")
                route.publication_type = value
            if "enabled" in fields:
                route.enabled = bool(fields["enabled"])
            if "customer_id" in fields:
                value = fields["customer_id"]
                route.customer_id = int(value) if value else None
            if "source_id" in fields or "source_channel" in fields:
                resolved_id, resolved_channel = self._resolve_source(
                    session,
                    fields.get("source_id"),
                    str(fields.get("source_channel") or route.source_channel or ""),
                )
                route.source_id = resolved_id
                route.source_channel = resolved_channel
            route.updated_at = utcnow()
            session.commit()
        self._audit("manager", "publish_route_updated", int(route_id),
                    {k: v for k, v in fields.items() if k in allowed})
        return self.get(int(route_id)) or {}

    def set_enabled(self, route_id: int, enabled: bool, *, actor: str = "manager") -> dict[str, Any]:
        with self.db.session() as session:
            route = session.get(PublishRoute, int(route_id))
            if route is None:
                raise ValueError("مسیر پیدا نشد")
            route.enabled = bool(enabled)
            route.updated_at = utcnow()
            session.commit()
        self._audit(actor, "publish_route_toggled", int(route_id), {"enabled": bool(enabled)})
        return self.get(int(route_id)) or {}

    def delete(self, route_id: int, *, actor: str = "manager") -> bool:
        with self.db.session() as session:
            route = session.get(PublishRoute, int(route_id))
            if route is None:
                return False
            session.delete(route)
            session.commit()
        self._audit(actor, "publish_route_deleted", int(route_id))
        return True

    def get(self, route_id: int) -> dict[str, Any] | None:
        rows = self.list_routes(route_id=int(route_id))
        return rows[0] if rows else None

    def list_routes(self, *, customer_id: int | None = None,
                    route_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(PublishRoute).order_by(PublishRoute.id.desc())
            if customer_id is not None:
                query = query.filter(PublishRoute.customer_id == int(customer_id))
            if route_id is not None:
                query = query.filter(PublishRoute.id == int(route_id))
            routes = query.limit(500).all()
            customers = {
                row.id: row.code
                for row in session.query(Customer).filter(
                    Customer.id.in_([r.customer_id for r in routes if r.customer_id])
                )
            } if routes else {}
            destination_ids = [
                int(item.destination_id)
                for route in routes
                for item in route.destinations
                if item.destination_id
            ]
            latest: dict[int, Delivery] = {}
            if destination_ids:
                deliveries = (
                    session.query(Delivery)
                    .filter(Delivery.destination_id.in_(destination_ids))
                    .order_by(Delivery.updated_at.desc(), Delivery.id.desc())
                    .limit(2000)
                    .all()
                )
                for delivery in deliveries:
                    latest.setdefault(int(delivery.destination_id), delivery)
            result = []
            for route in routes:
                destinations = []
                for item in route.destinations:
                    delivery = latest.get(int(item.destination_id)) if item.destination_id else None
                    status = item.health_status
                    error = item.last_error
                    if delivery is not None:
                        status = delivery.status
                        error = delivery.last_error_text or delivery.last_error_code or error
                    destinations.append(
                        {
                            "id": int(item.id),
                            "route_id": int(route.id),
                            "platform": item.platform,
                            "platform_fa": PLATFORM_FA.get(item.platform, item.platform),
                            "destination_type": item.destination_type,
                            "destination_type_fa": TYPE_FA.get(
                                item.destination_type, item.destination_type
                            ),
                            "external_id": item.external_id,
                            "title": item.title,
                            "destination_id": int(item.destination_id)
                            if item.destination_id else None,
                            "enabled": bool(item.enabled),
                            "health_status": status,
                            "last_error": error,
                            "last_checked_at": (
                                item.last_checked_at.isoformat(timespec="seconds")
                                if item.last_checked_at else None
                            ),
                            "last_delivery_status": delivery.status if delivery else "",
                            "last_delivery_at": (
                                delivery.updated_at.isoformat(timespec="seconds")
                                if delivery and delivery.updated_at else ""
                            ),
                        }
                    )
                result.append(
                    {
                        "id": int(route.id),
                        "title": route.title,
                        "customer_id": route.customer_id,
                        "customer_code": customers.get(route.customer_id, ""),
                        "source_id": route.source_id,
                        "source_channel": route.source_channel,
                        "publication_type": route.publication_type,
                        "enabled": bool(route.enabled),
                        "created_at": route.created_at.isoformat(timespec="seconds")
                        if route.created_at else "",
                        "destinations": destinations,
                        "healthy": sum(
                            1 for d in destinations if d["health_status"] == "published"
                        ),
                        "blocked": sum(
                            1 for d in destinations
                            if d["health_status"] in {"failed", "needs_manager_review"}
                        ),
                        "pending": sum(
                            1 for d in destinations
                            if d["health_status"] in {"pending", "publishing"}
                        ),
                    }
                )
            return result

    # ---------------------------------------------------------- destinations
    def add_destination(self, route_id: int, platform: str,
                        destination_type: str, external_id: str,
                        *, title: str = "", settings: dict[str, Any] | None = None,
                        actor: str = "manager") -> dict[str, Any]:
        platform = str(platform or "").strip().lower()
        destination_type = str(destination_type or "channel").strip().lower()
        if platform not in PLATFORMS:
            raise ValueError("پلتفرم مقصد نامعتبر است")
        if destination_type not in DESTINATION_TYPES:
            raise ValueError("نوع مقصد نامعتبر است")
        external = _clean_external(platform, external_id)
        with self.db.session() as session:
            route = session.get(PublishRoute, int(route_id))
            if route is None:
                raise ValueError("مسیر پیدا نشد")
            destination = self._ensure_destination(
                session, platform, destination_type, external, title
            )
            existing = (
                session.query(RouteDestination)
                .filter(
                    RouteDestination.route_id == route.id,
                    RouteDestination.platform == platform,
                    RouteDestination.destination_type == destination_type,
                    RouteDestination.external_id == external,
                )
                .first()
            )
            if existing is not None:
                existing.enabled = True
                existing.destination_id = destination.id
                existing.title = title or existing.title
                existing.updated_at = utcnow()
                item_id = int(existing.id)
            else:
                item = RouteDestination(
                    route_id=route.id,
                    platform=platform,
                    destination_type=destination_type,
                    external_id=external,
                    title=str(title or destination.title or ""),
                    destination_id=destination.id,
                    settings_json=json.dumps(settings or {}, ensure_ascii=False),
                    enabled=True,
                    health_status="unverified",
                )
                session.add(item)
                session.flush()
                item_id = int(item.id)
            route.updated_at = utcnow()
            session.commit()
        self._audit(actor, "publish_route_destination_added", int(route_id), {
            "platform": platform, "type": destination_type, "external_id": external,
        })
        route_data = self.get(int(route_id)) or {}
        for item in route_data.get("destinations", []):
            if item["id"] == item_id:
                return item
        return {}

    def remove_destination(self, route_destination_id: int,
                           *, actor: str = "manager") -> bool:
        with self.db.session() as session:
            item = session.get(RouteDestination, int(route_destination_id))
            if item is None:
                return False
            route_id = int(item.route_id)
            session.delete(item)
            session.commit()
        self._audit(actor, "publish_route_destination_removed", route_id,
                    {"route_destination_id": int(route_destination_id)})
        return True

    def set_destination_enabled(self, route_destination_id: int, enabled: bool,
                                *, actor: str = "manager") -> bool:
        with self.db.session() as session:
            item = session.get(RouteDestination, int(route_destination_id))
            if item is None:
                return False
            route_id = int(item.route_id)
            item.enabled = bool(enabled)
            item.updated_at = utcnow()
            session.commit()
        self._audit(actor, "publish_route_destination_toggled", route_id,
                    {"route_destination_id": route_destination_id,
                     "enabled": bool(enabled)})
        return True

    def _ensure_destination(self, session, platform: str, destination_type: str,
                            external_id: str, title: str) -> Destination:
        destination = (
            session.query(Destination)
            .filter(Destination.platform == platform,
                    Destination.external_id == external_id)
            .first()
        )
        if destination is None:
            # A legacy row may store the same chat with/without '@'.
            wanted = external_id.lstrip("@").lower()
            for candidate in session.query(Destination).filter(
                Destination.platform == platform
            ):
                if candidate.external_id.lstrip("@").lower() == wanted:
                    destination = candidate
                    break
        account = self._account_for(session, platform)
        if destination is None:
            destination = Destination(
                platform=platform,
                external_id=external_id,
                title=str(title or external_id),
                kind=destination_type,
                assigned_account_id=account.id if account else None,
                enabled=True,
                health_status="unverified",
            )
            session.add(destination)
            session.flush()
        else:
            if destination.assigned_account_id is None and account is not None:
                destination.assigned_account_id = account.id
            if title:
                destination.title = str(title)
            if platform != "instagram":
                # Instagram keeps one Destination per IG account; the route
                # row's destination_type decides Story vs Feed at send time.
                destination.kind = destination_type
            destination.enabled = True
        return destination

    def _account_for(self, session, platform: str) -> Account | None:
        if platform == "telegram" and callable(self.default_account_id):
            try:
                account_id = self.default_account_id(platform)
            except Exception:  # noqa: BLE001 - fall back to a synthetic row
                log.debug("_account_for: ignored error", exc_info=True)
                account_id = None
            if account_id:
                account = session.get(Account, int(account_id))
                if account is not None:
                    return account
        account = (
            session.query(Account)
            .filter(
                Account.platform == platform,
                Account.enabled.is_(True),
                Account.status == "active",
            )
            .order_by(Account.id.asc())
            .first()
        )
        if account is not None:
            return account
        account = Account(
            platform=platform,
            label=f"{platform}-routes",
            kind="bot",
            status="active",
            enabled=True,
        )
        session.add(account)
        session.flush()
        return account

    # --------------------------------------------------------------- routing
    def destinations_for_source(self, source_id: int,
                                source_external_id: str = "") -> list[dict[str, Any]]:
        """Active route targets matching a source, rendered as queue targets.

        The return value is intentionally the same shape the legacy routing
        engine produces (``destination_id`` + ``operation_type``) plus the
        route id for diagnostics.
        """
        key = _channel_key(source_external_id) if source_external_id else ""
        with self.db.session() as session:
            rows = (
                session.query(RouteDestination, PublishRoute, Destination)
                .join(PublishRoute, PublishRoute.id == RouteDestination.route_id)
                .join(Destination, Destination.id == RouteDestination.destination_id)
                .filter(
                    PublishRoute.enabled.is_(True),
                    RouteDestination.enabled.is_(True),
                    Destination.enabled.is_(True),
                )
                .order_by(PublishRoute.id.asc(), RouteDestination.id.asc())
                .all()
            )
            result: list[dict[str, Any]] = []
            for item, route, destination in rows:
                if not self._matches(route, int(source_id), key):
                    continue
                operation = "story" if item.destination_type == "story" else "channel_post"
                result.append(
                    {
                        "route_id": int(route.id),
                        "route_title": route.title,
                        "route_destination_id": int(item.id),
                        "destination_id": int(destination.id),
                        "operation_type": operation,
                        "platform": item.platform,
                        "destination_type": item.destination_type,
                    }
                )
            return result

    @staticmethod
    def _matches(route: PublishRoute, source_id: int, key: str) -> bool:
        if route.source_id is not None and int(route.source_id) == source_id:
            return True
        # A recreated Source row gets a new id; the stored channel text keeps
        # the route alive instead of silently stopping publication.
        if not key:
            return False
        route_key = _channel_key(route.source_channel)
        if not route_key:
            return False
        return route_key == key or key.endswith(route_key) or route_key.endswith(key)

    def route_ids_for_source(self, source_id: int, source_external_id: str = "") -> set[int]:
        return {
            int(item["route_id"])
            for item in self.destinations_for_source(source_id, source_external_id)
        }

    # ---------------------------------------------------------------- health
    def record_delivery(self, destination_id: int, status: str,
                        error_text: str | None = None) -> None:
        """Mirror one delivery outcome onto every route using that target."""
        if not destination_id:
            return
        with self.db.session() as session:
            items = (
                session.query(RouteDestination)
                .filter(RouteDestination.destination_id == int(destination_id))
                .all()
            )
            if not items:
                return
            for item in items:
                item.health_status = status
                item.last_error = (error_text or "")[:1000] or None
                item.last_checked_at = utcnow()
                item.updated_at = utcnow()
            session.commit()

    def refresh_health(self) -> int:
        """Recompute health from the latest delivery of every materialised target."""
        with self.db.session() as session:
            items = session.query(RouteDestination).all()
            if not items:
                return 0
            destination_ids = [int(i.destination_id) for i in items if i.destination_id]
            latest: dict[int, Delivery] = {}
            if destination_ids:
                for delivery in (
                    session.query(Delivery)
                    .filter(Delivery.destination_id.in_(destination_ids))
                    .order_by(Delivery.updated_at.desc(), Delivery.id.desc())
                    .limit(3000)
                ):
                    latest.setdefault(int(delivery.destination_id), delivery)
            changed = 0
            for item in items:
                delivery = latest.get(int(item.destination_id)) if item.destination_id else None
                if delivery is None:
                    continue
                status = delivery.status
                error = delivery.last_error_text or delivery.last_error_code
                if (item.health_status != status) or (item.last_error != error):
                    item.health_status = status
                    item.last_error = (error or "")[:1000] or None
                    item.last_checked_at = utcnow()
                    changed += 1
            session.commit()
            return changed

    def summary(self) -> dict[str, Any]:
        with self.db.session() as session:
            routes = session.query(func.count(PublishRoute.id)).scalar() or 0
            active = (
                session.query(func.count(PublishRoute.id))
                .filter(PublishRoute.enabled.is_(True))
                .scalar() or 0
            )
            targets = session.query(func.count(RouteDestination.id)).scalar() or 0
            by_platform = dict(
                session.query(RouteDestination.platform, func.count(RouteDestination.id))
                .group_by(RouteDestination.platform)
                .all()
            )
        return {
            "routes": int(routes),
            "active_routes": int(active),
            "destinations": int(targets),
            "by_platform": {k: int(v) for k, v in by_platform.items()},
        }

    # -------------------------------------------------------------- previews
    def preview_for_message(self, message_id: int) -> list[dict[str, Any]]:
        """Read-only route preview used by dry-run screens and tests."""
        with self.db.session() as session:
            message = session.get(Message, int(message_id))
            if message is None:
                return []
            source_id = int(message.source_id)
            source_ref = message.source.external_id if message.source else ""
        return self.destinations_for_source(source_id, source_ref)
