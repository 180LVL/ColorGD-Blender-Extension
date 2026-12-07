"""Auto grade operators.  All results come from measuring the image (see core.auto_grade)."""
from __future__ import annotations

import json

from bpy.props import EnumProperty, FloatProperty, IntProperty
from bpy.types import Operator

from .. import runtime
from ..core import auto_grade as ag
from ..props import dict_to_grade, grade_to_dict
from .common import frame_array, has_item, undo_push

ANALYSIS_SIDE = 640


def _stats_text(s: ag.ImageStats) -> str:
    return json.dumps({
        "Exposure": "%+.2f stops" % s.exposure_stops,
        "Median luma": "%.3f" % s.median_luma,
        "Black / White (1%% / 99%%)": "%.3f / %.3f" % (s.p01, s.p99),
        "Contrast": "%.3f" % s.contrast,
        "Clipped shadows": "%.2f%%" % (s.clipped_shadows * 100),
        "Clipped highlights": "%.2f%%" % (s.clipped_highlights * 100),
        "Saturation": "%.3f" % s.mean_saturation,
        "Cast (Cb / Cr)": "%+.3f / %+.3f" % (s.balance_cb, s.balance_cr),
        "WB suggestion": "Temp %+.1f, Tint %+.1f" % (s.wb_temperature, s.wb_tint),
    })


class COLORGD_OT_auto_analyze(Operator):
    """Measure exposure, contrast, clipping, saturation and colour cast of the current frame"""
    bl_idname = "colorgd.auto_analyze"
    bl_label = "Analyze Image"

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        item = runtime.active_item(context)
        arr = frame_array(item, ANALYSIS_SIDE)
        if arr is None:
            self.report({"ERROR"}, "Frame not available")
            return {"CANCELLED"}
        s = ag.analyze(arr, item.input_space)
        context.window_manager.colorgd.analysis = _stats_text(s)
        runtime.notify("Analysis done")
        return {"FINISHED"}


class COLORGD_OT_auto_grade(Operator):
    """Build a grade from the measured image statistics (natural correction + optional style)"""
    bl_idname = "colorgd.auto_grade"
    bl_label = "Auto Grade"
    bl_options = {"REGISTER"}
    mode: EnumProperty(name="Mode", items=ag.AUTO_MODES + (("SCENE", "As Set", ""),), default="SCENE")

    @classmethod
    def poll(cls, context):
        return has_item(context) and not runtime.jobs().busy("auto")

    def execute(self, context):
        st = runtime.scene_state(context)
        item = runtime.active_item(context)
        arr = frame_array(item, ANALYSIS_SIDE)
        if arr is None:
            self.report({"ERROR"}, "Frame not available")
            return {"CANCELLED"}
        mode = st.auto_mode if self.mode == "SCENE" else self.mode
        strength = st.auto_strength
        space, uid = item.input_space, item.uid

        def work():
            stats = ag.analyze(arr, space)
            return stats, ag.auto_grade(arr, space, mode, strength, stats)

        def done(res):
            stats, g = res
            s2 = runtime.scene_state()
            for it in s2.media:
                if it.uid == uid:
                    cur = grade_to_dict(it.grade)
                    # keep LUT / stack routing of the user
                    g["params"]["lut_path"] = cur["params"]["lut_path"]
                    dict_to_grade(it.grade, g)
                    undo_push("ColorGD Auto Grade")
                    break
            import bpy
            bpy.context.window_manager.colorgd.analysis = _stats_text(stats)
            runtime.notify("Auto grade (%s) applied" % dict(((k, l) for k, l, _d in ag.AUTO_MODES)).get(mode, mode))

        runtime.jobs().submit("auto", work, done)
        runtime.notify("Analyzing…")
        return {"FINISHED"}


class COLORGD_OT_auto_variations(Operator):
    """Generate grade variations from the image analysis (shown in the Gallery)"""
    bl_idname = "colorgd.auto_variations"
    bl_label = "Generate Variations"

    @classmethod
    def poll(cls, context):
        return has_item(context) and not runtime.jobs().busy("variations")

    def execute(self, context):
        item = runtime.active_item(context)
        arr = frame_array(item, ANALYSIS_SIDE)
        if arr is None:
            self.report({"ERROR"}, "Frame not available")
            return {"CANCELLED"}
        space = item.input_space

        def work():
            return ag.variations(arr, space, ag.VARIATIONS + ("VIBRANT", "SOFT_FILM", "VINTAGE"))

        def done(res):
            import bpy
            wm = bpy.context.window_manager.colorgd
            wm.variations.clear()
            labels = {k: l for k, l, _d in ag.AUTO_MODES}
            for i, (mode, g) in enumerate(res):
                v = wm.variations.add()
                v.mode, v.label, v.grade_json, v.icon_key = mode, labels.get(mode, mode), json.dumps(g), "var:%d" % i
            for k in [k for k in runtime.thumb_tex if k.startswith("var:")]:
                runtime.thumb_tex.pop(k, None)
            for k in [k for k in runtime.thumb_np if k.startswith("var:")]:
                runtime.thumb_np.pop(k, None)
            st = runtime.scene_state()
            st.media_tab = "GALLERY"
            runtime.notify("%d variations ready in the Gallery" % len(res))

        runtime.jobs().submit("variations", work, done)
        runtime.notify("Generating variations…")
        return {"FINISHED"}


class COLORGD_OT_variation_apply(Operator):
    """Apply this variation to the active clip"""
    bl_idname = "colorgd.variation_apply"
    bl_label = "Apply Variation"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty()
    strength: FloatProperty(default=1.0, min=0.0, max=1.0)

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        wm = context.window_manager.colorgd
        if not 0 <= self.index < len(wm.variations):
            return {"CANCELLED"}
        g = json.loads(wm.variations[self.index].grade_json)
        item = runtime.active_item(context)
        if self.strength < 1.0:
            g = ag.blend_grades(grade_to_dict(item.grade), g, self.strength)
        dict_to_grade(item.grade, g)
        runtime.notify("Applied variation '%s'" % wm.variations[self.index].label)
        return {"FINISHED"}


CLASSES = (COLORGD_OT_auto_analyze, COLORGD_OT_auto_grade, COLORGD_OT_auto_variations, COLORGD_OT_variation_apply)
