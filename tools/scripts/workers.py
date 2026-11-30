"""Background work for the LIU window: ffmpeg probes, previews, the loop search and the render job.
These run in worker threads and talk to the window only through its event queue."""
import collections
import os
import shutil
import subprocess
import tempfile
import threading
from fractions import Fraction

import config

try:
    import models
except ImportError:
    models = None

try:
    import preview
except ImportError:
    preview = None


SMOOTHGPU = os.path.join(config.SCRIPTS, "smoothgpu.py")


LOOPFIND = os.path.join(config.SCRIPTS, "loopfind.py")


class Cancelled(Exception):
    """Raised inside a worker when Cancel was pressed (or the window was closed and the stop was confirmed)."""


class RenderFailed(Exception):
    def __init__(self, code, tail):
        super().__init__(f"exit code {code}")
        self.code, self.tail = code, list(tail)


def new_control():
    """Shared by the window and one worker: the processes the worker started, and whether Cancel was pressed."""
    return {"lock": threading.Lock(), "procs": [], "cancelled": False, "done": threading.Event()}


def start_tracked(ctl, cmd, **kw):
    """Popen whose process cancel_job() can stop. Starts nothing (returns None) once a cancel has been asked for."""
    with ctl["lock"]:
        if ctl["cancelled"]:
            return None
        proc = subprocess.Popen(cmd, **kw)
        ctl["procs"].append(proc)
        return proc


def cancel_job(ctl):
    """Stop every process the job started, with their children (smoothgpu.py -> ffmpeg), so the GPU is released."""
    with ctl["lock"]:
        ctl["cancelled"] = True
        procs = list(ctl["procs"])
    for proc in procs:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=config.NO_WINDOW)


def fit_box(w, h, max_w, max_h):
    """(w, h) scaled to fit inside max_w x max_h, keeping the aspect ratio, both even numbers, at least 2."""
    if w < 1 or h < 1:
        return max_w, max_h
    k = min(max_w / w, max_h / h)
    return max(2, int(w * k) // 2 * 2), max(2, int(h * k) // 2 * 2)


def probe(src, kind):
    """(total frames, fps, width, height). GIFs always use 30 fps: their delays are 30/40 ms."""
    total = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                            "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", src],
                           capture_output=True, text=True, check=True, creationflags=config.NO_WINDOW).stdout.strip()
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                           "-of", "csv=p=0:s=x", src], capture_output=True, text=True, check=True,
                          creationflags=config.NO_WINDOW).stdout.strip()
    w, h = (int(x) for x in size.split("x")[:2])
    if kind == "gif":
        return int(total), 30.0, w, h
    rate = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate",
                           "-of", "csv=p=0", src], capture_output=True, text=True, check=True,
                          creationflags=config.NO_WINDOW).stdout.strip()
    return int(total), float(Fraction(rate)), w, h


def run_probe(events, token, src, kind):
    try:
        total, fps, w, h = probe(src, kind)
        if total < 1 or fps <= 0:
            raise ValueError(f"no frames found (frames={total}, fps={fps})")
        events.put(("clip", token, total, fps, w, h))
    except Exception as e:
        events.put(("error", token, "Could not read this file; if it is a valid video, FFmpeg may be missing.",
                    f"Could not read the clip: {e}"))


def extract_thumbs(src, total, count=24, w=60, h=34, fps=30.0):
    """[(frame_index, ppm bytes)] for `count` frames spread evenly over the clip. A frame that fails is skipped."""
    out = []
    if total < 1 or fps <= 0:
        return out
    for i in range(count):
        frame = round(i * (total - 1) / max(count - 1, 1))
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{frame / fps:.3f}", "-i", src,
               "-frames:v", "1", "-vf", f"scale={w}:{h}", "-f", "image2pipe", "-vcodec", "ppm", "-"]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=config.NO_WINDOW)
        except Exception:
            continue
        if res.returncode == 0 and res.stdout.startswith(b"P6"):
            out.append((frame, res.stdout))
    return out


def run_thumbs(events, token, src, total, fps, w, h):
    """Thumbnails are cosmetic, so a failure just means no thumbnails. w x h keeps the source's shape."""
    try:
        events.put(("thumbs", token, extract_thumbs(src, total, w=w, h=h, fps=fps)))
    except Exception:
        events.put(("thumbs", token, []))


def run_source_thumb(events, token, src, size):
    """First frame for the drop square. Cosmetic: None means show the file name only."""
    data = None
    if preview is not None:
        try:
            data = preview.frame_ppm_square(src, 0.0, size)
        except Exception:
            data = None
    events.put(("srcthumb", token, data))


def run_preview(events, token, which, req, src, frame, fps, width):
    """which = "start" or "end": one of the two preview boxes."""
    data = None
    try:
        data = preview.frame_ppm(src, preview.frame_time(frame, fps), width=width)
    except Exception:
        data = None
    events.put(("preview", token, which, req, data))


def run_find(events, token, src, fps, ctl):
    """runs loopfind.py in a subprocess and forwards its PROGRESS / LOOP lines as events."""
    try:
        proc = start_tracked(ctl, [config.PYTHON, "-I", "-u", LOOPFIND, src, repr(fps)], cwd=config.SCRIPTS,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                             errors="replace", bufsize=1, creationflags=config.NO_WINDOW)
        if proc is None:
            raise Cancelled()
        result, problem = None, "Loop finder stopped without a result."
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("PROGRESS "):
                events.put(("progress", token, int(line.split()[1])))
            elif line.startswith("LOOP "):
                _, a, b, seam = line.split()
                result = (int(a), int(b), float(seam))
            elif line.startswith("ERROR"):
                problem = line
        proc.wait()
        if ctl["cancelled"]:
            raise Cancelled()
        if result is None:
            events.put(("error", token, "The loop search did not finish; check that FFmpeg is installed.", problem))
        else:
            events.put(("loop", token, *result))
    except Cancelled:
        events.put(("idle", token, "Cancelled. The loop search was stopped; the markers were not moved."))
    except Exception as e:
        events.put(("error", token, "The loop search did not finish; check that FFmpeg is installed.", str(e)))
    finally:
        ctl["done"].set()


