"""Pure helpers for the LIU window: no Tk widgets, so the tests can call them directly."""
import json
import math
import os
import shutil
import subprocess

import config
from theme import THEME_CHOICES


SETTINGS_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local"),
                            "LIU")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")


PROGRESS_FILE = os.path.join(config.REPO, "work", "progress.json")


def parse_fps(text):
    """a whole number from 1 to 480, or None when the box does not hold one."""
    try:
        v = int(str(text).strip())
    except ValueError:
        return None
    return v if 1 <= v <= 480 else None


def fps_hint(text, detected):
    """Plain-language advice for the frames-per-second box, based on the main monitor's refresh rate."""
    v = parse_fps(text)
    if v is None:
        return "Type a whole number from 1 to 480. Use your monitor's speed (Hz) for the smoothest result."
    if detected is None:
        return "Use your monitor's speed in Hz (240 is common for a 240 Hz screen). Lower numbers render faster."
    if v == detected:
        return f"Matches your monitor ({detected} Hz). Smoothest result."
    if v < detected and detected % v == 0:
        return f"{v} divides your monitor's {detected} Hz evenly. Smooth, and it renders faster."
    if v > detected:
        return f"Higher than your monitor ({detected} Hz). It takes longer, and the extra frames cannot be seen."
    return f"Does not divide your monitor's {detected} Hz evenly, so motion will look uneven. Try {detected} or {detected // 2}."


UP_CHOICES = ["Anime", "Real"]


PLANS = {
    ("video", "anime"): ["animevideo"],
    ("video", "real"): ["realesrgan_x4plus"],
    ("gif", "anime"): ["animevideo"],
    ("gif", "real"): ["realesrgan_x4plus"],
}


def input_kind(src_path):
    return "gif" if os.path.splitext(src_path)[1].lower() == ".gif" else "video"


def upscale_keys(kind, upscale_on, up_choice, model_key=None):
    """The upscaler keys for a clip kind and style. model_key replaces the style's model when the user picked another
    built-in one; the last key of every plan is that model."""
    if not upscale_on:
        return []
    keys = list(PLANS[(kind, up_choice.lower())])
    if model_key:
        keys[-1] = model_key
    return keys


USABLE_STATUS = ("downloaded", "placed by hand", "download available")


KIND_OK = {"video": ("video", "video and GIF"), "gif": ("GIF", "video and GIF")}


def usable_options(options, kind=None):
    """Options the window can offer: a usable status, a built-in model (smoothgpu runs only those), and, when a clip
    kind is given, one that takes that kind of input."""
    out = []
    for o in options:
        if o.get("key") is None or o.get("status") not in USABLE_STATUS:
            continue
        if kind in KIND_OK and o.get("kind") not in KIND_OK[kind]:
            continue
        out.append(o)
    return out


def style_row_state(options, style_name, kind=None, picked=None):
    """What the Style row shows for one style. mode: "none" (no usable model), "single" (the radio takes the model's
    label) or "dropdown" (several usable models: a list). picked is the model key that will be used."""
    usable = usable_options(options, kind)
    labels = [o["label"] for o in usable]
    keys = [o["key"] for o in usable]
    if not usable:
        return {"mode": "none", "text": f"{style_name} (no usable model)", "labels": [], "keys": [], "picked": None}
    if picked not in keys:
        picked = keys[0]
    mode = "single" if len(usable) == 1 else "dropdown"
    text = labels[0] if mode == "single" else style_name
    return {"mode": mode, "text": text, "labels": labels, "keys": keys, "picked": picked}


def hover_text(options):
    """Tooltip text for a style: each model's name, status, kind and file."""
    if not options:
        return "No model is set up for this style yet. Place a model file in the upscale-models folder and press Refresh."
    blocks = []
    for o in options:
        status = o.get("status", "unknown")
        if status == "cannot load" and o.get("error"):
            status = f"cannot load ({o['error']})"
        blocks.append(f"{o.get('label', '?')}\n  Status: {status}\n  Kind: {o.get('kind') or 'unknown'}\n"
                      f"  File: {o.get('file', '?')}\n  {licence_line(o.get('key'))}")
    return "\n\n".join(blocks)


