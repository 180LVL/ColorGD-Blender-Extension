"""Immediate-mode 2D drawing helpers (gpu + blf) used by the custom studio areas."""
from __future__ import annotations

import math
from typing import Iterable, Sequence, Tuple

import blf
import gpu
from gpu_extras.batch import batch_for_shader

from . import theme

FONT = 0
_sh = {}


def _shader(name: str):
    # Text drawing and offscreen passes may leave blending off; every primitive
    # here is meant to be alpha-blended, so (re)assert it per draw.
    gpu.state.blend_set("ALPHA")
    s = _sh.get(name)
    if s is None:
        s = gpu.shader.from_builtin(name)
        _sh[name] = s
    return s


def reset_cache():
    _sh.clear()


def begin():
    gpu.state.blend_set("ALPHA")


def end():
    gpu.state.blend_set("NONE")


def rect(x, y, w, h, color):
    if w <= 0 or h <= 0:
        return
    sh = _shader("UNIFORM_COLOR")
    b = batch_for_shader(sh, "TRIS", {"pos": [(x, y), (x + w, y), (x + w, y + h), (x, y), (x + w, y + h), (x, y + h)]})
    sh.bind()
    sh.uniform_float("color", color)
    b.draw(sh)


def _rounded_pts(x, y, w, h, r, seg=4):
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    pts = []
    for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        for i in range(seg + 1):
            a = math.radians(a0 + 90.0 * i / seg)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def round_rect(x, y, w, h, r, color):
    if w <= 0 or h <= 0:
        return
    if r <= 0.5:
        rect(x, y, w, h, color)
        return
    pts = _rounded_pts(x, y, w, h, r)
    cx, cy = x + w / 2.0, y + h / 2.0
    tris = []
    for i in range(len(pts)):
        tris += [(cx, cy), pts[i], pts[(i + 1) % len(pts)]]
    sh = _shader("UNIFORM_COLOR")
    b = batch_for_shader(sh, "TRIS", {"pos": tris})
    sh.bind()
    sh.uniform_float("color", color)
    b.draw(sh)


