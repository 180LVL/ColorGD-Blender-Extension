"""Inspector: native panels in the viewer's sidebar (N panel), one tab per category."""
from __future__ import annotations

import json
import os

import bpy
from bpy.types import Panel

from .. import runtime
from ..core import adjustment_stack as stk
from ..core import grade_schema as gs
from ..core.color_management import INPUT_SPACES, ocio_available
from ..media import video_io as ff
from ..utils.file_utils import human_size


class _Base:
    bl_space_type = "IMAGE_EDITOR"
    bl_region_type = "UI"

    @classmethod
    def poll(cls, context):
        return runtime.area_role(context.area) == "VIEWER" and context.scene is not None

    @staticmethod
    def item(context):
        return runtime.active_item(context)


def _no_item(lay):
    lay.label(text="No media loaded", icon="INFO")
    lay.operator("colorgd.media_open", icon="FILE_NEW")


def _props(lay, g, keys, slider=False):
    col = lay.column(align=True)
    for k in keys:
        col.prop(g, k, slider=slider)
    return col


def _reset(lay, group="", prefix=""):
    op = lay.operator("colorgd.reset_group", text="", icon="LOOP_BACK", emboss=False)
    op.group, op.prefix = group, prefix


# ---------------------------------------------------------------------------
# Grade tab
# ---------------------------------------------------------------------------
class COLORGD_PT_clip(_Base, Panel):
    bl_category = "Grade"
    bl_label = "Clip & Color Management"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        col = lay.column(align=True)
        col.label(text=(item.shot_name if (item.is_shot and item.shot_name) else os.path.basename(item.filepath)), icon={"VIDEO": "FILE_MOVIE", "RENDER": "RENDER_RESULT"}.get(item.kind, "FILE_IMAGE"))
        info = "%d × %d" % (item.width, item.height)
        if item.kind == "VIDEO":
            info += "  •  %s fps  •  %d frames  •  %s" % (item.fps_text or "%.3f" % item.fps, item.frame_count, item.codec)
        else:
            info += "  •  %s  •  %s" % (item.codec or "?", "float" if item.is_float else "%d-bit" % item.bit_depth)
        col.label(text=info)
        if item.kind == "VIDEO":
            col.label(text="Audio: %s" % (item.audio_codec if item.has_audio else "none"))
        col.label(text="Size: %s" % human_size(int(item.file_size)))
        lay.separator()
        lay.prop(item, "input_space")
        if item.input_assumed:
            box = lay.box()
            box.label(text="Input colour space was assumed.", icon="ERROR")
            box.label(text="Check it - the file does not say.")
        cs = INPUT_SPACES.get(item.input_space)
        if cs is not None:
            lay.label(text=cs.description, icon="INFO")
        if item.input_space in ("REC2100_PQ", "REC2100_HLG"):
            box = lay.box()
            box.label(text="HDR source", icon="LIGHT_SUN")
            row = box.row(align=True)
            row.prop(item.grade, "hdr_tonemap")
            sub = row.row(align=True)
            sub.active = item.grade.hdr_tonemap
            sub.prop(item.grade, "hdr_tonemap_knee")
            box.label(text="Applies to SDR viewing and SDR exports; HDR exports keep the full range.")
            if st.working_space != "LOG":
                box.label(text="Tip: Log grading space gives an even response across HDR stops.", icon="INFO")
        lay.prop(st, "working_space")
        lay.prop(st, "viewer_display")
        lay.label(text="Transforms: ColorGD built-in maths (%s)" % ("Blender OCIO untouched" if ocio_available() else "no OCIO"),
                  icon="COLOR")
        if item.kind == "VIDEO":
            row = lay.row(align=True)
            row.prop(item, "range_in")
            row.prop(item, "range_out")


class COLORGD_PT_basic(_Base, Panel):
    bl_category = "Grade"
    bl_label = "Exposure & Primaries"

    def draw_header_preset(self, context):
        _reset(self.layout, "wb")

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            return
        g = item.grade
        row = lay.row(align=True)
        row.prop(g, "exposure")
        row.operator("colorgd.eyedropper", text="", icon="EYEDROPPER").target = "WB"
        _props(lay, g, ("temperature", "tint"), True)
        _props(lay, g, ("contrast", "pivot", "saturation", "hue", "color_boost", "shadows", "highlights",
                        "midtone_detail", "lum_mix"))
        _props(lay, g, ("black_level", "white_level"))
        hdr = lay.column(align=True)
        hdr.prop(g, "hdr_falloff")


class COLORGD_PT_wheels_numeric(_Base, Panel):
    bl_category = "Grade"
    bl_label = "Wheels (numeric)"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            return
        g = item.grade
        st = runtime.scene_state(context)
        if st.grading_page == "LOG":
            groups = [("Shadow", "log_sh"), ("Midtone", "log_mid"), ("Highlight", "log_hi"), ("Offset", "log_off")]
            _props(lay, g, ("log_low_range", "log_high_range"))
        else:
            groups = [("Lift", "lift"), ("Gamma", "gamma"), ("Gain", "gain"), ("Offset", "offset")]
        for label, wid in groups:
            box = lay.box()
            row = box.row()
            row.label(text=label)
            row.operator("colorgd.reset_wheel", text="", icon="LOOP_BACK", emboss=False).wheel = wid
            r = box.row(align=True)
            for c in "mrgb":
                r.prop(g, "%s_%s" % (wid, c), text="YRGB"["mrgb".index(c)])


