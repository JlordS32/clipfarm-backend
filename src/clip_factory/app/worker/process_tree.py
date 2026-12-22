import ctypes
import os
import sys
from threading import Lock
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
    def __init__(self, pid: int) -> None:
        self.handle: int | None = None
        self.kernel: Any = None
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
        try:
            if not kernel.SetInformationJobObject(
                handle, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            self.add_process(pid)
        except OSError:
            self.close()
            raise

    def add_process(self, pid: int) -> None:
        if sys.platform != "win32":
            return
        if self.handle is None:
            raise RuntimeError("Process containment is closed")
        process_access = 0x0100 | 0x0001
        child = self.kernel.OpenProcess(process_access, False, pid)
        try:
            if not child or not self.kernel.AssignProcessToJobObject(self.handle, child):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if child:
                self.kernel.CloseHandle(child)

    def close(self) -> None:
        # A non-inherited Job Object also kills descendants if the worker itself exits.
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


_worker_tree: ProcessTree | None = None
_worker_tree_lock = Lock()


def ensure_worker_containment() -> None:
    global _worker_tree
    if sys.platform != "win32":
        return
    with _worker_tree_lock:
        if _worker_tree is None:
            # Keep this handle until process exit. Children inherit membership at creation,
            # so supervisor death cannot race with the separate per-stage assignment.
            _worker_tree = ProcessTree(os.getpid())
