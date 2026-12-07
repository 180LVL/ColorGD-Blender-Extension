"""Center viewer: graded image (GPU), before/after compare, wipes, overlays, eyedroppers."""
from __future__ import annotations

import math
import time

import numpy as np

from .. import grading, runtime
from ..core import color_math as cm
from ..core import color_pipeline as cpu
from ..core import framing
from ..media.proxy_manager import max_side
from . import controls, draw2d as d2, ref_shot, theme, widgets

TOP_BAR = 24
BOTTOM_BAR = 22


def timecode(frame: int, fps: float) -> str:
    if fps <= 0:
        return "%d" % frame
    nf = int(round(fps))
    f = frame % nf
    secs = frame // nf
    return "%02d:%02d:%02d:%02d" % (secs // 3600, (secs // 60) % 60, secs % 60, f)


def image_rect(st, item, x, y, w, h):
    iw, ih = max(1, item.width), max(1, item.height)
    scale = st.zoom if st.zoom > 0 else min(w / iw, h / ih)
    dw, dh = iw * scale, ih * scale
    return x + (w - dw) / 2 + st.pan_x, y + (h - dh) / 2 + st.pan_y, dw, dh, scale


def _draw_tex(eng, W, H, rect, after, before, mode, wipe, clip, false_color=False):
    x, y, w, h = rect
    if eng.gpu.ensure():
        sh = eng.gpu.shaders["display"]
        sh.bind()
        sh.uniform_sampler("after", after)
        sh.uniform_sampler("before", before or after)
        for name, val in (("rect", (x / W * 2 - 1, y / H * 2 - 1, (x + w) / W * 2 - 1, (y + h) / H * 2 - 1)),
                          ("uvr", (0.0, 0.0, 1.0, 1.0)), ("mode", (float(mode), float(wipe), 1.0 if clip else 0.0,
                                                                           1.0 if false_color else 0.0))):
            try:
                sh.uniform_float(name, val)
            except ValueError:
                pass
        eng.gpu._batch("display").draw(sh)
        return
    # fallback without custom shaders: wipes through UV sub-rectangles
    if mode == 1:
        d2.texture(before or after, x, y, w, h)
    elif mode == 2:
        d2.texture(before or after, x, y, w * wipe, h, (0, 0, wipe, 1))
        d2.texture(after, x + w * wipe, y, w * (1 - wipe), h, (wipe, 0, 1, 1))
    elif mode == 3:
        d2.texture(after, x, y, w, h * wipe, (0, 0, 1, wipe))
        d2.texture(before or after, x, y + h * wipe, w, h * (1 - wipe), (0, wipe, 1, 1))
    else:
        d2.texture(after, x, y, w, h)


def _empty_state(area, W, H, s, text, sub="", button=None):
    d2.text(W / 2, H / 2 + 26 * s, text, 15 * s, theme.TEXT, align="CENTER")
    if sub:
        d2.text(W / 2, H / 2 + 6 * s, sub, 11 * s, theme.TEXT2, align="CENTER")
    if button:
        label, op, props = button
        bw = max(160 * s, d2.text_width(label, 11 * s) + 30 * s)
        controls.button(area, W / 2 - bw / 2, H / 2 - 34 * s, bw, 26 * s, "empty_btn", label, op, s, props=props,
                        active=True)


def draw(area, region, context, st, item, s):
    W, H = region.width, region.height
    d2.rect(0, 0, W, H, theme.BG)
    widgets.begin(area)
    eng = runtime.engine()
    if st.lightbox:
        _draw_lightbox(area, W, H, s, st)
        return
    if item is None:
        _empty_state(area, W, H, s, "No media", "Drag images or videos into the media pool, or import them",
                     ("Import Media…", "colorgd.media_open", {}))
        return
    src = runtime.get_source(item)
    if src is None or item.missing:
        err = runtime.media().error(item.uid) or "The file is offline"
        _empty_state(area, W, H, s, "Media offline: %s" % item.filepath.split("\\")[-1].split("/")[-1], err,
                     ("Relink…", "colorgd.media_replace", {}))
        return
    prefs = runtime.addon_prefs()
    side = max_side(prefs.preview_quality if prefs else "BALANCED")
    frame = runtime.shown_frame(item)
    loading = False
    if item.kind == "VIDEO":
        arr = src.preview_frame(frame, side, rgba=True)
        if arr is None:
            arr = src.fallback_frame(frame, side, rgba=True)
            loading = True
        key = (item.uid, src.path, side, frame if not loading else ("fb", id(arr)))
    else:
        arr = src.preview_frame(0, side)
        key = (item.uid, src.path, side)
    if arr is None:
        _empty_state(area, W, H, s, "Decoding…", src.path)
        runtime.request_redraw(["VIEWER"])
        return
    grade = grading.item_grade(item, frame)
    tnr_busy = False
    if item.kind == "VIDEO" and not loading:
        from ..core import temporal_nr as tn
        tset = tn.settings(grade["params"])
        if tset is not None and not (runtime.playback["playing"] and runtime.playback["uid"] == item.uid):
            from ..media import tnr_preview
            den, tnr_busy = tnr_preview.get(item, src, frame, arr.shape[1], arr.shape[0], tset)
            if den is not None:
                arr = den
                key = key + ("tnr", tset)
    eng.set_source(key, arr)
    ah, aw = arr.shape[:2]
    pk_after = grading.pack_item(st, item, grade, st.viewer_display, aw, ah, highlight=st.highlight)
    cmp_mode = st.compare_mode
    need_before = st.bypass or cmp_mode != "GRADED"
    ref_item = None if st.bypass else ref_shot.reference(st, item)
    pk_before = grading.pack_item(st, item, grading.reference_grade(st, item), st.viewer_display, aw, ah)         if (need_before and ref_item is None) else None
    after, before = eng.update(pk_after, pk_before, frame, runtime.jobs(), redraw=lambda: runtime.request_redraw(["VIEWER"]))
    if ref_item is not None and need_before:
        before = ref_shot.texture(st, ref_item, side)  # graded reference shot (None while it is graded)
    runtime.area_state.setdefault("viewer", {}).update(pk_after=pk_after, frame=frame, src_key=key)
    _schedule_scopes(st, item, arr, pk_after, grade, frame, key)

    vx, vy, vw, vh = 8 * s, BOTTOM_BAR * s, W - 16 * s, H - (TOP_BAR + BOTTOM_BAR) * s
    clip = st.show_clipping
    rects = []
    if after is not None:
        if cmp_mode == "SIDE_BY_SIDE" and not st.bypass:
            half = (vw - 8 * s) / 2
            r1 = image_rect(st, item, vx, vy, half, vh)
            r2 = image_rect(st, item, vx + half + 8 * s, vy, half, vh)
            _draw_tex(eng, W, H, r1[:4], after, before, 1, 0.5, clip, st.false_color)
            _draw_tex(eng, W, H, r2[:4], after, before, 0, 0.5, clip, st.false_color)
            rects = [r1, r2]
            ref = _ref_label(st, item)
            d2.text(r1[0] + 6 * s, r1[1] + r1[3] - 16 * s, ref, 10 * s, theme.TEXT)
            d2.text(r2[0] + 6 * s, r2[1] + r2[3] - 16 * s, "Graded", 10 * s, theme.TEXT)
        else:
            r = image_rect(st, item, vx, vy, vw, vh)
            mode = 1 if (st.bypass or cmp_mode == "ORIGINAL") else {"WIPE_V": 2, "WIPE_H": 3}.get(cmp_mode, 0)
            _draw_tex(eng, W, H, r[:4], after, before, mode, st.wipe_pos, clip, st.false_color)
            rects = [r]
            x, y, w, h, _sc = r
            if mode == 2 and not st.bypass:
                lx = x + w * st.wipe_pos
                d2.segments([((lx, y), (lx, y + h))], theme.WHITE, 1.5 * s)
                d2.circle(lx, y + h / 2, 7 * s, theme.WHITE)
                d2.circle(lx, y + h / 2, 5 * s, theme.accent())
                widgets.add(area, lx - 8 * s, y, 16 * s, h, "wipe", "wipe", tip="Drag to move the wipe", axis="X",
                            rect=(x, y, w, h))
                _ab_labels(st, x, y, w, h, s, True, item)
            elif mode == 3 and not st.bypass:
                ly = y + h * st.wipe_pos
                d2.segments([((x, ly), (x + w, ly))], theme.WHITE, 1.5 * s)
                d2.circle(x + w / 2, ly, 7 * s, theme.WHITE)
                d2.circle(x + w / 2, ly, 5 * s, theme.accent())
                widgets.add(area, x, ly - 8 * s, w, 16 * s, "wipe", "wipe", tip="Drag to move the wipe", axis="Y",
                            rect=(x, y, w, h))
                _ab_labels(st, x, y, w, h, s, False, item)
    else:
        d2.text(W / 2, H / 2, "Rendering preview (CPU)…", 12 * s, theme.TEXT2, align="CENTER")
        runtime.request_redraw(["VIEWER"])
    for r in rects:
        x, y, w, h, _sc = r
        widgets.add(area, x, y, w, h, "img", "viewer", rect=(x, y, w, h))
    if loading:
        runtime.request_redraw(["VIEWER"])
    if eng.gpu.pool.created:
        # allocating an offscreen inside a draw callback can drop what was rendered
        # into it in this draw: upload and grade again on the next redraw
        eng.gpu.pool.created = False
        eng.src_key = None
        import bpy
        # tag_redraw from inside a draw callback is ignored: ask again from a timer
        bpy.app.timers.register(lambda: runtime.request_redraw(["VIEWER"]), first_interval=0.02)

    for r in rects:
        draw_guides(st, r[:4], s)
    if rects and not st.bypass:
        from . import secondary_overlay
        secondary_overlay.draw(area, st, item, rects[-1][:4], frame, s)
    if st.false_color and rects:
        _false_color_legend(W, H, s, eng)
    _top_bar(area, W, H, s, st, item, eng, src, loading)
    if tnr_busy and rects:
        x, y, w, h, _sc = rects[-1]
        d2.text(x + w - 8 * s, y + h - 16 * s, "Temporal NR…", 10 * s, theme.WARNING, align="RIGHT")
    _bottom_bar(area, W, s, st, rects)
    if runtime.eyedropper:
        txt = {"WB": "White balance picker: click a neutral area", "QUAL": "Qualifier picker: click a colour",
               "QUAL_ADD": "Qualifier add: click a colour to include"}[runtime.eyedropper]
        tw = d2.text_width(txt, 11 * s) + 20 * s
        d2.round_rect(W / 2 - tw / 2, H - (TOP_BAR + 30) * s, tw, 22 * s, 4 * s, theme.alpha(theme.accent(), 0.92))
        d2.text(W / 2, H - (TOP_BAR + 19) * s, txt, 11 * s, theme.WHITE, align="CENTER", valign="CENTER")
    _toast(W, s)
    controls.tooltip(W, H, s)


def draw_guides(st, rect, s):
    x, y, w, h = rect
    fx, fy, fw, fh = framing.guide_frame(st.guide_aspect, x, y, w, h)
    if st.guide_aspect != "NONE":
        col = (0.0, 0.0, 0.0, st.guide_opacity)
        if fw < w - 0.5:
            d2.rect(x, y, fx - x, h, col)
            d2.rect(fx + fw, y, x + w - fx - fw, h, col)
        if fh < h - 0.5:
            d2.rect(x, y, w, fy - y, col)
            d2.rect(x, fy + fh, w, y + h - fy - fh, col)
        d2.round_rect_outline(fx, fy, fw, fh, 0, (1, 1, 1, 0.35), 1.0)
        lab = dict((k, l) for k, l, _d in framing.GUIDE_ASPECTS).get(st.guide_aspect, st.guide_aspect)
        d2.text(fx + 6 * s, fy + fh - 15 * s, lab, 9 * s, (1, 1, 1, 0.6))
    if st.guide_safe:
        for f, a in ((0.93, 0.5), (0.90, 0.35)):
            d2.round_rect_outline(fx + fw * (1 - f) / 2, fy + fh * (1 - f) / 2, fw * f, fh * f, 0, (1, 1, 1, a), 1.0)
    if st.guide_thirds:
        segs = [((fx + fw * t, fy), (fx + fw * t, fy + fh)) for t in (1 / 3, 2 / 3)]
        segs += [((fx, fy + fh * t), (fx + fw, fy + fh * t)) for t in (1 / 3, 2 / 3)]
        d2.segments(segs, (1, 1, 1, 0.4), 1.0)
    if st.guide_center:
        cx, cy, L = fx + fw / 2, fy + fh / 2, 12 * s
        d2.segments([((cx - L, cy), (cx + L, cy)), ((cx, cy - L), (cx, cy + L))], (1, 1, 1, 0.7), 1.0)


def _false_color_legend(W, H, s, eng):
    from ..core import false_color as fc
    if not eng.gpu.ensure():
        d2.text(W / 2, (BOTTOM_BAR + 10) * s, "False colour needs GPU shaders", 10 * s, theme.WARNING, align="CENTER")
        return
    rows = fc.legend()
    sw, gap, fs = 12 * s, 6 * s, 9 * s
    widths = [sw + 4 * s + d2.text_width("%s %s" % (rng, lab), fs) for rng, lab, _c in rows]
    total = sum(widths) + gap * (len(rows) - 1) + 16 * s
    x = max(8 * s, W / 2 - total / 2)
    y = H - (TOP_BAR + 26) * s  # top of the viewer: the toast uses the bottom
    d2.round_rect(x, y, total, 20 * s, 4 * s, (0.08, 0.08, 0.09, 0.88))
    x += 8 * s
    for (rng, lab, col), wd in zip(rows, widths):
        d2.rect(x, y + 4 * s, sw, sw, tuple(col) + (1.0,))
        d2.text(x + sw + 4 * s, y + 6 * s, "%s %s" % (rng, lab), fs, theme.TEXT)
        x += wd + gap


def _ref_label(st, item) -> str:
    if st.compare_ref == "SHOT":
        return ref_shot.label(st) if ref_shot.reference(st, item) is not None else "Original"
    return {"ORIGINAL": "Original"}.get(st.compare_ref, "Grade " + st.compare_ref[-1])


def _ab_labels(st, x, y, w, h, s, vertical, item=None):
    ref = _ref_label(st, item)
    if vertical:
        d2.text(x + 6 * s, y + h - 16 * s, ref, 10 * s, theme.TEXT)
        d2.text(x + w - 6 * s, y + h - 16 * s, "Graded", 10 * s, theme.TEXT, align="RIGHT")
    else:
        d2.text(x + 6 * s, y + h - 16 * s, ref, 10 * s, theme.TEXT)
        d2.text(x + 6 * s, y + 6 * s, "Graded", 10 * s, theme.TEXT)


def _top_bar(area, W, H, s, st, item, eng, src, loading):
    y = H - TOP_BAR * s
    d2.rect(0, y, W, TOP_BAR * s, theme.PANEL)
    name = src.meta.name
    parts = [name, "%d × %d" % (item.width, item.height)]
    if item.kind == "VIDEO":
        parts.append("%s fps" % (item.fps_text or "%.3f" % item.fps))
        cur = runtime.shown_frame(item)
        parts.append("%s  (%d / %d)" % (timecode(cur, item.fps), cur + 1, item.frame_count))
    elif item.kind == "RENDER":
        parts.append("Blender render")
    d2.text(10 * s, y + 7 * s, "   •   ".join(parts), 10.5 * s, theme.TEXT, clip_w=W * 0.6)
    right = "%s %.1f ms" % (eng.mode_label, eng.last_ms)
    if loading:
        right = "decoding…   " + right
    if st.bypass:
        right = "BYPASS   " + right
    x = W - 10 * s
    w = d2.text(x, y + 7 * s, right, 10 * s, theme.WARNING if st.bypass else theme.TEXT2, align="RIGHT")
    from ..core.color_management import INPUT_SPACES
    cs = INPUT_SPACES.get(item.input_space)
    lab = "In: %s%s" % (cs.label if cs else item.input_space, " (assumed)" if item.input_assumed else "")
    d2.text(x - w - 16 * s, y + 7 * s, lab, 10 * s, theme.WARNING if item.input_assumed else theme.TEXT2, align="RIGHT")


def _sidebar_overlap(area) -> float:
    """Width of the inspector sidebar drawn over the right of the viewer region (region overlap)."""
    win = next((r for r in area.regions if r.type == "WINDOW"), None)
    ui = next((r for r in area.regions if r.type == "UI"), None)
    if win is None or ui is None or ui.width <= 1:
        return 0.0
    return float(max(0, min(ui.width, win.x + win.width - ui.x)))


def _draw_lightbox(area, W, H, s, st):
    from . import lightbox
    usable = W - _sidebar_overlap(area)
    lightbox.draw(area, W, H, s, st, (8 * s, BOTTOM_BAR * s, usable - 16 * s, H - (TOP_BAR + BOTTOM_BAR) * s))
    d2.rect(0, H - TOP_BAR * s, W, TOP_BAR * s, theme.PANEL)
    n = len(lightbox.items(st))
    d2.text(10 * s, H - TOP_BAR * s + 7 * s, "Lightbox  -  %d clip%s, graded at each clip's playhead" % (
        n, "" if n == 1 else "s"), 11 * s, theme.TEXT)
    d2.rect(0, 0, W, BOTTOM_BAR * s, theme.PANEL)
    lab = "Close Lightbox"
    bw = d2.text_width(lab, 10 * s) + 14 * s
    controls.button(area, 8 * s, 2 * s, bw, BOTTOM_BAR * s - 4 * s, "flag:lightbox", lab, s=s, active=True,
                    tip="Back to the viewer (double-click a tile to open that clip)", kind_prop=("lightbox", None))
    d2.text(usable - 10 * s, 6 * s, "Mouse wheel: scroll   Ctrl+wheel: tile size", 10 * s, theme.TEXT2, align="RIGHT")
    _toast(W, s)
    controls.tooltip(W, H, s)


def _bottom_bar(area, W, s, st, rects):
    d2.rect(0, 0, W, BOTTOM_BAR * s, theme.PANEL)
    zoom = rects[0][4] if rects else 0.0
    d2.text(W - 10 * s, 6 * s, "%s %d%%" % ("Fit" if st.zoom <= 0 else "Zoom", round(zoom * 100)), 10 * s,
            theme.TEXT2, align="RIGHT")
    modes = (("GRADED", "Graded"), ("ORIGINAL", "Original"), ("WIPE_V", "Wipe ↔"), ("WIPE_H", "Wipe ↕"),
             ("SIDE_BY_SIDE", "Split"))
    x = 8 * s
    for key, lab in modes:
        bw = d2.text_width(lab, 10 * s) + 14 * s
        controls.button(area, x, 2 * s, bw, BOTTOM_BAR * s - 4 * s, "cmp:" + key, lab, s=s, active=st.compare_mode == key,
                        tip="Compare: %s" % lab, kind_prop=("compare_mode", key))
        x += bw + 3 * s
    x += 8 * s
    for key, lab, tip in (("bypass", "Bypass", "Show the ungraded image (Shift+D)"),
                          ("show_clipping", "Clipping", "Mark values over 1 (magenta) and under 0 (blue)"),
                          ("false_color", "False Color", "Exposure false colour (legend at the top of the viewer)"),
                          ("highlight", "Highlight", "Qualifier highlight: selection white, rest black"),
                          ("lightbox", "Lightbox", "Show every clip and shot as a graded tile")):
        bw = d2.text_width(lab, 10 * s) + 14 * s
        controls.button(area, x, 2 * s, bw, BOTTOM_BAR * s - 4 * s, "flag:" + key, lab, s=s, active=getattr(st, key),
                        tip=tip, kind_prop=(key, None))
        x += bw + 3 * s
    item = st.active_item()
    for key, lab in (("ORIGINAL", "Ref: Orig"), ("SNAP_A", "A"), ("SNAP_B", "B"), ("SNAP_C", "C"), ("SHOT", "Ref Shot")):
        if key == "SHOT":
            has = ref_shot.available(st, item) is not None
            tip = "Compare against the Shot Match reference clip with its own grade (Tool tab: Set as Reference)"
        else:
            has = key == "ORIGINAL" or bool(st.snapshot(key))
            tip = "Compare against %s" % ("the original" if key == "ORIGINAL" else "snapshot " + key[-1])
        bw = d2.text_width(lab, 10 * s) + 14 * s
        controls.button(area, x, 2 * s, bw, BOTTOM_BAR * s - 4 * s, "ref:" + key, lab, s=s,
                        active=st.compare_ref == key, enabled=has, tip=tip, kind_prop=("compare_ref", key))
        x += bw + 3 * s


def _toast(W, s):
    stt = runtime.status
    if not stt["text"] or time.time() - stt["t"] > 4.0:
        return
    col = {"ERROR": theme.ERROR, "WARNING": theme.WARNING, "SUCCESS": theme.SUCCESS}.get(stt["level"], theme.PANEL2)
    tw = min(W - 40 * s, d2.text_width(stt["text"], 11 * s) + 24 * s)
    x, y = W / 2 - tw / 2, (BOTTOM_BAR + 10) * s
    d2.round_rect(x, y, tw, 24 * s, 5 * s, theme.alpha(col, 0.95))
    d2.text(W / 2, y + 12 * s, stt["text"], 11 * s, theme.WHITE, align="CENTER", valign="CENTER", clip_w=tw - 16 * s)
    runtime.request_redraw(["VIEWER"])


# ---------------------------------------------------------------------------
# scopes source (graded, small) - computed after the viewer has its packed grade
# ---------------------------------------------------------------------------
SCOPE_SIDE = 420


# minimum time between two scope updates (s): live while grading, a few times a
# second during playback so decoding and drawing keep the frame rate
SCOPE_INTERVAL = 0.08
SCOPE_INTERVAL_PLAYING = 0.3


def _schedule_scopes(st, item, arr, pk_after, grade, frame, key):
    """Only records what to measure: all heavy work happens outside the draw
    callback (downscale on a worker, grading of the small frame on the timer)."""
    sc = runtime.scope_cache
    want = (key, pk_after.key, st.scope_mode, round(st.scope_gain, 2), st.viewer_display)
    if sc.get("key") == want or sc.get("pending") == want or runtime.jobs().busy("scopes"):
        return
    now = time.perf_counter()
    gap = SCOPE_INTERVAL_PLAYING if runtime.playback["playing"] else SCOPE_INTERVAL
    if now - sc.get("t", 0.0) < gap:
        if not runtime.playback["playing"]:
            runtime.request_redraw(["VIEWER"])  # come back for the final state
        return
    sc["t"] = now
    from ..utils.imageops import fit_size
    h, w = arr.shape[:2]
    tw, th = fit_size(w, h, SCOPE_SIDE)
    pk = grading.pack_item(st, item, grade, st.viewer_display, tw, th)
    sc["pending"] = want
    sc["request"] = (want, arr, (tw, th), pk, frame, st.scope_mode, st.scope_gain)


def process_scope_request() -> None:
    """Called by the runtime timer: downscale on a worker, grade the small frame
    (GPU, main thread, outside drawing) and compute the scopes on a worker."""
    sc = runtime.scope_cache
    req = sc.pop("request", None)
    if req is None:
        return
    if runtime.jobs().busy("scopes"):
        sc["request"] = req
        return
    want, arr, (tw, th), pk, frame, mode, gain = req
    from ..core import scopes as scp
    from ..utils.imageops import resize

    def shrink():
        from ..utils.imageops import to_float
        a = to_float(arr[..., :3])  # raw integer video frames -> float RGB
        return resize(a, tw, th) if (a.shape[1], a.shape[0]) != (tw, th) else np.ascontiguousarray(a)

    def graded_small(small):
        eng = runtime.engine()
        if eng.gpu_ok():
            try:
                return eng.gpu.render_to_numpy(small, pk, frame)
            except Exception:  # noqa: BLE001 - fall back to CPU
                pass
        return None

    def measure(small, graded):
        g = graded if graded is not None else cpu.render(small, pk, frame, threads=1)
        out = scp.compute_all(g, mode, gain)
        out["luma_hist"] = scp.histogram(g, 128)[3]
        return out

    def shrunk(small):
        # runs on the main thread (job results are delivered by the timer)
        graded = graded_small(small)
        runtime.jobs().submit("scopes", lambda: measure(small, graded), done)

    def done(res):
        sc.update(key=want, data=res, tex=None)
        if sc.get("pending") == want:
            sc["pending"] = None
        runtime.request_redraw(["SCOPES", "CURVES"])

    runtime.jobs().submit("scopes", shrink, shrunk)


# ---------------------------------------------------------------------------
# eyedroppers
# ---------------------------------------------------------------------------
def pick(st, item, u: float, v: float, target: str) -> str:
    eng = runtime.engine()
    src = eng.src_np
    if src is None:
        return "No image"
    h, w = src.shape[:2]
    px, py = int(min(w - 1, max(0, u * w))), int(min(h - 1, max(0, v * h)))
    r = max(1, int(round(min(w, h) / 300)))
    patch = src[max(0, py - r):py + r + 1, max(0, px - r):px + r + 1].reshape(-1, 3).astype(np.float32)
    g = item.grade
    if target == "WB":
        from ..core.color_management import input_transform
        tf, mat = input_transform(item.input_space)
        lin = cm.apply_matrix(cm.decode(patch, tf), mat)
        rgb = np.median(lin, axis=0)
        if float(np.max(rgb)) <= 1e-5:
            return "Picked pixel is black"
        t, n = cm.solve_white_balance(tuple(float(x) for x in rgb))
        g.temperature, g.tint = t, n
        return "White balance: Temp %+.1f  Tint %+.1f" % (t, n)
    pk = runtime.area_state.get("viewer", {}).get("pk_after")
    if pk is None:
        return "No preview"
    a, _m = cpu.render_pixels(patch, pk)
    c = np.median(a, axis=0)
    y, cb, cr = cm.to_ycc(c[None, :])
    ch = float(math.hypot(float(cb[0]), float(cr[0])))
    hue = float(cm.hue_of(cb, cr, np.array([ch], np.float32))[0]) * 360.0
    sat = min(1.0, ch * 2.0)
    lum = min(1.0, max(0.0, float(y[0])))
    if target == "QUAL":
        g.qual_hue_center, g.qual_hue_width, g.qual_hue_soft = hue, 30.0, 12.0
        g.qual_sat_center, g.qual_sat_width, g.qual_sat_soft = sat, 0.35, 0.1
        g.qual_lum_center, g.qual_lum_width, g.qual_lum_soft = lum, 0.45, 0.1
        g.qual_use_hue = g.qual_use_sat = g.qual_use_lum = True
        g.stack_qualifier_enabled = True
    else:  # QUAL_ADD: widen ranges to include the colour
        d = ((hue - g.qual_hue_center + 180.0) % 360.0) - 180.0
        if abs(d) > g.qual_hue_width / 2.0:
            lo = min(0.0, d) - g.qual_hue_width / 2.0
            hi = max(0.0, d) + g.qual_hue_width / 2.0
            lo, hi = min(lo, d - 4), max(hi, d + 4)
            g.qual_hue_center = (g.qual_hue_center + (lo + hi) / 2.0) % 360.0
            g.qual_hue_width = min(360.0, hi - lo)
        for key, val in (("sat", sat), ("lum", lum)):
            c0, w0 = getattr(g, "qual_%s_center" % key), getattr(g, "qual_%s_width" % key)
            lo, hi = min(c0 - w0 / 2, val - 0.03), max(c0 + w0 / 2, val + 0.03)
            setattr(g, "qual_%s_center" % key, max(0.0, min(1.0, (lo + hi) / 2)))
            setattr(g, "qual_%s_width" % key, min(2.0, hi - lo))
        g.stack_qualifier_enabled = True
    return "Qualifier: Hue %.0f°  Sat %.2f  Lum %.2f" % (hue, sat, lum)
