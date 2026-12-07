"""Drag & drop of images and videos onto the studio (Blender FileHandler API)."""
from __future__ import annotations

import bpy

from .. import runtime
from ..media.ffmpeg_tools import VIDEO_EXTENSIONS
from ..utils.validation import IMAGE_EXTENSIONS


class COLORGD_FH_media(bpy.types.FileHandler):
    bl_idname = "COLORGD_FH_media"
    bl_label = "Import into ColorGD"
    bl_import_operator = "colorgd.media_add_path"
    bl_file_extensions = ";".join(IMAGE_EXTENSIONS + VIDEO_EXTENSIONS)

    @classmethod
    def poll_drop(cls, context):
        return context.area is not None and bool(runtime.area_role(context.area))


CLASSES = (COLORGD_FH_media,) if hasattr(bpy.types, "FileHandler") else ()
