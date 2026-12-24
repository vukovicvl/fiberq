# SPDX-License-Identifier: GPL-3.0-or-later
"""A cable's slack total follows QGIS's own slack edits (WP5-FU-18).

A cable stores the sum of its slack loops in ``slack_m`` and its length plus that sum in ``total_len_m``. FiberQ's
own slack commands (Place slack, Generate terminal slacks, Delete selected) wrote both, but a loop added, deleted,
measured again or moved to another cable with QGIS's own tools left the cable's figures as they were until another
loop was placed on that cable; so did FiberQ's Undo of a placement.

From FiberQ 1.8.0 the cable reference keeping (``core/link_sync.py``, a hook of the commit dispatcher) notes, at the
save of a slack layer, the cables whose slack the save changes, and re-totals them once the save went through: into
the session the user keeps open on the cable layer, unsaved, or else in one session of FiberQ's own per cable
layer, committed once. Only where layers are edited and saved one by one: in a transaction group a cable written
after a slack layer's save would crash QGIS or be lost, so there the hook says once per slack layer that the totals
do not follow. FiberQ's own slack commands re-total their cables themselves, once each (``fiberq_retotals``); Save
all re-totals what the user had changed and not saved once every layer has moved, and its own rewrite of the cable
references re-totals nothing (``relinking``).

The network is the one the figures were measured on: Underground cable C-1, 120.52 m on the ground, with loops of
40 m and 30 m (70 m, 190.52 m), and C-2, 42.84 m with none, in a GeoPackage, in QgsProject.instance() (which the
slack totals read), emptied around each test. The cables lie on the equator in Web Mercator, where a metre of the
map is a metre on the ground. The hooks are attached as initGui attaches them, with the plugin's slack manager; on
a tree before 1.8.0 the cable reference keeping takes none. The cases with the plugin started as QGIS starts it, in
transaction groups or with undo and redo, run in a child process each: a crash there takes the process with it.
"""
import contextlib
import os
import sqlite3

import pytest
from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsFeatureRequest, QgsGeometry, QgsLineSymbol, QgsPointXY, QgsProject, QgsSingleSymbolRenderer,
                       QgsVectorFileWriter, QgsVectorLayer)
from qgis.PyQt.QtWidgets import QMessageBox

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CABLE_FIELDS = ("field=naziv:string&field=duzina_m:double&field=slack_m:double&field=total_len_m:double"
                "&field=fiberq_uuid:string")
SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                "&field=cable_layer_id:string&field=cable_fid:integer&field=cable_uuid:string"
                "&field=napomena:string&field=fiberq_uuid:string")
BREAK_FIELDS = ("field=naziv:string&field=cable_layer_id:string&field=cable_fid:integer&field=distance_m:double"
                "&field=cable_uuid:string&field=fiberq_uuid:string")

#: The cables' lengths on the ground, in metres.
C1, C2 = 120.52, 42.84


# ---------------------------------------------------------------------------
# Fixtures, layers and QGIS's gestures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def canvas_not_rendering(qgis_canvas):
    """pytest-qgis's canvas draws QgsProject.instance()'s layers in a worker thread; a draw of a GeoPackage a test
    has just written, while the test edits it, can leave the test's own connection unable to read the file
    (tests/test_cable_links.py). No test here needs the canvas to draw."""
    qgis_canvas.setRenderFlag(False)
    yield
    qgis_canvas.setRenderFlag(True)


@pytest.fixture(autouse=True)
def quiet_dialogs(monkeypatch):
    """Delete selected and Generate end with a modal, which would wait for a click."""
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))


@pytest.fixture
def instance(qgis_app):
    """QgsProject.instance(), which the slack totals read, emptied around the test, with a real ellipsoid."""
    from fiberq.utils.measure import clear_cache

    prj = QgsProject.instance()
    prj.clear()
    prj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    prj.setEllipsoid("EPSG:7030")
    clear_cache()
    yield prj
    prj.clear()
    clear_cache()


def _plugin():
    """The plugin as FiberQ's own slack commands use it: its slack manager and its Undo, without initGui."""
    from fiberq.core.slack_manager import SlackManager
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.main_plugin import FiberQPlugin
    from support.fake_iface import FakeIface

    iface = FakeIface()
    plugin = FiberQPlugin.__new__(FiberQPlugin)
    plugin.iface = iface
    plugin.slack_manager = SlackManager(iface)
    plugin.undo_manager = FiberQUndoManager(iface)
    plugin.slack_manager.undo_manager = plugin.undo_manager
    return plugin


def _link_sync(project, plugin):
    """The cable reference keeping as initGui builds it, with the plugin's slack manager, read when it re-totals. A
    tree whose keeping takes no slack manager gets the keeping alone."""
    from fiberq.core.link_sync import LinkSync

    try:
        return LinkSync(project, slack_manager=lambda: plugin.slack_manager)
    except TypeError:
        return LinkSync(project)


@pytest.fixture
def hooked(instance):
    """The commit-time hooks initGui installs, in its order; the plugin FiberQ's commands run on."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync
    from fiberq.core.length_sync import LengthSync

    plugin = _plugin()
    plugin._link_sync = _link_sync(instance, plugin)
    hooks = [IdentitySync(instance), plugin._link_sync, LengthSync(instance)]
    for hook in hooks:
        hook.attach()
    dispatch = CommitDispatch(instance, hooks)
    dispatch.attach()
    yield plugin
    dispatch.detach()
    for hook in reversed(hooks):
        hook.detach()


@pytest.fixture
def retotals(monkeypatch):
    """Every call of the slack manager's re-total of the cables a save changed, as the sorted cables it was given;
    on a tree without it, none."""
    from fiberq.core.slack_manager import SlackManager

    calls = []
    real = getattr(SlackManager, "retotal_cables", None)

    def spy(self, cables, errors):
        calls.append(sorted(cables))
        return real(self, cables, errors)

    monkeypatch.setattr(SlackManager, "retotal_cables", spy, raising=False)
    return calls


def _feature(layer, geometry, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    return feature


def _line(x0, length):
    """A two-vertex cable on the equator, ``length`` metres long on the ground."""
    return QgsGeometry.fromPolylineXY([QgsPointXY(x0, 0.0), QgsPointXY(x0 + length, 0.0)])


def _point(x):
    return QgsGeometry.fromPointXY(QgsPointXY(x, 0.0))


def _table(path, table, geometry, fields, rows):
    """Write one table of the GeoPackage at ``path`` as QGIS writes one: ``rows`` = [(geometry, attributes)]."""
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), table, "memory")
    if rows:
        assert mem.dataProvider().addFeatures([_feature(mem, geom, **attrs) for geom, attrs in rows])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(path):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, str(path), QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written


def _open(project, path, table, name, top=False):
    """Add a table of the GeoPackage to the project, at the bottom of the legend or at its top."""
    layer = QgsVectorLayer("%s|layername=%s" % (path, table), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer, False)
    if top:
        project.layerTreeRoot().insertLayer(0, layer)
    else:
        project.layerTreeRoot().addLayer(layer)
    return layer


def _cable(naziv, x0, length, slack, uuid):
    return (_line(x0, length), {"naziv": naziv, "duzina_m": length, "slack_m": slack, "total_len_m": length + slack,
                                "fiberq_uuid": uuid})


def _loop(cables, fid, uuid, metres, own, x=0.0):
    return (_point(x), {"tip": "Terminal", "duzina_m": metres, "lokacija": "Objekat", "strana": "od",
                        "cable_layer_id": cables.id(), "cable_fid": fid, "cable_uuid": uuid, "napomena": own,
                        "fiberq_uuid": own})


class Network:
    """The network of the module docstring, or the ``cables`` and ``loops`` given, in the GeoPackage at ``path``:
    the two layers, and what their cables hold."""

    def __init__(self, project, path, cables=None, loops=None, slack_name="Optical slacks", slack_on_top=False):
        self.path = str(path)
        _table(path, "Underground_cables", "LineString", CABLE_FIELDS,
               cables or [_cable("C-1", 0.0, C1, 70.0, "u-c1"), _cable("C-2", 500.0, C2, 0.0, "u-c2")])
        self.cables = _open(project, path, "Underground_cables", "Underground cables")
        _table(path, "Optical_slack", "Point", SLACK_FIELDS,
               loops(self.cables) if loops else [_loop(self.cables, 1, "u-c1", 40.0, "s-40"),
                                                 _loop(self.cables, 1, "u-c1", 30.0, "s-30", x=C1)])
        self.slacks = _open(project, path, "Optical_slack", slack_name, top=slack_on_top)
        #: Every commit of the cable layer, as QGIS signals it.
        self.cable_commits = []
        self.cables.afterCommitChanges.connect(lambda: self.cable_commits.append(1))

    def loop(self, own):
        (fid,) = [feature.id() for feature in self.slacks.getFeatures() if feature["fiberq_uuid"] == own]
        return fid

    def cable(self, naziv):
        (feature,) = [feature for feature in self.cables.getFeatures() if feature["naziv"] == naziv]
        return feature

    def figures(self, naziv):
        """``(slack_m, total_len_m)`` of cable ``naziv`` as the layer reads it, its edit buffer included."""
        feature = self.cable(naziv)
        return (feature["slack_m"], feature["total_len_m"])

    def on_disk(self, naziv):
        """``(slack_m, total_len_m)`` of cable ``naziv`` as the GeoPackage holds it."""
        with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % self.path, uri=True)) as db:
            return db.execute('SELECT slack_m, total_len_m FROM "Underground_cables" WHERE naziv = ?',
                              (naziv,)).fetchone()


@pytest.fixture
def network(instance, hooked, tmp_path):
    return Network(instance, tmp_path / "network.gpkg")


def _figures(value):
    """``(slack, total)`` for pytest.approx, to the micrometre."""
    return pytest.approx(value, abs=1e-6)


def _delete(layer, fid):
    """QGIS's Delete Selected: one edit command around deleteFeature."""
    layer.beginEditCommand("Features deleted")
    assert layer.deleteFeature(fid)
    layer.endEditCommand()


