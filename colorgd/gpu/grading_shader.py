"""GLSL sources of the ColorGD GPU engine.

Each function here is the twin of a numpy function in ``core/color_pipeline.py``
(same constants, same operation order).  ``tests/blender/run_gpu_tests.py``
renders both and compares them.
"""
from __future__ import annotations

from ..core import false_color as _fc
from ..core.param_layout import glsl_defines

COMMON = r"""
#define PI 3.14159265358979
#define TWO_PI 6.28318530717959
vec4 P(int i) { return texelFetch(params, ivec2(i, 0), 0); }
float luma(vec3 c) { return c.r * 0.2126 + c.g * 0.7152 + c.b * 0.0722; }
vec3 to_ycc(vec3 c) { float y = luma(c); return vec3(y, (c.b - y) / 1.8556, (c.r - y) / 1.5748); }
vec3 from_ycc(vec3 q) {
  float r = q.x + 1.5748 * q.z;
  float b = q.x + 1.8556 * q.y;
  float g = (q.x - 0.2126 * r - 0.0722 * b) / 0.7152;
  return vec3(r, g, b);
}
float hue_of(vec3 q, float ch) {
  float h = ch > 1e-8 ? atan(q.z, q.y) / TWO_PI : 0.0;
  return h - floor(h);
}
float sstep(float e0, float e1, float x) {
  float t = clamp((x - e0) / (e1 - e0), 0.0, 1.0);
  return t * t * (3.0 - 2.0 * t);
}
float exp10f(float x) { return exp2(x * 3.321928094887362); }
float log10f(float x) { return log2(x) * 0.3010299956639812; }

float dec1(float x, int tf) {
  if (tf == 0) return x;
  if (tf == 1 || tf == 2 || tf == 3) {
    float a = abs(x); float s = sign(x); float r;
    if (tf == 1) r = (a <= 0.04045) ? a / 12.92 : pow((a + 0.055) / 1.055, 2.4);
    else if (tf == 2) r = pow(a, 2.4);
    else r = pow(a, 2.2);
    return s * r;
  }
  if (tf == 4) return (x <= 0.155251141552511) ? (x - 0.0729055341958355) / 10.5402377416545 : exp2(x * 17.52 - 9.72);
  if (tf == 5) return (x >= 171.2102946929 / 1023.0) ? exp10f((x * 1023.0 - 420.0) / 261.5) * 0.19 - 0.01
                                                    : (x * 1023.0 - 95.0) * 0.01125 / (171.2102946929 - 95.0);
  if (tf == 6) {
    float r;
    if (x < 0.097465473) r = -(exp10f((0.12783901 - x) / 0.36726845) - 1.0) / 14.98325;
    else if (x <= 0.15277891) r = (x - 0.12512219) / 1.9754798;
    else r = (exp10f((x - 0.12240537) / 0.36726845) - 1.0) / 14.98325;
    return r * 0.9;
  }
  if (tf == 7) return (x < 0.181) ? (x - 0.125) / 5.6 : exp10f((x - 0.598206) / 0.241514) - 0.00873;
  if (tf == 8) return (x > 5.367655 * 0.010591 + 0.092809) ? (exp10f((x - 0.385537) / 0.247190) - 0.052272) / 5.555556
                                                          : (x - 0.092809) / 5.367655;
  if (tf == 9) {  // PQ (ST 2084), 1.0 = 203 cd/m2
    float e = pow(clamp(x, 0.0, 1.0), 1.0 / PQ_M2);
    return pow(max(e - PQ_C1, 0.0) / (PQ_C2 - PQ_C3 * e), 1.0 / PQ_M1) * (10000.0 / PQ_REF_NITS);
  }
  if (tf == 10) {  // HLG inverse OETF, 1.0 = 75 % signal
    float v = clamp(x, 0.0, 1.0);
    float r = (v <= 0.5) ? v * v / 3.0 : (exp((v - HLG_C) / HLG_A) + HLG_B) / 12.0;
    return r / HLG_REF;
  }
  return x;
}

float enc1(float x, int tf) {
  if (tf == 0) return x;
  if (tf == 1 || tf == 2 || tf == 3) {
    float a = abs(x); float s = sign(x); float r;
    if (tf == 1) r = (a <= 0.0031308) ? a * 12.92 : 1.055 * pow(a, 1.0 / 2.4) - 0.055;
    else if (tf == 2) r = pow(a, 1.0 / 2.4);
    else r = pow(a, 1.0 / 2.2);
    return s * r;
  }
  if (tf == 4) return (x <= 0.0078125) ? 10.5402377416545 * x + 0.0729055341958355 : (log2(max(x, 1e-10)) + 9.72) / 17.52;
  if (tf == 5) return (x >= 0.01125) ? (420.0 + log10f(max((x + 0.01) / 0.19, 1e-10)) * 261.5) / 1023.0
                                     : (x * (171.2102946929 - 95.0) / 0.01125 + 95.0) / 1023.0;
  if (tf == 6) {
    float v = x / 0.9;
    if (v < -0.014) return -0.36726845 * log10f(max(-v * 14.98325 + 1.0, 1e-10)) + 0.12783901;
    if (v <= 0.014) return 1.9754798 * v + 0.12512219;
    return 0.36726845 * log10f(max(v * 14.98325 + 1.0, 1e-10)) + 0.12240537;
  }
  if (tf == 7) return (x < 0.01) ? 5.6 * x + 0.125 : 0.241514 * log10f(max(x + 0.00873, 1e-10)) + 0.598206;
  if (tf == 8) return (x > 0.010591) ? 0.247190 * log10f(max(5.555556 * x + 0.052272, 1e-10)) + 0.385537
                                     : 5.367655 * x + 0.092809;
  if (tf == 9) {
    float p = pow(clamp(x * (PQ_REF_NITS / 10000.0), 0.0, 1.0), PQ_M1);
    return pow((PQ_C1 + PQ_C2 * p) / (1.0 + PQ_C3 * p), PQ_M2);
  }
  if (tf == 10) {
    float e = clamp(x * HLG_REF, 0.0, 1.0);
    return (e <= 1.0 / 12.0) ? sqrt(3.0 * e) : HLG_A * log(max(12.0 * e - HLG_B, 1e-10)) + HLG_C;
  }
  return x;
}
vec3 dec3(vec3 c, int tf) { return vec3(dec1(c.r, tf), dec1(c.g, tf), dec1(c.b, tf)); }
vec3 enc3(vec3 c, int tf) { return vec3(enc1(c.r, tf), enc1(c.g, tf), enc1(c.b, tf)); }
vec3 mat3x(int s, vec3 c) {
  vec3 r0 = P(s).xyz, r1 = P(s + 1).xyz, r2 = P(s + 2).xyz;
  return vec3(c.r * r0.x + c.g * r0.y + c.b * r0.z,
              c.r * r1.x + c.g * r1.y + c.b * r1.z,
              c.r * r2.x + c.g * r2.y + c.b * r2.z);
}
vec3 mixv(vec3 a, vec3 b, float t) { return a + (b - a) * t; }

vec4 upsample(sampler2D t, ivec2 p, vec4 b) {
  float f = b.x;
  int ws = int(b.y + 0.5), hs = int(b.z + 0.5);
  float x = (float(p.x) + 0.5) / f - 0.5;
  float y = (float(p.y) + 0.5) / f - 0.5;
  float x0f = floor(x), y0f = floor(y);
  float tx = x - x0f, ty = y - y0f;
  int x0 = clamp(int(x0f), 0, ws - 1), x1 = clamp(int(x0f) + 1, 0, ws - 1);
  int y0 = clamp(int(y0f), 0, hs - 1), y1 = clamp(int(y0f) + 1, 0, hs - 1);
  vec4 a0 = texelFetch(t, ivec2(x0, y0), 0), a1 = texelFetch(t, ivec2(x1, y0), 0);
  vec4 b0 = texelFetch(t, ivec2(x0, y1), 0), b1 = texelFetch(t, ivec2(x1, y1), 0);
  vec4 ra = a0 + (a1 - a0) * tx;
  vec4 rb = b0 + (b1 - b0) * tx;
  return ra + (rb - ra) * ty;
}
"""

