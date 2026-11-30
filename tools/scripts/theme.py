"""Colours, fonts and ttk styles for the LIU window. Every colour on screen comes from one palette."""
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk


def windows_prefers_light():
    """True when Windows is set to light mode (AppsUseLightTheme = 1). Unreadable setting: light."""
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] != 0
    except Exception:
        return True


FONT = "Segoe UI"


_SHARED = {"accent": "#1b6dce", "accent_hover": "#1660bb", "accent_text": "#ffffff",
           "handle_start": "#4aa3ff", "handle_end": "#ff9f1c", "badge_text": "#000000",
           "range": "#5a9bd5", "preview_text": "#c9d1de", "track_bg": "#222222", "tick": "#444444"}


THEMES = {
    "light": {**_SHARED, "page": "#eef1f5", "card": "#ffffff", "ink": "#1d2a44", "muted": "#5b6b82",
              "border": "#7a8699", "btn": "#e3e8f0", "btn_hover": "#d5dce8", "btn_press": "#c5cedd",
              "input": "#ffffff", "log": "#fbfcfe", "dis_bg": "#c9d0dc", "dis_fg": "#3d4a5f", "preview": "#1b1f27",
              "zone": "#ffffff", "zone_more": "#dbe2ec"},
    "dark": {**_SHARED, "page": "#171b22", "card": "#222835", "ink": "#e8ecf3", "muted": "#a9b4c7",
             "border": "#6b778c", "btn": "#2e3645", "btn_hover": "#3a4357", "btn_press": "#465067",
             "input": "#1a1f29", "log": "#14181f", "dis_bg": "#3a4150", "dis_fg": "#a3adbf", "preview": "#0d1014",
             "track_bg": "#111111", "tick": "#3a3a3a", "zone": "#262c38", "zone_more": "#11141b"},
    "oled": {**_SHARED, "page": "#000000", "card": "#000000", "ink": "#f2f5fa", "muted": "#9aa6bb",
             "border": "#5c6577", "btn": "#1a1a1a", "btn_hover": "#2a2a2a", "btn_press": "#3a3a3a",
             "input": "#0a0a0a", "log": "#000000", "dis_bg": "#2b2f38", "dis_fg": "#a0a8b8", "preview": "#0b0d10",
             "track_bg": "#000000", "tick": "#333333", "zone": "#0d0f14", "zone_more": "#050608"},
}


THEME_CHOICES = ["Follow Windows", "Light", "Dark", "Black (OLED)"]


SIZES = {"title": 16, "section": 11, "body": 10, "status": 10, "hint": 9, "render": 11, "mono": 9}


def resolve_theme(choice):
    """Menu choice -> palette name. 'Follow Windows' reads the Windows light/dark setting."""
    if choice == "Dark":
        return "dark"
    if choice == "Black (OLED)":
        return "oled"
    if choice == "Light":
        return "light"
    return "light" if windows_prefers_light() else "dark"


