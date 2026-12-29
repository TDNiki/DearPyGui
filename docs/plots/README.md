# dpgs plots on Windows x64

This fork extends Dear PyGui 2.3.1 with frame snapshots, linked axes, bounded histories and plot events. The [example](../../testing/plots/demo.py) shows a synthetic waveform, its envelope on Y2 and a static reference. Clear **Follow** to pan or zoom both panels together. Hover over the upper plot to read its right axis.

For live dashed plots, see [phase tracking and tail replacement](PHASE.md).
It covers the five build capabilities, switching a series between arrays and
a ring, reading DPI and run diagnostics, and migrating from rc3.

## Install the preview

Use standard 64-bit CPython 3.10 through 3.14, the Visual C++ x64 runtime and Direct3D 11. NumPy is optional. After [building a wheel](#building-and-verification), run from the project root

```powershell
python -m venv .venv-plots
$py = ".\.venv-plots\Scripts\python.exe"
& $py -m pip install --no-index --find-links dist/dpgs --pre dpgs
& $py -I -c "import dpgs as d; print(d.get_plot_api_version(), d.get_line_style_api_version())"
& $py -I testing/plots/demo.py
```

The expected output is `0 1`. The **plot API is provisional**. Use `hasattr(dpg, "add_series_buffer")` or check the command you need. Line style API 1 remains available. For offline installation, extract the win64 ZIP and run `python -m pip install -r offline.txt` from the extracted directory in a fresh environment. The offline installer checks the wheel against its pinned SHA-256 hash.

This preview has only been exercised on Windows x64 with Direct3D 11. Multi-DPI visual checks, sustained throughput on two PCs and an hour of continuous streaming remain open. Occluded windows make timing and on-screen appearance unreliable. Avoid using this build to establish a frame-time budget.

## Command guide

The examples use `import dpgs as d`. The longer form `import dpgs.dpgs as d` loads the same commands. Commands use an active context between `d.create_context()` and `d.destroy_context()`, except for the API version and capability checks. Widget parameters accept integer IDs or aliases. Pass a widget ID for a secondary axis. Zero selects the main axis. New state dictionaries contain numeric IDs and are independent copies. Snapshot operations use the most recent **completed** frame. A skipped item has no current snapshot. The examples below use variables created in the corresponding setup blocks.

For the new operations handle `TypeError` for argument types, `ValueError` for invalid ranges, incompatible elements or options, `KeyError` for unknown IDs, `RuntimeError` for stale frames, revisions or context, and `MemoryError` for allocation failures. A lookup documented to return `None` is a normal result. Existing DPG commands can also report their usual DPG errors.

### Coordinates, links and layout

```python
with d.window() as window:
    with d.aligned_plots(vertical=True) as panels:
        with d.plot(width=-1, height=235) as plot:
            legend = d.add_plot_legend(sort=True, reverse=True)
            x = d.add_plot_axis(d.mvXAxis)
            y = d.add_plot_axis(d.mvYAxis)
            y2 = d.add_plot_axis(d.mvYAxis2, opposite=True)
            line = d.add_line_series([], [], parent=y, label="Live")
        with d.plot(width=-1, height=235):
            other = d.add_plot_axis(d.mvXAxis)
            y3 = d.add_plot_axis(d.mvYAxis)
            d.add_uniform_line_series([1., 2., 1.], x_step=.5, parent=y3)
d.set_series_axes(line, x_axis=x, y_axis=y2)
assert d.get_series_axes(line) == (x, y2)
group = d.link_plot_axes([x, other], initial=(0., 1.))
d.set_linked_limits(group, 0., 2.)
print(d.get_plot_axis_link(other))
```

| Signature | Use and lifetime |
| --- | --- |
| `get_plot_api_version()` | Read before startup, e.g. `getattr(d, "get_plot_api_version", lambda: 0)()`. |
| `add_aligned_plots(*, vertical=True, tag=0, parent=0, show=True)` and `aligned_plots(...)` | `d.add_aligned_plots(parent=window)` returns a container. Put plots directly inside. Vertical aligns left/right edges, horizontal aligns top/bottom. Do not nest or mix with subplots. Alignment leaves limits independent. |
| `set_series_axes(series, *, x_axis=0, y_axis=0)` and `get_series_axes(series)` | Select a pair in the same plot. A hidden axis suppresses drawing, a deleted secondary axis falls back to the primary. `d.set_series_axes(line)` restores the main pair. |
| `link_plot_axes(axes, *, bounds="both", initial=None)` | Use at least two compatible axes with the same scale and knots. `bounds` accepts `"min"`, `"max"` and `"both"`. First release fixed limits with `d.set_axis_limits_auto(x)`. Initial values use data units. |
| `get_plot_axis_link(axis)` | Returns `id, axes, bounds, limits, revision` or `None`. A pending group has revision 0. Partial links wait for local limits and expose the free end as `None`. |
| `set_linked_limits(link, minimum, maximum)` | Supply an increasing finite pair even for a partial link. Only the last accepted command in the frame takes effect. Incompatible limits raise `ValueError`. |
| `unlink_plot_axes(link, *, axis=0)` | `d.unlink_plot_axes(group, axis=x)` removes one member. Omitting `axis` dissolves the link. Links with fewer than two axes dissolve automatically. |

Read after `d.render_dearpygui_frame()`. Coordinates use the client area's top-left origin in DPG units, with Y increasing downward. Do not apply a second DPI multiplier.

```python
s = d.get_plot_snapshot(plot, x_axis=x, y_axis=y2)
if s and s["mouse_px"] is not None:
    opts = dict(x_axis=x, y_axis=y2, frame=s["frame"])
    point = d.pixels_to_plot(plot, *s["mouse_px"], **opts)
    print(d.plot_to_pixels(plot, *point, clip=True, **opts))
    print(d.get_plot_mouse_pos(plot=plot, y_axis=y2))
    print(d.get_plot_selection(plot, y_axis=y2))
```

| Signature | Result |
| --- | --- |
| `get_plot_snapshot(plot, *, x_axis=0, y_axis=0)` | Frame, plot and axis IDs, `rect` in pixels, limits and inversion, hover flags and IDs, `mouse_px`, `mouse_data`, `selection`. Returns `None` before display or on a skipped frame. |
| `get_plot_mouse_pos(*, plot=0, x_axis=0, y_axis=0)` | With a plot, data pair inside the plot or `None`. Without arguments, the original global DPG result. |
| `plot_to_pixels(plot, x, y, *, x_axis=0, y_axis=0, frame=None, clip=False)` | Finite data to DPG pixels. Invalid logarithms raise `ValueError`. A superseded frame raises `RuntimeError`. |
| `pixels_to_plot(plot, px, py, *, x_axis=0, y_axis=0, frame=None, clip=False)` | Inverse mapping with the same options. Both conversions extrapolate by default. `clip=True` keeps edges and returns `None` outside. |
| `get_plot_selection(plot, *, x_axis=0, y_axis=0)` | Active normalized `(xmin, ymin, xmax, ymax)` in data units, or `None`. |
| `cancel_plot_selection(plot, *, frame=None)` | `d.cancel_plot_selection(plot, frame=s["frame"])` requests cancellation before release. Returns false if already cancelled or inactive. |

### Streaming

```python
buf = d.add_series_buffer(4, x_start=0., x_step=.5)
d.bind_series_buffer(line, buf)
r = d.append_series_data(buf, [[10., 11., 12.]], expected_revision=0)
d.append_series_data(buf, [[13., 14., 15.]], expected_revision=r["revision"])
assert d.read_series_data(buf, start=2) == [[2., 2.5], [14., 15.]]
print(d.get_series_buffer_info(buf))
d.unbind_series_buffer(line, keep_data=True)
d.clear_series_buffer(buf)
```

| Signature | Contract |
| --- | --- |
| `add_series_buffer(capacity, *, channels=2, x_start=None, x_step=None, tag=0, parent=0)` | Allocate 1 to 2,147,483,647 points in a value registry. Channels 2–5 include X. Set both grid parameters for implicit X. Step is finite, nonzero and can be negative. |
| `bind_series_buffer(series, buffer, *, channels=None)` | Bind an empty line, scatter, stair, bar, digital or shade. Example mapping `channels=(0, 2)` selects X and the second Y. Multiple consumers can share one buffer. A bound series cannot use `source`, `set_value` or direct data replacement. |
| `append_series_data(buffer, columns, *, expected_revision=None)` | Pass equal-length columns, omitting X for a grid. Lists, tuples and positively strided one-dimensional float32/64 buffers work. Explicit X must be finite. Nonfinite Y is retained. The result gives `written, dropped, size, revision`. Empty batches keep the revision. Stale writes fail atomically. |
| `get_series_buffer_info(buffer)` | Capacity, channel count, size, absolute `first_index`, `next_index`, revision, `dropped_total`, grid start and step. |
| `read_series_data(buffer, *, start=0, count=None)` | Independent column lists including X, oldest first. Nonnegative offsets and lengths are clipped at the end. |
| `unbind_series_buffer(series, *, keep_data=True)` | Retain a static copy or detach empty. Deleting a bound buffer also detaches its consumers empty. |
| `clear_series_buffer(buffer)` | Reset indices, history and dropped count. A nonempty clear increases the revision. |
| `add_uniform_line_series(y, *, x_start=0., x_step=1., ...)` | Static line with the usual line options, including `parent`, `source`, `no_fit`, `no_legend` and `line_style`. Later `set_value` supplies both columns. |

Keep input memory stable until an append returns. Stop producer threads before normal teardown. Avoid destroying a context while holding the DPG mutex. UI callbacks run after their originating draw pass. Do not assume one visible frame per append.

### Legend, events and tools

```python
def handle(sender, app_data, user_data):
    print(sender, app_data)

dummy = d.add_dummy_series(label="Guide", parent=y)
d.set_plot_series_visible(line, False)
handler = d.add_plot_event_handler(plot, ["legend_toggle", "limits_changed"], callback=handle)
tool = d.add_drag_line(parent=plot, default_value=1.)
d.configure_item(plot, mouse_text_location=d.mvPlot_Location_NorthWest,
                 mouse_text_no_aux_axes=True, mouse_text_always=True)
# After a frame
print(d.get_plot_series_state(line), d.get_plot_tool_state(tool))
d.delete_item(handler)
```

| Signature | Use |
| --- | --- |
| `add_dummy_series(*, label, parent=0, tag=0, show=True)` | A nonempty legend entry without geometry or fit contribution. |
| `get_plot_series_state(series)` | Last draw state, color, legend hover and switch state. A click changes the switch immediately. The next frame reflects it in the drawn geometry. |
| `set_plot_series_visible(series, visible)` | Changes the legend switch independently of the DPG `show` flag. Works with `no_buttons`. Use `no_legend` to omit an entry or `no_fit` to exclude geometry from fit. |
| `get_plot_tool_state(tool)` | Last frame's hover, activity and button state for drag points, lines and rectangles. |
| `is_subplots_hovered(subplots)` | `d.is_subplots_hovered(grid)` reads the last completed group's hover flag. |
| `add_plot_event_handler(plot, events, *, callback, user_data=None, tag=0)` | Accepts one event name or a list or tuple. Names are `axis_hover`, `legend_hover`, `legend_toggle`, `limits_changed`, `tool_press`, `tool_release` and `selection_end`. Handlers use numeric senders. Delete the handler to unsubscribe. For manual dispatch use `d.run_callbacks(d.get_callback_queue())` after rendering. |

Pass `plot_source="plot"`, `"axis"` or `"legend_item"` on `d.drag_payload` or `d.add_drag_payload` with the corresponding parent, e.g. `d.add_drag_payload(parent=line, plot_source="legend_item", payload_type="series", drag_data=line)`. A receiving item with the matching payload type gets the drag data. Reset `mouse_text_location` to `None` for the lower right. `mouse_text_no_format` leaves the tick format intact. `no_mouse_pos` suppresses mouse text even with `mouse_text_always` enabled.

### Ticks, transforms and series options

```python
d.set_axis_ticks(y, [("Low", 0), ("High", 1)], keep_default=True)
d.set_axis_ticks_range(y, 0., 1., 5)
d.set_axis_formatter(y, lambda value, unit: f"{value:.2f} {unit}", user_data="V")
d.set_axis_transform(y, [(0., 0.), (1., 2.), (3., 3.)])
d.reset_axis_transform(y)
d.set_axis_formatter(y, None)
d.reset_axis_ticks(y)
hist = d.add_histogram_series([.1, .2, .8], bins=2, min_range=0., max_range=1., parent=y3)
# After rendering a visible histogram
print(d.get_histogram_result(hist))
```

| Signature | Use |
| --- | --- |
| `set_axis_ticks(axis, label_pairs, *, keep_default=False)` | Pairs of UTF-8 labels and finite data positions. The last label at a repeated position wins. Manual labels take priority over automatic ones. |
| `set_axis_ticks_range(axis, minimum, maximum, count, *, labels=None, keep_default=False)` | Include both endpoints of an increasing range, with at least two ticks. Supply exactly `count` labels or leave labels automatic. |
| `reset_axis_ticks(axis)` | Return to automatic positioning. |
| `set_axis_formatter(axis, formatter=None, *, user_data=None)` | Dispatch `formatter(value, user_data)` asynchronously. Return text. Until ready or on failure, the native format is used. Setting `None` resets it. |
| `set_axis_transform(axis, knots, *, outside="linear")` | Two or more finite (data, display) pairs increasing strictly in both coordinates, on a linear axis. Extrapolation follows the first and last segments. Unlink before changing only one transform. |
| `reset_axis_transform(axis)` | Restore the ordinary linear mapping while retaining limits and inversion. |
| `get_histogram_result(series)` | Frame, maximum, density and cumulative flags of a rendered 1D or 2D histogram. Returns `None` on skipped frames or undefined normalization. |

Use `d.add_stem_series([0., 1.], [1., 2.], reference=-2., parent=y)` to set a baseline. Shading accepts either a second curve or a constant, e.g. `d.add_shade_series([0., 1.], [1., 2.], reference=0., parent=y)`. To switch from a curve clear `y2` in the same call. Detach a streaming consumer before changing its channel count. Pie series support `exploding=True` and `label_formatter=lambda value: f"{value:.1f}"`. The native fallback uses `format`. Use a single floating-point conversion such as `"%.2f"` and `%%` for a literal percent.

### Palettes and input

```python
maps = d.list_plot_colormaps()
index = d.find_plot_colormap(maps[0]["name"])
print(d.get_plot_colormap_info(index), d.get_plot_marker_name(d.mvPlotMarker_Circle))
controls = d.get_plot_input_preset("reverse")
controls.update(zoom_rate=.25, box_select_mod=d.mvKey_ModAlt)
d.configure_item(plot, **controls)
colors = d.get_plot_color_preset("dark")
with d.theme() as theme:
    with d.theme_component(d.mvPlot):
        for slot, rgba in colors.items():
            if rgba is not None:
                d.add_theme_color(slot, rgba, category=d.mvThemeCat_Plots)
d.bind_item_theme(plot, theme)
```

| Signature | Result |
| --- | --- |
| `list_plot_colormaps()` | Built-in and user-defined maps in native index order. An entry can survive its DPG item with `tag=None`. |
| `find_plot_colormap(name)` | Case-sensitive exact name lookup. Returns an index or `None`. |
| `get_plot_colormap_info(colormap)` | Accepts an index or exact name. Invalid index raises `ValueError`, unknown name raises `KeyError`. Use `no_label=True` on `add_colormap_scale` to hide the title. |
| `get_plot_marker_name(marker)` | Name of a native marker constant including `mvPlotMarker_None`. |
| `get_plot_input_preset(name)` | New dictionary for `"default"` or `"reverse"`. Button indices are 0–4. Modifiers belong to the target plot. |
| `get_plot_color_preset(name)` | New map of plot color IDs to RGBA integers (0–255) or `None` for automatic choices. Names are `"auto"`, `"classic"`, `"light"` and `"dark"`. |

## Building and verification

Use a full Git checkout with the upstream `v2.3.1` tag and the pinned dependency commits accessible. Open a Visual Studio 2022 x64 developer prompt with MSVC, Windows SDK including `fxc`, Ninja, CMake and the target interpreter on PATH. The builder exports Dear PyGui `719d068967ace64eb9ff4171f2052a0799fd6c35` and its submodules including ImPlot `4707b245fbcd69075b1a8a74fa8d2435561b3134`. It applies `integration.patch`, `plot.patch` and `dpgs.patch` from `scripts/lines`, copies `src/lines` and `src/plots` and generates bindings from the compiled registry. Use the build script for this fork. The upstream checkout alone does not include these overlays.

```powershell
python scripts/lines/build.py
$abi = python -c "import sys; print('cp3' + str(sys.version_info.minor))"
$version = (Get-Content scripts/lines/dpgs-version.txt -Raw).Trim()
$wheel = (Get-Item "dist/dpgs/dpgs-$version-$abi-$abi-win_amd64.whl").FullName
python -I testing/plots/check_release.py $wheel --full --output "local-docs/reports/dpgs/$abi.json"
```

Repeat for each ABI. The `dpgs` package contains `__init__.py`, `dpgs.py`, `_dearpygui.pyi`, `type_info.py` and `_dearpygui.pyd`. Its `.dist-info/revision.txt` records input and generated file hashes. The release checker runs in a disposable virtual environment. Omit `--full` for the non-window checks. Supply `--numpy path/to/matching_numpy.whl` for the array run. Full checks require an interactive Windows desktop. A framebuffer test alone cannot establish visible-window quality.

Run `python scripts/lines/release.py dist/dpgs --tag "dpgs-v$version"` in a clean build directory with all five wheels and their matching `.sha256` files. Keep older packages in their own directory. Verify the offline bundle and rollback with `python -I testing/plots/check_install.py path/to/win64.zip path/to/previous.whl`. The previous wheel requires its sibling `.whl.sha256` file. To check coexistence in both import orders and after uninstalling each package, run `python -I testing/plots/check_namespace.py $wheel path/to/original.whl` with the matching upstream wheel.

For performance experiments, install the previous and candidate wheels into separate environments on the same display. Replace the paths below with those environments and the matching wheels. Use an empty output directory per experiment. Keep the viewport visible throughout.

```powershell
python testing/plots/compare.py --baseline-python $oldPython --baseline-wheel $oldWheel --candidate-python $py --candidate-wheel $wheel --out local-docs/reports/plots/compare
& $py -I testing/plots/stream_benchmark.py --wheel $wheel --out local-docs/reports/plots/write
& $py -I testing/plots/stream_benchmark.py --wheel $wheel --control --out local-docs/reports/plots/control
& $py -I testing/plots/stream_benchmark.py --wheel $wheel --endurance --out local-docs/reports/plots/endurance
```

## Rollback

Close applications using the preview. To return to an existing upstream installation, switch the import back to `import dearpygui.dearpygui as dpg` and uninstall `dpgs`. To use the historical Lines build instead, use a dedicated environment. Its wheel replaces any installed `dearpygui` in that environment.

```powershell
& $py -m pip uninstall -y dpgs
& $py -m pip install --force-reinstall -r https://github.com/TDNiki/DearPyGui/releases/download/v2.3.1-lines.3/requirements.txt
& $py -I -c "import dearpygui as p, dearpygui.dearpygui as d; print(p.__version__, d.get_line_style_api_version())"
& $py -I testing/lines/demo.py
```

Expect `2.3.1+lines.3 1` and the five line styles. Keep [the previous release](https://github.com/TDNiki/DearPyGui/releases/tag/v2.3.1-lines.3) and its SHA256SUMS available for offline rollback.
