#!/usr/bin/env python3
"""Lone Echo II headless closed-loop agent.

Flow: ensure SteamVR -> launch+inject (optional) -> hide dashboard ->
ensure controller roles -> hover/click Continue -> wait for scene ->
capture evidence screenshots.

Examples:
  python scripts/le2_agent.py status --version v62
  python scripts/le2_agent.py run --version v62 --relaunch
  python scripts/le2_agent.py shot --version v62 --label probe
"""
import argparse
import ctypes as C
import ctypes.wintypes as wt
import logging
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
from PIL import Image, ImageFilter, ImageGrab, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deskearth_state as ds

ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = ROOT / "screenshots" / "phase4"
RUN_DIR = ROOT / "run"
GAME_EXE = Path(r"C:\Games\LoneEcho2\bin\win10\loneecho2.exe")
STEAMVR_BIN = Path(r"C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64")
OPENVR = str(STEAMVR_BIN / "openvr_api.dll")
VRCMD = STEAMVR_BIN / "vrcmd.exe"
VRSTARTUP = STEAMVR_BIN / "vrstartup.exe"
REVIVE_MANIFEST = ROOT / "tools" / "Revive-3.2.0" / "Input" / "action_manifest.json"
DLLS = [
    ROOT / "tools" / "Revive-3.2.0" / "LibRevive64.dll",
    ROOT / "tools" / "Revive-gammon" / "GammonRevive64.dll",
    ROOT / "tools" / "ovrhook" / "build" / "Release" / "ovrhook.dll",
]
STEAMVR_SETTINGS = Path(r"C:\Program Files (x86)\Steam\config\steamvr.vrsettings")

# Menuhand pose: the frontend panels sit at eye level in front of the HMD.
# The old pitch-down 45 deg rotation made the pointer ray miss the panel, so
# the no-hands menu never reacted to the trigger; identity points along -Z.
MENU_HAND_POS = (0.0, 1.6, -0.45)
MENU_HAND_ROT = (0.92388, 0.38268, 0.0, 0.0)
# Software keep-alive: 0.12 deg ~= 0.002 rad of head motion every 200 ms plus a
# 2 mm controller drift.  The game pauses when it sees no controller activity;
# a static virtual HMD also makes the runtime look idle.
KEEPALIVE_AMP_DEG = 0.12
KEEPALIVE_PERIOD = 1.1
KEEPALIVE_STEP = 0.2
HAND_DRIFT_M = 0.002
# Loading-screen diagnostics: a genuine level load finishes in ~30 s.  If the
# screen stays put, pulse the trigger (tests the inactivity-pause theory) and
# then take a live minidump so the stuck state is never lost with the process.
STALL_PULSE_AT = (45.0, 100.0)
STALL_DUMP_AT = 60.0
STALL_DIR = ROOT / "run" / "stalls"
WORK_SCRIPTS = Path(r"C:\Games\LE2-CN-Localization\scripts")
ROLE_INVALID = 0xFFFFFFFE
VRApplication_Background = 3
IDX_DISPLAY_ON_DESKTOP = 10
IDX_ROLE_INDEX = 18
IDX_INPUT_AVAILABLE = 42

log = logging.getLogger("le2")


def setup_logging(version):
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.addHandler(sh)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(RUN_DIR / f"le2_agent_{version}.log", encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)


