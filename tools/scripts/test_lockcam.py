import os
import shutil
import subprocess
import tempfile
import unittest

import lockcam

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
NO_FFMPEG = "ffmpeg/ffprobe not found on PATH: video test skipped (install ffmpeg to run it)"


class DefaultRoiTest(unittest.TestCase):
    def test_1920x1080_default_is_frame_minus_10_percent_border(self):
        self.assertEqual(lockcam.default_roi(1920, 1080), (192, 108, 1536, 864))


class ErrorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_src_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            lockcam.lock_camera(os.path.join(self.dir, "nope.mp4"), os.path.join(self.dir, "out.mp4"))

    def test_existing_dst_raises_file_exists(self):
        src = os.path.join(self.dir, "in.mp4")
        dst = os.path.join(self.dir, "out.mp4")
        with open(src, "wb") as f:
            f.write(b"not really a video")
        with open(dst, "wb") as f:
            f.write(b"keep me")
        with self.assertRaises(FileExistsError):
            lockcam.lock_camera(src, dst)
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"keep me")

    def test_dst_same_as_src_is_refused(self):
        src = os.path.join(self.dir, "in.mp4")
        with open(src, "wb") as f:
            f.write(b"x")
        with self.assertRaises(ValueError):
            lockcam.lock_camera(src, src)
        with open(src, "rb") as f:
            self.assertEqual(f.read(), b"x")


@unittest.skipUnless(FFMPEG and FFPROBE, NO_FFMPEG)
class VideoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.src = os.path.join(self.dir, "in.mp4")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10",
                        "-t", "2", "-pix_fmt", "yuv420p", self.src], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_progress_increases_and_src_untouched(self):
        dst = os.path.join(self.dir, "out.mp4")
        before = os.path.getsize(self.src)
        calls = []
        lockcam.lock_camera(self.src, dst, progress=calls.append)
        self.assertTrue(os.path.exists(dst))
        self.assertTrue(calls)
        self.assertEqual(calls, sorted(calls))
        self.assertEqual(calls[0], 0)
        self.assertEqual(calls[-1], 100)
        self.assertTrue(all(isinstance(p, int) and 0 <= p <= 100 for p in calls))
        self.assertEqual(os.path.getsize(self.src), before)

    def test_explicit_roi_is_accepted(self):
        dst = os.path.join(self.dir, "out_roi.mp4")
        lockcam.lock_camera(self.src, dst, roi=(8, 8, 48, 48))
        self.assertTrue(os.path.exists(dst))

    def test_roi_outside_frame_is_refused(self):
        with self.assertRaises(ValueError):
            lockcam.lock_camera(self.src, os.path.join(self.dir, "bad.mp4"), roi=(0, 0, 999, 10))

    def test_blank_clip_with_zero_features_does_not_crash(self):
        blank = os.path.join(self.dir, "blank.mp4")
        dst = os.path.join(self.dir, "blank_out.mp4")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:rate=10",
                        "-t", "1", "-pix_fmt", "yuv420p", blank], check=True)
        lockcam.lock_camera(blank, dst)
        self.assertTrue(os.path.exists(dst))

    def test_non_loop_and_range_subset(self):
        dst = os.path.join(self.dir, "sub.mp4")
        lockcam.lock_camera(self.src, dst, loop=False, start=2, end=12)
        out_frames = int(subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
             "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", dst],
            check=True, capture_output=True, text=True).stdout.strip())
        self.assertEqual(out_frames, 10)


if __name__ == "__main__":
    unittest.main()
