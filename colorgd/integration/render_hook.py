"""Blender render integration: grade every frame Blender writes during F12 / animation renders.

Blender's compositor has no LUT / custom-shader node, so a ColorGD grade cannot be
reproduced exactly inside it.  Instead, when 'Grade Render Output' is enabled, each
file Blender saves (``render_write`` handler) is read back, graded with the exact
ColorGD pipeline (same code as the viewer and exports) and written next to it with
a suffix.  Blender's own output file is never modified.

While a render runs, the handlers only note which files were written.  Reading and
writing the images needs temporary datablocks, and adding or removing datablocks
during an animation render breaks the render's depsgraph (Blender 5.2 crashes on the
next frame); in the UI the render handlers also run on the render thread.  So the
frames are graded after the render: right away in background mode (``blender -b``),
else by a timer on the main thread.
"""
from __future__ import annotations

import os

import bpy
from bpy.app.handlers import persistent

from .. import grading, runtime
from ..media.export_manager import grade_frame
from ..media.image_io import read_image, write_image
from ..utils.logging import get_logger

log = get_logger(__name__)


def _grade_item(st):
    uid = st.render_grade_uid
    for it in st.media:
        if it.uid == uid:
            return it
    return st.active_item()


def grade_rendered_file(scene, path: str, frame=None) -> str:
    st = scene.colorgd
    item = _grade_item(st)
    if item is None:
        raise RuntimeError("No ColorGD clip to take the grade from")
    rgba, info = read_image(path)
    rgb = rgba[..., :3]
    is_float = info["is_float"]
    in_space = "LINEAR" if is_float else "SRGB"
    out_space = "LINEAR" if is_float else "SRGB"
    h, w = rgb.shape[:2]
    pk = grading.pack(grading.item_grade(item), in_space, st.working_space, out_space, w, h)
    eng = runtime.engine()
    gpu_engine = eng.gpu if (eng.use_gpu and not bpy.app.background) else None
    base, ext = os.path.splitext(path)
    fmt = "OPEN_EXR" if is_float else "PNG"
    out = base + (st.render_grade_suffix or "_colorgd") + (".exr" if is_float else ".png")
    graded = grade_frame(rgb, pk, scene.frame_current if frame is None else int(frame), gpu_engine)
    return write_image(out, graded, fmt, 32 if is_float else 16, sources=(path,))


def written_path(scene):
    """The file Blender just wrote.  Animation frames use ``frame_path``; single
    still renders (F12 + write_still) are saved without a frame number unless the
    output path contains '#', so check both and prefer the newest."""
    cands = [scene.render.frame_path(frame=scene.frame_current)]
    base = bpy.path.abspath(scene.render.filepath)
    if "#" not in os.path.basename(base):
        ext = os.path.splitext(cands[0])[1]
        if scene.render.use_file_extension and not base.lower().endswith(ext.lower()):
            cands.append(base + ext)
        else:
            cands.append(base)
    found = [c for c in cands if os.path.isfile(c)]
    if not found:
        return None
    return max(found, key=os.path.getmtime)


_pending = []   # (scene name, written file, frame) waiting to be graded


@persistent
def _on_render_write(scene, *_args):
    """Only note the file: no datablocks may be added while the render runs."""
    st = getattr(scene, "colorgd", None)
    if st is None or not st.render_grade_enabled:
        return
    path = written_path(scene)
    if path is None:
        log.warning("render output not found for frame %d", scene.frame_current)
        return
    _pending.append((scene.name, path, int(scene.frame_current)))


def flush_pending() -> int:
    """Grade the files noted during the render (main thread). Returns how many were written."""
    done = 0
    while _pending:
        name, path, frame = _pending.pop(0)
        scene = bpy.data.scenes.get(name)
        if scene is None or not os.path.isfile(path):
            continue
        try:
            out = grade_rendered_file(scene, path, frame)
            log.info("graded render output -> %s", out)
            done += 1
        except Exception as exc:  # noqa: BLE001 - never break the render
            log.error("grading render output failed: %s", exc)
    return done


def _flush_timer():
    flush_pending()
    return None


@persistent
def _on_render_end(scene, *_args):
    if not _pending:
        return
    if bpy.app.background:
        flush_pending()   # synchronous: the files exist when bpy.ops.render.render() returns
    elif not bpy.app.timers.is_registered(_flush_timer):
        bpy.app.timers.register(_flush_timer, first_interval=0.05)


_HANDLERS = (("render_write", _on_render_write), ("render_complete", _on_render_end),
             ("render_cancel", _on_render_end))


def register():
    for attr, fn in _HANDLERS:
        lst = getattr(bpy.app.handlers, attr)
        if fn not in lst:
            lst.append(fn)


def unregister():
    for attr, fn in _HANDLERS:
        lst = getattr(bpy.app.handlers, attr)
        if fn in lst:
            lst.remove(fn)
    if bpy.app.timers.is_registered(_flush_timer):
        bpy.app.timers.unregister(_flush_timer)
    _pending.clear()
