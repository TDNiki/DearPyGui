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
    mutable bool native=true;
    mutable std::shared_ptr<Cache> cache;
    mutable const char* reason="unsupported_backend";
    unsigned long long revision=0;
};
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
