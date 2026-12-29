"""In-process test client. No global pointer, keyboard, clipboard or file dialogs."""
import ctypes as c
from ctypes import wintypes as wt
import os
from pathlib import Path
import sys
import dpgs as d

c.windll.kernel32.SetErrorMode(3)
user = c.windll.user32
user.FindWindowW.restype = wt.HWND
user.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
title = "dpgs DND %s" % os.getpid()
location = Path(os.environ.get("DPGS_DND_SOURCE", Path(__file__).resolve().parents[2] / "build/dndwork/source.dll"))
dll = c.CDLL(str(location))
Counters = c.c_uint * 3
dll.perform.argtypes = [wt.HWND, c.c_int, c.c_int, c.c_int, wt.DWORD, wt.DWORD,
                        c.c_uint, c.c_void_p, c.c_uint, c.POINTER(Counters)]
dll.perform.restype = c.c_int


def stats():
    return d.internal_dpg._file_drop("metrics")


def show(manual=True, visible=False, width=680, height=510, *, border=True, x=20):
    d.configure_app(manual_callback_management=manual)
    d.create_viewport(title=title, x_pos=x if visible or os.getenv("DPGS_DND_VISIBLE")=="1" else -20000, y_pos=30, decorated=border,
                      width=width, height=height, vsync=False)
    d.setup_dearpygui()
    d.show_viewport()
    for _ in range(3):
        d.render_dearpygui_frame()
    if manual:
        d.run_callbacks(d.get_callback_queue())
    return Source()


def frame():
    d.render_dearpygui_frame()
    d.run_callbacks(d.get_callback_queue())


class Source:
    def __init__(self):
        self.hwnd = user.FindWindowW(None, title)
        assert self.hwnd
        self.counts = Counters()

    def send(self, op, point=(600, 370), keys=0, effect=1, mode=0, paths=()):
        raw = None
        if op == 3:
            raw = c.create_unicode_buffer("\0".join(map(str, paths)) + "\0")
        units = c.sizeof(raw) // 2 if raw is not None else 0
        answer = dll.perform(self.hwnd, op, *map(int, point), keys, effect, mode,
                             raw, units, c.byref(self.counts))
        if answer < 0:
            raise RuntimeError(f"Native test adapter not available ({answer})")
        return answer

    def drop(self, paths, point=(600, 370), **opts):
        self.send(0, point)
        return self.send(3, point, paths=paths, **opts)
