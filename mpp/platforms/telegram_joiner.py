"""Join Telegram chats with a real user account (Telethon).

The Bot API cannot join a chat: there is no `joinChat` method and a bot can
never add itself to a group. This module is therefore the only part of MPP that
needs a user session. Nothing imports it unless a user-account command runs, so
the bot-only publishing path keeps working without Telethon installed.

The session is created by the interactive login on first use and stored under
`data/` (never in the repository).
"""

from __future__ import annotations

import asyncio
import getpass
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# https://t.me/+HASH and https://t.me/joinchat/HASH
_INVITE_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?t(?:elegram)?\.me/(?:joinchat/|\+)([\w-]+)"
)
# https://t.me/username
_PUBLIC_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?t(?:elegram)?\.me/([A-Za-z][A-Za-z0-9_]{3,})/?(?:\?.*)?$"
)

# Safe spacing between add/join actions. Telegram flags bursts from a fresh
# account immediately; a slow, steady pace is the only defence that does not
# try to evade Telegram's own limits.
DEFAULT_ACTION_DELAY = 8.0


@dataclass(frozen=True)
class Invite:
    kind: str  # "public" | "private"
    value: str  # public username or private invite hash
    raw: str


def parse_link(text: str) -> Invite | None:
    """Parse a t.me link, @username or bare username. None if unusable."""
    value = (text or "").strip().strip("\"'<>")
    if not value:
        return None
    if value.startswith("@"):
        return Invite("public", value[1:], value)
    match = _INVITE_RE.match(value)
    if match:
        return Invite("private", match.group(1), value)
    match = _PUBLIC_RE.match(value)
    if match:
        username = match.group(1)
        if username.lower() in {"joinchat", "c", "s", "addstickers"}:
            return None
        return Invite("public", username, value)
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", value):
        return Invite("public", value, value)
    return None


def link_for(external_id: str) -> str:
    value = (external_id or "").strip()
    if value.startswith("-100"):
        return f"https://t.me/c/{value[4:]}"
    if value.startswith("@"):
        return f"https://t.me/{value[1:]}"
    return ""


def flood_wait_seconds(exc: BaseException) -> int | None:
    """FloodWaitError carries the exact wait; never shorten it."""
    seconds = getattr(exc, "seconds", None)
    return int(seconds) if seconds else None


