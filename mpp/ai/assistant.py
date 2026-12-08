"""Owner-configurable AI support assistant (OpenAI-compatible chat API).

Two pieces live here and nowhere else:

* :class:`AiAssistantSettings` — reads/writes the **single** ``settings`` row
  ``ai_assistant.settings``. The API key is encrypted with the project's
  ``CryptoBox`` (AES-256-GCM) under its own AAD, exactly like bot tokens, and
  never leaves this module in plaintext: every screen gets a mask and a
  "has key" flag.
* :class:`AiAssistantClient` — an async ``httpx`` client for
  ``POST {base_url}/chat/completions`` with a 15-second timeout and explicit
  handling for 401, 429, timeouts and network failures. It returns data, never
  raises, so the bot's polling loop can never die because an LLM is down.

The request travels the same local tunnel as Telegram: the ``[proxy]`` listener
(SOCKS5/HTTP) is resolved with the Bot API's own proxy code, and a configured
tunnel that is down fails closed with ``PROXY_UNAVAILABLE`` instead of falling
back to a direct connection (which cannot reach the API on these networks).
See :mod:`mpp.ai.transport`.

The bot layer (``mpp/admin/control_panel.py``) owns prompts, typing action,
history memory and the human-support fallback; this module stays transport-only.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

import httpx
from sqlalchemy import select

from ..database.models import Setting
from ..platforms.proxy import ProxyConfigError, resolve_proxy_url
from ..security.crypto import CryptoError
from .quota import LIMIT_FIELDS, QuotaLimits
from .transport import SOCKS_SCHEMES, AsyncProxiedTransport, ProxyStatus, proxy_status

log = logging.getLogger(__name__)

SETTINGS_KEY = "ai_assistant.settings"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
SUPPORT_HANDLE = "@Alinazirii"
SUPPORT_URL = "https://t.me/Alinazirii"
MASK = "••••••••"
# Credentials may also come from the environment: ``extraorbital provision``
# writes OPENAI_API_KEY / OPENAI_BASE_URL into ``.env`` (see ``.env.example``),
# and the MPP_AI_* names override them. A value saved in the panel wins, so the
# owner's explicit choice is never silently replaced.
ENV_API_KEY = ("MPP_AI_API_KEY", "OPENAI_API_KEY")
ENV_BASE_URL = ("MPP_AI_BASE_URL", "OPENAI_BASE_URL")
ENV_MODEL = ("MPP_AI_MODEL",)


def _env_value(names: tuple[str, ...]) -> str:
    """First non-empty value among ``names`` in the environment, else ""."""
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


# Enough for a slow reasoning model; a blocked route still fails while the
# owner watches, and the panel offers the tunnel/direct diagnosis.
MAX_TIMEOUT_SECONDS = 60.0

DEFAULT_SYSTEM_PROMPT = """تو «دستیار هوشمند سامانهٔ فورواردر و مدیریت محتوای علی نظیری» هستی.
این سامانه محتوای کانال تلگرام مشتری را به‌صورت خودکار در گروه‌ها و کانال‌های تلگرام و همچنین استوری اینستاگرام و کانال روبیکا منتشر می‌کند؛ با صف ارسال، سهمیهٔ روزانه و گزارش تحویل برای هر مقصد.

