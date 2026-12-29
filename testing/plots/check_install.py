"""Check offline installation, demo and rollback without touching the caller's environment."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
CHECK = r"""
import ctypes, hashlib, importlib.metadata, runpy, sys, zipfile
from pathlib import Path
ctypes.windll.kernel32.SetErrorMode(3)
from importlib import import_module
wheel, demo = map(Path, sys.argv[1:])
name = wheel.name.split("-")[0]
d = import_module(name + "." + name)
native = import_module(name + "._dearpygui")
version = importlib.metadata.version(name)
assert version == wheel.name.split("-")[1] and d.get_line_style_api_version() == 1
with zipfile.ZipFile(wheel) as package:
    for module in (native, d):
        path = Path(module.__file__).resolve()
        assert path.is_relative_to(Path(sys.prefix).resolve())
        assert path.read_bytes() == package.read(name + "/" + path.name)
if version.endswith("lines.3"):
    assert not hasattr(d, "add_series_buffer")
    example = runpy.run_path(str(demo))
    d.create_context()
    try:
        d.create_viewport(title="Line style compatibility", width=980, height=620)
        window, update = example["build"]()
        d.setup_dearpygui()
        d.show_viewport()
        d.set_primary_window(window, True)
        for i in range(5):
            d.render_dearpygui_frame()
            update()
    finally:
        d.destroy_context()
else:
    assert d.get_plot_api_version() == 0
    runpy.run_path(str(demo))["run"](frames=5)
print(version, hashlib.sha256(wheel.read_bytes()).hexdigest(), demo.name, "OK")
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("previous_wheel", type=Path)
    args = parser.parse_args()
    old = args.previous_wheel.resolve()
    if old.with_suffix(".whl.sha256").read_text().split() != [hashlib.sha256(old.read_bytes()).hexdigest(), old.name]:
        raise ValueError(f"Bad rollback checksum for {old.name}")
    with tempfile.TemporaryDirectory(prefix="plots-install-") as folder:
        path = Path(folder)
        # Extract just the verified manifest and the current interpreter's wheel.
        with zipfile.ZipFile(args.archive) as z:
            abi = "cp3" + str(sys.version_info.minor)
            (wheel,) = [name for name in z.namelist() if name.endswith(f"-{abi}-{abi}-win_amd64.whl")]
            z.extract("offline.txt", folder)
            candidate = Path(z.extract(wheel, folder))
            phase_demo = Path(z.extract("phase_demo.py", folder)) if "phase_demo.py" in z.namelist() else None
        python = path / "env/Scripts/python.exe"

        def run(*cmd):
            subprocess.run(cmd, check=True, cwd=path, timeout=100)

        run(sys.executable, "-I", "-m", "venv", "--without-pip", "env")
        pip = [sys.executable, "-I", "-m", "pip", "--python", python, "--disable-pip-version-check",
               "install", "--no-input", "--no-cache-dir", "--no-index", "--no-deps"]
        run(*pip, "-r", "offline.txt")
        probe = [python, "-I", "-B", "-X", "faulthandler", "-c", CHECK]
        run(*probe, candidate, ROOT / "testing/plots/demo.py")
        if phase_demo:
            run(*probe, candidate, phase_demo)
        # The fork is a separate distribution. Remove it before exercising the
        # previous example so a lingering import cannot hide a broken rollback.
        run(sys.executable, "-I", "-m", "pip", "--python", python,
            "--disable-pip-version-check", "uninstall", "--yes", "dpgs")
        run(*pip, "--force-reinstall", old)
        run(*probe, old, ROOT / ("testing/lines/demo.py" if old.name.split("-")[1].endswith("lines.3")
                                 else "testing/plots/demo.py"))


if __name__ == "__main__":
    main()
