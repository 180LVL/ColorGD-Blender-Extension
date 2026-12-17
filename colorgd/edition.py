"""Which ColorGD edition this is.

* full (this file): GitHub release; video through the external FFmpeg tools,
  background threads.
* store: the Blender Extensions edition built from ``store_edition/`` by
  ``tools/build_release.py``; video through Blender's own FFmpeg libraries, no
  threads and no external programs.
"""
STORE = False
NAME = "Full"
