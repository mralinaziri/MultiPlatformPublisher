"""Destination group health, error classification and diagnostics data.

Classification reuses the engine's single source of truth
(``mpp.core.error_policy``) so the UI and the delivery engine can never
disagree about whether an error is temporary, permanent or ambiguous.

Error memory is read-only here: nothing in this module edits a delivery, and a
"reactivate" only flips ``Destination.enabled``. Permanent failures are never
retried automatically.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import case, func, text

from ..core.error_policy import ErrorClass, classify
from ..customers.service import BLOCKED_REASON_FA, blocked_reason
from ..database.clock import utcnow
from ..database.models import Account, Customer, Delivery, Destination
from ..fa_labels import ACCOUNT_HEALTH_FA

CLASS_LABELS_FA = {
    ErrorClass.TEMPORARY.value: "موقت",
    ErrorClass.PERMANENT.value: "دائمی",
    ErrorClass.AMBIGUOUS.value: "نامشخص",
}

# Account health wording lives in the shared label table with every other
# status the UIs print (mpp/fa_labels.py).
STATUS_LABELS_FA = ACCOUNT_HEALTH_FA

STATUS_TONES = {
    "healthy": "ok",
    "degraded": "warn",
    "blocked": "warn",
    "error_permanent": "bad",
    "paused": "warn",
    "disabled": "muted",
    "idle": "muted",
    "never": "muted",
}

RECOVERY_LABELS_FA = {
    "published": "تحویل شد",
    "publishing": "در حال ارسال",
    "pending": "در انتظار تلاش مجدد",
    "needs_manager_review": "منتظر تصمیم مدیر",
    "unknown_result": "نتیجهٔ نامشخص — ارسال مجدد ممنوع",
    "failed": "متوقف پس از تلاش‌ها",
    "stopped": "لغو/متوقف‌شده",
}

# Statuses that still have a live retry path inside the engine.
RETRYABLE_STATUSES = {"pending", "publishing"}

EMPTY_STATS = {"total": 0, "published": 0, "failed": 0, "pending": 0,
               "review": 0, "unknown": 0}


def classify_error(code: str | None) -> str:
    """'temporary' | 'permanent' | 'ambiguous' (empty code -> temporary)."""
    return classify(code).value


def error_class_fa(code: str | None) -> str:
    return CLASS_LABELS_FA.get(classify_error(code), "—")


def recovery_state(status: str) -> str:
    return RECOVERY_LABELS_FA.get(status, status)


def explain(code: str | None, raw: str | None = "") -> str:
    """Plain Persian explanation; reuses the engine's operator hints."""
    from ..app import explain_error_fa

    return explain_error_fa(code, raw)


