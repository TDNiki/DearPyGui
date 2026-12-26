"""DPG-LINE-01 table 11. Run in two environments with the same CPython."""
import argparse
import ctypes
import hashlib
import json
import math
from pathlib import Path
import platform
import subprocess
import sys
import time

SIZES = {"P1": (1, 8, 2000), "P2": (4, 20, 5000), "P3": (5, 50, 10000)}
KINDS = ("dashed", "dotted", "dash_dot", "dash_dot_dot")
MODES = ("A", "B", "dashed", "mixed")


def p95(values):
    return sorted(values)[math.ceil(len(values) * .95) - 1]


def sample(args, profile, mode, run):
    import dearpygui
    import dearpygui.dearpygui as d
    import dearpygui._dearpygui as binary
    if (mode == 'A') == hasattr(d, "get_line_style_api_version"):
        raise ValueError("A needs the original DPG, other modes need the fork")
    plots, count, n = SIZES[profile]
    styled = mode in KINDS or mode == "mixed"
    axes, series, styles, data = [], [], [], []
    def y(i, j):
        return math.sin(.01*i + .2*j) + .1*math.cos(.07*i)

    d.create_context()
    try:
        d.create_viewport(width=1880, height=1010, x_pos=0, y_pos=0, vsync=False,
                          title=f"DPG {profile} {mode} #{run}")
        with d.window() as root:
            x = [i/1000 for i in range(n)]
            for k in range(plots):
                with d.plot(width=-1, height=925//plots, no_inputs=True):
                    axes.append(d.add_plot_axis(d.mvXAxis))
                    axis = d.add_plot_axis(d.mvYAxis)
                    d.set_axis_limits(axis, -1.2, 1.2)
                    d.set_axis_limits(axes[-1], 0, (n-1)/1000)
                    for _ in range(count//plots):
                        j = len(series)
                        data.append([y(i, j) for i in range(n)])
                        style = dict(kind=KINDS[j % 4] if mode == "mixed" else "dashed",
                                     width=1., phase=0., cap="butt", antialias=None,
                                     protect_peaks=False)
                        styles.append(style)
                        series.append(d.add_line_series(x, data[j], parent=axis,
                                      **({"line_style": style} if styled else {})))
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(root, True)
        read = getattr(d, "get_line_style_metrics", dict)
        frames = []
        updates, offset, phase = 0, 0, 0
        prev = None
        begin = time.perf_counter()
        next_update = begin + .05
        last_gpu = 0
        while d.is_dearpygui_running():
            now = time.perf_counter()
            t = now - begin - args.warmup
            if prev is not None:
                frames[-1]["ms"] = (now - prev)*1000
            if t >= args.seconds:
                break
            if profile == "P1":
                f = (1-math.cos(2*math.pi*t/5))/2
                lo = .1*f*(n-1)/1000
                d.set_axis_limits(axes[0], lo, lo + (n-1)/1000/(1+f))
            elif profile == "P2":
                while now >= next_update:
                    next_update += .05
                    if t >= 0:
                        updates += 1
                    ii = range(n+offset, n+offset+50)
                    offset += 50
                    x = x[50:] + [i/1000 for i in ii]
                    for j, item in enumerate(series):
                        data[j] = data[j][50:] + [y(i, j) for i in ii]
                        d.set_value(item, [x, data[j]])
                    for axis in axes:
                        d.set_axis_limits(axis, x[0], x[-1])
            elif styled and t >= args.seconds/2:
                phase += 1
                for item, style in zip(series, styles):
                    style["phase"] = phase
                    d.configure_item(item, line_style=style)
            d.render_dearpygui_frame()
            if t >= 0:
                prev = now
                metrics = read()
                if metrics.get("gpu_samples", 0) == last_gpu:
                    metrics.pop("gpu_ms", None)
                last_gpu = metrics.get("gpu_samples", 0)
                frames.append(dict(t=t, **metrics))
        if not frames or "ms" not in frames[-1]:
            raise RuntimeError("Interrupted run")
        if styled and any(d.get_line_style_status(i)["mode"] != "styled" for i in series):
            raise RuntimeError("Renderer fallback during benchmark")
        user = ctypes.windll.user32
        result = dict(profile=profile, mode=mode, run=run, version=dearpygui.__version__,
                      sha256_pyd=hashlib.sha256(Path(binary.__file__).read_bytes()).hexdigest(),
                      python=sys.version, os=platform.platform(), seconds=args.seconds,
                      display=[user.GetSystemMetrics(0), user.GetSystemMetrics(1), user.GetDpiForSystem()],
                      warmup=args.warmup, updates=updates, phase_frames=phase,
                      p95_ms=p95([row["ms"] for row in frames]), frames=frames)
        args.out.mkdir(exist_ok=True, parents=True)
        path = args.out / f"{profile}-{mode}-{run}.json"
        path.write_text(json.dumps(result), encoding="utf-8")
        print(path, len(frames), round(result["p95_ms"], 3), "ms", updates, flush=True)
    finally:
        d.destroy_context()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--warmup", type=float, default=10)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--profile", choices=SIZES)
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--baseline-python", type=Path)
    parser.add_argument("--run", type=int)
    args = parser.parse_args()
    if args.run:
        sample(args, args.profile, args.mode, args.run)
        return
    for run in range(args.runs):
        order = MODES[run % 4:] + MODES[:run % 4]
        for profile in [args.profile] if args.profile else SIZES:
            for mode in [args.mode] if args.mode else order:
                python = args.baseline_python if mode == "A" else sys.executable
                if not python:
                    parser.error("Provide --baseline-python for mode A")
                subprocess.run([python, "-I", Path(__file__).resolve(), "--out", args.out.resolve(),
                               "--profile", profile, "--mode", mode, "--run", str(run+1),
                               "--seconds", str(args.seconds), "--warmup", str(args.warmup)], check=True)


if __name__ == "__main__":
    main()
