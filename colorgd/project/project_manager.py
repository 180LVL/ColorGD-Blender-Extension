"""ColorGD project files (.colorgd, JSON) - media paths, colour settings, grades,
snapshots and export settings.  Includes media relinking and grade recovery."""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from ..core import grade_schema as gs
from ..presets.preset_manager import diff_grade
from ..utils.file_utils import find_file, read_json, write_json

FORMAT = "colorgd-project"
FORMAT_VERSION = 1
EXT = ".colorgd"
MAX_RECENT = 12


def compact_grade(grade: Dict[str, Any]) -> Dict[str, Any]:
    params, curves = diff_grade(grade)
    return {"params": params, "curves": curves}


def expand_grade(data: Dict[str, Any]) -> Dict[str, Any]:
    return gs.normalize_grade(data or {})


def save_project(path: str, project: Dict[str, Any]) -> str:
    if not path.lower().endswith(EXT):
        path += EXT
    folder = os.path.dirname(os.path.abspath(path))
    data = dict(project)
    data["format"] = FORMAT
    data["version"] = FORMAT_VERSION
    data["schema"] = gs.SCHEMA_VERSION
    data["modified"] = time.time()
    data.setdefault("created", data["modified"])
    media = []
    for m in project.get("media", []):
        m = dict(m)
        p = m.get("path", "")
        try:
            m["rel_path"] = os.path.relpath(p, folder) if p else ""
        except ValueError:  # different drive on Windows
            m["rel_path"] = ""
        media.append(m)
    data["media"] = media
    write_json(path, data)
    return path


def load_project(path: str, search_roots: Optional[List[str]] = None) -> Dict[str, Any]:
    data = read_json(path, None)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("Not a ColorGD project: %s" % os.path.basename(path))
    if int(data.get("version", 1)) > FORMAT_VERSION:
        raise ValueError("Project was saved by a newer ColorGD version")
    folder = os.path.dirname(os.path.abspath(path))
    missing = []
    for m in data.get("media", []):
        resolved = resolve_media_path(m.get("path", ""), m.get("rel_path", ""), folder, search_roots or [])
        m["missing"] = resolved is None
        if resolved:
            m["path"] = resolved
        else:
            missing.append(m.get("path", ""))
    data["missing"] = missing
    return data


def resolve_media_path(path: str, rel: str, project_dir: str, roots: List[str]) -> Optional[str]:
    if path and os.path.isfile(path):
        return path
    if rel:
        cand = os.path.normpath(os.path.join(project_dir, rel))
        if os.path.isfile(cand):
            return cand
    name = os.path.basename(path or rel)
    if name:
        found = find_file(name, [project_dir] + list(roots))
        if found:
            return found
    return None


class RecentList:
    def __init__(self, path: str):
        self.path = path

    def items(self) -> List[str]:
        data = read_json(self.path, []) or []
        return [p for p in data if isinstance(p, str)]

    def add(self, item: str) -> None:
        items = [p for p in self.items() if os.path.normcase(p) != os.path.normcase(item)]
        items.insert(0, item)
        write_json(self.path, items[:MAX_RECENT])

    def clear(self) -> None:
        write_json(self.path, [])


def write_recovery(path: str, project: Dict[str, Any]) -> None:
    data = dict(project)
    data["format"] = FORMAT
    data["version"] = FORMAT_VERSION
    data["recovery_time"] = time.time()
    write_json(path, data)


def read_recovery(path: str) -> Optional[Dict[str, Any]]:
    data = read_json(path, None)
    if isinstance(data, dict) and data.get("format") == FORMAT:
        return data
    return None
