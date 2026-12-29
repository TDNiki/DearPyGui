"""Build a Windows release from a pristine tagged source export plus our patch."""
import argparse
import base64
import csv
import hashlib
import io
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
BASE = "719d068967ace64eb9ff4171f2052a0799fd6c35"
# Keep the CPython import path stable. The fourth release component identifies
# the fork revision and sorts after the previous upstream+local builds.
VERSION = Path(__file__).with_name("dpgs-version.txt").read_text("ascii").strip()
WORK = ROOT / "build" / "lines"
GIT = ["git", "-c", f"safe.directory={ROOT.as_posix()}"]
PATCH = ROOT / "scripts/lines/integration.patch"
PLOT_PATCH = ROOT / "scripts/lines/plot.patch"
NAMESPACE_PATCH = ROOT / "scripts/lines/dpgs.patch"
DND_PATCH = ROOT / "scripts/lines/dnd.patch"
VIEWPORT_PATCH = ROOT / "scripts/lines/viewport.patch"
MODULES = ("src/lines", "src/plots", "src/dnd")
GENERATOR = ROOT / "scripts/lines/generate.py"


def git(*args):
    return subprocess.check_output([*GIT, *args], cwd=ROOT, text=True).strip()


def export(dest, baseline, deps):
    if git("rev-parse", "v2.3.1^{commit}") != BASE:
        raise RuntimeError("Unexpected v2.3.1 tag")
    with tempfile.TemporaryFile() as output:
        subprocess.run([*GIT, "archive", BASE], cwd=ROOT, stdout=output, check=True)
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            archive.extractall(dest, filter="data") if hasattr(tarfile, "data_filter") else archive.extractall(dest)
    for name in ("imgui", "implot", "freetype"):
        rel = f"thirdparty/{name}"
        rev = git("rev-parse", f"{BASE}:{rel}")
        src = deps / name
        if not (src / ".git").exists():
            url = git("config", "-f", dest / ".gitmodules", "--get", f"submodule.{rel}.url")
            git("init", "-q", src)
            try:
                git("-C", src, "fetch", "--depth=1", "--no-tags", url, rev)
            except subprocess.CalledProcessError:
                if name != "freetype":
                    raise
                git("-C", src, "fetch", "--depth=1", "--no-tags",
                    "https://github.com/freetype/freetype.git", rev)
            git("-C", src, "checkout", "--detach", rev)
        if git("-C", src, "rev-parse", "HEAD") != rev:
            raise RuntimeError(f"Incorrect dependency {name}: expected {rev}")
        # Export only tracked bytes, including when a local submodule is dirty.
        with tempfile.TemporaryFile() as out:
            subprocess.run([*GIT, "-C", src, "archive", rev], stdout=out, check=True)
            out.seek(0)
            with tarfile.open(fileobj=out) as archive:
                if hasattr(tarfile, "data_filter"):
                    archive.extractall(dest / rel, filter="data")
                else:
                    archive.extractall(dest / rel)
    if not baseline:
        git("apply", "--ignore-space-change", "--directory", dest.relative_to(ROOT).as_posix(), PATCH)
        git("apply", "--ignore-space-change", "--directory", dest.relative_to(ROOT).as_posix(), PLOT_PATCH)
        git("apply", "--ignore-space-change", "--directory", dest.relative_to(ROOT).as_posix(), NAMESPACE_PATCH)
        git("apply", "--ignore-space-change", "--directory", dest.relative_to(ROOT).as_posix(), DND_PATCH)
        git("apply", "--ignore-space-change", "--directory", dest.relative_to(ROOT).as_posix(), VIEWPORT_PATCH)
        for directory in MODULES:
            shutil.copytree(ROOT / directory, dest / directory, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def wheel(src, binary, abi, baseline=False):
    """Package the upstream Python modules and the compiled extension (PEP 427)."""
    version = "2.3.1" if baseline else VERSION
    tag = f"cp{abi}-cp{abi}-win_amd64"
    output = ROOT / "dist" / ("baseline" if baseline else "dpgs")
    output.mkdir(exist_ok=True, parents=True)
    package = "dearpygui" if baseline else "dpgs"
    target = output / f"{package}-{version}-{tag}.whl"
    info = f"{package}-{version}.dist-info"
    files = {}
    for name in ("dearpygui.py", "_dearpygui.pyi", "demo.py", "experimental.py", "type_info.py"):
        # Only the public package changes. Preserve the private extension's
        # PyInit symbol and the upstream source layout for the baseline build.
        installed = package + ".py" if name == "dearpygui.py" else name
        files[f"{package}/{installed}"] = (src / "dearpygui" / name).read_bytes()
    files[f"{package}/_dearpygui.pyd"] = binary.read_bytes()
    init = f"__version__ = '{version}'\n"
    if not baseline:
        files[f"{package}/py.typed"] = b""
        init += "from .dpgs import *\n"
    files[f"{package}/__init__.py"] = init.encode()
    project = "Dear PyGui" if baseline else "dpgs (Dear PyGui fork)"
    generator = "dpg-lines" if baseline else "dpgs"
    files[f"{info}/METADATA"] = (
        f"Metadata-Version: 2.1\nName: {package}\nVersion: {version}\n"
        f"Summary: {project} for Windows x64\nLicense: MIT\nRequires-Python: >=3.10\n\n"
        "Portions of this software are copyright (c) 2019 The FreeType Project (www.freetype.org). "
        "All rights reserved.\n").encode()
    files[f"{info}/WHEEL"] = (
        f"Wheel-Version: 1.0\nGenerator: {generator}\nRoot-Is-Purelib: false\nTag: {tag}\n").encode()
    files[f"{info}/licenses/LICENSE"] = (src / "LICENSE").read_bytes()
    for path in (src / "thirdparty").glob("*/LICENSE*"):
        files[f"{info}/licenses/{path.parent.name}-{path.name}"] = path.read_bytes()
    files[f"{info}/licenses/FreeType-FTL.txt"] = (src / "thirdparty/freetype/docs/FTL.TXT").read_bytes()
    for path in (src / "thirdparty/stb").glob("*.h"):
        text = path.read_bytes()
        start = text.rfind(b"ALTERNATIVE A")
        if start >= 0:
            files[f"{info}/licenses/{path.name}.txt"] = text[start:]
    revision = [f"package {version}", f"DPG {BASE}", f"ABI {tag}"]
    for dependency in ("imgui", "implot", "freetype"):
        revision.append(dependency + " " + git("rev-parse", f"{BASE}:thirdparty/{dependency}"))
    if not baseline:
        revision.extend(["line_style API 1", "plot API 0 (release candidate)", "file_drop API 0 (release candidate)"])
        for path in (PATCH, PLOT_PATCH, NAMESPACE_PATCH, DND_PATCH, VIEWPORT_PATCH, GENERATOR):
            revision.append(f"{path.name} SHA256 {hashlib.sha256(path.read_bytes()).hexdigest()}")
        for folder in MODULES:
            for path in sorted((src / folder).iterdir()):
                if path.is_file():
                    stamp = hashlib.sha256(path.read_bytes()).hexdigest()
                    revision.append(f"{folder}/{path.name} SHA256 {stamp}")
        for name in ("dpgs.py", "_dearpygui.pyi", "type_info.py", "_dearpygui.pyd"):
            revision.append(f"{name} SHA256 " + hashlib.sha256(files[package + "/" + name]).hexdigest())
    files[f"{info}/revision.txt"] = ("\n".join(revision)+"\n").encode()
    record = io.StringIO()
    writer = csv.writer(record)
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        writer.writerow([name, "sha256=" + digest, len(data)])
    writer.writerow([f"{info}/RECORD", "", ""])
    files[f"{info}/RECORD"] = record.getvalue().encode()
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    result = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".whl.sha256").write_text(f"{result}  {target.name}\n", encoding="ascii")
    with zipfile.ZipFile(target) as packed:
        for name in ("dearpygui.py", "_dearpygui.pyi", "type_info.py"):
            installed = package + ".py" if name == "dearpygui.py" else name
            if packed.read(f"{package}/{installed}") != (src / "dearpygui" / name).read_bytes():
                raise RuntimeError(f"Generated binding mismatch: {name}")
    print(target, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--deps", type=Path, default=WORK / "deps-git")
    parser.add_argument("--source", type=Path, help="Build from an already patched source export")
    parser.add_argument("--jobs", type=int, default=6)
    args = parser.parse_args()
    if (sys.platform != "win32" or sys.maxsize < 2**32 or platform.machine().lower() != "amd64"
            or sys.implementation.name != "cpython" or not (3, 10) <= sys.version_info[:2] <= (3, 14)
            or "t" in getattr(sys, "abiflags", "")):
        parser.error("Use standard CPython 3.10 through 3.14 for Windows x64")
    if not all(shutil.which(x) for x in ["cmake", "cl", "ninja", "fxc"]):
        parser.error("Use the VS x64 developer prompt with CMake, Ninja, MSVC and Windows SDK")
    WORK.mkdir(exist_ok=True, parents=True)
    abi = f"3{sys.version_info.minor}"
    dest = Path(tempfile.mkdtemp(dir=WORK, prefix=f"cp{abi}-"))
    print("Source export:", dest, flush=True)
    if args.source:
        if args.baseline or not (args.source / "src/lines/lines.hlsl").is_file():
            parser.error("--source requires a patched DPG-LINE-01 export")
        shutil.copytree(args.source, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns(
            ".git", "build", "dist", "obj", "cmake-build-local", "__pycache__"))
    else:
        export(dest, args.baseline, args.deps.resolve())
    version = "2.3.1" if args.baseline else VERSION
    subprocess.run(["cmake", "-S", dest, "-B", dest / "obj", "-G", "Ninja",
                    "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5",
                    "-DMVDIST_ONLY=ON", f"-DMVDPG_VERSION={version}",
                    f"-DMV_PY_VERSION=3.{sys.version_info.minor}", f"-DPython_ROOT_DIR={sys.base_prefix}"],
                   check=True)
    subprocess.run(["cmake", "--build", dest / "obj", "--parallel", str(args.jobs)], check=True)
    if not args.baseline:
        subprocess.run([sys.executable, "-I", GENERATOR, dest], check=True)
    wheel(dest, dest / "cmake-build-local/DearPyGui/_dearpygui.pyd", abi, args.baseline)


if __name__ == "__main__":
    main()
