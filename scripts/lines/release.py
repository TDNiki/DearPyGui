"""Validate the Windows wheel set and generate a pinned pip requirements file."""
import argparse
import hashlib
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from build import VERSION


TAG = "v" + VERSION.replace("+", "-")


def prepare(folder, repository, tag):
    if tag != TAG:
        raise ValueError(f"Expected tag {TAG}, got {tag}")
    base = f"https://github.com/{repository}/releases/download/{tag}"
    requirements = ["--no-index", "--require-hashes"]
    checksums = []
    wheels = []
    for minor in range(10, 15):
        abi = f"cp3{minor}"
        name = f"dearpygui-{VERSION}-{abi}-{abi}-win_amd64.whl"
        wheel = folder / name
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        line = f"{digest}  {name}"
        if (folder / (name + ".sha256")).read_text(encoding="ascii").strip() != line:
            raise ValueError(f"Checksum mismatch: {name}")
        checksums.append(line)
        wheels.append(wheel)
        requirements.append(
            f'dearpygui @ {base}/{quote(name)} ; python_version == "3.{minor}" --hash=sha256:{digest}'
        )
    with ZipFile(folder / f"DearPyGui-{tag}-win64.zip", "w") as archive:
        for wheel in wheels:
            archive.write(wheel, wheel.name)
        hashes = " ".join("--hash=sha256:" + line.split()[0] for line in checksums)
        archive.writestr("offline.txt", "--no-index\n--find-links .\n--require-hashes\n"
                         f"dearpygui=={VERSION} {hashes}\n")
    (folder / "requirements.txt").write_text("\n".join(requirements) + "\n", encoding="ascii")
    (folder / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii")
    (folder / "notes.md").write_text(
        f"Dear PyGui {VERSION} with line styles (API 1). Windows x64, standard CPython 3.10-3.14. "
        "Use a fresh virtual environment. Requires Visual C++ Runtime x64 and Direct3D 11.\n\n"
        f"```powershell\npython -m pip install -r {base}/requirements.txt\n"
        "python -c \"import dearpygui.dearpygui as d; print(d.get_line_style_api_version())\"\n```\n"
        "\nOffline: extract the win64 ZIP and run `python -m pip install -r offline.txt` in that folder.\n",
        encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repository", default="TDNiki/DearPyGui")
    parser.add_argument("--tag", default=TAG)
    args = parser.parse_args()
    prepare(args.folder, args.repository, args.tag)
