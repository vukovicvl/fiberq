#!/usr/bin/env python3
"""The WP4 benchmark scenarios: one closure per user action being measured.

Each factory takes the run context, does the setup *outside* the timed region
and returns the callable that is timed. The callable asserts its own
post-condition and returns the facts the result digest is taken over, so a run
that silently did less work fails instead of looking faster.

Keys starting with ``_`` in the returned facts are reported but left out of the
digest: they describe *how* the work happened, which an optimisation is allowed
to change.

Dev tooling. Never shipped: the plugin zip holds committed ``fiberq/`` files only.
"""
import os
import random
import time

from qgis.core import (Qgis, QgsFeature, QgsFeatureRequest, QgsGeometry, QgsPointXY,
                       QgsProject, QgsVectorLayer)

from bench_support import (centre_canvas, first_name, layer_by_name, point_of,
                           polyline)

#: Nine mouse positions around a route vertex, in metres, used by every
#: placement row. Four of them are within 3.6 m of the vertex, inside every
#: placement tool's snap tolerance at 0.5 m/px, and five are 30 to 50 m away,
#: where a tool can still find a span or another feature in reach, so one call
#: exercises both branches. Divide a reported median by ``events`` for the
#: per-move cost the plan's section 1.2 table quotes.
SNAP_OFFSETS = [(dx, dy) for dx in (-3.0, 0.0, 40.0) for dy in (-2.0, 0.0, 30.0)]

#: Candidate names for the layers the scenarios need, newest canonical name
#: first. The old Serbian names are listed because the generator can emit them
#: with --legacy-names, and a scenario that quietly skipped on an old project
#: would hide the very paths WP4-FU-2 is about.
LAYER_ALIASES = {
    "route": ("Route", "Trasa"),
    "poles": ("Poles", "Stubovi"),
    "manholes": ("Manholes", "OKNA"),
    "joint_closures": ("Joint Closures", "Nastavci"),
    "underground": ("Underground cables", "Kablovi_podzemni"),
    "aerial": ("Aerial cables", "Kablovi_vazdusni"),
    "slack": ("Optical slack", "Optical slacks", "Rezerva"),
}

REGISTRY = {}


class Scenario:
    """One measurable user action."""

    def __init__(self, name, factory, pf=None, control=False, mutating=False,
                 post="", needs=()):
        self.name = name
        self.factory = factory
        self.pf = pf
        self.control = control
        self.mutating = mutating
        self.post = post
        self.needs = tuple(needs)

    def describe(self):
        return {"scenario": self.name, "pf": self.pf, "control": self.control,
                "mutating": self.mutating, "post_condition": self.post,
                "needs": list(self.needs)}

    def missing_layers(self):
        """The roles this scenario needs that the loaded project has no layer for."""
        return [role for role in self.needs if first_name(*LAYER_ALIASES[role]) is None]


def scenario(name, **kwargs):
    """Register a scenario factory under ``name``."""
    def register(factory):
        for role in kwargs.get("needs", ()):
            if role not in LAYER_ALIASES:
                raise KeyError("unknown layer role %r" % role)
        REGISTRY[name] = Scenario(name, factory, **kwargs)
        return factory
    return register


def role(name):
    """The project layer for a role, by whichever alias the dataset used."""
    return layer_by_name(first_name(*LAYER_ALIASES[name]).name())


def cable_layers():
    """Underground then aerial, whichever of the two the project has."""
    out = []
    for key in ("underground", "aerial"):
        found = first_name(*LAYER_ALIASES[key])
        if found is not None:
            out.append(found)
    return out


def sorted_fids(layer):
    """Feature ids in a stable order; provider order is not guaranteed."""
    return sorted(int(f.id()) for f in layer.getFeatures())


def clear_selections():
    for layer in QgsProject.instance().mapLayers().values():
        if hasattr(layer, "removeSelection"):
            layer.removeSelection()


def a_route_vertex():
    """A deterministic mid vertex of the lowest-fid route feature."""
    route = role("route")
    first = min(sorted_fids(route))
    line = polyline(route.getFeature(first))
    if len(line) < 3:
        raise SystemExit("route %d has %d vertices, expected a 3-vertex route"
                         % (first, len(line)))
    return QgsPointXY(line[1])


def move_events(canvas, origin):
    """One ``QgsMapMouseEvent`` per SNAP_OFFSETS entry, built up front."""
    from qgis.gui import QgsMapMouseEvent
    from qgis.PyQt.QtCore import QEvent, QPoint, Qt
    transform = canvas.getCoordinateTransform()
    events = []
    for dx, dy in SNAP_OFFSETS:
        device = transform.transform(QgsPointXY(origin.x() + dx, origin.y() + dy))
        events.append(QgsMapMouseEvent(
            canvas, QEvent.Type.MouseMove,
            QPoint(int(round(device.x())), int(round(device.y()))),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier))
    return events


def release_event(canvas, point):
    """A left-button release at a map point."""
    from qgis.gui import QgsMapMouseEvent
    from qgis.PyQt.QtCore import QEvent, QPoint, Qt
    device = canvas.getCoordinateTransform().transform(QgsPointXY(point))
    return QgsMapMouseEvent(
        canvas, QEvent.Type.MouseButtonRelease,
        QPoint(int(round(device.x())), int(round(device.y()))),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier)


def _noop(*args, **kwargs):
    """Replacement for a retired dialog's rebuild scheduler."""


def close_dialogs(ctx):
    """Close and retire the dialogs a repetition opened. Outside the timed region.

    The schematic view connects project signals to lambdas capturing ``self``
    (``schematic_dialog.py:898-899``), which PyQt cannot auto-disconnect on
    destruction, so every dialog an extra repetition leaves behind keeps
    scheduling rebuilds on the next commit. Measured before this was added:
    the seven ``edit_after_schematic`` repetitions climbed 0.770 -> 0.901 s,
    monotonically. That is the harness accumulating, not the code being slow --
    a user has one view open, not nine. Neutralising the scheduler on a retired
    dialog leaves the cold call, which is the one that must behave exactly like
    v1.5.0, completely untouched.
    """
    while ctx["keep"]:
        held = ctx["keep"].pop()
        if hasattr(held, "_schedule_rebuild"):
            held._schedule_rebuild = _noop
        if hasattr(held, "close"):
            held.close()
        if hasattr(held, "deleteLater"):
            held.deleteLater()
    ctx["app"].processEvents()


# --- PF-1: optical schematic view -----------------------------------------
@scenario("schematic_open", pf="PF-1", needs=("underground",),
          post="the scene is rebuilt and holds at least one item")
def sc_schematic_open(ctx):
    from fiberq.dialogs.schematic_dialog import OpticalSchematicDialog
    plugin = ctx["plugin"]
    open_dialogs = ctx["keep"]

    def run():
        dialog = OpticalSchematicDialog(plugin)
        items = len(dialog.scene.items())
        open_dialogs.append(dialog)
        assert items > 0, "the schematic scene came out empty"
        return {"scene_items": items}

    return run, lambda: close_dialogs(ctx)


@scenario("edit_after_schematic", pf="PF-1", mutating=True, needs=("underground",),
          post="the attribute change commits; a hidden rebuild is reported, not required")
def sc_edit_after_schematic(ctx):
    """One attribute edit after the view has been opened and closed once.

    On v1.5.0 every commit anywhere rebuilds the schematic even though it is
    hidden. PF-1 stops that, so ``_rebuild_scheduled`` is a fact in the result,
    never an assertion: asserting it would make the fixed code fail.
    """
    from fiberq.dialogs.schematic_dialog import OpticalSchematicDialog
    plugin = ctx["plugin"]
    dialog = OpticalSchematicDialog(plugin)
    dialog.show()
    ctx["app"].processEvents()
    dialog.close()
    ctx["app"].processEvents()
    ctx["keep"].append(dialog)

    layer = cable_layers()[0]
    field = next((n for n in ("opis", "naziv", "oznaka") if n in layer.fields().names()),
                 None)
    if field is None:
        raise SystemExit("no text field to edit on %r" % layer.name())
    fid = min(sorted_fids(layer))
    index = layer.fields().indexFromName(field)

    def run():
        dialog._rebuild_pending = False
        assert layer.startEditing()
        assert layer.changeAttributeValue(fid, index, "bench-edit")
        assert layer.commitChanges(), layer.commitErrors()
        scheduled = bool(getattr(dialog, "_rebuild_pending", False))
        dialog._do_rebuild_if_needed()
        assert layer.getFeature(fid)[field] == "bench-edit"
        return {"edited_field": field, "edited_fid": fid,
                "_rebuild_scheduled_while_hidden": scheduled,
                "_scene_items": len(dialog.scene.items())}

    return run, lambda: close_dialogs(ctx)


