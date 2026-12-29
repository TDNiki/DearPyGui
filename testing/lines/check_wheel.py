"""Check a local Windows wheel in a disposable, offline virtual environment."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


SCRIPT = Path(__file__).resolve()
VERSION = (SCRIPT.parents[2] / "scripts/lines/dpgs-version.txt").read_text("ascii").strip()
KINDS = ("solid", "dashed", "dotted", "dash_dot", "dash_dot_dot")


def smoke(window, numpy):
    """Run only under the isolated interpreter."""
    from importlib.metadata import version
    import dpgs as d
    import dpgs._dearpygui as native

    for module in (d, native):
        if not Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
            raise RuntimeError(f"Imported outside the venv: {module.__file__}")
    result = dict(version=version("dpgs"), api=d.get_line_style_api_version(),
                  file_drop_api=d.get_file_drop_api_version())
    if result["file_drop_api"] != 0:
        raise RuntimeError("Unexpected file drop preview API version")
    if result["version"] != VERSION or result["api"] != 1:
        raise RuntimeError(f"Unexpected installation: {result}")
    import inspect
    result.update(module=d.__file__, binary=native.__file__, plot_api=d.get_plot_api_version())
    if result["plot_api"] != 0:
        raise RuntimeError("Unexpected plot API level")
    for func, required in [(d.add_plot, "mouse_text_always"), (d.plot, "mouse_text_always"),
                           (d.add_line_series, "no_legend"), (d.add_shade_series, "reference"),
                           (d.add_drag_payload, "plot_source"), (d.drag_payload, "plot_source"),
                           (d.set_axis_ticks, "keep_default"), (d.plot_to_pixels, "frame"),
                           (d.append_series_data, "expected_revision")]:
        if required not in inspect.signature(func).parameters:
            raise RuntimeError(f"{func.__name__} is missing {required}")
    x = [0., 1., 2.]
    if numpy:
        import numpy as np
        result["numpy"] = np.__version__
        if np.__version__ != "2.2.6":
            raise RuntimeError(f"Unexpected NumPy: {np.__version__}")
        x = np.asarray(x)

    d.create_context()
    try:
        if window:
            d.create_viewport(title="Wheel check", width=800, height=500)
        with d.window(label="Lines") as root:
            with d.plot(width=-1, height=-1):
                legend = d.add_plot_legend(outside=True)
                d.add_plot_axis(d.mvXAxis)
                axis = d.add_plot_axis(d.mvYAxis)
                lines = {}
                for i, kind in enumerate(KINDS):
                    style = dict(kind=kind, width=2.5, phase=0., cap="butt",
                                 antialias=None, protect_peaks=True)
                    y = [i, i + 0.5, i]
                    item = d.add_line_series(x, np.asarray(y) if numpy else y,
                                             parent=axis, label=kind, line_style=style)
                    if d.get_item_configuration(item)["line_style"] != style:
                        raise RuntimeError(f"Style mismatch for {kind}")
                    if d.get_value(item)[:2] != [list(x), y]:
                        raise RuntimeError(f"Data mismatch for {kind}")
                    lines[kind] = item
        if not d.does_item_exist(legend):
            raise RuntimeError("Missing legend")
        result.update(legend=True, kinds=list(lines))
        if window:
            d.setup_dearpygui()
            d.show_viewport()
            d.set_primary_window(root, True)
            for _ in range(6):
                d.render_dearpygui_frame()
            status = {k: d.get_line_style_status(v) for k, v in lines.items()}
            if any(s["mode"] != "styled" for s in status.values()):
                raise RuntimeError(f"Unexpected renderer status: {status}")
            result.update(frames=6, status=status)
    finally:
        d.destroy_context()
    print(json.dumps(result))


def run(folder, python, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    proc = subprocess.run([python, "-I", "-B", *args], cwd=folder, env=env,
                          capture_output=True, timeout=90, text=True, errors="replace")
    if proc.returncode:
        raise RuntimeError(f"{args[0]} exited {proc.returncode}\n{proc.stdout}{proc.stderr}")
    return proc


def install(folder, wheels):
    run(folder, sys.executable, "-m", "venv", "--without-pip", "env")
    python = folder / "env" / "Scripts" / "python.exe"
    # pip >= 22.3 can target a clean venv even on builds without ensurepip.
    run(folder, sys.executable, "-m", "pip", "--python", python,
        "--disable-pip-version-check", "--no-input", "install", "--no-index",
        "--no-deps", "--no-cache-dir", *wheels)
    return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--numpy", type=Path, help="Local NumPy 2.2.6 wheel")
    parser.add_argument("--window", action="store_true", help="Render six frames")
    parser.add_argument("--output", type=Path, help="Also write the JSON report here")
    args = parser.parse_args()
    report = dict(os=platform.platform(), python=sys.version, executable=sys.executable,
                  window=args.window, passed=False)
    try:
        wheels = [args.wheel.resolve()]
        if args.numpy:
            wheels.append(args.numpy.resolve())
        report["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in wheels}
        if not wheels[0].name.lower().startswith(f"dpgs-{VERSION}-") or not all(
                p.name.lower().endswith("-win_amd64.whl") for p in wheels):
            raise ValueError(f"Expected dpgs {VERSION} and win_amd64 wheels")
        with tempfile.TemporaryDirectory(prefix="dpg-wheel-") as tmp:
            folder = Path(tmp)
            python = install(folder, wheels)
            tests = run(folder, python, SCRIPT.with_name("test_api.py"), "-v")
            report["test_api"] = tests.stderr.strip()
            run(folder, python, SCRIPT.parents[1] / "dnd/test_config.py")
            probe = run(folder, python, SCRIPT, "--probe", str(args.window), str(bool(args.numpy)))
            report.update(json.loads(probe.stdout))
        report["passed"] = True
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
    data = json.dumps(report, indent=2)
    print(data)
    if args.output:
        args.output.write_text(data + "\n", encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        smoke(sys.argv[2] == "True", sys.argv[3] == "True")
    else:
        sys.exit(main())
