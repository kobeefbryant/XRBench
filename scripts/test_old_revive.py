#!/usr/bin/env python3
"""Test the game's Gammon Revive DLL with a modern openvr_api64."""
import ctypes as C
import os
import sys

TEST = r"C:\Tools\XRBench\tools\revive_old_test"
OCULUS = r"D:\Oculus\Support\oculus-runtime"
os.chdir(TEST)
os.add_dll_directory(TEST)
os.add_dll_directory(OCULUS)
os.environ["REVIVE_ACTION_MANIFEST"] = os.path.join(TEST, "action_manifest.json")

lib = C.WinDLL(os.path.join(TEST, "LibRevive64.dll"))

class ovrInitParams(C.Structure):
    _fields_ = [("RequestedMinorVersion", C.c_uint32),
                ("LogCallback", C.c_void_p),
                ("UserData", C.c_void_p),
                ("ConnectionTimeoutMS", C.c_uint32),
                ("Flags", C.c_uint32)]

class ovrErrorInfo(C.Structure):
    _fields_ = [("Result", C.c_int32), ("ErrorString", C.c_char * 512)]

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
ovr_GetLastErrorInfo = fn("ovr_GetLastErrorInfo", None, [C.POINTER(ovrErrorInfo)])
ovr_Create = fn("ovr_Create", C.c_int, [C.POINTER(C.c_void_p), C.c_void_p])
ovr_GetSessionStatus = fn("ovr_GetSessionStatus", C.c_int, [C.c_void_p, C.POINTER(ovrSessionStatus)])
ovr_Shutdown = fn("ovr_Shutdown", None, [])

def err():
    e = ovrErrorInfo()
    ovr_GetLastErrorInfo(C.byref(e))
    print("last error:", e.Result, bytes(e.ErrorString).split(b"\0")[0].decode(errors="replace"), flush=True)

import sys
minors = [int(sys.argv[1])] if len(sys.argv) > 1 else [32, 43]
for minor in minors:
    params = ovrInitParams(minor, None, None, 10000, 0)
    print(f">>> ovr_Initialize minor={minor}", flush=True)
    rc = ovr_Initialize(C.byref(params))
    print("<<< rc", rc, flush=True)
    if rc == 0:
        break
    err()
else:
    sys.exit(1)

session = C.c_void_p()
luid = C.create_string_buffer(16)
print(">>> ovr_Create", flush=True)
rc = ovr_Create(C.byref(session), luid)
print("<<< rc", rc, "session", session, flush=True)
if rc != 0:
    err()
    sys.exit(1)
st = ovrSessionStatus()
print(">>> ovr_GetSessionStatus", flush=True)
print("<<< rc", ovr_GetSessionStatus(session, C.byref(st)), flush=True)
print({n: getattr(st, n) for n, _ in st._fields_}, flush=True)
ovr_Shutdown()
print("done", flush=True)
