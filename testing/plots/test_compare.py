"""Deterministic checks for section 9.1, independent of display hardware."""
import importlib.util
from pathlib import Path
import unittest


_spec = importlib.util.spec_from_file_location("plot_compare", Path(__file__).with_name("compare.py"))
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


class Compare(unittest.TestCase):
    def test_nearest_rank_and_empty(self):
        self.assertEqual(bench.statistics_ms(range(100, 0, -1)),
                         {"frames": 100, "p95": 95, "p99": 99, "maximum": 100})
        self.assertIsNone(bench.statistics_ms([])["p95"])
        self.assertRaises(ValueError, bench.statistics_ms, [float("inf")])

    def test_group_by_frame_and_phase_boundary(self):
        frames = [dict(t=0, ms=10, steps=1, uploads=4), dict(t=.04, ms=.2, uploads=4),
                  dict(t=.05, ms=5, steps=1, uploads=4), dict(t=.08, ms=.3, uploads=4)]
        raw = dict(profile="P2", mode="dashed", updates=2, seconds=.1, frames=frames,
                   trace=dict(ticks=2, update_frames=2, frames=4), phase_frames=0,
                   final_metrics={}, display=[1920, 1080, 96])
        summary = bench.summarize(raw)
        self.assertFalse(summary["issues"])
        self.assertEqual(summary["statistics"]["updated"]["p95"], 10)
        self.assertEqual(summary["statistics"]["idle"]["p95"], .3)
        self.assertEqual(summary["statistics"]["all"]["frames"], 4)
        raw.update(profile="P3", phase_frames=2)
        summary = bench.summarize(raw)
        self.assertFalse(summary["issues"])
        self.assertEqual(summary["statistics"]["static"]["p95"], 10)
        self.assertEqual(summary["statistics"]["phase"]["p95"], 5)
        frames[2]["uploads"] += 1
        self.assertTrue(bench.summarize(raw)["issues"])

    def test_paired_median_limit_regression_and_missing_sample(self):
        records = []
        for role, base in (("baseline", 5.1344), ("candidate", 5.4344)):
            for run in range(1, 6):
                records.append(dict(role=role, run=run, profile="P2", mode="B", issues=[],
                                    statistics={"updated": bench.statistics_ms([base + (run - 3)])}))
        row = bench.compare(records, "P2", "B", "updated", 5)
        self.assertAlmostEqual(row["limit_ms"], 5.4344)
        self.assertAlmostEqual(row["candidate_maximum"], 7.4344)
        self.assertEqual(row["status"], "pass")
        records[7]["statistics"]["updated"] = bench.statistics_ms([5.44])
        self.assertEqual(bench.compare(records, "P2", "B", "updated", 5)["status"], "regression")
        records[7]["statistics"]["updated"] = bench.statistics_ms([])
        self.assertEqual(bench.compare(records, "P2", "B", "updated", 5)["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
