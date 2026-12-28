"""DPG-PLOT-02 §9.1. Run in an isolated environment with the candidate wheel.

python stream_benchmark.py --out results
python stream_benchmark.py --out control --control
python stream_benchmark.py --out long --endurance
python stream_benchmark.py --out smoke --seconds 2 --warmup 1 --runs 1

The cases are separate processes. Native timestamps measure acceptance to render
submission. They do not measure display latency. Each series has its own ring.
"""
import argparse
from array import array
from collections import defaultdict, deque
import ctypes
import hashlib
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lines"))
from endurance import memory

STYLE = dict(kind="dashed", width=1., phase=0., cap="butt", antialias=None,
             protect_peaks=False)
CLOCK = time.perf_counter_ns
BATCH, COUNT, PERIOD = 50, 20, 50_000_000


def distribution(values):
    if not values:
        return None
    samples = sorted(values)
    size = len(samples)
    return dict(n=size, p95=samples[math.ceil(.95 * size) - 1],
                p99=samples[math.ceil(.99 * size) - 1], maximum=samples[-1])


def summarize(rows, full):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["mode"], row["capacity"], row["operation"]].append(row)
    summary = {}
    for key, group in grouped.items():
        stats = {"runs": len(group), "all_ticks_observed": all(x["complete"] for x in group)}
        for name in ("update_frame_ms", "other_frame_ms", "call_ms", "tick_ms", "latency_ms"):
            samples = [x["samples"].get(name) for x in group]
            stats[name] = None if not all(samples) else dict(
                p95=statistics.median(s["p95"] for s in samples),
                p99=statistics.median(s["p99"] for s in samples),
                maximum=max(s["maximum"] for s in samples))
        summary["-".join(map(str, key))] = stats
    checks = {}
    for mode in ("plain", "dashed"):
        calls = []
        for capacity in (5000, 50000):
            append = summary.get(f"{mode}-{capacity}-append")
            replace = summary.get(f"{mode}-{capacity}-replace")
            if append and replace and append["call_ms"] and replace["call_ms"] and append["update_frame_ms"]:
                calls.append(append["call_ms"]["p95"])
                checks[f"{mode}-{capacity}"] = (
                    append["all_ticks_observed"] and replace["all_ticks_observed"] and
                    append["update_frame_ms"]["p95"] <= 33.3 and
                    calls[-1] < replace["call_ms"]["p95"])
        if len(calls) == 2:
            checks[f"{mode}-capacity-ratio"] = calls[1] <= 2 * calls[0]
    return dict(full_protocol=full, measurements=summary, observed_checks=checks,
                passed=all(checks.values()) if full and len(checks) == 6 else None)