def default_output_name(src_path, upscale_on, up_choice, start=None, end=None, fps=None):
    """<clip>_<anime|real|no-upscale>_<fps>fps_<start>-<end>; the fps and frame parts are added when known."""
    base = os.path.splitext(os.path.basename(src_path))[0] if src_path else ""
    if not base:
        return ""
    tag = up_choice.lower() if upscale_on else "no-upscale"
    name = f"{base}_{tag}"
    if fps is not None:
        name += f"_{fps}fps"
    if start is not None and end is not None:
        name += f"_{display_frame(start)}-{end}"
    return name


def clamp_handles(start, end, total):
    """(start, end) with 0 <= start < end <= total. A clip with no frames gives (0, 0)."""
    total = int(total)
    if total < 1:
        return 0, 0
    end = min(max(int(end), 1), total)
    start = min(max(int(start), 0), end - 1)
    return start, end


def step_handles(which, start, end, total, delta):
    """Move one marker by delta frames (internal indices), keeping the clamp rules: start < end, end <= total."""
    if which == "start":
        return clamp_handles(start + delta, end, total)
    return clamp_handles(start, end + delta, total)


_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_WIN_ILLEGAL = set('<>:"/\\|?*')


def validate_output_name(name):
    """Return None when name is a safe output file stem, or a plain-language error string."""
    s = str(name).strip() if name is not None else ""
    if not s:
        return "Type a name for the output file."
    if "/" in s or "\\" in s or ".." in s:
        return "Output name cannot contain folder separators (/ or \\) or '..'."
    if any(ord(c) < 32 or c in _WIN_ILLEGAL for c in s):
        return "Output name contains characters Windows does not allow in file names (< > : \" / \\ | ? *)."
    if s in (".", "..") or s.endswith("."):
        return "Output name cannot end with a dot."
    if s.split(".")[0].upper() in _WIN_RESERVED:
        return f"'{s}' is a reserved Windows device name. Choose a different name."
    return None


def display_frame(index):
    """Internal frames are counted from 0; the user sees them counted from 1. Convert only at the text boundary."""
    return index + 1


def typed_to_index(text, last_allowed):
    """A frame number typed by the user (counted from 1, up to last_allowed) -> internal 0-based index, or None.
    S uses last_allowed = total; the E marker uses total + 1, because E may sit just after the last frame."""
    try:
        v = int(str(text).strip())
    except ValueError:
        return None
    return v - 1 if 1 <= v <= last_allowed else None


def output_size_text(height, from_monitor):
    """What the Render settings box says about the output size. It must match the RES that run_job passes on."""
    where = "from your main monitor" if from_monitor else "the default, because no main monitor was found"
    return f"Output: {height} px high, {where} (MP4). GIF files are at most 480 px wide."


def existing_outputs(prefix, fmt):
    """Files a render would replace. A GIF render can also leave an MP4 with the same name if the GIF step fails."""
    paths = [prefix + (".gif" if fmt == "gif" else ".mp4")]
    if fmt == "gif":
        paths.append(prefix + ".mp4")
    return [p for p in paths if os.path.exists(p)]


def progress_percent_text(data, since=0.0):
    """'Rendering... 37% (about 4 min left)' from smoothgpu's progress.json, or None when nothing current is shown.
    since: progress written before this time (an old file from an earlier render) is ignored."""
    if not isinstance(data, dict) or data.get("stage") != "rendering":
        return None
    try:
        done, total = int(data["done"]), int(data["total"])
        eta, written = float(data.get("eta", 0)), float(data["time"])
    except (KeyError, TypeError, ValueError):
        return None
    if total <= 0 or written < since:
        return None
    pct = max(0, min(100, int(100 * done / total)))
    text = f"Rendering... {pct}%"
    if eta >= 1:
        mins = math.ceil(eta / 60)
        text += " (about 1 min left)" if mins <= 1 else f" (about {mins} min left)"
    return text


