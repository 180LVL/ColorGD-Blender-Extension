"""All ColorGD operators."""
from . import ops_auto, ops_export, ops_grade, ops_media, ops_presets, ops_project, ops_secondary, ops_studio, ops_tools

MODULES = (ops_studio, ops_media, ops_grade, ops_presets, ops_auto, ops_export, ops_project, ops_tools, ops_secondary)


def classes():
    out = []
    for m in MODULES:
        out.extend(m.CLASSES)
    return out
