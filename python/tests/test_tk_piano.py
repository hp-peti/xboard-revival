"""Tk zone map helpers (no display needed) and the Tk front end's choice of ttk theme."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from xboard.gui_tk import pick_theme  # noqa: E402
from xboard.tk_piano import SHADOW_PX, at, bands, mix, snap  # noqa: E402


class BandsTest(unittest.TestCase):
    def test_bands_cover_the_key_without_gaps(self):
        for height, radius in ((70, 3.0), (44.1, 2.1), (20, 0)):
            b = bands(height, radius)
            self.assertEqual(b[0][0], 0)
            self.assertAlmostEqual(b[-1][1], height)
            for (_, bottom, _), (top, _, _) in zip(b, b[1:]):
                self.assertEqual(bottom, top)

    def test_fine_bands_under_the_cover_and_at_the_front(self):
        b = bands(70, 3.0)
        self.assertTrue(all(y1 - y0 == 1 for y0, y1, _ in b[:SHADOW_PX]))     # the shadow fades per pixel
        self.assertTrue(all(y1 - y0 == 1 for y0, y1, _ in b[-3:]))             # the rounded front edge
        insets = [i for _, _, i in b]
        self.assertTrue(all(i == 0 for i in insets[:-3]))
        self.assertTrue(insets[-3] < insets[-2] < insets[-1] <= 3.0)

    def test_gradient(self):
        stops = ((0, (0, 0, 0)), (0.5, (100, 100, 100)), (1, (100, 100, 100)))
        self.assertEqual(at(stops, 0.25), (50, 50, 50))
        self.assertEqual(at(stops, 0.9), (100, 100, 100))
        self.assertEqual(mix((0, 0, 0), (255, 255, 255), 0.2), (51, 51, 51))


class SnapTest(unittest.TestCase):
    def test_few_whole_points_close_to_the_curve(self):
        import math
        pts = [(10 + i * 0.5, 80 - 60 * (i / 360) ** 3) for i in range(361)]      # a dense, smooth curve
        flat = snap(pts, 0.4)
        xy = list(zip(flat[::2], flat[1::2]))
        self.assertTrue(all(isinstance(v, int) for v in flat))
        self.assertEqual(xy[0], (10, 80))
        self.assertEqual(xy[-1], (190, 20))
        self.assertLess(len(xy), 40)                                             # long segments, few joints
        self.assertTrue(all(a != b for a, b in zip(xy, xy[1:])))

        def dist(p, a, b):
            (px, py), (ax, ay), (bx, by) = p, a, b
            t = max(0.0, min(1.0, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
            return math.hypot(px - ax - t * (bx - ax), py - ay - t * (by - ay))
        worst = max(min(dist(p, a, b) for a, b in zip(xy, xy[1:])) for p in pts)
        self.assertLess(worst, 0.4 + 0.71)                                        # tolerance + rounding


class ThemeTest(unittest.TestCase):
    def test_native_theme_per_platform(self):
        self.assertEqual(pick_theme(('aqua', 'clam', 'alt', 'default', 'classic'), 'darwin'), 'aqua')
        self.assertEqual(pick_theme(('winnative', 'clam', 'alt', 'default', 'classic', 'vista', 'xpnative'), 'win32'),
                         'vista')
        self.assertEqual(pick_theme(('winnative', 'clam', 'xpnative'), 'win32'), 'xpnative')
        self.assertEqual(pick_theme(('clam', 'alt', 'default', 'classic'), 'linux'), 'clam')


if __name__ == '__main__':
    unittest.main()
