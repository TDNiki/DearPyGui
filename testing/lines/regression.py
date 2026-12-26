"""Exercise the stock DPG demo and a mixed plot without interactive input."""
import dearpygui.dearpygui as d
import dearpygui.demo as stock
from test_api import style

d.create_context()
try:
    d.create_viewport(width=1024, height=720, title="DPG compatibility", vsync=False)
    stock.show_demo()
    with d.window(label="Other series", width=470, height=480, pos=(500, 60)):
        with d.plot(width=-1, height=300):
            d.add_plot_legend()
            d.add_plot_axis(d.mvXAxis)
            axis = d.add_plot_axis(d.mvYAxis)
            x, y = [0,1,2], [1,2,3]
            a = d.add_line_series(x, y, label="Shared", parent=axis)
            b = d.add_line_series([], [], source=a, label="Pattern", parent=axis,
                                  no_clip=True, line_style=style())
            d.add_scatter_series(x, y[::-1], label="Scatter", parent=axis)
            d.add_bar_series(x, [.2,.5,.75], label="Bar", parent=axis)
        with d.table():
            d.add_table_column(label="Column")
            with d.table_row():
                d.add_text("Native controls")
        with d.node_editor():
            with d.node(label="Node"):
                with d.node_attribute():
                    d.add_text("Port")
    with d.theme() as theme:
        with d.theme_component(d.mvLineSeries):
            d.add_theme_style(d.mvPlotStyleVar_Marker,d.mvPlotMarker_Circle,
                              category=d.mvThemeCat_Plots)
    d.bind_item_theme(b, theme)
    d.setup_dearpygui()
    d.show_viewport()
    for _ in range(7):
        d.render_dearpygui_frame()
    assert d.get_value(b)[:2] == [x,y]
    assert d.get_line_style_status(b)["mode"] == "styled"
    before = d.get_line_style_metrics()["uploads"]
    d.set_value(a, [x, y[::-1]])
    d.render_dearpygui_frame()
    assert d.get_value(b)[:2] == [x,y[::-1]]
    assert d.get_line_style_metrics()["uploads"] > before
    d.configure_item(b, line_style=None)
    d.render_dearpygui_frame()
    assert d.get_line_style_status(b)["mode"] == "native"
    assert d.get_item_configuration(b)["no_clip"]
    print("Stock demo, mixed plot, source update, markers, table and node passed")
finally:
    d.destroy_context()
