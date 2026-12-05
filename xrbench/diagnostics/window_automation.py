"""Targeted Win32 window inspection, screenshot, click, and key automation.

Designed for AI agents debugging VR/UEVR games:
- `capture_window_png`: captures a target window's pixels via PrintWindow
  (PW_RENDERFULLCONTENT) even when occluded by other windows, with optional
  coordinate grid overlay so an agent can pick exact click coordinates.
- `click_window`: sends background WM_MOUSEMOVE + WM_LBUTTONDOWN/UP via
  PostMessageW (no focus steal; works on Win32 UI & UEVR ImGui WndProc hooks),
  or foreground SendInput when `foreground=True` is requested.
- `send_key`: sends a named key (insert, escape, enter, b, l, r, f1..f12, etc.)
  via PostMessageW or foreground SendInput.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "numpad0": 0x60,
    "numpad1": 0x61,
    "numpad2": 0x62,
    "numpad3": 0x63,
    "numpad4": 0x64,
    "numpad5": 0x65,
    "numpad6": 0x66,
    "numpad7": 0x67,
    "numpad8": 0x68,
    "numpad9": 0x69,
    "numpad_mul": 0x6A,
    "numpad_add": 0x6B,
    "numpad_sub": 0x6D,
    "numpad_dec": 0x6E,
    "numpad_div": 0x6F,
    "minus": 0xBD,
    "equals": 0xBB,
    "lbracket": 0xDB,
    "rbracket": 0xDD,
    "semicolon": 0xBA,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{chr(c): c for c in range(ord("a"), ord("z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
}

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
PW_RENDERFULLCONTENT = 0x00000002


def resolve_vk(key: str) -> int:
    k = key.strip().lower()
    if k in VK_MAP:
        vk = VK_MAP[k]
        # Letters in Win32 VK are uppercase ASCII
        if ord("a") <= vk <= ord("z"):
            return vk - 32
        return vk
    raise ValueError(f"Unsupported key name: {key!r}")


def _make_lparam(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def find_target_window(
    *,
    title_substr: str | None = None,
    exclude_title_substr: str | None = None,
    pid: int | None = None,
) -> dict[str, Any] | None:
    user32 = ctypes.windll.user32
    matches: list[dict[str, Any]] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        wpid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if pid is not None and int(wpid.value) != int(pid):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(max(1, length + 1))
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if title_substr and title_substr.lower() not in title.lower():
            return True
        if exclude_title_substr and exclude_title_substr.lower() in title.lower():
            return True
        if not title and pid is None:
            return True
        crect = wt.RECT()
        wrect = wt.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(crect))
        user32.GetWindowRect(hwnd, ctypes.byref(wrect))
        cw = crect.right - crect.left
        ch = crect.bottom - crect.top
        minimized = bool(user32.IsIconic(hwnd))
        if (cw <= 0 or ch <= 0) and not minimized:
            return True
        matches.append({
            "hwnd": int(hwnd),
            "pid": int(wpid.value),
            "title": title,
            "client_width": cw,
            "client_height": ch,
            "window_rect": [wrect.left, wrect.top, wrect.right, wrect.bottom],
            "minimized": minimized,
            "area": cw * ch if not minimized else 1,
        })
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if not matches:
        return None
    matches.sort(key=lambda m: m["area"], reverse=True)
    best = matches[0]
    best.pop("area", None)
    return best


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


def capture_window_png(hwnd: int, out_path: Path, *, draw_grid: bool = False) -> dict[str, Any]:
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    wrect = wt.RECT()
    crect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wrect))
    user32.GetClientRect(hwnd, ctypes.byref(crect))
    w = max(1, wrect.right - wrect.left)
    h = max(1, wrect.bottom - wrect.top)

    hdc_win = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old_obj = gdi32.SelectObject(hdc_mem, hbmp)

    try:
        ok = user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
        if not ok:
            gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_win, 0, 0, 0x00CC0020)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        raw = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(hdc_mem, hbmp, 0, h, raw, ctypes.byref(bmi), 0)
        img = Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX", 0, 1).copy()
    finally:
        gdi32.SelectObject(hdc_mem, old_obj)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)

    if draw_grid:
        draw = ImageDraw.Draw(img)
        for i in range(1, 10):
            gx = int(w * i / 10)
            gy = int(h * i / 10)
            draw.line([(gx, 0), (gx, h)], fill=(255, 255, 0), width=1)
            draw.line([(0, gy), (w, gy)], fill=(255, 255, 0), width=1)
            draw.text((gx + 3, 4), f"0.{i}", fill=(255, 255, 0))
            draw.text((4, gy + 3), f"0.{i}", fill=(255, 255, 0))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return {
        "hwnd": int(hwnd),
        "screenshot": str(out_path),
        "width": w,
        "height": h,
        "client_width": crect.right - crect.left,
        "client_height": crect.bottom - crect.top,
        "grid": draw_grid,
    }


def click_window(
    hwnd: int,
    x: float,
    y: float,
    *,
    normalized: bool = False,
    button: str = "left",
    double: bool = False,
    foreground: bool = False,
) -> dict[str, Any]:
    user32 = ctypes.windll.user32
    crect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(crect))
    cw = max(1, crect.right - crect.left)
    ch = max(1, crect.bottom - crect.top)

    cx = int(round(x * cw)) if normalized else int(round(x))
    cy = int(round(y * ch)) if normalized else int(round(y))
    cx = max(0, min(cw - 1, cx))
    cy = max(0, min(ch - 1, cy))

    if foreground:
        pt = wt.POINT(cx, cy)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.08)
        user32.SetCursorPos(pt.x, pt.y)
        time.sleep(0.03)
        down_flag = 0x0002 if button == "left" else 0x0008
        up_flag = 0x0004 if button == "left" else 0x0010
        for _ in range(2 if double else 1):
            user32.mouse_event(down_flag, 0, 0, 0, 0)
            time.sleep(0.04)
            user32.mouse_event(up_flag, 0, 0, 0, 0)
            time.sleep(0.06)
    else:
        lp = _make_lparam(cx, cy)
        down_msg, up_msg, mk = (
            (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON)
            if button == "left"
            else (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON)
        )
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.02)
        for _ in range(2 if double else 1):
            user32.PostMessageW(hwnd, down_msg, mk, lp)
            time.sleep(0.04)
            user32.PostMessageW(hwnd, up_msg, 0, lp)
            time.sleep(0.05)

    return {
        "hwnd": int(hwnd),
        "client_x": cx,
        "client_y": cy,
        "client_size": [cw, ch],
        "button": button,
        "double": double,
        "mode": "foreground_mouse_event" if foreground else "background_postmessage",
    }


def send_key_to_window(hwnd: int, key: str, *, foreground: bool = False) -> dict[str, Any]:
    user32 = ctypes.windll.user32
    vk = resolve_vk(key)
    scan = user32.MapVirtualKeyW(vk, 0)
    if foreground:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.08)
        user32.keybd_event(vk, scan, 0, 0)
        time.sleep(0.04)
        user32.keybd_event(vk, scan, 2, 0)
    else:
        lparam_down = 1 | (scan << 16)
        lparam_up = 1 | (scan << 16) | (1 << 30) | (1 << 31)
        user32.PostMessageW(hwnd, WM_KEYDOWN, vk, lparam_down)
        time.sleep(0.04)
        user32.PostMessageW(hwnd, WM_KEYUP, vk, lparam_up)
    return {
        "hwnd": int(hwnd),
        "key": key,
        "vk": vk,
        "mode": "foreground_keybd_event" if foreground else "background_postmessage",
    }


def release_mouse_clip() -> bool:
    """Immediately release any Win32 ClipCursor lock held by a game window."""
    return bool(ctypes.windll.user32.ClipCursor(None))


def park_game_window_offscreen(game_pid: int) -> dict[str, Any]:
    """Move a game window off-screen (WITHOUT minimizing) so UE4/DXGI keeps rendering
    at full FPS into XRBench Viewer while never stealing desktop space or mouse focus."""
    user32 = ctypes.windll.user32
    SW_SHOWNOACTIVATE = 4
    HWND_BOTTOM = 1
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    SWP_ASYNCWINDOWPOS = 0x4000
    SM_XVIRTUALSCREEN = 76
    SM_CXVIRTUALSCREEN = 78

    game_win = find_target_window(pid=game_pid, exclude_title_substr="OpenXR Simulator")
    if not game_win:
        raise RuntimeError(f"Game window not found for pid={game_pid}")

    hwnd = int(game_win["hwnd"])
    if game_win.get("minimized"):
        user32.ShowWindowAsync(hwnd, SW_SHOWNOACTIVATE)

    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    park_x = int(vx + vw + 400)
    park_y = 80
    user32.SetWindowPos(
        hwnd, HWND_BOTTOM, park_x, park_y, 0, 0,
        SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS,
    )
    release_mouse_clip()
    return {
        "parked": True,
        "hwnd": hwnd,
        "pid": game_pid,
        "title": game_win.get("title"),
        "park_pos": [park_x, park_y],
        "mouse_clip_released": True,
    }


def restore_simulator_window(
    *,
    minimize_game_pid: int | None = None,
    topmost: bool = False,
) -> dict[str, Any]:
    """Un-minimize & bring OpenXR Simulator to front without letting the shared-PID
    game window steal focus or trap the mouse cursor."""
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    SW_SHOWNOACTIVATE = 4
    SW_MINIMIZE = 6
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    HWND_TOP = 0
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_SHOWWINDOW = 0x0040
    SWP_NOACTIVATE = 0x0010
    SWP_ASYNCWINDOWPOS = 0x4000

    sim = find_target_window(title_substr="OpenXR Simulator")
    if not sim:
        raise RuntimeError("OpenXR Simulator window not found")

    sim_hwnd = int(sim["hwnd"])
    release_mouse_clip()

    # Use ShowWindowAsync + SWP_ASYNCWINDOWPOS so we NEVER block if the host game
    # is paused (e.g. bPauseOnFocusLoss=True) and not pumping OpenXR-Simulator's WndProc.
    if sim.get("minimized"):
        user32.ShowWindowAsync(sim_hwnd, SW_RESTORE)
    else:
        user32.ShowWindowAsync(sim_hwnd, SW_SHOWNOACTIVATE)

    z_order = HWND_TOPMOST if topmost else HWND_TOP
    user32.SetWindowPos(
        sim_hwnd, z_order, 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS,
    )
    if not topmost:
        user32.SetWindowPos(
            sim_hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
        )

    game_minimized = False
    if minimize_game_pid is not None:
        game_win = find_target_window(pid=minimize_game_pid, exclude_title_substr="OpenXR Simulator")
        if game_win and not game_win.get("minimized"):
            user32.ShowWindowAsync(int(game_win["hwnd"]), SW_MINIMIZE)
            game_minimized = True

    time.sleep(0.05)
    release_mouse_clip()
    after = find_target_window(title_substr="OpenXR Simulator")
    return {
        "restored": True,
        "sim_hwnd": sim_hwnd,
        "window": after or sim,
        "game_minimized": game_minimized,
        "mouse_clip_released": True,
    }
