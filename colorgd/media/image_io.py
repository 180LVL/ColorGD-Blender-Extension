"""Image reading (through Blender's image loader) and writing.

Reading uses ``bpy`` (main thread only).  The image is loaded with the
``Non-Color`` colour space so ColorGD always receives the *raw* file values and
performs the input transform itself; the temporary datablock is removed again,
so neither the source file nor the user's .blend data is modified.

PNG and TIFF are written by ColorGD's own encoders (exact 8/16-bit control,
thread safe).  JPEG and OpenEXR are written through Blender's image writer.
"""
from __future__ import annotations

import os
import struct
import zlib
from typing import Dict, Tuple

import numpy as np

from ..utils.file_utils import ensure_not_source
from ..utils.validation import FLOAT_IMAGE_EXTENSIONS, check_readable

F32 = np.float32


def read_image(path: str) -> Tuple[np.ndarray, Dict]:
    """Return ``(rgba (H, W, 4) float32 bottom-up, info)``. Main thread only."""
    import bpy
    check_readable(path)
    img = bpy.data.images.load(path, check_existing=False)
    try:
        try:
            img.colorspace_settings.name = "Non-Color"
        except TypeError:
            pass
        w, h = img.size
        if w == 0 or h == 0:
            raise RuntimeError("Blender could not decode %s" % os.path.basename(path))
        arr = np.empty(w * h * 4, dtype=F32)
        img.pixels.foreach_get(arr)
        info = {
            "width": int(w), "height": int(h), "channels": int(img.channels),
            # Blender keeps 16-bit PNG/TIFF in a float buffer too, but those files are
            # still display-encoded integers: only true float formats count as float.
            "is_float": path.lower().endswith(FLOAT_IMAGE_EXTENSIONS)
                        or img.file_format in ("OPEN_EXR", "OPEN_EXR_MULTILAYER", "HDR"),
            "depth": int(img.depth), "file_format": img.file_format,
        }
        return arr.reshape(h, w, 4), info
    finally:
        bpy.data.images.remove(img)


# ---------------------------------------------------------------------------
# PNG / TIFF encoders
# ---------------------------------------------------------------------------
def _quantize(rgb: np.ndarray, bits: int) -> np.ndarray:
    top = rgb[::-1]  # files are stored top row first
    mx = 65535.0 if bits == 16 else 255.0
    q = np.clip(top, 0.0, 1.0) * mx + 0.5
    return q.astype(np.uint16 if bits == 16 else np.uint8)


def write_png(path: str, rgb: np.ndarray, bits: int = 8, compress: int = 6) -> None:
    h, w = rgb.shape[:2]
    data = _quantize(rgb[..., :3], bits)
    if bits == 16:
        data = data.astype(">u2")
    raw = data.reshape(h, -1).view(np.uint8)
    raw = np.concatenate([np.zeros((h, 1), np.uint8), raw.reshape(h, -1)], axis=1)

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, bits, 2, 0, 0, 0)
    srgb = chunk(b"sRGB", b"\x00")
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + srgb + chunk(b"IDAT", zlib.compress(raw.tobytes(), compress)) + chunk(b"IEND", b"")
    _atomic_bytes(path, png)


def write_tiff(path: str, rgb: np.ndarray, bits: int = 16) -> None:
    h, w = rgb.shape[:2]
    data = _quantize(rgb[..., :3], bits)
    if bits == 16:
        data = data.astype("<u2")
    pixel_bytes = data.tobytes()
    entries = []
    n_entries = 11
    ifd_offset = 8
    ifd_size = 2 + n_entries * 12 + 4
    bps_offset = ifd_offset + ifd_size
    res_offset = bps_offset + 6
    data_offset = res_offset + 16

    def e(tag, typ, count, value):
        entries.append(struct.pack("<HHI", tag, typ, count) + value)

    short = lambda v: struct.pack("<HH", v, 0)  # noqa: E731
    long_ = lambda v: struct.pack("<I", v)  # noqa: E731
    e(256, 4, 1, long_(w))
    e(257, 4, 1, long_(h))
    e(258, 3, 3, long_(bps_offset))
    e(259, 3, 1, short(1))
    e(262, 3, 1, short(2))
    e(273, 4, 1, long_(data_offset))
    e(277, 3, 1, short(3))
    e(278, 4, 1, long_(h))
    e(279, 4, 1, long_(len(pixel_bytes)))
    e(282, 5, 1, long_(res_offset))
    e(283, 5, 1, long_(res_offset + 8))
    header = b"II*\x00" + struct.pack("<I", ifd_offset)
    ifd = struct.pack("<H", n_entries) + b"".join(entries) + struct.pack("<I", 0)
    bps = struct.pack("<HHH", bits, bits, bits)
    res = struct.pack("<IIII", 72, 1, 72, 1)
    _atomic_bytes(path, header + ifd + bps + res + pixel_bytes)


