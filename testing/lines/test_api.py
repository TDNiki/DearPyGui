"""Line style API 1 contract. Requires a context but no viewport or GPU."""

import math
import unittest

import dearpygui.dearpygui as d


def style(**changes):
    result = dict(kind="dashed", width=2.5, phase=1.5, cap="round",
                  antialias=None, protect_peaks=True)
    result.update(changes)
    return result


class LineStyleTests(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        plot = d.add_plot(parent=d.add_window())
        d.add_plot_axis(d.mvXAxis, parent=plot)
        self.axis = d.add_plot_axis(d.mvYAxis, parent=plot)

    def add(self, **kwargs):
        return d.add_line_series([0, 1], [1, 0], parent=self.axis, **kwargs)

    def read(self, item):
        return d.get_item_configuration(item)["line_style"]

    def reject_add(self, error, **kwargs):
        before = d.get_item_children(self.axis, 1)
        with self.assertRaises(error):
            self.add(**kwargs)
        self.assertEqual(d.get_item_children(self.axis, 1), before)

    def reject_change(self, error, item, command, *args, **kwargs):
        before = d.get_item_configuration(item), d.get_value(item)
        with self.assertRaises(error):
            command(item, *args, **kwargs)
        self.assertEqual((d.get_item_configuration(item), d.get_value(item)), before)

    def test_version_and_native(self):
        self.assertEqual(d.get_line_style_api_version(), 1)
        item = self.add()
        self.assertIsNone(self.read(item))
        status = d.get_line_style_status(item)
        self.assertIsInstance(status, dict)
        self.assertEqual(status["mode"], "native")
        self.assertIn("reason", status)
        self.assertTrue(callable(d.retry_line_style_renderer))

    def test_float_pair_copy_and_fallback(self):
        item=self.add(line_style=style())
        x,y=[0.,.125,.25],[2.,-3.,5.]
        d.set_value(item,[x,y])
        x[0]=6.
        self.assertEqual(d.get_value(item)[:2],[[0.,.125,.25],y])
        d.set_value(item,(tuple(x),tuple(y)))
        self.assertEqual(d.get_value(item)[:2],[x,y])
        self.reject_change(ValueError,item,d.set_value,[x,y[:-1]])
        self.reject_change(TypeError,item,d.set_value,[x,[1.,2.,"bad"]])
        d.set_value(item,[x,[1.,2,3.]])
        self.assertEqual(d.get_value(item)[:2],[x,[1.,2.,3.]])

    def test_phase(self):
        periods = dict(solid=0, dashed=12, dotted=6, dash_dot=18, dash_dot_dot=22)
        for kind, period in periods.items():
            for phase in (-37.5, 0, period, 77.25):
                with self.subTest(kind=kind, phase=phase):
                    requested = style(kind=kind, phase=phase)
                    expected = style(kind=kind, phase=phase % period if period else 0)
                    item = self.add(line_style=requested)
                    self.assertEqual(self.read(item), expected)
                    self.assertEqual(requested["phase"], phase)
                    d.configure_item(item, line_style=None)
                    d.configure_item(item, line_style=requested)
                    self.assertEqual(self.read(item), expected)

    def test_width_and_options(self):
        item = self.add(no_clip=True)
        for width in [None] + [n / 2 for n in range(2, 25)]:
            for aa in (True, False, None):
                value = style(width=width, antialias=aa, cap="butt", protect_peaks=False)
                d.configure_item(item, line_style=value)
                self.assertEqual(self.read(item), value)
                self.assertIs(self.read(item)["antialias"], aa)
        d.configure_item(item, label="renamed")
        self.assertEqual(self.read(item), value)
        self.assertTrue(d.get_item_configuration(item)["no_clip"])

    def test_copies_and_reset(self):
        shared = style()
        first = self.add(line_style=shared, no_clip=True)
        second = self.add()
        d.configure_item(second, line_style=shared)
        shared.clear()
        self.read(first).clear()
        self.assertEqual(self.read(first), style())
        self.assertEqual(self.read(second), style())
        d.configure_item(first, line_style=None)
        self.assertIsNone(self.read(first))
        self.assertEqual(d.get_line_style_status(first)["mode"], "native")
        self.assertTrue(d.get_item_configuration(first)["no_clip"])
        self.assertEqual(self.read(second), style())

    def test_validation(self):
        item = self.add(line_style=style())
        bad_types = [True, [], "solid", style(kind=1), style(cap=None),
                     style(width=True), style(width="2"), style(phase=False),
                     style(phase=None), style(antialias=1), style(protect_peaks=0),
                     style(protect_peaks=None)]
        bad_values = [style(extra=True), style(kind="DASHED"), style(cap="square")]
        for key in style():
            incomplete = style()
            del incomplete[key]
            bad_values.append(incomplete)
        for number in (math.inf, -math.inf, math.nan):
            bad_values.extend([style(width=number), style(phase=number)])
        bad_values.extend(style(width=w) for w in (0, 0.5, 1.25, 12.5))
        for error, cases in ((TypeError, bad_types), (ValueError, bad_values)):
            for value in cases:
                with self.subTest(value=value):
                    self.reject_add(error, line_style=value)
                    self.reject_change(error, item, d.configure_item, line_style=value,
                                       label="changed", show=False, no_clip=True, y=[2, 3])

    def test_conflicts(self):
        for flag in ("segments", "loop", "skip_nan", "shaded"):
            with self.subTest(flag=flag):
                enabled = {flag: True}
                self.reject_add(ValueError, line_style=style(), **enabled)
                item = self.add(**enabled)
                self.reject_change(ValueError, item, d.configure_item, line_style=style())
                d.configure_item(item, line_style=style(), **{flag: False})
                self.reject_change(ValueError, item, d.configure_item, **enabled)
                d.configure_item(item, line_style=None, **enabled)
                self.assertTrue(d.get_item_configuration(item)[flag])
                self.assertIsNone(self.read(item))

    def test_bad_coordinates(self):
        item = self.add(line_style=style())
        self.reject_change(TypeError, item, d.configure_item, x=[0,"x"], line_style=style(phase=3))
        self.reject_change(TypeError, item, d.set_value, [[0, 1], ["oops", 3]])
        with self.assertRaises(ValueError):
            self.add(tag="incomplete",line_style=style(width=0))
        self.assertFalse(d.does_item_exist("incomplete"))

    def test_data_updates(self):
        with self.assertRaises(ValueError):
            d.add_line_series([0, 1], [1], parent=self.axis, line_style=style())
        item = self.add(line_style=style())
        data = [[0, 1, 2], [4, 5, 6]]
        d.set_value(item, data)
        self.assertEqual(d.get_value(item)[:2], data)
        self.assertEqual(self.read(item), style())
        self.reject_change(ValueError, item, d.set_value, [[0], [1, 2]])
        self.reject_change(ValueError, item, d.configure_item, x=[0], line_style=style(width=4))
        self.reject_change(ValueError, item, d.configure_item, y=[1, 2])
        d.configure_item(item, x=[0, 2], y=[4, 6])
        self.assertEqual(d.get_value(item)[:2], [[0, 2], [4, 6]])
        self.assertEqual(self.read(item), style())


if __name__ == "__main__":
    unittest.main()
