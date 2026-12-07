"""Scene cut detection.  Pure numpy, no ``bpy``.

Each frame (small luma + chroma image) is summarised by a joint histogram of
luma and two chroma channels plus a coarse thumbnail.  A cut is a frame whose
difference to the previous frame is

* large in absolute terms (``threshold``), and
* much larger than the typical frame-to-frame change around it (adaptive:
  ``ratio`` x the median of the neighbouring differences),

so fast camera moves and flashes inside one shot are not taken as cuts.
Shots shorter than ``min_shot`` frames are merged into the previous one.

Gradual transitions (``transitions``):

* **Dissolves** - a run of frames that each change a little (more than the
  usual frame-to-frame change) and that together go from one picture to a
  different one, where every frame in between is a mix of the first and the
  last (checked on a small colour thumbnail; a camera move or a lighting change
  is not a mix of two different pictures and is rejected).  The shot boundary
  is the middle of the dissolve.
  Short dissolves (3 - 7 frames) that the hard-cut detector took for a cut
  are recognised the same way, with stricter limits (every frame in between
  must be a real mix, not one picture or the other).
* **Fades** - runs of black (or white) frames between two shots: the boundary
  is the middle of the black.  Fades at the very start / end of the video do
  not split anything.
* **Wipes** - the new picture replaces the old one area by area: in every
  frame in between, each part of the thumbnail looks like either the old or the
  new picture (not a mix), each part switches once, and the switch times are
  ordered in space (a straight edge moving across, or an iris growing from a
  point).  The boundary is the frame where half the picture has switched.
"""
from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

import numpy as np

BINS = 16


