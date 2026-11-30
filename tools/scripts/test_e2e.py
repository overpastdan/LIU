"""End-to-end tests: render a tiny real clip through smoothgpu.py and lockcam.py, the way the window does.

Every test gets its own temp folder with a 64x64, 24-frame, 12 fps h264 testsrc clip, and the folder is removed in tearDown.
The GUI is never started. The render tests need the GPU (RIFE, and NVENC for the 10-bit test).

test_no_overwrite_silent: overwriting is expected at this layer (the GUI asks before it overwrites).
This test only checks that a second run on the same output name does not crash and leaves a valid file.

Run from tools\\scripts:
  python -E -P -m unittest discover -s . -p "test_e2e.py" -v   (use the Python you set as SMOOTH_PYTHON)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPTS)
TOOLS = os.path.dirname(SCRIPTS)
SMOOTH = os.path.join(SCRIPTS, "smoothgpu.py")
UPSCALER = os.path.join(TOOLS, "upscale-models", "realesr-animevideov3.pth")
RIFE_MODEL = os.path.join(TOOLS, "rife-torch", "models", "flownet_v4.26.heavy.pkl")
PY = sys.executable

CLEAR_ENV = ("UPSCALE", "INTERPOLATE", "ENCODES", "OUT_FPS", "OUT_W", "OUT_H", "RES", "STATS", "N_OUT", "RETIME",
             "BLUR", "DUP_T", "SRC_FPS", "QUALITY", "ENCODER")


def tail(text, n=20):
    return "\n".join((text or "").splitlines()[-n:])


def run(args, env_extra=None):
    """run a child process (list args, never shell=True); fail unless it exits 0."""
    env = {k: v for k, v in os.environ.items() if k not in CLEAR_ENV}
    env.update(env_extra or {})
    p = subprocess.run(args, env=env, creationflags=0, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        raise AssertionError(f"exit code {p.returncode}: {' '.join(args)}\n"
                             f"--- stderr (last 20 lines) ---\n{tail(p.stderr)}\n"
                             f"--- stdout (last 20 lines) ---\n{tail(p.stdout)}")
    return p


def frames(path):
    """number of video frames, counted by ffprobe."""
    return int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                               "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path],
                              check=True, capture_output=True, text=True).stdout.strip())


def size(path):
    """(width, height) of the first video stream."""
    w, h = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0", path], check=True, capture_output=True, text=True).stdout.strip().split(",")
    return int(w), int(h)


def fps(path):
    """average frame rate of the first video stream, as a Fraction."""
    return Fraction(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "stream=avg_frame_rate", "-of", "csv=p=0", path],
                                   check=True, capture_output=True, text=True).stdout.strip())


class E2ETest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="e2e_smooth_")
        self.src = os.path.join(self.tmp, "src.mp4")
        self.make_clip(self.src, 64)

    def make_clip(self, path, size):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}x{size}:rate=12",
                        "-frames:v", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", path],
                       check=True, capture_output=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def render(self, mode, name, env_extra, start=0, end=24):
        prefix = os.path.join(self.tmp, name)
        run([PY, "-E", "-P", SMOOTH, mode, self.src, prefix, str(start), str(end)], env_extra)
        return prefix


class SmoothGpuTests(E2ETest):

    def test_resize_only(self):
        prefix = self.render("linear", "resize", {"UPSCALE": "none", "INTERPOLATE": "0", "ENCODES": "8bit", "RES": "64"})
        out = prefix + ".mp4"
        self.assertTrue(os.path.isfile(out), out)
        self.assertEqual(frames(out), 24)
        self.assertEqual(size(out), (64, 64))
        self.assertEqual(fps(out), Fraction(12))

    def test_upscale_anime_passthrough(self):
        if not os.path.isfile(UPSCALER):
            self.skipTest(f"upscaler missing: {UPSCALER}")
        prefix = self.render("linear", "anime", {"UPSCALE": "animevideo", "INTERPOLATE": "0", "ENCODES": "8bit", "RES": "256"})
        out = prefix + ".mp4"
        self.assertTrue(os.path.isfile(out), out)
        self.assertEqual(frames(out), 24)
        self.assertEqual(size(out), (256, 256))

    def test_interpolated_linear(self):
        if not os.path.isfile(RIFE_MODEL):
            self.skipTest(f"RIFE model missing: {RIFE_MODEL}")
        prefix = self.render("linear", "lin", {"UPSCALE": "none", "INTERPOLATE": "1", "OUT_FPS": "24",
                                               "ENCODES": "8bit", "RES": "64"})
        out = prefix + ".mp4"
        self.assertTrue(os.path.isfile(out), out)
        self.assertGreater(frames(out), 24)
        self.assertEqual(size(out), (64, 64))

    def test_interpolated_loop(self):
        if not os.path.isfile(RIFE_MODEL):
            self.skipTest(f"RIFE model missing: {RIFE_MODEL}")
        prefix = self.render("loop", "loop", {"UPSCALE": "none", "INTERPOLATE": "1", "OUT_FPS": "24",
                                              "ENCODES": "8bit", "RES": "64"}, start=0, end=12)
        out = prefix + ".mp4"
        self.assertTrue(os.path.isfile(out), out)
        self.assertGreaterEqual(frames(out), 12)
        self.assertEqual(size(out), (64, 64))

    def test_10bit_naming(self):
        big = os.path.join(self.tmp, "big.mp4")
        self.make_clip(big, 256)
        prefix = os.path.join(self.tmp, "ten")
        run([PY, "-E", "-P", SMOOTH, "linear", big, prefix, "0", "24"],
            {"ENCODES": "10bit", "UPSCALE": "none", "INTERPOLATE": "0", "RES": "256"})
        out = prefix + "_10bit.mp4"
        self.assertTrue(os.path.isfile(out), out)
        self.assertEqual(frames(out), 24)
        self.assertEqual(size(out), (256, 256))

    def test_no_overwrite_silent(self):
        """Overwriting is expected at this layer (the GUI asks first). Only checks that a second run on the same
        output name does not crash and still leaves a valid file."""
        env = {"UPSCALE": "none", "INTERPOLATE": "0", "ENCODES": "8bit", "RES": "64"}
        self.render("linear", "same", env)
        prefix = self.render("linear", "same", env)
        out = prefix + ".mp4"
        self.assertTrue(os.path.isfile(out), out)
        self.assertEqual(frames(out), 24)
        self.assertEqual(size(out), (64, 64))


class CameraLockTests(E2ETest):

    def test_camera_lock(self):
        import lockcam
        dst = os.path.join(self.tmp, "locked.mp4")
        lockcam.lock_camera(self.src, dst)
        self.assertTrue(os.path.isfile(dst), dst)
        self.assertEqual(frames(dst), 24)
        self.assertEqual(size(dst), (64, 64))


class WindowFlowTests(E2ETest):
    """The window itself, hidden: load a clip, find a loop, then press Render with upscale on."""

    def test_render_after_find_with_upscale(self):
        import time
        import tkinter as tk
        from unittest.mock import patch
        import gui
        import helpers
        if not (os.path.isfile(UPSCALER) and os.path.isfile(RIFE_MODEL)):
            self.skipTest("model files missing")
        clip = os.path.join(self.tmp, "clip.mp4")
        self.make_clip(clip, 128)
        errors = []
        settings_path = os.path.join(self.tmp, "settings.json")
        with patch.object(helpers, "SETTINGS_FILE", settings_path), \
             patch.object(gui.messagebox, "askyesno", return_value=True):
            root = tk.Tk()
            root.withdraw()
            self.addCleanup(root.destroy)
            app = gui.App(root)
            root.report_callback_exception = lambda exc, val, tb: errors.append(f"{exc.__name__}: {val}")

            def pump(seconds, until):
                end = time.time() + seconds
                while time.time() < end and not until():
                    root.update()
                    time.sleep(0.02)

            app.welcome_close(False)
            app.load_source(clip)
            pump(30, lambda: app.st["total"] > 0)
            app.on_find()
            pump(1, lambda: app.st["busy"])
            pump(120, lambda: not app.st["busy"])
            self.assertEqual(app.st["kind"], "video")
            app.folder_var.set(self.tmp)
            app.name_var.set("window_out")
            app.up_on_var.set(True)
            app.depth_var.set("8-bit")
            app.render_btn.invoke()
            pump(1, lambda: app.st["busy"])
            pump(300, lambda: not app.st["busy"])
            self.assertEqual(errors, [])
            out = os.path.join(self.tmp, "window_out.mp4")
            self.assertTrue(os.path.isfile(out), app.status_var.get())


if __name__ == "__main__":
    unittest.main()
