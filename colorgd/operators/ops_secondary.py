"""Power windows (and tracking), grade keyframes, scene cut detection (shots), colour chart calibration."""
from __future__ import annotations

import json
import os
import uuid

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, IntProperty
from bpy.types import Operator

from .. import grading, runtime
from ..core import animation as anim
from ..core import color_chart as cc
from ..core import grade_schema as gs
from ..core import scene_detect as sd
from ..core import tracker as tk
from ..core.color_pipeline import render
from ..core.param_layout import neutral_grade, window_points
from ..props import dict_to_grade, grade_to_dict
from ..utils.concurrency import Event
from .common import frame_array, has_item, undo_push

TRACK_SIDE = 640
DETECT_SIDE = 160
_track_cancel = Event()


def _video_item(context):
    it = runtime.active_item(context)
    return it if it is not None and it.kind == "VIDEO" else None


# ---------------------------------------------------------------------------
# power windows
# ---------------------------------------------------------------------------
class COLORGD_OT_window_add(Operator):
    """Turn on the next free power window (or the one given) and make it the active window"""
    bl_idname = "colorgd.window_add"
    bl_label = "Add Window"
    bl_options = {"REGISTER", "UNDO"}
    shape: EnumProperty(items=gs.WINDOW_SHAPES, default="ELLIPSE")

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        st = runtime.scene_state(context)
        g = runtime.active_item(context).grade
        free = [i for i in range(1, gs.N_WINDOWS + 1) if not getattr(g, "win%d_enabled" % i)]
        if not free:
            self.report({"WARNING"}, "All %d windows are in use" % gs.N_WINDOWS)
            return {"CANCELLED"}
        i = free[0]
        k = "win%d_" % i
        for d in gs.params_in_group("window%d" % i):
            setattr(g, d.key, d.default)
        setattr(g, k + "enabled", True)
        setattr(g, k + "shape", self.shape)
        setattr(g, k + "exposure", 0.3)   # visible start: +1/3 stop inside
        st.window_active = i
        st.window_overlay = True
        st.window_draw = self.shape == "POLYGON"
        runtime.notify("Window %d added%s" % (i, ": click points in the viewer, right-click to finish"
                                                if self.shape == "POLYGON" else ""))
        return {"FINISHED"}


class COLORGD_OT_window_select(Operator):
    """Make this the active window (its handles show in the viewer and its settings below)"""
    bl_idname = "colorgd.window_select"
    bl_label = "Select Window"
    index: IntProperty(default=1, min=1, max=gs.N_WINDOWS)

    def execute(self, context):
        st = runtime.scene_state(context)
        st.window_active = self.index
        st.window_overlay = True
        st.window_draw = False
        return {"FINISHED"}


class COLORGD_OT_window_remove(Operator):
    """Turn off the window, reset its settings and delete its track"""
    bl_idname = "colorgd.window_remove"
    bl_label = "Remove Window"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(default=1, min=1, max=gs.N_WINDOWS)

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        item = runtime.active_item(context)
        for d in gs.params_in_group("window%d" % self.index):
            setattr(item.grade, d.key, d.default)
        tr = grading.item_tracks(item)
        tr.pop(self.index, None)
        item.tracks = anim.dump_tracks(tr)
        runtime.scene_state(context).window_draw = False
        return {"FINISHED"}


class COLORGD_OT_window_to_polygon(Operator):
    """Turn the circle / rectangle into a free shape with the same outline (then perspective tracking can
bend it, and its points can be moved one by one)"""
    bl_idname = "colorgd.window_to_polygon"
    bl_label = "Convert to Free Shape"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(default=1, min=1, max=gs.N_WINDOWS)

    @classmethod
    def poll(cls, context):
        it = runtime.active_item(context)
        if it is None:
            return False
        i = runtime.scene_state(context).window_active
        return getattr(it.grade, "win%d_shape" % i) in ("ELLIPSE", "RECT")

    def execute(self, context):
        import math
        item = runtime.active_item(context)
        g = item.grade
        k = "win%d_" % self.index
        asp = item.width / max(1, item.height)
        cx, cy = float(getattr(g, k + "x")), float(getattr(g, k + "y"))
        hw, hh = float(getattr(g, k + "w")) * 0.5 * asp, float(getattr(g, k + "h")) * 0.5
        rot = math.radians(float(getattr(g, k + "rot")))
        if getattr(g, k + "shape") == "ELLIPSE":
            loc = [(hw * math.cos(t), hh * math.sin(t)) for t in (2 * math.pi * n / gs.WINDOW_MAX_POINTS
                                                                 for n in range(gs.WINDOW_MAX_POINTS))]
        else:
            loc = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        cr, sr = math.cos(rot), math.sin(rot)
        pts = [[round(cx + (x * cr - y * sr) / asp, 6), round(cy + x * sr + y * cr, 6)] for x, y in loc]
        setattr(g, k + "points", json.dumps(pts))
        setattr(g, k + "shape", "POLYGON")
        # free-shape softness is a distance; keep the edge about as soft as before
        setattr(g, k + "soft", min(1.0, float(getattr(g, k + "soft")) * min(hw, hh) * 10.0))
        return {"FINISHED"}


