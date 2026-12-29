"""DPG-PLOT-03 T11 and T14–T18. These tests do not require a viewport."""
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import math
import random
import threading
import unittest

import dpgs.dpgs as d


STYLE = dict(kind="dashed", width=2, phase=0, cap="butt", antialias=False, protect_peaks=False)


class Tail(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        plot = d.add_plot(parent=d.add_window())
        d.add_plot_axis(d.mvXAxis, parent=plot)
        self.y = d.add_plot_axis(d.mvYAxis, parent=plot)

    @staticmethod
    def snapshot(ring):
        return (d.read_series_data(ring), d.get_series_buffer_info(ring),
                d._plot("stream", "accepted", ring))

    def consumers(self, ring):
        a = d.add_line_series([], [], parent=self.y, line_style=STYLE, phase_mode="per_run")
        b = d.add_line_series([], [], parent=self.y)
        d.bind_series_buffer(a, ring)
        d.bind_series_buffer(b, ring)
        return [a, b]

    def test_examples_t14(self):
        ring = d.add_series_buffer(4, tag="xy")
        lines = self.consumers(ring)

        def xy(letters):
            xs = [ord(c) for c in letters]
            return [xs, [-x for x in xs]]

        rows = [("ABC", "ABC", 0, 0, 3), ("DE", "ABDE", 0, 0, 4),
                ("FG", "BDFG", 1, 1, 5), ("H", "BDFH", 0, 1, 5),
                ("IJKLM", "JKLM", 4, 5, 9)]
        for rev, (packet, kept, dropped, first, end) in enumerate(rows, 1):
            result = d.append_series_data(ring, xy(packet), expected_revision=rev-1,
                                          replace_tail=int(rev > 1))
            self.assertEqual(result, dict(written=len(packet), size=len(kept),
                                          dropped=dropped, revision=rev))
            self.assertEqual(d.get_series_buffer_info(ring), dict(
                channels=2, capacity=4, size=len(kept), revision=rev, dropped_total=first,
                first_index=first, next_index=end, x_start=None, x_step=None))
            self.assertEqual(d.read_series_data(ring), xy(kept))
            self.assertEqual(d.get_values(lines), [xy(kept)] * 2)

    def test_independent_model_t14_t15(self):
        rng = random.Random(102301)
        for capacity in (1, 4, 37):
            ring = d.add_series_buffer(capacity)
            lines = self.consumers(ring)
            model = deque(maxlen=capacity)
            revision = next_index = total_dropped = 0
            for step in range(1200):
                if step and step % 103 == 0:
                    d.clear_series_buffer(ring)
                    revision += bool(model)
                    model.clear()
                    next_index = total_dropped = 0
                replace = rng.randrange(2) if model else 0
                k = rng.randrange(replace, capacity + 4)
                packet = [[rng.randrange(-3, 4) for _ in range(k)], [rng.random() for _ in range(k)]]
                result = d.append_series_data(ring, packet, replace_tail=replace,
                                              expected_revision=revision)
                if replace:
                    model.pop()
                    next_index -= 1
                dropped = 0
                for pair in zip(*packet):
                    dropped += len(model) == capacity
                    model.append(pair)
                    next_index += 1
                total_dropped += dropped
                revision += bool(k)
                self.assertEqual(result, dict(written=k, dropped=dropped,
                                              size=len(model), revision=revision))
                info = d.get_series_buffer_info(ring)
                self.assertEqual((info["first_index"], info["next_index"], info["dropped_total"]),
                                 (next_index - len(model), next_index, total_dropped))
                expected = list(map(list, zip(*model))) if model else [[], []]
                self.assertEqual(d.read_series_data(ring), expected)
                self.assertEqual(d.get_values(lines), [expected, expected])

    def test_empty_and_repeated_t15(self):
        ring = d.add_series_buffer(1)
        self.assert_unchanged(ring, ValueError, [[1], [1]], replace_tail=1)
        for rev in range(1, 4):
            result = d.append_series_data(ring, [[1], [1]], replace_tail=int(rev > 1))
            self.assertEqual(result, dict(written=1, size=1, dropped=0, revision=rev))
            self.assertEqual(d.get_series_buffer_info(ring)["next_index"], 1)
        before = self.snapshot(ring)
        self.assertEqual(d.append_series_data(ring, [[], []], replace_tail=0),
                         dict(written=0, size=1, dropped=0, revision=3))
        self.assertEqual(self.snapshot(ring), before)
        self.assert_unchanged(ring, ValueError, [[], []], replace_tail=1)
        self.assert_unchanged(ring, RuntimeError, [[], []], expected_revision=2)

    def assert_unchanged(self, ring, error, columns, **kwargs):
        before = self.snapshot(ring)
        with self.assertRaises(error):
            d.append_series_data(ring, columns, **kwargs)
        self.assertEqual(self.snapshot(ring), before)

    def test_errors_t16(self):
        ring = d.add_series_buffer(2)
        good = [[1], [2]]
        d.append_series_data(ring, good)
        for r in (False, True, 1., "1", None, [], object()):
            self.assert_unchanged(ring, TypeError, good, replace_tail=r)
        for r in (-1, 2, 1 << 64):
            self.assert_unchanged(ring, ValueError, good, replace_tail=r)
        for expected, error in [(True, TypeError), (1., TypeError), (-1, ValueError),
                                (1 << 64, ValueError), ((1 << 64) - 1, RuntimeError)]:
            self.assert_unchanged(ring, error, good, expected_revision=expected, replace_tail=1)
        for packet, error in [
            ([[1, 2], [1, "invalid"]], TypeError),
            ([[0, 1, 2], [False, 1, 2]], TypeError),
            ([[math.nan, 1, 2], [1, 2, 3]], ValueError),
            ([[math.inf], [2]], ValueError),
            ([[1]], ValueError),
            ([[1], [2, 3]], ValueError),
            ([array("i", [1]), [1]], TypeError),
            ([memoryview(array("d", [1., 2.]))[::-1], [1, 2]], ValueError),
            ([memoryview(bytearray(16)).cast("d", shape=(1, 2)), [1, 2]], ValueError),
        ]:
            self.assert_unchanged(ring, error, packet, replace_tail=1)
        for opts, columns in [(dict(channels=3), [[1], [2], [3]]),
                              (dict(x_start=1., x_step=.5), [[1]])]:
            other = d.add_series_buffer(2, **opts)
            d.append_series_data(other, columns, replace_tail=0)
            self.assert_unchanged(other, ValueError, columns, replace_tail=1)
        with self.assertRaises(KeyError):
            d.append_series_data("unknown", good, replace_tail=1)
        with self.assertRaises(ValueError):
            d.append_series_data(self.y, good, replace_tail=1)
        with self.assertRaises(TypeError):
            d.append_series_data(ring, good, 1)

    def test_typed_t16(self):
        ring = d.add_series_buffer(3)
        d.append_series_data(ring, [[0], [1]])
        x = array("d", [3.125, -1, 3.125, -2, -4.25])
        y = array("f", [math.nan, 1, math.inf, 1, -math.inf])
        d.append_series_data(ring, (memoryview(x)[::2], memoryview(y)[::2]), replace_tail=1)
        x[0] = y[0] = 0
        xs, ys = d.read_series_data(ring)
        self.assertEqual(xs, [3.125, 3.125, -4.25])
        self.assertTrue(math.isnan(ys[0]))
        self.assertEqual(ys[1:], [math.inf, -math.inf])

    def test_writers_and_readers_t17(self):
        ring = d.add_series_buffer(4)
        lines = self.consumers(ring)
        d.append_series_data(ring, [[0], [0]])
        barrier = threading.Barrier(3, timeout=10)

        def publish(k):
            barrier.wait()
            try:
                d.append_series_data(ring, [[k]*4, [-k]*4], replace_tail=1, expected_revision=1)
                return True
            except RuntimeError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            writers = [pool.submit(publish, k) for k in (1, 2)]
            barrier.wait()
            for _ in range(100):
                a, b = d.get_values(lines)
                self.assertEqual(a, b)
                self.assertEqual(a[1], [-x for x in a[0]])
                self.assertEqual(len(set(a[0])), 1)
            self.assertEqual(sum(f.result(timeout=10) for f in writers), 1)
        self.assertEqual(d.get_series_buffer_info(ring)["revision"], 2)

    def test_delayed_writer_t17_t18(self):
        for case in ("replace", "append", "clear", "delete", "alias", "context", "ordinary"):
            with self.subTest(case=case):
                entered, resume = threading.Event(), threading.Event()

                class Slow:
                    def __float__(self):
                        entered.set()
                        if not resume.wait(10):
                            raise TimeoutError("stalled conversion")
                        return 2.

                tag = "delayed"
                uid = d.add_series_buffer(4)
                d.add_alias(tag, uid)
                initial = [[1], [1]]
                d.append_series_data(tag, initial)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    writer = pool.submit(d.append_series_data, tag, [[2], [Slow()]],
                                         replace_tail=int(case != "ordinary"))
                    try:
                        self.assertTrue(entered.wait(5))
                        if case == "clear":
                            d.clear_series_buffer(tag)
                        elif case in ("context", "delete", "alias"):
                            if case == "context":
                                d.destroy_context()
                                d.create_context()
                            elif case == "delete":
                                d.delete_item(uid)
                            else:
                                d.remove_alias(tag)
                            d.add_series_buffer(4, tag=tag if case == "alias" else uid)
                            if case != "alias":
                                d.add_alias(tag, uid)
                            d.append_series_data(tag, [[4], [4]])
                        else:
                            # Same index and same values, but a different write.
                            d.append_series_data(tag, initial, replace_tail=int(case == "replace"))
                        before = self.snapshot(tag)
                    finally:
                        resume.set()
                    if case == "ordinary":
                        self.assertEqual(writer.result(timeout=10)["revision"], 3)
                        self.assertEqual(d.read_series_data(tag), [[1, 1, 2], [1, 1, 2]])
                    else:
                        with self.assertRaises(RuntimeError):
                            writer.result(timeout=10)
                        self.assertEqual(self.snapshot(tag), before)
                        if case == "alias":
                            self.assertEqual(d.read_series_data(uid), initial)
                d.delete_item(tag)

    def test_continue_t11(self):
        ring = d.add_series_buffer(3)
        line = d.add_uniform_line_series([3, 4], line_style=STYLE, phase_mode="per_run", parent=self.y)
        self.assertEqual(d.get_item_configuration(line)["phase_mode"], "per_run")
        before = d.get_value(line)
        with self.assertRaises(ValueError):
            d.bind_series_buffer(line, ring, continue_signal=True)
        d.append_series_data(ring, before)
        for opts, error in [({}, ValueError), (dict(continue_signal=0), TypeError),
                            (dict(continue_signal=True, channels=[0, 2]), ValueError)]:
            with self.assertRaises(error):
                d.bind_series_buffer(line, ring, **opts)
            self.assertEqual(d.get_value(line), before)
        d.bind_series_buffer(line, ring, continue_signal=True)
        d.append_series_data(ring, [[2, 3], [5, 6]], replace_tail=1)
        d.unbind_series_buffer(line, keep_data=True)
        self.assertEqual(d.get_value(line), [[0, 2, 3], [3, 5, 6]])
        d.bind_series_buffer(line, ring, continue_signal=True)
        d.delete_item(ring)
        self.assertEqual(d.get_value(line), [[], []])

    def test_incompatible_continue_t11(self):
        ring = d.add_series_buffer(3)
        d.append_series_data(ring, [[1], [1]])
        opts = dict(phase_mode="per_run", line_style=STYLE, parent=self.y)
        source = d.add_line_series([1], [1], **opts)
        copy = d.add_line_series([], [], source=source, **opts)
        for series in (source, copy, d.add_line_series([], [], **opts),
                       d.add_line_series([1], [1], line_style=STYLE, parent=self.y),
                       d.add_line_series([1], [1], phase_mode="per_run", parent=self.y),
                       d.add_scatter_series([1], [1], parent=self.y)):
            before = d.get_value(series)
            with self.assertRaises(ValueError):
                d.bind_series_buffer(series, ring, continue_signal=True)
            self.assertEqual(d.get_value(series), before)
        empty = d.add_line_series([], [], parent=self.y)
        d.internal_dpg.bind_series_buffer(empty, ring)
        self.assertEqual(d.get_value(empty), [[1], [1]])


if __name__ == "__main__":
    unittest.main()
