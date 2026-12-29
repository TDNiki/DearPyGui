"""dpgs file drop. Run with --feedback, --manual, or both."""
import argparse
import dpgs as d


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manual", action="store_true")
    parser.add_argument("--feedback", action="store_true")
    args = parser.parse_args()
    if not hasattr(d, "set_viewport_file_drop_callback"):
        raise RuntimeError("Install a dpgs build with file drop support")
    d.create_context()
    calls = 0

    def receive(sender, data, name):
        nonlocal calls
        calls += 1
        # The paths are available in data["paths"]. Do not log user data.
        d.set_value("received", f"{name}  |  {len(data['files'])} files  |  "
                    f"{len(data['directories'])} folders  |  {data['rejected_count']} rejected")
        d.set_value("where", f"Drop #{calls}    target {sender}    local {data['local_position']}")
        d.set_value("event", "Accepted")

    def feedback(sender, data, name):
        reason = data["reason"] or ""
        d.set_value("event", f"{name}    {data['event']}    {data['position']}    {reason}")

    try:
        d.configure_app(manual_callback_management=args.manual)
        d.create_viewport(title="dpgs | File drop", width=750, height=440)
        d.set_viewport_file_drop_callback(receive, user_data="Viewport", accept_directories=True)
        with d.window(label="File import", width=540, height=295, pos=(22, 24), no_resize=True):
            d.add_text("Drop a file from Windows Explorer")
            d.add_spacer(height=4)
            d.add_button(label="CSV  /  DBC  /  BLF", width=500, height=104, tag="import_zone",
                         file_drop_callback=receive, file_drop_user_data="Panel",
                         accepted_extensions=[".csv", ".dbc", ".blf"])
            d.add_spacer(height=4)
            d.add_text("Other areas accept files and folders.")
            d.add_text("Waiting for files", tag="event", color=(65, 217, 180))
            d.add_text("", tag="received")
            d.add_text("", tag="where")
            d.add_text("Manual queue" if args.manual else "Automatic queue")
        if args.feedback:
            d.set_item_file_drop_callback(
                "import_zone", receive, user_data="Single CSV", accepted_extensions=[".csv"],
                multiple=False, drag_enter_callback=feedback, drag_over_callback=feedback,
                drag_leave_callback=feedback, highlight=True)
            d.configure_item("import_zone", label="One CSV file", file_drop_highlight=False)
        d.setup_dearpygui()
        d.show_viewport()
        if d.get_file_drop_status()["state"] == "error":
            raise RuntimeError(d.get_file_drop_status()["last_error"])
        if args.manual:
            while d.is_dearpygui_running():
                d.render_dearpygui_frame()
                d.run_callbacks(d.get_callback_queue())
        else:
            d.start_dearpygui()
    finally:
        d.destroy_context()


if __name__ == "__main__":
    main()