def _change(layer, fid, **values):
    """QGIS's attribute table: one edit command around each changed value."""
    for name, value in values.items():
        layer.beginEditCommand("Attribute changed")
        assert layer.changeAttributeValue(fid, layer.fields().indexOf(name), value)
        layer.endEditCommand()


def _add(layer, geometry, **attrs):
    """QGIS's Add Feature: one edit command around addFeature."""
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(_feature(layer, geometry, **attrs))
    layer.endEditCommand()


def _save(layer):
    assert layer.commitChanges(), layer.commitErrors()


# ---------------------------------------------------------------------------
# QGIS's own slack edits, saved
# ---------------------------------------------------------------------------

def test_a_loop_deleted_with_qgis_retotals_its_cable_at_the_save(network):
    """The 30 m loop deleted with QGIS and saved: C-1 holds 40 m and 160.52 m in the file, written in one commit
    (before, 70 m and 190.52 m until another loop was placed on it)."""
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    _save(network.slacks)

    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))
    assert network.on_disk("C-2") == _figures((0.0, C2)), "the other cable is left alone"
    assert len(network.cable_commits) == 1


def _restyled_as_the_plugin_does(plugin):
    """The plugin's slack manager restyles a cable layer after it writes a slack total, as the plugin's constructor
    sets it up."""
    from fiberq.core.cable_manager import CableManager
    from fiberq.core.style_manager import StyleManager

    cable_manager = CableManager(plugin.iface, StyleManager(plugin.iface))
    plugin.slack_manager.set_cable_style_callback(cable_manager.stylize_cable_layer)


def _own_style(layer):
    """A style of the user's own on ``layer``: a single red line, no labels."""
    layer.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({"color": "255,0,0", "width": "1.3"})))
    layer.setLabelsEnabled(False)


def _style(layer):
    """``(renderer class, its colour or None, labels on)`` of ``layer``."""
    renderer = layer.renderer()
    symbol = renderer.symbol() if isinstance(renderer, QgsSingleSymbolRenderer) else None
    return (type(renderer).__name__, symbol.color().name() if symbol is not None else None, layer.labelsEnabled())


def test_a_qgis_save_of_a_slack_edit_leaves_the_users_own_cable_style(hooked, network):
    """The cable layer drawn with a style of the user's own, a single red line with no labels, and the plugin's
    cable restyle set up as the plugin sets it: the 30 m loop deleted with QGIS and saved re-totals C-1 and leaves
    the style as it was (before, every such save gave the layer FiberQ's own cable style and labels)."""
    _restyled_as_the_plugin_does(hooked)
    _own_style(network.cables)
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    _save(network.slacks)

    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0)), "premise: the save re-totals C-1"
    assert _style(network.cables) == ("QgsSingleSymbolRenderer", "#ff0000", False)


def test_a_qgis_save_of_a_slack_edit_still_restyles_a_memory_cable_layer(instance, hooked):
    """The same in memory layers: the re-total of C-1 restyles the cable layer once after it, as FiberQ's own
    slack commands restyle a memory layer for its labels, so the layer has FiberQ's cable style and labels."""
    _restyled_as_the_plugin_does(hooked)
    cables = _memory(instance, "Underground cables", "LineString", CABLE_FIELDS,
                     [_cable("C-1", 0.0, C1, 70.0, "u-c1"), _cable("C-2", 500.0, C2, 0.0, "u-c2")])
    slacks = _memory(instance, "Optical slacks", "Point", SLACK_FIELDS,
                     [_loop(cables, 1, "u-c1", 40.0, "s-40"), _loop(cables, 1, "u-c1", 30.0, "s-30", x=C1)])
    _own_style(cables)
    (fid,) = [feature.id() for feature in slacks.getFeatures() if feature["fiberq_uuid"] == "s-30"]
    assert slacks.startEditing()
    _delete(slacks, fid)
    _save(slacks)

    (c1,) = [feature for feature in cables.getFeatures() if feature["naziv"] == "C-1"]
    assert (c1["slack_m"], c1["total_len_m"]) == _figures((40.0, C1 + 40.0)), "premise: the save re-totals C-1"
    assert _style(cables) == ("QgsCategorizedSymbolRenderer", None, True)


def test_a_loop_measured_again_with_qgis_retotals_its_cable(network):
    """The 30 m loop's length typed as 50 m: 90 m and 210.52 m."""
    assert network.slacks.startEditing()
    _change(network.slacks, network.loop("s-30"), duzina_m=50.0)
    _save(network.slacks)

    assert network.on_disk("C-1") == _figures((90.0, C1 + 90.0))


def test_a_loop_moved_to_another_cable_retotals_both(network):
    """The 30 m loop's cable feature number typed as C-2's: the save names C-2 by its FiberQ ID too, and both cables
    are re-totalled in one commit, C-1 to 40 m and 160.52 m, C-2 to 30 m and 72.84 m."""
    assert network.slacks.startEditing()
    _change(network.slacks, network.loop("s-30"), cable_fid=network.cable("C-2").id())
    _save(network.slacks)

    moved = network.slacks.getFeature(network.loop("s-30"))
    assert (moved["cable_fid"], moved["cable_uuid"]) == (network.cable("C-2").id(), "u-c2"), "premise: kept by ID"
    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))
    assert network.on_disk("C-2") == _figures((30.0, C2 + 30.0))
    assert len(network.cable_commits) == 1