# --- PF-2: latent elements -------------------------------------------------
@scenario("latent_open", pf="PF-2", needs=("underground",),
          post="one table row per cable in the project")
def sc_latent_open(ctx):
    from fiberq.dialogs.latent_dialog import LatentElementsDialog
    plugin = ctx["plugin"]
    expected = len(plugin.list_all_cables())
    open_dialogs = ctx["keep"]

    def enabled(dialog, row):
        """Is the row's Edit button live? That is the per-cable candidate scan."""
        button = dialog.tbl.cellWidget(row, 5)
        return button is not None and button.isEnabled()

    def run():
        dialog = LatentElementsDialog(plugin)
        rows = dialog.tbl.rowCount()
        open_dialogs.append(dialog)
        assert rows == expected, (rows, expected)
        return {"rows": rows,
                "editable": sum(1 for r in range(rows) if enabled(dialog, r))}

    return run, lambda: close_dialogs(ctx)


# --- PF-3: route correction ------------------------------------------------
@scenario("route_correction", pf="PF-3", needs=("route", "poles"),
          post="the same finding count every time, and the dialog is built when there is a finding")
def sc_route_correction(ctx):
    # Q21 (v1.6.0 QA): an end on an element, a joint closure or another
    # route's vertex is no longer a finding. All 86 findings the XS city had
    # were such ends, so XS now answers "No errors found!" and builds no
    # dialog; S, M and L keep 4, 3 and 4 findings, and so still build it.
    plugin = ctx["plugin"]

    def run():
        plugin.check_consistency()
        findings = len(plugin.popravljive_greske)
        return {"findings": findings,
                "messages": [kind for kind, _ in ctx["iface"].messageBar().log[-1:]]}
    return run


# --- PF-4: slack -----------------------------------------------------------
@scenario("slack_generate", pf="PF-4", mutating=True,
          needs=("underground", "slack"),
          post="two terminal slacks per selected cable")
def sc_slack_generate(ctx):
    plugin = ctx["plugin"]
    cables = cable_layers()[0]
    fids = sorted_fids(cables)[:int(ctx["k"])]
    if not fids:
        raise SystemExit("no cables to generate slack for")
    slack = role("slack")
    start = polyline(cables.getFeature(fids[0]))[0]
    centre_canvas(ctx["iface"], start.x(), start.y())
    clear_selections()
    # Selecting the cables is the click before the one being measured, so it
    # happens here -- as it already did for lay_cable. The row is mutating, so
    # this factory runs again before every repetition and the selection is
    # always fresh.
    cables.selectByIds(fids)
    before = slack.featureCount()

    def run():
        plugin.generate_terminal_slack_for_selected()
        after_count = slack.featureCount()
        assert after_count == before + 2 * len(fids), (before, after_count, len(fids))
        return {"k": len(fids), "slacks_added": after_count - before}
    return run


@scenario("slack_click", pf="PF-4", mutating=True, needs=("underground", "slack"),
          post="one slack feature per click")
def sc_slack_click(ctx):
    from fiberq.tools.slack_tool import SlackPlaceTool
    cables = cable_layers()[0]
    slack = role("slack")
    fid = min(sorted_fids(cables))
    end = polyline(cables.getFeature(fid))[-1]
    canvas = centre_canvas(ctx["iface"], end.x(), end.y())
    tool = SlackPlaceTool(ctx["iface"], ctx["plugin"], {"tip": "Terminal", "duzina_m": 20})
    event = release_event(canvas, end)

    def run():
        before = slack.featureCount()
        tool.canvasReleaseEvent(event)
        after_count = slack.featureCount()
        assert after_count == before + 1, (before, after_count)
        return {"slacks_added": after_count - before}
    return run


# --- PF-5: placement tools -------------------------------------------------
def _snap_move(ctx, make_tool, snapped):
    """Shared body of the snap_move_* rows: N mouse moves, count the snaps."""
    origin = a_route_vertex()
    canvas = centre_canvas(ctx["iface"], origin.x(), origin.y())
    tool = make_tool(canvas)
    events = move_events(canvas, origin)

    def run():
        hits = 0
        for event in events:
            tool.canvasMoveEvent(event)
            hits += 1 if snapped(tool) else 0
        assert hits > 0, "not one of the %d moves snapped" % len(events)
        return {"events": len(events), "snapped": hits}
    return run


@scenario("snap_move_element", pf="PF-5", needs=("route", "poles"),
          post="at least one of the moves snaps")
def sc_snap_move_element(ctx):
    from fiberq.tools.element_tool import PlaceElementTool
    return _snap_move(ctx, lambda canvas: PlaceElementTool(canvas, "ODF"),
                      lambda tool: tool._last_snap_point is not None)


@scenario("snap_move_point", pf="PF-5", needs=("route", "poles"),
          post="at least one of the moves snaps")
def sc_snap_move_point(ctx):
    from fiberq.tools.point_tool import PointTool
    poles = role("poles")
    return _snap_move(ctx, lambda canvas: PointTool(canvas, poles),
                      lambda tool: tool.snap_marker.isVisible())


@scenario("snap_move_route", pf="PF-5", needs=("route", "poles"),
          post="at least one of the moves snaps")
def sc_snap_move_route(ctx):
    from fiberq.tools.route_tool import ManualRouteTool
    iface = ctx["iface"]
    plugin = ctx["plugin"]
    return _snap_move(ctx, lambda canvas: ManualRouteTool(iface, plugin),
                      lambda tool: tool.snap_rubber.numberOfVertices() > 0)


@scenario("snap_move_pipe", pf="PF-5", needs=("route", "poles"),
          post="at least one of the moves snaps")
def sc_snap_move_pipe(ctx):
    from fiberq.tools.pipe_tool import PipePlaceTool
    iface = ctx["iface"]
    plugin = ctx["plugin"]
    origin = a_route_vertex()

    def make(canvas):
        tool = PipePlaceTool(iface, plugin, "PE", {})
        if not hasattr(tool.snap_marker, "center"):
            raise SystemExit("QgsVertexMarker has no center(): no post-condition")
        return tool

    def snapped(tool):
        centre = tool.snap_marker.center()
        return QgsPointXY(centre).distance(origin) < 0.5
    return _snap_move(ctx, make, snapped)


@scenario("snap_move_breakpoint", pf="PF-5", needs=("route",),
          post="at least one of the moves snaps")
def sc_snap_move_breakpoint(ctx):
    from fiberq.tools.breakpoint_tool import BreakpointTool
    iface = ctx["iface"]
    plugin = ctx["plugin"]
    return _snap_move(ctx, lambda canvas: BreakpointTool(canvas, iface, plugin),
                      lambda tool: tool.snap_info is not None)


@scenario("snap_move_closure", pf="PF-5", needs=("route", "poles"),
          post="at least one of the moves snaps")
def sc_snap_move_closure(ctx):
    """The joint-closure tool, the one placement tool v1.5.0 already rect-filtered.

    Added at release, after the baseline: its v1.5.0 numbers come from the final
    A/B/A run alone. Without it, PF-5's shared box read could have made this tool
    slower than v1.5.0 with no row to show it.
    """
    from fiberq.tools.extension_tool import ExtensionTool

    def snapped(tool):
        # 1.6.0 shows a snap on QGIS's own indicator, 1.5.0 on the tool's marker.
        snapper = getattr(tool, "snapper", None)
        if snapper is not None:
            return snapper.indicator.isVisible()
        return tool.snap_marker.isVisible()
    return _snap_move(ctx, lambda canvas: ExtensionTool(canvas), snapped)


@scenario("manhole_click", pf="PF-5", mutating=True, needs=("route",),
          post="one manhole feature per click")
def sc_manhole_click(ctx):
    from fiberq.tools.manhole_tool import ManholePlaceTool
    plugin = ctx["plugin"]
    origin = a_route_vertex()
    canvas = centre_canvas(ctx["iface"], origin.x(), origin.y())
    layer = plugin._ensure_okna_layer()
    if layer is None:
        raise SystemExit("the plugin could not provide a Manholes layer")
    plugin._manhole_pending_attrs = {"broj_okna": "BENCH-1", "tip_okna": "Standard"}
    tool = ManholePlaceTool(ctx["iface"], plugin)
    event = release_event(canvas, origin)

    def run():
        before = layer.featureCount()
        tool.canvasReleaseEvent(event)
        after_count = layer.featureCount()
        assert after_count == before + 1, (before, after_count)
        return {"manholes_added": after_count - before}
    return run


