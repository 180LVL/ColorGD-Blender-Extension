"""Blender render integration: grade every frame Blender writes during F12 / animation renders.

Blender's compositor has no LUT / custom-shader node, so a ColorGD grade cannot be
reproduced exactly inside it.  Instead, when 'Grade Render Output' is enabled, each
file Blender saves (``render_write`` handler) is read back, graded with the exact
ColorGD pipeline (same code as the viewer and exports) and written next to it with
a suffix.  Blender's own output file is never modified.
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


def grade_rendered_file(scene, path: str) -> str:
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
    graded = grade_frame(rgb, pk, scene.frame_current, gpu_engine)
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


@persistent
def _on_render_write(scene, *_args):
    st = getattr(scene, "colorgd", None)
    if st is None or not st.render_grade_enabled:
        return
    path = written_path(scene)
    if path is None:
        log.warning("render output not found for frame %d", scene.frame_current)
        return
    try:
        out = grade_rendered_file(scene, path)
        log.info("graded render output -> %s", out)
    except Exception as exc:  # noqa: BLE001 - never break the render
        log.error("grading render output failed: %s", exc)


def register():
    if _on_render_write not in bpy.app.handlers.render_write:
        bpy.app.handlers.render_write.append(_on_render_write)


def unregister():
    if _on_render_write in bpy.app.handlers.render_write:
        bpy.app.handlers.render_write.remove(_on_render_write)
