"""Creation of the 'ColorGD Studio' workspace and the F10 toggle.

The workspace is a duplicate of the user's current workspace whose screen is
re-split into six Image Editor areas.  Each area is tagged with a role
(viewer, media, timeline, wheels, curves, scopes); the add-on draws the studio
UI into them.  Nothing in the user's other workspaces is changed.
"""
from __future__ import annotations

import bpy

from .. import runtime
from ..utils.logging import get_logger

log = get_logger(__name__)

LAYOUT_VERSION = 1


def studio_workspace():
    return bpy.data.workspaces.get(runtime.WORKSPACE_NAME)


def layout_ok(screen) -> bool:
    roles = {runtime.area_role(a) for a in screen.areas}
    return {"VIEWER", "MEDIA", "TIMELINE", "WHEELS", "CURVES", "SCOPES"} <= roles


def _override(window, area):
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    return dict(window=window, screen=window.screen, area=area, region=region)


def _split(window, area, direction: str, factor: float) -> None:
    """Split ``area`` (geometry is updated by Blender on the next event-loop tick)."""
    with bpy.context.temp_override(**_override(window, area)):
        bpy.ops.screen.area_split(direction=direction, factor=factor)


def _setup(area, role: str):
    area.type = "IMAGE_EDITOR"
    sp = area.spaces.active
    try:
        sp.mode = "VIEW"
    except (TypeError, AttributeError):
        pass
    sp.image = None
    runtime.set_area_role(area, role)
    for attr, val in (("show_region_toolbar", False), ("show_region_tool_header", False),
                      ("show_region_ui", role == "VIEWER"), ("show_region_header", role != "TIMELINE")):
        try:
            setattr(sp, attr, val)
        except AttributeError:
            pass
    try:
        sp.show_gizmo = False
    except AttributeError:
        pass
    if role == "VIEWER":
        for reg in area.regions:
            if reg.type == "UI":
                try:
                    reg.active_panel_category = "Grade"
                except (AttributeError, TypeError):
                    pass


def _layout_steps(window):
    """Generator: one screen operation per event-loop tick (Blender updates area
    geometry only between ticks)."""
    screen = window.screen
    for a in screen.areas:  # clear old tags so a rebuild starts clean
        if runtime.area_role(a):
            a.spaces.active.cursor_location = (0.0, 0.0)
    guard = 0
    while len(screen.areas) > 1 and guard < 40:
        guard += 1
        victim = min(screen.areas, key=lambda a: a.width * a.height)
        with bpy.context.temp_override(**_override(window, victim)):
            bpy.ops.screen.area_close()
        yield
    main = screen.areas[0]
    main.type = "IMAGE_EDITOR"
    yield
    # bottom grading row (37 %) | top
    _split(window, screen.areas[0], "HORIZONTAL", 0.37)
    yield
    top = max(screen.areas, key=lambda a: a.y)
    bottom = min(screen.areas, key=lambda a: a.y)
    runtime.set_area_role(bottom, "WHEELS")
    # timeline strip under the viewer
    _split(window, top, "HORIZONTAL", min(0.3, max(0.05, 58.0 / max(1, top.height))))
    yield
    upper = max(screen.areas, key=lambda a: a.y)
    timeline = sorted(screen.areas, key=lambda a: a.y)[1]
    runtime.set_area_role(timeline, "TIMELINE")
    # media column | viewer
    _split(window, upper, "VERTICAL", 0.18)
    yield
    row_top = sorted([a for a in screen.areas if a.y == max(b.y for b in screen.areas)], key=lambda a: a.x)
    runtime.set_area_role(row_top[0], "MEDIA")
    runtime.set_area_role(row_top[-1], "VIEWER")
    bottom = next(a for a in screen.areas if runtime.area_role(a) == "WHEELS")
    _split(window, bottom, "VERTICAL", 0.47)
    yield
    low = sorted([a for a in screen.areas if a.y == min(b.y for b in screen.areas)], key=lambda a: a.x)
    runtime.set_area_role(low[0], "WHEELS")
    _split(window, low[-1], "VERTICAL", 0.56)
    yield
    low = sorted([a for a in screen.areas if a.y == min(b.y for b in screen.areas)], key=lambda a: a.x)
    roles = {}
    for a in screen.areas:
        r = runtime.area_role(a)
        if r in ("VIEWER", "MEDIA", "TIMELINE"):
            roles[r] = a
    roles["WHEELS"], roles["CURVES"], roles["SCOPES"] = low[0], low[1], low[2]
    for role, a in roles.items():
        _setup(a, role)
    yield
    # The sidebar only knows its tab list after it has drawn once: select the
    # ColorGD "Grade" tab on the following ticks instead of the native "Tool" tab.
    for _ in range(3):
        yield
        _select_inspector_tab(screen, "Grade")