# --- PF-6: undo record after every add ------------------------------------
def _record_add(ctx, layer, geometry):
    """Add + commit outside the timed region, then time ``record_add`` alone."""
    undo = ctx["plugin"].undo_manager
    if undo is None:
        raise SystemExit("the plugin has no undo manager")
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    assert layer.startEditing()
    assert layer.addFeature(feature)
    assert layer.commitChanges(), layer.commitErrors()
    fid_after_commit = int(feature.id())
    depth_before = len(undo._undo_stack)

    def run():
        undo.record_add(layer, feature)
        assert len(undo._undo_stack) == depth_before + 1
        op = undo._undo_stack[-1]
        found = layer.getFeature(int(op.feature_id)) if op.feature_id is not None else None
        assert found is not None and found.isValid(), op.feature_id
        return {"resolved_fid_is_real": True,
                "_fid_after_commit": fid_after_commit,
                "_scanned_for_fid": fid_after_commit < 0,
                "_features": layer.featureCount()}

    def after():
        while len(undo._undo_stack) > depth_before:
            undo._undo_stack.pop()
    return run, after


@scenario("record_add", pf="PF-6", mutating=True, needs=("poles",),
          post="the undo op resolves to a real committed feature")
def sc_record_add(ctx):
    layer = role("poles")
    origin = a_route_vertex()
    return _record_add(ctx, layer, QgsGeometry.fromPointXY(
        QgsPointXY(origin.x() + 1.0, origin.y() + 1.0)))


@scenario("record_add_memory", pf="PF-6", mutating=True, needs=("poles",),
          post="the undo op resolves to a real committed feature")
def sc_record_add_memory(ctx):
    """The same add on a memory layer, which has no R-tree to fall back on.

    Every layer the plugin creates itself is a memory layer, and none of them
    calls ``createSpatialIndex()`` on v1.5.0, so this row is the one that shows
    what the provider index in PF-5 is worth.
    """
    source = role("poles")
    layer = QgsVectorLayer("Point?crs=EPSG:3857", "bench memory nodes", "memory")
    layer.dataProvider().addAttributes(source.fields().toList())
    layer.updateFields()
    copies = []
    for feature in source.getFeatures():
        clone = QgsFeature(layer.fields())
        clone.setGeometry(feature.geometry())
        clone.setAttributes(feature.attributes())
        copies.append(clone)
    assert layer.dataProvider().addFeatures(copies)[0]
    layer.updateExtents()
    ctx["keep"].append(layer)
    origin = a_route_vertex()
    return _record_add(ctx, layer, QgsGeometry.fromPointXY(
        QgsPointXY(origin.x() + 2.0, origin.y() + 2.0)))


# --- PF-7: lay cable -------------------------------------------------------
@scenario("lay_cable", pf="PF-7", mutating=True,
          needs=("route", "joint_closures", "underground"),
          post="exactly one new cable feature")
def sc_lay_cable(ctx):
    plugin = ctx["plugin"]
    closures = role("joint_closures")
    fids = sorted_fids(closures)
    if len(fids) < 2:
        raise SystemExit("need two joint closures to lay a cable between")
    ends = (fids[0], fids[-1])
    anchor = point_of(closures.getFeature(ends[0]))
    centre_canvas(ctx["iface"], anchor.x(), anchor.y())
    cables = cable_layers()
    clear_selections()
    closures.selectByIds(list(ends))

    def run():
        before = sum(layer.featureCount() for layer in cables)
        plugin.lay_cable()
        after_count = sum(layer.featureCount() for layer in cables)
        assert after_count == before + 1, (before, after_count)
        return {"cables_added": after_count - before, "between": list(ends)}
    return run


@scenario("route_path", pf="PF-7", needs=("route",),
          post="every requested path is found, with the same vertex counts")
def sc_route_path(ctx):
    """Five seeded origin/destination pairs that are known to be connected.

    The pairs are resolved in the factory, so a dataset where the graph happens
    to be split fails during setup instead of quietly measuring five searches
    that all return None in a fraction of the time.
    """
    from fiberq.utils.routing import build_path_across_network
    route = role("route")
    fids = sorted_fids(route)
    rnd = random.Random(7)
    pairs = []
    for _ in range(200):
        if len(pairs) == 5:
            break
        start = polyline(route.getFeature(fids[int(rnd.random() * len(fids))]))
        end = polyline(route.getFeature(fids[int(rnd.random() * len(fids))]))
        if not start or not end:
            continue
        first, last = QgsPointXY(start[0]), QgsPointXY(end[-1])
        if build_path_across_network(route, first, last, 1.0):
            pairs.append((first, last))
    if len(pairs) < 5:
        raise SystemExit("only %d of 200 seeded pairs were connected" % len(pairs))

    def run():
        lengths = []
        for first, last in pairs:
            path = build_path_across_network(route, first, last, 1.0)
            assert path, "no path between two pairs that were connected at setup"
            lengths.append(len(path))
        return {"paths": len(lengths), "vertices": lengths}
    return run


# --- v1.8.0: the commit-time hooks (WP5-FU-2) ------------------------------
#: Poles copied by each paste row: the "100 features" of the identity record
#: halved, enough for the sweep's IN lists and the memory provider's column read.
PASTED = 50


def _module(name):
    """The fiberq module ``name``, or None on a tree that does not have it."""
    import importlib
    import importlib.util
    if importlib.util.find_spec(name) is None:
        return None
    return importlib.import_module(name)


def _slack_manager_of(link_sync, ctx):
    """``{"slack_manager": ...}`` for a cable reference keeping that takes the plugin's slack manager, as initGui
    gives it (v1.8.0's slack totals); ``{}`` for one that takes none."""
    import inspect
    if "slack_manager" not in inspect.signature(link_sync.install).parameters:
        return {}
    plugin = ctx["plugin"]
    return {"slack_manager": lambda: plugin.slack_manager}


def _install_hooks(ctx):
    """The commit-time hooks initGui installs, on whichever tree is measured; the callable that detaches them.

    The worker builds the plugin without ``initGui``, so no other row runs a
    commit-time hook. v1.7.0 has LengthSync alone, connected to the layers'
    own commit signals; v1.8.0 runs the FiberQ ID sweep, the cable reference
    keeping and LengthSync from one commit dispatcher, in that order, the
    keeping with the slack manager of ``ctx``'s plugin where it takes one.
    """
    project = QgsProject.instance()
    length = _module("fiberq.core.length_sync").install(project)
    installed = [length]
    dispatch = _module("fiberq.core.commit_dispatch")
    if dispatch is not None:
        first = []
        identity, links = _module("fiberq.core.identity_sync"), _module("fiberq.core.link_sync")
        if identity is not None:
            first.append(identity.install(project))
        if links is not None:
            first.append(links.install(project, **_slack_manager_of(links, ctx)))
        installed += first
        installed.append(dispatch.install(project, hooks=first + [length]))

    def detach():
        for hook in reversed(installed):
            if hook is not None:
                hook.detach()
    #: What was attached, for the rows that report it: v1.7.0 has LengthSync alone.
    detach.hooks = sorted(type(hook).__name__ for hook in installed if hook is not None)
    return detach


def _paste(source, target, count=PASTED):
    """QGIS's Paste Features of the first ``count`` features of ``source`` into ``target``: their attributes by
    name (never ``fid``), so each copy keeps its source's FiberQ ID, in one edit command. The source IDs."""
    names = [name for name in target.fields().names()
             if name != "fid" and source.fields().indexOf(name) >= 0]
    copies, ids = [], set()
    for fid in sorted_fids(source)[:count]:
        original = source.getFeature(fid)
        copy = QgsFeature(target.fields())
        copy.setGeometry(QgsGeometry(original.geometry()))
        for name in names:
            copy.setAttribute(name, original[name])
        copies.append(copy)
        ids.add(str(original["fiberq_uuid"]))
    assert len(copies) == count, "the dataset has %d features to copy, not %d" % (len(copies), count)
    target.beginEditCommand("Features pasted")
    for copy in copies:
        assert target.addFeature(copy)
    target.endEditCommand()
    return ids, copies


def _committed(layer):
    """The features a plain commit of ``layer`` saves, as its ``committedFeaturesAdded`` lists them."""
    saved = []

    def took(_layer_id, features):
        saved.extend(features)
    layer.committedFeaturesAdded.connect(took)
    return saved, lambda: layer.committedFeaturesAdded.disconnect(took)


def _paste_commit(ctx, target, source=None):
    """Paste ``PASTED`` poles into ``target`` outside the timed region; time the commit of ``target``."""
    if source is None:
        source = role("poles")
    detach = _install_hooks(ctx)
    try:
        assert target.startEditing()
        ids, _copies = _paste(source, target)
        saved, disconnect = _committed(target)
    except BaseException:
        detach()        # a row that cannot be built leaves no hook on the project
        raise

    def run():
        assert target.commitChanges(), target.commitErrors()
        assert len(saved) == PASTED, (len(saved), PASTED)
        kept = sum(1 for feature in saved if str(feature["fiberq_uuid"]) in ids)
        return {"pasted": PASTED, "saved": len(saved),
                # v1.8.0 gives each copy its own FiberQ ID; v1.7.0 kept every copied one.
                "_given_their_own_id": PASTED - kept}

    def after():
        disconnect()
        detach()
    return run, after


