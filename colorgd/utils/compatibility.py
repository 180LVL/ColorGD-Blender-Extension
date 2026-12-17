"""Small Blender API compatibility shims.

(The minimum Blender version is enforced by ``blender_version_min`` in the
extension manifest.)"""
from __future__ import annotations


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
