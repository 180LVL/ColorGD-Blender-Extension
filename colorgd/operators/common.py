"""Helpers shared by the operators."""
from __future__ import annotations

import os
import uuid
from typing import Callable, Optional

import bpy
import numpy as np

from .. import runtime
from ..core import color_management as cmg
from ..props import dict_to_grade, grade_to_dict, init_grade
from ..utils.imageops import fit_size, resize
from ..utils.validation import media_kind

_KNOWN_TRC = {"bt709": "REC709", "smpte170m": "REC709", "bt470bg": "REC709", "bt2020-10": "REC2020",
              "bt2020-12": "REC2020", "iec61966-2-1": "SRGB", "linear": "LINEAR", "gamma22": "GAMMA22"}
_HDR_TRC = ("smpte2084", "arib-std-b67")


def studio_poll(context) -> bool:
    return context.scene is not None and hasattr(context.scene, "colorgd")


def has_item(context) -> bool:
    return studio_poll(context) and runtime.active_item(context) is not None


def edit_grade(context, fn: Callable[[dict], None], item=None) -> None:
    item = item or runtime.active_item(context)
    if item is None:
        return
    g = grade_to_dict(item.grade)
    fn(g)
    dict_to_grade(item.grade, g)
    runtime.request_redraw()


def fill_meta(item, src) -> None:
    m = src.meta
    item.width, item.height = int(m.width), int(m.height)
    item.fps, item.fps_text = float(m.fps or 0.0), m.fps_text or ""
    item.frame_count = max(1, int(m.frame_count))
    item.duration = float(m.duration or 0.0)
    item.file_size = float(m.file_size or 0)
    item.codec = m.codec or ""
    item.bit_depth = int(m.bit_depth or 8)
    item.is_float = bool(m.is_float)
    item.has_audio = bool(m.has_audio)
    item.audio_codec = m.audio_codec or ""


def guess_input_space(kind: str, src):
    """Returns (space, assumed, warning)."""
    m = src.meta
    trc = (m.extra or {}).get("color_transfer", "") if kind == "VIDEO" else ""
    if trc in _HDR_TRC:
        space = "REC2100_PQ" if trc == "smpte2084" else "REC2100_HLG"
        prim = (m.extra or {}).get("color_primaries", "")
        if prim and prim != "bt2020":
            return space, True, ("HDR clip with unusual primaries '%s': decoded as Rec.2020. Check the input space."
                                 % prim)
        return space, False, ""
    if trc in _KNOWN_TRC:
        return _KNOWN_TRC[trc], False, ""
    return cmg.default_input_space(kind, bool(m.is_float)), True, ""


def add_media(context, path: str, kind: str = "", select: bool = True):
    st = runtime.scene_state(context)
    path = os.path.abspath(bpy.path.abspath(path))
    if not os.path.isfile(path):
        raise RuntimeError("File not found: %s" % path)
    kind = kind or media_kind(path)
    if not kind:
        raise RuntimeError("Unsupported file type: %s" % os.path.basename(path))
    uid = uuid.uuid4().hex[:12]
    src = runtime.media().get(uid, path, kind)
    if src is None:
        raise RuntimeError("Cannot open %s: %s" % (os.path.basename(path), runtime.media().error(uid)))
    item = st.media.add()
    item.uid = uid
    item.kind = kind
    item.filepath = path
    init_grade(item.grade)
    fill_meta(item, src)
    space, assumed, warn = guess_input_space(kind, src)
    item.input_space = space
    item.input_assumed = assumed
    item.range_in = 0
    item.range_out = max(0, item.frame_count - 1)
    if warn:
        runtime.notify(warn, "WARNING")
    if select:
        st.media_index = len(st.media) - 1
    return item


def frame_array(item, max_side: int = 640, frame: Optional[int] = None) -> Optional[np.ndarray]:
    """Raw source pixels of the current frame at a bounded size (blocking)."""
    src = runtime.get_source(item)
    if src is None:
        return None
    idx = item.current_frame if frame is None else frame
    if item.kind == "VIDEO":
        from ..media import ffmpeg_tools as ff
        w, h = src.size_for(max_side)
        arr = src.preview_frame(idx, max_side) if src.frame_ready(idx, max_side) else None
        if arr is None:
            arr = ff.grab_frame(src.info, idx, w, h, high_precision=True)
        return arr
    arr = src.preview_frame(0, max_side if max_side > 0 else 0)
    if arr is None:
        return None
    h, w = arr.shape[:2]
    if max_side > 0 and max(w, h) > max_side:
        tw, th = fit_size(w, h, max_side)
        arr = resize(arr, tw, th)
    return arr


def undo_push(message: str) -> None:
    try:
        bpy.ops.ed.undo_push(message=message)
    except RuntimeError:
        pass
