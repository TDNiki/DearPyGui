"""Track long intervals between two iterations of the Python render loop."""
from collections import deque
import gc
import json
import time


class FrameTrace:
    def __init__(self,path):
        self.path=path
        self.last={}
        self.pending=None
        self.previous=deque(maxlen=2)
        self.follow=0
        self.cycles=0
        self.gc_start=self.gc_ns=0
        self.events=self.total_steps=self.batches=self.max_steps=0
        self.longest=0
        self.stream=None
        gc.callbacks.append(self.gc_event)

    def gc_event(self,phase,info):
        if phase=="start":
            self.gc_start=time.perf_counter_ns()
        elif self.gc_start:
            self.gc_ns+=time.perf_counter_ns()-self.gc_start
            self.gc_start=0

    def begin(self,metrics):
        self.last=metrics
        self.gc_ns=0

    def submit(self,t,metrics,due,prep_ms,set_ms,render_ms):
        self.pending=(t,metrics,due,prep_ms,set_ms,render_ms)

    def finish(self,ms):
        t,m,due,prep_ms,set_ms,render_ms=self.pending
        self.cycles+=1
        self.total_steps+=due
        self.batches+=int(due>0)
        self.max_steps=max(due,self.max_steps)
        self.longest=max(ms,self.longest)
        timers=m.get("timer_frames",0)-self.last.get("timer_frames",0)
        loops=m.get("move_loops",0)-self.last.get("move_loops",0)
        draw_delta=m.get("draws",0)-self.last.get("draws",0)
        self.last=m
        event=ms>50 or timers>0 or loops>0 or due>1
        record=dict(t=t,ms=ms,frame=self.cycles,steps=due,prep_ms=prep_ms,set_ms=set_ms,
                    render_ms=render_ms,other_ms=ms-prep_ms-render_ms,gc_ms=self.gc_ns/1e6,
                    draw_delta=draw_delta,timer_delta=timers,move_delta=loops,metrics=m)
        self.gc_ns=0
        if event or self.follow:
            if self.stream is None:
                self.path.parent.mkdir(exist_ok=True,parents=True)
                self.stream=self.path.open("w",encoding="utf-8")
            if event:
                self.events+=1
                for prev in self.previous:
                    self.stream.write(json.dumps(prev)+"\n")
                self.previous.clear()
                self.follow=2
            else:
                self.follow-=1
            self.stream.write(json.dumps(dict(record,event=event))+"\n")
            self.stream.flush()
        else:
            self.previous.append(record)

    def summary(self):
        return dict(events=self.events,max_ms=self.longest,frames=self.cycles,
                    ticks=self.total_steps,update_frames=self.batches,
                    merged=self.total_steps-self.batches,max_steps=self.max_steps)

    def close(self):
        gc.callbacks.remove(self.gc_event)
        if self.stream:
            self.stream.close()
