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
from tkinter import filedialog, messagebox, ttk

import config
from theme import (FONT, SIZES, THEMES, THEME_CHOICES, resolve_theme, set_enabled, setup_style)
from helpers import (TUTORIAL_STEPS, clamp_handles, clean_settings, default_output_name, display_frame,
    environment_problems, existing_outputs, fps_hint, hover_text, input_kind, load_settings, output_size_text,
    overlay_items, parse_fps, place_card, progress_percent_text, read_progress, save_settings, should_offer_tutorial,
    step_handles, style_row_state, tutorial_step, typed_to_index, upscale_keys)
from workers import (cancel_job, fit_box, new_control, run_find, run_job, run_preview, run_probe, run_source_thumb,
    run_thumbs)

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
_fps_base = [240, 144, 120, 60]
if DETECTED_HZ and DETECTED_HZ not in _fps_base:
    _fps_base = sorted(_fps_base + [DETECTED_HZ], reverse=True)
FPS_CHOICES = [str(v) for v in _fps_base]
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
    "lock": ("Lock camera (zoom, pan and shake)",
             "Removes zoom, pan and camera shake by tracking the picture from frame to frame. The background stays "
             "still. Not for footage where the camera should move on purpose."),
    "timeline": ("Timeline",
                 "Drag the blue S marker (start) and the orange E marker (end). E is the first frame that is NOT saved, "
                 "so a loop ends on the frame that matches the start."),
}


SQ = 260
PREV_W, PREV_H = 240, 135
TL_H, PAD = 64, 14


