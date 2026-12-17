"""Background (no UI) Blender tests: image / video round trips and the render hook.

    blender --background --factory-startup --python tests/blender/background_io_test.py

Tests the ``colorgd`` package of this repository (full edition), or the one in
the folder ``COLORGD_PKG_ROOT`` names (e.g. the Blender Extensions edition
unpacked from its ZIP); steps that need the other edition are skipped.
Writes tests/blender/background_report.json and exits non-zero on failure.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
if os.environ.get("COLORGD_PKG_ROOT"):
    sys.path.insert(0, os.environ["COLORGD_PKG_ROOT"])
sys.path.insert(0, os.path.join(ROOT, "tests"))

import bpy  # noqa: E402
import numpy as np  # noqa: E402

import colorgd  # noqa: E402

OUT = tempfile.mkdtemp(prefix="colorgd_bg_")
EXAMPLES = os.path.join(ROOT, "examples", "media")
report = {}


def step(name, full_only=False, skip=None):
    def deco(fn):
        why = "full edition only" if full_only and STORE else skip
        if why:
            report[name] = "skipped: " + why
            print("SKIP", name, why)
            return fn
        try:
            res = fn()
            report[name] = True if res is None else res
            print("PASS", name, "" if res is None else res)
        except Exception as exc:  # noqa: BLE001
            report[name] = False
            report[name + "_error"] = "%s: %s" % (type(exc).__name__, exc)
            traceback.print_exc()
            print("FAIL", name)
        return fn
    return deco


colorgd.register()
from colorgd.edition import STORE  # noqa: E402
print("ColorGD edition:", "Blender Extensions" if STORE else "full", "from", os.path.dirname(colorgd.__file__))
from colorgd import grading  # noqa: E402
from colorgd.core import grade_schema as gs  # noqa: E402
from colorgd.core.param_layout import PackContext, pack_grade  # noqa: E402
from colorgd.media import video_io as ff  # noqa: E402
from colorgd.media.export_manager import VideoExportJob, export_image  # noqa: E402
from colorgd.media.image_io import read_image  # noqa: E402
from colorgd.media.media_manager import create_source  # noqa: E402
from colorgd.utils.file_utils import ensure_not_source  # noqa: E402

import parity_cases as pc  # noqa: E402


@step("image_roundtrip_formats")
def _():
    img = np.clip(pc.test_image(160, 90), 0, 1)
    pk = pack_grade(gs.default_grade(), PackContext(width=160, height=90))
    errs = {}
    for fmt, bits, tol in (("PNG", 8, 1 / 255 + 1e-3), ("PNG", 16, 2e-4), ("TIFF", 16, 2e-4), ("TIFF", 8, 1 / 255 + 1e-3),
                           ("JPEG", 8, 0.12), ("OPEN_EXR", 32, 1e-5)):
        p = export_image(img, pk, os.path.join(OUT, "rt_%s_%d" % (fmt, bits)), fmt, bits)
        back, info = read_image(p)
        err = float(np.abs(back[..., :3] - img).max()) if fmt != "JPEG" else float(np.abs(back[..., :3] - img).mean())
        errs["%s%d" % (fmt, bits)] = round(err, 6)
        assert err <= tol, (fmt, bits, err)
        assert info["is_float"] == (fmt == "OPEN_EXR"), (fmt, info)
    return errs


@step("export_never_overwrites_source")
def _():
    src = os.path.join(OUT, "src.png")
    shutil.copy(os.path.join(EXAMPLES, "colorgd_test_scene.png"), src)
    try:
        ensure_not_source(src, src)
    except Exception:
        return True
    raise AssertionError("writing onto the source was allowed")


@step("example_image_opens_as_srgb")
def _():
    s = create_source(os.path.join(EXAMPLES, "colorgd_test_scene.png"), "IMAGE")
    s.open()
    from colorgd.core import color_management as cmg
    assert cmg.default_input_space("IMAGE", bool(s.meta.is_float)) == "SRGB", s.meta
    return [s.meta.width, s.meta.height]


@step("auto_export_space_keeps_hdr_video")
def _():
    from colorgd.grading import export_output_space

    class S:
        color_space = "AUTO"
    assert export_output_space(S, "VIDEO", input_space="REC2100_PQ") == "REC2100_PQ"
    assert export_output_space(S, "VIDEO", fmt="PNG", input_space="REC2100_PQ") == "SRGB"
    assert export_output_space(S, "VIDEO", input_space="REC709") == "REC709"


@step("video_probe")
def _():
    assert ff.available(), "ffmpeg not found"
    info = ff.probe(os.path.join(EXAMPLES, "colorgd_test_clip.mp4"))
    assert info.width == 1280 and info.height == 720 and info.frame_count == 100 and info.has_audio, info
    return [info.fps_text, info.frame_count]


@step("video_export_cpu_with_audio")
def _():
    path = os.path.join(EXAMPLES, "colorgd_test_clip.mp4")
    src = create_source(path, "VIDEO")
    src.open()
    g = gs.default_grade()
    g["params"].update(saturation=75, gain_m=1.1)
    pk = pack_grade(g, PackContext(input_space="REC709", output_space="REC709", width=640, height=360))
    out = os.path.join(OUT, "graded.mp4")
    st = ff.EncodeSettings(path=out, width=640, height=360, fps_text=src.info.fps_text, audio_source=path,
                           audio_start=0.0, audio_duration=1.0)
    job = VideoExportJob(src, pk, st, 0, 24)
    job.start()
    state = job.wait(300)
    src.close()
    assert state == job.DONE, (state, job.error)
    info = ff.probe(out)
    assert (info.width, info.height) == (640, 360) and abs(info.frame_count - 25) <= 1 and info.has_audio, info
    return [state, info.frame_count]


# (codec, bits, container, ffprobe pix_fmt, mean-error limit, colour-shift limit) in 0..1 units
CODEC_CASES = [
    ("H264", 8, "mp4", "yuv420p", 1.2 / 255, 0.4 / 255),
    ("H264", 10, "mov", "yuv420p10le", 1.0 / 255, 0.3 / 255),
    ("H265", 8, "mp4", "yuv420p", 1.2 / 255, 0.4 / 255),
    ("H265", 10, "mp4", "yuv420p10le", 1.0 / 255, 0.3 / 255),
    ("PRORES", 10, "mov", "yuv422p10le", 1.0 / 255, 0.3 / 255),
    ("PRORES4444", 10, "mov", ("yuv444p10le", "yuv444p12le"), 1.0 / 255, 0.3 / 255),
    ("DNXHR", 8, "mov", "yuv422p", 1.2 / 255, 0.4 / 255),
]
if STORE:  # Blender's movie writer (pixel formats are not reported by Blender's reader)
    # only the codecs this Blender's movie writer has (H.265 from 4.4, ProRes from 4.5)
    CODEC_CASES = [(c, b, e, None, lim_e, lim_s) for c, b, e, _p, lim_e, lim_s in CODEC_CASES
                   if c in ff.VIDEO_CODECS and b in ff.VIDEO_CODECS[c][3]
                   and ff.VIDEO_CODECS[c][1] in ff.encoders()]
    report["codecs_tested"] = ["%s_%d" % (c[0], c[1]) for c in CODEC_CASES]


def _blocks(a, k=8):
    """8 x 8 block means: compression and chroma subsampling move single pixels, not block colours."""
    h, w = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    return a[:h, :w, :3].reshape(h // k, k, w // k, k, 3).mean(axis=(1, 3))


@step("video_codecs_match_the_grade")
def _():
    """Every codec in the export menu: the file decodes to the graded picture ColorGD computed
    (no colour shift from the YUV matrix / range), carries Rec.709 tags, the right pixel format,
    frame count and audio."""
    from colorgd.core import color_pipeline as cp
    path = os.path.join(EXAMPLES, "colorgd_test_clip.mp4")
    src = create_source(path, "VIDEO")
    src.open()
    g = gs.default_grade()
    g["params"].update(lift_r=-0.01, lift_b=0.02, gain_r=1.03, gain_b=0.97, contrast=1.15, saturation=60.0)
    w, h, n = 640, 360, 12
    pk = pack_grade(g, PackContext(input_space="REC709", output_space="REC709", width=w, height=h))
    rd = src.open_reader(0, w, h)
    # a video file holds 0..1: the graded reference is clipped the same way before comparing
    ref = [np.clip(cp.render(rd.read(), pk, i)[..., :3], 0, 1) for i in range(n)]
    rd.close()
    tags = ff.color_tags("REC709")
    res, bad = {}, []
    for codec, bits, ext, pix, lim_err, lim_shift in CODEC_CASES:
        out = os.path.join(OUT, "codec_%s_%d.%s" % (codec, bits, ext))
        st = ff.EncodeSettings(path=out, width=w, height=h, fps_text=src.info.fps_text, codec=codec, bit_depth=bits,
                               audio_source=path, audio_mode="PCM" if ext == "mov" else "AAC",
                               audio_start=0.0, audio_duration=n / src.info.fps,
                               color_tag=tags[0], color_primaries=tags[1], color_trc=tags[2])
        job = VideoExportJob(src, pk, st, 0, n - 1)
        job.start()
        state = job.wait(300)
        assert state == job.DONE, (codec, bits, state, job.error)
        info = ff.probe(out)
        assert (info.width, info.height, info.frame_count) == (w, h, n), (codec, info)
        # FFmpeg's ProRes decoder reports every 4444 stream as 12-bit, whatever the encoder was fed
        assert pix is None or info.pix_fmt in ((pix,) if isinstance(pix, str) else pix), (codec, bits, info.pix_fmt)
        assert (info.color_space, info.color_primaries, info.color_transfer) == ("bt709", "bt709", "bt709"), \
            (codec, info.color_space, info.color_primaries, info.color_transfer)
        assert info.has_audio, codec
        back = create_source(out, "VIDEO")
        back.open()
        brd = back.open_reader(0, w, h)          # 16-bit decode, like the source
        errs, shifts = [], []
        for i in range(n):
            got = brd.read()
            assert got is not None, (codec, "frame", i)
            d = _blocks(got.astype(np.float32)) - _blocks(ref[i].astype(np.float32))
            errs.append(float(np.abs(d).mean()))
            shifts.append(np.abs(d.mean(axis=(0, 1))).max())
        brd.close()
        back.close()
        err, shift = float(np.mean(errs)), float(np.max(shifts))
        res["%s_%d" % (codec, bits)] = [round(err * 255, 2), round(shift * 255, 2)]   # in 8-bit steps
        if STORE and bits == 8 and bpy.app.version < (4, 4, 0):
            lim_shift = 1.1 / 255    # Blender 4.2 / 4.3 movie writer: about one code value off
        if not (err <= lim_err and shift <= lim_shift):
            bad.append((codec, bits))
    src.close()
    assert not bad, (bad, res)
    return res


def _framed_video_export(preset, fit, nframes=3):
    from colorgd.core import framing as frm
    path = os.path.join(EXAMPLES, "colorgd_test_clip.mp4")
    src = create_source(path, "VIDEO")
    src.open()
    f = frm.resolve(preset, src.info.width, src.info.height, fit=fit)
    g = gs.default_grade()
    g["params"].update(lift_m=0.2)  # a raised black must not tint the bars (added after grading)
    pk = pack_grade(g, PackContext(input_space="REC709", output_space="REC709", width=f.content_w, height=f.content_h))
    out = os.path.join(OUT, "framed_%s_%s.mp4" % (preset, fit))
    st = ff.EncodeSettings(path=out, width=f.content_w, height=f.content_h, fps_text=src.info.fps_text,
                           pad_to=(f.out_w, f.out_h, f.pad[0], f.pad[1]) if f.pad else ())
    job = VideoExportJob(src, pk, st, 0, nframes - 1, crop=f.crop)
    job.start()
    state = job.wait(600)
    src.close()
    assert state == job.DONE, (state, job.error)
    info = ff.probe(out)
    back = create_source(out, "VIDEO")
    back.open()
    arr = back.full_frame(0)[::-1]  # top row first
    back.close()
    return f, info, arr


@step("export_4k_dci_fit_adds_black_bars")
def _():
    f, info, arr = _framed_video_export("4K_DCI", "FIT")
    assert (info.width, info.height) == (4096, 2160), info
    x = f.pad[0]
    bar = float(arr[:, : x - 4].max())
    pic = float(arr[:, x + 8: x + 200].min())
    assert bar < 0.01 and pic > 0.05, (bar, pic)  # bars stay black although lift raised the picture's black
    return {"size": [info.width, info.height], "picture": [f.content_w, f.content_h], "bar_max": round(bar, 4)}


@step("export_2k_scope_fill_crops")
def _():
    f, info, arr = _framed_video_export("2K_SCOPE", "FILL")
    assert (info.width, info.height) == (2048, 858) and f.crop[0] == 0 and f.crop[1] > 0, (info, f)
    assert float(arr[:, :8].min()) > 0.1  # no bars: the picture fills the frame
    return {"size": [info.width, info.height], "crop": list(f.crop)}


@step("export_8k_uhd_still")
def _():
    from colorgd.core import framing as frm
    img, _info = read_image(os.path.join(EXAMPLES, "colorgd_test_scene.png"))
    img = np.ascontiguousarray(img[..., :3])
    f = frm.resolve("8K_UHD", img.shape[1], img.shape[0], fit="FIT")
    from colorgd.utils.imageops import resize
    big = resize(frm.crop_array(img, f), f.content_w, f.content_h)
    pk = pack_grade(gs.default_grade(), PackContext(input_space="SRGB", output_space="SRGB",
                                                    width=f.content_w, height=f.content_h))
    p = export_image(big, pk, os.path.join(OUT, "still_8k.png"), "PNG", 16, framing=f)
    back, _info = read_image(p)
    assert back.shape[:2] == (4320, 7680), back.shape
    small = resize(back[..., :3], img.shape[1], img.shape[0])
    err = float(np.abs(small - img[..., :3]).mean())
    assert err < 0.01, err  # same picture, just 8K
    return {"size": [7680, 4320], "mean_err_vs_source": round(err, 5)}


@step("video_export_cancel_removes_partial")
def _():
    path = os.path.join(EXAMPLES, "colorgd_test_clip.mp4")
    src = create_source(path, "VIDEO")
    src.open()
    pk = pack_grade(gs.default_grade(), PackContext(width=1280, height=720))
    out = os.path.join(OUT, "cancelled.mp4")
    job = VideoExportJob(src, pk, ff.EncodeSettings(path=out, width=1280, height=720, fps_text=src.info.fps_text), 0, 99)
    job.start()
    job.cancel()
    state = job.wait(60)
    src.close()
    assert state == job.CANCELLED, state
    assert not os.path.exists(out)


@step("example_project_opens")
def _():
    from colorgd.operators import ops_project
    from colorgd.project import project_manager as prj
    path = os.path.join(ROOT, "examples", "example_project.colorgd")
    missing = ops_project.apply_project(bpy.context, prj.load_project(path), path)
    st = bpy.context.scene.colorgd
    assert not missing, missing
    assert len(st.media) == 2 and st.media[1].kind == "VIDEO" and st.media[1].frame_count == 100
    assert abs(st.media[0].grade.contrast - 1.0) > 1e-3  # graded
    st.media.clear()
    return [m.name for m in st.media] or True


@step("render_hook_grades_output")
def _():
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 160, 90, 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = os.path.join(OUT, "render_")
    st = scene.colorgd
    item = st.media.add()
    item.uid = "renderhook"
    item.kind = "IMAGE"
    from colorgd.operators.common import init_grade
    init_grade(item.grade)
    item.grade.saturation = 0.0
    item.grade.gain_m = 0.5
    st.media_index = 0
    st.render_grade_enabled = True
    st.render_grade_uid = item.uid
    bpy.ops.render.render(write_still=True)
    from colorgd.integration.render_hook import written_path
    raw = written_path(scene)
    assert raw, os.listdir(OUT)
    graded = os.path.splitext(raw)[0] + st.render_grade_suffix + ".png"
    assert os.path.isfile(raw), raw
    assert os.path.isfile(graded), "graded render output missing"
    a, _ = read_image(raw)
    b, _ = read_image(graded)
    assert b[..., :3].mean() < a[..., :3].mean() - 0.05  # gain 0.5 darkens
    assert np.abs(b[..., 0] - b[..., 1]).max() < 0.01  # saturation 0 -> grey
    return [round(float(a[..., :3].mean()), 3), round(float(b[..., :3].mean()), 3)]


@step("render_hook_animation_frames")
def _():
    scene = bpy.context.scene
    # several frames: grading during the render used to add / remove datablocks between frames,
    # which crashed Blender 5.2 on the second frame (depsgraph); now it runs after the render
    scene.frame_start, scene.frame_end = 1, 4
    scene.render.filepath = os.path.join(OUT, "anim_")
    bpy.ops.render.render(animation=True)
    sfx = scene.colorgd.render_grade_suffix
    files = sorted(f for f in os.listdir(OUT) if f.startswith("anim_"))
    graded = [f for f in files if sfx in f]
    assert len(graded) == 4, files
    from colorgd.integration import render_hook
    assert not render_hook._pending
    for f in graded:
        a, _ = read_image(os.path.join(OUT, f.replace(sfx, "")))
        b, _ = read_image(os.path.join(OUT, f))
        assert b[..., :3].mean() < a[..., :3].mean() - 0.05, f
    return files


HDR_CLIPS = {"REC2100_PQ": "colorgd_test_hdr10_pq.mp4", "REC2100_HLG": "colorgd_test_hdr_hlg.mp4"}
# (linear level, top-left x, y) of the flat patches in tools/make_examples.py (top-down coordinates)
HDR_PATCHES = [(0.18, 40, 40), (1.0, 140, 40), (2.0, 240, 40), (4.0, 340, 40), (10.0, 440, 40)]


def _patch_levels(arr, space):
    """Decode a raw frame with the clip's input transform only and read the patch centres (Rec.709 linear)."""
    from colorgd.core import color_management as cmg
    from colorgd.core import color_math as cm
    tf, m = cmg.input_transform(space)
    lin = cm.apply_matrix(cm.decode(arr[..., :3], tf), m)[::-1]  # top-down
    return [float(lin[y + 20:y + 40, x + 25:x + 55].mean(axis=(0, 1))[1]) for _l, x, y in HDR_PATCHES]


