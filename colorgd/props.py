"""Blender properties.  The grading properties are generated from ``core.grade_schema``.

Grades are stored per media item inside the scene (``scene.colorgd``), so they
are saved in the .blend file and participate in Blender's undo system.
"""
from __future__ import annotations

import json

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, PointerProperty, StringProperty)
from bpy.types import PropertyGroup

from .core import color_management as cmg
from .core import framing
from .core import hdr_metadata as hdr_meta
from .core import grade_schema as gs
from .core.auto_grade import AUTO_MODES
from .media.ffmpeg_tools import VIDEO_CODECS
from .media.proxy_manager import PREVIEW_QUALITY
from .presets.categories import CATEGORIES


# Enum item lists are built here, not inline in the annotations: with ``from __future__ import
# annotations`` Blender evaluates the annotation text, and on Python 3.11 (Blender 4.2-4.5) a
# comprehension there cannot see module names (NameError: cmg).
_FPS_ITEMS = [(v, v, "") for v in ("23.976", "24", "25", "29.97", "30", "50", "59.94", "60")]
_RESOLUTION_ITEMS = [
    ("SOURCE", "Source", "Source resolution"), ("PERCENT", "Percentage", "Percentage of the source"),
    ("CUSTOM", "Custom", "Any size")] + [(k, v[0], v[3]) for k, v in framing.RESOLUTIONS.items()]
_MASTERING_ITEMS = [(k, v[0], v[4]) for k, v in hdr_meta.MASTERING_PRESETS.items()] + [
    ("CUSTOM", "Custom", "Enter the primaries and luminance range of your mastering display"),
    ("NONE", "Don't Write", "No mastering display metadata")]
_WORKING_ITEMS = [(k, v[0], v[2]) for k, v in cmg.WORKING_ENCODINGS.items()]
_VIEWER_ITEMS = [(k, cmg.OUTPUT_SPACES[k].label, cmg.OUTPUT_SPACES[k].description)
                 for k in ("SRGB", "REC709", "GAMMA22", "DISPLAY_P3")]
_CURVE_ITEMS = [(k, lab, "") for k, lab, _p, _n, _d in gs.CURVE_DEFS]


def _redraw(self=None, context=None):
    from . import runtime
    runtime.request_redraw()


def _compare_ref_changed(self, context=None):
    # choosing the reference shot while only the graded image is shown: open a wipe so it is visible
    if self.compare_ref == "SHOT" and self.compare_mode == "GRADED":
        self.compare_mode = "WIPE_V"
    _redraw()


def _frame_changed(self=None, context=None):
    # only the viewer and the transport show the frame; scopes follow when
    # their (throttled) update arrives
    from . import runtime
    if self is not None and len(getattr(self, "keyframes", ())):
        from . import grading
        grading.sync_to_frame(self)  # the inspector shows the animated grade at the playhead
    runtime.request_redraw(["VIEWER", "TIMELINE"])


def _grade_edited(self=None, context=None):
    from . import runtime
    if not runtime.grade_syncing:
        runtime.grade_dirty = True
    runtime.request_redraw()


def _media_changed(self, context):
    from . import runtime
    runtime.on_media_changed()


# ---------------------------------------------------------------------------
# Curves
# ---------------------------------------------------------------------------
class ColorGDCurvePoint(PropertyGroup):
    x: FloatProperty(name="X", min=0.0, max=1.0, precision=4, update=_grade_edited, description="Input position")
    y: FloatProperty(name="Y", min=0.0, max=1.0, precision=4, update=_grade_edited, description="Output value")


class ColorGDCurve(PropertyGroup):
    points: CollectionProperty(type=ColorGDCurvePoint)
    smooth: BoolProperty(name="Smooth", default=True, update=_redraw,
                         description="Smooth (monotone spline) curve. Off = straight segments")
    active_index: IntProperty(default=0, min=0)


