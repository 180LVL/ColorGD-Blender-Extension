"""Grade animation: keyframes and window tracks.  Pure Python, no ``bpy``.

* **Keyframes** - full grade snapshots at frames.  Between two keyframes every
  number (sliders, wheels, colours, window position / size, curve points with
  the same x positions) is interpolated; switches, choices and text take the
  value of the earlier keyframe.  Before the first / after the last keyframe the
  grade holds.  ``ease`` gives a smooth (ease in / out) transition.
* **Tracks** - per power window, a position offset per frame produced by the
  tracker.  Between tracked frames the offset is interpolated, outside it holds.
  The offset moves the window centre and, for free shapes, every point.
"""
from __future__ import annotations

import bisect
import copy
import json
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import grade_schema as gs

Key = Tuple[int, Dict[str, Any]]


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def interpolate(a: Dict[str, Any], b: Dict[str, Any], t: float) -> Dict[str, Any]:
    """Grade between ``a`` (t = 0) and ``b`` (t = 1)."""
    if t <= 0.0:
        return copy.deepcopy(a)
    if t >= 1.0:
        return copy.deepcopy(b)
    out = copy.deepcopy(a)
    pa, pb, po = a["params"], b["params"], out["params"]
    for d in gs.PARAMS:
        k = d.key
        if d.kind == "float":
            po[k] = _lerp(float(pa[k]), float(pb[k]), t)
        elif d.kind == "color":
            po[k] = [_lerp(float(x), float(y), t) for x, y in zip(pa[k], pb[k])]
        elif k.endswith("_points") and pa[k] and pb[k]:
            try:
                qa, qb = json.loads(pa[k]), json.loads(pb[k])
                if len(qa) == len(qb):
                    po[k] = json.dumps([[round(_lerp(x0, x1, t), 6), round(_lerp(y0, y1, t), 6)]
                                        for (x0, y0), (x1, y1) in zip(qa, qb)])
            except (ValueError, TypeError):
                pass
    for ck in gs.CURVE_KEYS:
        ca, cb = a["curves"][ck], b["curves"][ck]
        pts_a, pts_b = ca.get("points", []), cb.get("points", [])
        if len(pts_a) == len(pts_b) and all(abs(p[0] - q[0]) < 1e-6 for p, q in zip(pts_a, pts_b)):
            out["curves"][ck]["points"] = [[p[0], _lerp(p[1], q[1], t)] for p, q in zip(pts_a, pts_b)]
    return out