@step("hdr_detect_and_decode", skip="Blender 4.x reads HDR video as 8-bit SDR (Blender Extensions edition)"
      if STORE and bpy.app.version < (5, 0, 0) else None)
def _():
    from colorgd.operators.common import guess_input_space
    out = {}
    for space, name in HDR_CLIPS.items():
        src = create_source(os.path.join(EXAMPLES, name), "VIDEO")
        src.open()
        got, assumed, warn = guess_input_space("VIDEO", src)
        assert (got, assumed, warn) == (space, False, ""), (name, got, assumed, warn)
        assert src.meta.bit_depth == 10, src.meta.bit_depth
        levels = _patch_levels(src.full_frame(0), space)
        src.close()
        peak = 10.0 if space == "REC2100_PQ" else 3.77  # HLG cannot carry more than ~3.77x reference white
        for (want, _x, _y), got_l in zip(HDR_PATCHES, levels):
            assert abs(got_l - min(want, peak)) <= 0.04 * min(want, peak) + 0.005, (space, want, got_l)
        out[space] = [round(v, 3) for v in levels]
    return out


@step("hdr_export_hdr10_to_hdr10", full_only=True)
def _():
    path = os.path.join(EXAMPLES, HDR_CLIPS["REC2100_PQ"])
    src = create_source(path, "VIDEO")
    src.open()
    pk = pack_grade(gs.default_grade(), PackContext(input_space="REC2100_PQ", output_space="REC2100_PQ",
                                                    width=640, height=360))
    out = os.path.join(OUT, "hdr10_out.mp4")
    tags = ff.color_tags("REC2100_PQ")
    st = ff.EncodeSettings(path=out, width=640, height=360, fps_text=src.info.fps_text, codec="H265", bit_depth=10,
                           crf=12, color_tag=tags[0], color_primaries=tags[1], color_trc=tags[2], hdr=True)
    job = VideoExportJob(src, pk, st, 0, 9)
    job.start()
    state = job.wait(300)
    src.close()
    assert state == job.DONE, (state, job.error)
    info = ff.probe(out)
    assert (info.color_transfer, info.color_primaries, info.bit_depth) == ("smpte2084", "bt2020", 10), info
    back = create_source(out, "VIDEO")
    back.open()
    levels = _patch_levels(back.full_frame(0), "REC2100_PQ")
    back.close()
    for (want, _x, _y), got_l in zip(HDR_PATCHES, levels):
        assert abs(got_l - want) <= 0.05 * want + 0.005, (want, got_l)
    return [round(v, 3) for v in levels]


