"""Interactive pure-keyboard 6DOF HMD (with barrel roll) + customizable VR controller driver.

Uses Win32 GetAsyncKeyState polling (zero extra pip dependencies) so keyboard input
works seamlessly even while looking at the OpenXR Simulator or SteamVR preview window,
with F10 pause/resume and F9 anti-mouse-trap ClipCursor guard.
"""
from __future__ import annotations

import ctypes
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from xrbench.backends.base import VRBackend
from xrbench.backends.openxr_sim import OpenXRSimBackend
from xrbench.config import REPO_ROOT
from xrbench.i18n import tr
from xrbench.diagnostics.video_recorder import send_view_hotkey
from xrbench.diagnostics.window_automation import (
    release_mouse_clip,
    resolve_vk,
    restore_simulator_window,
)

DEFAULT_KEYMAP_PATH = REPO_ROOT / "keymaps" / "default.json"


@dataclass
class Pose6DOF:
    x: float = 0.0
    y: float = 1.65
    z: float = 0.0
    yaw: float = 0.0    # degrees (+left / CCW around Y)
    pitch: float = 0.0  # degrees (+up)
    roll: float = 0.0   # degrees (+CCW / barrel roll)


@dataclass
class ControllerState:
    pose: Pose6DOF = field(default_factory=lambda: Pose6DOF(0.25, 1.25, -0.45))
    trigger: float = 0.0
    grip: float = 0.0
    stick_x: float = 0.0
    stick_y: float = 0.0
    button_a: bool = False
    button_b: bool = False
    button_x: bool = False
    button_y: bool = False
    thumbstick_click: bool = False
    menu: bool = False


@dataclass
class ControlConfig:
    name: str
    speeds: dict[str, float]
    bindings: dict[str, str]
    vk_bindings: dict[str, int]


def load_keymap(keymap_path: Path | str | None = None) -> ControlConfig:
    path = Path(keymap_path) if keymap_path else DEFAULT_KEYMAP_PATH
    if not path.exists():
        alt = REPO_ROOT / "keymaps" / f"{path}.json"
        if alt.exists():
            path = alt
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    defaults = json.loads(DEFAULT_KEYMAP_PATH.read_text(encoding="utf-8-sig"))

    speeds = dict(defaults["speeds"])
    speeds.update({k: float(v) for k, v in raw.get("speeds", {}).items()})

    bindings = dict(defaults["bindings"])
    bindings.update({k: str(v).strip().lower() for k, v in raw.get("bindings", {}).items() if v})

    vk_bindings: dict[str, int] = {}
    for action, key_name in bindings.items():
        vk_bindings[action] = resolve_vk(key_name)

    return ControlConfig(
        name=str(raw.get("name") or path.stem),
        speeds=speeds,
        bindings=bindings,
        vk_bindings=vk_bindings,
    )


def _wrap_angle_deg(angle: float) -> float:
    return ((angle + 180.0) % 360.0) - 180.0


