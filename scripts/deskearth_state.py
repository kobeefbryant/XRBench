#!/usr/bin/env python3
"""Write DesktopEarthVR shared-state controls directly (no SDL bridge).

The driver maps:
  hands[0]=left, hands[1]=right; inputs[0]=left, inputs[1]=right.
Buttons are bit flags: TriggerClick=1, Grip=2, ApplicationMenu=4, System=8,
TrackpadTouch=16, TrackpadClick=32, A=64, X=128, Y=256.

Example:
  deskearth_state.py --hand right --trigger 1.0 --buttons TriggerClick --hold 0.3
  deskearth_state.py --hand right --trackpad 0,-0.5 --buttons TrackpadTouch
  deskearth_state.py --hand right --buttons A --hold 0.3
  deskearth_state.py --hand left --buttons X,Y --hold 0.3
  deskearth_state.py --hmd 0,1.65,0,0 --hold 0.1
"""
import argparse
import ctypes as C
import ctypes.wintypes as wt
import math
import time

MAP_NAME = r"Local\DesktopEarthVRSharedStateV1"
FILE_MAP_ALL_ACCESS = 0xF001F
MAGIC = 0x52564544
FLAG_BRIDGE = 1
FLAG_CONTROLLER = 2
BUTTONS = {
    "TriggerClick": 1, "Grip": 2, "ApplicationMenu": 4, "System": 8,
    "TrackpadTouch": 16, "TrackpadClick": 32, "A": 64, "X": 128, "Y": 256,
}

class Pose(C.Structure):
    _fields_ = [("position", C.c_double * 3), ("rotation", C.c_double * 4)]

class ControllerInput(C.Structure):
    _fields_ = [("trigger", C.c_float), ("trackpad_x", C.c_float),
                ("trackpad_y", C.c_float), ("buttons", C.c_uint32)]

class SharedPayload(C.Structure):
    _fields_ = [
        ("heartbeat_ms", C.c_uint64), ("bridge_pid", C.c_uint32),
        ("flags", C.c_uint32), ("controller_kind", C.c_uint32),
        ("navigation_mode", C.c_uint32), ("controller_name", C.c_char * 128),
        ("hmd", Pose), ("hands", Pose * 2), ("inputs", ControllerInput * 2),
    ]

class SharedState(C.Structure):
    _fields_ = [("magic", C.c_uint32), ("version_major", C.c_uint16),
                ("version_minor", C.c_uint16), ("struct_size", C.c_uint32),
                ("sequence", C.c_long), ("payload", SharedPayload)]

k32 = C.WinDLL("kernel32", use_last_error=True)
k32.OpenFileMappingW.restype = wt.HANDLE
k32.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
k32.MapViewOfFile.restype = C.c_void_p
k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, C.c_size_t]
k32.UnmapViewOfFile.argtypes = [C.c_void_p]
k32.GetTickCount64.restype = C.c_ulonglong
k32.GetTickCount64.argtypes = []

def open_state():
    h = k32.OpenFileMappingW(FILE_MAP_ALL_ACCESS, False, MAP_NAME)
    if not h:
        raise SystemExit(f"OpenFileMapping failed: {C.get_last_error()} (is the bridge running?)")
    ptr = k32.MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, C.sizeof(SharedState))
    if not ptr:
        raise SystemExit(f"MapViewOfFile failed: {C.get_last_error()}")
    st = C.cast(ptr, C.POINTER(SharedState)).contents
    if st.magic != MAGIC:
        raise SystemExit(f"bad magic 0x{st.magic:X}")
    if st.struct_size != C.sizeof(SharedState):
        print(f"warning: struct_size={st.struct_size} local={C.sizeof(SharedState)}")
    return h, ptr, st

def write_payload(st, payload):
    st.sequence += 1
    if st.sequence % 2 == 0:
        st.sequence += 1
    C.memmove(C.addressof(st) + SharedState.payload.offset,
              C.byref(payload), C.sizeof(payload))
    st.sequence += 1

def default_payload():
    p = SharedPayload()
    # Driver compares heartbeat against GetTickCount64 (uptime ms), not epoch.
    p.heartbeat_ms = k32.GetTickCount64()
    p.bridge_pid = 0
    p.flags = FLAG_BRIDGE | FLAG_CONTROLLER
    p.controller_kind = 1
    p.hmd.position[:] = (0.0, 1.65, 0.0)
    p.hmd.rotation[:] = (1.0, 0.0, 0.0, 0.0)
    p.hands[0].position[:] = (-0.25, 1.25, -0.45)
    p.hands[1].position[:] = (0.25, 1.25, -0.45)
    p.hands[0].rotation[:] = (1.0, 0.0, 0.0, 0.0)
    p.hands[1].rotation[:] = (1.0, 0.0, 0.0, 0.0)
    return p

def parse_floats(s):
    return [float(x) for x in s.split(",")]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hand", choices=["left", "right"], default="right")
    ap.add_argument("--trigger", type=float, default=0.0)
    ap.add_argument("--trackpad", help="x,y")
    ap.add_argument("--buttons", default="")
    ap.add_argument("--hand-pos", help="x,y,z for selected hand")
    ap.add_argument("--hand-rot", help="w,x,y,z quaternion")
    ap.add_argument("--hmd", help="x,y,z")
    ap.add_argument("--yaw", type=float, default=None, help="HMD yaw degrees")
    ap.add_argument("--hold", type=float, default=0.0)
    ap.add_argument("--keep", action="store_true", help="leave selected state after hold")
    args = ap.parse_args()

    h, ptr, st = open_state()
    p = default_payload()
    idx = 0 if args.hand == "left" else 1
    if args.hand_pos:
        p.hands[idx].position[:] = parse_floats(args.hand_pos)
    if args.hand_rot:
        p.hands[idx].rotation[:] = parse_floats(args.hand_rot)
    if args.hmd:
        p.hmd.position[:] = parse_floats(args.hmd)
    if args.yaw is not None:
        a = math.radians(args.yaw) / 2.0
        p.hmd.rotation[:] = (math.cos(a), 0.0, math.sin(a), 0.0)
    p.inputs[idx].trigger = max(0.0, min(1.0, args.trigger))
    if args.trackpad:
        p.inputs[idx].trackpad_x, p.inputs[idx].trackpad_y = parse_floats(args.trackpad)
    for name in filter(None, (x.strip() for x in args.buttons.split(","))):
        p.inputs[idx].buttons |= BUTTONS[name]
    def push(payload, seconds):
        deadline = time.time() + seconds
        while True:
            payload.heartbeat_ms = k32.GetTickCount64()
            write_payload(st, payload)
            if time.time() >= deadline:
                break
            time.sleep(0.02)

    print(f"wrote hand={args.hand} trigger={args.trigger} buttons=0x{p.inputs[idx].buttons:X}", flush=True)
    if args.hold:
        push(p, args.hold)
        if not args.keep:
            p.inputs[idx].trigger = 0.0
            p.inputs[idx].buttons = 0
            p.inputs[idx].trackpad_x = p.inputs[idx].trackpad_y = 0.0
            push(p, 0.25)
            print("released", flush=True)
    else:
        p.heartbeat_ms = k32.GetTickCount64()
        write_payload(st, p)
    k32.UnmapViewOfFile(ptr)
    k32.CloseHandle(h)

if __name__ == "__main__":
    main()
