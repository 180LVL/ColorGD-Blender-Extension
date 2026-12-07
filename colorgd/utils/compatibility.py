"""Blender version checks and small API compatibility shims."""
from __future__ import annotations

MIN_BLENDER = (4, 2, 0)
TESTED_BLENDER = (5, 1, 2)


def blender_version():
    try:
        import bpy
        return tuple(bpy.app.version)
    except Exception:
        return (0, 0, 0)


def is_supported() -> bool:
    return blender_version() >= MIN_BLENDER


def version_message() -> str:
    v = blender_version()
    if v < MIN_BLENDER:
        return "ColorGD requires Blender %d.%d or newer (running %d.%d)." % (MIN_BLENDER[0], MIN_BLENDER[1], v[0], v[1])
    return ""


def gpu_available() -> bool:
    try:
        import bpy
        if bpy.app.background:
            return False
        import gpu  # noqa: F401
        return True
    except Exception:
        return False


def blf_size(font_id: int, size: float) -> None:
    import blf
    blf.size(font_id, size)
