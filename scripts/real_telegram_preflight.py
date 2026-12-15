"""Read-only preflight for a real Telegram test (no Telegram API calls).

Checks everything that can be verified locally before the owner allows real
Bot API traffic (T-106) and turns on the tunnel (T-108):

* database schema version and row counts (opened read-only);
* queue state and stop switches (counts only, no message content);
* config presence (never prints token values or credentials);
* local proxy / tunnel listener ports;
* Windows autostart task and installed vs repository build dates;
* ffmpeg / yt-dlp availability for the downloader;
* hub ``exam_url`` is set or empty.

Usage::

    .venv\\Scripts\\python.exe scripts/real_telegram_preflight.py
    .venv\\Scripts\\python.exe scripts/real_telegram_preflight.py --json

Exit code 0 when every required local check passes, 1 when one is blocked.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mpp.database.migrations import SCHEMA_VERSION  # noqa: E402

LOCAL_APP = Path(os.environ.get("LOCALAPPDATA", "")) / "MultiPlatformPublisher"
REPO_DB = ROOT / "data" / "mpp.db"


def _port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _task_exists(name: str) -> bool:
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(
            ["schtasks", "/Query", "/TN", name],
            capture_output=True, text=True, timeout=10,
        )
        return out.returncode == 0
    except Exception:  # noqa: BLE001 - preflight never crashes on a probe
        return False


def _host_port(url: str) -> tuple[str, int] | None:
    """Parse host/port from a proxy URL without returning credentials."""
    value = str(url or "").strip()
    if not value:
        return None
    from urllib.parse import urlparse

    if "://" not in value:
        value = "http://" + value
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if not parsed.hostname:
        return None
    return parsed.hostname, int(parsed.port or 0)


def _load_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except Exception:  # noqa: BLE001 - an unreadable config is reported, not raised
        return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--db", default="")
    args = parser.parse_args()

    db_path = Path(args.db) if args.db else (LOCAL_APP / "data" / "mpp.db")
    if not db_path.is_file():
        db_path = REPO_DB

    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "required": required, "detail": detail})

    add("database_exists", db_path.is_file(), str(db_path))
    db_info: dict = {}
    if db_path.is_file():
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        try:
            cur = conn.cursor()
            version = int(cur.execute("select max(version) from schema_migrations").fetchone()[0])
            add("schema_version", version >= SCHEMA_VERSION, f"{version} (expected >= {SCHEMA_VERSION})")
            tables = {
                r[0] for r in cur.execute("select name from sqlite_master where type='table'")
            }
            counts = {}
            for table in (
                "destinations", "deliveries", "coop_groups", "coop_bots",
                "coop_tasks", "bot_group_memberships", "membership_checks",
                "membership_events", "accounts", "messages",
            ):
                if table in tables:
                    counts[table] = int(cur.execute(f"select count(*) from {table}").fetchone()[0])
            db_info["counts"] = counts
            db_info["tables"] = len(tables)
            if "deliveries" in tables:
                db_info["delivery_status"] = {
                    str(r[0]): int(r[1])
                    for r in cur.execute("select status, count(*) from deliveries group by status")
                }
            if "destinations" in tables:
                db_info["destinations_enabled"] = int(
                    cur.execute("select count(*) from destinations where enabled = 1").fetchone()[0]
                )
                db_info["destinations_blocked"] = int(
                    cur.execute(
                        "select count(*) from destinations where blocked_at is not null"
                    ).fetchone()[0]
                )
            if "settings" in tables:
                flags = {}
                for key in ("forwarding_paused", "global_stop"):
                    row = cur.execute(
                        "select value_json from settings where key = ?", (key,)
                    ).fetchone()
                    flags[key] = row[0] if row else None
                db_info["stop_switches"] = flags
            if "hub_content" in tables:
                row = cur.execute(
                    "select length(value) from hub_content where key = 'exam_url'"
                ).fetchone()
                db_info["exam_url"] = "empty" if (row is None or not row[0]) else "set"
            if "membership_checks" in tables:
                db_info["membership_check_answers"] = {
                    str(r[0]): int(r[1])
                    for r in cur.execute(
                        "select answer_status, count(*) from membership_checks "
                        "group by answer_status"
                    )
                    if r[0]
                } if "answer_status" in {
                    c[1] for c in cur.execute("PRAGMA table_info(membership_checks)")
                } else {}
        finally:
            conn.close()

    config_path = LOCAL_APP / "config" / "settings.toml"
    if not config_path.is_file():
        config_path = ROOT / "config" / "settings.toml"
    config = _load_toml(config_path)
    telegram = config.get("telegram", {}) if isinstance(config.get("telegram"), dict) else {}
    proxy_url = telegram.get("proxy_url", "")
    hp = _host_port(str(proxy_url))
    add(
        "telegram_proxy_configured",
        hp is not None,
        f"host={hp[0]} port={hp[1]}" if hp else "not set",
    )
    if hp:
        add(
            "telegram_proxy_listener",
            _port_open(hp[0], hp[1]),
            f"{hp[0]}:{hp[1]} " + ("open" if _port_open(hp[0], hp[1]) else "closed"),
        )
    add("tunnel_10808_listener", _port_open("127.0.0.1", 10808), "127.0.0.1:10808")
    add("autostart_task", _task_exists("MPP-Autostart"), "schtasks /TN MPP-Autostart")

    installed_exe = LOCAL_APP / "mpp.exe"
    repo_exe = ROOT / "dist" / "MPP" / "mpp.exe"
    def _mtime(path: Path) -> str:
        if not path.is_file():
            return "missing"
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    add(
        "installed_build_current",
        installed_exe.is_file() and repo_exe.is_file()
        and installed_exe.stat().st_mtime >= repo_exe.stat().st_mtime,
        f"installed={_mtime(installed_exe)} repo_dist={_mtime(repo_exe)}",
    )

    add("ffmpeg", bool(shutil.which("ffmpeg") or (ROOT / "tools" / "ffmpeg" / "bin").exists()), "for /mp3 conversion", required=False)
    try:
        import yt_dlp  # noqa: F401
        ytdlp_ok = True
    except Exception:  # noqa: BLE001
        ytdlp_ok = False
    add("yt_dlp", ytdlp_ok, "optional site downloader", required=False)

    failed = [c for c in checks if c["required"] and not c["ok"]]
    report = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "db": db_info,
        "checks": checks,
        "ready_for_real_test": not failed,
        "blocked_by": [c["name"] for c in failed],
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"database: {db_path}")
        print(f"tables={db_info.get('tables')} counts={db_info.get('counts')}")
        print(f"delivery_status={db_info.get('delivery_status')}")
        print(f"stop_switches={db_info.get('stop_switches')} exam_url={db_info.get('exam_url')}")
        for c in checks:
            mark = "PASS" if c["ok"] else ("FAIL" if c["required"] else "WARN")
            print(f"[{mark}] {c['name']}: {c['detail']}")
        print("READY_FOR_REAL_TEST=" + ("YES" if report["ready_for_real_test"] else "NO"))
        if failed:
            print("BLOCKED_BY=" + ",".join(c["name"] for c in failed))
    return 0 if report["ready_for_real_test"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