def _placed(layer, origin, offset):
    """A new feature of ``layer`` at ``offset`` metres from ``origin``, with a FiberQ ID FiberQ generated."""
    from fiberq.utils.uuid_utils import set_feature_uuid
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(origin.x() + offset, origin.y() + offset)))
    set_feature_uuid(feature)
    return feature


def _place_commit(ctx, other=None):
    """Time the commit of one pole FiberQ placed into an open edit session; ``other`` holds an unsaved add meanwhile."""
    layer = role("poles")
    detach = _install_hooks(ctx)
    try:
        origin = a_route_vertex()
        if other is not None:
            assert other.startEditing() and other.addFeature(_placed(other, origin, 6.0))
        feature = _placed(layer, origin, 3.0)
        placed = str(feature["fiberq_uuid"])
        assert layer.startEditing() and layer.addFeature(feature)
        saved, disconnect = _committed(layer)
    except BaseException:
        if other is not None and other.isEditable():
            other.rollBack()
        detach()        # a row that cannot be built leaves no hook on the project
        raise

    def run():
        assert layer.commitChanges(), layer.commitErrors()
        assert [str(f["fiberq_uuid"]) for f in saved] == [placed], [f.attributes() for f in saved]
        facts = {"saved": len(saved), "kept_its_id": True}
        if other is not None:
            assert other.isEditable() and len(other.editBuffer().addedFeatures()) == 1
            facts["other_unsaved_adds"] = 1
        return facts

    def after():
        disconnect()
        if other is not None and other.isEditable():
            other.rollBack()
        detach()
    return run, after


@scenario("hooked_place_commit", pf="FU-2", mutating=True, needs=("poles",),
          post="the placed pole is saved with the FiberQ ID it was placed with")
def sc_hooked_place_commit(ctx):
    """The commit of one pole that FiberQ placed, with a FiberQ ID it generated, into an open edit session."""
    return _place_commit(ctx)


@scenario("hooked_place_commit_other_open", pf="FU-20.8", mutating=True, needs=("poles", "manholes"),
          post="the placed pole is saved with the FiberQ ID it was placed with; the manhole add stays unsaved")
def sc_hooked_place_commit_other_open(ctx):
    """``hooked_place_commit`` while the Manholes layer holds an unsaved add of its own.

    The FiberQ ID sweep reads the other FiberQ layers through their edit
    buffers, so an edit session open elsewhere is on the path being timed.
    """
    return _place_commit(ctx, other=role("manholes"))


@scenario("hooked_paste_commit", pf="FU-2", mutating=True, needs=("poles",),
          post="the pasted poles are all saved")
def sc_hooked_paste_commit(ctx):
    """The commit of 50 poles pasted into their own GeoPackage layer, each with its source's FiberQ ID."""
    layer = role("poles")
    return _paste_commit(ctx, layer)


@scenario("hooked_paste_commit_memory", pf="FU-2", mutating=True, needs=("poles",),
          post="the pasted poles are all saved")
def sc_hooked_paste_commit_memory(ctx):
    """The same paste into a memory layer of poles (a layer FiberQ made this session), read by its column.

    The layer is a copy of the poles under their pre-1.0 name, which is a
    FiberQ layer name; the copies are pasted from it into it.
    """
    source = role("poles")
    layer = QgsVectorLayer("Point?crs=%s" % source.crs().authid(), "Stubovi", "memory")
    layer.dataProvider().addAttributes([field for field in source.fields().toList() if field.name() != "fid"])
    layer.updateFields()
    copies = []
    for feature in source.getFeatures():
        clone = QgsFeature(layer.fields())
        clone.setGeometry(feature.geometry())
        for name in layer.fields().names():
            clone.setAttribute(name, feature[name])
        copies.append(clone)
    assert layer.dataProvider().addFeatures(copies)[0]
    QgsProject.instance().addMapLayer(layer)
    return _paste_commit(ctx, layer, source=layer)


@scenario("hooked_paste_commit_cross_layer", pf="FU-2", mutating=True, needs=("poles", "manholes"),
          post="the pasted poles are all saved")
def sc_hooked_paste_commit_cross_layer(ctx):
    """The same 50 poles pasted into the Manholes layer of the same GeoPackage."""
    return _paste_commit(ctx, role("manholes"))


@scenario("hooked_paste_commit_auto_keep", pf="FU-2", mutating=True, needs=("poles",),
          post="the pasted poles are all saved and the layer stays editable")
def sc_hooked_paste_commit_auto_keep(ctx):
    """The paste of 50 poles into their own layer in "Automatic transaction groups", saved keeping editing.

    The whole GeoPackage is one group, so the save starts every layer's
    commit; in v1.8.0 the sweep runs once, from the slot of the layer saved,
    for every FiberQ layer of the group.
    """
    project = QgsProject.instance()
    if hasattr(project, "setTransactionMode"):
        assert project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
    layer = role("poles")
    detach = _install_hooks(ctx)
    try:
        assert layer.startEditing()
        ids, copies = _paste(role("poles"), layer)
        fids = [copy.id() for copy in copies]
        assert all(fid >= 0 for fid in fids), "not saved through the group's transaction"
    except BaseException:
        detach()        # a row that cannot be built leaves no hook on the project
        raise

    def run():
        assert layer.commitChanges(False), layer.commitErrors()
        assert layer.isEditable()
        saved = list(layer.getFeatures(QgsFeatureRequest().setFilterFids(fids)))
        assert len(saved) == PASTED, (len(saved), PASTED)
        kept = sum(1 for feature in saved if str(feature["fiberq_uuid"]) in ids)
        return {"pasted": PASTED, "saved": len(saved), "_given_their_own_id": PASTED - kept}

    def after():
        detach()
        for other in project.mapLayers().values():
            if getattr(other, "isEditable", lambda: False)():
                other.rollBack()
        if hasattr(project, "setTransactionMode"):
            project.setTransactionMode(Qgis.TransactionMode.Disabled)
        else:
            project.setAutoTransaction(False)
    return run, after


# --- v1.8.0: the user paths above with the commit-time hooks attached ------
#: Cables of the automatic-group Generate row: 40 commits on the XS city, each
#: one running every hook for every layer of the group. Fewer when the run's
#: ``--k`` is lower (the smoke run's 2).
AUTO_K = 10


def _hooked(ctx, factory, ctx_k=None):
    """``factory``'s row with the commit-time hooks initGui installs, which no other tool row runs.

    The hooks are attached before the row's own setup and detached in
    ``after()``, or at once when the setup raises (a factory raises SystemExit
    on a dataset that cannot support its row). Which hooks ran is reported
    under ``_hooks``, left out of the digest: v1.7.0 runs LengthSync alone,
    v1.8.0 the FiberQ ID sweep, the cable reference keeping and LengthSync
    from one commit dispatcher.
    """
    detach = _install_hooks(ctx)
    if ctx_k is not None:
        ctx = dict(ctx, k=ctx_k)
    try:
        built = factory(ctx)
    except BaseException:
        detach()
        raise
    run, after = built if isinstance(built, tuple) else (built, None)

    def hooked_run():
        facts = run()
        facts["_hooks"] = detach.hooks
        return facts

    def both():
        try:
            if after is not None:
                after()
        finally:
            detach()
    return hooked_run, both


@scenario("hooked_manhole_click", pf="FU-2", mutating=True, needs=("route",),
          post="one manhole feature per click")
def sc_hooked_manhole_click(ctx):
    """``manhole_click`` with the hooks attached: the placement's own commit runs them."""
    return _hooked(ctx, sc_manhole_click)


@scenario("hooked_slack_click", pf="FU-2", mutating=True, needs=("underground", "slack"),
          post="one slack feature per click")
def sc_hooked_slack_click(ctx):
    """``slack_click`` with the hooks attached: the slack's commit and its cable's re-total run them."""
    return _hooked(ctx, sc_slack_click)


@scenario("hooked_lay_cable", pf="FU-2", mutating=True,
          needs=("route", "joint_closures", "underground"),
          post="exactly one new cable feature")
def sc_hooked_lay_cable(ctx):
    """``lay_cable`` with the hooks attached: the new cable's commit runs them."""
    return _hooked(ctx, sc_lay_cable)


@scenario("hooked_slack_generate", pf="FU-2", mutating=True, needs=("underground", "slack"),
          post="two terminal slacks per selected cable")
def sc_hooked_slack_generate(ctx):
    """``slack_generate`` with the hooks attached, for the run's ``--k`` cables (50 by default)."""
    return _hooked(ctx, sc_slack_generate)


