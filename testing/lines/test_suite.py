"""Deterministic tests of the runner. No Dear PyGui context or window needed."""
from argparse import Namespace
import hashlib
import itertools
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch, MagicMock

import benchmark
import endurance
import suite_report


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.data = dict(mode="full", started="test", steps=[], samples=[], expected=60,
                         host={"CPU": "<test>"})

    def simulate(self, long_run):
        package = ModuleType("dearpygui")
        package.__version__ = "mock"
        binary = ModuleType("dearpygui._dearpygui")
        binary.__file__ = __file__
        d = MagicMock()
        package.dearpygui = d
        package._dearpygui = binary
        metrics = dict(cache_bytes=0, uploads=3, draws=1, disjoint=0, occluded=0,
                       gpu_ms=1, gpu_samples=1, cpu_ms=2)
        d.get_line_style_metrics.side_effect = lambda: metrics.copy()
        d.get_line_style_status.return_value = {"mode":"styled"}
        args = Namespace(seconds=2, warmup=1, endurance=long_run, out=self.out)
        ticks = itertools.count()
        with patch.dict(sys.modules, {"dearpygui":package,"dearpygui.dearpygui":d,
                                      "dearpygui._dearpygui":binary}), \
             patch.dict(benchmark.SIZES, P2=(1, 1, 100)), \
             patch.object(benchmark.time, "perf_counter", side_effect=lambda: next(ticks)/64):
            benchmark.sample(args, "P2", "mixed", 1)
        d.destroy_context.assert_called_once()

    def test_schedule_and_frame_times(self):
        self.simulate(False)
        s = suite_report.inspect_sample(self.out/"P2-mixed-1.json","mixed","P2",1,
                                        hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        self.assertEqual((s["count"],s["updates"],s["p95"]), (128,40,15.625))
        with self.assertRaises(ValueError):
            suite_report.inspect_sample(self.out/"P2-mixed-1.json","mixed","P2",1,"wrong")

    def test_memory_trace(self):
        self.simulate(True)
        m = endurance.summary(self.out/"memory.csv")
        self.assertGreater(m["peak_mb"],0)
        self.assertEqual((m["updates"],m["frames"],m["samples"]), (40,128,2))
        self.assertFalse(list(self.out.glob("P2-*.json")))
        info=json.loads((self.out/"endurance-summary.json").read_bytes())
        self.assertEqual((info["ticks"],info["update_frames"],info["merged"]),(40,40,0))

    def test_coalesced_updates(self):
        for n in (100,5000):
            for due in (1,2,60,101):
                xs=list(range(50,n+50))
                expected=xs
                for _ in range(due):
                    expected=expected[50:]+list(range(expected[-1]+1,expected[-1]+51))
                extra=list(benchmark.advance(n,50,due))
                self.assertEqual(xs[len(extra):]+extra,expected)

    def test_stall_context(self):
        path=self.out/"events.jsonl"
        t=benchmark.FrameTrace(path)
        try:
            t.begin(dict(timer_frames=3,move_loops=1,draws=20))
            for i,ms in enumerate((1,1,1,3013,7,1,1,1)):
                moved=i>=3
                t.submit(i,dict(timer_frames=3+187*moved,move_loops=1+moved,
                                 draws=20*(2+i+187*moved)),60 if i==4 else 0,0,0,ms)
                t.finish(ms)
            self.assertEqual(t.summary()["merged"],59)
            self.assertEqual(t.summary()["events"],2)
        finally:
            t.close()
        rows=[json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual([r["frame"] for r in rows],[2,3,4,5,6,7])
        self.assertEqual(suite_report.longest_event(path,t.summary())["ms"],3013)
        self.assertEqual([rows[2][k] for k in ("timer_delta","move_delta","draw_delta")],[187,1,3760])

    def test_retest_matrix(self):
        for short in (True,False):
            runs=1 if short else 5
            self.data.update(mode="retest-quick" if short else "retest",expected=runs*10)
            def series(previous):
                return [dict(mode=m,profile=p,run=r,name=f"{p}-{m}-{r}.json",fixed_window=True,
                             p95=1. if previous else .8,update_p95=8. if previous else 4.,
                             issues=[],seconds=3 if short else 60,warmup=1 if short else 10)
                        for m in (("dashed","mixed") if previous else ("B","dashed","mixed"))
                        for p in ("P1","P2") for r in range(1,runs+1)]
            self.data.update(samples=series(False),previous=series(True))
            self.assertEqual(suite_report.save(self.out,self.data,True),0)
            self.assertEqual(len(self.data["pairs"]),4)
            self.assertAlmostEqual(self.data["pairs"][0]["saved_pct"],20.)
            self.assertEqual(self.data["pairs"][3]["saved_pct"],50.)
            self.data["previous"][0]["issues"].append("DXGI_STATUS_OCCLUDED")
            self.assertEqual(suite_report.save(self.out,self.data,True),2)
            self.data["previous"].pop(0)
            self.assertEqual(suite_report.save(self.out,self.data,True),2)

    def test_report_and_limits(self):
        self.assertEqual(suite_report.save(self.out,self.data),3)
        self.assertEqual(suite_report.save(self.out,self.data,True),2)
        self.data["samples"] = [
            dict(mode=m,profile=p,run=r,name=f"{p}-{m}-{r}.json",p95=10,issues=[],seconds=60,warmup=10)
            for m in benchmark.MODES for p in benchmark.SIZES for r in range(1,6)]
        self.data["memory"] = dict(seconds=3600,frames=1,updates=72000,handles_delta=0,
                                   start_mb=1,end_mb=1,peak_mb=1,window=60,peak_cache=0)
        self.assertEqual(suite_report.save(self.out,self.data,True),0)
        self.assertIn("&lt;test&gt;",(self.out/"report.html").read_text("utf8"))
        for s in self.data["samples"]:
            if s["mode"]=="mixed" and s["profile"]=="P3":
                s["p95"]=12.51
        self.assertEqual(suite_report.save(self.out,self.data,True),2)
        self.data["steps"].append(dict(title="sample",state="fail"))
        self.assertEqual(suite_report.save(self.out,self.data,True),1)


if __name__=="__main__":
    unittest.main()
