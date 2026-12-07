# SPDX-License-Identifier: GPL-3.0-or-later
"""ColorGD - Professional Color Grading Studio for Blender.

Press F10 (re-mappable) to open the ColorGD Studio workspace.
The package's ``core`` modules are pure Python + numpy and import without
Blender (used by the test-suite); everything touching ``bpy`` is imported in
:func:`register`.
"""

bl_info = {
    "name": "ColorGD - Professional Color Grading Studio",
    "author": "ColorGD",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "F10 / F3 'ColorGD Studio' / Top bar menus in the studio",
    "description": "Colour grading studio for images, videos and Blender renders",
    "category": "Render",
    "doc_url": "https://github.com/180LVL/ColorGD-Blender-Extension/blob/main/colorgd/docs/USER_MANUAL.md",
    "tracker_url": "https://github.com/180LVL/ColorGD-Blender-Extension/issues",
    "support": "COMMUNITY",
}

_registered = []
_modules = None


def _load_post(*_args):
    from . import grading, runtime
    runtime.stop_playback()
    runtime.event_loops.clear()
    runtime.drag = None
    runtime.eyedropper = None
    runtime.hitmaps.clear()
    runtime.area_state.clear()
    if runtime._media is not None:
        runtime._media.close_all()
    if runtime._engine is not None:
        runtime._engine.set_source(None, None)
    runtime.scope_cache.update(key=None, data=None, tex=None)
    runtime.thumb_np.clear()
    runtime.thumb_tex.clear()
    grading.clear_cache()


def register():
    import bpy
    from bpy.app.handlers import persistent

    from .utils import compatibility
    msg = compatibility.version_message()
    if msg:
        raise RuntimeError(msg)

    from . import i18n, preferences, props, runtime
    from .integration import file_handler, keymap, render_hook
    from .operators import classes as op_classes
    from .ui import dispatcher, headers, panels, studio_events
    from .utils import logging as lg

    lg.configure(None)
    props.register()
    for cls in list(preferences.CLASSES) + op_classes() + list(studio_events.CLASSES) + list(panels.CLASSES) + \
            list(file_handler.CLASSES):
        bpy.utils.register_class(cls)
        _registered.append(cls)
    headers.register()
    dispatcher.register()
    keymap.register()
    render_hook.register()
    i18n.register(__package__)
    global _load_post_handler
    _load_post_handler = persistent(_load_post)
    bpy.app.handlers.load_post.append(_load_post_handler)

    prefs = runtime.addon_prefs()
    try:
        lg.configure(runtime.config_dir())
    except Exception:  # noqa: BLE001 - logging to file is optional
        pass
    if prefs is not None:
        from .media import ffmpeg_tools as ff
        from .media.frame_cache import GLOBAL_CACHE
        if prefs.ffmpeg_dir:
            ff.set_custom_dir(bpy.path.abspath(prefs.ffmpeg_dir))
        GLOBAL_CACHE.set_budget(prefs.cache_mb)
    runtime.addon_enabled = True
    runtime.start_timers()


_load_post_handler = None


def unregister():
    import bpy

    from . import i18n, props, runtime
    from .integration import keymap, render_hook
    from .ui import dispatcher, headers
    from .utils import logging as lg

    runtime.shutdown()
    global _load_post_handler
    if _load_post_handler is not None and _load_post_handler in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_load_post_handler)
    _load_post_handler = None
    i18n.unregister(__package__)
    render_hook.unregister()
    keymap.unregister()
    dispatcher.unregister()
    headers.unregister()
    for cls in reversed(_registered):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    _registered.clear()
    props.unregister()
    lg.shutdown()
