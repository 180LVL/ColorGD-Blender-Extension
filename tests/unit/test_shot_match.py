import numpy as np

from colorgd.core import grade_schema as gs
from colorgd.core import shot_match as sm
from colorgd.core.color_pipeline import render
from colorgd.core.param_layout import PackContext, pack_grade


def _scene(seed=3, h=72, w=128):
    rng = np.random.default_rng(seed)
    y = np.linspace(0.02, 0.95, w, dtype=np.float32)[None, :].repeat(h, 0)
    img = np.stack([y * 0.9 + 0.05, y, y * 0.8], -1)
    img[: h // 2, : w // 3] *= np.array([1.0, 0.55, 0.4], np.float32)      # warm patch
    img[h // 2:, 2 * w // 3:] *= np.array([0.4, 0.7, 1.0], np.float32)     # cool patch
    img += rng.normal(0, 0.01, img.shape).astype(np.float32)
    return np.clip(img, 0, 1).astype(np.float32)


def _renderer(src):
    h, w = src.shape[:2]

    def r(g):
        return np.clip(render(src, pack_grade(g, PackContext(input_space="SRGB", width=w, height=h)), threads=1), 0, 1)
    return r


def test_signature_shape_and_order():
    s = sm.signature(_scene())
    assert s.levels.shape == (9,)
    for c in range(3):
        lo, mid, hi = s.levels[c * 3:c * 3 + 3]
        assert lo <= mid <= hi
    assert s.chroma > 0


def test_match_recovers_a_colour_cast():
    src = _scene()
    rend = _renderer(src)
    ref_grade = gs.default_grade()
    ref = sm.signature(rend(ref_grade))
    # the target is the same shot with a strong green/blue cast and lifted blacks
    cast = gs.default_grade()
    p = cast["params"]
    p["gain_r"], p["gain_b"], p["lift_g"], p["gamma_b"] = 0.75, 1.25, 0.06, -0.12
    res = sm.match(rend, cast, ref, iterations=6)
    assert res.before > 0.03
    assert res.after < res.before * 0.25
    assert res.after < 0.015


def test_match_keeps_master_and_other_settings():
    src = _scene()
    rend = _renderer(src)
    g = gs.default_grade()
    g["params"]["lift_m"], g["params"]["contrast"], g["params"]["gain_r"] = 0.02, 1.2, 1.3
    ref = sm.signature(rend(gs.default_grade()))
    res = sm.match(rend, g, ref, iterations=3)
    assert res.grade["params"]["lift_m"] == 0.02
    assert res.grade["params"]["contrast"] == 1.2
    assert all(k in res.grade["params"] for k in sm.PARAM_KEYS)


def test_match_different_shot_balances_toward_reference():
    a, b = _scene(1), _scene(2) * np.array([1.15, 0.95, 0.7], np.float32)   # b: warm, different noise
    ref = sm.signature(_renderer(a)(gs.default_grade()))
    res = sm.match(_renderer(np.clip(b, 0, 1)), gs.default_grade(), ref, iterations=5)
    assert res.after < res.before * 0.5


def test_strength_zero_keeps_grade():
    src = _scene()
    rend = _renderer(src)
    cast = gs.default_grade()
    cast["params"]["gain_r"] = 0.7
    ref = sm.signature(rend(gs.default_grade()))
    res = sm.match(rend, cast, ref, iterations=3, strength=0.0)
    assert abs(res.grade["params"]["gain_r"] - 0.7) < 1e-9
    assert sm.report(res)[0][0] == "Difference"
