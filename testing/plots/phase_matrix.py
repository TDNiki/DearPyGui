"""DPG-PLOT-03 T24, §9.1. Run once per physical Windows display scale.

python testing/plots/phase_matrix.py --out results/100 --smoke
python testing/plots/phase_matrix.py --out results/100

The script leaves Windows scaling untouched. Each frequency and slope gets
one timed session with 16 separate lanes (4 patterns x 2 paths x 2 tails).
Only full sessions can pass; the other two physical scales remain skipped.
"""
import argparse
import csv
import ctypes
from functools import lru_cache
import itertools
import json
import math
import os
from pathlib import Path
import queue
import sys
import time

import dpgs.dpgs as d


PATTERNS = {"dashed": (12, 8, ()), "dotted": (6, 0, (0,)),
            "dash_dot": (18, 10, (14,)), "dash_dot_dot": (22, 10, (14, 18))}
DPI = (96, 120, 144)
RATES = (20, 100, 500)
PATHS = ("array", "ring")
TAILS = ("exact", "revised")
COUNT, DX, X0, PHASE = 60, 5, 24, .25
SAMPLE = range(10, 160)
MAX_BATCH = 24  # Even after coalescing, all 150 sampled pixels still overlap.
CLOCK = time.perf_counter


def setup(x_pos, y_pos):
    title = f"DPG-PLOT-03 T24 ({os.getpid()})"
    d.create_viewport(width=440, height=310, title=title, vsync=False, resizable=False,
                      x_pos=x_pos, y_pos=y_pos)
    with d.window() as root:
        with d.plot(width=360, height=200, no_inputs=True, no_frame=True, no_mouse_pos=True) as plot:
            opts = dict(no_gridlines=True, no_tick_labels=True, no_tick_marks=True,
                        no_label=True, no_initial_fit=True)
            x = d.add_plot_axis(d.mvXAxis, **opts)
            y = d.add_plot_axis(d.mvYAxis, **opts)
            d.set_axis_limits(x, 0, 360)
            d.set_axis_limits(y, 0, 200)
    with d.theme() as theme:
        with d.theme_component(d.mvAll):
            for key in (d.mvPlotCol_PlotBg, d.mvPlotCol_FrameBg):
                d.add_theme_color(key, (0, 0, 0, 255), category=d.mvThemeCat_Plots)
            d.add_theme_color(d.mvPlotCol_Line, (255, 255, 255, 255), category=d.mvThemeCat_Plots)
            d.add_theme_style(d.mvPlotStyleVar_PlotPadding, 0, 0, category=d.mvThemeCat_Plots)
            d.add_theme_style(d.mvPlotStyleVar_PlotBorderSize, 0, category=d.mvThemeCat_Plots)
    d.bind_theme(theme)
    d.setup_dearpygui()
    d.show_viewport(minimized=True)
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    hwnd = ctypes.c_void_p(user.FindWindowW(None, title))
    owner = ctypes.c_ulong()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
    if not hwnd or owner.value != os.getpid():
        raise RuntimeError("Cannot verify the test viewport HWND")
    user.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
    d.set_primary_window(root, True)
    for _ in range(5):
        d.render_dearpygui_frame()
    return plot, x, y, hwnd


def coordinates(tick, y0, dy, tail, n=COUNT):
    # Each integer is a stable sample ID. The provisional last sample is
    # deliberately off the final grid, on the same straight screen path.
    ids = list(range(tick + COUNT - n, tick + COUNT))
    if tail == "revised":
        ids[-1] += .25
    return [[X0 + DX * i for i in ids], [y0 + dy * i for i in ids]]


