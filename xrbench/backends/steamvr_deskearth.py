"""SteamVR + DeskEarth virtual HMD backend (OpenVR / Revive games).

Refactored from the original Lone Echo II scripts so any OpenVR or Oculus/Revive
game can drive the DeskEarth shared-memory HMD & controllers and capture both
single-eye preview and side-by-side stereo screenshots via ``IVRScreenshots_001``.
"""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as wt
import json
import math
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import psutil
from PIL import Image

from xrbench.backends.base import VRBackend
from xrbench.config import GameProfile, default_vars

MAP_NAME = r"Local\DesktopEarthVRSharedStateV1"
FILE_MAP_ALL_ACCESS = 0xF001F
MAGIC = 0x52564544
FLAG_BRIDGE = 1
FLAG_CONTROLLER = 2

BUTTONS = {
    "TriggerClick": 1,
    "Grip": 2,
    "ApplicationMenu": 4,
    "System": 8,
    "TrackpadTouch": 16,
    "TrackpadClick": 32,
    "A": 64,
    "X": 128,
    "Y": 256,
}

VRApplication_Background = 3
IDX_DISPLAY_ON_DESKTOP = 10
IDX_ROLE_INDEX = 18
IDX_INPUT_AVAILABLE = 42


class _Pose(C.Structure):
    _fields_ = [("position", C.c_double * 3), ("rotation", C.c_double * 4)]


class _ControllerInput(C.Structure):
    _fields_ = [
        ("trigger", C.c_float),
        ("trackpad_x", C.c_float),
        ("trackpad_y", C.c_float),
        ("buttons", C.c_uint32),
    ]


class _SharedPayload(C.Structure):
    _fields_ = [
        ("heartbeat_ms", C.c_uint64),
        ("bridge_pid", C.c_uint32),
        ("flags", C.c_uint32),
        ("controller_kind", C.c_uint32),
        ("navigation_mode", C.c_uint32),
        ("controller_name", C.c_char * 128),
        ("hmd", _Pose),
        ("hands", _Pose * 2),
        ("inputs", _ControllerInput * 2),
    ]


class _SharedState(C.Structure):
    _fields_ = [
        ("magic", C.c_uint32),
        ("version_major", C.c_uint16),
        ("version_minor", C.c_uint16),
        ("struct_size", C.c_uint32),
        ("sequence", C.c_long),
        ("payload", _SharedPayload),
    ]


_k32 = C.WinDLL("kernel32", use_last_error=True)
_k32.OpenFileMappingW.restype = wt.HANDLE
_k32.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
_k32.MapViewOfFile.restype = C.c_void_p
_k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, C.c_size_t]
_k32.UnmapViewOfFile.argtypes = [C.c_void_p]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.GetTickCount64.restype = C.c_ulonglong
_k32.GetTickCount64.argtypes = []


def _euler_to_quat(yaw_deg: float, pitch_deg: float, roll_deg: float = 0.0) -> tuple[float, float, float, float]:
    y = math.radians(yaw_deg) * 0.5
    p = math.radians(pitch_deg) * 0.5
    r = math.radians(roll_deg) * 0.5
    cy, sy = math.cos(y), math.sin(y)
    cp, sp = math.cos(p), math.sin(p)
    cr, sr = math.cos(r), math.sin(r)
    w = cr * cp * cy + sr * sp * sy
    x = cr * sp * cy + sr * cp * sy
    yv = cr * cp * sy - sr * sp * cy
    z = sr * cp * cy - cr * sp * sy
    return (w, x, yv, z)


