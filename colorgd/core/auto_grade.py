"""Smart Auto Grade: rule-based grading driven by measured image statistics.

This is *image analysis*, not machine learning.  ``analyze`` measures the
image (exposure, histogram, contrast, white balance, saturation, shadow /
highlight distribution, colour balance); ``auto_grade`` derives a neutral
correction by measuring the real pipeline output and iterating, then layers a
style on top.  The ``Analyzer`` protocol allows an ML model to be plugged in
later without changing callers.
"""
from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import color_math as cm
from . import grade_schema as gs
from .color_pipeline import render
from .param_layout import PackContext, pack_grade

F32 = np.float32

AUTO_MODES = (
    ("NATURAL", "Natural Correction", "Neutral exposure, white balance, contrast and saturation"),
    ("CINEMATIC", "Cinematic", "Teal/orange separation, filmic contrast, gentle vignette"),
    ("WARM_CINEMA", "Warm Cinema", "Warm, golden cinematic look"),
    ("COOL_CINEMA", "Cool Cinema", "Cool, blue cinematic look"),
    ("MOODY", "Moody", "Darker, desaturated, dramatic"),
    ("VIBRANT", "Vibrant", "Rich, saturated colour"),
    ("SOFT_FILM", "Soft Film", "Low contrast, faded blacks, soft film texture"),
    ("HIGH_CONTRAST", "High Contrast", "Punchy contrast"),
    ("BALANCED_PRO", "Balanced Professional", "Clean commercial balance with added detail"),
    ("VINTAGE", "Vintage", "Faded, warm, grainy vintage film"),
)
VARIATIONS = ("NATURAL", "CINEMATIC", "WARM_CINEMA", "MOODY", "HIGH_CONTRAST")


@dataclass
class ImageStats:
    mean_luma: float
    median_luma: float
    log_avg_luma: float
    p01: float
    p99: float
    contrast: float
    clipped_shadows: float
    clipped_highlights: float
    shadow_fraction: float
    highlight_fraction: float
    mean_saturation: float
    balance_cb: float
    balance_cr: float
    wb_rgb: Tuple[float, float, float]
    wb_temperature: float
    wb_tint: float
    exposure_stops: float
    histogram: List[float]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _display(src: np.ndarray, input_space: str) -> Tuple[np.ndarray, np.ndarray]:
    g = gs.default_grade()
    h, w = src.shape[:2]
    out = render(src, pack_grade(g, PackContext(input_space=input_space, width=w, height=h)), threads=1)
    lin = cm.decode(out, cm.TF_SRGB)
    return out, lin


def analyze(src: np.ndarray, input_space: str = "SRGB") -> ImageStats:
    disp, lin = _display(src, input_space)
    y = np.clip(cm.luma(disp), 0.0, 1.0)
    ylin = np.maximum(cm.luma(lin), 1e-5)
    p01, p50, p99 = (float(v) for v in np.percentile(y, [1.0, 50.0, 99.0]))
    _yy, cb, cr = cm.to_ycc(np.clip(disp, 0, 1))
    chroma = np.sqrt(cb * cb + cr * cr)
    # grey-world on mid-tone, low-chroma pixels (likely neutral surfaces)
    mask = (y > 0.12) & (y < 0.88) & (chroma < np.percentile(chroma, 40))
    if mask.sum() < 64:
        mask = (y > 0.05) & (y < 0.95)
    if mask.sum() < 64:
        mask = np.ones_like(y, dtype=bool)
    avg = lin[mask].mean(axis=0)
    t, n = cm.solve_white_balance(tuple(float(v) for v in avg))
    # confidence drops when even the most neutral pixels are clearly coloured (scene colour, not a cast)
    a_disp = cm.encode(avg.astype(F32), cm.TF_SRGB)
    _ay, acb, acr = cm.to_ycc(a_disp[None, :])
    conf = float(np.clip(1.0 - math.hypot(float(acb[0]), float(acr[0])) / 0.12, 0.25, 1.0))
    t, n = t * conf, n * conf
    log_avg = float(np.exp(np.mean(np.log(ylin))))
    hist = np.bincount(np.round(y.ravel() * 63).astype(np.int64), minlength=64)[:64].astype(float)
    hist = (hist / max(hist.sum(), 1)).tolist()
    return ImageStats(
        mean_luma=float(y.mean()), median_luma=p50, log_avg_luma=log_avg, p01=p01, p99=p99,
        contrast=float(y.std()), clipped_shadows=float((y <= 0.004).mean()), clipped_highlights=float((y >= 0.996).mean()),
        shadow_fraction=float((y < 0.15).mean()), highlight_fraction=float((y > 0.85).mean()),
        mean_saturation=float(chroma.mean()), balance_cb=float(cb.mean()), balance_cr=float(cr.mean()),
        wb_rgb=(float(avg[0]), float(avg[1]), float(avg[2])), wb_temperature=float(t), wb_tint=float(n),
        exposure_stops=float(np.clip(math.log2(0.18 / max(float(np.median(ylin)), 1e-4)), -4, 4)), histogram=hist)