def test_a_loop_added_with_qgis_retotals_its_cable(network):
    """A 10 m loop added with QGIS's Add Feature, naming C-1 by its layer and feature number only: C-1 holds 80 m and
    200.52 m."""
    assert network.slacks.startEditing()
    _add(network.slacks, _point(60.0), tip="Terminal", duzina_m=10.0, cable_layer_id=network.cables.id(),
         cable_fid=network.cable("C-1").id())
    _save(network.slacks)

    assert network.on_disk("C-1") == _figures((80.0, C1 + 80.0))


def test_a_qgis_save_of_added_loops_reads_none_of_them_back_through_the_layer(network, monkeypatch):
    """Loops of 15 m and 20 m added to C-2 with QGIS's Add Feature and saved: the save keeps their cable references
    and notes C-2 from the rows as the edit buffer holds them, and reads none of the added rows back through the
    layer, a request that opens the data source (before, both steps read them so). C-2 holds 35 m."""
    assert network.slacks.startEditing()
    for metres, own in ((15.0, "s-15"), (20.0, "s-20")):
        _add(network.slacks, _point(500.0), tip="Terminal", duzina_m=metres, cable_layer_id=network.cables.id(),
             cable_fid=network.cable("C-2").id(), cable_uuid="u-c2", fiberq_uuid=own)
    reads = []
    real = QgsVectorLayer.getFeatures

    def counted(self, *args, **kwargs):
        if args and isinstance(args[0], QgsFeatureRequest) and args[0].filterFids():
            reads.append((self.id(), sorted(args[0].filterFids())))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(QgsVectorLayer, "getFeatures", counted)
    _save(network.slacks)
    monkeypatch.undo()

    assert network.on_disk("C-2") == _figures((35.0, C2 + 35.0)), "premise: the save re-totals C-2"
    assert [fids for layer_id, fids in reads if layer_id == network.slacks.id() and min(fids) < 0] == []


def test_a_reference_changed_to_name_the_same_cable_retotals_no_cable(network, retotals):
    """A loop's Cable FiberQ UUID cleared, its note changed and its point moved: its layer and feature number still
    name C-1, so the save changed no slack total and no cable is re-totalled."""
    fid = network.loop("s-40")
    assert network.slacks.startEditing()
    _change(network.slacks, fid, cable_uuid=None, napomena="moved")
    assert network.slacks.changeGeometry(fid, _point(5.0))
    _save(network.slacks)

    saved = network.slacks.getFeature(fid)
    assert (saved["cable_fid"], saved["napomena"]) == (network.cable("C-1").id(), "moved"), "premise: saved"
    assert (retotals, network.cable_commits) == ([], [])
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))


def test_a_refused_save_leaves_nothing_for_the_next_save(network, retotals):
    """A save the GeoPackage refuses (the 30 m loop measured as 35 m and given the 40 m loop's note, under a UNIQUE
    index on the note), then Discard; a delete undone, and a 10 m loop added on C-2 and saved: only C-2 is
    re-totalled. What the refused save noted is not carried into the next one."""
    with contextlib.closing(sqlite3.connect(network.path)) as db:
        db.execute('CREATE UNIQUE INDEX one_note ON "Optical_slack" (napomena)')
        db.commit()
    assert network.slacks.startEditing()
    _change(network.slacks, network.loop("s-30"), duzina_m=35.0, napomena="s-40")
    assert not network.slacks.commitChanges(), "premise: the UNIQUE index refuses the save"
    assert network.slacks.rollBack()
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    network.slacks.undoStack().undo()
    _add(network.slacks, _point(510.0), tip="Terminal", duzina_m=10.0, cable_layer_id=network.cables.id(),
         cable_fid=network.cable("C-2").id(), napomena="s-10")
    _save(network.slacks)

    assert retotals == [[(network.cables.id(), network.cable("C-2").id())]]
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))
    assert network.on_disk("C-2") == _figures((10.0, C2 + 10.0))


def test_a_users_open_cable_session_takes_the_new_total_unsaved(network):
    """The user is renaming C-1, unsaved, when a QGIS delete of the 30 m loop is saved: the new figures join their
    session beside their own edit and wait for their save; the file keeps the old ones until then."""
    assert network.cables.startEditing()
    _change(network.cables, network.cable("C-1").id(), naziv="C-1 north")
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    _save(network.slacks)

    assert network.cables.isEditable(), "the user's session stays open"
    assert network.figures("C-1 north") == _figures((40.0, C1 + 40.0))
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))
    _save(network.cables)
    assert network.on_disk("C-1 north") == _figures((40.0, C1 + 40.0))


def _save_all_edits(project):
    """QGIS's Save All Layer Edits: the editable, modified layers in legend order, each saved with
    commitChanges(False) unless it is no longer modified when its turn comes (as tests/test_commit_dispatch.py
    runs it)."""
    nodes = [node.layer() for node in project.layerTreeRoot().findLayers()]
    for layer in [lyr for lyr in nodes if lyr.isEditable() and lyr.isModified()]:
        if layer.isEditable() and layer.isModified():
            assert layer.commitChanges(False), layer.commitErrors()


@pytest.mark.parametrize("case", ["slack_layer_above", "cable_layer_above", "cable_layer_unmodified"])
def test_qgis_save_all_edits_saves_the_new_total_with_a_modified_cable_layer_below(instance, hooked, tmp_path, case):
    """The user has C-2 renamed in the cable layer, or the cable layer in edit mode with nothing changed, and the
    30 m loop deleted, when they save all layers' edits. The new total is written into the open cable session at the
    slack layer's save: the same pass saves it only when the cable layer was modified and comes after the slack
    layer in the legend; otherwise it waits in the cable session for the next save."""
    network = Network(instance, tmp_path / "network.gpkg", slack_on_top=case == "slack_layer_above")
    assert network.cables.startEditing()
    if case != "cable_layer_unmodified":
        _change(network.cables, network.cable("C-2").id(), naziv="C-2 east")
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))

    _save_all_edits(instance)

    saved = (40.0, C1 + 40.0) if case == "slack_layer_above" else (70.0, C1 + 70.0)
    assert network.on_disk("C-1") == _figures(saved)
    assert network.figures("C-1") == _figures((40.0, C1 + 40.0)), "in the cable session"
    network.cables.rollBack()


def test_one_qgis_save_of_loops_on_fifty_cables_makes_one_cable_commit(instance, hooked, tmp_path):
    """Fifty cables with a 20 m loop each, every loop deleted with QGIS and saved at once: one commit of the cable
    layer re-totals all fifty."""
    network = Network(instance, tmp_path / "fifty.gpkg",
                      cables=[_cable("C-%d" % n, 200.0 * n, 100.0, 20.0, "u-%d" % n) for n in range(1, 51)],
                      loops=lambda cables: [_loop(cables, n, "u-%d" % n, 20.0, "s-%d" % n, x=200.0 * n)
                                            for n in range(1, 51)])
    assert network.slacks.startEditing()
    assert network.slacks.deleteFeatures([feature.id() for feature in network.slacks.getFeatures()])
    _save(network.slacks)

    assert len(network.cable_commits) == 1
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % network.path, uri=True)) as db:
        stored = db.execute('SELECT slack_m, total_len_m FROM "Underground_cables"').fetchall()
    assert len(stored) == 50
    assert all(row == _figures((0.0, 100.0)) for row in stored), stored


def test_a_layer_renamed_into_optical_slacks_is_followed_from_its_next_save(instance, hooked, tmp_path):
    """A slack table added under a name of its own is no slack layer: a QGIS delete saved there leaves C-1 as it was.
    Renamed "Optical slacks", its next save re-totals C-1 from the loop left, measured again as 45 m."""
    network = Network(instance, tmp_path / "renamed.gpkg", slack_name="slacks_from_the_survey")
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    _save(network.slacks)
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0)), "premise: not a slack layer by its name"

    network.slacks.setName("Optical slacks")
    assert network.slacks.startEditing()
    _change(network.slacks, network.loop("s-40"), duzina_m=45.0)
    _save(network.slacks)

    assert network.on_disk("C-1") == _figures((45.0, C1 + 45.0))