@scenario("hooked_slack_generate_auto", pf="FU-2", mutating=True, needs=("underground", "slack"),
          post="two terminal slacks per selected cable")
def sc_hooked_slack_generate_auto(ctx):
    """``slack_generate`` for ``AUTO_K`` cables in "Automatic transaction groups", with the hooks attached.

    The whole GeoPackage is one group, so every commit of the tool runs the
    dispatcher's slot of every layer of the group, and v1.8.0 sweeps every
    FiberQ layer of the group from the slot of the layer saved.
    """
    project = QgsProject.instance()
    if hasattr(project, "setTransactionMode"):
        assert project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
    run, after = _hooked(ctx, sc_slack_generate, ctx_k=min(int(ctx["k"]), AUTO_K))

    def back_to_plain():
        try:
            after()
        finally:
            for other in project.mapLayers().values():
                if getattr(other, "isEditable", lambda: False)():
                    other.rollBack()
            if hasattr(project, "setTransactionMode"):
                project.setTransactionMode(Qgis.TransactionMode.Disabled)
            else:
                project.setAutoTransaction(False)
    return run, back_to_plain


def _slack_delete_commit(ctx, count):
    """Delete ``count`` slack loops with QGIS, each on a cable of its own, outside the timed region; time the commit
    of the slack layer, with the hooks initGui installs."""
    from fiberq.core.interchange_fields import cable_link_fields
    project = QgsProject.instance()
    slack = role("slack")
    detach = _install_hooks(ctx)
    commits = []
    watched = []
    try:
        layer_id, fid = cable_link_fields(slack.fields().names())
        assert layer_id, "the slack layer has no cable reference columns"
        picked, cables = [], set()
        for loop_fid in sorted_fids(slack):
            loop = slack.getFeature(loop_fid)
            cable = (str(loop[layer_id]), loop[fid])
            if cable in cables or project.mapLayer(cable[0]) is None:
                continue
            cables.add(cable)
            picked.append(loop_fid)
            if len(picked) == count:
                break
        if len(picked) < count:
            raise SystemExit("the dataset has %d slack loops on cables of their own, not %d" % (len(picked), count))
        for cable_layer in {project.mapLayer(cable_layer_id) for cable_layer_id, _fid in cables}:
            def committed(*_signal_extras):
                commits.append(1)
            cable_layer.afterCommitChanges.connect(committed)
            watched.append((cable_layer, committed))
        before = slack.featureCount()
        assert slack.startEditing()
        slack.beginEditCommand("Features deleted")
        assert slack.deleteFeatures(picked)
        slack.endEditCommand()
    except BaseException:
        if slack.isEditable():
            slack.rollBack()
        for cable_layer, committed in watched:
            cable_layer.afterCommitChanges.disconnect(committed)
        detach()        # a row that cannot be built leaves no hook on the project
        raise

    def run():
        assert slack.commitChanges(), slack.commitErrors()
        left = slack.featureCount()
        assert left == before - len(picked), (before, left, len(picked))
        # v1.8.0 re-totals the cables in one commit of their layer; v1.7.0 writes none.
        return {"deleted": len(picked), "loops_left": left, "_cable_commits": len(commits), "_hooks": detach.hooks}

    def after():
        try:
            for cable_layer, committed in watched:
                cable_layer.afterCommitChanges.disconnect(committed)
        finally:
            detach()
    return run, after


@scenario("hooked_slack_delete_commit", pf="FU-18", mutating=True, needs=("underground", "slack"),
          post="the deleted slack loop is saved")
def sc_hooked_slack_delete_commit(ctx):
    """The commit of one slack loop deleted with QGIS, with the hooks attached: v1.8.0 re-totals its cable."""
    return _slack_delete_commit(ctx, 1)


@scenario("hooked_slack_delete_commit_k", pf="FU-18", mutating=True, needs=("underground", "slack"),
          post="the deleted slack loops are saved")
def sc_hooked_slack_delete_commit_k(ctx):
    """The same for loops on the run's ``--k`` cables (50 by default), one loop each, deleted with QGIS and saved at
    once: v1.8.0 re-totals the cables in one commit of each cable layer."""
    return _slack_delete_commit(ctx, int(ctx["k"]))


# --- Validate project ---------------------------------------------------------
@scenario("run_validation", needs=("route",),
          post="the same issue and rule-error counts every time")
def sc_run_validation(ctx):
    """Validate project on the whole dataset. A control until v1.8.0, which adds rule D4 here and checks cable
    references by FiberQ ID: a cost of v1.8.0's, measured as any other row."""
    from fiberq.core.validation_manager import run_validation

    def run():
        result = run_validation(project=QgsProject.instance(), plugin_version="bench")
        return {"issues": len(result.issues), "rule_errors": len(result.rule_errors)}
    return run


# --- controls: these must NOT change. They detect noise. ------------------
@scenario("plan_recalculation", control=True, needs=("route",),
          post="the same plan every time; nothing is written")
def sc_plan_recalculation(ctx):
    from fiberq.core.length_manager import plan_recalculation

    def run():
        plan = plan_recalculation(project=QgsProject.instance())
        return {"layers_seen": sorted(plan.layers_seen),
                "changes": len(getattr(plan, "changes", []) or []),
                "failed_layers": list(plan.failed_layers)}
    return run


@scenario("save_gpkg", control=True, mutating=True, needs=("route",),
          post="a non-empty GeoPackage is written")
def sc_save_gpkg(ctx):
    plugin = ctx["plugin"]
    target = ctx["save_path"]
    # Unlinking the previous run's GeoPackage is not part of saving one, so it
    # happens here. The row is mutating, so the factory runs again before every
    # repetition and each timed call starts from no file at all.
    if os.path.exists(target):
        os.remove(target)

    def run():
        plugin.save_all_layers_to_gpkg()
        assert os.path.exists(target), "no file at the patched save path"
        size = os.path.getsize(target)
        assert size > 0, "the saved GeoPackage is empty"
        return {"_bytes": size, "layers": len(QgsProject.instance().mapLayers())}
    return run


def _memory_copy(layer, gap=False):
    """A memory layer of ``layer``'s name, fields and features, and ``{fid: copy's fid}``.

    Without the GeoPackage's own ``fid`` column, as a layer FiberQ makes in
    memory has none: the writer would take it for the fids. With ``gap``, a
    placeholder feature is added first and deleted, so the copy's fids start at
    2 and QGIS's writer numbers every feature after it again.
    """
    from qgis.core import QgsWkbTypes
    uri = "%s?crs=%s" % (QgsWkbTypes.displayString(layer.wkbType()), layer.crs().authid())
    copy = QgsVectorLayer(uri, layer.name(), "memory")
    fields = [field for field in layer.fields() if field.name().lower() != "fid"]
    assert copy.dataProvider().addAttributes(fields)
    copy.updateFields()
    if gap:
        ok, (placeholder,) = copy.dataProvider().addFeatures([QgsFeature(copy.fields())])
        assert ok and copy.dataProvider().deleteFeatures([placeholder.id()])
    originals = sorted(layer.getFeatures(), key=lambda feature: feature.id())
    clones = []
    for feature in originals:
        clone = QgsFeature(copy.fields())
        clone.setGeometry(feature.geometry())
        for field in fields:
            clone.setAttribute(field.name(), feature[field.name()])
        clones.append(clone)
    ok, added = copy.dataProvider().addFeatures(clones)
    assert ok
    copy.updateExtents()
    return copy, {original.id(): clone.id() for original, clone in zip(originals, added)}


@scenario("save_all_memory", pf="FU-20.8", mutating=True, needs=("underground", "slack"),
          post="a non-empty GeoPackage is written, with every layer")
