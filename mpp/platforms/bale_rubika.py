from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.platforms_result import PublishResult
from .base import BaseAdapter, PreflightResult

log = logging.getLogger(__name__)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..core.delivery_manager import SendRequest


class _JSONBotAdapter(BaseAdapter):
    """Small JSON Bot API client shared by Bale and Rubika."""

    platform = "generic"
    send_method = "sendMessage"

    def __init__(self, enabled: bool, token: str, base_url: str) -> None:
        super().__init__(enabled and bool(token))
        self.token = token
        self.base_url = base_url.rstrip("/")

    def _method_url(self, method: str | None = None) -> str:
        method = method or self.send_method
        base = self.base_url
        for suffix in ("/sendMessage", "/sendFile"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        return f"{base}/{method}"

    def _url(self) -> str:
        return self._method_url()

    def _request(self, payload: dict) -> dict:
        return self._request_method(self.send_method, payload)

    def _request_method(self, method: str, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._method_url(method), data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    @staticmethod
    def _unwrap(payload: dict) -> dict:
        """Both Bale and Rubika wrap successful results (``data``/``result``)."""
        if not isinstance(payload, dict):
            return {}
        for key in ("data", "result"):
            value = payload.get(key)
            if isinstance(value, dict):
                return value
        return payload

    async def preflight(self, destination_external_id: str, operation_type: str,
                        has_caption: bool = False) -> PreflightResult:
        if not self.enabled:
            return PreflightResult(False, "FEATURE_DISABLED",
                                   f"{self.platform} adapter is disabled")
        if operation_type == "story":
            return PreflightResult(
                False, "STORY_NOT_SUPPORTED",
                f"{self.platform} has no public story API",
            )
        return PreflightResult(True)

    async def check_permission(self, destination_external_id: str) -> str:
        # The documented APIs do not expose a reliable permission query.
        # Fail closed: the manager must review before the first live send.
        return "unknown"

    async def send(self, request: "SendRequest") -> PublishResult:
        if request.operation_type == "story":
            return PublishResult(
                status="needs_manager_review",
                error_code="STORY_NOT_SUPPORTED",
                error_text=f"{self.platform} has no public story API",
            )
        if request.media_path is not None:
            return PublishResult(
                status="needs_manager_review",
                error_code="MEDIA_NOT_SUPPORTED",
                error_text=f"{self.platform} adapter supports text only in v1",
            )
        if not request.text.strip():
            return PublishResult(
                status="needs_manager_review",
                error_code="EMPTY_MESSAGE",
                error_text="cannot send an empty message",
            )
        try:
            payload = await asyncio.to_thread(
                self._request,
                {"chat_id": request.destination_external_id, "text": request.text},
            )
        except urllib.error.HTTPError as exc:
            return PublishResult(
                status="failed",
                error_code=f"{self.platform.upper()}_HTTP_{exc.code}",
                error_text=exc.read().decode("utf-8", "replace")[:500],
            )
        except Exception as exc:  # noqa: BLE001 - ambiguous network failure
            return PublishResult(
                status="unknown_result",
                error_code=f"{self.platform.upper()}_EXCEPTION",
                error_text=f"{type(exc).__name__}: {exc}",
            )
        body = self._unwrap(payload)
        return PublishResult(
            status="published",
            remote_id=str(body.get("message_id", "")),
        )


class BaleAdapter(_JSONBotAdapter):
    platform = "bale"

    def __init__(self, enabled: bool = False, token: str = "") -> None:
        super().__init__(
            enabled, token, f"https://tapi.bale.ai/business/bot{token}/sendMessage"
        )


class RubikaAdapter(_JSONBotAdapter):
    """Rubika Bot API v3: text, image/video files and 9:16 story cards.

    Rubika has no native Story method in the public Bot API, so a ``story``
    delivery is published as the prepared 9:16 image/video via ``sendFile`` to
    the selected channel. The card is generated by ``mpp.media.transformer``;
    the result is a real, visible post rather than a silent review item.
    """

    platform = "rubika"
    FILE_TYPES = {
        "image": "Image", "video": "Video", "audio": "Music",
        "voice": "Voice", "gif": "Gif",
    }

    def __init__(self, enabled: bool = False, token: str = "") -> None:
        super().__init__(enabled, token, f"https://botapi.rubika.ir/v3/{token}")

    async def preflight(self, destination_external_id: str, operation_type: str,
                        has_caption: bool = False) -> PreflightResult:
        if not self.enabled:
            return PreflightResult(False, "FEATURE_DISABLED",
                                   "Rubika adapter is disabled")
        if not str(destination_external_id).strip():
            return PreflightResult(False, "INVALID_DESTINATION",
                                   "Rubika chat_id is empty")
        return PreflightResult(True)

    async def check_permission(self, destination_external_id: str) -> str:
        """Ask ``getChat``; the Bot API itself is the permission source."""
        if not self.enabled:
            return "denied"
        try:
            payload = await asyncio.to_thread(
                self._request_method, "getChat",
                {"chat_id": str(destination_external_id)},
            )
        except urllib.error.HTTPError as exc:
            return "denied" if exc.code in (400, 401, 403, 404) else "unknown"
        except Exception:  # noqa: BLE001 - network failure is not a verdict
            log.debug(
                "preflight: getChat failed for chat %s", destination_external_id,
                exc_info=True,
            )
            return "unknown"
        status = str(payload.get("status") or "").upper()
        if status and status not in {"OK", "SUCCESS"}:
            return "denied"
        body = self._unwrap(payload)
        return "permitted" if body else "unknown"

    def _file_type(self, path: Path, mime: str) -> str:
        if mime.startswith("image/"):
            return "Image"
        if mime.startswith("video/"):
            return "Video"
        if mime.startswith("audio/"):
            return "Music"
        guessed = mimetypes.guess_type(path.name)[0] or ""
        if guessed.startswith("image/"):
            return "Image"
        if guessed.startswith("video/"):
            return "Video"
        if guessed.startswith("audio/"):
            return "Music"
        return "File"

    def _upload(self, path: Path, file_type: str) -> dict:
        payload = self._request_method("requestSendFile", {"type": file_type})
        body = self._unwrap(payload)
        upload_url = str(
            body.get("upload_url")
            or payload.get("upload_url")
            or ""
        )
        if not upload_url:
            raise RuntimeError(f"Rubika requestSendFile returned no upload_url: {payload}")
        boundary = "----MPP" + uuid.uuid4().hex
        data = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        chunks = [
            f"--{boundary}\r\n".encode(),
            (
                f'Content-Disposition: form-data; name="file"; '
                f'filename="{path.name}"\r\n'
            ).encode(),
            f"Content-Type: {mime}\r\n\r\n".encode(),
            data,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        request = urllib.request.Request(
            upload_url, data=b"".join(chunks),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read().decode("utf-8", "replace")
        try:
            uploaded = json.loads(raw)
        except ValueError:
            raise RuntimeError(f"Rubika upload returned non-JSON: {raw[:200]}")
        uploaded_body = self._unwrap(uploaded)
        file_id = str(
            uploaded_body.get("file_id")
            or uploaded.get("file_id")
            or ""
        )
        if not file_id:
            raise RuntimeError(f"Rubika upload returned no file_id: {raw[:300]}")
        return {"file_id": file_id, "file_type": file_type}

    async def send(self, request: "SendRequest") -> PublishResult:
        text = (request.caption or request.text or "").strip()
        try:
            if request.media_path is not None:
                path = Path(request.media_path)
                if not path.exists():
                    return PublishResult(
                        status="failed",
                        error_code="MEDIA_MISSING",
                        error_text=f"media file does not exist: {path}",
                    )
                file_type = self._file_type(path, request.mime_type)
                uploaded = await asyncio.to_thread(self._upload, path, file_type)
                payload = {
                    "chat_id": request.destination_external_id,
                    "file_id": uploaded["file_id"],
                }
                if text:
                    payload["text"] = text[:1024]
                response = await asyncio.to_thread(
                    self._request_method, "sendFile", payload
                )
            else:
                if not text:
                    return PublishResult(
                        status="needs_manager_review",
                        error_code="EMPTY_MESSAGE",
                        error_text="cannot send an empty message",
                    )
                response = await asyncio.to_thread(
                    self._request_method, "sendMessage",
                    {"chat_id": request.destination_external_id, "text": text},
                )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            return PublishResult(
                status="failed" if exc.code < 500 else "unknown_result",
                error_code=f"RUBIKA_HTTP_{exc.code}",
                error_text=detail,
            )
        except Exception as exc:  # noqa: BLE001 - ambiguous network failure
            return PublishResult(
                status="unknown_result",
                error_code="RUBIKA_EXCEPTION",
                error_text=f"{type(exc).__name__}: {exc}",
            )
        status = str(response.get("status") or "").upper()
        if status and status not in {"OK", "SUCCESS"}:
            return PublishResult(
                status="failed",
                error_code="RUBIKA_API_ERROR",
                error_text=json.dumps(response, ensure_ascii=False)[:500],
            )
        body = self._unwrap(response)
        return PublishResult(
            status="published",
            remote_id=str(body.get("message_id", "")),
        )
