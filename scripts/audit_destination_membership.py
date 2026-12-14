"""Read-only audit: is the sender bot actually in each destination chat?

Answers the question ``PERMISSION_DENIED`` cannot: for every row in
``destinations`` the Bot API is asked ``getChatMember`` (and ``getChat`` for the
chat type) about the bot that sends to it. Nothing is sent, nothing is written
to the database; the output is three buckets:

* ``green``       - administrator/creator with a right to post, or a plain
                    group member that may send;
* ``member_only`` - present, but Telegram will refuse a post (channel without
                    admin rights, muted or send-restricted group);
* ``red``         - not a member, left, kicked, or the chat cannot be resolved.

Usage::

    python scripts/audit_destination_membership.py --account-id 2
    python scripts/audit_destination_membership.py --json-out report.json

Set ``MPP_ROOT`` to the installed root (for example
``%LOCALAPPDATA%\\MultiPlatformPublisher``) to audit the live database. Without
it the repository's own ``data/mpp.db`` is read, which is a development copy.
The database that is actually used is printed on the first line.

This is the manual counterpart of ``mpp unblock-destinations``: only the green
ids should be unblocked, because the guard retires a group after repeated
permission failures and re-enabling a red one only fills the queue again.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mpp.app import App  # noqa: E402
from mpp.config import load_config  # noqa: E402
from mpp.database import Destination  # noqa: E402
from mpp.platforms.telegram_bot import TelegramAPIError, TelegramBotAdapter  # noqa: E402

FIRST_NAMES = 20


def _retry(call, tries: int = 4):
    """Repeat a read call after a FloodWait or a transport hiccup."""
    for attempt in range(tries):
        try:
            return call()
        except TelegramAPIError as exc:
            if exc.retry_after and attempt + 1 < tries:
                wait = exc.retry_after + 2
                print(f"  flood wait {wait}s", flush=True)
                time.sleep(wait)
                continue
            raise
        except OSError:
            if attempt + 1 >= tries:
                raise
            time.sleep(2)
    raise RuntimeError("retry loop exhausted")


def _classify(status: str, member: dict, chat_type: str,
              chat_permissions: dict | None) -> tuple[str, str]:
    """Map one Telegram answer to (bucket, reason)."""
    if status in {"administrator", "creator"}:
        if chat_type == "channel" and not member.get("can_post_messages"):
            return "red", "CHANNEL_NO_POST_RIGHT"
        return "green", "ADMIN_CAN_POST"
    if status in {"member", "restricted"}:
        if status == "restricted" and not member.get("is_member", False):
            return "red", "RESTRICTED_NOT_MEMBER"
        if chat_type == "channel":
            return "member_only", "CHANNEL_NEEDS_ADMIN"
        if (chat_permissions or {}).get("can_send_messages") is False:
            return "member_only", "GROUP_SEND_BLOCKED"
        if member.get("can_send_messages") is False:
            return "member_only", "MUTED"
        return "green", "MEMBER_CAN_POST"
    return "red", f"STATUS_{status.upper() or 'UNKNOWN'}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", type=int, default=2,
                        help="account whose bot token is used (default: 2)")
    parser.add_argument("--sleep", type=float, default=0.4,
                        help="seconds between API calls (default: 0.4)")
    parser.add_argument("--limit", type=int, default=0, help="audit only the first N rows")
    parser.add_argument("--json-out", default="", help="write the full result as JSON")
    args = parser.parse_args()

    config = load_config()
    app = App(config, configure_logs=False)
    try:
        token = app.credentials.get_bot_token(args.account_id)
        if not token:
            print(f"account {args.account_id} has no bot token", file=sys.stderr)
            return 2
        adapter = TelegramBotAdapter(
            token,
            config.telegram.api_base,
            proxy_url=config.telegram.proxy_url or "socks5h://127.0.0.1:10808",
        )
        me = adapter.call("getMe")["result"]
        bot_id = int(me["id"])
        print(f"db: {getattr(app.db, 'url', '?')}")
        print(f"bot: @{me.get('username')} (id {bot_id})")

        with app.db.session() as session:
            rows = [
                {
                    "id": row.id,
                    "platform": row.platform,
                    "title": row.title,
                    "chat_id": row.external_id,
                    "enabled": bool(row.enabled),
                    "blocked_at": str(row.blocked_at or ""),
                    "consecutive_failures": int(row.consecutive_failures or 0),
                }
                for row in session.query(Destination).order_by(Destination.id)
            ]
        if args.limit:
            rows = rows[: args.limit]

        results: list[dict] = []
        for index, row in enumerate(rows, 1):
            chat_id = str(row["chat_id"])
            entry = dict(row, status="", chat_type="")
            # A public @username is a valid Bot API chat id too, so only a
            # non-Telegram destination is skipped.
            if row.get("platform") != "telegram":
                entry.update(bucket="red", reason="OTHER_PLATFORM")
            else:
                try:
                    member = _retry(
                        lambda: adapter.call(
                            "getChatMember", {"chat_id": chat_id, "user_id": bot_id}
                        )
                    )["result"]
                    status = str(member.get("status") or "")
                    entry["status"] = status
                    chat_type, permissions = "", None
                    try:
                        chat = _retry(
                            lambda: adapter.call("getChat", {"chat_id": chat_id})
                        )["result"]
                        chat_type = str(chat.get("type") or "")
                        permissions = chat.get("permissions")
                    except TelegramAPIError as exc:
                        entry["chat_error"] = f"{exc.code}: {exc.description}"
                    entry["chat_type"] = chat_type
                    entry["bucket"], entry["reason"] = _classify(
                        status, member, chat_type, permissions
                    )
                except TelegramAPIError as exc:
                    text = str(exc.description or "").lower()
                    if "chat not found" in text or "peer_id_invalid" in text:
                        reason = "NOT_MEMBER"
                    elif "not a member" in text:
                        reason = "NOT_MEMBER"
                    elif exc.code == 403:
                        reason = "FORBIDDEN"
                    else:
                        reason = f"ERROR_{exc.code}"
                    entry.update(bucket="red", reason=reason,
                                 error=f"{exc.code}: {exc.description}")
                except Exception as exc:  # noqa: BLE001 - one bad row must not stop the audit

                    entry.update(bucket="red", reason="TRANSPORT_ERROR",
                                 error=type(exc).__name__)
            results.append(entry)
            print(
                f"{index}/{len(rows)} id={entry['id']} {entry['bucket']:<11} "
                f"{entry['status'] or '-':<13} {entry['reason']}",
                flush=True,
            )
            if args.sleep:
                time.sleep(args.sleep)

        buckets: dict[str, list[dict]] = {}
        for entry in results:
            buckets.setdefault(entry["bucket"], []).append(entry)

        print("\n=== buckets ===")
        for name in ("green", "member_only", "red"):
            print(f"{name}: {len(buckets.get(name, []))}")
        for key, count in sorted(
            (key, sum(1 for r in results if r["reason"] == key)) for key in {r["reason"] for r in results}
        ):
            print(f"  {key}: {count}")
        print(f"\n=== green ({min(FIRST_NAMES, len(buckets.get('green', [])))}) ===")
        for entry in buckets.get("green", [])[:FIRST_NAMES]:
            print(f"  {entry['id']}\t{entry['chat_type']}\t{entry['title']}")

        if args.json_out:
            Path(args.json_out).write_text(
                json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
            )
            print(f"\njson written to {args.json_out}")
        return 0
    finally:
        app.close()


if __name__ == "__main__":
    raise SystemExit(main())
