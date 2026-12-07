"""Temporal noise reduction for the viewer (paused frames).

The neighbouring frames are decoded on a worker thread with their own decoder
(the playback cache is left alone), the current frame is denoised and kept in a
small cache. While playing, the viewer shows frames without temporal NR (there
is no time to decode the neighbours of every frame); export always applies it."""
from __future__ import annotations

from collections import OrderedDict
from typing import Optional, Tuple

import numpy as np

from .. import runtime
from ..core import temporal_nr as tn

_CACHE: "OrderedDict[tuple, np.ndarray]" = OrderedDict()
_MAX = 6


def get(item, src, frame: int, w: int, h: int, settings) -> Tuple[Optional[np.ndarray], bool]:
    """(denoised raw RGBA frame or None, still working)."""
    key = (item.uid, int(frame), w, h, settings)
    arr = _CACHE.get(key)
    if arr is not None:
        _CACHE.move_to_end(key)
        return arr, False
    if runtime.jobs().busy("tnr"):
        return None, True
    first, last = runtime.frame_bounds(item)
    r = settings[0]
    lo, hi = max(first, frame - r), min(last, frame + r)
    info = src.info

    def work():
        from .ffmpeg_tools import FrameReader
        rd = FrameReader(info, lo, w, h, high_precision=info.bit_depth > 8, raw=True)
        frames = []
        try:
            for _i in range(lo, hi + 1):
                fr = rd.read()
                if fr is None:
                    break
                frames.append(np.array(fr, copy=True))
        finally:
            rd.close()
        c = frame - lo
        if not (0 <= c < len(frames)):
            return None
        return tn.denoise(frames, c, settings[1], settings[2], settings[3])

    def done(res):
        if res is not None:
            _CACHE[key] = res
            while len(_CACHE) > _MAX:
                _CACHE.popitem(last=False)
        runtime.request_redraw(["VIEWER"])

    runtime.jobs().submit("tnr", work, done)
    return None, True


def clear() -> None:
    _CACHE.clear()
