"""Headless (offscreen) tests for the standalone Studio app.

Nothing here opens a window, runs an event loop, touches a real database or
starts the engine: the pages are fed a snapshot and inspected directly, so the
suite stays fast and never blocks on Qt.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mpp.studio import formatting, icons, theme, widgets  # noqa: E402
from mpp.studio.context import StudioContext  # noqa: E402
from mpp.studio.pages import (  # noqa: E402
    AiPage,
    CustomersPage,
    HealerChatPage,
    LogsPage,
    NetworkPage,
    OverviewPage,
    SettingsPage,
    SubBotsPage,
    _TextDialog,
)
from mpp.studio.window import PAGE_TYPES, MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    application = QApplication.instance() or QApplication([])
    theme.apply_theme(application)
    yield application


@pytest.fixture
def ctx(qapp):
    return StudioContext(SimpleNamespace())


def _pump(qapp, predicate, timeout: float = 5.0) -> bool:
    """Deliver queued Qt signals without starting a blocking event loop."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _snapshot(*, tunnel_error: str = "SSL: UNEXPECTED_EOF_WHILE_READING",
              key_present: bool = False, tunnel_running: bool = False,
              enabled: bool = False) -> dict:
    console = {
        "errors": {},
        "status": {
            "global_stop": False,
            "mock_mode": False,
            "proxy_configured": True,
            "panels": {"schema": 23},
            "mode": "live",
        },
        "queue": {
            "pending": 17,
            "publishing": 0,
            "active_jobs": 2,
            "needs_manager_review": 352,
            "unknown_result": 0,
        },
        "queue_lag": {"rate_per_min": 4, "backlog": 17, "eta_seconds": 240},
        "metrics": {
            "message_ingested": 4,
            "job_enqueued": 6,
            "delivery_enqueued": 0,
            "scheduler_processed": 3,
        },
        "customers": [
            {
                "customer_id": 3,
                "code": "cust-1",
                "name": "cust-1",
                "display_name": "سارا محمدی",
                "telegram_username": "sara_tg",
                "plan_name": "پایه",
                "plan_code": "basic",
                "subscription_status": "active",
                "credit_balance": 1000,
                "remaining_daily_quota": 5,
                "daily_quota": 10,
                "total_sent_count": 12,
            }
        ],
        "plans": [
            {
                "code": "basic",
                "name": "پایه",
                "price_toman": 250000,
                "duration_days": 30,
                "group_limit": 3,
                "daily_quota": 10,
            }
        ],
        "sub_bots": [
            {
                "account_id": 3,
                "username": "shop_bot",
                "label": "shop",
                "enabled": True,
                "running": True,
                "ai_enabled": False,
                "menu_count": 2,
                "button_count": 8,
                "replies": 0,
                "last_poll_at": "2026-12-02T09:00:00",
                "last_error": "URLError: <urlopen error Remote end closed connection>",
            },
            {
                "account_id": 5,
                "username": "",
                "label": "second",
                "enabled": False,
                "running": False,
                "ai_enabled": True,
                "menu_count": 1,
                "button_count": 2,
                "replies": 7,
                "last_poll_at": "",
                "last_error": "",
            },
        ],
        "bots": [
            {
                "id": 2,
                "label": "manager-bot",
                "username": "manager",
                "enabled": True,
                "has_token": True,
                "destinations": 140,
            }
        ],
        "audit": [
            {
                "id": 9,
                "created_at": "2026-12-02T10:00:00",
                "actor": "cli",
                "action": "bot_verified",
                "target": "bot_account:2",
                "detail": '{"ok": true}',
            }
        ],
        "tunnel": {
            "running": tunnel_running,
            "error": tunnel_error,
            "listener": "127.0.0.1:10808",
            "ping_ms": 180 if tunnel_running else None,
            "last_test_at": "2026-12-02T08:00:00",
            "last_test_ok": False,
            "socks_ready": tunnel_running,
            "http_ready": False,
            "telegram_ready": False,
            "fail_closed": True,
            "pid": 0,
            "kind": "socks5",
            "guidance": ["تونل غیرفعال است"],
        },
        "tunnels": [
            {
                "id": 1,
                "name": "Main Server",
                "protocol": "vless",
                "server_host": "wing.qognos.online",
                "server_port": 443,
                "is_active": True,
                "last_status": "error",
                "last_ping_ms": None,
            }
        ],
    }
    ai = {
        "enabled": enabled,
        "api_key_present": key_present,
        "api_key_masked": "••••1234" if key_present else "",
        "model_name": "gpt-4o-mini",
        "base_url": "https://api.openai.com/v1",
        "proxy_active": False,
        "proxy_url": "",
        "limits": {"user": 40, "chat": 60, "tokens": 40000},
        "system_prompt": "شما دستیار پشتیبانی هستید.",
    }
    return {
        "console": console,
        "ai": ai,
        "quota": {"requests": 3, "tokens": 1200, "blocked": 1},
        "at": datetime(2026, 12, 2, 12, 30).isoformat(),
    }


