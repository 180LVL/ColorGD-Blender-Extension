# Changelog

All notable changes are listed here. The detailed notes for each release,
including the known limitations, are in
[colorgd/docs/RELEASE_NOTES.md](colorgd/docs/RELEASE_NOTES.md).

The project follows [Semantic Versioning](https://semver.org/).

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