# ---------------------------------------------------------------------------
# Grade (generated)
# ---------------------------------------------------------------------------
def _make_prop(d: gs.ParamDef):
    common = dict(name=d.label, description=d.description)
    if d.kind == "float":
        kw = dict(common, default=float(d.default), precision=d.precision, update=_grade_edited,
                  step=max(1, int(d.step * 10)) if d.step else 3)
        if d.min is not None:
            kw["min"] = d.min
        if d.max is not None:
            kw["max"] = d.max
        kw["soft_min"] = d.soft_min if d.soft_min is not None else kw.get("min", -1e6)
        kw["soft_max"] = d.soft_max if d.soft_max is not None else kw.get("max", 1e6)
        return FloatProperty(**kw)
    if d.kind == "bool":
        return BoolProperty(default=bool(d.default), update=_grade_edited, **common)
    if d.kind == "enum":
        return EnumProperty(items=list(d.items), default=d.default, update=_grade_edited, **common)
    if d.kind == "color":
        return FloatVectorProperty(subtype="COLOR_GAMMA", size=3, min=0.0, max=10.0, soft_max=1.0,
                                   default=tuple(d.default), update=_grade_edited, **common)
    if d.key == "lut_path":
        return StringProperty(subtype="FILE_PATH", default="", update=_grade_edited, **common)
    return StringProperty(default=str(d.default), update=_grade_edited, **common)


_grade_ann = {d.key: _make_prop(d) for d in gs.PARAMS}
for _k in gs.CURVE_KEYS:
    _grade_ann["curve_" + _k] = PointerProperty(type=ColorGDCurve)
ColorGDGrade = type("ColorGDGrade", (PropertyGroup,), {"__annotations__": _grade_ann})


# ---------------------------------------------------------------------------
# Media pool
# ---------------------------------------------------------------------------
def _input_items(self, context):
    return cmg.enum_items(cmg.INPUT_SPACES)


class ColorGDKeyframe(PropertyGroup):
    frame: IntProperty(name="Frame", min=0)
    grade: StringProperty()


class ColorGDMediaItem(PropertyGroup):
    uid: StringProperty()
    filepath: StringProperty(name="File", subtype="FILE_PATH", description="Source media file (never modified)")
    kind: EnumProperty(name="Type", items=(("IMAGE", "Image", ""), ("VIDEO", "Video", ""), ("RENDER", "Render", "")))
    width: IntProperty(name="Width")
    height: IntProperty(name="Height")
    fps: FloatProperty(name="FPS", precision=3)
    fps_text: StringProperty()
    frame_count: IntProperty(name="Frames", default=1)
    duration: FloatProperty(name="Duration")
    file_size: FloatProperty(name="File Size")
    codec: StringProperty(name="Codec")
    bit_depth: IntProperty(name="Bit Depth", default=8)
    is_float: BoolProperty()
    has_audio: BoolProperty(name="Audio")
    audio_codec: StringProperty()
    input_space: EnumProperty(name="Input Color Space", items=cmg.enum_items(cmg.INPUT_SPACES), default="SRGB",
                              update=_redraw, description="Colour space of the source file")
    input_assumed: BoolProperty(default=True, description="The input colour space was assumed, not read from the file")
    current_frame: IntProperty(name="Frame", default=0, min=0, update=_frame_changed)
    range_in: IntProperty(name="In", default=0, min=0)
    range_out: IntProperty(name="Out", default=0, min=0)
    missing: BoolProperty()
    grade: PointerProperty(type=ColorGDGrade)
    keyframes: CollectionProperty(type=ColorGDKeyframe)
    tracks: StringProperty(description="Power window tracks (JSON)")
    is_shot: BoolProperty(default=False, description="A shot (frame range) of a longer video, made by scene detection")
    shot_name: StringProperty(name="Shot")


class ColorGDHistoryItem(PropertyGroup):
    path: StringProperty()
    kind: StringProperty()
    time: StringProperty()
    info: StringProperty()


_CODEC_ITEMS = [(k, v[0], "%s (%s)" % (v[0], v[1])) for k, v in VIDEO_CODECS.items()]


