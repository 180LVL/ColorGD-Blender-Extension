# Third-party software

ColorGD itself contains no third-party source code. It relies on:

| Component | Use | License | Shipped with ColorGD? |
|---|---|---|---|
| Blender (bpy, gpu, blf) | host application, GPU, UI | GPL-3.0-or-later | No (host) |
| NumPy | CPU pipeline, analysis | BSD-3-Clause | No (bundled with Blender) |
<!-- edition:full -->
| FFmpeg / FFprobe | video decode / encode, audio | LGPL-2.1+ or GPL-2+ depending on build | **No** — installed separately by the user |

FFmpeg is executed as an external program (subprocess); it is not linked into
ColorGD. Codec licensing (H.264/H.265 patents, ProRes, DNxHR) depends on the
FFmpeg build and your jurisdiction; you are responsible for using a build
appropriate for your purpose.
<!-- /edition -->
<!-- edition:store -->

Video is decoded and encoded by Blender's own movie reader and writer (the
FFmpeg libraries that are part of Blender); ColorGD ships and calls no other
program.
<!-- /edition -->

Colour science references used for the formulas (no code copied):
IEC 61966-2-1 (sRGB), ITU-R BT.709 / BT.1886 / BT.2020, SMPTE ST 2065-1 and
Academy S-2016-001 (ACEScct), and the published camera log specifications of
Sony (S-Log3), Canon (C-Log3), Panasonic (V-Log) and ARRI (LogC3).
