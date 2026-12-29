#include "mvPyUtils.h"
#pragma hdrstop
#include "events.h"
#include "stream.h"
#include "mvPlotting.h"
#include "mvContainers.h"
#include "mvThemes.h"
#include <algorithm>
#include <array>
#include <list>
#include <map>
#include <unordered_map>
#include <utility>

namespace plots {
namespace {
using Type = mvAppItemType;
using ID = mvUUID;
using Point = std::array<double, 4>;

// A numeric tag may refer to a new item by the time a queued callback runs.
// The weak ownership control block remains distinct even on address reuse.
struct Ref {
    ID id = 0;
    std::weak_ptr<mvAppItem> item;
    Ref() = default;
    Ref(mvAppItem& v) : id(v.uuid), item(v.weak_from_this()) {}
    mvAppItem* live() const {
        if (item.expired() || !GContext || !GContext->itemRegistry)
            return nullptr;
        auto* current = GetItem(*GContext->itemRegistry, id);
        return current && item.lock().get() == current ? current : nullptr;
    }
};

struct Series {
    Lines::LineFrame line;
    Ref source;
    ID plot = 0, owner = 0;
    ImGuiID key = 0;
    bool visible = true, hovered = false, drawn = false;
    bool hasColor = false, registered = false, api = false;
    bool previous = true, participated = false;
    ImU32 color = 0;
};

struct Tool {
    Ref source;
    ID plot = 0;
    bool clicked = false, hovered = false, held = false, changed = false, input = false;
    ImGuiID capture = 0;
    Point value{};
    int count = 0;
};

struct Axis {
    Ref source;
    ID plot = 0;
    bool hovered = false;
    Point limits{};
    bool requestedFit = false;
};

struct Selection {
    Ref plot;
    Point bounds{};
};

struct Frame {
    int index = 0;
    std::unordered_map<ID, Series> series;
    std::unordered_map<ID, Tool> tools;
    std::unordered_map<ID, Axis> axes;
    std::unordered_map<ID, Ref> hoveredSubplots;
    std::unordered_map<ID, Selection> selection;
    std::unordered_map<ID, ID> hover;
    void clear() {
        series.clear(); tools.clear(); axes.clear();
        hoveredSubplots.clear(); selection.clear(); hover.clear();
    }
};

struct Ticket {
    Ref handler, plot, source;
    bool drop = false;
    bool valid() const {
        auto* h = handler.live();
        auto* p = plot.live();
        auto* s = source.live();
        return h && p && s && (drop ? s->info.parentPtr == p : h->info.parentPtr == p);
    }
};

struct Event {
    Ticket ticket;
    const char* name = nullptr;
    int frame = 0;
    const char* origin = "user";
    Point value{};
    int count = 0;
};

struct Request {
    Ref source;
    bool visible;
    unsigned long long order;
};

struct State {
    Frame staged, published;
    // Series visibility outlives the one-frame public snapshot. A skipped
    // window must not look like a user click when it becomes visible again.
    std::unordered_map<ID, Series> switches;
    std::unordered_map<ID, Request> commands;
    unsigned long long order = 0;
    std::unordered_map<ID, std::pair<Ref, const char*>> origins;
    std::list<Event> outbox, reserved;
    bool failed = false;
    Ref drag;
    bool sourceScope = false;
} state;

bool series_type(Type type) {
    return type == Type::mvDummySeries || (type != Type::mvSeriesValue &&
           DearPyGui::GetEntityValueType(type) == StorageValueTypes::Series);
}

mvAppItem* plot_parent(mvAppItem& item) {
    auto* p = item.info.parentPtr;
    if (p && p->type == Type::mvPlotAxis)
        p = p->info.parentPtr;
    return p && p->type == Type::mvPlot ? p : nullptr;
}

ID owner_id(mvAppItem& plot) {
    auto* parent = plot.info.parentPtr;
    if (parent && parent->type == Type::mvSubPlots &&
        (static_cast<mvSubPlots*>(parent)->configData.flags & ImPlotSubplotFlags_ShareItems))
        return parent->uuid;
    return plot.uuid;
}

bool contains(const mvPlotEventHandler& handler, const char* name) {
    const auto& names = handler.events;
    return std::find(names.begin(), names.end(), name) != names.end();
}

void emit(ID plot, const Ref& source, const char* name, Point value,
          int count, const char* origin = "user") {
    auto* p = GetItem(*GContext->itemRegistry, plot);
    if (!p || !source.live())
        return;
    for (auto& child : p->childslots[0]) {
        if (child->type != Type::mvPlotEventHandler || !child->config.callback)
            continue;
        auto& handler = static_cast<mvPlotEventHandler&>(*child);
        Event event{{handler, *p, source}, name, state.staged.index, origin, value, count};
        if (!strcmp(name, "tool_release")) {
            for (auto r = state.reserved.begin(); r != state.reserved.end(); ++r) {
                if (r->ticket.source.id != source.id || r->ticket.handler.id != handler.uuid)
                    continue;
                if (r->ticket.valid()) {
                    *r = event;
                    state.outbox.splice(state.outbox.end(), state.reserved, r);
                } else {
                    state.reserved.erase(r);
                }
                break;
            }
            continue;
        }
        try {
            // Reserve a real queue node before publishing the press. The
            // release can then be moved into the FIFO without allocating.
            std::list<Event> reserve;
            if (!strcmp(name, "tool_press") && contains(handler, "tool_release"))
                reserve.push_back(event);
            if (contains(handler, name))
                state.outbox.push_back(event);
            state.reserved.splice(state.reserved.end(), reserve);
        } catch (const std::bad_alloc&) {
            state.failed = true;
        }
    }
}

PyObject* to_value(const Point& value, int count) {
    if (!count) return PyBool_FromLong(value[0] != 0.0);
    if (count == 1) return PyFloat_FromDouble(value[0]);
    if (count == 2) return Py_BuildValue("(dd)", value[0], value[1]);
    return Py_BuildValue("(dddd)", value[0], value[1], value[2], value[3]);
}

PyObject* app_data(const Event& e) {
    return Py_BuildValue("{s:s,s:i,s:K,s:K,s:N,s:s}", "event", e.name,
                         "frame", e.frame, "plot", e.ticket.plot.id,
                         "item", e.ticket.source.id, "value", to_value(e.value, e.count),
                         "origin", e.origin);
}

void prepare_series(mvAppItem& item, mvAppItem& plot) {
    if (!series_type(item.type))
        return;
    auto& group = *GImPlot->CurrentItems;
    const auto key = ImGui::GetIDWithSeed(item.info.internalLabel.c_str(), nullptr, group.ID);
    auto& s = state.staged.series[item.uuid];
    s.source = item;
    s.plot = plot.uuid;
    s.owner = owner_id(plot);
    s.key = key;
    const auto old = state.switches.find(item.uuid);
    if (old != state.switches.end() && old->second.source.live() == &item &&
        old->second.key == key && old->second.owner == s.owner)
        s.visible = old->second.visible;
    s.previous = s.visible;
    if (auto* native = group.GetItem(key))
        s.visible = native->Show;
    // A command addressed to another participant of the same shared entry
    // must apply even when this plot is drawn first.
    unsigned long long latest = 0;
    for (const auto& pair : state.commands) {
        const auto& cmd = pair.second;
        if (cmd.order <= latest) continue;
        auto* target = cmd.source.live();
        auto* p = target ? plot_parent(*target) : nullptr;
        if (!p || !p->config.show || !target->config.show ||
            !target->info.parentPtr->config.show || owner_id(*p) != s.owner) continue;
        if (ImGui::GetIDWithSeed(target->info.internalLabel.c_str(), nullptr, group.ID) != key)
            continue;
        s.visible = cmd.visible;
        s.api = true;
        latest = cmd.order;
    }
    if (!s.api) s.previous = s.visible;
}

void payloads(mvAppItem& parent) {
    for (const auto& child : parent.childslots[3]) {
        if (!child->config.show || child->type != Type::mvDragPayload ||
            static_cast<mvDragPayload&>(*child).configData.plotSource.empty())
            continue;
        state.sourceScope = true;
        child->draw(nullptr, ImGui::GetCursorPosX(), ImGui::GetCursorPosY());
        state.sourceScope = false;
    }
}
} // namespace

void events_flag(PyObject* args, const char* key, int bit, int& flags) {
    if (auto* value = PyDict_GetItemString(args, key))
        flags = ToBool(value) ? flags | bit : flags & ~bit;
}

void events_setup_legend(mvAppItem& owner) {
    auto* gp = ImPlot::GetCurrentContext();
    if (!gp->CurrentItems || (gp->CurrentPlot && gp->CurrentItems != &gp->CurrentPlot->Items))
        return;
    for (auto& item : owner.childslots[0]) {
        if (item->type != Type::mvPlotLegend || !item->config.show) continue;
        auto& config = static_cast<mvPlotLegend&>(*item).configData;
        ImPlot::SetupLegend(config.legendLocation, config.flags);
        config.dirty = false;
    }
}

bool events_begin_plot(mvAppItem& item, mvPlotConfig& config) {
    auto& plot = *GImPlot->CurrentPlot;
    auto& io = ImGui::GetIO();
    auto& input = ImPlot::GetInputMap();
    // Private low-level callers can bypass Python validation. Keep both
    // ImPlot's input map and the later query controls inside io.MouseDown.
    auto button = [](ImGuiMouseButton& value, ImGuiMouseButton fallback) {
        if (value < 0 || value >= ImGuiMouseButton_COUNT) value = fallback;
        return value;
    };
    input.Pan = button(config.pan, ImGuiMouseButton_Left);
    input.Fit = button(config.fit, ImGuiMouseButton_Left);
    input.Menu = button(config.menu, ImGuiMouseButton_Right);
    input.Select = button(config.select, ImGuiMouseButton_Right);
    input.SelectCancel = button(config.select_cancel, ImGuiMouseButton_Left);
    const auto prev = state.published.selection.find(item.uuid);
    bool query = false;
    if (config.cancelSelection) {
        // ImPlot::CancelPlotSelection would call SetupLock(), which processes
        // this frame's release first. Clear this gesture before that happens.
        plot.Selected = plot.Selecting = config.querying = false;
        plot.ContextLocked = true;
        config.cancelSelection = false;
    } else if (plot.Selecting && ImGui::IsMouseReleased(config.select) &&
               prev != state.published.selection.end() && prev->second.plot.live() == &item) {
        const auto& bounds = prev->second.bounds;
        if (config.query_enabled && config.querying) {
            if (config.max_query_rects > 0 && config.rects.size() >= size_t(config.max_query_rects))
                config.rects.pop_back();
            config.rects.emplace_back(bounds[0], bounds[2], bounds[1], bounds[3]);
            plot.Selected = plot.Selecting = config.querying = false;
            plot.ContextLocked = true;
            query = true;
        }
        emit(item.uuid, item, "selection_end", bounds, 4);
    }
    const bool box = !(plot.Flags & ImPlotFlags_NoBoxSelect) &&
        (plot.Selecting || (io.MouseDown[config.select] &&
                           (io.KeyMods & config.select_mod) == config.select_mod));
    // Keep ordinary panning until a real plot or axis source gets to the
    // drag threshold. Restore the user's modifier for BeginDragDropSource.
    bool canTransfer = false;
    if (!box && io.KeyMods == config.override_mod && ImGui::IsMouseDragging(config.pan)) {
        auto accepts = [](const mvAppItem& parent, const char* kind) {
            for (const auto& child : parent.childslots[3])
                if (child->config.show && child->type == Type::mvDragPayload &&
                    static_cast<mvDragPayload&>(*child).configData.plotSource == kind)
                    return true;
            return false;
        };
        if (GImGui->ActiveId == plot.ID)
            canTransfer = accepts(item, "plot");
        for (auto& child : item.childslots[1]) {
            if (child->type != Type::mvPlotAxis || !child->config.show) continue;
            const auto idx = static_cast<mvPlotAxis&>(*child).configData.axis;
            if (idx >= 0 && idx < ImAxis_COUNT && GImGui->ActiveId == plot.Axes[idx].ID)
                canTransfer = accepts(*child, "axis");
        }
    }
    if (box || (!canTransfer && ImGui::IsMouseDown(config.pan)))
        input.OverrideMod = ImGuiMod_None;

    // Setup pushes the legend's ID seed. Do it outside any individual
    // ScopedID, especially before the first drag tool enters its ID scope.
    ImPlot::SetupLock();
    input.OverrideMod = config.override_mod;

    // Hide/show is separate from the legend toggle. Include invisible series
    // as long as their plot takes part in the current frame.
    for (auto& axis : item.childslots[1]) {
        if (axis->type == Type::mvPlotAxis) {
            for (auto& child : axis->childslots[1])
                prepare_series(*child, item);
        } else if (axis->type == Type::mvDummySeries) {
            prepare_series(*axis, item);
        }
    }
    return query;
}

bool events_before_series(mvAppItem& item) {
    auto pos = state.staged.series.find(item.uuid);
    if (pos == state.staged.series.end())
        return true;
    auto& s = pos->second;
    if (!item.config.show)
        return false;
    s.participated = true;
    auto* native = GImPlot->CurrentItems->GetItem(s.key);
    if (native)
        native->Show = s.visible;
    if (item.type == Type::mvPieSeries || item.type == Type::mvBarGroupSeries ||
        item.type == Type::mvLabelSeries) {
        // These commands either have no entry or internally create several
        // entries with different labels. Never leak a HideNextItem to one.
        s.drawn = s.visible;
        return s.visible;
    }
    if (!native && !s.visible)
        ImPlot::HideNextItem(true, ImGuiCond_Always);
    s.drawn = s.visible;
    return true;
}

void events_after_series(mvAppItem& item) {
    auto pos = state.staged.series.find(item.uuid);
    if (pos == state.staged.series.end())
        return;
    auto& s = pos->second;
    auto* native = GImPlot->CurrentItems->GetItem(s.key);
    if (native && native->SeenThisFrame) {
        s.registered = true;
        s.drawn = native->Show;
        s.color = native->Color;
        s.hasColor = true;
        if (!item.childslots[3].empty() && native->NameOffset >= 0)
            payloads(item);
    }
    if (s.drawn && item.type==Type::mvLineSeries) {
        Lines::capture(s.line, static_cast<mvLineSeries&>(item).configData.line);
        s.line.ring=stream_revision(&item,s.line.revision);
    }
    GImPlot->NextItemData.HasHidden = false;
}

const Lines::LineFrame* line_frame(mvAppItem* item,int& frame) {
    auto& published=state.published;
    auto it=published.series.find(item->uuid);
    if(it==published.series.end() || !it->second.drawn || it->second.source.live()!=item) return nullptr;
    frame=published.index;
    return &it->second.line;
}

void events_legend(ID owner, ImPlotItemGroup& items) {
    for (auto& entry : state.staged.series) {
        auto& s = entry.second;
        if (s.owner != owner) continue;
        if (auto* native = items.GetItem(s.key)) {
            s.hovered = s.registered && native->LegendHovered;
            if (s.registered || !s.api)
                s.visible = native->Show;
            if (s.hovered) {
                auto& hovered = state.staged.hover[s.plot];
                if (!hovered || hovered > entry.first) hovered = entry.first;
            }
        }
    }
}

mvUUID events_hovered_series(ID plot) {
    auto pos = state.published.hover.find(plot);
    return pos == state.published.hover.end() ? 0 : pos->second;
}

void events_subplots(mvAppItem& item, bool hovered) {
    if (hovered) state.staged.hoveredSubplots[item.uuid] = item;
}

void events_finish_plot(mvAppItem& item) {
    auto& plot = *GImPlot->CurrentPlot;
    if (plot.Selected) {
        auto bounds = ImPlot::GetPlotSelection(ImAxis_X1, ImAxis_Y1);
        if (bounds.X.Min < bounds.X.Max && bounds.Y.Min < bounds.Y.Max)
            state.staged.selection[item.uuid] = {item, {bounds.X.Min, bounds.Y.Min, bounds.X.Max, bounds.Y.Max}};
    }
    for (auto& child : item.childslots[1]) {
        if (child->type != Type::mvPlotAxis || !child->config.show) continue;
        auto index = static_cast<mvPlotAxis&>(*child).configData.axis;
        if (index < 0 || index >= ImAxis_COUNT || !plot.Axes[index].Enabled) continue;
        auto& axis = plot.Axes[index];
        state.staged.axes[child->uuid] = {*child, item.uuid, axis.Hovered,
            {axis.Range.Min, axis.Range.Max}, static_cast<mvPlotAxis&>(*child).configData.requestedFit};
        payloads(*child);
    }
    payloads(item);
}

void events_limits(ID axis, const char* origin) {
    if (!GContext) return;
    if (auto* item = GetItem(*GContext->itemRegistry, axis))
        state.origins[axis] = {*item, origin};
}

int events_tool_flags(int flags) {
    return (GImPlot->CurrentPlot->Flags & ImPlotFlags_NoInputs) ? flags | ImPlotDragToolFlags_NoInputs : flags;
}

void events_tool(mvAppItem& item, int flags, bool hovered, bool held,
                 bool changed, std::initializer_list<double> values) {
    auto& tool = state.staged.tools[item.uuid];
    tool.source = item;
    tool.plot = item.info.parentPtr->uuid;
    tool.count = int(values.size());
    std::copy(values.begin(), values.end(), tool.value.begin());
    if (flags & ImPlotDragToolFlags_NoInputs) return;
    tool.input = true;
    tool.hovered = hovered;
    // ImGui's default ButtonBehavior reports clicks on release. Capture begins
    // on the press frame, and is not inferred from mouse-down while hovering.
    tool.clicked = held && ImGui::IsMouseClicked(ImGuiMouseButton_Left);
    auto prev = state.published.tools.find(item.uuid);
    const bool captured = prev != state.published.tools.end() &&
                          prev->second.source.live() == &item && prev->second.held;
    tool.held = (tool.clicked || captured) && ImGui::IsMouseDown(ImGuiMouseButton_Left);
    if (tool.held) tool.capture = tool.clicked ? GImGui->ActiveId : prev->second.capture;
    tool.changed = changed;
}

bool events_begin_source(mvAppItem& payload, const std::string& kind) {
    auto* parent = payload.info.parentPtr;
    if (!state.sourceScope || !parent || !GImPlot || !GImPlot->CurrentPlot) return false;
    auto& plot = *GImPlot->CurrentPlot;
    if (plot.Flags & ImPlotFlags_NoInputs) return false;
    bool started = false;
    if (kind == "legend_item" && series_type(parent->type)) {
        started = ImPlot::BeginDragDropSourceItem(parent->info.internalLabel.c_str());
    } else if (!plot.Selecting && (GImGui->DragDropActive ||
               (GImGui->ActiveIdMouseButton == GImPlot->InputMap.Pan &&
                ImGui::GetIO().KeyMods == GImPlot->InputMap.OverrideMod))) {
        if (kind == "axis" && parent->type == Type::mvPlotAxis)
            started = ImPlot::BeginDragDropSourceAxis(static_cast<mvPlotAxis*>(parent)->configData.axis);
        if (kind == "plot" && parent->type == Type::mvPlot)
            started = ImPlot::BeginDragDropSourcePlot();
    }
    if (started) state.drag = payload;
    return started;
}

bool events_drop(mvAppItem& receiver, mvAppItem& payload) {
    if (static_cast<mvDragPayload&>(payload).configData.plotSource.empty() && state.drag.id != payload.uuid)
        return false;
    if (state.drag.live() == &payload && payload.info.parentPtr) {
        // The ticket rechecks the payload, its owner and the target immediately
        // before delivery, including jobs already handed to a manual queue.
        state.outbox.push_back({{receiver, *payload.info.parentPtr, payload, true}});
        state.drag = {};
    }
    return true;
}


namespace {
template<class Map>
void hover_changes(const Map& before, const Map& after, const char* name) {
    // All exits precede all entries, independent of plot traversal order.
    for (const auto& pair : before) {
        const auto& prior = pair.second;
        if (!prior.hovered) continue;
        auto found = after.find(pair.first);
        if (found == after.end() || !found->second.hovered)
            emit(prior.plot, prior.source, name, {0.0}, 0);
    }
    for (const auto& pair : after) {
        const auto& next = pair.second;
        if (!next.hovered) continue;
        auto found = before.find(pair.first);
        if (found == before.end() || !found->second.hovered || !found->second.source.live())
            emit(next.plot, next.source, name, {1.0}, 0);
    }
}

constexpr const char* ticketName = "dpgs.plot.event";
void expire_ticket(PyObject* obj) {
    delete static_cast<Ticket*>(PyCapsule_GetPointer(obj, ticketName));
}
PyObject* error(PyObject* type, const char* message) {
    PyErr_SetString(type, message);
    return nullptr;
}

mvAppItem* lookup(PyObject* tag) {
    if ((!PyLong_Check(tag) && !PyUnicode_Check(tag)) || PyBool_Check(tag)) {
        PyErr_SetString(PyExc_TypeError, "Expected a numeric ID or string tag");
        return nullptr;
    }
    auto* item = GetItem(*GContext->itemRegistry, GetIDFromPyObject(tag));
    if (!item) PyErr_SetObject(PyExc_KeyError, tag);
    return item;
}

bool legend_entry(mvAppItem& item) {
    if (!series_type(item.type) || item.type == Type::mvLabelSeries ||
        item.type == Type::mvPieSeries || item.type == Type::mvBarGroupSeries)
        return false;
    const auto* label = item.info.internalLabel.c_str();
    if (ImGui::FindRenderedTextEnd(label) == label) return false;
    switch (item.type) {
#define ENTRY(T) case Type::T: return !(static_cast<T&>(item).configData.flags & ImPlotItemFlags_NoLegend)
        ENTRY(mvLineSeries);
        ENTRY(mvScatterSeries);
        ENTRY(mvBarSeries);
        ENTRY(mvStairSeries);
        ENTRY(mvShadeSeries);
        ENTRY(mvDigitalSeries);
#undef ENTRY
        default: return true;
    }
}
} // namespace

void events_publish(int frame) {
    auto& next = state.staged;
    const auto& old = state.published;
    next.index = frame;
    for (auto& pending : state.outbox)
        if (!pending.frame) pending.frame = frame;
    hover_changes(old.axes, next.axes, "axis_hover");
    hover_changes(old.series, next.series, "legend_hover");
    for (auto& pair : next.series) {
        const auto& s = pair.second;
        if (s.visible != s.previous)
            emit(s.plot, s.source, "legend_toggle", {s.visible ? 1.0 : 0.0}, 0, s.api ? "api" : "user");
        if (s.participated) state.commands.erase(pair.first);
        if (s.visible) state.switches.erase(pair.first);
        else {
            auto& saved=state.switches[pair.first];
            saved=s;
            saved.line.cache.reset();
        }
    }
    for (auto it = state.switches.begin(); it != state.switches.end();) {
        if (it->second.source.item.expired()) it = state.switches.erase(it);
        else ++it;
    }
    for (auto it = state.commands.begin(); it != state.commands.end();) {
        if (!it->second.source.live()) it = state.commands.erase(it);
        else ++it;
    }
    for (const auto& pair : next.axes) {
        const auto& a = pair.second;
        auto prev = old.axes.find(pair.first);
        auto origin = state.origins.find(pair.first);
        const bool specified = origin != state.origins.end() && origin->second.first.live();
        if (prev != old.axes.end() && prev->second.source.live() && prev->second.limits != a.limits) {
            // ImPlot applies a fit at EndPlot, after capture. Its first
            // displayed range belongs to the following frame.
            const char* cause = specified ? origin->second.second : (prev->second.requestedFit ? "api" : "user");
            emit(a.plot, a.source, "limits_changed", a.limits, 2, cause);
        }
        if (origin != state.origins.end()) state.origins.erase(origin);
    }
    for (auto it = state.origins.begin(); it != state.origins.end();) {
        if (!it->second.first.live()) it = state.origins.erase(it);
        else ++it;
    }
    for (const auto& pair : old.tools) {
        const auto& tool = pair.second;
        if (!tool.capture || tool.capture != GImGui->ActiveId) continue;
        auto replacement = next.tools.find(pair.first);
        if (replacement == next.tools.end() || !replacement->second.input || !tool.source.live())
            ImGui::ClearActiveID();
    }
    for (const auto& pair : next.tools) {
        const auto& tool = pair.second;
        if (!tool.input) continue;
        const auto prev = old.tools.find(pair.first);
        if (tool.clicked)
            emit(tool.plot, tool.source, "tool_press", tool.value, tool.count);
        if (prev != old.tools.end() && prev->second.source.live() && prev->second.held && !tool.held)
            emit(tool.plot, tool.source, "tool_release", tool.value, tool.count);
    }
    state.reserved.remove_if([&](const Event& e) {
        const auto t = next.tools.find(e.ticket.source.id);
        return !e.ticket.valid() || t == next.tools.end() || !t->second.held;
    });
    std::swap(state.published, state.staged);
    state.staged.clear();
    state.staged.index = 0;
}

void events_dispatch() {
    // Called after the renderer releases its lock. Keep pending events ordered
    // when the shared DPG callback queue is busy, including in manual mode.
    if (state.outbox.empty() && !state.failed) return;
    mvGlobalIntepreterLock gil;
    if (state.failed) {
        state.failed = false;
        PyErr_SetString(PyExc_MemoryError, "Could not reserve a plot callback pair");
        PyErr_Print();
    }
    auto* module = PyImport_AddModule("dpgs.dpgs");
    if (!module) { PyErr_Print(); return; }
    mvPyObject factory(PyObject_GetAttrString(module, "_plot_event_job"));
    if (!factory.isOk()) { PyErr_Print(); return; }
    while (!state.outbox.empty() && GContext) {
        auto event = state.outbox.front();
        auto token = std::make_unique<Ticket>(event.ticket);
        mvPyObject capsule(PyCapsule_New(token.get(), ticketName, expire_ticket));
        if (!capsule.isOk()) { PyErr_Print(); return; }
        token.release();
        mvPyObject fn(PyObject_CallFunctionObjArgs((PyObject*)factory, (PyObject*)capsule, nullptr));
        if (!fn.isOk()) { PyErr_Print(); return; }
        mvPySafeLockGuard lock(GContext->mutex);
        if (state.outbox.empty()) return;
        auto& queue = *GContext->callbackRegistry;
        if (GContext->IO.manualCallbacks ? queue.jobs.size() >= size_t(queue.maxNumberOfCalls)
                                         : queue.callCount.load() >= queue.maxNumberOfCalls)
            return;
        state.outbox.pop_front();
        if (!event.ticket.valid()) continue;
        auto* handler = event.ticket.handler.live();
        const auto wrapper = std::make_shared<mvPyObject>(std::move(fn));
        if (event.ticket.drop) {
            auto* payload = static_cast<mvDragPayload*>(event.ticket.source.live());
            mvAddOwnerlessCallback(wrapper, std::make_shared<mvPyObject>(nullptr),
                                   handler->uuid, handler->config.alias,
                                   [data = payload->configData.dragData]() {
                PyObject* obj = *data;
                Py_XINCREF(obj);
                return obj;
            });
        } else {
            mvAddOwnerlessCallback(wrapper, handler->config.user_data,
                                   handler->uuid, "", [event]() { return app_data(event); });
        }
    }
}

void events_reset() {
    state = {};
}

PyObject* events(const char* operation, PyObject* args) {
    const std::string op(operation);
    if (!GContext) {
        if (op == "resolve") Py_RETURN_NONE;
        return error(PyExc_RuntimeError, "No active Dear PyGui context");
    }
    mvPySafeLockGuard lock(GContext->mutex);
    PyObject* arg = nullptr;
    PyObject* other = nullptr;
    if (!PyArg_ParseTuple(args, "O|O", &arg, &other)) return nullptr;
    if (op == "resolve") {
        auto* ticket = static_cast<Ticket*>(PyCapsule_GetPointer(arg, ticketName));
        if (!ticket) return nullptr;
        if (!ticket->valid()) Py_RETURN_NONE;
        auto& config = ticket->handler.live()->config;
        PyObject* callback = ticket->drop ? (PyObject*)config.dropCallback : (PyObject*)config.callback;
        if (!callback) Py_RETURN_NONE;
        Py_INCREF(callback);
        return callback;
    }
    if (op == "handler_parent" || op == "dummy_parent") {
        auto& stack = mvItemRegistry::threadContext.containers;
        bool implied = op == "dummy_parent" && PyLong_Check(arg) && !PyBool_Check(arg) && PyLong_AsLongLong(arg) == 0;
        if (implied && stack.empty()) return error(PyExc_ValueError, "A plot or axis parent is required");
        auto* p = implied ? stack.top().get() : lookup(arg);
        if (!p) return nullptr;
        if (p->type == Type::mvPlot || (op == "dummy_parent" && p->type == Type::mvPlotAxis))
            Py_RETURN_NONE;
        return error(PyExc_ValueError, "Invalid plot parent");
    }
    if (op == "source" || op == "parent") {
        if (!other || !PyUnicode_Check(other))
            return error(PyExc_TypeError, "Expected a plot source name");
        auto& stack = mvItemRegistry::threadContext.containers;
        bool implied = op == "source" && PyLong_Check(arg) && !PyBool_Check(arg) && PyLong_AsLongLong(arg) == 0;
        if (implied && stack.empty()) return error(PyExc_ValueError, "A plot source requires a parent");
        auto* parent = implied ? stack.top().get() : lookup(arg);
        if (!parent) return nullptr;
        if (op == "parent") parent = parent->info.parentPtr;
        if (!parent) return error(PyExc_ValueError, "A plot source requires a parent");
        const auto* name = PyUnicode_AsUTF8(other);
        if (!name) return nullptr;
        if ((!strcmp(name, "plot") && parent->type == Type::mvPlot) ||
            (!strcmp(name, "axis") && parent->type == Type::mvPlotAxis) ||
            (!strcmp(name, "legend_item") && legend_entry(*parent))) Py_RETURN_NONE;
        return error(PyExc_ValueError, "The parent is incompatible with plot_source");
    }
    auto* item = lookup(arg);
    if (!item) return nullptr;
    const auto& frame = state.published;
    if (op == "series" || op == "visible") {
        if (!series_type(item->type))
            return error(PyExc_ValueError, "Expected a plot series");
        if (op == "visible") {
            if (!other || !PyBool_Check(other))
                return error(PyExc_TypeError, "visible must be bool");
            state.commands[item->uuid] = {*item, other == Py_True, ++state.order};
            Py_RETURN_NONE;
        }
        auto p = frame.series.find(item->uuid);
        if (p == frame.series.end() || p->second.source.live() != item) Py_RETURN_NONE;
        const auto& s = p->second;
        auto c = s.color;
        auto* color = s.hasColor ? Py_BuildValue("(IIII)", (c >> IM_COL32_R_SHIFT) & 255u,
            (c >> IM_COL32_G_SHIFT) & 255u, (c >> IM_COL32_B_SHIFT) & 255u,
            (c >> IM_COL32_A_SHIFT) & 255u) : GetPyNone();
        return Py_BuildValue("{s:i,s:K,s:O,s:O,s:O,s:N}", "frame", frame.index, "series", item->uuid,
                             "legend_visible", s.visible ? Py_True : Py_False,
                             "legend_hovered", s.hovered ? Py_True : Py_False,
                             "drawn", s.drawn ? Py_True : Py_False, "color", color);
    }
    if (op == "tool") {
        if (item->type != Type::mvDragLine && item->type != Type::mvDragPoint && item->type != Type::mvDragRect)
            return error(PyExc_ValueError, "Expected a drag line, point or rectangle");
        auto pos = frame.tools.find(item->uuid);
        if (pos == frame.tools.end() || pos->second.source.live() != item) Py_RETURN_NONE;
        const auto& t = pos->second;
        return Py_BuildValue("{s:i,s:O,s:O,s:O,s:O,s:N}", "frame", frame.index,
                             "clicked", t.clicked ? Py_True : Py_False, "hovered", t.hovered ? Py_True : Py_False,
                             "held", t.held ? Py_True : Py_False, "changed", t.changed ? Py_True : Py_False,
                             "value", to_value(t.value, t.count));
    }
    if (op == "subplots") {
        if (item->type != Type::mvSubPlots) return error(PyExc_ValueError, "Expected subplots");
        auto pos = frame.hoveredSubplots.find(item->uuid);
        return PyBool_FromLong(pos != frame.hoveredSubplots.end() && pos->second.live() == item);
    }
    if (op == "cancel") {
        if (item->type != Type::mvPlot) return error(PyExc_ValueError, "Expected a plot");
        if (other && other != Py_None) {
            if (!PyLong_Check(other) || PyBool_Check(other))
                return error(PyExc_TypeError, "frame must be an integer or None");
            if (PyLong_AsLongLong(other) != frame.index)
                return error(PyExc_RuntimeError, "Stale plot frame");
        }
        auto pos = frame.selection.find(item->uuid);
        auto& config = static_cast<mvPlot*>(item)->configData;
        if (pos == frame.selection.end() || pos->second.plot.live() != item || config.cancelSelection)
            Py_RETURN_FALSE;
        config.cancelSelection = true;
        Py_RETURN_TRUE;
    }
    return error(PyExc_ValueError, "Unknown plot event operation");
}
} // namespace plots

void mvDummySeries::draw(ImDrawList*, float, float) {
    const bool direct = info.parentPtr && info.parentPtr->type == mvAppItemType::mvPlot;
    if (!config.show || (direct && !plots::events_before_series(*this))) return;
    apply_local_theming(this);
    ImPlot::PlotDummy(info.internalLabel.c_str(), ImPlotItemFlags_NoFit);
    cleanup_local_theming(this);
    if (direct) plots::events_after_series(*this);
}

