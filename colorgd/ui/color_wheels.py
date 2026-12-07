"""Colour wheel page (Primaries / Log / HDR wheels, Color Mixer) - Resolve-style layout."""
from __future__ import annotations

import math

import gpu

from .. import runtime
from ..core import color_math as cm
from ..core import grade_schema as gs
from . import controls, draw2d as d2, theme, widgets

# wheel id -> (label, keys r,g,b,m, neutral, chroma at the rim, master soft range)
PRIMARY_WHEELS = (
    ("lift", "Lift", 0.0, 0.25, 1.0),
    ("gamma", "Gamma", 0.0, 0.25, 1.0),
    ("gain", "Gain", 1.0, 0.25, 2.0),
    ("offset", "Offset", 25.0, 12.5, 50.0),
)
LOG_WHEELS = (
    ("log_sh", "Shadow", 0.0, 0.12, 0.5),
    ("log_mid", "Midtone", 0.0, 0.12, 0.5),
    ("log_hi", "Highlight", 0.0, 0.12, 0.5),
    ("log_off", "Offset", 0.0, 0.12, 0.5),
)
CH_COLORS = (theme.TEXT, theme.RED, theme.GREEN, theme.BLUE)


def wheel_keys(wid: str):
    if wid.startswith("log_"):
        return tuple("%s_%s" % (wid, c) for c in "rgbm")
    return tuple("%s_%s" % (wid, c) for c in "rgbm")


def wheel_chroma(grade, wid, neutral):
    r, g, b = (float(getattr(grade, "%s_%s" % (wid, c))) - neutral for c in "rgb")
    return cm.chroma_from_rgb(r, g, b)


def set_wheel_chroma(grade, wid, neutral, cb, cr):
    """Set the balance (chroma) of a wheel, keeping the luma part of the RGB offsets."""
    r, g, b = (float(getattr(grade, "%s_%s" % (wid, c))) - neutral for c in "rgb")
    y = cm.KR * r + cm.KG * g + cm.KB * b
    dr, dg, db = cm.rgb_delta_from_chroma(cb, cr)
    for c, v in zip("rgb", (y + dr, y + dg, y + db)):
        key = "%s_%s" % (wid, c)
        setattr(grade, key, gs.clamp_value(gs.param(key), neutral + v))


def _wheel_shader_draw(cx, cy, r, W, H, ring_inner=0.84, brightness=0.95):
    eng = runtime.engine()
    if not eng.gpu.ensure():
        d2.circle(cx, cy, r, theme.FIELD)
        d2.circle(cx, cy, r, theme.BORDER, fill=False)
        return
    sh = eng.gpu.shaders["wheel"]
    sh.bind()
    x0, y0, x1, y1 = cx - r, cy - r, cx + r, cy + r
    for name, val in (("rect", (x0 / W * 2 - 1, y0 / H * 2 - 1, x1 / W * 2 - 1, y1 / H * 2 - 1)),
                      ("uvr", (0.0, 0.0, 1.0, 1.0)), ("wp", (2 * r, ring_inner, brightness, 0.0)),
                      ("wc", (0.105, 0.115, 0.13, 1.0))):
        try:
            sh.uniform_float(name, val)
        except ValueError:
            pass
    gpu.state.blend_set("ALPHA")
    eng.gpu._batch("wheel").draw(sh)