# ---------------------------------------------------------------- shared bridge
class Bridge:
    """Keep the DeskEarth shared state fresh so poses never go stale."""

    def __init__(self):
        self._h, self._ptr, self._st = ds.open_state()
        self._lock = threading.Lock()
        self._payload = ds.default_payload()
        self._hmd_base = {"pos": (0.0, 1.65, 0.0), "yaw": 0.0, "pitch": 0.0}
        self._hand_base = {0: (-0.25, 1.25, -0.45), 1: (0.25, 1.25, -0.45)}
        self._click_lock = threading.Lock()
        self._stop = False
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop:
            with self._lock:
                self._payload.heartbeat_ms = ds.k32.GetTickCount64()
                ds.write_payload(self._st, self._payload)
            time.sleep(0.02)

    def _update(self, fn):
        with self._lock:
            fn(self._payload)

    def set_hand(self, side, pos=None, rot=None, trigger=None, buttons=None):
        idx = 0 if side == "left" else 1
        if pos is not None:
            self._hand_base[idx] = tuple(pos)

        def apply(p):
            if pos is not None:
                p.hands[idx].position[:] = pos
            if rot is not None:
                p.hands[idx].rotation[:] = rot
            if trigger is not None:
                p.inputs[idx].trigger = max(0.0, min(1.0, trigger))
            if buttons is not None:
                p.inputs[idx].buttons = buttons
        self._update(apply)

    def _apply_hmd(self, yaw, pitch):
        pos = self._hmd_base["pos"]
        y = math.radians(yaw) / 2.0
        p = math.radians(pitch) / 2.0
        cy, sy = math.cos(y), math.sin(y)
        cp, sp = math.cos(p), math.sin(p)
        q = (cy * cp, cy * sp, sy * cp, -sy * sp)

        def apply(pl):
            pl.hmd.position[:] = pos
            pl.hmd.rotation[:] = q
        self._update(apply)

    def set_hmd(self, pos=None, yaw=None, pitch=None):
        if pos is not None:
            self._hmd_base["pos"] = tuple(pos)
        if yaw is not None:
            self._hmd_base["yaw"] = float(yaw)
        if pitch is not None:
            self._hmd_base["pitch"] = float(pitch)
        self._apply_hmd(self._hmd_base["yaw"], self._hmd_base["pitch"])

    def keepalive_tick(self, t):
        base = self._hmd_base
        yaw = base["yaw"] + KEEPALIVE_AMP_DEG * math.sin(
            2.0 * math.pi * t / KEEPALIVE_PERIOD)
        pitch = base["pitch"] + KEEPALIVE_AMP_DEG * math.cos(
            2.0 * math.pi * t / (KEEPALIVE_PERIOD * 1.37))
        self._apply_hmd(yaw, pitch)
        if self._click_lock.locked():
            return
        d = HAND_DRIFT_M * math.sin(2.0 * math.pi * t / 2.3)
        hands = dict(self._hand_base)

        def apply(pl):
            for i in (0, 1):
                x, y, z = hands[i]
                pl.hands[i].position[:] = (x + (d if i else -d), y, z)
        self._update(apply)

    def wake_press(self, hold=0.25):
        """Press grip on both hands.

        Pose drift alone does NOT clear the game's controller-inactivity pause
        (verified: 75 s of 2 mm drift + 12 mm nudges left the no-hands menu up),
        so the keep-alive has to emit a real button event.  Grip is used because
        a trigger press would activate whatever the menu pointer hovers.
        """
        with self._click_lock:
            def apply(pl):
                for i in (0, 1):
                    pl.inputs[i].buttons |= ds.BUTTONS["Grip"]
            self._update(apply)
            time.sleep(hold)

            def restore(pl):
                for i in (0, 1):
                    pl.inputs[i].buttons &= ~ds.BUTTONS["Grip"]
            self._update(restore)

    def nudge_hands(self, dist=0.012, hold=0.6):
        """Move both controllers sideways and press grip so the game's
        inactivity check sees real input."""
        hands = dict(self._hand_base)
        with self._click_lock:
            def apply(pl):
                for i in (0, 1):
                    x, y, z = hands[i]
                    pl.hands[i].position[:] = (x + (dist if i else -dist), y, z)
            self._update(apply)
            time.sleep(hold)

            def restore(pl):
                for i in (0, 1):
                    x, y, z = hands[i]
                    pl.hands[i].position[:] = (x, y, z)
            self._update(restore)
        self.wake_press()
        # Grip alone did not clear the paused menu; a left-hand trigger press is
        # the one input the engine also treats as "player is here" without
        # aiming at (and clicking) whatever the right hand points at.
        self.click("left", duration=0.25)

    def click(self, side, duration=0.45):
        buttons = ds.BUTTONS["TriggerClick"] | ds.BUTTONS["TrackpadTouch"]
        with self._click_lock:
            self.set_hand(side, trigger=1.0, buttons=buttons)
            time.sleep(duration)
            self.set_hand(side, trigger=0.0, buttons=0)

    def close(self):
        self._stop = True
        self._thread.join(timeout=2)
        ds.k32.UnmapViewOfFile(self._ptr)
        ds.k32.CloseHandle(self._h)


class KeepAlive:
    """Software HMD/controller keep-alive.

    The game pauses (and the compositor freezes on the last frame) when the
    controllers are inactive; a static virtual HMD also looks idle to the
    runtime.  A 0.002 rad head wobble every 200 ms plus a 2 mm controller drift
    keeps both alive without disturbing aiming or screenshots.
    """

    def __init__(self, bridge):
        self.bridge = bridge
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)

    def _loop(self):
        t0 = time.time()
        while not self._stop.is_set():
            try:
                self.bridge.keepalive_tick(time.time() - t0)
            except Exception:
                pass
            self._stop.wait(KEEPALIVE_STEP)


