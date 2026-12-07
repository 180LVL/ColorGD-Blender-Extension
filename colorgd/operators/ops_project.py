"""ColorGD project files (.colorgd): new / open / save / recent / relink / crash recovery."""
from __future__ import annotations

import json
import os
import time

import bpy
from bpy.props import StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .. import runtime
from ..core import grade_schema as gs
from ..project import project_manager as pm
from ..props import dict_to_grade, grade_to_dict, init_grade
from ..utils.logging import get_logger
from .common import fill_meta

log = get_logger(__name__)
EXPORT_KEYS = ("directory", "filename", "engine", "color_space", "image_format", "image_bits", "jpeg_quality",
               "exr_codec", "video_container", "video_codec", "video_bits", "rate_mode", "crf", "bitrate", "fps_mode",
               "fps_custom", "resolution_mode", "resolution_fit", "resolution_percent", "width", "height", "audio_mode", "audio_bitrate",
               "use_range", "open_folder", "hdr_mastering", "hdr_master_primaries", "hdr_master_max",
               "hdr_master_min", "hdr_light_level", "hdr_max_cll", "hdr_max_fall")


def recent() -> pm.RecentList:
    return pm.RecentList(os.path.join(runtime.config_dir(), "recent_projects.json"))


def recovery_path() -> str:
    return os.path.join(runtime.config_dir(), "recovery.colorgd")


def collect_project(st) -> dict:
    media = []
    for it in st.media:
        media.append({"uid": it.uid, "path": bpy.path.abspath(it.filepath), "kind": it.kind,
                      "input_space": it.input_space, "input_assumed": it.input_assumed,
                      "current_frame": it.current_frame, "range_in": it.range_in, "range_out": it.range_out,
                      "grade": pm.compact_grade(grade_to_dict(it.grade)),
                      "keyframes": [{"frame": k.frame, "grade": k.grade} for k in it.keyframes],
                      "tracks": it.tracks, "is_shot": it.is_shot, "shot_name": it.shot_name})
    return {
        "name": st.project_name,
        "media": media,
        "media_index": st.media_index,
        "working_space": st.working_space,
        "viewer_display": st.viewer_display,
        "match_reference": st.match_ref_uid,
        "snapshots": {k: st.snapshot(k) for k in "ABC"},
        "export": {k: getattr(st.export, k) for k in EXPORT_KEYS},
    }


def apply_project(context, data: dict, path: str = "") -> list:
    st = runtime.scene_state(context)
    runtime.stop_playback()
    for it in st.media:
        runtime.media().release(it.uid)
    st.media.clear()
    missing = []
    for m in data.get("media", []):
        it = st.media.add()
        it.uid = m.get("uid") or os.urandom(6).hex()
        it.kind = m.get("kind", "IMAGE") if m.get("kind") in ("IMAGE", "VIDEO", "RENDER") else "IMAGE"
        it.filepath = m.get("path", "")
        init_grade(it.grade)
        dict_to_grade(it.grade, pm.expand_grade(m.get("grade", {})))
        try:
            it.input_space = m.get("input_space", "SRGB")
        except TypeError:
            it.input_space = "SRGB"
        it.input_assumed = bool(m.get("input_assumed", True))
        it.missing = bool(m.get("missing", False)) or not os.path.isfile(it.filepath)
        if it.missing:
            missing.append(it.filepath)
        else:
            src = runtime.get_source(it)
            if src is not None:
                fill_meta(it, src)
            else:
                it.missing = True
                missing.append(it.filepath)
        it.range_in = int(m.get("range_in", 0))
        it.range_out = int(m.get("range_out", max(0, it.frame_count - 1)))
        it.current_frame = min(int(m.get("current_frame", 0)), max(0, it.frame_count - 1))
        it.is_shot = bool(m.get("is_shot", False))
        it.shot_name = str(m.get("shot_name", ""))
        it.tracks = str(m.get("tracks", "") or "")
        it.keyframes.clear()
        for kd in m.get("keyframes", []) or []:
            try:
                k = it.keyframes.add()
                k.frame, k.grade = int(kd["frame"]), str(kd["grade"])
            except (KeyError, TypeError, ValueError):
                continue
    st.media_index = min(int(data.get("media_index", 0)), max(0, len(st.media) - 1))
    for key, attr in (("working_space", "working_space"), ("viewer_display", "viewer_display")):
        try:
            setattr(st, attr, data.get(key, getattr(st, attr)))
        except TypeError:
            pass
    snaps = data.get("snapshots", {})
    for k in "abc":
        setattr(st, "snapshot_" + k, snaps.get(k.upper(), "") or "")
    for k, v in data.get("export", {}).items():
        if k in EXPORT_KEYS:
            try:
                setattr(st.export, k, v)
            except (TypeError, ValueError):
                pass
    ref = data.get("match_reference", "") or ""
    st.match_ref_uid = ref if any(it.uid == ref for it in st.media) else ""
    st.project_name = data.get("name", "Untitled")
    st.project_path = path
    runtime.on_media_changed()
    return missing


