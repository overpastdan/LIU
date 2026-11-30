"""LIU: a friendly window in front of smoothgpu.py.

Drop a video or GIF on the square (or click it), drag the blue S (start) and orange E (end) markers on the timeline, or
press "Find best loop point" to place them automatically. Then press Render.

Worker threads never touch Tkinter: they put events on a queue and poll() handles them on the main thread. Every event
from a worker carries the clip token it was started for, and events from an older clip are dropped.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def enable_dpi_awareness():
    """Tell Windows this process draws at real pixels, so Tk text is sharp at 150% instead of stretched.
    Quietly does nothing if the call is unavailable (not Windows, or already set)."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


import queue
import re
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

import config
from timeline import TL_H, TimelineMixin
from tutorial import TutorialMixin
from theme import (FONT, SIZES, THEMES, THEME_CHOICES, resolve_theme, set_enabled, setup_style)
from helpers import (clean_settings, default_output_name, display_frame, environment_problems, existing_outputs,
    fps_hint, hover_text, input_kind, load_settings, output_size_text, parse_fps, progress_percent_text,
    read_progress, save_settings, style_row_state, upscale_keys, validate_output_name)
from workers import (cancel_job, fit_box, new_control, run_find, run_job, run_probe, run_source_thumb, run_thumbs)

try:
    import models
except ImportError:
    models = None

try:
    import preview
except ImportError:
    preview = None

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:
    DND_FILES, TkinterDnD = None, None

FILETYPES = [("Video or GIF", "*.mp4 *.mkv *.webm *.mov *.gif"), ("All files", "*.*")]
enable_dpi_awareness()
try:
    import display
    MAIN_MONITOR = display.primary_monitor()
except Exception:
    MAIN_MONITOR = None
DETECTED_HZ = MAIN_MONITOR[2] if MAIN_MONITOR and MAIN_MONITOR[2] else None
FPS_DEFAULT = str(DETECTED_HZ or 240)
OUTPUT_HEIGHT = str(MAIN_MONITOR[1]) if MAIN_MONITOR else "1440"


HELP = {
    "upscale": ("Upscale",
                "Style (Upscale): an AI model makes the picture sharper and adds detail. Turn Upscale off for a much "
                "faster render with no downloads: the frames are simply stretched to the output size, without AI."),
    "model": ("Style",
              "Anime: for drawn animation, such as cartoons and anime.\n\n"
              "Real: for photos and live footage.\n\n"
              "Licences: the Anime and Real models are both BSD-3-Clause (free, commercial use allowed). "
              "The app code is MIT.\n\n"
              "The AI files for a style are downloaded once, the first time you render with it. You are asked before "
              f"anything is downloaded. After that they are kept in this folder: {config.UPSCALE_DIR}"),
    "depth": ("Colour quality: 10-bit or 8-bit",
              "10-bit: smoother colour, with less banding (stripes) in dark or soft areas. It needs a modern player, "
              "which most phones, TVs and PC players are. It is usually faster to make on a graphics card, and the "
              "file is often larger.\n\n"
              "8-bit: the classic format. It plays on almost any device or website, so pick it for sharing. It is "
              "made on the processor, which can be slower.\n\n"
              "If the file must play anywhere, pick 8-bit."),
    "fps": ("Smoothness (frames per second)",
            (f"Frames per second is how many pictures the result shows each second. Use your monitor's speed (its "
             f"refresh rate, in Hz) for the smoothest result. This window found your main monitor at {DETECTED_HZ} Hz "
             "and selected it. If you render for another screen, pick that screen's speed.\n\n"
             if DETECTED_HZ else
             "Frames per second is how many pictures the result shows each second. Use your monitor's speed (its "
             "refresh rate, in Hz) for the smoothest result, for example 240 for a 240 Hz screen.\n\n")
            + "Half of it also works (120 on a 240 Hz screen) and renders faster. Higher numbers take longer to render. "
              "A number that does not divide your monitor's speed evenly (for example 144 on 240 Hz) makes some frames "
              "show for a different length, so motion looks uneven."),
    "loop_find": ("Find best loop point",
                  "Searches the clip for a start and an end that look alike, so the clip can play as a loop. It moves "
                  "the S and E markers there and ticks \"Make the clip loop\" for you. You can untick that box."),
    "loop_blend": ("Make the clip loop",
                   "The last frame blends into the first, so the clip repeats without a jump. Untick it to render the "
                   "clip from S to E as it is. Find best loop point only places the markers; this box decides whether "
                   "the render loops. With Interpolate frames turned off, the join is a plain cut, with no blend."),
    "interp": ("Interpolate frames",
               "Motion (Interpolation): adds in-between pictures so motion looks smoother. Turn it off to keep the "
               "source's own frame rate, with no frame making. The Smoothness setting is then not used.\n\n"
               "The interpolation model (about 24 MB, MIT licence) is downloaded once, the first time you render with "
               "it. You are asked first."),
    "dedup": ("Merge held frames (anime dedup)",
              "Use this if you want continuous motion and fewer still/stuttering frames — especially for anime and "
              "loops.\n\n"
              "Anime is often drawn on 2s or 3s (the same drawing repeated for 2-3 frames). With this on, LIU detects "
              "repeated and camera-only frames and interpolates smoothly across them instead of holding still.\n\n"
              "Leave it on for anime and cartoons. Turn it off for live-action footage or when you want every original "
              "frame kept as-is."),
    "lock": ("Lock camera (zoom, pan and shake)",
             "Removes zoom, pan and camera shake by tracking the picture from frame to frame. The background stays "
             "still. Not for footage where the camera should move on purpose."),
    "timeline": ("Timeline",
                 "Drag the blue S marker (start) and the orange E marker (end). E is the first frame that is NOT saved, "
                 "so a loop ends on the frame that matches the start."),
}


SQ = 260
PREV_W, PREV_H = 240, 135


