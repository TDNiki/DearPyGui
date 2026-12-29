def add_series_buffer(capacity: int, *, channels: int = 2,
                      x_start: Union[float, None] = None, x_step: Union[float, None] = None,
                      tag: Union[int, str] = 0, parent: Union[int, str] = 0) -> Union[int, str]:
    """Create a fixed-capacity series buffer in a value registry.

    Channels include X. Set both grid arguments to store only the Y channels.
    """
    return internal_dpg.add_series_buffer(capacity, channels=channels, x_start=x_start, x_step=x_step, tag=tag, parent=parent)


def append_series_data(buffer: Union[int, str], columns: Any, *,
                       expected_revision: Union[int, None] = None,
                       replace_tail: int = 0) -> dict:
    """Append one complete batch. A stale expected_revision raises RuntimeError.

    Columns accept lists, tuples and positively strided float32/float64 buffers.
    For a nonempty explicit XY buffer, replace_tail=1 atomically replaces
    the last point with a nonempty batch. A concurrent change during preparation
    raises RuntimeError even without expected_revision. Pass expected_revision
    to guard changes since a previous read. Use 0 for an ordinary append.
    Returns written, dropped, size and revision. Dropped counts left-side
    evictions, including any discarded batch prefix, but excludes the replaced point.
    """
    return internal_dpg.append_series_data(buffer, columns, expected_revision=expected_revision,
                                           replace_tail=replace_tail)


def get_series_buffer_info(buffer: Union[int, str]) -> dict:
    """Return an independent copy of the ring indices, grid and counters."""
    return internal_dpg.get_series_buffer_info(buffer)


def read_series_data(buffer: Union[int, str], *, start: int = 0,
                     count: Union[int, None] = None) -> List[List[float]]:
    """Copy columns including X, counting from the oldest retained point."""
    return internal_dpg.read_series_data(buffer, start=start, count=count)


def clear_series_buffer(buffer: Union[int, str]) -> None:
    """Drop all points and restart the absolute index at zero."""
    return internal_dpg.clear_series_buffer(buffer)


def bind_series_buffer(series: Union[int, str], buffer: Union[int, str], *,
                       channels: Any = None, continue_signal: bool = False) -> None:
    """Connect an empty series to selected channels, starting with X (channel 0).

    Set continue_signal=True to move a styled per_run line with its own static
    XY data to a filled buffer representing the same signal. The static data
    is discarded on success. Its last drawn phase carries across matching runs.
    """
    return internal_dpg.bind_series_buffer(series, buffer, channels=channels,
                                           continue_signal=continue_signal)


def unbind_series_buffer(series: Union[int, str], *, keep_data: bool = True) -> None:
    """Detach a series, optionally retaining its visible columns as static data."""
    return internal_dpg.unbind_series_buffer(series, keep_data=keep_data)


def add_uniform_line_series(y: Any, *, x_start: float = 0.0, x_step: float = 1.0,
                            label: str = None, user_data: Any = None,
                            use_internal_label: bool = True, tag: Union[int, str] = 0,
                            parent: Union[int, str] = 0, before: Union[int, str] = 0,
                            source: Union[int, str] = 0, show: bool = True,
                            segments: bool = False, loop: bool = False, skip_nan: bool = False,
                            no_clip: bool = False, shaded: bool = False,
                            line_style: Union[dict, None] = None, no_legend: bool = False,
                            no_fit: bool = False, phase_mode: str = "legacy", **kwargs) -> Union[int, str]:
    """Create a static line from Y values and a finite nonzero X step.

    Its value has two columns. set_value replaces both columns explicitly.
    """
    xs, ys = _plot("stream", "uniform", y, x_start, x_step)
    series = add_line_series(xs, ys, label=label, user_data=user_data,
                             use_internal_label=use_internal_label, tag=tag, parent=parent,
                             before=before, source=source, show=show, segments=segments,
                             loop=loop, skip_nan=skip_nan, no_clip=no_clip, shaded=shaded,
                             line_style=line_style, no_legend=no_legend, no_fit=no_fit,
                             phase_mode=phase_mode, **kwargs)
    _plot("stream", "pair", series)
    return series
