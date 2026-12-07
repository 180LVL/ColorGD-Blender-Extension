import os

import numpy as np
import pytest

from colorgd.core import lut_engine as le
from colorgd.core import color_pipeline as cp
from colorgd.core.param_layout import PackContext, pack_grade
import parity_cases as pc


def test_write_parse_roundtrip(tmp_path):
    t = le.identity_lattice(9)
    p = str(tmp_path / "id.cube")
    le.write_cube(p, t, "Identity")
    lut = le.parse_cube(p)
    assert lut.kind == "3D" and lut.size == 9 and lut.title == "Identity"
    assert np.allclose(lut.table, t, atol=1e-6)


@pytest.mark.parametrize("tetra", [False, True])
def test_identity_lattice_is_identity(tetra):
    rng = np.random.default_rng(3)
    x = rng.random((500, 3)).astype(np.float32)
    y = le.apply_3d(x, le.identity_lattice(17), tetra)
    assert np.allclose(y, x, atol=1e-5)


def test_1d_lut(tmp_path):
    p3, p1 = pc.write_test_luts(str(tmp_path))
    lut = le.parse_cube(p1)
    assert lut.kind == "1D" and lut.size == 64
    x = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]], np.float32)
    y = le.apply_1d(x, lut.table)
    assert np.allclose(y[1], 1.0, atol=1e-5)


@pytest.mark.parametrize("body,msg", [
    ("LUT_3D_SIZE 2\n0 0 0\n1 1 1\n", "expects"),
    ("TITLE \"x\"\n0 0 0\n", "No LUT"),
    ("LUT_3D_SIZE 2\n0 0 zz\n", "Malformed"),
])
def test_malformed_luts_raise(tmp_path, body, msg):
    p = tmp_path / "bad.cube"
    p.write_text(body)
    with pytest.raises(le.LUTError, match=msg):
        le.parse_cube(str(p))


def test_identity_lut_in_pipeline(tmp_path):
    p = str(tmp_path / "id33.cube")
    le.write_cube(p, le.identity_lattice(33))
    img = np.clip(pc.test_image(64, 36), 0, 1)
    base = cp.render(img, pack_grade(pc.build_grade({}, {}), PackContext(width=64, height=36)), threads=1)
    out = cp.render(img, pack_grade(pc.build_grade({"lut_path": p}, {}), PackContext(width=64, height=36)), threads=1)
    assert np.abs(out - base).max() < 2e-3
