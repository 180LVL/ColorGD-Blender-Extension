"""Input validation helpers."""
from __future__ import annotations

import os

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".exr", ".hdr", ".tga", ".webp")
FLOAT_IMAGE_EXTENSIONS = (".exr", ".hdr")


def is_image(path: str) -> bool:
    return path.lower().endswith(IMAGE_EXTENSIONS)


def is_video(path: str) -> bool:
    from ..media.ffmpeg_tools import VIDEO_EXTENSIONS
    return path.lower().endswith(VIDEO_EXTENSIONS)


def media_kind(path: str) -> str:
    if is_image(path):
        return "IMAGE"
    if is_video(path):
        return "VIDEO"
    return ""


def check_readable(path: str) -> None:
    if not path:
        raise ValueError("No file selected")
    if not os.path.isfile(path):
        raise FileNotFoundError("File not found: %s" % path)
    if not os.access(path, os.R_OK):
        raise PermissionError("File is not readable: %s" % path)


def check_writable_dir(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    if not os.access(folder, os.W_OK):
        raise PermissionError("Folder is not writable: %s" % folder)
