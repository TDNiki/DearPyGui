"""Supplementary T04/T13/T14 tests, scoped to this process's own DPG viewport."""
import ctypes as c
from ctypes import wintypes as wt
import os
from pathlib import Path
import tempfile
import unittest
from support import d, show, frame, stats, user


class Compatibility(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name)/"test.csv"
        self.file.touch()
        self.external = []
        self.internal = []
        d.create_context()
        self.addCleanup(d.destroy_context)

    def receive(self, sender, data, user_data):
        self.external.append((sender, data))

    def internal_drop(self, sender, data, user_data):
        self.internal.append(data)

    def test_t04_edges_clip_and_tab(self):
        opts = dict(file_drop_callback=self.receive)
        with d.window(pos=(0,0), width=520, height=330, no_title_bar=True, **opts):
            with d.tab_bar(tag="tabs"):
                with d.tab(tag="first", label="First"):
                    d.add_button(pos=(15,64),width=100,height=62,tag="a",**opts)
                    d.add_button(pos=(115,64),width=100,height=62,tag="b",**opts)
                with d.tab(tag="second", label="Second"):
                    d.add_button(pos=(15,64),width=200,height=62,tag="c",**opts)
        src = show()
        x,y = d.get_item_rect_min("b")
        self.assertEqual(d.get_item_rect_max("a")[0], x)
        for tag, pt in [("a",(x-1,y+1)), ("b",(x,y+1))]:
            self.assertEqual(src.drop([self.file],pt),1)
            frame()
            self.assertEqual(self.external[-1][0],d.get_alias_id(tag))
        d.set_value("tabs",d.get_alias_id("second"))
        for _ in range(3):
            frame()
        self.assertTrue(d.is_item_visible("c"))
        self.assertEqual(src.drop([self.file],(x,y+1)),1)
        frame()
        self.assertEqual(self.external[-1][0],d.get_alias_id("c"))
        self.assertEqual(len(self.external),3)

    def test_t13_wait_for_input(self):
        src = show()
        d.set_viewport_file_drop_callback(self.receive)
        frame()
        d.configure_app(wait_for_input=True)
        for _ in range(500):
            self.assertEqual(src.drop([self.file]),1)
        # Respect the refused DragEnter. A forced Drop despite NONE is a
        # second reservation attempt, covered by test_t13_pressure_and_exceptions.
        self.assertEqual(src.send(0),0)
        self.assertEqual(stats()["queue_full"],1)
        self.assertEqual(src.send(2),0)
        frame()
        self.assertEqual(len(self.external),500)
        self.assertEqual(src.drop([self.file]),1)
        frame()
        d.configure_app(wait_for_input=False)
        self.assertEqual(len(self.external),501)
        self.assertEqual(stats()["pending"],0)
        self.assertEqual(stats()["accepted"],stats()["delivered"])

    def test_t14_internal_and_external(self):
        with d.window(pos=(0,0), width=540, height=390, no_title_bar=True):
            with d.group(horizontal=True):
                d.add_button(label="Payload", tag="from", width=140, height=64)
                with d.drag_payload(parent="from",payload_type="internal",drag_data="inside"):
                    d.add_text("Data")
                d.add_button(label="Both",tag="to",width=140,height=64,payload_type="internal",
                             drop_callback=self.internal_drop,file_drop_callback=self.receive)
            d.add_input_text(tag="field",file_drop_callback=self.receive)
        with d.file_dialog(tag="dialog", show=False, width=440, height=340,
                           default_path=str(self.file.parent)):
            d.add_file_extension(".csv")
        src = show()
        hwnd = wt.HWND(src.hwnd)
        pid = wt.DWORD()
        self.assertEqual(user.GetWindowThreadProcessId(hwnd,c.byref(pid)),c.windll.kernel32.GetCurrentThreadId())
        self.assertEqual(pid.value,os.getpid())

        # Same in-process fixture as testing/plots/test_events.py. The native
        # input stream belongs exclusively to this test window.
        def post(point, kind=0x200):
            x,y = map(int,point)
            user.SendMessageW(hwnd,kind,0,x+(y<<16))
            msg = wt.MSG()
            while user.PeekMessageW(c.byref(msg),hwnd,0x2a3,0x2a3,1):
                pass
            frame()

        def center(tag):
            return tuple((a+b)//2 for a,b in zip(d.get_item_rect_min(tag), d.get_item_rect_max(tag)))

        start,end = center("from"),center("to")
        self.assertEqual(src.drop([self.file],end),1)
        frame()
        self.assertTrue(self.external)
        self.assertFalse(self.internal)
        post(start)
        post(start)
        post(start,0x201)
        post((start[0]+22,start[1]))
        post(end)
        post(end)
        post(end,0x202)
        frame()
        self.assertEqual(self.internal,["inside"])
        self.assertEqual(len(self.external),1)
        field = center("field")
        post(field)
        post(field)
        post(field,0x201)
        post(field,0x202)
        user.SendMessageW(hwnd,0x102,ord("z"),1)
        frame()
        frame()
        self.assertEqual(d.get_value("field"),"z")
        self.assertEqual(src.drop([self.file],field),1)
        frame()
        self.assertEqual(d.get_value("field"),"z")
        self.assertEqual(len(self.external),2)
        d.show_item("dialog")
        frame()
        frame()
        self.assertTrue(d.get_item_configuration("dialog")["show"])
        d.hide_item("dialog")
        frame()
        self.assertEqual(len(self.external),2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