class App(TutorialMixin, TimelineMixin):
    """The main LIU window. Build via build(root) to get widget/state handles for tests."""

    def __init__(self, root):
        self.root = root
        self._init_state()
        self._build_page()
        self._build_header()
        self._build_input_zone()
        self._build_timeline()
        self._build_settings()
        self._build_output_zone()
        self._build_details()
        self._start()
        self.handles = {
            "root": self.root, "st": self.st, "events": self.events,
            "vars": {"name": self.name_var, "folder": self.folder_var, "fps": self.fps_var, "loop": self.loop_var, "up_on": self.up_on_var,
                     "up_choice": self.up_choice_var, "status": self.status_var},
            "widgets": {"drop": self.drop, "prev": self.prev, "track": self.c, "log": self.log, "render": self.render_btn, "find": self.find_btn},
            "load_source": self.load_source, "render": self.on_render, "find": self.on_find,
        }

    def _init_state(self):
        """Shared state, saved settings and the Tk variables behind every control."""
        self.dnd = TkinterDnD is not None and isinstance(self.root, TkinterDnD.Tk)
        self.root.title("LIU")
        self.root.minsize(760, 520)
        self.events = queue.Queue()
        self._applied_theme = None
        self.st = {"token": 0, "src": "", "kind": "", "job": None, "total": 0, "fps": 0.0, "start": 0, "end": 0, "drag": None,
              "thumbs": [], "src_img": None, "busy": False,
              "tl_w": 600, "name_user": False, "setting_name": False,
              "pw": PREV_W, "ph": PREV_H, "pal": THEMES["light"],
              "ctl": None, "job_since": 0.0, "last_out": "", "focus": "start",
              "style_opts": None, "style_ui": {}, "style_pick": {}}
        saved = clean_settings(load_settings(), FPS_DEFAULT)
        self.st["more_open"] = saved["more_open"]
        self.st["style_pick"] = dict(saved["style_models"])
        self.st["tutorial_seen"] = saved["tutorial_seen"]
        self.st["tutorial"] = None
        self.st["welcome"] = None
        self.st["tut_targets"] = {}
        self.name_var = tk.StringVar()
        self.folder_var = tk.StringVar(value=saved["folder"])
        self.save_hint_var = tk.StringVar()
        self.up_on_var = tk.BooleanVar(value=saved["upscale_on"])
        self.up_choice_var = tk.StringVar(value=saved["style"])
        self.fps_var = tk.StringVar(value=saved["fps"])
        self.fps_hint_var = tk.StringVar(value="")
        self.depth_var = tk.StringVar(value=saved["depth"])
        self.up_rb, self.fps_widgets = [], []
        self.loop_var = tk.BooleanVar(value=saved["loop"])
        self.interp_var = tk.BooleanVar(value=saved["interpolate"])
        self.dedup_var = tk.BooleanVar(value=saved["dedup"])
        self.lock_var = tk.BooleanVar(value=saved["lock_camera"])
        self.s_var, self.e_var = tk.StringVar(value=""), tk.StringVar(value="")
        self.res_var = tk.StringVar(value=output_size_text(OUTPUT_HEIGHT, MAIN_MONITOR is not None))
        self.status_var = tk.StringVar(value="Drop a video or GIF to start.")
        self.range_var = tk.StringVar(value="")
        self.kind_var = tk.StringVar(value="")
        self.src_name_var = tk.StringVar(value="")
        self.out_fmt_var = tk.StringVar(value="MP4 video")
        self.find_var = tk.StringVar(value="Find best loop point")
        self.theme_var = tk.StringVar(value=saved["theme"])

    def _build_page(self):
        """The scrollable page that holds everything, so nothing is cut off on small screens."""
        outer = ttk.Frame(self.root)
        outer.grid(row=0, column=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)
        self.scroll_area = tk.Canvas(outer, highlightthickness=0, bg=ttk.Style(self.root).lookup("TFrame", "background"))
        page_bar = ttk.Scrollbar(outer, orient="vertical", command=self.scroll_area.yview)
        self.scroll_area.configure(yscrollcommand=page_bar.set)
        self.scroll_area.grid(row=0, column=0, sticky="nsew")
        page_bar.grid(row=0, column=1, sticky="ns")
        self.main = ttk.Frame(self.scroll_area, padding=16)
        main_win = self.scroll_area.create_window((0, 0), window=self.main, anchor="nw")
        self.main.bind("<Configure>", lambda e: self.scroll_area.configure(scrollregion=self.scroll_area.bbox("all")))
        self.scroll_area.bind("<Configure>", lambda e: self.scroll_area.itemconfigure(main_win, width=e.width))
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)
        self.main.columnconfigure(0, weight=1)

    def _on_mousewheel(self, e):
        if e.widget is getattr(self, "log", None) or e.delta == 0:
            return
        if self.scroll_area.yview() == (0.0, 1.0):
            return
        step = int(-e.delta / 120) or (-1 if e.delta > 0 else 1)
        self.scroll_area.yview_scroll(step, "units")

    def _build_header(self):
        """Title, Tutorial button and Theme menu."""
        header = ttk.Frame(self.main)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        header.columnconfigure(0, weight=1)
        title_box = ttk.Frame(header)
        title_box.grid(row=0, column=0, sticky="w")
        ttk.Label(title_box, text="LIU", style="Title.TLabel").pack(anchor="w")
        ttk.Label(title_box, text="Loop · Interpolate · Upscale", style="Hint.TLabel").pack(anchor="w")
        self.theme_btn = ttk.Menubutton(header, text="Theme")
        ttk.Button(header, text="Tutorial", command=self.start_tutorial).grid(row=0, column=1, sticky="e", padx=(0, 10))
        self.theme_btn.grid(row=0, column=2, sticky="e")
        self.theme_menu = tk.Menu(self.theme_btn, tearoff=False)
        for choice in THEME_CHOICES:
            self.theme_menu.add_radiobutton(label=choice, value=choice, variable=self.theme_var, command=lambda: self.apply_theme())
        self.theme_btn.configure(menu=self.theme_menu)
        self.zone_bars = []

    def _build_input_zone(self):
        """Zone 1: the clip square, file name and type."""
        zone1 = self.make_zone(1, 0)
        self.zone_header(zone1, "1  Input")
        clip_col = ttk.Frame(zone1, style="Zone.TFrame")
        clip_col.grid(row=1, column=0, sticky="w")
        self.drop = tk.Canvas(clip_col, width=SQ, height=SQ, bg=self.st["pal"]["card"], highlightthickness=0, cursor="hand2",
                         takefocus=1)
        self.drop.grid(row=0, column=0)
        self.drop.bind("<Button-1>", lambda _e: self.on_browse())
        self.drop.bind("<space>", lambda _e: self.on_browse())
        if self.dnd:
            self.drop.drop_target_register(DND_FILES)
            self.drop.dnd_bind("<<Drop>>", self.on_drop)
        ttk.Label(clip_col, textvariable=self.src_name_var, style="Zone.TLabel", wraplength=SQ).grid(
            row=1, column=0, sticky="w", pady=(8, 0))
        self.change_btn = ttk.Button(clip_col, text="Change file", command=self.on_browse)
        self.change_btn.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.change_btn.grid_remove()
        ttk.Label(clip_col, textvariable=self.kind_var, style="Zone.TLabel").grid(row=3, column=0, sticky="w", pady=(4, 0))
        if not self.dnd:
            ttk.Label(clip_col, text="Drag and drop is off. Install tkinterdnd2 to enable it. Clicking still works.",
                      style="Zone.Hint.TLabel", wraplength=SQ).grid(row=4, column=0, sticky="w", pady=(4, 0))

    def _build_timeline(self):
        """Zone 2, first part: S and E previews, the track, frame boxes and the loop row."""
        zone2 = self.make_zone(2, 24)
        self.zone_header(zone2, "2  Edit")
        self.edit = ttk.Frame(zone2, style="Zone.TFrame")
        self.edit.grid(row=1, column=0, sticky="ew")
        self.edit.columnconfigure(0, weight=1)
        pair = ttk.Frame(self.edit, style="Zone.TFrame")
        pair.grid(row=0, column=0, sticky="w")
        self.st["slot"] = {}
        for col, (which, title) in enumerate((("start", "S: Beginning"), ("end", "E: End"))):
            box = ttk.Frame(pair, style="Zone.TFrame")
            box.grid(row=0, column=col, sticky="n", padx=(0 if col == 0 else 16, 0))
            cap_var = tk.StringVar(value="")
            ttk.Label(box, text=title, style="Zone.TLabel").pack(anchor="w")
            canvas = tk.Canvas(box, width=PREV_W, height=PREV_H, bg=self.st["pal"]["preview"], highlightthickness=0)
            canvas.pack(anchor="w", pady=(4, 4))
            ttk.Label(box, textvariable=cap_var, style="Zone.Hint.TLabel", wraplength=PREV_W).pack(anchor="w")
            self.st["slot"][which] = {"canvas": canvas, "var": cap_var, "req": 0, "after": None, "img": None}
        self.prev = self.st["slot"]["start"]["canvas"]
        cap = ttk.Frame(self.edit, style="Zone.TFrame")
        cap.grid(row=1, column=0, sticky="ew", pady=(8, 2))
        ttk.Button(cap, text="?", width=2, command=lambda: self.show_help("timeline")).pack(side="right")
        self.c = tk.Canvas(self.edit, width=600, height=TL_H, bg=self.st["pal"]["track_bg"], highlightthickness=0, takefocus=1)
        self.c.grid(row=2, column=0, sticky="ew")
        self.c.bind("<ButtonPress-1>", self.on_press)
        self.c.bind("<B1-Motion>", self.on_drag)
        self.c.bind("<ButtonRelease-1>", self.on_release)
        self.c.bind("<Configure>", self.on_track_resize)
        ttk.Label(self.edit, textvariable=self.range_var, style="Zone.TLabel").grid(row=3, column=0, sticky="w", pady=(6, 0))
        frames_row = ttk.Frame(self.edit, style="Zone.TFrame")
        frames_row.grid(row=4, column=0, sticky="w", pady=(8, 0))
        ttk.Label(frames_row, text="S frame", style="Zone.TLabel").pack(side="left")
        self.s_minus = ttk.Button(frames_row, text="-", width=2, command=lambda: self.step_marker("start", -1))
        self.s_minus.pack(side="left", padx=(8, 0))
        self.s_entry = ttk.Entry(frames_row, textvariable=self.s_var, width=8)
        self.s_entry.pack(side="left", padx=(4, 0))
        self.s_plus = ttk.Button(frames_row, text="+", width=2, command=lambda: self.step_marker("start", 1))
        self.s_plus.pack(side="left", padx=(4, 20))
        self.s_entry.bind("<Return>", lambda _e: self.on_frame_entry("start"))
        self.s_entry.bind("<FocusIn>", lambda _e: self.set_focus("start"))
        ttk.Label(frames_row, text="E frame", style="Zone.TLabel").pack(side="left")
        self.e_minus = ttk.Button(frames_row, text="-", width=2, command=lambda: self.step_marker("end", -1))
        self.e_minus.pack(side="left", padx=(8, 0))
        self.e_entry = ttk.Entry(frames_row, textvariable=self.e_var, width=8)
        self.e_entry.pack(side="left", padx=(4, 0))
        self.e_plus = ttk.Button(frames_row, text="+", width=2, command=lambda: self.step_marker("end", 1))
        self.e_plus.pack(side="left", padx=(4, 20))
        self.e_entry.bind("<Return>", lambda _e: self.on_frame_entry("end"))
        self.e_entry.bind("<FocusIn>", lambda _e: self.set_focus("end"))
        self.reset_handles_btn = ttk.Button(frames_row, text="Reset S and E", command=self.on_reset_handles)
        self.reset_handles_btn.pack(side="left")
        self.step_widgets = (self.c, self.s_entry, self.e_entry, self.s_minus, self.s_plus, self.e_minus, self.e_plus)
        self.root.bind_all("<Left>", self.arrow_key(-1))
        self.root.bind_all("<Right>", self.arrow_key(1))
        self.root.bind_all("<Shift-Left>", self.arrow_key(-10))
        self.root.bind_all("<Shift-Right>", self.arrow_key(10))
        ttk.Label(self.edit, text="Type a frame number, then press Enter", style="Zone.Hint.TLabel").grid(
            row=5, column=0, sticky="w", pady=(4, 0))
        loop_row = ttk.Frame(self.edit, style="Zone.TFrame")
        loop_row.grid(row=6, column=0, sticky="w", pady=(16, 0))
        self.find_btn = ttk.Button(loop_row, textvariable=self.find_var, command=self.on_find, width=30)
        self.find_btn.pack(side="left")
        ttk.Button(loop_row, text="?", width=2, command=lambda: self.show_help("loop_find")).pack(side="left", padx=6)
        self.loop_chk = ttk.Checkbutton(loop_row, text="Make the clip loop (the end joins the start)", variable=self.loop_var,
                                   style="Zone.TCheckbutton")
        self.loop_chk.pack(side="left", padx=(18, 0))
        ttk.Button(loop_row, text="?", width=2, command=lambda: self.show_help("loop_blend")).pack(side="left", padx=6)

    def _build_settings(self):
        """Zone 2, second part: the Settings block (Style, Motion, Camera, smoothness)."""
        self.more_btn = ttk.Button(self.edit, text="Settings ▸", command=self.toggle_more)
        self.more_btn.grid(row=7, column=0, sticky="w", pady=(14, 0))
        self.more_body = ttk.Frame(self.edit, style="More.TFrame", padding=(12, 12, 12, 0))
        self.more_body.grid(row=8, column=0, sticky="ew", pady=(8, 0))
        self.more_body.columnconfigure(1, weight=1)
        LABEL_W = 15
        ttk.Label(self.more_body, text="Style (Upscale)", style="More.Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.up_row = ttk.Frame(self.more_body, style="More.TFrame")
        self.up_row.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.up_chk = ttk.Checkbutton(self.up_row, text="Upscale", variable=self.up_on_var, style="More.TCheckbutton")
        self.up_chk.pack(side="left")
        ttk.Button(self.up_row, text="?", width=2, command=lambda: self.show_help("upscale")).pack(side="left", padx=6)
        self.style_row = ttk.Frame(self.more_body, style="More.TFrame")
        self.style_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 16))
        ttk.Label(self.style_row, text="Style", width=LABEL_W, anchor="w", style="More.TLabel").pack(side="left", padx=(0, 12))
        model_row = ttk.Frame(self.style_row, style="More.TFrame")
        model_row.pack(side="left")
        for text in ("Anime", "Real"):
            holder = ttk.Frame(model_row, style="More.TFrame")
            holder.pack(side="left", padx=(0, 16))
            rb = ttk.Radiobutton(holder, text=text, value=text, variable=self.up_choice_var, style="More.TRadiobutton")
            rb.pack(side="left")
            cvar = tk.StringVar(value="")
            cb = ttk.Combobox(holder, textvariable=cvar, state="readonly", width=34)
            cb.bind("<<ComboboxSelected>>", lambda _e, n=text: self.on_style_pick(n))
            self.st["style_ui"][text] = {"rb": rb, "cb": cb, "var": cvar}
            self.up_rb.append(rb)
            self.attach_tip(rb, lambda n=text: self.style_tip(n))
            self.attach_tip(cb, lambda n=text: self.style_tip(n))
        ttk.Button(model_row, text="Refresh", command=self.refresh_styles).pack(side="left", padx=(0, 6))
        ttk.Button(model_row, text="?", width=2, command=lambda: self.show_help("model")).pack(side="left")
        ttk.Label(self.more_body, text="Motion (Interpolation)", style="More.Section.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.interp_row = ttk.Frame(self.more_body, style="More.TFrame")
        self.interp_row.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Checkbutton(self.interp_row, text="Interpolate frames", variable=self.interp_var,
                        style="More.TCheckbutton").pack(side="left")
        ttk.Button(self.interp_row, text="?", width=2, command=lambda: self.show_help("interp")).pack(side="left", padx=6)
        ttk.Label(self.more_body, text="Smoothness", width=LABEL_W, anchor="w", style="More.TLabel").grid(
            row=5, column=0, sticky="nw", padx=(0, 12), pady=(0, 4))
        self.fps_row = ttk.Frame(self.more_body, style="More.TFrame")
        self.fps_row.grid(row=5, column=1, sticky="w", pady=(0, 4))
        fps_spin = ttk.Spinbox(self.fps_row, from_=1, to=480, increment=1, textvariable=self.fps_var, width=6)
        fps_spin.pack(side="left")
        self.fps_widgets.append(fps_spin)
        ttk.Label(self.fps_row, text="frames per second", style="More.TLabel").pack(side="left", padx=(6, 0))
        ttk.Button(self.fps_row, text="?", width=2, command=lambda: self.show_help("fps")).pack(side="left", padx=6)
        if DETECTED_HZ:
            ttk.Button(self.fps_row, text=f"Use my monitor ({DETECTED_HZ} Hz)",
                       command=lambda: self.fps_var.set(str(DETECTED_HZ))).pack(side="left", padx=(6, 0))
            self.fps_widgets.append(self.fps_row.winfo_children()[-1])
        ttk.Label(self.more_body, textvariable=self.fps_hint_var, style="More.Hint.TLabel", wraplength=420, justify="left").grid(
            row=6, column=1, sticky="w", pady=(0, 8))
        self.dedup_row = ttk.Frame(self.more_body, style="More.TFrame")
        self.dedup_row.grid(row=7, column=0, columnspan=2, sticky="w", pady=(0, 10))
        self.dedup_chk = ttk.Checkbutton(self.dedup_row, text="Merge held frames (for anime; smoother motion, fewer still frames)",
                                         variable=self.dedup_var, style="More.TCheckbutton")
        self.dedup_chk.pack(side="left")
        ttk.Button(self.dedup_row, text="?", width=2, command=lambda: self.show_help("dedup")).pack(side="left", padx=6)
        ttk.Label(self.more_body, text="Camera (zoom, pan and shake)", style="More.Section.TLabel").grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(16, 8))
        self.lock_row = ttk.Frame(self.more_body, style="More.TFrame")
        self.lock_row.grid(row=9, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ttk.Checkbutton(self.lock_row, text="Lock camera (zoom, pan and shake)", variable=self.lock_var,
                        style="More.TCheckbutton").pack(side="left")
        ttk.Button(self.lock_row, text="?", width=2, command=lambda: self.show_help("lock")).pack(side="left", padx=6)
        self.close_line = tk.Frame(self.more_body, height=1, bg=self.st["pal"]["muted"])
        self.close_line.grid(row=10, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        hide_btn = ttk.Button(self.more_body, text="Hide settings ▴", command=self.toggle_more)
        hide_btn.grid(row=11, column=0, columnspan=2, sticky="w", pady=(8, 12))
        self.fps_var.trace_add("write", lambda *_: self.apply_interp_view())
        self.interp_var.trace_add("write", self.apply_interp_view)
        self.apply_interp_view()

    def _build_output_zone(self):
        """Zone 3: name, folder, file type, colour quality, and the Render bar."""
        zone3 = self.make_zone(3, 24)
        self.zone_header(zone3, "3  Output")
        LABEL_W = 15
        self.out_sec = ttk.Frame(zone3, style="Zone.TFrame")
        self.out_sec.grid(row=1, column=0, sticky="ew")
        self.out_sec.columnconfigure(1, weight=1)
        ttk.Label(self.out_sec, text="Output name", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=4)
        self.name_entry = ttk.Entry(self.out_sec, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=1, sticky="ew", pady=4)
        self.reset_btn = ttk.Button(self.out_sec, text="Reset name", command=self.on_reset_name)
        self.reset_btn.grid(row=0, column=2, padx=(8, 0), pady=4)
        ttk.Label(self.out_sec, text="Save to", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Entry(self.out_sec, textvariable=self.folder_var, state="readonly").grid(row=1, column=1, sticky="ew", pady=4)
        self.folder_btn = ttk.Button(self.out_sec, text="Change...", command=self.on_change_folder)
        self.folder_btn.grid(row=1, column=2, padx=(8, 0), pady=4)
        ttk.Label(self.out_sec, text="File type", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=4)
        fmt_row = ttk.Frame(self.out_sec, style="Zone.TFrame")
        fmt_row.grid(row=2, column=1, columnspan=2, sticky="w", pady=4)
        for text in ("MP4 video", "GIF animation"):
            rb = ttk.Radiobutton(fmt_row, text=text, value=text, variable=self.out_fmt_var, style="Zone.TRadiobutton")
            rb.pack(side="left", padx=(0, 16))
            self.fps_widgets.append(rb)
        ttk.Label(self.out_sec, text="Colour quality", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 12), pady=4)
        depth_row = ttk.Frame(self.out_sec, style="Zone.TFrame")
        depth_row.grid(row=3, column=1, columnspan=2, sticky="w", pady=4)
        for text in ("10-bit", "8-bit"):
            rb = ttk.Radiobutton(depth_row, text=text, value=text, variable=self.depth_var, style="Zone.TRadiobutton")
            rb.pack(side="left", padx=(0, 14))
            self.fps_widgets.append(rb)
        ttk.Button(depth_row, text="?", width=2, command=lambda: self.show_help("depth")).pack(side="left")
        ttk.Label(self.out_sec, textvariable=self.res_var, style="Zone.Hint.TLabel", wraplength=460, justify="left").grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(self.out_sec, textvariable=self.save_hint_var, style="Zone.Hint.TLabel").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))
        bar = ttk.Frame(zone3, style="Zone.TFrame")
        bar.grid(row=2, column=0, sticky="ew", pady=(16, 0))
        bar.columnconfigure(1, weight=1)
        pal0 = self.st["pal"]
        self.render_btn = tk.Button(bar, text="Render", command=self.on_render, font=(FONT, SIZES["render"], "bold"),
                               fg=pal0["accent_text"], bg=pal0["dis_bg"], activeforeground=pal0["accent_text"],
                               activebackground=pal0["accent_hover"], disabledforeground=pal0["dis_fg"],
                               relief="flat", padx=36, pady=10, cursor="hand2", state="disabled")
        self.render_btn.pack(side="right")
        self.cancel_btn = ttk.Button(bar, text="Cancel", command=self.on_cancel)
        self.cancel_btn.pack(side="right", padx=(0, 12))
        self.open_btn = ttk.Button(bar, text="Open folder", command=self.on_open_folder)
        self.status_lbl = ttk.Label(bar, textvariable=self.status_var, style="Zone.Status.TLabel")
        self.status_lbl.pack(side="left", padx=(0, 16))

    def _build_details(self):
        """The Details log under the zones."""
        pal0 = self.st["pal"]
        det = ttk.Frame(self.main)
        det.grid(row=4, column=0, sticky="nsew", pady=(24, 0))
        det.columnconfigure(0, weight=1)
        det.rowconfigure(1, weight=1)
        ttk.Label(det, text="Details", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.log = tk.Text(det, height=6, wrap="word", state="disabled", font=("Consolas", SIZES["mono"]), relief="flat",
                      bg=pal0["log"], fg=pal0["ink"], insertbackground=pal0["ink"])
        scroll = ttk.Scrollbar(det, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.grid(row=1, column=0, sticky="nsew")
        scroll.grid(row=1, column=1, sticky="ns")
        self.name_var.trace_add("write", self.on_name_write)
        self.folder_var.trace_add("write", self.update_save_hint)
        self.up_on_var.trace_add("write", self.on_up_change)
        self.up_choice_var.trace_add("write", self.on_up_change)
        self.up_on_var.trace_add("write", lambda *_: self.apply_upscale_view())
        self.out_fmt_var.trace_add("write", self.update_save_hint)
        self.fps_var.trace_add("write", lambda *_: self.update_name())
        for var in (self.folder_var, self.fps_var, self.depth_var, self.up_choice_var, self.up_on_var, self.loop_var, self.theme_var, self.interp_var, self.dedup_var, self.lock_var):
            var.trace_add("write", self.save_now)
        self.update_name()
        self.update_save_hint()
        self.reset_previews("Preview appears when you move the S or E marker")
        self.draw_drop()
        self.draw()
        self.apply_more(save=False)
        self.apply_upscale_view(refit=False)

    def _start(self):
        """Theme, key bindings and the timers that run after the window opens."""
        self.root.report_callback_exception = self.on_callback_error
        self.root.bind("<FocusIn>", self.on_focus_in, add="+")
        self.apply_theme()
        self.st["tut_targets"] = {
            "input": self.drop, "timeline": self.c, "find": self.find_btn, "style": self.style_row, "style_up": self.up_row,
            "motion": self.interp_row, "camera": self.lock_row, "output": self.out_sec, "render": self.render_btn, "theme": self.theme_btn,
        }
        self.root.after(900, self.ask_first_run)
        self.root.bind_all("<Return>", self.on_return)
        self.root.bind_all("<Escape>", self.on_escape)
        self.root.bind_all("<Control-o>", self.on_open_shortcut)
        self.root.after(50, self.fit_window)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(300, self.start_env_check)
        self.root.after(400, self.refresh_styles)
        self.set_busy(False)
        self.poll()

    def show_help(self, key):
        title, text = HELP[key]
        text = re.sub(r"(?<=[.!?])[ \t]+(?=\S)", "\n", text)
        messagebox.showinfo(title, text, parent=self.root)

    def on_callback_error(self, exc, value, tb):
        """An unexpected error in a button or timer: show it, instead of failing silently under pythonw."""
        self.log_line("".join(traceback.format_exception(exc, value, tb)).rstrip())
        self.set_busy(False, "Something went wrong. The Details box has the error.")
        messagebox.showerror("LIU", f"Something went wrong: {value}\n\nThe Details box has the full error.",
                             parent=self.root)

    def log_line(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh_controls(self):
        busy = self.st["busy"]
        ready = not busy and self.st["total"] > 0
        set_enabled(self.folder_btn, not busy)
        set_enabled(self.reset_btn, not busy)
        set_enabled(self.find_btn, ready)
        set_enabled(self.up_chk, not busy)
        set_enabled(self.loop_chk, not busy)
        for rb in self.up_rb:
            set_enabled(rb, not busy and self.up_on_var.get())
        for w in self.fps_widgets:
            set_enabled(w, not busy)
        set_enabled(self.name_entry, not busy)
        self.apply_interp_view()
        set_enabled(self.s_entry, ready)
        set_enabled(self.e_entry, ready)
        for b in (self.s_minus, self.s_plus, self.e_minus, self.e_plus, self.reset_handles_btn):
            set_enabled(b, ready)
        set_enabled(self.cancel_btn, self.st["ctl"] is not None and not self.st["ctl"]["cancelled"])
        pal = self.st["pal"]
        self.render_btn.configure(state="normal" if ready else "disabled", bg=pal["accent"] if ready else pal["dis_bg"])

    def set_busy(self, busy, message=None):
        self.st["busy"] = busy
        if not busy:
            self.st["ctl"] = None
        if message is not None:
            self.status_var.set(message)
        if not busy:
            self.find_var.set("Find best loop point")
        self.refresh_controls()

    def draw_drop(self):
        self.drop.delete("all")
        pal = self.st["pal"]
        if not self.st["src"]:
            self.drop.create_rectangle(6, 6, SQ - 6, SQ - 6, outline=pal["border"], width=2, dash=(6, 4))
            self.drop.create_text(SQ / 2, SQ / 2 - 16, text="Drag and drop a video or GIF here", width=SQ - 24,
                             justify="center", fill=pal["ink"], font=(FONT, SIZES["body"], "bold"))
            self.drop.create_text(SQ / 2, SQ / 2 + 24, text="or click to browse files", width=SQ - 24,
                             justify="center", fill=pal["muted"], font=(FONT, SIZES["body"]))
            self.src_name_var.set("")
            self.change_btn.grid_remove()
            return
        if self.st["src_img"] is not None:
            self.drop.create_image(SQ / 2, SQ / 2, image=self.st["src_img"])
        else:
            self.drop.create_text(SQ / 2, SQ / 2, text="Reading the clip..." if self.st["busy"] else "No preview",
                             fill=pal["muted"], font=(FONT, SIZES["body"]))
        name = os.path.basename(self.st["src"])
        self.src_name_var.set(name if len(name) <= 40 else name[:37] + "...")
        self.change_btn.grid()


    def save_now(self, *_):
        """Remember the window's choices in %LOCALAPPDATA%\\LIU\\settings.json. A failed write is silent."""
        save_settings({"folder": self.folder_var.get(), "fps": self.fps_var.get(), "depth": self.depth_var.get(),
                       "style": self.up_choice_var.get(), "upscale_on": self.up_on_var.get(), "loop": self.loop_var.get(),
                       "theme": self.theme_var.get(), "more_open": self.st["more_open"],
                       "interpolate": self.interp_var.get(), "dedup": self.dedup_var.get(), "lock_camera": self.lock_var.get(),
                       "style_models": dict(self.st["style_pick"]), "tutorial_seen": self.st["tutorial_seen"]})

    def tick_progress(self):
        """Every 500 ms while a render runs, show smoothgpu's real percentage and time left."""
        if self.st["ctl"] is None:
            return
        text = progress_percent_text(read_progress(), self.st["job_since"])
        if text:
            self.status_var.set(text)
        self.root.after(500, self.tick_progress)

    def on_cancel(self):
        ctl = self.st["ctl"]
        if ctl is None or ctl["cancelled"]:
            return
        set_enabled(self.cancel_btn, False)
        self.status_var.set("Cancelling...")
        threading.Thread(target=cancel_job, args=(ctl,), daemon=True).start()

    def on_close(self):
        ctl = self.st["ctl"]
        if ctl is not None and not ctl["cancelled"]:
            question = ("A render is running. Stop it?" if self.st["job"] == "render"
                        else "A loop search is running. Stop it?")
            if not messagebox.askyesno("LIU", question, parent=self.root):
                return
            cancel_job(ctl)
            ctl["done"].wait(15)
        self.save_now()
        self.root.destroy()

    def on_open_folder(self):
        folder = os.path.dirname(self.st["last_out"]) if self.st["last_out"] else ""
        if not folder or not os.path.isdir(folder):
            self.status_var.set("That folder was not found. It may have been moved or deleted.")
            return
        try:
            os.startfile(folder)
        except OSError as e:
            messagebox.showerror("LIU", f"Windows could not open that folder: {e}", parent=self.root)

    def load_source(self, path):
        if self.st["busy"] or not path:
            return
        path = os.path.normpath(path)
        if not os.path.isfile(path):
            messagebox.showerror("LIU", "That file was not found.", parent=self.root)
            return
        kind = input_kind(path)
        self.st["token"] += 1
        self.st.update(src=path, kind=kind, total=0, fps=0.0, start=0, end=0, drag=None, thumbs=[], src_img=None)
        self.kind_var.set("Type: GIF animation" if kind == "gif" else "Type: video")
        self.refresh_style_row()
        self.folder_var.set(os.path.dirname(path))
        self.range_var.set("")
        self.reset_previews("Reading the clip...")
        self.update_name()
        self.draw()
        self.draw_drop()
        self.set_busy(True, "Reading the clip...")
        threading.Thread(target=run_probe, args=(self.events, self.st["token"], path, kind), daemon=True).start()

    def on_browse(self):
        if self.st["busy"]:
            return
        path = filedialog.askopenfilename(parent=self.root, filetypes=FILETYPES)
        if path:
            self.load_source(path)

    def on_drop(self, event):
        try:
            paths = self.root.tk.splitlist(event.data)
        except tk.TclError:
            return
        if paths:
            self.load_source(paths[0])

    def update_save_hint(self, *_):
        name = self.name_var.get().strip()
        folder = self.folder_var.get()
        if name and folder:
            ext = "gif" if self.out_fmt_var.get().startswith("GIF") else "mp4"
            self.save_hint_var.set(f"Will save as: {os.path.join(folder, name)}.{ext}")
        else:
            self.save_hint_var.set("Will save as: (type a name)")

    def update_name(self):
        if self.st["name_user"]:
            return
        self.st["setting_name"] = True
        try:
            rng = (self.st["start"], self.st["end"]) if self.st["total"] else (None, None)
            fps_val = parse_fps(self.fps_var.get()) if self.interp_var.get() else None
            self.name_var.set(default_output_name(self.st["src"], self.up_on_var.get(), self.up_choice_var.get(), *rng, fps=fps_val))
        finally:
            self.st["setting_name"] = False

    def on_name_write(self, *_):
        if not self.st["setting_name"]:
            self.st["name_user"] = True
        self.update_save_hint()

    def on_reset_name(self):
        self.st["name_user"] = False
        self.update_name()

    def on_up_change(self, *_):
        self.update_name()
        self.refresh_controls()

    def on_change_folder(self):
        if self.st["busy"]:
            return
        kw = {"initialdir": self.folder_var.get()} if self.folder_var.get() else {}
        path = filedialog.askdirectory(parent=self.root, title="Save to", **kw)
        if path:
            self.folder_var.set(os.path.normpath(path))

    def on_find(self):
        if self.st["busy"] or not self.st["total"]:
            return
        ctl = new_control()
        self.st["ctl"], self.st["job"] = ctl, "find"
        self.set_busy(True, "Searching for the best loop... 0%")
        self.find_var.set("Searching for the best loop... 0%")
        threading.Thread(target=run_find, args=(self.events, self.st["token"], self.st["src"], self.st["fps"], ctl), daemon=True).start()

    def on_render(self):
        if self.st["busy"]:
            return
        src = self.st["src"]
        if not src or not os.path.isfile(src) or not self.st["total"]:
            messagebox.showerror("No clip", "Pick a video or GIF first.", parent=self.root)
            return
        if self.st["end"] - self.st["start"] < 2:
            messagebox.showerror("Range too short", "The E marker must be at least 2 frames after the S marker.",
                                 parent=self.root)
            return
        name = self.name_var.get().strip()
        folder = self.folder_var.get()
        name_err = validate_output_name(name)
        if name_err:
            messagebox.showerror("Invalid name", name_err, parent=self.root)
            return
        if not os.path.isdir(folder):
            messagebox.showerror("No folder", "The folder to save to does not exist. Pick another one with Change.",
                                 parent=self.root)
            return
        kind = self.st["kind"]
        interp, lock = self.interp_var.get(), self.lock_var.get()
        if not (interp or self.up_on_var.get() or lock):
            messagebox.showinfo("LIU", "Nothing to do: turn on at least one step.", parent=self.root)
            return
        keys = upscale_keys(kind, self.up_on_var.get(), self.up_choice_var.get(), self.model_pick(self.up_choice_var.get(), kind))
        prefix = os.path.join(folder, name)
        if interp:
            fps_val = parse_fps(self.fps_var.get())
            if fps_val is None:
                return messagebox.showerror("Frames per second",
                                            "Type a whole number from 1 to 480 in the frames per second box.",
                                            parent=self.root)
        else:
            fps_val = max(1, round(self.st["fps"] or 1))
        fmt = "gif" if self.out_fmt_var.get().startswith("GIF") else "mp4"
        depth = "8bit" if self.depth_var.get().startswith("8") else "10bit"
        cfg = dict(res=OUTPUT_HEIGHT, src=src, kind=kind, src_fps=self.st["fps"], keys=keys, fps=str(fps_val),
                   loop=self.loop_var.get(), interp=interp, dedup=self.dedup_var.get(), lock=lock,
                   start=self.st["start"], end=self.st["end"], prefix=prefix, fmt=fmt, depth=depth)
        existing = existing_outputs(prefix, fmt)
        if existing:
            names = ", ".join(os.path.basename(p) for p in existing)
            verb = "already exists" if len(existing) == 1 else "already exist"
            if not messagebox.askyesno("LIU", f"{names} {verb}. Replace?", parent=self.root):
                return
        shown = self.up_choice_var.get() if keys else "none"
        self.log_line(f"--- {'GIF' if kind == 'gif' else 'Video'} / Upscale: {shown} / "
                 f"{'Looping clip' if cfg['loop'] else 'Plain clip'} / {cfg['fps']} fps / "
                 f"frames {display_frame(cfg['start'])} to {cfg['end']}: {src}")
        ctl = new_control()
        self.st["ctl"], self.st["job"], self.st["job_since"] = ctl, "render", time.time()
        self.open_btn.pack_forget()
        self.set_busy(True, "Starting...")
        threading.Thread(target=run_job, args=(self.events, self.st["token"], cfg, ctl), daemon=True).start()
        self.root.after(500, self.tick_progress)

    def poll(self):
        try:
            while True:
                item = self.events.get_nowait()
                kind = item[0]
                if kind == "env":
                    self.show_env(item[1])
                    continue
                if kind == "styles":
                    self.st["style_opts"] = item[1]
                    self.refresh_style_row()
                    continue
                if kind == "ask":
                    _, tok, message, answer, asked = item
                    if tok != self.st["token"] or (self.st["ctl"] and self.st["ctl"]["cancelled"]):
                        answer[0] = False
                    else:
                        answer[0] = messagebox.askyesno("Download AI model", message, parent=self.root)
                    asked.set()
                    continue
                if item[1] != self.st["token"]:
                    continue
                if kind == "clip":
                    self.st["total"], self.st["fps"] = item[2], item[3]
                    sw, sh = item[4], item[5]
                    self.st["pw"], self.st["ph"] = fit_box(sw, sh, PREV_W, PREV_H)
                    for which in ("start", "end"):
                        self.st["slot"][which]["canvas"].configure(width=self.st["pw"], height=self.st["ph"])
                    tw, th = fit_box(sw, sh, 96, TL_H - 12)
                    self.st["thumbs"] = []
                    self.place_handles(0, self.st["total"])
                    self.set_busy(False, f"Loaded: {self.st['total']} frames, {self.st['total'] / (self.st['fps'] or 1.0):.2f} s, {sw}x{sh}.")
                    self.draw_drop()
                    threading.Thread(target=run_thumbs,
                                     args=(self.events, self.st["token"], self.st["src"], self.st["total"], self.st["fps"], tw, th),
                                     daemon=True).start()
                    threading.Thread(target=run_source_thumb, args=(self.events, self.st["token"], self.st["src"], SQ),
                                     daemon=True).start()
                    self.show_both_previews()
                elif kind == "srcthumb":
                    if item[2] is not None:
                        try:
                            self.st["src_img"] = tk.PhotoImage(data=item[2], format="ppm")
                        except tk.TclError:
                            self.st["src_img"] = None
                        self.draw_drop()
                elif kind == "thumbs":
                    self.st["thumbs"] = []
                    for frame, data in item[2]:
                        try:
                            self.st["thumbs"].append((frame, tk.PhotoImage(data=data, format="ppm")))
                        except tk.TclError:
                            pass
                    self.draw()
                elif kind == "preview":
                    _k, _tok, which, req, data = item
                    if req == self.st["slot"][which]["req"]:
                        self.show_slot(which, data, "No preview for this frame")
                elif kind == "progress":
                    text = f"Searching for the best loop... {item[2]}%"
                    self.find_var.set(text)
                    self.status_var.set(text)
                elif kind == "loop":
                    _, _t, a, b, seam = item
                    self.place_handles(a, b)
                    self.loop_var.set(True)
                    self.show_both_previews()
                    self.log_line(f"Loop found: frames {display_frame(a)} to {b}. Difference at the join: {seam:.2f} "
                             "(lower is smoother).")
                    self.set_busy(False, f"Loop found: frames {display_frame(a)} to {b}. \"Make the clip loop\" is ticked. "
                                    "Drag S or E to adjust.")
                elif kind == "log":
                    self.log_line(item[2])
                elif kind == "status":
                    self.status_var.set(item[2])
                elif kind == "idle":
                    self.set_busy(False, item[2])
                elif kind == "error":
                    _, _t, plain, detail = item
                    self.log_line("ERROR: " + detail)
                    self.set_busy(False, plain)
                    messagebox.showerror("LIU", plain, parent=self.root)
                elif kind == "done":
                    self.st["last_out"] = item[2]
                    self.set_busy(False, f"Finished: {item[2]}")
                    self.open_btn.pack(side="left", padx=(10, 0), before=self.status_lbl)
                elif kind == "kept":
                    self.st["last_out"] = item[2]
                    self.log_line("ERROR: The GIF could not be made. " + item[3])
                    self.set_busy(False, f"The GIF could not be made. The MP4 was kept as {item[2]}")
                    self.open_btn.pack(side="left", padx=(10, 0), before=self.status_lbl)
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self.poll)

    def style_key(self, name):
        return name.lower()

    def current_kind(self):
        return self.st["kind"] if self.st["kind"] in ("video", "gif") else None

    def style_tip(self, name):
        if self.st["style_opts"] is None:
            return "Checking the upscaler files..."
        return hover_text(self.st["style_opts"].get(self.style_key(name), []))

    def attach_tip(self, widget, text_fn):
        """A plain tk tooltip: it appears after about 500 ms of hovering and hides when the pointer leaves."""
        state = {"after": None, "win": None}

        def hide(_e=None):
            if state["after"] is not None:
                self.root.after_cancel(state["after"])
                state["after"] = None
            if state["win"] is not None:
                state["win"].destroy()
                state["win"] = None

        def show():
            state["after"] = None
            pal = self.st["pal"]
            win = tk.Toplevel(self.root)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{widget.winfo_rootx() + 12}+{widget.winfo_rooty() + widget.winfo_height() + 6}")
            tk.Label(win, text=text_fn(), justify="left", bg=pal["card"], fg=pal["ink"], relief="solid", bd=1,
                     padx=8, pady=6, wraplength=460, font=(FONT, SIZES["hint"])).pack()
            state["win"] = win

        def enter(_e):
            hide()
            state["after"] = self.root.after(500, show)

        widget.bind("<Enter>", enter, add="+")
        widget.bind("<Leave>", hide, add="+")
        widget.bind("<ButtonPress>", hide, add="+")

    def refresh_styles(self):
        """Re-list the upscaler files. Loading a model file takes a moment, so the check runs in a worker thread."""
        tok = self.st["token"]

        def work():
            opts = {"anime": [], "real": []}
            if models is not None:
                try:
                    opts = {"anime": models.list_options("anime"), "real": models.list_options("real")}
                except Exception as e:
                    self.events.put(("log", tok, f"Could not check the upscaler files: {e}"))
            self.events.put(("styles", opts))
        threading.Thread(target=work, daemon=True).start()

    def refresh_style_row(self):
        """Each style shows its one usable model as the radio label, or a dropdown when several are usable."""
        ui = self.st["style_ui"]
        if not ui:
            return
        kind = self.current_kind()
        for name in ("Anime", "Real"):
            key, w = self.style_key(name), ui[name]
            if self.st["style_opts"] is None:
                w["cb"].pack_forget()
                w["rb"].configure(text=f"{name} (checking files...)")
                w["rb"].pack(side="left")
                continue
            state = style_row_state(self.st["style_opts"].get(key, []), name, kind, self.st["style_pick"].get(key))
            if state["picked"]:
                self.st["style_pick"][key] = state["picked"]
            if state["mode"] == "dropdown":
                w["rb"].pack_forget()
                w["cb"].configure(values=state["labels"])
                w["var"].set(state["labels"][state["keys"].index(state["picked"])])
                w["cb"].pack(side="left")
            else:
                w["cb"].pack_forget()
                w["rb"].configure(text=state["text"] if state["mode"] == "single" else f"{name} (no usable model)")
                w["rb"].pack(side="left")

    def on_style_pick(self, name):
        """The user chose a model in a style's dropdown: remember it and make that style the one in use."""
        key = self.style_key(name)
        state = style_row_state(self.st["style_opts"].get(key, []), name, self.current_kind(), None)
        label = self.st["style_ui"][name]["var"].get()
        if label in state["labels"]:
            self.st["style_pick"][key] = state["keys"][state["labels"].index(label)]
        self.up_choice_var.set(name)
        self.save_now()

    def model_pick(self, style_name, kind):
        """The model key chosen for a style, or None (the default for that kind)."""
        if self.st["style_opts"] is None:
            return None
        key = self.style_key(style_name)
        return style_row_state(self.st["style_opts"].get(key, []), style_name, kind,
                               self.st["style_pick"].get(key))["picked"]

    def show_env(self, problems):
        """Startup check result: the first problem on the status line, every problem in Details."""
        for p in problems:
            self.log_line("Setup: " + p)
        if problems:
            more = f" ({len(problems) - 1} more in Details)" if len(problems) > 1 else ""
            self.status_var.set(problems[0] + more)

    def start_env_check(self):
        """Runs the startup check in a worker thread, so the window never waits for the render Python."""
        threading.Thread(target=lambda: self.events.put(("env", environment_problems())), daemon=True).start()


    def make_zone(self, row, gap):
        z = ttk.Frame(self.main, style="ZoneBox.TFrame", padding=16)
        z.grid(row=row, column=0, sticky="ew", pady=(gap, 0))
        z.columnconfigure(0, weight=1)
        return z

    def zone_header(self, zone, text):
        """Same header for every zone: a short bar, then the bold 11 pt number and name, in a fixed-height row."""
        hdr = ttk.Frame(zone, style="Zone.TFrame")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        hdr.columnconfigure(1, weight=1)
        hdr.rowconfigure(0, minsize=24)
        bar = tk.Frame(hdr, width=4, height=18, bg=self.st["pal"]["muted"])
        bar.grid(row=0, column=0, sticky="ns", pady=3, padx=(0, 10))
        self.zone_bars.append(bar)
        ttk.Label(hdr, text=text, style="Zone.Section.TLabel").grid(row=0, column=1, sticky="w")
        return hdr

    def toggle_more(self):
        self.st["more_open"] = not self.st["more_open"]
        self.apply_more()

    def apply_more(self, save=True):
        if self.st["more_open"]:
            self.more_body.grid()
            self.more_btn.configure(text="Settings ▾")
        else:
            self.more_body.grid_remove()
            self.more_btn.configure(text="Settings ▸")
        if save:
            self.save_now()
            self.fit_window()

    def apply_upscale_view(self, refit=True):
        if self.up_on_var.get():
            self.style_row.grid()
        else:
            self.style_row.grid_remove()
        if refit:
            self.fit_window()

    def apply_interp_view(self, *_):
        """Smoothness and dedup are greyed out while interpolation is off (the output keeps the source's rate)."""
        on = self.interp_var.get()
        for child in self.fps_row.winfo_children():
            try:
                set_enabled(child, on and not self.st["busy"])
            except tk.TclError:
                pass
        set_enabled(self.dedup_chk, on and not self.st["busy"])
        self.fps_hint_var.set(fps_hint(self.fps_var.get(), DETECTED_HZ) if on else "Not used when interpolation is off.")

    def apply_theme(self, *_):
        """Recolour the whole window for the theme chosen in the Theme menu: ttk styles first, then the plain tk
        widgets and canvases, which are redrawn in the new colours."""
        resolved = resolve_theme(self.theme_var.get())
        self._applied_theme = resolved
        pal = THEMES[resolved]
        self.st["pal"] = pal
        setup_style(self.root, pal)
        self.scroll_area.configure(bg=pal["page"])
        self.drop.configure(bg=pal["card"])
        self.c.configure(bg=pal["track_bg"])
        for bar_ in self.zone_bars:
            bar_.configure(bg=pal["muted"])
        self.close_line.configure(bg=pal["muted"])
        self.log.configure(bg=pal["log"], fg=pal["ink"], insertbackground=pal["ink"])
        self.theme_menu.configure(bg=pal["card"], fg=pal["ink"], activebackground=pal["zone_more"],
                             activeforeground=pal["ink"])
        self.render_btn.configure(fg=pal["accent_text"], activebackground=pal["accent_hover"],
                             activeforeground=pal["accent_text"], disabledforeground=pal["dis_fg"],
                             highlightbackground=pal["zone"], highlightcolor=pal["accent"], highlightthickness=2)
        for which in ("start", "end"):
            s = self.st["slot"][which]
            s["canvas"].configure(bg=pal["preview"])
            if s["img"] is None:
                self.show_slot(which, None, s.get("note", ""))
        self.refresh_controls()
        self.draw_drop()
        self.draw()

    def on_focus_in(self, e):
        if e.widget is self.root and self.theme_var.get() == THEME_CHOICES[0]:
            if resolve_theme(self.theme_var.get()) != self._applied_theme:
                self.apply_theme()

    def on_return(self, _e):
        try:
            focus = self.root.focus_get()
        except KeyError:
            focus = None
        if focus in (self.s_entry, self.e_entry, self.log):
            return None
        if focus is self.drop:
            self.on_browse()
            return "break"
        if self.render_btn.cget("state") == "normal":
            self.on_render()
            return "break"
        return None

    def on_escape(self, _e):
        if self.st["welcome"] is not None:
            self.welcome_close(False)
            return "break"
        if self.st["tutorial"] is not None:
            self.tutorial_end()
            return "break"
        ctl = self.st["ctl"]
        if ctl is not None and not ctl["cancelled"] and self.st["job"] == "render":
            if messagebox.askyesno("LIU", "Stop the render?", parent=self.root):
                self.on_cancel()
            return "break"
        return None

    def on_open_shortcut(self, _e):
        self.on_browse()
        return "break"

    def fit_window(self):
        """Open the window as large as the screen allows (the content scrolls if it is still taller)."""
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        want_w = self.main.winfo_reqwidth() + 40
        want_h = self.main.winfo_reqheight()
        w = max(760, min(want_w, sw - 60))
        h = max(520, min(want_h, sh - 120))
        x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2 - 20)
        self.root.geometry(f"{w}x{h}+{x}+{y}")


def build(root):
    """Build the window on root and return its widgets and state (used by tests and main)."""
    return App(root).handles


def main():
    root = None
    if TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
        except Exception:
            root = None
    if root is None:
        root = tk.Tk()
    build(root)
    root.mainloop()


if __name__ == "__main__":
    main()
