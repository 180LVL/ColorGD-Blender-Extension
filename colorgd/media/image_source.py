"""Still image source (PNG, JPEG, TIFF, BMP, OpenEXR, ...)."""
from __future__ import annotations

import os
from typing import Dict, Optional

import numpy as np

from ..utils.imageops import fit_size, resize
from .frame_cache import GLOBAL_CACHE
from .image_io import read_image
from .media_source import MediaSource


class ImageSource(MediaSource):
    kind = "IMAGE"

    def __init__(self, path: str):
        super().__init__(path)
        self._proxies: Dict[int, np.ndarray] = {}
        self._key = ("img", os.path.abspath(path))

    def open(self) -> None:
        full = self._load_full()
        h, w = full.shape[:2]
        m = self.meta
        m.width, m.height, m.frame_count = w, h, 1
        try:
            m.file_size = os.path.getsize(self.path)
        except OSError:
            m.file_size = 0
        self._thumb(full)

    def _load_full(self) -> np.ndarray:
        full = GLOBAL_CACHE.get(self._key)
        if full is None:
            rgba, info = read_image(self.path)
            full = np.ascontiguousarray(rgba[..., :3])
            self.meta.is_float = info["is_float"]
            self.meta.bit_depth = 32 if info["is_float"] else (16 if info["depth"] >= 48 else 8)
            self.meta.codec = info["file_format"]
            GLOBAL_CACHE.put(self._key, full)
        return full

    def _thumb(self, full):
        h, w = full.shape[:2]
        tw, th = fit_size(w, h, 320)
        self._proxies[320] = resize(full, tw, th)

    def preview_frame(self, index: int, max_side: int) -> Optional[np.ndarray]:
        key = max_side if max_side > 0 else 0
        p = self._proxies.get(key)
        if p is not None:
            return p
        full = self._load_full()
        if key == 0:
            return full
        h, w = full.shape[:2]
        tw, th = fit_size(w, h, key)
        p = resize(full, tw, th) if (tw, th) != (w, h) else full
        if len(self._proxies) > 4:
            self._proxies = {320: self._proxies.get(320)} if 320 in self._proxies else {}
        self._proxies[key] = p
        return p

    def full_frame(self, index: int) -> np.ndarray:
        return self._load_full()

    def thumbnail(self, max_side: int = 256) -> Optional[np.ndarray]:
        return self._proxies.get(320) if max_side <= 320 else self.preview_frame(0, max_side)

    def close(self) -> None:
        self._proxies.clear()
        GLOBAL_CACHE.drop_where(lambda k: k == self._key)
