from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from .auth import sign_headers

log = logging.getLogger(__name__)

# A transport is `(method, path, body, headers) -> parsed json dict`.
# Tests inject one so the suite never opens a socket.
Transport = Callable[[str, str, bytes, dict[str, str]], dict[str, Any]]


class CloudClientError(RuntimeError):
    """The cloud layer answered with an error or was unreachable."""


class CloudClient:
    def __init__(
        self,
        base_url: str,
        engine_id: str,
        secret: str,
        *,
        admin_token: str = "",
        timeout: float = 15.0,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.engine_id = engine_id
        self.secret = secret
        self.admin_token = admin_token
        self.timeout = max(3.0, float(timeout))
        self.transport = transport

    # ---------------------------------------------------------------- transport

    def _http(
        self, method: str, path: str, body: bytes, headers: dict[str, str]
    ) -> dict[str, Any]:
        if not self.base_url:
            raise CloudClientError("cloud base_url is not configured")
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=body, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise CloudClientError(
                f"{path} failed with HTTP {exc.code}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise CloudClientError(f"{path} unreachable: {exc.reason}") from exc
        except OSError as exc:
            raise CloudClientError(f"{path} failed: {exc}") from exc
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise CloudClientError(f"{path} returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise CloudClientError(f"{path} returned an unexpected payload")
        return payload

    def _call(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        headers = sign_headers(self.secret, self.engine_id, method, path, body)
        send = self.transport or self._http
        answer = send(method, path, body, headers)
        if not isinstance(answer, dict):
            raise CloudClientError(f"{path} returned an unexpected payload")
        if answer.get("ok") is False:
            raise CloudClientError(str(answer.get("error") or f"{path} refused"))
        return answer

    # ------------------------------------------------------------------ engine

    def heartbeat(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", "/engine/heartbeat", payload)

    def sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", "/engine/sync", payload)

    def claim(self, limit: int = 10) -> dict[str, Any]:
        return self._call("POST", "/engine/claim", {"limit": int(limit)})

    def result(
        self,
        job_id: str,
        state: str,
        result: dict[str, Any] | None = None,
        error: str = "",
    ) -> dict[str, Any]:
        return self._call(
            "POST",
            "/engine/result",
            {
                "job_id": str(job_id),
                "state": str(state),
                "result": result or {},
                "error": str(error or "")[:400],
            },
        )

    # ------------------------------------------------------------------- admin

    def health(self) -> dict[str, Any]:
        """Public Worker liveness probe (no signature, no token)."""
        send = self.transport or self._http
        return send("GET", "/health", b"", {"content-type": "application/json"})

    def infra(self, *, transport: Transport | None = None) -> dict[str, Any]:
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {self.admin_token}",
        }
        send = transport or self.transport or self._http
        return send("GET", "/api/infra", b"", headers)
