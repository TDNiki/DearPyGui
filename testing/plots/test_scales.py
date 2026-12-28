"""DPG-PLOT-02 T11–T14. Tests run against the installed package, with no NumPy dependency."""
import contextlib
import inspect
import io
import math
import threading
import unittest

import dearpygui.dearpygui as d


class Scales(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        with d.window(label="T11–T14") as self.root:
            with d.plot(width=-1, height=-1, no_mouse_pos=True) as self.plot:
                self.x = d.add_plot_axis(d.mvXAxis)
                self.y = d.add_plot_axis(d.mvYAxis)

    def viewport(self, manual=True):
        d.configure_app(manual_callback_management=manual)
        d.create_viewport(width=700, height=440, vsync=False, title="DPG-PLOT-02 T11–14")
        d.set_primary_window(self.root, True)
        d.setup_dearpygui()
        d.show_viewport()
        for _ in range(3):
            d.render_dearpygui_frame()
        if manual:
            d.run_callbacks(d.get_callback_queue())

    def test_t11_tick_and_knot_validation(self):
        d.set_axis_ticks(self.x, (["Текст", 1700000000.125], ("Текст", 1700000000.250)), keep_default=True)
        for error, pairs in ((TypeError, [[1, 0]]), (ValueError, [["A", math.nan]]),
                             (ValueError, [["A", 0], ["B"]]), (TypeError, [[1, "1"]])):
            with self.assertRaises(error):
                d.set_axis_ticks(self.x, pairs)
        d.reset_axis_ticks(self.x)
        for error, args in ((TypeError, (0, 1, 5.0)), (ValueError, (1, 1, 2)), (ValueError, (0, 1, 1))):
            with self.assertRaises(error):
                d.set_axis_ticks_range(self.x, *args)
        with self.assertRaises(ValueError):
            d.set_axis_ticks_range(self.x, 0, 1, 3, labels=["", ""])
        with self.assertRaises(TypeError):
            d.set_axis_formatter(self.x, "bad")
        with self.assertRaises(KeyError):
            d.set_axis_ticks("unknown", [])
        for knots in ([], [(0, 0)], [(0, 0), (0, 1)], [(1, 1), (2, 1)], [(0, 0), (math.inf, 1)]):
            with self.assertRaises(ValueError):
                d.set_axis_transform(self.x, knots)
        knots = [(0, 0), (1, 2), (3, 3)]
        d.set_axis_transform(self.x, knots)
        with self.assertRaises(ValueError):
            d.configure_item(self.x, scale=d.mvPlotScale_SymLog, show=False)
        self.assertTrue(d.get_item_configuration(self.x)["show"])
        other = d.add_plot_axis(d.mvXAxis, parent=d.add_plot(parent=self.root))
        with self.assertRaises(ValueError):
            d.link_plot_axes((self.x, other))
        d.set_axis_transform(other, knots)
        link = d.link_plot_axes((self.x, other))
        with self.assertRaises(ValueError):
            d.reset_axis_transform(self.x)
        d.unlink_plot_axes(link)
        d.reset_axis_transform(self.x)
        d.configure_item(self.x, scale=d.mvPlotScale_Log10)
        with self.assertRaises(ValueError):
            d.set_axis_transform(self.x, knots)

    def test_t11_native_formats(self):
        long_format = "Температура, °C %+.2lf%%"
        d.configure_item(self.x, tick_format=long_format)
        pie = d.add_pie_series(.5, .5, .4, [1, 2], ["A", "B"], parent=self.y, format="%% %.3g")
        for invalid in ("%s", "%n", "%d", "%*g", "%.2f %f", "%Lf", "%", "%g\0text"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    d.configure_item(self.x, tick_format=invalid, show=False)
                with self.assertRaises(ValueError):
                    d.configure_item(pie, format=invalid, show=False)
        self.assertTrue(d.get_item_configuration(self.x)["show"])
        self.assertTrue(d.get_item_configuration(pie)["show"])
        self.assertEqual(d.get_item_configuration(self.x)["tick_format"], long_format)
        with self.assertRaises(ValueError):
            d.add_pie_series(.5, .5, .4, [1], ["A"], parent=self.y, format="%s", tag="bad-format")
        self.assertFalse(d.does_item_exist("bad-format"))
        self.viewport()

    def test_t11_manual_tick_has_priority(self):
        d.set_axis_limits(self.x, 0, 3)
        self.viewport()
        values = []
        d.set_axis_formatter(self.x, lambda v, _: values.append(v) or str(v))
        d.set_axis_ticks(self.x, [("manual %s", 0)], keep_default=True)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertTrue(values)
        self.assertNotIn(0, values)
        d.reset_axis_ticks(self.x)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertIn(0, values)

    def test_t11_formatter_ticks_transform_frame(self):
        d.set_axis_limits(self.x, 0, 3)
        d.set_axis_limits(self.y, 0, 3)
        d.add_line_series([0, 2, 3], [0, 2, 0], parent=self.y)
        d.add_line_series([0, 2, 3], [0, 1, 0], parent=self.y,
                          line_style=dict(kind="dashed", width=2., phase=0., cap="round",
                                          antialias=None, protect_peaks=True))
        d.set_axis_transform(self.x, [(0, 0), (1, 2), (3, 3)])
        d.set_axis_ticks_range(self.x, 0, 1, 5)
        self.viewport()
        values = []
        d.set_axis_formatter(self.x, lambda v, data: data.append(v) or "Точка %s", user_data=values)
        d.render_dearpygui_frame()
        jobs = d.get_callback_queue()
        self.assertFalse(values)
        d.render_dearpygui_frame()
        self.assertFalse(d.get_callback_queue())
        d.run_callbacks(jobs)
        self.assertEqual(values, [0, .25, .5, .75, 1])
        d.render_dearpygui_frame()
        self.assertFalse(d.get_callback_queue())
        left, _, right, _ = d.get_plot_snapshot(self.plot)["rect"]
        pixel = d.plot_to_pixels(self.plot, 2, 0)
        self.assertAlmostEqual((pixel[0] - left)/(right - left), 5/6)
        self.assertAlmostEqual(d.pixels_to_plot(self.plot, *pixel)[0], 2)
        d.set_axis_transform(self.x, [(0, 0), (1, 1), (3, 3)])
        # The last published transform remains readable until the next render.
        self.assertEqual(d.plot_to_pixels(self.plot, 2, 0), pixel)
        d.render_dearpygui_frame()
        left, _, right, _ = d.get_plot_snapshot(self.plot)["rect"]
        self.assertAlmostEqual((d.plot_to_pixels(self.plot, 2, 0)[0] - left)/(right - left), 2/3)
        d.set_axis_ticks(self.x, [["A", 1], ("B", 1), ["B", 2]], keep_default=True)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        d.reset_axis_ticks(self.x)

    def test_t11_time_formatter_expired_and_failed_callbacks(self):
        d.configure_item(self.x, scale=d.mvPlotScale_Time)
        d.set_axis_limits(self.x, 1700000000, 1700000010)
        self.viewport()
        values = []
        d.set_axis_formatter(self.x, lambda v, u: values.append(v) or "Время")
        d.render_dearpygui_frame()
        stale = d.get_callback_queue()
        self.assertTrue(stale)
        d.set_axis_formatter(self.x, lambda v, u: values.append(v) or "Узел")
        d.run_callbacks(stale)
        self.assertFalse(values)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertGreater(len(values), 1)
        self.assertEqual(len(values), len(set(values)))
        self.assertTrue(all(1700000000 <= v <= 1700000010 for v in values))
        for formatter in (lambda v, u: 1/0, lambda v, u: 7):
            d.set_axis_formatter(self.x, formatter)
            d.render_dearpygui_frame()
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                d.run_callbacks(d.get_callback_queue())
            self.assertIn("Error", errors.getvalue())
        d.set_axis_formatter(self.x)
        d.render_dearpygui_frame()
        self.assertIsNotNone(d.get_plot_snapshot(self.plot))
        d.set_axis_formatter(self.x, lambda v, u: values.append("stale") or "old")
        d.render_dearpygui_frame()
        stale = d.get_callback_queue()
        self.assertTrue(stale)
        d.delete_item(self.x)
        d.add_plot_axis(d.mvXAxis, tag=self.x, parent=self.plot)
        d.run_callbacks(stale)
        self.assertNotIn("stale", values)

    def test_t11_automatic_queue(self):
        self.viewport(manual=False)
        called = threading.Event()

        def formatter(value, user_data):
            self.assertEqual(user_data, "abc")
            # A regular DPG operation in the callback must not deadlock.
            d.get_item_configuration(self.x)
            called.set()
            return "OK"

        d.set_axis_ticks_range(self.x, 0, 1, 2)
        d.set_axis_formatter(self.x, formatter, user_data="abc")
        d.render_dearpygui_frame()
        self.assertTrue(called.wait(3.0))
        d.set_axis_formatter(self.x)

    def test_t12_references(self):
        stem = d.add_stem_series([0, 1], [1, 2], parent=self.y, reference=-2)
        self.assertEqual(d.get_item_configuration(stem)["reference"], -2)
        d.configure_item(stem, reference=3., horizontal=True)
        self.assertEqual(d.get_item_configuration(stem)["reference"], 3)
        self.assertTrue(d.get_item_configuration(stem)["horizontal"])
        with self.assertRaises(ValueError):
            d.configure_item(stem, show=False, reference=math.inf)
        self.assertTrue(d.get_item_configuration(stem)["show"])
        with self.assertRaises(ValueError):
            d.add_shade_series([0], [1], y2=[1], reference=-2, parent=self.y, tag="invalid")
        self.assertFalse(d.does_item_exist("invalid"))
        shade = d.add_shade_series([0, 1], [1, 2], y2=[3, 4], parent=self.y)
        before = d.get_value(shade), d.get_item_configuration(shade)
        with self.assertRaises(ValueError):
            d.configure_item(shade, reference=1, show=False, label="invalid")
        self.assertEqual((d.get_value(shade), d.get_item_configuration(shade)), before)
        d.configure_item(shade, y2=[], reference=-2)
        self.assertEqual(d.get_item_configuration(shade)["reference"], -2)
        with self.assertRaises(ValueError):
            d.configure_item(shade, y2=[3, 3])
        d.configure_item(shade, reference=None, y2=[3, 3])
        self.assertEqual(d.get_value(shade)[2], [3, 3])
        initial = d.add_shade_series([0], [7], parent=self.y)
        d.configure_item(initial, reference=3)
        self.assertEqual(d.get_item_configuration(initial)["reference"], 3)
        d.configure_item(initial, reference=None)
        ring = d.add_series_buffer(4, channels=3)
        bound = d.add_shade_series([], [], reference=3, parent=self.y)
        d.bind_series_buffer(bound, ring)
        d.append_series_data(ring, [[0, 1], [1, 2], [3, 4]])
        with self.assertRaises(ValueError):
            d.configure_item(bound, reference=None, show=False)
        self.assertTrue(d.get_item_configuration(bound)["show"])
        d.unbind_series_buffer(bound, keep_data=False)
        d.configure_item(bound, reference=None)
        d.bind_series_buffer(bound, ring)
        self.assertEqual(d.get_value(bound), [[0, 1], [1, 2], [3, 4]])
        self.viewport()

    def test_t12_pie_label_formatter(self):
        values = []

        def label(value):
            values.append(value)
            return "Тест %s " * 120

        pie = d.add_pie_series(.5, .5, .45, [2, 2], ["A", "B"], exploding=True,
                               label_formatter=label, parent=self.y)
        self.assertTrue(d.get_item_configuration(pie)["exploding"])
        self.assertIs(d.get_item_configuration(pie)["label_formatter"], label)
        self.viewport()
        self.assertEqual(values, [2])
        d.render_dearpygui_frame()
        d.configure_item(pie, values=[1, 2])
        d.render_dearpygui_frame()
        stale = d.get_callback_queue()
        self.assertTrue(stale)
        d.configure_item(pie, values=[4, 4])
        d.run_callbacks(stale)
        self.assertEqual(values, [2])
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertEqual(values, [2, 4])
        d.configure_item(pie, label_formatter=lambda v: 1/0)
        d.render_dearpygui_frame()
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            d.run_callbacks(d.get_callback_queue())
        self.assertIn("ZeroDivisionError", errors.getvalue())
        d.configure_item(pie, label_formatter=None)
        self.assertIsNone(d.get_item_configuration(pie)["label_formatter"])
        d.render_dearpygui_frame()
        d.set_value(pie, [])
        d.render_dearpygui_frame()
        self.assertEqual(d.get_value(pie), [])
        d.configure_item(pie, values=[1, 3])
        d.render_dearpygui_frame()

    def test_t12_pie_shared_source(self):
        values = []
        source = d.add_pie_series(.5, .5, .45, [1, 2], ["X", "Y"], parent=self.y, show=False)
        d.add_pie_series(.5, .5, .45, [1, 2], ["A", "B"], parent=self.y, source=source,
                         label_formatter=lambda v: values.append(v) or str(v))
        self.viewport()
        self.assertCountEqual(values, [1, 2])
        values.clear()
        d.set_value(source, [[1, 3]])
        d.render_dearpygui_frame()
        stale = d.get_callback_queue()
        self.assertTrue(stale)
        d.set_value(source, [[1, 4]])
        d.run_callbacks(stale)
        self.assertFalse(values)
        d.render_dearpygui_frame()
        d.run_callbacks(d.get_callback_queue())
        self.assertCountEqual(values, [1, 4])

    def test_t12_histograms(self):
        d.add_plot_legend(parent=self.plot)
        h = d.add_histogram_series([.1, .2, .8], label="H", parent=self.y, bins=2, min_range=0, max_range=1)
        h2 = d.add_2d_histogram_series([.1, .2, .8], [.1, .2, .8], parent=self.y, label="H2",
                                      xbins=2, ybins=2, xmin_range=0, xmax_range=1, ymin_range=0, ymax_range=1)
        empty = d.add_histogram_series([], parent=self.y)
        self.assertIsNone(d.get_histogram_result(h))
        self.viewport()
        self.assertIsNone(d.get_histogram_result(empty))
        self.assertEqual(d.get_histogram_result(h2)["maximum"], 2)
        self.assertFalse(d.get_histogram_result(h2)["cumulative"])
        for cumulative, density, expected in ((False, False, 2), (True, False, 3), (False, True, 4/3), (True, True, 1)):
            d.configure_item(h, cumulative=cumulative, density=density)
            d.render_dearpygui_frame()
            result = d.get_histogram_result(h)
            self.assertEqual(result["frame"], d.get_plot_snapshot(self.plot)["frame"])
            self.assertIs(result["cumulative"], cumulative)
            self.assertIs(result["density"], density)
            self.assertAlmostEqual(result["maximum"], expected)
            result.clear()
            self.assertTrue(d.get_histogram_result(h))
        d.set_plot_series_visible(h, False)
        d.render_dearpygui_frame()
        self.assertIsNone(d.get_histogram_result(h))
        d.set_plot_series_visible(h, True)
        d.configure_item(h, x=[5], outliers=False, density=True)
        d.render_dearpygui_frame()
        self.assertIsNone(d.get_histogram_result(h))
        for item in (h, h2):
            d.set_value(item, [])
        d.render_dearpygui_frame()
        for item in (h, h2):
            self.assertEqual(d.get_value(item), [])
            self.assertIsNone(d.get_histogram_result(item))
        d.configure_item(h2, x=[.1, .2, .8], y=[.1, .2, .8])
        d.render_dearpygui_frame()
        self.assertEqual(d.get_histogram_result(h2)["maximum"], 2)
        d.hide_item(self.plot)
        d.render_dearpygui_frame()
        self.assertIsNone(d.get_histogram_result(h2))

    def test_t13_colormaps_markers_and_scale(self):
        with self.assertRaises(ValueError):
            d.bind_colormap(self.plot, self.y)
        builtins = d.list_plot_colormaps()
        self.assertGreaterEqual(len(builtins), 2)
        self.assertIsNone(builtins[0]["tag"])
        self.assertEqual(d.get_plot_colormap_info(1), builtins[1])
        colors = [[0, 0, 0], [255, 255, 255]]
        with d.colormap_registry() as cm:
            first = d.add_colormap(colors, False, label="Same", parent=cm)
            second = d.add_colormap(colors, True, label="Same", parent=cm)
        maps = d.list_plot_colormaps()
        self.assertEqual([m["tag"] for m in maps[-2:]], [first, second])
        for info in maps:
            self.assertEqual(d.find_plot_colormap(info["name"]), info["index"])
            self.assertEqual(d.get_plot_colormap_info(info["name"]), info)
        self.assertIsNone(d.find_plot_colormap(builtins[0]["name"].swapcase()))
        self.assertRaises(KeyError, d.get_plot_colormap_info, "Missing")
        self.assertRaises(ValueError, d.get_plot_colormap_info, -1)
        self.assertRaises(ValueError, d.get_plot_colormap_info, len(maps))
        d.bind_colormap(self.plot, second)
        d.delete_item(first)
        self.assertIsNone(d.get_plot_colormap_info(maps[-2]["name"])["tag"])
        d.add_colormap(colors, False, label="Same", parent=cm, tag=first)
        self.assertNotEqual(d.list_plot_colormaps()[-1]["name"], maps[-2]["name"])
        self.assertEqual(d.get_plot_marker_name(d.mvPlotMarker_None), "None")
        self.assertEqual(d.get_plot_marker_name(d.mvPlotMarker_Circle), "Circle")
        self.assertRaises(ValueError, d.get_plot_marker_name, -2)
        self.assertRaises(ValueError, d.get_plot_marker_name, 1000)
        scale = d.add_colormap_scale(label="Scale", colormap=second, no_label=True, parent=self.root)
        self.assertTrue(d.get_item_configuration(scale)["no_label"])
        d.configure_item(scale, no_label=False)
        self.assertFalse(d.get_item_configuration(scale)["no_label"])

    def test_t14_presets(self):
        expected = {"pan_button", "fit_button", "context_menu_button", "box_select_button",
                    "box_select_cancel_button", "pan_mod", "box_select_mod", "horizontal_mod",
                    "vertical_mod", "override_mod", "zoom_mod", "zoom_rate"}
        for fn in (d.add_plot, d.plot):
            self.assertIn(inspect.signature(fn).parameters["zoom_rate"].annotation, (float, "float"))
        for name in ("default", "reverse"):
            preset = d.get_plot_input_preset(name)
            self.assertEqual(set(preset), expected)
            self.assertEqual(preset["zoom_rate"], .1)
            preset.update(box_select_mod=d.mvKey_ModShift, zoom_rate=.25)
            with d.plot(parent=self.root, query_toggle_mod=d.mvKey_ModAlt, **preset) as other:
                d.add_plot_axis(d.mvXAxis)
                d.add_plot_axis(d.mvYAxis)
            config = d.get_item_configuration(other)
            self.assertEqual({key: config[key] for key in expected}, preset)
            preset["box_select_mod"] = d.mvKey_ModAlt
            d.configure_item(other, **preset)
            config = d.get_item_configuration(other)
            self.assertEqual(config["box_select_mod"], d.mvKey_ModAlt)
            self.assertEqual(config["query_toggle_mod"], d.mvKey_ModAlt)
            self.assertEqual(d.get_plot_input_preset(name)["box_select_mod"], 0)
            self.assertEqual(d.get_item_configuration(self.plot)["box_select_mod"], 0)
        for name in ("auto", "dark", "light", "classic"):
            palette = d.get_plot_color_preset(name)
            self.assertEqual(set(palette), {getattr(d, key) for key in dir(d) if key.startswith("mvPlotCol_")})
            for value in palette.values():
                if value is not None:
                    self.assertIsInstance(value, tuple)
                    self.assertEqual(len(value), 4)
                    self.assertTrue(all(type(c) is int and 0 <= c <= 255 for c in value))
            palette.clear()
            self.assertTrue(d.get_plot_color_preset(name))
        self.assertIsNone(d.get_plot_color_preset("auto")[d.mvPlotCol_Line])
        self.assertRaises(ValueError, d.get_plot_color_preset, "other")
        self.assertRaises(ValueError, d.get_plot_input_preset, "other")


if __name__ == "__main__":
    unittest.main(verbosity=2)
