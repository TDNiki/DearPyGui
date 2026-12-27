"""Integration checks with a real DPG viewport. Run in an isolated process."""
import ctypes
import math
import os
from pathlib import Path
import tempfile
import unittest

import dearpygui.dearpygui as d

from test_api import style
from reference import layout


class Renderer(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        self.title=f"DPG renderer test {os.getpid()}"
        d.create_viewport(width=920, height=800, title=self.title, vsync=False)
        with d.window() as root:
            with d.plot(width=820, height=700, no_inputs=True, no_frame=True) as self.plot:
                opts = dict(no_gridlines=True, no_tick_labels=True, no_tick_marks=True,
                            no_label=True, no_initial_fit=True)
                self.x = d.add_plot_axis(d.mvXAxis, **opts)
                self.y = d.add_plot_axis(d.mvYAxis, **opts)
                d.set_axis_limits(self.x, 0, 820)
                d.set_axis_limits(self.y, 0, 700)
                self.item = d.add_line_series([20, 800], [350, 350], parent=self.y,
                    line_style=style(width=2, cap="butt", phase=0, antialias=True, protect_peaks=False))
        with d.theme() as theme:
            with d.theme_component(d.mvAll):
                for key in [d.mvPlotCol_PlotBg, d.mvPlotCol_FrameBg]:
                    d.add_theme_color(key, (0,0,0,255), category=d.mvThemeCat_Plots)
                d.add_theme_style(d.mvPlotStyleVar_PlotPadding,0,0,category=d.mvThemeCat_Plots)
                d.add_theme_style(d.mvPlotStyleVar_PlotBorderSize,0,category=d.mvThemeCat_Plots)
                d.add_theme_color(d.mvPlotCol_Line,(255,255,255,255),category=d.mvThemeCat_Plots)
        d.bind_theme(theme)
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(root, True)
        self.frames(5)

    def frames(self, n=1):
        for _ in range(n):
            d.render_dearpygui_frame()
        return d.get_line_style_metrics()

    def capture(self, name):
        self.frames(2)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(os.environ.get("DPG_CAPTURE", tmp)) / (name+".png")
            path.parent.mkdir(exist_ok=True, parents=True)
            d.output_frame_buffer(str(path))
            self.frames(2)
            w, h, _, image = d.load_image(str(path))
            x, y = map(round, d.get_item_rect_min(self.plot))
            return lambda u, v: image[4*((y+700-1-v)*w+x+u)]

    def test_buffer_reuse_on_zoom_and_scroll(self):
        def update(k):
            d.set_value(self.item, [[float(j+k+50) for j in range(400)],
                                   [350.+25.*math.sin(.05*(j+k)) for j in range(400)]])
            d.set_axis_limits(self.x, k/2, 820.-k)
            return self.frames()
        update(0)
        first=self.frames()
        for k in range(1,11):
            last=update(k)
        self.assertEqual(last["buffer_creates"],first["buffer_creates"])
        for key in ("uploads","buffer_reuses"):
            self.assertGreaterEqual(last[key]-first[key],10)
        self.assertGreater(last["uploaded_bytes"],first["uploaded_bytes"])
        self.assertEqual(d.get_line_style_status(self.item)["mode"],"styled")

    @unittest.skipUnless(os.name=="nt","Win32 timer")
    def test_move_timer_diagnostics(self):
        # Exercise only this process's DPG window. No input or physical dragging.
        user=ctypes.windll.user32
        user.FindWindowW.argtypes=[ctypes.c_wchar_p,ctypes.c_wchar_p]
        user.FindWindowW.restype=ctypes.c_void_p
        hwnd=ctypes.c_void_p(user.FindWindowW(None,self.title))
        self.assertTrue(hwnd.value)
        pid=ctypes.c_ulong()
        user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        self.assertEqual(pid.value,os.getpid())
        first=self.frames()
        for msg,param in [(0x0231,0),(0x0113,1),(0x0113,1),(0x0232,0)]:
            self.assertTrue(user.PostMessageW(hwnd,msg,param,0))
        last=self.frames()
        loops,timers,draws=[last[k]-first[k] for k in ("move_loops","timer_frames","draws")]
        print(f"One Python frame: move loops={loops}, timer frames={timers}, draws={draws}")
        self.assertEqual(loops,1)
        self.assertGreaterEqual(timers,2)
        self.assertEqual(draws,timers+1)

    def test_horizontal(self):
        for name, period, dash, dots in [("dashed",12,8,[]),("dotted",6,0,[0]),
                                         ("dash_dot",18,10,[14]),("dash_dot_dot",22,10,[14,18])]:
            d.configure_item(self.item, line_style=style(kind=name, width=2, cap="butt", phase=0))
            read = self.capture(name)
            for i in range(20):
                for j in range(period):
                    on = j < dash or any(abs(j+.5-dot) < 1 for dot in dots)
                    if name=="dotted" and j==period-1:
                        on=True
                    u = 20+i*period+j
                    self.assertEqual(read(u,350) >= .5, on, (name,u,read(u,350)))
                self.assertEqual(sum(read(20+i*period,v)>=.5 for v in range(345,355)), 2)

    def test_vertical_and_diagonal(self):
        for name, period in (("dashed",12),("dotted",6),("dash_dot",18),("dash_dot_dot",22)):
            for angle in (45,90):
                t = math.radians(angle)
                dx,dy = math.cos(t),math.sin(t)
                points = [(80,80),(80+dx*period*21,80+dy*period*21)]
                d.set_value(self.item,[list(c) for c in zip(*points)])
                d.configure_item(self.item, line_style=style(kind=name,width=2,phase=0,cap="butt"))
                read=self.capture(f"{name}-{angle}")
                run, = layout(points,name)
                # Along the centre line the pixel centres are spaced 1 or sqrt(2).
                step = 1/dy
                def sample(k):
                    return read(80+(k if angle==45 else 0),80+k)
                edges = [k*step for k in range(1,math.floor(20*period/step)+1)
                         if (sample(k-1)>=.5)!=(sample(k)>=.5)]
                for dash in run.dashes[:20]:
                    for p in (dash[0],dash[-1]):
                        dist = math.dist(p,points[0])
                        if dist>0:
                            self.assertLessEqual(min(abs(e-dist) for e in edges),1,(name,angle,dist))
                for dot in run.dots[:20]:
                    dist=math.dist(dot,points[0])
                    k=math.floor(dist/step)
                    self.assertGreaterEqual(sample(k),.5,(name,angle,dist))

    def test_phase_while_scrolling_float_limits(self):
        # A 50 ms translation of a 4.999 s window shifts the image by 8.20 px.
        # Ticks 202 -> 203 and 204 -> 205 change the float-rounded axis span.
        # Use sparse collinear points so the first retained point is unambiguous.
        for tick in range(202, 208):
            start = tick * 50
            xs = [(start + i * 50) / 1000 for i in range(100)]
            d.set_value(self.item, [xs, [350] * len(xs)])
            d.set_axis_limits(self.x, xs[0], (start + 4999) / 1000)
            read = self.capture(f"scroll-phase-{tick}")
            self.assertEqual(d.get_line_style_status(self.item)["mode"], "styled")
            shift = round((tick - 202) * 50 * 820 / 4999)
            # Inspect the same dashes and gaps, away from antialiased edges.
            for u in range(60, 780, 12):
                for offset, lit in ((3, True), (9, False)):
                    pixel = u + offset - shift
                    self.assertEqual(read(pixel, 350) >= .5, lit, (tick, pixel))

    def test_scrolling_and_zoom(self):
        d.set_value(self.item,[[20,30,50,100],[350]*4])
        first=self.capture("before")
        d.set_value(self.item,[[30,50,100,150],[350]*4])
        second=self.capture("after")
        for u in range(31,99):
            self.assertAlmostEqual(first(u,350),second(u,350),delta=.02)
        d.set_axis_limits(self.x,0,205)
        zoom=self.capture("zoom")
        for i in range(20):
            self.assertGreater(zoom(120+12*i+7,350),.5)
            self.assertLess(zoom(120+12*i+8,350),.5)
        d.set_viewport_width(910)
        self.frames(4)
        self.assertGreater(self.capture("resize")(127,350),.5)

    def test_transparent(self):
        with d.theme() as theme:
            with d.theme_component(d.mvLineSeries):
                d.add_theme_color(d.mvPlotCol_Line,(255,255,255,128),category=d.mvThemeCat_Plots)
        d.bind_item_theme(self.item,theme)
        d.configure_item(self.item,line_style=style(kind="dotted",width=12,phase=0))
        read=self.capture("transparency")
        for x in range(24,790):
            self.assertAlmostEqual(read(x,350),.5,delta=.025)

    def test_corner(self):
        d.set_value(self.item, [[20,273,273],[50,50,597]])
        for dx in [0,37]:
            d.set_axis_limits(self.x, dx, 820+dx)
            read = self.capture(f"corner-{dx}")
            self.assertGreater(read(272-dx,56), .5)
            self.assertLess(read(272-dx,57), .5)
            self.assertGreater(read(272-dx,61), .5)

    def test_peak(self):
        for dy in [8,-8]:
            for plateau in [False, True]:
                xs = [100,106,107,112] if plateau else [100,106,112]
                ys = [350]+[350+dy]*(len(xs)-2)+[350]
                d.set_value(self.item, [xs,ys])
                for enabled in [False, True]:
                    d.configure_item(self.item,line_style=style(width=2,phase=0,cap="butt",protect_peaks=enabled))
                    read = self.capture(f"peak-{dy}-{plateau}-{enabled}")
                    for x in xs[1:-1]:
                        self.assertEqual(read(x,350+dy)>=.5,enabled)
                    self.assertEqual(d.get_value(self.item)[:2],[xs,ys])

    def test_cache(self):
        start = self.frames()
        for kind in ("dashed","dotted","dash_dot","dash_dot_dot"):
            for phase in (0,1,2):
                d.configure_item(self.item,line_style=style(kind=kind,phase=phase))
                end = self.frames()
                self.assertEqual(start["uploads"], end["uploads"])
                self.assertEqual(end["draws"]-start["draws"],1)
                start=end
        d.hide_item(self.item)
        self.frames()
        d.show_item(self.item)
        self.frames()
        self.assertEqual(d.get_line_style_status(self.item)["mode"],"styled")
        d.delete_item(self.item)
        self.assertEqual(self.frames()["cache_bytes"],0)

    def test_gaps(self):
        for gap in (float("nan"),float("inf"),-float("inf")):
            for x,y in [(gap,350),(200,gap)]:
                d.set_value(self.item,[[20,100,100,100,x,320,480],[350,350,420,420,y,350,350]])
                read = self.capture(f"break-{x}-{y}")
                self.assertFalse(any(read(u,v)>.5 for u in range(120,300,4) for v in range(345,425)))
                self.assertGreater(read(320,350),.5)
                self.assertGreater(read(99,355),.5)
        d.set_value(self.item,[[120],[350]])
        self.assertGreater(self.capture("single")(120,350),.5)
        d.set_value(self.item,[[],[]])
        self.assertLess(self.capture("empty")(120,350),.5)

    def test_fallback(self):
        old = d.get_item_configuration(self.item)["line_style"]
        try:
            for reason in ("shader_error","buffer_error","unsupported_backend","device_lost"):
                os.environ["DPG_LINES_FAULT"]=reason
                d.retry_line_style_renderer()
                self.frames()
                self.assertEqual(d.get_line_style_status(self.item),dict(mode="fallback",reason=reason))
                self.assertGreater(self.capture(reason)(29,350),.4)
                del os.environ["DPG_LINES_FAULT"]
                d.retry_line_style_renderer()
                self.frames()
                self.assertEqual(d.get_line_style_status(self.item),dict(mode="styled",reason=""))
                self.assertEqual(d.get_item_configuration(self.item)["line_style"],old)
        finally:
            os.environ.pop("DPG_LINES_FAULT",None)


if __name__=="__main__":
    unittest.main(verbosity=2)
