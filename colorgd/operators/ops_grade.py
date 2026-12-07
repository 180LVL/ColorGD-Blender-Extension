"""Grading operators: resets, stack nodes, copy/paste, snapshots, numeric entry, eyedroppers, LUTs."""
from __future__ import annotations

import copy
import json
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ImportHelper

from .. import runtime
from ..core import adjustment_stack as stk
from ..core import grade_schema as gs
from ..core.lut_engine import LUTError, load_lut, parse_cube
from ..props import dict_to_grade, grade_to_dict, set_curve
from .common import edit_grade, has_item

GROUP_LABELS = {
    "wb": "White Balance", "primaries": "Primaries", "log": "Log Wheels", "hdr": "HDR Zones",
    "mixer": "Color Mixer", "qualifier": "Qualifier", "lut": "LUT", "effects": "Color Effects", "stack": "Node Stack",
}
WHEEL_KEYS = {
    "lift": ("lift_r", "lift_g", "lift_b", "lift_m"), "gamma": ("gamma_r", "gamma_g", "gamma_b", "gamma_m"),
    "gain": ("gain_r", "gain_g", "gain_b", "gain_m"), "offset": ("offset_r", "offset_g", "offset_b", "offset_m"),
}
for _z in ("sh", "mid", "hi", "off"):
    WHEEL_KEYS["log_" + _z] = tuple("log_%s_%s" % (_z, c) for c in "rgbm")
for _z, _zl, _ev in gs.HDR_ZONES:
    WHEEL_KEYS["hdr_" + _z] = ("hdr_%s_x" % _z, "hdr_%s_y" % _z, "hdr_%s_exp" % _z)


class COLORGD_OT_reset_grade(Operator):
    """Reset the complete grade of the active clip to neutral"""
    bl_idname = "colorgd.reset_grade"
    bl_label = "Reset All Grading"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        item = runtime.active_item(context)
        dict_to_grade(item.grade, gs.default_grade())
        runtime.scene_state(context).active_preset = ""
        runtime.notify("Grade reset")
        return {"FINISHED"}


class COLORGD_OT_reset_group(Operator):
    """Reset a group of grading controls"""
    bl_idname = "colorgd.reset_group"
    bl_label = "Reset"
    bl_options = {"REGISTER", "UNDO"}
    group: StringProperty()
    prefix: StringProperty(default="", description="Only reset parameters starting with this prefix")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    @classmethod
    def description(cls, context, props):
        return "Reset %s" % (props.prefix.strip("_").replace("_", " ").title() or GROUP_LABELS.get(props.group, props.group))

    def execute(self, context):
        def fn(g):
            for d in gs.PARAMS:
                if (not self.group or d.group == self.group) and (not self.prefix or d.key.startswith(self.prefix)):
                    g["params"][d.key] = list(d.default) if d.kind == "color" else d.default
        edit_grade(context, fn)
        return {"FINISHED"}


class COLORGD_OT_reset_param(Operator):
    """Reset this control to its default value"""
    bl_idname = "colorgd.reset_param"
    bl_label = "Reset Value"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    keys: StringProperty(description="Comma separated parameter keys")

    def execute(self, context):
        item = runtime.active_item(context)
        if item is None:
            return {"CANCELLED"}
        for k in self.keys.split(","):
            if gs.has_param(k):
                d = gs.param(k)
                setattr(item.grade, k, tuple(d.default) if d.kind == "color" else d.default)
        return {"FINISHED"}


class COLORGD_OT_reset_wheel(Operator):
    """Reset a colour wheel (balance and master)"""
    bl_idname = "colorgd.reset_wheel"
    bl_label = "Reset Wheel"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    wheel: StringProperty()

    def execute(self, context):
        keys = WHEEL_KEYS.get(self.wheel)
        if not keys:
            return {"CANCELLED"}
        return bpy.ops.colorgd.reset_param(keys=",".join(keys))


