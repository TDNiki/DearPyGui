#pragma once
#include "mvPyUtils.h"
#include "mvTypes.h"
#include <initializer_list>
class mvAppItem;
struct mvPlotConfig;
struct ImPlotItemGroup;
namespace Lines {struct LineFrame;}

namespace plots {
const Lines::LineFrame* line_frame(mvAppItem* item,int& frame);
PyObject* events(const char* operation, PyObject* args);
void events_reset();
void events_publish(int frame);
void events_dispatch();
void events_flag(PyObject* args, const char* key, int flag, int& flags);
void events_setup_legend(mvAppItem& owner);
bool events_begin_plot(mvAppItem& item, mvPlotConfig& config);
void events_finish_plot(mvAppItem& item);
bool events_before_series(mvAppItem& item);
void events_after_series(mvAppItem& item);
void events_legend(mvUUID owner, ImPlotItemGroup& items);
mvUUID events_hovered_series(mvUUID plot);
void events_limits(mvUUID axis, const char* origin);
void events_subplots(mvAppItem& item, bool hovered);
int events_tool_flags(int flags);
void events_tool(mvAppItem& item, int flags, bool hovered, bool held,
                 bool changed, std::initializer_list<double> values);
bool events_begin_source(mvAppItem& payload, const std::string& kind);
bool events_drop(mvAppItem& receiver, mvAppItem& payload);
}
