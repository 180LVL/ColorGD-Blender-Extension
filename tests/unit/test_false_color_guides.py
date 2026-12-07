import numpy as np
import pytest

from colorgd.core import false_color as fc
from colorgd.core import framing as fr


def _grey(v):
    return np.full((1, 1, 3), v, np.float32)


@pytest.mark.parametrize("level,band", [(0.0, "Crushed black"), (0.05, "Deep shadow"), (0.44, "Middle grey (18%)"),
                                        (0.57, "Skin (+1 stop)"), (0.95, "Near clip"), (1.2, "Clipped")])
def test_bands(level, band):
    col = {lab: c for _lo, _hi, c, lab in fc.BANDS}[band]
    np.testing.assert_allclose(fc.apply(_grey(level))[0, 0], col)


def test_unbanded_levels_are_grey():
    out = fc.apply(_grey(0.25))[0, 0]
    assert out[0] == out[1] == out[2] and abs(out[0] - 0.25 * 0.85) < 1e-6


def test_srgb_and_709_middle_grey_are_green():
    # 18% linear grey: sRGB code 0.4614, Rec.709 code 0.4090
    green = fc.BANDS[2][2]
    for v in (0.4614, 0.4090):
        np.testing.assert_allclose(fc.apply(_grey(v))[0, 0], green)


def test_glsl_has_every_band_and_legend_matches():
    src = fc.glsl()
    assert src.count("return vec3(") == len(fc.BANDS) + 1
    assert [r[1] for r in fc.legend()] == [b[3] for b in fc.BANDS]


def test_guide_frame_letterbox_and_pillarbox():
    x, y, w, h = fr.guide_frame("2.39", 0, 0, 1920, 1080)
    assert (x, w) == (0, 1920) and abs(w / h - 2.39) < 1e-9 and abs(y - (1080 - h) / 2) < 1e-9
    x, y, w, h = fr.guide_frame("0.5625", 0, 0, 1920, 1080)
    assert h == 1080 and abs(w - 607.5) < 1e-9 and abs(x - (1920 - 607.5) / 2) < 1e-9
    assert fr.guide_frame("NONE", 1, 2, 3, 4) == (1, 2, 3, 4)
    assert all(k == "NONE" or float(k) > 0 for k, _l, _d in fr.GUIDE_ASPECTS)
