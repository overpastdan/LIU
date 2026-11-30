"""Lock the camera: frame-to-frame shift + rotation + zoom from tracked points (RANSAC keeps the biggest group moving
together = the background, ignores the moving subject), chained into "where is frame 0's view inside frame i", then
one constant zoom-in hides the borders. For a loop the chain also measures last -> first frame and spreads the
leftover drift evenly, so the loop stays seamless.

Library use (no window, no prints):
    lock_camera(src, dst, roi=None, progress=None)
    roi = (x, y, w, h) in the source's pixel coordinates: the only area used for tracking (the background).
    progress = optional callback called with an int percent 0-100.

CLI use: python -I lockcam.py <in.mp4> <out.mp4>
    Opens the frame picker first: drag a box over background that should stay still (not the subject), Enter.
Stops without writing when the fit is clearly wrong (loop doesn't close, or the crop would exceed 1.5x).
"""
import os
import subprocess
import sys
import tempfile

import cv2
import numpy as np

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BORDER = 0.10


def default_roi(W, H):
    """Default tracking box when no roi is given: the full frame minus a 10 % border on every side.
    This is a default choice, not a statement about what is in the frame."""
    x, y = round(W * BORDER), round(H * BORDER)
    return x, y, W - 2 * x, H - 2 * y


def _err_text(f):
    f.seek(0)
    return f.read().decode("utf-8", "replace").strip()[:300]


def _run(args):
    """Run ffprobe/ffmpeg to completion and return its stdout. Failure -> RuntimeError with the tool's stderr."""
    with tempfile.TemporaryFile() as err:
        try:
            p = subprocess.run(args, stdout=subprocess.PIPE, stderr=err, creationflags=NO_WINDOW)
        except FileNotFoundError:
            raise RuntimeError(f"{args[0]} not found on PATH") from None
        if p.returncode != 0:
            raise RuntimeError(f"{args[0]} failed (exit {p.returncode}): {_err_text(err)}")
        return p.stdout


def _probe(src):
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,avg_frame_rate",
                "-of", "csv=p=0", src]).decode("utf-8", "replace").strip().split(",")
    return int(out[0]), int(out[1]), out[2]


def _small_frames(path, w, h, first_only=False):
    """Every frame (or only the first) scaled to w x h, gray, as float32 array (n, h, w)."""
    args = ["ffmpeg", "-loglevel", "error", "-i", path]
    if first_only:
        args += ["-frames:v", "1"]
    args += ["-vf", f"scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    raw = _run(args)
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.float32)


def _fit_all(S, mask, k, progress, loop=True):
    """C[i] (3x3, small-frame pixels): frame-0 coords -> frame-i coords, drift-corrected so C[n] = identity.
    Also returns the loop closure (zoom, shift in source px) measured before the drift correction."""
    from scipy.linalg import expm, logm
    S = S.astype(np.uint8)
    n, C, out = len(S), np.eye(3), [np.eye(3)]
    for i in range(1, n + 1 if loop else n):
        a, b = S[i - 1], S[i % n]
        pa = cv2.goodFeaturesToTrack(a, 800, 0.01, 8, mask=mask)
        if pa is None:
            pa = np.zeros((0, 1, 2), np.float32)
        pb, st, _ = cv2.calcOpticalFlowPyrLK(a, b, pa, None, winSize=(21, 21), maxLevel=3)
        ok = st[:, 0] == 1
        m = None
        if ok.sum() >= 3:
            m, _ = cv2.estimateAffinePartial2D(pa[ok], pb[ok], method=cv2.RANSAC, ransacReprojThreshold=1.0)
        if m is None:
            m = np.eye(2, 3)
        C = np.vstack([m, [0, 0, 1]]) @ C
        out.append(C)
        if progress and loop:
            progress(int(40 * i / n))
    if not loop:
        return out, None
    closure = (np.sqrt(abs(np.linalg.det(out[n][:2, :2]))), np.hypot(*out[n][:2, 2]) * k)
    L = np.real(logm(out[n]))
    return [np.real(expm(-(i / n) * L)) @ out[i] for i in range(n)], closure


