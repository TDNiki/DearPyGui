"""Windows integration. The source operates only on the current thread's test HWND."""
import ctypes as c
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from support import d, show, frame, stats, user, wt


class External(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "Папка.csv"
        self.folder.mkdir()
        self.files = [self.folder / s for s in ("A.CsV", "b.csv.tmp", ".csv", "x.tar.gz", "noext", "файл 📁.csv")]
        for f in self.files:
            f.touch()
        self.csv = self.files[0]
        self.calls = []
        self.ready = threading.Event()
        self.user = object()
        d.create_context()
        self.addCleanup(d.destroy_context)
        self.assertEqual(d.get_file_drop_status()["target_count"], 0)

    def record(self, sender, data, user_data):
        self.calls.append((sender, data, user_data))
        self.ready.set()

    def scene(self, manual=True, full=False, visible=False):
        opts = dict(file_drop_callback=self.record, file_drop_user_data=self.user,
                    accepted_extensions=[".csv", ".tar.gz"])
        if full:
            opts.update(file_drag_enter_callback=self.record, file_drag_over_callback=self.record,
                        file_drag_leave_callback=self.record)
        with d.window(tag="window", width=450, height=355, pos=(5, 5), **opts):
            with d.child_window(tag="child", width=340, height=220, **opts):
                d.add_button(tag="a", label="First", width=160, height=60, **opts)
                d.add_button(tag="b", label="Second", width=160, height=60, **opts)
        self.src = show(manual, visible)
        d.set_viewport_file_drop_callback(self.record, accept_directories=True, user_data="viewport")
        frame()
        self.a = self.inset("a")
        self.b = self.inset("b")
        self.assertEqual(d.get_file_drop_status()["state"], "ready")
        self.assertEqual(stats()["registrations"], 1)

    @staticmethod
    def inset(tag):
        return tuple(v + 5 for v in d.get_item_rect_min(tag))

    def test_t02_switch_and_worker(self):
        src = show()
        self.assertEqual(stats()["ole_starts"], 0)
        with d.window() as win:
            ids = [d.add_button(file_drop_callback=self.record) for i in range(1000)]
        frame()
        self.assertEqual(stats()["registrations"], 1)
        for tag in ids[::2]:
            d.set_item_file_drop_callback(tag, None)
        frame()
        d.delete_item(win)
        frame()
        self.assertEqual(stats()["revocations"], 1)
        self.assertEqual(d.get_file_drop_status()["state"], "disabled")
        d.configure_app(wait_for_input=True)
        def worker():
            time.sleep(.025)
            d.set_viewport_file_drop_callback(self.record)
        t = threading.Thread(target=worker)
        t.start()
        deadline = time.monotonic() + 2
        while d.get_file_drop_status()["state"] != "ready" and time.monotonic() < deadline:
            d.render_dearpygui_frame()
        t.join()
        self.assertEqual(stats()["registrations"], 2)
        self.assertEqual(src.drop([self.csv]), 1)
        frame()
        self.assertEqual(len(self.calls), 1)
        d.configure_app(wait_for_input=False)
        d.set_viewport_file_drop_callback(None)
        frame()
        self.assertEqual(stats()["revocations"], 2)
        self.assertEqual(stats()["ole_starts"], stats()["ole_ends"])

    def test_t04_t05_selection_and_positions(self):
        self.scene()
        for pt, expected in ((self.a, "a"), (self.b, "b"), ((200, 190), "child"), ((395, 270), "window")):
            self.assertEqual(self.src.drop([self.csv], pt), 1)
            frame()
            self.assertEqual(self.calls[-1][0], d.get_alias_id(expected))
        self.assertEqual(self.calls[0][1]["local_position"], (5., 5.))
        x, y = d.get_item_rect_min("a")
        right, bottom = d.get_item_rect_max("a")
        for pt in [(x, y), (right-1, bottom-1), (right-1, y), (x, bottom-1),
                   ((x+right)//2, (y+bottom)//2)]:
            self.assertEqual(self.src.drop([self.csv], pt), 1)
            frame()
            self.assertEqual(self.calls[-1][1]["local_position"], (pt[0]-x, pt[1]-y))
        self.src.drop([self.csv], (right, y+1))
        frame()
        self.assertEqual(self.calls[-1][0], d.get_alias_id("child"))
        self.assertEqual(self.src.drop([self.csv], (-1, 200)), 0)
        self.assertEqual(self.src.drop([self.csv], (700, 500)), 0)
        d.add_window(tag="mask", pos=(1, 1), width=270, height=210)
        frame()
        frame()
        self.src.drop([self.csv], self.a)
        frame()
        self.assertEqual(self.calls[-1][0], 0)
        d.add_window(tag="modal", modal=True, width=200, height=140)
        frame()
        frame()
        self.assertEqual(self.src.drop([self.csv], (600, 370)), 0)
        self.assertEqual(self.src.drop([self.csv], self.a), 0)

    def test_t04_image_plot_text(self):
        opts = dict(file_drop_callback=self.record)
        with d.texture_registry():
            tex = d.add_static_texture(1,1,[1.,1.,1.,1.])
        with d.window(width=560,height=405,pos=(0,0)):
            d.add_input_text(tag="editor", **opts)
            d.add_image(tex,width=100,height=40,tag="image", **opts)
            with d.plot(width=350,height=180,tag="chart", **opts):
                d.add_plot_axis(d.mvXAxis)
                d.add_plot_axis(d.mvYAxis)
        src = show()
        for name in ("editor","image","chart"):
            pt=self.inset(name)
            self.assertEqual(src.drop([self.csv],pt),1,name)
            frame()
            self.assertEqual(self.calls[-1][0],d.get_alias_id(name))
        self.assertEqual(d.get_value("editor"),"")

    def test_t06_t07_batches(self):
        self.scene()
        data = self.files[:5] + [self.csv, self.folder]
        self.assertEqual(self.src.drop(data, self.a), 1)
        self.assertEqual(list(self.src.counts), [1, 1, 1])
        frame()
        self.assertEqual(len(self.calls), 1)
        sender, event, marker = self.calls.pop()
        self.assertIs(marker, self.user)
        self.assertEqual(sender, d.get_alias_id("a"))
        self.assertEqual(event["files"], list(map(str, (self.csv, self.files[3], self.csv))))
        self.assertEqual(event["rejected_count"], 4)
        self.assertEqual(event["received_count"], 7)
        self.assertEqual(event["paths"], event["files"])
        self.assertEqual(self.src.drop([self.files[1]], self.a), 0)
        d.configure_item("a", file_drop_multiple=False)
        frame()
        self.assertEqual(self.src.drop(data, self.a), 0)
        d.configure_item("a", accept_directories=True, file_drop_multiple=True)
        frame()
        self.assertFalse(self.calls)
        self.assertEqual(self.src.drop(data, self.a), 1)
        frame()
        self.assertEqual(self.calls[-1][1]["directories"], [str(self.folder)])
        self.assertEqual(self.src.drop([self.files[-1], self.folder / "missing.csv"]), 1)
        frame()
        self.assertEqual(self.calls[-1][1]["paths"], [str(self.files[-1])])
        self.assertEqual(self.calls[-1][1]["rejected_count"], 1)
        self.assertEqual(self.calls[-1][0], 0)
        long_path = self.folder / ("l"*180) / ("b"*80)
        extended = Path("\\\\?\\"+str(long_path))
        extended.mkdir(parents=True)
        child = extended/"long.csv"
        child.touch()
        self.addCleanup(extended.rmdir)
        self.addCleanup(child.unlink)
        self.assertEqual(self.src.drop([child]), 1)
        frame()
        self.assertEqual(self.calls[-1][1]["paths"], [str(child)])

    def test_t08_t09_motion(self):
        self.scene(full=True)
        self.assertEqual(self.src.send(0, self.a), 1)
        for i in range(10000):
            self.src.send(1, (self.a[0]+i%10,self.a[1]), keys=8|4|32)
        self.assertEqual(stats()["reads"],0)
        self.assertEqual(stats()["attributes"],0)
        frame()
        self.assertEqual(stats()["highlights"],1)
        self.src.send(1,self.b)
        self.src.send(1,self.a)
        self.src.send(2)
        frame()
        ev=[x[1] for x in self.calls]
        self.assertEqual([e["event"] for e in ev],
                         ["drag_enter","drag_over","drag_leave","drag_enter","drag_leave","drag_enter","drag_leave"])
        self.assertEqual([e["reason"] for e in ev if e["reason"]],["switch","switch","cancel_or_exit"])
        self.assertEqual(len({e["session_id"] for e in ev}),1)
        self.assertEqual(ev[1]["modifiers"],("ctrl","shift","alt"))
        self.assertEqual(ev[1]["position"],(self.a[0]+9,self.a[1]))
        self.assertTrue(all("paths" not in e for e in ev))
        self.assertTrue(all(a["sequence"]<b["sequence"] for a,b in zip(ev,ev[1:])))
        self.assertFalse(d.get_file_drop_status()["active"])
        d.configure_item("a",file_drop_highlight=False)
        frame()
        self.src.send(0,self.a)
        frame()
        self.assertEqual(stats()["highlights"],1)
        self.assertEqual(self.src.send(3,self.a,paths=[self.files[1]]),0)
        frame()
        self.assertEqual(self.calls[-1][1]["reason"],"filter")
        self.src.drop([self.csv],self.a)
        frame()
        self.assertEqual(self.calls[-1][1]["event"],"drop")
        self.assertNotEqual(self.calls[-1][1]["session_id"],ev[0]["session_id"])

    def test_t08_outside(self):
        self.scene(full=True)
        self.assertEqual(self.src.send(0, self.a), 1)
        self.assertEqual(self.src.send(1, (-1, 120)), 0)
        frame()
        self.assertEqual(self.calls[-1][1]["reason"], "outside")
        self.assertEqual(self.src.send(1, self.b), 1)
        self.assertEqual(self.src.send(1, self.b, effect=2), 0)
        frame()
        self.assertEqual(self.calls[-1][1]["reason"], "effect")
        self.src.send(2)
        frame()
        self.assertFalse(d.get_file_drop_status()["active"])

    def test_t10_com_balance(self):
        ole=c.windll.ole32
        self.assertIn(ole.OleInitialize(None),(0,1))
        try:
            self.scene()
            d.configure_viewport(0, disable_close=True)
            user.SendMessageW(wt.HWND(self.src.hwnd),0x10,0,0)
            frame()
            self.assertEqual(d.get_file_drop_status()["state"],"ready")
            d.delete_item("window")
            d.set_viewport_file_drop_callback(None)
            frame()
            self.assertEqual(stats()["ole_starts"],stats()["ole_ends"])
        finally:
            ole.OleUninitialize()

    def test_t10_already_registered(self):
        from support import dll
        existing = dll.existing
        existing.argtypes = [wt.HWND, c.c_int]
        existing.restype = c.c_int
        src = show()
        self.assertIn(c.windll.ole32.OleInitialize(None), (0, 1))
        try:
            self.assertEqual(existing(src.hwnd, 0), 1)
            try:
                d.set_viewport_file_drop_callback(self.record)
                frame()
                error = d.get_file_drop_status()
                self.assertEqual(error["state"], "error")
                self.assertEqual(error["last_error"]["code"] & 0xffffffff, 0x80040101)
                starts = stats()["ole_starts"]
                for _ in range(3):
                    frame()
                self.assertEqual(stats()["ole_starts"], starts)
                self.assertEqual(stats()["ole_ends"], starts)
                self.assertEqual(stats()["revocations"], 0)
                self.assertEqual(existing(src.hwnd, 1), 1)
            finally:
                self.assertEqual(existing(src.hwnd, 2), 1)
            d.set_viewport_file_drop_callback(self.record)
            frame()
            self.assertEqual(d.get_file_drop_status()["state"], "ready")
            self.assertEqual(src.drop([self.csv]), 1)
            frame()
            self.assertEqual(len(self.calls), 1)
            d.set_viewport_file_drop_callback(None)
            frame()
            self.assertEqual(stats()["revocations"], 1)
        finally:
            c.windll.ole32.OleUninitialize()

    def test_t10_wrong_com_model(self):
        ole=c.windll.ole32
        self.assertIn(ole.CoInitializeEx(None,0),(0,1))
        try:
            src=show()
            d.set_viewport_file_drop_callback(self.record)
            frame()
            status=d.get_file_drop_status()
            self.assertEqual(status["state"],"error")
            self.assertEqual(status["last_error"]["code"] & 0xffffffff,0x80010106)
            frame()
            self.assertEqual(stats()["errors"],1)
        finally:
            ole.CoUninitialize()
        d.set_viewport_file_drop_callback(self.record)
        frame()
        self.assertEqual(d.get_file_drop_status()["state"],"ready")
        self.assertEqual(src.drop([self.csv]),1)
        frame()

    def test_t11_adversarial_source(self):
        self.scene(full=True)
        self.assertEqual(self.src.send(0,self.a,mode=1),0)
        self.assertFalse(d.get_file_drop_status()["active"])
        self.assertEqual(self.src.send(0,self.a,effect=2),0)
        self.assertEqual(self.src.send(3,self.a,effect=2,paths=[self.csv]),0)
        for mode in (1,2,3,4,5):
            self.assertEqual(self.src.drop([self.csv],self.a,mode=mode),0)
            self.assertEqual(self.src.counts[2],int(mode>=3))
            frame()
        for bad in ([],["relative.csv"],[self.csv]*4097):
            self.assertEqual(self.src.drop(bad,self.a),0)
            frame()
        self.assertEqual(self.calls[-1][1]["reason"],"limit")
        self.assertTrue(all(e[1]["event"]!="drop" for e in self.calls))
        self.assertEqual(self.src.drop([self.csv]*4096,self.a),1)
        frame()
        self.assertEqual(self.calls[-1][1]["received_count"],4096)
        # 4096 strings with 1023 code units plus their NULs. Only the first
        # path exists. Pad one synthetic name for the shorter first entry.
        name="C:\\"+"x"*1015+".none"
        self.assertEqual(len(name),1023)
        paths=[str(self.csv),name+"a"*(1023-len(str(self.csv)))]+[name]*4094
        self.assertEqual(self.src.drop(paths,self.a),1)
        frame()
        self.assertEqual(self.calls[-1][1]["rejected_count"],4095)
        paths[-1]+="a"
        self.assertEqual(self.src.drop(paths,self.a),0)
        frame()
        self.assertEqual(self.calls[-1][1]["reason"],"limit")

    def test_t12_expiration(self):
        self.scene()
        for change in ("replace","recreate","context"):
            self.assertEqual(self.src.drop([self.csv],self.a),1)
            d.render_dearpygui_frame()
            pending=d.get_callback_queue()
            self.assertTrue(pending)
            if change=="replace":
                d.set_item_file_drop_callback("a",self.record)
            elif change=="recreate":
                d.delete_item("a")
                d.add_button(tag="a",label="New",file_drop_callback=self.record,parent="child",width=140,height=40)
            else:
                d.destroy_context()
                d.create_context()
                self.scene()
            d.run_callbacks(pending)
            self.assertFalse(self.calls)
            frame()
            self.a=self.inset("a")
        self.assertEqual(self.src.drop([self.csv],self.a),1)
        frame()
        self.assertEqual(len(self.calls),1)

    def test_t13_byte_limit(self):
        self.scene()
        directory = Path("\\\\?\\" + str(self.folder))
        for _ in range(5):
            directory /= "d"*174
            directory.mkdir()
            self.addCleanup(directory.rmdir)
        length = len(str(directory).encode("utf-16-le")) // 2
        path = directory / ("x"*(1023-length-5)+".csv")
        self.assertEqual(len(str(path).encode("utf-16-le")), 2046)
        path.touch()
        self.addCleanup(path.unlink)
        for n in range(4):
            self.assertEqual(self.src.drop([path]*4096), 1)
            self.assertEqual(stats()["bytes"], (n+1)*8*1024*1024)
        self.assertEqual(self.src.drop([self.csv]), 0)
        self.assertEqual(d.get_file_drop_status()["last_error"]["message"], "queue_full")
        self.assertEqual(stats()["pending"], 4)
        frame()
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(all(len(e["paths"]) == 4096 for _,e,_ in self.calls))
        self.calls[0][1]["paths"].clear()
        self.assertEqual(len(self.calls[1][1]["paths"]), 4096)
        self.assertEqual(stats()["bytes"], 0)
        self.assertEqual(self.src.drop([self.csv]), 1)
        frame()
        self.assertEqual(len(self.calls), 5)

    def test_t13_pressure_and_exceptions(self):
        self.scene()
        for _ in range(500):
            self.assertEqual(self.src.drop([self.csv], self.a),1)
        self.assertEqual(self.src.drop([self.csv],self.a),0)
        self.assertEqual(d.get_file_drop_status()["last_error"]["message"],"queue_full")
        self.assertEqual(stats()["pending"],500)
        frame()
        self.assertEqual(len(self.calls),500)
        self.assertEqual(stats()["bytes"],0)
        self.assertEqual(self.src.drop([self.csv],self.a),1)
        frame()
        self.assertEqual(len(self.calls),501)
        def remove(sender, event, marker):
            d.delete_item(sender)
            raise RuntimeError("expected test exception")
        d.set_item_file_drop_callback("a",remove)
        frame()
        self.src.drop([self.csv],self.a)
        self.src.drop([self.csv],self.a)
        with redirect_stderr(io.StringIO()) as captured:
            frame()
        self.assertEqual(captured.getvalue().count("RuntimeError: expected test exception"),1)
        # Removing A invalidates the last frame and reflows B.
        frame()
        self.assertEqual(self.src.drop([self.csv],self.inset("b")),1)
        frame()

    def test_t13_auto_and_stale(self):
        self.scene(manual=False)
        started=threading.Event()
        gate=threading.Event()
        def slow(sender,event,user_data):
            started.set()
            gate.wait(2)
            time.sleep(.2)
            self.record(sender,event,user_data)
        d.set_item_file_drop_callback("a",slow)
        d.render_dearpygui_frame()
        self.assertEqual(self.src.drop([self.csv],self.a),1)
        d.render_dearpygui_frame()
        self.assertTrue(started.wait(2))
        self.assertEqual(self.src.drop([self.csv],self.b),1)
        d.render_dearpygui_frame()
        d.delete_item("b")
        gate.set()
        self.assertTrue(self.ready.wait(3))
        self.assertEqual(stats()["cancelled"],1)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(stats()["pending"],0)
        self.assertEqual(stats()["accepted"],stats()["delivered"]+stats()["cancelled"])

    def test_t14_independent(self):
        self.scene()
        internal=[]
        d.configure_item("a", drop_callback=lambda *args: internal.append(args),payload_type="internal")
        with d.drag_payload(parent="b",payload_type="internal",drag_data="inside"):
            d.add_text("internal")
        frame()
        self.assertEqual(self.src.drop([self.csv],self.a),1)
        frame()
        self.assertFalse(internal)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(d.get_item_configuration("a")["payload_type"],"internal")


if __name__=="__main__":
    unittest.main(verbosity=2)
