"""Bottom strip: transport controls, timecode, scrub bar with in/out range, clip strip."""
from __future__ import annotations

import os

from .. import runtime
from . import controls, draw2d as d2, theme, widgets
from .media_browser import _fit_draw, _media_thumb
from .viewer import timecode


def draw(area, region, context, st, item, s):
    W, H = region.width, region.height
    d2.rect(0, 0, W, H, theme.BG)
    d2.rect(0, H - 1, W, 1, theme.BORDER)
    widgets.begin(area)
    pad = 8 * s
    bh = min(H - 2 * pad, 26 * s)
    by = (H - bh) / 2
    is_video = item is not None and item.kind == "VIDEO"
    playing = runtime.playback["playing"]
    x = pad
    for wid, txt, op, props, tip in (
            ("t_start", "|◀", "colorgd.frame_jump", {"end": False}, "Go to first frame (Home)"),
            ("t_prev", "◀|", "colorgd.frame_step", {"delta": -1}, "Previous frame (Left arrow)"),
            ("t_play", "❚❚" if playing else "▶", "colorgd.play_toggle", {}, "Play / pause (Space)"),
            ("t_next", "|▶", "colorgd.frame_step", {"delta": 1}, "Next frame (Right arrow)"),
            ("t_end", "▶|", "colorgd.frame_jump", {"end": True}, "Go to last frame (End)")):
        controls.button(area, x, by, 30 * s, bh, wid, txt, op, s, props=props, enabled=is_video, invoke=False,
                        active=(wid == "t_play" and playing), tip=tip)
        x += 32 * s
    controls.button(area, x + 4 * s, by, 42 * s, bh, "t_loop", "Loop", "", s, active=st.loop, enabled=is_video,
                    kind_prop=("loop", None), tip="Loop playback")
    x += 54 * s
    if is_video:
        on_key = any(k.frame == item.current_frame for k in item.keyframes)
        controls.button(area, x, by, 38 * s, bh, "t_key", "Key", "colorgd.keyframe_delete" if on_key
                        else "colorgd.keyframe_add", s, invoke=False, active=on_key,
                        tip="Delete the grade keyframe here (Shift+K)" if on_key
                        else "Keyframe the grade at the playhead (K)")
        x += 40 * s
        for wid, txt, nxt in (("t_kprev", "◆◀", False), ("t_knext", "▶◆", True)):
            controls.button(area, x, by, 30 * s, bh, wid, txt, "colorgd.keyframe_jump", s, props={"next": nxt},
                            invoke=False, enabled=len(item.keyframes) > 0,
                            tip="Next keyframe" if nxt else "Previous keyframe")
            x += 32 * s
        x += 6 * s
    if item is not None and is_video:
        cur = runtime.shown_frame(item)
        tc = timecode(cur, item.fps)
        d2.round_rect(x, by, 112 * s, bh, 4 * s, theme.FIELD)
        d2.text(x + 56 * s, by + bh / 2, tc, 12 * s, theme.accent(), align="CENTER", valign="CENTER")
        x += 120 * s
        sx, sw = x, W - x - 120 * s
        _scrub(area, item, sx, by, sw, bh, s)
        d2.text(W - pad, by + bh / 2 + 6 * s, "%d / %d" % (cur + 1, item.frame_count), 10 * s,
                theme.TEXT, align="RIGHT", valign="CENTER")
        d2.text(W - pad, by + bh / 2 - 7 * s, "In %d  Out %d" % (item.range_in, item.range_out), 8.5 * s,
                theme.TEXT2, align="RIGHT", valign="CENTER")
    else:
        _clip_strip(area, st, x, by - 2 * s, W - x - pad, bh + 4 * s, s)
    controls.tooltip(W, H, s)


def _scrub(area, item, x, y, w, h, s):
    n = max(1, item.frame_count)
    d2.round_rect(x, y, w, h, 3 * s, theme.FIELD)
    # a shot plays only its own part of the file: shade the rest
    if item.is_shot:
        a, b = runtime.frame_bounds(item)
        ax, bx = x + w * a / max(1, n - 1), x + w * b / max(1, n - 1)
        d2.rect(x, y, max(0.0, ax - x), h, (0, 0, 0, 0.45))
        d2.rect(bx, y, max(0.0, x + w - bx), h, (0, 0, 0, 0.45))
    # grade keyframes
    for k in item.keyframes:
        kx, ky, r = x + w * k.frame / max(1, n - 1), y + h / 2, 5 * s
        d2.poly_fill([(kx, ky - r), (kx + r, ky), (kx, ky + r), (kx - r, ky)],
                     theme.WHITE if k.frame == item.current_frame else theme.WARNING)
    # in/out range
    rx0 = x + w * item.range_in / max(1, n - 1)
    rx1 = x + w * item.range_out / max(1, n - 1)
    d2.rect(rx0, y, max(1.0, rx1 - rx0), 3 * s, theme.alpha(theme.SUCCESS, 0.8))
    # cached frames
    src = runtime.media().peek(item.uid)
    if src is not None and getattr(src, "provider", None) is not None:
        from ..media.proxy_manager import max_side
        prefs = runtime.addon_prefs()
        side = max_side(prefs.preview_quality if prefs else "BALANCED")
        pw, ph = src.size_for(side)
        cached = src.provider.cached_frames(pw, ph) if hasattr(src.provider, "cached_frames") else ()
        if cached:
            segs = [((x + w * f / max(1, n - 1), y + h - 3 * s), (x + w * f / max(1, n - 1) + 1, y + h - 3 * s))
                    for f in cached]
            d2.segments(segs, theme.alpha(theme.accent(), 0.5), 2 * s)
    # ticks
    step = max(1, int(round(item.fps))) if item.fps > 0 else 10
    while n / step > w / (8 * s):
        step *= 2
    segs = [((x + w * f / max(1, n - 1), y + 3 * s), (x + w * f / max(1, n - 1), y + 8 * s)) for f in range(0, n, step)]
    d2.segments(segs, (1, 1, 1, 0.15), 1.0)
    px = x + w * runtime.shown_frame(item) / max(1, n - 1)
    d2.rect(px - 1 * s, y - 3 * s, 2 * s, h + 6 * s, theme.ERROR)
    d2.circle(px, y + h + 3 * s, 4 * s, theme.ERROR)
    widgets.add(area, x, y - 4 * s, w, h + 8 * s, "scrub", "scrub", rect=(x, y, w, h), frames=n,
                tip="Drag to scrub.  I / O: set In / Out at the playhead.  K: keyframe the grade")


def _clip_strip(area, st, x, y, w, h, s):
    if not len(st.media):
        d2.text(x + 8 * s, y + h / 2, "No clips", 10 * s, theme.TEXT2, valign="CENTER")
        return
    cw = h * 16 / 9
    for i, it in enumerate(st.media):
        cx = x + i * (cw + 6 * s)
        if cx > x + w:
            break
        active = i == st.media_index
        d2.round_rect(cx - 2 * s, y - 2 * s, cw + 4 * s, h + 4 * s, 3 * s, theme.accent() if active else theme.PANEL2)
        tex = None if it.missing else _media_thumb(it)
        _fit_draw(tex, "media:" + it.uid, cx, y, cw, h)
        widgets.add(area, cx, y, cw, h, "clip:%d" % i, "media_item", index=i, tip=os.path.basename(it.filepath))
