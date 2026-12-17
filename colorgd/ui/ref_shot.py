"""Reference-shot compare: the Shot Match reference clip, graded with its own
grade, as the 'before' image of the viewer's wipe / split / original modes.

The reference frame is fetched once (main thread), graded by a background job with
the shared CPU pipeline and uploaded as a texture on the main thread.
"""
from __future__ import annotations

from typing import Any, Dict

from .. import grading, runtime

_S: Dict[str, Any] = {"src_key": None, "src": None, "key": None, "tex": None, "pending": None, "result": None}


def free() -> None:
    _S.update(src_key=None, src=None, key=None, tex=None, pending=None, result=None)


def reference(st, item):
    """The reference clip when the viewer compares against it, else None."""
    return available(st, item) if st.compare_ref == "SHOT" else None


def available(st, item):
    """The reference clip if it can be compared with ``item`` (exists, online, not ``item`` itself)."""
    if not st.match_ref_uid or item is None or item.uid == st.match_ref_uid:
        return None
    for it in st.media:
        if it.uid == st.match_ref_uid and not it.missing:
            return it
    return None


def texture(st, ref, side: int):
    """Graded reference texture (may be the previous one while a new one is graded)."""
    from ..operators.common import frame_array
    from ..utils.imageops import to_float
    src_key = (ref.uid, ref.filepath, ref.current_frame, side)
    if _S["src_key"] != src_key:
        arr = frame_array(ref, side)
        if arr is None:
            return _S["tex"]
        if arr.ndim == 3 and arr.shape[2] == 4:
            arr = arr[..., :3]
        _S["src_key"], _S["src"] = src_key, to_float(arr)
    src = _S["src"]
    h, w = src.shape[:2]
    grade = grading.item_grade(ref, ref.current_frame)
    pk = grading.pack_item(st, ref, grade, st.viewer_display, w, h)
    key = (src_key, pk.key)
    if _S["key"] == key and _S["tex"] is not None:
        return _S["tex"]
    res = _S["result"]
    if res is not None and res[0] == key:
        from ..gpu.texture_manager import np_to_texture
        _S["tex"], _S["key"], _S["result"] = np_to_texture(res[1]), key, None
        return _S["tex"]
    if _S["pending"] != key:
        _S["pending"] = key
        frame = ref.current_frame

        def work(src=src, pk=pk, key=key):
            from ..core.color_pipeline import render
            return key, render(src, pk, frame)

        def done(r):
            _S["result"], _S["pending"] = r, None
            runtime.request_redraw(["VIEWER"])

        runtime.jobs().submit("ref_shot", work, done)
    return _S["tex"]


def label(st) -> str:
    for it in st.media:
        if it.uid == st.match_ref_uid:
            import os
            return "Ref: " + (os.path.basename(it.filepath) or "shot")
    return "Ref shot"

