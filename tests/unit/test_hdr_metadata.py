import numpy as np
import pytest

from colorgd.core import color_math as cm
from colorgd.core import hdr_metadata as hm
from colorgd.media import ffmpeg_tools as ff


def _pq(nits):
    """absolute nits -> PQ code values (via the add-on's own encoder, 1.0 = 203 nits)."""
    return cm.encode(np.asarray(nits, np.float32) / cm.PQ_REF_NITS, cm.TF_PQ)


def test_master_display_p3_1000():
    # the canonical HDR10 string used by encoders and mastering guides
    assert hm.master_display_x265("P3", 1000, 0.0001) == \
        "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"


def test_master_display_bt2020_and_clamps():
    s = hm.master_display_x265("BT2020", 50000, 5.0)
    assert s.startswith("G(8500,39850)B(6550,2300)R(35400,14600)WP(15635,16450)")
    assert s.endswith("L(100000000,50000)")  # max clamped to 10000 nits, min kept below max


@pytest.mark.parametrize("nits", [0.0, 100.0, 203.0, 1000.0, 4000.0, 10000.0])
def test_pq_signal_to_nits_roundtrip(nits):
    got = float(hm.pq_signal_to_nits(_pq([nits]))[0])
    assert abs(got - nits) <= max(0.02, nits * 2e-3), (nits, got)


def test_light_level_meter():
    m = hm.LightLevelMeter()
    # frame 1: one 1500-nit pixel in the blue channel, rest 100 nits grey
    f1 = np.full((8, 8, 3), 100.0, np.float32)
    f1[2, 3] = (10.0, 20.0, 1500.0)
    # frame 2: dimmer peak but brighter average (all pixels 600 nits on green)
    f2 = np.zeros((8, 8, 3), np.float32)
    f2[..., 1] = 600.0
    m.add(_pq(f1))
    m.add(np.dstack([_pq(f2), np.ones((8, 8, 1), np.float32)]))  # RGBA input is accepted
    cll, fall = m.result()
    assert abs(cll - 1500) <= 3
    assert abs(fall - 600) <= 2          # MaxFALL is the max over frames of the frame average
    assert m.frames == 2


def test_fall_never_exceeds_cll():
    m = hm.LightLevelMeter()
    m.max_cll, m.max_fall = 100.2, 100.4
    assert m.result() == (100, 100)


def _cmd(**kw):
    tags = ff.color_tags(kw.pop("space", "REC2100_PQ"))
    s = ff.EncodeSettings(path="out.mp4", width=64, height=36, fps_text="25", codec="H265", bit_depth=10,
                          color_tag=tags[0], color_primaries=tags[1], color_trc=tags[2], hdr=True, **kw)
    if not ff.available():
        pytest.skip("ffmpeg not available")
    return " ".join(ff.build_encode_command(s))


def test_encode_command_hdr10_metadata():
    md = hm.master_display_x265("P3", 1000, 0.0001)
    cmd = _cmd(master_display=md, max_cll=1234, max_fall=321)
    assert "hdr10=1" in cmd and "master-display=" + md in cmd and "max-cll=1234,321" in cmd


def test_encode_command_without_levels():
    cmd = _cmd(master_display="", max_cll=-1, max_fall=-1)
    assert "hdr10=1" in cmd and "master-display" not in cmd and "max-cll" not in cmd


def test_hlg_gets_no_hdr10_metadata():
    cmd = _cmd(space="REC2100_HLG", master_display=hm.master_display_x265("P3", 1000, 0.0001),
               max_cll=1000, max_fall=400)
    assert "arib-std-b67" in cmd and "master-display" not in cmd and "max-cll" not in cmd
