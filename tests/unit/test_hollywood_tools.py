"""Power windows, gamut compression, chart calibration, noise reduction, skin beautify,
keyframes, tracking, scene cut detection."""
import json

import numpy as np
import pytest

from colorgd.core import animation as anim
from colorgd.core import color_chart as cc
from colorgd.core import grade_schema as gs
from colorgd.core import scene_detect as sd
from colorgd.core import tracker as tk
from colorgd.core.color_pipeline import render
from colorgd.core.param_layout import PackContext, pack_grade


def _r(img, g, **ctx):
    h, w = img.shape[:2]
    c = dict(input_space="SRGB", width=w, height=h)
    c.update(ctx)
    return render(img, pack_grade(g, PackContext(**c)), threads=2)


def _grey(h=60, w=100, v=0.4):
    return np.full((h, w, 3), v, np.float32)


def _g(**params):
    g = gs.default_grade()
    g["params"].update(params)
    return g


# ---------------------------------------------------------------- windows
def test_ellipse_window_brightens_inside_only():
    img = _grey()
    out = _r(img, _g(win1_enabled=True, win1_x=0.5, win1_y=0.5, win1_w=0.3, win1_h=0.3, win1_soft=0.05,
                     win1_exposure=1.0))
    assert out[30, 50, 0] > 0.5            # centre: +1 stop
    assert abs(out[2, 2, 0] - 0.4) < 1e-4  # corner untouched
    assert abs(out[30, 50, 0] - out[30, 50, 1]) < 1e-5


def test_window_outside_and_disabled():
    img = _grey()
    g = _g(win1_enabled=True, win1_w=0.3, win1_h=0.3, win1_soft=0.05, win1_exposure=-1.0, win1_outside=True)
    out = _r(img, g)
    assert abs(out[30, 50, 0] - 0.4) < 1e-4 and out[2, 2, 0] < 0.35
    g["params"]["win1_enabled"] = False
    assert np.allclose(_r(img, g), img, atol=2e-5)


def test_gradient_window_selects_top():
    out = _r(_grey(), _g(win1_enabled=True, win1_shape="GRADIENT", win1_y=0.5, win1_soft=0.05, win1_exposure=-1))
    assert out[55, 50, 0] < 0.35 and abs(out[3, 50, 0] - 0.4) < 1e-4   # row 0 = bottom


def test_polygon_window():
    pts = [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]]
    g = _g(win1_enabled=True, win1_shape="POLYGON", win1_points=json.dumps(pts), win1_soft=0.02, win1_saturation=0.0)
    img = np.zeros((60, 100, 3), np.float32) + np.array([0.6, 0.3, 0.2], np.float32)
    out = _r(img, g)
    assert np.ptp(out[15, 25]) < 1e-3          # inside (x 0.25, y 0.25): desaturated
    assert np.ptp(out[45, 80]) > 0.3           # outside: untouched
    g["params"]["win1_points"] = "[[0.1,0.1],[0.4,0.1]]"   # fewer than 3 points: no window
    assert np.allclose(_r(img, g), img, atol=2e-5)


# ---------------------------------------------------------------- gamut / calibration
def test_gamut_compression_pulls_negative_values_in():
    img = np.array([[[1.2, -0.15, 0.1], [0.4, 0.4, 0.4]]], np.float32)
    out = _r(img, _g(gamut_enabled=True), input_space="LINEAR", output_space="LINEAR", working="LINEAR")
    assert out[0, 0, 1] > -0.15 and out[0, 0, 1] > -0.06
    assert np.allclose(out[0, 1], 0.4, atol=1e-6)   # neutrals untouched


