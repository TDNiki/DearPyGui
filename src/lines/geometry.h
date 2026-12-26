#pragma once
#include <algorithm>
#include <cmath>
#include <vector>

namespace Lines {
using Data = std::vector<std::vector<double>>;
struct Point { double x, y; };
struct Segment {
    float x, y, dx, dy; // physical pixels
    float start, flags; // logical distance modulo lcm(12,6,18,22)
};
enum Flags { First=1, Last=2, Peak=4, Single=8 };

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

struct Mesh {
    std::vector<Segment> segments;
    std::vector<double> offsets;
    double initial=0;
};

// Transform before clipping. Clip only very long spans to the expanded
// viewport, retaining the distance from the *original* endpoint.
template<class Transform>
Mesh tessellate(const Data& data, Transform project, double dpi, double initial,
                Point lo, Point hi) {
    Mesh mesh;
    mesh.initial=initial;
    const size_t n=(std::min)(data[0].size(),data[1].size());
    mesh.offsets.resize(n);
    mesh.segments.reserve(n);
    struct Vertex { Point p; double s; bool peak=false; };
    std::vector<Vertex> run;
    auto flush=[&]() {
        if(run.empty()) return;
        for(size_t a=0,b;a<run.size();a=b) {
            b=a+1;
            while(b<run.size() && run[b].p.y==run[a].p.y) ++b;
            if(a && b<run.size()) {
                double l=run[a].p.y-run[a-1].p.y, r=run[a].p.y-run[b].p.y;
                if((std::min)(l,r)>=3*dpi || (std::max)(l,r)<=-3*dpi)
                    run[a].peak=run[b-1].peak=true;
            }
        }
        if(run.size()==1)
            mesh.segments.push_back({float(run[0].p.x),float(run[0].p.y),0,0,0,Single});
        for(size_t i=1;i<run.size();++i) {
            auto a=run[i-1], b=run[i];
            double dx=b.p.x-a.p.x,dy=b.p.y-a.p.y,len=std::hypot(dx,dy);
            if(!(len>0) || !std::isfinite(len)) continue;
            double begin=0,end=1;
            auto cut=[&](double v,double delta,double low,double high) {
                if(delta==0) return v>=low && v<=high;
                double u=(low-v)/delta,w=(high-v)/delta;
                begin=(std::max)(begin,(std::min)(u,w));
                end=(std::min)(end,(std::max)(u,w));
                return begin<end;
            };
            if(!cut(a.p.x,dx,lo.x,hi.x) || !cut(a.p.y,dy,lo.y,hi.y)) continue;
            // Keep each interpolated distance small, independent of total length.
            for(double t=begin;t<end;) {
                double u=(std::min)(end,t+4096*dpi/len);
                if(u<=t) break;
                int flags=(i==1 && t==0 ? First:0) | (i+1==run.size() && u==1 ? Last:0)
                          | (a.peak && t==0 ? Peak:0);
                mesh.segments.push_back({float(a.p.x+t*dx),float(a.p.y+t*dy),
                    float((u-t)*dx),float((u-t)*dy),float(std::fmod(a.s+t*len/dpi,396.0)),float(flags)});
                t=u;
            }
        }
        run.clear();
    };
    double s=initial;
    for(size_t i=0;i<n;++i) {
        double x=data[0][i], y=data[1][i];
        Point p=std::isfinite(x)&&std::isfinite(y) ? project(x,y) : Point{NAN,NAN};
        if(!std::isfinite(p.x) || !std::isfinite(p.y)) {flush();s=0;continue;}
        if(!run.empty()) {
            auto q=run.back().p;
            double step=std::hypot(p.x-q.x,p.y-q.y);
            if(step==0) {mesh.offsets[i]=s;continue;}
            if(!std::isfinite(step)) {flush();s=0;}
            else s=std::fmod(s+step/dpi,396.0);
        }
        mesh.offsets[i]=s;
        run.push_back({p,s});
    }
    flush();
    return mesh;
}
}
