"""Runtime (non-saved) state and services: engines, media, jobs, timers, redraw.

Everything created here is released in :func:`shutdown`, which runs when the
add-on is disabled or Blender quits, so no GPU textures, background jobs, child
processes or timers are leaked.
"""
from __future__ import annotations

import math
import os
import time
from typing import Dict, List, Optional

import bpy

from .utils.logging import get_logger

log = get_logger(__name__)

WORKSPACE_NAME = "ColorGD Studio"
ROLE_TAG = -73131.0
ROLES = {1: "VIEWER", 2: "MEDIA", 3: "TIMELINE", 4: "WHEELS", 5: "CURVES", 6: "SCOPES"}
ROLE_IDS = {v: k for k, v in ROLES.items()}

_engine = None
_media = None
_jobs = None
_presets = None
_previews = None

hitmaps: Dict[int, list] = {}
area_state: Dict[int, dict] = {}
hover = {"area": 0, "id": None, "t": 0.0, "tip": "", "pos": (0, 0)}
drag: Optional[dict] = None
eyedropper: Optional[str] = None
clipboard: Dict[str, object] = {}
export_job = None
event_loops = set()
addon_enabled = False
previous_workspace: Dict[str, str] = {}
# While playing, the playhead lives here ("frame") and is written to the clip's
# current_frame only when playback stops: changing a scene property every frame
# makes Blender redraw every area of the studio.
playback = {"playing": False, "t0": 0.0, "f0": 0, "last_draw": 0.0, "frame": 0, "uid": "", "waiting": False,
            "side": 0}
scope_cache: Dict[str, object] = {"key": None, "data": None, "tex": None, "hist": None, "luma_hist": None}
thumb_tex: Dict[str, object] = {}
thumb_np: Dict[str, object] = {}
status = {"text": "", "t": 0.0, "level": "INFO"}
_last_autosave = 0.0
_timer_registered = False
# grade animation: a grade edit while keyframes exist is written as a keyframe at the
# playhead (auto key); syncing the inspector to the playhead must not count as an edit
grade_dirty = False
grade_syncing = False


def frame_bounds(item):
    """(first, last) playable frame: a shot plays only its own range."""
    last = max(0, item.frame_count - 1)
    if getattr(item, "is_shot", False):
        a = max(0, min(item.range_in, last))
        return a, max(a, min(item.range_out, last))
    return 0, last


# ---------------------------------------------------------------------------
# services
# ---------------------------------------------------------------------------
def addon_prefs():
    try:
        return bpy.context.preferences.addons[__package__].preferences
    except (KeyError, AttributeError):
        return None


def config_dir() -> str:
    path = ""
    try:
        path = bpy.utils.extension_path_user(__package__, path="", create=True)
    except Exception:
        path = ""
    if not path:
        path = bpy.utils.user_resource("CONFIG", path="colorgd", create=True)
    os.makedirs(path, exist_ok=True)
    return path


def cache_dir() -> str:
    p = os.path.join(config_dir(), "cache")
    os.makedirs(p, exist_ok=True)
    return p


def engine():
    global _engine
    if _engine is None:
        from .gpu.preview_engine import PreviewEngine
        _engine = PreviewEngine()
        prefs = addon_prefs()
        if prefs is not None:
            _engine.use_gpu = prefs.use_gpu
    return _engine


def media():
    global _media
    if _media is None:
        from .media.media_manager import MediaManager
        _media = MediaManager()
    return _media


def jobs():
    global _jobs
    if _jobs is None:
        from .utils.jobs import JobRunner
        _jobs = JobRunner(2)
    return _jobs


def presets():
    global _presets
    if _presets is None:
        from .presets.preset_manager import PresetManager
        prefs = addon_prefs()
        folder = prefs.preset_folder if prefs and prefs.preset_folder else os.path.join(config_dir(), "presets")
        _presets = PresetManager(bpy.path.abspath(folder))
    return _presets


def reload_presets():
    global _presets
    _presets = None
    thumb_np.clear()
    for k in [k for k in thumb_tex if k.startswith("preset:")]:
        thumb_tex.pop(k, None)
    return presets()


def previews():
    global _previews
    if _previews is None:
        import bpy.utils.previews
        _previews = bpy.utils.previews.new()
    return _previews


def notify(text: str, level: str = "INFO") -> None:
    status.update(text=text, t=time.time(), level=level)
    try:
        bpy.context.window_manager.colorgd.status = text
    except Exception:
        pass
    if level == "ERROR":
        log.error(text)
    request_redraw()


