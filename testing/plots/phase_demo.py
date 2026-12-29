"""DPG-PLOT-03. Scroll two views of a signal while refining the newest point.

Run interactively or use --frames 16 to exercise both publication paths,
the independent Y scales, a pattern change and a history reset.
"""
import argparse
import math
import time

import dpgs as dpg


COUNT = 240
RATE = 20
PATTERNS = ("dashed", "dotted", "dash_dot", "dash_dot_dot")


def sample(index, provisional=False):
    if index % 120 == 60:
        return math.nan
    t = index / RATE
    value = 0.62 * math.sin(2.4 * t) + 0.19 * math.cos(5.5 * t)
    if index % 43 == 7:
        value += 0.34
    return value + (0.13 if provisional else 0.0)


def style(kind, phase):
    return dict(kind=kind, width=2, phase=phase, cap="butt",
                antialias=True, protect_peaks=True)


class Signal:
    def __init__(self):
        self.ring = dpg.add_series_buffer(COUNT)
        self.streaming = False
        self.lines = []
        self.end = COUNT - 1
        self.x = [i / RATE for i in range(COUNT)]
        self.y = [sample(i, i == self.end) for i in range(COUNT)]
        self.revision = None

    def switch(self):
        if self.streaming:
            for line in self.lines:
                dpg.unbind_series_buffer(line, keep_data=True)
            self.revision = None
        else:
            dpg.clear_series_buffer(self.ring)
            self.revision = dpg.append_series_data(self.ring, [self.x, self.y])["revision"]
            for line in self.lines:
                dpg.bind_series_buffer(line, self.ring, continue_signal=True)
        self.streaming = not self.streaming

    def reset(self):
        if self.streaming:
            dpg.clear_series_buffer(self.ring)
            self.revision = dpg.append_series_data(self.ring, [self.x, self.y])["revision"]
        else:
            for line in self.lines:
                dpg.set_value(line, [[], []])
                dpg.set_value(line, [self.x, self.y])

    def advance(self):
        # Settle the provisional value and publish its successor in one call.
        # Neither view compensates for the evicted point in line_style.phase.
        self.y[-1] = sample(self.end)
        self.end += 1
        self.x = self.x[1:] + [self.end / RATE]
        self.y = self.y[1:] + [sample(self.end, True)]
        if self.streaming:
            result = dpg.append_series_data(self.ring, [self.x[-2:], self.y[-2:]],
                                            expected_revision=self.revision, replace_tail=1)
            self.revision = result["revision"]
        else:
            for line in self.lines:
                dpg.set_value(line, [self.x, self.y])


def describe(state, snapshot):
    if not snapshot or state["frame"] != snapshot["frame"]:
        return "Waiting for a frame with this series"
    if not state["phase_active"]:
        return f"{state['mode']}   {state['reason'] or 'Phase tracking inactive'}"
    lines = []
    for run in state["runs"]:
        anchor = run["anchor_index"] if run["carried"] else "reset"
        lines.append(f"[{run['start']:3}, {run['stop']:3})    "
                     f"phase {run['effective_phase']:6.3f} px    anchor {anchor!s:>5}    "
                     f"last reset {run['last_reset_reason']} at frame {run['last_reset_frame']}")
    return "\n".join(lines)


