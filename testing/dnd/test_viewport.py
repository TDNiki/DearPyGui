"""Windows viewport lifetime checks for dpgs. Each probe owns its window."""
import ctypes as c
from ctypes import wintypes as wt
import os
from pathlib import Path
import unittest

import dpgs as d


user = c.windll.user32
kernel = c.windll.kernel32
kernel.GetModuleHandleW.restype = wt.HMODULE
user.GetClassInfoW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, c.c_void_p]
user.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user.FindWindowW.restype = wt.HWND
icons = Path(__file__).resolve().parents[2] / "thirdparty/DearPyGui_Ext/Resources"


def registered(name):
    return bool(user.GetClassInfoW(kernel.GetModuleHandleW(None), name, c.create_string_buffer(256)))


class Viewport(unittest.TestCase):
    def setUp(self):
        self.name = f"dpgs-test-{os.getpid()}-{self._testMethodName}"
        self.assertFalse(registered(self.name))
        self.addCleanup(self.assert_released)
        d.create_context()
        self.addCleanup(d.destroy_context)
        d.create_viewport(title=self.name, x_pos=-20000, width=480, height=320, vsync=False,
                          small_icon=str(icons/"dpg_icon_small.ico"),
                          large_icon=str(icons/"dpg_icon_large.ico"))

    def assert_released(self):
        self.assertFalse(user.FindWindowW(self.name, None))
        self.assertFalse(registered(self.name))

    def test_unshown(self):
        self.assert_released()

    def test_invalid_adapter(self):
        d.configure_app(auto_device=False, device=1000000)
        d.setup_dearpygui()
        with self.assertRaisesRegex(RuntimeError, "D3D11"):
            d.show_viewport()
        self.assert_released()

    def test_renamed(self):
        d.setup_dearpygui()
        d.show_viewport()
        self.assertTrue(registered(self.name))
        d.set_viewport_title(self.name + "-" + "x"*120)
        d.render_dearpygui_frame()
        self.assertTrue(user.FindWindowW(self.name, None))
        with self.assertRaisesRegex(RuntimeError, "already shown"):
            d.show_viewport()
        d.render_dearpygui_frame()


if __name__ == "__main__":
    unittest.main(verbosity=2)
