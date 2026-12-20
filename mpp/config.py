from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from dotenv import load_dotenv
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    # A PyInstaller build keeps the package under _internal/; data, config and
    # the database belong next to the installed .exe, not inside the bundle.
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = PACKAGE_ROOT.parent


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


@dataclass(frozen=True)
class DatabaseConfig:
    url: str
    echo: bool = False


@dataclass(frozen=True)
class SchedulerConfig:
    # False = 24/7 publishing (the target architecture). The window remains
    # available for operators who explicitly want quiet hours.
    window_enabled: bool = False
    window_start: str = "10:00"
    window_end: str = "22:00"
    batch_size: int = 5
    batch_gap_seconds: float = 15.0
    inter_batch_gap_seconds: float = 60.0
    poll_interval_seconds: float = 2.0
    drain_grace_seconds: int = 60
    # Delivery is strictly serial; kept for capacity analysis only.
    max_concurrent_accounts: int = 1
    # Destination permission (getChatMember) results are cached this long.
    permission_cache_seconds: int = 3600
    # A `publishing` claim older than this is treated as abandoned.
    claim_lease_seconds: int = 600
    # A pending delivery older than this is retired as `expired` and never
    # sent (0 disables). Keeps the queue clean after a long shutdown.
    delivery_ttl_hours: float = 48.0
    # How many destinations ONE post may be sent to. 0 = every enabled
    # destination. A positive value rotates through the destinations so the
    # same groups are not always chosen first (Telegram rate limits / spam
    # protection make a wide fan-out risky).
    max_destinations_per_job: int = 0
    # VPN route probe cadence (kill switch freshness).
    kill_switch_interval_seconds: int = 15
    # Conservative send ceiling. Clamped to 1..20 by the rate limiter; the
    # default of 5 sends/minute yields a 12s interval floor even if the batch
    # gaps below are misconfigured to zero.
    max_sends_per_minute: int = 5
    # Slow down further after FloodWait/timeouts and recover gradually.
    adaptive_slowdown: bool = True
    # After an outage/idle this long, wait this long before the first send.
    send_idle_reset_seconds: float = 300.0
    send_resume_grace_seconds: float = 30.0


@dataclass(frozen=True)
class SecurityConfig:
    master_key_path: Path
    allow_plaintext_fallback: bool = False


@dataclass(frozen=True)
class MockConfig:
    enabled: bool = True
    latency_ms: int = 20
    flood_wait_after: int = 0
    failure_rate: float = 0.0


@dataclass(frozen=True)
class TelegramConfig:
    bot_enabled: bool = False
    bot_token: str = ""
    admin_ids: list[int] = field(default_factory=list)
    # Fixed identity for the admin panel; the first bot in the DB is never used.
    admin_bot_account_id: int = 0
    api_base: str = "https://api.telegram.org"
    # Optional proxy for the Bot API transport: socks5://host:port or
    # http://host:port (a Telegram MTProto proxy does NOT work here).
    # Empty = no proxy; MPP_TELEGRAM_PROXY / MPP_PROXY_URL override it.
    proxy_url: str = ""
    # Kill switch: refuse to publish unless Telegram traffic is routed through
    # a VPN adapter. Disable it when the bot connects directly.
    require_vpn_isolation: bool = True
    # Optional personal account (Telethon), used ONLY by `mpp auth`,
    # `mpp join-links`, `mpp add-bot-to-groups` and the kind="user" sender:
    # the Bot API cannot join a chat and a bot cannot add itself to a group.
    api_id: int = 0
    api_hash: str = ""
    user_phone: str = ""
    user_session_path: str = "data/user.session"
    bot_username: str = "alinaziribot"
    # Glass panel URL shown as a button inside the bot menu.
    panel_url: str = "http://127.0.0.1:8765/"
    # Never forward to a destination whose title contains one of these words.
    # "قیمت"/"بورس" are excluded on purpose: real car groups contain them.
    blocked_destination_keywords: list[str] = field(
        default_factory=lambda: [
            "طلا", "دلار", "ارز", "سکه", "تتر", "حباب", "کریپتو", "رمزارز",
            "فارکس", "alpari", "آلپاری", "وام", "سرمایه", "ماساژ", "دعا",
            "صیغه", "بسته بندی", "کار در منزل",
        ]
    )
    # Long-poll timeout and album debounce for the Bot API collector.
    update_poll_timeout: int = 25
    album_debounce_seconds: float = 2.0
    # "forward" = real forward with source attribution (required default).
    # "copy" = explicit opt-in re-post without attribution.
    forward_mode: str = "forward"
    # When a real forward is not possible: "review" stops for a manager,
    # "copy" re-posts without attribution (explicit owner opt-in).
    forward_fallback: str = "review"


