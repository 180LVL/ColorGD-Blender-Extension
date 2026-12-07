"""Exposure false colour.  Pure numpy, no ``bpy``.

The graded, display-encoded signal (Rec.709 luma, 0-100 %) is mapped to colour
bands; levels outside every band are shown as greyscale.  One table drives the
GPU shader (``glsl``), the CPU twin (``apply``) and the viewer legend, so they
cannot disagree.

Levels are display code values: 18 % grey reads ~41 % (Rec.709) / ~46 % (sRGB),
so the green band covers both; one stop over grey (typical lit skin) lands in
the pink band.
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np

KR, KG, KB = 0.2126, 0.7152, 0.0722

# (low %, high %, (r, g, b) display colour, legend label)
BANDS: Tuple[Tuple[float, float, Tuple[float, float, float], str], ...] = (
    (-1000.0, 2.5, (0.45, 0.0, 0.6), "Crushed black"),
    (2.5, 10.0, (0.0, 0.35, 1.0), "Deep shadow"),
    (40.0, 48.0, (0.15, 0.75, 0.2), "Middle grey (18%)"),
    (54.0, 60.0, (1.0, 0.45, 0.7), "Skin (+1 stop)"),
    (92.0, 99.0, (1.0, 0.9, 0.0), "Near clip"),
    (99.0, 1000.0, (1.0, 0.0, 0.0), "Clipped"),
)


def apply(display_rgb: np.ndarray) -> np.ndarray:
    """CPU twin of the shader: (..., 3) display values -> (..., 3) false colour."""
    c = np.asarray(display_rgb, dtype=np.float32)[..., :3]
    y = c[..., 0] * KR + c[..., 1] * KG + c[..., 2] * KB
    pct = y * 100.0
    g = np.clip(y, 0.0, 1.0) * 0.85
    out = np.repeat(g[..., None], 3, axis=-1).astype(np.float32)
    for lo, hi, col, _lab in BANDS:
        m = (pct >= lo) & (pct < hi)
        out[m] = np.asarray(col, np.float32)
    return out


def glsl() -> str:
    """``vec3 false_color(vec3 c)`` for the display shader."""
    lines = ["vec3 false_color(vec3 c) {",
             "  float y = dot(c, vec3(%.4f, %.4f, %.4f));" % (KR, KG, KB),
             "  float p = y * 100.0;"]
    for lo, hi, col, _lab in BANDS:
        lines.append("  if (p >= %.4f && p < %.4f) return vec3(%.4f, %.4f, %.4f);" % ((lo, hi) + tuple(col)))
    lines.append("  return vec3(clamp(y, 0.0, 1.0) * 0.85);")
    lines.append("}")
    return "\n".join(lines) + "\n"


def legend() -> List[Tuple[str, str, Tuple[float, float, float]]]:
    """(range text, label, colour) rows, darkest first."""
    rows = []
    for lo, hi, col, lab in BANDS:
        if lo < 0:
            rng = "< %g%%" % hi
        elif hi > 100:
            rng = "> %g%%" % lo
        else:
            rng = "%g-%g%%" % (lo, hi)
        rows.append((rng, lab, col))
    return rows
