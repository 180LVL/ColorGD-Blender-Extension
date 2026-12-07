"""Reusable custom-drawn controls. Each control draws itself and registers a hit rectangle."""
from __future__ import annotations

from typing import Optional

from ..core import grade_schema as gs
from . import draw2d as d2
from . import theme, widgets


def fmt_value(key: str, v: float) -> str:
    p = gs.param(key)
    prec = 2 if p.precision >= 2 else p.precision
    if p.max is not None and p.max - (p.min or 0) >= 50:
        prec = min(prec, 2)
    return ("%." + str(max(0, prec)) + "f") % v


def field(area, x, y, w, h, key: str, grade, label: Optional[str] = None, s: float = 1.0, label_pos="TOP",
          color=None):
    """Draggable numeric field bound to a grade parameter."""
    p = gs.param(key)
    v = float(getattr(grade, key))
    changed = not gs.is_default_value(key, v)
    hov = widgets.is_hover(area, "f:" + key)
    lab = p.label if label is None else label
    if label_pos == "TOP" and lab:
        d2.text(x + w / 2, y + h + 3 * s, lab, 10 * s, theme.TEXT2, align="CENTER")
    bg = theme.HOVER if hov else theme.FIELD
    d2.round_rect(x, y, w, h, 3 * s, bg)
    if color is not None:
        d2.rect(x + 2 * s, y + 1 * s, w - 4 * s, 2 * s, color)
    tc = theme.accent() if changed else theme.TEXT
    if label_pos == "LEFT" and lab:
        d2.text(x + 5 * s, y + h / 2, lab, 10 * s, theme.TEXT2, valign="CENTER", clip_w=w * 0.55)
        d2.text(x + w - 5 * s, y + h / 2, fmt_value(key, v), 10.5 * s, tc, align="RIGHT", valign="CENTER")
    else:
        d2.text(x + w / 2, y + h / 2, fmt_value(key, v), 10.5 * s, tc, align="CENTER", valign="CENTER")
    widgets.add(area, x, y, w, h, "f:" + key, "field", tip="%s\n%s\nDrag: adjust (Shift = fine)  Double-click: type  "
                "Ctrl+click: reset" % (p.label, p.description), key=key)


def button(area, x, y, w, h, wid: str, text: str, op: str = "", s: float = 1.0, props=None, active=False,
           enabled=True, tip="", icon_text="", invoke=True, **data):
    hov = widgets.is_hover(area, wid) and enabled
    if active:
        bg = theme.alpha(theme.accent(), 0.9 if enabled else 0.35)
    else:
        bg = theme.HOVER if hov else theme.PANEL2
    d2.round_rect(x, y, w, h, 4 * s, bg)
    col = theme.TEXT if enabled else theme.alpha(theme.TEXT, 0.45)
    label = (icon_text + "  " + text).strip() if icon_text else text
    d2.text(x + w / 2, y + h / 2, label, 10.5 * s, col, align="CENTER", valign="CENTER", clip_w=w - 6 * s)
    if enabled:
        widgets.add(area, x, y, w, h, wid, "button", tip=tip, op=op, props=props or {}, invoke=invoke, **data)


def toggle(area, x, y, w, h, key: str, grade, text: str, s: float = 1.0):
    v = bool(getattr(grade, key))
    hov = widgets.is_hover(area, "t:" + key)
    bg = theme.alpha(theme.accent(), 0.85) if v else (theme.HOVER if hov else theme.PANEL2)
    d2.round_rect(x, y, w, h, 3 * s, bg)
    d2.text(x + w / 2, y + h / 2, text, 10 * s, theme.TEXT, align="CENTER", valign="CENTER", clip_w=w - 4 * s)
    widgets.add(area, x, y, w, h, "t:" + key, "toggle", tip=gs.param(key).description, key=key)


def section_title(x, y, text, s=1.0, color=None):
    d2.text(x, y, text.upper(), 9.5 * s, color or theme.TEXT2)


def tooltip(area_w, area_h, s=1.0):
    from .. import runtime
    hv = runtime.hover
    if not hv.get("shown") or not hv.get("tip"):
        return
    # every studio area calls this at the end of its draw: only the area under
    # the mouse may show the tip
    import bpy
    area = getattr(bpy.context, "area", None)
    if area is None or area.as_pointer() != hv.get("area"):
        return
    lines = [ln for ln in hv["tip"].split("\n") if ln][:5]
    size = 10.5 * s
    w = max(d2.text_width(ln, size) for ln in lines) + 14 * s
    lh = 15 * s
    h = lh * len(lines) + 8 * s
    x, y = hv["pos"][0] + 14 * s, hv["pos"][1] - h - 10 * s
    x = min(x, area_w - w - 4)
    if y < 4:
        y = hv["pos"][1] + 18 * s
    d2.round_rect(x, y, w, h, 4 * s, (0.08, 0.09, 0.1, 0.96))
    d2.round_rect_outline(x, y, w, h, 4 * s, theme.BORDER)
    for i, ln in enumerate(lines):
        d2.text(x + 7 * s, y + h - 5 * s - lh * (i + 1) + 4 * s, ln, size, theme.TEXT if i == 0 else theme.TEXT2)
