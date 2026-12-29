#include "mvPyUtils.h"
#pragma hdrstop

#include "stream.h"
#include "mvContext.h"
#include "mvItemRegistry.h"
#include "mvPlotting.h"
#include "lines/backend.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <climits>
#include <cmath>
#include <cstring>
#include <limits>
#include <memory>
#include <string_view>
#include <thread>
#include <unordered_map>

namespace plots {
namespace {
using Index = unsigned long long;
using Clock = std::chrono::steady_clock;
using Matrix = std::vector<std::vector<double>>;
constexpr Index maxIndex = (std::numeric_limits<Index>::max)();
// The start of a replacement is next - 1, so a one-for-one replacement is
// legal even at the last representable next_index. Never form next + count first.
constexpr bool fits(Index start, Index count) { return count <= maxIndex - start; }
static_assert(fits(maxIndex - 1, 1) && !fits(maxIndex - 1, 2));
static_assert(fits(maxIndex, 0) && !fits(maxIndex, 1));
Index nowNs() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        Clock::now().time_since_epoch()).count();
}

// Appending has two short locked phases. During validation we retain only the
// ring allocation. An item reference here could keep its alias alive, run its
// destructor against a new context, or erase the replacement UUID.
bool accepting = false;           // protected by the GIL
Index contextGeneration = 0;
std::atomic<int> waiting{0};      // callers waiting for the registry lock
struct Failure {};
[[noreturn]] void fail(PyObject* exception, const char* message) {
    PyErr_SetString(exception, message);
    throw Failure{};
}
void checkContext(Index epoch) {
    if (!accepting || !GContext || epoch != contextGeneration)
        fail(PyExc_RuntimeError, "No live context for this series operation");
}
class RegistryLock {
    std::unique_lock<std::recursive_mutex> lock;
public:
    explicit RegistryLock(Index epoch) {
        checkContext(epoch);
        ++waiting;
        Py_BEGIN_ALLOW_THREADS
        lock = std::unique_lock<std::recursive_mutex>(GContext->mutex);
        Py_END_ALLOW_THREADS
        --waiting;
        checkContext(epoch);
    }
};
Index integer(PyObject* obj, const char* what) {
    if (!PyLong_Check(obj) || PyBool_Check(obj)) fail(PyExc_TypeError, what);
    Index n = PyLong_AsUnsignedLongLong(obj);
    if (PyErr_Occurred()) fail(PyExc_ValueError, what);
    return n;
}
double number(PyObject* obj) {
    if (PyFloat_CheckExact(obj)) return PyFloat_AS_DOUBLE(obj);
    if (PyBool_Check(obj) || !PyNumber_Check(obj))
        fail(PyExc_TypeError, "A numeric sample is required");
    double n = PyFloat_AsDouble(obj);
    if (PyErr_Occurred()) {
        if (PyErr_ExceptionMatches(PyExc_OverflowError))
            fail(PyExc_ValueError, "Sample outside the double range");
        throw Failure{};
    }
    return n;
}
bool sequence(PyObject* obj) { return PyList_Check(obj) || PyTuple_Check(obj); }
mvUUID idOf(PyObject* tag) {
    if (PyUnicode_Check(tag)) {
        auto name = PyUnicode_AsUTF8(tag);
        if (!name) throw Failure{};
        auto uuid = GetIdFromAlias(*GContext->itemRegistry, name);
        if (!uuid) fail(PyExc_KeyError, "Unknown item alias");
        return uuid;
    }
    return integer(tag, "Use a UUID or an alias");
}
mvAppItem* resolve(PyObject* tag) {
    auto item = GetItem(*GContext->itemRegistry, idOf(tag));
    if (!item) fail(PyExc_KeyError, "Unknown item");
    return item;
}

struct Grid {
    double start = 0, step = 0;
    Grid(PyObject* origin, PyObject* increment) {
        if (origin == Py_None && increment == Py_None) return;
        if (origin == Py_None || increment == Py_None)
            fail(PyExc_ValueError, "Set x_start and x_step together");
        start = number(origin);
        step = number(increment);
        if (!std::isfinite(start) || !std::isfinite(step) || !step)
            fail(PyExc_ValueError, "Grid requires finite x_start and finite nonzero x_step");
    }
    bool enabled() const { return step != 0; }
    double at(Index i) const { return start + double(i) * step; }
    void validate(Index next, Index count) const {
        if (!fits(next, count)) fail(PyExc_ValueError, "Absolute index overflow");
        if (!enabled()) return;
        double previous = next ? at(next - 1) : start;
        for (Index i = next; i < next + count; ++i) {
            double x = at(i);
            if (!std::isfinite(x) || (i && x == previous))
                fail(PyExc_ValueError, "Nonfinite or indistinguishable adjacent X values");
            previous = x;
        }
    }
};

