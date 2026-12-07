# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: the standalone MPP Studio desktop app (PySide6).

Build with:
    python -m PyInstaller --noconfirm --clean packaging/studio.spec
"""

from pathlib import Path

ROOT = Path(SPECPATH).parent

HIDDEN = [
    "telethon",
    "telethon.sync",
    "socks",
    "sqlalchemy.dialects.sqlite",
    "mpp.tunnel",
    "mpp.tunnel.probe",
    "mpp.platforms.telegram.user_adapter",
    "mpp.dashboard",
    "mpp.platforms.account_groups",
    "mpp.platforms.telegram_joiner",
    "mpp.platforms.telegram_session",
    "mpp.platforms.session_manager",
    "mpp.platforms.contract",
    "mpp.platforms.engines",
    "mpp.routes",
    "mpp.media.transformer",
    "mpp.ai",
    "mpp.ai.assistant",
    "mpp.ai.quota",
    "mpp.ai.support",
    "mpp.ai.transport",
    "httpx",
    "httpcore",
    "anyio",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFilter",
    "PIL.ImageFont",
    "PIL.ImageOps",
    # The Studio shell imports these lazily through the page registry.
    "mpp.studio",
    "mpp.studio.app",
    "mpp.studio.context",
    "mpp.studio.formatting",
    "mpp.studio.icons",
    "mpp.studio.pages",
    "mpp.studio.theme",
    "mpp.studio.widgets",
    "mpp.studio.window",
    # Imported lazily by App.__init__ (the always-on cloud engine).
    "mpp.hybrid",
    "mpp.hybrid.auth",
    "mpp.hybrid.client",
    "mpp.hybrid.engine",
    "mpp.hybrid.jobs",
    "mpp.hybrid.service",
    # Lazily imported desktop pages that show the cloud layer.
    "mpp.admin.desktop",
]
EXCLUDES = ["pytest", "openpyxl", "numpy", "matplotlib", "IPython", "pygments"]

DATAS = [
    (str(ROOT / "config" / "settings.example.toml"), "config"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "mpp" / "admin" / "assets"), "mpp/admin/assets"),
]
if (ROOT / "tools").is_dir():
    DATAS.append((str(ROOT / "tools"), "tools"))

studio = Analysis(
    [str(ROOT / "packaging" / "studio.py")],
    pathex=[str(ROOT)],
    datas=DATAS,
    hiddenimports=HIDDEN,
    excludes=EXCLUDES,
    noarchive=False,
)

exe = EXE(
    PYZ(studio.pure),
    studio.scripts,
    [],
    exclude_binaries=True,
    name="MPP-Studio",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ROOT / "assets" / "app.ico"),
)

coll = COLLECT(
    exe,
    studio.binaries,
    studio.datas,
    strip=False,
    upx=False,
    name="MPP-Studio",
)
