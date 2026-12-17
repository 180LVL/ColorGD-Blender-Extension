# ColorGD — User Manual

ColorGD is a colour grading studio inside Blender for still images, video files
and Blender renders. It never modifies your source files and never changes
Blender's own colour management settings.

<!-- edition:full -->
**Editions.** This manual describes the *full edition* (GitHub releases),
which reads and writes video with the external FFmpeg tools. The *Blender
Extensions edition* (extensions.blender.org) uses Blender's built-in FFmpeg
instead and needs nothing else installed; everything else is the same, except:

* video export: H.264 (8 bit), H.265 (8 / 10 bit, Blender 4.4+), ProRes 422 HQ /
  4444 (Blender 4.5+), SDR only, tagged Rec.709, at the source frame rate (no
  DNxHR, no HDR10 / HLG video — export HDR grades as EXR); HDR video is read on
  Blender 5.x;
* decoding, grading and export run on Blender's main thread a few frames at a
  time, so large clips play less smoothly, and tracking and cut detection hold
  the interface until they finish. Video export runs a second Blender in the
  background that encodes the graded frames.

The sections below say "full edition" where only that edition applies.
<!-- /edition -->
<!-- edition:store -->
**Video.** Video is read and written by Blender itself (its built-in movie
reader and writer); nothing else needs to be installed. Everything runs on
Blender's main thread a few frames at a time, so very large clips play less
smoothly than images, and tracking and cut detection hold the interface until
they finish. Video export starts a second Blender in the background that
encodes the graded frames.
<!-- /edition -->

---

## 1. Opening the studio

| Action | How |
|---|---|
| Open / close ColorGD Studio | **F10** (re-mappable in *Preferences → Add-ons → ColorGD → Keymap*) or F3 → "ColorGD Studio" |
| Return to where you were | Press F10 again — your previous workspace is restored |
| Rebuild a broken layout | *Settings → Rebuild Studio Layout* |

F10 creates a dedicated workspace called **ColorGD Studio**. Your existing
workspaces are not modified.

### Layout

```
┌──────────────┬──────────────────────────────────────┬───────────┐
│ Media /      │                Viewer                │ Inspector │
│ Presets /    │  (compare modes, zoom, eyedroppers)  │ (N panel) │
│ Gallery      │                                      │           │
├──────────────┴──────────────────────────────────────┴───────────┤
│ Timeline: transport, timecode, scrub, in/out, clip strip         │
├───────────────────────────┬──────────────────────┬───────────────┤
│ Wheels / Log / HDR /      │ Curves               │ Scopes        │
│ Color Mixer               │                      │               │
└───────────────────────────┴──────────────────────┴───────────────┘
```

The inspector tabs (right edge of the viewer) are **Grade, Tool, Secondary
(qualifier and power windows), Effects, Auto, Presets, Export, Project**.

---

## 2. Media

* **Import**: *Media → Import Media…* (Ctrl+Shift+O), the **+** button in the
  library, or drag files from the OS file browser onto the studio.
* **Supported images**: PNG, JPEG, TIFF, BMP, TGA, WebP, OpenEXR, Radiance HDR.
<!-- edition:full -->
* **Supported video** (full edition: needs FFmpeg): MP4, MOV, M4V, MKV, AVI, WebM, MXF, MPEG,
  WMV, FLV, MTS/M2TS/TS.
<!-- /edition -->
<!-- edition:store -->
* **Supported video**: the formats Blender's movie reader opens — MP4, MOV,
  M4V, MKV, AVI, WebM, MXF, MPEG, WMV, FLV, MTS/M2TS/TS. HDR10 / HLG video is
  read as HDR on Blender 5.x (as 8-bit SDR on 4.x).
<!-- /edition -->
* **Blender renders**: *Media → Import Render Result*, *Render Still to ColorGD*
  (renders the current frame, then imports it), or *Import Blender Image*.
* Right-click a clip for **Replace / Relink Media**, **Show in Folder**,
  reorder and remove.

### Input colour space

Every clip has an **Input Colour Space** (Inspector → Grade → *Clip & Color
Management*). ColorGD reads the tag from video files when present. When the
file does not say, ColorGD **assumes** (sRGB for images, Rec.709 for video,
Linear for EXR/HDR) and shows an **"assumed"** warning — check it.