// Only numerical values cross the Python / render boundary. The physical array
// is never rotated. Each logical column starts at the same absolute sample.
struct Ring {
    const size_t capacity, channels;
    const Grid grid;
    std::array<std::unique_ptr<double[]>, 5> data;
    // Only explicit XY allows rewriting a logical index. One stamp per
    // physical slot lets each consumer compare with its own last drawn frame.
    // Slots outside [first(), next) are never read.
    std::unique_ptr<Index[]> writes;
    size_t size = 0;
    Index next = 0, revision = 0;
    mvUUID id = 0;
    Index accepted = 0, wait = 0, bytes = 0;
    Ring(size_t n, size_t c, Grid g) : capacity(n), channels(c), grid(g) {
        if (capacity > SIZE_MAX / sizeof(double) / (channels - grid.enabled()))
            throw std::bad_alloc();
        for (size_t j = grid.enabled(); j < channels; ++j)
            data[j].reset(new double[capacity]);
        if (channels == 2 && !grid.enabled()) writes.reset(new Index[capacity]);
    }
    Index first() const { return next - size; }
    double sample(size_t c, size_t i) const {
        const auto absolute = first() + i;
        if (!c && grid.enabled()) return grid.at(absolute);
        return data[c][absolute % capacity];
    }
};

struct Binding {
    std::shared_ptr<Ring> ring;
    size_t count = 2;
    std::array<size_t, 3> cols{0, 1, 2};
    Index generation = 0;
    int frame = -1;
    Index revision = 0, first = 0, next = 0, drawn = 0, elapsed = 0;
    Index accepted = 0, wait = 0, bytes = 0;
    Index uploaded = 0, vertices = 0;
    double geometryMs = 0., uploadMs = 0.;
    Lines::Trace trace() const {
        const auto& r = *ring;
        return {r.data[0].get(), r.data[cols[1]].get(), r.capacity, r.size, r.first(),
                r.revision, generation, cols[1], r.grid.start, r.grid.step, r.writes.get()};
    }
};
std::unordered_map<mvAppItem*, std::shared_ptr<Ring>> buffers;
std::unordered_map<mvAppItem*, Binding> bindings;
// DPG internally pads several series to five columns. Keep that layout intact
// for source sharing and expose only the requested columns after detaching.
std::unordered_map<mvAppItem*, size_t> exposed;
Index nextBinding = 0;

std::shared_ptr<Ring> ringFor(PyObject* tag) {
    auto it = buffers.find(resolve(tag));
    if (it == buffers.end()) fail(PyExc_ValueError, "Item is not a series buffer");
    return it->second;
}

struct BufferView {
    Py_buffer view{};
    ~BufferView() { if (view.obj) PyBuffer_Release(&view); }
};
template<class T> double unpack(const char* src, bool reverse) {
    T value;
    auto dst = reinterpret_cast<char*>(&value);
    if (reverse) std::reverse_copy(src, src + sizeof(T), dst);
    else std::memcpy(dst, src, sizeof(T));
    return value;
}

