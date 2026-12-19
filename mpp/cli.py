from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import signal
import sys
import time
import urllib.parse
from pathlib import Path

from . import __version__
from .app import App, restore_backup
from .config import PROJECT_ROOT, AppConfig, load_config
from .database import Account, AuditLog, Delivery, Destination, FormatterRule, Source
from .database.migrations import SCHEMA_VERSION
from .logging_setup import redact_text
from .tunnel.store import KINDS as _TUNNEL_KINDS


def _prepare_config(path: Path | None) -> AppConfig:
    if path is not None:
        return load_config(path)

    config = load_config()
    target = config.root / "config" / "settings.toml"
    if not target.exists():
        candidates = [PROJECT_ROOT / "config" / "settings.example.toml"]
        bundle = getattr(sys, "_MEIPASS", "")
        if bundle:
            candidates.append(Path(bundle) / "config" / "settings.example.toml")
        example = next((c for c in candidates if c.exists()), candidates[0])
        target.parent.mkdir(parents=True, exist_ok=True)
        if example.exists():
            shutil.copy2(example, target)
        else:
            target.write_text(
                '[app]\nmock_mode = true\n[scheduler]\n'
                'window_start = "10:00"\nwindow_end = "22:00"\n',
                encoding="utf-8",
            )
        print(f"created config: {target}")
    return load_config(target)


from . import cli_console
from .console import guarded as _guarded
from .console import print_table as _print_table


def cmd_init(args, config: AppConfig) -> int:
    app = App(config)
    app.init_defaults()
    app.close()
    print("initialized")
    print(f"  root      : {config.root}")
    print(f"  database  : {config.db.url}")
    print(f"  key source: {app.key_source}")
    print(f"  mock mode : {config.mock_mode}")
    print("next: python -m mpp demo")
    return 0


def cmd_demo(args, config: AppConfig) -> int:
    # `demo` is an offline, synthetic pipeline: it never talks to Telegram, so
    # it runs in mock mode even when the project itself is configured live.
    if not config.mock_mode:
        from dataclasses import replace

        print("demo: running the offline simulation (no Telegram traffic)", file=sys.stderr)
        config = replace(config, mock_mode=True)
    app = App(config)
    rows = asyncio.run(
        app.run_demo(count=args.count, with_image=args.image, album=args.album)
    )
    app.close()
    _print_table(
        rows,
        ["delivery_id", "platform", "destination", "operation", "status", "error_code", "attempts"],
    )
    published = sum(1 for row in rows if row["status"] == "published")
    print(f"\n{published}/{len(rows)} published (mock adapter)")
    return 0 if rows else 1


def cmd_run(args, config: AppConfig) -> int:
    from .security import SingleInstance, SingleInstanceError

    instance = SingleInstance(
        "Global\\MultiPlatformPublisher",
        lock_path=config.data_dir / "mpp.lock",
    )
    try:
        acquired = instance.acquire()
    except SingleInstanceError as exc:
        print(f"single-instance lock failed: {exc}")
        return 1
    if not acquired:
        print("another instance is already running")
        return 1

    app: App | None = None
    try:
        app = App(config, live_confirmed=bool(getattr(args, "confirm_live", False)))
        app.init_defaults()
        print(f"mode: {app.mode_banner()}")
        if not app.config.mock_mode and not app.live_confirmed:
            print(
                "live sending is NOT confirmed: zero sends and no Telegram "
                "polling. Re-run with --confirm-live to publish for real."
            )
        print("running... Ctrl+C to stop")
        asyncio.run(_run_app(app))
    except KeyboardInterrupt:  # Ctrl+C is the normal way to stop a service
        pass
    finally:
        if app is not None:
            app.close()
        instance.release()
    print("stopped")
    return 0


async def _run_app(app: App) -> None:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def _handler() -> None:
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handler)
        except (NotImplementedError, AttributeError):
            pass

    task = asyncio.create_task(app.run_forever())
    await stop.wait()
    app.scheduler.request_stop()
    if app.bot_poller is not None:
        app.bot_poller.request_stop()
    for panel in getattr(app, "panel_pollers", []):
        panel.request_stop()
    try:
        await asyncio.wait_for(task, timeout=app.config.scheduler.drain_grace_seconds)
    except TimeoutError:
        task.cancel()


def cmd_serve(args, config: AppConfig) -> int:
    """Hosted mode: Telegram engine + web console + /health in one process."""
    from .server import serve_engine

    return serve_engine(
        config, live_confirmed=bool(getattr(args, "confirm_live", False))
    )


def cmd_autostart(args, config: AppConfig) -> int:
    """Start the bot hidden at Windows login (current user, no admin)."""
    from .security import autostart

    action = str(getattr(args, "action", "status") or "status")
    try:
        if action == "enable":
            exe = Path(args.exe) if getattr(args, "exe", "") else None
            result = autostart.enable(
                config.root, exe,
                arguments=str(getattr(args, "arguments", "") or autostart.DEFAULT_ARGS),
            )
        elif action == "disable":
            result = autostart.disable()
        else:
            result = autostart.status()
    except (autostart.AutostartError, OSError) as exc:
        print(f"autostart: {exc}")
        return 1
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if action == "enable":
        print("autostart enabled: bot starts hidden at Windows login")
        print(f"  launcher: {result['path']}")
        print(f"  command:  {result['exe']} {result['arguments']}")
    elif action == "disable":
        print(
            "autostart removed" if result.get("removed")
            else "autostart was not set"
        )
    else:
        print("autostart: " + ("enabled" if result.get("enabled") else "disabled"))
        if result.get("enabled"):
            print(f"  launcher: {result['path']}")
            print(f"  command:  {result.get('exe', '')} {result.get('arguments', '')}")
    return 0


def cmd_status(args, config: AppConfig) -> int:
    app = App(config)
    try:
        if getattr(args, "json", False):
            payload = {"status": app.status(), "queue": app.queue_lag()}
            print(json.dumps(payload, ensure_ascii=False, default=str))
            return 0
        print(app.status_text())
        print("\n" + app.queue_text())
        return 0
    finally:
        app.close()


def cmd_review(args, config: AppConfig) -> int:
    app = App(config)
    print(app.review_text(limit=args.limit))
    app.close()
    return 0


def cmd_decide(args, config: AppConfig, approve: bool) -> int:
    app = App(config)
    try:
        if getattr(args, "all", False) or getattr(args, "job", None) is not None:
            count = app.approve_job_deliveries(args.job, approve=approve)
            verb = "requeued" if approve else "rejected"
            print(f"{count} delivery(s) {verb}" if count else "no delivery awaiting review")
            return 0 if count else 1
        if args.delivery_id is None:
            print("error: give a delivery id, --job <id> or --all")
            return 1
        ok = app.approve_delivery(args.delivery_id, approve=approve)
        print("done" if ok else "no change (wrong id or status is not needs_manager_review)")
        return 0 if ok else 1
    finally:
        app.close()


def cmd_add_source(args, config: AppConfig) -> int:
    app = App(config)
    try:
        permission = args.permission
        reason = ""
        if permission == "auto":
            permission, reason = asyncio.run(
                app.verify_source_access(
                    args.external_id,
                    platform=args.platform,
                )
            )
        source_id, created = app.create_source(
            args.external_id,
            title=args.title,
            platform=args.platform,
            kind=args.kind,
            permission=permission,
        )
        print(
            f"source {'created' if created else 'exists'}: #{source_id} "
            f"(permission={permission})"
        )
        if reason:
            print(f"access check: {reason}")
        if permission != "permitted":
            print(
                "collector will skip this source until approved: "
                f"mpp approve-source {source_id}"
            )
        return 0
    finally:
        app.close()


def cmd_approve_source(args, config: AppConfig) -> int:
    app = App(config)
    try:
        ok = app.approve_source(args.source_id, approve=not args.deny)
        if not ok:
            print(f"source not found: #{args.source_id}")
            return 1
        state = "denied" if args.deny else "permitted"
        print(f"source #{args.source_id}: {state}")
        return 0
    finally:
        app.close()


def cmd_add_account(args, config: AppConfig) -> int:
    if args.token and args.kind != "bot":
        print("error: --token is only valid with --kind bot")
        return 1
    if args.platform == "telegram" and args.kind == "bot" and not args.token:
        # Prefer an interactive prompt so the token never enters shell history.
        import getpass

        args.token = getpass.getpass("Telegram bot token (input hidden): ").strip()
    if args.platform == "telegram" and not args.token:
        print("error: a Telegram bot token is required")
        return 1
    if args.platform == "telegram" and args.kind != "bot":
        print(
            "error: Telegram now uses a single bot; personal user accounts are "
            "no longer supported"
        )
        return 1
    app = App(config)
    try:
        with app.db.session() as session:
            account = Account(platform=args.platform, label=args.label, kind=args.kind)
            session.add(account)
            session.commit()
            account_id = account.id
        if args.token:
            app.credentials.set_bot_token(account_id, args.label or "", args.token)
            app.register_secret(args.token)
        app.state.audit(
            "cli", "add_account", "account", account_id,
            {"platform": args.platform, "kind": args.kind, "label": args.label or ""},
        )
        print(f"account created: #{account_id}")
        return 0
    finally:
        app.close()


def cmd_accounts(args, config: AppConfig) -> int:
    app = App(config)
    try:
        rows = app.accounts_overview()
        if not rows:
            print("(no accounts)")
            return 0
        _print_table(
            rows,
            ["id", "platform", "label", "kind", "enabled", "has_bot_token", "has_session"],
        )
        return 0
    finally:
        app.close()


def cmd_delete_bot_token(args, config: AppConfig) -> int:
    if not args.confirm:
        print("refusing without --confirm: this removes the bot token only")
        return 1
    app = App(config)
    try:
        ok = app.delete_bot_token(args.account_id, actor="cli")
        print("bot token removed" if ok else "no bot token found for this account")
        return 0 if ok else 1
    finally:
        app.close()


def cmd_set_account_enabled(args, config: AppConfig, enabled: bool) -> int:
    app = App(config)
    try:
        ok = app.set_account_enabled(args.account_id, enabled, actor="cli")
        if not ok:
            print(f"account #{args.account_id} not found")
            return 1
        print(f"account #{args.account_id} is now {'enabled' if enabled else 'disabled'}")
        return 0
    finally:
        app.close()


def cmd_check_access(args, config: AppConfig) -> int:
    """Read-only checks: source readability and destination posting rights."""
    if not args.source and not args.destination:
        print("give --source and/or --destination")
        return 1
    app = App(config)
    try:
        rc = 0
        if args.source:
            verdict, reason = asyncio.run(
                app.verify_source_access(args.source)
            )
            print(f"source {args.source}: {verdict}" + (f" ({reason})" if reason else ""))
            rc = rc or (0 if verdict == "permitted" else 2)
        if args.destination:
            account_id = args.account_id or app.manager_bot_account_id()
            if not account_id:
                print("error: manager bot is not configured; give --account-id")
                return 1
            verdict = asyncio.run(
                app.verify_destination_access(args.destination, account_id)
            )
            print(f"destination {args.destination}: {verdict}")
            rc = rc or (0 if verdict == "permitted" else 2)
        return rc
    finally:
        app.close()


def cmd_canary_test(args, config: AppConfig) -> int:
    """Live acceptance test, isolated to the configured test channel/group."""
    from .canary import CanaryError, CanaryRunner, report_text

    app = App(config)
    try:
        runner = CanaryRunner(
            app,
            channel_id=getattr(args, "channel", "") or "",
            group_id=getattr(args, "group", "") or "",
        )
        try:
            report = asyncio.run(
                runner.run(confirm_live=bool(getattr(args, "confirm_live", False)))
            )
        except CanaryError as exc:
            print(f"canary refused: {exc}")
            return 2
        if getattr(args, "json", False):
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(report_text(report))
        return 0 if report["ok"] or report["mode"] == "plan" else 2
    finally:
        app.close()


def cmd_add_destination(args, config: AppConfig) -> int:
    app = App(config)
    account_id = args.account_id or app.manager_bot_account_id()
    if not account_id:
        print("manager bot is not configured; add it first or pass --account-id")
        return 1
    with app.db.session() as session:
        account = session.get(Account, account_id)
        if account is None:
            print(f"account #{account_id} not found")
            return 1
        destination = Destination(
            platform=args.platform,
            external_id=args.external_id,
            title=args.title or args.external_id,
            kind=args.kind,
            assigned_account_id=account.id,
            enabled=True,
        )
        session.add(destination)
        session.commit()
        print(f"destination created: #{destination.id}")
        return 0


# Telegram Desktop export chat types -> (destination kind, is_supergroup)
_EXPORT_CHAT_KINDS = {
    "private_group": ("group", False),
    "private_supergroup": ("group", True),
    "public_supergroup": ("group", True),
    "private_channel": ("channel", True),
    "public_channel": ("channel", True),
}


def _export_chat_external_id(chat_id: int, is_supergroup: bool) -> str:
    """Bot API id for a chat from a Telegram Desktop export (which stores it bare)."""
    return f"-100{chat_id}" if is_supergroup else f"-{chat_id}"


