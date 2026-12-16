"""Owner-configured subscription tiers and their destination-group limit.

A plan is data, not code: the owner adds, renames, re-caps or retires a tier
from the panel/settings, and the number of groups a customer may select follows
the plan they are on. Nothing here is hardcoded at send time — the customer row
keeps a snapshot (``group_limit``) taken when the plan was assigned, so changing
a plan later never rewrites history silently.

The months/prices of the wallet (``wallet.PLAN_PRICES_TOMAN``) stay untouched:
they answer "how long is the subscription", this module answers "how many
destinations may it select". Both limits are enforced by the engine gate.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..database.clock import utcnow
from ..database.models import Customer, SubscriptionPlan

# Seeded once when the table is empty; every field stays editable afterwards.
# One row per (tier, duration): "پایه ۱ ماهه", "پایه ۳ ماهه" and "پایه ۶ ماهه"
# are three explicit choices, so a sale's price and its days are one row and
# never have to be guessed at activation time.
#
#   code, name, group limit (0 = unlimited), duration days
DEFAULT_PLANS: tuple[tuple[str, str, int, int], ...] = (
    ("basic", "پایه", 30, 30),
    ("plus", "حرفه‌ای", 40, 30),
    ("pro", "ویژه", 50, 30),
    ("unlimited", "نامحدود", 0, 30),
    ("basic-3m", "پایه ۳ ماهه", 30, 90),
    ("plus-3m", "حرفه‌ای ۳ ماهه", 40, 90),
    ("pro-3m", "ویژه ۳ ماهه", 50, 90),
    ("unlimited-3m", "نامحدود ۳ ماهه", 0, 90),
    ("basic-6m", "پایه ۶ ماهه", 30, 180),
    ("plus-6m", "حرفه‌ای ۶ ماهه", 40, 180),
    ("pro-6m", "ویژه ۶ ماهه", 50, 180),
    ("unlimited-6m", "نامحدود ۶ ماهه", 0, 180),
    ("basic-12m", "پایه ۱۲ ماهه", 30, 365),
    ("plus-12m", "حرفه‌ای ۱۲ ماهه", 40, 365),
    ("pro-12m", "ویژه ۱۲ ماهه", 50, 365),
    ("unlimited-12m", "نامحدود ۱۲ ماهه", 0, 365),
)

# Seeded prices (Toman) for those defaults; the owner edits them in the panel/bot.
DEFAULT_PRICES_TOMAN: dict[str, int] = {
    "basic": 4_000_000,
    "plus": 4_500_000,
    "pro": 5_000_000,
    "unlimited": 6_000_000,
    "basic-3m": 10_000_000,
    "plus-3m": 11_000_000,
    "pro-3m": 12_000_000,
    "unlimited-3m": 15_000_000,
    "basic-6m": 18_000_000,
    "plus-6m": 20_000_000,
    "pro-6m": 22_000_000,
    "unlimited-6m": 27_000_000,
    # 12-month rows are twice the 6-month price: one year at the 6-month rate.
    # The owner edits them from the panel; they are not a discount surprise.
    "basic-12m": 36_000_000,
    "plus-12m": 40_000_000,
    "pro-12m": 44_000_000,
    "unlimited-12m": 54_000_000,
}

# The prices the tiers were seeded with before the multi-month catalog.
LEGACY_DEFAULT_PRICES_TOMAN: dict[str, int] = {
    "basic": 150_000,
    "plus": 380_000,
    "pro": 700_000,
    "unlimited": 1_200_000,
}

UNLIMITED_GROUPS_FA = "بدون سقف"


def duration_label(days: int) -> str:
    """«۱ ماهه» for a 30/90/180-day plan, «۴۵ روزه» otherwise."""
    days = int(days or 0)
    if days <= 0:
        return ""
    months, rest = divmod(days, 30)
    if rest == 0 and months in (1, 3, 6, 12):
        return f"{months} ماهه"
    return f"{days} روزه"


def plan_emoji(code: str) -> str:
    """One icon per tier; the ‑3m/‑6m rows share their base tier's icon."""
    return {"basic": "📦", "plus": "🚀", "pro": "💎", "unlimited": "👑"}.get(
        str(code or "").split("-")[0], "📦"
    )


class PlansError(ValueError):
    """Owner-facing validation error for a plan definition."""


def normalize_code(code: str) -> str:
    value = (code or "").strip().lower()
    if not value:
        raise PlansError("کد پلن نمی‌تواند خالی باشد")
    if len(value) > 32:
        raise PlansError("کد پلن بیش از ۳۲ نویسه است")
    return value