Available input spaces: sRGB, Rec.709, Gamma 2.2, Linear Rec.709, Display P3,
Rec.2020, **Rec.2100 PQ (HDR10)**, **Rec.2100 HLG**, ACEScg, ACES2065‑1,
ACEScct, Sony S‑Log3, Canon C‑Log3, Panasonic V‑Log, ARRI LogC3.

### HDR video (HDR10 / PQ and HLG)

* Clips tagged `smpte2084` (PQ / HDR10) or `arib-std-b67` (HLG) are detected
  automatically and decoded at full 10/12-bit precision.
* Levels: linear **1.0 = HDR reference white** (203 cd/m² for PQ, 75 % signal
  for HLG, per ITU-R BT.2408), so HDR and SDR material sit at the same level.
  PQ can carry up to ~49× reference white (10 000 cd/m²), HLG up to ~3.8×.
* HLG is decoded as scene light (inverse OETF); the HLG system gamma / OOTF of
  a particular display is not applied.
* **HDR to SDR** (Inspector → Grade → Clip & Color Management, shown for HDR
  clips): when an HDR clip is viewed or exported in an SDR space, highlights
  above the **Shoulder** level roll off smoothly toward white instead of
  clipping. It keeps hue (works on the brightest channel). Turn it off to
  handle highlights yourself (HDR page, curves).
* Blender's UI is SDR, so the viewer always shows the SDR rendition; scopes
  measure that rendition.
* The **Log** grading space is recommended for HDR: the wheels then respond
  evenly across stops.

---

## 3. Grading

The pipeline order is:

`Input → White Balance → HDR zones → [Group A] → [Group B] → Effects → Output`

Group A (re-orderable): **Primaries, Log, Curves, Color Mixer**.
Group B (re-orderable): **Qualifier, LUT, Look**.
Each node has enable, mix and reset (Inspector → Grade → *Node Stack*).

### Wheels (Primaries page)
* **Lift / Gamma / Gain / Offset** — drag inside a wheel to push colour,
  drag the strip under it for the master value, or type exact Y/R/G/B values.
* Double-click a wheel or value to type a number; right-click to reset.
* Top row: Temp, Tint, Contrast, Pivot, Mid/Detail. Bottom row: Color Boost,
  Shadows, Highlights, Saturation, Hue, Lum Mix.
* **Log** page: Shadow / Midtone / Highlight / Offset wheels with ranges.
* **HDR** page: zone exposure and colour (Dark, Shadow, Light, Highlight, Specular).
* **Color Mixer**: hue / saturation / luminance per colour band.

### Curves
Master Y and R/G/B custom curves plus Hue‑vs‑Hue, Hue‑vs‑Sat, Hue‑vs‑Lum,
Lum‑vs‑Sat and Sat‑vs‑Sat. Click to add a point, drag to move, right-click a
point to delete it. *Smooth* toggles monotone spline vs. linear.

### Eyedroppers
* **White balance picker** (viewer header): click something neutral.
* **Qualifier picker / add**: click a colour to select it.

### Qualifier (Secondary tab)
HSL key with softness, matte blur, denoise, clean black/white and invert.
*Highlight* shows the matte on the viewer. Adjustments inside the selection:
hue shift, saturation, luminance gain.

### Power windows (Secondary tab)
Up to four shape masks per clip, each with its own correction (exposure,
contrast, saturation, colour balance) inside — or, with *Outside*, outside —
the shape. Shapes: **circle / ellipse, rectangle, gradient** (a soft straight
edge; the arrow points to the corrected side) and **free shape** (up to 12
points). Windows are applied before the primaries, on the scene-linear image.
* *Add*: the Circle / Rect / Gradient / Free buttons turn on the next free
  window. The active window shows in the viewer with handles: drag the centre
  to move it, the corner handle to resize (Shift keeps the ratio), the top
  handle to rotate (Shift: 15° steps). The faint outlines show the softness.
* *Free shape*: click points in the viewer; right-click, Enter or Esc
  finishes. Drag a point to move it; *Clear Shape* starts again.