// Validate even the discarded prefix of oversized batches. Temporary storage
// for each input column is bounded by the capacity, independent of batch size.
struct Batch {
    Matrix data;
    size_t written = 0;
    Index bytes = 0;
    void copy(PyObject* input, size_t index, size_t capacity, bool x) {
        mvPyObject guard(input, true);
        BufferView borrowed;
        Py_buffer& view = borrowed.view;
        bool typed = !sequence(input), reverse = false;
        size_t n;
        if (typed) {
            if (!PyObject_CheckBuffer(input)) fail(PyExc_TypeError, "Expected a list, tuple or float buffer");
            if (PyObject_GetBuffer(input, &view, PyBUF_STRIDES | PyBUF_FORMAT) < 0)
                throw Failure{};
            if (view.ndim != 1 || !view.shape || !view.strides || view.strides[0] <= 0 ||
                view.shape[0] < 0 || (view.suboffsets && view.suboffsets[0] >= 0))
                fail(PyExc_ValueError, "Use a direct one-dimensional buffer with positive stride");
            const char* format = view.format ? view.format : "";
            if (*format && std::strchr("@=<>!", *format)) {
                const unsigned short one = 1;
                const bool little = *reinterpret_cast<const unsigned char*>(&one) != 0;
                reverse = *format == '<' ? !little : (*format == '>' || *format == '!') && little;
                ++format;
            }
            if (!((std::strcmp(format, "f") == 0 && view.itemsize == 4) ||
                  (std::strcmp(format, "d") == 0 && view.itemsize == 8)))
                fail(PyExc_TypeError, "Expected a float32 or float64 buffer");
            n = size_t(view.shape[0]);
            if (n > size_t(PY_SSIZE_T_MAX) / view.itemsize ||
                Py_ssize_t(n) * view.itemsize != view.len ||
                (n && (!view.buf || n - 1 > size_t(PY_SSIZE_T_MAX) / view.strides[0])))
                fail(PyExc_ValueError, "Inconsistent buffer shape or stride");
        } else n = PySequence_Fast_GET_SIZE(input);
        if (!index) written = n;
        else if (n != written) fail(PyExc_ValueError, "All columns must have the same length");
        const size_t keep = (std::min)(n, capacity);
        auto& dst = data[index];
        dst.resize(keep);
        bytes += n * (typed ? view.itemsize : sizeof(double));
        for (size_t i = 0; i < n; ++i) {
            // Let another writer, deletion or shutdown proceed on large batches.
            // Re-read list slots after yielding. Never save a pointer to ob_item.
            if (i && (i & 16383) == 0) {
                Py_BEGIN_ALLOW_THREADS
                std::this_thread::yield();
                Py_END_ALLOW_THREADS
            }
            double value;
            if (typed) {
                auto p = static_cast<const char*>(view.buf) + i * view.strides[0];
                value = view.itemsize == 8 ? unpack<double>(p, reverse) : unpack<float>(p, reverse);
            } else {
                if (size_t(PySequence_Fast_GET_SIZE(input)) != n)
                    fail(PyExc_RuntimeError, "Column length changed during append");
                PyObject* element = PySequence_Fast_GET_ITEM(input, i);
                if (PyFloat_CheckExact(element)) value = PyFloat_AS_DOUBLE(element);
                else {
                    mvPyObject pin(element, true);
                    value = number(element);
                }
            }
            if (x && !std::isfinite(value)) fail(PyExc_ValueError, "Explicit X samples must be finite");
            if (i >= n - keep) dst[i - (n - keep)] = value;
        }
    }
    void prepare(const Ring& ring, PyObject* columns) {
        if (!sequence(columns)) fail(PyExc_TypeError, "Expected a sequence of columns");
        size_t count = ring.channels - ring.grid.enabled();
        if (size_t(PySequence_Fast_GET_SIZE(columns)) != count)
            fail(PyExc_ValueError, "Incorrect number of input columns");
        // Pin the column objects independently of mutations of the outer list.
        mvPyObject pinned(PyTuple_New(count));
        if (!pinned.isOk()) throw Failure{};
        for (size_t c = 0; c < count; ++c)
            PyTuple_SET_ITEM(static_cast<PyObject*>(pinned), c, Py_NewRef(PySequence_Fast_GET_ITEM(columns, c)));
        data.resize(count);
        for (size_t c = 0; c < count; ++c)
            copy(PyTuple_GET_ITEM(static_cast<PyObject*>(pinned), c), c, ring.capacity, !c && !ring.grid.enabled());
    }
};