PASS_A = r"""
float curve1(int row, int ch, float x) {
  const int N = 1024;
  if (x < 0.0) {
    float a = texelFetch(curves, ivec2(0, row), 0)[ch];
    float b = texelFetch(curves, ivec2(1, row), 0)[ch];
    return a + x * (b - a) * float(N - 1);
  }
  if (x > 1.0) {
    float a = texelFetch(curves, ivec2(N - 1, row), 0)[ch];
    float b = texelFetch(curves, ivec2(N - 2, row), 0)[ch];
    return a + (x - 1.0) * (a - b) * float(N - 1);
  }
  float pos = x * float(N - 1);
  int i0 = min(int(floor(pos)), N - 2);
  float f = pos - float(i0);
  float v0 = texelFetch(curves, ivec2(i0, row), 0)[ch];
  float v1 = texelFetch(curves, ivec2(i0 + 1, row), 0)[ch];
  return v0 + (v1 - v0) * f;
}
vec4 hue_lookup(int row, float h) {
  const int N = 360;
  float pos = h * float(N);
  float fl = floor(pos);
  int i0 = int(fl) % N;
  int i1 = (i0 + 1) % N;
  float f = pos - fl;
  vec4 a = texelFetch(hues, ivec2(i0, row), 0);
  vec4 b = texelFetch(hues, ivec2(i1, row), 0);
  return a + (b - a) * f;
}
vec3 hue_adjust(vec3 c, vec4 hv, float w, float extra) {
  vec3 q = to_ycc(c);
  float ang = hv.x * TWO_PI * w;
  float scale = (1.0 + (hv.y - 1.0) * w) * extra;
  float y = q.x * (1.0 + (hv.z - 1.0) * w);
  float cs = cos(ang), sn = sin(ang);
  return from_ycc(vec3(y, (q.y * cs - q.z * sn) * scale, (q.y * sn + q.z * cs) * scale));
}
vec3 op_hdr(vec3 c) {
  float y = max(luma(c), 1e-6);
  float ev = log2(y / 0.18);
  float fo = P(S_HDRP).x;
  vec3 st = vec3(0.0);
  float ws = 0.0;
  for (int i = 0; i < 6; i++) {
    vec4 z = P(S_HDR0 + i);
    float d = (ev - z.w) / fo;
    float w = exp(-0.5 * d * d);
    st += w * z.rgb;
    ws += w;
  }
  return c * exp2(st / max(ws, 1e-20));
}
vec3 op_cdl(vec3 c) {
  vec4 s = P(S_CDLS), o = P(S_CDLO), pw = P(S_CDLP);
  vec3 v = c * s.rgb + o.rgb;
  vec3 pv = pow(max(v, vec3(0.0)), pw.rgb);
  v = vec3(v.r >= 0.0 ? pv.r : v.r, v.g >= 0.0 ? pv.g : v.g, v.b >= 0.0 ? pv.b : v.b);
  float y = luma(v);
  return vec3(y) + s.w * (v - vec3(y));
}
vec3 op_primaries(vec3 c) {
  if (P(S_CDLO).w > 0.5) c = op_cdl(c);
  vec4 off = P(S_OFFSET), lift = P(S_LIFT), gam = P(S_GAMMA), gain = P(S_GAIN);
  vec3 v = c + off.rgb;
  vec3 lg = gain.rgb * (v + lift.rgb * (1.0 - v));
  vec3 full = sign(lg) * pow(abs(lg), gam.rgb);
  vec3 vm = c + off.w;
  vec3 lgm = gain.w * (vm + lift.w * (1.0 - vm));
  vec3 mast = sign(lgm) * pow(abs(lgm), vec3(gam.w));
  vec4 p1 = P(S_PRIM1), p2 = P(S_PRIM2), p3 = P(S_PRIM3);
  vec3 x = mixv(full - luma(full) + luma(mast), full, p2.w);
  x = (x - p1.y) * p1.x + p1.y;
  float y = luma(x);
  float ws = clamp(1.0 - y / 0.5, 0.0, 1.0); ws = ws * ws;
  float wh = clamp((y - 0.5) / 0.5, 0.0, 1.0); wh = wh * wh;
  x = x + vec3(p2.y * ws + p2.z * wh);
  vec3 q = to_ycc(x);
  float ch = sqrt(q.y * q.y + q.z * q.z);
  float boost = 1.0 + p2.x * (1.0 - sstep(0.0, 0.35, ch));
  float s = p1.z * boost;
  float cs = cos(p1.w), sn = sin(p1.w);
  x = from_ycc(vec3(q.x, (q.y * cs - q.z * sn) * s, (q.y * sn + q.z * cs) * s));
  return p3.x + x * (p3.y - p3.x);
}
vec3 op_log(vec3 c) {
  vec4 lr = P(S_LOGR);
  float y = clamp(luma(c), 0.0, 1.0);
  float ws = 1.0 - sstep(lr.x - 0.15, lr.x + 0.15, y);
  float wh = sstep(lr.y - 0.15, lr.y + 0.15, y);
  float wm = clamp(1.0 - ws - wh, 0.0, 1.0);
  return c + ws * P(S_LOGSH).rgb + wm * P(S_LOGMID).rgb + wh * P(S_LOGHI).rgb + P(S_LOGOFF).rgb;
}
vec3 op_curves(vec3 c) {
  vec4 cf = P(S_CURVEF);
  if (cf.x > 0.5) {
    c = vec3(curve1(0, 0, c.r), curve1(0, 0, c.g), curve1(0, 0, c.b));
    c = vec3(curve1(0, 1, c.r), curve1(0, 2, c.g), curve1(0, 3, c.b));
  }
  if (cf.y > 0.5 || cf.z > 0.5 || cf.w > 0.5) {
    vec3 q = to_ycc(c);
    float ch = sqrt(q.y * q.y + q.z * q.z);
    float h = hue_of(q, ch);
    float w = sstep(0.0, 0.05, ch);
    vec4 hv = hue_lookup(0, h);
    float extra = 1.0;
    if (cf.z > 0.5) extra = extra * curve1(1, 0, clamp(q.x, 0.0, 1.0));
    if (cf.w > 0.5) extra = extra * curve1(1, 1, clamp(ch * 2.0, 0.0, 1.0));
    c = hue_adjust(c, hv, w, extra);
  }
  return c;
}
vec3 op_mixer(vec3 c) {
  vec3 q = to_ycc(c);
  float ch = sqrt(q.y * q.y + q.z * q.z);
  float h = hue_of(q, ch);
  float w = sstep(0.0, 0.1, ch);
  return hue_adjust(c, hue_lookup(1, h), w, 1.0);
}
float qual_matte(vec3 c) {
  vec3 q = to_ycc(c);
  float ch = sqrt(q.y * q.y + q.z * q.z);
  float h = hue_of(q, ch);
  float s = clamp(ch * 2.0, 0.0, 1.0);
  float l = clamp(q.x, 0.0, 1.0);
  float m = 1.0;
  vec4 H = P(S_QH), S = P(S_QS), L = P(S_QL);
  if (H.w > 0.5) { float x = h - H.x + 0.5; float d = abs(x - floor(x) - 0.5); m = m * (1.0 - sstep(H.y, H.y + H.z + 1e-5, d)); }
  if (S.w > 0.5) m = m * (1.0 - sstep(S.y, S.y + S.z + 1e-5, abs(s - S.x)));
  if (L.w > 0.5) m = m * (1.0 - sstep(L.y, L.y + L.z + 1e-5, abs(l - L.x)));
  return m;
}
vec3 op_gamut(vec3 c) {
  vec4 g = P(S_GAMUT);
  float thr = g.y, pw = g.z;
  vec3 lim = vec3(1.147, 1.264, 1.312);
  float ach = max(c.r, max(c.g, c.b));
  float aa = abs(ach);
  vec3 d = aa > 0.0 ? (vec3(ach) - c) / max(aa, 1e-10) : vec3(0.0);
  vec3 scale = (lim - thr) / pow(pow((1.0 - thr) / (lim - thr), vec3(-pw)) - 1.0, vec3(1.0 / pw));
  vec3 x = max((d - thr) / scale, vec3(0.0));
  vec3 cmp = thr + scale * x / pow(1.0 + pow(x, vec3(pw)), vec3(1.0 / pw));
  vec3 dc = vec3(d.r < thr ? d.r : cmp.r, d.g < thr ? d.g : cmp.g, d.b < thr ? d.b : cmp.b);
  vec3 o = vec3(ach) - dc * aa;
  return mixv(c, o, g.w);
}
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  vec3 c = texelFetch(src, p, 0).rgb;
  vec4 io = P(S_IO), en0 = P(S_EN0);
  if (en0.x > 0.5) {
    c = dec3(c, int(io.x + 0.5));
    if (io.w < 0.5) c = mat3x(S_MIN0, c);
  }
  if (P(S_CAL0).w > 0.5) c = mat3x(S_CAL0, c);
  if (P(S_GAMUT).x > 0.5) c = op_gamut(c);
  if (en0.y > 0.5) { vec4 wb = P(S_WB); c = mixv(c, c * wb.rgb, wb.w); }
  if (en0.z > 0.5) c = mixv(c, op_hdr(c), P(S_HDRP).y);
  c = enc3(c, int(io.y + 0.5));
  vec4 ord = P(S_ORDA), ena = P(S_ENA), mixa = P(S_MIXA);
  for (int i = 0; i < 4; i++) {
    int op = int(ord[i] + 0.5);
    if (ena[op] > 0.5) {
      vec3 r;
      if (op == 0) r = op_primaries(c);
      else if (op == 1) r = op_log(c);
      else if (op == 2) r = op_curves(c);
      else r = op_mixer(c);
      c = mixv(c, r, mixa[op]);
    }
  }
  float matte = P(S_EN1).z > 0.5 ? qual_matte(c) : 0.0;
  FragColor = vec4(c, matte);
}
"""

