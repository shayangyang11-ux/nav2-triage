"""A non-inheritable, single-process Job Object for the trusted timing worker."""

import ctypes as c
import sys
from collections.abc import Generator
from contextlib import contextmanager
from ctypes import wintypes as w


# JOBOBJECT_EXTENDED_LIMIT_INFORMATION, including pointer-sized accounting fields.
class _Basic(c.Structure):
    _fields_ = [
        ("process_time", c.c_longlong),
        ("job_time", c.c_longlong),
        ("flags", w.DWORD),
        ("minimum_set", c.c_size_t),
        ("maximum_set", c.c_size_t),
        ("active_processes", w.DWORD),
        ("affinity", c.c_size_t),
        ("priority", w.DWORD),
        ("scheduling", w.DWORD),
    ]


class _Extended(c.Structure):
    _fields_ = [
        ("basic", _Basic),
        ("io_counters", c.c_ulonglong * 6),
        ("process_memory", c.c_size_t),
        ("job_memory", c.c_size_t),
        ("peak_process", c.c_size_t),
        ("peak_job", c.c_size_t),
    ]


_PROCESS_TIME = 0x0002
_ACTIVE_PROCESS = 0x0008
_PROCESS_MEMORY = 0x0100
_KILL_ON_CLOSE = 0x2000
_EXTENDED_INFO = 9
_SET_QUOTA_AND_TERMINATE = 0x0101


@contextmanager
def job_limits(pid: int, memory_mib: int, cpu_seconds: int) -> Generator[None]:
    """Assign before sending any input. Closing the last job handle reaps the worker."""
    if sys.platform != "win32":
        raise OSError("Requires Windows")
    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes = [w.LPVOID, w.LPCWSTR]
    create.restype = w.HANDLE
    configure = kernel.SetInformationJobObject
    query = kernel.QueryInformationJobObject
    configure.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
    query.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD, w.LPDWORD]
    open_process = kernel.OpenProcess
    open_process.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    open_process.restype = w.HANDLE
    attach = kernel.AssignProcessToJobObject
    attach.argtypes = [w.HANDLE, w.HANDLE]
    close = kernel.CloseHandle
    close.argtypes = [w.HANDLE]
    limits = _Extended()
    limits.basic.flags = _KILL_ON_CLOSE | _PROCESS_MEMORY | _ACTIVE_PROCESS | _PROCESS_TIME
    limits.basic.active_processes = 1
    limits.basic.process_time = cpu_seconds * 10_000_000
    limits.process_memory = memory_mib * 1024 * 1024
    job = create(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    try:
        if not configure(job, _EXTENDED_INFO, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        applied = _Extended()
        if not query(job, _EXTENDED_INFO, c.byref(applied), c.sizeof(applied), None):
            raise c.WinError(c.get_last_error())
        if (
            applied.basic.flags & limits.basic.flags != limits.basic.flags
            or applied.basic.active_processes != 1
            or applied.process_memory != limits.process_memory
            or applied.basic.process_time != limits.basic.process_time
        ):
            raise OSError("Job limits could not be verified")
        child = open_process(_SET_QUOTA_AND_TERMINATE, False, pid)
        if not child:
            raise c.WinError(c.get_last_error())
        try:
            if not attach(job, child):
                raise c.WinError(c.get_last_error())
        finally:
            close(child)
        yield
    finally:
        close(job)
