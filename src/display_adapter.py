"""
Ginger Tracker — Hardware-Aware Display, DPI, Refresh-Rate & Native DWM Adapter.

Provides:
- Per-Monitor V2 DPI Awareness (SetProcessDpiAwarenessContext / SetProcessDpiAwareness(2))
- Real-time active monitor inspection via Win32 ctypes:
  - MonitorFromWindow + GetMonitorInfoW (rcWork excluding taskbar, device name)
  - EnumDisplaySettingsW (dmDisplayFrequency -> adaptive frame_ms)
  - GetDpiForWindow (real DPI scale factor)
- Polling-rate-independent native Win32 DWM dragging & resizing (WM_NCLBUTTONDOWN)
- Monitor work-area clamping helpers
"""

import sys
import ctypes
from ctypes import wintypes

WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
HTBOTTOMRIGHT = 17
GA_ROOT = 2
MONITOR_DEFAULTTONEAREST = 2
ENUM_CURRENT_SETTINGS = -1
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class _DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", ctypes.c_long),
        ("dmPositionY", ctypes.c_long),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


def enable_per_monitor_v2_dpi():
    """Enables Per-Monitor V2 DPI Awareness before tk.Tk() initializes, with clean fallbacks."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def get_top_hwnd(tk_win):
    """Returns the true Win32 top-level HWND for a Tk or Toplevel window."""
    if sys.platform != "win32" or tk_win is None:
        return 0
    try:
        raw_id = tk_win.winfo_id()
        user32 = ctypes.windll.user32
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetAncestor.restype = ctypes.c_void_p
        root_hwnd = user32.GetAncestor(ctypes.c_void_p(raw_id), GA_ROOT)
        return int(root_hwnd) if root_hwnd else int(raw_id)
    except Exception:
        try:
            return int(tk_win.winfo_id())
        except Exception:
            return 0


def get_monitor_metrics(tk_win=None):
    """
    Queries the active monitor's real-time hardware specs via Win32 ctypes:
    - hmonitor: HMONITOR handle (used to detect cross-monitor moves)
    - hz: native display refresh rate (e.g. 60, 144, 240, 360)
    - frame_ms: native frame interval max(4, int(1000 / hz))
    - dpi: window DPI (e.g. 96, 120, 144, 192)
    - scale: DPI scale factor (dpi / 96.0)
    - work_area: (left, top, right, bottom) excluding taskbar
    - device: monitor device name
    """
    default = {
        "hmonitor": 0,
        "hz": 60,
        "frame_ms": 16,
        "dpi": 96,
        "scale": 1.0,
        "work_area": (0, 0, 1920, 1040),
        "device": "PRIMARY",
    }
    if sys.platform != "win32":
        return default

    try:
        user32 = ctypes.windll.user32
        hwnd = get_top_hwnd(tk_win) if tk_win is not None else 0

        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        hmon = user32.MonitorFromWindow(ctypes.c_void_p(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return default

        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        work_area = default["work_area"]
        device = ""
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFOEXW)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        if user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            work_area = (
                int(mi.rcWork.left),
                int(mi.rcWork.top),
                int(mi.rcWork.right),
                int(mi.rcWork.bottom),
            )
            device = mi.szDevice

        hz = 60
        try:
            dm = _DEVMODEW()
            dm.dmSize = ctypes.sizeof(_DEVMODEW)
            user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DEVMODEW)]
            user32.EnumDisplaySettingsW.restype = wintypes.BOOL
            if user32.EnumDisplaySettingsW(device or None, ENUM_CURRENT_SETTINGS & 0xFFFFFFFF, ctypes.byref(dm)):
                if dm.dmDisplayFrequency and 24 <= dm.dmDisplayFrequency <= 1000:
                    hz = int(dm.dmDisplayFrequency)
        except Exception:
            hz = 60

        dpi = 96
        try:
            if hwnd:
                user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
                user32.GetDpiForWindow.restype = ctypes.c_uint
                d_val = int(user32.GetDpiForWindow(ctypes.c_void_p(hwnd)))
                if 72 <= d_val <= 480:
                    dpi = d_val
        except Exception:
            dpi = 96

        frame_ms = max(4, int(1000 / max(1, hz)))
        return {
            "hmonitor": int(hmon),
            "hz": hz,
            "frame_ms": frame_ms,
            "dpi": dpi,
            "scale": round(dpi / 96.0, 2),
            "work_area": work_area,
            "device": device or "PRIMARY",
        }
    except Exception:
        return default


def clamp_to_work_area(x, y, w, h, work_area):
    """Clamps window coordinates (x, y) so (w, h) stays cleanly inside the monitor's rcWork bounds."""
    left, top, right, bottom = work_area
    max_x = max(left, right - w)
    max_y = max(top, bottom - h)
    nx = max(left, min(int(x), max_x))
    ny = max(top, min(int(y), max_y))
    return nx, ny
