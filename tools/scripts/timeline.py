"""The timeline: S and E markers, their previews, dragging, typed frames and steps."""
import threading
import tkinter as tk

from helpers import clamp_handles, display_frame, step_handles, typed_to_index
from theme import FONT, SIZES
from workers import run_preview

try:
    import preview
except ImportError:
    preview = None

TL_H, PAD = 64, 14


class TimelineMixin:
    def tl_span(self):
        return max(self.st["tl_w"] - 2 * PAD, 1)

    def fx(self, frame):
        return PAD + frame / max(self.st["total"], 1) * self.tl_span()

    def fpos(self, x):
        return round((x - PAD) / self.tl_span() * self.st["total"])

    def draw(self):
        self.c.delete("all")
        pal = self.st["pal"]
        mid = TL_H / 2
        for frame, img in self.st["thumbs"]:
            self.c.create_image(self.fx(frame), mid, image=img, anchor="center")
        self.c.create_rectangle(PAD, mid - 6, self.st["tl_w"] - PAD, mid + 6, fill=pal["tick"], outline="")
        if self.st["total"]:
            x0, x1 = self.fx(self.st["start"]), self.fx(self.st["end"])
            self.c.create_rectangle(x0, mid - 6, x1, mid + 6, fill=pal["range"], outline="")
            self.c.create_line(x0, 4, x0, TL_H - 4, fill=pal["handle_start"], width=3)
            self.c.create_line(x1, 4, x1, TL_H - 4, fill=pal["handle_end"], width=3)
            for x, letter, colour in ((x0, "S", pal["handle_start"]), (x1, "E", pal["handle_end"])):
                self.c.create_rectangle(x - 7, 2, x + 7, 18, fill=colour, outline="")
                self.c.create_text(x, 10, text=letter, fill=pal["badge_text"], font=(FONT, SIZES["hint"], "bold"))
            s, e = self.st["start"], self.st["end"]
            fps = self.st["fps"] or 1.0
            self.range_var.set(f"Will save {e - s} frames ({(e - s) / fps:.2f} s), from frame {display_frame(s)} to frame "
                          f"{e}")
            self.s_var.set(str(display_frame(s)))
            self.e_var.set(str(display_frame(e)))
        else:
            self.range_var.set("")
            self.s_var.set("")
            self.e_var.set("")

    def show_slot(self, which, data, note="Preview not available"):
        s = self.st["slot"][which]
        cv = s["canvas"]
        cv.delete("all")
        s["img"] = None
        if data is not None:
            try:
                s["img"] = tk.PhotoImage(data=data, format="ppm")
            except tk.TclError:
                s["img"] = None
        pw, ph = self.st["pw"], self.st["ph"]
        s["note"] = note
        if s["img"] is not None:
            cv.create_image(pw / 2, ph / 2, image=s["img"])
        else:
            cv.create_text(pw / 2, ph / 2, text=note, fill=self.st["pal"]["preview_text"], font=(FONT, SIZES["body"]),
                           width=pw - 20, justify="center")

    def slot_caption(self, which, frame):
        """frame is the internal index; the text shows it counted from 1."""
        fps = self.st["fps"] or 1.0
        shown = display_frame(frame)
        if which == "end":
            if self.st["end"] < self.st["total"]:
                text = f"The end marker is at frame {display_frame(self.st['end'])}; that frame is not saved"
            else:
                text = "E marker is at the end of the clip; nothing is left out"
            self.st["slot"]["end"]["var"].set(text)
        else:
            self.st["slot"]["start"]["var"].set(f"S marker: frame {shown} of {self.st['total']} ({frame / fps:.2f} s)")

    def fire_slot(self, which, frame):
        s = self.st["slot"][which]
        s["after"] = None
        if not self.st["src"] or not self.st["total"]:
            return
        s["req"] += 1
        if preview is None:
            self.show_slot(which, None, "Preview not available")
            return
        threading.Thread(target=run_preview,
                         args=(self.events, self.st["token"], which, s["req"], self.st["src"], frame, self.st["fps"], self.st["pw"]),
                         daemon=True).start()

    def schedule_slot(self, which, frame):
        s = self.st["slot"][which]
        if s["after"] is not None:
            self.root.after_cancel(s["after"])
        s["after"] = self.root.after(120, lambda: self.fire_slot(which, frame))

    def show_handle_preview(self, which):
        """Refresh only the preview box that belongs to the handle that moved."""
        if not self.st["total"]:
            return
        raw = self.st["end"] if which == "end" else self.st["start"]
        frame = max(0, min(raw, self.st["total"] - 1))
        self.slot_caption(which, frame)
        self.schedule_slot(which, frame)

    def show_both_previews(self):
        self.show_handle_preview("start")
        self.show_handle_preview("end")

    def reset_previews(self, note):
        for which in ("start", "end"):
            s = self.st["slot"][which]
            s["req"] += 1
            if s["after"] is not None:
                self.root.after_cancel(s["after"])
                s["after"] = None
            s["var"].set("")
            self.show_slot(which, None, note)

    def on_press(self, e):
        if not self.st["total"] or self.st["busy"]:
            return
        near_start = abs(e.x - self.fx(self.st["start"])) <= abs(e.x - self.fx(self.st["end"]))
        self.st["drag"] = "start" if near_start else "end"
        self.st["focus"] = self.st["drag"]
        self.on_drag(e)

    def on_drag(self, e):
        if not self.st["drag"]:
            return
        f = max(0, min(self.st["total"], self.fpos(e.x)))
        if self.st["drag"] == "start":
            self.st["start"] = min(f, self.st["end"] - 1)
        else:
            self.st["end"] = max(f, self.st["start"] + 1)
        self.st["start"], self.st["end"] = clamp_handles(self.st["start"], self.st["end"], self.st["total"])
        self.draw()
        self.update_name()
        self.show_handle_preview(self.st["drag"])

    def on_release(self, _e):
        if self.st["drag"]:
            which = self.st["drag"]
            self.st["drag"] = None
            self.show_handle_preview(which)

    def on_track_resize(self, e):
        self.st["tl_w"] = e.width
        self.draw()

    def place_handles(self, a, b):
        self.st["start"], self.st["end"] = clamp_handles(a, b, self.st["total"])
        self.draw()
        self.update_name()

    def on_frame_entry(self, which):
        """Enter in the S or E box: move that marker to the typed frame (counted from 1), with the mouse's clamp rules."""
        if self.st["busy"] or not self.st["total"]:
            return
        total = self.st["total"]
        if which == "start":
            idx = typed_to_index((self.s_var).get(), total)
        else:
            idx = typed_to_index(self.e_var.get(), total + 1)
        if idx is None:
            hi = total if which == "start" else total + 1
            self.status_var.set(f"Type a whole frame number from 1 to {hi}.")
            self.draw()
            return
        if which == "start":
            self.place_handles(idx, self.st["end"])
        else:
            self.place_handles(self.st["start"], idx)
        self.show_both_previews()

    def on_reset_handles(self):
        if self.st["busy"] or not self.st["total"]:
            return
        self.place_handles(0, self.st["total"])
        self.show_both_previews()

    def step_marker(self, which, delta):
        """Move the S or E marker by delta frames (the - and + buttons and the arrow keys)."""
        self.st["focus"] = which
        if self.st["busy"] or not self.st["total"]:
            return
        s, e = step_handles(which, self.st["start"], self.st["end"], self.st["total"], delta)
        self.place_handles(s, e)
        self.show_handle_preview(which)

    def arrow_key(self, delta):
        """Left/Right: one frame; Shift+Left/Right: ten. Only when the pointer is over the timeline or the S/E boxes."""
        def handler(_e):
            try:
                w = self.root.winfo_containing(self.root.winfo_pointerx(), self.root.winfo_pointery())
            except (tk.TclError, KeyError):
                return None
            if w not in self.step_widgets:
                return None
            self.step_marker(self.st["focus"], delta)
            return "break"
        return handler

    def set_focus(self, which):
        self.st["focus"] = which
