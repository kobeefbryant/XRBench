#!/usr/bin/env python3
"""Inject a DLL into a running process via remote LoadLibraryW."""
import argparse
import ctypes as C
import ctypes.wintypes as wt

PROCESS_ALL_ACCESS = 0x001FFFFF
MEM_COMMIT = 0x1000
PAGE_READWRITE = 0x04
INFINITE = 0xFFFFFFFF

k32 = C.WinDLL("kernel32", use_last_error=True)
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.VirtualAllocEx.restype = C.c_void_p
k32.VirtualAllocEx.argtypes = [wt.HANDLE, C.c_void_p, C.c_size_t, wt.DWORD, wt.DWORD]
k32.WriteProcessMemory.restype = wt.BOOL
k32.WriteProcessMemory.argtypes = [wt.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t,
                                   C.POINTER(C.c_size_t)]
k32.GetModuleHandleW.restype = wt.HMODULE
k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
k32.GetProcAddress.restype = C.c_void_p
k32.GetProcAddress.argtypes = [wt.HMODULE, wt.LPCSTR]
k32.CreateRemoteThread.restype = wt.HANDLE
k32.CreateRemoteThread.argtypes = [wt.HANDLE, C.c_void_p, C.c_size_t, C.c_void_p,
                                   C.c_void_p, wt.DWORD, C.POINTER(wt.DWORD)]
k32.WaitForSingleObject.restype = wt.DWORD
k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
k32.GetExitCodeThread.restype = wt.BOOL
k32.GetExitCodeThread.argtypes = [wt.HANDLE, C.POINTER(wt.DWORD)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pid", type=int)
    ap.add_argument("dll")
    args = ap.parse_args()

    dll_path = args.dll.encode("utf-16-le") + b"\0"
    hproc = k32.OpenProcess(PROCESS_ALL_ACCESS, False, args.pid)
    if not hproc:
        raise SystemExit(f"OpenProcess failed: {C.get_last_error()}")
    remote = k32.VirtualAllocEx(hproc, None, len(dll_path), MEM_COMMIT, PAGE_READWRITE)
    if not remote:
        raise SystemExit(f"VirtualAllocEx failed: {C.get_last_error()}")
    written = C.c_size_t()
    if not k32.WriteProcessMemory(hproc, remote, dll_path, len(dll_path), C.byref(written)):
        raise SystemExit(f"WriteProcessMemory failed: {C.get_last_error()}")
    load_library = k32.GetProcAddress(k32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")
    thread = k32.CreateRemoteThread(hproc, None, 0, load_library, remote, 0, None)
    if not thread:
        raise SystemExit(f"CreateRemoteThread failed: {C.get_last_error()}")
    k32.WaitForSingleObject(thread, INFINITE)
    code = wt.DWORD()
    k32.GetExitCodeThread(thread, C.byref(code))
    print(f"injected pid={args.pid} dll={args.dll} module=0x{code.value:X}")


if __name__ == "__main__":
    main()
