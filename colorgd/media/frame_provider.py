"""Asynchronous frame access for video sources.

A worker thread serves two kinds of requests:

* **scrub** - a single frame (latest request wins), decoded with a short-lived
  ffmpeg process seeking to the frame;
* **playback** - a persistent sequential decoder that stays a fixed number of
  frames ahead of the playhead, so long videos stream from disk instead of
  being loaded into RAM.

Decoded frames go into the shared :class:`FrameCache` (memory budget, LRU) as
raw (H, W, 4) uint8 / uint16 RGBA, bottom row first: no conversion in the
decoder and 4x less memory than float.  The viewer converts only the frame it
shows; :class:`VideoSource` hands float RGB to everything else.
Nothing here uses ``bpy``.
"""
from __future__ import annotations

import threading
import time
from typing import Optional, Tuple

import numpy as np

from ..utils.logging import get_logger
from .ffmpeg_tools import FrameReader, VideoInfo
from .frame_cache import FrameCache

log = get_logger(__name__)

READ_AHEAD = 24
# frames the decoder may lag behind the playhead before it seeks instead
CATCH_UP = 12


class FrameProvider:
    def __init__(self, info: VideoInfo, cache: FrameCache):
        self.info = info
        self.cache = cache
        self._cv = threading.Condition()
        self._req: Optional[Tuple[int, int, int]] = None
        self._play: Optional[Tuple[int, int]] = None  # (w, h) while playing
        self._playhead = 0
        self._stop = False
        self.dirty = False
        self.error = ""
        self._reader: Optional[FrameReader] = None
        self._thread = threading.Thread(target=self._loop, name="ColorGD-Decode", daemon=True)
        self._thread.start()

    def key(self, index: int, w: int, h: int):
        return ("vid", self.info.path, int(index), int(w), int(h))

    def get(self, index: int, w: int, h: int) -> Optional[np.ndarray]:
        index = max(0, min(int(index), self.info.frame_count - 1))
        arr = self.cache.get(self.key(index, w, h))
        if arr is None:
            with self._cv:
                if self._play is None or self._play != (w, h):
                    self._req = (index, w, h)
                self._cv.notify()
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
        with self._cv:
            self._play = (w, h)
            self._playhead = int(start)
            self._cv.notify()

    def stop(self) -> None:
        with self._cv:
            self._play = None
            self._cv.notify()

    def set_playhead(self, index: int) -> None:
        with self._cv:
            self._playhead = int(index)
            self._cv.notify()

    @property
    def playing(self) -> bool:
        return self._play is not None

    def shutdown(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        self._thread.join(timeout=3)
        self._close_reader()

    # ------------------------------------------------------------------
    def _close_reader(self):
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    def _loop(self):
        while True:
            with self._cv:
                while not self._stop and self._req is None and self._play is None:
                    self._cv.wait(0.5)
                if self._stop:
                    return
                play, req, head = self._play, self._req, self._playhead
                if req is not None and play is None:
                    self._req = None
            try:
                if play is not None:
                    self._step_playback(play, head)
                elif req is not None:
                    self._close_reader()
                    self._decode_single(*req)
            except Exception as exc:  # decoding errors are reported, never fatal
                self.error = str(exc)
                log.error("decode error: %s", exc)
                self._close_reader()
                time.sleep(0.2)

    def _decode_single(self, index: int, w: int, h: int):
        if self.cache.get(self.key(index, w, h)) is not None:
            return
        reader = FrameReader(self.info, index, w, h, high_precision=self.info.bit_depth > 8, raw=True)
        try:
            arr = reader.read()
        finally:
            reader.close()
        if arr is not None:
            self.cache.put(self.key(index, w, h), arr)
            self.dirty = True

    def _step_playback(self, size: Tuple[int, int], head: int):
        """One step of the sequential playback decoder.

        The ffmpeg process is kept running: it is only (re)started when there is
        none, the size changed, the playhead jumped backwards (loop, scrub) or it
        fell so far behind that seeking is faster than decoding through."""
        w, h = size
        r = self._reader
        fps = self.info.fps if self.info.fps > 0 else 25.0
        restart = r is None or (r.width, r.height) != (w, h) or r.next_index > head + READ_AHEAD + 4
        if not restart and r.next_index < head - CATCH_UP:
            restart = True
            # start a little ahead of the playhead: by the time ffmpeg has seeked
            # the playhead has moved on
            head = head + int(min(READ_AHEAD // 2, fps * 0.3))
        if restart:
            self._close_reader()
            start = head
            while start < head + READ_AHEAD and self.cache.get(self.key(start, w, h)) is not None:
                start += 1
            if start >= self.info.frame_count:
                with self._cv:
                    self._cv.wait(0.02)
                return
            self._reader = r = FrameReader(self.info, start, w, h, high_precision=self.info.bit_depth > 8, raw=True)
        if r.next_index > head + READ_AHEAD:  # far enough ahead: wait for the playhead
            with self._cv:
                self._cv.wait(0.01)
            return
        idx = r.next_index
        if idx < head or self.cache.get(self.key(idx, w, h)) is not None:
            # behind the playhead or already decoded: advance without converting
            if not r.skip():
                self._close_reader()
            return
        arr = r.read()
        if arr is None:
            self._close_reader()
            with self._cv:
                self._cv.wait(0.05)
            return
        self.cache.put(self.key(idx, w, h), arr)
        self.dirty = True