PyObject* append(PyObject* tag, PyObject* columns, PyObject* requested, PyObject* tail, Index epoch) {
    const Index start = nowNs();
    const Index replace = integer(tail, "replace_tail must be the integer 0 or 1");
    if (replace > 1) fail(PyExc_ValueError, "replace_tail must be 0 or 1");
    const Index expected = requested == Py_None ? 0 : integer(requested, "Invalid expected_revision");
    std::shared_ptr<Ring> ring;
    Index next, initialRevision;
    {
        RegistryLock lock(epoch);
        ring = ringFor(tag);
        if (replace && !ring->writes)
            fail(PyExc_ValueError, "Replacing a tail requires exactly two explicit X and Y channels");
        initialRevision = ring->revision;
        next = ring->next;
    }
    Index wait = nowNs() - start;
    Batch batch;
    batch.prepare(*ring, columns);
    if (!replace) ring->grid.validate(next, batch.written);
    // Allocating a tracked Python container can run cyclic GC and user
    // finalizers. Do that before the last revision check, outside the lock.
    mvPyObject result(PyDict_New());
    if (!result.isOk()) return nullptr;
    const auto before = nowNs();
    RegistryLock lock(epoch);
    wait += nowNs() - before;
    if (PyUnicode_Check(tag)) {
        const char* name = PyUnicode_AsUTF8(tag);
        if (!name) return nullptr;
        if (GetIdFromAlias(*GContext->itemRegistry, name) != ring->id)
            fail(PyExc_RuntimeError, "Buffer alias changed during append");
    }
    auto current = buffers.find(GetItem(*GContext->itemRegistry, ring->id));
    if (current == buffers.end() || current->second != ring)
        fail(PyExc_RuntimeError, "Buffer replaced or deleted during append");
    if ((requested != Py_None && expected != ring->revision) ||
        (replace && initialRevision != ring->revision))
        fail(PyExc_RuntimeError, "Series buffer revision conflict");
    if (replace && (!ring->size || !batch.written))
        fail(PyExc_ValueError, "Replacing a tail requires nonempty history and a nonempty batch");
    const Index writeStart = ring->next - replace;
    if (replace || ring->next != next) ring->grid.validate(writeStart, batch.written);
    const size_t total = ring->size - size_t(replace) + batch.written;
    const size_t size = (std::min)(ring->capacity, total);
    const Index revision = ring->revision + (batch.written ? 1 : 0);
    if (revision < ring->revision) fail(PyExc_RuntimeError, "Revision overflow");
    // Only plain scalar fields remain. A failed allocation leaves all
    // columns, write stamps and publication counters untouched.
    auto field = [&](const char* key, Index value) {
        mvPyObject number(PyLong_FromUnsignedLongLong(value));
        if (!number.isOk() || PyDict_SetItemString(result, key, number) < 0) throw Failure{};
    };
    field("written", batch.written);
    field("dropped", total - size);
    field("size", size);
    field("revision", revision);
    if (!batch.written) return Py_NewRef(static_cast<PyObject*>(result));
    Index end = writeStart + batch.written;
    size_t keep = batch.data.front().size();
    size_t head = (end - keep) % ring->capacity;
    size_t first = (std::min)(keep, ring->capacity - head);
    for (size_t c = 0; c < batch.data.size(); ++c) {
        auto src = batch.data[c].data();
        auto dst = ring->data[c + ring->grid.enabled()].get();
        std::copy_n(src, first, dst + head);
        std::copy_n(src + first, keep - first, dst);
    }
    if (ring->writes) {
        std::fill_n(ring->writes.get() + head, first, revision);
        std::fill_n(ring->writes.get(), keep - first, revision);
    }
    ring->next = end;
    ring->size = size;
    ring->revision = revision;
    ring->bytes = batch.bytes;
    ring->wait = wait;
    ring->accepted = nowNs();
    return Py_NewRef(static_cast<PyObject*>(result));
}

template<class Read>
PyObject* copyValues(size_t cols, size_t count, Read sample) {
    auto out = PyList_New(cols);
    if (!out) return nullptr;
    for (size_t c = 0; c < cols; ++c) {
        auto row = PyList_New(count);
        if (!row) { Py_DECREF(out); return nullptr; }
        PyList_SET_ITEM(out, c, row);
        for (size_t i = 0; i < count; ++i) {
            auto value = PyFloat_FromDouble(sample(c, i));
            if (!value) { Py_DECREF(out); return nullptr; }
            PyList_SET_ITEM(row, i, value);
        }
    }
    return out;
}

PyObject* addBuffer(PyObject* args, Index epoch) {
    auto arg = [&](int i) { return PyTuple_GET_ITEM(args, i); };
    auto capacity = integer(arg(0), "capacity must be an integer in [1, INT_MAX]");
    auto channels = integer(arg(1), "channels must be an integer in [2, 5]");
    if (!capacity || capacity > INT_MAX || channels < 2 || channels > 5)
        fail(PyExc_ValueError, "Expected 1..INT_MAX points and 2..5 channels");
    Grid grid(arg(2), arg(3));
    auto ring = std::make_shared<Ring>(size_t(capacity), size_t(channels), grid);
    RegistryLock lock(epoch);
    auto& registry = *GContext->itemRegistry;
    auto tag = arg(4);
    std::string alias;
    mvUUID id = 0;
    if (PyUnicode_Check(tag)) {
        const char* text = PyUnicode_AsUTF8(tag);
        if (!text) throw Failure{};
        alias = text;
        if (alias.empty() || GetIdFromAlias(registry, alias))
            fail(PyExc_ValueError, "Expected an unused nonempty alias");
    } else {
        id = integer(tag, "Buffer tag must be an integer or string");
        if (id && GetItem(registry, id)) fail(PyExc_ValueError, "Buffer UUID is in use");
    }
    auto parent = idOf(arg(5));
    auto& stack = mvItemRegistry::threadContext.containers;
    if (!parent && !stack.empty() && stack.top()->type == mvAppItemType::mvValueRegistry)
        parent = stack.top()->uuid;
    if (parent) {
        auto root = GetItem(registry, parent);
        if (!root) fail(PyExc_KeyError, "Unknown value registry");
        if (root->type != mvAppItemType::mvValueRegistry)
            fail(PyExc_ValueError, "A series buffer requires a value_registry parent");
    } else {
        // Use the ordinary reserved value registry slot when available.
        constexpr mvUUID reserved = MV_RESERVED_UUID_start + 3;
        auto root = GetItem(registry, reserved);
        if (root && root->type != mvAppItemType::mvValueRegistry)
            fail(PyExc_ValueError, "Default value registry slot occupied");
        if (id == reserved) fail(PyExc_ValueError, "UUID reserved for the value registry");
        parent = reserved;
        if (!root) {
            auto owner = DearPyGui::CreateEntity(mvAppItemType::mvValueRegistry, parent);
            if (!AddItemWithRuntimeChecks(registry, owner, 0, 0))
                fail(PyExc_RuntimeError, "Unable to install value registry");
            registry.allItems[parent] = owner.get();
        }
    }
    if (!id) do { id = GenerateUUID(); } while (GetItem(registry, id));
    ring->id = id;
    auto proxy = DearPyGui::CreateEntity(mvAppItemType::mvDoubleValue, id);
    buffers.emplace(proxy.get(), ring);
    if (!AddItemWithRuntimeChecks(registry, proxy, parent, 0))
        fail(PyExc_RuntimeError, "Unable to install series buffer");
    registry.allItems[id] = proxy.get();
    if (!alias.empty()) {
        AddAlias(registry, alias, id);
        return Py_NewRef(tag);
    }
    return PyLong_FromUnsignedLongLong(id);
}

