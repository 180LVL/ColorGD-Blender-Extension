"""Tool tab: Shot Match, skin-tone qualifier presets."""
from __future__ import annotations

import json
import os

from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .. import runtime
from .. import grading
from ..core import cdl as cdlmod
from ..core import color_math as cm
from ..core import grade_schema as gs
from ..core import qc as qcmod
from ..core import shot_match as sm
from ..core.color_pipeline import render
from ..core.param_layout import PackContext, pack_grade
from ..props import dict_to_grade, grade_to_dict
from .common import frame_array, has_item, undo_push

MATCH_SIDE = 256


def clip_name(it) -> str:
    if getattr(it, "is_shot", False) and it.shot_name:
        return it.shot_name
    return os.path.basename(it.filepath) or it.uid

SKIN_HUE = cm.SKIN_HUE_DEG  # vectorscope skin line, ColorGD's YCbCr hue convention


def reference_item(st):
    if not st.match_ref_uid:
        return None
    for it in st.media:
        if it.uid == st.match_ref_uid:
            return it
    return None


def _renderer(arr, input_space, working):
    h, w = arr.shape[:2]

    def r(g):
        ctx = PackContext(input_space=input_space, working=working, output_space="SRGB", width=w, height=h)
        return render(arr, pack_grade(g, ctx), threads=2)
    return r


