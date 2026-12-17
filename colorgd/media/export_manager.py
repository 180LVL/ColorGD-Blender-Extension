"""Export of graded stills and videos.

Exports run through exactly the same packed grade (``core.param_layout``) and
the same shader / numpy pipeline as the viewer.  Source files are never
written to: every output path is checked against the source path(s).

Video export (:class:`VideoExportJob`) lives in :mod:`.video_export`, which
each edition provides in its own way.
"""
from __future__ import annotations

import numpy as np

from ..core import color_pipeline as cpu
from ..core.param_layout import PackedGrade
from ..utils.file_utils import ensure_not_source
from ..utils.logging import get_logger
from .image_io import IMAGE_FORMATS, write_image

log = get_logger(__name__)


def grade_frame(arr: np.ndarray, pk: PackedGrade, frame: int, gpu_engine=None) -> np.ndarray:
    """Grade one full frame. GPU when an engine is given and the frame fits, otherwise CPU."""
    if gpu_engine is not None and gpu_engine.ensure():
        from ..gpu.gpu_fallback import max_texture_size
        h, w = arr.shape[:2]
        if max(w, h) <= max_texture_size():
            return gpu_engine.render_to_numpy(arr, pk, frame)
    return cpu.render(arr, pk, frame)


def export_image(arr: np.ndarray, pk: PackedGrade, path: str, fmt: str, bits: int = 8, quality: int = 92,
                 exr_codec: str = "ZIP", sources=(), frame: int = 0, gpu_engine=None, framing=None) -> str:
    """Grade ``arr`` (raw source values) and write it. Main thread (JPEG/EXR use Blender's writer).
    ``framing`` (core.framing.Framing): bars are added after grading."""
    if fmt not in IMAGE_FORMATS:
        raise ValueError("Unsupported image format: %s" % fmt)
    ensure_not_source(path, *sources)
    out = grade_frame(arr, pk, frame, gpu_engine)
    if not np.all(np.isfinite(out)):
        out = np.nan_to_num(out, nan=0.0, posinf=1.0, neginf=0.0)
    if framing is not None and framing.pad is not None:
        from ..core.framing import pad_array
        out = pad_array(out, framing, 0.0)
    return write_image(path, out, fmt, bits, quality, exr_codec, sources)


from .video_export import VideoExportJob  # noqa: E402,F401 - re-exported
