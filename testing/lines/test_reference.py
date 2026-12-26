import math
import unittest

if __package__:
    from .reference import layout
else:
    from reference import layout


class ReferenceTests(unittest.TestCase):
    def assertCoordinates(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for point, target in zip(actual, expected):
            self.assertLessEqual(math.dist(point, target), 1e-10)

    def test_twenty_periods(self):
        # Independently tabulated period, dash boundaries, and dot offsets.
        cases = [
            ("dashed", 12, (0, 8), ()),
            ("dotted", 6, (), (0,)),
            ("dash_dot", 18, (0, 10), (14,)),
            ("dash_dot_dot", 22, (0, 10), (14, 18)),
        ]
        diagonal = 1 / math.sqrt(2)
        for dx, dy in [(1, 0), (diagonal, diagonal), (0, 1)]:
            for dpi in [1, 1.5, 2]:
                for style, period, edges, centers in cases:
                    with self.subTest(style=style, direction=(dx, dy), dpi=dpi):
                        length = 20 * period
                        run, = layout([(0, 0), (dx * length, dy * length)], style, dpi=dpi)

                        def expected(offsets):
                            distances = (k * period + offset for k in range(20) for offset in offsets)
                            return [(dx * s * dpi, dy * s * dpi) for s in distances]

                        self.assertCoordinates([p for dash in run.dashes for p in dash],
                                               expected(edges))
                        dots = expected(centers)
                        if style == "dotted":
                            dots.append((dx * length * dpi, dy * length * dpi))
                        self.assertCoordinates(run.dots, dots)

    def test_corner_and_translation(self):
        for x in [0, -37]:
            run, = layout([(x, 0), (x + 253, 0), (x + 253, 547)], "dashed")
            self.assertEqual(run.length, 800)
            self.assertCoordinates(run.dashes[21], [(x + 252, 0), (x + 253, 0), (x + 253, 7)])
            self.assertCoordinates(run.dashes[22], [(x + 253, 11), (x + 253, 19)])
            self.assertCoordinates(run.dashes[-1], [(x + 253, 539), (x + 253, 547)])

    def test_phase(self):
        for phase in [1, 13, -11]:
            run, = layout([(0, 0), (16, 0)], "dashed", phase=phase)
            self.assertEqual(run.dashes, [[(0, 0), (7, 0)], [(11, 0), (16, 0)]])

    def test_peaks_and_plateaus(self):
        for y in [8, -8]:
            points = [(0, 0), (6, y), (12, 0)]
            self.assertEqual(layout(points, "dashed")[0].peaks, [])
            run, = layout(points, "dashed", protect_peaks=True)
            self.assertEqual(run.peaks, [(6, y)])
            plateau = [(0, 0), (6, y), (6.5, y), (7, y), (12, 0)]
            run, = layout(plateau, "dashed", protect_peaks=True)
            self.assertEqual(run.peaks, [(6, y), (7, y)])

    def test_peak_threshold_and_coverage(self):
        for left, right, visible in [(0, 0, True), (0.01, 0, False),
                                     (0, 0.01, False), (0, 6, False)]:
            points = [(0, left), (9, 3), (18, right)]
            run, = layout(points, "dashed", protect_peaks=True, dpi=2)
            self.assertEqual(run.peaks, [(18, 6)] if visible else [])
        for style, phase in [("dashed", 4), ("dotted", 2)]:
            run, = layout([(0, 0), (6, 8), (12, 0)], style, phase=phase, protect_peaks=True)
            self.assertEqual(run.peaks, [])

    def test_breaks_reset_phase(self):
        for value in [math.nan, math.inf, -math.inf]:
            for gap in [(value, 0), (0, value)]:
                with self.subTest(gap=gap):
                    points = [(0, 0), (9, 0), gap, (20, 0), (29, 0)]
                    first, second = layout(points, "dashed", phase=2)
                    self.assertEqual(first.dashes, [[(0, 0), (6, 0)]])
                    self.assertEqual(second.dashes, [[(20, 0), (26, 0)]])

    def test_duplicates_and_vertical_segments(self):
        xs = [0, 1, 1, 1, 2, 3, 4, 5]
        ys = [0, 0, 5, 5, 5, math.nan, 2, 2]
        first, second = layout(zip(xs, ys), "dashed")
        self.assertEqual((first.length, second.length), (7, 1))
        self.assertEqual(first.dashes, [[(0, 0), (1, 0), (1, 5), (2, 5)]])
        self.assertEqual(second.dashes, [[(4, 2), (5, 2)]])
        first, second = layout(zip(xs, ys), "dotted")
        self.assertEqual(first.dots, [(0, 0), (1, 5)])
        self.assertEqual(second.dots, [(4, 2)])