@step("hdr10_metadata_measured_and_written", full_only=True)
def _():
    import json
    import subprocess
    from colorgd.core import hdr_metadata as hm
    from colorgd.core import color_pipeline as cp
    path = os.path.join(EXAMPLES, HDR_CLIPS["REC2100_PQ"])
    src = create_source(path, "VIDEO")
    src.open()
    pk = pack_grade(gs.default_grade(), PackContext(input_space="REC2100_PQ", output_space="REC2100_PQ",
                                                    width=640, height=360))
    out = os.path.join(OUT, "hdr10_meta.mp4")
    tags = ff.color_tags("REC2100_PQ")
    md = hm.master_display_x265("P3", 1000, 0.0001)
    st = ff.EncodeSettings(path=out, width=640, height=360, fps_text=src.info.fps_text, codec="H265", bit_depth=10,
                           crf=14, color_tag=tags[0], color_primaries=tags[1], color_trc=tags[2], hdr=True,
                           master_display=md)
    job = VideoExportJob(src, pk, st, 0, 9, measure_levels=True)
    job.start()
    state = job.wait(300)
    # independent reference: the same graded frames measured here
    ref = hm.LightLevelMeter()
    rd = src.open_reader(0, 640, 360)
    for _i in range(10):
        ref.add(cp.render(rd.read(), pk, _i))
    rd.close()
    src.close()
    assert state == job.DONE, (state, job.error)
    assert (st.max_cll, st.max_fall) == ref.result(), ((st.max_cll, st.max_fall), ref.result())
    # 10x patch = 2030 nits, moving sun core = 20x = 4060 nits
    assert 2000 <= st.max_cll <= 4100 and 0 < st.max_fall < st.max_cll, (st.max_cll, st.max_fall)
    from colorgd.media import ffmpeg_tools
    probe = os.path.join(os.path.dirname(ffmpeg_tools.ffmpeg_path()), "ffprobe" + (".exe" if os.name == "nt" else ""))
    res = subprocess.run([probe, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1",
                          "-show_frames", "-show_entries", "frame=side_data_list", "-of", "json", out],
                         capture_output=True, text=True, timeout=60)
    sd = {d.get("side_data_type"): d for f in json.loads(res.stdout)["frames"] for d in f.get("side_data_list", [])}
    cll = sd.get("Content light level metadata", {})
    mdcv = sd.get("Mastering display metadata", {})
    assert (cll.get("max_content"), cll.get("max_average")) == (st.max_cll, st.max_fall), sd
    assert mdcv.get("red_x") == "34000/50000" and mdcv.get("max_luminance") == "10000000/10000", mdcv
    return {"MaxCLL": st.max_cll, "MaxFALL": st.max_fall, "mastering_max": mdcv.get("max_luminance")}


