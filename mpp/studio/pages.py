"""Studio pages: each one renders a slice of the console snapshot."""

from __future__ import annotations

import html
from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..fa_labels import status_fa
from ..identity import customer_label
from . import theme, widgets
from .context import StudioContext
from .formatting import fa_int, fa_money, since, timestamp, truncate
from .widgets import Card, KeyValue, StatCard, Table


def _button(text: str, slot, *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    if kind:
        button.setObjectName(kind)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(slot)
    return button


def tunnel_status_fa(value) -> str:
    """Persian label for a tunnel/last-ping status (shared table)."""
    return status_fa(value)


def _state_badge(ok: bool, ok_text: str, bad_text: str) -> QLabel:
    return widgets.badge(ok_text if ok else bad_text, "ok" if ok else "bad")


def _metric_total(metrics: dict[str, Any]) -> int:
    return sum(
        int(value)
        for value in (metrics or {}).values()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    )


def _int_metrics(metrics: dict[str, Any]) -> list[tuple[str, int]]:
    """Numeric metric counters; the payload sends floats for SQL sums."""
    return [
        (str(key), int(value))
        for key, value in (metrics or {}).items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]


class BasePage(QWidget):
    title = ""
    subtitle = ""

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.setObjectName("Page")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(widgets.label(self.title, "H1"))
        if self.subtitle:
            titles.addWidget(widgets.label(self.subtitle, "Muted"))
        head.addLayout(titles, 1)

        self.updated = widgets.label("—", "MutedSmall")
        head.addWidget(self.updated, 0, Qt.AlignVCenter)
        head.addWidget(
            _button("به‌روزرسانی", self.ctx.refresh, kind="NavMini"),
            0,
            Qt.AlignVCenter,
        )
        root.addLayout(head)

        self.body = QVBoxLayout()
        self.body.setSpacing(14)
        root.addLayout(self.body, 1)

    def apply(self, snapshot: dict[str, Any]) -> None:  # pragma: no cover - UI hook
        at = snapshot.get("at")
        if at:
            self.updated.setText("آخرین به‌روزرسانی: " + timestamp(at))


# --------------------------------------------------------------------- overview
class OverviewPage(BasePage):
    title = "داشبورد عملیات"
    subtitle = "نمای زندهٔ صف انتشار، شبکه و دستیار هوشمند"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.card_pending = StatCard("در صف انتشار", "—", "منتظر ارسال", theme.PRIMARY, "send")
        self.card_active = StatCard("در حال ارسال", "—", "کارهای فعال", theme.ACCENT, "activity")
        self.card_customers = StatCard("مشتریان", "—", "اشتراک فعال", theme.SUCCESS, "users")
        self.card_bots = StatCard("ربات‌ها", "—", "زیرربات در حال دریافت", theme.WARNING, "bot")
        for card in (self.card_pending, self.card_active, self.card_customers, self.card_bots):
            stats.addWidget(card, 1)
        self.body.addLayout(stats)

        middle = QHBoxLayout()
        middle.setSpacing(14)

        left = QVBoxLayout()
        left.setSpacing(14)
        self.pipeline = Card("وضعیت انتشار", "صف، بازبینی و سرعت پردازش")
        self.pipeline_chips = widgets.chip_row([("—", "muted")])
        self.pipeline.add(self.pipeline_chips)
        self.pipeline_metrics = widgets.MetricStrip(
            [("در صف", "—"), ("در حال ارسال", "—"), ("نیازمند بازبینی", "—"), ("نامشخص", "—")]
        )
        self.pipeline.add(self.pipeline_metrics)
        self.pipeline.add(widgets.divider())
        self.bars = widgets.Bars(84)
        self.pipeline.add(self.bars)
        self.kv_rate = KeyValue("نرخ پردازش", "—")
        self.kv_backlog = KeyValue("عقب‌ماندگی صف", "—")
        self.kv_eta = KeyValue("زمان تقریبی تخلیه", "—")
        for row in (self.kv_rate, self.kv_backlog, self.kv_eta):
            self.pipeline.add(row)
        left.addWidget(self.pipeline, 1)

        self.events = Card("آخرین رویدادها", "از دفتر audit")
        self.events_table = Table(["زمان", "اقدام", "توسط", "هدف"])
        self.events_table.setMinimumHeight(210)
        self.events.add(self.events_table)
        left.addWidget(self.events, 1)

        right = QVBoxLayout()
        right.setSpacing(14)
        self.network = Card("مسیر شبکه")
        self.net_badges = widgets.chip_row([("—", "muted")])
        self.network.add(self.net_badges)
        self.kv_listener = KeyValue("لیسنر", "—", mono=True)
        self.kv_ping = KeyValue("پینگ آخرین تست", "—")
        self.kv_test = KeyValue("آخرین بررسی", "—")
        for row in (self.kv_listener, self.kv_ping, self.kv_test):
            self.network.add(row)
        self.network.add(
            _button("مدیریت شبکه", lambda: self.ctx.navigate and self.ctx.navigate("network"),
                    kind="NavMini")
        )
        right.addWidget(self.network)

        self.assistant = Card("دستیار هوشمند")
        self.ai_badges = widgets.chip_row([("—", "muted")])
        self.assistant.add(self.ai_badges)
        self.kv_model = KeyValue("مدل", "—", mono=True)
        self.kv_usage = KeyValue("مصرف امروز", "—")
        self.kv_blocked = KeyValue("درخواست مسدود", "—")
        for row in (self.kv_model, self.kv_usage, self.kv_blocked):
            self.assistant.add(row)
        self.assistant.add(
            _button("تنظیمات دستیار", lambda: self.ctx.navigate and self.ctx.navigate("ai"),
                    kind="NavMini")
        )
        right.addWidget(self.assistant)

        self.bots_card = Card("ربات‌های زیرمجموعه")
        self.bots_box = QVBoxLayout()
        self.bots_box.setSpacing(6)
        self.bots_card.add_layout(self.bots_box)
        right.addWidget(self.bots_card, 1)

        middle.addLayout(left, 2)
        middle.addLayout(right, 1)
        self.body.addLayout(middle, 1)

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        console = snapshot.get("console") or {}
        status = console.get("status") or {}
        queue = console.get("queue") or {}
        lag = console.get("queue_lag") or {}
        metrics = console.get("metrics") or {}
        customers = console.get("customers") or []
        bots = console.get("sub_bots") or []
        ai = snapshot.get("ai") or {}
        quota = snapshot.get("quota") or {}
        tunnel = console.get("tunnel") or {}

        self.card_pending.set_value(fa_int(queue.get("pending", 0)))
        self.card_active.set_value(fa_int(queue.get("active_jobs", 0)))
        active_customers = sum(
            1 for row in customers if str(row.get("subscription_status")) in {"active", "trial"}
        )
        self.card_customers.set_value(fa_int(len(customers)))
        self.card_customers.caption and self.card_customers.caption.setText(
            f"{fa_int(active_customers)} اشتراک فعال"
        )
        running = sum(1 for row in bots if row.get("running"))
        self.card_bots.set_value(f"{fa_int(running)}/{fa_int(len(bots))}")

        chips = [
            ("توقف سراسری" if status.get("global_stop") else "انتشار فعال",
             "bad" if status.get("global_stop") else "ok"),
            ("حالت آزمایشی" if status.get("mock_mode") else "ارسال واقعی",
             "warn" if status.get("mock_mode") else "info"),
            ("پروکسی تنظیم‌شده" if status.get("proxy_configured") else "بدون پروکسی",
             "info" if status.get("proxy_configured") else "warn"),
        ]
        self._set_chips(self.pipeline_chips, chips)

        self.pipeline_metrics.set_value("در صف", fa_int(queue.get("pending", 0)))
        self.pipeline_metrics.set_value("در حال ارسال", fa_int(queue.get("publishing", 0)))
        self.pipeline_metrics.set_value("نیازمند بازبینی", fa_int(queue.get("needs_manager_review", 0)))
        self.pipeline_metrics.set_value("نامشخص", fa_int(queue.get("unknown_result", 0)))

        ordered = sorted(
            _int_metrics(metrics),
            key=lambda item: item[1],
            reverse=True,
        )[:8]
        self.bars.set_values([value for _key, value in ordered])
        self.kv_rate.set_value(f"{fa_int(lag.get('rate_per_min', 0))} در دقیقه")
        self.kv_backlog.set_value(f"{fa_int(lag.get('backlog', 0))} پیام")
        eta = lag.get("eta_seconds")
        self.kv_eta.set_value(
            "—" if not eta else f"{fa_int(int(eta) // 60)} دقیقه"
        )

        audit = console.get("audit") or []
        self.events_table.set_rows(
            [
                (
                    since(row.get("created_at")),
                    truncate(row.get("action"), 34),
                    truncate(row.get("actor"), 22),
                    truncate(row.get("target"), 24),
                )
                for row in audit[:9]
            ]
        )

        net_chips = [
            ("تونل متصل" if tunnel.get("running") else "تونل قطع",
             "ok" if tunnel.get("running") else "bad"),
            ("SOCKS5 آماده" if tunnel.get("socks_ready") else "SOCKS5 خاموش",
             "ok" if tunnel.get("socks_ready") else "warn"),
            ("تلگرام سالم" if tunnel.get("telegram_ready") else "تلگرام نامطمئن",
             "ok" if tunnel.get("telegram_ready") else "warn"),
        ]
        self._set_chips(self.net_badges, net_chips)
        self.kv_listener.set_value(str(tunnel.get("listener") or "—"))
        ping = tunnel.get("ping_ms") or tunnel.get("last_test_ms")
        self.kv_ping.set_value(f"{fa_int(ping)} ms" if ping else "—")
        self.kv_test.set_value(
            ("موفق · " if tunnel.get("last_test_ok") else "ناموفق · ")
            + since(tunnel.get("last_test_at"))
            if tunnel.get("last_test_at") else "—"
        )

        ai_chips = [
            ("دستیار فعال" if ai.get("enabled") else "دستیار خاموش",
             "ok" if ai.get("enabled") else "bad"),
            ("کلید ثبت‌شده" if ai.get("api_key_present") else "بدون کلید",
             "ok" if ai.get("api_key_present") else "warn"),
            ("از تونل محلی" if ai.get("proxy_active") else "اتصال مستقیم",
             "info" if ai.get("proxy_active") else "muted"),
        ]
        self._set_chips(self.ai_badges, ai_chips)
        self.kv_model.set_value(str(ai.get("model_name") or "—"))
        self.kv_usage.set_value(
            f"{fa_int(quota.get('requests', 0))} پاسخ · {fa_int(quota.get('tokens', 0))} توکن"
        )
        self.kv_blocked.set_value(fa_int(quota.get("blocked", 0)))

        while self.bots_box.count():
            child = self.bots_box.takeAt(0)
            if child.widget() is not None:
                child.widget().deleteLater()
        if not bots:
            self.bots_box.addWidget(
                widgets.label("هنوز زیررباتی ساخته نشده است.", "Muted")
            )
        for row in bots[:5]:
            line = QWidget()
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 2, 0, 2)
            layout.setSpacing(8)
            dot = QLabel("●")
            dot.setStyleSheet(
                f"color: {theme.SUCCESS if row.get('running') else theme.DANGER}; font-size: 12px;"
            )
            name = widgets.label(
                ("@" + row["username"]) if row.get("username") else f"ربات {row.get('account_id')}",
                "H3",
            )
            layout.addWidget(dot)
            layout.addWidget(name, 1)
            layout.addWidget(
                widgets.badge(
                    "🤖 پاسخ هوشمند" if row.get("ai_enabled") else "منوی معمولی",
                    "info" if row.get("ai_enabled") else "muted",
                )
            )
            self.bots_box.addWidget(line)

    @staticmethod
    def _set_chips(holder: QWidget, chips: Sequence[tuple[str, str]]) -> None:
        layout = holder.layout()
        if layout is None:
            return
        while layout.count():
            child = layout.takeAt(0)
            if child.widget() is not None:
                child.widget().deleteLater()
        for text, kind in chips:
            layout.addWidget(widgets.badge(text, kind))
        layout.addStretch(1)


