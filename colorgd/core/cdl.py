"""ASC CDL (Color Decision List) interchange.  Pure Python / numpy, no ``bpy``.

* Reads ``.cdl`` (ColorDecisionList), ``.cc`` (ColorCorrection) and ``.ccc``
  (ColorCorrectionCollection) XML files, with or without the ASC namespace.
* Writes the same three formats.
* ``fit_from_primaries`` converts ColorGD's Lift / Gamma / Gain / Offset /
  Contrast / Saturation into the closest Slope / Offset / Power / Saturation
  (least squares on a colour grid) and reports the remaining error, because the
  two models are not identical.

Math (no-clamp style, as OCIO ``CDL_NO_CLAMP``):
    v   = in * slope + offset
    v   = v ** power            (only where v >= 0)
    out = luma + sat * (v - luma)   with Rec.709 luma weights
The CDL is applied in ColorGD's working space at the start of the Primaries node.
"""
from __future__ import annotations

import copy
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

KEYS = tuple("cdl_%s_%s" % (k, c) for k in ("slope", "offset", "power") for c in "rgb") + ("cdl_sat",)
NS = "urn:ASC:CDL:v1.01"
FORMATS = (("CDL", ".cdl", "ColorDecisionList"), ("CC", ".cc", "ColorCorrection"),
           ("CCC", ".ccc", "ColorCorrectionCollection"))
# primaries keys the fit replaces (everything else in the Primaries node is kept)
FIT_KEYS = tuple("%s_%s" % (w, c) for w in ("lift", "gamma", "gain", "offset") for c in "rgbm") + \
    ("contrast", "pivot", "saturation", "lum_mix")


class CDLError(Exception):
    pass


@dataclass
class CDL:
    slope: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    power: Tuple[float, float, float] = (1.0, 1.0, 1.0)
    sat: float = 1.0
    id: str = ""
    description: List[str] = field(default_factory=list)

    def to_params(self) -> Dict[str, float]:
        out = {}
        for k, vals in (("slope", self.slope), ("offset", self.offset), ("power", self.power)):
            for c, v in zip("rgb", vals):
                out["cdl_%s_%s" % (k, c)] = float(v)
        out["cdl_sat"] = float(self.sat)
        return out

    @classmethod
    def from_params(cls, p: Dict[str, Any], id: str = "") -> "CDL":
        g = lambda k: tuple(float(p["cdl_%s_%s" % (k, c)]) for c in "rgb")  # noqa: E731
        return cls(g("slope"), g("offset"), g("power"), float(p["cdl_sat"]), id)

    def is_identity(self) -> bool:
        return (np.allclose(self.slope, 1) and np.allclose(self.offset, 0) and np.allclose(self.power, 1)
                and abs(self.sat - 1) < 1e-9)


# ---------------------------------------------------------------------------
def apply(rgb: np.ndarray, cdl: CDL) -> np.ndarray:
    c = np.asarray(rgb, dtype=np.float64)
    v = c * np.asarray(cdl.slope) + np.asarray(cdl.offset)
    v = np.where(v >= 0, np.power(np.maximum(v, 0.0), np.asarray(cdl.power)), v)
    y = (v[..., 0] * 0.2126 + v[..., 1] * 0.7152 + v[..., 2] * 0.0722)[..., None]
    return y + cdl.sat * (v - y)


# ---------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el, name):
    for ch in el.iter():
        if _local(ch.tag) == name:
            return ch
    return None


def _floats(text, n, what) -> Tuple[float, ...]:
    try:
        vals = tuple(float(x) for x in (text or "").replace(",", " ").split())
    except ValueError:
        raise CDLError("Invalid number in <%s>" % what)
    if len(vals) != n:
        raise CDLError("<%s> needs %d values, found %d" % (what, n, len(vals)))
    return vals


def _parse_cc(cc) -> CDL:
    sop = _find(cc, "SOPNode")
    satn = _find(cc, "SatNode")
    if sop is None and satn is None:
        raise CDLError("ColorCorrection without SOPNode / SatNode")
    out = CDL(id=cc.get("id", "") or "")
    if sop is not None:
        for name in ("Slope", "Offset", "Power"):
            el = _find(sop, name)
            if el is not None:
                setattr(out, name.lower(), _floats(el.text, 3, name))
        out.description = [d.text.strip() for d in sop if _local(d.tag) == "Description" and d.text]
    if satn is not None:
        el = _find(satn, "Saturation")
        if el is not None:
            out.sat = _floats(el.text, 1, "Saturation")[0]
    if min(out.power) <= 0:
        raise CDLError("Power must be greater than 0")
    if min(out.slope) < 0 or out.sat < 0:
        raise CDLError("Slope and Saturation must not be negative")
    return out