class GroupHealthService:
    def __init__(self, db, state=None, clock=None) -> None:
        self.db = db
        self.state = state
        self.clock = clock or utcnow

    # --------------------------------------------------------------- aggregates

    def _aggregates(self, session) -> dict[int, dict[str, Any]]:
        rows = (
            session.query(
                Delivery.destination_id,
                func.count(Delivery.id),
                func.sum(case((Delivery.status == "published", 1), else_=0)),
                func.sum(case((Delivery.status == "failed", 1), else_=0)),
                func.sum(case((Delivery.status == "pending", 1), else_=0)),
                func.sum(case((Delivery.status == "needs_manager_review", 1), else_=0)),
                func.sum(case((Delivery.status == "unknown_result", 1), else_=0)),
            )
            .group_by(Delivery.destination_id)
            .all()
        )
        return {
            int(row[0]): {
                "total": int(row[1] or 0),
                "published": int(row[2] or 0),
                "failed": int(row[3] or 0),
                "pending": int(row[4] or 0),
                "review": int(row[5] or 0),
                "unknown": int(row[6] or 0),
            }
            for row in rows
        }

    def _last_success(self, session) -> dict[int, Any]:
        rows = (
            session.query(Delivery.destination_id, func.max(Delivery.updated_at))
            .filter(Delivery.status == "published")
            .group_by(Delivery.destination_id)
            .all()
        )
        return {int(row[0]): row[1] for row in rows}

    def _last_errors(self, session) -> dict[int, Delivery]:
        last_ids = (
            session.query(Delivery.destination_id, func.max(Delivery.id))
            .filter(Delivery.last_error_code.is_not(None))
            .group_by(Delivery.destination_id)
            .all()
        )
        ids = [row[1] for row in last_ids if row[1] is not None]
        if not ids:
            return {}
        rows = session.query(Delivery).filter(Delivery.id.in_(ids)).all()
        return {int(delivery.destination_id): delivery for delivery in rows}

    # -------------------------------------------------------------------- rows

    def rows(self) -> list[dict[str, Any]]:
        now = self.clock()
        with self.db.session() as session:
            aggregates = self._aggregates(session)
            last_success = self._last_success(session)
            last_errors = self._last_errors(session)
            customers = {c.id: c for c in session.query(Customer).all()}
            destinations = (
                session.query(Destination, Account)
                .outerjoin(Account, Destination.assigned_account_id == Account.id)
                .order_by(Destination.id)
                .all()
            )
            out: list[dict[str, Any]] = []
            for destination, account in destinations:
                stats = aggregates.get(int(destination.id), EMPTY_STATS)
                error = last_errors.get(int(destination.id))
                success_at = last_success.get(int(destination.id))
                flood_seconds = 0
                if (
                    account is not None
                    and account.flood_until
                    and account.flood_until > now
                ):
                    flood_seconds = int((account.flood_until - now).total_seconds())
                customer = customers.get(destination.customer_id or 0)
                blocked = blocked_reason(customer) if customer is not None else None
                status_key = self._status_key(
                    destination, stats, error, success_at, flood_seconds, blocked, now
                )
                out.append(
                    {
                        "id": int(destination.id),
                        "title": destination.title or destination.external_id,
                        "external_id": destination.external_id,
                        "platform": destination.platform,
                        "kind": destination.kind,
                        "enabled": bool(destination.enabled),
                        "account_label": (account.label if account else "—"),
                        "flood_seconds": flood_seconds,
                        "service_blocked": blocked is not None,
                        "blocked_reason": blocked or "",
                        "blocked_reason_fa": BLOCKED_REASON_FA.get(blocked or "", ""),
                        "status_key": status_key,
                        "status_fa": STATUS_LABELS_FA[status_key],
                        "tone": STATUS_TONES[status_key],
                        "last_success_at": success_at,
                        "last_error_at": error.updated_at if error else None,
                        "error_code": error.last_error_code if error else "",
                        "error_text": error.last_error_text if error else "",
                        "error_class": classify_error(
                            error.last_error_code if error else None
                        )
                        if error
                        else "",
                        "error_class_fa": (
                            error_class_fa(error.last_error_code) if error else "—"
                        ),
                        "error_fa": (
                            explain(error.last_error_code, error.last_error_text)
                            if error
                            else ""
                        ),
                        "error_delivery_id": int(error.id) if error else None,
                        "error_status": error.status if error else "",
                        "retry_at": error.not_before if error else None,
                        "retry_pending": bool(
                            error and error.status in RETRYABLE_STATUSES
                        ),
                        "attempts": int(error.attempts) if error else 0,
                        "pending": stats["pending"],
                        "review": stats["review"],
                        "unknown": stats["unknown"],
                        "published": stats["published"],
                        "failed": stats["failed"],
                        "total": stats["total"],
                        "permission_status": self._permission(
                            stats, error, destination
                        ),
                        "customer_id": destination.customer_id,
                        "customer_code": customer.code if customer else "",
                        "can_reactivate": (not destination.enabled),
                    }
                )
            return out

    @staticmethod
    def _permission(stats: dict[str, Any], error: Delivery | None,
                    destination: Destination) -> str:
        """Best evidence available locally; 'unknown' is never shown as OK."""
        if error is not None and error.last_error_code:
            code = error.last_error_code.upper()
            if any(marker in code for marker in ("PERMISSION", "BOT_REMOVED",
                                                 "BOT_NOT_MEMBER", "BOT_BLOCKED",
                                                 "FORBIDDEN", "CHAT_WRITE")):
                return "denied"
            if "UNKNOWN" in code:
                return "unknown"
        if stats["published"]:
            return "permitted"
        if destination.platform == "mock":
            return "permitted"
        return "unknown"

    @staticmethod
    def _status_key(destination, stats, error, success_at, flood_seconds,
                    blocked, now) -> str:
        if not destination.enabled:
            return "disabled"
        if blocked is not None:
            return "blocked"
        if flood_seconds:
            return "paused"
        if error is not None and classify(error.last_error_code) is ErrorClass.PERMANENT:
            decision_open = error.status in {"failed", "needs_manager_review", "stopped"}
            if decision_open:
                return "error_permanent"
        if error is not None and classify(error.last_error_code) is ErrorClass.AMBIGUOUS:
            return "degraded"
        if error is not None and error.status == "pending":
            return "degraded"
        if success_at is not None:
            return "healthy"
        if stats["total"]:
            return "idle"
        return "never"

    # ---------------------------------------------------------------- summary

    def summary(self) -> dict[str, Any]:
        now = self.clock()
        with self.db.session() as session:
            by_status = dict(
                session.query(Delivery.status, func.count(Delivery.id))
                .group_by(Delivery.status)
                .all()
            )
            last_success = (
                session.query(func.max(Delivery.updated_at))
                .filter(Delivery.status == "published")
                .scalar()
            )
            error_rows = (
                session.query(Delivery.last_error_code, Delivery.status,
                              func.count(Delivery.id))
                .filter(Delivery.last_error_code.is_not(None))
                .group_by(Delivery.last_error_code, Delivery.status)
                .all()
            )
            destinations = session.query(func.count(Destination.id)).scalar() or 0
            enabled_destinations = (
                session.query(func.count(Destination.id))
                .filter(Destination.enabled.is_(True))
                .scalar()
                or 0
            )
            blocked_destinations = 0
            permission_retired = (
                session.query(func.count(Destination.id))
                .filter(Destination.blocked_at.is_not(None))
                .scalar()
                or 0
            )
            customer_rows = (
                session.query(Destination.enabled, Customer)
                .join(Customer, Destination.customer_id == Customer.id)
                .all()
            )
            for enabled, customer in customer_rows:
                if enabled and blocked_reason(customer) is not None:
                    blocked_destinations += 1
            last_24h = now - timedelta(hours=24)
            published_24h = (
                session.query(func.count(Delivery.id))
                .filter(Delivery.status == "published", Delivery.updated_at >= last_24h)
                .scalar()
                or 0
            )
        temporary = permanent = ambiguous = 0
        for code, status, count in error_rows:
            if status in {"pending", "needs_manager_review", "failed", "unknown_result"}:
                cls = classify(code)
                if cls is ErrorClass.PERMANENT:
                    permanent += int(count)
                elif cls is ErrorClass.AMBIGUOUS:
                    ambiguous += int(count)
                else:
                    temporary += int(count)
        return {
            "by_status": {str(k): int(v) for k, v in by_status.items()},
            "pending": int(by_status.get("pending", 0)),
            "publishing": int(by_status.get("publishing", 0)),
            "published": int(by_status.get("published", 0)),
            "failed": int(by_status.get("failed", 0)),
            "review": int(by_status.get("needs_manager_review", 0)),
            "unknown": int(by_status.get("unknown_result", 0)),
            "published_24h": int(published_24h),
            "last_success_at": last_success,
            "destinations": int(destinations),
            "destinations_enabled": int(enabled_destinations),
            "temporary_errors": temporary,
            "permanent_errors": permanent,
            "ambiguous_errors": ambiguous,
            "blocked_destinations": blocked_destinations,
            # Groups the permission guard retired (PERMISSION_DENIED /
            # chat-not-found in a row). Kept apart from credit blocks.
            "permission_retired_destinations": int(permission_retired),
        }

    # ----------------------------------------------------------------- errors

    def error_feed(self, limit: int = 200, class_key: str | None = None) -> list[dict[str, Any]]:
        """Persistent error memory: every delivery that recorded an error."""
        with self.db.session() as session:
            query = (
                session.query(Delivery, Destination, Customer)
                .join(Destination, Delivery.destination_id == Destination.id)
                .outerjoin(Customer, Destination.customer_id == Customer.id)
                .filter(Delivery.last_error_code.is_not(None))
                .order_by(Delivery.id.desc())
            )
            rows = query.limit(limit if not class_key else max(limit * 5, 100)).all()
            out: list[dict[str, Any]] = []
            for delivery, destination, customer in rows:
                cls = classify_error(delivery.last_error_code)
                if class_key and cls != class_key:
                    continue
                out.append(
                    {
                        "delivery_id": int(delivery.id),
                        "destination_id": int(destination.id),
                        "destination": destination.title or destination.external_id,
                        "platform": destination.platform,
                        "customer_code": customer.code if customer else "",
                        "customer_id": customer.id if customer else None,
                        "status": delivery.status,
                        "recovery": recovery_state(delivery.status),
                        "error_code": delivery.last_error_code or "",
                        "error_text": delivery.last_error_text or "",
                        "error_class": cls,
                        "error_class_fa": CLASS_LABELS_FA.get(cls, cls),
                        "error_fa": explain(delivery.last_error_code, delivery.last_error_text),
                        "attempts": int(delivery.attempts),
                        "retry_at": delivery.not_before,
                        "retry_pending": delivery.status in RETRYABLE_STATUSES,
                        "created_at": delivery.created_at,
                        "updated_at": delivery.updated_at,
                    }
                )
                if len(out) >= limit:
                    break
            return out

    def group_history(self, destination_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(Delivery)
                .filter(Delivery.destination_id == destination_id)
                .order_by(Delivery.id.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "delivery_id": int(delivery.id),
                    "status": delivery.status,
                    "recovery": recovery_state(delivery.status),
                    "attempts": int(delivery.attempts),
                    "error_code": delivery.last_error_code or "",
                    "error_class_fa": (
                        error_class_fa(delivery.last_error_code)
                        if delivery.last_error_code
                        else "—"
                    ),
                    "error_fa": (
                        explain(delivery.last_error_code, delivery.last_error_text)
                        if delivery.last_error_code
                        else ""
                    ),
                    "remote_id": delivery.remote_id or "",
                    "updated_at": delivery.updated_at,
                }
                for delivery in rows
            ]

    # ------------------------------------------------------------- reactivate

    def reactivate(self, destination_id: int, *, actor: str = "manager") -> bool:
        """Re-enable an existing disabled group. Never touches error history."""
        with self.db.session() as session:
            destination = session.get(Destination, destination_id)
            if destination is None or destination.enabled:
                return False
            destination.enabled = True
            title = destination.title or destination.external_id
            session.commit()
        if self.state is not None:
            self.state.audit(
                actor, "reactivate_destination", "destination", destination_id,
                {"destination": title},
            )
        return True

    # ------------------------------------------------------------ diagnostics

    def database_health(self, db_url: str = "") -> dict[str, Any]:
        info: dict[str, Any] = {"ok": True, "url_kind": "sqlite" if "sqlite" in db_url else "other"}
        try:
            with self.db.engine.connect() as connection:
                info["journal_mode"] = connection.execute(
                    text("PRAGMA journal_mode")
                ).scalar()
                info["foreign_keys"] = connection.execute(
                    text("PRAGMA foreign_keys")
                ).scalar()
                integrity = connection.execute(text("PRAGMA quick_check")).scalar()
                info["integrity"] = integrity
                info["ok"] = str(integrity).lower() == "ok"
                info["tables"] = connection.execute(
                    text("SELECT COUNT(*) FROM sqlite_master WHERE type='table'")
                ).scalar()
        except Exception as exc:  # noqa: BLE001 - diagnostics must never crash
            info["ok"] = False
            info["error"] = f"{type(exc).__name__}: {exc}"
        return info