class PlansService:
    def __init__(self, db, state=None, clock=None) -> None:
        self.db = db
        self.state = state
        self.clock = clock or utcnow

    def _audit(self, action: str, target: str, detail: dict[str, Any] | None = None,
               actor: str = "manager") -> None:
        if self.state is not None:
            self.state.audit(actor, action, "plan", target, detail or {})

    # ------------------------------------------------------------------ reads

    @staticmethod
    def _row(plan: SubscriptionPlan) -> dict[str, Any]:
        return {
            "id": int(plan.id),
            "code": plan.code,
            "name": plan.name or plan.code,
            "group_limit": int(plan.group_limit or 0),
            "group_limit_fa": (
                UNLIMITED_GROUPS_FA if not plan.group_limit else str(int(plan.group_limit))
            ),
            "price_toman": int(plan.price_toman or 0),
            "duration_days": int(plan.duration_days or 0),
            "daily_quota": int(plan.default_daily_quota or 0),
            "active": bool(plan.active),
            "note": plan.note or "",
            "updated_at": plan.updated_at,
        }

    def list_plans(self, *, include_inactive: bool = True) -> list[dict[str, Any]]:
        def _query() -> list[SubscriptionPlan]:
            with self.db.session() as session:
                query = session.query(SubscriptionPlan)
                if not include_inactive:
                    query = query.filter(SubscriptionPlan.active.is_(True))
                return query.order_by(SubscriptionPlan.id).all()

        rows = _query()
        if not rows:
            # Any entry point (GUI, dashboard, CLI) sees the default tiers.
            self.ensure_defaults()
            rows = _query()
        return [self._row(plan) for plan in rows]

    def get(self, code: str) -> dict[str, Any] | None:
        code = normalize_code(code)
        with self.db.session() as session:
            plan = (
                session.query(SubscriptionPlan)
                .filter(SubscriptionPlan.code == code)
                .first()
            )
            return self._row(plan) if plan is not None else None

    def ensure_defaults(self) -> int:
        """Insert the default tiers once; returns how many were created."""
        created = 0
        with self.db.session() as session:
            existing = {
                row[0]
                for row in session.query(SubscriptionPlan.code).all()
            }
            for code, name, group_limit, days in DEFAULT_PLANS:
                if code in existing:
                    continue
                session.add(
                    SubscriptionPlan(
                        code=code,
                        name=name,
                        group_limit=int(group_limit),
                        price_toman=DEFAULT_PRICES_TOMAN.get(code, 0),
                        duration_days=int(days),
                        active=True,
                        note="پلن پیش‌فرض؛ از پنل قابل ویرایش است",
                    )
                )
                created += 1
            session.commit()
        if created:
            self._audit("plans_seeded", "defaults", {"created": created}, actor="system")
        return created

    # ----------------------------------------------------------------- writes

    def save(
        self,
        code: str,
        *,
        name: str | None = None,
        group_limit: int | None = None,
        active: bool | None = None,
        note: str | None = None,
        price_toman: int | None = None,
        duration_days: int | None = None,
        daily_quota: int | None = None,
        actor: str = "manager",
    ) -> dict[str, Any]:
        """Create or update a tier. ``group_limit = 0`` means no limit."""
        code = normalize_code(code)
        if group_limit is not None:
            if not isinstance(group_limit, int) or group_limit < 0:
                raise PlansError("سقف گروه باید عدد صحیح و نامنفی باشد")
            if group_limit > 10_000:
                raise PlansError("سقف گروه بیش از حد بزرگ است")
        for label, value in (
            ("قیمت", price_toman),
            ("مدت اعتبار", duration_days),
            ("سهمیهٔ روزانه", daily_quota),
        ):
            if value is not None and (not isinstance(value, int) or value < 0):
                raise PlansError(f"{label} باید عدد صحیح و نامنفی باشد")
        with self.db.session() as session:
            plan = (
                session.query(SubscriptionPlan)
                .filter(SubscriptionPlan.code == code)
                .first()
            )
            created = plan is None
            previous: dict[str, Any] = {}
            if plan is None:
                plan = SubscriptionPlan(code=code, name=name or code, group_limit=0, active=True)
                session.add(plan)
                session.flush()
            else:
                previous = {
                    "name": plan.name,
                    "group_limit": int(plan.group_limit or 0),
                    "price_toman": int(plan.price_toman or 0),
                    "active": bool(plan.active),
                }
            if name is not None:
                plan.name = (name or code).strip()[:128]
            if group_limit is not None:
                plan.group_limit = int(group_limit)
            if active is not None:
                plan.active = bool(active)
            if note is not None:
                plan.note = note[:512]
            if price_toman is not None:
                plan.price_toman = int(price_toman)
            if duration_days is not None:
                plan.duration_days = int(duration_days)
            if daily_quota is not None:
                plan.default_daily_quota = int(daily_quota)
            plan.updated_at = self.clock()
            row = self._row(plan)
            session.commit()
        self._audit(
            "plan_created" if created else "plan_updated",
            code,
            {"previous": previous,
             "now": {k: row[k] for k in ("name", "group_limit", "price_toman", "active")}},
            actor=actor,
        )
        return row

    def delete(self, code: str, *, actor: str = "manager") -> bool:
        """Remove a tier. Customers keep their snapshot until re-assigned."""
        code = normalize_code(code)
        with self.db.session() as session:
            plan = (
                session.query(SubscriptionPlan)
                .filter(SubscriptionPlan.code == code)
                .first()
            )
            if plan is None:
                return False
            users = (
                session.query(Customer)
                .filter(Customer.plan_code == code)
                .count()
            )
            if users:
                raise PlansError(
                    f"این پلن روی {users} مشتری فعال است؛ اول پلن آن‌ها را عوض کنید"
                )
            session.delete(plan)
            session.commit()
        self._audit("plan_deleted", code, {}, actor=actor)
        return True


def plan_group_limit(plan_code: str, session: Session) -> int:
    """Snapshot the configured limit of a plan (0 = unlimited)."""
    plan = (
        session.query(SubscriptionPlan)
        .filter(SubscriptionPlan.code == normalize_code(plan_code))
        .first()
    )
    if plan is None:
        raise PlansError(f"پلن «{plan_code}» تعریف نشده است")
    if not plan.active:
        raise PlansError(f"پلن «{plan.code}» غیرفعال است")
    return int(plan.group_limit or 0)


def plan_summary(plans: list[dict[str, Any]]) -> str:
    """One-line Persian summary for tables and logs."""
    parts = [
        f"{plan['name']}={plan['group_limit_fa']}" for plan in plans if plan["active"]
    ]
    return " · ".join(parts) if parts else "بدون پلن فعال"
