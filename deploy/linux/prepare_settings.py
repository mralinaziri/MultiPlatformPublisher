#!/usr/bin/env python3
"""Patch config/settings.toml for the Linux server.

Usage:
    prepare_settings.py /opt/mpp/config/settings.toml                # direct
    prepare_settings.py --mode proxy \\
        --proxy-url socks5h://127.0.0.1:10808 \\
        /opt/mpp/config/settings.toml

direct (default): Telegram and the Worker are reached directly. This is the
normal mode for a server outside Iran: ``[proxy] enabled=false`` and
``[telegram] proxy_url=""``. The Windows tunnel (127.0.0.1:10808) is NOT
present on the server and must not be referenced there.

proxy: the server runs its own local SOCKS5/HTTP tunnel listener and every
Bot API call goes through it, fail-closed (``required=true``).

Only these keys change; comments and every other setting stay as they are.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urlparse

SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
KEY_RE = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(.*?)(\s*(#.*)?)$")


def _parse_proxy(proxy_url: str) -> dict[str, str]:
    raw = (proxy_url or "").strip()
    if not raw:
        raise ValueError("--proxy-url is required in proxy mode")
    if "://" not in raw:
        raw = "socks5h://" + raw
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    host = parsed.hostname or ""
    if not host or not parsed.port:
        raise ValueError(f"proxy URL needs host and port: {proxy_url!r}")
    if scheme in {"socks5", "socks5h"}:
        kind, port = "socks5", parsed.port
    elif scheme in {"http", "https"}:
        kind, port = "http", parsed.port
    else:
        raise ValueError(
            f"unsupported proxy scheme {scheme!r} (use socks5:// or http://)"
        )
    return {"url": raw, "kind": kind, "host": host, "port": str(port)}


def patch_settings(text: str, mode: str = "direct", proxy_url: str = "") -> str:
    """Return settings text with the server proxy keys rewritten."""
    if mode not in {"direct", "proxy"}:
        raise ValueError("mode must be 'direct' or 'proxy'")
    if mode == "proxy":
        info = _parse_proxy(proxy_url)
        updates = {
            ("telegram", "proxy_url"): '""',
            ("telegram", "require_vpn_isolation"): "false",
            ("proxy", "enabled"): "true",
            ("proxy", "required"): "true",
            ("proxy", "type"): f'"{info["kind"]}"',
            ("proxy", "host"): f'"{info["host"]}"',
            ("proxy", "socks_port" if info["kind"] == "socks5" else "http_port"):
                info["port"],
        }
    else:
        updates = {
            ("telegram", "proxy_url"): '""',
            ("telegram", "require_vpn_isolation"): "false",
            ("proxy", "enabled"): "false",
            ("proxy", "required"): "false",
        }

    lines = text.splitlines()
    section = ""
    applied: set[tuple[str, str]] = set()
    out: list[str] = []
    for line in lines:
        match = SECTION_RE.match(line)
        if match:
            section = match.group(1).strip()
            out.append(line)
            continue
        key_match = KEY_RE.match(line)
        if key_match and (section, key_match.group(2)) in updates:
            key = key_match.group(2)
            indent, _, eq, _value, _space, _comment = key_match.groups()
            new_line = f"{indent}{key}{eq}{updates[(section, key)]}"
            out.append(new_line)
            applied.add((section, key))
            continue
        out.append(line)

    missing = [pair for pair in updates if pair not in applied]
    for sec, key in missing:
        try:
            header = next(
                i for i, line in enumerate(out)
                if (m := SECTION_RE.match(line)) and m.group(1).strip() == sec
            )
        except StopIteration:
            out.extend(["", f"[{sec}]", f"{key} = {updates[(sec, key)]}"])
            continue
        end = len(out)
        for i in range(header + 1, len(out)):
            if SECTION_RE.match(out[i]):
                end = i
                break
        out.insert(end, f"{key} = {updates[(sec, key)]}")
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def main(argv: list[str]) -> int:
    args = argv[1:]
    mode = "direct"
    proxy_url = ""
    path: Path | None = None
    while args:
        arg = args.pop(0)
        if arg == "--mode":
            if not args:
                print("--mode needs a value", file=sys.stderr)
                return 2
            mode = args.pop(0)
        elif arg == "--proxy-url":
            if not args:
                print("--proxy-url needs a value", file=sys.stderr)
                return 2
            proxy_url = args.pop(0)
        elif arg.startswith("-"):
            print(f"unknown option: {arg}", file=sys.stderr)
            return 2
        elif path is None:
            path = Path(arg)
        else:
            print(f"unexpected argument: {arg}", file=sys.stderr)
            return 2
    if path is None:
        print(
            f"usage: {Path(argv[0]).name} [--mode direct|proxy] "
            "[--proxy-url socks5h://127.0.0.1:10808] config/settings.toml",
            file=sys.stderr,
        )
        return 2
    if not path.is_file():
        print(f"error: file not found: {path}", file=sys.stderr)
        return 1
    text = path.read_text(encoding="utf-8")
    try:
        updates_text = patch_settings(text, mode=mode, proxy_url=proxy_url)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    path.write_text(updates_text, encoding="utf-8")
    if mode == "proxy":
        print(f"{path}: proxy mode enabled through {_parse_proxy(proxy_url)['url']}")
    else:
        print(f"{path}: direct mode (proxy disabled, proxy_url empty)")
    print("restart the service after this change: sudo systemctl restart mpp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