def lock_camera(src, dst, roi=None, progress=None):
    """Write a camera-locked copy of src to dst. src is never modified.
    roi: (x, y, w, h) in source pixels, the area used for tracking; None = default_roi (frame minus 10 % border).
    progress: optional callable(int percent 0-100).
    Raises FileNotFoundError (src missing), FileExistsError (dst exists), ValueError (bad roi or dst == src),
    RuntimeError (ffmpeg/ffprobe failure, or the fit is unreliable: message starts with 'STOP:')."""
    if not os.path.isfile(src):
        raise FileNotFoundError(f"source video not found: {src}")
    if os.path.abspath(src) == os.path.abspath(dst):
        raise ValueError("dst must differ from src: the source is never overwritten")
    if os.path.exists(dst):
        raise FileExistsError(f"output already exists, not overwriting: {dst}")
    report = progress or (lambda p: None)

    W, H, fps = _probe(src)
    if roi is None:
        roi = default_roi(W, H)
    rx, ry, rw, rh = roi
    if rw <= 0 or rh <= 0 or rx < 0 or ry < 0 or rx + rw > W or ry + rh > H:
        raise ValueError(f"roi {roi} is outside the {W}x{H} frame")

    w = min(960, W)
    h = round(w * H / W)
    k = W / w
    S = _small_frames(src, w, h)
    if len(S) < 2:
        raise RuntimeError("video has fewer than 2 frames")
    mask = np.zeros((h, w), np.uint8)
    mask[round(ry / k):round((ry + rh) / k), round(rx / k):round((rx + rw) / k)] = 255
    if not mask.any():
        raise ValueError(f"roi {roi} is too small for the tracking resolution")

    report(0)
    warps, closure = _fit_all(S, mask, k, report, loop=True)
    if closure:
        if abs(np.log(closure[0])) > 0.05 or closure[1] > 0.1 * W:
            raise RuntimeError("STOP: tracking is unreliable (the loop doesn't close) - try a roi over a still background area")

    Kk = np.diag([k, k, 1.0])
    full = [Kk @ m @ np.linalg.inv(Kk) for m in warps]
    c = np.array([W / 2, H / 2])
    corners = np.array([[0, 0], [W - 1, 0], [0, H - 1], [W - 1, H - 1]], float)

    def zoom_map(z):
        return np.array([[1 / z, 0, c[0] - c[0] / z], [0, 1 / z, c[1] - c[1] / z], [0, 0, 1]])

    def fits(z):
        for M in full:
            p = (M @ zoom_map(z) @ np.c_[corners, np.ones(4)].T)[:2].T
            if (p < 0).any() or (p[:, 0] > W - 1).any() or (p[:, 1] > H - 1).any():
                return False
        return True

    lo, hi = 1.0, 2.0
    for _ in range(30):
        lo, hi = (lo, (lo + hi) / 2) if fits((lo + hi) / 2) else ((lo + hi) / 2, hi)
    z = hi
    if z > 1.5:
        raise RuntimeError(f"STOP: would need a {z:.2f}x crop - the fit is wrong or the camera moves too much; try a different roi")

    dec_err, enc_err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    dec = enc = None
    ok = False
    try:
        dec = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", src, "-vf",
                                "scale=in_color_matrix=bt709:in_range=tv,format=rgb48le", "-f", "rawvideo", "-"],
                               stdout=subprocess.PIPE, stderr=dec_err, creationflags=NO_WINDOW)
        if min(W, H) < 256:
            codec = ["-c:v", "libx265", "-preset", "medium", "-crf", "15"]
        else:
            codec = ["-c:v", "hevc_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", "15"]
        enc = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{W}x{H}",
                                "-r", fps, "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=p010le",
                                *codec,
                                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                                "-tag:v", "hvc1", dst],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=enc_err, creationflags=NO_WINDOW)
        size = W * H * 6
        try:
            for i, M in enumerate(full):
                buf = dec.stdout.read(size)
                if len(buf) != size:
                    raise RuntimeError(f"ffmpeg decode ended early: {_err_text(dec_err)}")
                img = np.frombuffer(buf, np.uint16).reshape(H, W, 3)
                A = (M @ zoom_map(z))[:2]
                enc.stdin.write(cv2.warpAffine(img, A, (W, H), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
                                               borderMode=cv2.BORDER_REPLICATE).tobytes())
                report(40 + int(60 * (i + 1) / len(full)) if i + 1 < len(full) else 99)
            enc.stdin.close()
        except (BrokenPipeError, OSError):
            raise RuntimeError(f"ffmpeg encode failed: {_err_text(enc_err)}") from None
        if enc.wait() != 0:
            raise RuntimeError(f"ffmpeg encode failed (exit {enc.returncode}): {_err_text(enc_err)}")
        dec.wait()
        ok = True
        report(100)
    finally:
        for p in (dec, enc):
            if p is not None:
                if p.poll() is None:
                    p.kill()
                p.wait()
                for pipe in (p.stdin, p.stdout):
                    if pipe and not pipe.closed:
                        pipe.close()
        dec_err.close()
        enc_err.close()
        if not ok and os.path.exists(dst):
            os.remove(dst)


def _pick_roi(src):
    """Show the first frame and let the user drag a box. Returns (x, y, w, h) in source pixels, or None."""
    W, H, _ = _probe(src)
    w = min(960, W)
    h = round(w * H / W)
    k = W / w
    f = _small_frames(src, w, h, first_only=True)[0].astype(np.uint8)
    v = min(1.0, 900 / max(w, h))
    x, y, bw, bh = cv2.selectROI("drag a box over background that should stay still, then Enter",
                                 cv2.resize(f, (round(w * v), round(h * v))), showCrosshair=False)
    cv2.destroyAllWindows()
    if bw == 0 or bh == 0:
        return None
    rx, ry = round(x / v * k), round(y / v * k)
    rw, rh = min(W - rx, round(bw / v * k)), min(H - ry, round(bh / v * k))
    return rx, ry, rw, rh


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -I lockcam.py <in.mp4> <out.mp4>")
    src, dst = sys.argv[1], sys.argv[2]
    if not os.path.isfile(src):
        sys.exit(f"source video not found: {src}")
    if os.path.exists(dst):
        sys.exit(f"output already exists, not overwriting: {dst}")
    try:
        roi = _pick_roi(src)
        if roi is None:
            sys.exit("no box drawn, nothing done")
        print(f"tracking only inside box {roi[0]},{roi[1]} {roi[2]}x{roi[3]}", flush=True)
        shown = [-10]

        def cli_progress(p):
            if p >= shown[0] + 10 or p == 100:
                shown[0] = p
                print(f"progress {p}%", flush=True)

        lock_camera(src, dst, roi=roi, progress=cli_progress)
    except (RuntimeError, ValueError, FileNotFoundError, FileExistsError) as e:
        sys.exit(str(e))
    print(f"written {dst}", flush=True)
