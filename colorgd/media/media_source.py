"""Common media interface shared by images, videos and Blender renders.

Every source delivers frames as ``(H, W, 3)`` float32 arrays of *raw* file
values (no colour transform), bottom row first.  The grading engine then
applies the input transform selected for the media item.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class MediaMeta:
    kind: str
    path: str
    width: int = 0
    height: int = 0
    fps: float = 0.0
    fps_text: str = ""
    frame_count: int = 1
    duration: float = 0.0
    file_size: int = 0
    codec: str = ""
    pix_fmt: str = ""
    bit_depth: int = 8
    is_float: bool = False
    has_audio: bool = False
    audio_codec: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


class MediaSource:
    """Abstract media source."""

    kind = "NONE"

    def __init__(self, path: str):
        self.path = path
        self.meta = MediaMeta(self.kind, path)
        self.error: str = ""

    # -- lifecycle -------------------------------------------------------
    def open(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass

    @property
    def frame_count(self) -> int:
        return max(1, int(self.meta.frame_count))

    # -- access ----------------------------------------------------------------
    def preview_frame(self, index: int, max_side: int) -> Optional[np.ndarray]:
        """Frame for the viewer. May return ``None`` while it is being decoded."""
        raise NotImplementedError

    def full_frame(self, index: int) -> np.ndarray:
        """Full resolution frame (blocking)."""
        raise NotImplementedError

    def thumbnail(self, max_side: int = 256) -> Optional[np.ndarray]:
        return self.preview_frame(0, max_side)

    def frame_ready(self, index: int, max_side: int) -> bool:
        return True