def draw_wheel(area, W, H, x, y, size, s, grade, wid, label, neutral, rim, master_range, hdr=False):
    """One wheel block: title, wheel, master strip, YRGB values. Returns block height."""
    cx = x + size / 2
    title_y = y + size + 52 * s
    d2.text(cx, title_y, label, 11 * s, theme.TEXT, align="CENTER")
    rx = x + size - 12 * s
    keys = (("hdr_%s_x" % wid, "hdr_%s_y" % wid, "hdr_%s_exp" % wid) if hdr else wheel_keys(wid))
    changed = any(not gs.is_default_value(k, getattr(grade, k)) for k in keys)
    if changed:
        controls.button(area, rx - 6 * s, title_y - 3 * s, 16 * s, 15 * s, "rw:" + wid, "↺", "colorgd.reset_wheel", s,
                        props={"wheel": ("hdr_" + wid) if hdr else wid}, tip="Reset %s" % label, invoke=False)
    r = size / 2
    cy = y + 40 * s + r
    _wheel_shader_draw(cx, cy, r, W, H)
    # cross hair
    d2.segments([((cx - r * 0.8, cy), (cx + r * 0.8, cy)), ((cx, cy - r * 0.8), (cx, cy + r * 0.8))],
                (1, 1, 1, 0.10), 1.0)
    if hdr:
        cb, cr = float(getattr(grade, "hdr_%s_x" % wid)), float(getattr(grade, "hdr_%s_y" % wid))
        px, py = cb, cr
    else:
        cb, cr = wheel_chroma(grade, wid, neutral)
        px, py = cb / rim, cr / rim
    ln = math.hypot(px, py)
    if ln > 1.0:
        px, py = px / ln, py / ln
    pr = r * 0.84
    hx, hy = cx + px * pr, cy + py * pr
    if ln > 1e-4:
        d2.segments([((cx, cy), (hx, hy))], (1, 1, 1, 0.45), 1.2 * s)
    d2.circle(hx, hy, 6 * s, (0, 0, 0, 0.55))
    d2.circle(hx, hy, 4.5 * s, theme.WHITE)
    widgets.add(area, cx - r, cy - r, 2 * r, 2 * r, "w:" + wid, "wheel",
                tip="%s balance\nDrag: move the balance (Shift = fine)  Double-click: reset" % label,
                wheel=wid, neutral=neutral, rim=rim, hdr=hdr, radius=pr)
    # master strip
    my = y + 26 * s
    mkey = ("hdr_%s_exp" % wid) if hdr else "%s_m" % wid
    mv = float(getattr(grade, mkey))
    mneutral = 0.0 if hdr else neutral
    d2.round_rect(x + 6 * s, my, size - 12 * s, 9 * s, 4 * s, theme.FIELD)
    t = max(-1.0, min(1.0, (mv - mneutral) / (master_range if not hdr else 4.0)))
    mid = x + size / 2
    fill_w = t * (size / 2 - 8 * s)
    d2.rect(min(mid, mid + fill_w), my + 2 * s, abs(fill_w), 5 * s, theme.accent())
    d2.rect(mid - 0.5, my, 1, 9 * s, theme.TEXT2)
    widgets.add(area, x + 6 * s, my - 4 * s, size - 12 * s, 17 * s, "m:" + mkey, "master",
                tip="%s master\nDrag left / right (Shift = fine)  Double-click: reset" % label, key=mkey)
    # values
    vy = y
    if hdr:
        fw = (size - 8 * s) / 3
        for i, (k, lab) in enumerate((("hdr_%s_exp" % wid, "Exp"), ("hdr_%s_x" % wid, "X"), ("hdr_%s_y" % wid, "Y"))):
            controls.field(area, x + i * (fw + 4 * s), vy, fw - 2 * s, 18 * s, k, grade, label="", s=s)
            d2.text(x + i * (fw + 4 * s) + fw / 2, vy - 11 * s, lab, 9 * s, theme.TEXT2, align="CENTER")
    else:
        fw = (size - 6 * s) / 4
        for i, c in enumerate("mrgb"):
            k = "%s_%s" % (wid, c)
            controls.field(area, x + i * (fw + 2 * s), vy, fw - 1 * s, 18 * s, k, grade, label="", s=s,
                           color=CH_COLORS[i])
        for i, lab in enumerate("YRGB"):
            d2.text(x + i * (fw + 2 * s) + fw / 2, vy - 11 * s, lab, 9 * s, CH_COLORS[i] if i else theme.TEXT2,
                    align="CENTER")


def _field_row(area, x, y, w, s, grade, keys, h=18):
    n = len(keys)
    gap = 6 * s
    fw = (w - gap * (n - 1)) / n
    for i, k in enumerate(keys):
        if k:
            controls.field(area, x + i * (fw + gap), y, fw, h * s, k, grade, s=s)