def database_file_size(db_url: str) -> int | None:
    if "sqlite:///" not in db_url:
        return None
    path = db_url.split("sqlite:///", 1)[1]
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


def free_disk_gb(path: Path) -> float | None:
    try:
        return round(shutil.disk_usage(str(path)).free / 1e9, 1)
    except OSError:
        return None


TASK_NAMES = ("MultiPlatformPublisher-Engine", "MultiPlatformPublisher-DailyBackup")


def task_scheduler_status() -> dict[str, Any]:
    """Report only what Windows actually reports; never assume or claim."""
    if platform.system() != "Windows":
        return {"supported": False, "registered": [], "detail": "فقط در ویندوز"}
    registered: list[str] = []
    detail = ""
    try:
        for name in TASK_NAMES:
            completed = subprocess.run(
                ["schtasks", "/Query", "/TN", name],
                capture_output=True, text=True, timeout=8, check=False,
            )
            if completed.returncode == 0:
                registered.append(name)
        if not registered:
            detail = "تسکی با این نام‌ها ثبت نشده است"
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - OS specific
        detail = f"بررسی ممکن نشد: {type(exc).__name__}"
    return {"supported": True, "registered": registered, "detail": detail}


def secrets_policy_note() -> str:
    return (
        "توکن ربات و کلید مستر هرگز در رابط کاربری نمایش داده نمی‌شود؛ "
        "کلید محلی با DPAPI ویندوز محافظت می‌شود."
    )


def env_note() -> str:
    return f"Python {platform.python_version()} · {platform.system()} {platform.release()} · PID {os.getpid()}"
