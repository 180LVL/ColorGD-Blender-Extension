import numpy as np

from colorgd.core import auto_grade as ag
from colorgd.core import color_math as cm
from colorgd.core import color_pipeline as cp
from colorgd.core.param_layout import PackContext, pack_grade
import parity_cases as pc


def _out(img, g):
    return cp.render(img, pack_grade(g, PackContext(width=img.shape[1], height=img.shape[0])), threads=1)


def test_dark_image_gets_brighter():
    img = np.clip(pc.test_image(96, 54), 0, 1) * np.float32(0.25)
    g = ag.auto_grade(img, "SRGB", "NATURAL")
    assert cm.luma(_out(img, g)).mean() > cm.luma(img).mean() * 1.3


def test_warm_cast_is_reduced():
    img = np.clip(pc.test_image(96, 54), 0, 1) * np.array([1.0, 0.85, 0.6], np.float32)
    s0 = ag.analyze(img, "SRGB")
    g = ag.auto_grade(img, "SRGB", "NATURAL")
    s1 = ag.analyze(_out(img, g), "SRGB")
    assert abs(s1.balance_cb) + abs(s1.balance_cr) < abs(s0.balance_cb) + abs(s0.balance_cr)


def test_degenerate_images_are_safe():
    for img in (np.zeros((20, 30, 3), np.float32), np.ones((20, 30, 3), np.float32),
                np.full((20, 30, 3), 0.5, np.float32)):
        for mode, _l, _d in ag.AUTO_MODES:
            g = ag.auto_grade(img, "SRGB", mode)
            assert np.isfinite(_out(img, g)).all(), mode


def test_variations_and_strength():
    img = pc.test_image(64, 36)
    v = ag.variations(img)
    assert [m for m, _ in v] == list(ag.VARIATIONS)
    g0 = ag.auto_grade(img, mode="CINEMATIC", strength=0.0)
    from colorgd.core import grade_schema as gs
    assert g0["params"] == gs.default_grade()["params"]


def test_stats_are_plain_data():
    s = ag.analyze(pc.test_image(64, 36))
    d = s.to_dict()
    assert 0.0 <= d["mean_luma"] <= 1.0
    assert len(d["histogram"]) > 0