class COLORGD_OT_match_set_reference(Operator):
    """Use the active clip (with its grade, at its current frame) as the reference other shots are matched to"""
    bl_idname = "colorgd.match_set_reference"
    bl_label = "Set as Reference"
    bl_options = {"REGISTER", "UNDO"}
    clear: BoolProperty(default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        st = runtime.scene_state(context)
        if self.clear:
            st.match_ref_uid = ""
            runtime.notify("Match reference cleared")
        else:
            it = runtime.active_item(context)
            st.match_ref_uid = it.uid
            runtime.notify("Reference shot: %s" % clip_name(it))
        return {"FINISHED"}


class COLORGD_OT_shot_match(Operator):
    """Match the shot to the reference: solves per-channel Lift / Gamma / Gain (and saturation) on the real
    pipeline so shadows, midtones, highlights and colour balance line up with the reference shot"""
    bl_idname = "colorgd.shot_match"
    bl_label = "Match to Reference"
    bl_options = {"REGISTER"}
    all_clips: BoolProperty(name="All Clips", default=False, options={"SKIP_SAVE"},
                            description="Match every clip in the pool to the reference")

    @classmethod
    def poll(cls, context):
        if not has_item(context) or runtime.jobs().busy("match"):
            return False
        st = runtime.scene_state(context)
        return reference_item(st) is not None

    def execute(self, context):
        st = runtime.scene_state(context)
        ref = reference_item(st)
        rarr = frame_array(ref, MATCH_SIDE)
        if rarr is None:
            self.report({"ERROR"}, "Reference frame not available")
            return {"CANCELLED"}
        targets = list(st.media) if self.all_clips else [runtime.active_item(context)]
        targets = [t for t in targets if t.uid != ref.uid]
        if not targets:
            self.report({"WARNING"}, "The active clip is the reference; select another shot")
            return {"CANCELLED"}
        work_items = []
        for t in targets:
            arr = frame_array(t, MATCH_SIDE)
            if arr is None:
                continue
            work_items.append((t.uid, clip_name(t), arr, grade_to_dict(t.grade), t.input_space))
        if not work_items:
            self.report({"ERROR"}, "Frames not available")
            return {"CANCELLED"}
        working = st.working_space
        ref_grade, ref_space = grading.item_grade(ref, ref.current_frame), ref.input_space
        strength, sat = st.match_strength, st.match_saturation

        def work():
            ref_sig = sm.signature(_renderer(rarr, ref_space, working)(ref_grade))
            out = []
            for uid, name, arr, g, space in work_items:
                res = sm.match(_renderer(arr, space, working), g, ref_sig, iterations=5,
                               match_saturation=sat, strength=strength)
                out.append((uid, name, res))
            return out

        def done(results):
            undo_push("ColorGD Before Shot Match")  # so Ctrl+Z returns exactly to the unmatched grade
            s2 = runtime.scene_state()
            by_uid = {it.uid: it for it in s2.media}
            for uid, _name, res in results:
                it = by_uid.get(uid)
                if it is not None:
                    dict_to_grade(it.grade, res.grade)
            undo_push("ColorGD Shot Match")
            import bpy
            rows = []
            for _uid, name, res in results:
                rows.append(("Shot", name))
                rows.extend(sm.report(res))
            bpy.context.window_manager.colorgd.match_report = json.dumps(rows)
            if len(results) == 1:
                r = results[0][2]
                runtime.notify("Shot matched: difference %.3f -> %.3f" % (r.before, r.after))
            else:
                runtime.notify("%d shots matched to the reference" % len(results))

        runtime.jobs().submit("match", work, done)
        runtime.notify("Matching shot%s…" % ("s" if len(work_items) > 1 else ""))
        return {"FINISHED"}


class COLORGD_OT_qualifier_skin(Operator):
    """Set the HSL qualifier to skin tones (the vectorscope skin line)"""
    bl_idname = "colorgd.qualifier_skin"
    bl_label = "Skin Tone Qualifier"
    bl_options = {"REGISTER", "UNDO"}
    mode: EnumProperty(items=(
        ("ISOLATE", "Isolate Skin", "Select skin tones: qualifier corrections affect only skin"),
        ("PROTECT", "Protect Skin", "Select everything except skin: qualifier corrections leave skin untouched")),
        default="ISOLATE")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        g = runtime.active_item(context).grade
        g.qual_use_hue = g.qual_use_sat = g.qual_use_lum = True
        g.qual_hue_center, g.qual_hue_width, g.qual_hue_soft = SKIN_HUE, 34.0, 16.0
        g.qual_sat_center, g.qual_sat_width, g.qual_sat_soft = 0.28, 0.42, 0.14
        g.qual_lum_center, g.qual_lum_width, g.qual_lum_soft = 0.5, 0.86, 0.1
        g.qual_invert = self.mode == "PROTECT"
        g.stack_qualifier_enabled = True
        runtime.notify("Qualifier: %s (refine with Highlight on)" % ("skin isolated" if self.mode == "ISOLATE"
                                                                      else "skin protected"))
        return {"FINISHED"}


PRINTER_CHANNELS = (("R", "Red", ""), ("G", "Green", ""), ("B", "Blue", ""), ("M", "Master", ""),
                    ("C", "Cyan", "Cyan = less red"), ("MG", "Magenta", "Magenta = less green"),
                    ("Y", "Yellow", "Yellow = less blue"))
# channel -> (param, sign)
_PRINTER_TARGET = {"R": ("print_r", 1), "G": ("print_g", 1), "B": ("print_b", 1), "M": ("print_m", 1),
                   "C": ("print_r", -1), "MG": ("print_g", -1), "Y": ("print_b", -1)}


def printer_step(context) -> float:
    try:
        return float(runtime.scene_state(context).printer_step)
    except (AttributeError, ValueError):
        return 1.0


def bump_printer(item, channel: str, points: float) -> float:
    key, sign = _PRINTER_TARGET[channel]
    d = gs.param(key)
    v = max(d.min, min(d.max, float(getattr(item.grade, key)) + sign * points))
    setattr(item.grade, key, v)
    return v


class COLORGD_OT_printer_light(Operator):
    """Printer lights: film-lab exposure per colour in printer points (1 point = 1/12 stop, scene-linear).
Numpad in the studio: 7 / 8 / 9 = Red / Green / Blue up, 4 / 5 / 6 = down, + / - = Master"""
    bl_idname = "colorgd.printer_light"
    bl_label = "Printer Light"
    bl_options = {"REGISTER", "UNDO"}
    channel: EnumProperty(items=PRINTER_CHANNELS, default="M", options={"SKIP_SAVE"})
    direction: FloatProperty(default=1.0, options={"SKIP_SAVE"})
    reset: BoolProperty(default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return has_item(context)

    @classmethod
    def description(cls, context, props):
        if props.reset:
            return "Reset all printer lights to 0"
        lab = dict((k, l) for k, l, _d in PRINTER_CHANNELS)[props.channel]
        return "%s %s by the printer light step" % (lab, "up" if props.direction > 0 else "down")

    def execute(self, context):
        item = runtime.active_item(context)
        if self.reset:
            for c in "rgbm":
                setattr(item.grade, "print_" + c, 0.0)
            runtime.notify("Printer lights reset")
            return {"FINISHED"}
        bump_printer(item, self.channel, printer_step(context) * (1.0 if self.direction >= 0 else -1.0))
        g = item.grade
        runtime.notify("Printer lights  R %+g  G %+g  B %+g  M %+g" % (g.print_r, g.print_g, g.print_b, g.print_m))
        return {"FINISHED"}


def _apply_cdl(item, c: cdlmod.CDL) -> None:
    for k, v in c.to_params().items():
        d = gs.param(k)
        setattr(item.grade, k, max(d.min, min(d.max, v)))


def _report_rows(rows) -> str:
    return json.dumps([list(r) for r in rows])


class COLORGD_OT_cdl_import(Operator, ImportHelper):
    """Import an ASC CDL (.cdl / .cc / .ccc). Entries whose id matches a clip name go to that clip;
otherwise the first entry goes to the active clip"""
    bl_idname = "colorgd.cdl_import"
    bl_label = "Import CDL"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".cdl"
    filter_glob: StringProperty(default="*.cdl;*.cc;*.ccc;*.xml", options={"HIDDEN"})
    match_ids: BoolProperty(name="Match Entries to Clips", default=True,
                            description="Apply each entry to the clip whose file name equals the entry id")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        try:
            entries = cdlmod.load(self.filepath)
        except cdlmod.CDLError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        st = runtime.scene_state(context)
        done = []
        if self.match_ids and any(e.id for e in entries):
            by_id = {}
            for it in st.media:
                by_id.setdefault(cdlmod.safe_id(clip_name(it)).lower(), it)
                by_id.setdefault(os.path.splitext(clip_name(it))[0].lower(), it)
            for e in entries:
                it = by_id.get(e.id.lower()) if e.id else None
                if it is not None:
                    _apply_cdl(it, e)
                    done.append(clip_name(it))
        if not done:
            item = runtime.active_item(context)
            _apply_cdl(item, entries[0])
            done.append(clip_name(item))
        rows = [("File", os.path.basename(self.filepath)), ("Entries", str(len(entries))),
                ("Applied to", ", ".join(done))]
        context.window_manager.colorgd.cdl_report = _report_rows(rows)
        runtime.notify("CDL applied to %d clip%s" % (len(done), "" if len(done) == 1 else "s"))
        return {"FINISHED"}


class COLORGD_OT_cdl_export(Operator, ExportHelper):
    """Export the ASC CDL node (Slope / Offset / Power / Saturation) for set, VFX or another grading system"""
    bl_idname = "colorgd.cdl_export"
    bl_label = "Export CDL"
    filename_ext = ".cdl"
    filter_glob: StringProperty(default="*.cdl;*.cc;*.ccc", options={"HIDDEN"})
    all_clips: BoolProperty(name="All Clips", default=False,
                            description="One entry per clip (id = clip file name); .cc holds only the active clip")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    fmt: EnumProperty(name="Format", default="CDL", items=(
        ("CDL", ".cdl", "ColorDecisionList"), ("CC", ".cc", "Single ColorCorrection (active clip)"),
        ("CCC", ".ccc", "ColorCorrectionCollection")))

    def _ext(self):
        return {"CDL": ".cdl", "CC": ".cc", "CCC": ".ccc"}[self.fmt]

    def invoke(self, context, event):
        item = runtime.active_item(context)
        self.fmt = runtime.scene_state(context).cdl_format
        self.filepath = cdlmod.safe_id(clip_name(item)) + self._ext()
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def check(self, context):
        root, ext = os.path.splitext(self.filepath)
        if ext.lower() != self._ext():
            self.filepath = root + self._ext()
            return True
        return False

    def draw(self, context):
        self.layout.prop(self, "fmt")
        self.layout.prop(self, "all_clips")
        self.layout.label(text="Values are in the %s grading space" % runtime.scene_state(context).working_space,
                          icon="INFO")

    def execute(self, context):
        st = runtime.scene_state(context)
        fmt = self.fmt
        st.cdl_format = fmt
        items = list(st.media) if (self.all_clips and fmt != "CC") else [runtime.active_item(context)]
        entries = []
        for it in items:
            c = cdlmod.CDL.from_params(grade_to_dict(it.grade)["params"], id=cdlmod.safe_id(clip_name(it)))
            c.description = ["ColorGD", "Grading space: %s" % st.working_space]
            entries.append(c)
        path = self.filepath
        ext = self._ext()
        if not path.lower().endswith(ext):
            path = os.path.splitext(path)[0] + ext
        try:
            cdlmod.save(path, entries, fmt)
        except (OSError, cdlmod.CDLError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if all(e.is_identity() for e in entries):
            self.report({"WARNING"}, "The CDL node is neutral; use 'Primaries to CDL' first to carry the grade")
        context.window_manager.colorgd.cdl_report = _report_rows(
            [("Written", os.path.basename(path)), ("Entries", str(len(entries)))])
        runtime.notify("CDL written: %s" % os.path.basename(path))
        return {"FINISHED"}


class COLORGD_OT_cdl_from_primaries(Operator):
    """Convert Lift / Gamma / Gain / Offset / Contrast / Saturation into the closest ASC CDL.
The primaries are reset so the picture stays the same; the remaining difference is reported"""
    bl_idname = "colorgd.cdl_from_primaries"
    bl_label = "Primaries to CDL"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        item = runtime.active_item(context)
        res = cdlmod.fit_from_primaries(grade_to_dict(item.grade))
        _apply_cdl(item, res.cdl)
        for k in cdlmod.FIT_KEYS:
            setattr(item.grade, k, gs.param(k).default)
        exact = res.rms < 0.002
        rows = [("Converted", clip_name(item)),
                ("Remaining error", "%.4f RMS, %.4f max%s" % (res.rms, res.max_err, "" if exact else " (approximate)"))]
        context.window_manager.colorgd.cdl_report = _report_rows(rows)
        runtime.notify("Primaries moved into the CDL (error %.4f)" % res.rms)
        return {"FINISHED"}


class COLORGD_OT_qc_check(Operator):
    """Delivery QC of the current frame: legal range (EBU R103 or strict), blown highlights, crushed blacks,
neutral balance and peak chroma, measured on the graded output before it is clipped for the file"""
    bl_idname = "colorgd.qc_check"
    bl_label = "Check Frame"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return has_item(context) and not runtime.jobs().busy("qc")

    def execute(self, context):
        st = runtime.scene_state(context)
        item = runtime.active_item(context)
        arr = frame_array(item, 1920)
        if arr is None:
            self.report({"ERROR"}, "Frame not available")
            return {"CANCELLED"}
        if arr.dtype.kind != "f":
            from ..utils.imageops import to_float
            arr = to_float(arr[..., :3] if arr.ndim == 3 and arr.shape[2] == 4 else arr)
        out_space = grading.export_output_space(st.export, item.kind, input_space=item.input_space)
        h, w = arr.shape[:2]
        pk = grading.pack_item(st, item, grading.item_grade(item, item.current_frame), out_space, w, h)
        standard, frame, name = st.qc_legal, item.current_frame, clip_name(item)

        def work():
            return qcmod.check(render(arr[..., :3], pk, frame, threads=0), standard)

        def done(res):
            import bpy
            rows = [("Shot", "%s  (frame %d, %s)" % (name, frame + 1, out_space), "OK")] + qcmod.report(res)
            bpy.context.window_manager.colorgd.qc_report = json.dumps([list(r) for r in rows])
            runtime.notify("QC %s: %s" % (name, "PASS" if res.passed else "FAIL"))
            runtime.request_redraw()

        runtime.jobs().submit("qc", work, done)
        runtime.notify("Checking frame…")
        return {"FINISHED"}


CLASSES = (COLORGD_OT_match_set_reference, COLORGD_OT_shot_match, COLORGD_OT_qualifier_skin,
           COLORGD_OT_printer_light, COLORGD_OT_cdl_import, COLORGD_OT_cdl_export, COLORGD_OT_cdl_from_primaries,
           COLORGD_OT_qc_check)
