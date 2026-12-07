"""Delivery QC: signal-level checks on the graded output.  Pure numpy, no ``bpy``.

Input is the graded, display-encoded frame *before* it is clipped for the file
(values below 0 or above 1 are exactly what the encoder will clip away).

Standards:
* ``EBU_R103`` - EBU R 103 (broadcast): R, G, B within -5 % .. 105 % and luma
  within -1 % .. 103 %; up to 1 % of the picture area outside is tolerated.
* ``STRICT``   - every pixel inside 0 .. 100 % (web / streaming masters).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Tuple

import numpy as np

KR, KG, KB = 0.2126, 0.7152, 0.0722
STANDARDS = {
    # rgb low, rgb high, luma low, luma high, tolerated area fraction
    "EBU_R103": (-0.05, 1.05, -0.01, 1.03, 0.01),
    "STRICT": (0.0, 1.0, 0.0, 1.0, 0.0),
}
EPS = 1e-4


@dataclass
class QCResult:
    standard: str
    out_of_range: float   # fraction of pixels outside the standard's limits
    passed: bool
    clipped: float        # fraction with any channel >= 100 % (blown highlights)
    crushed: float        # fraction with luma <= 0 % (crushed blacks)
    luma_min: float       # %
    luma_max: float       # %
    luma_avg: float       # %
    cast: Tuple[float, float, float]  # mean R, G, B of near-neutral pixels minus their luma (%)
    max_chroma: float     # 99.9th percentile chroma (%)


def check(display_rgb: np.ndarray, standard: str = "EBU_R103") -> QCResult:
    lo, hi, ylo, yhi, tol = STANDARDS[standard]
    c = np.asarray(display_rgb, dtype=np.float32)[..., :3].reshape(-1, 3)
    n = max(1, c.shape[0])
    y = c[:, 0] * KR + c[:, 1] * KG + c[:, 2] * KB
    bad = (c.min(axis=1) < lo - EPS) | (c.max(axis=1) > hi + EPS) | (y < ylo - EPS) | (y > yhi + EPS)
    frac = float(bad.sum()) / n
    clipped = float((c.max(axis=1) >= 1.0 - EPS).sum()) / n
    crushed = float((y <= EPS).sum()) / n
    d = c - y[:, None]
    chroma = np.sqrt((d * d).sum(axis=1))
    neutral = (chroma < 0.06) & (y > 0.08) & (y < 0.92)
    if neutral.sum() >= max(16, n // 1000):
        cast = tuple(float(v) * 100.0 for v in d[neutral].mean(axis=0))
    else:
        cast = (math.nan, math.nan, math.nan)
    return QCResult(standard, frac, frac <= tol + 1e-12, clipped, crushed,
                    float(y.min()) * 100.0, float(y.max()) * 100.0, float(y.mean()) * 100.0, cast,
                    float(np.percentile(chroma, 99.9)) * 100.0)


def report(r: QCResult) -> List[Tuple[str, str, str]]:
    """(label, value, state) rows; state is OK, WARN or FAIL."""
    lo, hi, ylo, yhi, tol = STANDARDS[r.standard]
    name = {"EBU_R103": "EBU R103", "STRICT": "Strict 0-100%"}[r.standard]
    rows = [("%s legal" % name, "%s (%.2f%% outside, %.0f%% allowed)" % ("PASS" if r.passed else "FAIL",
                                                                         r.out_of_range * 100, tol * 100),
             "OK" if r.passed else "FAIL")]
    rows.append(("Luma min / avg / max", "%.1f / %.1f / %.1f %%" % (r.luma_min, r.luma_avg, r.luma_max), "OK"))
    rows.append(("Blown highlights", "%.2f%% of the frame" % (r.clipped * 100), "WARN" if r.clipped > 0.02 else "OK"))
    rows.append(("Crushed blacks", "%.2f%% of the frame" % (r.crushed * 100), "WARN" if r.crushed > 0.05 else "OK"))
    if any(math.isnan(v) for v in r.cast):
        rows.append(("Neutral balance", "no neutral areas found", "OK"))
    else:
        worst = max(abs(v) for v in r.cast)
        rows.append(("Neutral balance (R G B)", "%+.1f %+.1f %+.1f %%" % r.cast, "WARN" if worst > 2.0 else "OK"))
    rows.append(("Peak chroma", "%.1f %%" % r.max_chroma, "WARN" if r.max_chroma > 60 else "OK"))
    return rows
