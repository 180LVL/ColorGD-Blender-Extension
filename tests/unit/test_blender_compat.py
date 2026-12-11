"""Source checks for the oldest supported Blender (4.2, Python 3.11)."""
import ast
import pathlib

PKG = pathlib.Path(__file__).resolve().parents[2] / "colorgd"
SCOPED = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda)


def _future_annotations(tree):
    return any(isinstance(n, ast.ImportFrom) and n.module == "__future__"
               and any(a.name == "annotations" for a in n.names) for n in tree.body)


def test_property_annotations_have_no_inner_scopes():
    """With ``from __future__ import annotations`` Blender evaluates a property's annotation text.
    On Python 3.11 a comprehension or lambda there runs in its own scope and cannot see the
    module's names, so registering fails in Blender 4.2-4.5 (NameError) while 5.x works.
    Item lists and callbacks must be module-level names instead."""
    bad = []
    for path in sorted(PKG.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if not _future_annotations(tree):
            continue
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            for st in cls.body:
                if isinstance(st, ast.AnnAssign) and any(isinstance(n, SCOPED) for n in ast.walk(st.annotation)):
                    bad.append("%s:%d %s.%s" % (path.relative_to(PKG), st.lineno, cls.name,
                                                getattr(st.target, "id", "?")))
    assert not bad, bad


def test_manifest_minimum_is_4_2():
    text = (PKG / "blender_manifest.toml").read_text(encoding="utf-8")
    assert 'blender_version_min = "4.2.0"' in text
