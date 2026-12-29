"""DPG-PLOT-03 T01/T02. No viewport required."""
import inspect
import unittest

import dpgs as api
import dpgs.dpgs as d

STYLE = dict(kind="dashed", width=2, phase=1, cap="butt", antialias=False, protect_peaks=False)


class PhaseAPI(unittest.TestCase):
    def test_features_t01(self):
        expected = dict(per_run_phase=True, continue_signal=True, replace_tail_xy=True,
                        phase_diagnostics=True, snapshot_dpi=True)
        for func in (api.get_plot_capabilities, d.get_plot_capabilities):
            flags = func()
            self.assertEqual(flags, expected)
            self.assertTrue(all(v is True for v in flags.values()))
            flags.clear()
            self.assertEqual(func(), expected)
        self.assertEqual((d.get_plot_api_version(), d.get_line_style_api_version()), (0, 1))
        d.create_context()
        d.destroy_context()
        self.assertEqual(d.get_plot_capabilities(), expected)
        for f, name, default in ((d.add_line_series, "phase_mode", "legacy"),
                                 (d.add_uniform_line_series, "phase_mode", "legacy"),
                                 (d.append_series_data, "replace_tail", 0),
                                 (d.bind_series_buffer, "continue_signal", False),
                                 (d.get_line_style_status, "include_phase", False)):
            param = inspect.signature(f).parameters[name]
            self.assertEqual(param.kind, inspect.Parameter.KEYWORD_ONLY)
            self.assertEqual(param.default, default)
            self.assertIs(type(param.default), type(default))

    def test_mode_t02(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        p = d.add_plot(parent=d.add_window())
        d.add_plot_axis(d.mvXAxis, parent=p)
        y = d.add_plot_axis(d.mvYAxis, parent=p)
        for create, args in ((d.add_line_series, ([1, 2], [3, 4])),
                             (d.add_uniform_line_series, ([3, 4],))):
            line = create(*args, parent=y)
            self.assertEqual(d.get_item_configuration(line)["phase_mode"], "legacy")
            self.assertEqual(set(d.get_line_style_status(line)), {"mode", "reason"})
            d.configure_item(line, phase_mode="per_run")
            d.configure_item(line, line_style=STYLE)
            info = d.get_line_style_status(line, include_phase=True)
            self.assertEqual((info["frame"], info["phase_mode"], info["runs"]), (None, "per_run", []))
            old = d.get_item_configuration(line), d.get_value(line)
            for value, error in ((1, TypeError), (None, TypeError), ("auto", ValueError), ("", ValueError)):
                with self.assertRaises(error):
                    d.configure_item(line, phase_mode=value, line_style=dict(STYLE, phase=5))
                with self.assertRaises(error):
                    create(*args, parent=y, phase_mode=value)
            with self.assertRaises(ValueError):
                d.configure_item(line, phase_mode="legacy", line_style=dict(STYLE, width=100))
            self.assertEqual((d.get_item_configuration(line), d.get_value(line)), old)
            for f in (d.get_line_style_status, d.internal_dpg.get_line_style_status):
                with self.assertRaises(TypeError):
                    f(line, True)
                with self.assertRaises(TypeError):
                    f(line, include_phase=1)
                with self.assertRaises(TypeError):
                    f(line, bogus=True)
            d.configure_item(line, phase_mode="legacy", line_style=None)
            self.assertEqual(d.get_line_style_status(line)["mode"], "native")


if __name__ == "__main__":
    unittest.main()
