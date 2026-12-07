"""Hit-testing for the custom drawn studio areas.

Each area registers its interactive rectangles while drawing; the studio event
loop hit-tests mouse events against the rectangles of the last draw.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import runtime


@dataclass
class Hit:
    x: float
    y: float
    w: float
    h: float
    id: str
    kind: str
    data: Dict[str, Any] = field(default_factory=dict)
    tip: str = ""

    def contains(self, px, py) -> bool:
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h


def begin(area) -> List[Hit]:
    lst: List[Hit] = []
    runtime.hitmaps[area.as_pointer()] = lst
    return lst


def add(area, x, y, w, h, id, kind, tip="", **data) -> Hit:
    h_ = Hit(x, y, w, h, id, kind, data, tip)
    runtime.hitmaps.setdefault(area.as_pointer(), []).append(h_)
    return h_


def test(area, px, py) -> Optional[Hit]:
    for h in reversed(runtime.hitmaps.get(area.as_pointer(), [])):
        if h.contains(px, py):
            return h
    return None


def is_hover(area, wid) -> bool:
    return runtime.hover.get("area") == area.as_pointer() and runtime.hover.get("id") == wid


def state(area) -> dict:
    return runtime.area_state.setdefault(area.as_pointer(), {})
