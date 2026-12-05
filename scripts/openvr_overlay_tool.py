#!/usr/bin/env python3
"""Find/show/hide OpenVR overlays via IVROverlay_028."""
import argparse
import ctypes as C

OPENVR = r"C:\Program Files (x86)\Steam\steamapps\common\SteamVR\bin\win64\openvr_api.dll"
VRApplication_Background = 3
# IVROverlay vtable indices from headers/openvr.h (IVROverlay_028)
IDX_FIND = 0
IDX_SHOW = 43
IDX_HIDE = 44
IDX_VISIBLE = 45
IDX_DASH_VISIBLE = 68
IDX_SHOW_DASH = 72


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", action="append", default=[])
    ap.add_argument("--action", choices=["status", "hide", "show", "dash"], default="status")
    args = ap.parse_args()
    if not args.key:
        args.key = ["system.systemui", "system.HeadsetView"]

    api = C.WinDLL(OPENVR)
    api.VR_InitInternal2.restype = C.c_uint32
    api.VR_InitInternal2.argtypes = [C.POINTER(C.c_int), C.c_int, C.c_char_p]
    api.VR_GetGenericInterface.restype = C.c_void_p
    api.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
    api.VR_ShutdownInternal.restype = None
    api.VR_ShutdownInternal.argtypes = []

    err = C.c_int(0)
    token = api.VR_InitInternal2(C.byref(err), VRApplication_Background, None)
    print(f"init token={token} err={err.value}", flush=True)
    if err.value:
        return 1
    err = C.c_int(0)
    iface = api.VR_GetGenericInterface(b"IVROverlay_028", C.byref(err))
    print(f"IVROverlay_028 ptr=0x{iface:X} err={err.value}", flush=True)
    if not iface or err.value:
        api.VR_ShutdownInternal()
        return 1

    vtable = C.cast(iface, C.POINTER(C.POINTER(C.c_void_p))).contents
    def slot(i, restype, *argtypes):
        return C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(vtable[i])

    find = slot(IDX_FIND, C.c_int, C.c_char_p, C.POINTER(C.c_uint64))
    show = slot(IDX_SHOW, C.c_int, C.c_uint64)
    hide = slot(IDX_HIDE, C.c_int, C.c_uint64)
    visible = slot(IDX_VISIBLE, C.c_bool, C.c_uint64)
    dash_visible = slot(IDX_DASH_VISIBLE, C.c_bool)
    show_dash = slot(IDX_SHOW_DASH, None, C.c_char_p)

    try:
        print(f"dashboard visible={dash_visible(iface)}", flush=True)
        for key in args.key:
            handle = C.c_uint64()
            rc = find(iface, key.encode(), C.byref(handle))
            print(f"{key}: find rc={rc} handle=0x{handle.value:X}", flush=True)
            if rc != 0:
                continue
            vis = visible(iface, handle.value)
            print(f"{key}: visible={vis}", flush=True)
            if args.action == "hide":
                print(f"{key}: hide rc={hide(iface, handle.value)}", flush=True)
            elif args.action == "show":
                print(f"{key}: show rc={show(iface, handle.value)}", flush=True)
            print(f"{key}: visible now={visible(iface, handle.value)}", flush=True)
        if args.action == "dash":
            show_dash(iface, None)
            print("ShowDashboard(None) called", flush=True)
    finally:
        api.VR_ShutdownInternal()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