# ---------------------------------------------------------------------------
# areas / roles
# ---------------------------------------------------------------------------
def area_role(area) -> str:
    if area is None or area.type != "IMAGE_EDITOR":
        return ""
    sp = area.spaces.active
    try:
        loc = sp.cursor_location
    except AttributeError:
        return ""
    if abs(loc[0] - ROLE_TAG) < 0.5:
        return ROLES.get(int(round(loc[1])), "")
    return ""


def set_area_role(area, role: str) -> None:
    area.spaces.active.cursor_location = (ROLE_TAG, float(ROLE_IDS[role]))


def is_studio_window(window) -> bool:
    try:
        return window.workspace.name.startswith(WORKSPACE_NAME)
    except AttributeError:
        return False


def studio_areas(screen):
    return [(a, area_role(a)) for a in screen.areas if area_role(a)]


def request_redraw(roles: Optional[List[str]] = None) -> None:
    wm = bpy.context.window_manager
    if wm is None:
        return
    for win in wm.windows:
        if not is_studio_window(win):
            continue
        for area in win.screen.areas:
            r = area_role(area)
            if r and (roles is None or r in roles):
                area.tag_redraw()


def redraw_area(area_ptr) -> None:
    """Redraw one area (by pointer) of the studio windows."""
    if not area_ptr:
        return
    wm = bpy.context.window_manager
    for win in (wm.windows if wm else ()):
        if not is_studio_window(win):
            continue
        for area in win.screen.areas:
            if area.as_pointer() == area_ptr:
                area.tag_redraw()
                return


def scene_state(context=None):
    ctx = context or bpy.context
    scene = getattr(ctx, "scene", None) or bpy.context.scene
    return scene.colorgd if scene else None


def active_item(context=None):
    st = scene_state(context)
    return st.active_item() if st else None


def get_source(item):
    if item is None or not item.filepath:
        return None
    return media().get(item.uid, bpy.path.abspath(item.filepath), item.kind)


def on_media_changed():
    stop_playback()
    st = scene_state()
    if st:
        st.zoom = 0.0
        st.pan_x = st.pan_y = 0.0
    scope_cache["key"] = None
    thumb_np.clear()
    for k in [k for k in thumb_tex if k.startswith(("preset:", "var:", "snap:"))]:
        thumb_tex.pop(k, None)
    request_redraw()


# ---------------------------------------------------------------------------
# playback
# ---------------------------------------------------------------------------
def start_playback():
    item = active_item()
    if item is None or item.kind != "VIDEO":
        return
    src = get_source(item)
    if src is None:
        return
    first, last = frame_bounds(item)
    if item.current_frame >= last or item.current_frame < first:
        item.current_frame = first
    from .media.proxy_manager import max_side
    prefs = addon_prefs()
    side = max_side(prefs.preview_quality if prefs else "BALANCED")
    w, h = src.size_for(side)
    # the clock starts once the next frame is decoded (or after a short wait), so
    # the first frames are not skipped while the decoder starts up
    playback.update(playing=True, t0=time.perf_counter(), f0=item.current_frame, frame=item.current_frame,
                    uid=item.uid, waiting=True, side=side)
    src.provider.play(item.current_frame, w, h)


def shown_frame(item) -> int:
    """Frame to display for ``item`` (the live playhead while it plays)."""
    if playback["playing"] and item is not None and playback["uid"] == item.uid:
        return int(playback["frame"])
    return int(item.current_frame) if item is not None else 0


def stop_playback():
    if not playback["playing"]:
        return
    playback["playing"] = False
    st = scene_state()
    if st is not None:
        for it in st.media:
            if it.uid == playback["uid"]:
                a, b = frame_bounds(it)
                f = max(a, min(int(playback["frame"]), b))
                if it.current_frame != f:
                    it.current_frame = f
                break
    for uid in list(getattr(media(), "_sources", {})):
        src = media().peek(uid)
        if src is not None and getattr(src, "provider", None) is not None:
            src.provider.stop()
    request_redraw()


def _advance_playback():
    item = active_item()
    if item is None or item.kind != "VIDEO":
        stop_playback()
        return
    st = scene_state()
    if playback.get("waiting"):
        src = get_source(item)
        nxt = min(playback["f0"] + 1, frame_bounds(item)[1])
        now = time.perf_counter()
        if src is not None and not src.frame_ready(nxt, playback["side"]) and now - playback["t0"] < 0.6:
            return
        playback.update(waiting=False, t0=now)
    speed = float(st.playback_speed)
    elapsed = time.perf_counter() - playback["t0"]
    target = playback["f0"] + int(elapsed * item.fps * speed)
    first, end = frame_bounds(item)
    if item.uid != playback["uid"]:
        stop_playback()
        return
    if target > end:
        if st.loop:
            playback.update(t0=time.perf_counter(), f0=first, waiting=True)
            target = first
        else:
            playback["frame"] = end
            stop_playback()
            return
    src = get_source(item)
    if src is not None and src.provider is not None:
        src.provider.set_playhead(target)
    if target != playback["frame"]:
        playback["frame"] = target
        request_redraw(["VIEWER", "TIMELINE"])


