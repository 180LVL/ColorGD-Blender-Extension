# Installing ColorGD

## Requirements
* Blender **4.2 or newer** (tested on 5.1, Windows, OpenGL backend).
* **FFmpeg** (optional, needed for video): https://ffmpeg.org/download.html
  — any recent build with `ffmpeg` and `ffprobe`.

## Install
1. Open Blender → *Edit → Preferences → Get Extensions*.
2. Top-right ▾ menu → **Install from Disk…** → choose `colorgd-1.0.0.zip`.
3. ColorGD is enabled automatically. (Blender 4.2+ treats it as an extension;
   the same ZIP also installs through *Add-ons → Install from Disk*.)

## FFmpeg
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