@dataclass(frozen=True)
class ProxyConfig:
    """Local tunnel listener (Xray/sing-box or a Telegram MTProto proxy).

    MPP never manages a remote server or a subscription: it connects to a
    loopback listener that the owner's own tunnel client exposes. Secrets live
    only in owner-only files under config/proxy/, never here.
    """

    enabled: bool = False
    # Fail closed: if the listener is not reachable, no direct connection is
    # made and Telegram traffic (sends and getUpdates) is blocked.
    required: bool = False
    # "socks5" | "http" | "mtproto" (MTProto only works for the user session).
    kind: str = "socks5"
    host: str = "127.0.0.1"
    socks_port: int = 10808
    http_port: int = 10809
    # Start the local core before the engine talks to Telegram.
    autostart: bool = False
    # Explicit binary path; empty = tools/xray/xray.exe or tools/sing-box/sing-box.exe.
    core_path: str = ""
    # Owner-only directory for the imported tunnel secret and generated configs.
    store_dir: str = "config/proxy"


def telegram_proxy_url(proxy: ProxyConfig) -> str:
    """Local listener URL for the Bot API (HTTP/SOCKS5), or "" if unusable.

    A Telegram MTProto proxy (tg://proxy) cannot carry the Bot API: it only
    works for the user session, so the Bot API url stays empty and the caller
    fails closed when required.
    """
    if not proxy.enabled or not proxy.host:
        return ""
    if proxy.kind == "socks5":
        # "socks5h" = the proxy resolves the hostname. A local resolver behind
        # censorship answers api.telegram.org with a poisoned 10.x address, so
        # resolving here (plain socks5://) sends TLS to the wrong host and the
        # tunnel fails with an SSL EOF.
        return f"socks5h://{proxy.host}:{int(proxy.socks_port)}"
    if proxy.kind == "http":
        return f"http://{proxy.host}:{int(proxy.http_port)}"
    return ""


@dataclass(frozen=True)
class InstagramConfig:
    enabled: bool = False
    allow_external_staging_url: bool = False
    # Official Graph API credentials. Never rendered by any panel; the health
    # snapshot only reports whether they exist.
    access_token: str = ""
    ig_user_id: str = ""
    graph_base: str = "https://graph.facebook.com"
    graph_version: str = "v21.0"
    # A public URL prefix the owner already hosts (S3/CDN). Empty keeps the
    # zero-external-staging policy and fails closed.
    staging_base_url: str = ""


@dataclass(frozen=True)
class BackupConfig:
    dir: Path
    enabled: bool = True
    keep_daily: int = 7
    keep_weekly: int = 4


@dataclass(frozen=True)
class LoggingConfig:
    dir: Path
    level: str = "INFO"
    max_bytes: int = 5_000_000
    backup_count: int = 10


@dataclass(frozen=True)
class MaintenanceConfig:
    """Safe, periodic housekeeping. Every destructive action has a hard cap."""

    enabled: bool = True
    interval_seconds: float = 3600.0
    # Prune never touches pending/review/unknown deliveries, jobs, messages or
    # audit logs. The cap bounds one pass; the next pass continues later.
    prune_enabled: bool = True
    prune_max_deletions: int = 2000
    prune_metrics_days: int = 30
    prune_attempts_days: int = 90
    prune_updates_days: int = 14
    prune_updates_keep: int = 1000
    prune_media_days: int = 90
    # Recheck is bounded by age and per-delivery retry count so a permanently
    # missing bot cannot keep the review queue busy forever.
    recheck_enabled: bool = True
    recheck_limit: int = 200
    recheck_max_age_hours: float = 24.0
    recheck_retry_cap: int = 3
    # How many permission failures in a row retire a destination from the send
    # cycle (0 disables the guard). A manual `unblock-destinations` brings it
    # back.
    destination_fail_limit: int = 5


