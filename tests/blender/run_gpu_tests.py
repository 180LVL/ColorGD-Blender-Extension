"""GPU <-> CPU parity tests.  Must run in Blender WITH a GPU context (not -b):

    blender --factory-startup --python tests/blender/run_gpu_tests.py

Writes tests/blender/gpu_report.json and quits.  Exit status is stored in the report.
"""
import json
import os
import sys
import time
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
REPORT = os.path.join(ROOT, "tests", "blender", "gpu_report.json")

# "pq": PQ output is extremely steep at black, where float32 rounding moves the code value by a few
# 10-bit steps (~1e-5 cd/m2). The 99.9th percentile limit stays as strict as "exact".
TOL = {"exact": (2e-3, 2e-3), "blur": (4e-3, 2e-3), "grain": (5e-2, 2e-3), "pq": (6e-3, 2e-3)}


def run():
    import numpy as np
    from colorgd.core import param_layout as pl
    from colorgd.core import color_pipeline as cp
    from colorgd.gpu.preview_engine import GPUGradingEngine
    from parity_cases import build_grade, cases, test_image

    eng = GPUGradingEngine()
    results = {"backend": "", "cases": [], "failed": 0}
    import gpu
    results["backend"] = "%s / %s" % (gpu.platform.backend_type_get(), gpu.platform.renderer_get())
    if not eng.ensure():
        results["error"] = eng.error
        results["failed"] = 1
        return results
    for size in ((480, 270), (333, 201)):
        w, h = size
        for name, params, curves, ctx_over, tol in cases():
            hdr = ctx_over.get("input_space") in ("LINEAR", "ACESCG") or ctx_over.get("working") == "LOG"
            src = test_image(w, h, hdr=hdr)
            if ctx_over.get("input_space") in ("SLOG3", "CLOG3", "VLOG", "LOGC3", "ACESCCT"):
                src = np.clip(src * 0.7 + 0.1, 0, 1).astype(np.float32)
            ctx = pl.PackContext(width=w, height=h, **ctx_over)
            pk = pl.pack_grade(build_grade(params, curves), ctx)
            t0 = time.perf_counter()
            ref = cp.render(src, pk, frame=5)
            t1 = time.perf_counter()
            out = eng.render_to_numpy(src, pk, frame=5)
            t2 = time.perf_counter()
            diff = np.abs(out - ref)
            finite = bool(np.isfinite(out).all() and np.isfinite(ref).all())
            mx, p999 = float(diff.max()), float(np.percentile(diff, 99.9))
            lim_max, lim_p = TOL[tol]
            ok = finite and mx <= lim_max and p999 <= lim_p
            results["cases"].append({"case": name, "size": "%dx%d" % size, "max": mx, "p99.9": p999, "mean": float(diff.mean()),
                                     "ok": ok, "cpu_ms": round((t1 - t0) * 1000, 1), "gpu_ms": round((t2 - t1) * 1000, 1),
                                     "warnings": pk.warnings})
            if not ok:
                results["failed"] += 1
    results["cases"].append(_false_color_case(eng))
    results["failed"] += 0 if results["cases"][-1]["ok"] else 1
    eng.free()
    return results


def _false_color_case(eng):
    """Viewer display shader with false colour == core.false_color.apply (numpy twin)."""
    import gpu
    import numpy as np
    from colorgd.core import color_math as cm
    from colorgd.core import false_color as fc
    from colorgd.gpu.texture_manager import np_to_texture, texture_to_np
    from gpu_extras.batch import batch_for_shader
    w, h = 512, 4
    v = np.linspace(-0.05, 1.1, w, dtype=np.float32)
    img = np.zeros((h, w, 4), np.float32)
    img[0, :, :3] = v[:, None]                                   # greys
    img[1, :, :3] = np.stack([v, v * 0.8, v * 0.6], -1)            # warm
    img[2, :, :3] = np.stack([v * 0.5, v * 0.9, v], -1)            # cool
    img[3, :, :3] = np.stack([v, v * 0.3, v * 0.9], -1)            # magenta
    img[..., 3] = 1.0
    tex = np_to_texture(img)
    sh = eng.shaders["display"]
    off = gpu.types.GPUOffScreen(w, h, format="RGBA32F")
    with off.bind():
        gpu.state.viewport_set(0, 0, w, h)
        sh.bind()
        sh.uniform_sampler("after", tex)
        sh.uniform_sampler("before", tex)
        for name, val in (("rect", (-1.0, -1.0, 1.0, 1.0)), ("uvr", (0.0, 0.0, 1.0, 1.0)), ("mode", (0.0, 0.5, 0.0, 1.0))):
            try:
                sh.uniform_float(name, val)
            except ValueError:
                pass
        batch_for_shader(sh, "TRI_STRIP", {"pos": [(0, 0), (1, 0), (0, 1), (1, 1)]}).draw(sh)
    got = texture_to_np(off.texture_color)[..., :3]
    off.free()
    want = cm.decode(np.clip(fc.apply(img[..., :3]), 0, 1), cm.TF_SRGB)  # the shader hands linear to the sRGB framebuffer
    bad = np.abs(got - want).max(axis=-1) > 2e-3
    frac = float(bad.mean())   # only pixels exactly on a band edge may round differently
    return {"case": "false_color_display", "size": "%dx%d" % (w, h), "max": float(np.abs(got - want).max()),
            "mismatch_fraction": frac, "ok": frac < 0.01}


def main():
    try:
        res = run()
    except Exception:
        res = {"error": traceback.format_exc(), "failed": 1}
    with open(REPORT, "w") as fh:
        json.dump(res, fh, indent=1)
    print("GPU PARITY:", "FAILED %s" % res.get("failed") if res.get("failed") else "ALL PASSED")
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(main, first_interval=0.5)
