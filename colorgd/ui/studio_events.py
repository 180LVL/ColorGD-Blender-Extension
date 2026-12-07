"""Persistent modal operator that turns mouse / keyboard events into actions on the
custom-drawn studio areas.  Events outside them (headers, the native inspector,
other editors) pass through untouched."""
from __future__ import annotations

import math
import time

import bpy
from bpy.types import Operator

from .. import runtime
from ..core import grade_schema as gs
from ..utils.logging import get_logger
from . import curve_editor, secondary_overlay, theme, viewer, widgets

log = get_logger(__name__)


def _inside(reg, x, y):
    return reg.x <= x < reg.x + reg.width and reg.y <= y < reg.y + reg.height


def _find_area(window, x, y):
    """(area, custom-drawn WINDOW region or None, role) under the mouse.

    With region overlap the main region extends below the sidebar, header and
    toolbar, so those are tested first: events over them belong to Blender
    (panel tabs, native buttons) and must pass through."""
    for area in window.screen.areas:
        if area.x <= x < area.x + area.width and area.y <= y < area.y + area.height:
            role = runtime.area_role(area)
            if not role:
                return None, None, None
            main = None
            for reg in area.regions:
                if reg.type == "WINDOW":
                    main = reg
                elif reg.width > 1 and reg.height > 1 and _inside(reg, x, y):
                    return area, None, role
            if main is not None and _inside(main, x, y):
                return area, main, role
            return area, None, role
    return None, None, None


# keys handled directly by the studio (the keymap alone is not reliable: the
# Image Editor / Frames keymaps of the active keyconfig can take them first)
# printer lights on the numpad (colourist keypad layout): key -> (channel, direction)
_PRINTER_KEYS = {"NUMPAD_7": ("R", 1), "NUMPAD_4": ("R", -1), "NUMPAD_8": ("G", 1), "NUMPAD_5": ("G", -1),
                 "NUMPAD_9": ("B", 1), "NUMPAD_6": ("B", -1), "NUMPAD_PLUS": ("M", 1), "NUMPAD_MINUS": ("M", -1)}
_TRANSPORT_KEYS = {"SPACE", "LEFT_ARROW", "RIGHT_ARROW", "UP_ARROW", "DOWN_ARROW", "HOME", "END"}


def _undo(msg):
    try:
        bpy.ops.ed.undo_push(message=msg)
    except RuntimeError:
        pass


def _sens():
    p = runtime.addon_prefs()
    return p.drag_sensitivity if p is not None else 1.0


def _param_step(key):
    d = gs.param(key)
    lo = d.soft_min if d.soft_min is not None else (d.min if d.min is not None else -1.0)
    hi = d.soft_max if d.soft_max is not None else (d.max if d.max is not None else 1.0)
    return (hi - lo) / 400.0


def _call(op_name, props, invoke=True, context_override=None):
    mod, name = op_name.split(".")
    op = getattr(getattr(bpy.ops, mod), name)
    try:
        if context_override:
            with bpy.context.temp_override(**context_override):
                return op("INVOKE_DEFAULT" if invoke else "EXEC_DEFAULT", **props)
        return op("INVOKE_DEFAULT" if invoke else "EXEC_DEFAULT", **props)
    except RuntimeError as exc:
        runtime.notify(str(exc).split("\n")[-1] or str(exc), "WARNING")
        return {"CANCELLED"}


