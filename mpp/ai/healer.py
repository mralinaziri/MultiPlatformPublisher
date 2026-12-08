"""Self-healing diagnostic assistant for the owner (Persian).

The owner describes a problem in the owner chat; this module builds a
secret-free health report, sends it to the configured OpenAI-compatible model
together with a small allowlist of *safe repair tools*, executes the tools the
model asks for, and returns a transcript of what happened. Every executed action
is written to ``audit_logs`` with the actor ``ai-assistant``.

Design limits:

* Tokens, API keys, tunnel URIs and session files never enter the report; log
  lines are redacted before they are sent.
* Only functions in :data:`HEAL_TOOLS` can run. Anything else is refused.
* Destructive tools are opt-in: ``prune`` is a dry run unless ``apply`` is true
  and the user explicitly asked for deletion.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..identity import customer_label

log = logging.getLogger(__name__)

ACTOR = "ai-assistant"

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{25,}\b"),
    re.compile(r"\b[a-f0-9]{32,}\b", re.IGNORECASE),
    re.compile(r"(?i)(api[_-]?key|token|password|api_hash)\s*[=:]\s*\S+"),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
)


def redact(text: Any) -> str:
    value = str(text or "")
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub("[redacted]", value)
    return " ".join(value.split())[:400]


def _trim(text: Any, limit: int = 180) -> str:
    value = " ".join(str(text or "").split())
    return value[:limit]


class HealError(RuntimeError):
    """Raised when a repair tool refuses to run."""


# --------------------------------------------------------------------------- #
# Health report (no secrets, no message bodies)
# --------------------------------------------------------------------------- #
def _recent_errors(log_dir: Path, limit: int = 12) -> list[str]:
    path = Path(log_dir) / "mpp.log"
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()[-400:]
    except OSError:
        return []
    picked = [
        redact(line.strip())
        for line in lines
        if re.search(r"\b(WARNING|ERROR|CRITICAL)\b", line)
    ]
    return picked[-limit:]


def build_health(app: Any) -> dict[str, Any]:
    """A compact, secret-free picture of what is going on right now."""
    status: dict[str, Any] = {}
    try:
        status = app.status() or {}
    except Exception as exc:  # noqa: BLE001 - health must never raise
        status = {"error": type(exc).__name__}

    queue = status.get("queue") or {}
    tunnel: dict[str, Any] = {}
    try:
        tunnel = app.tunnel.status(probe=False) or {}
    except Exception as exc:  # noqa: BLE001
        tunnel = {"error": type(exc).__name__}

    sessions: list[dict[str, Any]] = []
    try:
        for row in app.sessions.health_report():
            sessions.append(
                {
                    "id": row.get("id"),
                    "label": _trim(row.get("label"), 40),
                    "status": row.get("status"),
                    "enabled": bool(row.get("enabled")),
                    "needs_relogin": bool(row.get("needs_relogin")),
                    "last_error": redact(row.get("last_error"))[:120],
                }
            )
    except Exception as exc:  # noqa: BLE001
        sessions = [{"error": type(exc).__name__}]

    sub_bots: list[dict[str, Any]] = []
    try:
        for row in app.sub_bots.list_bots():
            sub_bots.append(
                {
                    "account_id": row.get("account_id"),
                    "username": row.get("username") or "",
                    "enabled": bool(row.get("enabled")),
                    "running": bool(row.get("running")),
                    "ai_enabled": bool(row.get("ai_enabled")),
                    "last_error": redact(row.get("last_error"))[:120],
                }
            )
    except Exception as exc:  # noqa: BLE001
        sub_bots = [{"error": type(exc).__name__}]

    try:
        profiles = [
            {
                "id": row.get("id"),
                "name": _trim(row.get("name"), 40),
                "protocol": row.get("protocol"),
                "host": row.get("server_host"),
                "active": bool(row.get("is_active")),
                "last_status": row.get("last_status"),
            }
            for row in app.tunnel_profiles.list_profiles()
        ]
    except Exception:  # noqa: BLE001
        log.debug("build_health: ignored error", exc_info=True)
        profiles = []

    try:
        settings = app.ai_assistant.public()
    except Exception:  # noqa: BLE001
        log.debug("build_health: ignored error", exc_info=True)
        settings = {}

    logs = _recent_errors(getattr(app.config.logging, "dir", Path("logs")))

    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": status.get("mode"),
        "global_stop": bool(status.get("global_stop")),
        "forwarding_paused": bool(status.get("forwarding_paused")),
        "mock_mode": bool(status.get("mock_mode")),
        "live_send_enabled": bool(status.get("live_send_enabled")),
        "proxy_configured": bool(status.get("proxy_configured")),
        "queue": {
            "pending": queue.get("pending", 0),
            "publishing": queue.get("publishing", 0),
            "active_jobs": queue.get("active_jobs", 0),
            "needs_manager_review": queue.get("needs_manager_review", 0),
            "unknown_result": queue.get("unknown_result", 0),
            "paused_accounts": queue.get("paused_accounts", 0),
        },
        "tunnel": {
            "running": bool(tunnel.get("running")),
            "listener": tunnel.get("listener"),
            "pid": tunnel.get("pid"),
            "socks_ready": bool(tunnel.get("socks_ready")),
            "http_ready": bool(tunnel.get("http_ready")),
            "telegram_ready": bool(tunnel.get("telegram_ready")),
            "last_test_ok": bool(tunnel.get("last_test_ok")),
            "ping_ms": tunnel.get("ping_ms") or tunnel.get("last_test_ms"),
            "error": redact(tunnel.get("error"))[:160],
            "kind": tunnel.get("kind"),
        },
        "profiles": profiles,
        "sessions": sessions,
        "sub_bots": sub_bots,
        "ai": {
            "enabled": bool(settings.get("enabled")),
            "api_key_present": bool(settings.get("api_key_present")),
            "model": settings.get("model_name"),
            "base_url": settings.get("base_url"),
            "proxy_active": bool(settings.get("proxy_active")),
        },
        "recent_log_errors": logs,
        "last_poll_error": redact(
            (status.get("bot") or {}).get("last_error")
        )[:160] if isinstance(status.get("bot"), dict) else "",
    }


def health_text(app: Any, limit: int = 6000) -> str:
    return json.dumps(build_health(app), ensure_ascii=False)[:limit]


# --------------------------------------------------------------------------- #
# Repair tools
# --------------------------------------------------------------------------- #
def _tool(name: str, description: str, properties: dict[str, Any],
          required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


HEAL_TOOLS: list[dict[str, Any]] = [
    _tool(
        "health_snapshot",
        "خواندن وضعیت تازهٔ سامانه (صف، تونل، سشن‌ها، ربات‌ها و خطاهای اخیر).",
        {},
    ),
    _tool(
        "tunnel_reconnect",
        "قطع و اتصال دوبارهٔ تونل فعال؛ برای خطای SSL/UNEXPECTED_EOF یا قطعی تونل.",
        {},
    ),
    _tool(
        "tunnel_import",
        "افزودن کانفیگ vless/vmess/trojan با متن URI و اتصال به آن.",
        {"uri": {"type": "string", "description": "متن کامل کانفیگ"},
         "connect": {"type": "boolean", "description": "بعد از افزودن وصل شود"}},
        ["uri"],
    ),
    _tool(
        "recheck_review",
        "بررسی دوبارهٔ تحویل‌های پارک‌شده (needs_manager_review) و بازگرداندن موارد مجاز به صف.",
        {"limit": {"type": "integer", "description": "حداکثر تعداد بازبینی"}},
    ),
    _tool(
        "release_stuck_queue",
        "آزادسازی تحویل‌های گیرکرده در وضعیت publishing که lease آن‌ها منقضی شده است.",
        {"lease_seconds": {"type": "integer", "description": "طول lease به ثانیه"}},
    ),
    _tool(
        "sessions_health",
        "گزارش سلامت سشن‌های تلگرام (نیاز به ورود مجدد، خطای آخر، وضعیت).",
        {},
    ),
    _tool(
        "backup_now",
        "گرفتن بکاپ ایمنی فوری از دیتابیس.",
        {},
    ),
    _tool(
        "prune",
        "پاک‌سازی نگهداشت (متریک/تلاش/آپدیت/مدیا). پیش‌فرض فقط dry-run است.",
        {"apply": {"type": "boolean", "description": "true = واقعاً حذف کن"}},
    ),
]


def _clip(value: Any, limit: int = 400) -> str:
    return _trim(value, limit)


class HealToolbox:
    """The allowlisted repair actions, each audited and failure-safe."""

    def __init__(self, app: Any) -> None:
        self.app = app

    # ------------------------------------------------------------- execution
    def run(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        allowed: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "health_snapshot": self._health,
            "tunnel_reconnect": self._tunnel_reconnect,
            "tunnel_import": self._tunnel_import,
            "recheck_review": self._recheck_review,
            "release_stuck_queue": self._release_stuck_queue,
            "sessions_health": self._sessions_health,
            "backup_now": self._backup_now,
            "prune": self._prune,
        }
        handler = allowed.get(str(name))
        if handler is None:
            return {"ok": False, "error": f"ابزار مجاز نیست: {name}"}
        try:
            result = handler(args)
        except Exception as exc:  # noqa: BLE001 - a repair must never crash the app
            log.warning("heal tool %s failed: %s", name, type(exc).__name__)
            result = {"ok": False, "error": f"{type(exc).__name__}: {_clip(exc, 160)}"}
        self._audit(name, args, result)
        return result

    def _audit(self, name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        safe = {
            key: (f"<{len(str(value))} chars>" if key == "uri" else value)
            for key, value in args.items()
        }
        detail = {
            "tool": name,
            "arguments": safe,
            "ok": bool(result.get("ok")),
            "error": _clip(result.get("error"), 200),
        }
        try:
            self.app.state.audit(ACTOR, f"ai_repair_{name}", "repair", "", detail)
        except Exception:  # noqa: BLE001
            log.warning("audit write failed for heal tool %s", name)

    # ---------------------------------------------------------------- tools
    def _health(self, _args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "health": build_health(self.app)}

    def _tunnel_reconnect(self, _args: dict[str, Any]) -> dict[str, Any]:
        notes: list[str] = []
        try:
            self.app.tunnel_profiles.disconnect()
            notes.append("اتصال قبلی قطع شد.")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"قطع اتصال: {type(exc).__name__}")
        error = ""
        try:
            result = self.app.tunnel_profiles.connect_active()
            if isinstance(result, dict):
                error = _clip(result.get("error"), 160)
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}"
        try:
            status = self.app.tunnel.status(probe=True)
        except Exception:  # noqa: BLE001
            log.debug("_tunnel_reconnect: ignored error", exc_info=True)
            status = {}
        if error:
            notes.append(error)
        return {
            "ok": not error,
            "notes": notes,
            "running": bool(status.get("running")),
            "listener": status.get("listener"),
            "error": _clip(status.get("error"), 160) or error,
        }

    def _tunnel_import(self, args: dict[str, Any]) -> dict[str, Any]:
        uri = str(args.get("uri") or "").strip()
        if len(uri) < 10:
            raise HealError("متن کانفیگ خیلی کوتاه است")
        imported = self.app.tunnel_profiles.import_many(uri, actor=ACTOR)
        count = 0
        if isinstance(imported, dict):
            count = int(imported.get("imported") or imported.get("count") or 0)
        elif isinstance(imported, list):
            count = len(imported)
        connected = False
        error = ""
        if bool(args.get("connect", True)):
            active = self.app.tunnel_profiles.list_profiles()
            wanted = [row for row in active if not row.get("is_active")]
            if wanted:
                try:
                    self.app.tunnel_profiles.select_active(int(wanted[-1]["id"]))
                except Exception:  # noqa: BLE001
                    log.debug("_tunnel_import: ignored error", exc_info=True)
                    pass
            result = self.app.tunnel_profiles.connect_active()
            connected = not (isinstance(result, dict) and result.get("error"))
            if isinstance(result, dict):
                error = _clip(result.get("error"), 160)
        return {"ok": bool(count) or connected, "imported": count,
                "connected": connected, "error": error}

    def _recheck_review(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = int(args.get("limit") or 300)
        report = asyncio.run(
            self.app.recheck_review_deliveries(limit=max(1, min(limit, 2000)))
        )
        return {"ok": True, "report": report}

    def _release_stuck_queue(self, args: dict[str, Any]) -> dict[str, Any]:
        lease = float(args.get("lease_seconds") or 600)
        reaped = self.app.queue.reap_stale_claims(lease_seconds=lease)
        return {"ok": True, "released": int(reaped)}

    def _sessions_health(self, _args: dict[str, Any]) -> dict[str, Any]:
        rows = [
            {
                "id": row.get("id"),
                "label": _trim(row.get("label"), 40),
                "status": row.get("status"),
                "needs_relogin": bool(row.get("needs_relogin")),
                "last_error": redact(row.get("last_error"))[:120],
            }
            for row in self.app.sessions.health_report()
        ]
        return {"ok": True, "sessions": rows}

    def _backup_now(self, _args: dict[str, Any]) -> dict[str, Any]:
        created = self.app.create_backup("ai-assistant")
        return {"ok": True, "path": str(created.get("path") or ""),
                "size": created.get("size")}

    def _prune(self, args: dict[str, Any]) -> dict[str, Any]:
        from ..core.prune import Pruner

        apply = bool(args.get("apply"))
        report = Pruner(
            self.app.db, media_dir=self.app.config.data_dir / "media"
        ).run(dry_run=not apply)
        return {"ok": True, "applied": apply, "report": report}


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
SYSTEM_PROMPT = """تو «دستیار عیب‌یابی و تعمیرکار» سامانهٔ فوروارد تلگرام (MPP) هستی.
کاربر مدیر سامانه است و مشکل را فارسی گزارش می‌کند. تو وضعیت سلامت سامانه را
در پیام سیستمی داری؛ همیشه بر اساس همان داده نظر بده و از حدس پرهیز کن.

