"""T16 control. No subscription and no OLE registration from file drop."""
import dpgs as d


def main():
    d.create_context()
    try:
        d.create_viewport(title="dpgs | No file drop", width=620, height=330)
        with d.window(label="Control", pos=(18,18), width=540, height=210):
            d.add_text("This app has no file drop target.")
            d.add_input_text(label="Text")
            d.add_text("File drop registrations: 0")
        d.setup_dearpygui()
        d.show_viewport()
        d.start_dearpygui()
        assert d.internal_dpg._file_drop("metrics")["registrations"] == 0
    finally:
        d.destroy_context()


if __name__ == "__main__":
    main()
