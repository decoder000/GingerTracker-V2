"""
Ginger Tracker — Pure Dark / Pure Light Design System, Typography & Flat UI Primitives.

Provides:
- DPI awareness (SetProcessDpiAwareness(1))
- Pure Dark (#09090B) and Pure Light (#FFFFFF) themes persisted to config.json
- Windows 11 typography (Segoe UI Variable Text / Display + Cascadia Mono)
- Custom ThinScrollbar and FlatTable (replacing legacy ttk.Treeview)
"""

import os
import sys
import json
import ctypes
import tkinter as tk
import tkinter.font as tkfont

from telemetry_store import CONFIG_FILE, DEFAULT_DATA_DIR
from display_adapter import enable_per_monitor_v2_dpi


def enable_windows_dpi_awareness():
    """Enables Per-Monitor V2 DPI awareness on Windows before creating tk.Tk()."""
    enable_per_monitor_v2_dpi()


def scale_px(base_px, dpi_scale=1.0):
    """Scales pixel dimensions cleanly for the active monitor's DPI scale factor."""
    return max(1, int(round(base_px * max(1.0, float(dpi_scale)))))


def get_app_icon_path():
    """Resolves app_icon.ico in both PyInstaller onefile (_MEIPASS) and dev mode (../assets/)."""
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, "app_icon.ico"))
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.normpath(os.path.join(here, "..", "assets", "app_icon.ico")))
    candidates.append(os.path.join(here, "app_icon.ico"))
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "app_icon.ico"))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def apply_window_icon(win):
    """Applies app_icon.ico to a Tkinter root or Toplevel window."""
    ico = get_app_icon_path()
    if not ico:
        return
    try:
        win.iconbitmap(default=ico)
    except Exception:
        try:
            win.iconbitmap(ico)
        except Exception:
            pass


_FONT_CACHE = {}


def get_fonts(root=None):
    """Detects Windows 11 minimalist fonts (Segoe UI Variable Text / Display + Cascadia Mono)."""
    if _FONT_CACHE:
        return _FONT_CACHE
    try:
        fams = set(tkfont.families(root))
    except Exception:
        fams = set()

    ui_text = (
        "Segoe UI Variable Text"
        if "Segoe UI Variable Text" in fams
        else ("Segoe UI Variable Display" if "Segoe UI Variable Display" in fams else "Segoe UI")
    )
    ui_display = (
        "Segoe UI Variable Display"
        if "Segoe UI Variable Display" in fams
        else ui_text
    )
    mono_font = "Cascadia Mono" if "Cascadia Mono" in fams else "Consolas"

    _FONT_CACHE["ui"] = ui_text
    _FONT_CACHE["display"] = ui_display
    _FONT_CACHE["mono"] = mono_font
    return _FONT_CACHE


