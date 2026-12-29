"""Generate Python bindings from the exact native registry being packaged."""
import ast
import importlib.util
from pathlib import Path
import re
import sys

FILES = ("dearpygui.py", "_dearpygui.pyi", "type_info.py")
CHECK_CREATION = {
    "add_plot", "add_plot_axis", "add_plot_legend", "add_stem_series", "add_shade_series",
    "add_scatter_series", "add_stair_series", "add_line_series", "add_bar_series",
    "add_digital_series", "add_pie_series", "add_drag_payload", "add_colormap_scale",
}


def generate(root):
    root = root.resolve()
    target = root / "dearpygui"
    binary = root / "cmake-build-local/DearPyGui/_dearpygui.pyd"
    spec = importlib.util.spec_from_file_location("_dearpygui", binary)
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    # Use a relative directory so that the MSVC narrow file streams also work
    # when the checkout path contains characters outside the ANSI code page.
    import os
    os.chdir(root)
    native._generate_plot_bindings("dearpygui")
    wrapper = target / FILES[0]
    source = wrapper.read_text(encoding="utf-8")
    lines = []
    calls = re.compile(r"^(\s+)(?:return|widget =) internal_dpg\.(add_\w+)\(")
    for line in source.splitlines():
        match = calls.match(line)
        if match and match[2] in CHECK_CREATION:
            lines.append(f'{match[1]}_plot_creation("{match[2]}", locals())')
        lines.append(line.rstrip())
    for module in ("frame", "stream", "events", "scales"):
        lines.extend(["", "", (root / f"src/plots/{module}.py").read_text(encoding="utf-8").rstrip()])
    lines.extend(["", "", (root / "src/dnd/api.py").read_text(encoding="utf-8").rstrip()])
    wrapper.write_text("\n".join(lines)+"\n", encoding="utf-8", newline="\n")
    stub = target / FILES[1]
    with stub.open("a", encoding="utf-8", newline="\n") as out:
        out.write("""
def _plot(module: str, op: str, *args: Any) -> Any: ...
def get_plot_capabilities() -> dict[str, bool]: ...
def get_line_style_api_version() -> int: ...
def get_line_style_status(item: Union[int, str], *, include_phase: bool = False) -> dict: ...
def retry_line_style_renderer() -> None: ...
def get_line_style_metrics() -> dict: ...
def _file_drop(op: str, *args: Any) -> Any: ...
def get_file_drop_api_version() -> int: ...
def get_file_drop_status() -> dict: ...
""")
    for filename in FILES:
        path = target / filename
        source = path.read_text(encoding="utf-8")
        ast.parse(source, filename)
        path.write_text(source, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
