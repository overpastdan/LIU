"""Single-frame preview images for the window (standard library only). Every function returns PPM bytes or None."""
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _grab(src, time_s, vf):
    """One frame at time_s, filtered by vf, as PPM bytes. None when ffmpeg fails or returns no picture."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, float(time_s)):.3f}", "-i", src,
           "-frames:v", "1", "-vf", vf, "-f", "image2pipe", "-vcodec", "ppm", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0 or not result.stdout.startswith(b"P6"):
        return None
    return result.stdout


def frame_ppm(src, time_s, width=480):
    """The frame at time_s, scaled to width pixels wide (the height keeps the aspect ratio)."""
    return _grab(src, time_s, f"scale={max(16, int(width))}:-2")


def frame_ppm_square(src, time_s, size=260):
    """The frame at time_s, cropped to fill a size x size square (no empty bars)."""
    s = max(16, int(size))
    return _grab(src, time_s, f"scale={s}:{s}:force_original_aspect_ratio=increase,crop={s}:{s}")


def frame_time(frame, fps):
    """Time in seconds of a frame index at fps (fps > 0)."""
    return frame / fps