PASS_B = r"""
vec3 L3(int r, int g, int b, int n) { return texelFetch(lut, ivec2(r + n * g, b), 0).rgb; }
vec3 op_lut(vec3 c) {
  vec4 L = P(S_LUT);
  if (L.w < 0.5) return c;
  vec3 dmin = P(S_LUTMIN).rgb, dmax = P(S_LUTMAX).rgb;
  vec3 x = clamp((c - dmin) / (dmax - dmin), 0.0, 1.0);
  int n = int(L.x + 0.5);
  vec3 r;
  if (L.w < 1.5) {
    for (int ch = 0; ch < 3; ch++) {
      float p = x[ch] * float(n - 1);
      int i0 = min(int(floor(p)), n - 2);
      float f = p - float(i0);
      float v0 = texelFetch(lut, ivec2(i0, 0), 0)[ch];
      float v1 = texelFetch(lut, ivec2(i0 + 1, 0), 0)[ch];
      r[ch] = v0 + (v1 - v0) * f;
    }
  } else {
    vec3 p = x * float(n - 1);
    int r0 = min(int(floor(p.x)), n - 2), g0 = min(int(floor(p.y)), n - 2), b0 = min(int(floor(p.z)), n - 2);
    int r1 = r0 + 1, g1 = g0 + 1, b1 = b0 + 1;
    float fr = p.x - float(r0), fg = p.y - float(g0), fb = p.z - float(b0);
    vec3 c000 = L3(r0, g0, b0, n), c111 = L3(r1, g1, b1, n);
    vec3 c100 = L3(r1, g0, b0, n), c010 = L3(r0, g1, b0, n), c001 = L3(r0, g0, b1, n);
    vec3 c110 = L3(r1, g1, b0, n), c101 = L3(r1, g0, b1, n), c011 = L3(r0, g1, b1, n);
    if (L.z < 0.5) {
      vec3 c00 = c000 + (c100 - c000) * fr;
      vec3 c10 = c010 + (c110 - c010) * fr;
      vec3 c01 = c001 + (c101 - c001) * fr;
      vec3 c11 = c011 + (c111 - c011) * fr;
      vec3 c0 = c00 + (c10 - c00) * fg;
      vec3 c1 = c01 + (c11 - c01) * fg;
      r = c0 + (c1 - c0) * fb;
    } else if (fr > fg) {
      if (fg > fb) r = (1.0 - fr) * c000 + (fr - fg) * c100 + (fg - fb) * c110 + fb * c111;
      else if (fr > fb) r = (1.0 - fr) * c000 + (fr - fb) * c100 + (fb - fg) * c101 + fg * c111;
      else r = (1.0 - fb) * c000 + (fb - fr) * c001 + (fr - fg) * c101 + fg * c111;
    } else {
      if (fb > fg) r = (1.0 - fb) * c000 + (fb - fg) * c001 + (fg - fr) * c011 + fr * c111;
      else if (fb > fr) r = (1.0 - fg) * c000 + (fg - fb) * c010 + (fb - fr) * c011 + fr * c111;
      else r = (1.0 - fg) * c000 + (fg - fr) * c010 + (fr - fb) * c110 + fb * c111;
    }
  }
  return mixv(c, r, L.y);
}
vec3 op_qualifier(vec3 c, float m) {
  vec4 q = P(S_QCORR);
  vec3 y = to_ycc(c);
  float cs = cos(q.x), sn = sin(q.x);
  vec3 corr = from_ycc(vec3(y.x * q.z, (y.y * cs - y.z * sn) * q.y, (y.y * sn + y.z * cs) * q.y));
  return c + (corr - c) * m;
}
vec3 op_look(vec3 c) {
  vec4 f = P(S_LOOKF);
  if (f.x > 0.5) {
    float y = clamp(luma(c), 0.0, 1.0);
    float t = clamp(y + P(S_SPLITB).x * 0.5, 0.0, 1.0);
    float ws = (1.0 - t) * (1.0 - t);
    float wh = t * t;
    vec4 sh = P(S_SPLITSH), hi = P(S_SPLITHI);
    c = c + sh.rgb * sh.w * ws + hi.rgb * hi.w * wh;
  }
  if (f.y > 0.5) { vec4 t = P(S_TINT); c = mixv(c, c * t.rgb, t.w); }
  if (f.z > 0.5) {
    float a = P(S_FILM).x;
    float yc = clamp(luma(c), 0.0, 1.0);
    float curve = yc + a * 0.8 * (yc * yc * (3.0 - 2.0 * yc) - yc);
    c = c + vec3(curve - yc);
    vec3 q = to_ycc(c);
    float y2 = clamp(q.x, 0.0, 1.0);
    float k = 1.0 - a * 0.35 * sstep(0.6, 1.0, y2);
    c = from_ycc(vec3(q.x, q.y * k, q.z * k));
    c = c + a * (0.03 * vec3(-1.0, 0.2, 1.0) * ((1.0 - y2) * (1.0 - y2)) + 0.025 * vec3(1.0, 0.3, -1.0) * (y2 * y2));
  }
  return c;
}
float win_mask(int b, vec2 uv, float asp) {
  vec4 A = P(b), B = P(b + 1), D = P(b + 3);
  int shape = int(A.x + 0.5);
  if (shape == 4) {
    int n = int(D.z + 0.5);
    float px = uv.x * asp, py = uv.y;
    float dist = 1e9;
    bool inside = false;
    for (int k = 0; k < 12; k++) {
      if (k >= n) break;
      int k2 = (k + 1 < n) ? k + 1 : 0;
      vec4 s1 = P(b + 4 + k / 2), s2 = P(b + 4 + k2 / 2);
      vec2 a = (k % 2 == 0) ? s1.xy : s1.zw;
      vec2 e2 = (k2 % 2 == 0) ? s2.xy : s2.zw;
      float ax = a.x * asp, ay = a.y, bx = e2.x * asp, by = e2.y;
      float ex = bx - ax, ey = by - ay;
      float wx = px - ax, wy = py - ay;
      float t = clamp((wx * ex + wy * ey) / max(ex * ex + ey * ey, 1e-12), 0.0, 1.0);
      float qx = wx - ex * t, qy = wy - ey * t;
      dist = min(dist, sqrt(qx * qx + qy * qy));
      bool cond = (ay > py) != (by > py);
      float xint = (bx - ax) * (py - ay) / ((by - ay) == 0.0 ? 1e-12 : (by - ay)) + ax;
      if (cond && px < xint) inside = !inside;
    }
    float sd = inside ? -dist : dist;
    float sft = B.w * 0.1 + 1e-4;
    return 1.0 - sstep(-sft, sft, sd);
  }
  float dx = (uv.x - A.y) * asp, dy = uv.y - A.z;
  float cr = cos(B.z), sr = sin(B.z);
  float qx = dx * cr + dy * sr;
  float qy = -dx * sr + dy * cr;
  if (shape == 3) { float sft = B.w * 0.5 + 1e-4; return sstep(-sft, sft, qy); }
  float hw = max(B.x * 0.5 * asp, 1e-5), hh = max(B.y * 0.5, 1e-5);
  float r = (shape == 1) ? sqrt((qx / hw) * (qx / hw) + (qy / hh) * (qy / hh)) : max(abs(qx) / hw, abs(qy) / hh);
  return 1.0 - sstep(1.0 - B.w, 1.0 + B.w + 1e-4, r);
}
vec3 win_correct(int b, vec3 c) {
  vec4 C = P(b + 2), D = P(b + 3);
  int tf = int(P(S_IO).y + 0.5);
  vec3 x = enc3(dec3(c, tf) * C.rgb, tf);
  x = (x - 0.435) * D.x + 0.435;
  vec3 q = to_ycc(x);
  return from_ycc(vec3(q.x, q.y * D.y, q.z * D.y));
}
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  vec4 a = texelFetch(atex, p, 0);
  vec3 c = a.rgb;
  if (P(S_WINF).x > 0.5) {
    vec4 dims = P(S_DIMS);
    vec2 uv = vec2((float(p.x) + 0.5) / dims.x, (float(p.y) + 0.5) / dims.y);
    for (int i = 0; i < N_WINDOWS; i++) {
      int b = S_W0A + i * WIN_STRIDE;
      if (P(b).w < 0.5) continue;
      float m = win_mask(b, uv, dims.x / dims.y);
      if (P(b + 2).w > 0.5) m = 1.0 - m;
      c = c + (win_correct(b, c) - c) * m;
    }
  }
  float m = a.a;
  vec4 bq = P(S_BLUR0 + BLUR_QUAL);
  if (bq.w > 0.5) m = upsample(mtex, p, bq).a;
  vec4 en1 = P(S_EN1);
  if (en1.z > 0.5) {
    vec4 cl = P(S_QCLEAN);
    m = clamp((m - cl.x) / max(1.0 - cl.x - cl.y, 1e-4), 0.0, 1.0);
    if (cl.z > 0.5) m = 1.0 - m;
  }
  vec4 ord = P(S_ORDB), enb = P(S_ENB), mixb = P(S_MIXB);
  for (int i = 0; i < 3; i++) {
    int op = int(ord[i] + 0.5);
    if (enb[op] > 0.5) {
      vec3 r;
      if (op == 0) r = op_qualifier(c, m);
      else if (op == 1) r = op_lut(c);
      else r = op_look(c);
      c = mixv(c, r, mixb[op]);
    }
  }
  if (en1.y > 0.5) c = vec3(m);
  FragColor = vec4(c, 1.0);
}
"""

