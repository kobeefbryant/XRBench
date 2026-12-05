"""Synchronized log & config bundler for VR debugging sessions."""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from xrbench.config import GameProfile


def _tail_copy(src: Path, dst: Path, max_bytes: int = 512_000) -> int:
    size = src.stat().st_size
    dst.parent.mkdir(parents=True, exist_ok=True)
    if size <= max_bytes:
        shutil.copy2(src, dst)
        return size
    with src.open("rb") as f:
        f.seek(size - max_bytes)
        data = f.read()
    dst.write_bytes(data)
    return len(data)


def collect_debug_bundle(
    profile: GameProfile,
    out_dir: Path,
    *,
    backend_status: dict[str, Any] | None = None,
    max_log_bytes: int = 512_000,
) -> dict[str, Any]:
    """Copy relevant game/UEVR/simulator logs and configs into one timestamped bundle."""
    out_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = out_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    collected: dict[str, Any] = {
        "profile": profile.name,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": {},
        "missing": [],
    }

    for label, path in profile.log_sources.items():
        if path.exists() and path.is_file():
            dst = logs_dir / f"{label}_{path.name}"
            copied_bytes = _tail_copy(path, dst, max_bytes=max_log_bytes)
            collected["files"][label] = {"source": str(path), "saved": str(dst), "bytes": copied_bytes}
        elif path.exists() and path.is_dir():
            # Pick newest file in directory (e.g. OpenXR-Simulator logs)
            candidates = sorted((p for p in path.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
            if candidates:
                newest = candidates[0]
                dst = logs_dir / f"{label}_{newest.name}"
                copied_bytes = _tail_copy(newest, dst, max_bytes=max_log_bytes)
                collected["files"][label] = {"source": str(newest), "saved": str(dst), "bytes": copied_bytes}
            else:
                collected["missing"].append(f"{label}: {path} (empty dir)")
        else:
            collected["missing"].append(f"{label}: {path}")

    # Always snapshot OpenXR-Simulator IPC JSON state if present
    sim_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "OpenXR-Simulator"
    if sim_dir.exists():
        for name in ("runtime_status.json", "flicker_status.json", "ui_flicker_status.json", "settings.json", "projection_log.json"):
            p = sim_dir / name
            if p.exists():
                dst = logs_dir / f"openxr_sim_{name}"
                shutil.copy2(p, dst)
                collected["files"][f"openxr_sim_{name}"] = {"source": str(p), "saved": str(dst), "bytes": p.stat().st_size}
        sim_logs = sorted(sim_dir.glob("openxr_simulator*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        if sim_logs:
            dst = logs_dir / f"openxr_sim_{sim_logs[0].name}"
            copied_bytes = _tail_copy(sim_logs[0], dst, max_bytes=max_log_bytes)
            collected["files"]["openxr_sim_log"] = {"source": str(sim_logs[0]), "saved": str(dst), "bytes": copied_bytes}

    if backend_status is not None:
        collected["backend_status"] = backend_status

    manifest = out_dir / "bundle_manifest.json"
    manifest.write_text(json.dumps(collected, indent=2, ensure_ascii=False), encoding="utf-8")
    return collected