THEMES = {
    "dark": {
        "name": "dark",
        "toggle_icon": "sun",
        "toggle_tooltip": "Light Mode",
        "bg_root": "#09090B",
        "bg_surface": "#111113",
        "bg_elevated": "#18181B",
        "bg_hover": "#222226",
        "bg_header": "#09090B",
        "bg_footer": "#09090B",
        "border": "#27272A",
        "border_subtle": "#1E1E22",
        "border_focus": "#3B82F6",
        "text_primary": "#FAFAFA",
        "text_secondary": "#A1A1AA",
        "text_muted": "#71717A",
        "accent": "#3B82F6",
        "accent_hover": "#2563EB",
        "accent_mono": "#FFFFFF",
        "accent_bg": "#172033",
        "sky": "#38BDF8",
        "sky_bg": "#0D2436",
        "success": "#10B981",
        "success_bg": "#0B261E",
        "warning": "#F59E0B",
        "warning_bg": "#2B1F0A",
        "danger": "#EF4444",
        "danger_bg": "#2A1215",
        "purple": "#A78BFA",
        "purple_bg": "#1F1833",
        "btn_primary_bg": "#FAFAFA",
        "btn_primary_fg": "#09090B",
        "btn_primary_hover": "#E4E4E7",
        "btn_accent_bg": "#3B82F6",
        "btn_accent_fg": "#FFFFFF",
        "btn_accent_hover": "#2563EB",
        "btn_neutral_bg": "#18181B",
        "btn_neutral_fg": "#A1A1AA",
        "btn_neutral_hover": "#27272A",
        "btn_danger_bg": "#DC2626",
        "btn_danger_fg": "#FFFFFF",
        "btn_danger_hover": "#B91C1C",
        "input_bg": "#111113",
        "input_fg": "#FAFAFA",
        "scroll_thumb": "#27272A",
        "scroll_thumb_hover": "#3F3F46",
    },
    "light": {
        "name": "light",
        "toggle_icon": "moon",
        "toggle_tooltip": "Dark Mode",
        "bg_root": "#FFFFFF",
        "bg_surface": "#FAFAFA",
        "bg_elevated": "#F4F4F5",
        "bg_hover": "#E4E4E7",
        "bg_header": "#FFFFFF",
        "bg_footer": "#FAFAFA",
        "border": "#E4E4E7",
        "border_subtle": "#F0F0F2",
        "border_focus": "#2563EB",
        "text_primary": "#09090B",
        "text_secondary": "#52525B",
        "text_muted": "#71717A",
        "accent": "#2563EB",
        "accent_hover": "#1D4ED8",
        "accent_mono": "#18181B",
        "accent_bg": "#EFF6FF",
        "sky": "#0284C7",
        "sky_bg": "#E0F2FE",
        "success": "#059669",
        "success_bg": "#ECFDF5",
        "warning": "#D97706",
        "warning_bg": "#FEF3C7",
        "danger": "#DC2626",
        "danger_bg": "#FEE2E2",
        "purple": "#7C3AED",
        "purple_bg": "#F3E8FF",
        "btn_primary_bg": "#18181B",
        "btn_primary_fg": "#FFFFFF",
        "btn_primary_hover": "#27272A",
        "btn_accent_bg": "#2563EB",
        "btn_accent_fg": "#FFFFFF",
        "btn_accent_hover": "#1D4ED8",
        "btn_neutral_bg": "#F4F4F5",
        "btn_neutral_fg": "#52525B",
        "btn_neutral_hover": "#E4E4E7",
        "btn_danger_bg": "#DC2626",
        "btn_danger_fg": "#FFFFFF",
        "btn_danger_hover": "#B91C1C",
        "input_bg": "#FFFFFF",
        "input_fg": "#09090B",
        "scroll_thumb": "#D4D4D8",
        "scroll_thumb_hover": "#A1A1AA",
    },
}


def get_theme(mode="dark"):
    return THEMES["light"] if mode == "light" else THEMES["dark"]


def get_role_badge_colors(role_name, theme):
    if role_name == "Checker":
        return theme["sky"], theme["sky_bg"]
    if role_name == "Labeler":
        return theme["success"], theme["success_bg"]
    if role_name == "Filterer":
        return theme["warning"], theme["warning_bg"]
    if role_name in ("Reviewer", "Judger"):
        return theme["purple"], theme["purple_bg"]
    return theme["text_secondary"], theme["bg_elevated"]


def get_status_pill_colors(category, theme):
    if category == "Reported":
        return theme["success"], theme["success_bg"]
    if category == "Pushback":
        return theme["warning"], theme["warning_bg"]
    if category == "Reviewed":
        return theme["purple"], theme["purple_bg"]
    return theme["sky"], theme["sky_bg"]


def load_saved_theme_mode():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                dat = json.load(f)
                mode = dat.get("theme", "dark")
                if mode in ("dark", "light"):
                    return mode
        except Exception:
            pass
    return "dark"


def save_theme_mode(mode):
    try:
        os.makedirs(DEFAULT_DATA_DIR, exist_ok=True)
        dat = {}
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    dat = json.load(f)
            except Exception:
                dat = {}
        dat["theme"] = mode
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(dat, f, indent=2)
    except Exception:
        pass


def load_saved_window_pos():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                dat = json.load(f)
                x, y = dat.get("win_x"), dat.get("win_y")
                if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                    return int(x), int(y)
        except Exception:
            pass
    return None


def save_window_pos(x, y):
    try:
        os.makedirs(DEFAULT_DATA_DIR, exist_ok=True)
        dat = {}
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    dat = json.load(f)
            except Exception:
                dat = {}
        dat["win_x"] = int(x)
        dat["win_y"] = int(y)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(dat, f, indent=2)
    except Exception:
        pass