PASS_C = r"""
uint hsh(uint x) { x ^= x >> 16u; x *= 0x7feb352du; x ^= x >> 15u; x *= 0x846ca68bu; x ^= x >> 16u; return x; }
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  vec3 base = texelFetch(btex, p, 0).rgb;
  vec3 c = base;
  vec4 en0 = P(S_EN0), en1 = P(S_EN1);
  float W = info.x, H = info.y;
  if (en1.y < 0.5 && en0.w > 0.5) {
    vec4 fx = P(S_FXF);
    vec4 b = P(S_BLUR0 + BLUR_NR);
    if (b.w > 0.5) {
      vec3 d = c - upsample(bl_nr, p, b).rgb;
      float t = P(S_NR).y;
      float wg = exp(-dot(d, d) / (2.0 * t * t));
      c = c - P(S_NR).x * wg * d;
    }
    b = P(S_BLUR0 + BLUR_BEAUTY);
    if (b.w > 0.5) {
      vec4 bt = P(S_BEAUTY);
      vec3 q = to_ycc(base);
      float ch = sqrt(q.y * q.y + q.z * q.z);
      float hh = hue_of(q, ch);
      float sat = clamp(ch * 2.0, 0.0, 1.0);
      float yl = clamp(q.x, 0.0, 1.0);
      float x = hh - bt.z + 0.5;
      float dist = abs(x - floor(x) - 0.5);
      float m = 1.0 - sstep(bt.w, bt.w + 0.04, dist);
      m = m * sstep(0.02, 0.08, sat) * (1.0 - sstep(0.6, 0.85, sat));
      m = m * sstep(0.05, 0.15, yl) * (1.0 - sstep(0.92, 1.0, yl));
      vec3 d = c - upsample(bl_beauty, p, b).rgb;
      float wg = exp(-dot(d, d) / (2.0 * bt.y * bt.y));
      c = c - bt.x * m * wg * d;
    }
    b = P(S_BLUR0 + BLUR_DETAIL);
    if (b.w > 0.5) {
      vec3 bl = upsample(bl_detail, p, b).rgb;
      float d = luma(base) - luma(bl);
      float y = clamp(luma(base), 0.0, 1.0);
      float mm = 1.0 - abs(2.0 * y - 1.0);
      c = c + vec3(fx.x * d * mm);
    }
    b = P(S_BLUR0 + BLUR_SHARP);
    if (b.w > 0.5) c = c + fx.y * (base - upsample(bl_sharp, p, b).rgb);
    b = P(S_BLUR0 + BLUR_SOFT);
    if (b.w > 0.5) c = mixv(c, upsample(bl_soft, p, b).rgb, fx.z);
    b = P(S_BLUR0 + BLUR_GLOW);
    if (b.w > 0.5 && P(S_GLOW).w > 0.5) c = c + upsample(bl_glow, p, b).rgb * P(S_GLOW).rgb;
    b = P(S_BLUR0 + BLUR_HAL);
    if (b.w > 0.5 && P(S_HAL).y > 0.5) c = c + upsample(bl_hal, p, b).rgb * P(S_HAL).x * vec3(1.0, 0.35, 0.12);
    b = P(S_BLUR0 + BLUR_BLOOM);
    if (b.w > 0.5 && P(S_BLOOM).y > 0.5) { vec3 bb = upsample(bl_bloom, p, b).rgb * P(S_BLOOM).x; c = c + bb - c * bb; }
    vec4 vf = P(S_VIGF);
    if (vf.x > 0.5) {
      vec4 v = P(S_VIG);
      float k = 1.0 + (vf.y - 1.0) * v.z;
      float ux = ((float(p.x) + 0.5) / W - 0.5) * 2.0 * k;
      float uy = ((float(p.y) + 0.5) / H - 0.5) * 2.0;
      float r = sqrt(ux * ux + uy * uy) / sqrt(k * k + 1.0);
      float vv = sstep(v.y, v.y + v.w, r);
      c = c * (1.0 - v.x * vv);
    }
    vec4 g = P(S_GRAIN);
    if (g.w > 0.5) {
      uint den = uint(2.0 * H + 0.5) * uint(g.y + 0.5);
      uint gx = (uint(2 * p.x + 1) * 108000u) / den;
      uint gy = (uint(2 * p.y + 1) * 108000u) / den;
      uint seed = uint(info.z + 0.5);
      uint ha = hsh(gx ^ hsh(gy ^ hsh(seed)));
      uint hb = hsh(gx ^ hsh(gy ^ hsh(seed + 1u)));
      float n = float(ha >> 8u) / 16777216.0 + float(hb >> 8u) / 16777216.0 - 1.0;
      float y = clamp(luma(c), 0.0, 1.0);
      float t = 2.0 * y - 1.0;
      float resp = 1.0 - g.z * t * t;
      c = c + vec3(g.x * 0.1 * n * resp);
    }
    c = mixv(base, c, fx.w);
  }
  if (en1.y < 0.5 && en1.x > 0.5) {
    vec4 io = P(S_IO);
    c = dec3(c, int(io.y + 0.5));
    if (en1.w < 0.5) c = mat3x(S_MOUT0, c);
    vec4 tone = P(S_TONE);
    if (tone.x > 0.5) {
      float k = tone.y, d = 1.0 - tone.y;
      float m = max(c.r, max(c.g, c.b));
      if (m > k) {
        float e = m - k;
        c *= (k + d * e / (e + d)) / max(m, 1e-6);
      }
    }
    c = enc3(c, int(io.z + 0.5));
  }
  FragColor = vec4(c, 1.0);
}
"""