def make_gif(src_mp4, dest, fps, ctl):
    """Animated GIF from the rendered MP4. Palette pass for good colours; at most 30 fps and 480 px wide, because a
    full-size, full-rate GIF runs to tens of megabytes."""
    gif_fps = max(1, min(fps, 30))
    vf = (f"fps={gif_fps},scale='min(480,iw)':-2:flags=lanczos,split[a][b];"
          "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src_mp4, "-vf", vf, "-loop", "0", dest]
    proc = start_tracked(ctl, cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, encoding="utf-8",
                         errors="replace", creationflags=config.NO_WINDOW)
    if proc is None:
        raise Cancelled()
    _out, err = proc.communicate()
    if ctl["cancelled"]:
        raise Cancelled()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg could not make the GIF (exit code {proc.returncode}): {(err or '').strip()[-800:]}")


def run_job(events, token, cfg, ctl):
    """Worker thread: fetch the upscalers, run smoothgpu.py, then make the GIF if asked. Nothing reaches the chosen
    folder until the render has finished, so a cancel or a failure leaves no half-written file there."""
    tmp = None
    try:
        tmp = tempfile.mkdtemp(prefix="smoothgpu_")
        src = cfg["src"]
        keys = cfg["keys"]
        needed = keys + (["rife"] if cfg["interp"] else [])
        if needed:
            if models is None:
                raise RuntimeError("models.py was not found next to gui.py")

            def confirm(message):
                answer, asked = [False], threading.Event()
                events.put(("ask", token, message, answer, asked))
                asked.wait()
                return answer[0]

            events.put(("status", token, "Checking the AI model files..."))
            try:
                models.ensure_chain(needed, confirm)
            except RuntimeError as e:
                if str(e) == "download declined":
                    events.put(("idle", token, "Cancelled: the AI files were not downloaded, so nothing was rendered."))
                    return
                raise
        if cfg.get("lock"):
            try:
                from lockcam import lock_camera
            except ImportError as e:
                events.put(("log", token, f"Camera lock could not be loaded: {e}"))
                events.put(("idle", token, "Camera lock is not available. Nothing was rendered."))
                return
            locked = os.path.join(tmp, "locked.mp4")
            events.put(("status", token, "Locking the camera... 0%"))
            lock_camera(src, locked,
                        progress=lambda p: events.put(("status", token, f"Locking the camera... {p}%")))
            src = locked

        env = dict(os.environ, UPSCALE=",".join(keys) if keys else "none", OUT_FPS=cfg["fps"],
                   RES=cfg["res"],
                   ENCODES=cfg["depth"],
                   INTERPOLATE="1" if cfg["interp"] else "0")
        if cfg["kind"] == "gif":
            env["SRC_FPS"] = "30"
        sub = "loop" if cfg["loop"] else "linear"
        render_prefix = os.path.join(tmp, "render")
        cmd = [config.PYTHON, "-I", "-u", SMOOTHGPU, sub, src, render_prefix,
               str(cfg["start"]), str(cfg["end"])]
        events.put(("status", token, "Rendering..."))
        proc = start_tracked(ctl, cmd, cwd=config.SCRIPTS, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", bufsize=1,
                             creationflags=config.NO_WINDOW)
        if proc is None:
            raise Cancelled()
        tail = collections.deque(maxlen=8)
        for line in proc.stdout:
            line = line.rstrip()
            tail.append(line)
            events.put(("log", token, line))
        code = proc.wait()
        if ctl["cancelled"]:
            raise Cancelled()
        if code != 0:
            raise RenderFailed(code, tail)
        mp4 = render_prefix + ("_10bit.mp4" if cfg["depth"] == "10bit" else ".mp4")
        if cfg["fmt"] != "gif":
            dest = cfg["prefix"] + ".mp4"
            shutil.move(mp4, dest)
            events.put(("done", token, dest))
            return
        events.put(("status", token, "Making the GIF..."))
        gif_tmp = os.path.join(tmp, "out.gif")
        try:
            make_gif(mp4, gif_tmp, int(cfg["fps"]), ctl)
        except Cancelled:
            raise
        except Exception as e:
            kept = cfg["prefix"] + ".mp4"
            shutil.move(mp4, kept)
            events.put(("kept", token, kept, str(e)))
            return
        if ctl["cancelled"]:
            raise Cancelled()
        dest = cfg["prefix"] + ".gif"
        shutil.move(gif_tmp, dest)
        events.put(("done", token, dest))
    except Cancelled:
        events.put(("idle", token, "Cancelled. The partial render was deleted; nothing was saved."))
    except RenderFailed as e:
        events.put(("error", token, f"The render failed with exit code {e.code}. The Details box has the last messages.",
                    f"Render stopped with exit code {e.code}. Last output:\n" + "\n".join(e.tail)))
    except Exception as e:
        if ctl["cancelled"]:
            events.put(("idle", token, "Cancelled. The partial render was deleted; nothing was saved."))
        else:
            events.put(("error", token, str(e) or type(e).__name__, str(e) or repr(e)))
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        ctl["done"].set()
