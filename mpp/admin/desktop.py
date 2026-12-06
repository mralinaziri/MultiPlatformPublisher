"""Professional Persian desktop control room (Tkinter, local only).

Design rules
------------
* Persian-first and right-to-left: navigation on the right, values right
  aligned, Persian digits for every number.
* Every value comes from the live database/engine; there are no decorative
  metrics.
* Owner actions call the real backend (global stop, pause forwarding, credits,
  quotas, group reactivation) and are audited by the service they call.
* No bot token, session string or encryption key is ever rendered.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from typing import ClassVar

from .. import sub_bots, ui_preferences
from ..fa_labels import status_fa
from . import viewmodels as vm

log = logging.getLogger(__name__)

# Dark Obsidian palette: near-black canvas, slate panels, one cyan accent.
BG = "#0B0F19"
PANEL = "#111827"
PANEL2 = "#1B2436"
HEADER = "#0E1422"
BORDER = "#253247"
FG = "#E7EDF7"
MUTED = "#94A3B8"
ACCENT = "#38BDF8"
OK = "#34D399"
WARN = "#FBBF24"
BAD = "#F87171"
SELECT = "#1E3A5F"
FIELD = "#0F172A"

TONES = {
    "fg": FG,
    "ok": OK,
    "warn": WARN,
    "bad": BAD,
    "muted": MUTED,
    "accent": ACCENT,
}

PERSIAN_FONTS = (
    "Vazirmatn", "Vazir", "IRANSansX", "IRANSans", "Sahel", "Shabnam",
    "Tahoma", "Segoe UI",
)

# Windows taskbar identity: without this the taskbar groups (and shows the
# python/interpreter icon for) the window instead of the application's own icon.
APP_USER_MODEL_ID = "MPP.Forwarder.Desktop.3"

# A snapshot read can wait on SQLite's write lock; closing gives it that long.
CLOSE_JOIN_SECONDS = 10.0


def set_windows_app_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Give the process its own AppUserModelID (no-op outside Windows)."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        log.debug("could not set the Windows AppUserModelID", exc_info=True)


def icon_paths() -> tuple[Path | None, Path | None]:
    """``(app.ico, app.png)`` of the built icon, also inside a frozen build."""
    candidates = [Path(__file__).resolve().with_name("assets")]
    bundle = getattr(sys, "_MEIPASS", "")
    if bundle:
        candidates.insert(0, Path(bundle) / "mpp" / "admin" / "assets")
    candidates.append(Path(__file__).resolve().parents[2] / "assets")
    ico: Path | None = None
    png: Path | None = None
    for folder in candidates:
        if ico is None and (folder / "app.ico").is_file():
            ico = folder / "app.ico"
        if png is None and (folder / "app.png").is_file():
            png = folder / "app.png"
    return ico, png


def apply_window_icon(window) -> None:
    """Show the application logo in the title bar, taskbar and Alt-Tab list."""
    ico, png = icon_paths()
    if ico is not None:
        # The current window (title bar + taskbar) first, then the default for
        # every toplevel/dialog created later.
        for apply in (
            lambda: window.iconbitmap(str(ico)),
            lambda: window.iconbitmap(default=str(ico)),
        ):
            try:
                apply()
            except Exception:
                log.debug("iconbitmap failed", exc_info=True)
    if png is not None:
        try:
            photo = tk.PhotoImage(file=str(png))
            window.iconphoto(True, photo)
            # Tk does not keep a reference: without this the image is collected.
            window._mpp_icon_photo = photo
        except Exception:
            log.debug("iconphoto failed", exc_info=True)

# Eight operational tabs, then the monitoring/legacy screens.
NAV_ITEMS = (
    ("dashboard", "داشبورد"),
    ("infra", "زیرساخت ۲۴/۷"),
    ("subbots", "ربات‌ساز زیرمجموعه"),
    ("onboarding", "جذب مشترک"),
    ("customization", "شخصی‌سازی"),
    ("bots", "ربات‌ها"),
    ("api_sessions", "API و سشن‌ها"),
    ("tunnels", "تونل‌ها"),
    ("customers", "مشتریان و پلن‌ها"),
    ("quota", "گروه و سهمیه"),
    ("chains", "زنجیرهٔ تکرار"),
    ("routes", "مسیرهای انتشار"),
    ("moderation", "مودریشن"),
    ("helpers", "همکاران و ممیزی"),
    ("cooperation", "لیست همکاری"),
    ("cooperation_center", "همکاری با ما"),
    ("account_groups", "گروه‌های اکانت من"),
    ("groups", "گروه‌های مقصد"),
    ("errors", "خطاها"),
    ("review", "بررسی مدیر"),
    ("unknown", "نتایج نامشخص"),
    ("emergency", "کنترل اضطراری"),
    ("audit", "دفتر ممیزی"),
    ("diagnostics", "تشخیص و امنیت"),
)

NAV_ICONS = {
    "dashboard": "▦", "infra": "🛰", "subbots": "🤖", "onboarding": "🧩", "customization": "🎨",
    "bots": "⚙",
    "api_sessions": "🔑", "tunnels": "🛡", "customers": "👥", "quota": "📊",
    "chains": "🔁", "routes": "🧭", "moderation": "🚦", "helpers": "🤝", "cooperation": "📋",
    "cooperation_center": "🤝",
    "account_groups": "🗂",
    "groups": "👥",
    "errors": "⚠", "review": "🔎", "unknown": "❔", "emergency": "⛔",
    "audit": "📜", "diagnostics": "🧪",
}

def _apply_palette(prefs: dict) -> None:
    """Point every module-level colour at the active theme (live re-theme)."""
    global BG, PANEL, PANEL2, HEADER, BORDER, FG, MUTED, ACCENT, OK, WARN, BAD
    global SELECT, FIELD
    colors = ui_preferences.palette(prefs)
    BG = colors["bg"]
    PANEL = colors["panel"]
    PANEL2 = colors["panel2"]
    HEADER = colors["header"]
    BORDER = colors["border"]
    FG = colors["fg"]
    MUTED = colors["muted"]
    ACCENT = colors["accent"]
    OK = colors["ok"]
    WARN = colors["warn"]
    BAD = colors["bad"]
    SELECT = colors["select"]
    FIELD = colors["field"]
    TONES.update({
        "fg": FG, "ok": OK, "warn": WARN, "bad": BAD, "muted": MUTED,
        "accent": ACCENT,
    })


GROUP_FILTERS = {
    "همه": None,
    "سالم": "healthy",
    "توقف سرویس": "blocked",
    "کاهش موقت": "degraded",
    "خطای دائمی": "error_permanent",
    "مکث حساب": "paused",
    "غیرفعال": "disabled",
    "بدون سابقه": "never",
}

ERROR_FILTERS = {"همه": None, "موقت": "temporary", "دائمی": "permanent", "نامشخص": "ambiguous"}


# --------------------------------------------------------------------- widgets


EN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class ValidationError(ValueError):
    """A form value the page refuses to send to a service."""


def require_text(value: str, field: str, *, max_length: int | None = None) -> str:
    text = (value or "").strip()
    if not text:
        raise ValidationError(f"«{field}» نمی‌تواند خالی باشد.")
    if max_length is not None and len(text) > max_length:
        raise ValidationError(f"«{field}» بیش از {max_length} نویسه است.")
    return text


def require_int(value: str, field: str, *, minimum: int | None = None,
                maximum: int | None = None, blank: int | None = None) -> int:
    text = str(value or "").strip().translate(EN_DIGITS)
    if not text:
        if blank is not None:
            return blank
        raise ValidationError(f"«{field}» باید یک عدد باشد.")
    try:
        number = int(text)
    except ValueError:
        raise ValidationError(f"«{field}» باید عدد صحیح باشد.") from None
    if minimum is not None and number < minimum:
        raise ValidationError(f"«{field}» نباید کمتر از {minimum} باشد.")
    if maximum is not None and number > maximum:
        raise ValidationError(f"«{field}» نباید بیشتر از {maximum} باشد.")
    return number


def _sort_key(value: object) -> tuple[int, object]:
    text = str(value).strip().translate(EN_DIGITS).replace("٬", "").replace(",", "")
    try:
        return (0, float(text))
    except ValueError:
        return (1, text.casefold())


def sort_tree(tree: ttk.Treeview, column: str, reverse: bool = False) -> None:
    """Reorder the existing rows by one displayed column (no requery)."""
    rows = [(item, tree.set(item, column)) for item in tree.get_children("")]
    rows.sort(key=lambda pair: _sort_key(pair[1]), reverse=reverse)
    for index, (item, _value) in enumerate(rows):
        tree.move(item, "", index)


def enable_sorting(tree: ttk.Treeview, columns: tuple[str, ...] | list[str]) -> None:
    """Click-to-sort headings, toggling ascending/descending per column."""
    state: dict[str, object] = {"column": "", "reverse": False}
    labels = {column: tree.heading(column, "text") for column in columns}

    def sort(column: str) -> None:
        reverse = state["column"] == column and not state["reverse"]
        state["column"], state["reverse"] = column, reverse
        sort_tree(tree, column, reverse)
        for name, label in labels.items():
            marker = ""
            if name == column:
                marker = " ▼" if reverse else " ▲"
            tree.heading(name, text=label + marker)

    for column in columns:
        tree.heading(column, command=lambda name=column: sort(name))


def build_tree(parent: tk.Misc, columns: tuple[str, ...],
               widths: dict[str, int] | None = None, height: int = 12) -> ttk.Treeview:
    """Treeview whose first column in `columns` is the rightmost one (RTL)."""
    display = list(reversed(columns))
    tree = ttk.Treeview(
        parent, columns=display, show="headings", height=height, selectmode="browse"
    )
    for name in display:
        tree.heading(name, text=name, anchor="e")
        tree.column(
            name, width=(widths or {}).get(name, 130), anchor="e", minwidth=60, stretch=True
        )
    for tag, color in (
        ("ok", OK), ("warn", WARN), ("bad", BAD), ("muted", MUTED), ("accent", ACCENT)
    ):
        tree.tag_configure(tag, foreground=color)
    enable_sorting(tree, display)
    return tree


def attach_scroll(parent: tk.Misc, tree: ttk.Treeview) -> None:
    """Vertical + horizontal scrollbars; a wide operational table stays usable."""
    bar = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
    hbar = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=bar.set, xscrollcommand=hbar.set)
    bar.pack(side="left", fill="y")
    hbar.pack(side="bottom", fill="x")
    tree.pack(side="right", fill="both", expand=True)


def fill_tree(tree: ttk.Treeview, rows) -> None:
    """rows: iterable of (row_id, values_in_rtl_order, tone)."""
    for item in tree.get_children():
        tree.delete(item)
    for row_id, values, tone in rows:
        tree.insert(
            "", "end", iid=str(row_id), values=list(reversed(values)),
            tags=(tone,) if tone else (),
        )


def selected_id(tree: ttk.Treeview) -> int | None:
    selection = tree.selection()
    if not selection:
        return None
    try:
        return int(selection[0])
    except ValueError:
        return None


def panel(parent: tk.Misc, **kwargs) -> tk.Frame:
    return tk.Frame(
        parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, **kwargs
    )


def action_button(parent: tk.Misc, text: str, command, tone: str = "normal") -> ttk.Button:
    style = {"accent": "Accent.TButton", "danger": "Danger.TButton"}.get(tone, "TButton")
    return ttk.Button(parent, text=text, command=command, style=style)


class Page(tk.Frame):
    """Base page: only ever touches Tk from the main thread.

    ``load()`` is executed by the shell's worker thread and must return plain
    data; ``apply(data)`` runs back on the Tk thread and builds/updates widgets.
    """

    def __init__(self, shell: DesktopApp, parent: tk.Misc) -> None:
        super().__init__(parent, bg=BG)
        self.shell = shell
        self.app = shell.app
        self.key = ""
        self._loading = False

    def refresh(self) -> None:  # pragma: no cover - overridden
        return

    def load(self):  # pragma: no cover - overridden by live pages
        return None

    def apply(self, data) -> None:  # pragma: no cover - overridden by live pages
        return

    def refresh_async(self, label: str = "بارگذاری داده‌ها") -> None:
        if self.shell._closed or self._loading:
            return
        self._loading = True

        def done(data) -> None:
            self._loading = False
            self.apply(data)

        def failed(exc: BaseException) -> None:
            self._loading = False
            self.show_error(exc)

        self.shell.run_async(label, self.load, done, failed)

    def show_error(self, exc: BaseException) -> None:
        self.shell.flash(f"خطا: {exc}", "bad")

    def invalid(self, exc: BaseException) -> None:
        """Validation failure: show the Persian message, send nothing."""
        self.shell.flash(str(exc), "warn")

    def field(self, parent: tk.Misc, label: str, variable: tk.StringVar,
              width: int = 16, show: str | None = None) -> ttk.Entry:
        tk.Label(parent, text=label, bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 4))
        entry = ttk.Entry(parent, textvariable=variable, width=width,
                          justify="right", show=show or "")
        entry.pack(side="right")
        return entry

    def caption_bar(self, parent: tk.Misc, text: str) -> None:
        tk.Label(parent, text=text, bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["h2"], anchor="e").pack(
            fill="x", padx=14, pady=(8, 4)
        )

    def heading(self, text: str) -> None:
        tk.Label(self, text=text, bg=BG, fg=FG, font=self.shell.fonts["h1"],
                 anchor="e").pack(fill="x", pady=(0, 8))

    def caption(self, parent: tk.Misc, text: str) -> tk.Label:
        """Section caption inside a panel (the one styling used everywhere)."""
        return tk.Label(parent, text=text, bg=PANEL, fg=MUTED,
                        font=self.shell.fonts["label"], anchor="e")


def selected_text(tree: ttk.Treeview) -> str | None:
    selection = tree.selection()
    return selection[0] if selection else None


class LivePage(Page):
    """A page whose data is fetched off the UI thread on every refresh."""

    LOAD_LABEL = "به‌روزرسانی پنل"

    def refresh(self) -> None:
        self.refresh_async(self.LOAD_LABEL)

    def run(self, label: str, work, done=None) -> None:
        """Run a service/network call in a worker; refresh here when it ends."""
        callback = done or self._changed
        self.shell.run_async(label, work, callback, self.show_error)

    def _changed(self, _result=None) -> None:
        self.refresh()


# -------------------------------------------------------------------- dashboard


class DashboardPage(Page):
    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="نمای کلی سامانه", bg=BG, fg=FG,
                 font=self.shell.fonts["h1"]).pack(side="right")
        self.updated = tk.Label(top, text="", bg=BG, fg=MUTED,
                                font=self.shell.fonts["small"])
        self.updated.pack(side="left")

        self.banner = panel(self)
        self.banner.pack(fill="x", pady=(0, 8))
        self.banner_title = tk.Label(self.banner, text="", bg=PANEL, fg=FG,
                                     font=self.shell.fonts["h2"], anchor="e")
        self.banner_title.pack(fill="x", padx=14, pady=(10, 2))
        self.banner_text = tk.Label(self.banner, text="", bg=PANEL, fg=MUTED,
                                    font=self.shell.fonts["small"], anchor="e",
                                    justify="right", wraplength=980)
        self.banner_text.pack(fill="x", padx=14, pady=(0, 10))

        self.cards_frame = tk.Frame(self, bg=BG)
        self.cards_frame.pack(fill="x")
        for column in range(4):
            self.cards_frame.columnconfigure(column, weight=1)

        self.alerts_frame = panel(self)
        self.alerts_frame.pack(fill="both", expand=True, pady=(10, 0))
        tk.Label(self.alerts_frame, text="هشدارهای عملیاتی", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["h2"], anchor="e").pack(
            fill="x", padx=14, pady=(10, 4)
        )
        self.alerts_box = tk.Frame(self.alerts_frame, bg=PANEL)
        self.alerts_box.pack(fill="both", expand=True, padx=14, pady=(0, 12))

    def refresh(self) -> None:
        data = vm.dashboard(self.app)
        self.updated.configure(
            text=f"آخرین به‌روزرسانی: {vm.fa_dt(data['updated_at'])}"
        )
        health = data["health"]
        reasons = health["reasons"]
        self.banner_title.configure(
            text=f"سلامت کلی سامانه: {health['label']}",
            fg=TONES.get(health["tone"], FG),
        )
        self.banner_text.configure(
            text=" · ".join(reasons) if reasons else "هیچ نشانهٔ مشکلی در سیستم دیده نمی‌شود."
        )
        self._render_cards(data["cards"])

        for widget in self.alerts_box.winfo_children():
            widget.destroy()
        alerts = data["alerts"]
        if not alerts:
            tk.Label(self.alerts_box, text="هیچ هشداری فعال نیست.", bg=PANEL, fg=MUTED,
                     font=self.shell.fonts["base"], anchor="e").pack(fill="x")
        for alert in alerts[:8]:
            tk.Label(self.alerts_box, text=f"• {alert}", bg=PANEL, fg=WARN,
                     font=self.shell.fonts["base"], anchor="e", justify="right",
                     wraplength=980).pack(fill="x", pady=1)

    def _render_cards(self, cards) -> None:
        for widget in self.cards_frame.winfo_children():
            widget.destroy()
        for index, card in enumerate(cards):
            row, col = divmod(index, 4)
            frame = tk.Frame(self.cards_frame, bg=PANEL, highlightthickness=1,
                             highlightbackground=BORDER)
            frame.grid(row=row, column=3 - col, sticky="nsew", padx=5, pady=5)
            tk.Label(frame, text=card["label"], bg=PANEL, fg=MUTED,
                     font=self.shell.fonts["label"], anchor="e").pack(
                fill="x", padx=12, pady=(9, 0)
            )
            tk.Label(frame, text=card["value"], bg=PANEL,
                     fg=TONES.get(card["tone"], FG),
                     font=self.shell.fonts["value"], anchor="e").pack(
                fill="x", padx=12
            )
            tk.Label(frame, text=card["note"], bg=PANEL, fg=MUTED,
                     font=self.shell.fonts["small"], anchor="e", justify="right",
                     wraplength=230).pack(fill="x", padx=12, pady=(0, 9))


# ----------------------------------------------------------------------- groups


class GroupsPage(Page):
    COLUMNS = ("گروه", "وضعیت", "در صف", "آخرین تحویل موفق", "خطا", "دسته",
               "دسترسی", "مشتری")

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: dict[int, dict] = {}
        self.heading("سلامت گروه‌های مقصد")

        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", pady=(0, 6))
        self.search = tk.StringVar()
        entry = ttk.Entry(toolbar, textvariable=self.search, width=26, justify="right")
        entry.pack(side="right", padx=(0, 6))
        entry.bind("<KeyRelease>", lambda _event: self.refresh())
        self.filter_var = tk.StringVar(value="همه")
        combo = ttk.Combobox(toolbar, textvariable=self.filter_var, state="readonly",
                             values=list(GROUP_FILTERS), width=14, justify="right")
        combo.pack(side="right", padx=4)
        combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        tk.Label(toolbar, text="جست‌وجو/فیلتر:", bg=BG, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=6)
        action_button(toolbar, "بازخوانی", self.refresh).pack(side="left")

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, self.COLUMNS,
            widths={"گروه": 240, "وضعیت": 110, "در صف": 70, "آخرین تحویل موفق": 140,
                    "خطا": 240, "دسته": 80, "دسترسی": 90, "مشتری": 90},
            height=13,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(table_frame, self.tree)

        detail = panel(self)
        detail.pack(fill="both", expand=True, pady=(8, 0))
        self.detail_title = tk.Label(detail, text="برای دیدن جزئیات یک گروه را انتخاب کنید",
                                     bg=PANEL, fg=FG, font=self.shell.fonts["h2"],
                                     anchor="e")
        self.detail_title.pack(fill="x", padx=14, pady=(10, 2))
        self.detail_info = tk.Label(detail, text="", bg=PANEL, fg=MUTED,
                                    font=self.shell.fonts["small"], anchor="e",
                                    justify="right", wraplength=980)
        self.detail_info.pack(fill="x", padx=14)

        buttons = tk.Frame(detail, bg=PANEL)
        buttons.pack(fill="x", padx=14, pady=6)
        self.reactivate_btn = action_button(
            buttons, "فعال‌سازی مجدد گروه", self._reactivate, tone="accent"
        )
        self.reactivate_btn.pack(side="right", padx=4)
        self.disable_btn = action_button(
            buttons, "غیرفعال‌سازی گروه", self._disable, tone="danger"
        )
        self.disable_btn.pack(side="right", padx=4)
        action_button(buttons, "نمایش خطاهای این گروه", self._show_errors).pack(
            side="right", padx=4
        )

        self.caption(detail, "تاریخچهٔ تحویل (آخرین ۳۰ مورد)").pack(
            fill="x", padx=14, pady=(4, 2)
        )
        history_frame = tk.Frame(detail, bg=PANEL)
        history_frame.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        self.history = build_tree(
            history_frame, ("وضعیت", "بازیابی", "تلاش", "کد خطا", "دسته", "زمان"),
            widths={"وضعیت": 130, "بازیابی": 220, "تلاش": 70, "کد خطا": 170,
                    "دسته": 80, "زمان": 140},
            height=6,
        )
        attach_scroll(history_frame, self.history)

    def refresh(self) -> None:
        status_key = GROUP_FILTERS.get(self.filter_var.get())
        rows = vm.groups(self.app, self.search.get(), status_key)
        self._rows = {row["id"]: row for row in rows}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["title"], row["status_fa"], row["pending_fa"],
                     row["last_success_fa"],
                     (row["error_fa"] or "—")[:60], row["error_class_fa"] or "—",
                     row["permission_fa"], row["customer_code"] or "—"),
                    row["tone"],
                )
                for row in rows
            ],
        )
        current = selected_id(self.tree)
        if current is not None and current in self._rows:
            self.tree.selection_set(str(current))
            self._show(current)

    def _on_select(self, _event=None) -> None:
        current = selected_id(self.tree)
        if current is not None:
            self._show(current)

    def _show(self, destination_id: int) -> None:
        row = self._rows.get(destination_id)
        if row is None:
            return
        title = row["title"]
        self.detail_title.configure(
            text=f"{title} — {row['status_fa']}",
            fg=TONES.get(row["tone"], FG),
        )
        parts = [
            f"شناسه: {row['external_id']}",
            f"حساب ارسال: {row['account_label']}",
            f"در صف: {row['pending_fa']}",
            f"تحویل موفق: {row['published_fa']}",
            f"ناموفق: {row['failed_fa']}",
            f"آخرین موفق: {row['last_success_fa']}",
        ]
        if row.get("blocked_reason_fa"):
            parts.append(f"ارسال متوقف: {row['blocked_reason_fa']}")
        if row["error_fa"]:
            parts.append(
                f"آخرین خطا ({row['error_class_fa']}, {row['last_error_fa_when']}): "
                f"{row['error_fa']}"
            )
            parts.append(f"کد خطا: {row['error_code']} · تلاش: {row['attempts']}")
            parts.append(
                "تلاش مجدد خودکار: "
                + ("در انتظار" if row["retry_pending"] else "ندارد")
                + (f" (زمان: {row['retry_fa']})" if row["retry_at"] else "")
            )
        if row["customer_code"]:
            parts.append(f"مشتری: {row['customer_code']}")
        self.detail_info.configure(text=" · ".join(parts))
        self.reactivate_btn.configure(state="normal" if row["can_reactivate"] else "disabled")
        self.disable_btn.configure(state="disabled" if not row["enabled"] else "normal")
        fill_tree(
            self.history,
            [
                (
                    f"h{index}",
                    (item["status"], item["recovery"], vm.fa_int(item["attempts"]),
                     item["error_code"] or "—", item["error_class_fa"], item["updated_fa"]),
                    "bad" if item["error_class_fa"] == "دائمی" else (
                        "warn" if item["error_code"] else "ok"
                    ),
                )
                for index, item in enumerate(vm.group_history(self.app, destination_id, limit=30))
            ],
        )

    def _reactivate(self) -> None:
        destination_id = selected_id(self.tree)
        if destination_id is None:
            return
        row = self._rows.get(destination_id) or {}
        if not messagebox.askyesno(
            "فعال‌سازی مجدد",
            f"گروه «{row.get('title', '')}» دوباره فعال شود؟\n"
            "تاریخچهٔ خطاها پاک نمی‌شود و خطاهای دائمی به‌صورت خودکار تکرار نمی‌شوند.",
            parent=self.shell.root,
        ):
            return
        if self.app.reactivate_destination(destination_id):
            self.shell.set_status("گروه دوباره فعال شد و در دفتر ممیزی ثبت شد.", "ok")
        else:
            self.shell.set_status("این گروه از قبل فعال بود.", "muted")
        self.refresh()

    def _disable(self) -> None:
        destination_id = selected_id(self.tree)
        if destination_id is None:
            return
        row = self._rows.get(destination_id) or {}
        if not messagebox.askyesno(
            "غیرفعال‌سازی",
            f"ارسال به «{row.get('title', '')}» متوقف شود؟",
            parent=self.shell.root,
        ):
            return
        self.app.toggle_destination(destination_id, False)
        self.shell.set_status("گروه غیرفعال شد (در دفتر ممیزی ثبت شد).", "warn")
        self.refresh()

    def _show_errors(self) -> None:
        self.shell.show("errors")


# -------------------------------------------------------------------- customers


class CustomersPage(Page):
    COLUMNS = ("مشتری", "کد", "وضعیت", "اعتبار باقیمانده", "سهمیهٔ دوره",
               "ارسال موفق", "کل تحویل")

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: dict[int, dict] = {}
        self._notify_map: dict[str, int] = {}
        self._plans: dict[str, dict] = {}
        self.heading("مشتریان، اعتبار و سهمیه")

        create = panel(self)
        create.pack(fill="x", pady=(0, 8))
        tk.Label(create, text="مشتری جدید", bg=PANEL, fg=FG,
                 font=self.shell.fonts["h2"], anchor="e").pack(
            fill="x", padx=14, pady=(8, 4)
        )
        form = tk.Frame(create, bg=PANEL)
        form.pack(fill="x", padx=14, pady=(0, 12))
        self.new_code = tk.StringVar()
        self.new_name = tk.StringVar()
        self.new_credits = tk.StringVar(value="0")
        self.new_quota = tk.StringVar(value="0")
        for label, variable, width in (
            ("کد مشتری", self.new_code, 16),
            ("نام نمایشی", self.new_name, 22),
            ("اعتبار اولیه", self.new_credits, 8),
            ("سقف مصرف دوره (۰ = بدون سقف)", self.new_quota, 8),
        ):
            tk.Label(form, text=label, bg=PANEL, fg=MUTED,
                     font=self.shell.fonts["small"]).pack(side="right", padx=(8, 4))
            ttk.Entry(form, textvariable=variable, width=width, justify="right").pack(
                side="right"
            )
        action_button(form, "افزودن مشتری", self._create_customer, tone="accent").pack(
            side="right", padx=10
        )

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=False)
        self.tree = build_tree(
            table_frame, self.COLUMNS,
            widths={"مشتری": 190, "کد": 100, "وضعیت": 90, "اعتبار باقیمانده": 120,
                    "سهمیهٔ دوره": 130, "ارسال موفق": 100, "کل تحویل": 90},
            height=8,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(table_frame, self.tree)

        detail = panel(self)
        detail.pack(fill="both", expand=True, pady=(8, 0))
        self.detail_title = tk.Label(detail, text="یک مشتری را انتخاب کنید", bg=PANEL,
                                     fg=FG, font=self.shell.fonts["h2"], anchor="e")
        self.detail_title.pack(fill="x", padx=14, pady=(8, 2))
        self.detail_info = tk.Label(detail, text="", bg=PANEL, fg=MUTED,
                                    font=self.shell.fonts["small"], anchor="e",
                                    justify="right", wraplength=980)
        self.detail_info.pack(fill="x", padx=14)

        controls = tk.Frame(detail, bg=PANEL)
        controls.pack(fill="x", padx=14, pady=6)
        self.credit_amount = tk.StringVar(value="10")
        self.quota_amount = tk.StringVar(value="0")
        ttk.Entry(controls, textvariable=self.credit_amount, width=8,
                  justify="right").pack(side="right", padx=4)
        action_button(controls, "اعمال تغییر اعتبار", self._change_credits).pack(
            side="right", padx=4
        )
        tk.Label(controls, text="(عدد منفی = اصلاح کاهشی)", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=4)
        ttk.Entry(controls, textvariable=self.quota_amount, width=8,
                  justify="right").pack(side="right", padx=4)
        action_button(controls, "ثبت سقف دوره", self._set_quota).pack(side="right", padx=4)
        self.status_btn = action_button(controls, "غیرفعال‌سازی مشتری", self._toggle_status)
        self.status_btn.pack(side="left", padx=4)
        action_button(controls, "✏️ نام نمایشی", self._rename_customer).pack(
            side="left", padx=4
        )

        notify_row = tk.Frame(detail, bg=PANEL)
        notify_row.pack(fill="x", padx=14, pady=(0, 6))
        self.notify_var = tk.StringVar()
        self.notify_combo = ttk.Combobox(
            notify_row, textvariable=self.notify_var, state="readonly", width=34,
            justify="right",
        )
        self.notify_combo.pack(side="right", padx=4)
        action_button(notify_row, "ثبت گروه اعلان اعتبار", self._set_notify).pack(
            side="right", padx=4
        )
        tk.Label(
            notify_row,
            text="اعلان موجودی با همان ربات مدیر به این گروه ارسال می‌شود.",
            bg=PANEL, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
        ).pack(side="right", padx=6)

        plans = tk.Frame(detail, bg=PANEL)
        plans.pack(fill="x", padx=14, pady=(4, 4))
        self.caption(plans, "پلن‌های اشتراک و سقف گروه").pack(fill="x")
        plan_form = tk.Frame(plans, bg=PANEL)
        plan_form.pack(fill="x", pady=4)
        self.plan_code = tk.StringVar()
        self.plan_name = tk.StringVar()
        self.plan_groups = tk.StringVar(value="0")
        self.plan_active = tk.BooleanVar(value=True)
        self.field(plan_form, "کد پلن", self.plan_code, 12)
        self.field(plan_form, "نام پلن", self.plan_name, 16)
        self.field(plan_form, "سقف گروه (۰=بی‌نهایت)", self.plan_groups, 8)
        tk.Checkbutton(
            plan_form, text="فعال", variable=self.plan_active, bg=PANEL, fg=FG,
            activebackground=PANEL, activeforeground=FG, selectcolor=FIELD,
            font=self.shell.fonts["small"], highlightthickness=0,
        ).pack(side="right", padx=6)
        action_button(plan_form, "ثبت پلن", self._save_plan, tone="accent").pack(
            side="right", padx=6
        )
        self.plan_assign = tk.StringVar()
        self.plan_combo = ttk.Combobox(
            plan_form, textvariable=self.plan_assign, state="readonly", width=14,
            justify="right",
        )
        self.plan_combo.pack(side="right", padx=4)
        action_button(plan_form, "اختصاص به مشتری", self._assign_plan).pack(
            side="right", padx=4
        )

        plan_table = tk.Frame(plans, bg=PANEL)
        plan_table.pack(fill="both", expand=True)
        self.plan_tree = build_tree(
            plan_table, ("کد", "نام", "سقف گروه", "فعال"),
            widths={"کد": 100, "نام": 170, "سقف گروه": 110, "فعال": 60}, height=3,
        )
        self.plan_tree.bind("<<TreeviewSelect>>", self._on_plan)
        attach_scroll(plan_table, self.plan_tree)

        ledgers = tk.Frame(detail, bg=PANEL)
        ledgers.pack(fill="both", expand=True, padx=14, pady=(0, 12))
        ledgers.columnconfigure(0, weight=1)
        ledgers.columnconfigure(1, weight=1)

        left = tk.Frame(ledgers, bg=PANEL)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.caption(left, "تاریخچهٔ اعتبار").pack(fill="x")
        self.ledger = build_tree(
            left, ("نوع", "مبلغ", "مانده", "زمان", "اعلان"),
            widths={"نوع": 110, "مبلغ": 70, "مانده": 70, "زمان": 130, "اعلان": 110},
            height=6,
        )
        attach_scroll(left, self.ledger)

        right = tk.Frame(ledgers, bg=PANEL)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.caption(right, "تاریخچهٔ استفاده (ارسال‌ها)").pack(fill="x")
        self.usage = build_tree(
            right, ("مقصد", "وضعیت", "تلاش", "کد خطا", "زمان"),
            widths={"مقصد": 170, "وضعیت": 130, "تلاش": 60, "کد خطا": 130, "زمان": 130},
            height=6,
        )
        attach_scroll(right, self.usage)

    # ------------------------------------------------------------------ actions

    def _current(self) -> dict | None:
        customer_id = selected_id(self.tree)
        return self._rows.get(customer_id) if customer_id is not None else None

    def _int_value(self, variable: tk.StringVar, message: str,
                   default: int | None = None) -> int | None:
        raw = variable.get().strip()
        if not raw and default is not None:
            return default
        try:
            return int(raw)
        except ValueError:
            messagebox.showerror("خطا", message, parent=self.shell.root)
            return None

    def _create_customer(self) -> None:
        credits = self._int_value(
            self.new_credits, "اعتبار اولیه باید عدد صحیح باشد.", default=0
        )
        quota = self._int_value(
            self.new_quota, "سقف مصرف باید عدد صحیح باشد.", default=0
        )
        if credits is None or quota is None:
            return
        try:
            self.app.customers.create_customer(
                self.new_code.get().strip(),
                display_name=self.new_name.get().strip(),
                initial_credits=credits,
                quota_limit=quota,
            )
        except (ValueError, TypeError) as exc:
            messagebox.showerror("خطا", str(exc), parent=self.shell.root)
            return
        self.shell.set_status("مشتری ثبت شد و عملیات در دفتر ممیزی نوشته شد.", "ok")
        self.new_code.set("")
        self.new_name.set("")
        self.new_credits.set("0")
        self.refresh()

    def _change_credits(self) -> None:
        row = self._current()
        if row is None:
            self.shell.set_status("ابتدا یک مشتری را انتخاب کنید.", "warn")
            return
        amount = self._int_value(
            self.credit_amount, "مقدار اعتبار باید عدد صحیح باشد."
        )
        if amount is None:
            return
        if amount == 0:
            messagebox.showerror("خطا", "مقدار صفر اثری ندارد.", parent=self.shell.root)
            return
        result = self.app.customers.add_credits(
            row["id"], amount, note="تغییر دستی از پنل میزکار"
        )
        self.shell.set_status(
            f"اعتبار {row['name']} به {vm.fa_int(result['balance'])} تغییر کرد (ثبت‌شده).",
            "ok",
        )
        self.refresh()

    def _set_quota(self) -> None:
        row = self._current()
        if row is None:
            self.shell.set_status("ابتدا یک مشتری را انتخاب کنید.", "warn")
            return
        quota = self._int_value(self.quota_amount, "سقف مصرف باید عدد صحیح باشد.")
        if quota is None:
            return
        self.app.customers.set_quota(row["id"], quota)
        self.shell.set_status("سقف مصرف ثبت شد (در دفتر ممیزی نوشته شد).", "ok")
        self.refresh()

    def _set_notify(self) -> None:
        row = self._current()
        if row is None:
            self.shell.set_status("ابتدا یک مشتری را انتخاب کنید.", "warn")
            return
        destination_id = self._notify_map.get(self.notify_var.get())
        if destination_id is None:
            self.shell.set_status("یک گروه موجود را از فهرست انتخاب کنید.", "warn")
            return
        self.app.customers.set_notify_destination(row["id"], destination_id)
        self.shell.set_status("گروه اعلان اعتبار ثبت شد.", "ok")
        self.refresh()

    def _toggle_status(self) -> None:
        row = self._current()
        if row is None:
            return
        if row["active"]:
            if not messagebox.askyesno(
                "غیرفعال‌سازی مشتری",
                "با غیرفعال‌سازی، گروه‌های این مشتری از صف خارج می‌شوند.\n"
                "برای بازگرداندن هر گروه باید از صفحهٔ «گروه‌های مقصد» فعال شود.\nادامه؟",
                parent=self.shell.root,
            ):
                return
            result = self.app.customers.suspend(row["id"])
            note = (
                f"{len(result['disabled_destinations'])} گروه غیرفعال شد."
                if result["changed"]
                else "مشتری از قبل غیرفعال بود."
            )
        else:
            self.app.customers.activate(row["id"])
            note = "مشتری فعال شد؛ گروه‌ها دستی فعال می‌شوند."
        self.shell.set_status(note, "ok")
        self.refresh()

    def _rename_customer(self) -> None:
        row = self._current()
        if row is None:
            self.shell.set_status("ابتدا یک مشتری را انتخاب کنید.", "warn")
            return
        name = simpledialog.askstring(
            "نام نمایشی مشتری",
            "نام و نام خانوادگی واقعی یا نام مستعار دلخواه:",
            initialvalue=row.get("name") or "",
            parent=self.shell.root,
        )
        if not name or not name.strip():
            return
        try:
            self.app.customers.set_display_name(
                int(row["id"]), name.strip(), actor="manager"
            )
        except Exception as exc:  # noqa: BLE001 - shown to the owner
            messagebox.showerror("خطا", str(exc), parent=self.shell.root)
            return
        self.shell.set_status("نام نمایشی مشتری به‌روزرسانی شد.", "ok")
        self.refresh()

    # ------------------------------------------------------------------- plans

    def _on_plan(self, _event=None) -> None:
        code = selected_text(self.plan_tree)
        row = self._plans.get(code or "")
        if row is None:
            return
        self.plan_code.set(row["code"])
        self.plan_name.set(row["name"])
        self.plan_groups.set(str(row["group_limit"]))
        self.plan_active.set(bool(row["active"]))

    def _save_plan(self) -> None:
        try:
            code = require_text(self.plan_code.get(), "کد پلن", max_length=64)
            name = require_text(self.plan_name.get(), "نام پلن", max_length=128)
            groups = require_int(self.plan_groups.get(), "سقف گروه", minimum=0,
                                 maximum=10_000)
        except ValidationError as exc:
            return self.invalid(exc)
        try:
            self.app.plans.save(
                code, name=name, group_limit=groups, active=self.plan_active.get()
            )
        except ValueError as exc:
            return self.invalid(exc)
        self.shell.set_status("پلن ذخیره شد (در دفتر ممیزی ثبت شد).", "ok")
        self.refresh()

    def _assign_plan(self) -> None:
        row = self._current()
        code = self.plan_assign.get()
        if row is None or not code:
            return self.shell.set_status("مشتری و پلن را انتخاب کنید.", "warn")
        try:
            result = self.app.customers.set_plan(row["id"], code)
        except ValueError as exc:
            return self.invalid(exc)
        disabled = len(result.get("disabled_destinations") or [])
        self.shell.set_status(
            f"پلن {code} اعمال شد"
            + (f"؛ {vm.fa_int(disabled)} گروه مازاد غیرفعال شد." if disabled else "."),
            "ok" if not disabled else "warn",
        )
        self.refresh()

    # -------------------------------------------------------------------- view

    def refresh(self) -> None:
        plans = self.app.plans.list_plans(include_inactive=True)
        self._plans = {row["code"]: row for row in plans}
        fill_tree(
            self.plan_tree,
            [
                (
                    row["code"],
                    (row["code"], row["name"],
                     vm.fa_int(row["group_limit"]) if row["group_limit"] else "بی‌نهایت",
                     "بله" if row["active"] else "خیر"),
                    "ok" if row["active"] else "muted",
                )
                for row in plans
            ],
        )
        apply_combo_values(
            self.plan_combo, self.plan_assign, list(self._plans)
        )
        destinations = self.app.destinations_overview()
        self._notify_map = {
            f"{item['id']} — {item['title'] or item['external_id']}": item["id"]
            for item in destinations
        }
        self.notify_combo.configure(values=list(self._notify_map))
        rows = vm.customers(self.app)
        self._rows = {row["id"]: row for row in rows}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["name"], row["code"],
                     row["status_fa"] + (" · متوقف" if row.get("blocked") else ""),
                     row["balance_fa"],
                     row["quota_fa"], row["published_fa"], row["deliveries_fa"]),
                    row["tone"],
                )
                for row in rows
            ],
        )
        current = selected_id(self.tree)
        if current is not None and current in self._rows:
            self.tree.selection_set(str(current))
            self._show(current)
        elif rows:
            self.tree.selection_set(str(rows[0]["id"]))
            self._show(rows[0]["id"])

    def _on_select(self, _event=None) -> None:
        current = selected_id(self.tree)
        if current is not None:
            self._show(current)

    def _show(self, customer_id: int) -> None:
        detail = vm.customer_detail(self.app, customer_id)
        if detail is None:
            return
        self.detail_title.configure(
            text=f"{detail['name']} ({detail['code']}) — {detail['status_fa']}",
            fg=BAD if detail["overdrawn"] else FG,
        )
        parts = [
            f"اعتبار باقیمانده: {detail['balance_fa']}",
            f"سهمیهٔ دوره: {detail['quota_used_fa']} از {detail['quota_limit_fa']}",
            f"باقیماندهٔ سهمیه: {detail['quota_remaining_fa']}",
            f"شروع دوره: {detail['period_start_fa']} ({detail['period_fa']})",
            f"تحویل موفق: {detail['published_fa']}",
            f"ناموفق: {detail['failed_fa']}",
            f"منتظر بررسی: {detail['review_fa']}",
        ]
        if detail.get("blocked_reason_fa"):
            parts.append(f"ارسال متوقف: {detail['blocked_reason_fa']}")
        if detail.get("note"):
            parts.append(f"یادداشت: {detail['note']}")
        self.detail_info.configure(text=" · ".join(parts))
        self.status_btn.configure(
            text="غیرفعال‌سازی مشتری" if detail["active"] else "فعال‌سازی مشتری"
        )
        self.quota_amount.set(str(detail["quota_limit"]))
        current_notify = str(detail.get("notify_destination_id") or "")
        self.notify_var.set(
            next(
                (
                    label for label, value in self._notify_map.items()
                    if str(value) == current_notify
                ),
                "",
            )
        )
        fill_tree(
            self.ledger,
            [
                (
                    row["id"],
                    (row["kind_fa"], row["amount_fa"], row["balance_fa"],
                     row["created_fa"], row["notify_fa"]),
                    "bad" if row["amount"] < 0 else "ok",
                )
                for row in vm.credit_transactions(self.app, customer_id, limit=40)
            ],
        )
        fill_tree(
            self.usage,
            [
                (
                    row["delivery_id"],
                    (row["destination"], status_fa(row["status"]),
                     vm.fa_int(row["attempts"]),
                     row["error_code"] or "—", row["updated_fa"]),
                    "bad" if row["error_code"] else "ok",
                )
                for row in vm.customer_usage(self.app, customer_id, limit=40)
            ],
        )


# ----------------------------------------------------------------------- errors


class ErrorsPage(Page):
    COLUMNS = ("زمان", "مقصد", "مشتری", "دسته", "کد خطا", "وضعیت", "بازیابی",
               "تلاش", "تلاش بعدی")

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: list[dict] = []
        self.heading("پایش خطاها")
        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", pady=(0, 6))
        self.filter_var = tk.StringVar(value="همه")
        combo = ttk.Combobox(toolbar, textvariable=self.filter_var, state="readonly",
                             values=list(ERROR_FILTERS), width=12, justify="right")
        combo.pack(side="right", padx=4)
        combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh())
        tk.Label(toolbar, text="نوع خطا:", bg=BG, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=6)
        action_button(toolbar, "بازخوانی", self.refresh).pack(side="left")

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, self.COLUMNS,
            widths={"زمان": 130, "مقصد": 200, "مشتری": 80, "دسته": 70, "کد خطا": 170,
                    "وضعیت": 140, "بازیابی": 190, "تلاش": 60, "تلاش بعدی": 130},
            height=14,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(table_frame, self.tree)

        detail = panel(self)
        detail.pack(fill="x", pady=(8, 0))
        self.caption(detail, "توضیح خطا و وضعیت بازیابی").pack(
            fill="x", padx=14, pady=(8, 2)
        )
        self.explain = tk.Label(detail, text="یک ردیف را انتخاب کنید", bg=PANEL, fg=FG,
                                font=self.shell.fonts["base"], anchor="e",
                                justify="right", wraplength=1000)
        self.explain.pack(fill="x", padx=14, pady=(0, 12))

    def refresh(self) -> None:
        rows = vm.errors(self.app, ERROR_FILTERS.get(self.filter_var.get()))
        self._rows = rows
        fill_tree(
            self.tree,
            [
                (
                    row["delivery_id"],
                    (row["created_fa"], row["destination"], row["customer_code"] or "—",
                     row["error_class_fa"], row["error_code"], row["status"],
                     row["recovery"], vm.fa_int(row["attempts"]), row["retry_fa"]),
                    row["tone"],
                )
                for row in rows
            ],
        )

    def _on_select(self, _event=None) -> None:
        delivery_id = selected_id(self.tree)
        if delivery_id is None:
            return
        row = next((r for r in self._rows if r["delivery_id"] == delivery_id), None)
        if row is None:
            return
        text = (
            f"{row['error_fa']}\n"
            f"نوع: {row['error_class_fa']} · کد: {row['error_code']} · "
            f"تلاش‌ها: {vm.fa_int(row['attempts'])} · "
            f"تلاش مجدد خودکار: {'در انتظار' if row['retry_pending'] else 'ندارد'}\n"
            f"وضعیت بازیابی: {row['recovery']} · آخرین به‌روزرسانی: {row['updated_fa']}"
        )
        self.explain.configure(text=text, fg=TONES.get(row["tone"], FG))


# -------------------------------------------------------------------- emergency


class EmergencyPage(Page):
    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self.heading("کنترل‌های اضطراری")
        tk.Label(
            self,
            text="این دکمه‌ها مستقیماً روی موتور واقعی اثر می‌گذارند و در دفتر ممیزی ثبت می‌شوند.",
            bg=BG, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
        ).pack(fill="x", pady=(0, 8))

        grid = tk.Frame(self, bg=BG)
        grid.pack(fill="both", expand=True)
        grid.columnconfigure(0, weight=3)
        grid.columnconfigure(1, weight=2)

        left = panel(grid)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.stop_state = tk.Label(left, text="", bg=PANEL, fg=FG,
                                   font=self.shell.fonts["h2"], anchor="e")
        self.stop_state.pack(fill="x", padx=14, pady=(12, 4))
        self.stop_note = tk.Label(left, text="", bg=PANEL, fg=MUTED,
                                  font=self.shell.fonts["small"], anchor="e",
                                  justify="right", wraplength=620)
        self.stop_note.pack(fill="x", padx=14, pady=(0, 8))

        row1 = tk.Frame(left, bg=PANEL)
        row1.pack(fill="x", padx=14, pady=4)
        action_button(row1, "فعال‌سازی توقف سراسری", self._stop, tone="danger").pack(
            side="right", padx=4
        )
        action_button(row1, "آزادسازی توقف سراسری", self._release).pack(side="right", padx=4)

        row2 = tk.Frame(left, bg=PANEL)
        row2.pack(fill="x", padx=14, pady=4)
        action_button(row2, "مکث انتشار", self._pause, tone="accent").pack(
            side="right", padx=4
        )
        action_button(row2, "ادامهٔ انتشار", self._resume).pack(side="right", padx=4)

        row3 = tk.Frame(left, bg=PANEL)
        row3.pack(fill="x", padx=14, pady=4)
        action_button(row3, "تأیید اولین اجرای واقعی", self._arm).pack(
            side="right", padx=4
        )
        action_button(row3, "لغو تأیید اجرای واقعی", self._disarm).pack(
            side="right", padx=4
        )

        row4 = tk.Frame(left, bg=PANEL)
        row4.pack(fill="x", padx=14, pady=(4, 12))
        action_button(row4, "بکاپ رمزنگاری‌شدهٔ فوری", self._backup, tone="accent").pack(
            side="right", padx=4
        )
        action_button(row4, "بازخوانی وضعیت", self.refresh).pack(side="right", padx=4)

        right = panel(grid)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        tk.Label(right, text="وضعیت لحظه‌ای", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["h2"], anchor="e").pack(
            fill="x", padx=14, pady=(12, 4)
        )
        self.state_text = tk.Label(right, text="", bg=PANEL, fg=FG,
                                   font=self.shell.fonts["base"], anchor="e",
                                   justify="right", wraplength=420)
        self.state_text.pack(fill="x", padx=14)
        tk.Label(right, text="هشدارها", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["h2"], anchor="e").pack(
            fill="x", padx=14, pady=(10, 2)
        )
        self.alerts_box = tk.Frame(right, bg=PANEL)
        self.alerts_box.pack(fill="both", expand=True, padx=14, pady=(0, 12))

    def refresh(self) -> None:
        data = vm.emergency(self.app)
        queue = data["queue"]
        if data["global_stop"]:
            self.stop_state.configure(text="توقف سراسری: فعال", fg=BAD)
        elif data["forwarding_paused"]:
            self.stop_state.configure(text="انتشار: مکث‌شده", fg=WARN)
        else:
            self.stop_state.configure(text="انتشار: فعال", fg=OK)
        self.stop_note.configure(
            text=(
                "توقف سراسری هم جمع‌آوری و هم ارسال را متوقف می‌کند؛ "
                "مکث انتشار فقط ارسال را متوقف می‌کند و صف را حفظ می‌کند."
            )
        )
        self.state_text.configure(
            text=(
                f"حالت Mock: {'روشن' if data['mock_mode'] else 'خاموش'}\n"
                f"تأیید اولین اجرا: {'بله' if data['first_run_armed'] else 'خیر'}\n"
                f"در صف: {vm.fa_int(queue.get('pending', 0))} · "
                f"در حال ارسال: {vm.fa_int(queue.get('publishing', 0))}\n"
                f"منتظر بررسی: {vm.fa_int(queue.get('needs_manager_review', 0))} · "
                f"نامشخص: {vm.fa_int(queue.get('unknown_result', 0))}"
            )
        )
        for widget in self.alerts_box.winfo_children():
            widget.destroy()
        alerts = data["alerts"]
        if not alerts:
            tk.Label(self.alerts_box, text="هیچ هشداری فعال نیست.", bg=PANEL, fg=MUTED,
                     font=self.shell.fonts["base"], anchor="e").pack(fill="x")
        for alert in alerts[:6]:
            tk.Label(self.alerts_box, text=f"• {alert}", bg=PANEL, fg=WARN,
                     font=self.shell.fonts["small"], anchor="e", justify="right",
                     wraplength=400).pack(fill="x")

    # ------------------------------------------------------------------ actions

    def _stop(self) -> None:
        if messagebox.askyesno(
            "توقف سراسری",
            "کل ارسال و جمع‌آوری متوقف شود؟ صف حفظ می‌شود.",
            parent=self.shell.root,
        ):
            self.app.set_global_stop(True)
            self.shell.set_status("توقف سراسری فعال شد (ثبت‌شده در ممیزی).", "bad")
            self.refresh()

    def _release(self) -> None:
        self.app.set_global_stop(False)
        self.shell.set_status("توقف سراسری آزاد شد.", "ok")
        self.refresh()

    def _pause(self) -> None:
        self.app.pause_forwarding()
        self.shell.set_status("انتشار مکث شد؛ جمع‌آوری و صف فعال است.", "warn")
        self.refresh()

    def _resume(self) -> None:
        self.app.resume_forwarding()
        self.shell.set_status("انتشار از سر گرفته شد.", "ok")
        self.refresh()

    def _arm(self) -> None:
        if messagebox.askyesno(
            "تأیید اجرای واقعی",
            "ارسال واقعی به تلگرام فعال شود؟ (فقط اگر حالت Mock خاموش است اثر دارد)",
            parent=self.shell.root,
        ):
            self.app.arm_first_run()
            # Runtime, in-memory confirmation for THIS process (the persisted
            # arm alone never opens the wire anymore).
            self.app.live_confirmed = True
            self.shell.set_status("اولین اجرای واقعی تأیید شد.", "ok")
            self.refresh()

    def _disarm(self) -> None:
        self.app.arm_first_run(disarm=True)
        self.app.live_confirmed = False
        self.shell.set_status("تأیید اجرای واقعی لغو شد.", "warn")
        self.refresh()

    def _backup(self) -> None:
        record = self.app.create_backup("manual")
        messagebox.showinfo(
            "بکاپ", f"بکاپ رمزنگاری‌شده ساخته شد:\n{record['path']}", parent=self.shell.root
        )
        self.shell.set_status("بکاپ ساخته شد.", "ok")


# ----------------------------------------------------------------------- review


class ReviewPage(Page):
    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self.heading("تحویل‌های منتظر بررسی مدیر")
        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, ("#", "وضعیت", "مقصد", "دلیل", "پیام"),
            widths={"#": 60, "وضعیت": 150, "مقصد": 240, "دلیل": 340, "پیام": 260},
            height=14,
        )
        attach_scroll(table_frame, self.tree)
        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", pady=8)
        action_button(buttons, "تأیید موارد انتخاب‌شده", self._approve, tone="accent").pack(
            side="right", padx=4
        )
        action_button(buttons, "رد موارد انتخاب‌شده", self._reject, tone="danger").pack(
            side="right", padx=4
        )
        action_button(buttons, "تأیید همه", self._approve_all).pack(side="right", padx=4)
        action_button(buttons, "بازخوانی", self.refresh).pack(side="left")
        self.hint = tk.Label(
            self, text="تأیید یعنی بازگشت به صف؛ رد یعنی توقف دائمی. هر دو در ممیزی ثبت می‌شوند.",
            bg=BG, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
        )
        self.hint.pack(fill="x")

    def refresh(self) -> None:
        rows = self.app.review_rows()
        fill_tree(
            self.tree,
            [
                (int(row[0]), (str(row[0]), row[1], row[2], row[3] or "—",
                               (row[4] or "")[:80]),
                 "warn")
                for row in rows
            ],
        )

    def _selected(self) -> list[int]:
        return [int(item) for item in self.tree.selection()]

    def _approve(self) -> None:
        ids = self._selected()
        if not ids:
            self.shell.set_status("هیچ ردیفی انتخاب نشده است.", "warn")
            return
        for delivery_id in ids:
            self.app.approve_delivery(delivery_id, approve=True)
        self.shell.set_status(f"{vm.fa_int(len(ids))} مورد به صف بازگشت.", "ok")
        self.refresh()

    def _reject(self) -> None:
        ids = self._selected()
        if not ids:
            self.shell.set_status("هیچ ردیفی انتخاب نشده است.", "warn")
            return
        if not messagebox.askyesno("رد", f"{len(ids)} مورد برای همیشه متوقف شود؟",
                                   parent=self.shell.root):
            return
        for delivery_id in ids:
            self.app.approve_delivery(delivery_id, approve=False)
        self.shell.set_status(f"{vm.fa_int(len(ids))} مورد رد شد.", "bad")
        self.refresh()

    def _approve_all(self) -> None:
        if not messagebox.askyesno(
            "تأیید همه", "همهٔ موارد منتظر بررسی به صف بازگردند؟", parent=self.shell.root
        ):
            return
        count = self.app.approve_job_deliveries(approve=True)
        self.shell.set_status(f"{vm.fa_int(count)} مورد به صف بازگشت.", "ok")
        self.refresh()


# ---------------------------------------------------------------------- unknown


class UnknownPage(Page):
    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: list[dict] = []
        self.heading("نتایج نامشخص (ارسال مجدد خودکار ممنوع)")
        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, ("#", "مقصد", "دلیل", "تلاش", "پیام"),
            widths={"#": 60, "مقصد": 230, "دلیل": 320, "تلاش": 70, "پیام": 300},
            height=14,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(table_frame, self.tree)
        self.detail = tk.Label(self, text="یک ردیف را انتخاب کنید", bg=BG, fg=MUTED,
                               font=self.shell.fonts["small"], anchor="e",
                               justify="right", wraplength=1000)
        self.detail.pack(fill="x", pady=6)
        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", pady=4)
        action_button(buttons, "در مقصد تأیید شد (تحویل)", self._confirm_sent,
                      tone="accent").pack(side="right", padx=4)
        action_button(buttons, "تحویل نشد (بازگشت به صف)", self._confirm_not_sent).pack(
            side="right", padx=4
        )
        action_button(buttons, "توقف دائمی", self._stop, tone="danger").pack(
            side="right", padx=4
        )
        action_button(buttons, "بازخوانی", self.refresh).pack(side="left")

    def refresh(self) -> None:
        self._rows = self.app.unknown_rows()
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (str(row["id"]), row.get("title") or row["destination"],
                     row.get("reason") or row.get("error_code") or "—",
                     vm.fa_int(row.get("attempts", 0)), (row.get("message") or "")[:80]),
                    "warn",
                )
                for row in self._rows
            ],
        )

    def _on_select(self, _event=None) -> None:
        delivery_id = selected_id(self.tree)
        row = next((r for r in self._rows if r["id"] == delivery_id), None)
        if row:
            self.detail.configure(
                text=(
                    f"{row.get('reason') or row.get('error_code') or ''} · "
                    f"آخرین به‌روزرسانی: {row.get('updated_at', '')}"
                )
            )

    def _resolve(self, decision: str) -> None:
        delivery_id = selected_id(self.tree)
        if delivery_id is None:
            self.shell.set_status("ابتدا یک ردیف را انتخاب کنید.", "warn")
            return
        self.app.resolve_unknown_delivery(delivery_id, decision)
        self.shell.set_status("تصمیم ثبت شد (دفتر ممیزی).", "ok")
        self.refresh()

    def _confirm_sent(self) -> None:
        self._resolve("confirmed_sent")

    def _confirm_not_sent(self) -> None:
        self._resolve("confirmed_not_sent")

    def _stop(self) -> None:
        if messagebox.askyesno("توقف", "این تحویل برای همیشه متوقف شود؟",
                               parent=self.shell.root):
            self._resolve("stop")


# ------------------------------------------------------------------------ audit


class AuditPage(Page):
    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self.heading("دفتر ممیزی عملیات")
        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", pady=(0, 6))
        action_button(toolbar, "بازخوانی", self.refresh).pack(side="left")
        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, ("زمان", "عامل", "عملیات", "هدف", "جزئیات"),
            widths={"زمان": 150, "عامل": 90, "عملیات": 190, "هدف": 150, "جزئیات": 380},
            height=16,
        )
        attach_scroll(table_frame, self.tree)

    def refresh(self) -> None:
        rows = self.app.audit_rows(limit=200)
        fill_tree(
            self.tree,
            [
                (row["id"], (row["created_at"][:19], row["actor"], row["action"],
                             row["target"] or "—", (row["detail"] or "")[:120]), None)
                for row in rows
            ],
        )


# ------------------------------------------------------------------ diagnostics


class DiagnosticsPage(Page):
    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self.heading("تشخیص، امنیت و پشتیبان‌گیری")
        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", pady=(0, 6))
        action_button(toolbar, "بازخوانی", self.refresh).pack(side="right", padx=4)
        action_button(toolbar, "باز کردن پوشهٔ لاگ‌ها", self._open_logs).pack(
            side="right", padx=4
        )
        action_button(toolbar, "باز کردن پوشهٔ بکاپ", self._open_backups).pack(
            side="right", padx=4
        )
        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, ("مورد", "مقدار"),
            widths={"مورد": 240, "مقدار": 700}, height=16,
        )
        attach_scroll(table_frame, self.tree)

    def refresh(self) -> None:
        data = vm.diagnostics(self.app)
        fill_tree(
            self.tree,
            [
                (index, (row["label"], row["value"]), row["tone"])
                for index, row in enumerate(data["rows"])
            ],
        )

    def _open_logs(self) -> None:
        directory = Path(self.app.config.logging.dir)
        self._open(directory)

    def _open_backups(self) -> None:
        self._open(Path(self.app.config.backup.dir))

    def _open(self, directory: Path) -> None:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            os.startfile(str(directory))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - desktop shell unavailable
            self.shell.set_status(f"باز کردن پوشه ممکن نشد: {exc}", "warn")


# ------------------------------------------------------------- shared labels

# Every status label comes from mpp/fa_labels.py; no local table is kept here.

MODERATION_TYPES = {
    "کلیدواژه": "keyword", "عبارت باقاعده": "regex",
    "نام رسانه": "media_name", "نوع رسانه": "media_mime",
}

MODERATION_CATEGORIES = {
    "ممنوع": "prohibited", "هرزنامه": "spam", "محتوای بزرگسال": "adult",
    "کلاهبرداری": "scam", "سایر": "other",
}

MODERATION_SEVERITIES = {"کم": "low", "متوسط": "medium", "زیاد": "high"}

MODERATION_ACTIONS = {"مسدود": "block", "نگه‌داشتن برای بررسی": "hold_for_review"}




def apply_combo_values(combo: ttk.Combobox, variable: tk.StringVar,
                       values: list[str]) -> None:
    """Refresh choices without silently clearing a valid selection."""
    current = variable.get()
    combo.configure(values=values)
    if current not in values:
        variable.set(values[0] if values else "")


# ------------------------------------------------------------------------ bots


class BotsPage(LivePage):
    LOAD_LABEL = "دریافت ربات‌ها"
    COLUMNS = ("برچسب", "شناسه", "نام کاربری", "وضعیت", "فعال", "توکن",
               "گروه‌های مقصد", "آخرین خطا")

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: dict[int, dict] = {}
        self.heading("ربات‌های تلگرام")

        form = panel(self)
        form.pack(fill="x", pady=(0, 8))
        self.caption_bar(form, "افزودن ربات با توکن رسمی BotFather")
        row = tk.Frame(form, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))
        self.name_var = tk.StringVar()
        self.token_var = tk.StringVar()
        self.field(row, "نام نمایشی", self.name_var, 20)
        self.token_entry = self.field(row, "توکن ربات", self.token_var, 42, show="•")
        action_button(row, "افزودن و بررسی", self._add, tone="accent").pack(
            side="right", padx=10
        )
        tk.Label(
            row, text="توکن فقط رمزنگاری‌شده ذخیره می‌شود و هرگز در جدول نمایش داده نمی‌شود.",
            bg=PANEL, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
        ).pack(side="right", padx=6)

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, self.COLUMNS,
            widths={"برچسب": 150, "شناسه": 60, "نام کاربری": 130, "وضعیت": 100,
                    "فعال": 60, "توکن": 90, "گروه‌های مقصد": 100, "آخرین خطا": 260},
            height=10,
        )
        attach_scroll(table_frame, self.tree)

        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", pady=8)
        action_button(buttons, "بررسی وضعیت ربات", self._verify, tone="accent").pack(
            side="right", padx=4
        )
        action_button(buttons, "فعال‌سازی", lambda: self._toggle(True)).pack(
            side="right", padx=4
        )
        action_button(buttons, "غیرفعال‌سازی", lambda: self._toggle(False)).pack(
            side="right", padx=4
        )
        action_button(buttons, "حذف ربات", self._remove, tone="danger").pack(
            side="right", padx=4
        )
        action_button(buttons, "بارخوانی", self.refresh).pack(side="left", padx=4)

    def load(self):
        return self.app.bots.list_bots()

    def apply(self, data) -> None:
        self._rows = {int(row["id"]): row for row in data}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["label"] or "—", vm.fa_int(row["id"]),
                     "@" + row["username"] if row["username"] else "—",
                     status_fa(row["status"]),
                     "بله" if row["enabled"] else "خیر",
                     "ذخیره‌شده" if row["has_token"] else "ندارد",
                     vm.fa_int(row["destinations"]),
                     (row["last_error"] or "—")[:70]),
                    "ok" if row["enabled"] else (
                        "bad" if row["last_error"] else "muted"
                    ),
                )
                for row in data
            ],
        )

    def _selected_row(self) -> dict | None:
        item = selected_text(self.tree)
        return self._rows.get(int(item)) if item and item.isdigit() else None

    def _add(self) -> None:
        try:
            token = require_text(self.token_var.get(), "توکن ربات", max_length=256)
            if ":" not in token:
                raise ValidationError("قالب توکن باید <id>:<secret> باشد.")
            label = self.name_var.get().strip() or "bot"
        except ValidationError as exc:
            return self.invalid(exc)
        self.token_var.set("")
        self.run("ثبت ربات", lambda: self.app.bots.add(label, token))

    def _verify(self) -> None:
        row = self._selected_row()
        if row is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        self.run(f"بررسی ربات {row['label']}", lambda: self.app.bots.verify(row["id"]))

    def _toggle(self, enabled: bool) -> None:
        row = self._selected_row()
        if row is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت ربات",
            lambda: self.app.bots.toggle(row["id"], enabled),
        )

    def _remove(self) -> None:
        row = self._selected_row()
        if row is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        if not messagebox.askyesno(
            "حذف ربات",
            f"ربات «{row['label']}» برای همیشه حذف شود؟\n"
            "اگر به گروهی تخصیص داده شده باشد، حذف انجام نمی‌شود.",
            parent=self.shell.root,
        ):
            return
        self.run("حذف ربات", lambda: self.app.bots.remove(row["id"]))


# ------------------------------------------------------------- api & sessions


class SessionsPage(LivePage):
    LOAD_LABEL = "دریافت سشن‌ها و اعتبارنامه‌ها"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._credentials: dict[int, dict] = {}
        self._sessions: dict[int, dict] = {}
        self._credential_map: dict[str, int] = {}
        self._tunnel_map: dict[str, int] = {}
        self.heading("اعتبارنامه‌های API و سشن‌های تلگرام")

        creds = panel(self)
        creds.pack(fill="x", pady=(0, 8))
        self.caption_bar(creds, "اعتبارنامه‌های API (api_id / api_hash)")
        cred_form = tk.Frame(creds, bg=PANEL)
        cred_form.pack(fill="x", padx=14, pady=(0, 8))
        self.cred_label = tk.StringVar()
        self.cred_api_id = tk.StringVar()
        self.cred_hash = tk.StringVar()
        self.field(cred_form, "برچسب", self.cred_label, 16)
        self.field(cred_form, "api_id", self.cred_api_id, 12)
        self.field(cred_form, "api_hash", self.cred_hash, 30, show="•")
        action_button(cred_form, "افزودن اعتبارنامه", self._add_credential,
                      tone="accent").pack(side="right", padx=10)

        cred_table = tk.Frame(creds, bg=PANEL)
        cred_table.pack(fill="x", padx=14, pady=(0, 8))
        self.cred_tree = build_tree(
            cred_table, ("برچسب", "شناسه", "api_id", "api_hash", "فعال", "راز"),
            widths={"برچسب": 160, "شناسه": 60, "api_id": 90, "api_hash": 100,
                    "فعال": 60, "راز": 80},
            height=5,
        )
        attach_scroll(cred_table, self.cred_tree)
        cred_buttons = tk.Frame(creds, bg=PANEL)
        cred_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(cred_buttons, "فعال‌سازی", lambda: self._cred_enabled(True)).pack(
            side="right", padx=4
        )
        action_button(cred_buttons, "غیرفعال‌سازی", lambda: self._cred_enabled(False)).pack(
            side="right", padx=4
        )
        action_button(cred_buttons, "حذف اعتبارنامه", self._remove_credential,
                      tone="danger").pack(side="right", padx=4)

        sessions = panel(self)
        sessions.pack(fill="both", expand=True)
        self.caption_bar(sessions, "سشن‌های شخصی تلگرام (هر سشن: یک اعتبارنامه + تونل اختیاری)")
        reg = tk.Frame(sessions, bg=PANEL)
        reg.pack(fill="x", padx=14, pady=(0, 8))
        self.session_label = tk.StringVar()
        self.session_cred = tk.StringVar()
        self.session_tunnel = tk.StringVar()
        self.session_phone = tk.StringVar()
        self.field(reg, "برچسب سشن", self.session_label, 18)
        self.cred_combo = ttk.Combobox(reg, textvariable=self.session_cred, state="readonly",
                                       width=26, justify="right")
        self.cred_combo.pack(side="right", padx=4)
        tk.Label(reg, text="اعتبارنامه", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        self.tunnel_combo = ttk.Combobox(reg, textvariable=self.session_tunnel,
                                         state="readonly", width=24, justify="right")
        self.tunnel_combo.pack(side="right", padx=4)
        tk.Label(reg, text="تونل", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        self.field(reg, "شماره (اختیاری)", self.session_phone, 14)
        action_button(reg, "ثبت سشن", self._register, tone="accent").pack(
            side="right", padx=8
        )

        table_frame = tk.Frame(sessions, bg=PANEL)
        table_frame.pack(fill="both", expand=True, padx=14)
        self.tree = build_tree(
            table_frame,
            ("برچسب", "شناسه", "اعتبارنامه", "تونل", "وضعیت", "فعال", "فایل سشن",
             "آخرین خطا"),
            widths={"برچسب": 130, "شناسه": 50, "اعتبارنامه": 120, "تونل": 120,
                    "وضعیت": 100, "فعال": 50, "فایل سشن": 130, "آخرین خطا": 200},
            height=7,
        )
        attach_scroll(table_frame, self.tree)

        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", pady=8)
        action_button(buttons, "بررسی اتصال (پس‌زمینه)", self._check, tone="accent").pack(
            side="right", padx=4
        )
        action_button(buttons, "اتصال اعتبارنامه", self._attach_credential).pack(
            side="right", padx=4
        )
        action_button(buttons, "اتصال تونل", self._attach_tunnel).pack(side="right", padx=4)
        action_button(buttons, "فعال‌سازی", lambda: self._toggle(True)).pack(
            side="right", padx=4
        )
        action_button(buttons, "غیرفعال‌سازی", lambda: self._toggle(False)).pack(
            side="right", padx=4
        )
        action_button(buttons, "خروج از سشن", self._logout, tone="danger").pack(
            side="right", padx=4
        )
        action_button(buttons, "بارخوانی", self.refresh).pack(side="left", padx=4)

    # ------------------------------------------------------------------- data

    def load(self):
        return {
            "credentials": self.app.api_credentials.list_credentials(),
            "sessions": self.app.sessions.list_sessions(),
            "tunnels": self.app.tunnel_profiles.list_profiles(),
        }

    def apply(self, data) -> None:
        self._credentials = {row["id"]: row for row in data["credentials"]}
        fill_tree(
            self.cred_tree,
            [
                (
                    row["id"],
                    (row["label"], vm.fa_int(row["id"]), vm.fa_int(row["api_id"]),
                     "••••••••", "بله" if row["enabled"] else "خیر",
                     "ذخیره‌شده" if row["has_secret"] else "ندارد"),
                    "ok" if row["enabled"] else "muted",
                )
                for row in data["credentials"]
            ],
        )
        self._credential_map = {
            f"{row['id']} — {row['label']}": row["id"] for row in data["credentials"]
        }
        apply_combo_values(
            self.cred_combo, self.session_cred, list(self._credential_map)
        )
        self._tunnel_map = {"بدون تونل (پروکسی سراسری)": 0}
        self._tunnel_map.update(
            {f"{row['id']} — {row['name']}": row["id"] for row in data["tunnels"]}
        )
        apply_combo_values(
            self.tunnel_combo, self.session_tunnel, list(self._tunnel_map)
        )

        self._sessions = {row["id"]: row for row in data["sessions"]}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["label"] or "—", vm.fa_int(row["id"]),
                     row["credential"] or "—", row["tunnel"] or "سراسری",
                     status_fa(row["status"]),
                     "بله" if row["enabled"] else "خیر",
                     Path(row["session_file"]).name if row["session_file"] else "—",
                     (row["last_error"] or "—")[:60]),
                    "bad" if row["last_error"] else (
                        "ok" if row["session_exists"] and row["enabled"] else "warn"
                    ),
                )
                for row in data["sessions"]
            ],
        )

    # ---------------------------------------------------------------- actions

    def _session(self) -> dict | None:
        item = selected_text(self.tree)
        return self._sessions.get(int(item)) if item and item.isdigit() else None

    def _credential(self) -> dict | None:
        item = selected_text(self.cred_tree)
        return self._credentials.get(int(item)) if item and item.isdigit() else None

    def _add_credential(self) -> None:
        try:
            label = require_text(self.cred_label.get(), "برچسب", max_length=128)
            api_id = require_int(self.cred_api_id.get(), "api_id", minimum=1)
            api_hash = require_text(self.cred_hash.get(), "api_hash", max_length=512)
            if len(api_hash) < 16:
                raise ValidationError("api_hash باید دست‌کم ۱۶ نویسه باشد.")
        except ValidationError as exc:
            return self.invalid(exc)
        self.cred_hash.set("")
        self.cred_label.set("")
        self.cred_api_id.set("")
        self.run(
            "ثبت اعتبارنامه",
            lambda: self.app.api_credentials.add(label, api_id, api_hash),
        )

    def _cred_enabled(self, enabled: bool) -> None:
        row = self._credential()
        if row is None:
            return self.shell.set_status("یک اعتبارنامه را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت اعتبارنامه",
            lambda: self.app.api_credentials.update(row["id"], enabled=enabled),
        )

    def _remove_credential(self) -> None:
        row = self._credential()
        if row is None:
            return self.shell.set_status("یک اعتبارنامه را انتخاب کنید.", "warn")
        if not messagebox.askyesno(
            "حذف اعتبارنامه",
            f"اعتبارنامهٔ «{row['label']}» حذف شود؟ سشن‌های متصل باید اول جدا شوند.",
            parent=self.shell.root,
        ):
            return
        self.run("حذف اعتبارنامه", lambda: self.app.api_credentials.delete(row["id"]))

    def _register(self) -> None:
        try:
            label = require_text(self.session_label.get(), "برچسب سشن", max_length=128)
            credential_id = self._credential_map.get(self.session_cred.get()) or None
            phone = self.session_phone.get().strip()
            if phone and (not phone.replace("+", "").isdigit() or len(phone) < 8):
                raise ValidationError("شمارهٔ تلفن معتبر نیست.")
        except ValidationError as exc:
            return self.invalid(exc)
        tunnel_id = self._tunnel_map.get(self.session_tunnel.get()) or None
        self.session_label.set("")
        self.session_phone.set("")
        self.run(
            "ثبت سشن",
            lambda: self.app.sessions.register(
                label, credential_id=credential_id, tunnel_profile_id=tunnel_id,
                phone=phone,
            ),
        )

    def _check(self) -> None:
        row = self._session()
        if row is None:
            return self.shell.set_status("یک سشن را انتخاب کنید.", "warn")
        self.run(
            f"بررسی سشن {row['label']}",
            lambda: asyncio.run(self.app.sessions.check(row["id"])),
        )

    def _attach_credential(self) -> None:
        row = self._session()
        credential_id = self._credential_map.get(self.session_cred.get())
        if row is None or credential_id is None:
            return self.shell.set_status("سشن و اعتبارنامه را انتخاب کنید.", "warn")
        self.run(
            "اتصال اعتبارنامه",
            lambda: self.app.sessions.attach_credential(row["id"], credential_id),
        )

    def _attach_tunnel(self) -> None:
        row = self._session()
        if row is None:
            return self.shell.set_status("یک سشن را انتخاب کنید.", "warn")
        tunnel_id = self._tunnel_map.get(self.session_tunnel.get())
        self.run(
            "اتصال تونل به سشن",
            lambda: self.app.sessions.attach_tunnel(row["id"], tunnel_id or None),
        )

    def _toggle(self, enabled: bool) -> None:
        row = self._session()
        if row is None:
            return self.shell.set_status("یک سشن را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت سشن",
            lambda: self.app.sessions.set_enabled(row["id"], enabled),
        )

    def _logout(self) -> None:
        row = self._session()
        if row is None:
            return self.shell.set_status("یک سشن را انتخاب کنید.", "warn")
        if not messagebox.askyesno(
            "خروج از سشن",
            f"از سشن «{row['label']}» خارج شوید و نشست سرور باطل شود؟",
            parent=self.shell.root,
        ):
            return
        self.run(
            f"خروج سشن {row['label']}",
            lambda: asyncio.run(self.app.sessions.logout(row["id"], revoke=True)),
        )


# --------------------------------------------------------------------- tunnels


class TunnelsPage(LivePage):
    LOAD_LABEL = "دریافت تونل‌ها"
    COLUMNS = ("نام", "شناسه", "پروتکل", "سرور", "پورت", "فعال", "خودکار",
               "وضعیت", "پینگ", "آخرین خطا")

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: dict[int, dict] = {}
        self.heading("تونل‌های شبکه (VLESS / VMess / Trojan)")

        form = panel(self)
        form.pack(fill="x", pady=(0, 8))
        self.caption_bar(form, "افزودن پروفایل تونل — رشتهٔ اتصال رمزنگاری می‌شود")
        row = tk.Frame(form, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.name_var = tk.StringVar()
        self.uri_var = tk.StringVar()
        self.field(row, "نام", self.name_var, 18)
        self.field(row, "URI تونل", self.uri_var, 52, show="•")
        action_button(row, "ذخیره و فعال‌سازی", self._add, tone="accent").pack(
            side="right", padx=10
        )

        self.core_label = tk.Label(
            self, text="", bg=BG, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
        )
        self.core_label.pack(fill="x", pady=(0, 6))

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, self.COLUMNS,
            widths={"نام": 150, "شناسه": 50, "پروتکل": 80, "سرور": 170, "پورت": 60,
                    "فعال": 50, "خودکار": 60, "وضعیت": 100, "پینگ": 70,
                    "آخرین خطا": 220},
            height=11,
        )
        attach_scroll(table_frame, self.tree)

        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", pady=8)
        action_button(buttons, "انتخاب به‌عنوان فعال", self._select, tone="accent").pack(
            side="right", padx=4
        )
        action_button(buttons, "اتصال", self._connect).pack(side="right", padx=4)
        action_button(buttons, "قطع اتصال", self._disconnect).pack(side="right", padx=4)
        action_button(buttons, "تست سرعت", self._test, tone="accent").pack(
            side="right", padx=4
        )
        action_button(buttons, "حذف پروفایل", self._remove, tone="danger").pack(
            side="right", padx=4
        )
        action_button(buttons, "بارخوانی", self.refresh).pack(side="left", padx=4)

    def load(self):
        return {
            "profiles": self.app.tunnel_profiles.list_profiles(),
            "core": self.app.tunnel.status(),
        }

    def apply(self, data) -> None:
        self._rows = {row["id"]: row for row in data["profiles"]}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["name"], vm.fa_int(row["id"]), row["protocol"].upper(),
                     row["server_host"] or "—",
                     vm.fa_int(row["server_port"]) if row["server_port"] else "—",
                     "بله" if row["is_active"] else "خیر",
                     "بله" if row["auto_connect"] else "خیر",
                     status_fa(row["last_status"]),
                     f"{vm.fa_int(row['last_ping_ms'])} ms" if row["last_ping_ms"] else "—",
                     (row["last_error"] or "—")[:45]),
                    "ok" if row["last_status"] == "connected" else (
                        "bad" if row["last_status"] == "error" else (
                            "accent" if row["is_active"] else "muted"
                        )
                    ),
                )
                for row in data["profiles"]
            ],
        )
        core = data["core"]
        self.core_label.configure(
            text=(
                f"هسته: {core.get('core') or 'یافت نشد'} · "
                f"listener: {core.get('listener')} (ready={core.get('listener_ready')}) · "
                f"اجرا: {'بله' if core.get('running') else 'خیر'}"
            ),
            fg=OK if core.get("running") else MUTED,
        )

    def _selected(self) -> dict | None:
        item = selected_text(self.tree)
        return self._rows.get(int(item)) if item and item.isdigit() else None

    def _add(self) -> None:
        try:
            name = require_text(self.name_var.get(), "نام پروفایل", max_length=128)
            uri = require_text(self.uri_var.get(), "URI تونل", max_length=8192)
            if not uri.lower().startswith(("vless://", "vmess://", "trojan://")):
                raise ValidationError("URI باید با vless:// یا vmess:// یا trojan:// شروع شود.")
        except ValidationError as exc:
            return self.invalid(exc)
        self.uri_var.set("")
        self.name_var.set("")
        self.run("ذخیرهٔ تونل", lambda: self.app.tunnel_profiles.save(name, uri))

    def _require_selected(self) -> dict | None:
        row = self._selected()
        if row is None:
            self.shell.set_status("یک پروفایل تونل را انتخاب کنید.", "warn")
        return row

    def _select(self) -> None:
        row = self._require_selected()
        if row is None:
            return
        self.run(
            "فعال‌سازی پروفایل",
            lambda: self.app.tunnel_profiles.select_active(row["id"]),
        )

    def _connect(self) -> None:
        row = self._require_selected()
        if row is None:
            return
        self.run(
            f"اتصال تونل {row['name']}",
            lambda: (self.app.tunnel_profiles.select_active(row["id"]),
                     self.app.tunnel_profiles.connect_active())[1],
        )

    def _disconnect(self) -> None:
        self.run("قطع تونل", self.app.tunnel_profiles.disconnect)

    def _test(self) -> None:
        row = self._require_selected()
        if row is None:
            return
        self.run(
            "تست تونل",
            lambda: (self.app.tunnel_profiles.select_active(row["id"]),
                     self.app.tunnel_profiles.test_active())[1],
        )

    def _remove(self) -> None:
        row = self._require_selected()
        if row is None:
            return
        if not messagebox.askyesno(
            "حذف پروفایل",
            f"پروفایل «{row['name']}» حذف شود؟ اگر فعال باشد تونل قطع می‌شود.",
            parent=self.shell.root,
        ):
            return
        self.run("حذف تونل", lambda: self.app.tunnel_profiles.delete(row["id"]))


# ----------------------------------------------------------------- quota/groups


class QuotaPage(LivePage):
    LOAD_LABEL = "دریافت گروه‌ها و سهمیه‌ها"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._customers: dict[int, dict] = {}
        self._customer_id: int | None = None
        self._assigned: list[dict] = []
        self._all: list[dict] = []
        self._shown_customer: int | None = None
        self.heading("انتخاب گروه و سهمیهٔ مشتری")

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="x")
        self.customer_tree = build_tree(
            table_frame,
            ("مشتری", "شناسه", "پلن", "گروه‌ها", "سقف دوره", "مصرف دوره",
             "سهمیهٔ روزانه", "اعتبار"),
            widths={"مشتری": 170, "شناسه": 50, "پلن": 90, "گروه‌ها": 80,
                    "سقف دوره": 100, "مصرف دوره": 100, "سهمیهٔ روزانه": 110,
                    "اعتبار": 80},
            height=5,
        )
        self.customer_tree.bind("<<TreeviewSelect>>", self._on_customer)
        attach_scroll(table_frame, self.customer_tree)

        quota = panel(self)
        quota.pack(fill="x", pady=8)
        self.caption_bar(quota, "سهمیه و اعتبار مشتری انتخاب‌شده")
        row = tk.Frame(quota, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.period_var = tk.StringVar(value="0")
        self.daily_var = tk.StringVar(value="0")
        self.credit_var = tk.StringVar(value="10")
        self.field(row, "سقف دوره (۰=بی‌سقف)", self.period_var, 10)
        action_button(row, "ثبت سقف دوره", self._set_period).pack(side="right", padx=4)
        self.field(row, "سهمیهٔ روزانه (۰=بی‌سقف)", self.daily_var, 10)
        action_button(row, "ثبت سهمیهٔ روزانه", self._set_daily).pack(side="right", padx=4)
        action_button(row, "صفر کردن مصرف امروز", self._reset_daily).pack(
            side="right", padx=4
        )
        self.field(row, "تغییر اعتبار", self.credit_var, 8)
        action_button(row, "اعمال اعتبار", self._add_credits).pack(side="right", padx=4)

        split = tk.Frame(self, bg=BG)
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=1)
        split.columnconfigure(1, weight=1)

        assigned_frame = panel(split)
        assigned_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.caption_bar(assigned_frame, "گروه‌های این مشتری")
        assigned_inner = tk.Frame(assigned_frame, bg=PANEL)
        assigned_inner.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.assigned_tree = build_tree(
            assigned_inner, ("گروه", "شناسه"),
            widths={"گروه": 260, "شناسه": 60}, height=8,
        )
        attach_scroll(assigned_inner, self.assigned_tree)
        action_button(assigned_frame, "حذف از مشتری", self._unassign, tone="danger").pack(
            side="right", padx=14, pady=(0, 10)
        )

        all_frame = panel(split)
        all_frame.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.caption_bar(all_frame, "همهٔ گروه‌های مقصد")
        all_inner = tk.Frame(all_frame, bg=PANEL)
        all_inner.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.all_tree = build_tree(
            all_inner, ("گروه", "شناسه", "وضعیت"),
            widths={"گروه": 240, "شناسه": 60, "وضعیت": 80}, height=8,
        )
        attach_scroll(all_inner, self.all_tree)
        action_button(all_frame, "اختصاص به مشتری", self._assign, tone="accent").pack(
            side="right", padx=14, pady=(0, 10)
        )

    # ------------------------------------------------------------------- data

    def load(self):
        customers = vm.customers(self.app)
        customer_id = self._customer_id
        if customer_id is None and customers:
            customer_id = customers[0]["id"]
        assigned: list[dict] = []
        if customer_id is not None:
            detail = self.app.customers.get_customer(customer_id)
            assigned = list(detail.get("destinations", [])) if detail else []
        return {
            "customers": customers,
            "customer_id": customer_id,
            "assigned": assigned,
            "destinations": self.app.destinations_overview(),
        }

    def apply(self, data) -> None:
        self._customers = {row["id"]: row for row in data["customers"]}
        self._assigned = data["assigned"]
        self._all = data["destinations"]
        if data["customer_id"] is not None:
            self._customer_id = data["customer_id"]
        fill_tree(
            self.customer_tree,
            [
                (
                    row["id"],
                    (row["name"], vm.fa_int(row["id"]), row.get("plan_fa") or "—",
                     row["groups_fa"], row["quota_limit_fa"], row["quota_used_fa"],
                     row["daily_fa"], row["balance_fa"]),
                    row["tone"],
                )
                for row in data["customers"]
            ],
        )
        if self._customer_id is not None:
            self.customer_tree.selection_set(str(self._customer_id))
        assigned_ids = {row["id"] for row in self._assigned}
        fill_tree(
            self.assigned_tree,
            [(row["id"], (row["title"], vm.fa_int(row["id"])), None)
             for row in self._assigned],
        )
        fill_tree(
            self.all_tree,
            [
                (
                    row["id"],
                    (row["title"] or row["external_id"], vm.fa_int(row["id"]),
                     "" if row["enabled"] else "غیرفعال"),
                    "accent" if row["id"] in assigned_ids else None,
                )
                for row in self._all
            ],
        )
        detail = self._customers.get(self._customer_id) if self._customer_id else None
        if detail is not None and self._shown_customer != self._customer_id:
            self._shown_customer = self._customer_id
            self.period_var.set(str(detail["quota_limit"]))
            self.daily_var.set(str(detail["daily_limit"]))

    # ---------------------------------------------------------------- actions

    def _on_customer(self, _event=None) -> None:
        item = selected_text(self.customer_tree)
        if item and item.isdigit() and int(item) != self._customer_id:
            self._customer_id = int(item)
            self._shown_customer = None
            self.refresh()

    def _current(self) -> dict | None:
        return self._customers.get(self._customer_id) if self._customer_id else None

    def _with_customer(self, label: str, work) -> None:
        row = self._current()
        if row is None:
            return self.shell.set_status("ابتدا یک مشتری را انتخاب کنید.", "warn")
        self.run(label, lambda: work(row["id"]))

    def _set_period(self) -> None:
        try:
            limit = require_int(self.period_var.get(), "سقف دوره", minimum=0)
        except ValidationError as exc:
            return self.invalid(exc)
        self._with_customer(
            "ثبت سقف دوره", lambda cid: self.app.customers.set_quota(cid, limit)
        )

    def _set_daily(self) -> None:
        try:
            limit = require_int(self.daily_var.get(), "سهمیهٔ روزانه", minimum=0)
        except ValidationError as exc:
            return self.invalid(exc)
        self._with_customer(
            "ثبت سهمیهٔ روزانه", lambda cid: self.app.customers.set_daily_quota(cid, limit)
        )

    def _reset_daily(self) -> None:
        row = self._current()
        if row is None:
            return self.shell.set_status("ابتدا یک مشتری را انتخاب کنید.", "warn")
        if not messagebox.askyesno(
            "صفر کردن مصرف روزانه",
            f"شمارندهٔ مصرف امروز {row['name']} صفر شود؟",
            parent=self.shell.root,
        ):
            return
        self._with_customer(
            "ریست مصرف روزانه", lambda cid: self.app.customers.reset_daily_used(cid)
        )

    def _add_credits(self) -> None:
        try:
            amount = require_int(self.credit_var.get(), "تغییر اعتبار")
            if amount == 0:
                raise ValidationError("مقدار صفر اثری ندارد.")
        except ValidationError as exc:
            return self.invalid(exc)
        self._with_customer(
            "تغییر اعتبار",
            lambda cid: self.app.customers.add_credits(
                cid, amount, note="تغییر دستی از پنل میزکار"
            ),
        )

    def _assign(self) -> None:
        row = self._current()
        item = selected_text(self.all_tree)
        if row is None or not item or not item.isdigit():
            return self.shell.set_status("مشتری و گروه را انتخاب کنید.", "warn")
        destination_id = int(item)
        self._with_customer(
            "اختصاص گروه",
            lambda cid: self.app.customers.link_destination(destination_id, cid),
        )

    def _unassign(self) -> None:
        item = selected_text(self.assigned_tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک گروه از فهرست مشتری انتخاب کنید.", "warn")
        destination_id = int(item)
        if not messagebox.askyesno(
            "حذف گروه",
            "این گروه از مشتری جدا شود؟ خود گروه حذف نمی‌شود.",
            parent=self.shell.root,
        ):
            return
        self.run(
            "حذف گروه از مشتری",
            lambda: self.app.customers.link_destination(destination_id, None),
        )


# ---------------------------------------------------------------------- chains


class ChainsPage(LivePage):
    LOAD_LABEL = "دریافت زنجیره‌های تکرار"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._chains: dict[int, dict] = {}
        self._chain_id: int | None = None
        self._messages: list[dict] = []
        self._customer_map: dict[str, int] = {}
        self.heading("زنجیرهٔ تکرار خودکار")

        form = panel(self)
        form.pack(fill="x", pady=(0, 8))
        self.caption_bar(form, "زنجیرهٔ جدید برای یک مشتری")
        row = tk.Frame(form, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.customer_var = tk.StringVar()
        self.customer_combo = ttk.Combobox(
            row, textvariable=self.customer_var, state="readonly", width=26,
            justify="right",
        )
        self.customer_combo.pack(side="right", padx=4)
        tk.Label(row, text="مشتری", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        self.name_var = tk.StringVar()
        self.interval_var = tk.StringVar(value="15")
        self.max_var = tk.StringVar(value="")
        self.field(row, "نام زنجیره", self.name_var, 18)
        self.field(row, "فاصله (دقیقه)", self.interval_var, 6)
        self.field(row, "سقف تکرار (خالی=بی‌نهایت)", self.max_var, 8)
        action_button(row, "ساخت زنجیره", self._create, tone="accent").pack(
            side="right", padx=10
        )

        chains_frame = panel(self)
        chains_frame.pack(fill="both", expand=True)
        self.caption_bar(chains_frame, "زنجیره‌ها")
        inner = tk.Frame(chains_frame, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.tree = build_tree(
            inner,
            ("نام", "شناسه", "مشتری", "فعال", "فاصله", "تکرار", "انجام‌شده", "وضعیت",
             "اجرای بعدی"),
            widths={"نام": 150, "شناسه": 50, "مشتری": 70, "فعال": 50, "فاصله": 70,
                    "تکرار": 60, "انجام‌شده": 70, "وضعیت": 90, "اجرای بعدی": 130},
            height=6,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(inner, self.tree)

        chain_buttons = tk.Frame(chains_frame, bg=PANEL)
        chain_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(chain_buttons, "فعال‌سازی", lambda: self._toggle(True)).pack(
            side="right", padx=4
        )
        action_button(chain_buttons, "غیرفعال‌سازی", lambda: self._toggle(False)).pack(
            side="right", padx=4
        )
        action_button(chain_buttons, "ثبت فاصلهٔ جدید", self._set_interval).pack(
            side="right", padx=4
        )
        action_button(chain_buttons, "اجرای چرخه (صف)", self._run_cycle,
                      tone="accent").pack(side="right", padx=4)

        messages = panel(self)
        messages.pack(fill="both", expand=True, pady=(8, 0))
        self.caption_bar(messages, "پیام‌های زنجیرهٔ انتخاب‌شده")
        msg_table = tk.Frame(messages, bg=PANEL)
        msg_table.pack(fill="both", expand=True, padx=14)
        self.msg_tree = build_tree(
            msg_table, ("#", "متن", "رسانه", "ارسال‌شده"),
            widths={"#": 50, "متن": 500, "رسانه": 180, "ارسال‌شده": 80}, height=5,
        )
        attach_scroll(msg_table, self.msg_tree)
        msg_form = tk.Frame(messages, bg=PANEL)
        msg_form.pack(fill="x", padx=14, pady=8)
        self.text_var = tk.StringVar()
        self.media_var = tk.StringVar()
        self.field(msg_form, "متن", self.text_var, 44)
        self.field(msg_form, "مسیر رسانه (اختیاری)", self.media_var, 28)
        action_button(msg_form, "افزودن پیام", self._add_message, tone="accent").pack(
            side="right", padx=8
        )

    # ------------------------------------------------------------------- data

    def load(self):
        customers = self.app.customers.list_customers()
        chains = self.app.repetition.list_chains()
        chain_id = self._chain_id
        if chain_id is None and chains:
            chain_id = chains[0]["id"]
        messages = self.app.repetition.messages(chain_id) if chain_id else []
        return {"customers": customers, "chains": chains, "chain_id": chain_id,
                "messages": messages}

    def apply(self, data) -> None:
        self._customer_map = {
            f"{row['code']} — {row['name']}": row["id"] for row in data["customers"]
        }
        apply_combo_values(
            self.customer_combo, self.customer_var, list(self._customer_map)
        )
        self._chains = {row["id"]: row for row in data["chains"]}
        if data["chain_id"] is not None:
            self._chain_id = data["chain_id"]
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["name"], vm.fa_int(row["id"]), vm.fa_int(row["customer_id"]),
                     "بله" if row["enabled"] else "خیر",
                     f"{vm.fa_int(row['interval_minutes'])} دقیقه",
                     vm.fa_int(row["max_repetitions"]) if row["max_repetitions"] else "∞",
                     vm.fa_int(row["repetitions_completed"]),
                     status_fa(row["status"]),
                     vm.fa_dt(row["next_run_at"]) if row["next_run_at"] else "—"),
                    "ok" if row["enabled"] else "muted",
                )
                for row in data["chains"]
            ],
        )
        if self._chain_id is not None:
            self.tree.selection_set(str(self._chain_id))
        self._messages = list(data["messages"])
        fill_tree(
            self.msg_tree,
            [
                (
                    row["id"],
                    (vm.fa_int(row["id"]), (row["text"] or "—")[:80],
                     Path(row["media_path"]).name if row["media_path"] else "—",
                     vm.fa_int(row["send_count"])),
                    "muted" if not row["enabled"] else None,
                )
                for row in self._messages
            ],
        )

    # ---------------------------------------------------------------- actions

    def _selected_chain(self) -> dict | None:
        item = selected_text(self.tree)
        return self._chains.get(int(item)) if item and item.isdigit() else None

    def _on_select(self, _event=None) -> None:
        item = selected_text(self.tree)
        if item and item.isdigit() and int(item) != self._chain_id:
            self._chain_id = int(item)
            self.refresh()

    def _create(self) -> None:
        try:
            customer_id = self._customer_map.get(self.customer_var.get())
            if customer_id is None:
                raise ValidationError("ابتدا یک مشتری را انتخاب کنید.")
            name = require_text(self.name_var.get(), "نام زنجیره", max_length=128)
            interval = require_int(self.interval_var.get(), "فاصلهٔ تکرار", minimum=1)
            maximum = require_int(self.max_var.get(), "سقف تکرار", minimum=0, blank=0)
        except ValidationError as exc:
            return self.invalid(exc)
        self.name_var.set("")
        self.run(
            "ساخت زنجیره",
            lambda: self.app.repetition.create_chain(
                customer_id, name, interval_minutes=interval,
                max_repetitions=maximum or None,
            ),
        )

    def _toggle(self, enabled: bool) -> None:
        row = self._selected_chain()
        if row is None:
            return self.shell.set_status("یک زنجیره را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت زنجیره",
            lambda: self.app.repetition.set_chain_enabled(row["id"], enabled),
        )

    def _set_interval(self) -> None:
        row = self._selected_chain()
        if row is None:
            return self.shell.set_status("یک زنجیره را انتخاب کنید.", "warn")
        try:
            interval = require_int(self.interval_var.get(), "فاصلهٔ تکرار", minimum=1)
        except ValidationError as exc:
            return self.invalid(exc)
        self.run(
            "ثبت فاصلهٔ زنجیره",
            lambda: self.app.repetition.set_interval(row["id"], interval),
        )

    def _run_cycle(self) -> None:
        row = self._selected_chain()
        if row is None:
            return self.shell.set_status("یک زنجیره را انتخاب کنید.", "warn")
        self.run(
            f"اجرای زنجیره {row['name']}",
            lambda: self.app.repetition.run_cycle(row["id"], dry_run=False),
        )

    def _add_message(self) -> None:
        row = self._selected_chain()
        if row is None:
            return self.shell.set_status("ابتدا یک زنجیره را انتخاب کنید.", "warn")
        text = self.text_var.get().strip()
        media = self.media_var.get().strip()
        if not text and not media:
            return self.invalid(ValidationError("پیام باید متن یا مسیر رسانه داشته باشد."))
        if media and not Path(media).is_file():
            return self.invalid(ValidationError("فایل رسانه پیدا نشد."))
        self.text_var.set("")
        self.media_var.set("")
        self.run(
            "افزودن پیام زنجیره",
            lambda: self.app.repetition.add_message(
                row["id"], text=text or None, media_path=media or None
            ),
        )


# ------------------------------------------------------------------ moderation


class ModerationPage(LivePage):
    LOAD_LABEL = "دریافت قوانین مودریشن"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rules: dict[int, dict] = {}
        self.heading("مودریشن محتوا و رویدادها")

        form = panel(self)
        form.pack(fill="x", pady=(0, 8))
        self.caption_bar(form, "افزودن قانون جدید")
        row = tk.Frame(form, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.rule_name = tk.StringVar()
        self.rule_pattern = tk.StringVar()
        self.rule_type = tk.StringVar(value="کلیدواژه")
        self.rule_category = tk.StringVar(value="ممنوع")
        self.rule_severity = tk.StringVar(value="زیاد")
        self.rule_action = tk.StringVar(value="مسدود")
        self.field(row, "نام قانون", self.rule_name, 14)
        self.field(row, "الگو", self.rule_pattern, 26)
        for label, variable, values, width in (
            ("نوع", self.rule_type, list(MODERATION_TYPES), 12),
            ("دسته", self.rule_category, list(MODERATION_CATEGORIES), 12),
            ("شدت", self.rule_severity, list(MODERATION_SEVERITIES), 8),
            ("اقدام", self.rule_action, list(MODERATION_ACTIONS), 16),
        ):
            tk.Label(row, text=label, bg=PANEL, fg=MUTED,
                     font=self.shell.fonts["small"]).pack(side="right", padx=(6, 2))
            ttk.Combobox(row, textvariable=variable, state="readonly", width=width,
                         values=values, justify="right").pack(side="right", padx=2)
        action_button(row, "افزودن قانون", self._add_rule, tone="accent").pack(
            side="right", padx=8
        )

        rules_frame = panel(self)
        rules_frame.pack(fill="both", expand=True)
        self.caption_bar(rules_frame, "قوانین فعال و غیرفعال — با کلیک روی سرستون مرتب می‌شوند")
        rules_inner = tk.Frame(rules_frame, bg=PANEL)
        rules_inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.tree = build_tree(
            rules_inner, ("نام", "شناسه", "نوع", "دسته", "شدت", "اقدام", "فعال"),
            widths={"نام": 170, "شناسه": 50, "نوع": 100, "دسته": 100, "شدت": 70,
                    "اقدام": 150, "فعال": 60},
            height=6,
        )
        attach_scroll(rules_inner, self.tree)
        rule_buttons = tk.Frame(rules_frame, bg=PANEL)
        rule_buttons.pack(fill="x", padx=14, pady=(0, 8))
        action_button(rule_buttons, "فعال‌سازی", lambda: self._toggle_rule(True)).pack(
            side="right", padx=4
        )
        action_button(rule_buttons, "غیرفعال‌سازی", lambda: self._toggle_rule(False)).pack(
            side="right", padx=4
        )

        events_frame = panel(self)
        events_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.caption_bar(events_frame, "آخرین رویدادهای مودریشن")
        events_inner = tk.Frame(events_frame, bg=PANEL)
        events_inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.events_tree = build_tree(
            events_inner,
            ("#", "دسته", "اقدام", "قانون", "مشتری", "بازبینی", "زمان"),
            widths={"#": 50, "دسته": 100, "اقدام": 120, "قانون": 140, "مشتری": 70,
                    "بازبینی": 70, "زمان": 140},
            height=5,
        )
        attach_scroll(events_inner, self.events_tree)
        action_button(events_frame, "علامت‌گذاری به‌عنوان بررسی‌شده", self._review,
                      tone="accent").pack(side="right", padx=14, pady=(0, 10))

    # ------------------------------------------------------------------- data

    def load(self):
        return {"rules": self.app.moderation.rules(),
                "events": self.app.moderation.events(limit=100)}

    def apply(self, data) -> None:
        self._rules = {row["id"]: row for row in data["rules"]}
        type_fa = {value: label for label, value in MODERATION_TYPES.items()}
        action_fa = {value: label for label, value in MODERATION_ACTIONS.items()}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["name"], vm.fa_int(row["id"]),
                     type_fa.get(row["rule_type"], row["rule_type"]),
                     row["category"], row["severity"],
                     action_fa.get(row["action"], row["action"]),
                     "بله" if row["enabled"] else "خیر"),
                    "ok" if row["enabled"] else "muted",
                )
                for row in data["rules"]
            ],
        )
        fill_tree(
            self.events_tree,
            [
                (
                    row["id"],
                    (vm.fa_int(row["id"]), row.get("category") or "—",
                     row.get("action_taken") or "—", row.get("rule_triggered") or "—",
                     vm.fa_int(row["customer_id"]) if row.get("customer_id") else "—",
                     "بله" if row.get("reviewed") else "خیر",
                     str(row.get("created_at") or "")[:16]),
                    "bad" if (row.get("action_taken") == "block") else "warn",
                )
                for row in data["events"]
            ],
        )

    # ---------------------------------------------------------------- actions

    def _add_rule(self) -> None:
        try:
            name = require_text(self.rule_name.get(), "نام قانون", max_length=128)
            pattern = require_text(self.rule_pattern.get(), "الگوی قانون", max_length=512)
        except ValidationError as exc:
            return self.invalid(exc)
        self.rule_name.set("")
        self.rule_pattern.set("")
        self.run(
            "افزودن قانون مودریشن",
            lambda: self.app.moderation.add_rule(
                name, pattern,
                rule_type=MODERATION_TYPES[self.rule_type.get()],
                category=MODERATION_CATEGORIES[self.rule_category.get()],
                severity=MODERATION_SEVERITIES[self.rule_severity.get()],
                action=MODERATION_ACTIONS[self.rule_action.get()],
            ),
        )

    def _toggle_rule(self, enabled: bool) -> None:
        item = selected_text(self.tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک قانون را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت قانون",
            lambda: self.app.moderation.toggle_rule(int(item), enabled),
        )

    def _review(self) -> None:
        item = selected_text(self.events_tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک رویداد را انتخاب کنید.", "warn")
        self.run(
            "بررسی رویداد",
            lambda: self.app.moderation.review(int(item)),
        )


# ----------------------------------------------------------- helpers & audit


HELPER_STATUSES = (
    "waiting", "assigned", "in_progress", "helper_joined", "bot_add_attempted",
    "bot_added", "verified", "failed", "needs_review",
)


class HelpersPage(LivePage):
    LOAD_LABEL = "دریافت همکاران و ممیزی"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._helpers: dict[int, dict] = {}
        self.heading("همکاران، وظایف و دفتر ممیزی")

        form = panel(self)
        form.pack(fill="x", pady=(0, 8))
        self.caption_bar(form, "ثبت همکار جدید")
        row = tk.Frame(form, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.helper_id = tk.StringVar()
        self.helper_username = tk.StringVar()
        self.helper_name = tk.StringVar()
        self.field(row, "شناسهٔ تلگرام", self.helper_id, 14)
        self.field(row, "نام کاربری", self.helper_username, 16)
        self.field(row, "نام کامل", self.helper_name, 20)
        action_button(row, "ثبت همکار", self._register, tone="accent").pack(
            side="right", padx=10
        )

        helpers_frame = panel(self)
        helpers_frame.pack(fill="both", expand=True)
        self.caption_bar(helpers_frame, "همکاران")
        inner = tk.Frame(helpers_frame, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.tree = build_tree(
            inner,
            ("نام", "شناسه", "کاربری", "وضعیت", "وظایف انجام‌شده", "دستهٔ فعال"),
            widths={"نام": 180, "شناسه": 50, "کاربری": 140, "وضعیت": 90,
                    "وظایف انجام‌شده": 110, "دستهٔ فعال": 90},
            height=4,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(inner, self.tree)
        helper_buttons = tk.Frame(helpers_frame, bg=PANEL)
        helper_buttons.pack(fill="x", padx=14, pady=(0, 8))
        self.size_var = tk.StringVar(value="5")
        self.field(helper_buttons, "اندازهٔ دسته", self.size_var, 5)
        action_button(helper_buttons, "تخصیص دستهٔ جدید", self._assign,
                      tone="accent").pack(side="right", padx=8)

        tasks_frame = panel(self)
        tasks_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.caption_bar(tasks_frame, "وظایف همکاران")
        tasks_inner = tk.Frame(tasks_frame, bg=PANEL)
        tasks_inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.tasks_tree = build_tree(
            tasks_inner,
            ("#", "همکار", "گروه", "دسته", "وضعیت", "خطا"),
            widths={"#": 50, "همکار": 130, "گروه": 230, "دسته": 70, "وضعیت": 110,
                    "خطا": 160},
            height=5,
        )
        attach_scroll(tasks_inner, self.tasks_tree)
        task_buttons = tk.Frame(tasks_frame, bg=PANEL)
        task_buttons.pack(fill="x", padx=14, pady=(0, 8))
        self.task_status = tk.StringVar(value=status_fa(HELPER_STATUSES[1]))
        self._task_status_map = {status_fa(s): s for s in HELPER_STATUSES}
        ttk.Combobox(
            task_buttons, textvariable=self.task_status, state="readonly", width=20,
            values=list(self._task_status_map), justify="right",
        ).pack(side="right", padx=4)
        action_button(task_buttons, "ثبت وضعیت وظیفه", self._set_task_status).pack(
            side="right", padx=4
        )
        action_button(task_buttons, "تأیید وظیفه", self._verify_task, tone="accent").pack(
            side="right", padx=4
        )

        audit_frame = panel(self)
        audit_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.caption_bar(audit_frame, "دفتر ممیزی عملیات (آخرین ۱۰۰ مورد)")
        audit_inner = tk.Frame(audit_frame, bg=PANEL)
        audit_inner.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.audit_tree = build_tree(
            audit_inner, ("زمان", "عامل", "عملیات", "هدف", "جزئیات"),
            widths={"زمان": 150, "عامل": 90, "عملیات": 180, "هدف": 150,
                    "جزئیات": 300},
            height=4,
        )
        attach_scroll(audit_inner, self.audit_tree)

    # ------------------------------------------------------------------- data

    def load(self):
        return {
            "helpers": self.app.helpers.list_helpers(),
            "tasks": self.app.helpers.tasks(limit=200),
            "audit": self.app.audit_rows(limit=100),
        }

    def apply(self, data) -> None:
        self._helpers = {row["id"]: row for row in data["helpers"]}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (row["full_name"] or row["username"] or row["telegram_user_id"],
                     vm.fa_int(row["id"]),
                     "@" + row["username"] if row["username"] else "—",
                     status_fa(row["status"]),
                     vm.fa_int(row["completed_tasks_count"]),
                     vm.fa_int(row["active_batch_number"])),
                    "ok" if row["status"] == "active" else "muted",
                )
                for row in data["helpers"]
            ],
        )
        fill_tree(
            self.tasks_tree,
            [
                (
                    row["id"],
                    (vm.fa_int(row["id"]), row["helper"], row["destination"],
                     vm.fa_int(row["batch_number"]),
                     status_fa(row["status"]),
                     (row["last_error"] or "—")[:40]),
                    "ok" if row["status"] == "verified" else (
                        "bad" if row["status"] in ("failed", "needs_review") else "warn"
                    ),
                )
                for row in data["tasks"]
            ],
        )
        fill_tree(
            self.audit_tree,
            [
                (
                    row["id"],
                    (str(row["created_at"])[:19], row["actor"], row["action"],
                     row["target"] or "—", (row["detail"] or "")[:70]),
                    None,
                )
                for row in data["audit"]
            ],
        )

    # ---------------------------------------------------------------- actions

    def _on_select(self, _event=None) -> None:
        # Selecting a helper only changes the next assignment target; no query.
        return

    def _register(self) -> None:
        try:
            telegram_id = require_text(self.helper_id.get(), "شناسهٔ تلگرام", max_length=32)
            if not telegram_id.lstrip("-").isdigit():
                raise ValidationError("شناسهٔ تلگرام باید عددی باشد.")
            username = self.helper_username.get().strip().lstrip("@")
            full_name = self.helper_name.get().strip()
        except ValidationError as exc:
            return self.invalid(exc)
        self.helper_id.set("")
        self.helper_username.set("")
        self.helper_name.set("")
        self.run(
            "ثبت همکار",
            lambda: self.app.helpers.register(
                telegram_id, username=username, full_name=full_name
            ),
        )

    def _selected_helper(self) -> dict | None:
        item = selected_text(self.tree)
        return self._helpers.get(int(item)) if item and item.isdigit() else None

    def _assign(self) -> None:
        row = self._selected_helper()
        if row is None:
            return self.shell.set_status("یک همکار را انتخاب کنید.", "warn")
        try:
            size = require_int(self.size_var.get(), "اندازهٔ دسته", minimum=1, maximum=5)
        except ValidationError as exc:
            return self.invalid(exc)
        self.run(
            f"تخصیص دسته به {row['telegram_user_id']}",
            lambda: self.app.helpers.assign_batch(row["id"], size=size),
        )

    def _set_task_status(self) -> None:
        item = selected_text(self.tasks_tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک وظیفه را انتخاب کنید.", "warn")
        status = self._task_status_map.get(self.task_status.get(), "assigned")
        self.run(
            "ثبت وضعیت وظیفه",
            lambda: self.app.helpers.set_task_status(int(item), status),
        )

    def _verify_task(self) -> None:
        item = selected_text(self.tasks_tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک وظیفه را انتخاب کنید.", "warn")
        self.run(
            "تأیید وظیفه",
            lambda: self.app.helpers.verify(self.app, int(item)),
        )


class CooperationPage(LivePage):
    """The owner's HELP-2026 list: login, extract groups, import by hand."""

    LOAD_LABEL = "دریافت لیست همکاری"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: dict[int, dict] = {}
        self._login = None
        self._poll_job = None
        self.heading("لیست همکاری (HELP-2026)")

        login = panel(self)
        login.pack(fill="x", pady=(0, 8))
        self.caption_bar(login, "ورود با اکانت تلگرام برای استخراج گروه‌ها")
        login_row = tk.Frame(login, bg=PANEL)
        login_row.pack(fill="x", padx=14, pady=(0, 6))
        self.phone = tk.StringVar()
        self.code = tk.StringVar()
        self.password = tk.StringVar()
        self.field(login_row, "شماره", self.phone, 16)
        action_button(login_row, "ارسال کد", self._start_login, tone="accent").pack(
            side="right", padx=6
        )
        self.field(login_row, "کد ورود", self.code, 8)
        action_button(login_row, "تأیید کد", self._submit_code).pack(side="right", padx=6)
        self.field(login_row, "رمز دو مرحله", self.password, 12, show="•")
        action_button(login_row, "ورود با رمز", self._submit_password).pack(
            side="right", padx=6
        )
        self.login_status = tk.Label(
            login, text="برای استخراج خودکار، با اکانت خودتان وارد شوید.", bg=PANEL,
            fg=MUTED, anchor="e", wraplength=980, justify="right",
            font=self.shell.fonts["small"],
        )
        self.login_status.pack(fill="x", padx=14, pady=(0, 8))

        add = panel(self)
        add.pack(fill="x", pady=(0, 8))
        self.caption_bar(add, "افزودن گروه‌ها به لیست همکاری")
        self.paste = tk.Text(
            add, height=4, bg=FIELD, fg=FG, insertbackground=FG, relief="flat",
            font=self.shell.fonts["small"], wrap="word",
        )
        self.paste.pack(fill="x", padx=14, pady=(0, 6))
        add_buttons = tk.Frame(add, bg=PANEL)
        add_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(
            add_buttons, "افزودن متن به لیست همکاری", self._import_text, tone="accent"
        ).pack(side="right", padx=4)
        action_button(
            add_buttons, "استخراج گروه‌های اکانت من", self._extract_groups, tone="accent"
        ).pack(side="right", padx=4)
        tk.Label(
            add_buttons,
            text="هر خط: لینک t.me / @یوزرنیم / آیدی عددی — یا «عنوان | آیدی | لینک»",
            bg=PANEL, fg=MUTED, font=self.shell.fonts["small"],
        ).pack(side="left", padx=6)

        groups = panel(self)
        groups.pack(fill="both", expand=True)
        self.caption_bar(groups, "گروه‌های لیست همکاری")
        inner = tk.Frame(groups, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.tree = build_tree(
            inner, ("#", "عنوان", "شناسه", "لینک دعوت", "فعال"),
            widths={"#": 50, "عنوان": 320, "شناسه": 170, "لینک دعوت": 200,
                    "فعال": 70},
            height=8,
        )
        attach_scroll(inner, self.tree)
        group_buttons = tk.Frame(groups, bg=PANEL)
        group_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(
            group_buttons, "حذف از لیست همکاری", self._remove_from_pool, tone="danger"
        ).pack(side="right", padx=4)
        action_button(group_buttons, "بارخوانی", self.refresh).pack(side="left", padx=4)

    # ----------------------------------------------------------------- login

    def _flow(self):
        if self._login is None:
            from ..dashboard import TelegramLoginFlow

            self._login = TelegramLoginFlow(
                self.app.config, self.app.api_credentials
            )
        return self._login

    def _start_login(self) -> None:
        try:
            self._flow().start(self.phone.get().strip())
        except ValueError as exc:
            return self.invalid(exc)
        self._show_login_state()
        self._schedule_poll()

    def _submit_code(self) -> None:
        try:
            self._flow().submit(code=self.code.get().strip())
        except ValueError as exc:
            return self.invalid(exc)
        self._show_login_state()

    def _submit_password(self) -> None:
        try:
            self._flow().submit(password=self.password.get())
        except ValueError as exc:
            return self.invalid(exc)
        self._show_login_state()

    def _schedule_poll(self) -> None:
        if self._poll_job is not None:
            return

        def poll() -> None:
            self._poll_job = None
            if self.shell._closed:
                return
            state = self._show_login_state()
            if state in {"starting", "code", "password"}:
                self._poll_job = self.after(1000, poll)
            elif state == "done":
                self.shell.set_status("ورود انجام شد؛ حالا گروه‌ها را استخراج کنید.", "ok")
            elif state == "error":
                self.shell.set_status(self._flow().message, "bad")

        self._poll_job = self.after(1000, poll)

    def _show_login_state(self) -> str:
        flow = self._flow()
        self.login_status.configure(text=flow.message or "آماده")
        return str(flow.state)

    # ------------------------------------------------------------------ import

    def _import_text(self) -> None:
        text = self.paste.get("1.0", "end").strip()
        if not text:
            return self.shell.set_status("متنی برای افزودن نیست.", "warn")
        self.run(
            "افزودن گروه‌ها به لیست همکاری",
            lambda: self.app.import_destinations(text, helper_pool=True),
            lambda result: self._imported(result, clear=True),
        )

    def _extract_groups(self) -> None:
        def work():
            from ..platforms import telegram_joiner

            joiner = telegram_joiner.build(self.app.config, allow_prompt=False)
            found = asyncio.run(joiner.export_all_groups())
            result = self.app.import_helper_groups(found)
            result["found"] = len(found)
            return result

        self.run("استخراج گروه‌های اکانت", work, self._imported)

    def _imported(self, result, clear: bool = False) -> None:
        imported = len(result.get("imported") or [])
        existing = len(result.get("existing") or [])
        errors = len(result.get("errors") or [])
        found = result.get("found")
        prefix = f"{found} گروه پیدا شد؛ " if found is not None else ""
        self.shell.set_status(
            f"{prefix}{imported} گروه به لیست همکاری اضافه شد، {existing} تکراری، "
            f"{errors} خطا.",
            "ok" if imported or existing else "warn",
        )
        if clear:
            self.paste.delete("1.0", "end")
        self.refresh()

    # ------------------------------------------------------------------- data

    def load(self):
        return {"groups": self.app.helper_pool_rows()}

    def apply(self, data) -> None:
        self._rows = {row["id"]: row for row in data["groups"]}
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (vm.fa_int(index), row["title"], row["external_id"],
                     "دارد" if row["invite_link"] else "—",
                     "✅" if row["enabled"] else "⛔"),
                    "ok" if row["enabled"] else "muted",
                )
                for index, row in enumerate(data["groups"], start=1)
            ],
        )

    def _remove_from_pool(self) -> None:
        destination_id = selected_id(self.tree)
        if destination_id is None:
            return self.shell.set_status("یک گروه را انتخاب کنید.", "warn")
        row = self._rows.get(destination_id) or {}
        if not messagebox.askyesno(
            "حذف از لیست همکاری",
            f"«{row.get('title', '')}» از لیست همکاری حذف شود؟ (گروه حذف نمی‌شود)",
            parent=self.shell.root,
        ):
            return
        self.app.set_destination_helper_pool(destination_id, False, actor="desktop")
        self.shell.set_status("گروه از لیست همکاری خارج شد.", "ok")
        self.refresh()


