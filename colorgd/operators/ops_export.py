"""Export operators: graded stills, graded videos (with progress / cancel), LUT export, history."""
from __future__ import annotations

import copy
import os
import time

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper

from .. import grading, runtime
from ..core import color_pipeline as cpu
from ..core.lut_engine import identity_lattice, write_cube
from ..media import video_io as ff
from ..media.export_manager import VideoExportJob, export_image
from ..media.image_io import IMAGE_FORMATS
from ..utils.file_utils import safe_filename, unique_path
from .common import has_item
from .ops_media import open_folder

SPATIAL_OFF = {"midtone_detail": 0.0, "sharpen_enabled": False, "softness_enabled": False, "glow_enabled": False,
               "bloom_enabled": False, "halation_enabled": False, "vignette_enabled": False, "grain_enabled": False,
               "qual_blur": 0.0, "qual_denoise": 0.0}


def _expand_name(pattern: str, item, st) -> str:
    base = os.path.splitext(os.path.basename(item.filepath))[0]
    preset = ""
    if st.active_preset:
        p = runtime.presets().get(st.active_preset)
        preset = p.name if p else ""
    name = (pattern or "{name}_graded").replace("{name}", base).replace("{preset}", preset or "grade")
    name = name.replace("{date}", time.strftime("%Y%m%d")).replace("{time}", time.strftime("%H%M%S"))
    return safe_filename(name, base + "_graded")


def output_dir(settings) -> str:
    d = bpy.path.abspath(settings.directory or "//")
    if not d or d.startswith("//"):
        # unsaved .blend: next to the source media is not allowed to overwrite anything, but use home as base
        d = os.path.join(os.path.expanduser("~"), "ColorGD_Export")
    os.makedirs(d, exist_ok=True)
    return d


def _add_history(st, path, kind, info):
    h = st.export_history.add()
    h.path, h.kind, h.time, h.info = path, kind, time.strftime("%Y-%m-%d %H:%M"), info
    while len(st.export_history) > 30:
        st.export_history.remove(0)


def _engine_for(settings):
    if settings.engine == "CPU":
        return None
    eng = runtime.engine()
    if settings.engine == "AUTO" and not eng.use_gpu:
        return None
    return eng.gpu if eng.gpu.ensure() else None


def _framing(settings, w, h):
    """core.framing.Framing for the export resolution settings and a w x h source."""
    from ..core import framing as fr
    return fr.resolve(settings.resolution_mode, w, h, settings.resolution_percent,
                      (settings.width, settings.height), settings.resolution_fit)


def _out_size(settings, w, h):
    return _framing(settings, w, h).size


def hdr_master_display(s) -> str:
    """x265 master-display string from the export settings ('' = not written)."""
    from ..core import hdr_metadata as hm
    if s.hdr_mastering == "NONE":
        return ""
    if s.hdr_mastering == "CUSTOM":
        return hm.master_display_x265(s.hdr_master_primaries, s.hdr_master_max, s.hdr_master_min)
    _label, prim, mx, mn, _d = hm.MASTERING_PRESETS[s.hdr_mastering]
    return hm.master_display_x265(prim, mx, mn)


