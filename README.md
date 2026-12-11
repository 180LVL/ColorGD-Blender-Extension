<div align="center">

# ColorGD — Blender Extension

**A professional colour grading studio inside Blender**
for still images, video files and Blender renders.

[![Tests](https://github.com/180LVL/ColorGD-Blender-Extension/actions/workflows/tests.yml/badge.svg)](https://github.com/180LVL/ColorGD-Blender-Extension/actions/workflows/tests.yml)
[![License: GPL v3+](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Blender 4.2+](https://img.shields.io/badge/Blender-4.2%2B-orange.svg)](https://www.blender.org/)
[![Version](https://img.shields.io/badge/version-1.0.0-informational.svg)](CHANGELOG.md)

[Install](#install) · [Features](#features) · [Manual](colorgd/docs/USER_MANUAL.md) · [Release notes](colorgd/docs/RELEASE_NOTES.md) · [Türkçe](README.tr.md)

![ColorGD Studio](docs/images/studio.png)

</div>

ColorGD turns Blender into a grading suite: press **F10** and you get a
media pool, a GPU viewer, colour wheels, curves, scopes, a timeline and an
inspector, built from native Blender areas. Everything is **non-destructive**
— source files are never written to, and Blender's own colour management is
never changed.

## Features

**Grading**
- Lift / Gamma / Gain / Offset and Log wheels, white balance, contrast and pivot, HDR zones
- Custom and Hue-vs curves, colour mixer, qualifier (HSL keyer) and up to four power windows per clip
- LUTs (`.cube` 1D / 3D), effects (film look, grain, glow, halation, vignette, sharpen…), gamut compression
- Spatial noise reduction, skin beautify and **temporal noise reduction** with camera and per-block object motion compensation
- Grade keyframes, presets library, Auto Grade from measured image statistics

**Tracking and shots**
- Power-window **planar tracking**: position, scale, rotation or full perspective, with motion prediction, recovery after whip pans and bridging of blurred / occluded frames
- **Scene detection**: hard cuts, dissolves (also 3–7 frame ones), fades and wipes split a video into shots, each with its own grade
- **Shot Match** to a reference shot, lightbox of every clip and shot, reference wipe / split compare

**Colour science and delivery**
- 15 input / 9 output colour spaces, HDR10 (PQ) and HLG decode, tone mapping and 10-bit HDR export with ST 2086 / MaxCLL metadata
- 24-patch **colour chart calibration** (ΔE2000 report) with automatic chart detection — also for small, rotated or partly hidden charts
- ASC CDL import / export, printer lights, false colour, framing guides, Delivery QC (EBU R103)
- Export to PNG / JPEG / TIFF / EXR, H.264 / H.265 / ProRes / DNxHR with audio, HD to 8K DCI delivery sizes, LUT export
- Graded copies of every frame Blender renders; `.colorgd` projects with relinking and crash recovery
- English and Turkish UI

## Screenshots

| | |
|---|---|
| ![Grading](docs/images/grading.png) **Primaries, curves and scopes** | ![Power window](docs/images/power-window.png) **Power windows with tracking** |
| ![Compare](docs/images/compare-wipe.png) **Wipe / split compare** | ![Lightbox](docs/images/lightbox.png) **Shots and lightbox** |
| ![Chart](docs/images/chart-calibration.png) **Colour chart calibration** | ![Tracking](docs/images/tracking.png) **Window tracking a zooming, turning shot** |

## Install

1. Download `colorgd-1.0.0.zip` from the [Releases](https://github.com/180LVL/ColorGD-Blender-Extension/releases) page
   (or build it, see below).
2. Blender → *Edit → Preferences → Get Extensions* → ▾ menu → **Install from Disk…** → pick the ZIP.
3. For video, install [FFmpeg](https://ffmpeg.org/download.html) and point *Preferences → ColorGD → Paths*
   to its `bin` folder if it is not on `PATH`. Images work without FFmpeg.
4. Press **F10** to open ColorGD Studio, *Media → Import Media* to add files.

Details: [INSTALL.md](INSTALL.md). The full guide is the
[user manual](colorgd/docs/USER_MANUAL.md).

## Requirements

| | |
|---|---|
| Blender | 4.2 or newer (every release from 4.2 to 5.3 tested, see below) |
| OS / GPU | Tested on Windows 10 (NVIDIA RTX 2070) with OpenGL and Vulkan; macOS, Linux and Metal are not tested yet |
| FFmpeg | Optional, for video (any recent build with `ffmpeg` and `ffprobe`) |

## Tested Blender versions

ColorGD was installed from the release ZIP and fully tested on every Blender
release from 4.2 to 5.3, and it works on all of them:

| Blender | Result |
|---|---|
| 4.2.23 LTS | ✅ works |
| 4.3.2 | ✅ works |
| 4.4.3 | ✅ works |
| 4.5.17 LTS | ✅ works |
| 5.0.1 | ✅ works |
| 5.1.2 | ✅ works |
| 5.2.5 LTS | ✅ works |
| 5.3.1 | ✅ works (Vulkan, Blender's default GPU backend there) |

On each version: the extension ZIP was validated and installed, then all
Blender test suites ran from the installed extension and from the source:
image / video import and export in every format and codec (decoded back and
compared with the grade), HDR10 / HLG, the render hook, GPU/CPU parity and the
62-step studio test with simulated mouse and keyboard. Windows 10,
NVIDIA RTX 2070.

## How it is built

```
colorgd/
  core/          pure Python + numpy: colour science, grading model, tracking,
                 chart detection, scene detection, noise reduction (no bpy)
  gpu/           GLSL shaders and the GPU preview engine (the GPU twin of core)
  media/         image / video / render sources, FFmpeg I/O, export jobs
  ui/ operators/ studio UI, viewer widgets, operators
  integration/   workspace, keymap, file handler, render hook
  presets/ project/  preset library, .colorgd projects
  docs/          manual, release notes, third-party notices
examples/        test media and an example project
tests/unit/      pytest suite for core (no Blender needed)
tests/blender/   background I/O, GPU/CPU parity and GUI end-to-end tests
tools/           release builder and example generators
```

The grading pipeline exists twice — as GLSL for the interactive viewer and
as numpy for export and fallback — and a parity suite checks that both
produce the same pixels.

## Tests

| Suite | What it covers | Size |
|---|---|---|
| `tests/unit` | colour math, grading model, tracking, chart and scene detection, noise reduction, CDL, LUTs, HDR | 241 tests |
| `tests/blender/background_io_test.py` | media I/O, video export with audio in every codec (colour checked), render hook, HDR10 / HLG round trips, delivery sizes | 19 checks |
| `tests/blender/run_gpu_tests.py` | GPU shader output vs. the numpy reference | 101 cases |
| `tests/blender/gui_studio_test.py` | the studio driven with simulated mouse / keyboard events, screenshots read back | 62 steps |

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests/unit -q
```

`tools/field_test.py` runs cut detection, tracking and temporal noise
reduction on your own footage and writes a JSON report with contact sheets
(cuts compared with FFmpeg's scene detector, forward-backward tracking error,
noise / detail measurements):

```powershell
python tools/field_test.py my_clip.mp4 --out field_report
```

The Blender suites are run from Blender itself; see
[CONTRIBUTING.md](CONTRIBUTING.md#tests). CI runs the unit tests on Linux
and Windows with Python 3.11 and 3.13.

## Build the extension ZIP

```powershell
python tools/build_release.py
```

This writes `dist/colorgd-<version>.zip` (plus a SHA-256 file and an
examples ZIP). Pushing a `v*` tag builds it on GitHub and attaches it to a
draft release.

## Known limitations

ColorGD tries to be clear about what it does not do yet — the full list is
in the [release notes](colorgd/docs/RELEASE_NOTES.md#known-limitations). In
short: no grading inside Blender's compositor node tree; cut detection,
window tracking and temporal noise reduction were checked on one real short
film (*Tears of Steel*) and one test sequence (*park_joy*), chart detection
and transitions only with generated footage; only Windows / OpenGL has been
tested.

Bug reports with sample footage are very welcome.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems
privately as described in [SECURITY.md](SECURITY.md).

## License

ColorGD is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE), like Blender itself.
Third-party notices: [colorgd/docs/THIRD_PARTY.md](colorgd/docs/THIRD_PARTY.md).
