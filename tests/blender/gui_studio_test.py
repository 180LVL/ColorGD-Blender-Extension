"""End-to-end GUI test (needs a window, not -b):

    blender --factory-startup --enable-event-simulate --python tests/blender/gui_studio_test.py

(--enable-event-simulate adds the steps that send real mouse / key events;
it blocks the real mouse and keyboard while the test runs.)

Opens the studio, imports the example image + video, grades, compares, plays,
exports (image GPU, video), toggles back, unregisters.  Writes
tests/blender/gui_report.json and screenshots to tests/blender/shots/.
"""
import json
import os
import sys
import time
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.environ.get("COLORGD_INSTALLED") != "1":
    sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "tests", "blender")
SHOTS = os.path.join(OUT, "shots")
EXPORT_DIR = os.path.join(OUT, "export_out")
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(EXPORT_DIR, exist_ok=True)
IMG = os.path.join(ROOT, "examples", "media", "colorgd_test_scene.png")
VID = os.path.join(ROOT, "examples", "media", "colorgd_test_clip.mp4")
report = {"steps": [], "errors": [], "ok": False}
# COLORGD_INSTALLED=1: test the extension installed in Blender (e.g. from the
# release ZIP) instead of the repository copy.
INSTALLED = os.environ.get("COLORGD_INSTALLED") == "1"
report["mode"] = "installed" if INSTALLED else "repository"


def _register():
    if not INSTALLED:
        import colorgd
        colorgd.register()
        return colorgd
    import addon_utils
    name = next(m.__name__ for m in addon_utils.modules() if m.__name__.endswith(".colorgd"))
    addon_utils.enable(name, default_set=True)
    for k in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
        sys.modules["colorgd" + k[len(name):]] = sys.modules[k]
    report["installed_module"] = name
    import colorgd
    colorgd.__file__  # noqa
    return colorgd


def _unregister(colorgd):
    if not INSTALLED:
        colorgd.unregister()
        return
    import addon_utils
    addon_utils.disable(report["installed_module"])


def log(name, ok=True, **info):
    report["steps"].append(dict(step=name, ok=bool(ok), **info))
    print("STEP", name, ok, info)


def win():
    return bpy.context.window_manager.windows[0]


def ctx():
    w = win()
    return dict(window=w, screen=w.screen)


# Screenshots are taken by a small modal operator, never under ``temp_override``: from a
# timer, ``temp_override`` + ``screen.screenshot`` makes Blender 4.3 / 5.0 read the Python context
# dict without the GIL while it redraws, and any add-on thread running Python at that moment
# corrupts the heap (random crashes later; PYTHONMALLOC=debug reports "allocator called without
# holding the GIL").  A modal operator gets the window context natively, without the dict.
_SHOTS_PENDING = []


class COLORGD_TEST_OT_shooter(bpy.types.Operator):
    bl_idname = "colorgd_test.shooter"
    bl_label = "ColorGD test screenshots"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        self._timer = context.window_manager.event_timer_add(0.05, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "TIMER" and _SHOTS_PENDING:
            req = _SHOTS_PENDING.pop(0)
            try:
                bpy.ops.screen.screenshot(filepath=req[0])
            finally:
                req[1] = True
        return {"PASS_THROUGH"}


_shooter = {"on": False}


def shot(name):
    """Generator: ``path = yield from shot(name)``."""
    path = os.path.join(SHOTS, name + ".png")
    fake = os.environ.get("COLORGD_TEST_FAKE_SHOTS", "")
    if fake:   # diagnostics: no screenshot operator (steps that read pixels then fail)
        import shutil
        shutil.copyfile(fake, path)
        return path
    if not _shooter["on"]:
        bpy.utils.register_class(COLORGD_TEST_OT_shooter)
        with bpy.context.temp_override(**ctx()):   # invoking a modal does not redraw
            bpy.ops.colorgd_test.shooter("INVOKE_DEFAULT")
        _shooter["on"] = True
    req = [path, False]
    _SHOTS_PENDING.append(req)
    t0 = time.time()
    while not req[1] and time.time() - t0 < 15.0:
        yield 0.05
    if not req[1]:
        raise RuntimeError("screenshot %s was not taken" % name)
    return path


def area_of(role):
    from colorgd import runtime
    for a in win().screen.areas:
        if runtime.area_role(a) == role:
            return a
    return None


def _ev(t, v, x, y):
    win().event_simulate(t, v, x=int(x), y=int(y))


def interaction_steps(st, runtime):
    """Real (simulated) mouse / keyboard events. Needs --enable-event-simulate."""
    from colorgd.ui import controls
    it = st.media[st.media_index]
    va, ta = area_of("VIEWER"), area_of("TIMELINE")
    cx, cy = va.x + va.width * 0.4, va.y + va.height * 0.5
    # Space over the viewer starts / stops playback; the playhead is written back on stop
    it.current_frame = 0
    _ev("MOUSEMOVE", "NOTHING", cx, cy)
    yield 0.2
    _ev("SPACE", "PRESS", cx, cy)
    _ev("SPACE", "RELEASE", cx, cy)
    yield 0.1
    playing = runtime.playback["playing"]
    yield 1.2
    live = runtime.shown_frame(it)
    _ev("SPACE", "PRESS", cx, cy)
    _ev("SPACE", "RELEASE", cx, cy)
    yield 0.2
    # the frame kept after stopping is the one on screen (playback may advance one more frame
    # between reading ``live`` and the Space event being handled)
    shown = runtime.shown_frame(it)
    log("space_plays_and_stops", playing and live >= 15 and not runtime.playback["playing"]
        and it.current_frame == shown and 0 <= shown - live <= 2, frames=live, stored=it.current_frame,
        shown=shown)
    # arrows step one frame
    f0 = it.current_frame
    _ev("RIGHT_ARROW", "PRESS", cx, cy)
    _ev("RIGHT_ARROW", "RELEASE", cx, cy)
    yield 0.1
    log("arrow_steps_frame", it.current_frame == f0 + 1, before=f0, after=it.current_frame)
    # tooltip is drawn only in the area under the mouse
    reg = next(r for r in ta.regions if r.type == "WINDOW")
    loop = next(h for h in runtime.hitmaps.get(ta.as_pointer(), []) if h.id == "t_loop")
    drawn = set()
    orig = controls.tooltip

    def spy(*a, **k):
        import colorgd.ui.draw2d as d2
        calls = []
        rr = d2.round_rect
        d2.round_rect = lambda *aa, **kk: (calls.append(1), rr(*aa, **kk))
        try:
            orig(*a, **k)
        finally:
            d2.round_rect = rr
        if calls:
            drawn.add(runtime.area_role(bpy.context.area))
    controls.tooltip = spy
    _ev("MOUSEMOVE", "NOTHING", reg.x + loop.x + loop.w / 2, reg.y + loop.y + loop.h / 2)
    yield 1.4
    for a in win().screen.areas:
        a.tag_redraw()
    yield 0.3
    controls.tooltip = orig
    log("tooltip_only_in_hovered_area", drawn == {"TIMELINE"}, drawn=sorted(drawn))
    # the sidebar tabs (Qualifier, Effects, Auto, Export, Project, ...) are clickable
    ui = next(r for r in va.regions if r.type == "UI")
    seen = {}
    # stay away from the area corners: a press there starts Blender's area split / join
    for dy in range(34, ui.height - 34, 14):
        x, y = ui.x + ui.width - 8, ui.y + ui.height - dy
        _ev("MOUSEMOVE", "NOTHING", x, y)
        _ev("LEFTMOUSE", "PRESS", x, y)
        _ev("LEFTMOUSE", "RELEASE", x, y)
        yield 0.06
        seen.setdefault(ui.active_panel_category, (x, y))
    want = {"Grade", "Tool", "Secondary", "Effects", "Auto", "Presets", "Export", "Project"}
    log("sidebar_tabs_clickable", want <= set(seen) and len(win().screen.areas) == 6, seen=sorted(seen),
        areas=len(win().screen.areas))
    if "Tool" in seen:  # ColorGD's Tool tab (Shot Match, False Color, guides, skin)
        x, y = seen["Tool"]
        _ev("MOUSEMOVE", "NOTHING", x, y)
        yield 0.1
        _ev("LEFTMOUSE", "PRESS", x, y)
        _ev("LEFTMOUSE", "RELEASE", x, y)
        yield 0.8
        log("tool_tab_open", ui.active_panel_category == "Tool")
        yield from shot("07c_tool_tab")
    if "Grade" in seen:  # back to Grade with a real click
        x, y = seen["Grade"]
        _ev("MOUSEMOVE", "NOTHING", x, y)
        yield 0.1
        _ev("LEFTMOUSE", "PRESS", x, y)
        _ev("LEFTMOUSE", "RELEASE", x, y)
    yield 0.8
    yield from shot("07b_after_interaction")
def _viewer_pixels(path):
    """RGB (0-255) pixels of the viewer area in a screenshot."""
    import numpy as np
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)[..., :3]
    bpy.data.images.remove(img)
    va = area_of("VIEWER")
    sub = px[va.y + 30:va.y + va.height - 40, va.x + 10:va.x + va.width - 10]
    return np.round(sub * 255.0)