class ColorGDExportSettings(PropertyGroup):
    directory: StringProperty(name="Output Folder", subtype="DIR_PATH", default="//ColorGD_Export/",
                              description="Folder for exported files ('//' = next to the .blend file)")
    filename: StringProperty(name="File Name", default="{name}_graded",
                             description="Output name. {name} = source name, {preset} = active preset, {date} = date")
    engine: EnumProperty(name="Engine", default="AUTO", items=(
        ("AUTO", "Auto", "GPU when available, otherwise CPU"),
        ("GPU", "GPU", "Same shaders as the preview (fastest)"),
        ("CPU", "CPU", "Reference CPU engine (runs in the background for videos)")))
    color_space: EnumProperty(name="Output Space", default="AUTO",
                              items=[("AUTO", "Auto", "Stills: sRGB (EXR: Linear). Video: Rec.709, HDR video keeps its PQ / HLG space")] +
                              cmg.enum_items(cmg.OUTPUT_SPACES))
    image_format: EnumProperty(name="Format", default="PNG", items=(
        ("PNG", "PNG", "Lossless, 8 or 16 bit"), ("JPEG", "JPEG", "Lossy, 8 bit"),
        ("TIFF", "TIFF", "Uncompressed, 8 or 16 bit"), ("OPEN_EXR", "OpenEXR", "Float, linear")))
    image_bits: EnumProperty(name="Bit Depth", default="8", items=(("8", "8 bit", ""), ("16", "16 bit", ""), ("32", "32 bit float", "")))
    jpeg_quality: IntProperty(name="Quality", default=92, min=1, max=100)
    exr_codec: EnumProperty(name="EXR Codec", default="ZIP", items=(("ZIP", "ZIP", ""), ("PIZ", "PIZ", ""),
                                                                    ("DWAA", "DWAA", ""), ("NONE", "None", "")))
    video_container: EnumProperty(name="Container", default="MP4", items=(("MP4", "MP4", ""), ("MOV", "QuickTime MOV", "")))
    video_codec: EnumProperty(name="Codec", items=_CODEC_ITEMS, default="H264")
    video_bits: EnumProperty(name="Bit Depth", default="8", items=(("8", "8 bit", ""), ("10", "10 bit", "")))
    rate_mode: EnumProperty(name="Rate Control", default="CRF", items=(("CRF", "Quality (CRF)", "Constant quality"),
                                                                       ("BITRATE", "Bitrate", "Target bitrate")))
    crf: IntProperty(name="CRF", default=18, min=0, max=51, description="Lower = better quality. 18 is visually lossless")
    bitrate: FloatProperty(name="Bitrate (Mbit/s)", default=20.0, min=0.5, max=800.0)
    fps_mode: EnumProperty(name="Frame Rate", default="SOURCE", items=(("SOURCE", "Source", ""), ("CUSTOM", "Custom", "")))
    fps_custom: EnumProperty(name="FPS", default="25", items=_FPS_ITEMS)
    resolution_mode: EnumProperty(name="Resolution", default="SOURCE", items=_RESOLUTION_ITEMS)
    resolution_fit: EnumProperty(name="Fit", default="FIT", items=framing.FIT_MODES,
                                 description="How the source fills a delivery size with a different aspect ratio")
    resolution_percent: IntProperty(name="Scale %", default=50, min=5, max=400, subtype="PERCENTAGE")
    width: IntProperty(name="Width", default=1920, min=16, max=16384)
    height: IntProperty(name="Height", default=1080, min=16, max=16384)
    audio_mode: EnumProperty(name="Audio", default="AAC", items=(
        ("AAC", "AAC", "Re-encode audio to AAC"), ("COPY", "Copy", "Copy the source audio stream"),
        ("PCM", "PCM (MOV)", "Uncompressed audio"), ("NONE", "No Audio", "")))
    audio_bitrate: IntProperty(name="Audio kbit/s", default=320, min=64, max=512)
    use_range: BoolProperty(name="Export Range", default=False, description="Export only the In/Out range of the clip")
    conform_shots: BoolProperty(name="Whole Video with Shot Grades", default=False,
                                description="For a video split into shots: export the whole source, every shot with its "
                                            "own grade (one continuous file)")
    open_folder: BoolProperty(name="Open Folder When Done", default=False)
    # HDR10 static metadata (Rec.2100 PQ output, H.265)
    hdr_mastering: EnumProperty(
        name="Mastering Display", default="P3_1000",
        description="SMPTE ST 2086 mastering display colour volume written into HDR10 (PQ) H.265 video",
        items=_MASTERING_ITEMS)
    hdr_master_primaries: EnumProperty(name="Primaries", default="P3", items=(
        ("P3", "P3-D65", "DCI-P3 primaries, D65 white"), ("BT2020", "Rec.2020", "Rec.2020 primaries, D65 white")))
    hdr_master_max: FloatProperty(name="Max Luminance (nits)", default=1000.0, min=100.0, max=10000.0, precision=0,
                                  description="Peak luminance of the mastering display")
    hdr_master_min: FloatProperty(name="Min Luminance (nits)", default=0.0001, min=0.0, max=1.0, precision=4,
                                  description="Black level of the mastering display")
    hdr_light_level: EnumProperty(
        name="MaxCLL / MaxFALL", default="AUTO",
        description="CTA-861.3 content light level written into HDR10 (PQ) H.265 video",
        items=(("AUTO", "Measure", "Grade the export range once before encoding and measure MaxCLL / MaxFALL "
                                   "(the export takes about twice as long)"),
               ("MANUAL", "Manual", "Enter MaxCLL / MaxFALL yourself"),
               ("NONE", "Don't Write", "No content light level metadata")))
    hdr_max_cll: IntProperty(name="MaxCLL (nits)", default=1000, min=0, max=10000,
                             description="Maximum content light level: brightest pixel of the programme")
    hdr_max_fall: IntProperty(name="MaxFALL (nits)", default=400, min=0, max=10000,
                              description="Maximum frame-average light level of the programme")