# ---------------------------------------------------------------- OpenVR system
class VrSystem:
    def __init__(self):
        self.api = C.WinDLL(OPENVR)
        self.api.VR_InitInternal2.restype = C.c_uint32
        self.api.VR_InitInternal2.argtypes = [C.POINTER(C.c_int), C.c_int, C.c_char_p]
        self.api.VR_GetGenericInterface.restype = C.c_void_p
        self.api.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
        self.api.VR_ShutdownInternal.restype = None
        self.api.VR_ShutdownInternal.argtypes = []
        err = C.c_int(0)
        self.api.VR_InitInternal2(C.byref(err), VRApplication_Background, None)
        if err.value:
            raise RuntimeError(f"VR_InitInternal2 error {err.value}")
        err = C.c_int(0)
        self.iface = self.api.VR_GetGenericInterface(b"IVRSystem_026", C.byref(err))
        if not self.iface or err.value:
            self.api.VR_ShutdownInternal()
            raise RuntimeError(f"IVRSystem_026 error {err.value}")
        vtable = C.cast(self.iface, C.POINTER(C.POINTER(C.c_void_p))).contents

        def slot(i, restype, *argtypes):
            return C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(vtable[i])

        self._display = slot(IDX_DISPLAY_ON_DESKTOP, C.c_bool)
        self._role = slot(IDX_ROLE_INDEX, C.c_uint32, C.c_int)
        self._input_available = slot(IDX_INPUT_AVAILABLE, C.c_bool)

        err = C.c_int(0)
        shots = self.api.VR_GetGenericInterface(b"IVRScreenshots_001", C.byref(err))
        self._shot_prefix = None
        self._shot_dir = None
        if shots and not err.value:
            svt = C.cast(shots, C.POINTER(C.POINTER(C.c_void_p))).contents
            self._take_stereo = C.WINFUNCTYPE(
                C.c_int, C.c_void_p, C.POINTER(C.c_uint32), C.c_char_p, C.c_char_p
            )(svt[5])
            self._shot_iface = shots
        else:
            self._take_stereo = None
            log.warning("IVRScreenshots_001 unavailable (err=%s)", err.value)

    def role(self, role):
        return self._role(self.iface, role)

    def roles(self):
        return self.role(1), self.role(2)

    def input_available(self):
        return self._input_available(self.iface)

    def display_on_desktop(self):
        return self._display(self.iface)

    def take_preview(self, timeout=6.0):
        """Capture the compositor's flat preview without touching any window."""
        if self._take_stereo is None:
            return None
        import os
        import uuid
        tag = f"vrshot_{uuid.uuid4().hex[:8]}"
        tmpdir = Path(os.environ.get(
            "LE2_SHOT_DIR",
            r"C:/Games/LE2-CN-Localization/work/route0/vrshots"))
        tmpdir.mkdir(parents=True, exist_ok=True)
        preview = tmpdir / tag
        vrfile = tmpdir / f"{tag}_vr"
        handle = C.c_uint32(0)
        rc = self._take_stereo(self._shot_iface, C.byref(handle),
                               str(preview).encode(), str(vrfile).encode())
        if rc != 0:
            log.warning("TakeStereoScreenshot rc=%s", rc)
            return None
        deadline = time.time() + timeout
        found = None
        while time.time() < deadline:
            for path in (tmpdir / f"{tag}.png", tmpdir / f"{tag}_vr.png", preview, vrfile):
                if path.exists() and path.stat().st_size > 1024:
                    found = path
                    break
            if found:
                break
            time.sleep(0.2)
        if not found:
            log.warning("compositor screenshot file not produced")
            return None
        try:
            img = Image.open(found).copy()
        finally:
            for path in tmpdir.glob(f"{tag}*"):
                try:
                    path.unlink()
                except OSError:
                    pass
        return img

    def close(self):
        self.api.VR_ShutdownInternal()


# ---------------------------------------------------------------- screenshots
def grab(retries=8, delay=0.8):
    """Full-desktop grab. Only used when explicitly requested as a fallback."""
    last = None
    for _ in range(retries):
        try:
            return ImageGrab.grab(all_screens=True)
        except OSError as exc:
            last = exc
            time.sleep(delay)
    raise last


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
_user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, C.c_int, C.c_int, C.c_int,
                                 C.c_int, C.c_uint]
_user32.SetWindowPos.restype = wt.BOOL
_user32.IsIconic.argtypes = [wt.HWND]
_user32.IsIconic.restype = wt.BOOL
SW_MINIMIZE = 6
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
_parked_hwnds = set()


def find_mirror_window():
    hits = []

    def cb(hwnd, _):
        n = _user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = C.create_unicode_buffer(n + 1)
            _user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith("GameViewerPrivate"):
                hits.append(hwnd)
        return True

    _user32.EnumWindows(_WNDENUMPROC(cb), 0)
    return hits[0] if hits else None


def hide_mirror_window(keep_visible=False):
    return enforce_background(keep_visible) > 0


def hide_mirror_soon(seconds, keep_visible=False):
    deadline = time.time() + seconds
    while time.time() < deadline:
        hide_mirror_window(keep_visible)
        time.sleep(0.3)


def _windows_of_pids(pids):
    out = []

    def cb(hwnd, _):
        pid = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if pid.value in pids:
            n = _user32.GetWindowTextLengthW(hwnd)
            buf = C.create_unicode_buffer(n + 1) if n else C.create_unicode_buffer(1)
            if n:
                _user32.GetWindowTextW(hwnd, buf, n + 1)
            cls = C.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, cls, 256)
            rect = wt.RECT()
            _user32.GetWindowRect(hwnd, C.byref(rect))
            out.append(dict(hwnd=hwnd, pid=pid.value, title=buf.value,
                            cls=cls.value, rect=rect,
                            visible=bool(_user32.IsWindowVisible(hwnd))))
        return True

    _user32.EnumWindows(_WNDENUMPROC(cb), 0)
    return out


