"""Reference colour math shared by the CPU pipeline, the parameter packer and tests.

Every formula in this module has a 1:1 GLSL twin in ``gpu/grading_shader.py``.
Keep both in sync: the GPU/CPU parity tests compare them numerically.

All array functions take and return ``float32`` numpy arrays whose last axis is
RGB (or scalar arrays for the transfer functions).
"""
from __future__ import annotations

import math
from typing import Dict, Tuple

import numpy as np

F32 = np.float32

# ---------------------------------------------------------------------------
# Luma / YCbCr (Rec.709 coefficients)
# ---------------------------------------------------------------------------
KR, KG, KB = 0.2126, 0.7152, 0.0722
CB_DIV = 1.8556  # 2 * (1 - KB)
CR_DIV = 1.5748  # 2 * (1 - KR)


def luma(c: np.ndarray) -> np.ndarray:
    return c[..., 0] * F32(KR) + c[..., 1] * F32(KG) + c[..., 2] * F32(KB)


# Skin tones of every complexion sit near one YCbCr hue (the vectorscope "skin line").
SKIN_HUE_DEG = 126.0


def to_ycc(c: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    y = luma(c)
    return y, (c[..., 2] - y) / F32(CB_DIV), (c[..., 0] - y) / F32(CR_DIV)


def from_ycc(y: np.ndarray, cb: np.ndarray, cr: np.ndarray) -> np.ndarray:
    r = y + F32(CR_DIV) * cr
    b = y + F32(CB_DIV) * cb
    g = (y - F32(KR) * r - F32(KB) * b) / F32(KG)
    return np.stack([r, g, b], axis=-1).astype(F32, copy=False)


def hue_of(cb: np.ndarray, cr: np.ndarray, chroma: np.ndarray) -> np.ndarray:
    """Hue in turns [0, 1) measured as the YCbCr angle (vectorscope orientation)."""
    h = np.where(chroma > F32(1e-8), np.arctan2(cr, cb) / F32(2.0 * math.pi), F32(0.0)).astype(F32)
    return (h - np.floor(h)).astype(F32)


def rgb_delta_from_chroma(cb: float, cr: float) -> Tuple[float, float, float]:
    """RGB offset with zero luma whose chroma is (cb, cr). Used by colour wheels."""
    r = CR_DIV * cr
    b = CB_DIV * cb
    g = (-KR * r - KB * b) / KG
    return r, g, b


def chroma_from_rgb(r: float, g: float, b: float) -> Tuple[float, float]:
    y = KR * r + KG * g + KB * b
    return (b - y) / CB_DIV, (r - y) / CR_DIV


def smoothstep(e0, e1, x):
    t = np.clip((x - F32(e0)) / F32(e1 - e0), 0.0, 1.0).astype(F32)
    return t * t * (F32(3.0) - F32(2.0) * t)


def smoothstep_v(e0, e1, x):
    """smoothstep with array edges."""
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0).astype(F32)
    return t * t * (F32(3.0) - F32(2.0) * t)


# ---------------------------------------------------------------------------
# Transfer functions
# ---------------------------------------------------------------------------
TF_LINEAR = 0
TF_SRGB = 1
TF_BT1886 = 2
TF_GAMMA22 = 3
TF_ACESCCT = 4
TF_SLOG3 = 5
TF_CLOG3 = 6
TF_VLOG = 7
TF_LOGC3 = 8
TF_PQ = 9    # SMPTE ST 2084 / Rec.2100 PQ
TF_HLG = 10  # ARIB STD-B67 / Rec.2100 HLG

# HDR scaling: linear 1.0 = HDR reference white (BT.2408: 203 cd/m2 for PQ,
# 75 % signal for HLG), so SDR and HDR sources sit at the same level.
PQ_REF_NITS = 203.0
PQ_M1, PQ_M2 = 2610.0 / 16384.0, 2523.0 / 4096.0 * 128.0
PQ_C1, PQ_C2, PQ_C3 = 3424.0 / 4096.0, 2413.0 / 4096.0 * 32.0, 2392.0 / 4096.0 * 32.0
HLG_A, HLG_B, HLG_C = 0.17883277, 0.28466892, 0.55991073
HLG_REF = (math.exp((0.75 - HLG_C) / HLG_A) + HLG_B) / 12.0  # scene light at 75 % signal (~0.265)
PQ_PEAK = 10000.0 / PQ_REF_NITS   # largest value PQ can carry (~49.3)
HLG_PEAK = 1.0 / HLG_REF           # largest value HLG can carry (~3.77)