def sc_save_all_memory(ctx):
    """``save_gpkg`` with the cable, slack and fibre break layers as memory layers, each cable layer with a gap.

    The copies are made in the factory, untimed, and take the place of the
    dataset's layers: a gap before the first cable, so the writer numbers every
    cable again, and the loops and breaks naming the copies' cables. v1.8.0
    keeps their cable references through the save (core/cable_links.py), which
    is what this row measures; how many references name the cable they named
    before is reported out of the digest, since v1.7.0 keeps none.
    """
    from fiberq.core.interchange_fields import cable_link_fields
    plugin = ctx["plugin"]
    target = ctx["save_path"]
    if os.path.exists(target):          # as in save_gpkg: not part of the save
        os.remove(target)
    project = QgsProject.instance()
    renumbered, cable_of = {}, {}
    for layer in cable_layers():
        copy, fids = _memory_copy(layer, gap=True)
        uuids = {feature.id(): feature["fiberq_uuid"] for feature in copy.getFeatures()} \
            if copy.fields().indexOf("fiberq_uuid") >= 0 else {}
        renumbered[layer.id()] = (copy, fids)
        project.removeMapLayer(layer.id())
        project.addMapLayer(copy)
        cable_of[copy.id()] = uuids
    expected = []
    for layer in [lyr for lyr in project.mapLayers().values() if lyr.name() in LINK_LAYER_NAMES]:
        layer_id, fid = cable_link_fields(layer.fields().names())
        copy, _fids = _memory_copy(layer)
        if layer_id:
            changes = {}
            for feature in copy.getFeatures():
                moved = renumbered.get(feature[layer_id])
                if moved is None or feature[fid] not in moved[1]:
                    continue
                cable, number = moved[0], moved[1][feature[fid]]
                changes[feature.id()] = {copy.fields().indexOf(layer_id): cable.id(),
                                         copy.fields().indexOf(fid): number}
                expected.append((copy.name(), feature.id(), cable_of[cable.id()].get(number)))
            assert copy.dataProvider().changeAttributeValues(changes)
        project.removeMapLayer(layer.id())
        project.addMapLayer(copy)
    assert expected, "no slack loop or fibre break names a cable"

    def run():
        plugin.save_all_layers_to_gpkg()
        assert os.path.exists(target), "no file at the patched save path"
        size = os.path.getsize(target)
        assert size > 0, "the saved GeoPackage is empty"
        return {"_bytes": size, "layers": len(QgsProject.instance().mapLayers()),
                "_references": len(expected), "_references_kept": _references_kept(expected)}
    return run


def _references_kept(expected):
    """How many of ``expected``'s rows, each (layer name, feature number, the FiberQ ID of the cable it named),
    name after the save a cable that holds that FiberQ ID: each layer found once by its name, and read in one
    request without geometry for all the rows or cables asked of it."""
    from fiberq.core.interchange_fields import cable_link_fields
    rows_of = {}
    for name, row_fid, cable_uuid in expected:
        rows_of.setdefault(name, {})[row_fid] = cable_uuid
    named = {}      # cable layer id -> [(feature number, FiberQ ID)]
    for name, rows in rows_of.items():
        layer = layer_by_name(name)
        layer_id, cable_fid = cable_link_fields(layer.fields().names())
        request = (QgsFeatureRequest().setFilterFids(sorted(rows)).setFlags(QgsFeatureRequest.Flag.NoGeometry)
                   .setSubsetOfAttributes([layer_id, cable_fid], layer.fields()))
        for row in layer.getFeatures(request):
            try:
                number = int(row[cable_fid])
            except (TypeError, ValueError):      # a blank one names no cable
                continue
            named.setdefault(row[layer_id], []).append((number, rows[row.id()]))
    kept = 0
    for cable_layer_id, pairs in named.items():
        cable = QgsProject.instance().mapLayer(cable_layer_id) if isinstance(cable_layer_id, str) else None
        if cable is None:
            continue
        request = (QgsFeatureRequest().setFilterFids(sorted({number for number, _uuid in pairs}))
                   .setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(["fiberq_uuid"], cable.fields()))
        held = {feature.id(): feature["fiberq_uuid"] for feature in cable.getFeatures(request)}
        kept += sum(1 for number, cable_uuid in pairs if number in held and held[number] == cable_uuid)
    return kept


def _project_save(ctx, edit):
    """Project > Save (``QgsProject.write`` of the dataset copy's own file), timed, with the hooks initGui installs.

    The factory attaches the hooks and saves once, untimed: v1.8.0 heals the
    relation and pass-through entries at the first save after the hooks are
    attached (core/link_sync.py), and the timed save is a later one. With
    ``edit``, a cable's attribute is then changed and its layer saved, untimed:
    in v1.8.0 that save of a cable layer makes the next project save heal the
    entries again, which is the save this row times. v1.7.0 runs no hook at a
    project save, so A has nothing to run in either row.
    """
    project = QgsProject.instance()
    detach = _install_hooks(ctx)
    try:
        assert project.write(), "the project could not be saved"
        if edit:
            cables = cable_layers()[0]
            fid = sorted_fids(cables)[0]
            index = cables.fields().indexOf("stanje_kabla")
            if index < 0:
                index = cables.fields().indexOf("naziv")
            assert index >= 0, "the cable layer has no text column to change"
            assert cables.startEditing()
            assert cables.changeAttributeValue(fid, index, "bench %d" % fid)
            assert cables.commitChanges(), cables.commitErrors()
    except BaseException:
        detach()        # a row that cannot be built leaves no hook on the project
        raise

    def run():
        assert project.write(), "the project could not be saved"
        return {"written": True, "dirty": project.isDirty(), "_hooks": detach.hooks}
    return run, detach


@scenario("project_save", mutating=True,
          post="the project file is written and the project is not modified after it")
def sc_project_save(ctx):
    """A project save with nothing changed since the last one: v1.8.0 heals nothing (core/link_entries.py)."""
    return _project_save(ctx, edit=False)


@scenario("project_save_after_edit", mutating=True, needs=("underground",),
          post="the project file is written and the project is not modified after it")
def sc_project_save_after_edit(ctx):
    """A project save after a cable's attribute was saved: v1.8.0 heals the relation and pass-through entries."""
    return _project_save(ctx, edit=True)


@scenario("project_open", mutating=True,
          post="every layer in the dataset comes back")
def sc_project_open(ctx):
    """Read the project with the two hooks ``initGui`` wires, then migrate.

    The fresh copy is made in the factory, so the timed region is the read and
    the migration pass -- not ``shutil.copy`` of an 8 MB GeoPackage. A control
    until v1.8.0, which adds the ``cable_uuid`` column to the slack and fibre
    break layers here: a cost of v1.8.0's, measured as any other row.
    """
    from bench_support import copy_dataset, disable_project_snapping
    plugin = ctx["plugin"]
    project = QgsProject.instance()
    work, files = copy_dataset(ctx["data"], ctx["scratch"])
    ctx["temp_dirs"].append(work)              # cleaned up with the session's copy
    expected = ctx["layer_count"]

    def run():
        project.clear()
        project.layersAdded.connect(plugin._on_layers_added)
        try:
            assert project.read(os.path.join(work, files["qgz"]))
            plugin._run_schema_migrations()
        finally:
            project.layersAdded.disconnect(plugin._on_layers_added)
        disable_project_snapping(project)
        count = len(project.mapLayers())
        assert count == expected, (count, expected)
        return {"layers": count}
    return run


@scenario("project_open_twice", pf="FU-20.8", mutating=True,
          post="every layer in the dataset comes back on the second open")
def sc_project_open_twice(ctx):
    """``project_open`` of a copy already opened once, the open a user makes after the first.

    The first open happens in the factory: v1.8.0 adds the ``cable_uuid``
    column to the slack and fibre break layers there, once. The timed region
    is the second read and migration pass, which has nothing left to add.
    """
    from bench_support import copy_dataset, disable_project_snapping
    plugin = ctx["plugin"]
    project = QgsProject.instance()
    work, files = copy_dataset(ctx["data"], ctx["scratch"])
    ctx["temp_dirs"].append(work)              # cleaned up with the session's copy
    expected = ctx["layer_count"]

    def open_once():
        project.clear()
        project.layersAdded.connect(plugin._on_layers_added)
        try:
            assert project.read(os.path.join(work, files["qgz"]))
            plugin._run_schema_migrations()
        finally:
            project.layersAdded.disconnect(plugin._on_layers_added)
        disable_project_snapping(project)
        return len(project.mapLayers())

    open_once()

    def run():
        count = open_once()
        assert count == expected, (count, expected)
        return {"layers": count, "_with_cable_uuid": len(_link_layers_with_cable_uuid())}
    return run


@scenario("bom_open", control=True, needs=("route",),
          post="the layer table is populated")
def sc_bom_open(ctx):
    from fiberq.dialogs.bom_dialog import _BOMDialog
    iface = ctx["iface"]
    open_dialogs = ctx["keep"]

    def run():
        dialog = _BOMDialog(iface, parent=iface.mainWindow())
        rows = dialog.tbl_layers.rowCount()
        open_dialogs.append(dialog)
        assert rows > 0, "the BOM dialog listed no layers"
        return {"rows": rows}

    return run, lambda: close_dialogs(ctx)


@scenario("branch_offset", control=True, mutating=True, needs=("underground",),
          post="the same group and update counts every time")
def sc_branch_offset(ctx):
    plugin = ctx["plugin"]
    layer = cable_layers()[0]

    def run():
        plugin._ensure_branch_index_field(layer)
        counted = plugin._compute_branch_indices_for_layer(layer, tol_m=1.3)
        assert counted is not None, "computing branch indices returned nothing"
        plugin._apply_branch_offset_style(layer)
        groups, updated = counted
        return {"groups": int(groups), "updated": int(updated)}
    return run


