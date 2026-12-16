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

# Cloudflare's edge answers the default urllib user agent with HTTP 403
# (error 1010), so every call identifies itself explicitly.
USER_AGENT = "MPP-Hybrid/3.0 (+windows-engine)"


class CloudClientError(RuntimeError):
    """The cloud layer answered with an error or was unreachable."""


def direct_opener() -> urllib.request.OpenerDirector:
    """An opener that never uses the machine's configured proxy.

    Windows keeps a system HTTP(S) proxy in the registry and urllib honours it
    silently. The owner's tunnel client points that proxy at a loopback port, so
    when the tunnel is down every cloud call failed with "connection refused"
    and the Worker saw the engine as offline while Telegram still answered.
    The Worker is a public HTTPS endpoint, so cloud traffic must stay direct.
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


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
        proxy_url: str = "",
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.engine_id = engine_id
        self.secret = secret
        self.admin_token = admin_token
        self.timeout = max(3.0, float(timeout))
        self.transport = transport
        self._direct = direct_opener()
        # Optional last-resort route. When the machine's DNS cannot resolve the
        # Worker (filtered network), the same SOCKS listener the Bot API uses
        # resolves the name itself. Only an explicitly configured proxy is
        # used here: the Windows system proxy must never shape cloud traffic.
        self.proxy_url = ""
        self._proxy: urllib.request.OpenerDirector | None = None
        self.last_route = "direct"
        if (proxy_url or "").strip():
            try:
                from ..platforms.proxy import build_opener, normalize_proxy_url

                self.proxy_url = normalize_proxy_url(proxy_url)
                self._proxy = build_opener(self.proxy_url)
            except Exception:  # noqa: BLE001 - direct stays the normal route
                log.warning("cloud proxy URL is not usable; cloud calls stay direct")
                self.proxy_url = ""
                self._proxy = None

    # ---------------------------------------------------------------- transport

    def _http(
        self, method: str, path: str, body: bytes, headers: dict[str, str]
    ) -> dict[str, Any]:
        if not self.base_url:
            raise CloudClientError("cloud base_url is not configured")
        headers = {"user-agent": USER_AGENT, **headers}
        request = urllib.request.Request(
            f"{self.base_url}{path}", data=body, headers=headers, method=method
        )
        try:
            with self._direct.open(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", "replace")
            self.last_route = "direct"
        except urllib.error.HTTPError as exc:
            # The edge answered: a retry through a proxy cannot change that.
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise CloudClientError(
                f"{path} failed with HTTP {exc.code}: {detail}"
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raw = self._read_via_proxy(request, path, exc)
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise CloudClientError(f"{path} returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise CloudClientError(f"{path} returned an unexpected payload")
        return payload

    def _read_via_proxy(
        self,
        request: urllib.request.Request,
        path: str,
        direct_error: BaseException,
    ) -> str:
        """Retry one failed request through the configured proxy, if any."""
        direct_reason = getattr(direct_error, "reason", direct_error)
        if self._proxy is None:
            raise CloudClientError(f"{path} unreachable: {direct_reason}") from direct_error
        try:
            with self._proxy.open(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise CloudClientError(
                f"{path} failed with HTTP {exc.code}: {detail}"
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            proxy_reason = getattr(exc, "reason", exc)
            raise CloudClientError(
                f"{path} unreachable (direct: {direct_reason}; proxy: {proxy_reason})"
            ) from exc
        self.last_route = "proxy"
        log.info("cloud %s reached through the configured proxy", path)
        return raw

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

    def claim(self, limit: int = 10, wait_seconds: float = 0.0) -> dict[str, Any]:
        """Claim a batch; the edge may hold the call for ``wait_seconds``.

        A held claim is one request that answers as soon as work arrives, which
        costs far fewer Worker requests than polling every second.
        """
        return self._call(
            "POST",
            "/engine/claim",
            {"limit": int(limit), "wait_seconds": round(float(wait_seconds), 1)},
        )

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

    def _admin_headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "user-agent": USER_AGENT,
            "authorization": f"Bearer {self.admin_token}",
        }

    def infra(self, *, transport: Transport | None = None) -> dict[str, Any]:
        send = transport or self.transport or self._http
        return send("GET", "/api/infra", b"", self._admin_headers())

    def admin_post(
        self, path: str, payload: dict[str, Any], *, transport: Transport | None = None
    ) -> dict[str, Any]:
        """Owner-only POST (e.g. registering the webhooks from the cloud side)."""
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        send = transport or self.transport or self._http
        return send("POST", path, body, self._admin_headers())
