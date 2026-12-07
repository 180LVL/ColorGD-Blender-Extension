"""Add-on keymaps.  Everything is registered in ``keyconfigs.addon`` (so the user can
re-map it in Preferences ▸ Keymap) and removed again on unregister."""
from __future__ import annotations

from typing import List, Tuple

import bpy

_items: List[Tuple[object, object]] = []

# (keymap name, space type, operator, key, modifiers, properties)
DEFAULTS = (
    ("Window", "EMPTY", "colorgd.toggle_studio", "F10", {}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.play_toggle", "SPACE", {}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.frame_step", "LEFT_ARROW", {}, {"delta": -1}),
    ("Image", "IMAGE_EDITOR", "colorgd.frame_step", "RIGHT_ARROW", {}, {"delta": 1}),
    ("Image", "IMAGE_EDITOR", "colorgd.frame_jump", "UP_ARROW", {"shift": True}, {"end": False}),
    ("Image", "IMAGE_EDITOR", "colorgd.frame_jump", "DOWN_ARROW", {"shift": True}, {"end": True}),
    ("Image", "IMAGE_EDITOR", "colorgd.bypass_toggle", "D", {"shift": True}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.compare_cycle", "W", {"alt": True}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.view_fit", "F", {"shift": True}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.media_open", "O", {"ctrl": True, "shift": True}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.copy_grade", "C", {"ctrl": True, "shift": True}, {}),
    ("Image", "IMAGE_EDITOR", "colorgd.paste_grade", "V", {"ctrl": True, "shift": True}, {}),
)


def register():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:  # background mode
        return
    for km_name, space, op, key, mods, props in DEFAULTS:
        km = kc.keymaps.new(name=km_name, space_type=space)
        kmi = km.keymap_items.new(op, key, "PRESS", **mods)
        for k, v in props.items():
            setattr(kmi.properties, k, v)
        _items.append((km, kmi))


def unregister():
    for km, kmi in _items:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _items.clear()


def studio_kmi():
    """The user's (possibly re-mapped) F10 item."""
    kc = bpy.context.window_manager.keyconfigs.user
    km = kc.keymaps.get("Window") if kc else None
    if km is None:
        return None
    for kmi in km.keymap_items:
        if kmi.idname == "colorgd.toggle_studio":
            return kmi
    return None


def find_conflicts(kmi_ref=None) -> List[str]:
    """Other active Window / Screen keymap items on the same key combination."""
    kmi_ref = kmi_ref or studio_kmi()
    if kmi_ref is None:
        return []
    out = []
    kc = bpy.context.window_manager.keyconfigs.user
    for km_name in ("Window", "Screen", "Screen Editing"):
        km = kc.keymaps.get(km_name)
        if km is None:
            continue
        for kmi in km.keymap_items:
            if kmi.idname == kmi_ref.idname or not kmi.active:
                continue
            if (kmi.type == kmi_ref.type and kmi.value == kmi_ref.value and kmi.shift == kmi_ref.shift and
                    kmi.ctrl == kmi_ref.ctrl and kmi.alt == kmi_ref.alt and kmi.oskey == kmi_ref.oskey):
                out.append("%s: %s" % (km_name, kmi.name or kmi.idname))
    return out