class COLORGD_OT_window_points_clear(Operator):
    """Delete all points of the free shape (draw a new one)"""
    bl_idname = "colorgd.window_points_clear"
    bl_label = "Clear Shape"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(default=1, min=1, max=gs.N_WINDOWS)

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        setattr(runtime.active_item(context).grade, "win%d_points" % self.index, "")
        runtime.scene_state(context).window_draw = True
        return {"FINISHED"}


def add_window_point(item, index: int, u: float, v: float) -> int:
    key = "win%d_points" % index
    pts = window_points(getattr(item.grade, key))
    if len(pts) >= gs.WINDOW_MAX_POINTS:
        return len(pts)
    tr = grading.item_tracks(item).get(index)
    if tr:
        g = item.grade
        u, v = anim.untrack_point(anim.track_sample(tr, item.current_frame),
                                  (float(getattr(g, "win%d_x" % index)), float(getattr(g, "win%d_y" % index))),
                                  tr.aspect, u, v)
    pts.append((round(u, 5), round(v, 5)))
    setattr(item.grade, key, json.dumps([list(p) for p in pts]))
    if not tr:  # the centre follows the shape (tracking starts there); a tracked window keeps its pivot
        a = np.array(pts)
        setattr(item.grade, "win%d_x" % index, float(a[:, 0].mean()))
        setattr(item.grade, "win%d_y" % index, float(a[:, 1].mean()))
    return len(pts)