# ---------------------------------------------------------------------------
# Scene state
# ---------------------------------------------------------------------------
class ColorGDSceneState(PropertyGroup):
    media: CollectionProperty(type=ColorGDMediaItem)
    media_index: IntProperty(name="Active Media", default=0, min=0, update=_media_changed)
    working_space: EnumProperty(name="Grading Space", default="DISPLAY", update=_redraw,
                                items=_WORKING_ITEMS)
    viewer_display: EnumProperty(name="Viewer Display", default="SRGB", update=_redraw,
                                 items=_VIEWER_ITEMS)
    compare_mode: EnumProperty(name="Compare", default="GRADED", update=_redraw, items=(
        ("GRADED", "Graded", "Show the graded result"),
        ("ORIGINAL", "Original", "Show the reference (before)"),
        ("WIPE_V", "Vertical Wipe", "Before left / after right"),
        ("WIPE_H", "Horizontal Wipe", "Before top / after bottom"),
        ("SIDE_BY_SIDE", "Side by Side", "Before and after next to each other")))
    compare_ref: EnumProperty(name="Reference", default="ORIGINAL", update=_compare_ref_changed, items=(
        ("ORIGINAL", "Original", "Ungraded source"), ("SNAP_A", "Grade A", "Snapshot A"),
        ("SNAP_B", "Grade B", "Snapshot B"), ("SNAP_C", "Grade C", "Snapshot C"),
        ("SHOT", "Reference Shot", "The Shot Match reference clip with its own grade")))
    wipe_pos: FloatProperty(name="Wipe", default=0.5, min=0.0, max=1.0, update=_redraw)
    bypass: BoolProperty(name="Bypass", default=False, update=_redraw, description="Temporarily show the ungraded image")
    highlight: BoolProperty(name="Highlight", default=False, update=_redraw,
                            description="Qualifier highlight: selection white, rest black")
    show_clipping: BoolProperty(name="Clipping", default=False, update=_redraw,
                                description="Show out-of-range values (magenta = over, blue = under)")
    snapshot_a: StringProperty()
    snapshot_b: StringProperty()
    snapshot_c: StringProperty()
    zoom: FloatProperty(name="Zoom", default=0.0, min=0.0, max=32.0, update=_redraw, description="0 = fit")
    pan_x: FloatProperty(default=0.0, update=_redraw)
    pan_y: FloatProperty(default=0.0, update=_redraw)
    grading_page: EnumProperty(name="Page", default="PRIMARIES", update=_redraw, items=(
        ("PRIMARIES", "Primaries", "Lift / Gamma / Gain / Offset colour wheels"),
        ("LOG", "Log", "Shadow / Midtone / Highlight / Offset log wheels"),
        ("HDR", "HDR", "HDR zone wheels"),
        ("MIXER", "Color Mixer", "Per-colour Hue / Saturation / Luminance")))
    curve_channel: EnumProperty(name="Curve", default="master", update=_redraw,
                                items=_CURVE_ITEMS)
    scope_mode: EnumProperty(name="Scope", default="WAVEFORM", update=_redraw, items=(
        ("WAVEFORM", "Waveform", "Luma waveform"), ("PARADE", "RGB Parade", "Red / Green / Blue waveforms"),
        ("VECTORSCOPE", "Vectorscope", "Chroma distribution"), ("HISTOGRAM", "Histogram", "RGB + luma histogram")))
    scope_gain: FloatProperty(name="Brightness", default=1.0, min=0.2, max=4.0, update=_redraw)
    media_tab: EnumProperty(name="Library", default="MEDIA", update=_redraw, items=(
        ("MEDIA", "Media", "Media pool"), ("PRESETS", "Presets", "Preset library"),
        ("GALLERY", "Gallery", "Snapshots and auto-grade variations")))
    preset_search: StringProperty(name="Search", default="", update=_redraw, options={"TEXTEDIT_UPDATE"})
    preset_category: EnumProperty(name="Category", default="ALL", update=_redraw,
                                  items=[("ALL", "All Categories", "")] + list(CATEGORIES))
    preset_favorites: BoolProperty(name="Favorites", default=False, update=_redraw, description="Show favourites only")
    preset_apply_mode: EnumProperty(name="Apply", default="REPLACE", items=(
        ("REPLACE", "Replace", "Replace the current grade"), ("MIX", "Mix", "Blend into the current grade")))
    preset_strength: FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0, subtype="FACTOR")
    active_preset: StringProperty()
    auto_mode: EnumProperty(name="Mode", items=AUTO_MODES, default="NATURAL")
    auto_strength: FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0, subtype="FACTOR")
    # --- Tool tab: shot match, exposure / framing aids --------------------------------
    match_ref_uid: StringProperty(name="Reference Shot", default="",
                                  description="Clip that other shots are matched to")
    match_strength: FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0, subtype="FACTOR",
                                  description="How much of the solved match is applied")
    match_saturation: BoolProperty(name="Match Saturation", default=True,
                                   description="Also match the overall saturation of the reference")
    false_color: BoolProperty(name="False Color", default=False, update=_redraw,
                              description="Exposure false colour: shows the graded signal level of every pixel as "
                                          "a colour band (see the legend)")
    guide_aspect: EnumProperty(name="Aspect Guide", default="NONE", update=_redraw, items=framing.GUIDE_ASPECTS)
    guide_opacity: FloatProperty(name="Mask Opacity", default=0.85, min=0.0, max=1.0, subtype="FACTOR", update=_redraw)
    guide_safe: BoolProperty(name="Safe Areas", default=False, update=_redraw,
                             description="Action safe (93%) and title safe (90%) frames")
    guide_thirds: BoolProperty(name="Rule of Thirds", default=False, update=_redraw)
    guide_center: BoolProperty(name="Centre Cross", default=False, update=_redraw)
    lightbox: BoolProperty(name="Lightbox", default=False, update=_redraw,
                           description="Show every clip / shot graded, side by side")
    lightbox_size: FloatProperty(name="Tile Size", default=240.0, min=120.0, max=480.0, update=_redraw)
    window_active: IntProperty(name="Active Window", default=1, min=1, max=gs.N_WINDOWS, update=_redraw)
    window_overlay: BoolProperty(name="Show Window Outline", default=True, update=_redraw,
                                 description="Draw the active power window and its handles in the viewer")
    window_draw: BoolProperty(name="Draw Shape", default=False, update=_redraw,
                              description="Click in the viewer to add points to the free shape; right-click or Esc ends")
    track_mode: EnumProperty(name="Track", default="SIMILARITY", items=(
        ("POSITION", "Position", "Follow one point: the window moves, its size and angle stay"),
        ("SIMILARITY", "Position, Scale, Rotation", "Follow many points: the window moves, grows / shrinks and "
                                                   "turns with the object"),
        ("PERSPECTIVE", "Perspective", "Also follow perspective (a plane seen at a changing angle). Free shapes "
                                       "bend with it; circles / rectangles use position, scale and rotation")))
    keyframe_ease: BoolProperty(name="Smooth", default=True, update=_redraw,
                                description="Ease in / out between keyframes (off = linear)")
    chart_mode: BoolProperty(name="Place Chart", default=False, update=_redraw,
                             description="Show the 24-patch grid in the viewer; drag its corners onto the chart")
    chart_corners: FloatVectorProperty(size=8, default=(0.3, 0.7, 0.7, 0.7, 0.7, 0.3, 0.3, 0.3), update=_redraw)
    cut_sensitivity: FloatProperty(name="Sensitivity", default=0.5, min=0.0, max=1.0, subtype="FACTOR",
                                   description="Higher finds softer cuts (and risks false ones)")
    cut_gradual: BoolProperty(name="Dissolves & Fades", default=True,
                              description="Also split at dissolves and at fades through black / white "
                                          "(the boundary is the middle of the transition)")
    cut_min_shot: IntProperty(name="Min Shot Length", default=8, min=2, max=200,
                              description="Shortest shot in frames; closer cuts are merged")
    printer_step: EnumProperty(name="Step", default="1", items=(
        ("1", "1 pt", "One printer point (1/12 stop)"), ("2", "2 pt", "Two printer points"),
        ("3", "3 pt", "Three printer points (1/4 stop)"), ("6", "6 pt", "Six printer points (1/2 stop)")),
        description="Printer light step of the buttons and the numpad keys")
    cdl_format: EnumProperty(name="Format", default="CDL", items=(
        ("CDL", ".cdl", "ColorDecisionList"), ("CC", ".cc", "Single ColorCorrection"),
        ("CCC", ".ccc", "ColorCorrectionCollection (one entry per clip)")))
    qc_legal: EnumProperty(name="QC Standard", default="EBU_R103", items=(
        ("EBU_R103", "EBU R103", "Broadcast: RGB -5..105 %, luma -1..103 %, at most 1 % of the picture outside"),
        ("STRICT", "Strict 0-100 %", "Web / streaming: every pixel inside 0..100 %")))
    playback_speed: EnumProperty(name="Speed", default="1", update=_redraw, items=(
        ("0.25", "0.25x", ""), ("0.5", "0.5x", ""), ("1", "1x", ""), ("2", "2x", ""), ("4", "4x", "")))
    loop: BoolProperty(name="Loop", default=True)
    export: PointerProperty(type=ColorGDExportSettings)
    export_history: CollectionProperty(type=ColorGDHistoryItem)
    render_grade_enabled: BoolProperty(name="Grade Render Output", default=False,
                                       description="After Blender saves a rendered frame (F12 + save, or animation "
                                                   "render), write a graded copy next to it using the exact ColorGD "
                                                   "pipeline. Blender's own file is not changed")
    render_grade_uid: StringProperty(name="Grade From", default="",
                                     description="Clip whose grade is used (empty = active clip)")
    render_grade_suffix: StringProperty(name="Suffix", default="_colorgd")
    project_path: StringProperty(name="Project", subtype="FILE_PATH")
    project_name: StringProperty(name="Project Name", default="Untitled")

    def active_item(self):
        if 0 <= self.media_index < len(self.media):
            return self.media[self.media_index]
        return None

    def snapshot(self, key: str) -> str:
        return getattr(self, "snapshot_" + key.lower()[-1], "")


