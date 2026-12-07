"""CPU reference implementation of the ColorGD grading pipeline (numpy).

The pipeline has three passes, identical to the GPU engine:

* **Pass A** - input transform, white balance, HDR zones (linear light), encode
  to the grading space, then the reorderable *group A* nodes
  (Primaries, Log Wheels, Curves, Color Mixer).  Produces the qualifier matte.
* **Pass B** - optional matte blur, then the reorderable *group B* nodes
  (HSL Qualifier, LUT, Color Effects).
* **Pass C** - spatial optics (Mid/Detail, sharpen, softness, glow, halation,
  bloom), vignette, grain, then the output transform.

Images are ``(H, W, 3)`` float32 arrays with row 0 at the **bottom** (Blender /
OpenGL convention) so pixel coordinates match ``gl_FragCoord`` exactly.

Every function mirrors a GLSL function in ``gpu/grading_shader.py``.
"""
from __future__ import annotations

import math
from typing import Dict, Optional, Tuple

import numpy as np

from . import color_math as cm
from .color_math import F32, from_ycc, hue_of, luma, smoothstep, to_ycc
from .lut_engine import apply_1d, apply_3d
from .param_layout import (BLUR_INDEX, PackedGrade, S_BLOOM, S_BLURTH, S_CURVEF, S_EN0, S_EN1, S_ENA, S_ENB,
                           S_FILM, S_FXF, S_GAIN, S_GAMMA, S_GLOW, S_GRAIN, S_HAL, S_HDR0, S_HDRP, S_IO, S_TONE, S_LIFT,
                           S_LOGHI, S_LOGMID, S_LOGOFF, S_LOGR, S_LOGSH, S_LOOKF, S_LUT, S_LUTMAX, S_LUTMIN,
                           S_MIN0, S_MIXA, S_MIXB, S_MIXERF, S_MOUT0, S_OFFSET, S_ORDA, S_ORDB, S_PRIM1, S_PRIM2,
                           S_PRIM3, S_QCLEAN, S_QCORR, S_QH, S_QL, S_QS, S_SPLITB, S_SPLITHI, S_SPLITSH, S_TINT,
                           S_VIG, S_VIGF, S_WB, S_CDLS, S_CDLO, S_CDLP, S_CAL0, S_GAMUT, S_NR, S_BEAUTY,
                           S_DIMS, S_WINF, SLOTS, BlurPlan)
from . import grade_schema as _gs

TWO_PI = F32(2.0 * math.pi)
HALATION_TINT = np.array([1.0, 0.35, 0.12], dtype=F32)
GAMUT_LIMITS = np.array([1.147, 1.264, 1.312], dtype=F32)  # ACES RGC distance limits (cyan, magenta, yellow)


def _mix(a, b, t):
    return a + (b - a) * F32(t)


# ---------------------------------------------------------------------------
# Table lookups
# ---------------------------------------------------------------------------
def curve1(tex: np.ndarray, row: int, ch: int, x: np.ndarray) -> np.ndarray:
    t = tex[row, :, ch]
    n = t.shape[0]
    xc = np.clip(x, 0.0, 1.0)
    pos = xc * F32(n - 1)
    i0 = np.minimum(np.floor(pos).astype(np.int32), n - 2)
    f = pos - i0.astype(F32)
    v = t[i0] + (t[i0 + 1] - t[i0]) * f
    lo = t[0] + x * (t[1] - t[0]) * F32(n - 1)
    hi = t[n - 1] + (x - F32(1.0)) * (t[n - 1] - t[n - 2]) * F32(n - 1)
    return np.where(x < 0.0, lo, np.where(x > 1.0, hi, v)).astype(F32)


def hue_lookup(tex: np.ndarray, row: int, h: np.ndarray) -> np.ndarray:
    t = tex[row]
    n = t.shape[0]
    pos = h * F32(n)
    fl = np.floor(pos)
    i0 = fl.astype(np.int32) % n
    i1 = (i0 + 1) % n
    f = (pos - fl)[..., None]
    return t[i0] + (t[i1] - t[i0]) * f


