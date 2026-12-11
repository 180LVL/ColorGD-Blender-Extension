"""Add-on preferences: performance, paths, interface, keymap (with conflict check)."""
from __future__ import annotations

import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import AddonPreferences, Operator

from . import runtime
from .media import ffmpeg_tools as ff
from .media.proxy_manager import PREVIEW_QUALITY


# Property callbacks and item lists live at module level, not inline in the annotations:
# with ``from __future__ import annotations`` Blender evaluates the annotation text, and on
# Python 3.11 (Blender 4.2-4.5) a lambda or comprehension there cannot see module names.
def _redraw_ui(self, context):
    runtime.request_redraw()


def _gpu_changed(self, context):
    if runtime._engine is not None:
        runtime._engine.use_gpu = self.use_gpu
        runtime._engine.after_key = runtime._engine.before_key = None
    runtime.request_redraw()


def _cache_changed(self, context):
    from .media.frame_cache import GLOBAL_CACHE
    GLOBAL_CACHE.set_budget(self.cache_mb)


def _ffmpeg_changed(self, context):
    ff.set_custom_dir(bpy.path.abspath(self.ffmpeg_dir) if self.ffmpeg_dir else "")


def _presets_changed(self, context):
    runtime.reload_presets()
    runtime.request_redraw()


class ColorGDPreferences(AddonPreferences):
    bl_idname = __package__

    tab: EnumProperty(items=(("GENERAL", "General", ""), ("PATHS", "Paths", ""), ("KEYMAP", "Keymap", ""),
                             ("SYSTEM", "System", "")), default="GENERAL")
    use_gpu: BoolProperty(name="GPU Grading", default=True, update=_gpu_changed,
                          description="Grade the preview with GPU shaders. Off = CPU reference engine (slower)")
    preview_quality: EnumProperty(name="Preview Quality", items=PREVIEW_QUALITY, default="BALANCED",
                                  update=_redraw_ui,
                                  description="Maximum preview resolution. Exports are always full resolution")
    cache_mb: IntProperty(name="Frame Cache (MB)", default=1024, min=128, max=32768, update=_cache_changed,
                          description="Memory used for decoded preview frames")
    ffmpeg_dir: StringProperty(name="FFmpeg Folder", subtype="DIR_PATH", default="", update=_ffmpeg_changed,
                               description="Folder containing ffmpeg and ffprobe (empty = search PATH)")
    preset_folder: StringProperty(name="Preset Folder", subtype="DIR_PATH", default="", update=_presets_changed,
                                  description="Folder for custom presets (empty = add-on user folder)")
    lut_folder: StringProperty(name="LUT Folder", subtype="DIR_PATH", default="",
                               description="Folder with .cube LUTs shown in the LUT library")
    ui_scale: FloatProperty(name="Studio UI Scale", default=1.0, min=0.6, max=2.0,
                            update=_redraw_ui,
                            description="Extra scale of the custom drawn studio areas (on top of Blender's)")
    drag_sensitivity: FloatProperty(name="Drag Sensitivity", default=1.0, min=0.1, max=5.0,
                                    description="Speed of value fields and colour wheels when dragging")
    accent: EnumProperty(name="Accent Colour", default="BLUE", update=_redraw_ui, items=(
        ("BLUE", "Blue", ""), ("TEAL", "Teal", ""), ("ORANGE", "Orange", ""), ("PURPLE", "Purple", ""),
        ("GREEN", "Green", "")))
    autosave: BoolProperty(name="Recovery Autosave", default=True,
                           description="Save a recovery copy of the media pool and grades every 90 seconds")

    def draw(self, context):
        lay = self.layout
        lay.row().prop(self, "tab", expand=True)
        if self.tab == "GENERAL":
            col = lay.column()
            col.prop(self, "use_gpu")
            col.prop(self, "preview_quality")
            col.prop(self, "ui_scale")
            col.prop(self, "drag_sensitivity")
            col.prop(self, "accent")
            col.prop(self, "autosave")
            lay.operator("colorgd.toggle_studio", text="Open ColorGD Studio", icon="COLOR")
        elif self.tab == "PATHS":
            col = lay.column()
            col.prop(self, "ffmpeg_dir")
            ok = ff.available()
            box = col.box()
            if ok:
                box.label(text="FFmpeg found: %s" % ff.ffmpeg_path(), icon="CHECKMARK")
                box.label(text=ff.version())
            else:
                box.label(text="FFmpeg not found - video import/export is disabled", icon="ERROR")
                for ln in ff.INSTALL_HELP.split("\n"):
                    if ln.strip():
                        box.label(text=ln.strip())
            col.prop(self, "preset_folder")
            col.prop(self, "lut_folder")
            row = col.row(align=True)
            row.operator("colorgd.open_config_folder", icon="FILEBROWSER")
            row.operator("colorgd.clear_cache", icon="TRASH")
        elif self.tab == "KEYMAP":
            self._draw_keymap(context, lay)
        else:
            from .gpu.gpu_fallback import gpu_info
            from .media.frame_cache import GLOBAL_CACHE
            col = lay.column()
            ok, txt = gpu_info()
            col.label(text="GPU: %s" % txt, icon="CHECKMARK" if ok else "ERROR")
            if runtime._engine is not None and runtime._engine.gpu.error:
                col.label(text=runtime._engine.gpu.error, icon="ERROR")
            col.prop(self, "cache_mb")
            col.label(text="Frame cache in use: %.0f MB (%d frames)" % (GLOBAL_CACHE.used_mb, len(GLOBAL_CACHE)))
            col.label(text="Config folder: %s" % runtime.config_dir())
            from .utils import logging as lg
            if getattr(lg, "_log_file", None):
                col.label(text="Log file: %s" % lg._log_file)

    def _draw_keymap(self, context, lay):
        import rna_keymap_ui
        from .integration import keymap
        kc = context.window_manager.keyconfigs.user
        lay.label(text="Shortcuts (change the key by clicking it; stored in Blender's keymap)")
        shown = set()
        for km_name, space, op, _key, _mods, _props in keymap.DEFAULTS:
            km = kc.keymaps.get(km_name)
            if km is None:
                continue
            for kmi in km.keymap_items:
                if kmi.idname == op and (km_name, kmi.idname, kmi.type, kmi.shift, kmi.ctrl, kmi.alt) not in shown:
                    shown.add((km_name, kmi.idname, kmi.type, kmi.shift, kmi.ctrl, kmi.alt))
                    col = lay.column()
                    col.context_pointer_set("keymap", km)
                    rna_keymap_ui.draw_kmi([], kc, km, kmi, col, 0)
                    break
        conflicts = keymap.find_conflicts()
        box = lay.box()
        if conflicts:
            box.label(text="The studio shortcut is also used by:", icon="ERROR")
            for c in conflicts:
                box.label(text=c)
            box.label(text="Change one of them above to avoid the clash.")
        else:
            box.label(text="No conflicts for the studio shortcut", icon="CHECKMARK")
        box.label(text="Tip: F3 ▸ 'ColorGD Studio' also opens the studio.", icon="VIEWZOOM")


