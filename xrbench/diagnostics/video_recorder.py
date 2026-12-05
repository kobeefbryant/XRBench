"""Stereo MP4 video recording for XRBench (ffmpeg window capture + GPU burst-to-MP4)."""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as wt
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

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
_user32.GetWindowRect.argtypes = [wt.HWND, C.POINTER(wt.RECT)]
_user32.GetWindowRect.restype = wt.BOOL
_user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.PostMessageW.restype = wt.BOOL

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101

VIEW_HOTKEYS: dict[str, int] = {
    "both": ord("B"),
    "sbs": ord("B"),
    "left": ord("L"),
    "single": ord("L"),
    "right": ord("R"),
    "fill": ord("F"),
    "reset": 0x24,  # VK_HOME
    "stats": 0x72,  # VK_F3
}


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for cand in (r"D:\ffmpeg\bin\ffmpeg.exe", r"C:\ffmpeg\bin\ffmpeg.exe"):
        if Path(cand).exists():
            return cand
    raise FileNotFoundError("ffmpeg not found in PATH (needed for MP4 stereo video recording)")


def find_openxr_sim_window() -> tuple[int, str, tuple[int, int, int, int]] | None:
    """Locate the OpenXR Simulator preview window: returns (hwnd, title, (l, t, r, b))."""
    hits: list[tuple[int, str, tuple[int, int, int, int]]] = []

    def cb(hwnd, _):
        if not _user32.IsWindowVisible(hwnd):
            return True
        n = _user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = C.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if title.startswith("OpenXR Simulator"):
            rc = wt.RECT()
            _user32.GetWindowRect(hwnd, C.byref(rc))
            hits.append((int(hwnd), title, (rc.left, rc.top, rc.right, rc.bottom)))
        return True

    _user32.EnumWindows(_WNDENUMPROC(cb), 0)
    return hits[0] if hits else None


def send_view_hotkey(mode: str) -> dict[str, Any]:
    """Send a view-mode hotkey (both/sbs, left/single, right, fill, reset, stats) to OpenXR Simulator."""
    key = mode.lower()
    if key not in VIEW_HOTKEYS:
        raise ValueError(f"Unsupported view mode '{mode}'. Choices: {', '.join(sorted(VIEW_HOTKEYS))}")
    win = find_openxr_sim_window()
    if win is None:
        raise RuntimeError("OpenXR Simulator window not found (is an OpenXR session running?)")
    hwnd, title, _ = win
    vk = VIEW_HOTKEYS[key]
    _user32.PostMessageW(hwnd, WM_KEYDOWN, vk, 0)
    _user32.PostMessageW(hwnd, WM_KEYUP, vk, 0)
    return {"hwnd": hwnd, "window_title": title, "mode": key, "vk": vk}


def encode_burst_to_mp4(
    burst_dir: Path | str,
    out_mp4: Path | str,
    *,
    fps: float = 30.0,
    crf: int = 18,
) -> Path:
    """Encode OpenXR-Simulator burst_000.bmp.. frames into an H.264 MP4 stereo video."""
    ffmpeg = find_ffmpeg()
    bdir = Path(burst_dir)
    out = Path(out_mp4)
    out.parent.mkdir(parents=True, exist_ok=True)
    bmps = sorted(bdir.glob("burst_*.bmp"))
    if not bmps:
        raise FileNotFoundError(f"No burst_*.bmp files found in {bdir}")

    pattern = str(bdir / "burst_%03d.bmp")
    cmd = [
        ffmpeg,
        "-y",
        "-framerate",
        str(fps),
        "-i",
        pattern,
        "-vf",
        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(crf),
        "-movflags",
        "+faststart",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg burst encode failed (rc={proc.returncode}): {proc.stderr[-500:]}")
    return out


def record_window_mp4(
    out_mp4: Path | str,
    *,
    window_title: str | None = None,
    duration_sec: float = 10.0,
    fps: int = 30,
    crf: int = 20,
) -> dict[str, Any]:
    """Record the OpenXR Simulator preview window continuously to H.264 MP4 using ffmpeg gdigrab."""
    ffmpeg = find_ffmpeg()
    if window_title is None:
        win = find_openxr_sim_window()
        if win is None:
            raise RuntimeError("OpenXR Simulator window not found (start the game under OpenXR-Simulator first)")
        _, window_title, rect = win
    else:
        rect = None

    out = Path(out_mp4)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "gdigrab",
        "-framerate",
        str(int(fps)),
        "-t",
        str(float(duration_sec)),
        "-i",
        f"title={window_title}",
        "-vf",
        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(int(crf)),
        "-movflags",
        "+faststart",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=int(duration_sec) + 30)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg window record failed (rc={proc.returncode}): {proc.stderr[-600:]}")
    meta = {
        "video": str(out),
        "window_title": window_title,
        "window_rect": rect,
        "duration_sec": duration_sec,
        "fps": fps,
        "bytes": out.stat().st_size if out.exists() else 0,
    }
    (out.with_suffix(".json")).write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta
