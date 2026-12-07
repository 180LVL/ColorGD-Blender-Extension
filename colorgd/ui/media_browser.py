"""Left column: media pool, preset library and gallery (snapshots + auto-grade variations)."""
from __future__ import annotations

import json
import os

import numpy as np

from .. import grading, runtime
from ..core import color_pipeline as cpu
from ..core.param_layout import neutral_grade
from ..gpu.texture_manager import np_to_texture
from ..presets.categories import CATEGORY_LABELS
from ..utils.file_utils import human_size
from ..utils.imageops import fit_size, resize
from . import controls, draw2d as d2, theme, widgets

THUMB_SIDE = 200


# ---------------------------------------------------------------------------
# thumbnails (rendered with the real pipeline on a worker thread)
# ---------------------------------------------------------------------------
def _tex(key):
    t = runtime.thumb_tex.get(key)
    if t is None:
        arr = runtime.thumb_np.get(key)
        if isinstance(arr, np.ndarray):
            t = np_to_texture(arr)
            runtime.thumb_tex[key] = t
    return t


def _base(st, item):
    """Small version of the viewer source for preset / variation thumbnails."""
    eng = runtime.engine()
    if eng.src_np is None or item is None:
        return None, None
    base = runtime.thumb_np.get("base")
    if isinstance(base, tuple) and base[0] == eng.src_key:
        return base
    h, w = eng.src_np.shape[:2]
    tw, th = fit_size(w, h, THUMB_SIDE)
    small = resize(eng.src_np, tw, th)
    runtime.thumb_np["base"] = (eng.src_key, small)
    for k in [k for k in runtime.thumb_np if k.startswith(("preset:", "var:", "snap:"))]:
        runtime.thumb_np.pop(k, None)
    for k in [k for k in runtime.thumb_tex if k.startswith(("preset:", "var:", "snap:"))]:
        runtime.thumb_tex.pop(k, None)
    return runtime.thumb_np["base"]


def _request(st, item, wanted):
    """wanted: list of (key, grade dict). Renders missing thumbnails in one background job."""
    if item is None or runtime.jobs().busy("thumbs"):
        return
    base_key, small = _base(st, item)
    if small is None:
        return
    todo = [(k, g) for k, g in wanted if k not in runtime.thumb_np][:8]
    if not todo:
        return
    h, w = small.shape[:2]
    packs = [(k, grading.pack(g, item.input_space, st.working_space, "SRGB", w, h)) for k, g in todo]

    def work():
        return [(k, np.clip(cpu.render(small, pk, 0, threads=1), 0, 1)) for k, pk in packs]

    def done(res):
        cur = runtime.thumb_np.get("base")
        if not (isinstance(cur, tuple) and cur[0] == base_key):
            return
        for k, arr in res:
            runtime.thumb_np[k] = arr
            runtime.thumb_tex.pop(k, None)
        runtime.request_redraw(["MEDIA"])

    runtime.jobs().submit("thumbs", work, done)


def _media_thumb(item):
    key = "media:" + item.uid
    if key in runtime.thumb_np or runtime.jobs().busy("mthumb"):
        return _tex(key)
    src = runtime.media().peek(item.uid) or runtime.get_source(item)
    if src is None:
        return None
    if item.is_shot and item.kind == "VIDEO":
        # every shot of a file shows its own first frame
        tw, th = src.size_for(THUMB_SIDE)
        info, first, ispace = src.info, runtime.frame_bounds(item)[0], item.input_space

        def grab():
            from ..media import ffmpeg_tools as ff
            from ..utils.imageops import to_float
            a = ff.grab_frame(info, first, tw, th, high_precision=False)
            if a is None:
                return None
            a = np.asarray(a)[..., :3]
            a = to_float(a) if a.dtype.kind != "f" else a
            pk_ = grading.pack(neutral_grade(), ispace, "DISPLAY", "SRGB", a.shape[1], a.shape[0])
            return np.clip(cpu.render(a, pk_, 0, threads=1), 0, 1)

        def done_shot(res, key=key):
            runtime.thumb_np[key] = res if res is not None else "missing"
            runtime.thumb_tex.pop(key, None)
            runtime.request_redraw(["MEDIA", "TIMELINE"])

        runtime.jobs().submit("mthumb", grab, done_shot)
        return None
    arr = src.thumbnail(THUMB_SIDE)
    if arr is None:
        return None
    h, w = arr.shape[:2]
    tw, th = fit_size(w, h, THUMB_SIDE)
    small = resize(arr, tw, th) if (tw, th) != (w, h) else arr
    pk = grading.pack(neutral_grade(), item.input_space, "DISPLAY", "SRGB", tw, th)

    def work():
        return np.clip(cpu.render(small, pk, 0, threads=1), 0, 1)

    def done(res, key=key):
        runtime.thumb_np[key] = res
        runtime.thumb_tex.pop(key, None)
        runtime.request_redraw(["MEDIA", "TIMELINE"])

    runtime.jobs().submit("mthumb", work, done)
    return None


def _fit_draw(tex, arr_key, x, y, w, h):
    arr = runtime.thumb_np.get(arr_key)
    if tex is None or not isinstance(arr, np.ndarray):
        d2.rect(x, y, w, h, theme.FIELD)
        return
    ah, aw = arr.shape[:2]
    sc = min(w / aw, h / ah)
    dw, dh = aw * sc, ah * sc
    d2.rect(x, y, w, h, (0.05, 0.05, 0.06, 1))
    d2.texture(tex, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh)


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------
def draw(area, region, context, st, item, s):
    W, H = region.width, region.height
    d2.rect(0, 0, W, H, theme.PANEL)
    widgets.begin(area)
    stt = widgets.state(area)
    scroll = stt.get("scroll", 0.0)
    tab = st.media_tab
    if tab == "MEDIA":
        content_h = _draw_media(area, W, H, s, st, scroll)
    elif tab == "PRESETS":
        content_h = _draw_presets(area, W, H, s, st, item, scroll)
    else:
        content_h = _draw_gallery(area, W, H, s, st, item, scroll)
    stt["max_scroll"] = max(0.0, content_h - H + 10 * s)
    if stt.get("scroll", 0.0) > stt["max_scroll"]:
        stt["scroll"] = stt["max_scroll"]
    if content_h > H:
        frac = H / content_h
        bar_h = max(20 * s, H * frac)
        pos = (H - bar_h) * (1 - scroll / max(1.0, stt["max_scroll"]))
        d2.round_rect(W - 5 * s, pos, 3 * s, bar_h, 1.5 * s, (1, 1, 1, 0.18))
    controls.tooltip(W, H, s)


def _grid(W, s, min_w=120):
    pad = 8 * s
    cols = max(1, int((W - pad) // ((min_w + 8) * s)))
    cw = (W - pad * (cols + 1)) / cols
    return pad, cols, cw


def _draw_media(area, W, H, s, st, scroll):
    if not len(st.media):
        d2.text(W / 2, H - 50 * s, "Media pool is empty", 11 * s, theme.TEXT, align="CENTER")
        d2.text(W / 2, H - 68 * s, "Drop files here or", 10 * s, theme.TEXT2, align="CENTER")
        controls.button(area, W / 2 - 70 * s, H - 104 * s, 140 * s, 24 * s, "imp", "Import Media…",
                        "colorgd.media_open", s, active=True)
        controls.button(area, W / 2 - 70 * s, H - 134 * s, 140 * s, 24 * s, "imprr", "Render Result",
                        "colorgd.import_render", s, tip="Import the last render (F12)")
        return 140 * s
    pad, cols, cw = _grid(W, s, 130)
    ch = cw * 9 / 16 + 34 * s
    y_top = H - pad + scroll
    for i, it in enumerate(st.media):
        r, c = divmod(i, cols)
        x = pad + c * (cw + pad)
        y = y_top - (r + 1) * (ch + pad)
        if y + ch < 0 or y > H:
            continue
        active = i == st.media_index
        hov = widgets.is_hover(area, "mi:%d" % i)
        d2.round_rect(x - 2 * s, y - 2 * s, cw + 4 * s, ch + 4 * s, 5 * s,
                      theme.accent() if active else (theme.HOVER if hov else theme.PANEL2))
        d2.round_rect(x, y, cw, ch, 4 * s, theme.PANEL2)
        th_h = cw * 9 / 16
        tex = None if it.missing else _media_thumb(it)
        _fit_draw(tex, "media:" + it.uid, x, y + ch - th_h, cw, th_h)
        badge = {"VIDEO": "VIDEO", "IMAGE": "IMAGE", "RENDER": "RENDER"}[it.kind]
        bw = d2.text_width(badge, 8 * s) + 8 * s
        d2.round_rect(x + 4 * s, y + ch - 16 * s, bw, 12 * s, 2 * s, (0, 0, 0, 0.6))
        d2.text(x + 8 * s, y + ch - 13 * s, badge, 8 * s, theme.TEXT)
        if it.missing:
            d2.rect(x, y + ch - th_h, cw, th_h, theme.alpha(theme.ERROR, 0.35))
            d2.text(x + cw / 2, y + ch - th_h / 2, "OFFLINE", 11 * s, theme.WHITE, align="CENTER")
        name = it.shot_name if (it.is_shot and it.shot_name) else os.path.basename(it.filepath)
        d2.text(x + 5 * s, y + 18 * s, name, 10 * s, theme.TEXT, clip_w=cw - 10 * s)
        info = "%dx%d" % (it.width, it.height)
        if it.kind == "VIDEO":
            info += "  %.1fs  %s fps" % (it.duration, it.fps_text or "%.2f" % it.fps)
        else:
            info += "  %s" % human_size(int(it.file_size))
        d2.text(x + 5 * s, y + 5 * s, info, 8.5 * s, theme.TEXT2, clip_w=cw - 10 * s)
        widgets.add(area, x, y, cw, ch, "mi:%d" % i, "media_item", index=i,
                    tip="%s\n%s\nInput: %s%s\nRight-click for options" % (name, it.filepath, it.input_space,
                                                                         " (assumed)" if it.input_assumed else ""))
    rows = (len(st.media) + cols - 1) // cols
    return rows * (ch + pad) + pad


def _visible_presets(st):
    return runtime.presets().search(st.preset_search, st.preset_category, st.preset_favorites)


def _draw_presets(area, W, H, s, st, item, scroll):
    presets = _visible_presets(st)
    pad, cols, cw = _grid(W, s, 110)
    ch = cw * 9 / 16 + 30 * s
    y_top = H - pad + scroll
    wanted = []
    if not presets:
        d2.text(W / 2, H - 40 * s, "No presets match", 11 * s, theme.TEXT2, align="CENTER")
    for i, p in enumerate(presets):
        r, c = divmod(i, cols)
        x = pad + c * (cw + pad)
        y = y_top - (r + 1) * (ch + pad)
        if y + ch < 0 or y > H:
            continue
        key = "preset:" + p.id
        wanted.append((key, p.grade()))
        active = st.active_preset == p.id
        hov = widgets.is_hover(area, "pr:" + p.id)
        d2.round_rect(x - 2 * s, y - 2 * s, cw + 4 * s, ch + 4 * s, 5 * s,
                      theme.accent() if active else (theme.HOVER if hov else theme.PANEL2))
        d2.round_rect(x, y, cw, ch, 4 * s, theme.PANEL2)
        th_h = cw * 9 / 16
        _fit_draw(_tex(key), key, x, y + ch - th_h, cw, th_h)
        d2.text(x + 5 * s, y + 16 * s, p.name, 10 * s, theme.TEXT, clip_w=cw - 26 * s)
        d2.text(x + 5 * s, y + 4 * s, CATEGORY_LABELS.get(p.category, p.category) + ("" if p.builtin else " • custom"),
                8.5 * s, theme.TEXT2, clip_w=cw - 10 * s)
        star_col = theme.WARNING if p.favorite else (1, 1, 1, 0.35)
        d2.text(x + cw - 16 * s, y + 14 * s, "★" if p.favorite else "☆", 12 * s, star_col)
        widgets.add(area, x, y, cw, ch, "pr:" + p.id, "preset", preset=p.id,
                    tip="%s\n%s\nClick: apply   Right-click: options" % (p.name, p.description))
        widgets.add(area, x + cw - 20 * s, y + 8 * s, 18 * s, 18 * s, "star:" + p.id, "button",
                    op="colorgd.preset_favorite", props={"preset_id": p.id}, invoke=False,
                    tip="Toggle favourite")
    _request(st, item, wanted)
    rows = (len(presets) + cols - 1) // cols
    return rows * (ch + pad) + pad


def _draw_gallery(area, W, H, s, st, item, scroll):
    pad = 8 * s
    y = H - pad + scroll
    wanted = []
    y -= 14 * s
    controls.section_title(pad, y, "Stills (A / B / C)", s)
    cw = (W - 4 * pad) / 3
    ch = cw * 9 / 16
    y -= ch + 8 * s
    for i, slot in enumerate("ABC"):
        x = pad + i * (cw + pad)
        data = st.snapshot(slot)
        key = "snap:" + slot
        if data:
            try:
                wanted.append((key, json.loads(data)))
            except ValueError:
                pass
            _fit_draw(_tex(key), key, x, y, cw, ch)
        else:
            d2.round_rect(x, y, cw, ch, 4 * s, theme.FIELD)
            d2.text(x + cw / 2, y + ch / 2, "empty", 9 * s, theme.TEXT2, align="CENTER", valign="CENTER")
        d2.text(x + 4 * s, y + ch - 13 * s, slot, 10 * s, theme.WHITE)
        bw = (cw - 4 * s) / 3
        by = y - 20 * s
        controls.button(area, x, by, bw, 17 * s, "ss:" + slot, "Grab", "colorgd.snapshot_store", s,
                        props={"slot": slot}, invoke=False, tip="Store the current grade as %s" % slot)
        controls.button(area, x + bw + 2 * s, by, bw, 17 * s, "sr:" + slot, "Apply", "colorgd.snapshot_recall", s,
                        props={"slot": slot}, invoke=False, enabled=bool(data), tip="Apply grade %s" % slot)
        controls.button(area, x + 2 * (bw + 2 * s), by, bw, 17 * s, "sc:" + slot, "Clear", "colorgd.snapshot_clear",
                        s, props={"slot": slot}, invoke=False, enabled=bool(data))
    y -= 20 * s + 26 * s
    controls.section_title(pad, y, "Auto Grade Variations", s)
    y -= 30 * s
    busy = runtime.jobs().busy("variations")
    controls.button(area, pad, y, W - 2 * pad, 22 * s, "genvar", "Generating…" if busy else "Generate Variations",
                    "colorgd.auto_variations", s, active=not busy, enabled=not busy and item is not None, invoke=False,
                    tip="Analyse the current frame and build several grades from the measurements")
    import bpy
    variations = bpy.context.window_manager.colorgd.variations
    vc = 2
    vw = (W - 3 * pad) / vc
    vh = vw * 9 / 16 + 18 * s
    for i, v in enumerate(variations):
        r, c = divmod(i, vc)
        x = pad + c * (vw + pad)
        yy = y - 8 * s - (r + 1) * (vh + pad)
        key = v.icon_key
        try:
            wanted.append((key, json.loads(v.grade_json)))
        except ValueError:
            continue
        hov = widgets.is_hover(area, "var:%d" % i)
        d2.round_rect(x - 2 * s, yy - 2 * s, vw + 4 * s, vh + 4 * s, 5 * s, theme.HOVER if hov else theme.PANEL2)
        _fit_draw(_tex(key), key, x, yy + 18 * s, vw, vh - 18 * s)
        d2.text(x + 4 * s, yy + 4 * s, v.label, 10 * s, theme.TEXT, clip_w=vw - 8 * s)
        widgets.add(area, x, yy, vw, vh, "var:%d" % i, "button", op="colorgd.variation_apply", props={"index": i},
                    invoke=False, tip="%s\nClick to apply" % v.label)
    _request(st, item, wanted)
    rows = (len(variations) + vc - 1) // vc
    return (H + scroll - y) + rows * (vh + pad) + 20 * s
