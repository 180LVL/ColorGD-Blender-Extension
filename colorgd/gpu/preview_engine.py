"""GPU grading engine (shader passes) and the viewer-level preview engine.

``GPUGradingEngine.render`` runs the exact pass structure of
``core.color_pipeline.render`` with GLSL twins of every function.  It works
both inside region draw callbacks (live preview) and in timers / operators
(GPU export, parity tests), restoring the previous viewport and blend state.
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

import numpy as np

from ..core import color_pipeline as cpu
from ..core.param_layout import BLUR_KINDS, PackedGrade
from ..utils.logging import get_logger
from .texture_manager import OffscreenPool, np_to_texture, texture_to_np

log = get_logger(__name__)
F32 = np.float32


class GPUGradingEngine:
    def __init__(self):
        self.shaders: Optional[dict] = None
        self.error: str = ""
        self.pool = OffscreenPool()
        self._batches: Dict[str, object] = {}
        self._pk_tex: Dict[str, dict] = {}
        self._dummy = None
        self._unpack = None
        self._packed_ok: Optional[bool] = None

    # -- setup ---------------------------------------------------------------
    def ensure(self) -> bool:
        if self.shaders is not None:
            return True
        if self.error:
            return False
        try:
            from .grading_shader import build_shaders
            self.shaders = build_shaders()
            self._dummy = np_to_texture(np.zeros((1, 1, 4), F32))
            return True
        except Exception as exc:
            self.error = "GPU shader compilation failed: %s" % exc
            log.error(self.error)
            self.shaders = None
            return False

    @property
    def available(self) -> bool:
        return self.ensure()

    def _batch(self, name: str):
        b = self._batches.get(name)
        if b is None:
            from gpu_extras.batch import batch_for_shader
            b = batch_for_shader(self.shaders[name], "TRI_STRIP", {"pos": [(0, 0), (1, 0), (0, 1), (1, 1)]})
            self._batches[name] = b
        return b

    def free(self) -> None:
        self.pool.free_all()
        self._pk_tex.clear()
        self._batches.clear()
        self.shaders = None
        self._dummy = None
        self._unpack = None
        self._packed_ok = None

    # -- packed 8-bit upload -------------------------------------------------------
    def _unpack_to(self, raw: np.ndarray, name: str):
        """uint8 RGBA (H, W, 4) -> RGBA32F texture (pool offscreen ``name``)."""
        import gpu
        h, w = raw.shape[:2]
        flat = np.ascontiguousarray(raw).view(np.float32).reshape(-1)
        packed = gpu.types.GPUTexture((w, h), format="R32F", data=gpu.types.Buffer("FLOAT", flat.size, flat))
        off = self.pool.get(name, w, h)
        vp = gpu.state.viewport_get()
        blend = gpu.state.blend_get()
        depth = gpu.state.depth_test_get()
        gpu.state.blend_set("NONE")
        gpu.state.depth_test_set("NONE")  # region draw callbacks may leave a depth test on
        gpu.state.scissor_test_set(False)
        try:
            with off.bind():
                # inside a region draw callback the region's viewport stays set:
                # cover the offscreen exactly (gl_FragCoord addresses the texels)
                gpu.state.viewport_set(0, 0, w, h)
                self._unpack.bind()
                self._unpack.uniform_sampler("packtex", packed)
                if "unpack8" not in self._batches:
                    from gpu_extras.batch import batch_for_shader
                    self._batches["unpack8"] = batch_for_shader(self._unpack, "TRI_STRIP",
                                                                {"pos": [(0, 0), (1, 0), (0, 1), (1, 1)]})
                self._batches["unpack8"].draw(self._unpack)
        finally:
            gpu.state.blend_set(blend)
            gpu.state.depth_test_set(depth)
            gpu.state.viewport_set(*vp)
        return off.texture_color

    def packed_ok(self) -> bool:
        """Compile the unpack shader and verify, once, that a packed upload
        round-trips every byte value exactly on this GPU / driver / backend."""
        if self._packed_ok is not None:
            return self._packed_ok
        self._packed_ok = False
        if not self.ensure():
            return False
        try:
            from .grading_shader import build_unpack_shader
            from ..media.video_io import PACK_ALPHA
            self._unpack = build_unpack_shader()
            v = np.arange(256, dtype=np.uint8)
            test = np.empty((3, 256, 4), np.uint8)
            for c in range(3):
                test[c, :, :3] = (255 - v)[:, None]
                test[c, :, c] = v
            test[..., 3] = PACK_ALPHA
            got = texture_to_np(self._unpack_to(test, "U_test"))
            self.pool.free_prefix("U_test")
            want = test[..., :3].astype(np.float32) / 255.0
            err = float(np.abs(got[..., :3] - want).max())
            self._packed_ok = err < 1e-6 and bool(np.all(got[..., 3] == 1.0))
            log.info("packed 8-bit upload %s (max error %.2g)", "enabled" if self._packed_ok else "disabled", err)
        except Exception as exc:  # noqa: BLE001 - fall back to the float upload
            log.info("packed 8-bit upload unavailable: %s", exc)
            self._packed_ok = False
        return self._packed_ok

    def upload_packed(self, raw: np.ndarray):
        return self._unpack_to(raw, "U_src")

    # -- packed grade textures ---------------------------------------------------
    def _textures(self, pk: PackedGrade) -> dict:
        t = self._pk_tex.get(pk.key)
        if t is not None:
            return t
        if len(self._pk_tex) > 6:
            self._pk_tex.clear()
        t = {
            "params": np_to_texture(pk.params.reshape(1, -1, 4)),
            "curves": np_to_texture(pk.curve_tex),
            "hues": np_to_texture(pk.hue_tex),
            "lut": np_to_texture(pk.lut_tex),
        }
        for kind, plan in pk.blurs.items():
            k = np.zeros((1, len(plan.weights), 4), F32)
            k[0, :, 0] = plan.weights
            t["kern_" + kind] = np_to_texture(k)
        self._pk_tex[pk.key] = t
        return t

    # -- pass helpers ---------------------------------------------------------------
    def _run(self, off, name: str, samplers: dict, push: dict) -> None:
        sh = self.shaders[name]
        with off.bind():
            sh.bind()
            for k, v in push.items():
                try:
                    sh.uniform_float(k, v)
                except ValueError:
                    pass  # uniform optimised out by the GLSL compiler
            for k, tex in samplers.items():
                sh.uniform_sampler(k, tex)
            self._batch(name).draw(sh)

    def _blur(self, src_tex, plan, tag: str, tex: dict):
        d = self.pool.get(tag + "_d", plan.small_w, plan.small_h)
        th = plan.threshold
        self._run(d, "down", {"src": src_tex}, {"dp": (float(plan.factor), float(th or 0.0), 1.0 if th is not None else 0.0, 0.0)})
        hpass = self.pool.get(tag + "_h", plan.small_w, plan.small_h)
        self._run(hpass, "gauss", {"src": d.texture_color, "kern": tex["kern_" + plan.kind]},
                  {"gp": (1.0, 0.0, float(plan.radius), 0.0)})
        vpass = self.pool.get(tag + "_v", plan.small_w, plan.small_h)
        self._run(vpass, "gauss", {"src": hpass.texture_color, "kern": tex["kern_" + plan.kind]},
                  {"gp": (0.0, 1.0, float(plan.radius), 0.0)})
        return vpass.texture_color

    def render(self, src_tex, pk: PackedGrade, frame: int = 0, role: str = "after"):
        """Run all passes. Returns the output GPUTexture (owned by the pool, valid until the next render of ``role``)."""
        import gpu
        if not self.ensure():
            raise RuntimeError(self.error)
        w, h = pk.width, pk.height
        tex = self._textures(pk)
        vp = gpu.state.viewport_get()
        blend = gpu.state.blend_get()
        depth = gpu.state.depth_test_get()
        try:
            sc = gpu.state.scissor_get()
        except AttributeError:
            sc = None
        gpu.state.blend_set("NONE")
        gpu.state.depth_test_set("NONE")
        # region draw callbacks run with a scissor rectangle: it must not clip the offscreen passes
        gpu.state.scissor_test_set(False)
        try:
            info = (float(w), float(h), float(frame if pk.grain_animated else 0), 0.0)
            a = self.pool.get("A", w, h)
            self._run(a, "pass_a", {"src": src_tex, "params": tex["params"], "curves": tex["curves"], "hues": tex["hues"]},
                      {"info": info})
            mtex = self._dummy
            if "qual" in pk.blurs:
                mtex = self._blur(a.texture_color, pk.blurs["qual"], "bq", tex)
            b = self.pool.get("B", w, h)
            self._run(b, "pass_b", {"atex": a.texture_color, "mtex": mtex, "params": tex["params"], "lut": tex["lut"]},
                      {"info": info})
            blurred = {}
            for kind in BLUR_KINDS:
                if kind != "qual" and kind in pk.blurs:
                    blurred[kind] = self._blur(b.texture_color, pk.blurs[kind], "b" + kind, tex)
            c = self.pool.get("C_" + role, w, h)
            samp = {"btex": b.texture_color, "params": tex["params"]}
            for kind in ("sharp", "soft", "detail", "glow", "hal", "bloom", "nr", "beauty"):
                samp["bl_" + kind] = blurred.get(kind, self._dummy)
            self._run(c, "pass_c", samp, {"info": info})
            return c.texture_color
        finally:
            gpu.state.blend_set(blend)
            gpu.state.depth_test_set(depth)
            gpu.state.viewport_set(*vp)
            if sc is not None:
                gpu.state.scissor_set(*sc)

    def render_to_numpy(self, src: np.ndarray, pk: PackedGrade, frame: int = 0) -> np.ndarray:
        src_tex = np_to_texture(src)
        out = self.render(src_tex, pk, frame, role="readback")
        arr = texture_to_np(out)[..., :3].copy()
        self.pool.free_prefix("C_readback")
        return arr


class PreviewEngine:
    """Viewer state: source texture, graded / reference textures, GPU or CPU mode."""

    def __init__(self):
        self.gpu = GPUGradingEngine()
        self.src_key = None
        self._src_raw: Optional[np.ndarray] = None   # as given (float, or raw integer video RGBA)
        self._src_float: Optional[np.ndarray] = None  # lazily converted RGB for the CPU side
        self._upload_buf: Optional[np.ndarray] = None  # reused float32 RGBA staging buffer
        self._packed_scheduled = False
        self.src_tex = None
        self.after_key = None
        self.before_key = None
        self.after_tex = None
        self.before_tex = None
        self.use_gpu = True
        self.mode_label = "GPU"
        self.last_ms = 0.0
        self._cpu_pending = None
        self._cpu_results: Dict[str, Tuple[str, np.ndarray]] = {}

    def free(self) -> None:
        self.gpu.free()
        self.src_tex = self.after_tex = self.before_tex = None
        self.src_key = self.after_key = self.before_key = None
        self._src_raw = self._src_float = self._upload_buf = None
        self._packed_scheduled = False
        self._cpu_results.clear()

    def _packed_ready(self) -> bool:
        """Packed upload verified? The check renders and reads back, which must
        not happen inside a region draw callback: it is scheduled on a timer and
        the float path is used until it has run."""
        ok = self.gpu._packed_ok
        if ok is None and not self._packed_scheduled:
            self._packed_scheduled = True
            try:
                import bpy

                def check():
                    self.gpu.packed_ok()
                    self.src_key = None  # re-upload the current frame through the verified path
                    return None
                bpy.app.timers.register(check, first_interval=0.0)
            except Exception:  # noqa: BLE001 - no bpy (tests): stay on the float path
                pass
        return bool(ok)

    @property
    def src_np(self) -> Optional[np.ndarray]:
        """Source pixels as float32 RGB (eyedroppers, thumbnails, CPU fallback)."""
        if self._src_float is None and self._src_raw is not None:
            from ..utils.imageops import to_float
            a = self._src_raw
            if a.ndim == 3 and a.shape[2] == 4:
                a = a[..., :3]
            self._src_float = to_float(a)
        return self._src_float

    def set_source(self, key, arr: Optional[np.ndarray]) -> None:
        if key == self.src_key:
            return
        self.src_key = key
        self._src_raw, self._src_float = arr, None
        if arr is None:
            self.src_tex = None
        elif arr.dtype == np.uint8 and arr.ndim == 3 and arr.shape[2] == 4 and self.gpu_ok() \
                and self._packed_ready():
            # raw 8-bit video frame: uploaded as is, unpacked on the GPU
            self.src_tex = self.gpu.upload_packed(arr)
        elif arr.dtype.kind != "f" and arr.ndim == 3 and arr.shape[2] == 4:
            # raw video frame: convert into one reused staging buffer (a fresh
            # 20+ MB allocation per frame costs more than the conversion itself)
            from ..utils.imageops import to_float
            if self._upload_buf is None or self._upload_buf.shape != arr.shape:
                self._upload_buf = np.empty(arr.shape, np.float32)
            self.src_tex = np_to_texture(to_float(arr, self._upload_buf))
        else:
            self.src_tex = np_to_texture(arr)
        self.after_key = self.before_key = None

    def gpu_ok(self) -> bool:
        return self.use_gpu and self.gpu.ensure()

    def update(self, pk_after: PackedGrade, pk_before: Optional[PackedGrade], frame: int, jobs=None, redraw=None):
        """Make sure graded textures match the packed grades. Returns (after_tex, before_tex)."""
        import time
        if self.src_tex is None:
            return None, None
        if self.gpu_ok():
            self.mode_label = "GPU"
            t0 = time.perf_counter()
            key_a = (self.src_key, pk_after.key, frame)
            if key_a != self.after_key:
                self.after_tex = self.gpu.render(self.src_tex, pk_after, frame, "after")
                self.after_key = key_a
                self.last_ms = (time.perf_counter() - t0) * 1000.0
            if pk_before is not None:
                key_b = (self.src_key, pk_before.key, frame)
                if key_b != self.before_key:
                    self.before_tex = self.gpu.render(self.src_tex, pk_before, frame, "before")
                    self.before_key = key_b
            return self.after_tex, (self.before_tex if pk_before is not None else None)
        # ---- CPU fallback: graded as a background job (utils.jobs), uploaded on the main thread
        self.mode_label = "CPU"
        for role, pk in (("after", pk_after), ("before", pk_before)):
            if pk is None:
                continue
            want = (self.src_key, pk.key, frame)
            cur_key = self.after_key if role == "after" else self.before_key
            if want == cur_key:
                continue
            done = self._cpu_results.pop(role, None)
            if done is not None and done[0] == want:
                tex = np_to_texture(done[1])
                if role == "after":
                    self.after_tex, self.after_key = tex, want
                else:
                    self.before_tex, self.before_key = tex, want
                continue
            if jobs is not None:
                src = self.src_np

                def work(src=src, pk=pk, want=want, frame=frame):
                    t0 = time.perf_counter()
                    out = cpu.render(src, pk, frame)
                    self.last_ms = (time.perf_counter() - t0) * 1000.0
                    return want, out

                def done_cb(res, role=role):
                    self._cpu_results[role] = res
                    if redraw:
                        redraw()

                jobs.submit("cpu_preview_" + role, work, done_cb)
        return self.after_tex, (self.before_tex if pk_before is not None else None)
