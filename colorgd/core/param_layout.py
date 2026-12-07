"""Packs a grade dict into the numeric form consumed by BOTH engines.

``pack_grade`` converts UI-unit parameters into a ``(NSLOTS, 4)`` float32 table
plus baked curve / hue / LUT tables.  The GPU uploads these arrays as textures;
the CPU pipeline reads the very same arrays.  Because unit conversion happens
exactly once, here, preview and export cannot drift apart.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import color_math as cm
from . import color_management as cmg
from . import curves as crv
from . import grade_schema as gs
from .lut_engine import LUTError, load_lut

F32 = np.float32

# ---------------------------------------------------------------------------
# Slot layout (also exported to GLSL as #defines)
# ---------------------------------------------------------------------------
_SLOT_NAMES = [
    "S_IO", "S_EN0", "S_EN1", "S_MIN0", "S_MIN1", "S_MIN2", "S_MOUT0", "S_MOUT1", "S_MOUT2",
    "S_WB", "S_HDRP", "S_HDR0", "S_HDR1", "S_HDR2", "S_HDR3", "S_HDR4", "S_HDR5",
    "S_ORDA", "S_ENA", "S_MIXA", "S_ORDB", "S_ENB", "S_MIXB",
    "S_LIFT", "S_GAMMA", "S_GAIN", "S_OFFSET", "S_PRIM1", "S_PRIM2", "S_PRIM3",
    "S_LOGR", "S_LOGSH", "S_LOGMID", "S_LOGHI", "S_LOGOFF",
    "S_CURVEF", "S_MIXERF", "S_QH", "S_QS", "S_QL", "S_QCLEAN", "S_QCORR",
    "S_LUT", "S_LUTMIN", "S_LUTMAX",
    "S_LOOKF", "S_SPLITSH", "S_SPLITHI", "S_SPLITB", "S_TINT", "S_FILM",
    "S_FXF", "S_GLOW", "S_HAL", "S_BLOOM", "S_VIG", "S_VIGF", "S_GRAIN", "S_DIMS",
    "S_BLUR0", "S_BLUR1", "S_BLUR2", "S_BLUR3", "S_BLUR4", "S_BLUR5", "S_BLUR6", "S_BLUR7", "S_BLUR8",
    "S_BLURTH", "S_TONE",
    "S_CDLS", "S_CDLO", "S_CDLP",
    "S_CAL0", "S_CAL1", "S_CAL2", "S_GAMUT", "S_NR", "S_BEAUTY", "S_WINF",
] + ["S_W%d%s" % (i, k) for i in range(gs.N_WINDOWS) for k in ("A", "B", "C", "D", "P0", "P1", "P2", "P3", "P4", "P5")]
SLOTS: Dict[str, int] = {n: i for i, n in enumerate(_SLOT_NAMES)}
NSLOTS = 128
WIN_STRIDE = 10  # slots per window
assert len(_SLOT_NAMES) <= NSLOTS
globals().update(SLOTS)

# Blur kinds (order == S_BLUR0..6 and GPU sampler order)
BLUR_KINDS = ("qual", "sharp", "soft", "detail", "glow", "hal", "bloom", "nr", "beauty")
BLUR_INDEX = {k: i for i, k in enumerate(BLUR_KINDS)}
MAX_BLUR_RADIUS = 30
DETAIL_SIGMA_1080 = 10.0

OPS_A = {"PRIMARIES": 0, "LOG": 1, "CURVES": 2, "MIXER": 3}
OPS_B = {"QUALIFIER": 0, "LUT": 1, "LOOK": 2}


def glsl_defines() -> str:
    lines = ["#define %s %d" % (n, i) for n, i in SLOTS.items()]
    for name in ("PQ_M1", "PQ_M2", "PQ_C1", "PQ_C2", "PQ_C3", "PQ_REF_NITS", "HLG_A", "HLG_B", "HLG_C", "HLG_REF"):
        lines.append("#define %s %.10f" % (name, getattr(cm, name)))
    for k, i in BLUR_INDEX.items():
        lines.append("#define BLUR_%s %d" % (k.upper(), i))
    lines.append("#define N_WINDOWS %d" % gs.N_WINDOWS)
    lines.append("#define WIN_STRIDE %d" % WIN_STRIDE)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
@dataclass
class BlurPlan:
    kind: str
    factor: int
    small_w: int
    small_h: int
    sigma: float
    weights: np.ndarray  # (2r+1,) float32
    threshold: Optional[float]

    @property
    def radius(self) -> int:
        return (len(self.weights) - 1) // 2


@dataclass
class PackContext:
    input_space: str = "SRGB"
    working: str = "DISPLAY"
    output_space: str = "SRGB"
    highlight: bool = False
    width: int = 1920
    height: int = 1080


@dataclass
class PackedGrade:
    params: np.ndarray
    curve_tex: np.ndarray  # (2, 1024, 4)
    hue_tex: np.ndarray    # (2, 360, 4)
    lut_tex: np.ndarray    # (h, w, 4)
    lut_kind: int
    blurs: Dict[str, BlurPlan]
    key: str
    width: int
    height: int
    grain_animated: bool = True
    warnings: List[str] = field(default_factory=list)

    def slot(self, name: str) -> np.ndarray:
        return self.params[SLOTS[name]]


def blur_plan(kind: str, sigma_1080: float, width: int, height: int, threshold: Optional[float] = None) -> Optional[BlurPlan]:
    sigma_px = float(sigma_1080) * height / 1080.0
    if sigma_px < 0.3:
        return None
    factor = max(1, int(sigma_px / 3.0))
    s = sigma_px / factor
    radius = min(int(math.ceil(3.0 * s)), MAX_BLUR_RADIUS)
    k = np.arange(-radius, radius + 1, dtype=np.float64)
    w = np.exp(-0.5 * (k / s) ** 2)
    w /= w.sum()
    return BlurPlan(kind, factor, -(-width // factor), -(-height // factor), s, w.astype(F32), threshold)


def _hue_turn_of_hsv(deg: float) -> float:
    import colorsys
    r, g, b = colorsys.hsv_to_rgb((deg % 360.0) / 360.0, 1.0, 1.0)
    cb, cr = cm.chroma_from_rgb(r, g, b)
    return (math.atan2(cr, cb) / (2 * math.pi)) % 1.0


MIXER_CENTERS = [(_m, _hue_turn_of_hsv(_deg)) for _m, _ml, _deg in gs.MIXER_COLORS]


def _periodic_piecewise(centers: List[Tuple[float, float]], samples: int) -> np.ndarray:
    pts = sorted(centers)
    xs = np.array([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    xs = np.concatenate([xs - 1, xs, xs + 1])
    ys = np.concatenate([ys, ys, ys])
    h = np.arange(samples, dtype=np.float64) / samples
    return np.interp(h, xs, ys).astype(F32)


def _grade_key(grade: Dict[str, Any], ctx: PackContext) -> str:
    blob = json.dumps([grade, ctx.__dict__], sort_keys=True, default=str)
    return hashlib.md5(blob.encode("utf-8")).hexdigest()


WINDOW_SHAPE_ID = {"ELLIPSE": 1.0, "RECT": 2.0, "GRADIENT": 3.0, "POLYGON": 4.0}


def window_points(text: str) -> List[Tuple[float, float]]:
    """Free-shape points of a window (JSON ``[[x, y], ...]``, 0..1 picture coordinates, y up)."""
    if not text:
        return []
    try:
        pts = json.loads(text)
        out = [(float(a), float(b)) for a, b in pts][:gs.WINDOW_MAX_POINTS]
    except (ValueError, TypeError):
        return []
    return out


def pack_windows(P: np.ndarray, p: Dict[str, Any]) -> int:
    """Pack the power windows into their slots. Returns the number of active windows."""
    n = 0
    for i in range(gs.N_WINDOWS):
        k = "win%d_" % (i + 1)
        base = SLOTS["S_W%dA" % i]
        shape = p[k + "shape"]
        pts = window_points(p[k + "points"]) if shape == "POLYGON" else []
        corr = (abs(float(p[k + "exposure"])) > 1e-9 or abs(float(p[k + "contrast"]) - 1.0) > 1e-9
                or abs(float(p[k + "saturation"]) - 1.0) > 1e-9 or abs(float(p[k + "color_x"])) > 1e-9
                or abs(float(p[k + "color_y"])) > 1e-9)
        on = bool(p[k + "enabled"]) and corr and (shape != "POLYGON" or len(pts) >= 3)
        P[base] = (WINDOW_SHAPE_ID[shape], float(p[k + "x"]), float(p[k + "y"]), float(on))
        P[base + 1] = (float(p[k + "w"]), float(p[k + "h"]), math.radians(float(p[k + "rot"])), float(p[k + "soft"]))
        dr, dg, db = cm.rgb_delta_from_chroma(float(p[k + "color_x"]) * 0.25, float(p[k + "color_y"]) * 0.25)
        e = float(p[k + "exposure"])
        P[base + 2] = (2.0 ** (e + dr * 4.0), 2.0 ** (e + dg * 4.0), 2.0 ** (e + db * 4.0), float(bool(p[k + "outside"])))
        P[base + 3] = (float(p[k + "contrast"]), float(p[k + "saturation"]), float(len(pts)), 0.0)
        flat = [c for pt in pts for c in pt] + [0.0] * (2 * gs.WINDOW_MAX_POINTS - 2 * len(pts))
        P[base + 4:base + 10] = np.array(flat, dtype=F32).reshape(6, 4)
        n += int(on)
    P[S_WINF] = (float(n), 0.0, 0.0, 0.0)
    return n


def printer_gains(p: Dict[str, Any]) -> Tuple[float, float, float]:
    """Scene-linear gains of the printer lights (points -> 2 ** (points / 12))."""
    m = float(p.get("print_m", 0.0))
    return tuple(2.0 ** ((float(p.get("print_%s" % c, 0.0)) + m) * gs.PRINTER_POINT_STOPS) for c in "rgb")


def neutral_grade() -> Dict[str, Any]:
    """Grade that shows the source through input + output transform only (Before view)."""
    g = gs.default_grade()
    for n, _l, _d in gs.STACK_NODES:
        if n not in ("INPUT", "OUTPUT"):
            g["params"]["stack_%s_enabled" % n.lower()] = False
    return g


def pack_grade(grade: Dict[str, Any], ctx: PackContext) -> PackedGrade:
    g = gs.normalize_grade(grade)
    p = g["params"]
    P = np.zeros((NSLOTS, 4), dtype=F32)
    warnings: List[str] = []

    def en(node: str) -> bool:
        return bool(p["stack_%s_enabled" % node.lower()])

    def mix(node: str) -> float:
        return float(p.get("stack_%s_mix" % node.lower(), 1.0))

    def changed(keys) -> bool:
        return any(not gs.is_default_value(k, p[k]) for k in keys)

    # --- IO --------------------------------------------------------------
    in_tf, m_in = cmg.input_transform(ctx.input_space)
    out_tf, m_out = cmg.output_transform(ctx.output_space)
    work_tf = cmg.working_transfer(ctx.working)
    P[S_IO] = (in_tf, work_tf, out_tf, 1.0 if np.allclose(m_in, np.eye(3), atol=1e-7) else 0.0)
    P[S_MIN0:S_MIN0 + 3, :3] = m_in
    P[S_MOUT0:S_MOUT0 + 3, :3] = m_out
    out_ident = 1.0 if np.allclose(m_out, np.eye(3), atol=1e-7) else 0.0
    tone_on = bool(p["hdr_tonemap"]) and cmg.is_hdr(ctx.input_space) and ctx.output_space in cmg.SDR_OUTPUTS
    P[S_TONE] = (1.0 if tone_on else 0.0, float(p["hdr_tonemap_knee"]), 0.0, 0.0)

    # --- white balance -----------------------------------------------------
    print_keys = ("print_r", "print_g", "print_b", "print_m")
    wb_active = changed(("exposure", "temperature", "tint") + print_keys)
    gr, gg, gb = cm.white_balance_gains(p["temperature"], p["tint"])
    ex = 2.0 ** float(p["exposure"])
    pl = printer_gains(p)
    P[S_WB] = (gr * ex * pl[0], gg * ex * pl[1], gb * ex * pl[2], mix("WB"))

    # --- chart calibration matrix and gamut compression (scene-linear) ------------
    M = np.array([float(p["calib_m%d" % i]) for i in range(9)], dtype=np.float64).reshape(3, 3)
    M = np.eye(3) + float(p["calib_amount"]) * (M - np.eye(3))
    cal_on = bool(p["calib_enabled"]) and not np.allclose(M, np.eye(3), atol=1e-7)
    P[S_CAL0:S_CAL0 + 3, :3] = M
    P[S_CAL0, 3] = float(cal_on)
    gam_on = bool(p["gamut_enabled"]) and float(p["gamut_amount"]) > 0.0
    P[S_GAMUT] = (float(gam_on), float(p["gamut_threshold"]), float(p["gamut_power"]), float(p["gamut_amount"]))

    # --- HDR ------------------------------------------------------------------
    hdr_keys = [k for k in (d.key for d in gs.params_in_group("hdr")) if k != "hdr_falloff"]
    hdr_active = changed(hdr_keys)
    P[S_HDRP] = (float(p["hdr_falloff"]), mix("HDR"), 1.0 if hdr_active else 0.0, 0.0)
    for i, (z, _zl, ev) in enumerate(gs.HDR_ZONES):
        dr, dg, db = cm.rgb_delta_from_chroma(float(p["hdr_%s_x" % z]), float(p["hdr_%s_y" % z]))
        e = float(p["hdr_%s_exp" % z])
        P[S_HDR0 + i] = (e + dr, e + dg, e + db, ev)

    P[S_EN0] = (1.0 if en("INPUT") else 0.0, 1.0 if (en("WB") and wb_active) else 0.0,
                1.0 if (en("HDR") and hdr_active) else 0.0, 0.0)  # FX flag set below

    # --- primaries ------------------------------------------------------------
    prim_keys = [d.key for d in gs.params_in_group("primaries") if d.key != "midtone_detail"]
    cdl_keys = [d.key for d in gs.params_in_group("cdl")]
    cdl_active = changed(cdl_keys)
    prim_active = changed(prim_keys) or cdl_active
    P[S_CDLS] = (float(p["cdl_slope_r"]), float(p["cdl_slope_g"]), float(p["cdl_slope_b"]), float(p["cdl_sat"]))
    P[S_CDLO] = (float(p["cdl_offset_r"]), float(p["cdl_offset_g"]), float(p["cdl_offset_b"]), float(cdl_active))
    P[S_CDLP] = (float(p["cdl_power_r"]), float(p["cdl_power_g"]), float(p["cdl_power_b"]), 0.0)
    lm, gm, gnm, om = (float(p["lift_m"]), float(p["gamma_m"]), float(p["gain_m"]), (float(p["offset_m"]) - 25.0) / 100.0)
    P[S_LIFT] = (float(p["lift_r"]) + lm, float(p["lift_g"]) + lm, float(p["lift_b"]) + lm, lm)
    P[S_GAMMA] = tuple(2.0 ** (-2.0 * v) for v in (float(p["gamma_r"]) + gm, float(p["gamma_g"]) + gm,
                                                    float(p["gamma_b"]) + gm, gm))
    P[S_GAIN] = (float(p["gain_r"]) * gnm, float(p["gain_g"]) * gnm, float(p["gain_b"]) * gnm, gnm)
    P[S_OFFSET] = ((float(p["offset_r"]) - 25.0) / 100.0 + om, (float(p["offset_g"]) - 25.0) / 100.0 + om,
                   (float(p["offset_b"]) - 25.0) / 100.0 + om, om)
    P[S_PRIM1] = (float(p["contrast"]), float(p["pivot"]), float(p["saturation"]) / 50.0,
                  (float(p["hue"]) - 50.0) / 50.0 * math.pi)
    P[S_PRIM2] = (float(p["color_boost"]) / 100.0, float(p["shadows"]) / 100.0 * 0.25,
                  float(p["highlights"]) / 100.0 * 0.25, float(p["lum_mix"]) / 100.0)
    P[S_PRIM3] = (float(p["black_level"]), float(p["white_level"]), 0.0, 0.0)

    # --- log wheels -------------------------------------------------------------
    log_active = changed([d.key for d in gs.params_in_group("log") if d.key not in ("log_low_range", "log_high_range")])
    P[S_LOGR] = (float(p["log_low_range"]), float(p["log_high_range"]), 0.0, 0.0)
    for slot, z in ((S_LOGSH, "sh"), (S_LOGMID, "mid"), (S_LOGHI, "hi"), (S_LOGOFF, "off")):
        m = float(p["log_%s_m" % z])
        P[slot] = (float(p["log_%s_r" % z]) + m, float(p["log_%s_g" % z]) + m, float(p["log_%s_b" % z]) + m, m)

    # --- curves -------------------------------------------------------------------
    curves = g["curves"]
    curve_tex = np.zeros((2, crv.CURVE_SAMPLES, 4), dtype=F32)
    hue_tex = np.zeros((2, crv.HUE_SAMPLES, 4), dtype=F32)
    ident = np.linspace(0.0, 1.0, crv.CURVE_SAMPLES, dtype=F32)
    rgb_active = False
    for ch, key in enumerate(("master", "red", "green", "blue")):
        c = curves[key]
        if gs.curve_is_identity(key, c):
            curve_tex[0, :, ch] = ident
        else:
            rgb_active = True
            curve_tex[0, :, ch] = crv.bake(c["points"], c["smooth"], False, None, crv.CURVE_SAMPLES)
    lvs_active = not gs.curve_is_identity("lum_sat", curves["lum_sat"])
    svs_active = not gs.curve_is_identity("sat_sat", curves["sat_sat"])
    curve_tex[1, :, 0] = 2.0 * crv.bake(curves["lum_sat"]["points"], curves["lum_sat"]["smooth"], False, 0.5, crv.CURVE_SAMPLES)
    curve_tex[1, :, 1] = 2.0 * crv.bake(curves["sat_sat"]["points"], curves["sat_sat"]["smooth"], False, 0.5, crv.CURVE_SAMPLES)
    hue_active = False
    for ch, key in enumerate(("hue_hue", "hue_sat", "hue_lum")):
        c = curves[key]
        if not gs.curve_is_identity(key, c):
            hue_active = True
        baked = crv.bake(c["points"], c["smooth"], True, 0.5, crv.HUE_SAMPLES)
        hue_tex[0, :, ch] = (baked - 0.5) if ch == 0 else baked * 2.0
    curves_active = rgb_active or hue_active or lvs_active or svs_active
    P[S_CURVEF] = (float(rgb_active), float(hue_active), float(lvs_active), float(svs_active))

    # --- mixer ----------------------------------------------------------------------
    mixer_keys = [d.key for d in gs.params_in_group("mixer")]
    mixer_active = changed(mixer_keys)
    for ch, (suffix, conv) in enumerate((("hue", lambda v: v / 100.0 * (30.0 / 360.0)),
                                         ("sat", lambda v: max(0.0, 1.0 + v / 100.0)),
                                         ("lum", lambda v: 1.0 + v / 100.0 * 0.5))):
        cen = [(t, conv(float(p["mix_%s_%s" % (m, suffix)]))) for m, t in MIXER_CENTERS]
        hue_tex[1, :, ch] = _periodic_piecewise(cen, crv.HUE_SAMPLES)
    P[S_MIXERF] = (float(mixer_active), 0.0, 0.0, 0.0)

    # --- group A order/enable/mix ---------------------------------------------------------
    order_a = [OPS_A[n] for n in p["stack_order_a"].split(",")]
    act_a = {"PRIMARIES": prim_active, "LOG": log_active, "CURVES": curves_active, "MIXER": mixer_active}
    P[S_ORDA] = order_a
    P[S_ENA] = [1.0 if (en(n) and act_a[n]) else 0.0 for n in ("PRIMARIES", "LOG", "CURVES", "MIXER")]
    P[S_MIXA] = [mix(n) for n in ("PRIMARIES", "LOG", "CURVES", "MIXER")]

    # --- qualifier ---------------------------------------------------------------------------
    qual_on = en("QUALIFIER")
    P[S_QH] = (float(p["qual_hue_center"]) / 360.0, float(p["qual_hue_width"]) / 720.0,
               float(p["qual_hue_soft"]) / 360.0, float(p["qual_use_hue"]))
    P[S_QS] = (float(p["qual_sat_center"]), float(p["qual_sat_width"]) * 0.5, float(p["qual_sat_soft"]), float(p["qual_use_sat"]))
    P[S_QL] = (float(p["qual_lum_center"]), float(p["qual_lum_width"]) * 0.5, float(p["qual_lum_soft"]), float(p["qual_use_lum"]))
    cb_ = float(p["qual_clean_black"]) / 100.0 * 0.9 + float(p["qual_denoise"]) / 100.0 * 0.1
    cw_ = float(p["qual_clean_white"]) / 100.0 * 0.9
    P[S_QCLEAN] = (cb_, cw_, float(p["qual_invert"]), 0.0)
    P[S_QCORR] = (math.radians(float(p["qual_hue_shift"])), float(p["qual_saturation"]), float(p["qual_lum_gain"]), 0.0)

    # --- power windows ------------------------------------------------------------------------
    pack_windows(P, p)

    # --- LUT ------------------------------------------------------------------------------------
    lut_kind = 0
    lut_tex = np.zeros((1, 1, 4), dtype=F32)
    lut = None
    if en("LUT") and p["lut_path"]:
        try:
            lut = load_lut(p["lut_path"])
        except LUTError as exc:
            warnings.append(str(exc))
    if lut is not None:
        n = lut.size
        if lut.kind == "3D":
            lut_kind = 2
            lut_tex = np.zeros((n, n * n, 4), dtype=F32)
            lut_tex[..., :3] = lut.table.reshape(n, n * n, 3)
        else:
            lut_kind = 1
            lut_tex = np.zeros((1, n, 4), dtype=F32)
            lut_tex[0, :, :3] = lut.table
        P[S_LUT] = (n, float(p["lut_strength"]), 1.0 if p["lut_interp"] == "TETRA" else 0.0, lut_kind)
        P[S_LUTMIN, :3] = lut.domain_min
        P[S_LUTMAX, :3] = [max(a + 1e-6, b) for a, b in zip(lut.domain_min, lut.domain_max)]
    else:
        P[S_LUTMAX, :3] = (1.0, 1.0, 1.0)

    # --- look effects ------------------------------------------------------------------------------
    split_on, tint_on, film_on = bool(p["split_enabled"]), bool(p["tint_enabled"]), bool(p["filmlook_enabled"])
    look_active = split_on or tint_on or film_on
    P[S_LOOKF] = (float(split_on), float(tint_on), float(film_on), 0.0)
    for slot, ck, ak in ((S_SPLITSH, "split_shadow_color", "split_shadow_amount"),
                         (S_SPLITHI, "split_highlight_color", "split_highlight_amount")):
        col = np.array(p[ck], dtype=np.float64)
        y = cm.KR * col[0] + cm.KG * col[1] + cm.KB * col[2]
        P[slot] = (*(col - y), float(p[ak]))
    P[S_SPLITB] = (float(p["split_balance"]), 0.0, 0.0, 0.0)
    tc = np.array(p["tint_color"], dtype=np.float64)
    ty = max(cm.KR * tc[0] + cm.KG * tc[1] + cm.KB * tc[2], 1e-4)
    P[S_TINT] = (*(tc / ty), float(p["tint_amount"]))
    P[S_FILM] = (float(p["filmlook_amount"]), 0.0, 0.0, 0.0)

    order_b = [OPS_B[n] for n in p["stack_order_b"].split(",")]
    lut_active = lut_kind > 0 and float(p["lut_strength"]) > 0.0
    P[S_ORDB] = order_b + [0]
    P[S_ENB] = [1.0 if qual_on else 0.0, 1.0 if (en("LUT") and lut_active) else 0.0,
                1.0 if (en("LOOK") and look_active) else 0.0, 0.0]
    P[S_MIXB] = [mix("QUALIFIER"), mix("LUT"), mix("LOOK"), 0.0]

    # --- optics & finish -------------------------------------------------------------------------------
    fx_on = en("FX")
    W, H = int(ctx.width), int(ctx.height)
    md = float(p["midtone_detail"]) / 100.0 * 1.5
    sharp = float(p["sharpen_amount"]) if p["sharpen_enabled"] else 0.0
    soft = float(p["softness_amount"]) if p["softness_enabled"] else 0.0
    glow = float(p["glow_intensity"]) if p["glow_enabled"] else 0.0
    hal = float(p["halation_intensity"]) if p["halation_enabled"] else 0.0
    bloom = float(p["bloom_intensity"]) if p["bloom_enabled"] else 0.0
    vig = bool(p["vignette_enabled"]) and abs(float(p["vignette_amount"])) > 0
    grain = bool(p["grain_enabled"]) and float(p["grain_amount"]) > 0
    nr = float(p["nr_amount"]) if p["nr_enabled"] else 0.0
    beauty = float(p["beauty_amount"]) if p["beauty_enabled"] else 0.0
    P[S_NR] = (nr, float(p["nr_threshold"]), 0.0, 0.0)
    P[S_BEAUTY] = (beauty, float(p["beauty_detail"]), cm.SKIN_HUE_DEG / 360.0, float(p["beauty_hue_width"]) / 720.0)
    P[S_FXF] = (md, sharp, soft, mix("FX"))
    gc = p["glow_color"]
    P[S_GLOW] = (gc[0] * glow, gc[1] * glow, gc[2] * glow, float(glow > 0))
    P[S_HAL] = (hal, float(hal > 0), 0.0, 0.0)
    P[S_BLOOM] = (bloom, float(bloom > 0), 0.0, 0.0)
    P[S_VIG] = (float(p["vignette_amount"]), float(p["vignette_midpoint"]), float(p["vignette_roundness"]),
                max(1e-3, float(p["vignette_feather"])))
    P[S_VIGF] = (float(vig), W / max(H, 1), 0.0, 0.0)
    P[S_GRAIN] = (float(p["grain_amount"]), float(round(max(0.25, float(p["grain_size"])) * 100.0)), float(p["grain_response"]), float(grain))
    P[S_DIMS] = (W, H, 0.0, 0.0)
    P[S_BLURTH] = (float(p["glow_threshold"]), float(p["halation_threshold"]), 0.0, 0.0)

    blurs: Dict[str, BlurPlan] = {}
    wanted = {}
    if qual_on:
        s = float(p["qual_blur"]) * 0.3 + float(p["qual_denoise"]) * 0.04
        if s > 0:
            wanted["qual"] = (s, None)
    if fx_on:
        if abs(md) > 1e-6:
            wanted["detail"] = (DETAIL_SIGMA_1080, None)
        if sharp > 0:
            wanted["sharp"] = (float(p["sharpen_radius"]), None)
        if soft > 0:
            wanted["soft"] = (float(p["softness_radius"]), None)
        if glow > 0:
            wanted["glow"] = (float(p["glow_radius"]), float(p["glow_threshold"]))
        if hal > 0:
            wanted["hal"] = (float(p["halation_radius"]), float(p["halation_threshold"]))
        if bloom > 0:
            wanted["bloom"] = (float(p["bloom_radius"]), None)
        if nr > 0:
            wanted["nr"] = (float(p["nr_radius"]), None)
        if beauty > 0:
            wanted["beauty"] = (float(p["beauty_radius"]), None)
    for kind, (sig, th) in wanted.items():
        plan = blur_plan(kind, sig, W, H, th)
        if plan is not None:
            blurs[kind] = plan
            P[S_BLUR0 + BLUR_INDEX[kind]] = (plan.factor, plan.small_w, plan.small_h, 1.0)

    fx_active = fx_on and (abs(md) > 1e-6 or sharp > 0 or soft > 0 or glow > 0 or hal > 0 or bloom > 0 or vig or grain
                           or nr > 0 or beauty > 0)
    P[S_EN0, 3] = float(fx_active)
    P[S_EN1] = (1.0 if en("OUTPUT") else 0.0, float(ctx.highlight and qual_on), float(qual_on), out_ident)

    return PackedGrade(P, curve_tex, hue_tex, lut_tex, lut_kind, blurs, _grade_key(g, ctx), W, H,
                       bool(p["grain_animated"]), warnings)
