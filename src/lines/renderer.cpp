#include "mvPyUtils.h"
#include "mvPlotting.h"
#include "mvContext.h"
#include "backend.h"
#include "tail.h"
#include "plots/events.h"
#include "plots/scales.h"
#include <atomic>
#include <chrono>
#include <cstring>
#include <unordered_map>

namespace Lines {
Metrics metrics;
struct Axis : AxisSpan {
    ImPlotTransform transform;
    void* data;
    unsigned long long revision;
    Axis(const ImPlotAxis& a,int slot):AxisSpan{a.ScaleMin,a.ScaleMax,a.PixelMin,a.PixelMax},
        transform(a.TransformForward),data(a.TransformData),revision(plots::transform_revision(slot)) {}
    double operator()(double v) const {return first+((transform?transform(v,data):v)-min)*scale();}
    bool sameScale(const Axis& a) const {
        return revision==a.revision && transform==a.transform && data==a.data && preservesPhase(a,transform==nullptr);
    }
    bool operator==(const Axis& a) const {
        return min==a.min && max==a.max && first==a.first && last==a.last &&
               transform==a.transform && data==a.data && revision==a.revision;
    }
};
struct Cache {
    Axis x,y;
    float dpi;
    Data data;
    std::weak_ptr<Data> source;
    History history;
    Mesh mesh;
    bool reused=false;
    const char* loss=nullptr;
    void discard(const char* cause) {
        if(!bytes) return;
        buffer.reset();
        data=Data{};
        offsets=std::vector<double>{};
        mesh=Mesh{};
        history=History{};
        loss=cause;
        bytes=0;
    }
    std::vector<double> offsets;
    unsigned long long revision=0, generation=0, first=0;
    size_t channel=0;
    size_t bytes=0;
    int frame=0;
    Handle buffer;
    Cache(Axis x,Axis y,float dpi):x(x),y(y),dpi(dpi) {}
};
struct Icon {Style style;float width;};
static std::unordered_map<ImGuiID,Icon> icons;
static std::vector<std::weak_ptr<Cache>> entries;
static const mvLineSeriesConfig* current=nullptr;
static Trace* currentTrace=nullptr;
static float dpi=1;
static int dpiFrame=-1;
static float windowScale=1;
float frameDpi() {
#ifdef _WIN32
    if(dpiFrame!=GContext->frame) {
        windowScale=DX::windowDpi();
        dpiFrame=GContext->frame;
    }
#endif
    return windowScale;
}
static std::atomic<bool> retryRequested{false};
static std::atomic<bool> removed{false};
static std::atomic<unsigned long long> blocked{0};
static Metrics published;
static Workspace scratch;
using Clock=std::chrono::steady_clock;
static double ms(Clock::time_point a,Clock::time_point b) {
    return std::chrono::duration<double,std::milli>(b-a).count();
}
// WM_TIMER can render additional frames while DispatchMessage is blocked
// in the modal move/size loop. Measure the outer Python call separately.
struct Timing {
    Clock::time_point start,ready,drawn,present;
    unsigned long long moves=0,timers=0;
};
static Timing timing;
static double preMs=0,sceneMs=0,submitMs=0,presentMs=0;
static unsigned long long moves=0,timers=0;
void enterMove() { ++timing.moves; }
void timerFrame() { ++timing.timers; }
void frameStart() { timing.start=Clock::now(); }
void frameReady() { timing.ready=Clock::now(); }
void frameDrawn() { timing.drawn=Clock::now(); }
void beforePresent() { timing.present=Clock::now(); }
void afterPresent() {
    auto end=Clock::now();
    std::lock_guard lk(GContext->mutex);
    preMs=ms(timing.start,timing.ready);
    sceneMs=ms(timing.ready,timing.drawn);
    submitMs=ms(timing.drawn,timing.present);
    presentMs=ms(timing.present,end);
    moves=timing.moves; timers=timing.timers;
}
bool deviceLost() {return removed;}
void occluded() {++blocked;}
static double cpu=0;
static int preparedFrame=-1;
static const char* failure="";
static constexpr size_t budget=128u<<20;

static size_t used() {
    size_t bytes=0;
    for(auto& weak:entries) if(auto c=weak.lock()) bytes+=c->bytes;
    return bytes;
}
static bool reserve(size_t need,Cache* old) {
    entries.erase(std::remove_if(entries.begin(),entries.end(),[](auto& w){return w.expired();}),entries.end());
    size_t total=used()+need-(old?old->bytes:0);
    while(total>budget) {
        std::shared_ptr<Cache> victim;
        for(auto& weak:entries) if(auto c=weak.lock())
            if(c.get()!=old && c->bytes && c->frame!=ImGui::GetFrameCount() &&
               (!victim || victim->frame>c->frame)) victim=c;
        if(!victim) return false;
        total-=victim->bytes;
        victim->discard("cache_evicted");
        ++metrics.evictions;
    }
    return true;
}
static void release() {
    for(auto& w:entries) if(auto c=w.lock()) {
        c->discard("device_reset");
    }
    scratch=Workspace{};
    icons.clear();
#ifdef _WIN32
    DX::reset();
#endif
}
void reset() {
    dpiFrame=-1; windowScale=dpi=1;
    release(); entries.clear(); removed=false; retryRequested=false; preparedFrame=-1;
    metrics={}; published={};blocked=0; cpu=0; failure="";
    timing={}; preMs=sceneMs=submitMs=presentMs=0; moves=timers=0;
}
void lost() {std::lock_guard lk(GContext->mutex);removed=true;failure="device_lost";release();}
void retry() {retryRequested=true;}
void finish() {
#ifdef _WIN32
    DX::finish();
#endif
    icons.clear();
    std::lock_guard lk(GContext->mutex);
    metrics.cpuMs=cpu;
    published=metrics;
    metrics.geometryMs=metrics.uploadMs=0;
    cpu=0;
}
PyObject* stats() {
    return Py_BuildValue("{s:K,s:K,s:K,s:K,s:d,s:d,s:K,s:K,s:K,s:K,s:K,s:K,s:d,s:d,s:d,s:d,s:d,s:d,s:K,s:K,s:K,s:K,s:K}",
        "uploads",published.uploads,"draws",published.draws,"evictions",published.evictions,
        "cache_bytes",static_cast<unsigned long long>(used()),"cpu_ms",published.cpuMs,
        "gpu_ms",published.gpuMs,"gpu_samples",published.gpuSamples,"disjoint",published.disjoint,"occluded",blocked.load(),
        "buffer_creates",published.creates,"buffer_reuses",published.discards,"uploaded_bytes",published.uploadedBytes,
        "geometry_ms",published.geometryMs,"upload_ms",published.uploadMs,
        "prerender_ms",preMs,"scene_ms",sceneMs,"submit_ms",submitMs,"present_ms",presentMs,
        "move_loops",moves,"timer_frames",timers,
        "full_builds",published.fullBuilds,"local_builds",published.localBuilds,
        "rebuilt_edges",published.rebuiltEdges);
}


// Invalidation events can happen between frames (including while hidden).
// Keep the first applicable reason until the next nonempty styled frame.
static int priority(const char* event) {
    constexpr const char* names[]={"initial","cleared","source_changed","phase_mode_changed",
        "pattern_changed","dpi_changed","transform_changed","scale_changed","device_reset",
        "cache_evicted","ambiguous_overlap","no_overlap"};
    if(event) for(int i=0;i<12;++i) if(!std::strcmp(names[i],event)) return i;
    return 12;
}

void transition(State& state,const char* event,const Trace* trace) {
    using Bridge=State::Bridge;
    auto cache=state.cache;
    if(!std::strcmp(event,"bind")) {
        state.bridge=Bridge::Bind;
        return;
    }
    if(trace && state.perRun && cache && cache->bytes && cache->generation==trace->generation) {
        // Only a prefix of the previously drawn interval can survive:
        // replacement always starts at the old last sample. Capture that
        // interval now; do not retain a borrowed ring pointer after unbind.
        const auto oldEnd=cache->first+cache->history.lengths.size();
        size_t keep=trace->first<oldEnd ? (std::min)(trace->count,size_t(oldEnd-trace->first)) : 0;
        if(keep && trace->writes && trace->writes[(trace->first+keep-1)%trace->capacity]>cache->revision)
            --keep;
        // A second publication can arrive before the first static frame.
        // Keep only surviving coordinates, once at detach, for this bridge.
        if(keep) {
            Data survivors(2);
            for(size_t col=0;col<2;++col) {
                survivors[col].reserve(keep);
                for(size_t i=0;i<keep;++i) survivors[col].push_back((*trace)[col][i]);
            }
            const auto need=cache->bytes+2*sizeof(std::vector<double>)+2*keep*sizeof(double);
            if(!reserve(need,cache.get())) {
                transition(state,"cache_evicted");
                return;
            }
            cache->bytes=need;
            cache->data=std::move(survivors);
        }
        state.detachedFirst=trace->first;
        state.detachedCount=keep;
        state.detachedRevision=state.revision+1;
        state.bridge=Bridge::Unbind;
        return;
    }
    if(trace && state.bridge==Bridge::Bind) {
        // No ring frame was published in between. Both displayed endpoints
        // are static arrays, so match those directly.
        state.bridge=Bridge::None;
        return;
    }
    if(trace) event=cache && cache->loss?cache->loss:"no_overlap";
    if(priority(event)<priority(state.pending)) state.pending=event;
    state.cache.reset();
    state.bridge=Bridge::None;
}

static double period(int kind) {
    constexpr double periods[]={1,12,6,18,22};
    return periods[kind];
}

void capture(LineFrame& out,const State& state) {
    if(!state.perRun && state.style && state.style->kind && !state.native && !*state.reason)
        state.hasHistory=true;
    out.perRun=state.perRun;
    out.native=!state.style || state.native;
    out.reason=out.native ? "" : deviceLost()?"device_lost":state.reason;
    if(state.perRun && !out.native && !*out.reason && state.style->kind &&
       state.cache && state.cache->frame==GContext->frame) {
        out.cache=state.cache;
        out.reused=state.cache->reused;
        out.period=period(state.style->kind);
        out.phase=state.style->phase;
    }
}

PyObject* capabilities(PyObject*,PyObject*) {
    return Py_BuildValue("{s:O,s:O,s:O,s:O,s:O}",
        "per_run_phase",Py_True,"continue_signal",Py_True,"replace_tail_xy",Py_True,
        "phase_diagnostics",Py_True,"snapshot_dpi",Py_True);
}

PyObject* status(PyObject* tag,bool detailed) {
    auto* item=GetItem(*GContext->itemRegistry,GetIDFromPyObject(tag));
    if(!item || item->type!=mvAppItemType::mvLineSeries)
        return PyErr_Format(PyExc_ValueError,"item must be a line series");
    const auto& state=static_cast<mvLineSeries*>(item)->configData.line;
    int frame=0;
    auto shown=detailed?plots::line_frame(item,frame):nullptr;
    bool native=shown?shown->native:state.native;
    const char* why=shown?shown->reason:native?"":deviceLost()?"device_lost":state.reason;
    const char* mode=native?"native":*why?"fallback":"styled";
    if(!detailed) return Py_BuildValue("{s:s,s:s}","mode",mode,"reason",why);
    auto c=shown?shown->cache.get():nullptr;
    auto runs=PyList_New(c?Py_ssize_t(c->history.runs.size()):0);
    if(!runs) return nullptr;
    if(c) {
        Py_ssize_t i=0;
        for(const auto& r:c->history.runs) {
            auto a=shown->reused?r.start:r.anchor;
            auto row=Py_BuildValue("{s:n,s:n,s:N,s:N,s:d,s:O,s:s,s:i}",
                "start",Py_ssize_t(r.start),"stop",Py_ssize_t(r.stop),
                "anchor_index",a==noSegment?GetPyNone():PyLong_FromSize_t(a),
                "anchor_absolute",!shown->ring || a==noSegment?GetPyNone():PyLong_FromUnsignedLongLong(c->first+a),
                "effective_phase",phase_detail::wrap(r.base+shown->phase,shown->period),
                "carried",shown->reused || r.carried?Py_True:Py_False,
                "last_reset_reason",r.reason,"last_reset_frame",r.resetFrame);
            if(!row) {Py_DECREF(runs);return nullptr;}
            PyList_SET_ITEM(runs,i++,row);
        }
    }
    return Py_BuildValue("{s:s,s:s,s:N,s:s,s:O,s:N,s:N}","mode",mode,"reason",why,
        "frame",shown?PyLong_FromLong(frame):GetPyNone(),
        "phase_mode",(shown?shown->perRun:state.perRun)?"per_run":"legacy",
        "phase_active",c?Py_True:Py_False,
        "revision",shown && shown->ring?PyLong_FromUnsignedLongLong(shown->revision):GetPyNone(),
        "runs",runs);
}
static ImPlotPoint tracePoint(int i,void* raw) {
    const auto& t=*static_cast<Trace*>(raw);
    return {t[0][i],t[1][i]};
}
void plot(const char* label,const mvLineSeriesConfig& config,Trace* trace) {
    const auto& d=*config.value;
    if(d.size()<2) return;
    const auto& style=*config.line.style;
    const size_t n=trace?trace->count:(std::min)(d[0].size(),d[1].size());
    auto submit=[&]() {
        if(trace) ImPlot::PlotLineG(label,tracePoint,trace,int(n),config.flags);
        else ImPlot::PlotLine(label,d[0].data(),d[1].data(),int(n),config.flags);
    };
    bool native=!style.kind && !style.width && !style.round && style.aa<0 && n>1;
    if(native) {
        bool distinct=false;
        const double x0=trace?(*trace)[0][0]:d[0][0],y0=trace?(*trace)[1][0]:d[1][0];
        for(size_t i=0;i<n;++i) {
            const double x=trace?(*trace)[0][i]:d[0][i],y=trace?(*trace)[1][i]:d[1][i];
            if(!std::isfinite(x) || !std::isfinite(y)) {native=false;break;}
            distinct|=x!=x0 || y!=y0;
        }
        native&=distinct;
    }
    config.line.native=native;
    if(native) {
        submit();
        return;
    }
    if(preparedFrame!=ImGui::GetFrameCount()) {
        preparedFrame=ImGui::GetFrameCount();
        if(retryRequested.exchange(false)) {release();removed=false;failure="";}
#ifdef _WIN32
        if(!removed) failure=DX::prepare(dpi);
#else
        failure="unsupported_backend";
#endif
    }
    config.line.reason=failure;
    current=*failure?nullptr:&config;
    currentTrace=trace;
    submit();
    currentTrace=nullptr;
    current=nullptr;
}
void registerIcon(ImGuiID id) {
    if(current) icons[id]={*current->line.style,ImPlot::GetStyle().LineWeight};
}
float iconWidth(ImPlotItemGroup& items,float w) {
    if(!icons.empty()) for(int i=0;i<items.GetLegendCount();++i)
        if(icons.count(items.GetLegendItem(i)->ID)) return (std::max)(w,46*dpi);
    return w;
}
bool icon(ImDrawList& dl,ImGuiID id,ImRect rect,ImU32 col) {
#ifdef _WIN32
    auto it=icons.find(id);
    if(it==icons.end()) return false;
    auto& i=it->second;
    Segment seg{rect.Min.x,rect.GetCenter().y,rect.GetWidth(),0,0,First|Last};
    Handle handle;
    if(!DX::upload(handle,&seg,1,1)) return false;
    DX::enqueue(dl,handle,i.style,i.width,dpi,col);
    return true;
#else
    return false;
#endif
}
#ifdef _WIN32
static bool same(const Data& a,const Data& b) {
    if(a.size()<2 || b.size()<2) return false;
    for(int i=0;i<2;++i)
        if(a[i].size()!=b[i].size() || (!a[i].empty() &&
           std::memcmp(a[i].data(),b[i].data(),sizeof(double)*a[i].size()))) return false;
    return true;
}

// Preserve independent phase histories per series, even for shared values.
// A changed source is detected by its ownership identity, not its contents.
static bool updatePerRun(const mvLineSeriesConfig& config,const Axis& x,const Axis& y,
                         const ImRect& rect,const Trace* trace,unsigned long long revision) {
    using Bridge=State::Bridge;
    const auto& state=config.line;
    const auto& data=*config.value;
    auto& owner=state.cache;
    if(!owner) {
        owner=std::make_shared<Cache>(x,y,dpi);
        entries.push_back(owner);
    }
    auto& c=*owner;
    const int frame=GContext->frame;
    const size_t n=trace?trace->count:(std::min)(data[0].size(),data[1].size());
    if(n>budget/(3*sizeof(double))) return false;
    const double cycle=period(state.style->kind);
    const bool bridging=state.bridge!=Bridge::None;
    const bool sourceChanged=c.bytes && !bridging && (trace?
        c.generation!=trace->generation || c.channel!=trace->channel :
        c.generation!=0 || c.source.owner_before(config.value) || config.value.owner_before(c.source));
    const bool changed=!c.bytes || bridging || sourceChanged || c.revision!=revision ||
        (!trace && config.value.use_count()>1 && !same(c.data,data));
    const bool stationary=c.x==x && c.y==y && dpi==c.dpi;
    if(!changed && stationary && (!state.pending || c.history.runs.empty())) {
        c.frame=frame;
        c.reused=true;
        return true;
    }
    auto start=Clock::now();
    const auto transformChanged=[](const Axis& a,const Axis& b) {
        return a.transform!=b.transform || a.data!=b.data || a.revision!=b.revision;
    };
    const char* reset=state.pending;
    if(!state.hasHistory) reset="initial";
    else if(sourceChanged && priority(reset)>priority("source_changed")) reset="source_changed";
    else if(!reset && c.dpi!=dpi) reset="dpi_changed";
    else if(!reset && (transformChanged(x,c.x) || transformChanged(y,c.y))) reset="transform_changed";
    else if(!reset && (!x.sameScale(c.x) || !y.sameScale(c.y))) reset="scale_changed";
    else if(!reset && !c.bytes) reset=c.loss?c.loss:"no_overlap";
    const double pad=16*dpi;
    Point lo{rect.Min.x-pad,rect.Min.y-pad},hi{rect.Max.x+pad,rect.Max.y+pad};
    const double sx=x.scale(),sy=y.scale();
    auto project=[&](double u,double v) {
        return Point{x.first+((x.transform?x.transform(u,x.data):u)-x.min)*sx,
                     y.first+((y.transform?y.transform(v,y.data):v)-y.min)*sy};
    };
    size_t edges=0;
    const bool local=trace && !reset && !bridging && stationary && trace->first==c.first &&
        updateTail(c.mesh,c.history,*trace,c.revision,project,dpi,lo,hi,frame,edges);
    if(local) ++metrics.localBuilds;
    else {
        History next=trace?makeHistory(*trace,project,dpi):makeHistory(data,project,dpi);
        if(reset) resetRuns(next,reset,frame);
        else if(!changed) carryUnchanged(next,c.history,frame);
        else if(bridging && c.generation && (trace || state.detachedRevision!=revision)) {
            // Unbind followed by set_value or another bind in a single frame.
            if(!state.detachedCount || c.data.size()<2) resetRuns(next,"no_overlap",frame);
            else {
                Trace detached{};
                detached.first=state.detachedFirst;
                detached.count=state.detachedCount;
                auto survivors=makeHistory(c.data,project,dpi);
                matchRing(survivors,detached,c.history,c.first,c.revision,cycle,frame);
                if(trace) {
                    Data pairs(2);
                    for(size_t col=0;col<2;++col) {
                        pairs[col].reserve(n);
                        for(size_t i=0;i<n;++i) pairs[col].push_back((*trace)[col][i]);
                    }
                    matchArrays(next,pairs,survivors,c.data,cycle,frame);
                } else matchArrays(next,data,survivors,c.data,cycle,frame);
            }
        } else if(trace && state.bridge==Bridge::Bind) {
            Data pairs(2);
            for(size_t col=0;col<2;++col) {
                pairs[col].reserve(n);
                for(size_t i=0;i<n;++i) pairs[col].push_back((*trace)[col][i]);
            }
            matchArrays(next,pairs,c.history,c.data,cycle,frame);
        } else if(trace) matchRing(next,*trace,c.history,c.first,c.revision,cycle,frame);
        else if(state.bridge==Bridge::Unbind) {
            Trace detached{};
            detached.first=state.detachedFirst;
            detached.count=state.detachedRevision==revision?state.detachedCount:0;
            matchRing(next,detached,c.history,c.first,c.revision,cycle,frame);
        } else matchArrays(next,data,c.history,c.data,cycle,frame);
        std::vector<double> phases(n);
        for(const auto& r:next.runs) {
            phases[r.start]=r.base;
            edges+=r.stop-r.start-1;
        }
        // Keep a resumable mesh only for streams with mutable tail slots.
        Workspace work;
        if(trace) tessellateInto(work,*trace,project,dpi,0,lo,hi,&phases);
        else tessellateInto(work,data,project,dpi,0,lo,hi,&phases);
        c.mesh=std::move(work.mesh);
        c.history=std::move(next);
        ++metrics.fullBuilds;
    }
    metrics.rebuiltEdges+=edges;
    if(trace) {
        c.data.clear();
        c.source.reset();
    } else {
        c.source=config.value;
        if(changed) {
            c.data.resize(2);
            for(size_t i=0;i<2;++i) c.data[i].assign(data[i].begin(),data[i].end());
        }
    }
    const auto count=c.mesh.segments.size();
    const size_t capacity=count<n && count*3>=n?n:count;
    const bool keepMesh=trace && trace->writes;
    size_t bytes=sizeof(Cache)+c.history.lengths.capacity()*sizeof(double)
        +c.history.runs.capacity()*sizeof(Run)+c.data.capacity()*sizeof(std::vector<double>)
        +capacity*sizeof(Segment);
    for(const auto& col:c.data) bytes+=col.capacity()*sizeof(double);
    if(keepMesh) bytes+=c.mesh.offsets.capacity()*sizeof(double)+c.mesh.segments.capacity()*sizeof(Segment);
    if(!reserve(bytes,&c)) return false;
    auto upload=Clock::now();
    metrics.geometryMs+=ms(start,upload);
    if(count) {
        // WRITE_DISCARD invalidates the entire previous allocation.
        if(!DX::upload(c.buffer,c.mesh.segments.data(),count,capacity)) return false;
    } else c.buffer.reset();
    metrics.uploadMs+=ms(upload,Clock::now());
    if(!keepMesh) c.mesh=Mesh{};
    c.x=x; c.y=y; c.dpi=dpi; c.revision=revision; c.bytes=bytes;
    c.generation=trace?trace->generation:0;
    c.first=trace?trace->first:0;
    c.channel=trace?trace->channel:0;
    c.frame=frame;
    c.reused=false;
    c.loss=nullptr;
    state.bridge=Bridge::None;
    if(!c.history.runs.empty()) {
        state.hasHistory=true;
        state.pending=nullptr;
    } else if(state.hasHistory && !state.pending) state.pending=n?"no_overlap":"cleared";
    ++metrics.uploads;
    return true;
}
static bool update(const mvLineSeriesConfig& config) {
    const auto& state=config.line;
    const auto& data=*config.value;
    auto& cache=state.cache;
    auto& p=*ImPlot::GetCurrentPlot();
    Axis x(p.Axes[p.CurrentX],p.CurrentX),y(p.Axes[p.CurrentY],p.CurrentY);
    const auto* trace=currentTrace;
    const auto revision=trace?trace->revision:state.revision;
    if(state.perRun && state.style->kind)
        return updatePerRun(config,x,y,p.PlotRect,trace,revision);
    bool valid=cache && cache->bytes && cache->dpi==dpi &&
               cache->generation==(trace?trace->generation:0) &&
               cache->channel==(trace?trace->channel:0);
    bool changed=!valid || cache->revision!=revision ||
                 (!trace && config.value.use_count()>1 && !same(cache->data,data));
    if(changed || !(cache->x==x && cache->y==y)) {
        auto start=Clock::now();
        double base=0;
        if(valid && x.sameScale(cache->x) && y.sameScale(cache->y)) {
            auto pos=trace ? trace->anchorIndex(cache->first,cache->offsets.size())
                           : changed ? anchor(cache->data,data) : 0;
            if(pos<cache->offsets.size() && (!trace || !trace->writes ||
               trace->writes[trace->first%trace->capacity]<=cache->revision)) base=cache->offsets[pos];
        }
        size_t n=trace?trace->count:(std::min)(data[0].size(),data[1].size());
        if(n>budget/(3*sizeof(double))) return false;
        double pad=16*dpi;
        const double sx=x.scale(), sy=y.scale();
        auto project=[&](double u,double v) {
            return Point{x.first+((x.transform?x.transform(u,x.data):u)-x.min)*sx,
                         y.first+((y.transform?y.transform(v,y.data):v)-y.min)*sy};
        };
        // Keep only a bounded working set between series. Large traces use
        // their own temporary storage, released as soon as the upload ends.
        Workspace local;
        auto& work=n<=65536?scratch:local;
        Point lo{p.PlotRect.Min.x-pad,p.PlotRect.Min.y-pad},hi{p.PlotRect.Max.x+pad,p.PlotRect.Max.y+pad};
        if(trace) tessellateInto(work,*trace,project,dpi,base,lo,hi);
        else tessellateInto(work,data,project,dpi,base,lo,hi);
        auto& mesh=work.mesh;
        const size_t count=mesh.segments.size();
        // Preserve the allocation through zoom without billing invisible data
        // for the full input length when the visible subset is small.
        const size_t capacity=count<n && count*3>=n?n:count;
        size_t bytes=((trace?0:data[0].size()+data[1].size())+mesh.offsets.size())*sizeof(double)
                    +capacity*sizeof(Segment);
        if(!reserve(bytes,cache.get())) return false;
        if(!cache) {cache=std::make_shared<Cache>(x,y,dpi);entries.push_back(cache);}
        auto upload=Clock::now();
        metrics.geometryMs+=ms(start,upload);
        if(count) {
            if(!DX::upload(cache->buffer,mesh.segments.data(),count,capacity)) return false;
        } else cache->buffer.reset();
        metrics.uploadMs+=ms(upload,Clock::now());
        if(changed && !trace) {
            cache->data.resize(2);
            for(size_t i=0;i<2;++i) {
                if(cache->data[i].size()!=data[i].size()) std::vector<double>(data[i]).swap(cache->data[i]);
                else std::copy(data[i].begin(),data[i].end(),cache->data[i].begin());
            }
        }
        cache->x=x;cache->y=y;cache->dpi=dpi;
        cache->revision=revision;cache->bytes=bytes;
        cache->generation=trace?trace->generation:0;
        cache->first=trace?trace->first:0;
        cache->channel=trace?trace->channel:0;
        if(cache->offsets.size()!=n) std::vector<double>(mesh.offsets).swap(cache->offsets);
        else std::copy(mesh.offsets.begin(),mesh.offsets.end(),cache->offsets.begin());
        if(mesh.segments.capacity()>262144) std::vector<Segment>().swap(mesh.segments);
        ++metrics.uploads;
    }
    cache->frame=ImGui::GetFrameCount();
    return true;
}
#endif
bool emit(const ImPlotNextItemData& s) {
#ifdef _WIN32
    if(!current) return false;
    auto& state=current->line;
    auto id=ImPlot::GetCurrentItem()->ID;
    auto begin=std::chrono::steady_clock::now();
    bool ok=false;
    try {
        ok=update(*current);
        if(ok && s.RenderLine && state.cache->buffer) {
            icons[id].width=s.LineWeight;
            DX::enqueue(*ImPlot::GetPlotDrawList(),state.cache->buffer,*state.style,s.LineWeight,dpi,
                        ImGui::GetColorU32(s.Colors[ImPlotCol_Line]));
        }
    } catch(const std::bad_alloc&) {ok=false;}
    cpu+=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-begin).count();
    if(!ok) {
        if(state.hasHistory && !state.pending) state.pending="cache_evicted";
        state.cache.reset();
        state.reason="buffer_error";
        icons.erase(id);
    }
    return ok;
#else
    return false;
#endif
}
}
