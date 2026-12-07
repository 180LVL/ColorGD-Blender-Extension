"""GPU capability detection and the CPU fallback decision."""
from __future__ import annotations

from typing import Tuple


def gpu_info() -> Tuple[bool, str]:
    try:
        import bpy
        if bpy.app.background:
            return False, "Blender runs in background mode (no GPU context)."
        import gpu
        return True, "%s / %s" % (gpu.platform.backend_type_get(), gpu.platform.renderer_get())
    except Exception as exc:
        return False, "GPU module unavailable: %s" % exc


def max_texture_size() -> int:
    try:
        import gpu
        return int(gpu.capabilities.max_texture_size_get())
    except Exception:
        return 8192
