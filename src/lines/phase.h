#pragma once
#include "geometry.h"
#include <map>
#include <numeric>

namespace Lines {
struct Run {
    size_t start, stop, anchor=noSegment;
    double base=0;
    bool carried=false;
    const char* reason="initial";
    int resetFrame=0;
};
struct History {
    std::vector<Run> runs;
    // Logical distance from the run's first point, before clipping. Neither
    // the geometric base nor the user's phase is included.
    std::vector<double> lengths;
};

inline double addPathLength(double before,double length) {
    // Reduce very long invisible spans before addition, so they cannot
    // swallow the already accumulated fraction. All periods divide 396.
    if(before>1.e12) before=std::fmod(before,396.);
    if(length>1.e12) length=396.+std::fmod(length,396.);
    return before+length;
}

template<class Samples,class Project>
History makeHistory(const Samples& data,Project project,double dpi) {
    History out;
    const size_t n=(std::min)(data[0].size(),data[1].size());
    out.lengths.resize(n);
    Point last{};
    bool connected=false;
    for(size_t i=0;i<n;++i) {
        const double x=data[0][i], y=data[1][i];
        const Point p=std::isfinite(x)&&std::isfinite(y)?project(x,y):Point{NAN,NAN};
        if(!std::isfinite(p.x) || !std::isfinite(p.y)) {
            connected=false;
            continue;
        }
        const double length=connected?spanLength(p.x-last.x,p.y-last.y)/dpi:0;
        if(!connected || !std::isfinite(length)) out.runs.push_back({i,i+1});
        else {
            out.runs.back().stop=i+1;
            out.lengths[i]=addPathLength(out.lengths[i-1],length);
        }
        last=p;
        connected=true;
    }
    return out;
}

inline void resetRuns(History& now,const char* reason,int frame) {
    for(auto& run:now.runs)
        run={run.start,run.stop,noSegment,0,false,reason,frame};
}

namespace phase_detail {
inline double wrap(double x,double period) {
    double r=std::fmod(x,period);
    if(r<0) r+=period;
    return r==0 || r>=period ? 0 : r;
}
inline void carry(Run& run,const Run& old,size_t at,double base) {
    run.anchor=at;
    run.base=base;
    run.carried=true;
    run.reason=old.reason;
    run.resetFrame=old.resetFrame;
}
inline double oldPhase(const History& prev,size_t run,size_t at,double period) {
    return wrap(prev.runs[run].base+wrap(prev.lengths[at],period),period);
}

// Equal-length matches must all give the same base modulo P. Store their
// circular extent around one representative, not just the first/last hit.
// The earliest coordinate is also needed to inherit the correct reset event.
struct Occurrences {
    size_t old=noSegment, run=noSegment;
    double phase=0, low=0, high=0;
    bool ambiguous() const { return high-low>1.e-6; }
    void merge(const Occurrences& other,double period,bool preferOther) {
        if(other.old==noSegment || ambiguous()) return;
        if(old==noSegment || other.ambiguous()) {*this=other;return;}
        if(preferOther) {
            auto copy=*this;
            *this=other;
            merge(copy,period,false);
            return;
        }
        const double d=std::remainder(other.phase-phase,period);
        low=(std::min)(low,d+other.low);
        high=(std::max)(high,d+other.high);
    }
};

struct Best {
    size_t length=0, at=noSegment;
    Occurrences hits;
    void consider(size_t pos,size_t count,Occurrences next,const History& now,
                  const History& prev,double period) {
        if(count<2 || count<length || now.lengths[pos]==now.lengths[pos+count-1] ||
           prev.lengths[next.old]==prev.lengths[next.old+count-1]) return;
        next.phase=wrap(next.phase-wrap(now.lengths[pos],period),period);
        if(count>length) {
            length=count;
            at=pos;
            hits=next;
        } else {
            // The chosen occurrence is ordered by new index, then old index.
            hits.merge(next,period,pos<at || (pos==at && next.old<hits.old));
            at=(std::min)(at,pos);
        }
    }
    void apply(Run& run,const History& prev) const {
        if(hits.ambiguous()) run.reason="ambiguous_overlap";
        else if(length) carry(run,prev.runs[hits.run],at,hits.phase);
    }
};

using Symbol=std::pair<double,double>;
inline Symbol symbol(const Data& d,size_t i) { return {d[0][i],d[1][i]}; }

// Streaming time series normally have unique, strictly ordered X. A merge
// visits every possible match exactly once and also handles a changed tail.
inline bool orderedMatch(History& now,const Data& data,const History& prev,
                         const Data& old,double period) {
    const bool increasing=old[0][prev.runs.front().start]<old[0][prev.runs.back().stop-1];
    auto less=[&](double a,double b){return increasing?a<b:a>b;};
    auto strict=[&](const Data& d,const History& h) {
        double last=increasing?-INFINITY:INFINITY;
        for(const auto& r:h.runs) for(size_t i=r.start;i<r.stop;++i) {
            if(!less(last,d[0][i])) return false;
            last=d[0][i];
        }
        return true;
    };
    if(!strict(old,prev) || !strict(data,now)) return false;
    size_t r=0,j=prev.runs.front().start;
    for(auto& after:now.runs) {
        Best best;
        size_t i=after.start;
        while(i<after.stop && r<prev.runs.size()) {
            const auto stop=prev.runs[r].stop;
            if(j==stop) {
                if(++r<prev.runs.size()) j=prev.runs[r].start;
                continue;
            }
            if(less(data[0][i],old[0][j])) {++i;continue;}
            if(less(old[0][j],data[0][i])) {++j;continue;}
            if(data[1][i]!=old[1][j]) {++i;++j;continue;}
            const size_t a=i,b=j;
            do {++i;++j;}
            while(i<after.stop && j<stop && symbol(data,i)==symbol(old,j));
            best.consider(a,i-a,{b,r,oldPhase(prev,r,b,period)},now,prev,period);
        }
        best.apply(after,prev);
    }
    return true;
}

// A suffix automaton over the reversed old frame. A state groups all old
// *starts* of a common path. Their phases are aggregated via suffix links,
// so even an alternating signal does not enumerate pairs of occurrences.
// The index is local to one comparison. O(n) space, O((n+m) log n) time
// including ordered transitions. The separator cannot equal a valid sample.
class PathIndex {
    struct State {
        size_t length=0, link=noSegment;
        std::map<Symbol,size_t> edges;
        Occurrences hits;
    };
    std::vector<State> nodes;
    size_t tail=0;

