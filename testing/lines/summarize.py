"""Сводка DPG-LINE-01 по JSON из benchmark.py."""
import argparse
import json
import math
from pathlib import Path
from statistics import median
import sys

MODES = {"A": "А", "B": "Б", "dashed": "В dashed", "mixed": "В mixed"}
PROFILES = ("P1", "P2", "P3")
RUNS = set(range(1, 6))


def inspect_run(data, notes, issues):
    frames = data["frames"]
    times = sorted(frame["ms"] for frame in frames)
    if not times or not all(math.isfinite(x) and x >= 0 for x in times):
        raise ValueError("нет корректного ряда ms")
    value = times[math.ceil(.95 * len(times)) - 1]
    profile, mode, seconds = data["profile"], data["mode"], data["seconds"]
    if seconds <= 0 or data["warmup"] < 0:
        raise ValueError("неверная длительность")
    tag = f'{profile} {MODES[mode]} №{data["run"]}'
    if frames[-1].get("occluded",0)>frames[0].get("occluded",0):
        issues.append(f"{tag} - DXGI_STATUS_OCCLUDED ({frames[-1]['occluded']-frames[0]['occluded']} / {len(frames)-1}).")
    if value != data.get("p95_ms"):
        issues.append(f"{tag} — p95_ms отсутствует или отличается от расчёта.")
    if profile == "P2":
        rate = data["updates"] / seconds
        notes.append(f"{tag} — {data['updates']} обновлений за {seconds:g} с ({rate:g} в секунду).")
        if rate != 20:
            issues.append(f"{tag} — частота обновлений отличается от 20 в секунду.")
    if profile == "P3" and mode in ("dashed", "mixed"):
        start = sum(f["t"] < seconds / 2 for f in frames)
        if not 0 < start < len(frames) or len(frames) - start != data["phase_frames"]:
            issues.append(f"{tag} — недостаточно данных о смене фазы.")
        else:
            uploads = {f.get("uploads") for f in frames[start - 1:]}
            if None in uploads or len(uploads) != 1:
                issues.append(f"{tag} — uploads отсутствует или меняется при смене фазы.")
            else:
                notes.append(f"{tag} — uploads = {uploads.pop()} перед сменой фазы и на всех "
                             f"{len(frames) - start} кадрах со сменой фазы.")
    return value


def compare(profile, values, issues):
    a, b = values[:2]
    if profile != "P3":
        limit = 16.7 if profile == "P1" else 33.3
        for label, value in zip(MODES.values(), values):
            if label != "А" and value is not None and value > limit:
                issues.append(f"{profile} {label} — {value:.3f} мс > {limit:g} мс.")
        if a is not None and b is not None and b - a > max(.3, .03 * a):
            issues.append(f"{profile} Б − А = {b-a:.3f} мс > {max(.3, .03*a):.3f} мс.")
    if b is None:
        return
    for mode, value in zip(("dashed", "mixed"), values[2:]):
        if value is None:
            continue
        if profile == "P3":
            if value > 1.25 * b:
                issues.append(f"P3 В {mode} — {value:.3f} мс > {1.25*b:.3f} мс.")
        elif value - b > max(.5, .10 * b):
            issues.append(f"{profile} В {mode} − Б = {value-b:.3f} мс > {max(.5, .10*b):.3f} мс.")


def report(folder):
    groups = {(p, m): {} for p in PROFILES for m in MODES}
    issues, notes, rows = [], [], []
    durations = set()
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            group = groups[data["profile"], data["mode"]]
            run = data["run"]
            if run not in RUNS or run in group:
                raise ValueError("повтор или номер вне диапазона 1–5")
            group[run] = inspect_run(data, notes, issues)
            durations.add((data["seconds"], data["warmup"]))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            issues.append(f"{path.name} — файл исключён ({exc}).")
    for profile in PROFILES:
        values = []
        for mode, label in MODES.items():
            group = groups[profile, mode]
            missing = sorted(RUNS - group.keys())
            if missing:
                issues.append(f"{profile} {label} — отсутствуют прогоны {', '.join(map(str, missing))}.")
            values.append(median(group.values()) if group else None)
        compare(profile, values, issues)
        cells = ["—" if v is None else f"{v:.3f}" for v in values]
        rows.append("| " + " | ".join([profile] + cells) + " |")

    print("# Таблица 13. DPG-LINE-01 — время кадра, p95, мс\n")
    print("| Профиль | А | Б | В dashed | В mixed |\n|---|---:|---:|---:|---:|")
    print(*rows, sep="\n")
    print("\nДля каждого прогона p95 — элемент с номером ceil(0,95 × n) в отсортированном "
          "ряду ms, считая с 1. В таблице приведена медиана доступных p95. "
          "Сравнения выполнены до округления. Прочерк означает отсутствие данных.\n")
    count = sum(map(len, groups.values()))
    print(f"Учтено {count} из 60 прогонов. Требуется по 5 прогонов по 60 с после 10 с прогрева.")
    for seconds, warmup in sorted(durations):
        print(f"Фактическая длительность замера — {seconds:g} с, прогрев — {warmup:g} с.")
    if count != 60 or durations != {(60, 10)}:
        print("\n**Объём неполный. Результаты предварительные, приёмка по ним невозможна.**")
    print("\n## Пороги и отклонения\n")
    print("Для Б и обоих В предел в P1 составляет 16,7 мс, в P2 — 33,3 мс. "
          "В P1 и P2 Б − А ≤ max(0,3 мс, 3 % А), В − Б ≤ max(0,5 мс, 10 % Б). "
          "В P3 каждый В ≤ 1,25 × Б.\n")
    for issue in issues:
        print("-", issue)
    if notes:
        print("\n## Частота обновлений P2 и загрузки P3\n")
        for note in notes:
            print("-", note)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not args.folder.is_dir():
        parser.error("Укажите каталог JSON")
    sys.stdout.reconfigure(encoding="utf-8")
    report(args.folder)
