"""The guided tour: highlight a control, explain it in a card, step with Back and Next."""
import tkinter as tk
from tkinter import ttk

from helpers import TUTORIAL_STEPS, overlay_items, place_card, should_offer_tutorial, tutorial_step
from theme import FONT, SIZES


class TutorialMixin:
    def tutorial_target(self, key):
        """The widget to highlight. The Style step falls back to the upscale tick when the style row is hidden."""
        targets = self.st["tut_targets"]
        widget = targets.get(key)
        if key == "style" and (widget is None or not widget.winfo_ismapped()):
            widget = targets.get("style_up")
        return widget

    def target_box(self, widget):
        """The widget's rectangle in the window's own coordinates, or None when it is not shown."""
        if widget is None or not widget.winfo_ismapped():
            return None
        x0 = widget.winfo_rootx() - self.root.winfo_rootx()
        y0 = widget.winfo_rooty() - self.root.winfo_rooty()
        return (x0, y0, x0 + widget.winfo_width(), y0 + widget.winfo_height())

    def draw_tutorial(self, widget):
        """Draws only the outline, as four small frames placed on the window. There is
        no full-window layer, so the target itself is never covered. With no shown target, only the card is placed."""
        tut = self.st["tutorial"]
        pal = self.st["pal"]
        for item in tut["items"]:
            item.destroy()
        tut["items"] = []
        W, H = max(self.root.winfo_width(), 1), max(self.root.winfo_height(), 1)
        target = self.target_box(widget)
        for _kind, (x0, y0, x1, y1) in overlay_items(target):
            colour = pal["handle_start"]
            piece = tk.Frame(self.root, bg=colour, highlightthickness=0, bd=0)
            piece.place(x=x0, y=y0, width=x1 - x0, height=y1 - y0)
            tut["items"].append(piece)
        card = tut["card"]
        card.update_idletasks()
        cx, cy = place_card(W, H, card.winfo_reqwidth(), card.winfo_reqheight(), target)
        card.place(x=cx, y=cy)
        card.lift()

    def reveal(self, widget):
        """Scrolls the page (only when needed) so the widget sits in the middle of the visible part."""
        if widget is None or not widget.winfo_ismapped():
            return
        region = self.scroll_area.bbox("all")
        if not region:
            return
        total = max(1, region[3] - region[1])
        view_h = max(1, self.scroll_area.winfo_height())
        h = widget.winfo_height()
        rel = widget.winfo_rooty() - self.scroll_area.winfo_rooty()
        if rel >= 0 and rel + h <= view_h:
            return
        content_y = self.scroll_area.canvasy(0) + rel
        want = content_y - (view_h - h) / 2
        self.scroll_area.yview_moveto(min(1.0, max(0.0, want / total)))
        self.root.update_idletasks()

    def tutorial_goto(self, i):
        tut = self.st["tutorial"]
        if tut is None:
            return
        title, text, key, counter, is_last = tutorial_step(i)
        tut["i"] = min(max(int(i), 0), len(TUTORIAL_STEPS) - 1)
        tut["title"].configure(text=title)
        tut["text"].configure(text=text)
        tut["counter"].configure(text=counter)
        if is_last:
            tut["next"].configure(text="Done", command=self.tutorial_end)
        else:
            tut["next"].configure(text="Next", command=lambda: self.tutorial_goto(tut["i"] + 1))
        tut["back"].state(["disabled"] if tut["i"] == 0 else ["!disabled"])
        self.root.update_idletasks()
        self.reveal(self.tutorial_target(key))
        self.draw_tutorial(self.tutorial_target(key))

    def start_tutorial(self):
        """Opens the overlay (or brings it to the front). It shows the settings block for its steps and puts the
        view back when it ends; no setting is changed."""
        if self.st["tutorial"] is not None:
            self.tutorial_goto(self.st["tutorial"]["i"])
            return
        prev_more = self.st["more_open"]
        if not prev_more:
            self.st["more_open"] = True
            self.apply_more(save=False)
        card = ttk.Frame(self.root, style="ZoneBox.TFrame", padding=16)
        title_lbl = ttk.Label(card, style="Zone.Section.TLabel")
        text_lbl = ttk.Label(card, style="Zone.TLabel", wraplength=360, justify="left")
        counter_lbl = ttk.Label(card, style="Zone.Hint.TLabel")
        title_lbl.grid(row=0, column=0, sticky="w", pady=(0, 6))
        text_lbl.grid(row=1, column=0, sticky="w", pady=(0, 10))
        counter_lbl.grid(row=2, column=0, sticky="w")
        buttons = ttk.Frame(card, style="Zone.TFrame")
        buttons.grid(row=3, column=0, sticky="e", pady=(12, 0))
        back_btn = ttk.Button(buttons, text="Back", command=lambda: self.tutorial_goto(self.st["tutorial"]["i"] - 1))
        next_btn = ttk.Button(buttons, text="Next")
        skip_btn = ttk.Button(buttons, text="Skip", command=self.tutorial_end)
        back_btn.pack(side="left", padx=(0, 8))
        next_btn.pack(side="left", padx=(0, 8))
        skip_btn.pack(side="left")
        self.st["tutorial"] = {"i": 0, "items": [], "card": card, "title": title_lbl, "text": text_lbl,
                          "counter": counter_lbl, "back": back_btn, "next": next_btn, "prev_more": prev_more}
        self.tutorial_goto(0)

    def tutorial_end(self):
        """Closes the overlay, puts the settings view back as it was, and records that the tutorial was seen."""
        tut = self.st["tutorial"]
        if tut is None:
            return
        self.st["tutorial"] = None
        for item in tut["items"]:
            item.destroy()
        tut["card"].destroy()
        if not tut["prev_more"]:
            self.st["more_open"] = False
            self.apply_more(save=False)
        self.st["tutorial_seen"] = True
        self.save_now()

    def welcome_close(self, go):
        """Ends the welcome card. Skip and Go both record that the tutorial was seen; Go then starts it."""
        card = self.st["welcome"]
        if card is None:
            return
        self.st["welcome"] = None
        card.destroy()
        self.st["tutorial_seen"] = True
        self.save_now()
        if go:
            self.start_tutorial()

    def ask_first_run(self):
        """The first launch only: an in-app 'Welcome to LIU' card with Skip (quiet) and Go (accent)."""
        if (self.st["welcome"] is not None or self.st["tutorial"] is not None
                or not should_offer_tutorial({"tutorial_seen": self.st["tutorial_seen"]})):
            return
        pal = self.st["pal"]
        card = ttk.Frame(self.root, style="ZoneBox.TFrame", padding=16)
        ttk.Label(card, text="Welcome to LIU", style="Zone.Title.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        ttk.Label(card, text="Would you like a quick tour of the app?", style="Zone.TLabel").grid(
            row=1, column=0, sticky="w")
        ttk.Label(card, text="It takes about a minute and shows each part of the window.",
                  style="Zone.Hint.TLabel").grid(row=2, column=0, sticky="w", pady=(2, 14))
        row = ttk.Frame(card, style="Zone.TFrame")
        row.grid(row=3, column=0, sticky="e")
        ttk.Button(row, text="Skip", command=lambda: self.welcome_close(False)).pack(side="left", padx=(0, 10))
        tk.Button(row, text="Go", command=lambda: self.welcome_close(True), font=(FONT, SIZES["body"], "bold"),
                  fg=pal["accent_text"], bg=pal["accent"], activeforeground=pal["accent_text"],
                  activebackground=pal["accent_hover"], relief="flat", padx=18, pady=4,
                  cursor="hand2").pack(side="left")
        card.place(relx=0.5, rely=0.5, anchor="center")
        card.lift()
        self.st["welcome"] = card
