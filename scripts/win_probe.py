#!/usr/bin/env python3
"""List visible top-level windows and optionally capture the screen/window.

Usage:
  win_probe.py list
  win_probe.py shot [out.png] [--window TITLE_SUBSTRING]
"""
import ctypes, ctypes.wintypes as wt, sys, time
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SetProcessDPIAware()

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

def windows():
    out = []
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        out.append((hwnd, buf.value, (rect.left, rect.top, rect.right, rect.bottom), pid.value))
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out

def capture(match=None, out=None):
    from PIL import ImageGrab
    if match:
        hits = [w for w in windows() if match.lower() in w[1].lower()]
        if not hits:
            raise SystemExit(f"no window matching {match!r}")
        hwnd, title, (l, t, r, b), pid = hits[0]
        print(f"capturing hwnd={hwnd} pid={pid} title={title!r} rect={(l,t,r,b)}")
        img = ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)
    else:
        print("capturing full virtual desktop")
        img = ImageGrab.grab(all_screens=True)
    out = Path(out or r"C:\Tools\XRBench\screenshots\shot.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print("saved", out, img.size)

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        for hwnd, title, rect, pid in windows():
            print(f"0x{hwnd:08X} pid={pid:6d} rect={rect} title={title!r}")
    elif cmd == "shot":
        out = sys.argv[2] if len(sys.argv) > 2 else None
        match = None
        if "--window" in sys.argv:
            match = sys.argv[sys.argv.index("--window") + 1]
        capture(match, out)
    else:
        raise SystemExit(__doc__)