# --- v1.8.0: Cut infrastructure --------------------------------------------
#: Where along the cable the click lands, as a share of its length: off the
#: middle, so the two parts differ in length.
CUT_AT = 0.4


def _loops_per_cable(slack, cables):
    """How many slack loops name each cable of ``cables``: {fid: loops}, by the reference the dataset stores with
    each loop (``cable_layer_id`` and ``cable_fid``, under whichever names the dataset uses)."""
    from fiberq.core.interchange_fields import actual_field
    names = slack.fields().names()
    layer_field, fid_field = actual_field(names, "cable_layer_id"), actual_field(names, "cable_fid")
    if not layer_field or not fid_field:
        raise SystemExit("the slack layer has no cable reference columns")
    counts = {}
    for loop in slack.getFeatures():
        if str(loop[layer_field]) != cables.id():
            continue
        try:
            fid = int(loop[fid_field])
        except (TypeError, ValueError):
            continue
        counts[fid] = counts.get(fid, 0) + 1
    return counts


def _unnamed_cables(cables):
    """The fids of the cables of ``cables`` that nothing names, lowest first, as the dataset stores what names a
    cable, so that every tree measured picks the same: no slack loop or fibre break names one by its layer and
    feature number or by its FiberQ ID, and the project's relations and pass-through records name it neither way."""
    import json
    from fiberq.core.interchange_fields import actual_field
    project = QgsProject.instance()
    by_pair, by_uuid = set(), set()

    def text(value):
        """Stripped text; '' for None, a NULL (a null QVariant on QGIS 3) and QGIS's unset value."""
        if value is None or type(value).__name__ == "QgsUnsetAttributeValue":
            return ""
        if hasattr(value, "isNull") and value.isNull():
            return ""
        return str(value).strip()

    def note(layer_id, fid, value):
        if text(layer_id) == cables.id():
            try:
                by_pair.add(int(fid))
            except (TypeError, ValueError):
                pass
        if text(value):
            by_uuid.add(text(value))

    for layer in project.mapLayers().values():
        if layer.name() not in LINK_LAYER_NAMES or not hasattr(layer, "fields"):
            continue
        names = layer.fields().names()
        layer_field, fid_field = actual_field(names, "cable_layer_id"), actual_field(names, "cable_fid")
        uuid_field = "cable_uuid" if "cable_uuid" in names else None
        for row in layer.getFeatures():
            note(row[layer_field] if layer_field else None, row[fid_field] if fid_field else None,
                 row[uuid_field] if uuid_field else None)
    for key in ("Relacije/relations_v1", "LatentElements/latent_v1"):
        raw = project.readEntry("StuboviPlugin", key, "")[0]
        data = json.loads(raw) if raw else {}
        for relation in data.get("relations") or []:
            for member in relation.get("cables") or []:
                note(member.get("layer_id"), member.get("fid"), member.get("member_uuid"))
        for record_key, record in (data.get("cables") or {}).items():
            layer_id, _colon, fid = str(record_key).rpartition(":")
            note(layer_id, fid, record.get("cable_uuid") if isinstance(record, dict) else None)
        for value in data.get("detached") or {}:       # set aside, under the FiberQ ID of a cable that is gone
            note(None, None, value)
    uuid_index = cables.fields().indexOf("fiberq_uuid")
    found = []
    for cable in cables.getFeatures():
        value = text(cable.attribute(uuid_index)) if uuid_index >= 0 else ""
        if cable.id() in by_pair or (value and value in by_uuid):
            continue
        if cable.geometry().isEmpty():
            continue
        found.append(cable.id())
    if not found:
        raise SystemExit("every underground cable is named by a loop, a break, a relation or a record")
    return sorted(found)


def _cut_cable(ctx, unnamed=False):
    """One click of Cut infrastructure ``CUT_AT`` along the underground cable with the most slack loops, or with
    ``unnamed`` along the first one nothing names (:func:`_unnamed_cables`)."""
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    iface = ctx["iface"]
    cables = role("underground")
    loops = _loops_per_cable(role("slack"), cables)
    if unnamed:
        fid = _unnamed_cables(cables)[0]
    else:
        if not loops:
            raise SystemExit("no underground cable has a slack loop")
        fid = min(loops, key=lambda key: (-loops[key], key))
    cable = cables.getFeature(fid)
    length = cable.geometry().length()
    point = QgsPointXY(cable.geometry().interpolate(CUT_AT * length).asPoint())
    canvas = centre_canvas(iface, point.x(), point.y())
    iface.setActiveLayer(cables)
    tool = InfrastructureCutTool(iface, ctx["plugin"])
    # What the mouse move before the click leaves (canvasMoveEvent): the line
    # it found and the point on it. The click cuts that line.
    tool._last_preview_ok = True
    tool._last_preview_layer, tool._last_preview_feat, tool._last_preview_point = cables, cable, point
    event = release_event(canvas, point)
    before = cables.featureCount()

    def run():
        tool.canvasReleaseEvent(event)
        buffer = cables.editBuffer()
        assert buffer is not None, "the click left the cable layer out of edit mode"
        # A part is a feature the cut added or one whose shape it changed: the
        # tree measured may keep the cable as one of them or replace it. Read
        # from the edit buffer alone, so that the row times the click and no
        # read of the layer's data source.
        added = list(buffer.addedFeatures().values())
        shapes = list(buffer.changedGeometries().values())
        deleted = buffer.deletedFeatureIds()
        after_count = before + len(added) - len(deleted)
        assert after_count == before + 1 and len(added) + len(shapes) == 2, (
            before, after_count, len(added), len(shapes))
        total = sum(part.geometry().length() for part in added) + sum(shape.length() for shape in shapes)
        assert abs(total - length) <= 1e-6 * length, (total, length)
        queue = getattr(ctx["plugin"], "_pending_cuts", None)
        queued = bool(queue is not None and queue._families)
        assert not (unnamed and queued), "the cut of a cable nothing names was queued"
        return {"parts": len(added) + len(shapes), "features_added": after_count - before, "_loops": loops.get(fid, 0),
                "_kept_fid": fid not in deleted, "_queued": queued}

    def after():
        iface.setActiveLayer(None)
        if cables.isEditable():
            cables.rollBack()
    return run, after


@scenario("cut_cable", mutating=True, needs=("underground", "slack"),
          post="one click cuts the cable in two parts whose lengths add up to the cable's")
def sc_cut_cable(ctx):
    """One click of Cut infrastructure on a cable with slack loops, with the commit-time hooks initGui installs
    attached: the plan of the cut, the slack totals of its two parts and the edit command.

    The click uses the line the mouse move before it found, as the tool does.
    The tool never saves, so of the hooks only LengthSync's live path, which
    follows a change of shape in an open session, can run; ``after()``
    discards the cut.
    """
    return _hooked(ctx, _cut_cable)


@scenario("cut_cable_unnamed", mutating=True, needs=("underground", "slack"),
          post="one click cuts the cable in two parts whose lengths add up to the cable's, and queues nothing")
def sc_cut_cable_unnamed(ctx):
    """``cut_cable`` on the first cable nothing names (:func:`_unnamed_cables`): v1.8.0 looks for what names the
    cable and, finding nothing, queues nothing for the save."""
    return _hooked(ctx, lambda inner: _cut_cable(inner, unnamed=True))


#: How long a saved cut's row turns the event loop at most for the queue of cut cables to empty, in seconds.
CUT_SAVE_LIMIT_S = 60.0


def _automatic_groups(on):
    """Put the project in "Automatic transaction groups", or back to its default with every layer's edits
    rolled back first (QGIS refuses to change the mode while a layer is editable)."""
    project = QgsProject.instance()
    if not on:
        for layer in project.mapLayers().values():
            if getattr(layer, "isEditable", lambda: False)():
                layer.rollBack()
    if hasattr(project, "setTransactionMode"):
        mode = Qgis.TransactionMode.AutomaticGroups if on else Qgis.TransactionMode.Disabled
        assert project.setTransactionMode(mode), "QGIS refused the transaction mode %s" % mode
    else:
        project.setAutoTransaction(on)


def _in_automatic_groups(ctx, factory):
    """``factory``'s row with the project in "Automatic transaction groups", set before the row is built, so
    before ``_hooked`` attaches the hooks too, and put back in ``after()``, or at once when the setup raises."""
    _automatic_groups(True)
    try:
        run, after = factory(ctx)
    except BaseException:
        _automatic_groups(False)
        raise

    def back():
        try:
            after()
        finally:
            _automatic_groups(False)
    return run, back


