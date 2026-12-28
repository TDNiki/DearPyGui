"""Two linked plots with a static reference and a bounded synthetic signal."""
import argparse
import math
import time

import dearpygui.dearpygui as dpg


def run(frames=0):
    if not hasattr(dpg, "add_series_buffer"):
        raise RuntimeError("Install the Dear PyGui plots preview first")
    dpg.create_context()
    try:
        dpg.create_viewport(title="Linked plots | Dear PyGui", width=880, height=700)
        step = 0.01
        ring = dpg.add_series_buffer(1200, channels=3, x_start=0., x_step=step)
        with dpg.window(label="Signals") as root:
            follow = dpg.add_checkbox(label="Follow the last 8 seconds", default_value=True)
            status = dpg.add_text("Move over the top plot to read its right axis")
            with dpg.aligned_plots():
                with dpg.plot(label="Signal and envelope", height=270) as top:
                    dpg.add_plot_legend()
                    x1 = dpg.add_plot_axis(dpg.mvXAxis)
                    y1 = dpg.add_plot_axis(dpg.mvYAxis, label="Amplitude")
                    y2 = dpg.add_plot_axis(dpg.mvYAxis2, label="Envelope (%)", opposite=True)
                    dpg.set_axis_limits(y1, -1.15, 1.15)
                    dpg.set_axis_limits(y2, 0., 120.)
                    wave = dpg.add_line_series([], [], label="Signal", parent=y1)
                    style = dict(kind="dashed", width=2, phase=0, cap="butt",
                                 antialias=None, protect_peaks=True)
                    envelope = dpg.add_line_series([], [], label="Envelope", parent=y1,
                                                   line_style=style)
                    dpg.set_series_axes(envelope, x_axis=x1, y_axis=y2)
                with dpg.plot(label="Static reference", height=270):
                    x2 = dpg.add_plot_axis(dpg.mvXAxis, label="Time (s)")
                    y3 = dpg.add_plot_axis(dpg.mvYAxis)
                    dpg.set_axis_limits(y3, -1.15, 1.15)
                    dpg.add_uniform_line_series([math.sin(i * step * 5) for i in range(60001)],
                                                x_step=step, parent=y3)
        # One write updates both consumers. The implicit grid supplies X.
        dpg.bind_series_buffer(wave, ring, channels=(0, 1))
        dpg.bind_series_buffer(envelope, ring, channels=(0, 2))
        link = dpg.link_plot_axes([x1, x2], initial=(0., 8.))
        dpg.setup_dearpygui()
        dpg.show_viewport()
        dpg.set_primary_window(root, True)
        started = time.monotonic()
        index = rendered = 0
        while dpg.is_dearpygui_running() and (not frames or rendered < frames):
            # The reference covers ten minutes. Restart the grid at its end.
            end = 800 + int((time.monotonic() - started) / step)
            if end > 60000:
                dpg.clear_series_buffer(ring)
                started, index, end = time.monotonic(), 0, 800
            if end > index:
                t = [i * step for i in range(index, end)]
                gain = [.6 + .35 * math.cos(.8 * v) for v in t]
                dpg.append_series_data(ring, [[a * math.sin(v * 5) for a, v in zip(gain, t)],
                                               [100 * a for a in gain]])
                index = end
            if dpg.get_value(follow):
                dpg.set_linked_limits(link, index * step - 8, index * step)
            dpg.render_dearpygui_frame()
            rendered += 1
            state = dpg.get_plot_snapshot(top, x_axis=x1, y_axis=y2)
            text = "Uncheck Follow to zoom or pan either plot"
            if state and state["mouse_px"] is not None:
                x, y = dpg.pixels_to_plot(top, *state["mouse_px"], x_axis=x1, y_axis=y2,
                                          frame=state["frame"])
                text = f"Time {x:.3f} s    Right axis {y:.2f} %"
            dpg.set_value(status, text)
        if frames and rendered != frames:
            raise RuntimeError("Viewport closed before completing the requested frames")
    finally:
        dpg.destroy_context()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=0, help="Stop after N frames (0 runs interactively)")
    run(parser.parse_args().frames)