LOG2_10 = 3.321928094887362   # log2(10)
LOG10_2 = 0.30102999566398120  # log10(2)


def _exp10(x):
    return np.exp2(x * F32(LOG2_10)).astype(F32)


def _log10(x):
    return (np.log2(x) * F32(LOG10_2)).astype(F32)


def decode(x: np.ndarray, tf: int) -> np.ndarray:
    """Encoded signal -> scene linear."""
    x = np.asarray(x, dtype=F32)
    if tf == TF_LINEAR:
        return x
    if tf in (TF_SRGB, TF_BT1886, TF_GAMMA22):
        a = np.abs(x)
        s = np.sign(x).astype(F32)
        if tf == TF_SRGB:
            r = np.where(a <= F32(0.04045), a / F32(12.92),
                         np.power((a + F32(0.055)) / F32(1.055), F32(2.4)))
        elif tf == TF_BT1886:
            r = np.power(a, F32(2.4))
        else:
            r = np.power(a, F32(2.2))
        return (s * r).astype(F32)
    if tf == TF_ACESCCT:
        return np.where(x <= F32(0.155251141552511),
                        (x - F32(0.0729055341958355)) / F32(10.5402377416545),
                        np.exp2(x * F32(17.52) - F32(9.72))).astype(F32)
    if tf == TF_SLOG3:
        return np.where(x >= F32(171.2102946929 / 1023.0),
                        _exp10((x * F32(1023.0) - F32(420.0)) / F32(261.5)) * F32(0.19) - F32(0.01),
                        (x * F32(1023.0) - F32(95.0)) * F32(0.01125) / F32(171.2102946929 - 95.0)).astype(F32)
    if tf == TF_CLOG3:
        lo = -(_exp10((F32(0.12783901) - x) / F32(0.36726845)) - F32(1.0)) / F32(14.98325)
        mid = (x - F32(0.12512219)) / F32(1.9754798)
        hi = (_exp10((x - F32(0.12240537)) / F32(0.36726845)) - F32(1.0)) / F32(14.98325)
        r = np.where(x < F32(0.097465473), lo, np.where(x <= F32(0.15277891), mid, hi))
        return (r * F32(0.9)).astype(F32)
    if tf == TF_VLOG:
        return np.where(x < F32(0.181), (x - F32(0.125)) / F32(5.6),
                        _exp10((x - F32(0.598206)) / F32(0.241514)) - F32(0.00873)).astype(F32)
    if tf == TF_LOGC3:
        cut = F32(5.367655 * 0.010591 + 0.092809)
        return np.where(x > cut,
                        (_exp10((x - F32(0.385537)) / F32(0.247190)) - F32(0.052272)) / F32(5.555556),
                        (x - F32(0.092809)) / F32(5.367655)).astype(F32)
    if tf == TF_PQ:
        e = np.power(np.clip(x, 0.0, 1.0), F32(1.0 / PQ_M2))
        y = np.power(np.maximum(e - F32(PQ_C1), 0.0) / (F32(PQ_C2) - F32(PQ_C3) * e), F32(1.0 / PQ_M1))
        return (y * F32(10000.0 / PQ_REF_NITS)).astype(F32)
    if tf == TF_HLG:
        x = np.clip(x, 0.0, 1.0)
        lo = x * x / F32(3.0)
        hi = (np.exp((np.maximum(x, F32(0.5)) - F32(HLG_C)) / F32(HLG_A)) + F32(HLG_B)) / F32(12.0)
        return (np.where(x <= F32(0.5), lo, hi) / F32(HLG_REF)).astype(F32)
    raise ValueError("unknown transfer %r" % tf)


