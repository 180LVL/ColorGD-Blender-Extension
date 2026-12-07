"""24-patch colour chart calibration.  Pure numpy, no ``bpy``.

The user places the chart's four corners in the viewer (dark-skin patch top
left).  The 4 x 6 patch centres are interpolated between the corners and the
inner part of every patch is averaged in scene-linear light.  A 3 x 3 matrix
(exposure, white balance and colour response in one) is solved by weighted
least squares so the measured patches match the reference chart; the greys
count double so neutrals land exactly.  The result is reported as CIE
ΔE2000 before / after.

Reference: the published sRGB (D65) values of the classic 24-patch
ColorChecker layout.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

ROWS, COLS = 4, 6
NAMES = ("Dark skin", "Light skin", "Blue sky", "Foliage", "Blue flower", "Bluish green",
         "Orange", "Purplish blue", "Moderate red", "Purple", "Yellow green", "Orange yellow",
         "Blue", "Green", "Red", "Yellow", "Magenta", "Cyan",
         "White", "Neutral 8", "Neutral 6.5", "Neutral 5", "Neutral 3.5", "Black")
REFERENCE_SRGB8 = np.array([
    (115, 82, 68), (194, 150, 130), (98, 122, 157), (87, 108, 67), (133, 128, 177), (103, 189, 170),
    (214, 126, 44), (80, 91, 166), (193, 90, 99), (94, 60, 108), (157, 188, 64), (224, 163, 46),
    (56, 61, 150), (70, 148, 73), (175, 54, 60), (231, 199, 31), (187, 86, 149), (8, 133, 161),
    (243, 243, 242), (200, 200, 200), (160, 160, 160), (122, 122, 121), (85, 85, 85), (52, 52, 52)], np.float64)
NEUTRALS = tuple(range(18, 24))


class ChartError(Exception):
    pass


def srgb_to_linear(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, np.float64)
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(v: np.ndarray) -> np.ndarray:
    v = np.clip(np.asarray(v, np.float64), 0, None)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)


REFERENCE_LINEAR = srgb_to_linear(REFERENCE_SRGB8 / 255.0)
DEFAULT_CORNERS = ((0.3, 0.7), (0.7, 0.7), (0.7, 0.3), (0.3, 0.3))  # TL, TR, BR, BL (picture 0..1, y up)


def patch_centers(corners: Sequence[Tuple[float, float]]) -> np.ndarray:
    """(24, 2) patch centres (u, v), row by row from the top-left (dark skin) patch."""
    tl, tr, br, bl = (np.asarray(c, np.float64) for c in corners)
    out = []
    for r in range(ROWS):
        t = (r + 0.5) / ROWS
        for c in range(COLS):
            s = (c + 0.5) / COLS
            out.append((1 - s) * (1 - t) * tl + s * (1 - t) * tr + s * t * br + (1 - s) * t * bl)
    return np.array(out)


def sample(img: np.ndarray, corners: Sequence[Tuple[float, float]], fraction: float = 0.4,
           allow_missing: bool = True) -> np.ndarray:
    """Mean colour of the inner ``fraction`` of every patch. ``img`` is (H, W, 3), row 0 at the bottom.
    Patches outside the picture are NaN rows (``allow_missing``) or raise ChartError."""
    h, w = img.shape[:2]
    cen = patch_centers(corners)
    tl, tr, br, bl = (np.asarray(c, np.float64) for c in corners)
    pw = 0.5 * (np.linalg.norm((tr - tl) * (w, h)) + np.linalg.norm((br - bl) * (w, h))) / COLS
    ph = 0.5 * (np.linalg.norm((bl - tl) * (w, h)) + np.linalg.norm((br - tr) * (w, h))) / ROWS
    r = max(1, int(min(pw, ph) * fraction / 2))
    out = np.zeros((len(cen), 3))
    for i, (u, v) in enumerate(cen):
        x, y = int(np.floor(u * w)), int(np.floor(v * h))
        x0, x1 = max(0, x - r), min(w, x + r + 1)
        y0, y1 = max(0, y - r), min(h, y + r + 1)
        if not (0 <= x < w and 0 <= y < h) or x1 - x0 < r + 1 or y1 - y0 < r + 1:
            if allow_missing:
                out[i] = np.nan
                continue
            raise ChartError("Patch %d (%s) is outside the picture" % (i + 1, NAMES[i]))
        out[i] = img[y0:y1, x0:x1, :3].reshape(-1, 3).mean(axis=0)
    return out


MIN_PATCHES = 12      # fewest patches a calibration may use (partly hidden / cut off charts)


def check(measured: np.ndarray, used: Optional[np.ndarray] = None) -> None:
    """Raise ChartError if the samples do not look like the chart (corners misplaced).
    ``used``: mask of the patches to judge (hidden / cut-off ones are left out)."""
    used = np.ones(len(measured), bool) if used is None else np.asarray(used, bool)
    y = measured @ np.array([0.2126, 0.7152, 0.0722])
    nu = [i for i in NEUTRALS if used[i]]
    cu = [i for i in range(18) if used[i]]
    if len(nu) < 2:
        if len(nu) == 0 and len(cu) >= MIN_PATCHES:
            return
        raise ChartError("Too few grey patches are visible to check the chart")
    grey = y[nu]
    if not np.all(np.diff(grey) < 0):
        raise ChartError("The bottom row is not a white-to-black grey scale: check the corner placement "
                         "(dark skin = top left)")
    span = (nu[-1] - nu[0]) / 5.0          # brightness ratio expected over the visible part of the scale
    if grey[0] < 3.0 ** span * max(grey[-1], 1e-6):
        raise ChartError("White and black patches are too close: the chart is not under the corners or is too dark")
    gch = np.abs(measured[nu] - grey[:, None]).max(axis=1) / np.maximum(grey, 1e-6)
    col = np.abs(measured[cu] - y[cu, None]).max(axis=1) / np.maximum(y[cu], 1e-6)
    if len(cu) and np.median(gch) > np.median(col):
        raise ChartError("The grey patches are more colourful than the colour patches: the corners are probably "
                         "rotated (dark skin must be top left)")


def solve(measured: np.ndarray, reference: np.ndarray = REFERENCE_LINEAR,
          used: Optional[np.ndarray] = None) -> np.ndarray:
    """3 x 3 matrix M with M @ measured_i ~ reference_i (weighted least squares, ``used`` patches)."""
    used = np.ones(len(measured), bool) if used is None else np.asarray(used, bool)
    wts = np.ones(len(measured))
    wts[list(NEUTRALS)] = 2.0
    wts = wts[used]
    A = measured[used] * wts[:, None]
    B = reference[used] * wts[:, None]
    X, *_ = np.linalg.lstsq(A, B, rcond=None)   # A @ X = B  ->  M = X.T
    return X.T


# ---------------------------------------------------------------------------
# CIE ΔE2000
# ---------------------------------------------------------------------------
_M_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                   [0.0193339, 0.1191920, 0.9503041]])
_WHITE = _M_XYZ.sum(axis=1)


def lab(linear_rgb: np.ndarray) -> np.ndarray:
    xyz = np.asarray(linear_rgb, np.float64) @ _M_XYZ.T / _WHITE
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(np.maximum(xyz, 0)), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def delta_e2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    C1, C2 = np.hypot(a1, b1), np.hypot(a2, b2)
    Cm = (C1 + C2) / 2
    G = 0.5 * (1 - np.sqrt(Cm ** 7 / (Cm ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    dLp = L2 - L1
    dCp = C2p - C1p
    dh = h2p - h1p
    dh = np.where(C1p * C2p == 0, 0, np.where(dh > 180, dh - 360, np.where(dh < -180, dh + 360, dh)))
    dHp = 2 * np.sqrt(C1p * C2p) * np.sin(np.radians(dh / 2))
    Lpm = (L1 + L2) / 2
    Cpm = (C1p + C2p) / 2
    hs = h1p + h2p
    hpm = np.where(C1p * C2p == 0, hs,
                   np.where(np.abs(h1p - h2p) <= 180, hs / 2, np.where(hs < 360, (hs + 360) / 2, (hs - 360) / 2)))
    T = (1 - 0.17 * np.cos(np.radians(hpm - 30)) + 0.24 * np.cos(np.radians(2 * hpm))
         + 0.32 * np.cos(np.radians(3 * hpm + 6)) - 0.20 * np.cos(np.radians(4 * hpm - 63)))
    dtheta = 30 * np.exp(-((hpm - 275) / 25) ** 2)
    Rc = 2 * np.sqrt(Cpm ** 7 / (Cpm ** 7 + 25.0 ** 7))
    Sl = 1 + 0.015 * (Lpm - 50) ** 2 / np.sqrt(20 + (Lpm - 50) ** 2)
    Sc = 1 + 0.045 * Cpm
    Sh = 1 + 0.015 * Cpm * T
    Rt = -np.sin(np.radians(2 * dtheta)) * Rc
    return np.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


@dataclass
class Calibration:
    matrix: np.ndarray           # 3 x 3, scene-linear
    de_before: float             # mean ΔE2000 of the patches before
    de_after: float              # ... after
    de_max_after: float
    worst: str                   # name of the worst patch after calibration
    used: int = 24               # patches the matrix was solved from
    ignored: Tuple[str, ...] = ()  # patches left out: outside the picture or covered (outliers)


def calibrate(measured: np.ndarray) -> Calibration:
    """Solve the chart matrix. Patches outside the picture (NaN rows) are left out; so are patches
    that disagree strongly with the others after a first solve (covered by a finger, a reflection
    or a shadow) — at most a quarter of them, and at least ``MIN_PATCHES`` must remain."""
    measured = np.asarray(measured, np.float64)
    used = ~np.isnan(measured).any(axis=1)
    if used.sum() < MIN_PATCHES:
        raise ChartError("Only %d of the 24 patches are inside the picture (%d needed)" % (used.sum(), MIN_PATCHES))
    safe = np.where(used[:, None], measured, 0.0)
    check(safe, used)
    ref_lab = lab(REFERENCE_LINEAR)
    limit = max(MIN_PATCHES, int(used.sum()) - 6)
    while used.sum() > limit:
        # leave out the single worst patch while it clearly disagrees with the rest
        M = solve(safe, used=used)
        after = delta_e2000(lab(safe @ M.T), ref_lab)
        med = float(np.median(after[used]))
        k = int(np.argmax(np.where(used, after, -1)))
        if after[k] <= max(5.0, 4.0 * med):
            break
        used[k] = False
    check(safe, used)
    M = solve(safe, used=used)
    before = delta_e2000(lab(safe), ref_lab)[used]
    after_all = delta_e2000(lab(safe @ M.T), ref_lab)
    after = after_all[used]
    i = int(np.argmax(np.where(used, after_all, -1)))
    ignored = tuple(NAMES[k] for k in range(len(NAMES)) if not used[k])
    return Calibration(M, float(before.mean()), float(after.mean()), float(after.max()), NAMES[i],
                       int(used.sum()), ignored)


def synthetic_chart(w: int = 600, h: int = 400, corners=DEFAULT_CORNERS, transform=None,
                    background: float = 0.18) -> np.ndarray:
    """Linear test image with the chart drawn between ``corners`` (for tests / demos)."""
    img = np.full((h, w, 3), background, np.float64)
    tl, tr, br, bl = (np.asarray(c) for c in corners)
    ys, xs = np.mgrid[0:h, 0:w]
    u, v = (xs + 0.5) / w, (ys + 0.5) / h
    # invert the bilinear map approximately by sampling (charts here are axis-aligned rectangles)
    x0, x1 = min(tl[0], bl[0]), max(tr[0], br[0])
    y0, y1 = min(bl[1], br[1]), max(tl[1], tr[1])
    s = (u - x0) / (x1 - x0)
    t = (y1 - v) / (y1 - y0)
    inside = (s >= 0) & (s < 1) & (t >= 0) & (t < 1)
    col = np.clip((s * COLS).astype(int), 0, COLS - 1)
    row = np.clip((t * ROWS).astype(int), 0, ROWS - 1)
    fs, ft = s * COLS - col, t * ROWS - row
    gap = (fs < 0.1) | (fs > 0.9) | (ft < 0.1) | (ft > 0.9)
    ref = REFERENCE_LINEAR if transform is None else REFERENCE_LINEAR @ np.asarray(transform).T
    idx = row * COLS + col
    m = inside & ~gap
    img[m] = ref[idx[m]]
    img[inside & gap] = 0.02
    return img.astype(np.float32)


def patch_names() -> List[str]:
    return list(NAMES)


# ---------------------------------------------------------------------------
# automatic chart detection
# ---------------------------------------------------------------------------
DETECT_SIDE = 900


def _shrink(img: np.ndarray, side: int) -> np.ndarray:
    h, w = img.shape[:2]
    k = max(1, int(np.ceil(max(h, w) / float(side))))
    if k == 1:
        return img[..., :3].astype(np.float64)
    hh, ww = (h // k) * k, (w // k) * k
    return img[:hh, :ww, :3].reshape(hh // k, k, ww // k, k, 3).mean(axis=(1, 3))


def _label(mask: np.ndarray) -> np.ndarray:
    """4-connected component labels of ``mask`` (label = smallest pixel index; -1 outside). numpy only."""
    h, w = mask.shape
    n = h * w
    big = n
    lab = np.where(mask.ravel(), np.arange(n), big)
    right = (mask[:, :-1] & mask[:, 1:])
    down = (mask[:-1, :] & mask[1:, :])
    for _ in range(400):
        L = lab.reshape(h, w)
        m = L.copy()
        m[:, :-1] = np.where(right, np.minimum(m[:, :-1], L[:, 1:]), m[:, :-1])
        m[:, 1:] = np.where(right, np.minimum(m[:, 1:], L[:, :-1]), m[:, 1:])
        m[:-1, :] = np.where(down, np.minimum(m[:-1, :], L[1:, :]), m[:-1, :])
        m[1:, :] = np.where(down, np.minimum(m[1:, :], L[:-1, :]), m[1:, :])
        new = m.ravel()
        ext = np.append(new, big)
        for _j in range(8):                      # pointer jumping: follow labels to their roots
            nxt = np.minimum(new, ext[new])
            if np.array_equal(nxt, new):
                break
            new = nxt
            ext = np.append(new, big)
        if np.array_equal(new, lab):
            break
        lab = new
    return np.where(lab == big, -1, lab).reshape(h, w)


def _squares(disp: np.ndarray):
    """Flat, square-ish regions: (centroid xy, side, mean colour) arrays."""
    h, w = disp.shape[:2]
    pad = np.pad(disp, ((1, 1), (1, 1), (0, 0)), mode="edge")
    blur = sum(pad[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9.0
    gx = np.abs(np.diff(blur, axis=1, append=blur[:, -1:]))
    gy = np.abs(np.diff(blur, axis=0, append=blur[-1:, :]))
    grad = (gx + gy).max(axis=2)
    t = max(0.02, 3.0 * float(np.median(grad)))
    flat = grad < t
    er = flat.copy()                       # erode by one pixel: patches separate from their borders
    er[1:, :] &= flat[:-1, :]
    er[:-1, :] &= flat[1:, :]
    er[:, 1:] &= flat[:, :-1]
    er[:, :-1] &= flat[:, 1:]
    lab = _label(er)
    ids = lab.ravel()
    sel = ids >= 0
    uniq, inv = np.unique(ids[sel], return_inverse=True)
    if not len(uniq):
        return np.zeros((0, 2)), np.zeros(0), np.zeros((0, 3))
    ys, xs = np.mgrid[0:h, 0:w]
    x, y = xs.ravel()[sel].astype(np.float64), ys.ravel()[sel].astype(np.float64)
    cnt = np.bincount(inv).astype(np.float64)
    sx, sy = np.bincount(inv, x), np.bincount(inv, y)
    mx, my = sx / cnt, sy / cnt
    vxx = np.bincount(inv, x * x) / cnt - mx * mx
    vyy = np.bincount(inv, y * y) / cnt - my * my
    vxy = np.bincount(inv, x * y) / cnt - mx * my
    tr, det = vxx + vyy, vxx * vyy - vxy * vxy
    disc = np.sqrt(np.maximum(tr * tr / 4 - det, 0))
    l1, l2 = tr / 2 + disc, np.maximum(tr / 2 - disc, 1e-9)
    a, b = np.sqrt(12 * l1), np.sqrt(12 * l2)
    fill = cnt / np.maximum(a * b, 1e-9)
    col = np.stack([np.bincount(inv, disp.reshape(-1, 3)[sel][:, c]) / cnt for c in range(3)], -1)
    # bounding box of each region: drop squares cut by the frame edge (their centre is off)
    xi, yi = xs.ravel()[sel], ys.ravel()[sel]
    nb = len(uniq)
    xmin = np.full(nb, w); np.minimum.at(xmin, inv, xi)
    ymin = np.full(nb, h); np.minimum.at(ymin, inv, yi)
    xmax = np.full(nb, -1); np.maximum.at(xmax, inv, xi)
    ymax = np.full(nb, -1); np.maximum.at(ymax, inv, yi)
    inner = (xmin > 1) & (ymin > 1) & (xmax < w - 2) & (ymax < h - 2)
    ok = inner & (cnt >= 12) & (cnt <= 0.03 * h * w) & (fill > 0.8) & (fill < 1.2) & (a / b < 1.7)
    return np.stack([mx, my], -1)[ok], np.sqrt(cnt[ok]), col[ok]


def _grid(cen: np.ndarray, size: np.ndarray):
    """Assign integer grid coordinates to square centres that form a regular lattice.
    Returns the best (coords (n, 2) int, centres (n, 2)) with a 6 x 4 / 4 x 6 span, or None."""
    n = len(cen)
    if n < 12:
        return None
    best = None
    d2 = ((cen[:, None, :] - cen[None, :, :]) ** 2).sum(-1)
    np.fill_diagonal(d2, np.inf)
    order = np.argsort(-size)
    seen = set()          # squares already in a lattice that was tried (e.g. floor tiles)
    for seed in order:
        if int(seed) in seen:
            continue
        similar = np.abs(size / size[seed] - 1) < 0.35
        # the two lattice directions from the seed's nearest similar neighbours
        cand = np.nonzero(similar)[0]
        cand = cand[cand != seed]
        if len(cand) < 4:
            continue
        near = cand[np.argsort(d2[seed, cand])[:4]]
        dist = np.sqrt(d2[seed, near])
        if dist[0] > 3.0 * size[seed]:
            continue
        v1 = cen[near[0]] - cen[seed]
        v2 = None
        for q in near[1:]:
            v = cen[q] - cen[seed]
            c = abs(np.dot(v, v1)) / (np.linalg.norm(v) * np.linalg.norm(v1))
            if c < 0.5 and np.linalg.norm(v) < 1.6 * np.linalg.norm(v1):
                v2 = v
                break
        if v2 is None:
            continue
        coords = {int(seed): (0, 0)}
        basis = {int(seed): (v1, v2)}
        queue = [int(seed)]
        used = {(0, 0)}
        while queue:
            p = queue.pop()
            a, b = coords[p]
            e1, e2 = basis[p]
            for da, db, vec in ((1, 0, e1), (-1, 0, -e1), (0, 1, e2), (0, -1, -e2)):
                want = cen[p] + vec
                dd = ((cen - want) ** 2).sum(1)
                q = int(np.argmin(dd))
                if dd[q] > (0.3 * np.linalg.norm(vec)) ** 2 or not similar[q] or q in coords:
                    continue
                key = (a + da, b + db)
                if key in used:
                    continue
                coords[q] = key
                used.add(key)
                # adapt the local lattice vectors (perspective changes them across the chart)
                step = cen[q] - cen[p]
                ne1 = step * da if da else e1
                ne2 = step * db if db else e2
                basis[q] = (ne1, ne2)
                queue.append(q)
        seen.update(coords)
        if len(coords) < 12:
            continue
        idx = np.array(list(coords))
        cc_ = np.array([coords[i] for i in idx])
        cc_ -= cc_.min(0)
        span = tuple(cc_.max(0) + 1)
        # the whole chart (6 x 4), or a part of it (cut off by the frame edge or covered)
        if not ((span[0] <= 6 and span[1] <= 4) or (span[0] <= 4 and span[1] <= 6)) or min(span) < 3:
            continue
        full = span in ((6, 4), (4, 6))
        rank = (full, len(idx))
        if best is None or rank > best[2]:
            best = (cc_, cen[idx], rank)
            if full and len(idx) >= 22:
                break
    return None if best is None else best[:2]


def _placements(span):
    """Every way a lattice with ``span`` (a, b) can lie on the 6 x 4 chart: functions chart (col, row)
    -> lattice (a, b) (transposed, mirrored, shifted when only part of the chart was found)."""
    out = []
    for trans in (False, True):
        ca, cb = (ROWS, COLS) if trans else (COLS, ROWS)     # chart size along lattice a / b
        if span[0] > ca or span[1] > cb:
            continue
        for fa in (False, True):
            for fb in (False, True):
                for oa in range(ca - span[0] + 1):
                    for ob in range(cb - span[1] + 1):
                        def f(col, row, trans=trans, fa=fa, fb=fb, oa=oa, ob=ob, ca=ca, cb=cb):
                            a, b = (row, col) if trans else (col, row)
                            a = ca - 1 - a if fa else a
                            b = cb - 1 - b if fb else b
                            return a - oa, b - ob
                        out.append(f)
    return out


    return best


def detect(img_linear: np.ndarray) -> List[Tuple[float, float]]:
    """Find a 24-patch chart in a scene-linear picture (row 0 at the bottom).
    Returns the four corners (TL, TR, BR, BL; dark skin top left) in picture units, or raises ChartError.
    Small charts are searched again at a higher resolution; a chart that is partly cut off by the
    frame edge or partly covered is found from its visible patches (at least ``MIN_PATCHES``) and
    the corners are extended over the whole chart (they may lie outside the picture)."""
    from .tracker import fit_homography
    img = np.asarray(img_linear)
    best, best_score, found_any = None, None, False
    k0 = max(1, int(np.ceil(max(img.shape[:2]) / float(DETECT_SIDE))))
    steps = sorted({k0, max(1, k0 // 2), 1}, reverse=True)    # coarse first; full resolution for small charts
    for k in steps:
        small = _shrink(img, int(np.ceil(max(img.shape[:2]) / float(k))))
        h, w = small.shape[:2]
        y = small @ np.array([0.2126, 0.7152, 0.0722])
        gain = 0.9 / max(1e-6, float(np.percentile(y, 99.5)))
        disp = linear_to_srgb(np.clip(small * gain, 0, 1))
        cen, size, _col = _squares(disp)
        found = _grid(cen, size)
        if found is None:
            continue
        found_any = True
        coords, pts = found
        span = tuple(coords.max(0) + 1)
        if span in ((6, 4), (4, 6)):
            H = fit_homography(coords.astype(np.float64), pts)
        else:
            # part of the chart: a perspective map would be extrapolated badly over the
            # missing patches, an affine one (parallel lines stay parallel) holds better
            A_, *_ = np.linalg.lstsq(np.c_[coords, np.ones(len(coords))], pts, rcond=None)
            H = np.vstack([A_.T, [0, 0, 1.0]])
        for f in _placements(span):
            corners = []
            for col, row in ((-0.5, -0.5), (COLS - 0.5, -0.5), (COLS - 0.5, ROWS - 0.5), (-0.5, ROWS - 0.5)):
                a, b = f(col, row)
                q = H @ np.array([a, b, 1.0])
                corners.append(((q[0] / q[2] + 0.5) / w, (q[1] / q[2] + 0.5) / h))
            try:
                cal = calibrate(sample(img, corners))
            except (ChartError, np.linalg.LinAlgError):
                continue
            score = cal.de_after + 0.15 * (24 - cal.used)   # prefer the placement that explains most patches
            if best_score is None or score < best_score:
                best, best_score = corners, score
        if best is not None and best_score < 8.0:
            break
    if best is None or best_score >= 12.0:
        if found_any:
            raise ChartError("A grid of squares was found but it does not read as the 24-patch chart: place the "
                             "corners by hand")
        raise ChartError("No colour chart found: at least half of the chart must be visible, with patches a few "
                         "pixels wide; or place the corners by hand")
    return [(float(u), float(v)) for u, v in best]