def _measure(src, grade, input_space) -> np.ndarray:
    h, w = src.shape[:2]
    out = render(src, pack_grade(grade, PackContext(input_space=input_space, width=w, height=h)), threads=1)
    return np.clip(out, 0.0, 1.0)


def natural_correction(src: np.ndarray, input_space: str, stats: Optional[ImageStats] = None,
                       strength: float = 1.0) -> Dict[str, Any]:
    stats = stats or analyze(src, input_space)
    g = gs.default_grade()
    p = g["params"]
    # 1) white balance (slightly conservative so intentional colour casts survive)
    p["temperature"] = float(np.clip(stats.wb_temperature * 0.8, -45, 45))
    p["tint"] = float(np.clip(stats.wb_tint * 0.8, -45, 45))
    # 2) exposure: bring the median toward middle grey (display ~0.45)
    target = 0.45
    if stats.median_luma > 1e-3:
        lin_med = cm.decode(np.array([stats.median_luma], F32), cm.TF_SRGB)[0]
        lin_tgt = cm.decode(np.array([target], F32), cm.TF_SRGB)[0]
        p["exposure"] = float(np.clip(math.log2(lin_tgt / max(lin_med, 1e-4)) * 0.7, -2.0, 2.0))
    # 3) black / white points measured on the real pipeline output
    out = _measure(src, g, input_space)
    y = cm.luma(out)
    b, w = (float(v) for v in np.percentile(y, [0.5, 99.5]))
    bt = min(0.02, b)
    wt = max(0.97, min(w, 1.0)) if stats.clipped_highlights > 0.01 else 0.97
    if w - b > 0.05:
        slope = (wt - bt) / (w - b)
        icpt = bt - slope * b
        gain = slope + icpt
        lift = icpt / gain if abs(gain) > 1e-6 else 0.0
        p["gain_m"] = float(np.clip(gain, 0.6, 1.8))
        p["lift_m"] = float(np.clip(lift, -0.15, 0.15))
    # 4) midtone gamma so the median lands at the target
    out = _measure(src, g, input_space)
    med = float(np.median(cm.luma(out)))
    if 0.02 < med < 0.98:
        ratio = math.log(target) / math.log(med)
        p["gamma_m"] = float(np.clip(-0.5 * math.log2(max(ratio, 1e-3)), -0.3, 0.3))
    # 5) contrast & saturation toward healthy targets
    out = _measure(src, g, input_space)
    yy = cm.luma(out)
    std = float(yy.std())
    p["contrast"] = float(np.clip(1.0 + (0.22 - std) * 0.9, 0.85, 1.25))
    _y, cb, cr = cm.to_ycc(out)
    sat = float(np.sqrt(cb * cb + cr * cr).mean())
    if sat > 1e-4:
        p["saturation"] = float(np.clip(50.0 * (0.085 / sat) ** 0.5, 40.0, 65.0))
    if strength != 1.0:
        g = blend_grades(gs.default_grade(), g, strength)
    return g


STYLES: Dict[str, Dict[str, Any]] = {
    "NATURAL": {},
    "CINEMATIC": {"contrast": "*1.12", "saturation": "*0.94", "split_enabled": True, "split_shadow_color": [0.2, 0.45, 0.55],
                  "split_shadow_amount": 0.25, "split_highlight_color": [1.0, 0.7, 0.45], "split_highlight_amount": 0.2,
                  "filmlook_enabled": True, "filmlook_amount": 0.35, "vignette_enabled": True, "vignette_amount": 0.2},
    "WARM_CINEMA": {"temperature": "+18", "contrast": "*1.08", "split_enabled": True, "split_highlight_color": [1.0, 0.7, 0.4],
                    "split_highlight_amount": 0.25, "split_shadow_amount": 0.08, "filmlook_enabled": True, "filmlook_amount": 0.3},
    "COOL_CINEMA": {"temperature": "-18", "tint": "-3", "saturation": "*0.9", "contrast": "*1.08", "split_enabled": True,
                    "split_shadow_color": [0.2, 0.35, 0.7], "split_shadow_amount": 0.3, "split_highlight_amount": 0.05},
    "MOODY": {"exposure": "-0.25", "contrast": "*1.18", "saturation": "*0.8", "lift_m": "-0.02", "highlights": -15,
              "split_enabled": True, "split_shadow_color": [0.15, 0.4, 0.45], "split_shadow_amount": 0.3,
              "split_highlight_amount": 0.08, "vignette_enabled": True, "vignette_amount": 0.35},
    "VIBRANT": {"saturation": "*1.22", "color_boost": 35, "contrast": "*1.08", "midtone_detail": 10},
    "SOFT_FILM": {"contrast": "*0.9", "lift_m": "+0.03", "highlights": -20, "saturation": "*0.92", "filmlook_enabled": True,
                  "filmlook_amount": 0.5, "softness_enabled": True, "softness_amount": 0.15, "grain_enabled": True,
                  "grain_amount": 0.15},
    "HIGH_CONTRAST": {"contrast": "*1.35", "saturation": "*1.06", "shadows": -10, "midtone_detail": 15},
    "BALANCED_PRO": {"contrast": "*1.05", "saturation": "*1.04", "midtone_detail": 10},
    "VINTAGE": {"lift_m": "+0.05", "gain_m": "*0.95", "saturation": "*0.75", "tint": "+6", "split_enabled": True,
                "split_highlight_color": [1.0, 0.75, 0.45], "split_highlight_amount": 0.3, "split_shadow_color": [0.35, 0.5, 0.45],
                "split_shadow_amount": 0.15, "grain_enabled": True, "grain_amount": 0.25, "vignette_enabled": True,
                "vignette_amount": 0.3, "filmlook_enabled": True, "filmlook_amount": 0.4,
                "_curves": {"master": [[0.0, 0.06], [0.5, 0.52], [1.0, 0.94]]}},
}


