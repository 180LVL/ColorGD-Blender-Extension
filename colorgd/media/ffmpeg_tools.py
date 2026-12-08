"""FFmpeg / FFprobe integration (external executables, streamed through pipes).

Blender ships FFmpeg *libraries* but not the command line tools.  ColorGD uses
the ``ffmpeg`` / ``ffprobe`` executables for video decode and encode so whole
videos are never loaded into RAM: frames are streamed through pipes.

Nothing in this module touches ``bpy``; it is safe to use from worker threads.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from fractions import Fraction
from typing import List, Optional

import numpy as np

from ..utils.logging import get_logger

log = get_logger(__name__)

VIDEO_EXTENSIONS = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".mxf", ".mpg", ".mpeg", ".wmv", ".flv", ".mts", ".m2ts", ".ts")

INSTALL_HELP = (
    "FFmpeg was not found. Video import/export needs the ffmpeg and ffprobe executables.\n"
    "Windows: download a build from https://www.gyan.dev/ffmpeg/builds/ (or 'winget install ffmpeg'), "
    "unzip it and set the folder containing ffmpeg.exe in ColorGD Preferences > FFmpeg Path.\n"
    "macOS: 'brew install ffmpeg'.  Linux: install the 'ffmpeg' package of your distribution."
)

_custom_dir: str = ""
_lock = threading.Lock()


def set_custom_dir(path: str) -> None:
    global _custom_dir
    _custom_dir = path or ""


def _creationflags() -> int:
    return 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def _find(name: str) -> Optional[str]:
    exe = name + (".exe" if sys.platform == "win32" else "")
    candidates = []
    if _custom_dir:
        d = os.path.expanduser(_custom_dir)
        if os.path.isfile(d) and os.path.basename(d).lower().startswith(name):
            d = os.path.dirname(d)
        candidates += [os.path.join(d, exe), os.path.join(d, "bin", exe)]
    found = shutil.which(name)
    if found:
        candidates.append(found)
    if sys.platform == "win32":
        candidates += [r"C:\ffmpeg\bin\%s" % exe, r"C:\Program Files\ffmpeg\bin\%s" % exe]
    else:
        candidates += ["/usr/local/bin/" + name, "/opt/homebrew/bin/" + name, "/usr/bin/" + name]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def ffmpeg_path() -> Optional[str]:
    return _find("ffmpeg")


def ffprobe_path() -> Optional[str]:
    return _find("ffprobe")


def available() -> bool:
    return bool(ffmpeg_path() and ffprobe_path())


def version() -> str:
    exe = ffmpeg_path()
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-hide_banner", "-version"], capture_output=True, text=True, timeout=10,
                             creationflags=_creationflags())
        return out.stdout.splitlines()[0] if out.stdout else ""
    except Exception:
        return ""


def encoders() -> List[str]:
    exe = ffmpeg_path()
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15,
                             creationflags=_creationflags())
        names = []
        for line in out.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
                names.append(parts[1])
        return names
    except Exception:
        return []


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
        if cs in ("bt470bg", "smpte170m", "bt601"):
            return "bt601"
        if cs == "bt709":
            return "bt709"
        # untagged: HD by width or height, like mpv / VLC / browsers (1280x534 scope is HD, not SD)
        return "bt709" if (self.width >= 1280 or self.height > 576) else "bt601"

    @property
    def full_range(self) -> bool:
        return (self.color_range or "").lower() in ("pc", "jpeg", "full")


def probe(path: str) -> VideoInfo:
    exe = ffprobe_path()
    if not exe:
        raise RuntimeError(INSTALL_HELP)
    cmd = [exe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, creationflags=_creationflags())
    if res.returncode != 0:
        raise RuntimeError("ffprobe failed: %s" % (res.stderr.strip() or "unknown error"))
    data = json.loads(res.stdout or "{}")
    info = VideoInfo(path)
    vstreams = [s for s in data.get("streams", []) if s.get("codec_type") == "video" and
                not s.get("disposition", {}).get("attached_pic")]
    if not vstreams:
        raise RuntimeError("No video stream found in %s" % os.path.basename(path))
    v = vstreams[0]
    info.width = int(v.get("width", 0))
    info.height = int(v.get("height", 0))
    rate = v.get("avg_frame_rate") or v.get("r_frame_rate") or "24/1"
    try:
        fr = Fraction(rate)
        if fr <= 0:
            fr = Fraction(v.get("r_frame_rate", "24/1"))
    except (ValueError, ZeroDivisionError):
        fr = Fraction(24, 1)
    if fr <= 0:
        fr = Fraction(24, 1)
    info.fps = float(fr)
    info.fps_text = "%d/%d" % (fr.numerator, fr.denominator)
    dur = v.get("duration") or data.get("format", {}).get("duration") or 0
    info.duration = float(dur or 0)
    nb = v.get("nb_frames")
    info.frame_count = int(nb) if nb and str(nb).isdigit() and int(nb) > 0 else max(1, int(round(info.duration * info.fps)))
    info.codec = v.get("codec_name", "")
    info.pix_fmt = v.get("pix_fmt", "")
    info.bit_depth = int(v.get("bits_per_raw_sample") or (10 if "10" in info.pix_fmt else 12 if "12" in info.pix_fmt else 8))
    info.color_space = v.get("color_space", "")
    info.color_range = v.get("color_range", "")
    info.color_transfer = v.get("color_transfer", "")
    info.color_primaries = v.get("color_primaries", "")
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            info.rotation = int(sd["rotation"])
    a = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    info.has_audio = bool(a)
    info.audio_codec = a[0].get("codec_name", "") if a else ""
    return info


def _scale_filter(info: VideoInfo, width: int, height: int) -> str:
    rng = "full" if info.full_range else "limited"
    return "scale=%d:%d:flags=bicubic+accurate_rnd:in_color_matrix=%s:in_range=%s:out_range=full" % (width, height, info.matrix, rng)


PIPE_BUFFER = 8 << 20
PACK_ALPHA = 64  # see FrameReader.read (raw 8-bit frames)


def _popen_reader(cmd, frame_bytes: int):
    """Start ffmpeg with its stdout on a pipe; returns (process, readable file).

    On Windows the default anonymous pipe buffer is small, which caps raw video
    throughput (about 110 fps at 1600x900 RGBA); a pipe with a large buffer
    makes it 1.7x faster."""
    if sys.platform == "win32":
        try:
            import _winapi
            import msvcrt
            r, w = _winapi.CreatePipe(None, PIPE_BUFFER)
            rfd = msvcrt.open_osfhandle(r, os.O_RDONLY)
            wfd = msvcrt.open_osfhandle(w, 0)
            try:
                proc = subprocess.Popen(cmd, stdout=wfd, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                        creationflags=_creationflags())
            except Exception:
                os.close(rfd)
                raise
            finally:
                os.close(wfd)  # the child has its own (inherited) copy
            return proc, open(rfd, "rb", buffering=0)
        except (ImportError, OSError, AttributeError):
            pass
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            bufsize=frame_bytes * 2, creationflags=_creationflags())
    return proc, proc.stdout


class FrameReader:
    """Sequential decoder: streams RGB frames from ``start_frame`` through a pipe."""

    def __init__(self, info: VideoInfo, start_frame: int, width: int, height: int, high_precision: bool = True,
                 rgba: bool = False, raw: bool = False, crop=None):
        """``rgba=True``: frames come out as (H, W, 4), bottom row first (flipped by
        ffmpeg).  ``raw=True`` (preview cache, implies rgba): ``read`` returns the
        decoded uint8 / uint16 values without conversion - converting into a new
        float array costs more than decoding, so it is done only for the frame
        actually shown."""
        rgba = rgba or raw
        self.raw = bool(raw)
        exe = ffmpeg_path()
        if not exe:
            raise RuntimeError(INSTALL_HELP)
        self.info = info
        self.width, self.height = int(width), int(height)
        self.rgba = bool(rgba)
        self.channels = 4 if rgba else 3
        if rgba:
            self.pix_fmt = "rgba64le" if high_precision else "rgba"
        else:
            self.pix_fmt = "rgb48le" if high_precision else "rgb24"
        self.bpc = 2 if high_precision else 1
        self.frame_bytes = self.width * self.height * self.channels * self.bpc
        self.next_index = int(start_frame)
        t = max(0.0, start_frame / info.fps)
        cmd = [exe, "-hide_banner", "-loglevel", "error", "-nostdin"]
        if t > 0:
            cmd += ["-ss", "%.6f" % t]
        cmd += ["-i", info.path, "-map", "0:v:0", "-an", "-sn",
                "-vf", (("crop=%d:%d:%d:%d," % (crop[2], crop[3], crop[0], crop[1])) if crop else "")
                + _scale_filter(info, self.width, self.height) + (",vflip" if rgba else ""),
                "-f", "rawvideo", "-pix_fmt", self.pix_fmt, "-"]
        self.proc, self._out = _popen_reader(cmd, self.frame_bytes)
        self._buf = bytearray(self.frame_bytes)

    def _fill(self, view=None) -> bool:
        out = self._out
        if self.proc is None or out is None:
            return False
        if view is None:
            view = memoryview(self._buf)
        got = 0
        try:
            while got < self.frame_bytes:
                n = out.readinto(view[got:])
                if not n:
                    return False
                got += n
        except (OSError, ValueError):  # closed while reading
            return False
        return True

    def read(self) -> Optional[np.ndarray]:
        """Next frame as float32 in [0, 1], bottom row first; ``None`` at end of stream.
        (H, W, 3), or (H, W, 4) for an ``rgba`` reader; integers for a ``raw`` one."""
        if self.raw:
            dtype = np.uint16 if self.bpc == 2 else np.uint8
            out = np.empty((self.height, self.width, 4), dtype)
            if not self._fill(memoryview(out).cast("B")):
                return None
            if self.bpc == 1:
                # the GPU upload reinterprets each RGBA pixel as one float32; a
                # constant alpha byte of 64 makes every pixel a normal finite float
                # (no NaN / Inf / denormal that a driver could alter)
                out[..., 3] = PACK_ALPHA
            self.next_index += 1
            return out
        if not self._fill():
            return None
        buf = self._buf
        dtype = np.uint16 if self.bpc == 2 else np.uint8
        arr = np.frombuffer(buf, dtype=dtype).reshape(self.height, self.width, self.channels)
        scale = np.float32(1.0 / (65535.0 if self.bpc == 2 else 255.0))
        self.next_index += 1
        if self.rgba:  # already bottom row first: one conversion pass
            out = np.empty(arr.shape, np.float32)
            np.multiply(arr, scale, out=out)
            return out
        return np.ascontiguousarray(arr[::-1].astype(np.float32) * scale)

    def skip(self) -> bool:
        """Read past the next frame without converting it. False at end of stream."""
        if not self._fill():
            return False
        self.next_index += 1
        return True

    def close(self) -> None:
        p, self.proc = self.proc, None
        out, self._out = getattr(self, "_out", None), None
        if p is None:
            return
        try:
            if out is not None:
                out.close()
            p.kill()
            p.wait(timeout=5)
        except Exception:
            pass

    def __del__(self):
        self.close()


def grab_frame(info: VideoInfo, index: int, width: int, height: int, high_precision: bool = False) -> Optional[np.ndarray]:
    reader = FrameReader(info, index, width, height, high_precision)
    try:
        return reader.read()
    finally:
        reader.close()


VIDEO_CODECS = {
    # key: (label, ffmpeg encoder, containers, pixel formats by bit depth, extra args)
    "H264": ("H.264 (AVC)", "libx264", ("MP4", "MOV"), {8: "yuv420p", 10: "yuv420p10le"}, ["-preset", "medium"]),
    "H265": ("H.265 (HEVC)", "libx265", ("MP4", "MOV"), {8: "yuv420p", 10: "yuv420p10le"}, ["-preset", "medium", "-tag:v", "hvc1"]),
    "PRORES": ("Apple ProRes 422 HQ", "prores_ks", ("MOV",), {10: "yuv422p10le"}, ["-profile:v", "3", "-vendor", "apl0"]),
    "PRORES4444": ("Apple ProRes 4444", "prores_ks", ("MOV",), {10: "yuv444p10le"}, ["-profile:v", "4", "-vendor", "apl0"]),
    "DNXHR": ("Avid DNxHR HQ", "dnxhd", ("MOV",), {8: "yuv422p"}, ["-profile:v", "dnxhr_hq"]),
}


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
    output_fps: str = ""  # empty = same as input
    audio_source: str = ""
    audio_mode: str = "AAC"  # AAC | COPY | PCM | NONE
    audio_bitrate_k: int = 320
    audio_start: float = 0.0
    audio_duration: float = 0.0
    color_tag: str = "bt709"          # colour matrix used for RGB -> YUV
    color_primaries: str = ""          # empty = same as color_tag
    color_trc: str = ""                # empty = same as color_tag
    hdr: bool = False                  # Rec.2100 PQ / HLG output (needs 10 bit)
    # HDR10 static metadata (PQ + H.265 only): ST 2086 x265 string and CTA-861.3 levels
    pad_to: tuple = ()                 # (W, H, x, y): black bars around the graded picture (Fit framing)
    master_display: str = ""
    max_cll: int = -1                  # -1 = not written
    max_fall: int = -1


# output space -> (YUV matrix, primaries, transfer) as ffmpeg names
COLOR_TAGS = {
    "SRGB": ("bt709", "bt709", "iec61966-2-1"),
    "REC709": ("bt709", "bt709", "bt709"),
    "GAMMA22": ("bt709", "bt709", "gamma22"),
    "DISPLAY_P3": ("bt709", "smpte432", "iec61966-2-1"),
    "REC2020": ("bt2020nc", "bt2020", "bt2020-10"),
    "REC2100_PQ": ("bt2020nc", "bt2020", "smpte2084"),
    "REC2100_HLG": ("bt2020nc", "bt2020", "arib-std-b67"),
    "LINEAR": ("bt709", "bt709", "linear"),
}


# transfer names the setparams filter spells differently from the -color_trc option
_SETPARAMS_TRC = {"gamma22": "bt470m", "gamma28": "bt470bg"}


def color_tags(output_space: str):
    """ffmpeg colour tags for an output space; ``None`` when video cannot carry it."""
    return COLOR_TAGS.get(output_space)


def build_encode_command(s: EncodeSettings) -> List[str]:
    exe = ffmpeg_path()
    if not exe:
        raise RuntimeError(INSTALL_HELP)
    label, enc, _containers, fmts, extra = VIDEO_CODECS[s.codec]
    depth = s.bit_depth if s.bit_depth in fmts else sorted(fmts)[0]
    pix = fmts[depth]
    cmd = [exe, "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", "%dx%d" % (s.width, s.height), "-r", s.fps_text, "-i", "-"]
    use_audio = bool(s.audio_source) and s.audio_mode != "NONE"
    if use_audio:
        if s.audio_start > 0:
            cmd += ["-ss", "%.6f" % s.audio_start]
        if s.audio_duration > 0:
            cmd += ["-t", "%.6f" % s.audio_duration]
        cmd += ["-i", s.audio_source]
    cmd += ["-map", "0:v:0"]
    if use_audio:
        cmd += ["-map", "1:a:0?"]
    if s.hdr and depth < 10:
        raise RuntimeError("HDR (PQ / HLG) video needs a 10-bit codec")
    swmatrix = "bt2020" if s.color_tag.startswith("bt2020") else s.color_tag
    pad = ("pad=%d:%d:%d:%d:color=black," % tuple(s.pad_to)) if s.pad_to else ""
    prim, trc = s.color_primaries or s.color_tag, s.color_trc or s.color_tag
    # the encoders take the colour description from the frames: without setparams only the
    # matrix (set by scale) reaches the file and primaries / transfer stay "unknown"
    tag = "setparams=colorspace=%s:color_primaries=%s:color_trc=%s:range=tv" % (
        s.color_tag, prim, _SETPARAMS_TRC.get(trc, trc))
    cmd += ["-vf", pad + "scale=out_color_matrix=%s:out_range=tv:flags=accurate_rnd,format=%s,%s" % (swmatrix, pix, tag),
            "-c:v", enc] + list(extra)
    if s.codec in ("H264", "H265"):
        if s.rate_mode == "CRF":
            cmd += ["-crf", str(int(s.crf))]
        else:
            br = "%dk" % int(s.bitrate_mbps * 1000)
            cmd += ["-b:v", br, "-maxrate", br, "-bufsize", "%dk" % int(s.bitrate_mbps * 2000)]
    cmd += ["-colorspace", s.color_tag, "-color_primaries", prim, "-color_trc", trc, "-color_range", "tv"]
    if s.hdr and s.codec == "H265":
        # write the HDR signalling into the HEVC VUI as well (HDR10 / HLG players read it there)
        params = "colorprim=%s:transfer=%s:colormatrix=%s:repeat-headers=1" % (prim, trc, s.color_tag)
        if trc == "smpte2084":
            from ..core.hdr_metadata import x265_hdr10_params
            params += ":hdr10=1"
            meta = x265_hdr10_params(s.master_display,
                                     s.max_cll if s.max_cll >= 0 else None, s.max_fall if s.max_fall >= 0 else None)
            if meta:
                params += ":" + meta
        cmd += ["-x265-params", params]
    if s.output_fps:
        cmd += ["-r", s.output_fps]
    if use_audio:
        if s.audio_mode == "COPY":
            cmd += ["-c:a", "copy"]
        elif s.audio_mode == "PCM":
            cmd += ["-c:a", "pcm_s24le"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "%dk" % int(s.audio_bitrate_k)]
        cmd += ["-shortest"]
    if s.path.lower().endswith((".mp4", ".m4v", ".mov")):
        cmd += ["-movflags", "+faststart"]
    cmd.append(s.path)
    return cmd


class FrameWriter:
    """Encoder: receives float RGB frames (bottom row first) through stdin."""

    def __init__(self, settings: EncodeSettings):
        self.settings = settings
        self.cmd = build_encode_command(settings)
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     creationflags=_creationflags())
        self._err: List[bytes] = []
        self._t = threading.Thread(target=self._drain, daemon=True)
        self._t.start()

    def _drain(self):
        try:
            for line in self.proc.stderr:
                self._err.append(line)
        except Exception:
            pass

    def write(self, rgb: np.ndarray) -> None:
        data = np.clip(rgb[::-1], 0.0, 1.0)
        data = (data * 65535.0 + 0.5).astype("<u2")
        self.proc.stdin.write(data.tobytes())

    def finish(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        rc = self.proc.wait()
        self._t.join(timeout=5)
        if rc != 0:
            raise RuntimeError("ffmpeg encode failed: %s" % b"".join(self._err).decode("utf-8", "replace").strip()[-800:])

    def abort(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:
            pass
        try:
            if os.path.exists(self.settings.path):
                os.remove(self.settings.path)
        except OSError:
            pass

    @property
    def error_text(self) -> str:
        return b"".join(self._err).decode("utf-8", "replace")
