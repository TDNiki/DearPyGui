"""Keep only one second of timings in memory during the long P2 test."""
import csv
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import statistics


class Counters(c.Structure):
    _fields_ = [("cb", w.DWORD), ("faults", w.DWORD)] + [
        (field, c.c_size_t) for field in
        ("peak_ws", "ws", "peak_pool", "pool", "peak_nonpaged", "nonpaged",
         "pagefile", "peak_pagefile", "private")]


def memory():
    kernel = c.windll.kernel32
    kernel.GetCurrentProcess.restype = w.HANDLE
    handle = w.HANDLE(kernel.GetCurrentProcess())
    info, handles = Counters(), w.DWORD()
    info.cb = c.sizeof(info)
    if not c.windll.psapi.GetProcessMemoryInfo(handle, c.byref(info), info.cb):
        raise c.WinError()
    if not kernel.GetProcessHandleCount(handle, c.byref(handles)):
        raise c.WinError()
    return info.private, info.ws, handles.value


class Monitor:
    def __init__(self, path):
        self.file = Path(path).open("w", newline="", encoding="utf-8")
        self.writer = csv.writer(self.file)
        self.writer.writerow(["elapsed_s", "frames", "mean_ms", "max_ms", "updates",
                              "private_bytes", "working_set", "handles", "cache_bytes",
                              "uploads", "draws", "disjoint", "occluded"])
        self.last = self.count = self.total = self.maximum = 0

    def frame(self, elapsed, ms, updates, metrics, final=False):
        self.count += 1
        self.total += ms
        self.maximum = max(self.maximum, ms)
        if int(elapsed) <= self.last and not final:
            return
        self.last = int(elapsed)
        self.writer.writerow([round(elapsed, 4), self.count, round(self.total/self.count, 4),
                              round(self.maximum, 4), updates, *memory(),
                              *(metrics[k] for k in ("cache_bytes", "uploads", "draws",
                                                     "disjoint", "occluded"))])
        self.file.flush()
        if self.last % 60 == 0:
            print("P2", self.last, "s", updates, "updates", flush=True)
        self.count = self.total = self.maximum = 0

    def close(self):
        self.file.close()


def summary(path):
    with Path(path).open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("Empty endurance trace")
    width = min(60, max(1, len(rows)//4))
    private = [int(x["private_bytes"])/2**20 for x in rows]
    return dict(seconds=float(rows[-1]["elapsed_s"]), updates=int(rows[-1]["updates"]),
                frames=sum(int(x["frames"]) for x in rows), samples=len(rows),
                start_mb=statistics.median(private[:width]), end_mb=statistics.median(private[-width:]),
                peak_mb=max(private), window=width, occluded=int(rows[-1]["occluded"]),
                handles_delta=int(rows[-1]["handles"])-int(rows[0]["handles"]),
                peak_cache=max(int(x["cache_bytes"]) for x in rows))