class KeyboardVRController:
    """Stateful 6DOF head + dual-hand VR controller integrator."""

    HAND_MODES = ("right", "left", "both")

    def __init__(self, cfg: ControlConfig, *, initial_head: Pose6DOF | None = None) -> None:
        self.cfg = cfg
        self.head = initial_head if initial_head is not None else Pose6DOF()
        self.left = ControllerState(pose=Pose6DOF(-0.25, 1.25, -0.45))
        self.right = ControllerState(pose=Pose6DOF(0.25, 1.25, -0.45))
        self.hand_mode_idx = 0  # "right"
        self.paused = False
        self.unclip_guard = False
        self._prev_edges: dict[str, bool] = {}

    @property
    def active_hand(self) -> str:
        return self.HAND_MODES[self.hand_mode_idx]

    def _rising_edge(self, action: str, pressed: set[str]) -> bool:
        now = action in pressed
        was = self._prev_edges.get(action, False)
        self._prev_edges[action] = now
        return now and not was

    def _target_hands(self) -> list[tuple[str, ControllerState]]:
        mode = self.active_hand
        if mode == "left":
            return [("left", self.left)]
        if mode == "right":
            return [("right", self.right)]
        return [("left", self.left), ("right", self.right)]

    def reset_controllers(self) -> None:
        yaw_rad = math.radians(self.head.yaw)
        fwd_x, fwd_z = -math.sin(yaw_rad), -math.cos(yaw_rad)
        right_x, right_z = math.cos(yaw_rad), -math.sin(yaw_rad)
        for hand_name, ctrl in self._target_hands():
            side = -0.25 if hand_name == "left" else 0.25
            ctrl.pose = Pose6DOF(
                x=self.head.x + fwd_x * 0.45 + right_x * side,
                y=self.head.y - 0.35,
                z=self.head.z + fwd_z * 0.45 + right_z * side,
                yaw=self.head.yaw,
                pitch=0.0,
                roll=0.0,
            )

    def step(self, dt: float, pressed: set[str]) -> dict[str, Any]:
        """Advance head + controller state by `dt` seconds for the pressed action set.

        Returns flags indicating what changed (`head_dirty`, `hands_dirty`, `events`).
        """
        events: list[str] = []

        if self._rising_edge("quit", pressed):
            return {"quit": True, "head_dirty": False, "hands_dirty": [], "events": ["quit"]}
        if self._rising_edge("toggle_pause", pressed):
            self.paused = not self.paused
            events.append("paused" if self.paused else "resumed")
        if self._rising_edge("toggle_unclip_guard", pressed):
            self.unclip_guard = not self.unclip_guard
            events.append("unclip_on" if self.unclip_guard else "unclip_off")
        if self._rising_edge("restore_sim", pressed):
            events.append("restore_sim")
        if self._rising_edge("view_left", pressed):
            events.append("view_left")
        if self._rising_edge("view_both", pressed):
            events.append("view_both")

        if self.paused:
            return {"quit": False, "head_dirty": False, "hands_dirty": [], "events": events}

        if self._rising_edge("hand_cycle", pressed):
            self.hand_mode_idx = (self.hand_mode_idx + 1) % len(self.HAND_MODES)
            events.append(f"hand:{self.active_hand}")

        sp = self.cfg.speeds
        mult = 1.0
        if "speed_boost" in pressed:
            mult *= sp["boost_multiplier"]
        if "speed_fine" in pressed:
            mult *= sp["fine_multiplier"]

        head_dirty = False
        if self._rising_edge("head_reset", pressed):
            self.head = Pose6DOF(0.0, 1.65, 0.0, 0.0, 0.0, 0.0)
            head_dirty = True
            events.append("head_reset")
        if self._rising_edge("head_reset_roll", pressed):
            self.head.roll = 0.0
            head_dirty = True
            events.append("roll_reset")

        # Head rotation (yaw, pitch, and continuous 360-deg barrel roll)
        dyaw = (("head_yaw_left" in pressed) - ("head_yaw_right" in pressed)) * sp["head_turn_dps"] * mult * dt
        dpitch = (("head_pitch_up" in pressed) - ("head_pitch_down" in pressed)) * sp["head_turn_dps"] * mult * dt
        droll = (("head_roll_left" in pressed) - ("head_roll_right" in pressed)) * sp["head_roll_dps"] * mult * dt
        if dyaw or dpitch or droll:
            self.head.yaw = _wrap_angle_deg(self.head.yaw + dyaw)
            self.head.pitch = max(-89.0, min(89.0, self.head.pitch + dpitch))
            self.head.roll = _wrap_angle_deg(self.head.roll + droll)
            head_dirty = True

        # Head translation relative to current head yaw
        fwd = ("head_forward" in pressed) - ("head_backward" in pressed)
        strafe = ("head_right" in pressed) - ("head_left" in pressed)
        vert = ("head_up" in pressed) - ("head_down" in pressed)
        if fwd or strafe or vert:
            yaw_rad = math.radians(self.head.yaw)
            fx, fz = -math.sin(yaw_rad), -math.cos(yaw_rad)
            rx, rz = math.cos(yaw_rad), -math.sin(yaw_rad)
            step_m = sp["head_move_mps"] * mult * dt
            self.head.x += (fx * fwd + rx * strafe) * step_m
            self.head.z += (fz * fwd + rz * strafe) * step_m
            self.head.y += vert * step_m
            head_dirty = True

        # Controller translation, rotation (incl. roll), stick, and buttons
        hands_dirty: list[str] = []
        if self._rising_edge("ctrl_reset", pressed):
            self.reset_controllers()
            hands_dirty = [h for h, _ in self._target_hands()]
            events.append("ctrl_reset")

        cfwd = ("ctrl_forward" in pressed) - ("ctrl_backward" in pressed)
        cright = ("ctrl_right" in pressed) - ("ctrl_left" in pressed)
        cup = ("ctrl_up" in pressed) - ("ctrl_down" in pressed)
        cyaw = (("ctrl_yaw_left" in pressed) - ("ctrl_yaw_right" in pressed)) * sp["ctrl_turn_dps"] * mult * dt
        cpitch = (("ctrl_pitch_up" in pressed) - ("ctrl_pitch_down" in pressed)) * sp["ctrl_turn_dps"] * mult * dt
        croll = (("ctrl_roll_left" in pressed) - ("ctrl_roll_right" in pressed)) * sp["ctrl_turn_dps"] * mult * dt

        trig = 1.0 if "ctrl_trigger" in pressed else 0.0
        grip = 1.0 if "ctrl_grip" in pressed else 0.0
        sx = float(("ctrl_stick_right" in pressed) - ("ctrl_stick_left" in pressed))
        sy = float(("ctrl_stick_up" in pressed) - ("ctrl_stick_down" in pressed))
        btn_a = "ctrl_button_a" in pressed
        btn_b = "ctrl_button_b" in pressed
        btn_x = "ctrl_button_x" in pressed
        btn_y = "ctrl_button_y" in pressed
        btn_stick = "ctrl_thumbstick_click" in pressed
        btn_menu = "ctrl_menu" in pressed

        yaw_rad = math.radians(self.head.yaw)
        fx, fz = -math.sin(yaw_rad), -math.cos(yaw_rad)
        rx, rz = math.cos(yaw_rad), -math.sin(yaw_rad)
        cstep = sp["ctrl_move_mps"] * mult * dt

        for hand_name, ctrl in self._target_hands():
            changed = False
            if cfwd or cright or cup:
                ctrl.pose.x += (fx * cfwd + rx * cright) * cstep
                ctrl.pose.z += (fz * cfwd + rz * cright) * cstep
                ctrl.pose.y += cup * cstep
                changed = True
            if cyaw or cpitch or croll:
                ctrl.pose.yaw = _wrap_angle_deg(ctrl.pose.yaw + cyaw)
                ctrl.pose.pitch = max(-89.0, min(89.0, ctrl.pose.pitch + cpitch))
                ctrl.pose.roll = _wrap_angle_deg(ctrl.pose.roll + croll)
                changed = True
            if (
                ctrl.trigger != trig
                or ctrl.grip != grip
                or ctrl.stick_x != sx
                or ctrl.stick_y != sy
                or ctrl.button_a != btn_a
                or ctrl.button_b != btn_b
                or ctrl.button_x != btn_x
                or ctrl.button_y != btn_y
                or ctrl.thumbstick_click != btn_stick
                or ctrl.menu != btn_menu
            ):
                ctrl.trigger = trig
                ctrl.grip = grip
                ctrl.stick_x = sx
                ctrl.stick_y = sy
                ctrl.button_a = btn_a
                ctrl.button_b = btn_b
                ctrl.button_x = btn_x
                ctrl.button_y = btn_y
                ctrl.thumbstick_click = btn_stick
                ctrl.menu = btn_menu
                changed = True
            if changed and hand_name not in hands_dirty:
                hands_dirty.append(hand_name)

        return {
            "quit": False,
            "head_dirty": head_dirty,
            "hands_dirty": hands_dirty,
            "events": events,
        }