def build(root):
    """Builds the window. Returns a dict with the widgets and state, so a test can drive it."""
    dnd = TkinterDnD is not None and isinstance(root, TkinterDnD.Tk)
    root.title("LIU")
    root.minsize(760, 520)

    events = queue.Queue()
    st = {"token": 0, "src": "", "kind": "video", "total": 0, "fps": 0.0, "start": 0, "end": 0, "drag": None,
          "thumbs": [], "src_img": None, "busy": False,
          "tl_w": 600, "name_user": False, "setting_name": False, "last_prefix": "",
          "pw": PREV_W, "ph": PREV_H, "pal": THEMES["light"],
          "ctl": None, "job_since": 0.0, "last_out": "", "kind": "", "focus": "start",
          "style_opts": None, "style_ui": {}, "style_pick": {}}
    saved = clean_settings(load_settings(), FPS_DEFAULT)
    st["more_open"] = saved["more_open"]
    st["style_pick"] = dict(saved["style_models"])
    st["tutorial_seen"] = saved["tutorial_seen"]
    st["tutorial"] = None
    st["welcome"] = None
    st["tut_targets"] = {}
    name_var = tk.StringVar()
    folder_var = tk.StringVar(value=saved["folder"])
    save_hint_var = tk.StringVar()
    up_on_var = tk.BooleanVar(value=saved["upscale_on"])
    up_choice_var = tk.StringVar(value=saved["style"])
    fps_var = tk.StringVar(value=saved["fps"])
    fps_hint_var = tk.StringVar(value="")
    depth_var = tk.StringVar(value=saved["depth"])
    up_rb, fps_widgets = [], []
    loop_var = tk.BooleanVar(value=saved["loop"])
    interp_var = tk.BooleanVar(value=saved["interpolate"])
    lock_var = tk.BooleanVar(value=saved["lock_camera"])
    s_var, e_var = tk.StringVar(value=""), tk.StringVar(value="")
    res_var = tk.StringVar(value=output_size_text(OUTPUT_HEIGHT, MAIN_MONITOR is not None))
    status_var = tk.StringVar(value="Drop a video or GIF to start.")
    range_var = tk.StringVar(value="")
    kind_var = tk.StringVar(value="Type: Video")
    src_name_var = tk.StringVar(value="")
    out_fmt_var = tk.StringVar(value="MP4 video")
    find_var = tk.StringVar(value="Find best loop point")
    theme_var = tk.StringVar(value=saved["theme"])

    def show_help(key):
        title, text = HELP[key]
        text = re.sub(r"(?<=[.!?])[ \t]+(?=\S)", "\n", text)
        messagebox.showinfo(title, text, parent=root)

    def log_line(text):
        log.configure(state="normal")
        log.insert("end", text + "\n")
        log.see("end")
        log.configure(state="disabled")

    def refresh_controls():
        busy = st["busy"]
        ready = not busy and st["total"] > 0
        set_enabled(folder_btn, not busy)
        set_enabled(reset_btn, not busy)
        set_enabled(find_btn, ready)
        set_enabled(up_chk, not busy)
        set_enabled(loop_chk, not busy)
        for rb in up_rb:
            set_enabled(rb, not busy and up_on_var.get())
        for w in fps_widgets:
            set_enabled(w, not busy)
        set_enabled(name_entry, not busy)
        apply_interp_view()
        set_enabled(s_entry, ready)
        set_enabled(e_entry, ready)
        for b in (s_minus, s_plus, e_minus, e_plus, reset_handles_btn):
            set_enabled(b, ready)
        set_enabled(cancel_btn, st["ctl"] is not None and not st["ctl"]["cancelled"])
        pal = st["pal"]
        render_btn.configure(state="normal" if ready else "disabled", bg=pal["accent"] if ready else pal["dis_bg"])

    def set_busy(busy, message=None):
        st["busy"] = busy
        if not busy:
            st["ctl"] = None
        if message is not None:
            status_var.set(message)
        if not busy:
            find_var.set("Find best loop point")
        refresh_controls()

    def draw_drop():
        drop.delete("all")
        pal = st["pal"]
        if not st["src"]:
            drop.create_rectangle(6, 6, SQ - 6, SQ - 6, outline=pal["border"], width=2, dash=(6, 4))
            drop.create_text(SQ / 2, SQ / 2 - 16, text="Drag and drop a video or GIF here", width=SQ - 24,
                             justify="center", fill=pal["ink"], font=(FONT, SIZES["body"], "bold"))
            drop.create_text(SQ / 2, SQ / 2 + 24, text="or click to browse files", width=SQ - 24,
                             justify="center", fill=pal["muted"], font=(FONT, SIZES["body"]))
            src_name_var.set("")
            change_btn.grid_remove()
            return
        if st["src_img"] is not None:
            drop.create_image(SQ / 2, SQ / 2, image=st["src_img"])
        else:
            drop.create_text(SQ / 2, SQ / 2, text="Reading the clip..." if st["busy"] else "No preview",
                             fill=pal["muted"], font=(FONT, SIZES["body"]))
        name = os.path.basename(st["src"])
        src_name_var.set(name if len(name) <= 40 else name[:37] + "...")
        change_btn.grid()

    def tl_span():
        return max(st["tl_w"] - 2 * PAD, 1)

    def fx(frame):
        return PAD + frame / max(st["total"], 1) * tl_span()

    def fpos(x):
        return round((x - PAD) / tl_span() * st["total"])

    def draw():
        c.delete("all")
        pal = st["pal"]
        mid = TL_H / 2
        for frame, img in st["thumbs"]:
            c.create_image(fx(frame), mid, image=img, anchor="center")
        c.create_rectangle(PAD, mid - 6, st["tl_w"] - PAD, mid + 6, fill=pal["tick"], outline="")
        if st["total"]:
            x0, x1 = fx(st["start"]), fx(st["end"])
            c.create_rectangle(x0, mid - 6, x1, mid + 6, fill=pal["range"], outline="")
            c.create_line(x0, 4, x0, TL_H - 4, fill=pal["handle_start"], width=3)
            c.create_line(x1, 4, x1, TL_H - 4, fill=pal["handle_end"], width=3)
            for x, letter, colour in ((x0, "S", pal["handle_start"]), (x1, "E", pal["handle_end"])):
                c.create_rectangle(x - 7, 2, x + 7, 18, fill=colour, outline="")
                c.create_text(x, 10, text=letter, fill=pal["badge_text"], font=(FONT, SIZES["hint"], "bold"))
            s, e = st["start"], st["end"]
            fps = st["fps"] or 1.0
            range_var.set(f"Will save {e - s} frames ({(e - s) / fps:.2f} s), from frame {display_frame(s)} to frame "
                          f"{e}")
            s_var.set(str(display_frame(s)))
            e_var.set(str(display_frame(e)))
        else:
            range_var.set("")
            s_var.set("")
            e_var.set("")

    def show_slot(which, data, note="Preview not available"):
        s = st["slot"][which]
        cv = s["canvas"]
        cv.delete("all")
        s["img"] = None
        if data is not None:
            try:
                s["img"] = tk.PhotoImage(data=data, format="ppm")
            except tk.TclError:
                s["img"] = None
        pw, ph = st["pw"], st["ph"]
        s["note"] = note
        if s["img"] is not None:
            cv.create_image(pw / 2, ph / 2, image=s["img"])
        else:
            cv.create_text(pw / 2, ph / 2, text=note, fill=st["pal"]["preview_text"], font=(FONT, SIZES["body"]),
                           width=pw - 20, justify="center")

    def slot_caption(which, frame):
        """frame is the internal index; the text shows it counted from 1."""
        fps = st["fps"] or 1.0
        shown = display_frame(frame)
        if which == "end":
            if st["end"] < st["total"]:
                text = f"The end marker is at frame {display_frame(st['end'])}; that frame is not saved"
            else:
                text = "E marker is at the end of the clip; nothing is left out"
            st["slot"]["end"]["var"].set(text)
        else:
            st["slot"]["start"]["var"].set(f"S marker: frame {shown} of {st['total']} ({frame / fps:.2f} s)")

    def fire_slot(which, frame):
        s = st["slot"][which]
        s["after"] = None
        if not st["src"] or not st["total"]:
            return
        s["req"] += 1
        if preview is None:
            show_slot(which, None, "Preview not available")
            return
        threading.Thread(target=run_preview,
                         args=(events, st["token"], which, s["req"], st["src"], frame, st["fps"], st["pw"]),
                         daemon=True).start()

    def schedule_slot(which, frame):
        s = st["slot"][which]
        if s["after"] is not None:
            root.after_cancel(s["after"])
        s["after"] = root.after(120, lambda: fire_slot(which, frame))

    def show_handle_preview(which):
        """Refresh only the preview box that belongs to the handle that moved."""
        if not st["total"]:
            return
        raw = st["end"] if which == "end" else st["start"]
        frame = max(0, min(raw, st["total"] - 1))
        slot_caption(which, frame)
        schedule_slot(which, frame)

    def show_both_previews():
        show_handle_preview("start")
        show_handle_preview("end")

    def reset_previews(note):
        for which in ("start", "end"):
            s = st["slot"][which]
            s["req"] += 1
            if s["after"] is not None:
                root.after_cancel(s["after"])
                s["after"] = None
            s["var"].set("")
            show_slot(which, None, note)

    def on_press(e):
        if not st["total"] or st["busy"]:
            return
        near_start = abs(e.x - fx(st["start"])) <= abs(e.x - fx(st["end"]))
        st["drag"] = "start" if near_start else "end"
        st["focus"] = st["drag"]
        on_drag(e)

    def on_drag(e):
        if not st["drag"]:
            return
        f = max(0, min(st["total"], fpos(e.x)))
        if st["drag"] == "start":
            st["start"] = min(f, st["end"] - 1)
        else:
            st["end"] = max(f, st["start"] + 1)
        st["start"], st["end"] = clamp_handles(st["start"], st["end"], st["total"])
        draw()
        update_name()
        show_handle_preview(st["drag"])

    def on_release(_e):
        if st["drag"]:
            which = st["drag"]
            st["drag"] = None
            show_handle_preview(which)

    def on_track_resize(e):
        st["tl_w"] = e.width
        draw()

    def place_handles(a, b):
        st["start"], st["end"] = clamp_handles(a, b, st["total"])
        draw()
        update_name()

    def on_frame_entry(which):
        """Enter in the S or E box: move that marker to the typed frame (counted from 1), with the mouse's clamp rules."""
        if st["busy"] or not st["total"]:
            return
        total = st["total"]
        if which == "start":
            idx = typed_to_index((s_var).get(), total)
        else:
            idx = typed_to_index(e_var.get(), total + 1)
        if idx is None:
            hi = total if which == "start" else total + 1
            status_var.set(f"Type a whole frame number from 1 to {hi}.")
            draw()
            return
        if which == "start":
            place_handles(idx, st["end"])
        else:
            place_handles(st["start"], idx)
        show_both_previews()

    def on_reset_handles():
        if st["busy"] or not st["total"]:
            return
        place_handles(0, st["total"])
        show_both_previews()

    def step_marker(which, delta):
        """Move the S or E marker by delta frames (the - and + buttons and the arrow keys)."""
        st["focus"] = which
        if st["busy"] or not st["total"]:
            return
        s, e = step_handles(which, st["start"], st["end"], st["total"], delta)
        place_handles(s, e)
        show_handle_preview(which)

    def arrow_key(delta):
        """Left/Right: one frame; Shift+Left/Right: ten. Only when the pointer is over the timeline or the S/E boxes."""
        def handler(_e):
            try:
                w = root.winfo_containing(root.winfo_pointerx(), root.winfo_pointery())
            except (tk.TclError, KeyError):
                return None
            if w not in step_widgets:
                return None
            step_marker(st["focus"], delta)
            return "break"
        return handler

    def set_focus(which):
        st["focus"] = which

    def save_now(*_):
        """Remember the window's choices in %LOCALAPPDATA%\\LIU\\settings.json. A failed write is silent."""
        save_settings({"folder": folder_var.get(), "fps": fps_var.get(), "depth": depth_var.get(),
                       "style": up_choice_var.get(), "upscale_on": up_on_var.get(), "loop": loop_var.get(),
                       "theme": theme_var.get(), "more_open": st["more_open"],
                       "interpolate": interp_var.get(), "lock_camera": lock_var.get(),
                       "style_models": dict(st["style_pick"]), "tutorial_seen": st["tutorial_seen"]})

    def tick_progress():
        """Every 500 ms while a render runs, show smoothgpu's real percentage and time left."""
        if st["ctl"] is None:
            return
        text = progress_percent_text(read_progress(), st["job_since"])
        if text:
            status_var.set(text)
        root.after(500, tick_progress)

    def on_cancel():
        ctl = st["ctl"]
        if ctl is None or ctl["cancelled"]:
            return
        set_enabled(cancel_btn, False)
        status_var.set("Cancelling...")
        threading.Thread(target=cancel_job, args=(ctl,), daemon=True).start()

    def on_close():
        ctl = st["ctl"]
        if ctl is not None and not ctl["cancelled"]:
            question = ("A render is running. Stop it?" if st["kind"] == "render"
                        else "A loop search is running. Stop it?")
            if not messagebox.askyesno("LIU", question, parent=root):
                return
            cancel_job(ctl)
            ctl["done"].wait(15)
        save_now()
        root.destroy()

    def on_open_folder():
        folder = os.path.dirname(st["last_out"]) if st["last_out"] else ""
        if not folder or not os.path.isdir(folder):
            status_var.set("That folder was not found. It may have been moved or deleted.")
            return
        try:
            os.startfile(folder)
        except OSError as e:
            messagebox.showerror("LIU", f"Windows could not open that folder: {e}", parent=root)

    def load_source(path):
        if st["busy"] or not path:
            return
        path = os.path.normpath(path)
        if not os.path.isfile(path):
            messagebox.showerror("LIU", "That file was not found.", parent=root)
            return
        kind = input_kind(path)
        st["token"] += 1
        st.update(src=path, kind=kind, total=0, fps=0.0, start=0, end=0, drag=None, thumbs=[], src_img=None)
        kind_var.set("Type: GIF animation" if kind == "gif" else "Type: video")
        refresh_style_row()
        folder_var.set(os.path.dirname(path))
        range_var.set("")
        reset_previews("Reading the clip...")
        update_name()
        draw()
        draw_drop()
        set_busy(True, "Reading the clip...")
        threading.Thread(target=run_probe, args=(events, st["token"], path, kind), daemon=True).start()

    def on_browse():
        if st["busy"]:
            return
        path = filedialog.askopenfilename(parent=root, filetypes=FILETYPES)
        if path:
            load_source(path)

    def on_drop(event):
        try:
            paths = root.tk.splitlist(event.data)
        except tk.TclError:
            return
        if paths:
            load_source(paths[0])

    def update_save_hint(*_):
        name = name_var.get().strip()
        folder = folder_var.get()
        if name and folder:
            ext = "gif" if out_fmt_var.get().startswith("GIF") else "mp4"
            save_hint_var.set(f"Will save as: {os.path.join(folder, name)}.{ext}")
        else:
            save_hint_var.set("Will save as: (type a name)")

    def update_name():
        if st["name_user"]:
            return
        st["setting_name"] = True
        try:
            rng = (st["start"], st["end"]) if st["total"] else (None, None)
            fps_val = parse_fps(fps_var.get()) if interp_var.get() else None
            name_var.set(default_output_name(st["src"], up_on_var.get(), up_choice_var.get(), *rng, fps=fps_val))
        finally:
            st["setting_name"] = False

    def on_name_write(*_):
        if not st["setting_name"]:
            st["name_user"] = True
        update_save_hint()

    def on_reset_name():
        st["name_user"] = False
        update_name()

    def on_up_change(*_):
        update_name()
        refresh_controls()

    def on_change_folder():
        if st["busy"]:
            return
        kw = {"initialdir": folder_var.get()} if folder_var.get() else {}
        path = filedialog.askdirectory(parent=root, title="Save to", **kw)
        if path:
            folder_var.set(os.path.normpath(path))

    def on_find():
        if st["busy"] or not st["total"]:
            return
        ctl = new_control()
        st["ctl"], st["kind"] = ctl, "find"
        set_busy(True, "Searching for the best loop... 0%")
        find_var.set("Searching for the best loop... 0%")
        threading.Thread(target=run_find, args=(events, st["token"], st["src"], st["fps"], ctl), daemon=True).start()

    def on_render():
        if st["busy"]:
            return
        src = st["src"]
        if not src or not os.path.isfile(src) or not st["total"]:
            messagebox.showerror("No clip", "Pick a video or GIF first.", parent=root)
            return
        if st["end"] - st["start"] < 2:
            messagebox.showerror("Range too short", "The E marker must be at least 2 frames after the S marker.",
                                 parent=root)
            return
        name = name_var.get().strip()
        folder = folder_var.get()
        if not name:
            messagebox.showerror("No name", "Type a name for the output file.", parent=root)
            return
        if not os.path.isdir(folder):
            messagebox.showerror("No folder", "The folder to save to does not exist. Pick another one with Change.",
                                 parent=root)
            return
        kind = st["kind"]
        interp, lock = interp_var.get(), lock_var.get()
        if not (interp or up_on_var.get() or lock):
            messagebox.showinfo("LIU", "Nothing to do: turn on at least one step.", parent=root)
            return
        keys = upscale_keys(kind, up_on_var.get(), up_choice_var.get(), model_pick(up_choice_var.get(), kind))
        prefix = os.path.join(folder, name)
        if interp:
            fps_val = parse_fps(fps_var.get())
            if fps_val is None:
                return messagebox.showerror("Frames per second",
                                            "Type a whole number from 1 to 480 in the frames per second box.",
                                            parent=root)
        else:
            fps_val = max(1, round(st["fps"] or 1))
        fmt = "gif" if out_fmt_var.get().startswith("GIF") else "mp4"
        depth = "8bit" if depth_var.get().startswith("8") else "10bit"
        cfg = dict(res=OUTPUT_HEIGHT, src=src, kind=kind, keys=keys, fps=str(fps_val), loop=loop_var.get(), interp=interp, lock=lock,
                   start=st["start"], end=st["end"], prefix=prefix, fmt=fmt, depth=depth)
        existing = existing_outputs(prefix, fmt)
        if existing:
            if not messagebox.askyesno("LIU", f"A file named {os.path.basename(existing[0])} already exists. "
                                       "Replace it?", parent=root):
                return
        shown = up_choice_var.get() if keys else "none"
        log_line(f"--- {'GIF' if kind == 'gif' else 'Video'} / Upscale: {shown} / "
                 f"{'Looping clip' if cfg['loop'] else 'Plain clip'} / {cfg['fps']} fps / "
                 f"frames {display_frame(cfg['start'])} to {cfg['end']}: {src}")
        ctl = new_control()
        st["ctl"], st["kind"], st["job_since"] = ctl, "render", time.time()
        open_btn.pack_forget()
        set_busy(True, "Starting...")
        threading.Thread(target=run_job, args=(events, st["token"], cfg, ctl), daemon=True).start()
        root.after(500, tick_progress)

    def poll():
        try:
            while True:
                item = events.get_nowait()
                kind = item[0]
                if kind == "env":
                    show_env(item[1])
                    continue
                if kind == "styles":
                    st["style_opts"] = item[1]
                    refresh_style_row()
                    continue
                if kind == "ask":
                    _, _t, message, answer, asked = item
                    answer[0] = messagebox.askyesno("Download upscaler", message, parent=root)
                    asked.set()
                    continue
                if item[1] != st["token"]:
                    continue
                if kind == "clip":
                    st["total"], st["fps"] = item[2], item[3]
                    sw, sh = item[4], item[5]
                    st["pw"], st["ph"] = fit_box(sw, sh, PREV_W, PREV_H)
                    for which in ("start", "end"):
                        st["slot"][which]["canvas"].configure(width=st["pw"], height=st["ph"])
                    tw, th = fit_box(sw, sh, 96, TL_H - 12)
                    st["thumbs"] = []
                    place_handles(0, st["total"])
                    set_busy(False, f"Loaded: {st['total']} frames, {st['total'] / (st['fps'] or 1.0):.2f} s, {sw}x{sh}.")
                    draw_drop()
                    threading.Thread(target=run_thumbs,
                                     args=(events, st["token"], st["src"], st["total"], st["fps"], tw, th),
                                     daemon=True).start()
                    threading.Thread(target=run_source_thumb, args=(events, st["token"], st["src"], SQ),
                                     daemon=True).start()
                    show_both_previews()
                elif kind == "srcthumb":
                    if item[2] is not None:
                        try:
                            st["src_img"] = tk.PhotoImage(data=item[2], format="ppm")
                        except tk.TclError:
                            st["src_img"] = None
                        draw_drop()
                elif kind == "thumbs":
                    st["thumbs"] = []
                    for frame, data in item[2]:
                        try:
                            st["thumbs"].append((frame, tk.PhotoImage(data=data, format="ppm")))
                        except tk.TclError:
                            pass
                    draw()
                elif kind == "preview":
                    _k, _tok, which, req, data = item
                    if req == st["slot"][which]["req"]:
                        show_slot(which, data, "No preview for this frame")
                elif kind == "progress":
                    text = f"Searching for the best loop... {item[2]}%"
                    find_var.set(text)
                    status_var.set(text)
                elif kind == "loop":
                    _, _t, a, b, seam = item
                    place_handles(a, b)
                    loop_var.set(True)
                    show_both_previews()
                    log_line(f"Loop found: frames {display_frame(a)} to {b}. Difference at the join: {seam:.2f} "
                             "(lower is smoother).")
                    set_busy(False, f"Loop found: frames {display_frame(a)} to {b}. \"Make the clip loop\" is ticked. "
                                    "Drag S or E to adjust.")
                elif kind == "log":
                    log_line(item[2])
                elif kind == "status":
                    status_var.set(item[2])
                elif kind == "idle":
                    set_busy(False, item[2])
                elif kind == "error":
                    _, _t, plain, detail = item
                    log_line("ERROR: " + detail)
                    set_busy(False, plain)
                    messagebox.showerror("LIU", plain, parent=root)
                elif kind == "done":
                    st["last_out"] = item[2]
                    set_busy(False, f"Finished: {item[2]}")
                    open_btn.pack(side="left", padx=(10, 0), before=status_lbl)
                elif kind == "kept":
                    st["last_out"] = item[2]
                    log_line("ERROR: The GIF could not be made. " + item[3])
                    set_busy(False, f"The GIF could not be made. The MP4 was kept as {item[2]}")
                    open_btn.pack(side="left", padx=(10, 0), before=status_lbl)
        except queue.Empty:
            pass
        finally:
            root.after(100, poll)

    def style_key(name):
        return name.lower()

    def current_kind():
        return st["kind"] if st["kind"] in ("video", "gif") else None

    def style_tip(name):
        if st["style_opts"] is None:
            return "Checking the upscaler files..."
        return hover_text(st["style_opts"].get(style_key(name), []))

    def attach_tip(widget, text_fn):
        """A plain tk tooltip: it appears after about 500 ms of hovering and hides when the pointer leaves."""
        state = {"after": None, "win": None}

        def hide(_e=None):
            if state["after"] is not None:
                root.after_cancel(state["after"])
                state["after"] = None
            if state["win"] is not None:
                state["win"].destroy()
                state["win"] = None

        def show():
            state["after"] = None
            pal = st["pal"]
            win = tk.Toplevel(root)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{widget.winfo_rootx() + 12}+{widget.winfo_rooty() + widget.winfo_height() + 6}")
            tk.Label(win, text=text_fn(), justify="left", bg=pal["card"], fg=pal["ink"], relief="solid", bd=1,
                     padx=8, pady=6, wraplength=460, font=(FONT, SIZES["hint"])).pack()
            state["win"] = win

        def enter(_e):
            hide()
            state["after"] = root.after(500, show)

        widget.bind("<Enter>", enter, add="+")
        widget.bind("<Leave>", hide, add="+")
        widget.bind("<ButtonPress>", hide, add="+")

    def refresh_styles():
        """Re-list the upscaler files. Loading a model file takes a moment, so the check runs in a worker thread."""
        def work():
            opts = {"anime": [], "real": []}
            if models is not None:
                try:
                    opts = {"anime": models.list_options("anime"), "real": models.list_options("real")}
                except Exception as e:
                    events.put(("log", st["token"], f"Could not check the upscaler files: {e}"))
            events.put(("styles", opts))
        threading.Thread(target=work, daemon=True).start()

    def refresh_style_row():
        """Each style shows its one usable model as the radio label, or a dropdown when several are usable."""
        ui = st["style_ui"]
        if not ui:
            return
        kind = current_kind()
        for name in ("Anime", "Real"):
            key, w = style_key(name), ui[name]
            if st["style_opts"] is None:
                w["cb"].pack_forget()
                w["rb"].configure(text=f"{name} (checking files...)")
                w["rb"].pack(side="left")
                continue
            state = style_row_state(st["style_opts"].get(key, []), name, kind, st["style_pick"].get(key))
            if state["picked"]:
                st["style_pick"][key] = state["picked"]
            if state["mode"] == "dropdown":
                w["rb"].pack_forget()
                w["cb"].configure(values=state["labels"])
                w["var"].set(state["labels"][state["keys"].index(state["picked"])])
                w["cb"].pack(side="left")
            else:
                w["cb"].pack_forget()
                w["rb"].configure(text=state["text"] if state["mode"] == "single" else f"{name} (no usable model)")
                w["rb"].pack(side="left")

    def on_style_pick(name):
        """The user chose a model in a style's dropdown: remember it and make that style the one in use."""
        key = style_key(name)
        state = style_row_state(st["style_opts"].get(key, []), name, current_kind(), None)
        label = st["style_ui"][name]["var"].get()
        if label in state["labels"]:
            st["style_pick"][key] = state["keys"][state["labels"].index(label)]
        up_choice_var.set(name)
        save_now()

    def model_pick(style_name, kind):
        """The model key chosen for a style, or None (the default for that kind)."""
        if st["style_opts"] is None:
            return None
        key = style_key(style_name)
        return style_row_state(st["style_opts"].get(key, []), style_name, kind,
                               st["style_pick"].get(key))["picked"]

    def show_env(problems):
        """Startup check result: the first problem on the status line, every problem in Details."""
        for p in problems:
            log_line("Setup: " + p)
        if problems:
            more = f" ({len(problems) - 1} more in Details)" if len(problems) > 1 else ""
            status_var.set(problems[0] + more)

    def start_env_check():
        """Runs the startup check in a worker thread, so the window never waits for the render Python."""
        threading.Thread(target=lambda: events.put(("env", environment_problems())), daemon=True).start()

    def tutorial_target(key):
        """The widget to highlight. The Style step falls back to the upscale tick when the style row is hidden."""
        targets = st["tut_targets"]
        widget = targets.get(key)
        if key == "style" and (widget is None or not widget.winfo_ismapped()):
            widget = targets.get("style_up")
        return widget

    def target_box(widget):
        """The widget's rectangle in the window's own coordinates, or None when it is not shown."""
        if widget is None or not widget.winfo_ismapped():
            return None
        x0 = widget.winfo_rootx() - root.winfo_rootx()
        y0 = widget.winfo_rooty() - root.winfo_rooty()
        return (x0, y0, x0 + widget.winfo_width(), y0 + widget.winfo_height())

    def draw_tutorial(widget):
        """Draws only the outline, as four small frames placed on the window. There is
        no full-window layer, so the target itself is never covered. With no shown target, only the card is placed."""
        tut = st["tutorial"]
        pal = st["pal"]
        for item in tut["items"]:
            item.destroy()
        tut["items"] = []
        W, H = max(root.winfo_width(), 1), max(root.winfo_height(), 1)
        target = target_box(widget)
        for _kind, (x0, y0, x1, y1) in overlay_items(target):
            colour = pal["handle_start"]
            piece = tk.Frame(root, bg=colour, highlightthickness=0, bd=0)
            piece.place(x=x0, y=y0, width=x1 - x0, height=y1 - y0)
            tut["items"].append(piece)
        card = tut["card"]
        card.update_idletasks()
        cx, cy = place_card(W, H, card.winfo_reqwidth(), card.winfo_reqheight(), target)
        card.place(x=cx, y=cy)
        card.lift()

    def reveal(widget):
        """Scrolls the page (only when needed) so the widget sits in the middle of the visible part."""
        if widget is None or not widget.winfo_ismapped():
            return
        region = scroll_area.bbox("all")
        if not region:
            return
        total = max(1, region[3] - region[1])
        view_h = max(1, scroll_area.winfo_height())
        h = widget.winfo_height()
        rel = widget.winfo_rooty() - scroll_area.winfo_rooty()
        if rel >= 0 and rel + h <= view_h:
            return
        content_y = scroll_area.canvasy(0) + rel
        want = content_y - (view_h - h) / 2
        scroll_area.yview_moveto(min(1.0, max(0.0, want / total)))
        root.update_idletasks()

    def tutorial_goto(i):
        tut = st["tutorial"]
        if tut is None:
            return
        title, text, key, counter, is_last = tutorial_step(i)
        tut["i"] = min(max(int(i), 0), len(TUTORIAL_STEPS) - 1)
        tut["title"].configure(text=title)
        tut["text"].configure(text=text)
        tut["counter"].configure(text=counter)
        if is_last:
            tut["next"].configure(text="Done", command=tutorial_end)
        else:
            tut["next"].configure(text="Next", command=lambda: tutorial_goto(tut["i"] + 1))
        tut["back"].state(["disabled"] if tut["i"] == 0 else ["!disabled"])
        root.update_idletasks()
        reveal(tutorial_target(key))
        draw_tutorial(tutorial_target(key))

    def start_tutorial():
        """Opens the overlay (or brings it to the front). It shows the settings block for its steps and puts the
        view back when it ends; no setting is changed."""
        if st["tutorial"] is not None:
            tutorial_goto(st["tutorial"]["i"])
            return
        prev_more = st["more_open"]
        if not prev_more:
            st["more_open"] = True
            apply_more(save=False)
        card = ttk.Frame(root, style="ZoneBox.TFrame", padding=16)
        title_lbl = ttk.Label(card, style="Zone.Section.TLabel")
        text_lbl = ttk.Label(card, style="Zone.TLabel", wraplength=360, justify="left")
        counter_lbl = ttk.Label(card, style="Zone.Hint.TLabel")
        title_lbl.grid(row=0, column=0, sticky="w", pady=(0, 6))
        text_lbl.grid(row=1, column=0, sticky="w", pady=(0, 10))
        counter_lbl.grid(row=2, column=0, sticky="w")
        buttons = ttk.Frame(card, style="Zone.TFrame")
        buttons.grid(row=3, column=0, sticky="e", pady=(12, 0))
        back_btn = ttk.Button(buttons, text="Back", command=lambda: tutorial_goto(st["tutorial"]["i"] - 1))
        next_btn = ttk.Button(buttons, text="Next")
        skip_btn = ttk.Button(buttons, text="Skip", command=tutorial_end)
        back_btn.pack(side="left", padx=(0, 8))
        next_btn.pack(side="left", padx=(0, 8))
        skip_btn.pack(side="left")
        st["tutorial"] = {"i": 0, "items": [], "card": card, "title": title_lbl, "text": text_lbl,
                          "counter": counter_lbl, "back": back_btn, "next": next_btn, "prev_more": prev_more}
        tutorial_goto(0)

    def tutorial_end():
        """Closes the overlay, puts the settings view back as it was, and records that the tutorial was seen."""
        tut = st["tutorial"]
        if tut is None:
            return
        st["tutorial"] = None
        for item in tut["items"]:
            item.destroy()
        tut["card"].destroy()
        if not tut["prev_more"]:
            st["more_open"] = False
            apply_more(save=False)
        st["tutorial_seen"] = True
        save_now()

    def welcome_close(go):
        """Ends the welcome card. Skip and Go both record that the tutorial was seen; Go then starts it."""
        card = st["welcome"]
        if card is None:
            return
        st["welcome"] = None
        card.destroy()
        st["tutorial_seen"] = True
        save_now()
        if go:
            start_tutorial()

    def ask_first_run():
        """The first launch only: an in-app 'Welcome to LIU' card with Skip (quiet) and Go (accent)."""
        if st["welcome"] is not None or not should_offer_tutorial({"tutorial_seen": st["tutorial_seen"]}):
            return
        pal = st["pal"]
        card = ttk.Frame(root, style="ZoneBox.TFrame", padding=16)
        ttk.Label(card, text="Welcome to LIU", style="Zone.Title.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        ttk.Label(card, text="Would you like a quick tour of the app?", style="Zone.TLabel").grid(
            row=1, column=0, sticky="w")
        ttk.Label(card, text="It takes about a minute and shows each part of the window.",
                  style="Zone.Hint.TLabel").grid(row=2, column=0, sticky="w", pady=(2, 14))
        row = ttk.Frame(card, style="Zone.TFrame")
        row.grid(row=3, column=0, sticky="e")
        ttk.Button(row, text="Skip", command=lambda: welcome_close(False)).pack(side="left", padx=(0, 10))
        tk.Button(row, text="Go", command=lambda: welcome_close(True), font=(FONT, SIZES["body"], "bold"),
                  fg=pal["accent_text"], bg=pal["accent"], activeforeground=pal["accent_text"],
                  activebackground=pal["accent_hover"], relief="flat", padx=18, pady=4,
                  cursor="hand2").pack(side="left")
        card.place(relx=0.5, rely=0.5, anchor="center")
        card.lift()
        st["welcome"] = card

    outer = ttk.Frame(root)
    outer.grid(row=0, column=0, sticky="nsew")
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    outer.columnconfigure(0, weight=1)
    outer.rowconfigure(0, weight=1)
    scroll_area = tk.Canvas(outer, highlightthickness=0, bg=ttk.Style(root).lookup("TFrame", "background"))
    page_bar = ttk.Scrollbar(outer, orient="vertical", command=scroll_area.yview)
    scroll_area.configure(yscrollcommand=page_bar.set)
    scroll_area.grid(row=0, column=0, sticky="nsew")
    page_bar.grid(row=0, column=1, sticky="ns")
    main = ttk.Frame(scroll_area, padding=16)
    main_win = scroll_area.create_window((0, 0), window=main, anchor="nw")
    main.bind("<Configure>", lambda e: scroll_area.configure(scrollregion=scroll_area.bbox("all")))
    scroll_area.bind("<Configure>", lambda e: scroll_area.itemconfigure(main_win, width=e.width))
    root.bind_all("<MouseWheel>", lambda e: scroll_area.yview_scroll(int(-e.delta / 120), "units"))
    main.columnconfigure(0, weight=1)

    header = ttk.Frame(main)
    header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
    header.columnconfigure(0, weight=1)
    title_box = ttk.Frame(header)
    title_box.grid(row=0, column=0, sticky="w")
    ttk.Label(title_box, text="LIU", style="Title.TLabel").pack(anchor="w")
    ttk.Label(title_box, text="Loop · Interpolate · Upscale", style="Hint.TLabel").pack(anchor="w")
    theme_btn = ttk.Menubutton(header, text="Theme")
    ttk.Button(header, text="Tutorial", command=start_tutorial).grid(row=0, column=1, sticky="e", padx=(0, 10))
    theme_btn.grid(row=0, column=2, sticky="e")
    theme_menu = tk.Menu(theme_btn, tearoff=False)
    for choice in THEME_CHOICES:
        theme_menu.add_radiobutton(label=choice, value=choice, variable=theme_var, command=lambda: apply_theme())
    theme_btn.configure(menu=theme_menu)

    zone_bars = []

    def make_zone(row, gap):
        z = ttk.Frame(main, style="ZoneBox.TFrame", padding=16)
        z.grid(row=row, column=0, sticky="ew", pady=(gap, 0))
        z.columnconfigure(0, weight=1)
        return z

    def zone_header(zone, text):
        """Same header for every zone: a short bar, then the bold 11 pt number and name, in a fixed-height row."""
        hdr = ttk.Frame(zone, style="Zone.TFrame")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        hdr.columnconfigure(1, weight=1)
        hdr.rowconfigure(0, minsize=24)
        bar = tk.Frame(hdr, width=4, height=18, bg=st["pal"]["muted"])
        bar.grid(row=0, column=0, sticky="ns", pady=3, padx=(0, 10))
        zone_bars.append(bar)
        ttk.Label(hdr, text=text, style="Zone.Section.TLabel").grid(row=0, column=1, sticky="w")
        return hdr

    zone1 = make_zone(1, 0)
    zone_header(zone1, "1  Input")
    clip_col = ttk.Frame(zone1, style="Zone.TFrame")
    clip_col.grid(row=1, column=0, sticky="w")
    drop = tk.Canvas(clip_col, width=SQ, height=SQ, bg=st["pal"]["card"], highlightthickness=0, cursor="hand2",
                     takefocus=1)
    drop.grid(row=0, column=0)
    drop.bind("<Button-1>", lambda _e: on_browse())
    drop.bind("<space>", lambda _e: on_browse())
    if dnd:
        drop.drop_target_register(DND_FILES)
        drop.dnd_bind("<<Drop>>", on_drop)
    ttk.Label(clip_col, textvariable=src_name_var, style="Zone.TLabel", wraplength=SQ).grid(
        row=1, column=0, sticky="w", pady=(8, 0))
    change_btn = ttk.Button(clip_col, text="Change file", command=on_browse)
    change_btn.grid(row=2, column=0, sticky="w", pady=(8, 0))
    change_btn.grid_remove()
    ttk.Label(clip_col, textvariable=kind_var, style="Zone.TLabel").grid(row=3, column=0, sticky="w", pady=(4, 0))
    if not dnd:
        ttk.Label(clip_col, text="Drag and drop is off. Install tkinterdnd2 to enable it. Clicking still works.",
                  style="Zone.Hint.TLabel", wraplength=SQ).grid(row=4, column=0, sticky="w", pady=(4, 0))

    zone2 = make_zone(2, 24)
    zone_header(zone2, "2  Edit")
    edit = ttk.Frame(zone2, style="Zone.TFrame")
    edit.grid(row=1, column=0, sticky="ew")
    edit.columnconfigure(0, weight=1)
    pair = ttk.Frame(edit, style="Zone.TFrame")
    pair.grid(row=0, column=0, sticky="w")
    st["slot"] = {}
    for col, (which, title) in enumerate((("start", "S: Beginning"), ("end", "E: End"))):
        box = ttk.Frame(pair, style="Zone.TFrame")
        box.grid(row=0, column=col, sticky="n", padx=(0 if col == 0 else 16, 0))
        cap_var = tk.StringVar(value="")
        ttk.Label(box, text=title, style="Zone.TLabel").pack(anchor="w")
        canvas = tk.Canvas(box, width=PREV_W, height=PREV_H, bg=st["pal"]["preview"], highlightthickness=0)
        canvas.pack(anchor="w", pady=(4, 4))
        ttk.Label(box, textvariable=cap_var, style="Zone.Hint.TLabel", wraplength=PREV_W).pack(anchor="w")
        st["slot"][which] = {"canvas": canvas, "var": cap_var, "req": 0, "after": None, "img": None}
    prev = st["slot"]["start"]["canvas"]
    cap = ttk.Frame(edit, style="Zone.TFrame")
    cap.grid(row=1, column=0, sticky="ew", pady=(8, 2))
    ttk.Button(cap, text="?", width=2, command=lambda: show_help("timeline")).pack(side="right")
    c = tk.Canvas(edit, width=600, height=TL_H, bg=st["pal"]["track_bg"], highlightthickness=0, takefocus=1)
    c.grid(row=2, column=0, sticky="ew")
    c.bind("<ButtonPress-1>", on_press)
    c.bind("<B1-Motion>", on_drag)
    c.bind("<ButtonRelease-1>", on_release)
    c.bind("<Configure>", on_track_resize)
    ttk.Label(edit, textvariable=range_var, style="Zone.TLabel").grid(row=3, column=0, sticky="w", pady=(6, 0))
    frames_row = ttk.Frame(edit, style="Zone.TFrame")
    frames_row.grid(row=4, column=0, sticky="w", pady=(8, 0))
    ttk.Label(frames_row, text="S frame", style="Zone.TLabel").pack(side="left")
    s_minus = ttk.Button(frames_row, text="-", width=2, command=lambda: step_marker("start", -1))
    s_minus.pack(side="left", padx=(8, 0))
    s_entry = ttk.Entry(frames_row, textvariable=s_var, width=8)
    s_entry.pack(side="left", padx=(4, 0))
    s_plus = ttk.Button(frames_row, text="+", width=2, command=lambda: step_marker("start", 1))
    s_plus.pack(side="left", padx=(4, 20))
    s_entry.bind("<Return>", lambda _e: on_frame_entry("start"))
    s_entry.bind("<FocusIn>", lambda _e: set_focus("start"))
    ttk.Label(frames_row, text="E frame", style="Zone.TLabel").pack(side="left")
    e_minus = ttk.Button(frames_row, text="-", width=2, command=lambda: step_marker("end", -1))
    e_minus.pack(side="left", padx=(8, 0))
    e_entry = ttk.Entry(frames_row, textvariable=e_var, width=8)
    e_entry.pack(side="left", padx=(4, 0))
    e_plus = ttk.Button(frames_row, text="+", width=2, command=lambda: step_marker("end", 1))
    e_plus.pack(side="left", padx=(4, 20))
    e_entry.bind("<Return>", lambda _e: on_frame_entry("end"))
    e_entry.bind("<FocusIn>", lambda _e: set_focus("end"))
    reset_handles_btn = ttk.Button(frames_row, text="Reset S and E", command=on_reset_handles)
    reset_handles_btn.pack(side="left")
    step_widgets = (c, s_entry, e_entry, s_minus, s_plus, e_minus, e_plus)
    root.bind_all("<Left>", arrow_key(-1))
    root.bind_all("<Right>", arrow_key(1))
    root.bind_all("<Shift-Left>", arrow_key(-10))
    root.bind_all("<Shift-Right>", arrow_key(10))
    ttk.Label(edit, text="Type a frame number, then press Enter", style="Zone.Hint.TLabel").grid(
        row=5, column=0, sticky="w", pady=(4, 0))

    loop_row = ttk.Frame(edit, style="Zone.TFrame")
    loop_row.grid(row=6, column=0, sticky="w", pady=(16, 0))
    find_btn = ttk.Button(loop_row, textvariable=find_var, command=on_find, width=30)
    find_btn.pack(side="left")
    ttk.Button(loop_row, text="?", width=2, command=lambda: show_help("loop_find")).pack(side="left", padx=6)
    loop_chk = ttk.Checkbutton(loop_row, text="Make the clip loop (the end joins the start)", variable=loop_var,
                               style="Zone.TCheckbutton")
    loop_chk.pack(side="left", padx=(18, 0))
    ttk.Button(loop_row, text="?", width=2, command=lambda: show_help("loop_blend")).pack(side="left", padx=6)

    def toggle_more():
        st["more_open"] = not st["more_open"]
        apply_more()

    def apply_more(save=True):
        if st["more_open"]:
            more_body.grid()
            more_btn.configure(text="Settings ▾")
        else:
            more_body.grid_remove()
            more_btn.configure(text="Settings ▸")
        if save:
            save_now()
            fit_window()

    more_btn = ttk.Button(edit, text="Settings ▸", command=toggle_more)
    more_btn.grid(row=7, column=0, sticky="w", pady=(14, 0))
    more_body = ttk.Frame(edit, style="More.TFrame", padding=(12, 12, 12, 0))
    more_body.grid(row=8, column=0, sticky="ew", pady=(8, 0))
    more_body.columnconfigure(1, weight=1)

    LABEL_W = 15
    ttk.Label(more_body, text="Style (Upscale)", style="More.Section.TLabel").grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
    up_row = ttk.Frame(more_body, style="More.TFrame")
    up_row.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
    up_chk = ttk.Checkbutton(up_row, text="Upscale", variable=up_on_var, style="More.TCheckbutton")
    up_chk.pack(side="left")
    ttk.Button(up_row, text="?", width=2, command=lambda: show_help("upscale")).pack(side="left", padx=6)

    style_row = ttk.Frame(more_body, style="More.TFrame")
    style_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 16))
    ttk.Label(style_row, text="Style", width=LABEL_W, anchor="w", style="More.TLabel").pack(side="left", padx=(0, 12))
    model_row = ttk.Frame(style_row, style="More.TFrame")
    model_row.pack(side="left")
    for text in ("Anime", "Real"):
        holder = ttk.Frame(model_row, style="More.TFrame")
        holder.pack(side="left", padx=(0, 16))
        rb = ttk.Radiobutton(holder, text=text, value=text, variable=up_choice_var, style="More.TRadiobutton")
        rb.pack(side="left")
        cvar = tk.StringVar(value="")
        cb = ttk.Combobox(holder, textvariable=cvar, state="readonly", width=34)
        cb.bind("<<ComboboxSelected>>", lambda _e, n=text: on_style_pick(n))
        st["style_ui"][text] = {"rb": rb, "cb": cb, "var": cvar}
        up_rb.append(rb)
        attach_tip(rb, lambda n=text: style_tip(n))
        attach_tip(cb, lambda n=text: style_tip(n))
    ttk.Button(model_row, text="Refresh", command=refresh_styles).pack(side="left", padx=(0, 6))
    ttk.Button(model_row, text="?", width=2, command=lambda: show_help("model")).pack(side="left")

    def apply_upscale_view(refit=True):
        if up_on_var.get():
            style_row.grid()
        else:
            style_row.grid_remove()
        if refit:
            fit_window()

    ttk.Label(more_body, text="Motion (Interpolation)", style="More.Section.TLabel").grid(
        row=3, column=0, columnspan=2, sticky="w", pady=(0, 8))
    interp_row = ttk.Frame(more_body, style="More.TFrame")
    interp_row.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 8))
    ttk.Checkbutton(interp_row, text="Interpolate frames", variable=interp_var,
                    style="More.TCheckbutton").pack(side="left")
    ttk.Button(interp_row, text="?", width=2, command=lambda: show_help("interp")).pack(side="left", padx=6)

    ttk.Label(more_body, text="Smoothness", width=LABEL_W, anchor="w", style="More.TLabel").grid(
        row=5, column=0, sticky="nw", padx=(0, 12), pady=(0, 4))
    fps_row = ttk.Frame(more_body, style="More.TFrame")
    fps_row.grid(row=5, column=1, sticky="w", pady=(0, 4))
    fps_spin = ttk.Spinbox(fps_row, from_=1, to=480, increment=1, textvariable=fps_var, width=6)
    fps_spin.pack(side="left")
    fps_widgets.append(fps_spin)
    ttk.Label(fps_row, text="frames per second", style="More.TLabel").pack(side="left", padx=(6, 0))
    ttk.Button(fps_row, text="?", width=2, command=lambda: show_help("fps")).pack(side="left", padx=6)
    if DETECTED_HZ:
        ttk.Button(fps_row, text=f"Use my monitor ({DETECTED_HZ} Hz)",
                   command=lambda: fps_var.set(str(DETECTED_HZ))).pack(side="left", padx=(6, 0))
        fps_widgets.append(fps_row.winfo_children()[-1])
    ttk.Label(more_body, textvariable=fps_hint_var, style="More.Hint.TLabel", wraplength=420, justify="left").grid(
        row=6, column=1, sticky="w", pady=(0, 10))

    def apply_interp_view(*_):
        """Smoothness is greyed out, with a note, while interpolation is off (the output keeps the source's rate)."""
        on = interp_var.get()
        for child in fps_row.winfo_children():
            try:
                set_enabled(child, on and not st["busy"])
            except tk.TclError:
                pass
        fps_hint_var.set(fps_hint(fps_var.get(), DETECTED_HZ) if on else "Not used when interpolation is off.")

    ttk.Label(more_body, text="Camera (zoom, pan and shake)", style="More.Section.TLabel").grid(
        row=7, column=0, columnspan=2, sticky="w", pady=(16, 8))
    lock_row = ttk.Frame(more_body, style="More.TFrame")
    lock_row.grid(row=8, column=0, columnspan=2, sticky="w", pady=(0, 10))
    ttk.Checkbutton(lock_row, text="Lock camera (zoom, pan and shake)", variable=lock_var,
                    style="More.TCheckbutton").pack(side="left")
    ttk.Button(lock_row, text="?", width=2, command=lambda: show_help("lock")).pack(side="left", padx=6)

    close_line = tk.Frame(more_body, height=1, bg=st["pal"]["muted"])
    close_line.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(4, 0))
    hide_btn = ttk.Button(more_body, text="Hide settings ▴", command=toggle_more)
    hide_btn.grid(row=10, column=0, columnspan=2, sticky="w", pady=(8, 12))
    fps_var.trace_add("write", lambda *_: apply_interp_view())
    interp_var.trace_add("write", apply_interp_view)
    apply_interp_view()

    zone3 = make_zone(3, 24)
    zone_header(zone3, "3  Output")
    out_sec = ttk.Frame(zone3, style="Zone.TFrame")
    out_sec.grid(row=1, column=0, sticky="ew")
    out_sec.columnconfigure(1, weight=1)
    ttk.Label(out_sec, text="Output name", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
        row=0, column=0, sticky="w", padx=(0, 12), pady=4)
    name_entry = ttk.Entry(out_sec, textvariable=name_var)
    name_entry.grid(row=0, column=1, sticky="ew", pady=4)
    reset_btn = ttk.Button(out_sec, text="Reset name", command=on_reset_name)
    reset_btn.grid(row=0, column=2, padx=(8, 0), pady=4)
    ttk.Label(out_sec, text="Save to", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
        row=1, column=0, sticky="w", padx=(0, 12), pady=4)
    ttk.Entry(out_sec, textvariable=folder_var, state="readonly").grid(row=1, column=1, sticky="ew", pady=4)
    folder_btn = ttk.Button(out_sec, text="Change...", command=on_change_folder)
    folder_btn.grid(row=1, column=2, padx=(8, 0), pady=4)
    ttk.Label(out_sec, text="File type", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
        row=2, column=0, sticky="w", padx=(0, 12), pady=4)
    fmt_row = ttk.Frame(out_sec, style="Zone.TFrame")
    fmt_row.grid(row=2, column=1, columnspan=2, sticky="w", pady=4)
    fmt_rbs = []
    for text in ("MP4 video", "GIF animation"):
        rb = ttk.Radiobutton(fmt_row, text=text, value=text, variable=out_fmt_var, style="Zone.TRadiobutton")
        rb.pack(side="left", padx=(0, 16))
        fps_widgets.append(rb)
    ttk.Label(out_sec, text="Colour quality", width=LABEL_W, anchor="w", style="Zone.TLabel").grid(
        row=3, column=0, sticky="w", padx=(0, 12), pady=4)
    depth_row = ttk.Frame(out_sec, style="Zone.TFrame")
    depth_row.grid(row=3, column=1, columnspan=2, sticky="w", pady=4)
    for text in ("10-bit", "8-bit"):
        rb = ttk.Radiobutton(depth_row, text=text, value=text, variable=depth_var, style="Zone.TRadiobutton")
        rb.pack(side="left", padx=(0, 14))
        fps_widgets.append(rb)
    ttk.Button(depth_row, text="?", width=2, command=lambda: show_help("depth")).pack(side="left")
    ttk.Label(out_sec, textvariable=res_var, style="Zone.Hint.TLabel", wraplength=460, justify="left").grid(
        row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
    ttk.Label(out_sec, textvariable=save_hint_var, style="Zone.Hint.TLabel").grid(
        row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

    bar = ttk.Frame(zone3, style="Zone.TFrame")
    bar.grid(row=2, column=0, sticky="ew", pady=(16, 0))
    bar.columnconfigure(1, weight=1)
    pal0 = st["pal"]
    render_btn = tk.Button(bar, text="Render", command=on_render, font=(FONT, SIZES["render"], "bold"),
                           fg=pal0["accent_text"], bg=pal0["dis_bg"], activeforeground=pal0["accent_text"],
                           activebackground=pal0["accent_hover"], disabledforeground=pal0["dis_fg"],
                           relief="flat", padx=36, pady=10, cursor="hand2", state="disabled")
    render_btn.pack(side="right")
    cancel_btn = ttk.Button(bar, text="Cancel", command=on_cancel)
    cancel_btn.pack(side="right", padx=(0, 12))
    open_btn = ttk.Button(bar, text="Open folder", command=on_open_folder)
    status_lbl = ttk.Label(bar, textvariable=status_var, style="Zone.Status.TLabel")
    status_lbl.pack(side="left", padx=(0, 16))

    det = ttk.Frame(main)
    det.grid(row=4, column=0, sticky="nsew", pady=(24, 0))
    det.columnconfigure(0, weight=1)
    det.rowconfigure(1, weight=1)
    ttk.Label(det, text="Details", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
    log = tk.Text(det, height=6, wrap="word", state="disabled", font=("Consolas", SIZES["mono"]), relief="flat",
                  bg=pal0["log"], fg=pal0["ink"], insertbackground=pal0["ink"])
    scroll = ttk.Scrollbar(det, command=log.yview)
    log.configure(yscrollcommand=scroll.set)
    log.grid(row=1, column=0, sticky="nsew")
    scroll.grid(row=1, column=1, sticky="ns")

    name_var.trace_add("write", on_name_write)
    folder_var.trace_add("write", update_save_hint)
    up_on_var.trace_add("write", on_up_change)
    up_choice_var.trace_add("write", on_up_change)
    up_on_var.trace_add("write", lambda *_: apply_upscale_view())
    out_fmt_var.trace_add("write", update_save_hint)
    fps_var.trace_add("write", lambda *_: update_name())
    for var in (folder_var, fps_var, depth_var, up_choice_var, up_on_var, loop_var, theme_var, interp_var, lock_var):
        var.trace_add("write", save_now)
    update_name()
    update_save_hint()
    reset_previews("Preview appears when you move the S or E marker")
    draw_drop()
    draw()
    apply_more(save=False)
    apply_upscale_view(refit=False)

    def apply_theme(*_):
        """Recolour the whole window for the theme chosen in the Theme menu: ttk styles first, then the plain tk
        widgets and canvases, which are redrawn in the new colours."""
        pal = THEMES[resolve_theme(theme_var.get())]
        st["pal"] = pal
        setup_style(root, pal)
        scroll_area.configure(bg=pal["page"])
        drop.configure(bg=pal["card"])
        c.configure(bg=pal["track_bg"])
        for bar_ in zone_bars:
            bar_.configure(bg=pal["muted"])
        close_line.configure(bg=pal["muted"])
        log.configure(bg=pal["log"], fg=pal["ink"], insertbackground=pal["ink"])
        theme_menu.configure(bg=pal["card"], fg=pal["ink"], activebackground=pal["zone_more"],
                             activeforeground=pal["ink"])
        render_btn.configure(fg=pal["accent_text"], activebackground=pal["accent_hover"],
                             activeforeground=pal["accent_text"], disabledforeground=pal["dis_fg"],
                             highlightbackground=pal["zone"], highlightcolor=pal["accent"], highlightthickness=2)
        for which in ("start", "end"):
            s = st["slot"][which]
            s["canvas"].configure(bg=pal["preview"])
            if s["img"] is None:
                show_slot(which, None, s.get("note", ""))
        refresh_controls()
        draw_drop()
        draw()

    def on_focus_in(e):
        if e.widget is root and theme_var.get() == THEME_CHOICES[0]:
            apply_theme()

    root.bind("<FocusIn>", on_focus_in, add="+")
    apply_theme()

    def on_return(_e):
        try:
            focus = root.focus_get()
        except KeyError:
            focus = None
        if focus in (s_entry, e_entry, log):
            return None
        if focus is drop:
            on_browse()
            return "break"
        if render_btn.cget("state") == "normal":
            on_render()
            return "break"
        return None

    def on_escape(_e):
        if st["welcome"] is not None:
            welcome_close(False)
            return "break"
        if st["tutorial"] is not None:
            tutorial_end()
            return "break"
        ctl = st["ctl"]
        if ctl is not None and not ctl["cancelled"] and st["kind"] == "render":
            if messagebox.askyesno("LIU", "Stop the render?", parent=root):
                on_cancel()
            return "break"
        return None

    def on_open_shortcut(_e):
        on_browse()
        return "break"

    st["tut_targets"] = {
        "input": drop, "timeline": c, "find": find_btn, "style": style_row, "style_up": up_row,
        "motion": interp_row, "camera": lock_row, "output": out_sec, "render": render_btn, "theme": theme_btn,
    }
    root.after(900, ask_first_run)
    root.bind_all("<Return>", on_return)
    root.bind_all("<Escape>", on_escape)
    root.bind_all("<Control-o>", on_open_shortcut)

    def fit_window():
        """Open the window as large as the screen allows (the content scrolls if it is still taller)."""
        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        want_w = main.winfo_reqwidth() + 40
        want_h = main.winfo_reqheight()
        w = max(760, min(want_w, sw - 60))
        h = max(520, min(want_h, sh - 120))
        x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2 - 20)
        root.geometry(f"{w}x{h}+{x}+{y}")

    root.after(50, fit_window)
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(300, start_env_check)
    root.after(400, refresh_styles)
    set_busy(False)
    poll()

    return {
        "root": root, "st": st, "events": events,
        "vars": {"name": name_var, "folder": folder_var, "fps": fps_var, "loop": loop_var, "up_on": up_on_var,
                 "up_choice": up_choice_var, "status": status_var},
        "widgets": {"drop": drop, "prev": prev, "track": c, "log": log, "render": render_btn, "find": find_btn},
        "load_source": load_source, "render": on_render, "find": on_find,
    }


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
