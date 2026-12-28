"""T07-T10. Real Dear PyGui frames. Synthetic input targets only this process's test window."""
import ctypes
import os
import sys
import threading
import unittest
from ctypes import wintypes

import dearpygui.dearpygui as d


class Events(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        self.calls = []
        self.ready = threading.Event()
        with d.window(pos=(0, 0), width=650, height=456) as self.window:
            with d.plot(width=560, height=340, mouse_text_location=d.mvPlot_Location_NorthWest,
                        query=True, crosshairs=True) as self.plot:
                self.legend = d.add_plot_legend()
                self.x = d.add_plot_axis(d.mvXAxis)
                self.y = d.add_plot_axis(d.mvYAxis)
                self.series = d.add_line_series([0., 1.], [0., 1.], parent=self.y, label="Series")

    def record(self, sender, app_data, user_data):
        self.calls.append((sender, app_data, user_data))
        self.ready.set()

    def listen(self, names):
        tag = d.add_plot_event_handler(self.plot, names, tag="events", callback=self.record, user_data="data")
        self.assertEqual(tag, "events")
        self.assertEqual(d.get_item_parent(tag), self.plot)
        return d.get_alias_id(tag)

    def viewport(self, manual=True, input_window=False):
        self.title = "DPG-PLOT-02 events " + str(os.getpid())
        d.configure_app(manual_callback_management=manual)
        d.create_viewport(title=self.title, width=680, height=500, x_pos=-20000, y_pos=20, vsync=False)
        d.setup_dearpygui()
        d.show_viewport()
        for _ in range(3):
            d.render_dearpygui_frame()
        if manual:
            d.run_callbacks(d.get_callback_queue())
        if input_window:
            self.win = ctypes.windll.user32
            self.win.FindWindowW.restype = wintypes.HWND
            self.hwnd = wintypes.HWND(self.win.FindWindowW(None, self.title))
            self.assertTrue(self.hwnd)
            pid = wintypes.DWORD()
            self.win.GetWindowThreadProcessId(self.hwnd, ctypes.byref(pid))
            self.assertEqual(pid.value, os.getpid())

    def mouse(self, x, y, msg=0x200, run=True):
        self.win.SendMessageW(self.hwnd, msg, 0, round(x) + (round(y) << 16))
        # TrackMouseEvent posts an immediate leave for an off-screen window.
        # Consume just that notification, keeping the desktop cursor untouched.
        entry = wintypes.MSG()
        while self.win.PeekMessageW(ctypes.byref(entry), self.hwnd, 0x2A3, 0x2A3, 1):
            pass
        d.render_dearpygui_frame()
        if run:
            d.run_callbacks(d.get_callback_queue())

    def move(self, point):
        self.mouse(*point)
        self.mouse(*point)

    def ctrl(self):
        # SetKeyboardState changes the test thread's own input queue only.
        original = (ctypes.c_ubyte * 256)()
        self.assertTrue(self.win.GetKeyboardState(original))
        self.addCleanup(self.win.SetKeyboardState, original)
        updated = type(original)(*original)
        updated[17] = updated[162] = 128
        self.assertTrue(self.win.SetKeyboardState(updated))
        self.win.SendMessageW(self.hwnd, 0x100, 17, 0x1D0001)
        self.move((110, 150))
        self.assertTrue(d.is_key_down(d.mvKey_ModCtrl))

    def test_t07_configuration_and_visibility(self):
        d.configure_item(self.legend, reverse=True, sort=True)
        self.assertTrue(d.get_item_configuration(self.legend)["reverse"])
        dummy = d.add_dummy_series(parent=self.plot, label="Empty", tag="dummy")
        self.assertEqual(dummy, "dummy")
        self.assertIsNone(d.get_plot_series_state(dummy))
        for kind in ("line", "scatter", "stair", "bar", "digital", "shade"):
            create = getattr(d, "add_" + kind + "_series")
            item = create([30., 40.], [22., 31.], label=kind, parent=self.y, no_fit=True, no_legend=True)
            self.assertTrue(d.get_item_configuration(item)["no_legend"])
            self.assertTrue(d.get_item_configuration(item)["no_fit"])
            d.configure_item(item, no_legend=False)
            self.assertFalse(d.get_item_configuration(item)["no_legend"])
            with self.assertRaises(TypeError):
                d.configure_item(item, no_legend=True, no_fit="bad")
            self.assertFalse(d.get_item_configuration(item)["no_legend"])
        self.viewport()
        self.assertIsNotNone(d.get_plot_series_state(dummy)["color"])
        self.assertLess(d.get_plot_snapshot(self.plot)["x_limits"][1], 3)
        self.assertLess(d.get_plot_snapshot(self.plot)["y_limits"][1], 3)
        sid = self.listen("legend_toggle")
        d.set_plot_series_visible(self.series, False)
        d.render_dearpygui_frame()
        state = d.get_plot_series_state(self.series)
        self.assertFalse(state["drawn"] or state["legend_visible"])
        self.assertEqual(len(state["color"]), 4)
        d.run_callbacks(d.get_callback_queue())
        self.assertEqual(self.calls, [(sid, dict(frame=state["frame"], item=self.series, event="legend_toggle",
                                                 plot=self.plot, value=False, origin="api"), "data")])
        d.set_plot_series_visible(self.series, False)
        for kwargs in ({"no_legend": True}, {"show": False}, {"show": True}, {"no_legend": False}):
            d.configure_item(self.series, **kwargs)
            d.render_dearpygui_frame()
            self.assertFalse(d.get_plot_series_state(self.series)["legend_visible"])
        d.run_callbacks(d.get_callback_queue())
        self.assertEqual(len(self.calls), 1)
        d.hide_item(self.plot)
        d.render_dearpygui_frame()
        self.assertIsNone(d.get_plot_series_state(self.series))
        self.assertIsNone(d.get_plot_series_state(dummy))

        d.show_item(self.plot)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(d.get_plot_series_state(self.series)["legend_visible"])

    def test_t08_fit_appears_in_the_first_displayed_frame(self):
        # A fourth legacy Y1 maps past ImPlot's three available Y slots.
        extra = [d.add_plot_axis(d.mvYAxis, parent=self.plot) for _ in range(3)]
        with self.assertRaises(ValueError):
            d.fit_axis_data(extra[-1])
        self.viewport()
        with self.assertRaises(ValueError):
            d.fit_axis_data(extra[-1])
        self.listen("limits_changed")
        d.set_value(self.series, [[-7., 13.], [0., 1.]])
        d.fit_axis_data(self.x)
        for _ in range(3):
            d.render_dearpygui_frame()
            snap = d.get_plot_snapshot(self.plot)
            d.run_callbacks(d.get_callback_queue())
            if self.calls:
                event = self.calls[0][1]
                self.assertEqual(event["value"], snap["x_limits"])
                self.assertEqual(event["frame"], snap["frame"])
                self.assertEqual(event["item"], self.x)
                self.assertEqual(event["origin"], "api")
                break
        self.assertEqual(len(self.calls), 1)
        self.assertLessEqual(snap["x_limits"][0], -7)
        self.assertGreaterEqual(snap["x_limits"][1], 13)

    def test_t07_shared_legend(self):
        d.hide_item(self.plot)
        common, distinct = [], []
        with d.subplots(1, 2, parent=self.window, width=610, height=350, share_series=True) as group:
            key = d.add_plot_legend(reverse=True, sort=True)
            for _ in range(2):
                with d.plot():
                    d.add_plot_axis(d.mvXAxis)
                    y = d.add_plot_axis(d.mvYAxis)
                    for target, internal in ((common, False), (distinct, True)):
                        target.append(d.add_line_series([0, 1], [1, 0], label="duplicate", parent=y,
                                                        use_internal_label=internal))
        self.viewport()
        d.set_plot_series_visible(common[1], False)
        d.set_plot_series_visible(distinct[1], False)
        d.render_dearpygui_frame()
        self.assertEqual([d.get_plot_series_state(i)["drawn"] for i in common + distinct],
                         [False, False, True, False])
        d.hide_item(key)
        d.hide_item(common[0])
        d.set_plot_series_visible(common[1], True)
        d.render_dearpygui_frame()
        self.assertFalse(d.get_plot_series_state(common[0])["drawn"])
        self.assertTrue(d.get_plot_series_state(common[1])["drawn"])
        d.show_item(key)
        d.hide_item(group)
        d.render_dearpygui_frame()
        self.assertFalse(d.is_subplots_hovered(group))
        self.assertIsNone(d.get_plot_series_state(common[1]))

    def test_t08_manual_lifetime_and_automatic_dispatch(self):
        self.listen("legend_toggle")
        self.viewport()
        d.set_plot_series_visible(self.series, False)
        d.render_dearpygui_frame()
        pending = d.get_callback_queue()
        self.assertTrue(pending)
        d.delete_item(self.series)
        d.add_line_series([0, 1], [0, 1], parent=self.y, tag=self.series)
        d.run_callbacks(pending)
        self.assertFalse(self.calls)
        d.set_plot_series_visible(self.series, False)
        d.render_dearpygui_frame()
        pending = d.get_callback_queue()
        d.delete_item("events")
        self.listen("legend_toggle")
        d.run_callbacks(pending)
        self.assertFalse(self.calls)
        d.configure_app(manual_callback_management=False)
        d.set_plot_series_visible(self.series, True)
        d.render_dearpygui_frame()
        self.assertTrue(self.ready.wait(3.0))
        self.assertIsInstance(self.calls[0][0], int)

    def test_t08_queue_pressure(self):
        self.viewport()
        for _ in range(503):
            d.add_plot_event_handler(self.plot, "legend_toggle", callback=self.record)
        d.set_plot_series_visible(self.series, False)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertEqual(len(self.calls), 503)
        self.assertEqual(len({entry[0] for entry in self.calls}), 503)
        self.assertEqual(len({entry[1]["frame"] for entry in self.calls}), 1)

    @unittest.skipUnless(sys.platform == "win32", "Requires Win32 viewport messages")
    def test_t07_t08_legend_hover_and_drag_tools(self):
        line = d.add_drag_line(parent=self.plot, default_value=.61)
        point = d.add_drag_point(parent=self.plot, default_value=(.24, .73))
        rect = d.add_drag_rect(parent=self.plot, default_value=(.31, .22, .52, .48))
        d.configure_item(self.legend, no_buttons=True, no_highlight_item=True, no_highlight_axis=True)
        self.listen(["tool_press", "tool_release", "legend_hover", "legend_toggle"])
        self.viewport(input_window=True)
        snap = d.get_plot_snapshot(self.plot)
        self.assertIsNotNone(d.get_plot_series_state(self.series)["color"])
        legend = (snap["rect"][0] + 24, snap["rect"][1] + 20)
        self.move(legend)
        self.assertEqual(d.get_plot_snapshot(self.plot)["hovered_series"], self.series)
        self.assertTrue(d.get_plot_series_state(self.series)["legend_hovered"])
        d.configure_item(self.legend, no_buttons=False)
        self.move(legend)
        self.mouse(*legend, 0x201)
        self.mouse(*legend, 0x202)
        state = d.get_plot_series_state(self.series)
        self.assertTrue(state["drawn"])
        self.assertFalse(state["legend_visible"])
        self.mouse(*legend)
        self.assertFalse(d.get_plot_series_state(self.series)["drawn"])
        self.move((110, 150))
        for item, x, y in ((line, .61, .65), (point, .24, .73),
                           (rect, .35, .29), (rect, .52, .48), (rect, .31, .38)):
            self.calls.clear()
            pos = d.plot_to_pixels(self.plot, x, y)
            self.move(pos)
            self.assertTrue(d.get_plot_tool_state(item)["hovered"])
            self.mouse(*pos, 0x201)
            self.assertTrue(d.get_plot_tool_state(item)["clicked"])
            self.assertTrue(d.get_plot_tool_state(item)["held"])
            self.mouse(*pos, 0x202)
            self.assertFalse(d.get_plot_tool_state(item)["held"])
            self.assertEqual([c[1]["event"] for c in self.calls], ["tool_press", "tool_release"])
        self.calls.clear()
        pos = d.plot_to_pixels(self.plot, .24, .73)
        self.move(pos)
        self.mouse(*pos, 0x201)
        self.mouse(610, 248)
        moved = d.get_plot_tool_state(point)
        self.assertTrue(moved["held"])
        self.assertTrue(moved["changed"])
        self.mouse(610, 248, 0x202)
        self.assertEqual([c[1]["event"] for c in self.calls], ["tool_press", "tool_release"])
        self.assertFalse(d.get_plot_tool_state(point)["held"])
        d.configure_item(point, no_inputs=True)
        self.move(d.plot_to_pixels(self.plot, .24, .73))
        self.assertFalse(any(d.get_plot_tool_state(point)[k] for k in ("held", "clicked", "changed", "hovered")))
        self.move((120, 242))
        self.mouse(120, 242, 0x201)
        self.move(d.plot_to_pixels(self.plot, .36, .34))
        self.assertFalse(d.get_plot_tool_state(rect)["held"])
        self.mouse(119, 239, 0x202)
        d.configure_item(self.plot, no_inputs=True)
        self.move(d.plot_to_pixels(self.plot, .61, .50))
        self.assertFalse(any(d.get_plot_tool_state(line)[k] for k in ("held", "clicked", "changed", "hovered")))
        d.hide_item(point)
        d.render_dearpygui_frame()
        self.assertIsNone(d.get_plot_tool_state(point))

    @unittest.skipUnless(sys.platform == "win32", "Requires Win32 viewport messages")
    def test_t09_box_selection_cancel_and_query(self):
        self.listen("selection_end")
        self.viewport(input_window=True)
        start = d.get_plot_snapshot(self.plot)
        with self.assertRaises(RuntimeError):
            d.cancel_plot_selection(self.plot, frame=start["frame"] - 1)
        for ctrl in (False, True):
            if ctrl:
                self.ctrl()
            for a, b in [((110, 125), (340, 220)), ((340, 125), (110, 220)),
                         ((340, 220), (110, 125)), ((110, 220), (340, 125))]:
                self.move(a)
                self.mouse(*a, 0x204)
                self.move(b)
                s = d.get_plot_snapshot(self.plot)
                box = d.get_plot_selection(self.plot)
                self.assertEqual(box, s["selection"])
                self.assertLess(box[0], box[2])
                self.assertLess(box[1], box[3])
                self.assertTrue(d.cancel_plot_selection(self.plot, frame=s["frame"]))
                self.assertFalse(d.cancel_plot_selection(self.plot))
                self.mouse(*b, 0x205)
                self.assertFalse(d.get_plot_query_rects(self.plot))
                self.assertIsNone(d.get_plot_selection(self.plot))
                self.assertEqual(d.get_plot_snapshot(self.plot)["x_limits"], start["x_limits"])
                self.assertFalse(self.calls)
        self.move((110, 125))
        self.mouse(110, 125, 0x204)
        self.move((340, 220))
        box = d.get_plot_selection(self.plot)
        self.mouse(340, 220, 0x205)
        self.assertEqual(d.get_plot_query_rects(self.plot), (box,))
        self.assertEqual([c[1]["value"] for c in self.calls], [box])

    @unittest.skipUnless(sys.platform == "win32", "Requires Win32 viewport messages")
    def test_t09_zoom_reports_the_final_pre_zoom_selection(self):
        self.listen("selection_end")
        self.viewport(input_window=True)
        self.move((125, 134))
        self.mouse(125, 134, 0x204)
        self.move((422, 265))
        final = d.get_plot_selection(self.plot)
        self.mouse(422, 265, 0x205)
        self.assertIsNone(d.get_plot_selection(self.plot))
        self.assertEqual([c[1]["value"] for c in self.calls], [final])
        x, y = d.get_plot_snapshot(self.plot)["x_limits"], d.get_plot_snapshot(self.plot)["y_limits"]
        self.assertEqual(final, (x[0], y[0], x[1], y[1]))
        self.assertFalse(d.get_plot_query_rects(self.plot))

    @unittest.skipUnless(sys.platform == "win32", "Requires Win32 viewport messages")
    def test_t09_plot_axis_and_legend_drag(self):
        target = d.add_button(parent=self.window, label="target", width=240, height=46,
                              payload_type="T", drop_callback=self.record)
        payloads = {}
        for src, kind in [(self.plot, "plot"), (self.x, "axis"), (self.series, "legend_item")]:
            with d.drag_payload(parent=src, plot_source=kind, drag_data=kind, drop_data="unused",
                                payload_type="T") as payload:
                payloads[kind] = payload
                self.assertEqual(d.get_item_configuration(payload)["plot_source"], kind)
        with self.assertRaises(ValueError):
            d.add_drag_payload(parent=self.x, plot_source="plot", tag="invalid")
        self.assertFalse(d.does_item_exist("invalid"))
        self.viewport(input_window=True)
        self.ctrl()
        left, top, right, bottom = d.get_plot_snapshot(self.plot)["rect"]
        pos = d.get_item_rect_min(target)
        end = (pos[0] + 20, pos[1] + 20)
        for kind, a, b in [("plot", 120, 120), ("axis", (left + right) / 2, bottom + 9),
                           ("legend_item", left + 24, top + 20), ("plot", 135, 120)]:
            self.move((a, b))
            self.mouse(a, b, 0x201)
            self.mouse(a + 12, b + 10)
            self.mouse(a + 23, b + 16)
            self.move(end)
            expired = a == 135
            self.mouse(*end, 0x202, run=False)
            if expired:
                d.delete_item(payloads[kind])
            self.move(end)
        self.assertEqual(self.calls, [(target, kind, None) for kind in ("plot", "axis", "legend_item")])

    def test_t10_mouse_text_roundtrip(self):
        for key in ("pan_button", "fit_button", "context_menu_button",
                    "box_select_button", "box_select_cancel_button"):
            with self.assertRaises(ValueError):
                d.add_plot(parent=self.window, tag="invalid_button", **{key: 5})
            self.assertFalse(d.does_item_exist("invalid_button"))
            for value, error in ((-1, ValueError), (10**9, ValueError), (1.5, TypeError)):
                with self.assertRaises(error):
                    d.configure_item(self.plot, mouse_text_always=True, **{key: value})
                self.assertFalse(d.get_item_configuration(self.plot)["mouse_text_always"])
        d.add_plot_axis(d.mvYAxis2, parent=self.plot, opposite=True)
        self.viewport()
        snap = d.get_plot_snapshot(self.plot)
        self.assertEqual(d.get_item_configuration(self.plot)["mouse_text_location"], d.mvPlot_Location_NorthWest)
        with self.assertRaises(ValueError):
            d.configure_item(self.plot, mouse_text_no_format=True, mouse_text_location=999)
        self.assertFalse(d.get_item_configuration(self.plot)["mouse_text_no_format"])
        opts = dict(mouse_text_location=None, mouse_text_no_aux_axes=True,
                    mouse_text_no_format=True, mouse_text_always=True, no_mouse_pos=True)
        d.configure_item(self.plot, **opts)
        d.render_dearpygui_frame()
        config = d.get_item_configuration(self.plot)
        self.assertTrue(config["crosshairs"])
        for k, v in opts.items():
            self.assertEqual(config[k], v)
        after = d.get_plot_snapshot(self.plot)
        self.assertEqual({k: v for k, v in snap.items() if k != "frame"},
                         {k: v for k, v in after.items() if k != "frame"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
