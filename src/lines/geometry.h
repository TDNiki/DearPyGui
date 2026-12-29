#pragma once
#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>
#include <vector>

namespace Lines {
using Data = std::vector<std::vector<double>>;
struct Point { double x, y; };

// Immutable view into the producer's ring. The optional X array is omitted for
// a uniform grid. Logical indices work across a physical wrap in either case.
struct Trace {
    const double *x, *y;
    size_t capacity, count;
    unsigned long long first, revision, generation;
    size_t channel;
    double origin, step;
    const unsigned long long* writes=nullptr;
    struct Column {
        const Trace& owner;
        const double* samples;
        size_t size() const { return owner.count; }
        double operator[](size_t i) const {
            const auto index=owner.first+i;
            return samples ? samples[index%owner.capacity] : owner.origin+double(index)*owner.step;
        }
    };
    Column operator[](size_t c) const { return {*this,c ? y : x}; }
    // Equal values and repeating patterns cannot identify retained samples.
    // Return a sentinel outside the cached array when there is no overlap.
    size_t anchorIndex(unsigned long long oldFirst,size_t oldCount) const {
        if(first<oldFirst || first-oldFirst>=oldCount || count==0) return oldCount;
        return size_t(first-oldFirst);
    }
};
struct Segment {
    float x, y, dx, dy; // physical pixels
    float start, flags; // logical distance modulo lcm(12,6,18,22)
};
enum Flags { First=1, Last=2, Peak=4, Single=8 };

struct AxisSpan {
    double min, max, first, last;
    double scale() const { return (last-first)/(max-min); }