def rel_luminance(hex_colour):
    """WCAG relative luminance of a #rrggbb colour (0 = black, 1 = white)."""
    h = hex_colour.lstrip('#')
    out = 0.0
    for coef, i in ((0.2126, 0), (0.7152, 2), (0.0722, 4)):
        c = int(h[i:i + 2], 16) / 255
        out += coef * (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return out


def contrast_ratio(colour_a, colour_b):
    """WCAG contrast ratio between two #rrggbb colours (1.0 to 21.0)."""
    la, lb = rel_luminance(colour_a), rel_luminance(colour_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def setup_style(root, pal):
    """Apply one palette (a dict from THEMES) to the window: every ttk style and the root background.

    To add a theme: copy one entry in THEMES, change the colours (keep every key), then add its name to THEME_CHOICES
    and to resolve_theme(). Nothing else changes: all colours on screen are read from the palette, and apply_theme()
    in build() recolours the existing widgets when the theme is switched.
    """
    style = ttk.Style(root)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont", "TkTooltipFont",
                 "TkIconFont"):
        try:
            tkfont.nametofont(name).configure(family=FONT)
        except tk.TclError:
            pass
    try:
        tkfont.nametofont("TkFixedFont").configure(family="Consolas")
    except tk.TclError:
        pass
    p = pal
    root.configure(bg=p["page"])
    root.option_add("*TCombobox*Listbox.background", p["input"])
    root.option_add("*TCombobox*Listbox.foreground", p["ink"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["accent_text"])
    style.configure(".", font=(FONT, SIZES["body"]), background=p["page"], foreground=p["ink"],
                    troughcolor=p["page"], bordercolor=p["border"],
                    lightcolor=p["card"], darkcolor=p["border"], focuscolor=p["accent"], arrowcolor=p["ink"],
                    fieldbackground=p["input"], insertcolor=p["ink"], selectbackground=p["accent"],
                    selectforeground=p["accent_text"])
    style.configure("TFrame", background=p["page"])
    style.configure("TLabel", background=p["page"], foreground=p["ink"])
    style.configure("TButton", background=p["btn"], foreground=p["ink"], lightcolor=p["btn"], darkcolor=p["btn"])
    style.map("TButton", background=[("disabled", p["dis_bg"]), ("pressed", p["btn_press"]), ("active", p["btn_hover"])],
              foreground=[("disabled", p["dis_fg"])], bordercolor=[("focus", p["accent"])])
    style.configure("TScrollbar", background=p["btn"], troughcolor=p["page"], bordercolor=p["page"],
                    lightcolor=p["btn"], darkcolor=p["btn"])
    style.map("TScrollbar", background=[("active", p["btn_hover"]), ("pressed", p["btn_press"])])
    for name in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(name, fieldbackground=p["input"], foreground=p["ink"], insertcolor=p["ink"],
                        bordercolor=p["border"], arrowcolor=p["ink"], background=p["btn"],
                        selectbackground=p["input"], selectforeground=p["ink"])
        style.map(name, fieldbackground=[("readonly", p["btn"]), ("disabled", p["dis_bg"])],
                  foreground=[("disabled", p["dis_fg"])], selectbackground=[("readonly", p["input"])],
                  selectforeground=[("readonly", p["ink"])])

    style.configure("Card.TLabelframe", background=p["card"], bordercolor=p["border"], lightcolor=p["card"],
                    darkcolor=p["border"])
    style.configure("Card.TLabelframe.Label", background=p["card"], foreground=p["ink"],
                    font=(FONT, SIZES["title"], "bold"))
    style.configure("Card.TFrame", background=p["card"])
    style.configure("Card.TLabel", background=p["card"], foreground=p["ink"])
    for name in ("Card.TCheckbutton", "Card.TRadiobutton"):
        style.configure(name, background=p["card"], foreground=p["ink"], indicatorbackground=p["input"],
                        indicatorforeground=p["ink"], focuscolor=p["accent"])
        style.map(name, background=[("active", p["card"])], foreground=[("disabled", p["dis_fg"])],
                  indicatorbackground=[("disabled", p["dis_bg"]), ("selected", p["accent"])],
                  indicatorforeground=[("selected", p["accent_text"])])
    style.configure("Hint.TLabel", background=p["page"], foreground=p["muted"], font=(FONT, SIZES["hint"]))
    style.configure("Section.TLabel", background=p["page"], foreground=p["ink"], font=(FONT, SIZES["section"], "bold"))
    for prefix, bg in (("Zone", p["zone"]), ("More", p["zone_more"])):
        style.configure(f"{prefix}.TFrame", background=bg)
        style.configure(f"{prefix}.TLabel", background=bg, foreground=p["ink"])
        style.configure(f"{prefix}.Hint.TLabel", background=bg, foreground=p["muted"], font=(FONT, SIZES["hint"]))
        for name in ("TCheckbutton", "TRadiobutton"):
            style.configure(f"{prefix}.{name}", background=bg, foreground=p["ink"], indicatorbackground=p["input"],
                            indicatorforeground=p["ink"], focuscolor=p["ink"])
            style.map(f"{prefix}.{name}", background=[("active", bg)], foreground=[("disabled", p["dis_fg"])],
                      indicatorbackground=[("disabled", p["dis_bg"]), ("selected", p["ink"])],
                      indicatorforeground=[("selected", bg)])
    style.configure("ZoneBox.TFrame", background=p["zone"], borderwidth=1, relief="solid", bordercolor=p["border"])
    style.configure("Zone.Title.TLabel", background=p["zone"], foreground=p["ink"],
                    font=(FONT, SIZES["title"], "bold"))
    style.configure("More.Section.TLabel", background=p["zone_more"], foreground=p["ink"],
                    font=(FONT, SIZES["section"], "bold"))
    style.configure("Zone.Section.TLabel", background=p["zone"], foreground=p["ink"],
                    font=(FONT, SIZES["section"], "bold"))
    style.configure("Title.TLabel", background=p["page"], foreground=p["ink"], font=(FONT, SIZES["title"], "bold"))
    style.configure("TMenubutton", background=p["btn"], foreground=p["ink"], arrowcolor=p["ink"])
    style.map("TMenubutton", background=[("active", p["btn_hover"])])
    style.configure("Status.TLabel", background=p["page"], foreground=p["ink"], font=(FONT, SIZES["status"], "bold"))
    style.configure("Zone.Status.TLabel", background=p["zone"], foreground=p["ink"],
                    font=(FONT, SIZES["status"], "bold"))


def set_enabled(widget, on, on_state="normal"):
    if isinstance(widget, (ttk.Button, ttk.Checkbutton, ttk.Radiobutton)):
        widget.state(["!disabled"] if on else ["disabled"])
    else:
        widget.configure(state=on_state if on else "disabled")
