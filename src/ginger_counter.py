r"""
Ginger Tracker — Live Work & Map Submission Tracker

Tracks active Ginger GIS sessions, physical input work time, shift duration,
multi-role active IDs, and verified map submissions with dark/light UI theming.
"""

import os
import sys
import glob
import re
import time
import json
import ctypes
import queue
import threading
from datetime import datetime, date, timedelta
import tkinter as tk
from tkinter import messagebox

import psutil
from pynput import mouse, keyboard

from telemetry_store import (
    MasterTelemetryDatabase,
    ShiftSessionDatabase,
    get_current_ph_working_day,
    get_cutoff_metadata,
    normalize_role,
    find_ginger_root,
    _get_cached_ginger_root,
    DEFAULT_DATA_DIR,
)
from ginger_dashboard import GingerDashboardWindow
from ui_theme import (
    enable_windows_dpi_awareness,
    apply_window_icon,
    get_fonts,
    get_theme,
    get_role_badge_colors,
    load_saved_theme_mode,
    save_theme_mode,
    load_saved_window_pos,
    save_window_pos,
    ThinScrollbar,
    scale_px,
)
from display_adapter import (
    get_monitor_metrics,
    clamp_to_work_area,
)
from icon_factory import get_photo_icon, IconButton


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

MY_PID = os.getpid()
_PID_GINGER_CACHE = {}
_GINGER_PROC_CACHE = {}  # pid -> psutil.Process
_LAST_PROC_SCAN_TS = 0.0
_PROC_SCAN_INTERVAL = 3.0
_RE_WIN_UID = re.compile(r"\b(2000[0-9]{4}|100[0-9]{5}|[0-9]{5,12})\b")


def is_pid_ginger(pid_val):
    if not pid_val or pid_val == MY_PID:
        return False
    if pid_val in _PID_GINGER_CACHE:
        return _PID_GINGER_CACHE[pid_val]
    try:
        p = psutil.Process(pid_val)
        pname = p.name().lower()
        EXCLUDED_PROCESSES = {
            "shellexperiencehost.exe",
            "applicationframehost.exe",
            "taskmgr.exe",
            "conhost.exe",
            "firefox.exe",
            "pwsh.exe",
            "opera.exe",
            "cmd.exe",
            "searchhost.exe",
            "notepad.exe",
            "explorer.exe",
            "windowsterminal.exe",
            "brave.exe",
            "chrome.exe",
            "startmenuexperiencehost.exe",
            "devenv.exe",
            "code.exe",
            "systemsettings.exe",
            "notepad++.exe",
            "msedge.exe",
            "powershell.exe",
        }
        if pname in EXCLUDED_PROCESSES:
            _PID_GINGER_CACHE[pid_val] = False
            return False

        if any(
            ign in pname
            for ign in (
                "python",
                "gingertracker",
                "ginger_tracker",
                "ginger_production_counter",
                "ginger_floating_hud",
                "tracker",
                "counter",
                "dashboard",
            )
        ):
            _PID_GINGER_CACHE[pid_val] = False
            return False

        is_g = False
        if (
            pname.startswith("ginger-")
            or pname == "ginger.exe"
            or (
                pname.startswith("ginger")
                and not any(
                    x in pname for x in ("counter", "hud", "dashboard", "telemetry", "tracker")
                )
            )
        ):
            try:
                exe_path = (p.exe() or "").lower()
                if any(
                    x in exe_path
                    for x in ("counter", "dashboard", "telemetry", "tracker", "python")
                ):
                    is_g = False
                else:
                    is_g = True
            except Exception:
                is_g = True

        if len(_PID_GINGER_CACHE) > 100:
            _PID_GINGER_CACHE.clear()
        _PID_GINGER_CACHE[pid_val] = is_g
        return is_g
    except Exception:
        return False


