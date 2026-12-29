"""DPG-PLOT-03. Exercise the installed renderer on a real Direct3D viewport."""
import math
import os
import unittest

import test_stream_renderer as base

d, STYLE = base.d, base.STYLE


class PhaseRenderer(unittest.TestCase):
    def setUp(self):
        self.view = base.StreamRenderer()
        self.addCleanup(self.view.doCleanups)
        self.view.setUp()
        self.x, self.y = self.view.x, self.view.y
        self.dpi = d.get_plot_snapshot(self.view.plot)["dpi_scale"]
        self.assertGreater(self.dpi, 0)
        self.assertTrue(math.isfinite(self.dpi))

    def line(self, xs=(), ys=None, **kw):
        opts = dict(phase_mode="per_run", line_style=STYLE, parent=self.y, no_legend=True)
        return d.add_line_series(xs, [70.]*len(xs) if ys is None else ys, **{**opts, **kw})

    def status(self, series):
        return d.get_line_style_status(series, include_phase=True)

    def render(self, series):
        self.view.frames(1)
        s = self.status(series)
        self.assertEqual(s["frame"], d.get_plot_snapshot(self.view.plot)["frame"])
        self.assertEqual(s["mode"], "styled")
        self.assertTrue(s["phase_active"])
        return s["runs"]

    def test_exact_and_revised_t03(self):
        for kind, period in (("dashed", 12), ("dotted", 6), ("dash_dot", 18), ("dash_dot_dot", 22)):
            for user in (0., 2.5):
                for tail in ([1, 2, 4, 5], [1, 2, 5]):
                    with self.subTest(kind=kind, phase=user, tail=tail):
                        d.set_axis_limits(self.x, -.3125, 5.3125)
                        line = self.line([0, 1, 2, 4], line_style=dict(STYLE, kind=kind, phase=user))
                        start = self.render(line)[0]
                        self.assertFalse(start["carried"])
                        d.set_value(line, [tail, [70.]*len(tail)])
                        d.set_axis_limits(self.x, -.1875, 5.4375)
                        run = self.render(line)[0]
                        self.assertTrue(run["carried"])
                        self.assertEqual(run["anchor_index"], 0)
                        self.assertAlmostEqual(run["effective_phase"], (user + 64/self.dpi) % period)
                        self.assertEqual(run["last_reset_frame"], start["last_reset_frame"])
                        d.delete_item(line)

    def test_gaps_and_inner_matches_t04_t05_t06(self):
        line = self.line([0, 64, 128, 0, 3, 5, 20, 7, 42],
                         [10, 58, 106, math.nan, math.inf, 55, 55, -math.inf, 8])
        self.assertEqual(len(self.render(line)), 3)
        d.set_value(line, [[54, 64, 128, 2, 5, 20, 28, 4, 9],
                           [58, 58, 106, math.nan, 55, 55, 55, math.inf, 12]])
        runs = self.render(line)
        self.assertEqual([(r["start"], r["stop"], r["anchor_index"]) for r in runs],
                         [(0, 3, 1), (4, 7, 4), (8, 9, None)])
        self.assertAlmostEqual(runs[0]["effective_phase"], (80/self.dpi - 10/self.dpi) % 12)
        self.assertEqual(runs[2]["last_reset_reason"], "no_overlap")
        d.set_value(line, [[0, 1, 2, 3, 4], [70]*5])
        self.render(line)
        d.set_value(line, [[3, 4, 5, 0, 1, 2], [70]*6])
        self.assertEqual(self.render(line)[0]["anchor_index"], 3)
        d.set_value(line, [[10, 11, 12, 10, 11], [8]*5])
        self.render(line)
        d.set_value(line, [[10, 11], [8, 8]])
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "ambiguous_overlap")

    def test_source_and_axis_t07_t10_t12(self):
        src = self.line([0, 64, 128], [10, 58, 106])
        opts = dict(no_gridlines=True, no_tick_labels=True, no_tick_marks=True,
                    no_label=True, no_initial_fit=True)
        second = d.add_plot_axis(d.mvYAxis2, parent=self.view.plot, **opts)
        d.set_axis_limits(second, 0, 400)
        clone = self.line(source=src, parent=second)
        self.render(clone)
        d.set_value(src, [[64, 128, 165], [58, 106, 115]])
        other = self.render(clone)[0]
        # A second axis consumes part of the plot's width.
        left, top, right, bottom = d.get_plot_snapshot(self.view.plot)["rect"]
        dx = 64 * (right-left) / 360
        for line, height in ((src, 200), (clone, 400)):
            length = math.hypot(dx, 48 * (bottom-top)/height)
            self.assertAlmostEqual(self.status(line)["runs"][0]["effective_phase"], (length/self.dpi) % 12)
        self.assertNotEqual(other["effective_phase"], self.status(src)["runs"][0]["effective_phase"])
        d.set_axis_limits(second, 0, 300)
        self.assertEqual(self.render(clone)[0]["last_reset_reason"], "scale_changed")
        self.assertTrue(self.status(src)["runs"][0]["carried"])
        replacement = self.line([64, 128, 165], [58, 106, 115], tag="replacement")
        d.configure_item(clone, source=replacement)
        self.assertEqual(self.render(clone)[0]["last_reset_reason"], "source_changed")
        d.delete_item(replacement)
        self.line([3, 4], [9, 10], tag="replacement")
        d.configure_item(clone, source="replacement")
        r = self.render(clone)[0]
        self.assertEqual((r["last_reset_reason"], r["carried"], r["stop"]), ("source_changed", False, 2))

    def test_ring_copies_and_frame_t08_t09_t10_t19(self):
        ring = d.add_series_buffer(4)
        one, two = self.line(), self.line()
        for item in (one, two):
            d.bind_series_buffer(item, ring)
        d.append_series_data(ring, [[0, 14, 28, 42], [70]*4])
        self.render(one)
        before = self.status(two)
        d.hide_item(two)
        d.append_series_data(ring, [[42, 56], [70, 70]], replace_tail=1)
        self.assertEqual(self.status(two), before)
        self.assertEqual(self.status(one)["revision"], 1)
        self.assertEqual(d.get_values([one, two])[0][0][-1], 56)
        self.assertEqual(self.render(one)[0]["anchor_absolute"], 1)
        self.assertIsNone(self.status(two)["frame"])
        d.append_series_data(ring, [[70], [70]])
        d.append_series_data(ring, [[71], [70]], replace_tail=1)
        d.show_item(two)
        self.assertEqual(self.render(one)[0]["anchor_absolute"], 2)
        self.assertEqual(self.status(two)["runs"][0]["anchor_absolute"], 2)
        self.assertEqual(self.status(two)["revision"], self.status(one)["revision"])
        d.clear_series_buffer(ring)
        d.append_series_data(ring, [[28, 42, 56, 71], [70]*4])
        self.assertEqual(self.render(one)[0]["last_reset_reason"], "cleared")
        self.assertTrue(self.render(one)[0]["carried"])
        single = d.add_series_buffer(1)
        line = self.line()
        d.bind_series_buffer(line, single)
        d.append_series_data(single, [[1], [70]])
        self.render(line)
        d.append_series_data(single, [[1], [70]], replace_tail=1)
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "no_overlap")

    def test_coalesced_replacements_t09(self):
        # Accelerated correctness check. It cannot replace the timed 20 Hz run.
        ring = d.add_series_buffer(50000)
        visible, hidden = self.line(), self.line()
        for line in (visible, hidden):
            d.bind_series_buffer(line, ring)
        d.append_series_data(ring, [[0, 14, 28, 42], [70]*4])
        self.render(visible)
        d.hide_item(hidden)
        for k in range(72000):
            d.append_series_data(ring, [[42], [70 + k % 5]], replace_tail=1, expected_revision=k+1)
            if (k+1) % 6000 == 0:
                self.assertTrue(self.render(visible)[0]["carried"])
                self.assertEqual(self.status(visible)["revision"], k+2)
                self.assertIsNone(self.status(hidden)["frame"])
        d.show_item(hidden)
        self.assertTrue(self.render(hidden)[0]["carried"])
        self.assertEqual(self.status(hidden)["revision"], 72001)
        self.assertEqual(d.get_values([visible, hidden]), [[[0, 14, 28, 42], [70, 70, 70, 74]]]*2)
        info = d.get_series_buffer_info(ring)
        self.assertEqual((info["first_index"], info["next_index"], info["dropped_total"]), (0, 4, 0))

    def test_transitions_t11(self):
        line = self.line([0, 14, 28, 42])
        self.render(line)
        ring = d.add_series_buffer(4)
        d.append_series_data(ring, [[14, 28, 42, 56], [70]*4])
        d.bind_series_buffer(line, ring, continue_signal=True)
        self.assertAlmostEqual(self.render(line)[0]["effective_phase"], (14/self.dpi) % 12)
        d.append_series_data(ring, [[56, 70], [70, 70]], replace_tail=1)
        d.unbind_series_buffer(line, keep_data=True)
        self.assertAlmostEqual(self.render(line)[0]["effective_phase"], (28/self.dpi) % 12)
        d.bind_series_buffer(line, ring, continue_signal=True)
        self.render(line)
        d.unbind_series_buffer(line)
        d.bind_series_buffer(line, ring, continue_signal=True)
        self.assertTrue(self.render(line)[0]["carried"])
        d.append_series_data(ring, d.read_series_data(ring), replace_tail=1)
        d.unbind_series_buffer(line)
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "no_overlap")

    def test_large_times_zoom_and_transform_t12(self):
        origin = 1700000000.0
        d.set_axis_limits(self.x, origin, origin + 360)
        line = self.line([origin + k for k in (0, 64, 128, 256)])
        self.render(line)
        d.set_axis_limits(self.x, origin + 8, origin + 368)
        d.set_value(line, [[origin + k for k in (64, 128, 320)], [70]*3])
        self.assertTrue(self.render(line)[0]["carried"])
        d.set_axis_limits(self.x, origin + 16., origin + 376.0001)
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "scale_changed")
        d.configure_item(self.y, invert=True)
        run = self.render(line)[0]
        self.assertEqual((run["last_reset_reason"], run["carried"]), ("scale_changed", False))
        for mapped in (90, 110):
            d.set_axis_transform(self.y, [(0, 0), (100, mapped), (200, 200)])
            run = self.render(line)[0]
            self.assertEqual((run["last_reset_reason"], run["carried"]), ("transform_changed", False))
            self.assertTrue(self.render(line)[0]["carried"])

    def test_reorder_t07(self):
        src = self.line([0, 14, 28, 42])
        clone = self.line(source=src)
        self.render(src)
        d.set_value(src, [[14, 28, 56], [70]*3])
        self.render(src)
        visible = self.status(clone)["runs"][0]
        d.move_item(clone, parent=self.y, before=src)
        self.assertTrue(self.render(src)[0]["carried"])
        self.assertTrue(self.status(clone)["runs"][0]["carried"])
        self.assertEqual(visible["effective_phase"], self.status(clone)["runs"][0]["effective_phase"])

    def test_eviction_t13(self):
        from array import array
        line = self.line([10, 30, 60])
        self.render(line)
        d.hide_item(line)
        before = d.get_line_style_metrics()["evictions"]
        # Two 3M-point XY arrays need >128 MiB of cache. Both remain off
        # screen, so no oversized draw calls or DX11 resources are required.
        values = array("d", [1200.]) * 3000000
        for _ in range(2):
            large = self.line(values, values)
            self.render(large)
            d.hide_item(large)
        metrics = d.get_line_style_metrics()
        self.assertGreater(metrics["evictions"], before)
        self.assertLessEqual(metrics["cache_bytes"], 128 << 20)
        d.show_item(line)
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "cache_evicted")
        self.assertTrue(self.render(line)[0]["carried"])

    def test_recovery_t13(self):
        line = self.line([10, 30, 60])
        self.render(line)
        try:
            os.environ["DPG_LINES_FAULT"] = "shader_error"
            d.retry_line_style_renderer()
            self.view.frames(1)
            s = self.status(line)
            self.assertEqual((s["mode"], s["phase_active"], s["runs"]), ("fallback", False, []))
        finally:
            os.environ.pop("DPG_LINES_FAULT", None)
            d.retry_line_style_renderer()
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "device_reset")
        self.assertTrue(self.render(line)[0]["carried"])

    def test_modes_and_copies_t19_t20_t22(self):
        line = self.line([0, 14, 28])
        run = self.render(line)[0]
        run["last_reset_reason"] = "broken"
        self.assertEqual(self.status(line)["runs"][0]["last_reset_reason"], "initial")
        metrics = d.get_line_style_metrics()
        d.configure_item(line, line_style=dict(STYLE, phase=3.5), phase_mode="per_run")
        self.assertEqual(self.status(line)["runs"][0]["effective_phase"], 0)
        self.assertEqual(self.render(line)[0]["effective_phase"], 3.5)
        self.assertEqual(d.get_line_style_metrics()["uploads"], metrics["uploads"])
        d.configure_item(line, line_style=dict(STYLE, kind="dotted"))
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "pattern_changed")
        d.configure_item(line, phase_mode="legacy")
        self.view.frames(1)
        self.assertFalse(self.status(line)["phase_active"])
        d.configure_item(line, phase_mode="per_run")
        self.assertEqual(self.render(line)[0]["last_reset_reason"], "phase_mode_changed")
        for style in (dict(STYLE, kind="solid"), None):
            d.configure_item(line, line_style=style)
            self.view.frames(1)
            self.assertFalse(self.status(line)["phase_active"])
            self.assertEqual(self.status(line)["runs"], [])

    def test_local_tail_t21(self):
        for n in (5000, 50000):
            line = self.line()
            ring = d.add_series_buffer(n)
            d.append_series_data(ring, [[20 + 300*i/n for i in range(n)], [10 + 140*i/n for i in range(n)]])
            d.bind_series_buffer(line, ring)
            self.render(line)
            old = d.get_line_style_metrics()
            for step in range(5):
                d.append_series_data(ring, [[322.], [151.+step]], replace_tail=1)
                self.assertTrue(self.render(line)[0]["carried"])
            new = d.get_line_style_metrics()
            self.assertEqual(new["full_builds"], old["full_builds"])
            self.assertEqual(new["local_builds"] - old["local_builds"], 5)
            self.assertLessEqual(new["rebuilt_edges"] - old["rebuilt_edges"], 10)
            d.delete_item(line)
            d.delete_item(ring)


if __name__ == "__main__":
    unittest.main()
