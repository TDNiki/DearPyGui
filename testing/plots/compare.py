"""DPG-PLOT-02 §9.1. Compare installed lines.3 and plot wheels on one Windows PC.

Run separately on each PC. The two interpreters must use the same CPython
version in different virtual environments. Only the original benchmark modes
are run, with all new features left off. Small runs are explicitly exploratory.
"""
import argparse
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import zipfile


BENCH_DIR = Path(__file__).resolve().parents[1] / "lines"
PROFILES = {"P1": ("all",), "P2": ("updated", "idle", "all"), "P3": ("static", "phase")}
MODES = ("B", "dashed", "mixed")
ROLES = ("baseline", "candidate")
PROBE = r"""
import ctypes, hashlib, json, os, platform, sys
from pathlib import Path
from importlib import import_module
name=sys.argv[1]
package=import_module(name)
api=import_module(name+"."+name)
native=import_module(name+"._dearpygui")

class Display(ctypes.Structure):
    _fields_ = [('size',ctypes.c_uint32), ('name',ctypes.c_wchar*32),
                ('adapter',ctypes.c_wchar*128), ('flags',ctypes.c_uint32),
                ('id',ctypes.c_wchar*128), ('key',ctypes.c_wchar*128)]
dev = Display()
dev.size = ctypes.sizeof(dev)
user = ctypes.windll.user32
adapters = []
while user.EnumDisplayDevicesW(None, len(adapters), ctypes.byref(dev), 0):
    adapters.append(dict(adapter=dev.adapter, name=dev.name, primary=bool(dev.flags & 4)))
def info(module):
    path = Path(module.__file__).resolve()
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
print(json.dumps(dict(host=platform.node(), os=platform.platform(), cpu=platform.processor(),
                      logical_cpus=os.cpu_count(), adapters=adapters, backend="Direct3D 11",
                      python=sys.version, interpreter=sys.executable, version=package.__version__,
                      plot_api=getattr(api, "get_plot_api_version", lambda:0)(),
                      has_snapshots=hasattr(api,"get_plot_snapshot"),
                      line_api=api.get_line_style_api_version(), native=info(native), wrapper=info(api))))
"""


def inspect_install(python, wheel, role, cwd):
    name = "dearpygui" if role == "baseline" else "dpgs"
    info = json.loads(subprocess.check_output([python, "-I", "-B", "-c", PROBE, name], cwd=cwd))
    info["wheel"] = str(wheel)
    info["sha256_wheel"] = hashlib.sha256(wheel.read_bytes()).hexdigest()
    with zipfile.ZipFile(wheel) as archive:
        for field, filename in (("native", "_dearpygui.pyd"), ("wrapper", name+".py")):
            digest = hashlib.sha256(archive.read(name + "/" + filename)).hexdigest()
            if info[field]["sha256"] != digest:
                raise ValueError(f"{role}: installed {filename} differs from {wheel.name}")
    if not wheel.name.startswith(f"{name}-{info['version']}-") or info["line_api"] != 1:
        raise ValueError(f"{role}: package or line API version mismatch")
    if role == "baseline" and info["version"] != "2.3.1+lines.3":
        raise ValueError("The baseline must be 2.3.1+lines.3")
    if role == "candidate" and not info["has_snapshots"]:
        raise ValueError("The candidate must include the plot extension")
    return info


def statistics_ms(values):
    times = sorted(values)
    size = len(times)
    if not size:
        return dict(frames=0, p95=None, p99=None, maximum=None)
    if not all(math.isfinite(v) and v >= 0 for v in times):
        raise ValueError("Non-finite or negative frame interval")
    return dict(frames=size, p95=times[math.ceil(.95*size)-1],
                p99=times[math.ceil(.99*size)-1], maximum=times[-1])


