from __future__ import annotations

import asyncio
import io
import json
import logging
import platform
import re
import shutil
import sqlite3
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import make_url

from .admin.bot import AdminBot
from .backup import BackupManager
from .bot_admins import BotMenuAdminService
from .collectors import (
    JoinGovernor,
    LinkCollector,
    PipelineResult,
    TelegramBotCollector,
    ingest_and_enqueue,
)
from .collectors.telegram_updates import BotUpdatePoller
from .config import AppConfig, ensure_dirs
from .ops.report import tunnel_line
from .contacts import ContactManager
from .core import (
    CapacityReport,
    ContentEngine,
    DeliveryManager,
    IncomingMedia,
    IncomingMessage,
    Metrics,
    QueueManager,
    RateLimiter,
    RoutingEngine,
    Scheduler,
    SendPolicy,
    StateManager,
    analyze_capacity,
)
from .core.ttl import delivery_ttl_hours
from .customers import CustomerService, PaymentService, PlansService
from .cooperation import (
    BotMembershipVerifier,
    CooperationHealth,
    CooperationNotifier,
    CooperationService,
)
from .cooperation.automation import SmartQueue
from .cooperation.integration import CustomerIntegration
from .cooperation.reputation import Reputation
from .cooperation.watch import (
    MembershipHealthChecker,
    MembershipReconciler,
    MembershipRecoveryEngine,
    MembershipRemovalWatch,
)
from .customers.helpers import HelperService
from .customers.onboarding import OnboardingService
from .database import (
    Account,
    Customer,
    Database,
    Delivery,
    Destination,
    Message,
    PublicationJob,
    PublicationRun,
    Source,
)
from .database.clock import utcnow
from .fa_labels import STATUS_FA
from .hub import HubService
from .logging_setup import configure_logging
from .media import MediaStorage, TempManager
from .moderation import ModerationEngine
from .monitoring import GroupHealthService
from .network import KillSwitch, telegram_dc_validator
from .network.power import allow_sleep, prevent_sleep
from .platforms import build_adapters, build_platform_adapters
from .platforms.bot_admin import BotAdminService
from .platforms.credentials import ApiCredentialService
from .platforms.proxy import resolve_proxy_url
from .platforms.session_manager import SessionManager
from .repetition import RepetitionManager
from .routes import PublishRouteService
from .security import CredentialStore, CryptoBox, MasterKeyManager
from .sub_bots import SubBotService
from .tunnel import TunnelManager
from .tunnel.profiles import TunnelProfileService

log = logging.getLogger(__name__)

# Every counter the engine records, in the words an operator uses. The panel and
# `mpp metrics` print these instead of the internal snake_case names.
METRIC_LABELS_FA: dict[str, str] = {
    "ai_requests": "پرسش از دستیار هوشمند",
    "ai_requests_blocked": "پرسش مسدودشده (سقف روزانه)",
    "ai_requests_failed": "پرسش ناموفق هوش مصنوعی",
    "ai_prompt_tokens": "توکن ورودی هوش مصنوعی",
    "ai_completion_tokens": "توکن خروجی هوش مصنوعی",
    "backup_created": "بکاپ ساخته‌شده",
    "bot_channel_posts_enqueued": "پست کانال وارد صف شد",
    "bot_channel_posts_received": "پست کانال دریافت شد",
    "bot_poll_failures": "خطای اتصال به تلگرام",
    "bot_updates_received": "آپدیت دریافتی از تلگرام",
    "delivery_attempts": "تلاش ارسال",
    "delivery_enqueued": "ارسال قرارگرفته در صف",
    "delivery_published": "ارسال موفق",
    "delivery_failed": "ارسال ناموفق",
    "delivery_needs_manager_review": "منتظر بررسی مدیر",
    "delivery_unknown_result": "نتیجهٔ نامشخص",
    "delivery_stopped": "ارسال متوقف‌شده",
    "flood_wait": "محدودیت تلگرام (FloodWait)",
    "job_enqueued": "پست جدید ساخته شد",
    "media_dedup_hit": "رسانهٔ تکراری (دوباره ذخیره نشد)",
    "message_ingested": "پیام پردازش شد",
    "scheduler_processed": "نوبت پردازش‌شده",
    "join_attempts": "تلاش برای عضویت در گروه",
    "join_success": "عضویت موفق",
    "join_failure": "عضویت ناموفق",
    "destination_access_denied": "دسترسی رد شد",
}

# Delivery states, in plain Persian for the panel and the CLI: the one shared
# table (mpp/fa_labels.py), so the console, the panel and the CLI agree.
STATUS_LABELS_FA = STATUS_FA

# Why a delivery was held, in the words an operator reads. Codes that are not
# in this map fall back to the raw engine text.
ERROR_HINTS_FA: dict[str, str] = {
    "PERMISSION_DENIED": "ربات در این گروه عضو نیست یا اجازهٔ ارسال ندارد",
    "PERMISSION_UNKNOWN": "وضعیت دسترسی این گروه نامشخص است؛ دوباره چک می‌شود",
    "BOT_NOT_MEMBER": "ربات هنوز عضو این گروه نیست",
    "FORWARD_SOURCE_MISSING": "پیام منبع برای فوروارد در دسترس نیست",
    "FORWARD_SOURCE_UNVERIFIED": "حساب ارسال‌کننده به کانال منبع دسترسی ندارد؛ فوروارد واقعی متوقف شد",
    "FORWARD_PARTIAL": "فوروارد ناقص بود (بخشی از آلبوم ارسال نشد)",
    "FORWARD_UNSUPPORTED": "این مقصد فوروارد را پشتیبانی نمی‌کند",
    "FEATURE_DISABLED": "حساب ارسال‌کننده فعال نیست (توکن تنظیم نشده)",
    "FLOOD_WAIT": "تلگرام موقتاً محدودیت گذاشت؛ کمی بعد دوباره تلاش می‌شود",
    "STORY_NOT_SUPPORTED": "استوری قابل فوروارد نیست",
    "MEDIA_MISSING": "رسانهٔ پیام پیدا نشد",
    "MEDIA_UNREADABLE": "فایل رسانه قابل خواندن نیست",
    "EMPTY_MESSAGE": "پیام خالی است و چیزی برای ارسال ندارد",
    "STALE_CLAIM": "نوبت پردازش کهنه شد و به صف برگشت",
    "MANAGER_REJECTED": "مدیر این ارسال را رد کرد",
    "IMAGE_TOO_LARGE": "عکس بزرگ‌تر از حد مجاز تلگرام است",
    "FILE_TOO_LARGE": "فایل بزرگ‌تر از حد مجاز تلگرام است",
    "CAPTION_TOO_LONG": "زیرنویس (caption) بلندتر از حد مجاز تلگرام است",
    "MIME_NOT_ALLOWED": "نوع این فایل برای ارسال مجاز نیست",
    "HEAVY_WORK_DISABLED": "پردازش سنگین روی این سرور خاموش است؛ روی کامپیوتر مالک انجام می‌شود",
    "HEAVY_WORK_LIMIT": "این کار سنگین از سقف امن سرور بیشتر است؛ روی کامپیوتر مالک انجام بده",
}


def explain_error_fa(code: str | None, raw: str | None = "") -> str:
    """Turn an engine error code into one plain Persian sentence."""
    if not code and not raw:
        return ""
    hint = ERROR_HINTS_FA.get(code or "")
    if hint:
        return hint
    return f"{code or ''} {raw or ''}".strip()

TELEGRAM_DC_IPS = ("149.154.167.51", "149.154.175.53", "91.108.56.130")


