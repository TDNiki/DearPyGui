#include "../../src/lines/phase.h"
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <random>

#ifdef DPG_MEASURE_PHASE_MEMORY
// Optional, single-threaded CPU test only. Track requested storage, excluding
// allocator overhead. Time the regular build without this instrumentation.
#include <cstddef>
#include <limits>
#include <new>
namespace allocations {
    struct alignas(std::max_align_t) Header { size_t bytes; };
    size_t live=0, peak=0;
}
void* operator new(size_t n) {
    using namespace allocations;
    if(n>std::numeric_limits<size_t>::max()-sizeof(Header)) throw std::bad_alloc();
    void* memory=std::malloc(sizeof(Header)+n);
    if(!memory) throw std::bad_alloc();
    auto* entry=new(memory) Header{n};
    live+=n;
    if(live>peak) peak=live;
    return entry+1;
}
void operator delete(void* p) noexcept {
    if(!p) return;
    auto* entry=static_cast<allocations::Header*>(p)-1;
    allocations::live-=entry->bytes;
    std::free(entry);
}
void operator delete(void* p,size_t) noexcept { ::operator delete(p); }
void* operator new[](size_t n) { return ::operator new(n); }
void operator delete[](void* p) noexcept { ::operator delete(p); }
void operator delete[](void* p,size_t) noexcept { ::operator delete(p); }
#endif

using namespace Lines;

// Keep checks enabled in release builds. Never open a CRT assertion or
// Windows Error Reporting dialog on a developer's desktop or in CI.
static void check(bool passed,const char* expression,int line) {
    if(!passed) {
        std::cerr << "phase_test.cpp(" << line << ") failed: " << expression << '\n';
        std::exit(EXIT_FAILURE);
    }
}
#define CHECK(expr) check(bool(expr),#expr,__LINE__)

static Point identity(double x,double y) { return {x,y}; }
static Data flat(std::vector<double> x) { return {x,std::vector<double>(x.size())}; }

static History compare(const Data& old,const Data& data,double period=12,
                       double sx=1,double sy=1,double dpi=1) {
    auto project=[&](double x,double y) { return Point{x*sx*dpi,y*sy*dpi}; };
    auto prev=makeHistory(old,project,dpi);
    auto now=makeHistory(data,project,dpi);
    resetRuns(prev,"initial",7);
    matchArrays(now,data,prev,old,period,8);
    return now;
}

static void checkCarried(const Run& r,size_t anchor,double base,int frame=7) {
    if(!r.carried || r.anchor!=anchor || std::abs(r.base-base)>=1.e-8)
        std::cerr << "Expected anchor " << anchor << ", base " << base
                  << ". Got anchor " << r.anchor << ", base " << r.base
                  << ", reason " << r.reason << '\n';
    CHECK(r.carried && r.anchor==anchor && std::abs(r.base-base)<1.e-8);
    CHECK(r.resetFrame==frame && !std::strcmp(r.reason,"initial"));
}
static void checkReset(const Run& r,const char* why="no_overlap",int frame=8) {
    CHECK(!r.carried && r.anchor==noSegment && r.base==0);
    CHECK(r.resetFrame==frame && !std::strcmp(r.reason,why));
}