def _select_inspector_tab(screen, tab):
    for area in screen.areas:
        if runtime.area_role(area) != "VIEWER":
            continue
        for reg in area.regions:
            if reg.type == "UI":
                try:
                    if reg.active_panel_category != tab:
                        reg.active_panel_category = tab
                        area.tag_redraw()
                except (AttributeError, TypeError):
                    pass


def _deferred_build(window_ptr):
    state = {"gen": None, "wait": 0}

    def run():
        wm = bpy.context.window_manager
        win = next((w for w in wm.windows if w.as_pointer() == window_ptr), None)
        if win is None:
            return None
        if state["gen"] is None and not runtime.is_studio_window(win):
            state["wait"] += 1  # workspace switch is applied by Blender on a later tick
            return 0.05 if state["wait"] < 60 else None
        try:
            if state["gen"] is None:
                state["gen"] = _layout_steps(win)
            next(state["gen"])
            return 0.02
        except StopIteration:
            ok = layout_ok(win.screen)
            log.info("studio layout built: %s", ok)
            runtime.notify("ColorGD Studio ready" if ok else
                           "Studio layout incomplete - use Settings > Rebuild Studio Layout",
                           "SUCCESS" if ok else "WARNING")
            runtime.request_redraw()
        except Exception as exc:  # noqa: BLE001
            log.exception("layout build failed")
            runtime.notify("Could not build the studio layout: %s" % exc, "ERROR")
        return None
    return run


def build_layout(window) -> None:
    """Start the (asynchronous) layout build for ``window``."""
    bpy.app.timers.register(_deferred_build(window.as_pointer()), first_interval=0.05)


def enter(context) -> str:
    win = context.window
    cur = win.workspace
    if cur.name != runtime.WORKSPACE_NAME:
        runtime.previous_workspace[str(win.as_pointer())] = cur.name
    ws = studio_workspace()
    if ws is None:
        before = {w.as_pointer() for w in bpy.data.workspaces}
        with context.temp_override(window=win, workspace=cur):
            bpy.ops.workspace.duplicate()
        created = [w for w in bpy.data.workspaces if w.as_pointer() not in before]
        if not created:
            raise RuntimeError("Could not create the studio workspace")
        ws = created[0]
        ws.name = runtime.WORKSPACE_NAME
        try:
            ws.use_pin_scene = False
        except AttributeError:
            pass
        win.workspace = ws
        build_layout(win)
        return "Creating ColorGD Studio…"
    win.workspace = ws
    # repair a damaged layout (e.g. user closed areas)
    def check():
        w = next((w for w in bpy.context.window_manager.windows if w.as_pointer() == ptr), None)
        if w is not None and runtime.is_studio_window(w) and not layout_ok(w.screen):
            build_layout(w)
        return None
    ptr = win.as_pointer()
    bpy.app.timers.register(check, first_interval=0.1)
    return "ColorGD Studio"


def leave(context) -> str:
    win = context.window
    name = runtime.previous_workspace.get(str(win.as_pointer()), "")
    target = bpy.data.workspaces.get(name) if name else None
    if target is None or target.name == runtime.WORKSPACE_NAME:
        target = bpy.data.workspaces.get("Layout") or next(
            (w for w in bpy.data.workspaces if w.name != runtime.WORKSPACE_NAME), None)
    if target is None:
        return "No other workspace"
    runtime.stop_playback()
    runtime.eyedropper = None
    win.workspace = target
    return "Back to %s" % target.name


def toggle(context) -> str:
    if runtime.is_studio_window(context.window):
        return leave(context)
    return enter(context)


def rebuild(context) -> None:
    if not runtime.is_studio_window(context.window):
        enter(context)
        return
    build_layout(context.window)
