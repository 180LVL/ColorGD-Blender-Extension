"""Owns the open media sources (one per media-pool item)."""
from __future__ import annotations

import os
from typing import Dict, Optional

from ..utils.logging import get_logger
from ..utils.validation import media_kind
from .image_source import ImageSource
from .media_source import MediaSource
from .render_source import BlenderRenderSource
from .video_source import VideoSource

log = get_logger(__name__)


def create_source(path: str, kind: str = "") -> MediaSource:
    kind = kind or media_kind(path)
    if kind == "VIDEO":
        return VideoSource(path)
    if kind == "RENDER":
        return BlenderRenderSource(path)
    if kind == "IMAGE":
        return ImageSource(path)
    raise ValueError("Unsupported media type: %s" % os.path.basename(path))


class MediaManager:
    def __init__(self):
        self._sources: Dict[str, MediaSource] = {}
        self._errors: Dict[str, str] = {}

    def get(self, uid: str, path: str, kind: str) -> Optional[MediaSource]:
        """Open (once) and return the source for a media item, ``None`` if it cannot be opened."""
        src = self._sources.get(uid)
        if src is not None and src.path == path:
            return src
        if src is not None:
            src.close()
            self._sources.pop(uid, None)
        if uid in self._errors and self._errors[uid].startswith(path + "|"):
            return None
        try:
            src = create_source(path, kind)
            src.open()
        except Exception as exc:
            self._errors[uid] = "%s|%s" % (path, exc)
            log.warning("cannot open %s: %s", path, exc)
            return None
        self._errors.pop(uid, None)
        self._sources[uid] = src
        return src

    def error(self, uid: str) -> str:
        e = self._errors.get(uid, "")
        return e.split("|", 1)[1] if "|" in e else e

    def forget_error(self, uid: str) -> None:
        self._errors.pop(uid, None)

    def peek(self, uid: str) -> Optional[MediaSource]:
        return self._sources.get(uid)

    def release(self, uid: str) -> None:
        src = self._sources.pop(uid, None)
        if src is not None:
            src.close()
        self._errors.pop(uid, None)

    def release_unused(self, live_uids) -> None:
        for uid in [u for u in self._sources if u not in live_uids]:
            self.release(uid)

    def any_dirty(self) -> bool:
        dirty = False
        for s in self._sources.values():
            p = getattr(s, "provider", None)
            pump = getattr(p, "pump", None)
            if pump is not None:   # main-thread decoding (Blender Extensions edition)
                pump()
            if p is not None and p.dirty:
                p.dirty = False
                dirty = True
        return dirty

    def close_all(self) -> None:
        for uid in list(self._sources):
            self.release(uid)
        self._errors.clear()