static void examples() {
    for(double dpi:{1.,1.25,1.5}) for(double period:{12.,6.,18.,22.}) {
        const auto old=flat({0,1,2,4});
        for(const auto& shifted:{flat({1,2,4,5}),flat({1,2,5})}) {
            const auto now=compare(old,shifted,period,64,1,dpi);
            checkCarried(now.runs[0],0,std::fmod(64.,period));
        }
        const Data before{{-64,0,20,30},{-48,0,0,0}};
        const Data after{{-10,0,20,42},{0,0,0,0}};
        checkCarried(compare(before,after,period,1,1,dpi).runs[0],1,std::fmod(70.,period));
        checkCarried(compare(before,after,period,1,0,dpi).runs[0],1,std::fmod(54.,period));
    }
    // The true maximum is internal, even with an exact suffix/prefix match.
    checkCarried(compare(flat({0,1,2,3,4}),flat({3,4,5,0,1,2})).runs[0],3,5);
    checkCarried(compare(flat({20,16,11,7}),flat({16,11,6})).runs[0],0,4);
    checkCarried(compare(flat({1,0,2}),flat({-0.,2})).runs[0],0,1);
    checkCarried(compare({{1,1,1,1},{0,5,8,2}},{{1,1,1},{5,8,3}}).runs[0],0,5);
    checkCarried(compare(flat({-9000,0,1,5}),flat({-10,0,1,6})).runs[0],1,2);
    checkReset(compare(flat({0,0,0,1}),flat({0,0,0,2})).runs[0]);
    checkReset(compare(flat({1,2}),flat({2,3})).runs[0]);
    checkReset(compare(flat({0,1,2,0,1}),flat({0,1})).runs[0],"ambiguous_overlap");
    checkCarried(compare(flat({0,1,6,0,1}),flat({0,1})).runs[0],0,0);
    // Tie across different new starts. The smaller *new* start wins even
    // when it is associated with a larger old index.
    checkCarried(compare(flat({0,1,6,5}),flat({6,5,0,1}),6).runs[0],0,0);
    const Data broken=flat({0,1,NAN,INFINITY,-INFINITY,3,4,5,NAN,6});
    auto split=compare(flat({-2,0,1,3,4,5,6}),broken);
    CHECK(split.runs.size()==3 && split.runs[0].start==0 && split.runs[0].stop==2);
    CHECK(split.runs[1].start==5 && split.runs[1].stop==8 && split.runs[2].start==9);
    checkCarried(split.runs[0],0,2);
    checkCarried(split.runs[1],5,5);
    checkReset(split.runs[2]);
    checkCarried(compare(broken,flat({0,1,3,4,5,6})).runs[0],2,9);
    auto same=makeHistory(broken,identity,1);
    carryUnchanged(same,split,9);
    checkCarried(same.runs[1],5,5);
    CHECK(same.runs[2].carried && same.runs[2].resetFrame==8);
    resetRuns(same,"cleared",10);
    for(const auto& r:same.runs) checkReset(r,"cleared",10);
    // A non-finite projected vertex is a gap. A non-finite length between
    // two finite vertices ends one run and starts another at the far end.
    const double huge=(std::numeric_limits<double>::max)();
    auto extreme=makeHistory(flat({-huge,huge,0,1}),[](double x,double y) {
        return Point{x==0?INFINITY:x,y};
    },1);
    CHECK(extreme.runs.size()==3 && extreme.runs[0].stop==1 &&
           extreme.runs[1].start==1 && extreme.runs[2].start==3);
    const auto two=flat({0,1,NAN,0,1});
    auto prev=makeHistory(two,identity,1);
    prev.runs[0].base=12.-3.e-7;
    prev.runs[1].base=3.e-7;
    prev.runs[0].resetFrame=7;
    auto next=flat({0,1});
    auto now=makeHistory(next,identity,1);
    matchArrays(now,next,prev,two,12,8);
    checkCarried(now.runs[0],0,12.-3.e-7);
    prev.runs[1].base=9.e-7;
    matchArrays(now,next,prev,two,12,8);
    checkReset(now.runs[0],"ambiguous_overlap");
    matchArrays(now,next,prev,Data{},12,8);
    checkReset(now.runs[0]);
    matchArrays(now,next,prev,flat({0,1}),12,8);
    checkReset(now.runs[0]);
}

static void ring() {
    auto prev=makeHistory(flat({0,1,2,3}),identity,1);
    resetRuns(prev,"initial",7);
    double x[]={4,5,6,3}, y[]={0,0,0,0};
    unsigned long long writes[]={4,5,6,1};
    Trace trace{x,y,4,4,3,6,1,1,0,1,writes};
    auto now=makeHistory(trace,identity,1);
    matchRing(now,trace,prev,0,1,12,8);
    checkCarried(now.runs[0],0,3);
    writes[3]=2; // The same absolute index and value, but a different sample.
    matchRing(now,trace,prev,0,1,12,8);
    checkReset(now.runs[0]);
    // A newer copy saw the first of several replacements before being hidden.
    matchRing(now,trace,prev,0,2,12,8);
    checkCarried(now.runs[0],0,3);
    // A detached ring passes only the known surviving prefix to matchRing.
    trace.x=trace.y=nullptr;
    trace.writes=nullptr;
    trace.capacity=trace.count=0;
    matchRing(now,trace,prev,0,1,12,8);
    checkReset(now.runs[0]);
    const auto gaps=flat({1,2,NAN,6,9,10});
    prev=makeHistory(gaps,identity,1);
    resetRuns(prev,"initial",7);
    prev.runs[1].base=4;
    now=makeHistory(flat({2,NAN,6,9,10,11}),identity,1);
    trace.first=101;
    trace.count=5;
    matchRing(now,trace,prev,100,1,12,8);
    checkCarried(now.runs[0],0,1);
    checkCarried(now.runs[1],2,4);
    trace.count=2;
    matchRing(now,trace,prev,100,1,12,8);
    checkCarried(now.runs[0],0,1);
    checkReset(now.runs[1]);
}

