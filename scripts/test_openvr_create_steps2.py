#!/usr/bin/env python3
"""Continue replaying Revive ovr_Create after the pyopenvr binding failure."""
import ctypes as C
import os
import openvr

vr = openvr.init(openvr.VRApplication_Scene)
print("init ok", flush=True)

def step(name, fn, *args):
    print(">>>", name, flush=True)
    r = fn(*args)
    print("<<<", name, "=", repr(r)[:300], flush=True)
    return r

chap = openvr.VRChaperoneSetup()
size = C.c_uint32(0)
print(">>> ExportLiveToBuffer(None, &size)", flush=True)
try:
    chap.function_table.ExportLiveToBuffer(None, C.byref(size))
    print("<<< size =", size.value, flush=True)
    if size.value:
        buf = C.create_string_buffer(size.value)
        chap.function_table.ExportLiveToBuffer(buf, C.byref(size))
        print("<<< export ok", size.value, flush=True)
except Exception as e:
    print("<<< export ERR", type(e).__name__, e, flush=True)

comp = openvr.VRCompositor()
step("VRCompositor.setTrackingSpace(Seated)", comp.setTrackingSpace, openvr.TrackingUniverseSeated)
print("getOutputDevice doc:", vr.getOutputDevice.__doc__, flush=True)
try:
    step("VRSystem.getOutputDevice(DirectX)", vr.getOutputDevice, openvr.TextureType_DirectX)
except Exception as e:
    print("getOutputDevice ERR", e, flush=True)
step("GetString ModelNumber", vr.getStringTrackedDeviceProperty,
     openvr.k_unTrackedDeviceIndex_Hmd, openvr.Prop_ModelNumber_String)
step("GetString ManufacturerName", vr.getStringTrackedDeviceProperty,
     openvr.k_unTrackedDeviceIndex_Hmd, openvr.Prop_ManufacturerName_String)
print(">>> shutdown", flush=True)
openvr.shutdown()
print("<<< done", flush=True)