قواعد:
- وقتی می‌توانی با یک ابزار مشکل را واقعاً برطرف کنی، ابزار را صدا بزن؛ لازم نیست
  فقط توضیح بدهی. برای هر اقدام، پیام کوتاه و روشن بده.
- قبل از اقدام مخرب (prune با apply=true) مطمئن شو کاربر صریحاً حذف داده را
  خواسته است؛ در غیر این صورت dry-run اجرا کن.
- هرگز کلید API، توکن، رمز، فایل سشن یا متن کانفیگ تونل را بازگو یا درخواست نکن.
- اگر کلید/مدل تنظیم نشده یا تونل قطع است، همین را بگو و مسیر دقیق اصلاح را نشان بده.
- پاسخ کوتاه باشد: حداکثر ۶ خط یا چند بولت.
"""


class HealerChat:
    """One conversation turn: health + tools + audited repairs."""

    MAX_STEPS = 3

    def __init__(self, app: Any) -> None:
        self.app = app
        self.tools = HealToolbox(app)

    def ask(self, question: str, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
        text = str(question or "").strip()
        if not text:
            return {"ok": False, "answer": "سؤال خالی است.", "actions": []}
        settings = {}
        try:
            settings = self.app.ai_assistant.public()
        except Exception:  # noqa: BLE001
            log.debug("ask: ignored error", exc_info=True)
            settings = {}
        if not settings.get("enabled"):
            return self._guidance(
                "دستیار خاموش است؛ ابتدا در صفحهٔ «دستیار هوشمند» آن را روشن کنید."
            )
        if not settings.get("api_key_present"):
            return self._guidance(
                "کلید API ثبت نشده است؛ در صفحهٔ «دستیار هوشمند» Base URL، کلید و "
                "نام مدل را وارد کنید و «تست اتصال» بگیرید."
            )

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": SYSTEM_PROMPT
                + "\n\nوضعیت فعلی سامانه (JSON، بدون راز):\n"
                + health_text(self.app),
            }
        ]
        for item in (history or [])[-6:]:
            role = str(item.get("role") or "")
            content = str(item.get("content") or "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content[:1500]})
        messages.append({"role": "user", "content": text[:2000]})

        actions: list[dict[str, Any]] = []
        model = ""
        for _step in range(self.MAX_STEPS):
            try:
                reply = asyncio.run(
                    self.app.ai.complete(
                        messages,
                        max_tokens=900,
                        temperature=0.2,
                        tools=HEAL_TOOLS,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - never crash the panel
                return {
                    "ok": False,
                    "answer": f"ارتباط با مدل برقرار نشد: {type(exc).__name__}",
                    "actions": actions,
                }
            model = reply.model or model
            if not reply.ok:
                return {
                    "ok": False,
                    "answer": self._failure_answer(reply),
                    "actions": actions,
                    "error_code": reply.error_code,
                }
            if not reply.tool_calls:
                return {"ok": True, "answer": reply.text, "actions": actions,
                        "model": model}

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": reply.text or "",
                "tool_calls": list(reply.tool_calls),
            }
            messages.append(assistant_msg)
            for call in reply.tool_calls:
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                raw_args = function.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except (TypeError, ValueError):
                    args = {}
                result = self.tools.run(name, args)
                actions.append(
                    {
                        "name": name,
                        "ok": bool(result.get("ok")),
                        "summary": _summarize(name, result),
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or name,
                        "name": name,
                        "content": json.dumps(result, ensure_ascii=False, default=str)[:3000],
                    }
                )
        return {
            "ok": True,
            "answer": "اقدام‌ها انجام شد؛ برای ادامه دوباره بپرسید.",
            "actions": actions,
            "model": model,
        }

    @staticmethod
    def _failure_answer(reply: Any) -> str:
        """Owner-facing Persian text for a classified model failure."""
        code = str(getattr(reply, "error_code", "") or "")
        detail = str(getattr(reply, "error_text", "") or "").strip()[:160]
        if code == "NETWORK_ERROR":
            return (
                "❌ مدل پاسخ نداد (شبکه/تایماوت). هر دو مسیر «تونل» و «مستقیم» "
                "امتحان شد. اگر تونل روشن است در صفحهٔ «شبکه» یک بار «آزمون» و "
                "«اتصال مجدد» را بزن؛ وگرنه دسترسی اینترنت سرور و درستی Base URL را "
                f"بررسی کن.\nجزئیات: {detail}"
            )
        if code == "PROXY_UNAVAILABLE":
            return (
                "❌ مسیر تونل در دسترس نیست و ارسال مستقیم هم مجاز نیست (fail-closed). "
                "در صفحهٔ «شبکه» پروفایل فعال را وصل کن یا در تنظیمات، حالت «الزامی» "
                f"تونل را بردار.\nجزئیات: {detail}"
            )
        if code == "INVALID_API_KEY":
            return "❌ کلید API نامعتبر است. در صفحهٔ «دستیار هوشمند» کلید را دوباره وارد کن."
        if code == "FORBIDDEN":
            return "❌ سرور درخواست را رد کرد (دسترسی کلید یا مدل). کلید و نام مدل را بررسی کن."
        if code == "ENDPOINT_NOT_FOUND":
            return (
                "❌ آدرس Base URL درست نیست؛ باید با `/v1` تمام شود "
                "(مثلاً https://api.openai.com/v1)."
            )
        if code == "RATE_LIMITED":
            return (
                "⏳ ظرفیت/سهمیهٔ سرویس مدل پر است (۴۲۹)؛ چند دقیقه بعد دوباره امتحان کن "
                "یا حساب همان سرویس را شارژ/ارتقا بده."
            )
        if code == "UPSTREAM_ERROR":
            return "❌ سرور مدل خطای داخلی داد؛ چند لحظه بعد دوباره امتحان کن."
        return f"❌ مدل پاسخ نداد ({code or 'نامشخص'}): {detail}"

    @staticmethod
    def _guidance(message: str) -> dict[str, Any]:
        return {"ok": False, "answer": message, "actions": [], "error_code": "NOT_READY"}


def _summarize(name: str, result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return f"{name}: ناموفق — {_clip(result.get('error'), 120)}"
    if name == "tunnel_reconnect":
        state = "متصل" if result.get("running") else "قطع"
        return f"تونل بازتنظیم شد؛ وضعیت: {state}"
    if name == "tunnel_import":
        return f"{result.get('imported', 0)} کانفیگ افزوده شد؛ اتصال: {'بله' if result.get('connected') else 'خیر'}"
    if name == "recheck_review":
        report = result.get("report") or {}
        return (
            f"بازبینی انجام شد؛ بازگردانده‌شده: {report.get('requeued', 0)}، "
            f"منقضی: {report.get('expired', report.get('archived', 0))}"
        )
    if name == "release_stuck_queue":
        return f"{result.get('released', 0)} تحویل گیرکرده آزاد شد"
    if name == "backup_now":
        return "بکاپ فوری ساخته شد"
    if name == "prune":
        return "پاک‌سازی انجام شد" if result.get("applied") else "پاک‌سازی (dry-run) بررسی شد"
    if name == "sessions_health":
        rows = result.get("sessions") or []
        bad = sum(1 for row in rows if row.get("needs_relogin"))
        return f"{len(rows)} سشن بررسی شد؛ نیازمند ورود مجدد: {bad}"
    if name == "health_snapshot":
        return "وضعیت تازه خوانده شد"
    return "انجام شد"


def conversation_title(question: str) -> str:
    return (question or "گفت‌وگو")[:40]


__all__ = [
    "ACTOR",
    "HEAL_TOOLS",
    "HealError",
    "HealToolbox",
    "HealerChat",
    "build_health",
    "conversation_title",
    "customer_label",
    "health_text",
    "redact",
]
