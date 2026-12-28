"""Standalone HTML and machine-readable checkpoints for Run_Full_Tests.bat."""
from datetime import datetime
import html
import json
from math import ceil
from statistics import median

import summarize

NAMES = {"ok":"Пройдено", "fail":"Ошибка", "skip":"Пропуск", "warn":"Ограничение", "run":"Выполняется"}
CSS = """
body{margin:auto;max-width:1080px;padding:28px 5%;font:16px/1.5 'Segoe UI',sans-serif;color:#142e43;background:#f5f8fc}
h1{line-height:1.2;font-size:30px}h2{font-size:21px;margin-top:30px}
header{border-top:5px solid #176a70}small,footer{color:#486175}a{color:#00616e}
table{width:100%;border-collapse:collapse;font-size:14px;background:white}
td,th{padding:9px 12px;border-bottom:1px solid #dde5eb;text-align:left;overflow-wrap:anywhere}
th{background:#19364a;color:white}section{overflow:auto}td:first-child{min-width:110px}
.ok{color:#006b53}.warn,.skip{color:#925300}.fail{color:#b31c33}.run{color:#1c5a94}
.note{background:white;border-left:4px solid currentColor;padding:12px 18px;font-weight:600}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:16px}
summary{cursor:pointer}img{max-width:100%}tr{break-inside:avoid}
"""


def longest_event(path,trace):
    if not trace.get("events"):
        return None
    worst=None
    count=0
    with path.open(encoding="utf-8") as log:
        for line in log:
            event=json.loads(line)
            if event.get("event"):
                count+=1
                if worst is None or event["ms"]>worst["ms"]:
                    worst=event
    if count!=trace["events"]:
        raise ValueError(f"{path.name} — неполный журнал событий")
    return worst


def inspect_sample(path, expected_mode, profile, run, sha):
    raw = json.loads(path.read_bytes())
    if (raw["mode"], raw["profile"], raw["run"], raw["sha256_pyd"]) != (expected_mode, profile, run, sha):
        raise ValueError(f"{path.name} — не совпали версия модуля или параметры")
    issues, notes = [], []
    p95 = summarize.inspect_run(raw, notes, issues)
    frames = raw["frames"]
    last = frames[-1]
    if last.get("occluded",0) and not any("OCCLUDED" in note for note in issues):
        issues.append("DXGI_STATUS_OCCLUDED в прогреве или первом кадре")
    if raw["display"] != [1920,1080,96]:
        issues.append("Режим экрана отличается от 1920×1080 при 100 %.")
    def mean(k):
        vals = [f[k] for f in frames if k in f]
        return round(sum(vals)/len(vals),5) if vals else None
    styled = expected_mode in ("mixed","dashed")
    if styled and mean("gpu_ms") is None:
        issues.append("Нет пригодных меток GPU в интервале измерения.")
    trace=raw.get("trace",{})
    final=raw.get("final_metrics",last)
    updated=[f for f in frames if f.get("steps",0)]
    def percentile(group,key):
        values=sorted(f[key] for f in group if key in f)
        return values[ceil(.95*len(values))-1] if values else None
    if profile=="P2" and trace:
        if trace["ticks"]!=raw["updates"] or trace["update_frames"]!=len(updated):
            raise ValueError(f"{path.name} — расходятся счётчики обновлений")
        if trace["merged"]:
            issues.append(f"Объединено тактов — {trace['merged']} из {trace['ticks']}.")
    if final.get("timer_frames") or final.get("move_loops"):
        issues.append("Зафиксирована обработка перемещения или изменения размера окна.")
    if trace.get("max_ms",0)>50:
        issues.append(f"Максимальный интервал {trace['max_ms']:.2f} мс превышает 50 мс.")
    costs=updated if profile=="P2" else frames
    return dict(trace=trace,worst=longest_event(path.with_suffix(".jsonl"),trace),
                fixed_window=raw.get("fixed_window"),
                update_p95=percentile(updated,"ms"),set_p95=percentile(updated,"set_ms"),
                geometry_p95=percentile(costs,"geometry_ms"),upload_p95=percentile(costs,"upload_ms"),
                **{k:final.get(k) for k in ("buffer_creates","buffer_reuses","uploaded_bytes",
                                            "move_loops","timer_frames")},
                name=path.name, profile=profile, mode=expected_mode, run=run,
                seconds=raw["seconds"], warmup=raw["warmup"], count=len(frames),
                p95=p95, updates=raw["updates"], phase_frames=raw["phase_frames"],
                cpu=mean("cpu_ms") if styled else None, gpu=mean("gpu_ms") if styled else None,
                disjoint=last.get("disjoint"), occluded=last.get("occluded"),
                uploads=last.get("uploads"), draws=last.get("draws"),
                cache=last.get("cache_bytes"), notes=notes, issues=issues)


