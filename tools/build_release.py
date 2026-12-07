"""Build dist/colorgd-<version>.zip: an installable Blender extension / add-on.

    python tools/build_release.py

The ZIP holds the contents of the ``colorgd`` folder (manifest, code, docs,
license) at its root, without caches or test output: the same layout as
``blender --command extension build``, as extensions.blender.org expects.
It installs via Preferences → Get Extensions → Install from Disk (4.2+).
"""
import hashlib
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "colorgd")
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".git"}
EXCLUDE_EXT = (".pyc", ".pyo", ".log", ".tmp")


def version():
    text = open(os.path.join(PKG, "blender_manifest.toml"), encoding="utf-8").read()
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    init = open(os.path.join(PKG, "__init__.py"), encoding="utf-8").read()
    bl = re.search(r'"version":\s*\((\d+),\s*(\d+),\s*(\d+)\)', init)
    v = m.group(1)
    if bl and ".".join(bl.groups()) != v:
        sys.exit("version mismatch: manifest %s vs bl_info %s" % (v, ".".join(bl.groups())))
    return v


def main():
    v = version()
    for required in ("blender_manifest.toml", "LICENSE.txt", "docs/USER_MANUAL.md", "docs/RELEASE_NOTES.md"):
        if not os.path.isfile(os.path.join(PKG, required)):
            sys.exit("missing %s" % required)
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    out = os.path.join(dist, "colorgd-%s.zip" % v)
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for base, dirs, files in os.walk(PKG):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
            for f in sorted(files):
                if f.endswith(EXCLUDE_EXT):
                    continue
                full = os.path.join(base, f)
                arc = os.path.relpath(full, PKG).replace(os.sep, "/")
                z.write(full, arc)
                n += 1
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    with open(out + ".sha256", "w") as fh:
        fh.write("%s  %s\n" % (digest, os.path.basename(out)))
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
    print("%s  (%d files, %.1f KB)\nsha256 %s" % (out, n, os.path.getsize(out) / 1024, digest))


if __name__ == "__main__":
    main()
