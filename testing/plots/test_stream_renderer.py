"""T06 framebuffer comparisons. Run in a separate process with a desktop."""
import math
from pathlib import Path
import tempfile
import unittest

import dearpygui.dearpygui as d

STYLE = dict(kind="dashed", width=2, phase=0, cap="butt", antialias=False, protect_peaks=False)


class StreamRenderer(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        d.create_viewport(width=440, height=310, title="DPG streaming geometry", vsync=False)
        with d.window() as root:
            with d.plot(width=360, height=200, no_inputs=True, no_frame=True,
                        no_mouse_pos=True) as self.plot:
                opts = dict(no_gridlines=True, no_tick_labels=True, no_tick_marks=True,
                            no_label=True, no_initial_fit=True)
                self.x = d.add_plot_axis(d.mvXAxis, **opts)
                self.y = d.add_plot_axis(d.mvYAxis, **opts)
                d.set_axis_limits(self.x, 0, 360)
                d.set_axis_limits(self.y, 0, 200)
        with d.theme() as theme:
            with d.theme_component(d.mvAll):
                for key in (d.mvPlotCol_PlotBg, d.mvPlotCol_FrameBg):
                    d.add_theme_color(key, (0, 0, 0, 255), category=d.mvThemeCat_Plots)
                d.add_theme_style(d.mvPlotStyleVar_PlotPadding, 0, 0, category=d.mvThemeCat_Plots)
                d.add_theme_style(d.mvPlotStyleVar_PlotBorderSize, 0, category=d.mvThemeCat_Plots)
                for key in (d.mvPlotCol_Line, d.mvPlotCol_Fill, d.mvPlotCol_MarkerFill,
                            d.mvPlotCol_MarkerOutline):
                    d.add_theme_color(key, (255, 255, 255, 255), category=d.mvThemeCat_Plots)
        d.bind_theme(theme)
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(root, True)
        self.frames(4)

    def frames(self, n=2):
        for _ in range(n):
            d.render_dearpygui_frame()

    def capture(self):
        self.frames()
        with tempfile.TemporaryDirectory() as output:
            path = str(Path(output) / "plot.png")
            d.output_frame_buffer(path)
            self.frames()
            width, _, _, image = d.load_image(path)
            x, y = map(round, d.get_item_rect_min(self.plot))
            return {(u, v) for u in range(360) for v in range(200)
                    if image[4 * ((y + 199 - v) * width + x + u)] > .25}

    def test_native_consumers_t06(self):
        cases = [(d.add_line_series, {}), (d.add_line_series, {"skip_nan": True}),
                 (d.add_line_series, {"loop": True}), (d.add_line_series, {"line_style": STYLE}),
                 (d.add_scatter_series, {}), (d.add_stair_series, {"pre_step": True}),
                 (d.add_bar_series, {"weight": 12}), (d.add_digital_series, {}),
                 (d.add_shade_series, {}), (d.add_shade_series, {"reference": 20})]
        for add, opts in cases:
            with self.subTest(kind=add.__name__, opts=opts):
                series = add([], [], parent=self.y, **opts)
                tag = d.add_series_buffer(10, channels=3, x_start=380., x_step=-30.)
                d.bind_series_buffer(series, tag)
                d.append_series_data(tag, [[1., 2., 1., 2.], [2., 1., 2., 1.]])
                self.frames()
                self.assertEqual(d._plot("stream", "stats", series)["revision"], 1)
                # Clear first to make the static and styled streams start at phase zero.
                d.clear_series_buffer(tag)
                self.frames()
                y = [20., 60., 80., 30., math.nan, 70., 90., 130., math.inf, 30., -math.inf, 45., 80.]
                if add == d.add_digital_series:
                    y = [v / 50. for v in y]
                y2 = [120., 140.] * 6 + [145.]
                for a, b in ((0, 7), (7, 9), (9, len(y))):
                    d.append_series_data(tag, [y[a:b], y2[a:b]])
                streamed = self.capture()
                status = d._plot("stream", "stats", series)
                self.assertEqual((status["first_index"], status["next_index"], status["revision"]), (3, 13, 5))
                self.assertEqual(status["frame"], d.get_plot_snapshot(self.plot)["frame"])
                self.assertGreaterEqual(status["drawn_ns"], status["accepted_ns"])
                d.unbind_series_buffer(series)
                static = self.capture()
                self.assertGreater(len(static), 0)
                # Same ImPlot primitives, geometry, styling and plot rectangle.
                self.assertEqual(len(streamed ^ static), 0)
                d.delete_item(series)
                d.delete_item(tag)

    def test_phase_and_generations_t06(self):
        origin = 1700000000.
        d.set_axis_limits(self.x, origin, origin + 360.)
        tag = d.add_series_buffer(25, x_start=origin + 20., x_step=11.)
        series = d.add_line_series([], [], parent=self.y, line_style=STYLE)
        d.bind_series_buffer(series, tag)
        d.append_series_data(tag, [[100.] * 25])
        initial = self.capture()
        self.assertTrue(initial)
        d.append_series_data(tag, [[100.]])
        d.append_series_data(tag, [[100.] * 2])
        d.set_axis_limits(self.x, origin + 33., origin + 393.)
        shifted = self.capture()
        self.assertNotEqual(initial, shifted)
        before = d.get_line_style_metrics()["uploads"]
        d.configure_item(series, line_style=dict(STYLE, phase=3))
        self.assertEqual(initial, self.capture())
        self.assertEqual(before, d.get_line_style_metrics()["uploads"])
        # A small zoom during a translation resets the carry, even at Unix timestamps.
        d.configure_item(series, line_style=STYLE)
        d.append_series_data(tag, [[100.] * 2])
        d.set_axis_limits(self.x, origin + 55., origin + 415.0001)
        zoomed = self.capture()
        # A zoom can move the pixel at the exact end of a dash by one position.
        for source, target in ((initial, zoomed), (zoomed, initial)):
            self.assertTrue(all((u - 1, v) in target or (u + 1, v) in target
                                for u, v in source - target))
        # Rebinding destroys the previous phase. At the same zoom the two
        # results must now be pixel-for-pixel identical.
        d.unbind_series_buffer(series, keep_data=False)
        d.bind_series_buffer(series, tag)
        self.assertEqual(zoomed, self.capture())
        d.clear_series_buffer(tag)
        self.assertFalse(self.capture())
        d.set_axis_limits(self.x, origin, origin + 360.)
        d.append_series_data(tag, [[100.] * 25])
        self.assertEqual(initial, self.capture())
        d.append_series_data(tag, [[100.] * 27])
        d.set_axis_limits(self.x, origin + 297., origin + 657.)
        self.assertEqual(initial, self.capture())

    def test_repeated_fragment_uses_absolute_indices(self):
        # A closed rectangle of perimeter 56 px (8 mod 12). The next history
        # is numerically identical but retains just one original sample.
        xy = [[100., 113., 113., 100., 100.], [80., 80., 95., 95., 80.]]
        tag = d.add_series_buffer(5)
        line = d.add_line_series([], [], parent=self.y, line_style=STYLE)
        d.bind_series_buffer(line, tag)
        d.append_series_data(tag, xy)
        initial = self.capture()
        d.append_series_data(tag, [col[1:3] for col in xy])
        d.append_series_data(tag, [col[3:] for col in xy])
        self.assertEqual(d.read_series_data(tag), xy)
        self.assertNotEqual(initial, self.capture())
        d.configure_item(line, line_style=dict(STYLE, phase=4))
        self.assertEqual(initial, self.capture())
        d.configure_item(line, line_style=STYLE)
        # Replacing all samples destroys the overlap and restarts the phase.
        d.append_series_data(tag, xy)
        self.assertEqual(initial, self.capture())


if __name__ == "__main__":
    unittest.main()
