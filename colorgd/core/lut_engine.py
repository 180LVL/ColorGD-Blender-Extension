""".cube LUT loading, writing and the reference (CPU) LUT interpolation.

Table layout (shared with the GPU texture):
* 3D: ``table[b, g, r, 3]`` - red changes fastest, exactly like the .cube file.
  The GPU texture is ``table.reshape(N, N*N, 3)`` i.e. texel (r + N*g, b).
* 1D: ``table[N, 3]``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..utils.concurrency import Lock

F32 = np.float32
LUT_EXTENSIONS = (".cube",)


class LUTError(Exception):
    pass


@dataclass
class LUTData:
    path: str
    title: str
    kind: str  # "1D" or "3D"
    size: int
    table: np.ndarray
    domain_min: Tuple[float, float, float]
    domain_max: Tuple[float, float, float]


def parse_cube(path: str) -> LUTData:
    title = os.path.splitext(os.path.basename(path))[0]
    size3 = size1 = 0
    dmin = [0.0, 0.0, 0.0]
    dmax = [1.0, 1.0, 1.0]
    values: List[List[float]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                head = parts[0].upper()
                if head == "TITLE":
                    title = line[5:].strip().strip('"') or title
                elif head == "LUT_3D_SIZE":
                    size3 = int(parts[1])
                elif head == "LUT_1D_SIZE":
                    size1 = int(parts[1])
                elif head == "DOMAIN_MIN":
                    dmin = [float(v) for v in parts[1:4]]
                elif head == "DOMAIN_MAX":
                    dmax = [float(v) for v in parts[1:4]]
                elif head in ("LUT_1D_INPUT_RANGE", "LUT_3D_INPUT_RANGE"):
                    lo, hi = float(parts[1]), float(parts[2])
                    dmin, dmax = [lo] * 3, [hi] * 3
                elif head[0].isdigit() or head[0] in "-+.":
                    values.append([float(v) for v in parts[:3]])
    except OSError as exc:
        raise LUTError("Cannot read LUT: %s" % exc)
    except (ValueError, IndexError) as exc:
        raise LUTError("Malformed .cube file: %s" % exc)
    data = np.asarray(values, dtype=F32)
    if size3:
        if size3 < 2 or size3 > 129:
            raise LUTError("Unsupported 3D LUT size %d" % size3)
        if data.shape[0] != size3 ** 3:
            raise LUTError("3D LUT expects %d entries, found %d" % (size3 ** 3, data.shape[0]))
        return LUTData(path, title, "3D", size3, data.reshape(size3, size3, size3, 3), tuple(dmin), tuple(dmax))
    if size1:
        if data.shape[0] != size1 or size1 < 2:
            raise LUTError("1D LUT expects %d entries, found %d" % (size1, data.shape[0]))
        return LUTData(path, title, "1D", size1, data.reshape(size1, 3), tuple(dmin), tuple(dmax))
    raise LUTError("No LUT_3D_SIZE or LUT_1D_SIZE found")


_cache: Dict[str, Tuple[float, LUTData]] = {}
_lock = Lock()


def load_lut(path: str) -> Optional[LUTData]:
    """Cached loader. Returns ``None`` for an empty path, raises LUTError on bad files."""
    if not path:
        return None
    path = os.path.abspath(path)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        raise LUTError("LUT file not found: %s" % path)
    with _lock:
        hit = _cache.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
    lut = parse_cube(path)
    with _lock:
        _cache[path] = (mtime, lut)
    return lut


def write_cube(path: str, table: np.ndarray, title: str = "ColorGD") -> None:
    n = table.shape[0]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write('TITLE "%s"\n' % title.replace('"', "'"))
        fh.write("# Created with ColorGD\n")
        fh.write("LUT_3D_SIZE %d\n" % n)
        fh.write("DOMAIN_MIN 0.0 0.0 0.0\nDOMAIN_MAX 1.0 1.0 1.0\n")
        flat = table.reshape(-1, 3)
        fh.write("\n".join("%.6f %.6f %.6f" % (r, g, b) for r, g, b in flat))
        fh.write("\n")
    os.replace(tmp, path)


def identity_lattice(n: int) -> np.ndarray:
    """(N, N, N, 3) identity table in [b, g, r] order."""
    v = np.linspace(0.0, 1.0, n, dtype=F32)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")
    return np.stack([r, g, b], axis=-1).astype(F32)


def scan_folder(folder: str) -> List[str]:
    out: List[str] = []
    if not folder or not os.path.isdir(folder):
        return out
    for root, _dirs, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(LUT_EXTENSIONS):
                out.append(os.path.join(root, f))
        if len(out) > 2000:
            break
    return sorted(out, key=lambda p: os.path.basename(p).lower())


# ---------------------------------------------------------------------------
# Reference interpolation (mirrors GLSL ``lut_trilinear`` / ``lut_tetra``)
# ---------------------------------------------------------------------------
def apply_1d(x01: np.ndarray, table: np.ndarray) -> np.ndarray:
    n = table.shape[0]
    out = np.empty_like(x01)
    for ch in range(3):
        p = x01[..., ch] * F32(n - 1)
        i0 = np.minimum(np.floor(p).astype(np.int32), n - 2)
        f = p - i0.astype(F32)
        v0 = table[i0, ch]
        v1 = table[i0 + 1, ch]
        out[..., ch] = v0 + (v1 - v0) * f
    return out


def apply_3d(x01: np.ndarray, table: np.ndarray, tetrahedral: bool) -> np.ndarray:
    n = table.shape[0]
    p = x01 * F32(n - 1)
    i0 = np.minimum(np.floor(p).astype(np.int32), n - 2)
    f = (p - i0.astype(F32)).astype(F32)
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    r1, g1, b1 = r0 + 1, g0 + 1, b0 + 1
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]

    def L(r, g, b):
        return table[b, g, r]

    c000 = L(r0, g0, b0)
    c111 = L(r1, g1, b1)
    if not tetrahedral:
        c100, c010, c001 = L(r1, g0, b0), L(r0, g1, b0), L(r0, g0, b1)
        c110, c101, c011 = L(r1, g1, b0), L(r1, g0, b1), L(r0, g1, b1)
        c00 = c000 + (c100 - c000) * fr
        c10 = c010 + (c110 - c010) * fr
        c01 = c001 + (c101 - c001) * fr
        c11 = c011 + (c111 - c011) * fr
        c0 = c00 + (c10 - c00) * fg
        c1 = c01 + (c11 - c01) * fg
        return (c0 + (c1 - c0) * fb).astype(F32)
    c100, c010, c001 = L(r1, g0, b0), L(r0, g1, b0), L(r0, g0, b1)
    c110, c101, c011 = L(r1, g1, b0), L(r1, g0, b1), L(r0, g1, b1)
    o1 = (1 - fr) * c000 + (fr - fg) * c100 + (fg - fb) * c110 + fb * c111  # r > g > b
    o2 = (1 - fr) * c000 + (fr - fb) * c100 + (fb - fg) * c101 + fg * c111  # r > b >= g
    o3 = (1 - fb) * c000 + (fb - fr) * c001 + (fr - fg) * c101 + fg * c111  # b >= r > g
    o4 = (1 - fb) * c000 + (fb - fg) * c001 + (fg - fr) * c011 + fr * c111  # b > g >= r
    o5 = (1 - fg) * c000 + (fg - fb) * c010 + (fb - fr) * c011 + fr * c111  # g >= b > r
    o6 = (1 - fg) * c000 + (fg - fr) * c010 + (fr - fb) * c110 + fb * c111  # g >= r >= b
    rg, gb, rb = fr > fg, fg > fb, fr > fb
    bg = fb > fg
    br = fb > fr
    out = np.where(rg, np.where(gb, o1, np.where(rb, o2, o3)),
                   np.where(bg, o4, np.where(br, o5, o6)))
    return out.astype(F32)