def _atomic_bytes(path: str, payload: bytes) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".cgdtmp"
    with open(tmp, "wb") as fh:
        fh.write(payload)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# JPEG / EXR through Blender
# ---------------------------------------------------------------------------
def write_with_blender(path: str, rgb: np.ndarray, file_format: str, quality: int = 92,
                       exr_depth: str = "16", exr_codec: str = "ZIP") -> None:
    """Write display-encoded (JPEG) or linear float (EXR) data. Main thread only."""
    import bpy
    h, w = rgb.shape[:2]
    is_float = file_format == "OPEN_EXR"
    img = bpy.data.images.new(".ColorGD_export", w, h, alpha=False, float_buffer=is_float)
    scene = bpy.data.scenes.new(".ColorGD_export_scene")
    try:
        img.colorspace_settings.name = "Non-Color" if is_float else "sRGB"
        rgba = np.ones((h, w, 4), dtype=F32)
        rgba[..., :3] = rgb[..., :3] if is_float else np.clip(rgb[..., :3], 0.0, 1.0)
        img.pixels.foreach_set(rgba.ravel())
        img.update()
        vs = scene.view_settings
        try:
            scene.display_settings.display_device = "sRGB"
        except TypeError:
            pass
        vs.view_transform = "Standard"
        vs.look = "None"
        vs.exposure = 0.0
        vs.gamma = 1.0
        ims = scene.render.image_settings
        ims.file_format = file_format
        ims.color_mode = "RGB"
        if is_float:
            ims.color_depth = exr_depth
            ims.exr_codec = exr_codec
        else:
            ims.quality = int(quality)
        tmp = path + ".cgdtmp" + os.path.splitext(path)[1]
        img.save_render(tmp, scene=scene)
        os.replace(tmp, path)
    finally:
        bpy.data.images.remove(img)
        bpy.data.scenes.remove(scene)


IMAGE_FORMATS = {
    # key: (label, extension, bit depths)
    "PNG": ("PNG", ".png", (8, 16)),
    "JPEG": ("JPEG", ".jpg", (8,)),
    "TIFF": ("TIFF", ".tif", (8, 16)),
    "OPEN_EXR": ("OpenEXR", ".exr", (16, 32)),
}


def write_image(path: str, rgb: np.ndarray, fmt: str, bits: int = 8, quality: int = 92,
                exr_codec: str = "ZIP", sources=()) -> str:
    ext = IMAGE_FORMATS[fmt][1]
    if not path.lower().endswith((ext, ".jpeg", ".tiff")):
        path = os.path.splitext(path)[0] + ext
    ensure_not_source(path, *sources)
    if fmt == "PNG":
        write_png(path, rgb, 16 if bits == 16 else 8)
    elif fmt == "TIFF":
        write_tiff(path, rgb, 16 if bits == 16 else 8)
    elif fmt == "JPEG":
        write_with_blender(path, rgb, "JPEG", quality=quality)
    elif fmt == "OPEN_EXR":
        write_with_blender(path, rgb, "OPEN_EXR", exr_depth="32" if bits == 32 else "16", exr_codec=exr_codec)
    else:
        raise ValueError("Unsupported format %s" % fmt)
    return path
