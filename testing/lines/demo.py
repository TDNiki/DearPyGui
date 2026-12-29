"""Run with a Dear PyGui build that provides line style API 1."""

import math

try:
    import dpgs as d
except ModuleNotFoundError as exc:
    if exc.name != "dpgs":
        raise
    # The rollback check also runs this example against the archived wheel.
    import dearpygui.dearpygui as d


KINDS = ["solid", "dashed", "dotted", "dash_dot", "dash_dot_dot"]


def style(kind):
    if kind == "native":
        return None
    return dict(kind=kind, width=2.5, phase=0.0, cap="butt",
                antialias=None, protect_peaks=True)


def build():
    lines = {}

    def select_series(sender, name):
        current = d.get_item_configuration(lines[name])["line_style"]
        d.set_value(kind_box, current["kind"] if current else "native")

    def select_kind(sender, kind):
        d.configure_item(lines[d.get_value(series_box)], line_style=style(kind))

    with d.window(label="Line styles") as window:
        with d.group(horizontal=True):
            names = [f"Signal {i + 1}" for i in range(len(KINDS))]
            series_box = d.add_combo(names, default_value=names[0], width=130,
                                     label="Series", callback=select_series)
            kind_box = d.add_combo(KINDS + ["native"], default_value=KINDS[0],
                                   width=160, label="Style", callback=select_kind)
            d.add_button(label="Retry renderer", callback=lambda: d.retry_line_style_renderer())
        status = d.add_text("")
        d.add_text("Click a legend entry to hide or show a signal. Scroll to zoom.")
        with d.plot(width=-1, height=-1):
            d.add_plot_legend(outside=True)
            d.add_plot_axis(d.mvXAxis, label="Time (s)")
            axis = d.add_plot_axis(d.mvYAxis, label="Amplitude + offset")
            d.set_axis_limits(axis, -1.0, 9.7)
            x = [i / 40 for i in range(401)]
            for i, (name, kind) in enumerate(zip(names, KINDS)):
                y = [8 - 2 * i + 0.6 * math.sin(3 * t + i) for t in x]
                y[200] += 0.7
                lines[name] = d.add_line_series(x, y, parent=axis, label=name,
                                                line_style=style(kind))

    def update_status():
        name = d.get_value(series_box)
        state = d.get_line_style_status(lines[name])
        message = f"{name}   |   {state['mode']}   {state['reason'] or ''}"
        if message != d.get_value(status):
            d.set_value(status, message)

    return window, update_status


def main():
    if getattr(d, "get_line_style_api_version", lambda: None)() != 1:
        raise RuntimeError("This example requires Dear PyGui line style API 1")
    d.create_context()
    try:
        d.create_viewport(title="Line styles", width=980, height=620)
        window, update_status = build()
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(window, True)
        while d.is_dearpygui_running():
            d.render_dearpygui_frame()
            update_status()
    finally:
        d.destroy_context()


if __name__ == "__main__":
    main()