class App:
    def __init__(self, config: AppConfig, configure_logs: bool = True,
                 live_confirmed: bool = False) -> None:
        self.config = config
        # Explicit runtime approval for REAL sends (CLI --confirm-live).
        # `first_run_armed` in the database is a persisted decision; this flag
        # is the per-process confirmation, so a restart never re-arms the wire.
        self.live_confirmed = bool(live_confirmed)
        ensure_dirs(config)

        self._redaction = None
        if configure_logs:
            self._redaction = configure_logging(
                config.logging.level,
                config.logging.dir,
                config.logging.max_bytes,
                config.logging.backup_count,
                secrets=self._secret_values(),
            )

        self.key_manager = MasterKeyManager(
            config.security.master_key_path,
            config.security.allow_plaintext_fallback,
        )
        key, self.key_source = self.key_manager.load_or_create()
        if self.key_source == "plaintext":
            # Windows default is now allow_plaintext_fallback=false: migrate
            # an existing raw key to DPAPI (backup first), never lose access
            # to already-encrypted credentials.
            key, self.key_source = self.key_manager.ensure_protected(
                config.data_dir / "backups"
            )
        self.crypto = CryptoBox(key)

        self.db = Database(config.db.url, echo=config.db.echo)
        self.db.init()

        self.credentials = CredentialStore(self.db, self.crypto)
        self._register_stored_secrets()
        bot_token = self._resolve_admin_bot_token()
        self.bot_token = bot_token

        self.storage = MediaStorage(config.data_dir / "media")
        self.temp = TempManager(config.data_dir / "media" / "temp")
        # Link downloader: `/dl`, `/mp3`, or any link the owner sends to the
        # manager bot. It owns no table and never touches the queue, so a
        # failed download only answers the chat.
        from .downloader import MediaDownloader
        from .heavy_work import HeavyWorkGate

        # One shared slot bounds heavy jobs on the 512 MB host (safe mode).
        self.heavy_gate = HeavyWorkGate(config.heavy_work)
        self.downloader = MediaDownloader(
            config.root, config.downloader, proxy=config.telegram.proxy_url,
            heavy_work=config.heavy_work.enabled,
            heavy_config=config.heavy_work,
            heavy_gate=self.heavy_gate,
        )
        self.adapters = build_adapters(config, self.crypto, self.db, bot_token=bot_token)
        # Uniform publication engines (Telegram / Instagram / Rubika). The
        # contract is platform-neutral, so a future platform is a registry
        # entry, not a change here. Each engine reuses the legacy sender.
        self.platform_engines = build_platform_adapters(config, self.adapters)
        self.metrics = Metrics(self.db)
        self.content = ContentEngine(self.db, self.storage, metrics=self.metrics)
        # Mixed-platform subscriber routes. Created before the routing engine
        # because an active route owns the destination decision for its source.
        self.routes = PublishRouteService(
            self.db, default_account_id=self._route_default_account
        )
        self.routing = RoutingEngine(
            self.db,
            blocked_keywords=config.telegram.blocked_destination_keywords,
            limit=config.scheduler.max_destinations_per_job,
            publish_routes=self.routes,
        )
        self.queue = QueueManager(self.db, metrics=self.metrics)
        # Pacing is disabled in mock mode (offline, no Telegram limits) and in
        # any explicit test configuration; live sending always uses it.
        self.rate_limiter = RateLimiter(
            self.db,
            SendPolicy(
                max_per_minute=config.scheduler.max_sends_per_minute,
                adaptive=config.scheduler.adaptive_slowdown,
                idle_reset_seconds=config.scheduler.send_idle_reset_seconds,
                resume_grace_seconds=config.scheduler.send_resume_grace_seconds,
            ),
            enabled=not config.mock_mode,
        )
        self.state = StateManager(self.db)
        self.routes.state = self.state
        self.links = LinkCollector(self.db)
        self.join_governor = JoinGovernor(self.db, state_manager=self.state)
        self.contacts = ContactManager(self.db)
        # Owner-facing customer accounts, credit ledger and monitoring. These
        # only read delivery state; the forwarding engine is unchanged.
        self.customers = CustomerService(self.db, self.state)
        self.plans = PlansService(self.db, self.state)
        # Personal Digital Hub: brand content, portfolio, products and project
        # orders. It only owns its own tables; forwarding is untouched.
        self.hub = HubService(self.db, config)
        # Self-service sales: auto signup, card settings and payment receipts.
        self.payments = PaymentService(self)
        self.health = GroupHealthService(self.db, self.state)
        # Owner console: API pairs, bots, tunnel profiles, moderation, chains
        # and the HELP-2026 helper queue. All of these read/write the same DB.
        self.api_credentials = ApiCredentialService(self.db, self.crypto, self.state)
        # AI support assistant: settings row (encrypted key) + async client.
        from .ai import (
            AiAssistantClient,
            AiAssistantSettings,
            AiSupportFlow,
            AiUsageQuota,
        )

        # The client borrows the [proxy] tunnel the Bot API uses: on a filtered
        # network a direct call to the LLM endpoint never leaves the machine.
        self.ai_assistant = AiAssistantSettings(
            self.db, self.crypto, self.state, config=config
        )
        self.ai = AiAssistantClient(self.ai_assistant)
        # Daily caps per customer and per chat: one subscriber must not burn the
        # owner's API credit with repeated messages. Counters feed metrics.
        self.ai_quota = AiUsageQuota(
            self.db, self.ai_assistant, metrics=self.metrics, state=self.state
        )
        # The customer-facing answer path, shared by the manager panel and every
        # sub-bot (a subscriber usually writes to its own bot, not this one).
        self.ai_support = AiSupportFlow(self)
        # A pair added from the panel is enough for the personal-account login
        # (group extraction / joining); it must not need a settings.toml edit.
        self.apply_stored_api_pair()
        # Token checks (getMe) must travel the same route as sending/polling;
        # otherwise a bot that works only through the local tunnel is stored as
        # "network: URLError" and never enabled.
        self.bots = BotAdminService(
            self.db, self.credentials, self.state,
            proxy_url=resolve_proxy_url(config.telegram.proxy_url),
        )
        # Subscriber onboarding: two dedicated bots + the mandatory channel.
        # It writes its verdict on the customer row, which the engine gate reads.
        self.onboarding = OnboardingService(self)
        # One-click sub-bots: builder, edited menus and live dispatchers.
        self.sub_bots = SubBotService(self)
        # Hybrid always-on layer: inert unless [cloud] is enabled with a URL and
        # the engine secret. When active it switches the bots to webhook mode and
        # drains the cloud job queue on this machine.
        from .hybrid import HybridService

        self.hybrid = HybridService(self)
        # Every token added from the panel becomes a managed sub-bot of this
        # forwarder (the manager bot and onboarding slots are excluded).
        self.bots.on_added = self._auto_enroll_bot
        self.tunnel_profiles = TunnelProfileService(config, self.db, self.crypto, self.state)
        # Multi-session Telethon manager: one isolated .session file per user
        # account, each with its own API pair and optional tunnel profile.
        self.sessions = SessionManager(config, self.db, self.api_credentials, self.state)
        self.moderation = ModerationEngine(self.db, self.state)
        self.repetition = RepetitionManager(self, self.state, moderation=self.moderation)
        self.helpers = HelperService(self.db, self.state)
        # Cooperation module: volunteers add the collection's bots to groups.
        # Its own tables, its own verifier; nothing here touches forwarding.
        self.cooperation = CooperationService(self.db, self.state)
        self.cooperation_verifier = BotMembershipVerifier(
            self.credentials,
            api_base=config.telegram.api_base,
            proxy_url=resolve_proxy_url(config.telegram.proxy_url),
        )
        # The matrix asks this verifier for every cell; assigning it here keeps
        # the service constructible without a network stack (tests do that).
        self.cooperation.verifier = self.cooperation_verifier
        # Periodic pass: release expired missions and scan the groups that are
        # due, so a silent queue never keeps a group locked (phase-0 risk #2).
        self.cooperation_health = CooperationHealth(
            self.cooperation, self.cooperation.matrix
        )
        # Phase 2.5: notices go through a queue. The sender is the owner bot;
        # an empty chat id means "every owner id". Nothing is sent from a
        # volunteer's request: the maintenance loop flushes the queue.
        self.cooperation_notifier = CooperationNotifier(
            self.cooperation, self.db, sender=self._send_cooperation_notice
        )
        self.cooperation.notifier = self.cooperation_notifier
        # Phase 5: read-only health pass, reconciliation, recovery and the
        # optional automatic assignment. None of them starts a Bot API call by
        # itself: the maintenance loop drives the health pass on its interval.
        self.cooperation_health_checker = MembershipHealthChecker(
            self.cooperation, self.cooperation.matrix
        )
        self.cooperation_removal = MembershipRemovalWatch(
            self.cooperation, self.db, notifier=self.cooperation_notifier
        )
        self.cooperation_reconciler = MembershipReconciler(
            self.cooperation, self.db
        )
        self.cooperation_recovery = MembershipRecoveryEngine(
            self.cooperation, self.db, notifier=self.cooperation_notifier
        )
        self.cooperation_queue = SmartQueue(self.cooperation, self.db)
        self.cooperation_reputation = Reputation(self.cooperation, self.db)
        # Phase 6: one read-only view that proves the line between cooperation
        # groups and customer groups.
        self.cooperation_integration = CustomerIntegration(self)
        self._cooperation_health_last: Any = None
        try:
            self.cooperation.sync_bots()
            self.cooperation.sync_from_helper_pool()
        except Exception:  # noqa: BLE001 - a fresh DB must still start
            log.exception("cooperation module could not sync its starting data")
        if config.mock_mode or not config.telegram.require_vpn_isolation:
            # Mock mode is fully offline, and a direct connection has no VPN
            # route to isolate: no kill switch in either case.
            self.kill_switch = KillSwitch(None)
        else:
            self.kill_switch = KillSwitch(
                telegram_dc_validator(TELEGRAM_DC_IPS),
                interval_seconds=float(config.scheduler.kill_switch_interval_seconds),
            )
        self.delivery = DeliveryManager(
            self.db, self.adapters, self.queue,
            temp_root=self.temp.root,
            metrics=self.metrics, credential_store=self.credentials, config=config,
            kill_switch=self._kill_switch, rate_limiter=self.rate_limiter,
            on_published=self._on_delivery_published,
            moderation=self.moderation, customers=self.customers,
            routes=self.routes, heavy_work=config.heavy_work.enabled,
            heavy_limits=config.heavy_work, heavy_gate=self.heavy_gate,
        )
        self.scheduler = Scheduler(
            self.db, self.queue, self.delivery, config.scheduler,
            kill_switch=self._kill_switch, metrics=self.metrics,
            on_drain=self._on_scheduler_drain,
            publish_gate=self._publish_allowed,
            rate_limiter=self.rate_limiter,
        )
        # One manager bot collects source-channel posts and publishes them.
        # There is no personal account, Telethon session or MTProto dependency.
        self.bot_collector = TelegramBotCollector(self)
        self.backups = BackupManager(
            self.db, config.backup.dir, self.crypto,
            config.backup.keep_daily, config.backup.keep_weekly,
            metrics=self.metrics,
        )
        # Local tunnel client. Autostart only in live mode: tests and mock runs
        # must never spawn a process. If the listener is already up (the owner
        # started their own client) nothing is started here.
        self.tunnel = TunnelManager(config)
        self._tunnel_autostarted = False
        if config.proxy.autostart and not config.mock_mode:
            outcome = self.tunnel.start()
            if outcome.get("started"):
                self._tunnel_autostarted = not outcome.get("already_running")
                log.info("tunnel ready on %s", outcome.get("listener", ""))
            else:
                log.warning("tunnel autostart failed: %s", outcome.get("reason", ""))

        require_proxy = bool(config.proxy.enabled and config.proxy.required)
        self.bot_admins = BotMenuAdminService(self.db, self.state)
        self.admin_bot: AdminBot | None = None
        if config.telegram.bot_enabled and bot_token and config.telegram.admin_ids:
            self.admin_bot = AdminBot(
                bot_token, config.telegram.admin_ids, self,
                config.telegram.api_base,
                proxy_url=config.telegram.proxy_url,
                panel_url=config.telegram.panel_url,
                require_proxy=require_proxy,
                account_id=self.manager_bot_account_id(),
            )
        # A single poller owns getUpdates for the token. It routes channel posts
        # to the collector and panel commands to the admin bot.
        self.bot_poller: BotUpdatePoller | None = None
        if config.telegram.bot_enabled and bot_token:
            self.bot_poller = BotUpdatePoller(self)
        # Extra glass panels: every other enabled Telegram bot account with a
        # stored token gets its own poller and menu. Telegram allows one
        # getUpdates consumer per token, so this is safe in parallel; these
        # panels never collect channel posts (only the manager bot is an
        # administrator of the source channel).
        # Started and stopped by `_panel_loop` while the app runs, so a bot
        # added/toggled in the panel answers /start without a restart.
        self.panel_pollers: list[BotUpdatePoller] = []
        self._panel_tasks: dict[int, asyncio.Task] = {}
        # Monotonic timestamps for the periodic safety jobs; zero means "due
        # on the first maintenance pass after startup".
        self._last_prune_at = 0.0
        self._last_recheck_at = 0.0
        from .coordination import Coordinator

        self.coordination = Coordinator(config.coordination, app=self)

    def _panel_specs(self, manager_token: str | None = None) -> list[tuple[int, str, str]]:
        """(account_id, label, token) for every bot that should have a menu."""
        from .database.models import SubBotConfig

        # The manager token is normally stored encrypted in the database, so
        # comparing against config.telegram.bot_token alone left the manager
        # bot with a *second* poller on the same token. Two getUpdates
        # consumers steal each other's updates (and fight over 409/webhook).
        manager_token = manager_token or self.bot_token or self.config.telegram.bot_token

        with self.db.session() as session:
            rows = (
                session.query(Account)
                .filter(
                    Account.platform == "telegram",
                    Account.kind == "bot",
                    Account.enabled.is_(True),
                    Account.status == "active",
                )
                .order_by(Account.id)
                .all()
            )
            # A sub-bot owns getUpdates for its token through SubBotService;
            # a second poller would steal its updates.
            sub_bot_ids = {
                int(row.account_id)
                for row in session.query(SubBotConfig.account_id).all()
            }
            accounts = [
                (int(row.id), row.label or f"bot-{row.id}")
                for row in rows
                if int(row.id) not in sub_bot_ids
            ]

        specs: list[tuple[int, str, str]] = []
        for account_id, label in accounts:
            token = self.credentials.get_bot_token(account_id)
            if not token or token == manager_token:
                continue
            specs.append((account_id, label, token))
        return specs

    def _make_panel_poller(self, account_id: int, label: str, token: str) -> BotUpdatePoller:
        from .platforms.telegram_bot import TelegramBotAdapter

        proxy_cfg = self.config.proxy
        adapter = TelegramBotAdapter(
            token,
            self.config.telegram.api_base,
            proxy_url=self.config.telegram.proxy_url,
            require_proxy=bool(proxy_cfg.enabled and proxy_cfg.required),
            proxy_host=proxy_cfg.host,
            proxy_port=(
                proxy_cfg.socks_port if proxy_cfg.kind == "socks5" else proxy_cfg.http_port
            ),
        )
        panel = AdminBot(
            token,
            self.config.telegram.admin_ids,
            self,
            self.config.telegram.api_base,
            proxy_url=self.config.telegram.proxy_url,
            panel_url=self.config.telegram.panel_url,
            require_proxy=bool(proxy_cfg.enabled and proxy_cfg.required),
            account_id=account_id,
        )
        self.register_secret(token)
        return BotUpdatePoller(
            self,
            adapter=adapter,
            admin_bot=panel,
            prefix=f"telegram:{account_id}:",
            # my_chat_member is how Telegram reports this bot being
            # added to a group; it is logged for the operator.
            allowed_updates=["message", "callback_query", "my_chat_member"],
            label=f"panel #{account_id} ({label})",
            account_id=account_id,
        )

    async def _sync_panel_pollers(self) -> None:
        """Start menus for new bots and stop the ones turned off or removed."""
        specs = await asyncio.to_thread(self._panel_specs)
        wanted = {account_id for account_id, _, _ in specs}
        for poller in list(self.panel_pollers):
            if poller.account_id in wanted:
                continue
            poller.request_stop()
            task = self._panel_tasks.pop(poller.account_id, None)
            if task is not None:
                task.cancel()
            self.panel_pollers.remove(poller)
            log.info("panel poller stopped for account #%s", poller.account_id)
        running = {poller.account_id for poller in self.panel_pollers}
        for account_id, label, token in specs:
            if account_id in running:
                continue
            poller = self._make_panel_poller(account_id, label, token)
            self.panel_pollers.append(poller)
            self._panel_tasks[account_id] = asyncio.create_task(poller.run_forever())
            log.info("second glass panel enabled for account #%s (%s)", account_id, label)

    async def _panel_loop(self) -> None:
        while True:
            try:
                await self._sync_panel_pollers()
            except Exception:  # one bad bot must not stop the rest
                log.exception("panel poller sync failed")
            await self.scheduler._sleep_interruptible(10.0)

    def _auto_enroll_bot(self, account_id: int) -> None:
        """Make a freshly added token a live, managed sub-bot.

        A customer's onboarding slots and the manager bot itself are skipped:
        their own updates are collected/published, so a menu poller would eat
        the channel posts they exist for.
        """
        from .database.models import SubBotConfig, SubscriberOnboarding
        from .sub_bots import default_config

        account_id = int(account_id)
        if account_id == self.manager_bot_account_id():
            return
        with self.db.session() as session:
            used = (
                session.query(SubscriberOnboarding)
                .filter(
                    (SubscriberOnboarding.slot1_account_id == account_id)
                    | (SubscriberOnboarding.slot2_account_id == account_id)
                )
                .first()
            )
            if used is not None:
                return
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == account_id)
                .first()
            )
            if row is None:
                row = SubBotConfig(account_id=account_id, enabled=True)
                session.add(row)
            else:
                row.enabled = True
            if not row.config_json:
                row.config_json = json.dumps(default_config(), ensure_ascii=False)
            session.commit()
        try:
            if not self.config.mock_mode:
                # Mock runs (and the test suite) stay completely offline: the
                # bot is enrolled, but no getUpdates loop is opened.
                self.sub_bots.start(account_id)
            log.info("bot #%s enrolled as a sub-bot", account_id)
        except Exception:
            log.exception("could not start sub-bot #%s", account_id)

    async def _sub_bot_supervisor(self) -> None:
        """Keep every enabled sub-bot answering: restart one that died."""
        while not self.scheduler._stop.is_set():
            try:
                started = await asyncio.to_thread(self.sub_bots.start_enabled)
                if started:
                    log.info("sub-bot supervisor (re)started %s bot(s)", started)
            except Exception:
                log.exception("sub-bot supervisor failed")
            await self.scheduler._sleep_interruptible(30.0)

    def _secret_values(self) -> list[str]:
        return [self.config.telegram.bot_token] if self.config.telegram.bot_token else []

    def _register_stored_secrets(self) -> None:
        """Teach log redaction the secrets that live encrypted in the DB."""
        if self._redaction is None:
            return
        try:
            self._redaction.add_secrets(self.credentials.all_stored_secrets())
        except Exception:  # noqa: BLE001 - startup must not fail on a bad row
            log.warning("could not register stored secrets for redaction")

    def register_secret(self, value: str) -> None:
        """Register a freshly decrypted secret (e.g. after an interactive login)."""
        if self._redaction is not None and value:
            self._redaction.add_secrets([value])

    def apply_stored_api_pair(self) -> int | None:
        """Copy the first enabled stored API pair into the runtime config.

        A missing pair in settings.toml is what blocked the personal login with
        "api_id/api_hash not configured". The owner can now add the pair in the
        panel (encrypted) and log in without touching the config file.
        """
        tg = self.config.telegram
        if tg.api_id and tg.api_hash:
            return None
        try:
            rows = [
                row for row in self.api_credentials.list_credentials()
                if row.get("enabled") and row.get("has_secret")
            ]
            if not rows:
                return None
            api_id, api_hash = self.api_credentials.secret(int(rows[0]["id"]))
        except Exception:
            log.warning("could not load a stored API pair for the personal session",
                        exc_info=True)
            return None
        # The config dataclasses are frozen: swap the whole object so every
        # later reader of app.config.telegram sees the pair.
        self.config = replace(
            self.config,
            telegram=replace(tg, api_id=int(api_id), api_hash=str(api_hash)),
        )
        log.info("personal session API pair loaded from credential #%s", rows[0]["id"])
        return int(rows[0]["id"])

    def manager_bot_labels(self) -> tuple[str, ...]:
        """Row labels that mean "the one manager bot".

        The manager bot is ``@alinaziribot`` (``telegram.bot_username``);
        ``manager-bot`` was only ever the label typed during the first setup,
        so both spellings resolve to the same single account. Every other bot
        in the database is a sub-bot.
        """
        labels = ["manager-bot"]
        username = (self.config.telegram.bot_username or "").strip().lstrip("@")
        if username and username not in labels:
            labels.append(username)
        return tuple(labels)

    def _resolve_admin_bot_token(self) -> str:
        """Resolve the fixed manager-bot identity; never pick the first bot."""
        if not self.config.telegram.bot_enabled:
            return ""

        account = None
        configured_id = int(self.config.telegram.admin_bot_account_id or 0)
        with self.db.session() as session:
            if configured_id:
                account = session.get(Account, configured_id)
                if (
                    account is None
                    or account.platform != "telegram"
                    or account.kind != "bot"
                    or not account.enabled
                    or account.status != "active"
                ):
                    log.error(
                        "admin_bot_account_id=%s is not an enabled Telegram bot account",
                        configured_id,
                    )
                    return ""
            else:
                rows = (
                    session.query(Account)
                    .filter(
                        Account.platform == "telegram",
                        Account.kind == "bot",
                        Account.label.in_(self.manager_bot_labels()),
                        Account.enabled.is_(True),
                        Account.status == "active",
                    )
                    .all()
                )
                if len(rows) > 1:
                    log.error(
                        "multiple enabled manager-bot accounts; set "
                        "telegram.admin_bot_account_id explicitly"
                    )
                    return ""
                account = rows[0] if rows else None
            if account is None:
                if self.config.telegram.bot_token:
                    return self.config.telegram.bot_token
                log.warning(
                    "no manager-bot account bound; admin panel will stay disabled "
                    "(set telegram.admin_bot_account_id or label the bot %s)",
                    "/".join(self.manager_bot_labels()),
                )
                return ""
            account_id = int(account.id)

        token = self.credentials.get_bot_token(account_id)
        if not token:
            log.error("manager-bot account #%s has no stored token", account_id)
            return ""
        return token

    def manager_bot_account_id(self) -> int | None:
        """Resolve the single manager-bot account (never 'first bot')."""
        configured = int(self.config.telegram.admin_bot_account_id or 0)
        with self.db.session() as session:
            if configured:
                account = session.get(Account, configured)
                if account is not None and account.platform == "telegram" and account.kind == "bot":
                    return int(account.id)
                return None
            rows = (
                session.query(Account)
                .filter(
                    Account.platform == "telegram",
                    Account.kind == "bot",
                    Account.label.in_(self.manager_bot_labels()),
                    Account.enabled.is_(True),
                    Account.status == "active",
                )
                .all()
            )
            return int(rows[0].id) if len(rows) == 1 else None

    # --------------------------------------------------------- phase 5 tick
    def _cooperation_phase5_tick(self) -> None:
        """Periodic health, removal/reconciliation, and optional assignment."""
        if self.cooperation.emergency_stop_active():
            return
        try:
            interval = int(self.cooperation.setting("health_interval_minutes", 60) or 60)
        except (TypeError, ValueError):
            interval = 60
        now = utcnow()
        last = self._cooperation_health_last
        if last is None or (now - last).total_seconds() >= max(5, interval) * 60:
            self._cooperation_health_last = now
            try:
                max_wait = int(self.cooperation.setting("retry_wait_max_seconds", 300) or 300)
            except (TypeError, ValueError):
                max_wait = 300
            summary = self.cooperation_health_checker.run(max_retry_wait=max_wait)
            log.info(
                "cooperation health: %s group(s), %s check(s), stopped=%s",
                summary.get("checked_groups"), summary.get("checks"),
                summary.get("stopped"),
            )
            self.cooperation_removal.handle()
            self.cooperation_reconciler.reconcile()
            self.cooperation_recovery.apply()
        if self.cooperation.auto_reassign_enabled():
            self.cooperation_queue.assign_due(limit=5)

    # --------------------------------------------------------- publish routes
    def _route_default_account(self, platform: str) -> int | None:
        """Preferred sending account for a new route target.

        Telegram groups go through the manager bot (the only bot guaranteed to
        be an administrator of the source). Instagram and Rubika have no such
        singleton; the route service picks/reuses their configured account.
        """
        if platform == "telegram":
            return self.manager_bot_account_id()
        return None

    def platform_health(self) -> list[dict[str, Any]]:
        """Health of every registered publication engine, for the panels."""
        rows: list[dict[str, Any]] = []
        for name in sorted(self.platform_engines):
            engine = self.platform_engines[name]
            try:
                health = engine.get_health()
                rows.append(health.as_dict())
            except Exception as exc:  # noqa: BLE001 - one engine must not blank the panel
                rows.append(
                    {
                        "platform": name,
                        "ok": False,
                        "authenticated": False,
                        "detail": f"{type(exc).__name__}: {exc}"[:200],
                        "checked_at": "",
                    }
                )
        return rows

    def add_route_destination(self, route_id: int, platform: str,
                              destination_type: str, external_id: str,
                              *, title: str = "", actor: str = "manager") -> dict[str, Any]:
        """Add a target after the platform engine validates its identifier.

        The engine is the single source of truth for what a destination looks
        like; a new platform ships its own validator and this method never
        changes.
        """
        engine = self.platform_engines.get(str(platform or "").strip().lower())
        if engine is not None and not engine.validate_destination(external_id):
            raise ValueError(
                f"شناسهٔ مقصد برای {platform} معتبر نیست: {external_id}"
            )
        if (
            str(destination_type or "").strip().lower() == "story"
            and engine is not None
            and not bool(getattr(engine, "supports_story", False))
        ):
            raise ValueError(
                f"پلتفرم {platform} استوری ندارد؛ کانال یا گروه انتخاب کنید"
            )
        return self.routes.add_destination(
            int(route_id), platform, destination_type, external_id,
            title=title, actor=actor,
        )

    def publish_routes_overview(self) -> list[dict[str, Any]]:
        """Routes plus their live per-destination delivery state."""
        return self.routes.list_routes()

    def toggle_publish_route(self, route_id: int, enabled: bool,
                             actor: str = "manager") -> dict[str, Any]:
        return self.routes.set_enabled(route_id, enabled, actor=actor)

    def publish_routes_text(self) -> str:
        rows = self.routes.list_routes()
        if not rows:
            return (
                "🧭 مسیر انتشار ثبت نشده است.\n"
                "از پنل شیشه‌ای → «مسیرهای انتشار» یک مسیر بسازید."
            )
        lines = [f"🧭 مسیرهای انتشار ({len(rows)}):"]
        for route in rows[:20]:
            state = "✅ فعال" if route["enabled"] else "⏸ غیرفعال"
            lines.append(
                f"#{route['id']} {route['title']} — {state} — "
                f"مبدأ: {route['source_channel'] or '—'}"
            )
            for item in route["destinations"][:6]:
                lines.append(
                    f"   • {item['platform_fa']} / {item['destination_type_fa']}: "
                    f"{item['title'] or item['external_id']} "
                    f"({item['health_status']})"
                )
            if len(route["destinations"]) > 6:
                lines.append(f"   … و {len(route['destinations']) - 6} مقصد دیگر")
        if len(rows) > 20:
            lines.append(f"… و {len(rows) - 20} مسیر دیگر")
        return "\n".join(lines)

    def _kill_switch(self) -> bool:
        return (not self.state.is_global_stop()) and self.kill_switch.is_safe()

    def _on_scheduler_drain(self, summary: dict[str, Any]) -> None:
        self.state.audit("scheduler", "graceful_drain", "window", summary.get("reason", ""), summary)

    def ingest_message(
        self,
        incoming: IncomingMessage,
        *,
        run_id: int | None = None,
        priority: int = 0,
    ) -> PipelineResult:
        """Full ingest pipeline: content -> link catalog -> route -> enqueue."""
        return ingest_and_enqueue(
            content=self.content,
            links=self.links,
            routing=self.routing,
            queue=self.queue,
            incoming=incoming,
            run_id=run_id,
            priority=priority,
        )

    # ------------------------------------------------------------------ setup

    def init_defaults(self) -> None:
        # Owner-editable plan tiers (30/40/50 groups …) are data, not code.
        self.plans.ensure_defaults()
        # Hub texts and the two product cards are seeded once, then edited by
        # the owner; a missing service must not stop the engine from starting.
        try:
            self.hub.ensure_defaults()
        except Exception:  # noqa: BLE001 - publishing never depends on the hub
            log.warning("hub defaults could not be seeded", exc_info=True)
        # Real mode only: a bundled mock adapter must never be selectable in the
        # owner's live database. (Tests run with mock_mode=True and keep it.)
        if not self.config.mock_mode:
            with self.db.session() as session:
                session.query(Account).filter(Account.platform == "mock").update(
                    {Account.enabled: False}
                )
                session.commit()
            self.tunnel_profiles.import_owner_tunnel_file()
        with self.db.session() as session:
            if self.config.mock_mode:
                mock_source = (
                    session.query(Source)
                    .filter(
                        Source.platform == "mock",
                        Source.external_id == "mock-source-1",
                    )
                    .first()
                )
                if mock_source is None:
                    session.add(
                        Source(
                            platform="mock",
                            external_id="mock-source-1",
                            title="Mock source",
                            kind="channel",
                            permission_status="permitted",
                        )
                    )
                mock_account = (
                    session.query(Account)
                    .filter(Account.platform == "mock", Account.label == "mock-account")
                    .first()
                )
                if mock_account is None:
                    session.add(
                        Account(platform="mock", label="mock-account", kind="bot", status="active")
                    )
                session.commit()

        if self.config.mock_mode:
            with self.db.session() as session:
                account = (
                    session.query(Account)
                    .filter(Account.platform == "mock", Account.label == "mock-account")
                    .first()
                )
                mock_destination = (
                    session.query(Destination)
                    .filter(
                        Destination.platform == "mock",
                        Destination.external_id == "@mock-channel",
                    )
                    .first()
                )
                if account is not None and mock_destination is None:
                    session.add(
                        Destination(
                            platform="mock",
                            external_id="@mock-channel",
                            title="Mock channel",
                            kind="channel",
                            assigned_account_id=account.id,
                            enabled=True,
                        )
                    )
                    session.commit()

    # --------------------------------------------------------------- topology

    @staticmethod
    def _clean_external_id(value: str, target_type: str) -> str:
        external_id = (value or "").strip()
        if not external_id:
            raise ValueError(f"{target_type} external id must not be empty")
        return external_id

    def _create_external(self, model, external_id: str, *, platform: str,
                         target_type: str, values: dict[str, Any],
                         action: str, validate=None,
                         audit_extra: dict[str, Any] | None = None,
                         ) -> tuple[int, bool]:
        """Idempotently insert a source/destination row and audit its creation."""
        with self.db.session() as session:
            if validate is not None:
                validate(session)
            existing = (
                session.query(model)
                .filter(model.platform == platform, model.external_id == external_id)
                .first()
            )
            if existing is not None:
                return existing.id, False
            row = model(platform=platform, external_id=external_id, **values)
            session.add(row)
            session.commit()
            row_id = row.id
        self.state.audit(
            "manager", action, target_type, row_id,
            {"external_id": external_id, "platform": platform, **(audit_extra or {})},
        )
        return row_id, True

    def create_source(self, external_id: str, *, title: str = "",
                      platform: str = "telegram", kind: str = "channel",
                      permission: str = "unknown") -> tuple[int, bool]:
        """Add a source channel (idempotent). Returns (source_id, created).

        `permission` defaults to "unknown": a new source is never assumed to be
        readable. The manager bot verifies live access, otherwise the source
        waits for explicit manager approval (`approve_source`).
        """
        external_id = self._clean_external_id(external_id, "source")
        return self._create_external(
            Source, external_id, platform=platform, target_type="source",
            action="add_source",
            values={
                "title": title or external_id,
                "kind": kind,
                "permission_status": permission,
            },
        )

    def create_destination(self, external_id: str, account_id: int, *, title: str = "",
                           platform: str = "telegram", kind: str = "group",
                           helper_pool: bool = False) -> tuple[int, bool]:
        """Add a destination group assigned to a sending account (idempotent)."""
        external_id = self._clean_external_id(external_id, "destination")

        def validate(session) -> None:
            if session.get(Account, account_id) is None:
                raise ValueError(f"account #{account_id} not found")

        destination_id, created = self._create_external(
            Destination, external_id, platform=platform,
            target_type="destination", action="add_destination",
            validate=validate, audit_extra={"account_id": account_id},
            values={
                "title": title or external_id,
                "kind": kind,
                "assigned_account_id": account_id,
                "enabled": True,
                "helper_pool": bool(helper_pool),
            },
        )
        if helper_pool and not created:
            self.set_destination_helper_pool(destination_id, True, actor="import")
        return destination_id, created

    def set_destination_helper_pool(self, destination_id: int, enabled: bool, *,
                                    actor: str = "manager") -> bool:
        """Put one group in (or out of) the HELP-2026 volunteer list."""
        with self.db.session() as session:
            row = session.get(Destination, int(destination_id))
            if row is None:
                raise ValueError("گروه مقصد پیدا نشد")
            if bool(row.helper_pool) == bool(enabled):
                return False
            row.helper_pool = bool(enabled)
            session.commit()
            title = row.title or row.external_id
        self.state.audit(
            actor, "destination_helper_pool", "destination", int(destination_id),
            {"enabled": bool(enabled), "title": title},
        )
        return True

    def helper_pool_rows(self) -> list[dict[str, Any]]:
        """Groups the owner offers to volunteers (no secrets, no links to copy)."""
        with self.db.session() as session:
            rows = (
                session.query(Destination)
                .filter(Destination.helper_pool.is_(True))
                .order_by(Destination.id)
                .all()
            )
            return [
                {
                    "id": int(row.id),
                    "title": row.title or row.external_id,
                    "external_id": row.external_id,
                    "enabled": bool(row.enabled),
                    "invite_link": row.invite_link or "",
                    "assigned_account_id": row.assigned_account_id,
                }
                for row in rows
            ]

    def import_helper_groups(self, rows: list[dict[str, Any]],
                             account_id: int | None = None) -> dict[str, Any]:
        """Import extracted groups straight into the cooperation list."""
        selected = int(account_id or 0) or self.manager_bot_account_id()
        if selected is None:
            raise ValueError("ربات ارسال پیدا نشد؛ اول یک ربات اضافه یا فعال کن")
        imported: list[dict[str, Any]] = []
        existing: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for row in rows:
            external_id = str(row.get("external_id") or "").strip()
            title = str(row.get("title") or "")[:512]
            if not external_id:
                errors.append({"value": title, "error": "شناسهٔ گروه خالی است"})
                continue
            try:
                destination_id, created = self.create_destination(
                    external_id, selected, title=title or external_id,
                    helper_pool=True,
                )
            except ValueError as exc:
                errors.append({"value": external_id, "error": str(exc)})
                continue
            link = str(row.get("link") or "").strip()
            if link:
                with self.db.session() as session:
                    destination = session.get(Destination, destination_id)
                    if destination is not None and not destination.invite_link:
                        destination.invite_link = link
                        session.commit()
            record = {"id": destination_id, "title": title, "external_id": external_id}
            (imported if created else existing).append(record)
        return {
            "imported": imported,
            "existing": existing,
            "errors": errors,
            "account_id": selected,
        }

    def import_cooperation_groups(self, text: str,
                                  *, actor: str = "manager") -> dict[str, Any]:
        """Bulk-add pasted links straight to the cooperation module's queue.

        Parsing is shared with the destination importer (one place for t.me
        links, @usernames and numeric ids); duplicates are refused by the
        module's own unique key, never inserted twice.
        """
        rows: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for index, raw in enumerate((text or "").splitlines(), start=1):
            if not raw.strip():
                continue
            if len(rows) >= self.DESTINATION_IMPORT_LIMIT:
                break
            try:
                parsed = self._parse_destination_line(raw)
            except ValueError as exc:
                errors.append({"line": index, "value": raw.strip()[:120], "error": str(exc)})
                continue
            parsed["source"] = "panel"
            rows.append(parsed)
        result = self.cooperation.add_groups(rows, actor=actor)
        result["errors"] = errors + list(result.get("errors") or [])
        return result

    def cooperation_seed_from_pool(self, *, actor: str = "manager") -> dict[str, Any]:
        """Copy the HELP-2026 destination list into the cooperation queue."""
        return self.cooperation.sync_from_helper_pool(actor=actor)

    DESTINATION_IMPORT_LIMIT = 500

    @staticmethod
    def _parse_destination_line(raw: str) -> dict[str, str]:
        """Turn one pasted group line into (external_id, title, invite link).

        Accepts a plain link / @username / numeric chat id, a two-part
        ``target | title`` line, and the three-part Telegram export lines
        ``12. Group name | -1001234567890 | https://t.me/c/1234567890``.
        ``t.me/c/...`` is member-only, so it is never stored as an invite.
        """
        value = (raw or "").strip().strip("\"'").strip()
        value = " ".join(value.split())
        if not value:
            raise ValueError("خط خالی است")

        def looks_like_target(part: str) -> bool:
            lowered = part.lower()
            return (
                part.startswith("@")
                or "t.me/" in lowered
                or "telegram.me/" in lowered
                or re.fullmatch(r"-?\d+", part) is not None
            )

        def invite_of(part: str) -> str:
            lowered = part.lower()
            if "t.me/" not in lowered and "telegram.me/" not in lowered:
                return ""
            rest = re.split(
                r"t(?:elegram)?\.me/", part, maxsplit=1, flags=re.IGNORECASE
            )[1]
            segments = [seg for seg in rest.split("?", 1)[0].split("/") if seg]
            if not segments:
                return ""
            path = segments[0]
            if path.lower() == "joinchat" and len(segments) > 1:
                return f"https://t.me/+{segments[1]}"
            return f"https://t.me/{path}" if path.startswith("+") else ""

        parts = [part.strip() for part in value.split("|") if part.strip()]
        title = ""
        for part in parts:
            if not looks_like_target(part) and not title:
                title = re.sub(r"^\s*\d+\s*[.)-]\s*", "", part).strip()
        targets = [part for part in parts if looks_like_target(part)]
        if not targets:
            raise ValueError("فقط لینک t.me، @یوزرنیم یا آیدی عددی قابل استفاده است")
        invite_link = next(
            (link for link in (invite_of(part) for part in targets) if link), ""
        )
        numeric = next(
            (part for part in targets if re.fullmatch(r"-?\d+", part)), ""
        )
        named = next(
            (
                part for part in targets
                if part.startswith("@") or invite_of(part) == "" and (
                    "t.me/" in part.lower() or "telegram.me/" in part.lower()
                )
            ),
            "",
        )

        if numeric:
            external_id = numeric
            title = title or numeric
        elif named:
            if named.startswith("@"):
                name = named[1:].strip()
            else:
                rest = re.split(
                    r"t(?:elegram)?\.me/", named, maxsplit=1, flags=re.IGNORECASE
                )[1]
                segments = [seg for seg in rest.split("?", 1)[0].split("/") if seg]
                if not segments:
                    raise ValueError("لینک ناقص است")
                name = segments[0].lstrip("@")
            if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", name):
                raise ValueError("یوزرنیم معتبر نیست")
            external_id = "@" + name
            title = title or name
        else:
            external_id = invite_link
            title = title or f"گروه دعوتی {invite_link.rsplit('/', 1)[-1][:10]}"
        return {"external_id": external_id, "title": title, "invite_link": invite_link}

    def import_destinations(self, text: str, account_id: int | None = None, *,
                            helper_pool: bool = False) -> dict[str, Any]:
        """Bulk-add pasted group links, one per line; duplicates are reported."""
        selected = int(account_id or 0) or self.manager_bot_account_id()
        if selected is None:
            raise ValueError("ربات ارسال پیدا نشد؛ اول یک ربات اضافه یا فعال کن")
        lines = (text or "").splitlines()
        if not any(line.strip() for line in lines):
            raise ValueError("متنی برای افزودن نیست")
        if sum(1 for line in lines if line.strip()) > self.DESTINATION_IMPORT_LIMIT:
            raise ValueError(
                f"حداکثر {self.DESTINATION_IMPORT_LIMIT} خط در هر بار مجاز است"
            )
        with self.db.session() as session:
            if session.get(Account, selected) is None:
                raise ValueError("ربات انتخاب‌شده پیدا نشد")

        imported: list[dict[str, Any]] = []
        existing: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        seen: set[str] = set()
        for index, raw in enumerate(lines, start=1):
            if not raw.strip():
                continue
            try:
                parsed = self._parse_destination_line(raw)
            except ValueError as exc:
                errors.append({"line": index, "value": raw.strip()[:120], "error": str(exc)})
                continue
            external_id = parsed["external_id"]
            if external_id in seen:
                continue
            seen.add(external_id)
            try:
                destination_id, created = self.create_destination(
                    external_id, selected, title=parsed["title"], kind="group",
                    helper_pool=helper_pool,
                )
            except ValueError as exc:
                errors.append({"line": index, "value": raw.strip()[:120], "error": str(exc)})
                continue
            if parsed["invite_link"]:
                with self.db.session() as session:
                    row = session.get(Destination, destination_id)
                    if row is not None and not row.invite_link:
                        row.invite_link = parsed["invite_link"]
                        session.commit()
            record = {
                "id": destination_id,
                "title": parsed["title"],
                "external_id": external_id,
            }
            (imported if created else existing).append(record)
        return {
            "imported": imported,
            "existing": existing,
            "errors": errors,
            "account_id": selected,
        }

    def accounts_overview(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.query(Account).order_by(Account.id).all()
            items = [
                {
                    "id": account.id,
                    "platform": account.platform,
                    "label": account.label,
                    "kind": account.kind,
                    "enabled": bool(account.enabled),
                }
                for account in rows
            ]
        for item in items:
            item["has_bot_token"] = self.credentials.has_bot_token(item["id"])
            item["has_session"] = self.credentials.has_platform_credential(
                item["id"], item["platform"]
            )
        return items

    async def verify_source_access(
        self, external_id: str, platform: str = "telegram",
    ) -> tuple[str, str]:
        """Ask the manager bot whether it is an admin of this source channel."""
        if platform != "telegram":
            return "unknown", "live access check is only available for Telegram"
        adapter = self.adapters.get("telegram:bot")
        if adapter is None or not getattr(adapter, "enabled", False):
            return "unknown", (
                "manager bot is not configured; set telegram.bot_enabled and "
                "a bot token, then manager approval is required"
            )
        checker = getattr(adapter, "check_source_access", None)
        if checker is None:
            return "unknown", (
                "adapter cannot verify source access; manager approval required"
            )
        return await checker(external_id)

    async def verify_destination_access(
        self, external_id: str, account_id: int, platform: str = "telegram",
    ) -> str:
        """Verify that the assigned account can post in the destination."""
        with self.db.session() as session:
            account = session.get(Account, account_id)
            if account is None or account.platform != platform:
                return "unknown"
            kind = account.kind
        adapter = self.delivery.adapter_for(platform, kind, account_id)
        if adapter is None:
            return "unknown"
        return await adapter.check_permission(external_id)

    def verify_destination_group(self, destination_id: int) -> dict[str, Any]:
        """Is the destination's bot really inside that group? (HELP-2026)

        Returns ``{"status": active|missing_bot|unknown, "error": str}``: only
        a real ``permitted`` answer from the platform's own permission check
        counts as active. A transport failure or a missing token stays
        ``unknown`` so a volunteer is never confirmed on a guess.
        """
        with self.db.session() as session:
            destination = session.get(Destination, int(destination_id))
            if destination is None:
                return {"status": "unknown", "error": "گروه مقصد پیدا نشد"}
            external_id = str(destination.external_id or "")
            platform = destination.platform
            account_id = int(destination.assigned_account_id or 0)
        if not external_id:
            return {"status": "unknown", "error": "شناسهٔ گروه مقصد خالی است"}
        if not account_id:
            return {"status": "unknown", "error": "ربات مقصد تخصیص داده نشده است"}
        try:
            verdict = asyncio.run(
                self.verify_destination_access(external_id, account_id, platform)
            )
        except Exception as exc:  # noqa: BLE001 - an unknown answer is reported
            return {"status": "unknown", "error": type(exc).__name__}
        if verdict in {"permitted", "active"}:
            return {"status": "active", "error": ""}
        if verdict == "denied":
            return {
                "status": "missing_bot",
                "error": "ربات در این گروه عضو یا ادمین نیست",
            }
        return {
            "status": "unknown",
            "error": "پاسخ تلگرام برای بررسی عضویت مشخص نبود",
        }

    def delete_bot_token(self, account_id: int, actor: str = "manager") -> bool:
        """Remove only the bot token (with an audit record)."""
        with self.db.session() as session:
            account = session.get(Account, account_id)
            if account is None or account.platform != "telegram" or account.kind != "bot":
                return False
        removed = self.credentials.delete_bot_token(account_id)
        self.state.audit(
            actor, "delete_bot_token", "account", account_id, {"removed": removed}
        )
        return removed

    def set_account_enabled(self, account_id: int, enabled: bool,
                            actor: str = "manager") -> bool:
        with self.db.session() as session:
            account = session.get(Account, account_id)
            if account is None:
                return False
            account.enabled = bool(enabled)
            account.status = "active" if enabled else "disabled"
            session.commit()
        self.state.audit(
            actor, "enable_account" if enabled else "disable_account",
            "account", account_id,
        )
        return True

    def approve_source(self, source_id: int, *, approve: bool = True,
                       actor: str = "manager") -> bool:
        """Manager decision for a source whose access was not verified live."""
        with self.db.session() as session:
            source = session.get(Source, source_id)
            if source is None:
                return False
            source.permission_status = "permitted" if approve else "denied"
            session.commit()
            external_id = source.external_id
        self.state.audit(
            actor,
            "approve_source" if approve else "deny_source",
            "source",
            source_id,
            {"external_id": external_id},
        )
        return True

    def sources_overview(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.query(Source).order_by(Source.id).all()
            return [
                {
                    "id": source.id,
                    "platform": source.platform,
                    "external_id": source.external_id,
                    "title": source.title,
                    "permission_status": source.permission_status,
                    "enabled": bool(source.enabled),
                }
                for source in rows
            ]

    # ------------------------------------------------------------- first run

    def is_first_run_armed(self) -> bool:
        return self.state.is_first_run_armed()

    def arm_first_run(self, *, disarm: bool = False, actor: str = "manager") -> None:
        """Manager approval required before the first REAL forward is sent."""
        self.state.set_first_run_armed(not disarm)
        self.state.audit(
            actor,
            "disarm_first_run" if disarm else "arm_first_run",
            "setting",
            "first_run_armed",
        )
        if not disarm and self.state.is_global_stop():
            self.set_global_stop(False)

    def _publish_allowed(self) -> bool:
        # An owner pause stops sends even in mock mode; a global stop, a
        # missing first-run approval or a missing per-process live confirmation
        # stops real publication only.
        if self.coordination.helper:
            # PC helper: the server owns the queue; never send from the local copy.
            return False
        if self.state.is_forwarding_paused():
            return False
        if self.config.mock_mode:
            return True
        return self.state.is_first_run_armed() and self.live_confirmed

    def live_send_enabled(self) -> bool:
        """May this process talk to Telegram at all (sends AND polling)?"""
        if self.config.mock_mode:
            return True
        return self.state.is_first_run_armed() and self.live_confirmed

    def mode_banner(self) -> str:
        """One explicit line the operator sees before anything can be sent."""
        mode = "MOCK" if self.config.mock_mode else "LIVE"
        armed = "yes" if self.state.is_first_run_armed() else "no"
        confirmed = "yes" if self.live_confirmed else "no"
        proxy = "configured" if self.config.telegram.proxy_url else "none"
        vpn = "required" if self.config.telegram.require_vpn_isolation else "off"
        sends = "allowed" if self._publish_allowed() else "BLOCKED"
        return (
            f"mode={mode} armed={armed} live_confirmed={confirmed} "
            f"vpn_isolation={vpn} proxy={proxy} sends={sends}"
        )

    def preview_pending(self, limit: int = 10) -> list[dict[str, Any]]:
        """Read-only preview of the next forwards (no network, no state change)."""
        forward_mode = str(getattr(self.config.telegram, "forward_mode", "forward")).lower()
        with self.db.session() as session:
            jobs = (
                session.query(PublicationJob)
                .filter(PublicationJob.status.in_(["queued", "running"]))
                .order_by(PublicationJob.created_at.asc())
                .limit(limit)
                .all()
            )
            rows: list[dict[str, Any]] = []
            for job in jobs:
                message = job.message
                source_ref = message.source.external_id if message.source is not None else ""
                destinations: list[dict[str, Any]] = []
                pending = [d for d in job.deliveries if d.status == "pending"]
                for delivery in pending:
                    destination = delivery.destination
                    account_kind = destination.account.kind if destination.account else "bot"
                    adapter = self.delivery.adapter_for(
                        destination.platform, account_kind, destination.assigned_account_id
                    )
                    if adapter is None:
                        block: str | None = (
                            f"no enabled adapter for platform '{destination.platform}'"
                        )
                    else:
                        block = DeliveryManager.forward_block_reason(
                            destination.platform, forward_mode, adapter, source_ref
                        )
                    destinations.append(
                        {
                            "destination": f"{destination.platform}:{destination.external_id}",
                            "operation": delivery.operation_type,
                            "forward_block": block,
                            # One authoritative decision; renderers never re-derive it.
                            "mode": "copy" if block else "forward",
                        }
                    )
                rows.append(
                    {
                        "message_id": message.id,
                        "text": (message.text or "")[:80],
                        "source_ref": source_ref,
                        "pending_deliveries": len(pending),
                        "destinations": destinations,
                    }
                )
            return rows

    def create_run(self) -> int:
        with self.db.session() as session:
            run = PublicationRun(status="running")
            session.add(run)
            session.commit()
            return run.id

    # ------------------------------------------------------------------- demo

    def seed_demo(self, count: int = 3, with_image: bool = False,
                  album: int = 0) -> list[int]:
        self.init_defaults()
        with self.db.session() as session:
            source = session.query(Source).filter(Source.platform == "mock").first()
            if source is None:
                raise RuntimeError("mock source missing")
            source_id = source.id

        run_id = self.create_run()
        message_ids: list[int] = []
        for index in range(count):
            media: list[IncomingMedia] = []
            if with_image:
                data = _make_demo_image(index)
                if data:
                    media = [
                        IncomingMedia(data, f"demo-{index}.png", "image/png", 1200, 800)
                    ]
            if album > 1:
                media = []
                for item in range(album):
                    data = _make_demo_image(item)
                    if data:
                        media.append(
                            IncomingMedia(
                                data, f"demo-{index}-{item}.png", "image/png", 1200, 800
                            )
                        )
            res = self.ingest_message(
                IncomingMessage(
                    source_id=source_id,
                    source_message_id=f"demo-{index}-{uuid.uuid4().hex[:8]}",
                    date=utcnow(),
                    text=f"پیام آزمایشی شماره {index + 1} از منبع شبیه‌ساز",
                    media=media,
                    raw={"demo": True, "index": index},
                ),
                run_id=run_id,
            )
            message_ids.append(res.message_id)
        return message_ids

    async def run_demo(self, count: int = 3, with_image: bool = False,
                       album: int = 0) -> list[dict[str, Any]]:
        message_ids = self.seed_demo(count, with_image=with_image, album=album)
        for _ in range(max(4, count * 4)):
            processed = await self.scheduler.run_once(force=True)
            if not processed:
                break
            await asyncio.sleep(0.02)
        return self.demo_report(message_ids)

    def demo_report(self, message_ids: list[int]) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(Delivery, Destination, PublicationJob, Message)
                .join(Destination, Delivery.destination_id == Destination.id)
                .join(PublicationJob, Delivery.job_id == PublicationJob.id)
                .join(Message, PublicationJob.message_id == Message.id)
                .filter(PublicationJob.message_id.in_(message_ids))
                .order_by(Delivery.id)
                .all()
            )
            return [
                {
                    "delivery_id": delivery.id,
                    "message": message.text,
                    "destination": destination.external_id,
                    "platform": destination.platform,
                    "operation": delivery.operation_type,
                    "status": delivery.status,
                    "remote_id": delivery.remote_id,
                    "error_code": delivery.last_error_code,
                    "attempts": delivery.attempts,
                }
                for delivery, destination, job, message in rows
            ]

    # ---------------------------------------------------------------- status

    def queue_lag(self) -> dict[str, Any]:
        from datetime import timedelta

        stats = self.queue.stats()
        published = self.metrics.sum(
            "delivery_published", since=utcnow() - timedelta(hours=1)
        )
        rate_per_min = published / 60.0
        backlog = stats["pending"] + stats["publishing"]
        eta_seconds = None
        if backlog and rate_per_min > 0:
            eta_seconds = int(backlog / rate_per_min * 60)
        return {
            **stats,
            "backlog": backlog,
            "rate_per_min": round(rate_per_min, 2),
            "eta_seconds": eta_seconds,
        }

    def check_alerts(self) -> list[dict[str, str]]:
        from datetime import datetime, timedelta

        lag = self.queue_lag()
        alerts: list[dict[str, str]] = []

        blocked = self.customers.blocked_destinations()
        if blocked:
            alerts.append({
                "code": "CUSTOMER_SERVICE_BLOCKED",
                "message": f"{blocked} گروه به‌دلیل پایان اعتبار/سهمیهٔ مشتری متوقف است",
            })

        if lag["backlog"] and lag["eta_seconds"] is None:
            alerts.append({
                "code": "NO_THROUGHPUT",
                "message": "صف کار دارد ولی در یک ساعت گذشته هیچ ارسالی موفق نشده است",
            })

        if lag["eta_seconds"] is not None and lag["backlog"]:
            now = datetime.now()
            end = self.config.scheduler.window_end
            try:
                end_hour, end_minute = (int(x) for x in end.split(":"))
                closing = now.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
                if closing <= now:
                    # Window already closed today: the next chance is tomorrow.
                    closing = closing + timedelta(days=1)
                remaining = max(0, int((closing - now).total_seconds()))
                if lag["eta_seconds"] > remaining:
                    alerts.append({
                        "code": "QUEUE_WILL_NOT_FINISH",
                        "message": (
                            f"تخمین تخلیهٔ صف {lag['eta_seconds']} ثانیه است ولی تا پایان "
                            f"بازهٔ کاری {remaining} ثانیه مانده"
                        ),
                    })
            except ValueError:  # no usable window: skip the ETA warning
                pass

        if lag["unknown_result"]:
            alerts.append({
                "code": "UNKNOWN_RESULT",
                "message": f"{lag['unknown_result']} ارسال نتیجهٔ نامشخص دارد",
            })
        if lag["needs_manager_review"]:
            alerts.append({
                "code": "NEEDS_REVIEW",
                "message": f"{lag['needs_manager_review']} ارسال منتظر بررسی مدیر است",
            })
        if not self.config.mock_mode and not self.is_first_run_armed():
            alerts.append({
                "code": "FIRST_RUN_NOT_ARMED",
                "message": (
                    "ارسال واقعی منتظر تأیید مدیر است "
                    "(در ربات: /arm یا دستور mpp arm)"
                ),
            })
        if not self.config.mock_mode:
            if self.bot_poller is None:
                alerts.append({
                    "code": "BOT_POLLER_DISABLED",
                    "message": "دریافت پست از کانال خاموش است؛ پست جدیدی جمع‌آوری نمی‌شود",
                })
            else:
                bot_status = self.bot_poller.status()
                last_poll = bot_status.get("last_poll")
                if not last_poll:
                    alerts.append({
                        "code": "BOT_NOT_POLLED",
                        "message": "ربات هنوز اولین دریافت از تلگرام را کامل نکرده است",
                    })
                else:
                    try:
                        age = (utcnow() - datetime.fromisoformat(last_poll)).total_seconds()
                    except (TypeError, ValueError):
                        age = 0
                    if age > 120:
                        alerts.append({
                            "code": "BOT_POLL_STALE",
                            "message": f"آخرین دریافت موفق از تلگرام {int(age)} ثانیه پیش بود",
                        })
        if self.state.is_global_stop():
            alerts.append({
                "code": "GLOBAL_STOP",
                "message": "انتشار به‌صورت سراسری متوقف شده است",
            })
        for paused in lag.get("paused_accounts", []):
            alerts.append({
                "code": "ACCOUNT_PAUSED",
                "message": (
                    f"حساب #{paused['account_id']} ({paused['label']}) برای "
                    f"{paused['paused_for_seconds']} ثانیه متوقف شده است"
                ),
            })
        return alerts

    def metrics_text(self, hours: float = 24.0) -> str:
        snapshot = self.metrics.snapshot(hours)
        lines = [f"📊 آمار {int(hours)} ساعت اخیر:"]
        if not snapshot:
            lines.append("هنوز هیچ رویدادی ثبت نشده است.")
            return "\n".join(lines)
        rows = [
            (METRIC_LABELS_FA.get(name, name), value)
            for name, value in snapshot.items()
        ]
        for label, value in sorted(rows):
            lines.append(f"{label}: {value:g}")
        return "\n".join(lines)

    def status(self) -> dict[str, Any]:
        return {
            "mock_mode": self.config.mock_mode,
            "mode": "MOCK" if self.config.mock_mode else "LIVE",
            "live_confirmed": self.live_confirmed,
            "live_send_enabled": self.live_send_enabled(),
            "require_vpn_isolation": bool(self.config.telegram.require_vpn_isolation),
            "proxy_configured": bool(self.config.telegram.proxy_url),
            "global_stop": self.state.is_global_stop(),
            "forwarding_paused": self.state.is_forwarding_paused(),
            "first_run_armed": self.is_first_run_armed(),
            "rate_limit": self.rate_limiter.status(),
            "queue": self.queue.stats(),
            "queue_lag": self.queue_lag(),
            "alerts": self.check_alerts(),
            "metrics": self.metrics.snapshot(24),
            "adapters": {name: adapter.enabled for name, adapter in self.adapters.items()},
            "key_source": self.key_source,
            "window": (
                f"{self.config.scheduler.window_start}-{self.config.scheduler.window_end}"
                if getattr(self.config.scheduler, "window_enabled", True)
                else "24/7"
            ),
            "bot": self.bot_poller.status() if self.bot_poller is not None else {
                "enabled": False,
                "collector": self.bot_collector.stats(),
            },
            "panels": [panel.status() for panel in self.panel_pollers],
            "python": platform.python_version(),
        }

    def status_text(self) -> str:
        stats = self.status()
        queue = stats["queue"]
        lag = stats["queue_lag"]
        alerts = stats["alerts"]
        lines = [
            "وضعیت سامانه",
            f"حالت Mock: {'روشن' if stats['mock_mode'] else 'خاموش'}",
            f"توقف سراسری: {'بله' if stats['global_stop'] else 'خیر'}",
            (
                "اولین اجرای واقعی: تأییدشده"
                if stats["first_run_armed"]
                else "اولین اجرای واقعی: در انتظار تأیید مدیر (/arm)"
            ),
            f"پنجره: {stats['window']}",
            f"در انتظار: {queue['pending']} | در حال ارسال: {queue['publishing']}",
            f"منتظر بررسی: {queue['needs_manager_review']} | نامشخص: {queue['unknown_result']}",
            f"نرخ انتشار: {lag['rate_per_min']}/دقیقه | تخمین تخلیه: {lag['eta_seconds'] or '—'} ثانیه",
            f"کلید رمزنگاری: {stats['key_source']}",
            f"تونل: {tunnel_line(self)}",
            (
                "ربات مدیر: فعال | "
                f"آپدیت‌های دریافتی: {stats.get('bot', {}).get('collector', {}).get('updates', {})}"
                if stats.get("bot", {}).get("enabled")
                else "ربات مدیر: غیرفعال (توکن/Bot API تنظیم نشده)"
            ),
        ]
        if alerts:
            lines.append("هشدارها:")
            for alert in alerts:
                lines.append(f"- {alert['message']}")
        return "\n".join(lines)

    def queue_text(self) -> str:
        stats = self.queue.stats()
        lines = ["📋 وضعیت صف"]
        for status, count in sorted(stats["by_status"].items()):
            lines.append(f"{STATUS_LABELS_FA.get(status, status)}: {count}")
        lines.append(
            f"قدیمی‌ترین مورد در نوبت: {stats['oldest_pending_seconds']} ثانیه"
        )
        return "\n".join(lines)

    def review_rows(self, limit: int = 50) -> list[tuple]:
        with self.db.session() as session:
            rows = (
                session.query(Delivery, Destination, PublicationJob, Message)
                .join(Destination, Delivery.destination_id == Destination.id)
                .join(PublicationJob, Delivery.job_id == PublicationJob.id)
                .join(Message, PublicationJob.message_id == Message.id)
                .filter(Delivery.status == "needs_manager_review")
                .order_by(Delivery.id.desc())
                .limit(limit)
                .all()
            )
            return [
                (
                    delivery.id,
                    delivery.status,
                    destination.title or f"{destination.platform}:{destination.external_id}",
                    explain_error_fa(delivery.last_error_code, delivery.last_error_text),
                    (message.text or "")[:60],
                )
                for delivery, destination, job, message in rows
            ]

    def review_text(self, limit: int = 20) -> str:
        rows = self.review_rows(limit)
        if not rows:
            return "موردی برای بررسی نیست."
        lines = ["تحویل‌های منتظر بررسی:"]
        for row in rows:
            lines.append(f"#{row[0]} | {row[2]} | {row[3]}")
        return "\n".join(lines)

    def approve_delivery(self, delivery_id: int, approve: bool = True) -> bool:
        with self.db.session() as session:
            delivery = session.get(Delivery, delivery_id)
            if delivery is None or delivery.status != "needs_manager_review":
                return False
            delivery.status = "pending" if approve else "stopped"
            delivery.last_error_code = None if approve else "MANAGER_REJECTED"
            delivery.last_error_text = None if approve else "rejected by manager"
            delivery.not_before = None
            delivery.updated_at = utcnow()
            job_id = delivery.job_id
            session.commit()
        self.queue.finalize_job(job_id)
        self.state.audit(
            "manager", "approve_delivery" if approve else "reject_delivery",
            "delivery", delivery_id,
        )
        return True

    def approve_job_deliveries(self, job_id: int | None = None, approve: bool = True) -> int:
        """Requeue (or reject) every delivery awaiting review, optionally only
        for one job, so a blocked post does not have to be approved one by one."""
        with self.db.session() as session:
            query = session.query(Delivery).filter(Delivery.status == "needs_manager_review")
            if job_id is not None:
                query = query.filter(Delivery.job_id == job_id)
            rows = query.all()
            affected_jobs = {row.job_id for row in rows}
            for delivery in rows:
                delivery.status = "pending" if approve else "stopped"
                delivery.last_error_code = None if approve else "MANAGER_REJECTED"
                delivery.last_error_text = None if approve else "rejected by manager"
                delivery.not_before = None
                delivery.updated_at = utcnow()
            session.commit()
        for affected_job in affected_jobs:
            self.queue.finalize_job(affected_job)
        self.state.audit(
            "manager", "approve_deliveries" if approve else "reject_deliveries",
            "job" if job_id is not None else "delivery",
            job_id if job_id is not None else "all",
            {"count": len(rows)},
        )
        return len(rows)

    def set_global_stop(self, value: bool) -> None:
        self.state.set_global_stop(value)
        self.state.audit("manager", "global_stop", "setting", "global_stop", {"value": value})

    # ------------------------------------------- customer credits & monitoring

    def _on_delivery_published(self, claimed) -> None:
        """Post-success hook: debit exactly one credit for this delivery."""
        try:
            result = self.customers.charge_delivery(
                claimed.delivery_id, claimed.destination_id
            )
        except Exception:
            log.exception("credit charge failed for delivery %s", claimed.delivery_id)
            return
        if result and result.get("charged"):
            log.info(
                "delivery %s charged to customer %s (balance %s)",
                claimed.delivery_id, result.get("customer_code"), result.get("balance"),
            )

    def pause_forwarding(self, actor: str = "manager") -> None:
        """Pause sends only: collection, panel and queue inspection keep working."""
        self.state.set_forwarding_paused(True)
        self.state.audit(actor, "pause_forwarding", "setting", "forwarding_paused",
                         {"value": True})

    def resume_forwarding(self, actor: str = "manager") -> None:
        self.state.set_forwarding_paused(False)
        self.state.audit(actor, "resume_forwarding", "setting", "forwarding_paused",
                         {"value": False})

    def is_forwarding_paused(self) -> bool:
        return self.state.is_forwarding_paused()

    def group_health(self) -> list[dict[str, Any]]:
        return self.health.rows()

    def group_history(self, destination_id: int, limit: int = 50) -> list[dict[str, Any]]:
        return self.health.group_history(destination_id, limit=limit)

    def reactivate_destination(self, destination_id: int, actor: str = "manager") -> bool:
        """Re-enable an existing group; error memory is never cleared."""
        return self.health.reactivate(destination_id, actor=actor)

    def error_feed(self, limit: int = 200, class_key: str | None = None
                   ) -> list[dict[str, Any]]:
        return self.health.error_feed(limit=limit, class_key=class_key)

    def monitoring_summary(self) -> dict[str, Any]:
        return self.health.summary()

    def diagnostics(self) -> dict[str, Any]:
        """Local, read-only diagnostics. Never returns a token or a key."""
        from .database import Backup
        from .monitoring.health import (
            database_file_size,
            env_note,
            free_disk_gb,
            secrets_policy_note,
            task_scheduler_status,
        )

        db_health = self.health.database_health(self.config.db.url)
        with self.db.session() as session:
            backups = (
                session.query(Backup).order_by(Backup.id.desc()).limit(5).all()
            )
            last_backup = (
                {
                    "path": backups[0].path,
                    "kind": backups[0].kind,
                    "created_at": backups[0].created_at,
                    "size_bytes": backups[0].size_bytes,
                }
                if backups
                else None
            )
            backup_count = session.query(Backup).count()
        log_files = []
        try:
            log_files = sorted(
                (p for p in self.config.logging.dir.glob("mpp.log*") if p.is_file()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:3]
        except OSError:
            log_files = []
        bot_status = self.bot_poller.status() if self.bot_poller is not None else {
            "enabled": False,
        }
        return {
            "database": {
                **db_health,
                "size_bytes": database_file_size(self.config.db.url),
                "path": self.config.db.url.split("sqlite:///")[-1],
            },
            "disk_free_gb": free_disk_gb(self.config.data_dir),
            "backup": {
                "dir": str(self.config.backup.dir),
                "enabled": bool(self.config.backup.enabled),
                "count": int(backup_count),
                "last": last_backup,
            },
            "logs": {
                "dir": str(self.config.logging.dir),
                "files": [{"path": str(p), "size_bytes": p.stat().st_size} for p in log_files],
                "level": self.config.logging.level,
            },
            "scheduler": {
                "window": (
                    f"{self.config.scheduler.window_start}-{self.config.scheduler.window_end}"
                    if getattr(self.config.scheduler, "window_enabled", True)
                    else "۲۴/۷"
                ),
                "batch_size": self.config.scheduler.batch_size,
                "batch_gap_seconds": self.config.scheduler.batch_gap_seconds,
                "inter_batch_gap_seconds": self.config.scheduler.inter_batch_gap_seconds,
                "poll_interval_seconds": self.config.scheduler.poll_interval_seconds,
            },
            "mode": {
                "mock_mode": bool(self.config.mock_mode),
                "global_stop": self.state.is_global_stop(),
                "forwarding_paused": self.state.is_forwarding_paused(),
                "first_run_armed": self.is_first_run_armed(),
            },
            "bot": {
                "enabled": bool(bot_status.get("enabled")),
                "last_poll": bot_status.get("last_poll"),
                "last_error": bot_status.get("last_error"),
                "failures": bot_status.get("failures"),
            },
            "secrets": {"key_source": self.key_source, "note": secrets_policy_note()},
            "task_scheduler": task_scheduler_status(),
            "adapters": {name: adapter.enabled for name, adapter in self.adapters.items()},
            "env": env_note(),
        }

    def send_expiry_reminders(self, now: datetime | None = None) -> dict[str, int]:
        """DM a 3-day and a 1-day expiry reminder to each linked customer.

        Runs once per day per threshold. Failures leave the day unmarked so the
        next maintenance tick retries; nothing is sent in mock mode.
        """
        summary = {"sent": 0, "failed": 0, "skipped": 0}
        if self.config.mock_mode or self.admin_bot is None:
            return summary
        now = now or utcnow()
        pending: list[tuple[int, str, str, int]] = []
        with self.db.session() as session:
            rows = (
                session.query(Customer)
                .filter(
                    Customer.status == "active",
                    Customer.subscription_expires_at.isnot(None),
                    Customer.telegram_user_id.isnot(None),
                    Customer.telegram_user_id != "",
                )
                .all()
            )
            for customer in rows:
                expires = customer.subscription_expires_at
                if expires is None or expires <= now:
                    continue
                total = (expires - now).total_seconds()
                days = int(total // 86400) + (1 if total % 86400 else 0)
                if days not in (1, 3):
                    continue
                last = customer.last_expiry_reminder_date
                if last is not None and last.date() == now.date():
                    continue
                pending.append(
                    (int(customer.id), str(customer.telegram_user_id), customer.code, days)
                )
        for customer_id, chat_id, code, days in pending:
            text = (
                f"⏳ اشتراک شما {days} روز دیگر به پایان می‌رسد.\n"
                f"کد مشتری: {code}\n\n"
                "برای تمدید، از دکمهٔ زیر تعرفه‌ها را ببینید یا با پشتیبانی در تماس باشید."
            )
            try:
                markup = {
                    "inline_keyboard": [[{
                        "text": "📦 مشاهده تعرفه‌ها و تمدید",
                        "callback_data": "cust:plans",
                    }]]
                }
                message_id = asyncio.run(self.admin_bot.send(chat_id, text, markup))
            except Exception as exc:  # noqa: BLE001 - retried on the next tick
                log.warning("expiry reminder to %s failed: %s", customer_id, exc)
                summary["failed"] += 1
                continue
            if not message_id:
                summary["failed"] += 1
                continue
            with self.db.session() as session:
                customer = session.get(Customer, customer_id)
                if customer is not None:
                    customer.last_expiry_reminder_date = now
                    session.commit()
            summary["sent"] += 1
        return summary

    def flush_credit_notices(self, limit: int = 10) -> dict[str, int]:
        """Send queued customer balance notices (never in mock mode)."""
        summary = {"sent": 0, "failed": 0, "skipped": 0}
        if self.config.mock_mode:
            return summary
        notices = self.customers.pending_notices(limit)
        for notice in notices:
            if self.admin_bot is None:
                summary["skipped"] += 1
                break
            chat = notice.get("notify_chat") or ""
            if not chat:
                self.customers.mark_notified(
                    notice["transaction_id"], error="گروه اعلان تعیین نشده است"
                )
                summary["failed"] += 1
                continue
            try:
                message_id = asyncio.run(self.admin_bot.send(chat, notice["text"]))
            except Exception as exc:  # noqa: BLE001 - retried on the next tick
                self.customers.mark_notified(
                    notice["transaction_id"], error=f"{type(exc).__name__}: {exc}"
                )
                summary["failed"] += 1
                continue
            if message_id:
                self.customers.mark_notified(notice["transaction_id"])
                summary["sent"] += 1
            else:
                self.customers.mark_notified(
                    notice["transaction_id"], error="ارسال پیام ناموفق بود"
                )
                summary["failed"] += 1
        return summary

    async def _credit_notice_loop(self) -> None:
        while not self.scheduler._stop.is_set():
            try:
                await asyncio.to_thread(self.flush_credit_notices)
            except Exception:
                log.exception("credit notice flush failed")
            await self.scheduler._sleep_interruptible(60.0)

    def unknown_rows(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(Delivery, Destination, PublicationJob, Message)
                .join(Destination, Delivery.destination_id == Destination.id)
                .join(PublicationJob, Delivery.job_id == PublicationJob.id)
                .join(Message, PublicationJob.message_id == Message.id)
                .filter(Delivery.status == "unknown_result")
                .order_by(Delivery.id.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": delivery.id,
                    "destination": f"{destination.platform}:{destination.external_id}",
                    "title": destination.title or "",
                    "operation": delivery.operation_type,
                    "attempts": delivery.attempts,
                    "error_code": delivery.last_error_code,
                    "error_text": delivery.last_error_text,
                    "reason": explain_error_fa(delivery.last_error_code, delivery.last_error_text),
                    "message": (message.text or "")[:80],
                    "updated_at": str(delivery.updated_at),
                }
                for delivery, destination, job, message in rows
            ]

    def resolve_unknown_delivery(
        self,
        delivery_id: int,
        decision: str,
        *,
        remote_id: str = "",
        actor: str = "manager",
    ) -> bool:
        """Explicit manager resolution for `unknown_result` (never automatic).

        Valid decisions:
        - "confirmed_sent": manager verified the post arrived in the destination.
        - "confirmed_not_sent": manager verified the post did NOT arrive -> safe re-queue.
        - "stop": manager cancels this delivery permanently.
        """
        if decision not in {"confirmed_sent", "confirmed_not_sent", "stop"}:
            raise ValueError(f"invalid unknown_result decision: {decision!r}")

        with self.db.session() as session:
            delivery = session.get(Delivery, delivery_id)
            if delivery is None or delivery.status != "unknown_result":
                return False
            if decision == "confirmed_sent":
                delivery.status = "published"
                delivery.remote_id = remote_id or "confirmed-by-manager"
                delivery.last_error_code = None
                delivery.last_error_text = None
            elif decision == "confirmed_not_sent":
                delivery.status = "pending"
                delivery.not_before = None
                delivery.last_error_code = "MANAGER_REQUEUED_UNKNOWN"
                delivery.last_error_text = "manager verified message was not delivered"
            else:
                delivery.status = "stopped"
                delivery.last_error_code = "MANAGER_STOPPED_UNKNOWN"
                delivery.last_error_text = "stopped by manager after unknown_result"
            delivery.updated_at = utcnow()
            job_id = delivery.job_id
            session.commit()

        self.queue.finalize_job(job_id)
        self.state.audit(
            actor,
            f"resolve_unknown:{decision}",
            "delivery",
            delivery_id,
            {"remote_id": remote_id} if remote_id else {},
        )
        return True

    # ------------------------------------------------- topology & capacity

    def destinations_overview(self) -> list[dict[str, Any]]:
        now = utcnow()
        with self.db.session() as session:
            rows = (
                session.query(Destination, Account)
                .outerjoin(Account, Destination.assigned_account_id == Account.id)
                .order_by(Destination.id)
                .all()
            )
            items: list[dict[str, Any]] = []
            for dest, acc in rows:
                flood_sec = 0
                if acc is not None and acc.flood_until and acc.flood_until > now:
                    flood_sec = int((acc.flood_until - now).total_seconds())
                items.append({
                    "id": dest.id,
                    "platform": dest.platform,
                    "external_id": dest.external_id,
                    "title": dest.title,
                    "kind": dest.kind,
                    "enabled": bool(dest.enabled),
                    "story_enabled": bool(dest.story_enabled),
                    "account_id": acc.id if acc else None,
                    "account_label": acc.label if acc else "—",
                    "account_kind": acc.kind if acc else "—",
                    "flood_seconds": flood_sec,
                })
            return items

    def toggle_destination(self, destination_id: int, enabled: bool) -> bool:
        with self.db.session() as session:
            dest = session.get(Destination, destination_id)
            if dest is None:
                return False
            dest.enabled = bool(enabled)
            session.commit()
        self.state.audit(
            "manager",
            "enable_destination" if enabled else "disable_destination",
            "destination",
            destination_id,
        )
        return True

    def audit_rows(self, limit: int = 50) -> list[dict[str, Any]]:
        from .database import AuditLog, Customer
        from .identity import (
            TARGET_FA,
            audit_actor,
            customer_label,
            destination_label,
            helper_label,
        )

        with self.db.session() as session:
            rows = (
                session.query(AuditLog)
                .order_by(AuditLog.id.desc())
                .limit(limit)
                .all()
            )
            def label_for(target_type: str, target_id: str) -> str:
                if not target_type:
                    return ""
                if target_type == "customer" and str(target_id).isdigit():
                    row = session.get(Customer, int(target_id))
                    return customer_label(row) if row is not None else "مشتری"
                if target_type == "helper" and str(target_id).isdigit():
                    from .database import Helper

                    row = session.get(Helper, int(target_id))
                    return helper_label(row) if row is not None else "همکار"
                if target_type == "destination" and str(target_id).isdigit():
                    from .database import Destination

                    row = session.get(Destination, int(target_id))
                    return destination_label(row) if row is not None else "مقصد"
                if target_type == "telegram_session" and str(target_id).isdigit():
                    from .database import Account

                    row = session.get(Account, int(target_id))
                    return (row.label or "سشن تلگرام") if row is not None else "سشن تلگرام"
                return TARGET_FA.get(target_type, target_type)

            return [
                {
                    "id": r.id,
                    "actor": audit_actor(r.actor),
                    "action": r.action,
                    "target": label_for(r.target_type or "", r.target_id or ""),
                    "detail": r.detail_json,
                    "created_at": str(r.created_at),
                }
                for r in rows
            ]

    def links_overview(self, limit: int = 50) -> list[dict[str, Any]]:
        from .database import Link

        with self.db.session() as session:
            rows = session.query(Link).order_by(Link.id.desc()).limit(limit).all()
            return [
                {
                    "id": r.id,
                    "url": r.normalized_url,
                    "status": r.status,
                    "joined_by_system": bool(r.joined_by_system),
                    "created_at": str(r.created_at),
                }
                for r in rows
            ]

    def capacity_report(
        self,
        *,
        target_destinations: int | None = None,
        target_posts_per_day: int = 15,
    ) -> CapacityReport:
        return analyze_capacity(
            self.db,
            self.config.scheduler,
            target_destinations=target_destinations,
            target_posts_per_day=target_posts_per_day,
        )

    def capacity_text(
        self,
        *,
        target_destinations: int | None = None,
        target_posts_per_day: int = 15,
    ) -> str:
        rep = self.capacity_report(
            target_destinations=target_destinations,
            target_posts_per_day=target_posts_per_day,
        )
        lines = [
            "تحلیل ظرفیت و گلوگاه ناوگان",
            f"پنجره فعالیت: {rep.window_hours} ساعت ({self.config.scheduler.window_start}-{self.config.scheduler.window_end})",
            f"توان هر اکانت: {rep.per_account_per_hour}/ساعت | {rep.per_account_per_day}/روز",
            f"اکانت‌های فعال موازی: {rep.effective_parallel_accounts} (از {rep.active_accounts})",
            f"بار هدف روزانه: {rep.target_deliveries_per_day} تحویل ({rep.enabled_destinations} مقصد × {rep.target_posts_per_day} پست)",
            f"ظرفیت کل ناوگان در پنجره: {rep.fleet_daily_capacity} تحویل",
            f"شلوغ‌ترین اکانت: {rep.hottest_account_destinations} مقصد (~{rep.bottleneck_hours_needed} ساعت)",
            f"حداقل اکانت پیشنهادی: {rep.recommended_min_accounts} | وضعیت: {'✅ قابل انجام در پنجره' if rep.feasible_in_window else '⚠️ نیازمند افزایش اکانت/توازن'}",
        ]
        for warn in rep.warnings:
            lines.append(f"- هشدار: {warn}")
        return "\n".join(lines)

    async def simulate_scale(
        self,
        *,
        accounts: int = 4,
        destinations: int = 300,
        messages: int = 15,
        album: int = 0,
    ) -> dict[str, Any]:
        """Provision a mock topology (e.g. 4 accounts x 75 = 300 destinations) and drain."""
        import dataclasses
        import time

        if not self.config.mock_mode:
            raise RuntimeError("simulate_scale is only allowed in mock_mode=true")

        self.init_defaults()
        with self.db.session() as session:
            source = session.query(Source).filter(Source.platform == "mock").first()
            source_id = source.id

            acc_ids: list[int] = []
            for idx in range(accounts):
                label = f"sim-acc-{idx + 1}"
                acc = (
                    session.query(Account)
                    .filter(Account.platform == "mock", Account.label == label)
                    .first()
                )
                if acc is None:
                    acc = Account(platform="mock", label=label, kind="bot", status="active")
                    session.add(acc)
                    session.flush()
                acc_ids.append(acc.id)

            for d_idx in range(destinations):
                ext = f"@sim-dest-{d_idx + 1:03d}"
                dest = (
                    session.query(Destination)
                    .filter(Destination.platform == "mock", Destination.external_id == ext)
                    .first()
                )
                assigned = acc_ids[d_idx % len(acc_ids)]
                if dest is None:
                    session.add(
                        Destination(
                            platform="mock",
                            external_id=ext,
                            title=f"Simulated Channel {d_idx + 1}",
                            kind="channel",
                            assigned_account_id=assigned,
                            enabled=True,
                        )
                    )
                else:
                    dest.assigned_account_id = assigned
                    dest.enabled = True
            session.commit()

        # Run simulation with zero artificial sleep while keeping full SQLite WAL + Formatter + FSM
        orig_sched = self.scheduler.config
        orig_latency = self.adapters["mock"].config.latency_ms
        self.scheduler.config = dataclasses.replace(
            orig_sched,
            batch_gap_seconds=0.0,
            inter_batch_gap_seconds=0.0,
            poll_interval_seconds=0.0,
            max_concurrent_accounts=max(accounts, orig_sched.max_concurrent_accounts),
        )
        self.adapters["mock"].config = dataclasses.replace(
            self.adapters["mock"].config, latency_ms=0
        )
        try:
            started = time.monotonic()
            run_id = self.create_run()
            enqueued_deliveries = 0
            for m_idx in range(messages):
                media: list[IncomingMedia] = []
                if album > 1:
                    data = _make_demo_image(m_idx)
                    if data:
                        media = [
                            IncomingMedia(data, f"sim-{m_idx}-{k}.png", "image/png", 1200, 800)
                            for k in range(album)
                        ]
                res = self.ingest_message(
                    IncomingMessage(
                        source_id=source_id,
                        source_message_id=f"sim-{uuid.uuid4().hex[:10]}-{m_idx}",
                        date=utcnow(),
                        text=f"پست شبیه‌سازی مقیاس بالا شماره {m_idx + 1} بدون تغییر محتوا — https://t.me/+InviteCaseToken{m_idx}",
                        media=media,
                        raw={"simulation": True, "index": m_idx},
                    ),
                    run_id=run_id,
                )
                enqueued_deliveries += len(res.delivery_ids)

            processed = 0
            max_ticks = max(20, enqueued_deliveries * 2)
            for _ in range(max_ticks):
                step = await self.scheduler.run_once(force=True)
                processed += step
                if self.queue.stats()["pending"] == 0:
                    break
            elapsed = max(1e-6, time.monotonic() - started)
        finally:
            self.scheduler.config = orig_sched
            self.adapters["mock"].config = dataclasses.replace(
                self.adapters["mock"].config, latency_ms=orig_latency
            )

        cap = self.capacity_report(target_posts_per_day=messages)
        return {
            "accounts": accounts,
            "destinations_seeded": destinations,
            "messages": messages,
            "enqueued_deliveries": enqueued_deliveries,
            "processed_deliveries": processed,
            "elapsed_seconds": round(elapsed, 3),
            "engine_throughput_per_sec": round(processed / elapsed, 1),
            "queue": self.queue.stats(),
            "capacity_plan": cap.to_dict(),
        }

    # ---------------------------------------------------------------- gaps

    def open_gaps(self, limit: int = 50) -> list[dict[str, Any]]:
        from .database import SourceGap

        with self.db.session() as session:
            rows = (
                session.query(SourceGap)
                .filter(SourceGap.status == "open")
                .order_by(SourceGap.detected_at.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": gap.id,
                    "source_id": gap.source_id,
                    "after": gap.after_message_id,
                    "before": gap.before_message_id,
                    "size": gap.gap_size,
                    "detected_at": str(gap.detected_at),
                }
                for gap in rows
            ]

    def resolve_gap(self, gap_id: int) -> bool:
        from .database import SourceGap

        with self.db.session() as session:
            gap = session.get(SourceGap, gap_id)
            if gap is None:
                return False
            gap.status = "resolved"
            gap.resolved_at = utcnow()
            session.commit()
        return True

    def recent_deliveries(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(Delivery, Destination, PublicationJob, Message)
                .join(Destination, Delivery.destination_id == Destination.id)
                .join(PublicationJob, Delivery.job_id == PublicationJob.id)
                .join(Message, PublicationJob.message_id == Message.id)
                .order_by(Delivery.id.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": delivery.id,
                    "status": delivery.status,
                    "destination": f"{destination.platform}:{destination.external_id}",
                    "operation": delivery.operation_type,
                    "attempts": delivery.attempts,
                    "error_code": delivery.last_error_code,
                    "error_text": delivery.last_error_text,
                    "remote_id": delivery.remote_id,
                    "message": (message.text or "")[:80],
                    "updated_at": str(delivery.updated_at),
                }
                for delivery, destination, job, message in rows
            ]

    # --------------------------------------------------------------- dry run

    def dry_run(self, message_id: int) -> list[dict[str, Any]]:
        """Preview routing + formatter results without touching the network."""
        from .core import Formatter, MediaInfo

        routes = self.routing.routes_for(message_id)
        if not routes:
            return []
        with self.db.session() as session:
            message = session.get(Message, message_id)
            if message is None:
                return []
            text = message.text or ""
            media_infos = [
                MediaInfo(
                    size_bytes=asset.size_bytes,
                    mime_type=asset.mime_type,
                    width=asset.width,
                    height=asset.height,
                )
                for asset in message.media_assets
            ]
            results: list[dict[str, Any]] = []
            for route in routes:
                destination = session.get(Destination, route.destination_id)
                if destination is None:
                    continue
                rule = self.delivery.rule_for_destination(session, destination)
                caption = text if route.operation_type == "channel_post" else ""
                check = Formatter(rule).check(caption, media_infos)
                adapter = self.adapters.get(destination.platform)
                results.append({
                    "destination_id": destination.id,
                    "destination": f"{destination.platform}:{destination.external_id}",
                    "operation": route.operation_type,
                    "adapter_enabled": bool(adapter and adapter.enabled),
                    "ok": check.ok,
                    "violations": [
                        {"code": v.code, "fixable": v.fixable, "message": v.message}
                        for v in check.violations
                    ],
                })
            return results

    # ---------------------------------------------------------------- backup

    def create_backup(self, kind: str = "manual") -> dict[str, Any]:
        return self.backups.create(kind=kind)

    def maybe_auto_backup(self) -> dict[str, Any] | None:
        if not self.config.backup.enabled:
            return None
        if not self.config.heavy_work.enabled:
            # Automatic backups are a heavy job on a small host. Manual backup
            # from the panel/CLI still works when the owner asks for one.
            return None
        return self.backups.maybe_auto_backup()

    # ---------------------------------------------------------------- doctor

    def doctor(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "python": platform.python_version(),
            "platform": f"{platform.system()} {platform.release()}",
            "mode": self.mode_banner(),
            "key_source": self.key_source,
            "heavy_work": {
                "enabled": bool(self.config.heavy_work.enabled),
                "mode": self.config.heavy_work.effective_mode,
                "max_concurrent": int(self.config.heavy_work.max_concurrent),
                "max_download_mb": int(self.config.heavy_work.max_download_mb),
                "download_timeout_seconds": float(
                    self.config.heavy_work.download_timeout_seconds
                ),
                "max_story_mb": float(self.config.heavy_work.max_story_mb),
                "max_story_pixels": int(self.config.heavy_work.max_story_pixels),
                "story_timeout_seconds": float(
                    self.config.heavy_work.story_timeout_seconds
                ),
            },
            "coordination": self.coordination.status(),
            "adapters": {name: adapter.enabled for name, adapter in self.adapters.items()},
            "global_stop": self.state.is_global_stop(),
            "rate_limit": self.rate_limiter.status(),
            "bot": self.bot_poller.status() if self.bot_poller is not None else {
                "enabled": False,
            },
        }
        # Tunnel / proxy state: addresses and reachability only. No credential,
        # token or imported tunnel secret ever reaches this report.
        try:
            from .platforms.proxy import listener_ready, redact_proxy_url

            proxy_cfg = self.config.proxy
            socks_ok = listener_ready(proxy_cfg.host, int(proxy_cfg.socks_port))
            http_ok = listener_ready(proxy_cfg.host, int(proxy_cfg.http_port))
            result["proxy"] = {
                "enabled": bool(proxy_cfg.enabled),
                "required": bool(proxy_cfg.required),
                "type": proxy_cfg.kind,
                "host": proxy_cfg.host,
                "socks_port": int(proxy_cfg.socks_port),
                "http_port": int(proxy_cfg.http_port),
                "socks_listener_ready": socks_ok,
                "http_listener_ready": http_ok,
                "http_listener_required": proxy_cfg.kind == "http",
                "telegram_ready": bool(
                    http_ok if proxy_cfg.kind == "http" else socks_ok
                ),
                "telegram_proxy_url": redact_proxy_url(
                    self.config.telegram.proxy_url
                )
                if self.config.telegram.proxy_url
                else "",
                "fail_closed": bool(proxy_cfg.enabled and proxy_cfg.required),
                "effective": (
                    "off"
                    if not proxy_cfg.enabled
                    else ("ready" if (http_ok if proxy_cfg.kind == "http" else socks_ok) else "DOWN")
                ),
            }
        except Exception as exc:  # noqa: BLE001 - diagnostics must not crash
            result["proxy_error"] = type(exc).__name__

        if self.key_source == "plaintext":
            result["security_warning"] = (
                "the master key is stored without DPAPI protection; it will be "
                "re-wrapped on the next start on Windows"
            )
        elif self.config.security.allow_plaintext_fallback:
            result["security_warning"] = (
                "security.allow_plaintext_fallback=true: the master key may be "
                "stored unencrypted; set it to false on Windows"
            )
        try:
            from .database.migrations import (
                SCHEMA_VERSION,
                _recorded_version,
                pending_versions,
            )

            with self.db.engine.connect() as connection:
                result["journal_mode"] = connection.execute(text("PRAGMA journal_mode")).scalar()
                result["foreign_keys"] = connection.execute(text("PRAGMA foreign_keys")).scalar()
                result["quick_check"] = connection.execute(
                    text("PRAGMA quick_check")
                ).scalar()
            result["schema"] = {
                "recorded_version": _recorded_version(self.db.engine),
                "code_version": SCHEMA_VERSION,
                "pending_versions": pending_versions(self.db.engine),
            }
        except Exception as exc:  # noqa: BLE001
            result["db_error"] = str(exc)
        # Windows autostart/backup tasks are an owner action; never registered
        # by the application. Report the exact commands instead of guessing.
        result["windows_tasks"] = {
            "registered_by_app": False,
            "names": ["MultiPlatformPublisher-Engine", "MultiPlatformPublisher-DailyBackup"],
            "dry_run_command": (
                "powershell -NoProfile -ExecutionPolicy Bypass -File "
                "scripts\\windows\\register_tasks.ps1 -WhatIf"
            ),
            "register_command": (
                "powershell -NoProfile -ExecutionPolicy Bypass -File "
                "scripts\\windows\\register_tasks.ps1"
            ),
        }
        # Tunnel state without credentials, tokens or configuration content.
        try:
            result["tunnel"] = self.tunnel.status()
            result["tunnel"].pop("last_test", None)
            result["tunnel"]["last_test_ok"] = bool(
                (self.tunnel.status().get("last_test") or {}).get("bot_api", {}).get("ok")
            )
        except Exception as exc:  # noqa: BLE001 - diagnostics must never crash
            result["tunnel_error"] = f"{type(exc).__name__}: {exc}"
        # Personal account readiness (no phone, no session bytes, no api_hash).
        try:
            from .platforms.telegram_session import is_configured, session_file

            with self.db.session() as session:
                users = (
                    session.query(Account)
                    .filter(Account.platform == "telegram", Account.kind == "user")
                    .order_by(Account.id)
                    .all()
                )
                result["user_accounts"] = [
                    {"id": int(row.id), "label": row.label,
                     "enabled": bool(row.enabled)}
                    for row in users
                ]
            result["personal_session"] = {
                "api_configured": bool(is_configured(self.config)),
                "session_file_present": session_file(self.config).exists(),
            }
        except Exception as exc:  # noqa: BLE001
            result["user_account_error"] = f"{type(exc).__name__}: {exc}"
        usage = shutil.disk_usage(self.config.data_dir)
        result["free_gb"] = round(usage.free / 1e9, 1)
        return result

    # ------------------------------------------------------- review recheck

    RECHECK_CODES = frozenset(
        {
            "BOT_NOT_MEMBER",
            "BOT_REMOVED",
            "PERMISSION_DENIED",
            "PERMISSION_UNKNOWN",
            "ADAPTER_UNAVAILABLE",
        }
    )

    async def recheck_review_deliveries(self, *, limit: int = 500,
                                         dry_run: bool = False,
                                         max_age_hours: float = 24.0,
                                         retry_cap: int = 0) -> dict[str, Any]:
        """Ask the platform again about parked membership/permission failures.

        Only temporary-in-nature verdicts are re-checked: a bot that was not a
        member may have been added since. One adapter call per destination (not
        per delivery), never for deleted sources, customer blocks, terminal
        errors or disabled destinations. Only ``permitted`` requeues.

        A delivery older than ``max_age_hours`` is never requeued: adding the
        bot later must not publish an old post. Stale rows move to the terminal
        ``expired_in_review`` status (audited) instead.

        ``retry_cap > 0`` bounds repeated denials: after that many definitive
        denials the row is archived instead of being retried forever. Transient
        ``unknown`` verdicts do not consume the cap.
        """
        cap = max(0, int(retry_cap or 0))
        age_hours = max(0.0, float(max_age_hours))
        cutoff = utcnow() - timedelta(hours=age_hours)
        with self.db.session() as session:
            rows = (
                session.query(Delivery, Destination)
                .join(Destination, Delivery.destination_id == Destination.id)
                .filter(
                    Delivery.status == "needs_manager_review",
                    Delivery.last_error_code.in_(sorted(self.RECHECK_CODES)),
                    Destination.enabled.is_(True),
                )
                .order_by(Delivery.id.asc())
                .limit(max(1, int(limit)))
                .all()
            )
            targets: dict[int, dict[str, Any]] = {}
            stale: dict[int, dict[str, Any]] = {}
            for delivery, destination in rows:
                if delivery.created_at is not None and delivery.created_at < cutoff:
                    item = stale.setdefault(
                        int(destination.id),
                        {
                            "destination_id": int(destination.id),
                            "external_id": destination.external_id,
                            "delivery_ids": [],
                            "job_ids": set(),
                        },
                    )
                    item["delivery_ids"].append(int(delivery.id))
                    item["job_ids"].add(int(delivery.job_id))
                    continue
                item = targets.setdefault(
                    int(destination.id),
                    {
                        "destination_id": int(destination.id),
                        "external_id": destination.external_id,
                        "platform": destination.platform,
                        "account_id": destination.assigned_account_id,
                        "account_kind": (
                            destination.account.kind if destination.account else "bot"
                        ),
                        "delivery_ids": [],
                        "job_ids": set(),
                        "retries": [],
                    },
                )
                item["delivery_ids"].append(int(delivery.id))
                item["job_ids"].add(int(delivery.job_id))
                item["retries"].append(int(delivery.review_retries or 0))

        report: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "max_age_hours": age_hours,
            "retry_cap": cap,
            "cutoff": cutoff.isoformat(timespec="seconds"),
            "review_rows": len(rows),
            "eligible": sum(len(item["delivery_ids"]) for item in targets.values()),
            "expired": 0,
            "capped": 0,
            "destinations_checked": 0,
            "permitted": 0,
            "denied": 0,
            "unknown": 0,
            "requeued": 0,
            "details": [],
        }
        affected_jobs: set[int] = set()
        for item in stale.values():
            expired = 0
            if not dry_run:
                with self.db.session() as session:
                    updated = (
                        session.query(Delivery)
                        .filter(
                            Delivery.id.in_(item["delivery_ids"]),
                            Delivery.status == "needs_manager_review",
                            Delivery.created_at < cutoff,
                        )
                        .update(
                            {
                                Delivery.status: "expired_in_review",
                                Delivery.not_before: None,
                                Delivery.updated_at: utcnow(),
                            },
                            synchronize_session=False,
                        )
                    )
                    session.commit()
                expired = int(updated or 0)
                affected_jobs.update(item["job_ids"])
                if expired:
                    self.state.audit(
                        "manager", "recheck_review_expired", "destination",
                        item["destination_id"],
                        {
                            "deliveries": expired,
                            "max_age_hours": age_hours,
                            "cutoff": report["cutoff"],
                            "reason": "stale_review",
                        },
                    )
            else:
                expired = len(item["delivery_ids"])
            report["expired"] += expired
            report["details"].append(
                {
                    "destination_id": item["destination_id"],
                    "external_id": item["external_id"],
                    "verdict": "stale",
                    "deliveries": len(item["delivery_ids"]),
                    "expired": expired,
                    "requeued": 0,
                }
            )
        for job_id in affected_jobs:
            self.queue.finalize_job(job_id)

        for item in targets.values():
            adapter = self.delivery.adapter_for(
                item["platform"], item["account_kind"], item["account_id"]
            )
            if adapter is None or not getattr(adapter, "enabled", False):
                verdict = "unknown"
            else:
                try:
                    verdict = await adapter.check_permission(item["external_id"])
                except Exception:
                    log.exception(
                        "recheck failed for destination %s", item["destination_id"]
                    )
                    verdict = "unknown"
            if verdict not in {"permitted", "denied", "unknown"}:
                verdict = "unknown"
            report["destinations_checked"] += 1
            report[verdict] += 1
            requeued = 0
            capped = 0
            if verdict == "denied" and cap:
                if dry_run:
                    capped = sum(
                        1 for retries in item["retries"] if retries + 1 >= cap
                    )
                else:
                    with self.db.session() as session:
                        rows_to_update = (
                            session.query(Delivery)
                            .filter(
                                Delivery.id.in_(item["delivery_ids"]),
                                Delivery.status == "needs_manager_review",
                            )
                            .all()
                        )
                        for row in rows_to_update:
                            row.review_retries = int(row.review_retries or 0) + 1
                            if row.review_retries >= cap:
                                row.status = "expired_in_review"
                                row.not_before = None
                                row.updated_at = utcnow()
                                capped += 1
                        session.commit()
                    if capped:
                        affected_jobs.update(item["job_ids"])
                        self.state.audit(
                            "manager", "recheck_review_retry_cap", "destination",
                            item["destination_id"],
                            {"deliveries": capped, "retry_cap": cap},
                        )
                report["capped"] += capped
            if verdict == "permitted":
                # The cached verdict (often the very denial we are retrying) is
                # stale by definition.
                self.delivery.invalidate_permission(
                    item["external_id"], item["platform"],
                    item["account_kind"], item["account_id"],
                )
                if not dry_run and item["delivery_ids"]:
                    with self.db.session() as session:
                        updated = (
                            session.query(Delivery)
                            .filter(
                                Delivery.id.in_(item["delivery_ids"]),
                                Delivery.status == "needs_manager_review",
                            )
                            .update(
                                {
                                    Delivery.status: "pending",
                                    Delivery.not_before: None,
                                    Delivery.last_error_code: None,
                                    Delivery.last_error_text: None,
                                    Delivery.error_class: None,
                                    Delivery.review_retries: 0,
                                    Delivery.updated_at: utcnow(),
                                },
                                synchronize_session=False,
                            )
                        )
                        session.commit()
                    requeued = int(updated or 0)
                    report["requeued"] += requeued
                    self.state.audit(
                        "manager", "recheck_review", "destination",
                        item["destination_id"],
                        {"deliveries": requeued, "verdict": verdict},
                    )
            report["details"].append(
                {
                    "destination_id": item["destination_id"],
                    "external_id": item["external_id"],
                    "verdict": verdict,
                    "deliveries": len(item["delivery_ids"]),
                    "requeued": requeued,
                    "capped": capped,
                }
            )
        for job_id in affected_jobs:
            self.queue.finalize_job(job_id)
        return report

    # ------------------------------------------------------------------ run

    def run_auto_prune(self) -> dict[str, Any]:
        """One bounded, conservative prune pass for the maintenance loop."""
        from .core.prune import Pruner

        maintenance = self.config.maintenance
        report = Pruner(
            self.db, media_dir=self.config.data_dir / "media"
        ).run(
            dry_run=False,
            metrics_days=maintenance.prune_metrics_days,
            attempts_days=maintenance.prune_attempts_days,
            updates_days=maintenance.prune_updates_days,
            updates_keep=maintenance.prune_updates_keep,
            media_days=maintenance.prune_media_days,
            max_deletions=maintenance.prune_max_deletions,
        )
        self.state.audit(
            "system", "maintenance_prune", "maintenance", "",
            {
                "deleted": report.get("deleted") or {},
                "skipped_due_to_cap": int(report.get("skipped_due_to_cap") or 0),
                "max_deletions": maintenance.prune_max_deletions,
            },
        )
        log.info(
            "maintenance prune: %s (skipped %s by cap)",
            report.get("deleted") or {},
            report.get("skipped_due_to_cap", 0),
        )
        return report

    async def run_auto_recheck(self) -> dict[str, Any]:
        """One bounded review recheck pass; stale/retry-capped rows are archived."""
        maintenance = self.config.maintenance
        report = await self.recheck_review_deliveries(
            limit=maintenance.recheck_limit,
            dry_run=False,
            max_age_hours=maintenance.recheck_max_age_hours,
            retry_cap=maintenance.recheck_retry_cap,
        )
        self.state.audit(
            "system", "maintenance_recheck", "review", "",
            {
                "review_rows": report["review_rows"],
                "expired": report["expired"],
                "capped": report["capped"],
                "requeued": report["requeued"],
                "permitted": report["permitted"],
                "denied": report["denied"],
                "unknown": report["unknown"],
                "retry_cap": report["retry_cap"],
                "max_age_hours": report["max_age_hours"],
            },
        )
        if report["expired"] or report["capped"] or report["requeued"]:
            log.info(
                "maintenance recheck: expired=%s capped=%s requeued=%s",
                report["expired"], report["capped"], report["requeued"],
            )
        return report

    # One feed is read on a slow timer; the poller never sends an item twice
    # because only rows the service has just inserted are broadcast.
    TAKHFIFAN_POLL_SECONDS = 300.0

    async def poll_takhfifan(self) -> dict[str, Any]:
        """Read the watcher's JSON feed once and send only the new discounts."""
        url = (self.hub.get("takhfifan_feed_url") or "").strip()
        if not url:
            return {"skipped": "no_feed_url"}
        from .hub.takhfifan import fetch_feed, parse_feed

        payload = await asyncio.to_thread(fetch_feed, url)
        items = parse_feed(payload)
        new = await asyncio.to_thread(self.hub.save_discounts, items)
        sent = 0
        if new:
            panel = getattr(self.admin_bot, "hub", None)
            if panel is not None:
                sent = await panel.notify_discounts(new)
            log.info(
                "takhfifan feed: %d item(s), %d new, %d message(s)",
                len(items), len(new), sent,
            )
        return {"items": len(items), "new": len(new), "sent": sent}

    async def _takhfifan_loop(self) -> None:
        while not self.scheduler._stop.is_set():
            try:
                await self.poll_takhfifan()
            except Exception:
                log.exception("takhfifan feed poll failed")
            await self.scheduler._sleep_interruptible(self.TAKHFIFAN_POLL_SECONDS)

    async def _run_due_maintenance(self) -> None:
        maintenance = self.config.maintenance
        if not maintenance.enabled:
            return
        now = time.monotonic()
        if (
            maintenance.prune_enabled
            and now - self._last_prune_at >= maintenance.interval_seconds
        ):
            self._last_prune_at = now
            try:
                await asyncio.to_thread(self.run_auto_prune)
            except Exception:
                log.exception("automatic prune failed")
        if (
            maintenance.recheck_enabled
            and self.config.heavy_work.enabled
            and now - self._last_recheck_at >= maintenance.interval_seconds
        ):
            self._last_recheck_at = now
            try:
                await self.run_auto_recheck()
            except Exception:
                log.exception("automatic review recheck failed")

    def _send_cooperation_notice(self, text: str, telegram_user_id: str = "") -> bool:
        """Deliver one queued cooperation notice through the owner bot.

        ``notifier.flush`` runs this in a worker thread, so it uses the blocking
        ``_call`` of the manager bot. An empty ``telegram_user_id`` means "the
        owner": the notice goes to every owner id. A volunteer can only be
        reached when they have started this bot; otherwise the row is retried
        and then marked failed, which the panel shows.
        """
        bot = getattr(self, "admin_bot", None)
        if bot is None:
            return False
        target = str(telegram_user_id or "").strip()
        targets = [int(target)] if target.isdigit() else sorted(bot.admin_ids)
        delivered = False
        for chat_id in targets:
            try:
                reply = bot._call(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": text[:4096],
                        "disable_web_page_preview": True,
                    },
                )
            except Exception:  # noqa: BLE001 - one failed notice never stops the rest
                log.warning("cooperation notice failed for %s", chat_id, exc_info=True)
                continue
            if (reply or {}).get("ok"):
                delivered = True
        return delivered

    async def _maintenance_loop(self) -> None:
        while not self.scheduler._stop.is_set():
            try:
                await asyncio.to_thread(self.queue.expire_due)
                stale = await asyncio.to_thread(
                    self.queue.expire_stale_deliveries,
                    delivery_ttl_hours(self.config),
                )
                if stale.get("deliveries"):
                    log.info(
                        "retired %d stale pending deliveries (TTL %s)",
                        stale["deliveries"], stale.get("cutoff"),
                    )
                # Period roll and the daily reminder share one scan: a rolled
                # quota decides whether the customer is still blocked.
                report = await asyncio.to_thread(self.customers.run_period_maintenance)
                # Group/membership sync ticks call the Telegram API in bulk;
                # they stay off on a small host unless MPP_HEAVY_WORK=1.
                if self.config.heavy_work.enabled:
                    # Re-verify channel membership / bot tokens on a long
                    # interval; a candidate who left the channel loses the
                    # verified verdict.
                    try:
                        await asyncio.to_thread(self.onboarding.verify_due)
                    except Exception:
                        log.exception("onboarding re-verification failed")
                    # Cooperation: expired missions go back to the queue even
                    # when nobody asks, and due groups are re-checked by the
                    # Bot API.
                    try:
                        await asyncio.to_thread(self.cooperation_health.tick)
                    except Exception:
                        log.exception("cooperation health tick failed")
                    # Phase 5: on its own interval, one read-only health pass,
                    # then the stored-state reconciliation and the optional
                    # automatic assignment. The emergency stop freezes all three.
                    try:
                        await asyncio.to_thread(self._cooperation_phase5_tick)
                    except Exception:
                        log.exception("cooperation phase-5 tick failed")
                # Cooperation notices: queue the owner's items from the stored
                # state, then deliver everything that is pending. Never from a
                # volunteer's request path.
                try:
                    await asyncio.to_thread(self.cooperation_notifier.tick)
                except Exception:
                    log.exception("cooperation notification tick failed")
                if report["rolled"]:
                    log.info("rolled %d customer quota periods", report["rolled"])
                if report["reminders"]:
                    log.info("queued %d subscription reminders", report["reminders"])
                expiry = await asyncio.to_thread(self.send_expiry_reminders)
                if expiry["sent"] or expiry["failed"]:
                    log.info(
                        "expiry reminders: %d sent, %d failed",
                        expiry["sent"], expiry["failed"],
                    )
                reaped = await asyncio.to_thread(
                    self.queue.reap_stale_claims,
                    float(self.config.scheduler.claim_lease_seconds),
                )
                if reaped:
                    log.warning("reaped %d stale publishing claims", reaped)
                await asyncio.to_thread(self.temp.cleanup)
                await asyncio.to_thread(self.downloader.prune)
                await asyncio.to_thread(self.maybe_auto_backup)
                # Safety net for updates left pending by a restart; the
                # dedicated collector loop also flushes them every second.
                await asyncio.to_thread(self.bot_collector.process_pending)
                await self._run_due_maintenance()
                # The owner's own reports: a tunnel outage notice and one daily
                # digest. Independent of the maintenance switches above.
                from .ops.report import run_due_report

                await run_due_report(self)
            except Exception:
                log.exception("background maintenance iteration failed")
            await self.scheduler._sleep_interruptible(60.0)

    async def _collector_loop(self) -> None:
        """Flush durable channel_post rows independently of getUpdates.

        A short, separate cadence lets all parts of an album land before the
        group is enqueued, while polling continues in parallel.
        """
        while not self.scheduler._stop.is_set():
            try:
                await asyncio.to_thread(self.bot_collector.process_pending)
            except Exception:
                log.exception("collector flush failed")
            await self.scheduler._sleep_interruptible(1.0)

    async def run_forever(self) -> None:
        mode = self.config.heavy_work.effective_mode
        if mode == "off":
            log.info(
                "heavy work is off (MPP_HEAVY_WORK=0): media downloader, "
                "story/image processing, automatic group sync ticks, automatic "
                "cloud sync and automatic backups are skipped; core forwarding "
                "and the web panel stay on"
            )
        elif mode == "safe":
            hw = self.config.heavy_work
            log.info(
                "heavy work is in safe mode: at most %s heavy job at a time; "
                "download max %s MB / %ss; story max %s MB / %s pixels / %ss; "
                "larger jobs are refused or handed to the owner PC",
                hw.max_concurrent, hw.max_download_mb,
                f"{hw.download_timeout_seconds:g}", f"{hw.max_story_mb:g}",
                hw.max_story_pixels, f"{hw.story_timeout_seconds:g}",
            )
        if self.coordination.helper:
            # PC helper: the server owns the queue, bot polling and cloud engine.
            # Starting any of them here would duplicate forwards or fight over
            # the same bot token; only the helper runner talks to the server.
            log.info(
                "helper mode: local forwarding, bot polling and cloud engine are "
                "paused; waiting for heavy tasks from the primary server"
            )
            self.coordination.start()
            try:
                await self.scheduler._stop.wait()
            finally:
                self.coordination.stop()
            return
        recovered = self.state.recover()
        if any(recovered.values()):
            log.warning("startup recovery: %s", recovered)
        try:
            auto_backup = self.maybe_auto_backup()
            if auto_backup is not None:
                log.info("automatic backup created: %s", auto_backup["path"])
        except Exception:
            log.exception("automatic backup failed")
        prevent_sleep()
        # The hybrid loop starts with the engine: a sync registers the webhooks,
        # then it heartbeats and drains the cloud queue in this process.
        self.hybrid.start()
        tasks: list[asyncio.Task] = [
            asyncio.create_task(self.scheduler.run_forever()),
            asyncio.create_task(self._maintenance_loop()),
            asyncio.create_task(self._collector_loop()),
            asyncio.create_task(self._credit_notice_loop()),
            asyncio.create_task(self._sub_bot_supervisor()),
        ]
        # Receiving is not publishing: the bot answers /start and collects
        # channel posts as soon as a token is configured, while every send
        # stays gated by _publish_allowed (armed + live confirmation).
        if self.bot_poller is not None:
            # The supervisor starts with zero panels; it adds each bot whose
            # token is stored and enabled, including bots added at runtime.
            tasks.append(asyncio.create_task(self._panel_loop()))
            tasks.append(asyncio.create_task(self._takhfifan_loop()))
            tasks.append(asyncio.create_task(self.bot_poller.run_forever()))
        else:
            log.warning(
                "manager bot polling is disabled (bot_enabled/token missing); "
                "channel posts will not be collected"
            )
        if not self.live_send_enabled():
            # No live confirmation: zero sends are allowed until the owner
            # confirms real publication for this process.
            log.warning(
                "live sending is not confirmed (run: mpp run --confirm-live); "
                "bot panels still answer but zero sends are allowed"
            )
        try:
            await asyncio.gather(*tasks)
        finally:
            self.hybrid.stop()
            for task in tasks:
                if not task.done():
                    task.cancel()
            allow_sleep()

    def export_executive_report(self, path: Path) -> Path:
        """Write a standalone offline Persian HTML executive report."""
        import html

        st = self.status()
        cap = self.capacity_report().to_dict()
        recent = self.recent_deliveries(limit=30)
        audits = self.audit_rows(limit=20)
        by_status = st["queue"].get("by_status", {})
        total_deliv = max(1, sum(by_status.values()))
        pub_count = by_status.get("published", 0)
        pub_pct = round(pub_count * 100.0 / total_deliv, 1)

        rows_html = "".join(
            f"<tr><td>{r['id']}</td><td>{html.escape(str(r['status']))}</td>"
            f"<td>{html.escape(str(r['destination']))}</td>"
            f"<td>{html.escape(str(r['operation']))}</td>"
            f"<td>{r['attempts']}</td>"
            f"<td>{html.escape(str(r['error_code'] or '—'))}</td></tr>"
            for r in recent
        )
        audit_html = "".join(
            f"<tr><td>{html.escape(a['created_at'])}</td><td>{html.escape(a['actor'])}</td>"
            f"<td>{html.escape(a['action'])}</td><td>{html.escape(a['target'])}</td></tr>"
            for a in audits
        )
        warnings_html = "".join(
            f"<li>{html.escape(w)}</li>" for w in cap["warnings"]
        ) or "<li>هیچ گلوگاه ظرفیتی شناسایی نشد.</li>"

        doc = f"""<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<title>گزارش مدیریتی MultiPlatformPublisher</title>
<style>
  body {{ font-family: Tahoma, "Segoe UI", sans-serif; background:#0f172a; color:#e2e8f0; margin:0; padding:28px; }}
  h1, h2 {{ margin:0 0 12px; }}
  .sub {{ color:#94a3b8; font-size:13px; margin-bottom:20px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin-bottom:20px; }}
  .card {{ background:#1e293b; border:1px solid #334155; border-radius:12px; padding:14px; }}
  .lbl {{ color:#94a3b8; font-size:12px; }}
  .val {{ font-size:24px; font-weight:700; margin-top:6px; color:#38bdf8; }}
  .ok {{ color:#22c55e; }} .warn {{ color:#f59e0b; }} .bad {{ color:#ef4444; }}
  section {{ background:#1e293b; border:1px solid #334155; border-radius:12px; padding:16px; margin-bottom:18px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12px; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid #334155; text-align:right; }}
  th {{ color:#94a3b8; }}
  .bar {{ height:14px; background:#0b1220; border-radius:999px; overflow:hidden; margin-top:8px; }}
  .fill {{ height:100%; width:{pub_pct}%; background:linear-gradient(90deg,#22c55e,#38bdf8); }}
</style>
</head>
<body>
  <h1>گزارش اجرایی MultiPlatformPublisher v3</h1>
  <div class="sub">پنجره فعالیت: {html.escape(st['window'])} · کلید رمزنگاری: {html.escape(st['key_source'])} · حالت Mock: {'بله' if st['mock_mode'] else 'خیر'}</div>
  <div class="grid">
    <div class="card"><div class="lbl">نرخ موفقیت کل</div><div class="val ok">{pub_pct}%</div><div class="bar"><div class="fill"></div></div></div>
    <div class="card"><div class="lbl">منتشرشده</div><div class="val ok">{pub_count}</div></div>
    <div class="card"><div class="lbl">در انتظار</div><div class="val warn">{st['queue']['pending']}</div></div>
    <div class="card"><div class="lbl">منتظر بررسی مدیر</div><div class="val warn">{st['queue']['needs_manager_review']}</div></div>
    <div class="card"><div class="lbl">نتیجه نامشخص (بدون تکرار کور)</div><div class="val bad">{st['queue']['unknown_result']}</div></div>
    <div class="card"><div class="lbl">ظرفیت روزانه ناوگان</div><div class="val">{cap['fleet_daily_capacity']}</div></div>
  </div>
  <section>
    <h2>تحلیل ظرفیت و توازن نگاشت ثابت (Strict Fixed Mapping)</h2>
    <ul>{warnings_html}</ul>
  </section>
  <section>
    <h2>آخرین تحویل‌ها</h2>
    <table><thead><tr><th>#</th><th>وضعیت</th><th>مقصد</th><th>عملیات</th><th>تلاش</th><th>کد خطا</th></tr></thead>
    <tbody>{rows_html}</tbody></table>
  </section>
  <section>
    <h2>دفتر ممیزی عملیات (Audit Trail)</h2>
    <table><thead><tr><th>زمان</th><th>عامل</th><th>عملیات</th><th>هدف</th></tr></thead>
    <tbody>{audit_html}</tbody></table>
  </section>
</body>
</html>"""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc, encoding="utf-8")
        return path

    def close(self) -> None:
        # The window, its tray path and the launcher all run shutdown; make
        # sure the services and the DB are only disposed once.
        if getattr(self, "_closed", False):
            return
        self._closed = True
        try:
            self.coordination.stop()
        except Exception:  # noqa: BLE001 - shutdown must never raise
            log.warning("could not stop the helper coordinator cleanly")
        try:
            self.hybrid.stop()
        except Exception:  # noqa: BLE001 - shutdown must never raise
            log.warning("could not stop the hybrid engine cleanly")
        try:
            self.sub_bots.stop_all()
        except Exception:  # noqa: BLE001 - shutdown must never raise
            log.warning("could not stop sub-bot dispatchers cleanly")
        try:
            self.sessions.shutdown()
        except Exception:  # noqa: BLE001 - shutdown must never raise
            log.warning("could not close personal-account sessions cleanly")
        # Only stop a core this process started; a listener the owner runs
        # independently must survive the engine.
        if getattr(self, "_tunnel_autostarted", False) and self.tunnel.running_pid():
            self.tunnel.stop_if_owned()
        self.db.dispose()


