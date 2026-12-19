#!/usr/bin/env python3
"""Build ``mpp-server-bundle.tar.gz`` on the Windows PC for the Linux server.

The archive contains:
    app/                 project source (no .git, .venv, build output, tests)
    app/data/mpp.db      consistent SQLite copy (online backup API)
    app/data/media, branding, ops, receipts, engine-id.txt
    app/config/settings.toml
    app/.env             cloud secrets from the live install (if present)

It deliberately does NOT contain:
    data/keys/master.key (DPAPI-bound to Windows; use `mpp key-export`)
    data/backups, *.bak*, logs, old binaries, engine-alive.json

Usage (from the repo, on the Windows PC):
    .venv/Scripts/python.exe scripts/linux/make_server_bundle.py
    .venv/Scripts/python.exe scripts/linux/make_server_bundle.py \\
        --live-root "C:/Users/ali/AppData/Local/MultiPlatformPublisher" \\
        --out mpp-server-bundle.tar.gz --with-tunnel

Never print secret values; only paths and sizes are reported.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "build", "dist", "cloud", "saas", "archive",
    "tests", "screenshots", "reports", "PROJECT_AUDIT_REPORT",
    ".pytest_cache", ".ruff_cache", ".mypy_cache", "mpp.egg-info",
    ".github", ".freebuff", ".claude", "node_modules", "__pycache__",
    # Tunnel cores are platform binaries and are never needed for direct mode.
    "tools", ".cloud-attachments", ".githooks",
}
EXCLUDED_DIR_PREFIXES = ("_pre_fix_snapshot",)
EXCLUDED_SUFFIXES = (
    ".zip", ".exe", ".msi", ".db", ".db-wal", ".db-shm", ".sqlite",
    ".sqlite3", ".enc", ".session", ".log", ".pyc", ".pyo", ".bak", ".old",
)
EXCLUDED_FILES = {"mpp.exe.old", "MultiPlatformPublisher.exe.old", "groups.html"}
# The panel (Pterodactyl) profile keeps only what the engine needs at runtime:
# 512 MB RAM and a 1 GB disk leave no room for tests, docs, assets or tools.
PANEL_EXTRA_DIRS = {"docs", "assets", "scripts", "packaging"}
# Desktop/Studio code is never imported by `mpp serve`; keep it out of the
# panel archive to save disk and upload time. The web console uses
# mpp/admin/assets, so that folder stays.
PANEL_EXCLUDED_DIR_PATHS = {"mpp/studio"}
PANEL_EXCLUDED_FILES = {"mpp/admin/desktop.py"}
LIVE_DATA_DIRS = ("media/storage", "branding", "ops", "receipts")
LIVE_DATA_FILES = ("engine-id.txt",)


def default_live_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "MultiPlatformPublisher"
    return Path.home() / "MultiPlatformPublisher"


def _skip_source_file(name: str) -> bool:
    if name in {".env"} or name in EXCLUDED_FILES:
        return True
    lowered = name.lower()
    if lowered.startswith(".env.") and lowered != ".env.example":
        return True
    if name.startswith(".") and name != ".env.example":
        return True
    if any(lowered.endswith(suffix) for suffix in EXCLUDED_SUFFIXES):
        return True
    return lowered.endswith((".key", ".pem", ".pfx", ".p12"))


def copy_source(source: Path, dest: Path, panel: bool = False) -> int:
    """Copy the project source tree without private/build/local-state files."""
    count = 0
    for current, dirs, files in os.walk(source):
        current_path = Path(current)
        relative = current_path.relative_to(source)
        dirs[:] = sorted(
            name for name in dirs
            if name not in EXCLUDED_DIRS
            and not name.startswith(EXCLUDED_DIR_PREFIXES)
        )
        if relative == Path("."):
            # Never ship the local data/, logs/, backups/ or config secrets.
            dirs[:] = [name for name in dirs if name not in {"data", "logs", "backups"}]
            if panel:
                dirs[:] = [name for name in dirs if name not in PANEL_EXTRA_DIRS]
        if relative == Path("config"):
            dirs[:] = [name for name in dirs if name != "proxy"]
        if panel and relative.as_posix() in PANEL_EXCLUDED_DIR_PATHS:
            continue
        target_dir = dest / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(files):
            if relative == Path("config") and name == "settings.toml":
                continue
            if panel and (relative / name).as_posix() in PANEL_EXCLUDED_FILES:
                continue
            if panel and relative == Path(".") and (
                name.lower().endswith((".md", ".spec")) or name == "LICENSE"
            ):
                continue
            if _skip_source_file(name):
                continue
            src = current_path / name
            if not src.is_file() or src.is_symlink():
                continue
            shutil.copy2(src, target_dir / name)
            count += 1
    return count


def backup_sqlite(source_db: Path, target_db: Path) -> None:
    """Consistent copy of a live SQLite database (WAL-safe)."""
    target_db.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source_db), timeout=30)
    try:
        dst = sqlite3.connect(str(target_db))
        try:
            src.backup(dst)
            dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            dst.close()
    finally:
        src.close()


def copy_live_state(live_root: Path, app_dir: Path, with_tunnel: bool) -> list[str]:
    notes: list[str] = []
    data_src = live_root / "data"
    data_dst = app_dir / "data"
    source_db = data_src / "mpp.db"
    if not source_db.is_file():
        raise SystemExit(f"live database not found: {source_db}")
    backup_sqlite(source_db, data_dst / "mpp.db")
    notes.append(f"database -> app/data/mpp.db ({source_db.stat().st_size} bytes source)")

    for relative in LIVE_DATA_DIRS:
        src = data_src / relative
        if src.is_dir():
            shutil.copytree(src, data_dst / relative, dirs_exist_ok=True)
            notes.append(f"directory -> app/data/{relative}")
    for name in LIVE_DATA_FILES:
        src = data_src / name
        if src.is_file():
            (data_dst).mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, data_dst / name)
            notes.append(f"file -> app/data/{name}")

    settings = live_root / "config" / "settings.toml"
    if settings.is_file():
        target = app_dir / "config" / "settings.toml"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(settings, target)
        notes.append("config -> app/config/settings.toml")
    else:
        notes.append("WARNING: config/settings.toml was not found in the live root")

    if with_tunnel and (live_root / "config" / "proxy").is_dir():
        shutil.copytree(
            live_root / "config" / "proxy", app_dir / "config" / "proxy",
            dirs_exist_ok=True,
        )
        notes.append("tunnel profile -> app/config/proxy (contains a secret)")

    env = live_root / ".env"
    if env.is_file():
        shutil.copy2(env, app_dir / ".env")
        notes.append("secrets -> app/.env (contains Cloudflare secrets)")
    else:
        notes.append("WARNING: .env was not found in the live root")
    return notes


def apply_direct_settings(project_root: Path, settings_path: Path) -> None:
    """Rewrite the staged settings for a server outside Iran (no proxy)."""
    module_path = project_root / "deploy" / "linux" / "prepare_settings.py"
    spec = importlib.util.spec_from_file_location("mpp_prepare_settings", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    text = settings_path.read_text(encoding="utf-8")
    settings_path.write_text(
        module.patch_settings(text, mode="direct"), encoding="utf-8"
    )


def build_bundle(
    project_root: Path,
    live_root: Path,
    out_path: Path,
    *,
    with_tunnel: bool = False,
    profile: str = "full",
) -> dict[str, object]:
    if profile not in {"full", "panel"}:
        raise SystemExit(f"unknown profile: {profile}")
    if not (project_root / "mpp" / "cli.py").is_file():
        raise SystemExit(f"not a project root: {project_root}")
    if not (live_root / "data" / "mpp.db").is_file():
        raise SystemExit(f"live database not found under {live_root}")
    out_path = Path(out_path)
    if out_path.exists():
        out_path.unlink()
    with tempfile.TemporaryDirectory(prefix="mpp-bundle-") as temp:
        panel = profile == "panel"
        app_dir = Path(temp) / "app"
        app_dir.mkdir(parents=True)
        files = copy_source(project_root, app_dir, panel=panel)
        notes = copy_live_state(live_root, app_dir, with_tunnel and not panel)
        if panel:
            settings = app_dir / "config" / "settings.toml"
            if settings.is_file():
                apply_direct_settings(project_root, settings)
                notes.append("settings -> direct mode for the server (proxy off)")
            if not (app_dir / "deploy" / "panel" / "start-panel.sh").is_file():
                raise SystemExit("deploy/panel/start-panel.sh is missing from the source tree")
        elif not (app_dir / "deploy" / "linux" / "install.sh").is_file():
            raise SystemExit("deploy/linux/install.sh is missing from the source tree")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(out_path, "w:gz") as archive:
            for entry in sorted(app_dir.rglob("*")):
                arcname = "app/" + entry.relative_to(app_dir).as_posix()
                archive.add(entry, arcname=arcname, recursive=False)
        return {
            "out": str(out_path),
            "bytes": out_path.stat().st_size,
            "source_files": files,
            "notes": notes,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-root", default=str(PROJECT_ROOT))
    parser.add_argument("--live-root", default=str(default_live_root()))
    parser.add_argument("--out", default="mpp-server-bundle.tar.gz")
    parser.add_argument(
        "--with-tunnel",
        action="store_true",
        help="include config/proxy (owner tunnel profile; contains a secret)",
    )
    parser.add_argument(
        "--profile",
        choices=("full", "panel"),
        default="full",
        help="panel = slim bundle for a Pterodactyl panel (no docs/tests/scripts, direct settings)",
    )
    args = parser.parse_args(argv)
    result = build_bundle(
        Path(args.project_root),
        Path(args.live_root),
        Path(args.out),
        with_tunnel=bool(args.with_tunnel),
        profile=args.profile,
    )
    print(f"bundle: {result['out']}")
    print(f"size  : {int(result['bytes']) / (1024 * 1024):.1f} MB")
    print(f"profile: {args.profile}")
    print(f"source files: {result['source_files']}")
    for note in result["notes"]:
        print(f"  {note}")
    print("next  : create the key escrow on this PC: python -m mpp key-export mpp-key-escrow.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
