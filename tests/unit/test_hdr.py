import numpy as np
import pytest

from colorgd.core import color_management as cmg
from colorgd.core import color_pipeline as cp
from colorgd.core import grade_schema as gs
from colorgd.core.param_layout import S_TONE, PackContext, pack_grade
from colorgd.media import ffmpeg_tools as ff
import parity_cases as pc


def test_shoulder_shape():
    m = np.linspace(0.0, 60.0, 4000, dtype=np.float32)
    c = np.stack([m, m * 0.5, m * 0.25], -1)
    out = cp.tone_shoulder(c, 0.75)
    r = out[..., 0]
    assert np.allclose(out[m <= 0.75], c[m <= 0.75])          # identity below the shoulder
    assert r.max() < 1.0 and np.all(np.diff(r) >= 0)        # monotonic, never reaches 1
    pos = r > 1e-3
    assert np.allclose(out[pos, 1] / r[pos], 0.5, atol=1e-5)  # channel ratios (hue) kept
    eps = 1e-3
    probe = np.array([[0.75 - eps, 0, 0], [0.75, 0, 0], [0.75 + eps, 0, 0]], np.float64)
    y = cp.tone_shoulder(probe.astype(np.float32), 0.75)[:, 0].astype(np.float64)
    assert abs((y[1] - y[0]) / eps - (y[2] - y[1]) / eps) < 0.02  # continuous slope at the knee


@pytest.mark.parametrize("inp,out,expect", [
    ("REC2100_PQ", "SRGB", 1), ("REC2100_HLG", "REC709", 1), ("REC2100_PQ", "REC2100_PQ", 0),
    ("REC2100_PQ", "LINEAR", 0), ("SRGB", "SRGB", 0),
])
def test_shoulder_only_hdr_to_sdr(inp, out, expect):
    pk = pack_grade(gs.default_grade(), PackContext(input_space=inp, output_space=out, width=8, height=8))
    assert int(pk.params[S_TONE, 0]) == expect


def test_shoulder_can_be_disabled():
    g = gs.default_grade()
    g["params"]["hdr_tonemap"] = False
    pk = pack_grade(g, PackContext(input_space="REC2100_PQ", width=8, height=8))
    assert pk.params[S_TONE, 0] == 0


def test_pq_highlights_compressed_not_clipped():
    # PQ ramp 0.4..0.9 (~38..3900 cd/m2) shown in sRGB: distinct values stay distinct above white
    sig = np.linspace(0.4, 0.9, 64, dtype=np.float32)
    img = np.repeat(sig[None, :, None], 3, axis=2)
    pk = pack_grade(gs.default_grade(), PackContext(input_space="REC2100_PQ", width=64, height=1))
    out = cp.render(img, pk, threads=1)[0, :, 0]
    assert out.max() <= 1.0 + 1e-6 and np.all(np.diff(out) > 0)


def test_hdr_roundtrip_through_pipeline():
    img = np.clip(pc.test_image(64, 36), 0, 1)
    for space in ("REC2100_PQ", "REC2100_HLG"):
        pk = pack_grade(gs.default_grade(), PackContext(input_space=space, output_space=space, width=64, height=36))
        out = cp.render(img, pk, threads=1)
        # PQ is extremely steep near black: float32 rounding there moves the code value by
        # up to ~0.01 (about 1e-5 cd/m2), so compare above black tightly and near black loosely.
        bright = img > 0.1
        assert np.abs(out - img)[bright].max() < 2e-3, space
        assert np.abs(out - img).max() < 0.012, space


def test_sdr_white_lands_at_reference_white_in_pq():
    pk = pack_grade(gs.default_grade(), PackContext(input_space="SRGB", output_space="REC2100_PQ", width=1, height=1))
    out = cp.render(np.ones((1, 1, 3), np.float32), pk, threads=1)
    assert abs(float(out[0, 0, 0]) - 0.5806) < 2e-3  # 203 cd/m2


def test_spaces_registered():
    for k in cmg.HDR_SPACES:
        assert k in cmg.INPUT_SPACES and k in cmg.OUTPUT_SPACES
        assert cmg.is_hdr(k)
    assert ff.color_tags("REC2100_PQ") == ("bt2020nc", "bt2020", "smpte2084")
    assert ff.color_tags("REC2100_HLG")[2] == "arib-std-b67"
    assert ff.color_tags("ACESCG") is None


@pytest.mark.skipif(not ff.available(), reason="ffmpeg not installed")
def test_hdr_encode_command():
    s = ff.EncodeSettings(path="x.mp4", width=64, height=64, fps_text="25/1", codec="H265", bit_depth=10,
                          color_tag="bt2020nc", color_primaries="bt2020", color_trc="smpte2084", hdr=True)
    cmd = " ".join(ff.build_encode_command(s))
    assert "-color_trc smpte2084" in cmd and "yuv420p10le" in cmd and "hdr10=1" in cmd
    s.bit_depth, s.codec = 8, "DNXHR"
    with pytest.raises(RuntimeError):
        ff.build_encode_command(s)


@pytest.mark.skipif(not ff.available(), reason="ffmpeg not installed")
def test_encode_command_tags_frames_and_rounds():
    """The encoders read primaries / transfer from the frames (setparams), not only from the
    -color_* options, and the RGB->YUV step rounds instead of truncating (no 8-bit colour shift)."""
    for space in ("REC709", "SRGB", "REC2100_PQ"):
        cs, prim, trc = ff.color_tags(space)
        s = ff.EncodeSettings(path="x.mov", width=64, height=64, fps_text="25/1", codec="PRORES", bit_depth=10,
                              color_tag=cs, color_primaries=prim, color_trc=trc)
        vf = ff.build_encode_command(s)
        vf = vf[vf.index("-vf") + 1]
        assert "flags=accurate_rnd" in vf
        assert "setparams=colorspace=%s:color_primaries=%s:color_trc=%s:range=tv" % (cs, prim, trc) in vf


def test_untagged_matrix_guess():
    """Untagged files: HD sizes (also letterboxed scope 1280x534 / 1920x800) are Rec.709, SD is Rec.601."""
    for (w, h), m in {(1280, 534): "bt709", (1920, 800): "bt709", (1280, 720): "bt709", (1024, 768): "bt709",
                      (720, 576): "bt601", (720, 480): "bt601", (640, 360): "bt601"}.items():
        assert ff.VideoInfo(path="x", width=w, height=h).matrix == m, (w, h)
    assert ff.VideoInfo(path="x", width=1920, height=1080, color_space="smpte170m").matrix == "bt601"
