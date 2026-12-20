"""Local command center for MultiPlatformPublisher.

One loopback HTTP service serves the desktop command center (``mpp gui`` opens
it in a Windows app window) and the JSON API behind it.

Security model
--------------
* The server binds to 127.0.0.1 by default; nothing is exposed to the network.
* The session token is delivered once as an ``HttpOnly`` ``SameSite=Strict``
  cookie. It is never rendered into the page, so a screenshot or a saved HTML
  dump cannot leak it. POST requires that cookie (or an explicit header).
* No bot token, api_hash, phone number, login code or tunnel configuration is
  ever serialised by this module.
* Actions run against the real backend (tunnel, session, bot membership,
  account switch, review) and are audited by the service they call.
"""

from __future__ import annotations

import asyncio
import hmac
import html
import json
import logging
import os
import queue
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from sqlalchemy import func

from .app import App
from .dashboard_ui import HTML  # rebuilt 18-panel operations console
from .database import Account, Delivery, Destination
from .database.clock import utcnow
from .server import health_payload, is_loopback_host

log = logging.getLogger(__name__)


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Thread-per-request HTTP server with a hard worker cap.

    A 512 MB host must not lose memory to a burst of idle or slow requests.
    When every worker is busy, a new connection gets a fast 503 and is closed.
    """

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16

    def __init__(self, server_address, handler, max_workers: int = 8) -> None:
        self.max_workers = max(1, min(32, int(max_workers)))
        self._worker_slots = threading.BoundedSemaphore(self.max_workers)
        super().__init__(server_address, handler)

    def process_request(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        if not self._worker_slots.acquire(blocking=False):
            try:
                # Read the small pending request (with a short cap) so closing
                # the socket does not send an RST that hides this 503.
                request.settimeout(0.05)
                try:
                    request.recv(2048)
                except OSError:
                    pass
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\n\r\n"
                )
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


_LOGIN_MAX_FAILURES = 10
_LOGIN_WINDOW_SECONDS = 300.0
_LOGIN_PAGE = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ورود به پنل مدیریت MPP</title>
<style>
  body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0F172A;color:#F8FAFC;font-family:Tahoma,"Segoe UI",sans-serif}}
  main{{width:min(380px,92vw);background:#1E293B;border:1px solid #334155;border-radius:16px;padding:26px}}
  h1{{margin:0 0 8px;font-size:18px}} p{{margin:0 0 16px;color:#CBD5E1;font-size:12px;line-height:1.9}}
  label{{display:block;font-size:12px;margin-bottom:6px;color:#E2E8F0}}
  input{{width:100%;box-sizing:border-box;padding:10px;border-radius:8px;border:1px solid #475569;background:#0F172A;color:#F8FAFC;font-family:inherit;direction:ltr}}
  button{{width:100%;margin-top:14px;padding:10px;border:0;border-radius:8px;background:#2563EB;color:#fff;font-weight:700;cursor:pointer;font-family:inherit}}
  .err{{margin:0 0 12px;padding:8px 10px;border-radius:8px;background:#7F1D1D;color:#FEE2E2;font-size:12px}}
</style>
</head>
<body>
<main>
  <h1>ورود به پنل مدیریت MPP</h1>
  <p>توکن دسترسی را وارد کن. این توکن در متغیر محیطی <code>MPP_WEB_TOKEN</code> تنظیم می‌شود و در صفحه یا لاگ چاپ نمی‌شود.</p>
  {error}
  <form method="post" action="/login" autocomplete="off">
    <label for="token">توکن دسترسی</label>
    <input id="token" name="token" type="password" required autofocus>
    <button type="submit">ورود</button>
  </form>
</main>
</body>
</html>"""


def login_page(error: str = "") -> str:
    block = f'<div class="err" role="alert">{html.escape(error)}</div>' if error else ""
    return _LOGIN_PAGE.format(error=block)



def _assets_dir() -> Path:
    """The design assets, also inside a frozen (PyInstaller) build."""
    candidates = [Path(__file__).resolve().with_name("admin") / "assets"]
    bundle = getattr(sys, "_MEIPASS", "")
    if bundle:
        candidates.insert(0, Path(bundle) / "mpp" / "admin" / "assets")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[-1]


ASSETS_DIR = _assets_dir()
ASSET_NAMES = frozenset(
    {
        "active",
        "app",
        "banner",
        "bot_not_member",
        "fail_closed",
        "floodwait",
        "kill_switch",
        "logo",
        "needs_review",
        "permission_denied",
        "telethon",
        "xray",
    }
)

PARKED_CODES = ("BOT_NOT_MEMBER", "PERMISSION_DENIED", "CHAT_WRITE_FORBIDDEN")


# ------------------------------------------------------------------ helpers


def _personal_account(app: App) -> dict[str, Any] | None:
    """The enabled personal Telegram account, or None."""
    with app.db.session() as session:
        account = (
            session.query(Account)
            .filter(
                Account.platform == "telegram",
                Account.kind == "user",
                Account.enabled.is_(True),
                Account.status == "active",
            )
            .order_by(Account.id)
            .first()
        )
        if account is None:
            return None
        return {
            "id": int(account.id),
            "label": account.label,
            "flood_until": account.flood_until,
        }


