"""Revive + GammonRevive + ovrhook injector adapter for legacy Oculus PC games."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from xrbench.config import GameProfile
from xrbench.injectors.dll_injector import launch_and_inject


class ReviveInjector:
    name = "revive"

    def __init__(self, profile: GameProfile) -> None:
        self.profile = profile
        opts = profile.injector_options
        self.dlls = [Path(p) for p in (opts.get("dlls") or [])]
        self.action_manifest = Path(opts["action_manifest"]) if opts.get("action_manifest") else None

    def doctor(self) -> list[dict[str, Any]]:
        checks = []
        for dll in self.dlls:
            checks.append({"name": f"dll_{dll.name}", "ok": dll.exists(), "detail": str(dll)})
        if self.action_manifest:
            checks.append({
                "name": "revive_action_manifest",
                "ok": self.action_manifest.exists(),
                "detail": str(self.action_manifest),
            })
        return checks

    def launch_and_inject(self, env: dict[str, str], *, extra_args: list[str] | None = None) -> dict[str, Any]:
        if not self.profile.exe_path or not self.profile.exe_path.exists():
            raise FileNotFoundError(f"Game executable not found: {self.profile.exe_path}")
        run_env = dict(env)
        if self.action_manifest:
            run_env["REVIVE_ACTION_MANIFEST"] = str(self.action_manifest)
        extra_env_args = os.environ.get("LE2_GAME_ARGS", "").split()
        args = [*self.profile.launch_args, *(extra_args or []), *extra_env_args]
        pid, injected = launch_and_inject(
            self.profile.exe_path,
            self.dlls,
            args=args,
            cwd=self.profile.working_dir or self.profile.exe_path.parent,
            env=run_env,
        )
        return {"pid": pid, "injected": injected}
