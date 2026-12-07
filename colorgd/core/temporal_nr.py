"""Temporal noise reduction.  Pure numpy, no ``bpy``.

Each pixel is averaged with the same pixel in up to 3 frames before and after.
Before that, every neighbouring frame is lined up with the current one by its
global (camera) movement, measured by phase correlation on a small luma image,
and then block by block (local motion: moving objects, zoom, rotation), by a
coarse-to-fine block search whose motion field is smoothed and applied per
pixel.  Where a lined-up neighbour still differs from the current frame by
more than the motion threshold (occlusion, motion the blocks could not follow,
or the frame changed), it gets no weight, so nothing is smeared; noise is
random from frame to frame and averages out.  It works on the source frame
before grading.

Limits: the motion field is one vector per 32 x 32 pixel block (smoothed), so
the edges of small fast objects fall back to the threshold protection and keep
some of their noise; motion of more than about 24 pixels per frame beyond the
camera movement is not followed."""
from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

import numpy as np

F32 = np.float32
EST_SIDE = 256


def settings(params: Dict) -> Optional[Tuple[int, float, float, bool]]:
    """(radius, amount, threshold, motion) from grade params, or None when off."""
    if not params.get("tnr_enabled") or float(params.get("tnr_amount", 0)) <= 0:
        return None
    return (int(params.get("tnr_frames", "2")), float(params["tnr_amount"]), float(params["tnr_threshold"]),
            bool(params.get("tnr_motion", True)))


def _scale(img: np.ndarray) -> F32:
    """Factor to 0..1 for integer frames (8 / 16-bit), 1 for float frames."""
    return F32(1.0 / np.iinfo(img.dtype).max) if img.dtype.kind in "ui" else F32(1.0)


def _luma_small(img: np.ndarray) -> Tuple[np.ndarray, int]:
    c = img[..., :3].astype(F32) * _scale(img)
    y = c[..., 0] * 0.2126 + c[..., 1] * 0.7152 + c[..., 2] * 0.0722
    k = max(1, int(np.ceil(max(y.shape) / float(EST_SIDE))))
    h, w = (y.shape[0] // k) * k, (y.shape[1] // k) * k
    return y[:h, :w].reshape(h // k, k, w // k, k).mean(axis=(1, 3)), k


def shift_between(ref: np.ndarray, other: np.ndarray) -> Tuple[int, int]:
    """Integer (dx, dy) that moves ``other`` onto ``ref`` (phase correlation, full-resolution pixels)."""
    a, k = _luma_small(ref)
    b, _ = _luma_small(other)
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1])).astype(F32)
    A = np.fft.rfft2((a - a.mean()) * win)
    B = np.fft.rfft2((b - b.mean()) * win)
    R = A * np.conj(B)
    R /= np.abs(R) + 1e-9
    r = np.fft.irfft2(R, s=a.shape)
    iy, ix = np.unravel_index(int(np.argmax(r)), r.shape)
    if iy > a.shape[0] // 2:
        iy -= a.shape[0]
    if ix > a.shape[1] // 2:
        ix -= a.shape[1]
    # sub-sample refinement of the peak, then back to full resolution
    def sub(m, c, p):
        d = m - 2 * c + p
        return 0.0 if abs(d) < 1e-12 else 0.5 * (m - p) / d
    cy, cx = iy % a.shape[0], ix % a.shape[1]
    fy = sub(r[(cy - 1) % a.shape[0], cx], r[cy, cx], r[(cy + 1) % a.shape[0], cx])
    fx = sub(r[cy, (cx - 1) % a.shape[1]], r[cy, cx], r[cy, (cx + 1) % a.shape[1]])
    return int(round((ix + fx) * k)), int(round((iy + fy) * k))