class COLORGD_OT_studio_events(Operator):
    """ColorGD studio interaction handler"""
    bl_idname = "colorgd.studio_events"
    bl_label = "ColorGD Studio Events"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        win = context.window
        if win is None or win.as_pointer() in runtime.event_loops:
            return {"CANCELLED"}
        runtime.event_loops.add(win.as_pointer())
        self._win = win.as_pointer()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _end(self):
        runtime.event_loops.discard(self._win)
        runtime.drag = None
        return {"FINISHED", "PASS_THROUGH"}

    def modal(self, context, event):
        win = context.window
        if not runtime.addon_enabled or win is None or not runtime.is_studio_window(win):
            return self._end()
        try:
            return self._handle(context, win, event)
        except Exception:  # noqa: BLE001 - a bug must never lock the UI
            log.exception("studio event")
            runtime.drag = None
            return {"PASS_THROUGH"}

    # ------------------------------------------------------------------
    def _handle(self, context, win, event):
        t, v = event.type, event.value
        if t in ("TIMER", "TIMER_REPORT", "TIMERREGION", "NONE", "WINDOW_DEACTIVATE"):
            return {"PASS_THROUGH"}
        drag = runtime.drag
        if drag is not None:
            return self._drag_event(context, event, drag)
        area, region, role = _find_area(win, event.mouse_x, event.mouse_y)
        if t == "MOUSEMOVE":
            self._hover(area, region, event)
            return {"PASS_THROUGH"}
        if area is None or region is None:
            if runtime.eyedropper and t in ("ESC", "RIGHTMOUSE") and v == "PRESS":
                runtime.eyedropper = None
                runtime.request_redraw()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}
        mx, my = event.mouse_x - region.x, event.mouse_y - region.y
        hit = widgets.test(area, mx, my)
        st = runtime.scene_state(context)
        item = st.active_item() if st else None
        ctx_over = {"window": win, "screen": win.screen, "area": area, "region": region}

        if runtime.eyedropper and t in ("ESC", "RIGHTMOUSE") and v == "PRESS":
            runtime.eyedropper = None
            runtime.request_redraw()
            return {"RUNNING_MODAL"}
        if role == "VIEWER" and t in ("ESC", "RIGHTMOUSE", "RET") and v == "PRESS" and st is not None and (
                secondary_overlay.poly_drawing(st, item)):
            secondary_overlay.finish_drawing(st)
            _undo("ColorGD Draw Window")
            return {"RUNNING_MODAL"}
        if role == "VIEWER" and t == "ESC" and v == "PRESS" and st is not None and st.chart_mode:
            st.chart_mode = False
            return {"RUNNING_MODAL"}
        if t == "K" and v == "PRESS" and role in ("VIEWER", "TIMELINE") and item is not None and (
                item.kind == "VIDEO") and not (event.ctrl or event.alt or event.oskey):
            _call("colorgd.keyframe_delete" if event.shift else "colorgd.keyframe_add", {}, False, ctx_over)
            return {"RUNNING_MODAL"}

        if t in ("WHEELUPMOUSE", "WHEELDOWNMOUSE"):
            return self._wheel(area, region, role, st, item, event, mx, my)
        if t == "MIDDLEMOUSE" and v == "PRESS" and role == "VIEWER" and item is not None:
            runtime.drag = {"kind": "pan", "x0": event.mouse_x, "y0": event.mouse_y, "px": st.pan_x, "py": st.pan_y,
                            "area": area.as_pointer()}
            if st.zoom <= 0:
                st.zoom = self._fit_zoom(area, region, st, item)
            return {"RUNNING_MODAL"}
        if t in ("I", "O") and v == "PRESS" and role == "TIMELINE" and item is not None and item.kind == "VIDEO":
            if t == "I":
                item.range_in = min(item.current_frame, item.range_out)
            else:
                item.range_out = max(item.current_frame, item.range_in)
            _undo("Set In/Out")
            return {"RUNNING_MODAL"}
        if t == "HOME" and v == "PRESS" and role == "VIEWER" and not (item is not None and item.kind == "VIDEO"):
            st.zoom, st.pan_x, st.pan_y = 0.0, 0.0, 0.0
            return {"RUNNING_MODAL"}
        if t in _TRANSPORT_KEYS and v == "PRESS" and not (event.ctrl or event.alt or event.oskey):
            if self._transport_key(t, event, item):
                return {"RUNNING_MODAL"}

        if t in _PRINTER_KEYS and v == "PRESS" and item is not None and not (event.ctrl or event.alt or event.oskey):
            from ..operators.ops_tools import bump_printer, printer_step
            ch, sign = _PRINTER_KEYS[t]
            bump_printer(item, ch, printer_step(context) * sign)
            g = item.grade
            runtime.notify("Printer lights  R %+g  G %+g  B %+g  M %+g" % (g.print_r, g.print_g, g.print_b, g.print_m))
            _undo("Printer Light")
            return {"RUNNING_MODAL"}

        if hit is None:
            if t in ("LEFTMOUSE", "RIGHTMOUSE") and v in ("PRESS", "CLICK", "RELEASE", "DOUBLE_CLICK"):
                return {"RUNNING_MODAL"}  # swallow clicks on the custom background
            return {"PASS_THROUGH"}

        k = hit.kind
        if t == "LEFTMOUSE" and v == "DOUBLE_CLICK":
            return self._double(hit, item, ctx_over)
        if t == "RIGHTMOUSE" and v == "PRESS":
            return self._right(hit, item, st, ctx_over)
        if t != "LEFTMOUSE" or v != "PRESS":
            return {"RUNNING_MODAL"} if t in ("LEFTMOUSE", "RIGHTMOUSE") else {"PASS_THROUGH"}

        # ---- left press
        if k == "button":
            return self._button(hit, st, item, ctx_over)
        if item is None:
            return {"RUNNING_MODAL"}
        g = item.grade
        if k in ("field", "master", "vslider"):
            key = hit.data["key"]
            if event.ctrl:
                d = gs.param(key)
                setattr(g, key, d.default)
                _undo("Reset %s" % d.label)
                return {"RUNNING_MODAL"}
            runtime.drag = {"kind": "value", "key": key, "x0": event.mouse_x, "y0": event.mouse_y,
                            "v0": float(getattr(g, key)), "moved": False, "vertical": k == "vslider",
                            "h": hit.data.get("h", 100), "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "toggle":
            key = hit.data["key"]
            setattr(g, key, not getattr(g, key))
            _undo("Toggle %s" % gs.param(key).label)
            return {"RUNNING_MODAL"}
        if k == "wheel":
            from .color_wheels import wheel_chroma
            d = hit.data
            if d["hdr"]:
                c0 = (float(getattr(g, "hdr_%s_x" % d["wheel"])), float(getattr(g, "hdr_%s_y" % d["wheel"])))
            else:
                c0 = wheel_chroma(g, d["wheel"], d["neutral"])
            runtime.drag = dict(kind="wheel", x0=event.mouse_x, y0=event.mouse_y, c0=c0, moved=False,
                                area=area.as_pointer(), **d)
            return {"RUNNING_MODAL"}
        if k == "curve_point":
            runtime.drag = {"kind": "curve_point", "curve": hit.data["curve"], "index": hit.data["index"],
                            "rect": hit.data["rect"], "region": (region.x, region.y), "moved": False,
                            "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "curve":
            idx = curve_editor.add_point(item, hit.data["curve"], hit.data["rect"], mx, my)
            runtime.drag = {"kind": "curve_point", "curve": hit.data["curve"], "index": idx, "rect": hit.data["rect"],
                            "region": (region.x, region.y), "moved": True, "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "scrub":
            runtime.stop_playback()
            runtime.drag = {"kind": "scrub", "rect": hit.data["rect"], "frames": hit.data["frames"],
                            "region": (region.x, region.y), "area": area.as_pointer()}
            self._scrub_to(item, runtime.drag, event.mouse_x)
            return {"RUNNING_MODAL"}
        if k == "wipe":
            runtime.drag = {"kind": "wipe", "axis": hit.data["axis"], "rect": hit.data["rect"],
                            "region": (region.x, region.y), "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "win_handle":
            runtime.stop_playback()
            runtime.drag = {"kind": "win_handle", "handle": hit.data["handle"], "index": hit.data["index"],
                            "rect": hit.data["rect"], "region": (region.x, region.y), "moved": False,
                            "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "chart_corner":
            runtime.drag = {"kind": "chart_corner", "corner": hit.data["corner"], "rect": hit.data["rect"],
                            "region": (region.x, region.y), "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "viewer" and not runtime.eyedropper and secondary_overlay.poly_drawing(st, item):
            from ..operators.ops_secondary import add_window_point
            x, y, w, h = hit.data["rect"]
            runtime.stop_playback()
            n = add_window_point(item, int(st.window_active), (mx - x) / w, (my - y) / h)
            if n >= gs.WINDOW_MAX_POINTS:
                secondary_overlay.finish_drawing(st)
            _undo("ColorGD Window Point")
            return {"RUNNING_MODAL"}
        if k == "viewer":
            if runtime.eyedropper:
                x, y, w, h = hit.data["rect"]
                msg = viewer.pick(st, item, (mx - x) / w, (my - y) / h, runtime.eyedropper)
                _undo("ColorGD Eyedropper")
                runtime.notify(msg)
                if not event.shift:
                    runtime.eyedropper = None
                return {"RUNNING_MODAL"}
            if st.zoom > 0 or event.alt:
                runtime.drag = {"kind": "pan", "x0": event.mouse_x, "y0": event.mouse_y, "px": st.pan_x,
                                "py": st.pan_y, "area": area.as_pointer()}
            return {"RUNNING_MODAL"}
        if k == "media_item":
            if st.media_index != hit.data["index"]:
                st.media_index = hit.data["index"]
            return {"RUNNING_MODAL"}
        if k == "preset":
            _call("colorgd.preset_apply", {"preset_id": hit.data["preset"]}, False, ctx_over)
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}

    @staticmethod
    def _transport_key(t, event, item) -> bool:
        """Space / arrows / Home / End over any studio area. Returns True if used."""
        if item is None or item.kind != "VIDEO" or item.frame_count < 1:
            return False
        first, last = runtime.frame_bounds(item)
        if t == "SPACE":
            if runtime.playback["playing"]:
                runtime.stop_playback()
            else:
                runtime.start_playback()
            runtime.request_redraw(["TIMELINE", "VIEWER"])
            return True
        if t in ("UP_ARROW", "DOWN_ARROW") and not event.shift:
            return False
        runtime.stop_playback()
        if t == "LEFT_ARROW":
            f = item.current_frame - (10 if event.shift else 1)
        elif t == "RIGHT_ARROW":
            f = item.current_frame + (10 if event.shift else 1)
        elif t in ("HOME", "UP_ARROW"):  # Shift+Up = first frame (as in Blender)
            f = first
        else:  # END, Shift+Down
            f = last
        f = max(first, min(last, f))
        if f != item.current_frame:
            item.current_frame = f
        return True

    # ------------------------------------------------------------------
    def _button(self, hit, st, item, ctx_over):
        d = hit.data
        if d.get("kind_prop"):
            attr, val = d["kind_prop"]
            setattr(st, attr, (not getattr(st, attr)) if val is None else val)
            return {"RUNNING_MODAL"}
        if d.get("curve_smooth") and item is not None:
            c = getattr(item.grade, "curve_" + d["curve_smooth"])
            c.smooth = not c.smooth
            _undo("Curve interpolation")
            return {"RUNNING_MODAL"}
        if d.get("op"):
            _call(d["op"], d.get("props", {}), d.get("invoke", True), ctx_over)
        return {"RUNNING_MODAL"}

    def _double(self, hit, item, ctx_over):
        if item is None:
            return {"RUNNING_MODAL"}
        k = hit.kind
        if k == "field":
            _call("colorgd.edit_value", {"key": hit.data["key"]}, True, ctx_over)
        elif k in ("master", "vslider"):
            d = gs.param(hit.data["key"])
            setattr(item.grade, d.key, d.default)
            _undo("Reset %s" % d.label)
        elif k == "wheel":
            wid = hit.data["wheel"]
            _call("colorgd.reset_wheel", {"wheel": ("hdr_" + wid) if hit.data["hdr"] else wid}, False, ctx_over)
        elif k == "media_item" and hit.data.get("lightbox"):
            st = runtime.scene_state()
            st.media_index = hit.data["index"]
            st.lightbox = False
        elif k == "curve_point":
            _call("colorgd.curve_delete_point", {"curve": hit.data["curve"], "index": hit.data["index"]}, False,
                  ctx_over)
        return {"RUNNING_MODAL"}

    def _right(self, hit, item, st, ctx_over):
        k = hit.kind
        if k == "curve_point":
            _call("colorgd.curve_delete_point", {"curve": hit.data["curve"], "index": hit.data["index"]}, False,
                  ctx_over)
        elif k == "media_item":
            if st.media_index != hit.data["index"]:
                st.media_index = hit.data["index"]
            _call("wm.call_menu", {"name": "COLORGD_MT_media_context"}, True, ctx_over)
        elif k == "preset":
            runtime.clipboard["menu_preset"] = hit.data["preset"]
            _call("wm.call_menu", {"name": "COLORGD_MT_preset_context"}, True, ctx_over)
        elif k in ("field", "master", "vslider") and item is not None:
            d = gs.param(hit.data["key"])
            setattr(item.grade, d.key, d.default)
            _undo("Reset %s" % d.label)
        return {"RUNNING_MODAL"}

    def _wheel(self, area, region, role, st, item, event, mx, my):
        up = event.type == "WHEELUPMOUSE"
        if role == "VIEWER" and st is not None and st.lightbox:
            from . import lightbox
            if event.ctrl:
                st.lightbox_size = max(120.0, min(480.0, st.lightbox_size * (1.12 if up else 1 / 1.12)))
            else:
                lightbox.scroll_by((-60.0 if up else 60.0) * theme.ui_scale())
                runtime.request_redraw(["VIEWER"])
            return {"RUNNING_MODAL"}
        if role == "VIEWER" and item is not None:
            cur = st.zoom if st.zoom > 0 else self._fit_zoom(area, region, st, item)
            new = max(0.02, min(32.0, cur * (1.25 if up else 0.8)))
            # zoom around the cursor
            cx = region.width / 2 + st.pan_x
            cy = (region.height + (viewer.BOTTOM_BAR - viewer.TOP_BAR) * theme.ui_scale()) / 2 + st.pan_y
            f = new / cur
            st.pan_x += (mx - cx) * (1 - f)
            st.pan_y += (my - cy) * (1 - f)
            st.zoom = new
            return {"RUNNING_MODAL"}
        if role == "MEDIA":
            stt = widgets.state(area)
            stt["scroll"] = max(0.0, min(stt.get("max_scroll", 0.0), stt.get("scroll", 0.0) + (-40 if up else 40) * theme.ui_scale()))
            area.tag_redraw()
            return {"RUNNING_MODAL"}
        if role == "TIMELINE" and item is not None and item.kind == "VIDEO":
            runtime.stop_playback()
            a, b = runtime.frame_bounds(item)
            item.current_frame = max(a, min(b, item.current_frame + (1 if up else -1)))
            return {"RUNNING_MODAL"}
        hit = widgets.test(area, mx, my)
        if hit is not None and hit.kind in ("field", "master", "vslider") and item is not None:
            key = hit.data["key"]
            step = _param_step(key) * (2 if not event.shift else 0.2) * 5
            setattr(item.grade, key, gs.clamp_value(gs.param(key), float(getattr(item.grade, key)) + (step if up else -step)))
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    @staticmethod
    def _fit_zoom(area, region, st, item):
        s = theme.ui_scale()
        w = region.width - 16 * s
        h = region.height - (viewer.TOP_BAR + viewer.BOTTOM_BAR) * s
        return min(w / max(1, item.width), h / max(1, item.height))

    def _hover(self, area, region, event):
        hv = runtime.hover
        hid, tip, ap = None, "", 0
        pos = (0, 0)
        if area is not None and region is not None:
            pos = (event.mouse_x - region.x, event.mouse_y - region.y)
            h = widgets.test(area, *pos)
            if h is not None:
                hid, tip = h.id, h.tip
            ap = area.as_pointer()
        if hid != hv.get("id") or ap != hv.get("area"):
            old = hv.get("area")
            hv.update(area=ap, id=hid, tip=tip, t=time.time(), shown=False, pos=pos)
            for a in bpy.context.window.screen.areas:
                if a.as_pointer() in (old, ap):
                    a.tag_redraw()
        else:
            hv["pos"] = pos
            if hv.get("shown"):
                hv.update(shown=False, t=time.time())
                runtime.redraw_area(ap)

    # ------------------------------------------------------------------
    def _drag_event(self, context, event, drag):
        t, v = event.type, event.value
        st = runtime.scene_state(context)
        item = st.active_item() if st else None
        end = (t in ("LEFTMOUSE", "MIDDLEMOUSE") and v == "RELEASE")
        if t in ("ESC", "RIGHTMOUSE") and v == "PRESS":
            if drag["kind"] == "value" and item is not None:
                setattr(item.grade, drag["key"], drag["v0"])
            runtime.drag = None
            runtime.request_redraw()
            return {"RUNNING_MODAL"}
        if t not in ("MOUSEMOVE", "INBETWEEN_MOUSEMOVE") and not end:
            return {"RUNNING_MODAL"}
        k = drag["kind"]
        fine = 0.1 if event.shift else 1.0
        if item is None and k not in ("pan",):
            runtime.drag = None
            return {"RUNNING_MODAL"}
        if k == "value":
            dx = event.mouse_x - drag["x0"]
            dy = event.mouse_y - drag["y0"]
            key = drag["key"]
            d = gs.param(key)
            if drag["vertical"]:
                rng = (d.max - d.min) if d.max is not None else 2.0
                val = drag["v0"] + dy / max(20.0, drag["h"]) * rng * fine
            else:
                val = drag["v0"] + dx * _param_step(key) * _sens() * fine
            if abs(dx) + abs(dy) > 2:
                drag["moved"] = True
            setattr(item.grade, key, gs.clamp_value(d, val))
            if end:
                if drag["moved"]:
                    _undo("Adjust %s" % d.label)
                runtime.drag = None
        elif k == "wheel":
            dx = (event.mouse_x - drag["x0"]) / max(10.0, drag["radius"])
            dy = (event.mouse_y - drag["y0"]) / max(10.0, drag["radius"])
            sens = _sens() * fine * 0.6
            cb = drag["c0"][0] + dx * drag["rim"] * sens
            cr = drag["c0"][1] + dy * drag["rim"] * sens
            ln = math.hypot(cb, cr)
            lim = drag["rim"] * (1.0 if drag["hdr"] else 1.6)
            if ln > lim:
                cb, cr = cb / ln * lim, cr / ln * lim
            if abs(event.mouse_x - drag["x0"]) + abs(event.mouse_y - drag["y0"]) > 1:
                drag["moved"] = True
            g = item.grade
            if drag["hdr"]:
                setattr(g, "hdr_%s_x" % drag["wheel"], max(-1.0, min(1.0, cb)))
                setattr(g, "hdr_%s_y" % drag["wheel"], max(-1.0, min(1.0, cr)))
            else:
                from .color_wheels import set_wheel_chroma
                set_wheel_chroma(g, drag["wheel"], drag["neutral"], cb, cr)
            if end:
                if drag["moved"]:
                    _undo("Colour wheel")
                runtime.drag = None
        elif k == "curve_point":
            rx, ry = drag["region"]
            idx = curve_editor.move_point(item, drag["curve"], drag["index"], drag["rect"],
                                          event.mouse_x - rx, event.mouse_y - ry)
            drag["index"] = idx
            drag["moved"] = True
            if end:
                _undo("Edit curve")
                runtime.drag = None
            runtime.request_redraw(["CURVES"])
        elif k == "scrub":
            self._scrub_to(item, drag, event.mouse_x)
            if end:
                runtime.drag = None
        elif k in ("win_handle", "chart_corner"):
            x, y, w, h = drag["rect"]
            rx, ry = drag["region"]
            u = (event.mouse_x - rx - x) / max(1.0, w)
            vv = (event.mouse_y - ry - y) / max(1.0, h)
            if k == "win_handle":
                secondary_overlay.drag_window(item, drag["handle"], drag["index"], u, vv, event.shift)
                drag["moved"] = True
            else:
                secondary_overlay.drag_chart(st, drag["corner"], u, vv)
            runtime.request_redraw(["VIEWER"])
            if end:
                if k == "win_handle" and drag["moved"]:
                    _undo("ColorGD Move Window")
                runtime.drag = None
        elif k == "wipe":
            x, y, w, h = drag["rect"]
            rx, ry = drag["region"]
            if drag["axis"] == "X":
                st.wipe_pos = min(1.0, max(0.0, (event.mouse_x - rx - x) / max(1.0, w)))
            else:
                st.wipe_pos = min(1.0, max(0.0, (event.mouse_y - ry - y) / max(1.0, h)))
            if end:
                runtime.drag = None
        elif k == "pan":
            st.pan_x = drag["px"] + (event.mouse_x - drag["x0"])
            st.pan_y = drag["py"] + (event.mouse_y - drag["y0"])
            if end:
                runtime.drag = None
        return {"RUNNING_MODAL"}

    @staticmethod
    def _scrub_to(item, drag, mouse_x):
        x, y, w, h = drag["rect"]
        rx = drag["region"][0]
        n = drag["frames"]
        f = int(round((mouse_x - rx - x) / max(1.0, w) * (n - 1)))
        lo, hi = runtime.frame_bounds(item)
        f = max(lo, min(hi, f))
        if f != item.current_frame:
            item.current_frame = f


CLASSES = (COLORGD_OT_studio_events,)