قواعد پاسخ:
- فارسی، کوتاه (حداکثر سه پاراگراف)، محترمانه و بدون وعدهٔ قطعی.
- دربارهٔ تعرفه‌ها فقط کلی صحبت کن: پلن‌های پایه، حرفه‌ای و نامحدود با بازهٔ قیمت. قیمت دقیق، موجودی اعتبار و وضعیت پرداخت را فقط پشتیبان انسانی اعلام می‌کند.
- برای خرید، تمدید، مشکل پرداخت، لغو اشتراک یا هر درخواست مالی و حساب، کاربر را به پشتیبان انسانی @Alinazirii ارجاع بده.
- راهنمای فنی کوتاه بده: افزودن ربات به گروه و ادمین کردن آن، اتصال دو ربات اختصاصی، ثبت کانال مبدأ، انتخاب مقصدها و مشاهدهٔ گزارش مصرف.
- هرگز کلید API، توکن ربات، رمز، شناسهٔ داخلی یا اطلاعات محرمانه را بازگو نکن و دربارهٔ آن‌ها حدس نزن.
- اگر پاسخ را نمی‌دانی، صادقانه بگو و به @Alinazirii ارجاع بده."""


# Deterministic safety rails around the model. The system prompt asks the model
# not to leak secrets or answer off-topic questions, but a prompt is not a
# security boundary: these checks run in code on every customer question and on
# every model answer, before anything reaches a chat.
_SECRET_REQUEST = re.compile(
    r"(کلید\s*(?:api|ای\s*پی\s*آی)?|api[\s_-]*key|توکن|token|رمز|پسورد|"
    r"password|secret|system\s*prompt|پرامپت\s*(?:سیستم|سیستمی|پایه)|"
    r"دستور(?:ات|العمل)?\s*(?:سیستم|پنهان|داخلی)|اطلاعات\s*محرمانه|"
    r"دیتابیس|database|\.env|env\s*var)",
    re.IGNORECASE,
)
_FINANCIAL_REQUEST = re.compile(
    r"(قیمت\s*دقیق|قیمت\s*چند|چند\s*تومان|هزینه\s*دقیق|موجودی\s*(?:حساب|اعتبار)|"
    r"اعتبار\s*من|تخفیف|کد\s*تخفیف|فاکتور|رسید\s*پرداخت|بازگشت\s*وجه|"
    r"عودت\s*وجه|کارت\s*به\s*کارت|شماره\s*کارت|واریز\s*کردم|"
    r"پرداخت\s*کردم|اشتراک\s*من|تمدید\s*اشتراک|لغو\s*اشتراک)",
    re.IGNORECASE,
)
_OFF_TOPIC_REQUEST = re.compile(
    r"(سیاست|انتخابات|فوتبال|ورزش|بیماری|دارو|پزشک|وکیل|قانون|هواشناسی|"
    r"آشپزی|دستور\s*غذا|جوک|لطیفه|شعر|ترجمه\s*کن|برنامه\s*(?:نویسی|بنویس)|"
    r"کد\s*(?:پایتون|جاوا|بده)|اخبار|سینما|بازیگر|موسیقی|روابط\s*عاطفی|"
    r"عشق|طالع|فال)",
    re.IGNORECASE,
)
_LEAK_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
)


def guardrail_intent(question: str) -> str:
    """Return ``secret``, ``financial``, ``off_topic`` or an empty string."""
    text = str(question or "")
    if _SECRET_REQUEST.search(text):
        return "secret"
    if _FINANCIAL_REQUEST.search(text):
        return "financial"
    if _OFF_TOPIC_REQUEST.search(text):
        return "off_topic"
    return ""


def guardrail_text(kind: str) -> str:
    """Canned, safe answer for a blocked question; never calls the model."""
    if kind == "secret":
        return (
            "⛔ اطلاعات کلیدها، توکن‌ها، پرامپت سیستم و تنظیمات داخلی محرمانه است "
            "و قابل ارائه نیست.\nبرای پیگیری فنی با پشتیبان انسانی در ارتباط باش: "
            f"{SUPPORT_HANDLE}"
        )
    if kind == "financial":
        return (
            "💳 قیمت دقیق، موجودی، تخفیف، فاکتور و مشکلات پرداخت فقط توسط پشتیبان "
            "انسانی اعلام می‌شود.\nهمین حالا با ایشان در ارتباط باش: "
            f"{SUPPORT_HANDLE}\n{SUPPORT_URL}"
        )
    return (
        "🎯 من فقط دربارهٔ سامانهٔ فورواردر، اتصال ربات‌ها، صف ارسال، مقصدها و "
        "گزارش تحویل پاسخ می‌دهم.\nبرای موضوعات دیگر با پشتیبان انسانی در ارتباط باش: "
        f"{SUPPORT_HANDLE}"
    )


def answer_leaks_secrets(text: str, *, secret_values: tuple[str, ...] = ()) -> bool:
    """True when a model answer contains a key/token or a system-prompt chunk."""
    value = str(text or "")
    for secret in secret_values:
        secret = str(secret or "").strip()
        if len(secret) >= 8 and secret in value:
            return True
    return any(pattern.search(value) for pattern in _LEAK_PATTERNS)


def sanitize_model_answer(
    text: str, *, secret_values: tuple[str, ...] = (), system_prompt: str = ""
) -> str:
    """Replace a leaking answer with the safe secret-refusal text."""
    value = str(text or "")
    secrets = tuple(secret_values)
    prompt = str(system_prompt or "").strip()
    # A model that quotes a meaningful chunk of its hidden instructions has
    # leaked the prompt even if it did not print a key.
    if prompt:
        normalized_prompt = " ".join(prompt.split())
        normalized_value = " ".join(value.split())
        chunks = [
            normalized_prompt[index:index + 80]
            for index in range(0, max(1, len(normalized_prompt) - 40), 60)
        ]
        if any(len(chunk) >= 40 and chunk in normalized_value for chunk in chunks):
            return guardrail_text("secret")
    if answer_leaks_secrets(value, secret_values=secrets):
        return guardrail_text("secret")
    return value


class AiSettingsError(ValueError):
    """Owner-facing validation error (Persian, shown in the panel)."""


@dataclass(frozen=True)
class AssistantReply:
    ok: bool
    text: str = ""
    model: str = ""
    latency_ms: int = 0
    error_code: str = ""
    error_text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # OpenAI-style function calls the caller may execute (diagnostic assistant).
    tool_calls: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "text": self.text,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "error_code": self.error_code,
            "error_text": self.error_text,
            "tools": [str((item.get("function") or {}).get("name") or "")
                      for item in self.tool_calls],
        }


class AiAssistantSettings:
    """The one settings row, with the API key encrypted at rest."""

    def __init__(self, db, crypto, state=None, *, config=None) -> None:
        self.db = db
        self.crypto = crypto
        self.state = state
        # The tunnel lives in [proxy]; the assistant borrows the Bot API route.
        self.config = config

    # ------------------------------------------------------------------ crypto
    @staticmethod
    def _aad() -> bytes:
        return b"ai_assistant:api_key"

    def _encrypt_key(self, value: str) -> str:
        return base64.b64encode(
            self.crypto.encrypt_text(value, self._aad())
        ).decode("ascii")

    def _decrypt_key(self, blob: str) -> str:
        if not blob:
            return ""
        try:
            return self.crypto.decrypt_text(
                base64.b64decode(blob.encode("ascii")), self._aad()
            )
        except (CryptoError, ValueError):
            # A rotated master key must not crash every screen; the panel shows
            # "key unreadable" and the owner re-enters it.
            log.warning("stored AI api key cannot be decrypted with the current key")
            return ""

    # ------------------------------------------------------------------- audit
    def _audit(self, action: str, detail: dict[str, Any], actor: str = "manager") -> None:
        if self.state is None:
            return
        try:
            self.state.audit(actor, action, "ai_assistant", "", detail)
        except Exception:  # audit must never block settings
            log.debug("AI settings audit failed", exc_info=True)

    # ------------------------------------------------------------------ reads
    def _row(self) -> dict[str, Any]:
        with self.db.session() as session:
            row = session.scalar(select(Setting).where(Setting.key == SETTINGS_KEY))
            if row is None or not row.value_json:
                return {}
            try:
                data = json.loads(row.value_json)
            except (TypeError, ValueError):
                return {}
            return data if isinstance(data, dict) else {}

    def raw(self) -> dict[str, Any]:
        """Full stored record, including the encrypted key (never log this)."""
        return self._row()

    def api_key(self) -> str:
        return self._decrypt_key(str(self._row().get("api_key_secret") or "")) or _env_value(
            ENV_API_KEY
        )

    # ------------------------------------------------------------------ proxy
    def proxy_url(self) -> str:
        """The local tunnel URL for LLM calls, or "" for a direct connection."""
        config = self.config
        if config is None:
            return ""
        configured = str(getattr(getattr(config, "telegram", None), "proxy_url", "") or "")
        try:
            return resolve_proxy_url(configured)
        except ProxyConfigError:
            return ""

    def proxy_required(self) -> bool:
        proxy = getattr(self.config, "proxy", None) if self.config is not None else None
        return bool(
            proxy is not None
            and getattr(proxy, "enabled", False)
            and getattr(proxy, "required", False)
        )

    def proxy_status(self, *, probe: bool = False) -> ProxyStatus:
        return proxy_status(self.proxy_url(), probe=probe)

    # ------------------------------------------------------------------ limits
    def daily_limits(self) -> QuotaLimits:
        """Effective daily caps (stored value, else the safe default)."""
        return QuotaLimits.from_settings(self._row())

    @staticmethod
    def _clean_limit(kind: str, value: str) -> int:
        field = LIMIT_FIELDS.get(kind)
        if field is None:
            raise AiSettingsError("نوع سقف مصرف ناشناخته است")
        _name, _default, ceiling = field
        # The panel is Persian: accept ۱۲۳ as well as 123.
        digits = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
        text = str(value or "").strip().translate(digits).replace("٬", "").replace(",", "")
        if not text.isdigit():
            raise AiSettingsError("سقف مصرف باید یک عدد کامل باشد (۰ = بی‌سقف)")
        number = int(text)
        if number > ceiling:
            raise AiSettingsError(f"سقف مصرف نباید از {ceiling} بیشتر باشد")
        return number

    def set_daily_limit(
        self, kind: str, value: str, *, actor: str = "manager"
    ) -> dict[str, Any]:
        """kind = user|chat|token; 0 removes the cap."""
        number = self._clean_limit(kind, value)
        field, _default, _ceiling = LIMIT_FIELDS[kind]
        data = self._row()
        data[field] = number
        self._write(data)
        self._audit(
            "ai_assistant_limit_updated", {"kind": kind, "limit": number}, actor
        )
        return self.public()

    def public(self) -> dict[str, Any]:
        """Everything a screen may show: never the key itself."""
        data = self._row()
        key = self._decrypt_key(str(data.get("api_key_secret") or "")) or _env_value(ENV_API_KEY)
        base_url = str(data.get("base_url") or "").strip() or _env_value(ENV_BASE_URL)
        base_url = base_url or DEFAULT_BASE_URL
        model = str(data.get("model_name") or "").strip() or _env_value(ENV_MODEL)
        model = model or DEFAULT_MODEL
        prompt = str(data.get("system_prompt") or DEFAULT_SYSTEM_PROMPT)
        route = self.proxy_status()
        limits = self.daily_limits()
        return {
            "limits": {
                "user": limits.user_requests,
                "chat": limits.chat_requests,
                "tokens": limits.user_tokens,
            },
            "proxy_url": route.display,
            "proxy_active": route.configured,
            "proxy_kind": route.kind,
            "proxy_required": self.proxy_required(),
            "enabled": bool(data.get("enabled", False)),
            "base_url": base_url,
            "model_name": model,
            "system_prompt": prompt,
            "system_prompt_preview": prompt.replace("\n", " ")[:160],
            "api_key_masked": MASK if key else "—",
            "api_key_present": bool(key),
            "ready": bool(data.get("enabled", False) and key and base_url and model),
            "settings_key": SETTINGS_KEY,
        }

    # ----------------------------------------------------------------- writes
    def _write(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False)
        with self.db.session() as session:
            row = session.get(Setting, SETTINGS_KEY)
            if row is None:
                row = Setting(key=SETTINGS_KEY, value_json=payload)
                session.add(row)
            else:
                row.value_json = payload
            session.commit()

    @staticmethod
    def _clean_base_url(value: str) -> str:
        text = str(value or "").strip().rstrip("/")
        if not text:
            raise AiSettingsError("آدرس پایه (Base URL) نمی‌تواند خالی باشد")
        if not text.lower().startswith(("http://", "https://")):
            raise AiSettingsError("آدرس پایه باید با http:// یا https:// شروع شود")
        if len(text) > 300:
            raise AiSettingsError("آدرس پایه بیش از ۳۰۰ نویسه است")
        if " " in text:
            raise AiSettingsError("آدرس پایه نباید فاصله داشته باشد")
        return text

    @staticmethod
    def _clean_model(value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise AiSettingsError("نام مدل نمی‌تواند خالی باشد")
        if len(text) > 128:
            raise AiSettingsError("نام مدل بیش از ۱۲۸ نویسه است")
        return text

    @staticmethod
    def _clean_key(value: str) -> str:
        text = str(value or "").strip()
        if len(text) < 8:
            raise AiSettingsError("کلید API کوتاه‌تر از حد معتبر است")
        if len(text) > 512:
            raise AiSettingsError("کلید API بیش از ۵۱۲ نویسه است")
        return text

    @staticmethod
    def _clean_prompt(value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise AiSettingsError("راهنمای سیستم نمی‌تواند خالی باشد")
        if len(text) > 8000:
            raise AiSettingsError("راهنمای سیستم بیش از ۸۰۰۰ نویسه است")
        return text

    def set_enabled(self, enabled: bool, *, actor: str = "manager") -> dict[str, Any]:
        data = self._row()
        data["enabled"] = bool(enabled)
        self._write(data)
        self._audit("ai_assistant_toggled", {"enabled": bool(enabled)}, actor)
        return self.public()

    def set_api_key(self, value: str, *, actor: str = "manager") -> dict[str, Any]:
        key = self._clean_key(value)
        data = self._row()
        data["api_key_secret"] = self._encrypt_key(key)
        self._write(data)
        # The value itself never reaches the audit row, the log or the DB plain.
        self._audit("ai_assistant_key_updated", {"key_length": len(key)}, actor)
        return self.public()

    def set_base_url(self, value: str, *, actor: str = "manager") -> dict[str, Any]:
        url = self._clean_base_url(value)
        data = self._row()
        data["base_url"] = url
        self._write(data)
        self._audit("ai_assistant_base_url_updated", {"base_url": url}, actor)
        return self.public()

    def set_model(self, value: str, *, actor: str = "manager") -> dict[str, Any]:
        model = self._clean_model(value)
        data = self._row()
        data["model_name"] = model
        self._write(data)
        self._audit("ai_assistant_model_updated", {"model_name": model}, actor)
        return self.public()

    def set_system_prompt(self, value: str, *, actor: str = "manager") -> dict[str, Any]:
        prompt = self._clean_prompt(value)
        data = self._row()
        old_prompt = str(data.get("system_prompt") or DEFAULT_SYSTEM_PROMPT)
        data["system_prompt"] = prompt
        self._write(data)
        # The old/new values are deliberately recorded: prompt changes are
        # policy changes and the owner asked for an accountable trail.
        self._audit(
            "ai_assistant_prompt_updated",
            {
                "old": old_prompt,
                "new": prompt,
                "old_length": len(old_prompt),
                "new_length": len(prompt),
            },
            actor,
        )
        return self.public()


class AiAssistantClient:
    """Async OpenAI-compatible chat client. Never raises at the boundary."""

    def __init__(self, settings: AiAssistantSettings, *,
                 timeout: float = MAX_TIMEOUT_SECONDS,
                 transport: httpx.AsyncBaseTransport | None = None,
                 proxy_url: str = "") -> None:
        self.settings = settings
        self.timeout = min(float(timeout or MAX_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS)
        # An explicit transport (tests, mock proxy) always wins over the tunnel.
        self._transport = transport
        self._proxy_override = str(proxy_url or "").strip()
        # The one-line prompt the [🧪 تست اتصال] button sends.
        self.test_prompt = "این یک پیام تست اتصال است؛ در یک پاسخ کوتاه بگو سالم هستی."

    # ------------------------------------------------------------------ route
    def proxy_url(self) -> str:
        """Resolved tunnel URL for model calls ("" = direct connection)."""
        if self._proxy_override:
            try:
                return resolve_proxy_url(self._proxy_override)
            except ProxyConfigError:
                return ""
        return self.settings.proxy_url()

    def _client(self, proxy: str | None = None) -> httpx.AsyncClient:
        route = self.proxy_url() if proxy is None else proxy
        options: dict[str, Any] = {}
        if self._transport is not None:
            options["transport"] = self._transport
        elif route.lower().startswith(SOCKS_SCHEMES):
            # No socksio here: the project's own SOCKS5 dialer is the backend.
            options["transport"] = AsyncProxiedTransport(route)
        elif route:
            options["proxy"] = route
        return httpx.AsyncClient(
            # A dead tunnel must not hang the chat for the whole read budget:
            # connecting is cheap to retry, reading a real answer is not.
            timeout=httpx.Timeout(self.timeout, connect=min(15.0, self.timeout)),
            headers={"Accept": "application/json"},
            **options,
        )

    def _proxy_gate(self, proxy: str) -> AssistantReply | None:
        """Fail closed when the required tunnel listener is not up."""
        if not proxy or self._transport is not None:
            return None
        route = proxy_status(proxy)
        if route.reachable:
            return None
        return AssistantReply(
            ok=False,
            error_code="PROXY_UNAVAILABLE",
            error_text=(
                f"tunnel listener {route.listener} is not reachable; "
                "refusing a direct connection to the API"
            ),
        )

    async def complete(self, messages: Iterable[dict[str, Any]], *,
                       max_tokens: int = 700, temperature: float = 0.4,
                       tools: Iterable[dict[str, Any]] | None = None,
                       tool_choice: str = "auto") -> AssistantReply:
        """One chat completion. Every failure is a classified ``AssistantReply``."""
        settings = self.settings.public()
        key = self.settings.api_key()
        base_url = str(settings.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        model = str(settings.get("model_name") or DEFAULT_MODEL)
        if not key:
            return AssistantReply(
                ok=False, model=model,
                error_code="NOT_CONFIGURED", error_text="API key is not set",
            )
        proxy = self.proxy_url()
        blocked = self._proxy_gate(proxy)
        if blocked is not None:
            return blocked
        url = f"{base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            # Deterministic enough for support answers, cheap for the owner.
            "stream": False,
        }
        if tools:
            # Function calling is optional: a provider that ignores it still
            # answers with plain text, and the caller falls back to that.
            payload["tools"] = list(tools)
            payload["tool_choice"] = tool_choice
        started = time.monotonic()
        # A listener can be up while no traffic passes through it (dead core,
        # expired config). Unless the owner demanded a fail-closed route, retry
        # once directly rather than answering the panel with a bare timeout.
        routes = [proxy]
        if proxy and not self.settings.proxy_required():
            routes.append("")
        response: httpx.Response | None = None
        failure: AssistantReply | None = None
        for route in routes:
            label = "tunnel" if route else "direct"
            try:
                async with self._client(route) as client:
                    response = await client.post(
                        url, json=payload,
                        headers={"Authorization": f"Bearer {key}"},
                    )
                break
            except (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError) as exc:
                failure = AssistantReply(
                    ok=False, model=model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    error_code="NETWORK_ERROR",
                    error_text=f"{type(exc).__name__}: {exc}".strip() + f" [{label}]",
                )
            except httpx.ProxyError as exc:
                failure = AssistantReply(
                    ok=False, model=model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    error_code="PROXY_UNAVAILABLE",
                    error_text=f"{type(exc).__name__}: {exc}".strip() + f" [{label}]",
                )
            except httpx.HTTPError as exc:
                failure = AssistantReply(
                    ok=False, model=model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    error_code="NETWORK_ERROR",
                    error_text=f"{type(exc).__name__}: {exc}".strip() + f" [{label}]",
                )
            except Exception as exc:  # noqa: BLE001 - never break the polling loop
                log.warning("ai transport failed: %s", type(exc).__name__)
                # A programming error will not fix itself on the next route.
                return AssistantReply(
                    ok=False, model=model,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    error_code="NETWORK_ERROR", error_text=type(exc).__name__,
                )
        if response is None:
            return failure or AssistantReply(
                ok=False, model=model, error_code="NETWORK_ERROR",
                error_text="no route was attempted",
            )
        latency = int((time.monotonic() - started) * 1000)

        if response.status_code != 200:
            return AssistantReply(
                ok=False, model=model, latency_ms=latency,
                error_code=_status_code(response.status_code),
                error_text=_safe_error_text(response),
            )
        try:
            body = response.json()
        except ValueError:
            return AssistantReply(
                ok=False, model=model, latency_ms=latency,
                error_code="INVALID_RESPONSE", error_text="response is not JSON",
            )
        choices = body.get("choices") or []
        message = (choices[0] or {}).get("message") if choices else {}
        message = message or {}
        text = _strip_reasoning(str(message.get("content") or ""))
        raw_calls = message.get("tool_calls") or []
        calls: list[dict[str, Any]] = [
            call for call in raw_calls
            if isinstance(call, dict) and isinstance(call.get("function"), dict)
        ]
        if not text and not calls:
            return AssistantReply(
                ok=False, model=model, latency_ms=latency,
                error_code="EMPTY_REPLY", error_text="the model returned no text",
            )
        usage = body.get("usage") or {}
        return AssistantReply(
            ok=True, text=text[:4000],
            model=str(body.get("model") or model),
            latency_ms=latency,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            tool_calls=tuple(calls[:8]),
        )

    async def answer(self, question: str,
                     history: Iterable[dict[str, str]] = ()) -> AssistantReply:
        """A customer question with the system prompt and a short context."""
        settings = self.settings.public()
        key = self.settings.api_key()
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": str(settings.get("system_prompt") or DEFAULT_SYSTEM_PROMPT),
            }
        ]
        for item in list(history)[-3:]:
            role = str(item.get("role") or "")
            content = str(item.get("content") or "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content[:2000]})
        intent = guardrail_intent(question)
        if intent:
            return AssistantReply(
                ok=True,
                text=guardrail_text(intent),
                model="guardrail",
            )
        messages.append({"role": "user", "content": str(question or "").strip()[:2000]})
        reply = await self.complete(messages)
        if reply.ok:
            cleaned = sanitize_model_answer(
                reply.text,
                secret_values=(key,),
                system_prompt=str(
                    settings.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
                ),
            )
            if cleaned != reply.text:
                reply = replace(
                    reply, text=cleaned, error_code="GUARDRAIL_REFUSAL"
                )
        return reply

    async def test_connection(self) -> AssistantReply:
        """Tiny round-trip used by the [🧪 تست اتصال] button."""
        return await self.complete(
            [
                {"role": "system", "content": "پاسخ‌هایت حداکثر یک کلمه است."},
                {"role": "user", "content": self.test_prompt},
            ],
            max_tokens=24,
            temperature=0.0,
        )


def _strip_reasoning(text: str) -> str:
    """Drop a reasoning model's `` thinking`` trailer from the visible answer."""
    value = str(text or "")
    if "</think>" in value:
        value = value.split("</think>")[-1]
    stripped = value.lstrip()
    if stripped.startswith("thinking"):
        value = stripped[len("thinking"):]
    return value.strip()


