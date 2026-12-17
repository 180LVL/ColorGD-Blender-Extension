# Contributing to ColorGD

Thanks for your interest! Bug reports, test footage that breaks something,
documentation fixes and code are all welcome.

## Ground rules

ColorGD makes a few promises to its users; every change has to keep them:

* **Non-destructive.** Source images, videos and renders are never written to.
  Exports always go to new files.
* **Blender's colour management is never touched.** ColorGD does its own
  colour transforms inside its viewer and exports.
* **No fake UI.** Every button does what its label says; anything that is
  approximate or limited says so in the UI and in the manual.
* **Honest documentation.** New features come with their limitations in
  `colorgd/docs/RELEASE_NOTES.md` ("Known limitations").

## Project layout

| Folder | What lives there |
|---|---|
| `colorgd/core/` | Pure Python + numpy colour science, tracking, detection. **No `bpy`** — it is unit-tested without Blender. |
| `colorgd/gpu/` | GLSL shaders and the GPU preview engine (the GPU twin of `core`). |
| `colorgd/media/` | Image / video / render sources, FFmpeg I/O, export jobs. |
| `colorgd/ui/`, `colorgd/operators/` | Studio UI, viewer widgets and operators. |
| `colorgd/integration/` | Workspace, keymap, file handler, render hook. |
| `tests/unit/` | pytest suite for `core` (no Blender needed). |
| `tests/blender/` | Background I/O, GPU/CPU parity and GUI end-to-end tests run inside Blender. |
| `tools/` | Release builder and example generators. |
| `store_edition/colorgd/` | Modules the Blender Extensions edition swaps in (same paths as in `colorgd/`): Blender's own video I/O, main-thread jobs, playback and export. No threads, no external programs. |

Anything that can be written without `bpy` belongs in `core/` with a unit test.

## Development setup

1. Clone the repository.
2. Link or copy the `colorgd` folder into Blender's extensions folder, or
   build the ZIP (`python tools/build_release.py`) and install it from disk.
3. For the unit tests: `python -m pip install -r requirements-dev.txt`.
4. FFmpeg on `PATH` (or set in the add-on preferences) for video features of the full edition.

## Tests

```powershell
python -m pytest tests/unit -q
```
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.1\blender.exe" --background --factory-startup --python tests/blender/background_io_test.py
```
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.1\blender.exe" --factory-startup --python tests/blender/run_gpu_tests.py
```
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.1\blender.exe" --factory-startup --enable-event-simulate --python tests/blender/gui_studio_test.py
```

## Two editions

`tools/build_release.py` builds the full edition from `colorgd/` and the
Blender Extensions edition from `colorgd/` with every file of
`store_edition/colorgd/` swapped in (and `media/ffmpeg_tools.py` left out).
Code outside those modules must not import `threading`, `queue` or
`concurrent` itself — use `utils/concurrency.py` (`Lock`, `Event`,
`parallel_map`) and the video API of `media/video_io.py`, which both editions
provide. A swapped-in module must keep the public names of the module it
replaces (`tests/unit/test_editions.py` checks this). To run the background
test on the Blender Extensions edition, unpack `dist/colorgd-<version>-store.zip`
into `<folder>/colorgd` and set `COLORGD_PKG_ROOT=<folder>`; for the GUI test,
install that ZIP and set `COLORGD_INSTALLED=1`.

The GPU parity and GUI tests open a Blender window and close it themselves.
Set `COLORGD_INSTALLED=1` to run the GUI test against the installed
extension instead of the source tree. CI runs the unit tests on Linux and
Windows; please run the Blender tests locally when you touch shaders, media
or UI code.

## Pull requests

* Keep a pull request to one topic.
* Add or update tests (a new grading control needs a GPU/CPU parity case).
* Put new user-visible strings in `colorgd/i18n.py` if you can translate them.
* Update the manual and the release notes.

## License

By contributing you agree that your contribution is licensed under the
GNU General Public License v3.0 or later, like the rest of ColorGD.
