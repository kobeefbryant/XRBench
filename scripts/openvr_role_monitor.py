#!/usr/bin/env python3
"""Monitor SteamVR controller role assignment via IVRSystem_026."""
import argparse
import ctypes as C
import time

OPENVR = r"C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\openvr_api.dll"
VRApplication_Background = 3
IDX_DISPLAY_ON_DESKTOP = 10
IDX_ROLE_INDEX = 18
IDX_DEVICE_CLASS = 20
IDX_CONNECTED = 21
IDX_INPUT_AVAILABLE = 42


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=30.0)
    args = ap.parse_args()

    api = C.WinDLL(OPENVR)
    api.VR_InitInternal2.restype = C.c_uint32
    api.VR_InitInternal2.argtypes = [C.POINTER(C.c_int), C.c_int, C.c_char_p]
    api.VR_GetGenericInterface.restype = C.c_void_p
    api.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
    api.VR_ShutdownInternal.restype = None
    api.VR_ShutdownInternal.argtypes = []

    err = C.c_int(0)
    api.VR_InitInternal2(C.byref(err), VRApplication_Background, None)
    if err.value:
        print("init error", err.value)
        return 1
    iface = api.VR_GetGenericInterface(b"IVRSystem_026", C.byref(err))
    if not iface or err.value:
        print("interface error", err.value)
        api.VR_ShutdownInternal()
        return 1
    vtable = C.cast(iface, C.POINTER(C.POINTER(C.c_void_p))).contents

    def slot(i, restype, *argtypes):
        return C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(vtable[i])

    display_on_desktop = slot(IDX_DISPLAY_ON_DESKTOP, C.c_bool)
    role_index = slot(IDX_ROLE_INDEX, C.c_uint32, C.c_int)
    device_class = slot(IDX_DEVICE_CLASS, C.c_int, C.c_uint32)
    connected = slot(IDX_CONNECTED, C.c_bool, C.c_uint32)
    input_available = slot(IDX_INPUT_AVAILABLE, C.c_bool)

    last = None
    deadline = time.time() + args.seconds
    try:
        while time.time() < deadline:
            left = role_index(iface, 1)
            right = role_index(iface, 2)
            state = (left, right, input_available(iface), display_on_desktop(iface))
            if state != last:
                detail = " ".join(
                    f"dev{i}:class={device_class(iface, i)}:conn={connected(iface, i)}"
                    for i in (0, 1, 2))
                print(f"[{time.strftime('%H:%M:%S')}] left={left} right={right} "
                      f"input={state[2]} desktop={state[3]} | {detail}", flush=True)
                last = state
            time.sleep(0.5)
    finally:
        api.VR_ShutdownInternal()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
