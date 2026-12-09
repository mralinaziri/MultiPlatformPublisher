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


def test_a_failed_direct_send_falls_back_to_the_tunnel(app, monkeypatch):
    """Section 17: direct first, then the proxied bot; never a raised error."""
    from mpp.platforms import telegram_bot

    report = OpsReport(app)
    bot = type("Bot", (), {
        "token": "123456:token", "api_base": "https://api.telegram.org",
        "proxy_url": "socks5h://127.0.0.1:10808", "require_proxy": True,
    })()
    app.admin_bot = bot
    report._send_direct = lambda chat_id, text: False  # type: ignore[method-assign]

    seen: list[str] = []

    class _FakeAdapter:
        def __init__(self, token, api_base, **kwargs):
            seen.append(str(kwargs.get("proxy_url")))

        def _request(self, method, fields):
            assert method == "sendMessage"
            assert fields["chat_id"] == 1
            return {"ok": True}

    monkeypatch.setattr(telegram_bot, "TelegramBotAdapter", _FakeAdapter)
    assert report._send_preferred(1, "نوشته") is True
    assert seen == ["socks5h://127.0.0.1:10808"]


def test_when_both_routes_fail_the_notice_only_goes_to_the_log(app, monkeypatch, caplog):
    from mpp.platforms import telegram_bot

    report = OpsReport(app)
    app.admin_bot = type("Bot", (), {
        "token": "123456:token", "api_base": "https://api.telegram.org",
        "proxy_url": "socks5h://127.0.0.1:10808", "require_proxy": True,
    })()
    report._send_direct = lambda chat_id, text: False  # type: ignore[method-assign]

    class _BrokenAdapter:
        def __init__(self, *args, **kwargs):
            pass

        def _request(self, method, fields):
            raise OSError("tunnel down")

    monkeypatch.setattr(telegram_bot, "TelegramBotAdapter", _BrokenAdapter)
    report.admin_ids = lambda: [1]  # type: ignore[method-assign]
    with caplog.at_level("WARNING"):
        assert asyncio.run(report.notify("نوشته")) is False
    assert "could not be delivered" in caplog.text


def test_digest_waits_for_its_hour():
    app_digest = DailyDigest(
        app=None, hour=9, tz_minutes=210,  # no data is read by due()
    )
    early = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)  # 06:30 Tehran
    assert app_digest.due(early) is False