def frame_signature(rgb: np.ndarray) -> np.ndarray:
    """(H, W, 3) float 0..1 -> signature vector."""
    c = np.clip(np.asarray(rgb, np.float32)[..., :3], 0, 1)
    y = c[..., 0] * 0.2126 + c[..., 1] * 0.7152 + c[..., 2] * 0.0722
    cb = np.clip((c[..., 2] - y) / 1.8556 + 0.5, 0, 1)
    cr = np.clip((c[..., 0] - y) / 1.5748 + 0.5, 0, 1)
    hist = []
    for ch in (y, cb, cr):
        hh, _e = np.histogram(ch, bins=BINS, range=(0.0, 1.0))
        hist.append(hh / max(1, ch.size))
    h, w = y.shape
    gy, gx = max(1, h // 6), max(1, w // 8)
    thumb = y[: gy * 6, : gx * 8].reshape(6, gy, 8, gx).mean(axis=(1, 3)).ravel()
    ty, tx = max(1, h // TH), max(1, w // TW)
    col = c[: ty * TH, : tx * TW].reshape(TH, ty, TW, tx, 3).mean(axis=(1, 3)).ravel()
    return np.concatenate(hist + [thumb, col]).astype(np.float32)


TH, TW = 12, 16                 # colour thumbnail used for dissolve / fade checks
_N_HIST, _N_LUMA = 3 * BINS, 48


def colour_thumb(sig: np.ndarray) -> np.ndarray:
    return sig[_N_HIST + _N_LUMA:]


def difference(a: np.ndarray, b: np.ndarray) -> float:
    n = 3 * BINS
    hist = 0.5 * float(np.abs(a[:n] - b[:n]).sum()) / 3.0          # 0..1
    thumb = float(np.abs(a[n:n + _N_LUMA] - b[n:n + _N_LUMA]).mean())   # 0..1
    return 0.5 * hist + 0.5 * min(1.0, thumb * 4.0)


def _structure(signatures: Sequence[np.ndarray]) -> np.ndarray:
    """Zero-mean, unit-norm luma of every colour thumbnail (brightness-independent layout)."""
    T = np.stack([colour_thumb(s_) for s_ in signatures]).astype(np.float64)
    L = T.reshape(len(T), -1, 3) @ np.array([0.2126, 0.7152, 0.0722])
    L = L - L.mean(axis=1, keepdims=True)
    nrm = np.sqrt((L * L).sum(axis=1, keepdims=True))
    return np.where(nrm > 1e-4, L / np.maximum(nrm, 1e-9), 0.0)


def returns(S: np.ndarray, sigs, first: int, last: int, before: int = 4, after: int = 8,
            limit: float = 0.8, colour: float = 0.15) -> bool:
    """True when the picture after frames first..last is the picture from before them again
    (a flash, a light flicker, an explosion or a VFX effect inside one shot - not a new shot):
    the same layout (``S`` from ``_structure``) and the same colours (signature difference)."""
    n = len(S)
    a0, b1 = max(0, first - before), min(n, last + 1 + after)
    if a0 >= first or last + 1 >= b1:
        return False
    sim = S[a0:first] @ S[last + 1:b1].T
    for i, j in zip(*np.nonzero(sim > limit)):
        if difference(sigs[a0 + i], sigs[last + 1 + j]) < colour:
            return True
    return False


def detect(signatures: Sequence[np.ndarray], threshold: float = 0.25, ratio: float = 3.0, min_shot: int = 6,
           window: int = 12) -> List[int]:
    """Frame indices where a new shot starts (always includes 0).

    A frame is a cut when its change is large in absolute terms and much larger than the
    usual change around it - or, between two shots of similar colours, at least half the
    absolute threshold but twice as far above the usual change.  A change after which the
    picture comes back (a flash, flicker, an effect inside the shot) is not a cut."""
    n = len(signatures)
    if n == 0:
        return []
    d = np.zeros(n, np.float64)
    for i in range(1, n):
        d[i] = difference(signatures[i - 1], signatures[i])
    S = _structure(signatures)
    cuts = [0]
    for i in range(1, n):
        lo, hi = max(1, i - window), min(n, i + window + 1)
        neigh = np.concatenate([d[lo:i], d[i + 1:hi]])
        base = float(np.median(neigh)) if neigh.size else 0.0
        strong = d[i] >= threshold and d[i] >= ratio * max(base, 0.01)
        similar_shots = d[i] >= 0.5 * threshold and d[i] >= 2.0 * ratio * max(base, 0.01)
        if (strong or similar_shots) and not returns(S, signatures, i, i):
            if i - cuts[-1] >= min_shot:
                cuts.append(i)
            elif d[i] > d[cuts[-1]] and cuts[-1] != 0:
                cuts[-1] = i   # two candidates close together: keep the stronger
    return cuts


# ---------------------------------------------------------------------------
# gradual transitions
# ---------------------------------------------------------------------------
def _zncc(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    na, nb = float(np.sqrt((a * a).sum())), float(np.sqrt((b * b).sum()))
    if na < 1e-4 or nb < 1e-4:
        return 0.0          # a flat picture (black / white) shares no content
    return float((a * b).sum() / (na * nb))


def _mix_score(T: np.ndarray, s: int, e: int, strict: bool = False):
    """How well frames s..e read as a mix going from picture T[s] to a different picture T[e]:
    (mean residual relative to the change, alphas) or None if it is not such a mix."""
    a, b = T[s], T[e]
    d = b - a
    dd = float((d * d).sum())
    if dd < 1e-6 or e - s < 2:
        return None
    luma = lambda t: t.reshape(-1, 3) @ np.array([0.2126, 0.7152, 0.0722])
    if _zncc(luma(a), luma(b)) > 0.6:
        return None         # same picture before and after: a lighting / exposure change, not a transition
    X = T[s + 1:e] - a
    al = X @ d / dd
    res = np.sqrt(np.maximum(((X - al[:, None] * d[None, :]) ** 2).sum(axis=1), 0) / dd)
    rising = float(np.mean(np.diff(al) > -0.02)) if len(al) > 1 else 1.0
    # a dissolve progresses steadily in time (linear or eased), not in jumps
    tt = np.arange(len(al), dtype=np.float64)
    steady = float(np.corrcoef(tt, al)[0, 1]) if len(al) > 2 and al.std() > 1e-6 else 0.0
    if strict:
        # a short window: every frame in between must be a real mix (a hard cut has 0 / 1 only)
        if float(res.max()) < 0.2 and (np.all((al > 0.08) & (al < 0.92))) and np.all(np.diff(al) > 0.02):
            return float(res.mean()), al
        return None
    if float(res.mean()) < 0.3 and rising >= 0.75 and steady > 0.9 and al[0] < 0.45 and al[-1] > 0.55:
        return float(res.mean()), al
    return None


def _wipe_score(T: np.ndarray, s: int, e: int):
    """How well frames s..e read as a wipe from T[s] to T[e]: (irregularity, fraction of the
    picture switched per inner frame) or None.  Each part of the thumbnail must change once,
    abruptly (much more than in its other frames, where only the shots' own motion changes it),
    the parts must switch at different times and in a spatial order."""
    if e - s < 3:
        return None
    A, B = T[s].reshape(TH * TW, 3), T[e].reshape(TH * TW, 3)
    D = np.abs(A - B).sum(axis=1)
    sig = D > 0.12
    if sig.mean() < 0.6:
        return None
    luma = np.array([0.2126, 0.7152, 0.0722])
    if _zncc(A @ luma, B @ luma) > 0.5:
        return None
    F = T[s:e + 1].reshape(e - s + 1, TH * TW, 3)[:, sig]
    c = np.abs(np.diff(F, axis=0)).sum(axis=2)            # (frames, cells) change per frame
    # a cell on the moving edge is split over two frames: count the change of a frame and the next
    c2 = c[:-1] + c[1:] if len(c) > 1 else c
    tau2 = np.argmax(c2, axis=0)
    peak = c2[tau2, np.arange(c2.shape[1])]
    rest = (c.sum(axis=0) - peak) / max(1, len(c) - 2)
    sharp = peak >= np.maximum(3.0 * rest, 0.5 * D[sig])
    if sharp.mean() < 0.75:
        return None
    # time of the switch per cell (in frames from s), sub-frame from the two-frame split
    w1 = c[tau2, np.arange(c.shape[1])]
    tau = tau2 + 1.0 - w1 / np.maximum(peak, 1e-9)
    tau = tau[sharp]
    nf = e - s
    frac = np.array([(tau <= t + 0.5).mean() for t in range(nf - 1)])
    if not (frac[0] < 0.3 and frac[-1] > 0.7):
        return None
    if np.sum((frac > 0.12) & (frac < 0.88)) < 2 or tau.std() < 0.5:
        return None                                # all at once: a cut, not a wipe
    yy, xx = np.mgrid[0:TH, 0:TW]
    yy, xx = (yy.ravel()[sig][sharp] + 0.5) / TH, (xx.ravel()[sig][sharp] + 0.5) / TW

    def r2(cols):
        Am = np.c_[tuple(cols) + (np.ones(len(tau)),)]
        coef, *_ = np.linalg.lstsq(Am, tau, rcond=None)
        return 1.0 - float(((Am @ coef - tau) ** 2).sum() / ((tau - tau.mean()) ** 2).sum())
    # a straight edge moving across, or an iris (circle) growing from the centre; the picture's
    # aspect ratio is not known here, so the circle is tried at the common ones
    fit = max([r2([xx, yy])] + [r2([np.hypot((xx - 0.5) * a, yy - 0.5)]) for a in (1.0, 4 / 3, 16 / 9, 2.39)])
    if fit < 0.7:
        return None
    return 1.0 - fit + (1.0 - float(sharp.mean())), frac


def transitions(signatures: Sequence[np.ndarray], cuts: Sequence[int] = (), min_len: int = 5,
                max_len: int = 60, threshold: float = 0.08, window: int = 24):
    """Gradual transitions: list of (kind, first, last, boundary) with kind DISSOLVE / FADE / WIPE.
    ``boundary`` is the first frame of the new shot."""
    n = len(signatures)
    if n < 3:
        return []
    T = np.stack([colour_thumb(s_) for s_ in signatures]).astype(np.float64)
    d1 = np.zeros(n)
    d1[1:] = np.abs(np.diff(T, axis=0)).mean(axis=1)
    hard = set(cuts)
    S = _structure(signatures)
    out = []

    def same_scene(first, last):
        """Stricter for short dissolves (on real footage mostly flashes and effects inside a
        shot): the pictures before and after may not share their layout at all."""
        return returns(S, signatures, first, last, limit=0.5, colour=10.0)

    def abrupt(s0, e0, ratio=3.0):
        """A short transition changes the picture much faster than the shots around it move
        (a steady pan of a regular pattern can look like a short mix otherwise)."""
        inside = d1[s0 + 1:e0 + 1]
        sides = [x for x in (d1[max(1, s0 - 8):s0 + 1], d1[e0 + 1:min(n, e0 + 9)]) if len(x)]
        if not sides:
            return True
        around = min(float(np.median(x)) for x in sides)      # the steadier of the two shots
        return float(np.median(inside)) >= ratio * max(around, 1e-3)
    def distinct(s0, e0):
        """The picture changes much more over the transition than over an equally long stretch
        just before or after it. A pan or a tilt changes it at the same pace all along (and at
        thumbnail size a small shift looks like a mix of two pictures)."""
        m = e0 - s0
        inside = 1.0 - _zncc(Lz[s0], Lz[e0])
        outside = []
        if s0 - m >= 0:
            outside.append(1.0 - _zncc(Lz[s0 - m], Lz[s0]))
        if e0 + m < n:
            outside.append(1.0 - _zncc(Lz[e0], Lz[e0 + m]))
        # at least one of the two shots must hold still enough to tell the transition from motion
        return not outside or inside >= 2.0 * min(outside) + 0.1
    # fades: runs of black / white frames between two shots
    mean, lo, hi = T.mean(axis=1), T.min(axis=1), T.max(axis=1)
    flat = ((mean < 0.04) & (hi < 0.12)) | ((mean > 0.95) & (lo > 0.85))
    covered = np.zeros(n, bool)
    i = 0
    while i < n:
        if not flat[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and flat[j + 1]:
            j += 1
        a = i          # the ramp: frames getting steadily darker (lighter) towards the flat run
        sign = 1.0 if mean[i] < 0.5 else -1.0
        while a - 1 > 0 and sign * (mean[a - 1] - mean[a]) > 0.003 and a > i - max_len:
            a -= 1
        b = j
        while b + 1 < n - 1 and sign * (mean[b + 1] - mean[b]) > 0.003 and b < j + max_len:
            b += 1
        covered[a:b + 1] = True         # a fade at the start / end is covered too, but splits nothing
        if i > 0 and j < n - 1:
            out.append(("FADE", a, b, (i + j + 1) // 2))
        i = j + 1
    # dissolves: where the picture turns into a different one over a few frames (without a hard
    # cut in between), check that the frames in between are a mix of the two pictures
    k = 5
    lw = np.array([0.2126, 0.7152, 0.0722])
    L = T.reshape(n, -1, 3) @ lw
    Lz = L - L.mean(axis=1, keepdims=True)
    Ln = np.sqrt((Lz * Lz).sum(axis=1)) + 1e-9
    cutpos = np.zeros(n + 1, int)
    for c in hard:
        if 0 < c < n:
            cutpos[c] = 1
    ccum = np.cumsum(cutpos)
    cand = np.zeros(n, bool)
    for i in range(k, n - k):
        if ccum[i + k] - ccum[i - k] > 0 or covered[i]:
            continue
        zc = float((Lz[i - k] * Lz[i + k]).sum() / (Ln[i - k] * Ln[i + k]))
        if zc < 0.5 and float(np.abs(T[i + k] - T[i - k]).mean()) >= threshold:
            cand[i] = True
    i = 0
    while i < n:
        if not cand[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and cand[j + 1]:
            j += 1
        lo_r, hi_r = max(0, i - k), min(n - 1, j + k)
        # a wipe first: its test is the more specific one (a hard-edged wipe seen on a small
        # thumbnail can also pass for a quick mix)
        w_best = None
        for length in (4, 6, 8, 10, 12, 16, 22, 30, 45, 60):
            if length > max_len or length > hi_r - lo_r:
                break
            for s0 in range(lo_r, hi_r - length + 1, 1 if length <= 12 else 2):
                e0 = s0 + length
                if covered[s0:e0 + 1].any():
                    continue
                sc = _wipe_score(T, s0, e0)
                if sc is not None and not distinct(s0, e0):
                    sc = None
                if sc is not None and (w_best is None or sc[0] < w_best[0] - 0.01
                                       or (abs(sc[0] - w_best[0]) <= 0.01 and length > w_best[2] - w_best[1])):
                    w_best = (sc[0], s0, e0, sc[1])
        if w_best is not None:
            _u, s0, e0, frac = w_best
            idx = np.arange(s0 + 1, e0)
            first = int(idx[frac > 0.05][0]) if (frac > 0.05).any() else s0 + 1
            last = int(idx[frac < 0.95][-1]) if (frac < 0.95).any() else e0 - 1
            mid = int(idx[frac >= 0.5][0]) if (frac >= 0.5).any() else (first + last + 1) // 2
            if not returns(S, signatures, first, last):
                out.append(("WIPE", first, last, mid))
                covered[first:last + 1] = True
                i = j + 1
                continue
        # the cleanest mix inside the region (a fast-moving shot around a dissolve makes the region wide)
        best = None
        for length in (4, 5, 6, 7, 8, 10, 12, 16, 22, 30, 45, 60):
            if length > max_len or length > hi_r - lo_r:
                break
            for s0 in range(lo_r, hi_r - length + 1, 1 if length <= 12 else 2):
                e0 = s0 + length
                if covered[s0:e0 + 1].any() or flat[s0] or flat[e0]:
                    continue        # from / to black or white is a fade (handled above), not a dissolve
                sc = _mix_score(T, s0, e0, strict=length < 8)
                if sc is not None and ((length < 8 and not abrupt(s0, e0)) or not distinct(s0, e0)):
                    sc = None
                if sc is not None and (best is None or sc[0] < best[0] - 0.02
                                       or (abs(sc[0] - best[0]) <= 0.02 and length > best[2] - best[1])):
                    best = (sc[0], s0, e0, sc[1])
        if best is not None:
            _r, s0, e0, al = best
            idx = np.arange(s0 + 1, e0)
            first = int(idx[al > 0.1][0]) if (al > 0.1).any() else s0 + 1
            last = int(idx[al < 0.9][-1]) if (al < 0.9).any() else e0 - 1
            mid = int(idx[al >= 0.5][0]) if (al >= 0.5).any() else (first + last + 1) // 2
            if last - first + 1 >= min(min_len, 3) and not covered[first:last + 1].any()                     and not returns(S, signatures, first, last)                     and not (last - first + 1 < 8 and same_scene(first, last)):
                out.append(("DISSOLVE", first, last, mid))
                covered[first:last + 1] = True
        i = j + 1
    # short dissolves the hard-cut detector took for cuts: look right around every hard cut
    for c in sorted(hard):
        if c <= 0 or c >= n or covered[max(0, c - 1):c + 1].any():
            continue
        best = None
        for length in (4, 5, 6, 7, 8):
            for s0 in range(max(0, c - length), min(c - 1, n - 1 - length) + 1):    # s0 < c <= e0
                e0 = s0 + length
                if e0 >= n or covered[s0:e0 + 1].any() or flat[s0] or flat[e0]:
                    continue
                sc = _mix_score(T, s0, e0, strict=True)
                if sc is not None and abrupt(s0, e0) and distinct(s0, e0) and (best is None or sc[0] < best[0]):
                    best = (sc[0], s0, e0, sc[1])
        if best is not None and not returns(S, signatures, best[1] + 1, best[2] - 1)                 and not same_scene(best[1] + 1, best[2] - 1):
            _r, s0, e0, al = best
            idx = np.arange(s0 + 1, e0)
            mid = int(idx[al >= 0.5][0]) if (al >= 0.5).any() else (s0 + e0 + 1) // 2
            out.append(("DISSOLVE", s0 + 1, e0 - 1, mid))
            covered[s0 + 1:e0] = True
    # a short "dissolve" right next to a hard cut is the shot's last moments (a flash, motion
    # into darkness); the cut is the real boundary
    def near_cut(a, b):
        return any(c > 0 and not (a - 1 <= c <= b + 2) and (a - 8 <= c <= b + 9) for c in hard)
    out = [t for t in out if not (t[0] == "DISSOLVE" and t[2] - t[1] + 1 < 8 and near_cut(t[1], t[2]))]
    out.sort(key=lambda t: t[1])
    return out


def kept_cuts(cuts: Sequence[int], trans) -> List[int]:
    """The hard cuts that stay cuts (not the first frame, not inside a gradual transition)."""
    inside = set()
    for _k, a, b, _c in trans:
        inside.update(range(a - 1, b + 3))      # a cut at a transition's edge belongs to it
    return [c for c in cuts if c > 0 and c not in inside]


def boundaries(cuts: Sequence[int], trans, n_frames: int, min_shot: int = 6) -> List[int]:
    """Shot starts from hard cuts and gradual transitions (closer ones merged; hard cuts inside a
    transition are dropped)."""
    inside = set()
    for _k, a, b, _c in trans:
        inside.update(range(a - 1, b + 3))
    cand = sorted({0} | {c for c in cuts if c not in inside} | {t[3] for t in trans})
    out = [0]
    for c in cand[1:]:
        if c - out[-1] >= min_shot and n_frames - c >= 1:
            out.append(c)
    return out


def shots(cuts: Sequence[int], n_frames: int) -> List[Tuple[int, int]]:
    """(first, last) frame of every shot."""
    out = []
    for i, c in enumerate(cuts):
        end = (cuts[i + 1] - 1) if i + 1 < len(cuts) else n_frames - 1
        if end >= c:
            out.append((int(c), int(end)))
    return out


def detect_stream(frames: Iterable[np.ndarray], **kw) -> Tuple[List[int], int]:
    sigs = [frame_signature(f) for f in frames]
    return detect(sigs, **kw), len(sigs)