def encode(x: np.ndarray, tf: int) -> np.ndarray:
    """Scene linear -> encoded signal."""
    x = np.asarray(x, dtype=F32)
    if tf == TF_LINEAR:
        return x
    if tf in (TF_SRGB, TF_BT1886, TF_GAMMA22):
        a = np.abs(x)
        s = np.sign(x).astype(F32)
        if tf == TF_SRGB:
            r = np.where(a <= F32(0.0031308), a * F32(12.92),
                         F32(1.055) * np.power(a, F32(1.0 / 2.4)) - F32(0.055))
        elif tf == TF_BT1886:
            r = np.power(a, F32(1.0 / 2.4))
        else:
            r = np.power(a, F32(1.0 / 2.2))
        return (s * r).astype(F32)
    if tf == TF_ACESCCT:
        return np.where(x <= F32(0.0078125),
                        F32(10.5402377416545) * x + F32(0.0729055341958355),
                        (np.log2(np.maximum(x, F32(1e-10))) + F32(9.72)) / F32(17.52)).astype(F32)
    if tf == TF_SLOG3:
        return np.where(x >= F32(0.01125),
                        (F32(420.0) + _log10(np.maximum((x + F32(0.01)) / F32(0.19), F32(1e-10))) * F32(261.5)) / F32(1023.0),
                        (x * F32(171.2102946929 - 95.0) / F32(0.01125) + F32(95.0)) / F32(1023.0)).astype(F32)
    if tf == TF_CLOG3:
        v = x / F32(0.9)
        lo = -F32(0.36726845) * _log10(np.maximum(-v * F32(14.98325) + F32(1.0), F32(1e-10))) + F32(0.12783901)
        mid = F32(1.9754798) * v + F32(0.12512219)
        hi = F32(0.36726845) * _log10(np.maximum(v * F32(14.98325) + F32(1.0), F32(1e-10))) + F32(0.12240537)
        return np.where(v < F32(-0.014), lo, np.where(v <= F32(0.014), mid, hi)).astype(F32)
    if tf == TF_VLOG:
        return np.where(x < F32(0.01), F32(5.6) * x + F32(0.125),
                        F32(0.241514) * _log10(np.maximum(x + F32(0.00873), F32(1e-10))) + F32(0.598206)).astype(F32)
    if tf == TF_LOGC3:
        return np.where(x > F32(0.010591),
                        F32(0.247190) * _log10(np.maximum(F32(5.555556) * x + F32(0.052272), F32(1e-10))) + F32(0.385537),
                        F32(5.367655) * x + F32(0.092809)).astype(F32)
    if tf == TF_PQ:
        y = np.clip(x * F32(PQ_REF_NITS / 10000.0), 0.0, 1.0)
        p = np.power(y, F32(PQ_M1))
        return np.power((F32(PQ_C1) + F32(PQ_C2) * p) / (F32(1.0) + F32(PQ_C3) * p), F32(PQ_M2)).astype(F32)
    if tf == TF_HLG:
        e = np.clip(x * F32(HLG_REF), 0.0, 1.0)
        lo = np.sqrt(F32(3.0) * e)
        hi = F32(HLG_A) * np.log(np.maximum(F32(12.0) * e - F32(HLG_B), F32(1e-10))) + F32(HLG_C)
        return np.where(e <= F32(1.0 / 12.0), lo, hi).astype(F32)
    raise ValueError("unknown transfer %r" % tf)


# ---------------------------------------------------------------------------
# Gamuts (CIE xy primaries and white point)
# ---------------------------------------------------------------------------
D65 = (0.3127, 0.3290)
ACES_WHITE = (0.32168, 0.33767)

GAMUTS: Dict[str, Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float], Tuple[float, float]]] = {
    "REC709": ((0.64, 0.33), (0.30, 0.60), (0.15, 0.06), D65),
    "REC2020": ((0.708, 0.292), (0.170, 0.797), (0.131, 0.046), D65),
    "P3D65": ((0.680, 0.320), (0.265, 0.690), (0.150, 0.060), D65),
    "SGAMUT3CINE": ((0.766, 0.275), (0.225, 0.800), (0.089, -0.087), D65),
    "VGAMUT": ((0.730, 0.280), (0.165, 0.840), (0.100, -0.030), D65),
    "AWG3": ((0.684, 0.313), (0.221, 0.848), (0.0861, -0.102), D65),
    "CINEMAGAMUT": ((0.74, 0.27), (0.17, 1.14), (0.08, -0.10), D65),
    "AP0": ((0.7347, 0.2653), (0.0, 1.0), (0.0001, -0.0770), ACES_WHITE),
    "AP1": ((0.713, 0.293), (0.165, 0.830), (0.128, 0.044), ACES_WHITE),
}

