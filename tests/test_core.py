"""Unit tests for XRBench core config, OpenXR-Sim IPC, stereo/flicker analyzer, and CLI."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from xrbench.backends.openxr_sim import OpenXRSimBackend
from xrbench.cli import build_parser, main as cli_main
from xrbench.config import list_profiles, load_profile
from xrbench.diagnostics.stereo_analyzer import analyze_burst, analyze_stereo_image
from xrbench.diagnostics.video_recorder import encode_burst_to_mp4


def _make_sbs_frame(
    w: int = 160,
    h: int = 120,
    *,
    right_box_color: tuple[int, int, int] | None = None,
    left_box_color: tuple[int, int, int] | None = None,
) -> Image.Image:
    im = Image.new("RGB", (w * 2, h), (30, 40, 50))
    dl = ImageDraw.Draw(im)
    # Shared static landmark in both eyes (with slight 4px stereo parallax)
    dl.rectangle([40, 30, 90, 90], fill=(120, 140, 160))
    dl.rectangle([w + 36, 30, w + 86, 90], fill=(120, 140, 160))
    if left_box_color is not None:
        dl.rectangle([50, 40, 80, 80], fill=left_box_color)
    if right_box_color is not None:
        dl.rectangle([w + 46, 40, w + 76, 80], fill=right_box_color)
    return im


class TestXRBenchCore(unittest.TestCase):
    def test_profiles_load(self) -> None:
        names = list_profiles()
        self.assertIn("hogwarts_legacy_uevr", names)
        self.assertIn("lone_echo_2", names)
        self.assertIn("generic_uevr", names)
        hl = load_profile("hogwarts_legacy_uevr")
        self.assertEqual(hl.backend, "openxr_sim")
        self.assertEqual(hl.injector, "uevr")
        self.assertEqual(hl.effective_process_name, "HogwartsLegacy.exe")

    def test_openxr_sim_ipc_writes(self) -> None:
        prof = load_profile("hogwarts_legacy_uevr")
        with tempfile.TemporaryDirectory() as td:
            prof.backend_options["ipc_dir"] = td
            backend = OpenXRSimBackend(prof)
            self.assertTrue(backend.set_head_pose((0.1, 1.65, -0.2), yaw=15.0, pitch=-5.0, roll=0.0))
            hp = json.loads((Path(td) / "head_pose_command.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(hp["yaw"], 15.0)
            self.assertAlmostEqual(hp["y"], 1.65)

            self.assertTrue(backend.set_controller("right", pos=(0.2, 1.3, -0.4), trigger=0.9, button_a=True))
            cp = json.loads((Path(td) / "controller_pose_command.json").read_text(encoding="utf-8"))
            self.assertEqual(cp["hand"], 1)
            self.assertAlmostEqual(cp["trigger"], 0.9)
            self.assertTrue(cp["buttonA"])

            env = backend.prepare_launch_env({})
            self.assertIn("XR_RUNTIME_JSON", env)
            self.assertTrue(env["XR_RUNTIME_JSON"].endswith("openxr_simulator.json"))

    def test_stereo_analyzer_clean_vs_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            clean_path = Path(td) / "clean.png"
            _make_sbs_frame().save(clean_path)
            res_clean = analyze_stereo_image(clean_path, out_dir=Path(td) / "out_clean")
            self.assertFalse(res_clean["stereo_mismatch_detected"])
            self.assertLess(res_clean["mean_abs_diff"], 3.0)

            bad_path = Path(td) / "mismatch.png"
            # Simulate glass reflection appearing bright in Right eye only
            _make_sbs_frame(right_box_color=(250, 250, 250)).save(bad_path)
            res_bad = analyze_stereo_image(bad_path, out_dir=Path(td) / "out_bad")
            self.assertTrue(res_bad["stereo_mismatch_detected"])
            self.assertGreater(res_bad["hotspot_count"], 0)
            self.assertTrue(Path(res_bad["visual_diff"]).exists())

    def test_burst_flicker_analyzer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "burst"
            bdir.mkdir()
            # Alternate bright/dark patch in Right eye every frame (classic temporal flicker)
            for i in range(10):
                color = (240, 240, 240) if (i % 2 == 0) else (20, 20, 20)
                _make_sbs_frame(right_box_color=color).save(bdir / f"burst_{i:03d}.bmp")
            res = analyze_burst(bdir, out_dir=Path(td) / "analysis")
            self.assertTrue(res["flicker_detected"])
            self.assertFalse(res["left_eye_flicker"]["flicker_detected"])
            self.assertTrue(res["right_eye_flicker"]["flicker_detected"])
            self.assertGreater(res["flicker_asymmetry"], 0.03)
            self.assertTrue(Path(res["flicker_heatmap"]).exists())

    def test_cli_parser_and_profiles_cmd(self) -> None:
        ap = build_parser()
        ns = ap.parse_args(["burst", "-p", "hogwarts_legacy_uevr", "--frames", "12"])
        self.assertEqual(ns.command, "burst")
        self.assertEqual(ns.frames, 12)
        ns_rec = ap.parse_args(["record", "-p", "hogwarts_legacy_uevr", "--source", "burst", "--frames", "45"])
        self.assertEqual(ns_rec.command, "record")
        self.assertEqual(ns_rec.source, "burst")
        self.assertEqual(ns_rec.frames, 45)
        ns_view = ap.parse_args(["view", "-p", "hogwarts_legacy_uevr", "--mode", "left", "--persist"])
        self.assertEqual(ns_view.command, "view")
        self.assertEqual(ns_view.mode, "left")
        self.assertTrue(ns_view.persist)
        ns_cvar = ap.parse_args(["cvar", "-p", "hogwarts_legacy_uevr", "--set", "r.LightCulling.Quality=0", "--get", "r.LightCulling.Quality"])
        self.assertEqual(ns_cvar.command, "cvar")
        self.assertEqual(ns_cvar.set, ["r.LightCulling.Quality=0"])
        ns_ui = ap.parse_args(["ui", "-p", "hogwarts_legacy_uevr", "--target", "game", "--click", "0.5,0.5", "--norm", "--key", "insert"])
        self.assertEqual(ns_ui.command, "ui")
        self.assertTrue(ns_ui.norm)
        self.assertEqual(cli_main(["profiles"]), 0)

    def test_uevr_ipc_and_ui_helpers(self) -> None:
        import json as _json
        import threading
        from xrbench.diagnostics.uevr_ipc import parse_kv_list, send_uevr_command
        from xrbench.diagnostics.window_automation import resolve_vk

        self.assertEqual(parse_kv_list(["a=1", "b=2.5", "c=hello"]), {"a": 1, "b": 2.5, "c": "hello"})
        self.assertEqual(resolve_vk("insert"), 0x2D)
        self.assertEqual(resolve_vk("b"), ord("B"))

        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            data_dir = pdir / "data"
            data_dir.mkdir()

            def _responder() -> None:
                cmd_file = data_dir / "xrbench_cmd.json"
                ack_file = data_dir / "xrbench_ack.json"
                for _ in range(50):
                    if cmd_file.exists():
                        cmd = _json.loads(cmd_file.read_text(encoding="utf-8"))
                        ack_file.write_text(_json.dumps({"id": cmd["id"], "ok": True}), encoding="utf-8")
                        return
                    import time as _t
                    _t.sleep(0.02)

            t = threading.Thread(target=_responder, daemon=True)
            t.start()
            ack = send_uevr_command(pdir, cvars={"r.LightCulling.Quality": 0}, timeout=2.0)
            self.assertTrue(ack["ok"])

    def test_manifest_bare_library_path_flagged(self) -> None:
        import json as _json
        from xrbench.backends.openxr_sim import OpenXRSimBackend
        from xrbench.config import GameProfile

        with tempfile.TemporaryDirectory() as td:
            sim_dir = Path(td)
            (sim_dir / "openxr_simulator.dll").write_bytes(b"MZ")
            (sim_dir / "openxr_simulator.json").write_text(
                _json.dumps({"file_format_version": "1.0.0", "runtime": {"library_path": "openxr_simulator.dll"}}),
                encoding="utf-8",
            )
            prof = GameProfile(
                name="test_bare",
                display_name="Test",
                backend="openxr_sim",
                injector="none",
                backend_options={"openxr_sim_dir": str(sim_dir)},
            )
            checks = {c["name"]: c for c in OpenXRSimBackend(prof).doctor()}
            self.assertFalse(checks["manifest_library_path"]["ok"])

            (sim_dir / "openxr_simulator.json").write_text(
                _json.dumps({"file_format_version": "1.0.0", "runtime": {"library_path": ".\\openxr_simulator.dll"}}),
                encoding="utf-8",
            )
            checks2 = {c["name"]: c for c in OpenXRSimBackend(prof).doctor()}
            self.assertTrue(checks2["manifest_library_path"]["ok"])

    def test_keyboard_control_barrel_roll_and_custom_keymap(self) -> None:
        import json as _json
        from xrbench.control import KeyboardVRController, Pose6DOF, load_keymap

        cfg = load_keymap()
        ctl = KeyboardVRController(cfg, initial_head=Pose6DOF(0.0, 1.65, 0.0, 0.0, 0.0, 0.0))

        # Test continuous barrel roll (Q = roll left, E = roll right) + level reset (R)
        r1 = ctl.step(1.0, {"head_roll_left"})
        self.assertTrue(r1["head_dirty"])
        self.assertAlmostEqual(ctl.head.roll, 90.0, places=3)
        ctl.step(1.5, {"head_roll_left"})  # wraps past +180 -> -135
        self.assertAlmostEqual(ctl.head.roll, -135.0, places=3)
        ctl.step(0.1, {"head_reset_roll"})
        self.assertAlmostEqual(ctl.head.roll, 0.0, places=3)

        # Test head forward movement & hand cycle + controller translation/rotation/buttons
        r2 = ctl.step(0.5, {"head_forward", "hand_cycle"})
        self.assertTrue(r2["head_dirty"])
        self.assertLess(ctl.head.z, 0.0)
        self.assertEqual(ctl.active_hand, "left")

        r3 = ctl.step(0.5, {"ctrl_forward", "ctrl_roll_right", "ctrl_trigger", "ctrl_button_a", "ctrl_stick_up"})
        self.assertIn("left", r3["hands_dirty"])
        self.assertEqual(ctl.left.trigger, 1.0)
        self.assertTrue(ctl.left.button_a)
        self.assertEqual(ctl.left.stick_y, 1.0)
        self.assertLess(ctl.left.pose.roll, 0.0)

        # Test custom JSON keymap override
        with tempfile.TemporaryDirectory() as td:
            km = Path(td) / "custom.json"
            km.write_text(_json.dumps({"name": "custom_test", "bindings": {"head_roll_left": "u", "ctrl_trigger": "space"}}), encoding="utf-8")
            custom_cfg = load_keymap(km)
            self.assertEqual(custom_cfg.bindings["head_roll_left"], "u")
            self.assertEqual(custom_cfg.bindings["ctrl_trigger"], "space")
            self.assertEqual(custom_cfg.bindings["head_roll_right"], "e")  # inherits default

        ap = build_parser()
        ns_ctl = ap.parse_args(["control", "-p", "hogwarts_legacy_uevr", "--show-keymap"])
        self.assertEqual(ns_ctl.command, "control")
        self.assertTrue(ns_ctl.show_keymap)
        ns_win = ap.parse_args(["window", "-p", "hogwarts_legacy_uevr", "--minimize-game"])
        self.assertEqual(ns_win.command, "window")
        self.assertTrue(ns_win.minimize_game)
        ns_viewer = ap.parse_args(["viewer", "--mode", "diff", "--detach"])
        self.assertEqual(ns_viewer.command, "viewer")
        self.assertEqual(ns_viewer.mode, "diff")
        self.assertTrue(ns_viewer.detach)

    def test_burst_to_mp4_encoding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "burst"
            bdir.mkdir()
            for i in range(6):
                color = (240, 240, 240) if (i % 2 == 0) else (20, 20, 20)
                _make_sbs_frame(right_box_color=color).save(bdir / f"burst_{i:03d}.bmp")
            out_mp4 = encode_burst_to_mp4(bdir, Path(td) / "stereo_test.mp4", fps=10.0)
            self.assertTrue(out_mp4.exists())
            self.assertGreater(out_mp4.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