# ---------------------------------------------------------------------------
# tracking
# ---------------------------------------------------------------------------
class COLORGD_OT_window_track(Operator):
    """Track the window through the clip: it follows the object under its centre
(forward to the end of the clip / shot, or backward to its start)"""
    bl_idname = "colorgd.window_track"
    bl_label = "Track Window"
    bl_options = {"REGISTER"}
    index: IntProperty(default=1, min=1, max=gs.N_WINDOWS)
    backward: BoolProperty(default=False)

    @classmethod
    def poll(cls, context):
        return _video_item(context) is not None and not runtime.jobs().busy("track")

    def execute(self, context):
        item = _video_item(context)
        src = runtime.get_source(item)
        if src is None:
            self.report({"ERROR"}, "Cannot open the video")
            return {"CANCELLED"}
        runtime.stop_playback()
        st = runtime.scene_state(context)
        mode = st.track_mode
        i = self.index
        p = grading.item_grade(item)["params"]          # base geometry (as placed, before tracking)
        k = "win%d_" % i
        asp = item.width / max(1, item.height)
        tracks = grading.item_tracks(item)
        old = tracks.get(i) or anim.Track(aspect=asp)
        f = int(item.current_frame)
        base_c = (float(p[k + "x"]), float(p[k + "y"]))
        T0 = anim.sample_matrix(anim.track_sample(old, f), base_c, asp)   # base -> shown at the playhead
        start = anim.apply_matrix(T0, *base_c)
        shape = p[k + "shape"]
        if shape == "POLYGON" and window_points(p[k + "points"]):
            q = np.array([anim.apply_matrix(T0, x, y) for x, y in window_points(p[k + "points"])])
            half = tuple(np.clip((q.max(0) - q.min(0)) / 2, 0.03, 0.35))
        elif shape == "GRADIENT":
            half = (0.15 / asp, 0.15)
        else:
            sc0 = anim.track_sample(old, f)[2]
            half = (float(np.clip(float(p[k + "w"]) * sc0 / 2, 0.03, 0.35)),
                    float(np.clip(float(p[k + "h"]) * sc0 / 2, 0.03, 0.35)))
        keep_h = mode == "PERSPECTIVE"
        size = max(0.04, min(0.25, min(half[0] * asp, half[1])))
        first, last = runtime.frame_bounds(item)
        w, h = src.size_for(TRACK_SIDE)
        info, uid, backward = src.info, item.uid, self.backward
        _track_cancel.clear()

        def frames():
            from ..media import video_io as ff
            a, b = (first, f) if backward else (f, last)
            rd = ff.FrameReader(info, a, w, h, high_precision=False)
            try:
                if backward:
                    buf = []
                    for idx in range(a, b + 1):
                        fr = rd.read()
                        if fr is None or _track_cancel.is_set():
                            break
                        buf.append((idx, tk.luma8(fr)))
                    yield from reversed(buf)
                else:
                    for idx in range(a, b + 1):
                        fr = rd.read()
                        if fr is None:
                            break
                        yield idx, tk.luma8(fr)
            finally:
                rd.close()

        def work():
            try:
                if mode == "POSITION":
                    r = tk.track(frames(), start, size, cancel=_track_cancel.is_set)
                    mats = {}
                    for fr_, (du, dv) in r.offsets.items():
                        M = np.eye(3)
                        M[0, 2], M[1, 2] = du, dv
                        mats[fr_] = M
                    return mats, r.lost_at, r.reason
                r = tk.track_region(frames(), start, half, mode, cancel=_track_cancel.is_set)
                return {fr_: tk.to_uv(M, w, h) for fr_, M in r.matrices.items()}, r.lost_at, r.reason
            except Exception as exc:  # reported in the panel instead of a stuck status
                return exc

        def done(res):
            if isinstance(res, Exception):
                bpy.context.window_manager.colorgd.track_status = "Tracking failed: %s" % res
                runtime.notify("Tracking failed: %s" % res, "ERROR")
                return
            mats, lost_at, reason = res
            s2 = runtime.scene_state()
            it = next((m for m in s2.media if m.uid == uid), None) if s2 else None
            if it is None:
                return
            tr = grading.item_tracks(it)
            cur = (tr.get(i) or anim.Track(aspect=asp)).copy()
            cur.aspect = asp
            persp = keep_h or len(anim.track_sample(old, f)) >= 13
            for fr_, M in mats.items():
                cur[fr_] = anim.decompose(M @ T0, base_c, asp, persp)
            tr[i] = cur
            undo_push("ColorGD Before Track")
            it.tracks = anim.dump_tracks(tr)
            undo_push("ColorGD Track Window")
            n = max(0, len(mats) - 1)   # the start frame is not "tracked"
            if reason == "flat" and not mats:
                msg = "Nothing to track under window %d: move it onto a detailed area" % i
            elif reason == "edge" and not mats:
                msg = "The centre of window %d is too close to the picture edge to track" % i
            else:
                msg = "Window %d tracked over %d frames" % (i, n)
                if lost_at is not None and reason == "cut":
                    msg += "; stopped at the shot change at frame %d" % (lost_at + 1)
                elif lost_at is not None:
                    msg += "; %s at frame %d (move the window there and track again)" % (
                        "left the picture" if reason == "edge" else "lost", lost_at + 1)
            bpy.context.window_manager.colorgd.track_status = msg
            runtime.notify(msg, "WARNING" if lost_at is not None else "INFO")
            runtime.request_redraw()

        bpy.context.window_manager.colorgd.track_status = "Tracking window %d %s…" % (i, "backward" if backward
                                                                                         else "forward")
        runtime.jobs().submit("track", work, done)
        return {"FINISHED"}


class COLORGD_OT_window_track_stop(Operator):
    """Stop tracking (the frames tracked so far are kept)"""
    bl_idname = "colorgd.window_track_stop"
    bl_label = "Stop Tracking"

    def execute(self, context):
        _track_cancel.set()
        return {"FINISHED"}


class COLORGD_OT_window_track_clear(Operator):
    """Delete the window's track (it stays where it was placed)"""
    bl_idname = "colorgd.window_track_clear"
    bl_label = "Clear Track"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(default=1, min=1, max=gs.N_WINDOWS)

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        item = runtime.active_item(context)
        tr = grading.item_tracks(item)
        tr.pop(self.index, None)
        item.tracks = anim.dump_tracks(tr)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# grade keyframes
