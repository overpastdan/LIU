"""Find the best seamless loops in a video or GIF, with progress reporting.

For every loop length between lo_s and hi_s seconds, compare each frame with the frame that many steps later, and keep
the pairs that change least. Works on 160x90 grey frames to stay fast. Without lo_s/hi_s the range adapts to the clip:
up to 7 s long, but never longer than the clip, so short GIFs get loops too.

A candidate must also move: its motion (mean grey change between consecutive frames inside the loop, wrap pair
included) must be at least MIN_MOTION, otherwise a frozen frame would win with a seam of zero.

usage (command line, prints progress as "PROGRESS <percent>" lines, then "LOOP <start> <end> <seam>" for the best
candidate and one "CAND <start> <end> <seam> <motion>" line per extra candidate):
  python -I loopfind.py <src> <fps> [lo_s hi_s]
  fps is the frame rate to assume (e.g. 30 for GIFs; for video pass the real rate, e.g. 29.97 = 30000/1001)
"""
import subprocess
import sys

import numpy as np

SMALL_W, SMALL_H = 160, 90
CHUNK = 512
MIN_MOTION = 0.5
MIN_GAP = 8
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def load_gray(src):
    """all frames of src as uint8 array (n, SMALL_H, SMALL_W)."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src, "-map", "0:v:0", "-fps_mode", "passthrough",
           "-vf", f"scale={SMALL_W}:{SMALL_H}:flags=area,format=gray", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    raw = subprocess.run(cmd, check=True, capture_output=True, creationflags=NO_WINDOW).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SMALL_H, SMALL_W)


def _consecutive_diffs(frames):
    """d[i] = mean grey change between frame i and frame i+1 (length n-1)."""
    n = len(frames)
    d = np.empty(max(0, n - 1), np.float64)
    for s in range(0, n - 1, CHUNK):
        e = min(n - 1, s + CHUNK)
        d[s:e] = np.abs(frames[s + 1:e + 1].astype(np.int16) - frames[s:e].astype(np.int16)).mean(axis=(1, 2))
    return d


def length_range(n, fps):
    """(lo_s, hi_s) loop lengths for a clip of n frames: 3.5 to 7 s, shrunk to fit clips shorter than that."""
    hi = min(7.0, (n - 1) / fps)
    return min(3.5, hi * 0.5), hi


def find_top(frames, fps, lo_s=None, hi_s=None, k=5, progress=lambda pct: None):
    """Up to k candidates as (start, end, seam, motion), best seam first, with starts at least MIN_GAP frames apart.
    end is exclusive. seam = mean grey change between frame end-1 and frame start (lower is smoother); motion = mean
    grey change over the loop's L consecutive pairs (wrap pair included). Candidates with motion < MIN_MOTION are
    dropped. Returns [] if the clip is too short or nothing passes."""
    n = len(frames)
    if n < 2 or fps <= 0:
        return []
    if lo_s is None or hi_s is None:
        lo_s, hi_s = length_range(n, fps)
    lengths = range(max(2, int(lo_s * fps)), min(n - 1, int(hi_s * fps)) + 1)
    if not lengths or k < 1:
        return []
    d = _consecutive_diffs(frames)
    C = np.concatenate(([0.0], np.cumsum(d)))
    pool = []
    for idx, L in enumerate(lengths):
        m = n - L
        seam = np.empty(m, np.float64)
        for a0 in range(0, m, CHUNK):
            a1 = min(m, a0 + CHUNK)
            seam[a0:a1] = np.abs(frames[a0:a1].astype(np.int16) - frames[a0 + L:a1 + L].astype(np.int16)).mean(axis=(1, 2))
        motion = (C[L - 1:L - 1 + m] - C[:m] + seam) / L
        ok = np.flatnonzero(motion >= MIN_MOTION)
        ok = ok[np.argsort(seam[ok], kind="stable")]
        taken = []
        for a in ok:
            a = int(a)
            if all(abs(a - t) >= MIN_GAP for t in taken):
                taken.append(a)
                if len(taken) == k:
                    break
        pool += [(float(seam[a]), a, a + L, float(motion[a])) for a in taken]
        progress(int(100 * (idx + 1) / len(lengths)))
    chosen = []
    for seam_v, a, b, mo in sorted(pool, key=lambda c: (c[0], c[1])):
        if all(abs(a - c[1]) >= MIN_GAP for c in chosen):
            chosen.append((a, b, seam_v, mo))
            if len(chosen) == k:
                break
    return chosen


def find_loop(frames, fps, lo_s=None, hi_s=None, progress=lambda pct: None):
    """(start, end, seam) of the best candidate (see find_top), end exclusive. Returns None if nothing passes."""
    top = find_top(frames, fps, lo_s, hi_s, k=1, progress=progress)
    if not top:
        return None
    a, b, seam, _ = top[0]
    return a, b, seam


def main():
    if len(sys.argv) < 3:
        print("usage: python -E -P loopfind.py <src> <fps> [lo_s hi_s]", file=sys.stderr)
        sys.exit(2)
    src, fps = sys.argv[1], float(sys.argv[2])
    lo_s = float(sys.argv[3]) if len(sys.argv) > 4 else None
    hi_s = float(sys.argv[4]) if len(sys.argv) > 4 else None
    frames = load_gray(src)
    last = [-1]

    def progress(pct):
        if pct != last[0]:
            last[0] = pct
            print(f"PROGRESS {pct}", flush=True)

    res = find_top(frames, fps, lo_s, hi_s, k=5, progress=progress)
    if not res:
        print("ERROR no loop found (clip too short or no candidate moves enough)", flush=True)
        sys.exit(1)
    a, b, seam, _ = res[0]
    print(f"LOOP {a} {b} {seam:.3f}", flush=True)
    for a, b, seam, mo in res[1:]:
        print(f"CAND {a} {b} {seam:.3f} {mo:.3f}", flush=True)


if __name__ == "__main__":
    main()