@dataclass(frozen=True)
class CanaryConfig:
    """Opt-in live acceptance test. Disabled and unset by default.

    The two ids must name a dedicated test channel/group. Any id that also
    exists as a real source or destination is refused by the runner.
    """

    enabled: bool = False
    channel_id: str = ""
    group_id: str = ""


@dataclass(frozen=True)
class CloudConfig:
    """Always-on Cloudflare layer (Worker + D1 + Queues).

    Disabled by default: an installation that never sets these values keeps the
    exact local-only behaviour it had before. Secrets come from the environment
    (``MPP_ENGINE_SECRET``, ``MPP_CLOUD_ADMIN_TOKEN``), never from the repo.
    """

    enabled: bool = False
    base_url: str = ""
    engine_secret: str = ""
    admin_token: str = ""
    heartbeat_seconds: float = 20.0
    # The edge holds a claim request open until work arrives, so the engine does
    # not poll: this gap is only the pause between two held claims.
    claim_interval_seconds: float = 0.5
    claim_wait_seconds: float = 8.0
    claim_batch: int = 10
    sync_interval_seconds: float = 300.0
    request_timeout: float = 15.0
    # Switching a bot to webhook mode is what makes it answer while the PC is
    # off. Set false to keep long polling for every bot (local-only behaviour).
    webhook_managed: bool = True


@dataclass(frozen=True)
class DownloaderConfig:
    """Manager-bot link downloader (`/dl`, `/mp3`, any link sent to the bot).

    Off only when the owner turns it off; the size ceiling is Telegram's Bot
    API upload limit, and the files live under ``data/`` like every other
    artefact of the engine.
    """

    enabled: bool = True
    # Bot API refuses a bot upload above 50 MB, so the ceiling cannot be higher.
    max_mb: int = 50
    directory: str = "data/media/downloads"
    timeout_seconds: float = 60.0
    # MP3 conversion needs ffmpeg on PATH; without it the track stays m4a.
    audio_format: str = "mp3"
    # Downloaded files are pruned after this many hours.
    keep_hours: float = 12.0


@dataclass(frozen=True)
class WebConfig:
    """Optional HTTP console + /health endpoint for a hosted engine.

    The web server is off for the normal Windows engine. ``mpp serve`` (and
    the panel start script) turns it on. A non-loopback bind requires a token
    (``MPP_WEB_TOKEN``); /health never needs it and never exposes secrets.
    """

    enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    require_heartbeat: bool = True
    # Bounded worker pool for the web console: a slow or hostile client must
    # not be able to spawn unbounded threads on a 512 MB host.
    max_workers: int = 8


@dataclass(frozen=True)
class HeavyWorkConfig:
    """How much heavy optional work a host may run.

    Modes: ``off`` (``MPP_HEAVY_WORK=0``) turns every heavy job off; ``safe``
    (``MPP_HEAVY_WORK=safe``) is the default for the 512 MB panel and runs one
    bounded heavy job at a time; ``full`` (``MPP_HEAVY_WORK=1``, default on
    Windows and tests) keeps the historic behaviour.
    """

    enabled: bool = True
    mode: str = "full"  # off | safe | full
    max_concurrent: int = 1
    max_download_mb: int = 10
    download_timeout_seconds: float = 45.0
    max_story_mb: float = 8.0
    max_story_pixels: int = 16_000_000
    story_timeout_seconds: float = 30.0

    @property
    def effective_mode(self) -> str:
        if not self.enabled:
            return "off"
        value = str(self.mode or "full").strip().lower()
        return value if value in {"safe", "full"} else "full"


