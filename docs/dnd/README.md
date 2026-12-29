# dpgs · Перенос файлов из Windows

Предварительная версия для Windows x64, CPython 3.10–3.14 и Direct3D 11. В сборке `2.3.1.1rc3` значение `get_file_drop_api_version()` равно `0` до завершения полной приёмки. Наличие команд в этой сборке проверяется через `hasattr(dpg, "set_item_file_drop_callback")`. Для будущего стабильного API проверяйте версию не ниже 1.

## Быстрый запуск

Распакуйте ZIP и откройте PowerShell в каталоге с `offline.txt`. Команды создают новое окружение и устанавливают подходящий wheel с проверкой SHA-256.

```powershell
python -m venv .venv-dnd
$py = ".\.venv-dnd\Scripts\python.exe"
& $py -m pip install -r offline.txt
& $py demo.py
& $py demo.py --feedback --manual
```

Первая команда запуска демонстрирует приём .csv, .dbc и .blf на кнопке и приём файлов и папок на остальной клиентской области. Второй пример принимает на кнопке только один CSV и показывает вход, движение и уход. Для обоих вариантов доступны автоматическая доставка и ручное выполнение через `--manual`. Каждый пример закрывается крестиком окна.

## Использование

```python
import dpgs as dpg

def receive(sender, app_data, user_data):
    print(user_data, sender, app_data["position"], len(app_data["paths"]))

dpg.create_context()
try:
    dpg.create_viewport(title="Import", width=760, height=440)
    dpg.set_viewport_file_drop_callback(receive, user_data="viewport", accept_directories=True)
    with dpg.window(label="Import", width=510, height=240):
        dpg.add_button(label="Drop CSV here", width=360, height=110, tag="csv",
                       file_drop_callback=receive, file_drop_user_data="panel",
                       accepted_extensions=[".csv"])
    dpg.setup_dearpygui()
    dpg.show_viewport()
    dpg.start_dearpygui()
finally:
    dpg.destroy_context()
```

В том же контексте до запуска цикла можно заменить параметры и подписаться на перемещения.

```python
def feedback(sender, data, user_data):
    print(data["event"], data["local_position"], data["reason"])

dpg.set_item_file_drop_callback(
    "csv", receive, user_data="single", accepted_extensions=[".csv"],
    multiple=False, drag_enter_callback=feedback, drag_over_callback=feedback,
    drag_leave_callback=feedback, highlight=True)
dpg.configure_item("csv", file_drop_highlight=False)
assert not dpg.get_item_file_drop_configuration("csv")["highlight"]
```

Окно, дочернее окно, кнопка, поле ввода текста, изображение и график могут быть целями. Функции `set_item_file_drop_callback` и `set_viewport_file_drop_callback` заменяют все настройки. Вызов с обработчиком `None` отключает приём. В `configure_item` меняются только переданные поля. Получить копию можно через `get_item_file_drop_configuration(item)` или `get_viewport_file_drop_configuration()`.

| Параметр создания или configure_item | Имя в функции установки | По умолчанию |
| --- | --- | --- |
| file_drop_callback | callback | None |
| file_drop_user_data | user_data | None |
| accepted_extensions | accepted_extensions | None, все файлы |
| accept_directories | accept_directories | False |
| file_drop_multiple | multiple | True |
| file_drag_enter_callback | drag_enter_callback | None |
| file_drag_over_callback | drag_over_callback | None |
| file_drag_leave_callback | drag_leave_callback | None |
| file_drop_highlight | highlight | True |

Обработчик получает числовой UUID, для viewport это 0, словарь события и тот же объект пользовательских данных. Словарь содержит `event`, `session_id`, `sequence`, `target`, `frame`, `position`, `local_position`, `modifiers` и `reason`. Событие `drop` дополнительно содержит `paths`, `files`, `directories`, `received_count` и `rejected_count`. При передаче пакета сохраняются порядок и повторы. Папки не раскрываются. При отказе по фильтру выбранного элемента повторной доставки через viewport нет. Обработку содержимого файлов планирует приложение.

Суффиксы указывают с точкой, регистр не важен, поддерживаются составные суффиксы. Пустой список с `accept_directories=True` позволяет принимать только папки. При `multiple=False` проверяется исходный размер пакета. Ограничения составляют 4096 объектов и 8 МиБ строк UTF-16 с нулями на пакет, 32 МиБ строк на ожидающие пакеты и 500 нативных событий на контекст. Сетевые или облачные атрибуты могут задержать момент отпускания мыши. Виртуальные вложения без реальных путей не поддерживаются.

Доступность после создания контекста показывает `get_file_drop_status()`. Поля состояния включают `supported`, `backend`, `state`, `target_count`, `active`, `last_error`. Регистрация на потоке окна применяется при показе или обработке ближайшего кадра. При несовместимой модели COM используйте поток окна с поддержкой OLE STA. Уничтожайте контекст на том же потоке, где показан viewport. После отказа регистрации возможна повторная попытка при явной перенастройке.

## Доставка событий и повторное создание окна

С версии rc3 автоматический обработчик может начать работу до возврата из `render_dearpygui_frame()`. Библиотека передаёт события из очереди Windows в очередь Python до отрисовки и перед выводом кадра. Обработчик по-прежнему запускается на потоке обратных вызовов. Конкуренция за GIL, длительная работа предыдущего обработчика или ожидание следующего опроса сообщений Windows могут увеличить задержку.

В ручном режиме приложение само вызывает `dpg.run_callbacks(dpg.get_callback_queue())`. При медленном кадре время до этого вызова по-прежнему зависит от цикла приложения.

При повторном создании окна на NVIDIA библиотека сохраняет одно устройство Direct3D 11 для того же адаптера. Это предотвращает накопление объектов драйвера на проверенной конфигурации. Между окнами остаётся постоянный расход ресурсов на устройство. Окно и его буферы освобождаются при уничтожении контекста. При смене адаптера, потере устройства или завершении интерпретатора устройство освобождается.

## Сборка и возврат

В рабочем дереве форка запустите из x64 Native Tools Command Prompt с MSVC, Windows SDK, Ninja, CMake и выбранным Python команды `python scripts/lines/build.py` и `python testing/lines/check_wheel.py <путь-к-wheel>`. Для пяти версий соберите отдельные wheel. Соберите их вместе с .sha256 в чистый каталог и выполните `python scripts/lines/release.py <каталог>`. Команда не публикует релиз. Файл `requirements.txt` с адресами GitHub станет доступным для установки после отдельной публикации. До этого используйте `offline.txt`.

Для возврата в том же окружении установите сохранённый wheel `dpgs 2.3.1.1rc2` своей версии Python через `python -m pip install --no-index --force-reinstall <путь-к-предыдущему-wheel>`. После перезапуска проверьте `python -c "import dpgs as d; print(d.__version__)"`. Удаление выполняется командой `python -m pip uninstall dpgs`. Оригинальный пакет `dearpygui` остаётся независимым.
