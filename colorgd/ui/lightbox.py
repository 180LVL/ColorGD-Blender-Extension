"""Lightbox: every clip / shot of the media pool as a graded tile, in place of the viewer.

Tiles are rendered with the real CPU pipeline on a worker thread (one frame per clip:
the playhead frame, with keyframes and window tracks evaluated there)."""
from __future__ import annotations

import json
from typing import Optional

import numpy as np

from .. import grading, runtime
from ..core import color_pipeline as cpu
from ..utils.imageops import fit_size, resize
from . import draw2d as d2
from . import theme, widgets

TILE_RENDER = 360
_BATCH = 4


def _key(st, item) -> str:
    g = grading.item_grade(item, int(item.current_frame)) if item.kind == "VIDEO" else grading.item_grade(item)
    h = hash(json.dumps(g, sort_keys=True, separators=(",", ":")))
    return "lb:%s:%d:%s:%s:%x" % (item.uid, item.current_frame, st.working_space, st.viewer_display,
                                  h & 0xFFFFFFFF)


def _tex(key):
    t = runtime.thumb_tex.get(key)
    if t is None:
        arr = runtime.thumb_np.get(key)
        if isinstance(arr, np.ndarray):
            from ..gpu.texture_manager import np_to_texture
            t = np_to_texture(arr)
            runtime.thumb_tex[key] = t
    return t


def _prune(keep):
    for d in (runtime.thumb_np, runtime.thumb_tex):
        for k in [k for k in d if k.startswith("lb:") and k not in keep]:
            d.pop(k, None)


def _request(st, todo):
    """todo: list of (key, item). Renders the missing tiles in one background job."""
    if not todo or runtime.jobs().busy("lightbox"):
        return
    jobs = []
    for key, it in todo[:_BATCH]:
        src = runtime.get_source(it)
        if src is None or it.missing:
            runtime.thumb_np[key] = "missing"
            continue
        grade = grading.item_grade(it, int(it.current_frame)) if it.kind == "VIDEO" else grading.item_grade(it)
        if it.kind == "VIDEO":
            w, h = src.size_for(TILE_RENDER)
            jobs.append((key, ("video", src.info, int(it.current_frame), w, h), grade, it.input_space))
        else:
            arr = src.preview_frame(0, TILE_RENDER)
            if arr is None:
                continue
            jobs.append((key, ("array", arr), grade, it.input_space))
    if not jobs:
        runtime.request_redraw(["VIEWER"])
        return
    working, display = st.working_space, st.viewer_display

    def work():
        from ..media import ffmpeg_tools as ff
        out = []
        for key, srcdesc, grade, ispace in jobs:
            try:
                if srcdesc[0] == "video":
                    _k, info, f, w, h = srcdesc
                    arr = ff.grab_frame(info, f, w, h, high_precision=False)
                else:
                    arr = srcdesc[1]
                if arr is None:
                    out.append((key, "missing"))
                    continue
                arr = np.asarray(arr)[..., :3]
                if arr.dtype.kind != "f":
                    from ..utils.imageops import to_float
                    arr = to_float(arr)
                h, w = arr.shape[:2]
                tw, th = fit_size(w, h, TILE_RENDER)
                if (tw, th) != (w, h):
                    arr = resize(arr, tw, th)
                pk = grading.pack(grade, ispace, working, display, tw, th)
                out.append((key, np.clip(cpu.render(arr, pk, 0, threads=1), 0, 1)))
            except Exception as exc:  # noqa: BLE001 - a broken clip shows an error tile
                out.append((key, "error: %s" % exc))
        return out

    def done(res):
        for key, arr in res:
            runtime.thumb_np[key] = arr
            runtime.thumb_tex.pop(key, None)
        runtime.request_redraw(["VIEWER"])

    runtime.jobs().submit("lightbox", work, done)


def items(st):
    return [(i, it) for i, it in enumerate(st.media) if it.kind in ("VIDEO", "IMAGE", "RENDER")]


