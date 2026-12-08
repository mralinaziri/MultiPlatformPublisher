from __future__ import annotations

import json
import logging
import platform
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

VPN_KEYWORDS = ("tap", "wintun", "openvpn", "wireguard", "vpn")


@dataclass(frozen=True)
class RouteProbe:
    dc_ip: str
    interface: str | None
    interface_index: int | None
    next_hop: str | None
    verdict: str  # via_vpn | via_physical | unknown


def _powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


def _ps_json(command: str) -> object:
    ps = _powershell()
    if not ps:
        raise RuntimeError("PowerShell not found")
    proc = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=60, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"PowerShell exit {proc.returncode}")
    raw = proc.stdout.strip()
    return json.loads(raw) if raw else []


def list_adapters() -> list[dict]:
    if platform.system() != "Windows":
        return []
    data = _ps_json(
        "Get-NetAdapter -IncludeHidden | Select-Object Name,InterfaceDescription,"
        "Status,ifIndex | ConvertTo-Json -Compress"
    )
    if isinstance(data, dict):
        data = [data]
    return data


def vpn_adapter_indexes(adapters: list[dict] | None = None) -> set[int]:
    adapters = adapters if adapters is not None else list_adapters()
    indexes: set[int] = set()
    for adapter in adapters:
        text = f"{adapter.get('Name', '')} {adapter.get('InterfaceDescription', '')}".lower()
        if any(keyword in text for keyword in VPN_KEYWORDS):
            index = adapter.get("ifIndex")
            if index is not None:
                indexes.add(int(index))
    return indexes


def find_route(ip: str) -> dict:
    if platform.system() != "Windows":
        return {}
    data = _ps_json(
        f"Find-NetRoute -RemoteIPAddress {ip} | Select-Object "
        "IPAddress,InterfaceIndex,InterfaceAlias,NextHop | ConvertTo-Json -Compress"
    )
    if isinstance(data, list):
        data = data[0] if data else {}
    return data


def probe(dc_ips: tuple[str, ...]) -> list[RouteProbe]:
    """Read-only route probe. Never changes routes, adapters or firewall."""
    if platform.system() != "Windows":
        return [RouteProbe(ip, None, None, None, "unknown") for ip in dc_ips]

    indexes = vpn_adapter_indexes()
    results: list[RouteProbe] = []
    for ip in dc_ips:
        try:
            route = find_route(ip)
        except Exception as exc:  # noqa: BLE001 - report as unknown
            log.warning("route probe failed for %s: %s", ip, exc)
            route = {}
        idx = route.get("InterfaceIndex")
        if idx is None:
            verdict = "unknown"
        else:
            verdict = "via_vpn" if int(idx) in indexes else "via_physical"
        results.append(
            RouteProbe(
                dc_ip=ip,
                interface=route.get("InterfaceAlias"),
                interface_index=int(idx) if idx is not None else None,
                next_hop=route.get("NextHop"),
                verdict=verdict,
            )
        )
    return results


def telegram_dc_validator(dc_ips: tuple[str, ...]) -> Callable[[], bool]:
    def _validate() -> bool:
        results = probe(dc_ips)
        if platform.system() != "Windows":
            return True
        return all(r.verdict == "via_vpn" for r in results)

    return _validate


class KillSwitch:
    """Caches the validator result for a short interval."""

    def __init__(self, validator: Callable[[], bool] | None = None,
                 interval_seconds: float = 60.0) -> None:
        self.validator = validator
        self.interval_seconds = interval_seconds
        self._last_ok = True
        self._last_check = 0.0

    def is_safe(self) -> bool:
        if self.validator is None:
            return True
        now = time.monotonic()
        if now - self._last_check < self.interval_seconds:
            return self._last_ok
        try:
            ok = bool(self.validator())
        except Exception:  # noqa: BLE001 - fail closed
            log.debug("is_safe: ignored error", exc_info=True)
            ok = False
        self._last_ok = ok
        self._last_check = now
        if not ok:
            log.error("kill switch engaged: Telegram path is not isolated")
        return ok
