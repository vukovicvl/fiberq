# SPDX-License-Identifier: GPL-3.0-or-later
"""Saving in "Automatic transaction groups" stores every length and no longer crashes QGIS.

In an automatic transaction group (Project Properties > Data Sources; ``autoTransaction`` on QGIS 3.22) QGIS saves
every layer of a GeoPackage together, from the ``beforeCommitChanges`` of the layer whose save started it, and then
commits the group's other layers with the transaction already closed. v1.7.0's length hook had a slot on each layer
that stores a length, and wrote from whichever of them ran: from a later one it crashed QGIS whenever it had a length
to write there, a cable added in that layer for one. And when the save started from a layer it did not follow, none
of its slots ran while the transaction was open.

``core/commit_dispatch.py`` gives every vector layer one slot instead. It runs first, while the transaction is open,
and sweeps every FiberQ layer of that transaction, whatever started the save; a layer renamed into a FiberQ name
counts from its next save. The length hook's live path is off in such a group (it wrote a length that QGIS's Undo
after a Redo did not take back), so lengths there are stored at the save. The FiberQ ID sweep runs from the same
slot, before the lengths.

The saves run in a child process each, because the crash takes the process with it (exit -11, SIGSEGV): a GeoPackage
with a route, a cable layer, poles, slacks and a table FiberQ does not know, the plugin started as QGIS starts it
(``initGui`` with ``FakeIface``), the edits made as QGIS's own tools make them, a paste of a cable among them, then
the save. Each case asserts the exit code first, then that every row in the file has a FiberQ ID of its own, then
the lengths. QGIS's own Split stays out of these: headless, in an automatic group, it hangs on QGIS 3.40, 4.2 and
4.4 with no plugin code involved.

The rest checks the dispatcher itself on memory layers: one slot per layer, gone again at detach and when a layer
is removed, hooks isolated from each other, a save started from inside a hook not dispatched twice, and, in a child,
no hook left running after ``unload()``. The slot after the save as well (v1.8.0, for the slack totals of
``core/link_sync.py``): one per layer, gone at detach, handing a saved layer to the hooks that follow a save, and
never a save a GeoPackage refused.
"""
import contextlib
import inspect
import logging
import os
import sqlite3

import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
                       QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Relative tolerance for a stored length against the one measured here: both are the same ellipsoidal
#: measurement of the same geometry, so only float noise separates them.
REL = 1e-9