* **Tracking** (video): *Forward* / *Backward* follow the window from the
  playhead to the end / start of the clip (or shot). *Track* chooses what is
  followed:
  * *Position* — one point under the window centre (template matching on a
    640 px luma image; on a flat area the template grows until it finds
    detail). Size and rotation stay.
  * *Position, Scale, Rotation* (default) — up to 24 feature points inside
    the window are followed; a similarity (move, zoom, turn) is fitted to them
    every frame and points that disagree (occlusions, reflections) are ignored.
    Each point is compared with its first appearance, warped by the current
    zoom and turn, so the track does not drift; lost points are replaced by
    new ones. The window grows / shrinks and turns with the object.
  * *Perspective* — as above, but a full perspective (planar) map is fitted,
    for a flat surface seen at a changing angle (a sign, a screen, a wall).
    The perspective is only changed when at least 8 points agree and explain
    the motion clearly better than a move / zoom / turn; otherwise that frame
    keeps the perspective it had (so a window with few points never folds).
    Free shapes bend with the perspective; a circle or rectangle can only
    move, scale and turn — *Convert to Free Shape* (the curve button next to
    the shape) turns it into a free shape first (ellipse → 12 points,
    rectangle → 4).
  The region tracker also copes with hard footage:
  * Motion is predicted from the previous frames, so steady fast pans, zooms
    and turns are followed (only a sudden change of more than about 20 %
    zoom or 12° turn *against* the prediction counts as a failure).
  * After a sudden jump (whip pan, camera shake) the whole region is searched
    again at low resolution over a third of the frame.
  * Blurred frames are matched with blurred templates; frames that still
    cannot be matched (heavy motion blur, something passing in front) are
    bridged for up to 5 frames and filled in from the frames around them
    once the region is found again.
  * Points found later (to replace lost ones) only steer the window after
    they have moved with it for 3 frames, so something sliding in front of
    the region (a tree in the foreground, a passer-by) does not drag the
    window onto itself.
  * At a cut the whole picture changes; points can still "match" unrelated
    texture in the next shot, so there the whole region must look as it did,
    and tracking stops at the cut ("stopped at the shot change at frame N").
  Tracking stops — and says at which frame — when the region cannot be found
  for more than 5 frames in a row (it left the picture, a cut, a long
  occlusion), or when too few points agree. It works best on a window over
  one rigid, detailed surface: a window that spans things at different
  distances (a person and the wall behind), or an object that changes shape
  (smoke, a transforming CG robot), can stretch, shrink or slide — check the
  track and re-track from the frame where it went wrong. Move the window there and track
  again from that frame. Editing a tracked
  window (dragging, resizing, adding points) edits its untracked base shape,
  so the edit stays correct on every frame.

### LUTs
Load `.cube` 1D or 3D LUTs (Inspector → Grade → LUT). Strength and
trilinear/tetrahedral interpolation. A missing LUT file is reported, never
crashes. Set a LUT folder in Preferences to browse it.

### Colour effects
*Effects* also holds:
* **Noise Reduction** — edge-preserving spatial denoise (luma and chroma):
  pixel differences below *Threshold* are smoothed, edges and detail above it
  are kept. It works on one frame at a time; strong settings soften fine
  texture. For moving footage combine it with Temporal Noise Reduction.
* **Temporal Noise Reduction** (video) — averages each pixel with the same
  pixel in the neighbouring frames (*Frames*: 2 means two before and two
  after). *Motion Compensation* lines the neighbouring frames up first: the
  camera movement (a shift of the whole picture), then block by block
  (32 × 32 pixel blocks, motion up to about 24 pixels per frame), so moving
  objects, zooms and turns are denoised too. Pixels that still differ more
  than *Motion Threshold* (an object's edge, motion the blocks could not
  follow, something appearing) get little or no weight, so nothing smears —
  such areas keep some of their noise. The frame's own noise level is
  measured too: where a lined-up neighbour differs by more than that noise
  can explain (fine texture moving in its own way, like leaves in wind), it
  is not averaged, so detail is not blurred. With little grain and very busy
  motion, lower *Motion Threshold* (e.g. 0.03). The viewer shows it when playback is paused (it computes in the
  background and shows "Temporal NR…" meanwhile); during playback the frame
  is shown without it. Export always applies it, which makes export much
  slower (about 4 s per 1080p frame and 2 s per 720p frame with *Frames* = 2
  and motion compensation on the test machine).
