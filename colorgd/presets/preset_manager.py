"""Preset library: built-in + custom presets stored as versioned JSON files.

Custom presets live in ``<user config>/colorgd/presets/*.json`` and therefore
survive Blender restarts and add-on updates.  Built-in presets are read-only;
duplicating one creates an editable custom copy.
"""
from __future__ import annotations

import copy
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core import grade_schema as gs
from ..core.auto_grade import blend_grades
from ..utils.file_utils import read_json, safe_filename, write_json
from .categories import CATEGORY_KEYS
from .default_presets import DEFAULT_PRESETS

FORMAT = "colorgd-preset"
FORMAT_VERSION = 1
EXT = ".colorgdpreset"


@dataclass
class Preset:
    id: str
    name: str
    category: str = "CUSTOM"
    description: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    curves: Dict[str, Any] = field(default_factory=dict)
    favorite: bool = False
    builtin: bool = False
    created: float = 0.0
    modified: float = 0.0
    path: str = ""

    def grade(self) -> Dict[str, Any]:
        g = gs.default_grade()
        g["params"].update(copy.deepcopy(self.params))
        for k, pts in self.curves.items():
            if isinstance(pts, dict):
                g["curves"][k] = copy.deepcopy(pts)
            else:
                g["curves"][k] = {"points": copy.deepcopy(pts), "smooth": True}
        return gs.normalize_grade(g)

    def to_json(self) -> Dict[str, Any]:
        return {"format": FORMAT, "version": FORMAT_VERSION, "schema": gs.SCHEMA_VERSION,
                "preset": {"id": self.id, "name": self.name, "category": self.category, "description": self.description,
                           "favorite": self.favorite, "created": self.created, "modified": self.modified,
                           "params": self.params, "curves": self.curves}}


def diff_grade(grade: Dict[str, Any]) -> (Dict[str, Any], Dict[str, Any]):
    """Only the values that differ from the defaults (keeps preset files small and readable)."""
    g = gs.normalize_grade(grade)
    params = {k: v for k, v in g["params"].items() if not gs.is_default_value(k, v)}
    params.pop("lut_path", None) if not params.get("lut_path") else None
    curves = {k: c for k, c in g["curves"].items() if not gs.curve_is_identity(k, c)}
    return params, curves


def _from_json(data: Dict[str, Any], path: str = "") -> Optional[Preset]:
    if not isinstance(data, dict):
        return None
    body = data.get("preset", data)
    if data.get("format") not in (None, FORMAT):
        return None
    try:
        g = gs.normalize_grade({"params": body.get("params", {}), "curves": body.get("curves", {})})
        params, curves = diff_grade(g)
        cat = body.get("category", "CUSTOM")
        return Preset(id=str(body.get("id") or uuid.uuid4().hex), name=str(body.get("name") or "Preset")[:64],
                      category=cat if cat in CATEGORY_KEYS else "CUSTOM", description=str(body.get("description", ""))[:400],
                      params=params, curves=curves, favorite=bool(body.get("favorite", False)),
                      created=float(body.get("created", 0) or 0), modified=float(body.get("modified", 0) or 0), path=path)
    except (TypeError, ValueError, AttributeError):
        return None