# ---------------------------------------------------------------------------
# Pass A operations
# ---------------------------------------------------------------------------
def op_hdr(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    y = np.maximum(luma(c), F32(1e-6))
    ev = np.log2(y / F32(0.18))
    fo = P[S_HDRP, 0]
    st = np.zeros_like(c)
    ws = np.zeros_like(y)
    for i in range(6):
        z = P[S_HDR0 + i]
        d = (ev - z[3]) / fo
        w = np.exp(F32(-0.5) * d * d)
        st += w[..., None] * z[:3]
        ws += w
    return c * np.exp2(st / np.maximum(ws, F32(1e-20))[..., None])


def op_cdl(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    """ASC CDL, no-clamp style: power is applied to values >= 0 only."""
    s, o, pw = P[S_CDLS], P[S_CDLO], P[S_CDLP]
    v = c * s[:3] + o[:3]
    v = np.where(v >= 0, np.power(np.maximum(v, F32(0.0)), pw[:3]), v)
    y = luma(v)[..., None]
    return (y + s[3] * (v - y)).astype(F32)


def op_primaries(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    if P[S_CDLO, 3] > 0.5:
        c = op_cdl(c, P)
    off, lift, gam, gain = P[S_OFFSET], P[S_LIFT], P[S_GAMMA], P[S_GAIN]
    v = c + off[:3]
    lg = gain[:3] * (v + lift[:3] * (F32(1.0) - v))
    full = np.sign(lg) * np.power(np.abs(lg), gam[:3])
    vm = c + off[3]
    lgm = gain[3] * (vm + lift[3] * (F32(1.0) - vm))
    mast = np.sign(lgm) * np.power(np.abs(lgm), gam[3])
    p1, p2, p3 = P[S_PRIM1], P[S_PRIM2], P[S_PRIM3]
    x = _mix(full - luma(full)[..., None] + luma(mast)[..., None], full, p2[3])
    x = (x - p1[1]) * p1[0] + p1[1]
    y = luma(x)
    ws = np.clip(F32(1.0) - y / F32(0.5), 0.0, 1.0)
    ws = ws * ws
    wh = np.clip((y - F32(0.5)) / F32(0.5), 0.0, 1.0)
    wh = wh * wh
    x = x + (p2[1] * ws + p2[2] * wh)[..., None]
    yy, cb, cr = to_ycc(x)
    ch = np.sqrt(cb * cb + cr * cr)
    boost = F32(1.0) + p2[0] * (F32(1.0) - smoothstep(0.0, 0.35, ch))
    s = p1[2] * boost
    cs, sn = F32(math.cos(p1[3])), F32(math.sin(p1[3]))
    ncb = (cb * cs - cr * sn) * s
    ncr = (cb * sn + cr * cs) * s
    x = from_ycc(yy, ncb, ncr)
    return p3[0] + x * (p3[1] - p3[0])


def op_log(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    lr = P[S_LOGR]
    y = np.clip(luma(c), 0.0, 1.0)
    ws = F32(1.0) - smoothstep(lr[0] - 0.15, lr[0] + 0.15, y)
    wh = smoothstep(lr[1] - 0.15, lr[1] + 0.15, y)
    wm = np.clip(F32(1.0) - ws - wh, 0.0, 1.0)
    return (c + ws[..., None] * P[S_LOGSH, :3] + wm[..., None] * P[S_LOGMID, :3]
            + wh[..., None] * P[S_LOGHI, :3] + P[S_LOGOFF, :3])


def _hue_adjust(c, hv, w, extra_scale=None):
    y, cb, cr = to_ycc(c)
    ang = hv[..., 0] * TWO_PI * w
    scale = F32(1.0) + (hv[..., 1] - F32(1.0)) * w
    if extra_scale is not None:
        scale = scale * extra_scale
    y = y * (F32(1.0) + (hv[..., 2] - F32(1.0)) * w)
    cs, sn = np.cos(ang), np.sin(ang)
    ncb = (cb * cs - cr * sn) * scale
    ncr = (cb * sn + cr * cs) * scale
    return from_ycc(y, ncb, ncr)


def op_curves(c: np.ndarray, pk: PackedGrade) -> np.ndarray:
    P, ct = pk.params, pk.curve_tex
    cf = P[S_CURVEF]
    if cf[0] > 0.5:
        c = np.stack([curve1(ct, 0, 0, c[..., 0]), curve1(ct, 0, 0, c[..., 1]), curve1(ct, 0, 0, c[..., 2])], -1)
        c = np.stack([curve1(ct, 0, 1, c[..., 0]), curve1(ct, 0, 2, c[..., 1]), curve1(ct, 0, 3, c[..., 2])], -1)
    if cf[1] > 0.5 or cf[2] > 0.5 or cf[3] > 0.5:
        y, cb, cr = to_ycc(c)
        ch = np.sqrt(cb * cb + cr * cr)
        h = hue_of(cb, cr, ch)
        w = smoothstep(0.0, 0.05, ch)
        hv = hue_lookup(pk.hue_tex, 0, h)
        extra = np.ones_like(y)
        if cf[2] > 0.5:
            extra = extra * curve1(ct, 1, 0, np.clip(y, 0.0, 1.0))
        if cf[3] > 0.5:
            extra = extra * curve1(ct, 1, 1, np.clip(ch * F32(2.0), 0.0, 1.0))
        c = _hue_adjust(c, hv, w, extra)
    return c.astype(F32)


def op_mixer(c: np.ndarray, pk: PackedGrade) -> np.ndarray:
    y, cb, cr = to_ycc(c)
    ch = np.sqrt(cb * cb + cr * cr)
    h = hue_of(cb, cr, ch)
    w = smoothstep(0.0, 0.1, ch)
    hv = hue_lookup(pk.hue_tex, 1, h)
    return _hue_adjust(c, hv, w)


def qual_matte(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    y, cb, cr = to_ycc(c)
    ch = np.sqrt(cb * cb + cr * cr)
    h = hue_of(cb, cr, ch)
    s = np.clip(ch * F32(2.0), 0.0, 1.0)
    lum = np.clip(y, 0.0, 1.0)
    m = np.ones_like(y)
    H, S, L = P[S_QH], P[S_QS], P[S_QL]
    if H[3] > 0.5:
        x = h - H[0] + F32(0.5)
        d = np.abs(x - np.floor(x) - F32(0.5))
        m = m * (F32(1.0) - smoothstep(H[1], H[1] + H[2] + 1e-5, d))
    if S[3] > 0.5:
        m = m * (F32(1.0) - smoothstep(S[1], S[1] + S[2] + 1e-5, np.abs(s - S[0])))
    if L[3] > 0.5:
        m = m * (F32(1.0) - smoothstep(L[1], L[1] + L[2] + 1e-5, np.abs(lum - L[0])))
    return m.astype(F32)


def op_gamut(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    """ACES reference gamut compression (per-channel distance from the achromatic axis)."""
    g = P[S_GAMUT]
    thr, pw = F32(g[1]), F32(g[2])
    ach = np.max(c, axis=-1)
    aa = np.abs(ach)
    d = np.where((aa > 0)[..., None], (ach[..., None] - c) / np.maximum(aa, F32(1e-10))[..., None], F32(0.0))
    scale = (GAMUT_LIMITS - thr) / np.power(np.power((F32(1.0) - thr) / (GAMUT_LIMITS - thr), -pw) - F32(1.0),
                                            F32(1.0) / pw)
    x = np.maximum((d - thr) / scale, F32(0.0))
    dc = np.where(d < thr, d, thr + scale * x / np.power(F32(1.0) + np.power(x, pw), F32(1.0) / pw))
    out = ach[..., None] - dc * aa[..., None]
    return _mix(c, out, g[3]).astype(F32)


def window_mask(P: np.ndarray, i: int, u: np.ndarray, v: np.ndarray, aspect: float) -> np.ndarray:
    """Soft mask (0..1) of power window ``i`` at picture coordinates u, v (0..1, v up)."""
    b = SLOTS["S_W%dA" % i]
    A, B, D = P[b], P[b + 1], P[b + 3]
    shape = int(A[0] + 0.5)
    asp = F32(aspect)
    if shape == 4:
        n = int(D[2] + 0.5)
        pts = P[b + 4:b + 10].reshape(-1)[:2 * n].reshape(n, 2)
        px, py = u * asp, v
        dist = np.full(np.broadcast(u, v).shape, F32(1e9), F32)
        inside = np.zeros(dist.shape, bool)
        for k in range(n):
            ax, ay = pts[k, 0] * asp, pts[k, 1]
            bx, by = pts[(k + 1) % n, 0] * asp, pts[(k + 1) % n, 1]
            ex, ey = bx - ax, by - ay
            wx, wy = px - ax, py - ay
            t = np.clip((wx * ex + wy * ey) / max(ex * ex + ey * ey, F32(1e-12)), 0.0, 1.0)
            qx, qy = wx - ex * t, wy - ey * t
            dist = np.minimum(dist, np.sqrt(qx * qx + qy * qy))
            cond = (ay > py) != (by > py)
            xint = (bx - ax) * (py - ay) / np.where(by - ay == 0, F32(1e-12), by - ay) + ax
            inside = inside ^ (cond & (px < xint))
        sd = np.where(inside, -dist, dist)
        sft = B[3] * F32(0.1) + F32(1e-4)
        return (F32(1.0) - smoothstep(-sft, sft, sd)).astype(F32)
    dx = (u - A[1]) * asp
    dy = v - A[2]
    cr, sr = F32(math.cos(B[2])), F32(math.sin(B[2]))
    qx = dx * cr + dy * sr
    qy = -dx * sr + dy * cr
    if shape == 3:
        sft = B[3] * F32(0.5) + F32(1e-4)
        return smoothstep(-sft, sft, qy).astype(F32)
    hw = max(B[0] * F32(0.5) * asp, F32(1e-5))
    hh = max(B[1] * F32(0.5), F32(1e-5))
    if shape == 1:
        r = np.sqrt((qx / hw) ** 2 + (qy / hh) ** 2)
    else:
        r = np.maximum(np.abs(qx) / hw, np.abs(qy) / hh)
    return (F32(1.0) - smoothstep(F32(1.0) - B[3], F32(1.0) + B[3] + F32(1e-4), r)).astype(F32)


def window_correct(c: np.ndarray, P: np.ndarray, i: int) -> np.ndarray:
    b = SLOTS["S_W%dA" % i]
    C, D = P[b + 2], P[b + 3]
    tf = int(P[S_IO, 1])
    x = cm.encode(cm.decode(c, tf) * C[:3], tf)
    x = (x - F32(0.435)) * D[0] + F32(0.435)
    y, cb, cr = to_ycc(x)
    return from_ycc(y, cb * D[1], cr * D[1]).astype(F32)


def op_windows(c: np.ndarray, P: np.ndarray, y0: int = 0) -> np.ndarray:
    h, w = c.shape[:2]
    W, H = float(P[S_DIMS, 0]), float(P[S_DIMS, 1])
    u = ((np.arange(w, dtype=F32) + F32(0.5)) / F32(W))[None, :]
    v = ((np.arange(y0, y0 + h, dtype=F32) + F32(0.5)) / F32(H))[:, None]
    for i in range(_gs.N_WINDOWS):
        b = SLOTS["S_W%dA" % i]
        if P[b, 3] < 0.5:
            continue
        m = np.broadcast_to(window_mask(P, i, u, v, W / H), (h, w))
        if P[b + 2, 3] > 0.5:
            m = F32(1.0) - m
        c = (c + (window_correct(c, P, i) - c) * m[..., None]).astype(F32)
    return c


def pass_a(src: np.ndarray, pk: PackedGrade) -> Tuple[np.ndarray, np.ndarray]:
    P = pk.params
    c = np.ascontiguousarray(src[..., :3], dtype=F32)
    io, en0 = P[S_IO], P[S_EN0]
    if en0[0] > 0.5:
        c = cm.decode(c, int(io[0]))
        if io[3] < 0.5:
            c = cm.apply_matrix(c, P[S_MIN0:S_MIN0 + 3, :3])
    if P[S_CAL0, 3] > 0.5:
        c = cm.apply_matrix(c, P[S_CAL0:S_CAL0 + 3, :3])
    if P[S_GAMUT, 0] > 0.5:
        c = op_gamut(c, P)
    if en0[1] > 0.5:
        wb = P[S_WB]
        c = _mix(c, c * wb[:3], wb[3])
    if en0[2] > 0.5:
        c = _mix(c, op_hdr(c, P), P[S_HDRP, 1])
    c = cm.encode(c, int(io[1]))
    for i in range(4):
        op = int(P[S_ORDA, i])
        if P[S_ENA, op] > 0.5:
            if op == 0:
                r = op_primaries(c, P)
            elif op == 1:
                r = op_log(c, P)
            elif op == 2:
                r = op_curves(c, pk)
            else:
                r = op_mixer(c, pk)
            c = _mix(c, r, P[S_MIXA, op]).astype(F32)
    matte = qual_matte(c, P) if P[S_EN1, 2] > 0.5 else np.zeros(c.shape[:-1], F32)
    return c.astype(F32), matte


# ---------------------------------------------------------------------------
# Pass B operations
# ---------------------------------------------------------------------------
def clean_matte(m: np.ndarray, P: np.ndarray) -> np.ndarray:
    cl = P[S_QCLEAN]
    m = np.clip((m - cl[0]) / max(F32(1.0) - cl[0] - cl[1], F32(1e-4)), 0.0, 1.0)
    if cl[2] > 0.5:
        m = F32(1.0) - m
    return m.astype(F32)


def op_qualifier(c: np.ndarray, m: np.ndarray, P: np.ndarray) -> np.ndarray:
    q = P[S_QCORR]
    y, cb, cr = to_ycc(c)
    cs, sn = F32(math.cos(q[0])), F32(math.sin(q[0]))
    ncb = (cb * cs - cr * sn) * q[1]
    ncr = (cb * sn + cr * cs) * q[1]
    corr = from_ycc(y * q[2], ncb, ncr)
    return c + (corr - c) * m[..., None]


def op_lut(c: np.ndarray, pk: PackedGrade) -> np.ndarray:
    P = pk.params
    L = P[S_LUT]
    if L[3] < 0.5:
        return c
    dmin, dmax = P[S_LUTMIN, :3], P[S_LUTMAX, :3]
    x = np.clip((c - dmin) / (dmax - dmin), 0.0, 1.0).astype(F32)
    n = int(L[0])
    if L[3] < 1.5:
        r = apply_1d(x, pk.lut_tex[0, :n, :3])
    else:
        r = apply_3d(x, pk.lut_tex[:, :, :3].reshape(n, n, n, 3), L[2] > 0.5)
    return _mix(c, r, L[1])


def op_look(c: np.ndarray, P: np.ndarray) -> np.ndarray:
    f = P[S_LOOKF]
    if f[0] > 0.5:
        y = np.clip(luma(c), 0.0, 1.0)
        t = np.clip(y + P[S_SPLITB, 0] * F32(0.5), 0.0, 1.0)
        ws = (F32(1.0) - t) ** 2
        wh = t * t
        sh, hi = P[S_SPLITSH], P[S_SPLITHI]
        c = c + sh[:3] * sh[3] * ws[..., None] + hi[:3] * hi[3] * wh[..., None]
    if f[1] > 0.5:
        t = P[S_TINT]
        c = _mix(c, c * t[:3], t[3])
    if f[2] > 0.5:
        a = P[S_FILM, 0]
        yc = np.clip(luma(c), 0.0, 1.0)
        curve = yc + a * F32(0.8) * (yc * yc * (F32(3.0) - F32(2.0) * yc) - yc)
        c = c + (curve - yc)[..., None]
        y, cb, cr = to_ycc(c)
        y2 = np.clip(y, 0.0, 1.0)
        k = F32(1.0) - a * F32(0.35) * smoothstep(0.6, 1.0, y2)
        c = from_ycc(y, cb * k, cr * k)
        sh_w = ((F32(1.0) - y2) * (F32(1.0) - y2))[..., None]
        hi_w = (y2 * y2)[..., None]
        c = c + a * (F32(0.03) * np.array([-1.0, 0.2, 1.0], F32) * sh_w + F32(0.025) * np.array([1.0, 0.3, -1.0], F32) * hi_w)
    return c.astype(F32)


def pass_b(c: np.ndarray, matte: np.ndarray, pk: PackedGrade, y0: int = 0) -> np.ndarray:
    P = pk.params
    if P[S_WINF, 0] > 0.5:
        c = op_windows(c, P, y0)
    m = clean_matte(matte, P) if P[S_EN1, 2] > 0.5 else matte
    for i in range(3):
        op = int(P[S_ORDB, i])
        if P[S_ENB, op] > 0.5:
            if op == 0:
                r = op_qualifier(c, m, P)
            elif op == 1:
                r = op_lut(c, pk)
            else:
                r = op_look(c, P)
            c = _mix(c, r, P[S_MIXB, op]).astype(F32)
    if P[S_EN1, 1] > 0.5:
        return np.repeat(m[..., None], 3, axis=-1).astype(F32)
    return c


# ---------------------------------------------------------------------------
# Blur helpers (mirror the GPU downsample / gaussian / bilinear upsample)
# ---------------------------------------------------------------------------
def prefilter(img: np.ndarray, threshold: Optional[float]) -> np.ndarray:
    if threshold is None:
        return img
    w = smoothstep(threshold, threshold + 0.15, luma(img))
    return img * w[..., None]


def downsample(img: np.ndarray, f: int, threshold: Optional[float]) -> np.ndarray:
    img = prefilter(img, threshold)
    if f == 1:
        return img.astype(F32)
    h, w = img.shape[:2]
    hs, ws = -(-h // f), -(-w // f)
    pad = np.pad(img, ((0, hs * f - h), (0, ws * f - w), (0, 0)), mode="edge")
    return pad.reshape(hs, f, ws, f, img.shape[2]).mean(axis=(1, 3), dtype=np.float64).astype(F32)


def gaussian(img: np.ndarray, weights: np.ndarray, axis: int) -> np.ndarray:
    r = (len(weights) - 1) // 2
    n = img.shape[axis]
    pw = [(0, 0)] * img.ndim
    pw[axis] = (r, r)
    pad = np.pad(img, pw, mode="edge")
    out = np.zeros_like(img, dtype=F32)
    for k in range(2 * r + 1):
        sl = [slice(None)] * img.ndim
        sl[axis] = slice(k, k + n)
        out += weights[k] * pad[tuple(sl)]
    return out


def blur_small(img: np.ndarray, plan: BlurPlan) -> np.ndarray:
    s = downsample(img, plan.factor, plan.threshold)
    s = gaussian(s, plan.weights, 1)
    s = gaussian(s, plan.weights, 0)
    return s


def upsample(small: np.ndarray, f: int, width: int, height: int) -> np.ndarray:
    hs, ws = small.shape[:2]
    fx = F32(f)
    x = (np.arange(width, dtype=F32) + F32(0.5)) / fx - F32(0.5)
    y = (np.arange(height, dtype=F32) + F32(0.5)) / fx - F32(0.5)
    x0f, y0f = np.floor(x), np.floor(y)
    tx, ty = (x - x0f).astype(F32), (y - y0f).astype(F32)
    x0 = np.clip(x0f.astype(np.int32), 0, ws - 1)
    x1 = np.clip(x0f.astype(np.int32) + 1, 0, ws - 1)
    y0 = np.clip(y0f.astype(np.int32), 0, hs - 1)
    y1 = np.clip(y0f.astype(np.int32) + 1, 0, hs - 1)
    # separable: interpolate along x on the small rows, then along y (same arithmetic as GLSL)
    sx0 = small[:, x0]
    tmp = sx0 + (small[:, x1] - sx0) * tx[None, :, None]
    a = tmp[y0]
    return (a + (tmp[y1] - a) * ty[:, None, None]).astype(F32)


# ---------------------------------------------------------------------------
# Pass C
# ---------------------------------------------------------------------------
def _hash(x: np.ndarray) -> np.ndarray:
    x = x ^ (x >> np.uint32(16))
    x = x * np.uint32(0x7FEB352D)
    x = x ^ (x >> np.uint32(15))
    x = x * np.uint32(0x846CA68B)
    x = x ^ (x >> np.uint32(16))
    return x


def grain_noise(width: int, height: int, P: np.ndarray, seed: int) -> np.ndarray:
    """Grain cells are 'size' pixels at 1080p; the cell index uses exact integer math
    (cell = (2x+1)*108000 // (2*H*size*100)) so GPU and CPU agree on every pixel."""
    g = P[S_GRAIN]
    sc = np.uint64(int(round(float(g[1]))))
    den = np.uint64(2 * height) * sc
    gx = ((np.arange(width, dtype=np.uint64) * 2 + 1) * np.uint64(108000) // den).astype(np.uint32)
    gy = ((np.arange(height, dtype=np.uint64) * 2 + 1) * np.uint64(108000) // den).astype(np.uint32)
    with np.errstate(over="ignore"):
        hs1 = _hash(np.array([seed], dtype=np.uint32))[0]
        hs2 = _hash(np.array([seed + 1], dtype=np.uint32))[0]
        a = _hash(gx[None, :] ^ _hash(gy[:, None] ^ hs1))
        b = _hash(gx[None, :] ^ _hash(gy[:, None] ^ hs2))
    na = (a >> np.uint32(8)).astype(F32) / F32(16777216.0)
    nb = (b >> np.uint32(8)).astype(F32) / F32(16777216.0)
    return na + nb - F32(1.0)


def pass_c(b: np.ndarray, pk: PackedGrade, frame: int = 0, blurred: Optional[Dict[str, np.ndarray]] = None) -> np.ndarray:
    P = pk.params
    h, w = b.shape[:2]
    c = b
    if P[S_EN1, 1] < 0.5 and P[S_EN0, 3] > 0.5:
        base = b
        c = b.copy()
        fx = P[S_FXF]

        def up(kind):
            plan = pk.blurs[kind]
            small = blurred[kind] if blurred and kind in blurred else blur_small(base, plan)
            return upsample(small, plan.factor, w, h)

        if "nr" in pk.blurs:
            d = c - up("nr")
            t = P[S_NR, 1]
            wg = np.exp(-np.sum(d * d, axis=-1) / (F32(2.0) * t * t))
            c = (c - (P[S_NR, 0] * wg)[..., None] * d).astype(F32)
        if "beauty" in pk.blurs:
            bt = P[S_BEAUTY]
            y, cb, cr = to_ycc(base)
            ch = np.sqrt(cb * cb + cr * cr)
            hh = hue_of(cb, cr, ch)
            sat = np.clip(ch * F32(2.0), 0.0, 1.0)
            yl = np.clip(y, 0.0, 1.0)
            x = hh - bt[2] + F32(0.5)
            dist = np.abs(x - np.floor(x) - F32(0.5))
            m = (F32(1.0) - smoothstep(bt[3], bt[3] + F32(0.04), dist))
            m = m * smoothstep(0.02, 0.08, sat) * (F32(1.0) - smoothstep(0.6, 0.85, sat))
            m = m * smoothstep(0.05, 0.15, yl) * (F32(1.0) - smoothstep(0.92, 1.0, yl))
            d = c - up("beauty")
            wg = np.exp(-np.sum(d * d, axis=-1) / (F32(2.0) * bt[1] * bt[1]))
            c = (c - (bt[0] * m * wg)[..., None] * d).astype(F32)
        if "detail" in pk.blurs:
            bl = up("detail")
            d = luma(base) - luma(bl)
            y = np.clip(luma(base), 0.0, 1.0)
            mm = F32(1.0) - np.abs(F32(2.0) * y - F32(1.0))
            c = c + (fx[0] * d * mm)[..., None]
        if "sharp" in pk.blurs:
            c = c + fx[1] * (base - up("sharp"))
        if "soft" in pk.blurs:
            c = _mix(c, up("soft"), fx[2])
        if "glow" in pk.blurs and P[S_GLOW, 3] > 0.5:
            c = c + up("glow") * P[S_GLOW, :3]
        if "hal" in pk.blurs and P[S_HAL, 1] > 0.5:
            c = c + up("hal") * P[S_HAL, 0] * HALATION_TINT
        if "bloom" in pk.blurs and P[S_BLOOM, 1] > 0.5:
            bb = up("bloom") * P[S_BLOOM, 0]
            c = c + bb - c * bb
        if P[S_VIGF, 0] > 0.5:
            v = P[S_VIG]
            k = F32(1.0) + (P[S_VIGF, 1] - F32(1.0)) * v[2]
            ux = ((np.arange(w, dtype=F32) + F32(0.5)) / F32(w) - F32(0.5)) * F32(2.0) * k
            uy = ((np.arange(h, dtype=F32) + F32(0.5)) / F32(h) - F32(0.5)) * F32(2.0)
            r = np.sqrt(ux[None, :] ** 2 + uy[:, None] ** 2) / np.sqrt(k * k + F32(1.0))
            vv = smoothstep(v[1], v[1] + v[3], r)
            c = c * (F32(1.0) - v[0] * vv)[..., None]
        if P[S_GRAIN, 3] > 0.5:
            g = P[S_GRAIN]
            seed = int(frame) if pk.grain_animated else 0
            n = grain_noise(w, h, P, seed)
            y = np.clip(luma(c), 0.0, 1.0)
            t = F32(2.0) * y - F32(1.0)
            resp = F32(1.0) - g[2] * t * t
            c = c + (g[0] * F32(0.1) * n * resp)[..., None]
        c = _mix(base, c, fx[3])
    if P[S_EN1, 1] < 0.5 and P[S_EN1, 0] > 0.5:
        io = P[S_IO]
        c = cm.decode(c, int(io[1]))
        if P[S_EN1, 3] < 0.5:
            c = cm.apply_matrix(c, P[S_MOUT0:S_MOUT0 + 3, :3])
        if P[S_TONE, 0] > 0.5:
            c = tone_shoulder(c, P[S_TONE, 1])
        c = cm.encode(c, int(io[2]))
    return np.ascontiguousarray(c, dtype=F32)


def tone_shoulder(c: np.ndarray, knee) -> np.ndarray:
    """HDR -> SDR highlight roll-off on the largest channel (keeps hue).
    Identity below ``knee``; above it the excess is compressed so the curve
    meets 1.0 asymptotically with a continuous slope."""
    k = F32(knee)
    d = F32(1.0) - k
    m = np.max(c, axis=-1)
    e = np.maximum(m - k, F32(0.0))
    f = k + d * e / (e + d)
    scale = np.where(m > k, f / np.maximum(m, F32(1e-6)), F32(1.0))
    return (c * scale[..., None]).astype(F32)


def _strips(h: int, threads: int):
    n = max(1, min(threads, h // 64))
    step = -(-h // n)
    return [(i, min(h, i + step)) for i in range(0, h, step)]


def render(src: np.ndarray, pk: PackedGrade, frame: int = 0, threads: int = 0) -> np.ndarray:
    """Full CPU render. ``src`` is (H, W, 3|4) bottom-up; returns (H, W, 3) float32.

    Per-pixel passes run in horizontal strips on a thread pool (numpy releases
    the GIL), which does not change the result.
    """
    h = src.shape[0]
    if threads <= 0:
        import os
        threads = min(8, os.cpu_count() or 1)
    strips = _strips(h, threads)
    if len(strips) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(len(strips)) as ex:
            parts = list(ex.map(lambda s: pass_a(src[s[0]:s[1]], pk), strips))
        a = np.concatenate([p[0] for p in parts], axis=0)
        matte = np.concatenate([p[1] for p in parts], axis=0)
    else:
        a, matte = pass_a(src, pk)
    if "qual" in pk.blurs:
        plan = pk.blurs["qual"]
        mh, mw = matte.shape
        small = blur_small(matte[..., None], plan)
        matte = upsample(small, plan.factor, mw, mh)[..., 0]
    if len(strips) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(len(strips)) as ex:
            b = np.concatenate(list(ex.map(lambda s: pass_b(a[s[0]:s[1]], matte[s[0]:s[1]], pk, s[0]), strips)), axis=0)
    else:
        b = pass_b(a, matte, pk)
    return pass_c(b, pk, frame)


def render_pixels(rgb: np.ndarray, pk: PackedGrade) -> Tuple[np.ndarray, np.ndarray]:
    """Pass A only, for an arbitrary pixel list ``(N, 3)``. Used by eyedroppers."""
    a, m = pass_a(rgb.reshape(-1, 1, 3), pk)
    return a.reshape(-1, 3), m.reshape(-1)