def enforce_background(keep_mirror_visible=False):
    """Park game windows minimized once; user can restore them from the taskbar.

    Minimizing keeps the taskbar entry (click to restore/topmost) and the game
    keeps rendering; parking each hwnd only once means a manual restore is
    never fought by the guard.
    """
    procs = {name: find_process(name) for name in
             ("loneecho2.exe", "vrcompositor.exe", "vrmonitor.exe", "gameviewerserver.exe")}
    pids = {p.pid for p in procs.values() if p}
    if not pids:
        return 0
    game = procs["loneecho2.exe"]
    acted = 0
    for w in _windows_of_pids(pids):
        if not w["visible"]:
            continue
        hwnd = w["hwnd"]
        title = w["title"] or ""
        r = w["rect"]
        if game and w["pid"] == game.pid:
            if hwnd in _parked_hwnds:
                continue
            if not _user32.IsIconic(hwnd) and r.right - r.left > 50 and r.bottom - r.top > 50:
                _user32.ShowWindow(hwnd, SW_MINIMIZE)
                acted += 1
            _parked_hwnds.add(hwnd)
        elif w["cls"] == "Headset Window":
            if keep_mirror_visible or hwnd in _parked_hwnds:
                continue
            if not _user32.IsIconic(hwnd):
                # Park at the primary origin so a taskbar restore comes back on screen.
                _user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                                     SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
                _user32.ShowWindow(hwnd, SW_MINIMIZE)
                acted += 1
            _parked_hwnds.add(hwnd)
        elif title.startswith("GameViewerPrivate") or title == "VR 视图" \
                or title.startswith("VR View"):
            if not keep_mirror_visible:
                _user32.ShowWindow(hwnd, 0)
                acted += 1
    return acted


class BackgroundGuard(threading.Thread):
    def __init__(self, keep_mirror_visible=False):
        super().__init__(daemon=True)
        self.keep = keep_mirror_visible
        self._stop_event = threading.Event()

    def run(self):
        while not self._stop_event.is_set():
            try:
                enforce_background(self.keep)
            except Exception as exc:
                log.warning("background guard error: %s", exc)
            self._stop_event.wait(0.8)

    def stop(self):
        self._stop_event.set()
        self.join(timeout=2)


def capture_view(vr, allow_desktop=False):
    """Capture the VR compositor preview; no desktop or mirror window involved."""
    for attempt in range(8):
        try:
            img = vr.take_preview()
        except Exception as exc:
            log.warning("compositor capture error: %s", exc)
            img = None
        if img is not None:
            return img
        time.sleep(1.0 if attempt >= 2 else 0.4)
    if allow_desktop:
        log.warning("falling back to full-desktop grab (--desktop-grab)")
        return grab()
    return None


def classify(img):
    g = img.convert("L").resize((480, 270))
    stat = ImageStat.Stat(g)
    mean, std = stat.mean[0], stat.stddev[0]
    hist = g.histogram()
    n = sum(hist)

    def pct(h, total, q):
        acc = 0
        for i, c in enumerate(h):
            acc += c
            if acc >= total * q:
                return i
        return 255

    dark = sum(hist[:25]) / n
    p50, p99 = pct(hist, n, 0.50), pct(hist, n, 0.99)
    # The main menu renders a bright virtual hand in the lower-right corner;
    # the Oculus boot splash and the dashboard desktop view do not.
    right = g.crop((264, 121, 480, 270))
    rhist = right.histogram()
    rn = sum(rhist)
    rb_std = ImageStat.Stat(right).stddev[0]
    rb_p99 = pct(rhist, rn, 0.99)
    rb_bright = sum(rhist[150:]) / rn
    # The boot splashes (Oculus / Ready at Dawn) also render the bright hands in
    # the lower-right corner, so hands alone are not proof of the main menu.
    # The menu is the only screen with the three coloured planet thumbnails in
    # the centre band; splashes are monochrome (saturation ~2.6 vs ~5.1).
    band = img.convert("RGB").crop((int(img.width * 0.2), int(img.height * 0.25),
                                    int(img.width * 0.8), int(img.height * 0.45)))
    band_sat = ImageStat.Stat(band.convert("HSV").getchannel("S")).mean[0]
    bh = band.convert("L").histogram()
    band_bright = sum(bh[120:]) / max(1, sum(bh))
    if p50 == 0:
        # Black loading screen or a bright error dialog on black.
        label = "loading"
    elif mean >= 40 and std < 18 and p99 < 130:
        # Flat gray screen.  The menu without the virtual hands (game paused for
        # controller inactivity) looks almost the same as LOADING BANK; the
        # planet thumbnails in the centre band (saturation/bright band) and the
        # brighter p99 are what separate them.
        if band_sat >= 3.5 and band_bright >= 0.02 and p99 >= 92:
            label = "menu_paused"
        else:
            # Flat gray LOADING BANK screen with a few particles.
            label = "loading"
    elif mean >= 40 and std >= 30 and dark >= 0.15 and p99 >= 150:
        # Bright in-scene views (the lit cabin: mean 46-48, std 43, p99 218,
        # dark 0.37).  The old rules only accepted dark scenes, so a successful
        # load into the cabin was reported as "boot" and counted as a failure.
        label = "scene"
    elif mean >= 40 and p50 >= 40:
        if (rb_std >= 20 and rb_p99 >= 145 and rb_bright >= 0.008
                and band_sat >= 3.5 and band_bright >= 0.025):
            label = "menu"
        else:
            label = "boot"
    elif mean >= 40:
        # Desktop/dashboard view: textured and bright but mostly black.
        label = "boot"
    elif p50 >= 3 and 8 <= mean <= 42 and std <= 45:
        # In-scene views are dark but textured (p50 10-23 in samples).
        label = "scene"
    else:
        label = "unknown"
    return label, dict(mean=mean, std=std, p50=p50, p99=p99, dark=dark,
                       rb_std=rb_std, rb_p99=rb_p99, rb_bright=rb_bright,
                       band_sat=band_sat, band_bright=band_bright)


