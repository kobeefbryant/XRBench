"""OpenXR-Simulator backend (in-process OpenXR 1.0 runtime with JSON IPC).

Uses per-process ``XR_RUNTIME_JSON`` so the machine-wide OpenXR registration
(Virtual Desktop, SteamVR, Quest Link) is never overwritten.

IPC directory: ``%LOCALAPPDATA%\\OpenXR-Simulator``
Supported native commands (verified against OpenXR-Simulator v1.5.0):
- ``head_pose_command.json``
- ``controller_pose_command.json``
- ``pose_sweep_command.json``
- ``headset_profile_command.json``
- ``ipd_command.json`` / ``fov_command.json`` / ``anaglyph_command.json``
- ``screenshot_request.json`` -> ``screenshot.bmp`` / ``screenshot_quad.bmp``
- ``burst_command.json`` -> ``burst_000.bmp..`` + ``burst_manifest.json`` + ``burst_done.json``
- ``projection_log_dump_request`` -> ``projection_log.json``
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from PIL import Image

from xrbench.backends.base import VRBackend
from xrbench.config import GameProfile, default_vars


class OpenXRSimBackend(VRBackend):
    name = "openxr_sim"

    def __init__(self, profile: GameProfile) -> None:
        super().__init__(profile)
        opts = profile.backend_options
        vars_map = default_vars()
        self.sim_dir = Path(opts.get("openxr_sim_dir") or vars_map["OPENXR_SIM_DIR"])
        self.manifest_path = Path(opts.get("manifest_path") or (self.sim_dir / "openxr_simulator.json"))
        self.dll_path = Path(opts.get("dll_path") or (self.sim_dir / "openxr_simulator.dll"))
        local_app = os.environ.get("LOCALAPPDATA", "")
        self.ipc_dir = Path(opts.get("ipc_dir") or (Path(local_app) / "OpenXR-Simulator"))
        self.verbose = bool(opts.get("verbose", False))
        self.headset_profile = opts.get("headset_profile")

    def _write_json_atomic(self, filename: str, payload: dict[str, Any]) -> Path:
        self.ipc_dir.mkdir(parents=True, exist_ok=True)
        target = self.ipc_dir / filename
        tmp = self.ipc_dir / f".{filename}.tmp"
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(target)
        return target

    def _wait_ack(self, prev_mtime: float, timeout: float = 3.0) -> dict[str, Any] | None:
        ack_path = self.ipc_dir / "command_ack.json"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if ack_path.exists():
                try:
                    st = ack_path.stat()
                    if st.st_mtime > prev_mtime and st.st_size > 2:
                        return json.loads(ack_path.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError):
                    pass
            time.sleep(0.05)
        return None

    def _mtime(self, filename: str) -> float:
        p = self.ipc_dir / filename
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    def doctor(self) -> list[dict[str, Any]]:
        checks = []
        checks.append({
            "name": "openxr_simulator.dll",
            "ok": self.dll_path.exists(),
            "detail": str(self.dll_path),
            "fix": "Set XRBENCH_OPENXR_SIM_DIR or local_config.json paths.openxr_sim_dir to OpenXR-Simulator folder",
        })
        checks.append({
            "name": "openxr_simulator.json",
            "ok": self.manifest_path.exists(),
            "detail": str(self.manifest_path),
            "fix": "Ensure openxr_simulator.json exists next to openxr_simulator.dll",
        })
        if self.manifest_path.exists():
            try:
                manifest = json.loads(self.manifest_path.read_text(encoding="utf-8-sig"))
                lib = manifest.get("runtime", {}).get("library_path", "")
                lib_path = Path(lib) if Path(lib).is_absolute() else (self.manifest_path.parent / lib)
                has_sep = Path(lib).is_absolute() or ("/" in lib) or ("\\" in lib)
                checks.append({
                    "name": "manifest_library_path",
                    "ok": lib_path.exists() and has_sep,
                    "detail": (
                        f"{lib} -> {lib_path}"
                        if has_sep
                        else f"{lib} (BARE filename — Khronos OpenXR Loader rejects without .\\ prefix, causing -51!)"
                    ),
                    "fix": f'Change "library_path" in {self.manifest_path} to ".\\\\{lib}"',
                })
            except Exception as exc:
                checks.append({"name": "manifest_parse", "ok": False, "detail": str(exc)})
        checks.append({
            "name": "ipc_dir",
            "ok": True,
            "detail": f"{self.ipc_dir} ({'exists' if self.ipc_dir.exists() else 'will be created on run'})",
        })
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Khronos\OpenXR\1") as k:
                active_rt = str(winreg.QueryValueEx(k, "ActiveRuntime")[0])
            is_sim = active_rt.lower().endswith("openxr_simulator.json")
            uses_epic = bool(self.profile.injector_options.get("epic_app_uri"))
            checks.append({
                "name": "system_openxr_active_runtime",
                "ok": (is_sim if uses_epic else True),
                "detail": f"{active_rt} ({'OpenXR-Simulator' if is_sim else 'external runtime'})",
                "fix": (
                    f"Epic Launcher strips child env XR_RUNTIME_JSON. For headless debugging run: "
                    f"{self.sim_dir}\\activate_simulator.ps1 (and deactivate_simulator.ps1 when done)"
                ),
            })
        except Exception:
            pass
        return checks

    def prepare_launch_env(self, base_env: dict[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ if base_env is None else base_env)
        env["XR_RUNTIME_JSON"] = str(self.manifest_path.resolve())
        if self.verbose:
            env["SIMXR_VERBOSE"] = "1"
        return env

    def ensure_runtime(self) -> bool:
        if not self.manifest_path.exists() or not self.dll_path.exists():
            return False
        self.ipc_dir.mkdir(parents=True, exist_ok=True)
        if self.headset_profile:
            # Will be picked up once a session starts (or immediately if running)
            self.set_headset_profile(str(self.headset_profile), wait_ack=False)
        return True

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "backend": self.name,
            "manifest": str(self.manifest_path),
            "ipc_dir": str(self.ipc_dir),
            "runtime_active": False,
        }
        status_path = self.ipc_dir / "runtime_status.json"
        if status_path.exists():
            try:
                data = json.loads(status_path.read_text(encoding="utf-8-sig"))
                age = max(0.0, time.time() - status_path.stat().st_mtime)
                out["runtime_status"] = data
                out["status_age_sec"] = round(age, 2)
                out["runtime_active"] = age < 5.0
            except Exception as exc:
                out["runtime_status_error"] = str(exc)
        for extra in ("flicker_status.json", "ui_flicker_status.json", "settings.json"):
            p = self.ipc_dir / extra
            if p.exists():
                try:
                    out[extra[:-5]] = json.loads(p.read_text(encoding="utf-8-sig"))
                except Exception:
                    pass
        logs = sorted(self.ipc_dir.glob("openxr_simulator*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        if logs:
            out["latest_log"] = str(logs[0])
        return out

    def set_head_pose(
        self,
        pos: tuple[float, float, float] | None = None,
        yaw: float = 0.0,
        pitch: float = 0.0,
        roll: float = 0.0,
        wait_ack: bool = False,
    ) -> bool:
        payload: dict[str, Any] = {"yaw": float(yaw), "pitch": float(pitch), "roll": float(roll)}
        if pos is not None:
            payload["x"], payload["y"], payload["z"] = float(pos[0]), float(pos[1]), float(pos[2])
        prev = self._mtime("command_ack.json")
        self._write_json_atomic("head_pose_command.json", payload)
        if wait_ack:
            ack = self._wait_ack(prev)
            return bool(ack and ack.get("success", True))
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
        wait_ack: bool = False,
    ) -> bool:
        hand_idx = 0 if hand.lower() == "left" else 1
        x, y, z = pos if pos is not None else ((-0.25 if hand_idx == 0 else 0.25), 1.25, -0.45)
        payload = {
            "hand": hand_idx,
            "posX": float(x),
            "posY": float(y),
            "posZ": float(z),
            "yaw": float(yaw),
            "pitch": float(pitch),
            "roll": float(roll),
            "trigger": max(0.0, min(1.0, float(trigger))),
            "grip": max(0.0, min(1.0, float(grip))),
            "thumbstickX": max(-1.0, min(1.0, float(stick_x))),
            "thumbstickY": max(-1.0, min(1.0, float(stick_y))),
            "buttonA": bool(button_a or (buttons & 64)),
            "buttonB": bool(button_b or (buttons & 32)),
            "buttonX": bool(button_x or (buttons & 128)),
            "buttonY": bool(button_y or (buttons & 256)),
            "menu": bool(menu or (buttons & 2)),
            "thumbstickClick": bool(thumbstick_click or (buttons & 8)),
            "buttons": int(buttons),
        }
        prev = self._mtime("command_ack.json")
        self._write_json_atomic("controller_pose_command.json", payload)
        if wait_ack:
            ack = self._wait_ack(prev)
            return bool(ack and ack.get("success", True))
        return True

    def set_pose_sweep(
        self,
        enabled: bool,
        yaw_amp_deg: float = 10.0,
        pitch_amp_deg: float = 0.0,
        roll_amp_deg: float = 0.0,
        freq_hz: float = 0.5,
    ) -> bool:
        self._write_json_atomic(
            "pose_sweep_command.json",
            {
                "enabled": bool(enabled),
                "yaw_amp_deg": float(yaw_amp_deg),
                "pitch_amp_deg": float(pitch_amp_deg),
                "roll_amp_deg": float(roll_amp_deg),
                "freq_hz": float(freq_hz),
            },
        )
        return True

    def set_headset_profile(self, name: str, wait_ack: bool = False) -> bool:
        prev = self._mtime("command_ack.json")
        self._write_json_atomic("headset_profile_command.json", {"name": name})
        if wait_ack:
            ack = self._wait_ack(prev)
            return bool(ack and ack.get("success", True))
        return True

    def set_ipd(self, ipd_mm: float | None) -> bool:
        payload: dict[str, Any] = {"clear": True} if ipd_mm is None else {"ipd_mm": float(ipd_mm)}
        self._write_json_atomic("ipd_command.json", payload)
        return True

    def set_anaglyph(self, enabled: bool) -> bool:
        self._write_json_atomic("anaglyph_command.json", {"enabled": bool(enabled)})
        return True

    def update_settings(self, **overrides: Any) -> Path:
        """Persist preview settings (e.g. view_mode='left'|'both'|'right') in settings.json."""
        settings_path = self.ipc_dir / "settings.json"
        current: dict[str, Any] = {}
        if settings_path.exists():
            try:
                current = json.loads(settings_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                current = {}
        current.update({k: v for k, v in overrides.items() if v is not None})
        return self._write_json_atomic("settings.json", current)

    def dump_projection_log(self, out_path: Path | None = None, timeout: float = 5.0) -> Path | None:
        self.ipc_dir.mkdir(parents=True, exist_ok=True)
        prev = self._mtime("projection_log.json")
        (self.ipc_dir / "projection_log_dump_request").write_text("dump\n", encoding="utf-8")
        target = self.ipc_dir / "projection_log.json"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if target.exists() and target.stat().st_mtime > prev and target.stat().st_size > 10:
                if out_path is not None:
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, out_path)
                    return out_path
                return target
            time.sleep(0.1)
        return None

    def capture_screenshot(
        self,
        out_path: Path,
        *,
        layer: str = "projection",
        eye: str = "both",
        timeout: float = 8.0,
    ) -> Path | None:
        prev_status = self._mtime("screenshot_status.json")
        src_name = "screenshot_quad.bmp" if layer == "quad" else "screenshot.bmp"
        prev_bmp = self._mtime(src_name)
        self._write_json_atomic("screenshot_request.json", {"layer": layer, "eye": eye})
        src_bmp = self.ipc_dir / src_name
        status_path = self.ipc_dir / "screenshot_status.json"
        deadline = time.time() + timeout
        while time.time() < deadline:
            status_updated = status_path.exists() and status_path.stat().st_mtime > prev_status
            bmp_updated = src_bmp.exists() and src_bmp.stat().st_mtime > prev_bmp and src_bmp.stat().st_size > 1024
            if bmp_updated and (status_updated or (time.time() - src_bmp.stat().st_mtime) > 0.15):
                out_path.parent.mkdir(parents=True, exist_ok=True)
                if out_path.suffix.lower() == ".bmp":
                    shutil.copy2(src_bmp, out_path)
                else:
                    with Image.open(src_bmp) as im:
                        im.save(out_path)
                return out_path
            time.sleep(0.1)
        return None

    def capture_burst(
        self,
        out_dir: Path,
        *,
        frames: int = 20,
        step_pose: bool = False,
        timeout: float = 25.0,
    ) -> dict[str, Any]:
        self.ipc_dir.mkdir(parents=True, exist_ok=True)
        done_path = self.ipc_dir / "burst_done.json"
        if done_path.exists():
            try:
                done_path.unlink()
            except OSError:
                pass
        prev_done = self._mtime("burst_done.json")
        self._write_json_atomic("burst_command.json", {"frames": int(frames), "pose": bool(step_pose)})
        deadline = time.time() + timeout
        while time.time() < deadline:
            if done_path.exists() and done_path.stat().st_mtime > prev_done and done_path.stat().st_size > 2:
                break
            time.sleep(0.15)
        else:
            raise TimeoutError(
                f"OpenXR-Simulator did not finish burst capture within {timeout:.1f}s "
                "(requires an active D3D12 or Vulkan OpenXR session)"
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        done_info = json.loads(done_path.read_text(encoding="utf-8-sig"))
        copied: list[str] = []
        for bmp in sorted(self.ipc_dir.glob("burst_*.bmp")):
            dst = out_dir / bmp.name
            shutil.copy2(bmp, dst)
            copied.append(str(dst))
        manifest_src = self.ipc_dir / "burst_manifest.json"
        manifest_dst = None
        if manifest_src.exists():
            manifest_dst = out_dir / "burst_manifest.json"
            shutil.copy2(manifest_src, manifest_dst)
        return {
            "out_dir": str(out_dir),
            "count": len(copied),
            "frames": copied,
            "done": done_info,
            "manifest": str(manifest_dst) if manifest_dst else None,
        }
