"""Video source (streaming, never fully loaded); decoding through :mod:`.video_io`."""
from __future__ import annotations

import os
from typing import Optional

import numpy as np

from ..utils.imageops import fit_size
from . import video_io as ff
from .frame_cache import GLOBAL_CACHE
from .frame_provider import FrameProvider
from .media_source import MediaSource


def _view(arr: Optional[np.ndarray], rgba: bool) -> Optional[np.ndarray]:
    """Cached frames are raw integer RGBA. ``rgba``: return them as they are (the
    viewer converts them for upload); otherwise float32 RGB in [0, 1]."""
    if arr is None or rgba:
        return arr
    from ..utils.imageops import to_float
    return to_float(arr[..., :3])


class VideoSource(MediaSource):
    kind = "VIDEO"

    def __init__(self, path: str):
        super().__init__(path)
        self.info: Optional[ff.VideoInfo] = None
        self.provider: Optional[FrameProvider] = None

    def open(self) -> None:
        self.info = info = ff.probe(self.path)
        m = self.meta
        m.width, m.height = info.width, info.height
        m.fps, m.fps_text = info.fps, info.fps_text
        m.frame_count, m.duration = info.frame_count, info.duration
        m.codec, m.pix_fmt, m.bit_depth = info.codec, info.pix_fmt, info.bit_depth
        m.has_audio, m.audio_codec = info.has_audio, info.audio_codec
        m.extra = {"color_space": info.color_space, "color_range": info.color_range,
                   "color_transfer": info.color_transfer,
                   "color_primaries": info.color_primaries, "matrix": info.matrix}
        try:
            m.file_size = os.path.getsize(self.path)
        except OSError:
            m.file_size = 0
        self.provider = FrameProvider(info, GLOBAL_CACHE)

    def size_for(self, max_side: int):
        w, h = fit_size(self.meta.width, self.meta.height, max_side)
        return max(2, w), max(2, h)

    def preview_frame(self, index: int, max_side: int, rgba: bool = False) -> Optional[np.ndarray]:
        """Cached preview frame: raw integer RGBA with ``rgba`` (viewer), else float RGB."""
        if self.provider is None:
            return None
        w, h = self.size_for(max_side)
        return _view(self.provider.get(index, w, h), rgba)

    def frame_ready(self, index: int, max_side: int) -> bool:
        w, h = self.size_for(max_side)
        return self.provider is not None and (self.provider.key(index, w, h) in GLOBAL_CACHE)

    def fallback_frame(self, index: int, max_side: int, rgba: bool = False) -> Optional[np.ndarray]:
        if self.provider is None:
            return None
        w, h = self.size_for(max_side)
        return _view(self.provider.nearest_cached(index, w, h), rgba)

    def full_frame(self, index: int) -> np.ndarray:
        arr = ff.grab_frame(self.info, index, self.meta.width, self.meta.height, high_precision=True)
        if arr is None:
            raise RuntimeError("Could not decode frame %d" % index)
        return arr

    def open_reader(self, start: int, width: int = 0, height: int = 0, crop=None) -> ff.FrameReader:
        return ff.FrameReader(self.info, start, width or self.meta.width, height or self.meta.height, True, crop=crop)

    def close(self) -> None:
        if self.provider is not None:
            self.provider.shutdown()
            self.provider = None
        release = getattr(ff, "release", None)   # decoder resources (Blender Extensions edition)
        if release is not None:
            release(self.path)