class _XInputGamepad(ctypes.Structure):
    _fields_ = [
        ("wButtons", ctypes.c_uint16),
        ("bLeftTrigger", ctypes.c_uint8),
        ("bRightTrigger", ctypes.c_uint8),
        ("sThumbLX", ctypes.c_int16),
        ("sThumbLY", ctypes.c_int16),
        ("sThumbRX", ctypes.c_int16),
        ("sThumbRY", ctypes.c_int16),
    ]


class _XInputState(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_uint32), ("Gamepad", _XInputGamepad)]


def _load_xinput():
    for dll_name in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            return ctypes.WinDLL(dll_name)
        except OSError:
            continue
    return None


def _deadzone(raw: int, dz: float = 0.16) -> float:
    n = raw / 32768.0 if raw < 0 else raw / 32767.0
    if abs(n) < dz:
        return 0.0
    return (n - dz if n > 0 else n + dz) / (1.0 - dz)


def poll_pressed_actions(cfg: ControlConfig) -> set[str]:
    user32 = ctypes.windll.user32
    pressed: set[str] = set()
    for action, vk in cfg.vk_bindings.items():
        if user32.GetAsyncKeyState(vk) & 0x8000:
            pressed.add(action)
    return pressed


def run_keyboard_control(
    backend: VRBackend,
    cfg: ControlConfig,
    *,
    unclip_guard: bool = True,
    game_pid: int | None = None,
    gamepad: bool = True,
) -> int:
    """Run live interactive keyboard 6DOF + barrel-roll + VR controller loop."""
    initial_head = Pose6DOF()
    is_openxr_sim = isinstance(backend, OpenXRSimBackend)
    if is_openxr_sim:
        try:
            st = backend.status().get("runtime_status", {})
            ht = st.get("head_tracking", {})
            p = ht.get("position", {})
            if p:
                initial_head = Pose6DOF(
                    x=float(p.get("x", 0.0)),
                    y=float(p.get("y", 1.65)),
                    z=float(p.get("z", 0.0)),
                    yaw=math.degrees(float(ht.get("yaw", 0.0))),
                    pitch=math.degrees(float(ht.get("pitch", 0.0))),
                    roll=math.degrees(float(ht.get("roll", 0.0))),
                )
        except Exception:
            pass

    ctl = KeyboardVRController(cfg, initial_head=initial_head)
    ctl.unclip_guard = unclip_guard
    b = cfg.bindings

    print(tr(
        f"=== XRBench Keyboard 6DOF & VR Controller Driver ({backend.name} | keymap={cfg.name}) ===",
        f"=== XRBench 纯键盘 6DOF + VR 手柄 / Xbox 手柄控制器 ({backend.name} | 键位={cfg.name}) ===",
    ))
    print(tr(
        f"  Head Move  : {b['head_forward']}/{b['head_backward']}/{b['head_left']}/{b['head_right']} + {b['head_up']}/{b['head_down']}",
        f"  头部移动   : {b['head_forward']}/{b['head_backward']}/{b['head_left']}/{b['head_right']} + {b['head_up']}/{b['head_down']}（上升/下蹲）",
    ))
    print(tr(
        f"  Head Look  : {b['head_yaw_left']}/{b['head_yaw_right']}/{b['head_pitch_up']}/{b['head_pitch_down']} | Barrel Roll: {b['head_roll_left']}/{b['head_roll_right']} (level={b['head_reset_roll']}, reset={b['head_reset']})",
        f"  头部转动   : {b['head_yaw_left']}/{b['head_yaw_right']}/{b['head_pitch_up']}/{b['head_pitch_down']} | 360°桶滚: {b['head_roll_left']}/{b['head_roll_right']} (水平回正={b['head_reset_roll']}, 重置={b['head_reset']})",
    ))
    print(tr(
        f"  Controller : hand={b['hand_cycle']} | move={b['ctrl_forward']}/{b['ctrl_backward']}/{b['ctrl_left']}/{b['ctrl_right']}/{b['ctrl_up']}/{b['ctrl_down']} | rot={b['ctrl_yaw_left']}/{b['ctrl_yaw_right']}/{b['ctrl_pitch_up']}/{b['ctrl_pitch_down']}/{b['ctrl_roll_left']}/{b['ctrl_roll_right']}",
        f"  VR手柄位姿 : 切换左右手={b['hand_cycle']} | 位移={b['ctrl_forward']}/{b['ctrl_backward']}/{b['ctrl_left']}/{b['ctrl_right']}/{b['ctrl_up']}/{b['ctrl_down']} | 旋转/滚转={b['ctrl_yaw_left']}/{b['ctrl_yaw_right']}/{b['ctrl_pitch_up']}/{b['ctrl_pitch_down']}/{b['ctrl_roll_left']}/{b['ctrl_roll_right']}",
    ))
    print(tr(
        f"  Buttons    : trig={b['ctrl_trigger']} grip={b['ctrl_grip']} A/B/X/Y={b['ctrl_button_a']}/{b['ctrl_button_b']}/{b['ctrl_button_x']}/{b['ctrl_button_y']} stick={b['ctrl_stick_up']}{b['ctrl_stick_left']}{b['ctrl_stick_down']}{b['ctrl_stick_right']} click={b['ctrl_thumbstick_click']} menu={b['ctrl_menu']}",
        f"  手柄按键   : 扳机={b['ctrl_trigger']} 握持={b['ctrl_grip']} A/B/X/Y={b['ctrl_button_a']}/{b['ctrl_button_b']}/{b['ctrl_button_x']}/{b['ctrl_button_y']} 摇杆={b['ctrl_stick_up']}{b['ctrl_stick_left']}{b['ctrl_stick_down']}{b['ctrl_stick_right']} 按下={b['ctrl_thumbstick_click']} 菜单={b['ctrl_menu']}",
    ))
    print(tr(
        f"  Utility    : {b['view_left']}=LeftEye | {b['view_both']}=BothEyes | {b['restore_sim']}=RestoreSim | {b['toggle_unclip_guard']}=AntiMouseTrap({ctl.unclip_guard}) | {b['toggle_pause']}=Pause | {b['quit']}=Quit",
        f"  实用快捷键 : {b['view_left']}=仅左眼 | {b['view_both']}=双眼并排 | {b['restore_sim']}=恢复预览窗 | {b['toggle_unclip_guard']}=防抢鼠标守护({ctl.unclip_guard}) | {b['toggle_pause']}=暂停 | {b['quit']}=退出",
    ))
    if is_openxr_sim:
        print(tr(
            "  Tip: For zero mouse stealing & background rendering, prefer `python -m xrbench viewer` (F7 parks game off-screen).",
            "  提示：推荐配合独立预览器 `python -m xrbench viewer` 使用（按 F7 可将游戏移到后台保持渲染且不抢鼠标）。",
        ))

    poll_hz = max(10.0, float(cfg.speeds.get("poll_hz", 50.0)))
    period = 1.0 / poll_hz
    last_t = time.perf_counter()
    last_print = 0.0
    xinput_dll = _load_xinput() if gamepad else None
    xst = _XInputState()
    prev_gp_buttons = 0
    gp_ctrl_mode = False

    try:
        while True:
            now = time.perf_counter()
            dt = min(0.1, max(0.001, now - last_t))
            last_t = now

            if ctl.unclip_guard:
                release_mouse_clip()

            pressed = poll_pressed_actions(cfg)
            res = ctl.step(dt, pressed)

            # Optional DeskEarth-style Xbox Gamepad (XInput) driving HMD + Dual VR Controllers
            if xinput_dll is not None and not ctl.paused and xinput_dll.XInputGetState(0, ctypes.byref(xst)) == 0:
                g = xst.Gamepad
                rising_gp = g.wButtons & ~prev_gp_buttons
                prev_gp_buttons = g.wButtons
                if rising_gp & 0x0020:  # BACK toggles HMD nav vs Dual-Controller thumbstick mode
                    gp_ctrl_mode = not gp_ctrl_mode
                    print(tr(
                        f"\n[xrbench control] Xbox Gamepad mode: {'DUAL_CONTROLLERS' if gp_ctrl_mode else 'HMD_NAV'}",
                        f"\n[xrbench 控制] Xbox 手柄模式切换为: {'双 VR 手柄模式' if gp_ctrl_mode else '头部漫游模式'}",
                    ))
                lx, ly = _deadzone(g.sThumbLX), _deadzone(g.sThumbLY)
                rx, ry = _deadzone(g.sThumbRX), _deadzone(g.sThumbRY)
                lt, rt = g.bLeftTrigger / 255.0, g.bRightTrigger / 255.0
                if not gp_ctrl_mode:
                    if rx or ry or (g.wButtons & 0x0300):
                        ctl.head.yaw = _wrap_angle_deg(ctl.head.yaw - rx * cfg.speeds["head_turn_dps"] * 1.4 * dt)
                        ctl.head.pitch = max(-89.0, min(89.0, ctl.head.pitch + ry * cfg.speeds["head_turn_dps"] * 1.2 * dt))
                        roll_dir = (1.0 if (g.wButtons & 0x0100) else 0.0) - (1.0 if (g.wButtons & 0x0200) else 0.0)
                        ctl.head.roll = _wrap_angle_deg(ctl.head.roll + roll_dir * cfg.speeds["head_roll_dps"] * dt)
                        res["head_dirty"] = True
                    if lx or ly or (g.wButtons & 0x0003):
                        yr = math.radians(ctl.head.yaw)
                        fx, fz = -math.sin(yr), -math.cos(yr)
                        rvx, rvz = math.cos(yr), -math.sin(yr)
                        step_m = cfg.speeds["head_move_mps"] * dt
                        ctl.head.x += (fx * ly + rvx * lx) * step_m
                        ctl.head.z += (fz * ly + rvz * lx) * step_m
                        if g.wButtons & 0x0001:
                            ctl.head.y += step_m * 0.7
                        if g.wButtons & 0x0002:
                            ctl.head.y -= step_m * 0.7
                        res["head_dirty"] = True
                else:
                    ctl.left.stick_x, ctl.left.stick_y = lx, ly
                    ctl.right.stick_x, ctl.right.stick_y = rx, ry
                    ctl.left.grip = 1.0 if (g.wButtons & 0x0100) else 0.0
                    ctl.right.grip = 1.0 if (g.wButtons & 0x0200) else 0.0
                    for hn in ("left", "right"):
                        if hn not in res["hands_dirty"]:
                            res["hands_dirty"].append(hn)
                if lt > 0.05 or rt > 0.05 or (g.wButtons & 0xF0D0):
                    ctl.left.trigger = max(ctl.left.trigger, lt)
                    ctl.right.trigger = max(ctl.right.trigger, rt)
                    ctl.right.button_a = ctl.right.button_a or bool(g.wButtons & 0x1000)
                    ctl.right.button_b = ctl.right.button_b or bool(g.wButtons & 0x2000)
                    ctl.left.button_x = ctl.left.button_x or bool(g.wButtons & 0x4000)
                    ctl.left.button_y = ctl.left.button_y or bool(g.wButtons & 0x8000)
                    ctl.left.thumbstick_click = ctl.left.thumbstick_click or bool(g.wButtons & 0x0040)
                    ctl.right.thumbstick_click = ctl.right.thumbstick_click or bool(g.wButtons & 0x0080)
                    ctl.left.menu = ctl.left.menu or bool(g.wButtons & 0x0010)
                    for hn in ("left", "right"):
                        if hn not in res["hands_dirty"]:
                            res["hands_dirty"].append(hn)
            if res["quit"]:
                print("\n[xrbench control] Exiting.")
                return 0

            for ev in res["events"]:
                if ev == "restore_sim":
                    try:
                        restore_simulator_window(minimize_game_pid=game_pid)
                        print("\n[xrbench control] Restored OpenXR Simulator & released mouse clip.")
                    except Exception as exc:
                        print(f"\n[xrbench control] restore_sim warning: {exc}")
                elif ev == "view_left":
                    try:
                        send_view_hotkey("left")
                    except Exception:
                        pass
                elif ev == "view_both":
                    try:
                        send_view_hotkey("both")
                    except Exception:
                        pass
                else:
                    print(f"\n[xrbench control] {ev}")

            if res["head_dirty"]:
                h = ctl.head
                if is_openxr_sim:
                    backend.set_head_pose(
                        pos=(h.x, h.y, h.z),
                        yaw=math.radians(h.yaw),
                        pitch=math.radians(h.pitch),
                        roll=math.radians(h.roll),
                    )
                else:
                    backend.set_head_pose(pos=(h.x, h.y, h.z), yaw=h.yaw, pitch=h.pitch, roll=h.roll)

            for hand_name in res["hands_dirty"]:
                c = ctl.left if hand_name == "left" else ctl.right
                cp = c.pose
                if is_openxr_sim:
                    backend.set_controller(
                        hand_name,
                        pos=(cp.x, cp.y, cp.z),
                        yaw=math.radians(cp.yaw),
                        pitch=math.radians(cp.pitch),
                        roll=math.radians(cp.roll),
                        trigger=c.trigger,
                        grip=c.grip,
                        stick_x=c.stick_x,
                        stick_y=c.stick_y,
                        button_a=c.button_a,
                        button_b=c.button_b,
                        button_x=c.button_x,
                        button_y=c.button_y,
                        menu=c.menu,
                        thumbstick_click=c.thumbstick_click,
                    )
                else:
                    backend.set_controller(
                        hand_name,
                        pos=(cp.x, cp.y, cp.z),
                        yaw=cp.yaw,
                        pitch=cp.pitch,
                        roll=cp.roll,
                        trigger=c.trigger,
                        grip=c.grip,
                        stick_x=c.stick_x,
                        stick_y=c.stick_y,
                        button_a=c.button_a,
                        button_b=c.button_b,
                        button_x=c.button_x,
                        button_y=c.button_y,
                        menu=c.menu,
                        thumbstick_click=c.thumbstick_click,
                    )

            if now - last_print >= 0.25:
                h = ctl.head
                hand_zh = {"right": "右手", "left": "左手", "both": "双手"}.get(ctl.active_hand, ctl.active_hand)
                state_tag = tr(
                    "PAUSED" if ctl.paused else f"hand={ctl.active_hand}",
                    "已暂停" if ctl.paused else f"手柄={hand_zh}",
                )
                print(
                    tr(
                        f"\r[{state_tag:10s}] HMD pos=({h.x:+.2f},{h.y:+.2f},{h.z:+.2f}) "
                        f"YPR=({h.yaw:+6.1f},{h.pitch:+5.1f},{h.roll:+6.1f}) unclip={'ON' if ctl.unclip_guard else 'OFF'}   ",
                        f"\r[{state_tag:8s}] 头部位置=({h.x:+.2f},{h.y:+.2f},{h.z:+.2f}) "
                        f"偏航/俯仰/滚转=({h.yaw:+6.1f},{h.pitch:+5.1f},{h.roll:+6.1f}) 防抢鼠标={'开' if ctl.unclip_guard else '关'}   ",
                    ),
                    end="",
                    flush=True,
                )
                last_print = now

            sleep_for = period - (time.perf_counter() - now)
            if sleep_for > 0:
                time.sleep(sleep_for)
    except KeyboardInterrupt:
        print("\n[xrbench control] Interrupted.")
        return 0
