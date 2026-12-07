"""Output framing: delivery resolutions (HD, 2K, 4K, 8K) and how the source is
fitted into them.  Pure Python, no ``bpy``.

* **Fit**     - the whole picture is kept; black bars fill the rest
                (letterbox / pillarbox).  Bars are added *after* grading, so
                lift / offset never tint them.
* **Fill**    - the frame is filled; the source is cropped (centred).
* **Stretch** - the source is scaled to the exact size (aspect not kept).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

# id -> (label, width, height, description)
RESOLUTIONS = {
    "HD": ("HD 1080p", 1920, 1080, "1920 x 1080 (16:9)"),
    "2K_DCI": ("2K DCI Full", 2048, 1080, "2048 x 1080 cinema container (1.90:1)"),
    "2K_FLAT": ("2K DCI Flat", 1998, 1080, "1998 x 1080 cinema flat (1.85:1)"),
    "2K_SCOPE": ("2K DCI Scope", 2048, 858, "2048 x 858 cinemascope (2.39:1)"),
    "UHD": ("4K UHD", 3840, 2160, "3840 x 2160 (16:9) - TV / streaming 4K"),
    "4K_DCI": ("4K DCI Full", 4096, 2160, "4096 x 2160 cinema container (1.90:1)"),
    "4K_FLAT": ("4K DCI Flat", 3996, 2160, "3996 x 2160 cinema flat (1.85:1)"),
    "4K_SCOPE": ("4K DCI Scope", 4096, 1716, "4096 x 1716 cinemascope (2.39:1)"),
    "8K_UHD": ("8K UHD", 7680, 4320, "7680 x 4320 (16:9)"),
    "8K_DCI": ("8K DCI Full", 8192, 4320, "8192 x 4320 cinema container (1.90:1)"),
}

FIT_MODES = (
    ("FIT", "Fit (Bars)", "Keep the whole picture; add black bars (letterbox / pillarbox) after grading"),
    ("FILL", "Fill (Crop)", "Fill the frame; crop the source centred"),
    ("STRETCH", "Stretch", "Scale to the exact size without keeping the aspect ratio"),
)

# viewer aspect guides: (id = aspect ratio as text, label, description)
GUIDE_ASPECTS = (
    ("NONE", "None", "No aspect mask"),
    ("2.39", "2.39:1 Scope", "Anamorphic / cinemascope"),
    ("2.00", "2.00:1 Univisium", "Streaming cinema"),
    ("1.85", "1.85:1 Flat", "Theatrical flat"),
    ("1.78", "16:9", "TV / web"),
    ("1.33", "4:3", "Academy / TV"),
    ("1.00", "1:1", "Square (social)"),
    ("0.80", "4:5", "Portrait (social)"),
    ("0.5625", "9:16", "Vertical (stories / reels)"),
)


def guide_frame(aspect: str, x: float, y: float, w: float, h: float):
    """Inner rectangle (x, y, w, h) of an aspect guide inside an image rectangle."""
    try:
        a = float(aspect)
    except ValueError:
        return x, y, w, h
    if w <= 0 or h <= 0 or a <= 0:
        return x, y, w, h
    if w / h > a:                       # pillarbox
        iw = h * a
        return x + (w - iw) / 2, y, iw, h
    ih = w / a                          # letterbox
    return x, y + (h - ih) / 2, w, ih


def _even(v: float) -> int:
    return max(2, int(round(v / 2.0)) * 2)


@dataclass
class Framing:
    out_w: int                      # delivered frame
    out_h: int
    content_w: int                  # graded picture (== out unless FIT adds bars)
    content_h: int
    crop: Optional[Tuple[int, int, int, int]] = None  # (x, y, w, h) in source pixels, top-left origin (FILL)
    pad: Optional[Tuple[int, int]] = None            # (x, y) of the picture inside the frame, top-left (FIT)

    @property
    def size(self) -> Tuple[int, int]:
        return self.out_w, self.out_h


def plan(src_w: int, src_h: int, out_w: int, out_h: int, fit: str = "FIT") -> Framing:
    src_w, src_h = max(1, int(src_w)), max(1, int(src_h))
    out_w, out_h = _even(out_w), _even(out_h)
    if fit == "STRETCH" or src_w * out_h == src_h * out_w:
        return Framing(out_w, out_h, out_w, out_h)
    if fit == "FILL":
        s = max(out_w / src_w, out_h / src_h)
        cw = min(src_w, max(1, int(round(out_w / s))))
        ch = min(src_h, max(1, int(round(out_h / s))))
        cw, ch = cw - (cw % 2) if cw > 2 else cw, ch - (ch % 2) if ch > 2 else ch
        x, y = (src_w - cw) // 2, (src_h - ch) // 2
        return Framing(out_w, out_h, out_w, out_h, crop=(x, y, cw, ch))
    s = min(out_w / src_w, out_h / src_h)
    cw, ch = min(out_w, _even(src_w * s)), min(out_h, _even(src_h * s))
    x, y = ((out_w - cw) // 2) & ~1, ((out_h - ch) // 2) & ~1
    return Framing(out_w, out_h, cw, ch, pad=(x, y))


def resolve(mode: str, src_w: int, src_h: int, percent: int = 100, custom: Tuple[int, int] = (1920, 1080),
            fit: str = "FIT") -> Framing:
    """Framing for an export resolution setting (SOURCE / PERCENT / CUSTOM / preset id)."""
    if mode == "SOURCE":
        return Framing(_even(src_w) if src_w > 2 else src_w, _even(src_h) if src_h > 2 else src_h,
                       _even(src_w) if src_w > 2 else src_w, _even(src_h) if src_h > 2 else src_h)
    if mode == "PERCENT":
        w, h = _even(src_w * percent / 100.0), _even(src_h * percent / 100.0)
        return Framing(w, h, w, h)
    if mode == "CUSTOM":
        return plan(src_w, src_h, custom[0], custom[1], fit)
    _label, w, h, _d = RESOLUTIONS[mode]
    return plan(src_w, src_h, w, h, fit)


def pad_array(img, framing: Framing, value: float = 0.0):
    """Place a graded (content_h, content_w, C) bottom-row-first image into the
    delivered frame with bars of ``value``."""
    import numpy as np
    if framing.pad is None:
        return img
    x, y_top = framing.pad
    out = np.full((framing.out_h, framing.out_w, img.shape[2]), value, dtype=img.dtype)
    y0 = framing.out_h - y_top - framing.content_h  # bottom-row-first storage
    out[y0:y0 + framing.content_h, x:x + framing.content_w] = img
    return out


def crop_array(img, framing: Framing):
    """Crop a bottom-row-first source image to ``framing.crop`` (top-left origin)."""
    if framing.crop is None:
        return img
    x, y_top, w, h = framing.crop
    sh = img.shape[0]
    y0 = sh - y_top - h
    return img[y0:y0 + h, x:x + w]
