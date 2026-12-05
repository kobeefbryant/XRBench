#!/usr/bin/env python3
"""Probe SteamVR action input directly through IVRInput.

Uses Revive's action manifest and vive_controller default bindings so the
result reflects the same path the game uses. Run with SteamVR up; pulse
deskearth_state.py from another shell.
"""
import argparse
import ctypes as C
import os
import time

OPENVR = r"C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\openvr_api.dll"
MANIFEST = r"C:\Tools\XRBench\tools\Revive-3.2.0\Input\action_manifest.json"
VRApplication_Scene = 1
VRApplication_Background = 3
FN = C.WINFUNCTYPE(C.c_int)  # placeholder; real types set per slot


class ActionSet(C.Structure):
    _fields_ = [("ulActionSet", C.c_uint64),
                ("ulRestrictedToDevice", C.c_uint64),
                ("ulSecondaryActionSet", C.c_uint64),
                ("unPadding", C.c_uint32),
                ("nPriority", C.c_int32)]


class DigitalData(C.Structure):
    _fields_ = [("bActive", C.c_bool),
                ("pad0", C.c_byte * 7),
                ("activeOrigin", C.c_uint64),
                ("bState", C.c_bool),
                ("bChanged", C.c_bool),
                ("pad1", C.c_byte * 2),
                ("fUpdateTime", C.c_float),
                ("pad2", C.c_byte * 4)]


class AnalogData(C.Structure):
    _fields_ = [("bActive", C.c_bool),
                ("pad0", C.c_byte * 7),
                ("activeOrigin", C.c_uint64),
                ("x", C.c_float), ("y", C.c_float), ("z", C.c_float),
                ("dx", C.c_float), ("dy", C.c_float), ("dz", C.c_float),
                ("fUpdateTime", C.c_float),
                ("pad1", C.c_byte * 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=15.0)
    ap.add_argument("--background", action="store_true")
    args = ap.parse_args()

    api = C.WinDLL(OPENVR)
    api.VR_InitInternal2.restype = C.c_uint32
    api.VR_InitInternal2.argtypes = [C.POINTER(C.c_int), C.c_int, C.c_char_p]
    api.VR_GetGenericInterface.restype = C.c_void_p
    api.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
    api.VR_ShutdownInternal.restype = None
    api.VR_ShutdownInternal.argtypes = []

    err = C.c_int(0)
    app_type = VRApplication_Background if args.background else VRApplication_Scene
    token = api.VR_InitInternal2(C.byref(err), app_type, None)
    print(f"VR_InitInternal2 token={token} err={err.value}", flush=True)
    if err.value != 0:
        return 1
    err = C.c_int(0)
    iface = api.VR_GetGenericInterface(b"IVRInput_010", C.byref(err))
    print(f"IVRInput_010 ptr=0x{iface:X} err={err.value}", flush=True)
    if not iface or err.value != 0:
        api.VR_ShutdownInternal()
        return 1

    vtable = C.cast(iface, C.POINTER(C.POINTER(C.c_void_p))).contents
    def slot(index, restype, *argtypes):
        return C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(vtable[index])

    set_manifest = slot(0, C.c_int, C.c_char_p)
    get_action_set = slot(1, C.c_int, C.c_char_p, C.POINTER(C.c_uint64))
    get_action = slot(2, C.c_int, C.c_char_p, C.POINTER(C.c_uint64))
    get_source = slot(3, C.c_int, C.c_char_p, C.POINTER(C.c_uint64))
    update_state = slot(4, C.c_int, C.POINTER(ActionSet), C.c_uint32, C.c_uint32)
    get_digital = slot(5, C.c_int, C.c_uint64, C.POINTER(DigitalData),
                       C.c_uint32, C.c_uint64)
    get_analog = slot(6, C.c_int, C.c_uint64, C.POINTER(AnalogData),
                      C.c_uint32, C.c_uint64)

    try:
        rc = set_manifest(iface, MANIFEST.encode())
        print(f"SetActionManifestPath rc={rc}", flush=True)
        set_handle = C.c_uint64()
        rc = get_action_set(iface, b"/actions/touch", C.byref(set_handle))
        print(f"GetActionSetHandle rc={rc} handle={set_handle.value}", flush=True)
        if rc != 0:
            return 1
        names = [b"/actions/touch/in/IndexTrigger",
                 b"/actions/touch/in/Button_IndexTrigger",
                 b"/actions/touch/in/Touch_IndexTrigger",
                 b"/actions/touch/in/Button_HandTrigger",
                 b"/actions/touch/in/Pose"]
        handles = {}
        for name in names:
            h = C.c_uint64()
            rc = get_action(iface, name, C.byref(h))
            handles[name] = h.value
            print(f"GetActionHandle {name.decode()} rc={rc} handle={h.value}", flush=True)
        right = C.c_uint64()
        rc = get_source(iface, b"/user/hand/right", C.byref(right))
        print(f"GetInputSourceHandle right rc={rc} handle={right.value}", flush=True)

        active = ActionSet(set_handle.value, 0, 0, 0, 0)
        deadline = time.time() + args.seconds
        last = None
        frame = 0
        while time.time() < deadline:
            frame += 1
            rc = update_state(iface, C.byref(active), C.sizeof(ActionSet), 1)
            dig = DigitalData()
            rc2 = get_digital(iface, handles[names[1]], C.byref(dig),
                              C.sizeof(DigitalData), right.value)
            ana = AnalogData()
            rc3 = get_analog(iface, handles[names[0]], C.byref(ana),
                             C.sizeof(AnalogData), right.value)
            touch = DigitalData()
            rc4 = get_digital(iface, handles[names[2]], C.byref(touch),
                              C.sizeof(DigitalData), right.value)
            sig = (rc, dig.bActive, dig.bState, round(ana.x, 3),
                   touch.bActive, touch.bState, rc2, rc3, rc4)
            if sig != last:
                print(f"[{time.strftime('%H:%M:%S')}] upd={rc} "
                      f"btn.active={dig.bActive} btn.state={dig.bState} "
                      f"analog.active={ana.bActive} idx={ana.x:.3f} "
                      f"touch.active={touch.bActive} touch.state={touch.bState} "
                      f"rc(dig,ana,touch)=({rc2},{rc3},{rc4})", flush=True)
                last = sig
            time.sleep(0.05)
    finally:
        api.VR_ShutdownInternal()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
