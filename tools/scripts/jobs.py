"""Pure job-planning logic for smoothgpu: no GPU, no torch, no file I/O. Testable without a GPU.
numpy and cv2 are used only by the functions that need them (cv2 is imported lazily inside loop_jobs)."""
import bisect
import os
from fractions import Fraction

import numpy as np

ENV = os.environ.get
CURVE_S = [0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.85, 0.90]
CURVE_P = [0.00, 0.12, 0.17, 0.28, 0.39, 0.49, 0.59, 0.70, 0.81, 0.87, 1.00]
DUP_T, CAM_T, MAX_SPAN = 1.0, 3.0, 3


def remap(p):
    for x in range(1, len(CURVE_P)):
        if p <= CURVE_P[x]:
            f = (p - CURVE_P[x - 1]) / (CURVE_P[x] - CURVE_P[x - 1])
            return CURVE_S[x - 1] + f * (CURVE_S[x] - CURVE_S[x - 1])
    return CURVE_S[-1]


def out_size(w, h):
    """OUT_W + OUT_H if both given, else the source shape fitted inside the 16:9 RES box (even numbers)."""
    RES = int(ENV("RES", "1440"))
    if ENV("OUT_W") and ENV("OUT_H"):
        return int(ENV("OUT_W")), int(ENV("OUT_H"))
    k = min(RES * 16 / 9 / w, RES / h)
    return max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)


def build_unique(n, g0, diffs, cam, cuts, loop):
    """local indices of unique drawings (held + camera-only frames merged)."""
    uniq = [0]
    for x in range(1, n):
        g = g0 + x
        if x in cuts:
            uniq.append(x)
            continue
        if diffs[g - 1] < DUP_T:
            continue
        if cam[g - 1][1] < CAM_T and x - uniq[-1] < MAX_SPAN and (x + 1) not in cuts:
            continue
        uniq.append(x)
    if loop:
        uniq.append(n)
    return uniq


def dup_threshold(diffs, default=1.0):
    """Per-clip cutoff between held drawings (only compression noise changes) and real changes; DUP_T=<n> overrides.
    The default stays when it already sits in an empty stretch of the clip's frame differences. When it cuts through a
    cluster, the cutoff moves to the widest empty stretch between 0.5 and 4. Without a clear gap the default is kept."""
    if ENV("DUP_T"):
        return float(ENV("DUP_T"))
    v = np.sort(np.clip(np.asarray(diffs, float), 0.02, None))
    need = 1.3 if len(v) >= 200 else 1.5
    lo, hi = v[v < default], v[v >= default]
    if not len(lo) or not len(hi) or hi[0] / lo[-1] >= need:
        return default
    a, b = v[:-1], v[1:]
    mid = np.sqrt(a * b)
    ok = (mid >= 0.5) & (mid <= 4.0) & (b / a >= need)
    return float(mid[np.flatnonzero(ok)[np.argmax((b / a)[ok])]]) if ok.any() else default


def loop_jobs(frames, uniq, L, n_out, fps):
    """(a, b, s) per output frame for a seamless loop; optional steady-speed retiming."""
    jobs = []
    retime = float(ENV("RETIME", "1"))
    pause = max(float(ENV("RETIME_PAUSE", "0.3")) * float(fps), MAX_SPAN + 1)
    segs = []
    for q in range(len(uniq) - 1):
        a, b, d = uniq[q], uniq[q + 1], uniq[q + 1] - uniq[q]
        if d > pause:
            segs.append((a, None, d - MAX_SPAN))
            d = MAX_SPAN
        segs.append((a, b % L, d))
    mv = [i for i, s in enumerate(segs) if s[1] is not None]
    if retime > 0 and len(mv) > 1:
        import cv2
        small = [cv2.resize(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), (480, 270), interpolation=cv2.INTER_AREA) for f in frames]
        nseg = len(mv)
        mot = np.array([float(np.linalg.norm(cv2.calcOpticalFlowFarneback(
            small[segs[i][0]], small[segs[i][1]], None, 0.5, 4, 21, 4, 5, 1.1, 0), axis=2).mean()) for i in mv])
        if mot.mean() > 0:
            dur = np.array([segs[i][2] for i in mv], float)
            mot = np.maximum(mot, 0.05 * mot.mean())
            vel = mot / dur
            sig = float(ENV("RETIME_SIGMA", "2.0"))
            r = int(3 * sig)
            ker = np.exp(-0.5 * (np.arange(-r, r + 1) / sig) ** 2)
            ker /= ker.sum()
            vs = np.array([sum(ker[j + r] * vel[(q + j) % nseg] for j in range(-r, r + 1)) for q in range(nseg)])
            newd = (1 - retime) * dur + retime * (mot / vs)
            cap, total = float(ENV("RETIME_MAX", "2.0")), dur.sum()
            for _ in range(8):
                newd = np.clip(newd * total / newd.sum(), dur / cap, dur * cap)
            newd *= total / newd.sum()
            lens = np.array([s[2] for s in segs], float)
            lens[mv] = newd
            cum = np.concatenate([[0.0], np.cumsum(lens)])
            print(f"retime: speed variation {(vel.std()/vel.mean()):.2f} -> {((mot/newd).std()/(mot/newd).mean()):.2f}, "
                  f"biggest stretch {(newd/dur).max():.2f}x, squeeze {(dur/newd).max():.2f}x, pauses kept {len(segs) - nseg}", flush=True)
            for k in range(n_out):
                t = k * L / n_out
                i = min(int(np.searchsorted(cum, t, side="right") - 1), len(segs) - 1)
                a, b, _ = segs[i]
                s = (t - cum[i]) / lens[i]
                jobs.append((a, b, s) if b is not None and s > 1e-6 else (a, None, 0.0))
            return jobs
    for k in range(n_out):
        t = Fraction(k * L, n_out)
        ai = bisect.bisect_right(uniq, t) - 1
        a, b = uniq[ai], uniq[ai + 1]
        span = min(b - a, MAX_SPAN)
        s = float((t - (b - span)) / span)
        jobs.append((a, b % L, s) if s > 1e-6 else (a, None, 0.0))
    return jobs


def linear_jobs(uniq, cuts, n, step, k0, k1):
    jobs = []
    for k in range(k0, k1):
        t = k * step
        ai = bisect.bisect_right(uniq, t) - 1
        a = uniq[ai]
        b = uniq[ai + 1] if ai + 1 < len(uniq) else None
        if b is None or b in cuts:
            jobs.append((a, None, 0.0))
            continue
        span = min(b - a, MAX_SPAN)
        s = float((t - (b - span)) / span)
        jobs.append((a, b, s) if s > 1e-6 else (a, None, 0.0))
    return jobs


def passthrough_jobs(n):
    """Interpolation off: one job per source frame, in order. Every job holds a source frame (b is None), so RIFE
    never runs and the frame rate stays the source's."""
    return [(i, None, 0.0) for i in range(n)]
