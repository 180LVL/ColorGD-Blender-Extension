"""Area headers of the studio (replacing the Image Editor header in ColorGD areas) and
the ColorGD menus shown in Blender's top bar while the studio workspace is active."""
from __future__ import annotations

import bpy
from bpy.types import Menu

from .. import runtime

_orig_header_draw = None


def _studio_header(self, context, role):
    lay = self.layout
    st = runtime.scene_state(context)
    item = st.active_item() if st else None
    row = lay.row(align=True)
    if role == "VIEWER":
        row.label(text="", icon="IMAGE_RGB")
        if item is not None:
            row.prop(item, "input_space", text="")
            if item.input_assumed:
                row.label(text="assumed", icon="ERROR")
        lay.separator_spacer()
        r = lay.row(align=True)
        r.prop(st, "working_space", text="")
        r.prop(st, "viewer_display", text="")
        lay.separator()
        r = lay.row(align=True)
        r.operator("colorgd.view_fit", text="", icon="ZOOM_ALL")
        r.operator("colorgd.view_zoom", text="1:1").zoom = 1.0
        r = lay.row(align=True)
        r.operator("colorgd.eyedropper", text="", icon="EYEDROPPER").target = "WB"
        r.operator("colorgd.reset_grade", text="", icon="LOOP_BACK")
    elif role == "MEDIA":
        row.prop(st, "media_tab", expand=True)
        if st.media_tab == "MEDIA":
            lay.separator_spacer()
            r = lay.row(align=True)
            r.operator("colorgd.media_open", text="", icon="FILE_NEW")
            r.operator("colorgd.import_render", text="", icon="RENDER_RESULT")
            r.operator("colorgd.media_remove", text="", icon="REMOVE")
        elif st.media_tab == "PRESETS":
            r = lay.row(align=True)
            r.prop(st, "preset_search", text="", icon="VIEWZOOM")
            r.prop(st, "preset_category", text="", icon_only=True, icon="FILTER")
            r.prop(st, "preset_favorites", text="", icon="SOLO_ON" if st.preset_favorites else "SOLO_OFF")
            r.operator("colorgd.preset_save", text="", icon="ADD")
    elif role == "WHEELS":
        row.prop(st, "grading_page", expand=True)
        lay.separator_spacer()
        r = lay.row(align=True)
        r.operator("colorgd.auto_grade", text="Auto", icon="SHADERFX").mode = "SCENE"
        grp = {"PRIMARIES": "primaries", "LOG": "log", "HDR": "hdr", "MIXER": "mixer"}[st.grading_page]
        r.operator("colorgd.reset_group", text="", icon="LOOP_BACK").group = grp
    elif role == "CURVES":
        row.prop(st, "curve_channel", text="")
        r = lay.row(align=True)
        for key, txt in (("master", "Y"), ("red", "R"), ("green", "G"), ("blue", "B")):
            op = r.operator("colorgd.curve_channel", text=txt, depress=st.curve_channel == key)
            op.channel = key
        r = lay.row(align=True)
        for key, txt in (("hue_hue", "H/H"), ("hue_sat", "H/S"), ("hue_lum", "H/L"), ("lum_sat", "L/S"),
                         ("sat_sat", "S/S")):
            op = r.operator("colorgd.curve_channel", text=txt, depress=st.curve_channel == key)
            op.channel = key
        lay.separator_spacer()
        lay.operator("colorgd.curve_reset", text="", icon="LOOP_BACK").curve = ""
    elif role == "SCOPES":
        row.prop(st, "scope_mode", text="")
        lay.prop(st, "scope_gain", text="Gain", slider=True)
    elif role == "TIMELINE":
        row.label(text="Timeline")


def _header_draw(self, context):
    role = runtime.area_role(context.area)
    if role:
        try:
            _studio_header(self, context, role)
        except Exception as exc:  # noqa: BLE001
            self.layout.label(text="ColorGD: %s" % exc, icon="ERROR")
        return
    _orig_header_draw(self, context)


# ---------------------------------------------------------------------------
# top bar menus
# ---------------------------------------------------------------------------
class COLORGD_MT_media(Menu):
    bl_label = "Media"

    def draw(self, context):
        lay = self.layout
        lay.operator("colorgd.media_open", icon="FILE_NEW")
        lay.operator("colorgd.import_render", icon="RENDER_RESULT")
        lay.operator("colorgd.render_and_import", icon="RENDER_STILL")
        lay.operator("colorgd.import_blender_image", icon="IMAGE_DATA")
        lay.separator()
        lay.operator("colorgd.media_replace", icon="FILE_REFRESH")
        lay.operator("colorgd.relink_folder", icon="LINKED")
        lay.operator("colorgd.media_reveal", icon="FILEBROWSER")
        lay.operator("colorgd.media_remove", icon="TRASH")
        lay.separator()
        lay.operator("colorgd.project_new", icon="FILE")
        lay.operator("colorgd.project_open", icon="FILE_FOLDER")
        lay.menu("COLORGD_MT_recent_projects", icon="RECOVER_LAST")
        lay.operator("colorgd.project_save", icon="FILE_TICK")
        lay.operator("colorgd.project_save", text="Save Project As…").save_as = True
        lay.operator("colorgd.project_recover", icon="RECOVER_LAST")