# ------------------------------------------------------------------ formatting
def test_persian_formatting_helpers():
    assert formatting.fa_int(12400) == "۱۲,۴۰۰"
    assert formatting.fa_int(None) == "۰"
    assert formatting.fa_money(250000) == "۲۵۰,۰۰۰ تومان"
    assert formatting.fa_money(None) == "—"
    assert formatting.fa_digits("abc12") == "abc۱۲"
    assert formatting.jalali(datetime(2026, 12, 2)) == "۱۱ آذر ۱۴۰۵"
    assert formatting.clock(datetime(2026, 12, 2, 9, 5)) == "۰۹:۰۵"
    assert formatting.truncate("a" * 30, 10).endswith("…")
    assert formatting.duration(0) == "—"
    assert formatting.duration(90) == "۱ دقیقه"
    assert formatting.duration(7200) == "۲ ساعت"
    assert formatting.since(datetime.now().isoformat()) == "همین حالا"
    assert formatting.since((datetime.now() - timedelta(hours=3)).isoformat()).endswith("ساعت پیش")
    assert formatting.timestamp("not-a-date") == "—"


# --------------------------------------------------------------------- widgets
def test_badges_cards_and_tables_render_values(qapp):
    for kind, name in (("ok", "BadgeOk"), ("warn", "BadgeWarn"), ("bad", "BadgeBad"),
                       ("info", "BadgeInfo"), ("muted", "BadgeMuted")):
        assert widgets.badge("متن", kind).objectName() == name

    card = widgets.StatCard("در صف", "۱۷", "منتظر")
    card.set_value("۲۱")
    assert card.value.text() == "۲۱"

    row = widgets.KeyValue("مدل", "gpt-4o-mini")
    row.set_value("gpt-4o")
    assert row.value.text() == "gpt-4o"

    table = widgets.Table(["#", "نام"])
    table.set_rows([(3, "سارا"), (5, "رضا")])
    assert table.rowCount() == 2
    table.setCurrentCell(1, 0)
    assert table.selected_id(0) == 5

    bars = widgets.Bars(60)
    bars.set_values([1, 4, 2])
    assert bars.minimumHeight() == 60

    strip = widgets.MetricStrip([("در صف", "۰")])
    strip.set_value("در صف", "۹")
    assert strip._values["در صف"].text() == "۹"

    empty = widgets.EmptyState("alert", "خالی", "چیزی نیست")
    assert empty is not None


def test_icon_set_renders_and_unknown_names_are_empty(qapp):
    assert not icons.icon("dashboard").isNull()
    assert icons.icon("does-not-exist").isNull()
    assert not icons.app_icon(32).isNull()


# ----------------------------------------------------------------------- pages
@pytest.mark.parametrize("key", sorted(PAGE_TYPES))
def test_every_page_accepts_a_full_snapshot(ctx, key):
    # Seven service pages plus the diagnostic chat page.
    assert "healer" in PAGE_TYPES
    page = PAGE_TYPES[key](ctx)
    page.apply(_snapshot())
    assert page is not None