class SubBotsPage(LivePage):
    """One-click sub-bot builder: token in, live menu bot out."""

    LOAD_LABEL = "دریافت ربات‌های زیرمجموعه"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: dict[int, dict] = {}
        self._config: dict | None = None
        self._account_id: int | None = None
        self._shown: int | None = None
        self.heading("ربات‌ساز یک‌کلیکی زیرمجموعه")

        create = panel(self)
        create.pack(fill="x", pady=(0, 8))
        self.caption_bar(create, "توکن ربات را وارد کن؛ بقیهٔ کارها خودکار انجام می‌شود")
        row = tk.Frame(create, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))
        self.name_var = tk.StringVar()
        self.token_var = tk.StringVar()
        self.field(row, "نام نمایشی", self.name_var, 18)
        self.field(row, "توکن BotFather", self.token_var, 38, show="•")
        action_button(row, "🚀 ساخت و راه‌اندازی", self._create, tone="accent").pack(
            side="right", padx=10
        )
        tk.Label(
            create,
            text=(
                "با یک کلیک: getMe → ثبت ربات → setMyCommands → deleteWebhook "
                "→ ساخت کیبوردها → شروع پاسخ‌گویی زنده"
            ),
            bg=PANEL, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
        ).pack(fill="x", padx=16, pady=(0, 10))

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame,
            ("ربات", "شناسه", "پاسخ‌گویی", "هوش مصنوعی", "منو", "دکمه",
             "پاسخ‌ها", "آخرین نظرسنجی", "آخرین خطا"),
            widths={"ربات": 150, "شناسه": 55, "پاسخ‌گویی": 80,
                    "هوش مصنوعی": 90, "منو": 50, "دکمه": 50, "پاسخ‌ها": 60,
                    "آخرین نظرسنجی": 120, "آخرین خطا": 200},
            height=6,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(table_frame, self.tree)

        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", pady=6)
        action_button(toolbar, "▶️ شروع پاسخ‌گویی", lambda: self._toggle(True),
                      tone="accent").pack(side="right", padx=4)
        action_button(toolbar, "⏸ توقف", lambda: self._toggle(False)).pack(
            side="right", padx=4
        )
        action_button(
            toolbar, "🤖 پاسخ هوشمند", self._toggle_ai,
        ).pack(side="right", padx=4)
        action_button(toolbar, "🗑 حذف ربات", self._remove, tone="danger").pack(
            side="right", padx=4
        )
        action_button(
            toolbar, "♻️ همگام‌سازی متن رسمی", self._sync_branding,
        ).pack(side="right", padx=4)
        action_button(toolbar, "بارخوانی", self.refresh).pack(side="left", padx=4)

        editor = panel(self)
        editor.pack(fill="both", expand=True, pady=(4, 0))
        self.caption_bar(editor, "پیکربندی ربات انتخاب‌شده (دکمه‌ها، منوها، پاسخ‌ها)")

        welcome_row = tk.Frame(editor, bg=PANEL)
        welcome_row.pack(fill="x", padx=14, pady=(6, 2))
        tk.Label(
            welcome_row, text="پیام خوش‌آمدگویی", bg=PANEL, fg=MUTED,
            font=self.shell.fonts["small"],
        ).pack(side="right", padx=(0, 8))
        self.welcome_text = tk.Text(
            welcome_row, height=5, bg=FIELD, fg=FG, insertbackground=FG,
            relief="flat", font=self.shell.fonts["base"], wrap="word",
        )
        self.welcome_text.pack(side="right", fill="x", expand=True, padx=4)
        action_button(welcome_row, "♻️ متن رسمی", self._reset_welcome).pack(
            side="left", padx=4
        )

        profile_box = tk.Frame(editor, bg=PANEL)
        profile_box.pack(fill="x", padx=14, pady=(2, 4))
        self.profile_name_var = tk.StringVar()
        self.profile_short_var = tk.StringVar()
        self.profile_desc_var = tk.StringVar()
        self.profile_photo_var = tk.StringVar()
        self.field(profile_box, "نام ربات", self.profile_name_var, 18)
        self.field(profile_box, "Bio کوتاه", self.profile_short_var, 28)
        action_button(
            profile_box, "🎭 اعمال پروفایل", self._apply_profile, tone="accent"
        ).pack(side="left", padx=4)
        profile_photo_row = tk.Frame(editor, bg=PANEL)
        profile_photo_row.pack(fill="x", padx=14, pady=(0, 6))
        self.field(profile_photo_row, "دربارهٔ ربات", self.profile_desc_var, 34)
        self.field(profile_photo_row, "عکس پروفایل (JPG)", self.profile_photo_var, 26)
        action_button(profile_photo_row, "📷 انتخاب فایل", self._pick_photo).pack(
            side="right", padx=4
        )

        self.commands_var = tk.StringVar()
        commands_row = tk.Frame(editor, bg=PANEL)
        commands_row.pack(fill="x", padx=14, pady=4)
        self.field(commands_row, "دستورها (با کاما)", self.commands_var, 46)

        menu_row = tk.Frame(editor, bg=PANEL)
        menu_row.pack(fill="x", padx=14, pady=4)
        self.menu_var = tk.StringVar()
        self.menu_combo = ttk.Combobox(
            menu_row, textvariable=self.menu_var, state="readonly", width=18,
            justify="right",
        )
        self.menu_combo.pack(side="right", padx=4)
        self.menu_combo.bind("<<ComboboxSelected>>", self._load_menu)
        tk.Label(menu_row, text="منو", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        self.menu_title_var = tk.StringVar()
        self.menu_text_var = tk.StringVar()
        self.field(menu_row, "عنوان", self.menu_title_var, 16)
        self.field(menu_row, "متن", self.menu_text_var, 34)
        action_button(menu_row, "ثبت منو", self._save_menu).pack(side="right", padx=4)

        buttons_frame = tk.Frame(editor, bg=PANEL)
        buttons_frame.pack(fill="both", expand=True, padx=14, pady=(4, 0))
        self.button_tree = build_tree(
            buttons_frame,
            ("متن", "صفحه‌کلید", "اکشن", "منو", "مقصد/پاسخ"),
            widths={"متن": 150, "صفحه‌کلید": 80, "اکشن": 70, "منو": 70,
                    "مقصد/پاسخ": 320},
            height=5,
        )
        self.button_tree.bind("<<TreeviewSelect>>", self._load_button)
        attach_scroll(buttons_frame, self.button_tree)

        button_form = tk.Frame(editor, bg=PANEL)
        button_form.pack(fill="x", padx=14, pady=4)
        self.label_var = tk.StringVar()
        self.keyboard_var = tk.StringVar(value="inline")
        self.action_var = tk.StringVar(value="text")
        self.target_var = tk.StringVar()
        self.response_var = tk.StringVar()
        self.field(button_form, "متن دکمه", self.label_var, 14)
        ttk.Combobox(
            button_form, textvariable=self.keyboard_var, state="readonly",
            values=("reply", "inline"), width=9, justify="right",
        ).pack(side="right", padx=4)
        ttk.Combobox(
            button_form, textvariable=self.action_var, state="readonly",
            values=("text", "menu", "url"), width=9, justify="right",
        ).pack(side="right", padx=4)
        self.field(button_form, "مقصد منو/URL", self.target_var, 16)
        self.field(button_form, "پاسخ", self.response_var, 26)

        button_tools = tk.Frame(editor, bg=PANEL)
        button_tools.pack(fill="x", padx=14, pady=(0, 4))
        action_button(button_tools, "افزودن دکمه", self._add_button).pack(
            side="right", padx=4
        )
        action_button(button_tools, "به‌روزرسانی دکمه", self._update_button).pack(
            side="right", padx=4
        )
        action_button(button_tools, "حذف دکمه", self._delete_button,
                      tone="danger").pack(side="right", padx=4)
        action_button(button_tools, "💾 ذخیره و انتشار", self._save,
                      tone="accent").pack(side="left", padx=4)

    # ------------------------------------------------------------------- data

    def load(self):
        return self.app.sub_bots.list_bots()

    def apply(self, data) -> None:
        self._rows = {int(row["account_id"]): row for row in data}
        fill_tree(
            self.tree,
            [
                (
                    row["account_id"],
                    (
                        ("@" + row["username"]) if row["username"] else (row["label"] or "—"),
                        vm.fa_int(row["account_id"]),
                        "روشن" if row["running"] else "خاموش",
                        "🤖 روشن" if row.get("ai_enabled") else "منوی معمولی",
                        vm.fa_int(row["menu_count"]),
                        vm.fa_int(row["button_count"]),
                        vm.fa_int(row["replies"]),
                        (row["last_poll_at"] or "—")[:19],
                        (row["last_error"] or "—")[:80],
                    ),
                    "ok" if row["running"] else ("bad" if row["last_error"] else "muted"),
                )
                for row in data
            ],
        )
        if self._account_id is None and data:
            self._account_id = int(data[0]["account_id"])
            self.tree.selection_set(str(self._account_id))
        if self._account_id is not None and self._shown != self._account_id:
            self._load_editor(self._account_id)

    def _on_select(self, _event=None) -> None:
        item = selected_text(self.tree)
        if item and item.isdigit() and int(item) != self._account_id:
            self._account_id = int(item)
            self._shown = None
            self._load_editor(self._account_id)

    def _load_editor(self, account_id: int) -> None:
        row = self._rows.get(int(account_id))
        if row is None:
            return
        config = row.get("config") or {}
        if not isinstance(config, dict) or not config.get("menus"):
            config = sub_bots.default_config()
        self._config = config
        self._shown = int(account_id)
        self.welcome_text.delete("1.0", "end")
        self.welcome_text.insert("1.0", str(config.get("welcome") or ""))
        profile = config.get("profile")
        if not isinstance(profile, dict) or not profile:
            profile = sub_bots.DEFAULT_PROFILE
        self.profile_name_var.set(str(profile.get("name") or ""))
        self.profile_short_var.set(str(profile.get("short") or ""))
        self.profile_desc_var.set(str(profile.get("description") or ""))
        self.profile_photo_var.set(str(profile.get("photo") or ""))
        self.commands_var.set(
            ", ".join(
                "/" + str(item.get("command") or "")
                for item in (config.get("commands") or [])
            )
        )
        menus = [str(item.get("id") or "") for item in config.get("menus") or []]
        self.menu_combo["values"] = menus
        current = self.menu_var.get()
        if current not in menus:
            self.menu_var.set(menus[0] if menus else "main")
        self._load_menu()
        self._fill_buttons()

    def _reset_welcome(self) -> None:
        """Put the official welcome text back into the editor field."""
        self.welcome_text.delete("1.0", "end")
        self.welcome_text.insert("1.0", sub_bots.DEFAULT_WELCOME)

    def _pick_photo(self) -> None:
        path = filedialog.askopenfilename(
            title="عکس پروفایل ربات (JPG)",
            filetypes=[("JPEG", "*.jpg *.jpeg"), ("همهٔ فایل‌ها", "*.*")],
        )
        if path:
            self.profile_photo_var.set(path)

    def _profile_payload(self) -> dict:
        return {
            "name": self.profile_name_var.get().strip(),
            "short": self.profile_short_var.get().strip(),
            "description": self.profile_desc_var.get().strip(),
            "photo": self.profile_photo_var.get().strip(),
        }

    def _apply_profile(self) -> None:
        """Save the profile text/photo, then write it onto the bot itself."""
        if self._config is None or self._account_id is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        self._config["profile"] = self._profile_payload()
        account_id = self._account_id
        payload = json.loads(json.dumps(self._config, ensure_ascii=False))

        def work():
            self.app.sub_bots.save(account_id, payload)
            return self.app.sub_bots.apply_profile(account_id)

        self.run("اعمال پروفایل ربات", work, done=lambda _result: self.refresh())

    def _sync_branding(self) -> None:
        """Move every stored sub-bot to the official welcome and menu."""
        self.run(
            "همگام‌سازی متن رسمی",
            lambda: self.app.sub_bots.sync_branding(),
            done=self._after_branding_sync,
        )

    def _after_branding_sync(self, result) -> None:
        result = result or {}
        upgraded = len(result.get("upgraded") or [])
        failed = result.get("failed") or []
        messagebox.showinfo(
            "همگام‌سازی متن رسمی",
            f"{vm.fa_int(upgraded)} ربات به متن و منوی رسمی ارتقا یافت."
            + (f"\n{vm.fa_int(len(failed))} ربات رد شد." if failed else ""),
            parent=self,
        )
        self.refresh()

    def _fill_buttons(self) -> None:
        if self._config is None:
            return
        fill_tree(
            self.button_tree,
            [
                (
                    index,
                    (
                        button.get("label") or "",
                        button.get("keyboard") or "",
                        button.get("action") or "",
                        button.get("menu") or "",
                        (button.get("target") or button.get("response") or "")[:70],
                    ),
                    "inline" if button.get("keyboard") == "inline" else None,
                )
                for index, button in enumerate(self._config.get("buttons") or [])
            ],
        )

    def _load_menu(self, _event=None) -> None:
        if self._config is None:
            return
        menu_id = self.menu_var.get()
        menu = next(
            (item for item in self._config.get("menus") or []
             if item.get("id") == menu_id),
            None,
        )
        self.menu_title_var.set(str((menu or {}).get("title") or ""))
        self.menu_text_var.set(str((menu or {}).get("text") or ""))

    def _load_button(self, _event=None) -> None:
        if self._config is None:
            return
        item = selected_text(self.button_tree)
        if not item or not item.isdigit():
            return
        buttons = self._config.get("buttons") or []
        index = int(item)
        if not 0 <= index < len(buttons):
            return
        button = buttons[index]
        self.label_var.set(str(button.get("label") or ""))
        self.keyboard_var.set(str(button.get("keyboard") or "inline"))
        self.action_var.set(str(button.get("action") or "text"))
        self.menu_var.set(str(button.get("menu") or "main"))
        self.target_var.set(str(button.get("target") or ""))
        self.response_var.set(str(button.get("response") or ""))

    # ---------------------------------------------------------------- actions

    def _create(self) -> None:
        token = self.token_var.get().strip()
        if ":" not in token:
            return self.shell.set_status("قالب توکن باید <id>:<secret> باشد.", "warn")
        name = self.name_var.get().strip() or "sub-bot"
        self.token_var.set("")
        self.run("ساخت ربات زیرمجموعه", lambda: self.app.sub_bots.create(name, token))

    def _toggle(self, enabled: bool) -> None:
        if self._account_id is None:
            return self.shell.set_status("یک ربات را انتخاب کنید.", "warn")
        account_id = self._account_id
        self.run(
            "فعال/غیرفعال کردن پاسخ‌گویی",
            lambda: self.app.sub_bots.set_enabled(account_id, enabled),
        )

    def _remove(self) -> None:
        if self._account_id is None:
            return self.shell.set_status("یک ربات را انتخاب کنید.", "warn")
        account_id = self._account_id
        if not messagebox.askyesno(
            "حذف ربات زیرمجموعه",
            "این ربات و پیکربندی منوهایش حذف شود؟",
            parent=self.shell.root,
        ):
            return
        self._account_id = None
        self._shown = None
        self.run("حذف ربات", lambda: self.app.sub_bots.remove(account_id))

    def _toggle_ai(self, *_args) -> None:
        """Flip the selected bot between the assistant and the plain menu."""
        if self._account_id is None:
            return self.shell.set_status("یک ربات را انتخاب کنید.", "warn")
        account_id = int(self._account_id)
        row = self._rows.get(account_id) or {}
        enabled = not bool(row.get("ai_enabled"))
        self.run(
            "فعال/غیرفعال کردن پاسخ هوشمند",
            lambda: self.app.sub_bots.set_ai_enabled(account_id, enabled),
            done=lambda _result: self.refresh(),
        )

    def _menu_ids(self) -> list[str]:
        return [
            str(item.get("id") or "")
            for item in (self._config or {}).get("menus") or []
        ]

    def _save_menu(self) -> None:
        if self._config is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        menu_id = (self.menu_var.get() or "").strip()
        if not menu_id:
            return self.shell.set_status("منوی مقصد را انتخاب کنید.", "warn")
        menu = {
            "id": menu_id,
            "title": self.menu_title_var.get().strip() or menu_id,
            "text": self.menu_text_var.get().strip() or "…",
        }
        menus = list(self._config.get("menus") or [])
        for index, item in enumerate(menus):
            if item.get("id") == menu_id:
                menus[index] = menu
                break
        else:
            menus.append(menu)
        self._config["menus"] = menus
        self.menu_combo["values"] = [item["id"] for item in menus]
        self.shell.set_status(
            "منو در حافظهٔ صفحه ثبت شد؛ با «ذخیره و انتشار» اعمال شود.", "ok"
        )

    def _button_payload(self) -> dict:
        label = self.label_var.get().strip()
        if not label:
            raise ValidationError("متن دکمه را وارد کنید.")
        action = self.action_var.get().strip() or "text"
        target = self.target_var.get().strip()
        response = self.response_var.get().strip()
        if action == "menu" and target not in self._menu_ids():
            raise ValidationError("منوی مقصد دکمه وجود ندارد.")
        if action == "url" and not target.startswith(("http://", "https://")):
            raise ValidationError("مقصد دکمهٔ URL باید با http(s) شروع شود.")
        if action == "text" and not response:
            raise ValidationError("پاسخ دکمه را وارد کنید.")
        return {
            "label": label,
            "keyboard": self.keyboard_var.get().strip() or "inline",
            "action": action,
            "menu": self.menu_var.get().strip() or "main",
            "target": target,
            "response": response,
        }

    def _add_button(self) -> None:
        if self._config is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        try:
            payload = self._button_payload()
        except ValidationError as exc:
            return self.invalid(exc)
        buttons = list(self._config.get("buttons") or [])
        payload["id"] = f"btn-{len(buttons) + 1}"
        buttons.append(payload)
        self._config["buttons"] = buttons
        self._fill_buttons()

    def _update_button(self) -> None:
        if self._config is None:
            return
        item = selected_text(self.button_tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک دکمه را از جدول انتخاب کنید.", "warn")
        try:
            payload = self._button_payload()
        except ValidationError as exc:
            return self.invalid(exc)
        buttons = list(self._config.get("buttons") or [])
        index = int(item)
        if not 0 <= index < len(buttons):
            return
        payload["id"] = buttons[index].get("id") or f"btn-{index + 1}"
        buttons[index] = payload
        self._config["buttons"] = buttons
        self._fill_buttons()

    def _delete_button(self) -> None:
        if self._config is None:
            return
        item = selected_text(self.button_tree)
        if not item or not item.isdigit():
            return self.shell.set_status("یک دکمه را از جدول انتخاب کنید.", "warn")
        buttons = list(self._config.get("buttons") or [])
        index = int(item)
        if 0 <= index < len(buttons):
            buttons.pop(index)
            self._config["buttons"] = buttons
            self._fill_buttons()

    def _save(self) -> None:
        if self._config is None or self._account_id is None:
            return self.shell.set_status("ابتدا یک ربات را انتخاب کنید.", "warn")
        self._config["welcome"] = self.welcome_text.get("1.0", "end").strip()
        commands = []
        for part in self.commands_var.get().split(","):
            name = part.strip().lstrip("/").lower()
            if name:
                commands.append({"command": name, "description": name})
        if commands:
            self._config["commands"] = commands
        account_id = self._account_id
        self._config["profile"] = self._profile_payload()
        payload = json.loads(json.dumps(self._config, ensure_ascii=False))
        self.run(
            "ذخیره و انتشار ربات",
            lambda: self.app.sub_bots.save(account_id, payload),
            done=lambda _result: self.refresh(),
        )


class CustomizationPage(Page):
    """Live appearance/branding studio — everything persists in settings."""

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self.heading("شخصی‌سازی ظاهر و رفتار")
        prefs = dict(self.shell.prefs)

        theme_frame = panel(self)
        theme_frame.pack(fill="x", pady=(0, 8))
        self.caption_bar(theme_frame, "تم و رنگ")
        row = tk.Frame(theme_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.theme_var = tk.StringVar()
        labels = {item["label"]: key for key, item in ui_preferences.THEMES.items()}
        self._theme_labels = labels
        ttk.Combobox(
            row, textvariable=self.theme_var, state="readonly", width=20,
            justify="right", values=list(labels),
        ).pack(side="right", padx=4)
        current = ui_preferences.THEMES.get(
            str(prefs.get("theme")), ui_preferences.THEMES["obsidian"]
        )
        self.theme_var.set(current["label"])
        tk.Label(row, text="تم", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        self.accent_var = tk.StringVar(value=str(prefs.get("accent") or ""))
        self.background_var = tk.StringVar(value=str(prefs.get("background") or ""))
        self.field(row, "رنگ Accent (#RRGGBB)", self.accent_var, 12)
        self.field(row, "رنگ پس‌زمینه", self.background_var, 12)

        type_frame = panel(self)
        type_frame.pack(fill="x", pady=(0, 8))
        self.caption_bar(type_frame, "فونت و تراکم جدول‌ها")
        row = tk.Frame(type_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.font_var = tk.StringVar(value=str(prefs.get("font_family") or "Tahoma"))
        families = set(tkfont.families(self.shell.root))
        consistent = [name for name in PERSIAN_FONTS if name in families]
        ttk.Combobox(
            row, textvariable=self.font_var, width=18, justify="right",
            values=consistent or sorted(families)[:40],
        ).pack(side="right", padx=4)
        tk.Label(row, text="فونت", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        size_labels = {"کوچک": "small", "متوسط": "medium", "بزرگ": "large"}
        self._size_labels = size_labels
        reverse_size = {value: key for key, value in size_labels.items()}
        self.font_size_var = tk.StringVar(
            value=reverse_size.get(str(prefs.get("font_size")), "متوسط")
        )
        ttk.Combobox(
            row, textvariable=self.font_size_var, state="readonly", width=10,
            justify="right", values=list(size_labels),
        ).pack(side="right", padx=4)
        density_labels = {"فشرده": "compact", "راحت": "comfortable"}
        self._density_labels = density_labels
        reverse_density = {value: key for key, value in density_labels.items()}
        self.density_var = tk.StringVar(
            value=reverse_density.get(str(prefs.get("density")), "راحت")
        )
        ttk.Combobox(
            row, textvariable=self.density_var, state="readonly", width=10,
            justify="right", values=list(density_labels),
        ).pack(side="right", padx=4)
        tk.Label(row, text="تراکم جدول", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))

        brand_frame = panel(self)
        brand_frame.pack(fill="x", pady=(0, 8))
        self.caption_bar(brand_frame, "برندینگ و پیام‌ها")
        row = tk.Frame(brand_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 6))
        self.brand_var = tk.StringVar(value=str(prefs.get("brand_name") or ""))
        self.title_var = tk.StringVar(value=str(prefs.get("app_title") or ""))
        self.field(row, "نام برند", self.brand_var, 20)
        self.field(row, "عنوان برنامه", self.title_var, 34)
        row = tk.Frame(brand_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 6))
        self.template_var = tk.StringVar(value=str(prefs.get("message_template") or ""))
        self.field(row, "قالب پیام (باید {text} داشته باشد)", self.template_var, 40)
        row = tk.Frame(brand_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.signature_var = tk.StringVar(value=str(prefs.get("signature") or ""))
        self.field(row, "امضای خودکار پست‌ها", self.signature_var, 46)
        row = tk.Frame(brand_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 6))
        self.rewrite_links_var = tk.BooleanVar(
            value=bool(prefs.get("rewrite_source_links"))
        )
        self.strip_phone_var = tk.BooleanVar(
            value=bool(prefs.get("strip_phone_numbers"))
        )
        self.banned_words_var = tk.StringVar(
            value=", ".join(str(word) for word in prefs.get("banned_words") or [])
        )
        for label, variable in (
            ("جایگزینی لینک/آیدی منبع با مقصد", self.rewrite_links_var),
            ("حذف شماره تلفن‌ها", self.strip_phone_var),
        ):
            tk.Checkbutton(
                row, text=label, variable=variable, bg=PANEL, fg=FG,
                activebackground=PANEL, activeforeground=FG, selectcolor=FIELD,
                font=self.shell.fonts["small"], highlightthickness=0,
            ).pack(side="right", padx=6)
        row = tk.Frame(brand_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.field(row, "کلمات تبلیغاتی ممنوعه (با کاما)", self.banned_words_var, 46)

        layout_frame = panel(self)
        layout_frame.pack(fill="x", pady=(0, 8))
        self.caption_bar(layout_frame, "چیدمان پنل‌ها (اختیاری)")
        row = tk.Frame(layout_frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.hidden_var = tk.StringVar(
            value=", ".join(str(item) for item in prefs.get("hidden_panels") or [])
        )
        self.order_var = tk.StringVar(
            value=", ".join(str(item) for item in prefs.get("panel_order") or [])
        )
        self.field(row, "پنل‌های مخفی (کلید با کاما)", self.hidden_var, 26)
        self.field(row, "ترتیب پنل‌ها", self.order_var, 34)

        actions = tk.Frame(self, bg=BG)
        actions.pack(fill="x")
        action_button(actions, "💾 ذخیره و اعمال زنده", self._save,
                      tone="accent").pack(side="right", padx=4)
        action_button(actions, "بازگشت به پیش‌فرض", self._reset).pack(
            side="right", padx=4
        )
        action_button(
            actions, "🪟 باز کردن کنسول وب (ورود خودکار)",
            self.shell.open_web_console,
        ).pack(side="left", padx=4)

    def _payload(self) -> dict:
        return {
            "theme": self._theme_labels.get(self.theme_var.get(), "obsidian"),
            "accent": self.accent_var.get().strip(),
            "background": self.background_var.get().strip(),
            "font_family": self.font_var.get().strip() or "Tahoma",
            "font_size": self._size_labels.get(self.font_size_var.get(), "medium"),
            "density": self._density_labels.get(self.density_var.get(), "comfortable"),
            "app_title": self.title_var.get().strip(),
            "brand_name": self.brand_var.get().strip(),
            "message_template": self.template_var.get().strip(),
            "signature": self.signature_var.get().strip(),
            "rewrite_source_links": bool(self.rewrite_links_var.get()),
            "strip_phone_numbers": bool(self.strip_phone_var.get()),
            "banned_words": [
                part.strip() for part in self.banned_words_var.get().split(",") if part.strip()
            ],
            "hidden_panels": [
                part.strip() for part in self.hidden_var.get().split(",") if part.strip()
            ],
            "panel_order": [
                part.strip() for part in self.order_var.get().split(",") if part.strip()
            ],
        }

    def _save(self) -> None:
        try:
            prefs = ui_preferences.save(self.app.db, self._payload())
        except ui_preferences.PreferenceError as exc:
            return self.invalid(exc)
        self.shell.apply_preferences(prefs)
        self.shell.set_status("ظاهر برنامه به‌روزرسانی شد و ذخیره گردید.", "ok")

    def _reset(self) -> None:
        prefs = ui_preferences.save(self.app.db, {})
        self.shell.apply_preferences(prefs)
        self.shell.set_status("تنظیمات ظاهری به پیش‌فرض برگشت.", "ok")


class OnboardingPage(LivePage):
    """Two dedicated bots + mandatory channel + explicit consent, per subscriber."""

    LOAD_LABEL = "دریافت وضعیت جذب مشترکین"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._summary: dict = {"policy": {}, "rows": [], "total": 0}
        self.heading("جذب مشترک: دو ربات اختصاصی + کانال اجباری")
        self.caption_bar(
            self,
            "بدون تأیید دو ربات متفاوت (getMe)، عضویت در کانال رسمی "
            "(getChatMember) و رضایت صریح، اشتراک فعال نمی‌شود. خطای بررسی "
            "هرگز عضویت را تأیید نمی‌کند.",
        )

        policy_panel = panel(self)
        policy_panel.pack(fill="x", pady=(0, 8))
        self.caption_bar(policy_panel, "سیاست کانال اجباری و ربات بررسی‌کننده")
        policy_row = tk.Frame(policy_panel, bg=PANEL)
        policy_row.pack(fill="x", padx=14, pady=(0, 12))
        self.chat_var = tk.StringVar()
        self.verifier_var = tk.StringVar()
        self.enabled_var = tk.BooleanVar(value=False)
        self.field(policy_row, "کانال (@username یا -100…)", self.chat_var, 26)
        self.field(policy_row, "شناسهٔ ربات بررسی‌کننده", self.verifier_var, 12)
        tk.Checkbutton(
            policy_row, text="اجباری", variable=self.enabled_var, bg=PANEL, fg=FG,
            selectcolor=BG, activebackground=PANEL, activeforeground=FG,
            font=self.shell.fonts["small"],
        ).pack(side="right", padx=6)
        action_button(policy_row, "ذخیرهٔ سیاست", self._save_policy,
                      tone="accent").pack(side="right", padx=6)

        ops_panel = panel(self)
        ops_panel.pack(fill="x", pady=(0, 8))
        self.caption_bar(ops_panel, "ثبت شرایط مشترک انتخاب‌شده")
        ops_row = tk.Frame(ops_panel, bg=PANEL)
        ops_row.pack(fill="x", padx=14, pady=(0, 6))
        self.telegram_var = tk.StringVar()
        self.slot1_var = tk.StringVar()
        self.slot2_var = tk.StringVar()
        self.field(ops_row, "شناسهٔ عددی تلگرام", self.telegram_var, 14)
        action_button(ops_row, "ثبت شناسه", self._identify).pack(side="right", padx=4)
        action_button(ops_row, "✅ ثبت رضایت", self._consent).pack(side="right", padx=4)

        bots_row = tk.Frame(ops_panel, bg=PANEL)
        bots_row.pack(fill="x", padx=14, pady=(0, 6))
        self.field(bots_row, "توکن ربات ۱", self.slot1_var, 30, show="•")
        action_button(bots_row, "اتصال ربات ۱", lambda: self._attach(1)).pack(
            side="right", padx=4
        )
        self.field(bots_row, "توکن ربات ۲", self.slot2_var, 30, show="•")
        action_button(bots_row, "اتصال ربات ۲", lambda: self._attach(2)).pack(
            side="right", padx=4
        )

        check_row = tk.Frame(ops_panel, bg=PANEL)
        check_row.pack(fill="x", padx=14, pady=(0, 12))
        action_button(check_row, "بررسی عضویت کانال", self._check_channel,
                      tone="accent").pack(side="right", padx=4)
        action_button(check_row, "بررسی مجدد ربات ۱", lambda: self._reverify(1)).pack(
            side="right", padx=4
        )
        action_button(check_row, "بررسی مجدد ربات ۲", lambda: self._reverify(2)).pack(
            side="right", padx=4
        )
        action_button(check_row, "⛔ قطع ربات ۱", lambda: self._revoke(1),
                      tone="danger").pack(side="right", padx=4)
        action_button(check_row, "⛔ قطع ربات ۲", lambda: self._revoke(2),
                      tone="danger").pack(side="right", padx=4)
        action_button(check_row, "بازبینی همه", self._verify_all).pack(side="left", padx=4)
        action_button(check_row, "بارخوانی", self.refresh).pack(side="left", padx=4)

        dest_row = tk.Frame(ops_panel, bg=PANEL)
        dest_row.pack(fill="x", padx=14, pady=(0, 6))
        self.dest_ref_var = tk.StringVar()
        self.dest_slot_var = tk.StringVar(value="1")
        self.field(dest_row, "مقصد (@username یا -100…)", self.dest_ref_var, 28)
        tk.Label(dest_row, text="اسلات", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 4))
        ttk.Combobox(
            dest_row, textvariable=self.dest_slot_var, values=("1", "2"),
            width=4, state="readonly", justify="right",
        ).pack(side="right")
        action_button(
            dest_row, "بررسی دسترسی ربات در مقصد", self._check_destination,
            tone="accent",
        ).pack(side="right", padx=6)
        self.dest_result = tk.Label(
            ops_panel, text="نتیجهٔ بررسی مقصد اینجا نمایش داده می‌شود: عضو / مجاز به ارسال / خطا.",
            bg=PANEL, fg=MUTED, font=self.shell.fonts["small"], anchor="e",
            justify="right", wraplength=900,
        )
        self.dest_result.pack(fill="x", padx=14, pady=(0, 10))

        table_frame = panel(self)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame,
            ("مشتری", "تلگرام", "ربات ۱", "ربات ۲", "کانال", "رضایت",
             "وضعیت", "فعال از", "آخرین خطا"),
            widths={"مشتری": 110, "تلگرام": 100, "ربات ۱": 110, "ربات ۲": 110,
                    "کانال": 95, "رضایت": 70, "وضعیت": 110, "فعال از": 110,
                    "آخرین خطا": 200},
            height=8,
        )
        attach_scroll(table_frame, self.tree)

        self.footer = tk.Label(
            self, text="", bg=BG, fg=MUTED, font=self.shell.fonts["small"],
            anchor="e", justify="right", wraplength=900,
        )
        self.footer.pack(fill="x", pady=(4, 0))

    # ------------------------------------------------------------------- data

    def load(self):
        return self.app.onboarding.summary()

    def apply(self, data) -> None:
        self._summary = data or {"policy": {}, "rows": [], "total": 0}
        policy = self._summary.get("policy") or {}
        if not self.chat_var.get():
            self.chat_var.set(str(policy.get("chat_ref") or ""))
        if not self.verifier_var.get():
            self.verifier_var.set(
                str(policy.get("verifier_account_id") or "")
                if policy.get("verifier_account_id") else ""
            )
        self.enabled_var.set(bool(policy.get("enabled")))
        rows = self._summary.get("rows") or []
        fill_tree(
            self.tree,
            [
                (
                    int(row["customer_id"]),
                    (
                        row.get("code") or f"#{row['customer_id']}",
                        row.get("telegram_user_id") or "—",
                        self._slot_cell(row.get("slot1") or {}),
                        self._slot_cell(row.get("slot2") or {}),
                        row.get("channel", {}).get("status_fa") or "—",
                        "ثبت‌شده" if (row.get("consent") or {}).get("given") else "ثبت نشده",
                        row.get("state_fa") or row.get("state") or "—",
                        (row.get("activated_at") or "—")[:19],
                        self._error(row)[:120],
                    ),
                    self._tone(row),
                )
                for row in rows
            ],
        )
        self.footer.configure(
            text=(
                f"سیاست: {'اجباری' if policy.get('enabled') else 'غیراجباری'} | "
                f"کانال: {policy.get('chat_ref') or '—'} | "
                f"ربات بررسی‌کننده: #{policy.get('verifier_account_id') or '—'} | "
                f"مشترکین: {vm.fa_int(len(rows))} | "
                f"آخرین بازبینی خودکار: "
                f"{(self._summary.get('last_scan_at') or '—')[:19]}"
            )
        )

    @staticmethod
    def _slot_cell(slot: dict) -> str:
        if not slot.get("has_token"):
            return "—"
        name = slot.get("username") or f"id:{slot.get('bot_user_id') or '?'}"
        return f"{name} ({slot.get('status_fa') or slot.get('status') or '—'})"

    @staticmethod
    def _error(row: dict) -> str:
        parts = [
            (row.get("slot1") or {}).get("last_error") or "",
            (row.get("slot2") or {}).get("last_error") or "",
            (row.get("channel") or {}).get("error") or "",
        ]
        return " | ".join(part for part in parts if part) or "—"

    @staticmethod
    def _tone(row: dict) -> str:
        state = row.get("state")
        return "ok" if state == "verified" else (
            "bad" if state in ("needs_attention", "suspended") else "muted"
        )

    def _selected_id(self) -> int | None:
        text = selected_text(self.tree)
        if not text or not str(text).isdigit():
            self.shell.flash("ابتدا یک مشترک را از جدول انتخاب کنید.", "warn")
            return None
        return int(text)

    # ---------------------------------------------------------------- actions

    def _save_policy(self) -> None:
        try:
            verifier = int(self.verifier_var.get().strip() or "0")
        except ValueError:
            self.invalid(ValueError("شناسهٔ ربات بررسی‌کننده باید عدد باشد."))
            return
        self.run(
            "ذخیرهٔ سیاست کانال",
            lambda: self.app.onboarding.set_policy(
                chat_ref=self.chat_var.get().strip(),
                verifier_account_id=verifier,
                enabled=bool(self.enabled_var.get()),
                actor="desktop",
            ),
        )

    def _identify(self) -> None:
        customer_id = self._selected_id()
        if customer_id is None:
            return
        value = self.telegram_var.get().strip()
        self.telegram_var.set("")
        self.run(
            "ثبت شناسهٔ تلگرام",
            lambda: self.app.onboarding.set_telegram_user_id(
                customer_id, value, actor="desktop"
            ),
        )

    def _consent(self) -> None:
        customer_id = self._selected_id()
        if customer_id is None:
            return
        self.run(
            "ثبت رضایت",
            lambda: self.app.onboarding.record_consent(customer_id, actor="desktop"),
        )

    def _attach(self, slot: int) -> None:
        customer_id = self._selected_id()
        if customer_id is None:
            return
        variable = self.slot1_var if slot == 1 else self.slot2_var
        token = variable.get().strip()
        if not token:
            self.invalid(ValueError("توکن ربات را وارد کنید."))
            return
        variable.set("")
        self.run(
            f"اتصال ربات {slot}",
            lambda: self.app.onboarding.submit_bot(
                customer_id, slot, token, actor="desktop"
            ),
        )

    def _revoke(self, slot: int) -> None:
        customer_id = self._selected_id()
        if customer_id is None:
            return
        if not messagebox.askyesno(
            "قطع ربات",
            f"ربات {slot} از این مشترک قطع شود؟ تا اتصال دوباره، ارسال متوقف می‌شود.",
            parent=self.shell.root,
        ):
            return
        self.run(
            f"قطع ربات {slot}",
            lambda: self.app.onboarding.revoke_bot(customer_id, slot, actor="desktop"),
        )

    def _reverify(self, slot: int) -> None:
        customer_id = self._selected_id()
        if customer_id is None:
            return
        self.run(
            f"بررسی مجدد ربات {slot}",
            lambda: self.app.onboarding.reverify_bot(
                customer_id, slot, actor="desktop"
            ),
        )

    def _check_destination(self) -> None:
        """getChat + getChatMember for a destination with the selected bot."""
        customer_id = self._selected_id()
        if customer_id is None:
            return
        chat_ref = self.dest_ref_var.get().strip()
        if not chat_ref:
            self.invalid(
                ValueError("نشانی مقصد (@username یا شناسهٔ عددی) را وارد کنید.")
            )
            return
        try:
            slot = int(self.dest_slot_var.get().strip() or "1")
        except ValueError:
            slot = 1

        def work() -> dict:
            return self.app.onboarding.check_destination(
                customer_id, slot, chat_ref, actor="desktop"
            )

        self.run(
            f"بررسی دسترسی ربات {slot} در مقصد", work,
            done=self._destination_done,
        )

    def _destination_done(self, result) -> None:
        result = result or {}
        verified = result.get("status") == "verified"
        self.dest_result.configure(
            text=(
                f"مقصد «{result.get('chat_title') or result.get('chat_ref') or '—'}» | "
                f"عضو: {'بله' if result.get('is_member') else 'خیر'} | "
                f"ارسال: {'مجاز' if result.get('can_send') else 'غیرمجاز'}"
                + (f" | خطا: {result.get('error')}" if result.get("error") else "")
            ),
            fg=OK if verified else BAD,
        )
        self.refresh()

    def _check_channel(self) -> None:
        customer_id = self._selected_id()
        if customer_id is None:
            return
        self.run(
            "بررسی عضویت کانال",
            lambda: self.app.onboarding.check_channel(customer_id, actor="desktop"),
        )

    def _verify_all(self) -> None:
        self.run("بازبینی همهٔ مشترکین", lambda: self.app.onboarding.verify_all(
            actor="desktop"
        ))


class AccountGroupsPage(Page):
    """Login with the owner's own account and list every group/channel it has.

    Two sources: a live scan of the logged-in personal account (real links,
    invite links for private chats the account administers) and a Telegram
    Desktop JSON export read offline. Nothing is sent until the owner presses
    an action, and no token/hash/session string is rendered.
    """

    COLUMNS = ("عنوان", "نوع", "شناسه", "لینک", "اعضا", "یادداشت")

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._rows: list[dict] = []
        self._shown: list[dict] = []
        self._meta: dict = {}
        self._login = None
        self._poll_job = None
        self.heading("گروه‌های اکانت من")

        credentials = panel(self)
        credentials.pack(fill="x", pady=(0, 8))
        self.caption_bar(credentials, "اعتبارنامهٔ API تلگرام (لازم برای ورود با اکانت)")
        api_row = tk.Frame(credentials, bg=PANEL)
        api_row.pack(fill="x", padx=14, pady=(0, 4))
        self.api_label = tk.StringVar(value="main")
        self.api_id = tk.StringVar()
        self.api_hash = tk.StringVar()
        self.field(api_row, "برچسب", self.api_label, 12)
        self.field(api_row, "api_id", self.api_id, 10)
        self.field(api_row, "api_hash", self.api_hash, 30, show="•")
        action_button(api_row, "ذخیرهٔ اعتبارنامه", self._save_api_pair,
                      tone="accent").pack(side="right", padx=6)
        self.api_hint = tk.Label(
            credentials, text="", bg=PANEL, fg=MUTED, anchor="e",
            wraplength=980, justify="right", font=self.shell.fonts["small"],
        )
        self.api_hint.pack(fill="x", padx=14, pady=(0, 8))
        self._refresh_api_hint()

        login = panel(self)
        login.pack(fill="x", pady=(0, 8))
        self.caption_bar(login, "ورود با اکانت تلگرام (فقط برای استخراج گروه‌ها)")
        login_row = tk.Frame(login, bg=PANEL)
        login_row.pack(fill="x", padx=14, pady=(0, 6))
        self.phone = tk.StringVar()
        self.code = tk.StringVar()
        self.password = tk.StringVar()
        self.field(login_row, "شماره", self.phone, 16)
        action_button(login_row, "ارسال کد", self._start_login, tone="accent").pack(
            side="right", padx=6
        )
        self.field(login_row, "کد ورود", self.code, 8)
        action_button(login_row, "تأیید کد", self._submit_code).pack(side="right", padx=6)
        self.field(login_row, "رمز دو مرحله", self.password, 12, show="•")
        action_button(login_row, "ورود با رمز", self._submit_password).pack(
            side="right", padx=6
        )
        self.login_status = tk.Label(
            login,
            text="با اکانت خودتان وارد شوید تا فهرست کامل گروه‌ها و لینک‌ها ساخته شود.",
            bg=PANEL, fg=MUTED, anchor="e", wraplength=980, justify="right",
            font=self.shell.fonts["small"],
        )
        self.login_status.pack(fill="x", padx=14, pady=(0, 8))

        actions = panel(self)
        actions.pack(fill="x", pady=(0, 8))
        self.caption_bar(actions, "استخراج فهرست")
        buttons = tk.Frame(actions, bg=PANEL)
        buttons.pack(fill="x", padx=14, pady=(0, 4))
        action_button(
            buttons, "استخراج گروه‌های اکانت", self._scan, tone="accent"
        ).pack(side="right", padx=4)
        action_button(
            buttons, "خواندن از فایل اکسپورت…", self._read_export, tone="accent"
        ).pack(side="right", padx=4)
        self.include_channels = tk.BooleanVar(value=True)
        self.create_invites = tk.BooleanVar(value=False)
        self.include_left = tk.BooleanVar(value=False)
        tk.Checkbutton(
            buttons, text="گروه‌های خارج‌شده هم بیایند", variable=self.include_left,
            bg=PANEL, fg=FG, activebackground=PANEL, activeforeground=FG,
            selectcolor=FIELD, font=self.shell.fonts["small"], highlightthickness=0,
            command=self._render,
        ).pack(side="right", padx=6)
        tk.Checkbutton(
            buttons, text="کانال‌ها هم بیایند", variable=self.include_channels,
            bg=PANEL, fg=FG, activebackground=PANEL, activeforeground=FG,
            selectcolor=FIELD, font=self.shell.fonts["small"], highlightthickness=0,
        ).pack(side="right", padx=6)
        tk.Checkbutton(
            buttons, text="ساخت لینک دعوت برای خصوصی‌ها", variable=self.create_invites,
            bg=PANEL, fg=FG, activebackground=PANEL, activeforeground=FG,
            selectcolor=FIELD, font=self.shell.fonts["small"], highlightthickness=0,
        ).pack(side="right", padx=6)

        tools = tk.Frame(actions, bg=PANEL)
        tools.pack(fill="x", padx=14, pady=(0, 10))
        self.search_text = tk.StringVar()
        search = ttk.Entry(tools, textvariable=self.search_text, width=24,
                           justify="right")
        search.pack(side="right", padx=(0, 6))
        search.bind("<KeyRelease>", lambda _event: self._render())
        tk.Label(tools, text="جست‌وجو:", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=4)
        action_button(tools, "کپی لینک انتخاب‌شده", self._copy_selected).pack(
            side="right", padx=4
        )
        action_button(tools, "کپی همهٔ لینک‌ها", self._copy_all).pack(side="right", padx=4)
        action_button(tools, "ذخیره CSV", self._save_csv).pack(side="right", padx=4)
        action_button(
            tools, "افزودن به گروه‌های مقصد", self._import_destinations, tone="accent"
        ).pack(side="left", padx=4)

        self.summary = tk.Label(self, text="هنوز فهرستی خوانده نشده است.", bg=BG, fg=MUTED,
                                font=self.shell.fonts["small"], anchor="e")
        self.summary.pack(fill="x", pady=(0, 4))

        table_frame = tk.Frame(self, bg=BG)
        table_frame.pack(fill="both", expand=True)
        self.tree = build_tree(
            table_frame, self.COLUMNS,
            widths={"عنوان": 300, "نوع": 70, "شناسه": 130, "لینک": 230,
                    "اعضا": 70, "یادداشت": 230},
            height=16,
        )
        self.tree.bind("<Double-1>", lambda _event: self._copy_selected())
        attach_scroll(table_frame, self.tree)

    # ----------------------------------------------------------------- login

    def _flow(self):
        if self._login is None:
            from ..dashboard import TelegramLoginFlow

            self._login = TelegramLoginFlow(
                self.app.config, self.app.api_credentials
            )
        return self._login

    def _start_login(self) -> None:
        try:
            self._flow().start(self.phone.get().strip())
        except ValueError as exc:
            return self.invalid(exc)
        self._show_login_state()
        self._schedule_poll()

    def _submit_code(self) -> None:
        try:
            self._flow().submit(code=self.code.get().strip())
        except ValueError as exc:
            return self.invalid(exc)
        self._show_login_state()

    def _submit_password(self) -> None:
        try:
            self._flow().submit(password=self.password.get())
        except ValueError as exc:
            return self.invalid(exc)
        self._show_login_state()

    def _schedule_poll(self) -> None:
        if self._poll_job is not None:
            return

        def poll() -> None:
            self._poll_job = None
            if self.shell._closed:
                return
            state = self._show_login_state()
            if state in {"starting", "code", "password"}:
                self._poll_job = self.after(1000, poll)
            elif state == "done":
                self.shell.set_status("ورود انجام شد؛ حالا «استخراج گروه‌های اکانت» را بزنید.", "ok")
            elif state == "error":
                self.shell.set_status(self._flow().message, "bad")

        self._poll_job = self.after(1000, poll)

    def _show_login_state(self) -> str:
        flow = self._flow()
        self.login_status.configure(text=flow.message or "آماده")
        return str(flow.state)

    def _refresh_api_hint(self) -> None:
        tg = self.app.config.telegram
        if tg.api_id and tg.api_hash:
            self.api_hint.configure(
                text="اعتبارنامهٔ API آماده است؛ فقط شماره، کد ورود و (در صورت نیاز) رمز دو مرحله را وارد کن.",
                fg=OK,
            )
        else:
            self.api_hint.configure(
                text=(
                    "بدون api_id/api_hash ورود ممکن نیست: در my.telegram.org → API development tools "
                    "یک اپ بساز و همان دو مقدار را اینجا ذخیره کن (api_hash رمزنگاری‌شده ذخیره می‌شود)."
                ),
                fg=WARN,
            )

    def _save_api_pair(self) -> None:
        try:
            label = require_text(self.api_label.get() or "main", "برچسب", max_length=128)
            api_id = require_int(self.api_id.get(), "api_id", minimum=1)
            api_hash = require_text(self.api_hash.get(), "api_hash", max_length=128)
            if len(api_hash) < 16:
                raise ValidationError("api_hash کوتاه‌تر از حد معتبر است.")
        except ValidationError as exc:
            return self.invalid(exc)
        try:
            self.app.api_credentials.add(label, api_id, api_hash)
        except ValueError as exc:
            return self.invalid(exc)
        self.api_hash.set("")
        self.app.apply_stored_api_pair()
        self._refresh_api_hint()
        self.shell.set_status("اعتبارنامه ذخیره شد؛ حالا «ارسال کد» را بزنید.", "ok")

    # --------------------------------------------------------------- sources

    def _run(self, label: str, work, done) -> None:
        self.shell.run_async(label, work, done, self.show_error)

    def _scan(self) -> None:
        from ..platforms import account_groups

        include_channels = bool(self.include_channels.get())
        create_invites = bool(self.create_invites.get())

        def work():
            return account_groups.scan_account(
                self.app.config,
                include_channels=include_channels,
                create_invites=create_invites,
            )

        self._run("استخراج گروه‌های اکانت", work, self._applied)

    @staticmethod
    def _export_folder() -> Path:
        desktop = Path.home() / "Downloads" / "Telegram Desktop"
        return desktop if desktop.is_dir() else Path.home()

    def _read_export(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.shell.root,
            title="فایل result.json اکسپورت تلگرام",
            initialdir=str(self._export_folder()),
            filetypes=[("JSON", "*.json"), ("همهٔ فایل‌ها", "*.*")],
        )
        if not path:
            return
        from ..platforms import account_groups

        self._run(
            "خواندن فایل اکسپورت",
            lambda: account_groups.read_export(path),
            self._applied,
        )

    def _applied(self, result) -> None:
        account = result.get("account") or {}
        rows = result.get("rows") or []
        self._rows = rows
        source = "اکانت" if result.get("source") == "account" else "فایل اکسپورت"
        who = " ".join(
            part for part in (
                account.get("name", ""),
                f"@{account['username']}" if account.get("username") else "",
                account.get("phone_masked", ""),
            ) if part
        )
        self._meta = {"source": source, "who": who}
        bio_links = result.get("bio_links") or []
        if bio_links:
            self.shell.set_status("لینک‌های بیو اکانت: " + " , ".join(bio_links[:5]), "muted")
        else:
            self.shell.set_status(
                f"{vm.fa_int(len(rows))} گروه/کانال خوانده شد.",
                "ok" if rows else "warn",
            )
        self._render()

    # ----------------------------------------------------------------- render

    def _render(self) -> None:
        from ..platforms import account_groups

        rows = account_groups.filter_rows(
            self._rows,
            needle=self.search_text.get(),
            include_left=bool(self.include_left.get()),
        )
        self._shown = rows
        fill_tree(
            self.tree,
            [
                (
                    index,
                    (
                        row.get("title", ""),
                        KIND_FA_GROUPS.get(str(row.get("kind")), str(row.get("kind") or "")),
                        str(row.get("external_id", "")),
                        row.get("link") or "—",
                        vm.fa_int(row.get("members") or 0),
                        row.get("note") or "",
                    ),
                    "ok" if row.get("link") else "warn",
                )
                for index, row in enumerate(rows)
            ],
        )
        self._update_summary()

    def _update_summary(self) -> None:
        """Counts of what the table shows, not of the hidden source list."""
        from ..platforms import account_groups

        if not self._meta:
            self.summary.configure(text="هنوز فهرستی خوانده نشده است.", fg=MUTED)
            return
        counts = account_groups.summarize(self._shown)
        who = str(self._meta.get("who") or "")
        text = (
            f"منبع: {self._meta.get('source', '')}" + (f" — {who}" if who else "")
            + f" · {vm.fa_int(counts.get('total', 0))} مورد"
            + f" (گروه {vm.fa_int(counts.get('group', 0))}"
            + f" / کانال {vm.fa_int(counts.get('channel', 0))})"
            + f" · دارای لینک {vm.fa_int(counts.get('with_link', 0))}"
            + f" (عمومی {vm.fa_int(counts.get('public', 0))})"
        )
        if not self.include_left.get():
            hidden = sum(1 for row in self._rows if row.get("left"))
            if hidden:
                text += f" · {vm.fa_int(hidden)} گروه خارج‌شده پنهان است"
        self.summary.configure(text=text, fg=FG)

    def _selected(self) -> dict | None:
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            index = int(selection[0])
        except ValueError:
            return None
        return self._shown[index] if 0 <= index < len(self._shown) else None

    def _to_clipboard(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()

    def _copy_selected(self) -> None:
        row = self._selected()
        if row is None:
            return self.shell.set_status("یک ردیف را انتخاب کنید.", "warn")
        link = str(row.get("link") or "")
        if not link:
            return self.shell.set_status("این گروه لینک قابل کپی ندارد.", "warn")
        self._to_clipboard(link)
        self.shell.set_status("لینک کپی شد.", "ok")

    def _copy_all(self) -> None:
        links = [str(row.get("link") or "") for row in self._shown if row.get("link")]
        if not links:
            return self.shell.set_status("لینکی برای کپی وجود ندارد.", "warn")
        self._to_clipboard("\n".join(links))
        self.shell.set_status(f"{vm.fa_int(len(links))} لینک کپی شد.", "ok")

    def _save_csv(self) -> None:
        if not self._shown:
            return self.shell.set_status("فهرستی برای ذخیره وجود ندارد.", "warn")
        path = filedialog.asksaveasfilename(
            parent=self.shell.root,
            title="ذخیرهٔ فهرست گروه‌ها",
            defaultextension=".csv",
            initialfile="telegram-groups.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not path:
            return
        from ..platforms import account_groups

        try:
            Path(path).write_text(
                account_groups.rows_to_csv(self._shown), encoding="utf-8-sig"
            )
        except OSError as exc:
            return self.show_error(exc)
        self.shell.set_status(f"{vm.fa_int(len(self._shown))} ردیف ذخیره شد.", "ok")

    def _import_destinations(self) -> None:
        from ..platforms import account_groups

        lines = account_groups.rows_to_lines(self._shown)
        if not lines:
            return self.shell.set_status("ردیفی با لینک یا شناسه پیدا نشد.", "warn")

        def work():
            return self.app.import_destinations("\n".join(lines))

        def done(result) -> None:
            self.shell.set_status(
                f"{vm.fa_int(len(result.get('imported') or []))} گروه مقصد اضافه شد، "
                f"{vm.fa_int(len(result.get('existing') or []))} از قبل بود، "
                f"{vm.fa_int(len(result.get('errors') or []))} خطا.",
                "ok",
            )

        self._run("افزودن گروه‌ها به مقصدها", work, done)

    def refresh(self) -> None:
        """Nothing to poll: the list comes from an explicit scan or export."""
        return


class PublishRoutesPage(LivePage):
    """یک کانال مبدأ، چند مقصد ترکیبی: تلگرام + اینستاگرام + روبیکا."""

    LOAD_LABEL = "دریافت مسیرهای انتشار"

    PLATFORM_FA: ClassVar[dict[str, str]] = {
        "telegram": "تلگرام", "instagram": "اینستاگرام", "rubika": "روبیکا"
    }
    TYPE_FA: ClassVar[dict[str, str]] = {
        "channel": "کانال", "group": "گروه", "story": "استوری"
    }
    PUBLICATION_FA: ClassVar[dict[str, str]] = {
        "channel_post": "پست کانال", "story": "استوری"
    }

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._routes: dict[int, dict] = {}
        self._route_id: int | None = None
        self.heading("مسیرهای انتشار ترکیبی")

        engines = panel(self)
        engines.pack(fill="x", pady=(0, 8))
        self.caption_bar(engines, "موتورهای انتشار و سلامت")
        self.engines_label = tk.Label(
            engines, text="—", bg=PANEL, fg=MUTED, anchor="e", justify="right",
            font=self.shell.fonts["small"],
        )
        self.engines_label.pack(fill="x", padx=14, pady=(0, 10))

        form = panel(self)
        form.pack(fill="x", pady=(0, 8))
        self.caption_bar(form, "مسیر جدید")
        row = tk.Frame(form, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.title_var = tk.StringVar()
        self.source_var = tk.StringVar()
        self.publication_var = tk.StringVar(value=self.PUBLICATION_FA["channel_post"])
        self.field(row, "عنوان مسیر", self.title_var, 20)
        self.field(row, "کانال مبدأ", self.source_var, 22)
        ttk.Combobox(
            row, textvariable=self.publication_var, state="readonly", width=12,
            values=list(self.PUBLICATION_FA.values()), justify="right",
        ).pack(side="right", padx=4)
        tk.Label(row, text="نوع انتشار", bg=PANEL, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=(8, 2))
        action_button(row, "ساخت مسیر", self._create, tone="accent").pack(
            side="right", padx=10
        )

        routes_frame = panel(self)
        routes_frame.pack(fill="both", expand=True)
        self.caption_bar(routes_frame, "مسیرها و وضعیت تحویل")
        inner = tk.Frame(routes_frame, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.tree = build_tree(
            inner,
            ("عنوان", "شناسه", "مبدأ", "نوع", "فعال", "سالم", "مسدود", "در صف",
             "مقصد"),
            widths={"عنوان": 170, "شناسه": 50, "مبدأ": 150, "نوع": 90, "فعال": 55,
                    "سالم": 55, "مسدود": 60, "در صف": 55, "مقصد": 60},
            height=6,
        )
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        attach_scroll(inner, self.tree)
        route_buttons = tk.Frame(routes_frame, bg=PANEL)
        route_buttons.pack(fill="x", padx=14, pady=(0, 8))
        action_button(route_buttons, "فعال‌سازی", lambda: self._toggle(True)).pack(
            side="right", padx=4
        )
        action_button(route_buttons, "غیرفعال‌سازی", lambda: self._toggle(False)).pack(
            side="right", padx=4
        )
        action_button(route_buttons, "بازخوانی سلامت", self._refresh_health).pack(
            side="right", padx=4
        )
        action_button(
            route_buttons, "حذف مسیر", self._delete, tone="danger"
        ).pack(side="right", padx=4)

        dest_frame = panel(self)
        dest_frame.pack(fill="both", expand=True, pady=(8, 0))
        self.dest_caption = tk.Label(
            dest_frame, text="مقصدهای مسیر انتخاب‌شده", bg=PANEL, fg=MUTED,
            font=self.shell.fonts["h2"], anchor="e",
        )
        self.dest_caption.pack(fill="x", padx=14, pady=(8, 4))
        dest_inner = tk.Frame(dest_frame, bg=PANEL)
        dest_inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.dest_tree = build_tree(
            dest_inner,
            ("پلتفرم", "نوع", "مقصد", "عنوان", "فعال", "آخرین تحویل", "خطا"),
            widths={"پلتفرم": 90, "نوع": 70, "مقصد": 160, "عنوان": 150, "فعال": 55,
                    "آخرین تحویل": 100, "خطا": 180},
            height=4,
        )
        attach_scroll(dest_inner, self.dest_tree)
        dest_form = tk.Frame(dest_frame, bg=PANEL)
        dest_form.pack(fill="x", padx=14, pady=(0, 8))
        self.platform_var = tk.StringVar(value=self.PLATFORM_FA["telegram"])
        self.dest_type_var = tk.StringVar(value=self.TYPE_FA["group"])
        self.external_var = tk.StringVar()
        self.dest_title_var = tk.StringVar()
        ttk.Combobox(
            dest_form, textvariable=self.platform_var, state="readonly", width=10,
            values=list(self.PLATFORM_FA.values()), justify="right",
        ).pack(side="right", padx=3)
        ttk.Combobox(
            dest_form, textvariable=self.dest_type_var, state="readonly", width=8,
            values=list(self.TYPE_FA.values()), justify="right",
        ).pack(side="right", padx=3)
        self.field(dest_form, "شناسهٔ مقصد", self.external_var, 20)
        self.field(dest_form, "عنوان", self.dest_title_var, 16)
        action_button(dest_form, "افزودن مقصد", self._add_destination,
                      tone="accent").pack(side="right", padx=8)
        dest_buttons = tk.Frame(dest_frame, bg=PANEL)
        dest_buttons.pack(fill="x", padx=14, pady=(0, 8))
        action_button(dest_buttons, "روشن", lambda: self._toggle_destination(True)).pack(
            side="right", padx=4
        )
        action_button(dest_buttons, "خاموش", lambda: self._toggle_destination(False)).pack(
            side="right", padx=4
        )
        action_button(
            dest_buttons, "حذف مقصد", self._remove_destination, tone="danger"
        ).pack(side="right", padx=4)

    # ------------------------------------------------------------------- data

    def load(self):
        return {
            "routes": self.app.publish_routes_overview(),
            "engines": self.app.platform_health(),
        }

    def apply(self, data) -> None:
        engines = data.get("engines") or []
        self.engines_label.configure(
            text="\n".join(
                f"{row['platform']}: {'آماده' if row['ok'] else 'غیرفعال'} — {row['detail']}"
                for row in engines
            ) or "—"
        )
        self._routes = {row["id"]: row for row in data.get("routes") or []}
        if self._route_id is None and self._routes:
            self._route_id = next(iter(self._routes))
        fill_tree(
            self.tree,
            [
                (
                    row["id"],
                    (
                        row["title"], vm.fa_int(row["id"]),
                        row["source_channel"] or "—",
                        self.PUBLICATION_FA.get(row["publication_type"], row["publication_type"]),
                        "بله" if row["enabled"] else "خیر",
                        vm.fa_int(row["healthy"]), vm.fa_int(row["blocked"]),
                        vm.fa_int(row["pending"]), vm.fa_int(len(row["destinations"])),
                    ),
                    "ok" if row["enabled"] else "muted",
                )
                for row in self._routes.values()
            ],
        )
        if self._route_id is not None and str(self._route_id) in self.tree.get_children():
            self.tree.selection_set(str(self._route_id))
        route = self._routes.get(self._route_id) if self._route_id else None
        self.dest_caption.configure(
            text=(f"مقصدهای «{route['title']}»" if route else "مقصدهای مسیر انتخاب‌شده")
        )
        fill_tree(
            self.dest_tree,
            [
                (
                    item["id"],
                    (
                        item["platform_fa"], item["destination_type_fa"],
                        item["external_id"], item["title"] or "—",
                        "بله" if item["enabled"] else "خیر",
                        item["last_delivery_status"] or item["health_status"] or "—",
                        (item["last_error"] or "—")[:60],
                    ),
                    "muted" if not item["enabled"] else None,
                )
                for item in (route["destinations"] if route else [])
            ],
        )

    # ---------------------------------------------------------------- actions

    def _selected_route(self) -> dict | None:
        item = selected_text(self.tree)
        if item and item.isdigit():
            return self._routes.get(int(item))
        return self._routes.get(self._route_id) if self._route_id else None

    def _on_select(self, _event=None) -> None:
        item = selected_text(self.tree)
        if item and item.isdigit() and int(item) != self._route_id:
            self._route_id = int(item)
            self.refresh()

    def _create(self) -> None:
        try:
            title = require_text(self.title_var.get(), "عنوان مسیر", max_length=128)
            source = require_text(self.source_var.get(), "کانال مبدأ", max_length=128)
        except ValidationError as exc:
            return self.invalid(exc)
        publication = next(
            (key for key, label in self.PUBLICATION_FA.items()
             if label == self.publication_var.get()),
            "channel_post",
        )
        self.title_var.set("")
        self.source_var.set("")
        self.run(
            "ساخت مسیر انتشار",
            lambda: self.app.routes.create(
                title, source_channel=source, publication_type=publication
            ),
        )

    def _toggle(self, enabled: bool) -> None:
        row = self._selected_route()
        if row is None:
            return self.shell.set_status("یک مسیر را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت مسیر",
            lambda: self.app.toggle_publish_route(row["id"], enabled),
        )

    def _delete(self) -> None:
        row = self._selected_route()
        if row is None:
            return self.shell.set_status("یک مسیر را انتخاب کنید.", "warn")
        self._route_id = None
        self.run("حذف مسیر انتشار", lambda: self.app.routes.delete(row["id"]))

    def _refresh_health(self) -> None:
        self.run("بازخوانی سلامت مقصدها", self.app.routes.refresh_health)

    def _add_destination(self) -> None:
        row = self._selected_route()
        if row is None:
            return self.shell.set_status("ابتدا یک مسیر را انتخاب کنید.", "warn")
        try:
            external = require_text(self.external_var.get(), "شناسهٔ مقصد", max_length=160)
        except ValidationError as exc:
            return self.invalid(exc)
        platform = next(
            (key for key, label in self.PLATFORM_FA.items()
             if label == self.platform_var.get()),
            "telegram",
        )
        dest_type = next(
            (key for key, label in self.TYPE_FA.items()
             if label == self.dest_type_var.get()),
            "channel",
        )
        if platform != "instagram" and dest_type == "story":
            return self.shell.set_status(
                "این پلتفرم استوری ندارد؛ برای تلگرام/روبیکا گروه یا کانال انتخاب کنید.",
                "warn",
            )
        title = self.dest_title_var.get().strip()
        self.external_var.set("")
        self.dest_title_var.set("")
        self._route_id = int(row["id"])
        self.run(
            "افزودن مقصد به مسیر",
            lambda: self.app.add_route_destination(
                int(row["id"]), platform, dest_type, external, title=title
            ),
        )

    def _selected_destination_id(self) -> int | None:
        item = selected_text(self.dest_tree)
        return int(item) if item and item.isdigit() else None

    def _toggle_destination(self, enabled: bool) -> None:
        item_id = self._selected_destination_id()
        if item_id is None:
            return self.shell.set_status("یک مقصد را انتخاب کنید.", "warn")
        self.run(
            "تغییر وضعیت مقصد",
            lambda: self.app.routes.set_destination_enabled(item_id, enabled),
        )

    def _remove_destination(self) -> None:
        item_id = self._selected_destination_id()
        if item_id is None:
            return self.shell.set_status("یک مقصد را انتخاب کنید.", "warn")
        self.run(
            "حذف مقصد", lambda: self.app.routes.remove_destination(item_id)
        )


class CooperationCenterPage(LivePage):
    """The cooperation module: queue, volunteers, bots, settings and reports."""

    LOAD_LABEL = "دریافت وضعیت همکاری"

    STATUS_FILTERS = {
        "همه": "",
        "در انتظار انجام": "waiting",
        "تخصیص داده‌شده": "assigned",
        "در حال انجام": "in_progress",
        "تکمیل‌شده": "completed",
        "نیازمند بررسی": "needs_review",
        "ناموفق": "failed",
        "غیرفعال": "disabled",
    }

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self._groups: dict[int, dict] = {}
        self._tasks: dict[int, dict] = {}
        self._bots: dict[int, dict] = {}
        self.heading("همکاری با ما")

        self.stats = panel(self)
        self.stats.pack(fill="x", pady=(0, 8))
        self.stats_label = tk.Label(
            self.stats, text="در حال بارگذاری…", bg=PANEL, fg=FG, anchor="e",
            justify="right", wraplength=1020, font=self.shell.fonts["small"],
        )
        self.stats_label.pack(fill="x", padx=14, pady=10)

        settings = panel(self)
        settings.pack(fill="x", pady=(0, 8))
        self.caption_bar(settings, "تنظیم توزیع وظیفه")
        row = tk.Frame(settings, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 10))
        self.batch_var = tk.StringVar(value="1")
        self.bots_var = tk.StringVar(value="2")
        self.timeout_var = tk.StringVar(value="60")
        self.field(row, "گروه در هر درخواست", self.batch_var, 4)
        self.field(row, "ربات در هر وظیفه", self.bots_var, 4)
        self.field(row, "مهلت (دقیقه)", self.timeout_var, 5)
        action_button(row, "ذخیرهٔ تنظیمات", self._save_settings, tone="accent").pack(
            side="right", padx=6
        )
        action_button(row, "همگام‌سازی ربات‌های مجموعه", self._sync_bots).pack(
            side="left", padx=4
        )
        action_button(row, "وارد کردن لیست HELP-2026", self._seed_pool).pack(
            side="left", padx=4
        )

        add = panel(self)
        add.pack(fill="x", pady=(0, 8))
        self.caption_bar(add, "افزودن لینک گروه (تکی یا گروهی)")
        self.paste = tk.Text(
            add, height=3, bg=FIELD, fg=FG, insertbackground=FG, relief="flat",
            font=self.shell.fonts["small"], wrap="word",
        )
        self.paste.pack(fill="x", padx=14, pady=(0, 6))
        add_row = tk.Frame(add, bg=PANEL)
        add_row.pack(fill="x", padx=14, pady=(0, 10))
        action_button(add_row, "افزودن به فهرست", self._add_links, tone="accent").pack(
            side="right", padx=4
        )
        tk.Label(
            add_row,
            text="هر خط یک لینک: t.me/+… / @یوزرنیم / آیدی عددی — تکراری‌ها رد می‌شوند",
            bg=PANEL, fg=MUTED, font=self.shell.fonts["small"],
        ).pack(side="left", padx=6)

        filters = tk.Frame(self, bg=BG)
        filters.pack(fill="x", pady=(0, 6))
        self.search_var = tk.StringVar()
        ttk.Entry(filters, textvariable=self.search_var, width=28,
                  justify="right").pack(side="right", padx=(0, 6))
        tk.Label(filters, text="جست‌وجو", bg=BG, fg=MUTED,
                 font=self.shell.fonts["small"]).pack(side="right", padx=4)
        self.status_var = tk.StringVar(value="همه")
        ttk.Combobox(
            filters, textvariable=self.status_var, values=list(self.STATUS_FILTERS),
            state="readonly", width=18,
        ).pack(side="right", padx=6)
        action_button(filters, "اعمال فیلتر", self.refresh).pack(side="right", padx=4)
        action_button(filters, "همهٔ گروه‌ها", self._clear_filter).pack(side="left", padx=4)

        groups = panel(self)
        groups.pack(fill="both", expand=True, pady=(0, 8))
        self.caption_bar(groups, "گروه‌های وظیفه")
        inner = tk.Frame(groups, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.group_tree = build_tree(
            inner,
            ("#", "عنوان", "شناسه", "وضعیت", "همکار", "ربات‌ها", "شروع", "پایان"),
            widths={"#": 45, "عنوان": 230, "شناسه": 150, "وضعیت": 110,
                    "همکار": 120, "ربات‌ها": 60, "شروع": 110, "پایان": 110},
            height=8,
        )
        attach_scroll(inner, self.group_tree)
        group_buttons = tk.Frame(groups, bg=PANEL)
        group_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(group_buttons, "ویرایش", self._edit_group).pack(side="right", padx=4)
        action_button(group_buttons, "فعال/غیرفعال", self._toggle_group).pack(
            side="right", padx=4
        )
        action_button(
            group_buttons, "بازگرداندن به فهرست", self._recycle_group
        ).pack(side="right", padx=4)
        action_button(
            group_buttons, "حذف", self._delete_group, tone="danger"
        ).pack(side="right", padx=4)

        tasks = panel(self)
        tasks.pack(fill="both", expand=True, pady=(0, 8))
        self.caption_bar(tasks, "وظایف اخیر")
        task_inner = tk.Frame(tasks, bg=PANEL)
        task_inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.task_tree = build_tree(
            task_inner,
            ("#", "گروه", "همکار", "وضعیت", "ربات‌ها", "شروع", "پایان", "خطا"),
            widths={"#": 45, "گروه": 220, "همکار": 120, "وضعیت": 100,
                    "ربات‌ها": 60, "شروع": 110, "پایان": 110, "خطا": 240},
            height=6,
        )
        attach_scroll(task_inner, self.task_tree)
        task_buttons = tk.Frame(tasks, bg=PANEL)
        task_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(
            task_buttons, "تأیید دستی وظیفه", self._approve_task, tone="accent"
        ).pack(side="right", padx=4)
        action_button(
            task_buttons, "رد وظیفه", self._reject_task, tone="danger"
        ).pack(side="right", padx=4)

        bots = panel(self)
        bots.pack(fill="both", expand=True)
        self.caption_bar(bots, "ربات‌های مجموعه")
        bot_inner = tk.Frame(bots, bg=PANEL)
        bot_inner.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self.bot_tree = build_tree(
            bot_inner,
            ("#", "نام", "یوزرنیم", "شناسه عددی", "فعال", "گروه‌های تأییدشده"),
            widths={"#": 45, "نام": 200, "یوزرنیم": 200, "شناسه عددی": 130,
                    "فعال": 70, "گروه‌های تأییدشده": 130},
            height=5,
        )
        attach_scroll(bot_inner, self.bot_tree)
        bot_buttons = tk.Frame(bots, bg=PANEL)
        bot_buttons.pack(fill="x", padx=14, pady=(0, 10))
        action_button(bot_buttons, "فعال/غیرفعال ربات", self._toggle_bot).pack(
            side="right", padx=4
        )
        action_button(bot_buttons, "بارخوانی", self.refresh).pack(side="left", padx=4)
        self.helpers_label = tk.Label(
            bots, text="", bg=PANEL, fg=MUTED, anchor="e", justify="right",
            wraplength=1000, font=self.shell.fonts["small"],
        )
        self.helpers_label.pack(fill="x", padx=14, pady=(0, 10))

    # ------------------------------------------------------------------ data

    def load(self):
        service = self.app.cooperation
        status = self.STATUS_FILTERS.get(self.status_var.get(), "")
        service.release_expired()
        service.sync_bots()
        return {
            "stats": service.stats(),
            "groups": service.list_groups(status=status, search=self.search_var.get()),
            "tasks": service.task_rows(limit=80),
            "bots": service.list_bots(),
            "helpers": service.helper_rows(),
            "settings": service.settings(),
        }

    def apply(self, data) -> None:
        stats = data["stats"]
        self.stats_label.configure(
            text=(
                f"کل گروه‌ها: {vm.fa_int(stats['total_groups'])}   |   "
                f"تکمیل‌شده: {vm.fa_int(stats['completed'])}   |   "
                f"در انتظار: {vm.fa_int(stats['waiting'])}   |   "
                f"در حال انجام: {vm.fa_int(stats['assigned'] + stats['in_progress'])}   |   "
                f"نیازمند بررسی: {vm.fa_int(stats['needs_review'])}   |   "
                f"ناموفق: {vm.fa_int(stats['failed'])}\n"
                f"همکاران: {vm.fa_int(stats['helpers'])} "
                f"(فعال هفتهٔ اخیر: {vm.fa_int(stats['active_helpers'])})   |   "
                f"وظایف تکمیل‌شده امروز: {vm.fa_int(stats['tasks_today'])}   |   "
                f"باقی‌مانده: {vm.fa_int(stats['remaining'])}"
            )
        )
        settings = data.get("settings") or {}
        self.batch_var.set(str(settings.get("batch_size", 1)))
        self.bots_var.set(str(settings.get("bots_per_task", 2)))
        self.timeout_var.set(str(settings.get("task_timeout_minutes", 60)))

        self._groups = {row["id"]: row for row in data["groups"]}
        fill_tree(
            self.group_tree,
            [
                (
                    row["id"],
                    (
                        record_index,
                        row["title"],
                        row["external_id"],
                        row["status_fa"],
                        row["assigned_helper"] or "—",
                        f"{vm.fa_int(row['bots_done'])}/{vm.fa_int(row['bots_total'])}",
                        self._stamp(row["assigned_at"]),
                        self._stamp(row["completed_at"]),
                    ),
                    "ok" if row["status"] == "completed" else (
                        "muted" if not row["enabled"] else "warn"
                    ),
                )
                for record_index, row in enumerate(data["groups"], start=1)
            ],
        )
        self._tasks = {row["id"]: row for row in data["tasks"]}
        fill_tree(
            self.task_tree,
            [
                (
                    row["id"],
                    (
                        record_index,
                        row["title"],
                        row["helper"] or row["telegram_user_id"],
                        row["status_fa"],
                        str(len(row["bots"])),
                        self._stamp(row["assigned_at"]),
                        self._stamp(row["finished_at"] or row["deadline_at"]),
                        row["last_error"] or "",
                    ),
                    "ok" if row["status"] == "completed" else (
                        "bad" if row["status"] in {"failed", "expired"} else "warn"
                    ),
                )
                for record_index, row in enumerate(data["tasks"], start=1)
            ],
        )
        self._bots = {row["id"]: row for row in data["bots"]}
        fill_tree(
            self.bot_tree,
            [
                (
                    row["id"],
                    (
                        record_index,
                        row["title"],
                        f"@{row['username']}" if row["username"] else "—",
                        row["bot_user_id"] or "—",
                        "✅" if row["active"] else "⛔",
                        vm.fa_int(row["verified_groups"]),
                    ),
                    "ok" if row["active"] else "muted",
                )
                for record_index, row in enumerate(data["bots"], start=1)
            ],
        )
        helpers = data.get("helpers") or []
        if helpers:
            top = sorted(helpers, key=lambda row: row["completed_tasks"], reverse=True)[:8]
            self.helpers_label.configure(
                text="عملکرد همکاران: " + " | ".join(
                    f"{row['full_name'] or ('@' + row['username'] if row['username'] else row['telegram_user_id'])}: "
                    f"{vm.fa_int(row['completed_tasks'])}"
                    for row in top
                )
            )
        else:
            self.helpers_label.configure(text="هنوز همکاری ثبت نشده است.")

    @staticmethod
    def _stamp(value) -> str:
        return str(value)[:16] if value else "—"

    # --------------------------------------------------------------- actions

    def _clear_filter(self) -> None:
        self.search_var.set("")
        self.status_var.set("همه")
        self.refresh()

    def _add_links(self) -> None:
        text = self.paste.get("1.0", "end").strip()
        if not text:
            return self.shell.set_status("لینکی برای افزودن نیست.", "warn")

        def done(result) -> None:
            imported = len(result.get("imported") or [])
            duplicates = len(result.get("duplicates") or [])
            errors = len(result.get("errors") or [])
            self.shell.set_status(
                f"{imported} گروه اضافه شد، {duplicates} تکراری، {errors} خطا.",
                "ok" if imported else "warn",
            )
            self.paste.delete("1.0", "end")
            self.refresh()

        self.run(
            "افزودن گروه به فهرست همکاری",
            lambda: self.app.import_cooperation_groups(text, actor="desktop"),
            done,
        )

    def _save_settings(self) -> None:
        def work():
            service = self.app.cooperation
            return {
                "batch_size": service.set_setting(
                    "batch_size", int(self.batch_var.get() or 1), actor="desktop"
                ),
                "bots_per_task": service.set_setting(
                    "bots_per_task", int(self.bots_var.get() or 2), actor="desktop"
                ),
                "task_timeout_minutes": service.set_setting(
                    "task_timeout_minutes", int(self.timeout_var.get() or 60),
                    actor="desktop",
                ),
            }

        self.run("ذخیرهٔ تنظیمات همکاری", work)

    def _sync_bots(self) -> None:
        self.run("همگام‌سازی ربات‌ها", self.app.cooperation.sync_bots)

    def _seed_pool(self) -> None:
        self.run(
            "وارد کردن لیست همکاری",
            lambda: self.app.cooperation_seed_from_pool(actor="desktop"),
        )

    def _edit_group(self) -> None:
        group_id = selected_id(self.group_tree)
        if group_id is None:
            return self.shell.set_status("یک گروه را انتخاب کنید.", "warn")
        row = self._groups.get(group_id) or {}
        title = simpledialog.askstring(
            "ویرایش عنوان گروه", "عنوان:", initialvalue=row.get("title", ""),
            parent=self.shell.root,
        )
        if title is None:
            return
        link = simpledialog.askstring(
            "لینک دعوت", "لینک دعوت (خالی = بدون تغییر):",
            initialvalue=row.get("invite_link", ""), parent=self.shell.root,
        )
        if link is None:
            return
        self.run(
            "ویرایش گروه",
            lambda: self.app.cooperation.update_group(
                group_id, title=title, invite_link=link, actor="desktop"
            ),
        )

    def _toggle_group(self) -> None:
        group_id = selected_id(self.group_tree)
        if group_id is None:
            return self.shell.set_status("یک گروه را انتخاب کنید.", "warn")
        row = self._groups.get(group_id) or {}
        self.run(
            "تغییر وضعیت گروه",
            lambda: self.app.cooperation.set_group_enabled(
                group_id, not bool(row.get("enabled")), actor="desktop"
            ),
        )

    def _recycle_group(self) -> None:
        group_id = selected_id(self.group_tree)
        if group_id is None:
            return self.shell.set_status("یک گروه را انتخاب کنید.", "warn")
        row = self._groups.get(group_id) or {}
        if not messagebox.askyesno(
            "بازگرداندن به فهرست وظایف",
            f"«{row.get('title', '')}» به فهرست وظایف برگردد؟",
            parent=self.shell.root,
        ):
            return
        self.run(
            "بازگرداندن گروه",
            lambda: self.app.cooperation.recycle_group(group_id, actor="desktop"),
        )

    def _delete_group(self) -> None:
        group_id = selected_id(self.group_tree)
        if group_id is None:
            return self.shell.set_status("یک گروه را انتخاب کنید.", "warn")
        row = self._groups.get(group_id) or {}
        if not messagebox.askyesno(
            "حذف گروه",
            f"«{row.get('title', '')}» از فهرست حذف شود؟ تاریخچهٔ وظایف می‌ماند.",
            parent=self.shell.root,
        ):
            return
        self.run(
            "حذف گروه",
            lambda: self.app.cooperation.delete_group(group_id, actor="desktop"),
        )

    def _approve_task(self) -> None:
        task_id = selected_id(self.task_tree)
        if task_id is None:
            return self.shell.set_status("یک وظیفه را انتخاب کنید.", "warn")
        self.run(
            "تأیید دستی وظیفه",
            lambda: self.app.cooperation.owner_approve(task_id, actor="desktop"),
        )

    def _reject_task(self) -> None:
        task_id = selected_id(self.task_tree)
        if task_id is None:
            return self.shell.set_status("یک وظیفه را انتخاب کنید.", "warn")
        note = simpledialog.askstring(
            "رد وظیفه", "دلیل (اختیاری):", parent=self.shell.root
        )
        if note is None:
            return
        self.run(
            "رد وظیفه",
            lambda: self.app.cooperation.owner_reject(
                task_id, note=note or "", actor="desktop"
            ),
        )

    def _toggle_bot(self) -> None:
        bot_id = selected_id(self.bot_tree)
        if bot_id is None:
            return self.shell.set_status("یک ربات را انتخاب کنید.", "warn")
        row = self._bots.get(bot_id) or {}
        self.run(
            "تغییر وضعیت ربات",
            lambda: self.app.cooperation.set_bot_active(
                bot_id, not bool(row.get("active")), actor="desktop"
            ),
        )


KIND_FA_GROUPS = {"group": "گروه", "channel": "کانال", "chat": "گفتگو"}


class InfrastructurePage(LivePage):
    """Always-on health: Cloudflare layer, engine heartbeat, shared queue."""

    LOAD_LABEL = "بررسی وضعیت زیرساخت"

    def __init__(self, shell, parent) -> None:
        super().__init__(shell, parent)
        self.heading("زیرساخت و سلامت ۲۴/۷")
        self.caption_bar(self, "لایهٔ ابری، موتور ویندوز و صف مشترک")
        box = panel(self)
        box.pack(fill="both", expand=True)
        self.text = tk.Text(
            box, bg=FIELD, fg=FG, insertbackground=FG, relief="flat", bd=0,
            font=self.shell.fonts["mono"], wrap="word", padx=12, pady=10,
        )
        self.text.pack(fill="both", expand=True, padx=10, pady=10)
        self.text.configure(state="disabled")
        self.refresh()

    def load(self):
        return self.app.hybrid.snapshot()

    def apply(self, data) -> None:
        info = data or {}
        engine = info.get("engine") or {}
        local = info.get("local_queue") or {}
        lines: list[str] = [
            "وضعیت لایهٔ ترکیبی: "
            + ("فعال" if info.get("enabled") else "غیرفعال (بخش [cloud] تنظیم نشده)"),
            "آدرس لایهٔ ابری: " + str(info.get("cloud_url") or "—"),
            "شناسهٔ موتور: " + str(info.get("engine_id") or "—"),
            "وضعیت ارتباط: " + str(info.get("cloud_state") or "—"),
            "",
            "— موتور ویندوز —",
            "در حال اجرا: " + ("بله" if engine.get("running") else "خیر"),
            "آخرین Heartbeat: " + self._stamp(info.get("last_heartbeat_at")),
            "آخرین همگام‌سازی: " + self._stamp(info.get("last_sync_at")),
            "وظایف موفق: %s | ناموفق: %s"
            % (engine.get("jobs_done", 0), engine.get("jobs_failed", 0)),
            "در حال اجرا: %s" % engine.get("running_jobs", 0),
            "ربات‌های تحت Webhook: "
            + (", ".join(str(x) for x in info.get("managed_accounts") or []) or "—"),
            "صف محلی: در انتظار %s | در ارسال %s"
            % (local.get("pending", 0), local.get("publishing", 0)),
        ]
        cloud = info.get("cloud")
        if isinstance(cloud, dict):
            remote = cloud.get("engine") or {}
            queue = cloud.get("queue") or {}
            lines += [
                "",
                "— لایهٔ ابری —",
                "Worker: " + str((cloud.get("cloud") or {}).get("worker", "—")),
                "D1: " + str((cloud.get("cloud") or {}).get("d1", "—")),
                "موتور از دید ابر: " + str(remote.get("state", "—")),
                "سن آخرین Heartbeat: %s ثانیه" % remote.get("age_seconds", "—"),
                "صف ابری: در انتظار %s | ناموفق %s"
                % (queue.get("queued", 0), queue.get("failed", 0)),
                "ربات‌های ابری:"
                + (
                    "".join(
                        "\n  • @%s (حساب %s) آخرین آپدیت: %s"
                        % (
                            bot.get("username") or "—",
                            bot.get("account_id"),
                            self._stamp(bot.get("last_update_at")),
                        )
                        for bot in cloud.get("bots") or []
                    )
                    or " —"
                ),
            ]
            incidents = cloud.get("incidents") or []
            if incidents:
                lines += ["", "— آخرین قطعی‌ها —"]
                for item in incidents[:8]:
                    lines.append(
                        "%s | %s | %s"
                        % (
                            self._stamp(item.get("at")),
                            item.get("kind") or "",
                            item.get("detail") or "",
                        )
                    )
        if info.get("cloud_error"):
            lines += ["", "خطای لایهٔ ابری: " + str(info["cloud_error"])]
        if info.get("last_error"):
            lines += ["آخرین خطای موتور: " + str(info["last_error"])]

        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(lines))
        self.text.configure(state="disabled")

    @staticmethod
    def _stamp(value) -> str:
        try:
            import datetime as _dt

            return _dt.datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError, OSError):
            return "—"


PAGES: dict[str, type[Page]] = {
    "dashboard": DashboardPage,
    "infra": InfrastructurePage,
    "subbots": SubBotsPage,
    "onboarding": OnboardingPage,
    "customization": CustomizationPage,
    "bots": BotsPage,
    "api_sessions": SessionsPage,
    "tunnels": TunnelsPage,
    "customers": CustomersPage,
    "quota": QuotaPage,
    "chains": ChainsPage,
    "routes": PublishRoutesPage,
    "moderation": ModerationPage,
    "helpers": HelpersPage,
    "cooperation": CooperationPage,
    "cooperation_center": CooperationCenterPage,
    "account_groups": AccountGroupsPage,
    "groups": GroupsPage,
    "errors": ErrorsPage,
    "emergency": EmergencyPage,
    "review": ReviewPage,
    "unknown": UnknownPage,
    "audit": AuditPage,
    "diagnostics": DiagnosticsPage,
}


# -------------------------------------------------------------------------- app


class DesktopApp:
    """Owner control room window (one process, local database only)."""

    def __init__(self, app, refresh_ms: int = 5000) -> None:
        self.app = app
        self.refresh_ms = max(1000, int(refresh_ms))
        self.prefs = ui_preferences.load(app.db)
        _apply_palette(self.prefs)
        self._dashboard_server = None
        self._dashboard_url = ""
        self.root = tk.Tk()
        self.root.title(self.prefs.get("app_title") or "MultiPlatformPublisher")
        self.root.geometry("1360x880")
        self.root.minsize(1120, 740)
        self.root.configure(bg=BG)
        apply_window_icon(self.root)
        self.fonts = self._pick_fonts()
        self._configure_style()
        self._pages: dict[str, Page] = {}
        self._current: str | None = None
        self._closed = False
        # Snapshot produced off the Tk thread: the UI only ever reads plain
        # dicts, never an ORM object bound to another session.
        self._snapshot: dict | None = None
        self._status_queue: queue.Queue = queue.Queue(maxsize=1)
        self._stop_worker = threading.Event()
        self._worker: threading.Thread | None = None
        # Results of every queued action land here; only the Tk thread drains
        # this queue, so no widget is ever touched from a worker thread.
        self._task_queue: queue.Queue = queue.Queue()
        self._task_threads: list[threading.Thread] = []
        self._busy = 0
        self._busy_label = ""
        self._busy_phase = 0
        self._build_shell()
        self.show("dashboard")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._tick_job = self.root.after(self.refresh_ms, self._tick)
        self._poll_job = self.root.after(80, self._poll_tasks)
        self._busy_job = self.root.after(400, self._animate_busy)

    # ------------------------------------------------------------------ setup

    def _pick_fonts(self) -> dict[str, tuple]:
        families = set(tkfont.families(self.root))
        preferred = str(self.prefs.get("font_family") or "")
        if preferred in families:
            base = preferred
        else:
            base = next((name for name in PERSIAN_FONTS if name in families), "Tahoma")
        mono = "Consolas" if "Consolas" in families else base
        size = ui_preferences.FONT_SIZES.get(
            str(self.prefs.get("font_size")), 10
        )
        return {
            "base": (base, size),
            "small": (base, max(7, size - 1)),
            "label": (base, max(7, size - 1)),
            "h1": (base, size + 6, "bold"),
            "h2": (base, size + 1, "bold"),
            "value": (base, size + 10, "bold"),
            "mono": (mono, max(7, size - 1)),
        }

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:  # pragma: no cover - theme availability differs
            pass
        style.configure(".", background=BG, foreground=FG, font=self.fonts["base"])
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("TButton", background=PANEL2, foreground=FG, borderwidth=0,
                        focusthickness=0, padding=(12, 6))
        style.map("TButton", background=[("active", BORDER)],
                  foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=ACCENT, foreground="#08131f",
                        font=self.fonts["h2"])
        style.map("Accent.TButton", background=[("active", "#7dd3fc")])
        style.configure("Danger.TButton", background=BAD, foreground="#1b0b0b",
                        font=self.fonts["h2"])
        style.map("Danger.TButton", background=[("active", "#fca5a5")])
        style.configure("TEntry", fieldbackground=FIELD, foreground=FG,
                        insertcolor=FG, bordercolor=BORDER, padding=4)
        style.map("TEntry", bordercolor=[("focus", ACCENT)],
                  fieldbackground=[("disabled", PANEL2)])
        style.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                        foreground=FG, arrowcolor=FG, padding=4)
        # A readonly combobox (every filter in the panel) paints its field with
        # `background`, not `fieldbackground`, so without this map the white
        # default hides the light Persian text.
        style.map("TCombobox",
                  fieldbackground=[("readonly", PANEL2), ("active", PANEL2)],
                  background=[("readonly", PANEL2), ("active", PANEL2)],
                  foreground=[("readonly", FG), ("active", FG)],
                  selectbackground=[("readonly", PANEL2)],
                  selectforeground=[("readonly", FG)],
                  arrowcolor=[("readonly", FG)])
        rowheight = ui_preferences.DENSITIES.get(
            str(self.prefs.get("density")), 30
        )
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=FG, rowheight=rowheight, borderwidth=0)
        style.configure("Treeview.Heading", background=PANEL2, foreground=MUTED,
                        relief="flat", font=self.fonts["label"])
        style.map("Treeview", background=[("selected", SELECT)],
                  foreground=[("selected", FG)])
        style.configure("TLabelframe", background=PANEL, foreground=MUTED,
                        bordercolor=BORDER)
        style.configure("TLabelframe.Label", background=PANEL, foreground=MUTED)
        style.configure("TScrollbar", background=PANEL2, troughcolor=BG,
                        bordercolor=BG, arrowcolor=MUTED)

    def _build_shell(self) -> None:
        self.root.configure(bg=BG)
        header = tk.Frame(self.root, bg=HEADER, height=78)
        header.pack(side="top", fill="x")
        header.pack_propagate(False)

        brand = tk.Frame(header, bg=HEADER)
        brand.pack(side="right", padx=18)
        _ico, png = icon_paths()
        if png is not None:
            try:
                self._brand_logo = tk.PhotoImage(file=str(png))
                tk.Label(brand, image=self._brand_logo, bg=HEADER).pack(side="right", padx=(0, 10))
            except Exception:
                log.debug("brand logo failed", exc_info=True)
        titles = tk.Frame(brand, bg=HEADER)
        titles.pack(side="right")
        self.brand_label = tk.Label(
            titles, text=self.prefs.get("brand_name") or "MultiPlatformPublisher",
            bg=HEADER, fg=FG, font=self.fonts["h1"], anchor="e",
        )
        self.brand_label.pack(anchor="e")
        tk.Label(
            titles, text=self.prefs.get("app_title") or "مرکز کنترل محلی",
            bg=HEADER, fg=MUTED, font=self.fonts["small"], anchor="e",
        ).pack(anchor="e")

        pills = tk.Frame(header, bg=HEADER)
        pills.pack(side="left", padx=16)
        self.pills: dict[str, tk.Label] = {}
        for key in ("health", "mode", "forward", "stop"):
            label = tk.Label(pills, text="—", bg=PANEL2, fg=FG, padx=10, pady=3,
                             font=self.fonts["small"])
            label.pack(side="left", padx=4)
            self.pills[key] = label

        kpi_bar = tk.Frame(self.root, bg=BG)
        kpi_bar.pack(side="top", fill="x", padx=12, pady=(8, 0))
        self.kpi_values: dict[str, tk.Label] = {}
        kpi_defs = (
            ("pending", "در صف", WARN),
            ("publishing", "در حال ارسال", ACCENT),
            ("review", "نیازمند بازبینی", BAD),
            ("delivered", "تحویل امروز", OK),
        )
        for index, (key, title, tone) in enumerate(kpi_defs):
            card = tk.Frame(
                kpi_bar, bg=PANEL, highlightthickness=1,
                highlightbackground=BORDER,
            )
            card.grid(row=0, column=index, sticky="nsew", padx=4)
            kpi_bar.columnconfigure(index, weight=1)
            tk.Label(card, text=title, bg=PANEL, fg=MUTED,
                     font=self.fonts["label"], anchor="e").pack(
                fill="x", padx=12, pady=(6, 0)
            )
            value = tk.Label(card, text="—", bg=PANEL, fg=tone,
                             font=self.fonts["value"], anchor="e")
            value.pack(fill="x", padx=12, pady=(0, 6))
            self.kpi_values[key] = value

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)

        nav = tk.Frame(body, bg=HEADER, width=232)
        nav.pack(side="right", fill="y")
        nav.pack_propagate(False)
        nav_inner = tk.Frame(nav, bg=HEADER)
        nav_inner.pack(side="top", fill="both", expand=True, pady=(6, 0))
        self.nav_buttons: dict[str, tk.Button] = {}
        hidden = set(self.prefs.get("hidden_panels") or [])
        order = list(self.prefs.get("panel_order") or [])
        items = [(key, label) for key, label in NAV_ITEMS if key not in hidden]
        if order:
            rank = {key: index for index, key in enumerate(order)}
            items.sort(key=lambda pair: rank.get(pair[0], len(rank) + 1))
        for key, label in items:
            icon = NAV_ICONS.get(key, "•")
            button = tk.Button(
                nav_inner, text=f"{label}  {icon}", anchor="e", relief="flat", bd=0,
                bg=HEADER, fg=MUTED, activebackground=PANEL2, activeforeground=FG,
                font=self.fonts["h2"], padx=14, pady=8, cursor="hand2",
                command=lambda name=key: self.show(name),
            )
            button.pack(fill="x", padx=6, pady=1)
            self.nav_buttons[key] = button

        foot = tk.Frame(nav, bg=HEADER)
        foot.pack(side="bottom", fill="x", padx=10, pady=10)
        tk.Button(
            foot, text="🖥  کنسول وب (ورود خودکار)", anchor="e", relief="flat",
            bd=0, bg=PANEL2, fg=ACCENT, activebackground=SELECT,
            activeforeground=FG, font=self.fonts["small"], padx=10, pady=7,
            cursor="hand2", command=self.open_web_console,
        ).pack(fill="x")
        tk.Label(
            foot, text="MPP v3 · 19 پنل وب", bg=HEADER, fg=MUTED,
            font=self.fonts["small"], anchor="e",
        ).pack(fill="x", pady=(6, 0))

        self.content = tk.Frame(body, bg=BG)
        self.content.pack(side="right", fill="both", expand=True, padx=12, pady=12)

        bar = tk.Frame(self.root, bg=HEADER)
        bar.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="آماده")
        self.status_label = tk.Label(
            bar, textvariable=self.status_var, bg=HEADER, fg=MUTED,
            font=self.fonts["small"], anchor="e", padx=14, pady=5,
        )
        self.status_label.pack(side="right", fill="x", expand=True)
        self.busy_var = tk.StringVar(value="")
        self.busy_label = tk.Label(
            bar, textvariable=self.busy_var, bg=HEADER, fg=ACCENT,
            font=self.fonts["small"], anchor="w", padx=14, pady=5,
        )
        self.busy_label.pack(side="left")

    # ---------------------------------------------------------------- lifecycle

    def show(self, key: str) -> None:
        page_class = PAGES.get(key)
        if page_class is None:
            return
        if key not in self._pages:
            page = page_class(self, self.content)
            page.key = key
            self._pages[key] = page
        for name, page in self._pages.items():
            if name == key:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        self._current = key
        for name, button in self.nav_buttons.items():
            active = name == key
            button.configure(bg=PANEL if active else HEADER, fg=FG if active else MUTED)
        self.refresh()

    def apply_preferences(self, prefs: dict) -> None:
        """Persist the owner's look and rebuild every widget with it live."""
        self.prefs = prefs
        self.root.after(60, self._rebuild_interface)

    def _rebuild_interface(self) -> None:
        """Recreate the whole shell so a new theme/font applies immediately.

        Widgets read the module-level colours when they are created, so the only
        reliable live re-theme is to rebuild the shell instead of recolouring
        each widget by hand. Pages are recreated lazily on the next show().
        """
        if self._closed:
            return
        current = self._current or "dashboard"
        for widget in list(self.root.winfo_children()):
            widget.destroy()
        self._pages.clear()
        self._current = None
        _apply_palette(self.prefs)
        self.root.configure(bg=BG)
        self.root.title(self.prefs.get("app_title") or "MultiPlatformPublisher")
        self.fonts = self._pick_fonts()
        self._configure_style()
        self._build_shell()
        self.show(current if current in PAGES else "dashboard")

    def refresh(self) -> None:
        if self._closed:
            return
        try:
            self._refresh_pills()
            page = self._pages.get(self._current or "")
            if page is not None:
                page.refresh()
        except Exception as exc:
            log.exception("desktop refresh failed")
            self.set_status(f"خطا در به‌روزرسانی: {type(exc).__name__}: {exc}", "bad")

    def _refresh_pills(self) -> None:
        snapshot = self._snapshot
        status = snapshot["status"] if snapshot else self.app.status()
        monitoring = (
            snapshot["monitoring"] if snapshot else self.app.monitoring_summary()
        )
        health = vm.system_health(status, monitoring)
        if status.get("global_stop"):
            label, tone = "توقف سراسری", BAD
        elif health["key"] in {"critical", "attention"}:
            # Same verdict as the dashboard banner: a blocked customer or a
            # pending retry is "needs attention", never "healthy".
            label, tone = "نیازمند توجه", WARN
        elif status.get("forwarding_paused"):
            label, tone = "انتشار مکث‌شده", WARN
        else:
            label, tone = "سالم", OK
        self._set_pill("health", f"سلامت: {label}", tone)
        self._set_pill(
            "mode",
            "حالت: Mock" if status.get("mock_mode") else "حالت: واقعی",
            MUTED if status.get("mock_mode") else ACCENT,
        )
        self._set_pill(
            "forward",
            "فوروارد: مکث" if status.get("forwarding_paused") else "فوروارد: فعال",
            WARN if status.get("forwarding_paused") else OK,
        )
        self._set_pill(
            "stop", "توقف: فعال" if status.get("global_stop") else "توقف: آزاد",
            BAD if status.get("global_stop") else MUTED,
        )
        queue = status.get("queue") or {}
        metrics = status.get("metrics") or {}
        for key, value in (
            ("pending", queue.get("pending", 0)),
            ("publishing", queue.get("publishing", 0)),
            ("review", queue.get("needs_manager_review", 0)),
            ("delivered", metrics.get("delivery_published", 0)),
        ):
            label = getattr(self, "kpi_values", {}).get(key)
            if label is not None:
                label.configure(text=vm.fa_int(value))

    def _set_pill(self, key: str, text: str, color: str) -> None:
        label = self.pills.get(key)
        if label is not None:
            label.configure(text=text, fg=color)

    def set_status(self, text: str, tone: str = "muted") -> None:
        self.status_var.set(text)
        self.status_label.configure(fg=TONES.get(tone, MUTED))

    def flash(self, text: str, tone: str = "muted") -> None:
        """Status line feedback; errors additionally surface in a dialog."""
        self.set_status(text, tone)
        if tone == "bad":
            messagebox.showerror("خطا", text, parent=self.root)

    # ------------------------------------------------------- background tasks

    def run_async(self, label: str, work, done=None, on_error=None) -> bool:
        """Run ``work`` on a daemon worker; deliver its result on the UI thread.

        Returns immediately, so a slow Telegram call or a big query can never
        freeze the window. ``done``/``on_error`` are always called from Tk.
        """
        if self._closed:
            return False
        self._busy += 1
        self._busy_label = label
        self.busy_var.set(f"⏳ {label}…")

        def runner() -> None:
            try:
                result = work()
            except Exception as exc:
                log.exception("background task failed: %s", label)
                self._task_queue.put(("error", label, exc, done, on_error))
            else:
                self._task_queue.put(("done", label, result, done, on_error))

        thread = threading.Thread(target=runner, name="mpp-task", daemon=True)
        self._task_threads = [item for item in self._task_threads if item.is_alive()]
        self._task_threads.append(thread)
        thread.start()
        return True

    def _poll_tasks(self) -> None:
        if self._closed:
            return
        while True:
            try:
                kind, label, payload, done, on_error = self._task_queue.get_nowait()
            except queue.Empty:
                break
            self._busy = max(0, self._busy - 1)
            if self._busy == 0:
                self._busy_label = ""
            if kind == "done":
                try:
                    if done is not None:
                        done(payload)
                    self.set_status(f"✔ {label} انجام شد.", "ok")
                except Exception as exc:
                    log.exception("background result handler failed: %s", label)
                    self.flash(f"خطا در نمایش نتیجهٔ «{label}»: {exc}", "bad")
            else:
                if on_error is not None:
                    try:
                        on_error(payload)
                        continue
                    except Exception:
                        log.exception("error handler failed: %s", label)
                self.flash(f"«{label}» ناموفق بود: {payload}", "bad")
        self._poll_job = self.root.after(80, self._poll_tasks)

    def _animate_busy(self) -> None:
        if self._closed:
            return
        if self._busy:
            self._busy_phase = (self._busy_phase + 1) % 4
            self.busy_var.set(f"⏳ {self._busy_label}" + "." * self._busy_phase)
        elif self.busy_var.get():
            self.busy_var.set("")
        self._busy_job = self.root.after(400, self._animate_busy)

    def _tick(self) -> None:
        if self._closed:
            return
        self._drain_status()
        self.refresh()
        self._tick_job = self.root.after(self.refresh_ms, self._tick)

    # --------------------------------------------------- background snapshots

    def _status_loop(self) -> None:
        """Read status off the Tk thread; the UI stays responsive."""
        while not self._stop_worker.is_set():
            try:
                snapshot = {
                    "status": self.app.status(),
                    "monitoring": self.app.monitoring_summary(),
                }
                if self._stop_worker.is_set():
                    # Closing: a snapshot taken while the DB was busy is stale
                    # and nobody drains the queue any more.
                    break
                while True:
                    try:
                        self._status_queue.put_nowait(snapshot)
                        break
                    except queue.Full:
                        try:
                            self._status_queue.get_nowait()
                        except queue.Empty:
                            pass
            except Exception:
                log.exception("background status snapshot failed")
            self._stop_worker.wait(max(1.0, self.refresh_ms / 1000.0))

    def _drain_status(self) -> None:
        latest = None
        while True:
            try:
                latest = self._status_queue.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            self._snapshot = latest

    def run(self) -> None:
        self._stop_worker.clear()
        self._worker = threading.Thread(
            target=self._status_loop, name="mpp-status", daemon=True
        )
        self._worker.start()
        try:
            self.root.mainloop()
        finally:
            self._stop_worker.set()

    def open_web_console(self) -> None:
        """Open the multi-panel web console in an app window, already signed in.

        The same local server the web console uses is started once per desktop
        window; the URL carries the one-time token so the owner never types it.
        """
        try:
            if self._dashboard_server is None:
                from ..dashboard import DashboardServer

                self._dashboard_server = DashboardServer(
                    self.app, host="127.0.0.1", port=0
                )
                self._dashboard_url = self._dashboard_server.start_background()
            # The console sets its HttpOnly session cookie on the first page
            # load, so opening the URL is the whole "login" step.
            url = self._dashboard_url
            browser = find_app_browser()
            if browser:
                profile = Path(tempfile.gettempdir()) / "mpp-command-center-profile"
                profile.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(
                    [
                        browser,
                        f"--app={url}",
                        "--window-size=1600,960",
                        f"--user-data-dir={profile}",
                        "--no-first-run",
                        "--no-default-browser-check",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                import webbrowser

                webbrowser.open(url)
            self.set_status("کنسول وب با ورود خودکار باز شد.", "ok")
        except Exception as exc:
            log.exception("web console could not be opened")
            self.flash(f"کنسول وب باز نشد: {exc}", "bad")

    def close(self) -> None:
        """Stop timers, the console server and the snapshot worker."""
        if self._closed:
            return
        self._closed = True
        server = getattr(self, "_dashboard_server", None)
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                log.debug("console server shutdown failed", exc_info=True)
            self._dashboard_server = None
        self._stop_worker.set()
        for job in (
            getattr(self, "_tick_job", None),
            getattr(self, "_poll_job", None),
            getattr(self, "_busy_job", None),
        ):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:  # pragma: no cover - window already gone
                    pass
        worker = self._worker
        if worker is not None and worker.is_alive():
            # A snapshot can sit in a SQLite busy wait for up to 5 seconds while
            # another thread holds the write lock (K-044), so a 2 second join
            # closed the window and left the thread alive.
            worker.join(timeout=CLOSE_JOIN_SECONDS)
            if worker.is_alive():
                log.warning(
                    "status worker %s still busy after %.0fs; leaving it to exit",
                    worker.name, CLOSE_JOIN_SECONDS,
                )
        # Give in-flight service calls a bounded chance to finish; they are
        # daemons and never touch widgets once the queue is no longer drained.
        deadline = time.monotonic() + 2.0
        for thread in self._task_threads:
            if thread.is_alive():
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
        try:
            self.root.destroy()
        except tk.TclError:  # pragma: no cover - already destroyed
            pass


BROWSER_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def find_app_browser() -> str | None:
    """The Chromium executable that can host the command center as an app window."""
    candidates = [os.environ.get("MPP_BROWSER_PATH", ""), *BROWSER_CANDIDATES]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    if sys.platform.startswith("win"):
        for name in ("msedge.exe", "chrome.exe"):
            for base in (os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", "")):
                if not base:
                    continue
                candidate = Path(base) / "Microsoft" / "Edge" / "Application" / name
                if candidate.is_file():
                    return str(candidate)
    return None


WINDOW_MARKER = "MPP-App"
ALREADY_RUNNING_TEXT = "برنامه از قبل باز است"


def window_marker(port: int) -> str:
    """Unique fragment the page writes into its title (window discovery)."""
    return f"[{WINDOW_MARKER} {int(port)}]"


APP_TITLE_HINTS = ("MPP v3", "مرکز عملیات فوروارد")
CHROMIUM_NAMES = ("msedge.exe", "chrome.exe")


def _window_titles() -> list[tuple[int, str, int]]:
    """(hwnd, title, owner pid) for every visible titled window."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    rows: list[tuple[int, str, int]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rows.append((int(hwnd), buffer.value, int(pid.value)))
        return True

    user32.EnumWindows(_visit, 0)
    return rows


def find_app_windows(
    marker: str | None = None, browser_pid: int | None = None
) -> list[int]:
    """Windows of the command center.

    The browser process that hosts the window is the reliable identity (its
    profile is unique per run). The title is only a fallback for a page that
    predates the title marker.
    """
    from ..security.single_instance import process_name

    handles: list[int] = []
    for hwnd, title, pid in _window_titles():
        if browser_pid and pid == browser_pid:
            handles.append(hwnd)
            continue
        if marker and marker in title:
            handles.append(hwnd)
            continue
        if any(hint in title for hint in APP_TITLE_HINTS) and (
            process_name(pid).lower() in CHROMIUM_NAMES
        ):
            handles.append(hwnd)
    return handles


def focus_app_window(
    marker: str | None = None, browser_pid: int | None = None
) -> bool:
    """Restore and raise the already-open app window."""
    if os.name != "nt":
        return False
    import ctypes

    user32 = ctypes.windll.user32
    for hwnd in find_app_windows(marker, browser_pid):
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        if not user32.SetForegroundWindow(hwnd):
            # Windows can refuse foreground changes; FlashWindow still shows
            # the user exactly which window is already open.
            user32.FlashWindow(hwnd, True)
        return True
    return False


def notify_already_running(message: str = ALREADY_RUNNING_TEXT) -> None:
    """Visible feedback instead of a silent exit (auto-dismissed)."""
    print(message, flush=True)
    if os.name != "nt":
        return
    if os.environ.get("MPP_GUI_NO_DIALOG") == "1":
        return
    import ctypes

    title = "MultiPlatformPublisher"
    MB_ICONINFORMATION = 0x40
    MB_SETFOREGROUND = 0x10000
    MB_TOPMOST = 0x40000

    def _dismiss() -> None:
        user32 = ctypes.windll.user32
        for _ in range(40):
            time.sleep(0.25)
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                time.sleep(2.0)
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                return

    threading.Thread(target=_dismiss, name="mpp-dialog-dismiss", daemon=True).start()
    try:
        ctypes.windll.user32.MessageBoxW(
            None, message, title, MB_ICONINFORMATION | MB_SETFOREGROUND | MB_TOPMOST
        )
    except Exception as exc:  # noqa: BLE001 - never fail silently
        log.warning("could not show the already-running dialog: %s", exc)


def _spawn_app_window(browser: str, url: str) -> subprocess.Popen:
    # A profile per application process: Chromium can never hand the URL to a
    # stale browser window from an earlier run, and the spawned process is the
    # one that owns the window (so it can be focused and watched reliably).
    profile = Path(tempfile.gettempdir()) / f"mpp-command-center-{os.getpid()}"
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        [
            browser,
            f"--app={url}",
            "--window-size=1600,960",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _wait_for_window_close(
    process: subprocess.Popen, marker: str, browser_pid: int | None = None
) -> None:
    """Block until the app window (and the browser hosting it) is gone."""
    if os.name != "nt":
        process.wait()
        return
    deadline = time.monotonic() + 25.0
    appeared = False
    while time.monotonic() < deadline:
        if find_app_windows(marker, browser_pid):
            appeared = True
            break
        if process.poll() is not None:
            break
        time.sleep(0.25)
    if not appeared:
        # The browser exited before showing a window: nothing left to host it.
        process.wait()
        return
    while True:
        if not find_app_windows(marker, browser_pid):
            # Closing the window must leave nothing behind: wait briefly for
            # Chromium to exit, then terminate its own process tree.
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                from ..security.single_instance import terminate_process

                if not terminate_process(process.pid):
                    log.warning("browser pid %s did not exit after its window", process.pid)
            return
        time.sleep(0.4)


def run_command_center(app, port: int = 0, instance=None) -> None:
    """Serve the local command center and show it as a desktop app window.

    The page is the same one ``mpp dashboard`` serves; it is opened in a
    Chromium ``--app`` window so it has no browser chrome, address bar or tabs,
    i.e. it looks and behaves like a native Windows application. The server
    lives exactly as long as that window.
    """
    from ..dashboard import DashboardServer
    from ..security.single_instance import GuiInstance

    guard = instance or GuiInstance(app.config.data_dir / "mpp-gui.lock")
    if not guard.record:
        guard.acquire()

    server = DashboardServer(app, host="127.0.0.1", port=port)
    server.instance_token = guard.token
    url = server.start_background()
    guard.update(server.actual_port, url)
    marker = window_marker(server.actual_port)
    print(f"command center: {url}", flush=True)

    browser = find_app_browser()
    process: subprocess.Popen | None = None
    browser_pid: int | None = None

    def _focus() -> dict[str, object]:
        if focus_app_window(marker, browser_pid):
            return {"focused": True}
        if browser:  # window gone but the server is alive: reopen it
            try:
                _spawn_app_window(browser, url)
                return {"focused": False, "opened": True}
            except OSError as exc:
                log.warning("could not reopen the command center: %s", exc)
        return {"focused": False}

    server.on_focus = _focus
    try:
        if browser:
            process = _spawn_app_window(browser, url)
            browser_pid = process.pid
            _wait_for_window_close(process, marker, browser_pid)
        else:  # pragma: no cover - depends on the machine
            import webbrowser

            webbrowser.open(url)
            print("no Edge/Chrome found: opened in the default browser (Ctrl+C to close)")
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        profile = Path(tempfile.gettempdir()) / f"mpp-command-center-{os.getpid()}"
        shutil.rmtree(profile, ignore_errors=True)
        print("command center closed", flush=True)


class EngineThread:
    """Run the forwarding engine beside the GUI window.

    The control room used to serve only its own page: scheduler, bot polling
    and the panel dispatcher live in ``App.run_forever`` and were only started
    by the CLI. Opening the app therefore left every bot silent. The engine now
    runs in a daemon thread for exactly as long as the window is open, and the
    service lock keeps ``mpp run`` from starting a second one.
    """

    def __init__(self, app) -> None:
        self.app = app
        self._thread: threading.Thread | None = None
        self.instance = None

    def start(self) -> bool:
        if self._thread is not None:
            return True
        from ..security import SingleInstance, SingleInstanceError

        instance = SingleInstance(
            "Global\\MultiPlatformPublisher",
            lock_path=self.app.config.data_dir / "mpp.lock",
        )
        try:
            acquired = instance.acquire()
        except SingleInstanceError as exc:
            log.warning("engine lock failed (%s); the panel will not poll", exc)
            return False
        if not acquired:
            log.warning(
                "the engine is already running in another process; "
                "this window will not start a second one"
            )
            return False
        self.instance = instance
        # A persisted "armed" decision means the owner already approved real
        # publication; starting the app (or Windows signing in) is the same
        # explicit act, so the engine may actually send instead of sitting
        # silently blocked until someone opens a terminal.
        self.app.live_confirmed = bool(self.app.state.is_first_run_armed())
        self._thread = threading.Thread(target=self._run, name="mpp-engine", daemon=True)
        self._thread.start()
        log.info("engine started beside the GUI window")
        return True

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self.app.run_forever())
        except Exception:
            log.exception("engine stopped unexpectedly")
        finally:
            try:
                loop.close()
            finally:
                asyncio.set_event_loop(None)

    def stop(self, timeout: float = 15.0) -> None:
        """Ask every loop to finish, then release the service lock."""
        try:
            self.app.scheduler.request_stop()
            if self.app.bot_poller is not None:
                self.app.bot_poller.request_stop()
            for panel in getattr(self.app, "panel_pollers", []):
                panel.request_stop()
        finally:
            if self._thread is not None:
                self._thread.join(timeout)
            if self.instance is not None:
                self.instance.release()
            self._thread = None
            self.instance = None


def launch(app, refresh_ms: int = 5000, classic: bool = False, port: int = 0) -> None:
    """Open the one GUI window this machine is allowed to run.

    A second start never exits silently: if the running instance answers, its
    window is focused and "برنامه از قبل باز است" is shown. A leftover process
    that no longer serves its window is treated as stale and replaced.

    The lock is GUI-scoped on purpose: CLI commands (status/doctor/run) must
    still work while the panel is open.
    """
    from ..security import GuiInstance, SingleInstanceError

    # Set before any window exists so the taskbar uses the app's own identity.
    set_windows_app_id()

    guard = GuiInstance(app.config.data_dir / "mpp-gui.lock")
    try:
        result = guard.acquire()
    except SingleInstanceError as exc:
        log.error("GUI single-instance lock failed: %s", exc)
        notify_already_running(f"قفل اجرای برنامه باز نشد: {exc}")
        return
    if not result.is_primary:
        log.info(
            "already-running window focused (pid %s, port %s)",
            result.record.get("pid"),
            result.record.get("port"),
        )
        notify_already_running(result.message or ALREADY_RUNNING_TEXT)
        return
    if result.status == "recovered":
        log.warning("stale GUI lock reclaimed; starting the primary window")
    engine = EngineThread(app)
    engine.start()
    try:
        if classic:
            desktop = DesktopApp(app, refresh_ms=refresh_ms)
            desktop.run()
        else:
            run_command_center(app, port=port, instance=guard)
    finally:
        engine.stop()
        guard.release()
