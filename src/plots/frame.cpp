#include "mvPyUtils.h"
#pragma hdrstop
#include "mvContext.h"
#include "mvPlotting.h"
#include "mvContainers.h"
#include "frame.h"
#include "events.h"
#include <algorithm>
#include <array>
#include <map>
#include <cmath>
#include <limits>
#include <unordered_map>

namespace plots {
namespace {
using Type = mvAppItemType;
using Range = ImPlotRange;
using Knots = std::vector<std::pair<double,double>>;
struct Error {};
[[noreturn]] void error(PyObject* category, const char* text) {
    if (!PyErr_Occurred()) PyErr_SetString(category, text);
    throw Error{};
}
void require(bool valid, const char* why) {
    if (!valid) error(PyExc_ValueError, why);
}
mvAppItem* find(mvUUID id) { return id ? GetItem(*GContext->itemRegistry,id) : nullptr; }
mvAppItem* lookup(PyObject* tag, bool optional=false) {
    if (!(PyUnicode_Check(tag) || (PyLong_Check(tag) && !PyBool_Check(tag))))
        error(PyExc_TypeError,"Expected an integer UUID or string tag");
    if (optional && PyLong_Check(tag) && !PyLong_AsUnsignedLongLong(tag)) return nullptr;
    auto item = find(GetIDFromPyObject(tag));
    if (!item) { PyErr_SetObject(PyExc_KeyError, tag); throw Error{}; }
    return item;
}
double number(PyObject* value) {
    if (PyBool_Check(value)) error(PyExc_TypeError,"Expected a number");
    double x = PyFloat_AsDouble(value);
    if (PyErr_Occurred()) throw Error{};
    require(std::isfinite(x),"Expected a finite number");
    return x;
}
bool series_type(Type t) {
    return (t >= Type::mvLineSeries && t <= Type::mvAreaSeries) || t == Type::mvCustomSeries;
}
struct Slots {
    mvPlotAxis* axes[ImAxis_COUNT]{};
    bool ambiguous[ImAxis_COUNT]{};
    int x=ImAxis_X1, y=ImAxis_Y1;
    explicit Slots(mvAppItem& plot, mvAppItem* parent=nullptr) {
        int next=ImAxis_Y1;
        bool passed=false;
        for (auto& child : plot.childslots[1]) {
            if (child->type != Type::mvPlotAxis) continue;
            auto a = static_cast<mvPlotAxis*>(child.get());
            int slot=a->configData.axis;
            if (slot==ImAxis_Y1) slot=next++;
            if (slot<0 || slot>=ImAxis_COUNT) continue;
            ambiguous[slot] |= axes[slot]!=nullptr;
            axes[slot]=a;
            if (!passed && (a->config.show || a==parent)) {
                if (slot<ImAxis_Y1) x=slot; else y=slot;
            }
            if (a==parent) passed=true;
        }
    }
    int resolve(mvAppItem* a, bool vertical, bool check) const {
        int slot=vertical ? ImAxis_Y1 : ImAxis_X1;
        if (a) {
            for (slot=0;slot<ImAxis_COUNT && axes[slot]!=a;slot++) {}
            require(slot<ImAxis_COUNT && (slot>=ImAxis_Y1)==vertical,"Axis belongs to a different plot or direction");
        }
        require(!ambiguous[slot],"Ambiguous axis slot");
        if (check) require(!axes[slot] || axes[slot]->config.show,"Hidden axis");
        return slot;
    }
    mvUUID id(int slot) const { return axes[slot] ? axes[slot]->uuid : 0; }
};
struct Binding { mvUUID x=0,y=0; };
std::unordered_map<mvUUID,Binding> bindings;
std::unordered_map<mvUUID,bool> aligned;

// Frame records own the knots. No pointer to ImPlot or a live widget escapes the render pass.
struct Axis {
    mvUUID id=0;
    bool enabled=false, invert=false;
    int scale=ImPlotScale_Linear;
    double lo=0,hi=0,p0=0,p1=0,s0=0,s1=0;
    Knots knots;
    double transform(double value, bool inverse) const {
        if (!knots.empty()) {
            auto a=[&](auto& p){return inverse ? p.second : p.first;};
            auto b=[&](auto& p){return inverse ? p.first : p.second;};
            auto it=std::upper_bound(knots.begin(),knots.end(),value,
                [&](double q,const auto& p){return q<a(p);});
            if (it==knots.begin()) ++it;
            if (it==knots.end()) --it;
            auto& prev=*(it-1);
            return b(prev)+(value-a(prev))/(a(*it)-a(prev))*(b(*it)-b(prev));
        }
        if (scale==ImPlotScale_Log10) {
            require(inverse || value>0,"Log10 needs positive values");
            return inverse ? std::pow(10.,value) : std::log10(value);
        }
        if (scale==ImPlotScale_SymLog)
            return inverse ? 2*std::sinh(value/2) : 2*std::asinh(value/2);
        return value;
    }
    double convert(double v,bool inverse) const {
        double r=inverse ? transform(s0+(v-p0)/(p1-p0)*(s1-s0),true)
                         : p0+(transform(v,false)-s0)/(s1-s0)*(p1-p0);
        require(std::isfinite(r) && !(inverse && scale==ImPlotScale_Log10 && r<=0),"Invalid plot coordinate");
        return r;
    }
};
struct Snapshot {
    float dpi=1;
    Axis axes[ImAxis_COUNT];
    ImRect rect,selection;
    ImVec2 mouse;
    mvUUID hovered_axis=0;
    bool hovered=false, selected=false;
};
std::unordered_map<mvUUID,Snapshot> front, back;
int published=0;

// Each link gets one stable scratch pair per member. ImPlot can update them in any draw order.
enum class Bounds { Both, Min, Max };
struct Member {
    mvUUID id;
    Range local{}, scratch{};
    bool known=false, rendered=false, fit=false, gesture=false;
};
struct Link {
    mvUUID id=0, revision=0;
    Bounds bounds=Bounds::Both;
    bool explicit_initial=false, pending=false, conflict=false;
    Range shared{}, request{};
    std::vector<Member> members;
    bool lower() const { return bounds!=Bounds::Max; }
    bool upper() const { return bounds!=Bounds::Min; }
    Range effective(const Member& m, Range r) const {
        return {lower()?r.Min:m.local.Min, upper()?r.Max:m.local.Max};
    }
};
std::map<mvUUID,Link> groups;
std::unordered_map<mvUUID,mvUUID> membership;
Link* group(mvUUID axis) {
    auto i=membership.find(axis);
    return i==membership.end() ? nullptr : &groups.at(i->second);
}
mvPlotAxis& as_axis(mvAppItem* item) {
    require(item && item->type==Type::mvPlotAxis,"Expected a plot axis");
    return static_cast<mvPlotAxis&>(*item);
}
void detach(mvUUID link,mvUUID id) {
    auto it=groups.find(link);
    if (it==groups.end()) return;
    auto& members=it->second.members;
    if (id) {
        membership.erase(id);
        members.erase(std::remove_if(members.begin(),members.end(),[&](const Member& m){return m.id==id;}),members.end());
    }
    if (!id || members.size()<2) {
        for (auto& m:members) membership.erase(m.id);
        groups.erase(it);
    }
}
bool conflict(mvPlotAxis& a, const Link& link) {
    auto& cfg=a.configData;
    int blocked=ImPlotAxisFlags_AutoFit | (link.lower()?ImPlotAxisFlags_LockMin:0) | (link.upper()?ImPlotAxisFlags_LockMax:0);
    if (cfg.setLimits || (cfg.flags & blocked)) return true;
    auto plot=a.info.parentPtr;
    auto sp=plot ? plot->info.parentPtr : nullptr;
    if (!sp || sp->type!=Type::mvSubPlots) return false;
    auto flags=static_cast<mvSubPlots*>(sp)->configData.flags;
    int slot=Slots(*plot).resolve(&a,cfg.axis>=ImAxis_Y1,false);
    return (slot==ImAxis_X1 && (flags&(ImPlotSubplotFlags_LinkAllX|ImPlotSubplotFlags_LinkCols))) ||
           (slot==ImAxis_Y1 && (flags&(ImPlotSubplotFlags_LinkAllY|ImPlotSubplotFlags_LinkRows)));
}

bool legal(const Link& g, Range r, mvUUID changed=0, int kind=0, Range proposed={}) {
    for (auto& m:g.members) {
        auto item=find(m.id);
        if (!item || item->type!=Type::mvPlotAxis) return false;
        auto a=static_cast<mvPlotAxis*>(item);
        auto& c=a->configData;
        auto v=g.effective(m,r);
        if (!(v.Min<v.Max) || !std::isfinite(v.Size())) return false;
        if (c.scale==ImPlotScale_Log10 && v.Min<=0) return false;
        if (c.scale==ImPlotScale_Time && (v.Min<0 || v.Max>IMPLOT_MAX_TIME)) return false;
        if (m.id==changed && kind==1) {
            if (v.Min<proposed.Min || v.Max>proposed.Max) return false;
        } else if (c.setLimitsRange && (v.Min<c.constraints_range.x || v.Max>c.constraints_range.y)) return false;
        if (m.id==changed && kind==2) {
            if (v.Size()<proposed.Min || v.Size()>proposed.Max) return false;
        } else if (c.setZoomRange && (v.Size()<c.zoom_range.x || v.Size()>c.zoom_range.y)) return false;
        auto plot=static_cast<mvPlot*>(a->info.parentPtr);
        if (plot && (plot->configData._flags&ImPlotFlags_Equal) && m.known &&
            std::abs(v.Size()-m.local.Size())>std::abs(v.Size())*1e-12) return false;
    }
    return true;
}

void commit(Link& g, Range value) {
    if (g.revision && (!g.lower() || value.Min==g.shared.Min) && (!g.upper() || value.Max==g.shared.Max)) return;
    g.shared=value;
    g.revision++;
    g.conflict=false;
}
void initialize(Link& g) {
    if (g.revision) return;
    if (!g.explicit_initial && !g.members.front().known) return;
    if (g.bounds!=Bounds::Both)
        for (auto& m:g.members) if (!m.known) return;
    Range candidate=g.explicit_initial ? g.request : g.members.front().local;
    if (legal(g,candidate)) commit(g,candidate);
    else g.conflict=true;
}
void reconcile(Link& g) {
    if (!g.revision) initialize(g);
    else if (g.pending) {
        if (legal(g,g.request)) commit(g,g.request);
        g.pending=false;
    } else {
        const Member* winner=nullptr;
        for (auto& m:g.members) {
            if (!m.rendered || (!m.gesture && !m.fit)) continue;
            if (!winner || (m.gesture && !winner->gesture) ||
                (m.gesture==winner->gesture && m.id<winner->id)) winner=&m;
        }
        if (winner) {
            Range candidate=winner->scratch;
            if (!legal(g,candidate)) {
                // All linear constraints are convex. Stop at the boundary along the gesture.
                double low=0, high=1;
                for (int i=0;i<53;i++) {
                    double t=(low+high)*.5;
                    Range test{g.shared.Min+t*(candidate.Min-g.shared.Min),g.shared.Max+t*(candidate.Max-g.shared.Max)};
                    if (legal(g,test)) low=t; else high=t;
                }
                candidate={g.shared.Min+low*(candidate.Min-g.shared.Min),g.shared.Max+low*(candidate.Max-g.shared.Max)};
            }
            if (legal(g,candidate)) commit(g,candidate);
        }
    }
    for (auto& m:g.members) m.rendered=m.fit=m.gesture=false;
}
PyObject* optional_id(mvUUID id) { return id ? PyLong_FromUnsignedLongLong(id) : GetPyNone(); }
} // namespace


bool linked(mvUUID axis) { return group(axis)!=nullptr; }

void setup_link(mvPlotAxis& axis) {
    auto g=group(axis.uuid);
    if (!g || !g->revision) return;
    for (auto& m:g->members) if (m.id==axis.uuid) {
        m.scratch=g->pending ? g->request : g->shared;
        auto& current=ImPlot::GetCurrentContext()->CurrentPlot->Axes[axis.configData.axis];
        if ((g->lower() && current.Range.Min!=m.scratch.Min) || (g->upper() && current.Range.Max!=m.scratch.Max))
            events_limits(axis.uuid,g->pending?"api":"link");
        ImPlot::SetupAxisLinks(axis.configData.axis,g->lower()?&m.scratch.Min:nullptr,g->upper()?&m.scratch.Max:nullptr);
        // Initial auto-fit would replace the agreed range at EndPlot.
        if (!m.known && !axis.configData.requestedFit) current.FitThisFrame=false;
        return;
    }
}

void alignment_config(mvAppItem& item, PyObject* result) {
    auto it=aligned.find(item.uuid);
    if (it!=aligned.end()) PyDict_SetItemString(result,"vertical",it->second?Py_True:Py_False);
}

void capture(mvAppItem& item) {
    auto& plot=*ImPlot::GetCurrentContext()->CurrentPlot;
    auto& s=back[item.uuid];
    Slots slots(item);
    s.rect=plot.PlotRect;
    s.dpi=Lines::frameDpi();
    s.hovered=ImPlot::IsPlotHovered();
    s.mouse=ImGui::GetMousePos();
    s.selected=ImPlot::IsPlotSelected();
    if (s.selected) {
        s.selection=plot.SelectRect;
        s.selection.Translate(s.rect.Min);
        s.selected=s.selection.GetWidth()>0 && s.selection.GetHeight()>0;
    }
    for (int i=0;i<ImAxis_COUNT;i++) {
        auto& native=plot.Axes[i];
        auto a=slots.axes[i];
        if (!native.Enabled || slots.ambiguous[i] || (a && !a->config.show)) continue;
        auto& out=s.axes[i];
        out.id=slots.id(i);
        out.enabled=true;
        out.invert=native.IsInverted();
        out.scale=a?a->configData.scale:ImPlotScale_Linear;
        out.lo=native.Range.Min; out.hi=native.Range.Max;
        out.s0=native.ScaleMin; out.s1=native.ScaleMax;
        out.p0=native.PixelMin; out.p1=native.PixelMax;
        if (!a) continue;
        out.knots=a->configData.knots;
        if (native.Hovered && native.HoverRect.Contains(s.mouse)) s.hovered_axis=a->uuid;
        if (auto g=group(a->uuid)) {
            int blocked=ImPlotAxisFlags_AutoFit | (g->lower()?ImPlotAxisFlags_LockMin:0) | (g->upper()?ImPlotAxisFlags_LockMax:0);
            native.Flags &= ~blocked;
            a->configData.flags &= ~blocked;
            for (auto& m:g->members) if (m.id==a->uuid) {
                m.rendered=m.known=true;
                m.local=native.Range;
                m.fit=native.FitThisFrame || a->configData.requestedFit;
                m.gesture=g->revision && !g->pending &&
                    ((g->lower() && out.lo!=g->shared.Min) || (g->upper() && out.hi!=g->shared.Max));
                break;
            }
        }
        a->configData.requestedFit=false;
    }
}

void publish(int frame) {
    for (auto& entry:groups) reconcile(entry.second);
    front.swap(back);
    back.clear();
    published=frame;
}
void reset() {
    front.clear(); back.clear(); bindings.clear(); aligned.clear();
    groups.clear(); membership.clear(); published=0;
}
void deleted(mvAppItem* item) {
    if (!item->uuid) return;
    mvUUID id=item->uuid;
    if (item->type==Type::mvPlotAxis) {
        if (auto g=group(id)) detach(g->id,id);
        for (auto& kv:bindings) {
            if (kv.second.x==id) kv.second.x=0;
            if (kv.second.y==id) kv.second.y=0;
        }
        for (auto& kv:front) for (auto& a:kv.second.axes) if (a.id==id) a.enabled=false;
    } else if (item->type==Type::mvPlot) {
        front.erase(id); back.erase(id);
    } else if (item->type==Type::mvGroup) aligned.erase(id);
    else if (series_type(item->type)) bindings.erase(id);
}
void draw_series(mvAppItem& item, ImDrawList* dl) {
    auto& plot=*ImPlot::GetCurrentContext()->CurrentPlot;
    struct Restore {
        ImAxis x,y;
        bool active=false;
        ~Restore() { if (active) ImPlot::SetAxes(x,y); }
    } restore{plot.CurrentX,plot.CurrentY};
    auto it=bindings.find(item.uuid);
    if (it!=bindings.end()) {
        if (!item.info.parentPtr) return;
        auto plotItem=item.info.parentPtr->info.parentPtr;
        if (!plotItem) return;
        Slots slots(*plotItem);
        int x=ImAxis_X1,y=ImAxis_Y1;
        for (int i=0;i<ImAxis_COUNT;i++) {
            if (it->second.x && slots.id(i)==it->second.x) x=i;
            if (it->second.y && slots.id(i)==it->second.y) y=i;
        }
        for (int i : {x,y}) if (!plot.Axes[i].Enabled || slots.ambiguous[i] || (slots.axes[i] && !slots.axes[i]->config.show)) return;
        ImPlot::SetAxes(x,y);
        restore.active=true;
    }
    if (!series_type(item.type) && item.type!=Type::mvDummySeries) {
        item.draw(dl,plot.PlotRect.Min.x,plot.PlotRect.Min.y);
        return;
    }
    if (events_before_series(item)) {
        item.draw(dl,plot.PlotRect.Min.x,plot.PlotRect.Min.y);
        events_after_series(item);
    }
}
bool draw_aligned(mvAppItem& groupItem, ImDrawList* dl) {
    auto it=aligned.find(groupItem.uuid);
    if (it==aligned.end()) return false;
    bool vertical=it->second;
    ScopedID id(groupItem.uuid);
    if (!ImPlot::BeginAlignedPlots("##panels",vertical)) return true;
    const auto avail=ImGui::GetContentRegionAvail();
    bool first=true;
    for (auto& child:groupItem.childslots[1]) {
        if (!child->config.show || child->type!=Type::mvPlot) continue;
        if (!first && !vertical) ImGui::SameLine();
        first=false;
        auto& dimension=vertical ? child->config.width : child->config.height;
        auto original=dimension;
        dimension=std::max(1,int(vertical?avail.x:avail.y));
        child->draw(dl,ImGui::GetCursorPosX(),ImGui::GetCursorPosY());
        dimension=original;
    }
    ImPlot::EndAlignedPlots();
    return true;
}
bool validate_parent(mvAppItemType type, mvUUID parent) {
    auto& stack=mvItemRegistry::threadContext.containers;
    if (!parent && !stack.empty()) parent=stack.top()->uuid;
    if (aligned.count(parent) && type!=Type::mvPlot) {
        PyErr_SetString(PyExc_ValueError,"Only plots can be added to aligned_plots");
        return false;
    }
    return true;
}
bool validate(mvAppItem& item,PyObject* kw) {
    if (!kw) return true;
    auto on=[&](const char* k) { auto p=PyDict_GetItemString(kw,k); return p && PyObject_IsTrue(p)>0; };
    if (item.type==Type::mvPlotAxis) {
        auto& c=static_cast<mvPlotAxis&>(item).configData;
        auto v=PyDict_GetItemString(kw,"scale");
        int scale=v?int(PyLong_AsLong(v)):c.scale;
        if (on("time")) scale=ImPlotScale_Time;
        if (on("log_scale")) scale=ImPlotScale_Log10;
        auto g=group(item.uuid);
        if (scale<0 || scale>ImPlotScale_SymLog || (scale==ImPlotScale_Time && c.axis>=ImAxis_Y1) ||
            (!c.knots.empty() && scale!=ImPlotScale_Linear) ||
            (g && (scale!=c.scale || on("auto_fit") || (g->lower() && on("lock_min")) || (g->upper() && on("lock_max"))))) {
            PyErr_SetString(PyExc_ValueError,"Incompatible scale, lock or automatic fit");
            return false;
        }
    }
    if (item.type==Type::mvSubPlots || item.type==Type::mvPlot) {
        for (auto& kv:membership) {
            auto candidate=find(kv.first);
            if (!candidate || candidate->type!=Type::mvPlotAxis || !candidate->info.parentPtr) continue;
            auto a=static_cast<mvPlotAxis*>(candidate);
            auto p=a->info.parentPtr;
            if ((p==&item && on("equal_aspects")) || (p->info.parentPtr==&item &&
                ((a->configData.axis==ImAxis_X1 && (on("link_all_x")||on("link_columns"))) ||
                 (a->configData.axis==ImAxis_Y1 && (on("link_all_y")||on("link_rows")))))) {
                PyErr_SetString(PyExc_ValueError,"Layout would override linked limits"); return false;
            }
        }
    }
    return !PyErr_Occurred();
}
bool validate_limits(mvPlotAxis& axis,double lo,double hi,int kind) {
    auto g=group(axis.uuid);
    if (g && (kind==0 || !std::isfinite(lo) || !std::isfinite(hi) || !(lo<hi) ||
        (g->revision && (!legal(*g,g->shared,axis.uuid,kind,{lo,hi}) ||
            (g->pending && !legal(*g,g->request,axis.uuid,kind,{lo,hi})))))) {
        PyErr_SetString(PyExc_ValueError,"Limits conflict with axis link");
        return false;
    }
    if (kind==0) events_limits(axis.uuid,"api");
    return true;
}


PyObject* frame_command(const char* operation, PyObject* args) {
    if (!GContext) return PyErr_Format(PyExc_RuntimeError,"No Dear PyGui context");
    try {
        std::string op(operation);
        auto arg=[&](int i) {
            if (i>=PyTuple_GET_SIZE(args)) error(PyExc_TypeError,"Missing argument");
            return PyTuple_GET_ITEM(args,i);
        };
        // __float__ can call back into Python, remove a plot or unlink axes.
        // Convert user objects before acquiring any references into the maps.
        double u0=0, u1=0;
        if (op=="pixels" || op=="data") {
            u0=number(arg(4)); u1=number(arg(5));
        } else if (op=="limits") {
            u0=number(arg(1)); u1=number(arg(2));
        } else if (op=="link" && arg(2)!=Py_None) {
            u0=number(arg(2)); u1=number(arg(3));
        }
        if (!GContext) return PyErr_Format(PyExc_RuntimeError,"No Dear PyGui context");
        mvPySafeLockGuard lock(GContext->mutex);
        if (op=="aligned_parent") {
            auto& stack=mvItemRegistry::threadContext.containers;
            auto p=lookup(arg(0),true);
            if (!p && !stack.empty()) p=stack.top().get();
            for (;p;p=p->info.parentPtr)
                require(!aligned.count(p->uuid) && p->type!=Type::mvSubPlots,"Cannot nest aligned plots or subplots");
            return GetPyNone();
        }
        if (op=="link") {
            auto list=arg(0);
            if (!PyTuple_Check(list)) error(PyExc_TypeError,"Expected tuple of axes");
            auto mode=PyUnicode_AsUTF8(arg(1));
            if (!mode) throw Error{};
            Link g;
            if (!strcmp(mode,"min")) g.bounds=Bounds::Min;
            else if (!strcmp(mode,"max")) g.bounds=Bounds::Max;
            else require(!strcmp(mode,"both"),"Unknown bounds");
            require(PyTuple_GET_SIZE(list)>=2,"At least two axes are required");
            mvPlotAxis* first=nullptr;
            for (Py_ssize_t i=0;i<PyTuple_GET_SIZE(list);i++) {
                auto& a=as_axis(lookup(PyTuple_GET_ITEM(list,i)));
                require(!group(a.uuid) && !conflict(a,g),"Axis is fixed, locked, auto-fit or already linked");
                for (auto& m:g.members) require(m.id!=a.uuid,"Duplicate axis");
                if (!first) first=&a;
                auto& c=a.configData; auto& f=first->configData;
                require((c.axis>=ImAxis_Y1)==(f.axis>=ImAxis_Y1) && c.scale==f.scale && c.knots==f.knots,"Incompatible axes");
                Member m{a.uuid};
                auto parent=a.info.parentPtr;
                require(parent && parent->type==Type::mvPlot,"Missing plot");
                auto pos=front.find(parent->uuid);
                if (pos!=front.end()) for (auto& axis:pos->second.axes) if (axis.enabled && axis.id==a.uuid) {
                    m.local={axis.lo,axis.hi};
                    m.known=true;
                }
                g.members.push_back(m);
            }
            if (arg(2)!=Py_None) {
                g.explicit_initial=true;
                g.request={u0,u1};
                require(g.request.Min<g.request.Max,"Invalid initial limits");
            }
            initialize(g);
            require(!g.conflict,"Empty intersection of allowed limits");
            g.id=GenerateUUID();
            auto id=g.id;
            groups.emplace(id,std::move(g));
            try { for (auto& m:groups.at(id).members) membership[m.id]=id; }
            catch (...) { detach(id,0); throw; }
            return PyLong_FromUnsignedLongLong(id);
        }
        if (op=="unlink" || op=="limits") {
            if (!PyLong_Check(arg(0)) || PyBool_Check(arg(0))) error(PyExc_TypeError,"Expected numeric link ID");
            mvUUID id=PyLong_AsUnsignedLongLong(arg(0));
            if (PyErr_Occurred()) { PyErr_Clear(); error(PyExc_KeyError,"No such axis link"); }
            if (!groups.count(id)) error(PyExc_KeyError,"No such axis link");
            auto& g=groups.at(id);
            if (op=="unlink") {
                auto a=lookup(arg(1),true);
                require(!a || group(a->uuid)==&g,"Axis not in link");
                detach(id,a?a->uuid:0);
            } else {
                if (!g.revision) error(PyExc_RuntimeError,"Axis link is not ready");
                Range r{u0,u1};
                require(r.Min<r.Max && legal(g,r),"Invalid linked limits");
                g.request=r;
                g.pending=true;
            }
            return GetPyNone();
        }
        auto item=lookup(arg(0));
        if (op=="align") {
            require(item->type==Type::mvGroup,"Expected group");
            aligned[item->uuid]=arg(1)==Py_True;
            return GetPyNone();
        }
        if (op=="alignment") {
            auto it=aligned.find(item->uuid);
            return it==aligned.end()?GetPyNone():PyBool_FromLong(it->second);
        }
        if (op=="link_info" || op=="knots") {
            auto& a=as_axis(item);
            auto g=group(a.uuid);
            if (!g) return GetPyNone();
            if (op=="knots") {
                auto& k=a.configData.knots;
                auto t=PyTuple_New(k.size());
                if (!t) return nullptr;
                for (size_t i=0;i<k.size();i++) {
                    auto pair=Py_BuildValue("(dd)",k[i].first,k[i].second);
                    if (!pair) { Py_DECREF(t); return nullptr; }
                    PyTuple_SET_ITEM(t,i,pair);
                }
                return t;
            }
            if (g->conflict) error(PyExc_RuntimeError,"Pending initial limits conflict with local axis ranges");
            auto ids=PyTuple_New(g->members.size());
            if (!ids) return nullptr;
            for (size_t i=0;i<g->members.size();i++) {
                auto id=PyLong_FromUnsignedLongLong(g->members[i].id);
                if (!id) { Py_DECREF(ids); return nullptr; }
                PyTuple_SET_ITEM(ids,i,id);
            }
            PyObject* limits=g->revision ? Py_BuildValue("(NN)",g->lower()?PyFloat_FromDouble(g->shared.Min):GetPyNone(),
                g->upper()?PyFloat_FromDouble(g->shared.Max):GetPyNone()) : GetPyNone();
            return Py_BuildValue("{s:K,s:N,s:s,s:N,s:K}","id",g->id,"axes",ids,"bounds",
                !g->lower()?"max":!g->upper()?"min":"both","limits",limits,"revision",g->revision);
        }
        if (op=="set_axes" || op=="get_axes") {
            auto parent=item->info.parentPtr;
            require(series_type(item->type) && parent && parent->type==Type::mvPlotAxis && parent->info.parentPtr,"Expected a plot series");
            Slots slots(*parent->info.parentPtr,parent);
            if (op=="set_axes") {
                auto x=lookup(arg(1),true), y=lookup(arg(2),true);
                slots.resolve(x,false,true); slots.resolve(y,true,true);
                bindings[item->uuid]={x?x->uuid:0,y?y->uuid:0};
                return GetPyNone();
            }
            auto it=bindings.find(item->uuid);
            int x=slots.x,y=slots.y;
            if (it!=bindings.end()) {
                x=slots.resolve(find(it->second.x),false,false);
                y=slots.resolve(find(it->second.y),true,false);
            }
            return Py_BuildValue("(KK)",slots.id(x),slots.id(y));
        }
        require(item->type==Type::mvPlot,"Expected a plot");
        Slots slots(*item);
        int xi=slots.resolve(lookup(arg(1),true),false,false);
        int yi=slots.resolve(lookup(arg(2),true),true,false);
        auto it=front.find(item->uuid);
        const Snapshot* s=it==front.end()?nullptr:&it->second;
        if (s && (!s->axes[xi].enabled || !s->axes[yi].enabled ||
            s->axes[xi].id!=slots.id(xi) || s->axes[yi].id!=slots.id(yi))) s=nullptr;
        if (arg(3)!=Py_None) {
            long frame=PyLong_AsLong(arg(3));
            if (PyErr_Occurred()) throw Error{};
            if (!s || frame!=published) error(PyExc_RuntimeError,"Plot frame is unavailable");
        }
        if (!s) return GetPyNone();
        auto& x=s->axes[xi]; auto& y=s->axes[yi];
        auto& r=s->rect;
        if (op=="pixels" || op=="data") {
            bool inverse=op=="data";
            double a=u0, b=u1;
            double u=x.convert(a,inverse), v=y.convert(b,inverse);
            double px=inverse?a:u,py=inverse?b:v;
            if (arg(6)==Py_True && (px<r.Min.x || px>r.Max.x || py<r.Min.y || py>r.Max.y)) return GetPyNone();
            return Py_BuildValue("(dd)",u,v);
        }
        require(op=="snapshot","Unknown plot command");
        PyObject* selection=nullptr;
        if (s->selected) {
            double a=x.convert(s->selection.Min.x,true), b=x.convert(s->selection.Max.x,true);
            double c=y.convert(s->selection.Min.y,true), d=y.convert(s->selection.Max.y,true);
            selection=Py_BuildValue("(dddd)",std::min(a,b),std::min(c,d),std::max(a,b),std::max(c,d));
        }
        return Py_BuildValue("{s:d,s:i,s:K,s:K,s:K,s:(dddd),s:(dd),s:(dd),s:O,s:O,s:O,s:N,s:N,s:N,s:N,s:N}",
            "dpi_scale",double(s->dpi),
            "frame",published,"plot",item->uuid,"x_axis",x.id,"y_axis",y.id,
            "rect",r.Min.x,r.Min.y,r.Max.x,r.Max.y,"x_limits",x.lo,x.hi,"y_limits",y.lo,y.hi,
            "x_inverted",x.invert?Py_True:Py_False,"y_inverted",y.invert?Py_True:Py_False,
            "hovered",s->hovered?Py_True:Py_False,"hovered_axis",optional_id(s->hovered_axis),
            "hovered_series",optional_id(events_hovered_series(item->uuid)),
            "mouse_px",s->hovered?Py_BuildValue("(dd)",s->mouse.x,s->mouse.y):GetPyNone(),
            "mouse_data",s->hovered?Py_BuildValue("(dd)",x.convert(s->mouse.x,true),y.convert(s->mouse.y,true)):GetPyNone(),
            "selection",selection?selection:GetPyNone());
    } catch (const Error&) { return nullptr; }
}
} // namespace plots
