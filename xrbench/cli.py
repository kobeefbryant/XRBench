"""Unified CLI for XRBench (Headless VR Debug & Stereo-Inspection Harness)."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import psutil

from xrbench.backends import OpenXRSimBackend, create_backend
from xrbench.config import REPO_ROOT, list_profiles, load_profile
from xrbench.control import load_keymap, run_keyboard_control
from xrbench.diagnostics import (
    analyze_burst,
    analyze_stereo_image,
    capture_window_png,
    click_window,
    collect_debug_bundle,
    encode_burst_to_mp4,
    enforce_background,
    find_target_window,
    park_game_window_offscreen,
    parse_kv_list,
    record_window_mp4,
    release_mouse_clip,
    restore_simulator_window,
    send_key_to_window,
    send_uevr_command,
    send_view_hotkey,
)
from xrbench.i18n import get_language, set_language, tr
from xrbench.injectors import UEVRInjector, create_injector


def _session_dir(profile_name: str, tag: str | None) -> Path:
    stamp = tag or time.strftime("%Y%m%d_%H%M%S")
    return REPO_ROOT / "sessions" / f"{profile_name}_{stamp}"


def _find_pid(proc_name: str) -> int | None:
    if not proc_name:
        return None
    target = proc_name.lower()
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == target:
            return p.pid
    return None


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_profiles(_args: argparse.Namespace) -> int:
    for name in list_profiles():
        prof = load_profile(name)
        print(f"  {name:26s} backend={prof.backend:18s} injector={prof.injector:8s} ({prof.display_name})")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    injector = create_injector(prof)
    checks: list[dict[str, Any]] = []
    if prof.exe_path:
        checks.append({
            "name": "game_executable",
            "ok": prof.exe_path.exists(),
            "detail": str(prof.exe_path),
            "fix": f"Set paths in local_config.json or profiles/{prof.name}.local.json",
        })
    checks.extend(backend.doctor())
    if injector is not None:
        checks.extend(injector.doctor())

    failed = 0
    print(tr(
        f"=== XRBench Doctor: {prof.display_name} ({prof.name}) ===",
        f"=== XRBench 环境体检: {prof.display_name} ({prof.name}) ===",
    ))
    print(tr(
        f"Backend: {prof.backend} | Injector: {prof.injector}",
        f"虚拟后端: {prof.backend} | 注入器: {prof.injector}",
    ))
    for c in checks:
        mark = tr("OK  ", "通过") if c["ok"] else tr("FAIL", "失败")
        if not c["ok"]:
            failed += 1
        print(f"  [{mark}] {c['name']}: {c['detail']}")
        if not c["ok"] and c.get("fix"):
            print(tr(f"         Fix: {c['fix']}", f"         修复建议: {c['fix']}"))
    backend.close()
    return 1 if failed else 0


def cmd_status(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    try:
        st = backend.status()
        st["profile"] = prof.name
        st["game_process"] = prof.effective_process_name
        st["game_pid"] = _find_pid(prof.effective_process_name)
        _print_json(st)
        return 0
    finally:
        backend.close()


def cmd_launch(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    injector = create_injector(prof)
    try:
        if not backend.ensure_runtime():
            print(f"ERROR: backend '{backend.name}' is not ready. Run `xrbench doctor -p {prof.name}`.", file=sys.stderr)
            return 1
        env = backend.prepare_launch_env()
        env.update(prof.env)

        if injector is not None and prof.injector == "revive":
            res = injector.launch_and_inject(env)
        elif injector is not None and prof.injector == "uevr":
            res = injector.launch_and_inject(env, auto_inject=not args.no_inject)
        else:
            if not prof.exe_path or not prof.exe_path.exists():
                print(f"ERROR: game executable not found: {prof.exe_path}", file=sys.stderr)
                return 1
            cmd = [str(prof.exe_path), *prof.launch_args]
            proc = subprocess.Popen(cmd, cwd=str(prof.working_dir or prof.exe_path.parent), env=env)
            res = {"pid": proc.pid, "cmd": cmd, "xr_runtime_json": env.get("XR_RUNTIME_JSON")}

        if args.background:
            time.sleep(2.0)
            enforce_background([prof.effective_process_name], keep_mirror_visible=args.keep_mirror)
        _print_json(res)
        return 0
    finally:
        backend.close()


def cmd_inject(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    injector = create_injector(prof)
    if injector is None or prof.injector != "uevr":
        print(f"ERROR: profile '{prof.name}' does not use the live UEVR injector.", file=sys.stderr)
        return 1
    results = injector.inject_running(pid=args.pid)
    _print_json({"profile": prof.name, "injected": results})
    return 0


def cmd_pose(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    try:
        if args.sweep is not None:
            if not isinstance(backend, OpenXRSimBackend):
                print("ERROR: --sweep is only supported on openxr_sim backend", file=sys.stderr)
                return 1
            backend.set_pose_sweep(
                enabled=args.sweep == "on",
                yaw_amp_deg=args.yaw_amp,
                pitch_amp_deg=args.pitch_amp,
                freq_hz=args.freq,
            )
            print(f"pose sweep set to {args.sweep}")
            return 0
        pos = tuple(float(x) for x in args.hmd.split(",")) if args.hmd else None
        ok = backend.set_head_pose(pos=pos, yaw=args.yaw, pitch=args.pitch, roll=args.roll)
        print(f"head pose updated: ok={ok} pos={pos} yaw={args.yaw} pitch={args.pitch} roll={args.roll}")
        return 0 if ok else 1
    finally:
        backend.close()


def cmd_shot(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    out_dir = _session_dir(prof.name, args.tag)
    out_path = Path(args.out) if args.out else (out_dir / f"shot_{args.eye}.png")
    try:
        saved = backend.capture_screenshot(out_path, layer=args.layer, eye=args.eye, timeout=args.timeout)
        if saved is None:
            print("ERROR: failed to capture screenshot (is the VR session active?)", file=sys.stderr)
            return 1
        result: dict[str, Any] = {"screenshot": str(saved)}
        if args.analyze and args.eye == "both":
            result["stereo_analysis"] = analyze_stereo_image(saved, out_dir=out_path.parent)
        if args.with_logs:
            result["logs"] = collect_debug_bundle(prof, out_path.parent, backend_status=backend.status())
        _print_json(result)
        return 0
    finally:
        backend.close()


def cmd_burst(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    out_dir = _session_dir(prof.name, args.tag)
    try:
        burst_res = backend.capture_burst(
            out_dir / "burst",
            frames=args.frames,
            step_pose=args.step_pose,
            timeout=args.timeout,
        )
        if isinstance(backend, OpenXRSimBackend):
            proj = backend.dump_projection_log(out_dir / "logs" / "projection_log.json")
            if proj:
                burst_res["projection_log"] = str(proj)
        bundle = collect_debug_bundle(prof, out_dir, backend_status=backend.status())
        report: dict[str, Any] = {"session_dir": str(out_dir), "burst": burst_res, "logs": bundle}
        if args.analyze:
            report["analysis"] = analyze_burst(out_dir / "burst", out_dir=out_dir / "analysis")
        _print_json(report)
        return 0
    finally:
        backend.close()


def cmd_analyze(args: argparse.Namespace) -> int:
    target = Path(args.target)
    out_dir = Path(args.out) if args.out else (target if target.is_dir() else target.parent) / "analysis"
    if target.is_dir():
        res = analyze_burst(target, out_dir=out_dir)
    else:
        res = analyze_stereo_image(target, out_dir=out_dir)
    _print_json(res)
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    out_dir = _session_dir(prof.name, args.tag)
    try:
        if isinstance(backend, OpenXRSimBackend):
            backend.dump_projection_log(out_dir / "logs" / "projection_log.json", timeout=2.0)
        bundle = collect_debug_bundle(prof, out_dir, backend_status=backend.status())
        _print_json(bundle)
        return 0
    finally:
        backend.close()


def cmd_view(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    try:
        if args.mode == "anaglyph":
            if not isinstance(backend, OpenXRSimBackend):
                print("ERROR: anaglyph mode is only supported on openxr_sim backend", file=sys.stderr)
                return 1
            backend.set_anaglyph(True)
            _print_json({"mode": "anaglyph", "enabled": True})
            return 0
        if isinstance(backend, OpenXRSimBackend) and args.mode in ("both", "sbs", "left", "single", "right"):
            backend.set_anaglyph(False)
        res: dict[str, Any] = {}
        if args.persist and isinstance(backend, OpenXRSimBackend):
            vm = {"sbs": "both", "single": "left"}.get(args.mode, args.mode)
            if vm in ("both", "left", "right"):
                res["settings_saved"] = str(backend.update_settings(view_mode=vm))
        try:
            res["window_hotkey"] = send_view_hotkey(args.mode)
        except Exception as exc:
            if not args.persist:
                raise
            res["window_hotkey_skipped"] = str(exc)
        _print_json(res)
        return 0
    finally:
        backend.close()


def cmd_cvar(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    profile_dir = prof.injector_options.get("uevr_profile_dir")
    if not profile_dir:
        print("ERROR: profile has no injector_options.uevr_profile_dir", file=sys.stderr)
        return 1
    cvars = parse_kv_list(args.set, typed=True)
    mod_values = parse_kv_list(args.mod, typed=False)
    ack = send_uevr_command(
        Path(profile_dir),
        cvars=cvars or None,
        mod_values=mod_values or None,
        query_cvars=args.get or None,
        lua_code=args.lua,
        timeout=args.timeout,
    )
    _print_json(ack)
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    win: dict[str, Any] | None = None
    if args.title:
        win = find_target_window(title_substr=args.title)
    elif args.target == "sim":
        win = find_target_window(title_substr="OpenXR Simulator")
    else:
        inj = create_injector(prof)
        pid = inj.find_game_pid() if isinstance(inj, UEVRInjector) else None
        if pid is not None:
            win = find_target_window(pid=pid, exclude_title_substr="OpenXR Simulator")
        if win is None:
            win = find_target_window(
                title_substr=prof.display_name.split("(")[0].strip(),
                exclude_title_substr="OpenXR Simulator",
            )
    if not win:
        print("ERROR: target window not found", file=sys.stderr)
        return 1

    out: dict[str, Any] = {"window": win}
    hwnd = int(win["hwnd"])
    if args.key:
        out["key"] = send_key_to_window(hwnd, args.key, foreground=args.foreground)
        time.sleep(0.15)
    if args.click:
        parts = [float(p.strip()) for p in args.click.split(",")]
        if len(parts) != 2:
            raise ValueError("--click expects X,Y")
        out["click"] = click_window(
            hwnd,
            parts[0],
            parts[1],
            normalized=args.norm,
            button=args.button,
            double=args.double,
            foreground=args.foreground,
        )
        time.sleep(0.15)
    if args.screenshot:
        out["capture"] = capture_window_png(hwnd, Path(args.screenshot), draw_grid=args.grid)
    _print_json(out)
    return 0


def cmd_window(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    inj = create_injector(prof)
    game_pid = inj.find_game_pid() if isinstance(inj, UEVRInjector) else _find_pid(prof.effective_process_name)
    out: dict[str, Any] = {"game_pid": game_pid}
    if args.release_mouse:
        out["mouse_clip_released"] = release_mouse_clip()
    if args.park_game and game_pid is not None:
        out["park_game"] = park_game_window_offscreen(game_pid)
    if args.restore_sim:
        out["simulator"] = restore_simulator_window(
            minimize_game_pid=(game_pid if args.minimize_game else None),
            topmost=args.topmost,
        )
    _print_json(out)
    return 0


def cmd_control(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    cfg = load_keymap(args.keymap)
    if args.show_keymap:
        _print_json({"name": cfg.name, "speeds": cfg.speeds, "bindings": cfg.bindings})
        return 0
    backend = create_backend(prof)
    inj = create_injector(prof)
    game_pid = inj.find_game_pid() if isinstance(inj, UEVRInjector) else _find_pid(prof.effective_process_name)
    try:
        return run_keyboard_control(
            backend,
            cfg,
            unclip_guard=(not args.no_unclip),
            game_pid=game_pid,
            gamepad=(not args.no_gamepad),
        )
    finally:
        backend.close()


def cmd_viewer(args: argparse.Namespace) -> int:
    viewer_candidates = [
        REPO_ROOT / "native" / "openxr_simulator" / "bin" / "xrbench_viewer.exe",
        REPO_ROOT / "native" / "build" / "Release" / "xrbench_viewer.exe",
    ]
    exe = next((p for p in viewer_candidates if p.exists()), None)
    if exe is None:
        print(
            "ERROR: xrbench_viewer.exe not built yet. Run: "
            "powershell -ExecutionPolicy Bypass -File native\\build_native.ps1",
            file=sys.stderr,
        )
        return 1
    cmd = [str(exe), "--lang", get_language()]
    keymap = Path(args.keymap) if args.keymap else (REPO_ROOT / "keymaps" / "default.json")
    if keymap.exists():
        cmd.extend(["--keymap", str(keymap)])
    if args.mode == "both":
        cmd.append("--both")
    elif args.mode == "diff":
        cmd.append("--diff")
    else:
        cmd.append("--left")
    if args.adapter:
        cmd.extend(["--adapter", str(args.adapter)])
    if args.freecam:
        cmd.append("--freecam")
    if args.no_gamepad:
        cmd.append("--no-gamepad")
    if args.no_auto_unminimize:
        cmd.append("--no-auto-unminimize")
    if args.topmost:
        cmd.append("--topmost")
    if args.wait:
        return int(subprocess.call(cmd, cwd=str(exe.parent)))
    proc = subprocess.Popen(cmd, cwd=str(exe.parent))
    _print_json({"viewer_pid": proc.pid, "exe": str(exe), "args": cmd[1:]})
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    prof = load_profile(args.profile)
    backend = create_backend(prof)
    out_dir = _session_dir(prof.name, args.tag)
    try:
        report: dict[str, Any] = {"session_dir": str(out_dir), "source": args.source}
        if args.eye_mode:
            try:
                report["view_switch"] = send_view_hotkey(args.eye_mode)
                time.sleep(0.35)
            except Exception as exc:
                report["view_switch_warning"] = str(exc)

        if args.source == "burst":
            burst_res = backend.capture_burst(
                out_dir / "burst",
                frames=args.frames,
                step_pose=args.step_pose,
                timeout=args.timeout,
            )
            rt_mp4 = encode_burst_to_mp4(out_dir / "burst", out_dir / "stereo_realtime.mp4", fps=args.fps)
            slow_mp4 = encode_burst_to_mp4(out_dir / "burst", out_dir / "stereo_slowmo.mp4", fps=max(4.0, args.slow_fps))
            report["burst"] = burst_res
            report["video_realtime"] = str(rt_mp4)
            report["video_slowmo"] = str(slow_mp4)
            if args.analyze:
                report["analysis"] = analyze_burst(out_dir / "burst", out_dir=out_dir / "analysis")
        else:
            rec = record_window_mp4(
                out_dir / "stereo_window.mp4",
                duration_sec=args.duration,
                fps=int(args.fps),
            )
            report["recording"] = rec
            # Also grab one lossless stereo frame if OpenXR-Simulator is active for pixel diff
            if isinstance(backend, OpenXRSimBackend):
                shot = backend.capture_screenshot(out_dir / "reference_stereo.png", eye="both", timeout=5.0)
                if shot:
                    report["reference_stereo"] = str(shot)
                    if args.analyze:
                        report["stereo_analysis"] = analyze_stereo_image(shot, out_dir=out_dir / "analysis")

        if isinstance(backend, OpenXRSimBackend):
            proj = backend.dump_projection_log(out_dir / "logs" / "projection_log.json", timeout=2.0)
            if proj:
                report["projection_log"] = str(proj)
        report["logs"] = collect_debug_bundle(prof, out_dir, backend_status=backend.status())
        _print_json(report)
        return 0
    finally:
        backend.close()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="xrbench",
        description=tr(
            "XRBench: Headless VR testing, debugging, and stereo-inspection harness",
            "XRBench：无头显 VR 游戏测试、调试与双眼立体画面分析工具套件",
        ),
    )
    ap.add_argument(
        "--lang",
        choices=["zh", "en"],
        default=None,
        help=tr("Interface language (zh/en, auto-detected)", "界面语言（zh/en，默认自动检测）"),
    )
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("profiles", help=tr("List available game profiles", "列出已配置的游戏档案"))

    p_doc = sub.add_parser("doctor", help=tr("Check runtime, injector, and game prerequisites", "体检虚拟 VR 运行时、注入器与游戏前置环境"))
    p_doc.add_argument("-p", "--profile", required=True)

    p_st = sub.add_parser("status", help=tr("Query live VR runtime and game process status", "查询当前 VR 运行时与游戏进程实时状态"))
    p_st.add_argument("-p", "--profile", required=True)

    p_launch = sub.add_parser("launch", help=tr("Launch game under the configured virtual VR runtime", "使用虚拟 VR 运行时启动游戏"))
    p_launch.add_argument("-p", "--profile", required=True)
    p_launch.add_argument("--no-inject", action="store_true", help=tr("Skip automatic DLL/UEVR injection", "跳过自动 DLL/UEVR 注入"))
    p_launch.add_argument("--background", action="store_true", help=tr("Minimize game window once after launch", "启动后最小化游戏窗口"))
    p_launch.add_argument("--keep-mirror", action="store_true", help=tr("Keep VR mirror visible", "保持 VR 镜像可见"))

    p_inj = sub.add_parser("inject", help=tr("Inject UEVR into an already-running game process", "向运行中的游戏进程注入 UEVR"))
    p_inj.add_argument("-p", "--profile", required=True)
    p_inj.add_argument("--pid", type=int, default=None)

    p_pose = sub.add_parser("pose", help=tr("Control virtual HMD pose or sinusoidal pose sweep", "控制虚拟头显 6DOF 位姿或正弦摆头扫描"))
    p_pose.add_argument("-p", "--profile", required=True)
    p_pose.add_argument("--hmd", help="x,y,z position in meters")
    p_pose.add_argument("--yaw", type=float, default=0.0)
    p_pose.add_argument("--pitch", type=float, default=0.0)
    p_pose.add_argument("--roll", type=float, default=0.0)
    p_pose.add_argument("--sweep", choices=["on", "off"], default=None)
    p_pose.add_argument("--yaw-amp", type=float, default=12.0)
    p_pose.add_argument("--pitch-amp", type=float, default=0.0)
    p_pose.add_argument("--freq", type=float, default=0.5)

    p_shot = sub.add_parser("shot", help=tr("Capture a compositor screenshot (stereo L+R or single eye)", "抓取合成器立体/单眼截图并可选分析双眼差异"))
    p_shot.add_argument("-p", "--profile", required=True)
    p_shot.add_argument("--eye", choices=["both", "left", "right"], default="both")
    p_shot.add_argument("--layer", choices=["projection", "quad", "both"], default="projection")
    p_shot.add_argument("--out", default=None)
    p_shot.add_argument("--tag", default=None)
    p_shot.add_argument("--timeout", type=float, default=8.0)
    p_shot.add_argument("--analyze", action="store_true", help=tr("Run L/R stereo mismatch analysis", "执行左右眼差异分析"))
    p_shot.add_argument("--with-logs", action="store_true", help=tr("Also collect synchronized logs", "同时打包同步日志"))

    p_burst = sub.add_parser("burst", help=tr("Capture consecutive stereo frames + logs for flicker/stereo debugging", "连续抓取多帧立体 GPU 画面用于闪烁/双眼差异排查"))
    p_burst.add_argument("-p", "--profile", required=True)
    p_burst.add_argument("--frames", type=int, default=20)
    p_burst.add_argument("--step-pose", action="store_true")
    p_burst.add_argument("--tag", default=None)
    p_burst.add_argument("--timeout", type=float, default=25.0)
    p_burst.add_argument("--analyze", action="store_true", default=True)
    p_burst.add_argument("--no-analyze", dest="analyze", action="store_false")

    p_an = sub.add_parser("analyze", help=tr("Analyze an existing SBS stereo image or burst directory", "分析已有的双眼并排截图或连拍帧目录"))
    p_an.add_argument("target", help="Path to stereo PNG/BMP or directory of burst_*.bmp")
    p_an.add_argument("--out", default=None)

    p_logs = sub.add_parser("logs", help=tr("Collect synchronized game, UEVR, and simulator logs", "一键打包游戏、UEVR 与模拟器同步日志"))
    p_logs.add_argument("-p", "--profile", required=True)
    p_logs.add_argument("--tag", default=None)

    p_view = sub.add_parser("view", help=tr("Switch OpenXR Simulator preview view mode", "切换 OpenXR Simulator 预览视角模式"))
    p_view.add_argument("-p", "--profile", required=True)
    p_view.add_argument("--mode", choices=["both", "sbs", "left", "single", "right", "fill", "anaglyph", "reset", "stats"], required=True)
    p_view.add_argument("--persist", action="store_true", help=tr("Also persist default view_mode in OpenXR-Simulator settings.json", "同时持久化默认视角到 settings.json"))

    p_cvar = sub.add_parser("cvar", help=tr("Query/set UE CVars, UEVR mod_values, or run Lua via UEVR IPC bridge", "后台实时读写 UE CVar、UEVR 参数或执行 Lua（不抢焦点）"))
    p_cvar.add_argument("-p", "--profile", required=True)
    p_cvar.add_argument("--set", action="append", default=[], metavar="CVAR=VAL", help="Set Unreal Engine CVar (repeatable)")
    p_cvar.add_argument("--mod", action="append", default=[], metavar="KEY=VAL", help="Set UEVR mod value (repeatable)")
    p_cvar.add_argument("--get", action="append", default=[], metavar="CVAR", help="Query CVar current value (repeatable)")
    p_cvar.add_argument("--lua", default=None, help="Execute live Lua snippet inside UEVR and return result")
    p_cvar.add_argument("--timeout", type=float, default=6.0)

    p_ui = sub.add_parser("ui", help=tr("Inspect window screenshot (with optional grid) and send targeted clicks or keys", "截取指定窗口（可选坐标网格）并发送后台点击/按键"))
    p_ui.add_argument("-p", "--profile", required=True)
    p_ui.add_argument("--target", choices=["game", "sim"], default="game")
    p_ui.add_argument("--title", default=None, help="Explicit window title substring override")
    p_ui.add_argument("--screenshot", default=None, help="Save window capture PNG via PrintWindow")
    p_ui.add_argument("--grid", action="store_true", help="Overlay 0.1..0.9 normalized coordinate grid on screenshot")
    p_ui.add_argument("--click", default=None, metavar="X,Y", help="Click client coordinates X,Y")
    p_ui.add_argument("--norm", action="store_true", help="Interpret --click X,Y as normalized 0.0..1.0 coordinates")
    p_ui.add_argument("--button", choices=["left", "right"], default="left")
    p_ui.add_argument("--double", action="store_true")
    p_ui.add_argument("--key", default=None, help="Send key name (insert, escape, enter, b, l, r, home, f1..f12, ...)")
    p_ui.add_argument("--foreground", action="store_true", help="Use foreground SendInput instead of background PostMessageW")

    p_win = sub.add_parser("window", help=tr("Manage simulator/game windows, off-screen park, and release mouse trap", "管理预览窗/游戏窗口、后台移出屏幕防断帧及释放鼠标锁定"))
    p_win.add_argument("-p", "--profile", required=True)
    p_win.add_argument("--restore-sim", action="store_true", default=True, help=tr("Restore OpenXR Simulator window to front", "恢复 OpenXR 模拟器窗口到前台"))
    p_win.add_argument("--no-restore-sim", dest="restore_sim", action="store_false")
    p_win.add_argument("--park-game", action="store_true", help=tr("Move game window off-screen (keeps UE4/DXGI rendering without minimizing)", "将游戏移出屏幕到后台驻留（不最小化，保持满帧渲染）"))
    p_win.add_argument("--minimize-game", action="store_true", help=tr("Minimize the game window (warning: UE4 may pause rendering when minimized)", "最小化游戏窗口（注意：UE4 最小化可能暂停渲染）"))
    p_win.add_argument("--release-mouse", action="store_true", default=True, help=tr("Call Win32 ClipCursor(NULL)", "调用 ClipCursor(NULL) 释放鼠标锁定"))
    p_win.add_argument("--topmost", action="store_true", help=tr("Pin OpenXR Simulator window on top", "置顶模拟器窗口"))

    p_ctl = sub.add_parser("control", help=tr("Interactive pure-keyboard 6DOF HMD (with Q/E barrel roll) + customizable VR controller + Xbox gamepad driver", "交互式纯键盘 6DOF（含 Q/E 桶滚）+ 自定义 VR 手柄 + Xbox 手柄控制器"))
    p_ctl.add_argument("-p", "--profile", required=True)
    p_ctl.add_argument("--keymap", default=None, help="Path or name of custom keymap JSON (default: keymaps/default.json)")
    p_ctl.add_argument("--show-keymap", action="store_true", help="Print resolved keymap JSON and exit")
    p_ctl.add_argument("--no-unclip", action="store_true", help="Disable automatic ClipCursor(NULL) anti-mouse-trap guard")
    p_ctl.add_argument("--no-gamepad", action="store_true", help="Disable DeskEarth-style Xbox/XInput gamepad polling")

    p_viewer = sub.add_parser("viewer", help=tr("Launch standalone out-of-process XRBench Viewer window (decoupled from game process, never steals mouse)", "启动跨进程独立 XRBench 预览器（与游戏解耦、不抢鼠标、支持后台防断帧与中英切换）"))
    p_viewer.add_argument("--mode", choices=["left", "both", "diff"], default="left", help=tr("Initial display mode (F1-F5 switches live)", "初始画面模式（F1-F5 实时切换）"))
    p_viewer.add_argument("--keymap", default=None, help=tr("Custom keymap JSON path (default: keymaps/default.json)", "自定义键位 JSON 路径"))
    p_viewer.add_argument("--adapter", default=None, help=tr("Per-game adapter JSON path (auto-detected from adapters/<Exe>.json)", "游戏专属适配菜单 JSON 路径（默认按进程名自动加载 adapters/<Exe>.json）"))
    p_viewer.add_argument("--freecam", action="store_true", help=tr("Start in Free-Camera 6DOF debug mode instead of Game Control mode", "默认以自由相机 6DOF 调试模式启动"))
    p_viewer.add_argument("--no-gamepad", action="store_true", help=tr("Disable built-in Xbox gamepad (DeskEarth mode)", "禁用内置 Xbox 手柄（DeskEarth 模式）"))
    p_viewer.add_argument("--no-auto-unminimize", action="store_true", help=tr("Disable automatic off-screen park when game is minimized", "禁用自动防最小化断帧"))
    p_viewer.add_argument("--topmost", action="store_true", help=tr("Pin viewer always on top", "预览器窗口始终置顶"))
    p_viewer.add_argument("--detach", action="store_true", help=tr("Launch viewer in background (now default)", "后台启动预览器（现已为默认行为）"))
    p_viewer.add_argument("--wait", action="store_true", help=tr("Block terminal until viewer window closes", "阻塞终端直到预览器窗口关闭"))

    p_rec = sub.add_parser("record", help=tr("Record stereo MP4 video (+ synchronized logs & flicker/stereo analysis)", "录制立体 MP4 视频（含同步日志与闪烁/双眼差异分析）"))
    p_rec.add_argument("-p", "--profile", required=True)
    p_rec.add_argument("--source", choices=["window", "burst"], default="window", help="window=continuous live MP4, burst=exact GPU consecutive frames to MP4 + slow-mo")
    p_rec.add_argument("--duration", type=float, default=10.0, help="Recording duration in seconds (window mode)")
    p_rec.add_argument("--frames", type=int, default=60, help="Frame count (burst mode)")
    p_rec.add_argument("--fps", type=float, default=30.0)
    p_rec.add_argument("--slow-fps", type=float, default=8.0, help="Slow-motion MP4 framerate (burst mode)")
    p_rec.add_argument("--eye-mode", choices=["both", "sbs", "left", "single", "right"], default="both", help="Switch preview eye layout before recording")
    p_rec.add_argument("--step-pose", action="store_true")
    p_rec.add_argument("--tag", default=None)
    p_rec.add_argument("--timeout", type=float, default=35.0)
    p_rec.add_argument("--analyze", action="store_true", default=True)
    p_rec.add_argument("--no-analyze", dest="analyze", action="store_false")

    return ap


def main(argv: list[str] | None = None) -> int:
    # Pre-scan --lang so --help itself renders in the requested language
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    for idx, tok in enumerate(raw_argv):
        if tok == "--lang" and idx + 1 < len(raw_argv):
            set_language(raw_argv[idx + 1])
        elif tok.startswith("--lang="):
            set_language(tok.split("=", 1)[1])
    ap = build_parser()
    args = ap.parse_args(raw_argv)
    if args.lang:
        set_language(args.lang)
    dispatch = {
        "profiles": cmd_profiles,
        "doctor": cmd_doctor,
        "status": cmd_status,
        "launch": cmd_launch,
        "inject": cmd_inject,
        "pose": cmd_pose,
        "shot": cmd_shot,
        "burst": cmd_burst,
        "analyze": cmd_analyze,
        "logs": cmd_logs,
        "view": cmd_view,
        "cvar": cmd_cvar,
        "ui": cmd_ui,
        "window": cmd_window,
        "control": cmd_control,
        "viewer": cmd_viewer,
        "record": cmd_record,
    }
    return dispatch[args.command](args)