class PresetManager:
    def __init__(self, folder: str):
        self.folder = folder
        self.presets: Dict[str, Preset] = {}
        self.errors: List[str] = []
        self.reload()

    @property
    def state_path(self) -> str:
        return os.path.join(self.folder, "_state.json")

    def reload(self) -> None:
        self.presets.clear()
        self.errors.clear()
        state = read_json(self.state_path, {}) or {}
        favs = set(state.get("builtin_favorites", []))
        for d in DEFAULT_PRESETS:
            p = Preset(id=d["id"], name=d["name"], category=d["category"], description=d["description"],
                       params=copy.deepcopy(d.get("params", {})),
                       curves={k: {"points": v, "smooth": True} for k, v in d.get("curves", {}).items()},
                       favorite=d["id"] in favs, builtin=True)
            self.presets[p.id] = p
        if os.path.isdir(self.folder):
            for f in sorted(os.listdir(self.folder)):
                if not f.endswith(".json") or f.startswith("_"):
                    continue
                path = os.path.join(self.folder, f)
                p = _from_json(read_json(path, None), path)
                if p is None:
                    self.errors.append("Invalid preset file: %s" % f)
                    continue
                if p.id in self.presets:
                    p.id = uuid.uuid4().hex
                self.presets[p.id] = p

    def _save_state(self) -> None:
        favs = [p.id for p in self.presets.values() if p.builtin and p.favorite]
        write_json(self.state_path, {"builtin_favorites": favs})

    def _write(self, p: Preset) -> None:
        os.makedirs(self.folder, exist_ok=True)
        if not p.path:
            p.path = os.path.join(self.folder, "%s_%s.json" % (safe_filename(p.name, "preset"), p.id[:8]))
        write_json(p.path, p.to_json())

    # -- queries -----------------------------------------------------------------
    def get(self, pid: str) -> Optional[Preset]:
        return self.presets.get(pid)

    def search(self, query: str = "", category: str = "ALL", favorites_only: bool = False) -> List[Preset]:
        q = (query or "").strip().lower()
        out = []
        for p in self.presets.values():
            if category not in ("ALL", "", None) and p.category != category:
                continue
            if favorites_only and not p.favorite:
                continue
            if q and q not in p.name.lower() and q not in p.description.lower():
                continue
            out.append(p)
        return sorted(out, key=lambda p: (not p.favorite, p.builtin is False, p.name.lower()))

    # -- mutations -------------------------------------------------------------------
    def save_custom(self, name: str, grade: Dict[str, Any], category: str = "CUSTOM", description: str = "") -> Preset:
        params, curves = diff_grade(grade)
        now = time.time()
        p = Preset(id=uuid.uuid4().hex, name=(name or "My Preset")[:64], category=category if category in CATEGORY_KEYS else "CUSTOM",
                   description=description, params=params, curves=curves, created=now, modified=now)
        self._write(p)
        self.presets[p.id] = p
        return p

    def update_grade(self, pid: str, grade: Dict[str, Any]) -> Preset:
        p = self._editable(pid)
        p.params, p.curves = diff_grade(grade)
        p.modified = time.time()
        self._write(p)
        return p

    def rename(self, pid: str, name: str, description: Optional[str] = None, category: Optional[str] = None) -> Preset:
        p = self._editable(pid)
        p.name = (name or p.name)[:64]
        if description is not None:
            p.description = description
        if category in CATEGORY_KEYS:
            p.category = category
        p.modified = time.time()
        self._write(p)
        return p

    def duplicate(self, pid: str) -> Preset:
        src = self.presets[pid]
        g = src.grade()
        return self.save_custom("%s Copy" % src.name, g, src.category if not src.builtin else src.category, src.description)

    def delete(self, pid: str) -> None:
        p = self._editable(pid)
        if p.path and os.path.isfile(p.path):
            os.remove(p.path)
        self.presets.pop(pid, None)

    def set_favorite(self, pid: str, value: bool) -> None:
        p = self.presets[pid]
        p.favorite = bool(value)
        if p.builtin:
            self._save_state()
        else:
            self._write(p)

    def export(self, pid: str, path: str) -> str:
        p = self.presets[pid]
        if not path.lower().endswith((EXT, ".json")):
            path += EXT
        data = p.to_json()
        data["preset"]["favorite"] = False
        write_json(path, data)
        return path

    def import_file(self, path: str) -> Preset:
        p = _from_json(read_json(path, None))
        if p is None:
            raise ValueError("Not a valid ColorGD preset: %s" % os.path.basename(path))
        p.id = uuid.uuid4().hex
        p.path = ""
        p.builtin = False
        p.created = p.modified = time.time()
        self._write(p)
        self.presets[p.id] = p
        return p

    def _editable(self, pid: str) -> Preset:
        p = self.presets[pid]
        if p.builtin:
            raise PermissionError("Built-in presets are read-only. Duplicate it to edit.")
        return p


def apply_preset(preset: Preset, current: Dict[str, Any], mode: str = "REPLACE", strength: float = 1.0,
                 keep_io: bool = True) -> Dict[str, Any]:
    """REPLACE: neutral -> preset by ``strength``.  MIX: current -> preset by ``strength``."""
    target = preset.grade()
    if keep_io:
        cur = gs.normalize_grade(current)
        target["params"]["lut_path"] = cur["params"]["lut_path"] if not preset.params.get("lut_path") else target["params"]["lut_path"]
    base = gs.default_grade() if mode == "REPLACE" else current
    if mode == "REPLACE":
        base = gs.default_grade()
        base["params"]["lut_path"] = target["params"]["lut_path"]
    return gs.normalize_grade(blend_grades(base, target, strength))
