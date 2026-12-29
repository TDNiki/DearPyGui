#pragma once
#include "geometry.h"
#include <memory>
#include <optional>

struct mvLineSeriesConfig;
namespace Lines {
struct Style {
    int kind=0;
    double width=0, phase=0;
    bool round=false;
    int aa=-1;
    bool peaks=false;
};
struct Cache;
struct State {
    std::optional<Style> style;
    bool perRun=false;
    mutable bool hasHistory=false;
    std::weak_ptr<void> selectedSource;
    mutable const char* pending=nullptr;
    enum class Bridge { None, Bind, Unbind };
    mutable Bridge bridge=Bridge::None;
    unsigned long long detachedFirst=0, detachedRevision=0;
    size_t detachedCount=0;
    mutable bool native=true;
    mutable std::shared_ptr<Cache> cache;
    mutable const char* reason="unsupported_backend";
    unsigned long long revision=0;
};
// Stored with the plot event snapshot, separate from mutable item settings.
struct LineFrame {
    std::shared_ptr<const Cache> cache;
    unsigned long long revision=0;
    bool ring=false, perRun=false, native=true, reused=false;
    const char* reason="";
    double phase=0, period=1;
};
void transition(State&,const char* event,const Trace* trace=nullptr);
float frameDpi();
void capture(LineFrame&,const State&);
PyObject* capabilities(PyObject*,PyObject*);
PyObject* status(PyObject* tag,bool detailed);
bool prepare(mvLineSeriesConfig&, PyObject* args, PyObject* kwargs);
void describe(const State&, PyObject*);
void setValue(mvLineSeriesConfig&,PyObject*);
void plot(const char*,const mvLineSeriesConfig&,Trace* trace=nullptr);
void reset();
void retry();
void finish();
void lost();
bool deviceLost();
void occluded();
void enterMove();
void timerFrame();
void frameStart();
void frameReady();
void frameDrawn();
void beforePresent();
void afterPresent();
PyObject* stats();
}