# ---------------------------------------------------------------------------
# FiberQ's own slack commands: each cable once
# ---------------------------------------------------------------------------

def _place_slack(plugin, network, naziv, metres=20):
    """FiberQ's Place slack at the start of cable ``naziv``, as a click there places it."""
    from fiberq.tools.slack_tool import SlackPlaceTool
    from fiberq.utils.errors import OperationErrors

    tool = SlackPlaceTool.__new__(SlackPlaceTool)
    tool.iface = plugin.iface
    tool.plugin = plugin
    tool.canvas = None
    tool.params = {"tip": "Terminal", "duzina_m": metres, "lokacija": "Objekat"}
    cable = network.cable(naziv)
    start = QgsPointXY(cable.geometry().asPolyline()[0])
    tool._resolve = lambda point: (network.cables, cable, "od", start)
    tool._nearest_node = lambda point: (None, None, None)
    with OperationErrors("Place slack", plugin.iface) as errors:
        tool._place_slack(start, errors)
    assert errors.problems == []


def test_fiberq_undo_of_a_placement_puts_the_total_back(hooked, network):
    """Place slack puts a 20 m loop on C-1 (90 m, 210.52 m); FiberQ's Undo deletes it and saves, and C-1 is back at
    70 m and 190.52 m (before, it kept 90 m)."""
    _place_slack(hooked, network, "C-1")
    assert network.on_disk("C-1") == _figures((90.0, C1 + 90.0)), "premise: Place slack re-totals"

    assert hooked.undo_manager.undo() is True

    assert network.slacks.featureCount() == 2
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))


def test_fiberq_undo_into_an_open_slack_session_leaves_the_total_to_the_save(hooked, network):
    """Place slack puts a 20 m loop on C-1 (90 m, 210.52 m); FiberQ's Undo then deletes it while the user has the
    slack layer in edit mode: the delete joins their session, C-1 keeps 90 m and 210.52 m until they save it, and
    then holds 70 m and 190.52 m (before, it kept 90 m)."""
    _place_slack(hooked, network, "C-1")
    assert network.on_disk("C-1") == _figures((90.0, C1 + 90.0)), "premise: Place slack re-totals"
    assert network.slacks.startEditing()

    assert hooked.undo_manager.undo() is True

    assert network.slacks.isModified() and network.slacks.featureCount() == 2, "premise: in the user's session"
    assert network.on_disk("C-1") == _figures((90.0, C1 + 90.0)), "nothing written before their save"
    _save(network.slacks)
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))


def test_place_slack_retotals_its_cable_and_a_cable_its_save_carried_once_each(hooked, network, retotals):
    """The user has deleted the 30 m loop with QGIS and not saved when Place slack puts a 20 m loop on C-2: its save
    carries the delete. C-2 is re-totalled by Place slack (20 m, 62.84 m) and C-1 once the command is over (40 m,
    160.52 m), each once."""
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))

    _place_slack(hooked, network, "C-2")

    assert network.on_disk("C-2") == _figures((20.0, C2 + 20.0))
    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))
    assert retotals == [[(network.cables.id(), network.cable("C-1").id())]], "C-2 is Place slack's own"
    assert len(network.cable_commits) == 2


def test_generate_terminal_slacks_retotals_each_cable_once(hooked, network, retotals):
    """Generate terminal slacks on both cables: four 20 m loops, one commit of the cable layer, and nothing
    re-totalled again once it is over."""
    network.cables.selectAll()

    hooked.slack_manager.generate_terminal_slack_for_selected()

    assert network.slacks.featureCount() == 6
    assert network.on_disk("C-1") == _figures((110.0, C1 + 110.0))
    assert network.on_disk("C-2") == _figures((40.0, C2 + 40.0))
    assert len(network.cable_commits) == 1
    assert retotals == []


def test_generate_terminal_slacks_resolves_no_reference_to_a_cable_it_retotalled(hooked, network, monkeypatch):
    """Generate terminal slacks on both cables re-totals C-1 and C-2 itself, and its save notes references to them
    by their FiberQ IDs: when it closes, none of those is resolved again (before, each was resolved first and only
    then left out)."""
    from fiberq.core import cable_links

    resolved = []
    real = cable_links.resolve_links

    def counted(project, links, *args, **kwargs):
        resolved.extend(links.values())
        return real(project, links, *args, **kwargs)

    monkeypatch.setattr(cable_links, "resolve_links", counted)
    network.cables.selectAll()

    hooked.slack_manager.generate_terminal_slack_for_selected()

    assert network.on_disk("C-2") == _figures((40.0, C2 + 40.0)), "premise: Generate re-totals C-2 itself"
    assert sorted(link for link in resolved if link[0] in ("u-c1", "u-c2")) == []


def test_delete_selected_retotals_its_cable_once(hooked, network, retotals):
    """Delete selected of the 30 m loop, the slack layer not in edit mode: FiberQ saves the delete and re-totals
    C-1 once, in one commit of the cable layer."""
    network.slacks.selectByIds([network.loop("s-30")])

    hooked.delete_selected()

    assert network.slacks.featureCount() == 1
    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))
    assert len(network.cable_commits) == 1
    assert retotals == []


@pytest.mark.parametrize("then", ["discard", "save"])
def test_delete_selected_in_an_open_session_leaves_the_total_to_the_save(hooked, network, then):
    """Delete selected of the 30 m loop while the user has the slack layer in edit mode: the delete joins their
    session and C-1 is not written. Discard brings the loop back with the total as it was, 70 m and 190.52 m
    (before, Delete selected had already saved 40 m and 160.52 m on C-1); their save re-totals it."""
    assert network.slacks.startEditing()
    network.slacks.selectByIds([network.loop("s-30")])

    hooked.delete_selected()

    assert network.cable_commits == [], "no cable written before the user's save"
    if then == "discard":
        assert network.slacks.rollBack()
        assert network.slacks.featureCount() == 2
        assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))
    else:
        _save(network.slacks)
        assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))


# ---------------------------------------------------------------------------
# One slack table read by two layers
# ---------------------------------------------------------------------------

def _paste_layer(project, layer):
    """QGIS's Copy Layer then Paste Layer/Group of ``layer``, as QGIS makes them (a layer definition written, then read
    into the project): a second layer of the same name reading the same table."""
    from qgis.core import QgsLayerDefinition, QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument

    before = set(project.mapLayers())
    document = QDomDocument("qgis-layer-definition")
    context = QgsReadWriteContext()
    context.setPathResolver(project.pathResolver())
    written = QgsLayerDefinition.exportLayerDefinition(
        document, [project.layerTreeRoot().findLayer(layer.id())], context)
    assert written[0] if isinstance(written, tuple) else written
    read = QgsLayerDefinition.loadLayerDefinition(document, project, project.layerTreeRoot(), context)
    assert read[0] if isinstance(read, tuple) else read
    (pasted,) = [project.mapLayer(layer_id) for layer_id in set(project.mapLayers()) - before]
    assert (pasted.name(), pasted.source()) == (layer.name(), layer.source())
    return pasted


def _d4(project):
    """Validate's rule D4: ``[(cable, message)]``."""
    from fiberq.core import validation_manager as vm
    from fiberq.core import validation_rules as vr

    result = vm.run_validation(project, rules=[rule for rule in vr.RULES if rule.id == "D4"])
    assert not result.rule_errors, result.rule_errors
    return [(issue.feature_id, issue.message) for issue in result.issues]


