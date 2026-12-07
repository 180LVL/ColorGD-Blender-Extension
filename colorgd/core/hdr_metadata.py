"""HDR10 static metadata: mastering display colour volume (SMPTE ST 2086) and
content light level (CTA-861.3 MaxCLL / MaxFALL).

Pure numpy, no ``bpy``.  The values are written by x265 as SEI messages, which
HDR10 players and platforms read.
"""
from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from . import color_math as cm

# chromaticities (x, y) of the mastering display primaries and white point
PRIMARIES = {
    "P3": {"R": (0.680, 0.320), "G": (0.265, 0.690), "B": (0.150, 0.060), "W": (0.3127, 0.3290)},
    "BT2020": {"R": (0.708, 0.292), "G": (0.170, 0.797), "B": (0.131, 0.046), "W": (0.3127, 0.3290)},
}

# id -> (label, primaries, max nits, min nits, description)
MASTERING_PRESETS = {
    "P3_1000": ("P3-D65, 1000 nits", "P3", 1000.0, 0.0001,
                "The most common HDR10 mastering display (e.g. Sony BVM-HX310, Apple Pro Display XDR)"),
    "P3_4000": ("P3-D65, 4000 nits", "P3", 4000.0, 0.005, "Dolby Pulsar class mastering display"),
    "BT2020_1000": ("Rec.2020, 1000 nits", "BT2020", 1000.0, 0.0001, "Rec.2020 primaries, 1000 nits"),
    "BT2020_4000": ("Rec.2020, 4000 nits", "BT2020", 4000.0, 0.005, "Rec.2020 primaries, 4000 nits"),
}

MAX_NITS = 10000.0  # PQ ceiling


def master_display_x265(primaries: str, max_nits: float, min_nits: float) -> str:
    """x265 ``master-display`` string: G(x,y)B(x,y)R(x,y)WP(x,y)L(max,min).

    Chromaticities are in units of 0.00002, luminance in units of 0.0001 cd/m2."""
    p = PRIMARIES[primaries]

    def xy(k):
        x, y = p[k]
        return "(%d,%d)" % (round(x / 0.00002), round(y / 0.00002))

    max_nits = float(min(MAX_NITS, max(1.0, max_nits)))
    min_nits = float(min(max_nits * 0.5, max(0.0, min_nits)))
    return "G%sB%sR%sWP%sL(%d,%d)" % (xy("G"), xy("B"), xy("R"), xy("W"),
                                      round(max_nits * 10000), round(min_nits * 10000))


def pq_signal_to_nits(code: np.ndarray) -> np.ndarray:
    """PQ code values (0..1) -> absolute luminance in cd/m2."""
    lin = cm.decode(np.asarray(code, dtype=np.float32), cm.TF_PQ)  # 1.0 = 203 nits reference white
    return np.clip(lin * cm.PQ_REF_NITS, 0.0, MAX_NITS)


class LightLevelMeter:
    """Accumulates MaxCLL / MaxFALL over frames of PQ-encoded RGB output.

    Per CTA-861.3: MaxCLL is the largest max(R, G, B) of any pixel of any frame;
    MaxFALL is the largest frame-average of max(R, G, B).  Both in cd/m2."""

    def __init__(self):
        self.max_cll = 0.0
        self.max_fall = 0.0
        self.frames = 0

    def add(self, frame_pq: np.ndarray) -> None:
        rgb = np.asarray(frame_pq)[..., :3]
        m = np.max(rgb, axis=-1)  # max(R, G, B) in the PQ domain (monotonic)
        nits = pq_signal_to_nits(m)
        self.max_cll = max(self.max_cll, float(nits.max()) if nits.size else 0.0)
        self.max_fall = max(self.max_fall, float(nits.mean(dtype=np.float64)) if nits.size else 0.0)
        self.frames += 1

    def result(self) -> Tuple[int, int]:
        """(MaxCLL, MaxFALL) as integers, as stored in the SEI (MaxFALL <= MaxCLL)."""
        cll = int(round(min(MAX_NITS, self.max_cll)))
        fall = int(round(min(MAX_NITS, self.max_fall)))
        return cll, min(fall, cll)


def x265_hdr10_params(master_display: str, max_cll: Optional[int], max_fall: Optional[int]) -> str:
    """Extra x265 parameters (to append to ``-x265-params``)."""
    parts = []
    if master_display:
        parts.append("master-display=%s" % master_display)
    if max_cll is not None and max_fall is not None and max_cll > 0:
        parts.append("max-cll=%d,%d" % (int(max_cll), int(max_fall)))
    return ":".join(parts)