DOWNSAMPLE = r"""
float luma(vec3 c) { return c.r * 0.2126 + c.g * 0.7152 + c.b * 0.0722; }
float sstep(float e0, float e1, float x) { float t = clamp((x - e0) / (e1 - e0), 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  int f = int(dp.x + 0.5);
  ivec2 sz = textureSize(src, 0);
  vec4 acc = vec4(0.0);
  for (int dy = 0; dy < f; dy++) {
    for (int dx = 0; dx < f; dx++) {
      ivec2 q = min(p * f + ivec2(dx, dy), sz - 1);
      vec4 c = texelFetch(src, q, 0);
      if (dp.z > 0.5) c = c * sstep(dp.y, dp.y + 0.15, luma(c.rgb));
      acc += c;
    }
  }
  FragColor = acc / float(f * f);
}
"""

GAUSS = r"""
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  ivec2 sz = textureSize(src, 0);
  int r = int(gp.z + 0.5);
  ivec2 d = ivec2(int(gp.x + 0.5), int(gp.y + 0.5));
  vec4 acc = vec4(0.0);
  for (int k = -r; k <= r; k++) {
    ivec2 q = clamp(p + d * k, ivec2(0), sz - 1);
    acc += texelFetch(kern, ivec2(k + r, 0), 0).r * texelFetch(src, q, 0);
  }
  FragColor = acc;
}
"""

