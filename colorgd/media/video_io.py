"""Video decode / encode backend used by the rest of ColorGD.

Full edition: the external ``ffmpeg`` / ``ffprobe`` executables
(:mod:`.ffmpeg_tools`).  The Blender Extensions edition (``store_edition/``)
replaces this module with one of the same interface built on Blender's own
movie reader and writer.
"""
from __future__ import annotations

from .ffmpeg_tools import (  # noqa: F401 - re-exported interface
    INSTALL_HELP,
    PACK_ALPHA,
    VIDEO_CODECS,
    VIDEO_EXTENSIONS,
    EncodeSettings,
    FrameReader,
    FrameWriter,
    VideoInfo,
    available,
    color_tags,
    encoders,
    grab_frame,
    probe,
    version,
)
from .ffmpeg_tools import ffmpeg_path as _ffmpeg_path, set_custom_dir as _set_custom_dir

BACKEND = "FFMPEG"


# -- add-on preferences of this backend -------------------------------------
def _folder_changed(prefs, context):
    apply_prefs(prefs)


def pref_properties() -> dict:
    """Extra add-on preference properties: the folder of the FFmpeg tools."""
    from bpy.props import StringProperty
    return {"ffmpeg_dir": StringProperty(
        name="FFmpeg Folder", subtype="DIR_PATH", default="", update=_folder_changed,
        description="Folder containing ffmpeg and ffprobe (empty = search PATH)")}


def apply_prefs(prefs) -> None:
    import bpy
    folder = getattr(prefs, "ffmpeg_dir", "")
    _set_custom_dir(bpy.path.abspath(folder) if folder else "")


def draw_prefs(prefs, col) -> None:
    col.prop(prefs, "ffmpeg_dir")
    box = col.box()
    if available():
        box.label(text="FFmpeg found: %s" % _ffmpeg_path(), icon="CHECKMARK")
        box.label(text=version())
    else:
        box.label(text="FFmpeg not found - video import/export is disabled", icon="ERROR")
        for ln in INSTALL_HELP.split("\n"):
            if ln.strip():
                box.label(text=ln.strip())
