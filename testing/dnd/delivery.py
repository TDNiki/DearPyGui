"""Time Python entry independently from the renderer, in both queue modes.

For a deterministic delay test, build a disposable copy with Sleep(120)
immediately after Lines::beforePresent() in mvGraphics_win32.cpp, and pass
--stall-ms 120. Never ship this diagnostic binary.
"""
import argparse
import csv
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import tempfile
from threading import Event
from time import perf_counter as clock
from support import d, show, frame, stats


def measure(folder, path, manual, count, stall):
    label = "manual" if manual else "auto"
    complete = Event()
    entries = []
    rows = []

    def callback(sender, event, marker):
        entries.append((clock(), sender, event["event"], event["session_id"], len(event["paths"])))
        complete.set()

    d.create_context()
    try:
        src = show(manual=manual)
        d.set_viewport_file_drop_callback(callback)
        d.render_dearpygui_frame()
        for index in range(count):
            complete.clear()
            assert src.drop([path]*10) == 1
            assert list(src.counts) == [1,1,1]
            start = clock()
            d.render_dearpygui_frame()
            returned = clock()
            if manual:
                assert not complete.is_set(), "A manual callback ran before run_callbacks"
                jobs = d.get_callback_queue()
                assert not complete.is_set()
                d.run_callbacks(jobs)
            assert complete.wait(3) and len(entries)==index+1
            entry,sender,event,session,paths = entries[-1]
            assert sender==0 and event=="drop" and paths==10
            if manual:
                assert entry>=returned
            rows.append(dict(index=index,session=session,python_ms=(entry-start)*1000,
                             frame_ms=(returned-start)*1000,early=int(entry<returned)))
        assert len({r["session"] for r in rows})==count
        d.set_viewport_file_drop_callback(None)
        frame()
        m = stats()
        assert m["delivered"]==m["accepted"]==m["reads"]==m["releases"]==count
        assert m["pending"]==m["bytes"]==m["errors"]==m["cancelled"]==0
        assert m["registrations"]==m["revocations"]==1
        occluded = d.get_line_style_metrics()["occluded"]
    finally:
        d.destroy_context()

    def quantiles(field):
        data = sorted(r[field] for r in rows)
        return {f"p{p}":data[ceil(p*count/100)-1] for p in (50,95,99,100)}

    with (folder/(label+".csv")).open("w", encoding="ascii", newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    result=dict(count=count,early=sum(r["early"] for r in rows),python_ms=quantiles("python_ms"),
                frame_ms=quantiles("frame_ms"),occluded=occluded,
                over50=sum(r["python_ms"]>50 for r in rows))
    if stall:
        assert all(r["frame_ms"]>=stall*.95 for r in rows), "Expected a diagnostic build with delayed Present"
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--count",type=int,default=50)
    parser.add_argument("--stall-ms",type=int,default=0)
    parser.add_argument("--baseline",action="store_true",help="Measure the previous version without enforcing early dispatch")
    args=parser.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    report=dict(version=d.__version__,binary=sha256(Path(d.internal_dpg.__file__).read_bytes()).hexdigest(),
                diagnostic_delay_ms=args.stall_ms)
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"input.csv"
        path.touch()
        for manual in (False,True):
            result=measure(args.out,path,manual,args.count,args.stall_ms)
            report["manual" if manual else "auto"]=result
            print(d.__version__, "manual" if manual else "auto",result,flush=True)
    (args.out/"delivery.json").write_text(json.dumps(report,indent=2),"utf8")
    if args.stall_ms and not args.baseline:
        assert report["auto"]["python_ms"]["p95"] < args.stall_ms/2
        assert report["auto"]["early"] >= .95*args.count