DISPLAY = r"""
// Blender's UI framebuffer is sRGB-encoding: like Blender's built-in UI shaders we
// hand it linear values, so the screen shows exactly the display-encoded value.
vec3 to_framebuffer(vec3 c) {
  c = clamp(c, 0.0, 1.0);
  return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}
vec3 bilinear(sampler2D t, vec2 uv) {
  vec2 sz = vec2(textureSize(t, 0));
  vec2 x = uv * sz - 0.5;
  vec2 x0 = floor(x);
  vec2 f = x - x0;
  ivec2 hi = ivec2(sz) - 1;
  ivec2 a = clamp(ivec2(x0), ivec2(0), hi);
  ivec2 b = clamp(ivec2(x0) + 1, ivec2(0), hi);
  vec3 c00 = texelFetch(t, ivec2(a.x, a.y), 0).rgb, c10 = texelFetch(t, ivec2(b.x, a.y), 0).rgb;
  vec3 c01 = texelFetch(t, ivec2(a.x, b.y), 0).rgb, c11 = texelFetch(t, ivec2(b.x, b.y), 0).rgb;
  return mix(mix(c00, c10, f.x), mix(c01, c11, f.x), f.y);
}
void main() {
  int m = int(mode.x + 0.5);
  vec3 c;
  if (m == 1) c = bilinear(before, uv);
  else if (m == 2) c = (uv.x < mode.y) ? bilinear(before, uv) : bilinear(after, uv);
  else if (m == 3) c = (uv.y > mode.y) ? bilinear(before, uv) : bilinear(after, uv);
  else c = bilinear(after, uv);
  vec3 o = (mode.w > 0.5) ? false_color(c) : c;
  if (mode.z > 0.5) {
    if (c.r > 1.0 || c.g > 1.0 || c.b > 1.0) o = vec3(1.0, 0.0, 1.0);
    else if (c.r < 0.0 || c.g < 0.0 || c.b < 0.0) o = vec3(0.0, 0.4, 1.0);
  }
  FragColor = vec4(to_framebuffer(o), 1.0);
}
"""
DISPLAY = DISPLAY.replace("void main() {", _fc.glsl() + "void main() {", 1)

