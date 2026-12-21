"""Windows monitor enumeration and placement for case screens with desktop inputs."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass


@dataclass(frozen=True)
class Monitor:
    device: str
    left: int
    top: int
    width: int
    height: int
    primary: bool

    @property
    def label(self):
        name = self.device.removeprefix("\\\\.\\").replace("DISPLAY", "Display ")
        suffix = " · Primary" if self.primary else ""
        return f"{name} · {self.width} × {self.height}{suffix}"


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                ("flags", wintypes.DWORD), ("device", wintypes.WCHAR * 32)]


def monitor_list():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), callback_type, wintypes.LPARAM]
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    monitors = []

    @callback_type
    def collect(handle, _dc, _rect, _context):
        info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            bounds = info.monitor
            width, height = bounds.right - bounds.left, bounds.bottom - bounds.top
            if width > 0 and height > 0:
                monitors.append(Monitor(info.device, bounds.left, bounds.top, width, height, bool(info.flags & 1)))
        return True

    if not user32.EnumDisplayMonitors(None, None, collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return sorted(monitors, key=lambda screen: (not screen.primary, screen.device))


def enable_dpi_awareness():
    user32 = ctypes.WinDLL("user32")
    if hasattr(user32, "SetProcessDpiAwarenessContext"):
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # Per-monitor DPI aware v2.


def position_window(window, monitor):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    hwnd = user32.GetAncestor(window.winfo_id(), 2) or window.winfo_id()
    topmost = ctypes.c_void_p(-1)
    show_without_activation = 0x0040 | 0x0010
    if not user32.SetWindowPos(hwnd, topmost, monitor.left, monitor.top, monitor.width,
                               monitor.height, show_without_activation):
        raise ctypes.WinError(ctypes.get_last_error())


class DesktopInstance:
    def __init__(self):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        self.api.CreateEventW.restype = wintypes.HANDLE
        self.api.SetEvent.argtypes = [wintypes.HANDLE]
        self.api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.api.WaitForSingleObject.restype = wintypes.DWORD
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.api.CreateEventW(None, False, False, r"Local\MarsLCDDesktopWindow")
        status = ctypes.get_last_error()
        if not self.handle:
            raise ctypes.WinError(status)
        self.existing = status == 183  # ERROR_ALREADY_EXISTS

    def request_window(self):
        self.api.SetEvent(self.handle)

    def requested(self):
        return self.api.WaitForSingleObject(self.handle, 0) == 0

    def close(self):
        self.api.CloseHandle(self.handle)