def parse(text: str) -> List[CDL]:
    """All colour corrections in a .cdl / .cc / .ccc document, in file order."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise CDLError("Not a valid CDL XML file: %s" % exc)
    if _local(root.tag) == "ColorCorrection":
        return [_parse_cc(root)]
    ccs = [el for el in root.iter() if _local(el.tag) == "ColorCorrection"]
    if not ccs:
        raise CDLError("No ColorCorrection found")
    return [_parse_cc(cc) for cc in ccs]


def load(path: str) -> List[CDL]:
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return parse(f.read())
    except OSError as exc:
        raise CDLError("Cannot read %s: %s" % (os.path.basename(path), exc))


def _fmt(vals: Sequence[float]) -> str:
    return " ".join("%.6f" % v for v in vals)


def _cc_element(cdl: CDL, parent=None):
    cc = ET.Element("ColorCorrection") if parent is None else ET.SubElement(parent, "ColorCorrection")
    if cdl.id:
        cc.set("id", cdl.id)
    sop = ET.SubElement(cc, "SOPNode")
    for d in cdl.description:
        ET.SubElement(sop, "Description").text = d
    ET.SubElement(sop, "Slope").text = _fmt(cdl.slope)
    ET.SubElement(sop, "Offset").text = _fmt(cdl.offset)
    ET.SubElement(sop, "Power").text = _fmt(cdl.power)
    sat = ET.SubElement(cc, "SatNode")
    ET.SubElement(sat, "Saturation").text = "%.6f" % cdl.sat
    return cc


def dumps(cdls: Sequence[CDL], fmt: str = "CDL") -> str:
    if not cdls:
        raise CDLError("Nothing to write")
    if fmt == "CC":
        root = _cc_element(cdls[0])
        root.set("xmlns", NS)
    elif fmt == "CCC":
        root = ET.Element("ColorCorrectionCollection", xmlns=NS)
        for c in cdls:
            _cc_element(c, root)
    else:
        root = ET.Element("ColorDecisionList", xmlns=NS)
        for c in cdls:
            _cc_element(c, ET.SubElement(root, "ColorDecision"))
    _indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def save(path: str, cdls: Sequence[CDL], fmt: str = "CDL") -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dumps(cdls, fmt))


def _indent(el, level=0):
    pad = "\n" + "    " * level
    if len(el):
        el.text = pad + "    "
        for ch in el:
            _indent(ch, level + 1)
        ch.tail = pad
    if level and not (el.tail or "").strip():
        el.tail = pad


def safe_id(name: str) -> str:
    base = os.path.splitext(os.path.basename(name))[0] or "shot"
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in base)


# ---------------------------------------------------------------------------
@dataclass
class FitResult:
    cdl: CDL
    rms: float       # remaining error (working-space units, 0..1)
    max_err: float


def _grid(n=9) -> np.ndarray:
    v = np.linspace(0.0, 1.0, n)
    r, g, b = np.meshgrid(v, v, v, indexing="ij")
    return np.stack([r, g, b], -1).reshape(-1, 3)


def fit_from_primaries(grade: Dict[str, Any], iterations: int = 30) -> FitResult:
    """Closest CDL to the representable part of the Primaries node (see FIT_KEYS)."""
    from . import grade_schema as gs
    from .color_pipeline import op_primaries
    from .param_layout import PackContext, pack_grade
    g = copy.deepcopy(gs.normalize_grade(grade))
    target_grade = gs.default_grade()
    for k in FIT_KEYS:
        target_grade["params"][k] = g["params"][k]
    for k in KEYS:  # the CDL node already in use is part of what is fitted
        target_grade["params"][k] = g["params"][k]
    P = pack_grade(target_grade, PackContext()).params
    x_in = _grid().astype(np.float32)
    target = op_primaries(x_in, P).astype(np.float64)
    xin = x_in.astype(np.float64)

    def model(x):
        return apply(xin, CDL(tuple(x[0:3]), tuple(x[3:6]), tuple(x[6:9]), float(x[9])))

    x = np.array([1, 1, 1, 0, 0, 0, 1, 1, 1, 1], dtype=np.float64)
    lo = np.array([0, 0, 0, -1, -1, -1, 0.05, 0.05, 0.05, 0])
    hi = np.array([10, 10, 10, 1, 1, 1, 10, 10, 10, 4])
    r = (target - model(x)).reshape(-1)
    lam = 1e-3
    for _ in range(iterations):
        J = np.empty((r.size, x.size))
        for j in range(x.size):
            e = 1e-5
            x2 = x.copy()
            x2[j] += e
            J[:, j] = (model(x2) - model(x)).reshape(-1) / e
        A = J.T @ J
        dx = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-9), J.T @ r)
        xn = np.clip(x + dx, lo, hi)
        rn = (target - model(xn)).reshape(-1)
        if rn @ rn < r @ r:
            x, r = xn, rn
            lam = max(1e-6, lam * 0.3)
            if np.sqrt(np.mean(r * r)) < 1e-6:
                break
        else:
            lam *= 10.0
            if lam > 1e8:
                break
    cdl = CDL(tuple(float(v) for v in x[0:3]), tuple(float(v) for v in x[3:6]),
              tuple(float(v) for v in x[6:9]), float(x[9]))
    return FitResult(cdl, float(np.sqrt(np.mean(r * r))), float(np.abs(r).max()))