class COLORGD_OT_export_image(Operator):
    """Export the graded current frame (full resolution) as PNG / JPEG / TIFF / EXR"""
    bl_idname = "colorgd.export_image"
    bl_label = "Export Still"
    bl_options = {"REGISTER"}
    all_clips: BoolProperty(name="All Still Images", default=False,
                            description="Export every still image in the media pool with its own grade")

    @classmethod
    def poll(cls, context):
        return has_item(context) and not context.window_manager.colorgd.export_running

    def execute(self, context):
        st = runtime.scene_state(context)
        s = st.export
        items = [it for it in st.media if it.kind != "VIDEO"] if self.all_clips else [runtime.active_item(context)]
        if not items:
            self.report({"WARNING"}, "No still images in the pool")
            return {"CANCELLED"}
        gpu_engine = _engine_for(s)
        out_paths = []
        wm = context.window_manager
        wm.progress_begin(0, len(items))
        try:
            for n, item in enumerate(items):
                src = runtime.get_source(item)
                if src is None:
                    self.report({"ERROR"}, "%s: %s" % (item.filepath, runtime.media().error(item.uid)))
                    continue
                arr = src.full_frame(item.current_frame)
                h, w = arr.shape[:2]
                fr = _framing(s, w, h) if s.resolution_mode != "SOURCE" else None
                ow, oh = fr.size if fr is not None else (w, h)
                cw, ch = (fr.content_w, fr.content_h) if fr is not None else (w, h)
                if fr is not None:
                    from ..core.framing import crop_array
                    arr = crop_array(arr, fr)
                if (arr.shape[1], arr.shape[0]) != (cw, ch):
                    from ..utils.imageops import resize
                    arr = resize(arr, cw, ch)
                fmt = s.image_format
                bits = int(s.image_bits)
                if fmt in ("JPEG",):
                    bits = 8
                elif fmt == "OPEN_EXR":
                    bits = 32 if bits == 32 else 16
                elif bits == 32:
                    bits = 16
                out_space = grading.export_output_space(s, item.kind, fmt)
                pk = grading.pack_item(st, item, grading.item_grade(item, item.current_frame), out_space, cw, ch)
                name = _expand_name(s.filename, item, st)
                if item.kind == "VIDEO":
                    name += "_f%05d" % item.current_frame
                path = unique_path(os.path.join(output_dir(s), name + IMAGE_FORMATS[fmt][1]))
                t0 = time.perf_counter()
                path = export_image(arr, pk, path, fmt, bits, s.jpeg_quality, s.exr_codec,
                                    sources=(bpy.path.abspath(item.filepath),), frame=item.current_frame,
                                    gpu_engine=gpu_engine, framing=fr)
                dt = time.perf_counter() - t0
                _add_history(st, path, "IMAGE", "%dx%d %s %d-bit, %s, %.2fs" % (ow, oh, fmt, bits,
                                                                              "GPU" if gpu_engine else "CPU", dt))
                out_paths.append(path)
                wm.progress_update(n + 1)
        except Exception as exc:  # noqa: BLE001 - reported to the user
            self.report({"ERROR"}, "Export failed: %s" % exc)
            return {"CANCELLED"}
        finally:
            wm.progress_end()
        if not out_paths:
            return {"CANCELLED"}
        msg = "Exported %s" % (out_paths[0] if len(out_paths) == 1 else "%d images" % len(out_paths))
        self.report({"INFO"}, msg)
        runtime.notify(msg, "SUCCESS")
        if s.open_folder:
            open_folder(os.path.dirname(out_paths[0]), out_paths[0])
        return {"FINISHED"}


class COLORGD_OT_export_frame_as_image(Operator):
    """Export the current video frame as a graded still"""
    bl_idname = "colorgd.export_frame"
    bl_label = "Export Current Frame"

    @classmethod
    def poll(cls, context):
        return COLORGD_OT_export_image.poll(context)

    def execute(self, context):
        return bpy.ops.colorgd.export_image(all_clips=False)


