"""Tests for models.py: the choices list (list_options / list_other) and describe_failure. No network, no GPU."""
import os
import pathlib
import pickle
import shutil
import socket
import tempfile
import unittest
from urllib.error import HTTPError, URLError

import models


class _Evil:
    """Pickles to a call that creates a directory. Safe loading must refuse it, so the directory never appears."""

    def __init__(self, marker):
        self.marker = marker

    def __reduce__(self):
        return (os.mkdir, (self.marker,))


class _TempModelDir(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sg_models_")
        self._old_dir = models.MODEL_DIR
        self._old_urlopen = models.urlopen
        models.MODEL_DIR = pathlib.Path(self.dir)
        models._probe_cache.clear()

    def tearDown(self):
        models.MODEL_DIR = self._old_dir
        models.urlopen = self._old_urlopen
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, data=b"this is not a model file"):
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(data)


class ListOptionsTests(_TempModelDir):
    def test_unloadable_user_file_is_reported_not_crashed(self):
        self.write("my_anime_fake.pth")
        fake = [o for o in models.list_options("anime") if o["file"] == "my_anime_fake.pth"]
        self.assertEqual(len(fake), 1)
        self.assertIn(fake[0]["status"], ("refused", "cannot load", "unsupported", "cannot check"))
        self.assertTrue(fake[0]["error"])
        self.assertEqual(fake[0]["kind"], "unknown")

    def test_crafted_pickle_is_refused_and_never_runs(self):
        marker = os.path.join(self.dir, "pwned_marker")
        path = os.path.join(self.dir, "evil_anime.pth")
        with open(path, "wb") as f:
            pickle.dump(_Evil(marker), f)
        with self.assertRaises(models.ModelLoadError) as ctx:
            models.read_weights(path)
        self.assertIn("refused", str(ctx.exception))
        self.assertFalse(os.path.exists(marker), "the pickle payload ran")
        opt = [o for o in models.list_options("anime") if o["file"] == "evil_anime.pth"][0]
        self.assertFalse(os.path.exists(marker), "the pickle payload ran")
        self.assertEqual(opt["status"], "refused")
        self.assertIn("refused", opt["error"])

    def test_name_rule_real_and_other(self):
        self.write("Real_photo_fake.safetensors")
        self.write("plain_model.pt")
        real_files = [o["file"] for o in models.list_options("real")]
        other_files = [o["file"] for o in models.list_other()]
        self.assertIn("Real_photo_fake.safetensors", real_files)
        self.assertIn("plain_model.pt", other_files)
        self.assertNotIn("plain_model.pt", real_files)

    def test_other_suffixes_ignored(self):
        self.write("notes.txt")
        files = [o["file"] for o in models.list_other()] + [o["file"] for o in models.list_options("anime")]
        self.assertNotIn("notes.txt", files)

    def test_builtin_statuses_when_missing(self):
        opts = {o["key"]: o for o in models.list_options("anime") if o["key"]}
        self.assertEqual(opts["animevideo"]["status"], "download available")
        self.assertEqual(opts["animevideo"]["kind"], "video and GIF")
        self.assertEqual(set(opts), {"animevideo"})
        real = {o["key"]: o for o in models.list_options("real") if o["key"]}
        self.assertEqual(real["realesrgan_x4plus"]["status"], "download available")

    def test_only_two_builtin_models(self):
        self.assertEqual(set(models.BUILTIN), {"animevideo", "realesrgan_x4plus"})
        self.assertEqual(set(models.MODELS), {"animevideo", "realesrgan_x4plus", "rife"})
        self.assertEqual(set(models.PLAIN), set(models.MODELS))
        for key in models.BUILTIN:
            self.assertEqual(models.MODELS[key]["license"], "BSD-3-Clause")
        self.assertEqual(models.MODELS["rife"]["license"], "MIT")

    def test_builtin_fake_file_is_not_reported_as_downloaded(self):
        self.write(models.MODELS["animevideo"]["file"])
        opt = {o["key"]: o for o in models.list_options("anime") if o["key"]}["animevideo"]
        self.assertNotIn(opt["status"], ("downloaded", "placed by hand"))
        self.assertTrue(opt["path"].endswith(models.MODELS["animevideo"]["file"]))

    def test_bad_style_rejected(self):
        with self.assertRaises(ValueError):
            models.list_options("other")