def _ease(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def evaluate(keys: Sequence[Key], frame: int, ease: bool = True) -> Optional[Dict[str, Any]]:
    """Grade at ``frame`` from keyframes sorted by frame (None if there are none)."""
    if not keys:
        return None
    frames = [k[0] for k in keys]
    if frame <= frames[0]:
        return copy.deepcopy(keys[0][1])
    if frame >= frames[-1]:
        return copy.deepcopy(keys[-1][1])
    i = bisect.bisect_right(frames, frame) - 1
    f0, g0 = keys[i]
    f1, g1 = keys[i + 1]
    t = (frame - f0) / float(max(1, f1 - f0))
    return interpolate(g0, g1, _ease(t) if ease else t)


def parse_keys(raw: Sequence[Tuple[int, str]]) -> List[Key]:
    """(frame, grade json) pairs -> sorted, normalised keyframes (invalid ones skipped)."""
    out = []
    for f, js in raw:
        try:
            out.append((int(f), gs.normalize_grade(json.loads(js))))
        except (ValueError, TypeError):
            continue
    out.sort(key=lambda k: k[0])
    return out


# ---------------------------------------------------------------------------
# window tracks
#
# JSON: {"1": {"_aspect": 1.778, "12": [dx, dy, s, r], "13": [dx, dy, s, r, h0..h8]}, ...}
# (window number -> frame -> sample).  A sample moves the window from where it
# was placed (its "base") to where it is at that frame:
#   dx, dy  centre offset (picture units)
#   s, r    scale and rotation (degrees, counter-clockwise) about the base centre,
#           measured in square (aspect-corrected) picture space
#   h0..h8  optional perspective (3x3 homography, picture units, base -> frame) for
#           the points of a free shape; ellipse / rectangle / gradient windows use the
#           closest position + scale + rotation (they cannot be drawn in perspective)
# Older tracks with [dx, dy] only are position tracks.
# ---------------------------------------------------------------------------
class Track(dict):
    """frame -> sample tuple, plus the picture aspect the track was made at."""

    def __init__(self, *a, aspect: float = 1.0, **kw):
        super().__init__(*a, **kw)
        self.aspect = float(aspect)

    def copy(self) -> "Track":
        return Track(self, aspect=self.aspect)


IDENTITY = (0.0, 0.0, 1.0, 0.0)


def _sample(v) -> Tuple[float, ...]:
    v = [float(x) for x in v]
    if len(v) == 2:
        return (v[0], v[1], 1.0, 0.0)
    if len(v) >= 13:
        return tuple(v[:13])
    return tuple(v[:4])


def parse_tracks(text: str) -> Dict[int, Track]:
    if not text:
        return {}
    try:
        raw = json.loads(text)
        out = {}
        for w, d in raw.items():
            t = Track(aspect=float(d.get("_aspect", 1.0)))
            for f, v in d.items():
                if not f.startswith("_"):
                    t[int(f)] = _sample(v)
            out[int(w)] = t
        return out
    except (ValueError, TypeError, AttributeError, IndexError):
        return {}


def dump_tracks(tracks: Dict[int, Dict[int, Sequence[float]]]) -> str:
    clean = {}
    for w, d in tracks.items():
        if not d:
            continue
        e = {"_aspect": round(float(getattr(d, "aspect", 1.0)), 6)}
        for f, v in sorted(d.items()):
            v = _sample(v)
            if len(v) == 4 and abs(v[2] - 1.0) < 1e-9 and abs(v[3]) < 1e-9:
                e[str(f)] = [round(v[0], 6), round(v[1], 6)]
            else:
                e[str(f)] = [round(x, 7) for x in v]
        clean[str(w)] = e
    return json.dumps(clean, separators=(",", ":")) if clean else ""


def track_sample(track: Dict[int, Sequence[float]], frame: int) -> Tuple[float, ...]:
    """Sample at ``frame``: interpolated between tracked frames, held outside them."""
    if not track:
        return IDENTITY
    frames = sorted(track)
    if frame <= frames[0]:
        return _sample(track[frames[0]])
    if frame >= frames[-1]:
        return _sample(track[frames[-1]])
    i = bisect.bisect_right(frames, frame) - 1
    f0, f1 = frames[i], frames[i + 1]
    t = (frame - f0) / float(max(1, f1 - f0))
    a, b = _sample(track[f0]), _sample(track[f1])
    if len(a) != len(b):          # perspective on one side only: interpolate the common part
        a, b = a[:4], b[:4]
    return tuple(_lerp(x, y, t) for x, y in zip(a, b))


def track_offset(track: Dict[int, Sequence[float]], frame: int) -> Tuple[float, float]:
    s = track_sample(track, frame)
    return s[0], s[1]


# --- geometry (uv = picture 0..1, y up; "square" space = (u * aspect, v)) ---
def _sq(aspect: float):
    import numpy as np
    return np.diag([aspect, 1.0, 1.0]), np.diag([1.0 / aspect, 1.0, 1.0])


def sample_matrix(sample: Sequence[float], center: Tuple[float, float], aspect: float):
    """3x3 matrix (uv -> uv) that moves base geometry to the frame (homography if present)."""
    import numpy as np
    smp = _sample(sample)
    S, Si = _sq(aspect)
    if len(smp) >= 13:
        H = np.array(smp[4:13], np.float64).reshape(3, 3)
        return H / (H[2, 2] if abs(H[2, 2]) > 1e-12 else 1.0)
    dx, dy, sc, r = smp[:4]
    cr, sr = math.cos(math.radians(r)), math.sin(math.radians(r))
    cx, cy = center[0] * aspect, center[1]
    L = np.array([[sc * cr, -sc * sr], [sc * sr, sc * cr]])
    M = np.eye(3)
    M[:2, :2] = L
    M[:2, 2] = np.array([cx + dx * aspect, cy + dy]) - L @ np.array([cx, cy])
    return Si @ M @ S


def apply_matrix(M, u: float, v: float) -> Tuple[float, float]:
    x = M[0, 0] * u + M[0, 1] * v + M[0, 2]
    y = M[1, 0] * u + M[1, 1] * v + M[1, 2]
    w = M[2, 0] * u + M[2, 1] * v + M[2, 2]
    w = w if abs(w) > 1e-12 else 1e-12
    return x / w, y / w


def decompose(M, center: Tuple[float, float], aspect: float, perspective: bool = False) -> Tuple[float, ...]:
    """Sample from a uv matrix: centre offset, and the scale / rotation of the map at the centre
    (plus the matrix itself when ``perspective``)."""
    import numpy as np
    cx, cy = center
    px, py = apply_matrix(M, cx, cy)
    e = 1e-3
    ax, ay = apply_matrix(M, cx + e / aspect, cy)
    bx, by = apply_matrix(M, cx, cy + e)
    J = np.array([[(ax - px) * aspect, (bx - px) * aspect], [ay - py, by - py]]) / e   # square space
    sc = math.sqrt(max(1e-12, abs(float(np.linalg.det(J)))))
    r = math.degrees(math.atan2(J[1, 0] - J[0, 1], J[0, 0] + J[1, 1]))
    out = (px - cx, py - cy, sc, r)
    if perspective:
        H = np.asarray(M, np.float64)
        H = H / (H[2, 2] if abs(H[2, 2]) > 1e-12 else 1.0)
        out = out + tuple(float(x) for x in H.ravel())
    return out


def untrack_point(sample: Sequence[float], center: Tuple[float, float], aspect: float,
                  u: float, v: float) -> Tuple[float, float]:
    """Base position of a point seen at (u, v) in a frame with ``sample`` (for editing a tracked window)."""
    import numpy as np
    M = sample_matrix(sample, center, aspect)
    return apply_matrix(np.linalg.inv(M), u, v)


def apply_tracks(grade: Dict[str, Any], tracks: Dict[int, Dict[int, Sequence[float]]], frame: int) -> Dict[str, Any]:
    if not tracks:
        return grade
    g = copy.deepcopy(grade)
    p = g["params"]
    for w, tr in tracks.items():
        if not (1 <= w <= gs.N_WINDOWS) or not tr:
            continue
        smp = track_sample(tr, frame)
        asp = float(getattr(tr, "aspect", 1.0))
        k = "win%d_" % w
        base = (float(p[k + "x"]), float(p[k + "y"]))
        p[k + "x"] = base[0] + smp[0]
        p[k + "y"] = base[1] + smp[1]
        if len(smp) >= 4 and (abs(smp[2] - 1.0) > 1e-9 or abs(smp[3]) > 1e-9):
            p[k + "w"] = float(p[k + "w"]) * smp[2]
            p[k + "h"] = float(p[k + "h"]) * smp[2]
            p[k + "rot"] = float(p[k + "rot"]) + smp[3]
        if p[k + "points"]:
            try:
                pts = json.loads(p[k + "points"])
                M = sample_matrix(smp, base, asp)
                p[k + "points"] = json.dumps([list(apply_matrix(M, x, y)) for x, y in pts])
            except (ValueError, TypeError):
                pass
    return g


def grade_at(base: Dict[str, Any], keys: Sequence[Key], tracks, frame: Optional[int]) -> Dict[str, Any]:
    """The grade to render at ``frame``: keyframes (if any) else ``base``, then window tracks."""
    if frame is None:
        return base
    g = evaluate(keys, frame) if keys else base
    return apply_tracks(g, tracks, frame) if tracks else g


def same_grade(a: Dict[str, Any], b: Dict[str, Any], tol: float = 1e-6) -> bool:
    """True when two grades are equal (floats within ``tol``)."""
    pa, pb = a["params"], b["params"]
    for d in gs.PARAMS:
        x, y = pa.get(d.key), pb.get(d.key)
        if d.kind == "float":
            if abs(float(x) - float(y)) > tol:
                return False
        elif d.kind == "color":
            if any(abs(float(u) - float(v)) > tol for u, v in zip(x, y)):
                return False
        elif x != y:
            return False
    for ck in gs.CURVE_KEYS:
        qa, qb = a["curves"][ck], b["curves"][ck]
        if bool(qa.get("smooth", True)) != bool(qb.get("smooth", True)):
            return False
        pa_, pb_ = qa.get("points", []), qb.get("points", [])
        if len(pa_) != len(pb_) or any(abs(p[0] - q[0]) > tol or abs(p[1] - q[1]) > tol for p, q in zip(pa_, pb_)):
            return False
    return True