class COLORGD_OT_edit_value(Operator):
    """Type an exact value"""
    bl_idname = "colorgd.edit_value"
    bl_label = "Enter Value"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    key: StringProperty()
    value: FloatProperty(name="Value", precision=4)

    def invoke(self, context, event):
        item = runtime.active_item(context)
        if item is None or not gs.has_param(self.key):
            return {"CANCELLED"}
        self.value = float(getattr(item.grade, self.key))
        return context.window_manager.invoke_props_dialog(self, title=gs.param(self.key).label, width=220)

    def draw(self, context):
        d = gs.param(self.key)
        self.layout.prop(self, "value", text=d.label)
        if d.min is not None:
            self.layout.label(text="Range %g .. %g, default %g" % (d.min, d.max, d.default))

    def execute(self, context):
        item = runtime.active_item(context)
        if item is None or not gs.has_param(self.key):
            return {"CANCELLED"}
        setattr(item.grade, self.key, gs.clamp_value(gs.param(self.key), self.value))
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# node stack
# ---------------------------------------------------------------------------
_NODE_ITEMS = [(n, l, d) for n, l, d in gs.STACK_NODES]


class COLORGD_OT_node_move(Operator):
    """Move the node up / down in the processing order"""
    bl_idname = "colorgd.node_move"
    bl_label = "Move Node"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    node: EnumProperty(items=_NODE_ITEMS)
    direction: IntProperty(default=-1)

    def execute(self, context):
        ok = [False]
        edit_grade(context, lambda g: ok.__setitem__(0, stk.move(g["params"], self.node, self.direction)))
        return {"FINISHED"} if ok[0] else {"CANCELLED"}


class COLORGD_OT_node_reset(Operator):
    """Reset all controls of this node"""
    bl_idname = "colorgd.node_reset"
    bl_label = "Reset Node"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    node: EnumProperty(items=_NODE_ITEMS)

    def execute(self, context):
        edit_grade(context, lambda g: stk.reset_node(g, self.node))
        return {"FINISHED"}


class COLORGD_OT_node_copy(Operator):
    """Copy the settings of this node"""
    bl_idname = "colorgd.node_copy"
    bl_label = "Copy Node"
    bl_options = {"INTERNAL"}
    node: EnumProperty(items=_NODE_ITEMS)

    def execute(self, context):
        item = runtime.active_item(context)
        if item is None:
            return {"CANCELLED"}
        runtime.clipboard["node"] = stk.copy_node(grade_to_dict(item.grade), self.node)
        runtime.notify("Copied %s settings" % self.node.title())
        return {"FINISHED"}


class COLORGD_OT_node_paste(Operator):
    """Paste copied node settings (only onto the same node type)"""
    bl_idname = "colorgd.node_paste"
    bl_label = "Paste Node"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    node: EnumProperty(items=_NODE_ITEMS)

    @classmethod
    def poll(cls, context):
        return has_item(context) and "node" in runtime.clipboard

    def execute(self, context):
        data = runtime.clipboard.get("node")
        if not data or data.get("node") != self.node:
            self.report({"WARNING"}, "Clipboard holds %s settings" % (data or {}).get("node", "no"))
            return {"CANCELLED"}
        edit_grade(context, lambda g: stk.paste_node(g, data))
        return {"FINISHED"}


class COLORGD_OT_copy_grade(Operator):
    """Copy the complete grade of the active clip"""
    bl_idname = "colorgd.copy_grade"
    bl_label = "Copy Grade"

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        runtime.clipboard["grade"] = grade_to_dict(runtime.active_item(context).grade)
        runtime.notify("Grade copied")
        return {"FINISHED"}


class COLORGD_OT_paste_grade(Operator):
    """Paste the copied grade onto the active clip, or onto every clip in the pool"""
    bl_idname = "colorgd.paste_grade"
    bl_label = "Paste Grade"
    bl_options = {"REGISTER", "UNDO"}
    all_clips: BoolProperty(name="All Clips", default=False)

    @classmethod
    def poll(cls, context):
        return has_item(context) and "grade" in runtime.clipboard

    def execute(self, context):
        st = runtime.scene_state(context)
        targets = list(st.media) if self.all_clips else [runtime.active_item(context)]
        for it in targets:
            dict_to_grade(it.grade, copy.deepcopy(runtime.clipboard["grade"]))
        runtime.notify("Grade pasted to %d clip(s)" % len(targets))
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# snapshots / compare
# ---------------------------------------------------------------------------
_SLOT_ITEMS = (("A", "A", ""), ("B", "B", ""), ("C", "C", ""))