def get_foreground_window_meta():
    """Returns (hwnd, title, pid, is_ginger, user_id)."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return (None, "No Active Window", 0, False, None)

        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_val = pid.value

        if pid_val == MY_PID:
            return (hwnd, "Ginger Tracker (Self)", pid_val, False, None)

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return (hwnd, "Desktop", pid_val, False, None)

        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        title = buff.value.strip()

        is_ginger = is_pid_ginger(pid_val)

        title_lower = title.lower()
        if any(
            ign in title_lower
            for ign in ("ginger tracker", "counter", "dashboard", "visual studio", "cmd.exe", "powershell")
        ):
            is_ginger = False

        raw_id = None
        if is_ginger:
            m = _RE_WIN_UID.search(title)
            if m:
                raw_id = m.group(1)

        return (hwnd, title, pid_val, is_ginger, raw_id)
    except Exception:
        return (None, "Unknown", 0, False, None)


def get_open_ginger_processes_and_ids():
    """Discovers all currently running Ginger processes and their active user IDs (cached handles)."""
    global _LAST_PROC_SCAN_TS
    open_ids = {}
    now_ts = time.time()

    # Prune dead cached handles first
    for pid in list(_GINGER_PROC_CACHE.keys()):
        try:
            if not _GINGER_PROC_CACHE[pid].is_running():
                del _GINGER_PROC_CACHE[pid]
                _PID_GINGER_CACHE.pop(pid, None)
        except Exception:
            _GINGER_PROC_CACHE.pop(pid, None)
            _PID_GINGER_CACHE.pop(pid, None)

    # Throttle full psutil.process_iter() scans strictly to once every 3.0s (even when idle)
    if now_ts - _LAST_PROC_SCAN_TS >= _PROC_SCAN_INTERVAL:
        _LAST_PROC_SCAN_TS = now_ts
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pid = proc.info["pid"]
                if pid == MY_PID or pid in _GINGER_PROC_CACHE:
                    continue
                if is_pid_ginger(pid):
                    _GINGER_PROC_CACHE[pid] = proc
            except Exception:
                continue

    ginger_pids = set(_GINGER_PROC_CACHE.keys())
    if not ginger_pids:
        return open_ids

    def enum_cb(hwnd, lparam):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in ginger_pids:
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buff, length + 1)
                    title = buff.value.strip()
                    m = _RE_WIN_UID.search(title)
                    if m:
                        uid = m.group(1)
                        open_ids[uid] = {"pid": pid.value, "title": title}
        return True

    user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

    if not open_ids and ginger_pids:
        now_ts = time.time()
        g_root = find_ginger_root()
        for u_dir in glob.glob(os.path.join(g_root, "user", "*")):
            uid = os.path.basename(u_dir)
            if not uid.isdigit():
                continue
            act_file = os.path.join(u_dir, "active.txt")
            cache_file = os.path.join(u_dir, "task_cache.txt")
            mtime = 0
            for f in (act_file, cache_file):
                if os.path.exists(f):
                    try:
                        mtime = max(mtime, os.path.getmtime(f))
                    except Exception:
                        continue
            if mtime > 0 and now_ts - mtime < 300:
                open_ids[uid] = {"pid": list(ginger_pids)[0], "title": f"User: {uid}"}

    return open_ids


_ROLE_CACHE = {}  # uid -> (title_l, mtime_ns, role)


def resolve_user_role(uid, win_title="", ginger_root=None):
    """
    Dynamically resolves user role from window title or task_cache.txt (mtime-cached).
    Called exclusively from background worker threads (never on the Tk UI thread).
    Returns: 'Checker', 'Labeler', 'Filterer', 'Reviewer', 'Judger', or 'User'.
    """
    title_l = (win_title or "").lower()
    if "labeler" in title_l or "label" in title_l:
        return "Labeler"
    if "checker" in title_l or "check" in title_l:
        return "Checker"
    if "filter" in title_l:
        return "Filterer"
    if "reviewer" in title_l or "review" in title_l:
        return "Reviewer"
    if "judger" in title_l or "judge" in title_l:
        return "Judger"

    if uid:
        g_root = ginger_root or find_ginger_root()
        cache_path = os.path.join(g_root, "user", str(uid), "task_cache.txt")
        try:
            mtime_ns = os.stat(cache_path).st_mtime_ns
        except Exception:
            mtime_ns = 0

        cached = _ROLE_CACHE.get(uid)
        if cached and cached[0] == title_l and cached[1] == mtime_ns:
            return cached[2]

        role_found = "User"
        if mtime_ns > 0:
            try:
                with open(cache_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read(5000)
                    if f'checker_id: "{uid}' in content or "type: CHECK_TASK" in content:
                        role_found = "Checker"
                    elif f'labeler_id: "{uid}' in content or "type: LABEL_TASK" in content:
                        role_found = "Labeler"
                    elif f'filter_id: "{uid}' in content or "filter_name:" in content:
                        role_found = "Filterer"
                    elif f'reviewer_id: "{uid}' in content:
                        role_found = "Reviewer"
                    elif f'judger_id: "{uid}' in content:
                        role_found = "Judger"
            except Exception:
                pass
        _ROLE_CACHE[uid] = (title_l, mtime_ns, role_found)
        return role_found

    return "User"


def get_role_badge_color(role_name):
    if role_name == "Checker":
        return "#38bdf8"
    if role_name == "Labeler":
        return "#10b981"
    if role_name == "Filterer":
        return "#f59e0b"
    if role_name in ("Reviewer", "Judger"):
        return "#a855f7"
    return "#94a3b8"


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def _get_win32_last_input_tick():
    """Returns Win32 GetLastInputInfo dwTime with zero global hooks."""
    lii = _LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if user32.GetLastInputInfo(ctypes.byref(lii)):
        return lii.dwTime
    return 0


class GingerPhysicalInputMonitor:
    """
    Lightweight physical input monitor with ZERO per-pixel mouse-move hooks.
    - Discrete clicks, scrolls, and keypresses trigger immediately via pynput (no on_move hook).
    - Left-button drags are detected via lightweight Win32 GetLastInputInfo + GetAsyncKeyState polling
      on the background thread (zero GIL contention during window dragging).
    """

    def __init__(self, auto_start=True):
        self.last_physical_time = 0.0
        self._last_lii_tick = _get_win32_last_input_tick()
        self.mouse_listener = None
        self.keyboard_listener = None
        if auto_start:
            self.start()

    def start(self):
        """Starts global discrete input listeners (deferred until after first paint)."""
        if self.mouse_listener is None:
            self.mouse_listener = mouse.Listener(
                on_click=self._on_click,
                on_scroll=self._on_scroll,
            )
            self.mouse_listener.daemon = True
            self.mouse_listener.start()
        if self.keyboard_listener is None:
            self.keyboard_listener = keyboard.Listener(
                on_press=self._on_key_press,
            )
            self.keyboard_listener.daemon = True
            self.keyboard_listener.start()

    def _trigger_pulse(self):
        self.last_physical_time = time.time()

    def _on_click(self, x, y, button, pressed):
        if pressed:
            self._trigger_pulse()

    def _on_scroll(self, x, y, dx, dy):
        self._trigger_pulse()

    def _on_key_press(self, key):
        self._trigger_pulse()

    def poll_drag_activity(self):
        """Called from background thread: detects left-button drag via GetLastInputInfo without mouse hook."""
        tick = _get_win32_last_input_tick()
        if tick != self._last_lii_tick:
            self._last_lii_tick = tick
            if user32.GetAsyncKeyState(0x01) & 0x8000:
                self._trigger_pulse()

    def is_currently_active(self, timeout=1.5):
        """Returns True if physical input occurred within timeout seconds."""
        return (time.time() - self.last_physical_time) <= timeout


class CounterStateManager:
    """Manages UI resets, cleaned date ranges, and shift pause states."""

    def __init__(self, state_file=None):
        if not state_file:
            os.makedirs(DEFAULT_DATA_DIR, exist_ok=True)
            state_file = os.path.join(DEFAULT_DATA_DIR, "tracker_state.json")
        self.state_file = state_file
        self.current_ph_day = get_current_ph_working_day()
        self.reset_checkpoint = None
        self.cleaned_date_ranges = []
        self.is_shift_paused = False
        self.saved_shift_seconds = 0.0
        self.user_active_seconds = {}
        self.total_active_seconds = 0.0
        self.load()

    def load(self):
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.current_ph_day = data.get(
                        "current_ph_day", get_current_ph_working_day()
                    )
                    self.reset_checkpoint = data.get("reset_checkpoint")
                    self.cleaned_date_ranges = data.get("cleaned_date_ranges", [])
                    self.is_shift_paused = data.get("is_shift_paused", False)
                    self.saved_shift_seconds = data.get("saved_shift_seconds", 0.0)
                    self.user_active_seconds = data.get("user_active_seconds", {})
                    self.total_active_seconds = data.get("total_active_seconds", 0.0)
            except Exception:
                pass

    def save(self):
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.state_file)), exist_ok=True)
            with open(self.state_file, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "current_ph_day": self.current_ph_day,
                        "reset_checkpoint": self.reset_checkpoint,
                        "cleaned_date_ranges": self.cleaned_date_ranges,
                        "is_shift_paused": self.is_shift_paused,
                        "saved_shift_seconds": self.saved_shift_seconds,
                        "user_active_seconds": self.user_active_seconds,
                        "total_active_seconds": self.total_active_seconds,
                        "last_updated": datetime.now().isoformat(),
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass

    def reset_ui(self):
        r"""Resets all live counters and working times. Leaves C:\ginger\LOG untouched."""
        self.reset_checkpoint = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
        self.is_shift_paused = False
        self.saved_shift_seconds = 0.0
        self.user_active_seconds = {}
        self.total_active_seconds = 0.0
        self.save()

    def clear_all(self):
        """Completely resets all timers, active seconds, reset checkpoints, and cleaned ranges."""
        self.reset_checkpoint = None
        self.cleaned_date_ranges = []
        self.is_shift_paused = False
        self.saved_shift_seconds = 0.0
        self.user_active_seconds = {}
        self.total_active_seconds = 0.0
        self.save()

    def add_cleaned_range(self, start_date_str, end_date_str):
        self.cleaned_date_ranges.append(
            {
                "start": start_date_str,
                "end": end_date_str,
                "cleaned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        self.save()

    def clear_cleaned_ranges(self):
        self.cleaned_date_ranges = []
        self.save()

    def is_excluded(self, submission_ts_str):
        if not submission_ts_str or submission_ts_str == "unknown":
            return False
        if self.reset_checkpoint and submission_ts_str < self.reset_checkpoint:
            return True
        sub_date = submission_ts_str[:10]
        for r in self.cleaned_date_ranges:
            start_d = r.get("start", "")
            end_d = r.get("end", "")
            cleaned_at = r.get("cleaned_at", "")
            if start_d and end_d and start_d <= sub_date <= end_d:
                if cleaned_at and submission_ts_str > cleaned_at:
                    continue
                return True
        return False


class GingerTelemetryCore:
    def __init__(self, ginger_root=None, state_mgr=None, master_db=None):
        self.ginger_root = ginger_root or find_ginger_root()
        self.log_dir = os.path.join(self.ginger_root, "LOG")
        self.state_mgr = state_mgr or CounterStateManager()
        self.master_db = master_db or MasterTelemetryDatabase()

        self.raw_submissions = []
        self.seen_keys = set()
        for s in self.master_db.submissions:
            shp = str(s.get("shp_version", "0"))
            tid = str(s.get("task_id") or "")
            tn = str(s.get("task_name") or "")
            if tid and tid != "0":
                self.seen_keys.add((tid, shp))
            if tn:
                self.seen_keys.add((tn, shp))

        self.file_offsets = {}
        self.file_stats = {}  # log_path -> (st_mtime_ns, st_size)
        self.task_metadata = {}
        self.reported_tasks = set()
        self.lock = threading.RLock()
        self.session_start_time = datetime.now()
        self._fast_forward_historical_logs()

    def _fast_forward_historical_logs(self):
        """
        If master_db already has persisted submissions, fast-forward all older Info.*.log
        files (all except the single most recent log) so startup scan_logs() never
        re-parses historical logs from byte 0. Users can still run Sync Logs anytime.
        """
        if not self.master_db.submissions or not os.path.isdir(self.log_dir):
            return
        try:
            info_logs = sorted(glob.glob(os.path.join(self.log_dir, "Info.*.log")))
            if len(info_logs) <= 1:
                return
            with self.lock:
                for lp in info_logs[:-1]:
                    try:
                        st = os.stat(lp)
                        self.file_offsets[lp] = st.st_size
                        self.file_stats[lp] = (st.st_mtime_ns, st.st_size)
                    except Exception:
                        continue
        except Exception:
            pass

    def _harvest_metadata(self, lines):
        """
        Extracts task metadata (reviewer name/id, submission count, pushback info)
        from 'ghelper.cpp' task listings and reported tasks from '/report_task' or SYSTEM_CMT.
        """
        n = len(lines)
        for i, line in enumerate(lines):
            if "enter post():server_url:" in line and "/report_task" in line:
                for j in range(i, min(n, i + 35)):
                    cur = lines[j]
                    m_tn = re.search(r'task_name:\s*"([^"]+)"', cur)
                    if m_tn:
                        self.reported_tasks.add(m_tn.group(1))
                    m_tid = re.search(r"task_id:\s*(\d+)", cur)
                    if m_tid:
                        self.reported_tasks.add(m_tid.group(1))
                    if "end post()" in cur:
                        break

            if "Reported By" in line:
                for j in range(max(0, i - 15), min(n, i + 15)):
                    m_tn = re.search(
                        r'(?:task_name:\s*"|user\\[^\\]+\\)([^\s"\\]+)', lines[j]
                    )
                    if m_tn:
                        self.reported_tasks.add(m_tn.group(1))

            if "ghelper.cpp" in line and "num:" in line and "num: 0" not in line:
                t_data = {}
                in_user_info = False
                for j in range(i + 1, min(n, i + 800)):
                    cur = lines[j]
                    if re.match(r"^[IWEF]\d{8}\s+\d{2}:\d{2}:\d{2}", cur) and j > i + 15:
                        break
                    if "tasks {" in cur:
                        if t_data.get("task_id") or t_data.get("task_name"):
                            t_name = t_data.get("task_name")
                            t_id = t_data.get("task_id")
                            if t_name:
                                self.task_metadata[t_name] = dict(t_data)
                            if t_id:
                                self.task_metadata[t_id] = dict(t_data)
                        t_data = {}
                        in_user_info = False
                        continue
                    m = re.match(r"^\s+([a-zA-Z0-9_]+):\s*(.*)", cur)
                    if m:
                        k = m.group(1)
                        v = m.group(2).strip().strip('"')
                        if k in (
                            "task_name",
                            "task_id",
                            "shp_version",
                            "comment_version",
                            "stage",
                            "submission_count",
                        ):
                            if k not in t_data:
                                t_data[k] = v
                    if "user_info {" in cur:
                        in_user_info = True
                    if in_user_info:
                        um = re.match(r'^\s+([a-zA-Z0-9_]+):\s*"([^"]*)"', cur)
                        if um:
                            t_data[um.group(1)] = um.group(2)
                        if cur.strip() == "}":
                            in_user_info = False
                t_name = t_data.get("task_name")
                t_id = t_data.get("task_id")
                if t_name:
                    self.task_metadata[t_name] = dict(t_data)
                if t_id:
                    self.task_metadata[t_id] = dict(t_data)

            if "request_task_name:" in line:
                m_rtn = re.search(r'request_task_name:\s*"([^"]+)"', line)
                if m_rtn:
                    rtn = m_rtn.group(1)
                    for j in range(i, min(n, i + 35)):
                        m_tid = re.search(r"task_id:\s*(\d+)", lines[j])
                        if m_tid:
                            tid = m_tid.group(1)
                            if tid not in self.task_metadata:
                                self.task_metadata[tid] = {}
                            self.task_metadata[tid]["task_name"] = rtn
                            self.task_metadata[rtn] = self.task_metadata[tid]
                            break

    def scan_logs(self):
        """Scans Info.*.log files incrementally without re-reading processed bytes."""
        if not os.path.exists(self.log_dir):
            return

        info_logs = sorted(glob.glob(os.path.join(self.log_dir, "Info.*.log")))
        with self.lock:
            current_log_set = set(info_logs)
            stale_keys = [lp for lp in self.file_offsets if lp not in current_log_set]
            for lp in stale_keys:
                del self.file_offsets[lp]
                self.file_stats.pop(lp, None)

            for log_path in info_logs:
                try:
                    st = os.stat(log_path)
                    cur_stat = (st.st_mtime_ns, st.st_size)
                    prev_offset = self.file_offsets.get(log_path, 0)
                    if self.file_stats.get(log_path) == cur_stat and prev_offset > 0:
                        continue
                    cur_size = st.st_size
                    if cur_size < prev_offset:
                        prev_offset = 0
                    elif cur_size <= prev_offset and prev_offset > 0:
                        self.file_stats[log_path] = cur_stat
                        continue

                    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                        if prev_offset > 0:
                            f.seek(prev_offset)
                        new_text = f.read()
                        new_offset = f.tell()

                    if new_text:
                        enter_pattern = "enter post():server_url:"
                        last_submit_enter = -1
                        search_start = 0
                        while True:
                            pos = new_text.find(enter_pattern, search_start)
                            if pos == -1:
                                break
                            if "submit_user_task" in new_text[pos : pos + 250]:
                                last_submit_enter = pos
                            search_start = pos + len(enter_pattern)

                        if last_submit_enter != -1:
                            end_pattern = "end post()"
                            has_end = False
                            end_search = last_submit_enter
                            while True:
                                pos = new_text.find(end_pattern, end_search)
                                if pos == -1:
                                    break
                                if "submit_user_task" in new_text[pos : pos + 300]:
                                    has_end = True
                                    break
                                end_search = pos + len(end_pattern)

                            if not has_end:
                                line_start = new_text.rfind("\n", 0, last_submit_enter)
                                if line_start == -1:
                                    line_start = 0
                                else:
                                    line_start += 1
                                unread_bytes = len(
                                    new_text[line_start:].encode("utf-8", errors="ignore")
                                )
                                new_offset = max(prev_offset, new_offset - unread_bytes)
                                new_text = new_text[:line_start]

                        self.file_offsets[log_path] = new_offset
                        self.file_stats[log_path] = cur_stat
                        if new_text:
                            self._parse_lines(
                                new_text.splitlines(), os.path.basename(log_path)
                            )
                    else:
                        self.file_offsets[log_path] = new_offset
                        self.file_stats[log_path] = cur_stat
                    # Yield GIL between log files so Tk UI thread never starves
                    time.sleep(0.005)
                except Exception:
                    continue

    def _parse_single_submission(self, lines, i, log_name):
        """
        Parses a single submit_user_task block starting at lines[i].
        Returns (sub_dict, next_i).
        """
        n = len(lines)
        line = lines[i]
        ts_m = re.search(
            r"^[IWEF](\d{4})(\d{2})(\d{2})\s+(\d{2}:\d{2}:\d{2}\.\d{6})", line
        )
        if not ts_m:
            ts_m = re.search(
                r"[IWEF](\d{4})(\d{2})(\d{2})\s+(\d{2}:\d{2}:\d{2}\.\d{6})", line
            )
        formatted_ts = (
            f"{ts_m.group(1)}-{ts_m.group(2)}-{ts_m.group(3)} {ts_m.group(4)}"
            if ts_m
            else "unknown"
        )

        user_id = ""
        task_id = ""
        role = "Checker"
        project_id = "General"
        task_name = ""
        worktime_sec = 0
        shp_version = ""
        comment_version = ""
        add_feature = 0
        delete_feature = 0
        modified_feature = 0
        total_feature = 0
        add_comment = 0
        delete_comment = 0
        curl_code = ""
        http_code = ""
        end_ts = ""

        for b in range(max(0, i - 150), i):
            b_line = lines[b]
            if "GGArchiver.cpp" in b_line and "user\\" in b_line:
                m_tn = re.search(r"user\\[^\\]+\\([^\\]+)\\", b_line)
                if m_tn:
                    task_name = m_tn.group(1)
            elif "request_task_name:" in b_line:
                m_tn = re.search(r'request_task_name:\s*"([^"]+)"', b_line)
                if m_tn:
                    task_name = m_tn.group(1)
            elif "task_auth_info" in b_line and "task_name:" in b_line:
                m_tn = re.search(r'task_name:\s*"([^"]+)"', b_line)
                if m_tn:
                    task_name = m_tn.group(1)
            elif "replay_file" in b_line:
                m_tn = re.search(r"user\\[^\\]+\\([^\\]+)\\cache", b_line)
                if m_tn:
                    task_name = m_tn.group(1)

        j = i + 1
        while j < min(i + 500, n):
            cur = lines[j]
            if "enter post():server_url:" in cur and "submit_user_task" in cur:
                break
            if not user_id and "user_id:" in cur:
                m = re.search(r'user_id:\s*"([^"]+)"', cur)
                if m:
                    user_id = m.group(1)
            if not task_id and "task_id:" in cur:
                m = re.search(r"task_id:\s*(\d+)", cur)
                if m:
                    task_id = m.group(1)
            if "role:" in cur:
                m = re.search(r"role:\s*(\d+)", cur)
                if m:
                    role = normalize_role(m.group(1))
            if "project_id:" in cur:
                m = re.search(r"project_id:\s*(\d+)", cur)
                if m:
                    project_id = m.group(1)
            if not shp_version and "shp_version:" in cur:
                m = re.search(r"shp_version:\s*(\d+)", cur)
                if m:
                    shp_version = m.group(1)
            if not comment_version and "comment_version:" in cur:
                m = re.search(r"comment_version:\s*(\d+)", cur)
                if m:
                    comment_version = m.group(1)
            if "worktime:" in cur:
                m = re.search(r"worktime:\s*(\d+)", cur)
                if m:
                    worktime_sec = int(m.group(1))
            if "add_feature:" in cur:
                m = re.search(r"add_feature:\s*(\d+)", cur)
                if m:
                    add_feature = int(m.group(1))
            if "delete_feature:" in cur:
                m = re.search(r"delete_feature:\s*(\d+)", cur)
                if m:
                    delete_feature = int(m.group(1))
            if "modified_feature:" in cur:
                m = re.search(r"modified_feature:\s*(\d+)", cur)
                if m:
                    modified_feature = int(m.group(1))
            if "total_feature:" in cur:
                m = re.search(r"total_feature:\s*(\d+)", cur)
                if m:
                    total_feature = int(m.group(1))
            if "add_comment:" in cur:
                m = re.search(r"add_comment:\s*(\d+)", cur)
                if m:
                    add_comment = int(m.group(1))
            if "delete_comment:" in cur:
                m = re.search(r"delete_comment:\s*(\d+)", cur)
                if m:
                    delete_comment = int(m.group(1))

            if "end post()" in cur and "submit_user_task" in cur:
                m_ts = re.search(
                    r"^[IWEF](\d{4})(\d{2})(\d{2})\s+(\d{2}:\d{2}:\d{2}\.\d{6})", cur
                )
                if not m_ts:
                    m_ts = re.search(
                        r"[IWEF](\d{4})(\d{2})(\d{2})\s+(\d{2}:\d{2}:\d{2}\.\d{6})", cur
                    )
                if m_ts:
                    end_ts = f"{m_ts.group(1)}-{m_ts.group(2)}-{m_ts.group(3)} {m_ts.group(4)}"
                m_codes = re.search(r"curl_code:\s*(\d+);\s*http_code:\s*(\d+)", cur)
                if m_codes:
                    curl_code = m_codes.group(1)
                    http_code = m_codes.group(2)
                break
            j += 1

        is_verified = http_code == "200" and curl_code == "0"

        if (not formatted_ts or formatted_ts == "unknown") and end_ts:
            formatted_ts = end_ts

        meta = (
            self.task_metadata.get(task_name)
            or self.task_metadata.get(task_id)
            or {}
        )
        if not task_name:
            task_name = meta.get("task_name", "")
        if not task_name and task_id:
            task_name = (
                f"Task #{task_id[-8:]}" if len(task_id) >= 8 else f"Task #{task_id}"
            )
        rev_name = meta.get("reviewer_name", "")
        if rev_name == "0":
            rev_name = ""
        rev_id = meta.get("reviewer_id", "")
        if rev_id == "0":
            rev_id = ""
        former_checker = meta.get("former_checker_name", "")
        if former_checker == "0":
            former_checker = ""
        judger_name = meta.get("judger_name", "")
        if judger_name == "0":
            judger_name = ""
        sub_cnt = int(meta.get("submission_count") or 1)
        cmt_v = int(comment_version or 0)

        is_rep = bool(task_name in self.reported_tasks or task_id in self.reported_tasks)
        is_rev = bool(rev_name or rev_id)
        is_push = bool(cmt_v > 0 or sub_cnt >= 2)

        if is_rep:
            task_cat = "Reported"
        elif is_rev:
            task_cat = "Reviewed"
        elif is_push:
            task_cat = "Pushback"
        else:
            task_cat = "New"

        if rev_name:
            qc_evaluator = rev_name
        elif former_checker:
            qc_evaluator = former_checker
        elif judger_name:
            qc_evaluator = judger_name
        else:
            qc_evaluator = "-"

        sub_dict = {
            "timestamp": formatted_ts,
            "end_timestamp": end_ts,
            "log_file": log_name,
            "user_id": user_id,
            "role": role,
            "project_id": project_id,
            "task_id": task_id,
            "task_name": task_name,
            "shp_version": shp_version,
            "comment_version": comment_version,
            "worktime_seconds": worktime_sec,
            "features_total": total_feature,
            "features_added": add_feature,
            "features_deleted": delete_feature,
            "features_modified": modified_feature,
            "comments_added": add_comment,
            "comments_deleted": delete_comment,
            "curl_code": curl_code,
            "http_code": http_code,
            "is_verified": is_verified,
            "task_category": task_cat,
            "reviewer_name": rev_name,
            "former_checker_name": former_checker,
            "judger_name": judger_name,
            "qc_evaluator": qc_evaluator,
            "is_reviewed": is_rev,
            "is_reported": is_rep,
            "is_pushback": is_push,
        }
        return (sub_dict, j)

    def _parse_lines(self, lines, log_name):
        self._harvest_metadata(lines)
        n = len(lines)
        i = 0
        while i < n:
            line = lines[i]
            if "enter post():server_url:" in line and "submit_user_task" in line:
                sub_dict, next_i = self._parse_single_submission(lines, i, log_name)
                if sub_dict.get("is_verified"):
                    user_id = sub_dict.get("user_id")
                    task_id = str(sub_dict.get("task_id") or "")
                    task_name = str(sub_dict.get("task_name") or "")
                    shp_version = str(sub_dict.get("shp_version") or "0")
                    formatted_ts = sub_dict.get("timestamp")

                    keys = []
                    if task_id and task_id != "0":
                        keys.append((task_id, shp_version))
                    if task_name:
                        keys.append((task_name, shp_version))

                    is_already_seen = any(k in self.seen_keys for k in keys)
                    if not is_already_seen:
                        for k in keys:
                            self.seen_keys.add(k)
                        self.raw_submissions.append(sub_dict)
                        if self.master_db.ingest_submission(sub_dict):
                            self.master_db.save()
                    else:
                        self.master_db.ingest_submission(sub_dict)
                i = next_i
            else:
                i += 1

    def deep_sync_logs(self):
        """
        Performs an exhaustive, non-destructive deep scan across all Info.*.log files
        from byte 0, recovering any unrecorded submissions and synchronizing with master_db.
        Does NOT alter streaming file_offsets.
        """
        if not os.path.exists(self.log_dir):
            active_subs = self.master_db.get_all_submissions(
                excluded_ranges=self.state_mgr.cleaned_date_ranges,
                reset_checkpoint=self.state_mgr.reset_checkpoint,
            )
            return {"scanned_files": 0, "newly_added": 0, "total_maps": len(active_subs)}

        info_logs = sorted(glob.glob(os.path.join(self.log_dir, "Info.*.log")))
        newly_added = 0
        with self.lock:
            for log_path in info_logs:
                try:
                    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                        self._harvest_metadata(f.read().splitlines())
                except Exception:
                    continue

            for log_path in info_logs:
                try:
                    with open(log_path, "r", encoding="utf-8", errors="ignore") as f:
                        lines = f.read().splitlines()
                    log_name = os.path.basename(log_path)
                    n = len(lines)
                    i = 0
                    while i < n:
                        line = lines[i]
                        if "enter post():server_url:" in line and "submit_user_task" in line:
                            sub_dict, next_i = self._parse_single_submission(
                                lines, i, log_name
                            )
                            if sub_dict.get("is_verified"):
                                user_id = sub_dict.get("user_id")
                                task_id = str(sub_dict.get("task_id") or "")
                                task_name = str(sub_dict.get("task_name") or "")
                                shp_version = str(sub_dict.get("shp_version") or "0")
                                formatted_ts = sub_dict.get("timestamp")

                                keys = []
                                if task_id and task_id != "0":
                                    keys.append((task_id, shp_version))
                                if task_name:
                                    keys.append((task_name, shp_version))

                                is_already_seen = any(k in self.seen_keys for k in keys)
                                if not is_already_seen:
                                    for k in keys:
                                        self.seen_keys.add(k)
                                    self.raw_submissions.append(sub_dict)
                                if self.master_db.ingest_submission(sub_dict):
                                    newly_added += 1
                            i = next_i
                        else:
                            i += 1
                except Exception:
                    continue

            self.master_db.re_enrich_categories(
                self.task_metadata, self.reported_tasks
            )
            if newly_added > 0:
                self.master_db.save()

            active_subs = self.master_db.get_all_submissions(
                excluded_ranges=self.state_mgr.cleaned_date_ranges,
                reset_checkpoint=self.state_mgr.reset_checkpoint,
            )
            return {
                "scanned_files": len(info_logs),
                "newly_added": newly_added,
                "total_maps": len(active_subs),
            }

    def get_live_metrics(self):
        with self.lock:
            active_subs = self.master_db.get_all_submissions(
                excluded_ranges=self.state_mgr.cleaned_date_ranges,
                reset_checkpoint=self.state_mgr.reset_checkpoint,
            )
            total_maps = len(active_subs)
            cur_ph_day = get_current_ph_working_day()
            today_maps = sum(
                1 for s in active_subs if s.get("ph_working_day") == cur_ph_day
            )

            user_map_counts = {}
            for s in active_subs:
                uid = s.get("user_id") or "Unknown"
                user_map_counts[uid] = user_map_counts.get(uid, 0) + 1

            projects = {}
            for s in active_subs:
                p = str(s.get("project_id") or "Unknown")
                projects[p] = projects.get(p, 0) + 1

            roles = {}
            for s in active_subs:
                r = normalize_role(s.get("role") or "Checker")
                roles[r] = roles.get(r, 0) + 1

            worktimes = [
                s.get("worktime_seconds", 0)
                for s in active_subs
                if s.get("worktime_seconds", 0) > 0
            ]
            avg_min = (sum(worktimes) / len(worktimes) / 60.0) if worktimes else 0.0

            return {
                "total_maps": total_maps,
                "today_maps": today_maps,
                "user_map_counts": user_map_counts,
                "projects": projects,
                "roles": roles,
                "avg_min": avg_min,
                "latest_sub": active_subs[-1] if active_subs else None,
            }

    def purge_date_range(self, start_date_str, end_date_str):
        """Permanently purges matching submissions from engine cache and delegates to master_db."""
        purged_count = self.master_db.purge_date_range(start_date_str, end_date_str)
        with self.lock:
            kept = []
            for s in self.raw_submissions:
                ts = s.get("timestamp", "")
                sub_d = ts[:10]
                ph_d = s.get("ph_working_day", "")
                if (start_date_str <= sub_d <= end_date_str) or (
                    start_date_str <= ph_d <= end_date_str
                ):
                    k = (
                        str(s.get("user_id")),
                        str(s.get("task_id")),
                        str(s.get("shp_version")),
                        ts,
                    )
                    self.seen_keys.discard(k)
                else:
                    kept.append(s)
            self.raw_submissions = kept
        return purged_count

    def fast_forward_offsets(self):
        """Advances file offsets to the end of all existing log files so past logs are not re-read."""
        with self.lock:
            if os.path.exists(self.log_dir):
                for lp in glob.glob(os.path.join(self.log_dir, "Info.*.log")):
                    try:
                        st = os.stat(lp)
                        self.file_offsets[lp] = st.st_size
                        self.file_stats[lp] = (st.st_mtime_ns, st.st_size)
                    except Exception:
                        continue

    def clear_all(self):
        """Wipes all submissions from memory and master_db, and advances offsets to EOF."""
        with self.lock:
            self.raw_submissions = []
            self.seen_keys = set()
            self.fast_forward_offsets()
            self.master_db.clear_all()


class CleanDateRangeModal(tk.Toplevel):
    def __init__(
        self,
        parent,
        state_mgr,
        on_clean_callback,
        master_db=None,
        shift_db=None,
        engine=None,
        theme_mode="dark",
    ):
        super().__init__(parent)
        self.state_mgr = state_mgr
        self.master_db = master_db
        self.shift_db = shift_db
        self.engine = engine
        self.on_clean_callback = on_clean_callback
        self.t = get_theme(theme_mode)

        self.title("Ginger Tracker — Data Cleanup")
        self.geometry("430x500")
        self.resizable(False, False)
        self.configure(bg=self.t["bg_root"])
        apply_window_icon(self)
        self.transient(parent)
        self.grab_set()

        self.fonts = get_fonts(self)
        self.update_idletasks()
        px = parent.winfo_x() + parent.winfo_width() // 2 - 215
        py = parent.winfo_y() + parent.winfo_height() // 2 - 250
        self.geometry(f"+{max(0, px)}+{max(0, py)}")

        self._build_ui()

    def _build_ui(self):
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        pad_frame = tk.Frame(self, bg=t["bg_root"], padx=20, pady=16)
        pad_frame.pack(fill="both", expand=True)

        tk.Label(
            pad_frame,
            text="Data Cleanup",
            font=(ui, 12, "bold"),
            fg=t["text_primary"],
            bg=t["bg_root"],
        ).pack(anchor="w")
        tk.Label(
            pad_frame,
            text="Deletes local tracker records only. Ginger client logs remain untouched.",
            font=(ui, 8),
            fg=t["text_secondary"],
            bg=t["bg_root"],
            justify="left",
        ).pack(anchor="w", pady=(2, 12))

        today_s = date.today().strftime("%Y-%m-%d")

        f_presets = tk.Frame(pad_frame, bg=t["bg_root"])
        f_presets.pack(fill="x", pady=(0, 8))
        tk.Label(
            f_presets,
            text="Quick Select:",
            font=("Segoe UI", 8, "bold"),
            fg=t["text_secondary"],
            bg=t["bg_root"],
        ).pack(side="left", padx=(0, 6))

        def set_range(s, e):
            self.ent_start.delete(0, tk.END)
            self.ent_start.insert(0, s)
            self.ent_end.delete(0, tk.END)
            self.ent_end.insert(0, e)

        cur_ph = get_current_ph_working_day()
        _, s_cur, e_cur, _ = get_cutoff_metadata(cur_ph)

        try:
            p_dt = datetime.strptime(s_cur, "%Y-%m-%d") - timedelta(days=1)
            _, s_prev, e_prev, _ = get_cutoff_metadata(p_dt.strftime("%Y-%m-%d"))
        except Exception:
            s_prev, e_prev = today_s, today_s

        for lbl, fg_c, rng in (
            ("Today", t["accent"], (today_s, today_s)),
            ("Current Cutoff", t["purple"], (s_cur, e_cur)),
            ("Prev Cutoff", t["text_secondary"], (s_prev, e_prev)),
        ):
            tk.Button(
                f_presets,
                text=lbl,
                font=("Segoe UI", 7, "bold"),
                bg=t["btn_neutral_bg"],
                fg=fg_c,
                activebackground=t["btn_neutral_hover"],
                relief="flat",
                cursor="hand2",
                padx=8,
                pady=2,
                command=lambda r=rng: set_range(r[0], r[1]),
            ).pack(side="left", padx=2)

        f_start = tk.Frame(pad_frame, bg=t["bg_root"])
        f_start.pack(fill="x", pady=3)
        tk.Label(
            f_start,
            text="Start Date (YYYY-MM-DD):",
            font=("Segoe UI", 8, "bold"),
            fg=t["text_secondary"],
            bg=t["bg_root"],
        ).pack(anchor="w")
        self.ent_start = tk.Entry(
            f_start,
            font=("Consolas", 10),
            bg=t["input_bg"],
            fg=t["input_fg"],
            insertbackground=t["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=t["border"],
            highlightcolor=t["accent"],
        )
        self.ent_start.insert(0, today_s)
        self.ent_start.pack(fill="x", ipady=3, pady=(2, 0))

        f_end = tk.Frame(pad_frame, bg=t["bg_root"])
        f_end.pack(fill="x", pady=3)
        tk.Label(
            f_end,
            text="End Date (YYYY-MM-DD):",
            font=("Segoe UI", 8, "bold"),
            fg=t["text_secondary"],
            bg=t["bg_root"],
        ).pack(anchor="w")
        self.ent_end = tk.Entry(
            f_end,
            font=("Consolas", 10),
            bg=t["input_bg"],
            fg=t["input_fg"],
            insertbackground=t["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=t["border"],
            highlightcolor=t["accent"],
        )
        self.ent_end.insert(0, today_s)
        self.ent_end.pack(fill="x", ipady=3, pady=(2, 0))

        btn_box = tk.Frame(pad_frame, bg=t["bg_root"])
        btn_box.pack(fill="x", pady=(10, 6))

        btn_purge = tk.Button(
            btn_box,
            text="Delete Selected Date Range",
            font=("Segoe UI", 9, "bold"),
            bg=t["btn_danger_bg"],
            fg="#ffffff",
            activebackground=t["btn_danger_hover"],
            activeforeground="#ffffff",
            relief="flat",
            cursor="hand2",
            command=self._apply_permanent_purge,
        )
        btn_purge.pack(side="left", fill="x", expand=True, padx=(0, 4), ipady=4)

        btn_cancel = tk.Button(
            btn_box,
            text="Cancel",
            font=("Segoe UI", 9),
            bg=t["btn_neutral_bg"],
            fg=t["btn_neutral_fg"],
            activebackground=t["btn_neutral_hover"],
            relief="flat",
            cursor="hand2",
            command=self.destroy,
        )
        btn_cancel.pack(side="left", fill="x", expand=True, padx=(4, 0), ipady=4)

        f_danger = tk.Frame(
            pad_frame,
            bg=t["danger_bg"],
            padx=10,
            pady=8,
            highlightthickness=1,
            highlightbackground=t["danger"],
        )
        f_danger.pack(fill="x", pady=(6, 6))

        tk.Label(
            f_danger,
            text="TOTAL DATABASE CLEAR (Clean Slate)",
            font=("Segoe UI", 8, "bold"),
            fg=t["danger"],
            bg=t["danger_bg"],
        ).pack(anchor="w")

        btn_wipe_all = tk.Button(
            f_danger,
            text="Wipe Entire Local Database",
            font=("Segoe UI", 9, "bold"),
            bg=t["btn_danger_bg"],
            fg="#ffffff",
            activebackground=t["btn_danger_hover"],
            activeforeground="#ffffff",
            relief="flat",
            cursor="hand2",
            command=self._apply_total_database_clear,
        )
        btn_wipe_all.pack(fill="x", pady=(6, 2), ipady=4)

        tk.Label(
            pad_frame,
            text="Permanently Purged Date Ranges:",
            font=("Segoe UI", 8, "bold"),
            fg=t["text_secondary"],
            bg=t["bg_root"],
        ).pack(anchor="w", pady=(6, 2))
        self.list_box = tk.Listbox(
            pad_frame,
            height=4,
            font=("Consolas", 8),
            bg=t["input_bg"],
            fg=t["input_fg"],
            selectbackground=t["accent"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.list_box.pack(fill="x", pady=(0, 6))
        self._populate_list()

        f_bot_btns = tk.Frame(pad_frame, bg=t["bg_root"])
        f_bot_btns.pack(fill="x", pady=(2, 0))
        btn_restore = tk.Button(
            f_bot_btns,
            text="↺ Clear Soft Exclude Filters",
            font=("Segoe UI", 8),
            bg=t["btn_neutral_bg"],
            fg=t["warning"],
            activebackground=t["btn_neutral_hover"],
            relief="flat",
            cursor="hand2",
            padx=8,
            pady=2,
            command=self._restore_soft_filters,
        )
        btn_restore.pack(side="right")

    def _populate_list(self):
        self.list_box.delete(0, tk.END)
        purged = []
        if self.master_db and hasattr(self.master_db, "purged_ranges"):
            purged = self.master_db.purged_ranges
        for r in purged:
            self.list_box.insert(
                tk.END,
                f"PURGED: {r.get('start')} to {r.get('end')} (at {r.get('purged_at', '')[:16]})",
            )
        for r in self.state_mgr.cleaned_date_ranges:
            self.list_box.insert(
                tk.END,
                f"EXCLUDED: {r.get('start')} to {r.get('end')} (at {r.get('cleaned_at', '')[:16]})",
            )
        if not purged and not self.state_mgr.cleaned_date_ranges:
            self.list_box.insert(tk.END, "(No permanent purges or excluded ranges)")

    def _apply_permanent_purge(self):
        s = self.ent_start.get().strip()
        e = self.ent_end.get().strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", s) or not re.match(
            r"^\d{4}-\d{2}-\d{2}$", e
        ) or s > e:
            messagebox.showerror(
                "Invalid Date",
                "Please enter valid dates in YYYY-MM-DD format (Start <= End).",
                parent=self,
            )
            return

        ans = messagebox.askyesno(
            "Confirm Permanent Deletion",
            (
                f"Permanently delete all records between {s} and {e} from Ginger Tracker?\n\n"
                "• Submissions and shift time will be deleted from GingerTracker_data/.\n"
                "• Ginger's internal logs in C:\\ginger\\LOG remain 100% untouched.\n"
                "• Purged records will not be re-imported.\n"
                "• This action cannot be undone."
            ),
            icon="warning",
            parent=self,
        )
        if not ans:
            return

        purged_maps = 0
        if self.engine:
            purged_maps = self.engine.purge_date_range(s, e)
        elif self.master_db:
            purged_maps = self.master_db.purge_date_range(s, e)

        if self.shift_db:
            self.shift_db.purge_date_range(s, e)

        self.state_mgr.clear_cleaned_ranges()
        self.on_clean_callback()
        self._populate_list()

        messagebox.showinfo(
            "Purge Complete",
            (
                f"Permanently deleted {purged_maps} submission record(s) "
                f"and shift data ({s} to {e}).\n\n"
                "• Ginger's client logs remained untouched."
            ),
            parent=self,
        )
        self.destroy()

    def _apply_total_database_clear(self):
        ans = messagebox.askyesno(
            "Confirm Full Database Wipe",
            (
                "Wipe ALL local submissions, shift timers, and purge history from Ginger Tracker?\n\n"
                "• Ginger's internal logs in C:\\ginger\\LOG remain 100% untouched.\n"
                "• This action cannot be undone."
            ),
            icon="warning",
            parent=self,
        )
        if not ans:
            return

        if self.engine:
            self.engine.clear_all()
        elif self.master_db:
            self.master_db.clear_all()

        if self.shift_db:
            self.shift_db.clear_all()

        self.state_mgr.clear_all()
        self.on_clean_callback()
        self._populate_list()

        messagebox.showinfo(
            "Database Cleared",
            "All local Ginger Tracker data has been wiped clean.",
            parent=self,
        )
        self.destroy()

    def _restore_soft_filters(self):
        self.state_mgr.clear_cleaned_ranges()
        self.on_clean_callback()
        self._populate_list()
        messagebox.showinfo(
            "Restored",
            "All soft exclude filters removed. Local database refreshed.",
            parent=self,
        )


class GingerCounterProApp:
    def __init__(self, root, ginger_root=None):
        self.root = root
        self.root.withdraw()  # Stay hidden until fully built & populated (zero pop-in)
        # Fast cold start: use cached ginger_root (< 5KB config.json) with zero psutil/drive scan
        self._needs_root_discovery = ginger_root is None
        self.ginger_root = ginger_root or _get_cached_ginger_root() or "C:\\ginger"

        self.fonts = get_fonts(self.root)
        self.theme_mode = load_saved_theme_mode()
        self.t = get_theme(self.theme_mode)

        # Pre-load cached/saved state synchronously in memory before mapping window
        self.state_mgr = CounterStateManager()
        self.master_db = MasterTelemetryDatabase()
        self.shift_db = ShiftSessionDatabase()
        self.engine = GingerTelemetryCore(
            ginger_root=self.ginger_root,
            state_mgr=self.state_mgr,
            master_db=self.master_db,
        )
        self.dash_window = None

        self.current_foreground_uid = None
        self.current_foreground_title = "Ready"
        self.is_ginger_foreground = False
        self.last_tick_time = time.time()

        self.input_monitor = GingerPhysicalInputMonitor(auto_start=False)

        self.is_dashboard_expanded = False
        self.is_pinned = True
        self.is_minimized_pill = False
        self.running = True
        self._stop_event = threading.Event()
        self._snapshot_queue = queue.SimpleQueue()
        self._latest_metrics = self.engine.get_live_metrics()
        self._latest_open_map = {}
        self._last_save_ts = time.time()
        self._data_revision = 0
        self._last_applied_dash_rev = -1
        self._last_dash_rep_id = None

        # Detect active monitor hardware specs once on startup (DPI, Hz, rcWork)
        self.display_metrics = get_monitor_metrics(self.root)
        dpi_scale = self.display_metrics["scale"]
        self.win_width = scale_px(456, dpi_scale)
        self.normal_height = scale_px(348, dpi_scale)
        self.expanded_height = scale_px(510, dpi_scale)
        self.pill_width = scale_px(310, dpi_scale)
        self.pill_height = scale_px(42, dpi_scale)

        self.root.title("GingerTracker V2")
        apply_window_icon(self.root)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=self.t["bg_root"])

        # Coalesced pure-Tkinter drag/resize state (100% crash-free on 64-bit Python)
        self._is_dragging = False
        self._drag_offset_x = 0
        self._drag_offset_y = 0
        self._pending_drag_pos = None
        self._drag_after_id = None

        self._resize_start_x = 0
        self._resize_start_y = 0
        self._resize_start_w = 0
        self._resize_start_h = 0
        self._pending_resize_size = None
        self._resize_after_id = None

        self.user_widgets = {}
        self._row_render_cache = {}
        self._last_rendered_state = {}
        self._is_syncing = False
        self.status_message = None
        self.status_message_expire = 0.0
        self.status_message_color = self.t["accent"]

        # Build UI and bind real initial values while window is withdrawn
        self._build_interface()
        self._sync_shift_pause_ui()
        self.update_display()

        # Single layout pass + restore/clamp position inside active monitor work area, then deiconify
        self.root.update_idletasks()
        wa_l, wa_t, wa_r, wa_b = self.display_metrics["work_area"]
        saved_pos = load_saved_window_pos()
        if saved_pos is not None:
            raw_x, raw_y = saved_pos
        else:
            raw_x = wa_r - self.win_width - scale_px(24, dpi_scale)
            raw_y = wa_t + scale_px(40, dpi_scale)
        pos_x, pos_y = clamp_to_work_area(
            raw_x, raw_y, self.win_width, self.normal_height, self.display_metrics["work_area"]
        )
        self.root.geometry(f"{self.win_width}x{self.normal_height}+{pos_x}+{pos_y}")
        self.root.deiconify()
        # Flush the first complete frame (all icons + text) before starting any background thread
        self.root.update()

        self.bg_thread = None
        self.clock_thread = None
        self.root.after(150, self._start_background_workers)
        self.root.after(self._ui_poll_ms(), self._ui_refresh_tick)

    def _start_background_workers(self):
        """Starts input listeners and background daemon threads 150ms after the first paint completes."""
        if not self.running:
            return
        self.input_monitor.start()
        if self.bg_thread is None:
            self.bg_thread = threading.Thread(
                target=self._background_log_sync, daemon=True
            )
            self.bg_thread.start()
        if self.clock_thread is None:
            self.clock_thread = threading.Thread(
                target=self._background_clock_worker, daemon=True
            )
            self.clock_thread.start()

    def _build_interface(self):
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]

        self.border_frame = tk.Frame(
            self.root,
            bg=t["bg_root"],
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.border_frame.pack(fill="both", expand=True)

        # Minimal top header bar
        self.header = tk.Frame(self.border_frame, bg=t["bg_header"], height=40)
        self.header.pack(fill="x", side="top")
        self.header.pack_propagate(False)

        self.header_sep = tk.Frame(self.border_frame, bg=t["border"], height=1)
        self.header_sep.pack(fill="x", side="top")

        self._logo_photo = get_photo_icon("logo", size=18, fg=t["accent"], master=self.root)
        self.lbl_logo_icon = tk.Label(
            self.header, image=self._logo_photo, bg=t["bg_header"], bd=0
        )
        self.lbl_logo_icon.pack(side="left", padx=(12, 7))

        self.lbl_logo = tk.Label(
            self.header,
            text="GingerTracker V2",
            font=(self.fonts["display"], 9, "bold"),
            fg=t["text_primary"],
            bg=t["bg_header"],
        )
        self.lbl_logo.pack(side="left", padx=(0, 12))

        def make_icon_btn(icon_name, tooltip, command, bg=None, fg=None, hover_bg=None, hover_fg=None):
            btn = IconButton(
                self.header,
                icon_name=icon_name,
                command=command,
                icon_size=15,
                pad_x=5,
                pad_y=5,
                bg=bg or t["btn_neutral_bg"],
                fg=fg or t["btn_neutral_fg"],
                hover_bg=hover_bg or t["btn_neutral_hover"],
                hover_fg=hover_fg or t["text_primary"],
                tooltip=tooltip,
                on_tooltip_show=self._show_tooltip,
                on_tooltip_hide=self._hide_tooltip,
            )
            btn.pack(side="left", padx=2)
            return btn

        self.btn_dash = make_icon_btn(
            "dashboard",
            "Dashboard",
            self.open_fullscreen_dashboard,
            bg=t["accent_bg"],
            fg=t["accent"],
            hover_bg=t["btn_accent_bg"],
            hover_fg="#FFFFFF",
        )
        self.btn_sync = make_icon_btn(
            "refresh",
            "Sync Logs",
            self.trigger_deep_sync,
            bg=t["btn_neutral_bg"],
            fg=t["text_secondary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
        )
        self.btn_clean = make_icon_btn("clean", "Data Cleanup", self.open_clean_dialog)
        self.btn_reset = make_icon_btn(
            "reset", "Reset Session", self.prompt_reset, fg=t["warning"], hover_fg=t["warning"]
        )
        self.btn_theme = make_icon_btn(
            t["toggle_icon"],
            t["toggle_tooltip"],
            self.toggle_theme,
            fg=t["text_secondary"],
            hover_fg=t["text_primary"],
        )

        # Right-side window controls (4x supersampled PIL icons)
        self.btn_close = IconButton(
            self.header,
            icon_name="close",
            command=self._exit_app,
            icon_size=14,
            pad_x=5,
            pad_y=5,
            bg=t["bg_header"],
            fg=t["text_muted"],
            hover_bg=t["danger_bg"],
            hover_fg=t["danger"],
            tooltip="Close",
            on_tooltip_show=self._show_tooltip,
            on_tooltip_hide=self._hide_tooltip,
        )
        self.btn_close.pack(side="right", padx=(2, 8))

        self.btn_min = IconButton(
            self.header,
            icon_name="minimize",
            command=self.toggle_mini_pill,
            icon_size=14,
            pad_x=5,
            pad_y=5,
            bg=t["bg_header"],
            fg=t["text_muted"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
            tooltip="Compact Mode",
            on_tooltip_show=self._show_tooltip,
            on_tooltip_hide=self._hide_tooltip,
        )
        self.btn_min.pack(side="right", padx=1)

        self.btn_pin = IconButton(
            self.header,
            icon_name="pin",
            command=self.toggle_pin,
            icon_size=14,
            pad_x=5,
            pad_y=5,
            bg=t["bg_header"],
            fg=t["accent"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["accent"],
            tooltip="Always on Top",
            on_tooltip_show=self._show_tooltip,
            on_tooltip_hide=self._hide_tooltip,
        )
        self.btn_pin.pack(side="right", padx=1)

        for w in (self.header, self.lbl_logo, self.lbl_logo_icon):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<ButtonRelease-1>", self._end_drag)

        # Minimal single-row footer bar
        self.footer_sep = tk.Frame(self.border_frame, bg=t["border"], height=1)
        self.footer_sep.pack(fill="x", side="bottom")

        self.footer = tk.Frame(
            self.border_frame, bg=t["bg_footer"], height=28, padx=12
        )
        self.footer.pack(fill="x", side="bottom")
        self.footer.pack_propagate(False)

        self.lbl_active_win = tk.Label(
            self.footer,
            text="Scanning...",
            font=(mono, 8),
            fg=t["text_muted"],
            bg=t["bg_footer"],
            anchor="w",
        )
        self.lbl_active_win.pack(side="left", fill="x", expand=True)

        self.resize_grip = tk.Label(
            self.footer,
            text="⋱",
            font=(ui, 9),
            fg=t["text_muted"],
            bg=t["bg_footer"],
            cursor="size_nw_se",
        )
        self.resize_grip.pack(side="right")
        self.resize_grip.bind("<ButtonPress-1>", self._start_resize)
        self.resize_grip.bind("<B1-Motion>", self._on_resize)
        self.resize_grip.bind("<ButtonRelease-1>", self._end_resize)

        # Main content with generous whitespace
        self.content_container = tk.Frame(
            self.border_frame, bg=t["bg_root"], padx=14, pady=12
        )
        self.content_container.pack(fill="both", expand=True)

        # Primary metrics card (Div 1)
        self.div1 = tk.Frame(
            self.content_container,
            bg=t["bg_surface"],
            padx=14,
            pady=12,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.div1.pack(fill="x", pady=(0, 10))

        self.div1_left = tk.Frame(self.div1, bg=t["bg_surface"])
        self.div1_left.pack(side="left", fill="both", expand=True)

        self.div1_right = tk.Frame(self.div1, bg=t["bg_surface"])
        self.div1_right.pack(side="right", fill="both", expand=True)

        # Crisp status pill with anti-aliased PIL dot
        self.status_pill = tk.Frame(self.div1_left, bg=t["danger_bg"], padx=8, pady=3)
        self.status_pill.pack(anchor="w")

        self._status_dot_photo = get_photo_icon("dot", size=8, fg=t["danger"], master=self.root)
        self.status_dot = tk.Label(
            self.status_pill, image=self._status_dot_photo, bg=t["danger_bg"], bd=0
        )
        self.status_dot.pack(side="left", padx=(0, 5))

        self.lbl_status = tk.Label(
            self.status_pill,
            text="Away",
            font=(ui, 8, "bold"),
            fg=t["danger"],
            bg=t["danger_bg"],
        )
        self.lbl_status.pack(side="left")

        self.lbl_map_title = tk.Label(
            self.div1_left,
            text="MAPS SUBMITTED",
            font=(ui, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_surface"],
        )
        self.lbl_map_title.pack(anchor="w", pady=(10, 1))
        self.lbl_map_count = tk.Label(
            self.div1_left,
            text="0  ·  0 today",
            font=(mono, 14, "bold"),
            fg=t["text_primary"],
            bg=t["bg_surface"],
        )
        self.lbl_map_count.pack(anchor="w")

        # Right column: Working Time + Shift Time
        self.lbl_work_title = tk.Label(
            self.div1_right,
            text="ACTIVE WORK",
            font=(ui, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_surface"],
        )
        self.lbl_work_title.pack(anchor="e")
        self.lbl_actual_work = tk.Label(
            self.div1_right,
            text="00:00:00",
            font=(mono, 13, "bold"),
            fg=t["success"],
            bg=t["bg_surface"],
        )
        self.lbl_actual_work.pack(anchor="e", pady=(1, 6))

        self.f_shift = tk.Frame(self.div1_right, bg=t["bg_surface"])
        self.f_shift.pack(anchor="e")

        self.btn_pause_shift = IconButton(
            self.f_shift,
            icon_name="pause",
            command=self.toggle_shift_pause,
            icon_size=11,
            pad_x=4,
            pad_y=3,
            bg=t["btn_neutral_bg"],
            fg=t["warning"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["warning"],
            tooltip="Pause / Resume Shift",
            on_tooltip_show=self._show_tooltip,
            on_tooltip_hide=self._hide_tooltip,
        )
        self.btn_pause_shift.pack(side="left", padx=(0, 6))

        self.lbl_shift_title = tk.Label(
            self.f_shift,
            text="SHIFT",
            font=(ui, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_surface"],
        )
        self.lbl_shift_title.pack(side="left")

        self.lbl_shift_time = tk.Label(
            self.div1_right,
            text="00:00:00",
            font=(mono, 11, "bold"),
            fg=t["text_primary"],
            bg=t["bg_surface"],
        )
        self.lbl_shift_time.pack(anchor="e", pady=(1, 0))

        # Active IDs Card (Div 2)
        self.div2_frame = tk.Frame(
            self.content_container,
            bg=t["bg_surface"],
            padx=12,
            pady=10,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.div2_frame.pack(fill="both", expand=True)

        self.div2_header = tk.Frame(self.div2_frame, bg=t["bg_surface"])
        self.div2_header.pack(fill="x", pady=(0, 6))
        self.lbl_div2_title = tk.Label(
            self.div2_header,
            text="ACTIVE SESSIONS",
            font=(ui, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_surface"],
        )
        self.lbl_div2_title.pack(side="left")
        self.lbl_active_id_count = tk.Label(
            self.div2_header,
            text="0 open",
            font=(mono, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_elevated"],
            padx=6,
            pady=1,
        )
        self.lbl_active_id_count.pack(side="right")

        self.user_canvas = tk.Canvas(
            self.div2_frame, bg=t["bg_surface"], highlightthickness=0, yscrollincrement=2
        )
        self.user_scrollbar = ThinScrollbar(
            self.div2_frame, command=self.user_canvas.yview, theme=t
        )
        self.user_canvas.configure(yscrollcommand=self.user_scrollbar.set)
        self.user_canvas.pack(side="left", fill="both", expand=True)
        self.user_scrollbar.pack(side="right", fill="y", padx=(2, 0))

        self.user_rows_interior = tk.Frame(self.user_canvas, bg=t["bg_surface"])
        self.canvas_win_id = self.user_canvas.create_window(
            (0, 0), window=self.user_rows_interior, anchor="nw"
        )

        self.user_rows_interior.bind(
            "<Configure>",
            lambda e: self.user_canvas.configure(
                scrollregion=self.user_canvas.bbox("all")
            ),
        )
        self.user_canvas.bind(
            "<Configure>",
            lambda e: self.user_canvas.itemconfig(self.canvas_win_id, width=e.width),
        )

        def _on_mousewheel(event):
            self.user_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        def _bind_canvas_wheel(event):
            self.user_canvas.bind_all("<MouseWheel>", _on_mousewheel)

        def _unbind_canvas_wheel(event):
            self.user_canvas.unbind_all("<MouseWheel>")

        self.div2_frame.bind("<Enter>", _bind_canvas_wheel)
        self.div2_frame.bind("<Leave>", _unbind_canvas_wheel)

        self.lbl_no_active_ids = tk.Label(
            self.user_rows_interior,
            text="No active Ginger windows",
            font=(ui, 8),
            fg=t["text_muted"],
            bg=t["bg_surface"],
            pady=12,
        )
        self.lbl_no_active_ids.pack(fill="x")

        # Optional compact summary frame (for toggle_dashboard)
        self.dash_frame = tk.Frame(
            self.content_container,
            bg=t["bg_surface"],
            padx=12,
            pady=8,
            highlightthickness=1,
            highlightbackground=t["border"],
        )
        self.dash_grid = tk.Frame(self.dash_frame, bg=t["bg_surface"])
        self.dash_grid.pack(fill="x", pady=2)

        self.dash_c1 = tk.Frame(self.dash_grid, bg=t["bg_elevated"], padx=8, pady=6)
        self.dash_c1.pack(side="left", fill="both", expand=True, padx=(0, 4))
        self.lbl_dash_c1_t = tk.Label(
            self.dash_c1,
            text="PACE",
            font=(ui, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_elevated"],
        )
        self.lbl_dash_c1_t.pack(anchor="w")
        self.lbl_dash_speed = tk.Label(
            self.dash_c1,
            text="0.0 min/map",
            font=(mono, 10, "bold"),
            fg=t["success"],
            bg=t["bg_elevated"],
        )
        self.lbl_dash_speed.pack(anchor="w")

        self.dash_c2 = tk.Frame(self.dash_grid, bg=t["bg_elevated"], padx=8, pady=6)
        self.dash_c2.pack(side="left", fill="both", expand=True, padx=(4, 0))
        self.lbl_dash_c2_t = tk.Label(
            self.dash_c2,
            text="PROJECTS",
            font=(ui, 7, "bold"),
            fg=t["text_muted"],
            bg=t["bg_elevated"],
        )
        self.lbl_dash_c2_t.pack(anchor="w")
        self.lbl_dash_projects = tk.Label(
            self.dash_c2,
            text="—",
            font=(ui, 8),
            fg=t["sky"],
            bg=t["bg_elevated"],
            justify="left",
        )
        self.lbl_dash_projects.pack(anchor="w")

        self.lbl_dash_latest = tk.Label(
            self.dash_frame,
            text="Last: —",
            font=(ui, 8),
            fg=t["text_muted"],
            bg=t["bg_surface"],
        )
        self.lbl_dash_latest.pack(anchor="w", pady=(6, 0))

        # Compact pill bar
        self.pill_bar = tk.Frame(self.border_frame, bg=t["bg_header"], padx=10, pady=6)
        self._pill_logo_photo = get_photo_icon("logo", size=16, fg=t["accent"], master=self.root)
        self.pill_logo = tk.Label(
            self.pill_bar, image=self._pill_logo_photo, bg=t["bg_header"], bd=0
        )
        self.pill_logo.pack(side="left", padx=(2, 6))

        self.lbl_pill_info = tk.Label(
            self.pill_bar,
            text="0 maps  ·  00:00:00",
            font=(mono, 9, "bold"),
            fg=t["text_primary"],
            bg=t["bg_header"],
        )
        self.lbl_pill_info.pack(side="left", padx=2)

        self.btn_pill_restore = IconButton(
            self.pill_bar,
            icon_name="expand",
            command=self.toggle_mini_pill,
            icon_size=14,
            pad_x=4,
            pad_y=4,
            bg=t["bg_header"],
            fg=t["text_secondary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
        )
        self.btn_pill_restore.pack(side="right", padx=2)

        for w in (self.pill_bar, self.lbl_pill_info, self.pill_logo):
            w.bind("<ButtonPress-1>", self._start_drag)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<ButtonRelease-1>", self._end_drag)

    def toggle_theme(self):
        new_mode = "light" if self.theme_mode == "dark" else "dark"
        save_theme_mode(new_mode)
        self.apply_theme(new_mode)
        if (
            hasattr(self, "dash_window")
            and self.dash_window
            and self.dash_window.winfo_exists()
        ):
            self.dash_window.apply_theme(new_mode)

    def apply_theme(self, mode):
        """Dynamically re-themes all floating HUD widgets without resetting tracking state."""
        self.theme_mode = mode
        self.t = get_theme(mode)
        t = self.t
        self._last_rendered_state.clear()
        self._row_render_cache.clear()

        self.root.configure(bg=t["bg_root"])
        self.border_frame.config(bg=t["bg_root"], highlightbackground=t["border"])
        self.content_container.config(bg=t["bg_root"])

        self.header.config(bg=t["bg_header"])
        self.header_sep.config(bg=t["border"])
        self._logo_photo = get_photo_icon("logo", size=18, fg=t["accent"], master=self.root)
        self.lbl_logo_icon.config(image=self._logo_photo, bg=t["bg_header"])
        self.lbl_logo.config(fg=t["text_primary"], bg=t["bg_header"])

        self.btn_dash.set_colors(
            bg=t["accent_bg"], fg=t["accent"], hover_bg=t["btn_accent_bg"], hover_fg="#FFFFFF"
        )
        self.btn_sync.set_colors(
            bg=t["btn_neutral_bg"], fg=t["text_secondary"], hover_bg=t["btn_neutral_hover"], hover_fg=t["text_primary"]
        )
        self.btn_clean.set_colors(
            bg=t["btn_neutral_bg"], fg=t["btn_neutral_fg"], hover_bg=t["btn_neutral_hover"], hover_fg=t["text_primary"]
        )
        self.btn_reset.set_colors(
            bg=t["btn_neutral_bg"], fg=t["warning"], hover_bg=t["btn_neutral_hover"], hover_fg=t["warning"]
        )
        self.btn_theme.set_icon(t["toggle_icon"], tooltip=t["toggle_tooltip"])
        self.btn_theme.set_colors(
            bg=t["btn_neutral_bg"],
            fg=t["text_secondary"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["text_primary"],
        )

        self.btn_close.set_colors(
            bg=t["bg_header"], fg=t["text_muted"], hover_bg=t["danger_bg"], hover_fg=t["danger"]
        )
        self.btn_min.set_colors(
            bg=t["bg_header"], fg=t["text_muted"], hover_bg=t["btn_neutral_hover"], hover_fg=t["text_primary"]
        )
        self.btn_pin.set_colors(
            bg=t["bg_header"],
            fg=t["accent"] if self.is_pinned else t["text_muted"],
            hover_bg=t["btn_neutral_hover"],
            hover_fg=t["accent"],
        )

        self.footer_sep.config(bg=t["border"])
        self.footer.config(bg=t["bg_footer"])
        self.lbl_active_win.config(bg=t["bg_footer"])
        self.resize_grip.config(fg=t["text_muted"], bg=t["bg_footer"])

        self.div1.config(bg=t["bg_surface"], highlightbackground=t["border"])
        self.div1_left.config(bg=t["bg_surface"])
        self.div1_right.config(bg=t["bg_surface"])
        self.lbl_map_title.config(fg=t["text_muted"], bg=t["bg_surface"])
        self.lbl_map_count.config(fg=t["text_primary"], bg=t["bg_surface"])
        self.lbl_work_title.config(fg=t["text_muted"], bg=t["bg_surface"])
        self.lbl_actual_work.config(fg=t["success"], bg=t["bg_surface"])
        self.f_shift.config(bg=t["bg_surface"])
        self.lbl_shift_title.config(fg=t["text_muted"], bg=t["bg_surface"])
        self.lbl_shift_time.config(bg=t["bg_surface"])

        self.div2_frame.config(bg=t["bg_surface"], highlightbackground=t["border"])
        self.div2_header.config(bg=t["bg_surface"])
        self.lbl_div2_title.config(fg=t["text_muted"], bg=t["bg_surface"])
        self.lbl_active_id_count.config(bg=t["bg_elevated"])
        self.user_canvas.config(bg=t["bg_surface"])
        self.user_scrollbar.apply_theme(t)
        self.user_rows_interior.config(bg=t["bg_surface"])
        self.lbl_no_active_ids.config(fg=t["text_muted"], bg=t["bg_surface"])

        self.dash_frame.config(bg=t["bg_surface"], highlightbackground=t["border"])
        self.dash_grid.config(bg=t["bg_surface"])
        self.dash_c1.config(bg=t["bg_elevated"])
        self.lbl_dash_c1_t.config(fg=t["text_muted"], bg=t["bg_elevated"])
        self.lbl_dash_speed.config(fg=t["success"], bg=t["bg_elevated"])
        self.dash_c2.config(bg=t["bg_elevated"])
        self.lbl_dash_c2_t.config(fg=t["text_muted"], bg=t["bg_elevated"])
        self.lbl_dash_projects.config(fg=t["sky"], bg=t["bg_elevated"])
        self.lbl_dash_latest.config(fg=t["text_muted"], bg=t["bg_surface"])

        self.pill_bar.config(bg=t["bg_header"])
        self._pill_logo_photo = get_photo_icon("logo", size=16, fg=t["accent"], master=self.root)
        self.pill_logo.config(image=self._pill_logo_photo, bg=t["bg_header"])
        self.lbl_pill_info.config(fg=t["text_primary"], bg=t["bg_header"])
        self.btn_pill_restore.set_colors(
            bg=t["bg_header"], fg=t["text_secondary"], hover_bg=t["btn_neutral_hover"], hover_fg=t["text_primary"]
        )

        for uid, w in self.user_widgets.items():
            w["frame"].config(bg=t["bg_elevated"])
            w["f_left"].config(bg=t["bg_elevated"])
            w["f_right"].config(bg=t["bg_elevated"])
            w["lbl_id"].config(fg=t["text_primary"], bg=t["bg_elevated"])
            w["lbl_maps"].config(fg=t["sky"], bg=t["bg_elevated"])
            w["lbl_work"].config(fg=t["text_secondary"], bg=t["bg_elevated"])
            w["lbl_shift"].config(fg=t["text_muted"], bg=t["bg_elevated"])

        self._sync_shift_pause_ui()
        self.update_display()

    def _show_tooltip(self, text, widget):
        self.lbl_active_win.config(text=text, fg=self.t["text_secondary"])

    def _hide_tooltip(self):
        self._last_rendered_state.pop("active_win", None)
        win_disp = self.current_foreground_title[:46]
        fg_col = self.t["accent"] if self.is_ginger_foreground else self.t["text_muted"]
        self.lbl_active_win.config(text=win_disp, fg=fg_col)

    def _ui_poll_ms(self):
        """Adaptive UI poll interval scaled gently to the active monitor's native frame interval."""
        return max(120, min(250, self.display_metrics["frame_ms"] * 12))

    def _start_drag(self, event):
        """Starts crash-free coalesced pure-Tkinter drag (no Win32 modal loops)."""
        self._drag_offset_x = event.x_root - self.root.winfo_x()
        self._drag_offset_y = event.y_root - self.root.winfo_y()
        self._pending_drag_pos = None
        self._is_dragging = True

    def _on_drag(self, event):
        """Coalesces 1000Hz-8000Hz mouse motion into a single 8ms (~120Hz) geometry update."""
        self._pending_drag_pos = (
            event.x_root - self._drag_offset_x,
            event.y_root - self._drag_offset_y,
        )
        if self._drag_after_id is None:
            self._drag_after_id = self.root.after(8, self._apply_drag_geometry)

    def _apply_drag_geometry(self):
        self._drag_after_id = None
        if self._pending_drag_pos is not None:
            tx, ty = self._pending_drag_pos
            self._pending_drag_pos = None
            self.root.geometry(f"+{tx}+{ty}")

    def _end_drag(self, _event):
        if self._drag_after_id is not None:
            try:
                self.root.after_cancel(self._drag_after_id)
            except Exception:
                pass
            self._drag_after_id = None
        if self._pending_drag_pos is not None:
            tx, ty = self._pending_drag_pos
            self._pending_drag_pos = None
            self.root.geometry(f"+{tx}+{ty}")
        self._is_dragging = False
        # Save final position in background so release never blocks UI
        fx, fy = self.root.winfo_x(), self.root.winfo_y()
        threading.Thread(target=save_window_pos, args=(fx, fy), daemon=True).start()

    def _start_resize(self, event):
        self._resize_start_x = event.x_root
        self._resize_start_y = event.y_root
        self._resize_start_w = self.root.winfo_width()
        self._resize_start_h = self.root.winfo_height()
        self._pending_resize_size = None
        self._is_dragging = True

    def _on_resize(self, event):
        nw = max(360, self._resize_start_w + (event.x_root - self._resize_start_x))
        nh = max(260, self._resize_start_h + (event.y_root - self._resize_start_y))
        self._pending_resize_size = (nw, nh)
        if self._resize_after_id is None:
            self._resize_after_id = self.root.after(8, self._apply_resize_geometry)

    def _apply_resize_geometry(self):
        self._resize_after_id = None
        if self._pending_resize_size is not None:
            nw, nh = self._pending_resize_size
            self._pending_resize_size = None
            self.root.geometry(f"{nw}x{nh}")

    def _end_resize(self, _event):
        if self._resize_after_id is not None:
            try:
                self.root.after_cancel(self._resize_after_id)
            except Exception:
                pass
            self._resize_after_id = None
        if self._pending_resize_size is not None:
            nw, nh = self._pending_resize_size
            self._pending_resize_size = None
            self.root.geometry(f"{nw}x{nh}")
        self._is_dragging = False

    def toggle_pin(self):
        self.is_pinned = not self.is_pinned
        self.root.attributes("-topmost", self.is_pinned)
        self.btn_pin.set_colors(
            fg=self.t["accent"] if self.is_pinned else self.t["text_muted"]
        )

    def open_fullscreen_dashboard(self):
        """Opens or raises the fullscreen production performance dashboard."""
        if (
            hasattr(self, "dash_window")
            and self.dash_window
            and self.dash_window.winfo_exists()
        ):
            self.dash_window.lift()
            self.dash_window.focus_force()
            return
        self.dash_window = GingerDashboardWindow(
            self.root,
            master_db=self.master_db,
            shift_db=self.shift_db,
            state_mgr=self.state_mgr,
            telemetry_core=self.engine,
            theme_mode=self.theme_mode,
            on_theme_change=self.apply_theme,
        )

    def toggle_dashboard(self):
        self.is_dashboard_expanded = not self.is_dashboard_expanded
        cx = self.root.winfo_x()
        cy = self.root.winfo_y()

        if self.is_dashboard_expanded:
            self.dash_frame.pack(fill="x", pady=(8, 0))
            self.btn_dash.set_colors(bg=self.t["btn_primary_bg"], fg="#FFFFFF")
            self.root.geometry(f"{self.win_width}x{self.expanded_height}+{cx}+{cy}")
        else:
            self.dash_frame.pack_forget()
            self.btn_dash.set_colors(bg=self.t["accent_bg"], fg=self.t["accent"])
            self.root.geometry(f"{self.win_width}x{self.normal_height}+{cx}+{cy}")

    def toggle_mini_pill(self):
        self.is_minimized_pill = not self.is_minimized_pill
        cx = self.root.winfo_x()
        cy = self.root.winfo_y()

        if self.is_minimized_pill:
            self.header.pack_forget()
            self.header_sep.pack_forget()
            self.content_container.pack_forget()
            self.footer_sep.pack_forget()
            self.footer.pack_forget()
            self.pill_bar.pack(fill="both", expand=True)
            self.root.geometry(f"{self.pill_width}x{self.pill_height}+{cx}+{cy}")
        else:
            self.pill_bar.pack_forget()
            self.header.pack(fill="x", side="top")
            self.header_sep.pack(fill="x", side="top")
            self.footer_sep.pack(fill="x", side="bottom")
            self.footer.pack(fill="x", side="bottom")
            self.content_container.pack(fill="both", expand=True)
            target_h = (
                self.expanded_height
                if self.is_dashboard_expanded
                else self.normal_height
            )
            self.root.geometry(f"{self.win_width}x{target_h}+{cx}+{cy}")

    def _sync_shift_pause_ui(self):
        """Synchronizes button icon, colors, and shift timer display with current pause state."""
        if not hasattr(self, "btn_pause_shift") or not hasattr(self, "lbl_shift_time"):
            return
        t = self.t
        if self.state_mgr.is_shift_paused:
            self.btn_pause_shift.set_icon("play", tooltip="Resume Shift")
            self.btn_pause_shift.set_colors(
                bg=t["success_bg"], fg=t["success"], hover_bg=t["btn_neutral_hover"], hover_fg=t["success"]
            )
            shift_txt = f"{self._format_hms(self.state_mgr.saved_shift_seconds)}  PAUSED"
            self.lbl_shift_time.config(text=shift_txt, fg=t["warning"])
            self._last_rendered_state["shift_time"] = (shift_txt, t["warning"])
        else:
            self.btn_pause_shift.set_icon("pause", tooltip="Pause Shift")
            self.btn_pause_shift.set_colors(
                bg=t["btn_neutral_bg"], fg=t["warning"], hover_bg=t["btn_neutral_hover"], hover_fg=t["warning"]
            )
            shift_txt = self._format_hms(self.state_mgr.saved_shift_seconds)
            self.lbl_shift_time.config(text=shift_txt, fg=t["text_primary"])
            self._last_rendered_state["shift_time"] = (shift_txt, t["text_primary"])

    def toggle_shift_pause(self):
        """Toggles shift timer pause/resume state."""
        self.state_mgr.is_shift_paused = not self.state_mgr.is_shift_paused
        self.state_mgr.save()
        self._sync_shift_pause_ui()

    def open_clean_dialog(self):
        CleanDateRangeModal(
            self.root,
            state_mgr=self.state_mgr,
            on_clean_callback=self._on_state_updated,
            master_db=self.master_db,
            shift_db=self.shift_db,
            engine=self.engine,
            theme_mode=self.theme_mode,
        )

    def set_temporary_status(self, text, fg_color=None, duration=4.5):
        """Displays a high-priority temporary status notification in the footer."""
        fg_color = fg_color or self.t["accent"]
        self.status_message = text
        self.status_message_color = fg_color
        self.status_message_expire = time.time() + duration
        if hasattr(self, "lbl_active_win"):
            self.lbl_active_win.config(text=text, fg=fg_color)
            self._last_rendered_state["active_win"] = (text, fg_color)

    def trigger_deep_sync(self):
        """Initiates on-demand deep log reconciliation across all Info.*.log files from byte 0."""
        if getattr(self, "_is_syncing", False):
            return
        self._is_syncing = True
        self.set_temporary_status("Syncing Ginger logs...", fg_color=self.t["sky"], duration=15.0)
        if hasattr(self, "btn_sync"):
            self.btn_sync.set_disabled(True)
        threading.Thread(target=self._run_deep_sync_worker, daemon=True).start()

    def _run_deep_sync_worker(self):
        try:
            res = self.engine.deep_sync_logs()
        except Exception as e:
            res = {
                "scanned_files": 0,
                "newly_added": 0,
                "total_maps": 0,
                "error": str(e),
            }
        self.root.after(0, self._on_deep_sync_complete, res)

    def _on_deep_sync_complete(self, res):
        self._is_syncing = False
        if hasattr(self, "btn_sync"):
            self.btn_sync.set_disabled(False)

        self._latest_metrics = self.engine.get_live_metrics()
        self.update_display()
        if (
            hasattr(self, "dash_window")
            and self.dash_window
            and self.dash_window.winfo_exists()
        ):
            self.dash_window.load_cutoff_data(self.dash_window.selected_cutoff_id)

        new_cnt = res.get("newly_added", 0)
        tot = res.get("total_maps", 0)
        scanned = res.get("scanned_files", 0)

        if "error" in res:
            self.set_temporary_status(
                f"Sync error: {res['error'][:40]}", fg_color=self.t["danger"], duration=5.0
            )
        elif new_cnt > 0:
            self.set_temporary_status(
                f"Synced +{new_cnt} new maps ({tot} total)",
                fg_color=self.t["success"],
                duration=5.0,
            )
        else:
            self.set_temporary_status(
                f"Up to date · {tot} maps ({scanned} logs)",
                fg_color=self.t["sky"],
                duration=4.0,
            )

    def prompt_reset(self):
        ans = messagebox.askyesno(
            "Reset Session",
            "Reset live counters and shift timer to 0?\nHistorical dashboard records and Ginger logs stay untouched.",
            parent=self.root,
        )
        if ans:
            if hasattr(self.engine, "fast_forward_offsets"):
                self.engine.fast_forward_offsets()
            self.state_mgr.reset_ui()
            self._on_state_updated()
            self.set_temporary_status(
                "Session counters reset", fg_color=self.t["success"], duration=3.0
            )

    def _on_state_updated(self):
        self._last_rendered_state.clear()
        self._sync_shift_pause_ui()
        self.engine.scan_logs()
        self._latest_metrics = self.engine.get_live_metrics()
        self.update_display()
        if (
            hasattr(self, "dash_window")
            and self.dash_window
            and self.dash_window.winfo_exists()
        ):
            self.dash_window.load_cutoff_data(self.dash_window.selected_cutoff_id)

    def _exit_app(self):
        self.running = False
        self._stop_event.set()
        self.state_mgr.save()
        self.shift_db.save()
        self.master_db.save()
        self.root.destroy()
        sys.exit(0)

    def _background_log_sync(self):
        """Background worker for all disk I/O, Ginger folder discovery, log scanning, and snapshot aggregation."""
        if getattr(self, "_needs_root_discovery", False):
            try:
                discovered = find_ginger_root()
                if discovered and discovered != self.ginger_root:
                    self.ginger_root = discovered
                    self.engine.ginger_root = discovered
                    self.engine.log_dir = os.path.join(discovered, "LOG")
                    self.engine._fast_forward_historical_logs()
            except Exception:
                pass
            self._needs_root_discovery = False

        while self.running and not self._stop_event.is_set():
            try:
                if not getattr(self, "_is_syncing", False):
                    self.engine.scan_logs()
                metrics = self.engine.get_live_metrics()
                open_map = get_open_ginger_processes_and_ids()
                # Pre-resolve user roles on background thread so Tk thread does zero disk/psutil I/O
                for uid, info in open_map.items():
                    info["role"] = resolve_user_role(
                        uid, info.get("title", ""), ginger_root=self.ginger_root
                    )

                dash_rep = None
                dash_cutoffs = None
                dw = getattr(self, "dash_window", None)
                if dw is not None:
                    try:
                        cid = dw.selected_cutoff_id
                        dash_rep = dw.engine.get_cutoff_report(
                            cid, excluded_ranges=None, reset_checkpoint=None
                        )
                        dash_cutoffs = dw.engine.get_available_cutoffs()
                    except Exception:
                        dash_rep = None

                self._data_revision += 1
                self._snapshot_queue.put({
                    "rev": self._data_revision,
                    "metrics": metrics,
                    "open_map": open_map,
                    "dash_rep": dash_rep,
                    "dash_cutoffs": dash_cutoffs,
                })

                now = time.time()
                if now - self._last_save_ts >= 15.0:
                    self._last_save_ts = now
                    self.state_mgr.save()
                    self.shift_db.save()
                    self.master_db.save()
            except Exception:
                pass
            # Adaptive backoff: fast (0.6s) while Ginger is active, relaxed (2.0s) when idle
            poll_wait = 0.6 if (self.is_ginger_foreground or self.dash_window is not None) else 2.0
            self._stop_event.wait(poll_wait)

    def _background_clock_worker(self):
        """
        Daemon thread for foreground-window Win32/psutil checks, 500ms GetLastInputInfo idle polling,
        and active/shift time accumulation. Zero Win32/psutil/disk work on the Tk UI thread.
        """
        last_lii_poll = 0.0
        while self.running and not self._stop_event.is_set():
            try:
                now = time.time()
                dt = max(0.0, now - self.last_tick_time)
                self.last_tick_time = now

                cur_ph_day = get_current_ph_working_day()
                if self.state_mgr.current_ph_day != cur_ph_day:
                    self.state_mgr.current_ph_day = cur_ph_day
                    self.state_mgr.saved_shift_seconds = 0.0
                    self.state_mgr.total_active_seconds = 0.0
                    self.state_mgr.user_active_seconds = {}

                if not self.state_mgr.is_shift_paused:
                    self.state_mgr.saved_shift_seconds += dt

                if now - last_lii_poll >= 0.5:
                    last_lii_poll = now
                    self.input_monitor.poll_drag_activity()

                _hwnd, title, _pid, is_ginger, uid = get_foreground_window_meta()
                self.current_foreground_title = title
                self.is_ginger_foreground = is_ginger
                if is_ginger and uid:
                    self.current_foreground_uid = uid

                is_active = self.input_monitor.is_currently_active(timeout=1.5) and is_ginger
                if is_active:
                    self.state_mgr.total_active_seconds += dt
                    if self.current_foreground_uid:
                        cur_user_sec = self.state_mgr.user_active_seconds.get(
                            self.current_foreground_uid, 0.0
                        )
                        self.state_mgr.user_active_seconds[self.current_foreground_uid] = (
                            cur_user_sec + dt
                        )

                shift_dt = 0.0 if self.state_mgr.is_shift_paused else dt
                active_dt = dt if is_active else 0.0
                if shift_dt > 0.0 or active_dt > 0.0:
                    self.shift_db.accumulate_time(
                        cur_ph_day,
                        active_dt=active_dt,
                        shift_dt=shift_dt,
                        uid=self.current_foreground_uid,
                    )
            except Exception:
                pass
            self._stop_event.wait(0.2 if self.is_ginger_foreground else 0.5)

    def _ui_refresh_tick(self):
        """Gently polls pre-aggregated snapshots from SimpleQueue on the Tk thread (zero blocking I/O)."""
        if not self.running:
            return
        if not self._is_dragging:
            try:
                latest_snap = None
                while True:
                    try:
                        latest_snap = self._snapshot_queue.get_nowait()
                    except queue.Empty:
                        break

                if latest_snap is not None:
                    self._latest_metrics = latest_snap["metrics"]
                    self._latest_open_map = latest_snap["open_map"]
                    dash_rep = latest_snap.get("dash_rep")
                    if (
                        dash_rep is not None
                        and self.dash_window is not None
                        and self.dash_window.winfo_exists()
                        and dash_rep["cutoff_info"]["id"] == self.dash_window.selected_cutoff_id
                        and id(dash_rep) != self._last_dash_rep_id
                    ):
                        self._last_dash_rep_id = id(dash_rep)
                        self.dash_window.apply_report_snapshot(
                            dash_rep, latest_snap.get("dash_cutoffs")
                        )

                self.update_display()
            except Exception:
                pass
        self.root.after(self._ui_poll_ms(), self._ui_refresh_tick)

    def _format_hms(self, sec):
        sec = int(sec)
        h = sec // 3600
        m = (sec % 3600) // 60
        s = sec % 60
        return f"{h:02d}:{m:02d}:{s:02d}"

    def update_display(self):
        t = self.t
        st = self._last_rendered_state
        m = self._latest_metrics

        is_active = (
            self.input_monitor.is_currently_active(timeout=1.5)
            and self.is_ginger_foreground
        )
        if is_active:
            status_val = ("Active", t["success"], t["success_bg"])
        elif self.is_ginger_foreground:
            status_val = ("Idle", t["warning"], t["warning_bg"])
        else:
            status_val = ("Away", t["danger"], t["danger_bg"])

        if st.get("status") != status_val:
            st["status"] = status_val
            s_txt, s_fg, s_bg = status_val
            self.status_pill.config(bg=s_bg)
            self._status_dot_photo = get_photo_icon("dot", size=8, fg=s_fg, master=self.root)
            self.status_dot.config(image=self._status_dot_photo, bg=s_bg)
            self.lbl_status.config(text=s_txt, fg=s_fg, bg=s_bg)

        total_maps = m["total_maps"]
        today_maps = m["today_maps"]
        map_txt = f"{total_maps}  ·  {today_maps} today"
        if st.get("map_txt") != map_txt:
            st["map_txt"] = map_txt
            self.lbl_map_count.config(text=map_txt)

        work_hms = self._format_hms(self.state_mgr.total_active_seconds)
        if st.get("work_hms") != work_hms:
            st["work_hms"] = work_hms
            self.lbl_actual_work.config(text=work_hms)

        if self.state_mgr.is_shift_paused:
            shift_val = (f"{self._format_hms(self.state_mgr.saved_shift_seconds)}  PAUSED", t["warning"])
        else:
            shift_val = (self._format_hms(self.state_mgr.saved_shift_seconds), t["text_primary"])
        if st.get("shift_time") != shift_val:
            st["shift_time"] = shift_val
            self.lbl_shift_time.config(text=shift_val[0], fg=shift_val[1])

        now_ts = time.time()
        if self.status_message and now_ts < self.status_message_expire:
            aw_val = (self.status_message, self.status_message_color)
        else:
            self.status_message = None
            win_disp = self.current_foreground_title
            if len(win_disp) > 48:
                win_disp = win_disp[:45] + "..."
            fg_col = t["accent"] if self.is_ginger_foreground else t["text_muted"]
            aw_val = (win_disp, fg_col)
        if st.get("active_win") != aw_val:
            st["active_win"] = aw_val
            self.lbl_active_win.config(text=aw_val[0], fg=aw_val[1])

        self._render_open_user_rows(self._latest_open_map, m["user_map_counts"])

        if self.is_dashboard_expanded:
            spd_txt = f"{m['avg_min']:.1f} min/map"
            if st.get("dash_spd") != spd_txt:
                st["dash_spd"] = spd_txt
                self.lbl_dash_speed.config(text=spd_txt)

            p_strs = [f"P{p}: {cnt}" for p, cnt in m["projects"].items()]
            prj_txt = "  ·  ".join(p_strs) if p_strs else "—"
            if st.get("dash_prj") != prj_txt:
                st["dash_prj"] = prj_txt
                self.lbl_dash_projects.config(text=prj_txt)

            lat = m["latest_sub"]
            lat_txt = (
                f"Last: {lat.get('task_name', '')[:28]} · {lat.get('user_id', '')} ({lat.get('worktime_seconds', 0)}s)"
                if lat
                else "Last: —"
            )
            if st.get("dash_lat") != lat_txt:
                st["dash_lat"] = lat_txt
                self.lbl_dash_latest.config(text=lat_txt)

        pill_txt = f"{total_maps} maps  ·  {work_hms}"
        if st.get("pill_txt") != pill_txt:
            st["pill_txt"] = pill_txt
            self.lbl_pill_info.config(text=pill_txt)

    def _render_open_user_rows(self, open_ginger_map, user_map_counts):
        """Flicker-free diff-checked in-place updating of open Ginger IDs in Div 2."""
        t = self.t
        ui = self.fonts["ui"]
        mono = self.fonts["mono"]
        current_open_ids = set(open_ginger_map.keys())

        if not current_open_ids:
            if self._last_rendered_state.get("open_count") != 0:
                self._last_rendered_state["open_count"] = 0
                self.lbl_no_active_ids.pack(fill="x")
                self.lbl_active_id_count.config(
                    text="0 open", fg=t["text_muted"], bg=t["bg_elevated"]
                )
            for uid, row_dict in list(self.user_widgets.items()):
                row_dict["frame"].destroy()
                del self.user_widgets[uid]
                self._row_render_cache.pop(uid, None)
            return

        cnt_open = len(current_open_ids)
        if self._last_rendered_state.get("open_count") != cnt_open:
            self._last_rendered_state["open_count"] = cnt_open
            self.lbl_no_active_ids.pack_forget()
            self.lbl_active_id_count.config(
                text=f"{cnt_open} open",
                fg=t["success"],
                bg=t["success_bg"],
            )

        for uid in list(self.user_widgets.keys()):
            if uid not in current_open_ids:
                self.user_widgets[uid]["frame"].destroy()
                del self.user_widgets[uid]
                self._row_render_cache.pop(uid, None)

        shift_str = self._format_hms(self.state_mgr.saved_shift_seconds)
        if self.state_mgr.is_shift_paused:
            shift_str += " P"

        for uid in sorted(current_open_ids):
            u_maps = user_map_counts.get(uid, 0)
            u_work_sec = self.state_mgr.user_active_seconds.get(uid, 0.0)
            work_str = self._format_hms(u_work_sec)

            user_role = open_ginger_map[uid].get("role", "User")
            badge_fg, badge_bg = get_role_badge_colors(user_role, t)
            is_fg = uid == self.current_foreground_uid and self.is_ginger_foreground

            row_key = (user_role, u_maps, work_str, shift_str, is_fg, self.theme_mode)

            if uid in self.user_widgets:
                if self._row_render_cache.get(uid) == row_key:
                    continue
                self._row_render_cache[uid] = row_key
                widgets = self.user_widgets[uid]
                widgets["lbl_badge"].config(text=user_role, fg=badge_fg, bg=badge_bg)
                widgets["lbl_maps"].config(text=f"{u_maps} maps")
                widgets["lbl_work"].config(text=work_str)
                widgets["lbl_shift"].config(text=shift_str)
                widgets["frame"].config(
                    highlightbackground=t["border_focus"] if is_fg else t["border"],
                    highlightthickness=1,
                )
            else:
                row = tk.Frame(
                    self.user_rows_interior,
                    bg=t["bg_elevated"],
                    padx=10,
                    pady=6,
                    highlightthickness=1,
                    highlightbackground=t["border_focus"] if is_fg else t["border"],
                )
                row.pack(fill="x", pady=3)

                f_left = tk.Frame(row, bg=t["bg_elevated"])
                f_left.pack(side="left")

                lbl_id = tk.Label(
                    f_left,
                    text=uid,
                    font=(mono, 8, "bold"),
                    fg=t["text_primary"],
                    bg=t["bg_elevated"],
                )
                lbl_id.pack(side="left")

                lbl_badge = tk.Label(
                    f_left,
                    text=user_role,
                    font=(ui, 7, "bold"),
                    fg=badge_fg,
                    bg=badge_bg,
                    padx=6,
                    pady=1,
                )
                lbl_badge.pack(side="left", padx=6)

                f_right = tk.Frame(row, bg=t["bg_elevated"])
                f_right.pack(side="right")

                lbl_maps = tk.Label(
                    f_right,
                    text=f"{u_maps} maps",
                    font=(mono, 8, "bold"),
                    fg=t["sky"],
                    bg=t["bg_elevated"],
                )
                lbl_maps.pack(side="left", padx=(0, 8))

                lbl_work = tk.Label(
                    f_right,
                    text=work_str,
                    font=(mono, 8),
                    fg=t["text_secondary"],
                    bg=t["bg_elevated"],
                )
                lbl_work.pack(side="left", padx=(0, 8))

                lbl_shift = tk.Label(
                    f_right,
                    text=shift_str,
                    font=(mono, 8),
                    fg=t["text_muted"],
                    bg=t["bg_elevated"],
                )
                lbl_shift.pack(side="left")

                self.user_widgets[uid] = {
                    "frame": row,
                    "f_left": f_left,
                    "f_right": f_right,
                    "lbl_id": lbl_id,
                    "lbl_badge": lbl_badge,
                    "lbl_maps": lbl_maps,
                    "lbl_work": lbl_work,
                    "lbl_shift": lbl_shift,
                }
                self._row_render_cache[uid] = row_key


