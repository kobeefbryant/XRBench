"""Live IPC client for UEVR Lua bridge (data/xrbench_cmd.json -> xrbench_ack.json).

Allows XRBench and AI agents to query/set Unreal Engine CVars, adjust UEVR
mod settings (e.g. VR_RenderingMethod, VR_NativeStereoFixSamePass), or run
diagnostic Lua snippets in the background without stealing window focus.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any


def parse_typed_value(raw: str) -> int | float | str:
    s = raw.strip()
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return s


def parse_kv_list(items: list[str] | None, *, typed: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Expected KEY=VALUE, got: {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = parse_typed_value(v) if typed else v.strip()
    return out


def send_uevr_command(
    uevr_profile_dir: Path,
    *,
    cvars: dict[str, Any] | None = None,
    mod_values: dict[str, str] | None = None,
    query_cvars: list[str] | None = None,
    lua_code: str | None = None,
    timeout: float = 6.0,
) -> dict[str, Any]:
    data_dir = uevr_profile_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cmd_path = data_dir / "xrbench_cmd.json"
    ack_path = data_dir / "xrbench_ack.json"

    cmd_id = f"xrbench_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    payload: dict[str, Any] = {"id": cmd_id}
    if cvars:
        payload["cvars"] = cvars
    if mod_values:
        payload["mod_values"] = {k: str(v) for k, v in mod_values.items()}
    if query_cvars:
        payload["query_cvars"] = list(query_cvars)
    if lua_code:
        payload["lua"] = lua_code

    tmp = data_dir / ".xrbench_cmd.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(cmd_path)

    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            if ack_path.exists():
                try:
                    ack = json.loads(ack_path.read_text(encoding="utf-8-sig"))
                    if ack.get("id") == cmd_id:
                        return ack
                except (OSError, json.JSONDecodeError):
                    pass
            time.sleep(0.12)
    finally:
        # Reset to an idle valid JSON instead of deleting so UEVR's json.load_file
        # does not spam parse errors in log.txt while polling.
        try:
            cmd_path.write_text('{"id": "idle"}\n', encoding="utf-8")
        except OSError:
            pass

    raise TimeoutError(
        f"No ACK from UEVR Lua bridge within {timeout}s ({ack_path}). "
        "Ensure a Lua script with xrbench_cmd.json polling (e.g. uevr_scripts/glass_stereo_fix.lua) is loaded."
    )
