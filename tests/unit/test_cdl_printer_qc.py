import math

import numpy as np
import pytest

from colorgd.core import cdl
from colorgd.core import grade_schema as gs
from colorgd.core import qc
from colorgd.core.color_pipeline import render
from colorgd.core.param_layout import PackContext, pack_grade, printer_gains


def _ramp(h=16, w=64):
    x = np.linspace(0.0, 1.0, w, dtype=np.float32)
    img = np.stack([x, x * 0.8 + 0.1, 1.0 - x], -1)[None].repeat(h, 0)
    return img.astype(np.float32)


def _render(img, g, out="SRGB", inp="SRGB", working="DISPLAY"):
    h, w = img.shape[:2]
    return render(img, pack_grade(g, PackContext(input_space=inp, working=working, output_space=out, width=w, height=h)),
                  threads=1)


# ---------------------------------------------------------------- printer lights
def test_printer_points_are_twelfths_of_a_stop():
    p = gs.default_grade()["params"]
    p["print_r"], p["print_m"] = 12, -6
    r, g, b = printer_gains(p)
    assert abs(r - 2.0 ** 0.5) < 1e-9
    assert abs(g - 2.0 ** -0.5) < 1e-9 and abs(b - g) < 1e-9


def test_printer_lights_scale_linear_light():
    img = _ramp()
    g = gs.default_grade()
    g["params"]["print_g"] = 12  # +1 stop green
    out = _render(img, g, out="LINEAR", inp="LINEAR", working="LINEAR")
    base = _render(img, gs.default_grade(), out="LINEAR", inp="LINEAR", working="LINEAR")
    np.testing.assert_allclose(out[..., 1], base[..., 1] * 2.0, rtol=1e-4, atol=1e-6)
    np.testing.assert_allclose(out[..., 0], base[..., 0], atol=1e-6)


def test_printer_default_is_identity():
    img = _ramp()
    np.testing.assert_allclose(_render(img, gs.default_grade()), _render(img, gs.default_grade()), atol=0)
    assert printer_gains(gs.default_grade()["params"]) == (1.0, 1.0, 1.0)


# ---------------------------------------------------------------- CDL math
def test_cdl_identity_and_known_values():
    img = _ramp()
    assert np.allclose(_render(img, gs.default_grade()), img, atol=2e-5)
    c = cdl.CDL((1.2, 1.0, 0.8), (0.02, 0.0, -0.01), (0.9, 1.0, 1.1), 1.3)
    g = gs.default_grade()
    g["params"].update(c.to_params())
    out = _render(img, g)
    np.testing.assert_allclose(out, cdl.apply(img, c), atol=2e-4)


def test_cdl_negative_values_pass_through_power():
    c = cdl.CDL((1, 1, 1), (-0.2, -0.2, -0.2), (2, 2, 2), 1.0)
    v = cdl.apply(np.array([[0.1, 0.1, 0.1], [0.6, 0.6, 0.6]]), c)
    assert np.allclose(v[0], -0.1)
    assert np.allclose(v[1], 0.16)


# ---------------------------------------------------------------- CDL files
CCC = """<?xml version="1.0" encoding="UTF-8"?>
<ColorCorrectionCollection xmlns="urn:ASC:CDL:v1.01">
  <ColorCorrection id="shot_010">
    <SOPNode><Slope>1.1 1.0 0.9</Slope><Offset>0.01 0 -0.01</Offset><Power>1 1.05 1</Power></SOPNode>
    <SatNode><Saturation>0.85</Saturation></SatNode>
  </ColorCorrection>
  <ColorCorrection id="shot_020">
    <SOPNode><Slope>1 1 1</Slope><Offset>0 0 0</Offset><Power>1 1 1</Power></SOPNode>
  </ColorCorrection>
</ColorCorrectionCollection>"""


def test_parse_ccc_and_roundtrip_all_formats(tmp_path):
    e = cdl.parse(CCC)
    assert [x.id for x in e] == ["shot_010", "shot_020"]
    assert e[0].slope == (1.1, 1.0, 0.9) and e[0].sat == 0.85 and e[1].sat == 1.0
    for fmt, ext in (("CDL", ".cdl"), ("CC", ".cc"), ("CCC", ".ccc")):
        path = str(tmp_path / ("x" + ext))
        cdl.save(path, e, fmt)
        back = cdl.load(path)
        assert len(back) == (1 if fmt == "CC" else 2)
        assert np.allclose(back[0].slope, e[0].slope) and np.allclose(back[0].power, e[0].power)
        assert back[0].id == "shot_010" and abs(back[0].sat - 0.85) < 1e-9