// Independent exhaustive reference for small arrays only. It also checks
// ties across several old runs with identical numbers but different bases.
static void differential() {
    std::mt19937 rng(3026);
    auto input=[&]() {
        Data d(2);
        const auto n=1+rng()%28;
        for(size_t i=0;i<n;++i) {
            d[0].push_back(rng()%4);
            d[1].push_back(rng()%11 ? double(rng()%2) : NAN);
        }
        return d;
    };
    for(int test=0;test<10000;++test) {
        auto old=input();
        auto data=input();
        if(test%3==0) {
            for(auto* d:{&old,&data})
                for(size_t i=0;i<(*d)[0].size();++i)
                    (*d)[0][i]=(test%6==0?-1.:1.)*i;
        }
        if(test%2) {
            size_t a=rng()%old[0].size(),b=rng()%data[0].size();
            for(;a<old[0].size() && b<data[0].size();++a,++b)
                for(int c=0;c<2;++c) data[c][b]=old[c][a];
        }
        const double period=test%2?6:12;
        auto prev=makeHistory(old,identity,1);
        for(size_t k=0;k<prev.runs.size();++k) {
            prev.runs[k].base=rng()%6;
            prev.runs[k].resetFrame=int(k)+1;
        }
        auto now=makeHistory(data,identity,1);
        matchArrays(now,data,prev,old,period,99);
        for(const auto& run:now.runs) {
            size_t best=0,anchor=noSegment;
            double base=0;
            int reset=0;
            bool ambiguous=false;
            for(size_t i=run.start;i<run.stop;++i) for(const auto& r:prev.runs)
                for(size_t j=r.start;j<r.stop;++j) {
                    size_t n=0;
                    while(i+n<run.stop && j+n<r.stop && data[0][i+n]==old[0][j+n] &&
                          data[1][i+n]==old[1][j+n]) ++n;
                    if(n<2 || n<best || now.lengths[i+n-1]==now.lengths[i]) continue;
                    const double sum=r.base+prev.lengths[j]-now.lengths[i];
                    const double candidate=sum-period*std::floor(sum/period);
                    if(n>best) {
                        best=n;anchor=i;base=candidate;reset=r.resetFrame;ambiguous=false;
                    } else if(std::abs(std::remainder(base-candidate,period))>1.e-6)
                        ambiguous=true;
                }
            if(!best || ambiguous) checkReset(run,ambiguous?"ambiguous_overlap":"no_overlap",99);
            else {
                // Independent accumulation may round to either side of zero.
                const double error=std::abs(std::remainder(run.base-base,period));
                if(!run.carried || run.anchor!=anchor || error>=1.e-8)
                    std::cerr << "Differential test " << test << ", period " << period << '\n';
                CHECK(run.carried && run.anchor==anchor && run.resetFrame==reset);
                CHECK(run.base>=0 && run.base<period && error<1.e-8);
            }
        }
    }
}

static void stress() {
    for(size_t count:{5000,50000}) for(int kind=0;kind<4;++kind) {
        Data old=flat(std::vector<double>(count));
        for(size_t i=0;i<count;++i)
            old[0][i]=kind==0?double(i):kind==1?double(i%3):kind==2?7.:(i%4==3?NAN:double(i%4));
        Data data=old;
        data[0].back()=50001;
        auto prev=makeHistory(old,identity,1);
        auto now=makeHistory(data,identity,1);
        const auto start=std::chrono::steady_clock::now();
#ifdef DPG_MEASURE_PHASE_MEMORY
        const auto initial=allocations::peak=allocations::live;
#endif
        matchArrays(now,data,prev,old,12,8);
#ifdef DPG_MEASURE_PHASE_MEMORY
        const auto peakBytes=allocations::peak-initial;
        CHECK(allocations::live==initial);
        std::cout << "phase memory n=" << count << " profile=" << kind
                  << " peak_bytes=" << peakBytes << " retained_bytes=0\n";
#endif
        const double ms=std::chrono::duration<double,std::milli>(
            std::chrono::steady_clock::now()-start).count();
        if(kind==2) checkReset(now.runs.front());
        else CHECK(now.runs.front().carried);
        std::cout << "phase search n=" << count << " profile=" << kind << " ms=" << ms << '\n';
    }
}

int main() {
    examples();
    ring();
    differential();
    stress();
    std::cout << "Per-run phase checks passed\n";
}