class COLORGD_MT_presets(Menu):
    bl_label = "Presets"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.operator("colorgd.show_tab", text="Preset Library", icon="ASSET_MANAGER").tab = "PRESETS"
        lay.operator("colorgd.preset_save", icon="ADD")
        lay.operator("colorgd.preset_import", icon="IMPORT")
        lay.operator("colorgd.preset_reload", icon="FILE_REFRESH")
        lay.operator("colorgd.preset_open_folder", icon="FILEBROWSER")
        lay.separator()
        lay.prop(st, "preset_apply_mode", expand=True)
        lay.prop(st, "preset_strength")
        lay.separator()
        favs = runtime.presets().search("", "ALL", True)
        if favs:
            lay.label(text="Favorites")
            for p in favs[:12]:
                lay.operator("colorgd.preset_apply", text=p.name, icon="SOLO_ON").preset_id = p.id


class COLORGD_MT_primaries(Menu):
    bl_label = "Primaries"

    def draw(self, context):
        lay = self.layout
        for page, txt in (("PRIMARIES", "Primary Wheels"), ("LOG", "Log Wheels"), ("HDR", "HDR Wheels")):
            lay.operator("colorgd.grading_page", text=txt).page = page
        lay.separator()
        lay.operator("colorgd.eyedropper", text="White Balance Picker", icon="EYEDROPPER").target = "WB"
        lay.operator("colorgd.auto_grade", text="Auto Balance (Natural)", icon="SHADERFX").mode = "NATURAL"
        lay.menu("COLORGD_MT_auto_modes", icon="SHADERFX")
        lay.operator("colorgd.auto_variations", icon="IMGDISPLAY")
        lay.operator("colorgd.auto_analyze", icon="VIEWZOOM")
        lay.separator()
        lay.operator("colorgd.reset_group", text="Reset Primaries").group = "primaries"
        lay.operator("colorgd.reset_group", text="Reset White Balance").group = "wb"
        lay.operator("colorgd.reset_group", text="Reset Log Wheels").group = "log"
        lay.operator("colorgd.reset_group", text="Reset HDR Wheels").group = "hdr"
        lay.separator()
        lay.operator("colorgd.copy_grade", icon="COPYDOWN")
        lay.operator("colorgd.paste_grade", icon="PASTEDOWN")
        lay.operator("colorgd.paste_grade", text="Paste Grade to All Clips").all_clips = True
        lay.operator("colorgd.reset_grade", icon="LOOP_BACK")


class COLORGD_MT_auto_modes(Menu):
    bl_label = "Auto Grade"

    def draw(self, context):
        from ..core.auto_grade import AUTO_MODES
        for key, label, _d in AUTO_MODES:
            self.layout.operator("colorgd.auto_grade", text=label).mode = key


class COLORGD_MT_curves(Menu):
    bl_label = "Curves"

    def draw(self, context):
        from ..core import grade_schema as gs
        for key, label, _p, _n, _d in gs.CURVE_DEFS:
            self.layout.operator("colorgd.curve_channel", text=label).channel = key
        self.layout.separator()
        self.layout.operator("colorgd.curve_reset", text="Reset All Curves").curve = ""


class COLORGD_MT_mixer(Menu):
    bl_label = "Color Mixer"

    def draw(self, context):
        self.layout.operator("colorgd.grading_page", text="Show Color Mixer").page = "MIXER"
        self.layout.operator("colorgd.reset_group", text="Reset Color Mixer").group = "mixer"


class COLORGD_MT_qualifier(Menu):
    bl_label = "Qualifier"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.operator("colorgd.show_tab", text="Qualifier Controls", icon="PROPERTIES").tab = "Secondary"
        lay.operator("colorgd.eyedropper", text="Pick Colour", icon="EYEDROPPER").target = "QUAL"
        lay.operator("colorgd.eyedropper", text="Add Colour", icon="ADD").target = "QUAL_ADD"
        lay.prop(st, "highlight")
        lay.separator()
        lay.operator("colorgd.reset_group", text="Reset Qualifier").group = "qualifier"


