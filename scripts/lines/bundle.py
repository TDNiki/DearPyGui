"""Assemble the private test kit from matching local builds and evidence."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED
from build import VERSION

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "build/lines"
EVIDENCE = ROOT / "local-docs/reports/lines"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def retest_kit():
    # Offline runner and binary wheels only, independent of historical pilot logs.
    files={}
    for pattern in ("LICENSE","Run_Full_Tests.bat","Run_Render_Retest.bat","testing/lines/*.py",
                    "testing/lines/geometry_test.cpp","src/lines/geometry.h",
                    "docs/lines/RUN_TESTS.md","scripts/lines/dpgs-version.txt"):
        for path in ROOT.glob(pattern):
            files[path.relative_to(ROOT).as_posix()]=path
    files["source/testing/simple_tests.py"]=WORK/"baseline/testing/simple_tests.py"
    for abi in ("310","313"):
        name=f"numpy-2.2.6-cp{abi}-cp{abi}-win_amd64.whl"
        files["deps/"+name]=WORK/"deps"/name
    for folder,version,abi in (("dpgs",VERSION,"310"),("dpgs",VERSION,"313"),
                               ("lines","2.3.1+lines.2","310"),("baseline","2.3.1","310")):
        package="dpgs" if folder=="dpgs" else "dearpygui"
        path=ROOT/"dist"/folder/f"{package}-{version}-cp{abi}-cp{abi}-win_amd64.whl"
        sidecar=path.with_suffix(".whl.sha256")
        if digest(path.read_bytes())!=sidecar.read_text("ascii").split()[0]:
            raise ValueError(f"Incorrect SHA-256: {path.name}")
        with ZipFile(path) as wheel:
            if wheel.testzip():
                raise ValueError(f"Corrupted wheel: {path.name}")
            if version==VERSION:
                manifest=wheel.read(f"dpgs-{version}.dist-info/revision.txt").decode()
                for source in [*(ROOT/"src/lines").iterdir(),ROOT/"scripts/lines/integration.patch"]:
                    if source.is_file() and digest(source.read_bytes()) not in manifest:
                        raise ValueError(f"Stale {path.name}: {source.name}")
        for item in (path,sidecar):
            files[item.relative_to(ROOT).as_posix()]=item
    out=ROOT/"dist/dpgs"/f"dpgs-v{VERSION}-retest-win64.zip"
    sums=[]
    with ZipFile(out,"w",compression=ZIP_DEFLATED,compresslevel=5) as z:
        for name,path in sorted(files.items()):
            contents=path.read_bytes()
            z.writestr(name,contents)
            sums.append(f"{digest(contents)}  {name}\n")
        z.writestr("SHA256SUMS.txt","".join(sums))
    with ZipFile(out) as z:
        for row in z.read("SHA256SUMS.txt").decode().splitlines():
            sha,name=row.split("  ",1)
            if digest(z.read(name))!=sha:
                raise ValueError(f"Corrupt kit: {name}")
    checksum=digest(out.read_bytes())
    out.with_suffix(".zip.sha256").write_text(f"{checksum}  {out.name}\n","ascii")
    print(f"{out}: {len(files)} verified files, SHA256 {checksum}")


def build(source):
    docs = ROOT / "local-docs/lines"
    dest = ROOT / "dist/dpgs"
    html = docs / "DPG-LINE-01.html"
    subprocess.run(["pandoc", "-f", "gfm", "--standalone", "--embed-resources",
                    "--toc", "--toc-depth=2", "--no-highlight", "--css=style.css",
                    "-M", "lang=ru", "-M", "pagetitle=DPG-LINE-01",
                    "README.md", "TESTING.md", "DELIVERY.md", "-o", html],
                   cwd=docs, check=True)
    if "data:image/png;base64" not in html.read_text("utf8"):
        raise ValueError("Missing embedded screenshot")
    paths = {name: ROOT/name for name in ("Run_Full_Tests.bat","Run_Render_Retest.bat")}
    for path in (ROOT/"dist/lines").glob("dearpygui-2.3.1+lines.2-cp310-*.whl*"):
        paths[path.relative_to(ROOT).as_posix()] = path
    for folder in ("scripts/lines", "testing/lines", "src/lines", "docs/lines"):
        for path in (ROOT/folder).iterdir():
            if path.is_file():
                paths[path.relative_to(ROOT).as_posix()] = path
    paths[html.name] = html
    for path in source.rglob("*"):
        rel = path.relative_to(source)
        if path.is_file() and not set(rel.parts).intersection({".git", "obj", "cmake-build-local", "__pycache__"}):
            paths["source/"+rel.as_posix()] = path
    for path in (ROOT/"src/lines").iterdir():
        if path.is_file() and path.read_bytes() != (source/"src/lines"/path.name).read_bytes():
            raise ValueError(f"Stale source export: {path.name}")
    for folder in ("pilot", "final-pilot", "images"):
        for path in ((EVIDENCE if folder!="images" else WORK)/folder).iterdir():
            if path.is_file():
                paths["evidence/"+folder+"/"+path.name] = path
    for file in ("geometry.log", "reference.log", "api.log", "renderer.log", "regression.log",
                 "stock.log", "cycles-full.log", "pilot-summary.md", "final-summary.md",
                 "release310.log", "release313.log", "demo.json", "offline-build.log", "offline-check.json"):
        paths["evidence/"+file] = (EVIDENCE if file.endswith((".json", ".md")) else WORK)/file
    for folder, package, version in (("dist/dpgs", "dpgs", VERSION), ("dist/baseline", "dearpygui", "2.3.1")):
        for path in (ROOT/folder).glob(f"{package}-{version}-*.whl*"):
            paths[path.relative_to(ROOT).as_posix()] = path
    for abi in ("310","313"):
        wheel = dest/f"dpgs-{VERSION}-cp{abi}-cp{abi}-win_amd64.whl"
        with ZipFile(wheel) as z:
            assert z.testzip() is None
            assert digest((ROOT/"scripts/lines/integration.patch").read_bytes()) in z.read(
                f"dpgs-{VERSION}.dist-info/revision.txt").decode()
            if abi=="310":
                module = digest(z.read("dpgs/_dearpygui.pyd"))
                runs = list((EVIDENCE/"final-pilot").glob("*.json"))
                assert len(runs)==12
                for run in runs:
                    data = json.loads(run.read_bytes())
                    if data["mode"] != "A":
                        assert data["sha256_pyd"] == module
        for flavor in ("plain","numpy"):
            path = EVIDENCE/f"check-{abi}-{flavor}.json"
            check = json.loads(path.read_bytes())
            assert check["passed"] and check["sha256"][wheel.name] == digest(wheel.read_bytes())
            paths["evidence/"+path.name] = path
    assert json.loads((WORK/"cycles-full.log").read_text().splitlines()[-1])["cycles"] == 100
    archive = dest/f"dpgs-v{VERSION}-evidence-win64.zip"
    sums = []
    with ZipFile(archive,"w",compression=ZIP_DEFLATED,compresslevel=5) as z:
        for name,path in sorted(paths.items()):
            data = path.read_bytes()
            if name.startswith("evidence/") and path.suffix==".json" and "executable" in json.loads(data):
                report = json.loads(data)
                report.pop("executable", None)
                data = json.dumps(report,indent=2).encode()
            if name.startswith("evidence/") and path.suffix==".log":
                data = data.replace(str(ROOT).encode(), b"<PROJECT>")
            z.writestr(name,data)
            sums.append(f"{digest(data)}  {name}\n")
        z.writestr("SHA256SUMS.txt","".join(sums))
    with ZipFile(archive) as z:
        assert len(z.namelist()) == len(paths)+1
        for line in z.read("SHA256SUMS.txt").decode().splitlines():
            sha,name = line.split("  ",1)
            assert sha==digest(z.read(name)),name
    checksum = digest(archive.read_bytes())
    archive.with_suffix(".zip.sha256").write_text(f"{checksum}  {archive.name}\n","ascii")
    print(f"{archive}: {len(paths)} verified files, SHA256 {checksum}")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retest",action="store_true",help="Assemble the offline comparison kit")
    parser.add_argument("source",nargs="?",type=Path,help="Clean patched CPython 3.10 source directory")
    args=parser.parse_args()
    if args.retest:
        retest_kit()
    elif args.source:
        build(args.source.resolve())
    else:
        parser.error("Pass source or --retest")
