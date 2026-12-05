#!/usr/bin/env python3
"""Launch a process suspended, inject one or more DLLs, then resume.

Usage: inject_multi.py <exe> <dll1> [dll2 ...] [-- args...]
"""
import ctypes as C
import ctypes.wintypes as wt
import os
import sys

class STARTUPINFOW(C.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD),
                ("dwFillAttribute", wt.DWORD), ("dwFlags", wt.DWORD),
                ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", C.c_void_p), ("hStdInput", wt.HANDLE),
                ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]

class PROCESS_INFORMATION(C.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]

k32 = C.WinDLL("kernel32", use_last_error=True)
k32.CreateProcessW.restype = wt.BOOL
k32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, C.c_void_p, C.c_void_p, wt.BOOL,
                               wt.DWORD, C.c_void_p, wt.LPCWSTR,
                               C.POINTER(STARTUPINFOW), C.POINTER(PROCESS_INFORMATION)]
k32.VirtualAllocEx.restype = C.c_void_p
k32.VirtualAllocEx.argtypes = [wt.HANDLE, C.c_void_p, C.c_size_t, wt.DWORD, wt.DWORD]
k32.WriteProcessMemory.argtypes = [wt.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)]
k32.GetProcAddress.restype = C.c_void_p
k32.GetProcAddress.argtypes = [wt.HMODULE, wt.LPCSTR]
k32.GetModuleHandleW.restype = wt.HMODULE
k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
k32.CreateRemoteThread.restype = wt.HANDLE
k32.CreateRemoteThread.argtypes = [wt.HANDLE, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p, wt.DWORD, C.c_void_p]
k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
k32.GetExitCodeThread.argtypes = [wt.HANDLE, C.POINTER(wt.DWORD)]

CREATE_SUSPENDED = 0x4
MEM_COMMIT_RESERVE = 0x3000
PAGE_READWRITE = 0x4
INFINITE = 0xFFFFFFFF


def inject(pid, dll):
    h = k32.OpenProcess(0x1F0FFF, False, pid)
    if not h:
        raise RuntimeError(f"OpenProcess {pid}: {C.get_last_error()}")
    path = str(dll).encode("utf-16le") + b"\0"
    mem = k32.VirtualAllocEx(h, None, len(path), MEM_COMMIT_RESERVE, PAGE_READWRITE)
    if not mem:
        raise RuntimeError(f"VirtualAllocEx: {C.get_last_error()}")
    written = C.c_size_t()
    if not k32.WriteProcessMemory(h, mem, path, len(path), C.byref(written)):
        raise RuntimeError(f"WriteProcessMemory: {C.get_last_error()}")
    addr = k32.GetProcAddress(k32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")
    th = k32.CreateRemoteThread(h, None, 0, addr, mem, 0, None)
    if not th:
        raise RuntimeError(f"CreateRemoteThread: {C.get_last_error()}")
    k32.WaitForSingleObject(th, 15000)
    code = wt.DWORD()
    k32.GetExitCodeThread(th, C.byref(code))
    k32.CloseHandle(th)
    k32.CloseHandle(h)
    print(f"injected {dll} -> LoadLibrary exit=0x{code.value:X}", flush=True)
    return code.value != 0


def main():
    argv = sys.argv[1:]
    if "--" in argv:
        i = argv.index("--")
        files, args = argv[:i], argv[i + 1:]
    else:
        files, args = argv, []
    exe, dlls = files[0], files[1:]
    if not dlls:
        raise SystemExit(__doc__)
    cmd = f'"{exe}"' + (" " + " ".join(f'"{a}"' for a in args) if args else "")
    # Extra launch arguments (unquoted: the engine's CMainArgsSyntax splits on
    # spaces and rejects quoted values).  Set LE2_GAME_ARGS="-language X".
    extra = os.environ.get("LE2_GAME_ARGS", "").split()
    if extra:
        cmd += " " + " ".join(extra)
    si = STARTUPINFOW()
    si.cb = C.sizeof(si)
    pi = PROCESS_INFORMATION()
    if not k32.CreateProcessW(None, C.create_unicode_buffer(cmd), None, None, True,
                              CREATE_SUSPENDED, None, os.path.dirname(exe),
                              C.byref(si), C.byref(pi)):
        raise SystemExit(f"CreateProcess: {C.get_last_error()}")
    print(f"created pid={pi.dwProcessId}", flush=True)
    try:
        for dll in dlls:
            inject(pi.dwProcessId, dll)
    finally:
        k32.ResumeThread(pi.hThread)
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
    print("resumed", flush=True)


if __name__ == "__main__":
    main()
