"""How the PC ARIA runs on is doing: processor, memory, disk and battery.

A reading that cannot be taken is null, never a guess. Asked of Windows
directly, so it costs microseconds and starts no other program.
"""

import ctypes
import shutil
import sys
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["system"])

GB = 1024**3


class SystemOut(BaseModel):
    cpu_pct: float | None = None  # since the last time this was asked
    memory_pct: float | None = None
    memory_free_gb: float | None = None
    disk_pct: float | None = None
    disk_free_gb: float | None = None
    battery_pct: int | None = None  # null on a PC without one
    plugged_in: bool | None = None
    up_seconds: int | None = None


class _Memory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in ("total", "free", "page_total", "page_free", "virtual", "virtual_free", "extra")
    ]


class _Power(ctypes.Structure):
    _fields_ = [("line", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("left", ctypes.c_uint32), ("full", ctypes.c_uint32)]


_last_times: tuple[int, int] | None = None


def cpu_between(before: tuple[int, int] | None, now: tuple[int, int]) -> float | None:
    """Percent busy between two (idle, total) counts; None until there are two."""
    if before is None or now[1] <= before[1]:
        return None
    return round(100 * (1 - (now[0] - before[0]) / (now[1] - before[1])), 1)


@router.get("/system", response_model=SystemOut)
async def system() -> SystemOut:
    global _last_times
    disk = shutil.disk_usage(Path(__file__).anchor)
    out = SystemOut(disk_pct=round(100 * disk.used / disk.total, 1), disk_free_gb=round(disk.free / GB, 1))
    if sys.platform != "win32":
        return out
    windows = ctypes.windll.kernel32

    idle, kernel, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
    if windows.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        times = (idle.value, kernel.value + user.value)  # Windows counts idle time inside kernel time
        out.cpu_pct, _last_times = cpu_between(_last_times, times), times

    memory = _Memory(size=ctypes.sizeof(_Memory))
    if windows.GlobalMemoryStatusEx(ctypes.byref(memory)):
        out.memory_pct, out.memory_free_gb = float(memory.load), round(memory.free / GB, 1)

    power = _Power()
    if windows.GetSystemPowerStatus(ctypes.byref(power)):
        out.battery_pct = power.percent if power.percent <= 100 and not power.flag & 128 else None
        out.plugged_in = {0: False, 1: True}.get(power.line)

    windows.GetTickCount64.restype = ctypes.c_uint64
    out.up_seconds = windows.GetTickCount64() // 1000
    return out
