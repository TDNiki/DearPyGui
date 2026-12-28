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
    bundle = folder / f"DearPyGui-{tag}-win64.zip"
    with ZipFile(bundle, "w") as archive:
        for wheel in wheels:
            archive.write(wheel, wheel.name)
        hashes = " ".join("--hash=sha256:" + line.split()[0] for line in checksums)
        archive.writestr("offline.txt", "--no-index\n--find-links .\n--require-hashes\n"
                         f"dearpygui=={VERSION} {hashes}\n")
    # Check the offline distribution against the exact bytes verified above.
    with ZipFile(bundle) as archive:
        for wheel in wheels:
            if archive.read(wheel.name) != wheel.read_bytes():
                raise ValueError(f"Corrupt wheel inside {bundle.name}: {wheel.name}")
    online = folder / "requirements.txt"
    online.write_text("\n".join(requirements) + "\n", encoding="ascii", newline="\n")
    for path in (online, bundle):
        checksums.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")
    (folder / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii", newline="\n")
    previous = f"https://github.com/{repository}/releases/download/v2.3.1-lines.3"
    docs = f"https://github.com/{repository}/blob/{tag}/docs/plots/README.md"
    (folder / "notes.md").write_text(
        f"**Dear PyGui {VERSION} — preview for Windows x64**\n\n"
        "Adds plot snapshots and coordinate conversion, linked axes, aligned plots, "
        "native streaming buffers, legend and tool events, selection, custom scales, "
        "series options, palettes and input presets. Fixes a crash on first binding "
        "seen in an early development build.\n\n"
        "The plot API level remains **0** during validation. The line style API is **1**. "
        "Check individual preview commands with `hasattr`. Performance on two computers, "
        "hour-long operation, visible multi-DPI comparisons and other backends remain unverified. "
        "Short runs on an occluded desktop exceeded the 33.3 ms update-frame target in some cases.\n\n"
        "Use a fresh virtual environment with standard CPython 3.10–3.14, "
        "Visual C++ Runtime x64 and Direct3D 11.\n\n"
        f"```powershell\npython -m pip install -r {base}/requirements.txt\n"
        "python -c \"import dearpygui.dearpygui as d; print(d.get_plot_api_version(), d.get_line_style_api_version())\"\n```\n"
        "\nFor offline installation, extract the win64 ZIP and run `python -m pip install -r offline.txt` there. "
        "SHA256SUMS covers the five wheels, requirements file and ZIP.\n\n"
        f"[API guide and example]({docs}) · [Previous stable installer]({previous}/requirements.txt)\n",
        encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repository", default="TDNiki/DearPyGui")
    parser.add_argument("--tag", default=TAG)
    args = parser.parse_args()
    prepare(args.folder, args.repository, args.tag)
