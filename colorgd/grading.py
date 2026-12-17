"""Bridge between the Blender properties and the shared colour pipeline.

Every consumer (viewer, scopes, eyedroppers, auto grade, preset thumbnails,
image / video / LUT export) packs grades through :func:`pack`, so they all see
the identical parameter block.
"""
from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any, Dict, Optional

from .core import animation as anim
from .core import grade_schema as gs
from .core.param_layout import PackContext, PackedGrade, neutral_grade, pack_grade
from .props import grade_to_dict

_PACK_CACHE: "OrderedDict[str, PackedGrade]" = OrderedDict()
_PACK_MAX = 24


_KEY_CACHE: "OrderedDict[tuple, list]" = OrderedDict()


def item_keys(item) -> list:
    """Parsed keyframes of ``item`` (cached by content)."""
    raw = tuple((k.frame, k.grade) for k in item.keyframes)
    if not raw:
        return []
    keys = _KEY_CACHE.get(raw)
    if keys is None:
        keys = anim.parse_keys(raw)
        _KEY_CACHE[raw] = keys
        while len(_KEY_CACHE) > 16:
            _KEY_CACHE.popitem(last=False)
    return keys


_TRACK_CACHE: "OrderedDict[str, dict]" = OrderedDict()


def item_tracks(item) -> dict:
    """Parsed window tracks of ``item`` (cached by content; the dict is a fresh copy, the tracks are shared:
    replace a track instead of changing it in place)."""
    raw = getattr(item, "tracks", "")
    if not raw:
        return {}
    tr = _TRACK_CACHE.get(raw)
    if tr is None:
        tr = anim.parse_tracks(raw)
        _TRACK_CACHE[raw] = tr
        while len(_TRACK_CACHE) > 16:
            _TRACK_CACHE.popitem(last=False)
    else:
        _TRACK_CACHE.move_to_end(raw)
    return dict(tr)


def _ease() -> bool:
    from . import runtime
    st = runtime.scene_state()
    return bool(getattr(st, "keyframe_ease", True)) if st is not None else True


def item_grade(item, frame: Optional[int] = None) -> Dict[str, Any]:
    """Grade of ``item``; with ``frame``: the animated grade at that frame (keyframes, window tracks).

    Paused at the clip's playhead the inspector values are used (they are the
    keyframed grade there, plus any edit that is about to be keyed)."""
    from . import runtime
    base = grade_to_dict(item.grade)
    if frame is None:
        return base
    keys = item_keys(item)
    tracks = item_tracks(item)
    if not keys and not tracks:
        return base
    playing = runtime.playback["playing"] and runtime.playback["uid"] == item.uid
    if keys and (playing or int(frame) != int(item.current_frame)):
        g = anim.evaluate(keys, int(frame), _ease())
    else:
        g = base
    return anim.apply_tracks(g, tracks, int(frame)) if tracks else g


def sync_to_frame(item) -> None:
    """Show the keyframed grade at the playhead in the inspector."""
    from . import runtime
    from .props import dict_to_grade
    keys = item_keys(item)
    if not keys:
        return
    runtime.grade_syncing = True
    try:
        dict_to_grade(item.grade, anim.evaluate(keys, int(item.current_frame), _ease()))
    finally:
        runtime.grade_syncing = False


def set_key(item, frame: int, grade: Dict[str, Any]) -> None:
    js = json.dumps(grade, sort_keys=True, separators=(",", ":"))
    for k in item.keyframes:
        if k.frame == frame:
            k.grade = js
            return
    k = item.keyframes.add()
    k.frame, k.grade = int(frame), js
    _sort_keys(item)


def _sort_keys(item) -> None:
    data = sorted(((k.frame, k.grade) for k in item.keyframes), key=lambda x: x[0])
    for k, (f, g) in zip(item.keyframes, data):
        k.frame, k.grade = f, g


def delete_key(item, frame: int) -> bool:
    for i, k in enumerate(item.keyframes):
        if k.frame == frame:
            item.keyframes.remove(i)
            return True
    return False


def write_key_if_edited(item) -> bool:
    """Auto key: if the inspector grade differs from the animation at the playhead,
    store it as a keyframe there. Returns True if a keyframe was written."""
    keys = item_keys(item)
    if not keys:
        return False
    base = grade_to_dict(item.grade)
    if anim.same_grade(base, anim.evaluate(keys, int(item.current_frame), _ease())):
        return False
    set_key(item, int(item.current_frame), base)
    return True


