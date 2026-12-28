"""Index ImPlot declarations and direct references in a patched DPG checkout."""
import argparse
import ast
from collections import defaultdict
import csv
from pathlib import Path
import re


def index(source, output):
    header = source/"thirdparty/implot/implot.h"
    wrapper = source/"dearpygui/dearpygui.py"
    declarations, uses = defaultdict(list), defaultdict(list)
    for n,line in enumerate(header.read_text("utf8").splitlines(),1):
        func = re.match(r"^IMPLOT_(?:TMP|API)\s+[^(\n]*?\b(\w+)\(", line)
        flag = re.match(r"^\s+(ImPlot\w+Flags_\w+)\s+=", line)
        if func:
            declarations[("API",func[1])].append(n)
        if flag and not flag[1].endswith("_None"):
            declarations[("flag",flag[1])].append(n)
    for path in sorted((source/"src").rglob("*")):
        if path.suffix not in (".h",".cpp",".hpp",".inl"):
            continue
        cpp = re.sub(r"/\*.*?\*/|//[^\n]*",lambda m:"\n"*m[0].count("\n"),
                     path.read_text("utf8",errors="replace"),flags=re.S)
        for n,line in enumerate(cpp.splitlines(),1):
            for m in re.finditer(r"\bImPlot::(\w+)\s*\(|\b(ImPlot\w+Flags_\w+)\b",line):
                key = ("API",m[1]) if m[1] else ("flag",m[2])
                uses[key].append(f"{path.relative_to(source).as_posix()}:{n}")
    with output.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.writer(stream,delimiter=";")
        writer.writerow(["Тип","Имя","Строки implot.h","Прямых упоминаний в src","Первые три места"])
        for key,lines in declarations.items():
            writer.writerow([*key,", ".join(map(str,lines)),len(uses[key]),", ".join(uses[key][:3])])
    for kind in ("API","flag"):
        keys=[key for key in declarations if key[0]==kind]
        print(kind,len(keys),"names,",sum(len(declarations[k]) for k in keys),"declarations,",
              sum(not uses[k] for k in keys),"without a direct reference")
        print(", ".join(key[1] for key in keys if not uses[key]))
    for f in ast.parse(wrapper.read_text("utf8")).body:
        if isinstance(f,ast.FunctionDef) and (re.search("plot|series|axis|colormap",f.name)
                                             or f.name.startswith("add_drag_")):
            print(f.lineno,f.name,", ".join(a.arg for a in f.args.args+f.args.kwonlyargs))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("--out",type=Path,default=Path("local-docs/lines/IMPLOT_INDEX.csv"))
    args=parser.parse_args()
    args.out.parent.mkdir(parents=True,exist_ok=True)
    index(args.source,args.out)
