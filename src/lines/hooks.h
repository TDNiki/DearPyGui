#pragma once
#include <implot_internal.h>

namespace Lines {
bool emit(const ImPlotNextItemData&);
void registerIcon(ImGuiID id);
float iconWidth(ImPlotItemGroup&, float defaultWidth);
bool icon(ImDrawList&, ImGuiID, ImRect, ImU32);
}
