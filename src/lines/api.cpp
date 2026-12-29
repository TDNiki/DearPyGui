#include "mvPyUtils.h"
#include "mvPlotting.h"
#include "mvContext.h"
#include <cstring>

namespace Lines {
static const char* kinds[]={"solid","dashed","dotted","dash_dot","dash_dot_dot"};
static bool error(PyObject* type,const char* text) {
    PyErr_SetString(type,text);
    return false;
}
static bool number(PyObject* obj,double& out,const char* key) {
    if(PyBool_Check(obj) || (!PyFloat_Check(obj) && !PyLong_Check(obj))) {
        PyErr_Format(PyExc_TypeError,"line_style.%s must be a number, excluding bool",key);
        return false;
    }
    out=PyFloat_AsDouble(obj);
    if(PyErr_Occurred() || !std::isfinite(out)) {
        PyErr_Clear();
        PyErr_Format(PyExc_ValueError,"line_style.%s must be finite",key);
        return false;
    }
    return true;
}
static bool parse(PyObject* dict,Style& s) {
    if(!PyDict_Check(dict)) return error(PyExc_TypeError,"line_style must be dict or None");
    const char* fields[]={"kind","width","phase","cap","antialias","protect_peaks"};
    Py_ssize_t pos=0;
    PyObject *key,*value;
    while(PyDict_Next(dict,&pos,&key,&value)) {
        bool ok=false;
        for(auto f:fields) if(PyUnicode_Check(key) && PyUnicode_CompareWithASCIIString(key,f)==0) ok=true;
        if(!ok) {PyErr_Format(PyExc_ValueError,"line_style: unexpected key %R",key);return false;}
    }
    PyObject* v[6];
    for(int i=0;i<6;++i) {
        v[i]=PyDict_GetItemString(dict,fields[i]);
        if(!v[i]) {PyErr_Format(PyExc_ValueError,"line_style.%s is required",fields[i]);return false;}
    }
    if(!PyUnicode_Check(v[0])) return error(PyExc_TypeError,"line_style.kind must be str");
    for(;s.kind<5;++s.kind) if(PyUnicode_CompareWithASCIIString(v[0],kinds[s.kind])==0) break;
    if(s.kind==5) return error(PyExc_ValueError,"line_style.kind must be solid, dashed, dotted, dash_dot or dash_dot_dot");
    if(v[1]!=Py_None) {
        if(!number(v[1],s.width,"width")) return false;
        if(s.width<1 || s.width>12 || std::floor(2*s.width)!=2*s.width)
            return error(PyExc_ValueError,"line_style.width must be 1..12 in steps of 0.5");
    }
    if(!number(v[2],s.phase,"phase")) return false;
    const int periods[]={1,12,6,18,22};
    s.phase=s.kind ? std::fmod(s.phase,periods[s.kind]) : 0;
    if(s.phase<0) s.phase+=periods[s.kind];
    if(s.phase>=periods[s.kind] || s.phase==0) s.phase=0;
    if(!PyUnicode_Check(v[3])) return error(PyExc_TypeError,"line_style.cap must be str");
    s.round=PyUnicode_CompareWithASCIIString(v[3],"round")==0;
    if(!s.round && PyUnicode_CompareWithASCIIString(v[3],"butt")!=0)
        return error(PyExc_ValueError,"line_style.cap must be butt or round");
    if(v[4]!=Py_None) {
        if(!PyBool_Check(v[4])) return error(PyExc_TypeError,"line_style.antialias must be bool or None");
        s.aa=v[4]==Py_True;
    }
    if(!PyBool_Check(v[5])) return error(PyExc_TypeError,"line_style.protect_peaks must be bool");
    s.peaks=v[5]==Py_True;
    return true;
}

// Called before alias registration and before common DPG setters mutate an item.
bool prepare(mvLineSeriesConfig& c,PyObject* args,PyObject* kwargs) {
    auto get=[&](const char* k){return kwargs?PyDict_GetItemString(kwargs,k):nullptr;};
    auto next=c.line.style;
    std::shared_ptr<void> sourceItem;
    std::shared_ptr<Data> sourceValue;
    bool perRun=c.line.perRun;
    if(auto mode=get("phase_mode")) {
        if(!PyUnicode_Check(mode)) return error(PyExc_TypeError,"phase_mode must be str");
        perRun=PyUnicode_CompareWithASCIIString(mode,"per_run")==0;
        if(!perRun && PyUnicode_CompareWithASCIIString(mode,"legacy")!=0)
            return error(PyExc_ValueError,"phase_mode must be legacy or per_run");
    }
    if(auto obj=get("line_style")) {
        next.reset();
        if(obj!=Py_None && !parse(obj,next.emplace())) return false;
    }
    if(next) {
        const struct {const char* name; int mask;} flags[]={
            {"segments",ImPlotLineFlags_Segments},{"loop",ImPlotLineFlags_Loop},
            {"skip_nan",ImPlotLineFlags_SkipNaN},{"shaded",ImPlotLineFlags_Shaded}};
        for(auto f:flags) {
            auto obj=get(f.name);
            if(obj?PyObject_IsTrue(obj):(c.flags&f.mask)) {
                if(!PyErr_Occurred()) PyErr_Format(PyExc_ValueError,"line_style requires %s=False",f.name);
                return false;
            }
        }
        auto data=c.value;
        if(auto src=get("source")) {
            mvUUID id=GetIDFromPyObject(src);
            if(id) {
                auto source=GetItem(*GContext->itemRegistry,id);
                if(!source || DearPyGui::GetEntityValueType(source->type)!=DearPyGui::GetEntityValueType(mvAppItemType::mvLineSeries))
                    return error(PyExc_ValueError,"line_style.source must be a compatible series");
                data=*static_cast<std::shared_ptr<Data>*>(source->getValue());
                sourceItem=source->weak_from_this().lock();
                sourceValue=data;
                args=nullptr;
            }
        }
        std::optional<std::vector<double>> staged[2];
        size_t sizes[2]={};
        for(int i=0;i<2;++i) {
            auto a=get(i?"y":"x");
            if(!a && args && PyTuple_Size(args)>i) a=PyTuple_GetItem(args,i);
            if(a) {
                if(!PyList_Check(a) && !PyTuple_Check(a) && !PyObject_CheckBuffer(a))
                    return error(PyExc_TypeError,"line_style: x and y must be arrays");
                staged[i]=ToDoubleVect(a);
                if(PyErr_Occurred()) return false;
                sizes[i]=staged[i]->size();
                if(PyObject_CheckBuffer(a) && PyObject_Length(a)!=Py_ssize_t(sizes[i]))
                    return error(PyExc_ValueError,"line_style: x and y must be one-dimensional");
            } else if(data->size()>i) sizes[i]=(*data)[i].size();
            else return error(PyExc_ValueError,"line_style: x and y are required");
        }
        if(sizes[0]!=sizes[1]) return error(PyExc_ValueError,"line_style: x and y must have equal lengths");
        if(data->size()<2) data->resize(2);
        for(int i=0;i<2;++i) if(staged[i]) (*data)[i]=std::move(*staged[i]);
    }
    if(sourceItem) {
        if(!args && perRun && c.line.selectedSource.lock()!=sourceItem)
            transition(c.line,"source_changed");
        c.line.selectedSource=sourceItem;
        // The upstream setter skips a repeated numeric tag. Its owner may
        // have been deleted and recreated with that tag since the last call.
        if(perRun) c.value=sourceValue;
    }
    if(!args && c.line.perRun!=perRun) transition(c.line,"phase_mode_changed");
    if(!args && perRun && (next?next->kind:0)!=(c.line.style?c.line.style->kind:0))
        transition(c.line,"pattern_changed");
    if(!next) {c.line.cache.reset();c.line.reason="unsupported_backend";}
    c.line.perRun=perRun;
    c.line.style=next;
    c.line.native=!next || (next->kind==0 && !next->width && next->aa<0 && !next->round);
    if(args || get("x") || get("y") || get("source")) ++c.line.revision;
    return true;
}
// A pair of plain Python float arrays is the common set_value hot path.
// Only borrow pointers while holding the GIL, without invoking user code.
// Fall back for custom numerics, extra channels and buffer exporters.
static bool copyFloatPair(PyObject* obj,Data& data) {
#ifndef Py_GIL_DISABLED
    auto sequence=[](PyObject* value) {
        return PyList_CheckExact(value) || PyTuple_CheckExact(value);
    };
    if(!sequence(obj) || PySequence_Fast_GET_SIZE(obj)!=2) return false;
    data.resize(2);
    for(int k=0;k<2;++k) {
        auto row=PySequence_Fast_GET_ITEM(obj,k);
        if(!sequence(row)) return false;
        const Py_ssize_t n=PySequence_Fast_GET_SIZE(row);
        auto values=PySequence_Fast_ITEMS(row);
        data[k].reserve(n);
        for(Py_ssize_t i=0;i<n;++i) {
            if(!PyFloat_CheckExact(values[i])) return false;
            data[k].push_back(PyFloat_AS_DOUBLE(values[i]));
        }
    }
    return true;
#else
    return false;
#endif
}
void setValue(mvLineSeriesConfig& c,PyObject* obj) {
    if(!c.line.style) {
        *c.value=ToVectVectDouble(obj);
        ++c.line.revision;
        return;
    }
    Data data;
    try {
        if(!copyFloatPair(obj,data)) data=ToVectVectDouble(obj);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return;
    }
    if(PyErr_Occurred()) return;
    if(c.line.style && (data.size()<2 || data[0].size()!=data[1].size())) {
        error(PyExc_ValueError,"line_style: x and y must have equal lengths");
        return;
    }
    if(!PyErr_Occurred()) {
        if(c.line.perRun && data[0].empty()) transition(c.line,"cleared");
        *c.value=std::move(data);++c.line.revision;
    }
}
void describe(const State& state, PyObject* out) {
    PyDict_SetItemString(out,"phase_mode",mvPyObject(PyUnicode_FromString(state.perRun?"per_run":"legacy")));
    if(!state.style) {PyDict_SetItemString(out,"line_style",Py_None);return;}
    auto& s=*state.style;
    PyObject* obj=Py_BuildValue("{s:s,s:N,s:d,s:s,s:O,s:O}",
        "kind",kinds[s.kind],"width",s.width?PyFloat_FromDouble(s.width):GetPyNone(),
        "phase",s.phase,"cap",s.round?"round":"butt","antialias",s.aa<0?Py_None:(s.aa?Py_True:Py_False),
        "protect_peaks",s.peaks?Py_True:Py_False);
    if(obj) {PyDict_SetItemString(out,"line_style",obj);Py_DECREF(obj);}
}
}
