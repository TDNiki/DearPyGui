# DPG-PLOT-02. Public wrappers and the private positional protocol to the renderer.
_plot = internal_dpg._plot
_Tag = Union[int, str]


def get_plot_capabilities() -> dict[str, bool]:
    """Get feature flags for this build, even without an active GUI context."""
    return internal_dpg.get_plot_capabilities()


def get_plot_api_version() -> int:
    """Return the supported complete plot API level. Available before create_context."""
    return internal_dpg.get_plot_api_version()


def get_plot_snapshot(plot: _Tag, *, x_axis: _Tag = 0, y_axis: _Tag = 0) -> dict | None:
    """Copy the selected axes, viewport rectangle and interaction state of the last frame."""
    return _plot("frame", "snapshot", plot, x_axis, y_axis, None)


def get_plot_mouse_pos(*, plot: _Tag = 0, x_axis: _Tag = 0, y_axis: _Tag = 0):
    """Return the legacy position without arguments, or the cursor over a particular plot."""
    if plot == 0:
        if x_axis != 0 or y_axis != 0:
            raise ValueError("Axis tags require a plot")
        return internal_dpg.get_plot_mouse_pos()
    snap = get_plot_snapshot(plot, x_axis=x_axis, y_axis=y_axis)
    return snap and snap["mouse_data"]


def get_plot_selection(plot: _Tag, *, x_axis: _Tag = 0, y_axis: _Tag = 0) -> tuple | None:
    """Return the normalized active box in data units, or None."""
    snap = get_plot_snapshot(plot, x_axis=x_axis, y_axis=y_axis)
    return snap and snap["selection"]


def _convert_plot(op, plot, x, y, x_axis, y_axis, frame, clip):
    if type(clip) is not bool or (frame is not None and type(frame) is not int):
        raise TypeError("Expected a bool for clip and an integer or None for frame")
    return _plot("frame", op, plot, x_axis, y_axis, frame, x, y, clip)


def plot_to_pixels(plot: _Tag, x: float, y: float, *, x_axis: _Tag = 0, y_axis: _Tag = 0,
                   frame: int | None = None, clip: bool = False) -> tuple | None:
    """Transform data into viewport pixels. A stale frame raises RuntimeError."""
    return _convert_plot("pixels", plot, x, y, x_axis, y_axis, frame, clip)


def pixels_to_plot(plot: _Tag, px: float, py: float, *, x_axis: _Tag = 0, y_axis: _Tag = 0,
                   frame: int | None = None, clip: bool = False) -> tuple | None:
    """Invert the selected frame transform. clip includes the four edges."""
    return _convert_plot("data", plot, px, py, x_axis, y_axis, frame, clip)


def set_series_axes(series: _Tag, *, x_axis: _Tag = 0, y_axis: _Tag = 0) -> None:
    """Select a pair from the same plot without changing the series parent."""
    internal_dpg.set_series_axes(series, x_axis=x_axis, y_axis=y_axis)


def get_series_axes(series: _Tag) -> tuple[int, int]:
    """Return numeric axis IDs. Implicit main axes use zero."""
    return internal_dpg.get_series_axes(series)


def link_plot_axes(axes, *, bounds: str = "both", initial=None) -> int:
    """Link compatible axes at both ends or only at min or max."""
    if isinstance(axes, (str, bytes)):
        raise TypeError("Expected a sequence of axes")
    if initial is None:
        return _plot("frame", "link", tuple(axes), bounds, None)
    if not isinstance(initial, (tuple, list)):
        raise TypeError("initial must be a pair")
    if len(initial) != 2 or None in initial:
        raise ValueError("Expected two finite numbers")
    return _plot("frame", "link", tuple(axes), bounds, *initial)


def get_plot_axis_link(axis: _Tag) -> dict | None:
    """Read shared limits and revision. Uninitialized links have revision zero."""
    return internal_dpg.get_plot_axis_link(axis)


def set_linked_limits(link: int, minimum: float, maximum: float) -> None:
    """Queue validated limits. Only the last accepted request commits per frame."""
    internal_dpg.set_linked_limits(link, minimum, maximum)


def unlink_plot_axes(link: int, *, axis: _Tag = 0) -> None:
    """Unlink one member or dissolve the group when axis is zero."""
    internal_dpg.unlink_plot_axes(link, axis=axis)


def _validate_link_knots(axis, knots):
    shared = _plot("frame", "knots", axis)
    if shared is not None and tuple(map(tuple, knots)) != shared:
        raise ValueError("Linked axes must use identical transforms")


def add_aligned_plots(*, vertical: bool = True, tag: _Tag = 0, parent: _Tag = 0, show: bool = True) -> _Tag:
    """Group plots by their inner edges without sharing the data range."""
    if type(vertical) is not bool or type(show) is not bool:
        raise TypeError("vertical and show must be bool")
    _plot("frame", "aligned_parent", parent)
    item = add_group(parent=parent, tag=tag, show=show)
    _plot("frame", "align", item, vertical)
    return item


@contextmanager
def aligned_plots(*, vertical: bool = True, tag: _Tag = 0, parent: _Tag = 0, show: bool = True):
    """Lay out child plots in a column or row in the same window."""
    item = add_aligned_plots(vertical=vertical, tag=tag, parent=parent, show=show)
    push_container_stack(item)
    try:
        yield item
    finally:
        pop_container_stack()


def _plot_creation(cmd, fields):
    params = {**fields, **fields.get("kwargs", {})}
    if cmd == "add_plot_axis":
        axis, scale = params["axis"], params["scale"]
        if not isinstance(axis, int) or not isinstance(scale, int):
            raise TypeError("Expected integer axis and scale constants")
        if not mvXAxis <= axis <= mvYAxis3 or scale not in (mvPlotScale_Linear, mvPlotScale_Log10, mvPlotScale_Time, mvPlotScale_SymLog):
            raise ValueError("Invalid axis or scale")
        if axis >= mvYAxis and (scale == mvPlotScale_Time or params.get("time")):
            raise ValueError("Time is only supported on X")
    _events_validate(cmd, None, params)
    _scales_validate(cmd, None, params)

def get_line_style_api_version() -> int:
    return internal_dpg.get_line_style_api_version()

def get_line_style_status(item: Union[int, str], *, include_phase: bool = False) -> dict:
    """Inspect the backend, optionally including the last completed frame and its runs."""
    return internal_dpg.get_line_style_status(item, include_phase=include_phase)

def retry_line_style_renderer() -> None:
    internal_dpg.retry_line_style_renderer()

def get_line_style_metrics() -> dict:
    return internal_dpg.get_line_style_metrics()
