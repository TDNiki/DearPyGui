#include "../../src/lines/geometry.h"
#include <cassert>
#include <iostream>

using namespace Lines;

int main() {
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
