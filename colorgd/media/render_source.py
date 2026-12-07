"""Blender render / Blender image as a ColorGD media source.

``Render Result`` pixels are not accessible from Python, so the render is first
written to a file in ColorGD's cache folder (EXR for scene-linear data, 16-bit
PNG for display-referred data with the scene view transform) and then read like
any other image.  The original render and the scene settings are untouched.
"""
from __future__ import annotations

import os
import time

from .image_source import ImageSource


class BlenderRenderSource(ImageSource):
    kind = "RENDER"


def save_render_result(cache_dir: str, mode: str, scene) -> str:
    """Save the current Render Result. ``mode``: 'LINEAR' (EXR) or 'DISPLAY' (PNG16). Main thread."""
    import bpy
    rr = bpy.data.images.get("Render Result")
    if rr is None or not rr.has_data:
        raise RuntimeError("There is no render result. Render an image first (F12) or use 'Render to ColorGD'.")
    os.makedirs(cache_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    tmp_scene = bpy.data.scenes.new(".ColorGD_render_save")
    try:
        ims = tmp_scene.render.image_settings
        if mode == "LINEAR":
            path = os.path.join(cache_dir, "render_%s.exr" % stamp)
            ims.file_format = "OPEN_EXR"
            ims.color_depth = "32"
            ims.color_mode = "RGB"
            rr.save_render(path, scene=tmp_scene)
        else:
            path = os.path.join(cache_dir, "render_%s.png" % stamp)
            ims.file_format = "PNG"
            ims.color_depth = "16"
            ims.color_mode = "RGB"
            # copy the scene's look so the import matches what the user sees
            for attr in ("view_transform", "look", "exposure", "gamma"):
                try:
                    setattr(tmp_scene.view_settings, attr, getattr(scene.view_settings, attr))
                except (TypeError, AttributeError):
                    pass
            try:
                tmp_scene.display_settings.display_device = scene.display_settings.display_device
            except TypeError:
                pass
            rr.save_render(path, scene=tmp_scene)
    finally:
        bpy.data.scenes.remove(tmp_scene)
    return path


def save_blender_image(cache_dir: str, image) -> str:
    """Make a readable file for a Blender image datablock (packed/generated images are saved as EXR/PNG)."""
    import bpy
    if image.source == "FILE" and not image.packed_file:
        path = bpy.path.abspath(image.filepath)
        if os.path.isfile(path):
            return path
    os.makedirs(cache_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    is_float = image.is_float
    path = os.path.join(cache_dir, "%s_%s.%s" % (bpy.path.clean_name(image.name), stamp, "exr" if is_float else "png"))
    tmp_scene = bpy.data.scenes.new(".ColorGD_img_save")
    try:
        ims = tmp_scene.render.image_settings
        ims.file_format = "OPEN_EXR" if is_float else "PNG"
        ims.color_mode = "RGB"
        ims.color_depth = "32" if is_float else "16"
        tmp_scene.view_settings.view_transform = "Standard"
        image.save_render(path, scene=tmp_scene)
    finally:
        bpy.data.scenes.remove(tmp_scene)
    return path