def aggregate(samples):
    rows, issues = [], []
    for profile in summarize.PROFILES:
        values = []
        for mode in summarize.MODES:
            runs = [r for r in samples if (r["mode"],r["profile"]) == (mode,profile)]
            values.append(median(r["p95"] for r in runs) if runs else None)
            for r in runs:
                issues.extend(f"{r['name']} — {msg}" for msg in r["issues"])
        rows.append([profile,*values])
        summarize.compare(profile,values,issues)
    return rows, issues


def paired_results(current,previous):
    results=[]
    for profile in ("P1","P2"):
        for mode in ("dashed","mixed"):
            def group(samples):
                return {r["run"]:r for r in samples if (r["mode"],r["profile"])==(mode,profile)}
            old,new=group(previous),group(current)
            common=old.keys() & new.keys()
            key="update_p95" if profile=="P2" else "p95"
            pairs=[(old[i].get(key),new[i].get(key)) for i in sorted(common)]
            pairs=[(a,b) for a,b in pairs if a is not None and b is not None]
            a,b=(median(v[j] for v in pairs) if pairs else None for j in (0,1))
            results.append(dict(profile=profile,mode=mode,n=len(pairs),before=a,after=b,
                                saved_pct=100*(a-b)/a if a else None))
    return results


def save(folder, data, final=False):
    rows, issues = aggregate(data["samples"])
    previous=data.get("previous",[])
    samples=data["samples"]+previous
    retest=data["mode"] in ("retest","retest-quick")
    if retest:
        rows=[row for row in rows if row[0]!="P3"]
        data["pairs"]=paired_results(data["samples"],previous)
        issues.extend(f"{s['name']} — {msg}" for s in previous for msg in s["issues"])
    data["p95_ms"], data["deviations"] = rows, issues
    data["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
    steps = data["steps"]
    bad = [s for s in steps if s["state"]=="fail"]
    gaps = [s for s in steps if s["state"] in ("skip","warn","run")]
    full = data["mode"]=="full"
    required = {(p,m,r) for p in summarize.PROFILES for m in summarize.MODES for r in summarize.RUNS}
    actual = {(s["profile"],s["mode"],s["run"]) for s in data["samples"]
              if s.get("seconds")==60 and s.get("warmup")==10}
    complete = (full and len(data["samples"]) == len(required) and actual == required
                and data.get("memory",{}).get("seconds",0)>=3600)
    if retest:
        quick=data["mode"]=="retest-quick"
        runs={1} if quick else summarize.RUNS
        def exact(group,modes):
            expected={(p,m,r) for p in ("P1","P2") for m in modes for r in runs}
            found={(s["profile"],s["mode"],s["run"]) for s in group if
                   (s["seconds"],s["warmup"])==((3,1) if quick else (60,10)) and s.get("fixed_window")}
            return len(group)==len(expected) and found==expected
        complete=(exact(data["samples"],("B","dashed","mixed")) and exact(previous,("dashed","mixed"))
                  and all(pair["n"]==len(runs) for pair in data["pairs"]))
    if not final:
        status, title = "run", "Проверка продолжается. Данные могут быть неполными."
    elif bad:
        status, title = "fail", f"Обнаружены ошибки. Этапов с ошибками — {len(bad)}."
    elif (gaps or (full and (not complete or issues)) or
          (retest and (not complete or (issues and not quick) or any(s["issues"] for s in samples)))):
        status, title = "warn", "Есть пропуски или отклонения. Проверьте протокол."
    else:
        status, title = "ok", {"full":"Автоматические проверки на этом ПК пройдены.",
            "retest":"Сравнение двух версий в П1 и П2 завершено. Проверки пройдены.",
            "retest-quick":"Проверен запуск двух версий. Короткий прогон не предназначен для приёмки.",
            "quick":"Короткий прогон завершён. Пороговые значения приведены для справки.",
            "phase":"Проверки фазы при прокрутке и масштабировании пройдены.",
            "check":"Проверка окружения завершена. Графические испытания не запускались."}[data["mode"]]
    data["status"],data["finished"] = status,final
    def write(name, text):
        tmp = folder/(name+".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(folder/name)
    write("result.json",json.dumps(data,ensure_ascii=False,indent=2))
    def esc(s):
        return html.escape(str(s))
    def num(x):
        return "—" if x is None else f"{x:.3f}" if isinstance(x,float) else str(x)
    def table(headers, body):
        return ("<section><table><thead><tr>"+"".join(f"<th>{esc(h)}</th>" for h in headers)+
                "</tr></thead><tbody>"+"".join("<tr>"+"".join(f"<td>{x}</td>" for x in row)+
                "</tr>" for row in body)+"</tbody></table></section>")
    def link(path, label):
        return f'<a href="{esc(path)}">{esc(label)}</a>'
    report = ['<!doctype html><html lang="ru"><meta charset="utf-8"><title>DPG · Испытания</title>',
              f"<style>{CSS}</style><body><header><h1>Dear PyGui · Стили линий</h1></header>",
              f'<small>DPG-LINE-01 · {data["mode"]} · {esc(data["started"])} — {esc(data["updated"])}</small>',
              f'<p class="note {status}">{esc(title)}</p>',
              f'Завершено замеров производительности — {len(samples)} из {data["expected"]}. ',
              link("result.json","Машиночитаемый отчёт"),
              "<h2>Окружение</h2>",table(["Параметр","Значение"], [[esc(k),esc(v)] for k,v in data["host"].items()]),
              "<h2>Проверки</h2>",table(["Этап","Результат","Секунды","Журнал и примечания"],
                [[esc(s["title"]),f'<b class="{s["state"]}">{NAMES[s["state"]]}</b>',num(s.get("seconds")),
                  (link(s["log"],"Журнал")+" " if s.get("log") else "")+esc(s.get("detail",""))] for s in steps])]
    checks = sorted(folder.glob("wheel-*.json"))
    if checks:
        report += ["<p>Проверки пакетов · "+" · ".join(link(p.name,p.name) for p in checks)+"</p>"]
    if retest:
        report += ["<h2>Сравнение версий · время кадра, мс</h2>",
                   "<p>П1 — масштабирование. П2 — только кадры с обновлением данных. "
                   "В таблице показаны медианы p95 по завершённым парам. Положительная экономия означает ускорение. "
                   "При ограничениях видимости или неполной серии значения предварительные.</p>",
                   table(["Профиль","Стиль","Пар","lines.2","lines.3","Экономия, %"],
                         [[num(v[k]) for k in ("profile","mode","n","before","after","saved_pct")]
                          for v in data["pairs"]])]
    if samples:
        report += ["<h2>Обновления и длинные кадры</h2>",
                   "<p>Такт П2 соответствует 50 мс данных. Если между кадрами прошло несколько тактов, "
                   "серии обновляются один раз. В журнале JSONL сохранены интервалы свыше 50 мс, "
                   "объединения тактов и события таймера с двумя соседними кадрами с каждой стороны.</p>"]
        def trace_row(s):
            name=s["name"]
            path="bench/"+name[:-5]+".jsonl"
            t=s.get("trace",{})
            return ([link("bench/"+name,name)] + [num(t.get(k)) for k in
                ("max_ms","ticks","update_frames","merged")] + [num(s.get(k)) for k in
                ("update_p95","move_loops","timer_frames")]+
                [link(path,"JSONL") if (folder/path).is_file() else "—"])
        report += [table(["Замер","Макс., мс","Такты","Кадры с данными","Объединено",
                           "p95 с данными, мс","Входы Win32","Кадры таймера","События"],
                          [trace_row(s) for s in samples]),
                   "<details><summary>Стоимость обновления · p95, мс и счётчики буферов</summary>",
                   table(["Замер","set_value","Геометрия","Загрузка","Создано","Повторно","Передано, байт"],
                         [[esc(s["name"])]+[num(s.get(k)) for k in
                            ("set_p95","geometry_p95","upload_p95","buffer_creates","buffer_reuses","uploaded_bytes")]
                          for s in samples]),
                   "<p>Для П2 времена относятся только к кадрам с обновлением. "
                   "Счётчики накопительные, включая прогрев. Прочерк означает отсутствие данных.</p></details>"]
    worst=[(s["name"],s["worst"]) for s in samples if s.get("worst")]
    if data.get("memory",{}).get("worst"):
        worst.append(("endurance",data["memory"]["worst"]))
    if worst:
        report += ["<h2>Самое длинное событие каждого замера</h2>",
                   "<p>Время начала дано в секундах, остальные интервалы в миллисекундах. "
                   "Обработка сообщений Windows входит в подготовку окна. Время set_value входит "
                   "в подготовку данных. Таймер показывает число дополнительных отрисовок "
                   "внутри одного вызова Python.</p>",
                   table(["Замер","Начало","Всего","Данные","set_value","Вызов DPG","Окно",
                          "Сцена","Команды","Present","Таймер","Команд линий"],
                         [[esc(name)]+[num(e.get(k)) for k in ("t","ms","prep_ms","set_ms","render_ms")]+
                          [num(e["metrics"].get(k)) for k in ("prerender_ms","scene_ms","submit_ms","present_ms")]+
                          [num(e["timer_delta"]) if "timer_frames" in e["metrics"] else "—",num(e["draw_delta"])]
                          for name,e in sorted(worst,key=lambda x:-x[1]["ms"])])]
    if data["samples"]:
        report += ["<h2>Все кадры · медиана p95 текущей сборки и контрольных режимов, мс</h2>",
                   table(["Профиль","А · оригинал","Б · обычные","В · штрихи","В · смесь"],
                         [[num(x) for x in row] for row in rows]),
                   "<p>П1 — 16,7 мс. П2 — 33,3 мс и 20 обновлений/с. В П1 и П2 допустимый прирост "
                   "Б к А равен max(0,3 мс, 3 %), В к Б — max(0,5 мс, 10 %). П3 — В ≤ 1,25 × Б. "
                   "Для приёмочного сравнения нужны 5 × 60 с после 10 с прогрева на каждый вариант. "
                   "Замеры с DXGI_STATUS_OCCLUDED показаны для диагностики и непригодны для приёмки. "
                   "У исходного пакета А отсутствует счётчик видимости.</p>"]
        if issues:
            report += ["<h2>Отклонения и ограничения</h2><ul>","".join(f"<li>{esc(i)}</li>" for i in issues),"</ul>"]
        report += ["<details><summary>Покадровые данные и средние времена модуля</summary>",
            table(["Прогон","Кадры","p95, мс","CPU, мс","GPU, мс","Обновления","Загрузки","Команды","Disjoint","Occluded"],
                  [[link("bench/"+s["name"],s["name"])] + [num(s.get(k)) for k in
                    ("count","p95","cpu","gpu","updates","uploads","draws","disjoint","occluded")]
                   for s in samples]),"<p>CPU — подготовка геометрии, GPU — асинхронный интервал "
                   "от первой команды линий до конца вывода ImGui. Пропущенные измерения обозначены прочерком. "
                   "Счётчики рисования накоплены с начала процесса.</p></details>"]
    if "memory" in data:
        m=data["memory"]
        report += ["<h2>Длительная нагрузка П2</h2>",link("memory.csv","Измерения по секундам"),
            f"<p>{m['seconds']:.1f} с · {m['frames']} кадров · {m['updates']} обновлений · "
            f"изменение числа дескрипторов {m['handles_delta']:+d}.</p>",
            table(["Частная память процесса","МиБ"], [[name,f"{m[k]:.2f}"] for name,k in
                (("Начало","start_mb"),("Конец","end_mb"),("Максимум","peak_mb"))]),
            f"<p>Разница медиан первых и последних {m['window']} отсчётов "
            f"{m['end_mb']-m['start_mb']:+.2f} МиБ. Пик кеша {m['peak_cache']/2**20:.2f} МиБ. "
            "Рост памяти сам по себе не доказывает утечку. Счётчик процесса не измеряет всю память GPU.</p>"]
        if "trace" in m:
            t=m["trace"]
            report.append(f"<p>Максимальный интервал {t['max_ms']:.2f} мс. "
                          f"Кадров с обновлением {t['update_frames']}, объединено тактов {t['merged']}.</p>")
            if (folder/"endurance.jsonl").is_file():
                report.append(link("endurance.jsonl","Диагностика длительного прогона"))
    elif (folder/"memory.csv").exists():
        report += ["<p>"+link("memory.csv","Незавершённое измерение памяти")+"</p>"]
    shots=sorted((folder/"images").glob("*.png"))
    if shots:
        report += ["<h2>Кадры Direct3D</h2>", " · ".join(link("images/"+p.name,p.name) for p in shots)]
    report += ["<h2>Границы проверки</h2><p>Этот отчёт относится к одному запуску на одном компьютере. "
               "Реальные 150 % и 200 % DPI, второй компьютер, потерю устройства, все состояния конвейера и живые "
               "объекты Direct3D проверяют отдельно. Пакеты испытываются в готовом виде.</p></body></html>"]
    write("report.html","".join(report))
    return {"ok":0,"warn":2,"fail":1,"run":3}[status]