class COLORGD_OT_snapshot_store(Operator):
    """Store the current grade in a snapshot slot (for A/B/C comparison)"""
    bl_idname = "colorgd.snapshot_store"
    bl_label = "Store Snapshot"
    bl_options = {"REGISTER", "UNDO"}
    slot: EnumProperty(items=_SLOT_ITEMS)

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        st = runtime.scene_state(context)
        setattr(st, "snapshot_" + self.slot.lower(), json.dumps(grade_to_dict(runtime.active_item(context).grade)))
        runtime.thumb_tex.pop("snap:" + self.slot, None)
        runtime.thumb_np.pop("snap:" + self.slot, None)
        runtime.notify("Stored grade %s" % self.slot)
        return {"FINISHED"}


class COLORGD_OT_snapshot_recall(Operator):
    """Load the snapshot grade onto the active clip"""
    bl_idname = "colorgd.snapshot_recall"
    bl_label = "Recall Snapshot"
    bl_options = {"REGISTER", "UNDO"}
    slot: EnumProperty(items=_SLOT_ITEMS)

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        data = runtime.scene_state(context).snapshot(self.slot)
        if not data:
            self.report({"WARNING"}, "Snapshot %s is empty" % self.slot)
            return {"CANCELLED"}
        dict_to_grade(runtime.active_item(context).grade, json.loads(data))
        return {"FINISHED"}


class COLORGD_OT_snapshot_clear(Operator):
    """Clear the snapshot slot"""
    bl_idname = "colorgd.snapshot_clear"
    bl_label = "Clear Snapshot"
    bl_options = {"REGISTER", "UNDO"}
    slot: EnumProperty(items=_SLOT_ITEMS)

    def execute(self, context):
        st = runtime.scene_state(context)
        setattr(st, "snapshot_" + self.slot.lower(), "")
        if st.compare_ref == "SNAP_" + self.slot:
            st.compare_ref = "ORIGINAL"
        runtime.thumb_tex.pop("snap:" + self.slot, None)
        runtime.thumb_np.pop("snap:" + self.slot, None)
        return {"FINISHED"}


class COLORGD_OT_compare_cycle(Operator):
    """Cycle the before/after view: graded, vertical wipe, horizontal wipe, side by side, original"""
    bl_idname = "colorgd.compare_cycle"
    bl_label = "Cycle Compare Mode"
    _ORDER = ("GRADED", "WIPE_V", "WIPE_H", "SIDE_BY_SIDE", "ORIGINAL")

    def execute(self, context):
        st = runtime.scene_state(context)
        i = self._ORDER.index(st.compare_mode) if st.compare_mode in self._ORDER else 0
        st.compare_mode = self._ORDER[(i + 1) % len(self._ORDER)]
        return {"FINISHED"}


class COLORGD_OT_bypass_toggle(Operator):
    """Toggle bypass (show the ungraded image)"""
    bl_idname = "colorgd.bypass_toggle"
    bl_label = "Bypass Grade"

    def execute(self, context):
        st = runtime.scene_state(context)
        st.bypass = not st.bypass
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# eyedroppers (picked in the viewer by the studio event loop)
# ---------------------------------------------------------------------------
class COLORGD_OT_eyedropper(Operator):
    """Pick a colour in the viewer"""
    bl_idname = "colorgd.eyedropper"
    bl_label = "Eyedropper"
    target: EnumProperty(items=(
        ("WB", "White Balance", "Click a neutral (grey / white) area to remove its colour cast"),
        ("QUAL", "Qualifier", "Click a colour to select it with the HSL qualifier"),
        ("QUAL_ADD", "Qualifier Add", "Widen the qualifier range to include the picked colour")))

    @classmethod
    def poll(cls, context):
        return has_item(context)

    @classmethod
    def description(cls, context, props):
        return {"WB": "Click a neutral (grey / white) area in the viewer to remove its colour cast",
                "QUAL": "Click a colour in the viewer to select it with the HSL qualifier",
                "QUAL_ADD": "Click a colour in the viewer to add it to the qualifier range"}[props.target]

    def execute(self, context):
        runtime.eyedropper = None if runtime.eyedropper == self.target else self.target
        if runtime.eyedropper:
            runtime.notify("Click in the viewer to pick (Esc / right click cancels)")
        runtime.request_redraw()
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# curves
# ---------------------------------------------------------------------------
class COLORGD_OT_curve_reset(Operator):
    """Reset the curve"""
    bl_idname = "colorgd.curve_reset"
    bl_label = "Reset Curve"
    bl_options = {"REGISTER", "UNDO"}
    curve: StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        item = runtime.active_item(context)
        keys = [self.curve] if self.curve else list(gs.CURVE_KEYS)
        for k in keys:
            if k in gs.CURVE_INFO:
                set_curve(getattr(item.grade, "curve_" + k), gs.default_curves()[k])
        return {"FINISHED"}


