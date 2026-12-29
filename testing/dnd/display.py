"""T04–T05, real Shell IDataObject and demo probes. Never drives Explorer.
Only uses DPG's own frame buffer for images. T16 requires a separate manual run.
"""
import argparse
import ctypes as c
from ctypes import wintypes as wt
import json
from pathlib import Path
import runpy
import sys
import tempfile
from time import sleep
from unittest.mock import patch
from support import Source, d, frame, location, show, stats, title, user


def shell_drop(src, pt, paths):
    drop = c.WinDLL(str(location.with_name("shell_source.dll"))).shell_drop
    drop.restype = c.c_long
    drop.argtypes = [wt.HWND, c.c_int, c.c_int, wt.UINT, c.POINTER(wt.LPCWSTR), c.POINTER(wt.DWORD)]
    result = wt.DWORD(0)
    names = (wt.LPCWSTR * len(paths))(*map(str, paths))
    hr = drop(src.hwnd, *map(int,pt), len(paths), names, c.byref(result))
    if hr != 0:
        raise RuntimeError(f"Shell data source HRESULT 0x{hr & 0xffffffff:08x}")
    return result.value


def geometry(path, left):
    rows = []
    calls = []

    def receive(sender, data, user_data):
        assert data["paths"] == [str(path)]
        calls.append((sender, data["local_position"]))

    d.create_context()
    try:
        with d.window(pos=(0,0), width=530, height=385, no_move=True, no_title_bar=True):
            with d.child_window(width=460, height=260, tag="scroll", file_drop_callback=receive):
                for i in range(10):
                    d.add_button(tag=f"a{i}", label=f"Row {i}", width=250, height=55, file_drop_callback=receive)
        src = show(visible=True)
        for action in (["initial", "resize", "scroll"] + (["left"] if left else [])):
            if action == "resize":
                d.set_viewport_width(810)
                d.set_viewport_height(610)
                d.set_viewport_pos([160,130])
            if action == "scroll":
                d.set_y_scroll("scroll", 87)
            if action == "left":
                d.set_viewport_pos([-1470,130])
            for _ in range(5):
                frame()
            hwnd = wt.HWND(src.hwnd)
            rect = wt.RECT()
            assert user.GetWindowRect(hwnd, c.byref(rect))
            x, y = d.get_item_rect_min("a2")
            x2, y2 = d.get_item_rect_max("a2")
            errors = []
            for px, py in [(x,y),(x2-1,y),(x,y2-1),(x2-1,y2-1),((x2+x)//2,(y2+y)//2)]:
                assert src.drop([path],(px,py)) == 1
                frame()
                sender, local = calls[-1]
                assert sender == d.get_alias_id("a2")
                errors.append(max(abs(px-x-local[0]),abs(py-y-local[1])))
            assert max(errors) <= 1
            if action in ("left","scroll"):
                assert d.get_y_scroll("scroll") > 0
                before = len(calls)
                assert src.drop([path],(x,2)) == 0
                frame()
                assert len(calls) == before
            if action == "left":
                assert rect.left < 0
            rows.append(dict(step=action,x=rect.left,y=rect.top,width=rect.right-rect.left,
                             height=rect.bottom-rect.top, dpi=user.GetDpiForWindow(hwnd),
                             errors=errors,clip=action in ("left","scroll"),scroll=d.get_y_scroll("scroll")))
        return dict(samples=rows, occluded=d.get_line_style_metrics()["occluded"])
    finally:
        d.destroy_context()


def example(out, paths, manual, feedback):
    entry = Path(__file__).resolve().parents[2]/"docs/dnd/demo.py"
    original = d.create_viewport
    result = {"manual": manual, "feedback": feedback}
    test_name = ("manual" if manual else "auto")+("-single" if feedback else "-multi")

    def create(**kwargs):
        kwargs["title"] = title
        original(**kwargs)

    def advance():
        d.render_dearpygui_frame()
        if manual:
            d.run_callbacks(d.get_callback_queue())
        else:
            sleep(.01)

    def capture(name):
        dest = out / (test_name+"-"+name+".png")
        d.output_frame_buffer(file=str(dest))
        for _ in range(3):
            advance()
        assert dest.read_bytes().startswith(b"\x89PNG")

    def exercise():
        for _ in range(4):
            advance()
        src = Source()
        x, y = d.get_item_rect_min("import_zone")
        pt = x+30, y+20
        assert src.send(0,pt) == 1
        advance()
        if not feedback:
            capture("highlight")
            assert stats()["highlights"]
        src.send(2)
        advance()
        assert shell_drop(src,pt,[paths[1]]) == 0
        assert shell_drop(src,pt,paths[:2]) == int(not feedback)
        advance()
        if feedback:
            assert shell_drop(src,pt,[paths[0]]) == 1
            advance()
        for _ in range(5):
            advance()
        assert "Drop #1 " in d.get_value("where"), d.get_value("where")
        assert "1 files" in d.get_value("received")
        assert ("0 rejected" if feedback else "1 rejected") in d.get_value("received")
        assert "30.0, 20.0" in d.get_value("where")
        result["panel"] = d.get_value("received")
        capture("accepted")
        assert shell_drop(src,(630,250),[paths[2]]) == 1
        for _ in range(5):
            advance()
        assert "Drop #2 " in d.get_value("where") and "target 0 " in d.get_value("where")
        assert "1 folders" in d.get_value("received")
        result["viewport"] = d.get_value("received")
        result["stats"] = stats()
        assert result["stats"]["accepted"] == result["stats"]["delivered"] == 2
        assert not result["stats"]["pending"]
        result["occluded"] = d.get_line_style_metrics()["occluded"]
        return False

    flags = [str(entry)] + (["--manual"] if manual else []) + (["--feedback"] if feedback else [])
    loop = "is_dearpygui_running" if manual else "start_dearpygui"
    # Replace only the interactive loop. Keep the actual example's configuration,
    # native HWND, shell extraction, callbacks, labels and cleanup.
    with patch.object(d,"create_viewport",create), patch.object(d,loop,exercise), patch.object(sys,"argv",flags):
        runpy.run_path(str(entry),run_name="__main__")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--left",action="store_true",help="Check a physical display at x=-1470")
    parser.add_argument("--only",choices=["geometry","demo"])
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as temp:
        items = [Path(temp)/name for name in ("отчёт 📋.CSV","archive.zip","Папка.csv")]
        items[0].touch()
        items[1].touch()
        items[2].mkdir()
        if args.only != "demo":
            rows = geometry(items[0],args.left)
            (args.out/"geometry.json").write_text(json.dumps(rows,indent=2),"utf8")
            print("Coordinates OK")
        if args.only != "geometry":
            demos = [example(args.out,items,m,f) for m in (False,True) for f in (False,True)]
            (args.out/"shell.json").write_text(json.dumps(demos,indent=2),"utf8")
            print("Windows Shell and demo OK")