class COLORGD_OT_open_config_folder(Operator):
    """Open ColorGD's user folder (presets, recovery, logs, cache)"""
    bl_idname = "colorgd.open_config_folder"
    bl_label = "Open User Folder"

    def execute(self, context):
        from .operators.ops_media import open_folder
        open_folder(runtime.config_dir())
        return {"FINISHED"}


class COLORGD_OT_clear_cache(Operator):
    """Free the decoded frame cache and remove imported render copies"""
    bl_idname = "colorgd.clear_cache"
    bl_label = "Clear Cache"

    def execute(self, context):
        from .media.frame_cache import GLOBAL_CACHE
        GLOBAL_CACHE.clear()
        runtime.thumb_np.clear()
        runtime.thumb_tex.clear()
        used = set()
        for sc in bpy.data.scenes:
            st = getattr(sc, "colorgd", None)
            if st is not None:
                used |= {os.path.normcase(os.path.abspath(bpy.path.abspath(it.filepath))) for it in st.media}
        removed = 0
        for sub in ("renders", "images"):
            d = os.path.join(runtime.cache_dir(), sub)
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                p = os.path.normcase(os.path.abspath(os.path.join(d, f)))
                if p not in used:
                    try:
                        os.remove(p)
                        removed += 1
                    except OSError:
                        pass
        self.report({"INFO"}, "Cache cleared (%d unused render copies removed)" % removed)
        runtime.request_redraw()
        return {"FINISHED"}


CLASSES = (ColorGDPreferences, COLORGD_OT_open_config_folder, COLORGD_OT_clear_cache)