class COLORGD_OT_curve_delete_point(Operator):
    """Delete a curve point"""
    bl_idname = "colorgd.curve_delete_point"
    bl_label = "Delete Point"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    curve: StringProperty()
    index: IntProperty()

    def execute(self, context):
        item = runtime.active_item(context)
        c = getattr(item.grade, "curve_" + self.curve, None) if item else None
        if c is None or not 0 <= self.index < len(c.points):
            return {"CANCELLED"}
        periodic = gs.CURVE_INFO[self.curve][2]
        if not periodic and len(c.points) <= 2:
            return {"CANCELLED"}
        c.points.remove(self.index)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# LUT
# ---------------------------------------------------------------------------
class COLORGD_OT_lut_load(Operator, ImportHelper):
    """Load a .cube LUT (1D or 3D) into the LUT node"""
    bl_idname = "colorgd.lut_load"
    bl_label = "Load LUT"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".cube"
    filter_glob: StringProperty(default="*.cube", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def invoke(self, context, event):
        prefs = runtime.addon_prefs()
        if prefs is not None and prefs.lut_folder:
            self.filepath = os.path.join(bpy.path.abspath(prefs.lut_folder), "")
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        try:
            lut = parse_cube(self.filepath)
        except (LUTError, OSError) as exc:
            self.report({"ERROR"}, "Invalid LUT: %s" % exc)
            return {"CANCELLED"}
        item = runtime.active_item(context)
        item.grade.lut_path = self.filepath
        item.grade.stack_lut_enabled = True
        runtime.notify("Loaded %s LUT '%s' (%d)" % (lut.kind, lut.title or os.path.basename(self.filepath), lut.size))
        return {"FINISHED"}


class COLORGD_OT_lut_set(Operator):
    """Use this LUT"""
    bl_idname = "colorgd.lut_set"
    bl_label = "Use LUT"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    filepath: StringProperty()

    def execute(self, context):
        item = runtime.active_item(context)
        if item is None:
            return {"CANCELLED"}
        if self.filepath and load_lut(self.filepath) is None:
            self.report({"ERROR"}, "Cannot read LUT")
            return {"CANCELLED"}
        item.grade.lut_path = self.filepath
        if self.filepath:
            item.grade.stack_lut_enabled = True
        return {"FINISHED"}


CLASSES = (COLORGD_OT_reset_grade, COLORGD_OT_reset_group, COLORGD_OT_reset_param, COLORGD_OT_reset_wheel,
           COLORGD_OT_edit_value, COLORGD_OT_node_move, COLORGD_OT_node_reset, COLORGD_OT_node_copy,
           COLORGD_OT_node_paste, COLORGD_OT_copy_grade, COLORGD_OT_paste_grade, COLORGD_OT_snapshot_store,
           COLORGD_OT_snapshot_recall, COLORGD_OT_snapshot_clear, COLORGD_OT_compare_cycle, COLORGD_OT_bypass_toggle,
           COLORGD_OT_eyedropper, COLORGD_OT_curve_reset, COLORGD_OT_curve_delete_point, COLORGD_OT_lut_load,
           COLORGD_OT_lut_set)
