<div align="center">

# ColorGD — Blender Extension

**A professional colour grading studio inside Blender**
for still images, video files and Blender renders.

[![Tests](https://github.com/180LVL/ColorGD-Blender-Extension/actions/workflows/tests.yml/badge.svg)](https://github.com/180LVL/ColorGD-Blender-Extension/actions/workflows/tests.yml)
[![License: GPL v3+](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Blender 4.2+](https://img.shields.io/badge/Blender-4.2%2B-orange.svg)](https://www.blender.org/)
[![Version](https://img.shields.io/badge/version-1.1.0-informational.svg)](CHANGELOG.md)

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

## Two editions

ColorGD comes in two editions built from the same code. Grading, scopes,
tracking, shots, LUTs, stills and the render hook are the same in both; they
differ in how video is read and written.

| | Full edition | Blender Extensions edition |
|---|---|---|
| Where | [GitHub Releases](https://github.com/180LVL/ColorGD-Blender-Extension/releases): `colorgd-1.1.0.zip` | extensions.blender.org (and `colorgd-1.1.0-store.zip` on GitHub) |
| Video I/O | external FFmpeg tools (`ffmpeg`, `ffprobe`), installed separately | Blender's built-in FFmpeg — nothing to install |
| Video export | H.264 / H.265 (8 and 10 bit), ProRes 422 HQ / 4444, DNxHR, any output frame rate | H.264 (8 bit), H.265 (8 and 10 bit, Blender 4.4+), ProRes 422 HQ / 4444 (Blender 4.5+) |
| HDR video | HDR10 / HLG import and export, HDR10 metadata (mastering display, MaxCLL / MaxFALL) | HDR import (Blender 5.x); SDR export only (HDR → EXR stills) |
| Colour tags | exact tags for sRGB, Rec.709, Gamma 2.2, P3, Rec.2020, PQ, HLG | Rec.709 tags |
| Processing | background threads: decoding, export and analysis never block the interface | on Blender's main thread, a few frames per timer tick (extensions.blender.org does not allow threads); tracking and cut detection hold the interface while they run |

The Blender Extensions edition follows that site's rules: no threads and no
external programs. Video export there runs a second, background Blender
process that encodes the graded frames with Blender's own movie writer.

## Install

1. Download `colorgd-1.1.0.zip` (full edition) from the
   [Releases](https://github.com/180LVL/ColorGD-Blender-Extension/releases) page (or build it, see below).
   The Blender Extensions edition installs from Blender itself: *Get Extensions*, search "ColorGD".
2. Blender → *Edit → Preferences → Get Extensions* → ▾ menu → **Install from Disk…** → pick the ZIP.
3. Full edition, for video: install [FFmpeg](https://ffmpeg.org/download.html) and point
   *Preferences → ColorGD → Paths* to its `bin` folder if it is not on `PATH`. Images work without FFmpeg.
   (The Blender Extensions edition needs nothing more.)
4. Press **F10** to open ColorGD Studio, *Media → Import Media* to add files.

Details: [INSTALL.md](INSTALL.md). The full guide is the
[user manual](colorgd/docs/USER_MANUAL.md).

## Requirements

| | |
|---|---|
| Blender | 4.2 or newer (every release from 4.2 to 5.3 tested, see below) |
| OS / GPU | Tested on Windows 10 (NVIDIA RTX 2070) with OpenGL and Vulkan; macOS, Linux and Metal are not tested yet |
| FFmpeg | Full edition: optional, for video (any recent build with `ffmpeg` and `ffprobe`). Blender Extensions edition: not needed |

## Tested Blender versions

Both editions were installed from their release ZIPs and fully tested on
every Blender release from 4.2 to 5.3, and they work on all of them:

| Blender | Full edition | Blender Extensions edition |
|---|---|---|
| 4.2.23 LTS | ✅ works | ✅ works |
| 4.3.2 | ✅ works | ✅ works |
| 4.4.3 | ✅ works | ✅ works |
| 4.5.17 LTS | ✅ works | ✅ works |
| 5.0.1 | ✅ works | ✅ works |
| 5.1.2 | ✅ works | ✅ works |
| 5.2.5 LTS | ✅ works | ✅ works |
| 5.3.1 | ✅ works (Vulkan, Blender's default GPU backend there) | ✅ works (Vulkan) |

On each version, for each edition: the extension ZIP was validated and
installed into a clean Blender profile, then the Blender test suites ran:
image / video import and export in every codec of the edition (decoded back
and compared with the grade), HDR import, the render hook, GPU/CPU parity and
the 62-step studio test with simulated mouse and keyboard, from the installed
extension. Windows 10, NVIDIA RTX 2070.

## How it is built

```
colorgd/
  core/          pure Python + numpy: colour science, grading model, tracking,
                 chart detection, scene detection, noise reduction (no bpy)
  gpu/           GLSL shaders and the GPU preview engine (the GPU twin of core)
  media/         image / video / render sources, video I/O, export jobs
  ui/ operators/ studio UI, viewer widgets, operators
  integration/   workspace, keymap, file handler, render hook
  presets/ project/  preset library, .colorgd projects
  docs/          manual, release notes, third-party notices
examples/        test media and an example project
tests/unit/      pytest suite for core (no Blender needed)
tests/blender/   background I/O, GPU/CPU parity and GUI end-to-end tests
store_edition/   modules the Blender Extensions edition swaps in (Blender's
                 video I/O, main-thread jobs and export, no threads)
tools/           release builder and example generators
```

The grading pipeline exists twice — as GLSL for the interactive viewer and
as numpy for export and fallback — and a parity suite checks that both
produce the same pixels.

## Tests

| Suite | What it covers | Size |
|---|---|---|
| `tests/unit` | colour math, grading model, tracking, chart and scene detection, noise reduction, CDL, LUTs, HDR | 257 tests |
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

This writes `dist/colorgd-<version>.zip` (full edition),
`dist/colorgd-<version>-store.zip` (Blender Extensions edition: `colorgd/`
with the modules of `store_edition/colorgd/` swapped in — the build fails if
that edition imports threads or the external FFmpeg tools), SHA-256 files and
an examples ZIP. Pushing a `v*` tag builds them on GitHub and attaches them to
a draft release.

## Known limitations

ColorGD tries to be clear about what it does not do yet — the full list is
in the [release notes](colorgd/docs/RELEASE_NOTES.md#known-limitations). In
short: no grading inside Blender's compositor node tree; cut detection,
window tracking and temporal noise reduction were checked on one real short
film (*Tears of Steel*) and one test sequence (*park_joy*), chart detection
and transitions only with generated footage; only Windows (OpenGL, Vulkan) has been
tested. The Blender Extensions edition writes SDR video only (see *Two editions*).

Bug reports with sample footage are very welcome.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems
privately as described in [SECURITY.md](SECURITY.md).

## License

ColorGD is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE), like Blender itself.
Third-party notices: [colorgd/docs/THIRD_PARTY.md](colorgd/docs/THIRD_PARTY.md).