def make_frame_packer(segments, input_space: str, working: str, output_space: str, width: int, height: int,
                      ease: bool = True):
    """Thread-safe ``frame -> PackedGrade`` for exports of animated grades / conformed shots.

    ``segments``: [(first, last, base grade, keyframes, tracks)], the shot covering
    a frame is used (the nearest one for frames outside every shot)."""
    from .utils.concurrency import Lock
    cache: "OrderedDict[str, PackedGrade]" = OrderedDict()
    lock = Lock()
    ctx = PackContext(input_space=input_space, working=working, output_space=output_space,
                      width=int(width), height=int(height))

    def seg_for(f):
        best, dist = segments[0], None
        for sg in segments:
            if sg[0] <= f <= sg[1]:
                return sg
            d = min(abs(f - sg[0]), abs(f - sg[1]))
            if dist is None or d < dist:
                best, dist = sg, d
        return best

    def pk_at(frame: int) -> PackedGrade:
        _a, _b, base, keys, tracks = seg_for(int(frame))
        g = anim.evaluate(keys, int(frame), ease) if keys else base
        if tracks:
            g = anim.apply_tracks(g, tracks, int(frame))
        k = json.dumps(g, sort_keys=True, separators=(",", ":"))
        with lock:
            pk = cache.get(k)
            if pk is not None:
                cache.move_to_end(k)
                return pk
        pk = pack_grade(g, ctx)
        with lock:
            cache[k] = pk
            while len(cache) > 8:
                cache.popitem(last=False)
        return pk
    return pk_at


def make_tnr_fn(segments, ease: bool = True):
    """``frame -> temporal NR settings or None`` for exports (same segments as ``make_frame_packer``);
    None when no frame of any segment uses temporal noise reduction."""
    from .core import temporal_nr as tn
    if not any(tn.settings(sg[2]["params"]) or any(tn.settings(k[1]["params"]) for k in sg[3])
               for sg in segments):
        return None

    def seg_for(f):
        best, dist = segments[0], None
        for sg in segments:
            if sg[0] <= f <= sg[1]:
                return sg
            d = min(abs(f - sg[0]), abs(f - sg[1]))
            if dist is None or d < dist:
                best, dist = sg, d
        return best

    def at(frame: int):
        _a, _b, base, keys, _tr = seg_for(int(frame))
        g = anim.evaluate(keys, int(frame), ease) if keys else base
        return tn.settings(g["params"])
    return at


def item_segment(item):
    """(first, last, base grade, keyframes, tracks) of a clip, for ``make_frame_packer``."""
    a, b = (item.range_in, item.range_out) if item.is_shot else (0, max(0, item.frame_count - 1))
    return (a, b, grade_to_dict(item.grade), item_keys(item), item_tracks(item))


def is_animated(item) -> bool:
    return bool(len(item.keyframes)) or bool(item.tracks)


def pack(grade: Dict[str, Any], input_space: str, working: str, output_space: str, width: int, height: int,
         highlight: bool = False) -> PackedGrade:
    ctx = PackContext(input_space=input_space, working=working, output_space=output_space,
                      highlight=highlight, width=int(width), height=int(height))
    key = json.dumps(grade, sort_keys=True, separators=(",", ":")) + repr(ctx)
    pk = _PACK_CACHE.get(key)
    if pk is None:
        pk = pack_grade(grade, ctx)
        _PACK_CACHE[key] = pk
        while len(_PACK_CACHE) > _PACK_MAX:
            _PACK_CACHE.popitem(last=False)
    else:
        _PACK_CACHE.move_to_end(key)
    return pk


def clear_cache() -> None:
    _PACK_CACHE.clear()


def reference_grade(st, item) -> Optional[Dict[str, Any]]:
    """Grade shown as 'before' for compare modes / bypass."""
    ref = st.compare_ref
    if st.bypass or ref in ("ORIGINAL", "SHOT"):
        return neutral_grade()
    data = st.snapshot(ref)
    if not data:
        return neutral_grade()
    try:
        return gs.normalize_grade(json.loads(data))
    except (ValueError, TypeError):
        return neutral_grade()


def export_output_space(settings, kind: str, fmt: str = "", input_space: str = "") -> str:
    """AUTO: Linear for EXR, sRGB for every other still image (PNG/JPEG/TIFF are
    viewed as sRGB, also when the frame comes from a video). Video files: an HDR
    (PQ / HLG) source keeps its own HDR space, everything else is Rec.709."""
    if settings.color_space != "AUTO":
        return settings.color_space
    if fmt == "OPEN_EXR":
        return "LINEAR"
    if fmt:
        return "SRGB"
    if kind == "VIDEO" and input_space in ("REC2100_PQ", "REC2100_HLG"):
        return input_space
    return "REC709" if kind == "VIDEO" else "SRGB"


def pack_item(st, item, grade: Dict[str, Any], output_space: str, width: int, height: int,
              highlight: bool = False) -> PackedGrade:
    return pack(grade, item.input_space, st.working_space, output_space, width, height, highlight)
