"""Tests for the pure logic in smoothgpu (no GPU, no video files needed).

Run from tools\\scripts:  python -m unittest test_smoothgpu -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import jobs
import smoothgpu as sg


class RemapTests(unittest.TestCase):
    def test_bounds(self):
        self.assertAlmostEqual(sg.remap(0.0), jobs.CURVE_S[0])
        self.assertAlmostEqual(sg.remap(1.0), jobs.CURVE_S[-1])

    def test_monotonic(self):
        vals = [sg.remap(i / 100) for i in range(101)]
        self.assertTrue(all(b >= a for a, b in zip(vals, vals[1:])))


class OutSizeTests(unittest.TestCase):
    def test_1080p_source_fits_1440p_box(self):
        self.assertEqual(sg.out_size(1920, 1080), (2560, 1440))

    def test_even_numbers(self):
        w, h = sg.out_size(1000, 563)
        self.assertEqual((w % 2, h % 2), (0, 0))

    def test_extreme_aspect_ratio_stays_at_least_two(self):
        w, h = sg.out_size(10000, 2)
        self.assertGreaterEqual(w, 2)
        self.assertGreaterEqual(h, 2)


class BuildUniqueTests(unittest.TestCase):
    def test_every_frame_kept_when_all_differ(self):
        n = 6
        diffs = [5.0] * 20
        cam = [[0, 9.0]] * 20
        self.assertEqual(sg.build_unique(n, 0, diffs, cam, set(), False), list(range(n)))

    def test_held_frames_dropped(self):
        n = 6
        diffs = [0.1] * 20
        cam = [[0, 0.0]] * 20
        self.assertEqual(sg.build_unique(n, 0, diffs, cam, set(), False), [0])

    def test_loop_adds_wrap_frame(self):
        n = 4
        diffs = [5.0] * 20
        cam = [[0, 9.0]] * 20
        self.assertEqual(sg.build_unique(n, 0, diffs, cam, set(), True)[-1], n)


class DupThresholdTests(unittest.TestCase):
    def test_default_when_no_gap_data(self):
        self.assertEqual(sg.dup_threshold([]), 1.0)

    def test_env_override(self):
        os.environ["DUP_T"] = "2.5"
        try:
            self.assertEqual(sg.dup_threshold([0.1, 9.0]), 2.5)
        finally:
            del os.environ["DUP_T"]

    def test_finds_gap_inside_cluster(self):
        diffs = [0.3, 0.35, 0.4, 0.45, 0.5] * 50 + [5.0, 5.5, 6.0] * 10
        t = sg.dup_threshold(diffs)
        self.assertTrue(0.5 <= t <= 5.0, t)


class LinearJobsTests(unittest.TestCase):
    def test_cut_stops_interpolation(self):
        uniq = [0, 4, 8]
        jobs = sg.linear_jobs(uniq, {4}, 8, 1.0, 0, 8)
        self.assertEqual(jobs[3][1], None)

    def test_job_count(self):
        jobs = sg.linear_jobs([0, 2, 4], set(), 4, 1.0, 0, 4)
        self.assertEqual(len(jobs), 4)


class PassthroughJobsTests(unittest.TestCase):
    def test_one_job_per_source_frame_in_order(self):
        jobs = sg.passthrough_jobs(5)
        self.assertEqual([j[0] for j in jobs], [0, 1, 2, 3, 4])

    def test_no_interpolation_pairs(self):
        self.assertTrue(all(j[1] is None and j[2] == 0.0 for j in sg.passthrough_jobs(8)))

    def test_empty_clip(self):
        self.assertEqual(sg.passthrough_jobs(0), [])


class LoopJobsTests(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("RETIME")
        os.environ["RETIME"] = "0"

    def tearDown(self):
        if self._old is None:
            del os.environ["RETIME"]
        else:
            os.environ["RETIME"] = self._old

    def test_output_frame_count(self):
        uniq = [0, 2, 4, 6, 8]
        jobs = sg.loop_jobs(None, uniq, 8, 16, 8)
        self.assertEqual(len(jobs), 16)

    def test_every_job_is_valid(self):
        uniq = [0, 2, 4, 6, 8]
        for a, b, s in sg.loop_jobs(None, uniq, 8, 24, 8):
            self.assertTrue(0 <= a < 8)
            self.assertTrue(b is None or 0 <= b < 8)
            self.assertTrue(0.0 <= s <= 1.0)

    def test_static_clip_with_retime_has_no_nan(self):
        import math
        import numpy as np
        os.environ["RETIME"] = "1"
        frames = np.zeros((8, 16, 16, 3), np.uint8)
        jobs_out = sg.loop_jobs(frames, [0, 2, 4, 6, 8], 8, 16, 8)
        self.assertEqual(len(jobs_out), 16)
        for a, b, s in jobs_out:
            self.assertFalse(math.isnan(s))
            self.assertTrue(0.0 <= s <= 1.0)


class UpscalerPathTests(unittest.TestCase):
    def test_known_key_uses_the_registry_path(self):
        self.assertTrue(sg.upscaler_path("animevideo").endswith("realesr-animevideov3.pth"))

    def test_unknown_key_is_refused(self):
        with self.assertRaises(RuntimeError):
            sg.upscaler_path("no_such_model")


class FindLoopTests(unittest.TestCase):
    def test_finds_exact_period(self):
        import numpy as np
        import loopfind
        period, fps = 60, 10.0
        frames = np.stack([np.full((4, 4), (i % period) * 4, np.uint8) for i in range(200)])
        a, b, seam = loopfind.find_loop(frames, fps, 3.5, 7.0)
        self.assertEqual(b - a, period)
        self.assertEqual(seam, 0.0)

    def test_too_short_returns_none(self):
        import numpy as np
        import loopfind
        frames = np.zeros((5, 4, 4), np.uint8)
        self.assertIsNone(loopfind.find_loop(frames, 10.0, 3.5, 7.0))

    def test_static_clip_is_rejected(self):
        import numpy as np
        import loopfind
        frames = np.full((200, 4, 4), 128, np.uint8)
        self.assertIsNone(loopfind.find_loop(frames, 10.0, 3.5, 7.0))

    def test_top_candidates_spaced(self):
        import numpy as np
        import loopfind
        period, fps = 60, 10.0
        frames = np.stack([np.full((4, 4), (i % period) * 4, np.uint8) for i in range(200)])
        top = loopfind.find_top(frames, fps, 3.5, 7.0, k=3)
        self.assertEqual(len(top), 3)
        starts = sorted(c[0] for c in top)
        for x, y in zip(starts, starts[1:]):
            self.assertGreaterEqual(y - x, 8)

    def test_short_clip_gets_a_loop_with_the_default_range(self):
        import numpy as np
        import loopfind
        period, fps = 12, 10.0
        frames = np.stack([np.full((4, 4), (i % period) * 20, np.uint8) for i in range(25)])
        a, b, seam = loopfind.find_loop(frames, fps)
        self.assertEqual(b - a, period)
        self.assertEqual(seam, 0.0)

    def test_length_range_shrinks_for_short_clips(self):
        import loopfind
        self.assertEqual(loopfind.length_range(301, 30.0), (3.5, 7.0))
        lo, hi = loopfind.length_range(61, 30.0)
        self.assertEqual((lo, hi), (1.0, 2.0))

    def test_zero_fps_or_single_frame_returns_empty(self):
        import numpy as np
        import loopfind
        self.assertEqual(loopfind.find_top(np.zeros((1, 4, 4), np.uint8), 30.0), [])
        self.assertEqual(loopfind.find_top(np.zeros((20, 4, 4), np.uint8), 0.0), [])


if __name__ == "__main__":
    unittest.main()