DRIVER = r'''
import contextlib
import json
import os
import sqlite3
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

# No window is expected; one would wait for a click until the time limit.
for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils.measure import ground_length

CASE = @@CASE@@
GROUPED = CASE != "renamed_plain"
PATH = os.path.join(os.getcwd(), "network.gpkg")
X, Y = 2437000.0, 5365000.0
LINES = []


def say(*a):
    LINES.append(" ".join(str(x) for x in a))
    print(*a, flush=True)


def line(y, x0=0.0, length=400.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(X + x0, Y + y), QgsPointXY(X + x0 + length / 2.0, Y + y),
                                       QgsPointXY(X + x0 + length, Y + y)])


def point(x, y):
    return QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + y))


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
if GROUPED:
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)


def table(name, geometry, fields, rows):
    """One table of the GeoPackage, written as QGIS writes one."""
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    feats = []
    for geom, attrs in rows:
        feat = QgsFeature(mem.fields())
        feat.setGeometry(geom)
        for key, value in attrs.items():
            feat.setAttribute(key, value)
        feats.append(feat)
    if feats:
        assert mem.dataProvider().addFeatures(feats)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    return mem


ROUTE_FIELDS = "field=naziv:string&field=duzina:double&field=duzina_km:double&field=fiberq_uuid:string"
CABLE_FIELDS = ("field=naziv:string&field=duzina_m:double&field=slack_m:double&field=total_len_m:double"
                "&field=fiberq_uuid:string")
SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                "&field=cable_layer_id:string&field=cable_fid:integer&field=fiberq_uuid:string")
probe = QgsVectorLayer("LineString?crs=EPSG:3857", "probe", "memory")
R1, R2, C1 = line(0.0), line(60.0), line(30.0)
BEFORE = {"R-1": ground_length(R1, probe, project=project), "R-2": ground_length(R2, probe, project=project),
          "C-1": ground_length(C1, probe, project=project)}
table("Route", "LineString", ROUTE_FIELDS,
      [(R1, {"naziv": "R-1", "duzina": BEFORE["R-1"], "fiberq_uuid": "u-r1"}),
       (R2, {"naziv": "R-2", "duzina": BEFORE["R-2"], "fiberq_uuid": "u-r2"})])
table("Underground_cables", "LineString", CABLE_FIELDS,
      [(C1, {"naziv": "C-1", "duzina_m": BEFORE["C-1"], "slack_m": 0.0, "total_len_m": BEFORE["C-1"],
             "fiberq_uuid": "u-c1"})])
table("Poles", "Point", "field=naziv:string&field=fiberq_uuid:string",
      [(point(0.0, 0.0), {"naziv": "P-1", "fiberq_uuid": "u-p1"})])
table("Optical_slack", "Point", SLACK_FIELDS, [])
table("notes", "Point", "field=text:string", [(point(10.0, 10.0), {"text": "not FiberQ's"})])
with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
    # What the file holds before any edit (the writer keeps the memory field's 5 decimals).
    SAVED = dict(db.execute('SELECT naziv, duzina FROM "Route"').fetchall())

# The plugin as QGIS starts it. Its 2 s schema migration is not what this is about.
FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()

cable_name = "Underground_cables" if CASE.startswith("renamed") else "Underground cables"
layers = {}
for key, table_name, name in (("poles", "Poles", "Poles"), ("notes", "notes", "notes"),
                              ("slack", "Optical_slack", "Optical slack"), ("route", "Route", "Route"),
                              ("cables", "Underground_cables", cable_name)):
    layer = QgsVectorLayer("%s|layername=%s" % (PATH, table_name), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer, False)
    project.layerTreeRoot().addLayer(layer)    # the legend top-down: the point layers first
    layers[key] = layer
route, cables, poles, notes = layers["route"], layers["cables"], layers["poles"], layers["notes"]
if CASE.startswith("renamed"):
    cables.setName("Underground cables")        # renamed after it was added, as QA step B9 does


def fid_of(layer, name):
    return next(f.id() for f in layer.getFeatures() if f["naziv"] == name)


def add(layer, geom, **attrs):
    """QGIS's Add Feature: one edit command around addFeature."""
    feat = QgsFeature(layer.fields())
    feat.setGeometry(geom)
    for key, value in attrs.items():
        feat.setAttribute(key, value)
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(feat)
    layer.endEditCommand()


def paste(layer, name, new_name):
    """QGIS's Paste Features of one feature into its own layer: its attributes by name, never fid, one edit
    command. The copy carries the original's FiberQ ID until the save gives it one of its own."""
    original = layer.getFeature(fid_of(layer, name))
    copy = QgsFeature(layer.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for field in layer.fields().names():
        if field != "fid":
            copy.setAttribute(field, original[field])
    copy.setAttribute("naziv", new_name)
    layer.beginEditCommand("Features pasted")
    assert layer.addFeature(copy)
    layer.endEditCommand()


def move(layer, name, dx):
    """QGIS's vertex tool: one edit command around moveVertex. Returns the moved geometry."""
    fid = fid_of(layer, name)
    end = layer.getFeature(fid).geometry().asPolyline()[2]
    layer.beginEditCommand("Vertex moved")
    assert layer.moveVertex(end.x() + dx, end.y(), fid, 2)
    layer.endEditCommand()
    return layer.getFeature(fid).geometry()


EXPECTED = {}
LIVE = {}
assert cables.startEditing()
say("editing", sorted(name for name, lyr in layers.items() if lyr.isEditable()))

if CASE == "vertex_undo":
    moved = move(route, "R-2", 300.0)
    EXPECTED["R-2"] = ground_length(moved, route, project=project)
    LIVE["R-2"] = route.getFeature(fid_of(route, "R-2"))["duzina"]
    move(route, "R-1", 300.0)
    stack = route.undoStack()
    say("stack", stack.count(), stack.index())
    stack.undo()
    stack.redo()
    stack.undo()
    say("stack after undo, redo, undo", stack.count(), stack.index())
    EXPECTED["R-1"] = SAVED["R-1"]
    trigger = route
else:
    new_cable = line(120.0, length=250.0)
    add(cables, new_cable, naziv="C-new", slack_m=0.0)
    paste(cables, "C-1", "C-1 copy")
    EXPECTED["C-new"] = ground_length(new_cable, cables, project=project)
    EXPECTED["C-1"] = ground_length(move(cables, "C-1", 200.0), cables, project=project)
    trigger = None
    if CASE in ("route", "saveall"):
        EXPECTED["R-1"] = ground_length(move(route, "R-1", 150.0), route, project=project)
    if CASE == "route":
        new_route = line(90.0, length=350.0)
        add(route, new_route, naziv="R-new")
        EXPECTED["R-new"] = ground_length(new_route, route, project=project)
        trigger = route
    if CASE in ("pole", "saveall"):
        add(poles, point(400.0, 0.0), naziv="P-new")
        trigger = poles
    if CASE == "notes":
        add(notes, point(20.0, 20.0), text="another")
        trigger = notes
    if CASE.startswith("renamed"):
        trigger = cables

say("modified", sorted(name for name, lyr in layers.items() if lyr.isModified()))
if CASE == "saveall":
    # QGIS's Save All Layer Edits: the editable, modified layers in legend order, each saved with
    # commitChanges(False) unless it is no longer modified when its turn comes.
    nodes = [node.layer() for node in project.layerTreeRoot().findLayers()]
    for layer in [lyr for lyr in nodes if lyr.isEditable() and lyr.isModified()]:
        if layer.isEditable() and layer.isModified():
            say("save", layer.name(), layer.commitChanges(False))
        else:
            say("skip, no longer modified:", layer.name())
elif CASE == "place_slack":
    # FiberQ's Place slack on C-1's start, while the cable edits wait in the same GeoPackage's transaction.
    from fiberq.tools.slack_tool import SlackPlaceTool
    from fiberq.utils.errors import OperationErrors
    tool = SlackPlaceTool.__new__(SlackPlaceTool)
    tool.iface = plugin.iface
    tool.plugin = plugin
    tool.canvas = None
    tool.params = {"tip": "Terminal", "duzina_m": 20, "lokacija": "Objekat"}
    c1 = cables.getFeature(fid_of(cables, "C-1"))
    start = QgsPointXY(c1.geometry().asPolyline()[0])
    tool._resolve = lambda p: (cables, c1, "od", start)
    tool._nearest_node = lambda p: (None, None, None)
    with OperationErrors("Place slack", plugin.iface) as errors:
        tool._place_slack(start, errors)
    say("place slack problems", errors.problems)
elif CASE in ("route", "notes"):
    say("save layer edits", trigger.name(), trigger.commitChanges(False))   # keeps editing
else:
    say("save", trigger.name(), trigger.commitChanges())                    # stops editing
for layer in layers.values():
    if layer.isEditable():
        layer.rollBack()


def on_disk(table_name, field):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
        return dict(db.execute('SELECT naziv, "%s" FROM "%s"' % (field, table_name)).fetchall())


STORED = {}
for table_name, field in (("Route", "duzina"), ("Underground_cables", "duzina_m")):
    for name, value in on_disk(table_name, field).items():
        STORED[name] = value
with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
    slacks = db.execute('SELECT duzina_m FROM "Optical_slack"').fetchall()
    slack_m = dict(db.execute('SELECT naziv, slack_m FROM "Underground_cables"').fetchall())
    # The FiberQ ID of every row of every table that has the column.
    UUIDS = {name: [row[0] for row in db.execute('SELECT fiberq_uuid FROM "%s"' % name)]
             for name in ("Route", "Underground_cables", "Poles", "Optical_slack")}
print("RESULT " + json.dumps({"stored": STORED, "expected": EXPECTED, "saved": SAVED, "live": LIVE,
                              "slacks": slacks, "slack_m": slack_m, "uuids": UUIDS, "lines": LINES}), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _save(tmp_path, case):
    """Run one case's edits and save in a child: ``(returncode, result, output)``."""
    script = tmp_path / ("save_%s.py" % case)
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CASE@@", repr(case)),
                      encoding="utf-8")
    return run_driver(tmp_path, script)


def _assert_lengths(result, names, output):
    """Every name's stored length is the length measured here, in the file."""
    for name in names:
        stored, expected = result["stored"].get(name), result["expected"][name]
        assert stored is not None, "%s was saved with no length\n%s" % (name, output)
        assert stored == pytest.approx(expected, rel=REL), "%s: stored %r, expected %r\n%s" % (
            name, stored, expected, output)


def _saved(tmp_path, case):
    """One case's save in a child: exit 0, and every row in the file with a FiberQ ID of its own (the FiberQ ID
    sweep runs first at every save the dispatcher runs; the cases add with QGIS's Add Feature, which leaves the ID
    blank, and paste C-1, whose copy carries C-1's)."""
    code, result, output = _save(tmp_path, case)
    assert code == 0 and result is not None, "%s exited %s (-11 is SIGSEGV):\n%s" % (case, code, output)
    assert "DONE" in output, output
    values = [value for rows in result["uuids"].values() for value in rows]
    assert all(value is not None and str(value).strip() for value in values), (
        "a feature was saved with no FiberQ ID: %r\n%s" % (result["uuids"], output))
    shared = sorted({value for value in values if values.count(value) > 1})
    assert not shared, "FiberQ IDs saved twice: %r in %r\n%s" % (shared, result["uuids"], output)
    return result, output


# ---------------------------------------------------------------------------
# Automatic transaction groups: whatever starts the save, every length is stored
# ---------------------------------------------------------------------------

def test_a_save_started_from_another_line_layer_stores_both_layers_lengths(tmp_path):
    """Route saved while the cable layer of its GeoPackage holds an added and a moved cable (QA B11's crash)."""
    result, output = _saved(tmp_path, "route")
    _assert_lengths(result, ("R-1", "R-new", "C-1", "C-new"), output)


def test_a_save_started_from_a_point_layer_stores_the_cable_lengths(tmp_path):
    """Poles stores no length, so no length slot of v1.7.0 ran while the transaction was open."""
    result, output = _saved(tmp_path, "pole")
    _assert_lengths(result, ("C-1", "C-new"), output)


def test_a_save_started_by_place_slack_stores_the_cable_lengths(tmp_path):
    """FiberQ's own Place slack commits the slack layer, and with it the whole GeoPackage."""
    result, output = _saved(tmp_path, "place_slack")
    _assert_lengths(result, ("C-1", "C-new"), output)
    assert result["slacks"] == [[20.0]], output
    assert result["slack_m"]["C-1"] == 20.0, output


def test_a_save_started_from_a_table_fiberq_does_not_know_stores_the_cable_lengths(tmp_path):
    """Another plugin's table in the same GeoPackage starts the save: the FiberQ layers are swept all the same."""
    result, output = _saved(tmp_path, "notes")
    _assert_lengths(result, ("C-1", "C-new"), output)


def test_save_all_edits_with_a_point_layer_on_top_stores_every_length(tmp_path):
    """Save All Edits saves Poles first; QGIS then skips Route and the cables, already saved with it."""
    result, output = _saved(tmp_path, "saveall")
    _assert_lengths(result, ("R-1", "C-1", "C-new"), output)
    assert "skip, no longer modified: Route" in result["lines"], output


@pytest.mark.parametrize("case", ["renamed_plain", "renamed_auto"])
def test_a_layer_renamed_into_a_fiberq_name_gets_its_lengths_at_the_next_save(tmp_path, case):
    """A GeoPackage table added under its table name, then renamed to the FiberQ layer name (QA B9)."""
    result, output = _saved(tmp_path, case)
    _assert_lengths(result, ("C-1", "C-new"), output)


def test_an_undone_vertex_move_saves_the_length_it_had_before(tmp_path):
    """Undo, redo, undo of a vertex move, then save: the old length. A move that stays is measured at the save."""
    result, output = _saved(tmp_path, "vertex_undo")
    _assert_lengths(result, ("R-1",), output)
    assert result["live"]["R-2"] == pytest.approx(result["saved"]["R-2"], rel=REL), (
        "the live path wrote while the vertex moved\n" + output)
    _assert_lengths(result, ("R-2",), output)


# ---------------------------------------------------------------------------
# The dispatcher itself, on memory layers
# ---------------------------------------------------------------------------

@pytest.fixture
def project():
    """A local project with a real ellipsoid, never QgsProject.instance()."""
    prj = QgsProject()
    prj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    prj.setEllipsoid("EPSG:7030")
    yield prj
    prj.removeAllMapLayers()


class Hook:
    """A hook that records what it was asked to sweep, and can raise or re-enter."""

    def __init__(self, name, fail=False, during=None):
        self.name = name
        self.fail = fail
        self.during = during
        self.swept = []

    def title(self):
        return self.name

    def sweep(self, layers, errors):
        for layer in layers:
            self.swept.append(layer.name())
            if self.during is not None:
                self.during(layer)
            if self.fail:
                raise RuntimeError("%s failed on %s" % (self.name, layer.name()))


def _memory(project, name, geometry="LineString"):
    layer = QgsVectorLayer("%s?crs=EPSG:3857&field=naziv:string" % geometry, name, "memory")
    feat = QgsFeature(layer.fields())
    if geometry == "LineString":
        feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(100, 0)]))
    else:
        feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(0, 0)))
    feat.setAttribute("naziv", "one")
    assert layer.dataProvider().addFeatures([feat])[0]
    project.addMapLayer(layer)
    return layer


def _edit_and_save(layer):
    assert layer.startEditing()
    assert layer.changeAttributeValue(1, layer.fields().indexOf("naziv"), "edited")
    assert layer.commitChanges(), layer.commitErrors()


def test_attaching_twice_connects_each_layer_once(project):
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    hook = Hook("first")
    dispatch = CommitDispatch(project, [hook])
    dispatch.attach()
    dispatch.attach()
    dispatch._layers_added([route])
    try:
        assert list(dispatch._slots) == [route.id()]
        assert route.receivers(route.beforeCommitChanges) == 1
        _edit_and_save(route)
        assert hook.swept == ["Route"], "one save, one sweep"
    finally:
        dispatch.detach()


def test_every_vector_layer_is_connected_and_a_later_one_too(project):
    """Not only FiberQ layers: which layer is a FiberQ layer is decided at the save."""
    from fiberq.core.commit_dispatch import CommitDispatch

    notes = _memory(project, "notes", "Point")
    dispatch = CommitDispatch(project, [Hook("first")])
    dispatch.attach()
    try:
        later = _memory(project, "Underground_cables")
        assert sorted(dispatch._slots) == sorted([notes.id(), later.id()])
        assert later.receivers(later.beforeCommitChanges) == 1
    finally:
        dispatch.detach()


def test_detach_disconnects_every_layer_and_the_project(project):
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    before = (project.receivers(project.layersAdded), project.receivers(project.layersWillBeRemoved))
    hook = Hook("first")
    dispatch = CommitDispatch(project, [hook])
    dispatch.attach()
    assert project.receivers(project.layersAdded) == before[0] + 1

    dispatch.detach()
    dispatch.detach()

    assert dispatch._slots == {}
    assert route.receivers(route.beforeCommitChanges) == 0
    assert (project.receivers(project.layersAdded), project.receivers(project.layersWillBeRemoved)) == before
    _edit_and_save(route)
    assert hook.swept == []


def test_a_layer_removed_mid_edit_leaves_no_slot(project):
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    route_id = route.id()
    dispatch = CommitDispatch(project, [Hook("first")])
    dispatch.attach()
    try:
        assert route.startEditing()
        project.removeMapLayer(route_id)
        assert route_id not in dispatch._slots
    finally:
        dispatch.detach()


def test_a_layer_is_judged_by_its_name_when_it_is_saved(project):
    """A layer FiberQ does not know runs no hook; renamed into a FiberQ name, it does from its next save."""
    from fiberq.core.commit_dispatch import CommitDispatch

    cables = _memory(project, "Underground_cables")
    hook = Hook("first")
    dispatch = CommitDispatch(project, [hook])
    dispatch.attach()
    try:
        _edit_and_save(cables)
        assert hook.swept == [], "not a FiberQ name"
        cables.setName("Underground cables")
        _edit_and_save(cables)
        assert hook.swept == ["Underground cables"]
    finally:
        dispatch.detach()


def test_an_open_transaction_is_read_once_per_layer(project, monkeypatch):
    """The scan compares each other FiberQ layer's transaction with the saved layer's, read once for the scan.

    Read again for every other layer, it would cost about half the scan in a group of 24 layers. The open
    transaction is simulated here; the windows themselves are QGIS's own in test_commit_window.py.
    """
    from fiberq.core import commit_dispatch
    from fiberq.utils import commit_window

    route = _memory(project, "Route")
    _memory(project, "Underground cables")
    _memory(project, "Poles", "Point")
    _memory(project, "notes", "Point")
    reads = []

    def transaction_of(layer):
        reads.append(layer.name())
        return "the group's transaction"

    monkeypatch.setattr(commit_dispatch, "commit_window", lambda layer: commit_window.OPEN_TRANSACTION)
    monkeypatch.setattr(commit_dispatch, "transaction_of", transaction_of)
    monkeypatch.setattr(commit_window, "transaction_of", transaction_of)    # same_transaction's, too
    targets = [layer.name() for layer in commit_dispatch.commit_targets(route, project)]
    assert targets[0] == "Route" and sorted(targets) == ["Poles", "Route", "Underground cables"], targets
    assert sorted(reads) == ["Poles", "Route", "Underground cables"], "each layer's transaction once: %s" % reads


def test_a_save_with_nothing_to_sweep_reads_no_guard_key(project, monkeypatch):
    """A slot that gives the hooks no layer returns before it reads its commit's guard key, as the slots QGIS calls
    after a group's commit do; a save that has a FiberQ layer to sweep reads it once."""
    from fiberq.core import commit_dispatch

    notes, route = _memory(project, "notes", "Point"), _memory(project, "Route")
    keys = []
    real = commit_dispatch._guard_key
    monkeypatch.setattr(commit_dispatch, "_guard_key", lambda layer: keys.append(layer.name()) or real(layer))
    hook = Hook("first")
    dispatch = commit_dispatch.CommitDispatch(project, [hook])
    dispatch.attach()
    try:
        _edit_and_save(notes)
        assert (hook.swept, keys) == ([], []), "nothing to sweep, and a guard key read for it"
        _edit_and_save(route)
        assert (hook.swept, keys) == (["Route"], ["Route"])
    finally:
        dispatch.detach()


@pytest.fixture
def logged():
    """The warnings OperationErrors logs, read off its own logger: FiberQ's loggers do not propagate, so caplog
    never sees them (as tests/test_field_type_names.py reads them)."""
    from fiberq.utils import errors
    lines = []

    class Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Lines(logging.WARNING)
    errors.logger.addHandler(handler)
    yield lines
    errors.logger.removeHandler(handler)


def test_a_failing_hook_stops_neither_the_next_hook_nor_the_save(project, logged):
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    failing, after = Hook("Failing hook", fail=True), Hook("After")
    dispatch = CommitDispatch(project, [failing, after])
    dispatch.attach()
    try:
        assert route.startEditing()
        assert route.changeAttributeValue(1, route.fields().indexOf("naziv"), "edited")
        # The slot itself, called as the signal calls it: anything it let out would end up here.
        dispatch._before_commit(route.id(), True)
        assert failing.swept == ["Route"] and after.swept == ["Route"]
        assert [line for line in logged if line.startswith("Failing hook: ") and "failed on Route" in line], logged
        assert route.commitChanges(), route.commitErrors()
        assert after.swept == ["Route", "Route"], "the real save ran both hooks again"
    finally:
        dispatch.detach()


def test_a_save_started_from_inside_a_hook_is_not_dispatched_again(project):
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    dispatch = CommitDispatch(project)
    hook = Hook("first", during=lambda layer: dispatch._before_commit(layer.id(), True))
    dispatch._hooks = [hook]
    dispatch.attach()
    try:
        assert route.startEditing()
        dispatch._before_commit(route.id(), True)
        assert hook.swept == ["Route"], "the inner start returned at once"
        assert dispatch._running == set()
        route.rollBack()
    finally:
        dispatch.detach()


class AfterHook(Hook):
    """A hook that also follows a save once it went through, and can raise there."""

    def __init__(self, name, fail=False):
        super().__init__(name)
        self.saved = []
        self.fail_after = fail

    def after_commit(self, layer, errors):
        self.saved.append(layer.name())
        if self.fail_after:
            raise RuntimeError("%s failed after saving %s" % (self.name, layer.name()))


def _after_receivers(*layers):
    return tuple(layer.receivers(layer.afterCommitChanges) for layer in layers)


def test_each_layer_gets_one_slot_after_the_save_and_loses_it_at_detach(project):
    """Attached twice, the dispatcher has one afterCommitChanges slot on a layer, and one on a layer added later;
    none after detach, twice."""
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    before = _after_receivers(route)
    dispatch = CommitDispatch(project, [AfterHook("first")])
    dispatch.attach()
    dispatch.attach()
    dispatch._layers_added([route])
    later = _memory(project, "notes", "Point")
    attached = _after_receivers(route, later)

    dispatch.detach()
    dispatch.detach()

    assert attached == (before[0] + 1, before[0] + 1)
    assert _after_receivers(route, later) == (before[0], before[0])


def test_after_a_save_only_the_hooks_that_follow_one_run_and_a_failure_stops_neither(project, logged):
    """A saved layer goes to every hook that has ``after_commit``, in order, and to no other; one that raises is
    logged under its title and the next one still runs."""
    from fiberq.core.commit_dispatch import CommitDispatch

    route = _memory(project, "Route")
    plain, failing, after = Hook("Plain"), AfterHook("Failing hook", fail=True), AfterHook("After")
    dispatch = CommitDispatch(project, [plain, failing, after])
    dispatch.attach()
    try:
        _edit_and_save(route)
    finally:
        dispatch.detach()

    assert plain.swept == ["Route"], "premise: the save went through the dispatcher"
    assert (failing.saved, after.saved) == (["Route"], ["Route"])
    assert [line for line in logged if line.startswith("Failing hook: ") and "failed after saving Route" in line], \
        logged


def test_a_save_the_geopackage_refuses_reaches_no_hook_after_it(project, tmp_path):
    """A save the GeoPackage refuses (a UNIQUE index: the name is taken) calls no ``after_commit``; the same layer's
    save once the name is changed does."""
    from fiberq.core.commit_dispatch import CommitDispatch

    path = str(tmp_path / "route.gpkg")
    mem = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", "Route", "memory")
    feat = QgsFeature(mem.fields())
    feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(100, 0)]))
    feat.setAttribute("naziv", "R-1")
    assert mem.dataProvider().addFeatures([feat])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "Route"
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute('CREATE UNIQUE INDEX one_name ON "Route"(naziv)')
        db.commit()
    route = QgsVectorLayer("%s|layername=Route" % path, "Route", "ogr")
    assert route.isValid()
    project.addMapLayer(route)
    after = AfterHook("After")
    dispatch = CommitDispatch(project, [after])
    dispatch.attach()
    try:
        assert route.startEditing()
        added = QgsFeature(route.fields())
        added.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 50), QgsPointXY(100, 50)]))
        added.setAttribute("naziv", "R-1")
        assert route.addFeature(added)
        assert not route.commitChanges(), "premise: the UNIQUE index refuses the save"
        assert after.saved == []
        (fid,) = route.editBuffer().addedFeatures()
        assert route.changeAttributeValue(fid, route.fields().indexOf("naziv"), "R-2")
        assert route.commitChanges(), route.commitErrors()
        assert after.saved == ["Route"]
    finally:
        if route.isEditable():
            route.rollBack()
        dispatch.detach()


def test_the_plugin_installs_it_with_the_length_sync_and_takes_it_down():
    """FiberQPlugin needs a live iface, so the wiring is read from the source, as test_length_sync does."""
    import fiberq.main_plugin as mp

    initgui = inspect.getsource(mp.FiberQPlugin.initGui)
    assert "install_commit_dispatch(" in initgui
    assert "hooks=[self._identity_sync, self._link_sync, self._length_sync]" in initgui
    assert initgui.index("install_length_sync(") < initgui.index("install_commit_dispatch(")
    unload = inspect.getsource(mp.FiberQPlugin.unload)
    assert "dispatch.detach()" in unload and "self._commit_dispatch = None" in unload


SPY_DRIVER = r'''
import json
import os
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from support.fake_iface import FakeIface
from fiberq.core.commit_dispatch import CommitDispatch
from fiberq.core.length_sync import LengthSync
from fiberq.main_plugin import FiberQPlugin

