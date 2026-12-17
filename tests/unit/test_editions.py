"""The two editions: the full one (colorgd/) and the Blender Extensions one
(colorgd/ with the modules of store_edition/colorgd swapped in)."""
import ast
import importlib
import pathlib
import sys
import zipfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import build_release as br  # noqa: E402

STORE = ROOT / "store_edition" / "colorgd"
# tuning constants of the threaded implementation that nothing else uses
INTERNAL = {"media/frame_provider.py": {"CATCH_UP"}}


def _public(path):
    """Top-level public names of a module, and the public methods of its classes."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names, methods = set(), {}
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and not n.name.startswith("_"):
            names.add(n.name)
            if isinstance(n, ast.ClassDef):
                methods[n.name] = {m.name for m in n.body if isinstance(m, ast.FunctionDef)
                                   and (not m.name.startswith("_") or m.name == "__init__")}
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                if isinstance(t, ast.Name) and not t.id.startswith("_"):
                    names.add(t.id)
        elif isinstance(n, ast.ImportFrom) and n.level == 1:   # re-exports (full video_io)
            names.update(x for x in (a.asname or a.name for a in n.names) if not x.startswith("_"))
    return names, methods


def _full_public(arc):
    names, methods = _public(ROOT / "colorgd" / arc)
    if arc == "media/video_io.py":   # the full edition re-exports ffmpeg_tools' classes
        _n, m = _public(ROOT / "colorgd" / "media" / "ffmpeg_tools.py")
        methods.update({k: v for k, v in m.items() if k in names})
    return names, methods


@pytest.mark.parametrize("arc", sorted(p.relative_to(STORE).as_posix() for p in STORE.rglob("*.py")
                                       if p.name != "blender_encode_worker.py"))
def test_store_module_has_the_full_interface(arc):
    full_names, full_methods = _full_public(arc)
    names, methods = _public(STORE / arc)
    missing = sorted(full_names - names - INTERNAL.get(arc, set()))
    assert not missing, (arc, missing)
    for cls, ms in full_methods.items():
        lost = sorted(ms - methods.get(cls, set()))
        assert not lost, (arc, cls, lost)


def test_store_edition_has_no_threads_and_no_external_tools():
    """extensions.blender.org: no threading / queue, no dependency on external programs."""
    files = br.edition_files("store")
    br.check_store(files)          # exits on a violation
    assert "media/ffmpeg_tools.py" not in files
    assert files["edition.py"].endswith(str(pathlib.Path("store_edition/colorgd/edition.py")))
    assert files["media/blender_encode_worker.py"]


def test_full_edition_is_the_repository_package():
    files = br.edition_files("full")
    assert all(pathlib.Path(p).is_relative_to(ROOT / "colorgd") for p in files.values())
    assert "media/ffmpeg_tools.py" in files and "media/blender_encode_worker.py" not in files


def test_only_utils_concurrency_imports_threads():
    """Every other module goes through utils.concurrency, which the store edition replaces."""
    rx = br.STORE_FORBIDDEN[0][0]
    allowed = {"utils/concurrency.py", "utils/jobs.py", "media/frame_provider.py", "media/video_export.py",
               "media/ffmpeg_tools.py"}
    bad = [a for a, p in br.edition_files("full").items()
           if a.endswith(".py") and a not in allowed and rx.search(br.payload(p).decode("utf-8"))]
    assert not bad, bad


def test_zip_text_files_use_lf(tmp_path):
    out = tmp_path / "t.zip"
    br.write_zip(str(out), br.edition_files("store"))
    with zipfile.ZipFile(out) as z:
        crlf = [n for n in z.namelist() if n.endswith((".py", ".toml", ".md")) and b"\r\n" in z.read(n)]
    assert not crlf, crlf


def test_manifest_has_only_the_sequencer_tag():
    text = (ROOT / "colorgd" / "blender_manifest.toml").read_text(encoding="utf-8")
    assert 'tags = ["Sequencer"]' in text


def _load_store(name):
    """Import a bpy-free store module under the colorgd package (then restore the full one)."""
    spec = importlib.util.spec_from_file_location("colorgd." + name, STORE / (name.replace(".", "/") + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_store_jobs_run_on_the_calling_thread_latest_wins():
    import threading
    jobs = _load_store("utils.jobs")
    r = jobs.JobRunner()
    seen = []
    r.submit("a", lambda: 1, seen.append)
    r.submit("a", lambda: (threading.current_thread().name, 2), seen.append)   # replaces the queued "a"
    r.submit("b", lambda: 3, seen.append)
    assert r.busy() and r.busy("a") and not r.busy("c")
    while r.busy():
        r.poll_results()
    assert seen == [(threading.current_thread().name, 2), 3]
    r.submit("c", lambda: 1 / 0, seen.append)    # a failing job is logged, not raised
    r.poll_results()
    assert not r.busy() and seen[-1] == 3


def test_store_concurrency_is_serial():
    c = _load_store("utils.concurrency")
    assert c.THREADED is False and c.worker_count() == 1
    assert c.parallel_map(lambda x: x * 2, [1, 2, 3]) == [2, 4, 6]
    e = c.Event()
    assert not e.is_set()
    e.set()
    assert e.is_set()
    with c.Lock():
        pass


def test_cpu_render_is_the_same_serial_and_threaded():
    import numpy as np
    from colorgd.core import color_pipeline as cp
    from colorgd.core import grade_schema as gs
    from colorgd.core.param_layout import PackContext, pack_grade
    rng = np.random.default_rng(3)
    img = rng.random((64, 96, 3), dtype=np.float32)
    g = gs.default_grade()
    g["params"].update(saturation=70.0, contrast=1.2)
    pk = pack_grade(g, PackContext(width=96, height=64))
    assert np.array_equal(cp.render(img, pk, 0, threads=1), cp.render(img, pk, 0, threads=4))


def test_docs_keep_only_their_edition(tmp_path):
    md = tmp_path / "x.md"
    md.write_bytes(b"a\r\n<!-- edition:full -->\r\nFULL\r\n<!-- /edition -->\r\n"
                   b"<!-- edition:store -->\r\nSTORE\r\n<!-- /edition -->\r\nb\r\n")
    assert br.payload(str(md), "full") == b"a\nFULL\nb\n"
    assert br.payload(str(md), "store") == b"a\nSTORE\nb\n"


def test_store_docs_name_no_external_tools():
    files = br.edition_files("store")
    for arc in ("docs/USER_MANUAL.md", "docs/RELEASE_NOTES.md", "docs/THIRD_PARTY.md"):
        text = br.payload(files[arc], "store").decode("utf-8")
        assert "ffmpeg.org" not in text and "ffprobe" not in text.lower(), arc
