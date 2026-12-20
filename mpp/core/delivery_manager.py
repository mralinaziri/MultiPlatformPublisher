from __future__ import annotations

import hashlib
import json
import logging
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..customers.gate import (
    blocked_reason,
    customer_error_code,
    ensure_daily,
    ensure_period,
)
from ..database.clock import utcnow
from ..database.models import (
    AuditLog,
    Customer,
    Delivery,
    DeliveryAttempt,
    Destination,
    FormatterRule,
    PublicationJob,
)
from ..media.converter import image_info, resize_image
from ..media.temp import TempManager
from .error_policy import ErrorClass, classify, is_terminal, may_retry, outcome_class
from .formatter import FormatResult, FormatRule, Formatter, MediaInfo, rule_for
from .platforms_result import PublishResult
from .queue_manager import ClaimedDelivery, QueueManager

log = logging.getLogger(__name__)

# Answers that mean "this chat will not take our post, no matter how often we
# try". A destination that gives one of these in a row loses its place in the
# send cycle instead of being tried again for every new post.
PERMISSION_GUARD_CODES: frozenset[str] = frozenset(
    {
        "PERMISSION_DENIED",
        "BOT_NOT_MEMBER",
        "BOT_REMOVED",
        "BOT_BLOCKED",
        "BOT_NOT_ADMIN",
        "CHAT_WRITE_FORBIDDEN",
        "CHAT_NOT_FOUND",
        "DESTINATION_NOT_FOUND",
        "DESTINATION_INVALID",
        "CHANNEL_INVALID",
        "PEER_ID_INVALID",
    }
)

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"publishing", "stopped", "expired"},
    "publishing": {
        "published", "failed", "needs_manager_review", "stopped", "unknown_result", "pending",
    },
    "published": set(),
    "failed": {"pending"},
    "needs_manager_review": {"pending", "stopped", "published", "expired_in_review"},
    "expired_in_review": set(),
    # A delivery that got too old for the TTL sweep is terminal, not a failure.
    "expired": set(),
    "stopped": {"pending"},
    "unknown_result": set(),
}


def validate_transition(old: str, new: str) -> bool:
    return new in ALLOWED_TRANSITIONS.get(old, set())


@dataclass(frozen=True)
class SendRequest:
    text: str
    caption: str
    media_path: Path | None
    mime_type: str
    destination_platform: str
    destination_external_id: str
    operation_type: str
    account_kind: str = "bot"
    media_paths: tuple[Path, ...] = ()
    media_mime_types: tuple[str, ...] = ()
    # Public asset URL for APIs that require one (Instagram Graph). The local
    # file remains the source of truth; this is only a delivery reference.
    media_url: str = ""
    # Real forward support: original source ref + ids (Telegram forwardMessage).
    source_ref: str = ""
    source_message_ids: tuple[int, ...] = ()