class COLORGD_OT_export_video(Operator):
    """Export the graded clip as a video file (MP4 / MOV) with the original audio. Esc cancels"""
    bl_idname = "colorgd.export_video"
    bl_label = "Export Video"
    bl_options = {"REGISTER"}

    _timer = None
    _job = None

    @classmethod
    def poll(cls, context):
        it = runtime.active_item(context)
        return it is not None and it.kind == "VIDEO" and not context.window_manager.colorgd.export_running

    def invoke(self, context, event):
        return self.execute(context)

    def execute(self, context):
        if not ff.available():
            self.report({"ERROR"}, ff.INSTALL_HELP)
            return {"CANCELLED"}
        st = runtime.scene_state(context)
        s = st.export
        item = runtime.active_item(context)
        src = runtime.get_source(item)
        if src is None:
            self.report({"ERROR"}, runtime.media().error(item.uid) or "Cannot open video")
            return {"CANCELLED"}
        codec = s.video_codec
        label, enc, containers, fmts, _extra = ff.VIDEO_CODECS[codec]
        if enc not in ff.encoders():
            if ff.BACKEND == "BLENDER":
                self.report({"ERROR"}, "This Blender cannot write %s video (H.265 needs Blender 4.4, ProRes 4.5)" % label)
            else:
                self.report({"ERROR"}, "No '%s' video encoder found (needed for %s)" % (enc, label))
            return {"CANCELLED"}
        container = s.video_container if s.video_container in containers else containers[0]
        if container != s.video_container:
            self.report({"WARNING"}, "%s requires %s - using .%s" % (label, container, container.lower()))
        ext = ".mp4" if container == "MP4" else ".mov"
        conform = s.conform_shots and any(it.is_shot and it.filepath == item.filepath for it in st.media)
        if conform:
            start, end = 0, item.frame_count - 1
        elif item.is_shot:
            start, end = item.range_in, item.range_out
        else:
            start, end = (item.range_in, item.range_out) if s.use_range else (0, item.frame_count - 1)
        end = min(max(start, end), item.frame_count - 1)
        fr = _framing(s, item.width, item.height)
        w, h = fr.size
        cw, ch = fr.content_w, fr.content_h
        out_space = grading.export_output_space(s, "VIDEO", input_space=item.input_space)
        tags = ff.color_tags(out_space)
        if tags is None:
            if ff.BACKEND == "BLENDER":
                self.report({"ERROR"}, "This edition writes SDR video (sRGB, Rec.709, Gamma 2.2); %s video needs "
                                       "the full edition from GitHub - or export EXR" % out_space)
            else:
                self.report({"ERROR"}, "Video cannot carry the %s output space - choose an SDR/HDR video space or "
                                       "export EXR" % out_space)
            return {"CANCELLED"}
        hdr = out_space in ("REC2100_PQ", "REC2100_HLG")
        bits = int(s.video_bits)
        if hdr:
            if 10 not in fmts:
                self.report({"ERROR"}, "%s is 8-bit only; HDR needs 10 bit (use H.265, ProRes or H.264 10-bit)" % label)
                return {"CANCELLED"}
            if bits < 10:
                bits = 10
                self.report({"WARNING"}, "HDR export: using 10-bit")
        pk = grading.pack_item(st, item, grading.item_grade(item), out_space, cw, ch)
        pk_fn = None
        if conform:
            segs = [grading.item_segment(it) for it in st.media if it.is_shot and it.filepath == item.filepath]
            pk_fn = grading.make_frame_packer(sorted(segs, key=lambda sg: sg[0]), item.input_space, st.working_space,
                                              out_space, cw, ch, st.keyframe_ease)
        elif grading.is_animated(item):
            pk_fn = grading.make_frame_packer([grading.item_segment(item)], item.input_space, st.working_space,
                                              out_space, cw, ch, st.keyframe_ease)
        if conform:
            tnr_fn = grading.make_tnr_fn(sorted(segs, key=lambda sg: sg[0]), st.keyframe_ease)
        else:
            tnr_fn = grading.make_tnr_fn([grading.item_segment(item)], st.keyframe_ease)
        path = unique_path(os.path.join(output_dir(s), _expand_name(s.filename, item, st) + ext))
        audio_mode = s.audio_mode
        if audio_mode == "PCM" and container != "MOV":
            audio_mode = "AAC"
        if audio_mode == "COPY" and container == "MP4" and item.audio_codec not in ("aac", "mp3", "ac3", "eac3", "alac", "opus"):
            audio_mode = "AAC"
        fps = item.fps_text or ("%.3f" % item.fps)
        settings = ff.EncodeSettings(
            path=path, width=cw, height=ch, fps_text=fps, codec=codec, bit_depth=bits,
            pad_to=(w, h, fr.pad[0], fr.pad[1]) if fr.pad else (),
            rate_mode=s.rate_mode, crf=s.crf, bitrate_mbps=s.bitrate,
            output_fps=s.fps_custom if s.fps_mode == "CUSTOM" else "",
            audio_source=bpy.path.abspath(item.filepath) if item.has_audio else "", audio_mode=audio_mode,
            audio_bitrate_k=s.audio_bitrate, audio_start=start / max(item.fps, 1e-6),
            audio_duration=(end - start + 1) / max(item.fps, 1e-6),
            color_tag=tags[0], color_primaries=tags[1], color_trc=tags[2], hdr=hdr)
        measure = False
        if out_space == "REC2100_PQ":
            if codec == "H265":
                settings.master_display = hdr_master_display(s)
                if s.hdr_light_level == "MANUAL":
                    settings.max_cll = s.hdr_max_cll
                    settings.max_fall = min(s.hdr_max_fall, s.hdr_max_cll)
                measure = s.hdr_light_level == "AUTO"
            elif s.hdr_mastering != "NONE" or s.hdr_light_level != "NONE":
                self.report({"WARNING"}, "HDR10 metadata (mastering display, MaxCLL) is only written with H.265; "
                                         "%s gets the colour tags only" % label)
        runtime.stop_playback()
        try:
            job = VideoExportJob(src, pk, settings, start, end, gpu_engine=_engine_for(s), measure_levels=measure,
                                 crop=fr.crop, pk_fn=pk_fn, tnr_fn=tnr_fn)
            job.start()
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, "Cannot start export: %s" % exc)
            return {"CANCELLED"}
        if out_space == "LINEAR":
            self.report({"WARNING"}, "Linear video is unusual; most players will show it wrongly")
        self._job = job
        runtime.export_job = job
        wm = context.window_manager
        wm.colorgd.export_running = True
        wm.colorgd.export_progress = 0.0
        wm.colorgd.export_status = "Exporting %s (%s)…" % (os.path.basename(path), job.engine_label)
        self._timer = wm.event_timer_add(0.05, window=context.window)
        wm.modal_handler_add(self)
        self._meta = (path, "%dx%d %s %s-bit, frames %d-%d" % (w, h, label, s.video_bits, start, end))
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        job = self._job
        wm = context.window_manager
        if event.type == "ESC" and event.value == "PRESS":
            job.cancel()
        elif event.type != "TIMER":
            return {"PASS_THROUGH"}
        if wm.colorgd.export_running and runtime.export_job is None:  # cancel button
            job.cancel()
        state = job.tick(0.04)
        wm.colorgd.export_progress = job.progress * 100.0
        if state == job.RUNNING:
            eta = job.eta
            if job.phase == "ANALYSE":
                wm.colorgd.export_status = "Measuring HDR light levels %d / %d (%s) - ETA %ds" % (
                    job.analysed, job.total, job.engine_label, int(eta))
            else:
                wm.colorgd.export_status = "Exporting %d / %d frames (%s) - ETA %ds" % (job.written, job.total,
                                                                                    job.engine_label, int(eta))
            runtime.request_redraw()
            return {"PASS_THROUGH"}
        return self._finish(context, state)

    def _finish(self, context, state):
        wm = context.window_manager
        wm.event_timer_remove(self._timer)
        wm.colorgd.export_running = False
        runtime.export_job = None
        job = self._job
        st = runtime.scene_state(context)
        path, info = self._meta
        if state == job.DONE:
            dt = job.t_end - job.t0
            if job.settings.max_cll >= 0:
                info += ", MaxCLL %d / MaxFALL %d" % (job.settings.max_cll, job.settings.max_fall)
            _add_history(st, path, "VIDEO", "%s, %s, %.1fs (%.1f fps)" % (info, job.engine_label, dt, job.total / max(dt, 1e-6)))
            wm.colorgd.export_status = "Finished: %s" % os.path.basename(path)
            runtime.notify("Video exported: %s" % path, "SUCCESS")
            self.report({"INFO"}, "Exported %s" % path)
            if st.export.open_folder:
                open_folder(os.path.dirname(path), path)
            res = {"FINISHED"}
        elif state == job.CANCELLED:
            wm.colorgd.export_status = "Export cancelled (partial file removed)"
            runtime.notify("Export cancelled", "WARNING")
            res = {"CANCELLED"}
        else:
            wm.colorgd.export_status = "Export failed: %s" % job.error
            self.report({"ERROR"}, "Export failed: %s" % job.error)
            runtime.notify("Export failed", "ERROR")
            res = {"CANCELLED"}
        runtime.request_redraw()
        return res