def run(frames=0):
    if frames < 0:
        raise ValueError("--frames must be non-negative")
    caps = getattr(dpg, "get_plot_capabilities", lambda: {})()
    required = ("per_run_phase", "replace_tail_xy", "continue_signal",
                "phase_diagnostics", "snapshot_dpi")
    if any(not caps.get(key) for key in required):
        raise RuntimeError("This demo requires a dpgs build with DPG-PLOT-03 support")
    dpg.create_context()
    try:
        dpg.configure_app(manual_callback_management=True)
        dpg.create_viewport(title="dpgs | Phase continuity", width=970, height=800)
        signal = Signal()
        plots, xs, ys, details = [], [], [], []
        zoomed = False
        changed = False

        def switch():
            nonlocal changed
            signal.switch()
            dpg.configure_item(toggle, label="Use arrays" if signal.streaming else "Use ring")
            changed = True

        def zoom():
            nonlocal zoomed
            zoomed = not zoomed
            limit = 1.8 if zoomed else 3.0
            dpg.set_axis_limits(ys[1], -limit, limit)

        def set_style():
            for line in signal.lines:
                dpg.configure_item(line, line_style=style(dpg.get_value(pattern), dpg.get_value(phase)))

        with dpg.window(label="Phase continuity") as root:
            dpg.add_text("One signal, two Y scales. Each update corrects the last point and appends a new one.")
            with dpg.group(horizontal=True):
                toggle = dpg.add_button(label="Use ring", width=104, callback=switch)
                dpg.add_button(label="Reset history", callback=signal.reset)
                dpg.add_button(label="Zoom lower Y", callback=zoom)
                pause = dpg.add_checkbox(label="Pause", default_value=False)
                pattern = dpg.add_combo(list(PATTERNS), default_value=PATTERNS[0],
                                        width=140, callback=set_style)
                phase = dpg.add_slider_float(label="User phase", min_value=0, max_value=22,
                                             width=160, callback=set_style)
            header = dpg.add_text("")
            for limit in (1.3, 3.0):
                with dpg.plot(height=218, width=-1, no_title=True) as plot:
                    plots.append(plot)
                    dpg.add_plot_legend()
                    xs.append(dpg.add_plot_axis(dpg.mvXAxis, label="Time (s)", no_initial_fit=True))
                    ys.append(dpg.add_plot_axis(dpg.mvYAxis, label="Amplitude", no_initial_fit=True))
                    dpg.set_axis_limits(ys[-1], -limit, limit)
                    signal.lines.append(dpg.add_line_series(
                        signal.x, signal.y, parent=ys[-1], label="Signal", phase_mode="per_run",
                        line_style=style(PATTERNS[0], 0)))
                details.append(dpg.add_text(""))
        dpg.setup_dearpygui()
        dpg.show_viewport()
        dpg.set_primary_window(root, True)
        deadline = time.monotonic() + 1 / RATE
        rendered = 0
        seen = set()
        while dpg.is_dearpygui_running() and (not frames or rendered < frames):
            changed = False
            dpg.run_callbacks(dpg.get_callback_queue())
            if frames:
                # The finite run exercises the same controls as the interactive demo.
                if rendered in (2, 5, 9):
                    switch()
                elif rendered == 7:
                    zoom()
                elif rendered == 11:
                    dpg.set_value(pattern, PATTERNS[2])
                    set_style()
                elif rendered == 13:
                    signal.reset()
            now = time.monotonic()
            if not changed and not dpg.get_value(pause) and (frames or now >= deadline):
                signal.advance()
                deadline = now + 1 / RATE
            for x_axis in xs:
                dpg.set_axis_limits(x_axis, signal.x[0], signal.x[-1] + 1 / RATE)
            dpg.render_dearpygui_frame()
            rendered += 1
            states = [dpg.get_line_style_status(line, include_phase=True) for line in signal.lines]
            snapshots = [dpg.get_plot_snapshot(plot) for plot in plots]
            for detail, state, snap in zip(details, states, snapshots):
                # Reserve three rows so a gap leaving the view does not move the lower plot.
                dpg.set_value(detail, describe(state, snap).ljust(1) + "\n " * (3 - len(state["runs"])))
            source = "Ring" if signal.streaming else "Arrays"
            rev = f"revision {signal.revision}" if signal.streaming else "set_value"
            dpi = snapshots[0]["dpi_scale"] if snapshots[0] else 0
            dpg.set_value(header, f"{source}    {rev}    {states[0]['phase_mode']}    "
                                  f"{states[0]['mode']}    DPI x{dpi:g}    frame {states[0]['frame']}")
            if frames and rendered >= 2:
                for state, snap in zip(states, snapshots):
                    if not (snap and state["phase_active"] and state["runs"] and
                            state["frame"] == snap["frame"] and state["revision"] == signal.revision):
                        raise RuntimeError(f"Unexpected phase status in frame {rendered}: {state}")
                seen.add(source)
        if frames and (rendered != frames or (frames >= 3 and len(seen) != 2)):
            raise RuntimeError("The requested publication demo did not complete")
        if frames:
            print(f"Rendered {rendered} frames with two scales and {sorted(seen)}")
    finally:
        dpg.destroy_context()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=0, help="Run N scripted frames, 0 for interactive")
    run(parser.parse_args().frames)
