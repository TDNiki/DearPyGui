"""T01–T04, checked against the installed package in a real viewport."""
import array
import math
import random
import unittest

import dearpygui.dearpygui as d


class FrameTests(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        d.create_viewport(width=1080, height=800, vsync=False, title="DPG-PLOT-02")
        self.root = d.add_window(label="Frames", width=1040, height=750, pos=(0, 0))

    def panel(self, parent=None, *, label="Plot", width=470, height=260, **kwargs):
        p = d.add_plot(label=label, width=width, height=height, parent=parent or self.root, **kwargs)
        x = d.add_plot_axis(d.mvXAxis, parent=p)
        y = d.add_plot_axis(d.mvYAxis, parent=p)
        return p, x, y

    def start(self):
        d.setup_dearpygui()
        d.show_viewport()
        self.frames()

    def frames(self, count=3):
        for _ in range(count):
            d.render_dearpygui_frame()

    def test_t01_frame_copy_hide_recreate(self):
        p, x, y = self.panel(tag="panel")
        self.assertIsNone(d.get_plot_snapshot(p))
        self.assertIsNone(d.plot_to_pixels(p, 0, 1))
        self.assertIsNone(d.get_plot_selection(p))
        with self.assertRaises(RuntimeError):
            d.pixels_to_plot(p, 0, 0, frame=0)
        self.start()
        snap = d.get_plot_snapshot(p)
        uid = snap["plot"]
        self.assertIsInstance(uid, int)
        self.assertEqual((snap["x_axis"], snap["y_axis"]), (x, y))
        self.assertEqual(snap["frame"], d.get_frame_count())
        self.assertEqual(d.get_plot_mouse_pos(plot=p), snap["mouse_data"])
        self.assertIsInstance(d.get_plot_mouse_pos(), (tuple, list))
        with self.assertRaises(ValueError):
            d.get_plot_mouse_pos(x_axis=x)
        if not snap["hovered"]:
            self.assertIsNone(snap["mouse_px"])
            self.assertIsNone(snap["mouse_data"])
        snap["rect"] = None
        self.assertIsNotNone(d.get_plot_snapshot(p)["rect"])
        self.frames(1)
        with self.assertRaises(RuntimeError):
            d.pixels_to_plot(p, 0, 0, frame=snap["frame"])
        d.hide_item(self.root)
        self.frames()
        self.assertIsNone(d.get_plot_snapshot(p))
        d.delete_item(p)
        with self.assertRaises(KeyError):
            d.plot_to_pixels(uid, 0, 0, frame=-1)
        self.panel(tag="panel")
        self.assertIsNone(d.get_plot_snapshot(p))
        d.show_item(self.root)
        self.frames()
        self.assertNotEqual(d.get_plot_snapshot(p)["plot"], uid)

    def test_t02_precision_and_scale(self):
        p, x, y = self.panel(width=900)
        base = 1700000000.0
        data = [base + .125, base + .25]
        columns = [data, array.array("d", data), memoryview(array.array("d", [data[0], 0, data[1]]))[::2]]
        try:
            import numpy as np
            columns.extend([np.asarray(data), np.array([data[0], 0, data[1]])[::2]])
        except ImportError:
            pass
        for seq in columns:
            s = d.add_line_series(seq, [0, 1], parent=y)
            self.assertEqual(d.get_value(s)[0], data)
        d.set_axis_limits(x, base, base+1)
        d.set_axis_limits_constraints(x, base, base+1)
        d.set_axis_zoom_constraints(x, .125, 1.0)
        d.set_axis_ticks(x, [("A", data[0]), ["B", data[1]]])
        d.set_axis_limits(y, 0, 1)
        self.start()
        for inv in [False, True]:
            d.configure_item(x, invert=inv)
            self.frames()
            self.assertEqual(d.get_axis_limits(x), [base, base+1])
            l, t, r, b = d.get_plot_snapshot(p)["rect"]
            for value in data:
                f = value - base
                u, v = d.plot_to_pixels(p, value, .5)
                self.assertAlmostEqual(u, l+(1-f if inv else f)*(r-l))
                self.assertAlmostEqual(v, (t+b)/2)
        d.reset_axis_ticks(x)
        d.reset_axis_limits_constraints(x)
        d.reset_axis_zoom_constraints(x)
        rng = random.Random(42)
        for scale in [d.mvPlotScale_Linear, d.mvPlotScale_Log10, d.mvPlotScale_SymLog, d.mvPlotScale_Time]:
            for invert in [True, False]:
                d.configure_item(x, scale=scale, invert=invert)
                d.configure_item(y, scale=scale if scale!=d.mvPlotScale_Time else 0, invert=invert)
                lo = -50 if scale == d.mvPlotScale_SymLog else 1
                d.set_axis_limits(x, lo, 100)
                d.set_axis_limits(y, lo, 100)
                self.frames()
                snap=d.get_plot_snapshot(p)
                l,t,r,b=snap["rect"]
                for i in range(1000):
                    u,v=rng.uniform(l,r),rng.uniform(t,b)
                    a,c=d.pixels_to_plot(p,u,v,frame=snap["frame"])
                    uu,vv=d.plot_to_pixels(p,a,c)
                    self.assertLessEqual(max(abs(u-uu), abs(v-vv)),.5)
                self.assertIsNone(d.pixels_to_plot(p,l-1,t,clip=True))
                self.assertIsNotNone(d.pixels_to_plot(p,l,t,clip=True))
                for bad in [math.inf, math.nan] + ([0] if scale==d.mvPlotScale_Log10 else []):
                    with self.assertRaises(ValueError):
                        d.plot_to_pixels(p,bad,0,clip=True)
        with self.assertRaises(ValueError):
            d.configure_item(y, scale=d.mvPlotScale_Time, show=False)
        self.assertTrue(d.get_item_configuration(y)["show"])

    def test_t02_binding(self):
        p,x,y=self.panel()
        y2=d.add_plot_axis(d.mvYAxis,parent=p)
        x2=d.add_plot_axis(d.mvXAxis2,parent=p,tag="second")
        a=d.add_line_series([0,1],[0,1],parent=y)
        b=d.add_line_series([0,1],[0,1],parent=y2)
        self.assertEqual(d.get_series_axes(b),(x,y2))
        d.set_series_axes(a,x_axis=x2,y_axis=y2)
        self.assertEqual(d.get_series_axes(a),(d.get_alias_id(x2),y2))
        self.assertEqual(d.get_item_parent(a),y)
        with self.assertRaises(ValueError):
            d.set_series_axes(a,x_axis=y)
        self.start()
        self.assertIsNotNone(d.get_plot_snapshot(p,x_axis=x2,y_axis=y2))
        d.hide_item(x2)
        self.frames()
        self.assertIsNone(d.get_plot_snapshot(p,x_axis=x2))
        self.assertFalse(d.get_plot_series_state(a)["drawn"])
        d.show_item(x2)
        self.frames()
        self.assertTrue(d.get_plot_series_state(a)["drawn"])
        d.delete_item(x2)
        d.add_plot_axis(d.mvXAxis2,parent=p,tag="second")
        self.assertEqual(d.get_series_axes(a),(x,y2))
        self.assertEqual(d.get_series_axes(b),(x,y2))

    def test_t03_links(self):
        p,a,y=self.panel()
        q,b,z=self.panel()
        d.set_axis_limits(a,0,10)
        d.set_axis_limits(b,0,100)
        with self.assertRaises(ValueError):
            d.link_plot_axes([a,b])
        self.start()
        d.set_axis_limits_auto(a)
        d.set_axis_limits_auto(b)
        g=d.link_plot_axes([a,b],bounds="min")
        self.assertEqual(d.get_plot_axis_link(b)["limits"],(0,None))
        d.set_linked_limits(g,1,7)
        d.set_linked_limits(g,2,20)
        self.frames()
        self.assertEqual(d.get_axis_limits(a),[2,10])
        self.assertEqual(d.get_axis_limits(b),[2,100])
        with self.assertRaises(ValueError):
            d.set_linked_limits(g,12,20)
        with self.assertRaises(ValueError):
            d.configure_item(a,show=False,lock_min=True)
        with self.assertRaises(ValueError):
            d.set_axis_limits(b,0,1)
        self.assertTrue(d.get_item_configuration(a)["show"])
        self.assertEqual(d.get_plot_axis_link(b)["revision"],2)
        d.unlink_plot_axes(g,axis=b)
        self.assertIsNone(d.get_plot_axis_link(a))
        g=d.link_plot_axes([b,a],bounds="max",initial=(1,20))
        d.set_linked_limits(g,5,50)
        self.frames()
        self.assertEqual(d.get_axis_limits(a),[2,50])
        self.assertEqual(d.get_axis_limits(b),[2,50])
        d.delete_item(q)
        self.assertIsNone(d.get_plot_axis_link(a))

    def test_t03_initial(self):
        p,a,y=self.panel()
        q,b,z=self.panel()
        d.hide_item(p)
        g=d.link_plot_axes([a,b])
        self.start()
        self.assertIsNone(d.get_plot_axis_link(b)["limits"])
        with self.assertRaises(RuntimeError):
            d.set_linked_limits(g,0,20)
        d.show_item(p)
        self.frames()
        self.assertEqual(d.get_plot_axis_link(b)["revision"],1)
        d.unlink_plot_axes(g)
        g=d.link_plot_axes([a,b], initial=(1,21))
        self.assertEqual(d.get_plot_axis_link(b)["limits"],(1,21))
        self.frames()
        self.assertEqual(d.get_axis_limits(a),[1,21])
        d.set_axis_limits_constraints(b,0,22)
        with self.assertRaises(ValueError):
            d.set_linked_limits(g,0,30)
        with self.assertRaises(ValueError):
            d.set_axis_transform(a, [(0,0),(1,2)])

        # A Python conversion is allowed to re-enter the API. No native
        # reference to the old link or plot may survive that conversion.
        class ReleaseLink:
            def __float__(self):
                d.unlink_plot_axes(g)
                return 1.0
        with self.assertRaises(KeyError):
            d.set_linked_limits(g,ReleaseLink(),10.)
        class RemovePlot:
            def __float__(self):
                d.delete_item(p)
                return 1.0
        with self.assertRaises(KeyError):
            d.plot_to_pixels(p,RemovePlot(),0.)

    def test_t04_aligned(self):
        with d.aligned_plots(parent=self.root) as group:
            with self.assertRaises(ValueError):
                d.add_aligned_plots()
            with self.assertRaises(ValueError):
                d.add_subplots(1,1)
            p,x,y=self.panel(group,width=320)
            q,a,b=self.panel(group,width=640)
            d.set_axis_ticks(b,[("Long side label",0)])
            d.add_plot_legend(parent=p,outside=True,location=d.mvPlot_Location_East)
            d.add_line_series([0,1],[0,1],label="Outside",parent=y)
        self.start()
        self.frames()
        r1,r2=[d.get_plot_snapshot(i)["rect"] for i in (p,q)]
        for idx in (0,2):
            self.assertLessEqual(abs(r1[idx]-r2[idx]),1,(r1,r2))
        d.configure_item(group,vertical=False)
        self.frames()
        r1,r2=[d.get_plot_snapshot(i)["rect"] for i in (p,q)]
        for idx in (1,3):
            self.assertLessEqual(abs(r1[idx]-r2[idx]),1,(r1,r2))


if __name__=="__main__":
    unittest.main()

