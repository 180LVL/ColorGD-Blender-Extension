"""Point tracker for power windows.  Pure numpy, no ``bpy``.

Template matching with zero-mean normalised cross-correlation (robust to
brightness changes) inside a search area around the last position, with
sub-pixel refinement.  The template follows the tracked point (adapts to slow
changes of shape and light).  When the best correlation drops below
``MIN_SCORE`` the point is considered lost and tracking stops there.

Frames are luma images, row 0 at the bottom (the pipeline convention);
positions are picture coordinates 0..1 (y up).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional, Tuple

import numpy as np

MIN_SCORE = 0.55
MIN_DETAIL = 4.0   # luma std (0..255) a template needs to be trackable
F32 = np.float32


def luma8(rgb: np.ndarray) -> np.ndarray:
    """(H, W, 3|4) float 0..1 -> (H, W) uint8 luma (compact storage for many frames)."""
    c = np.asarray(rgb)[..., :3]
    y = c[..., 0] * 0.2126 + c[..., 1] * 0.7152 + c[..., 2] * 0.0722
    return np.clip(y * 255.0 + 0.5, 0, 255).astype(np.uint8)


def _patch(img: np.ndarray, cx: float, cy: float, r: int) -> Optional[np.ndarray]:
    h, w = img.shape
    x0, y0 = int(round(cx)) - r, int(round(cy)) - r
    if x0 < 0 or y0 < 0 or x0 + 2 * r + 1 > w or y0 + 2 * r + 1 > h:
        return None
    return img[y0:y0 + 2 * r + 1, x0:x0 + 2 * r + 1].astype(F32)


def match(img: np.ndarray, tpl: np.ndarray, cx: float, cy: float, search: int) -> Tuple[float, float, float]:
    """Best position of ``tpl`` near (cx, cy) in ``img`` (pixels). Returns (x, y, score)."""
    from numpy.lib.stride_tricks import sliding_window_view
    h, w = img.shape
    r = tpl.shape[0] // 2
    x0 = max(0, int(round(cx)) - search - r)
    y0 = max(0, int(round(cy)) - search - r)
    x1 = min(w, int(round(cx)) + search + r + 1)
    y1 = min(h, int(round(cy)) + search + r + 1)
    area = img[y0:y1, x0:x1].astype(F32)
    if area.shape[0] < tpl.shape[0] or area.shape[1] < tpl.shape[1]:
        return cx, cy, 0.0
    win = sliding_window_view(area, tpl.shape)               # (ny, nx, th, tw)
    t = tpl - tpl.mean()
    tn = float(np.sqrt((t * t).sum())) + 1e-6
    wm = win.mean(axis=(2, 3), keepdims=True)
    wz = win - wm
    num = np.einsum("ijkl,kl->ij", wz, t)
    den = np.sqrt((wz * wz).sum(axis=(2, 3))) * tn + 1e-6
    ncc = num / den
    iy, ix = np.unravel_index(int(np.argmax(ncc)), ncc.shape)
    score = float(ncc[iy, ix])

    def sub(a, b, c):
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-9 else float(np.clip(0.5 * (a - c) / d, -0.5, 0.5))
    dx = sub(ncc[iy, ix - 1], ncc[iy, ix], ncc[iy, ix + 1]) if 0 < ix < ncc.shape[1] - 1 else 0.0
    dy = sub(ncc[iy - 1, ix], ncc[iy, ix], ncc[iy + 1, ix]) if 0 < iy < ncc.shape[0] - 1 else 0.0
    return x0 + ix + r + dx, y0 + iy + r + dy, score


def scene_changed(a: np.ndarray, b: np.ndarray) -> bool:
    """True when the whole picture changed between two luma frames: a shot change (cut), not
    motion. Measured on Tears of Steel: 95 % of its cuts and 0.3 % of its other frames."""
    if a.shape != b.shape:
        return True
    k = max(1, a.shape[1] // 40)
    ta, tb = _shrink2(a, k), _shrink2(b, k)
    if float(np.abs(ta - tb).mean()) <= 0.08 * 255:
        return False
    ta, tb = ta - ta.mean(), tb - tb.mean()
    return float((ta * tb).sum() / (np.sqrt((ta * ta).sum() * (tb * tb).sum()) + 1e-6)) < 0.4


CUT_SCORE = 0.8   # across a whole-picture change a match must be this good to be believed


@dataclass
class TrackResult:
    offsets: Dict[int, Tuple[float, float]] = field(default_factory=dict)  # frame -> (du, dv) from the start
    lost_at: Optional[int] = None   # frame where the point was lost (None = tracked to the end)
    scores: Dict[int, float] = field(default_factory=dict)
    reason: str = ""                # why tracking stopped early ("flat", "edge", "lost", "cut")
    radius: int = 0                 # template radius used (pixels of the tracking frames)


def track(frames: Iterable[Tuple[int, np.ndarray]], start: Tuple[float, float], size: float = 0.06,
          cancel=None) -> TrackResult:
    """Track the point ``start`` (u, v) through ``frames`` ((index, luma) in playing
    order; the first is the reference frame).  ``size``: template size as a fraction
    of the picture height."""
    res = TrackResult()
    it = iter(frames)
    try:
        f0, img = next(it)
    except StopIteration:
        return res
    h, w = img.shape
    cx, cy = start[0] * w - 0.5, start[1] * h - 0.5
    r0 = int(np.clip(round(size * h / 2), 6, 40))
    # a flat template matches anything (and correlates as 0): grow it until it holds detail
    tpl, r = None, r0
    for k in (1.0, 1.5, 2.0, 3.0, 4.0):
        rr = int(min(r0 * k, min(h, w) // 4))
        cand = _patch(img, cx, cy, rr)
        if cand is not None and float(cand.std()) >= MIN_DETAIL:
            tpl, r = cand, rr
            break
    if tpl is None:
        res.lost_at = f0
        res.reason = "flat" if _patch(img, cx, cy, r0) is not None else "edge"
        return res
    res.radius = r
    search = max(8, int(r * 1.5))
    sx, sy = cx, cy
    res.offsets[f0] = (0.0, 0.0)
    res.scores[f0] = 1.0
    prev = img
    for f, img in it:
        if cancel is not None and cancel():
            break
        nx, ny, score = match(img, tpl, cx, cy, search)
        res.scores[f] = score
        if score < CUT_SCORE and scene_changed(prev, img):
            res.lost_at, res.reason = f, "cut"
            break
        if score < MIN_SCORE:
            res.lost_at = f
            res.reason = "lost"
            break
        prev = img
        cx, cy = nx, ny
        res.offsets[f] = ((cx - sx) / w, (cy - sy) / h)
        new = _patch(img, cx, cy, r)
        if new is None:
            res.lost_at = f
            res.reason = "edge"
            break
        tpl = 0.5 * tpl + 0.5 * new
    return res


# ---------------------------------------------------------------------------
# multi-point tracking: position + scale + rotation (similarity) or perspective
# ---------------------------------------------------------------------------
MODES = ("POSITION", "SIMILARITY", "PERSPECTIVE")
FEATURE_R = 7          # template radius of a feature point (pixels of the tracking frames)
MAX_FEATURES = 24


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Box sum over a (2r+1)^2 window (same size, edges clamped)."""
    c = np.pad(a, r + 1, mode="edge").cumsum(0).cumsum(1)
    k = 2 * r + 1
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k])[:a.shape[0], :a.shape[1]]