def draw(area, region, context, st, item, s):
    W, H = region.width, region.height
    d2.rect(0, 0, W, H, theme.PANEL)
    widgets.begin(area)
    if item is None:
        d2.text(W / 2, H / 2, "Import media to start grading", 12 * s, theme.TEXT2, align="CENTER")
        return
    g = item.grade
    page = st.grading_page
    pad = 12 * s
    if page in ("PRIMARIES", "LOG"):
        wheels = PRIMARY_WHEELS if page == "PRIMARIES" else LOG_WHEELS
        top_keys = ("temperature", "tint", "contrast", "pivot", "midtone_detail") if page == "PRIMARIES" else \
            ("temperature", "tint", "contrast", "pivot", "log_low_range", "log_high_range")
        bottom_keys = ("color_boost", "shadows", "highlights", "saturation", "hue", "lum_mix") if page == "PRIMARIES" \
            else ("exposure", "black_level", "white_level", "saturation", "hue", "lum_mix")
        top_h = 36 * s
        bottom_h = 36 * s
        avail_h = H - top_h - bottom_h - 2 * pad
        n = len(wheels)
        size = min((W - 2 * pad - (n - 1) * 14 * s) / n, avail_h - 70 * s)
        size = max(60 * s, size)
        total_w = n * size + (n - 1) * 14 * s
        x0 = (W - total_w) / 2
        _field_row(area, pad, H - top_h + 4 * s, W - 2 * pad, s, g, top_keys)
        block_h = size + 70 * s
        y0 = bottom_h + pad + max(0, (avail_h - block_h) / 2) + 14 * s
        for i, (wid, label, neutral, rim, mrange) in enumerate(wheels):
            draw_wheel(area, W, H, x0 + i * (size + 14 * s), y0, size, s, g, wid, label, neutral, rim, mrange)
        _field_row(area, pad, 8 * s, W - 2 * pad, s, g, bottom_keys)
    elif page == "HDR":
        zones = gs.HDR_ZONES
        n = len(zones)
        avail_h = H - 2 * pad - 44 * s
        size = min((W - 2 * pad - (n - 1) * 10 * s) / n, avail_h - 70 * s)
        size = max(50 * s, size)
        total_w = n * size + (n - 1) * 10 * s
        x0 = (W - total_w) / 2
        y0 = 40 * s + max(0, (avail_h - size - 70 * s) / 2)
        for i, (z, zl, ev) in enumerate(zones):
            draw_wheel(area, W, H, x0 + i * (size + 10 * s), y0, size, s, g, z, "%s (%+g EV)" % (zl, ev), 0.0, 1.0,
                       4.0, hdr=True)
        _field_row(area, pad, 8 * s, min(W - 2 * pad, 520 * s), s, g, ("exposure", "hdr_falloff", "temperature", "tint"))
    else:  # MIXER
        cols = gs.MIXER_COLORS
        n = len(cols)
        gap = 8 * s
        cw = (W - 2 * pad - (n - 1) * gap) / n
        top = H - pad - 20 * s
        for i, (m, ml, deg) in enumerate(cols):
            x = pad + i * (cw + gap)
            import colorsys
            rgb = colorsys.hsv_to_rgb(deg / 360.0, 0.85, 0.95)
            d2.round_rect(x, top, cw, 16 * s, 3 * s, (rgb[0], rgb[1], rgb[2], 1.0))
            d2.text(x + cw / 2, top + 8 * s, ml, 10 * s, (0.05, 0.05, 0.05, 1), align="CENTER", valign="CENTER")
            rows = (("mix_%s_hue" % m, "Hue"), ("mix_%s_sat" % m, "Sat"), ("mix_%s_lum" % m, "Lum"))
            rh = (top - 20 * s - pad) / 3
            for j, (k, lab) in enumerate(rows):
                fy = top - 8 * s - (j + 1) * rh
                _vertical_slider(area, x + cw * 0.25, fy + 4 * s, cw * 0.5, rh - 26 * s, k, g, s, rgb)
                d2.text(x + cw / 2, fy + rh - 18 * s, lab, 9 * s, theme.TEXT2, align="CENTER")
    controls.tooltip(W, H, s)


def _vertical_slider(area, x, y, w, h, key, grade, s, rgb):
    v = float(getattr(grade, key))
    p = gs.param(key)
    d2.round_rect(x, y + 14 * s, w, max(4, h - 14 * s), 3 * s, theme.FIELD)
    t = (v - p.min) / (p.max - p.min)
    mid = y + 14 * s + (h - 14 * s) * 0.5
    pos = y + 14 * s + (h - 14 * s) * t
    d2.rect(x + 2 * s, min(mid, pos), w - 4 * s, abs(pos - mid), (rgb[0], rgb[1], rgb[2], 0.8))
    d2.rect(x, mid - 0.5, w, 1, theme.TEXT2)
    changed = abs(v) > 1e-6
    d2.text(x + w / 2, y, "%.0f" % v, 9.5 * s, theme.accent() if changed else theme.TEXT, align="CENTER")
    widgets.add(area, x, y, w, h, "f:" + key, "vslider", tip="%s\nDrag up / down  Double-click: reset" % p.description,
                key=key, h=h)