* **Skin Beautify** — smooths skin-coloured areas only (selected by the skin
  hue range, *Hue Width*), keeping detail larger than *Detail*; the rest of
  the picture is untouched.
* **Gamut Compression** — pulls colours that lie outside the working gamut
  (negative components, e.g. from saturated LEDs or wide-gamut cameras) back
  inside smoothly, in the manner of the ACES reference gamut compression
  (distance limits 1.147 / 1.264 / 1.312). Applied right after the input
  transform. *Threshold* is where compression starts, *Power* how hard it
  bends.

Split Toning, Color Tint, Film Look, Vignette, Film Grain, Glow, Bloom,
Halation, Sharpen, Softness, Midtone Detail. Blur-based effects are resolution
independent (specified relative to 1080p).

### Grading space
*Video (sRGB curve)* — wheels behave like a display-referred grade (default).
*Log (ACEScct curve)* — wheels operate on a log signal (scene-referred feel).

---

## 4. Viewer and comparison

* Compare modes: **Graded, Original, Wipe ↔, Wipe ↕, Split (side by side)**.
  Drag the wipe handle. Alt+W cycles modes.
* **Bypass** (Shift+D) shows the ungraded image.
* **Clipping** marks values above 1 (magenta) and below 0 (blue).
* **Reference**: compare against the original or a stored snapshot (A/B/C).
  Snapshots are stored from the viewer bar and appear in the Gallery tab.
* **Ref Shot**: compare against the *Shot Match* reference clip, graded with
  its own grade (at its current frame) — the colourist's "wipe against the
  hero shot". Choosing it while only the graded image is shown opens a
  vertical wipe. The reference is fitted into the current frame for the wipe.
* Zoom with the mouse wheel, pan with middle mouse, Shift+F to fit, 1:1 button.

* **False Color** (bottom bar or *Tool* tab) shows the graded signal level of
  every pixel as a colour band — legend at the top of the viewer:

  | Level (display code) | Colour | Meaning |
  |---|---|---|
  | < 2.5 % | purple | crushed black |
  | 2.5–10 % | blue | deep shadow |
  | 40–48 % | green | middle grey (18 % grey: 41 % Rec.709, 46 % sRGB) |
  | 54–60 % | pink | skin about one stop over grey |
  | 92–99 % | yellow | near clip |
  | > 99 % | red | clipped |

  Other levels are shown in greyscale. With *Clipping* on as well, values
  outside 0–1 stay magenta / blue.
* **Frame guides** (*Tool → Exposure & Framing Aids*): aspect masks 2.39:1,
  2.00:1, 1.85:1, 16:9, 4:3, 1:1, 4:5, 9:16 with adjustable opacity, action /
  title safe areas (93 % / 90 %), rule of thirds and centre cross. Guides are
  viewer overlays only — they never change the export (use *Export →
  Resolution / Fit* for that).

## 5. Scopes
Waveform (luma), RGB Parade, Vectorscope (with the skin-tone line, the same
hue the *Skin* qualifier presets select) and Histogram.
Scopes measure the graded output in display space.

## 5b. Tool tab: Shot Match and skin tones

**Shot Match** (*Tool → Shot Match*) makes a shot look like a reference shot —
the everyday job of matching cameras / angles in a scene:
1. Select the hero shot, grade it, press **Set Active Clip as Reference**.
2. Select another shot and press **Match Active Clip** (or **Match All Clips
   to Reference**).

Both shots are rendered through the real ColorGD pipeline at the frame shown,
and the red, green and blue shadows (5 %), midtones (50 %) and highlights
(95 %) plus the overall saturation are measured. ColorGD then solves the
per-channel Lift / Gamma / Gain wheels (and saturation) of the target so these
measurements line up — measured on the real render, so curves, LUTs and
effects are taken into account. Your Master wheels and every other setting
stay as they are, so the result is a normal, editable grade; *Strength*
blends it in, Ctrl+Z undoes it. The panel shows the remaining difference per
channel. Matching works best between shots of the same scene; for shots with
different content the result is a deliberately conservative approximation
(the panel says so).

**Skin Tones** (*Tool → Skin Tones*): **Isolate Skin** sets the HSL qualifier
to the skin-tone line (corrections in the qualifier then affect only skin);
**Protect Skin** selects everything *except* skin (e.g. desaturate or shift
the background while faces stay natural). Turn on *Show Selection* to check
the matte and refine it in the *Qualifier* tab.