def read_progress(path=None):
    """The progress dict written by smoothgpu.py, or None. Never raises: the file may be missing or half-written."""
    try:
        with open(path or PROGRESS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def load_settings(path=None):
    """Saved window settings as a dict, or {} when the file is missing or unreadable. Never raises."""
    try:
        with open(path or SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data, path=None):
    """Write the settings file, creating its folder. Returns False instead of raising."""
    path = path or SETTINGS_FILE
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def clean_settings(raw, fps_default="240"):
    """Saved values checked against what the window accepts. Anything wrong or missing gets the default."""
    raw = raw if isinstance(raw, dict) else {}
    folder, fps = raw.get("folder"), parse_fps(raw.get("fps"))
    return {
        "folder": folder if isinstance(folder, str) and os.path.isdir(folder) else "",
        "fps": str(fps) if fps else fps_default,
        "depth": raw.get("depth") if raw.get("depth") in ("10-bit", "8-bit") else "10-bit",
        "style": raw.get("style") if raw.get("style") in UP_CHOICES else "Anime",
        "upscale_on": raw["upscale_on"] if isinstance(raw.get("upscale_on"), bool) else True,
        "loop": raw["loop"] if isinstance(raw.get("loop"), bool) else False,
        "theme": raw.get("theme") if raw.get("theme") in THEME_CHOICES else THEME_CHOICES[0],
        "more_open": raw["more_open"] if isinstance(raw.get("more_open"), bool) else False,
        "tutorial_seen": raw["tutorial_seen"] if isinstance(raw.get("tutorial_seen"), bool) else False,
        "interpolate": raw["interpolate"] if isinstance(raw.get("interpolate"), bool) else True,
        "dedup": raw["dedup"] if isinstance(raw.get("dedup"), bool) else True,
        "lock_camera": raw["lock_camera"] if isinstance(raw.get("lock_camera"), bool) else False,
        "style_models": {k: v for k, v in (raw.get("style_models") or {}).items()
                         if k in ("anime", "real") and isinstance(v, str)} if isinstance(raw.get("style_models"), dict)
        else {},
    }


PIP_NAMES = {"torch": "torch --extra-index-url https://download.pytorch.org/whl/cu130", "numpy": "numpy",
             "cv2": "opencv-python", "spandrel": "spandrel", "spandrel_extra_arches": "spandrel_extra_arches",
             "safetensors": "safetensors", "scipy": "scipy"}
_ENV_SCRIPT = ("import importlib.util as u\n"
               f"print(' '.join(m for m in {tuple(PIP_NAMES)!r} if u.find_spec(m) is None))\n")


def env_problem_lines(python_path, missing, ffmpeg_ok, ffprobe_ok, python_error=None):
    """Plain-words problem lines, each with its fix. Pure: the checks are done by environment_problems()."""
    lines = []
    if python_error:
        lines.append(f"The Python that runs the renders ({python_path}) could not be started: {python_error}. "
                     "Set SMOOTH_PYTHON to a python.exe that works, then restart.")
    for name in missing:
        lines.append(f"The Python package {name} is missing from {python_path}. Install it into that Python with: "
                     f"\"{python_path}\" -m pip install {PIP_NAMES.get(name, name)}")
    if not ffmpeg_ok:
        lines.append("ffmpeg was not found on PATH. Install FFmpeg, add its bin folder to PATH, then restart.")
    if not ffprobe_ok:
        lines.append("ffprobe was not found on PATH. Install FFmpeg (it includes ffprobe), add its bin folder to PATH, "
                     "then restart.")
    return lines


def environment_problems():
    """Checks the Python the renders use (config.PYTHON), in a subprocess: this window never imports torch.
    ffmpeg and ffprobe are looked up on PATH. Returns a list of problem lines (empty when all is well)."""
    python_error, missing = None, []
    try:
        res = subprocess.run([config.PYTHON, "-E", "-P", "-c", _ENV_SCRIPT], capture_output=True, text=True, timeout=60,
                             creationflags=config.NO_WINDOW)
        if res.returncode != 0:
            python_error = (res.stderr.strip().splitlines() or [f"exit code {res.returncode}"])[-1]
        else:
            missing = res.stdout.split()
    except (OSError, subprocess.SubprocessError) as e:
        python_error = str(e) or type(e).__name__
    return env_problem_lines(config.PYTHON, missing, shutil.which("ffmpeg") is not None,
                             shutil.which("ffprobe") is not None, python_error)


TUTORIAL_STEPS = [
    ("1  Input", "Drop a video or GIF on the square, or click it. Ctrl+O also opens the file dialog.", "input"),
    ("2  Timeline", "The blue S and orange E markers set the part that is saved. Drag them, or use the + and - buttons.",
     "timeline"),
    ("3  Find best loop point", "It searches the clip for a start and an end that match, and places S and E there. "
                                "It also ticks Make the clip loop for you.", "find"),
    ("4  Style (Upscale)", "Anime or Real picks the model that sharpens the picture. If several models are set up, a "
                           "dropdown appears. Hover over a style to see which model is downloaded or placed by hand.",
     "style"),
    ("5  Motion (Interpolation)", "Interpolate frames adds in-between pictures for smoother motion. Turn it off to keep "
                                  "the source's own frame rate.", "motion"),
    ("6  Camera (zoom, pan and shake)", "Use it when the camera moves but the scene should stay put. It removes zoom, "
                                        "pan and shake. Leave it off for handheld or action footage.", "camera"),
    ("7  Output", "Choose the file name, the folder, and MP4 or GIF.", "output"),
    ("8  Render", "Press Render to make the file. Cancel stops it, and Open folder shows the result.", "render"),
    ("9  Theme", "Pick light, dark or black (OLED) from this menu.", "theme"),
]


def tutorial_step(index, steps=None):
    """(title, text, key, counter, is_last) for a 0-based step, clamped to the first and last step."""
    steps = TUTORIAL_STEPS if steps is None else steps
    i = min(max(int(index), 0), len(steps) - 1)
    title, text, key = steps[i]
    return title, text, key, f"Step {i + 1} of {len(steps)}", i == len(steps) - 1


def should_offer_tutorial(saved):
    """The first-run prompt is offered only when the settings do not say the tutorial was seen."""
    return not (isinstance(saved, dict) and saved.get("tutorial_seen") is True)


def overlay_items(target, outline_width=3):
    """The tutorial's only overlay: a 3 px outline just outside the target, as four strips (top, bottom, left, right).
    The strips touch the target's edges from outside, so the target and the rest of the window stay fully visible."""
    if target is None:
        return []
    tx0, ty0, tx1, ty1 = target
    w = outline_width
    return [("outline", (tx0 - w, ty0 - w, tx1 + w, ty0)), ("outline", (tx0 - w, ty1, tx1 + w, ty1 + w)),
            ("outline", (tx0 - w, ty0, tx0, ty1)), ("outline", (tx1, ty0, tx1 + w, ty1))]


def rects_overlap(a, b):
    """True when two (x0, y0, x1, y1) rectangles share any area."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def place_card(W, H, cw, ch, target, margin=8, gap=12):
    """Top-left (x, y) for a card of size cw x ch: below the target, else above, right, or left of it, whichever
    fits inside the window without touching the target. With no target, or no room, the card is centred."""
    centre = ((W - cw) // 2, (H - ch) // 2)
    if target is None:
        return centre
    tx0, ty0, tx1, ty1 = target
    x_side = min(max(tx0, margin), max(margin, W - cw - margin))
    y_side = min(max(ty0, margin), max(margin, H - ch - margin))
    options = [
        (x_side, ty1 + gap),
        (x_side, ty0 - gap - ch),
        (tx1 + gap, y_side),
        (tx0 - gap - cw, y_side),
    ]
    for x, y in options:
        fits = x >= margin and y >= margin and x + cw <= W - margin and y + ch <= H - margin
        if fits and not rects_overlap((x, y, x + cw, y + ch), target):
            return x, y
    return centre


LICENCE = {
    "animevideo": "BSD-3-Clause: free use, commercial use allowed.",
    "realesrgan_x4plus": "BSD-3-Clause: free use, commercial use allowed.",
}


def licence_line(key):
    if key is None:
        return "Licence: not known (your own file)."
    return "Licence: " + LICENCE.get(key, "not known.")
