"""Single source of truth for every grading parameter.

The schema drives:
* the Blender PropertyGroup (``props.py`` generates properties from it),
* JSON presets / project files (plain dicts keyed by ``key``),
* the parameter packer used by both GPU and CPU engines.

Values are stored in the same units the UI displays (DaVinci-style conventions:
Saturation 50 and Hue 50 are neutral, Offset 25 is neutral, Gain 1 is neutral).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1


@dataclass
class ParamDef:
    key: str
    kind: str  # float | int | bool | enum | color | string
    default: Any
    label: str
    description: str = ""
    group: str = ""
    min: Optional[float] = None
    max: Optional[float] = None
    soft_min: Optional[float] = None
    soft_max: Optional[float] = None
    step: float = 1.0
    precision: int = 3
    items: Sequence[Tuple[str, str, str]] = field(default_factory=tuple)


PARAMS: List[ParamDef] = []
_BY_KEY: Dict[str, ParamDef] = {}


def _p(key, kind, default, label, desc="", group="", mn=None, mx=None, smn=None, smx=None, step=1.0, prec=3, items=()):
    d = ParamDef(key, kind, default, label, desc, group, mn, mx, smn, smx, step, prec, tuple(items))
    PARAMS.append(d)
    _BY_KEY[key] = d
    return d


# --- White balance & exposure (linear) ---------------------------------------
_p("exposure", "float", 0.0, "Exposure", "Exposure in stops, applied in scene-linear light", "wb", -8, 8, -4, 4, 1, 2)
_p("temperature", "float", 0.0, "Temp", "Colour temperature: negative = cooler, positive = warmer", "wb", -100, 100, step=10, prec=1)
_p("tint", "float", 0.0, "Tint", "Tint: negative = green, positive = magenta", "wb", -100, 100, step=10, prec=2)

# --- Printer lights (film-lab points, scene-linear, part of the WB node) -----
PRINTER_POINT_STOPS = 1.0 / 12.0   # 1 point = 0.025 log10 exposure = 1/12 stop
for _c, _cl in (("r", "Red"), ("g", "Green"), ("b", "Blue"), ("m", "Master")):
    _p("print_%s" % _c, "float", 0.0, "%s Points" % _cl,
       "Printer lights, %s: film-lab exposure in printer points (1 point = 1/12 stop), applied in "
       "scene-linear light like a lab printer" % _cl.lower(), "printer", -60, 60, -24, 24, 1, 1)

# --- ASC CDL (Slope / Offset / Power / Saturation, start of the Primaries node) --
for _c, _cl in (("r", "Red"), ("g", "Green"), ("b", "Blue")):
    _p("cdl_slope_%s" % _c, "float", 1.0, "Slope %s" % _cl, "ASC CDL slope (multiplier), %s" % _cl.lower(),
       "cdl", 0.0, 10.0, 0.0, 2.0, 1, 4)
    _p("cdl_offset_%s" % _c, "float", 0.0, "Offset %s" % _cl, "ASC CDL offset (added), %s" % _cl.lower(),
       "cdl", -1.0, 1.0, -0.2, 0.2, 1, 4)
    _p("cdl_power_%s" % _c, "float", 1.0, "Power %s" % _cl, "ASC CDL power (exponent), %s" % _cl.lower(),
       "cdl", 0.05, 10.0, 0.2, 3.0, 1, 4)
_p("cdl_sat", "float", 1.0, "CDL Saturation", "ASC CDL saturation (Rec.709 luma weights)", "cdl", 0.0, 4.0, 0.0, 2.0, 1, 4)

# --- HDR source -> SDR output --------------------------------------------------
_p("hdr_tonemap", "bool", True, "HDR to SDR",
   "When an HDR (PQ / HLG) clip is shown or exported in an SDR space, roll the highlights above the "
   "shoulder smoothly into the SDR range instead of clipping them", "output")
_p("hdr_tonemap_knee", "float", 0.75, "Shoulder",
   "Level (1.0 = reference white) where the highlight roll-off starts. Lower = softer highlights, "
   "higher = more contrast", "output", 0.3, 0.98, prec=2)

# --- Primaries ---------------------------------------------------------------
_CH = (("r", "Red"), ("g", "Green"), ("b", "Blue"), ("m", "Master"))
for _w, _lab, _def, _mn, _mx, _smn, _smx, _desc in (
        ("lift", "Lift", 0.0, -2.0, 2.0, -0.5, 0.5, "Adjusts the shadows (blacks) while keeping white fixed"),
        ("gamma", "Gamma", 0.0, -2.0, 2.0, -0.5, 0.5, "Adjusts the midtones with a power curve"),
        ("gain", "Gain", 1.0, 0.0, 8.0, 0.0, 2.0, "Scales the highlights while keeping black fixed"),
        ("offset", "Offset", 25.0, -75.0, 125.0, 0.0, 50.0, "Shifts the whole signal (25 = neutral)")):
    for _c, _cl in _CH:
        _p("%s_%s" % (_w, _c), "float", _def, "%s %s" % (_lab, _cl),
           "%s - %s channel. %s" % (_lab, _cl, _desc), "primaries", _mn, _mx, _smn, _smx, 1, 2)

_p("contrast", "float", 1.0, "Contrast", "Contrast around the pivot point", "primaries", 0.0, 4.0, 0.0, 2.0, 1, 3)
_p("pivot", "float", 0.435, "Pivot", "Tonal centre for the contrast adjustment", "primaries", 0.0, 1.0, step=1, prec=3)
_p("midtone_detail", "float", 0.0, "Mid/Detail", "Local midtone contrast (detail). Applied in the Optics stage", "primaries", -100, 100, step=10, prec=2)
_p("color_boost", "float", 0.0, "Color Boost", "Saturates low-saturation areas more than saturated ones", "primaries", -100, 100, step=10, prec=2)
_p("shadows", "float", 0.0, "Shadows", "Brightens / darkens the shadow range", "primaries", -100, 100, step=10, prec=2)
_p("highlights", "float", 0.0, "Highlights", "Brightens / darkens the highlight range", "primaries", -100, 100, step=10, prec=2)
_p("saturation", "float", 50.0, "Saturation", "Overall saturation (50 = neutral)", "primaries", 0, 100, step=10, prec=2)
_p("hue", "float", 50.0, "Hue", "Rotates all hues (50 = neutral, 0/100 = -/+180 degrees)", "primaries", 0, 100, step=10, prec=2)
_p("lum_mix", "float", 100.0, "Lum Mix", "How much the RGB channel adjustments may change luminance", "primaries", 0, 100, step=10, prec=2)
_p("black_level", "float", 0.0, "Black Level", "Output black level", "primaries", -0.5, 0.5, step=1, prec=3)
_p("white_level", "float", 1.0, "White Level", "Output white level", "primaries", 0.5, 1.5, step=1, prec=3)

# --- Log wheels --------------------------------------------------------------
_p("log_low_range", "float", 0.333, "Low Range", "Upper border of the Shadow zone", "log", 0.0, 1.0, prec=3)
_p("log_high_range", "float", 0.55, "High Range", "Lower border of the Highlight zone", "log", 0.0, 1.0, prec=3)
for _z, _zl in (("sh", "Shadow"), ("mid", "Midtone"), ("hi", "Highlight"), ("off", "Offset")):
    for _c, _cl in _CH:
        _p("log_%s_%s" % (_z, _c), "float", 0.0, "%s %s" % (_zl, _cl),
           "Log wheel %s - %s channel offset" % (_zl, _cl), "log", -1.0, 1.0, -0.25, 0.25, 1, 3)

# --- HDR zone wheels (linear light, stops) -----------------------------------
HDR_ZONES = (("black", "Black", -7.0), ("dark", "Dark", -4.5), ("shadow", "Shadow", -2.2),
             ("light", "Light", 0.0), ("highlight", "Highlight", 2.2), ("specular", "Specular", 4.5))
for _z, _zl, _ev in HDR_ZONES:
    _p("hdr_%s_exp" % _z, "float", 0.0, "%s Exp" % _zl, "%s zone exposure in stops" % _zl, "hdr", -4, 4, prec=2)
    _p("hdr_%s_x" % _z, "float", 0.0, "%s X" % _zl, "%s zone colour balance (blue-yellow axis)" % _zl, "hdr", -1, 1, prec=3)
    _p("hdr_%s_y" % _z, "float", 0.0, "%s Y" % _zl, "%s zone colour balance (red-cyan axis)" % _zl, "hdr", -1, 1, prec=3)
_p("hdr_falloff", "float", 1.2, "Zone Falloff", "Width of the zone transitions in stops", "hdr", 0.3, 4.0, prec=2)

# --- Color mixer ---------------------------------------------------------------
MIXER_COLORS = (("red", "Red", 0.0), ("orange", "Orange", 30.0), ("yellow", "Yellow", 60.0), ("green", "Green", 120.0),
                ("aqua", "Aqua", 180.0), ("blue", "Blue", 240.0), ("purple", "Purple", 270.0), ("magenta", "Magenta", 300.0))
for _m, _ml, _deg in MIXER_COLORS:
    _p("mix_%s_hue" % _m, "float", 0.0, "Hue", "%s: hue shift" % _ml, "mixer", -100, 100, prec=1)
    _p("mix_%s_sat" % _m, "float", 0.0, "Saturation", "%s: saturation" % _ml, "mixer", -100, 100, prec=1)
    _p("mix_%s_lum" % _m, "float", 0.0, "Luminance", "%s: luminance" % _ml, "mixer", -100, 100, prec=1)

# --- HSL qualifier -------------------------------------------------------------
_p("qual_use_hue", "bool", True, "Hue", "Qualify by hue", "qualifier")
_p("qual_hue_center", "float", 20.0, "Hue Center", "Selected hue in degrees", "qualifier", 0, 360, prec=1)
_p("qual_hue_width", "float", 40.0, "Hue Width", "Width of the hue range in degrees", "qualifier", 0, 360, prec=1)
_p("qual_hue_soft", "float", 15.0, "Hue Softness", "Soft edge of the hue range in degrees", "qualifier", 0, 180, prec=1)
_p("qual_use_sat", "bool", True, "Sat", "Qualify by saturation", "qualifier")
_p("qual_sat_center", "float", 0.5, "Sat Center", "Selected saturation (0-1)", "qualifier", 0, 1, prec=3)
_p("qual_sat_width", "float", 1.0, "Sat Width", "Width of the saturation range", "qualifier", 0, 2, prec=3)
_p("qual_sat_soft", "float", 0.1, "Sat Softness", "Soft edge of the saturation range", "qualifier", 0, 1, prec=3)
_p("qual_use_lum", "bool", True, "Lum", "Qualify by luminance", "qualifier")
_p("qual_lum_center", "float", 0.5, "Lum Center", "Selected luminance (0-1)", "qualifier", 0, 1, prec=3)
_p("qual_lum_width", "float", 1.0, "Lum Width", "Width of the luminance range", "qualifier", 0, 2, prec=3)
_p("qual_lum_soft", "float", 0.1, "Lum Softness", "Soft edge of the luminance range", "qualifier", 0, 1, prec=3)
_p("qual_denoise", "float", 0.0, "Denoise", "Smooths the matte and removes weak speckles", "qualifier", 0, 100, prec=1)
_p("qual_clean_black", "float", 0.0, "Clean Black", "Pushes weak matte values to black", "qualifier", 0, 100, prec=1)
_p("qual_clean_white", "float", 0.0, "Clean White", "Pushes strong matte values to white", "qualifier", 0, 100, prec=1)
_p("qual_blur", "float", 0.0, "Blur Radius", "Matte blur radius", "qualifier", 0, 100, prec=1)
_p("qual_invert", "bool", False, "Invert", "Invert the selection", "qualifier")
_p("qual_hue_shift", "float", 0.0, "Hue Shift", "Hue rotation applied inside the selection (degrees)", "qualifier", -180, 180, prec=1)
_p("qual_saturation", "float", 1.0, "Saturation", "Saturation multiplier inside the selection", "qualifier", 0, 3, 0, 2, prec=3)
_p("qual_lum_gain", "float", 1.0, "Luminance", "Luminance multiplier inside the selection", "qualifier", 0, 3, 0, 2, prec=3)

# --- LUT -------------------------------------------------------------------------
_p("lut_path", "string", "", "LUT File", "Path of the .cube LUT", "lut")
_p("lut_strength", "float", 1.0, "LUT Strength", "Mix between ungraded and LUT result", "lut", 0, 1, prec=3)
_p("lut_interp", "enum", "TETRA", "Interpolation", "3D LUT interpolation", "lut",
   items=(("TETRA", "Tetrahedral", "Tetrahedral interpolation (smoother, recommended)"),
          ("TRILINEAR", "Trilinear", "Trilinear interpolation")))

# --- Colour effects --------------------------------------------------------------
_p("split_enabled", "bool", False, "Split Toning", "Enable split toning", "effects")
_p("split_shadow_color", "color", (0.25, 0.45, 0.65), "Shadow Color", "Shadow tone colour", "effects")
_p("split_shadow_amount", "float", 0.3, "Shadow Amount", "Strength of the shadow tone", "effects", 0, 2, 0, 1, prec=3)
_p("split_highlight_color", "color", (1.0, 0.72, 0.42), "Highlight Color", "Highlight tone colour", "effects")
_p("split_highlight_amount", "float", 0.3, "Highlight Amount", "Strength of the highlight tone", "effects", 0, 2, 0, 1, prec=3)
_p("split_balance", "float", 0.0, "Balance", "Moves the split point toward shadows (-) or highlights (+)", "effects", -1, 1, prec=3)
_p("tint_enabled", "bool", False, "Color Tint", "Enable colour tint", "effects")
_p("tint_color", "color", (1.0, 0.85, 0.7), "Tint Color", "Tint colour (luminance preserving)", "effects")
_p("tint_amount", "float", 0.2, "Tint Amount", "Tint strength", "effects", 0, 1, prec=3)
_p("filmlook_enabled", "bool", False, "Film Look", "Enable film look (filmic S-curve, highlight roll-off, colour crossover)", "effects")
_p("filmlook_amount", "float", 0.5, "Film Amount", "Film look strength", "effects", 0, 1, prec=3)
_p("vignette_enabled", "bool", False, "Vignette", "Enable vignette", "effects")
_p("vignette_amount", "float", 0.35, "Amount", "Darkening (positive) or brightening (negative) of the edges", "effects", -1, 1, prec=3)
_p("vignette_midpoint", "float", 0.55, "Midpoint", "Where the falloff starts", "effects", 0, 1, prec=3)
_p("vignette_roundness", "float", 0.6, "Roundness", "0 = follows the frame, 1 = circular", "effects", 0, 1, prec=3)
_p("vignette_feather", "float", 0.5, "Feather", "Softness of the falloff", "effects", 0.01, 1.5, prec=3)
_p("grain_enabled", "bool", False, "Film Grain", "Enable film grain", "effects")
_p("grain_amount", "float", 0.3, "Amount", "Grain strength", "effects", 0, 1, prec=3)
_p("grain_size", "float", 1.5, "Size", "Grain size in pixels at 1080p", "effects", 0.5, 8, prec=2)
_p("grain_response", "float", 0.6, "Luma Response", "Reduces grain in deep shadows and bright highlights", "effects", 0, 1, prec=3)
_p("grain_animated", "bool", True, "Animated", "New grain pattern every video frame", "effects")
_p("glow_enabled", "bool", False, "Glow", "Enable highlight glow", "effects")
_p("glow_intensity", "float", 0.4, "Intensity", "Glow intensity", "effects", 0, 4, 0, 2, prec=3)
_p("glow_radius", "float", 12.0, "Radius", "Glow radius (pixels at 1080p)", "effects", 0.5, 200, 1, 60, prec=1)
_p("glow_threshold", "float", 0.75, "Threshold", "Luminance above which areas glow", "effects", 0, 2, 0, 1, prec=3)
_p("glow_color", "color", (1.0, 1.0, 1.0), "Glow Color", "Glow tint", "effects")
_p("bloom_enabled", "bool", False, "Bloom", "Enable bloom (soft diffusion of the whole image)", "effects")
_p("bloom_intensity", "float", 0.25, "Intensity", "Bloom strength", "effects", 0, 1, prec=3)
_p("bloom_radius", "float", 40.0, "Radius", "Bloom radius (pixels at 1080p)", "effects", 1, 300, 5, 120, prec=1)
_p("halation_enabled", "bool", False, "Halation", "Enable film halation (red-orange glow around highlights)", "effects")
_p("halation_intensity", "float", 0.35, "Intensity", "Halation intensity", "effects", 0, 4, 0, 2, prec=3)
_p("halation_radius", "float", 8.0, "Radius", "Halation radius (pixels at 1080p)", "effects", 0.5, 100, 1, 40, prec=1)
_p("halation_threshold", "float", 0.7, "Threshold", "Luminance above which halation appears", "effects", 0, 2, 0, 1, prec=3)
_p("sharpen_enabled", "bool", False, "Sharpen", "Enable sharpening (unsharp mask)", "effects")
_p("sharpen_amount", "float", 0.5, "Amount", "Sharpen amount", "effects", 0, 4, 0, 2, prec=3)
_p("sharpen_radius", "float", 1.0, "Radius", "Sharpen radius (pixels at 1080p)", "effects", 0.3, 10, prec=2)
_p("softness_enabled", "bool", False, "Softness", "Enable softness (diffusion)", "effects")
_p("softness_amount", "float", 0.3, "Amount", "Softness amount", "effects", 0, 1, prec=3)
_p("softness_radius", "float", 3.0, "Radius", "Softness radius (pixels at 1080p)", "effects", 0.3, 40, prec=2)

# --- Camera calibration (colour chart) and gamut compression (scene-linear, start of the WB node) ---
_p("calib_enabled", "bool", False, "Chart Calibration", "Apply the colour-chart calibration matrix", "calib")
_p("calib_amount", "float", 1.0, "Amount", "Strength of the chart calibration", "calib", 0, 1, prec=3)
for _i in range(9):
    _p("calib_m%d" % _i, "float", 1.0 if _i in (0, 4, 8) else 0.0, "M%d%d" % (_i // 3, _i % 3),
       "Calibration matrix element (row %d, column %d), scene-linear" % (_i // 3, _i % 3), "calib", -4.0, 4.0, prec=4)
_p("gamut_enabled", "bool", False, "Gamut Compression",
   "Softly pull out-of-gamut and extremely saturated colours (neon, LED) back into range "
   "(ACES reference gamut compression method, scene-linear)", "gamut")
_p("gamut_threshold", "float", 0.8, "Threshold", "Saturation distance where compression starts (lower = more colours "
   "are touched)", "gamut", 0.5, 0.99, prec=3)
_p("gamut_power", "float", 1.2, "Roll-off", "Shape of the compression curve (higher = harder knee)", "gamut", 1.0, 3.0, prec=2)
_p("gamut_amount", "float", 1.0, "Amount", "Mix of the compressed result", "gamut", 0, 1, prec=3)

# --- Noise reduction and skin beautify (Optics & Finish node) -----------------------
_p("nr_enabled", "bool", False, "Noise Reduction", "Edge-preserving spatial noise reduction", "denoise")
_p("nr_amount", "float", 0.7, "Amount", "Noise reduction strength", "denoise", 0, 1, prec=3)
_p("nr_radius", "float", 1.5, "Radius", "Smoothing radius (pixels at 1080p)", "denoise", 0.5, 8, prec=2)
_p("nr_threshold", "float", 0.04, "Detail Keep", "Differences above this are treated as detail and kept "
   "(raise for noisier footage)", "denoise", 0.005, 0.3, prec=3)
TNR_FRAMES = (("1", "3 Frames", "Average with 1 frame before and after"),
              ("2", "5 Frames", "Average with 2 frames before and after"),
              ("3", "7 Frames", "Average with 3 frames before and after (strongest, slowest)"))
_p("tnr_enabled", "bool", False, "Temporal NR", "Temporal noise reduction: averages each pixel with the same "
   "point in neighbouring frames, following camera and object motion (video only)", "tnr")
_p("tnr_frames", "enum", "2", "Frames", "How many frames are averaged", "tnr", items=TNR_FRAMES)
_p("tnr_amount", "float", 0.8, "Amount", "Temporal noise reduction strength", "tnr", 0, 1, prec=3)
_p("tnr_threshold", "float", 0.05, "Motion Threshold", "Pixel differences above this count as motion and are "
   "not averaged (raise for noisier footage, lower if moving things smear)", "tnr", 0.005, 0.3, prec=3)
_p("tnr_motion", "bool", True, "Motion Compensation", "Line neighbouring frames up before averaging: the camera "
   "movement (pans, tilts, shake) and, block by block, moving objects, zoom and rotation (slower)", "tnr")
_p("beauty_enabled", "bool", False, "Skin Beautify", "Smooth skin texture only (eyes, hair and edges stay sharp)", "beauty")
_p("beauty_amount", "float", 0.5, "Amount", "Skin smoothing strength", "beauty", 0, 1, prec=3)
_p("beauty_radius", "float", 6.0, "Radius", "Size of the smoothed texture (pixels at 1080p)", "beauty", 1, 30, prec=1)
_p("beauty_detail", "float", 0.06, "Detail Keep", "Edges stronger than this stay sharp", "beauty", 0.01, 0.3, prec=3)
_p("beauty_hue_width", "float", 30.0, "Skin Range", "Width of the skin hue range in degrees", "beauty", 5, 90, prec=1)

# --- Power windows (shape masks with their own correction, start of the secondary group) ---
N_WINDOWS = 4
WINDOW_MAX_POINTS = 12
WINDOW_SHAPES = (("ELLIPSE", "Circle / Ellipse", "Elliptical window"), ("RECT", "Rectangle", "Rectangular window"),
                 ("GRADIENT", "Gradient", "Linear gradient (e.g. sky); the side above the line is selected"),
                 ("POLYGON", "Free Shape", "Polygon drawn by clicking points in the viewer"))
for _i in range(1, N_WINDOWS + 1):
    _g = "window%d" % _i
    _p("win%d_enabled" % _i, "bool", False, "Window %d" % _i, "Enable power window %d" % _i, _g)
    _p("win%d_shape" % _i, "enum", "ELLIPSE", "Shape", "Window shape", _g, items=WINDOW_SHAPES)
    _p("win%d_x" % _i, "float", 0.5, "Center X", "Horizontal position (0 = left, 1 = right)", _g, -0.5, 1.5, 0, 1, prec=3)
    _p("win%d_y" % _i, "float", 0.5, "Center Y", "Vertical position (0 = bottom, 1 = top)", _g, -0.5, 1.5, 0, 1, prec=3)
    _p("win%d_w" % _i, "float", 0.4, "Width", "Width as a fraction of the picture width", _g, 0.005, 3.0, 0.01, 1.5, prec=3)
    _p("win%d_h" % _i, "float", 0.5, "Height", "Height as a fraction of the picture height", _g, 0.005, 3.0, 0.01, 1.5, prec=3)
    _p("win%d_rot" % _i, "float", 0.0, "Rotation", "Rotation in degrees", _g, -180, 180, prec=1)
    _p("win%d_soft" % _i, "float", 0.3, "Softness", "Edge softness", _g, 0.0, 1.0, prec=3)
    _p("win%d_outside" % _i, "bool", False, "Outside", "Correct outside the window instead of inside", _g)
    _p("win%d_exposure" % _i, "float", 0.0, "Exposure", "Exposure inside the window, in stops", _g, -4, 4, prec=2)
    _p("win%d_contrast" % _i, "float", 1.0, "Contrast", "Contrast inside the window", _g, 0, 3, 0, 2, prec=3)
    _p("win%d_saturation" % _i, "float", 1.0, "Saturation", "Saturation inside the window", _g, 0, 3, 0, 2, prec=3)
    _p("win%d_color_x" % _i, "float", 0.0, "Balance X", "Colour balance (blue - yellow)", _g, -1, 1, prec=3)
    _p("win%d_color_y" % _i, "float", 0.0, "Balance Y", "Colour balance (green - magenta)", _g, -1, 1, prec=3)
    _p("win%d_points" % _i, "string", "", "Points", "Free-shape points as JSON [[x, y], ...]", _g)

# --- Adjustment stack --------------------------------------------------------------
STACK_NODES = (
    ("INPUT", "Input Transform", "Decodes the source into scene-linear light"),
    ("WB", "White Balance", "Exposure, Temperature and Tint in linear light"),
    ("HDR", "HDR Zones", "HDR zone wheels in linear light"),
    ("PRIMARIES", "Primaries", "Lift / Gamma / Gain / Offset, contrast, saturation"),
    ("LOG", "Log Wheels", "Shadow / Midtone / Highlight / Offset wheels"),
    ("CURVES", "Curves", "RGB, Hue and Luma curves"),
    ("MIXER", "Color Mixer", "Per-hue Hue / Saturation / Luminance"),
    ("QUALIFIER", "HSL Qualifier", "Secondary correction inside an HSL selection"),
    ("LUT", "LUT", "3D / 1D LUT"),
    ("LOOK", "Color Effects", "Split toning, colour tint, film look"),
    ("FX", "Optics & Finish", "Mid/Detail, sharpen, softness, glow, halation, bloom, vignette, grain"),
    ("OUTPUT", "Output Transform", "Encodes for the display / file"),
)
STACK_GROUP_A = ("PRIMARIES", "LOG", "CURVES", "MIXER")
STACK_GROUP_B = ("QUALIFIER", "LUT", "LOOK")
STACK_FIXED = ("INPUT", "WB", "HDR", "FX", "OUTPUT")
STACK_NO_MIX = ("INPUT", "OUTPUT")

for _n, _nl, _nd in STACK_NODES:
    _p("stack_%s_enabled" % _n.lower(), "bool", _n != "QUALIFIER", "%s Enabled" % _nl, "Enable the %s node" % _nl, "stack")
    if _n not in STACK_NO_MIX:
        _p("stack_%s_mix" % _n.lower(), "float", 1.0, "%s Mix" % _nl, "Blend of the %s node" % _nl, "stack", 0, 1, prec=3)
_p("stack_order_a", "string", ",".join(STACK_GROUP_A), "Order A", "Order of the primary nodes", "stack")
_p("stack_order_b", "string", ",".join(STACK_GROUP_B), "Order B", "Order of the secondary nodes", "stack")

# --- Curves --------------------------------------------------------------------------
CURVE_DEFS = (
    # key, label, periodic, neutral-y, default points
    ("master", "Master (Y)", False, None, [[0.0, 0.0], [1.0, 1.0]]),
    ("red", "Red", False, None, [[0.0, 0.0], [1.0, 1.0]]),
    ("green", "Green", False, None, [[0.0, 0.0], [1.0, 1.0]]),
    ("blue", "Blue", False, None, [[0.0, 0.0], [1.0, 1.0]]),
    ("hue_hue", "Hue vs Hue", True, 0.5, []),
    ("hue_sat", "Hue vs Sat", True, 0.5, []),
    ("hue_lum", "Hue vs Lum", True, 0.5, []),
    ("lum_sat", "Lum vs Sat", False, 0.5, [[0.0, 0.5], [1.0, 0.5]]),
    ("sat_sat", "Sat vs Sat", False, 0.5, [[0.0, 0.5], [1.0, 0.5]]),
)
CURVE_KEYS = tuple(c[0] for c in CURVE_DEFS)
CURVE_INFO = {c[0]: c for c in CURVE_DEFS}


def param(key: str) -> ParamDef:
    return _BY_KEY[key]


def has_param(key: str) -> bool:
    return key in _BY_KEY


def default_curves() -> Dict[str, Dict[str, Any]]:
    return {k: {"points": copy.deepcopy(pts), "smooth": True} for k, _l, _p_, _n, pts in CURVE_DEFS}


def default_grade() -> Dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "params": {d.key: (list(d.default) if d.kind == "color" else d.default) for d in PARAMS},
        "curves": default_curves(),
    }


def params_in_group(group: str) -> List[ParamDef]:
    return [d for d in PARAMS if d.group == group]


def clamp_value(d: ParamDef, v: Any) -> Any:
    if d.kind == "float":
        v = float(v)
        if d.min is not None:
            v = max(d.min, v)
        if d.max is not None:
            v = min(d.max, v)
        return v
    if d.kind == "int":
        return int(v)
    if d.kind == "bool":
        return bool(v)
    if d.kind == "color":
        return [max(0.0, min(10.0, float(x))) for x in list(v)[:3]]
    if d.kind == "enum":
        keys = [i[0] for i in d.items]
        return v if v in keys else d.default
    return str(v)


def normalize_grade(grade: Dict[str, Any]) -> Dict[str, Any]:
    """Return a complete, validated grade dict (missing keys filled with defaults)."""
    out = default_grade()
    params = (grade or {}).get("params", {})
    for k, v in params.items():
        if k in _BY_KEY:
            try:
                out["params"][k] = clamp_value(_BY_KEY[k], v)
            except (TypeError, ValueError):
                pass
    curves = (grade or {}).get("curves", {})
    for k, c in curves.items():
        if k in CURVE_INFO and isinstance(c, dict):
            pts = []
            for p in c.get("points", []):
                try:
                    pts.append([min(1.0, max(0.0, float(p[0]))), min(1.0, max(0.0, float(p[1])))])
                except (TypeError, ValueError, IndexError):
                    continue
            out["curves"][k] = {"points": pts, "smooth": bool(c.get("smooth", True))}
    out["params"]["stack_order_a"] = _valid_order(out["params"]["stack_order_a"], STACK_GROUP_A)
    out["params"]["stack_order_b"] = _valid_order(out["params"]["stack_order_b"], STACK_GROUP_B)
    return out


def _valid_order(s: str, group: Sequence[str]) -> str:
    items = [x.strip().upper() for x in str(s).split(",") if x.strip()]
    if sorted(items) != sorted(group):
        return ",".join(group)
    return ",".join(items)


def is_default_value(key: str, value: Any) -> bool:
    d = _BY_KEY[key]
    if d.kind == "float":
        return abs(float(value) - float(d.default)) < 1e-9
    if d.kind == "color":
        return all(abs(float(a) - float(b)) < 1e-9 for a, b in zip(value, d.default))
    return value == d.default


def curve_is_identity(key: str, curve: Dict[str, Any]) -> bool:
    _k, _l, periodic, neutral, default_pts = CURVE_INFO[key]
    pts = curve.get("points", [])
    if periodic:
        return all(abs(p[1] - 0.5) < 1e-6 for p in pts)
    if neutral is None:
        return all(abs(p[0] - p[1]) < 1e-6 for p in pts) and len(pts) >= 2 and \
            min(p[0] for p in pts) <= 1e-6 and max(p[0] for p in pts) >= 1 - 1e-6
    return all(abs(p[1] - neutral) < 1e-6 for p in pts)
