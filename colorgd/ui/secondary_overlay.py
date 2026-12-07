"""Viewer overlays for power windows (outline + handles) and the colour chart grid, and their drag logic.

Coordinates: picture u, v in 0..1 with v up (the same as the grade's window params)."""
from __future__ import annotations

import json
import math
from typing import List, Tuple

from .. import grading, runtime
from ..core import animation as anim
from ..core import color_chart as cc
from ..core.param_layout import window_points
from . import draw2d as d2
from . import theme, widgets

HANDLE = 6.0
ROT_ARM = 0.07   # rotation handle distance beyond the shape (picture heights)


def _to_px(rect, u, v):
    x, y, w, h = rect
    return x + u * w, y + v * h


def _local_to_uv(cx, cy, rot, asp, qx, qy):
    cr, sr = math.cos(rot), math.sin(rot)
    dx = qx * cr - qy * sr
    dy = qx * sr + qy * cr
    return cx + dx / asp, cy + dy


def _uv_to_local(cx, cy, rot, asp, u, v):
    dx, dy = (u - cx) * asp, v - cy
    cr, sr = math.cos(rot), math.sin(rot)
    return dx * cr + dy * sr, -dx * sr + dy * cr


def window_geometry(p: dict, i: int, asp: float):
    """Outline (list of uv points, closed?) and handles [(name, u, v)] of window ``i`` from grade params."""
    k = "win%d_" % i
    shape = p[k + "shape"]
    cx, cy = float(p[k + "x"]), float(p[k + "y"])
    rot = math.radians(float(p[k + "rot"]))
    hw, hh = max(1e-4, float(p[k + "w"]) * 0.5 * asp), max(1e-4, float(p[k + "h"]) * 0.5)
    soft = float(p[k + "soft"])
    outlines: List[Tuple[list, bool, bool]] = []   # (points, closed, faint)
    handles = []
    if shape == "POLYGON":
        pts = window_points(p[k + "points"])
        if pts:
            outlines.append((pts, len(pts) > 2, False))
        handles = [("pt%d" % j, u, v) for j, (u, v) in enumerate(pts)]
        if pts:
            handles.append(("center", cx, cy))
        return outlines, handles
    if shape == "GRADIENT":
        L = 3.0
        for off, faint in ((0.0, False), (soft * 0.5, True), (-soft * 0.5, True)):
            outlines.append(([_local_to_uv(cx, cy, rot, asp, -L, off), _local_to_uv(cx, cy, rot, asp, L, off)], False,
                             faint))
        handles = [("center", cx, cy), ("rot",) + _local_to_uv(cx, cy, rot, asp, 0.0, 0.12)]
        return outlines, handles
    if shape == "ELLIPSE":
        for r, faint in ((1.0, False), (1.0 + soft, True), (max(0.02, 1.0 - soft), True)):
            outlines.append(([_local_to_uv(cx, cy, rot, asp, hw * r * math.cos(t), hh * r * math.sin(t))
                              for t in (2 * math.pi * n / 64 for n in range(64))], True, faint))
    else:
        for r, faint in ((1.0, False), (1.0 + soft, True), (max(0.02, 1.0 - soft), True)):
            outlines.append(([_local_to_uv(cx, cy, rot, asp, hw * r * a, hh * r * b)
                              for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))], True, faint))
    handles = [("center", cx, cy), ("size",) + _local_to_uv(cx, cy, rot, asp, hw, hh),
               ("rot",) + _local_to_uv(cx, cy, rot, asp, 0.0, hh + ROT_ARM)]
    return outlines, handles