#: FiberQ's slack commands, and QGIS's own delete saved, with the slack table read by a second layer:
#: ``(command, the layer the loop is picked in)``.
TWICE = [("Delete selected", "the first"), ("Delete selected", "the pasted"), ("QGIS's delete", "the first"),
         ("QGIS's delete", "the pasted"), ("Place slack", ""), ("Generate", "")]


@pytest.mark.parametrize("command, picked", TWICE, ids=["-".join(filter(None, case)) for case in TWICE])
def test_a_slack_layer_pasted_into_the_project_again_counts_each_loop_once(
        instance, hooked, network, command, picked):
    """The slack layer copied and pasted with QGIS's Copy Layer and Paste Layer/Group: two layers named Optical slacks
    read the one table, and each command counts each loop once. Delete selected of the 30 m loop and QGIS's delete
    of it saved leave C-1 40 m, 160.52 m, whichever of the two layers it was picked in; Place slack of 20 m on C-1
    leaves 90 m, 210.52 m; Generate terminal slacks on both cables 110 m, 230.52 m and 40 m, 82.84 m; and
    Validate's D4 finds the totals right. Before, every loop counted once for each layer: the commands left C-1
    80 m, 180 m and 220 m."""
    pasted = _paste_layer(instance, network.slacks)
    layer = pasted if picked == "the pasted" else network.slacks

    if command == "Delete selected":
        layer.selectByIds([network.loop("s-30")])
        hooked.delete_selected()
    elif command == "QGIS's delete":
        assert layer.startEditing()
        _delete(layer, network.loop("s-30"))
        _save(layer)
    elif command == "Place slack":
        _place_slack(hooked, network, "C-1")
    else:
        network.cables.selectAll()
        hooked.slack_manager.generate_terminal_slack_for_selected()

    expected = {"Place slack": (90.0, 0.0), "Generate": (110.0, 40.0)}.get(command, (40.0, 0.0))
    assert network.on_disk("C-1") == _figures((expected[0], C1 + expected[0]))
    assert network.on_disk("C-2") == _figures((expected[1], C2 + expected[1]))
    assert _d4(instance) == []


# ---------------------------------------------------------------------------
# Save all
# ---------------------------------------------------------------------------

class _Bar:
    def __init__(self):
        self.successes, self.warnings, self.notes = [], [], []

    def pushWarning(self, _title, text):
        self.warnings.append(text)

    def pushCritical(self, _title, text):
        self.warnings.append(text)

    def pushSuccess(self, _title, text):
        self.successes.append(text)

    def pushInfo(self, _title, text):
        self.notes.append(text)

    def pushMessage(self, _title, text, level=None, duration=-1):
        self.notes.append(text)


class _Iface:
    """What Save all asks of QGIS's iface."""

    def __init__(self):
        self.bar = _Bar()
        self.iface = self
        self.action_auto_gpkg = None

    def messageBar(self):
        return self.bar

    def mainWindow(self):
        return None


def _save_all(monkeypatch, target):
    """FiberQ's Save all layers to GeoPackage, the file dialog answered with ``target``; the message bar."""
    from fiberq.core import export_manager

    monkeypatch.setattr(export_manager.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *args, **kwargs: (str(target), "")))
    iface = _Iface()
    export_manager.ExportManager(iface).save_all_layers_to_gpkg()
    return iface.bar


def _memory(project, name, geometry, fields, rows):
    layer = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    assert layer.dataProvider().addFeatures([_feature(layer, geom, **attrs) for geom, attrs in rows])[0]
    project.addMapLayer(layer)
    return layer


def _gap(project, cable_uuid):
    """Memory cables C-1 to C-4 with C-2 deleted, so a save into a GeoPackage numbers C-3 (3) as 2 and C-4 (4) as
    3. C-3 has a 30 m loop naming it by feature number and ``cable_uuid``; C-4 has none, and a total typed by hand.
    The two layers."""
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [_cable("C-1", 0.0, 100.0, 0.0, "u-c1"), _cable("C-2", 200.0, 100.0, 0.0, "u-c2"),
                      _cable("C-3", 400.0, C1, 30.0, "u-c3"), _cable("C-4", 600.0, C2, 99.0, "u-c4")])
    assert cables.dataProvider().deleteFeatures([2])
    slacks = _memory(project, "Optical slacks", "Point", SLACK_FIELDS, [_loop(cables, 3, cable_uuid, 30.0, "s-30")])
    return cables, slacks


def _numbered(cables, naziv):
    (feature,) = [feature for feature in cables.getFeatures() if feature["naziv"] == naziv]
    return feature


@pytest.mark.parametrize("cable_uuid", ["u-c3", None], ids=["by_its_cable_fiberq_id", "by_feature_number_alone"])
def test_save_all_retotals_no_cable_for_naming_the_loops_cables_again(
        instance, hooked, tmp_path, monkeypatch, cable_uuid, retotals):
    """Save all of a memory project numbers C-3 again and rewrites its loop's cable reference to the new number:
    that changes no slack, so no cable is re-totalled, and C-4's total typed by hand stays as it was, as it always
    did through Save all."""
    cables, slacks = _gap(instance, cable_uuid)

    bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    assert bar.warnings == [] and len(bar.successes) == 1, (bar.successes, bar.warnings)
    assert (_numbered(cables, "C-3").id(), _numbered(cables, "C-4").id()) == (2, 3), "premise: numbered again"
    assert next(slacks.getFeatures())["cable_fid"] == 2, "premise: the loop's reference was rewritten"
    assert retotals == []
    assert (_numbered(cables, "C-3")["slack_m"], _numbered(cables, "C-4")["slack_m"]) == (30.0, 99.0)


@pytest.mark.parametrize("cable_uuid", ["u-c3", None], ids=["by_its_cable_fiberq_id", "by_feature_number_alone"])
def test_save_all_retotals_a_loop_deleted_with_qgis_on_the_cable_it_named(
        instance, hooked, tmp_path, monkeypatch, cable_uuid):
    """The user has deleted C-3's loop with QGIS and not saved when Save all runs: its commit saves the delete, and
    once every layer has moved, C-3 is re-totalled under its new number (0 m, 120.52 m), while C-4, which took
    C-3's old number, keeps the total typed by hand. A loop that named C-3 by feature number alone follows it
    through the FiberQ ID C-3 had at that number before the move."""
    cables, slacks = _gap(instance, cable_uuid)
    assert slacks.startEditing()
    _delete(slacks, 1)

    bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    assert bar.warnings == [] and len(bar.successes) == 1, (bar.successes, bar.warnings)
    assert (_numbered(cables, "C-3").id(), _numbered(cables, "C-4").id()) == (2, 3), "premise: numbered again"
    three, four = _numbered(cables, "C-3"), _numbered(cables, "C-4")
    assert (three["slack_m"], three["total_len_m"]) == _figures((0.0, C1))
    assert (four["slack_m"], four["total_len_m"]) == _figures((99.0, C2 + 99.0))


def _auto_save_on(monkeypatch, target):
    """Auto save to GeoPackage ticked, ``target`` the project's GeoPackage: its memory layers move there."""
    from fiberq.ui.routing_ui import RoutingUI

    class _Button:
        def blockSignals(self, _value):
            return False

        def setChecked(self, _value):
            pass

    core = _Iface()
    core.action_auto_gpkg = _Button()
    ui = RoutingUI.__new__(RoutingUI)
    ui.core = core
    ui._auto_gpkg_connected = False
    monkeypatch.setattr(RoutingUI, "_project_gpkg_path", lambda self: str(target))
    try:
        ui._toggle_auto_gpkg(True)
    finally:
        with contextlib.suppress(TypeError):
            QgsProject.instance().layerWasAdded.disconnect(ui._on_layer_added_auto_gpkg)
    return core.bar


