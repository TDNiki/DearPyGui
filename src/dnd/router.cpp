#include "mvPyUtils.h"
#pragma hdrstop
#include "state.h"

namespace dnd {
Binding* current(const Hit& hit) noexcept {
    if (!hit.serial || !GContext || !GContext->itemRegistry) return nullptr;
    auto* widget=hit.id ? GetItem(*GContext->itemRegistry,hit.id) : nullptr;
    auto* b=hit.id ? (widget ? widget->config.fileDrop.get() : nullptr) : state.viewport.get();
    return b && b->serial==hit.serial ? b : nullptr;
}
void beginFrame() noexcept {
    if (!state.count) return;
    state.regions.clear();
    state.collecting=true;
}
void capture(mvAppItem& item,bool container) noexcept {
    // Capture in the regular draw walk. Explicitly positioned, unregistered
    // siblings can obscure earlier controls. Never scan the DPG tree in OLE.
    if (!state.collecting || state.count==size_t(bool(state.viewport))) return;
    if (!item.config.fileDrop && !item.info.dirtyPos && !container) return;
    auto* window=ImGui::GetCurrentWindowRead();
    if (!window || window->SkipItems || window->Hidden || !item.config.show) return;
    if (!container && (!item.state.visible || item.type==mvAppItemType::mvWindowAppItem ||
                       item.type==mvAppItemType::mvChildWindow)) return;
    ImRect bounds=container ? window->InnerRect : ImRect(ImGui::GetItemRectMin(),ImGui::GetItemRectMax());
    ImRect clip=bounds;
    clip.ClipWith(container ? window->OuterRectClipped : window->ClipRect);
    if (clip.GetWidth()<=0 || clip.GetHeight()<=0) return;
    auto& slot=item.config.fileDrop;
    try {
        if (state.regions.size()==state.regions.capacity()) ++state.stats.storageGrowths;
        state.regions.push_back({window,bounds,clip,item.uuid,
                                 slot && item.config.enabled ? slot->serial : 0,container});
    } catch (...) {
        state.collecting=false;
        fail("geometry",0,"Cannot record drop geometry");
    }
}
static Hit select(ImVec2 point) noexcept {
    ++state.stats.searches;
    if (!state.valid || !state.count || !GImGui || state.closing) return {};
    auto view=ImRect(ImVec2(0,0),ImGui::GetIO().DisplaySize);
    if (!view.Contains(point)) return {};
    auto* modal=ImGui::GetTopMostPopupModal();
    ImGuiWindow* top=nullptr;
    auto& windows=GImGui->Windows;
    for (int i=windows.Size-1;i>=0;--i) {
        auto* w=windows[i];
        if (!w || !w->Active || w->Hidden || w->IsFallbackWindow ||
            (w->Flags & ImGuiWindowFlags_NoMouseInputs) || !w->OuterRectClipped.Contains(point)) continue;
        top=w;
        break;
    }
    if (modal && (!top || !ImGui::IsWindowWithinBeginStackOf(top,modal))) return {};
    if (top) {
        // Child windows mask their siblings. Only their own enclosing
        // containers can participate when the child has no subscription.
        bool containerOnly=false;
        for (auto* w=top; w; ) {
            if (!w->InnerRect.Contains(point)) break;
            bool child=false;
            for (auto it=state.regions.rbegin();it!=state.regions.rend();++it) {
                ++state.stats.checks;
                if (it->window!=w) continue;
                if (it->container) child=true;
                if ((containerOnly && !it->container) || !it->clip.Contains(point)) continue;
                if (!it->serial) { containerOnly=true; continue; }
                Hit hit{it->id,it->serial,it->clip,it->bounds.Min};
                auto* item=GetItem(*GContext->itemRegistry,it->id);
                if (!item || !current(hit)) return {};
                for (auto* p=item; p; p=p->info.parentPtr)
                    if (!p->config.show || !p->config.enabled) return {};
                return hit;
            }
            if (!(w->Flags & ImGuiWindowFlags_ChildWindow) || (w->Flags & ImGuiWindowFlags_Popup)) break;
            containerOnly=containerOnly || child;
            w=w->ParentWindow;
        }
    }
    if (modal || !state.viewport) return {};
    return {0,state.viewport->serial,view,view.Min};
}

static void stamp(Event& e,Phase phase,const char* reason=nullptr) noexcept {
    auto& d=state.drag;
    e.number=unique();
    e.session=d.id;
    e.sequence=++d.sequence;
    e.epoch=state.epoch;
    e.hit=d.hit;
    e.phase=phase;
    e.frame=state.frame;
    e.keys=d.keys;
    e.point=d.point;
    e.reason=reason;
    e.created=std::chrono::steady_clock::now();
}
static void enqueue(std::shared_ptr<Event> event) noexcept {
    // prepare() reserves the backing vector. A successful Drop is retained
    // here even if all DPG callback worker slots are temporarily busy.
    state.units+=event->packet.units;
    state.pending.push_back(std::move(event));
    readyToDispatch=true;
    wake();
}
static void leave(const char* reason) noexcept {
    auto& d=state.drag;
    auto* b=current(d.hit);
    if (b && b->callbacks[Leave].isOk() && d.terminal) {
        stamp(*d.terminal,Leave,reason);
        enqueue(std::move(d.terminal));
    }
    if (d.hit.serial) wake();
    d.terminal.reset(); d.hit={}; d.over=0;
}
void finish(const char* reason) noexcept {
    leave(reason);
    state.drag={};
}
void cancel(Id serial) noexcept {
    auto& q=state.pending;
    q.erase(std::remove_if(q.begin(),q.end(),[&](const auto& event) {
        if (serial && event->hit.serial!=serial) return false;
        if (event->phase==Drop) ++state.stats.cancelled;
        state.units-=event->packet.units;
        return true;
    }),q.end());
    if (!serial) state.drag={};
    else if (state.drag.hit.serial==serial) {
        state.drag={}; // A newly created control must not inherit the previous gesture.
    }
}
static void full() noexcept {
    ++state.stats.refused;
    fail("queue",1,"queue_full");
}
bool move(ImVec2 point,int keys,bool allowed,bool refresh,bool outside) {
    auto& d=state.drag;
    if (!d.active) return false;
    bool changed=d.point.x!=point.x || d.point.y!=point.y || d.keys!=keys;
    d.point=point; d.keys=keys; d.allowed=allowed;
    auto hit=allowed ? select(point) : Hit{};
    if (hit.serial!=d.hit.serial) {
        leave(outside ? "outside" : !allowed ? "effect" : hit.serial ? "switch" : "outside");
        auto* b=current(hit);
        if (!b) return false;
        bool wantsEnter=b->callbacks[Enter].isOk();
        if (state.pending.size()+1+size_t(wantsEnter)>MaxEvents) { full(); return false; }
        // Every admitted visit owns a preallocated terminal slot. Neither a
        // motion flood nor allocation failure can strand a delivered enter.
        auto terminal=std::make_shared<Event>();
        auto entry=wantsEnter ? std::make_shared<Event>() : nullptr;
        d.hit=hit;
        d.terminal=std::move(terminal);
        if (entry) { stamp(*entry,Enter); enqueue(std::move(entry)); }
        if (!refresh && b->highlight) wake();
    } else if (hit.serial) {
        d.hit=hit;
        auto* b=current(hit);
        if (!b) return false;
        if (changed && b->callbacks[Over].isOk()) {
            if (d.over) {
                for (auto& queued : state.pending) if (queued->number==d.over) {
                    queued->point=point; queued->hit=hit; queued->keys=keys;
                    queued->frame=state.frame; queued->sequence=++d.sequence;
                    b->lastOver=state.frame;
                    return true;
                }
            }
            if (b->lastOver!=state.frame && state.pending.size()+1<MaxEvents) {
                auto event=std::make_shared<Event>();
                stamp(*event,Over);
                b->lastOver=state.frame;
                d.over=event->number;
                enqueue(std::move(event));
            }
        }
    }
    return hit.serial!=0;
}
void enter(ImVec2 point,int keys,bool allowed) {
    finish("cancel_or_exit");
    auto& d=state.drag;
    d.active=true;
    d.id=unique();
    move(point,keys,allowed);
}
bool accept(Packet&& packet) {
    auto& d=state.drag;
    if (!d.terminal || !current(d.hit) || !state.valid || state.closing) { finish("outside"); return false; }
    if (packet.paths.empty()) { finish("filter"); return false; }
    if (packet.units>MaxPending-state.units || state.pending.size()>=MaxEvents) {
        full(); finish("queue_full"); return false;
    }
    auto started=std::chrono::steady_clock::now();
    stamp(*d.terminal,Drop);
    d.terminal->packet=std::move(packet);
    enqueue(std::move(d.terminal));
    ++state.stats.accepted;
    if (GContext->IO.manualCallbacks) manualDrop=true;
    state.stats.enqueue=elapsed(started);
    d={};
    return true;
}
void publish() noexcept {
    if (!state.count) { state.collecting=false; return; }
    state.frame=GContext->frame;
    state.valid=state.collecting;
    state.collecting=false;
    auto& d=state.drag;
    if (!d.active) return;
    try {
        if (!move(d.point,d.keys,d.allowed,true)) return;
        auto* b=current(d.hit);
        if (b && b->highlight) {
            auto rect=d.hit.clip;
            auto* draw=ImGui::GetForegroundDrawList();
            draw->PushClipRect(rect.Min,rect.Max,true);
            draw->AddRect(rect.Min,rect.Max,ImGui::GetColorU32(ImGuiCol_DragDropTarget),0,0,2);
            draw->PopClipRect();
            ++state.stats.highlights;
        }
    } catch (...) { fail("geometry",0,"Cannot update drop target"); finish("data_error"); }
}

static PyObject* payload(const Event& e) {
    auto pt=e.point, origin=e.hit.origin;
    mvPyObject modifiers(PyTuple_New(int(!!(e.keys&1))+int(!!(e.keys&2))+int(!!(e.keys&4))));
    if (!modifiers.isOk()) return nullptr;
    const char* labels[]={"ctrl","shift","alt"};
    for (int i=0,k=0;i<3;i++) if (e.keys & (1<<i)) {
        auto* text=PyUnicode_FromString(labels[i]);
        if (!text) return nullptr;
        PyTuple_SET_ITEM((PyObject*)modifiers,k++,text);
    }
    auto* dict=Py_BuildValue("{ss,sK,sK,sK,si,s(dd),s(dd),sO,sz}",
        "event",names[e.phase],"session_id",e.session,"sequence",e.sequence,"target",e.hit.id,
        "frame",e.frame,"position",pt.x,pt.y,"local_position",pt.x-origin.x,pt.y-origin.y,
        "modifiers",(PyObject*)modifiers,"reason",e.reason);
    if (!dict || e.phase!=Drop) return dict;
    mvPyObject paths(PyList_New(0)), files(PyList_New(0)), dirs(PyList_New(0));
    mvPyObject n(PyLong_FromSize_t(e.packet.received));
    mvPyObject r(PyLong_FromSize_t(e.packet.received-e.packet.paths.size()));
    if (!paths.isOk() || !files.isOk() || !dirs.isOk() || !n.isOk() || !r.isOk() ||
        PyDict_SetItemString(dict,"paths",paths) || PyDict_SetItemString(dict,"files",files) ||
        PyDict_SetItemString(dict,"directories",dirs) || PyDict_SetItemString(dict,"received_count",n) ||
        PyDict_SetItemString(dict,"rejected_count",r)) { Py_DECREF(dict); return nullptr; }
    for (auto& p:e.packet.paths) {
        mvPyObject name(PyUnicode_FromWideChar(p.name.data(),p.name.size()));
        if (!name.isOk() || PyList_Append(paths,name) || PyList_Append(p.directory?dirs:files,name)) {
            Py_DECREF(dict); return nullptr;
        }
    }
    return dict;
}
static void delivered(Event& e) {
    if (e.phase==Drop) ++state.stats.delivered;
    state.units-=e.packet.units;
    state.stats.latency=elapsed(e.created);
}
static void invoke(Id number) {
    // The automatic worker holds the GIL. Never hold the DPG lock over a
    // Python callback. A stale task only retains a monotonically unique ID.
    mvPyObject cb(nullptr),user(nullptr),data(nullptr),sender(nullptr);
    Id epoch=0;
    {
        mvPySafeLockGuard lock(GContext->mutex);
        auto& q=state.pending;
        auto it=std::find_if(q.begin(),q.end(),[&](auto& e){return e->number==number;});
        if (it==q.end()) return;
        auto e=*it;
        auto* target=current(e->hit);
        if (!target || state.closing || e->epoch!=state.epoch) { cancel(e->hit.serial); return; }
        epoch=e->epoch;
        cb=mvPyObject(target->callbacks[e->phase],true);
        user=mvPyObject(target->user,true);
        data=payload(*e);
        sender=PyLong_FromUnsignedLongLong(e->hit.id);
        if (!data.isOk() || !sender.isOk()) {
            e->issued=false; readyToDispatch=true;
            fail("dispatch",0,"Cannot allocate Python event");
            PyErr_Clear(); wake(); return;
        }
        delivered(*e);
        q.erase(it);
        ++state.stats.callbacks;
    }
    auto start=std::chrono::steady_clock::now();
    mvPyObject result(PyObject_CallFunctionObjArgs((PyObject*)cb,(PyObject*)sender,
                                                   (PyObject*)data,(PyObject*)user,nullptr));
    if (!result.isOk()) PyErr_Print();
    if (GContext) {
        mvPySafeLockGuard lock(GContext->mutex);
        if (state.epoch==epoch) state.stats.callback=elapsed(start);
    }
}
void wakePending() noexcept {
    if (waiting.exchange(false)) wake();
}
bool takeManualDrop() noexcept {
    return manualDrop.load() && manualDrop.exchange(false);
}
// Called without the GIL, at safe points outside OLE and the scene lock.
// Hand only numeric tickets to the existing worker. invoke() rechecks the
// generation under the GIL before making any Python object or calling user code.
void dispatch() noexcept {
    if (!GContext || !readyToDispatch.load()) return;
    try {
        std::lock_guard<std::recursive_mutex> lock(GContext->mutex);
        if (GContext->IO.manualCallbacks) return;
        readyToDispatch=false;
        if (state.pending.empty() || state.closing) return;
        auto& q=*GContext->callbackRegistry;
        for (auto& e:state.pending) {
            if (e->issued) continue;
            // Keep the reservation until the worker actually takes the event.
            // Worker completion wakes a sleeping viewport for deferred jobs.
            if (q.callCount.load()>=q.maxNumberOfCalls) {
                waiting=true;
                if (q.callCount.load()>=q.maxNumberOfCalls) { readyToDispatch=true; break; }
                waiting=false;
            }
            mvSubmitCallback([id=e->number](){ invoke(id); },true);
            e->issued=true;
        }
    } catch (...) {
        std::lock_guard<std::recursive_mutex> lock(GContext->mutex);
        readyToDispatch=true;
        fail("dispatch",0,"Cannot submit file drop callback");
        wake();
    }
}
PyObject* manual(PyObject* regular) {
    // Extend the same four-field DPG job tuple at collection time. This keeps
    // coalesced motion mutable and the byte limit enforceable up to hand-off.
    auto& q=state.pending;
    if (!GContext->IO.manualCallbacks || q.empty()) return regular;
    mvPyObject old(regular);
    auto* module=PyImport_AddModule("dpgs.dpgs");
    if (!module) return nullptr;
    mvPyObject factory(PyObject_GetAttrString(module,"_file_drop_job"));
    if (!factory.isOk()) return nullptr;
    const auto offset=regular==Py_None ? 0 : PyTuple_GET_SIZE(regular);
    size_t count=0;
    for (auto& e:q) if (!e->issued) ++count;
    if (!count) { Py_INCREF(regular); return regular; }
    mvPyObject jobs(PyTuple_New(offset+count));
    if (!jobs.isOk()) return nullptr;
    Py_ssize_t index=0;
    for (;index<offset;++index) {
        auto* j=PyTuple_GET_ITEM(regular,index);
        Py_INCREF(j);
        PyTuple_SET_ITEM((PyObject*)jobs,index,j);
    }
    for (auto& e:q) {
        if (e->issued) continue;
        auto* target=current(e->hit);
        if (!target || e->epoch!=state.epoch || state.closing)
            return PyErr_Format(PyExc_RuntimeError,"Stale file drop reservation");
        mvPyObject ticket(Py_BuildValue("(KKKI)",e->hit.id,e->hit.serial,e->epoch,unsigned(e->phase)));
        if (!ticket.isOk()) return nullptr;
        mvPyObject fn(PyObject_CallFunctionObjArgs((PyObject*)factory,(PyObject*)ticket,nullptr));
        mvPyObject data(payload(*e));
        if (!fn.isOk() || !data.isOk()) return nullptr;
        auto* j=Py_BuildValue("(OKOO)",(PyObject*)fn,e->hit.id,(PyObject*)data,(PyObject*)target->user);
        if (!j) return nullptr;
        PyTuple_SET_ITEM((PyObject*)jobs,index++,j);
    }
    q.erase(std::remove_if(q.begin(),q.end(),[](auto& e){
        if (e->issued) return false;
        delivered(*e);
        return true;
    }),q.end());
    if (q.empty()) readyToDispatch=false;
    Py_INCREF((PyObject*)jobs);
    return jobs;
}
}