CALLS = []
for cls, name in ((CommitDispatch, "_before_commit"), (LengthSync, "sweep")):
    real = getattr(cls, name)

    def spy(self, *a, _real=real, _name=name, **k):
        CALLS.append(_name)
        return _real(self, *a, **k)
    setattr(cls, name, spy)

project = QgsProject.instance()
route = QgsVectorLayer("LineString?crs=EPSG:3857&field=duzina:double", "Route", "memory")
feat = QgsFeature(route.fields())
feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(100, 0)]))
assert route.dataProvider().addFeatures([feat])[0]
project.addMapLayer(route)


def save():
    assert route.startEditing()
    assert route.changeGeometry(1, QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(300, 0)]))
    assert route.commitChanges(), route.commitErrors()


FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
save()
attached = list(CALLS)
receivers_attached = route.receivers(route.beforeCommitChanges)
plugin.unload()
del CALLS[:]
save()
print("RESULT " + json.dumps({"attached": attached, "after_unload": CALLS,
                              "receivers": [receivers_attached, route.receivers(route.beforeCommitChanges)]}),
      flush=True)
os._exit(0)
'''


def test_no_hook_runs_after_unload(tmp_path):
    """The child-process spy test: a save reaches the hooks while the plugin is loaded, and none after unload()."""
    script = tmp_path / "spy.py"
    script.write_text(SPY_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, output
    assert result["attached"] == ["_before_commit", "sweep"], output
    assert result["after_unload"] == [], output
    assert result["receivers"] == [1, 0], output
