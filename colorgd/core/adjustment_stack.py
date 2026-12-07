"""Adjustment stack operations on grade dicts (reorder, reset, copy/paste)."""
from __future__ import annotations

import copy
from typing import Any, Dict, List

from . import grade_schema as gs

# parameter groups owned by each node (for Reset / Copy of a single node)
NODE_PARAM_GROUPS = {
    "INPUT": (),
    "WB": ("wb",),
    "HDR": ("hdr",),
    "PRIMARIES": ("primaries",),
    "LOG": ("log",),
    "CURVES": (),
    "MIXER": ("mixer",),
    "QUALIFIER": ("qualifier",),
    "LUT": ("lut",),
    "LOOK": (),
    "FX": (),
    "OUTPUT": (),
}
NODE_EXTRA_KEYS = {
    "LOOK": [d.key for d in gs.PARAMS if d.key.startswith(("split_", "tint_", "filmlook_"))],
    "FX": [d.key for d in gs.PARAMS if d.key.startswith(("vignette_", "grain_", "glow_", "bloom_", "halation_",
                                                         "sharpen_", "softness_"))] + ["midtone_detail"],
}
NODE_CURVES = {"CURVES": gs.CURVE_KEYS}


def node_keys(node: str) -> List[str]:
    keys = [d.key for d in gs.PARAMS if d.group in NODE_PARAM_GROUPS.get(node, ())]
    keys += NODE_EXTRA_KEYS.get(node, [])
    if node == "PRIMARIES":
        keys = [k for k in keys if k != "midtone_detail"]
    return keys


def order(grade: Dict[str, Any], group: str) -> List[str]:
    key = "stack_order_a" if group == "A" else "stack_order_b"
    return gs.normalize_grade(grade)["params"][key].split(",")


def group_of(node: str) -> str:
    if node in gs.STACK_GROUP_A:
        return "A"
    if node in gs.STACK_GROUP_B:
        return "B"
    return ""


def move(params: Dict[str, Any], node: str, direction: int) -> bool:
    grp = group_of(node)
    if not grp:
        return False
    key = "stack_order_a" if grp == "A" else "stack_order_b"
    items = params[key].split(",")
    i = items.index(node)
    j = i + direction
    if j < 0 or j >= len(items):
        return False
    items[i], items[j] = items[j], items[i]
    params[key] = ",".join(items)
    return True


def display_order(params: Dict[str, Any]) -> List[str]:
    a = params["stack_order_a"].split(",")
    b = params["stack_order_b"].split(",")
    return ["INPUT", "WB", "HDR"] + a + b + ["FX", "OUTPUT"]


def reset_node(grade: Dict[str, Any], node: str) -> None:
    for k in node_keys(node):
        grade["params"][k] = copy.deepcopy(gs.param(k).default)
        if gs.param(k).kind == "color":
            grade["params"][k] = list(gs.param(k).default)
    if node in NODE_CURVES:
        defaults = gs.default_curves()
        for c in NODE_CURVES[node]:
            grade["curves"][c] = defaults[c]


def copy_node(grade: Dict[str, Any], node: str) -> Dict[str, Any]:
    data = {"node": node, "params": {k: copy.deepcopy(grade["params"][k]) for k in node_keys(node)}}
    if node in NODE_CURVES:
        data["curves"] = {c: copy.deepcopy(grade["curves"][c]) for c in NODE_CURVES[node]}
    return data


def paste_node(grade: Dict[str, Any], data: Dict[str, Any]) -> None:
    for k, v in data.get("params", {}).items():
        if gs.has_param(k):
            grade["params"][k] = gs.clamp_value(gs.param(k), v)
    for c, v in data.get("curves", {}).items():
        grade["curves"][c] = copy.deepcopy(v)