class Lane:
    def __init__(self, axis, index, kind, path, tail, dy):
        self.y0 = 11 + 8 * index
        self.kind, self.path, self.tail, self.dy = kind, path, tail, dy
        self.key = f"{kind}-{path}-{tail}"
        style = dict(kind=kind, width=2, phase=PHASE, cap="butt", antialias=False, protect_peaks=False)
        self.line = d.add_line_series([], [], parent=axis, no_legend=True,
                                      line_style=style, phase_mode="per_run")
        self.ring = None
        if path == "ring":
            self.ring = d.add_series_buffer(COUNT)
            d.bind_series_buffer(self.line, self.ring)
        self.publish(0)
        self.previous = None
        self.result = dict(max_geometric_px=0., max_geometric_step_px=0.,
                           max_image_px=0., max_image_step_px=0., max_aligned_mismatches=0,
                           failures=0, resets=0)

    def publish(self, tick):
        if self.ring is None:
            d.set_value(self.line, coordinates(tick, self.y0, self.dy, self.tail))
        else:
            # K=2, r=1 advances the full ring by one point. The first pair
            # confirms or corrects the old tail, the second is the new tail.
            columns = coordinates(tick, self.y0, self.dy, self.tail, 2 if tick else COUNT)
            d.append_series_data(self.ring, columns, replace_tail=int(tick != 0),
                                 expected_revision=tick)

    def delete(self):
        d.delete_item(self.line)
        if self.ring is not None:
            d.delete_item(self.ring)


@lru_cache(None)
def templates(kind, dy, scale):
    """Analytic model of the pixel centres along a straight line, 1/16 px bins.

    The model uses Euclidean dash lengths and circular dots. It knows neither
    the previous match nor the diagnostic phase. Equal binary profiles caused
    by subpixel quantization share a circular interval of possible phases.
    """
    period, dash, dots = PATTERNS[kind]
    step = math.hypot(DX, dy)
    samples = []
    for x in SAMPLE:
        u = x + .5
        v = math.floor(u * dy / DX) + .5
        samples.append(((u * DX + v * dy) / step / scale, (v * DX - u * dy) / step / scale))
    bank = {}
    for k in range(round(16 * period * scale)):
        phase = (k + .5) / 16
        bits = 0
        for i, (along, normal) in enumerate(samples):
            p = (along + phase / scale) % period
            if p < dash or any(math.remainder(p - dot, period)**2 + normal**2 <= 1 for dot in dots):
                bits |= 1 << i
        bank.setdefault(bits, []).append(phase)
    return bank


def fit(bits, kind, dy, scale):
    period = PATTERNS[kind][0] * scale
    bank = templates(kind, dy, scale)
    scores = [(bits ^ mask).bit_count() for mask in bank]
    cost = min(scores)
    choices = [p for score, possibilities in zip(scores, bank.values()) if score == cost
               for p in possibilities]
    offsets = [math.remainder(p - choices[0], period) for p in choices]
    phase = (choices[0] + (min(offsets) + max(offsets)) / 2) % period
    ambiguous = (bits == 0 or bits.bit_count() == len(SAMPLE) or
                 max(offsets) - min(offsets) > 1 or cost > len(SAMPLE) * .1)
    return phase, cost, ambiguous


def readback():
    # DX11 copies the previous framebuffer at the start of the next render.
    # The new data can already be submitted, but status must be saved before
    # that next render so an unchanged frame cannot disguise a phase reset.
    images = queue.SimpleQueue()

    def received(sender, data):
        images.put(data)

    d.output_frame_buffer(callback=received)
    d.render_dearpygui_frame()
    return images.get(timeout=3)


def read_lane(image, rect, lane):
    left, _, _, bottom = map(round, rect)
    width = image.get_width()

    def on(x):
        y = lane.y0 + math.floor((x + .5) * lane.dy / DX)
        return image[4 * ((bottom - 1 - y) * width + left + X0 + x)] >= .5

    bits = 0
    for i, x in enumerate(range(SAMPLE.start, SAMPLE.stop + DX * MAX_BATCH)):
        if on(x):
            bits |= 1 << i
    # A finite butt line has no coverage beyond either endpoint, allowing
    # room for the radius of a dot and a provisional quarter step.
    overshoot = any(on(x) or on((COUNT - 1) * DX - x) for x in range(-9, -4))
    return bits, overshoot


