"""Curve editor: Custom (master / R / G / B) and Hue vs Hue / Sat / Lum, Lum vs Sat, Sat vs Sat."""
from __future__ import annotations

import colorsys

import numpy as np

from .. import runtime
from ..core import curves as crv
from ..core import grade_schema as gs
from . import controls, draw2d as d2, theme, widgets

CURVE_COLORS = {"master": (0.92, 0.92, 0.92, 1), "red": (0.95, 0.35, 0.35, 1), "green": (0.35, 0.9, 0.45, 1),
                "blue": (0.4, 0.6, 1.0, 1)}
Y_RANGE = {"hue_hue": ("-180°", "+180°"), "hue_sat": ("0%", "200%"), "hue_lum": ("-", "+"),
           "lum_sat": ("0%", "200%"), "sat_sat": ("0%", "200%")}


def graph_rect(W, H, s):
    pad = 14 * s
    bottom = 30 * s
    return pad + 18 * s, bottom, W - 2 * pad - 18 * s, H - bottom - pad


def curve_points(cpg):
    return [[p.x, p.y] for p in cpg.points]


def eval_curve(key, cpg, xs):
    _k, _l, periodic, neutral, _d = gs.CURVE_INFO[key]
    return crv.evaluate(curve_points(cpg), xs, bool(cpg.smooth), periodic, neutral)


def draw(area, region, context, st, item, s):
    W, H = region.width, region.height
    d2.rect(0, 0, W, H, theme.PANEL)
    widgets.begin(area)
    if item is None:
        d2.text(W / 2, H / 2, "No media", 12 * s, theme.TEXT2, align="CENTER")
        return
    key = st.curve_channel
    _k, label, periodic, neutral, _d = gs.CURVE_INFO[key]
    cpg = getattr(item.grade, "curve_" + key)
    gx, gy, gw, gh = graph_rect(W, H, s)
    d2.rect(gx, gy, gw, gh, theme.FIELD)
    # histogram of the graded luma behind custom curves
    data = (runtime.scope_cache.get("data") or {})
    lh = data.get("luma_hist") if isinstance(data, dict) else None
    if lh is not None and not periodic:
        n = len(lh)
        xs = [gx + gw * i / (n - 1) for i in range(n)]
        ys = [gy + gh * 0.9 * float(v) for v in lh]
        d2.strip_fill(xs, gy, ys, (1, 1, 1, 0.06))
    # grid
    segs = []
    for i in range(1, 4):
        segs.append(((gx + gw * i / 4, gy), (gx + gw * i / 4, gy + gh)))
        segs.append(((gx, gy + gh * i / 4), (gx + gw, gy + gh * i / 4)))
    d2.segments(segs, (1, 1, 1, 0.06), 1.0)
    if periodic or neutral is not None:
        d2.segments([((gx, gy + gh / 2), (gx + gw, gy + gh / 2))], (1, 1, 1, 0.22), 1.0)
    else:
        d2.segments([((gx, gy), (gx + gw, gy + gh))], (1, 1, 1, 0.12), 1.0)
    # x axis gradient
    if periodic:
        cols = [tuple(colorsys.hsv_to_rgb(_hue_turn_to_hsv(i / 12.0), 0.8, 0.9)) + (1.0,) for i in range(13)]
        d2.gradient_rect(gx, gy - 10 * s, gw, 6 * s, cols)
        lo, hi = Y_RANGE.get(key, ("", ""))
        d2.text(gx - 4 * s, gy + 2 * s, lo, 8.5 * s, theme.TEXT2, align="RIGHT")
        d2.text(gx - 4 * s, gy + gh - 10 * s, hi, 8.5 * s, theme.TEXT2, align="RIGHT")
    else:
        if key in ("lum_sat",):
            d2.gradient_rect(gx, gy - 10 * s, gw, 6 * s, [(0, 0, 0, 1), (1, 1, 1, 1)])
        elif key == "sat_sat":
            d2.gradient_rect(gx, gy - 10 * s, gw, 6 * s, [(0.5, 0.5, 0.5, 1), (0.95, 0.2, 0.2, 1)])
        else:
            c = CURVE_COLORS.get(key, (1, 1, 1, 1))
            d2.gradient_rect(gx, gy - 10 * s, gw, 6 * s, [(0, 0, 0, 1), c])
        if neutral is not None:
            lo, hi = Y_RANGE.get(key, ("", ""))
            d2.text(gx - 4 * s, gy + 2 * s, lo, 8.5 * s, theme.TEXT2, align="RIGHT")
            d2.text(gx - 4 * s, gy + gh - 10 * s, hi, 8.5 * s, theme.TEXT2, align="RIGHT")
    # other RGB curves faintly
    if key in ("master", "red", "green", "blue"):
        for other in ("red", "green", "blue", "master"):
            if other == key:
                continue
            ocp = getattr(item.grade, "curve_" + other)
            pts = curve_points(ocp)
            if gs.curve_is_identity(other, {"points": pts}):
                continue
            xs = np.linspace(0, 1, 96, dtype=np.float32)
            ys = eval_curve(other, ocp, xs)
            c = CURVE_COLORS[other]
            d2.lines([(gx + gw * float(a), gy + gh * float(np.clip(b, 0, 1))) for a, b in zip(xs, ys)],
                     (c[0], c[1], c[2], 0.3), 1.0)
    # the curve
    xs = np.linspace(0, 1, 256, dtype=np.float32)
    ys = eval_curve(key, cpg, xs)
    col = CURVE_COLORS.get(key, theme.accent())
    d2.scissor(gx, gy, gw, gh)
    d2.lines([(gx + gw * float(a), gy + gh * float(np.clip(b, -0.05, 1.05))) for a, b in zip(xs, ys)], col, 2.0 * s)
    d2.scissor_off()
    widgets.add(area, gx, gy, gw, gh, "curve", "curve", tip="%s curve\nClick: add point  Drag: move  "
                "Right-click / double-click: delete point" % label, curve=key, rect=(gx, gy, gw, gh))
    drag = runtime.drag
    for i, p in enumerate(cpg.points):
        px, py = gx + gw * p.x, gy + gh * p.y
        active = drag is not None and drag.get("kind") == "curve_point" and drag.get("index") == i
        hov = widgets.is_hover(area, "cp:%d" % i)
        d2.circle(px, py, (6 if active or hov else 5) * s, (0, 0, 0, 0.7))
        d2.circle(px, py, (4.5 if active or hov else 3.5) * s, theme.WHITE if active or hov else col)
        widgets.add(area, px - 7 * s, py - 7 * s, 14 * s, 14 * s, "cp:%d" % i, "curve_point", curve=key, index=i,
                    rect=(gx, gy, gw, gh), tip="In %.3f  Out %.3f" % (p.x, p.y))
        if active:
            d2.text(px + 9 * s, py + 6 * s, "%.3f → %.3f" % (p.x, p.y), 10 * s, theme.TEXT)
    # footer
    d2.text(gx, 8 * s, label, 10.5 * s, theme.TEXT)
    ident = gs.curve_is_identity(key, {"points": curve_points(cpg)})
    bx = gx + gw
    controls.button(area, bx - 60 * s, 4 * s, 60 * s, 18 * s, "creset", "Reset", "colorgd.curve_reset", s,
                    props={"curve": key}, enabled=not ident, invoke=False, tip="Reset the %s curve" % label)
    controls.button(area, bx - 128 * s, 4 * s, 64 * s, 18 * s, "csmooth", "Smooth" if cpg.smooth else "Linear", "",
                    s, active=cpg.smooth, tip="Toggle spline / linear interpolation", curve_smooth=key)
    controls.tooltip(W, H, s)


