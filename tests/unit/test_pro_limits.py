"""Scale / rotation / perspective tracking, automatic chart detection, temporal noise
reduction, dissolve and fade detection."""
import json
import math

import numpy as np
import pytest

from colorgd.core import animation as anim
from colorgd.core import color_chart as cc
from colorgd.core import grade_schema as gs
from colorgd.core import scene_detect as sd
from colorgd.core import temporal_nr as tn
from colorgd.core import tracker as tk


# ---------------------------------------------------------------- tracking
def _render_plane(M, H=240, W=400, rng=None):
    """Textured 160 x 160 plane mapped into the picture by M (plane -> pixel), static textured backdrop."""
    ys, xs = np.mgrid[0:H, 0:W]
    q = np.stack([xs, ys, np.ones_like(xs)], -1).astype(np.float64) @ np.linalg.inv(M).T
    u, v = q[..., 0] / q[..., 2], q[..., 1] / q[..., 2]
    inside = (u >= 0) & (u < 160) & (v >= 0) & (v < 160)
    val = 60 + 100 * (np.sin(u / 5.0) * np.cos(v / 7.0) > 0) + 50 * np.sin(u / 3.1 + v / 4.3)
    img = np.where(inside, val, 30 + 10 * np.sin(xs / 13.0))
    if rng is not None:
        img = img + rng.normal(0, 2, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def _sim(t):
    s, r = 1 + 0.02 * t, math.radians(2.5 * t)
    return np.array([[s * math.cos(r), -s * math.sin(r), 140 + 3 * t], [s * math.sin(r), s * math.cos(r), 50 + t],
                     [0, 0, 1.0]])


def test_region_tracker_follows_scale_and_rotation():
    rng = np.random.default_rng(1)
    frames = [(t, _render_plane(_sim(t), rng=rng)) for t in range(16)]
    c = _sim(0) @ [80, 80, 1]
    res = tk.track_region(frames, ((c[0] + 0.5) / 400, (c[1] + 0.5) / 240), (50 / 400, 50 / 240), "SIMILARITY")
    assert res.lost_at is None and len(res.matrices) == 16
    M = res.matrices[15]
    assert math.sqrt(abs(np.linalg.det(M[:2, :2]))) == pytest.approx(1.30, abs=0.03)
    assert math.degrees(math.atan2(M[1, 0], M[0, 0])) == pytest.approx(37.5, abs=1.5)
    truth = _sim(15) @ np.linalg.inv(_sim(0))
    assert np.abs((M @ [c[0], c[1], 1])[:2] - (truth @ [c[0], c[1], 1])[:2]).max() < 2.5


def test_region_tracker_perspective():
    def per(t):
        P = np.eye(3)
        P[2, 0], P[2, 1] = 0.0008 * t, 0.0004 * t
        return _sim(t) @ P
    frames = [(t, _render_plane(per(t))) for t in range(12)]
    c = per(0) @ [80, 80, 1]
    c = c / c[2]
    res = tk.track_region(frames, ((c[0] + 0.5) / 400, (c[1] + 0.5) / 240), (50 / 400, 50 / 240), "PERSPECTIVE")
    assert res.lost_at is None
    M, truth = res.matrices[11], per(11) @ np.linalg.inv(per(0))
    for q in ([20, 20], [140, 20], [140, 140], [20, 140]):
        p = per(0) @ [q[0], q[1], 1]
        a, b = M @ (p / p[2]), truth @ (p / p[2])
        assert np.abs(a[:2] / a[2] - b[:2] / b[2]).max() < 3.0


def _shift_rot(tx, ty, deg=0.0):
    r = math.radians(deg)
    C = np.array([[1, 0, -80], [0, 1, -80], [0, 0, 1.0]])
    return np.array([[math.cos(r), -math.sin(r), tx], [math.sin(r), math.cos(r), ty], [0, 0, 1.0]]) @ C


def _track_err(mats, post=None):
    frames = []
    for t, Mt in enumerate(mats):
        im = _render_plane(Mt, rng=np.random.default_rng(t))
        frames.append((t, post(t, im) if post else im))
    c = mats[0] @ [80, 80, 1]
    res = tk.track_region(frames, ((c[0] + 0.5) / 400, (c[1] + 0.5) / 240), (50 / 400, 50 / 240), "SIMILARITY")
    last = len(mats) - 1
    truth = mats[last] @ np.linalg.inv(mats[0])
    M = res.matrices.get(last)
    err = None if M is None else float(np.abs((M @ c)[:2] / (M @ c)[2] - (truth @ c)[:2]).max())
    return res, err


def test_region_tracker_fast_steady_turn():
    # 11 deg per frame: far more than any single-frame limit, but steady, so it is predicted
    res, err = _track_err([_shift_rot(200, 120, 11 * t) for t in range(14)])
    assert res.lost_at is None and err < 2.0


def test_region_tracker_recovers_after_whip_jump():
    res, err = _track_err([_shift_rot(180 + 2 * t + (90 if t >= 6 else 0), 120) for t in range(12)])
    assert res.lost_at is None and err < 2.0


def _hblur(im, k=13):
    a = np.pad(im.astype(float), ((0, 0), (k // 2, k // 2)), mode="edge")
    c = np.c_[np.zeros(len(a)), np.cumsum(a, 1)]
    return ((c[:, k:] - c[:, :-k]) / k).astype(np.uint8)


def test_region_tracker_bridges_motion_blur_and_occlusion():
    mats = [_shift_rot(180 + 4 * t, 120) for t in range(14)]
    res, err = _track_err(mats, lambda t, im: _hblur(im) if t in (4, 5, 6) else im)
    assert res.lost_at is None and err < 2.0
    hidden = lambda t, im: np.full_like(im, 30) if t in (8, 9) else im  # noqa: E731
    res, err = _track_err(mats, hidden)
    assert res.lost_at is None and err < 2.0
    assert set(res.matrices) == set(range(14))          # hidden frames are filled in
    mid = res.matrices[9] @ mats[0] @ [80, 80, 1]
    assert abs(mid[0] / mid[2] - (180 + 36)) < 2.0


def test_region_tracker_stops_when_gone():
    mats = [_shift_rot(180 + 4 * t, 120) for t in range(14)]
    res, _ = _track_err(mats, lambda t, im: np.full_like(im, 30) if t >= 5 else im)
    assert res.lost_at == 5 and res.reason in ("lost", "cut")


_OTHER_SHOT = np.kron(np.random.default_rng(21).random((30, 50)) * 255, np.ones((8, 8))).astype(np.uint8)


def test_region_tracker_stops_at_a_cut():
    """Found on real footage: after a cut, a few points still "matched" unrelated texture and the
    window flew on through the next shot. It must stop at the cut."""
    mats = [_shift_rot(180 + 4 * t, 120) for t in range(14)]
    for mode in ("SIMILARITY", "PERSPECTIVE"):
        frames = [(t, _render_plane(M, rng=np.random.default_rng(t)) if t < 5 else _OTHER_SHOT)
                  for t, M in enumerate(mats)]
        c = mats[0] @ [80, 80, 1]
        res = tk.track_region(frames, ((c[0] + 0.5) / 400, (c[1] + 0.5) / 240), (50 / 400, 50 / 240), mode)
        assert res.lost_at == 5 and res.reason == "cut" and max(res.matrices) == 4


def test_point_tracker_stops_at_a_cut():
    mats = [_shift_rot(180 + 2 * t, 120) for t in range(10)]
    frames = [(t, _render_plane(M, rng=np.random.default_rng(t)) if t < 6 else _OTHER_SHOT)
              for t, M in enumerate(mats)]
    c = mats[0] @ [80, 80, 1]
    res = tk.track(frames, ((c[0] + 0.5) / 400, (c[1] + 0.5) / 240), 0.2)
    assert res.lost_at == 6 and res.reason == "cut"


def test_scene_changed_ignores_motion_and_light():
    im = _render_plane(_shift_rot(180, 120), rng=np.random.default_rng(1))
    moved = _render_plane(_shift_rot(196, 124, 3.0), rng=np.random.default_rng(2))
    darker = (im * 0.6).astype(np.uint8)
    assert not tk.scene_changed(im, moved) and not tk.scene_changed(im, darker)
    assert tk.scene_changed(im, _OTHER_SHOT)


def test_region_tracker_flat_area():
    flat = np.full((120, 200), 100, np.uint8)
    res = tk.track_region([(0, flat), (1, flat)], (0.5, 0.5), (0.1, 0.1))
    assert res.lost_at == 0 and res.reason == "flat"


def _g(**kw):
    g = gs.default_grade()
    g["params"].update(kw)
    return g


def test_track_samples_scale_rotate_and_invert():
    asp = 16 / 9
    tr = anim.Track({0: (0.0, 0.0, 1.0, 0.0), 10: (0.1, 0.0, 2.0, 90.0)}, aspect=asp)
    g = _g(win1_x=0.5, win1_y=0.5, win1_w=0.2, win1_h=0.1, win1_rot=10.0,
           win1_points=json.dumps([[0.6, 0.5], [0.5, 0.6]]))
    p = anim.apply_tracks(g, {1: tr}, 10)["params"]
    assert p["win1_x"] == pytest.approx(0.6) and p["win1_w"] == pytest.approx(0.4)
    assert p["win1_rot"] == pytest.approx(100.0)
    pts = json.loads(p["win1_points"])
    # (0.6, 0.5): 0.1 to the right in u = 0.1 * asp in square space; x2, turned 90 deg -> straight up
    assert pts[0] == pytest.approx([0.6, 0.5 + 2 * 0.1 * asp], abs=1e-6)
    smp = anim.track_sample(tr, 10)
    back = anim.untrack_point(smp, (0.5, 0.5), asp, *pts[1])
    assert back == pytest.approx((0.5, 0.6), abs=1e-6)
    # interpolated half way
    assert anim.track_sample(tr, 5) == pytest.approx((0.05, 0.0, 1.5, 45.0))
    # round trip through JSON keeps aspect and samples
    rt = anim.parse_tracks(anim.dump_tracks({1: tr}))[1]
    assert rt.aspect == pytest.approx(asp, abs=1e-5) and rt[10] == pytest.approx((0.1, 0.0, 2.0, 90.0))


def test_decompose_matches_sample_matrix():
    asp = 1.5
    smp = (0.05, -0.02, 1.3, 25.0)
    M = anim.sample_matrix(smp, (0.4, 0.6), asp)
    assert anim.decompose(M, (0.4, 0.6), asp) == pytest.approx(smp, abs=1e-4)
    H = np.array([[1.1, 0.05, 0.01], [0.02, 0.95, 0.03], [0.1, -0.05, 1.0]])
    full = anim.decompose(H, (0.4, 0.6), asp, perspective=True)
    assert len(full) == 13
    g = _g(win1_x=0.4, win1_y=0.6, win1_points=json.dumps([[0.3, 0.5], [0.5, 0.7]]))
    p = anim.apply_tracks(g, {1: anim.Track({3: full}, aspect=asp)}, 3)["params"]
    for (x, y), q in zip([[0.3, 0.5], [0.5, 0.7]], json.loads(p["win1_points"])):
        assert q == pytest.approx(list(anim.apply_matrix(H / H[2, 2], x, y)), abs=1e-6)


# ---------------------------------------------------------------- chart detection
def _chart_scene(Hm, W=1280, H=720, rng=None, clutter=True):
    ys, xs = np.mgrid[0:H, 0:W]
    q = np.stack([xs + 0.5, ys + 0.5, np.ones_like(xs, float)], -1) @ np.linalg.inv(Hm).T
    s, t = q[..., 0] / q[..., 2], q[..., 1] / q[..., 2]
    img = np.zeros((H, W, 3))
    img[:] = 0.2 + 0.1 * np.sin(xs / 17.0)[..., None] * np.array([1, 0.5, 0.2])
    if clutter:   # floor tiles: another lattice of squares
        img[((xs // 40 + ys // 40) % 2 == 0) & (xs < W // 4)] = [0.5, 0.45, 0.4]
    img[(s >= -0.15) & (s < 6.15) & (t >= -0.15) & (t < 4.15)] = 0.015
    col, row = np.floor(s).astype(int), np.floor(t).astype(int)
    fs, ft = s - col, t - row
    m = (s >= 0) & (s < 6) & (t >= 0) & (t < 4) & (fs > 0.1) & (fs < 0.9) & (ft > 0.1) & (ft < 0.9)
    cast = np.array([[0.75, 0.08, 0], [0.05, 0.85, 0.05], [0, 0.1, 1.05]]) * 0.7
    img[m] = (cc.REFERENCE_LINEAR @ cast.T)[(row * 6 + col)[m]]
    if rng is not None:
        img += rng.normal(0, 0.004, img.shape)
    return np.clip(img, 0, None)


@pytest.mark.parametrize("ang,per,scale", [(0, 0, 60), (20, 0, 55), (-10, 0.0006, 50), (180, 0, 50), (5, 0, 28)])
def test_chart_detect(ang, per, scale):
    a = math.radians(ang)
    A = np.array([[scale * math.cos(a), scale * math.sin(a), 600], [scale * math.sin(a), -scale * math.cos(a), 450],
                  [0, 0, 1]])
    P = np.eye(3)
    P[2, 0] = per
    Hm = A @ P
    img = _chart_scene(Hm, rng=np.random.default_rng(2))
    cor = cc.detect(img)
    for (u, v), (s_, t_) in zip(cor, ((0, 0), (6, 0), (6, 4), (0, 4))):
        q = Hm @ [s_, t_, 1]
        assert math.hypot((u - q[0] / q[2] / 1280) * 1280, (v - q[1] / q[2] / 720) * 720) < 3.0
    assert cc.calibrate(cc.sample(img, cor)).de_after < 0.5


def _corner_err(cor, Hm, W, H):
    e = 0.0
    for (u, v), (s_, t_) in zip(cor, ((0, 0), (6, 0), (6, 4), (0, 4))):
        q = Hm @ [s_, t_, 1]
        e = max(e, math.hypot((u - q[0] / q[2] / W) * W, (v - q[1] / q[2] / H) * H))
    return e


@pytest.mark.parametrize("A", [
    [[55, 0, 1280 - 4.6 * 55], [0, -55, 450], [0, 0, 1]],      # right two columns cut off
    [[-55, 0, 4.6 * 55], [0, 55, 200], [0, 0, 1]],             # upside down, cut by the left edge
    [[0, 55, 500], [55, 0, 720 - 4.6 * 55], [0, 0, 1]],        # turned 90 deg, cut by the bottom edge
])
def test_chart_detect_cut_off_by_frame_edge(A):
    A = np.array(A, float)
    img = _chart_scene(A, rng=np.random.default_rng(4), clutter=False)
    cor = cc.detect(img)
    assert _corner_err(cor, A, 1280, 720) < 4.0
    cal = cc.calibrate(cc.sample(img, cor))
    assert 12 <= cal.used < 24 and cal.de_after < 0.6


def test_chart_detect_with_covered_patches():
    A = np.array([[60, 0, 500], [0, -60, 450], [0, 0, 1.0]])
    img = _chart_scene(A, rng=np.random.default_rng(5))
    for col, row in ((2, 1), (3, 1)):          # a finger over two patches
        q = A @ [col + 0.5, row + 0.5, 1]
        img[int(q[1]) - 20:int(q[1]) + 20, int(q[0]) - 20:int(q[0]) + 20] = [0.6, 0.35, 0.3]
    cor = cc.detect(img)
    assert _corner_err(cor, A, 1280, 720) < 3.0
    cal = cc.calibrate(cc.sample(img, cor))
    assert cal.used == 22 and set(cal.ignored) == {cc.NAMES[8], cc.NAMES[9]} and cal.de_after < 0.6


def test_chart_detect_small_chart_in_large_frame():
    W, H = 3840, 2160
    A = np.array([[22, 0, 2500], [0, -22, 1500], [0, 0, 1.0]])   # 132 x 88 px chart in UHD
    img = _chart_scene(A, W=W, H=H, rng=np.random.default_rng(6), clutter=False)
    cor = cc.detect(img)
    assert _corner_err(cor, A, W, H) < 4.0


def test_chart_detect_reports_missing_chart():
    rng = np.random.default_rng(3)
    img = 0.3 + 0.1 * rng.random((360, 640, 3))
    with pytest.raises(cc.ChartError):
        cc.detect(img)


# ---------------------------------------------------------------- temporal NR
def _pan_clip(n=7, noise=0.03, dtype=np.float32):
    rng = np.random.default_rng(0)
    H, W = 270, 480
    ys, xs = np.mgrid[0:H, 0:W]
    tex = np.kron(rng.random((H // 8 + 2, (W + 64) // 8 + 2)), np.ones((8, 8)))[:H, :W + 64]
    clean, noisy = [], []
    for t in range(n):
        b = 0.45 + 0.2 * (tex[ys, (xs + 4 * t) % tex.shape[1]] - 0.5) * 2
        img = np.stack([b, b * 0.9, b * 0.8], -1)
        obj = (xs - 150 - 15 * t) ** 2 + (ys - 135) ** 2 < 35 ** 2      # something moving across
        img[obj] = [0.9, 0.2, 0.2]
        clean.append(img)
        nz = np.clip(img + rng.normal(0, noise, img.shape), 0, 1)
        noisy.append((nz * 65535 + 0.5).astype(np.uint16) if dtype == np.uint16 else nz.astype(np.float32))
    return clean, noisy, (xs, ys)


def test_temporal_nr_reduces_noise_without_smearing_motion():
    clean, noisy, (xs, ys) = _pan_clip()
    assert tn.shift_between(noisy[3], noisy[4]) == (4, 0)
    out = tn.denoise(noisy, 3, 0.8, 0.05, True)
    e0, e1 = np.abs(noisy[3] - clean[3]).mean(), np.abs(out - clean[3]).mean()
    assert e1 < 0.5 * e0
    obj = (xs - 195) ** 2 + (ys - 135) ** 2 < 25 ** 2
    assert np.abs(out - clean[3])[obj].mean() < np.abs(noisy[3] - clean[3])[obj].mean()   # no smear
    no_mc = tn.denoise(noisy, 3, 0.8, 0.05, False)
    assert np.abs(no_mc - clean[3]).mean() > e1                                         # motion compensation helps


def test_temporal_nr_integer_frames_and_window_order():
    _clean, noisy, _ = _pan_clip(n=6, dtype=np.uint16)
    out = tn.denoise(noisy, 2, 0.8, 0.05)
    assert out.dtype == np.uint16 and out.shape == noisy[2].shape
    s = tn.settings(_g(tnr_enabled=True, tnr_frames="1")["params"])
    assert s == (1, 0.8, 0.05, True) and tn.settings(_g()["params"]) is None
    win = tn.Window(lambda f: s if f >= 2 else None, 0)
    got = []
    for i, fr in enumerate(noisy):
        got += win.push(i, fr)
    got += win.flush()
    assert [i for i, _f in got] == list(range(6))
    assert got[0][1] is noisy[0] and got[3][1] is not noisy[3]     # off before frame 2, on after


# ---------------------------------------------------------------- dissolves and fades
def _shot(kind, t, xs, ys):
    if kind == "A":
        b = 0.5 + 0.3 * np.sin((xs + 2 * t) / 9.0) * np.cos(ys / 7.0)
        return np.stack([b, b * 0.7, b * 0.4], -1)
    if kind == "B":
        b = 0.4 + 0.3 * np.sin((xs // 20 + ys // 20) * 1.0 + 0.05 * t)
        return np.stack([b * 0.3, b * 0.8, b], -1)
    b = 0.5 + 0.4 * np.sin(xs / 15.0 + ys / 11.0 + 0.1 * t)
    return np.stack([b, b * 0.4, b * 0.8], -1)


def test_dissolve_and_fade_detected():
    rng = np.random.default_rng(5)
    ys, xs = np.mgrid[0:90, 0:160]
    fr = [_shot("A", t, xs, ys) for t in range(40)]
    for k in range(12):
        a = (k + 1) / 13
        fr.append((1 - a) * _shot("A", 40 + k, xs, ys) + a * _shot("B", k, xs, ys))
    fr += [_shot("B", 12 + t, xs, ys) for t in range(40)]
    fr += [_shot("B", 52 + k, xs, ys) * (1 - (k + 1) / 9) for k in range(8)]
    fr += [np.zeros((90, 160, 3))] * 4
    fr += [_shot("C", k, xs, ys) * ((k + 1) / 9) for k in range(8)]
    fr += [_shot("C", 8 + t, xs, ys) * (1 + 0.03 * t) for t in range(40)]      # exposure ramp: not a cut
    sigs = [sd.frame_signature(np.clip(f + rng.normal(0, 0.01, f.shape), 0, 1)) for f in fr]
    cuts = sd.detect(sigs)
    tr = sd.transitions(sigs, cuts)
    kinds = [t[0] for t in tr]
    assert kinds == ["DISSOLVE", "FADE"]
    assert abs(tr[0][3] - 46) <= 2 and abs(tr[1][3] - 102) <= 2
    b = sd.boundaries(cuts, tr, len(fr))
    assert len(b) == 3


def test_no_transitions_in_moving_shot():
    rng = np.random.default_rng(9)
    ys, xs = np.mgrid[0:90, 0:160]
    tex = np.kron(rng.random((40, 70)), np.ones((8, 8)))
    sigs = []
    for t in range(70):
        p = tex[40:130, 4 * t:4 * t + 160]
        img = np.stack([p, p * 0.8, p * 0.6], -1) * (1 + 0.5 * np.sin(t / 15))
        sigs.append(sd.frame_signature(np.clip(img + rng.normal(0, 0.02, img.shape), 0, 1)))
    assert sd.transitions(sigs, sd.detect(sigs)) == []


def test_fade_at_start_does_not_split():
    rng = np.random.default_rng(4)
    tex = np.kron(rng.random((14, 40)), np.ones((8, 8)))

    def pic(t):
        p = tex[10:100, 2 * t:2 * t + 160]          # a textured, panning shot (a pure sine wave would be
        return np.stack([p, p * 0.8, p * 0.6], -1)  # a mix of its own shifted copies)
    fr = [np.zeros((90, 160, 3))] * 5 + [pic(k) * ((k + 1) / 8) for k in range(8)]
    fr += [pic(8 + t) for t in range(30)]
    sigs = [sd.frame_signature(f) for f in fr]
    assert sd.transitions(sigs, sd.detect(sigs)) == []


_TEX = np.kron(np.random.default_rng(11).random((14, 60)), np.ones((8, 8)))


def _pan(t, ys, xs):
    """A textured panning shot. (A panning pure sine wave is avoided on purpose: a shifted sine
    is exactly a mix of two other shifted copies, so it is indistinguishable from a dissolve.)"""
    p = _TEX[5:95, 2 * t:2 * t + 160]
    return np.stack([p, p * 0.8, p * 0.6], -1)


_TEX2 = np.kron(np.random.default_rng(12).random((30, 30)), np.ones((6, 6)))


def _pan2(t, ys, xs):
    p = _TEX2[t:t + 90, 10:170]                  # another textured shot, tilting
    return np.stack([p * 0.4, p * 0.7, p], -1)


def _sigs(fr, seed=6):
    rng = np.random.default_rng(seed)
    return [sd.frame_signature(np.clip(f + rng.normal(0, 0.01, f.shape), 0, 1)) for f in fr]


@pytest.mark.parametrize("n", [3, 4, 6])
def test_short_dissolve_detected(n):
    ys, xs = np.mgrid[0:90, 0:160]
    fr = [_pan(t, ys, xs) for t in range(30)]
    fr += [(1 - (k + 1) / (n + 1)) * _pan(30 + k, ys, xs) + (k + 1) / (n + 1) * _shot("B", k, xs, ys)
           for k in range(n)]
    fr += [_shot("B", n + t, xs, ys) for t in range(30)]
    sigs = _sigs(fr)
    cuts = sd.detect(sigs)
    tr = sd.transitions(sigs, cuts)
    assert [t[0] for t in tr] == ["DISSOLVE"]
    assert abs(tr[0][3] - (30 + n / 2)) <= 1.5
    assert sd.kept_cuts(cuts, tr) == []
    assert len(sd.boundaries(cuts, tr, len(fr))) == 2


@pytest.mark.parametrize("shape", ["left_to_right", "top_down", "iris"])
def test_wipe_detected(shape):
    ys, xs = np.mgrid[0:90, 0:160]
    n = 12
    fr = [_pan(t, ys, xs) for t in range(30)]
    for k in range(n):
        p = (k + 1) / (n + 1)
        if shape == "left_to_right":
            m = xs < p * 160
        elif shape == "top_down":
            m = ys < p * 90
        else:
            m = np.hypot(xs - 80, ys - 45) < p * 92
        fr.append(np.where(m[..., None], _pan2(k, ys, xs), _pan(30 + k, ys, xs)))
    fr += [_pan2(n + t, ys, xs) for t in range(30)]
    sigs = _sigs(fr)
    cuts = sd.detect(sigs)
    tr = sd.transitions(sigs, cuts)
    assert [t[0] for t in tr] == ["WIPE"], tr
    assert abs(tr[0][3] - (30 + n / 2)) <= 2.5
    assert len(sd.boundaries(cuts, tr, len(fr))) == 2


def test_hard_cut_is_not_a_short_dissolve():
    ys, xs = np.mgrid[0:90, 0:160]
    fr = [_pan(t, ys, xs) for t in range(30)] + [_shot("B", t, xs, ys) for t in range(30)]
    sigs = _sigs(fr)
    cuts = sd.detect(sigs)
    tr = sd.transitions(sigs, cuts)
    assert tr == [] and sd.kept_cuts(cuts, tr) == [30]


def test_temporal_nr_follows_local_motion():
    # a textured object moves across a static textured background: the camera does not move,
    # so only the block motion field can line the object up in the neighbouring frames
    H, W = 270, 480
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

    def scene(t):
        ox, oy = 150 + 6 * t, 120 + 2 * t
        obj = ((xx - ox) / 60) ** 2 + ((yy - oy) / 45) ** 2 < 1
        bg = 0.4 + 0.15 * np.sin(xx / 9.0) * np.cos(yy / 11.0)
        return np.where(obj, 0.5 + 0.2 * np.sin((xx - ox) / 5.0) * np.sin((yy - oy) / 6.0), bg), obj
    rng = np.random.default_rng(0)
    clean = [scene(t)[0] for t in range(5)]
    noisy = [np.repeat((c + rng.normal(0, 0.03, c.shape))[..., None], 3, -1).astype(np.float32) for c in clean]
    obj = scene(2)[1]
    inner = obj & ~((((xx - 162) / 50) ** 2 + ((yy - 124) / 35) ** 2) >= 1)
    before = np.abs(noisy[2][..., 0] - clean[2])
    out = tn.denoise(noisy, 2, 1.0, 0.05, True)
    err = np.abs(out[..., 0] - clean[2])
    assert err[inner].mean() < 0.65 * before[inner].mean()        # the moving object is denoised too
    assert err[~obj].mean() < 0.6 * before[~obj].mean()
    field, bs = tn.local_motion(tn._luma_k(noisy[2], 1), tn._luma_k(noisy[4], 1))
    cy, cx = int(124 // bs), int(162 // bs)
    assert np.allclose(field[cy, cx], (12, 4), atol=2.5)            # 2 frames later: +12, +4 pixels


def test_plausible_quad_rejects_folds_and_slivers():
    sq = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], float)
    wide = np.array([[0, 0], [40, 0], [40, 4], [0, 4]], float)          # a thin window is fine
    assert tk._plausible_quad(sq, sq) and tk._plausible_quad(wide * [1, 1.2], wide)
    assert tk._plausible_quad(np.array([[0, 0], [10, 1], [9, 9], [1, 10]], float), sq)   # mild perspective
    assert not tk._plausible_quad(np.array([[0, 0], [10, 0], [0, 10], [10, 10]], float), sq)   # folded
    assert not tk._plausible_quad(np.array([[0, 0], [10, 0], [5.5, 1], [4.5, 1]], float), sq)  # sliver


def test_noise_sigma_measures_grain_not_detail():
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:240, 0:320]
    pic = (0.5 + 0.2 * np.sin(xx / 7.0) * np.cos(yy / 11.0)).astype(np.float32)
    assert tn.noise_sigma(pic) < 0.004
    for s in (0.01, 0.03):
        assert abs(tn.noise_sigma(pic + rng.normal(0, s, pic.shape).astype(np.float32)) - s) < 0.25 * s


def test_temporal_nr_does_not_blur_texture_it_cannot_line_up():
    """Found on real footage (leaves in wind): fine texture moving a little differently in every
    frame averaged into mush, three times further from the clean picture than the noisy frame.
    Now it stays close to it (this blocky texture makes the noise estimate high, so a little of the
    mush remains here; on the real clip the result was never worse than the noisy frame)."""
    rng = np.random.default_rng(4)
    tex = np.kron(rng.random((44, 58)), np.ones((3, 3))).astype(np.float32)   # leaf-sized detail, not grain
    yy, xx = np.mgrid[0:120, 0:160]
    clean, frames = None, []
    for t in range(5):
        # non-rigid sub-pixel wobble: no block vector can line it up
        ox = 0.6 * np.sin(yy / 5.0 + 1.7 * t) + 3
        oy = 0.6 * np.cos(xx / 6.0 + 2.3 * t) + 3
        x0, y0 = np.floor(xx + ox).astype(int), np.floor(yy + oy).astype(int)
        fx, fy = (xx + ox - x0), (yy + oy - y0)
        im = (tex[y0, x0] * (1 - fx) * (1 - fy) + tex[y0, x0 + 1] * fx * (1 - fy)
              + tex[y0 + 1, x0] * (1 - fx) * fy + tex[y0 + 1, x0 + 1] * fx * fy).astype(np.float32)
        rgb = np.stack([im] * 3, -1)
        if t == 2:
            clean = rgb.copy()
        frames.append(np.clip(rgb + rng.normal(0, 0.01, rgb.shape).astype(np.float32), 0, 1))
    out = tn.denoise(frames, 2, 0.8, 0.05, True)
    before = float(np.sqrt(((frames[2] - clean) ** 2).mean()))
    after = float(np.sqrt(((out - clean) ** 2).mean()))
    assert after <= before * 1.25
