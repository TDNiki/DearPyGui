"""Verify the offline kit in an isolated venv. Run once per CPython version."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = (ROOT / "scripts/lines/dpgs-version.txt").read_text("ascii").strip()
TAG = "dpgs-v"+VERSION
ABI = "cp3"+str(sys.version_info.minor)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(folder):
    archive = folder / (TAG+"-win64.zip")
    wanted = {f"dpgs-{VERSION}-cp3{n}-cp3{n}-win_amd64.whl" for n in range(10,15)}
    hashes = {}
    for line in (folder / "SHA256SUMS").read_text("ascii").splitlines():
        sha, name = line.split()
        if name in hashes or name not in wanted | {"requirements.txt",archive.name}:
            raise ValueError(f"Unexpected manifest entry {name}")
        hashes[name] = sha
        if digest(folder/name) != sha:
            raise ValueError(f"Invalid digest for {name}")
    if set(hashes) != wanted | {"requirements.txt",archive.name}:
        raise ValueError("Incomplete manifest")
    online = (folder/"requirements.txt").read_text("ascii")
    with zipfile.ZipFile(archive) as kit:
        entries = wanted | {"offline.txt","demo.py","README.md"}
        if set(kit.namelist()) != entries or len(kit.namelist()) != len(entries) or kit.testzip():
            raise ValueError("Invalid archive")
        offline = kit.read("offline.txt").decode("ascii")
        if not offline.startswith("--no-index\n--find-links .\n--require-hashes\n"):
            raise ValueError("Offline install must require hashes and use only the local folder")
        for name in sorted(wanted):
            if kit.read(name) != (folder/name).read_bytes() or hashes[name] not in offline:
                raise ValueError(f"Wrong offline wheel or digest for {name}")
            if not any(name in line and hashes[name] in line for line in online.splitlines()):
                raise ValueError(f"Missing URL or digest for {name}")
            with zipfile.ZipFile(folder/name) as wheel:
                roots = {n.split("/")[0] for n in wheel.namelist()}
                if roots != {"dpgs",f"dpgs-{VERSION}.dist-info"} or wheel.testzip():
                    raise ValueError(f"Unexpected wheel content: {name}")
                revision = wheel.read(f"dpgs-{VERSION}.dist-info/revision.txt").decode("utf8")
                if "file_drop API 0 (release candidate)" not in revision:
                    raise ValueError("Expected preview API")
                for path in (ROOT / "src/dnd").iterdir():
                    if path.is_file() and f"src/dnd/{path.name} SHA256 {digest(path)}" not in revision:
                        raise ValueError(f"Source mismatch: {path.name}")
                header = "src/lines/viewport_device.h"
                if f"{header} SHA256 {digest(ROOT/header)}" not in revision:
                    raise ValueError(f"Source mismatch: {header}")
                for item in ("dnd.patch","viewport.patch","generate.py"):
                    if f"{item} SHA256 {digest(ROOT/'scripts/lines'/item)}" not in revision:
                        raise ValueError(f"Build input mismatch: {item}")
        for doc in ("README.md","demo.py"):
            if kit.read(doc) != (ROOT/"docs/dnd"/doc).read_bytes():
                raise ValueError(f"Guide mismatch: {doc}")
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, default=ROOT/"dist"/TAG)
    parser.add_argument("--left", action="store_true", help="Also test a second monitor at x=-1470")
    parser.add_argument("--full", action="store_true", help="Include 100 contexts, 1000 toggles and a one-hour soak")
    parser.add_argument("--explorer", action="store_true", help="Open the interactive examples after verification")
    parser.add_argument("--check-only", action="store_true", help="Validate manifests and source revisions only")
    args = parser.parse_args()
    folder = args.kit.resolve()
    hashes = validate(folder)
    print("Validated all five wheels, SHA256SUMS, requirements, offline ZIP and source revisions.", flush=True)
    if args.check_only:
        return
    if sys.platform != "win32" or sys.maxsize < 2**32 or sys.version_info.minor not in range(10,15):
        parser.error("Use a Windows x64 CPython 3.10 to 3.14 interpreter")
    wheel = folder/f"dpgs-{VERSION}-{ABI}-{ABI}-win_amd64.whl"
    out = ROOT/"local-docs/reports/dnd"/(datetime.now().strftime("%Y%m%d-%H%M%S-")+ABI)
    out.mkdir(exist_ok=False, parents=True)
    print("Results:", out, flush=True)
    report = dict(python=sys.version, wheel=wheel.name, sha256=hashes[wheel.name], checks={},
                  full=args.full, explorer="manual verification required")
    with tempfile.TemporaryDirectory(dir=out, prefix="work-") as work:
        base = Path(work)
        py = base/"env/Scripts/python.exe"
        env = dict(os.environ,DPGS_DND_TEST_DIR=str(base),DPGS_DND_SOURCE=str(base/"source.dll"),
                   DPGS_DND_VISIBLE="1")
        def run(key, *cmd, timeout=600):
            print(key, flush=True)
            with (out/(key+".log")).open("wb") as stream:
                proc = subprocess.run(cmd, env=env, cwd=ROOT, timeout=timeout, stdout=stream, stderr=subprocess.STDOUT)
            report["checks"][key] = proc.returncode
            (out/"run.json").write_text(json.dumps(report,indent=2),"utf8")
            if proc.returncode:
                raise SystemExit(f"{key} failed. See {out/(key+'.log')}")

        def test(key, script, *opts, timeout=600):
            run(key, py, "-B", "-X", "faulthandler", "-X", "utf8", "-u", ROOT/"testing/dnd"/script,
                *opts, timeout=timeout)

        run("native", ROOT/"testing/dnd/build_tests.cmd")
        run("venv", sys.executable, "-I", "-m", "venv", "--without-pip", base/"env")
        run("install", sys.executable, "-I", "-m", "pip", "--python", py, "--disable-pip-version-check",
            "install", "--no-index", "--no-deps", wheel)
        run("import", py, "-I", "-c",
            "import dpgs as d, hashlib; from pathlib import Path; "
            "assert d.get_file_drop_api_version()==0; "
            "print(d.__version__,hashlib.sha256(Path(d.internal_dpg.__file__).read_bytes()).hexdigest())")
        for script in ("test_config","test_windows","test_compatibility","test_viewport"):
            test(script,script+".py")
        test("delivery", "delivery.py", "--out", out/"delivery")
        test("display","display.py","--out",out,*(["--left"] if args.left else []))
        test("active","bench.py","--visible","--out",out)
        test("slow","bench.py","--visible","--slow","--out",out)
        if args.full:
            test("cycles","cycles.py","--out",out/"cycles.json",timeout=1800)
            test("soak","bench.py","--visible","--soak","3600","--out",out,timeout=3900)
        if args.explorer:
            for opts in ([],["--manual"],["--feedback"],["--feedback","--manual"]):
                print("Explorer demo",*opts,flush=True)
                subprocess.run([py,"-I",ROOT/"docs/dnd/demo.py",*opts],env=env,check=True)
    print("Automated checks passed. Verify occlusion, timing and manual cases separately.")


if __name__ == "__main__":
    main()