class ColorGDVariation(PropertyGroup):
    mode: StringProperty()
    label: StringProperty()
    grade_json: StringProperty()
    icon_key: StringProperty()


class ColorGDWindowState(PropertyGroup):
    export_running: BoolProperty(default=False)
    export_progress: FloatProperty(default=0.0, subtype="PERCENTAGE", min=0, max=100)
    export_status: StringProperty()
    status: StringProperty()
    analysis: StringProperty()
    match_report: StringProperty()
    cdl_report: StringProperty()
    chart_report: StringProperty()
    cut_report: StringProperty()
    track_status: StringProperty()
    qc_report: StringProperty()
    variations: CollectionProperty(type=ColorGDVariation)
    preset_name: StringProperty(name="Name", default="My Preset")
    preset_description: StringProperty(name="Description", default="")
    preset_category: EnumProperty(name="Category", items=list(CATEGORIES), default="CUSTOM")


CLASSES = (ColorGDCurvePoint, ColorGDCurve, ColorGDGrade, ColorGDKeyframe, ColorGDMediaItem, ColorGDHistoryItem,
           ColorGDExportSettings, ColorGDSceneState, ColorGDVariation, ColorGDWindowState)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.colorgd = PointerProperty(type=ColorGDSceneState)
    bpy.types.WindowManager.colorgd = PointerProperty(type=ColorGDWindowState)