class COLORGD_OT_project_new(Operator):
    """Start a new, empty ColorGD project (clears the media pool of this scene)"""
    bl_idname = "colorgd.project_new"
    bl_label = "New Project"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if len(runtime.scene_state(context).media):
            return context.window_manager.invoke_confirm(self, event, message="Clear the media pool and all grades?")
        return self.execute(context)

    def execute(self, context):
        apply_project(context, {"media": []})
        st = runtime.scene_state(context)
        st.project_name = "Untitled"
        st.project_path = ""
        return {"FINISHED"}


class COLORGD_OT_project_save(Operator, ExportHelper):
    """Save the ColorGD project (.colorgd): media paths, colour settings, grades, snapshots, export settings"""
    bl_idname = "colorgd.project_save"
    bl_label = "Save Project"
    filename_ext = pm.EXT
    filter_glob: StringProperty(default="*" + pm.EXT, options={"HIDDEN"})
    save_as: bpy.props.BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        st = runtime.scene_state(context)
        if st.project_path and not self.save_as:
            self.filepath = st.project_path
            return self.execute(context)
        self.filepath = (st.project_name or "Untitled") + pm.EXT
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        st = runtime.scene_state(context)
        if not st.project_path or self.save_as:
            st.project_name = os.path.splitext(os.path.basename(self.filepath))[0]
        try:
            path = pm.save_project(self.filepath, collect_project(st))
        except OSError as exc:
            self.report({"ERROR"}, "Cannot save project: %s" % exc)
            return {"CANCELLED"}
        st.project_path = path
        recent().add(path)
        runtime.notify("Project saved: %s" % os.path.basename(path), "SUCCESS")
        return {"FINISHED"}


class COLORGD_OT_project_open(Operator, ImportHelper):
    """Open a ColorGD project (.colorgd). Missing media is searched next to the project and can be relinked"""
    bl_idname = "colorgd.project_open"
    bl_label = "Open Project"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = pm.EXT
    filter_glob: StringProperty(default="*" + pm.EXT, options={"HIDDEN"})

    def execute(self, context):
        return open_project(self, context, self.filepath)


def open_project(op, context, path):
    try:
        data = pm.load_project(path)
    except (ValueError, OSError) as exc:
        op.report({"ERROR"}, str(exc))
        return {"CANCELLED"}
    missing = apply_project(context, data, path)
    recent().add(path)
    if missing:
        op.report({"WARNING"}, "%d media file(s) missing - use Relink" % len(missing))
    runtime.notify("Opened %s" % os.path.basename(path))
    return {"FINISHED"}