size_t seriesColumns(mvAppItem* item) {
    switch (item->type) {
    case mvAppItemType::mvLineSeries:
    case mvAppItemType::mvBarSeries:
    case mvAppItemType::mvDigitalSeries:
    case mvAppItemType::mvScatterSeries:
    case mvAppItemType::mvStairSeries:
        return 2;
    case mvAppItemType::mvShadeSeries:
        return static_cast<mvShadeSeries*>(item)->configData.hasReference ? 2 : 3;
    default:
        fail(PyExc_ValueError, "Unsupported buffer consumer");
    }
}
Matrix& values(mvAppItem* item) {
    return **static_cast<std::shared_ptr<Matrix>*>(item->getValue());
}
void transitionLine(mvAppItem* item, const char* event, const Lines::Trace* trace = nullptr) {
    if (item->type == mvAppItemType::mvLineSeries) {
        auto& state = static_cast<mvLineSeries*>(item)->configData.line;
        Lines::transition(state, event, trace);
        ++state.revision;
    }
}

PyObject* bind(mvAppItem* item, std::shared_ptr<Ring> ring, PyObject* channels, PyObject* continuation) {
    if (!PyBool_Check(continuation)) fail(PyExc_TypeError, "continue_signal must be bool");
    const bool carry = continuation == Py_True;
    Binding b;
    b.count = seriesColumns(item);
    if (item->config.source || stream_bound(item))
        fail(PyExc_ValueError, "Remove the previous source or binding before binding");
    for (auto& entry : GContext->itemRegistry->allItems)
        if (entry.second && entry.second->config.source == item->uuid)
            fail(PyExc_ValueError, "A source of another series cannot be bound");
    auto& data = values(item);
    if (carry) {
        if (item->type != mvAppItemType::mvLineSeries || !ring->size)
            fail(PyExc_ValueError, "Continuing a signal requires a line and a nonempty buffer");
        const auto& state = static_cast<mvLineSeries*>(item)->configData.line;
        if (!state.perRun || !state.style || data.size() < 2 || data[0].empty() ||
            data[0].size() != data[1].size())
            fail(PyExc_ValueError, "Continue a styled per_run line with nonempty static XY data");
    } else {
        for (const auto& column : data)
            if (!column.empty()) fail(PyExc_ValueError, "Clear static data before binding");
    }
    if (channels != Py_None) {
        if (!sequence(channels)) fail(PyExc_TypeError, "Use a list or tuple of channel indices");
        if (size_t(PySequence_Fast_GET_SIZE(channels)) != b.count)
            fail(PyExc_ValueError, "Wrong number of channels for this series");
        for (size_t c = 0; c < b.count; ++c)
            b.cols[c] = size_t(integer(PySequence_Fast_GET_ITEM(channels, c), "Invalid channel index"));
    }
    for (size_t c = 0; c < b.count; ++c)
        if (b.cols[c] >= ring->channels || (!c && b.cols[c]) || (c && !b.cols[c]))
            fail(PyExc_ValueError, "Use channel 0 for X followed by existing Y channels");
    // Reserve all storage before discarding the static data or its phase.
    // A deleted buffer must expose an empty value, never the pre-bind series.
    Matrix empty;
    if (carry || data.size() < 5) empty.resize(5);
    b.ring = std::move(ring);
    auto bound = bindings.emplace(item, std::move(b)).first;
    try {
        exposed.insert_or_assign(item, bound->second.count);
    } catch (...) {
        bindings.erase(bound);
        throw;
    }
    bound->second.generation = ++nextBinding;
    transitionLine(item, carry ? "bind" : "source_changed");
    if (!empty.empty()) data.swap(empty);
    Py_RETURN_NONE;
}

