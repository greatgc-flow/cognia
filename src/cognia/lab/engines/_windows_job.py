"""Launch a Windows server atomically inside a kill-on-close Job Object."""

import ctypes
import msvcrt
import os
import subprocess
import _winapi
from ctypes import wintypes as win
from pathlib import Path

_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_SIZE_T = ctypes.c_size_t
_ADDRESS = ctypes.c_void_p


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", win.DWORD), ("MinimumWorkingSetSize", _SIZE_T), ("MaximumWorkingSetSize", _SIZE_T),
        ("ActiveProcessLimit", win.DWORD), ("Affinity", _SIZE_T), ("PriorityClass", win.DWORD),
        ("SchedulingClass", win.DWORD),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation), ("IoInfo", ctypes.c_ulonglong * 6),
        ("ProcessMemoryLimit", _SIZE_T), ("JobMemoryLimit", _SIZE_T),
        ("PeakProcessMemoryUsed", _SIZE_T), ("PeakJobMemoryUsed", _SIZE_T),
    ]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [
        ("cb", win.DWORD), ("lpReserved", win.LPWSTR), ("lpDesktop", win.LPWSTR), ("lpTitle", win.LPWSTR),
        ("dwX", win.DWORD), ("dwY", win.DWORD), ("dwXSize", win.DWORD), ("dwYSize", win.DWORD),
        ("dwXCountChars", win.DWORD), ("dwYCountChars", win.DWORD), ("dwFillAttribute", win.DWORD),
        ("dwFlags", win.DWORD), ("wShowWindow", win.WORD), ("cbReserved2", win.WORD), ("lpReserved2", _ADDRESS),
        ("hStdInput", win.HANDLE), ("hStdOutput", win.HANDLE), ("hStdError", win.HANDLE),
        ("lpAttributeList", _ADDRESS),
    ]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", win.HANDLE), ("hThread", win.HANDLE),
                ("dwProcessId", win.DWORD), ("dwThreadId", win.DWORD)]


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel.CreateJobObjectW.argtypes = [_ADDRESS, win.LPCWSTR]
_kernel.CreateJobObjectW.restype = win.HANDLE
_kernel.SetInformationJobObject.argtypes = [win.HANDLE, win.INT, ctypes.POINTER(_ExtendedLimitInformation), win.DWORD]
_kernel.SetInformationJobObject.restype = win.BOOL
_kernel.InitializeProcThreadAttributeList.argtypes = [_ADDRESS, win.DWORD, win.DWORD, ctypes.POINTER(_SIZE_T)]
_kernel.InitializeProcThreadAttributeList.restype = win.BOOL
_kernel.UpdateProcThreadAttribute.argtypes = [_ADDRESS, win.DWORD, _SIZE_T, _ADDRESS, _SIZE_T, _ADDRESS, _ADDRESS]
_kernel.UpdateProcThreadAttribute.restype = win.BOOL
_kernel.DeleteProcThreadAttributeList.argtypes = [_ADDRESS]
_kernel.DeleteProcThreadAttributeList.restype = None
_kernel.CreateProcessW.argtypes = [
    win.LPCWSTR, win.LPWSTR, _ADDRESS, _ADDRESS, win.BOOL, win.DWORD, _ADDRESS, win.LPCWSTR,
    ctypes.POINTER(_StartupInfoEx), ctypes.POINTER(_ProcessInformation),
]
_kernel.CreateProcessW.restype = win.BOOL


class WindowsServerProcess:
    def __init__(self, pid: int, process: int, job: int) -> None:
        self.pid = pid
        self._process = process
        self._job = job

    def poll(self) -> int | None:
        if _winapi.WaitForSingleObject(self._process, 0) == _winapi.WAIT_TIMEOUT:
            return None
        return _winapi.GetExitCodeProcess(self._process)

    def _close_job(self) -> None:
        if self._job:
            _winapi.CloseHandle(self._job)
            self._job = 0

    def stop(self) -> None:
        self._close_job()
        if _winapi.WaitForSingleObject(self._process, 3000) == _winapi.WAIT_TIMEOUT:
            raise OSError("llama-server process did not exit")

    def __del__(self) -> None:
        try:
            self._close_job()
        finally:
            _winapi.CloseHandle(self._process)


def _create_process(argv: list[str], environment: dict[str, str], job: int) -> _ProcessInformation:
    size = _SIZE_T()
    _kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
    if not size.value:
        raise ctypes.WinError(ctypes.get_last_error())
    attributes = ctypes.create_string_buffer(size.value)
    if not _kernel.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        with open(os.devnull, "r+b", buffering=0) as devnull:
            stdio = msvcrt.get_osfhandle(devnull.fileno())
            os.set_handle_inheritable(stdio, True)
            jobs, handles = (win.HANDLE * 1)(job), (win.HANDLE * 1)(stdio)
            for attribute, value in ((_PROC_THREAD_ATTRIBUTE_JOB_LIST, jobs),
                                     (_PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles)):
                if not _kernel.UpdateProcThreadAttribute(attributes, 0, attribute, value, ctypes.sizeof(value), None, None):
                    raise ctypes.WinError(ctypes.get_last_error())

            startup = _StartupInfoEx(cb=ctypes.sizeof(_StartupInfoEx), dwFlags=subprocess.STARTF_USESTDHANDLES,
                                     hStdInput=stdio, hStdOutput=stdio, hStdError=stdio,
                                     lpAttributeList=ctypes.addressof(attributes))
            process = _ProcessInformation()
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            entries = sorted(environment.items(), key=lambda item: item[0].upper())
            env = ctypes.create_unicode_buffer("\0".join(f"{key}={value}" for key, value in entries) + "\0")
            flags = subprocess.CREATE_NO_WINDOW | _EXTENDED_STARTUPINFO_PRESENT | _CREATE_UNICODE_ENVIRONMENT
            if not _kernel.CreateProcessW(argv[0], command, None, None, True, flags, env,
                                          str(Path(argv[0]).parent), ctypes.byref(startup), ctypes.byref(process)):
                raise ctypes.WinError(ctypes.get_last_error())
            return process
    finally:
        _kernel.DeleteProcThreadAttributeList(attributes)


def launch_windows(argv: list[str], environment: dict[str, str]) -> WindowsServerProcess:
    # The job handle stays with the host. The process joins the job before it can run.
    job = _kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _kernel.SetInformationJobObject(job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                               ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        process = _create_process(argv, environment, job)
        _winapi.CloseHandle(process.hThread)
        return WindowsServerProcess(process.dwProcessId, process.hProcess, job)
    except BaseException:
        _winapi.CloseHandle(job)
        raise