class DeskEarthSharedMemory:
    """Direct writer for Local\\DesktopEarthVRSharedStateV1."""

    def __init__(self) -> None:
        h = _k32.OpenFileMappingW(FILE_MAP_ALL_ACCESS, False, MAP_NAME)
        if not h:
            raise RuntimeError(f"OpenFileMappingW failed ({C.get_last_error()}): is SteamVR + deskearth running?")
        ptr = _k32.MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, C.sizeof(_SharedState))
        if not ptr:
            _k32.CloseHandle(h)
            raise RuntimeError(f"MapViewOfFile failed ({C.get_last_error()})")
        st = C.cast(ptr, C.POINTER(_SharedState)).contents
        if st.magic != MAGIC:
            _k32.UnmapViewOfFile(ptr)
            _k32.CloseHandle(h)
            raise RuntimeError(f"Unexpected DeskEarth magic 0x{st.magic:X}")
        self._h = h
        self._ptr = ptr
        self._st = st
        self.payload = self._default_payload()

    @staticmethod
    def _default_payload() -> _SharedPayload:
        p = _SharedPayload()
        p.heartbeat_ms = _k32.GetTickCount64()
        p.flags = FLAG_BRIDGE | FLAG_CONTROLLER
        p.controller_kind = 1
        p.hmd.position[:] = (0.0, 1.65, 0.0)
        p.hmd.rotation[:] = (1.0, 0.0, 0.0, 0.0)
        p.hands[0].position[:] = (-0.25, 1.25, -0.45)
        p.hands[1].position[:] = (0.25, 1.25, -0.45)
        p.hands[0].rotation[:] = (1.0, 0.0, 0.0, 0.0)
        p.hands[1].rotation[:] = (1.0, 0.0, 0.0, 0.0)
        return p

    def flush(self) -> None:
        self.payload.heartbeat_ms = _k32.GetTickCount64()
        self._st.sequence += 1
        if self._st.sequence % 2 == 0:
            self._st.sequence += 1
        C.memmove(
            C.addressof(self._st) + _SharedState.payload.offset,
            C.byref(self.payload),
            C.sizeof(self.payload),
        )
        self._st.sequence += 1

    def close(self) -> None:
        if self._ptr:
            _k32.UnmapViewOfFile(self._ptr)
            self._ptr = None
        if self._h:
            _k32.CloseHandle(self._h)
            self._h = None


