"""Studio-level operators: F10 toggle, layout, navigation, playback, view."""
from __future__ import annotations

import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator

from .. import runtime
from ..core import grade_schema as gs
from ..integration import workspace


class COLORGD_OT_toggle_studio(Operator):
    """Open / close the ColorGD Studio workspace (F10 by default, re-mappable in Preferences ▸ Keymap)"""
    bl_idname = "colorgd.toggle_studio"
    bl_label = "ColorGD Studio"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.window is not None and context.scene is not None

    def execute(self, context):
        msg = workspace.toggle(context)
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class COLORGD_OT_rebuild_layout(Operator):
    """Rebuild the studio layout (if areas were closed or resized badly)"""
    bl_idname = "colorgd.rebuild_layout"
    bl_label = "Rebuild Studio Layout"

    def execute(self, context):
        workspace.rebuild(context)
        return {"FINISHED"}


class COLORGD_OT_open_preferences(Operator):
    """Open the ColorGD add-on preferences"""
    bl_idname = "colorgd.open_preferences"
    bl_label = "ColorGD Preferences"

    def execute(self, context):
        bpy.ops.screen.userpref_show("INVOKE_DEFAULT")
        context.preferences.active_section = "ADDONS"
        try:
            bpy.ops.preferences.addon_show(module=__package__.rsplit(".", 1)[0])
        except (RuntimeError, AttributeError):
            pass
        return {"FINISHED"}


class COLORGD_OT_open_manual(Operator):
    """Open the ColorGD user manual"""
    bl_idname = "colorgd.open_manual"
    bl_label = "User Manual"

    def execute(self, context):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "docs", "USER_MANUAL.md")
        if not os.path.isfile(path):
            self.report({"ERROR"}, "Manual not found: %s" % path)
            return {"CANCELLED"}
        bpy.ops.wm.url_open(url="file:///" + path.replace("\\", "/"))
        return {"FINISHED"}


class COLORGD_OT_show_tab(Operator):
    """Show a library tab or an inspector tab"""
    bl_idname = "colorgd.show_tab"
    bl_label = "Show Tab"
    bl_options = {"INTERNAL"}
    tab: StringProperty()

    def execute(self, context):
        st = runtime.scene_state(context)
        if self.tab in ("MEDIA", "PRESETS", "GALLERY"):
            st.media_tab = self.tab
            return {"FINISHED"}
        for area in context.window.screen.areas:
            if runtime.area_role(area) == "VIEWER":
                area.spaces.active.show_region_ui = True
                for reg in area.regions:
                    if reg.type == "UI":
                        try:
                            reg.active_panel_category = self.tab
                        except (AttributeError, TypeError):
                            pass
                area.tag_redraw()
        return {"FINISHED"}


class COLORGD_OT_grading_page(Operator):
    """Show this page of the colour wheel area"""
    bl_idname = "colorgd.grading_page"
    bl_label = "Grading Page"
    bl_options = {"INTERNAL"}
    page: StringProperty()

    def execute(self, context):
        runtime.scene_state(context).grading_page = self.page
        return {"FINISHED"}


class COLORGD_OT_curve_channel(Operator):
    """Edit this curve"""
    bl_idname = "colorgd.curve_channel"
    bl_label = "Curve"
    bl_options = {"INTERNAL"}
    channel: StringProperty()

    @classmethod
    def description(cls, context, props):
        info = gs.CURVE_INFO.get(props.channel)
        return "Edit the %s curve" % (info[1] if info else props.channel)

    def execute(self, context):
        if self.channel in gs.CURVE_INFO:
            runtime.scene_state(context).curve_channel = self.channel
        return {"FINISHED"}


class COLORGD_OT_view_fit(Operator):
    """Fit the image in the viewer"""
    bl_idname = "colorgd.view_fit"
    bl_label = "Fit View"

    @classmethod
    def poll(cls, context):
        return runtime.scene_state(context) is not None

    def execute(self, context):
        st = runtime.scene_state(context)
        st.zoom, st.pan_x, st.pan_y = 0.0, 0.0, 0.0
        return {"FINISHED"}


class COLORGD_OT_view_zoom(Operator):
    """Set the viewer zoom (1 = one image pixel per screen pixel)"""
    bl_idname = "colorgd.view_zoom"
    bl_label = "Zoom"
    zoom: FloatProperty(default=1.0, min=0.02, max=32.0)

    def execute(self, context):
        st = runtime.scene_state(context)
        st.zoom, st.pan_x, st.pan_y = self.zoom, 0.0, 0.0
        return {"FINISHED"}


def _video_poll(context):
    if not runtime.area_role(context.area) and not runtime.is_studio_window(context.window):
        return False
    it = runtime.active_item(context)
    return it is not None and it.kind == "VIDEO"


class COLORGD_OT_play_toggle(Operator):
    """Play / pause the active video clip"""
    bl_idname = "colorgd.play_toggle"
    bl_label = "Play / Pause"

    @classmethod
    def poll(cls, context):
        return bool(runtime.area_role(context.area)) and _video_poll(context)

    def execute(self, context):
        if runtime.playback["playing"]:
            runtime.stop_playback()
        else:
            runtime.start_playback()
        runtime.request_redraw()
        return {"FINISHED"}


class COLORGD_OT_frame_step(Operator):
    """Step frames in the active video clip"""
    bl_idname = "colorgd.frame_step"
    bl_label = "Step Frame"
    delta: IntProperty(default=1)

    @classmethod
    def poll(cls, context):
        return bool(runtime.area_role(context.area)) and _video_poll(context)

    def execute(self, context):
        runtime.stop_playback()
        it = runtime.active_item(context)
        a, b = runtime.frame_bounds(it)
        it.current_frame = max(a, min(b, it.current_frame + self.delta))
        return {"FINISHED"}


class COLORGD_OT_frame_jump(Operator):
    """Jump to the first / last frame"""
    bl_idname = "colorgd.frame_jump"
    bl_label = "Jump to Start / End"
    end: BoolProperty(default=False)

    @classmethod
    def poll(cls, context):
        return bool(runtime.area_role(context.area)) and _video_poll(context)

    def execute(self, context):
        runtime.stop_playback()
        it = runtime.active_item(context)
        a, b = runtime.frame_bounds(it)
        it.current_frame = b if self.end else a
        return {"FINISHED"}


class COLORGD_OT_render_grade_use_active(Operator):
    """Use the grade of the active clip for render-output grading and enable it"""
    bl_idname = "colorgd.render_grade_use_active"
    bl_label = "Grade Renders With Active Clip"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return runtime.active_item(context) is not None

    def execute(self, context):
        st = runtime.scene_state(context)
        st.render_grade_uid = st.active_item().uid
        st.render_grade_enabled = True
        out = bpy.path.abspath(context.scene.render.filepath)
        self.report({"INFO"}, "Rendered frames saved to %s will get a graded copy (%s)" % (out, st.render_grade_suffix))
        return {"FINISHED"}


CLASSES = (COLORGD_OT_toggle_studio, COLORGD_OT_rebuild_layout, COLORGD_OT_open_preferences, COLORGD_OT_open_manual,
           COLORGD_OT_show_tab, COLORGD_OT_grading_page, COLORGD_OT_curve_channel, COLORGD_OT_view_fit,
           COLORGD_OT_view_zoom, COLORGD_OT_play_toggle, COLORGD_OT_frame_step, COLORGD_OT_frame_jump,
           COLORGD_OT_render_grade_use_active)