def test_overview_shows_real_queue_and_bot_counts(ctx):
    page = OverviewPage(ctx)
    page.apply(_snapshot())
    assert page.card_pending.value.text() == "۱۷"
    assert page.card_active.value.text() == "۲"
    assert page.card_bots.value.text() == "۱/۲"
    assert page.kv_listener.value.text() == "127.0.0.1:10808"
    assert page.events_table.rowCount() == 1


def test_bots_page_lists_sub_bots_and_manager_bots(ctx):
    page = SubBotsPage(ctx)
    page.apply(_snapshot())
    assert page.table.rowCount() == 2
    assert page.table.item(0, 0).text() == "۳"
    assert page.table.cellWidget(0, 2).text() == "منوی معمولی"
    assert page.manager_table.rowCount() == 1


def test_customers_page_prefers_the_person_name_over_the_raw_code(ctx):
    page = CustomersPage(ctx)
    page.apply(_snapshot())
    assert page.table.item(0, 1).text() == "سارا محمدی (@sara_tg)"
    assert "cust-1" not in page.table.item(0, 1).text()
    assert page.plans_table.item(0, 2).text() == "۲۵۰,۰۰۰ تومان"


def test_ai_page_renders_settings_and_usage(ctx):
    page = AiPage(ctx)
    page.apply(_snapshot())
    assert page.kv_model.value.text() == "gpt-4o-mini"
    assert page.kv_key.value.text() == "ثبت نشده"
    assert page.stat_requests.value.text() == "۳"
    assert page.kv_limits.value.text() == "کاربر ۴۰ · چت ۶۰ · توکن ۴۰,۰۰۰"
    assert page.prompt.toPlainText() == "شما دستیار پشتیبانی هستید."


def test_ai_page_exposes_base_key_and_model_fields(ctx):
    page = AiPage(ctx)
    page.apply(_snapshot())
    assert page.field_base.text() == "https://api.openai.com/v1"
    assert page.field_model.text() == "gpt-4o-mini"
    assert page.field_key.echoMode().name == "Password"
    assert "ثبت نشده" in page.field_key.placeholderText()


def test_healer_chat_page_sends_and_renders_the_answer(qapp):
    stub = _StubContext()
    page = HealerChatPage(stub)
    page.input.setPlainText("چرا ارسال‌ها متوقف شده؟")
    page._send()
    assert stub.asked and stub.asked[0][0] == "چرا ارسال‌ها متوقف شده؟"
    stub.chat_ready.emit(
        {
            "ok": True,
            "answer": "صف خالی است؛ تونل را بررسی کنید.",
            "actions": [
                {"name": "health_snapshot", "ok": True,
                 "summary": "وضعیت تازه خوانده شد"}
            ],
        }
    )
    shown = page.transcript.toPlainText()
    assert "صف خالی است" in shown
    assert "وضعیت تازه خوانده شد" in shown
    assert page.send_button.isEnabled()


def test_network_page_offers_pasting_a_config(ctx):
    page = NetworkPage(ctx)
    page.apply(_snapshot())
    assert hasattr(page, "_import_config")


def test_ai_page_explains_missing_key_and_down_tunnel(ctx):
    page = AiPage(ctx)
    page.apply(_snapshot())
    assert not page.hint.isHidden()
    text = page.hint.text()
    assert "کلید API" in text
    assert "تونل" in text
    assert "SSL" in text


def test_ai_page_hint_clears_when_everything_is_ready(ctx):
    page = AiPage(ctx)
    page.apply(
        _snapshot(tunnel_error="", tunnel_running=True, key_present=True, enabled=True)
    )
    assert page.hint.isHidden()


def test_network_page_renders_profiles_and_guidance(ctx):
    page = NetworkPage(ctx)
    page.apply(_snapshot())
    assert page.table.rowCount() == 1
    assert page.table.item(0, 1).text() == "Main Server"
    assert page.kv_listener.value.text() == "127.0.0.1:10808"
    assert "تونل غیرفعال" in page.kv_guidance.value.text()


