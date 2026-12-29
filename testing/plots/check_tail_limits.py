"""T15. Seed native counters near UINT64_MAX in a disposable source export.

Run in the same MSVC environment as scripts/lines/build.py. Neither test hooks
nor a second version of the wheel are installed or included in the release.
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/lines"))
from build import export, GENERATOR, WORK, VERSION

PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import dpgs as d
d.create_context()
try:
    top = 2**64 - 1
    ring = d.add_series_buffer(2)
    d.append_series_data(ring, [[1], [1]])
    assert d.get_series_buffer_info(ring)["next_index"] == top
    d.append_series_data(ring, [[2], [2]], replace_tail=1)
    assert d.read_series_data(ring) == [[2], [2]]
    assert d.get_series_buffer_info(ring)["next_index"] == top
    def unchanged(ring, exc, columns, replace):
        def read():
            return d.read_series_data(ring), d.get_series_buffer_info(ring), d.dpgs._plot("stream","accepted",ring)
        old = read()
        try:
            d.append_series_data(ring, columns, replace_tail=replace)
        except exc:
            assert read() == old
        else:
            raise AssertionError("Unexpected write")
    unchanged(ring, ValueError, [[3], [3]], 0)
    unchanged(ring, ValueError, [[3, 4], [3, 4]], 1)
    ring = d.add_series_buffer(3)
    d.append_series_data(ring, [[1], [1]], expected_revision=top - 1)
    assert d.get_series_buffer_info(ring)["revision"] == top
    unchanged(ring, RuntimeError, [[4], [4]], 1)
    assert d.append_series_data(ring, [[], []])["revision"] == top
    ring = d.add_series_buffer(4)
    d.append_series_data(ring, [[1], [1]])
    unchanged(ring, MemoryError, [[2], [2]], 1)
    print("T15 index limit, revision limit and failure before commit passed")
finally:
    d.destroy_context()
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    WORK.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=WORK, prefix="limit-check-") as name:
        dest = Path(name)
        export(dest, False, WORK / "deps-git")
        source = dest / "src/plots/stream.cpp"
        text = source.read_text(encoding="utf-8")
        # Only seed, then use the real public calls and production arithmetic.
        seeds = {
            "    ring->id = id;": """    if (capacity == 2) ring->next = maxIndex - 1;
    if (capacity == 3) ring->revision = maxIndex - 1;
    ring->id = id;""",
            '    field("revision", revision);': """    if (replace && ring->capacity == 4) throw std::bad_alloc();
    field("revision", revision);""",
        }
        for marker, replacement in seeds.items():
            if text.count(marker) != 1:
                raise RuntimeError(f"Missing test injection point {marker}")
            text = text.replace(marker, replacement)
        source.write_text(text, encoding="utf-8")
        subprocess.run(["cmake", "-S", dest, "-B", dest / "obj", "-G", "Ninja",
                        "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
                        "-DMVDIST_ONLY=ON", f"-DMVDPG_VERSION={VERSION}",
                        f"-DMV_PY_VERSION=3.{sys.version_info.minor}", f"-DPython_ROOT_DIR={sys.base_prefix}"],
                       check=True)
        subprocess.run(["cmake", "--build", dest / "obj", "--parallel", str(args.jobs)], check=True)
        subprocess.run([sys.executable, "-I", GENERATOR, dest], check=True)
        package = dest / "dpgs"
        package.mkdir()
        shutil.copyfile(dest / "dearpygui/dearpygui.py", package / "dpgs.py")
        shutil.copyfile(dest / "cmake-build-local/DearPyGui/_dearpygui.pyd", package / "_dearpygui.pyd")
        (package / "__init__.py").write_text("from .dpgs import *\n", encoding="utf-8")
        subprocess.run([sys.executable, "-I", "-B", "-X", "faulthandler", "-c", PROBE, dest], check=True)


if __name__ == "__main__":
    main()
