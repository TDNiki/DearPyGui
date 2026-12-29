"""DPG-DND-01 §9.1. Installed baseline and candidate, one machine per run.
Requires two isolated venvs with matching Python. No extra Python dependencies.
"""
import argparse
import csv
import ctypes as c
from ctypes import wintypes as wt
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from importlib import import_module, metadata
import json
import math
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
from time import perf_counter as clock
import winreg
import zipfile


def machine():
    def read(key, name):
        return winreg.QueryValueEx(key, name)[0]
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
        cpu = read(k, "ProcessorNameString").strip()
    adapters = []
    devices = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, devices) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            sub = winreg.EnumKey(root, i)
            if sub.isdigit():
                with winreg.OpenKey(root, sub) as dev:
                    adapters.append([read(dev, "DriverDesc"), read(dev, "DriverVersion")])
    user = c.windll.user32
    return dict(cpu=cpu, gpu=adapters, os=platform.platform(), python=sys.version, backend="D3D11",
                resolution=[user.GetSystemMetrics(k) for k in (0, 1)],
                desktop=[user.GetSystemMetrics(k) for k in (76, 77, 78, 79)])


def scene(d, profile, mode):
    def unused(sender, data, user_data):
        raise AssertionError("Unexpected drag in an idle test")

    attrs = dict(file_drop_callback=unused) if mode == "widgets" else {}
    if mode == "viewport":
        d.set_viewport_file_drop_callback(unused)
    with d.window(label="Benchmark", pos=(0, 0), width=1280, height=720, no_title_bar=True,
                  no_resize=True, no_move=True, **attrs):
        if profile == "form":
            for i in range(1000):
                d.add_button(label=str(i), width=29, height=25,
                             pos=(8+31*(i % 40), 9+28*(i // 40)), **attrs)
        if profile == "plots":
            xs = list(range(5000))
            ys = [[i + 0.4*math.sin(x/90+i) for x in xs] for i in range(20)]
            for j in range(4):
                with d.plot(label=f"Signals {j}", width=625, height=345,
                            pos=(8+635*(j % 2), 8+351*(j // 2)), **attrs):
                    d.add_plot_axis(d.mvXAxis)
                    y = d.add_plot_axis(d.mvYAxis)
                    for i in range(20):
                        d.add_line_series(xs, ys[i], label=f"Series {i}", parent=y)


def probe(args):
    source = args.mode == "base"
    package = "dearpygui" if source else "dpgs"
    wheel = args.base_wheel if source else args.wheel
    d = import_module(package + "." + package)
    native = import_module(package + "._dearpygui")
    version = metadata.version(package)
    if source and version != "2.3.1+plots.1rc1":
        raise RuntimeError("The baseline must be 2.3.1+plots.1rc1")
    assert version == wheel.name.split("-")[1] and sys.prefix != sys.base_prefix
    data = dict(start=datetime.now(timezone.utc).isoformat(), machine=machine(), scene=args.profile,
                mode=args.mode, version=version, wheel=wheel.name, sha256=sha256(wheel.read_bytes()).hexdigest(),
                modules={}, vsync=False, full=args.full, issues=[])
    with zipfile.ZipFile(wheel) as z:
        for mod in (d, native):
            path = Path(mod.__file__).resolve()
            assert path.is_relative_to(Path(sys.prefix).resolve())
            raw = path.read_bytes()
            assert raw == z.read(f"{package}/{path.name}")
            data["modules"][path.name] = sha256(raw).hexdigest()
    user = c.windll.user32
    user.FindWindowW.restype = wt.HWND
    title = f"Idle timing {os.getpid()}"
    d.create_context()
    try:
        d.create_viewport(title=title, width=1280, height=720, vsync=False, x_pos=args.x, y_pos=30,
                          decorated=False, resizable=False)
        scene(d, args.profile, args.mode)
        d.setup_dearpygui()
        d.show_viewport()
        for _ in range(5):
            d.render_dearpygui_frame()
        hwnd = wt.HWND(user.FindWindowW(None, title))
        assert hwnd.value

        def geometry():
            rect, area = wt.RECT(), wt.RECT()
            assert user.GetWindowRect(hwnd, c.byref(rect)) and user.GetClientRect(hwnd, c.byref(area))
            return [rect.left, rect.top, area.right, area.bottom, user.GetDpiForWindow(hwnd)]

        data["geometry"] = geometry()
        assert data["geometry"][2:4] == [1280, 720]
        warmup, duration = (10, 60) if args.full else (0.25, 1.0)
        data.update(warmup=warmup, duration=duration)
        end = clock()+warmup
        while clock() < end:
            d.render_dearpygui_frame()
        if not source:
            data["before"] = native._file_drop("metrics")
            data["targets"] = d.get_file_drop_status()["target_count"]
            expected = 0 if args.mode == "off" else 1 if args.mode == "viewport" else {
                "empty": 1, "form": 1001, "plots": 5}[args.profile]
            assert data["targets"] == expected
        stamps = []
        bad = False
        start = clock()
        while True:
            stamp = clock()
            stamps.append(stamp)
            if stamp >= start+duration:
                break
            if len(stamps) % 120 == 1:
                if not d.is_dearpygui_running():
                    raise RuntimeError("Window closed before measurement completed")
                bad |= (geometry() != data["geometry"] or bool(user.IsIconic(hwnd)))
            d.render_dearpygui_frame()
        data["graphics"] = d.get_line_style_metrics()
        if bad or geometry() != data["geometry"]:
            data["issues"].append("Window moved, minimized, resized or DPI changed")
        if data["graphics"]["occluded"] or data["graphics"]["disjoint"]:
            data["issues"].append("Occluded or invalid device timing")
        if not source:
            data["after"] = native._file_drop("metrics")
            if data["before"] != data["after"]:
                data["issues"].append("DND counters changed during idle frames")
            registered = int(args.mode != "off")
            if data["after"]["registrations"] != registered or data["after"]["ole_starts"] != registered:
                data["issues"].append("Wrong registration count")
            if args.mode == "off" and any(data["after"].values()):
                data["issues"].append("Nonzero DND counters while disabled")
    finally:
        d.destroy_context()
    samples = [(b-a)*1000 for a,b in zip(stamps, stamps[1:])]
    with gzip.open(args.out/(args.trial+".csv.gz"), "wt", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["frame", "elapsed_s", "interval_ms"])
        writer.writerows((i, stamps[i]-start, dt) for i, dt in enumerate(samples))
    samples.sort()
    data.update(frames=len(samples), maximum=samples[-1])
    for p in (50,95,99):
        data[f"p{p}"] = samples[math.ceil(p*len(samples)/100)-1]
    (args.out/(args.trial+".json")).write_text(json.dumps(data, indent=2), "utf8")


def compare(args):
    args.out.mkdir(exist_ok=True, parents=True)
    assert args.baseline.resolve() != args.candidate.resolve()
    modes = ["base","off","viewport","widgets"]
    result = {"full_protocol": args.full, "trials": [], "comparisons": []}
    hardware = None
    for profile in ("empty","form","plots"):
        values = {k: [] for k in modes}
        for rep in range(5 if args.full else 1):
            order = modes if rep % 2 == 0 else list(reversed(modes))
            for mode in order:
                for attempt in range(1,4):
                    trial = f"{profile}-{mode}-{rep+1}-{attempt}"
                    python = args.baseline if mode == "base" else args.candidate
                    print(trial, flush=True)
                    subprocess.run([python, "-I", "-B", "-X", "faulthandler", Path(__file__).resolve(),
                                    *sys.argv[1:], "--trial", trial, "--profile", profile, "--mode", mode],
                                   check=True, timeout=160)
                    row = json.loads((args.out/(trial+".json")).read_text("utf8"))
                    signature = [row["machine"], row["geometry"]]
                    if hardware is None:
                        hardware = signature
                    if signature != hardware:
                        raise ValueError("Machine, interpreter, display or DPI changed")
                    result["trials"].append(dict(name=trial, issues=row["issues"]))
                    if not row["issues"] or not args.full:
                        break
                if row["issues"] and args.full:
                    raise RuntimeError(f"Three invalid samples for {profile} {mode}")
                values[mode].append(row["p95"])
        for mode, ref, delta, ratio in (("off","base",.10,.02), ("viewport","off",.15,.03),
                                        ("widgets","off",.15,.03)):
            b, x = median(values[ref]), median(values[mode])
            limit = b+max(delta,ratio*b)
            result["comparisons"].append(dict(scene=profile, mode=mode, reference=ref,
                reference_p95=b, median_p95=x, limit=limit, passed=(x<=limit if args.full else None)))
        (args.out/"summary.json").write_text(json.dumps(result, indent=2), "utf8")
    if args.full and not all(x["passed"] for x in result["comparisons"]):
        raise SystemExit("One or more idle p95 limits exceeded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("baseline","candidate","base-wheel","wheel","out"):
        parser.add_argument("--"+key, required=True, type=Path)
    parser.add_argument("--x", type=int, default=20)
    parser.add_argument("--full", action="store_true", help="Five runs per mode, 10 s warm-up and 60 s capture")
    for key in ("trial","profile","mode"):
        parser.add_argument("--"+key, help=argparse.SUPPRESS)
    options = parser.parse_args()
    (probe if options.trial else compare)(options)