def _load_export_chats(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(str(path))
    if path.stat().st_size > 100 * 1024 * 1024:
        raise ValueError(
            "export file is too large; export only the chat list (no messages) as JSON"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    chats = data.get("chats") if isinstance(data, dict) else None
    if isinstance(chats, dict):
        rows = chats.get("list") or []
    elif isinstance(chats, list):
        rows = chats
    else:
        rows = []
    return [row for row in rows if isinstance(row, dict)]


def cmd_import_destinations(args, config: AppConfig) -> int:
    """Read a Telegram Desktop JSON export and add its groups/channels as destinations."""
    path = Path(args.from_path or (config.root / "result.json"))
    try:
        chats = _load_export_chats(path)
    except FileNotFoundError:
        print(f"export not found: {path}")
        return 1
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"cannot read export: {exc}")
        return 1

    app = App(config)
    try:
        with app.db.session() as session:
            existing = {row.external_id for row in session.query(Destination).all()}

        blocked = tuple(
            word.strip().lower()
            for word in config.telegram.blocked_destination_keywords
            if word.strip()
        )

        candidates: list[dict] = []
        skipped: list[str] = []
        for chat in chats:
            chat_type = str(chat.get("type") or "")
            title = str(chat.get("name") or chat.get("title") or "").strip()
            chat_id = chat.get("id")
            if not isinstance(chat_id, int) or isinstance(chat_id, bool):
                skipped.append(f"{title or '(no title)'}: no numeric id")
                continue
            if chat.get("left") is True:
                skipped.append(f"{title or chat_id}: left")
                continue
            lowered = title.lower()
            if blocked and any(word in lowered for word in blocked):
                skipped.append(f"{title or chat_id}: blocked (gold/currency group)")
                continue
            mapping = _EXPORT_CHAT_KINDS.get(chat_type)
            if mapping is None:
                skipped.append(f"{title or chat_id}: skipped type {chat_type or '?'}")
                continue
            kind, is_supergroup = mapping
            external_id = _export_chat_external_id(chat_id, is_supergroup)
            candidates.append(
                {
                    "title": title or external_id,
                    "kind": kind,
                    "external_id": external_id,
                    "exists": external_id in existing,
                }
            )

        if not candidates:
            print(f"no groups or channels found in {path}")
            for line in skipped:
                print(f"  skipped {line}")
            return 1

        _print_table(candidates, ["kind", "title", "external_id", "exists"])
        for line in skipped:
            print(f"  skipped {line}")

        new_rows = [row for row in candidates if not row["exists"]]
        if not args.apply:
            print(
                f"dry listing: {len(new_rows)} new destination(s); "
                "re-run with --apply to create them"
            )
            return 0
        if not new_rows:
            print("nothing to add; all chats are already destinations")
            return 0

        account_id = args.account_id or app.manager_bot_account_id()
        if not account_id:
            print("manager bot is not configured; add it first or pass --account-id")
            return 1
        with app.db.session() as session:
            account = session.get(Account, account_id)
            if account is None:
                print(f"account #{account_id} not found")
                return 1
            for row in new_rows:
                destination = Destination(
                    platform="telegram",
                    external_id=row["external_id"],
                    title=row["title"],
                    kind=row["kind"],
                    assigned_account_id=account.id,
                    enabled=True,
                )
                session.add(destination)
            session.commit()

        refreshed = 0
        with app.db.session() as session:
            by_external = {
                row.external_id: row for row in session.query(Destination).all()
            }
            for row in candidates:
                destination = by_external.get(row["external_id"])
                if destination is None:
                    continue
                if (destination.title or "") != row["title"] or destination.kind != row["kind"]:
                    destination.title = row["title"]
                    destination.kind = row["kind"]
                    refreshed += 1
            session.commit()
        if refreshed:
            print(f"updated titles for {refreshed} existing destination(s)")
        print(f"created {len(new_rows)} destination(s) for account #{account_id}")
        print("next: check-access --destination <id> for each one")
        return 0
    finally:
        app.close()


def _user_account(app, *, require: bool = False):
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


def _parse_codes(value: str) -> list[str]:
    codes = [item.strip().upper() for item in (value or "").split(",") if item.strip()]
    return codes or ["BOT_NOT_MEMBER", "PERMISSION_DENIED"]


def _parked_destinations(app, codes: list[str]) -> list[dict]:
    """Destinations that have parked deliveries with one of these error codes."""
    with app.db.session() as session:
        rows = (
            session.query(Destination, Delivery.last_error_code)
            .join(Delivery, Delivery.destination_id == Destination.id)
            .filter(
                Delivery.status == "needs_manager_review",
                Delivery.last_error_code.in_(codes),
                Destination.platform == "telegram",
                Destination.enabled.is_(True),
            )
            .all()
        )
        grouped: dict[int, dict] = {}
        for destination, code in rows:
            item = grouped.setdefault(
                int(destination.id),
                {
                    "id": int(destination.id),
                    "title": (destination.title or "")[:40],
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


def cmd_auth(args, config: AppConfig) -> int:
    """Create, inspect or drop the personal Telegram account session.

    The session is the alternative sending identity. It needs api_id/api_hash
    from https://my.telegram.org; nothing here ever prints the phone, the code
    or the api_hash.
    """
    from .platforms import telegram_session

    action = str(getattr(args, "action", "status") or "status").lower()

    if action == "login":
        if not telegram_session.is_configured(config):
            print("telegram api_id / api_hash are not configured.")
            print("  1. connect from a network that can open https://my.telegram.org")
            print("  2. API development tools -> create an app -> copy api_id/api_hash")
            print("  3. put them under [telegram] in config/settings.toml")
            print("     (or set MPP_TELEGRAM_API_ID / MPP_TELEGRAM_API_HASH)")
            return 1
        try:
            info = telegram_session.login(config, phone=args.phone or "")
        except telegram_session.SessionNotConfigured as exc:
            print(f"login failed: {exc}")
            return 1
        account_id = telegram_session.ensure_account_row(config, info)
        print(
            f"logged in as #{info['account_id']} {info['name']}"
            + (f" (@{info['username']})" if info["username"] else "")
        )
        print(f"session saved: {telegram_session.session_file(config)}")
        print(
            f"personal account in the database: #{account_id} (kind=user, enabled)"
        )
        print("the login code is not needed again while this session stays valid")
        return 0

    if action == "logout":
        removed = telegram_session.logout(config)
        if removed:
            print("personal session revoked and removed from this computer")
            return 0
        print("no personal session to remove")
        return 1

    state = telegram_session.status(config)
    print(f"session path: {state.path}")
    print(f"api_id/api_hash: {'configured' if state.configured else 'MISSING'}")
    print(f"session file: {'present' if state.session_exists else 'absent'}")
    if state.authorized is None:
        print("authorized: unknown")
    else:
        print(f"authorized: {'yes' if state.authorized else 'no'}")
    if state.account_id:
        print(f"account: #{state.account_id} {state.name}".rstrip())
    if state.username:
        print(f"username: @{state.username}")
    if state.phone_masked:
        print(f"phone: {state.phone_masked}")
    if state.error:
        print(f"note: {state.error}")
    proxy = config.proxy
    if proxy.enabled:
        print(f"tunnel listener: {proxy.host}:{proxy.socks_port} ({proxy.kind})")
    return 0 if state.ready else 1


def cmd_join_links(args, config: AppConfig) -> int:
    """Join chats with a user account, then register them as destinations.

    The Bot API cannot join a chat, so this is the one command that needs a
    Telethon user session (api_id/api_hash + interactive login).
    """
    if getattr(args, "from_destinations", False):
        return cmd_add_bot_to_destinations(args, config)

    from .platforms import telegram_joiner
    from .platforms.telegram_joiner import parse_link

    raw: list[str] = list(args.links or [])
    if args.from_path:
        path = Path(args.from_path)
        if not path.exists():
            print(f"links file not found: {path}")
            return 1
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                raw.append(line)
    if not raw:
        print("give t.me links as arguments or with --from <file> (one per line)")
        return 1

    invites = []
    for item in raw:
        invite = parse_link(item)
        if invite is None:
            print(f"skipped (not a t.me chat link): {item}")
            continue
        invites.append(invite)
    if not invites:
        print("no usable links")
        return 1

    tg = config.telegram
    if not tg.api_id or not tg.api_hash:
        print("telegram api_id / api_hash are not configured.")
        print("  1. open https://my.telegram.org -> API development tools")
        print("  2. put api_id and api_hash under [telegram] in config/settings.toml")
        print("     (or export MPP_TELEGRAM_API_ID / MPP_TELEGRAM_API_HASH)")
        return 1

    add_bot = not args.no_add_bot
    joiner = telegram_joiner.build(
        config,
        bot_username=tg.bot_username if add_bot else "",
        action_delay=float(getattr(args, "delay", 0) or telegram_joiner.DEFAULT_ACTION_DELAY),
    )
    print(
        f"joining {len(invites)} chat(s) with the user account"
        + (f" and adding @{tg.bot_username}" if add_bot else " (bot not added)")
    )
    results = asyncio.run(
        joiner.join_many(
            invites,
            phone=args.phone or tg.user_phone,
            add_bot=add_bot,
        )
    )

    app = App(config)
    created = 0
    try:
        account_id = args.account_id or app.manager_bot_account_id()
        rows: list[dict] = []
        with app.db.session() as session:
            existing = {row.external_id for row in session.query(Destination).all()}
            for result in results:
                rows.append(
                    {
                        "title": result["title"] or "—",
                        "external_id": result["external_id"] or "—",
                        "joined": result["joined"],
                        "bot_added": result["bot_added"],
                        "note": result["note"],
                    }
                )
                external_id = result["external_id"]
                if not result["joined"] or not external_id or not account_id:
                    continue
                if external_id in existing:
                    continue
                session.add(
                    Destination(
                        platform="telegram",
                        external_id=external_id,
                        title=result["title"] or external_id,
                        kind="group",
                        assigned_account_id=account_id,
                        enabled=True,
                    )
                )
                existing.add(external_id)
                created += 1
            session.commit()
        _print_table(
            rows, ["title", "external_id", "joined", "bot_added", "note"]
        )
    finally:
        app.close()

    joined = sum(1 for result in results if result["joined"])
    print(f"joined/already member: {joined}/{len(results)}; new destinations: {created}")
    if add_bot:
        print("next: mpp check-access --destination <id> to confirm the bot can post")
    return 0


def cmd_add_bot_to_destinations(args, config: AppConfig) -> int:
    """Add the manager bot to every enabled destination, without any links.

    `t.me/c/<id>` links only open for an account that is already a member, so
    they cannot drive the add-bot step. The user session resolves the stored
    destination ids directly instead.
    """
    from .platforms import telegram_joiner

    tg = config.telegram
    if not tg.api_id or not tg.api_hash:
        print("telegram api_id / api_hash are not configured.")
        print("  1. open https://my.telegram.org -> API development tools")
        print("  2. put api_id and api_hash under [telegram] in config/settings.toml")
        print("     (or export MPP_TELEGRAM_API_ID / MPP_TELEGRAM_API_HASH)")
        print("a bot can never join a chat by itself: only a user account can add it")
        return 1

    app = App(config)
    bot_username = (args.bot_username or tg.bot_username or "").strip().lstrip("@")
    if getattr(args, "bot_account_id", 0):
        # Which bot to add: resolve it from the stored token, never by hand.
        token = app.credentials.get_bot_token(args.bot_account_id)
        if not token:
            print(f"account #{args.bot_account_id} has no bot token")
            app.close()
            return 1
        try:
            adapter = app.adapters.get("telegram:bot")
            if adapter is None:
                from .platforms.telegram_bot import TelegramBotAdapter

                proxy_cfg = getattr(config, "proxy", None)
                adapter = TelegramBotAdapter(
                    token, tg.api_base, proxy_url=tg.proxy_url,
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
            me = asyncio.run(adapter.get_me())
            bot_username = str(me.get("username") or "")
        except Exception as exc:  # noqa: BLE001 - a bad token must not crash
            print(f"could not resolve bot account #{args.bot_account_id}: {exc}")
            app.close()
            return 1
    if not bot_username:
        print("no bot username to add; pass --bot-username or --bot-account-id")
        app.close()
        return 1
    try:
        with app.db.session() as session:
            destinations = (
                session.query(Destination)
                .filter(Destination.platform == "telegram", Destination.enabled.is_(True))
                .order_by(Destination.id)
                .all()
            )
            targets = [
                d.external_id
                for d in destinations
                if (d.external_id or "").startswith("-100")
            ]
    finally:
        app.close()
    if not targets:
        print("no enabled telegram destinations with a supergroup id")
        return 1

    joiner = telegram_joiner.build(config, bot_username=bot_username)
    print(
        f"adding @{bot_username} to {len(targets)} chat(s) with the user account"
    )
    results = asyncio.run(
        joiner.add_bot_to_ids(targets, phone=args.phone or tg.user_phone)
    )
    _print_table(results, ["title", "external_id", "bot_added", "note"])
    added = sum(1 for result in results if result["bot_added"])
    failed = len(results) - added
    print(f"bot added: {added}/{len(results)}; failed: {failed}")
    print("next: mpp sync-access --job <id> so only the permitted chats are queued")
    return 0


def cmd_add_bot_to_groups(args, config: AppConfig) -> int:
    """Add the configured bot to every group whose deliveries are parked.

    Safe pacing: one chat at a time with a configurable delay, FloodWait is
    honoured verbatim, and an account still inside its own FloodWait window is
    refused. Dry-run unless --apply is given.
    """
    from .database.clock import utcnow
    from .platforms import telegram_joiner

    tg = config.telegram
    if not tg.api_id or not tg.api_hash:
        print("telegram api_id / api_hash are not configured (see mpp auth login)")
        return 1
    bot_username = (args.bot_username or tg.bot_username or "").strip().lstrip("@")
    if not bot_username:
        print("no bot to add; set telegram.bot_username or pass --bot-username")
        return 1
    codes = _parse_codes(args.codes)
    app = App(config)
    try:
        user = _user_account(app)
        if user is None:
            print("no personal account in the database; run: mpp auth login")
            return 1
        if user["flood_until"] is not None and user["flood_until"] > utcnow():
            print(
                "the personal account is inside a Telegram FloodWait window until "
                f"{user['flood_until']} (UTC); nothing is sent"
            )
            return 1
        if args.all_destinations:
            with app.db.session() as session:
                rows = (
                    session.query(Destination)
                    .filter(
                        Destination.platform == "telegram",
                        Destination.enabled.is_(True),
                    )
                    .order_by(Destination.id)
                    .all()
                )
                targets = [
                    {
                        "id": int(row.id),
                        "title": (row.title or "")[:40],
                        "external_id": row.external_id,
                        "parked": 0,
                    }
                    for row in rows
                ]
        else:
            targets = _parked_destinations(app, codes)
        if not targets:
            print(f"no parked destinations with codes: {', '.join(codes)}")
            return 1
        rows = [
            {
                "id": row["id"],
                "group": row["title"],
                "external_id": row["external_id"],
                "parked": row.get("parked", 0),
            }
            for row in targets
        ]
        _print_table(rows[:40], ["id", "group", "external_id", "parked"])
        if not args.apply:
            print(
                f"dry run: @{bot_username} would be added to {len(targets)} group(s) "
                f"with {args.delay:.0f}s between attempts; re-run with --apply"
            )
            return 0

        joiner = telegram_joiner.build(
            config, bot_username=bot_username, action_delay=float(args.delay)
        )
        print(f"adding @{bot_username} to {len(targets)} group(s), slowly...")
        results = asyncio.run(
            joiner.add_bot_to_ids(
                [row["external_id"] for row in targets],
                phone=args.phone or tg.user_phone,
            )
        )
        _print_table(
            results, ["title", "external_id", "bot_added", "note"]
        )
        added = sum(1 for row in results if row["bot_added"])
        for row in results:
            app.state.audit(
                "cli",
                "add_bot_to_group",
                "destination",
                None,
                {
                    "external_id": row["external_id"],
                    "bot": bot_username,
                    "added": bool(row["bot_added"]),
                    "note": row["note"][:200],
                },
            )
        print(f"bot added: {added}/{len(results)}")
        print("next: mpp recheck-review --apply (groups the bot can now post to)")
        return 0
    finally:
        app.close()


def cmd_switch_destinations_to_user(args, config: AppConfig) -> int:
    """Re-assign parked destinations to the personal account (dry-run default).

    Parked deliveries whose last error is a membership/permission denial are
    moved to the account that actually joined the group (the virtual number),
    and those deliveries return to the queue.
    """
    from .database.clock import utcnow
    from .platforms.telegram_session import is_configured, session_file

    codes = _parse_codes(args.codes)
    app = App(config)
    try:
        user = _user_account(app)
        if user is None:
            print("no personal account in the database; run: mpp auth login first")
            return 1
        if user["flood_until"] is not None and user["flood_until"] > utcnow():
            print(
                "the personal account is inside a Telegram FloodWait window until "
                f"{user['flood_until']} (UTC); nothing is changed"
            )
            return 1
        targets = _parked_destinations(app, codes)
        if not targets:
            print(f"no parked deliveries with codes: {', '.join(codes)}")
            return 1
        rows = [
            {
                "id": row["id"],
                "group": row["title"],
                "current_account": row["account_id"],
                "parked": row["parked"],
                "codes": row["codes"],
            }
            for row in targets
        ]
        _print_table(rows[:40], ["id", "group", "current_account", "parked", "codes"])
        parked_total = sum(row["parked"] for row in targets)
        print(
            f"{len(targets)} destination(s) / {parked_total} parked delivery(s) "
            f"-> personal account #{user['id']} ({user['label']})"
        )
        if not args.apply:
            print("dry run: nothing changed; re-run with --apply")
            return 0
        if not is_configured(config) or not session_file(config).exists():
            print("the personal session is not ready; run: mpp auth login")
            return 1

        ids = [row["id"] for row in targets]
        with app.db.session() as session:
            destinations = (
                session.query(Destination).filter(Destination.id.in_(ids)).all()
            )
            for destination in destinations:
                destination.assigned_account_id = user["id"]
            requeued = (
                session.query(Delivery)
                .filter(
                    Delivery.destination_id.in_(ids),
                    Delivery.status == "needs_manager_review",
                    Delivery.last_error_code.in_(codes),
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
            app.delivery.invalidate_permission(
                row["external_id"], "telegram", "user", user["id"]
            )
        app.state.audit(
            "cli",
            "switch_destinations_to_user",
            "account",
            user["id"],
            {
                "destinations": len(ids),
                "requeued": int(requeued or 0),
                "codes": codes,
            },
        )
        print(
            f"assigned {len(ids)} destination(s) to account #{user['id']} and "
            f"returned {int(requeued or 0)} delivery(s) to the queue"
        )
        print("next: mpp run --confirm-live (sends now use the personal account)")
        return 0
    finally:
        app.close()


def cmd_export_invites(args, config: AppConfig) -> int:
    """Write real shareable links (t.me/<username> or t.me/+invite) for the
    enabled destinations, using the user session."""
    from .platforms import telegram_joiner

    tg = config.telegram
    if not tg.api_id or not tg.api_hash:
        print("telegram api_id / api_hash are not configured.")
        print("  1. open https://my.telegram.org -> API development tools")
        print("  2. put api_id and api_hash under [telegram] in config/settings.toml")
        return 1

    app = App(config)
    try:
        with app.db.session() as session:
            query = session.query(Destination).filter(
                Destination.platform == "telegram", Destination.enabled.is_(True)
            )
            if args.destination:
                query = query.filter(Destination.id.in_(args.destination))
            rows = query.order_by(Destination.id).all()
            targets = [d.external_id for d in rows if (d.external_id or "").startswith("-100")]
    finally:
        app.close()
    if not targets:
        print("no enabled telegram destinations to look at")
        return 1

    joiner = telegram_joiner.build(config)
    print(f"resolving {len(targets)} chat(s) with the user account")
    results = asyncio.run(joiner.export_links(targets, phone=args.phone or tg.user_phone))
    _print_table(results, ["title", "external_id", "link", "note"])

    usable = [r for r in results if r["link"]]
    out = Path(args.out)
    if not out.is_absolute():
        out = config.root / out
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"{r['external_id']} | {r['title']} | {r['link']}" for r in usable
    ]
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"usable links: {len(usable)}/{len(results)} -> {out}")
    print("next: mpp join-links --from <that file> (or keep adding by hand)")
    return 0


# ----------------------------------------------------------------------- proxy


def cmd_proxy_import(args, config: AppConfig) -> int:
    """Detect and store the owner's tunnel configuration (never printed)."""
    from .tunnel import import_tunnel_config, proxy_store_dir
    from .tunnel import store as tunnel_store

    if getattr(args, "clear", False):
        removed = tunnel_store.clear_store(config)
        print("removed: " + (", ".join(removed) if removed else "nothing"))
        return 0
    if not args.source:
        print("give the configuration file (recommended) or the share link")
        return 1
    result = import_tunnel_config(config, args.source, kind_hint=args.type)
    if not result.get("ok"):
        print(f"import failed: {result.get('error')}")
        return 1
    print(f"tunnel configuration imported: {result['kind']} (core: {result['core']})")
    print(f"stored under: {proxy_store_dir(config)} (owner-only, git-ignored)")
    if result.get("generated"):
        print(f"generated core config: {result['generated']}")
    print(f"local listener: {result['listener']}")
    if not config.proxy.enabled:
        print(
            "next: set [proxy] enabled = true (and required = true to fail closed) "
            "in config/settings.toml"
        )
    if result["core"] in {"xray", "sing-box"}:
        print("next: place the core binary, then run: mpp proxy start")
    else:
        print("this MTProto proxy is used directly by the personal account (mpp auth)")
    return 0


def cmd_proxy_start(args, config: AppConfig) -> int:
    from .tunnel import TunnelManager

    result = TunnelManager(config).start()
    if result.get("started"):
        print(
            f"tunnel listener ready: {result.get('listener')}"
            + (f" (pid {result.get('pid')})" if result.get("pid") else "")
        )
        return 0
    print(f"tunnel not started: {result.get('reason')}")
    return 1


def cmd_proxy_stop(args, config: AppConfig) -> int:
    from .tunnel import TunnelManager

    result = TunnelManager(config).stop()
    if result.get("stopped"):
        print(f"tunnel core stopped (pid {result.get('pid')})")
        return 0
    print(f"nothing stopped: {result.get('reason')}")
    return 0


def cmd_proxy_status(args, config: AppConfig) -> int:
    from .tunnel import tunnel_status

    print(json.dumps(tunnel_status(config), ensure_ascii=False, indent=2))
    return 0


def cmd_proxy_test(args, config: AppConfig) -> int:
    from .tunnel.probe import run_test

    result = run_test(config)
    bot = result.get("bot_api") or {}
    user = result.get("user_session") or {}
    print(f"listener {result['listener']}: {'ready' if result['listener_ready'] else 'DOWN'}")
    if result.get("note"):
        print(f"note: {result['note']}")
    if bot.get("ok"):
        print(f"bot api: ok in {bot.get('ms')} ms (@{bot.get('username')})")
    else:
        print(f"bot api: FAILED - {bot.get('error')}")
    if user.get("skipped"):
        print(f"user session: skipped ({user.get('error')})")
    elif user.get("ok"):
        print(f"user session: ok in {user.get('ms')} ms (@{user.get('username') or 'no username'})")
    else:
        print(f"user session: FAILED - {user.get('error')}")
    return 0 if bot.get("ok") and result["listener_ready"] else 1


def _render_toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return '"' + str(value).replace('"', '\\"') + '"'


def _update_toml_sections(path: Path, updates: dict[str, dict[str, object]]) -> list[str]:
    """Set keys inside existing sections, keeping comments and layout.

    Missing sections are appended, missing keys are added at the end of their
    section. Only the named keys are touched, so an owner's own edits survive.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    changed: list[str] = []
    for section, values in updates.items():
        header = f"[{section}]"
        try:
            start = next(i for i, line in enumerate(lines) if line.strip() == header)
        except StopIteration:
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(header)
            start = len(lines) - 1
        end = len(lines)
        for i in range(start + 1, len(lines)):
            stripped = lines[i].strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                end = i
                break
        for key, value in values.items():
            rendered = f"{key} = {_render_toml_value(value)}"
            replaced = False
            for i in range(start + 1, end):
                if lines[i].split("=", 1)[0].strip() == key and "=" in lines[i]:
                    if lines[i].strip() != rendered:
                        lines[i] = rendered
                        changed.append(f"[{section}] {key}")
                    replaced = True
                    break
            if not replaced:
                lines.insert(end, rendered)
                end += 1
                changed.append(f"[{section}] {key}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changed


def cmd_set_proxy(args, config: AppConfig) -> int:
    """Point every Telegram connection at the owner's local tunnel listener.

    The address is stored in [proxy] of settings.toml (socks5://host:port or
    http://host:port). An explicit [telegram] proxy_url is cleared so this
    setting always wins; nothing secret is printed.
    """
    target = Path(args.file) if getattr(args, "file", "") else (
        config.root / "config" / "settings.toml"
    )
    if not target.exists():
        print(f"settings file not found: {target}")
        return 1

    if getattr(args, "off", False):
        changed = _update_toml_sections(
            target, {"proxy": {"enabled": False}, "telegram": {"proxy_url": ""}}
        )
        print(f"proxy disabled in {target}")
        if changed:
            print("changed: " + ", ".join(changed))
        print("the Bot API and the personal account connect directly again")
        return 0

    value = (args.url or "").strip()
    if not value:
        print("give the local listener, e.g.:")
        print("  mpp set-proxy socks5://127.0.0.1:10808")
        print("  mpp set-proxy http://127.0.0.1:10809")
        print("  mpp set-proxy --off      (back to a direct connection)")
        return 1
    if "://" not in value:
        value = "socks5://" + value
    try:
        parsed = urllib.parse.urlparse(value)
        scheme = (parsed.scheme or "").lower()
        host = parsed.hostname or ""
        port = int(parsed.port or 0)
    except ValueError:
        print(f"not a valid listener address: {value}")
        return 1
    kinds = {"socks5": "socks5", "socks5h": "socks5", "http": "http", "https": "http"}
    kind = kinds.get(scheme)
    if kind is None:
        print(f"unsupported scheme '{scheme}': use socks5:// or http://")
        return 1
    if not host or not port:
        print(f"the address needs a host and a port: {value}")
        return 1

    port_key = "socks_port" if kind == "socks5" else "http_port"
    changed = _update_toml_sections(
        target,
        {
            "proxy": {
                "enabled": True,
                "type": kind,
                "host": host,
                port_key: port,
            },
            "telegram": {"proxy_url": ""},
        },
    )
    print(f"proxy set: {kind}://{host}:{port} (enabled)")
    print("changed: " + ", ".join(changed) if changed else "no change")
    print("next: start your tunnel client, then run: mpp proxy test")
    print("      (with required = true a missing listener blocks sends; no direct fallback)")
    return 0


def cmd_assign_destination(args, config: AppConfig) -> int:
    """Move one destination to another publishing bot account."""
    app = App(config)
    try:
        with app.db.session() as session:
            destination = session.get(Destination, args.destination_id)
            if destination is None:
                print(f"destination #{args.destination_id} not found")
                return 1
            account = session.get(Account, args.account_id)
            if account is None:
                print(f"account #{args.account_id} not found")
                return 1
            if account.platform != destination.platform:
                print("account and destination platforms differ")
                return 1
            if account.kind not in {"bot", "user"}:
                print("only bot or personal accounts can publish")
                return 1
            old = destination.assigned_account_id
            destination.assigned_account_id = account.id
            session.commit()
        app.state.audit(
            "cli", "assign_destination", "destination", args.destination_id,
            {"account_id": args.account_id, "previous_account_id": old},
        )
        print(
            f"destination #{args.destination_id} now publishes with "
            f"account #{args.account_id} ({account.label})"
        )
        return 0
    finally:
        app.close()


def cmd_sync_access(args, config: AppConfig) -> int:
    """Live-check every Telegram destination with the bot, then queue a job's
    deliveries only for the chats the bot can actually post to."""
    app = App(config)
    try:
        # Any Telegram bot account can be checked, not only the manager bot:
        # a second bot is usually added to a different set of groups.
        account_id = args.account_id or app.manager_bot_account_id()
        if not account_id:
            print("manager bot is not configured; pass --account-id")
            return 1
        with app.db.session() as session:
            account = session.get(Account, account_id)
            if (
                account is None
                or account.platform != "telegram"
                or account.kind not in {"bot", "user"}
            ):
                print(f"account #{account_id} is not a Telegram account")
                return 1
            label = account.label
            destinations = (
                session.query(Destination)
                .filter(Destination.platform == "telegram", Destination.enabled.is_(True))
                .order_by(Destination.id)
                .all()
            )
            targets = [(d.id, d.external_id, d.title or "") for d in destinations]

        rows: list[dict] = []
        permitted: set[int] = set()
        for dest_id, external_id, title in targets:
            verdict = asyncio.run(
                app.verify_destination_access(external_id, account_id)
            )
            if verdict == "permitted":
                permitted.add(dest_id)
            rows.append({"id": dest_id, "group": title[:38], "access": verdict})
            time.sleep(0.2)  # stay far below the Bot API per-bot rate

        _print_table(rows, ["id", "group", "access"])
        print(
            f"account #{account_id} ({label}) -> permitted: {len(permitted)} | "
            f"denied/unknown: {len(rows) - len(permitted)} | checked: {len(rows)}"
        )

        missing = [row for row in rows if row["id"] not in permitted]
        print(f"groups this bot cannot post to: {len(missing)}")
        if missing:
            print("add the bot to these chats, then run sync-access again:")
            for row in missing:
                print(f"  - #{row['id']} {row['group']}")

        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = config.root / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"# account #{account_id} {label} - checked live",
            "# permitted means the bot is a member and may post",
            "",
        ]
        for row in rows:
            mark = "permitted" if row["id"] in permitted else row["access"]
            lines.append(f"{row['id']}\t{mark}\t{row['group']}")
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"report written: {out_path}")

        if args.job is not None:
            with app.db.session() as session:
                deliveries = (
                    session.query(Delivery).filter(Delivery.job_id == args.job).all()
                )
                queued = 0
                for delivery in deliveries:
                    if delivery.destination_id in permitted:
                        delivery.status = "pending"
                        delivery.last_error_code = None
                        delivery.last_error_text = None
                        delivery.not_before = None
                        queued += 1
                    else:
                        delivery.status = "needs_manager_review"
                        delivery.last_error_code = "BOT_NOT_MEMBER"
                        delivery.last_error_text = (
                            "manager bot is not a member of this chat yet; nothing was sent"
                        )
                session.commit()
            app.queue.finalize_job(args.job)
            print(
                f"job {args.job}: {queued} delivery(s) queued for the groups the bot "
                f"is in, {len(deliveries) - queued} held"
            )
        return 0
    finally:
        app.close()


def cmd_spread_accounts(args, config: AppConfig) -> int:
    """Round-robin destinations over every enabled Telegram bot account.

    Splitting the fan-out keeps each bot under Telegram's per-bot limits and
    makes a single limited bot less likely to stall the whole queue.
    """
    app = App(config)
    try:
        with app.db.session() as session:
            bots = (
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
            if len(bots) < 2:
                print(
                    "need at least two enabled Telegram bot accounts; add one with "
                    "`mpp add-account --platform telegram --kind bot --label bot2`"
                )
                return 1
            destinations = (
                session.query(Destination)
                .filter(Destination.platform == "telegram")
                .order_by(Destination.id)
                .all()
            )
            if not destinations:
                print("no Telegram destinations")
                return 1

            counts = {bot.id: 0 for bot in bots}
            preview = [
                {
                    "destination": f"#{dest.id} {dest.title}",
                    "account": f"#{bots[index % len(bots)].id} {bots[index % len(bots)].label}",
                }
                for index, dest in enumerate(destinations)
            ]
            if not args.apply:
                _print_table(preview[:20], ["destination", "account"])
                print(
                    f"dry listing: {len(destinations)} destination(s) over "
                    f"{len(bots)} bot(s); re-run with --apply to save"
                )
                return 0

            for index, dest in enumerate(destinations):
                account = bots[index % len(bots)]
                dest.assigned_account_id = account.id
                counts[account.id] += 1
            session.commit()

        _print_table(
            [
                {"account": f"#{bot.id} {bot.label}", "destinations": counts[bot.id]}
                for bot in bots
            ],
            ["account", "destinations"],
        )
        print(f"spread {len(destinations)} destination(s) over {len(bots)} bot(s)")
        return 0
    finally:
        app.close()


def _telegram_link(external_id: str) -> str:
    """Best-effort clickable link for a Telegram chat id.

    Supergroup ids are stored as -100<internal id>; /c/<internal id> opens the
    chat for an account that is already a member. Public @usernames map to
    t.me/<username>. Only a member can derive this from the numeric id, which
    is why exports that also carry a username are still preferable.
    """
    value = (external_id or "").strip()
    if value.startswith("-100"):
        return f"https://t.me/c/{value[4:]}"
    if value.startswith("@"):
        return f"https://t.me/{value[1:]}"
    return ""


def cmd_list_export(args, config: AppConfig) -> int:
    """List every chat in a Telegram Desktop JSON export (read-only)."""
    path = Path(args.from_path or (config.root / "result.json"))
    try:
        chats = _load_export_chats(path)
    except FileNotFoundError:
        print(f"export not found: {path}")
        return 1
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"cannot read export: {exc}")
        return 1

    app = App(config)
    try:
        with app.db.session() as session:
            existing = {row.external_id for row in session.query(Destination).all()}
    finally:
        app.close()

    rows: list[dict] = []
    for chat in chats:
        title = str(chat.get("name") or chat.get("title") or "").strip()
        chat_id = chat.get("id")
        if not isinstance(chat_id, int) or isinstance(chat_id, bool):
            continue
        chat_type = str(chat.get("type") or "")
        username = str(chat.get("username") or "").strip().lstrip("@")
        mapping = _EXPORT_CHAT_KINDS.get(chat_type)
        if mapping is None:
            external_id = str(chat_id)
            is_supergroup = chat_type.endswith("supergroup")
        else:
            _kind, is_supergroup = mapping
            external_id = _export_chat_external_id(chat_id, is_supergroup)
        if username:
            link = f"https://t.me/{username}"
        elif is_supergroup:
            link = f"https://t.me/c/{chat_id}"
        else:
            link = ""
        rows.append(
            {
                "type": chat_type,
                "title": title,
                "external_id": external_id,
                "link": link,
                "exists": external_id in existing,
            }
        )

    if not rows:
        print(f"no chats found in {path}")
        return 1
    _print_table(rows, ["type", "title", "external_id", "link", "exists"])
    known = sum(1 for row in rows if row["exists"])
    print(f"{len(rows)} chat(s) in {path}; {known} already destinations")
    return 0


def cmd_destinations(args, config: AppConfig) -> int:
    app = App(config)
    with app.db.session() as session:
        rows = session.query(Destination).order_by(Destination.id).all()
        for row in rows:
            line = (
                f"#{row.id} | {row.title or '(no name)'} | "
                f"account={row.assigned_account_id or '—'} | "
                f"{'active' if row.enabled else 'off'} | "
                f"{row.platform}:{row.external_id}"
            )
            if getattr(args, "links", False):
                link = _telegram_link(row.external_id) if row.platform == "telegram" else ""
                line = f"{line} | {link or '—'}"
            print(line)
    app.close()
    return 0


def cmd_toggle_destination(args, config: AppConfig, enable: bool) -> int:
    app = App(config)
    with app.db.session() as session:
        destination = session.get(Destination, args.destination_id)
        if destination is None:
            print("destination not found")
            return 1
        destination.enabled = enable
        session.commit()
    app.close()
    print("updated")
    return 0


def cmd_sources(args, config: AppConfig) -> int:
    app = App(config)
    # The manager bot is @<telegram.bot_username> (e.g. @alinaziribot);
    # "manager-bot" was only its first setup label.
    manager = (config.telegram.bot_username or "manager-bot").strip().lstrip("@")
    with app.db.session() as session:
        rows = session.query(Source).order_by(Source.id).all()
        for row in rows:
            print(
                f"#{row.id} | {row.platform} | {row.external_id} | "
                f"permission={row.permission_status} | enabled={row.enabled} | "
                f"reader={manager if row.platform == 'telegram' else '—'}"
            )
    app.close()
    return 0


def cmd_backup(args, config: AppConfig) -> int:
    app = App(config)
    record = app.create_backup(kind=args.kind)
    app.close()
    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


def cmd_restore(args, config: AppConfig) -> int:
    result = restore_backup(config, Path(args.path))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("system is in GLOBAL_STOP; review deliveries, then /resume")
    return 0


def cmd_key_status(args, config: AppConfig) -> int:
    from .security import CryptoError, MasterKeyManager
    from .security.dpapi import is_windows
    from .security.key_escrow import key_fingerprint

    manager = MasterKeyManager(
        config.security.master_key_path,
        config.security.allow_plaintext_fallback,
    )
    try:
        key, source = manager.load_existing()
    except CryptoError as exc:
        print(f"master key: unavailable ({redact_text(str(exc))})")
        return 1
    print(
        json.dumps(
            {
                "path": str(config.security.master_key_path),
                "source": source,
                "dpapi_available": is_windows(),
                "fingerprint": key_fingerprint(key),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_key_export(args, config: AppConfig) -> int:
    """Write a passphrase-encrypted escrow copy of the master key."""
    import getpass

    from .security import CryptoError, MasterKeyManager
    from .security.key_escrow import export_key

    manager = MasterKeyManager(
        config.security.master_key_path,
        config.security.allow_plaintext_fallback,
    )
    try:
        key, _source = manager.load_existing()
    except CryptoError as exc:
        print(f"error: {redact_text(str(exc))}")
        return 1
    first = getpass.getpass("گذرواژهٔ escrow (حداقل ۱۰ نویسه): ")
    second = getpass.getpass("تکرار گذرواژهٔ escrow: ")
    if first != second:
        print("error: passphrases do not match")
        return 1
    try:
        record = export_key(key, Path(args.path), first)
    except Exception as exc:  # noqa: BLE001 - do not echo the passphrase
        print(f"error: {type(exc).__name__}: {redact_text(str(exc))}")
        return 1

    app = App(config, configure_logs=False)
    try:
        app.state.audit(
            "cli", "export_master_key", "key", record["fingerprint"],
            {"path": record["path"]},
        )
    finally:
        app.close()
    print(f"key escrow written: {record['path']}")
    print(f"fingerprint: {record['fingerprint']} (key itself was not printed)")
    return 0


def cmd_key_import(args, config: AppConfig) -> int:
    """Restore an escrowed key after verifying it against existing ciphertext."""
    import getpass
    import shutil
    from datetime import datetime

    from .database import Bot, Database, PlatformConnection
    from .security import (
        CredentialStore,
        CryptoBox,
        CryptoError,
        MasterKeyManager,
    )
    from .security.key_escrow import import_key, key_fingerprint

    if not args.confirm:
        print("refusing without --confirm: importing a key rewrites data/keys/master.key")
        return 1
    passphrase = getpass.getpass("گذرواژهٔ escrow: ")
    try:
        key = import_key(Path(args.path), passphrase)
    except Exception as exc:  # noqa: BLE001 - never echo the passphrase
        print(f"error: {type(exc).__name__}: {redact_text(str(exc))}")
        return 1

    # Verify the escrowed key against existing encrypted rows BEFORE replacing
    # the live key; a wrong key must not brick the database.
    db = Database(config.db.url)
    db.init()
    try:
        store = CredentialStore(db, CryptoBox(key))
        with db.session() as session:
            checks = [
                (row.account_id, bytes(row.token_ciphertext), "bot")
                for row in session.query(Bot).all()
                if row.token_ciphertext
            ]
            checks += [
                (
                    row.account_id,
                    bytes(row.credentials_ciphertext),
                    str(row.platform),
                )
                for row in session.query(PlatformConnection).all()
                if row.credentials_ciphertext
            ]
        for account_id, ciphertext, kind in checks:
            try:
                if kind == "bot":
                    store.get_bot_token(int(account_id))
                else:
                    store.get_platform_credential(int(account_id), kind)
            except CryptoError:
                print(
                    "error: the escrowed key does not decrypt existing credentials; "
                    "the live key was not changed"
                )
                return 1
    finally:
        db.dispose()

    manager = MasterKeyManager(
        config.security.master_key_path,
        config.security.allow_plaintext_fallback,
    )
    backup_path = None
    if manager.path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = manager.path.with_name(manager.path.name + f".pre-import-{stamp}.bak")
        shutil.copy2(manager.path, backup_path)
    try:
        source = manager.write_key(key)
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {redact_text(str(exc))}")
        return 1

    app = App(config, configure_logs=False)
    try:
        app.state.audit(
            "cli", "import_master_key", "key", key_fingerprint(key),
            {"path": str(args.path), "source": source, "previous_backup": str(backup_path or "")},
        )
    finally:
        app.close()
    print(f"master key imported from {args.path}")
    print(f"fingerprint: {key_fingerprint(key)} (key itself was not printed)")
    if backup_path is not None:
        print(f"previous key file preserved at: {backup_path}")
    print("restart the application before any further operation")
    return 0


def cmd_doctor(args, config: AppConfig) -> int:
    app = App(config)
    print(json.dumps(app.doctor(), ensure_ascii=False, indent=2))
    app.close()
    return 0


def cmd_prune(args, config: AppConfig) -> int:
    """Conservative retention. Dry-run unless --apply is given."""
    from .core.prune import Pruner

    app = App(config)
    try:
        report = Pruner(app.db, media_dir=config.data_dir / "media").run(
            dry_run=not bool(getattr(args, "apply", False)),
            metrics_days=int(getattr(args, "metrics_days", 30)),
            attempts_days=int(getattr(args, "attempts_days", 90)),
            updates_days=int(getattr(args, "updates_days", 14)),
            updates_keep=int(getattr(args, "updates_keep", 1000)),
            media_days=int(getattr(args, "media_days", 90)),
            max_deletions=int(getattr(args, "max_deletions", 5000)),
        )
    finally:
        app.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["dry_run"]:
        print("dry run: nothing was deleted. Re-run with --apply to delete.")
    return 0


def cmd_stop_stale(args, config: AppConfig) -> int:
    """Quarantine pending deliveries created before the cutoff."""
    from datetime import timedelta

    from .database.clock import utcnow

    app = App(config)
    try:
        hours = max(0.0, float(getattr(args, "older_than_hours", 24.0)))
        cutoff = utcnow() - timedelta(hours=hours)
        report = app.queue.stop_stale_pending(
            cutoff,
            reason=str(getattr(args, "reason", "stale_cleanup")),
            dry_run=not bool(getattr(args, "apply", False)),
            target_status="expired" if getattr(args, "expire", False) else "stopped",
        )
    finally:
        app.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["dry_run"]:
        print("dry run: nothing was stopped. Re-run with --apply to apply.")
    return 0


def cmd_unblock_destinations(args, config: AppConfig) -> int:
    """Return retired groups to the send cycle after a manual fix."""
    from .core.destination_guard import retired_destinations, unblock_destinations

    app = App(config)
    try:
        ids = tuple(int(value) for value in (getattr(args, "destination", None) or []))
        if getattr(args, "list", False):
            report = {
                "dry_run": True,
                "candidates": None,
                "retired": retired_destinations(app.db, ids),
            }
        else:
            report = unblock_destinations(
                app.db, ids, dry_run=not bool(getattr(args, "apply", False))
            )
    finally:
        app.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("dry_run") and not getattr(args, "list", False):
        print("dry run: nothing changed. Re-run with --apply to unblock.")
    return 0


def cmd_recheck_review(args, config: AppConfig) -> int:
    """Re-ask the platform for parked membership/permission deliveries."""
    app = App(config)
    try:
        report = asyncio.run(
            app.recheck_review_deliveries(
                limit=int(getattr(args, "limit", 500)),
                dry_run=(
                    not bool(getattr(args, "apply", False))
                    or bool(getattr(args, "dry_run", False))
                ),
                max_age_hours=float(getattr(args, "max_age_hours", 24.0)),
                retry_cap=int(getattr(args, "retry_cap", 3)),
            )
        )
    finally:
        app.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["expired"]:
        print(
            f"{report['expired']} review row(s) are older than "
            f"{report['max_age_hours']:g}h and are archived, not requeued."
        )
    if report["dry_run"]:
        print("dry run: nothing was requeued or archived. Re-run with --apply to apply.")
    return 0


def cmd_studio(args, config: AppConfig) -> int:
    """Open the standalone PySide6 app (optional ``studio`` extra)."""
    try:
        from importlib import import_module

        run = import_module(".studio", __package__).run
    except ImportError:
        print(
            "MPP Studio needs PySide6. Install it with: "
            "pip install -e .[studio]"
        )
        return 1
    app = App(config)
    app.init_defaults()
    try:
        return run(app)
    finally:
        if not getattr(app, "_closed", False):
            app.close()


def cmd_gui(args, config: AppConfig) -> int:
    from .admin.desktop import launch

    app = App(config)
    app.init_defaults()
    try:
        launch(
            app,
            classic=bool(getattr(args, "classic", False)),
            port=int(getattr(args, "port", 0) or 0),
        )
    finally:
        app.close()
    return 0


def _resolve_customer(app, value: str) -> dict:
    for row in app.customers.list_customers():
        if str(row["id"]) == str(value) or row["code"] == value:
            return row
    raise ValueError(f"customer not found: {value}")


def cmd_customers(args, config: AppConfig) -> int:
    from .customers import CREDIT_UNIT_FA

    app = App(config)
    try:
        rows = [
            {
                "id": row["id"],
                "code": row["code"],
                "name": row["name"],
                "status": row["status_fa"],
                "plan": row["plan_code"] or "-",
                "groups": f"{row['groups_selected']}/{row['group_limit_fa']}",
                "credits": row["balance"],
                "quota": f"{row['quota_used']}/{row['quota_limit']}" if row["quota_limit"] else "unlimited",
                "daily": (
                    f"{row['daily_used']}/{row['daily_limit']}"
                    if row["daily_limit"]
                    else "unlimited"
                ),
                "published": row["published"],
            }
            for row in app.customers.list_customers()
        ]
        _print_table(
            rows,
            ["id", "code", "name", "status", "plan", "groups", "credits", "quota",
             "daily", "published"],
        )
        totals = app.customers.totals()
        print(
            f"\ntotal={totals['customers']} active={totals['active']} "
            f"suspended={totals['suspended']} credits={totals['credit_total']} "
            f"overdrawn={totals['overdrawn']}"
        )
        print(f"billing unit: {CREDIT_UNIT_FA}")
        print(
            f"daily exhausted: {totals['daily_exhausted']} "
            f"at-group-limit: {totals['at_group_limit']}"
        )
    finally:
        app.close()
    return 0


def cmd_plans(args, config: AppConfig) -> int:
    from .customers.plans import plan_summary

    app = App(config)
    try:
        rows = [
            {
                "code": row["code"],
                "name": row["name"],
                "groups": row["group_limit_fa"],
                "active": "yes" if row["active"] else "no",
                "note": row["note"][:32],
            }
            for row in app.plans.list_plans()
        ]
        _print_table(rows, ["code", "name", "groups", "active", "note"])
        print(f"active plans: {plan_summary(app.plans.list_plans())}")
    finally:
        app.close()
    return 0


def cmd_save_plan(args, config: AppConfig) -> int:
    app = App(config)
    try:
        row = app.plans.save(
            args.code,
            name=args.name,
            group_limit=args.groups,
            active=False if args.inactive else (True if args.active else None),
            note=args.note,
        )
        print(
            f"plan {row['code']}: name={row['name']} "
            f"group_limit={row['group_limit']} active={row['active']}"
        )
    finally:
        app.close()
    return 0


def cmd_payment_settings(args, config: AppConfig) -> int:
    """Card-to-card settings used by the customer bot (DB, not config)."""
    app = App(config)
    try:
        if args.show or not (args.card and args.owner):
            settings = app.payments.settings()
            print(f"card_number: {settings['card_number_fa'] or '—'}")
            print(f"card_owner: {settings['card_owner'] or '—'}")
            print(f"instructions: {settings['instructions'] or '—'}")
            if not args.show:
                print("برای تنظیم: mpp payment-settings --card 6037... --owner \"نام\"")
            return 0
        settings = app.payments.save_settings(
            card_number=args.card,
            card_owner=args.owner,
            instructions=args.instructions or "",
            actor="cli",
        )
        print(f"payment settings saved: {settings['card_number_fa']} | {settings['card_owner']}")
    finally:
        app.close()
    return 0


def cmd_payment_receipts(args, config: AppConfig) -> int:
    """List card-to-card receipts (pending by default)."""
    app = App(config)
    try:
        rows = (
            app.payments.pending_receipts(args.limit)
            if args.pending
            else app.payments.recent_receipts(args.limit)
        )
        if not rows:
            print("no receipts")
            return 0
        for row in rows:
            print(
                f"#{row['id']} | {row['status']} | {row['full_name'] or '—'} | "
                f"@{row['telegram_username'] or '—'} | id {row['telegram_user_id'] or '—'} | "
                f"{row['plan_code']} | {row['amount_toman']} | {row['submitted_at_iso']}"
            )
        print(f"pending: {app.payments.pending_count()}")
    finally:
        app.close()
    return 0


def cmd_set_plan(args, config: AppConfig) -> int:
    app = App(config)
    try:
        customer = _resolve_customer(app, args.customer)
        result = app.customers.set_plan(customer["id"], args.plan)
        print(
            f"{customer['code']}: plan={result['plan_code']} "
            f"group_limit={result['group_limit']} "
            f"groups_selected={result['groups_selected']} "
            f"disabled={len(result['disabled_destinations'])}"
        )
    finally:
        app.close()
    return 0


def cmd_set_daily_quota(args, config: AppConfig) -> int:
    app = App(config)
    try:
        customer = _resolve_customer(app, args.customer)
        if args.reset:
            app.customers.reset_daily_used(customer["id"])
            print(f"{customer['code']}: daily counter reset")
            return 0
        result = app.customers.set_daily_quota(customer["id"], args.limit)
        print(
            f"{customer['code']}: daily_limit={result['daily_limit']} "
            f"daily_used={result['daily_used']}"
        )
    finally:
        app.close()
    return 0


def cmd_select_groups(args, config: AppConfig) -> int:
    app = App(config)
    try:
        customer = _resolve_customer(app, args.customer)
        ids = [int(part) for part in str(args.groups).replace(" ", "").split(",") if part]
        result = app.customers.select_destinations(customer["id"], ids)
        print(
            f"{customer['code']}: requested={result['requested']} "
            f"selected={result['selected_count']} allowed={result['allowed']} "
            f"trimmed={result['trimmed']}"
        )
        if result["removed"]:
            print(f"unlinked: {result['removed']}")
        if result["skipped_foreign"]:
            print(f"owned by another customer (skipped): {result['skipped_foreign']}")
        if result["missing"]:
            print(f"not found: {result['missing']}")
        if result["warning_fa"]:
            print(result["warning_fa"])
    finally:
        app.close()
    return 0


def cmd_add_customer(args, config: AppConfig) -> int:
    app = App(config)
    try:
        row = app.customers.create_customer(
            args.code,
            display_name=args.name or "",
            note=args.note or "",
            initial_credits=args.credits,
            quota_limit=args.quota,
            period_days=args.period_days,
            plan_code=args.plan or None,
            daily_limit=args.daily_limit,
        )
        print(
            f"customer #{row['id']} created: {row['code']} balance={row['balance']} "
            f"plan={row['plan_code'] or '-'} group_limit={row['group_limit_fa']} "
            f"daily_limit={row['daily_limit']}"
        )
    finally:
        app.close()
    return 0


def cmd_add_credit(args, config: AppConfig) -> int:
    app = App(config)
    try:
        customer = _resolve_customer(app, args.customer)
        result = app.customers.add_credits(customer["id"], args.amount, note=args.note or "")
        print(
            f"{customer['code']}: balance={result['balance']} "
            f"transaction=#{result['transaction_id']}"
        )
    finally:
        app.close()
    return 0


def cmd_set_quota(args, config: AppConfig) -> int:
    app = App(config)
    try:
        customer = _resolve_customer(app, args.customer)
        result = app.customers.set_quota(customer["id"], args.quota)
        print(f"{customer['code']}: quota_limit={result['quota_limit']}")
    finally:
        app.close()
    return 0


def cmd_customer_status(args, config: AppConfig, active: bool) -> int:
    app = App(config)
    try:
        customer = _resolve_customer(app, args.customer)
        if active:
            result = app.customers.activate(customer["id"])
            print(f"{customer['code']}: activated={result['changed']}")
        else:
            result = app.customers.suspend(customer["id"])
            print(
                f"{customer['code']}: suspended={result['changed']} "
                f"disabled_destinations={len(result['disabled_destinations'])}"
            )
    finally:
        app.close()
    return 0


def cmd_link_customer(args, config: AppConfig) -> int:
    app = App(config)
    try:
        customer_id = None
        if args.customer:
            customer_id = _resolve_customer(app, args.customer)["id"]
        app.customers.link_destination(args.destination_id, customer_id)
        print(f"destination #{args.destination_id} -> customer {customer_id or 'none'}")
    finally:
        app.close()
    return 0


def cmd_group_health(args, config: AppConfig) -> int:
    app = App(config)
    try:
        rows = [
            {
                "id": row["id"],
                "group": row["title"],
                "status": row["status_fa"],
                "pending": row["pending"],
                "ok": row["published"],
                "error": (row["error_code"] or "")[:24],
                "class": row["error_class_fa"],
                "customer": row["customer_code"],
            }
            for row in app.group_health()
        ]
        _print_table(rows, ["id", "group", "status", "pending", "ok", "error", "class", "customer"])
    finally:
        app.close()
    return 0


def cmd_errors(args, config: AppConfig) -> int:
    app = App(config)
    try:
        rows = [
            {
                "delivery": row["delivery_id"],
                "group": row["destination"],
                "class": row["error_class_fa"],
                "code": row["error_code"],
                "status": row["status"],
                "retry": "pending" if row["retry_pending"] else "no",
                "customer": row["customer_code"],
            }
            for row in app.error_feed(limit=args.limit, class_key=args.error_class)
        ]
        _print_table(rows, ["delivery", "group", "class", "code", "status", "retry", "customer"])
    finally:
        app.close()
    return 0


def cmd_pause(args, config: AppConfig) -> int:
    app = App(config)
    try:
        app.pause_forwarding()
        print("forwarding paused (queue is kept; audited)")
    finally:
        app.close()
    return 0


def cmd_resume(args, config: AppConfig) -> int:
    app = App(config)
    try:
        app.resume_forwarding()
        print("forwarding resumed (audited)")
    finally:
        app.close()
    return 0


def cmd_add_contact(args, config: AppConfig) -> int:
    app = App(config)
    try:
        tags = [tag.strip() for tag in (args.tags or "").split(",") if tag.strip()]
        contact_id = app.contacts.add(
            args.name, args.phone, tags=tags, dnt=args.dnt, notes=args.notes or ""
        )
        print(f"contact created: #{contact_id}")
        return 0
    except ValueError as exc:
        print(f"error: {exc}")
        return 1
    finally:
        app.close()


def cmd_contacts(args, config: AppConfig) -> int:
    app = App(config)
    rows = app.contacts.list(limit=args.limit)
    app.close()
    for row in rows:
        print(f"#{row.id} | {row.display_name} | {row.phone} | tags={','.join(row.tags)} | DNT={row.dnt}")
    return 0


def cmd_export_contacts(args, config: AppConfig) -> int:
    from pathlib import Path

    from .contacts import export_csv, export_xlsx

    exclude_dnt = bool(getattr(args, "exclude_dnt", False))
    app = App(config)
    rows = app.contacts.list(limit=args.limit, exclude_dnt=exclude_dnt)
    app.close()
    target = Path(args.path)
    try:
        count = (
            export_xlsx(rows, target, exclude_dnt=exclude_dnt)
            if args.format == "xlsx"
            else export_csv(rows, target, exclude_dnt=exclude_dnt)
        )
    except RuntimeError as exc:
        print(f"error: {exc}")
        return 1
    print(f"exported {count} contacts to {target}")
    return 0


def cmd_metrics(args, config: AppConfig) -> int:
    app = App(config)
    print(app.metrics_text(args.hours))
    for alert in app.check_alerts():
        print(f"⚠️ هشدار: {alert['message']}")
    app.close()
    return 0


def cmd_gaps(args, config: AppConfig) -> int:
    app = App(config)
    rows = app.open_gaps(limit=args.limit)
    app.close()
    if not rows:
        print("(no open gaps)")
        return 0
    _print_table(rows, ["id", "source_id", "after", "before", "size"])
    return 0


def cmd_dry_run(args, config: AppConfig) -> int:
    app = App(config)
    try:
        if getattr(args, "pending", False):
            preview = app.preview_pending(getattr(args, "limit", 10))
            if not preview:
                print("queue is empty; nothing to preview")
                return 0
            for row in preview:
                print(f"#{row['message_id']} | {row['text']}")
                print(
                    f"  source: {row['source_ref'] or '—'} | "
                    f"pending deliveries: {row['pending_deliveries']}"
                )
                for item in row["destinations"]:
                    mode = (
                        "forward"
                        if item["mode"] == "forward"
                        else f"copy ({item['forward_block']})"
                    )
                    print(f"  - {item['destination']} -> {mode}")
            return 0
        if args.message_id is None:
            print("give a message_id or use --pending")
            return 1
        rows = app.dry_run(args.message_id)
    finally:
        app.close()
    if not rows:
        print("no routes for this message")
        return 1
    _print_table(
        rows,
        ["destination_id", "destination", "operation", "ok", "adapter_enabled", "violations"],
    )
    return 0


def cmd_arm(args, config: AppConfig) -> int:
    app = App(config)
    try:
        disarm = bool(getattr(args, "disarm", False))
        app.arm_first_run(disarm=disarm)
        print(
            "disarmed: real publishing is paused"
            if disarm
            else "armed: first real forward approved"
        )
        return 0
    finally:
        app.close()


def cmd_rules(args, config: AppConfig) -> int:
    app = App(config)
    with app.db.session() as session:
        rows = session.query(FormatterRule).order_by(FormatterRule.id).all()
        for rule in rows:
            print(
                f"#{rule.id} | destination={rule.destination_id} | platform={rule.platform} | "
                f"caption={rule.max_caption_len} | edge={rule.max_image_edge} | "
                f"mb={rule.max_file_mb} | mime={rule.allowed_mime_types_json}"
            )
    app.close()
    return 0


def cmd_add_rule(args, config: AppConfig) -> int:
    import json

    app = App(config)
    with app.db.session() as session:
        if args.destination_id is not None and session.get(
            Destination, args.destination_id
        ) is None:
            print("destination not found")
            return 1
        rule = FormatterRule(
            destination_id=args.destination_id,
            platform=args.platform,
            max_caption_len=args.max_caption,
            max_image_edge=args.max_edge,
            max_file_mb=args.max_mb,
            allowed_mime_types_json=json.dumps(
                [m.strip() for m in args.mime.split(",") if m.strip()]
            ),
        )
        session.add(rule)
        session.commit()
        print(f"rule created: #{rule.id}")
    app.close()
    return 0


def cmd_audit(args, config: AppConfig) -> int:
    app = App(config)
    for row in app.audit_rows(limit=args.limit):
        print(
            f"{row['created_at']} | {row['actor']} | {row['action']} | "
            f"{row['target']} | {row['detail']}"
        )
    app.close()
    return 0


def cmd_unknown(args, config: AppConfig) -> int:
    app = App(config)
    rows = app.unknown_rows(limit=args.limit)
    app.close()
    if not rows:
        print("(no unknown_result deliveries)")
        return 0
    _print_table(rows, ["id", "destination", "operation", "attempts", "error_code", "message"])
    return 0


def cmd_resolve_unknown(args, config: AppConfig) -> int:
    app = App(config)
    ok = app.resolve_unknown_delivery(
        args.delivery_id, args.decision, remote_id=args.remote_id
    )
    app.close()
    print("resolved" if ok else "no change (wrong id or status is not unknown_result)")
    return 0 if ok else 1


def cmd_capacity(args, config: AppConfig) -> int:
    app = App(config)
    if args.json:
        rep = app.capacity_report(
            target_destinations=args.destinations,
            target_posts_per_day=args.posts,
        )
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(
            app.capacity_text(
                target_destinations=args.destinations,
                target_posts_per_day=args.posts,
            )
        )
    app.close()
    return 0


def cmd_simulate(args, config: AppConfig) -> int:
    app = App(config)
    try:
        summary = asyncio.run(
            app.simulate_scale(
                accounts=args.accounts,
                destinations=args.destinations,
                messages=args.messages,
                album=args.album,
            )
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        app.close()


def cmd_export_report(args, config: AppConfig) -> int:
    app = App(config)
    try:
        target = app.export_executive_report(Path(args.path))
        print(f"report written: {target}")
        return 0
    finally:
        app.close()


def cmd_links(args, config: AppConfig) -> int:
    app = App(config)
    rows = app.links_overview(limit=args.limit)
    app.close()
    if not rows:
        print("(no cataloged links)")
        return 0
    _print_table(rows, ["id", "url", "status", "joined_by_system"])
    return 0


def cmd_dashboard(args, config: AppConfig) -> int:
    from .dashboard import DashboardServer

    app = App(config)
    app.init_defaults()
    server = DashboardServer(app, host=args.host, port=args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
    return 0


def cmd_bot_menu(args, config: AppConfig) -> int:
    """Push the fresh glass command menu to Telegram (replaces the old list)."""
    app = App(config)
    try:
        bot = app.admin_bot
        if bot is None:
            print("admin bot is not configured (bot_enabled, token and admin_ids required)")
            return 1
        asyncio.run(bot.register_commands(strict=True))
        print("bot command menu replaced:")
        for name, description in bot._COMMANDS:
            print(f"  /{name} — {description}")
        print(f"admin panel url: {bot.panel_url or '(not set)'}")
        return 0
    finally:
        app.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mpp", description="MultiPlatformPublisher")
    parser.add_argument(
        "--version", action="version",
        version=f"MultiPlatformPublisher {__version__} (schema {SCHEMA_VERSION})",
    )
    parser.add_argument("--config", type=Path, default=None, help="path to settings.toml")
    parser.add_argument("--debug", action="store_true", help="show full tracebacks")
    parser.add_argument(
        "--json", action="store_true",
        help="machine-readable JSON output (also available after the subcommand)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def _jsonable(target):
        # SUPPRESS keeps `mpp --json plans list` working: a subparser default
        # would otherwise overwrite the global flag with False.
        target.add_argument(
            "--json", action="store_true", default=argparse.SUPPRESS,
            help="machine-readable JSON output",
        )
        return target

    sub.add_parser("init", help="create config, database and defaults").set_defaults(func=cmd_init)

    demo = sub.add_parser("demo", help="ingest and publish sample messages via mock adapter")
    demo.add_argument("--count", type=int, default=3)
    demo.add_argument("--image", action="store_true", help="attach a generated image")
    demo.add_argument("--album", type=int, default=0,
                      help="attach N images as a media group (album)")
    demo.set_defaults(func=cmd_demo)

    run = sub.add_parser("run", help="start scheduler and admin bot")
    run.add_argument(
        "--confirm-live",
        action="store_true",
        help="explicitly allow REAL sends in this process (required when mock_mode=false)",
    )
    run.set_defaults(func=cmd_run)
    serve = sub.add_parser(
        "serve",
        help="hosted mode: engine + web console + /health in one process",
    )
    serve.add_argument(
        "--confirm-live",
        action="store_true",
        help="explicitly allow REAL sends in this process (required when mock_mode=false)",
    )
    serve.set_defaults(func=cmd_serve)
    _jsonable(sub.add_parser("status", help="show status")).set_defaults(func=cmd_status)

    auto = sub.add_parser(
        "autostart", help="start the bot hidden when Windows starts (this user)"
    )
    auto_sub = auto.add_subparsers(dest="action", required=True)
    auto_enable = _jsonable(auto_sub.add_parser("enable", help="create the login entry"))
    auto_enable.add_argument("--exe", default="", help="app path (default: installed mpp.exe)")
    auto_enable.add_argument(
        "--arguments", default="run --confirm-live",
        help="service arguments (default: run --confirm-live)",
    )
    auto_enable.set_defaults(func=cmd_autostart)
    _jsonable(auto_sub.add_parser("disable", help="remove the login entry")) \
        .set_defaults(func=cmd_autostart)
    _jsonable(auto_sub.add_parser("status", help="show the login entry")) \
        .set_defaults(func=cmd_autostart)

    canary = sub.add_parser(
        "canary-test",
        help="safe live acceptance test on the configured test channel/group",
    )
    canary.add_argument("--channel", default="", help="must equal [canary] channel_id")
    canary.add_argument("--group", default="", help="must equal [canary] group_id")
    canary.add_argument(
        "--confirm-live", action="store_true",
        help="required for real sends; without it only a plan is printed",
    )
    _jsonable(canary).set_defaults(func=cmd_canary_test)

    review = sub.add_parser("review", help="list deliveries needing review")
    review.add_argument("--limit", type=int, default=20)
    review.set_defaults(func=cmd_review)

    approve = sub.add_parser("approve", help="approve a delivery back to the queue")
    approve.add_argument("delivery_id", type=int, nargs="?")
    approve.add_argument("--job", type=int, help="approve every delivery of one job")
    approve.add_argument("--all", action="store_true", help="approve everything awaiting review")
    approve.set_defaults(func=lambda a, c: cmd_decide(a, c, True))

    reject = sub.add_parser("reject", help="reject a delivery")
    reject.add_argument("delivery_id", type=int, nargs="?")
    reject.add_argument("--job", type=int, help="reject every delivery of one job")
    reject.add_argument("--all", action="store_true", help="reject everything awaiting review")
    reject.set_defaults(func=lambda a, c: cmd_decide(a, c, False))

    source = sub.add_parser("add-source", help="add a source you own/administer")
    source.add_argument("--platform", default="telegram")
    source.add_argument("--external-id", required=True)
    source.add_argument("--title", default="")
    source.add_argument("--kind", default="channel", choices=["channel", "group"])
    source.add_argument("--permission", default="auto",
                        choices=["auto", "permitted", "denied", "unknown"])
    source.set_defaults(func=cmd_add_source)

    approve_source = sub.add_parser(
        "approve-source",
        help="approve (or --deny) a source after checking access",
    )
    approve_source.add_argument("source_id", type=int)
    approve_source.add_argument("--deny", action="store_true")
    approve_source.set_defaults(func=cmd_approve_source)

    account = sub.add_parser("add-account", help="add an account you own")
    account.add_argument("--platform", default="telegram")
    account.add_argument("--label", default="")
    account.add_argument("--kind", default="bot", choices=["bot", "user"])
    account.add_argument("--token", default="", help="bot token (stored AES-256-GCM encrypted)")
    account.set_defaults(func=cmd_add_account)

    sub.add_parser("accounts", help="list account metadata and credential presence").set_defaults(
        func=cmd_accounts
    )

    del_bot = sub.add_parser("delete-bot-token", help="remove ONLY a bot token")
    del_bot.add_argument("account_id", type=int)
    del_bot.add_argument("--confirm", action="store_true")
    del_bot.set_defaults(func=cmd_delete_bot_token)

    for name, enabled in (("disable-account", False), ("enable-account", True)):
        acc = sub.add_parser(name, help=f"{'disable' if not enabled else 'enable'} an account")
        acc.add_argument("account_id", type=int)
        acc.set_defaults(func=lambda a, c, _e=enabled: cmd_set_account_enabled(a, c, _e))

    access = sub.add_parser("check-access", help="read-only source/destination access checks")
    access.add_argument("--source", default="")
    access.add_argument("--destination", default="")
    access.add_argument("--account-id", type=int, default=0)
    access.set_defaults(func=cmd_check_access)

    destination = sub.add_parser("add-destination", help="add a destination you administer")
    destination.add_argument("--platform", default="telegram")
    destination.add_argument("--external-id", required=True)
    destination.add_argument("--title", default="")
    destination.add_argument("--kind", default="channel", choices=["channel", "group"])
    destination.add_argument(
        "--account-id", type=int, default=0,
        help="defaults to the single manager bot",
    )
    destination.set_defaults(func=cmd_add_destination)

    imp = sub.add_parser(
        "import-destinations",
        help="read a Telegram Desktop JSON export and add its groups/channels",
    )
    imp.add_argument(
        "--from",
        dest="from_path",
        default="",
        help="path to result.json (default: <root>/result.json)",
    )
    imp.add_argument("--apply", action="store_true", help="actually create the destinations")
    imp.add_argument(
        "--account-id", type=int, default=0,
        help="defaults to the single manager bot",
    )
    imp.set_defaults(func=cmd_import_destinations)

    join = sub.add_parser(
        "join-links",
        help="join chats with a user account (Telethon) and add the manager bot",
    )
    join.add_argument("links", nargs="*", help="t.me links, @usernames or bare usernames")
    join.add_argument(
        "--from", dest="from_path", default="", help="file with one link per line"
    )
    join.add_argument(
        "--from-destinations",
        action="store_true",
        help="ignore links: add the bot to every enabled destination by its stored id",
    )
    join.add_argument("--phone", default="", help="override the configured phone")
    join.add_argument(
        "--no-add-bot",
        action="store_true",
        help="only join; do not add the manager bot to the chat",
    )
    join.add_argument(
        "--account-id",
        type=int,
        default=0,
        help="bot account assigned to the new destinations (default: manager bot)",
    )
    join.add_argument(
        "--bot-account-id",
        type=int,
        default=0,
        help="add THIS bot account (e.g. 3) instead of telegram.bot_username",
    )
    join.add_argument(
        "--bot-username",
        default="",
        help="add this bot username instead of telegram.bot_username",
    )
    join.add_argument(
        "--delay", type=float, default=0.0,
        help="seconds between chats (default 8; never lower it on a fresh account)",
    )
    join.set_defaults(func=cmd_join_links)

    add_bot = sub.add_parser(
        "add-bot-to-groups",
        help="add the configured bot to parked groups with the user account (dry-run)",
    )
    add_bot.add_argument(
        "--codes",
        default="BOT_NOT_MEMBER,PERMISSION_DENIED",
        help="only groups whose parked deliveries carry these codes",
    )
    add_bot.add_argument(
        "--all-destinations",
        action="store_true",
        help="every enabled Telegram destination instead of the parked ones",
    )
    add_bot.add_argument("--apply", action="store_true", help="actually add the bot")
    add_bot.add_argument(
        "--delay", type=float, default=8.0,
        help="seconds between chats (anti-flood; keep it >= 8)",
    )
    add_bot.add_argument("--bot-username", default="", help="override telegram.bot_username")
    add_bot.add_argument("--phone", default="", help="override the configured phone")
    add_bot.set_defaults(func=cmd_add_bot_to_groups)

    switch_user = sub.add_parser(
        "switch-destinations-to-user",
        help="send parked groups through the personal account and requeue them",
    )
    switch_user.add_argument(
        "--codes",
        default="BOT_NOT_MEMBER,PERMISSION_DENIED",
        help="only destinations with these parked error codes",
    )
    switch_user.add_argument("--apply", action="store_true", help="actually change rows")
    switch_user.set_defaults(func=cmd_switch_destinations_to_user)

    invites = sub.add_parser(
        "export-invites",
        help="resolve destinations to real links (t.me/<username> or invite) via the user session",
    )
    invites.add_argument(
        "--out", default="data/invite-links.txt", help="write the usable links here"
    )
    invites.add_argument(
        "--destination", type=int, action="append", default=[],
        help="only these destination ids (repeatable)",
    )
    invites.add_argument("--phone", default="", help="override the configured phone")
    invites.set_defaults(func=cmd_export_invites)

    auth = sub.add_parser(
        "auth",
        help="personal Telegram account session (login / status / logout)",
    )
    auth.add_argument(
        "action", nargs="?", default="status", choices=["login", "status", "logout"],
        help="default: status",
    )
    auth.add_argument("--phone", default="", help="override the configured phone")
    auth.set_defaults(func=cmd_auth)

    prune = sub.add_parser(
        "prune", help="delete old local data conservatively (dry-run by default)"
    )
    prune.add_argument("--apply", action="store_true", help="actually delete (default: dry run)")
    prune.add_argument("--metrics-days", type=int, default=30)
    prune.add_argument("--attempts-days", type=int, default=90)
    prune.add_argument("--updates-days", type=int, default=14)
    prune.add_argument("--updates-keep", type=int, default=1000)
    prune.add_argument("--media-days", type=int, default=90)
    prune.add_argument(
        "--max-deletions", type=int, default=5000,
        help="hard ceiling for one pass (0 = delete nothing)",
    )
    prune.set_defaults(func=cmd_prune)

    stale = sub.add_parser(
        "stop-stale",
        help="stop pending deliveries older than N hours (dry-run by default)",
    )
    stale.add_argument("--older-than-hours", type=float, default=24.0)
    stale.add_argument("--reason", default="stale_cleanup")
    stale.add_argument(
        "--expire",
        action="store_true",
        help="mark them expired (TTL) instead of stopped",
    )
    stale.add_argument("--apply", action="store_true", help="apply the stop (default: dry run)")
    stale.set_defaults(func=cmd_stop_stale)

    unblock = sub.add_parser(
        "unblock-destinations",
        help="re-enable groups the permission guard retired (dry-run by default)",
    )
    unblock.add_argument(
        "--destination", type=int, action="append", default=[],
        help="only these destination ids (repeatable)",
    )
    unblock.add_argument("--list", action="store_true", help="only show the retired groups")
    unblock.add_argument("--apply", action="store_true", help="actually re-enable them")
    unblock.set_defaults(func=cmd_unblock_destinations)

    recheck = sub.add_parser(
        "recheck-review",
        help="re-check parked membership/permission deliveries (dry-run by default)",
    )
    recheck.add_argument("--apply", action="store_true", help="requeue what is now permitted")
    recheck.add_argument(
        "--dry-run", action="store_true",
        help="report only; never requeue or archive (wins over --apply)",
    )
    recheck.add_argument(
        "--max-age-hours", type=float, default=24.0,
        help="archive review rows older than this instead of requeueing them",
    )
    recheck.add_argument(
        "--retry-cap", type=int, default=3,
        help="archive a denied row after this many rechecks (0 = unlimited)",
    )
    recheck.add_argument("--limit", type=int, default=500)
    recheck.set_defaults(func=cmd_recheck_review)

    export_list = sub.add_parser(
        "list-export", help="list every chat in a Telegram Desktop JSON export"
    )
    export_list.add_argument(
        "--from",
        dest="from_path",
        default="",
        help="path to result.json (default: <root>/result.json)",
    )
    export_list.set_defaults(func=cmd_list_export)

    dests = sub.add_parser("destinations", help="list destinations")
    dests.add_argument(
        "--links", action="store_true", help="add a t.me/c link for each Telegram chat"
    )
    dests.set_defaults(func=cmd_destinations)

    assign = sub.add_parser(
        "assign-destination", help="publish a destination with a specific bot account"
    )
    assign.add_argument("destination_id", type=int)
    assign.add_argument("--account-id", type=int, required=True)
    assign.set_defaults(func=cmd_assign_destination)

    spread = sub.add_parser(
        "spread-accounts",
        help="round-robin Telegram destinations over every enabled bot account",
    )
    spread.add_argument("--apply", action="store_true", help="save the assignment")
    spread.set_defaults(func=cmd_spread_accounts)

    sync_access = sub.add_parser(
        "sync-access",
        help="live-check destinations and queue a job only for the chats the bot is in",
    )
    sync_access.add_argument("--job", type=int, help="requeue this job's permitted deliveries")
    sync_access.add_argument(
        "--account-id", type=int, default=0,
        help="bot account to check (default: the manager bot)",
    )
    sync_access.add_argument(
        "--out", default="data/access-report.txt",
        help="write the per-group verdicts here",
    )
    sync_access.set_defaults(func=cmd_sync_access)

    enable = sub.add_parser("enable-destination", help="enable a destination")
    enable.add_argument("destination_id", type=int)
    enable.set_defaults(func=lambda a, c: cmd_toggle_destination(a, c, True))

    disable = sub.add_parser("disable-destination", help="disable a destination")
    disable.add_argument("destination_id", type=int)
    disable.set_defaults(func=lambda a, c: cmd_toggle_destination(a, c, False))

    sub.add_parser("sources", help="list sources").set_defaults(func=cmd_sources)

    backup = sub.add_parser("backup", help="create an encrypted backup")
    backup.add_argument("--kind", default="manual")
    backup.set_defaults(func=cmd_backup)

    sub.add_parser(
        "key-status", help="show DPAPI key source and fingerprint (no secret)"
    ).set_defaults(func=cmd_key_status)
    key_export = sub.add_parser(
        "key-export", help="write a passphrase-encrypted escrow copy of the master key"
    )
    key_export.add_argument("path")
    key_export.set_defaults(func=cmd_key_export)
    key_import = sub.add_parser(
        "key-import", help="restore an escrowed master key after verifying the DB"
    )
    key_import.add_argument("path")
    key_import.add_argument("--confirm", action="store_true")
    key_import.set_defaults(func=cmd_key_import)

    restore = sub.add_parser("restore", help="restore a backup (boots in GLOBAL_STOP)")
    restore.add_argument("path")
    restore.set_defaults(func=cmd_restore)

    proxy = sub.add_parser(
        "proxy", help="local tunnel client (Xray / sing-box / MTProto) management"
    )
    proxy_sub = proxy.add_subparsers(dest="proxy_command", required=True)
    proxy_import = proxy_sub.add_parser(
        "import", help="detect and store the owner's tunnel configuration (never printed)"
    )
    proxy_import.add_argument(
        "source", nargs="?", default="",
        help="path to the configuration file (recommended) or the share link",
    )
    proxy_import.add_argument(
        "--type", default="", choices=["", *list(_TUNNEL_KINDS)],
        help="force the configuration type instead of detecting it",
    )
    proxy_import.add_argument(
        "--clear", action="store_true", help="remove the imported tunnel files"
    )
    proxy_import.set_defaults(func=cmd_proxy_import)
    proxy_sub.add_parser(
        "start", help="start the local core (tools/xray/xray.exe or tools/sing-box/sing-box.exe)"
    ).set_defaults(func=cmd_proxy_start)
    proxy_sub.add_parser("stop", help="stop the core started by this project").set_defaults(
        func=cmd_proxy_stop
    )
    proxy_sub.add_parser("status", help="listener / core / last test (no secrets)").set_defaults(
        func=cmd_proxy_status
    )
    proxy_sub.add_parser(
        "test", help="read-only getMe through the tunnel (Bot API and user session)"
    ).set_defaults(func=cmd_proxy_test)

    set_proxy = sub.add_parser(
        "set-proxy", help="set the local tunnel listener in settings.toml"
    )
    set_proxy.add_argument(
        "url", nargs="?", default="",
        help="socks5://127.0.0.1:10808 or http://127.0.0.1:10809",
    )
    set_proxy.add_argument(
        "--off", action="store_true", help="disable the proxy (direct connection)"
    )
    set_proxy.add_argument(
        "--file", default="", help="settings file (default: config/settings.toml)"
    )
    set_proxy.set_defaults(func=cmd_set_proxy)

    sub.add_parser("doctor", help="environment diagnostics").set_defaults(func=cmd_doctor)
    gui = sub.add_parser(
        "gui",
        help="open the desktop command center (Edge/Chrome app window)",
    )
    gui.add_argument(
        "--classic",
        action="store_true",
        help="open the classic Tkinter control room instead",
    )
    gui.add_argument(
        "--port",
        type=int,
        default=0,
        help="loopback port for the command center (0 = pick a free one)",
    )
    gui.set_defaults(func=cmd_gui)
    sub.add_parser(
        "studio", help="open the standalone MPP Studio desktop app (PySide6)"
    ).set_defaults(func=cmd_studio)
    contact = sub.add_parser("add-contact", help="manually add a contact (no scraping)")
    contact.add_argument("--name", required=True)
    contact.add_argument("--phone", required=True)
    contact.add_argument("--tags", default="")
    contact.add_argument("--dnt", action="store_true", help="do-not-contact flag")
    contact.add_argument("--notes", default="")
    contact.set_defaults(func=cmd_add_contact)

    contacts = sub.add_parser("contacts", help="list manual contacts")
    contacts.add_argument("--limit", type=int, default=100)
    contacts.set_defaults(func=cmd_contacts)

    export = sub.add_parser("export-contacts", help="export contacts (formula-injection safe)")
    export.add_argument("path")
    export.add_argument("--format", choices=["csv", "xlsx"], default="csv")
    export.add_argument("--limit", type=int, default=10000)
    export.add_argument("--exclude-dnt", action="store_true", help="omit DNT=yes contacts")
    export.set_defaults(func=cmd_export_contacts)

    metrics = sub.add_parser("metrics", help="show local metrics and alerts")
    metrics.add_argument("--hours", type=float, default=24)
    metrics.set_defaults(func=cmd_metrics)

    gaps = sub.add_parser("gaps", help="list open source gaps")
    gaps.add_argument("--limit", type=int, default=50)
    gaps.set_defaults(func=cmd_gaps)

    dry = sub.add_parser("dry-run", help="preview routing/formatter or pending forwards (no network)")
    dry.add_argument("message_id", type=int, nargs="?")
    dry.add_argument("--pending", action="store_true")
    dry.add_argument("--limit", type=int, default=10)
    dry.set_defaults(func=cmd_dry_run)

    arm = sub.add_parser("arm", help="approve (or --disarm) the first real forward")
    arm.add_argument("--disarm", action="store_true")
    arm.set_defaults(func=cmd_arm)

    sub.add_parser("rules", help="list formatter rules").set_defaults(func=cmd_rules)

    rule = sub.add_parser("add-rule", help="add a formatter rule")
    rule.add_argument("--destination-id", type=int, default=None)
    rule.add_argument("--platform", default="*")
    rule.add_argument("--max-caption", type=int, default=4096)
    rule.add_argument("--max-edge", type=int, default=10000)
    rule.add_argument("--max-mb", type=int, default=20)
    rule.add_argument("--mime", default="")
    rule.set_defaults(func=cmd_add_rule)

    audit = sub.add_parser("audit", help="show recent audit log")
    audit.add_argument("--limit", type=int, default=50)
    audit.set_defaults(func=cmd_audit)

    dash = sub.add_parser("dashboard", help="local dashboard (127.0.0.1 only)")
    dash.add_argument("--host", default="127.0.0.1")
    dash.add_argument("--port", type=int, default=8765)
    dash.set_defaults(func=cmd_dashboard)

    botmenu = sub.add_parser(
        "bot-menu", help="replace the Telegram slash-command menu"
    )
    botmenu.set_defaults(func=cmd_bot_menu)

    unknown = sub.add_parser("unknown", help="list deliveries in unknown_result")
    unknown.add_argument("--limit", type=int, default=50)
    unknown.set_defaults(func=cmd_unknown)

    res_unk = sub.add_parser(
        "resolve-unknown",
        help="explicitly resolve an unknown_result delivery (manager only)",
    )
    res_unk.add_argument("delivery_id", type=int)
    res_unk.add_argument(
        "--decision",
        required=True,
        choices=["confirmed_sent", "confirmed_not_sent", "stop"],
    )
    res_unk.add_argument("--remote-id", default="")
    res_unk.set_defaults(func=cmd_resolve_unknown)

    cap = sub.add_parser("capacity", help="analyze daily window capacity and mapping bottlenecks")
    cap.add_argument("--destinations", type=int, default=None)
    cap.add_argument("--posts", type=int, default=15)
    cap.add_argument("--json", action="store_true")
    cap.set_defaults(func=cmd_capacity)

    sim = sub.add_parser("simulate", help="run high-scale mock topology simulation (e.g. 300 dests)")
    sim.add_argument("--accounts", type=int, default=4)
    sim.add_argument("--destinations", type=int, default=300)
    sim.add_argument("--messages", type=int, default=15)
    sim.add_argument("--album", type=int, default=0)
    sim.set_defaults(func=cmd_simulate)

    rep = sub.add_parser("export-report", help="write offline Persian HTML executive report")
    rep.add_argument("path")
    rep.set_defaults(func=cmd_export_report)

    lnk = sub.add_parser("links", help="list cataloged Telegram links")
    lnk.add_argument("--limit", type=int, default=50)
    lnk.set_defaults(func=cmd_links)

    sub.add_parser("customers", help="list customer accounts and credits").set_defaults(
        func=cmd_customers
    )
    new_customer = sub.add_parser("add-customer", help="create a customer credit account")
    new_customer.add_argument("--code", required=True)
    new_customer.add_argument("--name", default="")
    new_customer.add_argument("--credits", type=int, default=0)
    new_customer.add_argument("--quota", type=int, default=0)
    new_customer.add_argument("--period-days", type=int, default=30)
    new_customer.add_argument("--plan", default="", help="plan code (sets the group limit)")
    new_customer.add_argument(
        "--daily-limit", type=int, default=0, help="messages per day; 0 = unlimited"
    )
    new_customer.add_argument("--note", default="")
    new_customer.set_defaults(func=cmd_add_customer)

    plans_group = sub.add_parser(
        "plans", help="list subscription plans and their group limits"
    )
    plans_group.set_defaults(func=cmd_plans)
    plans_sub = plans_group.add_subparsers(dest="plans_command")
    _jsonable(plans_sub.add_parser("list", help="same listing with --json")).set_defaults(
        func=_guarded(cli_console.cmd_plans_list)
    )
    plans_save = _jsonable(plans_sub.add_parser("save", help="create or update a plan"))
    plans_save.add_argument("code")
    plans_save.add_argument("--name", default=None)
    plans_save.add_argument("--groups", type=int, default=None, help="0 = unlimited")
    plans_save.add_argument("--active", action="store_true", default=False)
    plans_save.add_argument("--inactive", action="store_true", default=False)
    plans_save.add_argument("--note", default=None)
    plans_save.set_defaults(func=_guarded(cli_console.cmd_plans_save))
    plans_delete = _jsonable(plans_sub.add_parser("delete", help="remove an unused plan"))
    plans_delete.add_argument("code")
    plans_delete.add_argument("--confirm", action="store_true")
    plans_delete.set_defaults(func=_guarded(cli_console.cmd_plans_delete))
    save_plan = sub.add_parser(
        "save-plan", help="create or update a plan (its destination-group limit)"
    )
    save_plan.add_argument("code")
    save_plan.add_argument("--name", default=None)
    save_plan.add_argument("--groups", type=int, default=None, help="0 = unlimited")
    save_plan.add_argument("--active", action="store_true", default=False)
    save_plan.add_argument("--inactive", action="store_true", default=False)
    save_plan.add_argument("--note", default=None)
    save_plan.set_defaults(func=cmd_save_plan)

    pay_cfg = sub.add_parser(
        "payment-settings", help="card-to-card details shown by the customer bot"
    )
    pay_cfg.add_argument("--card", default="", help="card number (Persian digits ok)")
    pay_cfg.add_argument("--owner", default="", help="account holder name")
    pay_cfg.add_argument("--instructions", default="", help="extra text for the payer")
    pay_cfg.add_argument("--show", action="store_true", help="only print the current values")
    pay_cfg.set_defaults(func=cmd_payment_settings)

    pay_list = sub.add_parser(
        "payment-receipts", help="list card-to-card receipts"
    )
    pay_list.add_argument("--limit", type=int, default=20)
    pay_list.add_argument(
        "--all", dest="pending", action="store_false", help="include decided receipts"
    )
    pay_list.set_defaults(func=cmd_payment_receipts, pending=True)

    set_plan = sub.add_parser("set-plan", help="move a customer to a plan")
    set_plan.add_argument("customer", help="customer code or id")
    set_plan.add_argument("--plan", required=True)
    set_plan.set_defaults(func=cmd_set_plan)

    daily = sub.add_parser(
        "set-daily-quota", help="set a customer's independent daily message quota"
    )
    daily.add_argument("customer", help="customer code or id")
    daily.add_argument("--limit", type=int, default=0, help="0 = no daily limit")
    daily.add_argument("--reset", action="store_true", help="start today's counter at zero")
    daily.set_defaults(func=cmd_set_daily_quota)

    pick = sub.add_parser(
        "select-groups", help="set a customer's groups (random subset when over the limit)"
    )
    pick.add_argument("customer", help="customer code or id")
    pick.add_argument("--groups", required=True, help="comma-separated destination ids")
    pick.set_defaults(func=cmd_select_groups)

    credit = sub.add_parser("add-credit", help="top up (or adjust) customer credits")
    credit.add_argument("customer", help="customer code or id")
    credit.add_argument("--amount", type=int, required=True)
    credit.add_argument("--note", default="")
    credit.set_defaults(func=cmd_add_credit)

    quota = sub.add_parser("set-quota", help="set the per-period usage quota")
    quota.add_argument("customer", help="customer code or id")
    quota.add_argument("--quota", type=int, required=True, help="0 = unlimited")
    quota.set_defaults(func=cmd_set_quota)

    cust_status = sub.add_parser("customer-status", help="activate or suspend a customer")
    cust_status.add_argument("customer", help="customer code or id")
    group = cust_status.add_mutually_exclusive_group(required=True)
    group.add_argument("--suspend", action="store_true")
    group.add_argument("--activate", action="store_true")
    cust_status.set_defaults(func=lambda a, c: cmd_customer_status(a, c, a.activate))

    link_customer = sub.add_parser(
        "link-customer", help="assign a destination group to a customer (or clear it)"
    )
    link_customer.add_argument("--destination-id", type=int, required=True)
    link_customer.add_argument("--customer", default="", help="code or id; empty clears")
    link_customer.set_defaults(func=cmd_link_customer)

    sub.add_parser("group-health", help="destination health report").set_defaults(
        func=cmd_group_health
    )

    errs = sub.add_parser("errors", help="persistent error report by destination")
    errs.add_argument("--limit", type=int, default=100)
    errs.add_argument(
        "--class", dest="error_class", default=None,
        choices=["temporary", "permanent", "ambiguous"],
    )
    errs.set_defaults(func=cmd_errors)

    sub.add_parser("pause", help="pause forwarding only (queue is kept)").set_defaults(
        func=cmd_pause
    )
    sub.add_parser("resume", help="resume forwarding").set_defaults(func=cmd_resume)

    _register_console_commands(sub, _jsonable)
    return parser


def _register_console_commands(sub, _jsonable) -> None:
    """Owner operations console: bots, credentials, tunnels, sessions, quota,
    moderation, helpers and repetition chains. All of them support --json and
    return 2 for invalid input through ``mpp.console.guarded``."""

    # ------------------------------------------------------------------ bots
    bots = sub.add_parser("bots", help="Telegram bot accounts (tokens stay encrypted)")
    bots_sub = bots.add_subparsers(dest="bots_command", required=True)
    _jsonable(bots_sub.add_parser("list", help="list bot accounts")) \
        .set_defaults(func=_guarded(cli_console.cmd_bots_list))
    bots_add = _jsonable(bots_sub.add_parser("add", help="add a bot by token"))
    bots_add.add_argument("--name", required=True)
    bots_add.add_argument("--token-file", default="", help="file containing the token (recommended)")
    bots_add.add_argument("--token", default="", help="token as an argument (ends up in shell history)")
    bots_add.add_argument("--no-verify", action="store_true",
                          help="store without a live getMe check")
    bots_add.set_defaults(func=_guarded(cli_console.cmd_bots_add))
    bots_verify = _jsonable(bots_sub.add_parser("verify", help="live getMe check"))
    bots_verify.add_argument("account_id", type=int)
    bots_verify.set_defaults(func=_guarded(cli_console.cmd_bots_verify))
    for name, enabled in (("enable", True), ("disable", False)):
        toggle = _jsonable(bots_sub.add_parser(name, help=f"{name} this bot"))
        toggle.add_argument("account_id", type=int)
        toggle.set_defaults(
            func=_guarded(lambda a, c, _e=enabled: cli_console.cmd_bots_toggle(a, c, _e))
        )
    bots_remove = _jsonable(bots_sub.add_parser("remove", help="remove a bot account"))
    bots_remove.add_argument("account_id", type=int)
    bots_remove.add_argument("--confirm", action="store_true")
    bots_remove.set_defaults(func=_guarded(cli_console.cmd_bots_remove))

    # ------------------------------------------------------------ onboarding
    onboarding = sub.add_parser(
        "onboarding",
        help="subscriber onboarding: two dedicated bots, mandatory channel, consent",
    )
    onb_sub = onboarding.add_subparsers(dest="onboarding_command", required=True)
    _jsonable(onb_sub.add_parser("status", help="onboarding state of every subscriber")).set_defaults(
        func=_guarded(cli_console.cmd_onboarding_status)
    )
    onb_policy = _jsonable(onb_sub.add_parser("policy", help="set the mandatory channel policy"))
    onb_policy.add_argument("--channel", required=True, help="@username or -100… channel id")
    onb_policy.add_argument("--verifier", type=int, required=True, help="verifier bot account id")
    onb_policy.add_argument("--enable", action="store_true", help="enforce the channel")
    onb_policy.add_argument("--disable", action="store_true", help="do not enforce the channel")
    onb_policy.set_defaults(func=_guarded(cli_console.cmd_onboarding_policy))
    onb_identify = _jsonable(
        onb_sub.add_parser("identify", help="store the subscriber's numeric Telegram id")
    )
    onb_identify.add_argument("--customer", required=True, help="customer code or id")
    onb_identify.add_argument("--telegram-id", required=True)
    onb_identify.add_argument("--username", default="")
    onb_identify.set_defaults(func=_guarded(cli_console.cmd_onboarding_identify))
    onb_consent = _jsonable(
        onb_sub.add_parser("consent", help="record the explicit bot-connection consent")
    )
    onb_consent.add_argument("--customer", required=True)
    onb_consent.set_defaults(func=_guarded(cli_console.cmd_onboarding_consent))
    onb_bot_add = _jsonable(
        onb_sub.add_parser("bot-add", help="verify a dedicated bot with getMe and attach it")
    )
    onb_bot_add.add_argument("--customer", required=True)
    onb_bot_add.add_argument("--slot", type=int, choices=(1, 2), required=True)
    onb_bot_add.add_argument("--token-file", default="", help="file containing the bot token")
    onb_bot_add.add_argument("--token", default="", help="bot token (hidden prompt when omitted)")
    onb_bot_add.set_defaults(func=_guarded(cli_console.cmd_onboarding_bot_add))
    onb_bot_revoke = _jsonable(
        onb_sub.add_parser("bot-revoke", help="detach a dedicated bot from the subscriber")
    )
    onb_bot_revoke.add_argument("--customer", required=True)
    onb_bot_revoke.add_argument("--slot", type=int, choices=(1, 2), required=True)
    onb_bot_revoke.set_defaults(func=_guarded(cli_console.cmd_onboarding_bot_revoke))
    onb_bot_reverify = _jsonable(
        onb_sub.add_parser("bot-reverify", help="re-check a stored bot token with getMe")
    )
    onb_bot_reverify.add_argument("--customer", required=True)
    onb_bot_reverify.add_argument("--slot", type=int, choices=(1, 2), required=True)
    onb_bot_reverify.set_defaults(func=_guarded(cli_console.cmd_onboarding_bot_reverify))
    onb_channel = _jsonable(
        onb_sub.add_parser("channel", help="check channel membership with getChatMember")
    )
    onb_channel.add_argument("--customer", required=True)
    onb_channel.set_defaults(func=_guarded(cli_console.cmd_onboarding_channel))
    onb_dest = _jsonable(
        onb_sub.add_parser(
            "destination",
            help="check a bot's real access in the destination chat (getChat/getChatMember)",
        )
    )
    onb_dest.add_argument("--customer", required=True)
    onb_dest.add_argument("--slot", type=int, choices=(1, 2), required=True)
    onb_dest.add_argument("--chat", required=True, help="@username or -100… destination")
    onb_dest.set_defaults(func=_guarded(cli_console.cmd_onboarding_destination))
    _jsonable(
        onb_sub.add_parser("verify-all", help="re-verify every active subscriber")
    ).set_defaults(func=_guarded(cli_console.cmd_onboarding_verify_all))

    # ----------------------------------------------------------- credentials
    credentials = sub.add_parser(
        "credentials", help="Telegram API ID/Hash pairs (hash encrypted, never printed)"
    )
    cred_sub = credentials.add_subparsers(dest="credentials_command", required=True)
    _jsonable(cred_sub.add_parser("list", help="list pairs (hash masked)")).set_defaults(
        func=_guarded(cli_console.cmd_credentials_list)
    )
    cred_add = _jsonable(cred_sub.add_parser("add", help="add an API ID/Hash pair"))
    cred_add.add_argument("--label", required=True)
    cred_add.add_argument("--api-id", type=int, required=True)
    cred_add.add_argument("--hash-file", default="", help="file containing api_hash (recommended)")
    cred_add.add_argument("--api-hash", default="", help="api_hash (hidden prompt when omitted)")
    cred_add.set_defaults(func=_guarded(cli_console.cmd_credentials_add))
    cred_update = _jsonable(cred_sub.add_parser("update", help="update a pair"))
    cred_update.add_argument("credential_id", type=int)
    cred_update.add_argument("--label", default=None)
    cred_update.add_argument("--api-id", type=int, default=None)
    cred_update.add_argument("--hash-file", default="")
    cred_update.add_argument("--api-hash", default="")
    cred_state = cred_update.add_mutually_exclusive_group()
    cred_state.add_argument("--enable", action="store_true")
    cred_state.add_argument("--disable", action="store_true")
    cred_update.set_defaults(func=_guarded(cli_console.cmd_credentials_update))
    cred_remove = _jsonable(cred_sub.add_parser("remove", help="delete an unused pair"))
    cred_remove.add_argument("credential_id", type=int)
    cred_remove.add_argument("--confirm", action="store_true")
    cred_remove.set_defaults(func=_guarded(cli_console.cmd_credentials_remove))

    # --------------------------------------------------------------- tunnels
    tunnels = sub.add_parser("tunnels", help="saved tunnel profiles (VLESS/VMess/Trojan)")
    tun_sub = tunnels.add_subparsers(dest="tunnels_command", required=True)
    _jsonable(tun_sub.add_parser("list", help="list profiles (URIs never shown)")).set_defaults(
        func=_guarded(cli_console.cmd_tunnels_list)
    )
    tun_add = _jsonable(tun_sub.add_parser("add", help="save a share link as a profile"))
    tun_add.add_argument("--name", default="")
    tun_add.add_argument("--uri-file", default="", help="file containing the URI (recommended)")
    tun_add.add_argument("--uri", default="", help="the URI itself (hidden prompt when omitted)")
    tun_add.add_argument("--no-auto-connect", action="store_true")
    tun_add.add_argument("--no-activate", action="store_true")
    tun_add.set_defaults(func=_guarded(cli_console.cmd_tunnels_add))
    tun_select = _jsonable(tun_sub.add_parser("select", help="make a profile active"))
    tun_select.add_argument("profile_id", type=int)
    tun_select.set_defaults(func=_guarded(cli_console.cmd_tunnels_select))
    tun_remove = _jsonable(tun_sub.add_parser("remove", help="delete a profile"))
    tun_remove.add_argument("profile_id", type=int)
    tun_remove.add_argument("--confirm", action="store_true")
    tun_remove.set_defaults(func=_guarded(cli_console.cmd_tunnels_remove))
    _jsonable(tun_sub.add_parser("connect", help="import and start the active profile")) \
        .set_defaults(func=_guarded(cli_console.cmd_tunnels_connect))
    _jsonable(tun_sub.add_parser("disconnect", help="stop the core this project started")) \
        .set_defaults(func=_guarded(cli_console.cmd_tunnels_disconnect))
    _jsonable(tun_sub.add_parser("test", help="read-only Telegram check through the tunnel")) \
        .set_defaults(func=_guarded(cli_console.cmd_tunnels_test))
    _jsonable(tun_sub.add_parser("status", help="listener/core/import state")) \
        .set_defaults(func=_guarded(cli_console.cmd_tunnels_status))

    # -------------------------------------------------------------- sessions
    sessions = sub.add_parser(
        "sessions", help="multi-session Telethon accounts (one .session file each)"
    )
    ses_sub = sessions.add_subparsers(dest="sessions_command", required=True)
    _jsonable(ses_sub.add_parser("list", help="registered sessions and their files")) \
        .set_defaults(func=_guarded(cli_console.cmd_sessions_list))
    _jsonable(ses_sub.add_parser("health", help="persisted health of every session")) \
        .set_defaults(func=_guarded(cli_console.cmd_sessions_health))
    ses_register = _jsonable(ses_sub.add_parser("register", help="register a personal session"))
    ses_register.add_argument("--label", required=True)
    ses_register.add_argument("--credential-id", type=int, required=True)
    ses_register.add_argument("--tunnel-profile-id", type=int, default=None)
    ses_register.add_argument("--phone", default="", help="stored masked only")
    ses_register.set_defaults(func=_guarded(cli_console.cmd_sessions_register))
    ses_status = _jsonable(ses_sub.add_parser("status", help="live check (or list when no id)"))
    ses_status.add_argument("account_id", type=int, nargs="?", default=None)
    ses_status.set_defaults(func=_guarded(cli_console.cmd_sessions_status))
    ses_login = _jsonable(ses_sub.add_parser("login", help="interactive login for one session"))
    ses_login.add_argument("account_id", type=int)
    ses_login.add_argument("--phone", default="")
    ses_login.set_defaults(func=_guarded(cli_console.cmd_sessions_login))
    ses_logout = _jsonable(ses_sub.add_parser("logout", help="revoke and delete the session file"))
    ses_logout.add_argument("account_id", type=int)
    ses_logout.add_argument("--keep-server", action="store_true",
                            help="only delete locally; do not revoke on Telegram")
    ses_logout.add_argument("--confirm", action="store_true")
    ses_logout.set_defaults(func=_guarded(cli_console.cmd_sessions_logout))
    ses_cred = _jsonable(ses_sub.add_parser("attach-credential", help="choose the API pair"))
    ses_cred.add_argument("account_id", type=int)
    ses_cred.add_argument("--credential-id", type=int, required=True)
    ses_cred.set_defaults(func=_guarded(cli_console.cmd_sessions_attach_credential))
    ses_tunnel = _jsonable(ses_sub.add_parser("attach-tunnel", help="choose the tunnel profile"))
    ses_tunnel.add_argument("account_id", type=int)
    ses_tunnel.add_argument("--tunnel-profile-id", type=int, default=None)
    ses_tunnel.add_argument("--clear", action="store_true", help="use the global proxy again")
    ses_tunnel.set_defaults(func=_guarded(cli_console.cmd_sessions_attach_tunnel))
    for name, enabled in (("enable", True), ("disable", False)):
        toggle = _jsonable(ses_sub.add_parser(name, help=f"{name} this session"))
        toggle.add_argument("account_id", type=int)
        toggle.set_defaults(
            func=_guarded(lambda a, c, _e=enabled: cli_console.cmd_sessions_toggle(a, c, _e))
        )

    # ----------------------------------------------------------------- quota
    quota = sub.add_parser("quota", help="credits, period quota and daily quota")
    quota_sub = quota.add_subparsers(dest="quota_command", required=True)
    q_show = _jsonable(quota_sub.add_parser("show", help="show one customer's quotas"))
    q_show.add_argument("customer", help="customer code or id")
    q_show.set_defaults(func=_guarded(cli_console.cmd_quota_show))
    q_daily = _jsonable(quota_sub.add_parser("set-daily", help="set the daily message quota"))
    q_daily.add_argument("customer", help="customer code or id")
    q_daily.add_argument("--limit", type=int, required=True, help="0 = unlimited")
    q_daily.add_argument("--reset", action="store_true", help="also reset today's counter")
    q_daily.set_defaults(func=_guarded(cli_console.cmd_quota_set_daily))
    q_period = _jsonable(quota_sub.add_parser("set-period", help="set the period quota"))
    q_period.add_argument("customer", help="customer code or id")
    q_period.add_argument("--limit", type=int, required=True, help="0 = unlimited")
    q_period.set_defaults(func=_guarded(cli_console.cmd_quota_set_period))
    q_reset = _jsonable(quota_sub.add_parser("reset-daily", help="reset today's counter"))
    q_reset.add_argument("customer", help="customer code or id")
    q_reset.set_defaults(func=_guarded(cli_console.cmd_quota_reset_daily))

    # ------------------------------------------------------------ moderation
    moderation = sub.add_parser("moderation", help="content policy rules and events")
    mod_sub = moderation.add_subparsers(dest="moderation_command", required=True)
    _jsonable(mod_sub.add_parser("rules", help="list policy rules")) \
        .set_defaults(func=_guarded(cli_console.cmd_moderation_rules))
    mod_add = _jsonable(mod_sub.add_parser("add-rule", help="add a policy rule"))
    mod_add.add_argument("--name", required=True)
    mod_add.add_argument("--pattern", default="")
    mod_add.add_argument("--pattern-file", default="")
    mod_add.add_argument("--type", default="keyword",
                         choices=["keyword", "regex", "media_name", "media_mime"])
    mod_add.add_argument("--category", default="prohibited")
    mod_add.add_argument("--severity", default="high",
                         choices=["low", "medium", "high"])
    mod_add.add_argument("--action", default="block", choices=["block", "hold_for_review"])
    mod_add.set_defaults(func=_guarded(cli_console.cmd_moderation_add_rule))
    for name, enabled in (("enable-rule", True), ("disable-rule", False)):
        toggle = _jsonable(mod_sub.add_parser(name, help=f"{name} a policy rule"))
        toggle.add_argument("rule_id", type=int)
        toggle.set_defaults(
            func=_guarded(lambda a, c, _e=enabled: cli_console.cmd_moderation_toggle(a, c, _e))
        )
    mod_inspect = _jsonable(mod_sub.add_parser("inspect", help="classify a message offline"))
    mod_inspect.add_argument("--text", default="")
    mod_inspect.add_argument("--file", default="")
    mod_inspect.add_argument("--media", default="", help="comma-separated media file paths")
    mod_inspect.set_defaults(func=_guarded(cli_console.cmd_moderation_inspect))
    mod_events = _jsonable(mod_sub.add_parser("events", help="recent moderation events"))
    mod_events.add_argument("--limit", type=int, default=50)
    mod_events.add_argument("--unreviewed", action="store_true")
    mod_events.set_defaults(func=_guarded(cli_console.cmd_moderation_events))
    mod_review = _jsonable(mod_sub.add_parser("review", help="mark an event reviewed"))
    mod_review.add_argument("event_id", type=int)
    mod_review.set_defaults(func=_guarded(cli_console.cmd_moderation_review))

    # --------------------------------------------------------------- helpers
    helpers = sub.add_parser("helpers", help="HELP-2026 helper queue")
    helper_sub = helpers.add_subparsers(dest="helpers_command", required=True)
    _jsonable(helper_sub.add_parser("list", help="list helpers")) \
        .set_defaults(func=_guarded(cli_console.cmd_helpers_list))
    helper_register = _jsonable(helper_sub.add_parser("register", help="register a helper"))
    helper_register.add_argument("--telegram-id", required=True)
    helper_register.add_argument("--username", default="")
    helper_register.add_argument("--name", default="")
    helper_register.set_defaults(func=_guarded(cli_console.cmd_helpers_register))
    helper_assign = _jsonable(helper_sub.add_parser("assign", help="assign a task batch"))
    helper_assign.add_argument("helper_id", type=int)
    helper_assign.add_argument("--size", type=int, default=5)
    helper_assign.set_defaults(func=_guarded(cli_console.cmd_helpers_assign))
    helper_tasks = _jsonable(helper_sub.add_parser("tasks", help="list helper tasks"))
    helper_tasks.add_argument("--helper", type=int, default=None)
    helper_tasks.add_argument("--status", default=None)
    helper_tasks.add_argument("--limit", type=int, default=100)
    helper_tasks.set_defaults(func=_guarded(cli_console.cmd_helpers_tasks))
    helper_status = _jsonable(helper_sub.add_parser("set-task", help="move a task's status"))
    helper_status.add_argument("task_id", type=int)
    helper_status.add_argument("status")
    helper_status.add_argument("--error", default="")
    helper_status.set_defaults(func=_guarded(cli_console.cmd_helpers_set_task))
    helper_verify = _jsonable(helper_sub.add_parser("verify", help="verify the bot really joined"))
    helper_verify.add_argument("task_id", type=int)
    helper_verify.set_defaults(func=_guarded(cli_console.cmd_helpers_verify))
    helper_import = _jsonable(
        helper_sub.add_parser("import", help="import groups into the HELP-2026 pool")
    )
    helper_import.add_argument("--file", default="", help="UTF-8 text file, one group per line")
    helper_import.add_argument("--text", default="", help="inline list (short lists only)")
    helper_import.add_argument("--account", type=int, default=None,
                               help="account that will send to these groups")
    helper_import.set_defaults(func=_guarded(cli_console.cmd_helpers_import))

    # ------------------------------------------------------------ repetition
    chains = sub.add_parser("chains", help="per-customer repetition chains")
    chain_sub = chains.add_subparsers(dest="chains_command", required=True)
    chain_list = _jsonable(chain_sub.add_parser("list", help="list chains"))
    chain_list.add_argument("--customer", default="", help="code or id")
    chain_list.set_defaults(func=_guarded(cli_console.cmd_chains_list))
    chain_create = _jsonable(chain_sub.add_parser("create", help="create a chain"))
    chain_create.add_argument("--customer", required=True, help="code or id")
    chain_create.add_argument("--name", default="")
    chain_create.add_argument("--interval", type=int, default=15, help="minutes")
    chain_create.add_argument("--max", type=int, default=None, help="max repetitions")
    chain_create.set_defaults(func=_guarded(cli_console.cmd_chains_create))
    chain_messages = _jsonable(chain_sub.add_parser("messages", help="list a chain's messages"))
    chain_messages.add_argument("chain_id", type=int)
    chain_messages.set_defaults(func=_guarded(cli_console.cmd_chains_messages))
    chain_add = _jsonable(chain_sub.add_parser("add-message", help="add a message to a chain"))
    chain_add.add_argument("chain_id", type=int)
    chain_add.add_argument("--text", default="")
    chain_add.add_argument("--file", default="")
    chain_add.add_argument("--media", default="")
    chain_add.add_argument("--media-type", default="")
    chain_add.set_defaults(func=_guarded(cli_console.cmd_chains_add_message))
    for name, enabled in (("enable", True), ("disable", False)):
        toggle = _jsonable(chain_sub.add_parser(name, help=f"{name} a chain"))
        toggle.add_argument("chain_id", type=int)
        toggle.set_defaults(
            func=_guarded(lambda a, c, _e=enabled: cli_console.cmd_chains_toggle(a, c, _e))
        )
    chain_interval = _jsonable(chain_sub.add_parser("interval", help="change the interval"))
    chain_interval.add_argument("chain_id", type=int)
    chain_interval.add_argument("--minutes", type=int, required=True)
    chain_interval.set_defaults(func=_guarded(cli_console.cmd_chains_interval))
    chain_run = _jsonable(chain_sub.add_parser("run", help="run one cycle (dry-run by default)"))
    chain_run.add_argument("chain_id", type=int)
    chain_run.add_argument("--apply", action="store_true", help="actually queue the messages")
    chain_run.set_defaults(func=_guarded(cli_console.cmd_chains_run))

    # ------------------------------------------------------- hybrid (cloud)
    cloud = sub.add_parser(
        "cloud", help="always-on Cloudflare layer + Windows engine"
    )
    cloud_sub = cloud.add_subparsers(dest="cloud_command", required=True)
    cloud_status = _jsonable(
        cloud_sub.add_parser("status", help="engine, cloud and queue status")
    )
    cloud_status.set_defaults(func=cmd_cloud_status)
    cloud_sync = _jsonable(
        cloud_sub.add_parser("sync", help="push the mirror and set the webhooks")
    )
    cloud_sync.set_defaults(func=cmd_cloud_sync)
    cloud_webhooks = _jsonable(
        cloud_sub.add_parser("webhooks", help="register or delete bot webhooks")
    )
    cloud_webhooks.add_argument(
        "--delete", action="store_true", help="return to local long polling"
    )
    cloud_webhooks.add_argument(
        "--remote",
        action="store_true",
        help="let Cloudflare register them (works while the tunnel is down)",
    )
    cloud_webhooks.set_defaults(func=cmd_cloud_webhooks)
    cloud_check = _jsonable(
        cloud_sub.add_parser("check", help="probe the Worker /health endpoint")
    )
    cloud_check.set_defaults(func=cmd_cloud_check)



def cmd_cloud_status(args, config: AppConfig) -> int:
    """Engine, cloud and queue status as one JSON snapshot."""
    app = App(config)
    try:
        info = app.hybrid.snapshot()
    finally:
        app.close()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_cloud_sync(args, config: AppConfig) -> int:
    """Push the bots/plans/customers mirror and switch bots to webhook mode."""
    app = App(config)
    try:
        if not app.hybrid.enabled:
            print("cloud layer is disabled: set [cloud] enabled/url/engine_secret")
            return 2
        answer = app.hybrid.sync()
        print(json.dumps({
            "ok": True,
            "bots": answer.get("bots") or [],
            "pending_jobs": answer.get("pending_jobs", 0),
            "engine_state": answer.get("engine_state", ""),
        }, ensure_ascii=False, indent=2))
    finally:
        app.close()
    return 0


def cmd_cloud_webhooks(args, config: AppConfig) -> int:
    """Register the webhooks, or return every bot to local long polling."""
    app = App(config)
    try:
        if not app.hybrid.enabled:
            print("cloud layer is disabled: set [cloud] enabled/url/engine_secret")
            return 2
        if args.remote:
            result = app.hybrid.set_webhooks_via_cloud(enabled=not args.delete)
        elif args.delete:
            result = app.hybrid.clear_webhooks()
        else:
            app.hybrid.sync()
            result = {"ok": True, "managed": sorted(app.hybrid.status()["managed_accounts"])}
    finally:
        app.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_cloud_check(args, config: AppConfig) -> int:
    """Probe the Worker's public /health endpoint (no token needed)."""
    app = App(config)
    try:
        if not app.hybrid.enabled:
            print("cloud layer is disabled: set [cloud] enabled/url/engine_secret")
            return 2
        print(json.dumps(app.hybrid.client.health(), ensure_ascii=False, indent=2))
    finally:
        app.close()
    return 0
def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001, S110 - older shells may not support reconfigure
        pass

    parser = build_parser()
    args = parser.parse_args(argv)
    config = _prepare_config(args.config)
    try:
        return args.func(args, config)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if getattr(args, "debug", False):
            raise
        print(
            f"error: {type(exc).__name__}: {redact_text(str(exc))}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
