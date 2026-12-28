#include "mvPyUtils.h"
#include "mvPlotting.h"
#include "mvContext.h"
#include "backend.h"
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
        victim->buffer.reset();
        Data().swap(victim->data);
        std::vector<double>().swap(victim->offsets);
        victim->bytes=0;
        ++metrics.evictions;
    }
    return true;
}
static void release() {
    for(auto& w:entries) if(auto c=w.lock()) {
        c->buffer.reset();c->bytes=0;Data().swap(c->data);std::vector<double>().swap(c->offsets);
    }
    scratch=Workspace{};
    icons.clear();
#ifdef _WIN32
    DX::reset();
#endif
}
void reset() {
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
    return Py_BuildValue("{s:K,s:K,s:K,s:K,s:d,s:d,s:K,s:K,s:K,s:K,s:K,s:K,s:d,s:d,s:d,s:d,s:d,s:d,s:K,s:K}",
        "uploads",published.uploads,"draws",published.draws,"evictions",published.evictions,
        "cache_bytes",static_cast<unsigned long long>(used()),"cpu_ms",published.cpuMs,
        "gpu_ms",published.gpuMs,"gpu_samples",published.gpuSamples,"disjoint",published.disjoint,"occluded",blocked.load(),
        "buffer_creates",published.creates,"buffer_reuses",published.discards,"uploaded_bytes",published.uploadedBytes,
        "geometry_ms",published.geometryMs,"upload_ms",published.uploadMs,
        "prerender_ms",preMs,"scene_ms",sceneMs,"submit_ms",submitMs,"present_ms",presentMs,
        "move_loops",moves,"timer_frames",timers);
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
static bool update(const mvLineSeriesConfig& config) {
    const auto& state=config.line;
    const auto& data=*config.value;
    auto& cache=state.cache;
    auto& p=*ImPlot::GetCurrentPlot();
    Axis x(p.Axes[p.CurrentX],p.CurrentX),y(p.Axes[p.CurrentY],p.CurrentY);
    const auto* trace=currentTrace;
    const auto revision=trace?trace->revision:state.revision;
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
            if(pos<cache->offsets.size()) base=cache->offsets[pos];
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
    if(!ok) {state.cache.reset();state.reason="buffer_error";icons.erase(id);}
    return ok;
#else
    return false;
#endif
}
}
