"""Diagnostics: stereo eye-mismatch analysis, temporal flicker detection, log bundling, window guard."""
from xrbench.diagnostics.log_collector import collect_debug_bundle
from xrbench.diagnostics.stereo_analyzer import analyze_burst, analyze_stereo_image
from xrbench.diagnostics.uevr_ipc import parse_kv_list, send_uevr_command
from xrbench.diagnostics.video_recorder import (
    encode_burst_to_mp4,
    find_openxr_sim_window,
    record_window_mp4,
    send_view_hotkey,
)
from xrbench.diagnostics.window_automation import (
    capture_window_png,
    click_window,
    find_target_window,
    park_game_window_offscreen,
    release_mouse_clip,
    restore_simulator_window,
    send_key_to_window,
)
from xrbench.diagnostics.window_guard import BackgroundWindowGuard, enforce_background

__all__ = [
    "analyze_stereo_image",
    "analyze_burst",
    "collect_debug_bundle",
    "parse_kv_list",
    "send_uevr_command",
    "encode_burst_to_mp4",
    "find_openxr_sim_window",
    "record_window_mp4",
    "send_view_hotkey",
    "capture_window_png",
    "click_window",
    "find_target_window",
    "release_mouse_clip",
    "restore_simulator_window",
    "send_key_to_window",
    "BackgroundWindowGuard",
    "enforce_background",
]