PyObject* unbind(mvAppItem* item, PyObject* keep) {
    if (!PyBool_Check(keep)) fail(PyExc_TypeError, "keep_data must be bool");
    auto it = bindings.find(item);
    if (it == bindings.end()) fail(PyExc_ValueError, "Series has no active binding");
    auto& b = it->second;
    Matrix output(5);
    if (keep == Py_True) {
        for (size_t c = 0; c < b.count; ++c) {
            output[c].reserve(b.ring->size);
            for (size_t i = 0; i < b.ring->size; ++i)
                output[c].push_back(b.ring->sample(b.cols[c], i));
        }
    }
    if (keep == Py_True && item->type == mvAppItemType::mvLineSeries) {
        // Capture the current logical-to-physical mapping while the ring is
        // still bound, including any writes since the last rendered frame.
        const auto trace = b.trace();
        transitionLine(item, "unbind", &trace);
    } else {
        transitionLine(item, "source_changed");
    }
    if (item->type == mvAppItemType::mvShadeSeries)
        static_cast<mvShadeSeries*>(item)->configData.explicitY2 = !output[2].empty();
    values(item).swap(output);
    bindings.erase(it);
    Py_RETURN_NONE;
}

PyObject* dispatch(std::string_view op, PyObject* args) {
    const Index epoch = contextGeneration;
    checkContext(epoch);
    const int expected = op == "add" ? 6 :
        op == "append" || op == "bind" ? 4 :
        op == "read" || op == "uniform" ? 3 :
        op == "unbind" ? 2 :
        op == "info" || op == "clear" || op == "pair" || op == "stats" || op == "accepted" ? 1 : 0;
    if (!expected || !PyTuple_Check(args) || PyTuple_GET_SIZE(args) != expected)
        fail(PyExc_TypeError, "Invalid stream operation or argument count");
    auto arg = [&](int i) { return PyTuple_GET_ITEM(args, i); };
    if (op == "append") return append(arg(0), arg(1), arg(2), arg(3), epoch);
    if (op == "add") return addBuffer(args, epoch);
    if (op == "uniform") {
        Grid grid(arg(1), arg(2));
        if (!grid.enabled()) fail(PyExc_ValueError, "Uniform lines require x_start and x_step");
        Batch batch;
        batch.data.resize(1);
        batch.copy(arg(0), 0, INT_MAX, false);
        if (batch.written > INT_MAX) fail(PyExc_ValueError, "Too many line samples");
        grid.validate(0, batch.written);
        checkContext(epoch);
        return copyValues(2, batch.written, [&](size_t c, size_t i) {
            return c ? batch.data[0][i] : grid.at(i);
        });
    }
    RegistryLock lock(epoch);
    if (op == "bind") return bind(resolve(arg(0)), ringFor(arg(1)), arg(2), arg(3));
    if (op == "unbind") return unbind(resolve(arg(0)), arg(1));
    if (op == "pair") {
        auto item = resolve(arg(0));
        if (item->type != mvAppItemType::mvLineSeries)
            fail(PyExc_ValueError, "Uniform data requires a line series");
        exposed[item] = 2;
        Py_RETURN_NONE;
    }
    if (op == "stats") {
        auto binding = bindings.find(resolve(arg(0)));
        if (binding == bindings.end() || binding->second.frame != GContext->frame) Py_RETURN_NONE;
        auto& b = binding->second;
        return Py_BuildValue("{s:i,s:K,s:K,s:K,s:K,s:K,s:K,s:d,s:d,s:K,s:K,s:d,s:d,s:K,s:K}",
            "frame", b.frame, "buffer", Index(b.ring->id), "revision", b.revision,
            "first_index", b.first, "next_index", b.next, "accepted_ns", b.accepted,
            "drawn_ns", b.drawn, "read_ms", (std::max)(0., double(b.elapsed) / 1e6 - b.geometryMs - b.uploadMs),
            "wait_ms", double(b.wait) / 1e6, "input_bytes", b.bytes, "generation", b.generation,
            "geometry_ms", b.geometryMs, "upload_ms", b.uploadMs, "uploaded_bytes", b.uploaded,
            "drawlist_bytes", b.vertices);
    }
    auto r = ringFor(arg(0));
    if (op == "accepted")
        return Py_BuildValue("(KKKK)", r->revision, r->next, r->accepted, r->wait);
    if (op == "info") {
        return Py_BuildValue("{s:K,s:K,s:K,s:K,s:K,s:K,s:K,s:N,s:N}",
            "capacity", Index(r->capacity), "size", Index(r->size), "channels", Index(r->channels),
            "first_index", r->first(), "next_index", r->next, "revision", r->revision,
            "dropped_total", r->first(),
            "x_start", r->grid.enabled() ? PyFloat_FromDouble(r->grid.start) : Py_NewRef(Py_None),
            "x_step", r->grid.enabled() ? PyFloat_FromDouble(r->grid.step) : Py_NewRef(Py_None));
    }
    if (op == "read") {
        Index start = integer(arg(1), "start must be a nonnegative integer");
        Index count = arg(2) == Py_None ? r->size : integer(arg(2), "count must be a nonnegative integer");
        count = start >= r->size ? 0 : (std::min)(count, Index(r->size) - start);
        return copyValues(r->channels, size_t(count), [&](size_t c, size_t i) {
            return r->sample(c, size_t(start) + i);
        });
    }
    if (r->size) {
        if (r->revision == maxIndex) fail(PyExc_RuntimeError, "Revision overflow");
        r->size = r->next = r->bytes = 0;
        ++r->revision;
        r->accepted = nowNs();
        for (auto& entry : bindings) if (entry.second.ring == r) {
            entry.second.generation = ++nextBinding;
            transitionLine(entry.first, "cleared");
        }
    }
    Py_RETURN_NONE;
}