class COLORGD_OT_project_open_recent(Operator):
    """Open a recent project"""
    bl_idname = "colorgd.project_open_recent"
    bl_label = "Open Recent Project"
    bl_options = {"REGISTER", "UNDO"}
    filepath: StringProperty()

    @classmethod
    def description(cls, context, props):
        return props.filepath

    def execute(self, context):
        if not os.path.isfile(self.filepath):
            self.report({"ERROR"}, "Project not found: %s" % self.filepath)
            return {"CANCELLED"}
        return open_project(self, context, self.filepath)


class COLORGD_OT_recent_clear(Operator):
    """Clear the recent projects list"""
    bl_idname = "colorgd.recent_clear"
    bl_label = "Clear Recent Projects"

    def execute(self, context):
        recent().clear()
        return {"FINISHED"}


class COLORGD_OT_relink_folder(Operator):
    """Search a folder (and its sub folders) for missing media files by name"""
    bl_idname = "colorgd.relink_folder"
    bl_label = "Relink Missing Media"
    bl_options = {"REGISTER", "UNDO"}
    directory: StringProperty(subtype="DIR_PATH")

    @classmethod
    def poll(cls, context):
        st = runtime.scene_state(context)
        return st is not None and any(it.missing for it in st.media)

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from ..utils.file_utils import find_file
        st = runtime.scene_state(context)
        found = 0
        for it in st.media:
            if not it.missing:
                continue
            cand = find_file(os.path.basename(it.filepath), [self.directory], max_depth=6)
            if cand:
                it.filepath = cand
                runtime.media().forget_error(it.uid)
                src = runtime.get_source(it)
                if src is not None:
                    fill_meta(it, src)
                    it.missing = False
                    found += 1
        left = sum(1 for it in st.media if it.missing)
        self.report({"INFO"}, "Relinked %d file(s), %d still missing" % (found, left))
        runtime.on_media_changed()
        return {"FINISHED"}


def autosave_recovery() -> None:
    """Write the recovery file (called by the runtime timer every 90 s while the studio is open)."""
    try:
        st = runtime.scene_state()
        if st is None or not len(st.media):
            return
        pm.write_recovery(recovery_path(), collect_project(st))
    except Exception:  # noqa: BLE001 - autosave must never interrupt the user
        log.exception("recovery autosave failed")


class COLORGD_OT_project_recover(Operator):
    """Restore the media pool and grades from the last automatic recovery save"""
    bl_idname = "colorgd.project_recover"
    bl_label = "Recover Last Session"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return os.path.isfile(recovery_path())

    @classmethod
    def description(cls, context, props):
        try:
            t = os.path.getmtime(recovery_path())
            return "Restore the automatic recovery save from %s" % time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
        except OSError:
            return "No recovery data"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event, message="Replace the current media pool with the recovery data?")

    def execute(self, context):
        data = pm.read_recovery(recovery_path())
        if not data:
            self.report({"ERROR"}, "Recovery file is not readable")
            return {"CANCELLED"}
        for m in data.get("media", []):
            m["missing"] = not os.path.isfile(m.get("path", ""))
        missing = apply_project(context, data, "")
        self.report({"INFO"}, "Recovered %d clip(s)%s" % (len(data.get("media", [])),
                                                         ", %d missing" % len(missing) if missing else ""))
        return {"FINISHED"}


class COLORGD_MT_recent_projects(bpy.types.Menu):
    bl_label = "Recent Projects"
    bl_idname = "COLORGD_MT_recent_projects"

    def draw(self, context):
        items = recent().items()
        if not items:
            self.layout.label(text="No recent projects")
        for p in items:
            self.layout.operator("colorgd.project_open_recent", text=os.path.basename(p),
                                 icon="FILE" if os.path.isfile(p) else "ERROR").filepath = p
        if items:
            self.layout.separator()
            self.layout.operator("colorgd.recent_clear", icon="X")


CLASSES = (COLORGD_OT_project_new, COLORGD_OT_project_save, COLORGD_OT_project_open, COLORGD_OT_project_open_recent,
           COLORGD_OT_recent_clear, COLORGD_OT_relink_folder, COLORGD_OT_project_recover, COLORGD_MT_recent_projects)