# ---------------------------------------------------------------------------
class COLORGD_OT_keyframe_add(Operator):
    """Store the current grade as a keyframe at the playhead (K). With keyframes, every grade change
is keyed automatically at the playhead and the grade blends between keyframes"""
    bl_idname = "colorgd.keyframe_add"
    bl_label = "Add Keyframe"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _video_item(context) is not None

    def execute(self, context):
        item = _video_item(context)
        runtime.stop_playback()
        grading.set_key(item, int(item.current_frame), grade_to_dict(item.grade))
        runtime.notify("Keyframe at frame %d (%d keyframes)" % (item.current_frame + 1, len(item.keyframes)))
        runtime.request_redraw(["TIMELINE", "VIEWER"])
        return {"FINISHED"}


class COLORGD_OT_keyframe_delete(Operator):
    """Delete the keyframe at the playhead (Shift+K)"""
    bl_idname = "colorgd.keyframe_delete"
    bl_label = "Delete Keyframe"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        it = _video_item(context)
        return it is not None and any(k.frame == it.current_frame for k in it.keyframes)

    def execute(self, context):
        item = _video_item(context)
        grading.delete_key(item, int(item.current_frame))
        grading.sync_to_frame(item)
        runtime.request_redraw(["TIMELINE", "VIEWER"])
        return {"FINISHED"}


class COLORGD_OT_keyframe_clear(Operator):
    """Delete all keyframes; the grade shown at the playhead stays as the clip's grade"""
    bl_idname = "colorgd.keyframe_clear"
    bl_label = "Clear Keyframes"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        it = _video_item(context)
        return it is not None and len(it.keyframes) > 0

    def execute(self, context):
        item = _video_item(context)
        item.keyframes.clear()
        runtime.request_redraw(["TIMELINE", "VIEWER"])
        return {"FINISHED"}


class COLORGD_OT_keyframe_jump(Operator):
    """Jump to the previous / next keyframe"""
    bl_idname = "colorgd.keyframe_jump"
    bl_label = "Jump to Keyframe"
    next: BoolProperty(default=True)

    @classmethod
    def poll(cls, context):
        it = _video_item(context)
        return it is not None and len(it.keyframes) > 0

    def execute(self, context):
        item = _video_item(context)
        runtime.stop_playback()
        frames = sorted(k.frame for k in item.keyframes)
        cur = item.current_frame
        cand = [f for f in frames if f > cur] if self.next else [f for f in frames if f < cur]
        if not cand:
            return {"CANCELLED"}
        item.current_frame = cand[0] if self.next else cand[-1]
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# scene cut detection -> shots
# ---------------------------------------------------------------------------
_SHOT_COPY = ("filepath", "kind", "width", "height", "fps", "fps_text", "frame_count", "duration", "file_size",
              "codec", "bit_depth", "is_float", "has_audio", "audio_codec", "input_space", "input_assumed")


def make_shot(st, src_item, first: int, last: int, number: int):
    # read the source first: media.add() reallocates the collection, after which ``src_item``
    # points to freed memory (garbage values or a crash, seen in Blender 4.2)
    fields = {k: getattr(src_item, k) for k in _SHOT_COPY}
    grade = grade_to_dict(src_item.grade)
    it = st.media.add()
    it.uid = uuid.uuid4().hex[:12]
    for k, v in fields.items():
        setattr(it, k, v)
    dict_to_grade(it.grade, grade)
    it.is_shot = True
    it.range_in, it.range_out = int(first), int(last)
    it.current_frame = int(first)
    base = os.path.splitext(os.path.basename(fields["filepath"]))[0]
    it.shot_name = "%s  Shot %02d" % (base, number)
    return it


