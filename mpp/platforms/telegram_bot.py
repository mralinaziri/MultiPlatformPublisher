from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import TYPE_CHECKING, Any

from ..core.error_policy import telegram_error
from ..core.platforms_result import PublishResult
from .base import BaseAdapter, PreflightResult
from .proxy import (
    ProxyConfigError,
    ProxyUnavailable,
    build_opener,
    listener_ready,
    redact_proxy_url,
    resolve_proxy_url,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..core.delivery_manager import SendRequest

log = logging.getLogger(__name__)


class TelegramAPIError(RuntimeError):
    def __init__(self, description: str, code: int | None = None,
                 parameters: dict[str, Any] | None = None) -> None:
        super().__init__(description)
        self.description = description
        self.code = code
        self.parameters = parameters or {}

    @property
    def retry_after(self) -> int | None:
        value = self.parameters.get("retry_after")
        return int(value) if value is not None else None


def _multipart(fields: dict[str, Any], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "----mpp" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode()
        )
    for name, filename, content, mime in files:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode()
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class TelegramBotAdapter(BaseAdapter):
    """Official Bot API client (JSON + multipart), no third-party dependency."""

    platform = "telegram"
    supports_forward = True

    def __init__(self, token: str, api_base: str = "https://api.telegram.org",
                 enabled: bool = True, timeout: int = 30,
                 proxy_url: str = "", require_proxy: bool = False,
                 proxy_host: str = "127.0.0.1", proxy_port: int = 0) -> None:
        super().__init__(enabled and bool(token))
        self.token = token
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self._bot_id: int | None = None
        # Why the last check_permission() refused a chat. The verdict alone
        # cannot tell "the bot is not a member" apart from "the bot is a
        # member but may not post", and the two need different fixes.
        self._permission_reasons: dict[str, str] = {}
        # When no proxy is configured the transport stays exactly as before:
        # a plain urllib.request.urlopen (which still honours HTTP(S)_PROXY).
        self.proxy_url = ""
        self._opener: urllib.request.OpenerDirector | None = None
        # Fail closed: with a required tunnel there is NO direct path. Every
        # request is refused while the listener is down instead of leaking
        # traffic around the proxy.
        self.require_proxy = bool(require_proxy)
        self._proxy_host = proxy_host or "127.0.0.1"
        self._proxy_port = int(proxy_port or 0)
        self._probe_at = 0.0
        self._probe_ok = False
        try:
            self.proxy_url = resolve_proxy_url(proxy_url)
            if self.proxy_url:
                # Probe the listener this adapter actually dials: an explicit
                # [telegram] proxy_url wins over the [proxy] section, so its
                # host/port must win here too (otherwise fail-closed refuses
                # every call while the effective listener is up).
                parsed = urllib.parse.urlparse(self.proxy_url)
                if parsed.hostname:
                    self._proxy_host = parsed.hostname
                if parsed.port:
                    self._proxy_port = int(parsed.port)
                self._opener = build_opener(self.proxy_url)
                log.info("telegram bot API via proxy %s", redact_proxy_url(self.proxy_url))
            elif self.require_proxy:
                log.error(
                    "proxy.required=true but no Bot API proxy listener is configured "
                    "(an MTProto tunnel only works for the personal account)"
                )
        except ProxyConfigError as exc:
            # Fail loudly once at startup instead of silently timing out later.
            log.error("telegram proxy configuration is invalid: %s", exc)
            self.proxy_url = ""
            self._opener = None

    def wire_ready(self) -> bool:
        """May this adapter open a connection at all right now?"""
        if not self.enabled:
            return False
        if not self.require_proxy:
            return True
        if not self.proxy_url or self._opener is None:
            return False
        now = time.monotonic()
        if now - self._probe_at >= 3.0:
            self._probe_at = now
            self._probe_ok = listener_ready(self._proxy_host, self._proxy_port, timeout=1.0)
        return self._probe_ok

    def _url(self, method: str) -> str:
        return f"{self.api_base}/bot{urllib.parse.quote(self.token, safe='')}/{method}"

    def _open(self, request: urllib.request.Request, timeout: int | None = None):
        """One place where the wire is opened (proxy-aware, else unchanged)."""
        if self.require_proxy and not self.wire_ready():
            raise ProxyUnavailable(
                "the required local tunnel listener is not reachable; "
                "no direct connection is attempted"
            )
        value = max(2, int(timeout if timeout is not None else self.timeout))
        if self._opener is not None:
            return self._opener.open(request, timeout=value)
        return urllib.request.urlopen(request, timeout=value)

    #: A menu tap must fail fast, not hang for the full send timeout when the
    #: tunnel is up but its upstream is dead. Long polling asks for its own
    #: (larger) timeout explicitly.
    QUICK_TIMEOUT = 12

    def call(self, method: str, fields: dict[str, Any] | None = None,
             timeout: int | None = None) -> dict[str, Any]:
        """One plain Bot API call (used by the cooperation verifier).

        The token stays inside this adapter; callers only see the JSON
        payload, exactly like every other method here.
        """
        return self._request(method, fields or {}, timeout=timeout)

    def _request(self, method: str, fields: dict[str, Any] | None = None,
                 files: list[tuple[str, str, bytes, str]] | None = None,
                 timeout: int | None = None) -> dict[str, Any]:
        if files:
            body, content_type = _multipart(fields or {}, files)
            headers = {"Content-Type": content_type}
        else:
            body = json.dumps(fields or {}).encode("utf-8")
            headers = {"Content-Type": "application/json"}

        request = urllib.request.Request(
            self._url(method), data=body, headers=headers, method="POST"
        )
        effective = (
            int(timeout) if timeout is not None
            # A file upload legitimately takes longer than a menu tap.
            else int(self.timeout) if files
            else min(int(self.timeout), self.QUICK_TIMEOUT)
        )
        try:
            with self._open(request, effective) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {
                    "ok": False,
                    "error_code": exc.code,
                    "description": raw[:500],
                }
            raise TelegramAPIError(
                payload.get("description", "unknown error"),
                payload.get("error_code", exc.code),
                payload.get("parameters"),
            ) from exc

    async def get_updates(self, *, offset: int = 0, timeout: int = 0, limit: int = 100,
                          allowed_updates: list[str] | None = None) -> dict[str, Any]:
        """Long-poll getUpdates. Only the single BotUpdatePoller may call this."""
        fields: dict[str, Any] = {"offset": offset, "timeout": timeout, "limit": limit}
        if allowed_updates is not None:
            fields["allowed_updates"] = allowed_updates
        # The HTTP read must outlive Telegram's hold, or every empty long poll
        # would look like a network failure.
        return await asyncio.to_thread(
            self._request, "getUpdates", fields, None, int(timeout) + 15
        )

    async def get_me(self) -> dict[str, Any]:
        payload = await asyncio.to_thread(self._request, "getMe")
        result = payload.get("result") or {}
        self._bot_id = int(result.get("id") or 0) or self._bot_id
        return result

    async def delete_webhook(self, *, drop_pending_updates: bool = False) -> dict[str, Any]:
        """Leave webhook mode so the local long-poller can own getUpdates."""
        return await asyncio.to_thread(
            self._request,
            "deleteWebhook",
            {"drop_pending_updates": bool(drop_pending_updates)},
        )

    async def preflight(self, destination_external_id: str, operation_type: str, has_caption: bool = False) -> PreflightResult:
        if not self.enabled:
            return PreflightResult(False, "FEATURE_DISABLED", "Telegram bot token is not configured")
        if operation_type == "story":
            return PreflightResult(
                False, "STORY_NOT_SUPPORTED",
                "Telegram Bot API has no story publishing method",
            )
        return PreflightResult(True)

    async def _member_status(self, chat_id: str) -> tuple[str, dict[str, Any]]:
        if self._bot_id is None:
            await self.get_me()
        payload = await asyncio.to_thread(
            self._request, "getChatMember",
            {"chat_id": chat_id, "user_id": self._bot_id},
        )
        member = payload.get("result") or {}
        return str(member.get("status") or ""), member

    def permission_reason(self, destination_external_id: str) -> str:
        """Why the last check_permission() refused this chat ('' when allowed).

        Values: NOT_MEMBER, KICKED, CHANNEL_NEEDS_ADMIN, NO_POST_RIGHT,
        GROUP_SEND_RESTRICTED, MUTED, DENIED, UNKNOWN.
        """
        return self._permission_reasons.get(str(destination_external_id), "")

    def _set_reason(self, chat_id: str, reason: str) -> None:
        self._permission_reasons[str(chat_id)] = reason

    async def check_permission(self, destination_external_id: str) -> str:
        """Rights to post here, honouring the channel vs group difference.

        A broadcast *channel* accepts posts only from its owner or from an
        administrator holding `can_post_messages`; plain membership is never
        enough there. In a *group* / *supergroup* a plain member may send, so
        administrator rights are NOT required: membership plus an open
        "send messages" permission is sufficient. An unknown chat type is
        treated like a channel (fail closed).
        """
        chat_id = str(destination_external_id)
        if not self.enabled:
            return "unknown"
        try:
            status, member = await self._member_status(chat_id)
            chat = await asyncio.to_thread(
                self._request, "getChat", {"chat_id": chat_id}
            )
        except TelegramAPIError as exc:
            # 400 includes "chat not found": the bot is not a member of the
            # destination, so posting is impossible (fail closed, but loudly).
            if exc.code in {400, 403, 404}:
                text = str(exc.description or "").lower()
                if "chat not found" in text or "peer_id_invalid" in text:
                    self._set_reason(chat_id, "NOT_MEMBER")
                    log.warning(
                        "destination %s: the bot is not a member of this chat "
                        "(getChatMember: %s); add the bot to the group as a member",
                        chat_id, exc.description,
                    )
                else:
                    self._set_reason(chat_id, "DENIED")
                return "denied"
            self._set_reason(chat_id, "UNKNOWN")
            return "unknown"
        except Exception:  # noqa: BLE001 - fail closed
            log.debug("check_permission: ignored error", exc_info=True)
            self._set_reason(chat_id, "UNKNOWN")
            return "unknown"

        if not status:
            self._set_reason(chat_id, "UNKNOWN")
            return "unknown"
        chat_info = chat.get("result") or {}
        chat_type = str(chat_info.get("type") or "")
        is_group = chat_type in {"group", "supergroup"}
        # A broadcast channel (or an unknown type) needs an explicit admin right.
        is_channel = not is_group
        # Group-wide default permissions; the key is absent when unrestricted.
        group_send_blocked = bool(
            is_group
            and (chat_info.get("permissions") or {}).get("can_send_messages") is False
        )

        if status == "creator":
            self._set_reason(chat_id, "")
            return "permitted"
        if status == "administrator":
            if is_channel:
                if member.get("can_post_messages", False):
                    self._set_reason(chat_id, "")
                    return "permitted"
                self._set_reason(chat_id, "NO_POST_RIGHT")
                return "denied"
            # Group administrators are not bound by the group's default
            # permissions; only an explicit mute removes the right.
            if member.get("can_send_messages", True):
                self._set_reason(chat_id, "")
                return "permitted"
            self._set_reason(chat_id, "MUTED")
            return "denied"
        if status in {"member", "restricted"}:
            if status == "restricted" and not member.get("is_member", False):
                self._set_reason(chat_id, "NOT_MEMBER")
                return "denied"
            if is_channel:
                # A plain member of a channel cannot publish; admin is required.
                self._set_reason(chat_id, "CHANNEL_NEEDS_ADMIN")
                return "denied"
            if group_send_blocked:
                self._set_reason(chat_id, "GROUP_SEND_RESTRICTED")
                return "denied"
            if member.get("can_send_messages", True):
                self._set_reason(chat_id, "")
                return "permitted"
            self._set_reason(chat_id, "MUTED")
            return "denied"
        # left | kicked | anything else: the bot cannot post there.
        self._set_reason(chat_id, "NOT_MEMBER" if status == "left" else "KICKED")
        return "denied"

    async def check_source_access(self, source_external_id: str) -> tuple[str, str]:
        """A source channel must have the manager bot as an administrator.

        Telegram only delivers `channel_post` updates to a bot that is an admin
        of the channel; membership is not sufficient (and bots cannot be plain
        channel members). The check is deliberately fail-closed.
        """
        if not self.enabled:
            return "unknown", "bot token is not configured"
        try:
            status, _member = await self._member_status(source_external_id)
        except TelegramAPIError as exc:
            if exc.code in {400, 403, 404}:
                return "denied", f"{exc.code}: {exc.description}"
            return "unknown", f"{exc.code}: {exc.description}"
        except Exception as exc:  # noqa: BLE001 - fail closed
            return "unknown", type(exc).__name__

        if status in {"administrator", "creator"}:
            return "permitted", ""
        return "denied", f"bot status in source is '{status or 'unknown'}' (admin required)"

    def _error_result(self, exc: TelegramAPIError) -> PublishResult:
        """Classified result: FloodWait is temporary, 4xx is permanent.

        A precise code (deleted source message, bot removed, invalid chat, no
        rights) lets the operator fix the cause; none of these are retried
        automatically by the delivery engine.
        """
        if exc.retry_after:
            return PublishResult(
                status="failed",
                error_code="FLOOD_WAIT",
                error_text=f"Telegram FloodWait: {exc.retry_after}s",
                retry_after=exc.retry_after,
            )
        if exc.code is not None and 500 <= exc.code < 600:
            return PublishResult(
                status="failed",
                error_code="TELEGRAM_SERVER_ERROR",
                error_text=exc.description,
                retry_after=5,
            )
        code, status = telegram_error(exc.code, exc.description)
        return PublishResult(
            status=status,
            error_code=code,
            error_text=exc.description,
        )

    async def forward(self, request: SendRequest) -> PublishResult:
        """Real forward via Bot API (requires the bot to see the source chat)."""
        if request.operation_type == "story":
            return PublishResult(
                status="needs_manager_review",
                error_code="STORY_NOT_SUPPORTED",
                error_text="Telegram Bot API has no story publishing method",
            )
        if not request.source_ref or not request.source_message_ids:
            return PublishResult(
                status="needs_manager_review",
                error_code="FORWARD_SOURCE_MISSING",
                error_text="source channel/message id is required for forwarding",
            )
        ids = [int(value) for value in request.source_message_ids]
        if len(ids) > 1:
            # forwardMessages preserves album grouping and ordering. A partial
            # result is surfaced for review instead of pretending it succeeded.
            try:
                payload = await asyncio.to_thread(
                    self._request,
                    "forwardMessages",
                    {
                        "chat_id": request.destination_external_id,
                        "from_chat_id": request.source_ref,
                        "message_ids": ids,
                    },
                )
            except TelegramAPIError as exc:
                return self._error_result(exc)
            messages = payload.get("result") or []
            if len(messages) != len(ids):
                return PublishResult(
                    status="needs_manager_review",
                    error_code="FORWARD_PARTIAL",
                    error_text=(
                        f"Telegram forwarded {len(messages)}/{len(ids)} album parts; "
                        "the album may be incomplete"
                    ),
                )
            remote_id = ",".join(str(item.get("message_id")) for item in messages)
            return PublishResult(status="published", remote_id=remote_id)

        try:
            payload = await asyncio.to_thread(
                self._request,
                "forwardMessage",
                {
                    "chat_id": request.destination_external_id,
                    "from_chat_id": request.source_ref,
                    "message_id": ids[0],
                },
            )
        except TelegramAPIError as exc:
            return self._error_result(exc)
        return PublishResult(
            status="published", remote_id=str(payload["result"]["message_id"])
        )

    async def send(self, request: SendRequest) -> PublishResult:
        if request.operation_type == "story":
            return PublishResult(
                status="needs_manager_review",
                error_code="STORY_NOT_SUPPORTED",
                error_text="Telegram Bot API has no story publishing method",
            )

        if (
            len(request.media_paths) > 1
            and request.media_mime_types
            and all(mime.startswith("image/") for mime in request.media_mime_types)
        ):
            return await self._send_media_group(request)

        if request.media_path is not None:
            path = request.media_path
            if not path.exists():
                return PublishResult(
                    status="failed",
                    error_code="MEDIA_MISSING",
                    error_text=f"media file not found: {path}",
                )
            try:
                data = path.read_bytes()
            except OSError as exc:
                return PublishResult(
                    status="failed", error_code="MEDIA_UNREADABLE", error_text=str(exc)
                )

            mime = request.mime_type or "application/octet-stream"
            method = "sendPhoto" if mime.startswith("image/") else "sendDocument"
            field = "photo" if method == "sendPhoto" else "document"
            fields: dict[str, Any] = {"chat_id": request.destination_external_id}
            if request.caption:
                fields["caption"] = request.caption
            try:
                payload = await asyncio.to_thread(
                    self._request, method, fields,
                    [(field, path.name, data, mime)],
                )
            except TelegramAPIError as exc:
                return self._error_result(exc)
            return PublishResult(
                status="published", remote_id=str(payload["result"]["message_id"])
            )

        if not request.text.strip():
            return PublishResult(
                status="needs_manager_review",
                error_code="EMPTY_MESSAGE",
                error_text="cannot send an empty message",
            )

        try:
            payload = await asyncio.to_thread(
                self._request, "sendMessage",
                {"chat_id": request.destination_external_id, "text": request.text},
            )
        except TelegramAPIError as exc:
            return self._error_result(exc)
        return PublishResult(
            status="published", remote_id=str(payload["result"]["message_id"])
        )

    async def _send_media_group(self, request: SendRequest) -> PublishResult:
        paths = request.media_paths[:10]
        mimes = list(request.media_mime_types)
        items: list[dict[str, Any]] = []
        files: list[tuple[str, str, bytes, str]] = []

        for index, path in enumerate(paths):
            if not path.exists():
                return PublishResult(
                    status="failed",
                    error_code="MEDIA_MISSING",
                    error_text=f"media file not found: {path}",
                )
            try:
                data = path.read_bytes()
            except OSError as exc:
                return PublishResult(
                    status="failed", error_code="MEDIA_UNREADABLE", error_text=str(exc)
                )
            mime = mimes[index] if index < len(mimes) else "image/jpeg"
            item: dict[str, Any] = {"type": "photo", "media": f"attach://file{index}"}
            if index == 0 and request.caption:
                item["caption"] = request.caption
            items.append(item)
            files.append((f"file{index}", path.name, data, mime))

        try:
            payload = await asyncio.to_thread(
                self._request, "sendMediaGroup",
                {
                    "chat_id": request.destination_external_id,
                    "media": json.dumps(items, ensure_ascii=False),
                },
                files,
            )
        except TelegramAPIError as exc:
            return self._error_result(exc)

        messages = payload.get("result") or []
        remote_id = ",".join(str(message.get("message_id")) for message in messages)
        return PublishResult(status="published", remote_id=remote_id)
