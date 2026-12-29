"""T15. Run after installing the candidate and compiling source.cpp."""
import argparse
import json
from pathlib import Path
from statistics import median
from support import d, show, frame, stats
from bench import memory


def run(count, toggles):
    def callback(*args):
        raise AssertionError("Unexpected successful drop during cancellation test")

    result = {"contexts": 0, "toggles": 0, "active_closes": 0}
    result["closed"] = []
    for i in range(count):
        d.create_context()
        try:
            assert d.get_file_drop_status()["state"] == "disabled"
            with d.window():
                d.add_button(file_drop_callback=callback)
            src = show()
            d.set_viewport_file_drop_callback(callback)
            frame()
            assert d.get_file_drop_status()["target_count"] == 2
            assert stats()["registrations"] == 1
            if i % 2:
                assert src.send(0) == 1
                assert d.get_file_drop_status()["active"]
                result["active_closes"] += 1
        finally:
            d.destroy_context()
        result["contexts"] += 1
        result["closed"].append(dict(context=i+1,**memory()))
        if (i + 1) % 10 == 0:
            print("Contexts", i + 1, flush=True)
    d.create_context()
    try:
        src = show()
        result["samples"] = [dict(toggles=0, **memory())]
        for i in range(toggles):
            d.set_viewport_file_drop_callback(callback)
            frame()
            assert d.get_file_drop_status()["state"] == "ready"
            if i % 2:
                assert src.send(0) == 1
            d.set_viewport_file_drop_callback(None)
            frame()
            status = d.get_file_drop_status()
            assert status["state"] == "disabled" and not status["active"]
            assert not status["target_count"]
            result["toggles"] += 1
            if (i+1) % 100 == 0 or i in (0,9):
                result["samples"].append(dict(toggles=i+1,**memory()))
        m = stats()
        assert m["registrations"] == m["revocations"] == toggles
        assert m["ole_starts"] == m["ole_ends"] == toggles
        assert m["bytes"] == m["pending"] == m["errors"] == 0
        result.update(counters=m, passed=True)
        if count >= 20:
            # Exclude graphics initialization. Compare medians, since Windows
            # can create and retire small groups of runtime handles asynchronously.
            samples = [v["handles"] for v in result["closed"]]
            span = max(5,count//10)
            early = median(samples[5:5+span])
            late = median(samples[-span:])
            growth = (late-early)/(count-5-span)
            result.update(early_handles=early,late_handles=late,handles_per_context=growth)
            # The regression adds four handles every cycle. Fail even for
            # sustained growth of one per cycle, while allowing isolated spikes.
            result["passed"] = growth < 1.0
    finally:
        d.destroy_context()
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--contexts", type=int, default=100)
    p.add_argument("--toggles", type=int, default=1000)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    result = run(args.contexts,args.toggles)
    args.out.write_text(json.dumps(result,indent=2),"utf8")
    if not result["passed"]:
        raise SystemExit("Handle count still grows with viewport recreation")
