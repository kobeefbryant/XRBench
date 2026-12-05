"""Unified Windows DLL injector (suspended launch + live PID injection)."""
from __future__ import annotations

import ctypes as C
import ctypes.wintypes as wt
import os
from pathlib import Path
from typing import Iterable

CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
PROCESS_ALL_ACCESS = 0x001FFFFF
MEM_COMMIT_RESERVE = 0x3000
PAGE_READWRITE = 0x04


class _STARTUPINFOW(C.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("lpReserved", wt.LPWSTR),
        ("lpDesktop", wt.LPWSTR),
        ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD),
        ("dwY", wt.DWORD),
        ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD),
        ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("wShowWindow", wt.WORD),
        ("cbReserved2", wt.WORD),
        ("lpReserved2", C.c_void_p),
        ("hStdInput", wt.HANDLE),
        ("hStdOutput", wt.HANDLE),
        ("hStdError", wt.HANDLE),
    ]


class _PROCESS_INFORMATION(C.Structure):
    _fields_ = [
        ("hProcess", wt.HANDLE),
        ("hThread", wt.HANDLE),
        ("dwProcessId", wt.DWORD),
        ("dwThreadId", wt.DWORD),
    ]


_k32 = C.WinDLL("kernel32", use_last_error=True)
_k32.CreateProcessW.restype = wt.BOOL
_k32.CreateProcessW.argtypes = [
    wt.LPCWSTR, wt.LPWSTR, C.c_void_p, C.c_void_p, wt.BOOL, wt.DWORD,
    C.c_void_p, wt.LPCWSTR, C.POINTER(_STARTUPINFOW), C.POINTER(_PROCESS_INFORMATION),
]
_k32.OpenProcess.restype = wt.HANDLE
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.VirtualAllocEx.restype = C.c_void_p
_k32.VirtualAllocEx.argtypes = [wt.HANDLE, C.c_void_p, C.c_size_t, wt.DWORD, wt.DWORD]
_k32.VirtualFreeEx.restype = wt.BOOL
_k32.VirtualFreeEx.argtypes = [wt.HANDLE, C.c_void_p, C.c_size_t, wt.DWORD]
_k32.WriteProcessMemory.restype = wt.BOOL
_k32.WriteProcessMemory.argtypes = [wt.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)]
_k32.GetModuleHandleW.restype = wt.HMODULE
_k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
_k32.GetProcAddress.restype = C.c_void_p
_k32.GetProcAddress.argtypes = [wt.HMODULE, wt.LPCSTR]
_k32.CreateRemoteThread.restype = wt.HANDLE
_k32.CreateRemoteThread.argtypes = [
    wt.HANDLE, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p, wt.DWORD, C.c_void_p,
]
_k32.WaitForSingleObject.restype = wt.DWORD
_k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_k32.GetExitCodeThread.restype = wt.BOOL
_k32.GetExitCodeThread.argtypes = [wt.HANDLE, C.POINTER(wt.DWORD)]
_k32.ResumeThread.restype = wt.DWORD
_k32.ResumeThread.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL
_k32.CloseHandle.argtypes = [wt.HANDLE]


def _build_env_block(env: dict[str, str]) -> C.Array[C.c_wchar]:
    items = sorted(env.items(), key=lambda kv: kv[0].upper())
    raw = "\0".join(f"{k}={v}" for k, v in items) + "\0\0"
    return C.create_unicode_buffer(raw, len(raw))


def inject_dll(pid: int, dll_path: Path | str, timeout_ms: int = 15000) -> int:
    """Inject a DLL into an existing process via remote LoadLibraryW. Returns remote module low-dword."""
    dll = Path(dll_path).resolve()
    if not dll.exists():
        raise FileNotFoundError(f"DLL not found: {dll}")
    hproc = _k32.OpenProcess(PROCESS_ALL_ACCESS, False, int(pid))
    if not hproc:
        raise RuntimeError(f"OpenProcess({pid}) failed: winerr={C.get_last_error()}")
    remote = None
    try:
        payload = str(dll).encode("utf-16le") + b"\0\0"
        remote = _k32.VirtualAllocEx(hproc, None, len(payload), MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not remote:
            raise RuntimeError(f"VirtualAllocEx failed: winerr={C.get_last_error()}")
        written = C.c_size_t(0)
        if not _k32.WriteProcessMemory(hproc, remote, payload, len(payload), C.byref(written)):
            raise RuntimeError(f"WriteProcessMemory failed: winerr={C.get_last_error()}")
        load_lib = _k32.GetProcAddress(_k32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")
        th = _k32.CreateRemoteThread(hproc, None, 0, load_lib, remote, 0, None)
        if not th:
            raise RuntimeError(f"CreateRemoteThread failed: winerr={C.get_last_error()}")
        try:
            _k32.WaitForSingleObject(th, timeout_ms)
            code = wt.DWORD(0)
            _k32.GetExitCodeThread(th, C.byref(code))
            return int(code.value)
        finally:
            _k32.CloseHandle(th)
    finally:
        if remote:
            _k32.VirtualFreeEx(hproc, remote, 0, 0x8000)  # MEM_RELEASE
        _k32.CloseHandle(hproc)


def launch_and_inject(
    exe: Path | str,
    dlls: Iterable[Path | str],
    *,
    args: list[str] | None = None,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, list[tuple[str, int]]]:
    """Launch an executable suspended, inject DLLs in order, then resume."""
    exe_path = Path(exe).resolve()
    if not exe_path.exists():
        raise FileNotFoundError(f"Executable not found: {exe_path}")
    work_dir = str(Path(cwd).resolve() if cwd else exe_path.parent)
    cmd = f'"{exe_path}"'
    if args:
        cmd += " " + " ".join(args)

    si = _STARTUPINFOW()
    si.cb = C.sizeof(si)
    pi = _PROCESS_INFORMATION()

    env_buf = _build_env_block(env) if env is not None else None
    flags = CREATE_SUSPENDED | (CREATE_UNICODE_ENVIRONMENT if env_buf is not None else 0)

    ok = _k32.CreateProcessW(
        None,
        C.create_unicode_buffer(cmd),
        None,
        None,
        False,
        flags,
        C.byref(env_buf) if env_buf is not None else None,
        work_dir,
        C.byref(si),
        C.byref(pi),
    )
    if not ok:
        raise RuntimeError(f"CreateProcessW failed for {exe_path}: winerr={C.get_last_error()}")

    results: list[tuple[str, int]] = []
    try:
        for dll in dlls:
            code = inject_dll(pi.dwProcessId, dll)
            results.append((str(dll), code))
    finally:
        _k32.ResumeThread(pi.hThread)
        _k32.CloseHandle(pi.hThread)
        _k32.CloseHandle(pi.hProcess)
    return int(pi.dwProcessId), results
