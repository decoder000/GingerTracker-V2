"""
Ginger Tracker — Minimalist Analytics Dashboard

Pure Dark (#09090B) / Pure Light (#FFFFFF) dashboard with 4x supersampled PIL icons,
lazy-loaded navigation tabs (Overview, Projects, Cutoff, History), custom flat tables
with inline status pills, thin scrollbars, and zero legacy ttk.Treeview chrome.
"""

import os
import sys
import csv
import threading
import tkinter as tk
from tkinter import messagebox

from telemetry_store import (
    MasterTelemetryDatabase,
    ShiftSessionDatabase,
    get_current_ph_working_day,
    get_cutoff_metadata,
    normalize_role,
    PROJECT_ROOT,
)
from cutoff_engine import CutoffAnalyticsEngine, format_hms
from ui_theme import (
    enable_windows_dpi_awareness,
    apply_window_icon,
    get_fonts,
    get_theme,
    get_status_pill_colors,
    load_saved_theme_mode,
    save_theme_mode,
    FlatTable,
)
from display_adapter import get_monitor_metrics, clamp_to_work_area
from icon_factory import get_photo_icon, IconButton


class GingerDashboardWindow(tk.Toplevel):
    """Minimalist Tabbed Production Performance Dashboard with Lazy-Loaded Views."""

    PAGE_SIZE = 50

    TABS = (
        ("overview", "Overview", "overview"),
        ("projects", "Projects", "projects"),
        ("cutoff", "Cutoff", "cutoff"),
        ("history", "History", "history"),
    )

    def __init__(
        self,
        parent,
        master_db=None,
        shift_db=None,
        state_mgr=None,
        telemetry_core=None,
        theme_mode=None,
        on_theme_change=None,
    ):
        super().__init__(parent)
        self.withdraw()  # Stay hidden until fully populated (zero pop-in)
        self.parent = parent
        self.master_db = master_db or MasterTelemetryDatabase()
        self.shift_db = shift_db or ShiftSessionDatabase()
        self.state_mgr = state_mgr
        self.telemetry_core = telemetry_core
        self.engine = CutoffAnalyticsEngine(master_db=self.master_db, shift_db=self.shift_db)
        self.on_theme_change = on_theme_change

        self.fonts = get_fonts(self)
        self.theme_mode = theme_mode or load_saved_theme_mode()
        self.t = get_theme(self.theme_mode)
        self.display_metrics = get_monitor_metrics(parent or self)

        self.title("GingerTracker V2 — Dashboard")
        self.overrideredirect(False)
        apply_window_icon(self)
        self.configure(bg=self.t["bg_root"])

        wa_l, wa_t, wa_r, wa_b = self.display_metrics["work_area"]
        w_init = max(960, wa_r - wa_l)
        h_init = max(640, wa_b - wa_t)
        self.geometry(f"{w_init}x{h_init}+{wa_l}+{wa_t}")

        self.available_cutoffs = self.engine.get_available_cutoffs()
        cur_ph = get_current_ph_working_day()
        cur_cid, _, _, _ = get_cutoff_metadata(cur_ph)
        self.selected_cutoff_id = (
            cur_cid
            if any(c["id"] == cur_cid for c in self.available_cutoffs)
            else (self.available_cutoffs[0]["id"] if self.available_cutoffs else cur_cid)
        )

        self.search_var = tk.StringVar()
        self._search_after_id = None
        self.search_var.trace_add("write", lambda *args: self._on_history_filter_changed())
        self.role_filter = "All Roles"
        self.type_filter = "All"
        self.history_page = 1
        self._filtered_history_rows = []

        self.current_report = None
        self.active_tab = "overview"
        self._built_tabs = {}       # tab_id -> tk.Frame
        self._tab_buttons = {}      # tab_id -> IconButton
        self._tab_dirty = set()     # tabs needing refresh on next view
        self._prev_snapshot = {}
        self._last_header_date_text = None
        self._last_header_cid_text = None
        self.role_kpi_widgets = {}
        self._active_project_popups = {}
        self._is_syncing = False

        # Tab-specific widget refs (populated lazily)
        self.kpi_labels = {}
        self.kpi_card_refs = []
        self.tbl_projects = None
        self.tbl_days = None
        self.tbl_ledger = None
        self._type_pill_btns = {}
        self._role_pill_btns = {}

        self._build_shell()
        self._select_tab("overview")
        self.load_cutoff_data(self.selected_cutoff_id)

        # Single layout pass before first visible paint (zero pop-in)
        self.update_idletasks()
        self.bind("<Configure>", self._on_dashboard_configure)
        self.deiconify()
        try:
            self.state("zoomed")
        except Exception:
            pass

    def _on_dashboard_configure(self, _event=None):
        """Adapts scroll coalescing cadence when moved across monitors of different refresh rates."""
        new_m = get_monitor_metrics(self)
        if new_m["hmonitor"] and new_m["hmonitor"] != self.display_metrics.get("hmonitor"):
            self.display_metrics = new_m
            fms = new_m["frame_ms"]
            for tbl in (self.tbl_projects, self.tbl_days, self.tbl_ledger):
                if tbl is not None:
                    tbl.set_frame_ms(fms)

    def _build_shell(self):
        t = self.t
        ui = self.fonts["ui"]
        disp = self.fonts["display"]
        mono = self.fonts["mono"]

        self.main_container = tk.Frame(self, bg=t["bg_root"], padx=24, pady=18)
        self.main_container.pack(fill="both", expand=True)

        # ── Top Header Bar ──
        self.header_bar = tk.Frame(self.main_container, bg=t["bg_root"])
        self.header_bar.pack(fill="x", side="top", pady=(0, 14))

        self.h_left = tk.Frame(self.header_bar, bg=t["bg_root"])
        self.h_left.pack(side="left", fill="y")

        self._logo_photo = get_photo_icon("logo", size=22, fg=t["accent"], master=self)
        self.lbl_logo_icon = tk.Label(self.h_left, image=self._logo_photo, bg=t["bg_root"], bd=0)
        self.lbl_logo_icon.pack(side="left", padx=(0, 10))

        self.lbl_logo = tk.Label(
            self.h_left,
            text="GingerTracker V2",
            font=(disp, 13, "bold"),
            fg=t["text_primary"],
            bg=t["bg_root"],
        )
        self.lbl_logo.pack(side="left", padx=(0, 14))

        self.lbl_cutoff_badge = tk.Label(
            self.h_left,
            text="",
            font=(mono, 8),
            fg=t["text_secondary"],
            bg=t["bg_elevated"],
            padx=10,
            pady=4,
            width=28,
            anchor="center",
        )
        self.lbl_cutoff_badge.pack(side="left", padx=(0, 8))

        self.lbl_cycle = tk.Label(
            self.h_left,
            text="PHT · 22:00–21:59 BST",
            font=(ui, 8),
            fg=t["text_muted"],
            bg=t["bg_root"],
        )
        self.lbl_cycle.pack(side="left", padx=(2, 0))

        # Right controls
        self.h_right = tk.Frame(self.header_bar, bg=t["bg_root"])
        self.h_right.pack(side="right", fill="y")

        # Cutoff navigation
        self.cutoff_nav = tk.Frame(
            self.h_right,
            bg=t["bg_surface"],
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.cutoff_nav.pack(side="left", padx=(0, 10))

        self.btn_prev = IconButton(
            self.cutoff_nav,
            icon_name="chevron_left",
            command=self._prev_cutoff,
            icon_size=14,
            pad_x=6,
            pad_y=5,
            bg=t["bg_surface"],
            fg=t["text_secondary"],
            hover_bg=t["bg_elevated"],
            hover_fg=t["text_primary"],
        )
        self.btn_prev.pack(side="left")

        self.lbl_cutoff_sel = tk.Label(
            self.cutoff_nav,
            text=self.selected_cutoff_id,
            font=(mono, 8, "bold"),
            fg=t["text_primary"],
            bg=t["bg_surface"],
            padx=10,
            cursor="hand2",
        )
        self.lbl_cutoff_sel.pack(side="left")
        self.lbl_cutoff_sel.bind("<Button-1>", self._open_cutoff_menu)

        self.btn_next = IconButton(
            self.cutoff_nav,
            icon_name="chevron_right",
            command=self._next_cutoff,
            icon_size=14,
            pad_x=6,
            pad_y=5,
            bg=t["bg_surface"],
            fg=t["text_secondary"],
            hover_bg=t["bg_elevated"],
            hover_fg=t["text_primary"],
        )
        self.btn_next.pack(side="left")

        # Action buttons
        self.btn_export = IconButton(
            self.h_right,
            icon_name="export",
            text="Export",
            command=self._export_csv,
            icon_size=14,
            pad_x=10,
            pad_y=5,
            bg=t["btn_neutral_bg"],
            fg=t["text_primary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
            font=(ui, 8, "bold"),
        )
        self.btn_export.pack(side="left", padx=(0, 6))

        self.btn_sync = IconButton(
            self.h_right,
            icon_name="refresh",
            text="Sync",
            command=self._trigger_deep_sync,
            icon_size=14,
            pad_x=10,
            pad_y=5,
            bg=t["btn_primary_bg"],
            fg=t["btn_primary_fg"],
            hover_bg=t["btn_primary_hover"],
            hover_fg=t["btn_primary_fg"],
            font=(ui, 8, "bold"),
        )
        self.btn_sync.pack(side="left", padx=(0, 10))

        self.btn_theme = IconButton(
            self.h_right,
            icon_name=t["toggle_icon"],
            command=self._toggle_theme,
            icon_size=15,
            pad_x=6,
            pad_y=5,
            bg=t["btn_neutral_bg"],
            fg=t["text_secondary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
        )
        self.btn_theme.pack(side="left", padx=(2, 0))

        # ── Minimal Tab Navigation Bar ──
        self.tab_bar = tk.Frame(self.main_container, bg=t["bg_root"])
        self.tab_bar.pack(fill="x", pady=(0, 0))

        for tab_id, label, icon_name in self.TABS:
            btn = IconButton(
                self.tab_bar,
                icon_name=icon_name,
                text=label,
                command=lambda tid=tab_id: self._select_tab(tid),
                icon_size=15,
                pad_x=12,
                pad_y=7,
                bg=t["bg_root"],
                fg=t["text_muted"],
                hover_bg=t["bg_elevated"],
                hover_fg=t["text_primary"],
                font=(ui, 9),
            )
            btn.pack(side="left", padx=(0, 4))
            self._tab_buttons[tab_id] = btn

        self.tab_sep = tk.Frame(self.main_container, bg=t["border"], height=1)
        self.tab_sep.pack(fill="x", pady=(6, 16))

        # ── Tab Content Container (Lazy-Loaded) ──
        self.tab_host = tk.Frame(self.main_container, bg=t["bg_root"])
        self.tab_host.pack(fill="both", expand=True)

    def _open_cutoff_menu(self, event):
        if not self.available_cutoffs:
            return
        t = self.t
        menu = tk.Menu(
            self,
            tearoff=0,
            bg=t["bg_surface"],
            fg=t["text_primary"],
            activebackground=t["bg_elevated"],
            activeforeground=t["text_primary"],
            bd=0,
            font=(self.fonts["mono"], 8),
        )
        for c in self.available_cutoffs:
            cid = c["id"]
            lbl = f"{cid}  ·  {c['label']}"
            menu.add_command(label=lbl, command=lambda x=cid: self.load_cutoff_data(x))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _select_tab(self, tab_id):
        self.active_tab = tab_id
        t = self.t

        # Update tab button visual states
        for tid, btn in self._tab_buttons.items():
            if tid == tab_id:
                btn.set_colors(
                    bg=t["bg_elevated"],
                    fg=t["text_primary"],
                    hover_bg=t["bg_elevated"],
                    hover_fg=t["text_primary"],
                )
            else:
                btn.set_colors(
                    bg=t["bg_root"],
                    fg=t["text_muted"],
                    hover_bg=t["bg_surface"],
                    hover_fg=t["text_primary"],
                )

        # Hide currently packed tabs
        for frame in self._built_tabs.values():
            frame.pack_forget()

        # Lazy-build tab on first access
        if tab_id not in self._built_tabs:
            if tab_id == "overview":
                self._built_tabs[tab_id] = self._build_tab_overview(self.tab_host)
            elif tab_id == "projects":
                self._built_tabs[tab_id] = self._build_tab_projects(self.tab_host)
            elif tab_id == "cutoff":
                self._built_tabs[tab_id] = self._build_tab_cutoff(self.tab_host)
            elif tab_id == "history":
                self._built_tabs[tab_id] = self._build_tab_history(self.tab_host)
            self._tab_dirty.add(tab_id)

        self._built_tabs[tab_id].pack(fill="both", expand=True)

        if tab_id in self._tab_dirty and self.current_report is not None:
            self._tab_dirty.discard(tab_id)
            self._refresh_tab(tab_id)

    # ── TAB 1: OVERVIEW ──
    def _build_tab_overview(self, parent):
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]

        frame = tk.Frame(parent, bg=t["bg_root"])

        # 6 Hero KPI Cards (2 rows x 3 cols for generous breathing room)
        self.ov_cards_grid = tk.Frame(frame, bg=t["bg_root"])
        self.ov_cards_grid.pack(fill="x", pady=(0, 16))

        for col in range(3):
            self.ov_cards_grid.grid_columnconfigure(col, weight=1, uniform="ov_kpi")

        self.kpi_labels.clear()
        self.kpi_card_refs.clear()

        specs = [
            (0, 0, "maps", "SUBMISSIONS", "sky"),
            (0, 1, "phys", "ACTIVE WORK", "success"),
            (0, 2, "ginger", "LOG WORKTIME", "accent"),
            (1, 0, "shift", "SHIFT TIME", "warning"),
            (1, 1, "util", "UTILIZATION", "purple"),
            (1, 2, "speed", "AVERAGE PACE", "sky"),
        ]

        for r, c, key, title, accent_key in specs:
            card = tk.Frame(
                self.ov_cards_grid,
                bg=t["bg_surface"],
                padx=18,
                pady=16,
                highlightthickness=1,
                highlightbackground=t["border"],
            )
            pad_l = 0 if c == 0 else 7
            pad_r = 0 if c == 2 else 7
            pad_t = 0 if r == 0 else 12
            card.grid(row=r, column=c, sticky="nsew", padx=(pad_l, pad_r), pady=(pad_t, 0))

            hdr = tk.Frame(card, bg=t["bg_surface"])
            hdr.pack(fill="x")
            lbl_t = tk.Label(hdr, text=title, font=(ui, 7, "bold"), fg=t["text_muted"], bg=t["bg_surface"])
            lbl_t.pack(side="left")

            dot_photo = get_photo_icon("dot", size=8, fg=t[accent_key], master=self)
            lbl_dot = tk.Label(hdr, image=dot_photo, bg=t["bg_surface"], bd=0)
            lbl_dot.image = dot_photo
            lbl_dot.pack(side="right")

            lbl_val = tk.Label(card, text="—", font=(mono, 20, "bold"), fg=t["text_primary"], bg=t["bg_surface"])
            lbl_val.pack(anchor="w", pady=(8, 4))

            lbl_sub = tk.Label(card, text="—", font=(ui, 8), fg=t["text_muted"], bg=t["bg_surface"], anchor="w")
            lbl_sub.pack(fill="x")

            self.kpi_labels[f"{key}_val"] = lbl_val
            self.kpi_labels[f"{key}_sub"] = lbl_sub
            self.kpi_card_refs.append((card, hdr, lbl_t, lbl_dot, accent_key, lbl_val, lbl_sub))

        # Status Distribution Bar Card
        self.ov_dist_card = tk.Frame(
            frame,
            bg=t["bg_surface"],
            padx=18,
            pady=14,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.ov_dist_card.pack(fill="x", pady=(0, 16))

        self.ov_dist_hdr = tk.Frame(self.ov_dist_card, bg=t["bg_surface"])
        self.ov_dist_hdr.pack(fill="x", pady=(0, 10))
        self.lbl_dist_title = tk.Label(
            self.ov_dist_hdr, text="STATUS BREAKDOWN", font=(ui, 7, "bold"), fg=t["text_muted"], bg=t["bg_surface"]
        )
        self.lbl_dist_title.pack(side="left")

        self.ov_dist_pills = tk.Frame(self.ov_dist_hdr, bg=t["bg_surface"])
        self.ov_dist_pills.pack(side="right")

        self._dist_pill_labels = {}
        for cat in ("New", "Pushback", "Reviewed", "Reported"):
            fg_c, bg_c = get_status_pill_colors(cat, t)
            lbl = tk.Label(
                self.ov_dist_pills, text=f"{cat} 0", font=(mono, 7, "bold"), fg=fg_c, bg=bg_c, padx=8, pady=2
            )
            lbl.pack(side="left", padx=(6, 0))
            self._dist_pill_labels[cat] = lbl

        self.dist_bar_canvas = tk.Canvas(
            self.ov_dist_card, height=8, bg=t["bg_elevated"], highlightthickness=0, bd=0
        )
        self.dist_bar_canvas.pack(fill="x")
        self.dist_bar_canvas.bind("<Configure>", lambda _e: self._redraw_dist_bar())

        # Role Benchmarks Section
        self.ov_roles_wrap = tk.Frame(frame, bg=t["bg_root"])
        self.ov_roles_wrap.pack(fill="x")
        self.lbl_roles_hdr = tk.Label(
            self.ov_roles_wrap, text="ROLE BENCHMARKS", font=(ui, 7, "bold"), fg=t["text_muted"], bg=t["bg_root"]
        )
        self.lbl_roles_hdr.pack(anchor="w", pady=(0, 8))

        self.f_roles = tk.Frame(self.ov_roles_wrap, bg=t["bg_root"])
        self.f_roles.pack(fill="x")

        return frame

    def _redraw_dist_bar(self):
        if not hasattr(self, "dist_bar_canvas") or not self.current_report:
            return
        c = self.dist_bar_canvas
        c.delete("all")
        w = c.winfo_width()
        if w <= 4:
            return
        k = self.current_report["primary_kpis"]
        counts = [
            ("New", k.get("new_count", 0), self.t["sky"]),
            ("Pushback", k.get("pushback_count", 0), self.t["warning"]),
            ("Reviewed", k.get("reviewed_count", 0), self.t["purple"]),
            ("Reported", k.get("reported_count", 0), self.t["success"]),
        ]
        tot = sum(x[1] for x in counts)
        if tot <= 0:
            return
        x = 0.0
        for _, cnt, col in counts:
            if cnt <= 0:
                continue
            seg_w = (cnt / tot) * w
            c.create_rectangle(x, 0, x + seg_w, 8, fill=col, outline="")
            x += seg_w

    # ── TAB 2: PROJECTS (LAZY) ──
    def _build_tab_projects(self, parent):
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        frame = tk.Frame(parent, bg=t["bg_root"])

        self.prj_card = tk.Frame(
            frame,
            bg=t["bg_surface"],
            padx=6,
            pady=6,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.prj_card.pack(fill="both", expand=True)

        self.prj_top = tk.Frame(self.prj_card, bg=t["bg_surface"], padx=10, pady=8)
        self.prj_top.pack(fill="x")
        self.lbl_prj_hdr = tk.Label(
            self.prj_top, text="PROJECTS", font=(ui, 8, "bold"), fg=t["text_primary"], bg=t["bg_surface"]
        )
        self.lbl_prj_hdr.pack(side="left")
        self.lbl_prj_count = tk.Label(
            self.prj_top, text="0", font=(mono, 7, "bold"), fg=t["text_secondary"], bg=t["bg_elevated"], padx=8, pady=2
        )
        self.lbl_prj_count.pack(side="right")

        cols = [
            {"key": "proj", "label": "Project", "weight": 2, "min_w": 90, "anchor": "w", "bold": True, "primary": True},
            {"key": "maps", "label": "Maps", "weight": 1, "min_w": 55, "anchor": "center", "mono": True, "bold": True},
            {"key": "new", "label": "New", "weight": 1, "min_w": 48, "anchor": "center", "mono": True},
            {"key": "push", "label": "Push", "weight": 1, "min_w": 48, "anchor": "center", "mono": True},
            {"key": "rev", "label": "Rev", "weight": 1, "min_w": 48, "anchor": "center", "mono": True},
            {"key": "rep", "label": "Rep", "weight": 1, "min_w": 48, "anchor": "center", "mono": True},
            {"key": "share", "label": "Share", "weight": 1, "min_w": 60, "anchor": "center", "mono": True},
            {"key": "worktime", "label": "Worktime", "weight": 2, "min_w": 85, "anchor": "center", "mono": True},
            {"key": "speed", "label": "Pace", "weight": 1, "min_w": 70, "anchor": "center", "mono": True},
            {"key": "feats", "label": "Features", "weight": 2, "min_w": 80, "anchor": "center", "mono": True},
        ]
        self.tbl_projects = FlatTable(
            self.prj_card,
            columns=cols,
            theme=t,
            fonts=self.fonts,
            on_row_click=self._open_project_ledger_popup,
            empty_text="No projects in this cutoff",
            frame_ms=self.display_metrics["frame_ms"],
        )
        self.tbl_projects.pack(fill="both", expand=True)
        return frame

    # ── TAB 3: CUTOFF TIMELINE (LAZY) ──
    def _build_tab_cutoff(self, parent):
        t = self.t
        ui = self.fonts["ui"]
        frame = tk.Frame(parent, bg=t["bg_root"])

        self.cut_card = tk.Frame(
            frame,
            bg=t["bg_surface"],
            padx=6,
            pady=6,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.cut_card.pack(fill="both", expand=True)

        self.cut_top = tk.Frame(self.cut_card, bg=t["bg_surface"], padx=10, pady=8)
        self.cut_top.pack(fill="x")
        self.lbl_cut_hdr = tk.Label(
            self.cut_top, text="DAILY TIMELINE (PHT)", font=(ui, 8, "bold"), fg=t["text_primary"], bg=t["bg_surface"]
        )
        self.lbl_cut_hdr.pack(side="left")

        cols = [
            {"key": "date", "label": "PHT Date", "weight": 2, "min_w": 90, "anchor": "w", "mono": True, "primary": True},
            {"key": "window", "label": "BD Window", "weight": 4, "min_w": 220, "anchor": "w"},
            {"key": "maps", "label": "Maps", "weight": 1, "min_w": 50, "anchor": "center", "mono": True, "bold": True},
            {"key": "unique", "label": "Unique", "weight": 1, "min_w": 55, "anchor": "center", "mono": True},
            {"key": "push", "label": "Push", "weight": 1, "min_w": 50, "anchor": "center", "mono": True},
            {"key": "active", "label": "Active", "weight": 2, "min_w": 80, "anchor": "center", "mono": True},
            {"key": "ginger", "label": "Log", "weight": 2, "min_w": 80, "anchor": "center", "mono": True},
            {"key": "shift", "label": "Shift", "weight": 2, "min_w": 80, "anchor": "center", "mono": True},
            {"key": "util", "label": "Util", "weight": 1, "min_w": 60, "anchor": "center", "mono": True},
            {"key": "speed", "label": "Pace", "weight": 1, "min_w": 65, "anchor": "center", "mono": True},
        ]
        self.tbl_days = FlatTable(
            self.cut_card,
            columns=cols,
            theme=t,
            fonts=self.fonts,
            empty_text="No daily records in this cutoff",
            frame_ms=self.display_metrics["frame_ms"],
        )
        self.tbl_days.pack(fill="both", expand=True)
        return frame

    # ── TAB 4: HISTORY / AUDIT LEDGER (LAZY) ──
    def _build_tab_history(self, parent):
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        frame = tk.Frame(parent, bg=t["bg_root"])

        self.hist_card = tk.Frame(
            frame,
            bg=t["bg_surface"],
            padx=6,
            pady=6,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.hist_card.pack(fill="both", expand=True)

        # Clean flat filter toolbar
        self.hist_bar = tk.Frame(self.hist_card, bg=t["bg_surface"], padx=10, pady=8)
        self.hist_bar.pack(fill="x")

        # Search box
        self.search_box = tk.Frame(
            self.hist_bar,
            bg=t["input_bg"],
            padx=8,
            pady=4,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.search_box.pack(side="left", padx=(0, 12))

        self._search_photo = get_photo_icon("search", size=13, fg=t["text_muted"], master=self)
        self.lbl_search_icon = tk.Label(self.search_box, image=self._search_photo, bg=t["input_bg"], bd=0)
        self.lbl_search_icon.pack(side="left", padx=(0, 6))

        self.ent_search = tk.Entry(
            self.search_box,
            textvariable=self.search_var,
            font=(ui, 8),
            bg=t["input_bg"],
            fg=t["input_fg"],
            insertbackground=t["accent"],
            relief="flat",
            width=24,
        )
        self.ent_search.pack(side="left")

        # Status filter pills
        self.type_pills_frame = tk.Frame(self.hist_bar, bg=t["bg_surface"])
        self.type_pills_frame.pack(side="left")
        self._type_pill_btns.clear()
        for t_opt in ("All", "New", "Pushback", "Reviewed", "Reported"):
            lbl = tk.Label(
                self.type_pills_frame,
                text=t_opt,
                font=(ui, 8),
                fg=t["text_primary"] if self.type_filter == t_opt else t["text_muted"],
                bg=t["bg_elevated"] if self.type_filter == t_opt else t["bg_surface"],
                padx=9,
                pady=3,
                cursor="hand2",
            )
            lbl.pack(side="left", padx=2)
            lbl.bind("<Button-1>", lambda _e, v=t_opt: self._set_type_filter(v))
            self._type_pill_btns[t_opt] = lbl

        # Role filter pills container (dynamic)
        self.role_pills_frame = tk.Frame(self.hist_bar, bg=t["bg_surface"])
        self.role_pills_frame.pack(side="left", padx=(14, 0))

        self.lbl_ledger_count = tk.Label(
            self.hist_bar,
            text="0 rows",
            font=(mono, 8),
            fg=t["text_muted"],
            bg=t["bg_surface"],
        )
        self.lbl_ledger_count.pack(side="right")

        cols = [
            {"key": "ts", "label": "Timestamp", "weight": 2, "min_w": 132, "anchor": "w", "mono": True},
            {"key": "user", "label": "User", "weight": 1, "min_w": 74, "anchor": "center", "mono": True},
            {"key": "role", "label": "Role", "weight": 1, "min_w": 70, "anchor": "center"},
            {"key": "proj", "label": "Project", "weight": 1, "min_w": 58, "anchor": "center", "mono": True},
            {"key": "task", "label": "Task", "weight": 3, "min_w": 170, "anchor": "w", "primary": True},
            {"key": "status", "label": "Status", "weight": 2, "min_w": 120, "anchor": "w", "pill": True},
            {"key": "eval", "label": "Evaluator", "weight": 2, "min_w": 100, "anchor": "w"},
            {"key": "worktime", "label": "Worktime", "weight": 1, "min_w": 72, "anchor": "center", "mono": True},
            {"key": "feats", "label": "Features", "weight": 1, "min_w": 78, "anchor": "center", "mono": True},
        ]
        self.tbl_ledger = FlatTable(
            self.hist_card,
            columns=cols,
            theme=t,
            fonts=self.fonts,
            empty_text="No matching submissions",
            frame_ms=self.display_metrics["frame_ms"],
        )
        self.tbl_ledger.pack(fill="both", expand=True)

        # Minimal 50-row pagination bar pinned at the bottom of History view
        self.hist_pag_sep = tk.Frame(self.hist_card, bg=t["border"], height=1)
        self.hist_pag_sep.pack(fill="x", side="bottom")

        self.hist_pag_bar = tk.Frame(self.hist_card, bg=t["bg_surface"], padx=12, pady=8)
        self.hist_pag_bar.pack(fill="x", side="bottom")

        self.btn_page_prev = IconButton(
            self.hist_pag_bar,
            icon_name="chevron_left",
            text="Prev",
            command=self._prev_history_page,
            icon_size=13,
            pad_x=9,
            pad_y=4,
            bg=t["btn_neutral_bg"],
            fg=t["text_primary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
            font=(ui, 8, "bold"),
        )
        self.btn_page_prev.pack(side="left")

        self.lbl_page_info = tk.Label(
            self.hist_pag_bar,
            text="Page 1 of 1 · Showing 0 of 0",
            font=(mono, 8),
            fg=t["text_secondary"],
            bg=t["bg_surface"],
        )
        self.lbl_page_info.pack(side="left", expand=True)

        self.btn_page_next = IconButton(
            self.hist_pag_bar,
            icon_name="chevron_right",
            text="Next",
            command=self._next_history_page,
            icon_size=13,
            pad_x=9,
            pad_y=4,
            bg=t["btn_neutral_bg"],
            fg=t["text_primary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
            font=(ui, 8, "bold"),
        )
        self.btn_page_next.pack(side="right")

        return frame

    def _set_type_filter(self, val):
        self.type_filter = val
        self.history_page = 1
        t = self.t
        for opt, lbl in self._type_pill_btns.items():
            active = opt == val
            lbl.config(
                fg=t["text_primary"] if active else t["text_muted"],
                bg=t["bg_elevated"] if active else t["bg_surface"],
            )
        self._filter_ledger_table(reset_scroll=True)

    def _set_role_filter(self, val):
        self.role_filter = val
        self.history_page = 1
        t = self.t
        for opt, lbl in self._role_pill_btns.items():
            active = opt == val
            lbl.config(
                fg=t["text_primary"] if active else t["text_muted"],
                bg=t["bg_elevated"] if active else t["bg_surface"],
            )
        self._filter_ledger_table(reset_scroll=True)

    def _sync_role_pills(self, discovered_roles):
        if "history" not in self._built_tabs:
            return
        t = self.t
        ui = self.fonts["ui"]
        opts = ["All Roles"] + sorted(discovered_roles)
        if list(self._role_pill_btns.keys()) == opts:
            return
        for w in self.role_pills_frame.winfo_children():
            w.destroy()
        self._role_pill_btns.clear()
        if self.role_filter not in opts:
            self.role_filter = "All Roles"
        for opt in opts:
            active = opt == self.role_filter
            lbl = tk.Label(
                self.role_pills_frame,
                text="All" if opt == "All Roles" else opt,
                font=(ui, 8),
                fg=t["text_primary"] if active else t["text_muted"],
                bg=t["bg_elevated"] if active else t["bg_surface"],
                padx=8,
                pady=3,
                cursor="hand2",
            )
            lbl.pack(side="left", padx=2)
            lbl.bind("<Button-1>", lambda _e, v=opt: self._set_role_filter(v))
            self._role_pill_btns[opt] = lbl

    def _on_history_filter_changed(self):
        """Debounces search typing by 120ms so fast keystrokes never lag the UI."""
        self.history_page = 1
        if self.active_tab == "history" and "history" in self._built_tabs:
            if self._search_after_id is not None:
                try:
                    self.after_cancel(self._search_after_id)
                except Exception:
                    pass
            self._search_after_id = self.after(120, self._flush_history_search)
        else:
            self._tab_dirty.add("history")

    def _flush_history_search(self):
        self._search_after_id = None
        self._filter_ledger_table(reset_scroll=True)

    def _render_role_kpi_cards(self, role_kpis):
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        roles = list(role_kpis.keys()) or ["Checker", "Labeler"]

        if list(self.role_kpi_widgets.keys()) != roles:
            for w in self.f_roles.winfo_children():
                w.destroy()
            self.role_kpi_widgets.clear()

            for col, r_name in enumerate(roles):
                self.f_roles.grid_columnconfigure(col, weight=1, uniform="role_kpi")
                if r_name == "Checker":
                    color = t["sky"]
                elif r_name == "Labeler":
                    color = t["success"]
                elif r_name == "Filterer":
                    color = t["warning"]
                elif r_name in ("Reviewer", "Judger"):
                    color = t["purple"]
                else:
                    color = t["text_secondary"]

                card = tk.Frame(
                    self.f_roles,
                    bg=t["bg_surface"],
                    padx=16,
                    pady=12,
                    highlightthickness=1,
                    highlightbackground=t["border"],
                )
                pad_l = 0 if col == 0 else 6
                pad_r = 0 if col == len(roles) - 1 else 6
                card.grid(row=0, column=col, sticky="nsew", padx=(pad_l, pad_r))

                lbl_title = tk.Label(card, text=r_name.upper(), font=(ui, 7, "bold"), fg=color, bg=t["bg_surface"])
                lbl_title.pack(anchor="w")

                lbl_val = tk.Label(card, text="—", font=(mono, 14, "bold"), fg=t["text_primary"], bg=t["bg_surface"])
                lbl_val.pack(anchor="w", pady=(4, 2))

                lbl_sub = tk.Label(card, text="—", font=(ui, 8), fg=t["text_muted"], bg=t["bg_surface"])
                lbl_sub.pack(anchor="w")

                self.role_kpi_widgets[r_name] = {"val": lbl_val, "sub": lbl_sub, "last": None}

        for r_name in roles:
            r_dat = role_kpis.get(r_name, {})
            if r_name == "Checker":
                sub_txt = f"{r_dat.get('avg_speed_min', 0.0):.2f}m  ·  {r_dat.get('pushback_count', 0)} push ({r_dat.get('pushback_rate_pct', 0.0):.1f}%)"
            elif r_name == "Labeler":
                sub_txt = f"{r_dat.get('avg_speed_min', 0.0):.2f}m  ·  {r_dat.get('pushback_count', 0)} fix ({r_dat.get('pushback_rate_pct', 0.0):.1f}%)"
            else:
                sub_txt = f"{r_dat.get('avg_speed_min', 0.0):.2f}m  ·  {r_dat.get('maps_submitted', 0)} maps"

            val_txt = f"{r_dat.get('maps_submitted', 0)} maps"
            w = self.role_kpi_widgets.get(r_name)
            if w and w["last"] != (val_txt, sub_txt):
                w["last"] = (val_txt, sub_txt)
                w["val"].config(text=val_txt)
                w["sub"].config(text=sub_txt)

    def _set_kpi_if_changed(self, key, val_txt, sub_txt):
        if self._prev_snapshot.get(key) != (val_txt, sub_txt):
            self._prev_snapshot[key] = (val_txt, sub_txt)
            self.kpi_labels[f"{key}_val"].config(text=val_txt)
            self.kpi_labels[f"{key}_sub"].config(text=sub_txt)

    def load_cutoff_data(self, cutoff_id):
        if cutoff_id != self.selected_cutoff_id:
            self.history_page = 1
        self.selected_cutoff_id = cutoff_id
        available_cutoffs = self.engine.get_available_cutoffs()
        rep = self.engine.get_cutoff_report(cutoff_id, excluded_ranges=None, reset_checkpoint=None)
        self.apply_report_snapshot(rep, available_cutoffs)

    def apply_report_snapshot(self, rep, available_cutoffs=None):
        """Applies a pre-aggregated cutoff report snapshot on the Tk main thread (zero I/O)."""
        if not rep:
            return
        if available_cutoffs is not None:
            self.available_cutoffs = available_cutoffs

        self.current_report = rep
        info = rep["cutoff_info"]
        cid = info["id"]
        lbl = info["label"]

        # Only touch header date labels if the string actually changed (zero blipping)
        if self._last_header_cid_text != cid:
            self._last_header_cid_text = cid
            self.lbl_cutoff_sel.config(text=cid)
        if self._last_header_date_text != lbl:
            self._last_header_date_text = lbl
            self.lbl_cutoff_badge.config(text=lbl)

        # Mark inactive built tabs dirty; refresh only active tab immediately
        for tid in self._built_tabs:
            if tid != self.active_tab:
                self._tab_dirty.add(tid)
        self._refresh_tab(self.active_tab)

    def _refresh_tab(self, tab_id):
        if not self.current_report:
            return
        rep = self.current_report

        if tab_id == "overview" and "overview" in self._built_tabs:
            k = rep["primary_kpis"]
            self._set_kpi_if_changed(
                "maps",
                str(k["total_submissions"]),
                f"{k['unique_tasks']} unique  ·  {k['pushback_count']} push ({k['pushback_rate_pct']:.1f}%)",
            )
            self._set_kpi_if_changed("phys", k["active_working_hms"], "Active input on Ginger")
            self._set_kpi_if_changed("ginger", k["ginger_worktime_hms"], f"{k['ginger_worktime_seconds']}s logged")
            self._set_kpi_if_changed("shift", k["shift_hms"], "Accumulated shift")
            self._set_kpi_if_changed(
                "util",
                f"{k['utilization_physical_pct']:.1f}%",
                f"Log {k['utilization_ginger_pct']:.1f}%  ·  Ratio {k['utilization_ratio_pct']:.1f}%",
            )
            rate_ph = 60.0 / k["avg_speed_minutes"] if k["avg_speed_minutes"] > 0 else 0.0
            self._set_kpi_if_changed("speed", f"{k['avg_speed_minutes']:.2f}m", f"~{rate_ph:.1f} maps/hr")

            dist_snap = (k.get("new_count", 0), k.get("pushback_count", 0), k.get("reviewed_count", 0), k.get("reported_count", 0))
            if self._prev_snapshot.get("dist") != dist_snap:
                self._prev_snapshot["dist"] = dist_snap
                self._dist_pill_labels["New"].config(text=f"New {dist_snap[0]}")
                self._dist_pill_labels["Pushback"].config(text=f"Pushback {dist_snap[1]}")
                self._dist_pill_labels["Reviewed"].config(text=f"Reviewed {dist_snap[2]}")
                self._dist_pill_labels["Reported"].config(text=f"Reported {dist_snap[3]}")
                self._redraw_dist_bar()

            self._render_role_kpi_cards(rep["role_kpis"])

        elif tab_id == "projects" and self.tbl_projects is not None:
            prjs = rep["project_performance"]
            self.lbl_prj_count.config(text=f"{len(prjs)}")
            rows = []
            for p in prjs:
                rows.append({
                    "values": [
                        f"Project {p['project_id']}",
                        p["maps_submitted"],
                        p.get("new_maps", 0),
                        p.get("pushback_maps", 0),
                        p.get("reviewed_maps", 0),
                        p.get("reported_maps", 0),
                        f"{p['share_pct']:.1f}%",
                        p["ginger_worktime_hms"],
                        f"{p['avg_speed_min']:.2f}m",
                        f"{p['features_total']} (+{p['features_added']}/-{p['features_deleted']})",
                    ],
                    "meta": str(p["project_id"]),
                })
            self.tbl_projects.set_rows(rows)

        elif tab_id == "cutoff" and self.tbl_days is not None:
            rows = []
            for d in rep["per_day_timeline"]:
                rows.append({
                    "values": [
                        d["ph_date"],
                        d["bd_window"],
                        d["maps_submitted"],
                        d["unique_tasks"],
                        d["pushback_count"],
                        d["active_working_hms"],
                        d["ginger_worktime_hms"],
                        d["shift_hms"],
                        f"{d['utilization_pct']:.1f}%",
                        f"{d['avg_speed_min']:.2f}m",
                    ]
                })
            self.tbl_days.set_rows(rows)

        elif tab_id == "history" and self.tbl_ledger is not None:
            self._sync_role_pills(rep.get("discovered_roles", ["Checker", "Labeler"]))
            self._filter_ledger_table()

    def _filter_ledger_table(self, reset_scroll=False):
        if not self.current_report or self.tbl_ledger is None:
            return
        query = self.search_var.get().strip().lower()
        role_f = self.role_filter
        type_f = self.type_filter

        rows = []
        for s in self.current_report["submissions_ledger"]:
            r_norm = normalize_role(s.get("role", "Checker"))
            if role_f != "All Roles" and r_norm != role_f:
                continue

            is_push = s.get("is_pushback", False)
            cat = s.get("task_category") or ("Pushback" if is_push else "New")
            if type_f != "All" and cat != type_f:
                continue

            t_name = str(s.get("task_name", ""))
            t_id = str(s.get("task_id", ""))
            if (not t_name or t_name == "-") and t_id and t_id != "0":
                t_name = f"Task #{t_id[-8:]}" if len(t_id) >= 8 else f"Task #{t_id}"
            u_id = str(s.get("user_id", ""))
            p_id = str(s.get("project_id", ""))
            eval_str = s.get("qc_evaluator") or s.get("reviewer_name") or s.get("former_checker_name") or "-"

            if query:
                if (
                    query not in t_name.lower()
                    and query not in t_id
                    and query not in u_id
                    and query not in p_id
                    and query not in eval_str.lower()
                ):
                    continue

            rows.append({
                "values": [
                    s.get("timestamp", "")[:19],
                    u_id,
                    r_norm,
                    p_id,
                    t_name,
                    s.get("pushback_badge", "New Map"),
                    eval_str,
                    format_hms(s.get("worktime_seconds", 0)),
                    f"+{s.get('features_added', 0)} / -{s.get('features_deleted', 0)}",
                ],
                "pill_cat": cat,
            })

        self._filtered_history_rows = rows
        self._render_history_page(reset_scroll=reset_scroll)

    def _render_history_page(self, reset_scroll=False):
        if self.tbl_ledger is None:
            return
        total = len(self._filtered_history_rows)
        ps = self.PAGE_SIZE
        total_pages = max(1, (total + ps - 1) // ps)
        if self.history_page > total_pages:
            self.history_page = total_pages
        if self.history_page < 1:
            self.history_page = 1

        start_i = (self.history_page - 1) * ps
        end_i = min(total, start_i + ps)
        page_rows = self._filtered_history_rows[start_i:end_i]

        self.tbl_ledger.set_rows(page_rows)
        if reset_scroll:
            self.tbl_ledger.scroll_to_top()

        self.lbl_ledger_count.config(text=f"{total} rows")
        if total == 0:
            info_txt = "Page 1 of 1 · Showing 0 of 0"
        else:
            info_txt = f"Page {self.history_page} of {total_pages} · Showing {start_i + 1}–{end_i} of {total}"
        self.lbl_page_info.config(text=info_txt)

        t = self.t
        is_first = self.history_page <= 1
        is_last = self.history_page >= total_pages
        self.btn_page_prev.set_disabled(is_first)
        self.btn_page_prev.set_colors(
            bg=t["btn_neutral_bg"],
            fg=t["text_muted"] if is_first else t["text_primary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
        )
        self.btn_page_next.set_disabled(is_last)
        self.btn_page_next.set_colors(
            bg=t["btn_neutral_bg"],
            fg=t["text_muted"] if is_last else t["text_primary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
        )

    def _prev_history_page(self):
        if self.history_page > 1:
            self.history_page -= 1
            self._render_history_page(reset_scroll=True)

    def _next_history_page(self):
        total = len(self._filtered_history_rows)
        total_pages = max(1, (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        if self.history_page < total_pages:
            self.history_page += 1
            self._render_history_page(reset_scroll=True)

    def _toggle_theme(self):
        new_mode = "light" if self.theme_mode == "dark" else "dark"
        save_theme_mode(new_mode)
        self.apply_theme(new_mode)
        if self.on_theme_change:
            try:
                self.on_theme_change(new_mode)
            except Exception:
                pass

    def apply_theme(self, mode):
        """Dynamically switches Pure Dark / Pure Light across shell and all built tabs."""
        self.theme_mode = mode
        self.t = get_theme(mode)
        t = self.t
        self._prev_snapshot.clear()

        self.configure(bg=t["bg_root"])
        self.main_container.config(bg=t["bg_root"])
        self.header_bar.config(bg=t["bg_root"])
        self.h_left.config(bg=t["bg_root"])
        self.h_right.config(bg=t["bg_root"])

        self._logo_photo = get_photo_icon("logo", size=22, fg=t["accent"], master=self)
        self.lbl_logo_icon.config(image=self._logo_photo, bg=t["bg_root"])
        self.lbl_logo.config(fg=t["text_primary"], bg=t["bg_root"])
        self.lbl_cutoff_badge.config(fg=t["text_secondary"], bg=t["bg_elevated"])
        self.lbl_cycle.config(fg=t["text_muted"], bg=t["bg_root"])

        self.cutoff_nav.config(bg=t["bg_surface"], highlightbackground=t["border"])
        self.lbl_cutoff_sel.config(fg=t["text_primary"], bg=t["bg_surface"])
        self.btn_prev.set_colors(bg=t["bg_surface"], fg=t["text_secondary"], hover_bg=t["bg_elevated"], hover_fg=t["text_primary"])
        self.btn_next.set_colors(bg=t["bg_surface"], fg=t["text_secondary"], hover_bg=t["bg_elevated"], hover_fg=t["text_primary"])

        self.btn_export.set_colors(bg=t["btn_neutral_bg"], fg=t["text_primary"], hover_bg=t["btn_neutral_hover"], hover_fg=t["text_primary"])
        self.btn_sync.set_colors(bg=t["btn_primary_bg"], fg=t["btn_primary_fg"], hover_bg=t["btn_primary_hover"], hover_fg=t["btn_primary_fg"])
        self.btn_theme.set_icon(t["toggle_icon"])
        self.btn_theme.set_colors(bg=t["btn_neutral_bg"], fg=t["text_secondary"], hover_bg=t["btn_neutral_hover"], hover_fg=t["text_primary"])

        self.tab_bar.config(bg=t["bg_root"])
        self.tab_sep.config(bg=t["border"])
        self.tab_host.config(bg=t["bg_root"])

        for tid, btn in self._tab_buttons.items():
            if tid == self.active_tab:
                btn.set_colors(bg=t["bg_elevated"], fg=t["text_primary"], hover_bg=t["bg_elevated"], hover_fg=t["text_primary"])
            else:
                btn.set_colors(bg=t["bg_root"], fg=t["text_muted"], hover_bg=t["bg_surface"], hover_fg=t["text_primary"])

        # Re-theme built tabs
        if "overview" in self._built_tabs:
            self._built_tabs["overview"].config(bg=t["bg_root"])
            self.ov_cards_grid.config(bg=t["bg_root"])
            for card, hdr, lbl_t, lbl_dot, accent_key, lbl_val, lbl_sub in self.kpi_card_refs:
                card.config(bg=t["bg_surface"], highlightbackground=t["border"])
                hdr.config(bg=t["bg_surface"])
                lbl_t.config(fg=t["text_muted"], bg=t["bg_surface"])
                dot_photo = get_photo_icon("dot", size=8, fg=t[accent_key], master=self)
                lbl_dot.config(image=dot_photo, bg=t["bg_surface"])
                lbl_dot.image = dot_photo
                lbl_val.config(fg=t["text_primary"], bg=t["bg_surface"])
                lbl_sub.config(fg=t["text_muted"], bg=t["bg_surface"])

            self.ov_dist_card.config(bg=t["bg_surface"], highlightbackground=t["border"])
            self.ov_dist_hdr.config(bg=t["bg_surface"])
            self.lbl_dist_title.config(fg=t["text_muted"], bg=t["bg_surface"])
            self.ov_dist_pills.config(bg=t["bg_surface"])
            for cat, lbl in self._dist_pill_labels.items():
                fg_c, bg_c = get_status_pill_colors(cat, t)
                lbl.config(fg=fg_c, bg=bg_c)
            self.dist_bar_canvas.config(bg=t["bg_elevated"])
            self._redraw_dist_bar()

            self.ov_roles_wrap.config(bg=t["bg_root"])
            self.lbl_roles_hdr.config(fg=t["text_muted"], bg=t["bg_root"])
            self.f_roles.config(bg=t["bg_root"])
            for w in self.f_roles.winfo_children():
                w.destroy()
            self.role_kpi_widgets.clear()

        if "projects" in self._built_tabs:
            self._built_tabs["projects"].config(bg=t["bg_root"])
            self.prj_card.config(bg=t["bg_surface"], highlightbackground=t["border"])
            self.prj_top.config(bg=t["bg_surface"])
            self.lbl_prj_hdr.config(fg=t["text_primary"], bg=t["bg_surface"])
            self.lbl_prj_count.config(fg=t["text_secondary"], bg=t["bg_elevated"])
            self.tbl_projects.apply_theme(t)

        if "cutoff" in self._built_tabs:
            self._built_tabs["cutoff"].config(bg=t["bg_root"])
            self.cut_card.config(bg=t["bg_surface"], highlightbackground=t["border"])
            self.cut_top.config(bg=t["bg_surface"])
            self.lbl_cut_hdr.config(fg=t["text_primary"], bg=t["bg_surface"])
            self.tbl_days.apply_theme(t)

        if "history" in self._built_tabs:
            self._built_tabs["history"].config(bg=t["bg_root"])
            self.hist_card.config(bg=t["bg_surface"], highlightbackground=t["border"])
            self.hist_bar.config(bg=t["bg_surface"])
            self.search_box.config(bg=t["input_bg"], highlightbackground=t["border"])
            self._search_photo = get_photo_icon("search", size=13, fg=t["text_muted"], master=self)
            self.lbl_search_icon.config(image=self._search_photo, bg=t["input_bg"])
            self.ent_search.config(bg=t["input_bg"], fg=t["input_fg"], insertbackground=t["accent"])
            self.type_pills_frame.config(bg=t["bg_surface"])
            for opt, lbl in self._type_pill_btns.items():
                active = opt == self.type_filter
                lbl.config(fg=t["text_primary"] if active else t["text_muted"], bg=t["bg_elevated"] if active else t["bg_surface"])
            self.role_pills_frame.config(bg=t["bg_surface"])
            for opt, lbl in self._role_pill_btns.items():
                active = opt == self.role_filter
                lbl.config(fg=t["text_primary"] if active else t["text_muted"], bg=t["bg_elevated"] if active else t["bg_surface"])
            self.lbl_ledger_count.config(fg=t["text_muted"], bg=t["bg_surface"])
            self.tbl_ledger.apply_theme(t)
            self.hist_pag_sep.config(bg=t["border"])
            self.hist_pag_bar.config(bg=t["bg_surface"])
            self.lbl_page_info.config(fg=t["text_secondary"], bg=t["bg_surface"])
            self._render_history_page(reset_scroll=False)

        if self.current_report:
            self._refresh_tab(self.active_tab)

    def _open_project_ledger_popup(self, project_id):
        if not self.current_report or not project_id:
            return
        if project_id in self._active_project_popups and self._active_project_popups[project_id].winfo_exists():
            self._active_project_popups[project_id].lift()
            self._active_project_popups[project_id].focus_force()
            return

        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        ledger = self.current_report.get("submissions_ledger", [])
        prj_subs = [s for s in ledger if str(s.get("project_id")) == str(project_id)]

        p_meta = next((p for p in self.current_report.get("project_performance", []) if str(p.get("project_id")) == str(project_id)), None)

        popup = tk.Toplevel(self)
        self._active_project_popups[project_id] = popup
        popup.title(f"Ginger Tracker — Project {project_id}")
        apply_window_icon(popup)
        popup.geometry("1120x640")
        popup.configure(bg=t["bg_root"])
        popup.minsize(860, 480)

        def _on_close():
            self._active_project_popups.pop(project_id, None)
            popup.destroy()

        popup.protocol("WM_DELETE_WINDOW", _on_close)
        popup.bind("<Escape>", lambda _e: _on_close())

        wrap = tk.Frame(popup, bg=t["bg_root"], padx=20, pady=16)
        wrap.pack(fill="both", expand=True)

        hdr = tk.Frame(wrap, bg=t["bg_root"])
        hdr.pack(fill="x", pady=(0, 12))
        tk.Label(hdr, text=f"Project {project_id}", font=(self.fonts["display"], 13, "bold"), fg=t["text_primary"], bg=t["bg_root"]).pack(side="left")

        cid = self.selected_cutoff_id
        tk.Label(hdr, text=cid, font=(mono, 8), fg=t["text_secondary"], bg=t["bg_elevated"], padx=8, pady=3).pack(side="left", padx=12)

        def _export_proj_csv():
            try:
                clean_cid = cid.replace(" ", "_").replace(":", "_").replace("(", "").replace(")", "").replace("-", "_")
                out_path = os.path.join(PROJECT_ROOT, f"GingerTracker_Project_{project_id}_{clean_cid}_Audit.csv")
                headers = [
                    "Timestamp_BST", "PHT_Date", "User_ID", "Role", "Project_ID",
                    "Task_Name", "Task_ID", "Task_Category", "QC_Evaluator",
                    "Reviewer_Name", "Former_Checker", "Judger_Name",
                    "Submission_Badge", "Shp_Version", "Worktime_Seconds",
                    "Worktime_HMS", "Features_Added", "Features_Deleted", "Total_Features",
                ]
                with open(out_path, "w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(headers)
                    for s in prj_subs:
                        writer.writerow([
                            s.get("timestamp", ""), s.get("ph_working_day", ""), s.get("user_id", ""),
                            normalize_role(s.get("role", "Checker")), s.get("project_id", ""),
                            s.get("task_name", ""), s.get("task_id", ""), s.get("task_category", "New"),
                            s.get("qc_evaluator", "-"), s.get("reviewer_name", ""),
                            s.get("former_checker_name", ""), s.get("judger_name", ""),
                            s.get("pushback_badge", "New Map"), s.get("shp_version", ""),
                            s.get("worktime_seconds", 0), format_hms(s.get("worktime_seconds", 0)),
                            s.get("features_added", 0), s.get("features_deleted", 0), s.get("features_total", 0),
                        ])
                if messagebox.askyesno("Export Complete", f"Exported to:\n{out_path}\n\nOpen folder?", parent=popup):
                    os.startfile(os.path.dirname(os.path.abspath(out_path)))
            except Exception as ex:
                messagebox.showerror("Export Error", f"Failed to export CSV: {ex}", parent=popup)

        IconButton(
            hdr, icon_name="export", text="Export CSV", command=_export_proj_csv,
            icon_size=14, pad_x=10, pad_y=5, bg=t["btn_primary_bg"], fg=t["btn_primary_fg"],
            hover_bg=t["btn_primary_hover"], hover_fg=t["btn_primary_fg"], font=(ui, 8, "bold")
        ).pack(side="right", padx=(0, 8))

        # Compact metric pills
        bar = tk.Frame(wrap, bg=t["bg_root"])
        bar.pack(fill="x", pady=(0, 12))
        tot_m = p_meta.get("maps_submitted", len(prj_subs)) if p_meta else len(prj_subs)
        new_m = p_meta.get("new_maps", 0) if p_meta else 0
        push_m = p_meta.get("pushback_maps", 0) if p_meta else 0
        rev_m = p_meta.get("reviewed_maps", 0) if p_meta else 0
        rep_m = p_meta.get("reported_maps", 0) if p_meta else 0
        wt_hms = p_meta.get("ginger_worktime_hms", "00:00:00") if p_meta else "00:00:00"

        for lbl, val, fg_c, bg_c in (
            ("Maps", tot_m, t["text_primary"], t["bg_elevated"]),
            ("New", new_m, t["sky"], t["sky_bg"]),
            ("Push", push_m, t["warning"], t["warning_bg"]),
            ("Rev", rev_m, t["purple"], t["purple_bg"]),
            ("Rep", rep_m, t["success"], t["success_bg"]),
            ("Time", wt_hms, t["text_primary"], t["bg_elevated"]),
        ):
            tk.Label(bar, text=f"{lbl}  {val}", font=(mono, 8, "bold"), fg=fg_c, bg=bg_c, padx=9, pady=4).pack(side="left", padx=(0, 6))

        card = tk.Frame(wrap, bg=t["bg_surface"], padx=6, pady=6, highlightthickness=1, highlightbackground=t["border"])
        card.pack(fill="both", expand=True)

        cols = [
            {"key": "ts", "label": "Timestamp", "weight": 2, "min_w": 130, "anchor": "w", "mono": True},
            {"key": "user", "label": "User", "weight": 1, "min_w": 74, "anchor": "center", "mono": True},
            {"key": "role", "label": "Role", "weight": 1, "min_w": 70, "anchor": "center"},
            {"key": "task", "label": "Task", "weight": 3, "min_w": 180, "anchor": "w", "primary": True},
            {"key": "status", "label": "Status", "weight": 2, "min_w": 120, "anchor": "w", "pill": True},
            {"key": "eval", "label": "Evaluator", "weight": 2, "min_w": 100, "anchor": "w"},
            {"key": "worktime", "label": "Worktime", "weight": 1, "min_w": 72, "anchor": "center", "mono": True},
            {"key": "feats", "label": "Features", "weight": 1, "min_w": 78, "anchor": "center", "mono": True},
        ]
        tbl = FlatTable(
            card,
            columns=cols,
            theme=t,
            fonts=self.fonts,
            empty_text="No submissions",
            frame_ms=self.display_metrics["frame_ms"],
        )
        tbl.pack(fill="both", expand=True)

        rows = []
        for s in prj_subs:
            cat = s.get("task_category") or ("Pushback" if s.get("is_pushback") else "New")
            tn = str(s.get("task_name", ""))
            tid = str(s.get("task_id", ""))
            if (not tn or tn == "-") and tid and tid != "0":
                tn = f"Task #{tid[-8:]}" if len(tid) >= 8 else f"Task #{tid}"
            rows.append({
                "values": [
                    s.get("timestamp", "")[:19],
                    s.get("user_id", ""),
                    normalize_role(s.get("role", "Checker")),
                    tn,
                    s.get("pushback_badge", "New Map"),
                    s.get("qc_evaluator") or s.get("reviewer_name") or s.get("former_checker_name") or "-",
                    format_hms(s.get("worktime_seconds", 0)),
                    f"+{s.get('features_added', 0)} / -{s.get('features_deleted', 0)}",
                ],
                "pill_cat": cat,
            })
        tbl.set_rows(rows)

    def _prev_cutoff(self):
        if not self.available_cutoffs:
            return
        idx = next((i for i, c in enumerate(self.available_cutoffs) if c["id"] == self.selected_cutoff_id), -1)
        if idx != -1 and idx < len(self.available_cutoffs) - 1:
            self.load_cutoff_data(self.available_cutoffs[idx + 1]["id"])

    def _next_cutoff(self):
        if not self.available_cutoffs:
            return
        idx = next((i for i, c in enumerate(self.available_cutoffs) if c["id"] == self.selected_cutoff_id), -1)
        if idx > 0:
            self.load_cutoff_data(self.available_cutoffs[idx - 1]["id"])

    def _export_csv(self):
        try:
            path = self.engine.export_cutoff_csv(self.selected_cutoff_id)
            if messagebox.askyesno("Export Complete", f"Exported to:\n{path}\n\nOpen folder?", parent=self):
                if sys.platform == "win32":
                    import subprocess
                    subprocess.run(["explorer", f"/select,{os.path.normpath(path)}"])
                else:
                    os.system(f'xdg-open "{os.path.dirname(path)}"')
        except Exception as e:
            messagebox.showerror("Export Error", f"Failed to export CSV: {e}", parent=self)

    def _trigger_deep_sync(self):
        if self._is_syncing:
            return
        if self.telemetry_core is None:
            try:
                from ginger_counter import GingerTelemetryCore, CounterStateManager
                if self.state_mgr is None:
                    self.state_mgr = CounterStateManager()
                self.telemetry_core = GingerTelemetryCore(state_mgr=self.state_mgr, master_db=self.master_db)
            except Exception as e:
                messagebox.showerror("Sync Error", f"Failed to initialize telemetry core: {e}", parent=self)
                return

        self._is_syncing = True
        self.btn_sync.set_text("Syncing...")
        self.btn_sync.set_disabled(True)

        def worker():
            try:
                res = self.telemetry_core.deep_sync_logs()
            except Exception as e:
                res = {"scanned_files": 0, "newly_added": 0, "total_maps": 0, "error": str(e)}
            self.after(0, self._on_deep_sync_complete, res)

        threading.Thread(target=worker, daemon=True).start()

    def _on_deep_sync_complete(self, res):
        self._is_syncing = False
        self.btn_sync.set_text("Sync")
        self.btn_sync.set_disabled(False)
        self.load_cutoff_data(self.selected_cutoff_id)

        new_cnt = res.get("newly_added", 0)
        tot = res.get("total_maps", 0)
        scanned = res.get("scanned_files", 0)

        if "error" in res:
            messagebox.showerror("Sync Error", f"Deep log sync failed:\n{res['error']}", parent=self)
        elif new_cnt > 0:
            messagebox.showinfo("Sync Complete", f"Ingested +{new_cnt} new map(s).\nTotal: {tot} ({scanned} logs).", parent=self)
        else:
            messagebox.showinfo("Sync Complete", f"All {tot} maps up to date ({scanned} logs).", parent=self)


if __name__ == "__main__":
    enable_windows_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    dash = GingerDashboardWindow(root)
    dash.protocol("WM_DELETE_WINDOW", lambda: root.destroy())
    root.mainloop()
