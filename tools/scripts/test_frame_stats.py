"""smoothgpu.frame_stats: pass-through reads no statistics; missing statistics are computed for a clip; a complete
STATS folder is used as it is. No GPU needed. Needs ffmpeg on PATH for the generated test clip."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

import smoothgpu as sg


class FrameStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="sg_stats_")
        cls.clip = os.path.join(cls.dir, "testsrc12.mp4")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc=size=64x48:rate=24", "-frames:v", "12", "-pix_fmt", "yuv420p", "-y", cls.clip],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self):
        self._old_stats = sg.STATS
        self.missing = os.path.join(self.dir, "no_such_stats_folder")

    def tearDown(self):
        sg.STATS = self._old_stats

    def test_passthrough_reads_no_stats(self):
        sg.STATS = self.missing
        self.assertEqual(sg.frame_stats(self.clip, False), (None, None))
        self.assertFalse(os.path.exists(self.missing))

    def test_missing_stats_are_computed_for_the_clip(self):
        sg.STATS = self.missing
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            diffs, cam = sg.frame_stats(self.clip, True)
        self.assertEqual(len(diffs), 11)
        self.assertEqual(len(cam), 11)
        self.assertIn("Analysing the clip for frame changes...", out.getvalue())
        self.assertFalse(os.path.exists(self.missing), "the STATS folder must not be written to")

    def test_complete_stats_folder_is_used_as_it_is(self):
        folder = os.path.join(self.dir, "stats_ok")
        os.makedirs(folder)
        with open(os.path.join(folder, "diffs.json"), "w") as f:
            json.dump([1.5, 2.5], f)
        with open(os.path.join(folder, "camres.json"), "w") as f:
            json.dump([[0.1, 0.1, 1.0], [0.2, 0.2, 1.0]], f)
        sg.STATS = folder
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            diffs, cam = sg.frame_stats(self.clip, True)
        self.assertEqual(diffs, [1.5, 2.5])
        self.assertEqual(len(cam), 2)
        self.assertNotIn("Analysing", out.getvalue())


if __name__ == "__main__":
    unittest.main()