## 5c. Tool tab: Printer Lights, ASC CDL, Delivery QC

**Printer Lights** (*Tool → Printer Lights*) — the film-lab way of balancing a
shot: R / G / B / Master exposure in **printer points**, 1 point = 1/12 stop,
applied in scene-linear light (in the White Balance node, before every other
correction), so balance and exposure change like a lab print without moving
the black point or bending the curve. *Step* sets 1, 2, 3 or 6 points per
press; +Cyan / +Magenta / +Yellow remove red / green / blue.
Numpad in the studio (mouse over any studio area): **7 / 8 / 9** red / green /
blue up, **4 / 5 / 6** down, **+ / −** master. Every press is undoable.

**ASC CDL** (*Tool → ASC CDL*) — the industry interchange for a primary grade
(on set, VFX, other grading systems):
* Slope / Offset / Power per channel and Saturation, applied at the start of
  the Primaries node in the current grading space (no-clamp style: values
  below 0 pass through the power unchanged; saturation uses Rec.709 luma).
* **Import CDL** reads `.cdl`, `.cc` and `.ccc`. With *Match Entries to
  Clips* each entry goes to the clip whose file name equals the entry id;
  otherwise the first entry goes to the active clip.
* **Export CDL** writes `.cdl`, `.cc` or `.ccc` (*All Clips*: one entry per
  clip, id = file name).
* **Primaries to CDL** converts Lift / Gamma / Gain / Offset / Contrast / Lum Mix /
  Saturation into the closest CDL (least squares) and resets those wheels, so
  the picture stays the same and the grade can travel as a CDL. The remaining
  difference is shown; it is 0 for lift / gain / offset / contrast /
  saturation and small for gamma (CDL power is a different curve). Hue,
  Colour Boost, Shadows / Highlights and Black / White Level have no CDL
  equivalent and are kept as they are.
* A CDL only means the same thing in another application when it is applied
  in the same colour space — the export dialog names the grading space.

**Delivery QC** (*Tool → Delivery QC*) checks the current frame of the
graded *export* signal (the export colour space, before values are clipped
for the file):
* **EBU R103** (broadcast): R, G, B within −5 … 105 % and luma within
  −1 … 103 %, at most 1 % of the picture outside. **Strict**: every pixel in
  0 … 100 % (web / streaming).
* Also reported: luma min / average / max, blown highlights and crushed
  blacks (% of the frame), neutral balance (average R G B offset of
  near-grey areas — a colour cast shows here) and peak chroma.

## 5d. Tool tab: keyframes, shots, colour chart, lightbox

**Grade keyframes.** *K* (or the *Key* button on the timeline) stores the
whole grade at the playhead. With two or more keyframes the grade blends
between them (*Smooth*: ease in / out; off: linear). Once a clip has
keyframes every change you make is keyed at the playhead automatically, and
moving the playhead shows the animated grade in the inspector. Shift+K
deletes the key at the playhead; the ◆ buttons jump between keys; keyframes
are white / yellow diamonds on the scrub bar. Export renders every frame with
its own grade (keyframes and window tracks).

**Shots & scene cuts.** *Detect Cuts & Split into Shots* reads the whole
video at low resolution, finds hard cuts (a large colour / brightness change
compared with the frames around it — camera moves and flashes inside a shot
are mostly ignored; *Sensitivity* and *Min Shot Length* tune it) and adds every
shot to the media pool as its own clip: the same file, its own frame range and
its own grade. A shot plays and steps only inside its range (the rest of the
scrub bar is shaded). Grade shots separately, then use *Shot Match → Match All
Clips to Reference* to match every shot to a hero shot. *Export → Whole Video
with Shot Grades* (on the source clip) writes one continuous file, every shot
with its own grade.

With *Dissolves & Fades* on (default) gradual transitions are found too: a
**fade** (to / from black or white) splits at its darkest / brightest point,
a **dissolve** (one shot mixing into the next) at its middle (where the mix
is 50 %). A dissolve is recognised when the frames in a window are a steady
mix of the frames before and after it; fades at the very start or end of a
clip do not split it. The report lists hard cuts, dissolves / fades and the
frame range of every transition. Short dissolves (3–7 frames) that would
otherwise be taken for a hard cut are recognised too. A **wipe** (the new
shot replacing the old one area by area, behind a straight edge moving
across or an iris growing from the centre) splits where half the picture
has changed. A transition is only accepted if at least one of the two shots
holds reasonably still around it, so pans are not taken for dissolves.
A flash, explosion or lightning frame that returns to the same picture is not
a cut, and a cut between two similar-looking shots of the same scene (same
light, same set) is still found when it is sudden.

