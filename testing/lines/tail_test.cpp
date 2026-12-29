// DPG-PLOT-03 T21. Compare a resumed mesh to a complete rebuild, including
// off-screen lengths, diagnostic history and flags on the old prefix.
#include "../../src/lines/tail.h"
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <random>

using namespace Lines;

// Keep checks enabled in release builds. Never open a CRT assertion or
// Windows Error Reporting dialog on a developer's desktop or in CI.
static void check(bool passed,const char* expression,int line) {
    if(!passed) {
        std::cerr << "tail_test.cpp(" << line << ") failed: " << expression << '\n';
        std::exit(EXIT_FAILURE);
    }
}
#define CHECK(expr) ::check(bool(expr),#expr,__LINE__)

struct Ring {
    std::vector<double> x,y;
    std::vector<unsigned long long> writes;
    size_t count=0;
    unsigned long long first,revision=0;

    explicit Ring(size_t capacity):x(capacity),y(capacity),writes(capacity),first(capacity-2) {}
    void put(double u,double v,bool replace=false) {
        if(replace) {CHECK(count); --count;}
        CHECK(count<x.size());
        const auto i=(first+count++)%x.size();
        x[i]=u; y[i]=v;
        writes[i]=++revision;
    }
    Trace trace() const {
        return {x.data(),y.data(),x.size(),count,first,revision,1,1,0.,0.,writes.data()};
    }
};

static void sameMesh(const Mesh& a,const Mesh& b) {
    CHECK(a.offsets==b.offsets && a.segments.size()==b.segments.size());
    for(size_t i=0;i<a.segments.size();++i) {
        const auto& p=a.segments[i];
        const auto& q=b.segments[i];
        CHECK(p.x==q.x && p.y==q.y && p.dx==q.dx && p.dy==q.dy);
        CHECK(p.start==q.start && p.flags==q.flags);
    }
}

static void sameHistory(const History& a,const History& b) {
    CHECK(a.lengths==b.lengths && a.runs.size()==b.runs.size());
    for(size_t i=0;i<a.runs.size();++i) {
        const auto& p=a.runs[i];
        const auto& q=b.runs[i];
        CHECK(p.start==q.start && p.stop==q.stop && p.anchor==q.anchor);
        CHECK(p.base==q.base && p.carried==q.carried && p.resetFrame==q.resetFrame);
        CHECK(!std::strcmp(p.reason,q.reason));
    }
}

static Point project(double x,double y) {return {x,y};}

struct Scene {
    Ring& ring;
    double dpi;
    Point lo,hi;
    History history;
    Mesh mesh;
    unsigned long long revision;
    int frame=1;

    Mesh build(const History& h) const {
        Workspace w;
        std::vector<double> phases(ring.count);
        for(const auto& r:h.runs) phases[r.start]=r.base;
        tessellateInto(w,ring.trace(),project,dpi,0.,lo,hi,&phases);
        return std::move(w.mesh);
    }
    Scene(Ring& r,double scale,Point low,Point high):
        ring(r),dpi(scale),lo(low),hi(high),
        history(makeHistory(r.trace(),project,dpi)),revision(r.revision) {
        resetRuns(history,"initial",frame);
        // Simulate nonzero inherited geometric phases after scrolling.
        for(auto& run:history.runs) run.base=double(run.start%9)+1.5;
        mesh=build(history);
        for(const auto& run:history.runs) CHECK(mesh.offsets[run.start]==run.base);
    }
    void check(size_t maxEdges) {
        ++frame;
        auto t=ring.trace();
        auto ref=makeHistory(t,project,dpi);
        matchRing(ref,t,history,ring.first,revision,12.,frame);
        const auto full=build(ref);
        size_t edges=0,projections=0;
        auto counted=[&](double x,double y){++projections;return project(x,y);};
        const bool ok=updateTail(mesh,history,t,revision,counted,dpi,lo,hi,frame,edges);
        CHECK(ok && edges<=maxEdges && projections<=maxEdges);
        sameHistory(history,ref);
        sameMesh(mesh,full);
        revision=ring.revision;
    }
};

static void simple(size_t n) {
    Ring ring(n);
    for(size_t i=0;i<n;++i) ring.put(double(i),.5*i);
    Scene scene(ring,1.,{-1,-1},{60000,60000});
    const auto* segments=scene.mesh.segments.data();
    for(int k=0;k<32;++k) {
        ring.put(double(n-1),.5*n+k,true);
        scene.check(1);
        CHECK(scene.mesh.segments.data()==segments);
    }
    // Missing slot identities must decline without corrupting the cache.
    auto invalid=ring.trace();
    invalid.writes=nullptr;
    ++invalid.revision;
    size_t edges=0;
    auto original=scene.history;
    bool ok=updateTail(scene.mesh,scene.history,invalid,scene.revision,project,1.,
                       scene.lo,scene.hi,scene.frame+1,edges);
    CHECK(!ok);
    sameHistory(scene.history,original);
    sameMesh(scene.mesh,scene.build(original));
}

static void complex(double dpi) {
    Ring ring(2048);
    ring.put(0,0);
    ring.put(1,8);
    for(int i=2;i<100;++i) ring.put(i,8);
    ring.put(100,0);
    Scene scene(ring,dpi,{-100,-100},{16000,200});
    CHECK(int(scene.mesh.segments[1].flags)&Peak);
    ring.put(100,14,true);
    scene.check(1);
    CHECK(!(int(scene.mesh.segments[1].flags)&Peak));
    for(double y:{0.,8.,double(NAN),-10.,double(INFINITY),-500.,100.}) {
        ring.put(100,y,true);
        scene.check(1);
    }
    ring.put(101,NAN);
    ring.put(102,3);
    ring.put(103,4,true);
    scene.check(2);
    ring.put(103,4); // coincident vertices
    ring.put(20000,12); // split into blocks, then clipped
    scene.check(2);
    ring.put(-10000,-10,true);
    scene.check(1);

    std::mt19937 gen(456);
    for(int i=0;i<500;++i) {
        const auto n=1+gen()%4;
        for(unsigned j=0;j<n;++j) {
            double x=gen()%8 ? double(gen()%10) : 18000.;
            double y=gen()%6 ? double(6*(gen()%5)) : NAN;
            ring.put(x,y,gen()%2!=0);
        }
        scene.check(n);
    }
}

int main() {
    for(size_t n:{5000,50000}) simple(n);
    for(double dpi:{1.,1.25,1.5}) complex(dpi);
    std::cout << "T21: local geometry, diagnostics and projection counts passed\n";
}