    bool preservesPhase(const AxisSpan& old, bool linear) const {
        const double current=scale(), previous=old.scale();
        if(!std::isfinite(current) || !std::isfinite(previous) || current==0) return false;
        if(std::abs(current-previous)<=4*std::numeric_limits<double>::epsilon()*std::abs(current)) return true;

        // A translation may perturb the measured span through cancellation.
        // Only use the former float tolerance for genuinely float-valued ends.
        if(!linear || last-first!=old.last-old.first ||
           !((min>old.min && max>old.max) || (min<old.min && max<old.max))) return false;
        const double error=std::abs((max-min)-(old.max-old.min));
        auto ulp=[](double v) { return std::abs(std::nextafter(v,0.)-v); };
        double rounding=0.5*(ulp(min)+ulp(max)+ulp(old.min)+ulp(old.max));
        if(min==float(min) && max==float(max) && old.min==float(old.min) && old.max==float(old.max))
            rounding=0.5*std::numeric_limits<float>::epsilon()*
                (std::abs(min)+std::abs(max)+std::abs(old.min)+std::abs(old.max));
        // Bound the uncertainty in screen space too, even for large timestamps.
        return error<=rounding && error*std::abs(current)<=0.25;
    }
};

// Longest suffix/prefix match and its proper borders, in linear time.
// A repeated, constant prefix cannot anchor a scrolling trace.
inline size_t anchor(const Data& old, const Data& next) {
    if (old.size()<2 || next.size()<2) return 0;
    size_t n=(std::min)(old[0].size(),old[1].size()), m=(std::min)(next[0].size(),next[1].size());
    if (n<2 || m<2) return n;
    auto eq=[&](const Data& d,size_t i,size_t j) {
        return d[0][i]==next[0][j] && d[1][i]==next[1][j] &&
               std::isfinite(next[0][j]) && std::isfinite(next[1][j]);
    };
    if (n<=m) {
        size_t i=0;
        while(i<n && eq(old,i,i)) ++i;
        if(i==n) return 0;
    }
    // On a time series the first retained X normally occurs exactly once.
    // Validate the entire overlap, including Y. A repeated X still needs KMP.
    const auto first=old[0].begin();
    const auto hit=std::find(first+(n>m?n-m:0),first+n,next[0][0]);
    if(hit==first+n) return n;
    const size_t start=size_t(hit-first);
    if(n-start>=2 && next[0][1]!=next[0][0]) {
        size_t j=0;
        while(j<n-start && eq(old,start+j,j) && (!j || next[0][j]!=next[0][0])) ++j;
        if(j==n-start) return start;
    }
    size_t distinct=1;
    while(distinct<m && eq(next,distinct,0)) ++distinct;
    std::vector<size_t> border(m);
    auto step=[&](const Data& d,size_t i,size_t k) {
        while(k && (k==m || !eq(d,i,k))) k=border[k-1];
        return k+size_t(eq(d,i,k));
    };
    for(size_t i=1;i<m;++i) border[i]=step(next,i,border[i-1]);
    size_t k=0;
    for(size_t i=0;i<n;++i) k=step(old,i,k);
    return k>distinct && border[k-1]<=distinct ? n-k : n;
}

constexpr size_t noSegment=size_t(-1);

// Before closing a run, the outgoing edge can still change its last cap and
// the peak flag at the start of a plateau. Keep the two possible splice points
// for a ring append or replacement, including the state before those changes.
struct MeshCursor {
    Point last{};
    double phase=0, rise=0;
    size_t count=0, plateau=noSegment, segments=0, stop=0;
    bool tail=false, flat=false;
};

struct Mesh {
    std::vector<Segment> segments;
    std::vector<double> offsets;
    double initial=0;
    MeshCursor cursors[2];
};

struct Workspace { Mesh mesh; };

inline double spanLength(double dx,double dy) {
    const double squared=dx*dx+dy*dy;
    if(squared>=1.e-280 && std::isfinite(squared)) return std::sqrt(squared);
    return std::hypot(dx,dy); // subnormal or potentially overflowing components
}

// A span crossing the clip margin or longer than a shader block. Return
// which original endpoints were emitted so caps and plateaus stay correct.
inline void clipSpan(std::vector<Segment>& out, Point a, Point b, double dx, double dy,
                     double length, double phase, double dpi, Point lo, Point hi,
                     int flags, size_t& head, bool& tail) {
    head=noSegment;
    tail=false;
    if((a.x<lo.x && b.x<lo.x) || (a.x>hi.x && b.x>hi.x) ||
       (a.y<lo.y && b.y<lo.y) || (a.y>hi.y && b.y>hi.y)) return;
    double begin=0,end=1;
    auto cut=[&](double v,double delta,double low,double high) {
        if(delta==0) return v>=low && v<=high;
        const double u=(low-v)/delta,w=(high-v)/delta;
        begin=(std::max)(begin,(std::min)(u,w));
        end=(std::min)(end,(std::max)(u,w));
        return begin<end;
    };
    if(!cut(a.x,dx,lo.x,hi.x) || !cut(a.y,dy,lo.y,hi.y)) return;
    for(double t=begin;t<end;) {
        const double u=(std::min)(end,t+4096*dpi/length);
        if(u<=t) break;
        if(t==0) head=out.size();
        tail=u==1;
        out.push_back({float(a.x+t*dx),float(a.y+t*dy),float((u-t)*dx),float((u-t)*dy),
                       float(std::fmod(phase+t*length/dpi,396.)),float(t==0?flags:0)});
        t=u;
    }
}

// Full and incremental builds use the same clipping, peak and arc-length rules.
// record() receives each valid input vertex, even if it emits no segment.
template<class Samples,class Transform,class Record>
void tessellateRange(Mesh& mesh,const Samples& data,Transform project,double dpi,
                     MeshCursor cursor,Point lo,Point hi,
                     const std::vector<double>* phases,Record record) {
    auto& out=mesh.segments;
    const size_t n=(std::min)(data[0].size(),data[1].size());
    mesh.offsets.resize(n);
    auto& last=cursor.last;
    double& s=cursor.phase;
    double& rise=cursor.rise;
    size_t& count=cursor.count;
    size_t& plateau=cursor.plateau;
    bool& tail=cursor.tail;
    bool& flat=cursor.flat;
    auto finish=[&]() {
        if(count==1) out.push_back({float(last.x),float(last.y),0,0,0,Single});
        else if(count && tail) out.back().flags=float(int(out.back().flags)|Last);
        count=0; tail=flat=false; rise=s=0;
    };
    auto advance=[&](size_t i) {
        const double x=data[0][i], y=data[1][i];
        const Point p=std::isfinite(x)&&std::isfinite(y)?project(x,y):Point{NAN,NAN};
        if(!std::isfinite(p.x) || !std::isfinite(p.y)) {
            finish(); mesh.offsets[i]=0; return;
        }
        if(count) {
            const double dx=p.x-last.x, dy=p.y-last.y, length=spanLength(dx,dy);
            if(length==0) {mesh.offsets[i]=s;record(i,false,0.);return;}
            if(!std::isfinite(length)) finish();
            else {
                // A local extremum is known only when its outgoing slope is
                // known. For flat tops mark the first and last vertex.
                const bool peak=(rise>=3*dpi && dy<=-3*dpi) || (rise<=-3*dpi && dy>=3*dpi);
                if(peak && flat && plateau!=noSegment)
                    out[plateau].flags=float(int(out[plateau].flags)|Peak);
                const int flags=(count==1?First:0)|(peak?Peak:0);
                size_t head=out.size();
                if(last.x>=lo.x && last.x<=hi.x && p.x>=lo.x && p.x<=hi.x &&
                   last.y>=lo.y && last.y<=hi.y && p.y>=lo.y && p.y<=hi.y && length<=4096*dpi) {
                    out.push_back({float(last.x),float(last.y),float(dx),float(dy),float(s),float(flags)});
                    tail=true;
                } else clipSpan(out,last,p,dx,dy,length,s,dpi,lo,hi,flags,head,tail);
                if(dy==0) {
                    if(!flat) plateau=head;
                    flat=true;
                } else {flat=false;rise=dy;}
                const double distance=length/dpi;
                record(i,false,distance);
                s+=distance;
                if(s>=396.) s=s<792.?s-396.:std::fmod(s,396.);
            }
        }
        if(!count) {
            if(phases) s=(*phases)[i];
            record(i,true,0.);
        }
        mesh.offsets[i]=s;
        ++count;
        last=p;
    };
    size_t i=cursor.stop;
    const bool checkpoint=phases || i;
    const size_t firstCheckpoint=checkpoint ? n-(std::min)(n,size_t(2)) : n;
    for(;i<firstCheckpoint;++i) advance(i);
    for(;i<n;++i) {
        advance(i);
        cursor.segments=out.size();
        cursor.stop=i+1;
        mesh.cursors[cursor.stop%2]=cursor;
    }
    finish();
}

// In legacy mode a gap resets the phase to zero. With per-run phases the
// caller supplies the geometric offset at each run's first valid vertex.
template<class Samples,class Transform>
void tessellateInto(Workspace& work,const Samples& data,Transform project,double dpi,
                    double initial,Point lo,Point hi,const std::vector<double>* phases=nullptr) {
    auto& mesh=work.mesh;
    mesh.segments.clear();
    mesh.segments.reserve((std::min)(data[0].size(),data[1].size()));
    mesh.initial=initial;
    mesh.cursors[0].stop=mesh.cursors[1].stop=0;
    MeshCursor cursor;
    cursor.phase=initial;
    tessellateRange(mesh,data,project,dpi,cursor,lo,hi,phases,[](size_t,bool,double){});
}

template<class Transform>
Mesh tessellate(const Data& data,Transform project,double dpi,double initial,Point lo,Point hi) {
    Workspace work;
    tessellateInto(work,data,project,dpi,initial,lo,hi);
    return std::move(work.mesh);
}
}