struct Getter {
    const Ring* ring;
    size_t channel;
    double reference;
    static ImPlotPoint point(int i, void* raw) {
        const auto& g = *static_cast<Getter*>(raw);
        return {g.ring->sample(0, i), g.channel ? g.ring->sample(g.channel, i) : g.reference};
    }
};
} // namespace

void stream_start() {
    ++contextGeneration;
    accepting = true;
}
void stream_stop() {
    // close the admission gate with the GIL held. Existing conversions may
    // finish, but no stale call can touch the mutex once it has been destroyed.
    accepting = false;
    Py_BEGIN_ALLOW_THREADS
    while (waiting.load()) std::this_thread::yield();
    Py_END_ALLOW_THREADS
}
void stream_reset() {
    exposed.clear();
    bindings.clear();
    buffers.clear();
    nextBinding = 0;
}
PyObject* stream(const char* operation, PyObject* args) {
    try { return dispatch(operation, args); }
    catch (Failure&) { return nullptr; }
    catch (const std::bad_alloc&) { return PyErr_NoMemory(); }
    catch (const std::length_error&) { return PyErr_NoMemory(); }
    catch (...) {
        PyErr_SetString(PyExc_RuntimeError, "Series operation failed");
        return nullptr;
    }
}

bool stream_bound(mvAppItem* item) {
    return bindings.find(item) != bindings.end();
}

bool stream_revision(mvAppItem* item, unsigned long long& revision) {
    auto it = bindings.find(item);
    if (it == bindings.end()) return false;
    revision = it->second.ring->revision;
    return true;
}

bool stream_validate(mvAppItem* item, PyObject* kwargs) {
    if (!kwargs) return true;
    auto get = [&](const char* key) { return PyDict_GetItemString(kwargs, key); };
    if (auto source = get("source")) {
        // Both common_constructor and configure_item hold the registry lock.
        auto id = GetIDFromPyObject(source);
        if (id) {
            auto src = GetItem(*GContext->itemRegistry, id);
            if (stream_bound(src) || buffers.count(src)) {
                PyErr_SetString(PyExc_ValueError, "Bound series and buffers cannot be used as source");
                return false;
            }
        }
    }
    if (!item) return true;
    if (auto binding = bindings.find(item); binding != bindings.end()) {
        auto ref = get("reference");
        if (get("x") || get("y") || get("y1") || get("y2") || get("source") ||
            get("default_value") || (ref && (ref != Py_None) != (binding->second.count == 2))) {
            PyErr_SetString(PyExc_ValueError, "Unbind the series before changing its data or channel count");
            return false;
        }
    }
    if (buffers.count(item) && (get("source") || get("default_value"))) {
        PyErr_SetString(PyExc_ValueError, "Use append_series_data to update a series buffer");
        return false;
    }
    return true;
}
bool stream_set(mvAppItem* item) {
    if (stream_bound(item) || buffers.count(item)) {
        PyErr_SetString(PyExc_ValueError, "Cannot replace data in a series buffer or bound series");
        return false;
    }
    return true;
}

