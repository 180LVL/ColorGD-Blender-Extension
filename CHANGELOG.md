# Changelog

All notable changes are listed here. The detailed notes for each release,
including the known limitations, are in
[colorgd/docs/RELEASE_NOTES.md](colorgd/docs/RELEASE_NOTES.md).

The project follows [Semantic Versioning](https://semver.org/).

## [1.1.0]

Two editions from one code base: the full edition (GitHub; external FFmpeg
tools, threads) and the new Blender Extensions edition for
extensions.blender.org — video through Blender's built-in FFmpeg (frames read
with Blender's movie reader, export encoded by a background Blender with its
movie writer; H.265 from Blender 4.4, ProRes from 4.5, HDR input from 5.0),
all work on Blender's main thread, no external programs.
Thread use now goes through `utils/concurrency.py` and video through
`media/video_io.py`, which that edition replaces; `tools/build_release.py`
builds both ZIPs and rejects threads or external tools in the store one. The
manifest has only the Sequencer tag, the add-on no longer checks the Blender
version itself (the manifest does), and ZIPs store text files with LF line
endings.

## [1.0.1]

Works on every Blender from 4.2 to 5.3 (all eight releases tested). Fixes:
the extension could not be enabled on Blender 4.2–4.5; Detect Cuts could
copy garbage settings into new shots or crash; grading render output during
an animation render crashed Blender 5.2; 8-bit exports are rounded, carry
full colour tags, and letterboxed HD is decoded with the HD matrix.

## [1.0.0]

First public release: colour grading studio workspace (wheels, curves,
colour mixer, qualifier, power windows with planar tracking, LUTs, effects,
temporal noise reduction, scopes), HDR10 / HLG video, shot detection with
dissolves / fades / wipes, shot matching, colour chart calibration with
automatic chart detection, ASC CDL, printer lights, delivery QC, grade
keyframes, lightbox, image / video / LUT export with 2K–8K delivery
resolutions, Blender render integration, projects and presets, Turkish UI.
Checked on real footage with `tools/field_test.py` (fixes listed in the
release notes).
