"""All-GPU pipeline: decode -> PyTorch upscaler -> PyTorch RIFE 4.26-heavy -> streamed straight into the encoders.

usage:
  python -I smoothgpu.py loop   <src.mp4> <out_prefix> <start> <end>            seamless loop of source frames [start, end)
  python -I smoothgpu.py linear <src.mp4> <out_prefix> <start> <end> [cuts]     normal clip with audio, cuts = "242,698"
env:
  UPSCALE=animevideo | realesrgan_x4plus | none   INTERPOLATE=1 (0 = keep the source frames and frame rate)
  DEDUP=1 (default; 0 = keep every source frame, no held-frame or camera-pan merging)
  STATS=<folder with diffs.json + camres.json> (optional; computed from the clip when missing)
  OUT_FPS=240  RES=1440 (output height)  OUT_W= OUT_H= (exact size)
  N_OUT=<force loop frame count>
  RETIME=1 (default; RETIME=0 = original timing, +RETIME_SIGMA=2)   steady on-screen speed (loop mode)
    guards: RETIME_PAUSE=0.3 (holds longer than this many seconds keep their length), RETIME_MAX=2 (max stretch/squeeze)
  DUP_T=<n> held-frame cutoff (default: per source, see dup_threshold)   BLUR=2 motion blur by blending sub-frames (test)
  QUALITY=final (default, slow presets) | test (faster presets for experiments)
  ENCODES=10bit (default) | 8bit | both
outputs <out_prefix>.mp4 (8-bit H.264) and/or <out_prefix>_10bit.mp4 (10-bit HEVC + light deband)
"""
import atexit
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from fractions import Fraction

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jobs as _jobs
import models
from jobs import (remap, out_size, build_unique, dup_threshold, loop_jobs, linear_jobs, passthrough_jobs,
                  DUP_T)

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT = os.path.dirname(TOOLS)
sys.path.insert(0, os.path.join(TOOLS, "rife-torch"))

ENV = os.environ.get
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
OUT_FPS = int(ENV("OUT_FPS", "240"))
RES = int(ENV("RES", "1440"))
OUT_W = OUT_H = 0
BLUR = max(1, int(ENV("BLUR", "1")))
QUALITY = ENV("QUALITY", "final")
ENCODES = ENV("ENCODES", "10bit")
STATS = ENV("STATS", "")
DEV = torch.device("cuda")
INTERPOLATE = ENV("INTERPOLATE", "1") != "0"
DEDUP = ENV("DEDUP", "1") != "0"
PROGRESS = os.path.join(PROJECT, "work", "progress.json")


def report(name, stage, done, total, t_start):
    """Write the live progress that the window reads. A write problem never stops a render."""
    tmp = f"{PROGRESS}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(PROGRESS), exist_ok=True)
        el = time.time() - t_start
        eta = el / done * (total - done) if done else 0.0
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"name": name, "stage": stage, "done": done, "total": total, "elapsed": round(el, 1),
                       "eta": round(eta, 1), "time": time.time()}, f)
        os.replace(tmp, PROGRESS)
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def probe(src):
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate",
                        "-of", "json", src], capture_output=True, text=True, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe failed (exit {p.returncode}): {(p.stderr or '').strip()[:300]}")
    info = json.loads(p.stdout)["streams"][0]
    rate = info.get("avg_frame_rate") or ""
    if not rate or rate == "0/0":
        rate = info.get("r_frame_rate") or "30/1"
    if rate == "0/0":
        rate = "30/1"
    return int(info["width"]), int(info["height"]), Fraction(rate)