class ThinScrollbar(tk.Canvas):
    """Minimalist 8px thin custom scrollbar with drag support and zero native chrome."""

    def __init__(self, parent, command=None, theme=None):
        self.t = theme or get_theme("dark")
        super().__init__(
            parent,
            width=8,
            bg=self.t["bg_surface"],
            highlightthickness=0,
            bd=0,
        )
        self._command = command
        self._lo = 0.0
        self._hi = 1.0
        self._hovered = False
        self._dragging = False
        self._drag_offset = 0.0

        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def set(self, lo, hi):
        self._lo = float(lo)
        self._hi = float(hi)
        self._redraw()

    def apply_theme(self, theme):
        self.t = theme
        self.configure(bg=theme["bg_surface"])
        self._redraw()

    def _redraw(self):
        self.delete("all")
        h = self.winfo_height()
        if h <= 2 or (self._lo <= 0.001 and self._hi >= 0.999):
            return
        y0 = max(2, int(self._lo * h))
        y1 = min(h - 2, max(y0 + 24, int(self._hi * h)))
        col = self.t["scroll_thumb_hover"] if (self._hovered or self._dragging) else self.t["scroll_thumb"]
        self.create_rectangle(2, y0, 6, y1, fill=col, outline="")

    def _on_enter(self, _e):
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e):
        self._hovered = False
        self._redraw()

    def _on_press(self, e):
        h = max(1, self.winfo_height())
        frac = e.y / h
        if self._lo <= frac <= self._hi:
            self._dragging = True
            self._drag_offset = frac - self._lo
        elif self._command:
            span = self._hi - self._lo
            target = max(0.0, min(1.0 - span, frac - span / 2.0))
            self._command("moveto", target)

    def _on_drag(self, e):
        if not self._dragging or not self._command:
            return
        h = max(1, self.winfo_height())
        span = self._hi - self._lo
        target = max(0.0, min(1.0 - span, (e.y / h) - self._drag_offset))
        self._command("moveto", target)

    def _on_release(self, _e):
        self._dragging = False
        self._redraw()


