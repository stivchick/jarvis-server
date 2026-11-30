"""Дочерний процесс, который не переживает ассистента."""

import ctypes
import logging
import os
import subprocess

log = logging.getLogger(__name__)

_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_INFORMATION = 9


def stop(process: subprocess.Popen, timeout: float = 5) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout)
    except subprocess.TimeoutExpired:
        log.warning("Процесс %s не завершился сам, закрыт принудительно", process.pid)
        process.kill()


def bind_to_parent(process: subprocess.Popen) -> None:
    """Windows закроет процесс, даже если ассистент убит или упал. Только для служебных процессов:
    программы, открытые по просьбе пользователя, должны жить дальше."""
    if os.name != "nt":
        return
    try:
        _assign_to_job(process)
    except OSError as exc:  # без этого всё работает, но после сбоя процесс может остаться
        log.warning("Процесс %s не привязан к ассистенту: %s", process.pid, exc)


_job: int | None = None  # дескриптор держится открытым, пока жив ассистент


def _assign_to_job(process: subprocess.Popen) -> None:
    global _job
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    if _job is None:
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, _EXTENDED_LIMIT_INFORMATION,
                                                ctypes.byref(limits), ctypes.sizeof(limits)):
            failure = ctypes.WinError(ctypes.get_last_error())
            kernel32.CloseHandle(job)
            raise failure
        _job = job
    if not kernel32.AssignProcessToJobObject(_job, int(process._handle)):
        raise ctypes.WinError(ctypes.get_last_error())
