"""Exercise context, device, series and cache destruction in one process."""
import argparse
import json
import dearpygui.dearpygui as d

parser = argparse.ArgumentParser()
parser.add_argument("--cycles", type=int, default=100)
args = parser.parse_args()
for i in range(args.cycles):
    d.create_context()
    try:
        d.create_viewport(title="DPG lifecycle", width=480, height=320, vsync=False)
        with d.window() as root:
            with d.plot(width=-1, height=-1):
                d.add_plot_axis(d.mvXAxis)
                parent = d.add_plot_axis(d.mvYAxis)
                item = d.add_line_series([0,1,2],[0,2,1],parent=parent,
                    line_style=dict(kind="dashed",width=2,phase=i,cap="round",
                                    antialias=True,protect_peaks=True))
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(root, True)
        for _ in range(4):
            d.render_dearpygui_frame()
        assert d.get_line_style_status(item)["mode"] == "styled"
        assert d.get_line_style_metrics()["cache_bytes"] > 0
        d.delete_item(item)
        d.render_dearpygui_frame()
        assert d.get_line_style_metrics()["cache_bytes"] == 0
    finally:
        d.destroy_context()
    if (i+1) % 10 == 0:
        print(json.dumps({"cycles": i+1, "cache_after_delete": 0}), flush=True)