def test_logs_and_settings_pages_render(ctx):
    logs = LogsPage(ctx)
    logs.apply(_snapshot())
    assert logs.table.rowCount() == 1
    settings = SettingsPage(ctx)
    settings.apply(_snapshot())
    assert settings is not None


def test_logs_metrics_accept_float_counters_and_settings_show_install_info(
    qapp, tmp_path
):
    """The console payload sends SQL sums as floats; install info is real."""
    from mpp import __version__
    from mpp.database.migrations import SCHEMA_VERSION

    ctx = StudioContext(SimpleNamespace())
    logs = LogsPage(ctx)
    snap = _snapshot()
    snap["console"]["metrics"] = {
        "message_ingested": 4.0,
        "scheduler_processed": 210.0,
    }
    logs.apply(snap)
    labels: list[str] = []
    layout = logs.metrics.layout()
    for index in range(layout.count()):
        item = layout.itemAt(index)
        block = item.layout()
        if block is None:
            continue
        for inner in range(block.count()):
            widget = block.itemAt(inner).widget()
            if widget is not None and hasattr(widget, "text"):
                labels.append(widget.text())
    assert any(text in {"۴", "4"} for text in labels)
    assert any(text in {"۲۱۰", "210"} for text in labels)

    app = SimpleNamespace(
        config=SimpleNamespace(root=tmp_path),
        db=SimpleNamespace(url="sqlite:///" + str(tmp_path / "data" / "mpp.db")),
    )
    settings = SettingsPage(StudioContext(app))
    snap["console"]["status"]["panels"] = {}
    settings.apply(snap)
    assert settings.kv_version.value.text() == __version__
    assert settings.kv_root.value.text() == str(tmp_path)
    assert settings.kv_db.value.text().endswith("mpp.db")
    assert settings.kv_schema.value.text() == str(SCHEMA_VERSION)


# ---------------------------------------------------------------------- window
class _StubApp:
    def __init__(self) -> None:
        self.closed = False
        self.scheduler = SimpleNamespace(request_stop=lambda: None)

    def close(self) -> None:
        self.closed = True


class _StubContext(QObject):
    data_ready = Signal(dict)
    busy_changed = Signal(bool)
    notify = Signal(str, str, str)
    chat_ready = Signal(dict)

    def __init__(self) -> None:
        super().__init__()
        self.app = _StubApp()
        self.refreshes = 0
        self.navigate = None
        self.test_ai = lambda: None
        self.asked: list[tuple] = []

    def ask_healer(self, question, history=None) -> None:
        self.asked.append((question, list(history or [])))

    def refresh(self) -> None:
        self.refreshes += 1

    def run_action(self, label, action) -> None:
        action()


def test_window_builds_every_page_and_navigates(qapp):
    stub = _StubContext()
    window = MainWindow(stub)
    try:
        assert set(window._pages) == set(PAGE_TYPES)
        window.navigate("bots")
        assert window.stack.currentWidget() is window._containers["bots"]
        assert window._buttons["bots"].property("active") == "true"
        window._on_data(_snapshot())
        assert window._pages["overview"].card_pending.value.text() == "۱۷"
        window._show_toast("تست", "پیام", "bad")
        assert "تست" in window.toast.text()
    finally:
        window._quitting = True
        window.close()
    assert stub.app.closed is True


# --------------------------------------------------------------------- context
def test_context_load_uses_the_console_payload(qapp, monkeypatch):
    from mpp import dashboard

    monkeypatch.setattr(dashboard, "_console_payload", lambda app: {"errors": {}, "status": {}})
    fake = SimpleNamespace(
        ai_assistant=SimpleNamespace(public=lambda: {"enabled": True}),
        ai_quota=SimpleNamespace(snapshot=lambda: {"requests": 1}),
    )
    ctx = StudioContext(fake)
    seen: list[dict] = []
    ctx.data_ready.connect(seen.append)
    ctx.refresh()
    assert _pump(qapp, lambda: bool(seen))
    assert seen and seen[0]["console"]["status"] == {}
    assert seen[0]["ai"] == {"enabled": True}
    assert seen[0]["quota"] == {"requests": 1}


