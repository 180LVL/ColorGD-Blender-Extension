"""Preview resolution policy (independent from the export resolution)."""
from __future__ import annotations

PREVIEW_QUALITY = (
    ("DRAFT", "Draft", "Up to 960 px - fastest, for slow systems and long videos"),
    ("BALANCED", "Balanced", "Up to 1600 px - good default"),
    ("HIGH", "High", "Up to 2560 px"),
    ("FULL", "Full Resolution", "Source resolution (uses the most memory)"),
)
_SIDE = {"DRAFT": 960, "BALANCED": 1600, "HIGH": 2560, "FULL": 0}


def max_side(quality: str) -> int:
    return _SIDE.get(quality, 1600)


def proxy_size(width: int, height: int, quality: str):
    from ..utils.imageops import fit_size
    return fit_size(width, height, max_side(quality))
