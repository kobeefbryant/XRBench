#!/usr/bin/env python3
"""Call Revive's OVR API directly to locate where LE2's startup blocks."""
import ctypes as C
import os
import sys

REVIVE = r"C:\Tools\XRBench\tools\Revive-3.2.0"
OCULUS = r"D:\Oculus\Support\oculus-runtime"
os.add_dll_directory(REVIVE)
os.add_dll_directory(OCULUS)

lib = C.WinDLL(os.path.join(REVIVE, "LibRevive64.dll"))

class ovrInitParams(C.Structure):
    _fields_ = [("RequestedMinorVersion", C.c_uint32),
                ("LogCallback", C.c_void_p),
                ("UserData", C.c_void_p),
                ("ConnectionTimeoutMS", C.c_uint32),
                ("Flags", C.c_uint32)]

class ovrSessionStatus(C.Structure):
    _fields_ = [(n, C.c_ubyte) for n in
                ("IsVisible", "HmdPresent", "HmdMounted", "DisplayLost",
                 "ShouldQuit", "ShouldRecenter", "HasInputFocus", "OverlayPresent")]

def fn(name, restype, argtypes):
    f = getattr(lib, name)
    f.restype = restype
    f.argtypes = argtypes
    return f

ovr_Initialize = fn("ovr_Initialize", C.c_int, [C.POINTER(ovrInitParams)])
ovr_Create = fn("ovr_Create", C.c_int, [C.POINTER(C.c_void_p), C.c_void_p])
ovr_GetSessionStatus = fn("ovr_GetSessionStatus", C.c_int, [C.c_void_p, C.POINTER(ovrSessionStatus)])
ovr_GetTrackingState = fn("ovr_GetTrackingState", C.c_int, [C.c_void_p, C.c_double, C.c_ubyte])
ovr_Shutdown = fn("ovr_Shutdown", None, [])

def step(name, f, *args):
    print(f">>> {name}", flush=True)
    rc = f(*args)
    print(f"<<< {name} rc={rc}", flush=True)
    return rc

params = ovrInitParams(32, None, None, 10000, 0)
rc = step("ovr_Initialize", ovr_Initialize, C.byref(params))
if rc != 0:
    sys.exit(1)
session = C.c_void_p()
luid = C.create_string_buffer(16)
rc = step("ovr_Create", ovr_Create, C.byref(session), luid)
print("session=", session, flush=True)
if rc != 0:
    sys.exit(1)
st = ovrSessionStatus()
for i in range(5):
    rc = step("ovr_GetSessionStatus", ovr_GetSessionStatus, session, C.byref(st))
    print("status:", {n: getattr(st, n) for n, _ in st._fields_}, flush=True)
    import time; time.sleep(0.2)
step("ovr_GetTrackingState", ovr_GetTrackingState, session, 0.0, 0)
step("ovr_Shutdown", ovr_Shutdown)