def measure(options, mode, capacity, op, run, output):
    import dearpygui
    import dearpygui._dearpygui as binary
    import dearpygui.dearpygui as d

    def resource_counts():
        private, working, handles = memory()
        metrics = d.get_line_style_metrics()
        return dict(private_bytes=private, working_set=working, handles=handles,
                    geometry_cache=metrics["cache_bytes"], geometry_buffers_created=metrics["buffer_creates"])

    def value(index, channel):
        return math.sin(.01 * index + .2 * channel) + .1 * math.cos(.07 * index)

    def chunk(start, size):
        indices = range(start, start + size)
        x = [i / 1000 for i in indices]
        return [[x, [value(i, j) for i in indices]] for j in range(COUNT)]

    def render():
        if not d.is_dearpygui_running():
            raise RuntimeError("Run interrupted")
        d.render_dearpygui_frame()

    def log(stream, **fields):
        stream.write(json.dumps(fields, separators=(",", ":"), allow_nan=False) + "\n")

    rings, series, axes = [], [], []
    appending = op == "append"
    data = chunk(0, capacity)
    samples = defaultdict(lambda: array("d"))
    duration_ns = round(options.seconds * 1e9)
    target = math.ceil(duration_ns / PERIOD)
    if options.wheel:
        with zipfile.ZipFile(options.wheel) as archive:
            for module in (binary, d):
                path = Path(module.__file__)
                if archive.read("dearpygui/" + path.name) != path.read_bytes():
                    raise ValueError(f"{path} differs from {options.wheel}")
    # Keep data generation outside the comparison. Bound the allocation for
    # hour-long endurance runs and measure their generation separately.
    prepared = []
    if not options.endurance:
        for i in range(max(target, math.ceil(options.warmup * 20))):
            began = CLOCK()
            prepared.append(chunk(capacity + i * BATCH, BATCH))
            samples["generation_ms"].append((CLOCK() - began) / 1e6)
    counters = [dict(scheduled_ticks=target, accepted_batches=0, rendered_revisions=0,
                     merged_batches=0, displaced_before_render=0, dropped_points=0, queue_peak=0,
                     input_bytes=0, uploaded_bytes=0, drawlist_bytes=0) for _ in range(COUNT)]
    user = ctypes.windll.user32
    result = dict(mode=mode, operation=op, capacity=capacity, run=run, python=sys.version,
                  host=platform.node(), os=platform.platform(), backend="D3D11",
                  module=str(binary.__file__), version=getattr(dearpygui, "__version__", "development"),
                  module_sha256=hashlib.sha256(Path(binary.__file__).read_bytes()).hexdigest(),
                  wrapper_sha256=hashlib.sha256(Path(d.__file__).read_bytes()).hexdigest(),
                  dpi=user.GetDpiForSystem(), screen=(user.GetSystemMetrics(0), user.GetSystemMetrics(1)),
                  seconds=options.seconds, warmup=options.warmup, control=options.control,
                  wheel_sha256=options.wheel_hash, interval_ms=50, batch=BATCH, vsync=False,
                  byte_scope="input float64 payload, styled segment uploads, ImDrawList vertex/index bytes")
    next_sample = capacity
    tick = 0
    d.create_context()
    try:
        d.create_viewport(width=1880, height=1010, x_pos=0, y_pos=0, vsync=False,
                          title=f"DPG {op} {mode} N={capacity}, run {run}")
        with d.window() as root:
            for _ in range(4):
                with d.plot(width=-1, height=925 // 4, no_inputs=True):
                    axes.append(d.add_plot_axis(d.mvXAxis))
                    axis = d.add_plot_axis(d.mvYAxis)
                    d.set_axis_limits(axis, -1.2, 1.2)
                    d.set_axis_limits(axes[-1], 0, (capacity - 1) / 1000)
                    for _ in range(COUNT // 4):
                        k = len(series)
                        arguments = ([], []) if appending else data[k]
                        line = d.add_line_series(*arguments, parent=axis,
                                                 line_style=STYLE if mode == "dashed" else None)
                        series.append(line)
                        if appending:
                            buffer = d.add_series_buffer(capacity)
                            d.append_series_data(buffer, data[k])
                            d.bind_series_buffer(line, buffer)
                            rings.append(buffer)
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(root, True)
        for _ in range(5):
            render()
        if mode == "dashed" and any(d.get_line_style_status(s)["mode"] != "styled" for s in series):
            raise RuntimeError("Styled renderer unavailable")
        begin = CLOCK()
        warmup = round(options.warmup * 1e9)
        measuring = False
        previous = deque(maxlen=2)
        trailing = 0
        validation = []
        last_second = -1
        with output.with_suffix(".jsonl").open("w", encoding="utf-8") as detail:
            while True:
                now = CLOCK()
                if not measuring and now - begin >= warmup:
                    # Different frame rates can lead to different warmup tick
                    # counts. Reset both paths to exactly the same history.
                    next_sample = capacity
                    data = chunk(0, capacity)
                    for j, line in enumerate(series):
                        if appending:
                            d.clear_series_buffer(rings[j])
                            d.append_series_data(rings[j], data[j])
                        else:
                            d.set_value(line, data[j])
                    for axis in axes:
                        d.set_axis_limits(axis, 0, (capacity - 1) / 1000)
                    render()
                    result["before"] = resource_counts()
                    tick = 0
                    begin = now = CLOCK()
                    measuring = True
                elapsed = now - begin
                if measuring and elapsed >= duration_ns:
                    break
                due = max(0, elapsed // PERIOD + 1 - tick)
                if options.control:
                    due = min(1, due)
                accepted = [[] for _ in range(COUNT)]
                prepare_ns = write_ns = generate_ns = 0
                for _ in range(due):
                    # Every missed deadline is a separate 50-point call, never a bigger batch.
                    if prepared:
                        incoming = prepared[tick]
                    else:
                        t = CLOCK()
                        incoming = chunk(next_sample, BATCH)
                        generation = CLOCK() - t
                        generate_ns += generation
                        if measuring:
                            samples["generation_ms"].append(generation / 1e6)
                    total = 0
                    for j, line in enumerate(series):
                        cols = incoming[j]
                        if appending:
                            t = CLOCK()
                            written = d.append_series_data(rings[j], cols)
                            ns = CLOCK() - t
                            if written["written"] != BATCH or written["size"] != capacity:
                                raise AssertionError(written)
                            if measuring:
                                revision, end, timestamp, wait = d._plot("stream", "accepted", rings[j])
                                accepted[j].append((revision, end, timestamp, wait))
                                counters[j]["dropped_points"] += written["dropped"]
                                counters[j]["input_bytes"] += 2 * BATCH * 8
                                samples["wait_ms"].append(wait / 1e6)
                        else:
                            t = CLOCK()
                            data[j] = [old[BATCH:] + new for old, new in zip(data[j], cols)]
                            preparation = CLOCK() - t
                            prepare_ns += preparation
                            t = CLOCK()
                            d.set_value(line, data[j])
                            ns = CLOCK() - t
                            if measuring:
                                samples["preparation_ms"].append(preparation / 1e6)
                                counters[j]["input_bytes"] += 2 * capacity * 8
                        total += ns
                        if measuring:
                            counters[j]["accepted_batches"] += 1
                            samples["call_ms"].append(ns / 1e6)
                    write_ns += total
                    if measuring:
                        samples["tick_ms"].append(total / 1e6)
                    next_sample += BATCH
                    tick += 1
                if due:
                    for axis in axes:
                        d.set_axis_limits(axis, (next_sample - capacity) / 1000, (next_sample - 1) / 1000)
                before_render = CLOCK()
                render()
                after_render = CLOCK()
                if not measuring:
                    continue
                metrics = d.get_line_style_metrics()
                frame = d.get_frame_count()
                worst_latency = 0.
                if appending and due:
                    for j, line in enumerate(series):
                        stats = d._plot("stream", "stats", line)
                        if stats is None or stats["revision"] != accepted[j][-1][0]:
                            raise AssertionError(f"Consumer {line} missed its publication")
                        counter = counters[j]
                        counter["queue_peak"] = max(counter["queue_peak"], min(capacity, BATCH * due))
                        counter["uploaded_bytes"] += stats["uploaded_bytes"]
                        counter["drawlist_bytes"] += stats["drawlist_bytes"]
                        for rev, end, accepted_ns, wait in accepted[j]:
                            shown = stats["revision"] == rev
                            displaced = end <= stats["first_index"]
                            counter["rendered_revisions" if shown else "merged_batches"] += 1
                            counter["displaced_before_render"] += int(displaced)
                            delay = None if displaced else (stats["drawn_ns"] - accepted_ns) / 1e6
                            if delay is not None:
                                samples["latency_ms" if shown else "merged_latency_ms"].append(delay)
                                worst_latency = max(worst_latency, delay)
                            log(detail, kind="publication", series=line, **stats,
                                submitted_revision=rev, batch_end=end, batch_size=BATCH,
                                batch_wait_ns=wait, batch_accepted_ns=accepted_ns,
                                merged=not shown, displaced=displaced, latency_ms=delay)
                        for field in ("read_ms", "geometry_ms", "upload_ms"):
                            samples[field].append(stats[field])
                if due and (tick <= 1 or tick % 20 == 0):
                    # Bound verification work independently of capacity.
                    for j, line in enumerate(series):
                        for index in (0, capacity // 2, capacity - 1):
                            i = next_sample - capacity + index
                            expected = [[i / 1000], [value(i, j)]]
                            observed = (d.read_series_data(rings[j], start=index, count=1) if appending
                                        else [[column[index]] for column in data[j]])
                            if observed != expected:
                                raise AssertionError((j, i, expected, observed))
                    validation.append(tick)
                if elapsed // 1_000_000_000 != last_second:
                    last_second = elapsed // 1_000_000_000
                    log(detail, kind="resources", frame=frame, elapsed_s=last_second, **resource_counts())
                stamp = dict(frame=frame, start_ns=now, render_start_ns=before_render,
                             render_end_ns=after_render, batches=due, batch_size=BATCH,
                             accepted_per_series=tick, generation_ns=generate_ns,
                             preparation_ns=prepare_ns, writes_ns=write_ns, latency_ms=worst_latency,
                             **{k: metrics.get(k) for k in ("geometry_ms", "upload_ms", "scene_ms",
                                                          "submit_ms", "present_ms", "uploaded_bytes")})
                # Finish the previous frame at the start of this iteration.
                if previous:
                    prior = previous[-1]
                    ms = (now - prior["start_ns"]) / 1e6
                    prior["ms"] = ms
                    samples["update_frame_ms" if prior["batches"] else "other_frame_ms"].append(ms)
                    if ms > 50 or prior["latency_ms"] > 50:
                        log(detail, kind="stall", neighbors=list(previous) + [stamp])
                        trailing = 1
                    elif trailing:
                        log(detail, kind="after_stall", neighbor=stamp)
                        trailing -= 1
                previous.append(stamp)
            if previous:
                last = previous[-1]
                ms = (now - last["start_ns"]) / 1e6
                samples["update_frame_ms" if last["batches"] else "other_frame_ms"].append(ms)
                if ms > 50 or last["latency_ms"] > 50:
                    log(detail, kind="final_stall", neighbors=list(previous), final_ms=ms)
        result["checks_at_ticks"] = validation
        for j, line in enumerate(series):
            expected = [[i / 1000 for i in range(next_sample - capacity, next_sample)],
                        [value(i, j) for i in range(next_sample - capacity, next_sample)]]
            if d.get_value(line)[:2] != expected:
                raise AssertionError(f"History mismatch for line {j}")
        result["counters"] = counters
        result["samples"] = {name: distribution(values) for name, values in samples.items()}
        result["complete"] = tick == target and (not appending or all(
            c["accepted_batches"] == c["rendered_revisions"] + c["merged_batches"] and
            c["dropped_points"] == c["accepted_batches"] * BATCH and
            (not options.control or c["merged_batches"] == 0) for c in counters))
        result["window_counters"] = {
            key: metrics.get(key, 0) for key in ("occluded", "move_loops", "timer_frames")
        }
        if any(result["window_counters"].values()):
            result["complete"] = False
            result["window_interference"] = True
        result["after"] = resource_counts()
        for item in series + rings:
            d.delete_item(item)
        render()
        result["released"] = resource_counts()
    finally:
        d.destroy_context()
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, help="Record the SHA-256 of the installed wheel")
    parser.add_argument("--seconds", type=float, default=60.)
    parser.add_argument("--warmup", type=float, default=10.)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--control", action="store_true", help="At most one batch per frame")
    parser.add_argument("--endurance", action="store_true", help="One hour with 20 styled 50k rings")
    parser.add_argument("--case", nargs=4, metavar=("MODE", "SIZE", "OP", "RUN"), help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.endurance:
        options.seconds, options.runs = 3600., 1
    if options.seconds <= 0 or options.warmup < 0 or options.runs < 1:
        parser.error("Use positive seconds and runs, and nonnegative warmup")
    options.out.mkdir(parents=True, exist_ok=True)
    if options.case:
        options.wheel_hash = hashlib.sha256(options.wheel.read_bytes()).hexdigest() if options.wheel else None
        mode, size, op, run = options.case
        measure(options, mode, int(size), op, int(run), options.out / ("-".join(options.case) + ".json"))
        return
    cases = [(mode, str(size), op, str(run + 1))
             for run in range(options.runs)
             for mode in ("plain", "dashed")
             for size in (5000, 50000)
             for op in (("append", "replace") if run % 2 else ("replace", "append"))]
    if options.endurance:
        cases = [("dashed", "50000", "append", "1")]
    rows = []
    for case in cases:
        print("Measuring", *case, flush=True)
        subprocess.run([sys.executable, "-X", "faulthandler", *sys.argv, "--case", *case], check=True)
        rows.append(json.loads((options.out / ("-".join(case) + ".json")).read_text(encoding="utf-8")))
    full = options.runs == 5 and options.seconds == 60 and options.warmup == 10 and options.wheel is not None
    report = summarize(rows, full)
    (options.out / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Results", options.out / "summary.json", flush=True)


if __name__ == "__main__":
    main()