class DescribeFailureTests(unittest.TestCase):
    def test_no_network(self):
        exc = URLError(socket.gaierror(11001, "getaddrinfo failed"))
        self.assertIn("no network", models.describe_failure("animevideo", exc).lower())

    def test_truncated(self):
        exc = models.TruncatedDownload("download of x.pth stopped early: got 40 of 100 bytes")
        self.assertIn("stopped early", models.describe_failure("animevideo", exc))

    def test_checksum(self):
        exc = models.ChecksumMismatch("SHA-256 mismatch for x.pth")
        self.assertIn("checksum", models.describe_failure("animevideo", exc))

    def test_refused_http(self):
        exc = HTTPError("https://example.invalid/x", 404, "Not Found", None, None)
        self.assertIn("HTTP 404", models.describe_failure("animevideo", exc))

    def test_declined(self):
        self.assertIn("cancelled", models.describe_failure("animevideo", RuntimeError("download declined")))

    def test_missing_file(self):
        exc = FileNotFoundError(2, "No such file", "C:/x/y.pth")
        self.assertIn("file not found", models.describe_failure("animevideo", exc))

    def test_load_error_keeps_spandrel_text(self):
        exc = models.ModelLoadError("invalid header")
        text = models.describe_failure("my_fake.pth", exc)
        self.assertIn("cannot be loaded", text)
        self.assertIn("invalid header", text)

    def test_unsupported_architecture(self):
        exc = models.ModelLoadError("No supported architecture found")
        self.assertIn("architecture", models.describe_failure("my_fake.pth", exc))


class EnsureChainCauseTests(_TempModelDir):
    def test_no_network_reaches_the_caller(self):
        def offline(url, timeout=60):
            raise URLError(socket.gaierror(11001, "getaddrinfo failed"))
        models.urlopen = offline
        with self.assertRaises(RuntimeError) as ctx:
            models.ensure_chain(["animevideo"], lambda m: True)
        self.assertIn("no network", str(ctx.exception).lower())

    def test_manual_key_asks_nothing(self):
        models.MODELS["manual_test"] = dict(models.MODELS["animevideo"], url=None, file="manual_test.pth")
        self.addCleanup(models.MODELS.pop, "manual_test", None)
        asked = []
        with self.assertRaises(RuntimeError):
            models.ensure_chain(["manual_test"], lambda m: asked.append(m) or True)
        self.assertEqual(asked, [])

    def test_non_https_redirect_is_refused(self):
        class _Resp:
            headers = {}

            def geturl(self):
                return "http://insecure.example.invalid/x.pth"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        models.urlopen = lambda url, timeout=60: _Resp()
        dest = pathlib.Path(self.dir) / "x.pth"
        with self.assertRaises(RuntimeError) as ctx:
            models._download("https://example.invalid/x.pth", dest, None)
        self.assertIn("non-https redirect", str(ctx.exception))
        self.assertFalse(dest.with_name("x.pth.part").exists())

    def test_cancel_mid_download_deletes_part_and_propagates(self):
        class _Resp:
            headers = {"Content-Length": "100"}

            def geturl(self):
                return "https://example.invalid/x.pth"

            def read(self, n):
                return b"x" * 10

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        calls = [0]

        def cancelled():
            calls[0] += 1
            return calls[0] >= 2

        models.urlopen = lambda url, timeout=60: _Resp()
        dest = pathlib.Path(self.dir) / "y.pth"
        with self.assertRaises(RuntimeError) as ctx:
            models._download("https://example.invalid/y.pth", dest, None, is_cancelled=cancelled)
        self.assertEqual(str(ctx.exception), "download cancelled")
        self.assertFalse(dest.with_name("y.pth.part").exists())
        with self.assertRaises(RuntimeError) as ctx2:
            models.ensure_chain(["animevideo"], lambda m: True, is_cancelled=lambda: True)
        self.assertEqual(str(ctx2.exception), "download cancelled")


class RifeEntryTests(unittest.TestCase):
    def test_rife_lives_in_the_rife_folder(self):
        path = models.model_path("rife")
        self.assertEqual(path.parent, models.RIFE_DIR)
        self.assertEqual(path.name, "flownet_v4.26.heavy.pkl")

    def test_rife_downloads_from_https(self):
        self.assertTrue(models.MODELS["rife"]["url"].startswith("https://github.com/HolyWu/vs-rife/"))

    def test_rife_is_not_a_style_choice(self):
        keys = {o["key"] for s in models.STYLES for o in models.list_options(s)}
        self.assertNotIn("rife", keys)


if __name__ == "__main__":
    unittest.main()
