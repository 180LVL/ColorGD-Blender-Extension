"""Video decode / encode through Blender's own movie reader and writer.

Blender Extensions edition: no external programs and no threads.

* Decoding: a movie is loaded as a hidden Blender image and frames are read
  with ``Image.gl_load(frame=...)`` + ``Image.pixels`` (in the interface), or
  by rendering a sequencer strip of it (in background mode, where there is no
  GPU context).  The image is colour space "Non-Color", so the pixels are the
  file's decoded code values (HDR video stays PQ / HLG encoded, 10-bit stays
  float on Blender versions that decode it so).
* Encoding: graded frames are written as half-float EXR files to a temporary
  folder, and a background Blender process (``blender_encode_worker.py``)
  turns them into the video with Blender's movie writer, consuming each frame
  as soon as it appears (so the folder never holds more than a few frames).

The interface matches the full edition's module of the same name.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Dict, List, Optional

import numpy as np

from ..utils.logging import get_logger

log = get_logger(__name__)

BACKEND = "BLENDER"

VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mxf", ".mpg", ".mpeg", ".wmv", ".flv", ".mts", ".m2ts", ".ts")

INSTALL_HELP = ""
PACK_ALPHA = 64  # alpha byte of raw 8-bit RGBA frames (see FrameReader.read)


def available() -> bool:
    return True


def version() -> str:
    try:
        import bpy
        return "Blender %s movie reader / writer" % bpy.app.version_string
    except Exception:
        return "Blender movie reader / writer"


# ---------------------------------------------------------------------------
# probing
# ---------------------------------------------------------------------------
@dataclass
class VideoInfo:
    path: str
    width: int = 0
    height: int = 0
    fps: float = 24.0
    fps_text: str = "24/1"
    frame_count: int = 0
    duration: float = 0.0
    codec: str = ""
    pix_fmt: str = ""
    bit_depth: int = 8
    color_space: str = ""
    color_range: str = ""
    color_transfer: str = ""
    color_primaries: str = ""
    has_audio: bool = False
    audio_codec: str = ""
    rotation: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def matrix(self) -> str:
        cs = (self.color_space or "").lower()
        if "2020" in cs:
            return "bt2020"
        return "bt709" if (self.width >= 1280 or self.height > 576) else "bt601"

    @property
    def full_range(self) -> bool:
        return False


def _fps_text(fps: float) -> str:
    fr = Fraction(fps).limit_denominator(1001)
    if fr <= 0:
        fr = Fraction(24, 1)
    return "%d/%d" % (fr.numerator, fr.denominator)


# Blender's guess of a movie's colour space -> (transfer, primaries, matrix) as standard colour tag names
_SPACE_TAGS = (
    ("pq", ("smpte2084", "bt2020", "bt2020nc")),
    ("hlg", ("arib-std-b67", "bt2020", "bt2020nc")),
    ("2020", ("bt2020-10", "bt2020", "bt2020nc")),
)


def probe(path: str) -> VideoInfo:
    import bpy
    if not os.path.isfile(path):
        raise RuntimeError("File not found: %s" % path)
    info = VideoInfo(path)
    try:
        clip = bpy.data.movieclips.load(path)
    except Exception as exc:
        raise RuntimeError("Blender cannot open this video: %s" % exc)
    try:
        info.width, info.height = int(clip.size[0]), int(clip.size[1])
        info.fps = float(clip.fps) if clip.fps > 0 else 24.0
        info.frame_count = int(clip.frame_duration)
    finally:
        bpy.data.movieclips.remove(clip)
    if info.width <= 0 or info.frame_count <= 0:
        raise RuntimeError("No video stream found in %s" % os.path.basename(path))
    info.fps_text = _fps_text(info.fps)
    info.duration = info.frame_count / info.fps
    dec = decoder(path)
    guess = dec.guessed_space.lower()
    info.bit_depth = 10 if dec.is_float else 8
    info.pix_fmt = "float" if dec.is_float else "rgb24"
    info.color_transfer, info.color_primaries, info.color_space = "bt709", "bt709", "bt709"
    for key, tags in _SPACE_TAGS:
        if key in guess:
            info.color_transfer, info.color_primaries, info.color_space = tags
            break
    info.color_range = "tv"
    info.extra["blender_space"] = dec.guessed_space
    try:
        snd = bpy.data.sounds.load(path)
        try:
            info.has_audio = int(getattr(snd, "samplerate", 0) or 0) > 0
        finally:
            bpy.data.sounds.remove(snd)
    except Exception:
        info.has_audio = False
    return info


# ---------------------------------------------------------------------------
# decoding
# ---------------------------------------------------------------------------
class _Decoder:
    """Full-size frames of one movie, as float32 RGBA bottom row first."""

    def __init__(self, path: str):
        import bpy
        self.path = path
        # undo can bring back the hidden image of an earlier decoder: use that one
        img = next((im for im in bpy.data.images if im.name.startswith(".ColorGD video")
                    and im.get("colorgd_path") == path), None)
        if img is None:
            img = bpy.data.images.load(path, check_existing=False)
            img.name = ".ColorGD video"
            img["colorgd_path"] = path
            # reading the size loads the movie, which sets Blender's guess of its colour space
            img.size[0]
            img["colorgd_space"] = img.colorspace_settings.name
            img.colorspace_settings.name = "Non-Color"
        self.image = img
        self.width, self.height = int(img.size[0]), int(img.size[1])
        self.is_float = bool(img.is_float)
        self.guessed_space = str(img.get("colorgd_space", ""))
        self._buf = np.empty(self.width * self.height * 4, np.float32)
        self._vse = None

    def frame(self, index: int) -> np.ndarray:
        """Frame ``index`` (0-based), full size: a view of a buffer reused by the next call."""
        import bpy
        if bpy.app.background:
            return self._vse_frame(index)
        img = self.image
        img.gl_load(frame=int(index) + 1)
        img.pixels.foreach_get(self._buf)
        img.gl_free()
        return self._buf.reshape(self.height, self.width, 4)

    # background mode: no GPU context for gl_load, so render a sequencer strip instead
    def _vse_frame(self, index: int) -> np.ndarray:
        import bpy
        if self._vse is None:
            # the image holds Blender's decode of the first frame: the reference for the sequencer route
            ref = None
            try:
                self.image.pixels.foreach_get(self._buf)
                ref = self._buf.reshape(self.height, self.width, 4).copy()
            except (RuntimeError, ReferenceError, ValueError):
                pass
            self._vse = _VseDecoder(self.path, self.width, self.height, self.is_float, ref)
        return self._vse.frame(index)

    def close(self) -> None:
        import bpy
        if self._vse is not None:
            self._vse.close()
            self._vse = None
        img, self.image = self.image, None
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except (ReferenceError, RuntimeError):
                pass


class _VseDecoder:
    """Background mode: render one frame of a sequencer strip of the movie to a file and read it.

    Two ways through the sequencer: a 16-bit PNG with the Standard view, or a
    float EXR with the Raw view. Which one passes the decoded pixels through
    unchanged differs between Blender versions (5.0 and older: PNG for 8-bit
    movies; 5.2: EXR), so with a ``reference`` - Blender's own decode of the
    first frame - both are tried on that frame and the closer one is kept."""

    WAYS = (("PNG", "16", "Standard"), ("OPEN_EXR", "32", "Raw"))

    def __init__(self, path: str, w: int, h: int, is_float: bool, reference: Optional[np.ndarray] = None):
        import bpy
        self.dir = tempfile.mkdtemp(prefix="colorgd_decode_")
        self.scene = sc = bpy.data.scenes.new(".ColorGD decode")
        se = sc.sequence_editor_create()
        strips = se.strips if hasattr(se, "strips") else se.sequences
        self.strip = st = strips.new_movie("source", path, channel=1, frame_start=1)
        st.colorspace_settings.name = "Non-Color"
        sc.sequencer_colorspace_settings.name = "Non-Color"
        sc.view_settings.look = "None"
        sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = w, h, 100
        sc.render.use_sequencer = True
        sc.render.use_compositing = False
        sc.render.use_file_extension = False
        sc.frame_start = sc.frame_end = sc.frame_current = 1
        sc.render.image_settings.color_mode = "RGB"
        self.w, self.h = w, h
        self._buf = np.empty(w * h * 4, np.float32)
        ways = self.WAYS[::-1] if is_float else self.WAYS
        self.way = ways[0]
        if reference is not None:
            errs = []
            for way in ways:
                self._use(way)
                errs.append(float(np.abs(self.frame(0)[..., :3] - reference[..., :3]).mean()))
            self.way = ways[int(np.argmin(errs))]
            self.errors = dict(zip((w_[0] for w_ in ways), errs))
        self._use(self.way)

    def _use(self, way) -> None:
        fmt, depth, view = way
        sc = self.scene
        sc.view_settings.view_transform = view
        im = sc.render.image_settings
        im.file_format = fmt
        im.color_depth = depth
        if fmt == "OPEN_EXR":
            im.exr_codec = "NONE"
            self.out = os.path.join(self.dir, "frame.exr")
        else:
            im.compression = 0
            self.out = os.path.join(self.dir, "frame.png")
        sc.render.filepath = self.out

    def frame(self, index: int) -> np.ndarray:
        import bpy
        # the wanted frame is moved under the scene's only frame
        self.strip.frame_start = 1 - int(index)
        bpy.ops.render.render(write_still=True, scene=self.scene.name)
        img = bpy.data.images.load(self.out, check_existing=False)
        try:
            img.colorspace_settings.name = "Non-Color"
            img.pixels.foreach_get(self._buf)
        finally:
            bpy.data.images.remove(img)
        return self._buf.reshape(self.h, self.w, 4)

    def close(self) -> None:
        import bpy
        try:
            bpy.data.scenes.remove(self.scene)
        except (ReferenceError, RuntimeError):
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


_decoders: Dict[str, _Decoder] = {}


def _alive(dec: Optional[_Decoder]) -> bool:
    """False when the hidden image is gone (released, or freed by undo / loading a file)."""
    if dec is None or dec.image is None:
        return False
    try:
        dec.image.name
    except ReferenceError:
        return False
    return True


def decoder(path: str) -> _Decoder:
    dec = _decoders.get(path)
    if not _alive(dec):
        if dec is not None:
            dec.image = None
            dec.close()
        dec = _decoders[path] = _Decoder(path)
    return dec


def release(path: Optional[str] = None) -> None:
    """Free the hidden image of ``path`` (every movie when ``None``)."""
    for p in ([path] if path else list(_decoders)):
        dec = _decoders.pop(p, None)
        if dec is not None:
            dec.close()


def _shape(frame: np.ndarray, width: int, height: int, crop) -> np.ndarray:
    """Crop (x, y, w, h from the top left) and resize a bottom-up RGBA frame."""
    from ..utils.imageops import resize
    if crop:
        x, y, cw, ch = (int(v) for v in crop)
        H = frame.shape[0]
        frame = frame[H - y - ch:H - y, x:x + cw]
    if frame.shape[1] != width or frame.shape[0] != height:
        frame = resize(np.ascontiguousarray(frame), width, height)
    return frame


class FrameReader:
    """Sequential frames from ``start_frame`` (same interface as the full edition).

    ``read`` gives float32 RGB (H, W, 3) in [0, 1], bottom row first; RGBA with
    ``rgba``; with ``raw`` integer RGBA (uint8 for 8-bit video, uint16 for float
    decoding) as the preview cache stores it.  Main thread only."""

    def __init__(self, info: VideoInfo, start_frame: int, width: int, height: int, high_precision: bool = True,
                 rgba: bool = False, raw: bool = False, crop=None):
        self.info = info
        self.width, self.height = int(width), int(height)
        self.raw = bool(raw)
        self.rgba = bool(rgba) or self.raw
        self.crop = crop
        self.next_index = int(start_frame)
        self._open = True
        self.high = decoder(info.path).is_float

    def _next(self) -> Optional[np.ndarray]:
        if not self._open or self.next_index >= self.info.frame_count:
            return None
        fr = decoder(self.info.path).frame(self.next_index)
        self.next_index += 1
        return _shape(fr, self.width, self.height, self.crop)

    def read(self) -> Optional[np.ndarray]:
        fr = self._next()
        if fr is None:
            return None
        if self.raw:
            if self.high:
                out = np.empty(fr.shape, np.uint16)
                out[...] = np.clip(fr, 0.0, 1.0) * 65535.0 + 0.5
            else:
                out = np.empty(fr.shape, np.uint8)
                out[...] = np.clip(fr, 0.0, 1.0) * 255.0 + 0.5
                out[..., 3] = PACK_ALPHA
            return out
        if self.rgba:
            return np.array(fr, np.float32, copy=True)
        return np.ascontiguousarray(fr[..., :3], np.float32)

    def skip(self) -> bool:
        if not self._open or self.next_index >= self.info.frame_count:
            return False
        self.next_index += 1
        return True

    def close(self) -> None:
        self._open = False


def grab_frame(info: VideoInfo, index: int, width: int, height: int, high_precision: bool = False) -> Optional[np.ndarray]:
    reader = FrameReader(info, index, width, height, high_precision)
    try:
        return reader.read()
    finally:
        reader.close()


# ---------------------------------------------------------------------------
# encoding
# ---------------------------------------------------------------------------
VIDEO_CODECS = {
    # key: (label, Blender codec, containers, bit depths, Blender settings)
    "H264": ("H.264 (AVC)", "H264", ("MP4", "MOV"), {8: "8"}, {}),
    "H265": ("H.265 (HEVC)", "H265", ("MP4", "MOV"), {8: "8", 10: "10"}, {}),
    "PRORES": ("Apple ProRes 422 HQ", "PRORES", ("MOV",), {10: "10"}, {"ffmpeg_prores_profile": "422_HQ"}),
    "PRORES4444": ("Apple ProRes 4444", "PRORES", ("MOV",), {10: "10"}, {"ffmpeg_prores_profile": "4444"}),
}


def encoders() -> List[str]:
    """Blender codec names this Blender can write."""
    try:
        import bpy
        items = bpy.types.FFmpegSettings.bl_rna.properties["codec"].enum_items
        return [e.identifier for e in items]
    except Exception:
        return []


@dataclass
class EncodeSettings:
    path: str
    width: int
    height: int
    fps_text: str
    codec: str = "H264"
    bit_depth: int = 8
    rate_mode: str = "CRF"  # CRF | BITRATE
    crf: int = 18
    bitrate_mbps: float = 20.0
    output_fps: str = ""
    audio_source: str = ""
    audio_mode: str = "AAC"  # AAC | COPY | PCM | NONE
    audio_bitrate_k: int = 320
    audio_start: float = 0.0
    audio_duration: float = 0.0
    color_tag: str = "bt709"
    color_primaries: str = ""
    color_trc: str = ""
    hdr: bool = False
    pad_to: tuple = ()
    master_display: str = ""
    max_cll: int = -1
    max_fall: int = -1


# Blender's movie writer tags SDR video as Rec.709; these output spaces are written with it
COLOR_TAGS = {
    "SRGB": ("bt709", "bt709", "bt709"),
    "REC709": ("bt709", "bt709", "bt709"),
    "GAMMA22": ("bt709", "bt709", "bt709"),
}


def color_tags(output_space: str):
    """Colour tags for an output space; ``None`` when this edition cannot write it to video."""
    return COLOR_TAGS.get(output_space)


WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_encode_worker.py")
# frames written but not yet taken by the encoder before the exporter waits
MAX_BACKLOG = 6


def _frame_name(i: int) -> str:
    return "f_%06d.exr" % i


class FrameWriter:
    """Encoder: float RGB frames (bottom row first) -> video, through a background Blender.

    ``write`` saves a frame for the encoder process; ``backlog`` tells how many
    it has not taken yet (the exporter waits while there are many);
    ``poll``/``finish`` wait for the video."""

    def __init__(self, settings: EncodeSettings, frame_count: int):
        import bpy
        self.settings = s = settings
        self.frame_count = int(frame_count)
        label, codec, _containers, depths, extra = VIDEO_CODECS[s.codec]
        if codec not in encoders():
            raise RuntimeError("This Blender cannot write %s video" % label)
        depth = s.bit_depth if s.bit_depth in depths else sorted(depths)[0]
        self.dir = tempfile.mkdtemp(prefix="colorgd_export_")
        self.written = 0
        self.proc = None
        self._log = os.path.join(self.dir, "worker.log")
        self._img = None
        self._scene = None
        pw, ph = (s.pad_to[0], s.pad_to[1]) if s.pad_to else (s.width, s.height)
        self.out_w, self.out_h = int(pw), int(ph)
        fps = Fraction(s.fps_text or "24")   # (a different output frame rate is a full-edition feature)
        job = {
            "frames": self.dir, "count": self.frame_count, "output": os.path.abspath(s.path),
            "width": self.out_w, "height": self.out_h, "fps": [fps.numerator, fps.denominator],
            "codec": codec, "container": "MPEG4" if s.path.lower().endswith((".mp4", ".m4v")) else "QUICKTIME",
            "depth": depths[depth], "settings": extra, "rate_mode": s.rate_mode, "crf": int(s.crf),
            "bitrate_k": int(s.bitrate_mbps * 1000),
            "audio": s.audio_source if (s.audio_source and s.audio_mode != "NONE") else "",
            "audio_codec": "PCM" if s.audio_mode == "PCM" else "AAC", "audio_bitrate": int(s.audio_bitrate_k),
            "audio_start": float(s.audio_start),
        }
        with open(os.path.join(self.dir, "job.json"), "w", encoding="utf-8") as fh:
            json.dump(job, fh)
        # 8-bit on Blender 4.2 / 4.3: their movie writer comes out about 1 code value
        # dark; half a code value halves that. Newer versions are centred (measured).
        old = tuple(bpy.app.version) < (4, 4, 0)
        self._bias = np.float32(0.5 / 255.0) if depth == 8 and old else np.float32(0.0)
        cmd = [bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "3",
               "--python", WORKER, "--", os.path.join(self.dir, "job.json")]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self._logf = open(self._log, "wb")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=self._logf, stderr=subprocess.STDOUT,
                                     creationflags=flags)

    # -- frames ---------------------------------------------------------------
    def _target(self):
        import bpy
        if self._img is None:
            self._img = bpy.data.images.new(".ColorGD encode", self.out_w, self.out_h, alpha=False, float_buffer=True)
            self._img.colorspace_settings.name = "Non-Color"
            self._scene = sc = bpy.data.scenes.new(".ColorGD encode")
            im = sc.render.image_settings
            im.file_format = "OPEN_EXR"
            im.color_mode = "RGB"
            im.color_depth = "16"
            im.exr_codec = "ZIP"
            self._rgba = np.ones((self.out_h, self.out_w, 4), np.float32)
        return self._img, self._scene

    def write(self, rgb: np.ndarray) -> None:
        img, sc = self._target()
        s = self.settings
        out = self._rgba
        if s.pad_to:
            out[..., :3] = 0.0
            x, y = int(s.pad_to[2]), int(s.pad_to[3])
            h, w = rgb.shape[:2]
            y0 = self.out_h - y - h   # bars are given from the top; rows here go bottom-up
            dst = out[y0:y0 + h, x:x + w, :3]
        else:
            dst = out[..., :3]
        np.clip(rgb[..., :3], 0.0, 1.0, out=dst)
        if self._bias:
            dst += self._bias
        img.pixels.foreach_set(out.ravel())
        path = os.path.join(self.dir, _frame_name(self.written))
        img.save_render(path + ".part.exr", scene=sc)
        os.replace(path + ".part.exr", path)
        self.written += 1

    @property
    def backlog(self) -> int:
        """Frames written that the encoder has not taken yet."""
        n = 0
        for i in range(self.written - 1, -1, -1):
            if not os.path.exists(os.path.join(self.dir, _frame_name(i))):
                break
            n += 1
        return n

    @property
    def encoded(self) -> int:
        return self.written - self.backlog

    # -- completion -----------------------------------------------------------
    def poll(self) -> Optional[int]:
        """``None`` while the encoder runs, else its exit code (0 = video written)."""
        return None if self.proc is None else self.proc.poll()

    def finish(self, timeout: float = 3600.0) -> None:
        """Block until the encoder is done (background mode / tests)."""
        t_end = time.time() + timeout
        while self.poll() is None and time.time() < t_end:
            time.sleep(0.05)
        self.check()

    def check(self) -> None:
        rc = self.poll()
        if rc is None:
            raise RuntimeError("video encoder did not finish")
        self._release()
        if rc != 0 or not os.path.isfile(self.settings.path):
            raise RuntimeError("Blender video encode failed: %s" % (self.error_text.strip()[-800:] or "exit %s" % rc))
        shutil.rmtree(self.dir, ignore_errors=True)

    def abort(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=10)
            except Exception:
                pass
        self._release()
        shutil.rmtree(self.dir, ignore_errors=True)
        try:
            if os.path.exists(self.settings.path):
                os.remove(self.settings.path)
        except OSError:
            pass

    def _release(self) -> None:
        import bpy
        try:
            self._logf.close()
        except Exception:
            pass
        for coll, obj in ((bpy.data.images, self._img), (bpy.data.scenes, self._scene)):
            if obj is not None:
                try:
                    coll.remove(obj)
                except (ReferenceError, RuntimeError):
                    pass
        self._img = self._scene = None

    @property
    def error_text(self) -> str:
        try:
            with open(self._log, "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            return ""
        lines = [ln for ln in text.splitlines() if "ColorGD" in ln or "rror" in ln]
        return "\n".join(lines[-12:]) or text[-800:]


# -- add-on preferences of this backend -------------------------------------
def pref_properties() -> dict:
    return {}


def apply_prefs(prefs) -> None:
    pass


def draw_prefs(prefs, col) -> None:
    box = col.box()
    box.label(text="Video: %s" % version(), icon="CHECKMARK")
    box.label(text="SDR video (H.264, H.265, ProRes). HDR10 / HLG video needs the full edition from GitHub.")
