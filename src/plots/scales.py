def _scale_number(value):
    import math
    if isinstance(value, (str, bytes, bool, bytearray)):
        raise TypeError("expected a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("expected a finite number")
    return number


def _scales_validate(cmd, item, kwargs):
    """Validate cross-field changes before the upstream setters mutate the item."""
    if "reference" in kwargs:
        if cmd == "add_stem_series" or kwargs["reference"] is not None:
            _scale_number(kwargs["reference"])
        if cmd == "add_shade_series" and kwargs["reference"] is not None and len(kwargs.get("y2", ())):
            raise ValueError("reference and nonempty y2 are mutually exclusive")
    if "label_formatter" in kwargs:
        fn = kwargs["label_formatter"]
        if fn is not None and not callable(fn):
            raise TypeError("label_formatter must be callable or None")
    if "exploding" in kwargs and type(kwargs["exploding"]) is not bool:
        raise TypeError("exploding must be bool")
    if "no_label" in kwargs and (cmd == "add_colormap_scale" or item is not None):
        if type(kwargs["no_label"]) is not bool:
            raise TypeError("no_label must be bool")
    if "zoom_rate" in kwargs:
        _scale_number(kwargs["zoom_rate"])


def _plot_format_dispatch(sender, app_data, user_data):
    # The token is checked on dispatch AND on return. A callback can delete its
    # own axis, replace the formatter or mutate the pie data while it is running.
    revision, value = app_data
    job = _plot("scales", "begin", sender, revision, value)
    if job is None:
        return
    formatter, data, pie = job
    answer = None
    try:
        text = formatter(value) if pie else formatter(value, data)
        if not isinstance(text, str):
            raise TypeError("plot formatter must return str")
        text.encode("utf-8")
        answer = text
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        _plot("scales", "finish", sender, revision, value, answer)


def _scale_pairs(rows):
    if not isinstance(rows, (list, tuple)):
        raise TypeError("expected a list or tuple of pairs")
    for pair in rows:
        if not isinstance(pair, (list, tuple)):
            raise TypeError("each pair must be a list or tuple")
        if len(pair) != 2:
            raise ValueError("each pair needs two values")
        yield pair


def set_axis_ticks(axis: Union[int, str], label_pairs: Any, *, keep_default: bool = False) -> None:
    """Replace manual ticks with (text, value) pairs. Explicit labels win on overlap."""
    if type(keep_default) is not bool:
        raise TypeError("keep_default must be bool")
    ticks = {}
    for label, position in _scale_pairs(label_pairs):
        if not isinstance(label, str):
            raise TypeError("a tick label must be str")
        ticks[_scale_number(position)] = label
    _plot("scales", "ticks", axis, tuple(ticks), tuple(ticks.values()), keep_default)


def set_axis_ticks_range(axis: Union[int, str], minimum: float, maximum: float, count: int, *,
                         labels: Any = None, keep_default: bool = False) -> None:
    """Place count evenly spaced ticks, including both endpoints, in axis coordinates."""
    if type(keep_default) is not bool or type(count) is not int:
        raise TypeError("count must be int and keep_default must be bool")
    lo, hi = _scale_number(minimum), _scale_number(maximum)
    if not lo < hi or not 2 <= count <= 2**31 - 1:
        raise ValueError("expected minimum < maximum and 2 <= count <= INT_MAX")
    if labels is not None:
        if not isinstance(labels, (tuple, list)) or not all(isinstance(s, str) for s in labels):
            raise TypeError("labels must be a list or tuple of strings")
        if len(labels) != count:
            raise ValueError("expected exactly count labels")
        labels = tuple(labels)
    step = (hi - lo) / (count - 1)
    if step == float("inf"):
        # The endpoints can be finite while their difference overflows.
        positions = tuple(lo * (1 - i/(count-1)) + hi * (i/(count-1)) for i in range(count))
    else:
        positions = tuple(lo + i * step for i in range(count - 1)) + (hi,)
    _plot("scales", "ticks", axis, positions, labels, keep_default)


def reset_axis_ticks(axis: Union[int, str]) -> None:
    """Discard either kind of manual tick and restore the automatic locator."""
    _plot("scales", "ticks", axis, (), None, False)


def set_axis_formatter(axis: Union[int, str], formatter: Callable | None = None, *,
                       user_data: Any = None) -> None:
    """Queue formatter(value, user_data) calls after rendering. None restores tick_format."""
    _plot("scales", "formatter", axis, formatter, user_data, _plot_format_dispatch)


def set_axis_transform(axis: Union[int, str], knots: Any, *, outside: str = "linear") -> None:
    """Set a strictly increasing piecewise-linear mapping of (data, display) knots."""
    if not isinstance(outside, str):
        raise TypeError("outside must be str")
    if outside != "linear":
        raise ValueError("only linear extrapolation is supported")
    pairs = tuple((_scale_number(x), _scale_number(y)) for x, y in _scale_pairs(knots))
    if len(pairs) < 2:
        raise ValueError("provide at least two knots")
    _validate_link_knots(axis, pairs)
    _plot("scales", "transform", axis, pairs)


def reset_axis_transform(axis: Union[int, str]) -> None:
    """Restore the linear mapping, preserving the axis inversion and limits."""
    _validate_link_knots(axis, ())
    _plot("scales", "transform", axis, ())


def get_histogram_result(series: Union[int, str]) -> dict | None:
    """Get the rendered histogram maximum and normalization mode of the last frame."""
    return internal_dpg.get_histogram_result(series)


def list_plot_colormaps() -> List[dict]:
    """List current ImPlot colormaps, including custom ones with no remaining DPG item."""
    return internal_dpg.list_plot_colormaps()


def get_plot_colormap_info(colormap: Union[int, str]) -> dict:
    """Look up a colormap by its ImPlot index or exact internal name."""
    if isinstance(colormap, str):
        for info in list_plot_colormaps():
            if info["name"] == colormap:
                return info
        raise KeyError(colormap)
    if type(colormap) is not int:
        raise TypeError("expected a colormap index or name")
    maps = list_plot_colormaps()
    if not 0 <= colormap < len(maps):
        raise ValueError("invalid colormap index")
    return maps[colormap]


def find_plot_colormap(name: str) -> int | None:
    """Return the index for a case-sensitive name, or None if absent."""
    if not isinstance(name, str):
        raise TypeError("name must be str")
    return next((m["index"] for m in list_plot_colormaps() if m["name"] == name), None)


def get_plot_marker_name(marker: int) -> str:
    """Return the native marker name, including mvPlotMarker_None."""
    if type(marker) is not int:
        raise TypeError("marker must be an integer")
    if not -(2**31) <= marker < 2**31:
        raise ValueError("invalid plot marker")
    return internal_dpg.get_plot_marker_name(marker)


def get_plot_input_preset(name: str) -> dict:
    """Get a fresh default or reverse input map for add_plot or configure_item."""
    if not isinstance(name, str):
        raise TypeError("name must be str")
    return internal_dpg.get_plot_input_preset(name)


def get_plot_color_preset(name: str) -> dict[int, tuple[int, int, int, int] | None]:
    """Get local ImPlot colors for auto, classic, light or dark. Skip None in themes."""
    if not isinstance(name, str):
        raise TypeError("name must be str")
    return internal_dpg.get_plot_color_preset(name)