    void extend(Symbol key,Occurrences hit) {
        const size_t added=nodes.size();
        nodes.emplace_back();
        nodes[added].length=nodes[tail].length+1;
        nodes[added].hits=hit;
        size_t p=tail;
        tail=added;
        while(p!=noSegment && nodes[p].edges.emplace(key,added).second)
            p=nodes[p].link;
        if(p==noSegment) {nodes[added].link=0;return;}
        const size_t q=nodes[p].edges.find(key)->second;
        if(nodes[p].length+1==nodes[q].length) {nodes[added].link=q;return;}
        const size_t clone=nodes.size();
        nodes.push_back(nodes[q]);
        nodes[clone].hits={};
        nodes[clone].length=nodes[p].length+1;
        nodes[q].link=nodes[added].link=clone;
        while(p!=noSegment) {
            auto edge=nodes[p].edges.find(key);
            if(edge==nodes[p].edges.end() || edge->second!=q) break;
            edge->second=clone;
            p=nodes[p].link;
        }
    }
public:
    PathIndex(const History& prev,const Data& old,double period) {
        nodes.reserve(2*prev.lengths.size()+1);
        nodes.emplace_back();
        for(size_t r=prev.runs.size();r--;) {
            const auto& run=prev.runs[r];
            if(r+1!=prev.runs.size()) extend({INFINITY,0},{});
            for(size_t j=run.stop;j-->run.start;)
                extend(symbol(old,j),{j,r,oldPhase(prev,r,j,period)});
        }
        std::vector<size_t> order(nodes.size()-1);
        std::iota(order.begin(),order.end(),size_t(1));
        std::sort(order.begin(),order.end(),[&](size_t a,size_t b){
            return nodes[a].length>nodes[b].length;
        });
        for(auto v:order) if(nodes[v].link) {
            auto& ancestor=nodes[nodes[v].link].hits;
            ancestor.merge(nodes[v].hits,period,nodes[v].hits.old<ancestor.old);
        }
    }

    void match(History& now,const Data& data,const History& prev,double period) const {
        for(auto& run:now.runs) {
            size_t v=0,count=0;
            Best best;
            for(size_t i=run.stop;i-->run.start;) {
                const auto key=symbol(data,i);
                auto edge=nodes[v].edges.find(key);
                while(v && edge==nodes[v].edges.end()) {
                    v=nodes[v].link;
                    count=nodes[v].length;
                    edge=nodes[v].edges.find(key);
                }
                if(edge==nodes[v].edges.end()) {count=0;continue;}
                v=edge->second;
                best.consider(i,++count,nodes[v].hits,now,prev,period);
            }
            best.apply(run,prev);
        }
    }
};
} // namespace phase_detail

inline void matchArrays(History& now,const Data& data,const History& prev,const Data& old,
                        double period,int frame) {
    resetRuns(now,"no_overlap",frame);
    if(now.runs.empty() || prev.runs.empty()) return;
    // A detach/rebind can happen between frames. A surviving geometric
    // history alone cannot prove an array match without its XY samples.
    auto complete=[](const History& h,const Data& d) {
        const auto n=h.runs.back().stop;
        return d.size()>=2 && d[0].size()>=n && d[1].size()>=n && h.lengths.size()>=n;
    };
    if(!complete(prev,old) || !complete(now,data)) return;
    if(phase_detail::orderedMatch(now,data,prev,old,period)) return;
    phase_detail::PathIndex(prev,old,period).match(now,data,prev,period);
}

inline void matchRing(History& now,const Trace& data,const History& prev,
                      unsigned long long oldFirst,unsigned long long oldRevision,
                      double period,int frame) {
    resetRuns(now,"no_overlap",frame);
    size_t r=0;
    for(auto& run:now.runs) {
        for(size_t i=run.start;i<run.stop && i<data.count;++i) {
            const auto index=data.first+i;
            if(index<oldFirst) continue;
            const auto j=index-oldFirst;
            while(r<prev.runs.size() && prev.runs[r].stop<=j) ++r;
            if(r==prev.runs.size()) return;
            if(j<prev.runs[r].start ||
               (data.writes && data.writes[index%data.capacity]>oldRevision)) continue;
            const auto old=phase_detail::oldPhase(prev,r,size_t(j),period);
            const auto base=phase_detail::wrap(old-phase_detail::wrap(now.lengths[i],period),period);
            phase_detail::carry(run,prev.runs[r],i,base);
            break;
        }
    }
}

inline void carryUnchanged(History& now,const History& prev,int frame) {
    size_t r=0;
    for(auto& run:now.runs) {
        while(r<prev.runs.size() && prev.runs[r].stop<=run.start) ++r;
        if(r<prev.runs.size() && prev.runs[r].start==run.start)
            phase_detail::carry(run,prev.runs[r],run.start,prev.runs[r].base);
        else run={run.start,run.stop,noSegment,0,false,"no_overlap",frame};
    }
}
} // namespace Lines
