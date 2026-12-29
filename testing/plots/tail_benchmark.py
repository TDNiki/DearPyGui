"""DPG-PLOT-03 §9.2. Run with the installed candidate, on a Windows desktop.

python tail_benchmark.py --out smoke --smoke
python tail_benchmark.py --out timings --baseline-python <rc3-venv>/Scripts/python.exe
python tail_benchmark.py --out timings --baseline-path <unpacked-rc3-wheel>
python tail_benchmark.py --out sustained --endurance

Each child uses one dashed line, fixed axes, no legend, no VSync or GPU readback.
Latency ends at submission to the renderer. It is not physical display latency.
Results are per host. A short run cannot qualify a release.
"""
import argparse
from array import array
from collections import defaultdict, deque
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

if __package__:
    from .stream_benchmark import CLOCK, PERIOD, STYLE, distribution, memory
else:
    from stream_benchmark import CLOCK, PERIOD, STYLE, distribution, memory


def save(path, result):
    path.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")


def classify(packets, first, drawn):
    """Track single-point publications by logical index AND writing revision."""
    owners = {idx: rev for rev, idx, _ in packets if idx >= first}
    for rev, idx, accepted in packets:
        lost = owners.get(idx) != rev
        yield dict(revision=rev, index=idx, replaced_or_evicted=lost,
                   merged=rev != packets[-1][0], accepted_ns=accepted,
                   latency_ms=None if lost else (drawn - accepted) / 1e6)