# ---------------------------------------------------------------------------
# main timer
# ---------------------------------------------------------------------------
def _main_timer():
    global _last_autosave
    try:
        if _jobs is not None and _jobs.poll_results() and not playback["playing"]:
            request_redraw()  # (during playback job callbacks redraw their own areas)
        if _media is not None and _media.any_dirty():
            # during playback new frames only change the viewer and the cache bar
            request_redraw(["VIEWER", "TIMELINE"] if playback["playing"] else
                           ["VIEWER", "TIMELINE", "MEDIA", "SCOPES"])
        if playback["playing"]:
            _advance_playback()
        elif grade_dirty:
            _auto_key()
        if scope_cache.get("request") is not None:
            from .ui import viewer
            viewer.process_scope_request()
        wm = bpy.context.window_manager
        active = False
        for win in wm.windows:
            if is_studio_window(win):
                active = True
                if win.as_pointer() not in event_loops:
                    try:
                        with bpy.context.temp_override(window=win, screen=win.screen):
                            bpy.ops.colorgd.studio_events("INVOKE_DEFAULT")
                    except Exception as exc:
                        log.debug("event loop start failed: %s", exc)
        now = time.time()
        prefs = addon_prefs()
        if active and now - _last_autosave > 90 and (prefs is None or prefs.autosave):
            _last_autosave = now
            from .operators import ops_project
            ops_project.autosave_recovery()
        if hover.get("id") and hover.get("t") and now - hover["t"] > 0.6 and not hover.get("shown"):
            hover["shown"] = True
            redraw_area(hover.get("area"))
    except Exception:
        log.exception("main timer")
    if playback["playing"]:
        return _next_frame_delay()
    return 0.08


def _auto_key():
    """Write grade edits of animated clips as keyframes at their playhead."""
    global grade_dirty
    grade_dirty = False
    st = scene_state()
    if st is None:
        return
    from . import grading
    for it in st.media:
        if len(it.keyframes) and grading.write_key_if_edited(it):
            request_redraw(["TIMELINE", "VIEWER"])


def _next_frame_delay() -> float:
    """Seconds until the next frame boundary of the playing clip, so frames are
    shown on time (an evenly spaced cadence instead of a fixed 30 Hz poll)."""
    try:
        item = active_item()
        rate = float(item.fps) * float(scene_state().playback_speed)
    except Exception:
        return 1.0 / 60.0
    if rate <= 0:
        return 1.0 / 60.0
    if playback.get("waiting"):
        return 0.005
    pos = (time.perf_counter() - playback["t0"]) * rate
    wait = (math.floor(pos) + 1.0 - pos) / rate
    return min(0.05, max(0.002, wait + 0.0005))


def start_timers():
    global _timer_registered
    if not bpy.app.timers.is_registered(_main_timer):
        bpy.app.timers.register(_main_timer, first_interval=0.2, persistent=True)
    _timer_registered = True


def stop_timers():
    global _timer_registered
    if bpy.app.timers.is_registered(_main_timer):
        bpy.app.timers.unregister(_main_timer)
    _timer_registered = False


def free_gpu():
    global _engine
    if _engine is not None:
        try:
            _engine.free()
        except Exception:
            pass
    _engine = None
    thumb_tex.clear()
    scope_cache.update(key=None, tex=None)


def shutdown():
    """Release everything (add-on disable / Blender quit)."""
    global _media, _jobs, _presets, _previews, export_job, drag, addon_enabled
    stop_timers()
    if export_job is not None:
        try:
            export_job.cancel()
        except Exception:
            pass
        export_job = None
    free_gpu()
    if _media is not None:
        _media.close_all()
        _media = None
    if _jobs is not None:
        _jobs.shutdown()
        _jobs = None
    if _previews is not None:
        import bpy.utils.previews
        bpy.utils.previews.remove(_previews)
        _previews = None
    _presets = None
    hitmaps.clear()
    area_state.clear()
    thumb_np.clear()
    from .media.frame_cache import GLOBAL_CACHE
    GLOBAL_CACHE.clear()
    event_loops.clear()
    addon_enabled = False
    drag = None
