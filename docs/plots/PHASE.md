# Стабильная прокрутка линий в dpgs

DPG-PLOT-03 · Windows x64 · Direct3D 11 · CPython 3.10–3.14

## Запуск

В распакованном архиве выполните следующие команды PowerShell. Если виртуальная среда уже создана, используйте её интерпретатор.

~~~powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r offline.txt
& $py -I phase_demo.py
~~~

В репозитории демонстрация находится в `testing/plots/phase_demo.py`. Кнопка **Use ring** переводит обе линии на общее кольцо. **Use arrays** сохраняет текущие данные при отвязке. Измените масштаб нижнего графика и сравните фазы одинаковых участков в двух проекциях. Для автоматической проверки передайте `--frames 16`.

## Переход с rc3

Обе формы импорта сохраняются. Уровни Plot API и Line Style API равны 0 и 1. Команда `get_plot_capabilities()` доступна до создания и после уничтожения контекста. Она возвращает новый словарь при каждом вызове.

| Ключ | Возможность |
| --- | --- |
| `per_run_phase` | Независимая фаза каждого участка линии |
| `continue_signal` | Переход с непустого массива на заполненное кольцо |
| `replace_tail_xy` | Замена последней пары X и Y с дозаписью |
| `phase_diagnostics` | Состояние участков завершённого кадра |
| `snapshot_dpi` | Масштаб окна в снимке графика |

~~~python
import dpgs as dpg

caps = getattr(dpg, "get_plot_capabilities", lambda: {})()
options = {"phase_mode": "per_run"} if caps.get("per_run_phase") else {}
style = dict(kind="dashed", width=2, phase=0, cap="butt",
             antialias=False, protect_peaks=False)

def create_line(y_axis):
    return dpg.add_line_series([], [], parent=y_axis, label="Signal",
                               line_style=style, **options)
~~~

У `add_line_series` и `add_uniform_line_series` исходный режим — `phase_mode="legacy"`. В нём остаётся прежнее поведение rc3. В режиме `per_run` уберите ручную компенсацию удалённых отсчётов. В `line_style.phase` оставьте только выбранный пользователем сдвиг. При переключении действующей серии передайте режим и полный стиль за один вызов `dpg.configure_item(line, phase_mode="per_run", line_style=style)`. Новый режим начинает историю заново. Повторный выбор того же режима сохраняет её. Если старый wheel не сообщает о возможности, не передавайте новый аргумент.

Разрывы на NaN, бесконечности и недопустимой проекции разделяют линию. Для каждого участка рендерер сравнивает пары X и Y в исходном порядке. Он выбирает длиннейший совпавший путь минимум из двух различных вершин. Если одинаково длинные пути дают разные фазы, сбрасывается только спорный участок. Для кольца достаточно одного уцелевшего отсчёта с прежней ревизией записи. Две копии одной линии учитывают масштаб своих осей. Цвет, толщина и пользовательский сдвиг не меняют геометрическую фазу.

## Публикация данных

При созданном контексте вызовите функцию для оси Y. Один вызов с `replace_tail=1` уточняет последнюю точку и добавляет остальные за одну ревизию.

~~~python
def seed_signal(y_axis):
    if not (caps.get("replace_tail_xy") and caps.get("per_run_phase")):
        raise RuntimeError("Требуется поддержка DPG-PLOT-03")
    line = create_line(y_axis)
    ring = dpg.add_series_buffer(4)
    dpg.bind_series_buffer(line, ring)
    a = dpg.append_series_data(ring, [[0, 1, 2], [10, 11, 12]])
    b = dpg.append_series_data(ring, [[2, 3], [13, 14]],
                               replace_tail=1, expected_revision=a["revision"])
    c = dpg.append_series_data(ring, [[3, 4], [15, 16]],
                               replace_tail=1, expected_revision=b["revision"])
    assert c == dict(written=2, dropped=1, size=4, revision=3)
    assert dpg.read_series_data(ring) == [[1, 2, 3, 4], [11, 13, 15, 16]]
    return line, ring
~~~

