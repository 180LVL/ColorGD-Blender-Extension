import json
import os

import numpy as np
import pytest

from colorgd.core import color_pipeline as cp
from colorgd.core import grade_schema as gs
from colorgd.core.param_layout import PackContext, pack_grade
from colorgd.presets import preset_manager as pm
from colorgd.presets.default_presets import DEFAULT_PRESETS
import parity_cases as pc


def test_at_least_15_unique_builtins():
    ids = [d["id"] for d in DEFAULT_PRESETS]
    assert len(ids) >= 15 and len(set(ids)) == len(ids)


def test_every_builtin_is_valid_and_not_neutral(tmp_path):
    m = pm.PresetManager(str(tmp_path))
    img = pc.test_image(64, 36)
    base = cp.render(img, pack_grade(gs.default_grade(), PackContext(width=64, height=36)), threads=1)
    for p in m.presets.values():
        g = p.grade()
        out = cp.render(img, pack_grade(g, PackContext(width=64, height=36)), threads=1)
        assert np.isfinite(out).all(), p.name
        assert np.abs(out - base).mean() > 1e-3, "preset %s does nothing" % p.name


def test_custom_preset_lifecycle(tmp_path):
    m = pm.PresetManager(str(tmp_path))
    g = gs.default_grade()
    g["params"]["saturation"] = 70
    p = m.save_custom("Mine", g, description="d")
    assert os.path.isfile(p.path)
    m2 = pm.PresetManager(str(tmp_path))
    assert m2.get(p.id).grade()["params"]["saturation"] == 70
    m2.rename(p.id, "Renamed")
    d = m2.duplicate(p.id)
    assert d.id != p.id and d.name == "Renamed Copy"
    m2.delete(p.id)
    assert not os.path.isfile(p.path)
    assert pm.PresetManager(str(tmp_path)).get(p.id) is None


def test_builtins_are_read_only_but_favoritable(tmp_path):
    m = pm.PresetManager(str(tmp_path))
    bid = DEFAULT_PRESETS[0]["id"]
    with pytest.raises(PermissionError):
        m.delete(bid)
    m.set_favorite(bid, True)
    assert pm.PresetManager(str(tmp_path)).get(bid).favorite


def test_export_import_roundtrip(tmp_path):
    m = pm.PresetManager(str(tmp_path / "lib"))
    bid = DEFAULT_PRESETS[1]["id"]
    path = m.export(bid, str(tmp_path / "shared"))
    assert path.endswith(pm.EXT)
    p = m.import_file(path)
    assert not p.builtin
    assert p.grade() == m.get(bid).grade()


def test_invalid_import_rejected(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"format": "something-else"}))
    m = pm.PresetManager(str(tmp_path / "lib"))
    with pytest.raises(ValueError):
        m.import_file(str(bad))


def test_corrupt_preset_file_reported_not_fatal(tmp_path):
    (tmp_path / "broken.json").write_text("{not json")
    m = pm.PresetManager(str(tmp_path))
    assert len(m.presets) == len(DEFAULT_PRESETS)
    assert m.errors


def test_apply_strength(tmp_path):
    m = pm.PresetManager(str(tmp_path))
    p = m.get(DEFAULT_PRESETS[0]["id"])
    zero = pm.apply_preset(p, gs.default_grade(), "REPLACE", 0.0)
    full = pm.apply_preset(p, gs.default_grade(), "REPLACE", 1.0)
    assert zero["params"] == gs.default_grade()["params"]
    for k, v in p.params.items():
        if isinstance(v, float):
            assert abs(full["params"][k] - v) < 1e-6


def test_search(tmp_path):
    m = pm.PresetManager(str(tmp_path))
    name = DEFAULT_PRESETS[2]["name"]
    assert any(p.name == name for p in m.search(name[:5]))
    assert m.search("zzzz-no-match") == []
