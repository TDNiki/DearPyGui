"""Localize handle growth to a lifecycle stage within the isolated test process."""
import ctypes as c
from ctypes import wintypes as wt
import dpgs as d
import csv
import argparse
import gc
from pathlib import Path
from time import sleep
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("stage",choices=["context","created","setup","show","frame"])
parser.add_argument("--out",required=True,type=Path)
opts = parser.parse_args()
stage = opts.stage
opts.out.mkdir(exist_ok=True,parents=True)
output = opts.out/f"handles-{d.__version__}-{stage}.csv"
def handles():
    n=wt.DWORD()
    if not c.windll.kernel32.GetProcessHandleCount(wt.HANDLE(-1),c.byref(n)): raise c.WinError()
    return n.value
with output.open("w",newline="",encoding="ascii") as f:
    writer=csv.writer(f)
    writer.writerow(["cycle","stage","handles"])
    writer.writerow([0,"initial",handles()])
    for index in range(1,21):
        d.create_context()
        try:
            if stage!="context":
                d.create_viewport(title="dpgs lifecycle",x_pos=-20000,width=640,height=380,vsync=False)
            if stage in ("setup","show","frame"):
                d.setup_dearpygui()
            if stage in ("show","frame"):
                d.show_viewport()
            if stage=="frame":
                d.render_dearpygui_frame()
        finally:
            d.destroy_context()
        gc.collect()
        writer.writerow([index,"closed",handles()])
    sleep(2)
    writer.writerow([20,"after_wait",handles()])
