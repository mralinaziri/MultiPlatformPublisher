"""Design system for the standalone MPP Studio desktop app.

Same visual language as the sibling "Digikala Nazer" app: RTL Persian layout,
dark sidebar, light cards, bundled Vazirmatn so rendering is identical on every
Windows machine. The palette is this product's own (indigo / slate).
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

APP_TITLE = "MPP Studio"
APP_SUBTITLE = "مرکز فرمان فورواردر هوشمند"
ORG_NAME = "MultiPlatformPublisher"


def _resource_dir() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle)
    return Path(__file__).resolve().parents[2]


FONT_DIR = _resource_dir() / "assets" / "fonts"

# --------------------------------------------------------------------------- #
# Palette
# --------------------------------------------------------------------------- #
BG = "#F1F5F9"
SURFACE = "#FFFFFF"
SURFACE_ALT = "#F8FAFC"
BORDER = "#E4E9F2"
BORDER_STRONG = "#CBD5E1"
TEXT = "#0F172A"
TEXT_SOFT = "#334155"
MUTED = "#64748B"
PRIMARY = "#2563EB"
PRIMARY_LIGHT = "#EFF4FF"
ACCENT = "#3B82F6"
SUCCESS = "#059669"
SUCCESS_BG = "#D1FAE5"
SUCCESS_TEXT = "#065F46"
WARNING = "#D97706"
WARNING_BG = "#FEF3C7"
WARNING_TEXT = "#92400E"
DANGER = "#DC2626"
DANGER_BG = "#FEE2E2"
DANGER_TEXT = "#991B1B"
SIDEBAR = "#0F172A"
SIDEBAR_SOFT = "#1E293B"
SIDEBAR_BORDER = "#334155"
SIDEBAR_TEXT = "#94A3B8"
SIDEBAR_ACTIVE = "#2563EB"
SIDEBAR_ACCENT = "#BFDBFE"
# Native Windows caption bar painted in the same navy as the sidebar.
CAPTION_COLOR = 0x2A170F  # COLORREF of #0F172A
CAPTION_TEXT = 0xFFFFFF

STYLESHEET = f"""
* {{ font-family: 'Vazirmatn'; outline: none; }}
QWidget {{ background: {BG}; color: {TEXT}; font-size: 14px; }}
QMainWindow, #Root {{ background: {BG}; }}
QLabel {{ background: transparent; }}

/* ---------------- sidebar ---------------- */
#Sidebar {{ background: {SIDEBAR}; border: none; }}
#SidebarBrand {{ color: #FFFFFF; font-size: 15px; font-weight: 800; }}
#SidebarSub {{ color: {SIDEBAR_TEXT}; font-size: 11px; }}
/* Each sidebar item is its own bordered card, like the reference desktop app. */
#NavButton {{
    background: transparent;
    border: 1px solid {SIDEBAR_BORDER};
    border-radius: 9px;
}}
#NavButton:hover {{ background: {SIDEBAR_SOFT}; border-color: #475569; }}
#NavButton[active="true"] {{
    background: {SIDEBAR_ACTIVE};
    border-color: {SIDEBAR_ACTIVE};
}}
#NavLabel {{
    background: transparent;
    color: {SIDEBAR_TEXT};
    font-size: 13px;
    font-weight: 600;
}}
#NavButton:hover #NavLabel {{ color: #E2E8F0; }}
#NavButton[active="true"] #NavLabel {{ color: #FFFFFF; font-weight: 700; }}
#SidebarFooter {{
    background: {SIDEBAR_SOFT};
    border-radius: 12px;
    color: {SIDEBAR_TEXT};
    font-size: 11.5px;
}}

/* ---------------- cards ---------------- */
#Card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
#CardSoft {{
    background: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
#H1 {{ font-size: 23px; font-weight: 800; color: {TEXT}; }}
#H2 {{ font-size: 16px; font-weight: 700; color: {TEXT}; }}
#H3 {{ font-size: 14px; font-weight: 700; color: {TEXT_SOFT}; }}
#Muted {{ color: {MUTED}; font-size: 12.5px; }}
#MutedSmall {{ color: {MUTED}; font-size: 11px; }}
#Mono {{ font-family: 'Consolas', 'Vazirmatn'; font-size: 12px; color: {TEXT_SOFT}; }}

/* ---------------- badges ---------------- */
#BadgeOk {{
    background: {SUCCESS_BG}; color: {SUCCESS_TEXT};
    border-radius: 9px; padding: 5px 12px; font-size: 11.5px; font-weight: 800;
}}
#BadgeWarn {{
    background: {WARNING_BG}; color: {WARNING_TEXT};
    border-radius: 9px; padding: 5px 12px; font-size: 11.5px; font-weight: 800;
}}
#BadgeBad {{
    background: {DANGER_BG}; color: {DANGER_TEXT};
    border-radius: 9px; padding: 5px 12px; font-size: 11.5px; font-weight: 800;
}}
#BadgeInfo {{
    background: {PRIMARY_LIGHT}; color: {PRIMARY};
    border-radius: 9px; padding: 5px 12px; font-size: 11.5px; font-weight: 800;
}}
#BadgeMuted {{
    background: #F1F5F9; color: {TEXT_SOFT};
    border-radius: 9px; padding: 5px 12px; font-size: 11.5px; font-weight: 700;
}}

