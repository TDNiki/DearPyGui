#pragma once
#include "dnd.h"
#include "filter.h"
#include "mvAppItem.h"
#include "mvItemRegistry.h"
#include "mvViewport.h"
#include <imgui_internal.h>
#include <array>
#include <atomic>
#include <chrono>

namespace dnd {
using Id = unsigned long long;
enum Phase : unsigned { Drop, Enter, Over, Leave };
constexpr const char* names[] = {"drop", "drag_enter", "drag_over", "drag_leave"};
struct Binding {
    Id serial=0;
    mvPyObject callbacks[4] = {nullptr, nullptr, nullptr, nullptr};
    mvPyObject user=nullptr;
    std::shared_ptr<Filter> filter;
    bool highlight=true;
    int lastOver=-1;
};
struct Region {
    ImGuiWindow* window=nullptr;
    ImRect bounds{}, clip{};
    Id id=0, serial=0;
    bool container=false;
};
struct Hit {
    Id id=0, serial=0;
    ImRect clip{};
    ImVec2 origin{};
};
struct Event {
    Id number=0, session=0, sequence=0, epoch=0;
    Hit hit;
    Phase phase=Drop;
    int frame=0, keys=0;
    ImVec2 point{};
    const char* reason=nullptr;
    Packet packet;
    bool issued=false;
    std::chrono::steady_clock::time_point created;
};
struct Session {
    bool active=false, allowed=false;
    Id id=0, sequence=0, over=0;
    int keys=0;
    ImVec2 point{};
    Hit hit;
    std::shared_ptr<Event> terminal;
};
struct Stats {
    Id storageGrowths=0, registrations=0, revocations=0, searches=0, checks=0, highlights=0,
       queries=0, reads=0, releases=0, attrs=0, accepted=0, cancelled=0, delivered=0,
       refused=0, callbacks=0, errors=0, oleStarts=0, oleEnds=0;
    double provider=0, attributes=0, filter=0, total=0, latency=0, callback=0, enqueue=0;
};
// All mutable state below belongs to the single DPG context. Read or change it
// under GContext->mutex. Only immutable filters may cross external COM calls.
struct State {
    Slot viewport;
    size_t count=0, units=0;
    Id epoch=0;
    int frame=0;
    bool valid=false, collecting=false, closing=false, dirty=false, registered=false;
    const char* mode="disabled";
    const char* stage=nullptr;
    const char* error=nullptr;
    long code=0;
    std::vector<Region> regions;
    std::vector<std::shared_ptr<Event>> pending;
    Session drag;
    Stats stats;
};
extern State state;
extern std::atomic_bool waiting, syncRequested, readyToDispatch, manualDrop;
Id unique() noexcept;
void wake() noexcept;
void fail(const char*,long,const char*) noexcept;
Binding* current(const Hit&) noexcept;
void cancel(Id serial=0) noexcept;
void finish(const char*) noexcept;
bool move(ImVec2 point,int keys,bool allowed,bool refresh=false,bool outside=false);
void enter(ImVec2 point,int keys,bool allowed);
bool accept(Packet&&);
inline double elapsed(std::chrono::steady_clock::time_point start) {
    return std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
}
}
