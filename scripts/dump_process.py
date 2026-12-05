#!/usr/bin/env python3
"""Dump a Windows process with dbghelp (no external tools). Usage: dump_process.py PID OUT.dmp"""
import ctypes, ctypes.wintypes as wt, sys

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
dbghelp = ctypes.WinDLL("dbghelp", use_last_error=True)

PROCESS_ALL_ACCESS = 0x1F0FFF
GENERIC_WRITE = 0x40000000
CREATE_ALWAYS = 2
MINIDUMP_WITH_FULL_MEMORY = 0x2

k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.CloseHandle.argtypes = [wt.HANDLE]
dbghelp.MiniDumpWriteDump.restype = wt.BOOL
dbghelp.MiniDumpWriteDump.argtypes = [wt.HANDLE, wt.DWORD, wt.HANDLE, wt.DWORD,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]

def main():
    pid, out = int(sys.argv[1]), sys.argv[2]
    h = k32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
    if not h:
        raise SystemExit(f"OpenProcess failed: {ctypes.get_last_error()}")
    f = k32.CreateFileW(out, GENERIC_WRITE, 0, None, CREATE_ALWAYS, 0x80, None)
    if f in (0, wt.HANDLE(-1).value):
        raise SystemExit(f"CreateFile failed: {ctypes.get_last_error()}")
    ok = dbghelp.MiniDumpWriteDump(h, pid, f, MINIDUMP_WITH_FULL_MEMORY, None, None, None)
    err = ctypes.get_last_error()
    k32.CloseHandle(f); k32.CloseHandle(h)
    print("MiniDumpWriteDump:", bool(ok), "err", err)
    if not ok:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
