"""Profile and local machine configuration loading for XRBench.

Core code never hardcodes game install directories or machine-specific paths.
Instead, declarative profiles in ``profiles/<name>.json`` define game runtime,
injector, log sources, and diagnostic presets, while optional ``local_config.json``
(gitignored) or environment variables resolve machine-specific paths.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PROFILES_DIR = REPO_ROOT / "profiles"
LOCAL_CONFIG_PATH = REPO_ROOT / "local_config.json"


def _expand_path(raw: str | None, vars_map: dict[str, str]) -> Path | None:
    if not raw:
        return None
    text = raw
    for k, v in vars_map.items():
        text = text.replace(f"${{{k}}}", v)
    text = os.path.expandvars(os.path.expanduser(text))
    return Path(text)


def load_local_config() -> dict[str, Any]:
    if LOCAL_CONFIG_PATH.exists():
        return json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8-sig"))
    return {}


def default_vars(local_cfg: dict[str, Any] | None = None) -> dict[str, str]:
    local_cfg = local_cfg or load_local_config()
    paths = local_cfg.get("paths", {})
    return {
        "REPO_ROOT": str(REPO_ROOT),
        "OPENXR_SIM_DIR": os.environ.get(
            "XRBENCH_OPENXR_SIM_DIR",
            paths.get("openxr_sim_dir", str(REPO_ROOT.parent / "OpenXR-Simulator-v1.5.0-win64")),
        ),
        "STEAMVR_DIR": os.environ.get(
            "XRBENCH_STEAMVR_DIR",
            paths.get("steamvr_dir", r"C:\Program Files (x86)\Steam\steamapps\common\SteamVR"),
        ),
        "STEAM_CONFIG_DIR": os.environ.get(
            "XRBENCH_STEAM_CONFIG_DIR",
            paths.get("steam_config_dir", r"C:\Program Files (x86)\Steam\config"),
        ),
        "UEVR_EASY_INJECTOR_DIR": os.environ.get(
            "XRBENCH_UEVR_EASY_INJECTOR_DIR",
            paths.get("uevr_easy_injector_dir", r"C:\Program Files\Unreal VR Easy Injector\win-x64"),
        ),
        "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
        "APPDATA": os.environ.get("APPDATA", ""),
    }


@dataclass
class GameProfile:
    name: str
    display_name: str
    backend: str  # "openxr_sim" | "steamvr_deskearth"
    injector: str  # "none" | "uevr" | "revive"
    exe_path: Path | None = None
    process_name: str = ""
    working_dir: Path | None = None
    launch_args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    backend_options: dict[str, Any] = field(default_factory=dict)
    injector_options: dict[str, Any] = field(default_factory=dict)
    log_sources: dict[str, Path] = field(default_factory=dict)
    window_guard: dict[str, Any] = field(default_factory=dict)
    workflow: dict[str, Any] = field(default_factory=dict)
    notes: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def effective_process_name(self) -> str:
        if self.process_name:
            return self.process_name
        if self.exe_path:
            return self.exe_path.name
        return ""


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def list_profiles() -> list[str]:
    if not PROFILES_DIR.exists():
        return []
    names = []
    for p in sorted(PROFILES_DIR.glob("*.json")):
        if p.name.endswith(".local.json"):
            continue
        names.append(p.stem)
    return names


def load_profile(name_or_path: str) -> GameProfile:
    candidate = Path(name_or_path)
    if candidate.exists() and candidate.is_file():
        profile_path = candidate
        profile_name = candidate.stem
    else:
        profile_name = name_or_path[:-5] if name_or_path.endswith(".json") else name_or_path
        profile_path = PROFILES_DIR / f"{profile_name}.json"
        if not profile_path.exists():
            avail = ", ".join(list_profiles()) or "(none)"
            raise FileNotFoundError(
                f"Profile '{name_or_path}' not found at {profile_path}. Available: {avail}"
            )

    data = json.loads(profile_path.read_text(encoding="utf-8-sig"))
    local_override = profile_path.with_suffix(".local.json")
    if local_override.exists():
        data = _deep_merge(data, json.loads(local_override.read_text(encoding="utf-8-sig")))

    local_cfg = load_local_config()
    per_profile_override = local_cfg.get("profiles", {}).get(profile_name)
    if isinstance(per_profile_override, dict):
        data = _deep_merge(data, per_profile_override)

    vars_map = default_vars(local_cfg)
    if isinstance(data.get("vars"), dict):
        for k, v in data["vars"].items():
            vars_map[k] = str(_expand_path(str(v), vars_map) or v)

    exe_path = _expand_path(data.get("exe_path"), vars_map)
    working_dir = _expand_path(data.get("working_dir"), vars_map)
    if working_dir is None and exe_path is not None:
        working_dir = exe_path.parent

    resolved_env: dict[str, str] = {}
    for k, v in (data.get("env") or {}).items():
        p = _expand_path(str(v), vars_map)
        resolved_env[k] = str(p) if p is not None else str(v)

    resolved_logs: dict[str, Path] = {}
    for k, v in (data.get("log_sources") or {}).items():
        p = _expand_path(str(v), vars_map)
        if p is not None:
            resolved_logs[k] = p

    def _expand_nested(obj: Any) -> Any:
        if isinstance(obj, str):
            text = obj
            for k, v in vars_map.items():
                text = text.replace(f"${{{k}}}", v)
            return os.path.expandvars(text)
        if isinstance(obj, list):
            return [_expand_nested(x) for x in obj]
        if isinstance(obj, dict):
            return {k: _expand_nested(v) for k, v in obj.items()}
        return obj

    return GameProfile(
        name=data.get("name", profile_name),
        display_name=data.get("display_name", profile_name),
        backend=data.get("backend", "openxr_sim"),
        injector=data.get("injector", "none"),
        exe_path=exe_path,
        process_name=data.get("process_name", ""),
        working_dir=working_dir,
        launch_args=[str(_expand_nested(a)) for a in (data.get("launch_args") or [])],
        env=resolved_env,
        backend_options=_expand_nested(data.get("backend_options") or {}),
        injector_options=_expand_nested(data.get("injector_options") or {}),
        log_sources=resolved_logs,
        window_guard=_expand_nested(data.get("window_guard") or {}),
        workflow=_expand_nested(data.get("workflow") or {}),
        notes=data.get("notes", ""),
        raw=data,
    )
