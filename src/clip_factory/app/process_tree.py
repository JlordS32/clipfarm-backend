import ctypes
import sys
from subprocess import Popen
from typing import Any


class _Limits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_longlong),
        ("job_time", ctypes.c_longlong),
        ("flags", ctypes.c_uint32),
        ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t),
        ("active_processes", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority", ctypes.c_uint32),
        ("scheduling", ctypes.c_uint32),
    ]


class _Counters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_ulonglong)
        for name in ["reads", "writes", "others", "read_bytes", "write_bytes", "other_bytes"]
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _Limits),
        ("io", _Counters),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class ProcessTree:
    def __init__(self, process: Popen[Any]) -> None:
        self.handle: int | None = None
        if sys.platform != "win32":
            return
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel.CreateJobObjectW.restype = ctypes.c_void_p
        kernel.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        kernel.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.kernel = kernel
        self.handle = handle
        limits = _ExtendedLimits()
        kill_on_job_close = 0x2000
        extended_limit_information = 9
        limits.basic.flags = kill_on_job_close
        process_access = 0x0100 | 0x0001
        child = kernel.OpenProcess(process_access, False, process.pid)
        try:
            if not kernel.SetInformationJobObject(
                handle, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            if not child or not kernel.AssignProcessToJobObject(handle, child):
                raise ctypes.WinError(ctypes.get_last_error())
        except OSError:
            self.close()
            process.kill()
            process.wait()
            raise
        finally:
            if child:
                kernel.CloseHandle(child)

    def close(self) -> None:
        # A non-inherited Job Object also kills descendants if the worker itself exits.
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None
