import os
import shutil

import numpy as np

from colorgd.core import grade_schema as gs
from colorgd.core import scopes
from colorgd.project import project_manager as prj
import parity_cases as pc


def _project(media_path):
    g = gs.default_grade()
    g["params"]["contrast"] = 1.2
    return {"media": [{"path": media_path, "name": os.path.basename(media_path), "grade": prj.compact_grade(g)}]}


def test_save_load_and_relative_relink(tmp_path):
    proj_dir = tmp_path / "job"
    (proj_dir / "media").mkdir(parents=True)
    clip = proj_dir / "media" / "shot.png"
    clip.write_bytes(b"x")
    path = prj.save_project(str(proj_dir / "grade"), _project(str(clip)))
    assert path.endswith(prj.EXT)
    moved = tmp_path / "moved"
    shutil.move(str(proj_dir), str(moved))
    data = prj.load_project(str(moved / "grade.colorgd"))
    m = data["media"][0]
    assert not m["missing"]
    assert os.path.normcase(m["path"]) == os.path.normcase(str(moved / "media" / "shot.png"))
    assert prj.expand_grade(m["grade"])["params"]["contrast"] == 1.2


def test_missing_media_reported(tmp_path):
    path = prj.save_project(str(tmp_path / "p"), _project(str(tmp_path / "gone.png")))
    data = prj.load_project(path)
    assert data["media"][0]["missing"] and data["missing"]


def test_relink_by_search_root(tmp_path):
    path = prj.save_project(str(tmp_path / "p"), _project(str(tmp_path / "a" / "clip.mov")))
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "clip.mov").write_bytes(b"x")
    data = prj.load_project(path, [str(tmp_path / "elsewhere")])
    assert not data["media"][0]["missing"]


def test_rejects_foreign_and_newer_files(tmp_path):
    import json
    import pytest
    p = tmp_path / "x.colorgd"
    p.write_text(json.dumps({"format": "other"}))
    with pytest.raises(ValueError):
        prj.load_project(str(p))
    p.write_text(json.dumps({"format": prj.FORMAT, "version": 99}))
    with pytest.raises(ValueError, match="newer"):
        prj.load_project(str(p))


def test_recent_list(tmp_path):
    r = prj.RecentList(str(tmp_path / "recent.json"))
    for i in range(prj.MAX_RECENT + 3):
        r.add("p%d" % i)
    r.add("p5")
    items = r.items()
    assert items[0] == "p5" and len(items) == prj.MAX_RECENT and items.count("p5") == 1
    r.clear()
    assert r.items() == []


def test_recovery_roundtrip(tmp_path):
    p = str(tmp_path / "rec.json")
    prj.write_recovery(p, {"media": []})
    assert prj.read_recovery(p)["media"] == []
    assert prj.read_recovery(str(tmp_path / "none.json")) is None


def test_scopes_shapes_and_histogram():
    img = np.clip(pc.test_image(120, 60), 0, 1)
    for mode in ("WAVEFORM", "PARADE", "VECTORSCOPE"):
        d = scopes.compute_all(img, mode)
        assert d["image"].ndim == 3 and np.isfinite(d["image"]).all()
    h = scopes.compute_all(img, "HISTOGRAM")["hist"]
    assert h.shape[0] == 4 and np.isfinite(h).all()
