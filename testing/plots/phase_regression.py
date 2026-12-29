"""DPG-PLOT-03 §1.1 at 96 DPI. Run once with rc3 and once with the candidate."""
import ctypes
import json
import dpgs
from test_stream_renderer import StreamRenderer, STYLE, d


def compare():
    if ctypes.windll.user32.GetDpiForSystem() != 96:
        raise RuntimeError("Run the original 64 px/X reproduction at 96 DPI")
    scene = StreamRenderer()
    out = dict(version=dpgs.__version__, module=d.__file__, modes={})
    try:
        scene.setUp()
        modes = ["legacy"]
        if getattr(d, "get_plot_capabilities", lambda: {})().get("per_run_phase"):
            modes.append("per_run")
        for mode in modes:
            rows = out["modes"][mode] = {}
            kwargs = {} if mode == "legacy" else dict(phase_mode=mode)
            for kind, period in (("dashed", 12), ("dotted", 6), ("dash_dot", 18), ("dash_dot_dot", 22)):
                rows[kind] = {}
                for name, tail in (("exact", [1, 2, 4, 5]), ("revised", [1, 2, 5])):
                    d.set_axis_limits(scene.x, -.3125, 5.3125)
                    item = d.add_line_series([0, 1, 2, 4], [70]*4, parent=scene.y,
                                             line_style=dict(STYLE, kind=kind), **kwargs)
                    a = scene.capture()
                    d.set_value(item, [tail, [70]*len(tail)])
                    d.set_axis_limits(scene.x, -.1875, 5.4375)
                    b = scene.capture()
                    if d.get_line_style_status(item)["mode"] != "styled":
                        raise RuntimeError("Unexpected fallback")
                    r = period // 2
                    area = range(84+r+2, 148-r-2)
                    scores = {s: sum(((u, 70) in a) != ((u-8+s, 70) in b) for u in area)
                              for s in range(-r, r+1)}
                    best = [s for s, n in scores.items() if n == min(scores.values())]
                    if len(best) != 1 or scores[best[0]]:
                        raise RuntimeError(f"Unresolved image {mode} {kind} {name} {scores}")
                    rows[kind][name] = best[0]
                    if (mode == "per_run" or name == "exact") and abs(best[0]) > 1:
                        raise AssertionError((mode, kind, name, best))
                    d.delete_item(item)
        return out
    finally:
        scene.doCleanups()


if __name__ == "__main__":
    ctypes.windll.kernel32.SetErrorMode(3)
    print(json.dumps(compare(), indent=2))