def apply_style(grade: Dict[str, Any], mode: str) -> Dict[str, Any]:
    g = copy.deepcopy(grade)
    p = g["params"]
    for k, v in STYLES.get(mode, {}).items():
        if k == "_curves":
            for ck, pts in v.items():
                g["curves"][ck] = {"points": copy.deepcopy(pts), "smooth": True}
            continue
        if isinstance(v, str) and v[:1] in "*+-":
            base = float(p[k])
            p[k] = base * float(v[1:]) if v[0] == "*" else base + float(v)
        else:
            p[k] = copy.deepcopy(v)
        p[k] = gs.clamp_value(gs.param(k), p[k])
    return g


def auto_grade(src: np.ndarray, input_space: str = "SRGB", mode: str = "NATURAL", strength: float = 1.0,
               stats: Optional[ImageStats] = None) -> Dict[str, Any]:
    base = natural_correction(src, input_space, stats)
    g = apply_style(base, mode)
    if strength != 1.0:
        g = blend_grades(gs.default_grade(), g, strength)
    return gs.normalize_grade(g)


def variations(src: np.ndarray, input_space: str = "SRGB", modes=VARIATIONS) -> List[Tuple[str, Dict[str, Any]]]:
    stats = analyze(src, input_space)
    base = natural_correction(src, input_space, stats)
    return [(m, gs.normalize_grade(apply_style(base, m))) for m in modes]


def blend_grades(a: Dict[str, Any], b: Dict[str, Any], t: float) -> Dict[str, Any]:
    """Interpolate numeric parameters from ``a`` to ``b``; booleans/strings switch at t >= 0.5 (enabled effects follow b if t > 0)."""
    a = gs.normalize_grade(a)
    b = gs.normalize_grade(b)
    out = copy.deepcopy(a)
    t = float(max(0.0, min(1.0, t)))
    for d in gs.PARAMS:
        va, vb = a["params"][d.key], b["params"][d.key]
        if d.kind == "float":
            out["params"][d.key] = va + (vb - va) * t
        elif d.kind == "color":
            out["params"][d.key] = [x + (y - x) * t for x, y in zip(va, vb)]
        elif d.kind == "bool" and d.key.endswith("_enabled") and not d.key.startswith("stack_"):
            out["params"][d.key] = vb if t > 0 else va
        else:
            out["params"][d.key] = vb if t >= 0.5 else va
    for ck in gs.CURVE_KEYS:
        out["curves"][ck] = _blend_curve(ck, a["curves"][ck], b["curves"][ck], t)
    return out


def _blend_curve(key, ca, cb, t):
    from .curves import evaluate
    _k, _l, periodic, neutral, _d = gs.CURVE_INFO[key]
    if gs.curve_is_identity(key, cb):
        return copy.deepcopy(ca)  # the incoming grade does not use this curve: keep ours
    xs = sorted(set([round(p[0], 4) for p in ca["points"]] + [round(p[0], 4) for p in cb["points"]]))
    if not xs:
        return copy.deepcopy(cb)
    ya = evaluate(ca["points"], np.array(xs), ca["smooth"], periodic, neutral)
    yb = evaluate(cb["points"], np.array(xs), cb["smooth"], periodic, neutral)
    pts = [[float(x), float(p + (q - p) * t)] for x, p, q in zip(xs, ya, yb)]
    return {"points": pts, "smooth": cb["smooth"]}
