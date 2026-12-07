"""The standalone Studio window: dark sidebar, live pages, tray and toasts.

The visual language mirrors the sibling Digikala Nazer desktop app, while every
number and action here comes from MPP's own services. Business logic stays in
``mpp.*``; this module only arranges widgets and forwards intents.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QScrollArea,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme
from .context import StudioContext
from .widgets import NavButton
from .pages import (
    AiPage,
    CustomersPage,
    HealerChatPage,
    LogsPage,
    NetworkPage,
    OverviewPage,
    SettingsPage,
    SubBotsPage,
)

log = logging.getLogger(__name__)

NAV_ITEMS: list[tuple[str, str, str]] = [
    ("overview", "داشبورد", "dashboard"),
    ("customers", "مشتریان و تعرفه", "users"),
    ("bots", "ربات‌ها", "bot"),
    ("ai", "دستیار هوشمند", "sparkles"),
    ("healer", "چت عیب‌یاب", "activity"),
    ("network", "شبکه و تونل", "network"),
    ("logs", "رویدادها", "list"),
    ("settings", "تنظیمات", "gear"),
]

PAGE_TYPES = {
    "overview": OverviewPage,
    "customers": CustomersPage,
    "bots": SubBotsPage,
    "ai": AiPage,
    "healer": HealerChatPage,
    "network": NetworkPage,
    "logs": LogsPage,
    "settings": SettingsPage,
}

_TOAST_STYLE = {
    "ok": f"background: {theme.SUCCESS_BG}; color: {theme.SUCCESS_TEXT};",
    "warn": f"background: {theme.WARNING_BG}; color: {theme.WARNING_TEXT};",
    "bad": f"background: {theme.DANGER_BG}; color: {theme.DANGER_TEXT};",
    "info": f"background: {theme.PRIMARY_LIGHT}; color: {theme.PRIMARY};",
}


class MainWindow(QMainWindow):
    """One window, seven pages, one refresh loop."""

    def __init__(self, ctx: StudioContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._buttons: dict[str, NavButton] = {}
        self._pages: dict[str, QWidget] = {}
        self._containers: dict[str, QWidget] = {}
        self._tray: QSystemTrayIcon | None = None
        self._quitting = False
        self._shutdown_done = False
        self._caption_done = False

        self.setWindowTitle("MPP Studio — مرکز فرمان فوروارد هوشمند")
        self.setWindowIcon(icons.app_icon(64))
        self.setMinimumSize(1180, 740)
        self.resize(1360, 860)
        self.setLayoutDirection(Qt.RightToLeft)

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_sidebar())

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self.toast = QLabel("")
        self.toast.setObjectName("Toast")
        self.toast.setAlignment(Qt.AlignCenter)
        self.toast.setVisible(False)
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(lambda: self.toast.setVisible(False))
        content_layout.addWidget(self.toast, 0)

        self.stack = QStackedWidget()
        content_layout.addWidget(self.stack, 1)
        outer.addWidget(content, 1)

        for key, _title, _icon in NAV_ITEMS:
            page = PAGE_TYPES[key](ctx)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(page)
            self._pages[key] = page
            self._containers[key] = scroll
            self.stack.addWidget(scroll)

        self.ctx.data_ready.connect(self._on_data)
        self.ctx.busy_changed.connect(self._on_busy)
        self.ctx.notify.connect(self._show_toast)
        self.ctx.navigate = self.navigate

        self._build_tray()
        self.navigate("overview")
        self._timer = QTimer(self)
        self._timer.setInterval(30_000)
        self._timer.timeout.connect(self.ctx.refresh)
        self._timer.start()
        QTimer.singleShot(150, self.ctx.refresh)

    # ------------------------------------------------------------------ layout
    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(242)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 20, 12, 16)
        layout.setSpacing(7)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        self._logo = QLabel()
        self._logo.setPixmap(icons.app_icon(34).pixmap(36, 36))
        brand_row.addWidget(self._logo)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        self._brand = QLabel(theme.APP_TITLE)
        self._brand.setObjectName("SidebarBrand")
        # A long owner brand wraps instead of clipping the sidebar edge.
        self._brand.setWordWrap(True)
        brand_text.addWidget(self._brand)
        self._brand_sub = QLabel(theme.APP_SUBTITLE)
        self._brand_sub.setObjectName("SidebarSub")
        brand_text.addWidget(self._brand_sub)
        brand_row.addLayout(brand_text, 1)
        layout.addLayout(brand_row)
        layout.addSpacing(14)

        for key, title, icon_name in NAV_ITEMS:
            button = NavButton(title, icon_name)
            button.clicked.connect(lambda name=key: self.navigate(name))
            layout.addWidget(button)
            self._buttons[key] = button

        layout.addStretch(1)

        footer = QFrame()
        footer.setObjectName("SidebarFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(12, 10, 12, 10)
        footer_layout.setSpacing(3)
        self.busy_label = QLabel("آماده")
        self.busy_label.setObjectName("SidebarSub")
        footer_layout.addWidget(self.busy_label)
        self.footer_updated = QLabel("—")
        self.footer_updated.setObjectName("SidebarSub")
        footer_layout.addWidget(self.footer_updated)
        layout.addWidget(footer)
        return sidebar

    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(icons.app_icon(32), self)
        tray.setToolTip("MPP Studio")
        menu = QMenu()
        show = QAction("نمایش پنجره", self)
        show.triggered.connect(self._show_from_tray)
        refresh = QAction("به‌روزرسانی", self)
        refresh.triggered.connect(self.ctx.refresh)
        quit_action = QAction("خروج", self)
        quit_action.triggered.connect(self._quit)
        menu.addAction(show)
        menu.addAction(refresh)
        menu.addSeparator()
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self._show_from_tray()
            if reason == QSystemTrayIcon.DoubleClick else None
        )
        tray.show()
        self._tray = tray

    # ---------------------------------------------------------------- actions
    def navigate(self, key: str) -> None:
        container = self._containers.get(key)
        if container is None:
            return
        self.stack.setCurrentWidget(container)
        for name, button in self._buttons.items():
            button.set_active(name == key)

    def _apply_branding(self, snapshot: dict[str, Any]) -> None:
        """Every title and label comes from the owner's preferences."""
        from .. import ui_preferences

        prefs = (snapshot.get("console") or {}).get("preferences") or {}
        if not isinstance(prefs, dict):
            return
        header = ui_preferences.brand_header(prefs)
        self.setWindowTitle(f"{header['brand_name']} — {header['app_title']}")
        self._brand.setText(header["brand_name"])
        self._brand_sub.setText(header["tagline"] or theme.APP_SUBTITLE)
        for key, default_title, _icon in NAV_ITEMS:
            button = self._buttons.get(key)
            if button is not None:
                button.setText(ui_preferences.section_label(prefs, key, default_title))
        logo_path = header["logo_path"]
        if logo_path:
            pixmap = QPixmap(logo_path)
            if not pixmap.isNull():
                self._logo.setPixmap(
                    pixmap.scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )

    def _on_data(self, snapshot: dict[str, Any]) -> None:
        self._apply_branding(snapshot)
        for page in self._pages.values():
            if not hasattr(page, "apply"):
                continue
            try:
                page.apply(snapshot)
            except Exception:
                log.exception("studio page render failed")
        at = str(snapshot.get("at") or "")
        if at:
            self.footer_updated.setText("آخرین به‌روزرسانی: " + at[11:19])
        errors = (snapshot.get("console") or {}).get("errors") or {}
        if errors:
            self._show_toast("بعضی بخش‌ها خطا دادند", "؛ ".join(errors)[:160], "warn")

    def _on_busy(self, busy: bool) -> None:
        self.busy_label.setText("در حال به‌روزرسانی…" if busy else "آماده")

    def _show_toast(self, title: str, message: str, kind: str = "info") -> None:
        color = _TOAST_STYLE.get(kind, _TOAST_STYLE["info"])
        self.toast.setStyleSheet(
            "QLabel#Toast { border-radius: 10px; padding: 8px 14px; "
            "font-weight: 700; margin: 10px 24px 0 24px; " + color + " }"
        )
        self.toast.setText(f"{title} — {message}" if message else title)
        self.toast.setVisible(True)
        self._toast_timer.start(4200 if kind != "bad" else 7000)

    # ----------------------------------------------------------------- window
    def _apply_dark_caption(self) -> None:
        """Paint the native Windows title bar in the app's navy.

        Asking DWM keeps every native behaviour (drag, snap, maximise, resize)
        while matching the reference desktop look. On Windows 10 builds without
        the colour attributes this is a no-op, never an error.
        """
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            handle = int(self.winId())
            if not handle:
                return
            dwm = ctypes.windll.dwmapi

            def put(attribute: int, value: int) -> None:
                data = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(
                    handle, attribute, ctypes.byref(data), ctypes.sizeof(data)
                )

            put(20, 1)  # DWMWA_USE_IMMERSIVE_DARK_MODE
            put(35, theme.CAPTION_COLOR)  # DWMWA_CAPTION_COLOR
            put(36, theme.CAPTION_TEXT)  # DWMWA_TEXT_COLOR
        except Exception:  # noqa: BLE001 - cosmetic only, never fatal
            log.debug("dark caption bar unavailable", exc_info=True)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._caption_done:
            self._caption_done = True
            self._apply_dark_caption()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _shutdown(self) -> None:
        """Stop the engine and dispose the app exactly once."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        try:
            self.ctx.app.scheduler.request_stop()
        except Exception:
            log.exception("scheduler stop failed")
        self.ctx.app.close()

    def _quit(self) -> None:
        self._quitting = True
        self._shutdown()
        QTimer.singleShot(0, self.close)
        from PySide6.QtWidgets import QApplication

        QApplication.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._tray is not None and not self._quitting:
            event.ignore()
            self.hide()
            self._tray.showMessage(
                "MPP Studio", "برنامه در سینی سیستم اجرا می‌ماند.", QSystemTrayIcon.Information, 2500
            )
            return
        self._shutdown()
        event.accept()


__all__ = ["NAV_ITEMS", "MainWindow"]
