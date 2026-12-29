#pragma once
#include "style.h"
#include "hooks.h"

namespace Lines {
struct Metrics {
    unsigned long long uploads=0, draws=0, evictions=0, disjoint=0, gpuSamples=0;
    unsigned long long creates=0, discards=0, uploadedBytes=0;
    unsigned long long fullBuilds=0, localBuilds=0, rebuiltEdges=0;
    double cpuMs=0, gpuMs=0;
    double geometryMs=0, uploadMs=0;
};
extern Metrics metrics;
struct Buffer;
using Handle=std::shared_ptr<Buffer>;
#ifdef _WIN32
namespace DX {
float windowDpi();
const char* prepare(float& dpi);
bool upload(Handle&, const Segment*, size_t, size_t capacity);
void enqueue(ImDrawList&, Handle, const Style&, float width, float dpi, ImU32 color);
void finish();
void reset();
}
#endif
}