def round_rect_outline(x, y, w, h, r, color, width=1.0):
    pts = _rounded_pts(x, y, w, h, r) if r > 0.5 else [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    lines(pts + [pts[0]], color, width)


def lines(points: Sequence[Tuple[float, float]], color, width=1.0, loop=False):
    if len(points) < 2:
        return
    pts = list(points) + ([points[0]] if loop else [])
    sh = _shader("POLYLINE_UNIFORM_COLOR")
    b = batch_for_shader(sh, "LINE_STRIP", {"pos": pts})
    sh.bind()
    vp = gpu.state.viewport_get()
    sh.uniform_float("viewportSize", (vp[2], vp[3]))
    sh.uniform_float("lineWidth", width)
    sh.uniform_float("color", color)
    b.draw(sh)


def segments(pairs: Iterable[Tuple[Tuple[float, float], Tuple[float, float]]], color, width=1.0):
    pts = []
    for a, b2 in pairs:
        pts += [a, b2]
    if not pts:
        return
    sh = _shader("POLYLINE_UNIFORM_COLOR")
    b = batch_for_shader(sh, "LINES", {"pos": pts})
    sh.bind()
    vp = gpu.state.viewport_get()
    sh.uniform_float("viewportSize", (vp[2], vp[3]))
    sh.uniform_float("lineWidth", width)
    sh.uniform_float("color", color)
    b.draw(sh)


def smooth_lines(points, colors, width=1.0):
    if len(points) < 2:
        return
    sh = _shader("POLYLINE_SMOOTH_COLOR")
    b = batch_for_shader(sh, "LINE_STRIP", {"pos": list(points), "color": list(colors)})
    sh.bind()
    vp = gpu.state.viewport_get()
    sh.uniform_float("viewportSize", (vp[2], vp[3]))
    sh.uniform_float("lineWidth", width)
    b.draw(sh)


def circle(cx, cy, r, color, seg=48, fill=True, width=1.0):
    pts = [(cx + r * math.cos(2 * math.pi * i / seg), cy + r * math.sin(2 * math.pi * i / seg)) for i in range(seg)]
    if fill:
        tris = []
        for i in range(seg):
            tris += [(cx, cy), pts[i], pts[(i + 1) % seg]]
        sh = _shader("UNIFORM_COLOR")
        b = batch_for_shader(sh, "TRIS", {"pos": tris})
        sh.bind()
        sh.uniform_float("color", color)
        b.draw(sh)
    else:
        lines(pts, color, width, loop=True)


def poly_fill(points, color):
    """Fill a polygon that is monotone with respect to its first point (fan)."""
    if len(points) < 3:
        return
    tris = []
    for i in range(1, len(points) - 1):
        tris += [points[0], points[i], points[i + 1]]
    sh = _shader("UNIFORM_COLOR")
    b = batch_for_shader(sh, "TRIS", {"pos": tris})
    sh.bind()
    sh.uniform_float("color", color)
    b.draw(sh)


def strip_fill(xs, y0, ys, color):
    """Fill the area between y0 and the polyline (xs, ys)."""
    if len(xs) < 2:
        return
    tris = []
    for i in range(len(xs) - 1):
        a, b2 = xs[i], xs[i + 1]
        tris += [(a, y0), (b2, y0), (b2, ys[i + 1]), (a, y0), (b2, ys[i + 1]), (a, ys[i])]
    sh = _shader("UNIFORM_COLOR")
    b = batch_for_shader(sh, "TRIS", {"pos": tris})
    sh.bind()
    sh.uniform_float("color", color)
    b.draw(sh)


def gradient_rect(x, y, w, h, colors_lr):
    """Horizontal gradient through the given colours."""
    n = len(colors_lr)
    if n < 2:
        return
    pos, col = [], []
    for i in range(n - 1):
        x0 = x + w * i / (n - 1)
        x1 = x + w * (i + 1) / (n - 1)
        c0, c1 = colors_lr[i], colors_lr[i + 1]
        pos += [(x0, y), (x1, y), (x1, y + h), (x0, y), (x1, y + h), (x0, y + h)]
        col += [c0, c1, c1, c0, c1, c0]
    sh = _shader("SMOOTH_COLOR")
    b = batch_for_shader(sh, "TRIS", {"pos": pos, "color": col})
    sh.bind()
    b.draw(sh)


def texture(tex, x, y, w, h, uv=(0.0, 0.0, 1.0, 1.0)):
    if tex is None:
        return
    sh = _shader("IMAGE")
    u0, v0, u1, v1 = uv
    b = batch_for_shader(sh, "TRI_FAN", {"pos": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                                         "texCoord": [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]})
    sh.bind()
    sh.uniform_sampler("image", tex)
    b.draw(sh)


def text(x, y, s, size=11.0, color=theme.TEXT, align="LEFT", valign="BOTTOM", clip_w=0.0):
    if not s:
        return 0.0
    blf.size(FONT, size)
    w, h = blf.dimensions(FONT, s)
    if clip_w and w > clip_w:
        while s and blf.dimensions(FONT, s + "…")[0] > clip_w:
            s = s[:-1]
        s += "…"
        w = blf.dimensions(FONT, s)[0]
    if align == "CENTER":
        x -= w / 2.0
    elif align == "RIGHT":
        x -= w
    if valign == "CENTER":
        y -= blf.dimensions(FONT, "Ag")[1] / 2.0 - 1
    elif valign == "TOP":
        y -= blf.dimensions(FONT, "Ag")[1]
    blf.position(FONT, x, y, 0)
    blf.color(FONT, *color)
    blf.draw(FONT, s)
    return w


def text_width(s, size=11.0):
    blf.size(FONT, size)
    return blf.dimensions(FONT, s)[0]


def scissor(x, y, w, h):
    gpu.state.scissor_test_set(True)
    gpu.state.scissor_set(int(x), int(y), max(0, int(w)), max(0, int(h)))


def scissor_off():
    gpu.state.scissor_test_set(False)
