"""Writes examples/example_project.colorgd (portable: media paths are relative)."""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from colorgd.presets.preset_manager import PresetManager  # noqa: E402
from colorgd.project import project_manager as prj  # noqa: E402

ex = os.path.join(ROOT, "examples")
lib = PresetManager(tempfile.mkdtemp())
look = {p.name: p for p in lib.presets.values()}


def media(name, kind, space, preset, rng=None):
    g = look[preset].grade()
    m = {"uid": name.split(".")[0][-12:], "path": os.path.join(ex, "media", name), "kind": kind,
         "input_space": space, "input_assumed": True, "current_frame": 0,
         "range_in": 0, "range_out": rng or 0, "grade": prj.compact_grade(g)}
    return m


project = {
    "name": "ColorGD Example",
    "media": [media("colorgd_test_scene.png", "IMAGE", "SRGB", "Cinematic Teal & Orange"),
              media("colorgd_test_clip.mp4", "VIDEO", "REC709", "Warm Golden Hour", 99)],
    "media_index": 0,
    "working_space": "DISPLAY",
    "viewer_display": "SRGB",
    "snapshots": {"A": "", "B": "", "C": ""},
    "export": {},
}
path = prj.save_project(os.path.join(ex, "example_project"), project)
with open(path) as fh:
    data = json.load(fh)
for m in data["media"]:  # keep only the portable relative path
    m["path"] = m["rel_path"]
with open(path, "w") as fh:
    json.dump(data, fh, indent=2)
print(path)