def _feature_count(layer):
    """``layer``'s features. While a layer of a transaction group is editable, QGIS's ``featureCount()`` is not
    its count (1 for a cable layer of 209 rows after one cut, measured on QGIS 4.4), so such a layer is counted
    by reading it, without geometry or attributes."""
    provider = layer.dataProvider()
    if layer.isEditable() and provider is not None and provider.transaction() is not None:
        request = QgsFeatureRequest().setNoAttributes().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        return sum(1 for _feature in layer.getFeatures(request))
    return layer.featureCount()


def _cut_save(ctx, count):
    """``count`` clicks of Cut infrastructure, each ``CUT_AT`` along one of the ``count`` underground cables with
    the most slack loops, outside the timed region; then time the save of the cable layer and the event loop
    turned until the queue of cut cables is empty."""
    from qgis.PyQt.QtCore import QCoreApplication
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    project = QgsProject.instance()
    iface, plugin = ctx["iface"], ctx["plugin"]
    cables = role("underground")
    loops = _loops_per_cable(role("slack"), cables)
    picked = sorted(loops, key=lambda key: (-loops[key], key))[:count]
    if len(picked) < count:
        raise SystemExit("the dataset has %d underground cables with slack loops, not %d" % (len(picked), count))
    tool = InfrastructureCutTool(iface, plugin)
    iface.setActiveLayer(cables)
    before = cables.featureCount()
    for fid in picked:
        cable = cables.getFeature(fid)
        point = QgsPointXY(cable.geometry().interpolate(CUT_AT * cable.geometry().length()).asPoint())
        canvas = centre_canvas(iface, point.x(), point.y())
        tool._last_preview_ok = True
        tool._last_preview_layer, tool._last_preview_feat, tool._last_preview_point = cables, cable, point
        tool.canvasReleaseEvent(release_event(canvas, point))
    buffer = cables.editBuffer()
    assert buffer is not None, "the clicks left the cable layer out of edit mode"
    net = len(buffer.addedFeatures()) - len(buffer.deletedFeatureIds())
    assert net == count, (net, count)
    queue = getattr(plugin, "_pending_cuts", None)

    def waiting():
        return queue is not None and bool(queue._families)

    def run():
        assert cables.commitChanges(), cables.commitErrors()
        limit = time.perf_counter() + CUT_SAVE_LIMIT_S
        while waiting() and time.perf_counter() < limit:
            QCoreApplication.processEvents()
        assert not waiting(), "the queue of cut cables did not empty in %.0f s" % CUT_SAVE_LIMIT_S
        after_count = _feature_count(cables)
        assert after_count == before + count, (before, after_count, count)
        return {"cuts": count, "cables": after_count, "_queued": queue is not None,
                "_loops": sum(loops[fid] for fid in picked)}

    def after():
        iface.setActiveLayer(None)
        for other in project.mapLayers().values():
            if getattr(other, "isEditable", lambda: False)():
                other.rollBack()
    return run, after


@scenario("cut_save", mutating=True, needs=("underground", "slack"),
          post="the cut cable is saved and the queue of cut cables is empty")
def sc_cut_save(ctx):
    """The save of one cut cable with slack loops, and what follows it until the queue of cut cables is empty:
    v1.8.0 moves the loops, the fibre breaks and the entries that named the cable to its parts after the save,
    with the commit-time hooks initGui installs attached."""
    return _hooked(ctx, lambda inner: _cut_save(inner, 1))


@scenario("cut_save_5", mutating=True, needs=("underground", "slack"),
          post="the five cut cables are saved and the queue of cut cables is empty")
def sc_cut_save_5(ctx):
    """``cut_save`` with five cables cut before one save."""
    return _hooked(ctx, lambda inner: _cut_save(inner, 5))


@scenario("cut_save_auto", mutating=True, needs=("underground", "slack"),
          post="the cut cable is saved and the queue of cut cables is empty")
def sc_cut_save_auto(ctx):
    """``cut_save`` in "Automatic transaction groups": the whole GeoPackage is one group."""
    return _in_automatic_groups(ctx, lambda inner: _hooked(inner, lambda hooked: _cut_save(hooked, 1)))


@scenario("cut_save_5_auto", mutating=True, needs=("underground", "slack"),
          post="the five cut cables are saved and the queue of cut cables is empty")
def sc_cut_save_5_auto(ctx):
    """``cut_save_5`` in "Automatic transaction groups"."""
    return _in_automatic_groups(ctx, lambda inner: _hooked(inner, lambda hooked: _cut_save(hooked, 5)))


def _foreign_commit(ctx):
    """One point added to a layer of the user's own, a table written into the dataset copy's GeoPackage outside
    the timed region; time the save of that layer."""
    from qgis.core import QgsCoordinateTransformContext, QgsVectorFileWriter
    project = QgsProject.instance()
    poles = role("poles")
    path = poles.source().split("|")[0]
    survey = QgsVectorLayer("Point?crs=%s&field=note:string" % poles.crs().authid(), "survey", "memory")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "my_survey_points"
    options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    written = QgsVectorFileWriter.writeAsVectorFormatV3(survey, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    layer = QgsVectorLayer("%s|layername=my_survey_points" % path, "My survey points", "ogr")
    assert layer.isValid(), "the survey table could not be read back"
    project.addMapLayer(layer)
    assert layer.startEditing()
    point = QgsFeature(layer.fields())
    point.setGeometry(QgsGeometry.fromPointXY(poles.extent().center()))
    point.setAttribute("note", "surveyed")
    assert layer.addFeature(point)

    def run():
        assert layer.commitChanges(), layer.commitErrors()
        assert layer.featureCount() == 1, layer.featureCount()
        return {"saved": layer.featureCount()}
    return run, None


@scenario("hooked_foreign_commit_auto", pf="FU-2", mutating=True, needs=("poles",),
          post="the point added to a layer that is not FiberQ's is saved")
def sc_hooked_foreign_commit_auto(ctx):
    """The save of one point added to a layer of the user's own, a table of the dataset's GeoPackage, in
    "Automatic transaction groups", with the hooks attached.

    The whole GeoPackage is one group, so the save commits every layer of the
    group, and the hooks run for the FiberQ layers in it, which nothing
    changed.
    """
    return _in_automatic_groups(ctx, lambda inner: _hooked(inner, _foreign_commit))


# --- v1.8.0: the dataset variant with a blank cable_uuid column ------------
#: The layers a slack loop or a fibre break is kept in, by every name the dataset may use.
LINK_LAYER_NAMES = LAYER_ALIASES["slack"] + ("Opticke_rezerve", "Fiber break", "Prekid vlakna")

#: The rows run again on the variant. The column is blank, so v1.8.0's readers
#: still name each cable by its pair, while its writers look the cable's FiberQ
#: ID up among the cables before storing it; v1.7.0 ignores the column.
CABLE_UUID_ROWS = (
    "slack_click", "slack_generate", "run_validation", "latent_open",
    "hooked_place_commit", "hooked_paste_commit", "hooked_paste_commit_memory",
    "hooked_paste_commit_cross_layer", "hooked_paste_commit_auto_keep", "hooked_manhole_click",
    "hooked_slack_click", "hooked_lay_cable", "hooked_slack_generate", "hooked_slack_generate_auto",
)


def _link_layers_with_cable_uuid():
    """The slack and fibre break layers of the project that have a ``cable_uuid`` column."""
    found = []
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name() in LINK_LAYER_NAMES and hasattr(layer, "fields") and layer.fields().indexOf("cable_uuid") >= 0:
            found.append(layer)
    return found


def _add_blank_cable_uuid():
    """Add a blank ``cable_uuid`` column to the slack and fibre break layers, through their data source."""
    from fiberq.utils.compat import FieldType, new_field
    for layer in QgsProject.instance().mapLayers().values():
        if layer.name() not in LINK_LAYER_NAMES or not hasattr(layer, "fields"):
            continue
        if layer.fields().indexOf("cable_uuid") < 0:
            assert layer.dataProvider().addAttributes([new_field("cable_uuid", FieldType.String)])
            layer.updateFields()
    assert _link_layers_with_cable_uuid(), "the dataset has no slack or fibre break layer"


def _on_cable_uuid_dataset(factory):
    """``factory``'s row on the dataset variant: the blank column is added before the row is built, untimed."""
    def variant(ctx):
        _add_blank_cable_uuid()
        return factory(ctx)
    variant.__doc__ = factory.__doc__
    return variant


for _base in CABLE_UUID_ROWS:
    _spec = REGISTRY[_base]
    scenario(_base + "_cable_uuid", pf=_spec.pf, control=_spec.control, mutating=True,
             post=_spec.post, needs=_spec.needs)(_on_cable_uuid_dataset(_spec.factory))


def names(include_controls=True):
    """Registered scenario names, PF rows first, in registration order."""
    return [n for n, s in REGISTRY.items() if include_controls or not s.control]