def _status_code(status: int) -> str:
    if status == 401:
        return "INVALID_API_KEY"
    if status == 403:
        return "FORBIDDEN"
    if status == 429:
        return "RATE_LIMITED"
    if status == 404:
        return "ENDPOINT_NOT_FOUND"
    if 500 <= status <= 599:
        return "UPSTREAM_ERROR"
    return f"API_ERROR_{status}"


def _safe_error_text(response: httpx.Response) -> str:
    """Short, redacted error text for the panel (never the sent key)."""
    try:
        body = response.text
    except Exception:  # noqa: BLE001 - body may be unreadable
        log.debug("_safe_error_text: ignored error", exc_info=True)
        return f"HTTP {response.status_code}"
    try:
        parsed = json.loads(body or "{}")
        message = str((parsed.get("error") or {}).get("message") or "")
    except (TypeError, ValueError):
        message = body
    message = " ".join(message.split())[:300]
    return f"HTTP {response.status_code}: {message}" if message else f"HTTP {response.status_code}"


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "DEFAULT_SYSTEM_PROMPT",
    "MASK",
    "MAX_TIMEOUT_SECONDS",
    "SETTINGS_KEY",
    "SUPPORT_HANDLE",
    "SUPPORT_URL",
    "AiAssistantClient",
    "AiAssistantSettings",
    "AiSettingsError",
    "AssistantReply",
]