def tool_steps(st, runtime):
    """Tool tab: shot match, false colour, frame guides, skin qualifier."""
    import numpy as np
    from colorgd.core import false_color as fc
    from colorgd.ui import panels
    icons = set(bpy.types.UILayout.bl_rna.functions["prop"].parameters["icon"].enum_items.keys())
    import inspect
    import re
    used = set(re.findall(r'icon="([A-Z0-9_]+)"', inspect.getsource(panels)))
    log("panel_icons_valid", used <= icons, missing=sorted(used - icons))
    log("tool_panels_registered", all(hasattr(bpy.types, n) for n in
                                      ("COLORGD_PT_tool_match", "COLORGD_PT_tool_exposure", "COLORGD_PT_tool_skin",
                                       "COLORGD_PT_tool_printer", "COLORGD_PT_tool_cdl", "COLORGD_PT_tool_qc")))
    # shot match: image (graded) is the reference, the video is matched to it
    st.media_index = 0
    yield 0.5
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.match_set_reference()
    st.media_index = 1
    yield 0.8
    g = st.media[1].grade
    before = (g.gain_r, g.gain_g, g.gain_b, g.saturation)
    t0 = time.time()
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.shot_match()
    while runtime.jobs().busy("match") and time.time() - t0 < 60:
        yield 0.2
    yield 0.3
    rep = json.loads(bpy.context.window_manager.colorgd.match_report or "[]")
    diff = dict(rep).get("Difference", "")
    a, b = (float(v) for v in diff.split("->")) if "->" in diff else (0.0, 1.0)
    after = (g.gain_r, g.gain_g, g.gain_b, g.saturation)
    log("shot_match", r == {"FINISHED"} and b < a and after != before, difference=diff,
        seconds=round(time.time() - t0, 2), before=before, after=[round(v, 3) for v in after])
    with bpy.context.temp_override(**ctx()):
        bpy.ops.ed.undo()
    yield 0.5
    st = bpy.context.scene.colorgd
    g = st.media[1].grade
    log("shot_match_undo", abs(g.gain_r - before[0]) < 1e-6 and abs(g.saturation - before[3]) < 1e-6,
        now=(g.gain_r, g.saturation), before=before)
    # false colour: the viewer shows the band colours
    st.false_color = True
    yield 0.8
    px = _viewer_pixels((yield from shot("11_false_color")))
    hits = 0
    for _lo, _hi, col, _lab in fc.BANDS:
        c = np.round(np.array(col) * 255.0)
        hits += int((np.abs(px - c).max(axis=-1) <= 2).sum())
    log("false_color_view", hits > 0.005 * px.shape[0] * px.shape[1], band_pixels=hits, total=int(px.shape[0] * px.shape[1]))
    st.false_color = False
    # frame guides: 2.39 mask + safe areas + thirds
    st.guide_aspect, st.guide_safe, st.guide_thirds, st.guide_opacity = "2.39", True, True, 1.0
    yield 0.6
    px = _viewer_pixels((yield from shot("12_guides_239")))
    black = float((px.max(axis=-1) <= 3).mean())   # the 2.39 bars over a 16:9 picture are pure black
    log("frame_guide_mask", black > 0.05, black_fraction=round(black, 3))
    st.guide_aspect, st.guide_safe, st.guide_thirds = "NONE", False, False
    # skin qualifier preset
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.qualifier_skin(mode="PROTECT")
    g = st.media[1].grade
    log("skin_qualifier", r == {"FINISHED"} and g.stack_qualifier_enabled and g.qual_invert
        and abs(g.qual_hue_center - 126.0) < 1e-3)
    g.stack_qualifier_enabled, g.qual_invert = False, False
    yield 0.3
    yield from hollywood_steps(st, runtime)