Tested on a real short film (*Tears of Steel*, 12 min, 17 620 frames,
about 1 minute on the test machine, mostly decoding): 148 hard cuts found, including 120 of the
121 changes a standard scene-change detector reports (the remaining one is a
credits animation, not a cut) and some 26 real cuts that detector missed; 4 places
were split that are not cuts (a hologram materialising, an explosion dying
down, a credits animation). Visual effects that sweep across the picture can
be read as a wipe — check the report and merge such shots back by deleting
the extra shot clip.

**Colour chart calibration.** For footage with a 24-patch colour chart (the
classic 4 × 6 layout, dark skin top-left, white bottom-left): *Place Chart*
shows a grid in the viewer — drag its four corners onto the outer corners of
the chart. *Find Chart* finds the chart in the current frame automatically
(it looks for a 6 × 4 lattice of flat, square patches, tries every
orientation and keeps the one that fits the reference best) and places the
grid; check it and drag the corners if needed. Small charts are searched
again at full resolution (this can take several seconds on 4K frames). A
chart that is partly outside the picture is found from its visible patches
(at least 12, three rows / columns) and its corners are placed outside the
picture where they belong. If it is not found you are told so and place the
corners by hand.

*Calibrate from Chart* measures the patches on the source in scene-linear
and solves a 3 × 3 matrix (exposure, white balance and colour response) so
the patches match the reference values; the ΔE2000 error before and after is
shown. Patches outside the picture are left out, and so are patches that
disagree strongly with the rest (covered by a finger or a clip, a
reflection) — at most six, and at least 12 must remain; the report lists
them under *Left out*. The matrix is
applied right after the input transform; *Amount* blends it. The reference is
the published average chart (D65 sRGB); individual charts differ slightly.

**Lightbox.** The *Lightbox* button (viewer bottom bar, or *Tool → Lightbox*)
replaces the viewer with a grid of every clip and shot, each rendered with its
own grade at its playhead. Click a tile to select the clip, double-click to
open it; mouse wheel scrolls, Ctrl+wheel changes the tile size.

## 6. Timeline (video)
Space play/pause, ←/→ step (Shift = 10 frames), Home/End or Shift+↑/↓ jump
to start/end, I/O to set the in/out range, playback speed and Loop. The keys
work with the mouse over any studio area.

<!-- edition:full -->
**How playback works** (full edition). A background thread keeps one FFmpeg process
decoding ahead of the playhead (up to 24 frames) at the preview resolution,
straight into the GPU upload format. Frames are shown on the clip's own frame
boundaries; if decoding falls behind, frames are dropped (the clock never
slows down) and the decoder seeks ahead to catch up. During playback only the
viewer and the timeline redraw, and the scopes refresh a few times a second.
Smoothness therefore depends on FFmpeg decode speed: if a clip stutters, lower
*Preferences → Preview Quality* (e.g. Draft, 960 px). Measured on the test
machine: 720p25, 4K30 and HDR10 clips play at full rate; 1080p60 at about
50 fps with Balanced quality.
<!-- /edition -->
<!-- edition:store -->
**How playback works.** While a clip plays, the add-on's timer decodes the
frames just ahead of the playhead with Blender's movie reader (a little at a
time, between redraws) at the preview resolution. If decoding falls behind,
frames are dropped (the clock never slows down). During playback only the
viewer and the timeline redraw, and the scopes refresh a few times a second.
If a clip stutters, lower *Preferences → Preview Quality* (e.g. Draft, 960 px).
<!-- /edition -->

---

## 7. Presets

17 built-in looks: Clean Natural, Cinematic Teal & Orange, Hollywood Contrast,
Warm Golden Hour, Cold Nordic, Vintage 70s Film, Soft Film, Moody Dark, Urban
Night, Luxury Commercial, Documentary Neutral, Pastel Dream, Dramatic Noir,
Summer Vibes, Professional Film Look, Bleach Bypass, Clean Black & White.