def snapshot(vr, tag, label, allow_desktop=False):
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    img = capture_view(vr, allow_desktop)
    if img is None:
        raise OSError("VR compositor preview unavailable")
    path = SHOT_DIR / f"{tag}_{label}.png"
    img.save(path)
    kind, stats = classify(img)
    log.info("shot %s (%dx%d) -> %s mean=%.1f std=%.1f p50=%d p99=%d dark=%.2f",
             path.name, img.width, img.height, kind, stats["mean"], stats["std"],
             stats["p50"], stats["p99"], stats["dark"])
    return path, kind


# ---------------------------------------------------------------- processes
def find_process(name):
    for p in psutil.process_iter(["name", "pid"]):
        if (p.info["name"] or "").lower() == name.lower():
            return psutil.Process(p.info["pid"])
    return None


def game_pid():
    p = find_process("loneecho2.exe")
    return p.pid if p else None


def steamvr_pid():
    p = find_process("vrserver.exe")
    return p.pid if p else None


def ensure_steamvr(timeout=90):
    if steamvr_pid():
        log.info("SteamVR already running (vrserver pid=%s)", steamvr_pid())
        return True
    if not VRSTARTUP.exists():
        log.error("vrstartup.exe not found at %s", VRSTARTUP)
        return False
    log.info("starting SteamVR: %s", VRSTARTUP)
    subprocess.Popen([str(VRSTARTUP)], cwd=str(STEAMVR_BIN))
    deadline = time.time() + timeout
    while time.time() < deadline:
        if steamvr_pid():
            log.info("SteamVR up (vrserver pid=%s)", steamvr_pid())
            time.sleep(3)
            return True
        time.sleep(2)
    log.error("SteamVR did not start within %ss", timeout)
    return False