_BRADFORD = np.array([[0.8951, 0.2664, -0.1614],
                      [-0.7502, 1.7135, 0.0367],
                      [0.0389, -0.0685, 1.0296]], dtype=np.float64)


def _xy_to_xyz(xy):
    x, y = xy
    return np.array([x / y, 1.0, (1.0 - x - y) / y], dtype=np.float64)


def rgb_to_xyz_matrix(gamut: str) -> np.ndarray:
    r, g, b, w = GAMUTS[gamut]
    m = np.stack([_xy_to_xyz(r), _xy_to_xyz(g), _xy_to_xyz(b)], axis=1)
    s = np.linalg.solve(m, _xy_to_xyz(w))
    return m * s[None, :]


def _adaptation(src_w, dst_w) -> np.ndarray:
    if abs(src_w[0] - dst_w[0]) < 1e-9 and abs(src_w[1] - dst_w[1]) < 1e-9:
        return np.eye(3)
    s = _BRADFORD @ _xy_to_xyz(src_w)
    d = _BRADFORD @ _xy_to_xyz(dst_w)
    return np.linalg.inv(_BRADFORD) @ np.diag(d / s) @ _BRADFORD


def gamut_matrix(src: str, dst: str) -> np.ndarray:
    """3x3 matrix converting linear RGB in ``src`` gamut to linear ``dst`` (Bradford)."""
    if src == dst:
        return np.eye(3, dtype=np.float32)
    m = np.linalg.inv(rgb_to_xyz_matrix(dst)) @ _adaptation(GAMUTS[src][3], GAMUTS[dst][3]) @ rgb_to_xyz_matrix(src)
    return m.astype(np.float32)


def apply_matrix(c: np.ndarray, m: np.ndarray) -> np.ndarray:
    m = m.astype(F32)
    r = c[..., 0] * m[0, 0] + c[..., 1] * m[0, 1] + c[..., 2] * m[0, 2]
    g = c[..., 0] * m[1, 0] + c[..., 1] * m[1, 1] + c[..., 2] * m[1, 2]
    b = c[..., 0] * m[2, 0] + c[..., 1] * m[2, 1] + c[..., 2] * m[2, 2]
    return np.stack([r, g, b], axis=-1).astype(F32, copy=False)


# ---------------------------------------------------------------------------
# White balance
# ---------------------------------------------------------------------------
def white_balance_gains(temperature: float, tint: float) -> Tuple[float, float, float]:
    """Luminance-normalised RGB gains for the Temperature / Tint controls (-100..100)."""
    t = temperature / 100.0
    n = tint / 100.0
    gr = 2.0 ** (0.40 * t + 0.15 * n)
    gg = 2.0 ** (-0.30 * n)
    gb = 2.0 ** (-0.40 * t + 0.15 * n)
    y = KR * gr + KG * gg + KB * gb
    return gr / y, gg / y, gb / y


def solve_white_balance(rgb_linear: Tuple[float, float, float]) -> Tuple[float, float]:
    """Find Temperature/Tint that make ``rgb_linear`` neutral (coarse-to-fine search)."""
    r, g, b = (max(float(v), 1e-6) for v in rgb_linear)

    def err(t, n):
        gr, gg, gb = white_balance_gains(t, n)
        cr, cg, cb = r * gr, g * gg, b * gb
        m = (cr + cg + cb) / 3.0
        return ((cr - m) ** 2 + (cg - m) ** 2 + (cb - m) ** 2) / max(m * m, 1e-12)

    best = (0.0, 0.0)
    best_e = err(0.0, 0.0)
    step = 20.0
    centre = (0.0, 0.0)
    for _ in range(7):
        for i in range(-5, 6):
            for j in range(-5, 6):
                t = min(100.0, max(-100.0, centre[0] + i * step))
                n = min(100.0, max(-100.0, centre[1] + j * step))
                e = err(t, n)
                if e < best_e:
                    best_e, best = e, (t, n)
        centre = best
        step /= 4.0
    return best
