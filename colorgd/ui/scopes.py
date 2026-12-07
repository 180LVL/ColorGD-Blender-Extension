"""Scope display: waveform, RGB parade, vectorscope, histogram (data from core.scopes)."""
from __future__ import annotations

import math

import numpy as np

from .. import runtime
from ..core import color_math as cm
from ..gpu.texture_manager import np_to_texture
from . import controls, draw2d as d2, theme, widgets


def _tex():
    sc = runtime.scope_cache
    data = sc.get("data")
    if not isinstance(data, dict):
        return None, None
    if "image" in data and sc.get("tex") is None:
        sc["tex"] = np_to_texture(np.ascontiguousarray(data["image"]))
    return sc.get("tex"), data


def draw(area, region, context, st, item, s):
    W, H = region.width, region.height
    d2.rect(0, 0, W, H, theme.PANEL)
    widgets.begin(area)
    if item is None:
        d2.text(W / 2, H / 2, "Scopes appear when media is loaded", 11 * s, theme.TEXT2, align="CENTER")
        return
    tex, data = _tex()
    pad = 10 * s
    left = 30 * s
    mode = st.scope_mode
    if data is None:
        d2.text(W / 2, H / 2, "Measuring…", 11 * s, theme.TEXT2, align="CENTER")
        return
    if mode == "VECTORSCOPE":
        size = min(W - 2 * pad, H - 2 * pad)
        x, y = (W - size) / 2, (H - size) / 2
        _vector_graticule(x, y, size, s, under=True)
        if tex is not None:
            d2.texture(tex, x, y, size, size)
        _vector_graticule(x, y, size, s, under=False)
    elif mode == "HISTOGRAM":
        hist = data.get("hist")
        x, y, w, h = left, pad + 4 * s, W - left - pad, H - 2 * pad - 4 * s
        d2.rect(x, y, w, h, theme.FIELD)
        if hist is not None:
            n = hist.shape[1]
            xs = [x + w * i / (n - 1) for i in range(n)]
            for ch, col in ((0, (1, 0.3, 0.3, 0.35)), (1, (0.3, 1, 0.4, 0.35)), (2, (0.35, 0.55, 1, 0.35))):
                d2.strip_fill(xs, y, [y + h * float(v) for v in hist[ch]], col)
            d2.lines(list(zip(xs, [y + h * float(v) for v in hist[3]])), (1, 1, 1, 0.8), 1.2)
        for t in (0.25, 0.5, 0.75):
            d2.segments([((x + w * t, y), (x + w * t, y + h))], (1, 1, 1, 0.08), 1.0)
    else:
        x, y, w, h = left, pad, W - left - pad, H - 2 * pad
        d2.rect(x, y, w, h, theme.FIELD)
        if tex is not None:
            d2.texture(tex, x, y, w, h)
        segs = []
        for i in range(0, 11):
            yy = y + h * i / 10.0
            segs.append(((x, yy), (x + w, yy)))
            if i % 2 == 0:
                d2.text(x - 4 * s, yy - 4 * s, "%d" % (i * 102.3), 8 * s, theme.TEXT2, align="RIGHT")
        d2.segments(segs, (1, 1, 1, 0.07), 1.0)  # graticule
        if mode == "PARADE":
            d2.segments([((x + w / 3, y), (x + w / 3, y + h)), ((x + 2 * w / 3, y), (x + 2 * w / 3, y + h))],
                        (1, 1, 1, 0.2), 1.0)
    d2.text(W - pad, H - 14 * s, {"WAVEFORM": "Waveform (Luma)", "PARADE": "RGB Parade", "VECTORSCOPE": "Vectorscope",
                                  "HISTOGRAM": "Histogram"}[mode], 9.5 * s, theme.TEXT2, align="RIGHT")
    controls.tooltip(W, H, s)


def _vector_graticule(x, y, size, s, under):
    cx, cy, r = x + size / 2, y + size / 2, size / 2
    if under:
        d2.circle(cx, cy, r, theme.FIELD)
        return
    d2.circle(cx, cy, r, (1, 1, 1, 0.18), fill=False)
    d2.circle(cx, cy, r * 0.5, (1, 1, 1, 0.08), fill=False)
    d2.segments([((cx - r, cy), (cx + r, cy)), ((cx, cy - r), (cx, cy + r))], (1, 1, 1, 0.08), 1.0)
    # 75% colour targets
    for name, rgb in (("R", (0.75, 0, 0)), ("Mg", (0.75, 0, 0.75)), ("B", (0, 0, 0.75)), ("Cy", (0, 0.75, 0.75)),
                      ("G", (0, 0.75, 0)), ("Yl", (0.75, 0.75, 0))):
        cb, cr = cm.chroma_from_rgb(*rgb)
        px, py = cx + cb * 2 * r, cy + cr * 2 * r
        d2.round_rect_outline(px - 5 * s, py - 5 * s, 10 * s, 10 * s, 1, (1, 1, 1, 0.35))
        d2.text(px + 7 * s, py + 4 * s, name, 8 * s, theme.TEXT2)
    # skin tone line (the hue the Skin qualifier presets select)
    ang = math.radians(cm.SKIN_HUE_DEG)
    d2.segments([((cx, cy), (cx + math.cos(ang) * r, cy + math.sin(ang) * r))], (1, 0.8, 0.6, 0.45), 1.2)
    d2.text(cx + math.cos(ang) * r * 0.82 - 4 * s, cy + math.sin(ang) * r * 0.82 + 4 * s, "Skin", 8 * s, (1, 0.8, 0.6, 0.7),
            align="RIGHT")
