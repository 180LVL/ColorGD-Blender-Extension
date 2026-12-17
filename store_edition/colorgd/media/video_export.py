"""Video export, Blender Extensions edition.

Every step runs on Blender's main thread from :meth:`VideoExportJob.tick`
(called by the export operator's timer), a few frames per tick so the
interface stays usable: decode (Blender's movie reader) -> grade (GPU or CPU)
-> hand the frame to the encoder, a background Blender process
(:class:`.video_io.FrameWriter`) that writes the video with the source audio.
The interface matches the full edition's module of the same name.
"""
from __future__ import annotations

import os
import time
from typing import Callable, Optional

from ..core import color_pipeline as cpu
from ..core.param_layout import PackedGrade
from ..utils.file_utils import ensure_not_source
from ..utils.logging import get_logger
from . import video_io as ff

log = get_logger(__name__)


class VideoExportJob:
    RUNNING, DONE, FAILED, CANCELLED = "RUNNING", "DONE", "FAILED", "CANCELLED"

    def __init__(self, source, pk: PackedGrade, settings: ff.EncodeSettings, start: int, end: int,
                 gpu_engine=None, on_finish: Optional[Callable[["VideoExportJob"], None]] = None,
                 measure_levels: bool = False, crop=None, pk_fn=None, tnr_fn=None):
        ensure_not_source(settings.path, source.path)
        self.source = source
        self.pk = pk
        self.pk_fn = pk_fn
        self.tnr_fn = tnr_fn
        self.settings = settings
        self.start_frame = int(start)
        self.end_frame = int(end)
        self.total = max(1, self.end_frame - self.start_frame + 1)
        self.gpu_engine = gpu_engine if (gpu_engine is not None and gpu_engine.ensure()) else None
        self.on_finish = on_finish
        self.state = self.RUNNING
        self.error = ""
        self.read = 0
        self.graded = 0
        self.written = 0
        self.t0 = time.time()
        self.t_end = 0.0
        self.crop = crop
        self.measure_levels = False   # HDR10 light levels: full edition only
        self.phase = "ENCODE"
        self.analysed = 0
        self.meter = None
        self._reader = None
        self._writer: Optional[ff.FrameWriter] = None
        self._window = None
        self._ready = []      # graded-ready (frame, pixels) pairs from the TNR window
        self._last = None
        self._decoded_all = False
        self._cleaned = False

    # -- properties -------------------------------------------------------------
    @property
    def engine_label(self) -> str:
        return "GPU" if self.gpu_engine is not None else "CPU"

    @property
    def progress(self) -> float:
        enc = self._writer.encoded if self._writer is not None else 0
        return min(1.0, (self.written + enc) / float(2 * self.total))

    @property
    def eta(self) -> float:
        p = self.progress
        if p <= 0:
            return 0.0
        return (time.time() - self.t0) / p * (1.0 - p)

    @property
    def phase_label(self) -> str:
        return "Encoding"

    @property
    def finished(self) -> bool:
        return self.state != self.RUNNING

    def pk_at(self, frame: int):
        return self.pk_fn(frame) if self.pk_fn is not None else self.pk

    # -- lifecycle --------------------------------------------------------------
    def start(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.settings.path)), exist_ok=True)
        s = self.settings
        self._reader = self.source.open_reader(self.start_frame, s.width, s.height, crop=self.crop)
        if self.tnr_fn is not None:
            from ..core import temporal_nr as tn
            self._window = tn.Window(self.tnr_fn, self.start_frame)
        self._writer = ff.FrameWriter(s, self.total)

    def _next_ready(self):
        """Next (frame, source pixels) to grade, or None when nothing more comes."""
        while not self._ready:
            if self._decoded_all:
                return None
            i = self.read
            fr = self._reader.read() if i < self.total else None
            if fr is None:
                if i == 0:
                    raise RuntimeError("Could not decode the first frame of the export range")
                if i < self.total:   # the video ended early: hold the last frame
                    log.warning("video ended early at frame %d of %d", i, self.total)
                self._decoded_all = True
                if self._window is not None:
                    self._ready.extend(self._window.flush())
                continue
            self.read += 1
            idx = self.start_frame + i
            if self._window is not None:
                self._ready.extend(self._window.push(idx, fr))
            else:
                self._ready.append((idx, fr))
        return self._ready.pop(0)

    def _grade(self, idx, fr):
        if self.gpu_engine is not None:
            return self.gpu_engine.render_to_numpy(fr, self.pk_at(idx), idx)
        return cpu.render(fr, self.pk_at(idx), idx)

    def tick(self, budget_s: float = 0.04) -> str:
        """Main-thread step: decode, grade and hand over frames for about ``budget_s``."""
        if self.state != self.RUNNING:
            self._cleanup()
            return self.state
        w = self._writer
        try:
            t0 = time.perf_counter()
            while self.written < self.total and w.backlog < ff.MAX_BACKLOG:
                item = self._next_ready()
                if item is None:   # short video: repeat the last graded frame
                    out = self._last
                else:
                    out = self._grade(*item)
                    self.graded += 1
                    self._last = out
                w.write(out)
                self.written += 1
                if time.perf_counter() - t0 >= budget_s:
                    break
            rc = w.poll()
            if rc is not None:
                if self.written < self.total and rc == 0:
                    raise RuntimeError("the video encoder stopped early")
                w.check()   # raises with the encoder's message when it failed
                self.state = self.DONE
                self.t_end = time.time()
        except Exception as exc:  # noqa: BLE001 - reported to the user
            log.exception("export failed")
            self.error = str(exc) or "Export failed"
            self.state = self.FAILED
        if self.state != self.RUNNING:
            self._cleanup()
        return self.state

    def cancel(self) -> None:
        if self.state == self.RUNNING:
            self.state = self.CANCELLED
        self._cleanup()

    def _cleanup(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        if self._reader is not None:
            self._reader.close()
        if self._writer is not None and self.state != self.DONE:
            self._writer.abort()   # stops the encoder and removes the partial file
        if self.on_finish is not None:
            try:
                self.on_finish(self)
            except Exception:  # noqa: BLE001
                log.exception("export finish callback")

    def wait(self, timeout: float = 600.0) -> str:
        """Blocking helper (tests / background mode)."""
        t_end = time.time() + timeout
        while not self.finished and time.time() < t_end:
            self.tick(0.2)
            time.sleep(0.005)
        if not self.finished:
            self.cancel()
            self.error = "timeout"
        return self.state
