"""T05, T06 and the streaming part of T15. Run against an installed wheel."""
import math
import random
import threading
import unittest
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import dearpygui.dearpygui as d


DASHES = dict(kind="dashed", width=2, phase=0, cap="butt", antialias=False, protect_peaks=False)


class Streaming(unittest.TestCase):
    def setUp(self):
        d.create_context()
        self.addCleanup(d.destroy_context)
        self.window = d.add_window()
        plot = d.add_plot(parent=self.window)
        d.add_plot_axis(d.mvXAxis, parent=plot)
        self.axis = d.add_plot_axis(d.mvYAxis, parent=plot)

    def test_reference_model_t05(self):
        rng = random.Random(1700000000)
        for capacity in (1, 4, 5000):
            for uniform in (False, True):
                options = dict(x_start=1700000000.25, x_step=-.125) if uniform else {}
                tag = d.add_series_buffer(capacity, channels=3, **options)
                model = deque(maxlen=capacity)
                next_index = rev = 0
                for index in range(10_000):
                    if rng.randrange(200) == 0:
                        rev += bool(model)
                        next_index = 0
                        model.clear()
                        d.clear_series_buffer(tag)
                    else:
                        k = rng.randrange(8)
                        if index in (0, 9000):
                            k = capacity + 9
                        x = ([options["x_start"] + (next_index + i) * options["x_step"] for i in range(k)]
                             if uniform else [rng.randrange(20) for _ in range(k)])
                        a = [rng.random() for _ in range(k)]
                        b = [v + .5 for v in a]
                        before = len(model)
                        model.extend(zip(x, a, b))
                        data = [a, b] if uniform else [x, a, b]
                        result = d.append_series_data(tag, data, expected_revision=rev)
                        next_index += k
                        rev += bool(k)
                        self.assertEqual(result, dict(written=k, dropped=before + k - len(model),
                                                      size=len(model), revision=rev))
                    self.assertEqual(d.get_series_buffer_info(tag), dict(
                        capacity=capacity, size=len(model), channels=3,
                        first_index=next_index - len(model), next_index=next_index,
                        revision=rev, dropped_total=next_index - len(model),
                        x_start=options.get("x_start"), x_step=options.get("x_step")))
                    # Check all columns after each operation. Cover offsets past the end too.
                    expected = list(map(list, zip(*model))) if model else [[], [], []]
                    self.assertEqual(d.read_series_data(tag), expected)
                    start = rng.randrange(len(model) + 2)
                    count = rng.randrange(6)
                    self.assertEqual(d.read_series_data(tag, start=start, count=count),
                                     [c[start:start+count] for c in expected])
                d.clear_series_buffer(tag)
                before = d.get_series_buffer_info(tag)
                d.clear_series_buffer(tag)
                self.assertEqual(d.get_series_buffer_info(tag), before)
                self.assertEqual(d.read_series_data(tag), [[], [], []])
                d.delete_item(tag)

    def test_registry_and_atomicity(self):
        with d.value_registry(tag="signals") as parent:
            first = d.add_series_buffer(4, tag="points")
            self.assertEqual(d.get_item_parent(first), parent)
        self.assertEqual(first, "points")
        for opt, error in [
            (dict(channels=6), ValueError), (dict(channels=True), TypeError),
            (dict(parent=self.window), ValueError), (dict(parent="missing"), KeyError),
            (dict(x_start=0), ValueError), (dict(x_step=1), ValueError),
            (dict(x_start=0, x_step=0), ValueError), (dict(x_start=0, x_step=math.inf), ValueError),
        ]:
            with self.assertRaises(error):
                d.add_series_buffer(1, tag="invalid", **opt)
            self.assertFalse(d.does_item_exist("invalid"))
        for capacity, error in [(0, ValueError), (-1, ValueError), (2**31, ValueError),
                                ("4", TypeError), (True, TypeError)]:
            with self.assertRaises(error):
                d.add_series_buffer(capacity)
        d.append_series_data(first, [[0, 1, 2], [10, 11, 12]])
        self.assertEqual(d.append_series_data(first, [[3, 4, 5], [13, 14, 15]]),
                         dict(written=3, dropped=2, size=4, revision=2))
        info = d.get_series_buffer_info(first)
        self.assertEqual(info["first_index"], 2)
        self.assertEqual(info["dropped_total"], 2)
        data = [[2, 3, 4, 5], [12, 13, 14, 15]]
        self.assertEqual(d.read_series_data(first), data)
        for columns, error in [
            ([[math.nan] + [1]*5, [3]*6], ValueError),
            ([[0]*6, ["lost"] + [1]*5], TypeError),
            ([[0, 1], [1]], ValueError), ([[0]], ValueError),
            ([[0], [False]], TypeError), ([[1], array("i", [1])], TypeError),
            ([memoryview(array("d", [1, 2]))[::-1], [0, 1]], ValueError),
            ([memoryview(bytearray(16)).cast("d", shape=(1, 2)), [0]], ValueError),
        ]:
            with self.assertRaises(error):
                d.append_series_data(first, columns)
            self.assertEqual(d.get_series_buffer_info(first), info)
            self.assertEqual(d.read_series_data(first), data)
        with self.assertRaises(RuntimeError):
            d.append_series_data(first, [[1], [1]], expected_revision=1)
        self.assertEqual(d.read_series_data(first), data)
        d.delete_item(parent)
        with self.assertRaises(KeyError):
            d.get_series_buffer_info(first)

    def test_strides_and_grid(self):
        tag = d.add_series_buffer(4)
        x = array("d", [1700000000.125, -1, 1700000000.25, -2])
        y = array("f", [.25, -1, .5, -1])
        d.append_series_data(tag, (memoryview(x)[::2], memoryview(y)[::2]))
        x[0] = y[0] = 0
        expected = [[1700000000.125, 1700000000.25], [.25, .5]]
        self.assertEqual(d.read_series_data(tag), expected)
        d.read_series_data(tag)[1].clear()
        self.assertEqual(d.read_series_data(tag), expected)
        for opt in (dict(start=-1), dict(count=-1)):
            with self.assertRaises(ValueError):
                d.read_series_data(tag, **opt)
        d.append_series_data(tag, [[1, 2, 3], [math.inf, -math.inf, math.nan]])
        values = d.read_series_data(tag)[1]
        self.assertEqual(values[:3], [.5, math.inf, -math.inf])
        self.assertTrue(math.isnan(values[3]))
        for origin, step in [(1e308, 1e308), (2**54, 1.)]:
            tag = d.add_series_buffer(4, x_start=origin, x_step=step)
            d.append_series_data(tag, [[1.]])
            with self.assertRaises(ValueError):
                d.append_series_data(tag, [[2.]])
            self.assertEqual(d.read_series_data(tag), [[float(origin)], [1.]])
            with self.assertRaises(ValueError):
                d.add_uniform_line_series([1., 2.], parent=self.axis, x_start=origin, x_step=step)
        tag = d.add_uniform_line_series(array("d", [1., 2.]), parent=self.axis,
                                        x_start=4, x_step=-.25, line_style=DASHES)
        self.assertEqual(d.get_value(tag), [[4., 3.75], [1., 2.]])
        d.set_value(tag, [[1., 6.], [8., 2.]])
        self.assertEqual(d.get_value(tag), [[1., 6.], [8., 2.]])

    def test_numpy_if_installed(self):
        try:
            import numpy as np
        except ImportError:
            return  # The list-only installation is an explicit test environment.
        tag = d.add_series_buffer(3)
        xs = np.asarray([1700000000.125, 0., 1700000000.25, 0.], dtype=np.float64)
        ys = np.asarray([.25, 0., .5, 0.], dtype=np.float32)
        d.append_series_data(tag, [xs[::2], ys[::2]])
        self.assertEqual(d.read_series_data(tag), [xs[::2].tolist(), ys[::2].tolist()])
        d.append_series_data(tag, [xs.astype(">f8")[::2], ys.astype(">f4")[::2]])
        self.assertEqual(d.read_series_data(tag, start=1), [xs[::2].tolist(), ys[::2].tolist()])
        with self.assertRaises(ValueError):
            d.append_series_data(tag, [xs.reshape((2, 2)), ys])
        with self.assertRaises(ValueError):
            d.append_series_data(tag, [xs, ys[::-1]])
        with self.assertRaises(TypeError):
            d.append_series_data(tag, [xs.astype(np.int64), ys])

    def test_consumers_and_sources(self):
        tag = d.add_series_buffer(3, channels=3)
        d.append_series_data(tag, [[0, 1, 2, 3], [5, 6, 7, 8], [9, 10, 11, 12]])
        a = d.add_line_series([], [], tag="a", parent=self.axis, line_style=DASHES)
        b = d.add_shade_series([], [], parent=self.axis)
        c = d.add_shade_series([], [], parent=self.axis, reference=.25)
        d.bind_series_buffer(a, tag, channels=(0, 2))
        d.bind_series_buffer(b, tag)
        d.bind_series_buffer(c, tag)
        data = d.read_series_data(tag)
        selected = [data[0], data[2]]
        self.assertEqual(d.get_values([a, b, c]), [selected, data, data[:2]])
        untouched = d.get_item_configuration(a)
        for kwargs in (dict(y=[]), dict(x=[]), dict(source=c), dict(skip_nan=True),
                       dict(segments=True), dict(loop=True), dict(shaded=True)):
            with self.assertRaises(ValueError):
                d.configure_item(a, show=False, **kwargs)
            self.assertEqual(d.get_item_configuration(a), untouched)
        with self.assertRaises(ValueError):
            d.configure_item(b, show=False, reference=1)
        with self.assertRaises(ValueError):
            d.configure_item(c, show=False, reference=None)
        with self.assertRaises(ValueError):
            d.set_value(a, [[1], [1]])
        with self.assertRaises(ValueError):
            d.add_line_series([], [], parent=self.axis, tag="conflict", source=a)
        self.assertFalse(d.does_item_exist("conflict"))
        other = d.add_line_series([], [], parent=self.axis)
        with self.assertRaises(ValueError):
            d.configure_item(other, show=False, source=a)
        self.assertTrue(d.get_item_configuration(other)["show"])
        consumer = d.add_line_series([], [], source=other, parent=self.axis)
        for item in (other, consumer, a, self.axis):
            with self.assertRaises(ValueError):
                d.bind_series_buffer(item, tag)
        d.unbind_series_buffer(b, keep_data=False)
        self.assertEqual(d.get_value(b), [[], [], []])
        d.configure_item(b, reference=1.)
        self.assertEqual(d.get_value(b), [[], []])
        d.unbind_series_buffer(c, keep_data=True)
        d.configure_item(c, reference=None, y2=data[2])
        self.assertEqual(d.get_values([b, c]), [[[], []], data])
        d.configure_item(c, reference=.25, y2=[])
        self.assertEqual(d.get_value(c), data[:2])
        d.set_value(c, [[], []])
        d.bind_series_buffer(c, tag)
        d.unbind_series_buffer(a)
        self.assertEqual(d.get_value(a), selected)
        d.delete_item(b)
        d.append_series_data(tag, [[4], [9], [13]])
        self.assertEqual(d.get_value(a), selected)
        self.assertEqual(d.get_value(c), [[2, 3, 4], [7, 8, 9]])
        d.delete_item(tag)
        self.assertEqual(d.get_value(c), [[], []])
        d.set_value(c, [[0.], [1.]])

    def test_concurrent_commit_t15(self):
        ring = d.add_series_buffer(8)
        barrier = threading.Barrier(4, timeout=5)

        def publish(k):
            barrier.wait()
            try:
                d.append_series_data(ring, [[k]*8, [-k]*8], expected_revision=0)
                return True
            except RuntimeError:
                return False

        def read():
            barrier.wait()
            for _ in range(100):
                x, y = d.read_series_data(ring)
                self.assertEqual(y, [-v for v in x])
                self.assertIn(len(x), (0, 8))
                self.assertLessEqual(len(set(x)), 1)

        with ThreadPoolExecutor(max_workers=4) as pool:
            writers = [pool.submit(publish, k) for k in (1, 2)]
            readers = [pool.submit(read) for _ in range(2)]
            self.assertEqual(sum(f.result(timeout=10) for f in writers), 1)
            for future in readers:
                future.result(timeout=10)
        self.assertEqual(d.get_series_buffer_info(ring)["revision"], 1)

    def test_replacement_during_validation_t15(self):
        for recreate in (False, True):
            entered, unblock = threading.Event(), threading.Event()

            class SlowSample:
                def __float__(self):
                    entered.set()
                    if not unblock.wait(10):
                        raise TimeoutError("validation blocked")
                    return 1.0

            tag = d.add_series_buffer(4, tag="reuse")
            with ThreadPoolExecutor(max_workers=1) as pool:
                old = pool.submit(d.append_series_data, tag, [[1.]*20000, [SlowSample()] + [2.]*19999])
                try:
                    self.assertTrue(entered.wait(5))
                    if recreate:
                        d.destroy_context()
                        d.create_context()
                    else:
                        d.delete_item(tag)
                    d.add_series_buffer(4, tag=tag)
                finally:
                    unblock.set()
                with self.assertRaises(RuntimeError):
                    old.result(timeout=10)
            self.assertEqual(d.read_series_data(tag), [[], []])
            d.delete_item(tag)

    def test_cycles_t15(self):
        for _ in range(100):
            tag = d.add_series_buffer(4, tag="again")
            d.append_series_data(tag, [[1.], [2.]])
            d.destroy_context()
            d.create_context()
            self.assertFalse(d.does_item_exist("again"))


if __name__ == "__main__":
    unittest.main()
