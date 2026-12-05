#!/usr/bin/env python3
"""Poll OVR input through official Revive and print changes.

Verifies the whole chain: deskearth shared state -> SteamVR -> Revive ->
ovr_GetInputState. Run while SteamVR is up; pulse controls with
deskearth_state.py from another shell.
"""
import argparse
import ctypes as C
import os
import time

REVIVE = r"C:\Tools\XRBench\tools\Revive-3.2.0\LibRevive64.dll"
MANIFEST = r"C:\Tools\XRBench\tools\Revive-3.2.0\Input\action_manifest.json"

ovrControllerType_LTouch = 0x00000001
ovrControllerType_RTouch = 0x00000002
ovrControllerType_Gamepad = 0x00000010
TYPE_NAMES = {1: "LTouch", 2: "RTouch", 3: "Touch", 4: "Remote", 0x10: "Gamepad"}


class InputState(C.Structure):
    # only the stable prefix of ovrInputState; buffer padded below
    _fields_ = [
        ("Time", C.c_double),
        ("ControllerType", C.c_int),
        ("Buttons", C.c_uint32),
        ("Touches", C.c_uint32),
        ("IndexTrigger", C.c_float * 2),
        ("HandTrigger", C.c_float * 2),
        ("Thumbstick", C.c_float * 4),
    ]


class PaddedState(C.Structure):
    _fields_ = [("prefix", InputState), ("pad", C.c_byte * 400)]


class InitParams(C.Structure):
    _fields_ = [("RequestedMinorVersion", C.c_uint32),
                ("LogCallback", C.c_void_p),
                ("UserData", C.c_void_p),
                ("ConnectionTimeoutMS", C.c_uint32),
                ("Flags", C.c_uint32)]


class SessionStatus(C.Structure):
    _fields_ = [(n, C.c_ubyte) for n in
                ("IsVisible", "HmdPresent", "HmdMounted", "DisplayLost",
                 "ShouldQuit", "ShouldRecenter", "HasInputFocus", "OverlayPresent")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=20.0)
    args = ap.parse_args()

    os.environ["REVIVE_ACTION_MANIFEST"] = MANIFEST
    os.add_dll_directory(os.path.dirname(REVIVE))
    os.add_dll_directory(r"D:\Oculus\Support\oculus-runtime")
    dll = C.WinDLL(REVIVE)
    dll.ovr_Initialize.restype = C.c_int
    dll.ovr_Initialize.argtypes = [C.POINTER(InitParams)]
    dll.ovr_Create.restype = C.c_int
    dll.ovr_Create.argtypes = [C.POINTER(C.c_void_p), C.c_void_p]
    dll.ovr_GetInputState.restype = C.c_int
    dll.ovr_GetInputState.argtypes = [C.c_void_p, C.c_int, C.POINTER(PaddedState)]
    dll.ovr_GetSessionStatus.restype = C.c_int
    dll.ovr_GetSessionStatus.argtypes = [C.c_void_p, C.POINTER(SessionStatus)]
    dll.ovr_GetConnectedControllerTypes.restype = C.c_uint
    dll.ovr_GetConnectedControllerTypes.argtypes = [C.c_void_p]
    dll.ovr_WaitToBeginFrame.restype = C.c_int
    dll.ovr_WaitToBeginFrame.argtypes = [C.c_void_p, C.c_longlong]
    dll.ovr_Destroy.restype = C.c_int
    dll.ovr_Destroy.argtypes = [C.c_void_p]

    params = InitParams(32, None, None, 10000, 0)
    rc = dll.ovr_Initialize(C.byref(params))
    print(f"ovr_Initialize rc={rc}", flush=True)
    if rc < 0:
        return 1
    session = C.c_void_p()
    luid = C.c_byte * 8
    rc = dll.ovr_Create(C.byref(session), C.byref(luid()))
    print(f"ovr_Create rc={rc} session={session.value}", flush=True)
    if rc < 0:
        return 1
    print(f"connected controllers: 0x{dll.ovr_GetConnectedControllerTypes(session):X}",
          flush=True)

    deadline = time.time() + args.seconds
    last = {}
    last_track_print = 0.0
    frame = 0
    try:
        while time.time() < deadline:
            frame += 1
            rc = dll.ovr_WaitToBeginFrame(session, frame)
            if frame == 1:
                print(f"ovr_WaitToBeginFrame rc={rc}", flush=True)
            for ctype in (ovrControllerType_LTouch, ovrControllerType_RTouch):
                st = PaddedState()
                rc = dll.ovr_GetInputState(session, ctype, C.byref(st))
                p = st.prefix
                sig = (rc, p.Buttons, p.Touches, round(p.IndexTrigger[0], 3),
                       round(p.IndexTrigger[1], 3), round(p.HandTrigger[0], 3),
                       round(p.HandTrigger[1], 3), round(p.Thumbstick[0], 3),
                       round(p.Thumbstick[1], 3))
                if last.get(ctype) != sig:
                    print(f"[{time.strftime('%H:%M:%S')}] {TYPE_NAMES.get(ctype, ctype)} "
                          f"rc={rc} buttons=0x{p.Buttons:08X} touches=0x{p.Touches:08X} "
                          f"idx=({p.IndexTrigger[0]:.3f},{p.IndexTrigger[1]:.3f}) "
                          f"hand=({p.HandTrigger[0]:.3f},{p.HandTrigger[1]:.3f}) "
                          f"stick=({p.Thumbstick[0]:.3f},{p.Thumbstick[1]:.3f})",
                          flush=True)
                    last[ctype] = sig
            now = time.time()
            if now - last_track_print > 2.0:
                last_track_print = now
                status = SessionStatus()
                rc = dll.ovr_GetSessionStatus(session, C.byref(status))
                connected = dll.ovr_GetConnectedControllerTypes(session)
                print(f"[{time.strftime('%H:%M:%S')}] session rc={rc} "
                      f"connected=0x{connected:X} "
                      + " ".join(f"{n}={getattr(status, n)}"
                                 for n, _ in status._fields_), flush=True)
            time.sleep(0.05)
    finally:
        dll.ovr_Destroy(session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
