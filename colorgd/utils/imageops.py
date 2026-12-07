"""numpy image helpers (resize, conversions). Thread safe, no bpy."""
from __future__ import annotations

from typing import Tuple

import numpy as np

F32 = np.float32


def int_scale(dtype) -> float:
    """1 / max code value for integer pixel data (uint8 / uint16)."""
    return 1.0 / 255.0 if np.dtype(dtype) == np.uint8 else 1.0 / 65535.0


def to_float(arr: np.ndarray, out: "np.ndarray | None" = None) -> np.ndarray:
    """Integer pixels (raw decoded video) -> float32 in [0, 1]; float input is returned
    unchanged.  ``out`` lets callers reuse a buffer (much faster than a fresh
    allocation for large frames)."""
    if arr.dtype.kind == "f":
        return arr
    if out is None:
        out = np.empty(arr.shape, F32)
    np.multiply(arr, F32(int_scale(arr.dtype)), out=out)
    return out


def fit_size(w: int, h: int, max_side: int) -> Tuple[int, int]:
    if max_side <= 0 or max(w, h) <= max_side:
        return w, h
    s = max_side / float(max(w, h))
    return max(1, int(round(w * s))), max(1, int(round(h * s)))


def resize(img: np.ndarray, w: int, h: int) -> np.ndarray:
    """Area-average by an integer factor, then bilinear to the exact size."""
    sh, sw = img.shape[:2]
    if (sw, sh) == (w, h):
        return img.astype(F32, copy=False)
    f = max(1, min(sw // max(w, 1), sh // max(h, 1)))
    if f > 1:
        hh, ww = (sh // f) * f, (sw // f) * f
        img = img[:hh, :ww].reshape(hh // f, f, ww // f, f, -1).mean(axis=(1, 3), dtype=np.float64).astype(F32)
        sh, sw = img.shape[:2]
    if (sw, sh) == (w, h):
        return img
    x = (np.arange(w, dtype=np.float64) + 0.5) * (sw / w) - 0.5
    y = (np.arange(h, dtype=np.float64) + 0.5) * (sh / h) - 0.5
    x0 = np.clip(np.floor(x).astype(np.int64), 0, sw - 1)
    y0 = np.clip(np.floor(y).astype(np.int64), 0, sh - 1)
    x1 = np.clip(x0 + 1, 0, sw - 1)
    y1 = np.clip(y0 + 1, 0, sh - 1)
    tx = np.clip(x - np.floor(x), 0, 1).astype(F32)[None, :, None]
    ty = np.clip(y - np.floor(y), 0, 1).astype(F32)[:, None, None]
    r0 = img[y0]
    r1 = img[y1]
    a = r0[:, x0] + (r0[:, x1] - r0[:, x0]) * tx
    b = r1[:, x0] + (r1[:, x1] - r1[:, x0]) * tx
    return (a + (b - a) * ty).astype(F32)


def to_rgba(img: np.ndarray) -> np.ndarray:
    if img.shape[-1] == 4:
        return np.ascontiguousarray(img, dtype=F32)
    out = np.ones(img.shape[:2] + (4,), dtype=F32)
    out[..., :3] = img[..., :3]
    return out


def crop_center(img: np.ndarray, aspect: float) -> np.ndarray:
    h, w = img.shape[:2]
    if w / float(h) > aspect:
        nw = int(h * aspect)
        x0 = (w - nw) // 2
        return img[:, x0:x0 + nw]
    nh = int(w / aspect)
    y0 = (h - nh) // 2
    return img[y0:y0 + nh]