class COLORGD_OT_export_cancel(Operator):
    """Cancel the running export"""
    bl_idname = "colorgd.export_cancel"
    bl_label = "Cancel Export"

    @classmethod
    def poll(cls, context):
        return context.window_manager.colorgd.export_running

    def execute(self, context):
        job = runtime.export_job
        if job is not None:
            job.cancel()
        runtime.export_job = None
        return {"FINISHED"}


def bake_lut(grade, input_space, working, output_space, size=33) -> np.ndarray:
    g = copy.deepcopy(grade)
    g["params"].update(SPATIAL_OFF)
    lat = identity_lattice(size)  # [b, g, r] order
    img = lat.reshape(size * size, size, 3)
    pk = grading.pack(g, input_space, working, output_space, size, size * size)
    out = cpu.render(img, pk, 0, threads=1)
    return np.clip(out.reshape(size, size, size, 3), 0.0, 1.0)


class COLORGD_OT_export_lut(Operator, ExportHelper):
    """Export the grade as a 3D .cube LUT (spatial effects such as grain, blur, glow,
vignette and qualifier blur cannot be stored in a LUT and are left out)"""
    bl_idname = "colorgd.export_lut"
    bl_label = "Export Grade as LUT"
    filename_ext = ".cube"
    filter_glob: StringProperty(default="*.cube", options={"HIDDEN"})
    size: EnumProperty(name="Size", default="33", items=(("17", "17", ""), ("33", "33", ""), ("65", "65", "")))

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def invoke(self, context, event):
        item = runtime.active_item(context)
        self.filepath = safe_filename(os.path.splitext(os.path.basename(item.filepath))[0] + "_grade") + ".cube"
        return ExportHelper.invoke(self, context, event)

    def draw(self, context):
        item = runtime.active_item(context)
        self.layout.prop(self, "size")
        col = self.layout.column(align=True)
        col.label(text="Input: %s" % item.input_space, icon="IMPORT")
        out = grading.export_output_space(runtime.scene_state(context).export, item.kind)
        col.label(text="Output: %s" % out, icon="EXPORT")
        col.label(text="Spatial effects are not included", icon="INFO")

    def execute(self, context):
        st = runtime.scene_state(context)
        item = runtime.active_item(context)
        out = grading.export_output_space(st.export, item.kind)
        if out in ("LINEAR", "ACESCG"):
            self.report({"WARNING"}, "Linear output does not fit a 0-1 LUT; using sRGB")
            out = "SRGB"
        table = bake_lut(grading.item_grade(item), item.input_space, st.working_space, out, int(self.size))
        try:
            write_cube(self.filepath, table, title="ColorGD %s" % os.path.basename(item.filepath))
        except OSError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        _add_history(st, self.filepath, "LUT", "%s^3, %s -> %s" % (self.size, item.input_space, out))
        self.report({"INFO"}, "LUT written: %s" % self.filepath)
        return {"FINISHED"}


class COLORGD_OT_open_export_folder(Operator):
    """Open the export folder"""
    bl_idname = "colorgd.open_export_folder"
    bl_label = "Open Export Folder"
    path: StringProperty(default="")

    def execute(self, context):
        if self.path:
            open_folder(os.path.dirname(self.path), self.path)
        else:
            open_folder(output_dir(runtime.scene_state(context).export))
        return {"FINISHED"}


class COLORGD_OT_export_history_clear(Operator):
    """Clear the export history list"""
    bl_idname = "colorgd.export_history_clear"
    bl_label = "Clear History"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        runtime.scene_state(context).export_history.clear()
        return {"FINISHED"}


CLASSES = (COLORGD_OT_export_image, COLORGD_OT_export_frame_as_image, COLORGD_OT_export_video,
           COLORGD_OT_export_cancel, COLORGD_OT_export_lut, COLORGD_OT_open_export_folder,
           COLORGD_OT_export_history_clear)
