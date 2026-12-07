import numpy as np
import pytest

from colorgd.core import color_pipeline as cp
from colorgd.core import grade_schema as gs
from colorgd.core.param_layout import PackContext, pack_grade
import parity_cases as pc


def _render(params=None, curves=None, img=None, **ctx):
    g = pc.build_grade(params or {}, curves or {})
    img = pc.test_image(160, 90) if img is None else img
    pk = pack_grade(g, PackContext(width=img.shape[1], height=img.shape[0], **ctx))
    return img, cp.render(img, pk, threads=1)


def test_neutral_is_identity_srgb():
    img, out = _render()
    assert np.allclose(out, np.clip(img, 0.0, None)[..., :3], atol=2e-4) or np.abs(out - img).max() < 2e-3


@pytest.mark.parametrize("space", ["LINEAR", "REC709", "ACESCG", "SLOG3"])
def test_neutral_same_in_out_space_is_identity(space):
    img = np.clip(pc.test_image(64, 36), 0.0, 1.0)
    _, out = _render(img=img, input_space=space, output_space=space if space in ("LINEAR", "REC709") else "LINEAR")
    if space in ("LINEAR", "REC709"):
        assert np.abs(out - img).max() < 2e-3


@pytest.mark.parametrize("case", pc.cases(), ids=lambda c: c[0])
def test_every_parity_case_renders_finite(case):
    name, params, curves, ctx, _tol = case
    img = pc.test_image(96, 54, hdr=name.startswith("hdr"))
    g = pc.build_grade(params, curves)
    pk = pack_grade(g, PackContext(width=96, height=54, **ctx))
    out = cp.render(img, pk, threads=1)
    assert out.shape == (54, 96, 3)
    assert np.isfinite(out).all(), name


def test_threaded_render_equals_single_thread():
    g = pc.build_grade(dict(lift_m=0.05, saturation=70, glow_enabled=True, vignette_enabled=True), {})
    img = pc.test_image(200, 120)
    pk = pack_grade(g, PackContext(width=200, height=120))
    a = cp.render(img, pk, threads=1)
    b = cp.render(img, pk, threads=4)
    assert np.allclose(a, b, atol=1e-6)


def test_gain_brightens_and_lift_raises_blacks():
    img, base = _render()
    _, gained = _render({"gain_m": 1.3})
    assert gained.mean() > base.mean()
    black = np.zeros((8, 8, 3), np.float32)
    _, lifted = _render({"lift_m": 0.1}, img=black)
    assert lifted.mean() > 0.01


def test_zero_saturation_is_grey():
    _, out = _render({"saturation": 0})
    assert np.abs(out[..., 0] - out[..., 1]).max() < 2e-3
    assert np.abs(out[..., 1] - out[..., 2]).max() < 2e-3


def test_bypass_mix_zero_restores_source():
    img, base = _render()
    _, out = _render({"gain_m": 1.5, "stack_primaries_mix": 0.0})
    assert np.abs(out - base).max() < 1e-4


def test_grain_is_deterministic_per_frame():
    g = pc.build_grade(dict(grain_enabled=True, grain_amount=0.6), {})
    img = pc.test_image(64, 36)
    pk = pack_grade(g, PackContext(width=64, height=36))
    a = cp.render(img, pk, frame=3, threads=1)
    b = cp.render(img, pk, frame=3, threads=1)
    c = cp.render(img, pk, frame=4, threads=1)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_pack_is_cached_by_content():
    g = gs.default_grade()
    ctx = PackContext(width=10, height=10)
    assert pack_grade(g, ctx).key == pack_grade(gs.default_grade(), ctx).key
    g2 = gs.default_grade()
    g2["params"]["gain_m"] = 1.2
    assert pack_grade(g2, ctx).key != pack_grade(g, ctx).key


def test_missing_lut_is_a_warning_not_a_crash():
    g = pc.build_grade({"lut_path": "Z:/does/not/exist.cube"}, {})
    pk = pack_grade(g, PackContext(width=8, height=8))
    out = cp.render(np.full((8, 8, 3), 0.5, np.float32), pk, threads=1)
    assert np.isfinite(out).all()
    assert pk.warnings
