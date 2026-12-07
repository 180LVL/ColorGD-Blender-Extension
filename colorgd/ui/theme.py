"""ColorGD 'Dark Professional Studio' palette (values are display sRGB)."""
from __future__ import annotations


def hex_rgba(h: str, a: float = 1.0):
    h = h.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, a)


BG = hex_rgba("#17191D")
PANEL = hex_rgba("#202329")
PANEL2 = hex_rgba("#282C33")
BORDER = hex_rgba("#383D46")
ACCENT = hex_rgba("#43A6FF")
SUCCESS = hex_rgba("#41C98A")
TEXT = hex_rgba("#F1F3F5")
TEXT2 = hex_rgba("#969DA8")
WARNING = hex_rgba("#F2B84B")
ERROR = hex_rgba("#F25F5C")
FIELD = hex_rgba("#121417")
HOVER = hex_rgba("#2F343C")
RED = hex_rgba("#E5534B")
GREEN = hex_rgba("#4CC765")
BLUE = hex_rgba("#4F8DF5")
WHITE = (1.0, 1.0, 1.0, 1.0)

ACCENTS = {
    "BLUE": "#43A6FF", "TEAL": "#2EC4B6", "ORANGE": "#FF9F43", "PURPLE": "#A78BFA", "GREEN": "#41C98A",
}


def accent():
    from .. import runtime
    p = runtime.addon_prefs()
    if p is not None:
        return hex_rgba(ACCENTS.get(p.accent, "#43A6FF"))
    return ACCENT


def alpha(c, a):
    return (c[0], c[1], c[2], a)


def ui_scale() -> float:
    import bpy
    from .. import runtime
    s = bpy.context.preferences.system.ui_scale if bpy.context.preferences else 1.0
    p = runtime.addon_prefs()
    return s * (p.ui_scale if p is not None else 1.0)
