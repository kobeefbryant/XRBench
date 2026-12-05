"""Generic background window guard for non-intrusive VR testing.

Minimizes game & Headset Window once (preserving taskbar restore) and hides
redundant SteamVR mirror windows. Never moves windows off-screen.
"""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as wt
import threading
import time
from typing import Iterable

import psutil

_user32 = C.WinDLL("user32", use_last_error=True)
_WNDENUMPROC = C.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
_user32.EnumWindows.restype = wt.BOOL
_user32.GetWindowTextLengthW.argtypes = [wt.HWND]
_user32.GetWindowTextLengthW.restype = C.c_int
_user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, C.c_int]
_user32.GetWindowTextW.restype = C.c_int
_user32.IsWindowVisible.argtypes = [wt.HWND]
_user32.IsWindowVisible.restype = wt.BOOL
_user32.ShowWindow.argtypes = [wt.HWND, C.c_int]
_user32.ShowWindow.restype = wt.BOOL
_user32.GetWindowRect.argtypes = [wt.HWND, C.POINTER(wt.RECT)]
_user32.GetWindowRect.restype = wt.BOOL
_user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, C.c_int]
_user32.GetClassNameW.restype = C.c_int
_user32.GetWindowThreadProcessId.argtypes = [wt.HWND, C.POINTER(wt.DWORD)]
_user32.GetWindowThreadProcessId.restype = wt.DWORD
_user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, C.c_int, C.c_int, C.c_int, C.c_int, C.c_uint]
_user32.SetWindowPos.restype = wt.BOOL
_user32.IsIconic.argtypes = [wt.HWND]
_user32.IsIconic.restype = wt.BOOL

SW_HIDE = 0
SW_MINIMIZE = 6
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


def _pids_by_names(names: Iterable[str]) -> dict[int, str]:
    targets = {n.lower() for n in names if n}
    out: dict[int, str] = {}
    for p in psutil.process_iter(["name"]):
        nm = (p.info["name"] or "").lower()
        if nm in targets:
            out[p.pid] = nm
    return out


def enforce_background(
    process_names: Iterable[str],
    *,
    parked_hwnds: set[int] | None = None,
    keep_mirror_visible: bool = False,
) -> int:
    """Park windows belonging to target game/VR processes minimized once."""
    if parked_hwnds is None:
        parked_hwnds = set()
    names = list(process_names) + ["vrcompositor.exe", "vrmonitor.exe"]
    pid_map = _pids_by_names(names)
    if not pid_map:
        return 0
    acted = 0

    def cb(hwnd, _):
        nonlocal acted
        pid = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
        proc_name = pid_map.get(pid.value)
        if not proc_name or not _user32.IsWindowVisible(hwnd):
            return True
        n = _user32.GetWindowTextLengthW(hwnd)
        buf = C.create_unicode_buffer(n + 1) if n else C.create_unicode_buffer(1)
        if n:
            _user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        cls_buf = C.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls_buf, 256)
        cls = cls_buf.value
        rect = wt.RECT()
        _user32.GetWindowRect(hwnd, C.byref(rect))

        if cls == "Headset Window":
            if keep_mirror_visible or hwnd in parked_hwnds:
                return True
            if not _user32.IsIconic(hwnd):
                _user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
                _user32.ShowWindow(hwnd, SW_MINIMIZE)
                acted += 1
            parked_hwnds.add(hwnd)
        elif title == "VR 视图" or title.startswith("VR View") or title.startswith("GameViewerPrivate"):
            if not keep_mirror_visible:
                _user32.ShowWindow(hwnd, SW_HIDE)
                acted += 1
        elif proc_name not in ("vrcompositor.exe", "vrmonitor.exe"):
            if hwnd in parked_hwnds:
                return True
            if not _user32.IsIconic(hwnd) and (rect.right - rect.left) > 80 and (rect.bottom - rect.top) > 80:
                _user32.ShowWindow(hwnd, SW_MINIMIZE)
                acted += 1
            parked_hwnds.add(hwnd)
        return True

    _user32.EnumWindows(_WNDENUMPROC(cb), 0)
    return acted


class BackgroundWindowGuard(threading.Thread):
    def __init__(self, process_names: Iterable[str], keep_mirror_visible: bool = False) -> None:
        super().__init__(daemon=True)
        self.process_names = list(process_names)
        self.keep_mirror_visible = keep_mirror_visible
        self.parked_hwnds: set[int] = set()
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                enforce_background(
                    self.process_names,
                    parked_hwnds=self.parked_hwnds,
                    keep_mirror_visible=self.keep_mirror_visible,
                )
            except Exception:
                pass
            self._stop.wait(0.8)

    def stop(self) -> None:
        self._stop.set()
        self.join(timeout=2.0)