def check_settings():
    try:
        import json
        cfg = json.loads(STEAMVR_SETTINGS.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("cannot read steamvr.vrsettings: %s", exc)
        return
    power = cfg.get("power", {})
    dash = cfg.get("dashboard", {})
    timeout = power.get("turnOffControllersTimeout")
    if timeout != 0:
        log.warning("power.turnOffControllersTimeout=%r (expected 0; idle controllers lose their roles)", timeout)
    if dash.get("autoShowGameTheater"):
        log.warning("dashboard.autoShowGameTheater=true (dashboard may steal input focus)")


def launch_game():
    if game_pid():
        log.info("game already running (pid=%s), attaching", game_pid())
        return True
    for path in [GAME_EXE, *DLLS]:
        if not path.exists():
            log.error("missing file: %s", path)
            return False
    env = os.environ.copy()
    env["REVIVE_ACTION_MANIFEST"] = str(REVIVE_MANIFEST)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    launch_log = open(RUN_DIR / f"le2_launch_{time.strftime('%H%M%S')}.log", "w", encoding="utf-8")
    cmd = [sys.executable, str(ROOT / "scripts" / "inject_multi.py"),
           str(GAME_EXE), *[str(d) for d in DLLS]]
    log.info("launching + injecting: %s", " ".join(Path(c).name for c in cmd))
    subprocess.Popen(cmd, cwd=str(GAME_EXE.parent), env=env, stdout=launch_log,
                     stderr=subprocess.STDOUT)
    deadline = time.time() + 60
    while time.time() < deadline:
        if game_pid():
            log.info("game pid=%s, waiting for init", game_pid())
            return True
        time.sleep(1)
    log.error("game process did not appear")
    return False


def relaunch_game():
    p = find_process("loneecho2.exe")
    if p:
        log.info("terminating existing game pid=%s (--relaunch)", p.pid)
        try:
            p.terminate()
            p.wait(timeout=15)
        except psutil.TimeoutExpired:
            p.kill()
        time.sleep(2)
    return launch_game()


# ---------------------------------------------------------------- VR actions
def hide_dashboard(vr, tries=3):
    for _ in range(tries):
        if vr.input_available():
            return True
        subprocess.run([str(VRCMD), "--hidedashboard"], capture_output=True,
                       timeout=15, check=False)
        time.sleep(1.2)
    ok = vr.input_available()
    if not ok:
        log.warning("input focus still false after hiding dashboard")
    return ok


def ensure_roles(bridge, vr, tries=3):
    for attempt in range(1, tries + 1):
        left, right = vr.roles()
        bad = [side for side, val in (("left", left), ("right", right)) if val >= ROLE_INVALID]
        if not bad:
            return True
        log.warning("attempt %d: missing controller roles %s (left=%s right=%s)",
                    attempt, bad, left, right)
        for side in bad:
            bridge.click(side, duration=0.35)
            time.sleep(0.6)
        time.sleep(0.6)
    left, right = vr.roles()
    log.error("roles not restored (left=%s right=%s)", left, right)
    return False


def click_continue(bridge, keep_pose=False):
    bridge.set_hand("right", pos=MENU_HAND_POS, rot=MENU_HAND_ROT)
    time.sleep(1.3)
    bridge.click("right", duration=0.5)
    time.sleep(0.8)
    if not keep_pose:
        bridge.set_hand("right")
    log.info("hover+trigger done at %s%s", MENU_HAND_POS,
             " (pose kept)" if keep_pose else "")


def dump_stall(tag):
    """Live minidump + per-thread CPU of a stuck game, so a closed process does
    not take the only evidence with it."""
    pid = game_pid()
    if pid is None:
        return
    STALL_DIR.mkdir(parents=True, exist_ok=True)
    path = STALL_DIR / ("stall_%s_%s.dmp" % (tag, time.strftime("%H%M%S")))
    try:
        subprocess.run([sys.executable, str(WORK_SCRIPTS / "dump_live.py"),
                        str(pid), str(path)], timeout=180, capture_output=True,
                       text=True, errors="replace")
        log.info("stall dump -> %s", path)
    except Exception as exc:
        log.warning("stall dump failed: %s", exc)
    try:
        r = subprocess.run([sys.executable, str(WORK_SCRIPTS / "thread_cpu.py"),
                            str(pid), "5"], timeout=90, capture_output=True,
                           text=True, errors="replace")
        for line in (r.stdout or "").splitlines()[:14]:
            log.info("  threadcpu %s", line)
    except Exception as exc:
        log.warning("thread cpu probe failed: %s", exc)


# ---------------------------------------------------------------- closed loop
def wait_for_scene(bridge, vr, timeout, allow_desktop=False):
    """Return "scene", "timeout" or "inconclusive" (menu frozen without hands)."""
    deadline = time.time() + timeout
    last_log = 0.0
    last_click = time.time()
    paused_total = 0.0
    paused_nudges = 0
    loading_since = None
    pulses = 0
    dumped = False
    while time.time() < deadline:
        time.sleep(3)
        hide_mirror_window()
        if game_pid() is None:
            log.error("game process exited while waiting for the scene")
            return "timeout"
        if not vr.input_available():
            hide_dashboard(vr, tries=2)
        left, right = vr.roles()
        if left >= ROLE_INVALID or right >= ROLE_INVALID:
            ensure_roles(bridge, vr)
        try:
            img = capture_view(vr, allow_desktop)
        except OSError as exc:
            log.warning("capture failed during scene wait: %s", exc)
            continue
        if img is None:
            log.warning("compositor preview unavailable during scene wait")
            continue
        kind, stats = classify(img)
        if kind == "scene":
            log.info("scene detected mean=%.1f p50=%d dark=%.2f",
                     stats["mean"], stats["p50"], stats["dark"])
            return "scene"
        if kind == "menu_paused":
            # The frozen no-hands menu flickers between "menu_paused" and
            # "loading" samples, so accumulate rather than requiring an
            # uninterrupted run; otherwise a dead menu eats the whole timeout.
            paused_total += 3.0
            if paused_nudges < 4 and paused_total >= 15.0 * (paused_nudges + 1):
                paused_nudges += 1
                log.info("menu paused (no hands) %.0fs - nudge %d",
                         paused_total, paused_nudges)
                bridge.nudge_hands()
            if paused_total >= 30.0 and time.time() - last_click >= 10:
                log.info("menu paused %.0fs total - clicking Continue again",
                         paused_total)
                click_continue(bridge, keep_pose=True)
                last_click = time.time()
            if paused_total >= 60.0:
                log.warning("menu paused for %.0fs total (controllers inactive)",
                            paused_total)
                return "inconclusive"
        else:
            paused_total = max(0.0, paused_total - 3.0)
        if kind == "loading":
            if loading_since is None:
                loading_since = time.time()
            held = time.time() - loading_since
            if pulses < len(STALL_PULSE_AT) and held >= STALL_PULSE_AT[pulses]:
                pulses += 1
                log.info("loading held %.0fs - grip wake pulse (probe %d)", held, pulses)
                bridge.wake_press()
            if held >= STALL_DUMP_AT and not dumped:
                dumped = True
                log.warning("loading held %.0fs - capturing stall dump", held)
                dump_stall("stall")
        else:
            loading_since = None
        if kind == "menu" and time.time() - last_click >= 10:
            # A real menu still on screen means the previous press did not land
            # (e.g. it was fired during the boot splash). Press again.
            log.info("menu still up; pressing continue again")
            click_continue(bridge)
            last_click = time.time()
        if time.time() - last_log >= 9:
            log.info("waiting: screen=%s mean=%.1f std=%.1f p50=%d",
                     kind, stats["mean"], stats["std"], stats["p50"])
            last_log = time.time()
    return "timeout"


def capture_evidence(bridge, vr, version, allow_desktop=False):
    shots = []

    def snap(suffix):
        time.sleep(1.2)
        hide_mirror_window()
        try:
            path, kind = snapshot(vr, f"{version}_{suffix}", "ev", allow_desktop)
        except OSError as exc:
            log.warning("evidence shot %s failed: %s", suffix, exc)
            return
        shots.append((path, kind))

    bridge.set_hmd(pos=(0.0, 1.65, 0.0), yaw=0)
    snap("scene")
    bridge.set_hmd(yaw=25)
    snap("head_yaw25")
    bridge.set_hmd(pos=(0.0, 1.65, -1.5))
    snap("hmd_forward")
    bridge.set_hmd(pos=(0.0, 1.65, 0.0), yaw=0)
    snap("hmd_restored")
    return shots


def cmd_run(args):
    if not ensure_steamvr():
        return 1
    check_settings()
    if args.relaunch:
        if not relaunch_game():
            return 1
    elif not launch_game():
        return 1
    guard = BackgroundGuard(args.keep_mirror_visible)
    guard.start()
    hide_mirror_soon(8, args.keep_mirror_visible)

    bridge = Bridge()
    keepalive = KeepAlive(bridge)
    keepalive.start()
    vr = None
    try:
        for _ in range(20):
            try:
                vr = VrSystem()
                break
            except RuntimeError as exc:
                log.warning("OpenVR init retry: %s", exc)
                time.sleep(3)
        if vr is None:
            log.error("OpenVR did not become available")
            return 1

        log.info("game pid=%s roles=%s focus=%s desktop=%s", game_pid(), vr.roles(),
                 vr.input_available(), vr.display_on_desktop())

        success = False
        inconclusive = 0
        for attempt in range(1, args.attempts + 1):
            hide_mirror_window(args.keep_mirror_visible)
            if game_pid() is None:
                log.error("game process exited (game_down)")
                try:
                    snapshot(vr, f"{args.version}_game_down", "final", args.desktop_grab)
                except OSError:
                    pass
                return 1
            hide_dashboard(vr)
            if not ensure_roles(bridge, vr):
                hide_dashboard(vr)
                continue
            img = capture_view(vr, args.desktop_grab)
            if img is None:
                log.error("cannot capture the VR view (compositor preview failed)")
                return 1
            kind, stats = classify(img)
            log.info("attempt %d start: screen=%s mean=%.1f std=%.1f p50=%d",
                     attempt, kind, stats["mean"], stats["std"], stats["p50"])
            if kind == "scene":
                success = True
                break
            # Let a real menu settle before aiming; a gray loading screen will
            # not match the menu signature and we keep polling.
            settle_deadline = time.time() + args.menu_wait
            last_nudge = 0.0
            paused_since = None
            clicked_in_menu = False
            while time.time() < settle_deadline:
                if kind in ("menu", "scene"):
                    break
                if kind == "menu_paused":
                    if paused_since is None:
                        paused_since = time.time()
                    if time.time() - paused_since >= 14:
                        # The "no hands" menu also ignores nudges that keep the
                        # right hand at y=1.25.  Raising it to the menu pose and
                        # pressing the trigger is what the manual gamepad path
                        # does; without it every such trial ends INCONCLUSIVE.
                        log.info("menu paused for %.0fs; clicking Continue at the menu pose",
                                 time.time() - paused_since)
                        click_continue(bridge, keep_pose=True)
                        clicked_in_menu = True
                        break
                    elif time.time() - last_nudge >= 8:
                        log.info("menu paused (no hands); nudging controllers")
                        bridge.nudge_hands()
                        last_nudge = time.time()
                else:
                    paused_since = None
                time.sleep(4)
                hide_mirror_window(args.keep_mirror_visible)
                if game_pid() is None:
                    log.error("game process exited during menu wait (game_down)")
                    return 1
                hide_dashboard(vr, tries=1)
                img = capture_view(vr, args.desktop_grab)
                if img is None:
                    continue
                kind, stats = classify(img)
            if clicked_in_menu:
                # The no-hands branch already pressed Continue; from here the
                # screen is loading, so give it the full scene timeout instead
                # of falling out of the menu wait and calling it a stall.
                result = wait_for_scene(bridge, vr, args.scene_timeout, args.desktop_grab)
                if result == "scene":
                    success = True
                    break
                if result == "inconclusive":
                    inconclusive += 1
                    log.warning("attempt %d INCONCLUSIVE: menu paused (controllers "
                                "inactive)", attempt)
                    continue
                log.warning("attempt %d did not reach the scene", attempt)
                continue
            if kind == "scene":
                success = True
                break
            if kind == "menu_paused":
                inconclusive += 1
                log.warning("attempt %d INCONCLUSIVE: menu up but controllers "
                            "inactive (no hands)", attempt)
                continue
            if kind != "menu":
                log.info("menu not ready (screen=%s), no click this round", kind)
                continue
            snapshot(vr, f"{args.version}_attempt{attempt}_menu", "pre", args.desktop_grab)
            settle = float(os.environ.get("LE2_MENU_SETTLE", "0") or 0)
            if settle > 0:
                log.info("settling %.1fs before continue", settle)
                time.sleep(settle)
            click_continue(bridge)
            result = wait_for_scene(bridge, vr, args.scene_timeout, args.desktop_grab)
            if result == "scene":
                success = True
                break
            if result == "inconclusive":
                inconclusive += 1
                log.warning("attempt %d INCONCLUSIVE: menu paused (controllers "
                            "inactive)", attempt)
                continue
            log.warning("attempt %d did not reach the scene", attempt)

        if not success:
            if game_pid() is None:
                log.error("closed loop FAILED: game exited (game_down)")
                return 1
            try:
                path, kind = snapshot(vr, f"{args.version}_failed", "final", args.desktop_grab)
            except OSError:
                path, kind = None, "?"
            if inconclusive and kind not in ("loading", "boot"):
                log.error("closed loop INCONCLUSIVE: menu paused (controllers "
                          "inactive) in %d attempt(s); last screen=%s (%s)",
                          inconclusive, kind, path)
                return 3
            log.error("closed loop FAILED, last screen=%s (%s)", kind, path)
            return 1

        hide_dashboard(vr)
        hide_mirror_window(args.keep_mirror_visible)
        shots = capture_evidence(bridge, vr, args.version, args.desktop_grab)
        log.info("closed loop OK; %d evidence shots", len(shots))
        for path, kind in shots:
            log.info("  %s [%s]", path, kind)
        return 0
    finally:
        keepalive.stop()
        if vr is not None:
            vr.close()
        bridge.close()
        guard.stop()


def cmd_status(args):
    pid = game_pid()
    log.info("SteamVR vrserver=%s game=%s", steamvr_pid(), pid)
    check_settings()
    vr = None
    try:
        vr = VrSystem()
        hide_mirror_window(args.keep_mirror_visible)
        log.info("roles left=%s right=%s input_focus=%s display_on_desktop=%s",
                 vr.role(1), vr.role(2), vr.input_available(), vr.display_on_desktop())
        path, kind = snapshot(vr, f"{args.version}_status", "probe", args.desktop_grab)
        log.info("screen=%s shot=%s", kind, path)
        return 0
    except RuntimeError as exc:
        log.error("%s", exc)
        return 1
    except OSError as exc:
        log.error("capture failed: %s", exc)
        return 1
    finally:
        if vr is not None:
            vr.close()


def cmd_shot(args):
    vr = None
    try:
        vr = VrSystem()
        hide_mirror_window(args.keep_mirror_visible)
        path, kind = snapshot(vr, f"{args.version}_{args.label}", "shot", args.desktop_grab)
        log.info("screen=%s path=%s", kind, path)
        return 0
    except (RuntimeError, OSError) as exc:
        log.error("%s", exc)
        return 1
    finally:
        if vr is not None:
            vr.close()


def cmd_launch(args):
    if not ensure_steamvr():
        return 1
    check_settings()
    if args.relaunch:
        ok = relaunch_game()
    else:
        ok = launch_game()
    if not ok:
        return 1
    guard_cmd = [sys.executable, str(Path(__file__).resolve()), "guard",
                 "--version", args.version]
    if args.keep_mirror_visible:
        guard_cmd.append("--keep-mirror-visible")
    subprocess.Popen(guard_cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=0x08000000)
    hide_mirror_soon(args.hide_seconds, args.keep_mirror_visible)
    log.info("game pid=%s; background guard active", game_pid())
    return 0


def cmd_guard(args):
    k32 = C.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [C.c_void_p, wt.BOOL, wt.LPCWSTR]
    C.set_last_error(0)
    k32.CreateMutexW(None, False, "Local\\LE2AgentBackgroundGuard")
    if C.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        log.info("background guard already running")
        return 0
    log.info("background guard started (game pid=%s)", game_pid())
    try:
        idle = 0
        while idle < 40:  # exit ~20s after the game goes away
            acted = enforce_background(args.keep_mirror_visible)
            if game_pid() is None:
                idle += 1
            else:
                idle = 0
            time.sleep(0.5)
    finally:
        log.info("background guard exit")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["run", "status", "shot", "launch", "guard"])
    ap.add_argument("--version", default="v62")
    ap.add_argument("--label", default="probe")
    ap.add_argument("--relaunch", action="store_true", help="terminate a running game first")
    ap.add_argument("--attempts", type=int, default=3)
    ap.add_argument("--menu-wait", type=float, default=180.0)
    ap.add_argument("--scene-timeout", type=float, default=90.0)
    ap.add_argument("--keep-mirror-visible", action="store_true",
                    help="do not hide the SteamVR mirror window")
    ap.add_argument("--desktop-grab", action="store_true",
                    help="fallback to full-desktop screenshots if compositor capture fails")
    ap.add_argument("--hide-seconds", type=float, default=10.0,
                    help="how long to keep polling/hiding the mirror after launch")
    args = ap.parse_args()
    setup_logging(args.version)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "launch":
        return cmd_launch(args)
    if args.command == "guard":
        return cmd_guard(args)
    return cmd_shot(args)


if __name__ == "__main__":
    raise SystemExit(main())