@dataclass(frozen=True)
class CoordinationConfig:
    """Server primary + Windows PC helper (heavy downloads off the 512 MB host).

    When ``primary_url`` is set the PC runs as a helper: it pauses its own
    forwarding, bot polling and cloud engine (the server owns the queue), and
    claims heavy downloader tasks that the server could not run safely. The
    helper token is the server's web token and is never logged.
    """

    primary_url: str = ""
    helper_token: str = ""
    poll_seconds: float = 5.0
    timeout_seconds: float = 10.0
    claim_lease_seconds: int = 180


@dataclass(frozen=True)
class AppConfig:
    root: Path
    data_dir: Path
    db: DatabaseConfig
    scheduler: SchedulerConfig
    security: SecurityConfig
    mock: MockConfig
    telegram: TelegramConfig
    instagram: InstagramConfig
    backup: BackupConfig
    logging: LoggingConfig
    bale_enabled: bool = False
    rubika_enabled: bool = False
    allow_external_staging: bool = False
    # The product runs against real Telegram by default; mock mode is an
    # explicit opt-in for offline development and tests only.
    mock_mode: bool = False
    # Local tunnel listener; disabled unless [proxy] enabled = true.
    proxy: ProxyConfig = field(default_factory=ProxyConfig)
    maintenance: MaintenanceConfig = field(default_factory=MaintenanceConfig)
    canary: CanaryConfig = field(default_factory=CanaryConfig)
    cloud: CloudConfig = field(default_factory=CloudConfig)
    downloader: DownloaderConfig = field(default_factory=DownloaderConfig)
    web: WebConfig = field(default_factory=WebConfig)
    heavy_work: HeavyWorkConfig = field(default_factory=HeavyWorkConfig)
    coordination: CoordinationConfig = field(default_factory=CoordinationConfig)


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name)
    return value if isinstance(value, dict) else {}


def load_env(root: Path) -> None:
    """Read ``<root>/.env`` into the process environment.

    ``.env`` is where ``npx extraorbital provision . --source freebuff`` writes
    the resources it creates (see ``.env.example``). Loading it here means the
    CLI, the dashboard and the packaged .exe all see the same values,
    and a real environment variable still wins over the file.
    """
    path = root / ".env"
    if path.is_file():
        load_dotenv(path, override=False)