def measure(lane, tick, snap, state, image, scale, valid_data):
    period = PATTERNS[lane.kind][0] * scale
    # Axes are controlled translations with one physical pixel per data
    # unit. Use the actual snapshot geometry, not renderer cache positions.
    x0, y0, x1, y1 = snap["rect"]
    xmin, xmax = snap["x_limits"]
    ymin, ymax = snap["y_limits"]
    step = math.hypot(DX * (x1 - x0) / (xmax - xmin), lane.dy * (y1 - y0) / (ymax - ymin))
    expected = (tick * step + PHASE * scale) % period
    errors = []
    runs = state["runs"]
    if (state["mode"] != "styled" or not state["phase_active"] or state["phase_mode"] != "per_run"
            or state["frame"] != snap["frame"] or len(runs) != 1):
        errors.append("phase status")
    if state["revision"] != (tick + 1 if lane.ring is not None else None):
        errors.append("published revision")
    if not valid_data:
        errors.append("coordinates")
    geometric = None
    if len(runs) == 1:
        run = runs[0]
        if run["start"] != 0 or run["stop"] != COUNT:
            errors.append("run bounds")
        if tick and not run["carried"]:
            errors.append("unexpected reset")
            lane.result["resets"] += 1
        geometric = run["effective_phase"] * scale

    bits, overshoot = read_lane(image, snap["rect"], lane)
    mask = (1 << len(SAMPLE)) - 1
    detected, cost, ambiguous = fit(bits & mask, lane.kind, lane.dy, scale)
    if ambiguous:
        errors.append("ambiguous framebuffer")
    if overshoot:
        errors.append("endpoint overshoot")
    previous = lane.previous
    values = {}
    for name, actual in (("geometric", geometric), ("image", detected)):
        if actual is None:
            continue
        values[name + "_px"] = abs(math.remainder(actual - expected, period))
        if previous and previous[name] is not None:
            delta = (tick - previous["tick"]) * step
            values[name + "_step_px"] = abs(math.remainder(actual - previous[name] - delta, period))
    for name, error in values.items():
        key = "max_" + name
        lane.result[key] = max(lane.result[key], error)
        if error > 1.:
            errors.append(name)
    # Directly align the shared sample IDs in the previous screen capture.
    # The integer translation also moves the sloping lane in Y.
    diff = 0
    if previous:
        shift = DX * (tick - previous["tick"])
        diff = ((bits ^ (previous["bits"] >> shift)) & mask).bit_count()
        lane.result["max_aligned_mismatches"] = max(lane.result["max_aligned_mismatches"], diff)
    lane.previous = dict(tick=tick, bits=bits, geometric=geometric, image=detected, state=state)
    return dict(expected_px=expected, observed_px=detected, reported_px=geometric,
                revision=state["revision"], mismatches=diff, fit_cost=cost, errors=errors, **values)


def evidence(folder, lane, old, new, previous, result):
    folder.mkdir(parents=True, exist_ok=True)
    snap, current = new
    old_snap, prior = old or new
    w, h = current.get_width(), current.get_height()
    for name, img in (("before", prior), ("after", current)):
        # DX11 returns normalized floats. The PNG writer expects RGBA8.
        pixels = [round(255 * img[i]) for i in range(4 * w * h)]
        d.save_image(str(folder / (name + ".png")), w, h, pixels)
    delta = lane.previous["tick"] - (previous or lane.previous)["tick"]
    mask = [0] * (4 * w * h)
    for y in range(h):
        for x in range(w):
            i = 4 * (y * w + x)
            mask[i+3] = 255
            xx, yy = x + DX * delta, y - lane.dy * delta
            if 0 <= xx < w and 0 <= yy < h:
                mask[i] = round(255 * abs(prior[4 * (yy * w + xx)] - current[i]))
    d.save_image(str(folder / "aligned-diff.png"), w, h, mask)
    pair = []
    for snapshot, sample in ((old_snap, previous), (snap, lane.previous)):
        if sample:
            pair.append(dict(snapshot=snapshot, status=sample["state"], tick=sample["tick"],
                             data=coordinates(sample["tick"], lane.y0, lane.dy, lane.tail)))
    (folder / "failure.json").write_text(json.dumps(dict(test="T24", result=result, frames=pair),
                                                    indent=2), encoding="utf-8")