def summarize(raw):
    profile, frames = raw["profile"], raw["frames"]
    groups = {name: [] for name in PROFILES[profile]}
    phase_at = raw["seconds"]/2
    previous_uploads = None
    changed = False
    styled = raw["mode"] != "B"
    issues = []
    for frame in frames:
        if profile == "P3":
            phase = frame["t"] >= phase_at
            groups["phase" if phase else "static"].append(frame["ms"])
            if styled and phase and (previous_uploads is None or previous_uploads != frame.get("uploads")):
                changed = True
            previous_uploads = frame.get("uploads")
        else:
            groups["all"].append(frame["ms"])
            if profile == "P2":
                groups["updated" if frame.get("steps") else "idle"].append(frame["ms"])
    if profile == "P3" and styled:
        if changed:
            issues.append("P3 uploads changed or counters were unavailable during the phase sweep")
        if len(groups["phase"]) != raw["phase_frames"]:
            issues.append("P3 phase frame count differs from the number of phase changes")
    if profile == "P2":
        if raw["trace"]["ticks"] != raw["updates"] or raw["updates"] != math.ceil(raw["seconds"]*20):
            issues.append("P2 missed one or more scheduled updates")
        if raw["trace"]["update_frames"] != len(groups["updated"]):
            issues.append("Inconsistent P2 update trace")
    if raw["trace"]["frames"] != len(frames):
        issues.append("Incomplete frame trace")
    if raw["final_metrics"].get("occluded"):
        issues.append("Window occlusion detected")
    if raw["final_metrics"].get("move_loops") or raw["final_metrics"].get("timer_frames"):
        issues.append("Window moved or resized")
    return dict(statistics={k: statistics_ms(v) for k, v in groups.items()},
                display=raw["display"], updates=raw["updates"], trace=raw["trace"],
                phase_frames=raw["phase_frames"], issues=issues)


def check_run(path, meta, profile, mode, run, args):
    raw = json.loads(path.read_bytes())
    for key, expected in {
        "profile": profile, "mode": mode, "run": run, "sha256_pyd": meta["native"]["sha256"],
        "python": meta["python"], "os": meta["os"], "version": meta["version"],
        "seconds": args.seconds, "warmup": args.warmup, "fixed_window": True,
    }.items():
        if raw[key] != expected:
            raise ValueError(f"{path.name}: inconsistent {key}")
    stats = summarize(raw)
    if stats["trace"]["events"]:
        with path.with_suffix(".jsonl").open(encoding="utf-8") as trace:
            events = sum(bool(json.loads(line).get("event")) for line in trace)
        if events != stats["trace"]["events"]:
            stats["issues"].append("Incomplete stall log")
    # Keep raw frame samples for recalculation. Compress one process at a time.
    target = path.with_suffix(".json.gz")
    with path.open("rb") as source, gzip.open(target, "wb", compresslevel=2) as compressed:
        shutil.copyfileobj(source, compressed)
    path.unlink()
    return dict(profile=profile, mode=mode, run=run, raw=str(target.relative_to(args.out)),
                sha256_raw_gz=hashlib.sha256(target.read_bytes()).hexdigest(), **stats)


def compare(records, profile, mode, sample, repeats):
    required = not (profile == "P2" and sample == "all")
    row = dict(profile=profile, mode=mode, sample=sample, required=required)
    valid = True
    for role in ROLES:
        selected = [r for r in records if (r["profile"], r["mode"], r["role"]) == (profile, mode, role)]
        group = [r["statistics"][sample] for r in selected if r["statistics"][sample]["frames"]]
        complete = (len(group) == repeats and len(selected) == repeats and
                    {r["run"] for r in selected} == set(range(1, repeats+1)))
        valid &= complete and not any(r["issues"] for r in selected)
        row[role+"_runs"] = len(group)
        row[role+"_frames"] = sum(s["frames"] for s in group)
        for key in ("p95", "p99", "maximum"):
            aggregate = max if key == "maximum" else statistics.median
            row[role+"_"+key] = aggregate(s[key] for s in group) if complete else None
    baseline, candidate = row["baseline_p95"], row["candidate_p95"]
    row["limit_ms"] = baseline + max(.3, .03*baseline) if baseline is not None and required else None
    if not valid:
        row["status"] = "unverified"
    elif not required:
        row["status"] = "informational"
    else:
        row["status"] = "pass" if candidate <= row["limit_ms"] else "regression"
    return row