WHEEL = r"""
// Blender's UI framebuffer is sRGB-encoding: like Blender's built-in UI shaders we
// hand it linear values, so the screen shows exactly the display-encoded value.
vec3 to_framebuffer(vec3 c) {
  c = clamp(c, 0.0, 1.0);
  return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}
float luma(vec3 c) { return c.r * 0.2126 + c.g * 0.7152 + c.b * 0.0722; }
void main() {
  vec2 d = uv * 2.0 - 1.0;
  float r = length(d);
  float px = 2.0 / wp.x;
  float ang = atan(d.y, d.x);
  float cb = cos(ang), cr = sin(ang);
  float rr = 1.5748 * cr, bb = 1.8556 * cb;
  float gg = (-0.2126 * rr - 0.0722 * bb) / 0.7152;
  vec3 hue = vec3(rr, gg, bb);
  hue = hue / max(max(abs(hue.r), abs(hue.g)), abs(hue.b));
  hue = clamp(0.5 + hue * 0.5, 0.0, 1.0);
  float ring_in = wp.y, ring_out = 1.0 - px;
  float a_ring = smoothstep(ring_in - px, ring_in, r) * (1.0 - smoothstep(ring_out - px, ring_out, r));
  float a_disc = 1.0 - smoothstep(ring_in - 2.0 * px, ring_in - px, r);
  vec3 disc = mix(wc.rgb, hue * 0.30 + wc.rgb * 0.70, clamp(r / ring_in, 0.0, 1.0) * 0.35);
  // composite ring over disc with premultiplied colours, output straight alpha
  float a = a_ring + a_disc * (1.0 - a_ring);
  vec3 pm = hue * wp.z * a_ring + disc * a_disc * (1.0 - a_ring);
  vec3 straight = a > 1e-4 ? pm / a : vec3(0.0);
  FragColor = vec4(to_framebuffer(straight), a);
}
"""


