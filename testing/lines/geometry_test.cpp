#include "../../src/lines/geometry.h"
#include <cassert>
#include <iostream>

using namespace Lines;

// Match P2's 5,000 samples at 1 kHz and DPG's float limits, including warmup.
static AxisSpan window(int tick) {
    const int start=tick*50;
    return {float(start/1000.),float((start+4999)/1000.),0,1800};
}

static void checkScrollingPhase() {
    AxisSpan previous=window(199);
    int rounded=0, resets=0;
    for(int tick=200;tick<72200;++tick) {
        const auto axis=window(tick);
        if(tick<1400 && std::abs(axis.scale()-previous.scale())>1e-10*std::abs(axis.scale()))
            ++rounded;
        if(!axis.preservesPhase(previous,true)) ++resets;
        previous=axis;
    }
    std::cout << "P2: " << rounded << " old resets in 1200 shifts, "
              << resets << " current resets in 72000 shifts" << std::endl;
    assert(rounded>0 && resets==0);

    // Test the actual distance carried to the overlapping part of a curved line.
    // A zoom, resize, reversal or a nonlinear transformation must not take
    // the rounding-only path.
    auto old=window(202), next=window(203);
    assert(next.preservesPhase(old,true));
    assert(!next.preservesPhase(old,false));
    auto zoom=next;
    zoom.max+=0.0001; // less than 1/4 px, but larger than float quantization
    assert(!zoom.preservesPhase(old,true));
    auto resize=next;
    resize.last+=1;
    assert(!resize.preservesPhase(old,true));
    std::swap(resize.first,resize.last);
    assert(!resize.preservesPhase(old,true));
    AxisSpan large{100000.05,100005.06,0,1800};
    assert(!large.preservesPhase({100000,100005,0,1800},true));

    auto samples=[](int tick) {
        Data d(2);
        for(int i=tick*50;i<tick*50+5000;++i) {
            d[0].push_back(i/1000.);
            d[1].push_back(100+60*std::sin(.01*i)+6*std::cos(.07*i));
        }
        return d;
    };
    auto render=[](const Data& d,AxisSpan axis,double phase) {
        return tessellate(d,[=](double x,double y){return Point{(x-axis.min)*axis.scale(),y};},
                          1.,phase,{-16,-16},{1816,216});
    };
    auto data=samples(202);
    auto mesh=render(data,old,0.);
    for(int tick=203;tick<=222;++tick) {
        next=window(tick);
        auto shifted=samples(tick);
        const auto pos=anchor(data,shifted);
        assert(pos==50);
        auto current=render(shifted,next,next.preservesPhase(old,true)?mesh.offsets[pos]:0.);
        for(size_t j=0;j<4950;++j) {
            const double drift=std::remainder(current.offsets[j]-mesh.offsets[pos+j],396.);
            assert(std::abs(drift)<0.002);
        }
        mesh=std::move(current);
        data=std::move(shifted);
        old=next;
    }
}

int main() {
    checkScrollingPhase();
    Data input{{0,1,1,1,2,3,4,5},{0,0,5,5,5,NAN,2,2}};
    auto draw=[](const Data& d, double dpi=1., double offset=0.) {
        return tessellate(d, [=](double x,double y){return Point{x*dpi,y*dpi};},
                          dpi,offset,{-100,-100},{20000,20000});
    };
    auto gaps=draw(input);
    assert(gaps.segments.size()==4);
    assert(gaps.segments[1].dx==0 && gaps.segments[1].dy==5);
    assert(gaps.segments[3].start==0 && gaps.segments[3].x==4);
    for(double dpi:{1.,1.5,2.}) {
        auto peak=draw({{0,6,7,12},{0,8,8,0}},dpi);
        assert(peak.offsets[1]==10 && peak.offsets[2]==11);
        assert((int(peak.segments[1].flags)&Peak) && (int(peak.segments[2].flags)&Peak));
        auto corner=draw({{0,253,253},{0,0,547}},dpi);
        assert(std::fmod(corner.segments[1].start,12)==1);
        auto blocks=draw({{0,9000},{0,0}},dpi);
        assert(blocks.segments.size()==3 && blocks.segments[1].start==4096%396);
        assert(int(blocks.segments[1].flags)==0);
    }
    Data old{{0,6,12,16},{0,8,0,0}}, next{{6,12,16,20},{8,0,0,0}};
    size_t i=anchor(old,next);
    assert(i==1);
    auto shifted=draw(next,1,draw(old).offsets[i]);
    assert(shifted.segments.front().start==10);
    assert(anchor(next,next)==0);
    assert(anchor(old,{{0,6,12,16,20},{0,8,0,0,0}})==0);
    assert(anchor(old,{{16,20},{0,0}})==4);
    assert(anchor({{0,1,2,1,2},{0,0,0,0,0}},{{1,2,1,2,3},{0,0,0,0,0}})==5);
    auto clipped=draw({{-1000000000,100},{10,10}});
    assert(clipped.segments.size()==1);
    assert(std::abs(clipped.segments[0].start-999999900%396)<1e-4);
    assert(draw({{1,1},{5,5}}).segments[0].flags==Single);
    assert(draw({{},{}}).segments.empty());
    std::cout << "Geometry checks passed\n";
}