class COLORGD_MT_effects(Menu):
    bl_label = "Color Effects"

    def draw(self, context):
        lay = self.layout
        item = runtime.active_item(context)
        lay.operator("colorgd.show_tab", text="Effect Controls", icon="PROPERTIES").tab = "Effects"
        lay.operator("colorgd.lut_load", icon="FILE_IMAGE")
        if item is not None:
            lay.separator()
            g = item.grade
            for key in ("split_enabled", "tint_enabled", "filmlook_enabled", "glow_enabled", "bloom_enabled",
                        "halation_enabled", "sharpen_enabled", "softness_enabled", "vignette_enabled", "grain_enabled"):
                lay.prop(g, key)
        lay.separator()
        lay.operator("colorgd.reset_group", text="Reset Effects").group = "effects"


class COLORGD_MT_scopes(Menu):
    bl_label = "Scopes"

    def draw(self, context):
        st = runtime.scene_state(context)
        self.layout.prop(st, "scope_mode", expand=True)
        self.layout.prop(st, "scope_gain")
        self.layout.prop(st, "show_clipping")


class COLORGD_MT_export(Menu):
    bl_label = "Export"

    def draw(self, context):
        lay = self.layout
        lay.operator("colorgd.show_tab", text="Export Settings", icon="PROPERTIES").tab = "Export"
        lay.operator("colorgd.export_image", text="Export Still / Current Frame", icon="IMAGE_DATA")
        lay.operator("colorgd.export_image", text="Export All Stills").all_clips = True
        lay.operator("colorgd.export_video", icon="FILE_MOVIE")
        lay.operator("colorgd.export_lut", icon="COLOR")
        lay.separator()
        lay.prop(runtime.scene_state(context), "render_grade_enabled")
        lay.operator("colorgd.render_grade_use_active", icon="RENDER_RESULT")
        lay.operator("colorgd.open_export_folder", icon="FILEBROWSER")
        lay.operator("colorgd.export_cancel", icon="CANCEL")


class COLORGD_MT_settings(Menu):
    bl_label = "Settings"

    def draw(self, context):
        lay = self.layout
        st = runtime.scene_state(context)
        lay.prop(st, "working_space")
        lay.prop(st, "viewer_display")
        prefs = runtime.addon_prefs()
        if prefs is not None:
            lay.prop(prefs, "preview_quality")
            lay.prop(prefs, "use_gpu")
        lay.separator()
        lay.operator("colorgd.rebuild_layout", icon="WORKSPACE")
        lay.operator("colorgd.open_preferences", icon="PREFERENCES")
        lay.operator("colorgd.open_manual", icon="HELP")
        lay.operator("colorgd.toggle_studio", text="Exit ColorGD Studio (F10)", icon="QUIT")


class COLORGD_MT_media_context(Menu):
    bl_label = "Clip"

    def draw(self, context):
        lay = self.layout
        item = runtime.active_item(context)
        if item is None:
            return
        lay.prop_menu_enum(item, "input_space", text="Input Color Space")
        lay.separator()
        lay.operator("colorgd.copy_grade", icon="COPYDOWN")
        lay.operator("colorgd.paste_grade", icon="PASTEDOWN")
        lay.operator("colorgd.reset_grade", icon="LOOP_BACK")
        lay.separator()
        lay.operator("colorgd.media_replace", icon="FILE_REFRESH")
        lay.operator("colorgd.media_reveal", icon="FILEBROWSER")
        lay.operator("colorgd.media_move", text="Move Up", icon="TRIA_UP").direction = -1
        lay.operator("colorgd.media_move", text="Move Down", icon="TRIA_DOWN").direction = 1
        lay.separator()
        lay.operator("colorgd.media_remove", icon="TRASH")


TOP_MENUS = (COLORGD_MT_media, COLORGD_MT_presets, COLORGD_MT_primaries, COLORGD_MT_curves, COLORGD_MT_mixer,
             COLORGD_MT_qualifier, COLORGD_MT_effects, COLORGD_MT_scopes, COLORGD_MT_export, COLORGD_MT_settings)
for _m in TOP_MENUS:
    _m.bl_idname = "COLORGD_MT_top_" + _m.__name__.split("_MT_")[1]


def topbar_draw(self, context):
    if not runtime.is_studio_window(context.window):
        return
    lay = self.layout
    lay.separator()
    for m in TOP_MENUS:
        lay.menu(m.bl_idname)


CLASSES = TOP_MENUS + (COLORGD_MT_auto_modes, COLORGD_MT_media_context)


def register():
    global _orig_header_draw
    for c in CLASSES:
        bpy.utils.register_class(c)
    if _orig_header_draw is None:
        _orig_header_draw = bpy.types.IMAGE_HT_header.draw
        bpy.types.IMAGE_HT_header.draw = _header_draw
    bpy.types.TOPBAR_MT_editor_menus.append(topbar_draw)


def unregister():
    global _orig_header_draw
    bpy.types.TOPBAR_MT_editor_menus.remove(topbar_draw)
    if _orig_header_draw is not None:
        bpy.types.IMAGE_HT_header.draw = _orig_header_draw
        _orig_header_draw = None
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