PyObject* stream_value(mvAppItem* item) {
    if (auto it = bindings.find(item); it != bindings.end()) {
        const Binding& b = it->second;
        return copyValues(b.count, b.ring->size, [&](size_t c, size_t i) {
            return b.ring->sample(b.cols[c], i);
        });
    }
    if (auto it = exposed.find(item); it != exposed.end()) {
        const auto& data = values(item);
        // After detach a shade can switch between a constant reference and
        // two curves. Its old channel map no longer determines the public value.
        const auto width = item->type == mvAppItemType::mvShadeSeries
            ? seriesColumns(item) : it->second;
        const auto count = (std::min)(width, data.size());
        auto out = PyList_New(count);
        if (!out) return nullptr;
        for (size_t c = 0; c < count; ++c) {
            auto row = ToPyList(data[c]);
            if (!row) { Py_DECREF(out); return nullptr; }
            PyList_SET_ITEM(out, c, row);
        }
        return out;
    }
    return item->getPyValue();
}

void stream_deleted(mvAppItem* item) {
    exposed.erase(item);
    bindings.erase(item);
    auto it = buffers.find(item);
    if (it == buffers.end()) return;
    for (auto i = bindings.begin(); i != bindings.end();) {
        if (i->second.ring == it->second) {
            // Static storage has remained empty throughout the binding.
            transitionLine(i->first, "source_changed");
            i = bindings.erase(i);
        } else ++i;
    }
    buffers.erase(it);
}

// RenderItemRegistry holds GContext->mutex across the entire traversal. All
// consumers therefore read a single immutable revision, including both shade
// boundaries. No pointers to caller-owned storage survive an append.
bool stream_plot(mvAppItem& item) {
    if (bindings.empty()) return false;
    auto it = bindings.find(&item);
    if (it == bindings.end()) return false;
    Binding& b = it->second;
    const Ring& r = *b.ring;
    const char* label = item.info.internalLabel.c_str();
    int n = int(r.size);
    Getter first{&r, b.cols[1], 0};
    const auto& metrics = Lines::metrics;
    const auto geometry = metrics.geometryMs, upload = metrics.uploadMs;
    const auto bytes = metrics.uploadedBytes;
    auto* list = ImPlot::GetPlotDrawList();
    const auto vertices = list->VtxBuffer.Size, indices = list->IdxBuffer.Size;
    auto start = nowNs();
    switch (item.type) {
    case mvAppItemType::mvLineSeries: {
        const auto& c = static_cast<mvLineSeries&>(item).configData;
        if (c.line.style) {
            auto trace = b.trace();
            Lines::plot(label, c, &trace);
        } else ImPlot::PlotLineG(label, Getter::point, &first, n, c.flags);
        break;
    }
    case mvAppItemType::mvBarSeries: {
        const auto& c = static_cast<mvBarSeries&>(item).configData;
        ImPlot::PlotBarsG(label, Getter::point, &first, n, c.weight, c.flags);
        break;
    }
    case mvAppItemType::mvShadeSeries: {
        const auto& c = static_cast<mvShadeSeries&>(item).configData;
        Getter second{&r, b.count == 3 ? b.cols[2] : 0, c.reference};
        ImPlot::PlotShadedG(label, Getter::point, &first, Getter::point, &second, n, c.flags);
        break;
    }
    case mvAppItemType::mvDigitalSeries:
        ImPlot::PlotDigitalG(label, Getter::point, &first, n, static_cast<mvDigitalSeries&>(item).configData.flags);
        break;
    case mvAppItemType::mvScatterSeries:
        ImPlot::PlotScatterG(label, Getter::point, &first, n, static_cast<mvScatterSeries&>(item).configData.flags);
        break;
    case mvAppItemType::mvStairSeries:
        ImPlot::PlotStairsG(label, Getter::point, &first, n, static_cast<mvStairSeries&>(item).configData.flags);
        break;
    default: return false;
    }
    b.drawn = nowNs();
    auto& group = *GImPlot->CurrentItems;
    auto* entry = group.GetItem(ImGui::GetIDWithSeed(label, nullptr, group.ID));
    if (!entry || !entry->SeenThisFrame || !entry->Show) return true;
    b.elapsed = b.drawn - start;
    b.geometryMs = metrics.geometryMs - geometry;
    b.uploadMs = metrics.uploadMs - upload;
    b.uploaded = metrics.uploadedBytes - bytes;
    b.vertices = (list->VtxBuffer.Size - vertices) * sizeof(ImDrawVert)
               + (list->IdxBuffer.Size - indices) * sizeof(ImDrawIdx);
    b.frame = GContext->frame;
    b.revision = r.revision;
    b.first = r.first();
    b.next = r.next;
    b.accepted = r.accepted;
    b.wait = r.wait;
    b.bytes = r.bytes;
    return true;
}
} // namespace plots