def draw(area, st, item, rect, frame, s):
    """Draw the active window (and the chart grid in chart mode) over the image rect (x, y, w, h)."""
    if item is None:
        return
    x, y, w, h = rect
    asp = item.width / max(1, item.height) if item.height else w / max(1.0, h)
    if st.chart_mode:
        _draw_chart(area, st, rect, s)
        return
    if not st.window_overlay:
        return
    i = int(st.window_active)
    p = grading.item_grade(item, frame)["params"]
    if not p.get("win%d_enabled" % i):
        return
    outlines, handles = window_geometry(p, i, asp)
    d2.scissor(x, y, w, h)
    col = theme.accent()
    for pts, closed, faint in outlines:
        px = [_to_px(rect, u, v) for u, v in pts]
        d2.lines(px, theme.alpha(theme.WHITE, 0.35) if faint else theme.WHITE, (1.0 if faint else 1.6) * s,
                 loop=closed)
    if p["win%d_shape" % i] == "GRADIENT":
        # arrow toward the corrected side
        k = "win%d_" % i
        cx, cy, rot = float(p[k + "x"]), float(p[k + "y"]), math.radians(float(p[k + "rot"]))
        a = _to_px(rect, cx, cy)
        b = _to_px(rect, *_local_to_uv(cx, cy, rot, asp, 0.0, 0.08))
        d2.segments([(a, b)], col, 2 * s)
    d2.scissor_off()
    cx_, cy_ = None, None
    for name, u, v in handles:
        hx, hy = _to_px(rect, u, v)
        if name == "rot":
            cx_, cy_ = _to_px(rect, *next((hu, hv) for n, hu, hv in handles if n == "center"))
            d2.segments([((cx_, cy_), (hx, hy))], theme.alpha(theme.WHITE, 0.5), 1 * s)
        r = HANDLE * s * (1.25 if name == "center" else 1.0)
        d2.circle(hx, hy, r + 1.5 * s, theme.WHITE)
        d2.circle(hx, hy, r, col if name in ("center",) else theme.PANEL)
        tip = {"center": "Drag to move the window", "size": "Drag to resize the window",
               "rot": "Drag to rotate the window"}.get(name, "Drag to move this point")
        widgets.add(area, hx - r - 3 * s, hy - r - 3 * s, 2 * (r + 3 * s), 2 * (r + 3 * s), "win:%s" % name,
                    "win_handle", tip=tip, handle=name, index=i, rect=rect)
    label = "Window %d%s" % (i, "  (outside)" if p["win%d_outside" % i] else "")
    if st.window_draw and p["win%d_shape" % i] == "POLYGON":
        label += "  -  click to add points (%d/%d), right-click to finish" % (
            len(window_points(p["win%d_points" % i])), 12)
    tracked = i in grading.item_tracks(item)
    if tracked:
        label += "  -  tracked"
    d2.text(x + 6 * s, y + 6 * s, label, 10 * s, theme.WHITE)


def _draw_chart(area, st, rect, s):
    c = st.chart_corners
    corners = [(c[0], c[1]), (c[2], c[3]), (c[4], c[5]), (c[6], c[7])]
    px = [_to_px(rect, u, v) for u, v in corners]
    d2.lines(px, theme.WHITE, 1.6 * s, loop=True)
    cen = cc.patch_centers(corners)
    for n, (u, v) in enumerate(cen):
        hx, hy = _to_px(rect, u, v)
        ref = cc.REFERENCE_SRGB8[n]
        d2.rect(hx - 4 * s, hy - 4 * s, 8 * s, 8 * s, (ref[0] / 255, ref[1] / 255, ref[2] / 255, 1.0))
        d2.lines([(hx - 4 * s, hy - 4 * s), (hx + 4 * s, hy - 4 * s), (hx + 4 * s, hy + 4 * s),
                  (hx - 4 * s, hy + 4 * s)], theme.WHITE, 1 * s, loop=True)
    for n, (hx, hy) in enumerate(px):
        r = HANDLE * s * 1.2
        d2.circle(hx, hy, r + 1.5 * s, theme.WHITE)
        d2.circle(hx, hy, r, theme.accent())
        widgets.add(area, hx - r - 3 * s, hy - r - 3 * s, 2 * (r + 3 * s), 2 * (r + 3 * s), "chart:%d" % n,
                    "chart_corner", tip="Drag onto the %s corner of the chart (outer corner of the %s patch)"
                    % (("top-left", "top-right", "bottom-right", "bottom-left")[n],
                       ("dark skin", "bluish green", "black", "white")[n]), corner=n, rect=rect)
    d2.text(rect[0] + 6 * s, rect[1] + 6 * s, "Colour chart: drag the 4 corners onto the chart, then Calibrate", 10 * s,
            theme.WHITE)


