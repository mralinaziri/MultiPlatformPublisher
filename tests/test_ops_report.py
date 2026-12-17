"""The owner's reports: what counts as a dead tunnel, when it speaks, and the cut."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from urllib.error import URLError

from mpp.ops.daily_digest import DailyDigest
from mpp.ops.report import OpsReport
from mpp.ops.tunnel_watch import TunnelWatch, is_tunnel_failure


def _clock():
    value = {"now": 1000.0}
    return value, (lambda: value["now"])


# --------------------------------------------------------------- classification
def test_only_tunnel_shaped_errors_count():
    assert is_tunnel_failure(ConnectionRefusedError(10061, "refused"))
    assert is_tunnel_failure(OSError(10061, "actively refused"))
    assert is_tunnel_failure(URLError(ConnectionRefusedError(10061, "refused")))
    assert is_tunnel_failure(TimeoutError("timed out"))
    # A Bot API answer (bad token, chat not found) is not a tunnel problem.
    assert not is_tunnel_failure(ValueError("Bad Request: chat not found"))
    assert not is_tunnel_failure(RuntimeError("401 Unauthorized"))


# --------------------------------------------------------------------- throttle
def test_outage_notice_is_throttled_and_the_recovery_comes_once():
    ticks, clock = _clock()
    watch = TunnelWatch(10808, throttle_seconds=1800, clock=clock)

    first = watch.record_failure(ConnectionRefusedError(10061, "refused"))
    assert first and "10808" in first and "v2rayN" in first
    assert watch.snapshot()["down"] is True

    ticks["now"] += 60
    assert watch.record_failure(ConnectionRefusedError(10061, "refused")) is None
    assert watch.snapshot()["waiting"] == 2

    ticks["now"] += 1800
    again = watch.record_failure(ConnectionRefusedError(10061, "refused"))
    assert again and "v2rayN" in again

    back = watch.record_success()
    assert back and "برگشت" in back
    assert watch.snapshot()["down"] is False
    assert watch.record_success() is None
    assert watch.snapshot()["outages"] == 1


def test_a_bot_api_error_never_starts_an_outage():
    watch = TunnelWatch(10808)
    assert watch.record_failure(ValueError("Bad Request: chat not found")) is None
    assert watch.snapshot()["down"] is False


# ------------------------------------------------------------------ caption cut
# ---------------------------------------------------------------------- digest
def _panel_app(app):
    """An app whose owner report can be exercised without touching Telegram."""
    report = OpsReport(app)
    sent: list[str] = []

    def fake_send(chat_id, text):
        sent.append(text)
        return True

    report._send_direct = fake_send  # type: ignore[method-assign]
    return report, sent


def test_digest_is_sent_once_a_day_and_lists_the_numbers(app):
    from mpp.ops.report import _REPORTS

    _REPORTS.pop(id(app), None)
    app.config.data_dir.mkdir(parents=True, exist_ok=True)
    report, sent = _panel_app(app)
    report.admin_ids = lambda: [1]  # type: ignore[method-assign]
    report.digest = DailyDigest(
        app, hour=9, tz_minutes=210,
        state_path=app.config.data_dir / "ops" / "daily-digest.json",
    )
    # 09:30 Tehran on a fresh day: due.
    morning = datetime(2026, 12, 9, 6, 30, tzinfo=timezone.utc)
    assert report.digest.due(morning) is True
    text = report.digest.build(morning)
    assert "گزارش" in text and "تحویل" in text or "سالم" in text

    asyncio.run(report.notify(text))
    report.digest.mark_sent(morning)
    assert sent
    assert report.digest.due(morning) is False
    # The next day at the same time is due again.
    assert report.digest.due(morning + timedelta(days=1)) is True


def test_digest_waits_for_its_hour():
    app_digest = DailyDigest(
        app=None, hour=9, tz_minutes=210,  # no data is read by due()
    )
    early = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)  # 06:30 Tehran
    assert app_digest.due(early) is False


def test_status_shows_the_tunnel_state(app):
    from mpp.ops.report import _REPORTS, ops_report, tunnel_line

    _REPORTS.pop(id(app), None)
    report = ops_report(app)
    report.watch.port = 10808
    report.watch.record_failure(ConnectionRefusedError(10061, "refused"))
    down = tunnel_line(app)
    assert "قطع" in down and "10808" in down

    report.watch.record_success()
    assert "سالم" in tunnel_line(app)


def test_the_direct_owner_send_ignores_the_windows_system_proxy(app, monkeypatch):
    """A dead system proxy on 8080 must not make the direct path fail."""
    import mpp.ops.report as report_module

    class _Bot:
        token = "123:test-token"
        api_base = "https://api.telegram.org"

    class _Response:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    captured = {}

    class _Opener:
        def open(self, request, timeout=None):
            captured["url"] = request.full_url
            return _Response()

    def fake_build_opener(handler):
        captured["handler"] = handler
        return _Opener()

    monkeypatch.setattr(app, "admin_bot", _Bot(), raising=False)
    monkeypatch.setattr(
        report_module.urllib.request, "build_opener", fake_build_opener
    )
    report = OpsReport(app)
    assert report._send_direct(7, "سلام") is True
    assert isinstance(
        captured["handler"], report_module.urllib.request.ProxyHandler
    )
    assert captured["handler"].proxies == {}
    assert captured["url"].endswith("/sendMessage")


def test_preferred_send_uses_the_healthy_proxy_before_direct(app, monkeypatch):
    """A healthy tunnel means no 12s direct timeout and no failure warning."""
    class _Bot:
        proxy_url = "socks5h://127.0.0.1:10808"
        token = "123:test-token"
        api_base = "https://api.telegram.org"

    monkeypatch.setattr(app, "admin_bot", _Bot(), raising=False)
    report = OpsReport(app)
    calls: list[str] = []
    monkeypatch.setattr(report, "_proxy_listener_ready", lambda url: True)
    monkeypatch.setattr(
        report, "_send_via_bot", lambda chat_id, text: calls.append("proxy") or True
    )
    monkeypatch.setattr(
        report, "_send_direct", lambda chat_id, text: calls.append("direct") or False
    )
    assert report._send_preferred(7, "سلام") is True
    assert calls == ["proxy"]


def test_preferred_send_uses_direct_when_the_tunnel_listener_is_down(app, monkeypatch):
    class _Bot:
        proxy_url = "socks5h://127.0.0.1:10808"
        token = "123:test-token"
        api_base = "https://api.telegram.org"

    monkeypatch.setattr(app, "admin_bot", _Bot(), raising=False)
    report = OpsReport(app)
    calls: list[str] = []
    monkeypatch.setattr(report, "_proxy_listener_ready", lambda url: False)
    monkeypatch.setattr(
        report, "_send_via_bot", lambda chat_id, text: calls.append("proxy") or False
    )
    monkeypatch.setattr(
        report, "_send_direct", lambda chat_id, text: calls.append("direct") or True
    )
    assert report._send_preferred(7, "سلام") is True
    assert calls == ["direct"]


def test_a_digest_that_cannot_be_delivered_is_not_marked_sent(app, monkeypatch):
    from mpp.ops.report import _REPORTS

    _REPORTS.pop(id(app), None)
    app.config.data_dir.mkdir(parents=True, exist_ok=True)
    report = OpsReport(app)
    report.admin_ids = lambda: [1]  # type: ignore[method-assign]
    report._send_preferred = lambda chat_id, text: False  # type: ignore[method-assign]
    report.digest = DailyDigest(
        app, hour=0, tz_minutes=0,
        state_path=app.config.data_dir / "ops" / "daily-digest.json",
    )
    assert report.digest.due() is True
    result = asyncio.run(report.tick())
    assert result["digest"] is False
    assert report.digest.due() is True
