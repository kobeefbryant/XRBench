"""UEVR injector & preflight diagnostics adapter (Unreal Engine 4/5 games)."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import psutil

from xrbench.config import GameProfile
from xrbench.injectors.dll_injector import inject_dll

DEFAULT_EOSOVH_DIR = Path(
    r"C:\Program Files (x86)\Epic Games\Epic Online Services\managedArtifacts\98bc04bc842e4906993fd6d6644ffb8d"
)
LAUNCHER_EOSOVH_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "Epic Games" / "Launcher" / "Overlay"


class UEVRInjector:
    name = "uevr"

    def __init__(self, profile: GameProfile) -> None:
        self.profile = profile
        opts = profile.injector_options
        self.backend_dll = Path(opts["uevr_backend_dll"]) if opts.get("uevr_backend_dll") else None
        self.openxr_loader_dll = Path(opts["openxr_loader_dll"]) if opts.get("openxr_loader_dll") else None
        self.nullifier_dll = Path(opts["nullifier_dll"]) if opts.get("nullifier_dll") else None
        self.profile_dir = Path(opts["uevr_profile_dir"]) if opts.get("uevr_profile_dir") else None
        self.easy_injector_cmd = Path(opts["uevr_deluxe_cmd"]) if opts.get("uevr_deluxe_cmd") else None
        self.check_eosovh = bool(opts.get("check_eosovh", False))
        self.eosovh_dir = Path(opts.get("eosovh_dir") or DEFAULT_EOSOVH_DIR)
        self.nullify_plugins = bool(opts.get("nullify_plugins", False))
        self.inject_delay_sec = float(opts.get("inject_delay_sec", 4.0))
        self.epic_app_uri = opts.get("epic_app_uri")
        self.epic_launcher_exe = Path(
            opts.get("epic_launcher_exe")
            or r"C:\Program Files (x86)\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe"
        )

    def check_eosovh_status(self) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        search_dirs: list[tuple[str, Path]] = [("managedArtifacts", self.eosovh_dir)]
        if LAUNCHER_EOSOVH_DIR and LAUNCHER_EOSOVH_DIR != self.eosovh_dir:
            search_dirs.append(("launcher_overlay", LAUNCHER_EOSOVH_DIR))

        any_dir = False
        for tag, d in search_dirs:
            if not d.exists():
                continue
            any_dir = True
            for dll_name in ("EOSOVH-Win64-Shipping.dll", "EOSOVH-Win32-Shipping.dll"):
                live = d / dll_name
                disabled = d / f"{dll_name}.back"
                if live.exists():
                    checks.append({
                        "name": f"eosovh_{tag}_{dll_name}",
                        "ok": False,
                        "detail": f"ACTIVE ({live}) — hooks GetProcAddress/IAT for XInputGetState; requires patched UEVR XInputHook or renaming to .back",
                        "fix": "Use XRBench/UEVR PE-export XInputHook build, or rename EOSOVH DLL to .dll.back",
                    })
                elif disabled.exists():
                    checks.append({
                        "name": f"eosovh_{tag}_{dll_name}",
                        "ok": True,
                        "detail": f"disabled ({disabled.name})",
                    })
        if not any_dir:
            checks.append({
                "name": "eosovh_dir",
                "ok": True,
                "detail": "No EOS overlay directories present",
            })
        return checks

    def doctor(self) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = []
        if self.backend_dll:
            checks.append({
                "name": "uevr_backend_dll",
                "ok": self.backend_dll.exists(),
                "detail": str(self.backend_dll),
            })
        if self.openxr_loader_dll:
            checks.append({
                "name": "uevr_openxr_loader",
                "ok": self.openxr_loader_dll.exists(),
                "detail": str(self.openxr_loader_dll),
            })
        if self.profile_dir:
            cfg = self.profile_dir / "config.txt"
            checks.append({
                "name": "uevr_profile_config",
                "ok": cfg.exists(),
                "detail": str(cfg),
            })
        if self.check_eosovh:
            checks.extend(self.check_eosovh_status())
        return checks

    def find_game_pid(self) -> int | None:
        target = self.profile.effective_process_name.lower()
        if not target:
            return None
        candidates: list[tuple[int, int]] = []
        for p in psutil.process_iter(["name", "memory_info"]):
            if (p.info["name"] or "").lower() == target:
                mem = p.info.get("memory_info")
                rss = int(mem.rss) if mem else 0
                candidates.append((rss, p.pid))
        if not candidates:
            return None
        # When a game uses a small launcher stub with the same exe name
        # (e.g. HogwartsLegacy.exe bootstrapper + Win64-Shipping child),
        # pick the real engine process with the largest resident set size.
        candidates.sort(reverse=True)
        return candidates[0][1]

    def inject_running(self, pid: int | None = None) -> list[tuple[str, int]]:
        """Inject UEVR DLLs into an already-running Unreal Engine game process."""
        target_pid = pid or self.find_game_pid()
        if not target_pid:
            raise RuntimeError(f"Game process '{self.profile.effective_process_name}' is not running")
        dlls: list[Path] = []
        if self.nullify_plugins and self.nullifier_dll and self.nullifier_dll.exists():
            dlls.append(self.nullifier_dll)
        if self.openxr_loader_dll and self.openxr_loader_dll.exists():
            dlls.append(self.openxr_loader_dll)
        if not self.backend_dll or not self.backend_dll.exists():
            raise FileNotFoundError(f"UEVRBackend.dll not found: {self.backend_dll}")
        dlls.append(self.backend_dll)

        results = []
        for dll in dlls:
            code = inject_dll(target_pid, dll)
            results.append((str(dll), code))
        return results

    def _find_proc(self, name: str) -> int | None:
        target = name.lower()
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == target:
                return p.pid
        return None

    def launch_and_inject(
        self,
        env: dict[str, str],
        *,
        auto_inject: bool = True,
        extra_args: list[str] | None = None,
    ) -> dict[str, Any]:
        """Launch the UE game with XR_RUNTIME_JSON scoped to this process, then inject UEVR.

        For Epic Games titles (``epic_app_uri`` set), spawns EpicGamesLauncher.exe with
        ``XR_RUNTIME_JSON`` in its environment so the child game inherits it without
        modifying the machine-wide OpenXR registry.
        """
        if self.epic_app_uri:
            warning = (
                "Epic Games Launcher strips child XR_RUNTIME_JSON on launch. Ensure OpenXR-Simulator "
                "is active via activate_simulator.ps1 before debugging headlessly (run deactivate_simulator.ps1 afterwards)."
            )
            os.startfile(str(self.epic_app_uri))  # type: ignore[attr-defined]

            deadline = time.time() + 75.0
            game_pid = None
            while time.time() < deadline:
                game_pid = self.find_game_pid()
                if game_pid is not None:
                    break
                time.sleep(1.0)
            if game_pid is None:
                raise TimeoutError(
                    f"Timed out waiting for '{self.profile.effective_process_name}' after Epic launch URI."
                )
            out: dict[str, Any] = {
                "pid": game_pid,
                "launch_mode": "epic",
                "epic_app_uri": self.epic_app_uri,
                "xr_runtime_json": env.get("XR_RUNTIME_JSON"),
                "injected": [],
                "note": warning,
            }
            if auto_inject:
                time.sleep(self.inject_delay_sec)
                if not psutil.pid_exists(game_pid):
                    raise RuntimeError(f"Game pid={game_pid} exited before UEVR injection.")
                out["injected"] = self.inject_running(game_pid)
            return out

        if not self.profile.exe_path or not self.profile.exe_path.exists():
            raise FileNotFoundError(f"Game executable not found: {self.profile.exe_path}")
        cmd = [str(self.profile.exe_path), *self.profile.launch_args, *(extra_args or [])]
        cwd = str(self.profile.working_dir or self.profile.exe_path.parent)
        proc = subprocess.Popen(cmd, cwd=cwd, env=env)
        out = {
            "pid": proc.pid,
            "launch_mode": "direct",
            "cmd": cmd,
            "xr_runtime_json": env.get("XR_RUNTIME_JSON"),
            "injected": [],
        }
        if auto_inject:
            time.sleep(self.inject_delay_sec)
            if proc.poll() is not None:
                raise RuntimeError(
                    f"Game exited early (rc={proc.returncode}) before UEVR injection. "
                    "Epic/DRM titles may require launching via Epic Launcher first, then running `xrbench inject`."
                )
            out["injected"] = self.inject_running(proc.pid)
        return out