# ------------------------------------------------------------------------ bots
class SubBotsPage(BasePage):
    title = "ربات‌ها"
    subtitle = "زیرربات‌های مشتری، مدیر و سوییچ دستیار هوشمند هر ربات"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        self._selected: int | None = None

        actions = Card("زیرربات‌های مشتری", "پاسخ‌گویی، دستیار هوشمند و همگام‌سازی متن رسمی")
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.btn_toggle = _button("توقف/شروع پاسخ‌گویی", self._toggle_enabled, kind="NavMini")
        self.btn_ai = _button("سوییچ دستیار هوشمند", self._toggle_ai, kind="PrimaryButton")
        self.btn_sync = _button("همگام‌سازی متن رسمی", self._sync_branding, kind="NavMini")
        self.btn_profile = _button("اعمال نام و عکس پروفایل", self._apply_profile, kind="NavMini")
        for button in (self.btn_toggle, self.btn_ai, self.btn_sync, self.btn_profile):
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        self.selection_hint = widgets.label("برای عملیات، یک ردیف را انتخاب کنید.", "MutedSmall")
        toolbar.addWidget(self.selection_hint)
        actions.add_layout(toolbar)

        self.table = Table(
            ["ربات", "پاسخ‌گویی", "دستیار", "منو/دکمه", "پاسخ‌ها", "آخرین نظرسنجی", "خطا"]
        )
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.setMinimumHeight(220)
        actions.add(self.table)
        self.body.addWidget(actions, 1)

        managers = Card("ربات‌های مدیر", "ربات اصلی و بازوهای عملیاتی")
        self.manager_table = Table(["ربات", "نام", "وضعیت", "توکن", "destinations"])
        self.manager_table.setMinimumHeight(150)
        managers.add(self.manager_table)
        self.body.addWidget(managers, 0)

    def _on_select(self) -> None:
        self._selected = self.table.selected_id(0)
        if self._selected is not None:
            self.selection_hint.setText(f"انتخاب‌شده: ربات {fa_int(self._selected)}")

    def _account_id(self) -> int | None:
        return self._selected or self.table.selected_id(0)

    def _toggle_enabled(self) -> None:
        account_id = self._account_id()
        if account_id is None:
            self.ctx.notify.emit("ربات‌ها", "اول یک ربات را انتخاب کنید.", "warn")
            return
        rows = {int(row["account_id"]): row for row in self.ctx.console.get("sub_bots") or []}
        current = bool((rows.get(account_id) or {}).get("enabled"))
        self.ctx.run_action(
            "پاسخ‌گویی ربات",
            lambda: self.ctx.app.sub_bots.set_enabled(account_id, not current),
        )

    def _toggle_ai(self) -> None:
        account_id = self._account_id()
        if account_id is None:
            self.ctx.notify.emit("ربات‌ها", "اول یک ربات را انتخاب کنید.", "warn")
            return
        rows = {int(row["account_id"]): row for row in self.ctx.console.get("sub_bots") or []}
        current = bool((rows.get(account_id) or {}).get("ai_enabled"))
        self.ctx.run_action(
            "دستیار هوشمند ربات",
            lambda: self.ctx.app.sub_bots.set_ai_enabled(account_id, not current),
        )

    def _sync_branding(self) -> None:
        self.ctx.run_action(
            "همگام‌سازی متن رسمی", lambda: self.ctx.app.sub_bots.sync_branding()
        )

    def _apply_profile(self) -> None:
        """Name, bio, about and the picture, pushed to every sub-bot.

        The profile lives in the config, but Telegram only wears it after this
        call; without a button it never ran, which looked like the pictures
        were ignored.
        """
        self.ctx.run_action(
            "اعمال پروفایل ربات‌ها", lambda: self.ctx.app.sub_bots.apply_profile()
        )

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        bots = snapshot.get("console", {}).get("sub_bots") or []
        rows = []
        for row in bots:
            cell = widgets.badge(
                "🤖 روشن" if row.get("ai_enabled") else "منوی معمولی",
                "info" if row.get("ai_enabled") else "muted",
            )
            rows.append(
                (
                    fa_int(row.get("account_id")),
                    ("@" + row["username"]) if row.get("username") else (row.get("label") or "—"),
                    "دریافت فعال" if row.get("running") else ("فعال" if row.get("enabled") else "خاموش"),
                    cell,
                    f"{fa_int(row.get('menu_count'))} / {fa_int(row.get('button_count'))}",
                    fa_int(row.get("replies")),
                    since(row.get("last_poll_at")),
                    truncate(row.get("last_error") or "—", 46),
                )
            )
        self.table.set_rows([(r[0], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows])

        managers = snapshot.get("console", {}).get("bots") or []
        self.manager_table.set_rows(
            [
                (
                    fa_int(row.get("id")),
                    truncate(row.get("label") or row.get("username") or "—", 28),
                    "روشن" if row.get("enabled") else "خاموش",
                    "ثبت‌شده" if row.get("has_token") else "ندارد",
                    fa_int(row.get("destinations")),
                )
                for row in managers
            ]
        )


# -------------------------------------------------------------------------- ai
class AiPage(BasePage):
    title = "دستیار هوشمند"
    subtitle = "تنظیمات اتصال، سقف مصرف و راهنمای سیستم دستیار پشتیبانی"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        self._ai: dict[str, Any] = {}

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.stat_state = StatCard("وضعیت", "—", "دستیار پشتیبانی", theme.PRIMARY, "sparkles")
        self.stat_requests = StatCard("درخواست امروز", "—", "پاسخ به مشتری", theme.ACCENT, "activity")
        self.stat_tokens = StatCard("توکن امروز", "—", "مصرف API", theme.WARNING, "chart")
        self.stat_blocked = StatCard("مسدودشده", "—", "بعد از سقف", theme.DANGER, "shield")
        for card in (self.stat_state, self.stat_requests, self.stat_tokens, self.stat_blocked):
            stats.addWidget(card, 1)
        self.body.addLayout(stats)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setObjectName("StudioHint")
        self.hint.setVisible(False)
        self.body.addWidget(self.hint)

        columns = QHBoxLayout()
        columns.setSpacing(14)

        settings_card = Card("تنظیمات اتصال", "کلید API هرگز در این صفحه نمایش داده نمی‌شود")
        self.kv_enabled = KeyValue("وضعیت", "—")
        self.kv_key = KeyValue("کلید API", "—")
        self.kv_model = KeyValue("مدل", "—", mono=True)
        self.kv_base = KeyValue("Base URL", "—", mono=True)
        self.kv_route = KeyValue("مسیر شبکه", "—", mono=True)
        self.kv_limits = KeyValue("سقف روزانه", "—")
        for row in (
            self.kv_enabled, self.kv_key, self.kv_model,
            self.kv_base, self.kv_route, self.kv_limits,
        ):
            settings_card.add(row)
        settings_card.add(widgets.divider())

        # The three owner-facing fields: any OpenAI-compatible endpoint works.
        self.field_base = QLineEdit()
        self.field_base.setPlaceholderText("https://api.openai.com/v1")
        self.field_key = QLineEdit()
        self.field_key.setEchoMode(QLineEdit.Password)
        self.field_key.setPlaceholderText("برای تغییر کلید، مقدار تازه را وارد کنید")
        self.field_model = QLineEdit()
        self.field_model.setPlaceholderText("gpt-4o-mini")
        for title, field in (
            ("Base URL", self.field_base),
            ("API Key (رمزنگاری‌شده ذخیره می‌شود)", self.field_key),
            ("نام مدل", self.field_model),
        ):
            settings_card.add(widgets.label(title, "MutedSmall"))
            settings_card.add(field)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.btn_toggle = _button("تغییر وضعیت", self._toggle, kind="PrimaryButton")
        buttons.addWidget(self.btn_toggle)
        buttons.addWidget(_button("ذخیره تنظیمات", self._save_settings, kind="SuccessButton"))
        buttons.addWidget(_button("تست اتصال هوش مصنوعی", self.ctx.test_ai, kind="NavMini"))
        buttons.addStretch(1)
        settings_card.add_layout(buttons)

        prompt_card = Card("راهنمای سیستم", "پرامپت پایه‌ای که به هر سؤال مشتری اضافه می‌شود")
        self.prompt = QPlainTextEdit()
        self.prompt.setReadOnly(False)
        self.prompt.setMinimumHeight(230)
        self.prompt.setPlaceholderText("راهنمای سیستم را اینجا ویرایش کنید…")
        self.prompt.setStyleSheet(
            f"background: {theme.SURFACE_ALT}; border: 1px solid {theme.BORDER};"
            "border-radius: 10px; padding: 10px; font-size: 12px;"
        )
        prompt_card.add(self.prompt)
        prompt_actions = QHBoxLayout()
        prompt_actions.setSpacing(8)
        self.btn_save_prompt = _button(
            "ذخیره راهنما", self._save_prompt, kind="PrimaryButton"
        )
        prompt_actions.addWidget(self.btn_save_prompt)
        prompt_actions.addStretch(1)
        prompt_card.add_layout(prompt_actions)

        columns.addWidget(settings_card, 2)
        columns.addWidget(prompt_card, 3)
        self.body.addLayout(columns, 1)

        note = widgets.label(
            "سقف‌ها در پنل تلگرام با دکمه‌های «سقف هر کاربر / هر چت / توکن» تنظیم می‌شوند؛ "
            "۰ یعنی بی‌سقف و شمارنده‌ها هر شب از نو محاسبه می‌شوند.",
            "MutedSmall",
        )
        note.setWordWrap(True)
        self.body.addWidget(note)

    def _toggle(self) -> None:
        enabled = bool(self._ai.get("enabled"))
        self.ctx.run_action(
            "وضعیت دستیار",
            lambda: self.ctx.app.ai_assistant.set_enabled(not enabled),
        )

    def _save_settings(self) -> None:
        base = self.field_base.text().strip()
        model = self.field_model.text().strip()
        key = self.field_key.text().strip()

        def write() -> dict[str, Any]:
            ai = self.ctx.app.ai_assistant
            if key:
                ai.set_api_key(key)
            if base:
                ai.set_base_url(base)
            if model:
                ai.set_model(model)
            return ai.public()

        self.ctx.run_action("تنظیمات هوش مصنوعی", write)
        self.field_key.clear()

    def _save_prompt(self) -> None:
        value = self.prompt.toPlainText().strip()
        self.ctx.run_action(
            "راهنمای سیستم",
            lambda: self.ctx.app.ai_assistant.set_system_prompt(value),
        )

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        ai = snapshot.get("ai") or {}
        quota = snapshot.get("quota") or {}
        self._ai = ai
        enabled = bool(ai.get("enabled"))
        self.stat_state.set_value("فعال" if enabled else "خاموش")
        self.stat_requests.set_value(fa_int(quota.get("requests", 0)))
        self.stat_tokens.set_value(fa_int(quota.get("tokens", 0)))
        self.stat_blocked.set_value(fa_int(quota.get("blocked", 0)))

        self.kv_enabled.set_value("🟢 فعال" if enabled else "🔴 غیرفعال")
        self.kv_key.set_value(
            f"ثبت‌شده ({ai.get('api_key_masked', '••••')})"
            if ai.get("api_key_present") else "ثبت نشده"
        )
        self.kv_model.set_value(str(ai.get("model_name") or "—"))
        self.kv_base.set_value(str(ai.get("base_url") or "—"))
        self.kv_route.set_value(
            f"تونل محلی · {ai.get('proxy_url')}" if ai.get("proxy_active") else "اتصال مستقیم"
        )
        limits = ai.get("limits") or {}
        self.kv_limits.set_value(
            f"کاربر {fa_int(limits.get('user', 0))} · "
            f"چت {fa_int(limits.get('chat', 0))} · "
            f"توکن {fa_int(limits.get('tokens', 0))}"
        )
        if not self.field_base.hasFocus():
            self.field_base.setText(str(ai.get("base_url") or ""))
        if not self.field_model.hasFocus():
            self.field_model.setText(str(ai.get("model_name") or ""))
        self.field_key.setPlaceholderText(
            f"ثبت‌شده ({ai.get('api_key_masked', '••••')}) — برای تغییر وارد کنید"
            if ai.get("api_key_present") else "کلید API ثبت نشده است"
        )
        prompt = str(ai.get("system_prompt") or "")
        # Do not overwrite text while the owner is typing in the editor.
        if not self.prompt.hasFocus() and self.prompt.toPlainText() != prompt:
            self.prompt.setPlainText(prompt)
        self._set_hint(self._guidance(ai, snapshot))

    @staticmethod
    def _guidance(ai: dict[str, Any], snapshot: dict[str, Any]) -> list[str]:
        """Concrete next steps, so a network/TLS failure is never a dead end."""
        tunnel = (snapshot.get("console") or {}).get("tunnel") or {}
        error_text = str(tunnel.get("error") or "").upper()
        notes: list[str] = []
        if not ai.get("enabled"):
            notes.append("دستیار خاموش است؛ برای پاسخ خودکار به مشتریان آن را روشن کنید.")
        if not ai.get("api_key_present"):
            notes.append(
                "کلید API ثبت نشده است؛ با دکمهٔ «ثبت کلید API» آن را وارد کنید "
                "(رمزنگاری‌شده ذخیره می‌شود)."
            )
        if "SSL" in error_text or "UNEXPECTED_EOF" in error_text:
            notes.append(
                "خطای TLS/SSL در مسیر تونل دیده شده (UNEXPECTED_EOF)؛ تونل ناپایدار است. "
                "در صفحهٔ «شبکه و تونل» اتصال را دوباره برقرار کنید و «تست سلامت مسیر» بگیرید."
            )
        elif not tunnel.get("running"):
            notes.append(
                "تونل قطع است؛ بدون لیسنر محلی، درخواست‌های دستیار به‌صورت fail-closed رد می‌شوند. "
                "در صفحهٔ «شبکه و تونل» اتصال را برقرار کنید."
            )
        if ai.get("api_key_present") and not tunnel.get("running") and ai.get("proxy_active"):
            notes.append("دستیار از تونل استفاده می‌کند؛ تا اتصال تونل برقرار نشود پاسخ‌ها ناموفق‌اند.")
        return notes

    def _set_hint(self, notes: list[str]) -> None:
        if not notes:
            self.hint.setVisible(False)
            self.hint.setText("")
            return
        self.hint.setText("\n".join(f"• {note}" for note in notes))
        self.hint.setStyleSheet(
            f"background: {theme.WARNING_BG}; color: {theme.WARNING_TEXT};"
            "border-radius: 10px; padding: 10px 14px; font-size: 12px; font-weight: 700;"
        )
        self.hint.setVisible(True)


# ---------------------------------------------------------------------- healer
class HealerChatPage(BasePage):
    title = "چت عیب‌یاب و تعمیرکار"
    subtitle = "مشکل را فارسی بگو؛ دستیار وضعیت را می‌خواند، علت را می‌گوید و در صورت نیاز خودش تعمیر می‌کند"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        self.history: list[dict[str, str]] = []
        self._pending = ""

        card = Card("گفت‌وگو با دستیار", "بدون ارسال کلید، توکن یا متن کانفیگ")
        self.transcript = QTextBrowser()
        self.transcript.setMinimumHeight(360)
        self.transcript.setOpenExternalLinks(False)
        self.transcript.setStyleSheet(
            f"background: {theme.SURFACE_ALT}; border: 1px solid {theme.BORDER};"
            "border-radius: 10px; padding: 10px; font-size: 12.5px;"
        )
        card.add(self.transcript)

        suggestions = QHBoxLayout()
        suggestions.setSpacing(6)
        for text in (
            "چرا ارسال‌ها متوقف شده؟",
            "خطای تونل/SSL را رفع کن",
            "صف گیرکرده را آزاد کن",
            "بازبینی موارد پارک‌شده",
        ):
            suggestions.addWidget(_button(text, lambda _=False, t=text: self._fill(t),
                                          kind="NavMini"))
        suggestions.addStretch(1)
        card.add_layout(suggestions)

        self.input = QPlainTextEdit()
        self.input.setFixedHeight(86)
        self.input.setPlaceholderText("مشکل را بنویسید یا از پیشنهادهای بالا انتخاب کنید…")
        card.add(self.input)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.send_button = _button("ارسال به دستیار", self._send, kind="PrimaryButton")
        actions.addWidget(self.send_button)
        self.clear_button = _button("پاک کردن گفت‌وگو", self._clear, kind="NavMini")
        actions.addWidget(self.clear_button)
        self.state = widgets.label("آماده", "MutedSmall")
        actions.addWidget(self.state)
        actions.addStretch(1)
        card.add_layout(actions)
        self.body.addWidget(card, 1)

        note = widgets.label(
            "هر اقدام تعمیری به‌صورت خودکار در «دفتر رویدادها» (audit) ثبت می‌شود؛ "
            "پاک‌سازی داده فقط با درخواست صریح شما و به‌صورت apply اجرا می‌شود.",
            "MutedSmall",
        )
        note.setWordWrap(True)
        self.body.addWidget(note)

        self.ctx.chat_ready.connect(self._on_reply)
        self._render()

    # ------------------------------------------------------------------ chat
    def _fill(self, text: str) -> None:
        self.input.setPlainText(text)
        self.input.setFocus()

    def _send(self) -> None:
        text = self.input.toPlainText().strip()
        if not text:
            return
        self._pending = text
        self.history.append({"role": "user", "content": text})
        self.input.clear()
        self.send_button.setEnabled(False)
        self.state.setText("در حال خواندن وضعیت و تحلیل…")
        self._render()
        self.ctx.ask_healer(text, self.history[:-1])

    def _clear(self) -> None:
        self.history.clear()
        self._pending = ""
        self.state.setText("آماده")
        self._render()

    def _on_reply(self, reply: dict[str, Any]) -> None:
        answer = str(reply.get("answer") or "")
        actions = reply.get("actions") or []
        self.history.append({"role": "assistant", "content": answer})
        self._pending = ""
        self.send_button.setEnabled(True)
        self.state.setText("آماده" if reply.get("ok") else "نیازمند بررسی")
        self._actions = actions
        self._render(actions)
        self.ctx.refresh()

    # --------------------------------------------------------------- render
    def _render(self, actions: Sequence[dict[str, Any]] = ()) -> None:
        rows: list[str] = []
        for item in self.history:
            role = item.get("role")
            body = html.escape(str(item.get("content") or "")).replace("\n", "<br>")
            if role == "user":
                rows.append(
                    f'<div style="margin:8px 0;padding:9px 12px;border-radius:10px;'
                    f'background:{theme.PRIMARY_LIGHT};color:{theme.PRIMARY};">'
                    f'<b>شما:</b><br>{body}</div>'
                )
            else:
                rows.append(
                    f'<div style="margin:8px 0;padding:9px 12px;border-radius:10px;'
                    f'background:{theme.SURFACE};border:1px solid {theme.BORDER};">'
                    f'<b>دستیار:</b><br>{body}</div>'
                )
        for action in actions:
            color = theme.SUCCESS_TEXT if action.get("ok") else theme.DANGER_TEXT
            rows.append(
                f'<div style="margin:4px 0;padding:6px 10px;border-radius:8px;'
                f'background:{theme.SURFACE_ALT};color:{color};font-size:11.5px;">'
                f'⚙ {html.escape(str(action.get("summary") or ""))}</div>'
            )
        if self._pending:
            rows.append(
                f'<div style="color:{theme.MUTED};margin:6px 0;">در حال تحلیل…</div>'
            )
        if not rows:
            rows.append(
                f'<div style="color:{theme.MUTED};">مشکل را بنویسید؛ مثلاً «چرا ارسال‌ها '
                "متوقف شده؟» یا «خطای تونل را برطرف کن».</div>"
            )
        self.transcript.setHtml("".join(rows))


# --------------------------------------------------------------------- network
class NetworkPage(BasePage):
    title = "شبکه و تونل"
    subtitle = "لیسنر محلی، پروفایل‌های تونل و سلامت مسیر تلگرام"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        card = Card("مسیر شبکه")
        self.badges = widgets.chip_row([("—", "muted")])
        card.add(self.badges)
        self.kv_kind = KeyValue("نوع تونل", "—")
        self.kv_listener = KeyValue("لیسنر", "—", mono=True)
        self.kv_pid = KeyValue("PID هسته", "—")
        self.kv_ping = KeyValue("پینگ", "—")
        self.kv_test = KeyValue("آخرین تست", "—")
        self.kv_guidance = KeyValue("راهنما", "—")
        for row in (
            self.kv_kind, self.kv_listener, self.kv_pid,
            self.kv_ping, self.kv_test, self.kv_guidance,
        ):
            card.add(row)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(_button("اتصال تونل", self._connect, kind="PrimaryButton"))
        buttons.addWidget(_button("قطع اتصال", self._disconnect, kind="DangerButton"))
        buttons.addWidget(_button("تست سلامت مسیر", self._probe, kind="NavMini"))
        buttons.addWidget(
            _button("افزودن کانفیگ (vless/vmess)", self._import_config, kind="NavMini")
        )
        buttons.addStretch(1)
        card.add_layout(buttons)
        self.body.addWidget(card)

        profiles = Card("پروفایل‌های تونل", "کانفیگ‌های ثبت‌شده و پینگ آخرین اتصال")
        self.table = Table(
            ["#", "نام", "پروتکل", "سرور", "پورت", "فعال", "وضعیت", "پینگ", "اقدام"]
        )
        self.table.setMinimumHeight(220)
        profiles.add(self.table)
        self.body.addWidget(profiles, 1)

    def _connect(self) -> None:
        self.ctx.run_action(
            "اتصال تونل", lambda: self.ctx.app.tunnel_profiles.connect_active()
        )

    def _disconnect(self) -> None:
        self.ctx.run_action("قطع تونل", lambda: self.ctx.app.tunnel_profiles.disconnect())

    def _import_config(self) -> None:
        text = _ask_multiline(
            self,
            "افزودن کانفیگ تونل",
            "متن کامل کانفیگ را بچسبانید (vless:// یا vmess:// یا trojan://…):",
        )
        if not text:
            return

        def work() -> dict[str, Any]:
            imported = self.ctx.app.tunnel_profiles.import_many(text, actor="studio")
            result = self.ctx.app.tunnel_profiles.connect_active()
            return {"imported": imported, "connect": result}

        self.ctx.run_action("افزودن کانفیگ تونل", work)

    def _probe(self) -> None:
        self.ctx.run_action(
            "تست مسیر", lambda: self.ctx.app.tunnel.status(True)
        )

    def _select_and_connect(self, profile_id: int) -> None:
        """Make one saved profile active and start its core, from its own row."""

        def work() -> dict[str, Any]:
            selected = self.ctx.app.tunnel_profiles.select_active(
                profile_id, actor="studio"
            )
            connected = self.ctx.app.tunnel_profiles.connect_active(actor="studio")
            return {"profile": selected.get("name"), "connect": connected}

        self.ctx.run_action("انتخاب و اتصال تونل", work)

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        console = snapshot.get("console") or {}
        tunnel = console.get("tunnel") or {}
        chips = [
            ("متصل" if tunnel.get("running") else "قطع", "ok" if tunnel.get("running") else "bad"),
            ("SOCKS5" if tunnel.get("socks_ready") else "SOCKS5 خاموش",
             "ok" if tunnel.get("socks_ready") else "muted"),
            ("HTTP" if tunnel.get("http_ready") else "HTTP خاموش",
             "ok" if tunnel.get("http_ready") else "muted"),
            ("fail-closed" if tunnel.get("fail_closed") else "fail-open",
             "warn" if tunnel.get("fail_closed") else "muted"),
        ]
        layout = self.badges.layout()
        while layout.count():
            child = layout.takeAt(0)
            if child.widget() is not None:
                child.widget().deleteLater()
        for text, kind in chips:
            layout.addWidget(widgets.badge(text, kind))
        layout.addStretch(1)

        self.kv_kind.set_value(str(tunnel.get("kind") or "—"))
        self.kv_listener.set_value(str(tunnel.get("listener") or "—"))
        self.kv_pid.set_value(fa_int(tunnel.get("pid") or 0))
        ping = tunnel.get("ping_ms") or tunnel.get("last_test_ms")
        self.kv_ping.set_value(f"{fa_int(ping)} ms" if ping else "—")
        self.kv_test.set_value(
            ("موفق · " if tunnel.get("last_test_ok") else "ناموفق · ")
            + since(tunnel.get("last_test_at"))
            if tunnel.get("last_test_at") else "—"
        )
        guidance = tunnel.get("guidance") or []
        self.kv_guidance.set_value(
            truncate("؛ ".join(str(item) for item in guidance), 90) if guidance
            else str(tunnel.get("error") or "—")
        )

        rows = []
        for row in (console.get("tunnels") or []):
            profile_id = int(row.get("id") or 0)
            action = _button(
                "انتخاب و اتصال",
                lambda _checked=False, pid=profile_id: self._select_and_connect(pid),
                kind="NavMini",
            )
            rows.append(
                (
                    fa_int(profile_id),
                    truncate(row.get("name") or "—", 28),
                    str(row.get("protocol") or "—"),
                    str(row.get("server_host") or "—"),
                    fa_int(row.get("server_port") or 0),
                    "بله" if row.get("is_active") else "—",
                    tunnel_status_fa(row.get("last_status")),
                    f"{fa_int(row.get('last_ping_ms'))} ms" if row.get("last_ping_ms") else "—",
                    action,
                )
            )
        self.table.set_rows(rows)


# ------------------------------------------------------------------- customers
class CustomersPage(BasePage):
    title = "مشتریان و تعرفه"
    subtitle = "اشتراک‌ها، اعتبار و پلن‌های فروش"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        customers = Card("مشتریان", "وضعیت اشتراک، اعتبار و سهمیهٔ روزانه")
        self.table = Table(
            ["#", "نام", "پلن", "وضعیت", "اعتبار", "سهمیهٔ باقی‌مانده", "ارسال کل"]
        )
        self.table.setMinimumHeight(240)
        customers.add(self.table)
        self.body.addWidget(customers, 1)

        plans = Card("پلن‌ها", "قیمت، مدت و محدودیت هر پلن")
        self.plans_table = Table(["کد", "نام", "قیمت", "مدت", "گروه", "سهمیه"])
        self.plans_table.setMinimumHeight(170)
        plans.add(self.plans_table)
        self.body.addWidget(plans, 0)

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        console = snapshot.get("console") or {}
        self.table.set_rows(
            [
                (
                    fa_int(row.get("customer_id")),
                    truncate(customer_label(row) or "—", 30),
                    str(row.get("plan_name") or row.get("plan_code") or "بدون پلن"),
                    str(row.get("subscription_status_fa") or row.get("subscription_status") or "—"),
                    fa_int(row.get("credit_balance")),
                    fa_int(row.get("remaining_daily_quota")),
                    fa_int(row.get("total_sent_count")),
                )
                for row in (console.get("customers") or [])
            ]
        )
        self.plans_table.set_rows(
            [
                (
                    str(row.get("code") or "—"),
                    truncate(row.get("name") or "—", 24),
                    fa_money(row.get("price_toman")),
                    f"{fa_int(row.get('duration_days'))} روز",
                    "بدون سقف" if not row.get("group_limit") else fa_int(row.get("group_limit")),
                    fa_int(row.get("daily_quota")),
                )
                for row in (console.get("plans") or [])
            ]
        )


# ------------------------------------------------------------------------ logs
class LogsPage(BasePage):
    title = "رویدادها و متریک‌ها"
    subtitle = "دفتر audit و شمارنده‌های ۲۴ ساعت گذشته"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        metrics_card = Card("متریک‌ها", "۲۴ ساعت گذشته")
        self.metrics = widgets.MetricStrip([("—", "—")])
        metrics_card.add(self.metrics)
        self.body.addWidget(metrics_card)

        audit_card = Card("دفتر رویدادها", "۱۰۰ رویداد آخر")
        self.table = Table(["زمان", "اقدام", "توسط", "هدف", "جزئیات"])
        self.table.setMinimumHeight(320)
        audit_card.add(self.table)
        self.body.addWidget(audit_card, 1)

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        console = snapshot.get("console") or {}
        top = sorted(
            _int_metrics(console.get("metrics") or {}),
            key=lambda item: item[1],
            reverse=True,
        )[:6]

        layout = self.metrics.layout()
        while layout.count():
            child = layout.takeAt(0)
            if child.widget() is not None:
                child.widget().deleteLater()
            elif child.layout() is not None:
                while child.layout().count():
                    inner = child.layout().takeAt(0)
                    if inner.widget() is not None:
                        inner.widget().deleteLater()
        for key, value in top:
            block = QVBoxLayout()
            block.setSpacing(0)
            value_label = QLabel(fa_int(value))
            value_label.setStyleSheet("font-size: 17px; font-weight: 800;")
            block.addWidget(value_label)
            block.addWidget(widgets.label(_metric_label(key), "MutedSmall"))
            layout.addLayout(block)
        layout.addStretch(1)

        self.table.set_rows(
            [
                (
                    timestamp(row.get("created_at")),
                    truncate(row.get("action"), 40),
                    truncate(row.get("actor"), 20),
                    truncate(row.get("target"), 26),
                    truncate(row.get("detail"), 60),
                )
                for row in (console.get("audit") or [])
            ]
        )


_METRIC_FA = {
    "message_ingested": "پیام دریافتی",
    "job_enqueued": "کار ایجادشده",
    "delivery_enqueued": "تحویل در صف",
    "delivery_attempts": "تلاش تحویل",
    "delivery_published": "تحویل موفق",
    "scheduler_processed": "پردازش زمان‌بند",
    "bot_updates_received": "آپدیت ربات",
    "bot_poll_failures": "خطای polling",
    "bot_channel_posts_received": "پست کانال",
    "bot_channel_posts_enqueued": "پست در صف",
    "backup_created": "بکاپ",
}


def _metric_label(key: str) -> str:
    return _METRIC_FA.get(key, key)


# -------------------------------------------------------------------- settings
SECTION_KEYS: tuple[tuple[str, str], ...] = (
    ("overview", "داشبورد"),
    ("customers", "مشتریان و تعرفه"),
    ("bots", "ربات‌ها"),
    ("ai", "دستیار هوشمند"),
    ("healer", "چت عیب‌یاب"),
    ("network", "شبکه و تونل"),
    ("logs", "رویدادها"),
    ("settings", "تنظیمات"),
)


class SettingsPage(BasePage):
    title = "تنظیمات و درباره"
    subtitle = "برندینگ، مسیرهای نصب و نسخه"

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__(ctx)
        info = Card("اطلاعات نصب")
        self.kv_version = KeyValue("نسخه", "—")
        self.kv_root = KeyValue("پوشهٔ نصب", "—", mono=True)
        self.kv_db = KeyValue("دیتابیس", "—", mono=True)
        self.kv_config = KeyValue("تنظیمات", "—", mono=True)
        self.kv_schema = KeyValue("نسخهٔ schema", "—")
        for row in (self.kv_version, self.kv_root, self.kv_db, self.kv_config, self.kv_schema):
            info.add(row)
        self.body.addWidget(info)

        about = Card("درباره", "MPP Studio — اپ مستقل مرکز فرمان")
        about.add(
            widgets.label(
                "این اپ همان دیتابیس و تنظیمات نسخهٔ نصبی MultiPlatformPublisher را می‌خواند؛ "
                "هیچ داده‌ای را جای دیگری نمی‌نویسد و کلیدها را نمایش نمی‌دهد.",
                "Muted", wrap=True,
            )
        )
        self.body.addWidget(about)

        # ---------------------------------------------------------- branding
        self.brand_card = Card(
            "برندینگ و شخصی‌سازی",
            "هر متنی که در برنامه دیده می‌شود از همین‌جا قابل تغییر است",
        )
        self.brand_fields: dict[str, QLineEdit] = {}
        for key, label, hint in (
            ("app_title", "عنوان پنجره", "مثلاً: مرکز فرمان شبکهٔ من"),
            ("brand_name", "نام برند", "در نوار کنار و عنوان اپ دیده می‌شود"),
            ("brand_tagline", "شعار کوتاه", "یک خط زیر نام برند"),
            ("support_contact", "راه ارتباط با پشتیبانی", "@username یا شماره تماس"),
            ("logo_path", "مسیر فایل لوگو", "مثلاً C:/brand/logo.png"),
        ):
            field = QLineEdit()
            field.setPlaceholderText(hint)
            self.brand_fields[key] = field
            self.brand_card.add(widgets.label(label, "MutedSmall"))
            self.brand_card.add(field)

        self.welcome_text = QPlainTextEdit()
        self.welcome_text.setMinimumHeight(80)
        self.welcome_text.setPlaceholderText("متن خوش‌آمد کاربر جدید…")
        self.brand_card.add(widgets.label("متن خوش‌آمد", "MutedSmall"))
        self.brand_card.add(self.welcome_text)

        self.brand_card.add(widgets.divider())
        self.brand_card.add(
            widgets.label(
                "نام بخش‌ها در نوار کنار؛ خالی بگذارید تا نام پیش‌فرض بماند.",
                "MutedSmall",
            )
        )
        self.section_fields: dict[str, QLineEdit] = {}
        for key, default_label in SECTION_KEYS:
            field = QLineEdit()
            field.setPlaceholderText(default_label)
            self.section_fields[key] = field
            self.brand_card.add(widgets.label(default_label, "MutedSmall"))
            self.brand_card.add(field)

        brand_actions = QHBoxLayout()
        brand_actions.setSpacing(8)
        self.btn_save_brand = _button(
            "ذخیرهٔ برندینگ", self._save_branding, kind="PrimaryButton"
        )
        brand_actions.addWidget(self.btn_save_brand)
        brand_actions.addWidget(
            _button("بازگردانی پیش‌فرض", self._reset_branding, kind="NavMini")
        )
        brand_actions.addStretch(1)
        self.brand_card.add_layout(brand_actions)
        self.body.addWidget(self.brand_card)

        # ---------------------------------------------- one-time Telegram app pair
        self.cred_card = Card(
            "شناسهٔ اپلیکیشن تلگرام (یک‌بار برای همیشه)",
            "ورود هر مشتری فقط با شماره و کد انجام می‌شود؛ این جفت یک تنظیمِ مالک است",
        )
        self.cred_card.add(
            widgets.label(
                "جفت api_id / api_hash را یک‌بار از my.telegram.org → API development "
                "tools بگیر و همین‌جا ذخیره کن. هش رمزنگاری‌شده ذخیره می‌شود و هیچ‌جا "
                "نمایش داده نمی‌شود.",
                "MutedSmall",
            )
        )
        self.cred_api_id = QLineEdit()
        self.cred_api_id.setPlaceholderText("مثلاً 12345678")
        self.cred_api_hash = QLineEdit()
        self.cred_api_hash.setEchoMode(QLineEdit.Password)
        self.cred_api_hash.setPlaceholderText("api_hash (۳۲ نویسه)")
        for title, field in (
            ("api_id", self.cred_api_id),
            ("api_hash", self.cred_api_hash),
        ):
            self.cred_card.add(widgets.label(title, "MutedSmall"))
            self.cred_card.add(field)
        cred_actions = QHBoxLayout()
        cred_actions.setSpacing(8)
        cred_actions.addWidget(
            _button("ذخیرهٔ جفت اپلیکیشن", self._save_app_pair, kind="SuccessButton")
        )
        cred_actions.addStretch(1)
        self.cred_card.add_layout(cred_actions)
        self.kv_app_pair = KeyValue("وضعیت", "—")
        self.cred_card.add(self.kv_app_pair)
        self.body.addWidget(self.cred_card)

        self.body.addStretch(1)

    def _save_app_pair(self) -> None:
        raw_id = self.cred_api_id.text().strip()
        api_hash = self.cred_api_hash.text().strip()

        def write() -> dict[str, Any]:
            if not raw_id and not api_hash:
                # Nothing typed: just re-adopt whatever pair is already stored.
                self.ctx.app.apply_stored_api_pair()
                return {"ok": True}
            try:
                api_id = int(raw_id)
            except ValueError:
                raise ValueError("api_id باید عدد باشد.") from None
            if api_id <= 0 or len(api_hash) < 16:
                raise ValueError("api_id و api_hash لازم است (هش دست‌کم ۱۶ نویسه).")
            credentials = self.ctx.app.api_credentials
            rows = [row for row in credentials.list_credentials() if row.get("enabled")]
            if rows:
                credentials.update(int(rows[0]["id"]), api_id=api_id, api_hash=api_hash)
            else:
                credentials.add("app", api_id, api_hash)
            self.ctx.app.apply_stored_api_pair()
            return {"ok": True}

        self.ctx.run_action("جفت اپلیکیشن تلگرام", write)
        self.cred_api_hash.clear()

    # ------------------------------------------------------------- branding IO
    def _branding_payload(self) -> dict[str, Any]:
        payload = {
            key: field.text().strip()
            for key, field in self.brand_fields.items()
        }
        payload["welcome_text"] = self.welcome_text.toPlainText().strip()
        payload["section_labels"] = {
            key: field.text().strip()
            for key, field in self.section_fields.items()
            if field.text().strip()
        }
        return payload

    def _save_branding(self) -> None:
        from .. import ui_preferences

        payload = self._branding_payload()

        def write() -> dict[str, Any]:
            current = ui_preferences.load(self.ctx.app.db)
            current.update(payload)
            return ui_preferences.save(self.ctx.app.db, current)

        self.ctx.run_action("برندینگ", write)

    def _reset_branding(self) -> None:
        from .. import ui_preferences

        def write() -> dict[str, Any]:
            current = ui_preferences.load(self.ctx.app.db)
            current.update(
                {
                    "app_title": ui_preferences.DEFAULT_PREFERENCES["app_title"],
                    "brand_name": ui_preferences.DEFAULT_PREFERENCES["brand_name"],
                    "brand_tagline": "",
                    "support_contact": "",
                    "logo_path": "",
                    "welcome_text": "",
                    "section_labels": {},
                }
            )
            return ui_preferences.save(self.ctx.app.db, current)

        self.ctx.run_action("برندینگ", write)

    def apply(self, snapshot: dict[str, Any]) -> None:
        super().apply(snapshot)
        console = snapshot.get("console") or {}
        from .. import __version__
        from ..database.migrations import SCHEMA_VERSION

        self.kv_version.set_value(__version__)
        config = getattr(self.ctx.app, "config", None)
        root = getattr(config, "root", None) or getattr(self.ctx.app, "root", None)
        self.kv_root.set_value(str(root or "—"))
        db = getattr(self.ctx.app, "db", None)
        db_path = getattr(db, "path", None)
        if not db_path and db is not None:
            url = str(getattr(db, "url", "") or "")
            db_path = url[len("sqlite:///"):] if url.startswith("sqlite:///") else url
        self.kv_db.set_value(str(db_path or "—"))
        config_path = None
        if root:
            candidate = root / "config" / "settings.toml"
            config_path = candidate if candidate.exists() else None
        self.kv_config.set_value(str(config_path or getattr(config, "path", None) or "—"))
        panels = (console.get("status") or {}).get("panels") or {}
        schema = panels.get("schema") if isinstance(panels, dict) else None
        self.kv_schema.set_value(str(schema or SCHEMA_VERSION))

        prefs = console.get("preferences") or {}
        for key, field in self.brand_fields.items():
            if not field.hasFocus():
                field.setText(str(prefs.get(key) or ""))
        if not self.welcome_text.hasFocus():
            self.welcome_text.setPlainText(str(prefs.get("welcome_text") or ""))
        labels = prefs.get("section_labels") or {}
        for key, field in self.section_fields.items():
            if not field.hasFocus():
                field.setText(str(labels.get(key) or ""))

        telegram = getattr(getattr(self.ctx.app, "config", None), "telegram", None)
        ready = bool(getattr(telegram, "api_id", 0) and getattr(telegram, "api_hash", ""))
        self.kv_app_pair.set_value(
            "✅ ثبت شده — ورود مشتری فقط با شماره و کد"
            if ready else "⛔ ثبت نشده — ورود اکانت کار نمی‌کند"
        )


# ------------------------------------------------------------------------ misc
class _MultilineDialog(QDialog):
    def __init__(self, parent: QWidget, title: str, prompt: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setMinimumSize(560, 320)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)
        layout.addWidget(widgets.label(prompt, "Muted", wrap=True))
        self.editor = QPlainTextEdit()
        self.editor.setMinimumHeight(180)
        self.editor.setPlaceholderText("vless://…")
        layout.addWidget(self.editor)
        buttons = QDialogButtonBox()
        ok = buttons.addButton("افزودن و اتصال", QDialogButtonBox.AcceptRole)
        ok.setObjectName("PrimaryButton")
        buttons.addButton("انصراف", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def value(self) -> str:
        return self.editor.toPlainText().strip()


def _ask_multiline(parent: QWidget, title: str, prompt: str) -> str:
    dialog = _MultilineDialog(parent, title, prompt)
    if dialog.exec() == QDialog.Accepted:
        return dialog.value()
    return ""


class _TextDialog(QDialog):
    def __init__(self, parent: QWidget, title: str, prompt: str,
                 value: str = "", *, password: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(widgets.label(prompt, "Muted", wrap=True))
        self.field = QLineEdit(value)
        if password:
            self.field.setEchoMode(QLineEdit.Password)
        layout.addWidget(self.field)
        buttons = QDialogButtonBox()
        ok = buttons.addButton("ثبت", QDialogButtonBox.AcceptRole)
        ok.setObjectName("PrimaryButton")
        buttons.addButton("انصراف", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.field.setFocus()

    def value(self) -> str:
        return self.field.text().strip()


def _ask_text(parent: QWidget, title: str, prompt: str, value: str = "",
              *, password: bool = False) -> str:
    dialog = _TextDialog(parent, title, prompt, value, password=password)
    if dialog.exec() == QDialog.Accepted:
        return dialog.value()
    return ""


def open_folder(path: str) -> None:
    if path:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
