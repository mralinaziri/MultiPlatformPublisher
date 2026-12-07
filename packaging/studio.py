"""Entry point of the standalone MPP Studio build.

    python -m PyInstaller --noconfirm --clean packaging/studio.spec

The frozen app keeps config/, data/ and logs/ next to MPP-Studio.exe, so an
installation under %LOCALAPPDATA% is writable without administrator rights.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import traceback
from pathlib import Path

log = logging.getLogger("mpp.studio.entry")


def _service_root() -> Path | None:
    """The installed main app's data root, when it is the real one."""
    local = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    if not local:
        return None
    candidate = Path(local) / "MultiPlatformPublisher"
    if (candidate / "config" / "settings.toml").exists():
        return candidate
    return None


def app_root() -> Path:
    """Where config/, data/ and logs/ live for this process.

    Studio is installed separately from the service, so its own folder holds an
    empty database. Read the installed service instead: the console must show
    the owner's real bots, customers and queue, and ``MPP_ROOT`` still wins for
    a portable copy or a test.
    """
    override = os.environ.get("MPP_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        service = _service_root()
        if service is not None:
            return service
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _example_config(root: Path) -> Path | None:
    bundle = getattr(sys, "_MEIPASS", "")
    candidates = [root / "config" / "settings.example.toml"]
    if bundle:
        candidates.append(Path(bundle) / "config" / "settings.example.toml")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _ensure_tools(root: Path) -> None:
    bundle = Path(getattr(sys, "_MEIPASS", "")) / "tools"
    target = root / "tools"
    if not bundle.is_dir():
        return
    try:
        for source in bundle.iterdir():
            destination = target / source.name
            if source.is_dir():
                if destination.is_dir() and any(destination.rglob("*.exe")):
                    continue
                shutil.copytree(source, destination, dirs_exist_ok=True)
            elif not destination.exists():
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
    except OSError:  # a read-only install dir must not stop the app
        pass


def _fatal(message: str) -> None:
    try:
        (app_root() / "logs").mkdir(parents=True, exist_ok=True)
        (app_root() / "logs" / "studio-startup-error.log").write_text(
            message, encoding="utf-8"
        )
    except OSError:
        pass
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        application = QApplication.instance() or QApplication(sys.argv)
        box = QMessageBox()
        box.setWindowTitle("MPP Studio — خطا")
        box.setText("برنامه اجرا نشد.")
        box.setInformativeText(message[-1500:])
        box.setIcon(QMessageBox.Critical)
        box.exec()
        del application
    except Exception:
        log.debug("fallback error dialog failed", exc_info=True)


def main() -> int:
    for name in ("stdout", "stderr"):
        try:
            getattr(sys, name).reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            log.debug("stream reconfigure failed", exc_info=True)
    root = app_root()
    os.environ["MPP_ROOT"] = str(root)
    _ensure_tools(root)
    try:
        from mpp.app import App
        from mpp.config import load_config
        from mpp.studio import run

        cfg_path = root / "config" / "settings.toml"
        if not cfg_path.exists():
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            example = _example_config(root)
            if example is not None:
                cfg_path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        config = load_config(cfg_path, root=root)
        app = App(config)
        app.init_defaults()
        # A persisted "armed" decision means the owner already approved real
        # publication; opening Studio is the same explicit act as launching the
        # Tk panel, so the engine may actually send instead of sitting blocked.
        app.live_confirmed = bool(app.state.is_first_run_armed())
        try:
            return run(app)
        finally:
            try:
                app.scheduler.request_stop()
            except Exception:
                log.debug("scheduler stop failed", exc_info=True)
            # The window already shut the app down through its tray/close path.
            if not getattr(app, "_closed", False):
                app.close()
    except Exception:  # noqa: BLE001 - report instead of a silent crash
        _fatal("برنامه اجرا نشد:\n\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