def _hue_turn_to_hsv(t: float) -> float:
    """x axis of hue curves is the YCbCr hue angle; convert to HSV hue for drawing the gradient."""
    import math
    from ..core import color_math as cm
    r, g, b = cm.rgb_delta_from_chroma(math.cos(2 * math.pi * t), math.sin(2 * math.pi * t))
    m = max(abs(r), abs(g), abs(b))
    r, g, b = (0.5 + 0.5 * r / m, 0.5 + 0.5 * g / m, 0.5 + 0.5 * b / m)
    return colorsys.rgb_to_hsv(r, g, b)[0]


# ---------------------------------------------------------------------------
# interaction helpers (called by the studio event loop)
# ---------------------------------------------------------------------------
def add_point(item, key, rect, mx, my) -> int:
    gx, gy, gw, gh = rect
    x = min(1.0, max(0.0, (mx - gx) / gw))
    cpg = getattr(item.grade, "curve_" + key)
    _k, _l, periodic, neutral, _d = gs.CURVE_INFO[key]
    y_on = float(eval_curve(key, cpg, np.array([x], np.float32))[0])
    y_click = min(1.0, max(0.0, (my - gy) / gh))
    y = y_on if abs(y_click - y_on) * gh < 12 else y_click
    pts = curve_points(cpg)
    for i, p in enumerate(pts):
        if abs(p[0] - x) < 1e-3:
            return i
    idx = crv.insert_point(pts, x, y)
    from ..props import set_curve
    set_curve(cpg, {"points": pts, "smooth": cpg.smooth})
    return idx


def move_point(item, key, index, rect, mx, my) -> int:
    gx, gy, gw, gh = rect
    cpg = getattr(item.grade, "curve_" + key)
    if not 0 <= index < len(cpg.points):
        return index
    _k, _l, periodic, neutral, _d = gs.CURVE_INFO[key]
    x = min(1.0, max(0.0, (mx - gx) / gw))
    y = min(1.0, max(0.0, (my - gy) / gh))
    pts = curve_points(cpg)
    n = len(pts)
    if not periodic:
        lo = pts[index - 1][0] + 1e-3 if index > 0 else 0.0
        hi = pts[index + 1][0] - 1e-3 if index < n - 1 else 1.0
        x = min(hi, max(lo, x))
    p = cpg.points[index]
    p.x, p.y = x, y
    if periodic:
        order = sorted(range(n), key=lambda i: cpg.points[i].x)
        if order != list(range(n)):
            pts = curve_points(cpg)
            new = sorted(range(n), key=lambda i: pts[i][0])
            from ..props import set_curve
            set_curve(cpg, {"points": [pts[i] for i in new], "smooth": cpg.smooth})
            return new.index(index)
    return index
