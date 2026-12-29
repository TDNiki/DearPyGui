"""Headless DPG-DND-01 checks against the installed package."""
import inspect
import unittest
import dpgs as d
import dpgs.dpgs as wrapper


def receive(sender, data, user):
    pass


class Config(unittest.TestCase):
    def setUp(self):
        self.assertIs(d.create_context, wrapper.create_context)
        self.assertIn(d.get_file_drop_api_version(), (0, 1))
        with self.assertRaises(RuntimeError):
            d.get_file_drop_status()
        d.create_context()
        self.addCleanup(d.destroy_context)
        self.assertEqual(d.get_file_drop_status()["target_count"], 0)

    def test_t01_status(self):
        status = d.get_file_drop_status()
        self.assertEqual(status, dict(supported=True, backend="win32_ole", state="disabled",
                                      target_count=0, active=False, last_error=None))
        with self.assertRaises(RuntimeError):
            d.set_viewport_file_drop_callback(receive)
        d.create_viewport()
        d.set_viewport_file_drop_callback(receive, accept_directories=True, accepted_extensions=[])
        self.assertEqual(d.get_file_drop_status()["state"], "pending")
        d.set_viewport_file_drop_callback(None)
        self.assertEqual(d.get_file_drop_status(), status)
        self.assertEqual(d.internal_dpg._file_drop("metrics")["ole_starts"], 0)

    def test_t03_creation_and_managers(self):
        fields = {"file_drop_callback", "file_drop_user_data", "file_drag_enter_callback",
                  "file_drag_leave_callback", "file_drag_over_callback", "file_drop_highlight",
                  "file_drop_multiple", "accepted_extensions", "accept_directories"}
        for f in (d.add_window, d.window, d.add_child_window, d.child_window, d.add_input_text,
                  d.add_image, d.add_button, d.add_plot, d.plot):
            for name in fields:
                self.assertEqual(inspect.signature(f).parameters[name].kind, inspect.Parameter.KEYWORD_ONLY)
        with d.texture_registry():
            tex = d.add_static_texture(1, 1, [1., 0., 0., 1.])
        opts = dict(file_drop_callback=receive, accepted_extensions=(".CSV", ".csv", ".tar.gz"))
        with d.window(tag="w", **opts):
            with d.child_window(tag="c", **opts):
                d.add_button(tag="b", **opts)
                d.add_input_text(tag="i", **opts)
                d.add_image(tex, tag="img", **opts)
                with d.plot(tag="plot", **opts):
                    pass
        self.assertEqual(d.get_file_drop_status()["target_count"], 6)
        for tag in ("w", "c", "b", "i", "img", "plot"):
            self.assertIs(d.get_item_configuration(tag)["file_drop_callback"], receive)
            settings = d.get_item_file_drop_configuration(d.get_alias_id(tag))
            self.assertEqual(settings["accepted_extensions"], [".CSV", ".tar.gz"])
            settings["accepted_extensions"].clear()
            d.configure_item(tag, file_drop_highlight=False)
            self.assertEqual(d.get_item_file_drop_configuration(tag)["accepted_extensions"], [".CSV", ".tar.gz"])
            self.assertFalse(d.get_item_file_drop_configuration(tag)["highlight"])
        d.delete_item("w", children_only=True)
        self.assertEqual(d.get_file_drop_status()["target_count"], 1)
        d.delete_item("w")
        self.assertEqual(d.get_file_drop_status()["target_count"], 0)

    def test_t03_atomic(self):
        marker, original = object(), object()
        with d.window():
            d.add_button(tag="b", user_data=original, drop_callback=receive,
                         file_drop_callback=receive, file_drop_user_data=marker)
            d.add_text("unsupported", tag="t")
            with self.assertRaises(ValueError):
                d.add_button(tag="bad", file_drop_callback=receive, accepted_extensions=["csv"])
        self.assertFalse(d.does_alias_exist("bad"))
        for ext in ([""], [".x."], ["..csv"], ["csv"], [".*"], [".c?"], [".c/s"],
                    [".a\\b"], [".\0b"], [".csv "], ["."], []):
            with self.assertRaises(ValueError):
                d.configure_item("b", show=False, accepted_extensions=ext)
        for kwargs in ({"accepted_extensions": ".csv"}, {"accepted_extensions": [10]},
                       {"file_drop_multiple": 0}, {"file_drop_callback": 1}, {"file_drag_enter_callback": {}}):
            with self.assertRaises(TypeError):
                d.configure_item("b", show=False, **kwargs)
        cfg = d.get_item_configuration("b")
        self.assertTrue(cfg["show"])
        self.assertIs(cfg["file_drop_user_data"], marker)
        self.assertIs(cfg["user_data"], original)
        self.assertIs(cfg["drop_callback"], receive)
        with self.assertRaises(ValueError):
            d.set_item_file_drop_callback("t", receive)
        with self.assertRaises(KeyError):
            d.get_item_file_drop_configuration("absent")
        with self.assertRaises(ValueError):
            d.set_item_file_drop_callback("b", None, drag_enter_callback=receive)
        d.configure_item("b", file_drop_callback=None)
        self.assertIsNone(d.get_item_file_drop_configuration("b")["user_data"])
        self.assertIs(d.get_item_configuration("b")["drop_callback"], receive)
        self.assertEqual(d.get_file_drop_status()["target_count"], 0)

    def test_t02_count(self):
        with d.window() as win:
            ids = [d.add_button(file_drop_callback=receive) for _ in range(1000)]
        self.assertEqual(d.get_file_drop_status()["target_count"], 1000)
        for item in ids[::2]:
            d.set_item_file_drop_callback(item, None)
        self.assertEqual(d.get_file_drop_status()["target_count"], 500)
        d.delete_item(win)
        self.assertEqual(d.get_file_drop_status()["state"], "disabled")


if __name__ == "__main__":
    unittest.main(verbosity=2)
