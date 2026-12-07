"""Generate the synthetic example media (no third-party content)."""
import os, subprocess, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from colorgd.media.image_io import write_png

out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "media")
os.makedirs(out, exist_ok=True)
W, H = 1600, 900
y, x = np.mgrid[0:H, 0:W].astype(np.float32)
u, v = x / (W - 1), y / (H - 1)
# sky-ish gradient, warm ground, colour chips, grey ramp: a slightly warm, low contrast "camera" image
img = np.zeros((H, W, 3), np.float32)
sky = np.stack([0.18 + 0.15 * v, 0.24 + 0.15 * v, 0.38 + 0.08 * v], -1)
ground = np.stack([0.20 - 0.12 * v, 0.14 - 0.09 * v, 0.08 - 0.05 * v], -1)
mask = (v < 0.55).astype(np.float32)[..., None]
img = sky * mask + ground * (1 - mask)
# sun glow
d = np.sqrt((u - 0.75) ** 2 + ((v - 0.45) * H / W) ** 2)
img += np.exp(-(d / 0.05) ** 2)[..., None] * np.array([0.9, 0.7, 0.4], np.float32)
# colour chips
chips = [(0.75, 0.2, 0.2), (0.85, 0.5, 0.15), (0.85, 0.8, 0.2), (0.25, 0.65, 0.3), (0.2, 0.6, 0.7),
         (0.2, 0.3, 0.75), (0.5, 0.25, 0.7), (0.75, 0.25, 0.55), (0.80, 0.62, 0.52), (0.55, 0.40, 0.32)]
for i, c in enumerate(chips):
    x0 = 80 + i * 145
    img[620:740, x0:x0 + 120] = np.array(c, np.float32) ** 2.2
# grey ramp
ramp = np.linspace(0.02, 0.95, 11, dtype=np.float32)
for i, g in enumerate(ramp):
    x0 = 80 + i * 130
    img[780:860, x0:x0 + 120] = g ** 2.2
img = 0.015 + img * 0.9  # slightly lifted blacks
img *= np.array([1.06, 1.0, 0.9], np.float32)  # warm cast
img = np.clip(img, 0, 1) ** (1 / 2.2)  # display encode (gamma 2.2)
write_png(os.path.join(out, "colorgd_test_scene.png"), img[::-1].copy(), 16)
vid = os.path.join(out, "colorgd_test_clip.mp4")
if not os.path.exists(vid):
    subprocess.check_call(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                           "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25:duration=4",
                           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
                           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-colorspace", "bt709",
                           "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-shortest", vid])
print("ok", os.listdir(out))


# ---------------------------------------------------------------------------
# HDR test clips: HDR10 (PQ) and HLG, 10-bit HEVC, Rec.2020, properly tagged.
# Scene linear with 1.0 = reference white (203 cd/m2): grey 0.18, white 1.0,
# bright patches 2 / 4 / 10 (406 / 812 / 2030 cd/m2) and a moving 20x sun.
# ---------------------------------------------------------------------------
from colorgd.core import color_math as cm  # noqa: E402

HDR_PATCHES = [(0.18, (40, 40)), (1.0, (140, 40)), (2.0, (240, 40)), (4.0, (340, 40)), (10.0, (440, 40))]


def hdr_frame(i, w=640, h=360):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    lin = np.zeros((h, w, 3), np.float32)
    lin[...] = np.stack([0.05 + 0.25 * yy / h, 0.08 + 0.3 * yy / h, 0.15 + 0.4 * yy / h], -1)  # sky (top-down image)
    for level, (x0, y0) in HDR_PATCHES:
        lin[y0:y0 + 60, x0:x0 + 80] = level
    for j, c in enumerate([(0.6, 0.1, 0.1), (0.1, 0.5, 0.15), (0.1, 0.15, 0.6), (0.7, 0.6, 0.1)]):
        lin[150:210, 40 + j * 100:120 + j * 100] = c
    sx, sy = 120 + i * 8, 280
    d = np.sqrt((xx - sx) ** 2 + (yy - sy) ** 2)
    lin += (20.0 * np.exp(-(d / 18.0) ** 2))[..., None] * np.array([1.0, 0.85, 0.6], np.float32)
    return cm.apply_matrix(lin, cm.gamut_matrix("REC709", "REC2020"))


def write_hdr_clip(path, tf, trc):
    if os.path.exists(path):
        return
    w, h, n = 640, 360, 50
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le",
           "-s", "%dx%d" % (w, h), "-r", "25", "-i", "-",
           "-vf", "scale=out_color_matrix=bt2020:out_range=tv,format=yuv420p10le",
           "-c:v", "libx265", "-preset", "fast", "-crf", "14", "-tag:v", "hvc1",
           "-x265-params", "colorprim=bt2020:transfer=%s:colormatrix=bt2020nc:repeat-headers=1%s"
           % (trc, ":hdr10=1" if trc == "smpte2084" else "") + ":log-level=error",
           "-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", trc, "-color_range", "tv", path]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(n):
        sig = np.clip(cm.encode(hdr_frame(i), tf), 0, 1)
        p.stdin.write(np.round(sig * 65535).astype("<u2").tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg failed for " + path)


write_hdr_clip(os.path.join(out, "colorgd_test_hdr10_pq.mp4"), cm.TF_PQ, "smpte2084")
write_hdr_clip(os.path.join(out, "colorgd_test_hdr_hlg.mp4"), cm.TF_HLG, "arib-std-b67")
print("hdr ok", sorted(os.listdir(out)))
