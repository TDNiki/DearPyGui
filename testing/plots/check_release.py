"""Install an exact wheel into a temporary venv, check its origin, then exercise the API."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "testing/lines"))
from check_wheel import install, VERSION

PROBE = r"""
import ctypes, hashlib, importlib.metadata, inspect, json, os, sys, unittest, zipfile
from pathlib import Path
# This applies only to this child. Report a native failure via exit status and
# faulthandler instead of blocking an unattended run on a Windows modal dialog.
if sys.platform == 'win32':
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002)
import dpgs
import dpgs.dpgs as d
import dpgs.demo
import dpgs.experimental
import dpgs.type_info
assert dpgs.create_context is d.create_context
assert dpgs.demo.dpg is d and dpgs.experimental.dpg is d
assert "dearpygui" not in sys.modules
import dpgs._dearpygui as native
wheel, version, numpy, *suites = sys.argv[1:]
assert importlib.metadata.version("dpgs")==version
assert d.get_line_style_api_version()==1 and d.get_plot_api_version()==0
with zipfile.ZipFile(wheel) as package:
    for module in (native, d, dpgs, dpgs.demo, dpgs.experimental, dpgs.type_info):
        path=Path(module.__file__).resolve()
        assert path.is_relative_to(Path(sys.prefix).resolve()), str(path)
        assert path.read_bytes()==package.read("dpgs/"+path.name)
        print(path, hashlib.sha256(path.read_bytes()).hexdigest(), flush=True)
if numpy=="yes":
    import numpy as np
    print("NumPy",np.__version__,flush=True)
else:
    assert not __import__('importlib.util').util.find_spec("numpy")
for f,k in ((d.plot,"mouse_text_location"),(d.add_plot,"mouse_text_location"),
            (d.add_plot_legend,"reverse"),(d.drag_payload,"plot_source"),
            (d.add_drag_payload,"plot_source"),(d.set_axis_ticks,"keep_default"),
            (d.add_shade_series,"reference"),(d.add_line_series,"no_fit"),
            (d.append_series_data,"expected_revision"),(d.get_plot_snapshot,"y_axis")):
    assert inspect.signature(f).parameters[k].kind==inspect.Parameter.KEYWORD_ONLY
# Regression for the null slot reserved by mvItemRegistry and the first bind.
for i in range(100):
    d.create_context()
    try:
        ring=d.add_series_buffer(4,channels=3)
        p=d.add_plot(parent=d.add_window())
        y=d.add_plot_axis(d.mvYAxis,parent=p)
        series=d.add_line_series([],[],parent=y)
        d.bind_series_buffer(series,ring,channels=(0,2))
        d.append_series_data(ring,[[1],[2],[3]])
        assert d.get_value(series)==[[1.],[3.]]
        d.delete_item(ring)
        assert d.get_value(series)==[[],[]]
    finally:
        d.destroy_context()
print("100 first-bind and teardown cycles OK",flush=True)
for suite in suites:
    path=Path(suite)
    sys.path.insert(0,str(path.parent))
    print("Running",path.name,flush=True)
    tests=unittest.defaultTestLoader.loadTestsFromName(path.stem)
    result=unittest.TextTestRunner(verbosity=2).run(tests)
    if not result.wasSuccessful():
        sys.exit(1)
    sys.path.pop(0)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--full", action="store_true", help="Run viewport and input tests on a desktop")
    parser.add_argument("--numpy", type=Path)
    parser.add_argument("--rollback", type=Path, help="Reinstall the local rc3 wheel after testing")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    wheel = args.wheel.resolve()
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if wheel.with_suffix(".whl.sha256").read_text().split() != [digest, wheel.name]:
        raise ValueError("Invalid wheel checksum")
    with zipfile.ZipFile(wheel) as package:
        rev = package.read(f"dpgs-{VERSION}.dist-info/revision.txt").decode()
        for directory in ("src/plots", "src/lines", "src/dnd"):
            for path in (ROOT / directory).iterdir():
                if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() not in rev:
                    raise ValueError(f"Stale source file in wheel manifest: {path.name}")
        for path in ("integration.patch", "plot.patch", "dpgs.patch", "dnd.patch", "viewport.patch", "generate.py"):
            if hashlib.sha256((ROOT / "scripts/lines" / path).read_bytes()).hexdigest() not in rev:
                raise ValueError(f"Stale build input: {path}")
    suites = [ROOT / "testing/lines/test_api.py", HERE / "test_stream.py", HERE / "test_tail.py",
              HERE / "test_phase_api.py", ROOT / "testing/dnd/test_config.py"]
    if args.full:
        suites.extend([HERE / name for name in ("test_frame.py", "test_scales.py", "test_events.py",
                                              "test_stream_renderer.py", "test_phase_renderer.py", "test_compare.py")])
        suites.append(ROOT / "testing/lines/test_renderer.py")
    report = dict(wheel=wheel.name, sha256=digest, full=args.full, numpy=bool(args.numpy),
                  python=sys.version, passed=False)
    with tempfile.TemporaryDirectory(prefix="plots-check-") as temp:
        tmp = Path(temp)
        selected = [wheel] + ([args.numpy.resolve()] if args.numpy else [])
        python = install(tmp, selected)
        # -I ignores PYTHONUTF8. Keep non-ASCII installation paths intact in the report.
        cmd = [python, "-I", "-B", "-X", "utf8", "-X", "faulthandler", "-u", "-c", PROBE, wheel, VERSION,
               "yes" if args.numpy else "no", *suites]
        result = subprocess.run(cmd, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=480, encoding="utf-8", errors="replace")
        report.update(passed=result.returncode == 0, returncode=result.returncode, log=result.stdout)
        if args.rollback and report["passed"]:
            previous = args.rollback.resolve()
            checksum = hashlib.sha256(previous.read_bytes()).hexdigest()
            if previous.with_suffix(".whl.sha256").read_text().split() != [checksum, previous.name]:
                raise ValueError("Invalid rollback checksum")
            subprocess.run([sys.executable, "-I", "-m", "pip", "--python", python,
                            "--disable-pip-version-check", "--no-input", "install", "--no-index",
                            "--no-deps", "--no-cache-dir", previous], check=True, cwd=tmp)
            rollback = subprocess.run([python, "-I", "-B", "-X", "utf8", "-c", """
import dpgs as d, dpgs.dpgs as inner, inspect
assert d.__version__ == '2.3.1.1rc3' and not hasattr(d, 'get_plot_capabilities')
assert 'replace_tail' not in inspect.signature(inner.append_series_data).parameters
d.create_context()
try:
    b = d.add_series_buffer(2)
    d.append_series_data(b, [[1], [2]])
    assert d.read_series_data(b) == [[1], [2]]
finally:
    d.destroy_context()
print(d.__version__, inner.__file__)
"""], check=True, capture_output=True, encoding="utf-8", cwd=tmp)
            report.update(rollback=rollback.stdout.strip(), previous_sha256=checksum)
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(report["log"])
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
