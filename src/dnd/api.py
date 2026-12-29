def get_file_drop_api_version() -> int:
    """Return 0 for preview builds. This query does not create a context."""
    return internal_dpg.get_file_drop_api_version()


def get_file_drop_status() -> dict:
    """Return the platform, registration state and last diagnostic for this context."""
    return internal_dpg.get_file_drop_status()


def _file_drop_options(callback, user_data, accepted_extensions, accept_directories, multiple,
                       drag_enter_callback, drag_over_callback, drag_leave_callback, highlight):
    return dict(file_drop_callback=callback, file_drop_user_data=user_data,
                accepted_extensions=accepted_extensions, accept_directories=accept_directories,
                file_drop_multiple=multiple, file_drag_enter_callback=drag_enter_callback,
                file_drag_over_callback=drag_over_callback, file_drag_leave_callback=drag_leave_callback,
                file_drop_highlight=highlight)


def set_viewport_file_drop_callback(callback, *, user_data=None, accepted_extensions=None,
                                    accept_directories: bool = False, multiple: bool = True,
                                    drag_enter_callback=None, drag_over_callback=None,
                                    drag_leave_callback=None, highlight: bool = True) -> None:
    """Replace the viewport fallback for incoming file paths. Pass None to remove."""
    internal_dpg._file_drop("viewport", _file_drop_options(
        callback, user_data, accepted_extensions, accept_directories, multiple,
        drag_enter_callback, drag_over_callback, drag_leave_callback, highlight))


def get_viewport_file_drop_configuration() -> dict:
    """Read an independent copy of the viewport file drop settings."""
    return internal_dpg._file_drop("viewport_get")


def set_item_file_drop_callback(item: Union[int, str], callback, *, user_data=None,
                                accepted_extensions=None, accept_directories: bool = False,
                                multiple: bool = True, drag_enter_callback=None,
                                drag_over_callback=None, drag_leave_callback=None,
                                highlight: bool = True) -> None:
    """Replace external drop settings on a window, child, button, input, image or plot."""
    internal_dpg._file_drop("item", item, _file_drop_options(
        callback, user_data, accepted_extensions, accept_directories, multiple,
        drag_enter_callback, drag_over_callback, drag_leave_callback, highlight))


def get_item_file_drop_configuration(item: Union[int, str]) -> dict:
    """Read an independent copy of the given item's external drop settings."""
    return internal_dpg._file_drop("item_get", item)


def _file_drop_job(ticket):
    # A caller can keep a manual queue across context destruction or tag reuse.
    # Only the native generation check at invocation can authorize the callback.
    def invoke(sender, app_data, user_data):
        callback = internal_dpg._file_drop("resolve", ticket)
        if callback is not None:
            try:
                return callback(sender, app_data, user_data)
            except Exception:
                import traceback
                traceback.print_exc()
    return invoke
