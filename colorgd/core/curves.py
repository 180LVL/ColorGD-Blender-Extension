"""Curve evaluation and baking.

Curves are edited as control points and baked to dense tables.  GPU and CPU
both sample the *same* baked tables with the same linear interpolation, which
keeps preview and export identical.
"""
from __future__ import annotations

from typing import List, Sequence

import numpy as np

CURVE_SAMPLES = 1024
HUE_SAMPLES = 360


def _monotone_tangents(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Fritsch-Carlson tangents: smooth, never overshoots between points."""
    n = len(x)
    d = np.diff(y) / np.maximum(np.diff(x), 1e-9)
    m = np.zeros(n)
    if n == 2:
        m[:] = d[0]
        return m
    m[0] = d[0]
    m[-1] = d[-1]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] <= 0:
            m[i] = 0.0
        else:
            w1 = 2 * (x[i + 1] - x[i]) + (x[i] - x[i - 1])
            w2 = (x[i + 1] - x[i]) + 2 * (x[i] - x[i - 1])
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    return m


def _hermite(xs: np.ndarray, x: np.ndarray, y: np.ndarray, m: np.ndarray) -> np.ndarray:
    idx = np.clip(np.searchsorted(x, xs, side="right") - 1, 0, len(x) - 2)
    x0, x1 = x[idx], x[idx + 1]
    h = np.maximum(x1 - x0, 1e-9)
    t = np.clip((xs - x0) / h, 0.0, 1.0)
    t2, t3 = t * t, t * t * t
    return ((2 * t3 - 3 * t2 + 1) * y[idx] + (t3 - 2 * t2 + t) * h * m[idx]
            + (-2 * t3 + 3 * t2) * y[idx + 1] + (t3 - t2) * h * m[idx + 1])


def evaluate(points: Sequence[Sequence[float]], xs: np.ndarray, smooth: bool = True,
             periodic: bool = False, neutral=None) -> np.ndarray:
    """Evaluate a curve defined by control points at positions ``xs`` (0..1)."""
    pts = sorted(((float(p[0]), float(p[1])) for p in points), key=lambda p: p[0])
    xs = np.asarray(xs, dtype=np.float64)
    if not pts:
        return xs.copy() if neutral is None else np.full_like(xs, float(neutral))
    if len(pts) == 1:
        return np.full_like(xs, pts[0][1])
    x = np.array([p[0] for p in pts])
    y = np.array([p[1] for p in pts])
    if periodic:
        # replicate one period on each side so the curve wraps around the hue circle
        x = np.concatenate([x - 1.0, x, x + 1.0])
        y = np.concatenate([y, y, y])
    else:
        # dedupe identical x
        keep = np.concatenate([[True], np.diff(x) > 1e-6])
        x, y = x[keep], y[keep]
        if len(x) == 1:
            return np.full_like(xs, y[0])
    if smooth and len(x) > 2:
        m = _monotone_tangents(x, y)
        out = _hermite(np.clip(xs, x[0], x[-1]), x, y, m)
    else:
        out = np.interp(xs, x, y)
    if not periodic:
        out = np.where(xs < x[0], y[0], np.where(xs > x[-1], y[-1], out))
    return out


def bake(points, smooth: bool, periodic: bool, neutral, samples: int) -> np.ndarray:
    if periodic:
        xs = np.arange(samples, dtype=np.float64) / samples
    else:
        xs = np.linspace(0.0, 1.0, samples)
    return evaluate(points, xs, smooth, periodic, neutral).astype(np.float32)


def insert_point(points: List[List[float]], x: float, y: float) -> int:
    points.append([float(x), float(y)])
    points.sort(key=lambda p: p[0])
    for i, p in enumerate(points):
        if p[0] == float(x) and p[1] == float(y):
            return i
    return len(points) - 1
