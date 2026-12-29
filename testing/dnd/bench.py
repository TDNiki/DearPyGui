"""DPG-DND-01 section 9.2. Run with the installed wheel and test-only source DLL."""
import argparse
import csv
import ctypes as c
from ctypes import wintypes as wt
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import platform
import sys
import tempfile
from time import perf_counter as clock, sleep
from support import d, show, frame, stats, user


def summary(data):
    data = sorted(data)
    return dict(count=len(data), p50=data[ceil(len(data)*.5)-1], p95=data[ceil(len(data)*.95)-1],
                p99=data[ceil(len(data)*.99)-1], maximum=data[-1])


def memory():
    class Memory(c.Structure):
        _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD)] + [
            (key, c.c_size_t) for key in ("peak", "working", "a", "b", "c", "d", "e", "f", "private")]
    m = Memory()
    m.cb = c.sizeof(m)
    handle = wt.HANDLE(-1)
    count = wt.DWORD()
    if not c.windll.psapi.GetProcessMemoryInfo(handle, c.byref(m), m.cb):
        raise c.WinError()
    if not c.windll.kernel32.GetProcessHandleCount(handle, c.byref(count)):
        raise c.WinError()
    return dict(private=m.private, handles=count.value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--x", type=int, default=20, help="Window position for a visible run")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--visible", action="store_true", help="Use a visible test window")
    parser.add_argument("--soak", type=int, default=0, help="Timed, one batch per second. Use 3600 for acceptance.")
    parser.add_argument("--burst", type=int, default=0, help="Untimed sequence, separate from the timed test")
    parser.add_argument("--slow", action="store_true", help="100 drops with a 75 ms test provider")
    parser.add_argument("--unc-file", type=Path, help="An existing, authorized test file on a UNC share")
    args = parser.parse_args()
    if args.unc_file and not str(args.unc_file).startswith("\\\\"):
        parser.error("--unc-file requires a UNC path")
    if sum(map(bool,(args.unc_file,args.slow,args.soak,args.burst)))>1:
        parser.error("Choose only one timed workload per run")
    args.out.mkdir(exist_ok=True, parents=True)
    name = "unc" if args.unc_file else "slow" if args.slow else "soak" if args.soak else "burst" if args.burst else "active"
    data = dict(start=datetime.now(timezone.utc).isoformat(), version=d.__version__, python=sys.version,
                win=platform.platform(), visible=args.visible, test=name, memory_before=memory(),
                binary=sha256(Path(d.internal_dpg.__file__).read_bytes()).hexdigest())
    data["interval_origin"]="before_drop"
    calls = []
    motions = 0

    def receive(sender, event, user_data):
        nonlocal motions
        if event["event"] == "drop":
            calls.append((event["session_id"],event["received_count"],len(event["paths"])))
        else:
            motions += 1

    with tempfile.TemporaryDirectory() as folder, (args.out/(name+".csv")).open("w", newline="") as log:
        paths = []
        if args.unc_file:
            paths.append(args.unc_file)
        else:
            width = 128 - len(folder.encode("utf-16-le"))//2 - 5
            if width < 4:
                raise RuntimeError("Use a shorter temporary directory for 128-unit test paths")
            for i in range(1000 if name=="active" else 10):
                path = Path(folder) / (str(i).zfill(width)+".csv")
                path.touch()
                paths.append(path)
        data["unique_paths"]=len(paths)
        writer = csv.writer(log)
        writer.writerow(["profile","batch_or_targets","sample","time_ms","accepted","session",
                         "get_data_ms","attributes_ms","filter_ms","enqueue_ms","to_python_ms","callback_ms","frame_ms",
                         "start_utc","since_start_s","previous_ms","next_ms","interval_ms"])
        d.create_context()
        try:
            with d.window(label="File drop benchmark",pos=(0,0),width=1180,height=620) as root:
                d.add_text("In-process test source. No data will be read.")
            src = show(manual=False,visible=args.visible,width=1280,height=720,border=False,x=args.x)
            def display():
                pos = wt.RECT()
                area = wt.RECT()
                assert user.GetWindowRect(wt.HWND(src.hwnd),c.byref(pos))
                assert user.GetClientRect(wt.HWND(src.hwnd),c.byref(area))
                return dict(x=pos.left,y=pos.top,width=area.right,height=area.bottom,
                            dpi=user.GetDpiForWindow(wt.HWND(src.hwnd)),vsync=False,backend="Direct3D 11")
            data["display"]=display()
            assert (data["display"]["width"],data["display"]["height"])==(1280,720)
            data["source_sha256"]=sha256(Path(sys.modules["support"].location).read_bytes()).hexdigest()
            d.set_viewport_file_drop_callback(receive)
            for _ in range(5):
                d.render_dearpygui_frame()
            data["memory_after_warmup"]=memory()
            if name=="active":
                data["motion"]=[]
                ids=[]
                for count in (1,100,1000):
                    for i in range(len(ids),count):
                        # 40 by 25, all inside the client. Probe the earliest target.
                        ids.append(d.add_button(label="x",pos=(8+i%40*27,60+i//40*20),
                                   width=25,height=19,parent=root,file_drop_callback=receive))
                    for listen in (False,True):
                        for item in ids:
                            d.configure_item(item,file_drag_over_callback=receive if listen else None)
                        frame()
                        x,y=d.get_item_rect_min(ids[0])
                        p=(x+1,y+1)
                        assert src.send(0,p)==1
                        before=stats()
                        start_motions=motions
                        values=[]
                        for i in range(10000):
                            pt=(x+2+i%15,y+3)
                            begin=clock()
                            effect=src.send(1,pt)
                            values.append((clock()-begin)*1000)
                            assert effect==1
                        src.send(2)
                        frame()
                        after=stats()
                        assert after["reads"]==before["reads"] and after["attributes"]==before["attributes"]
                        assert motions-start_motions<=int(listen)
                        row=dict(targets=count, subscribed=listen, checks=after["checks"]-before["checks"],
                                 **summary(values))
                        data["motion"].append(row)
                        print("motion",row,flush=True)
                        writer.writerows([("over-"+str(int(listen)),count,i,t) for i,t in enumerate(values)])
                d.delete_item(root)
                frame()
            sizes=[(i,100) for i in (1,10,100,1000)] if name=="active" else [(10,args.soak or args.burst)]
            data["batches"]=[]
            if args.slow:
                sizes=[(10,100)]
            if args.unc_file:
                sizes=[(1,10)]
            for size,n in sizes:
                items=paths[:size]
                start=clock()
                values=[]
                for i in range(n):
                    if name=="soak":
                        while clock()<start+i:
                            if not d.is_dearpygui_running():
                                raise RuntimeError("Test window was closed")
                            d.render_dearpygui_frame()
                            sleep(min(.02,max(0,start+i-clock())))
                    if not d.is_dearpygui_running():
                        raise RuntimeError("Test was interrupted")
                    tick=clock()
                    d.render_dearpygui_frame()
                    previous_ms=(clock()-tick)*1000
                    before=len(calls)
                    stamp=datetime.now(timezone.utc).isoformat()
                    when=clock()
                    ok=src.drop(items,mode=6 if args.slow else 0)
                    assert ok==1 and list(src.counts)==[1,1,1]
                    begin=clock()
                    d.render_dearpygui_frame()
                    frame_ms=(clock()-begin)*1000
                    while len(calls)==before and clock()-begin<3:
                        sleep(.0005)
                    assert len(calls)==before+1 and calls[-1][1:]==(size,size)
                    m=stats()
                    following=clock()
                    d.render_dearpygui_frame()
                    next_ms=(clock()-following)*1000
                    writer.writerow([name,size,i,m["drop_ms"],ok,calls[-1][0],m["provider_ms"],
                                     m["attributes_ms"],m["filter_ms"],m["enqueue_ms"],
                                     m["latency_ms"],m["callback_ms"],frame_ms,stamp,when-start,
                                     previous_ms,next_ms,(following-when)*1000])
                    values.append(m["drop_ms"])
                    if i%100==99:
                        log.flush()
                        print("batches",size,i+1,flush=True)
                if name=="soak":
                    sleep(max(0,start+n-clock()))
                data["batches"].append(dict(size=size,seconds=clock()-start,**summary(values)))
            d.set_viewport_file_drop_callback(None)
            frame()
            data["end_display"]=display()
            data["graphics"]=d.get_line_style_metrics()
            data["memory_before_destroy"]=memory()
            m=data["stats"]=stats()
            assert m["delivered"]==m["accepted"]==len(calls)==len(set(call[0] for call in calls))
            assert not (m["cancelled"] or m["pending"] or m["bytes"] or m["errors"])
            assert m["registrations"]==m["revocations"] and m["ole_starts"]==m["ole_ends"]
        finally:
            d.destroy_context()
            data["memory_after_cleanup"]=memory()
            data["end"]=datetime.now(timezone.utc).isoformat()
            (args.out/(name+".json")).write_text(json.dumps(data,indent=2),"utf8")


if __name__=="__main__":
    main()
