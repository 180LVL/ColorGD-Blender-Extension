"""Media pool operators: import images / videos / Blender renders, replace, relink, remove."""
from __future__ import annotations

import os
import subprocess
import sys

import bpy
from bpy.props import CollectionProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper

from .. import runtime
from ..media import ffmpeg_tools as ff
from ..media.render_source import save_blender_image, save_render_result
from ..utils.validation import IMAGE_EXTENSIONS
from .common import add_media, fill_meta, studio_poll

_MEDIA_FILTER = ";".join("*" + e for e in IMAGE_EXTENSIONS + ff.VIDEO_EXTENSIONS)


class COLORGD_OT_media_open(Operator, ImportHelper):
    """Import images and videos into the ColorGD media pool (source files are never modified)"""
    bl_idname = "colorgd.media_open"
    bl_label = "Import Media"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: StringProperty(default=_MEDIA_FILTER, options={"HIDDEN"})
    files: CollectionProperty(type=OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return studio_poll(context)

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] or [self.filepath]
        return import_paths(self, context, paths)


def import_paths(op, context, paths):
    ok, errors = 0, []
    for p in paths:
        if not p or os.path.isdir(p):
            continue
        try:
            add_media(context, p)
            ok += 1
        except Exception as exc:  # noqa: BLE001 - reported to the user
            errors.append(str(exc))
    for e in errors:
        op.report({"WARNING"}, e)
    if ok:
        runtime.notify("Imported %d file(s)" % ok)
        runtime.on_media_changed()
        return {"FINISHED"}
    if not errors:
        op.report({"WARNING"}, "No supported files selected")
    return {"CANCELLED"}


class COLORGD_OT_media_add_path(Operator):
    """Add a media file by path (drag & drop, scripts)"""
    bl_idname = "colorgd.media_add_path"
    bl_label = "Add Media File"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    filepath: StringProperty(subtype="FILE_PATH")
    directory: StringProperty(subtype="DIR_PATH", options={"SKIP_SAVE"})
    files: CollectionProperty(type=OperatorFileListElement, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return studio_poll(context)

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] if self.files else [self.filepath]
        return import_paths(self, context, paths)

    def invoke(self, context, event):
        return self.execute(context)


class COLORGD_OT_media_select(Operator):
    """Make this the active clip"""
    bl_idname = "colorgd.media_select"
    bl_label = "Select Media"
    bl_options = {"INTERNAL"}
    index: IntProperty()

    def execute(self, context):
        st = runtime.scene_state(context)
        if 0 <= self.index < len(st.media) and st.media_index != self.index:
            st.media_index = self.index
        return {"FINISHED"}


class COLORGD_OT_media_remove(Operator):
    """Remove the clip from the media pool (the file on disk is not touched)"""
    bl_idname = "colorgd.media_remove"
    bl_label = "Remove From Pool"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(default=-1)

    @classmethod
    def poll(cls, context):
        st = runtime.scene_state(context)
        return st is not None and len(st.media) > 0

    def execute(self, context):
        st = runtime.scene_state(context)
        idx = self.index if self.index >= 0 else st.media_index
        if not 0 <= idx < len(st.media):
            return {"CANCELLED"}
        runtime.stop_playback()
        runtime.media().release(st.media[idx].uid)
        st.media.remove(idx)
        st.media_index = max(0, min(st.media_index, len(st.media) - 1))
        runtime.on_media_changed()
        return {"FINISHED"}


class COLORGD_OT_media_move(Operator):
    """Move the clip in the media pool"""
    bl_idname = "colorgd.media_move"
    bl_label = "Move Clip"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    direction: IntProperty(default=1)

    def execute(self, context):
        st = runtime.scene_state(context)
        i, j = st.media_index, st.media_index + self.direction
        if not (0 <= i < len(st.media) and 0 <= j < len(st.media)):
            return {"CANCELLED"}
        st.media.move(i, j)
        st.media_index = j
        return {"FINISHED"}