class FlatTable(tk.Frame):
    """
    Virtualized ultra-minimal flat table rendered on a SINGLE tk.Canvas viewport.
    Zero per-row Win32 HWNDs: renders only the ~25-35 visible rows inside the
    current scroll window at 60 FPS with hover highlights, inline status pills,
    1px hairline row separators, and a sleek ThinScrollbar.
    """

    def __init__(
        self,
        parent,
        columns,
        theme,
        fonts,
        on_row_click=None,
        empty_text="No records",
        row_height=34,
        frame_ms=16,
    ):
        super().__init__(parent, bg=theme["bg_surface"])
        self.t = theme
        self.fonts = fonts
        self.columns = columns
        self.on_row_click = on_row_click
        self.empty_text = empty_text
        self.row_height = row_height
        self._frame_ms = max(4, int(frame_ms))
        self._pending_wheel_delta = 0.0
        self._wheel_after_id = None

        self._rows_data = []
        self._scroll_y = 0.0
        self._hover_idx = -1
        self._visible_first_idx = 0
        self._col_layout = []  # [(x0, width, col_dict), ...]
        self._last_sig = None
        self._slot_pool = []   # Recycled Canvas item dicts per visible row slot
        self._empty_item_id = None

        # Single-HWND header canvas
        self.hdr_canvas = tk.Canvas(
            self, height=30, bg=theme["bg_surface"], highlightthickness=0, bd=0
        )
        self.hdr_canvas.pack(fill="x")
        self.hdr_sep = tk.Frame(self, bg=theme["border"], height=1)
        self.hdr_sep.pack(fill="x")

        # Single-HWND virtualized body canvas + ThinScrollbar
        self.body_wrap = tk.Frame(self, bg=theme["bg_surface"])
        self.body_wrap.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(
            self.body_wrap,
            bg=theme["bg_surface"],
            highlightthickness=0,
            bd=0,
            cursor="hand2" if on_row_click else "",
        )
        self.scrollbar = ThinScrollbar(self.body_wrap, command=self._on_scrollbar, theme=theme)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y", padx=(2, 2))

        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        if self.on_row_click:
            self.canvas.bind("<Button-1>", self._on_click)

    def _compute_columns(self, total_w):
        pad_x = 12
        usable_w = max(100, total_w - pad_x * 2)
        total_weight = sum(c.get("weight", 1) for c in self.columns) or 1
        min_sum = sum(c.get("min_w", 50) for c in self.columns)
        scale = usable_w / max(usable_w, min_sum)

        layout = []
        x = float(pad_x)
        for c in self.columns:
            w = max(c.get("min_w", 50) * scale, usable_w * (c.get("weight", 1) / total_weight))
            layout.append((x, w, c))
            x += w
        # Normalize to fit usable_w cleanly
        if x > pad_x:
            ratio = usable_w / (x - pad_x)
            norm_layout = []
            nx = float(pad_x)
            for _, w, c in layout:
                nw = w * ratio
                norm_layout.append((nx, nw, c))
                nx += nw
            self._col_layout = norm_layout
        else:
            self._col_layout = layout

    def _on_resize(self, _e=None):
        w = self.canvas.winfo_width()
        if w <= 2:
            return
        self._compute_columns(w)
        self._clamp_scroll()
        self._draw_header()
        self._draw_visible_rows()

    def _clamp_scroll(self):
        view_h = max(1, self.canvas.winfo_height())
        total_h = len(self._rows_data) * self.row_height
        max_scroll = max(0.0, float(total_h - view_h))
        if self._scroll_y < 0.0:
            self._scroll_y = 0.0
        elif self._scroll_y > max_scroll:
            self._scroll_y = max_scroll
        if total_h <= view_h or total_h == 0:
            self.scrollbar.set(0.0, 1.0)
        else:
            lo = self._scroll_y / total_h
            hi = min(1.0, (self._scroll_y + view_h) / total_h)
            self.scrollbar.set(lo, hi)

    def _on_scrollbar(self, action, *args):
        total_h = max(1, len(self._rows_data) * self.row_height)
        if action == "moveto" and args:
            self._scroll_y = float(args[0]) * total_h
        elif action == "scroll" and len(args) >= 2:
            step = int(args[0]) * self.row_height
            self._scroll_y += step
        self._clamp_scroll()
        self._draw_visible_rows()

    def set_frame_ms(self, frame_ms):
        """Updates the scroll coalescing cadence when moving across monitors of different Hz."""
        self._frame_ms = max(4, int(frame_ms))

    def _on_mousewheel(self, event):
        """Coalesces high-polling-rate mousewheel events to at most 1 redraw per display frame."""
        self._pending_wheel_delta += (-1.0 * (event.delta / 120.0)) * self.row_height * 2.5
        if self._wheel_after_id is None:
            self._wheel_after_id = self.after(self._frame_ms, self._flush_wheel_scroll)
        return "break"

    def _flush_wheel_scroll(self):
        self._wheel_after_id = None
        if self._pending_wheel_delta != 0.0:
            self._scroll_y += self._pending_wheel_delta
            self._pending_wheel_delta = 0.0
            self._clamp_scroll()
            self._draw_visible_rows()

    def _update_hover_highlight(self, old_idx, new_idx):
        """O(1) hover update: toggles only the 2 affected slot rectangles instead of redrawing all rows."""
        c = self.canvas
        view_w = c.winfo_width()
        rh = self.row_height
        first_idx = self._visible_first_idx
        pool_len = len(self._slot_pool)

        if old_idx >= 0:
            old_slot = old_idx - first_idx
            if 0 <= old_slot < pool_len:
                c.itemconfigure(self._slot_pool[old_slot]["bg"], state="hidden")

        if new_idx >= 0:
            new_slot = new_idx - first_idx
            if 0 <= new_slot < pool_len and self._slot_pool[new_slot]["visible"]:
                y0 = new_idx * rh - self._scroll_y
                y1 = y0 + rh
                bg_id = self._slot_pool[new_slot]["bg"]
                c.coords(bg_id, 0, y0, view_w, y1 - 1)
                c.itemconfigure(bg_id, fill=self.t["bg_elevated"], state="normal")

    def _on_motion(self, event):
        idx = int((self._scroll_y + event.y) // self.row_height)
        if idx < 0 or idx >= len(self._rows_data):
            idx = -1
        if idx != self._hover_idx:
            old_idx = self._hover_idx
            self._hover_idx = idx
            self._update_hover_highlight(old_idx, idx)

    def _on_leave(self, _event):
        if self._hover_idx != -1:
            old_idx = self._hover_idx
            self._hover_idx = -1
            self._update_hover_highlight(old_idx, -1)

    def _on_click(self, event):
        idx = int((self._scroll_y + event.y) // self.row_height)
        if 0 <= idx < len(self._rows_data) and self.on_row_click:
            self.on_row_click(self._rows_data[idx].get("meta"))

    def scroll_to_top(self):
        """Resets vertical scroll position to the top and redraws in place."""
        self._scroll_y = 0.0
        self._hover_idx = -1
        self._clamp_scroll()
        self._draw_visible_rows()

    def set_rows(self, rows, force=False):
        n = len(rows)
        first_v = tuple(rows[0]["values"]) if n > 0 else ()
        last_v = tuple(rows[-1]["values"]) if n > 1 else ()
        sig = (n, first_v, last_v, self.t["name"])
        if not force and sig == self._last_sig:
            return
        self._last_sig = sig
        self._rows_data = rows
        self._hover_idx = -1
        self._clamp_scroll()
        if not self._col_layout:
            w = self.canvas.winfo_width()
            if w > 2:
                self._compute_columns(w)
                self._draw_header()
        self._draw_visible_rows()

    def _draw_header(self):
        c = self.hdr_canvas
        c.delete("all")
        if not self._col_layout:
            return
        t = self.t
        f_hdr = (self.fonts["ui"], 7, "bold")
        for x, w, col in self._col_layout:
            anchor = col.get("anchor", "w")
            if anchor == "center":
                tx = x + w / 2.0
            elif anchor == "e":
                tx = x + w - 6
            else:
                tx = x + 6
            c.create_text(
                tx, 15, text=col["label"].upper(), fill=t["text_muted"], font=f_hdr, anchor=anchor
            )

    def _truncate_text(self, text, max_px, is_mono=False):
        if not text:
            return ""
        char_w = 6.6 if is_mono else 6.1
        max_chars = max(3, int((max_px - 12) / char_w))
        if len(text) <= max_chars:
            return text
        return text[: max_chars - 1] + "…"

    def _ensure_slot_pool(self, needed):
        """Lazily allocates reusable Canvas item slots so scrolling/paging reuses items in place."""
        c = self.canvas
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        while len(self._slot_pool) < needed:
            bg_id = c.create_rectangle(0, 0, 1, 1, fill="", outline="", state="hidden")
            sep_id = c.create_line(0, 0, 1, 0, fill=t["border_subtle"], state="hidden")
            cells = []
            for col in self.columns:
                if col.get("pill", False):
                    rect_id = c.create_rectangle(0, 0, 1, 1, fill="", outline="", state="hidden")
                    txt_id = c.create_text(0, 0, text="", font=(ui, 7, "bold"), anchor="center", state="hidden")
                    cells.append(("pill", rect_id, txt_id))
                else:
                    f_fam = mono if col.get("mono", False) else ui
                    f_wt = "bold" if col.get("bold") else "normal"
                    txt_id = c.create_text(
                        0, 0, text="", font=(f_fam, 8, f_wt), anchor=col.get("anchor", "w"), state="hidden"
                    )
                    cells.append(("text", txt_id))
            self._slot_pool.append({"bg": bg_id, "sep": sep_id, "cells": cells, "visible": False})

    def _hide_slot(self, slot):
        if not slot["visible"]:
            return
        c = self.canvas
        c.itemconfigure(slot["bg"], state="hidden")
        c.itemconfigure(slot["sep"], state="hidden")
        for cell in slot["cells"]:
            if cell[0] == "pill":
                c.itemconfigure(cell[1], state="hidden")
                c.itemconfigure(cell[2], state="hidden")
            else:
                c.itemconfigure(cell[1], state="hidden")
        slot["visible"] = False

    def _draw_visible_rows(self):
        c = self.canvas
        view_w = c.winfo_width()
        view_h = c.winfo_height()
        if view_w <= 2 or view_h <= 2:
            return
        if not self._col_layout:
            self._compute_columns(view_w)
            self._draw_header()

        t = self.t
        rh = self.row_height
        n = len(self._rows_data)

        if n == 0:
            for slot in self._slot_pool:
                self._hide_slot(slot)
            if self._empty_item_id is None:
                self._empty_item_id = c.create_text(
                    view_w / 2.0, 40, text=self.empty_text, fill=t["text_muted"], font=(self.fonts["ui"], 9)
                )
            else:
                c.coords(self._empty_item_id, view_w / 2.0, 40)
                c.itemconfigure(self._empty_item_id, text=self.empty_text, fill=t["text_muted"], state="normal")
            return

        if self._empty_item_id is not None:
            c.itemconfigure(self._empty_item_id, state="hidden")

        first_idx = max(0, int(self._scroll_y // rh))
        last_idx = min(n, int((self._scroll_y + view_h) // rh) + 2)
        self._visible_first_idx = first_idx
        needed = max(0, last_idx - first_idx)
        self._ensure_slot_pool(needed)

        for slot_i in range(needed):
            idx = first_idx + slot_i
            slot = self._slot_pool[slot_i]
            row = self._rows_data[idx]
            vals = row["values"]
            pill_cat = row.get("pill_cat", "New")
            y0 = idx * rh - self._scroll_y
            y1 = y0 + rh
            ym = y0 + rh / 2.0

            if idx == self._hover_idx:
                c.coords(slot["bg"], 0, y0, view_w, y1 - 1)
                c.itemconfigure(slot["bg"], fill=t["bg_elevated"], state="normal")
            else:
                c.itemconfigure(slot["bg"], state="hidden")

            c.coords(slot["sep"], 12, y1 - 1, view_w - 12, y1 - 1)
            c.itemconfigure(slot["sep"], fill=t["border_subtle"], state="normal")

            for c_idx, (x, w, col) in enumerate(self._col_layout):
                val_str = str(vals[c_idx]) if c_idx < len(vals) else ""
                anchor = col.get("anchor", "w")
                is_mono = col.get("mono", False)
                cell = slot["cells"][c_idx]

                if cell[0] == "pill":
                    p_fg, p_bg = get_status_pill_colors(pill_cat, t)
                    disp = self._truncate_text(val_str, w - 8, is_mono=False)
                    pill_w = min(w - 10, max(44, len(disp) * 6.0 + 16))
                    if anchor == "center":
                        px0 = x + (w - pill_w) / 2.0
                    elif anchor == "e":
                        px0 = x + w - pill_w - 6
                    else:
                        px0 = x + 6
                    c.coords(cell[1], px0, ym - 10, px0 + pill_w, ym + 10)
                    c.itemconfigure(cell[1], fill=p_bg, state="normal")
                    c.coords(cell[2], px0 + pill_w / 2.0, ym)
                    c.itemconfigure(cell[2], text=disp, fill=p_fg, state="normal")
                else:
                    disp = self._truncate_text(val_str, w, is_mono=is_mono)
                    if anchor == "center":
                        tx = x + w / 2.0
                    elif anchor == "e":
                        tx = x + w - 6
                    else:
                        tx = x + 6
                    fg_c = t["text_primary"] if (c_idx == 0 or col.get("primary")) else t["text_secondary"]
                    c.coords(cell[1], tx, ym)
                    c.itemconfigure(cell[1], text=disp, fill=fg_c, state="normal")

            slot["visible"] = True

        # Hide unused slots
        for slot_i in range(needed, len(self._slot_pool)):
            self._hide_slot(self._slot_pool[slot_i])

    def apply_theme(self, theme):
        self.t = theme
        self.configure(bg=theme["bg_surface"])
        self.hdr_canvas.configure(bg=theme["bg_surface"])
        self.hdr_sep.configure(bg=theme["border"])
        self.body_wrap.configure(bg=theme["bg_surface"])
        self.canvas.configure(bg=theme["bg_surface"])
        self.scrollbar.apply_theme(theme)
        self._last_sig = None
        self._draw_header()
        self._draw_visible_rows()
