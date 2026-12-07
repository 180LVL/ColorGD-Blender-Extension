"""Shot Match: grade one shot so its tonal and colour distribution matches a
reference shot.  Pure numpy, no ``bpy``.

How it works (measured, not guessed):

1. Both shots are rendered through the real ColorGD pipeline (reference with
   its own grade, target with its current grade) at a small size.
2. Each is summarised by a *signature*: per-channel R/G/B percentiles
   (shadows 5 %, midtones 50 %, highlights 95 %) of the display output plus
   the mean chroma (saturation).
3. The target's per-channel Lift / Gamma / Gain (9 parameters) are solved with
   damped Gauss-Newton: the Jacobian is measured by finite differences on the
   real render, so every pipeline stage (log, curves, LUTs, effects) is
   accounted for.  Saturation is matched with a ratio step.
4. The result can be blended in with ``strength``.

The user's Master wheels and every other setting are kept; only the per-channel
wheels and saturation change, so the match stays fully editable.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

import numpy as np

from . import color_math as cm

F32 = np.float32
PERCENTILES = (5.0, 50.0, 95.0)
CHANNELS = ("r", "g", "b")
WHEELS = ("lift", "gamma", "gain")
PARAM_KEYS = tuple("%s_%s" % (w, c) for c in CHANNELS for w in WHEELS)
BOUNDS = {"lift": (-0.3, 0.3), "gamma": (-0.4, 0.4), "gain": (0.4, 2.5)}
PRIOR = 0.02          # pull toward the starting grade: shots that differ in content stay plausible
SAT_RANGE = (0.6, 1.6)  # total saturation change allowed
APPROXIMATE = 0.06    # remaining difference above this: the shots differ in content
EPS = {"lift": 0.02, "gamma": 0.03, "gain": 0.03}
MAX_STEP = {"lift": 0.15, "gamma": 0.2, "gain": 0.5}


@dataclass
class Signature:
    levels: np.ndarray   # (9,) R5 R50 R95 G5 G50 G95 B5 B50 B95
    chroma: float

    def to_dict(self) -> Dict[str, Any]:
        return {"levels": [round(float(v), 4) for v in self.levels], "chroma": round(self.chroma, 4)}


def signature(display_rgb: np.ndarray) -> Signature:
    """Signature of a display-referred (0..1) RGB image."""
    c = np.clip(np.asarray(display_rgb, dtype=F32)[..., :3], 0.0, 1.0).reshape(-1, 3)
    lv = np.percentile(c, PERCENTILES, axis=0).T.reshape(-1).astype(np.float64)  # per channel
    _y, cb, cr = cm.to_ycc(c)
    return Signature(lv, float(np.sqrt(cb * cb + cr * cr).mean()))


def distance(a: Signature, b: Signature) -> float:
    """RMS difference of the levels (0..1 display units)."""
    return float(np.sqrt(np.mean((a.levels - b.levels) ** 2)))


def _get(g, k):
    return float(g["params"][k])


def _set(g, k, v):
    w = k.split("_")[0]
    lo, hi = BOUNDS[w]
    g["params"][k] = float(min(hi, max(lo, v)))


@dataclass
class MatchResult:
    grade: Dict[str, Any]
    before: float        # signature distance before matching
    after: float         # ... and after
    iterations: int
    reference: Signature
    matched: Signature


def match(render: Callable[[Dict[str, Any]], np.ndarray], grade: Dict[str, Any], ref: Signature,
          iterations: int = 5, match_saturation: bool = True, strength: float = 1.0) -> MatchResult:
    """Solve the target grade.  ``render(grade)`` must return the display output
    of the target shot (small size) for a grade dict."""
    g = copy.deepcopy(grade)
    cur = signature(render(g))
    start = distance(cur, ref)
    x0 = np.array([_get(grade, k) for k in PARAM_KEYS])
    sat0 = _get(grade, "saturation")
    best = (_cost(cur, ref, g, x0), copy.deepcopy(g), cur)
    n_done = 0
    lam = 1e-3
    for it in range(max(1, iterations)):
        n_done = it + 1
        if match_saturation and cur.chroma > 1e-4 and ref.chroma > 1e-4:
            sat = _get(g, "saturation") * float(np.clip(ref.chroma / cur.chroma, 0.5, 2.0))
            if sat0 > 1e-6:
                sat = float(np.clip(sat, sat0 * SAT_RANGE[0], sat0 * SAT_RANGE[1]))
            g["params"]["saturation"] = float(np.clip(sat, 0.0, 100.0))
            cur = signature(render(g))
        r = ref.levels - cur.levels
        if np.sqrt(np.mean(r * r)) < 0.002:
            break
        J = np.zeros((r.size, len(PARAM_KEYS)))
        for j, k in enumerate(PARAM_KEYS):
            e = EPS[k.split("_")[0]]
            g2 = copy.deepcopy(g)
            x = _get(g, k)
            lo, hi = BOUNDS[k.split("_")[0]]
            step = e if x + e <= hi else -e
            g2["params"][k] = x + step
            J[:, j] = (signature(render(g2)).levels - cur.levels) / step
        A = J.T @ J
        d = np.array([_get(g, k) for k in PARAM_KEYS]) - x0
        dx = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-6) + PRIOR * np.eye(len(d)), J.T @ r - PRIOR * d)
        cand = copy.deepcopy(g)
        for j, k in enumerate(PARAM_KEYS):
            m = MAX_STEP[k.split("_")[0]]
            _set(cand, k, _get(g, k) + float(np.clip(dx[j], -m, m)))
        cs = signature(render(cand))
        if _cost(cs, ref, cand, x0) < _cost(cur, ref, g, x0):
            g, cur = cand, cs
            lam = max(1e-4, lam * 0.3)
        else:
            lam *= 10.0
        c = _cost(cur, ref, g, x0)
        if c < best[0]:
            best = (c, copy.deepcopy(g), cur)
    _c, g, cur = best
    d = distance(cur, ref)
    if strength < 1.0:
        t = float(max(0.0, strength))
        out = copy.deepcopy(grade)
        for k in PARAM_KEYS + ("saturation",):
            a, b = _get(grade, k), _get(g, k)
            out["params"][k] = a + (b - a) * t
        g = out
        cur = signature(render(g))
        d = distance(cur, ref)
    return MatchResult(g, start, d, n_done, ref, cur)


def _cost(sig: Signature, ref: Signature, g, x0) -> float:
    r = ref.levels - sig.levels
    d = np.array([_get(g, k) for k in PARAM_KEYS]) - x0
    return float(r @ r + PRIOR * (d @ d))


def report(res: MatchResult) -> List[Tuple[str, str]]:
    """Human readable rows for the UI."""
    rows = [("Difference", "%.3f -> %.3f" % (res.before, res.after))]
    for i, c in enumerate(("Red", "Green", "Blue")):
        a = res.reference.levels[i * 3:i * 3 + 3]
        b = res.matched.levels[i * 3:i * 3 + 3]
        rows.append((c + " (ref / match)", "%s / %s" % ("-".join("%.2f" % v for v in a),
                                                          "-".join("%.2f" % v for v in b))))
    rows.append(("Saturation", "%.3f / %.3f" % (res.reference.chroma, res.matched.chroma)))
    if res.after > APPROXIMATE:
        rows.append(("Note", "Shots differ in content: approximate match"))
    return rows