class SteamVRDeskEarthBackend(VRBackend):
    name = "steamvr_deskearth"

    def __init__(self, profile: GameProfile) -> None:
        super().__init__(profile)
        opts = profile.backend_options
        vars_map = default_vars()
        self.steamvr_dir = Path(opts.get("steamvr_dir") or vars_map["STEAMVR_DIR"])
        self.steam_config_dir = Path(opts.get("steam_config_dir") or vars_map["STEAM_CONFIG_DIR"])
        self.bin_dir = self.steamvr_dir / "bin" / "win64"
        self.openvr_dll = self.bin_dir / "openvr_api.dll"
        self.vrcmd = self.bin_dir / "vrcmd.exe"
        self.vrstartup = self.bin_dir / "vrstartup.exe"
        self.settings_path = self.steam_config_dir / "steamvr.vrsettings"
        self._shm: DeskEarthSharedMemory | None = None

    @staticmethod
    def _find_proc(name: str) -> int | None:
        target = name.lower()
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == target:
                return p.pid
        return None

    def _get_shm(self) -> DeskEarthSharedMemory:
        if self._shm is None:
            self._shm = DeskEarthSharedMemory()
        return self._shm

    def doctor(self) -> list[dict[str, Any]]:
        checks = [
            {
                "name": "steamvr_openvr_api",
                "ok": self.openvr_dll.exists(),
                "detail": str(self.openvr_dll),
                "fix": "Set XRBENCH_STEAMVR_DIR or local_config.json paths.steamvr_dir",
            },
            {
                "name": "steamvr_settings",
                "ok": self.settings_path.exists(),
                "detail": str(self.settings_path),
            },
        ]
        if self.settings_path.exists():
            try:
                cfg = json.loads(self.settings_path.read_text(encoding="utf-8-sig"))
                forced = cfg.get("steamvr", {}).get("forcedDriver")
                timeout = cfg.get("power", {}).get("turnOffControllersTimeout")
                checks.append({
                    "name": "forced_driver_deskearth",
                    "ok": forced == "deskearth",
                    "detail": f"forcedDriver={forced!r}",
                    "fix": "Run scripts/steamvr_deskearth.py on (after confirming with user)",
                })
                checks.append({
                    "name": "controller_idle_timeout",
                    "ok": timeout == 0,
                    "detail": f"power.turnOffControllersTimeout={timeout!r}",
                    "fix": "Set power.turnOffControllersTimeout=0 in steamvr.vrsettings",
                })
            except Exception as exc:
                checks.append({"name": "steamvr_settings_parse", "ok": False, "detail": str(exc)})
        checks.append({
            "name": "vrserver_running",
            "ok": self._find_proc("vrserver.exe") is not None,
            "detail": f"pid={self._find_proc('vrserver.exe')}",
        })
        return checks

    def prepare_launch_env(self, base_env: dict[str, str] | None = None) -> dict[str, str]:
        return dict(os.environ if base_env is None else base_env)

    def ensure_runtime(self) -> bool:
        if self._find_proc("vrserver.exe") is not None:
            return True
        if not self.vrstartup.exists():
            return False
        subprocess.Popen([str(self.vrstartup)], cwd=str(self.bin_dir))
        deadline = time.time() + 45.0
        while time.time() < deadline:
            if self._find_proc("vrserver.exe") is not None:
                time.sleep(3.0)
                return True
            time.sleep(1.0)
        return False

    def hide_dashboard(self) -> None:
        if self.vrcmd.exists():
            subprocess.run([str(self.vrcmd), "--hidedashboard"], capture_output=True, timeout=10)

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "backend": self.name,
            "vrserver_pid": self._find_proc("vrserver.exe"),
            "vrcompositor_pid": self._find_proc("vrcompositor.exe"),
        }
        if not out["vrserver_pid"] or not self.openvr_dll.exists():
            return out
        api = C.WinDLL(str(self.openvr_dll))
        api.VR_InitInternal2.restype = C.c_uint32
        api.VR_InitInternal2.argtypes = [C.POINTER(C.c_int), C.c_int, C.c_char_p]
        api.VR_GetGenericInterface.restype = C.c_void_p
        api.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
        api.VR_ShutdownInternal.restype = None
        api.VR_ShutdownInternal.argtypes = []
        err = C.c_int(0)
        api.VR_InitInternal2(C.byref(err), VRApplication_Background, None)
        if err.value:
            out["openvr_error"] = err.value
            return out
        try:
            iface = api.VR_GetGenericInterface(b"IVRSystem_026", C.byref(err))
            if iface and not err.value:
                vtable = C.cast(iface, C.POINTER(C.POINTER(C.c_void_p))).contents
                display_fn = C.WINFUNCTYPE(C.c_bool, C.c_void_p)(vtable[IDX_DISPLAY_ON_DESKTOP])
                role_fn = C.WINFUNCTYPE(C.c_uint32, C.c_void_p, C.c_int)(vtable[IDX_ROLE_INDEX])
                input_fn = C.WINFUNCTYPE(C.c_bool, C.c_void_p)(vtable[IDX_INPUT_AVAILABLE])
                out["left_role"] = int(role_fn(iface, 1))
                out["right_role"] = int(role_fn(iface, 2))
                out["input_available"] = bool(input_fn(iface))
                out["display_on_desktop"] = bool(display_fn(iface))
        finally:
            api.VR_ShutdownInternal()
        return out

    def set_head_pose(
        self,
        pos: tuple[float, float, float] | None = None,
        yaw: float = 0.0,
        pitch: float = 0.0,
        roll: float = 0.0,
    ) -> bool:
        shm = self._get_shm()
        if pos is not None:
            shm.payload.hmd.position[:] = pos
        shm.payload.hmd.rotation[:] = _euler_to_quat(yaw, pitch, roll)
        shm.flush()
        return True

    def set_controller(
        self,
        hand: str,
        pos: tuple[float, float, float] | None = None,
        rot: tuple[float, float, float, float] | None = None,
        yaw: float = 0.0,
        pitch: float = 0.0,
        roll: float = 0.0,
        trigger: float = 0.0,
        grip: float = 0.0,
        stick_x: float = 0.0,
        stick_y: float = 0.0,
        buttons: int = 0,
        button_a: bool = False,
        button_b: bool = False,
        button_x: bool = False,
        button_y: bool = False,
        menu: bool = False,
        thumbstick_click: bool = False,
    ) -> bool:
        shm = self._get_shm()
        idx = 0 if hand.lower() == "left" else 1
        if pos is not None:
            shm.payload.hands[idx].position[:] = pos
        if rot is not None:
            shm.payload.hands[idx].rotation[:] = rot
        elif yaw != 0.0 or pitch != 0.0 or roll != 0.0:
            shm.payload.hands[idx].rotation[:] = _euler_to_quat(yaw, pitch, roll)
        shm.payload.inputs[idx].trigger = max(0.0, min(1.0, float(trigger)))
        shm.payload.inputs[idx].trackpad_x = max(-1.0, min(1.0, float(stick_x)))
        shm.payload.inputs[idx].trackpad_y = max(-1.0, min(1.0, float(stick_y)))
        mask = int(buttons)
        if trigger >= 0.5:
            mask |= BUTTONS["TriggerClick"]
        if grip >= 0.5:
            mask |= BUTTONS["Grip"]
        if button_a:
            mask |= BUTTONS["A"]
        if button_b:
            mask |= BUTTONS["ApplicationMenu"]
        if button_x:
            mask |= BUTTONS["X"]
        if button_y:
            mask |= BUTTONS["Y"]
        if menu:
            mask |= BUTTONS["ApplicationMenu"]
        if thumbstick_click:
            mask |= BUTTONS["TrackpadClick"]
        shm.payload.inputs[idx].buttons = mask
        shm.flush()
        return True

    def capture_screenshot(
        self,
        out_path: Path,
        *,
        layer: str = "projection",
        eye: str = "both",
        timeout: float = 8.0,
    ) -> Path | None:
        """Capture via IVRScreenshots_001.

        When ``eye == "both"``, prefers the stereo ``*_vr.png`` file produced by
        ``TakeStereoScreenshot`` and falls back to the flat preview ``*.png``.
        """
        if not self.openvr_dll.exists():
            return None
        api = C.WinDLL(str(self.openvr_dll))
        api.VR_InitInternal2.restype = C.c_uint32
        api.VR_InitInternal2.argtypes = [C.POINTER(C.c_int), C.c_int, C.c_char_p]
        api.VR_GetGenericInterface.restype = C.c_void_p
        api.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
        api.VR_ShutdownInternal.restype = None
        api.VR_ShutdownInternal.argtypes = []
        err = C.c_int(0)
        api.VR_InitInternal2(C.byref(err), VRApplication_Background, None)
        if err.value:
            return None
        try:
            shots = api.VR_GetGenericInterface(b"IVRScreenshots_001", C.byref(err))
            if not shots or err.value:
                return None
            svt = C.cast(shots, C.POINTER(C.POINTER(C.c_void_p))).contents
            take_stereo = C.WINFUNCTYPE(
                C.c_int, C.c_void_p, C.POINTER(C.c_uint32), C.c_char_p, C.c_char_p
            )(svt[5])
            tmpdir = out_path.parent / ".vrshot_tmp"
            tmpdir.mkdir(parents=True, exist_ok=True)
            tag = f"vrshot_{uuid.uuid4().hex[:8]}"
            preview = tmpdir / tag
            vrfile = tmpdir / f"{tag}_vr"
            handle = C.c_uint32(0)
            rc = take_stereo(shots, C.byref(handle), str(preview).encode(), str(vrfile).encode())
            if rc != 0:
                return None
            candidates = (
                [tmpdir / f"{tag}_vr.png", tmpdir / f"{tag}.png", vrfile, preview]
                if eye == "both"
                else [tmpdir / f"{tag}.png", tmpdir / f"{tag}_vr.png", preview, vrfile]
            )
            deadline = time.time() + timeout
            found: Path | None = None
            while time.time() < deadline:
                for p in candidates:
                    if p.exists() and p.stat().st_size > 1024:
                        found = p
                        break
                if found:
                    break
                time.sleep(0.2)
            if not found:
                return None
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(found) as im:
                im.save(out_path)
            # Also save companion stereo/flat if both were emitted
            stereo_src = tmpdir / f"{tag}_vr.png"
            if stereo_src.exists() and found != stereo_src:
                shutil.copy2(stereo_src, out_path.with_name(f"{out_path.stem}_stereo.png"))
            for leftover in tmpdir.glob(f"{tag}*"):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            return out_path
        finally:
            api.VR_ShutdownInternal()

    def close(self) -> None:
        if self._shm is not None:
            self._shm.close()
            self._shm = None
