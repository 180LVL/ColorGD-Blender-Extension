"""Frame access for video sources, Blender Extensions edition.

Frames are decoded on Blender's main thread, from the add-on's timer
(:meth:`FrameProvider.pump`, called through ``MediaManager.any_dirty``),
within a small time budget per tick:

* **scrub** - the last requested single frame;
* **playback** - frames from the playhead onwards, a fixed number ahead.

Decoded frames go into the shared :class:`FrameCache` as raw (H, W, 4)
uint8 / uint16 RGBA, bottom row first.  The interface matches the
full edition's provider.
"""
from __future__ import annotations

import time
from typing import Optional, Tuple

import numpy as np

from ..utils.logging import get_logger
from .frame_cache import FrameCache
from .video_io import FrameReader, VideoInfo

log = get_logger(__name__)

READ_AHEAD = 12
BUDGET_S = 0.02


class FrameProvider:
    def __init__(self, info: VideoInfo, cache: FrameCache):
        self.info = info
        self.cache = cache
        self._req: Optional[Tuple[int, int, int]] = None
        self._play: Optional[Tuple[int, int]] = None
        self._playhead = 0
        self._stop = False
        self.dirty = False
        self.error = ""

    def key(self, index: int, w: int, h: int):
        return ("vid", self.info.path, int(index), int(w), int(h))

    def get(self, index: int, w: int, h: int) -> Optional[np.ndarray]:
        index = max(0, min(int(index), self.info.frame_count - 1))
        arr = self.cache.get(self.key(index, w, h))
        if arr is None and (self._play is None or self._play != (w, h)):
            self._req = (index, w, h)
        return arr

    def cached_frames(self, w: int, h: int):
        path = self.info.path
        return [k[2] for k in self.cache.keys()
                if isinstance(k, tuple) and len(k) == 5 and k[0] == "vid" and k[1] == path and k[3] == w and k[4] == h]

    def nearest_cached(self, index: int, w: int, h: int, window: int = 12) -> Optional[np.ndarray]:
        for d in range(1, window):
            for i in (index - d, index + d):
                arr = self.cache.get(self.key(i, w, h))
                if arr is not None:
                    return arr
        return None

    def play(self, start: int, w: int, h: int) -> None:
        self._play = (w, h)
        self._playhead = int(start)

    def stop(self) -> None:
        self._play = None

    def set_playhead(self, index: int) -> None:
        self._playhead = int(index)

    @property
    def playing(self) -> bool:
        return self._play is not None

    def shutdown(self) -> None:
        self._stop = True
        self._play = self._req = None

    # ------------------------------------------------------------------
    def _decode(self, index: int, w: int, h: int) -> None:
        if self.cache.get(self.key(index, w, h)) is not None:
            return
        reader = FrameReader(self.info, index, w, h, raw=True)
        try:
            arr = reader.read()
        finally:
            reader.close()
        if arr is not None:
            self.cache.put(self.key(index, w, h), arr)
            self.dirty = True

    def pump(self, budget_s: float = BUDGET_S) -> None:
        """Decode what the viewer is waiting for (main thread)."""
        if self._stop:
            return
        t0 = time.perf_counter()
        try:
            if self._play is not None:
                w, h = self._play
                last = min(self.info.frame_count - 1, self._playhead + READ_AHEAD)
                for i in range(max(0, self._playhead), last + 1):
                    if self.cache.get(self.key(i, w, h)) is None:
                        self._decode(i, w, h)
                        if time.perf_counter() - t0 >= budget_s:
                            break
            elif self._req is not None:
                req, self._req = self._req, None
                self._decode(*req)
        except Exception as exc:  # decoding errors are reported, never fatal
            self.error = str(exc)
            log.error("decode error: %s", exc)
