"""One POST_PIXEL draw handler for all Image Editors; draws ColorGD areas by role."""
from __future__ import annotations

import bpy
import gpu

from .. import runtime
from ..utils.logging import get_logger
from . import color_wheels, curve_editor, draw2d as d2, media_browser, scopes, theme, video_timeline, viewer

log = get_logger(__name__)
_handle = None
_DRAWERS = {"VIEWER": viewer.draw, "MEDIA": media_browser.draw, "TIMELINE": video_timeline.draw,
            "WHEELS": color_wheels.draw, "CURVES": curve_editor.draw, "SCOPES": scopes.draw}


def _draw():
    ctx = bpy.context
    area = ctx.area
    role = runtime.area_role(area)
    if not role:
        return
    region = ctx.region
    st = runtime.scene_state(ctx)
    if st is None:
        return
    item = st.active_item()
    s = theme.ui_scale()
    d2.begin()
    try:
        _DRAWERS[role](area, region, ctx, st, item, s)
    except Exception as exc:  # noqa: BLE001 - never break Blender's drawing
        log.exception("draw %s", role)
        d2.rect(0, 0, region.width, 22, theme.ERROR)
        d2.text(6, 6, "ColorGD draw error: %s" % exc, 11, theme.WHITE)
    finally:
        d2.end()
        gpu.state.scissor_test_set(False)


def register():
    global _handle
    if _handle is None:
        _handle = bpy.types.SpaceImageEditor.draw_handler_add(_draw, (), "WINDOW", "POST_PIXEL")


def unregister():
    global _handle
    if _handle is not None:
        bpy.types.SpaceImageEditor.draw_handler_remove(_handle, "WINDOW")
        _handle = None
    d2.reset_cache()