def draw(area, W, H, s, st, rect):
    """Draw the lightbox grid into ``rect`` (x, y, w, h)."""
    x0, y0, w0, h0 = rect
    lst = items(st)
    d2.rect(x0, y0, w0, h0, (0.07, 0.07, 0.08, 1.0))
    if not lst:
        d2.text(x0 + w0 / 2, y0 + h0 / 2, "The media pool is empty", 12 * s, theme.TEXT2, align="CENTER")
        return
    tile = max(100.0, float(st.lightbox_size)) * s
    gap = 10 * s
    label_h = 30 * s
    cols = max(1, int((w0 - gap) // (tile + gap)))
    tw = (w0 - gap * (cols + 1)) / cols
    th = tw * 9 / 16
    rows = (len(lst) + cols - 1) // cols
    cell_h = th + label_h + gap
    total = rows * cell_h + gap
    scroll = runtime.area_state.setdefault("lightbox", {}).get("scroll", 0.0)
    scroll = max(0.0, min(scroll, max(0.0, total - h0)))
    runtime.area_state["lightbox"]["scroll"] = scroll
    runtime.area_state["lightbox"]["max_scroll"] = max(0.0, total - h0)
    keys, todo = set(), []
    d2.scissor(x0, y0, w0, h0)
    active = st.media_index
    for n, (idx, it) in enumerate(lst):
        r, c = divmod(n, cols)
        tx = x0 + gap + c * (tw + gap)
        ty = y0 + h0 - gap - (r + 1) * cell_h + gap + scroll
        if ty + cell_h < y0 or ty > y0 + h0:
            continue
        iy = ty + label_h
        key = _key(st, it)
        keys.add(key)
        arr = runtime.thumb_np.get(key)
        d2.rect(tx, iy, tw, th, (0.03, 0.03, 0.035, 1))
        if isinstance(arr, np.ndarray):
            tex = _tex(key)
            ah, aw = arr.shape[:2]
            sc = min(tw / aw, th / ah)
            d2.texture(tex, tx + (tw - aw * sc) / 2, iy + (th - ah * sc) / 2, aw * sc, ah * sc)
        elif isinstance(arr, str):
            d2.text(tx + tw / 2, iy + th / 2, "Offline" if arr == "missing" else "Cannot render", 10 * s,
                    theme.TEXT2, align="CENTER", valign="CENTER")
        else:
            d2.text(tx + tw / 2, iy + th / 2, "Rendering…", 10 * s, theme.TEXT2, align="CENTER", valign="CENTER")
            todo.append((key, it))
        if idx == active:
            d2.round_rect_outline(tx - 3 * s, iy - 3 * s, tw + 6 * s, th + 6 * s, 3 * s, theme.accent(), 2 * s)
        name = (it.shot_name if it.is_shot and it.shot_name else it.filepath.replace("\\", "/").split("/")[-1])
        d2.text(tx, ty + 14 * s, name, 10 * s, theme.TEXT if idx == active else theme.TEXT2, clip_w=tw)
        info = []
        if it.kind == "VIDEO":
            a, b = runtime.frame_bounds(it)
            info.append("%d-%d" % (a + 1, b + 1))
            if len(it.keyframes):
                info.append("%d keys" % len(it.keyframes))
        if st.match_ref_uid and st.match_ref_uid == it.uid:
            info.append("REFERENCE")
        d2.text(tx, ty + 2 * s, "  ".join(info), 9 * s, theme.TEXT2, clip_w=tw)
        widgets.add(area, tx, ty, tw, th + label_h, "lb:%d" % idx, "media_item",
                    tip="Click to select, double-click to open in the viewer", index=idx, lightbox=True)
    d2.scissor_off()
    _prune(keys | {k for k, _ in todo})
    _request(st, todo)


def scroll_by(delta: float) -> None:
    stt = runtime.area_state.setdefault("lightbox", {})
    stt["scroll"] = max(0.0, min(stt.get("max_scroll", 0.0), stt.get("scroll", 0.0) + delta))


def tile_for(st, index: int) -> Optional[str]:
    """Cache key of the tile of media item ``index`` (for tests)."""
    if 0 <= index < len(st.media):
        return _key(st, st.media[index])
    return None
