"""Tests for the window's helpers, theme and workers (no window is opened)."""
import os
import sys
import tempfile
import time
import unittest

import gui
import helpers
import theme
import workers


class FrameNumberTests(unittest.TestCase):
    def test_display_frame_counts_from_one(self):
        self.assertEqual(helpers.display_frame(0), 1)
        self.assertEqual(helpers.display_frame(9), 10)

    def test_typed_start_is_one_based_and_converted_back(self):
        self.assertEqual(helpers.typed_to_index("1", 10), 0)
        self.assertEqual(helpers.typed_to_index(" 10 ", 10), 9)
        self.assertIsNone(helpers.typed_to_index("0", 10))
        self.assertIsNone(helpers.typed_to_index("11", 10))
        self.assertIsNone(helpers.typed_to_index("x", 10))

    def test_typed_end_marker_may_sit_just_after_last_frame(self):
        self.assertEqual(helpers.typed_to_index("11", 10 + 1), 10)
        self.assertIsNone(helpers.typed_to_index("12", 10 + 1))

    def test_output_name_shows_range_from_one(self):
        name = helpers.default_output_name("C:/x/clip.mp4", True, "Anime", 0, 10, fps=240)
        self.assertEqual(name, "clip_anime_240fps_1-10")


class OutputNameValidationTests(unittest.TestCase):
    def test_valid_names(self):
        for good in ("clip_anime_240fps", "my-video.v2", "con_clip"):
            self.assertIsNone(helpers.validate_output_name(good), good)

    def test_rejects_empty_traversal_illegal_and_reserved(self):
        for bad in ("", "   ", "../evil", "a/b", "a\\b", "a:b", "a?b", "foo.", "CON", "nul.txt", "COM1"):
            self.assertIsNotNone(helpers.validate_output_name(bad), bad)


class StepTests(unittest.TestCase):
    def test_one_frame_steps(self):
        self.assertEqual(helpers.step_handles("start", 3, 10, 10, 1), (4, 10))
        self.assertEqual(helpers.step_handles("start", 3, 10, 10, -1), (2, 10))
        self.assertEqual(helpers.step_handles("end", 3, 10, 10, -1), (3, 9))

    def test_start_clamps_at_both_ends(self):
        self.assertEqual(helpers.step_handles("start", 0, 10, 10, -1), (0, 10))
        self.assertEqual(helpers.step_handles("start", 8, 10, 10, 1), (9, 10))
        self.assertEqual(helpers.step_handles("start", 0, 10, 10, 10), (9, 10))

    def test_end_clamps_at_both_ends(self):
        self.assertEqual(helpers.step_handles("end", 0, 10, 10, 1), (0, 10))
        self.assertEqual(helpers.step_handles("end", 0, 10, 10, -10), (0, 1))
        self.assertEqual(helpers.step_handles("end", 4, 5, 10, -1), (3, 4))

    def test_shift_steps_are_ten_frames(self):
        self.assertEqual(helpers.step_handles("start", 20, 50, 100, -10), (10, 50))
        self.assertEqual(helpers.step_handles("end", 20, 50, 100, 10), (20, 60))


class ProgressTextTests(unittest.TestCase):
    def setUp(self):
        self.now = time.time()

    def data(self, **kw):
        base = {"stage": "rendering", "done": 37, "total": 100, "eta": 250.0, "time": self.now}
        base.update(kw)
        return base

    def test_percent_and_minutes(self):
        self.assertEqual(helpers.progress_percent_text(self.data(), since=self.now - 5),
                         "Rendering... 37% (about 5 min left)")

    def test_one_minute_left(self):
        self.assertEqual(helpers.progress_percent_text(self.data(eta=30.0), since=0),
                         "Rendering... 37% (about 1 min left)")

    def test_stale_or_wrong_stage_gives_none(self):
        self.assertIsNone(helpers.progress_percent_text(self.data(time=self.now - 100), since=self.now))
        self.assertIsNone(helpers.progress_percent_text(self.data(stage="finishing encodes"), since=0))
        self.assertIsNone(helpers.progress_percent_text(self.data(total=0), since=0))
        self.assertIsNone(helpers.progress_percent_text(None, since=0))
        self.assertIsNone(helpers.progress_percent_text({"stage": "rendering"}, since=0))


