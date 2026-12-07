"""Export of graded stills and videos.

Exports run through exactly the same packed grade (``core.param_layout``) and
the same shader / numpy pipeline as the viewer.  Source files are never
written to: every output path is checked against the source path(s).

Video export is a pipeline of three stages so the UI stays responsive:

* reader thread  - ffmpeg decode (``FrameReader``)  -> ``in_q``
* grade stage    - GPU (main thread, driven by :meth:`VideoExportJob.tick`)
                   or CPU (worker thread)            -> ``out_q``
* writer thread  - ffmpeg encode (``FrameWriter``) with the source audio

For HDR10 output with measured light levels the range is first graded once
without encoding (``ANALYSE`` pass) to find MaxCLL / MaxFALL, because x265
writes them into the stream headers before the first frame.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from typing import Callable, List, Optional

import numpy as np

from ..core import color_pipeline as cpu
from ..core.param_layout import PackedGrade
from ..utils.file_utils import ensure_not_source
from ..utils.logging import get_logger
from . import ffmpeg_tools as ff
from .image_io import IMAGE_FORMATS, write_image

log = get_logger(__name__)

_SENTINEL = None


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


class VideoExportJob:
    RUNNING, DONE, FAILED, CANCELLED = "RUNNING", "DONE", "FAILED", "CANCELLED"

    def __init__(self, source, pk: PackedGrade, settings: ff.EncodeSettings, start: int, end: int,
                 gpu_engine=None, on_finish: Optional[Callable[["VideoExportJob"], None]] = None,
                 measure_levels: bool = False, crop=None, pk_fn=None, tnr_fn=None):
        if not ff.available():
            raise RuntimeError(ff.INSTALL_HELP)
        ensure_not_source(settings.path, source.path)
        self.source = source
        self.pk = pk
        self.pk_fn = pk_fn  # frame -> PackedGrade for animated grades / conformed shots (else ``pk`` for all)
        self.tnr_fn = tnr_fn  # frame -> temporal noise reduction settings (None: off)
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
        self._cancel = threading.Event()
        self.in_q: "queue.Queue" = queue.Queue(maxsize=6)
        self.out_q: "queue.Queue" = queue.Queue(maxsize=6)
        self._reader = None
        self._writer: Optional[ff.FrameWriter] = None
        self._threads: List[threading.Thread] = []
        self._reader_done = False
        self._lock = threading.Lock()
        self.crop = crop  # (x, y, w, h) source crop (Fill framing); settings.pad_to adds bars (Fit)
        self.measure_levels = bool(measure_levels)
        self.phase = "ANALYSE" if self.measure_levels else "ENCODE"
        self.analysed = 0
        self.meter = None
        if self.measure_levels:
            from ..core.hdr_metadata import LightLevelMeter
            self.meter = LightLevelMeter()

    # -- properties ---------------------------------------------------------
    @property
    def engine_label(self) -> str:
        return "GPU" if self.gpu_engine is not None else "CPU"

    @property
    def _units(self):
        """(done, total) work units: frames analysed (if measuring) + frames written."""
        if self.measure_levels:
            return self.analysed + self.written, 2 * self.total
        return self.written, self.total

    @property
    def progress(self) -> float:
        done, total = self._units
        return min(1.0, done / float(max(1, total)))

    @property
    def eta(self) -> float:
        el = time.time() - self.t0
        done, total = self._units
        if done <= 0:
            return 0.0
        return el / done * (total - done)

    @property
    def phase_label(self) -> str:
        return "Measuring HDR light levels" if self.phase == "ANALYSE" else "Encoding"

    @property
    def finished(self) -> bool:
        return self.state != self.RUNNING

    # -- lifecycle --------------------------------------------------------------
    def start(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.settings.path)), exist_ok=True)
        self._begin_pass()

    def _begin_pass(self) -> None:
        if self.crop:
            self._reader = self.source.open_reader(self.start_frame, self.settings.width, self.settings.height,
                                                   crop=self.crop)
        else:
            self._reader = self.source.open_reader(self.start_frame, self.settings.width, self.settings.height)
        self._spawn(self._read_loop, "cgd-export-read")
        if self.phase == "ANALYSE":
            self._spawn(self._analyse_loop, "cgd-export-analyse")
        else:
            self._writer = ff.FrameWriter(self.settings)
            self._spawn(self._write_loop, "cgd-export-write")
        if self.gpu_engine is None:
            self._spawn(self._cpu_grade_loop, "cgd-export-grade")

    def _analyse_loop(self):
        while not self._cancel.is_set():
            try:
                item = self.out_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is _SENTINEL:
                self._end_analysis()
                return
            self.meter.add(item)
            self.analysed += 1

    def _end_analysis(self) -> None:
        cll, fall = self.meter.result()
        self.settings.max_cll, self.settings.max_fall = cll, fall
        log.info("HDR light levels over %d frames: MaxCLL %d, MaxFALL %d", self.meter.frames, cll, fall)
        if self._reader is not None:
            self._reader.close()
        self.phase = "ENCODE"
        if not self._cancel.is_set():
            self._begin_pass()

    def pk_at(self, frame: int):
        return self.pk_fn(frame) if self.pk_fn is not None else self.pk

    def _spawn(self, fn, name):
        t = threading.Thread(target=self._guard(fn), name=name, daemon=True)
        self._threads.append(t)
        t.start()

    def _guard(self, fn):
        def run():
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - reported to the user
                log.exception("export stage failed")
                self._fail(str(exc))
        return run

    def _fail(self, msg: str) -> None:
        with self._lock:
            if self.state == self.RUNNING:
                self.error = msg or "Export failed"
                self.state = self.FAILED
        self._cancel.set()

    def _put(self, q, item) -> bool:
        while not self._cancel.is_set():
            try:
                q.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def _read_loop(self):
        win = None
        if self.tnr_fn is not None:
            from ..core import temporal_nr as tn
            win = tn.Window(self.tnr_fn, self.start_frame)
        for i in range(self.total):
            if self._cancel.is_set():
                return
            fr = self._reader.read()
            if fr is None:
                if i == 0:
                    raise RuntimeError("Could not decode the first frame of the export range")
                log.warning("video ended early at frame %d of %d", i, self.total)
                self.total = i
                break
            self.read += 1
            ready = win.push(self.start_frame + i, fr) if win is not None else [(self.start_frame + i, fr)]
            for item in ready:
                if not self._put(self.in_q, item):
                    return
        if win is not None:
            for item in win.flush():
                if not self._put(self.in_q, item):
                    return
        self._put(self.in_q, _SENTINEL)

    def _cpu_grade_loop(self):
        while not self._cancel.is_set():
            try:
                item = self.in_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is _SENTINEL:
                self._put(self.out_q, _SENTINEL)
                return
            idx, fr = item
            out = cpu.render(fr, self.pk_at(idx), idx)
            self.graded += 1
            if not self._put(self.out_q, out):
                return

    def _write_loop(self):
        while not self._cancel.is_set():
            try:
                item = self.out_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is _SENTINEL:
                self._writer.finish()
                with self._lock:
                    if self.state == self.RUNNING:
                        self.state = self.DONE
                        self.t_end = time.time()
                return
            self._writer.write(item)
            self.written += 1

    def tick(self, budget_s: float = 0.04) -> str:
        """Main-thread step: GPU grading (if used) and completion handling."""
        if self.state == self.RUNNING and self.gpu_engine is not None:
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < budget_s and not self.out_q.full():
                try:
                    item = self.in_q.get_nowait()
                except queue.Empty:
                    break
                if item is _SENTINEL:
                    self._put(self.out_q, _SENTINEL)
                    break
                idx, fr = item
                try:
                    out = self.gpu_engine.render_to_numpy(fr, self.pk_at(idx), idx)
                except Exception as exc:  # noqa: BLE001
                    self._fail("GPU grading failed: %s" % exc)
                    break
                self.graded += 1
                self.out_q.put(out)
        if self.state != self.RUNNING:
            self._cleanup()
        return self.state

    def cancel(self) -> None:
        with self._lock:
            if self.state == self.RUNNING:
                self.state = self.CANCELLED
        self._cancel.set()
        self._cleanup()

    def _cleanup(self) -> None:
        if getattr(self, "_cleaned", False):
            return
        self._cleaned = True
        self._cancel.set()
        for t in self._threads:
            t.join(timeout=2.0)
        if self._reader is not None:
            self._reader.close()
        if self._writer is not None and self.state != self.DONE:
            self._writer.abort()  # kills ffmpeg and removes the partial file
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
        self.tick(0.0)
        return self.state