class COLORGD_OT_media_replace(Operator, ImportHelper):
    """Replace the file of the active clip, keeping its grade (also used to relink missing media)"""
    bl_idname = "colorgd.media_replace"
    bl_label = "Replace / Relink Media"
    bl_options = {"REGISTER", "UNDO"}
    filter_glob: StringProperty(default=_MEDIA_FILTER, options={"HIDDEN"})
    index: IntProperty(default=-1, options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return runtime.active_item(context) is not None

    def execute(self, context):
        st = runtime.scene_state(context)
        idx = self.index if self.index >= 0 else st.media_index
        item = st.media[idx]
        path = os.path.abspath(self.filepath)
        from ..utils.validation import media_kind
        kind = media_kind(path)
        if not kind:
            self.report({"ERROR"}, "Unsupported file type")
            return {"CANCELLED"}
        runtime.stop_playback()
        runtime.media().release(item.uid)
        runtime.media().forget_error(item.uid)
        src = runtime.media().get(item.uid, path, kind)
        if src is None:
            self.report({"ERROR"}, runtime.media().error(item.uid) or "Cannot open file")
            return {"CANCELLED"}
        item.filepath = path
        item.kind = kind if item.kind != "RENDER" else "RENDER"
        item.missing = False
        fill_meta(item, src)
        item.current_frame = min(item.current_frame, item.frame_count - 1)
        item.range_out = min(max(item.range_out, 0), item.frame_count - 1) or item.frame_count - 1
        runtime.on_media_changed()
        return {"FINISHED"}


class COLORGD_OT_media_reveal(Operator):
    """Show the source file in the system file browser"""
    bl_idname = "colorgd.media_reveal"
    bl_label = "Show in Folder"

    @classmethod
    def poll(cls, context):
        return runtime.active_item(context) is not None

    def execute(self, context):
        path = bpy.path.abspath(runtime.active_item(context).filepath)
        open_folder(os.path.dirname(path), path)
        return {"FINISHED"}


def open_folder(folder: str, select: str = "") -> None:
    if not os.path.isdir(folder):
        return
    if sys.platform == "win32":
        if select and os.path.exists(select):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(select)])
        else:
            os.startfile(folder)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder])


RENDER_MODES = (
    ("LINEAR", "Scene Linear (EXR)", "Unclamped scene-linear data. Grade in Log space for best results"),
    ("DISPLAY", "Display (View Transform)", "As shown with the scene's view transform (AgX/Filmic/Standard)"))


class COLORGD_OT_import_render(Operator):
    """Import the current Render Result (F12) into ColorGD. Linear keeps full float range (EXR);
Display uses the scene view transform (what you see in the render window)"""
    bl_idname = "colorgd.import_render"
    bl_label = "Import Render Result"
    bl_options = {"REGISTER", "UNDO"}
    mode: EnumProperty(name="Data", default="LINEAR", items=RENDER_MODES)

    @classmethod
    def poll(cls, context):
        img = bpy.data.images.get("Render Result")
        return studio_poll(context) and img is not None and img.has_data

    def execute(self, context):
        try:
            path = save_render_result(os.path.join(runtime.cache_dir(), "renders"), self.mode, context.scene)
            item = add_media(context, path, kind="RENDER")
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        item.input_space = "LINEAR" if self.mode == "LINEAR" else "SRGB"
        item.input_assumed = False
        if self.mode == "LINEAR":
            runtime.scene_state(context).working_space = "LOG"
        runtime.on_media_changed()
        return {"FINISHED"}


class COLORGD_OT_render_and_import(Operator):
    """Render the current scene frame (like F12) and import the result into ColorGD"""
    bl_idname = "colorgd.render_and_import"
    bl_label = "Render Still to ColorGD"
    bl_options = {"REGISTER"}
    mode: EnumProperty(name="Data", default="LINEAR", items=RENDER_MODES)

    @classmethod
    def poll(cls, context):
        return studio_poll(context) and context.scene.camera is not None

    def execute(self, context):
        try:
            bpy.ops.render.render(write_still=False)
        except RuntimeError as exc:
            self.report({"ERROR"}, "Render failed: %s" % exc)
            return {"CANCELLED"}
        return bpy.ops.colorgd.import_render(mode=self.mode)


def _image_items(self, context):
    items = []
    for img in bpy.data.images:
        if img.name in ("Render Result", "Viewer Node") or img.name.startswith(".ColorGD"):
            continue
        if img.size[0] > 0:
            items.append((img.name, img.name, "%dx%d" % tuple(img.size)))
    return items or [("", "(no images)", "")]


class COLORGD_OT_import_blender_image(Operator):
    """Import an image datablock of this .blend file (packed / generated / loaded images)"""
    bl_idname = "colorgd.import_blender_image"
    bl_label = "Import Blender Image"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "image"
    image: EnumProperty(name="Image", items=_image_items)

    @classmethod
    def poll(cls, context):
        return studio_poll(context) and len(bpy.data.images) > 0

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        img = bpy.data.images.get(self.image)
        if img is None:
            return {"CANCELLED"}
        try:
            path = save_blender_image(os.path.join(runtime.cache_dir(), "images"), img)
            item = add_media(context, path, kind="RENDER" if img.type != "IMAGE" else "IMAGE")
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if img.is_float:
            item.input_space = "LINEAR"
            item.input_assumed = img.colorspace_settings.name not in ("Linear Rec.709", "Linear", "Non-Color")
        runtime.on_media_changed()
        return {"FINISHED"}


CLASSES = (COLORGD_OT_media_open, COLORGD_OT_media_add_path, COLORGD_OT_media_select, COLORGD_OT_media_remove,
           COLORGD_OT_media_move, COLORGD_OT_media_replace, COLORGD_OT_media_reveal, COLORGD_OT_import_render,
           COLORGD_OT_render_and_import, COLORGD_OT_import_blender_image)