def test_chart_calibration_recovers_matrix():
    cast = np.array([[1.25, 0.1, -0.05], [0.0, 0.9, 0.05], [0.05, -0.1, 0.7]])
    img = cc.synthetic_chart(transform=cast)
    meas = cc.sample(img, cc.DEFAULT_CORNERS)
    cal = cc.calibrate(meas)
    assert cal.de_before > 5 and cal.de_after < 0.5
    assert np.allclose(cal.matrix @ cast, np.eye(3), atol=0.01)
    # and the pipeline applies it
    g = _g(calib_enabled=True, **{"calib_m%d" % i: float(v) for i, v in enumerate(cal.matrix.ravel())})
    out = _r(img, g, input_space="LINEAR", output_space="LINEAR", working="LINEAR")
    got = cc.sample(out, cc.DEFAULT_CORNERS)
    assert np.abs(got - cc.REFERENCE_LINEAR).max() < 0.01


def test_chart_misplaced_is_rejected():
    img = cc.synthetic_chart()
    rotated = (cc.DEFAULT_CORNERS[2], cc.DEFAULT_CORNERS[3], cc.DEFAULT_CORNERS[0], cc.DEFAULT_CORNERS[1])
    with pytest.raises(cc.ChartError):
        cc.calibrate(cc.sample(img, rotated))
    with pytest.raises(cc.ChartError):
        cc.calibrate(cc.sample(np.full((300, 300, 3), 0.3, np.float32), cc.DEFAULT_CORNERS))


def test_delta_e2000_reference_pair():
    # Sharma et al. test data, pair 1: ΔE00 = 2.0425
    d = cc.delta_e2000(np.array([50.0, 2.6772, -79.7751]), np.array([50.0, 0.0, -82.7485]))
    assert abs(float(d) - 2.0425) < 1e-3


# ---------------------------------------------------------------- noise reduction / beautify
def test_noise_reduction_reduces_noise_keeps_edge():
    rng = np.random.default_rng(1)
    img = np.zeros((540, 240, 3), np.float32) + 0.3   # blur radii are given at 1080p: use a real size
    img[:, 120:] = 0.7
    noisy = np.clip(img + rng.normal(0, 0.02, img.shape).astype(np.float32), 0, 1)
    out = _r(noisy, _g(nr_enabled=True, nr_amount=1.0, nr_radius=2.0, nr_threshold=0.06))
    assert out[:, 10:100].std(axis=(0, 1)).mean() < noisy[:, 10:100].std(axis=(0, 1)).mean() * 0.6
    assert abs(out[:, 122].mean() - out[:, 117].mean() - 0.4) < 0.03   # the edge stays sharp


def test_skin_beautify_touches_skin_only():
    rng = np.random.default_rng(2)
    img = np.zeros((540, 240, 3), np.float32)
    img[:, :120] = (0.80, 0.58, 0.47)    # skin tone
    img[:, 120:] = (0.25, 0.40, 0.80)    # blue
    noisy = np.clip(img + rng.normal(0, 0.015, img.shape).astype(np.float32), 0, 1)
    out = _r(noisy, _g(beauty_enabled=True, beauty_amount=1.0, beauty_radius=4.0))
    assert out[:, 10:100].std(axis=(0, 1)).mean() < noisy[:, 10:100].std(axis=(0, 1)).mean() * 0.7
    assert np.allclose(out[:, 140:230], noisy[:, 140:230], atol=1e-3)


# ---------------------------------------------------------------- keyframes / tracks
def test_keyframes_interpolate_and_hold():
    a, b = _g(exposure=0.0, saturation=50.0), _g(exposure=2.0, saturation=70.0, grain_enabled=True)
    keys = [(10, a), (20, b)]
    assert anim.evaluate(keys, 0)["params"]["exposure"] == 0.0
    assert anim.evaluate(keys, 30)["params"]["exposure"] == 2.0
    mid = anim.evaluate(keys, 15, ease=False)["params"]
    assert abs(mid["exposure"] - 1.0) < 1e-9 and abs(mid["saturation"] - 60.0) < 1e-9
    assert mid["grain_enabled"] is False          # switches hold the earlier key
    assert abs(anim.evaluate(keys, 15)["params"]["exposure"] - 1.0) < 1e-9   # eased midpoint


