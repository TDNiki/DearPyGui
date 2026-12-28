#include "mvPyUtils.h"
#pragma hdrstop
#include "plots/scales.h"

#include "mvCallbackRegistry.h"
#include "mvColors.h"
#include "mvPlotting.h"
#include "frame.h"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <deque>
#include <limits>
#include <string_view>
#include <unordered_set>

namespace plots {
using Revision = unsigned long long;
using Knots = std::vector<std::pair<double, double>>;
static Revision sequence = 0; // Intentionally monotone across context replacement.
static constexpr size_t cacheLimit = 1024;

struct Histogram {
    std::weak_ptr<mvAppItem> item;
    double maximum;
    int flags;
};
static int publishedFrame = 0;
static std::unordered_map<mvUUID, Histogram> nextResults, results;

// The renderer reads strings only. Python calls run through the regular DPG queue,
// including a second lifetime check for callbacks already handed to Python.
struct FormatState {
    Revision revision = ++sequence;
    mvPyObject callback, userData, dispatch;
    std::shared_ptr<mvPyObject> emptyData = std::make_shared<mvPyObject>(nullptr);
    std::unordered_map<double, std::string> cache;
    std::deque<double> order;
    std::unordered_set<double> pending;
    std::vector<double> requests;
    std::weak_ptr<std::vector<std::vector<double>>> pieSource;
    std::vector<double> pieValues;
    std::string fallback;
    bool pie = false;