# Raw 8-bit video frames are uploaded as an R32F texture whose texels carry the
# four RGBA bytes of a pixel (no CPU conversion, 4x less upload); this pass turns
# them back into RGBA32F. Bit-exactness is checked once at start-up
# (GPUGradingEngine.packed_ok) - if it fails the float upload path is used.
UNPACK8 = """
void main() {
  uint u = floatBitsToUint(texelFetch(packtex, ivec2(gl_FragCoord.xy), 0).r);
  FragColor = vec4(unpackUnorm4x8(u).rgb, 1.0);
}
"""


def build_unpack_shader():
    import gpu
    info = _info("unpack8", ["packtex"], [], UNPACK8)
    info.vertex_source("void main() { uv = pos; gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0); }")
    info.fragment_source(UNPACK8)
    return gpu.shader.create_from_info(info)


def _info(name, samplers, push, frag_body, out_name="FragColor"):
    import gpu
    info = gpu.types.GPUShaderCreateInfo()
    iface = gpu.types.GPUStageInterfaceInfo("cgd_%s_iface" % name)
    iface.smooth("VEC2", "uv")
    info.vertex_in(0, "VEC2", "pos")
    info.vertex_out(iface)
    for i, s in enumerate(samplers):
        info.sampler(i, "FLOAT_2D", s)
    for typ, pname in push:
        info.push_constant(typ, pname)
    info.fragment_out(0, "VEC4", out_name)
    return info


def build_shaders() -> dict:
    """Compile all grading shaders. Raises on failure (caller falls back to CPU)."""
    import gpu
    defines = glsl_defines()
    vs_full = "void main() { uv = pos; gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0); }"
    vs_rect = "void main() { uv = mix(uvr.xy, uvr.zw, pos); gl_Position = vec4(mix(rect.xy, rect.zw, pos), 0.0, 1.0); }"
    specs = {
        "pass_a": (["src", "params", "curves", "hues"], [("VEC4", "info")], defines + COMMON + PASS_A, vs_full),
        "pass_b": (["atex", "mtex", "params", "lut"], [("VEC4", "info")], defines + COMMON + PASS_B, vs_full),
        "pass_c": (["btex", "params", "bl_sharp", "bl_soft", "bl_detail", "bl_glow", "bl_hal", "bl_bloom",
                    "bl_nr", "bl_beauty"],
                   [("VEC4", "info")], defines + COMMON + PASS_C, vs_full),
        "down": (["src"], [("VEC4", "dp")], DOWNSAMPLE, vs_full),
        "gauss": (["src", "kern"], [("VEC4", "gp")], GAUSS, vs_full),
        "display": (["after", "before"], [("VEC4", "rect"), ("VEC4", "uvr"), ("VEC4", "mode")], DISPLAY, vs_rect),
        "wheel": ([], [("VEC4", "rect"), ("VEC4", "uvr"), ("VEC4", "wp"), ("VEC4", "wc")], WHEEL, vs_rect),
    }
    out = {}
    for name, (samplers, push, fs, vs) in specs.items():
        info = _info(name, samplers, push, fs)
        info.vertex_source(vs)
        info.fragment_source(fs)
        out[name] = gpu.shader.create_from_info(info)
    return out