def test_keyframe_curves_and_points():
    a, b = gs.default_grade(), gs.default_grade()
    a["curves"]["master"]["points"] = [[0, 0], [0.5, 0.4], [1, 1]]
    b["curves"]["master"]["points"] = [[0, 0], [0.5, 0.6], [1, 1]]
    a["params"]["win1_points"] = "[[0.1,0.1],[0.2,0.1],[0.2,0.2]]"
    b["params"]["win1_points"] = "[[0.3,0.1],[0.4,0.1],[0.4,0.2]]"
    g = anim.interpolate(a, b, 0.5)
    assert abs(g["curves"]["master"]["points"][1][1] - 0.5) < 1e-9
    assert json.loads(g["params"]["win1_points"])[0] == [0.2, 0.1]


def test_tracks_move_windows():
    tr = {1: {0: (0.0, 0.0), 10: (0.1, -0.05)}}
    g = _g(win1_x=0.5, win1_y=0.5, win1_points="[[0.5,0.5],[0.6,0.5],[0.6,0.6]]")
    out = anim.apply_tracks(g, tr, 5)["params"]
    assert abs(out["win1_x"] - 0.55) < 1e-9 and abs(out["win1_y"] - 0.475) < 1e-9
    assert json.loads(out["win1_points"])[0] == pytest.approx([0.55, 0.475])
    back = anim.parse_tracks(anim.dump_tracks(tr))
    assert {f: v[:2] for f, v in back[1].items()} == {f: tuple(v) for f, v in tr[1].items()}
    assert anim.same_grade(g, json.loads(json.dumps(g)))


def test_tracker_follows_moving_blob():
    h, w = 120, 200
    ys, xs = np.mgrid[0:h, 0:w]
    frames = []
    for f in range(12):
        dx, dy = 4 * f, 1.5 * f                                   # the whole object moves
        cx, cy = 60 + dx, 50 + dy
        img = 40 + 180 * np.exp(-(((xs - cx) / 6.0) ** 2 + ((ys - cy) / 9.0) ** 2))
        img += 30 * np.sin((xs - dx) / 7.0) * np.cos((ys - dy) / 5.0)   # texture
        frames.append((f, img.astype(np.uint8)))
    res = tk.track(frames, ((60 + 0.5) / w, (50 + 0.5) / h), size=0.2)
    assert res.lost_at is None and len(res.offsets) == 12
    du, dv = res.offsets[11]
    assert abs(du * w - 44) < 1.0 and abs(dv * h - 16.5) < 1.0



def test_tracker_grows_flat_template_and_reports_flat():
    h, w = 120, 200
    ys, xs = np.mgrid[0:h, 0:w]
    # flat centre, texture further out: the template grows until it sees the texture
    img = np.where((np.abs(xs - 100) < 14) & (np.abs(ys - 60) < 14), 120.0,
                   120 + 60 * np.sin(xs / 4.0) * np.cos(ys / 3.0)).astype(np.uint8)
    res = tk.track([(0, img), (1, img), (2, img)], (100.5 / w, 60.5 / h), size=0.1)
    assert res.lost_at is None and len(res.offsets) == 3 and res.radius > 6
    flat = np.full((h, w), 90, np.uint8)
    res = tk.track([(0, flat), (1, flat)], (0.5, 0.5), size=0.1)
    assert res.lost_at == 0 and res.reason == "flat" and not res.offsets


# ---------------------------------------------------------------- scene cuts
def test_scene_detect_finds_cuts_not_motion():
    rng = np.random.default_rng(3)
    frames = []
    for f in range(90):
        shot = f // 30
        base = [(0.7, 0.4, 0.2), (0.2, 0.5, 0.8), (0.3, 0.7, 0.3)][shot]
        img = np.zeros((36, 64, 3), np.float32) + np.array(base, np.float32)
        x = (f * 2) % 64                                         # moving bar inside each shot
        img[:, x:x + 6] = 0.95
        img += rng.normal(0, 0.01, img.shape).astype(np.float32)
        frames.append(img)
    cuts, n = sd.detect_stream(frames)
    assert cuts == [0, 30, 60] and n == 90
    assert sd.shots(cuts, n) == [(0, 29), (30, 59), (60, 89)]