def hollywood_steps(st, runtime):
    """Tool tab: reference-shot wipe, printer lights, ASC CDL, delivery QC (video clip active, image = reference)."""
    import numpy as np
    from colorgd.ui import ref_shot
    st = bpy.context.scene.colorgd
    st.media_index = 1
    # reference wipe: the left half shows the graded reference image instead of the original video
    st.compare_ref = "ORIGINAL"
    st.compare_mode = "WIPE_V"
    yield 0.8
    orig = _viewer_pixels((yield from shot("13_wipe_original")))
    st.compare_mode = "GRADED"
    st.compare_ref = "SHOT"
    auto_wipe = st.compare_mode == "WIPE_V"
    t0 = time.time()
    while ref_shot._S["tex"] is None and time.time() - t0 < 20:
        yield 0.2
    yield 0.6
    refw = _viewer_pixels((yield from shot("14_wipe_reference")))
    half = orig.shape[1] // 3
    d_left = float(np.abs(orig[:, :half] - refw[:, :half]).mean())
    d_right = float(np.abs(orig[:, -half:] - refw[:, -half:]).mean())
    log("reference_wipe", auto_wipe and ref_shot._S["tex"] is not None and d_left > 3.0 and d_right < 1.0,
        left_change=round(d_left, 2), right_change=round(d_right, 3), seconds=round(time.time() - t0, 2))
    st.compare_ref, st.compare_mode = "ORIGINAL", "GRADED"
    # printer lights: operator, then the numpad keys over the viewer
    g = st.media[1].grade
    st.printer_step = "3"
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.printer_light(channel="R", direction=1.0)
        bpy.ops.colorgd.printer_light(channel="Y", direction=1.0)
    ok = abs(g.print_r - 3) < 1e-6 and abs(g.print_b + 3) < 1e-6
    keys = None
    if bpy.app.use_event_simulate:
        va = area_of("VIEWER")
        cx, cy = va.x + va.width * 0.5, va.y + va.height * 0.5
        _ev("MOUSEMOVE", "NOTHING", cx, cy)
        for k in ("NUMPAD_8", "NUMPAD_8", "NUMPAD_MINUS"):
            _ev(k, "PRESS", cx, cy)
            _ev(k, "RELEASE", cx, cy)
            yield 0.15
        keys = (g.print_g, g.print_m)
        ok = ok and keys == (6.0, -3.0)
    log("printer_lights", ok, r=g.print_r, g=g.print_g, b=g.print_b, m=g.print_m, keys=keys)
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.printer_light(reset=True)
    st.printer_step = "1"
    # ASC CDL: primaries of the graded image -> CDL, export all clips, clear, import back by id
    st.media_index = 0
    yield 0.4
    gi = st.media[0].grade
    eng = runtime.engine()
    from colorgd.gpu.texture_manager import texture_to_np
    pre = texture_to_np(eng.after_tex)[..., :3].copy() if eng.after_tex is not None else None
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.cdl_from_primaries()
    yield 0.8
    post = texture_to_np(eng.after_tex)[..., :3] if eng.after_tex is not None else None
    rep = dict((row[0], row[1]) for row in json.loads(bpy.context.window_manager.colorgd.cdl_report or "[]"))
    img_rms = float(np.sqrt(np.mean((pre - post) ** 2))) if pre is not None and post is not None else 1.0
    log("cdl_from_primaries", r == {"FINISHED"} and abs(gi.gain_r - 1.0) < 1e-9 and abs(gi.cdl_slope_r - 1.0) > 1e-3
        and img_rms < 0.01, error=rep.get("Remaining error"), viewer_rms=round(img_rms, 5),
        slope=(round(gi.cdl_slope_r, 4), round(gi.cdl_slope_g, 4), round(gi.cdl_slope_b, 4)))
    path = os.path.join(EXPORT_DIR, "colorgd_test.ccc")
    if os.path.exists(path):
        os.remove(path)
    with bpy.context.temp_override(**ctx()):
        r1 = bpy.ops.colorgd.cdl_export(filepath=path, fmt="CCC", all_clips=True)
    want = gi.cdl_slope_r
    for k in ("r", "g", "b"):
        setattr(gi, "cdl_slope_" + k, 1.0)
    with bpy.context.temp_override(**ctx()):
        r2 = bpy.ops.colorgd.cdl_import(filepath=path)
    from colorgd.core import cdl as cdlmod
    entries = cdlmod.load(path) if os.path.exists(path) else []
    log("cdl_export_import", r1 == {"FINISHED"} and r2 == {"FINISHED"} and len(entries) == 2
        and abs(gi.cdl_slope_r - want) < 1e-5, entries=[e.id for e in entries], slope_r=gi.cdl_slope_r)
    # delivery QC of the graded image
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.qc_check()
    t0 = time.time()
    while runtime.jobs().busy("qc") and time.time() - t0 < 30:
        yield 0.2
    yield 0.3
    rows = json.loads(bpy.context.window_manager.colorgd.qc_report or "[]")
    log("delivery_qc", r == {"FINISHED"} and len(rows) >= 6 and "legal" in rows[1][0],
        rows=[(a, b) for a, b, _s in rows[:3]])
    yield from shot("15_tool_hollywood")