def session(view, hz, dy, dpi, options):
    plot, x, y, hwnd = view
    scale = dpi / 96
    name = f"{dpi}dpi-{hz}hz-dy{dy}"
    lanes = [Lane(y, i, *spec, dy)
             for i, spec in enumerate(itertools.product(PATTERNS, PATHS, TAILS))]
    d.set_axis_limits(x, 0, 360)
    d.set_axis_limits(y, 0, 200)
    for _ in range(5):
        d.render_dearpygui_frame()
    seconds, minimum = (.25, 5) if options.smoke else (10., 100)
    raw = options.out / (name + ".jsonl")
    previous = None
    def inspect(tick, at):
        snap = d.get_plot_snapshot(plot)
        actual_dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
        if not snap or actual_dpi != dpi or snap["dpi_scale"] != scale:
            raise RuntimeError(f"Unverified or changed DPI: {actual_dpi}, snapshot {snap}")
        left, top, right, bottom = snap["rect"]
        if (right - left != 360 or bottom - top != 200 or
                tuple(snap["x_limits"]) != (tick * DX, tick * DX + 360) or
                tuple(snap["y_limits"]) != (tick * dy, tick * dy + 200)):
            raise RuntimeError(f"Unexpected axes or viewport: {snap}")
        states = [d.get_line_style_status(lane.line, include_phase=True) for lane in lanes]
        valid = [d.get_value(lane.line)[:2] == coordinates(tick, lane.y0, dy, lane.tail)
                 for lane in lanes]
        return tick, at, snap, states, valid

    def record(sample, image):
        nonlocal previous
        tick, at, snap, states, valid = sample
        observed = {}
        for lane, state, matches in zip(lanes, states, valid):
            last = lane.previous
            result = measure(lane, tick, snap, state, image, scale, matches)
            observed[lane.key] = result
            if result["errors"]:
                if not lane.result["failures"]:
                    folder = options.out / (name + "-" + lane.key)
                    evidence(folder, lane, previous, (snap, image), last, result)
                    lane.result["evidence"] = folder.name
                lane.result["failures"] += 1
        previous = (snap, image)
        log.write(json.dumps(dict(tick=tick, elapsed=at, frame=snap["frame"],
                                  observations=observed), separators=(",", ":")) + "\n")

    # Publish every due packet, even when several arrive per render. Pipeline
    # frame N readback with drawing frame N+1, then drain the last sample.
    with raw.open("w", encoding="utf-8") as log:
        record(inspect(0, 0.), readback())
        first_frame = d.get_frame_count()
        tick = updated = 0
        pending = None
        start = CLOCK()
        while True:
            delay = (tick + 1) / hz - (CLOCK() - start)
            if delay > 0:
                time.sleep(delay)
            due = min(MAX_BATCH, int((CLOCK() - start) * hz) - tick)
            if due <= 0:
                continue
            for _ in range(due):
                tick += 1
                for lane in lanes:
                    lane.publish(tick)
            d.set_axis_limits(x, tick * DX, tick * DX + 360)
            d.set_axis_limits(y, tick * dy, tick * dy + 200)
            if pending:
                record(pending, readback())
            else:
                d.render_dearpygui_frame()
            elapsed = CLOCK() - start
            pending = inspect(tick, elapsed)
            updated += 1
            if elapsed >= seconds and updated >= minimum and tick >= hz * seconds:
                break
            if elapsed > max(10, seconds * 3):
                raise RuntimeError("Insufficient update frames or input rate")
        frames = d.get_frame_count() - first_frame
        record(pending, readback())
    for lane in lanes:
        lane.delete()
    profile = dict(seconds=elapsed, updated_frames=updated, packets=tick,
                   input_hz=tick / elapsed, fps=frames / elapsed,
                   updated_fps=updated / elapsed, raw=raw.name)
    print(name, f"{tick} updates, {updated} captures, {profile['fps']:.1f} fps",
          f"{sum(l.result['failures'] for l in lanes)} errors", flush=True)
    return profile, {lane.key: lane.result for lane in lanes}