def measure(options, mode, n, run, path):
    if mode == "rc3" and options.baseline_path:
        sys.path.insert(0, str(options.baseline_path.resolve()))
    import dpgs
    import dpgs.dpgs as d
    import dpgs._dearpygui as binary
    if mode == "rc3" and dpgs.__version__ != "2.3.1.1rc3":
        raise RuntimeError(f"Expected rc3, got {dpgs.__version__} from {d.__file__}")
    legacy = mode in ("rc3", "legacy")
    streamed = mode != "set_value"
    target = round(options.seconds * 20)
    counters = dict(accepted=0, rendered=0, merged=0, lost_before_render=0,
                    dropped_points=0, replaced_points=0, stalls=0)
    metrics = defaultdict(lambda: array("d"))
    result = dict(mode=mode, capacity=n, run=run, host=platform.node(), os=platform.platform(),
                  python=sys.version, version=dpgs.__version__, module=binary.__file__,
                  sha256=hashlib.sha256(Path(binary.__file__).read_bytes()).hexdigest(),
                  wrapper_sha256=hashlib.sha256(Path(d.__file__).read_bytes()).hexdigest(),
                  seconds=options.seconds, warmup=options.warmup, target=target, hz=20,
                  vsync=False, counters=counters, extra_stamp_bytes=n * 8 if streamed and mode != "rc3" else 0)
    x = [float(i) for i in range(n)]
    y = [i / n for i in range(n)]

    def resources():
        private, working, handles = memory()
        return dict(private_bytes=private, working_set=working, handles=handles,
                    cache_bytes=d.get_line_style_metrics()["cache_bytes"])

    def render():
        if not d.is_dearpygui_running():
            raise RuntimeError("Viewport closed during measurement")
        d.render_dearpygui_frame()

    def update(tick):
        begin = CLOCK()
        if legacy:
            packet = [[float(n + tick)], [1.01 + .01 * math.sin(tick / 13)]]
        else:
            y[-1] = 1.01 + .01 * math.sin(tick / 13)
            packet = [[x[-1]], [y[-1]]] if streamed else [x, y]
        start = CLOCK()
        if legacy:
            response = d.append_series_data(ring, packet)
        elif streamed:
            response = d.append_series_data(ring, packet, replace_tail=1)
        else:
            d.set_value(line, packet)
            response = None
        end = CLOCK()
        return response, (start - begin) / 1e6, (end - start) / 1e6

    d.create_context()
    try:
        d.create_viewport(width=1024, height=640, x_pos=10, y_pos=10, vsync=False,
                          title=f"DPG-PLOT-03 {mode} N={n} run {run}")
        with d.window() as root:
            with d.plot(width=-1, height=-1, no_inputs=True) as plot:
                ax = d.add_plot_axis(d.mvXAxis)
                ay = d.add_plot_axis(d.mvYAxis)
                d.set_axis_limits(ax, -10., n + 20 * (options.seconds if legacy else 0) + 10.)
                d.set_axis_limits(ay, -.1, 1.2)
                line = d.add_line_series(*(([], []) if streamed else (x, y)), parent=ay,
                                         line_style=STYLE, no_legend=True,
                                         **({} if legacy else dict(phase_mode="per_run")))
        if streamed:
            ring = d.add_series_buffer(n)
            d.append_series_data(ring, [x, y])
            d.bind_series_buffer(line, ring)
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(root, True)
        for _ in range(5):
            render()
        warm = CLOCK()
        warm_ticks = 0
        while (now := CLOCK()) - warm < round(options.warmup * 1e9):
            if now - warm >= warm_ticks * PERIOD:
                update(warm_ticks)
                warm_ticks += 1
            render()
        y[-1] = (n - 1) / n
        if streamed:
            d.clear_series_buffer(ring)
            rev = d.append_series_data(ring, [x, y])["revision"]
        else:
            d.set_value(line, [x, y])
        render()
        if d.get_line_style_status(line)["mode"] != "styled":
            raise RuntimeError("Styled renderer unavailable")
        frame = d.get_plot_snapshot(plot)
        result.update(rect=frame["rect"], dpi=ctypes.windll.user32.GetDpiForSystem(),
                      dpi_scale=frame.get("dpi_scale"), before=resources())
        initial = d.get_line_style_metrics()
        previous = deque(maxlen=2)
        after_stall = False
        last_second, tick = -1, 0
        peak_cache = 0
        # Spool idle samples in bounded chunks so a one-hour run does not
        # measure a growing Python list of per-frame timestamps as a leak.
        with path.with_suffix(".jsonl").open("w", encoding="utf-8") as detail, tempfile.TemporaryFile() as idle:
            def log(**row):
                detail.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")

            begin = CLOCK()
            deadline = begin + target * PERIOD
            while (now := CLOCK()) < deadline or tick < target:
                due = min(target, (now - begin) // PERIOD + 1) - tick
                packets, prep, calls, waits = [], 0., 0., 0.
                for _ in range(due):
                    response, preparation, call = update(tick)
                    prep += preparation
                    calls += call
                    metrics["prepare_ms"].append(preparation)
                    metrics["call_ms"].append(call)
                    if streamed:
                        rev += 1
                        expected = dict(written=1, dropped=int(legacy), size=n, revision=rev)
                        if response != expected:
                            raise AssertionError((response, expected))
                        accepted, end, at, wait = d._plot("stream", "accepted", ring)
                        if (accepted, end) != (rev, n + (tick + 1 if legacy else 0)):
                            raise AssertionError((accepted, end, tick))
                        packets.append((rev, end - 1, at))
                        counters["dropped_points"] += response["dropped"]
                        counters["replaced_points"] += int(not legacy)
                        metrics["wait_ms"].append(wait / 1e6)
                        waits += wait / 1e6
                    tick += 1
                render()
                rendered = CLOCK()
                m = d.get_line_style_metrics()
                peak_cache = max(peak_cache, m["cache_bytes"])
                stamp = dict(frame=d.get_frame_count(), time_ns=now, updates=due, prepare_ms=prep,
                             call_ms=calls, wait_ms=waits, render_end_ns=rendered,
                             **{k: m[k] for k in ("geometry_ms", "upload_ms", "scene_ms",
                                                  "submit_ms", "present_ms")})
                latency = 0.
                if due:
                    if d.get_line_style_status(line)["mode"] != "styled":
                        raise RuntimeError("Unexpected fallback")
                    counters["accepted"] += due
                    counters["rendered"] += 1
                    counters["merged"] += due - 1
                    for key in ("geometry_ms", "upload_ms", "scene_ms", "submit_ms", "present_ms"):
                        metrics[key].append(stamp[key])
                    if streamed:
                        drawn = d._plot("stream", "stats", line)
                        if not drawn or drawn["revision"] != rev or drawn["frame"] != stamp["frame"]:
                            raise AssertionError((drawn, rev, stamp))
                        for item in classify(packets, drawn["first_index"], drawn["drawn_ns"]):
                            counters["lost_before_render"] += item["replaced_or_evicted"]
                            delay = item["latency_ms"]
                            if delay is not None:
                                latency = max(latency, delay)
                                metrics["merged_ms" if item["merged"] else "latency_ms"].append(delay)
                            log(type="publication", frame=stamp["frame"], **item)
                second = (now - begin) // 1_000_000_000
                if second != last_second:
                    last_second = second
                    log(type="resources", second=second, tick=tick, **resources())
                    detail.flush()
                stamp["ms"] = (CLOCK() - now) / 1e6
                stamp["max_latency_ms"] = latency if packets else None
                samples = metrics["update_frame_ms" if due else "other_frame_ms"]
                samples.append(stamp["ms"])
                if not due and len(samples) >= 8192:
                    samples.tofile(idle)
                    del samples[:]
                if after_stall:
                    log(type="after_stall", frame=stamp)
                after_stall = max(stamp["ms"], latency) > 50
                if after_stall:
                    counters["stalls"] += 1
                    log(type="stall", neighbors=[*previous, stamp])
                previous.append(stamp)
            result.update(elapsed_s=(CLOCK() - begin) / 1e9, after=resources(), peak_cache=peak_cache)
            result["totals"] = {key: m[key] - initial[key] for key in
                                ("uploaded_bytes", "rebuilt_edges", "full_builds", "local_builds",
                                 "occluded", "move_loops", "timer_frames") if key in m}
            result["resource_deltas"] = {k: result["after"][k] - v for k, v in result["before"].items()}
            if mode == "tail":
                totals = result["totals"]
                result["local_updates_only"] = (totals["full_builds"] == 0
                                                and totals["local_builds"] == counters["rendered"]
                                                and totals["rebuilt_edges"] <= 2 * counters["rendered"])
            render()
            if streamed:
                final = d._plot("stream", "stats", line)
                if not final or final["revision"] != rev:
                    raise AssertionError(("final revision", rev, final))
                result["last_revision"] = rev
            if legacy:
                x = [float(i) for i in range(target, target + n)]
                y = [i / n if i < n else 1.01 + .01 * math.sin((i - n) / 13)
                     for i in range(target, target + n)]
            if d.get_value(line)[:2] != [x, y]:
                raise AssertionError("Published data differs from the independent final history")
            d.delete_item(line)
            if streamed:
                d.delete_item(ring)
            render()
            result["released"] = resources()
            idle.seek(0)
            metrics["other_frame_ms"].frombytes(idle.read())
        result["samples"] = {k: distribution(v) for k, v in metrics.items()}
        result["complete"] = (counters["accepted"] == target == counters["rendered"] + counters["merged"]
                              and (mode != "tail" or counters["lost_before_render"] == counters["merged"])
                              and result.get("local_updates_only", True)
                              and not any(result["totals"][k] for k in ("occluded", "move_loops", "timer_frames"))
                              and peak_cache <= 128 * 1024**2)
    finally:
        d.destroy_context()
    save(path, result)


def summarize(rows, options):
    groups = defaultdict(list)
    for row in rows:
        groups[f'{row["mode"]}-{row["capacity"]}'].append(row)
    medians, checks = {}, {}
    for name, group in groups.items():
        fields = {}
        for key in ("update_frame_ms", "other_frame_ms", "call_ms"):
            values = [r["samples"].get(key) for r in group]
            fields[key] = statistics.median(v["p95"] for v in values) if all(values) else None
        medians[name] = fields
    for size in (5000, 50000):
        tail, full, legacy, base = [medians.get(f"{k}-{size}") for k in ("tail", "set_value", "legacy", "rc3")]
        if tail and full:
            checks[f"tail-{size}"] = tail["update_frame_ms"] <= 33.3 and tail["call_ms"] < full["call_ms"]
        if base and legacy:
            for kind in ("update_frame_ms", "other_frame_ms"):
                b, c = base[kind], legacy[kind]
                checks[f"legacy-{size}-{kind}"] = None if b is None or c is None else c <= b + max(.3, .03*b)
    if "tail-5000" in medians and "tail-50000" in medians:
        checks["scaling"] = medians["tail-50000"]["call_ms"] <= 2 * medians["tail-5000"]["call_ms"]
    comparable = all(len({(r["host"], r["python"], r["dpi"], str(r["rect"]))
                          for r in rows if r["capacity"] == n}) <= 1 for n in (5000, 50000))
    complete = all(r["complete"] for r in rows)
    full = (not options.smoke and not options.endurance and len(checks) == 7
            and len(groups) == 8 and all(len(group) == 5 for group in groups.values())
            and all(value is not None for value in checks.values()) and comparable)
    return dict(host=platform.node(), smoke=options.smoke, endurance=options.endurance,
                comparable=comparable, complete=complete, median_p95_ms=medians, observed_checks=checks,
                host_timing_passed=complete and all(checks.values()) if full else None)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--endurance", action="store_true")
    base = p.add_mutually_exclusive_group()
    base.add_argument("--baseline-path", type=Path)
    base.add_argument("--baseline-python", type=Path)
    p.add_argument("--case", nargs=3, help=argparse.SUPPRESS)
    options = p.parse_args()
    options.seconds = 1 if options.smoke else 3600 if options.endurance else 60
    options.warmup = .25 if options.smoke else 10
    options.out.mkdir(parents=True, exist_ok=True)
    if options.case:
        mode, size, run = options.case
        measure(options, mode, int(size), int(run), options.out / ("-".join(options.case) + ".json"))
        return
    repeats = 1 if options.smoke or options.endurance else 5
    modes = ["legacy", "tail", "set_value"]
    if options.baseline_path or options.baseline_python:
        modes.insert(0, "rc3")
    if options.endurance:
        modes = ["tail"]
    rows = []
    for run in range(1, repeats + 1):
        for n in ((50000,) if options.endurance else (5000, 50000)):
            for mode in (modes if run % 2 else reversed(modes)):
                case = [mode, str(n), str(run)]
                python, env = sys.executable, os.environ.copy()
                if mode == "rc3" and options.baseline_python:
                    python = str(options.baseline_python)
                    env.pop("PYTHONPATH", None)
                print("Measuring", *case, flush=True)
                subprocess.run([python, "-X", "faulthandler", *sys.argv, "--case", *case],
                               env=env, check=True, timeout=options.seconds + 180)
                rows.append(json.loads((options.out / ("-".join(case) + ".json")).read_text(encoding="utf-8")))
                save(options.out / "summary.json", summarize(rows, options))


if __name__ == "__main__":
    main()
