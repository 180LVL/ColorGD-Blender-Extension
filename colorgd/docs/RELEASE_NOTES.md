# ColorGD 1.0.1 — Release notes

## 1.0.1

Compatibility release: ColorGD now works on every Blender from 4.2 to 5.3
(4.2.23 LTS, 4.3.2, 4.4.3, 4.5.17 LTS, 5.0.1, 5.1.2, 5.2.5 LTS, 5.3.1), each
tested from the installed extension ZIP. Fixed:

* Blender 4.2–4.5 could not enable the extension ("name 'cmg' is not defined").
* Detect Cuts could copy garbage settings into new shots, or crash.
* Grading render output during an animation render crashed Blender 5.2.
* 8-bit exports are rounded instead of truncated, full colour tags are written,
  and letterboxed HD files are decoded with the HD matrix.

Details of every fix are listed below.

## 1.0.0

First public release.

## Fixes found on real footage
Tested with *Tears of Steel* (Blender Foundation, 12 min, 720p) and the
*park_joy* sequence (Xiph.org test media, 720p50) using `tools/field_test.py`:
* Cut detection took flashes, explosions and VFX flicker for cuts / short
  dissolves and missed sudden cuts between two similar shots of one scene.
  Now a frame that returns to the same picture is not a cut, similar-shot cuts
  are found when sudden, and short dissolves must really mix two different
  shots. Result: 120 of FFmpeg's 121 scene changes found (the other one is a
  credits animation), about 26 real cuts FFmpeg missed, 4 false splits.
* Window tracking flew on past a cut, locking onto unrelated texture in the
  next shot: it now stops at the cut and says so.
* A foreground object sliding over the tracked region (a tree trunk) dragged
  the window onto itself: replacement points must now move with the window
  for 3 frames before they steer it.
* *Perspective* tracking with few points folded the window into a sliver:
  perspective now changes only when 8+ points clearly support it.
* Temporal noise reduction blurred fine, non-rigidly moving texture (leaves in
  wind) — at low grain the result was worse than the noisy frame. It now
  measures the frame's noise and does not average where a neighbour differs
  by more than that noise explains; motion vectors are sub-pixel with bilinear
  sampling. Result on real frames with added grain: 31–46 % less error
  against the clean frame (Tears of Steel), never worse on park_joy.

## Fixes found while testing
* Single-frame F12 renders are saved by Blender 5.1 without a frame number;
  render-output grading now finds the written file.
* 16-bit PNG/TIFF (and 16-bit render output) were treated as linear; they are
  now sRGB-encoded as they should be.
* Still images exported from a video now default to sRGB (was Rec.709).
* Video files are now tagged with the real output space (was always Rec.709).
* Space (and the arrow keys) did not start playback in the studio; they now
  work with the mouse over any studio area.
* Inspector tabs (Tool, View, Qualifier, Effects, Auto, Presets, Export,
  Project) could not be clicked — the viewer swallowed clicks on the sidebar
  because the regions overlap. Only clicks on the custom-drawn area are taken now.
* A hover tooltip (e.g. "Loop playback") was drawn in every studio area; it is
  now drawn only in the area under the mouse.
* Playback stuttered (about 12 fps on a 720p25 clip): the decoder restarted
  FFmpeg for every frame once it was 24 frames ahead, every frame was copied
  twice before the GPU upload, scopes were recomputed ~12×/s, all six areas
  redrew every frame and the clock ran at a fixed 30 Hz. Now: one persistent
  decoder, frames decoded straight to the upload layout, an 8 MB pipe on
  Windows (1.7× throughput), scopes ~3×/s while playing, only viewer and
  timeline redraw, frame-accurate timing, and the clock waits for the first
  decoded frame. 720p25 / 4K30 / HDR10 / 1080p60 play at full rate.
* 1080p60: 8-bit frames are uploaded to the GPU as packed bytes and unpacked
  by a shader (verified bit-exact once per session, else the float upload is
  used), the decoder skips late frames without converting them, and the
  playback clock is paced to frame boundaries — 178 of 180 frames in 3 s.
* After the packed upload was added, a paused video frame could show black in
  the viewer: the depth test left on by Blender's draw callback discarded the
  unpack pass. Fixed and covered by the GUI test.
* Exported videos carried only the colour matrix: primaries and transfer
  were written as "unknown", so players could guess them wrong. Every codec
  now tags all three (Rec.709, sRGB, Rec.2020, PQ, HLG…).
* 8-bit exports (H.264, H.265, DNxHR) were shifted by up to 0.85/255 per channel
  because the RGB→YUV step truncated instead of rounding; FFmpeg's accurate
  rounding is now used when encoding and decoding (shift now ≤ 0.13/255, and
  every codec decodes back within 0.6/255 of the grade).
* Untagged letterboxed HD files (e.g. 1280×534 scope) were decoded with the
  SD (Rec.601) matrix because only the height was checked; HD is now
  recognised by width or height, as players do.