class COLORGD_PT_stack(_Base, Panel):
    bl_category = "Grade"
    bl_label = "Node Stack"

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            return
        g = item.grade
        params = {"stack_order_a": g.stack_order_a, "stack_order_b": g.stack_order_b}
        order = stk.display_order(gs.normalize_grade({"params": params})["params"])
        labels = {n: l for n, l, _d in gs.STACK_NODES}
        col = lay.column(align=True)
        has_clip = "node" in runtime.clipboard
        for node in order:
            box = col.box()
            row = box.row(align=True)
            row.prop(g, "stack_%s_enabled" % node.lower(), text="")
            row.label(text=labels[node])
            grp = stk.group_of(node)
            if grp:
                up = row.operator("colorgd.node_move", text="", icon="TRIA_UP", emboss=False)
                up.node, up.direction = node, -1
                dn = row.operator("colorgd.node_move", text="", icon="TRIA_DOWN", emboss=False)
                dn.node, dn.direction = node, 1
            if node not in ("INPUT", "OUTPUT"):
                row.operator("colorgd.node_copy", text="", icon="COPYDOWN", emboss=False).node = node
                sub = row.row(align=True)
                sub.enabled = has_clip and runtime.clipboard.get("node", {}).get("node") == node
                sub.operator("colorgd.node_paste", text="", icon="PASTEDOWN", emboss=False).node = node
                row.operator("colorgd.node_reset", text="", icon="LOOP_BACK", emboss=False).node = node
                if node not in gs.STACK_NO_MIX:
                    box.prop(g, "stack_%s_mix" % node.lower(), text="Mix", slider=True)
        lay.label(text="Order of Primaries/Log/Curves/Mixer and Qualifier/LUT/Look is editable.", icon="INFO")


# ---------------------------------------------------------------------------
# Qualifier tab
# ---------------------------------------------------------------------------
class COLORGD_PT_qualifier(_Base, Panel):
    bl_category = "Secondary"
    bl_label = "HSL Qualifier"

    def draw_header(self, context):
        item = self.item(context)
        if item is not None:
            self.layout.prop(item.grade, "stack_qualifier_enabled", text="")

    def draw_header_preset(self, context):
        _reset(self.layout, "qualifier")

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        g = item.grade
        st = runtime.scene_state(context)
        row = lay.row(align=True)
        row.operator("colorgd.eyedropper", text="Pick", icon="EYEDROPPER").target = "QUAL"
        row.operator("colorgd.eyedropper", text="Add", icon="ADD").target = "QUAL_ADD"
        row.prop(st, "highlight", toggle=True, icon="HIDE_OFF")
        for ch, keys in (("hue", ("qual_hue_center", "qual_hue_width", "qual_hue_soft")),
                         ("sat", ("qual_sat_center", "qual_sat_width", "qual_sat_soft")),
                         ("lum", ("qual_lum_center", "qual_lum_width", "qual_lum_soft"))):
            box = lay.box()
            box.prop(g, "qual_use_" + ch, text={"hue": "Hue", "sat": "Saturation", "lum": "Luminance"}[ch])
            c = box.column(align=True)
            c.enabled = getattr(g, "qual_use_" + ch)
            for k in keys:
                c.prop(g, k, slider=True)


class COLORGD_PT_qualifier_matte(_Base, Panel):
    bl_category = "Secondary"
    bl_label = "Matte Finesse"

    def draw(self, context):
        item = self.item(context)
        if item is None:
            return
        g = item.grade
        _props(self.layout, g, ("qual_denoise", "qual_clean_black", "qual_clean_white", "qual_blur"), True)
        self.layout.prop(g, "qual_invert")


class COLORGD_PT_qualifier_adjust(_Base, Panel):
    bl_category = "Secondary"
    bl_label = "Correction Inside Selection"

    def draw(self, context):
        item = self.item(context)
        if item is None:
            return
        _props(self.layout, item.grade, ("qual_hue_shift", "qual_saturation", "qual_lum_gain"), True)
        self.layout.prop(item.grade, "stack_qualifier_mix", slider=True)


# ---------------------------------------------------------------------------
# Effects tab
# ---------------------------------------------------------------------------
class COLORGD_PT_lut(_Base, Panel):
    bl_category = "Effects"
    bl_label = "LUT"

    def draw_header(self, context):
        item = self.item(context)
        if item is not None:
            self.layout.prop(item.grade, "stack_lut_enabled", text="")

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        g = item.grade
        row = lay.row(align=True)
        row.prop(g, "lut_path", text="")
        row.operator("colorgd.lut_set", text="", icon="X").filepath = ""
        lay.operator("colorgd.lut_load", icon="FILE_FOLDER")
        if g.lut_path:
            from ..core.lut_engine import load_lut
            lut = load_lut(bpy.path.abspath(g.lut_path))
            if lut is None:
                lay.label(text="LUT cannot be read", icon="ERROR")
            else:
                lay.label(text="%s LUT, size %d" % (lut.kind, lut.size), icon="INFO")
        lay.prop(g, "lut_strength", slider=True)
        lay.prop(g, "lut_interp")
        prefs = runtime.addon_prefs()
        if prefs is not None and prefs.lut_folder:
            from ..core.lut_engine import scan_folder
            files = scan_folder(bpy.path.abspath(prefs.lut_folder))
            if files:
                box = lay.box()
                box.label(text="LUT Library (%d)" % len(files), icon="ASSET_MANAGER")
                col = box.column(align=True)
                for f in files[:40]:
                    col.operator("colorgd.lut_set", text=os.path.splitext(os.path.basename(f))[0],
                                 depress=os.path.normcase(bpy.path.abspath(g.lut_path)) == os.path.normcase(f)).filepath = f