def summary(rows, metadata, out):
    counts = {status: sum(row["status"] == status for row in rows)
              for status in ("PASS", "SMOKE", "FAIL", "SKIP")}
    document = dict(metadata, counts=counts, all_scales_passed=counts["PASS"] == 144, rows=rows)
    (out / "matrix.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
    columns = ["dpi", "hz", "dy", "kind", "path", "status", "reason", "seconds", "packets",
               "updated_frames", "input_hz", "fps", "updated_fps", "raw"]
    keys = ("failures", "resets", "max_geometric_px", "max_geometric_step_px",
            "max_image_px", "max_image_step_px", "max_aligned_mismatches", "evidence")
    columns.extend(f"{tail}_{key}" for tail in TAILS for key in keys)
    with (out / "matrix.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            flattened = {f"{t}_{key}": value for t in TAILS for key, value in row.get(t, {}).items()}
            writer.writerow({**row, **flattened})
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--smoke", action="store_true", help="Short diagnostic run, never an acceptance pass")
    parser.add_argument("--x-pos", type=int, default=100, help="Viewport X on the target monitor")
    parser.add_argument("--y-pos", type=int, default=100, help="Viewport Y on the target monitor")
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    rows = [dict(dpi=dpi, hz=hz, dy=dy, kind=kind, path=path, status="SKIP", reason="not run")
            for dpi, hz, dy, kind, path in itertools.product(DPI, RATES, (0, 1), PATTERNS, PATHS)]
    metadata = dict(test="DPG-PLOT-03 T24 §9.1", smoke=options.smoke, python=sys.version,
                    wrapper=d.__file__, count=COUNT, dx=DX, x0=X0, y0="11+8*lane", phase=PHASE,
                    revised_tail_offset=.25, sample_range=[SAMPLE.start, SAMPLE.stop],
                    frame_policy="Pipelined readback. Timed fps excludes warmup and the final drain.")
    if sys.platform != "win32":
        raise RuntimeError("The physical DPI matrix needs Windows and Direct3D 11")
    d.create_context()
    try:
        view = setup(options.x_pos, options.y_pos)
        dpi = metadata["window_dpi"] = ctypes.windll.user32.GetDpiForWindow(view[-1])
        for row in rows:
            if row["dpi"] != dpi:
                row["reason"] = f"physical viewport at {dpi} DPI"
        if dpi not in DPI:
            raise RuntimeError(f"Window at {dpi} DPI, expected one of {DPI}")
        for hz, dy in itertools.product(RATES, (0, 1)):
            active = [r for r in rows if (r["dpi"], r["hz"], r["dy"]) == (dpi, hz, dy)]
            try:
                profile, results = session(view, hz, dy, dpi, options)
            except Exception as exc:
                for row in active:
                    row.update(status="FAIL", reason=str(exc))
                raise
            for row in active:
                row.update(profile, reason="", status="SMOKE" if options.smoke else "PASS")
                for tail in TAILS:
                    result = results[f"{row['kind']}-{row['path']}-{tail}"]
                    row[tail] = result
                    if result["failures"]:
                        row.update(status="FAIL", reason="frame errors")
                if not options.smoke and abs(profile["input_hz"] / hz - 1) > .02:
                    row.update(status="FAIL", reason="input frequency deviates by more than 2%")
            summary(rows, metadata, options.out)
    finally:
        d.destroy_context()
        counts = summary(rows, metadata, options.out)
        print(options.out / "matrix.json", counts)
    if counts["FAIL"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