def features(img: np.ndarray, box, count: int = MAX_FEATURES, r: int = FEATURE_R) -> np.ndarray:
    """Up to ``count`` well-textured points (Shi-Tomasi corner strength) inside ``box``
    (x0, y0, x1, y1 pixels). Returns (n, 2) x, y."""
    h, w = img.shape
    m = r + 2
    x0, y0 = int(max(m, box[0])), int(max(m, box[1]))
    x1, y1 = int(min(w - m - 1, box[2])), int(min(h - m - 1, box[3]))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return np.zeros((0, 2))
    a = img[y0 - m:y1 + m + 1, x0 - m:x1 + m + 1].astype(F32)
    gy, gx = np.gradient(a)
    sxx, syy, sxy = _box(gx * gx, 3), _box(gy * gy, 3), _box(gx * gy, 3)
    tr, det = sxx + syy, sxx * syy - sxy * sxy
    lam = 0.5 * tr - np.sqrt(np.maximum(0.25 * tr * tr - det, 0.0))
    lam = lam[m:-m, m:-m]
    if lam.size == 0 or float(lam.max()) <= 1e-6:
        return np.zeros((0, 2))
    thr = max(0.02 * float(lam.max()), 49.0 * 9.0)   # needs real texture, not noise
    out = []
    order = np.argsort(lam, axis=None)[::-1]
    min_d2 = float((2 * r) ** 2)
    for idx in order[:4000]:
        yy, xx = divmod(int(idx), lam.shape[1])
        if lam[yy, xx] < thr:
            break
        px, py = x0 + xx, y0 + yy
        if all((px - qx) ** 2 + (py - qy) ** 2 >= min_d2 for qx, qy in out):
            out.append((px, py))
            if len(out) >= count:
                break
    return np.array(out, np.float64).reshape(-1, 2)