- Значение `0` сохраняет обычную дозапись. Значение `1` требует двух явных каналов, непустого буфера и пакета одинаковой длины для X и Y. Логические значения недопустимы. Равномерная сетка и многоканальные данные поддерживают обычную дозапись.
- Для X нужны конечные числа. Порядок и повторы сохраняются. В Y разрешены разрывы. Списки, кортежи и одномерные float32/float64 с положительным шагом проверяются целиком.
- Замена одной точки на одну сохраняет размер и следующий индекс. Счётчик `dropped` включает только отброшенный слева префикс. Успешная замена увеличивает ревизию даже при тех же координатах. Два явных канала требуют дополнительно 8 байт на слот для номера записи.
- При конфликте ревизии возникает `RuntimeError`. Получите актуальные данные и заново определите, какой хвост следует уточнить. Даже без `expected_revision` замена отклоняется, если другая запись изменила буфер во время подготовки. Отказ не публикует часть пакета.
- Обычная привязка требует пустую серию. Для продолжения сигнала на заполненном кольце вызовите `dpg.bind_series_buffer(line, ring, continue_signal=True)`. Нужна стилизованная линия `per_run` с собственными непустыми данными, без `source`, потребителей и действующей привязки. При отсутствии перекрытия данные переключаются со сбросом фазы. Вызов `dpg.unbind_series_buffer(line, keep_data=True)` сохраняет выбранные колонки. При `keep_data=False` история очищается.

## Диагностика

~~~python
def inspect_phase(plot, line, x_axis=0, y_axis=0):
    snap = dpg.get_plot_snapshot(plot, x_axis=x_axis, y_axis=y_axis)
    status = dpg.get_line_style_status(line, include_phase=True)
    if snap is None or status["frame"] != snap["frame"] or not status["phase_active"]:
        return None
    return snap["dpi_scale"], status["revision"], status["runs"]
~~~

Без флага статус содержит только `mode` и `reason`. С флагом доступны также `frame`, `phase_mode`, `phase_active`, `revision` и `runs`. Для скрытой линии или до первого показа кадр равен `None`. Для массива ревизия равна `None`. Сравнивайте ревизии двух видимых копий в одном и том же кадре. Вызов `get_values([a, b])` показывает текущие данные, которые уже могут опережать изображение.

Границы `[start, stop)` и `anchor_index` считаются от первой доступной точки до обрезки. В кольце `anchor_absolute` даёт номер отсчёта с начала истории. `effective_phase` включает пользовательскую фазу и измеряется в логических пикселях. Координаты `rect`, `mouse_px` и `plot_to_pixels` уже выражены в физических пикселях. Умножать их на `dpi_scale` повторно не требуется.

Флаг `carried` описывает текущий кадр. Поля `last_reset_reason` и `last_reset_frame` хранят последнее событие сброса. Возможные причины — `initial`, `cleared`, `source_changed`, `phase_mode_changed`, `pattern_changed`, `dpi_changed`, `transform_changed`, `scale_changed`, `device_reset`, `cache_evicted`, `ambiguous_overlap`, `no_overlap`. При временном `fallback` не включайте ручную компенсацию на один кадр.

В `get_line_style_metrics()` сравнивайте разности накопительных счётчиков `full_builds`, `local_builds`, `rebuilt_edges` режима `per_run`. На неизменных осях при замене одной вершины пересчитывается только стык. Передача на GPU учитывается отдельно в `uploaded_bytes`. При WRITE_DISCARD отправляется весь актуальный набор видимых сегментов.

## Проверка из корня репозитория

~~~powershell
$abi = python -c "import sys; print('cp3' + str(sys.version_info.minor))"
$new = (Get-Item "dist/dpgs/dpgs-2.3.1.1rc4-$abi-$abi-win_amd64.whl").FullName
$old = (Get-Item "dist/dpgs-v2.3.1.1rc3/dpgs-2.3.1.1rc3-$abi-$abi-win_amd64.whl").FullName
python testing/plots/check_release.py $new --full --rollback $old --output local-docs/reports/plot03/verify.json
python -m venv .venv-rc4
python -m venv .venv-rc3
$py = ".\.venv-rc4\Scripts\python.exe"
$base = ".\.venv-rc3\Scripts\python.exe"
& $py -m pip install --no-index --no-deps $new
& $base -m pip install --no-index --no-deps $old
& $py testing/plots/phase_demo.py --frames 16
& $py testing/plots/phase_matrix.py --out local-docs/reports/plot03/display-100
& $py testing/plots/tail_benchmark.py --out local-docs/reports/plot03/timing --baseline-python $base
& $py testing/plots/tail_benchmark.py --out local-docs/reports/plot03/hour --endurance
~~~

Матрицу запускают отдельно при фактических 96, 120 и 144 DPI с разными каталогами результатов. Параметры `--x-pos` и `--y-pos` выбирают монитор. Для нагрузочного сравнения нужны два ПК с открытым видимым окном. Флаг `--smoke` у последних двух скриптов сокращает запуск для проверки стенда. Измерения со скрытым окном или в укороченном режиме не подтверждают производительность. Для отката установите проверенный предыдущий wheel в нужную виртуальную среду командой `& $py -m pip install --no-index --no-deps --force-reinstall $old`.
