#pragma once
#include <Python.h>
#include <memory>

class mvAppItem;
enum class mvAppItemType;
class mvPlotAxis;
struct mvPieSeriesConfig;
struct mvShadeSeriesConfig;

namespace plots {
struct FormatState;

PyObject* scales(const char* operation, PyObject* args);
bool validate_plot_format(mvAppItemType type, PyObject* kwargs);
bool scales_validate(mvAppItem& item, PyObject* kwargs);
void scales_reset();
void scales_publish(int frame);
void scales_dispatch();

void setup_scale(int slot, mvPlotAxis& axis);
unsigned long long transform_revision(int slot);
void record_histogram(mvAppItem& item, double maximum, int flags);
void set_shade_data(mvShadeSeriesConfig& config, PyObject* data);
void set_pie_formatter(mvPieSeriesConfig& config, PyObject* callback);
void invalidate_format(const std::shared_ptr<FormatState>& state);
PyObject* pie_formatter(const mvPieSeriesConfig& config);
void draw_pie(mvAppItem& item, const mvPieSeriesConfig& config);
}
