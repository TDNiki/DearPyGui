// Pass a directory with the previous geometry.h on the include path.
#include "../../src/lines/geometry.h"
#define Lines PreviousLines
#include <geometry.h>
#undef Lines
#include <chrono>
#include <cstdlib>
#include <random>
#include <iostream>

using namespace Lines;

struct Project {
    double x, scale, h;
    Point operator()(double u,double v) const {return {(u-x)*scale, h*(1+0.8*v)};}
};

static void require(bool test) {
    if(!test) { std::cerr << "geometry mismatch\n"; std::exit(1); }
}
static void compare(const Data& d, Project p, double dpi, double initial) {
    auto before=PreviousLines::tessellate(d,[&](double x,double y){
        const auto v=p(x,y); return PreviousLines::Point{v.x,v.y};
    },dpi,initial,{-16,-16},{1816,956});
    auto after=tessellate(d,p,dpi,initial,{-16,-16},{1816,956});
    require(before.offsets.size()==after.offsets.size() && before.segments.size()==after.segments.size());
    for(size_t i=0;i<before.offsets.size();++i)
        require(std::abs(std::remainder(before.offsets[i]-after.offsets[i],396.))<1e-6);
    for(size_t i=0;i<before.segments.size();++i) {
        const auto& a=before.segments[i]; const auto& b=after.segments[i];
        require(a.flags==b.flags && a.x==b.x && a.y==b.y && a.dx==b.dx && a.dy==b.dy &&
                std::abs(std::remainder(double(a.start)-b.start,396.))<0.0001);
    }
}

static volatile double checksum=0;
static double bench(bool previous,bool stream) {
    int count=stream?20:8, n=stream?5000:2000, cycles=stream?16:100;
    std::vector<Data> sets;
    for(int j=0;j<count;++j) {
        Data d(2);
        for(int i=0;i<n+50;++i) {
            d[0].push_back(i/1000.);
            d[1].push_back(std::sin(.01*i+.2*j)+.1*std::cos(.07*i));
        }
        sets.push_back(d);
    }
    auto old=sets;
    for(int j=0;j<count;++j) for(int k=0;k<2;++k) {
        old[j][k].resize(n);
        sets[j][k].erase(sets[j][k].begin(),sets[j][k].begin()+50);
    }
    Workspace work;
    auto start=std::chrono::steady_clock::now();
    for(int i=0;i<cycles;++i) {
        double f=0.5-0.5*std::cos(i*0.062831853);
        Project p{stream?.05:.2*f,stream?1800/4.999:900*(1+f),stream?100.:445.};
        for(int j=0;j<count;++j) {
            auto& d=sets[j];
            if(previous) {
                size_t pos=stream?PreviousLines::anchor(old[j],d):0;
                auto m=PreviousLines::tessellate(d,[&](double x,double y) {
                    const auto v=p(x,y); return PreviousLines::Point{v.x,v.y};
                },1.,double(pos),{-16,-16},{1816,956});
                checksum+=m.segments.back().start+m.offsets.back();
            } else {
                size_t pos=stream?anchor(old[j],d):0;
                tessellateInto(work,d,p,1.,double(pos),{-16,-16},{1816,956});
                checksum+=work.mesh.segments.back().start+work.mesh.offsets.back();
            }
        }
    }
    return std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count()/cycles;
}

int main() {
    std::mt19937 rng(291);
    for(int k=0;k<2500;++k) {
        Data a(2),b(2);
        for(int i=0;i<120;++i) {
            a[0].push_back((k%2?i:double(rng()%13)));
            a[1].push_back(rng()%31==0?NAN:(int(rng()%11)-5)*0.25);
        }
        for(int j=0;j<2;++j) {
            b[j]=std::vector<double>(a[j].begin()+k%119,a[j].end());
            b[j].push_back(12.0);
        }
        require(anchor(a,b)==PreviousLines::anchor(a,b));
        compare(a,Project{2.1,(k%3==0?-1.:1.)*(k%151+1),110.},1.+(k%3)*.5,k%396);
    }
    for(int i=0;i<200;++i) {
        Data d(2);
        for(int k=0;k<5000;++k) {
            d[0].push_back(k*.001);d[1].push_back(std::sin(.01*k+.2*i)+.1*std::cos(.07*k));
        }
        compare(d,Project{.001*i,360.+3*i,100.},1.,i%396);
    }
    std::cout << "2700 comparisons OK\n";
    for(bool stream:{false,true}) {
        std::vector<double> ms[2];
        for(int run=0;run<8;++run) for(int col=0;col<2;++col) {
            int side=(run+col)%2;
            auto time=bench(side==0,stream);
            if(run) ms[side].push_back(time);
        }
        for(auto& v:ms)std::sort(v.begin(),v.end());
        std::cout<<(stream?"P2":"P1")<<" CPU geometry only, median ms lines.2="<<ms[0][3]
                 <<" lines.3="<<ms[1][3]<<" speedup="<<ms[0][3]/ms[1][3]<<"\n";
    }
}