* Click a preset to apply. **Replace** applies it from neutral; **Mix**
  blends from the current grade. **Strength** scales it.
* Thumbnails are rendered from the active clip.
* Right-click: favourite, edit, duplicate, update from current grade, export,
  delete. Built-in presets are read-only (duplicate to edit).
* Save your own with *Presets → Save Preset*.
* Import/export `.colorgdpreset` files to share looks.

## 8. Auto Grade

*Inspector → Auto*. ColorGD **measures** the image (exposure, contrast,
white balance, saturation, shadow/highlight distribution) and derives a
correction by rendering through the real pipeline and iterating. Then a style
can be layered on: Natural, Cinematic, Warm Cinema, Cool Cinema, Moody,
Vibrant, Soft Film, High Contrast, Balanced Professional, Vintage.
*Variations* renders several options to the Gallery to choose from.

This is rule-based image analysis, **not machine learning** — it can be wrong
on unusual images; always review the result.

---

## 9. Export

*Inspector → Export* (never overwrites the source — ColorGD refuses).

**Images**: PNG (8/16), JPEG, TIFF (8/16), OpenEXR (16/32 float, ZIP/PIZ/…).
Export the current clip, all clips, or the current video frame.

<!-- edition:full -->
**Video** (full edition: needs FFmpeg; see *Editions* for the other): H.264 / H.265 (8/10-bit, MP4/MOV), Apple ProRes
422 HQ / 4444 (MOV), DNxHR HQ (MOV). Files are tagged with the colour
primaries / transfer / matrix of the chosen output space.

**HDR video export**: choose output space *Rec.2100 PQ (HDR10)* or
*Rec.2100 HLG* (with *Auto*, an HDR source is exported in its own HDR
space). HDR export is always 10-bit (8-bit settings are raised to 10;
8-bit-only DNxHR HQ is refused). H.265 is recommended — the HDR signalling is
also written into the HEVC stream.

**HDR10 metadata** (PQ output with H.265, *Video → HDR10 Metadata*):
* *Mastering Display* (SMPTE ST 2086): presets P3-D65 1000 / 4000 nits,
  Rec.2020 1000 / 4000 nits, *Custom* (primaries, max / min luminance) or
  *Don't Write*.
* *MaxCLL / MaxFALL* (CTA-861.3): **Measure** grades the export range once
  before encoding and measures the brightest pixel (MaxCLL) and the brightest
  frame average (MaxFALL) of the graded output — the export takes about twice
  as long; **Manual** lets you type the values; or *Don't Write*.
The values are written as HEVC SEI messages (what HDR10 players and video
platforms read) and appear in the export history. Other codecs (ProRes) get
the colour tags only. HLG does not use this metadata.
<!-- /edition -->
<!-- edition:store -->
**Video**: H.264 (8-bit, MP4/MOV), H.265 (8/10-bit, MP4/MOV; Blender 4.4 and
newer), Apple ProRes 422 HQ / 4444 (MOV; Blender 4.5 and newer), with the
source audio, written by Blender's movie writer. Files are SDR and tagged
Rec.709; for an HDR grade export OpenEXR images. Blender 4.2 / 4.3 write 8-bit
H.264 about one code value darker than the grade.
<!-- /edition -->

**Resolution** (*Export → Resolution*): Source, percentage, custom, or a
delivery preset — HD 1080p, 2K DCI Full (2048×1080), 2K Flat (1998×1080),
2K Scope (2048×858), 4K UHD (3840×2160), 4K DCI Full (4096×2160), 4K Flat
(3996×2160), 4K Scope (4096×1716), 8K UHD (7680×4320), 8K DCI (8192×4320).
When the source aspect differs, *Fit* keeps the whole picture and adds black
bars (letterbox / pillarbox — added after grading, so lift never tints them),
*Fill* crops the source (centred) to fill the frame, *Stretch* scales to the
exact size. The panel shows the resulting picture / bar / crop size.
Upscaling (e.g. 1080p → 8K) is a high-quality resize, not added detail.

CRF or bitrate, source or custom fps, in/out range. Audio: AAC, copy, PCM or none.
Progress, ETA and **Cancel** (ESC) are shown; a cancelled export leaves no
partial file.

