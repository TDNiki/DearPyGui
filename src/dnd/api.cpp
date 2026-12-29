#include "mvPyUtils.h"
#pragma hdrstop
#include "state.h"
#include <cstring>

namespace dnd {
State state;
std::atomic_bool waiting{false}, syncRequested{false}, readyToDispatch{false}, manualDrop{false};
Id unique() noexcept { static Id next=0; return ++next; }
using Type = mvAppItemType;
#ifdef _WIN32
constexpr bool available = true;
#else
constexpr bool available = false;
void wake() noexcept {}
bool canDestroy() noexcept { return true; }
void shutdown() noexcept {}
#endif
bool supported(Type t) {
    return t==Type::mvButton || t==Type::mvWindowAppItem || t==Type::mvChildWindow ||
           t==Type::mvInputText || t==Type::mvImage || t==Type::mvPlot;
}
static constexpr const char* keys[] = {
    "file_drop_callback", "file_drag_enter_callback", "file_drag_over_callback",
    "file_drag_leave_callback", "file_drop_user_data", "accepted_extensions",
    "accept_directories", "file_drop_multiple", "file_drop_highlight"
};
static constexpr const char* shortKeys[] = {
    "callback", "drag_enter_callback", "drag_over_callback", "drag_leave_callback",
    "user_data","accepted_extensions","accept_directories","multiple","highlight"
};
bool hasFields(PyObject* kw) noexcept {
    if (kw) for (auto k:keys) if (PyDict_GetItemString(kw,k)) return true;
    return false;
}
void arguments(std::vector<mvPythonDataElement>& args) {
    const char* help[] = {
        "Receive a batch of external file paths from Windows.",
        "Receive external drag entry.", "Receive coalesced external drag motion.",
        "Receive external drag exit, cancellation or rejection.", "Data for file drag callbacks.",
        "Allowed file suffixes, including the leading dot. None accepts all files.",
        "Accept directories as paths.", "Allow more than one object in a batch.",
        "Draw the active external drop target outline."
    };
    using D=mvPyDataType;
    for (int i=0;i<9;++i)
        args.push_back({i<4 ? D::Callable : i<6 ? D::Object : D::Bool, keys[i],
                        mvArgType::KEYWORD_ARG, i<6 ? "None" : i==6 ? "False" : "True", help[i]});
}
void fail(const char* stage,long code,const char* text) noexcept {
    state.stage=stage; state.code=code; state.error=text;
    ++state.stats.errors;
}
static bool error(PyObject* type,const char* message) {
    PyErr_SetString(type,message);
    return false;
}
static bool parse(Type type,const Slot& previous,PyObject* dict,Change& change) {
    if (!dict || PyDict_Size(dict)==0) return true;
    PyObject* values[9]{};
    bool any=false,defaults=true;
    for (int i=0;i<9;++i) {
        auto* v=values[i]=PyDict_GetItemString(dict,keys[i]);
        if (!v) continue;
        any=true;
        if (v!=(i<6 ? Py_None : i==6 ? Py_False : Py_True)) defaults=false;
        if (i<4 && v!=Py_None && !PyCallable_Check(v))
            return error(PyExc_TypeError,"File drag callbacks must be callable or None");
        if (i>=6 && !PyBool_Check(v)) return error(PyExc_TypeError,"File drop switches require bool");
    }
    if (!any) return true;
    if (!supported(type)) return error(PyExc_ValueError,"This item cannot receive external files");
    if (!previous && defaults) return true;
    if (values[5] && values[5]!=Py_None && !PyList_Check(values[5]) && !PyTuple_Check(values[5]))
        return error(PyExc_TypeError,"accepted_extensions requires a list, tuple or None");
    if (values[0]==Py_None) {
        if (!defaults) return error(PyExc_ValueError,"Removing a file drop callback resets its options");
        change.update=true;
        return true;
    }
    if (!previous && !values[0]) return error(PyExc_ValueError,"A file drop callback is required");
    if (!available) return error(PyExc_NotImplementedError,"External file drop requires Windows");
    if (state.closing) return error(PyExc_RuntimeError,"File drop context is closing");
    auto next=std::make_shared<Binding>();
    next->serial=unique();
    for (unsigned i=0;i<4;i++) {
        PyObject* v=values[i] ? values[i] : previous ? (PyObject*)previous->callbacks[i] : nullptr;
        next->callbacks[i]=mvPyObject(v==Py_None ? nullptr : v,true);
    }
    next->user=mvPyObject(values[4] ? values[4] : previous ? (PyObject*)previous->user : Py_None,true);
    next->highlight=values[8] ? values[8]==Py_True : !previous || previous->highlight;
    auto& f=*(next->filter=std::make_shared<Filter>());
    f.directories=values[6] ? values[6]==Py_True : previous && previous->filter->directories;
    f.multiple=values[7] ? values[7]==Py_True : !previous || previous->filter->multiple;
    auto* extensions=values[5];
    if (!extensions && previous) {
        f.all=previous->filter->all;
        f.suffixes=previous->filter->suffixes;
    } else if (extensions && extensions!=Py_None) {
        if (!PyList_Check(extensions) && !PyTuple_Check(extensions))
            return error(PyExc_TypeError,"accepted_extensions requires a list, tuple or None");
        f.all=false;
        const auto n=PyList_Check(extensions) ? PyList_GET_SIZE(extensions) : PyTuple_GET_SIZE(extensions);
        for (Py_ssize_t i=0;i<n;++i) {
            PyObject* s=PyList_Check(extensions) ? PyList_GET_ITEM(extensions,i) : PyTuple_GET_ITEM(extensions,i);
            if (!PyUnicode_Check(s)) return error(PyExc_TypeError,"Expected a string suffix");
            Py_ssize_t size=0;
            std::unique_ptr<wchar_t,decltype(&PyMem_Free)> buf(PyUnicode_AsWideCharString(s,&size),PyMem_Free);
            if (!buf) return false;
            if (!size || Py_UNICODE_ISSPACE(buf.get()[size-1]) || !f.add({buf.get(),size_t(size)}))
                return error(PyExc_ValueError,"Invalid file extension");
        }
    }
    if (!f.all && f.suffixes.empty() && !f.directories)
        return error(PyExc_ValueError,"An empty extension list requires accept_directories=True");
    // Reserve all event slots before publishing a subscription. COM can now
    // commit a previously allocated terminal event without growing the queue.
    if (state.pending.capacity()<MaxEvents) ++state.stats.storageGrowths;
    state.pending.reserve(MaxEvents);
    change.next=std::move(next);
    change.update=true;
    return true;
}
bool prepare(Type t,const Slot& old,PyObject* kw,Change& c) noexcept {
    try { return parse(t,old,kw,c); }
    catch (const std::bad_alloc&) { PyErr_NoMemory(); return false; }
    catch (...) { return error(PyExc_RuntimeError,"File drop setup failed"); }
}
void commit(Slot& slot,Change& change) noexcept {
    if (!change.update) return;
    Slot old=std::move(slot);
    if (old) { cancel(old->serial); if (state.count) --state.count; }
    slot=std::move(change.next);
    if (slot) ++state.count;
    if (!old && !slot) return;
    state.valid=false;
    if (!state.closing) {
        state.dirty=true;
        syncRequested=true;
        if (!state.registered) state.mode=state.count ? "pending" : "disabled";
        if (!state.count) state.drag={};
        wake();
    }
}
void deleted(Slot& slot) noexcept {
    Change remove{true,{}};
    commit(slot,remove);
}
static bool describeSlot(const Slot& slot, PyObject* dict, bool shortForm) {
    auto names=shortForm ? shortKeys : keys;
    auto set=[&](int i,PyObject* value){return PyDict_SetItemString(dict,names[i],value ? value : Py_None)==0;};
    for (int i=0;i<4;i++) if (!set(i,slot ? (PyObject*)slot->callbacks[i] : nullptr)) return false;
    if (!set(4,slot ? (PyObject*)slot->user : nullptr)) return false;
    if (slot && !slot->filter->all) {
        auto& suffixes=slot->filter->suffixes;
        mvPyObject list(PyList_New(suffixes.size()));
        if (!list.isOk()) return false;
        Py_ssize_t i=0;
        for (auto& s : suffixes) {
            auto* value=PyUnicode_FromWideChar(s.data(),s.size());
            if (!value) return false;
            PyList_SET_ITEM((PyObject*)list,i++,value);
        }
        if (!set(5,list)) return false;
    } else if (!set(5,Py_None)) return false;
    return set(6,slot && slot->filter->directories ? Py_True : Py_False) &&
           set(7,!slot || slot->filter->multiple ? Py_True : Py_False) &&
           set(8,!slot || slot->highlight ? Py_True : Py_False);
}
bool describe(mvAppItem& item,PyObject* d) noexcept {
    return !supported(item.type) || describeSlot(item.config.fileDrop,d,false);
}
PyObject* version(PyObject*,PyObject*) { return PyLong_FromLong(0); }
PyObject* status(PyObject*,PyObject*) {
    if (!GContext) return PyErr_Format(PyExc_RuntimeError,"Create a context first");
    mvPySafeLockGuard lock(GContext->mutex);
    if (state.closing) return PyErr_Format(PyExc_RuntimeError,"File drop context is closing");
    mvPyObject last(state.stage ? Py_BuildValue("{ss,sl,ss}","stage",state.stage,"code",state.code,"message",state.error) : GetPyNone());
    if (!last.isOk()) return nullptr;
    return Py_BuildValue("{sO,sz,ss,sK,sO,sO}","supported",available?Py_True:Py_False,
        "backend",available?"win32_ole":nullptr,"state",available?state.mode:"unsupported",
        "target_count",Id(state.count),"active",state.drag.active?Py_True:Py_False,"last_error",(PyObject*)last);
}
static PyObject* metrics() {
    auto& m=state.stats;
    return Py_BuildValue("{sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sK,sd,sd,sd,sd,sd,sd,sd}",
        "storage_growths",m.storageGrowths,"registrations",m.registrations,"revocations",m.revocations,"searches",m.searches,
        "checks",m.checks,"highlights",m.highlights,"queries",m.queries,"reads",m.reads,
        "releases",m.releases,"attributes",m.attrs,"accepted",m.accepted,"cancelled",m.cancelled,
        "delivered",m.delivered,"queue_full",m.refused,"callbacks",m.callbacks,"errors",m.errors,
        "ole_starts",m.oleStarts,"ole_ends",m.oleEnds,"pending",Id(state.pending.size()),
        "bytes",Id(state.units*2),"provider_ms",m.provider,"attributes_ms",m.attributes,
        "filter_ms",m.filter,"drop_ms",m.total,"latency_ms",m.latency,"callback_ms",m.callback,"enqueue_ms",m.enqueue);
}
static PyObject* operation(PyObject* args) {
    const char* op;
    PyObject *a=nullptr,*b=nullptr;
    if (!PyArg_ParseTuple(args,"s|OO",&op,&a,&b)) return nullptr;
    bool resolve=!std::strcmp(op,"resolve");
    if (!GContext) {
        if (resolve) Py_RETURN_NONE;
        return PyErr_Format(PyExc_RuntimeError,"Create a context first");
    }
    mvPySafeLockGuard lock(GContext->mutex);
    if (resolve) {
        if (!a || !PyTuple_Check(a)) return PyErr_Format(PyExc_TypeError,"Expected a ticket");
        Id id,serial,epoch; unsigned phase;
        if (!PyArg_ParseTuple(a,"KKKI",&id,&serial,&epoch,&phase)) return nullptr;
        auto* target=current(Hit{id,serial});
        if (epoch!=state.epoch || !target || phase>=4 || state.closing) Py_RETURN_NONE;
        auto* cb=(PyObject*)target->callbacks[phase];
        if (!cb) Py_RETURN_NONE;
        ++state.stats.callbacks;
        Py_INCREF(cb);
        return cb;
    }
    if (state.closing) return PyErr_Format(PyExc_RuntimeError,"File drop context is closing");
    if (!std::strcmp(op,"metrics")) return metrics();
    const bool item=!std::strcmp(op,"item") || !std::strcmp(op,"item_get");
    if (!item && std::strcmp(op,"viewport") && std::strcmp(op,"viewport_get"))
        return PyErr_Format(PyExc_ValueError,"Invalid file drop operation");
    Slot* slot=&state.viewport;
    if (item) {
        if (!a || (!PyUnicode_Check(a) && (!PyLong_Check(a) || PyBool_Check(a))))
            return PyErr_Format(PyExc_TypeError,"Expected a tag or UUID");
        auto& reg=*GContext->itemRegistry;
        Id id=PyUnicode_Check(a) ? GetIdFromAlias(reg,ToString(a)) : PyLong_AsUnsignedLongLong(a);
        if (PyErr_Occurred()) { PyErr_Clear(); return PyErr_Format(PyExc_KeyError,"Invalid file drop target"); }
        auto* widget=id ? GetItem(reg,id) : nullptr;
        if (!widget) return PyErr_Format(PyExc_KeyError,"Unknown file drop target");
        if (!supported(widget->type)) return PyErr_Format(PyExc_ValueError,"Unsupported file drop target");
        slot=&widget->config.fileDrop;
    } else if (!GContext->viewport) return PyErr_Format(PyExc_RuntimeError,"Create a viewport first");
    if (std::strstr(op,"_get")) {
        auto* d=PyDict_New();
        if (d && !describeSlot(*slot,d,true)) { Py_DECREF(d); return nullptr; }
        return d;
    }
    auto* options=item ? b : a;
    if (!options || !PyDict_Check(options)) return PyErr_Format(PyExc_TypeError,"Expected file drop options");
    Change change;
    if (!prepare(Type::mvButton,{},options,change)) return nullptr;
    change.update=true;
    commit(*slot,change);
    Py_RETURN_NONE;
}
PyObject* command(PyObject*,PyObject* args) {
    try { return operation(args); }
    catch (const std::bad_alloc&) { return PyErr_NoMemory(); }
    catch (...) { return PyErr_Format(PyExc_RuntimeError,"File drop command failed"); }
}
void reset() noexcept {
    waiting=false; syncRequested=false; readyToDispatch=false; manualDrop=false;
    state.viewport.reset();
    state=State{};
}
}
