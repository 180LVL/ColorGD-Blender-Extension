"""Colour space registry: input transforms, working encodings and output transforms.

ColorGD never changes Blender's own colour management settings.  It decodes the
source into its own scene-linear Rec.709 working space, grades in an encoded
"grading space" and encodes for the chosen display / file.

All transforms are analytic (published camera log formulas, CIE primaries,
Bradford adaptation).  OpenColorIO's Python bindings are not bundled with
Blender, so OCIO configs are not read directly: an OCIO transform can be used
by baking it to a .cube LUT and loading it in the LUT stage.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from . import color_math as cm


@dataclass(frozen=True)
class ColorSpace:
    key: str
    label: str
    transfer: int
    gamut: str
    description: str


INPUT_SPACES: Dict[str, ColorSpace] = {}
OUTPUT_SPACES: Dict[str, ColorSpace] = {}


def _add(table, key, label, tf, gamut, desc):
    table[key] = ColorSpace(key, label, tf, gamut, desc)


for _t in (INPUT_SPACES, OUTPUT_SPACES):
    _add(_t, "SRGB", "sRGB", cm.TF_SRGB, "REC709", "sRGB piecewise curve, Rec.709 primaries (photos, screenshots, web)")
    _add(_t, "REC709", "Rec.709 (Gamma 2.4)", cm.TF_BT1886, "REC709", "BT.1886 2.4 power curve, Rec.709 primaries (HD video)")
    _add(_t, "GAMMA22", "Gamma 2.2", cm.TF_GAMMA22, "REC709", "Pure 2.2 power curve, Rec.709 primaries")
    _add(_t, "LINEAR", "Linear Rec.709", cm.TF_LINEAR, "REC709", "Scene linear, Rec.709 primaries (Blender scene linear, EXR)")
    _add(_t, "DISPLAY_P3", "Display P3", cm.TF_SRGB, "P3D65", "sRGB curve, P3 D65 primaries")
    _add(_t, "REC2020", "Rec.2020 (Gamma 2.4)", cm.TF_BT1886, "REC2020", "BT.1886 curve, Rec.2020 primaries")

_add(INPUT_SPACES, "ACESCG", "ACEScg", cm.TF_LINEAR, "AP1", "ACES linear AP1 working space")
_add(INPUT_SPACES, "ACES2065", "ACES2065-1", cm.TF_LINEAR, "AP0", "ACES linear AP0 interchange")
_add(INPUT_SPACES, "ACESCCT", "ACEScct", cm.TF_ACESCCT, "AP1", "ACES log grading space")
_add(INPUT_SPACES, "SLOG3", "Sony S-Log3 / S-Gamut3.Cine", cm.TF_SLOG3, "SGAMUT3CINE", "Sony camera log")
_add(INPUT_SPACES, "CLOG3", "Canon C-Log3 / Cinema Gamut", cm.TF_CLOG3, "CINEMAGAMUT", "Canon camera log")
_add(INPUT_SPACES, "VLOG", "Panasonic V-Log / V-Gamut", cm.TF_VLOG, "VGAMUT", "Panasonic camera log")
_add(INPUT_SPACES, "LOGC3", "ARRI LogC3 (EI800) / AWG3", cm.TF_LOGC3, "AWG3", "ARRI camera log")
_add(OUTPUT_SPACES, "ACESCG", "ACEScg", cm.TF_LINEAR, "AP1", "ACES linear AP1 (EXR)")
for _t in (INPUT_SPACES, OUTPUT_SPACES):
    _add(_t, "REC2100_PQ", "Rec.2100 PQ (HDR10)", cm.TF_PQ, "REC2020",
         "HDR: SMPTE ST 2084 PQ curve, Rec.2020 primaries. 1.0 = 203 cd/m2 reference white")
    _add(_t, "REC2100_HLG", "Rec.2100 HLG", cm.TF_HLG, "REC2020",
         "HDR: Hybrid Log-Gamma (scene light, no OOTF), Rec.2020 primaries. 1.0 = 75 % HLG signal")

HDR_SPACES = ("REC2100_PQ", "REC2100_HLG")
# SDR display outputs a HDR source is tone mapped into (when 'HDR to SDR' is on)
SDR_OUTPUTS = ("SRGB", "REC709", "GAMMA22", "DISPLAY_P3", "REC2020")


def is_hdr(key: str) -> bool:
    return key in HDR_SPACES

WORKING_ENCODINGS = {
    "DISPLAY": ("Video (sRGB curve)", cm.TF_SRGB,
                "Grade on a display-referred signal. Classic Lift/Gamma/Gain response (photos, Rec.709 video)."),
    "LOG": ("Log (ACEScct curve)", cm.TF_ACESCCT,
            "Grade on a logarithmic signal. Even response across stops (HDR, EXR, camera log)."),
}

WORKING_GAMUT = "REC709"


def enum_items(table: Dict[str, ColorSpace]) -> List[Tuple[str, str, str]]:
    return [(k, v.label, v.description) for k, v in table.items()]


def default_input_space(kind: str, is_float: bool) -> str:
    """Best *assumption* for an unknown source.  The UI marks it as assumed."""
    if is_float:
        return "LINEAR"
    if kind == "VIDEO":
        return "REC709"
    return "SRGB"


def input_transform(key: str) -> Tuple[int, np.ndarray]:
    cs = INPUT_SPACES.get(key, INPUT_SPACES["SRGB"])
    return cs.transfer, cm.gamut_matrix(cs.gamut, WORKING_GAMUT)


def output_transform(key: str) -> Tuple[int, np.ndarray]:
    cs = OUTPUT_SPACES.get(key, OUTPUT_SPACES["SRGB"])
    return cs.transfer, cm.gamut_matrix(WORKING_GAMUT, cs.gamut)


def working_transfer(key: str) -> int:
    return WORKING_ENCODINGS.get(key, WORKING_ENCODINGS["DISPLAY"])[1]


def ocio_available() -> bool:
    try:
        import PyOpenColorIO  # noqa: F401
        return True
    except Exception:
        return False