def _references(layer):
    """``{FiberQ ID: (cable layer id, cable fid, Cable FiberQ UUID)}`` of the rows of a slack or break layer."""
    return {feature["fiberq_uuid"]: (feature["cable_layer_id"], feature["cable_fid"], feature["cable_uuid"])
            for feature in layer.getFeatures()}


def _b1_to_b3(project):
    """Validate's rules B1, B2 and B3: ``[(rule, layer, fid, message)]``."""
    from fiberq.core import validation_manager as vm
    from fiberq.core import validation_rules as vr

    result = vm.run_validation(project, rules=[rule for rule in vr.RULES if rule.id in ("B1", "B2", "B3")])
    assert not result.rule_errors, result.rule_errors
    return [(issue.rule_id, issue.layer_name, issue.feature_id, issue.message) for issue in result.issues]


@pytest.mark.parametrize("path", ["save_all", "auto_save_on"])
def test_save_all_saves_the_unsaved_loops_and_breaks_before_it_numbers_their_cables_again(
        path, instance, hooked, tmp_path, monkeypatch):
    """Memory 'Aerial cables' C-1 to C-4 with C-2 deleted: a save into a GeoPackage numbers C-3 (3) as 2 and C-4 as
    3. The layer ids of 'Aerial cables' sort before those of 'Fiber break' and 'Optical slacks', and the project
    lists its layers in that order. Saved: a 20 m loop and a break on C-3 and a 15 m loop on C-1, by both
    references, the 15 m loop lying on C-3. Unsaved, as QGIS's own tools leave them: a 10 m loop and a break added
    naming C-3 by its feature number alone, and the 15 m loop's cable feature number typed from C-1 to C-3, the
    cable it lies on. Save all, or Auto save switched on, saves every layer before it moves any: each loop and
    break names C-3 by its new number and its FiberQ ID, C-3 is re-totalled to 45 m and C-1 to 0 m, C-4 keeps 0 m,
    nothing is reported and Validate finds nothing (before, the cables moved first, so the save gave the three
    rows C-4's FiberQ ID, C-4 took the 25 m, C-3 kept 20 m, and the save warned of the conflict its own write
    made)."""
    cables = _memory(instance, "Aerial cables", "LineString", CABLE_FIELDS,
                     [_cable("C-1", 0.0, 100.0, 15.0, "u-c1"), _cable("C-2", 200.0, 100.0, 0.0, "u-c2"),
                      _cable("C-3", 400.0, C1, 20.0, "u-c3"), _cable("C-4", 600.0, C2, 0.0, "u-c4")])
    assert cables.dataProvider().deleteFeatures([2])
    slacks = _memory(instance, "Optical slacks", "Point", SLACK_FIELDS,
                     [_loop(cables, 3, "u-c3", 20.0, "s-old", x=400.0),
                      _loop(cables, 1, "u-c1", 15.0, "s-one", x=480.0)])
    breaks = _memory(instance, "Fiber break", "Point", BREAK_FIELDS,
                     [(_point(450.0), {"naziv": "Fiber break", "cable_layer_id": cables.id(), "cable_fid": 3,
                                       "cable_uuid": "u-c3", "distance_m": 50.0, "fiberq_uuid": "b-old"})])
    assert [layer.name() for layer in instance.mapLayers().values()][0] == "Aerial cables", "premise: moved first"
    assert slacks.startEditing() and breaks.startEditing()
    _add(slacks, _point(400.0 + C1), tip="Terminal", duzina_m=10.0, lokacija="Objekat", strana="do",
         cable_layer_id=cables.id(), cable_fid=3, fiberq_uuid="s-new")
    (one,) = [feature.id() for feature in slacks.getFeatures() if feature["fiberq_uuid"] == "s-one"]
    _change(slacks, one, cable_fid=3)
    _add(breaks, _point(460.0), naziv="Fiber break", cable_layer_id=cables.id(), cable_fid=3, distance_m=60.0,
         fiberq_uuid="b-new")
    target = tmp_path / "saved.gpkg"

    if path == "save_all":
        bar = _save_all(monkeypatch, target)
        assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    else:
        bar = _auto_save_on(monkeypatch, target)
        assert bar.successes == ["Autosave on GeoPackage."], (bar.successes, bar.warnings)

    assert (_numbered(cables, "C-3").id(), _numbered(cables, "C-4").id()) == (2, 3), "premise: numbered again"
    assert not slacks.isEditable() and not breaks.isEditable(), "premise: the edits were saved"
    on_c3 = (cables.id(), 2, "u-c3")
    assert _references(slacks) == {"s-old": on_c3, "s-new": on_c3, "s-one": on_c3}
    assert _references(breaks) == {"b-old": on_c3, "b-new": on_c3}
    one, three, four = (_numbered(cables, naziv) for naziv in ("C-1", "C-3", "C-4"))
    assert (three["slack_m"], three["total_len_m"]) == _figures((45.0, C1 + 45.0))
    assert (one["slack_m"], one["total_len_m"]) == _figures((0.0, 100.0))
    assert (four["slack_m"], four["total_len_m"]) == _figures((0.0, C2))
    assert bar.warnings == []
    assert _b1_to_b3(instance) == []


# ---------------------------------------------------------------------------
# The caller context and relinking (new API)
# ---------------------------------------------------------------------------

def test_relinking_notes_no_slack_edit(hooked, network):
    """New API: a save inside ``relinking()`` re-totals nothing; the same kind of edit saved outside it does."""
    from fiberq.core.link_sync import relinking

    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    with relinking():
        _save(network.slacks)
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))

    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-40"))
    _save(network.slacks)
    assert network.on_disk("C-1") == _figures((0.0, C1))


def test_the_caller_context_retotals_when_the_outermost_one_closes(hooked, network):
    """New API: a save inside ``fiberq_retotals()``, nested, is re-totalled when the outermost one closes; a cable
    noted as re-totalled there (``note_retotalled``) is left alone."""
    from fiberq.core.link_sync import fiberq_retotals, note_retotalled

    with fiberq_retotals():
        with fiberq_retotals():
            assert network.slacks.startEditing()
            _delete(network.slacks, network.loop("s-30"))
            _save(network.slacks)
        assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0)), "still inside"
    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))

    with fiberq_retotals():
        assert network.slacks.startEditing()
        _delete(network.slacks, network.loop("s-40"))
        _save(network.slacks)
        note_retotalled(network.cables.id(), network.cable("C-1").id(), "u-c1")
    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0)), "noted as done"


def test_a_stale_pair_of_a_retotalled_cable_still_retotals_the_cable_its_id_names(instance, hooked, tmp_path):
    """C-2 with loops of 20 m and 15 m, 35 m, the 20 m loop's stored pair still naming C-1 (feature 1) and its Cable
    FiberQ UUID C-2. Inside ``fiberq_retotals()``, with C-1 noted as re-totalled, that loop deleted with QGIS and
    saved: when the context closes, C-2, which the loop's FiberQ ID names, holds 15 m. A reference is left out
    unresolved only for its own FiberQ ID, or for its pair when it has none."""
    from fiberq.core.link_sync import fiberq_retotals, note_retotalled

    network = Network(instance, tmp_path / "stale.gpkg",
                      cables=[_cable("C-1", 0.0, C1, 70.0, "u-c1"), _cable("C-2", 500.0, C2, 35.0, "u-c2")],
                      loops=lambda cables: [_loop(cables, 1, "u-c1", 40.0, "s-40"),
                                            _loop(cables, 1, "u-c1", 30.0, "s-30", x=C1),
                                            _loop(cables, 1, "u-c2", 20.0, "s-20", x=500.0),
                                            _loop(cables, 2, "u-c2", 15.0, "s-15", x=500.0 + C2)])
    assert network.cable("C-1").id() == 1, "premise: the 20 m loop's pair names C-1"

    with fiberq_retotals():
        note_retotalled(network.cables.id(), network.cable("C-1").id(), "u-c1")
        assert network.slacks.startEditing()
        _delete(network.slacks, network.loop("s-20"))
        _save(network.slacks)
        assert network.on_disk("C-2") == _figures((35.0, C2 + 35.0)), "still inside"

    assert network.on_disk("C-2") == _figures((15.0, C2 + 15.0))
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))


