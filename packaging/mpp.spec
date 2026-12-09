# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: one folder with the desktop app and the CLI.

Build with:
    python -m PyInstaller --noconfirm --clean packaging/mpp.spec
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
    # The owner reports (tunnel notice + daily digest) are imported lazily from
    # the maintenance loop and the heartbeat, so analysis cannot see them.
    "mpp.ops",
    "mpp.ops.report",
    "mpp.ops.daily_digest",
    "mpp.ops.tunnel_watch",
    "mpp.platforms.telegram.user_adapter",
    # Imported lazily from the desktop pages (login flow + account group scan),
    # so PyInstaller's static analysis cannot see them.
    "mpp.dashboard",
    "mpp.platforms.account_groups",
    "mpp.platforms.telegram_joiner",
    "mpp.platforms.telegram_session",
    "mpp.platforms.session_manager",
    # Imported lazily by App.__init__ (the always-on cloud engine).
    "mpp.hybrid",
    "mpp.hybrid.auth",
    "mpp.hybrid.client",
    "mpp.hybrid.engine",
    "mpp.hybrid.jobs",
    "mpp.hybrid.service",
    "mpp.platforms.contract",
    "mpp.platforms.engines",
    "mpp.routes",
    # Imported inside the delivery worker's story branch.
    "mpp.media.transformer",
    # Built lazily in App.__init__ (AI support assistant + its async client).
    "mpp.ai",
    "mpp.ai.assistant",
    "mpp.ai.quota",
    "mpp.ai.support",
    # SOCKS5 tunnel transport for the AI client (httpcore + anyio).
    "mpp.ai.transport",
    "httpx",
    "httpcore",
    "anyio",
    # Story cards and 9:16 fitting are imported inside a try/except, so the
    # static analysis cannot always see Pillow.
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFilter",
    "PIL.ImageFont",
    "PIL.ImageOps",
]
EXCLUDES = ["pytest", "openpyxl", "numpy", "matplotlib", "IPython"]

GUI_DATAS = [
    (str(ROOT / "config" / "settings.example.toml"), "config"),
    # Command-center design assets (served by mpp.dashboard).
    (str(ROOT / "mpp" / "admin" / "assets"), "mpp/admin/assets"),
    # Welcome banner and the car photos each sub-bot wears on its profile.
    (str(ROOT / "assets" / "branding"), "assets/branding"),
]
# Ship the tunnel core when the owner placed it in tools/ (xray.exe or
# sing-box.exe). Without it the app explains exactly which path is missing.
if (ROOT / "tools").is_dir():
    GUI_DATAS.append((str(ROOT / "tools"), "tools"))

gui = Analysis(
    [str(ROOT / "packaging" / "launcher_gui.py")],
    pathex=[str(ROOT)],
    datas=GUI_DATAS,
    hiddenimports=HIDDEN,
    excludes=EXCLUDES,
    noarchive=False,
)

cli = Analysis(
    [str(ROOT / "packaging" / "launcher_cli.py")],
    pathex=[str(ROOT)],
    datas=[],
    hiddenimports=HIDDEN,
    excludes=EXCLUDES,
    noarchive=False,
)

exe_gui = EXE(
    PYZ(gui.pure),
    gui.scripts,
    [],
    exclude_binaries=True,
    name="MultiPlatformPublisher",
    debug=False,
    strip=False,
    upx=False,
    console=False,
)
exe_cli = EXE(
    PYZ(cli.pure),
    cli.scripts,
    [],
    exclude_binaries=True,
    name="mpp",
    debug=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe_gui,
    exe_cli,
    gui.binaries,
    cli.binaries,
    gui.datas,
    cli.datas,
    strip=False,
    upx=False,
    name="MPP",
)
