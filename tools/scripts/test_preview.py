import os
import shutil
import subprocess
import tempfile
import unittest

from preview import frame_ppm, frame_time


class FrameTimeTests(unittest.TestCase):
    def test_frame_time(self):
        self.assertEqual(frame_time(30, 30.0), 1.0)
        self.assertEqual(frame_time(0, 29.97), 0.0)


class FramePpmTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.gif_path = os.path.join(self.tmpdir, "t.gif")
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1",
             "-r", "10", self.gif_path],
            check=True, capture_output=True, timeout=60,
        )

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_ppm_header(self):
        data = frame_ppm(self.gif_path, 0.2, width=32)
        self.assertIsNotNone(data)
        self.assertTrue(data.startswith(b"P6"))

    def test_missing_file_returns_none(self):
        missing = os.path.join(self.tmpdir, "does_not_exist.mp4")
        self.assertIsNone(frame_ppm(missing, 0.0))

    def test_negative_time_is_clamped(self):
        self.assertIsNotNone(frame_ppm(self.gif_path, -5))


if __name__ == "__main__":
    unittest.main()
