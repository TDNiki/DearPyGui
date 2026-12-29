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
from frame_trace import FrameTrace

SIZES = {"P1": (1, 8, 2000), "P2": (4, 20, 5000), "P3": (5, 50, 10000)}
KINDS = ("dashed", "dotted", "dash_dot", "dash_dot_dot")
MODES = ("A", "B", "dashed", "mixed")


def p95(values):
    return sorted(values)[math.ceil(len(values) * .95) - 1]


def advance(n,offset,due):
    """Same last n samples as due separate shifts, with bounded catch-up cost."""
    end=n+offset+50*due
    return range(max(n+offset,end-n),end)


def sample(args, profile, mode, run):
    # The reference interpreter contains only the historical Dear PyGui wheel.
    # A broken import inside dpgs must still fail the run.
    try:
        import dpgs as package
    except ModuleNotFoundError as exc:
        if exc.name != "dpgs":
            raise
        import dearpygui as package
    from importlib import import_module
    d = import_module(package.__name__ + "." + package.__name__)
    binary = import_module(package.__name__ + "._dearpygui")
    if (mode == 'A') == hasattr(d, "get_line_style_api_version"):
        raise ValueError("A needs the original DPG, other modes need the fork")
    plots, count, n = SIZES[profile]
    styled = mode in KINDS or mode == "mixed"
    axes, series, styles, data = [], [], [], []
    def y(i, j):
        return math.sin(.01*i + .2*j) + .1*math.cos(.07*i)

    monitor = None
    fixed=getattr(args,"fixed_window",False)
    name="endurance" if args.endurance else f"{profile}-{mode}-{run}"
    trace=FrameTrace(args.out/(name+".jsonl"))
    d.create_context()
    try:
        d.create_viewport(width=1880, height=1010, x_pos=0, y_pos=0, vsync=False,
                          decorated=not fixed,resizable=not fixed,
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
        if args.endurance:
            if (profile, mode) != ("P2", "mixed"):
                raise ValueError("Endurance requires P2 mixed")
            from endurance import Monitor
            args.out.mkdir(exist_ok=True, parents=True)
            monitor = Monitor(args.out / "memory.csv")
        updates, offset, phase = 0, 0, 0
        prev = None
        begin = time.perf_counter()
        measuring = False
        tick = 0
        metrics = {}
        completed = False
        last_gpu = 0
        while d.is_dearpygui_running():
            now = time.perf_counter()
            t = now - begin - args.warmup
            if not measuring and t >= 0:
                # Count the sample at t=0 and exclude the right endpoint.
                measuring = True
                tick = 0
                begin = now - args.warmup
                t = 0.
                trace.begin(read())
            if prev is not None:
                ms = (now - prev)*1000
                trace.finish(ms)
                if monitor:
                    monitor.frame(t, ms, updates, metrics, t >= args.seconds)
                else:
                    frames[-1]["ms"] = ms
            if t >= args.seconds:
                completed = True
                break
            prep_start=time.perf_counter_ns()
            due=set_ns=0
            if profile == "P1":
                f = (1-math.cos(2*math.pi*t/5))/2
                lo = .1*f*(n-1)/1000
                d.set_axis_limits(axes[0], lo, lo + (n-1)/1000/(1+f))
            elif profile == "P2":
                due=max(0,int((t if measuring else now-begin)*20)+1-tick)
                if due:
                    tick += due
                    if t >= 0:
                        updates += due
                    ii = advance(n,offset,due)
                    offset += 50*due
                    x = x[len(ii):] + [i/1000 for i in ii]
                    for j, item in enumerate(series):
                        data[j] = data[j][len(ii):] + [y(i, j) for i in ii]
                        write_start=time.perf_counter_ns()
                        d.set_value(item, [x, data[j]])
                        set_ns+=time.perf_counter_ns()-write_start
                    for axis in axes:
                        d.set_axis_limits(axis, x[0], x[-1])
            elif styled and t >= args.seconds/2:
                phase += 1
                for item, style in zip(series, styles):
                    style["phase"] = phase
                    d.configure_item(item, line_style=style)
            render_start=time.perf_counter_ns()
            d.render_dearpygui_frame()
            render_end=time.perf_counter_ns()
            if t >= 0:
                prev = now
                metrics = read()
                if metrics.get("gpu_samples", 0) == last_gpu:
                    metrics.pop("gpu_ms", None)
                last_gpu = metrics.get("gpu_samples", 0)
                trace.submit(t,metrics,due,(render_start-prep_start)/1e6,set_ns/1e6,
                             (render_end-render_start)/1e6)
                if not monitor:
                    row=dict(t=t,**metrics)
                    # Keep expensive per-stage detail in the stall trace. The
                    # full series only needs per-upload costs and final counters.
                    for key in ("prerender_ms","scene_ms","submit_ms","present_ms",
                                "buffer_creates","buffer_reuses","uploaded_bytes","move_loops","timer_frames"):
                        row.pop(key,None)
                    if due:
                        row.update(steps=due,set_ms=set_ns/1e6)
                    elif profile!="P1":
                        row.pop("geometry_ms",None)
                        row.pop("upload_ms",None)
                    frames.append(row)
        if not completed or prev is None:
            raise RuntimeError("Interrupted run")
        if styled and any(d.get_line_style_status(i)["mode"] != "styled" for i in series):
            raise RuntimeError("Renderer fallback during benchmark")
        if monitor:
            (args.out/"endurance-summary.json").write_text(json.dumps(trace.summary()),"utf8")
            for item in series:
                d.delete_item(item)
            d.render_dearpygui_frame()
            remaining = read()["cache_bytes"]
            if remaining:
                raise RuntimeError(f"Geometry still cached after deletion: {remaining}")
            print("Cache after deleting series:", remaining)
            return
        user = ctypes.windll.user32
        result = dict(profile=profile, mode=mode, run=run, version=package.__version__,
                      sha256_pyd=hashlib.sha256(Path(binary.__file__).read_bytes()).hexdigest(),
                      python=sys.version, os=platform.platform(), seconds=args.seconds,
                      display=[user.GetSystemMetrics(0), user.GetSystemMetrics(1), user.GetDpiForSystem()],
                      warmup=args.warmup, updates=updates, phase_frames=phase,
                      fixed_window=fixed,trace=trace.summary(),final_metrics=metrics,
                      p95_ms=p95([row["ms"] for row in frames]), frames=frames)
        args.out.mkdir(exist_ok=True, parents=True)
        path = args.out / f"{profile}-{mode}-{run}.json"
        with path.open("w",encoding="utf-8") as fp:
            json.dump(result,fp,separators=(",",":"))
        print(path, len(frames), round(result["p95_ms"], 3), "ms", updates, flush=True)
    finally:
        trace.close()
        if monitor:
            monitor.close()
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
    parser.add_argument("--endurance", action="store_true", help="Stream P2 memory samples to CSV")
    parser.add_argument("--fixed-window",action="store_true",help="Borderless, non-resizable benchmark")
    args = parser.parse_args()
    if args.endurance and not (args.run and args.profile == "P2" and args.mode == "mixed"):
        parser.error("--endurance requires --profile P2 --mode mixed --run 1")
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
                subprocess.run([python, "-E","-s","-B", Path(__file__).resolve(), "--out", args.out.resolve(),
                               "--profile", profile, "--mode", mode, "--run", str(run+1),
                               "--seconds", str(args.seconds), "--warmup", str(args.warmup),
                               *(["--fixed-window"] if args.fixed_window else [])], check=True)


if __name__ == "__main__":
    main()