class COLORGD_OT_detect_cuts(Operator):
    """Find the cuts of the video and add every shot as its own clip (same file, own frame range and grade).
Grade the shots separately, match them with Shot Match, and export the whole video with every shot's
grade (Export: Whole Video with Shot Grades)"""
    bl_idname = "colorgd.detect_cuts"
    bl_label = "Detect Cuts & Split into Shots"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        it = _video_item(context)
        return it is not None and not it.is_shot and not runtime.jobs().busy("cuts")

    def execute(self, context):
        item = _video_item(context)
        src = runtime.get_source(item)
        if src is None:
            self.report({"ERROR"}, "Cannot open the video")
            return {"CANCELLED"}
        st = runtime.scene_state(context)
        runtime.stop_playback()
        w, h = src.size_for(DETECT_SIDE)
        info, uid, n = src.info, item.uid, item.frame_count
        sens = float(st.cut_sensitivity)
        kw = dict(threshold=0.45 - 0.35 * sens, ratio=4.0 - 2.0 * sens, min_shot=int(st.cut_min_shot))
        gradual = bool(st.cut_gradual)

        def work():
            try:
                return scan()
            except Exception as exc:
                return exc

        def scan():
            from ..media import video_io as ff
            rd = ff.FrameReader(info, 0, w, h, high_precision=False)
            sigs = []
            try:
                for _i in range(n):
                    fr = rd.read()
                    if fr is None:
                        break
                    sigs.append(sd.frame_signature(fr))
            finally:
                rd.close()
            cuts = sd.detect(sigs, **kw)
            trans = sd.transitions(sigs, cuts, threshold=0.05 + 0.06 * (1.0 - sens)) if gradual else []
            return sd.boundaries(cuts, trans, len(sigs), kw["min_shot"]), len(sigs), cuts, trans

        def done(res):
            if isinstance(res, Exception):
                bpy.context.window_manager.colorgd.cut_report = json.dumps([["Failed", str(res)]])
                runtime.notify("Cut detection failed: %s" % res, "ERROR")
                return
            bounds, frames, hard, trans = res
            s2 = runtime.scene_state()
            src_item = next((m for m in s2.media if m.uid == uid), None)
            if src_item is None:
                return
            shots = sd.shots(bounds, frames)
            nd = sum(1 for t in trans if t[0] == "DISSOLVE")
            nf = sum(1 for t in trans if t[0] == "FADE")
            nw = sum(1 for t in trans if t[0] == "WIPE")
            rows = [("Frames analysed", str(frames)), ("Hard cuts", str(len(sd.kept_cuts(hard, trans))))]
            if gradual:
                rows.append(("Dissolves / fades / wipes", "%d / %d / %d" % (nd, nf, nw)))
                for kind, a, b, _c in trans[:6]:
                    rows.append((kind.title(), "frames %d-%d" % (a + 1, b + 1)))
            if len(shots) < 2:
                rows.append(("Result", "one continuous shot - nothing to split"))
                bpy.context.window_manager.colorgd.cut_report = json.dumps(rows)
                runtime.notify("No cuts found")
                return
            undo_push("ColorGD Before Split Shots")
            for old in [i for i, m in enumerate(s2.media) if m.is_shot and m.filepath == src_item.filepath][::-1]:
                s2.media.remove(old)   # a new detection replaces earlier shots of this file
            src_index = next(i for i, m in enumerate(s2.media) if m.uid == uid)
            for k, (a, b) in enumerate(shots):
                make_shot(s2, s2.media[src_index], a, b, k + 1)
                s2.media.move(len(s2.media) - 1, src_index + 1 + k)
            undo_push("ColorGD Split Shots")
            rows.append(("Shots", ", ".join("%d-%d" % (a + 1, b + 1) for a, b in shots[:12])
                         + (" …" if len(shots) > 12 else "")))
            bpy.context.window_manager.colorgd.cut_report = json.dumps(rows)
            s2.media_index = src_index + 1
            runtime.notify("%d shots added to the media pool" % len(shots))
            runtime.request_redraw()

        runtime.jobs().submit("cuts", work, done)
        runtime.notify("Detecting cuts…")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# colour chart
# ---------------------------------------------------------------------------
def chart_corners(st):
    c = list(st.chart_corners)
    return [(c[0], c[1]), (c[2], c[3]), (c[4], c[5]), (c[6], c[7])]


def _linear_frame(item, side: int = 1600):
    """Source frame at the playhead, scene-linear, ungraded (what the chart is measured on)."""
    arr = frame_array(item, side)
    if arr is None:
        return None
    if arr.dtype.kind != "f":
        from ..utils.imageops import to_float
        arr = to_float(arr[..., :3] if arr.ndim == 3 and arr.shape[2] == 4 else arr)
    h, w = arr.shape[:2]
    return render(arr[..., :3], grading.pack(neutral_grade(), item.input_space, "LINEAR", "LINEAR", w, h), threads=0)


