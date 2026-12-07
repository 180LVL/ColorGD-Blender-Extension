"""Field test: run ColorGD's analysis tools on real footage and write a report.

    python tools/field_test.py VIDEO [VIDEO ...] --out REPORT_DIR [--cuts] [--track] [--tnr]

Runs outside Blender (core + FFmpeg only; needs numpy, Pillow for the images).
Real footage has no ground truth, so every test measures something that can be
checked without one, and writes pictures for a person to look at:

* **cuts** - shot boundaries (hard cuts, dissolves, fades, wipes) from
  ``scene_detect``, compared with FFmpeg's own scene-change score as an
  independent second opinion; a contact sheet of the frames around every
  boundary and around every place where the two disagree.
* **track** - picks well-textured regions, tracks them forward with the region
  tracker, then tracks back from the last frame to the first: the
  forward-backward error (how far the region lands from where it started) is a
  ground-truth-free accuracy measure. Overlay sheets show the tracked quads.
* **tnr** - temporal noise reduction of a middle frame: noise level (Immerkaer
  estimate on flat areas) before / after, detail kept (gradient energy on
  textured areas), and the largest change in moving areas (smearing); crops of
  original vs. denoised. ``--tnr-noise 0.02`` adds grain to the frames first:
  then the clean frame is known and the error against it is reported too.

The report is ``report.json`` plus PNG sheets in ``REPORT_DIR``.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from colorgd.core import scene_detect as sd  # noqa: E402
from colorgd.core import temporal_nr as tn  # noqa: E402
from colorgd.core import tracker as tk  # noqa: E402
from colorgd.media import ffmpeg_tools as ff  # noqa: E402

try:
    from PIL import Image, ImageDraw
except ImportError:            # pictures are optional
    Image = ImageDraw = None


# ---------------------------------------------------------------- helpers
def read_frames(info, start, count, w, h, hp=False):
    rd = ff.FrameReader(info, start, w, h, high_precision=hp)
    out = []
    try:
        for _ in range(count):
            fr = rd.read()
            if fr is None:
                break
            out.append(fr[::-1])   # the reader gives the bottom row first
    finally:
        rd.close()
    return out


def to_img(arr):
    a = np.clip(np.asarray(arr)[..., :3], 0, 1)
    return Image.fromarray((a * 255 + 0.5).astype(np.uint8))


def sheet(rows, path, label_h=16):
    """rows: list of (label, [arrays]) -> one PNG grid."""
    if Image is None or not rows:
        return None
    th, tw = rows[0][1][0].shape[:2]
    ncol = max(len(r[1]) for r in rows)
    W, H = ncol * (tw + 4) + 4, len(rows) * (th + label_h + 6) + 4
    can = Image.new("RGB", (W, H), (24, 24, 24))
    d = ImageDraw.Draw(can)
    y = 4
    for label, imgs in rows:
        d.text((6, y), label, fill=(230, 230, 230))
        for i, a in enumerate(imgs):
            can.paste(to_img(a), (4 + i * (tw + 4), y + label_h))
        y += th + label_h + 6
    can.save(path)
    return path


# ---------------------------------------------------------------- cuts
def ffmpeg_scene_frames(path, thr=0.35):
    """Times (s) FFmpeg's own scene-change score marks as a new picture: an independent reference."""
    cmd = [ff.ffmpeg_path(), "-hide_banner", "-i", path, "-vf",
           "scale=320:-2,select='gt(scene,%.2f)',showinfo" % thr, "-an", "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    return [float(m.group(1)) for m in re.finditer(r"pts_time:\s*([0-9.]+)", p.stderr)]


def test_cuts(path, out, tag, sens=0.5):
    info = ff.probe(path)
    t0 = time.time()
    rd = ff.FrameReader(info, 0, 160, 90, high_precision=False)
    sigs, small = [], []
    try:
        while True:
            fr = rd.read()
            if fr is None:
                break
            sigs.append(sd.frame_signature(fr))
            small.append(fr[::-2, ::2].astype(np.float32))      # 80 x 45 for the contact sheet
    finally:
        rd.close()
    t_read = time.time() - t0
    kw = dict(threshold=0.45 - 0.35 * sens, ratio=4.0 - 2.0 * sens, min_shot=8)   # as the Detect Cuts button
    t0 = time.time()
    cuts = sd.detect(sigs, **kw)
    trans = sd.transitions(sigs, cuts, threshold=0.05 + 0.06 * (1.0 - sens))
    bounds = sd.boundaries(cuts, trans, len(sigs), kw["min_shot"])
    t_an = time.time() - t0
    fps = info.fps or 24.0
    ref = sorted({int(round(t * fps)) for t in ffmpeg_scene_frames(path)})
    ours = bounds[1:]
    matched = [r for r in ref if any(abs(r - b) <= 2 for b in ours)]
    in_trans = [r for r in ref if r not in matched and any(a - 2 <= r <= b + 2 for _k, a, b, _c in trans)]
    only_ref = [r for r in ref if r not in matched and r not in in_trans]
    only_ours = [b for b in ours if not any(abs(r - b) <= 2 for r in ref)]
    # contact sheets: every boundary we found, then every disagreement
    def strip(c):
        return [small[min(len(small) - 1, max(0, c + d))] for d in (-3, -1, 0, 1, 3)]
    rows = []
    kinds = {c: "cut" for c in sd.kept_cuts(cuts, trans)}
    for k, a, b, c in trans:
        kinds[c] = "%s %d-%d" % (k.lower(), a, b)
    for b in ours:
        rows.append(("%s @%d  %s" % (tag, b, kinds.get(b, "cut")), strip(b)))
    pics = []
    for i in range(0, len(rows), 24):
        p = sheet(rows[i:i + 24], os.path.join(out, "%s_cuts_%02d.png" % (tag, i // 24)))
        pics.append(p)
    dis = [("ffmpeg only @%d" % r, strip(r)) for r in only_ref] + [("ours only @%d" % b, strip(b)) for b in only_ours]
    for i in range(0, len(dis), 24):
        pics.append(sheet(dis[i:i + 24], os.path.join(out, "%s_disagree_%02d.png" % (tag, i // 24))))
    return {
        "frames": len(sigs), "read_s": round(t_read, 1), "analyse_s": round(t_an, 1),
        "boundaries": len(ours), "hard_cuts": len(sd.kept_cuts(cuts, trans)),
        "dissolves": sum(t[0] == "DISSOLVE" for t in trans), "fades": sum(t[0] == "FADE" for t in trans),
        "wipes": sum(t[0] == "WIPE" for t in trans), "transitions": trans,
        "ffmpeg_changes": len(ref), "agree": len(matched), "ffmpeg_inside_our_transition": len(in_trans),
        "ffmpeg_only": only_ref, "ours_only": only_ours, "pictures": [p for p in pics if p],
    }


# ---------------------------------------------------------------- tracking
def pick_regions(lum, n=3, half=0.08):
    """Centres (u, v) of the n most textured, non-overlapping square regions."""
    h, w = lum.shape
    hx, hy = int(half * w / (w / h)), int(half * h)
    best = []
    for cy in range(hy + 8, h - hy - 8, max(4, hy // 2)):
        for cx in range(hx + 8, w - hx - 8, max(4, hx // 2)):
            pts = tk.features(lum, (cx - hx, cy - hy, cx + hx, cy + hy), 24)
            best.append((len(pts), cx, cy))
    best.sort(reverse=True)
    out = []
    for cnt, cx, cy in best:
        if cnt < 8:
            break
        if all(abs(cx - ox) > 2 * hx or abs(cy - oy) > 2 * hy for _c, ox, oy in out):
            out.append((cnt, cx, cy))
        if len(out) >= n:
            break
    return [((cx + 0.5) / w, (cy + 0.5) / h) for _c, cx, cy in out], (hx / w, hy / h)


def test_track(path, out, tag, start=0, length=60, mode="SIMILARITY", regions=None):
    info = ff.probe(path)
    w = 640
    h = int(round(w * info.height / info.width / 2)) * 2
    rgb = read_frames(info, start, length, w, h)
    lum = [tk.luma8(f) for f in rgb]
    n = len(lum)
    centres, half = regions or pick_regions(lum[0])
    res = []
    rows = []
    for ri, c in enumerate(centres):
        t0 = time.time()
        fwd = tk.track_region(list(enumerate(lum)), c, half, mode)
        t_fwd = time.time() - t0
        last = max(fwd.matrices)
        M = fwd.matrices[last]
        cx, cy = c[0] * w - 0.5, c[1] * h - 0.5
        hx, hy = half[0] * w, half[1] * h
        quad0 = np.array([[cx - hx, cy - hy], [cx + hx, cy - hy], [cx + hx, cy + hy], [cx - hx, cy + hy]])
        quad1 = tk._apply(M, quad0)
        c1 = quad1.mean(0)
        def area(q):
            return 0.5 * abs(float(np.dot(q[:, 0], np.roll(q[:, 1], 1)) - np.dot(q[:, 1], np.roll(q[:, 0], 1))))
        s1 = math.sqrt(area(quad1) / area(quad0))     # size change of the window (any mode)
        back = tk.track_region([(i, lum[i]) for i in range(last, -1, -1)], ((c1[0] + 0.5) / w, (c1[1] + 0.5) / h),
                               (half[0] * s1, half[1] * s1), mode)
        fb = None
        if 0 in back.matrices:
            # back maps frame-`last` pixels (around c1) to frame 0; the start quad should come back
            q = tk._apply(back.matrices[0] @ M, quad0)
            fb = float(np.sqrt(((q - quad0) ** 2).sum(1)).max())
        mean_move = float(np.mean([np.sqrt(((tk._apply(m, quad0) - quad0) ** 2).sum(1)).mean()
                                   for m in fwd.matrices.values()]))
        res.append({
            "region": [round(c[0], 3), round(c[1], 3)], "frames_tracked": len(fwd.matrices), "of": n,
            "lost_at": fwd.lost_at, "reason": fwd.reason, "back_reached_start": 0 in back.matrices,
            "fb_error_px": None if fb is None else round(fb, 2),
            "fb_error_pct_of_width": None if fb is None else round(100 * fb / w, 2),
            "mean_motion_px": round(mean_move, 1), "scale_end": round(s1, 3),
            "rot_end_deg": round(math.degrees(math.atan2(M[1, 0], M[0, 0])), 2),
            "ms_per_frame": round(1000 * t_fwd / max(1, len(fwd.matrices)), 1)})
        if Image is not None:
            imgs = []
            for fi in np.linspace(0, n - 1, 6).astype(int):
                im = to_img(rgb[fi])
                if fi in fwd.matrices:
                    qd = tk._apply(fwd.matrices[fi], quad0)
                    ImageDraw.Draw(im).line([tuple(p) for p in qd] + [tuple(qd[0])], fill=(255, 40, 40), width=3)
                imgs.append(np.asarray(im.resize((w // 2, h // 2))) / 255.0)
            rows.append(("%s region %d (%s) frames %d-%d" % (tag, ri + 1, mode, start, start + n - 1), imgs))
    pic = sheet(rows, os.path.join(out, "%s_track_%s.png" % (tag, mode.lower())))
    return {"start": start, "frames": n, "mode": mode, "regions": res, "picture": pic}


# ---------------------------------------------------------------- temporal NR
def _noise_sigma(y):
    """Immerkaer's fast noise estimate (on the flattest 50 % of 16 x 16 blocks)."""
    k = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float64)
    h, w = y.shape
    r = sum(k[i, j] * y[i:h - 2 + i, j:w - 2 + j] for i in range(3) for j in range(3))
    gy, gx = np.gradient(y)
    g = np.hypot(gx, gy)[1:-1, 1:-1]
    bs = 16
    nh, nw = r.shape[0] // bs, r.shape[1] // bs
    rb = np.abs(r[:nh * bs, :nw * bs]).reshape(nh, bs, nw, bs).mean(axis=(1, 3))
    gb = g[:nh * bs, :nw * bs].reshape(nh, bs, nw, bs).mean(axis=(1, 3))
    flat = gb <= np.percentile(gb, 50)
    return float(math.sqrt(math.pi / 2) / 6 * rb[flat].mean())


def test_tnr(path, out, tag, center=None, radius=2, amount=0.8, threshold=0.05, add_noise=0.0):
    info = ff.probe(path)
    w, h = info.width, info.height
    c = center if center is not None else (info.frame_count or 100) // 2
    frames = read_frames(info, c - radius, 2 * radius + 1, w, h, hp=True)
    clean = frames[radius][..., :3].astype(np.float32)
    if add_noise > 0:      # simulate a noisier camera: independent grain in every frame
        rng = np.random.default_rng(7)
        frames = [np.clip(f + rng.normal(0, add_noise, f.shape).astype(np.float32) * (np.arange(f.shape[-1]) < 3),
                          0, 1) for f in frames]
    cur = frames[radius].astype(np.float32)
    lw = np.array([0.2126, 0.7152, 0.0722], np.float32)
    res = {"frame": c, "size": [w, h], "added_noise": add_noise}
    outs = {}
    for motion in (False, True):
        t0 = time.time()
        dn = tn.denoise(frames, radius, amount, threshold, motion)
        outs[motion] = dn
        res["seconds_motion_%s" % motion] = round(time.time() - t0, 2)
    y0 = cur[..., :3] @ lw
    gy, gx = np.gradient(y0)
    grad = np.hypot(gx, gy)
    textured = grad > np.percentile(grad, 80)
    # moving areas: where the neighbours differ from the current frame after camera alignment
    nb = frames[radius + 1][..., :3].astype(np.float32) @ lw
    dx, dy = tn.shift_between(cur, frames[radius + 1])
    nb = tn._shifted(nb, dx, dy)
    moving = np.abs(tn._box3(nb - y0)) > 0.04
    res["noise_before"] = round(_noise_sigma(y0), 5)
    res["moving_fraction"] = round(float(moving.mean()), 3)
    for motion, dn in outs.items():
        y1 = dn[..., :3] @ lw
        g1 = np.hypot(*np.gradient(y1)[::-1])
        key = "motion_on" if motion else "motion_off"
        res[key] = {
            "noise_after": round(_noise_sigma(y1), 5),
            "noise_reduction_pct": round(100 * (1 - _noise_sigma(y1) / max(1e-9, _noise_sigma(y0))), 1),
            "detail_kept_pct": round(100 * float(g1[textured].mean() / max(1e-9, grad[textured].mean())), 1),
            "max_change_in_moving_areas": round(float(np.percentile(np.abs(y1 - y0)[moving], 99.5)) if moving.any() else 0.0, 4),
            "mean_change_in_moving_areas": round(float(np.abs(y1 - y0)[moving].mean()) if moving.any() else 0.0, 5),
        }
        if add_noise > 0:   # the clean frame is known: how far is the result from it?
            yc = clean @ lw
            res[key]["error_vs_clean_before"] = round(float(np.sqrt(((y0 - yc) ** 2).mean())), 5)
            res[key]["error_vs_clean_after"] = round(float(np.sqrt(((y1 - yc) ** 2).mean())), 5)
            res[key]["error_vs_clean_after_moving"] = round(float(np.sqrt(((y1 - yc)[moving] ** 2).mean())), 5) if moving.any() else 0.0
    if Image is not None:
        # three crops: most textured, most moving, flattest; original / motion off / motion on, 2x zoom
        cs = 128
        def crop_at(mask):
            m = mask.astype(np.float32)
            k = cs
            nh, nw = h // k, w // k
            sc = m[:nh * k, :nw * k].reshape(nh, k, nw, k).mean(axis=(1, 3))
            iy, ix = np.unravel_index(int(np.argmax(sc)), sc.shape)
            return iy * k, ix * k
        rows = []
        for name, mask in (("textured", textured), ("moving", moving), ("flat", grad < np.percentile(grad, 30))):
            y_, x_ = crop_at(mask)
            imgs = [np.repeat(np.repeat(a[y_:y_ + cs, x_:x_ + cs, :3], 2, 0), 2, 1)
                    for a in (cur, outs[False], outs[True])]
            rows.append(("%s frame %d %s crop @%d,%d: original | TNR motion off | TNR motion on" % (tag, c, name, x_, y_),
                         imgs))
        res["picture"] = sheet(rows, os.path.join(out, "%s_tnr.png" % tag))
    return res


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cuts", action="store_true")
    ap.add_argument("--track", action="store_true")
    ap.add_argument("--tnr", action="store_true")
    ap.add_argument("--track-start", type=int, nargs="*", default=None,
                    help="start frames for tracking (default: 3 places spread over the clip)")
    ap.add_argument("--track-length", type=int, default=60)
    ap.add_argument("--tnr-frame", type=int, nargs="*", default=None)
    ap.add_argument("--tnr-noise", type=float, default=0.0,
                    help="add this much grain (0..1 sigma) to simulate a noisier camera")
    a = ap.parse_args()
    if not (a.cuts or a.track or a.tnr):
        a.cuts = a.track = a.tnr = True
    os.makedirs(a.out, exist_ok=True)
    report = {}
    for v in a.videos:
        tag = os.path.splitext(os.path.basename(v))[0][:24]
        info = ff.probe(v)
        n = info.frame_count or 0
        r = report[tag] = {"file": os.path.basename(v), "size": [info.width, info.height], "fps": info.fps,
                           "frames": n}
        if a.cuts:
            print("cuts", tag, flush=True)
            r["cuts"] = test_cuts(v, a.out, tag)
        if a.track:
            starts = a.track_start if a.track_start else [max(0, int(n * f)) for f in (0.05, 0.4, 0.75)]
            r["track"] = []
            for s in starts:
                if n and s + 10 > n:
                    continue
                for mode in ("SIMILARITY", "PERSPECTIVE"):
                    print("track", tag, s, mode, flush=True)
                    r["track"].append(test_track(v, a.out, "%s_%d" % (tag, s), s, a.track_length, mode))
        if a.tnr:
            frames = a.tnr_frame if a.tnr_frame else [n // 2]
            r["tnr"] = []
            for f in frames:
                print("tnr", tag, f, flush=True)
                r["tnr"].append(test_tnr(v, a.out, "%s_%d" % (tag, f), f, add_noise=a.tnr_noise))
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=lambda o: o if not isinstance(o, np.generic) else o.item())
    print(json.dumps(report, indent=1, default=lambda o: o.item() if isinstance(o, np.generic) else str(o)))


if __name__ == "__main__":
    main()