def save(args, report, finished=False):
    data = report["samples"]
    rows = [compare(data, p, m, key, args.runs)
            for p in report["profiles"] for m in report["modes"] for key in PROFILES[p]]
    report["comparison"] = rows
    invalid = any(r["status"] == "unverified" for r in rows if r["required"])
    regression = any(r["status"] == "regression" for r in rows)
    report["status"] = ("running" if not finished else "unverified" if invalid else
                        "exploratory" if not report["full_protocol"] else "regression" if regression else "pass")
    report["updated"] = datetime.now(timezone.utc).isoformat()
    dest = args.out / "comparison.json"
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(dest)
    with (args.out / "comparison.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=["protocol_status", *rows[0]])
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(protocol_status=report["status"], **row))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in ROLES:
        parser.add_argument(f"--{role}-python", type=Path, required=True)
        parser.add_argument(f"--{role}-wheel", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--mode", choices=MODES, help="B = ordinary lines, dashed or mixed")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--warmup", type=float, default=10)
    parser.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()
    if args.runs < 1 or args.warmup < 0 or args.seconds <= 0 or not math.isfinite(args.warmup+args.seconds):
        parser.error("Expected positive runs and duration, non-negative warmup")
    args.out = args.out.resolve()
    args.out.mkdir(exist_ok=True, parents=True)
    if any(args.out.iterdir()):
        parser.error("Use an empty output directory per experiment and PC")
    meta = {}
    for role in ROLES:
        python = getattr(args, role+"_python").absolute()
        wheel = getattr(args, role+"_wheel").resolve()
        meta[role] = inspect_install(python, wheel, role, args.out)
    for key in ("host", "os", "cpu", "adapters", "backend", "python"):
        if meta["candidate"][key] != meta["baseline"][key]:
            parser.error(f"Cannot compare different {key} configurations")
    report = dict(metadata=meta, samples=[], profiles=[args.profile] if args.profile else list(PROFILES),
                  modes=[args.mode] if args.mode else list(MODES), runs=args.runs, warmup=args.warmup,
                  seconds=args.seconds, window=[1880, 1010], fixed_window=True, vsync=False,
                  full_protocol=(not args.profile and not args.mode and args.runs == 5
                                 and args.seconds == 60 and args.warmup == 10),
                  units="ms", display_fields=["width_px", "height_px", "dpi"])
    save(args, report)
    for run in range(1, args.runs+1):
        for profile in report["profiles"]:
            for mode in report["modes"]:
                for role in (ROLES if run % 2 else ROLES[::-1]):
                    dest = args.out / role
                    dest.mkdir(exist_ok=True)
                    print(f"{profile} {mode} #{run} {role}", flush=True)
                    subprocess.run([meta[role]["interpreter"], "-E", "-s", "-B", BENCH_DIR / "benchmark.py",
                                    "--profile", profile, "--mode", mode, "--run", str(run),
                                    "--seconds", str(args.seconds), "--warmup", str(args.warmup),
                                    "--out", dest, "--fixed-window"], cwd=dest, check=True)
                    path = dest / f"{profile}-{mode}-{run}.json"
                    record = check_run(path, meta[role], profile, mode, run, args)
                    if record["display"] != report.setdefault("display", record["display"]):
                        raise ValueError("Display size or DPI changed during the experiment")
                    report["samples"].append(dict(role=role, **record))
                    save(args, report)
    save(args, report, finished=True)
    print(report["status"], args.out / "comparison.json")
    return int(report["status"] in ("regression", "unverified"))


if __name__ == "__main__":
    sys.exit(main())
