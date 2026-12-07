"""Preset library operators."""
from __future__ import annotations

import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .. import runtime
from ..presets.categories import CATEGORIES
from ..presets.preset_manager import EXT, apply_preset
from ..props import dict_to_grade, grade_to_dict
from ..utils.file_utils import safe_filename
from .common import has_item


def _preset(pid):
    return runtime.presets().get(pid)


class COLORGD_OT_preset_apply(Operator):
    """Apply the preset to the active clip (Replace or Mix, with strength)"""
    bl_idname = "colorgd.preset_apply"
    bl_label = "Apply Preset"
    bl_options = {"REGISTER", "UNDO"}
    preset_id: StringProperty(options={"HIDDEN"})
    mode: EnumProperty(name="Mode", items=(("SCENE", "As Set", "Use the mode set in the library"),
                                           ("REPLACE", "Replace", ""), ("MIX", "Mix", "")), default="SCENE")
    strength: FloatProperty(name="Strength", default=-1.0, min=-1.0, max=1.0, options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return has_item(context)

    @classmethod
    def description(cls, context, props):
        p = _preset(props.preset_id)
        return (p.description or p.name) if p else "Apply preset"

    def execute(self, context):
        p = _preset(self.preset_id)
        if p is None:
            self.report({"ERROR"}, "Preset not found")
            return {"CANCELLED"}
        st = runtime.scene_state(context)
        item = runtime.active_item(context)
        mode = st.preset_apply_mode if self.mode == "SCENE" else self.mode
        strength = st.preset_strength if self.strength < 0 else self.strength
        g = apply_preset(p, grade_to_dict(item.grade), mode, strength)
        dict_to_grade(item.grade, g)
        st.active_preset = p.id
        runtime.notify("Applied '%s' (%s, %d%%)" % (p.name, mode.title(), round(strength * 100)))
        return {"FINISHED"}


class COLORGD_OT_preset_save(Operator):
    """Save the current grade as a new preset"""
    bl_idname = "colorgd.preset_save"
    bl_label = "Save Preset"
    bl_options = {"REGISTER"}
    name: StringProperty(name="Name", default="My Look")
    category: EnumProperty(name="Category", items=list(CATEGORIES), default="CUSTOM")
    description: StringProperty(name="Description", default="")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        name = self.name.strip()
        if not name:
            self.report({"ERROR"}, "Enter a name")
            return {"CANCELLED"}
        try:
            p = runtime.presets().save_custom(name, grade_to_dict(runtime.active_item(context).grade),
                                              self.category, self.description)
        except OSError as exc:
            self.report({"ERROR"}, "Cannot save preset: %s" % exc)
            return {"CANCELLED"}
        runtime.scene_state(context).active_preset = p.id
        runtime.thumb_np.pop("preset:" + p.id, None)
        runtime.notify("Saved preset '%s'" % p.name)
        return {"FINISHED"}


class COLORGD_OT_preset_update(Operator):
    """Overwrite this custom preset with the current grade"""
    bl_idname = "colorgd.preset_update"
    bl_label = "Update Preset From Grade"
    preset_id: StringProperty(options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        try:
            runtime.presets().update_grade(self.preset_id, grade_to_dict(runtime.active_item(context).grade))
        except (PermissionError, KeyError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        runtime.thumb_np.pop("preset:" + self.preset_id, None)
        runtime.thumb_tex.pop("preset:" + self.preset_id, None)
        return {"FINISHED"}


class COLORGD_OT_preset_edit(Operator):
    """Rename / edit the description and category of a custom preset"""
    bl_idname = "colorgd.preset_edit"
    bl_label = "Edit Preset"
    preset_id: StringProperty(options={"HIDDEN"})
    name: StringProperty(name="Name")
    category: EnumProperty(name="Category", items=list(CATEGORIES), default="CUSTOM")
    description: StringProperty(name="Description")

    def invoke(self, context, event):
        p = _preset(self.preset_id)
        if p is None:
            return {"CANCELLED"}
        if p.builtin:
            self.report({"WARNING"}, "Built-in presets are read-only. Duplicate it first.")
            return {"CANCELLED"}
        self.name, self.category, self.description = p.name, p.category, p.description
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        try:
            runtime.presets().rename(self.preset_id, self.name.strip() or "Preset", self.description, self.category)
        except (PermissionError, KeyError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        runtime.request_redraw()
        return {"FINISHED"}


class COLORGD_OT_preset_duplicate(Operator):
    """Duplicate the preset as an editable custom preset"""
    bl_idname = "colorgd.preset_duplicate"
    bl_label = "Duplicate Preset"
    preset_id: StringProperty(options={"HIDDEN"})

    def execute(self, context):
        try:
            p = runtime.presets().duplicate(self.preset_id)
        except (KeyError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        runtime.notify("Created '%s'" % p.name)
        return {"FINISHED"}


class COLORGD_OT_preset_delete(Operator):
    """Delete this custom preset file"""
    bl_idname = "colorgd.preset_delete"
    bl_label = "Delete Preset"
    preset_id: StringProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        p = _preset(self.preset_id)
        if p is None or p.builtin:
            self.report({"WARNING"}, "Built-in presets cannot be deleted")
            return {"CANCELLED"}
        return context.window_manager.invoke_confirm(self, event, title="Delete preset '%s'?" % p.name,
                                                     message="The preset file will be removed.", confirm_text="Delete")

    def execute(self, context):
        try:
            runtime.presets().delete(self.preset_id)
        except (PermissionError, KeyError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        runtime.thumb_tex.pop("preset:" + self.preset_id, None)
        runtime.request_redraw()
        return {"FINISHED"}


class COLORGD_OT_preset_favorite(Operator):
    """Toggle favourite"""
    bl_idname = "colorgd.preset_favorite"
    bl_label = "Favorite"
    preset_id: StringProperty(options={"HIDDEN"})

    def execute(self, context):
        p = _preset(self.preset_id)
        if p is None:
            return {"CANCELLED"}
        runtime.presets().set_favorite(p.id, not p.favorite)
        runtime.request_redraw()
        return {"FINISHED"}


class COLORGD_OT_preset_export(Operator, ExportHelper):
    """Export the preset to a .colorgdpreset file"""
    bl_idname = "colorgd.preset_export"
    bl_label = "Export Preset"
    filename_ext = EXT
    filter_glob: StringProperty(default="*" + EXT, options={"HIDDEN"})
    preset_id: StringProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        p = _preset(self.preset_id)
        if p is None:
            return {"CANCELLED"}
        self.filepath = safe_filename(p.name) + EXT
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        try:
            path = runtime.presets().export(self.preset_id, self.filepath)
        except (KeyError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, "Exported %s" % path)
        return {"FINISHED"}


class COLORGD_OT_preset_import(Operator, ImportHelper):
    """Import .colorgdpreset files into the library"""
    bl_idname = "colorgd.preset_import"
    bl_label = "Import Presets"
    filename_ext = EXT
    filter_glob: StringProperty(default="*" + EXT + ";*.json", options={"HIDDEN"})
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] or [self.filepath]
        n = 0
        for p in paths:
            try:
                runtime.presets().import_file(p)
                n += 1
            except (ValueError, OSError) as exc:
                self.report({"WARNING"}, "%s: %s" % (os.path.basename(p), exc))
        runtime.notify("Imported %d preset(s)" % n)
        return {"FINISHED"} if n else {"CANCELLED"}


class COLORGD_OT_preset_reload(Operator):
    """Reload the preset library from disk"""
    bl_idname = "colorgd.preset_reload"
    bl_label = "Reload Presets"

    def execute(self, context):
        runtime.reload_presets()
        runtime.request_redraw()
        return {"FINISHED"}


class COLORGD_OT_preset_open_folder(Operator):
    """Open the custom preset folder"""
    bl_idname = "colorgd.preset_open_folder"
    bl_label = "Open Preset Folder"

    def execute(self, context):
        from .ops_media import open_folder
        folder = runtime.presets().folder
        os.makedirs(folder, exist_ok=True)
        open_folder(folder)
        return {"FINISHED"}


class COLORGD_MT_preset_context(bpy.types.Menu):
    bl_label = "Preset"
    bl_idname = "COLORGD_MT_preset_context"

    def draw(self, context):
        pid = runtime.clipboard.get("menu_preset", "")
        p = _preset(pid)
        lay = self.layout
        if p is None:
            lay.label(text="No preset")
            return
        lay.label(text=p.name)
        lay.operator("colorgd.preset_apply", text="Apply (Replace)", icon="CHECKMARK").preset_id = pid
        o = lay.operator("colorgd.preset_apply", text="Mix 50%", icon="MOD_OPACITY")
        o.preset_id, o.mode, o.strength = pid, "MIX", 0.5
        lay.separator()
        lay.operator("colorgd.preset_favorite", text="Unfavorite" if p.favorite else "Favorite",
                     icon="SOLO_ON" if p.favorite else "SOLO_OFF").preset_id = pid
        lay.operator("colorgd.preset_duplicate", icon="DUPLICATE").preset_id = pid
        if not p.builtin:
            lay.operator("colorgd.preset_edit", text="Rename / Edit…", icon="GREASEPENCIL").preset_id = pid
            lay.operator("colorgd.preset_update", text="Update From Current Grade", icon="FILE_REFRESH").preset_id = pid
        lay.operator("colorgd.preset_export", text="Export…", icon="EXPORT").preset_id = pid
        if not p.builtin:
            lay.separator()
            lay.operator("colorgd.preset_delete", text="Delete…", icon="TRASH").preset_id = pid


CLASSES = (COLORGD_OT_preset_apply, COLORGD_OT_preset_save, COLORGD_OT_preset_update, COLORGD_OT_preset_edit,
           COLORGD_OT_preset_duplicate, COLORGD_OT_preset_delete, COLORGD_OT_preset_favorite, COLORGD_OT_preset_export,
           COLORGD_OT_preset_import, COLORGD_OT_preset_reload, COLORGD_OT_preset_open_folder, COLORGD_MT_preset_context)
