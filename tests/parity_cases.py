"""Grading configurations used by the GPU/CPU parity tests (and the CPU regression tests)."""
from __future__ import annotations

import os
import tempfile

import numpy as np


def test_image(w: int = 480, h: int = 270, hdr: bool = False, seed: int = 7) -> np.ndarray:
    """Synthetic reference image: ramps, colour patches, skin tones and noise (bottom-up)."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = (x + 0.5) / w, (y + 0.5) / h
    img = np.zeros((h, w, 3), np.float32)
    img[..., 0] = u
    img[..., 1] = v
    img[..., 2] = 0.5 * (1 - u) + 0.3 * v
    patches = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (0, 1, 1), (1, 0, 1), (0.9, 0.62, 0.5), (0.5, 0.5, 0.5),
               (0.05, 0.05, 0.05), (0.95, 0.95, 0.95), (0.2, 0.4, 0.8), (0.8, 0.3, 0.1)]
    pw = w // len(patches)
    for i, c in enumerate(patches):
        img[: h // 4, i * pw:(i + 1) * pw] = c
    img[h // 2: h // 2 + h // 8] = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
    img += rng.normal(0, 0.01, img.shape).astype(np.float32)
    if hdr:
        img = img * np.float32(4.0) * (u[..., None] ** 2) + img * 0.2
    return np.clip(img, -0.02, 8.0 if hdr else 1.02).astype(np.float32)


def write_test_luts(folder: str):
    os.makedirs(folder, exist_ok=True)
    n = 17
    v = np.linspace(0, 1, n)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")
    rr = np.clip(r ** 0.8 * 0.95 + 0.03 * g, 0, 1)
    gg = np.clip(g * 0.9 + 0.05 * b + 0.04, 0, 1)
    bb = np.clip(b ** 1.2 * 0.85 + 0.1 * r, 0, 1)
    p3 = os.path.join(folder, "test_3d.cube")
    with open(p3, "w") as fh:
        fh.write('TITLE "test"\nLUT_3D_SIZE %d\n' % n)
        for line in np.stack([rr, gg, bb], -1).reshape(-1, 3):
            fh.write("%.6f %.6f %.6f\n" % tuple(line))
    p1 = os.path.join(folder, "test_1d.cube")
    m = 64
    t = np.linspace(0, 1, m)
    with open(p1, "w") as fh:
        fh.write("LUT_1D_SIZE %d\n" % m)
        for a in t:
            fh.write("%.6f %.6f %.6f\n" % (a ** 0.9, a ** 1.1, np.sqrt(a)))
    return p3, p1


def cases(lut_dir: str = ""):
    """List of (name, params, curves, ctx_overrides, tolerance_kind)."""
    lut_dir = lut_dir or os.path.join(tempfile.gettempdir(), "colorgd_test_luts")
    p3, p1 = write_test_luts(lut_dir)
    out = []

    def add(name, params=None, curves=None, ctx=None, tol="exact"):
        out.append((name, params or {}, curves or {}, ctx or {}, tol))

    add("neutral")
    add("lift_gamma_gain_offset", dict(lift_r=0.05, lift_g=-0.02, lift_b=0.08, lift_m=0.03, gamma_r=0.1, gamma_g=-0.05,
                                       gamma_m=0.08, gain_r=1.1, gain_b=0.9, gain_m=1.05, offset_r=27, offset_b=23, offset_m=26))
    add("temp_tint_exposure", dict(temperature=35, tint=-20, exposure=0.6))
    add("contrast_sat_hue", dict(contrast=1.3, pivot=0.4, saturation=70, hue=58, color_boost=40, shadows=30,
                                 highlights=-25, lum_mix=40, black_level=0.02, white_level=0.97))
    add("rgb_curves", curves={"master": [[0, 0.03], [0.25, 0.2], [0.75, 0.82], [1, 0.97]],
                              "red": [[0, 0], [0.5, 0.56], [1, 1]], "blue": [[0, 0.05], [1, 0.9]]})
    add("hue_curves", curves={"hue_hue": [[0.0, 0.5], [0.1, 0.62], [0.3, 0.5]], "hue_sat": [[0.5, 0.5], [0.6, 0.9], [0.75, 0.5]],
                              "hue_lum": [[0.2, 0.5], [0.35, 0.3], [0.5, 0.5]], "lum_sat": [[0, 0.3], [0.5, 0.5], [1, 0.7]],
                              "sat_sat": [[0, 0.5], [1, 0.8]]})
    add("color_mixer", dict(mix_red_hue=40, mix_red_sat=-30, mix_orange_lum=25, mix_blue_sat=60, mix_green_hue=-50,
                            mix_aqua_lum=-40, mix_magenta_sat=80, mix_yellow_hue=20))
    add("printer_lights", dict(print_r=5, print_g=-3, print_b=8, print_m=-2))
    add("asc_cdl", dict(cdl_slope_r=1.15, cdl_slope_b=0.9, cdl_offset_r=-0.02, cdl_offset_g=0.01, cdl_power_g=1.1,
                        cdl_power_b=0.85, cdl_sat=1.25))
    add("asc_cdl_with_primaries", dict(cdl_offset_b=-0.05, cdl_power_r=1.4, cdl_sat=0.7, gain_m=1.1,
                                       lift_r=0.03, contrast=1.2))
    add("gamut_compression", dict(gamut_enabled=True, gamut_threshold=0.7, gamut_power=1.4, saturation=80))
    add("chart_calibration", dict(calib_enabled=True, calib_amount=0.8, calib_m0=1.1, calib_m1=-0.08, calib_m2=0.02,
                                  calib_m3=0.05, calib_m4=0.95, calib_m5=0.03, calib_m6=-0.02, calib_m7=0.1, calib_m8=0.9))
    win = dict(win1_enabled=True, win1_shape="ELLIPSE", win1_x=0.4, win1_y=0.55, win1_w=0.35, win1_h=0.5, win1_rot=20,
               win1_soft=0.4, win1_exposure=0.7, win1_saturation=1.3, win1_color_x=0.2,
               win2_enabled=True, win2_shape="RECT", win2_x=0.7, win2_y=0.3, win2_w=0.3, win2_h=0.2, win2_rot=-10,
               win2_soft=0.2, win2_exposure=-0.5, win2_contrast=1.3, win2_outside=True,
               win3_enabled=True, win3_shape="GRADIENT", win3_y=0.7, win3_rot=8, win3_soft=0.3, win3_exposure=-0.8,
               win3_color_y=-0.3,
               win4_enabled=True, win4_shape="POLYGON", win4_soft=0.3, win4_saturation=0.2, win4_contrast=0.8,
               win4_points="[[0.1,0.1],[0.45,0.15],[0.5,0.45],[0.3,0.6],[0.12,0.4]]")
    add("power_windows", win)
    add("power_windows_log", dict(win, lift_m=0.02), ctx={"working": "LOG", "input_space": "LINEAR"})
    add("noise_reduction", dict(nr_enabled=True, nr_amount=0.8, nr_radius=2.0, nr_threshold=0.06), tol="blur")
    add("skin_beautify", dict(beauty_enabled=True, beauty_amount=0.8, beauty_radius=5.0, beauty_hue_width=40), tol="blur")
    add("log_wheels", dict(log_sh_r=0.03, log_sh_m=-0.02, log_mid_b=0.04, log_hi_g=-0.03, log_off_m=0.01, log_low_range=0.3))
    add("hdr_zones", dict(hdr_shadow_exp=0.7, hdr_highlight_exp=-0.5, hdr_light_x=0.2, hdr_dark_y=-0.3, hdr_specular_exp=-1.0))
    qual = dict(stack_qualifier_enabled=True, qual_hue_center=20, qual_hue_width=60, qual_hue_soft=20, qual_sat_center=0.5,
                qual_sat_width=1.2, qual_lum_center=0.5, qual_lum_width=1.2, qual_hue_shift=40, qual_saturation=1.6, qual_lum_gain=1.1)
    add("qualifier", qual)
    add("qualifier_blur_clean_invert", dict(qual, qual_blur=12, qual_denoise=30, qual_clean_black=20, qual_clean_white=10, qual_invert=True))
    add("qualifier_highlight", dict(qual, qual_blur=5), ctx={"highlight": True})
    add("lut3d_tetra", dict(lut_path=p3, lut_strength=0.8, lut_interp="TETRA"))
    add("lut3d_trilinear", dict(lut_path=p3, lut_interp="TRILINEAR"))
    add("lut1d", dict(lut_path=p1))
    add("look_effects", dict(split_enabled=True, split_balance=0.2, tint_enabled=True, filmlook_enabled=True, filmlook_amount=0.7))
    add("optics", dict(midtone_detail=40, sharpen_enabled=True, sharpen_amount=0.8, softness_enabled=True, glow_enabled=True,
                       glow_threshold=0.6, halation_enabled=True, bloom_enabled=True), tol="blur")
    add("vignette", dict(vignette_enabled=True, vignette_amount=0.5, vignette_roundness=0.3))
    add("grain", dict(grain_enabled=True, grain_amount=0.6, grain_size=1.2), tol="grain")
    add("stack_reorder_mix", dict(stack_order_a="CURVES,MIXER,LOG,PRIMARIES", stack_order_b="LOOK,LUT,QUALIFIER",
                                  stack_primaries_mix=0.6, stack_curves_mix=0.5, lift_m=0.05, saturation=65, mix_red_sat=50,
                                  log_sh_b=0.05, lut_path=p3, tint_enabled=True, stack_lut_mix=0.7),
        curves={"master": [[0, 0], [0.5, 0.6], [1, 1]]})
    for space in ("SLOG3", "CLOG3", "VLOG", "LOGC3", "ACESCCT", "ACESCG", "LINEAR", "REC709", "DISPLAY_P3"):
        add("input_" + space.lower(), dict(gain_m=1.1, saturation=55), ctx={"input_space": space})
    add("working_log", dict(lift_m=0.03, gain_m=1.1, contrast=1.2), ctx={"working": "LOG", "input_space": "LINEAR"})
    # HDR: PQ / HLG decode with the default HDR -> SDR shoulder, a custom shoulder, no shoulder, HDR outputs
    for space in ("REC2100_PQ", "REC2100_HLG"):
        add("hdr_in_" + space.lower(), dict(gain_m=1.1, saturation=55), ctx={"input_space": space})
    add("hdr_shoulder_custom", dict(hdr_tonemap_knee=0.5, exposure=1.0), ctx={"input_space": "REC2100_PQ"})
    add("hdr_shoulder_off", dict(hdr_tonemap=False), ctx={"input_space": "REC2100_HLG"})
    add("hdr_pq_to_pq", dict(contrast=1.1), ctx={"input_space": "REC2100_PQ", "output_space": "REC2100_PQ"}, tol="pq")
    add("sdr_to_hlg", dict(saturation=60), ctx={"output_space": "REC2100_HLG"})
    for space in ("REC709", "LINEAR", "DISPLAY_P3", "REC2020", "GAMMA22"):
        add("output_" + space.lower(), dict(saturation=60), ctx={"output_space": space})
    return out


def build_grade(params, curves):
    from colorgd.core import grade_schema as gs
    g = gs.default_grade()
    g["params"].update(params)
    for k, pts in curves.items():
        g["curves"][k] = {"points": pts, "smooth": True}
    return g