def test_the_caller_context_closes_whatever_its_block_raises(hooked, network):
    """New API: an exception inside ``fiberq_retotals()`` still closes it, so the next save re-totals at once."""
    from fiberq.core.link_sync import fiberq_retotals

    with pytest.raises(RuntimeError):
        with fiberq_retotals():
            raise RuntimeError("the command failed")
    assert network.slacks.startEditing()
    _delete(network.slacks, network.loop("s-30"))
    _save(network.slacks)

    assert network.on_disk("C-1") == _figures((40.0, C1 + 40.0))


def test_after_detach_closing_the_context_retotals_nothing(hooked, network, retotals):
    """New API: the cable reference keeping detached (the plugin unloaded) while a save inside ``fiberq_retotals()``
    waits: closing it re-totals nothing."""
    from fiberq.core.link_sync import LinkSync, fiberq_retotals

    with fiberq_retotals():
        assert network.slacks.startEditing()
        _delete(network.slacks, network.loop("s-30"))
        _save(network.slacks)
        hooked._link_sync.detach()
        assert LinkSync.current is None
    assert retotals == []
    assert network.on_disk("C-1") == _figures((70.0, C1 + 70.0))


def test_a_retotal_with_no_slack_layer_adds_no_layer_and_no_column(hooked, tmp_path):
    """New API: re-totalling a cable noted at the save of a slack layer that has left the project, and with it the
    project's last slack layer (``LinkSync.retotal_noted``), adds no slack layer to the project and no column to the
    cable layer, which has no FiberQ ID column, and leaves the cable's figures as they were."""
    project = QgsProject.instance()
    path = tmp_path / "cables.gpkg"
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS.replace("&field=fiberq_uuid:string", ""),
           [(_line(0.0, C1), {"naziv": "C-1", "duzina_m": C1, "slack_m": 70.0, "total_len_m": C1 + 70.0})])
    cables = _open(project, path, "Underground_cables", "Underground cables")
    layers, columns = sorted(project.mapLayers()), cables.fields().names()

    written = hooked._link_sync.retotal_noted([("a slack layer that has left", {("", cables.id(), 1)})])

    assert written == 0
    assert (sorted(project.mapLayers()), cables.fields().names()) == (layers, columns)
    feature = next(cables.getFeatures())
    assert (feature["slack_m"], feature["total_len_m"]) == _figures((70.0, C1 + 70.0))


# ---------------------------------------------------------------------------
# Every edit mode, with the plugin started as QGIS starts it, in a child process
# ---------------------------------------------------------------------------

