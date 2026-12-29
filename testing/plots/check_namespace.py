"""Verify independent installation, imports and removal of dpgs and Dear PyGui."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

PROBE = r"""
import ctypes
from importlib import import_module, metadata, util
from pathlib import Path
import sys
ctypes.windll.kernel32.SetErrorMode(3)
packages = sys.argv[1:]
apis = {}
for name in packages:
    package = import_module(name)
    api = import_module(name + "." + name)
    native = import_module(name + "._dearpygui")
    for module in (package, api, native):
        location = Path(module.__file__).resolve()
        assert location.is_relative_to(Path(sys.prefix).resolve())
        assert location.parent.name == name
    assert package.__version__ == metadata.version(name)
    assert api.internal_dpg is native
    if name == "dpgs":
        assert package.create_context is api.create_context
        assert import_module("dpgs.demo").dpg is api
        assert import_module("dpgs.experimental").internal_dpg is native
    apis[name] = api
for removed in {"dpgs", "dearpygui"} - set(packages):
    assert util.find_spec(removed) is None
if len(apis) == 2:
    assert apis["dpgs"].internal_dpg is not apis["dearpygui"].internal_dpg
# Exercise both initializers without creating any operating-system windows.
for name, api in apis.items():
    api.create_context()
    try:
        w = api.add_window()
        assert api.does_item_exist(w)
        if name == "dpgs":
            ring = api.add_series_buffer(2)
            api.append_series_data(ring, [[1.0], [2.0]])
            assert api.read_series_data(ring) == [[1.0], [2.0]]
    finally:
        api.destroy_context()
print("OK", *packages)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fork", type=Path)
    parser.add_argument("original", type=Path)
    args = parser.parse_args()
    packages = {"dpgs": args.fork.resolve(), "dearpygui": args.original.resolve()}
    for name, wheel in packages.items():
        if not wheel.is_file() or not wheel.name.startswith(name + "-"):
            parser.error(f"Expected a local wheel for {name}")
    with tempfile.TemporaryDirectory(prefix="dpgs-namespace-") as folder:
        def run(*cmd):
            subprocess.run(cmd, check=True, cwd=folder, timeout=90)

        run(sys.executable, "-I", "-m", "venv", "--without-pip", "env")
        python = Path(folder) / "env/Scripts/python.exe"
        pip = [sys.executable, "-I", "-m", "pip", "--python", python,
               "--disable-pip-version-check", "--no-input", "-q"]
        probe = [python, "-I", "-B", "-X", "faulthandler", "-c", PROBE]
        for first, second in [("dearpygui", "dpgs"), ("dpgs", "dearpygui")]:
            run(*pip, "install", "--no-index", "--no-deps", packages[first], packages[second])
            run(*probe, first, second)
            run(*pip, "uninstall", "--yes", second)
            run(*probe, first)
            run(*pip, "uninstall", "--yes", first)


if __name__ == "__main__":
    main()