def _shifted(img: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """``img`` moved by (dx, dy) pixels, edges repeated."""
    if dx == 0 and dy == 0:
        return img
    h, w = img.shape[:2]
    ys = np.clip(np.arange(h) - dy, 0, h - 1)
    xs = np.clip(np.arange(w) - dx, 0, w - 1)
    return img[ys][:, xs]


BLOCK = 8           # block side on the 1/4 resolution motion image (= 32 full-resolution pixels)
SEARCH = 6          # coarse search radius (1/4 resolution) -> +-24 full-resolution pixels


def _luma_k(img: np.ndarray, k: int) -> np.ndarray:
    """Luma of ``img`` (or ``img`` itself when it is already 2-D luma), block-mean downscaled by k."""
    if img.ndim == 2:
        y = img
    else:
        c = img[..., :3].astype(F32) * _scale(img)
        y = c[..., 0] * 0.2126 + c[..., 1] * 0.7152 + c[..., 2] * 0.0722 if c.shape[-1] >= 3 else c[..., 0]
    if k == 1:
        return y
    h, w = (y.shape[0] // k) * k, (y.shape[1] // k) * k
    return y[:h, :w].reshape(h // k, k, w // k, k).mean(axis=(1, 3))


def _block_cost(a: np.ndarray, b: np.ndarray, dx: int, dy: int, bs: int, base=None) -> np.ndarray:
    """Mean |a(x) - b(x + d)| per bs x bs block, with d = (dx, dy) (+ per-block ``base`` offsets)."""
    h, w = a.shape
    nby, nbx = h // bs, w // bs
    if base is None:
        p = SEARCH
        sb = b[p + dy:p + dy + h, p + dx:p + dx + w]          # b is padded by SEARCH
        d = np.abs(a[:nby * bs, :nbx * bs] - sb[:nby * bs, :nbx * bs])
        return d.reshape(nby, bs, nbx, bs).mean(axis=(1, 3))
    # per block: base offset + (dx, dy), sampled with clamped indices
    ys = np.arange(nby * bs)
    xs = np.arange(nbx * bs)
    by = np.repeat(base[..., 1], bs, 0).repeat(bs, 1)
    bx = np.repeat(base[..., 0], bs, 0).repeat(bs, 1)
    yy = np.clip(ys[:, None] + by + dy, 0, h - 1)
    xx = np.clip(xs[None, :] + bx + dx, 0, w - 1)
    d = np.abs(a[:nby * bs, :nbx * bs] - b[yy, xx])
    return d.reshape(nby, bs, nbx, bs).mean(axis=(1, 3))


def _median3(v: np.ndarray) -> np.ndarray:
    p = np.pad(v, ((1, 1), (1, 1), (0, 0)), mode="edge")
    h, w = v.shape[:2]
    st = np.stack([p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy in (-1, 0, 1) for dx in (-1, 0, 1)], 0)
    return np.median(st, axis=0)


def local_motion(cur: np.ndarray, nb: np.ndarray) -> Tuple[np.ndarray, int]:
    """Block motion field from ``cur`` to ``nb`` (cur(x) ~ nb(x + v)): (nby, nbx, 2) vectors in
    full-resolution pixels and the block size in full-resolution pixels."""
    k = max(2, int(round(min(cur.shape[:2]) / 270.0)))     # ~1/4 resolution for 1080p
    a, b = _luma_k(cur, k), _luma_k(nb, k)
    bs = BLOCK
    nby, nbx = a.shape[0] // bs, a.shape[1] // bs
    if nby < 1 or nbx < 1:
        return np.zeros((1, 1, 2)), max(cur.shape[:2])
    noise = F32(0.004)
    bp = np.pad(b, SEARCH, mode="edge")
    best = np.full((nby, nbx), np.inf, F32)
    vec = np.zeros((nby, nbx, 2), np.int32)
    for dy in range(-SEARCH, SEARCH + 1):
        for dx in range(-SEARCH, SEARCH + 1):
            c = _block_cost(a, bp, dx, dy, bs) + noise * F32(0.25 * (abs(dx) + abs(dy)))   # prefer small motion
            m = c < best
            best = np.where(m, c, best)
            vec[m] = (dx, dy)
    v = _median3(vec.astype(F32))           # one wrong block does not tear the picture
    # refine at 2x the resolution (+-1 sample around the doubled vector)
    if k >= 2:
        k2 = k // 2
        a2, b2 = _luma_k(cur, k2), _luma_k(nb, k2)
        base = np.round(v * (k / k2)).astype(np.int32)
        bs2 = bs * k // k2
        nby2, nbx2 = a2.shape[0] // bs2, a2.shape[1] // bs2
        base = base[:nby2, :nbx2]
        if base.shape[:2] == (nby2, nbx2) and nby2 and nbx2:
            best2 = np.full((nby2, nbx2), np.inf, F32)
            ref = np.zeros((nby2, nbx2, 2), F32)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    c = _block_cost(a2, b2, dx, dy, bs2, base)
                    m = c < best2
                    best2 = np.where(m, c, best2)
                    ref[m] = (dx, dy)
            v = np.zeros_like(v)
            v[:nby2, :nbx2] = (base + ref) * (k2 / k)
    return v * k, bs * k


def _interp_matrix(n: int, nb: int, bs: int) -> np.ndarray:
    """(n, nb) linear interpolation weights from block centres to pixels."""
    g = np.clip((np.arange(n, dtype=F32) + 0.5) / bs - 0.5, 0, nb - 1)
    i0 = np.floor(g).astype(int)
    i1 = np.minimum(i0 + 1, nb - 1)
    f = (g - i0).astype(F32)
    m = np.zeros((n, nb), F32)
    m[np.arange(n), i0] += 1 - f
    m[np.arange(n), i1] += f
    return m


def _warp(img: np.ndarray, field: np.ndarray, bs: int) -> np.ndarray:
    """``img`` (H, W, C) taken at x + v(x) (nearest pixel), v linearly spread from the block centres."""
    h, w = img.shape[:2]
    nby, nbx = field.shape[:2]
    if not np.any(field):
        return img
    my, mx = _interp_matrix(h, nby, bs), _interp_matrix(w, nbx, bs)
    fx = my @ field[..., 0].astype(F32) @ mx.T
    fy = my @ field[..., 1].astype(F32) @ mx.T
    ix = np.clip(np.rint(fx).astype(np.int32) + np.arange(w, dtype=np.int32)[None, :], 0, w - 1)
    iy = np.clip(np.rint(fy).astype(np.int32) + np.arange(h, dtype=np.int32)[:, None], 0, h - 1)
    flat = img.reshape(h * w, -1)
    return np.take(flat, (iy * w + ix).ravel(), axis=0).reshape(img.shape)


def _box3(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, 1, mode="edge")
    h, w = a.shape
    return sum(p[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / F32(9.0)


def denoise(frames: Sequence[np.ndarray], center: int, amount: float, threshold: float,
            motion: bool = True) -> np.ndarray:
    """Temporal average of ``frames[center]`` with the other frames (same shape and dtype).
    Returns an array of the same shape and dtype."""
    cur_in = frames[center]
    sc = _scale(cur_in)
    integer = cur_in.dtype.kind in "ui"
    nch = min(3, cur_in.shape[2]) if cur_in.ndim == 3 else 1
    cur = cur_in[..., :nch].astype(F32) * sc
    acc = cur.copy()
    wsum = np.ones(cur.shape[:2], F32)
    thr = F32(max(1e-4, threshold))
    ycur = _luma_k(cur, 1) if motion else None
    for j, fr in enumerate(frames):
        if j == center or fr is None or fr.shape != cur_in.shape:
            continue
        nb = fr[..., :nch].astype(F32) * sc
        if motion:
            dx, dy = shift_between(cur_in, fr)
            nb = _shifted(nb, dx, dy)
            field, bs = local_motion(ycur, _luma_k(nb, 1))
            nb = _warp(nb, field, bs)
        diff = nb - cur
        # the local mean of the signed difference: noise cancels out in it, real change does not
        if nch > 1:
            d = np.max(np.stack([np.abs(_box3(diff[..., c])) for c in range(nch)], -1), axis=-1)
        else:
            d = np.abs(_box3(diff))
        dist = abs(j - center)
        wgt = F32(amount) * np.exp(-(d / thr) ** 2).astype(F32) * F32(1.0 / (1.0 + 0.25 * (dist - 1)))
        acc += nb * wgt[..., None]
        wsum += wgt
    out = acc / wsum[..., None]
    if integer:
        mx = float(np.iinfo(cur_in.dtype).max)
        res = cur_in.copy()
        res[..., :nch] = np.clip(out * mx + 0.5, 0, mx).astype(cur_in.dtype)
        return res
    res = cur_in.astype(F32, copy=True)
    res[..., :nch] = out
    return res.astype(cur_in.dtype, copy=False)


class Window:
    """Sliding window over a frame stream for export: feed frames in order, get denoised frames
    in order (delayed by the radius)."""

    def __init__(self, settings_at, first: int):
        self.settings_at = settings_at      # frame -> settings tuple or None
        self.buf = []                       # [(index, frame)]
        self.next_out = first

    def _emit(self, final: bool):
        out = []
        while self.buf:
            idx_list = [i for i, _f in self.buf]
            if self.next_out not in idx_list:
                break
            s = self.settings_at(self.next_out)
            r = s[0] if s else 0
            if not final and idx_list[-1] < self.next_out + r:
                break
            c = idx_list.index(self.next_out)
            fr = self.buf[c][1]
            if s:
                lo = max(0, c - r)
                win = [f for _i, f in self.buf[lo:c + r + 1]]
                fr = denoise(win, c - lo, s[1], s[2], s[3])
            out.append((self.next_out, fr))
            self.next_out += 1
            while self.buf and self.buf[0][0] < self.next_out - 3:
                self.buf.pop(0)
        return out

    def push(self, index: int, frame: np.ndarray):
        self.buf.append((index, frame))
        return self._emit(False)

    def flush(self):
        return self._emit(True)