def _effect_panel(cat, label, enable_key, keys, idname, default_closed=True):
    def draw_header(self, context):
        item = self.item(context)
        if item is not None and enable_key:
            self.layout.prop(item.grade, enable_key, text="")

    def draw(self, context):
        item = self.item(context)
        if item is None:
            return
        col = self.layout.column(align=True)
        if enable_key:
            col.enabled = bool(getattr(item.grade, enable_key))
        for k in keys:
            if gs.param(k).kind == "color":
                col.prop(item.grade, k)
            else:
                col.prop(item.grade, k, slider=gs.param(k).max is not None)

    def draw_header_preset(self, context):
        prefix = enable_key.rsplit("_", 1)[0] + "_" if enable_key else ""
        _reset(self.layout, gs.param(enable_key).group if enable_key else "effects", prefix)

    attrs = {"bl_category": cat, "bl_label": label, "bl_idname": idname, "draw": draw,
             "draw_header": draw_header, "draw_header_preset": draw_header_preset}
    if default_closed:
        attrs["bl_options"] = {"DEFAULT_CLOSED"}
    return type(idname, (_Base, Panel), attrs)


EFFECT_PANELS = (
    _effect_panel("Effects", "Split Toning", "split_enabled", ("split_shadow_color", "split_shadow_amount",
                  "split_highlight_color", "split_highlight_amount", "split_balance"), "COLORGD_PT_fx_split", False),
    _effect_panel("Effects", "Color Tint", "tint_enabled", ("tint_color", "tint_amount"), "COLORGD_PT_fx_tint"),
    _effect_panel("Effects", "Film Look", "filmlook_enabled", ("filmlook_amount",), "COLORGD_PT_fx_film"),
    _effect_panel("Effects", "Glow", "glow_enabled", ("glow_intensity", "glow_radius", "glow_threshold", "glow_color"),
                  "COLORGD_PT_fx_glow"),
    _effect_panel("Effects", "Bloom", "bloom_enabled", ("bloom_intensity", "bloom_radius"), "COLORGD_PT_fx_bloom"),
    _effect_panel("Effects", "Halation", "halation_enabled", ("halation_intensity", "halation_radius",
                  "halation_threshold"), "COLORGD_PT_fx_hal"),
    _effect_panel("Effects", "Sharpen", "sharpen_enabled", ("sharpen_amount", "sharpen_radius"), "COLORGD_PT_fx_sharp"),
    _effect_panel("Effects", "Softness", "softness_enabled", ("softness_amount", "softness_radius"), "COLORGD_PT_fx_soft"),
    _effect_panel("Effects", "Vignette", "vignette_enabled", ("vignette_amount", "vignette_midpoint",
                  "vignette_roundness", "vignette_feather"), "COLORGD_PT_fx_vig", False),
    _effect_panel("Effects", "Film Grain", "grain_enabled", ("grain_amount", "grain_size", "grain_response",
                  "grain_animated"), "COLORGD_PT_fx_grain", False),
    _effect_panel("Effects", "Noise Reduction", "nr_enabled", ("nr_amount", "nr_radius", "nr_threshold"),
                  "COLORGD_PT_fx_nr"),
    _effect_panel("Effects", "Temporal Noise Reduction", "tnr_enabled", ("tnr_frames", "tnr_amount", "tnr_threshold",
                  "tnr_motion"), "COLORGD_PT_fx_tnr"),
    _effect_panel("Effects", "Skin Beautify", "beauty_enabled", ("beauty_amount", "beauty_radius", "beauty_detail",
                  "beauty_hue_width"), "COLORGD_PT_fx_beauty"),
    _effect_panel("Effects", "Gamut Compression", "gamut_enabled", ("gamut_amount", "gamut_threshold", "gamut_power"),
                  "COLORGD_PT_fx_gamut"),
)


# ---------------------------------------------------------------------------
# Auto / Presets
# ---------------------------------------------------------------------------
class COLORGD_PT_auto(_Base, Panel):
    bl_category = "Auto"
    bl_label = "Auto Grade"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        if self.item(context) is None:
            _no_item(lay)
            return
        lay.prop(st, "auto_mode")
        lay.prop(st, "auto_strength", slider=True)
        busy = runtime.jobs().busy("auto")
        lay.operator("colorgd.auto_grade", text="Analyzing…" if busy else "Auto Grade", icon="SHADERFX").mode = "SCENE"
        row = lay.row(align=True)
        row.operator("colorgd.auto_analyze", icon="VIEWZOOM")
        row.operator("colorgd.auto_variations", icon="IMGDISPLAY")
        lay.label(text="Grades are computed from measured image", icon="INFO")
        lay.label(text="statistics; no machine learning is used.")
        wm = context.window_manager.colorgd
        if wm.analysis:
            box = lay.box()
            box.label(text="Image Analysis", icon="GRAPH")
            try:
                for k, v in json.loads(wm.analysis).items():
                    r = box.row()
                    r.label(text=k)
                    r.label(text=v)
            except ValueError:
                pass


