"""Reusable studio widgets: cards, badges, tables, empty states, bars."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme
from .formatting import fa_int

_BADGES = {
    "ok": "BadgeOk",
    "warn": "BadgeWarn",
    "bad": "BadgeBad",
    "info": "BadgeInfo",
    "muted": "BadgeMuted",
}


def badge(text: str, kind: str = "muted") -> QLabel:
    label = QLabel(text)
    label.setObjectName(_BADGES.get(kind, "BadgeMuted"))
    label.setAlignment(Qt.AlignCenter)
    label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return label


class NavButton(QWidget):
    """One sidebar entry: right-aligned label, trailing icon, bordered card.

    A plain ``QPushButton`` puts its icon at the start of an RTL layout; the
    reference desktop app keeps the glyph at the trailing edge, so the two
    parts are laid out explicitly and the whole row stays clickable.
    """

    clicked = Signal()

    def __init__(self, text: str, icon_name: str, height: int = 38,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavButton")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(height)
        self._icon_name = icon_name
        self._active = False

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(10)
        self._label = QLabel(text)
        self._label.setObjectName("NavLabel")
        row.addWidget(self._label, 1)
        self._glyph = QLabel()
        self._glyph.setFixedSize(18, 18)
        row.addWidget(self._glyph, 0, Qt.AlignVCenter)
        self._paint_icon()

    # ------------------------------------------------------------------ api
    def text(self) -> str:
        return self._label.text()

    def setText(self, text: str) -> None:  # noqa: N802 - Qt naming
        self._label.setText(text)

    def is_active(self) -> bool:
        return self._active

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.setProperty("active", "true" if self._active else "false")
        self._paint_icon()
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _paint_icon(self) -> None:
        color = "#FFFFFF" if self._active else theme.SIDEBAR_TEXT
        self._glyph.setPixmap(icons.pixmap(self._icon_name, color, 18))

    # --------------------------------------------------------------- events
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            event.accept()
            self.clicked.emit()
            return
        super().mousePressEvent(event)



def label(text: str, object_name: str = "", *, wrap: bool = False) -> QLabel:
    item = QLabel(text)
    if object_name:
        item.setObjectName(object_name)
    item.setWordWrap(wrap)
    return item


class Card(QFrame):
    """A white rounded surface with a title row and a body layout."""

    def __init__(self, title: str = "", subtitle: str = "",
                 action: QWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(18, 16, 18, 16)
        self._root.setSpacing(12)

        if title:
            head = QHBoxLayout()
            head.setSpacing(8)
            titles = QVBoxLayout()
            titles.setSpacing(1)
            titles.addWidget(label(title, "H2"))
            if subtitle:
                titles.addWidget(label(subtitle, "MutedSmall"))
            head.addLayout(titles, 1)
            if action is not None:
                head.addWidget(action, 0, Qt.AlignLeft | Qt.AlignVCenter)
            self._root.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        self._root.addLayout(self.body, 1)

    def add(self, widget: QWidget) -> QWidget:
        self.body.addWidget(widget)
        return widget

    def add_layout(self, layout) -> None:
        self.body.addLayout(layout)


class StatCard(QFrame):
    def __init__(self, title: str, value: str, caption: str = "",
                 color: str = theme.PRIMARY, icon_name: str = "chart",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setMinimumHeight(112)
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Solid colour tile with a white glyph, as in the reference dashboard.
        glyph = QLabel()
        glyph.setPixmap(icons.pixmap(icon_name, "#FFFFFF", 22))
        glyph.setFixedSize(44, 44)
        glyph.setAlignment(Qt.AlignCenter)
        glyph.setStyleSheet(f"background: {color}; border-radius: 11px;")

        column = QVBoxLayout()
        column.setSpacing(1)
        self.value = QLabel(value)
        self.value.setStyleSheet(
            f"color: {color}; font-size: 25px; font-weight: 800;"
        )
        column.addWidget(self.value)
        column.addWidget(label(title, "Muted"))
        if caption:
            self.caption = label(caption, "MutedSmall")
            column.addWidget(self.caption)
        else:
            self.caption = None

        root.addLayout(column, 1)
        root.addWidget(glyph, 0, Qt.AlignTop)

    def set_value(self, value: str, caption: str | None = None) -> None:
        self.value.setText(value)
        if caption is not None and self.caption is not None:
            self.caption.setText(caption)


class SectionHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "",
                 action: QWidget | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        layout.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(label(title, "H2"))
        if subtitle:
            titles.addWidget(label(subtitle, "MutedSmall"))
        layout.addLayout(titles, 1)
        if action is not None:
            layout.addWidget(action, 0, Qt.AlignLeft | Qt.AlignVCenter)


class KeyValue(QWidget):
    def __init__(self, key: str, value: str = "", *, mono: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 5)
        layout.setSpacing(12)
        self.key = label(key, "Muted")
        self.value = QLabel(value)
        self.value.setObjectName("Mono" if mono else "")
        self.value.setStyleSheet(
            "font-size: 12px; font-weight: 700;" if not mono
            else "font-size: 11.5px;"
        )
        self.value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.value.setWordWrap(True)
        layout.addWidget(self.key, 0)
        layout.addStretch(1)
        layout.addWidget(self.value, 1)

    def set_value(self, value: str) -> None:
        self.value.setText(value)


def divider() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {theme.BORDER}; border: none;")
    return line


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, message: str,
                 action_text: str = "",
                 on_action: Callable[[], None] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 30, 20, 30)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignCenter)

        glyph = QLabel()
        glyph.setPixmap(icons.pixmap(icon_name, "#94A3B8", 30))
        glyph.setFixedSize(66, 66)
        glyph.setAlignment(Qt.AlignCenter)
        glyph.setStyleSheet("background: #F1F5F9; border-radius: 18px;")

        layout.addWidget(glyph, 0, Qt.AlignCenter)
        layout.addWidget(label(title, "H2"), 0, Qt.AlignCenter)
        note = label(message, "Muted", wrap=True)
        note.setAlignment(Qt.AlignCenter)
        layout.addWidget(note)
        if action_text and on_action is not None:
            button = QPushButton(action_text)
            button.setObjectName("PrimaryButton")
            button.setMaximumWidth(220)
            button.clicked.connect(on_action)
            layout.addSpacing(6)
            layout.addWidget(button, 0, Qt.AlignCenter)


class Bars(QWidget):
    """Minimal painted bar chart — no extra Qt module, RTL friendly."""

    def __init__(self, height: int = 90, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(height)
        self._values: list[float] = []
        self._labels: list[str] = []
        self._color = theme.ACCENT

    def set_values(self, values: Sequence[float], labels: Sequence[str] = ()) -> None:
        self._values = [float(value) for value in values]
        self._labels = list(labels)
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._values or max(self._values) <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        area = self.rect().adjusted(2, 4, -2, -18)
        count = len(self._values)
        gap = 8
        width = max(6.0, (area.width() - gap * (count - 1)) / count)
        peak = max(self._values)
        pen = QPen(QColor(self._color))
        pen.setCapStyle(Qt.RoundCap)
        # A handful of tall values used to draw metre-wide bars; a cap keeps
        # the chart readable at any pane width.
        pen.setWidthF(min(30.0, max(6.0, width * 0.55)))
        painter.setPen(pen)
        painter.setFont(self.font())
        for index, value in enumerate(self._values):
            x = area.right() - index * (width + gap) - width / 2
            top = area.bottom() - (value / peak) * (area.height() - 6)
            painter.drawLine(int(x), area.bottom(), int(x), int(top))


class Table(QTableWidget):
    def __init__(self, headers: Sequence[str], parent: QWidget | None = None) -> None:
        super().__init__(0, len(headers), parent)
        self.setHorizontalHeaderLabels(list(headers))
        self.verticalHeader().setVisible(False)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWordWrap(False)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.verticalHeader().setDefaultSectionSize(42)

    def set_rows(self, rows: Iterable[Sequence[Any]]) -> None:
        rows = list(rows)
        self.setRowCount(len(rows))
        for row_index, cells in enumerate(rows):
            for column, value in enumerate(cells):
                if isinstance(value, QWidget):
                    self.setCellWidget(row_index, column, value)
                    continue
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.setItem(row_index, column, item)

    def selected_id(self, column: int = 0) -> int | None:
        row = self.currentRow()
        if row < 0:
            return None
        item = self.item(row, column)
        if item is None:
            return None
        text = item.text().replace(",", "").translate(
            str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
        )
        try:
            return int(text)
        except ValueError:
            return None


class MetricStrip(QWidget):
    """A row of compact label/value pairs used inside status cards."""

    def __init__(self, items: Sequence[tuple[str, str]],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        self._values: dict[str, QLabel] = {}
        for key, value in items:
            block = QVBoxLayout()
            block.setSpacing(0)
            value_label = QLabel(value)
            value_label.setStyleSheet("font-size: 16px; font-weight: 800;")
            block.addWidget(value_label)
            block.addWidget(label(key, "MutedSmall"))
            layout.addLayout(block)
            self._values[key] = value_label
        layout.addStretch(1)

    def set_value(self, key: str, value: str) -> None:
        widget = self._values.get(key)
        if widget is not None:
            widget.setText(value)


def chip_row(items: Sequence[tuple[str, str]]) -> QWidget:
    """A wrap-free horizontal row of small badges (state, protocol, ...)."""
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    for text, kind in items:
        layout.addWidget(badge(text, kind))
    layout.addStretch(1)
    return holder


def fa_count(value: object) -> str:
    return fa_int(value)