def _wait_job(runtime, key, limit=60):
    t0 = time.time()
    while runtime.jobs().busy(key) and time.time() - t0 < limit:
        yield 0.2
    yield 0.3


def _after(runtime):
    from colorgd.gpu.texture_manager import texture_to_np
    eng = runtime.engine()
    return texture_to_np(eng.after_tex)[..., :3].copy() if eng.after_tex is not None else None


def _ffmpeg():
    """The ffmpeg tool, used here only to make test clips (the Blender Extensions edition never uses it)."""
    try:
        from colorgd.media import ffmpeg_tools as ft
        if ft.ffmpeg_path():
            return ft.ffmpeg_path()
    except ImportError:
        pass
    import shutil
    return shutil.which("ffmpeg")


def _make_cut_clip():
    """Three different shots (24 frames each) in one file."""
    import subprocess
    path = os.path.join(EXPORT_DIR, "colorgd_cuts.mp4")
    if os.path.exists(path):
        return path
    cmd = [_ffmpeg(), "-y", "-v", "error",
           "-f", "lavfi", "-i", "testsrc2=size=480x270:rate=24:duration=1",
           "-f", "lavfi", "-i", "mandelbrot=size=480x270:rate=24",
           "-f", "lavfi", "-i", "smptehdbars=size=480x270:rate=24:duration=1",
           "-filter_complex", "[1]trim=duration=1,setpts=PTS-STARTPTS[m];[0][m][2]concat=n=3:v=1:a=0,format=yuv420p",
           "-c:v", "libx264", "-crf", "18", path]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return path


def _make_transition_clip():
    """Shot A (2.25 s), dissolve (0.5 s) to shot B, fade through black (0.6 s) to shot C, wipe (0.5 s,
    left to right) to shot D; 24 fps, 216 frames."""
    import subprocess
    path = os.path.join(EXPORT_DIR, "colorgd_transitions_wipe.mp4")
    if os.path.exists(path):
        return path
    fc = ("[0]trim=duration=2.5,setpts=PTS-STARTPTS[a];[1]trim=duration=3,setpts=PTS-STARTPTS[b];"
          "[2]trim=duration=2.5,setpts=PTS-STARTPTS[c];[3]trim=duration=2.5,setpts=PTS-STARTPTS[d];"
          "[a][b]xfade=transition=fade:duration=0.5:offset=2[ab];"
          "[ab][c]xfade=transition=fadeblack:duration=0.6:offset=4.6[abc];"
          "[abc][d]xfade=transition=wipeleft:duration=0.5:offset=6.5,format=yuv420p")
    cmd = [_ffmpeg(), "-y", "-v", "error",
           "-f", "lavfi", "-i", "testsrc2=size=480x270:rate=24",
           "-f", "lavfi", "-i", "mandelbrot=size=480x270:rate=24",
           "-f", "lavfi", "-i", "smptehdbars=size=480x270:rate=24",
           "-f", "lavfi", "-i", "testsrc=size=480x270:rate=24",
           "-filter_complex", fc, "-c:v", "libx264", "-crf", "18", path]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return path


def _make_chart_image():
    """A 24-patch chart shot with a colour cast and wrong exposure, saved as an sRGB PNG."""
    import numpy as np
    from colorgd.core import color_chart as cc
    path = os.path.join(EXPORT_DIR, "colorgd_chart.png")
    m = np.array([[0.75, 0.08, 0.0], [0.05, 0.85, 0.05], [0.0, 0.1, 1.05]])
    lin = cc.synthetic_chart(720, 480, cc.DEFAULT_CORNERS, transform=m * 0.8)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(np.clip(lin, 0, None), 1 / 2.4) - 0.055)
    img = bpy.data.images.new("colorgd_chart", 720, 480, alpha=True, float_buffer=False)
    rgba = np.ones((480, 720, 4), np.float32)
    rgba[..., :3] = np.clip(srgb, 0, 1)
    img.pixels[:] = rgba.ravel()
    img.filepath_raw = path
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    return path


def _make_turning_clip():
    """The test still, turning 0.6 degrees and zooming in 0.4 % per frame (48 frames, 24 fps)."""
    import subprocess
    path = os.path.join(EXPORT_DIR, "colorgd_turning.mp4")
    if os.path.exists(path):
        return path
    vf = ("scale=1280:720,rotate=a='0.6*PI/180*n':c=black,"
          "zoompan=z='1+0.004*on':d=1:x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':s=960x540:fps=24,format=yuv420p")
    cmd = [_ffmpeg(), "-y", "-v", "error", "-loop", "1", "-framerate", "24", "-i", IMG, "-frames:v", "48",
           "-vf", vf, "-c:v", "libx264", "-crf", "16", path]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return path


def tracking_steps(st, runtime):
    """Scale + rotation and perspective tracking on a clip that turns and zooms."""
    from colorgd import grading
    from colorgd.operators.common import add_media
    with bpy.context.temp_override(**ctx()):
        add_media(bpy.context, _make_turning_clip())
    st = bpy.context.scene.colorgd
    st.media_index = len(st.media) - 1
    yield 1.5
    it = st.media[st.media_index]
    it.current_frame = 0
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.window_add(shape="RECT")
    g = it.grade
    g.win1_x, g.win1_y, g.win1_w, g.win1_h = 0.4, 0.3, 0.2, 0.25     # over the colour chart in the still
    st.track_mode = "SIMILARITY"
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.window_track(index=1, backward=False)
    yield from _wait_job(runtime, "track", 120)
    tr = grading.item_tracks(it).get(1, {})
    last = tr[max(tr)] if tr else (0, 0, 1, 0)
    # 47 frames: 28.2 degrees (clockwise on screen) and 1.188x
    log("window_track_scale_rotation", r == {"FINISHED"} and len(tr) == 48 and abs(abs(last[3]) - 28.2) < 2.0
        and abs(last[2] - 1.188) < 0.04, frames=len(tr), scale=round(last[2], 4), rotation=round(last[3], 2),
        status=bpy.context.window_manager.colorgd.track_status)
    p = grading.item_grade(it, 47)["params"]
    log("tracked_window_follows", abs(p["win1_w"] - 0.2 * last[2]) < 1e-6 and abs(p["win1_rot"] - last[3]) < 1e-6)
    yield from shot("17b_tracked_turning")
    # perspective: the rectangle becomes a free shape whose corners follow the plane
    st.track_mode = "PERSPECTIVE"
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.window_track_clear(index=1)
        rc = bpy.ops.colorgd.window_to_polygon(index=1)
        r = bpy.ops.colorgd.window_track(index=1, backward=False)
    yield from _wait_job(runtime, "track", 120)
    tr = grading.item_tracks(it).get(1, {})
    log("window_track_perspective", rc == {"FINISHED"} and g.win1_shape == "POLYGON" and len(tr) == 48
        and all(len(v) == 13 for v in tr.values()), frames=len(tr),
        status=bpy.context.window_manager.colorgd.track_status)
    st.track_mode = "SIMILARITY"
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.window_remove(index=1)


