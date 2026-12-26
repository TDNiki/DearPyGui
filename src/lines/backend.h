#pragma once
#include "style.h"
#include "hooks.h"

namespace Lines {
struct Metrics {
    unsigned long long uploads=0, draws=0, evictions=0, disjoint=0, gpuSamples=0;
    double cpuMs=0, gpuMs=0;
};
extern Metrics metrics;
struct Buffer;
using Handle=std::shared_ptr<Buffer>;
#ifdef _WIN32
namespace DX {
const char* prepare(float& dpi);
bool upload(Handle&, const Segment*, size_t);
void enqueue(ImDrawList&, Handle, const Style&, float width, float dpi, ImU32 color);
void finish();
void reset();
}
#endif
}