class COLORGD_OT_chart_detect(Operator):
    """Find the 24-patch chart in the picture and put the grid on it (check it, then Calibrate).
The whole chart must be visible; it may be turned, upside down or seen at an angle"""
    bl_idname = "colorgd.chart_detect"
    bl_label = "Find Chart"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        st = runtime.scene_state(context)
        item = runtime.active_item(context)
        lin = _linear_frame(item)
        if lin is None:
            self.report({"ERROR"}, "Frame not available")
            return {"CANCELLED"}
        try:
            corners = cc.detect(lin)
        except cc.ChartError as exc:
            self.report({"WARNING"}, str(exc))
            context.window_manager.colorgd.chart_report = json.dumps([["Not found", str(exc), "FAIL"]])
            return {"CANCELLED"}
        st.chart_corners = [v for c in corners for v in c]
        st.chart_mode = True
        context.window_manager.colorgd.chart_report = json.dumps(
            [["Chart found", "grid placed: check it, then Calibrate", "OK"]])
        runtime.notify("Chart found: check the grid, then Calibrate")
        return {"FINISHED"}


class COLORGD_OT_chart_calibrate(Operator):
    """Measure the 24 patches under the chart grid and solve the calibration matrix (exposure, white balance
and colour response) so they match the reference chart"""
    bl_idname = "colorgd.chart_calibrate"
    bl_label = "Calibrate from Chart"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return has_item(context)

    def execute(self, context):
        st = runtime.scene_state(context)
        item = runtime.active_item(context)
        lin = _linear_frame(item)
        if lin is None:
            self.report({"ERROR"}, "Frame not available")
            return {"CANCELLED"}
        try:
            meas = cc.sample(lin, chart_corners(st))
            cal = cc.calibrate(meas)
        except cc.ChartError as exc:
            self.report({"ERROR"}, str(exc))
            context.window_manager.colorgd.chart_report = json.dumps([["Not calibrated", str(exc), "FAIL"]])
            return {"CANCELLED"}
        g = item.grade
        for i, v in enumerate(cal.matrix.ravel()):
            setattr(g, "calib_m%d" % i, float(np.clip(v, -4.0, 4.0)))
        g.calib_enabled = True
        g.calib_amount = 1.0
        st.chart_mode = False
        used = ("%d of 24 measured" % cal.used) if cal.used < 24 else "24 measured"
        rows = [("Patches", used, "OK" if cal.used >= 18 else "WARN")]
        if cal.ignored:
            rows.append(("Left out", ", ".join(cal.ignored), "INFO"))
        rows += [
                ("ΔE2000 before", "%.2f average" % cal.de_before, "OK"),
                ("ΔE2000 after", "%.2f average, %.2f max (%s)" % (cal.de_after, cal.de_max_after, cal.worst),
                 "OK" if cal.de_after < 3 else "WARN")]
        context.window_manager.colorgd.chart_report = json.dumps(rows)
        runtime.notify("Chart calibrated: ΔE %.1f -> %.1f" % (cal.de_before, cal.de_after))
        return {"FINISHED"}


class COLORGD_OT_chart_reset(Operator):
    """Put the chart grid back in the middle of the picture"""
    bl_idname = "colorgd.chart_reset"
    bl_label = "Reset Grid"

    def execute(self, context):
        st = runtime.scene_state(context)
        st.chart_corners = [v for c in cc.DEFAULT_CORNERS for v in c]
        st.chart_mode = True
        return {"FINISHED"}


CLASSES = (COLORGD_OT_window_add, COLORGD_OT_window_select, COLORGD_OT_window_remove, COLORGD_OT_window_to_polygon, COLORGD_OT_window_points_clear, COLORGD_OT_window_track,
           COLORGD_OT_window_track_stop, COLORGD_OT_window_track_clear, COLORGD_OT_keyframe_add,
           COLORGD_OT_keyframe_delete, COLORGD_OT_keyframe_clear, COLORGD_OT_keyframe_jump, COLORGD_OT_detect_cuts,
           COLORGD_OT_chart_detect, COLORGD_OT_chart_calibrate, COLORGD_OT_chart_reset)
