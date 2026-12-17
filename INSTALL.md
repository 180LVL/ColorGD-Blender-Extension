# Installing ColorGD

## Requirements
* Blender **4.2 or newer**. Tested on 4.2.23 LTS, 4.3.2, 4.4.3, 4.5.17 LTS, 5.0.1, 5.1.2,
  5.2.5 LTS and 5.3.1 (Windows 10; OpenGL, and Vulkan on 5.3).
* Full edition only: **FFmpeg** (optional, needed for video): https://ffmpeg.org/download.html
  — any recent build with `ffmpeg` and `ffprobe`. The Blender Extensions edition uses
  Blender's built-in FFmpeg and needs nothing else (see the README, *Two editions*).

## Install
1. Open Blender → *Edit → Preferences → Get Extensions*.
2. Blender Extensions edition: search "ColorGD" there and click **Install**.
   Full edition: top-right ▾ menu → **Install from Disk…** → choose `colorgd-1.1.0.zip`.
3. ColorGD is enabled automatically (it is a Blender extension). Both editions
   use the same id, so install one or the other.

## FFmpeg (full edition)
ColorGD looks for FFmpeg in: the folder set in *Preferences → Add-ons →
ColorGD → Paths → FFmpeg Folder*, then `PATH`, then common locations
(`C:\ffmpeg\bin`, `/usr/bin`, `/opt/homebrew/bin`, …). *System* tab shows
the version found.

## First steps
1. Press **F10** (or F3 → "ColorGD Studio").
2. *Media → Import Media…* and open `examples/media/colorgd_test_scene.png`
   or `colorgd_test_clip.mp4` (HDR: `colorgd_test_hdr10_pq.mp4`, `colorgd_test_hdr_hlg.mp4`), or open the example project
   `examples/example_project.colorgd` (*Project → Open Project*).
3. Grade with the wheels, apply a preset, export from the *Export* tab.

## Uninstall
*Preferences → Get Extensions* (or Add-ons) → ColorGD → ▾ → **Uninstall**.
User presets, recent projects and recovery files live in the extension's
user folder (*Preferences → ColorGD → Paths → Open Config Folder*); delete it
to remove everything.
