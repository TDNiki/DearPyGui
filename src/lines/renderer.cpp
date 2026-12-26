#include "mvPyUtils.h"
#include "mvPlotting.h"
#include "mvContext.h"
#include "backend.h"
#include <atomic>
#include <chrono>
#include <cstring>
#include <unordered_map>

namespace Lines {
Metrics metrics;
struct Axis {
    double min,max,first,last;
    ImPlotTransform transform;
    void* data;
    Axis(const ImPlotAxis& a):min(a.ScaleMin),max(a.ScaleMax),first(a.PixelMin),last(a.PixelMax),
        transform(a.TransformForward),data(a.TransformData) {}
    double scale() const { return (last-first)/(max-min); }
    double operator()(double v) const {return first+((transform?transform(v,data):v)-min)*scale();}
    bool sameScale(const Axis& a) const {
        return transform==a.transform && data==a.data &&
            std::abs(scale()-a.scale())<=1e-10*std::abs(scale());
    }
    bool operator==(const Axis& a) const {
        return min==a.min && max==a.max && first==a.first && last==a.last &&
               transform==a.transform && data==a.data;
    }
};
struct Cache {
    Axis x,y;
    float dpi;
    Data data;
    std::vector<double> offsets;
    unsigned long long revision;
    size_t bytes=0;
    int frame=0;
    Handle buffer;
    Cache(Axis x,Axis y,float dpi):x(x),y(y),dpi(dpi) {}
};
struct Icon {Style style;float width;};
static std::unordered_map<ImGuiID,Icon> icons;
static std::vector<std::weak_ptr<Cache>> entries;
static const mvLineSeriesConfig* current=nullptr;
static float dpi=1;
static std::atomic<bool> retryRequested{false};
static std::atomic<bool> removed{false};
static std::atomic<unsigned long long> blocked{0};
static Metrics published;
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
        victim->data.clear();
        std::vector<double>().swap(victim->offsets);
        victim->bytes=0;
        ++metrics.evictions;
    }
    return true;
}
static void release() {
    for(auto& w:entries) if(auto c=w.lock()) {c->buffer.reset();c->bytes=0;c->data.clear();c->offsets.clear();}
    icons.clear();
#ifdef _WIN32
    DX::reset();
#endif
}
void reset() {
    release(); entries.clear(); removed=false; retryRequested=false; preparedFrame=-1;
    metrics={}; published={};blocked=0; cpu=0; failure="";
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
    cpu=0;
}
PyObject* stats() {
    return Py_BuildValue("{s:K,s:K,s:K,s:K,s:d,s:d,s:K,s:K,s:K}",
        "uploads",published.uploads,"draws",published.draws,"evictions",published.evictions,
        "cache_bytes",static_cast<unsigned long long>(used()),"cpu_ms",published.cpuMs,
        "gpu_ms",published.gpuMs,"gpu_samples",published.gpuSamples,"disjoint",published.disjoint,"occluded",blocked.load());
}

void plot(const char* label,const mvLineSeriesConfig& config) {
    const auto& d=*config.value;
    if(d.size()<2) return;
    const auto& style=*config.line.style;
    bool native=!style.kind && !style.width && !style.round && style.aa<0 && d[0].size()>1;
    if(native) {
        bool distinct=false;
        for(size_t i=0;i<(std::min)(d[0].size(),d[1].size());++i) {
            if(!std::isfinite(d[0][i]) || !std::isfinite(d[1][i])) {native=false;break;}
            distinct|=d[0][i]!=d[0][0] || d[1][i]!=d[1][0];
        }
        native&=distinct;
    }
    config.line.native=native;
    if(native) {
        ImPlot::PlotLine(label,d[0].data(),d[1].data(),int((std::min)(d[0].size(),d[1].size())),config.flags);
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
    ImPlot::PlotLine(label,d[0].data(),d[1].data(),int((std::min)(d[0].size(),d[1].size())),config.flags);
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
    if(!DX::upload(handle,&seg,1)) return false;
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
    Axis x(p.Axes[p.CurrentX]),y(p.Axes[p.CurrentY]);
    bool valid=cache && cache->bytes && cache->dpi==dpi;
    bool changed=!valid || cache->revision!=state.revision ||
                 (config.value.use_count()>1 && !same(cache->data,data));
    if(changed || !(cache->x==x && cache->y==y)) {
        double base=0;
        if(valid && x.sameScale(cache->x) && y.sameScale(cache->y)) {
            auto pos=changed?anchor(cache->data,data):0;
            if(pos<cache->offsets.size()) base=cache->offsets[pos];
        }
        size_t n=(std::min)(data[0].size(),data[1].size());
        if(n>budget/(3*sizeof(double))) return false;
        double pad=16*dpi;
        auto mesh=tessellate(data,[&](double u,double v){return Point{x(u),y(v)};},dpi,base,
            {p.PlotRect.Min.x-pad,p.PlotRect.Min.y-pad},{p.PlotRect.Max.x+pad,p.PlotRect.Max.y+pad});
        size_t bytes=(data[0].size()+data[1].size()+mesh.offsets.size())*sizeof(double)
                    +mesh.segments.size()*sizeof(Segment);
        if(!reserve(bytes,cache.get())) return false;
        Handle handle;
        if(!mesh.segments.empty() && !DX::upload(handle,mesh.segments.data(),mesh.segments.size())) return false;
        if(!cache) {cache=std::make_shared<Cache>(x,y,dpi);entries.push_back(cache);}
        if(changed) cache->data=Data{data[0],data[1]};
        cache->x=x;cache->y=y;cache->dpi=dpi;
        cache->revision=state.revision;cache->bytes=bytes;
        cache->buffer=std::move(handle);cache->offsets=std::move(mesh.offsets);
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
    if(!ok) {state.reason="buffer_error";icons.erase(id);}
    return ok;
#else
    return false;
#endif
}
}