# ---------------------------------------------------------------------------
# Tool tab: shot match, exposure / framing aids, skin tones
# ---------------------------------------------------------------------------
class COLORGD_PT_tool_match(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Shot Match"

    def draw(self, context):
        from ..operators.ops_tools import clip_name, reference_item
        lay = self.layout
        st = runtime.scene_state(context)
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        ref = reference_item(st)
        box = lay.box()
        row = box.row()
        if ref is None:
            row.label(text="No reference shot", icon="BOOKMARKS")
        else:
            row.label(text=clip_name(ref), icon="BOOKMARKS")
            row.operator("colorgd.match_set_reference", text="", icon="X", emboss=False).clear = True
        box.operator("colorgd.match_set_reference", text="Set Active Clip as Reference", icon="PINNED")
        col = lay.column(align=True)
        col.prop(st, "match_strength", slider=True)
        col.prop(st, "match_saturation")
        busy = runtime.jobs().busy("match")
        row = lay.row(align=True)
        row.scale_y = 1.3
        row.operator("colorgd.shot_match", text="Matching…" if busy else "Match Active Clip",
                     icon="UV_SYNC_SELECT").all_clips = False
        lay.operator("colorgd.shot_match", text="Match All Clips to Reference", icon="SEQ_STRIP_DUPLICATE").all_clips = True
        row = lay.row(align=True)
        row.enabled = ref is not None and ref.uid != item.uid
        row.prop_enum(st, "compare_ref", "SHOT", text="Compare Ref", icon="SPLIT_VERTICAL")
        row.prop(st, "compare_mode", text="")
        if ref is not None and ref.uid == item.uid:
            lay.label(text="Select another clip to match it", icon="INFO")
        wm = context.window_manager.colorgd
        if wm.match_report:
            try:
                rows = json.loads(wm.match_report)
            except ValueError:
                rows = []
            if rows:
                box = lay.box()
                for k, v in rows:
                    r = box.row()
                    r.label(text=k, icon="SEQUENCE" if k == "Shot" else "NONE")
                    r.label(text=v)
        col = lay.column(align=True)
        col.label(text="Matches R/G/B shadows, mids,", icon="INFO")
        col.label(text="highlights and saturation.")
        col.label(text="Master wheels stay untouched.")


class COLORGD_PT_tool_exposure(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Exposure & Framing Aids"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.prop(st, "false_color", icon="COLORSET_04_VEC", toggle=True)
        lay.prop(st, "show_clipping", text="Clipping Overlay", icon="ERROR", toggle=True)
        box = lay.box()
        box.label(text="Frame Guides", icon="SELECT_SET")
        box.prop(st, "guide_aspect", text="")
        sub = box.column()
        sub.active = st.guide_aspect != "NONE"
        sub.prop(st, "guide_opacity", slider=True)
        row = box.row(align=True)
        row.prop(st, "guide_safe", text="Safe", toggle=True)
        row.prop(st, "guide_thirds", text="Thirds", toggle=True)
        row.prop(st, "guide_center", text="Centre", toggle=True)


class COLORGD_PT_tool_skin(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Skin Tones"

    def draw(self, context):
        lay = self.layout
        if self.item(context) is None:
            _no_item(lay)
            return
        row = lay.row(align=True)
        row.operator("colorgd.qualifier_skin", text="Isolate Skin", icon="USER").mode = "ISOLATE"
        row.operator("colorgd.qualifier_skin", text="Protect Skin", icon="LOCKED").mode = "PROTECT"
        st = runtime.scene_state(context)
        lay.prop(st, "highlight", text="Show Selection (Highlight)", toggle=True, icon="HIDE_OFF")
        g = self.item(context).grade
        col = lay.column(align=True)
        col.active = g.stack_qualifier_enabled
        col.prop(g, "qual_hue_shift", slider=True)
        col.prop(g, "qual_saturation", slider=True)
        col.prop(g, "qual_lum_gain", slider=True)
        lay.label(text="Skin sits on the vectorscope skin line;", icon="INFO")
        lay.label(text="fine-tune ranges in the Qualifier tab.")


def _rows_box(lay, data, icons=None):
    """Draw a JSON list of (label, value[, state]) rows."""
    try:
        rows = json.loads(data)
    except ValueError:
        return
    box = lay.box()
    col = box.column(align=True)
    for r in rows:
        state = r[2] if len(r) > 2 else "OK"
        sp = col.split(factor=0.45, align=True)
        sp.label(text=str(r[0]), icon={"FAIL": "ERROR", "WARN": "INFO"}.get(state, "NONE"))
        sp.label(text=str(r[1]))


class COLORGD_PT_tool_printer(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Printer Lights"

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        st = runtime.scene_state(context)
        g = item.grade
        row = lay.row(align=True)
        row.prop(st, "printer_step", expand=True)
        grid = lay.grid_flow(columns=4, even_columns=True, align=True)
        for ch, lab, key in (("R", "R", "print_r"), ("G", "G", "print_g"), ("B", "B", "print_b"), ("M", "M", "print_m")):
            col = grid.column(align=True)
            op = col.operator("colorgd.printer_light", text="%s +" % lab)
            op.channel, op.direction = ch, 1.0
            col.label(text="%+g" % getattr(g, key))
            op = col.operator("colorgd.printer_light", text="%s -" % lab)
            op.channel, op.direction = ch, -1.0
        row = lay.row(align=True)
        for ch, lab in (("C", "Cyan"), ("MG", "Magenta"), ("Y", "Yellow")):
            op = row.operator("colorgd.printer_light", text="+" + lab)
            op.channel, op.direction = ch, 1.0
        lay.operator("colorgd.printer_light", text="Reset Printer Lights", icon="LOOP_BACK").reset = True
        lay.label(text="1 point = 1/12 stop, scene-linear", icon="INFO")
        lay.label(text="Numpad: 7 8 9 up, 4 5 6 down, + - master")


class COLORGD_PT_tool_cdl(_Base, Panel):
    bl_category = "Tool"
    bl_label = "ASC CDL"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        g = item.grade
        st = runtime.scene_state(context)
        head = lay.row(align=True)
        for t in ("", "Red", "Green", "Blue"):
            head.label(text=t)
        for k in ("slope", "offset", "power"):
            row = lay.row(align=True)
            row.label(text=k.title())
            for c in "rgb":
                row.prop(g, "cdl_%s_%s" % (k, c), text="")
        lay.prop(g, "cdl_sat")
        row = lay.row(align=True)
        row.operator("colorgd.cdl_import", icon="IMPORT")
        row.operator("colorgd.cdl_export", icon="EXPORT")
        row = lay.row(align=True)
        row.operator("colorgd.cdl_from_primaries", icon="FILE_REFRESH")
        op = row.operator("colorgd.reset_group", text="", icon="LOOP_BACK")
        op.group, op.prefix = "cdl", ""
        wm = context.window_manager.colorgd
        if wm.cdl_report:
            _rows_box(lay, wm.cdl_report)
        lay.label(text="Applied in the %s grading space" % st.working_space, icon="INFO")


class COLORGD_PT_tool_qc(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Delivery QC"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        if self.item(context) is None:
            _no_item(lay)
            return
        st = runtime.scene_state(context)
        row = lay.row(align=True)
        row.prop(st, "qc_legal", text="")
        row.operator("colorgd.qc_check", icon="CHECKMARK")
        wm = context.window_manager.colorgd
        if wm.qc_report:
            _rows_box(lay, wm.qc_report)
        lay.label(text="Measured on the graded export signal", icon="INFO")


class COLORGD_PT_presets(_Base, Panel):
    bl_category = "Presets"
    bl_label = "Preset Library"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.operator("colorgd.show_tab", text="Show Library", icon="ASSET_MANAGER").tab = "PRESETS"
        lay.prop(st, "preset_apply_mode", expand=True)
        lay.prop(st, "preset_strength", slider=True)
        lay.separator()
        lay.operator("colorgd.preset_save", icon="ADD")
        row = lay.row(align=True)
        row.operator("colorgd.preset_import", icon="IMPORT")
        row.operator("colorgd.preset_reload", text="", icon="FILE_REFRESH")
        row.operator("colorgd.preset_open_folder", text="", icon="FILEBROWSER")
        p = runtime.presets().get(st.active_preset) if st.active_preset else None
        if p is not None:
            box = lay.box()
            box.label(text="Last applied: %s" % p.name, icon="CHECKMARK")
            if p.description:
                box.label(text=p.description)
            r = box.row(align=True)
            r.operator("colorgd.preset_duplicate", text="Duplicate").preset_id = p.id
            if not p.builtin:
                r.operator("colorgd.preset_edit", text="Edit").preset_id = p.id
                r.operator("colorgd.preset_update", text="Update").preset_id = p.id
            r.operator("colorgd.preset_export", text="", icon="EXPORT").preset_id = p.id


# ---------------------------------------------------------------------------
# Export / Project
# ---------------------------------------------------------------------------
class COLORGD_PT_export(_Base, Panel):
    bl_category = "Export"
    bl_label = "Export"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        s = st.export
        wm = context.window_manager.colorgd
        item = self.item(context)
        if wm.export_running:
            box = lay.box()
            box.label(text=wm.export_status, icon="RENDER_ANIMATION")
            box.progress(factor=wm.export_progress / 100.0, text="%d%%" % wm.export_progress)
            box.operator("colorgd.export_cancel", icon="CANCEL")
        elif wm.export_status:
            lay.label(text=wm.export_status, icon="INFO")
        lay.prop(s, "directory")
        lay.prop(s, "filename")
        row = lay.row(align=True)
        row.prop(s, "engine", expand=True)
        lay.prop(s, "color_space")
        box = lay.box()
        box.label(text="Still Image", icon="IMAGE_DATA")
        row = box.row(align=True)
        row.prop(s, "image_format", text="")
        row.prop(s, "image_bits", text="")
        if s.image_format == "JPEG":
            box.prop(s, "jpeg_quality")
        if s.image_format == "OPEN_EXR":
            box.prop(s, "exr_codec")
        box.operator("colorgd.export_image", text="Export Still / Frame", icon="EXPORT")
        box = lay.box()
        box.label(text="Video", icon="FILE_MOVIE")
        if not ff.available():
            box.label(text="Video export is not available - see Preferences", icon="ERROR")
        row = box.row(align=True)
        row.prop(s, "video_container", text="")
        row.prop(s, "video_codec", text="")
        box.prop(s, "video_bits")
        box.prop(s, "rate_mode")
        box.prop(s, "crf" if s.rate_mode == "CRF" else "bitrate")
        row = box.row(align=True)
        row.prop(s, "fps_mode", text="")
        if s.fps_mode == "CUSTOM":
            row.prop(s, "fps_custom", text="")
        box.prop(s, "resolution_mode")
        if s.resolution_mode == "PERCENT":
            box.prop(s, "resolution_percent")
        elif s.resolution_mode == "CUSTOM":
            row = box.row(align=True)
            row.prop(s, "width")
            row.prop(s, "height")
        if s.resolution_mode not in ("SOURCE", "PERCENT"):
            box.row(align=True).prop(s, "resolution_fit", expand=True)
        if item is not None and s.resolution_mode != "SOURCE":
            from ..core import framing as frm
            f = frm.resolve(s.resolution_mode, item.width, item.height, s.resolution_percent,
                            (s.width, s.height), s.resolution_fit)
            txt = "%d x %d" % f.size
            if f.pad:
                txt += "  (picture %d x %d + bars)" % (f.content_w, f.content_h)
            elif f.crop:
                txt += "  (crop %d x %d of source)" % (f.crop[2], f.crop[3])
            box.label(text=txt, icon="FULLSCREEN_ENTER" if max(f.size) > max(item.width, item.height) else "IMAGE_DATA")
            if max(f.size) > 1.5 * max(item.width, item.height):
                box.label(text="Upscaled from %d x %d" % (item.width, item.height), icon="INFO")
        box.prop(s, "audio_mode")
        if s.audio_mode == "AAC":
            box.prop(s, "audio_bitrate")
        box.prop(s, "use_range")
        if item is not None and item.kind == "VIDEO" and any(m.is_shot and m.filepath == item.filepath
                                                             for m in st.media):
            box.prop(s, "conform_shots")
        if item is not None and item.kind == "VIDEO":
            from .. import grading
            if grading.export_output_space(s, "VIDEO", input_space=item.input_space) == "REC2100_PQ":
                self._hdr10(box, s)
        r = box.row()
        r.enabled = item is not None and item.kind == "VIDEO"
        r.operator("colorgd.export_video", icon="RENDER_ANIMATION")
        lay.prop(s, "open_folder")
        row = lay.row(align=True)
        row.operator("colorgd.export_lut", icon="COLOR")
        row.operator("colorgd.open_export_folder", text="", icon="FILEBROWSER")


    @staticmethod
    def _hdr10(lay, s):
        hb = lay.box()
        hb.label(text="HDR10 Metadata", icon="LIGHT_SUN")
        if s.video_codec != "H265":
            hb.label(text="Written with H.265 only", icon="INFO")
            return
        hb.prop(s, "hdr_mastering")
        if s.hdr_mastering == "CUSTOM":
            hb.prop(s, "hdr_master_primaries")
            row = hb.row(align=True)
            row.prop(s, "hdr_master_max", text="Max")
            row.prop(s, "hdr_master_min", text="Min")
        hb.prop(s, "hdr_light_level")
        if s.hdr_light_level == "MANUAL":
            row = hb.row(align=True)
            row.prop(s, "hdr_max_cll", text="MaxCLL")
            row.prop(s, "hdr_max_fall", text="MaxFALL")
        elif s.hdr_light_level == "AUTO":
            hb.label(text="Measured before encoding (about 2x export time)", icon="TIME")


class COLORGD_PT_export_history(_Base, Panel):
    bl_category = "Export"
    bl_label = "History"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        st = runtime.scene_state(context)
        lay = self.layout
        if not len(st.export_history):
            lay.label(text="Nothing exported yet")
            return
        for h in reversed(st.export_history):
            box = lay.box()
            row = box.row()
            row.label(text=os.path.basename(h.path), icon={"VIDEO": "FILE_MOVIE", "LUT": "COLOR"}.get(h.kind, "IMAGE_DATA"))
            row.operator("colorgd.open_export_folder", text="", icon="FILEBROWSER", emboss=False).path = h.path
            box.label(text="%s  •  %s" % (h.time, h.info))
        lay.operator("colorgd.export_history_clear", icon="X")


class COLORGD_PT_project(_Base, Panel):
    bl_category = "Project"
    bl_label = "Project"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.prop(st, "project_name")
        if st.project_path:
            lay.label(text=st.project_path, icon="FILE")
        row = lay.row(align=True)
        row.operator("colorgd.project_new", text="New", icon="FILE")
        row.operator("colorgd.project_open", text="Open", icon="FILE_FOLDER")
        row = lay.row(align=True)
        row.operator("colorgd.project_save", text="Save", icon="FILE_TICK")
        row.operator("colorgd.project_save", text="Save As").save_as = True
        lay.menu("COLORGD_MT_recent_projects", icon="RECOVER_LAST")
        lay.operator("colorgd.project_recover", icon="RECOVER_LAST")
        missing = sum(1 for it in st.media if it.missing)
        if missing:
            lay.label(text="%d media file(s) offline" % missing, icon="ERROR")
            lay.operator("colorgd.relink_folder", icon="LINKED")
        lay.separator()
        lay.label(text="Grades are also stored in the .blend file.", icon="INFO")


# ---------------------------------------------------------------------------
# Windows tab (power windows + tracking)
# ---------------------------------------------------------------------------
class COLORGD_PT_windows(_Base, Panel):
    bl_category = "Secondary"
    bl_label = "Power Windows"

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        st = runtime.scene_state(context)
        g = item.grade
        row = lay.row(align=True)
        for shape, lab, icon in (("ELLIPSE", "Circle", "MESH_CIRCLE"), ("RECT", "Rect", "MESH_PLANE"),
                                 ("GRADIENT", "Gradient", "IPO_LINEAR"), ("POLYGON", "Free", "OUTLINER_OB_CURVE")):
            row.operator("colorgd.window_add", text=lab, icon=icon).shape = shape
        col = lay.column(align=True)
        for i in range(1, gs.N_WINDOWS + 1):
            on = getattr(g, "win%d_enabled" % i)
            r = col.row(align=True)
            r.prop(g, "win%d_enabled" % i, text="")
            sub = r.row(align=True)
            sub.alignment = "LEFT"
            name = "Window %d  %s" % (i, dict((a, b) for a, b, _c in gs.WINDOW_SHAPES)[getattr(g, "win%d_shape" % i)]) \
                if on else "Window %d  (off)" % i
            r.prop_enum(st, "window_active", i, text=name) if False else None
            op = r.operator("colorgd.window_select", text=name, depress=st.window_active == i, emboss=True)
            op.index = i
            r.operator("colorgd.window_remove", text="", icon="X").index = i
        row = lay.row(align=True)
        row.prop(st, "window_overlay", toggle=True, icon="HIDE_OFF" if st.window_overlay else "HIDE_ON")
        lay.label(text="Drag the handles in the viewer: centre, size (Shift: keep ratio), rotation", icon="INFO")


class COLORGD_PT_window_edit(_Base, Panel):
    bl_category = "Secondary"
    bl_label = "Active Window"

    def draw_header(self, context):
        st = runtime.scene_state(context)
        self.layout.label(text="%d" % st.window_active)

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            return
        st = runtime.scene_state(context)
        g = item.grade
        i = int(st.window_active)
        k = "win%d_" % i
        if not getattr(g, k + "enabled"):
            lay.label(text="Window %d is off" % i, icon="INFO")
            lay.prop(g, k + "enabled", text="Turn On")
            return
        row = lay.row(align=True)
        row.prop(g, k + "shape", text="")
        if getattr(g, k + "shape") in ("ELLIPSE", "RECT"):
            row.operator("colorgd.window_to_polygon", text="", icon="OUTLINER_OB_CURVE").index = i
        if getattr(g, k + "shape") == "POLYGON":
            row = lay.row(align=True)
            row.prop(st, "window_draw", toggle=True, icon="GREASEPENCIL")
            row.operator("colorgd.window_points_clear", icon="TRASH").index = i
            from ..core.param_layout import window_points
            lay.label(text="%d / %d points" % (len(window_points(getattr(g, k + "points"))), gs.WINDOW_MAX_POINTS))
        else:
            col = lay.column(align=True)
            row = col.row(align=True)
            row.prop(g, k + "x", text="X")
            row.prop(g, k + "y", text="Y")
            if getattr(g, k + "shape") != "GRADIENT":
                row = col.row(align=True)
                row.prop(g, k + "w")
                row.prop(g, k + "h")
            col.prop(g, k + "rot")
        lay.prop(g, k + "soft", slider=True)
        lay.prop(g, k + "outside")
        box = lay.box()
        box.label(text="Correction %s" % ("Outside" if getattr(g, k + "outside") else "Inside"), icon="COLOR")
        col = box.column(align=True)
        col.prop(g, k + "exposure", slider=True)
        col.prop(g, k + "contrast", slider=True)
        col.prop(g, k + "saturation", slider=True)
        row = box.row(align=True)
        row.prop(g, k + "color_x", slider=True, text="Blue-Yellow")
        row = box.row(align=True)
        row.prop(g, k + "color_y", slider=True, text="Green-Magenta")
        op = lay.operator("colorgd.reset_group", text="Reset Window", icon="LOOP_BACK")
        op.group, op.prefix = "window%d" % i, ""


class COLORGD_PT_window_track(_Base, Panel):
    bl_category = "Secondary"
    bl_label = "Tracking"

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            return
        if item.kind != "VIDEO":
            lay.label(text="Tracking works on video clips", icon="INFO")
            return
        st = runtime.scene_state(context)
        i = int(st.window_active)
        busy = runtime.jobs().busy("track")
        lay.prop(st, "track_mode", text="")
        if st.track_mode == "PERSPECTIVE" and getattr(item.grade, "win%d_shape" % i) in ("ELLIPSE", "RECT"):
            lay.operator("colorgd.window_to_polygon", icon="OUTLINER_OB_CURVE").index = i
        row = lay.row(align=True)
        row.enabled = not busy and getattr(item.grade, "win%d_enabled" % i)
        op = row.operator("colorgd.window_track", text="Backward", icon="TRACKING_BACKWARDS")
        op.index, op.backward = i, True
        op = row.operator("colorgd.window_track", text="Forward", icon="TRACKING_FORWARDS")
        op.index, op.backward = i, False
        if busy:
            lay.operator("colorgd.window_track_stop", icon="CANCEL")
        from .. import grading
        tr = grading.item_tracks(item).get(i, {})
        row = lay.row(align=True)
        row.label(text="%d tracked frames" % len(tr) if tr else "Not tracked", icon="TRACKER")
        if tr:
            row.operator("colorgd.window_track_clear", text="", icon="X").index = i
        wm = context.window_manager.colorgd
        if wm.track_status:
            lay.label(text=wm.track_status)
        lay.label(text="Place the window over a detailed area first", icon="INFO")


# ---------------------------------------------------------------------------
# Tool tab: keyframes, shots, chart, lightbox
# ---------------------------------------------------------------------------
class COLORGD_PT_tool_keys(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Grade Keyframes"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        if item.kind != "VIDEO":
            lay.label(text="Keyframes work on video clips", icon="INFO")
            return
        st = runtime.scene_state(context)
        on_key = any(k.frame == item.current_frame for k in item.keyframes)
        row = lay.row(align=True)
        row.operator("colorgd.keyframe_add", text="Key" if not on_key else "Update Key", icon="KEY_HLT")
        row.operator("colorgd.keyframe_delete", text="", icon="KEY_DEHLT")
        row = lay.row(align=True)
        row.operator("colorgd.keyframe_jump", text="Previous", icon="PREV_KEYFRAME").next = False
        row.operator("colorgd.keyframe_jump", text="Next", icon="NEXT_KEYFRAME").next = True
        lay.prop(st, "keyframe_ease")
        n = len(item.keyframes)
        row = lay.row(align=True)
        row.label(text="%d keyframe%s" % (n, "" if n == 1 else "s") + (
            ": " + ", ".join(str(k.frame + 1) for k in item.keyframes[:8]) + (" …" if n > 8 else "") if n else ""))
        if n:
            row.operator("colorgd.keyframe_clear", text="", icon="TRASH")
            lay.label(text="Edits are keyed at the playhead automatically", icon="INFO")
        else:
            lay.label(text="K: key the grade. Without keys the grade is static", icon="INFO")


class COLORGD_PT_tool_shots(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Shots & Scene Cuts"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        st = runtime.scene_state(context)
        if item.kind != "VIDEO":
            lay.label(text="Select a video clip", icon="INFO")
            return
        if item.is_shot:
            a, b = runtime.frame_bounds(item)
            lay.label(text="%s: frames %d-%d" % (item.shot_name or "Shot", a + 1, b + 1), icon="SEQUENCE")
            row = lay.row(align=True)
            row.prop(item, "range_in", text="In")
            row.prop(item, "range_out", text="Out")
        else:
            col = lay.column(align=True)
            col.prop(st, "cut_sensitivity", slider=True)
            col.prop(st, "cut_min_shot")
            lay.prop(st, "cut_gradual")
            r = lay.row()
            r.enabled = not runtime.jobs().busy("cuts")
            r.operator("colorgd.detect_cuts", icon="SEQ_SEQUENCER")
        wm = context.window_manager.colorgd
        if wm.cut_report:
            _rows_box(lay, wm.cut_report)
        n = sum(1 for m in st.media if m.is_shot and m.filepath == item.filepath)
        if n:
            lay.label(text="%d shots of this file in the media pool" % n, icon="INFO")
            lay.label(text="Match all to a hero: Shot Match > Match All")
            lay.label(text="Export > Whole Video with Shot Grades")


class COLORGD_PT_tool_chart(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Color Chart Calibration"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        item = self.item(context)
        if item is None:
            _no_item(lay)
            return
        st = runtime.scene_state(context)
        g = item.grade
        lay.operator("colorgd.chart_detect", icon="VIEWZOOM")
        row = lay.row(align=True)
        row.prop(st, "chart_mode", toggle=True, icon="GRID")
        row.operator("colorgd.chart_reset", text="", icon="LOOP_BACK")
        lay.operator("colorgd.chart_calibrate", icon="CHECKMARK")
        row = lay.row(align=True)
        row.prop(g, "calib_enabled", text="Calibration")
        sub = row.row(align=True)
        sub.enabled = g.calib_enabled
        sub.prop(g, "calib_amount", slider=True, text="Amount")
        wm = context.window_manager.colorgd
        if wm.chart_report:
            _rows_box(lay, wm.chart_report)
        lay.label(text="Find Chart places the grid; drag its corners to correct it", icon="INFO")


class COLORGD_PT_tool_lightbox(_Base, Panel):
    bl_category = "Tool"
    bl_label = "Lightbox"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.prop(st, "lightbox", toggle=True, icon="IMGDISPLAY")
        lay.prop(st, "lightbox_size", slider=True)


SECONDARY_PANELS = (COLORGD_PT_windows, COLORGD_PT_window_edit, COLORGD_PT_window_track)
TOOL_EXTRA_PANELS = (COLORGD_PT_tool_keys, COLORGD_PT_tool_shots, COLORGD_PT_tool_chart, COLORGD_PT_tool_lightbox)


CLASSES = (COLORGD_PT_clip, COLORGD_PT_basic, COLORGD_PT_wheels_numeric, COLORGD_PT_stack, COLORGD_PT_qualifier,
           COLORGD_PT_qualifier_matte, COLORGD_PT_qualifier_adjust) + SECONDARY_PANELS + (
           COLORGD_PT_lut,) + EFFECT_PANELS + (
           COLORGD_PT_tool_match, COLORGD_PT_tool_printer, COLORGD_PT_tool_exposure, COLORGD_PT_tool_skin,
           COLORGD_PT_tool_cdl, COLORGD_PT_tool_qc) + TOOL_EXTRA_PANELS + (
           COLORGD_PT_auto, COLORGD_PT_presets, COLORGD_PT_export, COLORGD_PT_export_history, COLORGD_PT_project)


class COLORGD_PT_render(_Base, Panel):
    bl_category = "Export"
    bl_label = "Blender Render Integration"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.operator("colorgd.render_and_import", icon="RENDER_STILL")
        lay.operator("colorgd.import_render", icon="RENDER_RESULT")
        lay.separator()
        lay.prop(st, "render_grade_enabled")
        col = lay.column()
        col.enabled = st.render_grade_enabled
        src = next((it for it in st.media if it.uid == st.render_grade_uid), None)
        col.label(text="Grade from: %s" % (os.path.basename(src.filepath) if src else "active clip"))
        col.operator("colorgd.render_grade_use_active", icon="EYEDROPPER")
        col.prop(st, "render_grade_suffix")
        lay.label(text="Blender's compositor has no LUT node; ColorGD", icon="INFO")
        lay.label(text="grades the saved render files instead (exact).")


CLASSES = CLASSES + (COLORGD_PT_render,)