/* ---------------- buttons ---------------- */
QPushButton {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 10px;
    padding: 8px 18px;
    font-size: 12.5px;
    font-weight: 700;
    color: {TEXT_SOFT};
}}
QPushButton:hover {{ background: #F8FAFC; border-color: #B6C2D6; }}
QPushButton:pressed {{ background: #EEF2F7; }}
QPushButton:disabled {{ color: #A8B2C1; background: #F8FAFC; }}

#PrimaryButton {{
    background: {PRIMARY}; color: #FFFFFF; border: none;
    border-radius: 10px; padding: 9px 22px; font-size: 12.5px; font-weight: 800;
}}
#PrimaryButton:hover {{ background: #3A30B0; }}
#PrimaryButton:disabled {{ background: #A5A2DC; }}

#SuccessButton {{
    background: {SUCCESS}; color: #FFFFFF; border: none;
    border-radius: 10px; padding: 9px 22px; font-size: 12.5px; font-weight: 800;
}}
#SuccessButton:hover {{ background: #047857; }}

#DangerButton {{
    background: {DANGER_BG}; color: {DANGER_TEXT}; border: none;
    border-radius: 10px; padding: 8px 18px; font-size: 12.5px; font-weight: 700;
}}
#DangerButton:hover {{ background: #FECACA; }}

#GhostButton {{
    background: transparent; color: {ACCENT}; border: none;
    padding: 6px 10px; font-size: 12.5px; font-weight: 700;
}}
#GhostButton:hover {{ background: {PRIMARY_LIGHT}; border-radius: 8px; }}

#NavMini {{
    background: {SURFACE_ALT}; color: {TEXT_SOFT};
    border: 1px solid {BORDER}; border-radius: 9px;
    padding: 7px 12px; font-size: 12px; font-weight: 700;
}}
#NavMini:hover {{ border-color: {ACCENT}; color: {PRIMARY}; }}

/* ---------------- inputs ---------------- */
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit, QSpinBox {{
    background: {SURFACE};
    border: 1px solid #B9C4D6;
    border-radius: 10px;
    padding: 8px 13px;
    color: {TEXT};
    font-size: 12.5px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 2px solid {ACCENT}; padding: 7px 12px;
}}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE}; border: 1px solid {BORDER};
    selection-background-color: {PRIMARY_LIGHT}; selection-color: {TEXT}; padding: 5px;
}}

/* ---------------- tables ---------------- */
QTableWidget, QTableView {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
    gridline-color: #EEF1F7;
    selection-background-color: {PRIMARY_LIGHT};
    selection-color: {TEXT};
    alternate-background-color: #FAFBFD;
}}
QTableWidget::item, QTableView::item {{ padding: 9px 10px; border: none; }}
QHeaderView::section {{
    background: #F7F9FC; color: {TEXT_SOFT};
    font-size: 11.5px; font-weight: 800;
    padding: 10px 10px; border: none; border-bottom: 1px solid {BORDER};
}}
QTableCornerButton::section {{ background: #F7F9FC; border: none; }}

/* ---------------- scrollbars ---------------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #CBD5E1; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #94A3B8; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #CBD5E1; border-radius: 5px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

/* ---------------- misc ---------------- */
QProgressBar {{
    background: #EAEFF7; border: none; border-radius: 6px; height: 8px;
    text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 6px; }}
QToolTip {{
    background: {TEXT}; color: #FFFFFF; border: none;
    padding: 6px 10px; border-radius: 6px; font-size: 11.5px;
}}
QSplitter::handle {{ background: transparent; }}
QScrollArea {{ border: none; background: transparent; }}
"""


def load_fonts() -> dict[str, bool]:
    loaded: dict[str, bool] = {}
    weights = {
        "Vazirmatn-Light.ttf": "Vazirmatn Light",
        "Vazirmatn-Regular.ttf": "Vazirmatn",
        "Vazirmatn-Medium.ttf": "Vazirmatn Medium",
        "Vazirmatn-SemiBold.ttf": "Vazirmatn SemiBold",
        "Vazirmatn-Bold.ttf": "Vazirmatn Bold",
    }
    for filename, label in weights.items():
        path = FONT_DIR / filename
        if not path.exists():
            loaded[label] = False
            continue
        loaded[label] = QFontDatabase.addApplicationFont(str(path)) >= 0
    return loaded


def apply_theme(application: QApplication) -> None:
    application.setApplicationName(APP_TITLE)
    application.setOrganizationName(ORG_NAME)
    application.setLayoutDirection(Qt.RightToLeft)
    load_fonts()
    font = QFont("Vazirmatn", 10)
    font.setStyleStrategy(QFont.PreferAntialias)
    application.setFont(font)
    application.setStyleSheet(STYLESHEET)


def tint(color: str, alpha: int) -> QColor:
    value = QColor(color)
    value.setAlpha(alpha)
    return value
