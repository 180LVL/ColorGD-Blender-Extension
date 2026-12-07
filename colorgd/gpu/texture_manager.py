"""numpy <-> GPU texture helpers and an offscreen pool with explicit cleanup."""
from __future__ import annotations

from typing import Dict, Tuple

import numpy as np

F32 = np.float32


def np_to_texture(arr: np.ndarray):
    """Upload (H, W, 3|4) float32 data as an RGBA32F texture (row 0 = bottom)."""
    import gpu
    if arr.ndim == 2:
        arr = arr[..., None]
    h, w = arr.shape[:2]
    if arr.shape[2] != 4:
        rgba = np.ones((h, w, 4), dtype=F32)
        rgba[..., :arr.shape[2]] = arr[..., :min(arr.shape[2], 4)]
        arr = rgba
    flat = np.ascontiguousarray(arr, dtype=F32).ravel()
    buf = gpu.types.Buffer("FLOAT", flat.size, flat)
    return gpu.types.GPUTexture((w, h), format="RGBA32F", data=buf)


def buffer_to_np(buf, h: int, w: int, c: int = 4) -> np.ndarray:
    """Convert a gpu.types.Buffer to numpy.

    Multi-dimensional Buffers expose wrong strides through the buffer protocol in
    Blender 4.x/5.x, so the buffer is first flattened to one dimension.
    """
    buf.dimensions = [h * w * c]
    return np.frombuffer(buf, dtype=F32).copy().reshape(h, w, c)


def texture_to_np(tex) -> np.ndarray:
    w, h = tex.width, tex.height
    return buffer_to_np(tex.read(), h, w, 4)


class OffscreenPool:
    def __init__(self):
        self._pool: Dict[Tuple[str, int, int], object] = {}
        self.created = False  # set when a new offscreen was allocated (see viewer redraw)

    def get(self, name: str, w: int, h: int):
        import gpu
        key = (name, int(w), int(h))
        off = self._pool.get(key)
        if off is None:
            for k in [k for k in self._pool if k[0] == name]:
                self._pool.pop(k).free()
            off = gpu.types.GPUOffScreen(int(w), int(h), format="RGBA32F")
            self.created = True
            self._pool[key] = off
        return off

    def free_prefix(self, prefix: str) -> None:
        for k in [k for k in self._pool if k[0].startswith(prefix)]:
            try:
                self._pool.pop(k).free()
            except Exception:
                pass

    def free_all(self) -> None:
        for off in self._pool.values():
            try:
                off.free()
            except Exception:
                pass
        self._pool.clear()

    def __len__(self):
        return len(self._pool)