def _make_demo_image(index: int) -> bytes:
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - optional dependency
        return b""

    image = Image.new("RGB", (1200, 800), (40 + index * 30 % 200, 120, 200))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()

def restore_backup(config: AppConfig, backup_path: Path) -> dict[str, Any]:
    """Decrypt + verify a backup, replace the DB, then boot in GLOBAL_STOP."""
    app = App(config, configure_logs=False)
    # Keep a safety copy of the CURRENT database before replacing it. The row
    # disappears with the restored DB, but the encrypted file remains.
    safety_backup: str | None = None
    try:
        safety_backup = app.backups.create(kind="pre-restore")["path"]
    except Exception:  # noqa: BLE001 - a corrupt current DB must not block recovery
        log.warning("could not create a pre-restore safety backup")
    restored = app.backups.decrypt_to_temp(backup_path)
    db_path = Path(make_url(app.db.url).database)
    app.db.dispose()

    # Copy INTO the existing database instead of unlinking/replacing the files:
    # on Windows a live SQLite handle makes unlink fail (WinError 32), and the
    # SQLite backup API keeps the target consistent for concurrent readers.
    source = sqlite3.connect(restored)
    target = sqlite3.connect(db_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    restored.unlink(missing_ok=True)
    app.close()

    fresh = App(config, configure_logs=False)
    fresh.state.set_global_stop(True)
    fresh.state.mark_restore_pending()
    with fresh.db.session() as session:
        for delivery in (
            session.query(Delivery)
            .filter(Delivery.status.in_(["pending", "publishing"]))
            .all()
        ):
            delivery.status = "needs_manager_review"
            delivery.last_error_code = "RESTORE_REVIEW"
            delivery.last_error_text = "restore applied; manager review required"
        session.commit()
    fresh.state.audit("system", "restore_backup", "backup", str(backup_path))
    counts = fresh.queue.stats()
    fresh.close()
    return {
        "restored": str(backup_path),
        "safety_backup": safety_backup,
        "queue": counts,
        "global_stop": True,
    }