def secondary_steps(st, runtime):
    """Power windows (+ handles, free shape, tracking), keyframes, cut detection, lightbox, chart, NR/beauty/gamut."""
    import numpy as np
    from colorgd import grading
    from colorgd.operators.common import add_media
    st = bpy.context.scene.colorgd
    st.media_index = 1
    st.compare_mode = "GRADED"
    yield 1.0
    item = st.media[1]
    g = item.grade
    base = _after(runtime)
    # --- ellipse window: brightens the centre only
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.window_add(shape="ELLIPSE")
    g.win1_exposure = 1.0
    g.win1_w, g.win1_h, g.win1_soft = 0.3, 0.3, 0.1
    yield 0.8
    win = _after(runtime)
    h, w = base.shape[:2]
    c_d = float((win[h // 2 - 5:h // 2 + 5, w // 2 - 5:w // 2 + 5] - base[h // 2 - 5:h // 2 + 5, w // 2 - 5:w // 2 + 5]).mean())
    e_d = float(np.abs(win[:h // 8, :w // 8] - base[:h // 8, :w // 8]).mean())
    log("window_ellipse", r == {"FINISHED"} and g.win1_enabled and c_d > 0.05 and e_d < 1e-3,
        centre_change=round(c_d, 4), corner_change=round(e_d, 5))
    yield from shot("16_power_window")
    # drag the centre handle with the mouse
    moved = None
    if bpy.app.use_event_simulate:
        from colorgd import runtime as rt
        va = area_of("VIEWER")
        hit = next((hh for hh in rt.hitmaps.get(va.as_pointer(), []) if hh.kind == "win_handle"
                    and hh.data["handle"] == "center"), None)
        if hit is not None:
            reg = next(r_ for r_ in va.regions if r_.type == "WINDOW")
            sx, sy = reg.x + hit.x + hit.w / 2, reg.y + hit.y + hit.h / 2
            x0 = g.win1_x
            _ev("MOUSEMOVE", "NOTHING", sx, sy)
            _ev("LEFTMOUSE", "PRESS", sx, sy)
            for k in range(1, 6):
                _ev("MOUSEMOVE", "NOTHING", sx + 12 * k, sy)
                yield 0.05
            _ev("LEFTMOUSE", "RELEASE", sx + 60, sy)
            yield 0.4
            moved = g.win1_x - x0
        log("window_drag_handle", moved is not None and moved > 0.02, dx=moved)
    # free-shape window drawn with clicks
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.window_add(shape="POLYGON")
    pts = 0
    if bpy.app.use_event_simulate:
        va = area_of("VIEWER")
        cx, cy = va.x + va.width * 0.5, va.y + va.height * 0.5
        for dx, dy in ((-80, -50), (80, -50), (60, 60), (-60, 60)):
            _ev("MOUSEMOVE", "NOTHING", cx + dx, cy + dy)
            _ev("LEFTMOUSE", "PRESS", cx + dx, cy + dy)
            _ev("LEFTMOUSE", "RELEASE", cx + dx, cy + dy)
            yield 0.1
        _ev("RIGHTMOUSE", "PRESS", cx, cy)
        _ev("RIGHTMOUSE", "RELEASE", cx, cy)
        yield 0.4
        from colorgd.core.param_layout import window_points
        pts = len(window_points(g.win2_points))
        log("window_free_shape", g.win2_enabled and pts == 4 and not st.window_draw, points=pts)
    yield from shot("17_free_window")
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.window_remove(index=2)
    # tracking window 1 forward over the clip
    st.window_active = 1
    item.current_frame = 0
    yield 0.5
    st.track_mode = "POSITION"
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.window_track(index=1, backward=False)
    yield from _wait_job(runtime, "track", 120)
    tr = grading.item_tracks(item).get(1, {})
    log("window_track", r == {"FINISHED"} and len(tr) >= min(20, item.frame_count - 1),
        frames=len(tr), status=bpy.context.window_manager.colorgd.track_status)
    st.track_mode = "SIMILARITY"
    yield from tracking_steps(st, runtime)
    # tracking_steps added a clip: the media collection was reallocated, so the old item / grade
    # references point to freed memory (reading them crashed Blender 4.2) -- fetch them again
    st = bpy.context.scene.colorgd
    item = st.media[1]
    g = item.grade
    st.media_index = 1
    yield 0.8
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.window_remove(index=1)
    # --- grade keyframes: key at 0, change exposure at frame 20 -> auto key, blend between
    item.current_frame = 0
    g.exposure = 0.0
    yield 0.3
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.keyframe_add()
    item.current_frame = 20
    yield 0.3
    g.exposure = 1.0
    yield 0.8  # the main timer writes the key
    mid = grading.item_grade(item, 10)["params"]["exposure"]
    item.current_frame = 5
    yield 0.4
    synced = g.exposure
    log("grade_keyframes", r == {"FINISHED"} and len(item.keyframes) == 2 and 0.2 < mid < 0.8
        and abs(synced - grading.item_grade(item, 5)["params"]["exposure"]) < 1e-4,
        keys=[k.frame for k in item.keyframes], exposure_at_10=round(mid, 4), inspector_at_5=round(synced, 4))
    yield from shot("18_keyframes")
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.keyframe_clear()
    g.exposure = 0.0
    # --- scene cut detection on a clip with 3 shots
    with bpy.context.temp_override(**ctx()):
        cut_item = add_media(bpy.context, _make_cut_clip())
    st.media_index = len(st.media) - 1
    yield 1.5
    n0 = len(st.media)
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.detect_cuts()
    yield from _wait_job(runtime, "cuts", 120)
    st = bpy.context.scene.colorgd
    shots_ = [m for m in st.media if m.is_shot]
    ranges = [(m.range_in, m.range_out) for m in shots_]
    log("detect_cuts", r == {"FINISHED"} and len(shots_) == 3 and len(st.media) == n0 + 3
        and abs(ranges[1][0] - 24) <= 1 and abs(ranges[2][0] - 48) <= 1, ranges=ranges,
        report=bpy.context.window_manager.colorgd.cut_report)
    # every shot copies the source clip (read before the collection grows, not from freed memory)
    src_clip = next(m for m in st.media if not m.is_shot and m.filepath == shots_[0].filepath)
    keys = ("filepath", "kind", "width", "height", "fps_text", "frame_count", "codec", "input_space")
    log("shots_copy_source", all(getattr(s_, k) == getattr(src_clip, k) for s_ in shots_ for k in keys)
        and all(s_.grade.saturation == src_clip.grade.saturation for s_ in shots_),
        names=[s_.shot_name for s_ in shots_])
    # a shot plays / steps only inside its range
    st.media_index = n0 + 1
    yield 0.8
    sh = st.media[n0 + 1]
    with bpy.context.temp_override(area=area_of("TIMELINE"), **ctx()):
        bpy.ops.colorgd.frame_jump(end=True)
    end_ok = sh.current_frame == sh.range_out
    with bpy.context.temp_override(area=area_of("TIMELINE"), **ctx()):
        bpy.ops.colorgd.frame_jump(end=False)
    log("shot_range_bounds", end_ok and sh.current_frame == sh.range_in, cur=sh.current_frame,
        rng=(sh.range_in, sh.range_out))
    sh.grade.saturation = 0.0
    yield from shot("19_shot")
    # --- lightbox: every clip as a graded tile
    st.lightbox = True
    t0 = time.time()
    want = len([m for m in st.media if m.kind in ("VIDEO", "IMAGE", "RENDER")])
    while time.time() - t0 < 60:
        tiles = [k for k, v in runtime.thumb_np.items() if k.startswith("lb:") and isinstance(v, np.ndarray)]
        if len(tiles) >= want:
            break
        yield 0.3
    yield 0.5
    from colorgd.ui import lightbox
    k_shot = lightbox.tile_for(st, n0 + 1)
    k_src = lightbox.tile_for(st, n0 - 1)
    a1, a0 = runtime.thumb_np.get(k_shot), runtime.thumb_np.get(k_src)
    graded = isinstance(a1, np.ndarray) and float(np.std(a1 - a1.mean(axis=2, keepdims=True))) < 0.05
    log("lightbox", len(tiles) >= want and graded and isinstance(a0, np.ndarray), tiles=len(tiles), want=want)
    yield from shot("20_lightbox")
    st.lightbox = False
    yield 0.3
    # --- whole-video export with every shot's grade
    st.media_index = n0 - 1
    yield 0.5
    st.media[n0].grade.tnr_enabled = True          # shot 1 exports through the temporal noise reduction
    st.export.conform_shots = True
    st.export.use_range = False
    st.export.filename = "colorgd_conform"
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.export_video()
    wm = bpy.context.window_manager.colorgd
    t0 = time.time()
    while wm.export_running and time.time() - t0 < 180:
        yield 0.3
    yield 0.5
    out = st.export_history[-1].path if len(st.export_history) else ""
    sat_ok = None
    if out and os.path.exists(out):
        from colorgd.media import video_io as ff
        info = ff.probe(out)
        f30 = ff.grab_frame(info, 30, 160, 90)   # shot 2: desaturated
        f10 = ff.grab_frame(info, 10, 160, 90)   # shot 1: untouched
        chroma = lambda a: float(np.abs(a - a.mean(axis=2, keepdims=True)).mean())
        sat_ok = (chroma(f30), chroma(f10))
    log("export_conform_shots", r in ({"FINISHED"}, {"RUNNING_MODAL"}) and sat_ok is not None and sat_ok[0] < 0.5 * sat_ok[1],
        path=out, chroma_shot2_vs_shot1=sat_ok)
    st.export.conform_shots = False
    nfr = None
    if out and os.path.exists(out):
        nfr = ff.probe(out).frame_count
    log("export_with_temporal_nr", nfr == 72, frames=nfr)
    st.media[n0].grade.tnr_enabled = False
    # --- dissolves and fades split too
    with bpy.context.temp_override(**ctx()):
        add_media(bpy.context, _make_transition_clip())
    st.media_index = len(st.media) - 1
    yield 1.5
    n1 = len(st.media)
    st.cut_gradual = True
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.detect_cuts()
    yield from _wait_job(runtime, "cuts", 120)
    st = bpy.context.scene.colorgd
    new_shots = [(m.range_in, m.range_out) for m in st.media[n1:]]
    rep = dict((a, b) for a, b in json.loads(bpy.context.window_manager.colorgd.cut_report or "[]"))
    log("detect_dissolve_fade_wipe", r == {"FINISHED"} and len(new_shots) == 4
        and abs(new_shots[1][0] - 54) <= 3 and abs(new_shots[2][0] - 117) <= 4
        and abs(new_shots[3][0] - 162) <= 4 and rep.get("Hard cuts") == "0"
        and rep.get("Dissolves / fades / wipes") == "1 / 1 / 1", shots=new_shots, report=rep)
    # --- temporal NR in the viewer (paused frame, denoised in the background)
    st.media_index = 1
    yield 1.0
    vid = st.media[1]
    vid.current_frame = 30
    vid.grade.tnr_enabled = True
    t0 = time.time()
    from colorgd.media import tnr_preview
    while time.time() - t0 < 30 and not tnr_preview._CACHE:
        yield 0.3
    yield 0.8
    key = runtime.engine().src_key
    log("temporal_nr_preview", bool(tnr_preview._CACHE) and isinstance(key, tuple) and "tnr" in key,
        cached=len(tnr_preview._CACHE))
    vid.grade.tnr_enabled = False
    # --- colour chart calibration
    with bpy.context.temp_override(**ctx()):
        add_media(bpy.context, _make_chart_image())
    st.media_index = len(st.media) - 1
    yield 1.2
    st.chart_corners = (0.1, 0.9, 0.5, 0.9, 0.5, 0.5, 0.1, 0.5)     # somewhere wrong
    with bpy.context.temp_override(**ctx()):
        rd = bpy.ops.colorgd.chart_detect()
    yield 0.6
    from colorgd.core import color_chart as cc
    err = max(abs(a - b) for a, b in zip(st.chart_corners, [v for c in cc.DEFAULT_CORNERS for v in c]))
    log("chart_detect", rd == {"FINISHED"} and st.chart_mode and err < 0.01, corner_error=round(err, 4))
    yield from shot("21_chart_grid")
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.chart_calibrate()
    rows = json.loads(bpy.context.window_manager.colorgd.chart_report or "[]")
    cg = st.media[st.media_index].grade
    import re
    nums = [float(x) for x in re.findall(r"[\d.]+", " ".join(str(rw[1]) for rw in rows[1:3]))]
    log("chart_calibration", r == {"FINISHED"} and cg.calib_enabled and len(nums) >= 2 and nums[1] < nums[0]
        and nums[1] < 2.0, report=rows)
    yield 0.6
    yield from shot("22_chart_calibrated")
    # --- NR / skin beautify / gamut compression render on the GPU and change the image
    pre = _after(runtime)
    cg.nr_enabled = True
    cg.gamut_enabled = True
    cg.beauty_enabled = True
    yield 0.8
    post = _after(runtime)
    d = float(np.abs(post - pre).mean()) if pre is not None and post is not None else 0.0
    log("nr_beauty_gamut_preview", d > 1e-4 and runtime.engine().mode_label == "GPU", change=round(d, 5))
    cg.nr_enabled = cg.gamut_enabled = cg.beauty_enabled = False
    yield from shot("23_secondary_done")
def steps():
    colorgd = _register()
    log("loaded_from", True, path=os.path.dirname(colorgd.__file__))
    from colorgd import runtime
    from colorgd.integration import workspace
    from colorgd.operators.common import add_media
    log("register")
    yield 0.3
    w = win()
    w.screen  # noqa
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.toggle_studio()
    log("toggle_studio_on", r == {"FINISHED"})
    yield 2.5
    ok = runtime.is_studio_window(win()) and workspace.layout_ok(win().screen)
    log("layout_built", ok, areas=[(runtime.area_role(a), a.width, a.height) for a in win().screen.areas])
    log("event_loop_running", len(runtime.event_loops) > 0)
    yield from shot("01_empty_studio")
    with bpy.context.temp_override(**ctx()):
        it = add_media(bpy.context, IMG)
        it2 = add_media(bpy.context, VID)
    st = bpy.context.scene.colorgd
    st.media_index = 0
    log("import_media", len(st.media) == 2, video_frames=it2.frame_count, fps=it2.fps_text, audio=it2.has_audio,
        video_space=it2.input_space, video_assumed=it2.input_assumed)
    yield 1.5
    yield from shot("02_image_loaded")
    eng = runtime.engine()
    mean = -1.0
    if eng.after_tex is not None:
        from colorgd.gpu.texture_manager import texture_to_np
        mean = float(texture_to_np(eng.after_tex)[..., :3].mean())
    log("preview_engine", eng.mode_label == "GPU" and mean > 0.05, mode=eng.mode_label, ms=eng.last_ms, mean=mean)
    g = st.media[0].grade
    g.temperature = -18.0
    g.lift_m = -0.04
    g.gain_r, g.gain_b = 1.05, 0.97
    g.contrast = 1.15
    g.saturation = 58.0
    g.vignette_enabled = True
    g.curve_master.points[1].y = 0.97
    yield 1.0
    log("scopes_data", runtime.scope_cache.get("data") is not None)
    yield from shot("03_graded")
    st.compare_mode = "WIPE_V"
    yield 0.6
    yield from shot("04_wipe")
    st.compare_mode = "GRADED"
    st.media_tab = "PRESETS"
    yield 2.5
    yield from shot("05_presets")
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.preset_apply(preset_id=runtime.presets().search("teal")[0].id if runtime.presets().search("teal") else list(runtime.presets().presets)[0])
    log("preset_apply", r == {"FINISHED"}, preset=st.active_preset)
    st.grading_page = "PRIMARIES"
    st.curve_channel = "hue_sat"
    yield 0.8
    yield from shot("06_preset_applied")
    # stills export (GPU)
    st.export.directory = EXPORT_DIR
    for fmt, bits in (("PNG", "16"), ("JPEG", "8"), ("TIFF", "16"), ("OPEN_EXR", "32")):
        st.export.image_format, st.export.image_bits = fmt, bits
        with bpy.context.temp_override(**ctx()):
            r = bpy.ops.colorgd.export_image()
        log("export_image_" + fmt, r == {"FINISHED"}, path=st.export_history[-1].path if len(st.export_history) else "")
    # video
    st.media_index = 1
    st.media_tab = "MEDIA"
    yield 1.5
    yield from shot("07_video")
    eng = runtime.engine()
    vmean = -1.0
    if eng.after_tex is not None:
        from colorgd.gpu.texture_manager import texture_to_np
        vmean = float(texture_to_np(eng.after_tex)[..., :3].mean())
    raw = getattr(eng, "_src_raw", None)
    log("video_preview_not_black", vmean > 0.05, mean=vmean, packed=eng.gpu._packed_ok,
        src=str(getattr(raw, "dtype", None)))
    if bpy.app.use_event_simulate:
        yield from interaction_steps(st, runtime)
    with bpy.context.temp_override(**ctx(), area=area_of("TIMELINE")):
        r = bpy.ops.colorgd.play_toggle()
    log("play_start", r == {"FINISHED"} and runtime.playback["playing"])
    f0 = st.media[1].current_frame
    yield 1.5
    f1 = runtime.shown_frame(st.media[1])  # live playhead (written back on stop)
    with bpy.context.temp_override(**ctx(), area=area_of("TIMELINE")):
        bpy.ops.colorgd.play_toggle()
    log("playback_advanced", f1 > f0 + 10, frames=(f0, f1))
    yield from shot("08_video_played")
    g2 = st.media[1].grade
    g2.saturation = 70.0
    g2.grain_enabled = True
    st.export.use_range = True
    st.media[1].range_in, st.media[1].range_out = 10, 59
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.export_video("INVOKE_DEFAULT")
    log("export_video_started", r == {"RUNNING_MODAL"})
    t0 = time.time()
    while bpy.context.window_manager.colorgd.export_running and time.time() - t0 < 120:
        yield 0.25
    status = bpy.context.window_manager.colorgd.export_status
    vpath = st.export_history[-1].path if len(st.export_history) else ""
    ok = status.startswith("Finished") and os.path.isfile(vpath)
    info = {}
    if ok:
        from colorgd.media import video_io as ff
        vi = ff.probe(vpath)
        info = dict(frames=vi.frame_count, w=vi.width, h=vi.height, audio=vi.has_audio, codec=vi.codec)
        ok = ok and vi.frame_count == 50 and vi.has_audio
    log("export_video_done", ok, status=status, path=vpath, **info)
    # cancel test
    st.export.use_range = False
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.export_video("INVOKE_DEFAULT")
    yield 0.6
    job = runtime.export_job
    cpath = job.settings.path if job else ""
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.export_cancel()
    t0 = time.time()
    while bpy.context.window_manager.colorgd.export_running and time.time() - t0 < 20:
        yield 0.2
    log("export_cancel", not bpy.context.window_manager.colorgd.export_running and not os.path.exists(cpath),
        status=bpy.context.window_manager.colorgd.export_status)
    # LUT export
    lut = os.path.join(EXPORT_DIR, "grade.cube")
    with bpy.context.temp_override(**ctx()):
        r = bpy.ops.colorgd.export_lut(filepath=lut)
    log("export_lut", r == {"FINISHED"} and os.path.isfile(lut))
    # project roundtrip
    proj = os.path.join(EXPORT_DIR, "test_project.colorgd")
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.project_save(filepath=proj)
        st.media[0].grade.saturation = 10.0
        bpy.ops.colorgd.project_open(filepath=proj)
    log("project_roundtrip", abs(st.media[1].grade.saturation - 70.0) < 1e-4 and len(st.media) == 2)
    st.media_index = 0
    yield 0.8
    yield from shot("09_after_project_load")
    yield from tool_steps(st, runtime)
    st = bpy.context.scene.colorgd  # the Tool steps undo: older references to scene data are invalid now
    yield from secondary_steps(st, runtime)
    st = bpy.context.scene.colorgd
    # HDR10 clip: detected as Rec.2100 PQ, previewed tone mapped
    hdr = os.path.join(ROOT, "examples", "media", "colorgd_test_hdr10_pq.mp4")
    with bpy.context.temp_override(**ctx()):
        ih = add_media(bpy.context, hdr)
    st.media_index = len(st.media) - 1
    yield 2.0
    eng = runtime.engine()
    mean = -1.0
    if eng.after_tex is not None:
        from colorgd.gpu.texture_manager import texture_to_np
        a = texture_to_np(eng.after_tex)[..., :3]
        mean, peak = float(a.mean()), float(a.max())
    from colorgd.edition import STORE
    if STORE and bpy.app.version < (5, 0, 0):
        # Blender 4.x reads HDR video as 8-bit SDR: the clip must still open and show
        log("hdr_clip_preview", 0.03 < mean and peak <= 1.0 + 1e-4, space=ih.input_space, bits=ih.bit_depth,
            mean=mean, peak=peak, note="Blender 4.x: HDR read as SDR (Blender Extensions edition)")
    else:
        log("hdr_clip_preview", ih.input_space == "REC2100_PQ" and not ih.input_assumed and 0.03 < mean
            and peak <= 1.0 + 1e-4, space=ih.input_space, bits=ih.bit_depth, mean=mean, peak=peak)
    yield from shot("10_hdr10_clip")
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.toggle_studio()
    yield 1.0
    log("toggle_studio_off", not runtime.is_studio_window(win()), workspace=win().workspace.name)
    with bpy.context.temp_override(**ctx()):
        bpy.ops.colorgd.toggle_studio()
    yield 1.5
    log("toggle_studio_again", runtime.is_studio_window(win()) and workspace.layout_ok(win().screen))
    _unregister(colorgd)
    kc = bpy.context.window_manager.keyconfigs.addon
    left = [kmi.idname for km in kc.keymaps for kmi in km.keymap_items if kmi.idname.startswith("colorgd.")]
    log("unregister_keymap_clean", not left, left=left)
    names = sorted(w.name for w in bpy.data.workspaces)
    log("user_workspaces_untouched", "Layout" in names, workspaces=names)
    report["ok"] = all(s["ok"] for s in report["steps"])


_gen = None


def tick():
    global _gen
    try:
        if _gen is None:
            _gen = steps()
        return next(_gen)
    except StopIteration:
        pass
    except Exception:
        report["errors"].append(traceback.format_exc())
        traceback.print_exc()
    with open(os.path.join(OUT, "gui_report.json"), "w") as fh:
        json.dump(report, fh, indent=1)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