def unregister():
    del bpy.types.WindowManager.colorgd
    del bpy.types.Scene.colorgd
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)


# ---------------------------------------------------------------------------
# dict <-> property bridge
# ---------------------------------------------------------------------------
def grade_to_dict(pg) -> dict:
    params = {}
    for d in gs.PARAMS:
        v = getattr(pg, d.key)
        if d.kind == "color":
            v = [float(x) for x in v]
        elif d.kind == "float":
            v = float(v)
        params[d.key] = v
    curves = {}
    for k in gs.CURVE_KEYS:
        c = getattr(pg, "curve_" + k)
        pts = [[p.x, p.y] for p in c.points]
        if not pts and not gs.CURVE_INFO[k][2]:
            pts = [list(p) for p in gs.CURVE_INFO[k][4]]
        curves[k] = {"points": pts, "smooth": bool(c.smooth)}
    return {"schema": gs.SCHEMA_VERSION, "params": params, "curves": curves}


def dict_to_grade(pg, grade: dict) -> None:
    g = gs.normalize_grade(grade)
    for d in gs.PARAMS:
        v = g["params"][d.key]
        try:
            if getattr(pg, d.key) != v if d.kind != "color" else True:
                setattr(pg, d.key, v)
        except (TypeError, ValueError):
            pass
    for k in gs.CURVE_KEYS:
        set_curve(getattr(pg, "curve_" + k), g["curves"][k])


def set_curve(cpg, curve: dict) -> None:
    cpg.points.clear()
    for x, y in sorted(curve.get("points", []), key=lambda p: p[0]):
        p = cpg.points.add()
        p.x, p.y = float(x), float(y)
    cpg.smooth = bool(curve.get("smooth", True))


def init_grade(pg) -> None:
    """Fill a freshly created grade with default curves."""
    for k in gs.CURVE_KEYS:
        set_curve(getattr(pg, "curve_" + k), gs.default_curves()[k])


def grade_json(pg) -> str:
    return json.dumps(grade_to_dict(pg))
