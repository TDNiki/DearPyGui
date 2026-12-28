#pragma once
#include "mvAppItem.h"
struct mvAppItem;
class mvPlotAxis;
struct ImDrawList;
namespace plots {
void alignment_config(mvAppItem& item,PyObject* result);
void capture(mvAppItem& plot);
void publish(int frame);
void reset();
void deleted(mvAppItem* item);
void draw_series(mvAppItem& item, ImDrawList* dl);
bool linked(mvUUID axis);
void setup_link(mvPlotAxis& axis);
bool draw_aligned(mvAppItem& group, ImDrawList* dl);
bool validate(mvAppItem& item, PyObject* kwargs);
bool validate_limits(mvPlotAxis& axis, double lo, double hi, int kind);
bool validate_parent(mvAppItemType type, mvUUID parent);
PyObject* frame_command(const char* op, PyObject* args);
}