    FormatState(PyObject* fn, PyObject* data, PyObject* wrapper, bool isPie)
        : callback(fn, true), userData(data, true), dispatch(wrapper, true), pie(isPie) {}
};
static std::vector<std::pair<mvUUID, std::weak_ptr<FormatState>>> activeFormatters;

static PyObject* error(PyObject* exception, const char* text) {
    PyErr_SetString(exception, text);
    return nullptr;
}

void invalidate_format(const std::shared_ptr<FormatState>& state) {
    if (!state)
        return;
    state->revision = ++sequence;
    state->cache.clear();
    state->order.clear();
    state->pending.clear();
    state->requests.clear();
}

void scales_reset() {
    activeFormatters.clear();
    nextResults.clear();
    results.clear();
    publishedFrame = 0;
}

void record_histogram(mvAppItem& item, double maximum, int flags) {
    const auto* entry = ImPlot::GetItem(item.info.internalLabel.c_str());
    // Capture visibility now. EndPlot may toggle this same entry later in the frame.
    if (entry && entry->Show && std::isfinite(maximum))
        nextResults[item.uuid] = { item.weak_from_this(), maximum, flags };
}

void scales_publish(int frame) {
    publishedFrame = frame;
    results.swap(nextResults);
    nextResults.clear();
}

void scales_dispatch() {
    if (activeFormatters.empty()) return;
    mvPySafeLockGuard lock(GContext->mutex);
    auto& queue = *GContext->callbackRegistry;
    for (const auto& entry : activeFormatters) {
        auto state = entry.second.lock();
        if (!state)
            continue;
        const Revision revision = state->revision;
        for (const double value : state->requests) {
            if ((!GContext->IO.manualCallbacks && queue.callCount.load() >= queue.maxNumberOfCalls)
                || (GContext->IO.manualCallbacks && queue.jobs.size() >= size_t(queue.maxNumberOfCalls))) {
                // Retry a miss on a later frame, without filling up the normal callback queue.
                state->pending.erase(value);
                continue;
            }
            mvAddCallback(state, state->dispatch, state->emptyData, entry.first, "",
                [revision, value]() { return Py_BuildValue("(Kd)", revision, value); });
        }
        state->requests.clear();
    }
    activeFormatters.clear();
}

static int cached_label(double value, char* buffer, int capacity, void* data) {
    auto& state = *static_cast<FormatState*>(data);
    if (capacity <= 0)
        return -1;
    auto found = state.cache.find(value);
    if (found != state.cache.end()) {
        const auto& text = found->second;
        size_t n = std::min(text.size(), size_t(capacity - 1));
        while (n && n < text.size() && (static_cast<unsigned char>(text[n]) & 0xC0) == 0x80)
            --n;
        std::memcpy(buffer, text.data(), n);
        buffer[n] = 0;
        return int(n);
    }
    if (std::isfinite(value) && state.pending.size() < cacheLimit && state.pending.insert(value).second)
        state.requests.push_back(value);
    ImFormatString(buffer, capacity, state.fallback.c_str(), value);
    return -1; // Time locator and cursor use their native fallback on a miss.
}

// A source item can replace or edit the shared column without going through
// this pie's setters. Check both the draw and queued jobs against that column.
static bool pie_matches(const FormatState& state, const mvPieSeriesConfig& config) {
    if (state.pieSource.lock() != config.value || config.value->empty())
        return false;
    const auto& values = config.value->front();
    return state.pieValues.size() == values.size() && (values.empty() ||
        std::memcmp(state.pieValues.data(), values.data(), values.size() * sizeof(double)) == 0);
}

static PyObject* format_job(PyObject* args, bool finish) {
    unsigned long long id, revision;
    double value;
    PyObject* answer = nullptr;
    if (!PyArg_ParseTuple(args, finish ? "KKdO" : "KKd", &id, &revision, &value, &answer))
        return nullptr;
    auto* item = GetItem(*GContext->itemRegistry, id);
    std::shared_ptr<FormatState> state;
    if (item && item->type == mvAppItemType::mvPlotAxis)
        state = static_cast<mvPlotAxis*>(item)->configData.tickFormatter;
    else if (item && item->type == mvAppItemType::mvPieSeries)
        state = static_cast<mvPieSeries*>(item)->configData.labelFormatter;
    if (!state || state->revision != revision || !state->pending.count(value))
        Py_RETURN_NONE;
    if (state->pie && !pie_matches(*state, static_cast<mvPieSeries*>(item)->configData)) {
        invalidate_format(state);
        Py_RETURN_NONE;
    }
    if (!finish)
        return Py_BuildValue("(OOO)", (PyObject*)state->callback, (PyObject*)state->userData,
                             state->pie ? Py_True : Py_False);
    state->pending.erase(value);
    if (answer != Py_None) {
        Py_ssize_t n;
        auto* utf8 = PyUnicode_AsUTF8AndSize(answer, &n);
        if (!utf8)
            return nullptr;
        if (state->order.size() >= cacheLimit) {
            state->cache.erase(state->order.front());
            state->order.pop_front();
        }
        state->order.push_back(value);
        state->cache.emplace(value, std::string(utf8, size_t(n)));
    }
    Py_RETURN_NONE;
}

void set_shade_data(mvShadeSeriesConfig& config, PyObject* data) {
    auto columns = ToVectVectDouble(data);
    if (PyErr_Occurred())
        return;
    if (!columns.empty() && (columns.size() < 2 || columns[0].size() != columns[1].size())) {
        error(PyExc_ValueError, "shade series requires equal X and Y1 columns");
        return;
    }
    const bool explicitY2 = columns.size() > 2 && !columns[2].empty();
    if (explicitY2 && (config.hasReference || columns[2].size() != columns[0].size())) {
        error(PyExc_ValueError, "invalid second shade boundary");
        return;
    }
    // Keep exactly the supplied columns. Rendering supplies an implicit zero
    // boundary if Y2 was omitted, without padding the public static value.
    config.explicitY2 = explicitY2;
    *config.value = std::move(columns);
}

void set_pie_formatter(mvPieSeriesConfig& config, PyObject* fn) {
    if (fn == Py_None) {
        config.labelFormatter.reset();
        return;
    }
    if (!PyCallable_Check(fn)) {
        error(PyExc_TypeError, "label_formatter must be callable or None");
        return;
    }
    PyObject* module = PyImport_AddModule("dearpygui.dearpygui");
    if (!module)
        return;
    mvPyObject dispatch(PyObject_GetAttrString(module, "_plot_format_dispatch"));
    if (dispatch.isOk())
        config.labelFormatter = std::make_shared<FormatState>(fn, Py_None, dispatch, true);
}

PyObject* pie_formatter(const mvPieSeriesConfig& config) {
    return config.labelFormatter ? (PyObject*)config.labelFormatter->callback : Py_None;
}

void draw_pie(mvAppItem& item, const mvPieSeriesConfig& config) {
    const auto& values = (*config.value)[0];
    const auto& state = config.labelFormatter;
    if (state) {
        if (!pie_matches(*state, config)) {
            invalidate_format(state);
            state->pieSource = config.value;
            state->pieValues = values;
        }
        state->fallback = config.format;
        activeFormatters.emplace_back(item.uuid, state);
        ImPlot::PlotPieChart(config.clabels.data(), values.data(), int(values.size()),
            config.x, config.y, config.radius, cached_label, state.get(), config.angle, config.flags);
    } else {
        ImPlot::PlotPieChart(config.clabels.data(), values.data(), int(values.size()),
            config.x, config.y, config.radius, config.format.c_str(), config.angle, config.flags);
    }
}

template<bool inverse>
static double interpolate(double value, void* data) {
    const auto& knots = static_cast<const mvPlotAxisConfig*>(data)->knots;
    const auto x = [](const auto& pt) { return inverse ? pt.second : pt.first; };
    const auto y = [](const auto& pt) { return inverse ? pt.first : pt.second; };
    auto right = std::upper_bound(knots.begin() + 1, knots.end() - 1, value,
        [x](double val, const auto& pt) { return val < x(pt); });
    const auto& b = *right;
    const auto& a = *(right - 1);
    if (value == x(b))
        return y(b);
    const double t = (value - x(a)) / (x(b) - x(a));
    return y(a) + t * (y(b) - y(a));
}

void setup_scale(int slot, mvPlotAxis& axis) {
    auto& config = axis.configData;
    ImPlot::SetupAxisScale(slot, config.scale);
    if (!config.knots.empty())
        ImPlot::SetupAxisScale(slot, interpolate<false>, interpolate<true>, &config);
    if (auto& state = config.tickFormatter) {
        state->fallback = config.formatter.empty() ? IMPLOT_LABEL_FORMAT : config.formatter;
        activeFormatters.emplace_back(axis.uuid, state);
        ImPlot::SetupAxisFormat(slot, cached_label, state.get());
    } else if (config.formatter.size() >= sizeof(ImPlotAxis::FormatSpec)) {
        // ImPlot's fixed buffer could cut a '%' conversion in half. The
        // config string stays alive during the draw. Keep Time's date labels.
        ImPlot::SetupAxisFormat(slot, [](double value, char* buf, int size, void* data) {
            ImFormatString(buf, size, static_cast<const char*>(data), value);
            return -1;
        }, config.formatter.data());
    } else if (!config.formatter.empty()) {
        ImPlot::SetupAxisFormat(slot, config.formatter.c_str());
    }
}

Revision transform_revision(int slot) {
    auto* ctx = ImPlot::GetCurrentContext();
    if (!ctx || !ctx->CurrentPlot || slot < 0 || slot >= ImAxis_COUNT)
        return 0;
    const auto& axis = ctx->CurrentPlot->Axes[slot];
    return axis.TransformForward == interpolate<false> && axis.TransformData
        ? static_cast<mvPlotAxisConfig*>(axis.TransformData)->transformRevision : 0;
}


static PyObject* replace_ticks(mvPlotAxisConfig& config, PyObject* positions, PyObject* names, bool keep) {
    if (!PyTuple_Check(positions) || (names != Py_None && !PyTuple_Check(names)))
        return error(PyExc_TypeError, "expected tick tuples");
    const auto count = PyTuple_GET_SIZE(positions);
    if (count > INT_MAX || (names != Py_None && PyTuple_GET_SIZE(names) != count))
        return error(PyExc_ValueError, "invalid number of ticks");
    std::vector<std::string> labels;
    std::vector<const char*> pointers;
    std::vector<double> locations;
    locations.reserve(size_t(count));
    if (names != Py_None) {
        labels.reserve(size_t(count));
        pointers.reserve(size_t(count));
    }
    for (Py_ssize_t i = 0; i < count; ++i) {
        double value = PyFloat_AsDouble(PyTuple_GET_ITEM(positions, i));
        if (PyErr_Occurred())
            return nullptr;
        if (!std::isfinite(value))
            return error(PyExc_ValueError, "tick positions must be finite");
        locations.push_back(value);
        if (names != Py_None) {
            const char* text = PyUnicode_AsUTF8(PyTuple_GET_ITEM(names, i));
            if (!text)
                return nullptr;
            labels.emplace_back(text);
            pointers.push_back(labels.back().c_str());
        }
    }
    config.labels.swap(labels);
    config.clabels.swap(pointers);
    config.labelLocations.swap(locations);
    config.keepDefaultTicks = keep;
    Py_RETURN_NONE;
}

static PyObject* replace_knots(mvUUID axis, mvPlotAxisConfig& config, PyObject* pairs) {
    if (!PyTuple_Check(pairs))
        return error(PyExc_TypeError, "expected a tuple of knots");
    const auto n = PyTuple_GET_SIZE(pairs);
    if (n == 1 || (n && config.scale != ImPlotScale_Linear))
        return error(PyExc_ValueError, "custom transforms require at least two knots on a linear axis");
    Knots knots;
    knots.reserve(size_t(n));
    for (Py_ssize_t i = 0; i < n; ++i) {
        double x, y;
        PyObject* pair = PyTuple_GET_ITEM(pairs, i);
        if (!PyTuple_Check(pair) || !PyArg_ParseTuple(pair, "dd", &x, &y))
            return error(PyExc_TypeError, "each knot must be a numeric pair");
        if (!std::isfinite(x) || !std::isfinite(y) ||
            (i && (x <= knots.back().first || y <= knots.back().second)))
            return error(PyExc_ValueError, "both knot coordinates must be finite and strictly increasing");
        knots.emplace_back(x, y);
    }
    if (linked(axis) && config.knots!=knots)
        return error(PyExc_ValueError, "Linked axes must use identical transforms");
    config.knots.swap(knots);
    config.transformRevision = ++sequence;
    Py_RETURN_NONE;
}

// These two native formatting paths supply exactly one double to printf.
// Literal text and escaped percent signs may surround one floating conversion.
static bool numeric_format(std::string_view text) {
    if (text.find('\0') != std::string_view::npos)
        return false;
    bool converted = false;
    size_t i = 0;
    auto digits = [&]() {
        int n = 0;
        while (i < text.size() && text[i] >= '0' && text[i] <= '9') {
            n = n * 10 + (text[i++] - '0');
            if (n > 65535) // Bound padding and precision work on the render thread.
                return false;
        }
        return true;
    };
    while (i < text.size()) {
        if (text[i++] != '%')
            continue;
        if (i < text.size() && text[i] == '%') {
            ++i;
            continue;
        }
        if (converted)
            return false;
        converted = true;
        while (i < text.size() && std::strchr("-+ #0", text[i]))
            ++i;
        if (!digits())
            return false;
        if (i < text.size() && text[i] == '.') {
            ++i;
            if (!digits())
                return false;
        }
        if (i < text.size() && text[i] == 'l')
            ++i;
        if (i == text.size() || !std::strchr("aAeEfFgG", text[i++]))
            return false;
    }
    return true;
}

bool validate_plot_format(mvAppItemType type, PyObject* kwargs) {
    if (!kwargs || (type != mvAppItemType::mvPlotAxis && type != mvAppItemType::mvPieSeries))
        return true;
    const char* field = type == mvAppItemType::mvPlotAxis ? "tick_format" : "format";
    PyObject* obj = PyDict_GetItemString(kwargs, field);
    if (!obj)
        return true;
    Py_ssize_t n;
    const char* text = PyUnicode_AsUTF8AndSize(obj, &n);
    if (!text)
        return false;
    if (!numeric_format(std::string_view(text, size_t(n)))) {
        PyErr_Format(PyExc_ValueError, "%s requires a valid format for one floating-point value", field);
        return false;
    }
    return true;
}

bool scales_validate(mvAppItem& item, PyObject* kwargs) {
    if (!kwargs)
        return true;
    if (!validate_plot_format(item.type, kwargs))
        return false;
    if (item.type == mvAppItemType::mvShadeSeries) {
        auto& config = static_cast<mvShadeSeries&>(item).configData;
        PyObject* ref = PyDict_GetItemString(kwargs, "reference");
        PyObject* y2 = PyDict_GetItemString(kwargs, "y2");
        const bool constant = ref ? ref != Py_None : config.hasReference;
        const bool curve = y2 ? PyObject_Length(y2) > 0 : config.explicitY2;
        if (PyErr_Occurred())
            return false;
        if (constant && curve) {
            error(PyExc_ValueError, "reference and nonempty y2 are mutually exclusive");
            return false;
        }
    } else if (item.type == mvAppItemType::mvStemSeries && PyDict_GetItemString(kwargs, "reference") == Py_None) {
        error(PyExc_TypeError, "stem reference must be numeric");
        return false;
    }
    return true;
}

static PyObject* color_presets(const char* name) {
    const std::string_view key(name);
    ImPlotStyle style;
    if (key == "auto") ImPlot::StyleColorsAuto(&style);
    else if (key == "classic") ImPlot::StyleColorsClassic(&style);
    else if (key == "dark") ImPlot::StyleColorsDark(&style);
    else if (key == "light") ImPlot::StyleColorsLight(&style);
    else return error(PyExc_ValueError, "unknown plot color preset");
    PyObject* result = PyDict_New();
    if (!result)
        return nullptr;
    for (int i = 0; i < ImPlotCol_COUNT; ++i) {
        const auto& col = style.Colors[i];
        auto rgba = [](float c) { return IM_F32_TO_INT8_SAT(c); };
        mvPyObject value(col.w == -1 ? GetPyNone()
            : Py_BuildValue("(iiii)", rgba(col.x), rgba(col.y), rgba(col.z), rgba(col.w)));
        mvPyObject index(PyLong_FromLong(i));
        if (!value.isOk() || !index.isOk() || PyDict_SetItem(result, index, value) < 0) {
            Py_DECREF(result);
            return nullptr;
        }
    }
    return result;
}

static PyObject* input_presets(const char* name) {
    const std::string_view key(name);
    ImPlotInputMap map;
    if (key == "default") ImPlot::MapInputDefault(&map);
    else if (key == "reverse") ImPlot::MapInputReverse(&map);
    else return error(PyExc_ValueError, "unknown plot input preset");
    return Py_BuildValue("{s:i,s:i,s:i,s:i,s:i,s:i,s:i,s:i,s:i,s:i,s:i,s:d}",
        "pan_button", map.Pan, "fit_button", map.Fit, "context_menu_button", map.Menu,
        "box_select_button", map.Select, "box_select_cancel_button", map.SelectCancel,
        "pan_mod", int(map.PanMod), "box_select_mod", int(map.SelectMod),
        "horizontal_mod", int(map.SelectHorzMod), "vertical_mod", int(map.SelectVertMod),
        "override_mod", int(map.OverrideMod), "zoom_mod", int(map.ZoomMod), "zoom_rate", 0.1);
}

static PyObject* colormaps() {
    // ImPlot's registration table outlives mvColorMap. Rebuild the tag mapping
    // from live items rather than treating an ImPlot index as a DPG identifier.
    std::unordered_map<int, mvUUID> tags;
    for (const auto& entry : GContext->itemRegistry->allItems) {
        auto* item = entry.second;
        if (item && item->type == mvAppItemType::mvColorMap)
            tags[static_cast<mvColorMap*>(item)->configData.colorMap] = item->uuid;
    }
    const int count = ImPlot::GetColormapCount();
    PyObject* result = PyList_New(count);
    if (!result)
        return nullptr;
    for (int i = 0; i < count; ++i) {
        auto found = tags.find(i);
        mvPyObject tag(found != tags.end() ? PyLong_FromUnsignedLongLong(found->second) : GetPyNone());
        PyObject* record = tag.isOk() ? Py_BuildValue("{s:i,s:s,s:i,s:O}",
            "index", i, "name", ImPlot::GetColormapName(i),
            "size", ImPlot::GetColormapSize(i), "tag", (PyObject*)tag) : nullptr;
        if (!record) {
            Py_DECREF(result);
            return nullptr;
        }
        PyList_SET_ITEM(result, i, record);
    }
    return result;
}

PyObject* scales(const char* operation, PyObject* args) {
    const std::string_view op(operation);
    if (!GContext) {
        if (op == "begin" || op == "finish")
            Py_RETURN_NONE;
        return error(PyExc_RuntimeError, "no active Dear PyGui context");
    }
    mvPySafeLockGuard lock(GContext->mutex);
    if (op == "begin" || op == "finish")
        return format_job(args, op == "finish");
    if (op == "colormaps")
        return colormaps();
    if (op == "input" || op == "colors") {
        const char* name;
        if (!PyArg_ParseTuple(args, "s", &name))
            return nullptr;
        return op == "input" ? input_presets(name) : color_presets(name);
    }
    if (op == "marker") {
        int marker;
        if (!PyArg_ParseTuple(args, "i", &marker))
            return nullptr;
        if (marker < ImPlotMarker_None || marker >= ImPlotMarker_COUNT)
            return error(PyExc_ValueError, "invalid plot marker");
        return PyUnicode_FromString(ImPlot::GetMarkerName(marker));
    }
    PyObject* raw = PyTuple_GetItem(args, 0);
    if (!raw)
        return nullptr;
    if ((!PyLong_Check(raw) && !PyUnicode_Check(raw)) || PyBool_Check(raw))
        return error(PyExc_TypeError, "expected an item UUID or alias");
    auto id = GetIDFromPyObject(raw);
    auto* item = GetItem(*GContext->itemRegistry, id);
    if (!item) {
        PyErr_SetObject(PyExc_KeyError, raw);
        return nullptr;
    }
    if (op == "histogram") {
        if (item->type != mvAppItemType::mvHistogramSeries && item->type != mvAppItemType::mv2dHistogramSeries)
            return error(PyExc_ValueError, "expected a histogram series");
        auto found = results.find(id);
        if (found == results.end() || found->second.item.lock().get() != item)
            Py_RETURN_NONE;
        const auto& record = found->second;
        return Py_BuildValue("{s:i,s:d,s:O,s:O}", "frame", publishedFrame, "maximum", record.maximum,
            "density", record.flags & ImPlotHistogramFlags_Density ? Py_True : Py_False,
            "cumulative", record.flags & ImPlotHistogramFlags_Cumulative ? Py_True : Py_False);
    }
    if (item->type != mvAppItemType::mvPlotAxis)
        return error(PyExc_ValueError, "expected a plot axis");
    auto& config = static_cast<mvPlotAxis*>(item)->configData;
    if (op == "ticks") {
        PyObject *values, *names;
        int keep;
        if (!PyArg_ParseTuple(args, "OOOp", &raw, &values, &names, &keep))
            return nullptr;
        return replace_ticks(config, values, names, keep != 0);
    }
    if (op == "transform") {
        PyObject* knots;
        if (!PyArg_ParseTuple(args, "OO", &raw, &knots))
            return nullptr;
        return replace_knots(id, config, knots);
    }
    if (op == "formatter") {
        PyObject *fn, *user, *dispatch;
        if (!PyArg_ParseTuple(args, "OOOO", &raw, &fn, &user, &dispatch))
            return nullptr;
        if (fn == Py_None) {
            ++sequence;
            config.tickFormatter.reset();
        } else {
            if (!PyCallable_Check(fn) || !PyCallable_Check(dispatch))
                return error(PyExc_TypeError, "formatter must be callable or None");
            config.tickFormatter = std::make_shared<FormatState>(fn, user, dispatch, false);
        }
        Py_RETURN_NONE;
    }
    return error(PyExc_ValueError, "unknown plot scales operation");
}
} // namespace plots