# ---------------------------------------------------------------------------
# interaction (called from studio_events)
# ---------------------------------------------------------------------------
def drag_window(item, handle: str, i: int, u: float, v: float, shift: bool = False) -> None:
    """Move window handle ``handle`` of window ``i`` to picture point (u, v) at the current frame.
    On a tracked window the edit is mapped back to where the window was placed (its base), so the
    track keeps moving, scaling and turning it."""
    g = item.grade
    k = "win%d_" % i
    tr = grading.item_tracks(item).get(i)
    asp = tr.aspect if tr else item.width / max(1, item.height)
    smp = anim.track_sample(tr, item.current_frame) if tr else anim.IDENTITY
    bx, by = float(getattr(g, k + "x")), float(getattr(g, k + "y"))
    M = anim.sample_matrix(smp, (bx, by), asp)
    cx, cy = bx + smp[0], by + smp[1]                       # centre as shown
    rot = math.radians(float(getattr(g, k + "rot")) + smp[3])
    sc = smp[2]
    if handle == "center":
        du, dv = u - cx, v - cy
        setattr(g, k + "x", bx + du)
        setattr(g, k + "y", by + dv)
        pts = window_points(getattr(g, k + "points"))
        if pts:
            import numpy as np
            Mi = np.linalg.inv(M)
            moved = []
            for a, b in pts:
                sx, sy = anim.apply_matrix(M, a, b)
                moved.append([round(c, 6) for c in anim.apply_matrix(Mi, sx + du, sy + dv)])
            if len(smp) < 13:     # similarity: the pivot moved with the centre, so move the points the same
                moved = [[round(a + du, 6), round(b + dv, 6)] for a, b in pts]
            setattr(g, k + "points", json.dumps(moved))
    elif handle == "size":
        qx, qy = _uv_to_local(cx, cy, rot, asp, u, v)
        w_, h_ = max(0.01, 2 * abs(qx) / asp / sc), max(0.01, 2 * abs(qy) / sc)
        if shift:   # keep the aspect ratio
            r = float(getattr(g, k + "w")) / max(1e-4, float(getattr(g, k + "h")))
            h_ = max(h_, w_ / r)
            w_ = h_ * r
        setattr(g, k + "w", min(3.0, w_))
        setattr(g, k + "h", min(3.0, h_))
    elif handle == "rot":
        dx, dy = (u - cx) * asp, v - cy
        ang = math.degrees(math.atan2(dy, dx)) - 90.0
        if shift:
            ang = round(ang / 15.0) * 15.0
        ang = ((ang - smp[3]) + 180.0) % 360.0 - 180.0
        setattr(g, k + "rot", ang)
    elif handle.startswith("pt"):
        j = int(handle[2:])
        pts = window_points(getattr(g, k + "points"))
        if 0 <= j < len(pts):
            pts[j] = tuple(round(c, 6) for c in anim.untrack_point(smp, (bx, by), asp, u, v)) if tr else                 (round(u, 6), round(v, 6))
            setattr(g, k + "points", json.dumps([list(q) for q in pts]))


def drag_chart(st, corner: int, u: float, v: float) -> None:
    c = list(st.chart_corners)
    c[2 * corner], c[2 * corner + 1] = min(1.0, max(0.0, u)), min(1.0, max(0.0, v))
    st.chart_corners = c


def poly_drawing(st, item) -> bool:
    if item is None or not st.window_draw or st.chart_mode:
        return False
    i = int(st.window_active)
    g = item.grade
    return bool(getattr(g, "win%d_enabled" % i)) and getattr(g, "win%d_shape" % i) == "POLYGON"


def finish_drawing(st) -> None:
    st.window_draw = False
    runtime.request_redraw(["VIEWER"])