DRIVER = r'''
import contextlib
import json
import logging
import os
import sqlite3
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

# A window would wait for a click until the time limit: each is recorded and printed instead.
DIALOGS = []


def dialog(kind, *args):
    DIALOGS.append([kind] + [str(arg) for arg in args[1:3]])
    print("DIALOG", kind, args[1:3], flush=True)


for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: dialog(_k, *a)))

from support.fake_iface import FakeIface
from fiberq.core import link_sync
from fiberq.core.slack_manager import SlackManager
from fiberq.main_plugin import FiberQPlugin

CASE = @@CASE@@
PATH = os.path.join(os.getcwd(), "network.gpkg")
C1, C2 = 120.52, 42.84
WARNINGS = []
LINES = []


class Warnings(logging.Handler):
    def emit(self, record):
        WARNINGS.append(record.getMessage())


link_sync.logger.addHandler(Warnings(logging.WARNING))

# Every write of a cable's slack total, by the method that made it.
WRITES = []
for _name in ("recompute_slack_for_cable", "retotal_cables"):
    _real = getattr(SlackManager, _name, None)
    if _real is not None:
        def _spy(self, *a, _real=_real, _name=_name, **k):
            WRITES.append(_name)
            return _real(self, *a, **k)
        setattr(SlackManager, _name, _spy)


def table(name, geometry, fields, rows):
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


def line(x0, length):
    return QgsGeometry.fromPolylineXY([QgsPointXY(x0, 0.0), QgsPointXY(x0 + length, 0.0)])


def point(x):
    return QgsGeometry.fromPointXY(QgsPointXY(x, 0.0))


def load(table_name, name):
    layer = QgsVectorLayer("%s|layername=%s" % (PATH, table_name), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer)
    return layer


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
table("Underground_cables", "LineString",
      "field=naziv:string&field=duzina_m:double&field=slack_m:double&field=total_len_m:double"
      "&field=fiberq_uuid:string",
      [(line(0.0, C1), {"naziv": "C-1", "duzina_m": C1, "slack_m": 70.0, "total_len_m": C1 + 70.0,
                        "fiberq_uuid": "u-c1"}),
       (line(500.0, C2), {"naziv": "C-2", "duzina_m": C2, "slack_m": 0.0, "total_len_m": C2,
                          "fiberq_uuid": "u-c2"})])
table("Poles", "Point", "field=naziv:string&field=fiberq_uuid:string",
      [(point(-10.0), {"naziv": "P-1", "fiberq_uuid": "u-p1"})])

# The plugin as QGIS starts it. Its schema migration runs from a timer that never fires here.
FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()

cables = load("Underground_cables", "Underground cables")
table("Optical_slack", "Point",
      "field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
      "&field=cable_layer_id:string&field=cable_fid:integer&field=cable_uuid:string&field=napomena:string"
      "&field=fiberq_uuid:string",
      [(point(0.0), {"tip": "Terminal", "duzina_m": 40.0, "lokacija": "Objekat", "strana": "od",
                     "cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": "u-c1", "napomena": "s-40",
                     "fiberq_uuid": "s-40"}),
       (point(C1), {"tip": "Terminal", "duzina_m": 30.0, "lokacija": "Objekat", "strana": "do",
                    "cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": "u-c1", "napomena": "s-30",
                    "fiberq_uuid": "s-30"})])
with contextlib.closing(sqlite3.connect(PATH)) as db:
    db.execute('CREATE UNIQUE INDEX one_note ON "Optical_slack" (napomena)')
    db.commit()
slacks = load("Optical_slack", "Optical slacks")
poles = load("Poles", "Poles")


def group(mode):
    """The project's edit mode, switched as Project Properties > Data Sources switches it."""
    if mode == "auto":
        if hasattr(project, "setTransactionMode"):
            assert project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
        else:
            project.setAutoTransaction(True)    # QGIS 3.22
    elif mode == "buffered":
        assert project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)


def fid_of(layer, own):
    return next(f.id() for f in layer.getFeatures() if f["fiberq_uuid"] == own)


def add(layer, geom, **attrs):
    feat = QgsFeature(layer.fields())
    feat.setGeometry(geom)
    for key, value in attrs.items():
        feat.setAttribute(key, value)
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(feat)
    layer.endEditCommand()


def delete(layer, fid):
    layer.beginEditCommand("Features deleted")
    assert layer.deleteFeature(fid)
    layer.endEditCommand()


def change(layer, fid, field, value):
    layer.beginEditCommand("Attribute changed")
    assert layer.changeAttributeValue(fid, layer.fields().indexOf(field), value)
    layer.endEditCommand()


if CASE == "refused_then_auto":
    # Layers saved one by one: a slack save the file refuses (the 30 m loop measured as 35 m and given the 40 m
    # loop's note), then Discard. Then the project switched to automatic transaction groups and the group saved
    # from the poles.
    assert slacks.startEditing()
    change(slacks, fid_of(slacks, "s-30"), "duzina_m", 35.0)
    change(slacks, fid_of(slacks, "s-30"), "napomena", "s-40")
    LINES.append(["refused", slacks.commitChanges()])
    LINES.append(["discarded", slacks.rollBack()])
    group("auto")
    assert poles.startEditing()
    add(poles, point(-20.0), naziv="P-2")
    LINES.append(["group saved", poles.commitChanges()])
elif CASE.startswith("menu"):
    # FiberQ Toolbar > Selection > Delete selected of the 30 m loop, triggered as a click triggers it:
    # QAction.trigger() emits triggered(checked). What a slot raises is recorded instead of ending the process.
    ERRORS = []
    sys.excepthook = lambda kind, value, tb: ERRORS.append("%s: %s" % (kind.__name__, value))
    if CASE == "menu_auto":
        group("auto")
        assert poles.startEditing()     # the user's session, which opens the whole group
    elif CASE == "menu_open":
        assert slacks.startEditing()
    slacks.selectByIds([fid_of(slacks, "s-30")])
    plugin.action_del.trigger()
    LINES.append(["errors", ERRORS])
    if CASE == "menu_auto":
        LINES.append(["cables counted", cables.featureCount(), len(list(cables.getFeatures()))])
        LINES.append(["saved", poles.commitChanges()])
    elif CASE == "menu_open":
        LINES.append(["saved", slacks.commitChanges()])
else:
    group(CASE.split("_")[0])
    assert slacks.startEditing()
    delete(slacks, fid_of(slacks, "s-30"))
    if CASE == "plain_undo_redo":
        add(slacks, point(60.0), tip="Terminal", duzina_m=5.0, cable_layer_id=cables.id(), cable_fid=1,
            napomena="s-5")
        stack = slacks.undoStack()
        for _round in range(3):
            stack.undo()
            stack.undo()
            stack.redo()
            stack.redo()
    LINES.append(["saved", slacks.commitChanges()])
    if CASE != "plain_undo_redo":
        # A second save in the same mode: the 40 m loop measured again as 45 m.
        assert slacks.startEditing()
        change(slacks, fid_of(slacks, "s-40"), "duzina_m", 45.0)
        LINES.append(["saved", slacks.commitChanges()])
for layer in (cables, slacks, poles):
    if layer.isEditable():
        layer.rollBack()
with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
    DISK = {name: [slack, total] for name, slack, total in
            db.execute('SELECT naziv, slack_m, total_len_m FROM "Underground_cables"')}
    LOOPS = sorted(row[0] for row in db.execute('SELECT duzina_m FROM "Optical_slack"'))
print("RESULT " + json.dumps({"disk": DISK, "loops": LOOPS, "writes": WRITES, "lines": LINES, "dialogs": DIALOGS,
                              "warnings": [w for w in WARNINGS if "slack total" in w]}), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _child(tmp_path, case):
    """One case in a child process: ``(returncode, result, output)``."""
    script = tmp_path / ("slack_totals_%s.py" % case)
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CASE@@", repr(case)), encoding="utf-8")
    return run_driver(tmp_path, script)


def _buffered_groups():
    return hasattr(Qgis, "TransactionMode") and hasattr(Qgis.TransactionMode, "BufferedGroups")


@pytest.mark.parametrize("case", ["plain", "auto", "buffered"])
def test_every_edit_mode_saves_slack_edits_with_every_hook_attached(tmp_path, case):
    """The plugin started as QGIS starts it; the 30 m loop deleted with QGIS and saved, then the 40 m loop measured
    again as 45 m and saved, in each of the project's three edit modes: no crash. Saved one by one, C-1 follows
    (45 m, 165.52 m). In an automatic group it does not, and the log says once that slack totals do not follow
    there; buffered groups emit no pre-commit signal, so nothing is noted there and no cable is written."""
    if case == "buffered" and not _buffered_groups():
        pytest.skip("buffered transaction groups came in QGIS 3.26")
    code, result, output = _child(tmp_path, case)
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert result["lines"] == [["saved", True], ["saved", True]], output
    assert result["loops"] == [45.0], output
    if case == "plain":
        assert result["disk"]["C-1"] == _figures([45.0, C1 + 45.0]), output
        return
    assert result["disk"]["C-1"] == _figures([70.0, C1 + 70.0]), output
    assert result["writes"] == [], output
    if case == "auto":
        assert len(result["warnings"]) == 1 and "transaction groups" in result["warnings"][0], output


@pytest.mark.parametrize("case", ["menu", "menu_open", "menu_auto"])
def test_delete_selected_from_its_menu_entry_deletes_the_loop_and_retotals_its_cable(tmp_path, case):
    """FiberQ Toolbar > Selection > Delete selected of the 30 m loop, triggered as a click triggers it, on the
    plugin started as QGIS starts it: no Python error, and C-1 holds 40 m and 160.52 m in the end. With the slack
    layer not in edit mode the loop is deleted and saved at once; in the user's open session the delete joins it
    and their save re-totals C-1; in an automatic transaction group the user has open, the delete and the total
    join the group, and the cable layer counts its two cables until the group is saved (an IN query by FiberQ ID
    there left it counting the one it matched), though QGIS 3.22 refuses the total there, as for FiberQ 1.7.0.
    Before, the menu entry handed ``delete_selected`` the action's ``checked`` through its decorator, which raised
    "takes 1 positional argument but 2 were given", and nothing was deleted (tests/test_slot_arguments.py)."""
    code, result, output = _child(tmp_path, case)
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert result["lines"][0] == ["errors", []], output
    if case == "menu":
        said = "Deleted 1 selected features from all layers."
    else:
        said = ("1 of the selected features were in layers that were already in edit mode, so their deletion is not "
                "saved yet. Use Layer > Save Layer Edits when you are ready.")
        assert result["lines"][1:] == ([["saved", True]] if case == "menu_open" else
                                       [["cables counted", 2, 2], ["saved", True]]), output
    assert result["dialogs"] == [["information", "Delete", said]], output
    assert result["loops"] == [40.0], output
    if case == "menu_auto" and Qgis.QGIS_VERSION_INT < 34000:
        # On QGIS 3.22 the open group refuses the cable's new total (GDAL: "database is locked"; FiberQ says the
        # cable would not take it), as it refuses FiberQ 1.7.0's there: C-1 keeps 70 m and 190.52 m.
        assert result["disk"]["C-1"] == _figures([70.0, C1 + 70.0]), output
    else:
        assert result["disk"]["C-1"] == _figures([40.0, C1 + 40.0]), output
    assert len(result["writes"]) == 1, output


def test_undo_and_redo_before_the_save_leave_what_the_save_counts(tmp_path):
    """The 30 m loop deleted and a 5 m loop added, then three rounds of undo, undo, redo, redo before the save: no
    crash, and C-1 holds 45 m and 165.52 m."""
    code, result, output = _child(tmp_path, "plain_undo_redo")
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert result["loops"] == [5.0, 40.0], output
    assert result["disk"]["C-1"] == _figures([45.0, C1 + 45.0]), output


def test_a_refused_slack_save_then_an_automatic_group_writes_no_cable(tmp_path):
    """A slack save the GeoPackage refuses (a UNIQUE index) while layers are saved one by one, Discard, then the
    project switched to automatic transaction groups and the group saved from the poles: no crash and no cable
    written. What the refused save noted is never re-totalled from inside the group's save."""
    code, result, output = _child(tmp_path, "refused_then_auto")
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert result["lines"] == [["refused", False], ["discarded", True], ["group saved", True]], output
    assert result["writes"] == [], output
    assert result["disk"]["C-1"] == _figures([70.0, C1 + 70.0]), output
    assert result["loops"] == [30.0, 40.0], output