**Output space**: *Auto* = sRGB for PNG/JPEG/TIFF stills (also frames taken
from a video), Linear for EXR, Rec.709 for video — an HDR video keeps its
PQ / HLG space.

**LUT export**: *Export → Export Grade as LUT* bakes the per-pixel part of
the grade (spatial effects such as blur, grain, vignette cannot be part of a
LUT and are excluded — you are told so).

GPU is used when available; CPU fallback gives the same result (verified by
the GPU/CPU parity test-suite).

## 10. Blender render integration

*Inspector → Export → Blender Render*: enable **Grade Render Output** and pick
the clip whose grade to use. Every frame Blender saves during F12 (with "Save"
/ write_still) or an animation render is read back, graded with the exact
ColorGD pipeline and written **next to it** with a suffix (default
`_colorgd`). Blender's own output is untouched.

Not supported (honestly): grading inside Blender's compositor node tree
(Blender has no LUT/custom-shader node that can reproduce the grade exactly),
and grading the unsaved Render Result window.

---

## 11. Projects

`.colorgd` files store media paths (absolute + relative), input spaces,
grades, snapshots and export settings.

* *Project → Save / Save As / Open / Open Recent*.
* Missing media is detected on open; *Relink Missing Media* searches a folder for
  the missing file names. Moving a project folder together with its media
  relinks automatically (relative paths).
* **Recovery**: grades are auto-saved every 90 s while the studio is open
  (can be disabled in Preferences). *Project → Recover Last Session* restores them.
* The grade is also stored inside the .blend file (scene data).

## 12. Preferences

*Edit → Preferences → Add-ons → ColorGD*:
General (GPU on/off, preview quality, UI scale, drag sensitivity, accent
<!-- edition:full -->
colour, autosave), Paths (FFmpeg folder, preset folder, LUT folder, config
folder, clear cache), Keymap (re-map every shortcut, conflict report),
System (GPU backend, FFmpeg version, cache stats).
<!-- /edition -->
<!-- edition:store -->
colour, autosave), Paths (preset folder, LUT folder, config folder, clear
cache), Keymap (re-map every shortcut, conflict report), System (GPU backend,
video backend, cache stats).
<!-- /edition -->

## 13. Keyboard shortcuts

| Key | Action |
|---|---|
| F10 | Open / close studio |
| Space | Play / pause (mouse over any studio area) |
| ← / → | Previous / next frame (Shift: 10 frames) |
| Home / End, Shift+↑ / Shift+↓ | Jump to start / end (Home over an image: fit view) |
| I / O | Set in / out point |
| K / Shift+K | Keyframe the grade / delete the keyframe at the playhead |
| Right-click / Enter / Esc (viewer) | Finish drawing a free-shape window |
| Shift+D | Bypass grade |
| (bottom bar) False Color | Exposure false colour on / off |
| Numpad 7 / 8 / 9, 4 / 5 / 6 | Printer lights red / green / blue up, down |
| Numpad + / − | Printer lights master up / down |
| Alt+W | Cycle compare mode |
| Shift+F | Fit view |
| Ctrl+Shift+O | Import media |
| Ctrl+Shift+C / V | Copy / paste grade |
| Double-click value | Type a value |
| Right-click value | Reset value |
| Ctrl+Z | Undo (grade changes are undoable) |

## 14. Troubleshooting

<!-- edition:full -->
* **"FFmpeg not found"** (full edition) — install FFmpeg (https://ffmpeg.org) and set its
  `bin` folder in Preferences → Paths, or put it on PATH. Images work
  without FFmpeg.
<!-- /edition -->
* **Viewer is grey / layout broken** — *Settings → Rebuild Studio Layout*.
* **Colours look wrong** — check the clip's Input Colour Space (the
  "assumed" warning) and the viewer output space.
* **HDR clip looks flat / grey** — that is the SDR rendition of HDR: raise
  the *Shoulder*, use contrast / curves, or export in an HDR space.
* **HDR export plays washed out** — the player or screen is not in HDR mode,
  or ignores the tags (try VLC, mpv, or a recent browser on an HDR display).
* **Slow preview** — lower *Preview Quality* in Preferences; GPU must be on.
* **Logs** — Blender's system console (*Window → Toggle System Console*).