class TelegramJoiner:
    """Joins chats with a user account and optionally adds the manager bot."""

    def __init__(
        self,
        api_id: int,
        api_hash: str,
        session_path: Path,
        bot_username: str = "",
        proxy: Any = None,
        connection: Any = None,
        action_delay: float = DEFAULT_ACTION_DELAY,
        allow_prompt: bool = True,
    ) -> None:
        self.api_id = int(api_id)
        self.api_hash = api_hash
        self.session_path = Path(session_path)
        self.bot_username = bot_username.strip().lstrip("@")
        # Telethon wants (host, port, username, password) for socks, or a dict.
        self.proxy = proxy
        self.connection = connection
        self.action_delay = max(1.5, float(action_delay))
        # A GUI action must never block on a hidden stdin prompt: when the
        # session is not authorized it fails with a clear message instead.
        self.allow_prompt = bool(allow_prompt)

    # ------------------------------------------------------------------ login

    async def _start(self, phone: str = ""):
        try:
            from telethon import TelegramClient
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise RuntimeError(
                "telethon is not installed; run: pip install telethon"
            ) from exc

        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {"proxy": self.proxy}
        if self.connection is not None:
            kwargs["connection"] = self.connection
        client = TelegramClient(
            str(self.session_path), self.api_id, self.api_hash, **kwargs
        )
        if not self.allow_prompt:
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                raise RuntimeError(
                    "the personal session is not authorized; run the login step first"
                )
            return client
        await client.start(
            phone=(lambda: input("Telegram phone (+98...): ").strip()) if not phone else phone,
            code_callback=lambda: input("Login code: ").strip(),
            password=lambda: getpass.getpass("Two-step password (blank if none): "),
        )
        return client

    # ------------------------------------------------------------------- join

    async def join_many(
        self,
        invites: Iterable[Invite],
        *,
        phone: str = "",
        add_bot: bool = True,
    ) -> list[dict[str, Any]]:
        client = await self._start(phone)
        results: list[dict[str, Any]] = []
        try:
            for invite in invites:
                results.append(await self.join_one(client, invite, add_bot=add_bot))
                await asyncio.sleep(self.action_delay)
        finally:
            await client.disconnect()
        return results

    async def add_bot_to_ids(
        self,
        chat_ids: Iterable[int | str],
        *,
        phone: str = "",
    ) -> list[dict[str, Any]]:
        """Add the manager bot to chats the user account already belongs to.

        No invite link is needed: `t.me/c/<id>` links only open for an account
        that is already a member, and a Telegram export without usernames has
        nothing else to offer. The user session resolves each id directly.

        Each chat is spaced out, and a FloodWaitError pauses the whole run for
        exactly the wait Telegram asked for instead of hammering the API.
        """
        client = await self._start(phone)
        results: list[dict[str, Any]] = []
        try:
            for chat_id in chat_ids:
                result: dict[str, Any] = {
                    "link": link_for(str(chat_id)),
                    "title": "",
                    "external_id": str(chat_id),
                    "joined": True,
                    "bot_added": False,
                    "note": "",
                }
                try:
                    entity = await client.get_entity(int(chat_id))
                except Exception as exc:  # noqa: BLE001 - report per chat
                    result["joined"] = False
                    result["note"] = f"chat not resolvable: {type(exc).__name__}: {exc}"
                    results.append(result)
                    await asyncio.sleep(self.action_delay)
                    continue
                result["title"] = str(getattr(entity, "title", "") or "")
                if self.bot_username:
                    result["bot_added"], result["note"] = await self.add_bot(client, entity)
                    wait = getattr(self, "_last_flood_wait", None)
                    if wait:
                        self._last_flood_wait = None
                        result["note"] = f"{result['note']} (paused {wait}s after FloodWait)"
                        await asyncio.sleep(wait)
                        continue
                results.append(result)
                await asyncio.sleep(self.action_delay)
        finally:
            await client.disconnect()
        return results

    @staticmethod
    async def _share_link(client, entity) -> tuple[str, str]:
        """A link other people can actually use, plus a short explanation."""
        username = str(getattr(entity, "username", "") or "")
        if username:
            return f"https://t.me/{username}", "public"
        if getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False):
            from telethon.tl.functions.messages import ExportChatInviteRequest

            try:
                return str(await client(ExportChatInviteRequest(entity))), "invite link created"
            except Exception as exc:  # noqa: BLE001 - needs admin rights
                return "", (
                    "private, no invite link: "
                    f"{type(exc).__name__} (only an admin can create one)"
                )
        return "", "private basic group, no username"

    async def export_all_groups(
        self, *, phone: str = "", limit: int = 0
    ) -> list[dict[str, Any]]:
        """Every group/channel of the personal account, with a usable link.

        This is what feeds the cooperation list: the owner logs in with their
        own account, presses one button, and the groups where the account is
        an admin get a real invite link (public ones get their t.me name).
        """
        client = await self._start(phone)
        results: list[dict[str, Any]] = []
        try:
            async for dialog in client.iter_dialogs(limit=limit or None):
                entity = dialog.entity
                is_group = bool(
                    getattr(dialog, "is_group", False)
                    or getattr(entity, "megagroup", False)
                    or getattr(entity, "broadcast", False)
                )
                if not is_group:
                    continue
                link, note = await self._share_link(client, entity)
                results.append({
                    "external_id": str(dialog.id),
                    "title": str(getattr(dialog, "title", "") or ""),
                    "link": link,
                    "note": note,
                    "kind": "channel" if getattr(entity, "broadcast", False) else "group",
                })
                await asyncio.sleep(self.action_delay)
        finally:
            await client.disconnect()
        return results

    async def export_links(
        self,
        chat_ids: Iterable[int | str],
        *,
        phone: str = "",
    ) -> list[dict[str, Any]]:
        """Turn stored chat ids into real, shareable links.

        A public supergroup yields `t.me/<username>`, which works for anyone.
        A private chat only yields an invite link, and Telegram lets just
        administrators create one, so a plain member gets a note instead of a
        link. `t.me/c/<id>` is never the right answer for other people: it
        opens only for accounts that are already members.
        """
        client = await self._start(phone)
        results: list[dict[str, Any]] = []
        try:
            for chat_id in chat_ids:
                row: dict[str, Any] = {
                    "external_id": str(chat_id),
                    "title": "",
                    "link": "",
                    "note": "",
                }
                try:
                    entity = await client.get_entity(int(chat_id))
                except Exception as exc:  # noqa: BLE001 - report per chat
                    row["note"] = f"not resolvable: {type(exc).__name__}: {exc}"
                    results.append(row)
                    await asyncio.sleep(self.action_delay)
                    continue
                row["title"] = str(getattr(entity, "title", "") or "")
                row["link"], row["note"] = await self._share_link(client, entity)
                results.append(row)
                await asyncio.sleep(self.action_delay)
        finally:
            await client.disconnect()
        return results

    async def join_one(self, client, invite: Invite, *, add_bot: bool) -> dict[str, Any]:
        from telethon.errors import UserAlreadyParticipantError
        from telethon.tl.functions.channels import JoinChannelRequest
        from telethon.tl.functions.messages import (
            CheckChatInviteRequest,
            ImportChatInviteRequest,
        )
        from telethon.tl.types import ChatInviteAlready

        result: dict[str, Any] = {
            "link": invite.raw,
            "title": "",
            "external_id": "",
            "joined": False,
            "bot_added": False,
            "note": "",
        }
        entity = None
        try:
            if invite.kind == "private":
                info = await client(CheckChatInviteRequest(invite.value))
                if isinstance(info, ChatInviteAlready):
                    entity = info.chat
                    result["note"] = "already a member"
                else:
                    updates = await client(ImportChatInviteRequest(invite.value))
                    chats = getattr(updates, "chats", None) or []
                    entity = chats[0] if chats else None
            else:
                entity = await client.get_entity(invite.value)
                try:
                    await client(JoinChannelRequest(entity))
                except UserAlreadyParticipantError:
                    result["note"] = "already a member"
        except UserAlreadyParticipantError:
            result["note"] = "already a member"
            try:
                entity = await client.get_entity(invite.value)
            except Exception:  # noqa: BLE001 - best effort title only
                log.debug("join: could not read the chat title", exc_info=True)
                entity = None
        except Exception as exc:  # noqa: BLE001 - report per link, never abort the batch
            wait = flood_wait_seconds(exc)
            if wait:
                # FloodWait is Telegram's own instruction: honour it verbatim.
                await asyncio.sleep(wait)
            result["note"] = f"{type(exc).__name__}: {exc}"
            return result

        if entity is None:
            result["note"] = result["note"] or "joined but the chat could not be resolved"
            return result

        result["joined"] = True
        result["title"] = str(getattr(entity, "title", "") or "")
        chat_id = int(getattr(entity, "id", 0) or 0)
        is_channel_like = bool(getattr(entity, "megagroup", False)) or bool(
            getattr(entity, "broadcast", False)
        )
        result["external_id"] = f"-100{chat_id}" if is_channel_like else f"-{chat_id}"

        if add_bot and self.bot_username:
            result["bot_added"], bot_note = await self.add_bot(client, entity)
            if bot_note:
                result["note"] = f"{result['note']}; {bot_note}" if result["note"] else bot_note
        return result

    async def add_bot(self, client, entity) -> tuple[bool, str]:
        """Add the manager bot to a joined chat. Needs the Add-users right."""
        from telethon.errors import FloodWaitError
        from telethon.tl.functions.channels import InviteToChannelRequest
        from telethon.tl.functions.messages import AddChatUserRequest

        try:
            bot = await client.get_entity(self.bot_username)
        except Exception as exc:  # noqa: BLE001 - bot username may be wrong
            return False, f"bot lookup failed: {type(exc).__name__}"
        try:
            if getattr(entity, "broadcast", False) or getattr(entity, "megagroup", False):
                await client(InviteToChannelRequest(entity, [bot]))
            else:
                await client(AddChatUserRequest(int(entity.id), bot, fwd_limit=0))
            return True, "bot added"
        except FloodWaitError as exc:
            # Never retry inside the wait window; the caller pauses the run.
            self._last_flood_wait = int(getattr(exc, "seconds", 0) or 0)
            return False, f"bot not added: FloodWait {self._last_flood_wait}s"
        except Exception as exc:  # noqa: BLE001 - most often missing admin rights
            return False, f"bot not added: {type(exc).__name__}: {exc}"


def build(config, *, bot_username: str = "", action_delay: float = DEFAULT_ACTION_DELAY,
          allow_prompt: bool = True) -> TelegramJoiner:
    """Joiner bound to the configured session and the local tunnel listener.

    Validates api_id/api_hash up front: Telethon otherwise raises a bare
    ``ValueError("Your API ID or Hash cannot be empty or None")`` from inside a
    worker thread, which reaches the dashboard as an empty "ValueError".
    """
    from .telegram_session import (
        SessionNotConfigured,
        is_configured,
        session_file,
        telethon_transport,
    )

    if not is_configured(config):
        raise SessionNotConfigured(
            "api_id و api_hash تلگرام تنظیم نشده است؛ برای افزودن ربات به گروه‌ها "
            "ابتدا در my.telegram.org یک اپ بسازید و api_id/api_hash را در "
            "تنظیمات (بخش تلگرام) وارد کنید"
        )
    proxy, connection = telethon_transport(config)
    return TelegramJoiner(
        config.telegram.api_id,
        config.telegram.api_hash,
        session_file(config),
        bot_username=bot_username,
        proxy=proxy,
        connection=connection,
        action_delay=action_delay,
        allow_prompt=allow_prompt,
    )