def _parked_targets(app: App, codes: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """Destinations that have parked deliveries with these error codes."""
    with app.db.session() as session:
        rows = (
            session.query(Destination, Delivery.last_error_code)
            .join(Delivery, Delivery.destination_id == Destination.id)
            .filter(
                Delivery.status == "needs_manager_review",
                Delivery.last_error_code.in_(list(codes)),
                Destination.platform == "telegram",
                Destination.enabled.is_(True),
            )
            .all()
        )
        grouped: dict[int, dict[str, Any]] = {}
        for destination, code in rows:
            item = grouped.setdefault(
                int(destination.id),
                {
                    "id": int(destination.id),
                    "title": (destination.title or "")[:48],
                    "external_id": destination.external_id,
                    "account_id": destination.assigned_account_id,
                    "parked": 0,
                    "codes": set(),
                },
            )
            item["parked"] += 1
            if code:
                item["codes"].add(code)
    for item in grouped.values():
        item["codes"] = ",".join(sorted(item["codes"]))
    return sorted(grouped.values(), key=lambda row: row["id"])


def _task_error(exc: BaseException) -> tuple[str, str]:
    """(Persian message for the UI, technical detail for the log).

    Every dashboard task exception passes through here, so the panel never
    shows a bare ``ValueError`` and a user always gets an actionable sentence.
    """
    text = " ".join(str(exc).split())[:300]
    detail = f"{type(exc).__name__}: {text}"
    from .platforms.telegram_session import SessionNotConfigured

    if isinstance(exc, SessionNotConfigured):
        return (f"سشن تلگرام آماده نیست: {text}" if text else "سشن تلگرام آماده نیست"), detail
    if isinstance(exc, (TimeoutError,)):
        return (
            "پاسخی از تلگرام نرسید (Timeout)؛ اتصال تونل/اینترنت را بررسی و "
            "دوباره تلاش کنید"
        ), detail
    if isinstance(exc, (ConnectionError, OSError)):
        return (
            "اتصال شبکه یا تونل برقرار نشد؛ ابتدا تونل را روشن کنید "
            f"({text})"
        ), detail
    lowered = text.lower()
    if isinstance(exc, RuntimeError) and (
        "not authorized" in lowered or "authorization" in lowered
    ):
        return (
            "سشن شخصی تلگرام معتبر نیست؛ از بخش سشن‌ها دوباره وارد شوید"
        ), detail
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        friendly = text or "تنظیمات یا مقدار ورودی این عملیات کامل نیست"
        return f"این عملیات انجام نشد: {friendly}", detail
    if isinstance(exc, PermissionError):
        return (
            f"دسترسی لازم برای این عملیات وجود ندارد: {text}"
        ), detail
    return (
        "خطای پیش‌بینی‌نشده در اجرای این عملیات رخ داد؛ جزئیات فنی در "
        "logs\\mpp.log ثبت شد"
    ), detail


def _ping_ms(host: str, port: int, timeout: float = 0.4) -> int | None:
    start = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return int((time.perf_counter() - start) * 1000)
    except OSError:
        return None


def _tunnel_summary(app: App, probe: bool = True) -> dict[str, Any]:
    """Tunnel state without a single byte of the imported configuration."""
    from .tunnel import tunnel_status

    config = app.config
    try:
        raw = tunnel_status(config, probe=probe)
    except Exception as exc:  # noqa: BLE001 - a broken core must not break the UI
        raw = {"error": f"{type(exc).__name__}: {exc}"}
    proxy = getattr(config, "proxy", None)
    listener = str(raw.get("listener") or "")
    host, _, port_text = listener.partition(":")
    ping = (
        _ping_ms(host or "127.0.0.1", int(port_text or 0))
        if probe and port_text else None
    )
    last_test = raw.get("last_test") or {}
    bot_test = (last_test.get("bot_api") or {}) if isinstance(last_test, dict) else {}
    return {
        "listener": listener,
        "http_listener": raw.get("http_listener") or "",
        "listener_ready": bool(raw.get("listener_ready")),
        "running": bool(raw.get("running")),
        "pid": raw.get("pid"),
        "imported": bool(raw.get("imported")),
        "kind": raw.get("kind") or getattr(proxy, "kind", ""),
        "imported_kind": raw.get("imported_kind") or "",
        "core_found": bool(raw.get("core_found")),
        "core_expected": list(raw.get("core_expected") or raw.get("expected_core_paths") or []),
        "socks_ready": bool(raw.get("socks_ready")),
        "http_ready": bool(raw.get("http_ready")),
        "http_required": bool(raw.get("http_required")),
        "telegram_ready": bool(raw.get("telegram_ready")),
        "guidance": [str(item) for item in (raw.get("guidance") or [])],
        "ping_ms": ping,
        "fail_closed": bool(
            getattr(proxy, "enabled", False) and getattr(proxy, "required", False)
        ),
        "enabled": bool(getattr(proxy, "enabled", False)),
        "last_test_ok": bool(bot_test.get("ok")),
        "last_test_at": last_test.get("at") if isinstance(last_test, dict) else None,
        "last_test_ms": bot_test.get("ms"),
        "error": raw.get("error") or "",
    }


# Tunnel readiness probes open real sockets (up to 1.5s each), so the console
# snapshot reads a cached summary and refreshes it on a daemon worker instead
# of making every /api/console request wait for the network.
_TUNNEL_TTL_SECONDS = 5.0
_TUNNEL_CACHE: dict[str, Any] = {
    "app": None, "value": {}, "at": 0.0, "refreshing": False,
}
_TUNNEL_LOCK = threading.Lock()


def _cached_tunnel_summary(app: App) -> dict[str, Any]:
    now = time.monotonic()
    with _TUNNEL_LOCK:
        if _TUNNEL_CACHE["app"] is not app:
            # New snapshot scope: shaped state without touching the network.
            _TUNNEL_CACHE.update(
                app=app, value=_tunnel_summary(app, probe=False),
                at=0.0, refreshing=False,
            )
        value = _TUNNEL_CACHE["value"]
        stale = now - _TUNNEL_CACHE["at"] >= _TUNNEL_TTL_SECONDS
        start = stale and not _TUNNEL_CACHE["refreshing"]
        if start:
            _TUNNEL_CACHE["refreshing"] = True

    if start:
        def refresh() -> None:
            try:
                summary = _tunnel_summary(app, probe=True)
            except Exception:
                log.exception("tunnel readiness refresh failed")
                summary = None
            with _TUNNEL_LOCK:
                if summary is not None and _TUNNEL_CACHE["app"] is app:
                    _TUNNEL_CACHE.update(
                        value=summary, at=time.monotonic(), refreshing=False
                    )
                else:
                    _TUNNEL_CACHE["refreshing"] = False

        threading.Thread(target=refresh, name="mpp-tunnel-probe", daemon=True).start()
    return dict(value)


def _session_summary(app: App) -> dict[str, Any]:
    """Session state from disk + database; never touches the network."""
    from .platforms import telegram_session

    config = app.config
    path = telegram_session.session_file(config)
    account = _personal_account(app)
    flood = 0
    if account and account.get("flood_until"):
        flood = max(0, int((account["flood_until"] - utcnow()).total_seconds()))
    return {
        "configured": telegram_session.is_configured(config),
        "session_exists": path.exists(),
        "ready": bool(
            telegram_session.is_configured(config) and path.exists() and account
        ),
        "account_id": account["id"] if account else None,
        "label": account["label"] if account else "",
        "flood_seconds": flood,
        "phone_masked": telegram_session.mask_phone(
            str(getattr(config.telegram, "user_phone", "") or "")
        ),
    }


def _destination_rows(app: App) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Every destination with its real last delivery state."""
    now = utcnow()
    with app.db.session() as session:
        pairs = (
            session.query(Destination, Account)
            .outerjoin(Account, Destination.assigned_account_id == Account.id)
            .order_by(Destination.id)
            .all()
        )
        recent = (
            session.query(
                Delivery.destination_id,
                Delivery.status,
                Delivery.last_error_code,
                Delivery.updated_at,
            )
            .order_by(Delivery.id.desc())
            .limit(4000)
            .all()
        )
        parked_rows = (
            session.query(Delivery.destination_id, func.count(Delivery.id))
            .filter(Delivery.status == "needs_manager_review")
            .group_by(Delivery.destination_id)
            .all()
        )
    latest: dict[int, tuple[str, str | None, Any]] = {}
    for destination_id, status, code, updated in recent:
        latest.setdefault(int(destination_id), (status, code, updated))
    parked = {int(did): int(count) for did, count in parked_rows}

    rows: list[dict[str, Any]] = []
    counts = {
        "total": 0,
        "active": 0,
        "bot_not_member": 0,
        "flood": 0,
        "permission": 0,
        "review": 0,
        "disabled": 0,
    }
    for destination, account in pairs:
        counts["total"] += 1
        flood_seconds = 0
        if account is not None and account.flood_until and account.flood_until > now:
            flood_seconds = int((account.flood_until - now).total_seconds())
        last_status, last_code, last_at = latest.get(
            int(destination.id), ("", None, None)
        )

        if not destination.enabled:
            state, label, code = "disabled", "غیرفعال", "DISABLED"
            counts["disabled"] += 1
        elif flood_seconds > 0:
            state, label, code = "flood", f"FloodWait {flood_seconds}s", "FLOOD_WAIT"
            counts["flood"] += 1
        elif (last_code or "") == "BOT_NOT_MEMBER":
            state, label, code = "bot_not_member", "ربات عضو نیست", "BOT_NOT_MEMBER"
            counts["bot_not_member"] += 1
        elif (last_code or "") in {"PERMISSION_DENIED", "CHAT_WRITE_FORBIDDEN"}:
            state, label, code = "permission", "نیازمند دسترسی", last_code or "PERMISSION_DENIED"
            counts["permission"] += 1
        elif last_status == "needs_manager_review":
            state, label, code = "review", "پارک‌شده در بازبینی", "REVIEW"
            counts["review"] += 1
        else:
            state, label, code = "active", "فعال و سالم", "ACTIVE"
            counts["active"] += 1

        rows.append(
            {
                "id": int(destination.id),
                "external_id": destination.external_id,
                "title": destination.title or destination.external_id,
                "kind": destination.kind or "group",
                "enabled": bool(destination.enabled),
                "account_id": account.id if account else None,
                "account_label": account.label if account else "—",
                "account_kind": account.kind if account else "—",
                "flood_seconds": flood_seconds,
                "parked": parked.get(int(destination.id), 0),
                "state": state,
                "state_label": label,
                "state_code": code,
                "last_status": last_status,
                "last_seen": str(last_at) if last_at else "",
            }
        )
    return rows, counts


def _telemetry(app: App, limit: int = 60) -> list[dict[str, Any]]:
    """A readable stream built from real deliveries and audit entries."""
    events: list[dict[str, Any]] = []
    for row in app.recent_deliveries(limit=limit):
        stamp = str(row.get("updated_at") or "")
        owner = row.get("destination") or ""
        status = row.get("status") or ""
        code = row.get("error_code") or ""
        if status == "published":
            level = "ok"
            channel = "DELIVERY_SUCCESS"
            text = (
                f"ارسال موفق به {owner} | remote_id={row.get('remote_id') or '—'}"
                f" | تلاش {row.get('attempts')}"
            )
        elif code == "FLOOD_WAIT":
            level = "warn"
            channel = "WARNING_COOLDOWN"
            text = f"{owner}: FLOOD_WAIT — صف اکانت تا پایان پنجره متوقف است"
        elif code in {"BOT_NOT_MEMBER", "PERMISSION_DENIED", "CHAT_WRITE_FORBIDDEN"}:
            level = "bad"
            channel = "TELEGRAM_ERROR"
            text = f"{owner}: {code} — تحویل در بازبینی مدیر پارک شد"
        elif status == "pending":
            level = "info"
            channel = "ROUTER"
            text = f"{owner}: در صف ارسال (تلاش {row.get('attempts')})"
        else:
            level = "info"
            channel = "DELIVERY"
            text = f"{owner}: {status or '—'} {code}".strip()
        events.append(
            {
                "ts": stamp,
                "channel": channel,
                "level": level,
                "text": text,
            }
        )
    for row in app.audit_rows(limit=25):
        events.append(
            {
                "ts": str(row.get("created_at") or ""),
                "channel": "AUDIT",
                "level": "info",
                "text": f"{row.get('actor')}: {row.get('action')} {row.get('target')}",
            }
        )
    events.sort(key=lambda item: item["ts"], reverse=True)
    return events[:120]


def _pipeline(app: App, status: dict[str, Any], dest_counts: dict[str, int]) -> list[dict[str, Any]]:
    config = app.config
    sources = app.sources_overview()
    accounts = app.accounts_overview()
    queue_stats = status.get("queue", {})
    metrics = status.get("metrics", {})
    published = int(metrics.get("delivery_published") or 0)
    attempts = int(metrics.get("delivery_attempts") or 0)
    rate = (published / attempts * 100) if attempts else 0.0
    source = next((s for s in sources if s.get("enabled")), sources[0] if sources else None)
    source_label = (source or {}).get("title") or (source or {}).get("external_id") or "بدون منبع"
    bot_accounts = [a for a in accounts if a.get("kind") == "bot" and a.get("enabled")]
    user_accounts = [a for a in accounts if a.get("kind") == "user" and a.get("enabled")]
    return [
        {
            "step": "۰۱",
            "title": "مبدا رصد",
            "value": source_label,
            "hint": f"{len([s for s in sources if s.get('enabled')])} منبع فعال از {len(sources)}",
            "tone": "ok" if source else "warn",
            "ltr": True,
        },
        {
            "step": "۰۲",
            "title": "گیت اعتبار",
            "value": f"{queue_stats.get('pending', 0)} در صف",
            "hint": f"{published} تحویل منتشرشده در ۲۴ ساعت",
            "tone": "ok" if queue_stats.get("pending", 0) < 200 else "warn",
        },
        {
            "step": "۰۳",
            "title": "ضربان ارسال",
            "value": f"{getattr(config.scheduler, 'max_sends_per_minute', '—')}/دقیقه",
            "hint": "فاصله ایمن بین ارسال‌ها (Pacing)",
            "tone": "warn",
        },
        {
            "step": "۰۴",
            "title": "تخصیص عامل",
            "value": f"{len(bot_accounts)} ربات + {len(user_accounts)} شخصی",
            "hint": "Bot API + Telethon",
            "tone": "info",
        },
        {
            "step": "۰۵",
            "title": "تحویل نهایی",
            "value": f"{published:,} تحویل",
            "hint": f"{dest_counts.get('total', 0)} مقصد | نرخ موفقیت {rate:.1f}%",
            "tone": "ok" if rate >= 90 else "warn",
        },
    ]


def _console_payload(app: App) -> dict[str, Any]:
    """Everything the operations console needs, in one read-only snapshot.

    Secrets are never included: API hashes, bot tokens and tunnel URIs stay
    encrypted in the database and only a masked marker is returned.
    """
    sections: dict[str, Any] = {"errors": {}}

    def read(name: str, reader, default):
        """One broken panel must never blank the whole console."""
        try:
            return reader()
        except Exception as exc:  # noqa: BLE001
            sections["errors"][name] = f"{type(exc).__name__}: {exc}"[:200]
            return default

    def credentials() -> list[dict[str, Any]]:
        # Never expose ``api_hash_masked``-style keys: a generic hash marker is
        # the only secret-shaped value the JSON carries.
        return [
            {
                "id": row["id"],
                "label": row["label"],
                "api_id": row["api_id"],
                "hash": "••••••••",
                "enabled": row["enabled"],
                "has_secret": row["has_secret"],
            }
            for row in app.api_credentials.list_credentials()
        ]

    def bots() -> list[dict[str, Any]]:
        rows = app.bots.list_bots()
        for row in rows:
            row["admin_ids"] = app.bot_admins.list_ids(int(row["id"]))
        return rows

    readers = {
        "bots": (bots, []),
        "api_credentials": (credentials, []),
        "tunnels": (lambda: app.tunnel_profiles.list_profiles(), []),
        "sessions": (lambda: app.sessions.list_sessions(), []),
        "plans": (lambda: app.plans.list_plans(), []),
        "customers": (lambda: app.customers.list_overview(), []),
        "moderation_rules": (lambda: app.moderation.rules(), []),
        "moderation_events": (lambda: app.moderation.events(limit=100), []),
        "helpers": (lambda: app.helpers.list_helpers(), []),
        "helper_tasks": (lambda: app.helpers.tasks(limit=100), []),
        "chains": (lambda: app.repetition.list_chains(), []),
        "audit": (lambda: _audit_rows(app, 100), []),
        "deliveries": (lambda: app.recent_deliveries(limit=100), []),
        "gaps": (lambda: app.open_gaps(limit=100), []),
        "links": (lambda: app.links_overview(limit=100), []),
        "unknown": (lambda: app.unknown_rows(limit=100), []),
        "route_sources": (lambda: app.sources_overview(), []),
        "platform_health": (lambda: app.platform_health(), []),
    }
    for name, (reader, default) in readers.items():
        sections[name] = read(name, reader, default)
    sections["route_summary"] = read(
        "route_summary", lambda: app.routes.summary(),
        {"routes": 0, "active_routes": 0, "destinations": 0, "by_platform": {}},
    )

    def sub_bots() -> list[dict[str, Any]]:
        rows = app.sub_bots.list_bots()
        if rows:
            # A restart does not keep threads: bring enabled dispatchers back
            # on the first console read. Failure is reported per row, not fatal.
            app.sub_bots.start_enabled()
        return rows

    from . import ui_preferences

    sections["sub_bots"] = read("sub_bots", sub_bots, [])
    # The builder forms start from the official welcome instead of a blank
    # field, so a new or reset bot never ships an invented greeting.
    from . import sub_bots as sub_bot_template

    sections["sub_bot_defaults"] = {
        "welcome": sub_bot_template.DEFAULT_WELCOME,
        "support_url": sub_bot_template.SUPPORT_URL,
        "branding_version": sub_bot_template.BRANDING_VERSION,
    }
    sections["onboarding"] = read(
        "onboarding",
        lambda: app.onboarding.summary(),
        {"policy": {}, "rows": [], "counts": {}, "total": 0},
    )
    sections["preferences"] = read(
        "preferences", lambda: ui_preferences.load(app.db), {}
    )
    # The Persian labels travel with the data so the browser keeps no table of
    # its own and can never drift from the desktop wording.
    from .fa_labels import labels_payload

    sections["labels"] = labels_payload()

    sections["active_tunnel"] = read(
        "active_tunnel", lambda: app.tunnel_profiles.active_profile(), None
    )
    sections["status"] = read("status", lambda: app.status(), {})
    sections["tunnel"] = read("tunnel", lambda: _cached_tunnel_summary(app), {})
    sections["metrics"] = read("metrics", lambda: app.metrics.snapshot(24), {})
    sections["ai_assistant"] = read(
        "ai_assistant", lambda: app.ai_assistant.public(), {}
    )

    def destinations() -> tuple[list[dict[str, Any]], dict[str, int]]:
        return _destination_rows(app)

    rows, counts = read("destinations", destinations, ([], {}))
    sections["destinations"] = rows
    sections["destination_counts"] = counts

    def review() -> list[dict[str, Any]]:
        return [
            {
                "id": row[0],
                "status": row[1],
                "destination": row[2],
                "error_text": row[3],
                "message": row[4],
            }
            for row in app.review_rows(limit=200)
        ]

    sections["review"] = read("review", review, [])

    def publish_routes() -> dict[str, Any]:
        return {
            "routes": app.publish_routes_overview(),
            "engines": app.platform_health(),
            "summary": app.routes.summary(),
        }

    sections["publish_routes"] = read(
        "publish_routes", publish_routes,
        {"routes": [], "engines": [], "summary": {}},
    )
    sections["queue"] = (sections["status"] or {}).get("queue", {})
    sections["queue_lag"] = (sections["status"] or {}).get("queue_lag", {})

    def membership() -> dict[str, Any]:
        from .membership_center import membership_payload

        return membership_payload(app, {"view": ["summary"]})

    # Phase 4 counters ride with the console snapshot so the overview KPIs are
    # correct on the first paint; the six detail pages load on demand.
    sections["membership"] = read("membership", membership, {})
    return sections


def _audit_rows(app: App, limit: int = 100) -> list[dict[str, Any]]:
    rows = app.audit_rows(limit=limit)
    for row in rows:
        row["created_at"] = str(row.get("created_at") or "")
        row.setdefault("customer_id", None)
        row.setdefault("previous_value", "")
        row.setdefault("new_value", "")
        row["detail"] = row.get("detail") or "{}"
    return rows


def _command_center(app: App) -> dict[str, Any]:
    status = app.status()
    rows, counts = _destination_rows(app)
    review = app.review_rows(limit=200)
    unknown = app.unknown_rows(limit=120)
    tunnel = _cached_tunnel_summary(app)
    return {
        "status": status,
        "pipeline": _pipeline(app, status, counts),
        "destinations": rows,
        "destination_counts": counts,
        "review": {
            "count": int(status.get("queue", {}).get("needs_manager_review") or len(review)),
            "rows": [
                {
                    "id": row[0],
                    "status": row[1],
                    "destination": row[2],
                    "error_text": row[3],
                    "message": row[4],
                }
                for row in review
            ],
        },
        "unknown": {"count": len(unknown), "rows": unknown[:60]},
        "tunnel": tunnel,
        "session": _session_summary(app),
        "telemetry": _telemetry(app),
        "console": _console_payload(app),
        "generated_at": utcnow().isoformat(),
    }


# ------------------------------------------------------------------- login


class TelegramLoginFlow:
    """Step-by-step Telethon login driven by the UI.

    A GUI action must never wait on a hidden ``input()`` prompt, so the phone
    number, the code and the two-step password are supplied as separate calls.
    Nothing here is logged or returned except the account id, name, username
    and a masked phone number.
    """

    def __init__(self, config, api_credentials=None) -> None:
        self.config = config
        # Optional encrypted owner credential; the login form never asks for
        # api_id/api_hash. The first enabled pair is used automatically.
        self.api_credentials = api_credentials
        self._answers: queue.Queue[dict[str, Any]] = queue.Queue()
        self._lock = threading.Lock()
        self.state = "idle"
        self.message = ""
        self.result: dict[str, Any] | None = None

    def snapshot(self) -> dict[str, Any]:
        return {"state": self.state, "message": self.message, "account": self.result}

    def start(self, phone: str = "") -> None:
        from .platforms import telegram_session

        self._api_pair = None
        if self.api_credentials is not None:
            self._api_pair = self.api_credentials.default_secret()
        if not telegram_session.is_configured(self.config) and self._api_pair is None:
            raise ValueError(
                "اعتبارنامهٔ API فعالی ثبت نشده است؛ مدیر باید یک‌بار آن را اضافه کند"
            )
        number = (phone or getattr(self.config.telegram, "user_phone", "") or "").strip()
        if len("".join(ch for ch in number if ch.isdigit())) < 8:
            raise ValueError("شماره تلفن معتبر وارد کنید")
        with self._lock:
            if self.state in {"starting", "code", "password"}:
                raise ValueError("یک ورود در جریان است؛ ابتدا آن را لغو کنید")
            self.state = "starting"
            self.message = "در حال ارسال کد ورود…"
            self.result = None
            self._answers = queue.Queue()
            threading.Thread(
                target=self._run, args=(number,), name="mpp-login", daemon=True
            ).start()

    def submit(self, code: str = "", password: str = "") -> None:
        with self._lock:
            if self.state not in {"code", "password"}:
                raise ValueError("درخواست ورود فعالی وجود ندارد")
            state = self.state
        if state == "code":
            if not str(code or "").strip():
                raise ValueError("کد ورود را وارد کنید")
            self._answers.put({"code": str(code).strip()})
        else:
            if not str(password or ""):
                raise ValueError("رمز دو مرحله‌ای را وارد کنید")
            self._answers.put({"password": str(password)})

    def cancel(self) -> None:
        self._answers.put({"cancel": True})

    def _run(self, phone: str) -> None:
        from .platforms import telegram_session

        answers = self._answers

        async def flow() -> None:
            client = telegram_session.build_client(
                self.config, api_pair=getattr(self, "_api_pair", None)
            )
            try:
                await client.connect()
                sent = await client.send_code_request(phone)
                self.state = "code"
                self.message = f"کد ورود به {telegram_session.mask_phone(phone)} ارسال شد"
                answer = await asyncio.to_thread(answers.get, True, 600)
                if answer.get("cancel"):
                    raise ValueError("ورود توسط مدیر لغو شد")
                try:
                    await client.sign_in(
                        phone=phone,
                        code=str(answer.get("code") or ""),
                        phone_code_hash=sent.phone_code_hash,
                    )
                except Exception as exc:  # 2FA is the normal branch
                    if type(exc).__name__ != "SessionPasswordNeededError":
                        raise
                    self.state = "password"
                    self.message = "رمز دو مرحله‌ای (Two-Step) را وارد کنید"
                    answer = await asyncio.to_thread(answers.get, True, 600)
                    if answer.get("cancel"):
                        raise ValueError("ورود توسط مدیر لغو شد")
                    await client.sign_in(password=str(answer.get("password") or ""))
                if not await client.is_user_authorized():
                    raise ValueError("ورود کامل نشد؛ سشن مجاز نیست")
                info = await telegram_session._describe(client)
                account_id = telegram_session.ensure_account_row(self.config, info)
                self.result = {
                    "account_id": account_id,
                    "name": info.get("name", ""),
                    "username": info.get("username", ""),
                    "phone_masked": info.get("phone_masked", ""),
                }
                self.state = "done"
                self.message = "ورود انجام شد؛ اکانت شخصی ثبت شد"
            finally:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001, S110 - a dead socket is not fatal
                    log.debug("flow: ignored error", exc_info=True)
                    pass

        try:
            asyncio.run(flow())
        except Exception as exc:  # noqa: BLE001 - report to the owner, never crash
            self.state = "error"
            self.message = f"{type(exc).__name__}: {exc}"[:300]


# ------------------------------------------------------------------- actions


def _action_add_bot(record: dict[str, Any], app: App) -> dict[str, Any]:
    from .platforms import telegram_joiner

    config = app.config
    bot_username = (config.telegram.bot_username or "").strip().lstrip("@")
    if not bot_username:
        raise ValueError("نام کاربری ربات در تنظیمات ثبت نشده است")
    if _personal_account(app) is None:
        raise ValueError("اکانت شخصی ثبت نشده؛ ابتدا با شماره مجازی وارد شوید")
    targets = _parked_targets(app, PARKED_CODES)
    if not targets:
        return {"targets": 0, "added": 0, "note": "هیچ گروه پارک‌شده‌ای وجود ندارد"}
    record["lines"].append(f"{len(targets)} گروه نیازمند عضویت ربات پیدا شد")
    joiner = telegram_joiner.build(
        config,
        bot_username=bot_username,
        allow_prompt=False,
        action_delay=float(getattr(config.scheduler, "min_seconds_between_sends", 20) or 20),
    )
    results = asyncio.run(
        joiner.add_bot_to_ids(
            [row["external_id"] for row in targets],
            phone=str(getattr(config.telegram, "user_phone", "") or ""),
        )
    )
    added = 0
    for result in results:
        if result.get("bot_added"):
            added += 1
        app.state.audit(
            "gui",
            "add_bot_to_group",
            "destination",
            None,
            {
                "external_id": result.get("external_id"),
                "bot": bot_username,
                "added": bool(result.get("bot_added")),
                "note": str(result.get("note") or "")[:160],
            },
        )
        record["lines"].append(
            f"{result.get('external_id')}: {'افزوده شد' if result.get('bot_added') else 'ناموفق'}"
        )
    return {"targets": len(results), "added": added}


def _action_switch_to_user(
    app: App, destination_id: int | None = None
) -> dict[str, Any]:
    """Move parked destinations to the personal account and requeue deliveries."""
    from .platforms.telegram_session import is_configured, session_file

    user = _personal_account(app)
    if user is None:
        raise ValueError("اکانت شخصی ثبت نشده؛ ابتدا با شماره مجازی وارد شوید")
    if user.get("flood_until") is not None and user["flood_until"] > utcnow():
        raise ValueError("اکانت شخصی داخل پنجره FloodWait است؛ هیچ تغییری انجام نشد")
    if not is_configured(app.config) or not session_file(app.config).exists():
        raise ValueError("سشن شخصی آماده نیست؛ ابتدا ورود را کامل کنید")

    targets = _parked_targets(app, PARKED_CODES)
    if destination_id is not None:
        targets = [row for row in targets if row["id"] == int(destination_id)]
    ids = [row["id"] for row in targets]
    if not ids:
        return {"destinations": 0, "requeued": 0, "account_id": user["id"]}

    with app.db.session() as session:
        destinations = session.query(Destination).filter(Destination.id.in_(ids)).all()
        for destination in destinations:
            destination.assigned_account_id = user["id"]
        requeued = (
            session.query(Delivery)
            .filter(
                Delivery.destination_id.in_(ids),
                Delivery.status == "needs_manager_review",
                Delivery.last_error_code.in_(list(PARKED_CODES)),
            )
            .update(
                {
                    Delivery.status: "pending",
                    Delivery.not_before: None,
                    Delivery.last_error_code: None,
                    Delivery.last_error_text: None,
                    Delivery.error_class: None,
                    Delivery.updated_at: utcnow(),
                },
                synchronize_session=False,
            )
        )
        session.commit()
    for row in targets:
        try:
            app.delivery.invalidate_permission(
                row["external_id"], "telegram", "user", user["id"]
            )
        except Exception as exc:  # noqa: BLE001 - cache invalidation is best effort
            log.debug("permission cache not invalidated: %s", type(exc).__name__)
    app.state.audit(
        "gui",
        "switch_destinations_to_user",
        "account",
        user["id"],
        {"destinations": len(ids), "requeued": int(requeued or 0)},
    )
    return {
        "destinations": len(ids),
        "requeued": int(requeued or 0),
        "account_id": user["id"],
        "account_label": user["label"],
    }


def _action_recheck(record: dict[str, Any], app: App) -> dict[str, Any]:
    record["lines"].append("در حال پرسش مجدد وضعیت مقاصد پارک‌شده…")
    report = asyncio.run(app.recheck_review_deliveries(limit=500, dry_run=False))
    requeued = report.get("requeued") or report.get("requeued_count") or 0
    record["lines"].append(f"{requeued} مرسوله به صف بازگشت")
    return report


def _action_tunnel_test(record: dict[str, Any], app: App) -> dict[str, Any]:
    from .tunnel.probe import run_test

    record["lines"].append("آزمون فقط‌خواندنی: getMe روی Bot API و سشن شخصی")
    return run_test(app.config)


def _action_session_check(record: dict[str, Any], app: App) -> dict[str, Any]:
    from .platforms import telegram_session

    record["lines"].append("بررسی زنده مجوز سشن شخصی…")
    state = telegram_session.status(app.config)
    payload = asdict(state)
    payload.pop("path", None)
    return payload


class DashboardServer:
    """Local-only Persian command center with token-guarded read/write API."""

    COOKIE_NAME = "mpp_session"

    def __init__(
        self,
        app: App,
        host: str = "127.0.0.1",
        port: int = 8765,
        *,
        access_token: str | None = None,
        require_heartbeat: bool = False,
        max_workers: int | None = None,
    ) -> None:
        self.app = app
        self.host = host
        self.port = port
        self.require_heartbeat = bool(require_heartbeat)
        if max_workers is None:
            try:
                max_workers = int(os.environ.get("MPP_WEB_MAX_WORKERS", "8"))
            except ValueError:
                max_workers = 8
        self.max_workers = max(1, min(32, int(max_workers)))
        configured = (
            access_token
            if access_token is not None
            else os.environ.get("MPP_WEB_TOKEN", "")
        )
        self.access_token = str(configured or "").strip()
        if not is_loopback_host(host) and not self.access_token:
            raise ValueError(
                "MPP_WEB_TOKEN is required when the web console binds to a "
                "non-loopback address"
            )
        if self.access_token and len(self.access_token) < 16:
            raise ValueError("MPP_WEB_TOKEN must be at least 16 characters")
        # Loopback without a configured token keeps the original local-only
        # flow (random session cookie set on first visit). Any non-loopback
        # bind, or an explicit token, requires signing in at /login first.
        self.token = self.access_token or secrets.token_urlsafe(24)
        self._login_lock = threading.Lock()
        self._login_failures: list[float] = []
        # The token is never rendered into the page: it is delivered once as an
        # HttpOnly cookie, so a screenshot or a shared HTML dump cannot leak it.
        app.register_secret(self.token)
        # Single-instance control channel: a focus token (from the owner-only
        # lock file) may only ping and raise the existing window; it can never
        # read or write operational data.
        self.instance_token = ""
        self.on_focus: Callable[[], dict[str, Any]] | None = None
        self.actual_port = int(port)
        self._server: BoundedThreadingHTTPServer | None = None
        self._tasks: dict[str, dict[str, Any]] = {}
        self._tasks_lock = threading.Lock()
        self.login = TelegramLoginFlow(app.config, app.api_credentials)

    # ----------------------------------------------------------- task runner

    def _start_task(self, name: str, fn: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
        task_id = secrets.token_hex(8)
        record: dict[str, Any] = {
            "id": task_id,
            "name": name,
            "state": "running",
            "started_at": utcnow().isoformat(),
            "lines": [],
            "result": None,
            "error": "",
        }
        with self._tasks_lock:
            self._tasks[task_id] = record
            if len(self._tasks) > 10:
                for stale in sorted(
                    self._tasks, key=lambda key: self._tasks[key]["started_at"]
                )[:-10]:
                    self._tasks.pop(stale, None)

        def run() -> None:
            try:
                record["result"] = fn(record)
                record["state"] = "done"
            except Exception as exc:  # the UI reports the failure
                message, detail = _task_error(exc)
                record["state"] = "error"
                record["error"] = message[:400]
                record["error_type"] = type(exc).__name__
                log.warning("task %s failed: %s", name, detail)
                log.debug("task %s detail", name, exc_info=True)

        threading.Thread(target=run, name=f"mpp-task-{name}", daemon=True).start()
        return record

    def _task(self, task_id: str) -> dict[str, Any] | None:
        with self._tasks_lock:
            return self._tasks.get(task_id)

    # ---------------------------------------------------------- login guard

    def login_blocked(self) -> bool:
        now = time.time()
        with self._login_lock:
            self._login_failures = [
                stamp for stamp in self._login_failures
                if now - stamp < _LOGIN_WINDOW_SECONDS
            ]
            return len(self._login_failures) >= _LOGIN_MAX_FAILURES

    def record_login_failure(self) -> None:
        with self._login_lock:
            self._login_failures.append(time.time())
            if len(self._login_failures) > _LOGIN_MAX_FAILURES * 2:
                self._login_failures = self._login_failures[-_LOGIN_MAX_FAILURES:]

    def clear_login_failures(self) -> None:
        with self._login_lock:
            self._login_failures.clear()

    # ------------------------------------------------------------- handler

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            # A slow client must release its worker slot instead of holding
            # a thread forever.
            timeout = 15

            def _send(self, status: int, content_type: str, body: bytes,
                      extra: dict[str, str] | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data:; "
                    "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                    "form-action 'self'",
                )
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, payload: Any, status: int = 200) -> None:
                body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                self._send(status, "application/json; charset=utf-8", body)

            def _html(self, status: int, page: str, extra: dict[str, str] | None = None) -> None:
                self._send(
                    status,
                    "text/html; charset=utf-8",
                    page.encode("utf-8"),
                    extra,
                )

            def _login(self, status: int = 401, error: str = "") -> None:
                self._html(status, login_page(error))

            def _redirect(self, location: str, extra: dict[str, str] | None = None) -> None:
                headers = {"Location": location}
                headers.update(extra or {})
                self._send(303, "text/plain; charset=utf-8", b"", headers)

            def _asset(self, name: str) -> None:
                if name not in ASSET_NAMES:
                    self._json({"error": "not found"}, 404)
                    return
                path = _assets_dir() / f"{name}.png"
                if not path.is_file():
                    self._json({"error": "not found"}, 404)
                    return
                body = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _favicon(self, as_ico: bool = True) -> None:
                """The application icon, so the browser tab shows the real logo."""
                name, content_type = (
                    ("app.ico", "image/x-icon") if as_ico else ("app.png", "image/png")
                )
                path = _assets_dir() / name
                if not path.is_file():
                    self._json({"error": "not found"}, 404)
                    return
                body = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _get_payload(self, path: str, query: dict[str, list[str]]) -> Any:
                app = server.app
                limit = int(query.get("limit", ["50"])[0])
                if path == "/api/status":
                    return app.status()
                if path == "/api/command-center":
                    return _command_center(app)
                if path == "/api/console":
                    return _console_payload(app)
                if path == "/api/membership":
                    # Phase 4: the membership command center reads only stored
                    # rows and never takes a Bot API call on a GET.
                    from .membership_center import membership_payload

                    return membership_payload(app, query)
                if path == "/api/queue":
                    return app.queue_lag()
                if path == "/api/review":
                    rows = app.review_rows(limit=limit)
                    return [
                        {
                            "id": row[0],
                            "status": row[1],
                            "destination": row[2],
                            "error_text": row[3],
                            "message": row[4],
                        }
                        for row in rows
                    ]
                if path == "/api/unknown":
                    return app.unknown_rows(limit=limit)
                if path == "/api/deliveries":
                    return app.recent_deliveries(limit=int(query.get("limit", ["100"])[0]))
                if path == "/api/destinations":
                    return app.destinations_overview()
                if path == "/api/capacity":
                    return app.capacity_report().to_dict()
                if path == "/api/gaps":
                    return app.open_gaps(limit=limit)
                if path == "/api/links":
                    return app.links_overview(limit=limit)
                if path == "/api/audit":
                    return app.audit_rows(limit=limit)
                if path == "/api/metrics":
                    return app.metrics.snapshot(24)
                if path == "/api/tunnel":
                    return _tunnel_summary(app)
                if path == "/api/session":
                    return _session_summary(app)
                if path == "/api/login/status":
                    return server.login.snapshot()
                if path == "/api/task":
                    task_id = query.get("id", [""])[0]
                    record = server._task(task_id)
                    if record is None:
                        return {"error": "not found"}
                    return record
                return None

            def _instance_authorized(self) -> bool:
                supplied = self.headers.get("X-MPP-Instance", "") or ""
                expected = server.instance_token
                return bool(supplied and expected) and hmac.compare_digest(
                    supplied, expected
                )

            def _cross_site(self) -> bool:
                """Reject a write whose Origin names another site (CSRF defence)."""
                origin = (self.headers.get("Origin") or "").strip()
                if not origin:
                    return False
                parsed_origin = urlparse(origin)
                host = (self.headers.get("Host") or "").strip().lower()
                return (
                    parsed_origin.scheme not in ("http", "https")
                    or parsed_origin.netloc.lower() != host
                )

            def _authorized(self) -> bool:
                supplied = self.headers.get("X-MPP-Token", "") or ""
                cookie = self.headers.get("Cookie", "") or ""
                for part in cookie.split(";"):
                    name, _, value = part.strip().partition("=")
                    if name == server.COOKIE_NAME:
                        supplied = value
                        break
                # Constant-time comparison: a timing oracle must not help.
                return bool(supplied) and hmac.compare_digest(supplied, server.token)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                if path == "/health":
                    status, payload = health_payload(
                        server.app,
                        require_heartbeat=server.require_heartbeat,
                    )
                    self._json(payload, status)
                    return
                if path == "/login":
                    if not server.access_token or self._authorized():
                        self._redirect("/")
                    else:
                        self._login(200)
                    return
                if path == "/logout":
                    self._redirect(
                        "/login" if server.access_token else "/",
                        {
                            "Set-Cookie": f"{server.COOKIE_NAME}=; Max-Age=0; "
                            "HttpOnly; SameSite=Strict; Path=/"
                        },
                    )
                    return
                if path == "/":
                    if server.access_token and not self._authorized():
                        self._login(401)
                        return
                    body = HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header(
                        "Content-Security-Policy",
                        "default-src 'self'; img-src 'self' data:; "
                        "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                        "form-action 'self'",
                    )
                    self.send_header(
                        "Set-Cookie",
                        f"{server.COOKIE_NAME}={server.token}; "
                        "HttpOnly; SameSite=Strict; Path=/",
                    )
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path in ("/favicon.ico", "/favicon.png", "/apple-touch-icon.png"):
                    self._favicon(as_ico=path.endswith(".ico"))
                    return
                if path.startswith("/assets/"):
                    self._asset(path.rsplit("/", 1)[-1].removesuffix(".png"))
                    return
                if path == "/metrics":
                    if server.access_token and not self._authorized():
                        self._json({"error": "forbidden"}, 403)
                        return
                    self._send(
                        200,
                        "text/plain; charset=utf-8",
                        server.app.metrics.prometheus(24).encode("utf-8"),
                    )
                    return
                if path == "/api/instance/ping":
                    if not self._instance_authorized():
                        self._json({"error": "forbidden"}, 403)
                        return
                    self._json(
                        {
                            "app": "mpp-gui",
                            "pid": os.getpid(),
                            "port": server.actual_port,
                            "window": True,
                        }
                    )
                    return
                if path.startswith("/api/"):
                    # GET reads private operational data too (customers, audit,
                    # sessions), so they need the same same-origin credential
                    # as every write. /metrics stays public for local scrapers.
                    if not self._authorized():
                        self._json({"error": "forbidden"}, 403)
                        return
                    payload = self._get_payload(path, _parse_query(parsed.query))
                    if payload is None:
                        self._json({"error": "not found"}, 404)
                    else:
                        self._json(payload)
                    return
                self._json({"error": "not found"}, 404)

            def _console_action(self, path: str, data: dict[str, Any]) -> None:
                """The console's write side; every change lands in audit_logs."""
                app = server.app
                action = path.removeprefix("/api/console/")
                actor = str(data.get("actor") or "manager")
                try:
                    if action == "select-groups":
                        result = app.customers.select_customer_destinations(
                            int(data["customer_id"]),
                            [int(value) for value in data.get("destination_ids") or []],
                            actor=actor,
                        )
                    elif action == "credits":
                        result = app.customers.adjust_credits(
                            int(data["customer_id"]), int(data["delta"]),
                            reason=str(data.get("reason") or ""), actor=actor,
                        )
                    elif action == "daily-quota":
                        result = app.customers.set_customer_daily_quota(
                            int(data["customer_id"]), int(data["quota"]),
                            enabled=bool(data.get("enabled", True)), actor=actor,
                        )
                    elif action == "customer-status":
                        result = app.customers.set_customer_status(
                            int(data["customer_id"]), str(data["status"]), actor=actor,
                        )
                    elif action == "rename-customer":
                        result = app.customers.set_display_name(
                            int(data["customer_id"]), str(data.get("name") or ""),
                            actor=actor,
                        )
                    elif action == "plan":
                        result = app.customers.change_subscription_plan(
                            int(data["customer_id"]), str(data["plan_code"]), actor=actor,
                        )
                    elif action == "extend":
                        result = app.customers.extend_subscription(
                            int(data["customer_id"]), int(data.get("days", 30)), actor=actor,
                        )
                    elif action == "save-plan":
                        result = app.plans.save(
                            str(data["code"]), name=data.get("name"),
                            group_limit=int(data["group_limit"]),
                            price_toman=int(data.get("price_toman") or 0),
                            actor=actor,
                        )
                    elif action == "add-bot":
                        result = app.bots.add(str(data.get("name") or ""), str(data["token"]))
                    elif action == "sub-bot-create":
                        result = app.sub_bots.create(
                            str(data.get("name") or ""), str(data["token"])
                        )
                    elif action == "sub-bot-save":
                        result = app.sub_bots.save(
                            int(data["account_id"]), data.get("config") or {}
                        )
                    elif action == "sub-bot-toggle":
                        result = app.sub_bots.set_enabled(
                            int(data["account_id"]), bool(data.get("enabled", True))
                        )
                    elif action == "sub-bot-ai-toggle":
                        result = app.sub_bots.set_ai_enabled(
                            int(data["account_id"]), bool(data.get("enabled", True))
                        )
                    elif action == "sub-bot-remove":
                        result = {
                            "removed": app.sub_bots.remove(int(data["account_id"]))
                        }
                    elif action == "sub-bot-branding-sync":
                        result = app.sub_bots.sync_branding()
                    elif action == "sub-bot-profile-apply":
                        result = app.sub_bots.apply_profile()
                    elif action == "sub-bot-start-all":
                        result = app.sub_bots.run_enabled()
                    elif action == "ui-preferences":
                        from . import ui_preferences

                        result = ui_preferences.save(
                            app.db, data.get("preferences") or {}
                        )
                    elif action == "toggle-bot":
                        result = app.bots.toggle(int(data["account_id"]), bool(data.get("enabled", True)))
                    elif action == "verify-bot":
                        result = app.bots.verify(int(data["account_id"]))
                    elif action == "remove-bot":
                        result = {"removed": app.bots.remove(int(data["account_id"]))}
                    elif action == "bot-admin-add":
                        result = app.bot_admins.add(
                            int(data["account_id"]),
                            str(data.get("telegram_user_id") or ""),
                            actor=actor,
                        )
                    elif action == "bot-admin-remove":
                        result = {
                            "removed": app.bot_admins.remove(
                                int(data["account_id"]),
                                str(data.get("telegram_user_id") or ""),
                                actor=actor,
                            )
                        }
                    elif action == "api-credential":
                        result = app.api_credentials.add(
                            str(data["label"]), int(data["api_id"]), str(data["api_hash"])
                        )
                        # One owner-level pair serves every customer login: use it
                        # immediately instead of waiting for a restart.
                        app.apply_stored_api_pair()
                    elif action == "remove-api-credential":
                        result = {
                            "removed": app.api_credentials.delete(int(data["credential_id"]))
                        }
                    elif action == "tunnel":
                        result = app.tunnel_profiles.save(
                            str(data.get("name") or ""), str(data["uri"]),
                            auto_connect=bool(data.get("auto_connect", True)),
                        )
                    elif action == "tunnel-core-install":
                        result = app.tunnel.install_core()
                    elif action == "tunnel-import":
                        result = app.tunnel_profiles.import_many(
                            str(data.get("text") or ""), actor=actor
                        )
                    elif action == "destination-import":
                        result = app.import_destinations(
                            str(data.get("text") or ""),
                            int(data.get("account_id") or 0) or None,
                        )
                    elif action == "tunnel-select":
                        result = app.tunnel_profiles.select_active(int(data["profile_id"]))
                    elif action == "tunnel-remove":
                        result = {"removed": app.tunnel_profiles.delete(int(data["profile_id"]))}
                    elif action == "tunnel-connect":
                        result = app.tunnel_profiles.connect_active()
                    elif action == "tunnel-disconnect":
                        result = app.tunnel_profiles.disconnect()
                    elif action == "tunnel-test":
                        result = app.tunnel_profiles.test_active()
                    elif action == "ai-save":
                        ai = app.ai_assistant
                        if str(data.get("api_key") or "").strip():
                            ai.set_api_key(str(data["api_key"]).strip(), actor=actor)
                        if str(data.get("base_url") or "").strip():
                            ai.set_base_url(str(data["base_url"]).strip(), actor=actor)
                        if str(data.get("model_name") or "").strip():
                            ai.set_model(str(data["model_name"]).strip(), actor=actor)
                        result = ai.public()
                    elif action == "ai-test":
                        result = asyncio.run(app.ai.test_connection()).as_dict()
                    elif action == "ai-chat":
                        from .ai.healer import HealerChat

                        result = HealerChat(app).ask(
                            str(data.get("message") or ""),
                            [
                                {"role": str(item.get("role") or ""),
                                 "content": str(item.get("content") or "")}
                                for item in (data.get("history") or [])
                                if isinstance(item, dict)
                            ][-6:],
                        )
                    elif action == "moderation-rule":
                        result = app.moderation.toggle_rule(
                            int(data["rule_id"]), bool(data.get("enabled", True))
                        )
                    elif action == "moderation-event":
                        result = {
                            "reviewed": app.moderation.review(
                                int(data["event_id"]), actor=actor
                            )
                        }
                    elif action == "helper":
                        result = app.helpers.register(
                            str(data["telegram_user_id"]),
                            username=str(data.get("username") or ""),
                            full_name=str(data.get("full_name") or ""),
                        )
                    elif action == "helper-assign":
                        result = app.helpers.assign_batch(int(data["helper_id"]))
                    elif action == "chain":
                        result = app.repetition.create_chain(
                            int(data["customer_id"]), str(data.get("name") or "زنجیره"),
                            interval_minutes=int(data.get("interval_minutes", 15)),
                        )
                    elif action == "chain-message":
                        result = app.repetition.add_message(
                            int(data["chain_id"]), text=str(data.get("text") or "")
                        )
                    elif action == "chain-run":
                        result = app.repetition.run_cycle(int(data["chain_id"]))
                    elif action == "onboarding-policy":
                        result = app.onboarding.set_policy(
                            chat_ref=str(data.get("chat_ref") or ""),
                            verifier_account_id=int(data.get("verifier_account_id") or 0),
                            enabled=bool(data.get("enabled", False)),
                            actor=actor,
                        )
                    elif action == "onboarding-telegram-id":
                        result = app.onboarding.set_telegram_user_id(
                            int(data["customer_id"]),
                            str(data.get("telegram_user_id") or ""),
                            username=str(data.get("username") or ""),
                            actor=actor,
                        )
                    elif action == "onboarding-consent":
                        result = app.onboarding.record_consent(
                            int(data["customer_id"]), actor=actor
                        )
                    elif action == "onboarding-bot":
                        result = app.onboarding.submit_bot(
                            int(data["customer_id"]),
                            int(data["slot"]),
                            str(data.get("token") or ""),
                            actor=actor,
                        )
                    elif action == "onboarding-revoke":
                        result = app.onboarding.revoke_bot(
                            int(data["customer_id"]), int(data["slot"]), actor=actor
                        )
                    elif action == "onboarding-reverify":
                        result = app.onboarding.reverify_bot(
                            int(data["customer_id"]), int(data["slot"]), actor=actor
                        )
                    elif action == "onboarding-check":
                        result = app.onboarding.check_channel(
                            int(data["customer_id"]), actor=actor
                        )
                    elif action == "onboarding-destination":
                        result = app.onboarding.check_destination(
                            int(data["customer_id"]),
                            int(data.get("slot") or 1),
                            str(data.get("chat_ref") or ""),
                            actor=actor,
                        )
                    elif action == "onboarding-verify-all":
                        result = app.onboarding.verify_all(actor=actor)
                    elif action == "session-register":
                        # Choosing a credential is optional: without one the
                        # owner's single app pair is used, so a customer login
                        # never needs api_id/api_hash.
                        chosen = data.get("credential_id")
                        result = app.sessions.register(
                            str(data["label"]),
                            credential_id=int(chosen) if chosen else None,
                            tunnel_profile_id=(
                                int(data["tunnel_profile_id"])
                                if data.get("tunnel_profile_id")
                                else None
                            ),
                            phone=str(data.get("phone") or ""),
                            actor=actor,
                        )
                    elif action == "session-credential":
                        result = app.sessions.attach_credential(
                            int(data["account_id"]),
                            int(data["credential_id"]),
                            actor=actor,
                        )
                    elif action == "session-tunnel":
                        result = app.sessions.attach_tunnel(
                            int(data["account_id"]),
                            int(data["tunnel_profile_id"])
                            if data.get("tunnel_profile_id")
                            else None,
                            actor=actor,
                        )
                    elif action == "session-toggle":
                        result = app.sessions.set_enabled(
                            int(data["account_id"]), bool(data.get("enabled", True)),
                            actor=actor,
                        )
                    elif action == "session-check":
                        record = server._start_task(
                            "session-check",
                            lambda _rec: asyncio.run(
                                app.sessions.check(int(data["account_id"]))
                            ),
                        )
                        self._json({"ok": True, "task": record["id"]})
                        return
                    elif action == "session-logout":
                        record = server._start_task(
                            "session-logout",
                            lambda _rec: asyncio.run(
                                app.sessions.logout(
                                    int(data["account_id"]),
                                    revoke=bool(data.get("revoke", True)),
                                )
                            ),
                        )
                        self._json({"ok": True, "task": record["id"]})
                        return
                    elif action == "route-create":
                        result = app.routes.create(
                            str(data.get("title") or ""),
                            source_id=(
                                int(data["source_id"])
                                if data.get("source_id") else None
                            ),
                            source_channel=str(data.get("source_channel") or ""),
                            customer_id=(
                                int(data["customer_id"])
                                if data.get("customer_id") else None
                            ),
                            publication_type=str(
                                data.get("publication_type") or "channel_post"
                            ),
                            enabled=bool(data.get("enabled", True)),
                            actor=actor,
                        )
                    elif action == "route-update":
                        result = app.routes.update(
                            int(data["route_id"]),
                            title=data.get("title"),
                            enabled=bool(data.get("enabled", True)),
                            publication_type=data.get("publication_type"),
                        )
                    elif action == "route-toggle":
                        result = app.toggle_publish_route(
                            int(data["route_id"]),
                            bool(data.get("enabled", True)),
                            actor=actor,
                        )
                    elif action in {"route-delete", "route-remove"}:
                        result = {
                            "removed": app.routes.delete(
                                int(data["route_id"]), actor=actor
                            )
                        }
                    elif action in {"route-destination-add", "route-destination"}:
                        result = app.add_route_destination(
                            int(data["route_id"]),
                            str(data["platform"]),
                            str(data.get("destination_type") or "channel"),
                            str(data["external_id"]),
                            title=str(data.get("title") or ""),
                            actor=actor,
                        )
                    elif action == "route-destination-remove":
                        result = {
                            "removed": app.routes.remove_destination(
                                int(data["route_destination_id"]), actor=actor
                            )
                        }
                    elif action == "route-destination-toggle":
                        result = {
                            "updated": app.routes.set_destination_enabled(
                                int(data["route_destination_id"]),
                                bool(data.get("enabled", True)),
                                actor=actor,
                            )
                        }
                    elif action in {"route-refresh", "route-health"}:
                        result = {"updated": app.routes.refresh_health()}
                    elif action == "membership-health-scan":
                        # A real read-only pass over 15 groups x 7 bots takes
                        # minutes: run it as a task and let the panel poll.
                        from .membership_center import membership_action

                        record = server._start_task(
                            "membership-health-scan",
                            lambda _rec: membership_action(
                                app, action, data, actor=actor
                            ),
                        )
                        self._json({"ok": True, "task": record["id"]})
                        return
                    elif action.startswith("membership-"):
                        from .membership_center import membership_action

                        result = membership_action(
                            app, action, data, actor=actor
                        )
                    else:
                        self._json({"error": "not found"}, 404)
                        return
                except (KeyError, TypeError, ValueError) as exc:
                    self._json({"ok": False, "error": str(exc) or type(exc).__name__}, 400)
                    return
                except Exception as exc:  # noqa: BLE001 - no secret ever leaves here
                    self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                    return
                self._json({"ok": True, "result": result})

            def _post_action(self, path: str, data: dict[str, Any]) -> None:
                app = server.app
                config = app.config
                if path.startswith("/api/console/"):
                    self._console_action(path, data)
                    return
                if path == "/api/helper/claim":
                    # Owner PC helper: one atomic lease per heavy download task.
                    from .coordination import claim_helper_task

                    task = claim_helper_task(
                        app.db,
                        str(data.get("worker") or "pc"),
                        lease_seconds=int(
                            getattr(config.coordination, "claim_lease_seconds", 180)
                        ),
                    )
                    self._json({"ok": True, "task": task})
                    return
                if path == "/api/helper/result":
                    from .coordination import finish_helper_task

                    updated = finish_helper_task(
                        app.db,
                        int(data.get("id") or 0),
                        ok=bool(data.get("ok")),
                        size_bytes=int(data.get("size_bytes") or 0),
                        error=str(data.get("error") or ""),
                    )
                    self._json({"ok": True, "updated": updated})
                    return
                if path == "/api/approve":
                    ok = app.approve_delivery(
                        int(data["id"]), approve=bool(data.get("approve", True))
                    )
                    self._json({"ok": ok})
                    return
                if path == "/api/resolve-unknown":
                    ok = app.resolve_unknown_delivery(
                        int(data["id"]),
                        str(data["decision"]),
                        remote_id=str(data.get("remote_id", "")),
                    )
                    self._json({"ok": ok})
                    return
                if path == "/api/global-stop":
                    app.set_global_stop(bool(data.get("stop", True)))
                    self._json({"ok": True, "global_stop": app.state.is_global_stop()})
                    return
                if path == "/api/toggle-destination":
                    ok = app.toggle_destination(
                        int(data["id"]), bool(data.get("enabled", True))
                    )
                    self._json({"ok": ok})
                    return
                if path == "/api/resolve-gap":
                    ok = app.resolve_gap(int(data["id"]))
                    self._json({"ok": ok})
                    return
                if path == "/api/backup":
                    record = app.create_backup("manual")
                    self._json({"ok": True, **record})
                    return
                if path == "/api/demo":
                    if not config.mock_mode:
                        self._json({"error": "demo only allowed in mock_mode"}, 400)
                        return
                    count = max(1, min(20, int(data.get("count", 3))))
                    album = max(0, min(10, int(data.get("album", 0))))
                    rows = asyncio.run(app.run_demo(count=count, album=album))
                    pub = sum(1 for r in rows if r["status"] == "published")
                    self._json({"ok": True, "published": pub, "total": len(rows)})
                    return
                if path == "/api/tunnel/start":
                    from .tunnel import TunnelManager

                    result = TunnelManager(config).start()
                    self._json(
                        {
                            "ok": bool(result.get("started")),
                            "started": bool(result.get("started")),
                            "message": (
                                f"listener آماده: {result.get('listener')}"
                                if result.get("started")
                                else f"تونل شروع نشد: {result.get('reason') or 'دلیل نامشخص'}"
                            ),
                        }
                    )
                    return
                if path == "/api/tunnel/stop":
                    from .tunnel import TunnelManager

                    result = TunnelManager(config).stop()
                    self._json(
                        {
                            "ok": True,
                            "stopped": bool(result.get("stopped")),
                            "message": (
                                "هسته تونل متوقف شد"
                                if result.get("stopped")
                                else "چیزی برای توقف نبود"
                            ),
                        }
                    )
                    return
                if path == "/api/actions/tunnel-test":
                    record = server._start_task(
                        "tunnel-test", lambda rec: _action_tunnel_test(rec, app)
                    )
                    self._json({"ok": True, "task": record["id"]})
                    return
                if path == "/api/actions/session-check":
                    record = server._start_task(
                        "session-check", lambda rec: _action_session_check(rec, app)
                    )
                    self._json({"ok": True, "task": record["id"]})
                    return
                if path == "/api/destinations/switch":
                    result = _action_switch_to_user(app, int(data["id"]))
                    self._json({"ok": True, **result})
                    return
                if path == "/api/actions/switch-to-user":
                    result = _action_switch_to_user(app)
                    self._json({"ok": True, **result})
                    return
                if path == "/api/actions/add-bot":
                    record = server._start_task(
                        "add-bot", lambda rec: _action_add_bot(rec, app)
                    )
                    self._json({"ok": True, "task": record["id"]})
                    return
                if path == "/api/actions/recheck":
                    record = server._start_task(
                        "recheck", lambda rec: _action_recheck(rec, app)
                    )
                    self._json({"ok": True, "task": record["id"]})
                    return
                if path == "/api/login/start":
                    server.login.start(str(data.get("phone") or ""))
                    self._json({"ok": True, **server.login.snapshot()})
                    return
                if path == "/api/login/code":
                    server.login.submit(
                        code=str(data.get("code") or ""),
                        password=str(data.get("password") or ""),
                    )
                    self._json({"ok": True, **server.login.snapshot()})
                    return
                if path == "/api/login/cancel":
                    server.login.cancel()
                    self._json({"ok": True})
                    return
                self._json({"error": "not found"}, 404)

            def do_POST(self) -> None:
                path = urlparse(self.path).path
                if path == "/login":
                    # Login is guarded by the secret token itself, so an opaque
                    # Origin (privacy browsers / no-referrer) is safe here.
                    if server.login_blocked():
                        self._login(429, "تلاش‌های ناموفق زیاد بود؛ چند دقیقه بعد دوباره امتحان کن.")
                        return
                    if not server.access_token:
                        self._redirect("/")
                        return
                    try:
                        length = min(int(self.headers.get("Content-Length", "0") or 0), 4096)
                        raw = self.rfile.read(length).decode("utf-8", "replace")
                    except (TypeError, ValueError):
                        raw = ""
                    supplied = (parse_qs(raw).get("token") or [""])[0].strip()
                    if supplied and hmac.compare_digest(supplied, server.access_token):
                        server.clear_login_failures()
                        self._redirect(
                            "/",
                            {
                                "Set-Cookie": f"{server.COOKIE_NAME}={server.token}; "
                                "HttpOnly; SameSite=Strict; Path=/"
                            },
                        )
                    else:
                        server.record_login_failure()
                        self._login(401, "توکن دسترسی درست نیست.")
                    return
                if not path.startswith("/api/"):
                    self._json({"error": "not found"}, 404)
                    return
                # Cookie-authenticated writes must come from this page, not
                # from another site that the browser happens to trust.
                if self._cross_site():
                    self._json({"error": "forbidden"}, 403)
                    return
                if path == "/api/instance/focus":
                    if not self._instance_authorized():
                        self._json({"error": "forbidden"}, 403)
                        return
                    result = server.on_focus() if server.on_focus else {"focused": False}
                    self._json({"ok": True, **(result or {})})
                    return
                if not self._authorized():
                    self._json({"error": "forbidden"}, 403)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                try:
                    data = json.loads(self.rfile.read(length) or b"{}")
                    self._post_action(path, data)
                except Exception as exc:  # noqa: BLE001 - a bad action is a 400
                    self._json({"error": str(exc)}, 400)

            def log_message(self, *args) -> None:  # silence
                pass

        return Handler

    def _make_server(self) -> BoundedThreadingHTTPServer:
        return BoundedThreadingHTTPServer(
            (self.host, self.port), self._handler(), max_workers=self.max_workers
        )

    def serve_forever(self) -> None:
        self._server = self._make_server()
        self.actual_port = int(self._server.server_address[1])
        print(f"dashboard: http://{self.host}:{self.actual_port}/", flush=True)
        # The token is never printed by default: printing it puts it in terminal
        # scrollback, screenshots and CI logs. Opt in explicitly when needed.
        if os.environ.get("MPP_DASHBOARD_SHOW_TOKEN") == "1":
            print(f"dashboard token: {self.token}", flush=True)
        else:
            print(
                "dashboard session: opened in the browser as an HttpOnly cookie "
                "(set MPP_DASHBOARD_SHOW_TOKEN=1 to print the token)",
                flush=True,
            )
        try:
            self._server.serve_forever()
        finally:
            self._server.server_close()

    def start_background(self) -> str:
        """Start the server on a daemon thread and return its base URL."""
        self._server = self._make_server()
        port = int(self._server.server_address[1])
        self.actual_port = port
        threading.Thread(
            target=self._server.serve_forever, name="mpp-dashboard", daemon=True
        ).start()
        return f"http://{self.host}:{port}/"

    def shutdown(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


def _parse_query(query: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for part in query.split("&"):
        if not part:
            continue
        key, _, value = part.partition("=")
        result.setdefault(unquote(key), []).append(unquote(value))
    return result
