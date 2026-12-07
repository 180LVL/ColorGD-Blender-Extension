import numpy as np

from colorgd.core import adjustment_stack as stack
from colorgd.core import curves
from colorgd.core import grade_schema as gs


def test_default_grade_is_all_defaults():
    g = gs.default_grade()
    assert all(gs.is_default_value(k, v) for k, v in g["params"].items())
    assert all(gs.curve_is_identity(k, c) for k, c in g["curves"].items())


def test_normalize_drops_unknown_and_clamps():
    g = gs.normalize_grade({"params": {"not_a_param": 3, "saturation": 1e9, "gain_m": "x"}, "curves": {"bogus": {}}})
    assert "not_a_param" not in g["params"]
    assert g["params"]["saturation"] == gs.param("saturation").max
    assert g["params"]["gain_m"] == gs.param("gain_m").default
    assert "bogus" not in g["curves"]


def test_curve_identity_and_interpolation():
    xs = np.linspace(0, 1, 101, dtype=np.float32)
    assert np.allclose(curves.evaluate([[0, 0], [1, 1]], xs), xs, atol=1e-6)
    pts = [[0, 0], [0.5, 0.7], [1, 1]]
    ys = curves.evaluate(pts, xs)
    assert abs(float(ys[50]) - 0.7) < 1e-5
    assert np.all(np.diff(ys) >= -1e-6)  # monotone input -> no overshoot


def test_insert_point_sorted():
    pts = [[0, 0], [1, 1]]
    i = curves.insert_point(pts, 0.3, 0.4)
    assert pts[i] == [0.3, 0.4] or tuple(pts[i]) == (0.3, 0.4)
    assert [p[0] for p in pts] == sorted(p[0] for p in pts)


def test_node_reorder_and_reset():
    g = gs.default_grade()
    p = g["params"]
    a = p["stack_order_a"].split(",")
    assert not stack.move(p, "WB", -1)          # fixed nodes do not move
    assert not stack.move(p, a[0], -1)          # cannot move past the start
    assert stack.move(p, a[1], -1)
    assert p["stack_order_a"].split(",")[:2] == [a[1], a[0]]
    p["gain_m"] = 1.4
    p["saturation"] = 80
    stack.reset_node(g, "PRIMARIES")
    assert p["gain_m"] == gs.param("gain_m").default
    assert p["saturation"] == gs.param("saturation").default


def test_copy_paste_node():
    g = gs.default_grade()
    g["params"]["mix_red_sat"] = 40
    data = stack.copy_node(g, "MIXER")
    h = gs.default_grade()
    stack.paste_node(h, data)
    assert h["params"]["mix_red_sat"] == 40