class OverwriteTests(unittest.TestCase):
    def test_existing_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            prefix = os.path.join(d, "clip")
            self.assertEqual(helpers.existing_outputs(prefix, "mp4"), [])
            open(prefix + ".gif", "w").close()
            self.assertEqual(helpers.existing_outputs(prefix, "gif"), [prefix + ".gif"])
            self.assertEqual(helpers.existing_outputs(prefix, "mp4"), [])
            open(prefix + ".mp4", "w").close()
            self.assertEqual(helpers.existing_outputs(prefix, "gif"), [prefix + ".gif", prefix + ".mp4"])


class SettingsTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "settings.json")
            self.assertTrue(helpers.save_settings({"fps": "240", "loop": True}, path))
            self.assertEqual(helpers.load_settings(path), {"fps": "240", "loop": True})

    def test_missing_and_corrupt_files_give_empty_dict(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(helpers.load_settings(os.path.join(d, "none.json")), {})
            bad = os.path.join(d, "bad.json")
            with open(bad, "w") as f:
                f.write("{not json")
            self.assertEqual(helpers.load_settings(bad), {})

    def test_save_failure_does_not_raise(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = os.path.join(d, "blocker")
            open(blocker, "w").close()
            self.assertFalse(helpers.save_settings({}, os.path.join(blocker, "settings.json")))

    def test_clean_settings_replaces_bad_values(self):
        clean = helpers.clean_settings({"fps": "abc", "depth": "16-bit", "style": "Cartoon", "upscale_on": "yes",
                                        "loop": True, "theme": "Neon", "folder": "Z:/no/such/folder"}, "144")
        self.assertEqual(clean["fps"], "144")
        self.assertEqual(clean["depth"], "10-bit")
        self.assertEqual(clean["style"], "Anime")
        self.assertTrue(clean["upscale_on"])
        self.assertTrue(clean["loop"])
        self.assertEqual(clean["theme"], theme.THEME_CHOICES[0])
        self.assertEqual(clean["folder"], "")
        self.assertEqual(helpers.clean_settings("not a dict")["depth"], "10-bit")


def _opt(key, label, status, kind="video", file="x.pth"):
    return {"key": key, "label": label, "status": status, "kind": kind, "file": file, "error": None}


class StyleChoiceTests(unittest.TestCase):
    def test_one_usable_option_becomes_the_radio_label(self):
        opts = [_opt("animevideo", "Anime video model", "downloaded"),
                _opt("gif_model", "Anime GIF model", "manual only", kind="GIF")]
        state = helpers.style_row_state(opts, "Anime", "video")
        self.assertEqual((state["mode"], state["text"], state["picked"]), ("single", "Anime video model", "animevideo"))

    def test_several_usable_options_become_a_dropdown(self):
        opts = [_opt("a", "Model A", "downloaded", kind="video and GIF"),
                _opt("b", "Model B", "download available", kind="video and GIF")]
        state = helpers.style_row_state(opts, "Real", None, picked="b")
        self.assertEqual(state["mode"], "dropdown")
        self.assertEqual(state["labels"], ["Model A", "Model B"])
        self.assertEqual(state["picked"], "b")

    def test_unknown_pick_falls_back_to_the_first_option(self):
        opts = [_opt("a", "Model A", "downloaded", kind="video and GIF"),
                _opt("b", "Model B", "downloaded", kind="video and GIF")]
        self.assertEqual(helpers.style_row_state(opts, "Real", None, picked="zzz")["picked"], "a")

    def test_no_usable_option(self):
        state = helpers.style_row_state([_opt("a", "Model A", "cannot load")], "Anime")
        self.assertEqual(state["mode"], "none")
        self.assertIsNone(state["picked"])
        self.assertIn("no usable model", state["text"])

    def test_kind_filter_and_user_files_are_left_out(self):
        opts = [_opt("animevideo", "Anime video model", "downloaded", kind="video"),
                _opt("gif_model", "Anime GIF model", "downloaded", kind="GIF"),
                dict(_opt(None, "my_anime.pth", "placed by hand"))]
        self.assertEqual([o["key"] for o in helpers.usable_options(opts, "gif")], ["gif_model"])
        self.assertEqual([o["key"] for o in helpers.usable_options(opts)], ["animevideo", "gif_model"])

    def test_hover_text_names_status_kind_and_file(self):
        text = helpers.hover_text([_opt("a", "Model A", "downloaded", kind="GIF", file="a.pth")])
        self.assertIn("Model A", text)
        self.assertIn("Status: downloaded", text)
        self.assertIn("Kind: GIF", text)
        self.assertIn("File: a.pth", text)
        self.assertIn("No model", helpers.hover_text([]))

    def test_model_key_replaces_the_style_model(self):
        self.assertEqual(helpers.upscale_keys("video", True, "Anime", "animevideo"), ["animevideo"])
        self.assertEqual(helpers.upscale_keys("video", True, "Real", None), ["realesrgan_x4plus"])
        self.assertEqual(helpers.upscale_keys("video", False, "Real", "x"), [])


class StepSettingsTests(unittest.TestCase):
    def test_new_switches_default_and_validate(self):
        clean = helpers.clean_settings({"interpolate": "no", "dedup": "no", "lock_camera": True,
                                    "style_models": {"anime": "animevideo", "real": 5, "other": "x"}})
        self.assertTrue(clean["interpolate"])
        self.assertTrue(clean["dedup"])
        self.assertTrue(clean["lock_camera"])
        self.assertEqual(clean["style_models"], {"anime": "animevideo"})
        self.assertFalse(helpers.clean_settings({"interpolate": False})["interpolate"])
        self.assertFalse(helpers.clean_settings({"dedup": False})["dedup"])
        self.assertIn("dedup", gui.HELP)


class TutorialTests(unittest.TestCase):
    KNOWN_KEYS = {"input", "timeline", "find", "style", "motion", "camera", "output", "render", "theme"}

    def test_nine_steps_in_order_with_known_targets(self):
        self.assertEqual(len(helpers.TUTORIAL_STEPS), 9)
        self.assertEqual([key for _t, _x, key in helpers.TUTORIAL_STEPS],
                         ["input", "timeline", "find", "style", "motion", "camera", "output", "render", "theme"])
        self.assertTrue(all(key in self.KNOWN_KEYS for _t, _x, key in helpers.TUTORIAL_STEPS))
        self.assertTrue(all(title and text for title, text, _k in helpers.TUTORIAL_STEPS))

    def test_first_step_counter_and_text(self):
        title, text, key, counter, is_last = helpers.tutorial_step(0)
        self.assertEqual((title, key, counter, is_last), ("1  Input", "input", "Step 1 of 9", False))
        self.assertIn("Ctrl+O", text)

    def test_last_step_says_done_and_clamping(self):
        self.assertTrue(helpers.tutorial_step(8)[4])
        self.assertEqual(helpers.tutorial_step(8)[3], "Step 9 of 9")
        self.assertEqual(helpers.tutorial_step(-3)[3], "Step 1 of 9")
        self.assertEqual(helpers.tutorial_step(42)[2], "theme")

    def test_first_run_decision(self):
        self.assertTrue(helpers.should_offer_tutorial({}))
        self.assertTrue(helpers.should_offer_tutorial({"tutorial_seen": False}))
        self.assertFalse(helpers.should_offer_tutorial({"tutorial_seen": True}))
        self.assertTrue(helpers.should_offer_tutorial("not a dict"))

    def test_style_hover_and_help_name_the_non_commercial_model(self):
        text = helpers.hover_text([{"key": "animevideo", "label": "Anime video", "status": "placed by hand",
                                "kind": "GIF", "file": "a.pth", "error": None}])
        self.assertIn("BSD-3-Clause", text)
        self.assertIn("MIT", gui.HELP["model"][1])
        self.assertIn("BSD-3-Clause", gui.HELP["model"][1])


class StartupCheckTests(unittest.TestCase):
    def test_all_fine_gives_no_lines(self):
        self.assertEqual(helpers.env_problem_lines("py.exe", [], True, True), [])

    def test_missing_package_names_its_pip_package(self):
        lines = helpers.env_problem_lines("C:/py/python.exe", ["cv2"], True, True)
        self.assertEqual(len(lines), 1)
        self.assertIn("cv2", lines[0])
        self.assertIn("pip install opencv-python", lines[0])

    def test_ffmpeg_and_ffprobe_each_get_a_line(self):
        lines = helpers.env_problem_lines("py.exe", [], False, False)
        self.assertEqual(len(lines), 2)
        self.assertIn("ffmpeg", lines[0])
        self.assertIn("ffprobe", lines[1])

    def test_python_that_will_not_start_is_reported_first(self):
        lines = helpers.env_problem_lines("C:/py/python.exe", [], True, True, python_error="no such file")
        self.assertEqual(len(lines), 1)
        self.assertIn("C:/py/python.exe", lines[0])
        self.assertIn("no such file", lines[0])


class MiscTests(unittest.TestCase):
    def test_output_size_text_states_height(self):
        self.assertIn("1440 px high", helpers.output_size_text(1440, True))
        self.assertIn("default", helpers.output_size_text(1440, False))

    def test_gif_plans_have_no_dither_step(self):
        self.assertEqual(helpers.PLANS[("gif", "anime")], ["animevideo"])
        self.assertEqual(helpers.PLANS[("gif", "real")], ["realesrgan_x4plus"])

    def test_cancel_stops_process_and_blocks_new_ones(self):
        ctl = workers.new_control()
        proc = workers.start_tracked(ctl, [sys.executable, "-c", "import time; time.sleep(60)"])
        self.assertIsNotNone(proc)
        workers.cancel_job(ctl)
        self.assertIsNotNone(proc.wait(timeout=15))
        self.assertIsNone(workers.start_tracked(ctl, [sys.executable, "-c", "pass"]))

    def test_environment_problems_returns_list(self):
        self.assertIsInstance(helpers.environment_problems(), list)


class OverlayTests(unittest.TestCase):
    CASES = [((100, 100, 200, 150), 400, 300), ((0, 0, 50, 50), 400, 300), ((300, 200, 400, 260), 1100, 800),
             ((10, 700, 1090, 800), 1100, 800)]

    def test_outline_encloses_the_target_exactly(self):
        for target, W, H in self.CASES:
            strips = [box for _k, box in helpers.overlay_items(target)]
            top, bottom, left, right = strips
            tx0, ty0, tx1, ty1 = target
            self.assertEqual(top[3], ty0)
            self.assertEqual(bottom[1], ty1)
            self.assertEqual(left[2], tx0)
            self.assertEqual(right[0], tx1)
            self.assertEqual(top[0], left[0])
            self.assertEqual(right[2], bottom[2])

    def test_outline_does_not_overlap_the_target(self):
        for target, W, H in self.CASES:
            for _k, box in helpers.overlay_items(target):
                self.assertFalse(helpers.rects_overlap(box, target), (box, target))

    def test_card_does_not_overlap_the_target(self):
        for target, _W, _H in self.CASES:
            x, y = helpers.place_card(1100, 800, 250, 150, target)
            self.assertFalse(helpers.rects_overlap((x, y, x + 250, y + 150), target), target)

    def test_no_extra_item_covers_the_window(self):
        for target, W, H in self.CASES:
            items = helpers.overlay_items(target)
            self.assertEqual(len(items), 4)
            for _k, (x0, y0, x1, y1) in items:
                self.assertFalse(x0 <= 0 and y0 <= 0 and x1 >= W and y1 >= H, target)

    def test_no_target_means_no_items(self):
        self.assertEqual(helpers.overlay_items(None), [])


if __name__ == "__main__":
    unittest.main()