* Blender 4.2–4.5 could not enable the extension ("name 'cmg' is not
  defined"): some property lists were built inside the class annotations,
  which Python 3.11 cannot evaluate there. They are module constants now, and
  a unit test keeps it that way.
* Detect Cuts copied each new shot's settings from a clip reference that the
  new list entry had already invalidated (garbage values or a crash, seen in
  Blender 4.2–4.3). The source is now read before the shot is added.
* Grading render output during an animation render added and removed
  temporary datablocks between frames, which crashed Blender 5.2 on the
  second frame. Frames are now noted during the render and graded right after
  it (on the main thread in the UI).

## Features
* **ColorGD Studio** workspace (F10): media library, viewer, inspector,
  timeline, colour wheels, curves and scopes — built from native Blender areas.
* **Media**: images (PNG, JPEG, TIFF, BMP, TGA, WebP, EXR, HDR), video via
  FFmpeg (MP4, MOV, MKV, AVI, WebM, MXF, …), Blender renders and images.
* **Grading**: white balance, Lift/Gamma/Gain/Offset wheels, Log wheels, HDR
  zones, contrast/pivot/saturation/hue, RGB + 5 hue/lum/sat curves, colour
  mixer, HSL qualifier, 1D/3D `.cube` LUTs, re-orderable node stack with mix.
* **Effects**: split toning, tint, film look, vignette, grain, glow, bloom,
  halation, sharpen, softness, midtone detail.
* **Viewer**: graded / original / wipes / side-by-side, snapshots A/B/C,
  bypass, clipping display, eyedroppers.
* **Scopes**: waveform, RGB parade, vectorscope, histogram.
* **Presets**: 17 built-in looks, custom presets, favourites, import/export.
* **Auto grade**: measured, rule-based correction + 10 styles + variations.
* **Shot Match** (Tool tab): match a shot — or every clip — to a reference
  shot; per-channel Lift/Gamma/Gain + saturation solved on the real pipeline,
  undoable, with a per-channel difference report.
* **False Color** exposure view with legend, **frame guides** (2.39 / 2.00 /
  1.85 / 16:9 / 4:3 / 1:1 / 4:5 / 9:16 masks, safe areas, thirds, centre),
  **Skin Tones** qualifier presets (Isolate / Protect skin) matching the
  vectorscope skin line.
* **Printer Lights** (Tool tab and numpad): R / G / B / Master in printer
  points (1/12 stop) in scene-linear light, film-lab style.
* **ASC CDL**: Slope / Offset / Power / Saturation node; import `.cdl` /
  `.cc` / `.ccc` (entries matched to clips by id), export all three formats,
  and *Primaries to CDL* conversion with the remaining error reported.
* **Reference-shot compare**: wipe / split against the Shot Match reference
  clip with its own grade.
* **Delivery QC**: EBU R103 or strict 0–100 % legal check of the graded export
  signal, blown highlights, crushed blacks, neutral balance, peak chroma.
* **Delivery resolutions**: HD, 2K DCI (Full / Flat / Scope), 4K UHD, 4K DCI
  (Full / Flat / Scope), 8K UHD, 8K DCI with Fit (bars after grading), Fill
  (crop) or Stretch.
* **Export**: PNG/JPEG/TIFF/EXR stills, H.264/H.265/ProRes/DNxHR video with
  audio, progress, ETA and cancel; LUT (.cube) export.
* **Render integration**: graded copies of every frame Blender saves.
* **Projects**: `.colorgd` files, recent list, relinking, crash recovery.
* **HDR video**: HDR10 (PQ) and HLG clips are detected, decoded at full
  10-bit precision, tone mapped for SDR viewing/export (adjustable shoulder),
  and can be exported as 10-bit HDR10 / HLG video with correct tags.
* **HDR10 metadata**: mastering display (ST 2086, presets or custom) and
  MaxCLL / MaxFALL (CTA-861.3, measured from the graded export range or typed
  in) written into H.265 HDR10 exports.
* Colour management: 15 input spaces, 9 output spaces, never touches Blender's
  own colour management.
* GPU preview and export with a CPU fallback that produces the same result.
* **Power windows**: ellipse, rectangle, gradient and free-shape masks (4 per
  clip) with softness, inside / outside correction, on-viewer handles, and
  forward / backward tracking of position, position + scale + rotation, or
  perspective (feature-point planar tracker with motion prediction, recovery
  after whip pans and bridging of blurred / occluded frames; free shapes bend
  with the perspective, circles / rectangles convert to free shapes).
* **Grade keyframes**: the grade animates between keyframes (auto-key while
  editing an animated clip); export renders every frame with its own grade.
* **Scene cut detection**: hard cuts, dissolves (incl. 3–7 frame ones), fades and wipes; splits a video into shots, each with its own range
  and grade; Shot Match works across shots; one-file export with every shot's
  grade.
* **Lightbox**: all clips and shots as graded tiles.
* **24-patch colour chart calibration** (3 × 3 matrix, ΔE2000 report) with
  automatic chart detection (*Find Chart*, also small or partly cut-off
  charts) and automatic exclusion of covered patches.
* **Gamut compression** (ACES-style), **noise reduction** (spatial, and
  temporal with camera and per-block object motion compensation), **skin beautify**.
* Turkish UI translation.

## Verified on
* Windows 10, NVIDIA RTX 2070, FFmpeg (gyan.dev 2026-06 git build), on Blender 4.2.23 LTS, 4.3.2,
  4.4.3, 4.5.17 LTS, 5.0.1, 5.1.2, 5.2.5 LTS and 5.3.1 (OpenGL; Vulkan on 5.3, its default). Every
  suite below passed on every version, from the installed release ZIP and from the source.
* Automated: 241 unit tests (core, no Blender), 19 background Blender tests
  (I/O, video export with audio in every codec — H.264 / H.265 8 + 10 bit, ProRes 422 HQ, ProRes 4444,
  DNxHR, MP4 and MOV — decoded back and compared with the grade, cancel, example project, render hook for stills and animations,
  HDR10/HLG decode accuracy, HDR10 export round trip, HDR10 metadata measured and read back
  with ffprobe, HDR→SDR, 4K DCI fit with bars, 2K Scope fill crop, 8K UHD still),
  101 GPU/CPU parity cases (incl. false colour, printer lights, ASC CDL, power windows, gamut
  compression, chart calibration, noise reduction, skin beautify), 62-step GUI end-to-end test (simulated
  mouse / keyboard events for Space, arrows, tooltips and inspector tabs; Tool tab, Shot Match
  + undo, false colour and guide pixels read back from screenshots, video preview not black,
  reference-shot wipe, printer lights incl. numpad keys, CDL convert / export / import, delivery QC,
  power windows drawn and dragged with the mouse, window tracking incl. scale / rotation measured on a
  zooming and turning clip (1.189 / 28.2° vs. 1.188 / 28.2° true) and perspective, grade keyframes, cut
  detection into shots incl. a dissolve, a fade and a wipe, lightbox, whole-video export with shot grades and
  temporal NR, temporal NR preview, automatic chart detection, colour chart calibration),
  run both from the source tree and from the installed release ZIP.

## Known limitations
* HDR10 metadata is written for H.265 only (not ProRes); measured MaxCLL
  doubles the export time. HLG is decoded as scene light without a display OOTF. The viewer shows the SDR rendition
  (Blender's UI is SDR).
* No grading inside Blender's compositor node tree (no LUT node); render
  integration writes graded copies of saved frames instead.
* Video playback speed depends on FFmpeg decode speed: 1080p60 and 4K30 play
  at full rate on the test machine (Balanced quality); on slower machines
  lower Preview Quality. Very large clips (e.g. 8K) are previewed at reduced
  resolution; export always uses full resolution.
* Shot Match matches tonal / colour distributions at one frame per shot; it
  cannot know scene content (a red wall vs. a red cast), so shots with
  different content get a conservative approximation.
* *Primaries to CDL* is exact for lift / gain / offset / contrast /
  saturation; gamma is approximated (the error is shown). The CDL is applied
  in ColorGD's grading space — another application must use the same space.
* Delivery QC checks one frame at a time (the frame shown), not a whole clip.
* Window tracking is a feature-point planar tracker (position, scale,
  rotation or perspective) with motion prediction, re-search after sudden
  jumps and up to 5 bridged frames for blur / brief occlusion. It stops — and
  says where — when the region is lost for longer or at a cut; circles and
  rectangles cannot bend with perspective (convert them to a free shape).
  *Position* mode is the simpler single-point tracker. On real footage it
  tracks rigid, detailed surfaces well; a window spanning things at different
  distances, or a shape-changing object (smoke, a transforming CG robot), can
  stretch or slide. *Perspective* needs a well-textured surface (8+ points).
* *Find Chart* supports the classic 24-patch layout only (incl. the mini /
  passport versions, which share it); at least 12 patches must be visible.
  Small charts in 4K frames take several seconds to find.
* Temporal noise reduction follows motion with one vector per 32 × 32 pixel
  block; edges of small, fast objects, non-rigid motion and motion beyond
  ~24 px per frame are protected (and denoised less). The viewer shows it only
  when paused; export is much slower with it on (about 4 s per 1080p frame).
* Transition detection needs at least one of the two shots to hold
  reasonably still around a dissolve or wipe (between two fast-moving shots
  it may be missed or found as a hard cut); wipes are recognised for straight
  edges and irises, not for pattern / clock / page-turn transitions. Visual
  effects that sweep across the picture or materialise an object can be taken
  for a wipe or a cut. Each shot opens the file with its own decoder.
* Cut detection, tracking and temporal NR were checked on one short film and
  one test sequence (above), both 720p; the other features with generated
  test footage. No footage with real camera grain was available: grain was
  simulated by adding noise to real frames.
* Spatial effects (blur, grain, vignette, sharpen, glow…) cannot be part of an
  exported LUT; they are left out and you are told so.
* Not tested on macOS / Linux, or with the Metal GPU backend.