def decode(src, start, end, w, h):
    """source frames [start, end) as uint8 RGB numpy array (n, h, w, 3), BT.709 limited -> full RGB."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src, "-map", "0:v:0", "-fps_mode", "passthrough",
           "-vf", f"select='between(n\\,{start}\\,{end-1})',scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW)
    if p.returncode != 0:
        err = (p.stderr or b"").decode("utf-8", "replace").strip()[:400]
        raise RuntimeError(f"ffmpeg decode failed (exit {p.returncode}): {err}")
    raw = p.stdout
    n = len(raw) // (w * h * 3)
    if n != end - start:
        raise RuntimeError(f"decoded {n} frames, expected {end - start}: check the start and end frame numbers")
    return np.frombuffer(raw, np.uint8).reshape(n, h, w, 3)


def upscaler_path(key):
    if key not in models.BUILTIN:
        raise RuntimeError(f"unknown upscaler '{key}' (choose from: {', '.join(models.BUILTIN)}, none)")
    return str(models.model_path(key))


def load_net(path):
    from spandrel import ModelLoader
    import spandrel_extra_arches
    spandrel_extra_arches.install(ignore_duplicates=True)
    try:
        sd = models.read_weights(path)
    except models.ModelLoadError as e:
        raise RuntimeError(str(e)) from e
    for k in ("params_ema", "params", "state_dict", "model"):
        if isinstance(sd, dict) and k in sd and isinstance(sd[k], dict):
            sd = sd[k]
            break
    d = ModelLoader().load_from_state_dict(sd)
    half = bool(d.supports_half)
    net = d.model.eval().to(DEV)
    return (net.half() if half else net), d.scale, half


@torch.inference_mode()
def run_tiled(net, scale, half, x, tile=384, pad=24):
    """x (1,3,H,W) float on DEV -> (1,3,H*s,W*s); tiles big inputs to bound VRAM."""
    _, _, h, w = x.shape
    xin = x.half() if half else x.float()
    if h * w <= 1_000_000:
        return net(xin).float().clamp_(0, 1)
    out = torch.zeros(1, 3, h * scale, w * scale, device=DEV)
    for y0 in range(0, h, tile):
        for x0 in range(0, w, tile):
            ya, xa, yb, xb = max(0, y0 - pad), max(0, x0 - pad), min(h, y0 + tile + pad), min(w, x0 + tile + pad)
            r = net(xin[:, :, ya:yb, xa:xb]).float().clamp_(0, 1)
            th, tw = min(tile, h - y0) * scale, min(tile, w - x0) * scale
            oy, ox = (y0 - ya) * scale, (x0 - xa) * scale
            out[:, :, y0 * scale:y0 * scale + th, x0 * scale:x0 * scale + tw] = r[:, :, oy:oy + th, ox:ox + tw]
    return out


class Upscaler:
    def __init__(self, frames, out_h, out_w, cache=10):
        names = [s.strip() for s in ENV("UPSCALE", "animevideo").split(",") if s.strip() not in ("", "none")]
        self.chain = [load_net(upscaler_path(n)) for n in names]
        print("upscale chain:", " -> ".join(f"{n} x{c[1]}" for n, c in zip(names, self.chain)), flush=True)
        self.frames, self.size, self.cache, self.max = frames, (out_h, out_w), OrderedDict(), cache

    @torch.inference_mode()
    def get(self, i):
        if i in self.cache:
            self.cache.move_to_end(i)
            return self.cache[i]
        y = torch.from_numpy(np.array(self.frames[i])).to(DEV).permute(2, 0, 1)[None].float().div_(255)
        for net, scale, half in self.chain:
            y = run_tiled(net, scale, half, y)
        y = F.interpolate(y, size=self.size, mode="bicubic", antialias=True).clamp_(0, 1).half()
        self.cache[i] = y
        while len(self.cache) > self.max:
            self.cache.popitem(last=False)
        return y


def encoders(prefix, w, h, fps, audio=None):
    """start the requested ffmpeg encoders reading raw RGB24 from stdin."""
    fast = QUALITY == "test"
    raw_in = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-framerate", str(fps), "-i", "-"]
    aud_in, aud_map = ([], [])
    if audio:
        aud_in = ["-ss", f"{audio[1]:.4f}", "-t", f"{audio[2]:.4f}", "-i", audio[0]]
        aud_map = ["-map", "0:v:0", "-map", "1:a?", "-c:a", "aac", "-b:a", "192k"]
    tags = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-movflags", "+faststart"]
    procs = []
    if ENCODES in ("both", "8bit"):
        procs.append(subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *raw_in, *aud_in, *aud_map,
             "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
             "-c:v", "libx264", "-preset", "faster" if fast else "slow", "-crf", "15" if fast else "13",
             "-tune", "animation", "-profile:v", "high", *tags, prefix + ".mp4"],
            stdin=subprocess.PIPE, creationflags=NO_WINDOW))
    if ENCODES in ("both", "10bit"):
        use_x265 = ENV("ENCODER") == "x265" or (ENV("ENCODER") is None and min(w, h) < 256)
        procs.append(subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *raw_in, *aud_in, *aud_map,
             "-vf", "format=gbrp16le,deband=1thr=0.02:2thr=0.02:3thr=0.02:range=16:blur=1,"
                    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le",
             *(HEVC_X265 if use_x265 else HEVC_NVENC), *tags, prefix + "_10bit.mp4"],
            stdin=subprocess.PIPE, creationflags=NO_WINDOW))
    return procs


HEVC_NVENC = ["-c:v", "hevc_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", "15", "-b:v", "0", "-multipass", "2",
              "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32", "-bf", "3", "-b_ref_mode", "2",
              "-profile:v", "main10", "-pix_fmt", "p010le", "-tag:v", "hvc1"]
HEVC_X265 = ["-c:v", "libx265", "-preset", "slow", "-crf", "14", "-tune", "animation", "-tag:v", "hvc1",
             "-x265-params", "log-level=error"]


def write_stats(src, out_dir):
    """Write diffs.json (frame-to-frame change) and camres.json (change left after a camera-move fit) into out_dir."""
    import cv2
    w, h, _ = probe(src)
    W, H, M = 640, 360, 24
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6)
    diffs, cam = [], []
    g_prev = prev = None
    dec = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src, "-map", "0:v:0",
                            "-fps_mode", "passthrough", "-vf", "scale=in_color_matrix=bt709:in_range=tv,format=gray",
                            "-f", "rawvideo", "-pix_fmt", "gray", "-"], stdout=subprocess.PIPE, bufsize=w * h * 4,
                           creationflags=NO_WINDOW)
    try:
        while True:
            buf = dec.stdout.read(w * h)
            if len(buf) < w * h:
                break
            g = np.frombuffer(buf, np.uint8).reshape(h, w)
            cur = cv2.resize(g, (W, H), interpolation=cv2.INTER_AREA).astype(np.float32)
            if g_prev is not None:
                diffs.append(float(np.abs(g.astype(np.float32) - g_prev.astype(np.float32)).mean()))
                raw_d = float(np.abs(cur - prev)[M:-M, M:-M].mean())
                try:
                    _, warp = cv2.findTransformECC(prev, cur, np.eye(2, 3, dtype=np.float32), cv2.MOTION_AFFINE, crit,
                                                   None, 5)
                    aligned = cv2.warpAffine(cur, warp, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
                    res = float(np.abs(aligned - prev)[M:-M, M:-M].mean())
                    zoom = float(np.sqrt(abs(np.linalg.det(warp[:, :2]))))
                except cv2.error:
                    res, zoom = raw_d, 1.0
                cam.append([round(raw_d, 3), round(res, 3), round(zoom, 4)])
            g_prev, prev = g, cur
    finally:
        if dec.poll() is None:
            dec.kill()
        if dec.stdout and not dec.stdout.closed:
            dec.stdout.close()
        dec.wait()
    with open(os.path.join(out_dir, "diffs.json"), "w") as f:
        json.dump(diffs, f)
    with open(os.path.join(out_dir, "camres.json"), "w") as f:
        json.dump(cam, f)


def frame_stats(src, interpolate):
    """(diffs, cam) for the clip, or (None, None) when no interpolation is done (pass-through reads no statistics).
    Uses the STATS folder when it holds both files. Otherwise the numbers are computed into a temporary folder that is
    removed when the process exits; a STATS folder is never written to."""
    if not interpolate:
        return None, None
    names = ("diffs.json", "camres.json")
    if STATS and all(os.path.isfile(os.path.join(STATS, nm)) for nm in names):
        folder = STATS
    else:
        print("Analysing the clip for frame changes...", flush=True)
        folder = tempfile.mkdtemp(prefix="smoothgpu_stats_")
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        write_stats(src, folder)
    with open(os.path.join(folder, "diffs.json")) as f:
        diffs = json.load(f)
    with open(os.path.join(folder, "camres.json")) as f:
        cam = json.load(f)
    return diffs, cam


def main():
    if len(sys.argv) < 6 or sys.argv[1] not in ("loop", "linear"):
        print(__doc__)
        sys.exit(2)
    mode, src, prefix, start, end = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
    if start < 0 or end <= start:
        raise ValueError(f"invalid frame range [{start}, {end})")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available: LIU requires an NVIDIA GPU and a CUDA build of PyTorch.")
    os.makedirs(os.path.dirname(prefix) or ".", exist_ok=True)
    cuts_g = [int(c) for c in (sys.argv[6] if len(sys.argv) > 6 else "").split(",") if c]
    t0 = time.time()
    report(os.path.basename(prefix), "starting (decoding + loading models)", 0, 0, t0)
    global OUT_W, OUT_H, DUP_T, OUT_FPS
    w, h, fps = probe(src)
    OUT_W, OUT_H = out_size(w, h)
    if ENV("SRC_FPS"):
        fps = Fraction(ENV("SRC_FPS")).limit_denominator(1001)
    if not INTERPOLATE:
        OUT_FPS = fps
    frames = decode(src, start, end, w, h)
    n = len(frames)
    t_dec = time.time() - t0
    cuts = {c - start for c in cuts_g if start < c < end}
    diffs, cam = frame_stats(src, INTERPOLATE and DEDUP)
    if INTERPOLATE and DEDUP:
        DUP_T = _jobs.DUP_T = dup_threshold(diffs)
        uniq = build_unique(n, start, diffs, cam, cuts, mode == "loop")
    elif INTERPOLATE:
        uniq = list(range(n)) + ([n] if mode == "loop" else [])
    else:
        uniq = None
    aud_src = ENV("AUDIO_SRC") or src
    aud_start = float(ENV("AUDIO_START")) if ENV("AUDIO_START") else float(start / fps)
    if not INTERPOLATE:
        jobs = passthrough_jobs(n)
        audio = (aud_src, aud_start, float(len(jobs) / OUT_FPS))
    elif mode == "loop":
        n_out = int(ENV("N_OUT")) if ENV("N_OUT") else round(n * OUT_FPS / fps)
        jobs = loop_jobs(frames, uniq, n, n_out * BLUR, fps)
        audio = None
    else:
        step = fps / OUT_FPS
        jobs = linear_jobs(uniq, cuts, n, step / BLUR, 0, math.ceil(n / step) * BLUR)
        audio = (aud_src, aud_start, len(jobs) / BLUR / OUT_FPS)
    if not INTERPOLATE:
        stats_txt = "pass-through, no frame statistics"
    elif DEDUP:
        stats_txt = f"{len(uniq) - (mode == 'loop')} unique drawings, held-frame cutoff {DUP_T:.2f}"
    else:
        stats_txt = "dedup off, all source frames kept"
    print(f"{mode}: {n} source frames ({stats_txt}), "
          f"{len(jobs) // BLUR} output frames @ {OUT_FPS} fps{f' (blend of {BLUR})' if BLUR > 1 else ''}, {OUT_W}x{OUT_H}, "
          f"quality={QUALITY}  [decode {t_dec:.1f}s]", flush=True)

    up = Upscaler(frames, OUT_H, OUT_W)
    rife = None
    if INTERPOLATE:
        from rifetorch.engine import RIFE
        rife = RIFE("4.26.heavy", cache_frames=8)
    procs = encoders(prefix, OUT_W, OUT_H, OUT_FPS, audio)
    qs = [queue.Queue(maxsize=16) for _ in procs]
    encoder_failed = threading.Event()

    def feeder(p, q):
        broken = False
        while True:
            b = q.get()
            if b is None:
                break
            if broken:
                continue
            try:
                p.stdin.write(b)
            except (BrokenPipeError, OSError):
                broken = True
                encoder_failed.set()
        try:
            p.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    threads = [threading.Thread(target=feeder, args=(p, q), daemon=True) for p, q in zip(procs, qs)]
    for th in threads:
        th.start()

    lum = torch.tensor([0.2126, 0.7152, 0.0722], device=DEV).view(1, 3, 1, 1)
    bad = 0
    t1 = time.time()
    last_report = 0.0
    sent_done = False
    try:
        report(os.path.basename(prefix), "rendering", 0, len(jobs), t1)
        with torch.inference_mode():
            for k, (a, b, s) in enumerate(jobs):
                if encoder_failed.is_set():
                    break
                if time.time() - last_report > 0.5:
                    report(os.path.basename(prefix), "rendering", k, len(jobs), t1)
                    last_report = time.time()
                if b is None:
                    y = up.get(a)
                else:
                    y = rife.interpolate_t(a, up.get(a), b, up.get(b), remap(s))
                    yl = (y.float() * lum).sum(1)
                    if float(yl.max() - yl.min()) < 6 / 255:
                        bad += 1
                        y = rife.interpolate_t(a, up.get(a), b, up.get(b), min(max(remap(s), 0.1), 0.9))
                if BLUR > 1:
                    lin = y.float().pow(2.2)
                    acc = lin if k % BLUR == 0 else acc + lin
                    if (k + 1) % BLUR:
                        continue
                    y = (acc / BLUR).pow(1 / 2.2)
                frame = (y[0].float().permute(1, 2, 0) * 255).round_().to(torch.uint8).cpu().numpy().tobytes()
                for q in qs:
                    q.put(frame)
                if (k + 1) % 250 == 0:
                    print(f"  {k+1}/{len(jobs)}  {time.time()-t1:.0f}s", flush=True)
        t_gpu = time.time() - t1
        report(os.path.basename(prefix), "finishing encodes", len(jobs), len(jobs), t1)
        for q in qs:
            q.put(None)
        sent_done = True
        for th in threads:
            th.join()
        for p in procs:
            if p.wait() != 0:
                report(os.path.basename(prefix), "FAILED (encoder)", len(jobs), len(jobs), t1)
                raise RuntimeError("encoder failed")
    finally:
        if not sent_done:
            for q in qs:
                while not q.empty():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break
                q.put(None)
            for th in threads:
                th.join(timeout=5)
            for p in procs:
                if p.poll() is None:
                    p.kill()
                p.wait()
    t_all = time.time() - t0
    report(os.path.basename(prefix), "done", len(jobs), len(jobs), t1)
    print(f"DONE: {len(jobs) // BLUR} frames | GPU stage {t_gpu:.1f}s (incl. waiting for encoders) | total {t_all:.1f}s | "
          f"flat-frame retries {bad} | VRAM peak {torch.cuda.max_memory_allocated()/1e9:.2f} GB", flush=True)
    for suf in ([".mp4"] if ENCODES in ("both", "8bit") else []) + (["_10bit.mp4"] if ENCODES in ("both", "10bit") else []):
        print("  ->", prefix + suf, flush=True)


if __name__ == "__main__":
    main()