def load_config(path: Path | None = None, root: Path | None = None) -> AppConfig:
    root = (root or Path(os.environ.get("MPP_ROOT", PROJECT_ROOT))).resolve()
    load_env(root)
    cfg_path = path or root / "config" / "settings.toml"

    data: dict[str, Any] = {}
    if cfg_path.exists():
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))

    app = _section(data, "app")
    sched = _section(data, "scheduler")
    db = _section(data, "database")
    sec = _section(data, "security")
    tg = _section(data, "telegram")
    px = _section(data, "proxy")
    ig = _section(data, "instagram")
    bale = _section(data, "bale")
    rubika = _section(data, "rubika")
    backup = _section(data, "backup")
    log = _section(data, "logging")
    maint = _section(data, "maintenance")
    canary = _section(data, "canary")
    cloud = _section(data, "cloud")
    dl = _section(data, "downloader")
    heavy = _section(data, "heavy_work")
    raw_heavy = os.environ.get("MPP_HEAVY_WORK")
    if raw_heavy is None:
        section_mode = str(heavy.get("mode") or "").strip().lower()
        if section_mode in {"safe", "limited", "full"}:
            heavy_mode = "safe" if section_mode == "limited" else section_mode
        else:
            heavy_mode = "full" if _as_bool(heavy.get("enabled"), True) else "off"
    else:
        value = str(raw_heavy).strip().lower()
        if value in {"1", "true", "yes", "on", "full"}:
            heavy_mode = "full"
        elif value in {"safe", "limited", "auto"}:
            heavy_mode = "safe"
        else:
            heavy_mode = "off"

    proxy = ProxyConfig(
        enabled=_as_bool(px.get("enabled"), False),
        required=_as_bool(px.get("required"), False),
        kind=(str(px.get("type", "socks5")).strip().lower() or "socks5"),
        host=str(px.get("host", "127.0.0.1") or "127.0.0.1"),
        socks_port=_as_int(px.get("socks_port"), 10808),
        http_port=_as_int(px.get("http_port"), 10809),
        autostart=_as_bool(px.get("autostart"), False),
        core_path=str(px.get("core_path", "") or ""),
        store_dir=str(px.get("store_dir", "config/proxy") or "config/proxy"),
    )
    configured_proxy = (
        os.environ.get("MPP_TELEGRAM_PROXY")
        or os.environ.get("MPP_PROXY_URL")
        or str(tg.get("proxy_url", "") or "")
    )
    if not configured_proxy:
        # One tunnel setting drives every Bot API call; an explicit
        # [telegram] proxy_url still wins so an existing config is unchanged.
        configured_proxy = telegram_proxy_url(proxy)

    data_override = os.environ.get("MPP_DATA_DIR", "").strip()
    if data_override:
        override_path = Path(data_override).expanduser()
        data_dir = override_path if override_path.is_absolute() else (root / override_path).resolve()
    else:
        data_dir = root / "data"
    env_db_url = os.environ.get("MPP_DB_URL", "").strip()
    if env_db_url:
        db_url = env_db_url
    elif data_override:
        # The stable data directory moves the SQLite file with it even when
        # settings.toml still has the repository-relative default URL.
        db_url = f"sqlite:///{data_dir.as_posix()}/mpp.db"
    else:
        db_url = db.get("url") or f"sqlite:///{data_dir.as_posix()}/mpp.db"
    if db_url.startswith("sqlite:///"):
        raw_path = db_url[len("sqlite:///"):]
        if raw_path not in {"", ":memory:"} and not os.path.isabs(raw_path):
            db_url = f"sqlite:///{(root / raw_path).as_posix()}"

    bot_token = os.environ.get("MPP_BOT_TOKEN", tg.get("bot_token", ""))

    return AppConfig(
        root=root,
        data_dir=data_dir,
        db=DatabaseConfig(url=db_url, echo=_as_bool(db.get("echo"), False)),
        scheduler=SchedulerConfig(
            window_enabled=_as_bool(sched.get("window_enabled"), False),
            window_start=str(sched.get("window_start", "10:00")),
            window_end=str(sched.get("window_end", "22:00")),
            batch_size=_as_int(sched.get("batch_size"), 5),
            batch_gap_seconds=_as_float(sched.get("batch_gap_seconds"), 15.0),
            inter_batch_gap_seconds=_as_float(sched.get("inter_batch_gap_seconds"), 60.0),
            poll_interval_seconds=_as_float(sched.get("poll_interval_seconds"), 2.0),
            drain_grace_seconds=_as_int(sched.get("drain_grace_seconds"), 60),
            max_concurrent_accounts=_as_int(sched.get("max_concurrent_accounts"), 1),
            permission_cache_seconds=_as_int(sched.get("permission_cache_seconds"), 3600),
            claim_lease_seconds=_as_int(sched.get("claim_lease_seconds"), 600),
            delivery_ttl_hours=max(
                0.0, _as_float(sched.get("delivery_ttl_hours"), 48.0)
            ),
            max_destinations_per_job=max(0, _as_int(sched.get("max_destinations_per_job"), 0)),
            kill_switch_interval_seconds=_as_int(sched.get("kill_switch_interval_seconds"), 15),
            max_sends_per_minute=max(1, min(20, _as_int(sched.get("max_sends_per_minute"), 5))),
            adaptive_slowdown=_as_bool(sched.get("adaptive_slowdown"), True),
            send_idle_reset_seconds=max(
                60.0, _as_float(sched.get("send_idle_reset_seconds"), 300.0)
            ),
            send_resume_grace_seconds=max(
                0.0, _as_float(sched.get("send_resume_grace_seconds"), 30.0)
            ),
        ),
        security=SecurityConfig(
            master_key_path=root / "data" / "keys" / "master.key",
            allow_plaintext_fallback=_as_bool(sec.get("allow_plaintext_fallback"), False),
        ),
        mock=MockConfig(
            enabled=_as_bool(app.get("mock_mode"), False),
            latency_ms=_as_int(sched.get("mock_latency_ms"), 20),
            flood_wait_after=_as_int(sched.get("mock_flood_wait_after"), 0),
            failure_rate=_as_float(sched.get("mock_failure_rate"), 0.0),
        ),
        proxy=proxy,
        telegram=TelegramConfig(
            bot_enabled=_as_bool(tg.get("bot_enabled"), False),
            bot_token=bot_token,
            admin_ids=[int(x) for x in _as_list(tg.get("admin_ids"))],
            admin_bot_account_id=_as_int(tg.get("admin_bot_account_id"), 0),
            api_base=str(tg.get("api_base", "https://api.telegram.org")),
            proxy_url=configured_proxy,
            require_vpn_isolation=_as_bool(tg.get("require_vpn_isolation"), True),
            api_id=_as_int(os.environ.get("MPP_TELEGRAM_API_ID") or tg.get("api_id"), 0),
            api_hash=os.environ.get("MPP_TELEGRAM_API_HASH")
            or str(tg.get("api_hash", "") or ""),
            user_phone=str(tg.get("user_phone", "") or ""),
            user_session_path=str(
                tg.get("user_session_path", "data/user.session") or "data/user.session"
            ),
            bot_username=str(tg.get("bot_username", "alinaziribot") or ""),
            panel_url=str(tg.get("panel_url", "http://127.0.0.1:8765/") or ""),
            blocked_destination_keywords=[
                str(word).strip()
                for word in _as_list(
                    tg.get(
                        "blocked_destination_keywords",
                        [
                            "طلا", "دلار", "ارز", "سکه", "تتر", "حباب", "کریپتو",
                            "رمزارز", "فارکس", "alpari", "آلپاری", "وام", "سرمایه",
                            "ماساژ", "دعا", "صیغه", "بسته بندی", "کار در منزل",
                        ],
                    )
                )
                if str(word).strip()
            ],
            update_poll_timeout=_as_int(tg.get("update_poll_timeout"), 25),
            album_debounce_seconds=_as_float(tg.get("album_debounce_seconds"), 2.0),
            forward_mode=str(tg.get("forward_mode", "forward")).strip().lower(),
            forward_fallback=(
                str(tg.get("forward_fallback", "review")).strip().lower()
                if str(tg.get("forward_fallback", "review")).strip().lower() in {"review", "copy"}
                else "review"
            ),
        ),
        instagram=InstagramConfig(
            enabled=_as_bool(ig.get("enabled"), False),
            allow_external_staging_url=_as_bool(
                ig.get("allow_external_staging_url"), app.get("allow_external_staging", False)
            ),
            access_token=(
                os.environ.get("MPP_INSTAGRAM_TOKEN")
                or str(ig.get("access_token", "") or "")
            ),
            ig_user_id=(
                os.environ.get("MPP_INSTAGRAM_USER_ID")
                or str(ig.get("ig_user_id", "") or "")
            ),
            graph_base=str(ig.get("graph_base", "https://graph.facebook.com") or ""),
            graph_version=str(ig.get("graph_version", "v21.0") or "v21.0"),
            staging_base_url=str(ig.get("staging_base_url", "") or ""),
        ),
        backup=BackupConfig(
            enabled=_as_bool(backup.get("enabled"), True),
            dir=(
                root / str(backup["dir"])
                if backup.get("dir")
                else (data_dir / "backups" if data_override else root / "data" / "backups")
            ),
            keep_daily=max(
                1,
                min(
                    60,
                    _as_int(
                        os.environ.get("MPP_BACKUP_KEEP_DAILY"),
                        _as_int(backup.get("keep_daily"), 7),
                    ),
                ),
            ),
            keep_weekly=max(
                0,
                min(
                    52,
                    _as_int(
                        os.environ.get("MPP_BACKUP_KEEP_WEEKLY"),
                        _as_int(backup.get("keep_weekly"), 4),
                    ),
                ),
            ),
        ),
        logging=LoggingConfig(
            dir=root / str(log.get("dir", "logs")),
            level=str(
                os.environ.get("MPP_LOG_LEVEL") or log.get("level", "INFO")
            ).strip() or "INFO",
            max_bytes=max(
                250_000,
                min(
                    20_000_000,
                    _as_int(
                        os.environ.get("MPP_LOG_MAX_BYTES"),
                        _as_int(log.get("max_bytes"), 5_000_000),
                    ),
                ),
            ),
            backup_count=max(
                0,
                min(
                    20,
                    _as_int(
                        os.environ.get("MPP_LOG_BACKUP_COUNT"),
                        _as_int(log.get("backup_count"), 10),
                    ),
                ),
            ),
        ),
        bale_enabled=_as_bool(bale.get("enabled"), False),
        rubika_enabled=_as_bool(rubika.get("enabled"), False),
        allow_external_staging=_as_bool(app.get("allow_external_staging"), False),
        mock_mode=_as_bool(app.get("mock_mode"), False),
        maintenance=MaintenanceConfig(
            enabled=_as_bool(maint.get("enabled"), True),
            interval_seconds=max(60.0, _as_float(maint.get("interval_seconds"), 3600.0)),
            prune_enabled=_as_bool(maint.get("prune_enabled"), True),
            prune_max_deletions=max(0, _as_int(maint.get("prune_max_deletions"), 2000)),
            prune_metrics_days=max(1, _as_int(maint.get("prune_metrics_days"), 30)),
            prune_attempts_days=max(1, _as_int(maint.get("prune_attempts_days"), 90)),
            prune_updates_days=max(1, _as_int(maint.get("prune_updates_days"), 14)),
            prune_updates_keep=max(1, _as_int(maint.get("prune_updates_keep"), 1000)),
            prune_media_days=max(1, _as_int(maint.get("prune_media_days"), 90)),
            recheck_enabled=_as_bool(maint.get("recheck_enabled"), True),
            recheck_limit=max(1, _as_int(maint.get("recheck_limit"), 200)),
            recheck_max_age_hours=max(
                1.0, _as_float(maint.get("recheck_max_age_hours"), 24.0)
            ),
            recheck_retry_cap=max(1, _as_int(maint.get("recheck_retry_cap"), 3)),
            destination_fail_limit=max(
                0, _as_int(maint.get("destination_fail_limit"), 5)
            ),
        ),
        canary=CanaryConfig(
            enabled=_as_bool(canary.get("enabled"), False),
            channel_id=str(canary.get("channel_id", "") or "").strip(),
            group_id=str(canary.get("group_id", "") or "").strip(),
        ),
        cloud=CloudConfig(
            enabled=_as_bool(cloud.get("enabled"), False),
            base_url=str(
                os.environ.get("MPP_CLOUD_URL") or cloud.get("base_url", "") or ""
            ).strip(),
            engine_secret=str(
                os.environ.get("MPP_ENGINE_SECRET")
                or cloud.get("engine_secret", "")
                or ""
            ),
            admin_token=str(
                os.environ.get("MPP_CLOUD_ADMIN_TOKEN")
                or cloud.get("admin_token", "")
                or ""
            ),
            heartbeat_seconds=max(
                5.0, _as_float(cloud.get("heartbeat_seconds"), 20.0)
            ),
            claim_interval_seconds=max(
                0.25, _as_float(cloud.get("claim_interval_seconds"), 0.5)
            ),
            claim_wait_seconds=max(
                0.0, min(10.0, _as_float(cloud.get("claim_wait_seconds"), 8.0))
            ),
            claim_batch=max(1, min(25, _as_int(cloud.get("claim_batch"), 10))),
            sync_interval_seconds=max(
                30.0, _as_float(cloud.get("sync_interval_seconds"), 300.0)
            ),
            request_timeout=max(3.0, _as_float(cloud.get("request_timeout"), 15.0)),
            webhook_managed=_as_bool(cloud.get("webhook_managed"), True),
        ),
        downloader=DownloaderConfig(
            enabled=_as_bool(dl.get("enabled"), True),
            max_mb=max(1, min(50, _as_int(dl.get("max_mb"), 50))),
            directory=str(
                dl.get("directory", "data/media/downloads") or "data/media/downloads"
            ),
            timeout_seconds=max(5.0, _as_float(dl.get("timeout_seconds"), 60.0)),
            audio_format=str(dl.get("audio_format", "mp3") or "mp3").strip().lower(),
            keep_hours=max(1.0, _as_float(dl.get("keep_hours"), 12.0)),
        ),
        heavy_work=HeavyWorkConfig(
            enabled=heavy_mode != "off",
            mode=heavy_mode,
            max_concurrent=max(
                1,
                min(
                    4,
                    _as_int(
                        os.environ.get("MPP_HEAVY_MAX_CONCURRENT"),
                        _as_int(heavy.get("max_concurrent"), 1),
                    ),
                ),
            ),
            max_download_mb=max(
                1,
                min(
                    50,
                    _as_int(
                        os.environ.get("MPP_HEAVY_MAX_DOWNLOAD_MB"),
                        _as_int(heavy.get("max_download_mb"), 10),
                    ),
                ),
            ),
            download_timeout_seconds=max(
                5.0,
                min(
                    300.0,
                    _as_float(
                        os.environ.get("MPP_HEAVY_DOWNLOAD_TIMEOUT_SECONDS"),
                        _as_float(heavy.get("download_timeout_seconds"), 45.0),
                    ),
                ),
            ),
            max_story_mb=max(
                1.0,
                min(
                    50.0,
                    _as_float(
                        os.environ.get("MPP_HEAVY_MAX_STORY_MB"),
                        _as_float(heavy.get("max_story_mb"), 8.0),
                    ),
                ),
            ),
            max_story_pixels=max(
                100_000,
                min(
                    50_000_000,
                    _as_int(
                        os.environ.get("MPP_HEAVY_MAX_STORY_PIXELS"),
                        _as_int(heavy.get("max_story_pixels"), 16_000_000),
                    ),
                ),
            ),
            story_timeout_seconds=max(
                5.0,
                min(
                    300.0,
                    _as_float(
                        os.environ.get("MPP_HEAVY_STORY_TIMEOUT_SECONDS"),
                        _as_float(heavy.get("story_timeout_seconds"), 30.0),
                    ),
                ),
            ),
        ),
        coordination=CoordinationConfig(
            primary_url=str(os.environ.get("MPP_PRIMARY_URL") or "").strip().rstrip("/"),
            helper_token=str(os.environ.get("MPP_HELPER_TOKEN") or "").strip(),
            poll_seconds=max(
                1.0, min(60.0, _as_float(os.environ.get("MPP_HELPER_POLL_SECONDS"), 5.0))
            ),
            timeout_seconds=max(
                3.0,
                min(30.0, _as_float(os.environ.get("MPP_HELPER_TIMEOUT_SECONDS"), 10.0)),
            ),
            claim_lease_seconds=max(
                30, min(900, _as_int(os.environ.get("MPP_HELPER_LEASE_SECONDS"), 180))
            ),
        ),
        web=WebConfig(
            enabled=_as_bool(os.environ.get("MPP_WEB_ENABLED"), False),
            host=(os.environ.get("MPP_WEB_HOST") or "127.0.0.1").strip() or "127.0.0.1",
            port=_as_int(
                os.environ.get("MPP_WEB_PORT") or os.environ.get("PORT"), 8765
            ),
            token=os.environ.get("MPP_WEB_TOKEN", "").strip(),
            require_heartbeat=_as_bool(os.environ.get("MPP_WEB_REQUIRE_HEARTBEAT"), True),
            max_workers=max(
                1,
                min(32, _as_int(os.environ.get("MPP_WEB_MAX_WORKERS"), 8)),
            ),
        ),
    )


def ensure_dirs(config: AppConfig) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    (config.data_dir / "keys").mkdir(parents=True, exist_ok=True)
    (config.data_dir / "media" / "storage").mkdir(parents=True, exist_ok=True)
    (config.data_dir / "media" / "temp").mkdir(parents=True, exist_ok=True)
    config.backup.dir.mkdir(parents=True, exist_ok=True)
    config.logging.dir.mkdir(parents=True, exist_ok=True)
    # The welcome banner and the sub-bot avatar ship inside the package but are
    # read from <data>/branding; seed them once so a fresh install has a face.
    from .branding import ensure_brand_assets

    ensure_brand_assets(config.data_dir)
