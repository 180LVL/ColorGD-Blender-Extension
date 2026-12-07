"""Scope computation from real (graded) image data.  numpy only, thread safe.

Input is the display-referred output of the grading pipeline (H, W, 3),
bottom row first.  Outputs are RGBA float images ready to upload as textures.
"""
from __future__ import annotations

from typing import Dict

import numpy as np

from .color_math import CB_DIV, CR_DIV, KB, KG, KR

F32 = np.float32


def _density(idx_x: np.ndarray, idx_y: np.ndarray, w: int, h: int) -> np.ndarray:
    flat = idx_y.ravel() * w + idx_x.ravel()
    counts = np.bincount(flat, minlength=w * h).astype(F32).reshape(h, w)
    return counts


def _tone(d: np.ndarray, gain: float) -> np.ndarray:
    m = max(float(np.percentile(d[d > 0], 99.5)) if np.any(d > 0) else 1.0, 1.0)
    return np.clip(np.log1p(d * (gain / m) * 8.0) / np.log1p(8.0), 0.0, 1.0).astype(F32)


def waveform(img: np.ndarray, bins_x: int = 360, bins_y: int = 256, gain: float = 1.0) -> np.ndarray:
    h, w = img.shape[:2]
    y = np.clip(img[..., 0] * KR + img[..., 1] * KG + img[..., 2] * KB, 0.0, 1.0)
    xs = (np.arange(w) * bins_x // w).astype(np.int64)
    ix = np.broadcast_to(xs[None, :], (h, w))
    iy = np.round(y * (bins_y - 1)).astype(np.int64)
    t = _tone(_density(ix, iy, bins_x, bins_y), gain)
    out = np.zeros((bins_y, bins_x, 4), F32)
    out[..., 0] = t * 0.75
    out[..., 1] = t * 0.95
    out[..., 2] = t * 0.80
    out[..., 3] = t
    return out


def parade(img: np.ndarray, bins_x: int = 240, bins_y: int = 256, gain: float = 1.0) -> np.ndarray:
    h, w = img.shape[:2]
    xs = (np.arange(w) * bins_x // w).astype(np.int64)
    ix = np.broadcast_to(xs[None, :], (h, w))
    out = np.zeros((bins_y, bins_x * 3, 4), F32)
    colors = ((1.0, 0.25, 0.25), (0.3, 1.0, 0.35), (0.35, 0.55, 1.0))
    for ch in range(3):
        iy = np.round(np.clip(img[..., ch], 0.0, 1.0) * (bins_y - 1)).astype(np.int64)
        t = _tone(_density(ix, iy, bins_x, bins_y), gain)
        sl = out[:, ch * bins_x:(ch + 1) * bins_x]
        for k in range(3):
            sl[..., k] = t * colors[ch][k]
        sl[..., 3] = t
    return out


def vectorscope(img: np.ndarray, size: int = 256, gain: float = 1.0) -> np.ndarray:
    c = np.clip(img, 0.0, 1.0)
    y = c[..., 0] * KR + c[..., 1] * KG + c[..., 2] * KB
    cb = (c[..., 2] - y) / CB_DIV
    cr = (c[..., 0] - y) / CR_DIV
    ix = np.clip(np.round((cb + 0.5) * (size - 1)), 0, size - 1).astype(np.int64)
    iy = np.clip(np.round((cr + 0.5) * (size - 1)), 0, size - 1).astype(np.int64)
    t = _tone(_density(ix, iy, size, size), gain)
    # colour each bin by its own chroma direction
    v = (np.arange(size, dtype=F32) / (size - 1) - 0.5)
    gcb, gcr = np.meshgrid(v, v)
    r = 0.5 + CR_DIV * gcr
    b = 0.5 + CB_DIV * gcb
    g = (0.5 - KR * r - KB * b) / KG
    col = np.clip(np.stack([r, g, b], -1) * 0.7 + 0.45, 0.0, 1.0)
    out = np.zeros((size, size, 4), F32)
    out[..., :3] = col * t[..., None]
    out[..., 3] = t
    return out


def histogram(img: np.ndarray, bins: int = 256) -> np.ndarray:
    """(4, bins) normalised counts for R, G, B, Luma."""
    c = np.clip(img, 0.0, 1.0)
    y = c[..., 0] * KR + c[..., 1] * KG + c[..., 2] * KB
    out = np.zeros((4, bins), F32)
    for i, ch in enumerate((c[..., 0], c[..., 1], c[..., 2], y)):
        out[i] = np.bincount(np.round(ch.ravel() * (bins - 1)).astype(np.int64), minlength=bins)[:bins]
    m = max(float(np.percentile(out[:3], 99.0)), 1.0)
    return np.clip(out / m, 0.0, 1.0)


def compute_all(img: np.ndarray, mode: str, gain: float = 1.0) -> Dict[str, np.ndarray]:
    if mode == "WAVEFORM":
        return {"image": waveform(img, gain=gain)}
    if mode == "PARADE":
        return {"image": parade(img, gain=gain)}
    if mode == "VECTORSCOPE":
        return {"image": vectorscope(img, gain=gain)}
    return {"hist": histogram(img)}
