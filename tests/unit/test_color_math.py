import numpy as np
import pytest

from colorgd.core import color_math as cm
from colorgd.core import color_management as cmg

TFS = [cm.TF_LINEAR, cm.TF_SRGB, cm.TF_BT1886, cm.TF_GAMMA22, cm.TF_ACESCCT, cm.TF_SLOG3, cm.TF_CLOG3,
       cm.TF_VLOG, cm.TF_LOGC3, cm.TF_PQ, cm.TF_HLG]


@pytest.mark.parametrize("tf", TFS)
def test_transfer_roundtrip(tf):
    top = {cm.TF_SRGB: 1.0, cm.TF_BT1886: 1.0, cm.TF_GAMMA22: 1.0, cm.TF_HLG: cm.HLG_PEAK, cm.TF_PQ: cm.PQ_PEAK}.get(tf, 4.0)
    x = np.linspace(0.0, top, 257, dtype=np.float32)
    back = cm.decode(cm.encode(x, tf), tf)
    assert np.allclose(back, x, atol=2e-4, rtol=2e-4 if tf != cm.TF_PQ else 1e-3)


def test_pq_reference_values():
    # ST 2084: code 0.5 = 92.2 cd/m2, 0.58 = ~203 cd/m2 (BT.2408 reference white), 1.0 = 10000 cd/m2
    nits = cm.decode(np.array([0.0, 0.5, 1.0], np.float32), cm.TF_PQ) * cm.PQ_REF_NITS
    assert np.allclose(nits, [0.0, 92.24, 10000.0], rtol=2e-3)
    assert abs(float(cm.encode(np.float32(1.0), cm.TF_PQ)) - 0.5806) < 1e-3


def test_hlg_reference_values():
    # BT.2100 HLG OETF: E = 1/12 -> 0.5, E = 1 -> 1.0; 75 % signal is our 1.0
    v = cm.encode(np.array([1.0 / 12.0, 1.0], np.float32) / np.float32(cm.HLG_REF), cm.TF_HLG)
    assert np.allclose(v, [0.5, 1.0], atol=1e-5)
    assert abs(float(cm.decode(np.float32(0.75), cm.TF_HLG)) - 1.0) < 1e-5


def test_srgb_reference_values():
    # IEC 61966-2-1: 18% grey encodes to ~0.4614, 1.0 to 1.0, 0 to 0
    enc = cm.encode(np.array([0.0, 0.18, 1.0], np.float32), cm.TF_SRGB)
    assert np.allclose(enc, [0.0, 0.46135, 1.0], atol=1e-4)


def test_log_curves_are_monotonic():
    x = np.linspace(0.0, 8.0, 1000, dtype=np.float32)
    for tf in (cm.TF_ACESCCT, cm.TF_SLOG3, cm.TF_CLOG3, cm.TF_VLOG, cm.TF_LOGC3):
        assert np.all(np.diff(cm.encode(x, tf)) > 0), tf


def test_ycc_roundtrip():
    rng = np.random.default_rng(1)
    c = rng.random((64, 3)).astype(np.float32)
    y, cb, cr = cm.to_ycc(c)
    assert np.allclose(cm.from_ycc(y, cb, cr), c, atol=1e-5)
    assert np.allclose(cm.luma(np.ones((1, 3), np.float32)), 1.0)


def test_gamut_matrices_preserve_white_and_identity():
    assert np.allclose(cm.gamut_matrix("REC709", "REC709"), np.eye(3), atol=1e-6)
    for key, cs in cmg.INPUT_SPACES.items():
        m = cm.gamut_matrix(cs.gamut, "REC709")
        w = cm.apply_matrix(np.ones((1, 3), np.float32), m)
        assert np.allclose(w, 1.0, atol=2e-3), key


def test_gamut_roundtrip():
    m = cm.gamut_matrix("REC709", "REC2020")
    inv = cm.gamut_matrix("REC2020", "REC709")
    assert np.allclose(m @ inv, np.eye(3), atol=1e-5)


def test_white_balance_neutral_and_direction():
    assert np.allclose(cm.white_balance_gains(0.0, 0.0), (1.0, 1.0, 1.0), atol=1e-6)
    r, g, b = cm.white_balance_gains(40.0, 0.0)
    assert r > b  # positive temperature warms
    r, g, b = cm.white_balance_gains(-40.0, 0.0)
    assert b > r


def test_solve_white_balance_neutralises_cast():
    cast = (1.0, 0.9, 0.7)  # warm cast: should be corrected by cooling
    t, n = cm.solve_white_balance(cast)
    gains = np.array(cm.white_balance_gains(t, n))
    out = np.array(cast) * gains
    assert t < 0
    assert np.ptp(out / out.mean()) < np.ptp(np.array(cast) / np.mean(cast))


def test_default_input_space_rules():
    assert cmg.default_input_space("IMAGE", False) == "SRGB"
    assert cmg.default_input_space("VIDEO", False) == "REC709"
    assert cmg.default_input_space("IMAGE", True) == "LINEAR"
