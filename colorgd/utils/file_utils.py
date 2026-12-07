"""Safe file helpers: atomic writes, unique names, user folders."""
from __future__ import annotations

import json
import os
import re
import tempfile
from typing import Any, Optional

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, fallback: str = "untitled") -> str:
    name = _INVALID.sub("_", (name or "").strip()).strip(" .")
    return name[:120] or fallback


def unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 1
    while os.path.exists("%s_%03d%s" % (base, i, ext)):
        i += 1
    return "%s_%03d%s" % (base, i, ext)


def atomic_write_text(path: str, text: str) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cgd_", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_json(path: str, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def ensure_not_source(out_path: str, *sources: str) -> None:
    """Refuse to overwrite a source media file."""
    for s in sources:
        if s and os.path.exists(out_path) and os.path.exists(s) and same_file(out_path, s):
            raise ValueError("Export would overwrite the source file: %s" % s)


def human_size(n: Optional[int]) -> str:
    if not n:
        return "-"
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return ("%.0f %s" if unit == "B" else "%.1f %s") % (f, unit)
        f /= 1024.0
    return "%d B" % n


def find_file(name: str, roots, max_depth: int = 4) -> Optional[str]:
    """Relink helper: search ``name`` below each root (bounded depth)."""
    target = name.lower()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        base_depth = root.rstrip("\\/").count(os.sep)
        for dirpath, dirnames, files in os.walk(root):
            if dirpath.count(os.sep) - base_depth >= max_depth:
                dirnames[:] = []
            for f in files:
                if f.lower() == target:
                    return os.path.join(dirpath, f)
    return None