@step("hdr_export_to_sdr_tone_mapped")
def _():
    path = os.path.join(EXAMPLES, HDR_CLIPS["REC2100_PQ"])
    src = create_source(path, "VIDEO")
    src.open()
    arr = src.full_frame(0)
    res = {}
    for on in (True, False):
        g = gs.default_grade()
        g["params"]["hdr_tonemap"] = on
        pk = pack_grade(g, PackContext(input_space="REC2100_PQ", output_space="REC709", width=640, height=360))
        from colorgd.core import color_pipeline as cp
        sdr = cp.render(arr, pk)[::-1]
        vals = [float(sdr[y + 20:y + 40, x + 25:x + 55, 1].mean()) for _l, x, y in HDR_PATCHES[1:]]
        res["tonemap" if on else "clip"] = [round(v, 3) for v in vals]
    src.close()
    tm, cl = res["tonemap"], res["clip"]
    assert all(b > a for a, b in zip(tm, tm[1:])) and tm[-1] - tm[0] > 0.03, tm  # 1x < 2x < 4x < 10x stay distinct
    assert max(tm) <= 1.0 and min(cl[1:]) >= 0.999, res            # without the shoulder they clip
    return res


@step("unregister_clean")
def _():
    colorgd.unregister()
    from colorgd.integration import render_hook
    assert render_hook._on_render_write not in bpy.app.handlers.render_write
    assert render_hook._on_render_end not in bpy.app.handlers.render_complete
    assert render_hook._on_render_end not in bpy.app.handlers.render_cancel


ok = all(v is True or (not isinstance(v, bool) and not k.endswith("_error"))
         for k, v in report.items() if not k.endswith("_error"))
report["ALL_PASSED"] = ok
with open(os.path.join(ROOT, "tests", "blender", "background_report.json"), "w") as fh:
    json.dump(report, fh, indent=2)
shutil.rmtree(OUT, ignore_errors=True)
print("ALL_PASSED" if ok else "SOME TESTS FAILED")
sys.exit(0 if ok else 1)
