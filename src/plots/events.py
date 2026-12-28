_PLOT_EVENTS = frozenset(("axis_hover", "legend_hover", "legend_toggle", "limits_changed",
                          "tool_press", "tool_release", "selection_end"))


def _plot_events(names):
    if isinstance(names, str):
        names = (names,)
    elif not isinstance(names, (list, tuple)):
        raise TypeError("events must be a name or sequence of names")
    if any(not isinstance(name, str) for name in names):
        raise TypeError("Each event name must be a string")
    if not names or not _PLOT_EVENTS.issuperset(names):
        raise ValueError("Empty event list or unsupported plot event")
    return tuple(dict.fromkeys(names))


def _events_validate(command, item, kwargs):
    """Validate all new fields before mutating DPG state or registering an alias."""
    for key in ("pan_button", "fit_button", "context_menu_button",
                "box_select_button", "box_select_cancel_button"):
        if key in kwargs:
            button = kwargs[key]
            if not isinstance(button, int) or isinstance(button, bool):
                raise TypeError(f"{key} must be a mouse button index")
            if not 0 <= button < 5:
                raise ValueError(f"{key} must be between 0 and 4")
    for key in ("no_legend", "no_fit", "reverse", "mouse_text_no_aux_axes",
                "mouse_text_no_format", "mouse_text_always"):
        if key in kwargs and type(kwargs[key]) is not bool:
            raise TypeError(f"{key} must be bool")
    loc = kwargs.get("mouse_text_location")
    if loc is not None:
        if type(loc) is not int:
            raise TypeError("mouse_text_location must be an mvPlot_Location_* value or None")
        if loc not in (mvPlot_Location_Center, mvPlot_Location_North, mvPlot_Location_South,
                       mvPlot_Location_West, mvPlot_Location_East, mvPlot_Location_NorthWest,
                       mvPlot_Location_NorthEast, mvPlot_Location_SouthWest, mvPlot_Location_SouthEast):
            raise ValueError("Unknown mouse text location")
    source = kwargs.get("plot_source")
    if source is not None:
        if not isinstance(source, str):
            raise TypeError("plot_source must be a string or None")
        if source not in ("plot", "axis", "legend_item"):
            raise ValueError("Expected plot, axis or legend_item")
        if item is None:
            _plot("events", "source", kwargs.get("parent", 0), source)
        else:
            _plot("events", "parent", item, source)
    if "events" in kwargs:
        kwargs["events"] = _plot_events(kwargs["events"])


def _plot_event_job(ticket):
    # The private native ticket holds only weak references. A manual queue may
    # outlive the handler, the source, or even the entire rendering context.
    def invoke(sender, app_data, user_data):
        try:
            callback = _plot("events", "resolve", ticket)
        except RuntimeError:
            return
        if callback is not None:
            return callback(sender, app_data, user_data)
    return invoke


def add_dummy_series(*, label: str, parent: _Tag = 0, tag: _Tag = 0, show: bool = True) -> _Tag:
    """Add a standalone legend item to a plot or axis. It does not contribute to fit."""
    if not isinstance(label, str) or type(show) is not bool:
        raise TypeError("Expected a text label and a boolean show flag")
    if not label.split("##", 1)[0]:
        raise ValueError("Expected a visible legend label")
    _plot("events", "dummy_parent", parent)
    return internal_dpg.add_dummy_series(label=label, parent=parent, tag=tag, show=show)


def get_plot_series_state(series: _Tag) -> dict | None:
    """Read the last completed frame, including post-legend visibility and draw-time color."""
    return internal_dpg.get_plot_series_state(series)


def set_plot_series_visible(series: _Tag, visible: bool) -> None:
    """Set the legend switch once, before the next registration of the series."""
    internal_dpg.set_plot_series_visible(series, visible)


def get_plot_tool_state(tool: _Tag) -> dict | None:
    """Copy the last frame's drag tool state. Returns None for a skipped tool."""
    return internal_dpg.get_plot_tool_state(tool)


def is_subplots_hovered(subplots: _Tag) -> bool:
    """Return whether the cursor was over the group in the last completed frame."""
    return internal_dpg.is_subplots_hovered(subplots)


def add_plot_event_handler(plot: _Tag, events, *, callback: Callable,
                           user_data: Any = None, tag: _Tag = 0) -> _Tag:
    """Subscribe to one or more plot events. Delete the returned item to unsubscribe."""
    if not callable(callback):
        raise TypeError("Expected a callable plot event handler")
    names = _plot_events(events)
    _plot("events", "handler_parent", plot)
    return internal_dpg.add_plot_event_handler(parent=plot, events=names, callback=callback,
                                               tag=tag, user_data=user_data)


def cancel_plot_selection(plot: _Tag, *, frame: int | None = None) -> bool:
    """Request cancellation of the active gesture before the next release is processed."""
    return internal_dpg.cancel_plot_selection(plot, frame=frame)