class DeliveryManager:
    def __init__(self, db, adapters: dict, queue: QueueManager,
                 max_attempts: int = 5, temp_root: Path | None = None,
                 metrics=None, credential_store=None, config=None,
                 kill_switch: Callable[[], bool] | None = None,
                 failure_pause_seconds: int = 3600,
                 rate_limiter=None,
                 on_published: Callable[[ClaimedDelivery], None] | None = None,
                 moderation=None, customers=None, routes=None,
                 heavy_work: bool = True, heavy_limits=None,
                 heavy_gate=None) -> None:
        self.db = db
        self.adapters = adapters
        self.queue = queue
        self.max_attempts = max_attempts
        # Repeated hard failures pause only the owning account (never retry
        # forever on the same credentials/session).
        self.failure_pause_seconds = max(60, int(failure_pause_seconds))
        self.temp = TempManager(temp_root) if temp_root else None
        self.metrics = metrics
        self.credential_store = credential_store
        self.config = config
        self.heavy_work = bool(heavy_work)
        if heavy_limits is None:
            from ..config import HeavyWorkConfig

            heavy_limits = HeavyWorkConfig(
                enabled=self.heavy_work, mode="full" if self.heavy_work else "off"
            )
        self.heavy_limits = heavy_limits
        if heavy_gate is None:
            from ..heavy_work import HeavyWorkGate

            heavy_gate = HeavyWorkGate(heavy_limits)
        self.heavy_gate = heavy_gate
        self._account_adapters: dict[tuple[int, str, str], object] = {}
        self.kill_switch = kill_switch
        # Adaptive pacing learns from every outcome (FloodWait, timeouts).
        self.rate_limiter = rate_limiter
        # Optional post-publish hook (e.g. credit accounting).
        self.on_published = on_published
        # Content moderation runs before the wire (never after a failed send).
        self.moderation = moderation
        # Cancels the customer's unsent work when their daily quota is gone.
        self.customers = customers
        # Mirrors per-destination outcomes onto the route panel (live status).
        self.routes = routes
        # Verdict cache: (platform, kind, account, destination) -> (expires, verdict)
        self._permission_cache: dict[tuple, tuple[float, str]] = {}
        # Can this account see the source (required for a real forward)?
        self._source_access_cache: dict[tuple, tuple[float, str]] = {}

    def _adapter_for(self, platform: str, account_kind: str, account_id: int | None):
        """Resolve an account-specific adapter if encrypted credentials exist for it."""
        if account_id is not None and self.credential_store is not None:
            cache_key = (account_id, platform, account_kind)
            cached = self._account_adapters.get(cache_key)
            if cached is not None:
                return cached

            built = self._build_account_adapter(platform, account_kind, account_id)
            if built is not None:
                self._account_adapters[cache_key] = built
                return built

        return self.adapters.get(f"{platform}:{account_kind}") or self.adapters.get(platform)

    def adapter_for(self, platform: str, account_kind: str, account_id: int | None):
        """Public accessor used by the read-only preview in the panel."""
        return self._adapter_for(platform, account_kind, account_id)

    def invalidate_permission(self, external_id: str, platform: str,
                              account_kind: str, account_id: int | None) -> None:
        """Drop a cached getChatMember verdict (e.g. after a membership fix)."""
        self._permission_cache.pop(
            (platform, account_kind, account_id, external_id), None
        )

    def _build_account_adapter(self, platform: str, account_kind: str, account_id: int):
        if platform == "telegram" and account_kind == "bot":
            tg_enabled = True if self.config is None else bool(self.config.telegram.bot_enabled)
            if not tg_enabled:
                return None
            token = self.credential_store.get_bot_token(account_id)
            if token:
                from ..platforms.telegram_bot import TelegramBotAdapter

                api_base = (
                    self.config.telegram.api_base
                    if self.config is not None
                    else "https://api.telegram.org"
                )
                proxy_url = (
                    self.config.telegram.proxy_url
                    if self.config is not None
                    else ""
                )
                proxy_cfg = getattr(self.config, "proxy", None) if self.config is not None else None
                return TelegramBotAdapter(
                    token,
                    api_base,
                    proxy_url=proxy_url,
                    require_proxy=bool(
                        proxy_cfg is not None and proxy_cfg.enabled and proxy_cfg.required
                    ),
                    proxy_host=getattr(proxy_cfg, "host", "127.0.0.1"),
                    proxy_port=(
                        getattr(proxy_cfg, "socks_port", 10808)
                        if getattr(proxy_cfg, "kind", "socks5") == "socks5"
                        else getattr(proxy_cfg, "http_port", 10809)
                    ),
                )
        if platform == "telegram" and account_kind == "user":
            # Personal account (virtual number): joins, adds the bot and sends
            # directly when the group forbids bots.
            from ..platforms.telegram.user_adapter import build_user_adapter

            if self.config is None:
                return None
            return build_user_adapter(self.config)

        if platform == "bale":
            enabled = False if self.config is None else bool(self.config.bale_enabled)
            if not enabled:
                return None
            token = (
                self.credential_store.get_bot_token(account_id)
                or self.credential_store.get_platform_credential(account_id, "bale")
            )
            if token:
                from ..platforms.bale import BaleAdapter

                return BaleAdapter(True, token)

        if platform == "rubika":
            enabled = False if self.config is None else bool(self.config.rubika_enabled)
            if not enabled:
                return None
            token = (
                self.credential_store.get_bot_token(account_id)
                or self.credential_store.get_platform_credential(account_id, "rubika")
            )
            if token:
                from ..platforms.rubika import RubikaAdapter

                return RubikaAdapter(True, token)

        return None

    @staticmethod
    def forward_block_reason(platform: str, forward_mode: str, adapter,
                             source_ref: str) -> str | None:
        """Why a real forward cannot be used here (None = it can).

        Non-Telegram platforms never had a forward path, so they are not
        reported as a rejection.
        """
        if platform != "telegram":
            return None
        if forward_mode != "forward":
            return f"telegram.forward_mode='{forward_mode}' requests a copy"
        if not getattr(adapter, "supports_forward", False):
            return f"adapter {type(adapter).__name__} does not support forwarding"
        if not source_ref:
            return "source channel reference is empty (message has no readable source)"
        return None

    async def _call(self, coro_factory, claimed: ClaimedDelivery, action: str) -> PublishResult:
        """Run one adapter call; an exception means an ambiguous wire result."""
        try:
            return await coro_factory()
        except Exception as exc:
            log.exception("adapter %s failed for delivery %s", action, claimed.delivery_id)
            return PublishResult(
                status="unknown_result",
                error_code="ADAPTER_EXCEPTION",
                error_text=f"{type(exc).__name__}: {exc}",
            )

    def _permission_ttl(self) -> float:
        if self.config is None:
            return 3600.0
        return float(getattr(self.config.scheduler, "permission_cache_seconds", 3600))

    async def _permission_for(self, adapter, key: tuple, external_id: str) -> str:
        """Cached getChatMember verdict (Telegram rate limits are a real cost)."""
        now = time.monotonic()
        cached = self._permission_cache.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]
        verdict = await adapter.check_permission(external_id)
        self._permission_cache[key] = (now + self._permission_ttl(), verdict)
        return verdict

    async def _source_access_for(self, adapter, key: tuple, source_ref: str) -> str:
        """Cached read-access verdict for the source; adapters without a check
        (legacy/fake) keep their existing behaviour."""
        checker = getattr(adapter, "check_source_access", None)
        if checker is None:
            return "permitted"
        now = time.monotonic()
        cached = self._source_access_cache.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]
        try:
            verdict = await checker(source_ref)
            if isinstance(verdict, tuple):
                verdict = verdict[0]
        except Exception:
            log.exception("source access check failed for %s", source_ref)
            verdict = "unknown"
        if verdict not in {"permitted", "denied", "unknown"}:
            verdict = "unknown"
        self._source_access_cache[key] = (now + self._permission_ttl(), verdict)
        return verdict

    @staticmethod
    def _permission_error(code: str) -> bool:
        """Errors that mean the cached permission verdict may be stale."""
        return any(
            marker in code.upper()
            for marker in (
                "403", "PERMISSION", "FORBIDDEN", "ADMIN_REQUIRED",
                "PRIVATE", "BANNED", "PEERIDINVALID", "CHANNELINVALID",
            )
        )

    async def process(self, claimed: ClaimedDelivery) -> str:
        with self.db.session() as session:
            delivery = session.get(Delivery, claimed.delivery_id)
            job = session.get(PublicationJob, delivery.job_id)
            message = job.message
            destination = delivery.destination

            # Owner branding: an optional message template and automatic
            # signature are applied once, before moderation and the wire.
            from ..ui_preferences import decorate_text, load_from_session
            from .text_transform import apply_text_policy

            prefs = load_from_session(session)
            text = decorate_text(message.text or "", prefs)
            # Opt-in rewrite: the source's own @name/t.me link becomes this
            # destination's identity, and optional ad/phone rules apply. The
            # raw message row is never changed; only this delivery's copy is.
            source_refs = [
                str(message.source.external_id or "").lstrip("@")
            ] if message.source is not None else []
            owner_username = ""
            if destination.customer_id:
                owner = session.get(Customer, int(destination.customer_id))
                owner_username = str(owner.telegram_username or "").lstrip("@") if owner else ""
            replacement = ""
            if str(destination.external_id or "").startswith("@"):
                replacement = str(destination.external_id)
            elif owner_username:
                replacement = "@" + owner_username
            text = apply_text_policy(
                text, source_refs=source_refs, replacement=replacement, policy=prefs
            )
            operation_type = delivery.operation_type
            platform = destination.platform
            external_id = destination.external_id
            attempts = delivery.attempts + 1
            delivery.attempts = attempts
            delivery.updated_at = utcnow()

            media_items = [
                (asset.storage_path, asset.mime_type, asset.size_bytes, asset.width, asset.height)
                for asset in message.media_assets
            ]
            source_ref = message.source.external_id if message.source is not None else ""
            try:
                raw_meta = json.loads(message.raw_json or "{}")
            except (ValueError, TypeError):
                raw_meta = {}
            forward_ids: list[int] = []
            for value in raw_meta.get("ids") or []:
                token = str(value).strip()
                if token.isdigit():
                    forward_ids.append(int(token))
            if not forward_ids:
                single = str(message.source_message_id or "").strip()
                if single.isdigit():
                    forward_ids.append(int(single))
            source_message_ids = tuple(forward_ids)
            source_message_id = str(message.source_message_id or "")
            account_kind = destination.account.kind if destination.account else "bot"
            account_id = destination.assigned_account_id
            customer_id = destination.customer_id
            rule = self._rule_for(session, destination)
            session.commit()

        # Story targets get their 9:16 asset here, exactly once, before any
        # adapter call. Text-only posts become a readable text card; images are
        # fitted over a blurred background; ffmpeg is used for video when it is
        # installed. A missing dependency is an explicit review item, never a
        # silent fallback to a wrongly sized post.
        story_mode = (
            self.heavy_limits.effective_mode if self.heavy_work else "off"
        )
        if operation_type == "story" and story_mode == "off":
            return self._finish(
                claimed, "needs_manager_review", "HEAVY_WORK_DISABLED",
                "story/image processing is off on this host (MPP_HEAVY_WORK=0); "
                "publish it on the owner PC or set MPP_HEAVY_WORK=1",
            )

        if operation_type == "story":
            if self.temp is None:
                return self._finish(
                    claimed, "needs_manager_review", "STORY_PREPARATION_FAILED",
                    "story target requires a configured temp directory",
                )
            safe = story_mode == "safe"
            if safe:
                from ..heavy_work import story_limit_problem

                problem = story_limit_problem(media_items, self.heavy_limits)
                if problem:
                    return self._finish(
                        claimed, "needs_manager_review", "HEAVY_WORK_LIMIT",
                        f"story exceeds the server safe limit ({problem}); "
                        "publish it on the owner PC or raise the MPP_HEAVY_* limits",
                    )
                if not self.heavy_gate.try_acquire():
                    self.queue.release_claim(
                        claimed.delivery_id,
                        not_before=utcnow() + timedelta(seconds=30),
                    )
                    log.info(
                        "delivery %s: heavy work slot is busy; returned to the queue",
                        claimed.delivery_id,
                    )
                    return "pending"
            from ..media.transformer import transform_for_story

            def _build_story():
                return transform_for_story(
                    text=text,
                    media_paths=[item[0] for item in media_items],
                    mime_types=[item[1] for item in media_items],
                    out_dir=self.temp.root / "stories",
                )

            try:
                if safe:
                    import asyncio

                    try:
                        asset = await asyncio.wait_for(
                            asyncio.to_thread(_build_story),
                            timeout=float(self.heavy_limits.story_timeout_seconds),
                        )
                    except TimeoutError:
                        return self._finish(
                            claimed, "needs_manager_review", "HEAVY_WORK_LIMIT",
                            "story processing exceeded the server safe time limit "
                            f"({float(self.heavy_limits.story_timeout_seconds):g}s); "
                            "publish it on the owner PC",
                        )
                else:
                    asset = _build_story()
            finally:
                if safe:
                    self.heavy_gate.release()
            if asset is None:
                return self._finish(
                    claimed, "needs_manager_review", "STORY_PREPARATION_FAILED",
                    "could not build a 9:16 story asset (Pillow/ffmpeg unavailable "
                    "or the post has neither readable media nor text)",
                )
            media_items = [asset.as_tuple()]
            log.info(
                "delivery %s: story asset ready (%s, %sx%s)",
                claimed.delivery_id, asset.source_kind, asset.width, asset.height,
            )

        if self.kill_switch is not None and not self.kill_switch():
            # VPN is not isolated (or global stop): never touch the wire, and do
            # not spend one of the delivery's attempts on a local stop.
            self.queue.release_claim(
                claimed.delivery_id, not_before=utcnow() + timedelta(seconds=5)
            )
            log.warning(
                "kill switch active: delivery %s returned to the queue",
                claimed.delivery_id,
            )
            return "pending"

        # Pre-send customer gate: a suspended customer, an exhausted quota or an
        # empty balance must cost ZERO adapter calls. The same rule is already
        # applied when a delivery is claimed (queue_manager.CLAIM_SQL); this is
        # the second line of defence for a customer suspended mid-flight.
        if customer_id is not None:
            code = ""
            reason_text = ""
            reason = ""
            with self.db.session() as session:
                customer = session.get(Customer, customer_id)
                if customer is not None:
                    ensure_period(customer)
                    ensure_daily(customer)
                    reason = blocked_reason(customer)
                    if reason is not None:
                        code = customer_error_code(reason)
                        reason_text = (
                            f"customer '{customer.code}' is blocked "
                            f"({reason}; balance={int(customer.balance or 0)}, "
                            f"quota={int(customer.quota_used or 0)}/"
                            f"{int(customer.quota_limit or 0)})"
                        )
                    session.commit()
            if code:
                log.warning(
                    "delivery %s refused before the wire: %s",
                    claimed.delivery_id, code,
                )
                status = (
                    "cancelled_quota_exhausted" if reason == "daily"
                    else "needs_manager_review"
                )
                result = self._finish(
                    claimed, status, code, reason_text,
                    error_class=classify(code),
                )
                if reason == "daily" and self.customers is not None:
                    # The rest of today's batch is terminal: nothing is carried
                    # over to tomorrow's queue.
                    cancelled = self.customers.cancel_pending_for_quota(customer_id)
                    log.warning(
                        "daily quota exhausted for customer %s: %s pending deliveries cancelled",
                        customer_id, cancelled,
                    )
                return result

        # Moderation runs before any Telegram call: a violating post costs
        # zero API calls and is held for the manager instead.
        if self.moderation is not None:
            verdict = self.moderation.inspect(
                text=text,
                media=[(item[0], item[1]) for item in media_items],
                customer_id=customer_id,
                message_id=claimed.message_id,
            )
            if not verdict.get("allowed", True):
                log.warning(
                    "delivery %s blocked by moderation: %s (%s)",
                    claimed.delivery_id, verdict.get("category"), verdict.get("rule"),
                )
                return self._finish(
                    claimed, "needs_manager_review", "MODERATION_BLOCKED",
                    str(verdict.get("reason_fa") or "moderation"),
                    error_class="permanent",
                )

        adapter = self._adapter_for(platform, account_kind, account_id)
        if adapter is None or not adapter.enabled:
            return self._finish(
                claimed, "needs_manager_review", "ADAPTER_UNAVAILABLE",
                f"no enabled adapter for platform '{platform}'",
            )

        # Tunnel outage is NOT a delivery failure: hold the delivery in pending
        # (with a short backoff) exactly like a VPN outage, and never connect
        # directly around a required proxy.
        wire_ready = getattr(adapter, "wire_ready", None)
        if callable(wire_ready) and not wire_ready():
            self.queue.release_claim(
                claimed.delivery_id, not_before=utcnow() + timedelta(seconds=15)
            )
            log.warning(
                "tunnel down: delivery %s returned to the queue (no direct connection)",
                claimed.delivery_id,
            )
            return "pending"

        caption = text if operation_type == "channel_post" else ""
        forward_mode = "forward"
        if self.config is not None:
            forward_mode = str(getattr(self.config.telegram, "forward_mode", "forward")).lower()
        # Real forward is a Telegram requirement; other platforms keep their
        # own native send semantics (mock stays on `send` for the test suite).
        forward_block = self.forward_block_reason(platform, forward_mode, adapter, source_ref)
        use_forward = platform == "telegram" and forward_block is None
        if use_forward and not source_message_ids:
            return self._finish(
                claimed, "needs_manager_review", "FORWARD_SOURCE_MISSING",
                f"cannot forward from '{source_ref}': no numeric source message id "
                f"(source_message_id={source_message_id!r})",
            )
        if platform == "telegram" and forward_block is not None and forward_mode == "forward":
            log.warning(
                "delivery %s: real forward unavailable (%s); using the copy path",
                claimed.delivery_id, forward_block,
            )
        preflight = await adapter.preflight(
            external_id, operation_type, has_caption=bool(caption)
        )
        if not preflight.ok:
            return self._finish(
                claimed, "needs_manager_review", preflight.code, preflight.reason
            )

        permission_key = (platform, account_kind, account_id, external_id)
        permission = await self._permission_for(adapter, permission_key, external_id)
        if permission != "permitted":
            code = "PERMISSION_DENIED" if permission == "denied" else "PERMISSION_UNKNOWN"
            text = f"destination permission is '{permission}' (only 'permitted' is allowed)"
            # A plain "denied" hides the real cause. The adapter knows whether
            # the bot is missing from the chat or just has no send right, and
            # the operator needs that difference to fix it.
            reason_of = getattr(adapter, "permission_reason", None)
            reason = reason_of(external_id) if callable(reason_of) else ""
            if permission == "denied" and reason == "NOT_MEMBER":
                code = "BOT_NOT_MEMBER"
                text = (
                    "the bot is not a member of this chat (getChatMember: chat not found); "
                    "add the bot to the group as a member"
                )
            elif permission == "denied" and reason == "KICKED":
                code = "BOT_REMOVED"
                text = "the bot was removed (kicked) from this chat; add it back as a member"
            elif permission == "denied" and reason == "GROUP_SEND_RESTRICTED":
                text = (
                    "the group allows only administrators to send messages; open "
                    "'send messages' for members or accept the bot as an administrator"
                )
            elif permission == "denied" and reason == "CHANNEL_NEEDS_ADMIN":
                text = (
                    "a channel accepts posts only from an administrator with "
                    "can_post_messages; a plain member cannot publish"
                )
            elif permission == "denied" and reason == "MUTED":
                text = "the bot is muted in this chat (can_send_messages=false)"
            return self._finish(
                claimed, "needs_manager_review", code, text
            )

        if use_forward:
            fallback = "review"
            if self.config is not None:
                fallback = str(
                    getattr(self.config.telegram, "forward_fallback", "review")
                ).lower()
            verdict = await self._source_access_for(
                adapter, (account_id or 0, source_ref), source_ref
            )
            if verdict != "permitted":
                if fallback == "copy":
                    use_forward = False
                    forward_block = f"source access is '{verdict}'"
                    log.warning(
                        "delivery %s: source '%s' is not readable by this account "
                        "(%s); copying per forward_fallback=copy",
                        claimed.delivery_id, source_ref, verdict,
                    )
                else:
                    return self._finish(
                        claimed, "needs_manager_review", "FORWARD_SOURCE_UNVERIFIED",
                        f"source access is '{verdict}' for the sending account; "
                        "real forward stopped (set telegram.forward_fallback=copy "
                        "only if an unattributed copy is acceptable)",
                    )

        if use_forward:
            # Real forward: the destination shows "Forwarded from <source>".
            request = SendRequest(
                text=text,
                caption=caption,
                media_path=None,
                mime_type="application/octet-stream",
                destination_platform=platform,
                destination_external_id=external_id,
                operation_type=operation_type,
                account_kind=account_kind,
                source_ref=source_ref,
                source_message_ids=source_message_ids,
            )
            started_at = utcnow()
            result = await self._call(lambda: adapter.forward(request), claimed, "forward")
        else:
            media_infos = [
                MediaInfo(size_bytes=size, mime_type=mime, width=width, height=height)
                for (_path, mime, size, width, height) in media_items
            ]
            check = Formatter(rule).check(caption, media_infos)
            if not check.ok:
                check = self._try_fix(check, media_items, rule, caption)
            if not check.ok:
                first = check.violations[0]
                reason = first.message
                if forward_block is not None:
                    # Keep the real forward rejection visible in the panel so a
                    # manager can see why this delivery was copied/reviewed.
                    reason = f"{reason} [real forward unavailable: {forward_block}]"
                return self._finish(
                    claimed, "needs_manager_review", first.code, reason
                )

            media_path: Path | None = None
            mime_type = "application/octet-stream"
            media_paths: tuple[Path, ...] = ()
            media_mime_types: tuple[str, ...] = ()
            if media_items:
                media_path = Path(media_items[0][0])
                mime_type = media_items[0][1]
                media_paths = tuple(Path(item[0]) for item in media_items)
                media_mime_types = tuple(item[1] for item in media_items)

            request = SendRequest(
                text=text,
                caption=caption,
                media_path=media_path,
                mime_type=mime_type,
                destination_platform=platform,
                destination_external_id=external_id,
                operation_type=operation_type,
                account_kind=account_kind,
                media_paths=media_paths,
                media_mime_types=media_mime_types,
                media_url=(
                    self._public_media_url(media_path)
                    if platform == "instagram" else ""
                ),
                source_ref=source_ref,
                source_message_ids=source_message_ids,
            )

            started_at = utcnow()
            result = await self._call(lambda: adapter.send(request), claimed, "send")

        finished_at = utcnow()
        error_class = outcome_class(result.status, result.error_code)
        self._record_attempt(
            claimed.delivery_id, attempts, started_at, finished_at, result, error_class
        )
        if self.rate_limiter is not None:
            self.rate_limiter.record(
                result.status, result.error_code, result.retry_after
            )
        if self.metrics is not None:
            self.metrics.incr("delivery_attempts")
            self.metrics.incr(f"delivery_{result.status}")
            if result.error_code == "FLOOD_WAIT":
                self.metrics.incr("flood_wait")

        if result.error_code == "FLOOD_WAIT":
            # Telegram told us to slow down: pause this account's queue only.
            self.queue.pause_account(claimed.destination_id, result.retry_after or 30)

        if result.error_code and self._permission_error(result.error_code):
            # A real API denial supersedes the cached verdict.
            self._permission_cache.pop(permission_key, None)

        if result.status == "published":
            return self._finish(claimed, "published", remote_id=result.remote_id)

        if result.status == "needs_manager_review":
            return self._finish(
                claimed, "needs_manager_review", result.error_code, result.error_text,
                error_class=error_class,
            )

        if result.status == "unknown_result":
            return self._finish(
                claimed, "unknown_result", result.error_code, result.error_text,
                error_class=ErrorClass.AMBIGUOUS,
            )

        if result.status == "stopped":
            return self._finish(
                claimed, "stopped", result.error_code, result.error_text,
                error_class=error_class,
            )

        if not may_retry(result.error_code):
            # Permanent errors are never retried: the identical request cannot
            # succeed (deleted source, bot removed, invalid chat, no rights).
            # A manager can fix the cause and requeue explicitly.
            target = (
                "failed" if is_terminal(result.error_code) else "needs_manager_review"
            )
            log.warning(
                "delivery %s: permanent error %s -> %s (no retry)",
                claimed.delivery_id, result.error_code, target,
            )
            return self._finish(
                claimed, target, result.error_code, result.error_text,
                error_class=classify(result.error_code),
            )

        if attempts < self.max_attempts:
            delay = result.retry_after or 30
            not_before = utcnow() + timedelta(seconds=max(1, delay))
            self.queue.finish(
                claimed.delivery_id, "pending",
                error_code=result.error_code, error_text=result.error_text,
                not_before=not_before, error_class=error_class.value,
            )
            return "pending"

        paused_account = self.queue.pause_account(
            claimed.destination_id, self.failure_pause_seconds
        )
        if paused_account is not None:
            log.warning(
                "account %s paused for %ss after %d failed attempts (delivery %s)",
                paused_account, self.failure_pause_seconds, attempts,
                claimed.delivery_id,
            )
        return self._finish(
            claimed, "failed", result.error_code, result.error_text,
            error_class=error_class,
        )

    def _rule_for(self, session, destination) -> FormatRule:
        rule = (
            session.query(FormatterRule)
            .filter(FormatterRule.destination_id == destination.id)
            .first()
        )
        if rule is None:
            rule = (
                session.query(FormatterRule)
                .filter(
                    FormatterRule.destination_id.is_(None),
                    FormatterRule.platform.in_(["*", destination.platform]),
                )
                .first()
            )
        if rule is None:
            return rule_for(destination.platform)
        return FormatRule(
            max_caption_len=rule.max_caption_len,
            max_media_caption_len=min(1024, rule.max_caption_len),
            max_image_edge=rule.max_image_edge,
            max_file_mb=rule.max_file_mb,
            allowed_mime_types=tuple(json.loads(rule.allowed_mime_types_json or "[]")),
        )

    def rule_for_destination(self, session, destination) -> FormatRule:
        return self._rule_for(session, destination)

    def _try_fix(self, check: FormatResult, media_items: list[tuple],
                 rule: FormatRule, caption: str) -> FormatResult:
        """Apply permitted technical conversions (resize), then re-check."""
        if not media_items:
            return check
        if not any(v.code in {"IMAGE_TOO_LARGE", "FILE_TOO_LARGE"} for v in check.violations):
            return check

        changed = False
        for idx, (storage_path, mime, size, width, height) in enumerate(media_items):
            if max(width, height) <= rule.max_image_edge and size <= rule.max_file_mb * 1024 * 1024:
                continue
            try:
                data = Path(storage_path).read_bytes()
            except OSError:
                continue
            resized = resize_image(data, rule.max_image_edge)
            if resized is None:
                continue
            info = image_info(resized)
            media_items[idx] = (
                str(self._write_temp(resized, ".jpg")),
                "image/jpeg",
                len(resized),
                info.width if info else 0,
                info.height if info else 0,
            )
            changed = True

        if not changed:
            return check

        new_infos = [
            MediaInfo(size_bytes=item[2], mime_type=item[1], width=item[3], height=item[4])
            for item in media_items
        ]
        return Formatter(rule).check(caption, new_infos)

    def _write_temp(self, data: bytes, suffix: str) -> Path:
        if self.temp is None:
            raise RuntimeError("temp manager not configured")
        digest = hashlib.sha256(data).hexdigest()[:24]
        path = self.temp.root / f"converted-{digest}{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _public_media_url(self, media_path: Path | None) -> str:
        """Public URL for a local asset when the owner mirrors ``data/media``.

        Instagram's Graph API only accepts image_url/video_url. The app never
        uploads anything itself: when external staging is explicitly enabled,
        the owner's CDN/S3 prefix is trusted to mirror the media directory.
        Anything outside that directory, a disabled policy or a missing prefix
        returns an empty string so the adapter fails closed with a clear code.
        """
        if media_path is None or self.config is None:
            return ""
        instagram = getattr(self.config, "instagram", None)
        if instagram is None or not bool(
            getattr(instagram, "allow_external_staging_url", False)
        ):
            return ""
        base = str(getattr(instagram, "staging_base_url", "") or "").strip()
        if not base:
            return ""
        media_root = Path(getattr(self.config, "data_dir", "")) / "media"
        try:
            relative = Path(media_path).resolve().relative_to(media_root.resolve())
        except (OSError, ValueError):
            return ""
        return base.rstrip("/") + "/" + urllib.parse.quote(relative.as_posix())

    def _record_attempt(self, delivery_id: int, attempt_no: int, started_at: datetime,
                        finished_at: datetime, result, error_class=None) -> None:
        with self.db.session() as session:
            session.add(
                DeliveryAttempt(
                    delivery_id=delivery_id,
                    attempt_no=attempt_no,
                    started_at=started_at,
                    finished_at=finished_at,
                    outcome=result.status,
                    error_code=result.error_code,
                    error_text=result.error_text,
                    error_class=(error_class.value if error_class is not None else None),
                    remote_id=result.remote_id,
                )
            )
            session.commit()

    def note_destination_outcome(self, destination_id: int, status: str,
                                error_code: str | None = None,
                                error_text: str | None = None) -> bool:
        """Count permission failures; retire the destination at the limit.

        A success clears the counter. A permanent membership/permission answer
        increments it, and at ``[maintenance] destination_fail_limit`` (5 by
        default) the row is disabled with an audit entry, so the next post does
        not fan out to it. Nothing is deleted: the deliveries already queued
        for it stay put and expire through the normal TTL sweep. A manager
        brings the group back with ``mpp unblock-destinations --apply``.
        """
        limit = 5
        if self.config is not None:
            limit = int(getattr(self.config.maintenance, "destination_fail_limit", 5) or 0)
        code = (error_code or "").upper()
        with self.db.session() as session:
            destination = session.get(Destination, destination_id)
            if destination is None:
                return False
            if status == "published":
                if destination.consecutive_failures or destination.blocked_at:
                    destination.consecutive_failures = 0
                    destination.blocked_at = None
                    destination.last_checked_at = utcnow()
                    session.commit()
                return False
            if code not in PERMISSION_GUARD_CODES:
                return False
            failures = int(destination.consecutive_failures or 0) + 1
            destination.consecutive_failures = failures
            destination.last_error_code = code
            destination.last_error_message = error_text or code
            destination.last_checked_at = utcnow()
            blocked = False
            if limit > 0 and failures >= limit and destination.enabled:
                destination.enabled = False
                destination.blocked_at = utcnow()
                blocked = True
                session.add(
                    AuditLog(
                        actor="engine",
                        action="destination_blocked",
                        target_type="destination",
                        target_id=str(destination.id),
                        detail_json=json.dumps(
                            {"error_code": code, "failures": failures, "limit": limit},
                            ensure_ascii=False,
                        ),
                    )
                )
            session.commit()
        if blocked:
            log.warning(
                "destination %s retired after %d permission failures (%s); "
                "run `mpp unblock-destinations --apply` after fixing it",
                destination_id, failures, code,
            )
        return blocked

    def _finish(self, claimed: ClaimedDelivery, status: str, error_code: str | None = None,
                error_text: str | None = None, remote_id: str | None = None,
                error_class: ErrorClass | None = None) -> str:
        self.queue.finish(
            claimed.delivery_id, status,
            remote_id=remote_id, error_code=error_code, error_text=error_text,
            error_class=(
                error_class.value
                if isinstance(error_class, ErrorClass)
                else (error_class or None)
            ),
        )
        log.info("delivery %s -> %s (%s)", claimed.delivery_id, status, error_code or "")
        if self.routes is not None and status in {
            "published", "failed", "needs_manager_review", "unknown_result", "stopped",
        }:
            try:
                self.routes.record_delivery(
                    claimed.destination_id, status,
                    error_text or error_code or "",
                )
            except Exception:
                log.exception("route status update failed for delivery %s",
                              claimed.delivery_id)
        try:
            self.note_destination_outcome(
                claimed.destination_id, status, error_code, error_text
            )
        except Exception:
            log.exception("destination guard failed for delivery %s", claimed.delivery_id)
        if status == "published" and self.on_published is not None:
            try:
                self.on_published(claimed)
            except Exception:
                log.exception("post-publish hook failed for delivery %s", claimed.delivery_id)
        return status
