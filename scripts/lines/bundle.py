"""Assemble the private test kit from matching local builds and evidence."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "build/lines"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(source):
    docs = ROOT / "docs/lines"
    dest = ROOT / "dist/lines"
    html = dest / "DPG-LINE-01.html"
    subprocess.run(["pandoc", "-f", "gfm", "--standalone", "--embed-resources",
                    "--toc", "--toc-depth=2", "--no-highlight", "--css=style.css",
                    "-M", "lang=ru", "-M", "pagetitle=DPG-LINE-01",
                    "README.md", "TESTING.md", "DELIVERY.md", "-o", html],
                   cwd=docs, check=True)
    if "data:image/png;base64" not in html.read_text("utf8"):
        raise ValueError("Missing embedded screenshot")
    paths = {}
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
        for path in (WORK/folder).iterdir():
            if path.is_file():
                paths["evidence/"+folder+"/"+path.name] = path
    for file in ("geometry.log", "reference.log", "api.log", "renderer.log", "regression.log",
                 "stock.log", "cycles-full.log", "pilot-summary.md", "final-summary.md",
                 "release310.log", "release313.log", "demo.json", "offline-build.log", "offline-check.json"):
        paths["evidence/"+file] = WORK/file
    for folder in ("dist/lines", "dist/baseline"):
        for path in (ROOT/folder).glob("*.whl*"):
            paths[path.relative_to(ROOT).as_posix()] = path
    for abi in ("310","313"):
        wheel = next(dest.glob(f"*cp{abi}*.whl"))
        with ZipFile(wheel) as z:
            assert z.testzip() is None
            assert digest((ROOT/"scripts/lines/integration.patch").read_bytes()) in z.read(
                "dearpygui-2.3.1+lines.1.dist-info/revision.txt").decode()
            if abi=="310":
                module = digest(z.read("dearpygui/_dearpygui.pyd"))
                runs = list((WORK/"final-pilot").glob("*.json"))
                assert len(runs)==12
                for run in runs:
                    data = json.loads(run.read_bytes())
                    if data["mode"] != "A":
                        assert data["sha256_pyd"] == module
        for flavor in ("plain","numpy"):
            path = WORK/f"check-{abi}-{flavor}.json"
            check = json.loads(path.read_bytes())
            assert check["passed"] and check["sha256"][wheel.name] == digest(wheel.read_bytes())
            paths["evidence/"+path.name] = path
    assert json.loads((WORK/"cycles-full.log").read_text().splitlines()[-1])["cycles"] == 100
    archive = dest/"DPG-LINE-01-win64.zip"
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
    parser.add_argument("source",type=Path,help="Clean patched CPython 3.10 source directory")
    build(parser.parse_args().source.resolve())