def main():
    enable_windows_dpi_awareness()
    if getattr(sys, "frozen", False):
        try:
            os.chdir(os.path.dirname(os.path.abspath(sys.executable)))
        except Exception:
            pass
        try:
            mutex = ctypes.windll.kernel32.CreateMutexW(
                None, False, "GingerTrackerSingleInstanceMutex"
            )
            if ctypes.windll.kernel32.GetLastError() == 183:
                try:
                    from tkinter import messagebox as mb

                    mb.showinfo(
                        "Already Running",
                        "Ginger Tracker is already running.",
                    )
                except Exception:
                    pass
                sys.exit(0)
        except Exception:
            pass

    try:
        root = tk.Tk()
        app = GingerCounterProApp(root)
        root.mainloop()
    except Exception as e:
        import traceback

        os.makedirs(DEFAULT_DATA_DIR, exist_ok=True)
        crash_log = os.path.join(DEFAULT_DATA_DIR, "crash.log")
        try:
            with open(crash_log, "a", encoding="utf-8") as f:
                f.write(
                    f"[{datetime.now().isoformat()}] FATAL CRASH IN GINGER TRACKER:\n"
                )
                f.write(traceback.format_exc() + "\n\n")
        except Exception:
            pass
        try:
            from tkinter import messagebox as mb

            mb.showerror(
                "Ginger Tracker Fatal Error",
                f"Ginger Tracker encountered a fatal error:\n\n{str(e)}\n\nLog: {crash_log}",
            )
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