def fit_similarity(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Least-squares similarity (Umeyama) src -> dst as a 3x3 matrix."""
    n = len(src)
    if n == 1:
        M = np.eye(3)
        M[:2, 2] = dst[0] - src[0]
        return M
    ms, md = src.mean(0), dst.mean(0)
    a, b = src - ms, dst - md
    cov = b.T @ a / n
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(2)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[1, 1] = -1
    R = U @ S @ Vt
    var = (a * a).sum() / n
    sc = float(np.trace(np.diag(D) @ S) / var) if var > 1e-12 else 1.0
    M = np.eye(3)
    M[:2, :2] = sc * R
    M[:2, 2] = md - sc * R @ ms
    return M


def fit_homography(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Least-squares homography src -> dst (normalised DLT, >= 4 points)."""
    def norm(p):
        c = p.mean(0)
        d = np.sqrt(((p - c) ** 2).sum(1)).mean()
        s = np.sqrt(2) / d if d > 1e-12 else 1.0
        T = np.array([[s, 0, -s * c[0]], [0, s, -s * c[1]], [0, 0, 1]])
        return (np.c_[p, np.ones(len(p))] @ T.T)[:, :2], T
    a, Ta = norm(src)
    b, Tb = norm(dst)
    rows = []
    for (x, y), (u, v) in zip(a, b):
        rows.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        rows.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    _u, _s, Vt = np.linalg.svd(np.asarray(rows))
    H = Vt[-1].reshape(3, 3)
    H = np.linalg.inv(Tb) @ H @ Ta
    return H / H[2, 2]


def _apply(M: np.ndarray, p: np.ndarray) -> np.ndarray:
    q = np.c_[p, np.ones(len(p))] @ M.T
    return q[:, :2] / q[:, 2:3]


def _robust_fit(src, dst, perspective):
    """Fit, drop outliers (residual > 3x median, at least 1.5 px), refit. Returns (M, inlier mask)."""
    keep = np.ones(len(src), bool)
    M = None
    for _ in range(3):
        if perspective and keep.sum() >= 5:
            M = fit_homography(src[keep], dst[keep])
        else:
            M = fit_similarity(src[keep], dst[keep])
        res = np.sqrt(((_apply(M, src) - dst) ** 2).sum(1))
        lim = max(1.5, 3.0 * float(np.median(res[keep])))
        new = res <= lim
        if new.sum() < (5 if perspective else 2) or (new == keep).all():
            break
        keep = new
    return M, keep


@dataclass
class RegionTrack:
    matrices: Dict[int, np.ndarray] = field(default_factory=dict)  # frame -> 3x3 (start pixels -> frame pixels)
    lost_at: Optional[int] = None
    reason: str = ""
    points: Dict[int, int] = field(default_factory=dict)            # frame -> points used


def _warp_patch(img: np.ndarray, qx: float, qy: float, A: np.ndarray, r: int) -> Optional[np.ndarray]:
    """(2r+1)^2 patch of ``img`` around (qx, qy) seen through the 2x2 map ``A`` (template offset -> image
    offset), bilinear. None near the edge."""
    h, w = img.shape
    o = np.arange(-r, r + 1, dtype=np.float64)
    ox, oy = np.meshgrid(o, o)
    x = qx + A[0, 0] * ox + A[0, 1] * oy
    y = qy + A[1, 0] * ox + A[1, 1] * oy
    if x.min() < 0 or y.min() < 0 or x.max() > w - 2 or y.max() > h - 2:
        return None
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = x - x0, y - y0
    im = img.astype(F32)
    v = (im[y0, x0] * (1 - fx) * (1 - fy) + im[y0, x0 + 1] * fx * (1 - fy)
         + im[y0 + 1, x0] * (1 - fx) * fy + im[y0 + 1, x0 + 1] * fx * fy)
    return v.astype(F32)


def _jacobian(M: np.ndarray, x: float, y: float) -> np.ndarray:
    e = 0.5
    p = _apply(M, np.array([[x, y], [x + e, y], [x, y + e]]))
    return np.array([[p[1, 0] - p[0, 0], p[2, 0] - p[0, 0]], [p[1, 1] - p[0, 1], p[2, 1] - p[0, 1]]]) / e


COAST = 5            # frames a region may stay unmatched (blur, brief occlusion) and still be recovered
COARSE_SIDE = 24     # template side of the coarse (whole-region) search used after a sudden jump


def _shrink2(img: np.ndarray, k: int) -> np.ndarray:
    """Block-mean downscale by an integer factor."""
    if k <= 1:
        return img.astype(F32)
    h, w = img.shape[0] // k * k, img.shape[1] // k * k
    return img[:h, :w].astype(F32).reshape(h // k, k, w // k, k).mean(axis=(1, 3))


def _blur(img: np.ndarray, r: int = 2) -> np.ndarray:
    return (_box(img.astype(F32), r) / float((2 * r + 1) ** 2)).astype(F32)


def _coarse_jump(prev: np.ndarray, img: np.ndarray, quad: np.ndarray, reach: float):
    """Find where the region (``quad`` in ``prev``) went in ``img`` with a low resolution search
    of the whole region over ``reach`` pixels. Returns (dx, dy) or None."""
    h, w = img.shape
    x0, y0 = np.clip(quad.min(0), 0, [w - 1, h - 1])
    x1, y1 = np.clip(quad.max(0), 0, [w - 1, h - 1])
    side = max(x1 - x0, y1 - y0)
    if side < 8:
        return None
    k = max(1, int(math.ceil(side / COARSE_SIDE)))
    sp, si = _shrink2(prev, k), _shrink2(img, k)
    cx, cy = (x0 + x1) / 2 / k, (y0 + y1) / 2 / k
    r = max(2, int(min(x1 - x0, y1 - y0) / k / 2))
    tpl = _patch(sp, cx, cy, r)
    if tpl is None or float(tpl.std()) < MIN_DETAIL * 0.5:
        return None
    nx, ny, sc = match(si, tpl, cx, cy, int(reach / k) + 1)
    if sc < 0.6:
        return None
    return (nx - cx) * k, (ny - cy) * k


def _match_points(img, start, refs, Mp, r, search, blur):
    """Match every point's reference look (warped by ``Mp``) near its predicted place."""
    pred = _apply(Mp, start)
    new = pred.copy()
    ok = np.zeros(len(start), bool)
    target = _blur(img) if blur else img
    for k in range(len(start)):
        rimg, qx, qy, Ms = refs[k]
        try:
            A = np.linalg.inv(_jacobian(Mp @ np.linalg.inv(Ms), qx, qy))
        except np.linalg.LinAlgError:
            continue
        tpl = _warp_patch(rimg, qx, qy, A, r)
        if tpl is None:
            continue
        if blur:
            tpl = _blur(tpl, 1)
        nx, ny, sc = match(target, tpl, pred[k, 0], pred[k, 1], search)
        if sc >= (MIN_SCORE - 0.1 if blur else MIN_SCORE):
            new[k] = (nx, ny)
            ok[k] = True
    return new, ok


def _sample(img: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Bilinear samples of ``img`` at points ``p`` (n, 2); NaN outside."""
    h, w = img.shape
    x, y = p[:, 0], p[:, 1]
    inside = (x >= 0) & (y >= 0) & (x < w - 1) & (y < h - 1)
    x, y = np.clip(x, 0, w - 1.001), np.clip(y, 0, h - 1.001)
    x0, y0 = x.astype(int), y.astype(int)
    fx, fy = x - x0, y - y0
    im = img.astype(F32)
    v = (im[y0, x0] * (1 - fx) * (1 - fy) + im[y0, x0 + 1] * fx * (1 - fy)
         + im[y0 + 1, x0] * (1 - fx) * fy + im[y0 + 1, x0 + 1] * fx * fy)
    return np.where(inside, v, np.nan)


PROVEN = 3   # frames a newly added point must agree with the motion before it steers the fit


def _fit_trusted(start, new, idx, age, persp):
    """Fit on the points that have proven themselves (agreed with the motion for ``PROVEN``
    frames), then judge the newer ones against that fit. New points picked on something that
    slides in front of the region (a foreground tree, a passer-by) disagree and are dropped
    instead of pulling the window onto it. Returns (M, inlier mask over ``idx``) or None."""
    need = 8 if persp else 2       # a perspective map has 8 unknowns: fewer points fit noise exactly
    trusted = age[idx] >= PROVEN
    if trusted.sum() < need:
        return None
    M, inl = _robust_fit(start[idx][trusted], new[idx][trusted], persp)
    res = np.sqrt(((_apply(M, start[idx]) - new[idx]) ** 2).sum(1))
    t_res = res[trusted][inl]
    lim = max(1.5, 3.0 * float(np.median(t_res))) if len(t_res) else 1.5
    good = res <= lim
    good[np.nonzero(trusted)[0][~inl]] = False
    return M, good


def _convex(q: np.ndarray) -> bool:
    d = np.roll(q, -1, 0) - q
    cr = d[:, 0] * np.roll(d, -1, 0)[:, 1] - d[:, 1] * np.roll(d, -1, 0)[:, 0]
    return bool((cr > 0).all() or (cr < 0).all())


def _sides(q: np.ndarray) -> np.ndarray:
    e = np.roll(q, -1, 0) - q
    return np.sqrt((e * e).sum(1))


def _plausible_quad(q: np.ndarray, q0: np.ndarray) -> bool:
    """A view of the flat region ``q0``: convex, no corner sharper than 30 deg or flatter than
    150 deg, no side shrunk to under 40 % of its share of the start shape (a fold or a sliver
    is a failed fit, not perspective)."""
    if not _convex(q):
        return False
    e = np.roll(q, -1, 0) - q
    rel, rel0 = _sides(q), _sides(q0)
    if ((rel / rel.max()) < 0.4 * (rel0 / rel0.max())).any():
        return False
    a, b = -np.roll(e, 1, 0), e
    cos = (a * b).sum(1) / (np.sqrt((a * a).sum(1) * (b * b).sum(1)) + 1e-9)
    ang = np.degrees(np.arccos(np.clip(cos, -1, 1)))
    return bool(((ang > 30) & (ang < 150)).all())


def _region_score(grid: np.ndarray, img_a, Ma, img_b, Mb) -> float:
    """How alike the whole region looks in two frames (ZNCC of a sample grid), mapped by Ma / Mb."""
    a, b = _sample(img_a, _apply(Ma, grid)), _sample(img_b, _apply(Mb, grid))
    ok = ~(np.isnan(a) | np.isnan(b))
    if ok.sum() < 0.3 * len(grid):
        return -1.0
    a, b = a[ok] - a[ok].mean(), b[ok] - b[ok].mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def _interp(Ma: np.ndarray, Mb: np.ndarray, t: float) -> np.ndarray:
    M = Ma * (1 - t) + Mb * t
    return M / M[2, 2]


def track_region(frames: Iterable[Tuple[int, np.ndarray]], center: Tuple[float, float],
                 half: Tuple[float, float], mode: str = "SIMILARITY", cancel=None) -> RegionTrack:
    """Track the picture region around ``center`` (u, v) with half size ``half`` (u, v units):
    many feature points are followed, and a similarity (position, scale, rotation) or a
    perspective map is fitted to them every frame, ignoring points that disagree
    (occlusions, reflections).

    * Motion is predicted from the last two frames (constant velocity), so steady fast
      pans, zooms and turns are followed; only a change *against* that prediction larger
      than about 20 % zoom or 12 deg per frame counts as a failure.
    * Every point is matched with its original appearance, warped by the predicted zoom /
      rotation / perspective (no drift as the object turns).
    * After a sudden jump (whip pan, shake) the whole region is searched at low resolution
      over a third of the frame, then the points are matched again.
    * Blurred frames are matched with blurred templates; frames that still cannot be
      matched (heavy motion blur, a brief occlusion) are bridged for up to ``COAST`` frames
      by the motion prediction and filled in once the region is found again.
    * Points that are lost are replaced by new ones inside the tracked region; a new point only
      steers the fit after it has moved with the region for ``PROVEN`` frames.
    * At a cut (``scene_changed``) the whole region must still look as it did, else tracking
      stops there with the reason "cut".
    * Perspective changes only when 8+ points explain the motion clearly better than a
      similarity; otherwise the frame keeps the perspective it had."""
    out = RegionTrack()
    it = iter(frames)
    try:
        f0, img = next(it)
    except StopIteration:
        return out
    h, w = img.shape
    persp = mode == "PERSPECTIVE"
    need = 4 if persp else 2
    cx, cy = center[0] * w - 0.5, center[1] * h - 0.5
    hx, hy = max(12.0, half[0] * w), max(12.0, half[1] * h)
    corners0 = np.array([[cx - hx, cy - hy], [cx + hx, cy - hy], [cx + hx, cy + hy], [cx - hx, cy + hy]])
    pts = features(img, (cx - hx, cy - hy, cx + hx, cy + hy))
    if len(pts) < need:
        out.lost_at, out.reason = f0, "flat"
        return out
    r = FEATURE_R
    start = pts.copy()
    refs = [(img, x, y, np.eye(3)) for x, y in pts]   # reference image, position there, start -> reference map
    age = np.full(len(start), PROVEN)                  # the points picked by the user's window are trusted
    M, M_prev = np.eye(3), np.eye(3)
    last_img = img
    out.matrices[f0] = M.copy()
    out.points[f0] = len(start)
    gap = []          # frames bridged by prediction since the last match
    cut_first = False  # the first of them changed the whole picture
    g = np.linspace(-1, 1, 17)
    gx_, gy_ = np.meshgrid(cx + g * hx, cy + g * hy)
    grid = np.c_[gx_.ravel(), gy_.ravel()]
    M_last = M        # map of the frame ``last_img`` is
    reach = max(w, h) / 3.0

    def accept(Mn, Mp, n_idx, good, least):
        if good.sum() < least or good.sum() < 0.4 * n_idx:
            return False
        dM = Mn @ np.linalg.inv(Mp)
        mx, my = _apply(Mp, np.array([[cx, cy]]))[0]
        J = _jacobian(dM, mx, my)          # change against the prediction, at the region centre
        dz = math.sqrt(abs(float(np.linalg.det(J))))
        dr = abs(math.degrees(math.atan2(J[1, 0] - J[0, 1], J[0, 0] + J[1, 1])))
        qn, qp = _apply(Mn, corners0), _apply(Mp, corners0)
        sp = np.sqrt(((qn - qp) ** 2).sum(1)).max()
        if not (0.8 < dz < 1.25 and dr <= 12.0 and sp <= 0.15 * max(w, h)):
            return False
        return not persp or _convex(qn)

    def steady(Mn, Mp, sel, new):
        """Perspective changes little from one frame to the next: when the fitted quad bends a
        lot at once, it is a poor fit to a few points (noise, blur), not the picture. Then only
        position, scale and rotation are updated this frame; the perspective is kept."""
        qn, qp = _apply(Mn, corners0), _apply(Mp, corners0)
        d1, d2 = qp[2] - qp[0], qp[3] - qp[1]
        size = math.sqrt(abs(float(d1[0] * d2[1] - d1[1] * d2[0])) / 2) + 1e-6
        S = fit_similarity(qp, qn)
        if _plausible_quad(qn, corners0) and float(np.sqrt(((_apply(S, qp) - qn) ** 2).sum(1)).max()) <= 0.06 * size:
            return Mn
        S = fit_similarity(_apply(Mp, start[sel]), new[sel])
        Ms = S @ Mp
        return Ms / Ms[2, 2]

    for f, img in it:
        if cancel is not None and cancel():
            break
        steps = len(gap) + 1
        V = M @ np.linalg.inv(M_prev)                   # last per-frame motion
        Mp = np.linalg.matrix_power(V, steps) @ M if steps < 4 else V @ M
        result = None
        # a shot change: points can still "match" unrelated texture, so the whole region must
        # look like it did (a flash frame is bridged like a blurred one; a cut stays lost)
        changed = scene_changed(last_img, img)
        tries = [(Mp, 10, False)]
        jump = _coarse_jump(last_img, img, _apply(M, corners0), reach * steps ** 0.5)
        if jump is not None:
            c_now = _apply(M, np.array([[cx, cy]]))[0]
            moved = _apply(Mp, np.array([[cx, cy]]))[0] - c_now
            if math.hypot(jump[0] - moved[0], jump[1] - moved[1]) > 8:
                # the whole region went somewhere the prediction does not explain (whip pan,
                # shake): trust the coarse search first, repeating texture can fool the points
                T = np.eye(3)
                T[:2, 2] = jump
                tries.append((T @ M, 10, False))
        tries.append((Mp, 14, True))
        for ti, (Mt, search, blur) in enumerate(tries):
            if blur and result is not None:
                break
            new, ok = _match_points(img, start, refs, Mt, r, search, blur)
            idx = np.nonzero(ok)[0]
            if len(idx) < 2:
                continue
            cands = []
            fit = _fit_trusted(start, new, idx, age, persp) if len(idx) >= need else None
            if fit is not None:
                Mn, inl = fit
                good = np.zeros(len(start), bool)
                good[idx[inl]] = True
                cands.append((steady(Mn, Mt, good, new) if persp else Mn, good))
            if persp:
                # too few or too noisy points for a perspective fit this frame: update position,
                # scale and rotation only and keep the perspective (never worse than Similarity)
                fit = _fit_trusted(_apply(Mt, start), new, idx, age, False)
                if fit is not None:
                    S, inl = fit
                    good = np.zeros(len(start), bool)
                    good[idx[inl]] = True
                    Ms = S @ Mt
                    cands.append((Ms / Ms[2, 2], good))
                if len(cands) == 2:
                    # a new perspective only when it explains the points clearly better than
                    # moving the current one (extra freedom also fits noise)
                    # (residual per remaining degree of freedom: 8 unknowns vs 4)
                    sel = cands[0][1] | cands[1][1]
                    n2 = 2 * int(sel.sum())

                    def err(M, dof):
                        return float(((_apply(M, start[sel]) - new[sel]) ** 2).sum()) / max(1, n2 - dof)
                    if n2 <= 16 or err(cands[0][0], 8) > 0.64 * err(cands[1][0], 4):
                        cands.reverse()
            for Mn, good in cands:
                if not accept(Mn, Mt, len(idx), good, 2):
                    continue
                # the prediction and the coarse search can both "work" on repeating texture:
                # keep whichever makes the whole region look most like it did
                score = _region_score(grid, last_img, M_last, img, Mn)
                if changed and score < CUT_SCORE:
                    break
                if result is None or score > result[4] + 0.05:
                    result = (Mn, new, good, blur, score, ti == 1 and not blur)
                break
        if result is None:
            if not gap:
                cut_first = changed
            gap.append(f)
            if len(gap) > COAST:
                out.lost_at, out.reason = gap[0], "cut" if cut_first else "lost"
                break
            continue
        Mn, new, good, blurred, _score, jumped = result
        # frames bridged by prediction: fill them in between the two matched frames
        for i, fg in enumerate(gap):
            out.matrices[fg] = _interp(M, Mn, (i + 1) / (len(gap) + 1))
            out.points[fg] = 0
        if jumped:
            M_prev = np.linalg.inv(V) @ Mn       # a jump is a one-off: keep the motion from before it
        elif gap:
            M_prev = _interp(M, Mn, len(gap) / (len(gap) + 1))
        else:
            M_prev = M
        gap = []
        M = Mn
        start = start[good]
        age = age[good] + 1
        refs = [rf for rf, g_ in zip(refs, good) if g_]
        cur = new[good]
        if not blurred:
            last_img, M_last = img, Mn
        if len(start) < max(need + 2, MAX_FEATURES // 2) and not blurred:
            quad = _apply(M, corners0)
            x0_, y0_ = quad.min(0)
            x1_, y1_ = quad.max(0)
            cand = features(img, (x0_, y0_, x1_, y1_), MAX_FEATURES)
            far = [c for c in cand if not len(cur) or np.min(((cur - c) ** 2).sum(1)) > (2 * r) ** 2]
            far = far[:MAX_FEATURES - len(start)]
            if far:
                far = np.array(far)
                start = np.vstack([start, _apply(np.linalg.inv(M), far)])
                age = np.r_[age, np.zeros(len(far), int)]
                refs += [(img, x, y, M.copy()) for x, y in far]
        out.matrices[f] = M.copy()
        out.points[f] = len(start)
    if gap and out.lost_at is None:
        out.lost_at, out.reason = gap[0], "cut" if cut_first else "lost"
    return out


def to_uv(M: np.ndarray, w: int, h: int) -> np.ndarray:
    """Pixel-space map of a (w x h) tracking frame -> picture (uv) map."""
    S = np.array([[w, 0, -0.5], [0, h, -0.5], [0, 0, 1.0]])
    return np.linalg.inv(S) @ M @ S
