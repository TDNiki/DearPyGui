#pragma once
#include "phase.h"

namespace Lines {
// Caller has checked binding, generation, channel, first index, pattern,
// axes, DPI and clip bounds. Only the old last slot can have been replaced:
// appending never decreases the logical size, even across skipped frames.
template<class Project>
bool updateTail(Mesh& mesh,History& history,const Trace& t,unsigned long long oldRevision,
                Project project,double dpi,Point lo,Point hi,int frame,size_t& edges) {
    const size_t oldCount=history.lengths.size();
    if(!t.writes || t.revision<=oldRevision || !oldCount || oldCount>t.count ||
       t.count>t.capacity || history.runs.empty() || mesh.offsets.size()!=oldCount)
        return false;
    const auto changed=[&](size_t i) {return t.writes[(t.first+i)%t.capacity]>oldRevision;};
    const size_t keep=oldCount-size_t(changed(oldCount-1));
    if(!keep || keep==t.count || changed(keep-1)) return false;
    const MeshCursor cursor=mesh.cursors[keep%2];
    if(cursor.stop!=keep || cursor.segments>mesh.segments.size()) return false;

    // Discard the old suffix, then undo the two possible backward edits from
    // closing a run and following a plateau. A plateau can be arbitrarily
    // long, so remember its first emitted block instead of scanning for it.
    auto& out=mesh.segments;
    out.resize(cursor.segments);
    if(cursor.tail) out.back().flags=float(int(out.back().flags)&~Last);
    if(cursor.flat && cursor.plateau!=noSegment) {
        auto& flags=out[cursor.plateau].flags;
        flags=float(int(flags)&~Peak);
    }

    auto& runs=history.runs;
    if(runs.back().start>=keep) runs.pop_back();
    if(!runs.empty()) runs.back().stop=(std::min)(runs.back().stop,keep);
    for(auto& run:runs) {
        run.carried=true;
        run.anchor=run.start;
    }
    history.lengths.resize(keep);
    history.lengths.resize(t.count,0.);
    edges=0;
    auto record=[&](size_t i,bool start,double length) {
        if(start) {
            // A run entirely in the changed suffix has no surviving sample.
            Run run{};
            run.start=i;
            run.anchor=noSegment;
            run.reason="no_overlap";
            run.resetFrame=frame;
            runs.push_back(run);
        } else {
            history.lengths[i]=addPathLength(history.lengths[i-1],length);
            ++edges;
        }
        runs.back().stop=i+1;
    };
    tessellateRange(mesh,t,project,dpi,cursor,lo,hi,nullptr,record);
    return true;
}
}