def test_context_survives_a_broken_payload(qapp, monkeypatch):
    from mpp import dashboard

    def boom(_app):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(dashboard, "_console_payload", boom)
    fake = SimpleNamespace(
        ai_assistant=SimpleNamespace(public=lambda: {}),
        ai_quota=SimpleNamespace(snapshot=lambda: {}),
    )
    ctx = StudioContext(fake)
    seen: list[dict] = []
    ctx.data_ready.connect(seen.append)
    ctx.refresh()
    assert _pump(qapp, lambda: bool(seen)), "a failing payload must still produce a snapshot"
    assert "console" in seen[0]["console"]["errors"]


def test_run_action_reports_success_and_refreshes(qapp, monkeypatch):
    ctx = StudioContext(SimpleNamespace())
    refreshes: list[int] = []
    monkeypatch.setattr(ctx, "refresh", lambda: refreshes.append(1))
    messages: list[tuple] = []
    ctx.notify.connect(lambda title, message, kind: messages.append((title, message, kind)))
    ctx.run_action("تست", lambda: {"ok": True})
    assert _pump(qapp, lambda: any(item[2] == "ok" for item in messages))
    assert messages[-1][2] == "ok"
    # The worker notifies before it refreshes, so wait for the refresh instead of
    # assuming it already happened (the two are a few instructions apart).
    assert _pump(qapp, lambda: bool(refreshes)), "run_action did not refresh"
    assert refreshes


def test_run_action_reports_failure_without_raising(qapp, monkeypatch):
    ctx = StudioContext(SimpleNamespace())
    monkeypatch.setattr(ctx, "refresh", lambda: None)
    kinds: list[str] = []
    ctx.notify.connect(lambda title, message, kind: kinds.append(kind))

    def boom():
        raise ValueError("network down")

    ctx.run_action("تست", boom)
    assert _pump(qapp, lambda: any(item == "bad" for item in kinds))
    assert kinds[-1] == "bad"


# ------------------------------------------------------------------ entry form
def test_settings_page_exposes_every_branding_field(ctx):
    page = SettingsPage(ctx)
    page.apply(_snapshot())
    assert set(page.brand_fields) == {
        "app_title", "brand_name", "brand_tagline", "support_contact", "logo_path"
    }
    assert set(page.section_fields) == set(PAGE_TYPES)
    page.brand_fields["brand_name"].setText("برند من")
    page.section_fields["bots"].setText("ربات‌های من")
    payload = page._branding_payload()
    assert payload["brand_name"] == "برند من"
    assert payload["section_labels"] == {"bots": "ربات‌های من"}
    # The one-time Telegram app pair is editable in the same page.
    assert page.cred_api_hash.echoMode().name == "Password"
    page.cred_api_id.setText("12345")
    assert page.cred_api_id.text() == "12345"


def test_window_applies_owner_branding(qapp):
    stub = _StubContext()
    window = MainWindow(stub)
    try:
        snapshot = _snapshot()
        snapshot["console"]["preferences"] = {
            "brand_name": "شبکهٔ من",
            "brand_tagline": "شعار تازه",
            "app_title": "مرکز فرمان من",
            "section_labels": {"bots": "ربات‌ها"},
        }
        window._on_data(snapshot)
        assert "شبکهٔ من" in window.windowTitle()
        assert window._brand.text() == "شبکهٔ من"
        assert window._brand_sub.text() == "شعار تازه"
        assert window._buttons["bots"].text() == "ربات‌ها"
        assert window._buttons["overview"].text() == "داشبورد"
    finally:
        window._quitting = True
        window.close()


def test_credential_form_masks_the_secret(qapp):
    dialog = _TextDialog(None, "ثبت کلید API", "کلید را وارد کنید", password=True)
    dialog.field.setText("  sk-test  ")
    assert dialog.value() == "sk-test"
    assert dialog.field.echoMode().name == "Password"
    plain = _TextDialog(None, "نام مدل", "مدل", value="gpt-4o-mini")
    assert plain.value() == "gpt-4o-mini"
    assert plain.field.echoMode().name == "Normal"
