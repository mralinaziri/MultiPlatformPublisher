"""The three shipped publication engines (Telegram, Instagram, Rubika).

Each class implements :class:`~mpp.platforms.contract.BasePlatformAdapter` and
delegates the actual wire call to the existing, battle-tested ``BaseAdapter``
(``send``). That keeps retries, permission caching, FloodWait handling and the
durable queue untouched while giving the product one uniform engine surface.

Adding a future platform (Eitaa, WhatsApp, ...) is a new subclass plus a call to
:func:`register_engine`; no core module, table or panel branch changes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..media.transformer import transform_for_story
from .contract import (
    BasePlatformAdapter,
    ContentPayload,
    DeliveryResult,
    HealthStatus,
    ProcessedMedia,
    is_story_target,
)

log = logging.getLogger(__name__)

TELEGRAM_CHAT_RE = re.compile(r"^(@[A-Za-z][\w]{3,}|-?\d{5,}|https?://t\.me/\S+)$")


def _clean(value: str) -> str:
    text = str(value or "").strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.lower().startswith(prefix):
            return text[len(prefix):].strip("/")
    return text


def _passthrough(content: ContentPayload, target_type: str) -> ProcessedMedia:
    """Non-story targets receive the post unchanged (album included)."""
    paths = tuple(content.media_paths)
    mimes = tuple(content.mime_types)
    if len(paths) > 1:
        kind = "album"
    elif paths:
        mime = mimes[0] if mimes else ""
        kind = "video" if mime.startswith("video/") else "image"
    else:
        kind = "text"
    return ProcessedMedia(
        paths=paths,
        mime_type=mimes[0] if mimes else ("text/plain" if not paths else "application/octet-stream"),
        kind=kind,
        text=content.text,
        caption=content.caption,
        note=f"target:{target_type or 'channel_post'}",
        operation="channel_post",
    )


class TelegramPlatformAdapter(BasePlatformAdapter):
    """Telegram channels and supergroups, via Bot API or a Telethon account."""

    platform = "telegram"
    supports_story = False  # the Bot API has no story publishing method
    supports_media = True

    def __init__(self, inner=None, *, enabled: bool = True,
                 heavy_work: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.inner = inner
        self.heavy_work = bool(heavy_work)

    # ------------------------------------------------------------ contract
    def authenticate(self, account_config: dict[str, Any] | None = None) -> bool:
        config = dict(account_config or {})
        token = str(config.get("token") or "").strip()
        session = str(config.get("session_path") or "").strip()
        if self.inner is not None and getattr(self.inner, "enabled", True):
            return True
        return bool(token or (session and Path(session).exists()))

    def validate_destination(self, destination_id: str) -> bool:
        value = _clean(destination_id)
        value = value.removeprefix("-100")
        if value.startswith("@"):
            return len(value) >= 5
        if value.lstrip("-").isdigit():
            return len(value.lstrip("-")) >= 5
        return bool(TELEGRAM_CHAT_RE.match(value))

    def transform_media(self, content: ContentPayload, target_type: str) -> ProcessedMedia:
        if is_story_target(target_type):
            if not self.heavy_work:
                return _heavy_work_disabled_story(content)
            asset = transform_for_story(
                text=content.text or content.caption,
                media_paths=content.media_paths,
                mime_types=content.mime_types,
                out_dir=Path(content.metadata.get("temp_dir") or "data/media/temp/stories"),
                title=content.title,
            )
            if asset is None:
                return ProcessedMedia(
                    paths=(), kind="text", text=content.text,
                    caption=content.caption, note="story-unavailable",
                    operation="story",
                )
            return ProcessedMedia(
                paths=(asset.path,),
                mime_type=asset.mime_type,
                kind=asset.kind,
                width=asset.width,
                height=asset.height,
                text=content.text,
                caption=content.caption,
                note=asset.source_kind,
                operation="story",
            )
        return _passthrough(content, target_type)

    async def publish(self, content: ProcessedMedia, destination: str) -> DeliveryResult:
        if content.operation == "story":
            return DeliveryResult.needs_review(
                "STORY_NOT_SUPPORTED",
                "Telegram Bot API has no story publishing method",
            )
        if self.inner is None:
            return DeliveryResult.needs_review(
                "ADAPTER_UNAVAILABLE", "Telegram engine has no transport configured"
            )
        if not content.is_visual and not content.text.strip():
            return DeliveryResult.needs_review("EMPTY_MESSAGE", "nothing to publish")
        request = self._send_request(content, destination)
        try:
            result = await self.inner.send(request)
        except Exception as exc:  # noqa: BLE001 - ambiguous transport failure
            return DeliveryResult.failed(
                "TELEGRAM_EXCEPTION", f"{type(exc).__name__}: {exc}"
            )
        return DeliveryResult.from_publish_result(result)

    def get_health(self) -> HealthStatus:
        ready = self.inner is not None and bool(getattr(self.inner, "enabled", True))
        return HealthStatus(
            platform=self.platform,
            ok=ready,
            authenticated=ready,
            detail=(
                "Bot API / Telethon transport ready"
                if ready else "no enabled Telegram transport"
            ),
            checked_at=self._now(),
        )

    # -------------------------------------------------------------- helpers
    def _send_request(self, content: ProcessedMedia, destination: str):
        from ..core.delivery_manager import SendRequest

        paths = tuple(content.paths)
        return SendRequest(
            text="" if paths else content.text,
            caption=content.caption or (content.text if paths else ""),
            media_path=paths[0] if paths else None,
            mime_type=content.mime_type,
            destination_platform=self.platform,
            destination_external_id=destination,
            operation_type=_operation_type(content),
            media_paths=paths,
            media_mime_types=(content.mime_type,) * len(paths),
        )


def _heavy_work_disabled_story(content: ContentPayload) -> ProcessedMedia:
    """No Pillow/ffmpeg work on a small host; the delivery goes to review."""
    return ProcessedMedia(
        paths=(), kind="text", text=content.text, caption=content.caption,
        note="heavy-work-disabled", operation="story",
    )


def _operation_type(content: ProcessedMedia) -> str:
    return "story" if content.operation == "story" else "channel_post"


class InstagramPlatformAdapter(BasePlatformAdapter):
    """Instagram Stories through the official Graph API.

    Instagram accepts a *public* image_url/video_url only. When the deployment
    forbids external staging there is no honest publish path, so the engine
    refuses with ``BLOCKED_BY_STORAGE_POLICY`` — the 9:16 asset is still built
    and reported, ready for a future staging URL.
    """

    platform = "instagram"
    supports_story = True
    supports_media = True
    GRAPH = "https://graph.facebook.com/v21.0"

    def __init__(self, config=None, *, enabled: bool | None = None,
                 account_config: dict[str, Any] | None = None,
                 heavy_work: bool = True) -> None:
        allow_staging = bool(getattr(config, "allow_external_staging_url", False))
        configured = bool(getattr(config, "enabled", False)) if enabled is None else bool(enabled)
        super().__init__(enabled=configured)
        self.heavy_work = bool(heavy_work)
        self.config = config
        self.allow_staging = allow_staging
        self.account_config = dict(account_config or {})

    def _credentials(self, account_config: dict[str, Any] | None = None) -> tuple[str, str]:
        merged = {**self.account_config, **dict(account_config or {})}
        token = (
            merged.get("access_token")
            or getattr(self.config, "access_token", "")
            or ""
        )
        user = (
            merged.get("ig_user_id")
            or merged.get("user_id")
            or getattr(self.config, "ig_user_id", "")
            or ""
        )
        return (str(token).strip(), str(user).strip())

    def _graph_base(self) -> str:
        base = str(
            getattr(self.config, "graph_base", "") or "https://graph.facebook.com"
        ).rstrip("/")
        version = str(getattr(self.config, "graph_version", "") or "v21.0").strip("/")
        return f"{base}/{version}"

    def authenticate(self, account_config: dict[str, Any] | None = None) -> bool:
        token, user = self._credentials(account_config)
        return bool(self.enabled and token and user)

    def validate_destination(self, destination_id: str) -> bool:
        value = str(destination_id or "").strip().lstrip("@")
        return value == "me" or value.isdigit()

    def transform_media(self, content: ContentPayload, target_type: str) -> ProcessedMedia:
        if is_story_target(target_type):
            if not self.heavy_work:
                return _heavy_work_disabled_story(content)
            asset = transform_for_story(
                text=content.text or content.caption,
                media_paths=content.media_paths,
                mime_types=content.mime_types,
                out_dir=Path(content.metadata.get("temp_dir") or "data/media/temp/stories"),
                title=content.title,
            )
            if asset is None:
                return ProcessedMedia(
                    paths=(), kind="text", text=content.text,
                    caption=content.caption, note="story-unavailable",
                    operation="story",
                )
            return ProcessedMedia(
                paths=(asset.path,),
                mime_type=asset.mime_type,
                kind=asset.kind,
                width=asset.width,
                height=asset.height,
                text=content.text,
                caption=content.caption,
                note=asset.source_kind,
                operation="story",
            )
        return _passthrough(content, target_type)

    async def publish(self, content: ProcessedMedia, destination: str) -> DeliveryResult:
        if not self.enabled:
            return DeliveryResult.needs_review(
                "FEATURE_DISABLED", "Instagram engine is disabled in settings"
            )
        token, user = self._credentials()
        user = str(destination or user or "").strip().lstrip("@")
        if not token or not user:
            return DeliveryResult.needs_review(
                "CREDENTIALS_MISSING",
                "Instagram needs access_token and ig_user_id for this account",
            )
        if not content.is_visual:
            return DeliveryResult.needs_review(
                "STORY_NEEDS_MEDIA",
                "Instagram Stories need an image/video; a text card must be rendered first",
            )
        if not content.public_url:
            if not self.allow_staging:
                return DeliveryResult.needs_review(
                    "BLOCKED_BY_STORAGE_POLICY",
                    "Instagram Graph API needs a public media_url; external staging "
                    "is disabled, so the 9:16 asset stays local",
                )
            return DeliveryResult.needs_review(
                "PUBLIC_URL_REQUIRED",
                "Instagram Graph API needs a public media_url; set "
                "instagram.staging_base_url to the CDN/S3 prefix that mirrors data/media",
            )
        try:
            creation = await asyncio.to_thread(
                self._post, user, token, content.public_url, content.kind
            )
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            return DeliveryResult.failed(f"INSTAGRAM_HTTP_{exc.code}", body)
        except Exception as exc:  # noqa: BLE001 - ambiguous network failure
            return DeliveryResult.failed(
                "INSTAGRAM_EXCEPTION", f"{type(exc).__name__}: {exc}"
            )
        if not creation:
            return DeliveryResult.failed("INSTAGRAM_CONTAINER", "no creation_id returned")
        try:
            published = await asyncio.to_thread(
                self._publish_creation, user, token, creation
            )
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            return DeliveryResult.failed(f"INSTAGRAM_HTTP_{exc.code}", body)
        except Exception as exc:  # noqa: BLE001 - ambiguous network failure
            return DeliveryResult.failed(
                "INSTAGRAM_EXCEPTION", f"{type(exc).__name__}: {exc}"
            )
        return DeliveryResult.published(published)

    def get_health(self) -> HealthStatus:
        token, user = self._credentials()
        ok = bool(self.enabled and token and user)
        return HealthStatus(
            platform=self.platform,
            ok=ok,
            authenticated=ok,
            detail=(
                "Graph API ready" if ok
                else ("disabled" if not self.enabled else "access_token/ig_user_id missing")
            ),
            checked_at=self._now(),
        )

    # -------------------------------------------------------------- Graph API
    def _post(self, user: str, token: str, media_url: str, kind: str) -> str:
        payload = {
            "access_token": token,
            "media_type": "STORIES",
            "image_url" if kind != "video" else "video_url": media_url,
        }
        data = urllib.parse.urlencode(payload).encode()
        request = urllib.request.Request(
            f"{self._graph_base()}/{urllib.parse.quote(str(user))}/media",
            data=data, method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
        return str(body.get("id") or "")

    def _publish_creation(self, user: str, token: str, creation_id: str) -> str:
        data = urllib.parse.urlencode(
            {"access_token": token, "creation_id": creation_id}
        ).encode()
        request = urllib.request.Request(
            f"{self._graph_base()}/{urllib.parse.quote(str(user))}/media_publish",
            data=data, method="POST",
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
        return str(body.get("id") or "")


class RubikaPlatformAdapter(BasePlatformAdapter):
    """Rubika channels through the official bot API.

    Rubika's public bot API has no story method, so a story target is refused
    explicitly (``STORY_NOT_SUPPORTED``) while the 9:16 asset is still produced.
    Channel sends reuse the existing Rubika JSON transport.
    """

    platform = "rubika"
    supports_story = False
    supports_media = True

    def __init__(self, inner=None, *, enabled: bool = True, token: str = "",
                 heavy_work: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.inner = inner
        self.token = token or os.environ.get("MPP_RUBIKA_TOKEN", "")
        self.heavy_work = bool(heavy_work)

    def authenticate(self, account_config: dict[str, Any] | None = None) -> bool:
        token = str((account_config or {}).get("token") or self.token or "").strip()
        return bool(self.enabled and (token or self.inner is not None))

    def validate_destination(self, destination_id: str) -> bool:
        value = str(destination_id or "").strip()
        return len(value) >= 3 and value.lstrip("@").replace("-", "").isalnum()

    def transform_media(self, content: ContentPayload, target_type: str) -> ProcessedMedia:
        if is_story_target(target_type):
            if not self.heavy_work:
                return _heavy_work_disabled_story(content)
            asset = transform_for_story(
                text=content.text or content.caption,
                media_paths=content.media_paths,
                mime_types=content.mime_types,
                out_dir=Path(content.metadata.get("temp_dir") or "data/media/temp/stories"),
                title=content.title,
            )
            if asset is None:
                return ProcessedMedia(
                    paths=(), kind="text", text=content.text,
                    caption=content.caption, note="story-unavailable",
                    operation="story",
                )
            return ProcessedMedia(
                paths=(asset.path,),
                mime_type=asset.mime_type,
                kind=asset.kind,
                width=asset.width,
                height=asset.height,
                text=content.text,
                caption=content.caption,
                note="story-unsupported-public-api",
                operation="story",
            )
        return _passthrough(content, target_type)

    async def publish(self, content: ProcessedMedia, destination: str) -> DeliveryResult:
        if not self.enabled:
            return DeliveryResult.needs_review(
                "FEATURE_DISABLED", "Rubika engine is disabled in settings"
            )
        if content.operation == "story":
            return DeliveryResult.needs_review(
                "STORY_NOT_SUPPORTED",
                "Rubika's public bot API has no story method; publish to a channel instead",
            )
        if self.inner is None:
            return DeliveryResult.needs_review(
                "ADAPTER_UNAVAILABLE", "Rubika token is not configured"
            )
        from ..core.delivery_manager import SendRequest

        paths = tuple(content.paths)
        request = SendRequest(
            text="" if paths else content.text,
            caption=content.caption or (content.text if paths else ""),
            media_path=paths[0] if paths else None,
            mime_type=content.mime_type,
            destination_platform=self.platform,
            destination_external_id=destination,
            operation_type="channel_post",
            media_paths=paths,
            media_mime_types=(content.mime_type,) * len(paths),
        )
        try:
            result = await self.inner.send(request)
        except Exception as exc:  # noqa: BLE001 - ambiguous transport failure
            return DeliveryResult.failed(
                "RUBIKA_EXCEPTION", f"{type(exc).__name__}: {exc}"
            )
        return DeliveryResult.from_publish_result(result)

    def get_health(self) -> HealthStatus:
        ok = bool(self.enabled and (self.inner is not None or self.token))
        return HealthStatus(
            platform=self.platform,
            ok=ok,
            authenticated=ok,
            detail=(
                "Rubika bot API ready" if ok
                else ("disabled" if not self.enabled else "MPP_RUBIKA_TOKEN missing")
            ),
            checked_at=self._now(),
        )


# --------------------------------------------------------------- engine registry

PLATFORM_ENGINES: dict[str, type[BasePlatformAdapter]] = {
    "telegram": TelegramPlatformAdapter,
    "instagram": InstagramPlatformAdapter,
    "rubika": RubikaPlatformAdapter,
}


def register_engine(platform: str, factory: type[BasePlatformAdapter]) -> None:
    """Register a future platform without touching the core.

    A new adapter class plus ``register_engine("eitaa", EitaaAdapter)`` is the
    whole integration; routes, queue, panels and the bot read this registry.
    """
    key = str(platform or "").strip().lower()
    if not key:
        raise ValueError("platform name is required")
    PLATFORM_ENGINES[key] = factory


def build_platform_adapters(config, adapters: dict[str, Any],
                            *, instagram_auth: dict[str, Any] | None = None,
                            rubika_auth: dict[str, Any] | None = None,
                            ) -> dict[str, BasePlatformAdapter]:
    """Instantiate every configured engine from the shared adapter map."""
    engines: dict[str, BasePlatformAdapter] = {}
    telegram_inner = (
        adapters.get("telegram:user")
        or adapters.get("telegram")
        or adapters.get("telegram:bot")
    )
    heavy_work = bool(getattr(getattr(config, "heavy_work", None), "enabled", True))
    telegram = TelegramPlatformAdapter(telegram_inner, heavy_work=heavy_work)
    engines["telegram"] = telegram

    instagram = InstagramPlatformAdapter(
        getattr(config, "instagram", None), account_config=instagram_auth,
        heavy_work=heavy_work,
    )
    engines["instagram"] = instagram

    rubika = RubikaPlatformAdapter(
        adapters.get("rubika"),
        enabled=bool(getattr(config, "rubika_enabled", False)),
        token=os.environ.get("MPP_RUBIKA_TOKEN", ""),
        heavy_work=heavy_work,
    )
    if rubika_auth:
        rubika.token = str(rubika_auth.get("token") or rubika.token)
    engines["rubika"] = rubika

    # Any engine registered later is built with the same factory signature.
    for name, factory in PLATFORM_ENGINES.items():
        if name in engines:
            continue
        try:
            engines[name] = factory()
        except Exception:  # an optional engine must not break startup
            log.debug("optional engine %s failed to build", name, exc_info=True)
            continue
    return engines


__all__ = [
    "PLATFORM_ENGINES",
    "InstagramPlatformAdapter",
    "RubikaPlatformAdapter",
    "TelegramPlatformAdapter",
    "build_platform_adapters",
    "register_engine",
]