def test_parse_without_namespace_and_errors():
    one = cdl.parse("<ColorCorrection><SOPNode><Slope>2 2 2</Slope></SOPNode></ColorCorrection>")
    assert one[0].slope == (2.0, 2.0, 2.0) and one[0].power == (1.0, 1.0, 1.0)
    for bad in ("<nope", "<ColorDecisionList/>",
                "<ColorCorrection><SOPNode><Slope>1 1</Slope></SOPNode></ColorCorrection>",
                "<ColorCorrection><SOPNode><Power>1 0 1</Power></SOPNode></ColorCorrection>"):
        with pytest.raises(cdl.CDLError):
            cdl.parse(bad)


def test_fit_recovers_gain_and_saturation():
    g = gs.default_grade()
    p = g["params"]
    p["gain_r"], p["gain_b"], p["saturation"] = 1.2, 0.85, 60.0
    res = cdl.fit_from_primaries(g)
    assert res.rms < 0.003
    assert abs(res.cdl.slope[0] - 1.2) < 0.02 and abs(res.cdl.slope[2] - 0.85) < 0.02
    assert abs(res.cdl.sat - 1.2) < 0.03


def test_fit_then_reset_keeps_picture():
    img = _ramp()
    g = gs.default_grade()
    p = g["params"]
    p["gain_m"], p["gamma_g"], p["offset_b"], p["contrast"] = 1.1, 0.05, 27.0, 1.15
    before = _render(img, g)
    res = cdl.fit_from_primaries(g)
    g2 = gs.default_grade()
    g2["params"].update(res.cdl.to_params())
    after = _render(img, g2)
    assert np.sqrt(np.mean((after - before) ** 2)) < max(0.01, res.rms * 2)


# ---------------------------------------------------------------- QC
def test_qc_legal_and_illegal():
    ok = np.full((10, 10, 3), 0.5, np.float32)
    r = qc.check(ok, "EBU_R103")
    assert r.passed and r.clipped == 0 and abs(r.luma_avg - 50) < 1e-3
    assert all(abs(v) < 1e-6 for v in r.cast)
    bad = ok.copy()
    bad[:2, :, 0] = 1.2     # 20 % of the frame far over 105 %
    r = qc.check(bad, "EBU_R103")
    assert not r.passed and abs(r.out_of_range - 0.2) < 1e-6
    tiny = ok.copy()
    tiny[0, 0] = 1.2         # 1 % of the frame: tolerated by R103, not by strict
    assert qc.check(tiny, "EBU_R103").passed
    assert not qc.check(tiny, "STRICT").passed


def test_qc_cast_and_report():
    img = np.full((40, 40, 3), 0.5, np.float32)
    img[..., 2] += 0.04       # blue cast on a grey card
    r = qc.check(img)
    assert r.cast[2] > 2.0 and r.cast[0] < 0
    rows = qc.report(r)
    assert rows[0][2] == "OK"
    assert any(lab.startswith("Neutral") and st == "WARN" for lab, _v, st in rows)
    dark = np.zeros((8, 8, 3), np.float32)
    r = qc.check(dark)
    assert r.crushed == 1.0 and all(math.isnan(v) for v in r.cast)


def test_fit_is_exact_without_gamma():
    g = gs.default_grade()
    p = g["params"]
    p.update(lift_m=-0.04, lift_b=0.03, gain_r=1.05, gain_b=0.97, offset_g=26.0, contrast=1.15, pivot=0.4,
             saturation=58.0)
    res = cdl.fit_from_primaries(g)
    assert res.rms < 1e-4 and res.max_err < 1e-3


def test_fit_reports_lum_mix():
    g = gs.default_grade()
    g["params"].update(gain_r=1.3, lum_mix=0.0)
    res = cdl.fit_from_primaries(g)
    plain = cdl.fit_from_primaries(dict(g, params=dict(g["params"], lum_mix=100.0)))
    assert abs(res.cdl.slope[0] - plain.cdl.slope[0]) > 1e-3  # lum_mix changes what is fitted
