"""Recompute frame distributions in a DPG-LINE-01 full report using the Python standard library."""
import argparse
import csv
import hashlib
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median, mean
from zipfile import ZipFile


def metrics(values):
    seq=sorted(values)
    if not seq:
        return {}
    return {"n":len(seq), "p50":median(seq), "p95":seq[ceil(len(seq)*.95)-1],
            "p99":seq[ceil(len(seq)*.99)-1], "max":seq[-1], "mean":mean(seq)}


def analyze(path, sample, sha):
    raw=json.loads(path.read_bytes())
    profile,mode,run=raw["profile"],raw["mode"],raw["run"]
    frames=raw["frames"]
    if (path.name!=f"{profile}-{mode}-{run}.json" or
        raw["sha256_pyd"]!=sha or raw["seconds"]!=60 or raw["warmup"]!=10 or
        len(frames)!=sample["count"] or raw["display"]!=[1920,1080,96]):
        raise ValueError(f"{path.name}: incorrect run or module")
    times=[f["ms"] for f in frames]
    result={"file":path.name,"profile":profile,"mode":mode,"run":run,**metrics(times)}
    if (not all(isfinite(x) and x>=0 for x in times) or
        result["p95"]!=raw["p95_ms"] or result["p95"]!=sample["p95"]):
        raise ValueError(f"{path.name}: timings")
    def add(prefix, values):
        result.update({prefix+"_"+k:v for k,v in metrics(values).items()})
    result["over16_7"]=sum(ms>16.7 for ms in times)
    result["over33_3"]=sum(ms>33.3 for ms in times)
    result["over50"]=sum(ms>50 for ms in times)
    styled=mode in {"dashed","mixed"}
    if styled:
        add("cpu",[f["cpu_ms"] for f in frames])
        add("gpu",[f["gpu_ms"] for f in frames if "gpu_ms" in f])
        delta=[b["uploads"]-a["uploads"] for a,b in zip(frames,frames[1:])]
        result.update(uploads=sum(delta),rebuilds=sum(x>0 for x in delta),
                      uploads_per_frame=sum(delta)/len(delta),evictions=frames[-1]["evictions"])
    if mode!="A":
        result.update(occluded=frames[-1]["occluded"],disjoint=frames[-1]["disjoint"])
    if profile=="P2":
        last=-1
        changed=[]
        cached=[]
        cpu=[]
        mismatch=0
        for i,f in enumerate(frames):
            tick=int(f["t"]*20)
            updated=tick>last
            if updated and styled:
                cpu.append(f["cpu_ms"])
            if i and styled:
                mismatch+=int(updated!=(delta[i-1]>0))
            (changed if updated else cached).append(f["ms"])
            last=tick
        if last+1!=raw["updates"]:
            raise ValueError(path.name+": unexpected tick count")
        add("updated",changed)
        add("idle",cached)
        add("updated_cpu",cpu)
        result.update(ticks=raw["updates"],catchup=raw["updates"]-len(changed))
        if styled:
            result["mismatches"]=mismatch
    if profile=="P3" and styled:
        add("fixed",[f["ms"] for f in frames if f["t"]<30])
        add("phase",[f["ms"] for f in frames if f["t"]>=30])
        if result["phase_n"]!=raw["phase_frames"]:
            raise ValueError(path.name+": phase count")
        result["phase_uploads"]=frames[-1]["uploads"]-frames[result["fixed_n"]-1]["uploads"]
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report",type=Path)
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    p=args.report.resolve()
    data=json.loads((p/"result.json").read_bytes())
    if not data["finished"] or data["mode"]!="full":
        parser.error("Use a finished full report")
    hashes={}
    for name,value in data["host"].items():
        if not name.endswith("cp310-cp310-win_amd64.whl"):
            continue
        # Both dpgs and the unmodified reference use versions without a "+".
        base=name.startswith("dearpygui-2.3.1-")
        package="dpgs" if name.startswith("dpgs-") else "dearpygui"
        folder="dpgs" if package=="dpgs" else ("baseline" if base else "lines")
        wheel=Path(__file__).resolve().parents[2]/"dist"/folder/name
        if hashlib.sha256(wheel.read_bytes()).hexdigest()!=value:
            raise ValueError(name)
        with ZipFile(wheel) as z:
            hashes[base]=hashlib.sha256(z.read(f"{package}/_dearpygui.pyd")).hexdigest()
    rows=[analyze(p/"bench"/s["name"],s,hashes[s["mode"]=="A"]) for s in data["samples"]]
    groups={(r["profile"],r["mode"],r["run"]) for r in rows}
    if len(rows)!=60 or groups!={(a,b,c) for a in ("P1","P2","P3")
                      for b in ("A","B","mixed","dashed") for c in range(1,6)}:
        raise ValueError("Incomplete matrix")
    names=list(dict.fromkeys(k for row in rows for k in row))
    with args.out.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=names,delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    print(len(rows),"runs",sum(r["n"] for r in rows),"frames checked")


if __name__=="__main__":
    main()
