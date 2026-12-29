"""Repeat in separate processes with and without --enabled to assess retained resources."""
import argparse
import csv
import gc
from pathlib import Path
import tempfile
from bench import memory
from support import d, show, frame, stats


def measure(out, enabled, cycles, batches):
    out.mkdir(exist_ok=True, parents=True)
    legacy = not hasattr(d, "get_file_drop_api_version")
    if enabled and legacy:
        raise ValueError("This baseline has no file drop support")
    name = "baseline" if legacy else "enabled" if enabled else "disabled"
    with tempfile.TemporaryDirectory() as directory, (out/f"memory-{name}.csv").open("w", newline="") as log:
        writer = csv.writer(log)
        writer.writerow(["cycle","stage","private_bytes","handles","delivered","occluded"])
        paths = [Path(directory)/f"file{i}.csv" for i in range(10)]
        for p in paths:
            p.touch()

        def sample(i, label):
            m = memory()
            writer.writerow([i,label,m["private"],m["handles"],count,occluded])

        count = occluded = 0

        def receive(sender, data, user_data):
            nonlocal count
            assert len(data["paths"]) == 10
            count += 1

        sample(0, "initial")
        for i in range(1,cycles+1):
            count = occluded = 0
            d.create_context()
            try:
                with d.window(pos=(0,0), width=360, height=180):
                    d.add_text("File drop lifecycle test")
                src = show(manual=True,visible=True,width=1280,height=720,border=False)
                if enabled:
                    d.set_viewport_file_drop_callback(receive)
                for _ in range(5):
                    frame()
                sample(i, "warm")
                for _ in range(batches):
                    if enabled:
                        assert src.drop(paths) == 1
                    frame()
                if enabled:
                    d.set_viewport_file_drop_callback(None)
                frame()
                occluded = d.get_line_style_metrics()["occluded"]
                m = stats() if not legacy else dict.fromkeys(("accepted","delivered","bytes","pending","errors",
                    "registrations","revocations","ole_starts","ole_ends"),0)
                assert count == m["accepted"] == m["delivered"] == (batches if enabled else 0)
                assert m["bytes"] == m["pending"] == m["errors"] == 0
                assert m["registrations"] == m["revocations"] == int(enabled)
                assert m["ole_starts"] == m["ole_ends"] == int(enabled)
                sample(i, "drained")
            finally:
                d.destroy_context()
            gc.collect()
            sample(i, "closed")
            log.flush()
            if i%5 == 0:
                print(name,i,flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--enabled", action="store_true")
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument("--batches", type=int, default=20)
    p = parser.parse_args()
    measure(p.out,p.enabled,p.cycles,p.batches)
