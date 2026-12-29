"""Validate the Windows wheel set and generate a pinned pip requirements file."""
import argparse
import hashlib
from pathlib import Path
import re
from urllib.parse import quote
from zipfile import ZipFile

from build import VERSION


TAG = f"dpgs-v{VERSION}"


def prepare(folder, repository, tag):
    # A release candidate must never become the default stable download.
    if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+(?:rc[1-9]\d*)?", VERSION):
        raise ValueError(f"Expected an upstream version plus dpgs revision, got {VERSION}")
    if tag != TAG:
        raise ValueError(f"Expected tag {TAG}, got {tag}")
    base = f"https://github.com/{repository}/releases/download/{tag}"
    requirements = ["--no-index", "--require-hashes"]
    checksums = []
    wheels = []
    for minor in range(10, 15):
        abi = f"cp3{minor}"
        name = f"dpgs-{VERSION}-{abi}-{abi}-win_amd64.whl"
        wheel = folder / name
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        line = f"{digest}  {name}"
        if (folder / (name + ".sha256")).read_text(encoding="ascii").strip() != line:
            raise ValueError(f"Checksum mismatch: {name}")
        checksums.append(line)
        wheels.append(wheel)
        requirements.append(
            f'dpgs @ {base}/{quote(name)} ; python_version == "3.{minor}" --hash=sha256:{digest}'
        )
    bundle = folder / f"{tag}-win64.zip"
    with ZipFile(bundle, "w") as archive:
        for name in ("README.md", "demo.py"):
            archive.write(Path(__file__).resolve().parents[2] / "docs/dnd" / name, name)
        root = Path(__file__).resolve().parents[2]
        archive.write(root / "docs/plots/PHASE.md", "PHASE.md")
        archive.write(root / "testing/plots/phase_demo.py", "phase_demo.py")
        for wheel in wheels:
            archive.write(wheel, wheel.name)
        hashes = " ".join("--hash=sha256:" + line.split()[0] for line in checksums)
        archive.writestr("offline.txt", "--no-index\n--find-links .\n--require-hashes\n"
                         f"dpgs=={VERSION} {hashes}\n")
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
    docs = f"https://github.com/{repository}/blob/{tag}/README.md"
    channel = "release candidate" if "rc" in VERSION else "release"
    (folder / "notes.md").write_text(
        f"**dpgs {VERSION} — Windows x64 {channel}**\n\n"
        "dpgs is a Dear PyGui fork. Use "
        "`import dpgs as dpg`. The wheel installs alongside `dearpygui`. "
        "Line styles and plot extensions are part of the same distribution. "
        "See PHASE.md and phase_demo.py for per-run dash tracking, frame diagnostics and atomic XY tail updates. "
        "Windows file drop is a preview (API 0). See README.md and demo.py in the ZIP.\n\n"
        "Use a fresh virtual environment with standard CPython 3.10–3.14, "
        "Visual C++ Runtime x64 and Direct3D 11.\n\n"
        f"```powershell\npython -m pip install -r {base}/requirements.txt\n"
        "python -c \"import dpgs as d; print(d.get_file_drop_api_version(), d.get_plot_api_version(), d.get_line_style_api_version())\"\n```\n"
        "\nFor offline installation, extract the win64 ZIP and run `python -m pip install -r offline.txt` there. "
        "SHA256SUMS covers the five wheels, requirements file and ZIP.\n\n"
        f"[dpgs guide]({docs}) · [Archived lines.3 installer]({previous}/requirements.txt)\n",
        encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repository", default="TDNiki/DearPyGui")
    parser.add_argument("--tag", default=TAG)
    args = parser.parse_args()
    prepare(args.folder, args.repository, args.tag)
