"""Build the installable ZIPs of both ColorGD editions.

    python tools/build_release.py

* ``dist/colorgd-<version>.zip``        full edition (GitHub releases): video through
  the external FFmpeg tools, background threads.
* ``dist/colorgd-<version>-store.zip``  Blender Extensions edition (extensions.blender.org):
  the ``colorgd`` folder with the modules of ``store_edition/colorgd`` swapped in
  (Blender's own FFmpeg libraries, everything on the main thread) and the
  FFmpeg-tools module left out.  The build fails if a module of this edition
  still imports threads or mentions the external tools.
* ``dist/colorgd-<version>-examples.zip`` example media and project.

Each ZIP holds its edition's ``colorgd`` folder (manifest, code, docs, licence)
at the root, without caches, as ``blender --command extension build`` lays it
out.  Text files are stored with LF line endings whatever the checkout uses.

The package's Markdown documents may hold edition-specific parts::

    <!-- edition:full -->  ...  <!-- /edition -->
    <!-- edition:store --> ...  <!-- /edition -->

Each ZIP keeps the parts of its own edition (without the marker lines).
"""
import hashlib
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "colorgd")
STORE = os.path.join(ROOT, "store_edition", "colorgd")
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".git"}
EXCLUDE_EXT = (".pyc", ".pyo", ".log", ".tmp")
TEXT_EXT = (".py", ".toml", ".md", ".txt", ".json", ".glsl", ".cube", ".csv", ".cfg", ".ini", ".yml", ".yaml")
# full-edition modules the store edition does not ship
STORE_DROP = {"media/ffmpeg_tools.py"}
# nothing in the store edition may use these (extensions.blender.org rules)
STORE_FORBIDDEN = [
    (re.compile(r"^\s*(import|from)\s+(threading|_thread|queue|multiprocessing|concurrent)\b", re.M), "threads"),
    (re.compile(r"ffmpeg_tools|ffprobe|gyan\.dev|INSTALL_HELP\s*=\s*\(", re.I), "external FFmpeg tools"),
    (re.compile(r"worker thread|thread pool|background thread", re.I), "threads"),
]
# ... nor tell the user to install or point to external tools in its documents
STORE_FORBIDDEN_DOCS = [
    (re.compile(r"ffmpeg\.org|gyan\.dev|ffprobe|FFmpeg folder|install(ed)?( the)? FFmpeg|external FFmpeg|"
                r"FFmpeg tools|background thread|worker thread", re.I), "external tools or threads"),
]
EDITION_BLOCK = re.compile(r"^<!-- edition:(full|store) -->\n(.*?)^<!-- /edition -->\n", re.M | re.S)


def version():
    text = open(os.path.join(PKG, "blender_manifest.toml"), encoding="utf-8").read()
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    init = open(os.path.join(PKG, "__init__.py"), encoding="utf-8").read()
    bl = re.search(r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)', init)
    v = m.group(1)
    if bl and ".".join(bl.groups()) != v:
        sys.exit("version mismatch: manifest %s vs bl_info %s" % (v, ".".join(bl.groups())))
    return v


def collect(folder):
    """{archive path: file path} of a package folder."""
    files = {}
    for base, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for f in sorted(names):
            if f.endswith(EXCLUDE_EXT):
                continue
            full = os.path.join(base, f)
            files[os.path.relpath(full, folder).replace(os.sep, "/")] = full
    return files


def edition_files(edition):
    files = collect(PKG)
    if edition == "store":
        for arc in STORE_DROP:
            files.pop(arc, None)
        for arc, full in collect(STORE).items():
            if arc not in files and not arc.endswith("blender_encode_worker.py"):
                sys.exit("store_edition/colorgd/%s replaces no module of colorgd/" % arc)
            files[arc] = full
    return files


def payload(full, edition="full"):
    data = open(full, "rb").read()
    if full.lower().endswith(TEXT_EXT):
        data = data.replace(b"\r\n", b"\n")
    if full.lower().endswith(".md"):
        text = EDITION_BLOCK.sub(lambda m: m.group(2) if m.group(1) == edition else "", data.decode("utf-8"))
        if "<!-- edition:" in text or "<!-- /edition" in text:
            sys.exit("unbalanced edition markers in %s" % full)
        data = text.encode("utf-8")
    return data


def check_store(files):
    problems = []
    for arc, full in files.items():
        if arc.endswith(".py"):
            rules = STORE_FORBIDDEN
        elif arc.endswith(".md"):
            rules = STORE_FORBIDDEN_DOCS
        else:
            continue
        text = payload(full, "store").decode("utf-8")
        for rx, what in rules:
            m = rx.search(text)
            if m:
                line = text.count("\n", 0, m.start()) + 1
                problems.append("%s:%d uses %s (%s)" % (arc, line, what, m.group(0).strip()))
    if problems:
        sys.exit("store edition is not allowed to:\n  " + "\n  ".join(problems))


def write_zip(out, files, edition="full"):
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arc in sorted(files):
            z.writestr(zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0)), payload(files[arc], edition),
                       compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    with open(out + ".sha256", "w", newline="\n") as fh:
        fh.write("%s  %s\n" % (digest, os.path.basename(out)))
    print("%s  (%d files, %.1f KB)\nsha256 %s" % (out, len(files), os.path.getsize(out) / 1024, digest))


def main():
    v = version()
    for required in ("blender_manifest.toml", "LICENSE.txt", "docs/USER_MANUAL.md", "docs/RELEASE_NOTES.md"):
        if not os.path.isfile(os.path.join(PKG, required)):
            sys.exit("missing %s" % required)
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    write_zip(os.path.join(dist, "colorgd-%s.zip" % v), edition_files("full"))
    store = edition_files("store")
    check_store(store)
    write_zip(os.path.join(dist, "colorgd-%s-store.zip" % v), store, "store")
    ex = os.path.join(dist, "colorgd-%s-examples.zip" % v)
    with zipfile.ZipFile(ex, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for extra in ("README.md", "README.tr.md", "INSTALL.md", "LICENSE"):
            z.write(os.path.join(ROOT, extra), "colorgd-examples/" + extra)
        for folder in ("examples", os.path.join("docs", "images")):
            for base, dirs, files in os.walk(os.path.join(ROOT, folder)):
                for f in sorted(files):
                    full = os.path.join(base, f)
                    z.write(full, "colorgd-examples/" + os.path.relpath(full, ROOT).replace(os.sep, "/"))
    print(ex)


if __name__ == "__main__":
    main()
