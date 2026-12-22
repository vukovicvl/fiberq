# SPDX-License-Identifier: GPL-3.0-or-later
"""Slack loops and fibre breaks name their cable by its FiberQ ID (WP5-FU-20.8).

A slack loop (Optical slack) and a fibre break (Fiber break) used to name their cable only by its layer id and
feature number, ``cable_layer_id`` and ``cable_fid``. Both are local to one project and one edit session: a cable
digitised with QGIS and saved after the loop was placed on it, the new part of a QGIS Split, and a cable layer
removed and added again all leave the pair naming a feature that is not there, and Validate's rule B1 reports the
loop. From FiberQ 1.8.0 a loop and a break also keep the cable's FiberQ ID, in the column ``cable_uuid`` ("Cable
FiberQ UUID") that a project open adds to file layers (GeoPackage, shapefile, GeoJSON and other files QGIS reads
through OGR) and to memory layers, never to a database table (``core/cable_links.py``). Place slack,
Generate and the fibre break tool write it where it names the cable alone; the save keeps a row's two references
together (``core/link_sync.py``, a hook of the commit dispatcher); and the slack totals, Validate's B1-B3 and the
bundle export and import follow the ID first. Validate's D4 counts the loops the slack totals count.

Nothing is guessed. An ID no cable holds, or more than one does, leaves the row as it is, for B1 and B2 to report;
and a copy of the cables in another data source, such as the Preview Map's, does not count against the cables of
the row's own data source. Nor is a column the user made: a ``cable_uuid`` column is FiberQ's when FiberQ made it,
or when it is a text column that is empty or holds a cable's FiberQ ID, and any other is left as it is, the layer
naming its cables by the pair as in 1.7.0.

The edits run as QGIS's tools make them, each inside an edit command. The cases with the plugin started as QGIS
starts it (``initGui`` with ``FakeIface``), in a transaction group or with an undo, run in a child process each: a
crash there takes the process with it. The others run in a local project, or in QgsProject.instance(), emptied
around the test, where Place slack and the slack totals read it. QGIS's own Split runs outside transaction groups
only: headless, in an automatic group, it hangs on QGIS 3.40, 4.2 and 4.4 with no plugin code involved.
"""
import contextlib
import inspect
import json
import logging
import os
import sqlite3
import time
import zipfile

import pytest
from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsMessageLog, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CABLE_FIELDS = ("field=naziv:string&field=duzina_m:double&field=slack_m:double&field=total_len_m:double"
                "&field=fiberq_uuid:string")
#: A slack and a break layer as 1.7.0 made them, and with the column a 1.8.0 project open adds.
OLD_SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                    "&field=cable_layer_id:string&field=cable_fid:integer&field=fiberq_uuid:string")
SLACK_FIELDS = OLD_SLACK_FIELDS + "&field=cable_uuid:string"
OLD_BREAK_FIELDS = ("field=naziv:string&field=cable_layer_id:string&field=cable_fid:integer"
                    "&field=distance_m:double&field=fiberq_uuid:string")
BREAK_FIELDS = OLD_BREAK_FIELDS + "&field=cable_uuid:string"

#: B1's two messages for a row with a Cable FiberQ UUID.
GONE = "The referenced cable (FiberQ ID {uuid}) is not in the project"
SHARED = "The referenced cable's FiberQ ID {uuid} belongs to more than one feature (see B4)"


# ---------------------------------------------------------------------------
# Fixtures, layers and QGIS's gestures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def empty_registry(monkeypatch):
    """Every test starts with an empty trust registry: an ID another test left trusted, or bound to a feature,
    would change what a write here vouches for."""
    from collections import OrderedDict

    from fiberq.utils import uuid_utils
    monkeypatch.setattr(uuid_utils, "_trusted", OrderedDict(), raising=False)
    monkeypatch.setattr(uuid_utils, "_sourced", set(), raising=False)
    monkeypatch.setattr(uuid_utils, "_bound", {}, raising=False)


@pytest.fixture(autouse=True)
def canvas_not_rendering(qgis_canvas):
    """pytest-qgis's canvas draws the layers of QgsProject.instance() in a worker thread, as
    tests/test_cable_type_migration.py says. A draw of a GeoPackage a test has just written, while the test edits
    it, leaves the test's own connection unable to read the file: on QGIS 4.4 the namesake slack total below failed
    in 6 of 19 runs during a draw, and in none of 20 with the canvas not drawing. No test here needs the canvas."""
    qgis_canvas.setRenderFlag(False)
    yield
    qgis_canvas.setRenderFlag(True)


@pytest.fixture
def project(qgis_app):
    """A local project, never QgsProject.instance()."""
    prj = QgsProject()
    prj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    yield prj
    prj.removeAllMapLayers()


@pytest.fixture
def instance(qgis_app):
    """QgsProject.instance(), which Place slack, the slack totals and a project open read, emptied around the
    test."""
    prj = QgsProject.instance()
    prj.clear()
    yield prj
    prj.clear()


@pytest.fixture
def hooked(instance):
    """The FiberQ ID sweep, the cable reference keeping and the dispatcher that runs them at every save, attached
    as initGui wires them. On a tree before 1.8.0, which has no cable reference keeping, the sweep alone."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync

    hooks = [IdentitySync(instance)]
    with contextlib.suppress(ImportError):
        from fiberq.core.link_sync import LinkSync
        hooks.append(LinkSync(instance))
    for hook in hooks:
        hook.attach()
    dispatch = CommitDispatch(instance, hooks)
    dispatch.attach()
    yield instance
    dispatch.detach()
    for hook in hooks:
        hook.detach()


def _feature(layer, geometry, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    return feature


def _point(x, y=0.0):
    return QgsGeometry.fromPointXY(QgsPointXY(x, y))


def _line(y=0.0, x0=0.0, x1=100.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(x0, y), QgsPointXY((x0 + x1) / 2.0, y), QgsPointXY(x1, y)])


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
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written


def _open(project, path, table, name):
    layer = QgsVectorLayer("%s|layername=%s" % (path, table), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer)
    return layer


def _memory(project, name, geometry, fields, rows=()):
    layer = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    if rows:
        assert layer.dataProvider().addFeatures([_feature(layer, geom, **attrs) for geom, attrs in rows])[0]
    project.addMapLayer(layer)
    return layer


def _cables(project, path, name="Underground cables", rows=(("C-1", "u-c1", 0.0), ("C-2", "u-c2", 100.0))):
    """A cable table of the GeoPackage at ``path``, opened in ``project``: ``rows`` = [(naziv, FiberQ ID, y)], a
    100 m cable each along y, with fids 1, 2, ... in that order."""
    table = name.replace(" ", "_")
    _table(path, table, "LineString", CABLE_FIELDS,
           [(_line(y), {"naziv": naziv, "duzina_m": 100.0, "slack_m": 0.0, "total_len_m": 100.0,
                        "fiberq_uuid": uuid}) for naziv, uuid, y in rows])
    return _open(project, path, table, name)


def _loop(cable_layer_id, cable_fid, cable_uuid, metres=20.0, own="s-1"):
    """A slack loop's attributes: the pair, the Cable FiberQ UUID and the loop's own FiberQ ID."""
    return {"tip": "Terminal", "duzina_m": metres, "lokacija": "Objekat", "strana": "od",
            "cable_layer_id": cable_layer_id, "cable_fid": cable_fid, "cable_uuid": cable_uuid, "fiberq_uuid": own}


def _write_rows(layer, rows):
    """Rows written straight through the provider, as a save made elsewhere leaves them; their fids."""
    ok, features = layer.dataProvider().addFeatures([_feature(layer, geom, **attrs) for geom, attrs in rows])
    assert ok
    return [feature.id() for feature in features]


def _add(layer, geometry, **attrs):
    """QGIS's Add Feature: one edit command around addFeature."""
    feature = _feature(layer, geometry, **attrs)
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(feature)
    layer.endEditCommand()
    return feature


def _save(layer):
    assert layer.commitChanges(), layer.commitErrors()


def _blank(value):
    """None, NULL (a NULL QVariant on QGIS 3) or empty text. The test's own, so it runs on any tree."""
    return value is None or (hasattr(value, "isNull") and value.isNull()) or not str(value).strip()


def _value(feature, name):
    """``feature[name]`` as plain data: None for a blank value or a column the layer does not have."""
    index = feature.fields().indexOf(name)
    if index < 0 or _blank(feature.attribute(index)):
        return None
    return feature.attribute(index)


def _columns(path, table):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return [row[1] for row in db.execute('PRAGMA table_info("%s")' % table)]


def _schema_version(path):
    """SQLite's count of the changes to the file's tables, one more for each column added."""
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return db.execute("PRAGMA schema_version").fetchone()[0]


def _place_slack(cable_layer, fid, side="od", manager=None):
    """FiberQ's Place slack on one end of cable ``fid``, as its map tool does on a click there. With no
    ``manager`` the slack goes to the project's Optical slack layer and no cable total is updated."""
    from support.fake_iface import FakeIface

    from fiberq.tools.slack_tool import SlackPlaceTool
    from fiberq.utils.errors import OperationErrors

    tool = SlackPlaceTool.__new__(SlackPlaceTool)
    tool.iface = FakeIface()
    tool.plugin = manager
    tool.canvas = None
    tool.params = {"tip": "Terminal", "duzina_m": 20, "lokacija": "Objekat"}
    cable = cable_layer.getFeature(fid)
    polyline = cable.geometry().asPolyline()
    at = QgsPointXY(polyline[0] if side == "od" else polyline[-1])
    tool._resolve = lambda point: (cable_layer, cable, side, at)
    tool._nearest_node = lambda point: (None, None, None)
    with OperationErrors("Place slack", tool.iface) as errors:
        tool._place_slack(at, errors)
    assert not errors.problems, errors.problems


def _recompute(cable_layer, fid):
    """FiberQ's slack total of one cable, as every slack edit asks for it: ``(slack_m, problems)``."""
    from support.fake_iface import FakeIface

    from fiberq.core.slack_manager import SlackManager
    from fiberq.utils.errors import OperationErrors

    errors = OperationErrors("Recompute slack", FakeIface())
    SlackManager(FakeIface()).recompute_slack_for_cable(cable_layer.id(), fid, errors)
    return float(cable_layer.getFeature(fid)["slack_m"]), errors.problems


def _validate(project):
    """Validate's rules B1, B2 and B3: ``[(rule, layer, fid, message)]``."""
    from fiberq.core import validation_manager as vm
    from fiberq.core import validation_rules as vr

    result = vm.run_validation(project, rules=[rule for rule in vr.RULES if rule.id in ("B1", "B2", "B3")])
    assert not result.rule_errors, result.rule_errors
    return [(issue.rule_id, issue.layer_name, issue.feature_id, issue.message) for issue in result.issues]


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def _warnings(*names):
    """The WARNING lines the loggers ``names`` write inside the block."""
    handler = _Lines()
    loggers = [logging.getLogger(name) for name in names]
    for logger in loggers:
        logger.addHandler(handler)
    try:
        yield handler.lines
    finally:
        for logger in loggers:
            logger.removeHandler(handler)


# ---------------------------------------------------------------------------
# Two references, compared as values
# ---------------------------------------------------------------------------

def test_two_cable_references_compare_as_values_not_as_types(qgis_app):
    """QGIS 3 reads an empty value as NULL, a null QVariant, and QGIS 4 as None; a REAL column reads the feature
    number 3 as 3.0 and a text column as '3'. Link keeping compares the three parts of a reference through one
    comparator, so none of those is a change to write; a feature number that is no whole number equals nothing,
    and its row is reported, not rewritten (new API; mutant: the parts compared as they are read)."""
    from qgis.core import NULL

    from fiberq.core.cable_links import same_link

    assert same_link(("L1", 3, "u-1"), (" L1 ", 3.0, "u-1 "))
    assert same_link(("L1", "3", NULL), ("L1", 3, ""))
    assert same_link((NULL, NULL, NULL), (None, "", "  "))
    assert not same_link(("L1", 3, "u-1"), ("L1", 4, "u-1"))
    assert not same_link(("L1", 3, "u-1"), ("L2", 3, "u-1"))
    assert not same_link(("L1", 3, "u-1"), ("L1", 3, "u-2"))
    assert not same_link(("L1", "3.5", None), ("L1", "3.5", None)), "a number that is no whole number equals nothing"


# ---------------------------------------------------------------------------
# Which cable an ID names: the row's own data source first
# ---------------------------------------------------------------------------

def test_a_namesake_copy_in_another_data_source_does_not_make_a_cable_s_id_ambiguous(project, tmp_path):
    """The Preview Map sends a copy of the cables into the project under the same names, holding every ID. A loop
    stored beside the GeoPackage cables names the GeoPackage cable; a cable of another FiberQ name holding the
    same ID is a real duplicate, and the ID names no cable (new API; mutant: holders in a namesake copy counted
    like near ones)."""
    from fiberq.core.cable_links import AMBIGUOUS, OK, CableIndex, resolve_links

    a = str(tmp_path / "a.gpkg")
    cables = _cables(project, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [])
    slack = _open(project, a, "Optical_slack", "Optical slack")
    _cables(project, str(tmp_path / "copy.gpkg"))
    for found in (CableIndex(project).resolve("u-c1", None, None, slack),
                  resolve_links(project, {1: ("u-c1", None, None)}, slack)[1]):
        assert found.status == OK, found
        assert (found.holder.layer_id, found.holder.fid) == (cables.id(), 1), found

    _cables(project, str(tmp_path / "aerial.gpkg"), name="Aerial cables", rows=(("A-1", "u-c1", 200.0),))
    for found in (CableIndex(project).resolve("u-c1", None, None, slack),
                  resolve_links(project, {1: ("u-c1", None, None)}, slack)[1]):
        assert found.status == AMBIGUOUS, found


def test_a_loop_in_a_memory_layer_resolves_through_the_data_source_its_pair_names(project, tmp_path):
    """A memory slack layer beside GeoPackage cables is stored where no cable is, so the row's own data source is
    the one of the cable layer its pair names: there the ID has one holder, and the namesake copy elsewhere does
    not count. The pair holds a feature number of the edit buffer, as Place slack writes it on a cable not saved
    yet (new API; mutant: no data source taken from the pair, which counts the copy and leaves the ID
    ambiguous)."""
    from fiberq.core.cable_links import OK, CableIndex

    cables = _cables(project, str(tmp_path / "a.gpkg"))
    _cables(project, str(tmp_path / "copy.gpkg"))
    slack = _memory(project, "Optical slack", "Point", SLACK_FIELDS)
    found = CableIndex(project).resolve("u-c1", cables.id(), -3, slack)
    assert found.status == OK, found
    assert (found.holder.layer_id, found.holder.fid) == (cables.id(), 1), found


def test_a_memory_loop_whose_cable_layer_was_added_again_beside_a_namesake_copy_is_left_for_b1(hooked, tmp_path):
    """The limit of that rule: once the cable layer was removed and added again, the pair names a layer that is
    gone and a memory slack layer has no data source of its own, so the GeoPackage cable and its namesake copy
    both hold the ID. The loop is left as it was, and B1 says why (before 1.8.0, B1 said the pair's layer is not
    in the project)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(hooked, a)
    _cables(hooked, str(tmp_path / "copy.gpkg"))
    slack = _memory(hooked, "Optical slack", "Point", SLACK_FIELDS)
    old_id = cables.id()
    hooked.removeMapLayer(old_id)
    _open(hooked, a, "Underground_cables", "Underground cables")
    assert slack.startEditing()
    _add(slack, _point(10.0), **_loop(old_id, 1, "u-c1"))
    _save(slack)

    (row,) = list(slack.getFeatures())
    assert (row["cable_layer_id"], row["cable_fid"], row["cable_uuid"]) == (old_id, 1, "u-c1"), "the row was changed"
    named = [(rule, message) for rule, layer, _fid, message in _validate(hooked) if layer == "Optical slack"]
    assert named == [("B1", SHARED.format(uuid="u-c1"))], named


# ---------------------------------------------------------------------------
# Writing a link: an ID only where it names the cable alone
# ---------------------------------------------------------------------------

def test_a_loop_on_one_of_two_cables_sharing_an_id_is_left_for_b1_when_that_cable_is_deleted(instance, tmp_path):
    """Two cables in two GeoPackages hold one FiberQ ID: a duplicate an old Split or Paste left, which rule B4
    reports. A loop placed on one of them stores only the pair, since the ID does not name its cable alone. When
    the user then deletes that cable as the copy, the loop names a feature that is gone, and B1 reports it, as
    before 1.8.0: it is not moved to the other cable (new API; mutant: write_link stores the cable's ID whoever
    else holds it, which moves the loop)."""
    a = str(tmp_path / "a.gpkg")
    underground = _cables(instance, a, rows=(("C-1", "u-dup", 0.0),))
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    aerial = _cables(instance, str(tmp_path / "b.gpkg"), name="Aerial cables", rows=(("C-2", "u-dup", 100.0),))
    _place_slack(aerial, 1)
    (loop,) = list(slack.getFeatures())
    assert _value(loop, "cable_uuid") is None, "the loop stored an ID two cables hold"

    assert aerial.startEditing() and aerial.deleteFeature(1)
    _save(aerial)
    named = [(rule, fid) for rule, layer, fid, _message in _validate(instance) if layer == "Optical slack"]
    assert named == [("B1", loop.id())], named
    assert _recompute(underground, 1)[0] == 0.0, "the loop was counted for the other cable"


# ---------------------------------------------------------------------------
# Readers: the ID first
# ---------------------------------------------------------------------------

def test_a_loop_whose_pair_and_id_name_two_cables_is_warned_by_b3_and_counted_by_its_id(instance, tmp_path):
    """A loop whose pair names cable 2 and whose Cable FiberQ UUID names cable 1, as an edit of the pair saved
    where link keeping does not run leaves it (a buffered transaction group, FiberQ 1.7.0): B3 names both cables,
    and the slack totals follow the ID (before 1.8.0, B3 measured the loop against cable 2 and its total counted
    it)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    (fid,) = _write_rows(slack, [(_point(0.0), _loop(cables.id(), 2, "u-c1"))])

    b3 = [message for rule, _layer, _fid, message in _validate(instance) if rule == "B3"]
    assert b3 == ["'Optical slack' feature %d: its cable reference names 'Underground cables' feature 2 and its "
                  "Cable FiberQ UUID names 'Underground cables' feature 1; FiberQ follows the Cable FiberQ UUID"
                  % fid], b3
    assert _recompute(cables, 1)[0] == 20.0
    assert _recompute(cables, 2)[0] == 0.0


def test_loops_and_breaks_follow_their_cable_through_a_remove_and_re_add_of_its_layer(instance, tmp_path):
    """A cable layer removed and added again has another layer id, so every pair names a layer that is gone; the
    loops and breaks still name their cables by the ID, and nothing is reported (before 1.8.0, B1 and B2 named
    each row and the totals counted none)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [])
    _table(a, "Fiber_break", "Point", BREAK_FIELDS, [])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    breaks = _open(instance, a, "Fiber_break", "Fiber break")
    _write_rows(slack, [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
                        (_point(100.0), _loop(cables.id(), 1, "u-c1", 30.0, "s-2")),
                        (_point(0.0, 100.0), _loop(cables.id(), 2, "u-c2", 15.0, "s-3"))])
    _write_rows(breaks, [(_point(50.0), {"naziv": "Fiber break", "cable_layer_id": cables.id(), "cable_fid": 1,
                                         "cable_uuid": "u-c1", "distance_m": 50.0, "fiberq_uuid": "b-1"})])
    instance.removeMapLayer(cables.id())
    cables = _open(instance, a, "Underground_cables", "Underground cables")

    assert _validate(instance) == []
    assert _recompute(cables, 1)[0] == 50.0
    assert _recompute(cables, 2)[0] == 15.0


def _shared_id_bundle(tmp_path):
    """A bundle in which two cables hold the FiberQ ID u-cable-1 and a slack loop, u-slack-1, names it; its path."""
    from fiberq.core.interchange_bundle import InterchangeBundleWriter

    source = QgsProject()
    source.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    lon, lat = 21.90, 43.32
    cables = QgsVectorLayer("LineString?crs=EPSG:4326&field=fiberq_uuid:string(64)", "Underground cables",
                            "memory")
    ok, (first, _second) = cables.dataProvider().addFeatures([
        _feature(cables, QgsGeometry.fromPolylineXY([QgsPointXY(lon, lat + dy), QgsPointXY(lon + 0.01, lat + dy)]),
                 fiberq_uuid="u-cable-1") for dy in (0.0, 0.001)])
    assert ok
    source.addMapLayer(cables)
    slack = QgsVectorLayer("Point?crs=EPSG:4326&field=fiberq_uuid:string(64)&field=duzina_m:double"
                           "&field=cable_layer_id:string&field=cable_fid:integer", "Optical slack", "memory")
    _write_rows(slack, [(QgsGeometry.fromPointXY(QgsPointXY(lon, lat)),
                         {"fiberq_uuid": "u-slack-1", "duzina_m": 20.0, "cable_layer_id": cables.id(),
                          "cable_fid": first.id()})])
    source.addMapLayer(slack)
    bundle = str(tmp_path / "b.gpkg")
    assert InterchangeBundleWriter(source).write(bundle, layers=[cables, slack]).ok
    source.clear()
    return bundle


def test_an_imported_loop_naming_an_id_two_imported_cables_share_is_held_back_for_b1(project, tmp_path):
    """A bundle in which two cables hold the FiberQ ID a slack loop names: the import cannot tell which cable the
    loop belongs to. It keeps the ID as the loop's Cable FiberQ UUID and gives it no pair, so the ID travels on in
    the next bundle and B1 names the loop, and its warning counts the loop (before 1.8.0 the loop was bound to the
    cable added last)."""
    from fiberq.core.interchange_import import InterchangeBundleReader

    result = InterchangeBundleReader(project).read(_shared_id_bundle(tmp_path))
    assert result.ok, result.errors
    (layer,) = [lyr for lyr in project.mapLayers().values() if lyr.name() == "Optical slack"]
    (loop,) = list(layer.getFeatures())
    assert (_value(loop, "cable_layer_id"), _value(loop, "cable_fid")) == (None, None), (
        "the loop was bound to one of the two cables")
    assert _value(loop, "cable_uuid") == "u-cable-1"
    named = [(rule, message) for rule, lyr, _fid, message in _validate(project) if lyr == "Optical slack"]
    assert named == [("B1", SHARED.format(uuid="u-cable-1"))], named
    assert [warning for warning in result.warnings
            if "1 slack loop(s) and fibre break(s) that name them keep that FiberQ ID" in warning], result.warnings


def test_an_imported_loop_held_back_in_a_layer_with_no_cable_uuid_column_is_kept_and_counted_apart(project,
                                                                                                   tmp_path):
    """The same bundle imported into a project whose slack layer has no Cable FiberQ UUID column, as a layer in a
    database can be: the loop gets no pair, the ID is kept as a reference the import could not resolve, and the
    warning counts the loop apart, since B1 and B2 cannot see it there (before 1.8.0 the loop was bound to the
    cable added last)."""
    import json

    from fiberq.core import interchange as ic
    from fiberq.core.interchange_import import InterchangeBundleReader

    slack = _memory(project, "Optical slack", "Point", "field=fiberq_uuid:string(64)&field=duzina_m:double"
                    "&field=cable_layer_id:string&field=cable_fid:integer")
    result = InterchangeBundleReader(project).read(_shared_id_bundle(tmp_path))
    assert result.ok, result.errors
    assert slack.fields().indexOf("cable_uuid") < 0, "premise: the slack layer has no Cable FiberQ UUID column"
    (loop,) = list(slack.getFeatures())
    assert (_value(loop, "cable_layer_id"), _value(loop, "cable_fid")) == (None, None), (
        "the loop was bound to one of the two cables")
    stored = json.loads(project.readEntry(*ic.PASSTHROUGH_ENTRY, "")[0] or "[]")
    kept = [json.loads(row["payload_json"]) for row in stored
            if row.get("owner_uuid") == "u-slack-1" and row.get("kind") == ic.EXTENSION_KIND_ATTRIBUTES]
    assert [payload.get("cable_uuid") for payload in kept] == ["u-cable-1"], stored
    assert [rule for rule, lyr, _fid, _message in _validate(project) if lyr == "Optical slack"] == [], (
        "premise: B1 and B2 cannot see the loop there")
    assert [warning for warning in result.warnings
            if "1 slack loop(s) and fibre break(s) that name them are in a layer with no Cable FiberQ UUID column"
            in warning], result.warnings
    assert not [warning for warning in result.warnings if "keep that FiberQ ID as their Cable" in warning], (
        result.warnings)


@pytest.mark.parametrize("gone", ["deleted", "left_out"])
def test_the_bundle_reports_and_leaves_empty_the_cable_of_a_loop_or_break_it_does_not_hold(gone, project, tmp_path):
    """A slack loop and a fibre break on each of C-1 and C-2 keep their cable's FiberQ ID, and so does a loop of
    C-2's with no pair, as an import holds one back. With C-2 deleted, or the cable layer left out of the export,
    the bundle writes the cable_uuid of each naming a cable it does not hold empty, and counts them among the
    references that did not resolve, as 1.7.0 did and the published mapping says: reported and left empty
    (before, it wrote the FiberQ ID of a cable the bundle does not hold, and said nothing)."""
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(y), {"naziv": naziv, "fiberq_uuid": value})
                      for naziv, value, y in (("C-1", "u-c1", 0.0), ("C-2", "u-c2", 100.0))])
    loops = [(_point(0.0, y), _loop(cables.id(), fid, value, own="s-%d" % fid))
             for fid, value, y in ((1, "u-c1", 0.0), (2, "u-c2", 100.0))]
    loops.append((_point(100.0, 100.0), _loop(None, None, "u-c2", own="s-3")))
    slack = _memory(project, "Optical slack", "Point", SLACK_FIELDS, loops)
    breaks = _memory(project, "Fiber break", "Point", BREAK_FIELDS,
                     [(_point(50.0, y), {"naziv": "Fiber break", "cable_layer_id": cables.id(), "cable_fid": fid,
                                         "cable_uuid": value, "distance_m": 50.0, "fiberq_uuid": "b-%d" % fid})
                      for fid, value, y in ((1, "u-c1", 0.0), (2, "u-c2", 100.0))])
    if gone == "deleted":
        assert cables.dataProvider().deleteFeatures([2])
        layers, kept, count = [cables, slack, breaks], "u-c1", 3
    else:
        layers, kept, count = [slack, breaks], None, 5

    warnings = _bundle(project, tmp_path / "b.gpkg", layers)
    bundle = str(tmp_path / "b.gpkg")
    assert _disk(bundle, 'SELECT fiberq_uuid, cable_uuid FROM "Optical slack" ORDER BY fiberq_uuid') == [
        ("s-1", kept), ("s-2", None), ("s-3", None)]
    assert _disk(bundle, 'SELECT fiberq_uuid, cable_uuid FROM "Fiber break" ORDER BY fiberq_uuid') == [
        ("b-1", kept), ("b-2", None)]
    assert [warning for warning in warnings if "could not be resolved" in warning] == [
        "%d reference(s) could not be resolved to a fiberq_uuid and were left out rather than guessed at." % count]


# ---------------------------------------------------------------------------
# Slack totals: the slack layers of the cable's own data source
# ---------------------------------------------------------------------------

def test_a_namesake_copy_of_the_slack_layer_first_in_the_project_is_not_counted_twice(instance, tmp_path):
    """A copy of the slack layer in another data source, the first slack layer in the project's order, holding the
    same loops: each loop counts once, from the cable's own data source (a guard: before 1.8.0 the total read the
    first slack layer only; mutant: every slack layer of the project summed, which counts each loop twice)."""
    a, b = str(tmp_path / "a.gpkg"), str(tmp_path / "copy.gpkg")
    cables = _cables(instance, a)
    rows = [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
            (_point(100.0), _loop(cables.id(), 1, "u-c1", 30.0, "s-2"))]
    _table(a, "Opticke_rezerve", "Point", SLACK_FIELDS, rows)
    _table(b, "Optical_slacks", "Point", SLACK_FIELDS, rows)
    _open(instance, a, "Opticke_rezerve", "Opticke_rezerve")
    _open(instance, b, "Optical_slacks", "Optical slacks")
    first = next(layer.name() for layer in instance.mapLayers().values()
                 if layer.name() in ("Opticke_rezerve", "Optical slacks"))
    assert first == "Optical slacks", "premise: the copy is the first slack layer in the project's order"

    assert _recompute(cables, 1) == (50.0, [])


def test_a_slack_total_with_no_slack_layer_adds_none_and_says_so(instance, tmp_path):
    """A total asked for where there is no slack layer at all: refused, and no layer is made for it (before
    1.8.0 the total made FiberQ's memory "Optical slacks" and added it to the project)."""
    cables = _cables(instance, str(tmp_path / "a.gpkg"))
    slack_m, problems = _recompute(cables, 1)
    assert list(instance.mapLayers()) == [cables.id()], "the slack total added a layer"
    assert problems == [(None, "there is no optical slack layer to total")], problems
    assert slack_m == 0.0


def test_a_loop_in_fiberq_s_memory_slack_layer_beside_geopackage_cables_is_counted(instance, tmp_path):
    """GeoPackage cables and no slack layer: Place slack makes FiberQ's memory "Optical slacks", stored where no
    cable is. Its loops count toward their cable, and the total adds no layer (a guard; mutant: the slack layers
    of the cable's own data source only, which counts none)."""
    from support.fake_iface import FakeIface

    from fiberq.core.slack_manager import SlackManager

    cables = _cables(instance, str(tmp_path / "a.gpkg"))
    _place_slack(cables, 1, manager=SlackManager(FakeIface()))
    made = [layer for layer in instance.mapLayers().values() if layer.id() != cables.id()]
    assert [(layer.name(), layer.providerType()) for layer in made] == [("Optical slacks", "memory")]
    assert _recompute(cables, 1) == (20.0, [])
    assert len(instance.mapLayers()) == 2, "the slack total added a layer"


def test_loops_in_a_slack_layer_of_another_geopackage_are_counted(instance, tmp_path):
    """The slack layer in a GeoPackage of its own, the only one in the project (a guard; mutant: the slack layers
    of the cable's own data source only)."""
    cables = _cables(instance, str(tmp_path / "a.gpkg"))
    b = str(tmp_path / "b.gpkg")
    _table(b, "Optical_slack", "Point", SLACK_FIELDS,
           [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
            (_point(100.0), _loop(cables.id(), 1, None, 30.0, "s-2"))])
    _open(instance, b, "Optical_slack", "Optical slack")
    assert _recompute(cables, 1) == (50.0, [])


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


def _by_number(path, column):
    """The source of the table of the GeoPackage at ``path`` that has ``column``, naming the table by its number
    ('|layerid=N'), as some projects name it."""
    for number in range(8):
        layer = QgsVectorLayer("%s|layerid=%d" % (path, number), "numbered", "ogr")
        if layer.isValid() and layer.fields().indexOf(column) >= 0:
            return layer.source()
    raise AssertionError("no table of %s has %s" % (path, column))


#: The ways a second layer comes to read the slack table beside the layer "Optical slack".
READ_TWICE = ["a pasted copy", "the other FiberQ name", "its number", "a filtered copy",
              "filters sharing no loop"]


@pytest.mark.parametrize("way", READ_TWICE)
def test_a_slack_table_two_layers_read_counts_each_loop_once(instance, tmp_path, way):
    """C-1's loops of 20 m (Terminal) and 30 m (Mid span) in the slack table of its GeoPackage, read by "Optical
    slack" and by a second layer: QGIS's Copy Layer and Paste Layer/Group of it; one added under the other FiberQ name,
    Opticke_rezerve; one naming the table by its number ('|layerid=N'); a pasted copy filtered to the Terminal
    loops; or, a guard, the two filtered to the Terminal loops and to the others. Validate's D4 finds C-1's
    stored 50 m right, and with the stored figure set to 0 the slack total writes 50 m again (mutant: the filter
    left out of what tells two layers' loops apart, which counts one of the guard's layers only). Before, D4
    wanted 100 m, or 70 m beside the filtered copy."""
    from fiberq.core import validation_manager as vm
    from fiberq.core import validation_rules as vr

    a = str(tmp_path / "a.gpkg")
    _table(a, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_line(0.0), {"naziv": "C-1", "duzina_m": 100.0, "slack_m": 50.0, "total_len_m": 150.0,
                          "fiberq_uuid": "u-c1"})])
    cables = _open(instance, a, "Underground_cables", "Underground cables")
    loops = [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
             (_point(100.0), dict(_loop(cables.id(), 1, "u-c1", 30.0, "s-2"), tip="Mid span"))]
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, loops)
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    if way == "the other FiberQ name":
        _open(instance, a, "Optical_slack", "Opticke_rezerve")
    elif way == "its number":
        second = QgsVectorLayer(_by_number(a, "strana"), "Optical slack", "ogr")
        assert second.isValid() and second.source() != slack.source()
        instance.addMapLayer(second)
    else:
        second = _paste_layer(instance, slack)
        if way == "a filtered copy":
            assert second.setSubsetString("\"tip\" = 'Terminal'")
        elif way == "filters sharing no loop":
            assert slack.setSubsetString("\"tip\" = 'Terminal'")
            assert second.setSubsetString("\"tip\" <> 'Terminal'")

    result = vm.run_validation(instance, rules=[rule for rule in vr.RULES if rule.id == "D4"])
    assert [issue.message for issue in result.issues] == [] and not result.rule_errors
    assert cables.dataProvider().changeAttributeValues({1: {cables.fields().indexOf("slack_m"): 0.0}})
    assert _recompute(cables, 1) == (50.0, [])


def test_loops_a_total_leaves_out_are_left_out_of_the_layer_that_counts_their_table(instance, tmp_path):
    """Generate totals a cable as it stood when each of its loops was placed: a loop placed later is left out by its
    fid in the slack layer Generate wrote to. With a pasted copy of that layer in edit mode, the copy is the layer
    that counts the table, and the loop is left out there too: C-1 totals 20 m of its 50 m (mutant: left out of the
    layer Generate wrote to only, which totals 50 m). Before, both layers counted: 70 m."""
    from support.fake_iface import FakeIface

    from fiberq.core.layer_manager import find_slack_layer
    from fiberq.core.slack_manager import SlackManager
    from fiberq.utils.errors import OperationErrors

    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS,
           [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
            (_point(100.0), _loop(cables.id(), 1, "u-c1", 30.0, "s-2"))])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    second = _paste_layer(instance, slack)
    written = find_slack_layer(instance)
    assert next(layer for layer in (slack, second) if layer.id() != written.id()).startEditing()
    (later,) = [f.id() for f in written.getFeatures() if f["fiberq_uuid"] == "s-2"]

    errors = OperationErrors("Recompute slack", FakeIface())
    SlackManager(FakeIface()).recompute_slack_for_cable(cables.id(), 1, errors, excluding={later})
    assert (cables.getFeature(1)["slack_m"], errors.problems) == (20.0, [])


#: How a copy of the slack layer in another data source comes first in the project, which lists its layers in the
#: order of their ids: ``(the name the copy's id is made from, the name the real layer's id is made from)``. The
#: copy's id made to sort first, or the real layer's id begun as the tutorial project's ids are, which sort after
#: the id QGIS gives a layer named "Optical slack".
LISTED_FIRST = {"copy-id-first": ("A copy", "Optical slack"),
                "tutorial-id": ("Optical slack", "fiberq_tutorial_optical_slack")}


def _slack_beside_a_copy_listed_first(project, tmp_path, ids):
    """Cables C-1 and C-2 and an empty "Optical slack" layer in a.gpkg, and a copy of that slack layer in
    copy.gpkg, which the project lists first (:data:`LISTED_FIRST`): ``(cables, real, copy)``."""
    from fiberq.core.layer_manager import find_slack_layer

    a, b = str(tmp_path / "a.gpkg"), str(tmp_path / "copy.gpkg")
    cables = _cables(project, a)
    copy_id, real_id = LISTED_FIRST[ids]
    layers = []
    for path, id_name in ((a, real_id), (b, copy_id)):
        _table(path, "Optical_slack", "Point", SLACK_FIELDS, [])
        layer = QgsVectorLayer("%s|layername=Optical_slack" % path, id_name, "ogr")
        assert layer.isValid()
        layer.setName("Optical slack")
        project.addMapLayer(layer)
        layers.append(layer)
    real, copy = layers
    assert find_slack_layer(project).id() == copy.id(), "premise: the copy is the project's first slack layer"
    return cables, real, copy


#: The slack tools beside a copy of the slack layer listed first: ``(tool, ids, wiring)``. The plugin gives the
#: slack tools their layer through its slack manager and that manager's layer manager; a slack manager with no
#: layer manager, as the tests' Place slack has it, through its own.
NEW_LOOPS = [("Place slack", "copy-id-first", "plugin"), ("Place slack", "tutorial-id", "plugin"),
             ("Generate", "copy-id-first", "plugin"), ("Generate", "tutorial-id", "plugin"),
             ("Place slack", "copy-id-first", "no layer manager")]


@pytest.mark.parametrize("tool, ids, wiring", NEW_LOOPS, ids=["-".join(case) for case in NEW_LOOPS])
def test_new_loops_go_where_the_cable_s_total_counts_them_beside_a_copy_listed_first(
        instance, tmp_path, monkeypatch, tool, ids, wiring):
    """A copy of the slack layer in another data source, such as the Preview Map's, which the project lists first:
    Place slack and Generate terminal slacks put the loops into the slack layer stored with the cables, and the
    cable's slack total counts them, with no message (new API; mutants: the loops put into the project's first
    slack layer, as before, by the tool, by Generate, by the plugin, by either manager, or by all of them). In the
    parent the loops went into the copy, and the total, which leaves the copy out, stayed 0."""
    from qgis.PyQt.QtWidgets import QMessageBox
    from support.fake_iface import FakeIface

    from fiberq.core.layer_manager import LayerManager
    from fiberq.core.slack_manager import SlackManager
    from fiberq.main_plugin import FiberQPlugin

    said = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *args: said.append(args[-1])))
    cables, real, copy = _slack_beside_a_copy_listed_first(instance, tmp_path, ids)
    iface = FakeIface()
    manager = SlackManager(iface, LayerManager(iface) if wiring == "plugin" else None)
    plugin = manager
    if wiring == "plugin":
        plugin = FiberQPlugin.__new__(FiberQPlugin)
        plugin.iface, plugin.slack_manager = iface, manager
    if tool == "Place slack":
        _place_slack(cables, 1, manager=plugin)
        loops = 1
    else:
        cables.selectByIds([1])
        manager.generate_terminal_slack_for_selected()
        loops = 2
    assert said == (["Created 2 slacks."] if loops == 2 else []), (said, iface.messageBar().mock_calls)
    assert (real.featureCount(), copy.featureCount()) == (loops, 0)
    assert cables.getFeature(1)["slack_m"] == 20.0 * loops
    assert _recompute(cables, 1) == (20.0 * loops, [])


def test_a_total_that_leaves_out_loops_generate_has_not_made_yet_leaves_them_out_of_the_layer_they_went_into(
        instance, tmp_path):
    """Generate's replay re-totals a cable after each new loop, leaving out the loops it made after that one. They
    are in the slack layer stored with the cables, beside a copy the project lists first, and are left out of it
    (mutant: left out of the project's first slack layer, as before). In the parent they were looked for in the
    copy, and counted."""
    from support.fake_iface import FakeIface

    from fiberq.core.slack_manager import SlackManager
    from fiberq.utils.errors import OperationErrors

    cables, real, _copy = _slack_beside_a_copy_listed_first(instance, tmp_path, "copy-id-first")
    fids = _write_rows(real, [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
                              (_point(100.0), _loop(cables.id(), 1, "u-c1", 30.0, "s-2"))])
    errors = OperationErrors("Generate terminal slacks", FakeIface())
    SlackManager(FakeIface()).recompute_slack_for_cable(cables.id(), 1, errors, excluding={fids[1]})
    assert not errors.problems, errors.problems
    assert cables.getFeature(1)["slack_m"] == 20.0


def test_the_link_layers_near_a_cable_layer_leave_out_copies_and_take_the_tools_layers_where_it_has_none(
        instance, tmp_path):
    """The slack and fibre break layers whose rows FiberQ may change for a cable layer's cables (new API; mutants:
    every link layer near; no tool's layer taken where the cable layer's file holds none of its name; the fibre
    break tool's layer taken as the last of its name). With its own file's layers beside copies in another file,
    its own; with none in its own file and copies in two others, the layers the slack and fibre break tools write
    to, the first of each name in the project's order; with one other file only, both of that file's. The slack
    layers the slack totals count are always among them."""
    from qgis.core import QgsWkbTypes

    from fiberq.core.cable_links import near_link_layers, slack_layers_of

    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    files = {}
    for name in ("a", "b", "c"):
        path = a if name == "a" else str(tmp_path / ("%s.gpkg" % name))
        _table(path, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1"))])
        _table(path, "Fiber_break", "Point", BREAK_FIELDS, [])
        files[name] = [_open(instance, path, "Optical_slack", "Optical slack"),
                       _open(instance, path, "Fiber_break", "Fiber break")]

    def near():
        found = near_link_layers(instance, cables)
        assert {layer.id() for layer in slack_layers_of(instance, cables)} <= {layer.id() for layer in found}
        return sorted(layer.id() for layer in found)

    assert near() == sorted(layer.id() for layer in files["a"])
    instance.removeMapLayers([layer.id() for layer in files["a"]])
    points = [layer for layer in instance.mapLayers().values()
              if layer.geometryType() == QgsWkbTypes.GeometryType.PointGeometry]
    first_slack = next(layer for layer in points if layer.name() == "Optical slack")
    first_break = next(layer for layer in points if layer.name() == "Fiber break")
    assert near() == sorted([first_slack.id(), first_break.id()])
    instance.removeMapLayers([layer.id() for layer in files["c"]])
    assert near() == sorted(layer.id() for layer in files["b"])


# ---------------------------------------------------------------------------
# Validate's rule D4: the loops the slack totals count, toward the same cables
# ---------------------------------------------------------------------------

#: D4's message for a stored total its loops disagree with.
D4_DIFFERS = "slack_m ({stored}) should equal the {count} slack loop(s) that name this cable ({expected})"


def _d4(project):
    """Validate's rule D4: ``[(layer id, fid, message)]``, sorted. Validate adds no layer to the project
    (asserted)."""
    from fiberq.core import validation_manager as vm
    from fiberq.core import validation_rules as vr

    rules = [rule for rule in vr.RULES if rule.id == "D4"]
    assert rules, "Validate has no rule D4"
    layers = sorted(project.mapLayers())
    result = vm.run_validation(project, rules=rules)
    assert not result.rule_errors, result.rule_errors
    assert sorted(project.mapLayers()) == layers, "Validate added a layer"
    return sorted((issue.layer_id, issue.feature_id, issue.message) for issue in result.issues)


def test_d4_reads_a_loop_in_fiberq_s_memory_slack_layer_beside_geopackage_cables(instance, tmp_path):
    """GeoPackage cables and no slack layer: Place slack makes FiberQ's memory "Optical slacks" and the total
    counts its loop. Validate counts it too, and adds no layer (new API; mutant: the slack layers of the cable's
    own data source only, while the project has a slack layer, which reads a total of 0)."""
    from support.fake_iface import FakeIface

    from fiberq.core.slack_manager import SlackManager

    cables = _cables(instance, str(tmp_path / "a.gpkg"))
    _place_slack(cables, 1, manager=SlackManager(FakeIface()))
    assert _recompute(cables, 1) == (20.0, []), "premise: the slack total counts the loop"
    assert len(instance.mapLayers()) == 2
    assert _d4(instance) == []


def test_d4_reads_loops_in_a_slack_layer_of_another_geopackage(instance, tmp_path):
    """The slack layer in a GeoPackage of its own, the only one in the project: the total and Validate both
    count its loops (new API; mutant: the slack layers of the cable's own data source only)."""
    cables = _cables(instance, str(tmp_path / "a.gpkg"))
    b = str(tmp_path / "b.gpkg")
    _table(b, "Optical_slack", "Point", SLACK_FIELDS,
           [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
            (_point(100.0), _loop(cables.id(), 1, None, 30.0, "s-2"))])
    _open(instance, b, "Optical_slack", "Optical slack")
    assert _d4(instance) == [(cables.id(), 1, D4_DIFFERS.format(stored="0", count=2, expected="50"))]
    assert _recompute(cables, 1) == (50.0, [])
    assert _d4(instance) == []


def test_d4_does_not_count_a_namesake_copy_of_the_slack_layer(instance, tmp_path):
    """A copy of the slack layer in another data source, holding the same loops: the total counts each loop
    once, from the cable's own data source, and Validate does too (new API; mutant: every slack layer of the
    project summed, which reads 100 m)."""
    a, b = str(tmp_path / "a.gpkg"), str(tmp_path / "copy.gpkg")
    cables = _cables(instance, a)
    rows = [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0, "s-1")),
            (_point(100.0), _loop(cables.id(), 1, "u-c1", 30.0, "s-2"))]
    _table(a, "Opticke_rezerve", "Point", SLACK_FIELDS, rows)
    _table(b, "Optical_slacks", "Point", SLACK_FIELDS, rows)
    _open(instance, a, "Opticke_rezerve", "Opticke_rezerve")
    _open(instance, b, "Optical_slacks", "Optical slacks")
    assert _recompute(cables, 1) == (50.0, [])
    assert _d4(instance) == []


def test_d4_checks_a_cable_beside_a_namesake_copy_of_its_layer(instance, tmp_path):
    """A copy of the cables in another data source holds every FiberQ ID, as the Preview Map's does. That does
    not make the ID of the cable a loop names shared: D4 still finds its stale total, and reads the copy's cable,
    which no loop names, as right at 0 m (new API; mutant: every cable holding the ID counted, copies too, which
    leaves the cable unchecked)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0))])
    _open(instance, a, "Optical_slack", "Optical slack")
    _cables(instance, str(tmp_path / "copy.gpkg"))
    assert _d4(instance) == [(cables.id(), 1, D4_DIFFERS.format(stored="0", count=1, expected="20"))]


def test_d4_is_silent_once_fiberq_has_totalled_every_cable(instance, tmp_path):
    """Loops of every kind in one GeoPackage: one whose Cable FiberQ UUID and stale pair name two cables, one
    named by its pair alone, one whose ID no cable holds, two pasted loops sharing their own FiberQ ID, one
    whose pair names no feature, one with no pair, and one on a cable whose ID another cable holds. Validate
    finds the totals FiberQ has not written yet, and once FiberQ has totalled each cable it finds none: both
    count the same loops toward the same cables (new API; mutants: the pair alone; loops counted once by their
    own FiberQ ID)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a, rows=(("C-1", "u-c1", 0.0), ("C-2", "u-c2", 100.0), ("C-3", "u-c3", 200.0),
                                        ("C-4", "u-dup", 300.0), ("C-5", "u-dup", 400.0)))
    layer_id = cables.id()
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [
        (_point(0.0), _loop(layer_id, 2, "u-c1", 20.0, "s-1")),
        (_point(5.0), _loop(layer_id, 1, None, 5.0, "s-2")),
        (_point(10.0), _loop(layer_id, 2, "u-c2", 7.0, "s-3")),
        (_point(15.0), _loop(layer_id, 2, "u-gone", 11.0, "s-4")),
        (_point(20.0), _loop(layer_id, 3, "u-c3", 15.0, "s-5")),
        (_point(25.0), _loop(layer_id, 3, "u-c3", 15.0, "s-5")),
        (_point(30.0), _loop(layer_id, 99, "u-c3", 4.0, "s-6")),
        (_point(35.0), _loop(None, None, "u-c2", 3.0, "s-7")),
        (_point(40.0), _loop(layer_id, 4, "u-dup", 9.0, "s-8"))])
    _open(instance, a, "Optical_slack", "Optical slack")

    assert _d4(instance) == [(layer_id, 1, D4_DIFFERS.format(stored="0", count=2, expected="25")),
                             (layer_id, 2, D4_DIFFERS.format(stored="0", count=2, expected="10")),
                             (layer_id, 3, D4_DIFFERS.format(stored="0", count=3, expected="34"))]
    totals = [_recompute(cables, fid) for fid in (1, 2, 3, 4, 5)]
    assert totals == [(25.0, []), (10.0, []), (34.0, []), (9.0, []), (0.0, [])]
    assert _d4(instance) == []


def test_d4_counts_a_loop_toward_both_cables_its_id_and_pair_name_across_a_namesake_copy(instance, tmp_path):
    """A loop beside the cables whose Cable FiberQ UUID names the cable there, and whose pair names that cable's
    namesake copy in another GeoPackage: the slack totals count it toward both, and so does Validate, so it is
    silent once both are totalled (new API; mutant: the loop counted only toward the cable its ID names)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    copy = _cables(instance, str(tmp_path / "copy.gpkg"))
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(copy.id(), 1, "u-c1", 20.0))])
    _open(instance, a, "Optical_slack", "Optical slack")

    stale = D4_DIFFERS.format(stored="0", count=1, expected="20")
    assert _d4(instance) == sorted([(cables.id(), 1, stale), (copy.id(), 1, stale)])
    assert (_recompute(cables, 1), _recompute(copy, 1)) == ((20.0, []), (20.0, []))
    assert _d4(instance) == []


def _stored_totals(layer, totals):
    """``{fid: slack_m}`` written straight through the provider, as a save made elsewhere leaves them."""
    index = layer.fields().indexOf("slack_m")
    assert layer.dataProvider().changeAttributeValues({fid: {index: metres} for fid, metres in totals.items()})


def test_d4_leaves_alone_a_copy_of_the_cables_that_carries_their_totals(instance, tmp_path):
    """A copy of the cables in another GeoPackage, as a backup or the Preview Map's, holds every FiberQ ID and
    the totals the cables had when it was made, and no loop names it: D4 says nothing of it, while it still
    reads the cables and their loops (mutants: a copy's cable judged when it is loop-less; no cable of another
    data source asked for). In the parent the copy's C-1 was reported for its 20 m with no loop."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0))])
    _open(instance, a, "Optical_slack", "Optical slack")
    assert _recompute(cables, 1) == (20.0, [])
    copy = _cables(instance, str(tmp_path / "copy.gpkg"))
    _stored_totals(copy, {1: 20.0})
    assert _d4(instance) == []
    _stored_totals(cables, {1: 25.0})
    assert _d4(instance) == [(cables.id(), 1, D4_DIFFERS.format(stored="25", count=1, expected="20"))]


def test_d4_still_finds_a_loop_less_stale_cable_beside_a_copy_of_its_layer(instance, tmp_path):
    """C-2 keeps 30 m of slack it no longer has a loop for, and a copy of the cables in another GeoPackage holds
    every FiberQ ID and the same totals: D4 reports C-2, whose layer its loops name by its layer id, and not the
    copy's C-2 (mutant: every loop-less cable whose ID another data source holds left alone, which misses C-2).
    In the parent the copy's C-2 was reported too."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0))])
    _open(instance, a, "Optical_slack", "Optical slack")
    assert _recompute(cables, 1) == (20.0, [])
    _stored_totals(cables, {2: 30.0})
    copy = _cables(instance, str(tmp_path / "copy.gpkg"))
    _stored_totals(copy, {1: 20.0, 2: 30.0})
    assert _d4(instance) == [(cables.id(), 2, D4_DIFFERS.format(stored="30", count=0, expected="0"))]


def test_d4_judges_a_second_network_whose_layer_has_the_same_name(instance, tmp_path):
    """A second network in another GeoPackage under the same layer name, with FiberQ IDs of its own and no slack
    layer of its own, so no loop names it: its cable N-1 keeps 15 m of slack with no loop, and D4 reports it, as
    the parent did (a guard; mutant: a loop-less cable left alone whenever no loop names its layer, whoever holds
    its ID)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1", 20.0))])
    _open(instance, a, "Optical_slack", "Optical slack")
    assert _recompute(cables, 1) == (20.0, [])
    second = _cables(instance, str(tmp_path / "b.gpkg"), rows=(("N-1", "u-n1", 500.0), ("N-2", "u-n2", 600.0)))
    _stored_totals(second, {1: 15.0})
    assert _d4(instance) == [(second.id(), 1, D4_DIFFERS.format(stored="15", count=0, expected="0"))]


# ---------------------------------------------------------------------------
# The column, added when a project is opened
# ---------------------------------------------------------------------------

def _open_project(monkeypatch):
    """What QGIS runs a second after it reads a project (main_plugin.py, ``_run_schema_migrations``): the plugin's
    message bar, where nothing about the column may appear."""
    from support.core_env import CoreIface, wired_plugin

    iface = CoreIface(units_per_pixel=1.0)
    # FiberQ reports to QGIS's global iface when it is given none (utils/errors.py), so this one stands in for it.
    monkeypatch.setattr("qgis.utils.iface", iface)
    plugin = wired_plugin(iface)
    plugin._run_schema_migrations()
    return iface.messageBar().messages


def test_a_project_open_gives_geopackage_and_memory_link_layers_the_column_once(instance, tmp_path, monkeypatch):
    """The slack and fibre break layers of a GeoPackage, and a memory slack layer, get the Cable FiberQ UUID column
    at the open, with its alias; the cable layers do not. The next open changes nothing in the file (before 1.8.0
    no layer got the column)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    _table(a, "Fiber_break", "Point", OLD_BREAK_FIELDS, [])
    layers = [_open(instance, a, "Optical_slack", "Optical slack"), _open(instance, a, "Fiber_break", "Fiber break"),
              _memory(instance, "Optical slacks", "Point", OLD_SLACK_FIELDS)]

    _open_project(monkeypatch)
    for layer in layers:
        index = layer.fields().indexOf("cable_uuid")
        assert index >= 0, "%s has no Cable FiberQ UUID column" % layer.name()
        assert layer.attributeAlias(index) == "Cable FiberQ UUID"
    assert "cable_uuid" in _columns(a, "Optical_slack") and "cable_uuid" in _columns(a, "Fiber_break")
    assert cables.fields().indexOf("cable_uuid") < 0

    before = _schema_version(a)
    _open_project(monkeypatch)
    assert _schema_version(a) == before, "the next open changed the file's tables"
    assert [name for name in layers[0].fields().names() if name.startswith("cable_u")] == ["cable_uuid"]


def test_a_read_only_layer_keeps_naming_its_cables_by_the_pair_and_the_log_says_why_once(instance, tmp_path,
                                                                                         monkeypatch):
    """A slack layer set read-only gets no column: one WARNING in the log, no message, and the layer keeps naming
    its cables by the pair (before 1.8.0 the open said nothing, as no column was asked for)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    _write_rows(slack, [(_point(0.0), {"tip": "Terminal", "duzina_m": 20.0, "cable_layer_id": cables.id(),
                                       "cable_fid": 1, "fiberq_uuid": "s-1"})])
    slack.setReadOnly(True)

    with _warnings("fiberq.core.cable_links", "fiberq.utils.errors", "fiberq.main_plugin") as lines:
        pushed = _open_project(monkeypatch)
    about = [line for line in lines if "cable_uuid" in line]
    assert len(about) == 1 and "read-only" in about[0], lines
    assert not [text for _method, text in pushed if "cable_uuid" in text or "Cable FiberQ UUID" in text], pushed
    assert slack.fields().indexOf("cable_uuid") < 0 and "cable_uuid" not in _columns(a, "Optical_slack")
    assert _validate(instance) == []
    assert _recompute(cables, 1) == (20.0, [])


def test_no_column_is_added_to_a_database_table_at_the_open(project, tmp_path):
    """Only a file or a memory layer gets the column: a table in a database is never altered when a project is
    opened (new API; mutant: the provider not asked, which adds the column to the layer that only says it is
    PostgreSQL's)."""
    from fiberq.core import cable_links

    a = str(tmp_path / "a.gpkg")
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    slack = _open(project, a, "Optical_slack", "Optical slack")
    slack.providerType = lambda: "postgres"

    with _warnings("fiberq.core.cable_links", "fiberq.utils.errors") as lines:
        assert cable_links.ensure_link_fields(project) == 0
    assert slack.fields().indexOf("cable_uuid") < 0 and "cable_uuid" not in _columns(a, "Optical_slack")
    assert lines == []


@pytest.mark.parametrize("source", ["PG:dbname='network' host=localhost table=\"public\".\"optical_slack\" (geom)",
                                    "/vsizip/{tmp}/network.zip/Optical_slack.gpkg|layername=Optical_slack"])
def test_no_column_is_added_to_a_database_table_or_an_archive_read_through_ogr_at_the_open(source, project, tmp_path):
    """OGR also reads tables in a database, such as PostgreSQL through "PG:", and files inside an archive: only a
    file on this computer gets the column, so neither is altered at the open, and nothing is logged for them (new
    API; mutant: any OGR layer altered). In the parent the open added the column to any OGR layer."""
    from fiberq.core import cable_links

    a = str(tmp_path / "a.gpkg")
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    slack = _open(project, a, "Optical_slack", "Optical slack")
    assert slack.providerType() == "ogr"
    slack.source = lambda: source.format(tmp=tmp_path)

    with _warnings("fiberq.core.cable_links", "fiberq.utils.errors") as lines:
        assert cable_links.ensure_link_fields(project) == 0
    assert slack.fields().indexOf("cable_uuid") < 0 and "cable_uuid" not in _columns(a, "Optical_slack")
    assert lines == []


def test_a_project_open_gives_a_slack_layer_in_a_shapefile_the_column(instance, tmp_path, monkeypatch):
    """A file layer of any format OGR writes gets the column at the open, not a GeoPackage's alone: here a
    shapefile, which keeps it in its file (mutant: GeoPackage files alone)."""
    path = str(tmp_path / "slack.shp")
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=tip:string&field=duzina_m:double", "slack", "memory")
    assert mem.dataProvider().addFeatures([_feature(mem, _point(0.0), tip="Terminal", duzina_m=20.0)])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "ESRI Shapefile"
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    slack = QgsVectorLayer(path, "Optical slack", "ogr")
    assert slack.isValid()
    instance.addMapLayer(slack)

    _open_project(monkeypatch)
    assert slack.fields().indexOf("cable_uuid") >= 0
    again = QgsVectorLayer(path, "again", "ogr")
    assert again.isValid() and again.fields().indexOf("cable_uuid") >= 0, "the file has no cable_uuid column"


def _file_geodatabase_writable():
    """True where GDAL's OpenFileGDB driver writes a File Geodatabase (GDAL 3.6 and later)."""
    from osgeo import gdal, ogr

    driver = ogr.GetDriverByName("OpenFileGDB")
    return driver is not None and driver.GetMetadataItem(gdal.DCAP_CREATE) == "YES"


@pytest.mark.parametrize("container", ["a folder of shapefiles", "a File Geodatabase"])
def test_a_project_open_gives_a_slack_layer_read_through_its_folder_the_column(instance, tmp_path, monkeypatch,
                                                                               container):
    """OGR reads some data sources as a folder: a folder of shapefiles ("<folder>|layername=..."), and a File
    Geodatabase, a folder named .gdb. A slack layer read from one is a file layer on this computer, so it gets the
    column at the open, and the data source keeps it (mutant: a path that is a file alone). In the parent the open
    gave neither of them the column, and the log said nothing about it. The File Geodatabase is written where GDAL
    can write one, from GDAL 3.6 (QGIS 3.22's image has GDAL 3.4)."""
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=tip:string&field=duzina_m:double", "slack", "memory")
    assert mem.dataProvider().addFeatures([_feature(mem, _point(0.0), tip="Terminal", duzina_m=20.0)])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    if container == "a File Geodatabase":
        if not _file_geodatabase_writable():
            pytest.skip("this GDAL cannot write a File Geodatabase (GDAL 3.6 and later can)")
        folder = str(tmp_path / "network.gdb")
        options.driverName, options.layerName, path = "OpenFileGDB", "Optical_slack", folder
    else:
        folder = str(tmp_path / "shapefiles")
        os.makedirs(folder)
        options.driverName, path = "ESRI Shapefile", os.path.join(folder, "Optical_slack.shp")
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    source = "%s|layername=Optical_slack" % folder
    slack = QgsVectorLayer(source, "Optical slack", "ogr")
    assert slack.isValid() and slack.fields().indexOf("cable_uuid") < 0
    instance.addMapLayer(slack)

    _open_project(monkeypatch)
    assert slack.fields().indexOf("cable_uuid") >= 0
    again = QgsVectorLayer(source, "again", "ogr")
    assert again.isValid() and again.fields().indexOf("cable_uuid") >= 0, "the data source has no cable_uuid column"


#: A line logged to find which signal of QGIS's message log delivers lines here.
_LOG_PROBE = "FiberQ cable link tests: can the message log be watched here?"


def _line_signals(log):
    """The signals a logged line can arrive on: QGIS 4.0 to 4.4 deliver it on ``messageReceivedWithFormat`` alone,
    3.22 to 3.44 on the three-argument ``messageReceived`` (``messageReceived(bool)`` only says one arrived)."""
    signals = []
    if hasattr(log, "messageReceivedWithFormat"):
        signals.append(log.messageReceivedWithFormat)
    try:
        signals.append(log.messageReceived[str, str, Qgis.MessageLevel])
    except (AttributeError, KeyError):
        pass  # no three-argument overload on this QGIS
    return signals


@contextlib.contextmanager
def _logged():
    """``(level, message)`` for each line QGIS's message log takes inside the block, from the first signal that
    delivers a line logged here first, and from that one only. The test skips where none does: a check that nothing
    is logged would pass there whatever happened."""
    connected = []
    for signal in _line_signals(QgsApplication.messageLog()):
        lines = []

        def take(message, _tag, level, *_format, lines=lines):
            lines.append((level, message))
        signal.connect(take)
        connected.append((signal, take, lines))
    try:
        QgsMessageLog.logMessage(_LOG_PROBE, "FiberQ tests", Qgis.MessageLevel.Info)
        heard = [entry for entry in connected if any(message == _LOG_PROBE for _level, message in entry[2])]
        if not heard:
            pytest.skip("QGIS %s delivered no line logged through QgsMessageLog.logMessage" % Qgis.QGIS_VERSION)
        for entry in connected:
            if entry is not heard[0]:
                entry[0].disconnect(entry[1])
        connected = heard[:1]
        lines = connected[0][2]
        lines.clear()
        yield lines
    finally:
        for signal, take, _lines in connected:
            signal.disconnect(take)


def _slack_file(path, driver, layer_name="Optical_slack"):
    """A slack layer with one loop, written to ``path`` by the OGR driver ``driver``."""
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=tip:string&field=duzina_m:double", "slack", "memory")
    assert mem.dataProvider().addFeatures([_feature(mem, _point(0.0), tip="Terminal", duzina_m=20.0)])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName, options.layerName = driver, layer_name
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written


@pytest.mark.parametrize("archive", ["a zipped shapefile", "a zipped GeoPackage"])
def test_a_slack_layer_read_inside_an_archive_gets_no_column_at_the_open_and_the_log_says_nothing_of_it(
        archive, instance, tmp_path, monkeypatch):
    """OGR reads a file inside a ZIP archive through GDAL's /vsizip/ ("/vsizip/<archive>/<file>"), and cannot add a
    column there. Such a slack layer is no file on this computer, so the open asks for no column: the archive is
    left as it was, and nothing in QGIS's log speaks of the column. A FlatGeobuf file beside it still gets the
    column (new API; mutant: no OGR layer is a file on this computer). In the parent the archive counted as the
    layer's file, so the open asked for the column and logged that the data source does not allow new columns."""
    packed = tmp_path / "packed"
    packed.mkdir()
    archive_path = str(tmp_path / "network.zip")
    if archive == "a zipped shapefile":
        _slack_file(str(packed / "Optical_slack.shp"), "ESRI Shapefile")
        source = "/vsizip/%s/Optical_slack.shp" % archive_path
    else:
        _slack_file(str(packed / "network.gpkg"), "GPKG")
        source = "/vsizip/%s/network.gpkg|layername=Optical_slack" % archive_path
    with zipfile.ZipFile(archive_path, "w") as zipped:
        for path in sorted(packed.iterdir()):
            zipped.write(str(path), path.name)
    with open(archive_path, "rb") as zipped:
        before = zipped.read()
    slack = QgsVectorLayer(source, "Optical slack", "ogr")
    assert slack.isValid() and slack.fields().indexOf("cable_uuid") < 0
    _slack_file(str(tmp_path / "slack.fgb"), "FlatGeobuf")
    beside = QgsVectorLayer(str(tmp_path / "slack.fgb"), "Optical slack", "ogr")
    assert beside.isValid()
    instance.addMapLayers([slack, beside])

    with _logged() as lines:
        pushed = _open_project(monkeypatch)
    # The uuid migration's information lines list each layer's columns, the FlatGeobuf file's cable_uuid among them.
    about = [message for level, message in lines if "cable_uuid" in message and level != Qgis.MessageLevel.Info]
    assert about == [], about
    assert not [text for _method, text in pushed if "cable_uuid" in text or "Cable FiberQ UUID" in text], pushed
    assert slack.fields().indexOf("cable_uuid") < 0
    with open(archive_path, "rb") as zipped:
        assert zipped.read() == before, "the archive changed"
    assert beside.fields().indexOf("cable_uuid") >= 0, "the FlatGeobuf file beside it got no column"


#: What another program does with the GeoPackage while the project opens: SQLite statements on a connection of its
#: own, the transaction they start kept open. A reader holds up a column added only while the file is in
#: rollback-journal mode, as QGIS 3.40, 4.2 and 4.4 leave a GeoPackage they have only read; QGIS 3.22 puts it in WAL
#: mode as it opens a layer of it, and there a writer alone holds the column up.
LOCKS = {"writing": ("BEGIN IMMEDIATE",), "reading": ("BEGIN", "SELECT count(*) FROM Optical_slack")}


@pytest.mark.parametrize("doing", sorted(LOCKS))
def test_a_geopackage_another_program_has_locked_does_not_hold_up_the_open(instance, tmp_path, monkeypatch, doing):
    """Another program has the GeoPackage locked at the open, writing to it or reading it in a transaction of its
    own: the open asks the file once, without waiting, leaves its slack and fibre break layers without the column
    and names each in a WARNING in the log, no message, and is done in well under a second; the next open, with
    the lock given back, adds the column (new API; mutants: the file not asked, asked with a wait, asked for each
    layer, asked for a writer's lock alone). A reader of a file in WAL mode holds nothing up: the open adds the
    column at once. In the parent the open waited on the lock, seconds for each layer, and then went on without
    the column."""
    from fiberq.core import cable_links

    a = str(tmp_path / "a.gpkg")
    _cables(instance, a)
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    _table(a, "Fiber_break", "Point", OLD_BREAK_FIELDS, [])
    layers = [_open(instance, a, "Optical_slack", "Optical slack"), _open(instance, a, "Fiber_break", "Fiber break")]

    other = sqlite3.connect(a, timeout=0, isolation_level=None)
    locked = doing == "writing" or other.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
    for sql in LOCKS[doing]:
        other.execute(sql).fetchall()
    asked = []
    connect = sqlite3.connect
    try:
        with monkeypatch.context() as patch, _warnings("fiberq.core.cable_links", "fiberq.utils.errors") as lines:
            patch.setattr(sqlite3, "connect", lambda *args, **kwargs: asked.append(args[0]) or connect(*args, **kwargs))
            started = time.perf_counter()
            added = cable_links.ensure_link_fields(instance)
            took = time.perf_counter() - started
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert took < 1.0, "the open waited %.1f s on the lock" % took
    assert len(asked) == 1, asked
    if not locked:
        assert added == 2 and not [line for line in lines if "locked" in line], lines
        assert "cable_uuid" in _columns(a, "Optical_slack") and "cable_uuid" in _columns(a, "Fiber_break")
        return
    assert added == 0 and [layer.fields().indexOf("cable_uuid") for layer in layers] == [-1, -1]
    about = [line for line in lines if "cable_uuid" in line]
    assert len(about) == 2 and all("next opened" in line for line in about), lines

    pushed = _open_project(monkeypatch)
    assert not [text for _method, text in pushed if "cable_uuid" in text], pushed
    assert all(layer.fields().indexOf("cable_uuid") >= 0 for layer in layers)
    assert "cable_uuid" in _columns(a, "Optical_slack") and "cable_uuid" in _columns(a, "Fiber_break")


def test_the_open_asks_a_geopackage_in_wal_mode_once(instance, tmp_path, monkeypatch):
    """A GeoPackage in WAL mode, whose slack and fibre break tables each one layer reads, gets the column through the
    provider: the open asks the file once, for its lock, opens no other SQLite connection to it, and gives both
    layers the column, with nothing in the log (mutant: each table's columns read before the provider's add). In the
    parent the open read each table's columns on a connection of its own: three connections."""
    from fiberq.core import cable_links

    a = str(tmp_path / "a.gpkg")
    _cables(instance, a)
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    _table(a, "Fiber_break", "Point", OLD_BREAK_FIELDS, [])
    with contextlib.closing(sqlite3.connect(a, isolation_level=None)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    layers = [_open(instance, a, "Optical_slack", "Optical slack"), _open(instance, a, "Fiber_break", "Fiber break")]
    asked = []
    connect = sqlite3.connect
    with monkeypatch.context() as patch, _warnings("fiberq.core.cable_links", "fiberq.utils.errors") as lines:
        patch.setattr(sqlite3, "connect", lambda *args, **kwargs: asked.append(args[0]) or connect(*args, **kwargs))
        added = cable_links.ensure_link_fields(instance)
    assert len(asked) == 1, asked
    assert added == 2 and not [line for line in lines if "cable_uuid" in line], lines
    assert all(layer.fields().indexOf("cable_uuid") >= 0 for layer in layers)
    assert "cable_uuid" in _columns(a, "Optical_slack") and "cable_uuid" in _columns(a, "Fiber_break")


def test_a_geopackage_refused_for_another_reason_than_a_lock_gets_the_column_as_before(
        instance, tmp_path, monkeypatch):
    """SQLite refuses the open's question for another reason than a lock, as for a read-only file ("attempt to
    write a readonly database", injected: the write bit does not stop root): the open adds the column as it did
    before it asked, and says nothing of a lock (mutant: every refusal taken for a lock)."""
    from fiberq.core import cable_links

    a = str(tmp_path / "a.gpkg")
    _cables(instance, a)
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS, [])
    slack = _open(instance, a, "Optical_slack", "Optical slack")

    def refused(*_args, **_kwargs):
        raise sqlite3.OperationalError("attempt to write a readonly database")

    with monkeypatch.context() as patch, _warnings("fiberq.core.cable_links", "fiberq.utils.errors") as lines:
        patch.setattr(sqlite3, "connect", refused)
        added = cable_links.ensure_link_fields(instance)
    assert added == 1 and slack.fields().indexOf("cable_uuid") >= 0
    assert not [line for line in lines if "locked" in line], lines
    assert "cable_uuid" in _columns(a, "Optical_slack")


# ---------------------------------------------------------------------------
# A column of the user's own named cable_uuid
# ---------------------------------------------------------------------------

#: The custom property FiberQ marks a layer with when the layer's cable_uuid column is its own. The test's own copy,
#: so it runs on any tree.
MARK = "fiberq/cable_uuid_column"
#: A cable_uuid column a 1.7.0 slack or fibre break layer can have of the user's own: its type in a layer URI and
#: the value a row of it holds. No cable holds the UUID-shaped one as its FiberQ ID.
USERS_COLUMNS = {"text": ("string", "K-17"), "uuid-shaped": ("string", "0b5e7c1a-4f7d-4e8a-9d65-2f3c4b5a6d7e"),
                 "integer": ("integer", 17), "real": ("double", 17.5)}
#: A 1.7.0 fibre break layer with every column the fibre break tool writes.
TOOL_BREAK_FIELDS = OLD_BREAK_FIELDS + "&field=segments_hit:integer&field=vreme:string"


def _disk(path, sql):
    """The rows ``sql`` reads from the GeoPackage at ``path``, read-only."""
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return db.execute(sql).fetchall()


def _alias(layer):
    return layer.attributeAlias(layer.fields().indexOf("cable_uuid"))


def _users_layer(project, path, cables, which, value, column_type="string"):
    """A 1.7.0 slack ("Optical slack") or fibre break ("Fiber break") layer of the GeoPackage at ``path`` with a
    ``cable_uuid`` column of the user's own of ``column_type``: one row on C-1, named by its pair, holding
    ``value`` there (a 20 m loop, or a break 50 m along). Opened in ``project``."""
    if which == "Optical slack":
        table, fields = "Optical_slack", OLD_SLACK_FIELDS
        row = dict(_loop(cables.id(), 1, value), fiberq_uuid="s-1")
    else:
        table, fields = "Fiber_break", TOOL_BREAK_FIELDS
        row = {"naziv": "Fiber break", "cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": value,
               "distance_m": 50.0, "segments_hit": 1, "fiberq_uuid": "b-1"}
    at = _point(0.0) if table == "Optical_slack" else _point(50.0)
    _table(path, table, "Point", fields + "&field=cable_uuid:" + column_type, [(at, row)])
    return _open(project, path, table, which)


def _users_slack(project, path, kind):
    """GeoPackage cables C-1 and C-2, C-1's slack total 20 m, and a 1.7.0 slack layer whose ``cable_uuid`` column
    is the user's (``USERS_COLUMNS[kind]``), with the 20 m loop on C-1: ``(cables, slack layer, the loop's value)``."""
    cables = _cables(project, path)
    assert cables.dataProvider().changeAttributeValues({1: {cables.fields().indexOf("slack_m"): 20.0}})
    column_type, value = USERS_COLUMNS[kind]
    return cables, _users_layer(project, path, cables, "Optical slack", value, column_type), value


def _opened(monkeypatch):
    """The plugin of :func:`_open_project`, after it opened the project: its open step and its layersAdded hook."""
    from support.core_env import CoreIface, wired_plugin

    iface = CoreIface(units_per_pixel=1.0)
    monkeypatch.setattr("qgis.utils.iface", iface)
    plugin = wired_plugin(iface)
    plugin._run_schema_migrations()
    return plugin


def _record_break(monkeypatch, x, y):
    """FiberQ's fibre break tool, a click at (x, y) on a cable: the break goes to the project's Fiber break layer, or
    to one it makes, and is saved (asserted)."""
    from unittest import mock

    from qgis.PyQt.QtWidgets import QMessageBox
    from support.core_env import CoreIface

    from fiberq.addons.fiber_break import FiberBreakTool
    from fiberq.utils.errors import OperationErrors

    for name in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *args, **kwargs: pytest.fail(str(args[-1]))))
    tool = FiberBreakTool.__new__(FiberBreakTool)
    tool.iface = CoreIface()
    tool.canvas = tool.iface.mapCanvas()
    tool.snap_marker = mock.MagicMock()
    with OperationErrors("Fiber break", tool.iface) as errors:
        tool._record_break(QgsPointXY(x, y), errors)
    assert not errors.problems, errors.problems


def _bundle(project, path, layers):
    """FiberQ's bundle export of ``layers`` to ``path``: its warnings."""
    from fiberq.core.interchange_bundle import InterchangeBundleWriter

    result = InterchangeBundleWriter(project).write(str(path), layers=layers)
    assert result.ok, result.errors
    return result.warnings


@pytest.mark.parametrize("kind", sorted(USERS_COLUMNS))
def test_the_open_leaves_a_cable_uuid_column_of_the_user_s_own_as_it_is(kind, instance, tmp_path, monkeypatch):
    """A 1.7.0 slack layer with a cable_uuid column the user made: K-17, a UUID no cable holds, an integer or a real
    number. The open gives it no alias and no mark, changes nothing in the file, and says so in one WARNING in the
    log, no message; a layer added later and the reads after it add none (new API; mutant: the log names the
    column at every judgement). In the parent FiberQ took any column of that name for its own and gave it its
    alias."""
    from fiberq.core.cable_links import link_fields

    a = str(tmp_path / "a.gpkg")
    cables, slack, value = _users_slack(instance, a, kind)
    before = _schema_version(a)

    with _warnings("fiberq.core.cable_links", "fiberq.utils.errors", "fiberq.main_plugin") as lines:
        plugin = _opened(monkeypatch)
        assert _alias(slack) != "Cable FiberQ UUID"
        assert link_fields(slack).uuid == ""
        other = _memory(instance, "Poles", "Point", "field=tip:string")
        plugin._on_layers_added([other])
        assert link_fields(slack).uuid == ""
        assert _validate(instance) == []
    about = [line for line in lines if "cable_uuid" in line]
    assert len(about) == 1 and "'Optical slack'" in about[0] and "user's own" in about[0], lines
    assert not [text for _method, text in plugin.iface.messageBar().messages if "cable_uuid" in text]
    assert slack.customProperty(MARK) is None
    assert _schema_version(a) == before, "the open changed the file's tables"
    assert _disk(a, 'SELECT cable_uuid FROM "Optical_slack"') == [(value,)]


@pytest.mark.parametrize("kind", sorted(USERS_COLUMNS))
def test_validate_the_totals_and_place_slack_name_the_cables_of_a_user_s_column_s_layer_by_the_pair(
        kind, instance, tmp_path, monkeypatch):
    """The layer names its cables by the pair, as in 1.7.0: no B1-B3, D4 silent, C-1's slack total still 20 m, and
    Place slack names C-2 by its pair and leaves the user's column empty on its loop, the old loop's value as it
    was. In the parent B1 reported the user's value as a FiberQ ID no cable holds, D4 and the total dropped the
    loop, and Place slack wrote C-2's ID into the column (QGIS 4 refused that in a number column at the save, and
    QGIS 3.22 stored 0)."""
    a = str(tmp_path / "a.gpkg")
    cables, slack, value = _users_slack(instance, a, kind)
    _open_project(monkeypatch)

    assert _validate(instance) == []
    assert _d4(instance) == []
    assert _recompute(cables, 1) == (20.0, [])
    _place_slack(cables, 2, side="do")
    assert _disk(a, 'SELECT cable_layer_id, cable_fid, cable_uuid FROM "Optical_slack" ORDER BY fid') == [
        (cables.id(), 1, value), (cables.id(), 2, None)]
    assert _validate(instance) == []


@pytest.mark.parametrize("kind", ["text", "integer"])
def test_generate_saves_its_loops_beside_a_user_s_cable_uuid_column(kind, instance, tmp_path, monkeypatch):
    """Generate on C-2 saves its two loops, named by the pair, with the user's column left empty on them and
    without FiberQ's alias. In the parent it wrote C-2's FiberQ ID into a text column, and an integer column failed
    the save: "Created 0 slacks." on QGIS 4, 0 stored on QGIS 3.22."""
    from qgis.PyQt.QtWidgets import QMessageBox
    from support.core_env import CoreIface

    from fiberq.core.slack_manager import SlackManager

    a = str(tmp_path / "a.gpkg")
    cables, slack, value = _users_slack(instance, a, kind)
    _open_project(monkeypatch)
    said = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *args, **kwargs: said.append(str(args[-1]))))
    cables.selectByIds([2])

    SlackManager(CoreIface()).generate_terminal_slack_for_selected()
    assert said == ["Created 2 slacks."]
    assert _disk(a, 'SELECT cable_fid, cable_uuid FROM "Optical_slack" ORDER BY fid') == [
        (1, value), (2, None), (2, None)]
    assert _alias(slack) != "Cable FiberQ UUID"
    assert _validate(instance) == []


@pytest.mark.parametrize("which", ["Optical slack", "Fiber break"])
def test_the_bundle_keeps_the_values_of_a_user_s_cable_uuid_column_in_fq_extra_json(which, instance, tmp_path,
                                                                                    monkeypatch):
    """A slack or fibre break layer whose cable_uuid column is the user's, holding W-17: the bundle names the cable
    by its FiberQ ID, found from the pair, and keeps W-17 in fq_extra_json under the column's name, with the
    warning that says so, as 1.7.0 wrote it. In the parent the bundle took W-17 for the cable's FiberQ ID."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    link = _users_layer(instance, a, cables, which, "W-17")
    _open_project(monkeypatch)

    warnings = _bundle(instance, tmp_path / "b.gpkg", [cables, link])
    ((cable_uuid, extra),) = _disk(str(tmp_path / "b.gpkg"), 'SELECT cable_uuid, fq_extra_json FROM "%s"' % which)
    assert (cable_uuid, json.loads(extra) if extra else None) == ("u-c1", {"cable_uuid": "W-17"})
    assert any(("fq_extra_json under their own names: %s.cable_uuid" % which) in line for line in warnings), warnings


@pytest.mark.parametrize("kind", ["integer", "real"])
def test_an_empty_number_column_named_cable_uuid_stays_the_user_s(kind, instance, tmp_path, monkeypatch):
    """A number column can hold no FiberQ ID: an empty one is not taken at the open, has no mark and no alias, and
    Place slack leaves it empty (new API; mutant: the column's type not asked, which takes the empty column). In
    the parent Place slack wrote C-1's FiberQ ID into it, which QGIS 4 refused at the save and QGIS 3.22 stored as
    0."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    column_type = USERS_COLUMNS[kind][0]
    _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS + "&field=cable_uuid:" + column_type, [])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    _open_project(monkeypatch)

    _place_slack(cables, 1)
    assert _disk(a, 'SELECT cable_fid, cable_uuid FROM "Optical_slack"') == [(1, None)]
    assert slack.customProperty(MARK) is None
    assert _alias(slack) != "Cable FiberQ UUID"


@pytest.mark.parametrize("orphans", [1, 500])
def test_fiberq_s_own_column_with_orphan_rows_and_no_mark_stays_fiberq_s(orphans, instance, tmp_path, monkeypatch):
    """A 1.8.0 slack layer loaded into another project, so without FiberQ's mark: one loop names C-1 by its FiberQ
    ID, and one, or 500 that sort before it, an ID no cable holds any more. A cable holds one of the column's
    values, so the column is FiberQ's: it keeps its alias, B1 names the orphans by their FiberQ IDs, and Place
    slack writes C-2's (mutants: every value held by a cable, which takes the column for the user's; the first 500
    values looked for alone)."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    gone = ["a-gone-%03d" % number for number in range(orphans)]
    rows = [(_point(0.0), _loop(cables.id(), 1, "u-c1", own="s-1"))]
    rows += [(_point(5.0), _loop(cables.id(), 2, value, own="s-%s" % value)) for value in gone]
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, rows)
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    _open_project(monkeypatch)

    assert _alias(slack) == "Cable FiberQ UUID"
    assert sorted(message for _rule, _layer, _fid, message in _validate(instance)) == [
        GONE.format(uuid=value) for value in gone]
    _place_slack(cables, 2, side="do")
    assert _disk(a, 'SELECT cable_uuid FROM "Optical_slack" ORDER BY fid DESC LIMIT 1') == [("u-c2",)]


def test_a_bundle_imported_into_a_layer_with_a_user_s_cable_uuid_column_leaves_the_column_alone(
        instance, tmp_path, monkeypatch):
    """A bundle's loop on its cable C-3, imported into a project whose slack layer has a cable_uuid column of the
    user's own: the loop names C-3 by the pair, and the user's column stays empty on it. In the parent the import
    wrote C-3's FiberQ ID into that column."""
    from fiberq.core.interchange_import import InterchangeBundleReader

    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    _users_layer(instance, a, cables, "Optical slack", "K-17")
    _open_project(monkeypatch)
    source = QgsProject()
    source.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    theirs = _cables(source, str(tmp_path / "theirs.gpkg"), rows=(("C-3", "u-c3", 200.0),))
    loops = _memory(source, "Optical slack", "Point", SLACK_FIELDS, [(_point(0.0, 200.0),
                                                                     _loop(theirs.id(), 1, "u-c3", own="s-9"))])
    _bundle(source, tmp_path / "b.gpkg", [theirs, loops])
    source.removeAllMapLayers()

    assert InterchangeBundleReader(instance).read(str(tmp_path / "b.gpkg")).ok
    c3 = _numbered(cables, "C-3")
    assert _disk(a, 'SELECT cable_layer_id, cable_fid, cable_uuid FROM "Optical_slack" ORDER BY fid') == [
        (cables.id(), 1, "K-17"), (cables.id(), c3, None)]
    assert _validate(instance) == []


def _made(made, instance, tmp_path, monkeypatch):
    """The layer FiberQ's ``made`` gave a cable_uuid column, with one row naming C-1 of ``cables`` by its FiberQ ID:
    ``(cables, link layer)``."""
    from support.core_env import CoreIface, wired_plugin
    from support.fake_iface import FakeIface

    from fiberq.core.slack_manager import SlackManager

    a = str(tmp_path / "a.gpkg")
    if made == "a bundle import":
        from fiberq.core.interchange_import import InterchangeBundleReader

        source = QgsProject()
        source.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        cables = _cables(source, a)
        slack = _memory(source, "Optical slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1"))])
        _bundle(source, tmp_path / "b.gpkg", [cables, slack])
        source.removeAllMapLayers()
        assert InterchangeBundleReader(instance).read(str(tmp_path / "b.gpkg")).ok
        (cables,) = instance.mapLayersByName("Underground cables")
        (slack,) = instance.mapLayersByName("Optical slack")
        return cables, slack
    cables = _cables(instance, a)
    if made in ("the open", "the open, the column found empty"):
        _table(a, "Optical_slack", "Point", OLD_SLACK_FIELDS if made == "the open" else SLACK_FIELDS, [])
        slack = _open(instance, a, "Optical_slack", "Optical slack")
        _open_project(monkeypatch)
        _place_slack(cables, 1)
        return cables, slack
    if made == "the fibre break tool":
        _record_break(monkeypatch, 50.0, 0.0)
        (breaks,) = instance.mapLayersByName("Fiber break")
        return cables, breaks
    manager = SlackManager(FakeIface()) if made == "Place slack" else wired_plugin(CoreIface()).slack_manager
    _place_slack(cables, 1, manager=manager)
    (slack,) = instance.mapLayersByName("Optical slacks")
    return cables, slack


@pytest.mark.parametrize("made", ["the open", "the open, the column found empty", "Place slack",
                                  "the plugin's Place slack", "the fibre break tool", "a bundle import"])
def test_a_column_fiberq_made_or_took_stays_fiberq_s_once_no_cable_holds_its_values(
        made, instance, tmp_path, monkeypatch):
    """The cable_uuid column FiberQ added at the open, took there empty, or made with its layer carries FiberQ's mark,
    so when the cable its row names is deleted the column is still FiberQ's at the next open, and B1 (B2 for a
    break) names the row by the FiberQ ID (new API: the mark; mutants: the mark not read, and each place's mark
    left out). Without the mark no cable holds a value of the column, which would make it the user's."""
    cables, link = _made(made, instance, tmp_path, monkeypatch)
    assert _value(next(link.getFeatures()), "cable_uuid") == "u-c1", "premise: the row names C-1 by its ID"
    assert link.customProperty(MARK) in (True, "true"), "no mark"

    assert cables.dataProvider().deleteFeatures([next(cables.getFeatures()).id()])
    _open_project(monkeypatch)
    assert _alias(link) == "Cable FiberQ UUID"
    rows = [(rule, message) for rule, layer, _fid, message in _validate(instance) if layer == link.name()]
    assert rows == [("B2" if link.name() == "Fiber break" else "B1", GONE.format(uuid="u-c1"))]


def test_the_fibre_break_layer_keeps_fiberq_s_mark_through_its_style(instance):
    """The fibre break tool styles its layer with a QML file at every break, and the QML's custom properties
    replace the layer's: FiberQ's mark is kept (new API; mutant: the style put over the mark)."""
    from support.core_env import CoreIface

    from fiberq.addons.fiber_break import FiberBreakTool

    tool = FiberBreakTool.__new__(FiberBreakTool)
    tool.iface = CoreIface()
    tool.canvas = tool.iface.mapCanvas()
    made = tool._ensure_break_layer()
    assert made.customProperty(MARK) in (True, "true"), "no mark on the new layer"
    again = tool._ensure_break_layer()
    assert again.id() == made.id(), "premise: the tool's existing layer, styled again"
    assert again.customProperty(MARK) in (True, "true"), "the style took the mark off"


def test_a_slack_layer_a_bundle_import_makes_carries_fiberq_s_mark(instance, tmp_path):
    """The import marks the slack layer it makes, before anything reads its column: here its one loop names no
    cable, so nothing does (new API; mutant: the import's mark left out)."""
    from fiberq.core.interchange_import import InterchangeBundleReader

    source = QgsProject()
    source.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    loops = _memory(source, "Optical slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(None, None, None))])
    _bundle(source, tmp_path / "b.gpkg", [loops])
    source.removeAllMapLayers()

    assert InterchangeBundleReader(instance).read(str(tmp_path / "b.gpkg")).ok
    (slack,) = instance.mapLayersByName("Optical slack")
    assert slack.fields().indexOf("cable_uuid") >= 0
    assert slack.customProperty(MARK) in (True, "true")


def test_whose_column_it_is_is_judged_again_when_a_layer_is_added(instance, tmp_path, monkeypatch):
    """A slack layer read before the cable layer its loops name by FiberQ ID is in the project: no cable holds its
    values yet, so its column reads as the user's. Adding the cable layer drops that judgement (main_plugin.py,
    _on_layers_added) and the next read takes the column for FiberQ's (new API; mutant: the judgement kept until
    the next open). In the parent any column of that name was FiberQ's."""
    from fiberq.core.cable_links import link_fields

    a, b = str(tmp_path / "a.gpkg"), str(tmp_path / "b.gpkg")
    _table(b, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_line(0.0), {"naziv": "C-1", "duzina_m": 100.0, "slack_m": 0.0, "total_len_m": 100.0,
                          "fiberq_uuid": "u-c1"})])
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop("elsewhere", 1, "u-c1"))])
    slack = _open(instance, a, "Optical_slack", "Optical slack")
    plugin = _opened(monkeypatch)
    assert link_fields(slack).uuid == ""

    cables = _open(instance, b, "Underground_cables", "Underground cables")
    plugin._on_layers_added([cables])
    assert link_fields(slack).uuid == "cable_uuid"


@pytest.mark.parametrize("which", ["Optical slack", "Fiber break"])
def test_a_user_s_cable_uuid_column_stays_the_user_s_after_fiberq_s_tool_a_project_save_and_a_reopen(
        which, instance, tmp_path, monkeypatch):
    """Place slack, or the fibre break tool, on C-2 of a layer whose cable_uuid column is the user's, then the project
    saved, closed and opened again: the column is still the user's, with no mark and no alias, the new row's value
    empty and the old one's as it was, and Validate finds nothing. In the parent the tool wrote C-2's FiberQ ID
    into the column."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    table = which.replace(" ", "_")
    _users_layer(instance, a, cables, which, "K-17")
    _open_project(monkeypatch)
    if which == "Optical slack":
        _place_slack(cables, 2, side="do")
    else:
        _record_break(monkeypatch, 50.0, 100.0)

    path = str(tmp_path / "network.qgz")
    assert instance.write(path)
    instance.clear()
    assert instance.read(path)
    _open_project(monkeypatch)
    (link,) = instance.mapLayersByName(which)
    assert link.customProperty(MARK) is None
    assert _alias(link) != "Cable FiberQ UUID"
    assert _disk(a, 'SELECT cable_fid, cable_uuid FROM "%s" ORDER BY fid' % table) == [(1, "K-17"), (2, None)]
    assert _validate(instance) == []


@pytest.mark.parametrize("kind", ["text", "integer"])
@pytest.mark.parametrize("when", ["at the open", "added after the open"])
def test_the_fibre_break_tool_leaves_a_user_s_cable_uuid_column_alone(when, kind, instance, tmp_path, monkeypatch):
    """A 1.7.0 fibre break layer whose cable_uuid column is the user's, W-17 or 17 on its one break, in the project at
    the open or added after it: a break on C-2 is saved, named by the pair, with the column empty; no alias, no B1
    or B2; and the bundle keeps the user's value in fq_extra_json with the warning. In the parent the tool wrote
    C-2's FiberQ ID into the column: QGIS 4 refused that in an integer column at the save, and QGIS 3.22 stored
    0."""
    a = str(tmp_path / "a.gpkg")
    cables = _cables(instance, a)
    column_type, value = ("string", "W-17") if kind == "text" else ("integer", 17)
    if when == "at the open":
        breaks = _users_layer(instance, a, cables, "Fiber break", value, column_type)
        _open_project(monkeypatch)
    else:
        _open_project(monkeypatch)
        breaks = _users_layer(instance, a, cables, "Fiber break", value, column_type)

    _record_break(monkeypatch, 50.0, 100.0)
    assert _disk(a, 'SELECT cable_layer_id, cable_fid, cable_uuid FROM "Fiber_break" ORDER BY fid') == [
        (cables.id(), 1, value), (cables.id(), 2, None)]
    assert _alias(breaks) != "Cable FiberQ UUID"
    assert _validate(instance) == []
    warnings = _bundle(instance, tmp_path / "b.gpkg", [cables, breaks])
    rows = _disk(str(tmp_path / "b.gpkg"), 'SELECT cable_uuid, fq_extra_json FROM "Fiber break" ORDER BY cable_uuid')
    assert [(cable_uuid, json.loads(extra) if extra else None) for cable_uuid, extra in rows] == [
        ("u-c1", {"cable_uuid": value}), ("u-c2", None)]
    assert any("fq_extra_json under their own names: Fiber break.cable_uuid" in line for line in warnings), warnings


# ---------------------------------------------------------------------------
# The hook's life cycle
# ---------------------------------------------------------------------------

def test_the_plugin_runs_link_keeping_between_the_id_sweep_and_the_lengths():
    """FiberQPlugin needs a live iface, so the wiring is read from the source, as test_identity_sync does: the
    keeping is installed after the FiberQ ID sweep and before the dispatcher, which runs the three hooks in that
    order, and unload() takes it down after the sweep and before the dispatcher."""
    import fiberq.main_plugin as mp

    initgui = inspect.getsource(mp.FiberQPlugin.initGui)
    assert "hooks=[self._identity_sync, self._link_sync, self._length_sync]" in initgui
    calls = ("install_identity_sync(", "install_link_sync(", "install_commit_dispatch(")
    order = [initgui.index(call) for call in calls]
    assert order == sorted(order), order
    unload = inspect.getsource(mp.FiberQPlugin.unload)
    assert "links.detach()" in unload and "self._link_sync = None" in unload
    order = [unload.index(call) for call in ("identity.detach()", "links.detach()", "dispatch.detach()")]
    assert order == sorted(order), order


def test_link_keeping_watches_each_recorded_layer_once_and_lets_go_at_detach(project, monkeypatch):
    """In an automatic transaction group link keeping records the rows of a layer at its save and forgets them
    when the layer's next edit session starts: one editingStarted slot per recorded layer, made once whatever the
    number of saves, and gone at detach with the project's three slots (new API; mutant: the slot made at every
    save)."""
    from fiberq.core import link_sync
    from fiberq.utils.errors import OperationErrors

    monkeypatch.setattr(link_sync, "is_passthrough", lambda layer: True)    # an automatic group's save
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(0.0), {"naziv": "C-1", "fiberq_uuid": "u-c1"})])
    slack = _memory(project, "Optical slack", "Point", SLACK_FIELDS)
    breaks = _memory(project, "Fiber break", "Point", BREAK_FIELDS)

    def receivers():
        return (project.receivers(project.layersAdded), project.receivers(project.layersWillBeRemoved),
                project.receivers(project.cleared))
    before = receivers()
    sync = link_sync.LinkSync(project)
    sync.attach()
    sync.attach()
    assert receivers() == tuple(count + 1 for count in before)
    for layer in (slack, breaks):
        assert layer.startEditing()
        _add(layer, _point(5.0), cable_layer_id=cables.id(), cable_fid=1)
    for _save_number in range(3):
        sync.sweep([slack, breaks], OperationErrors("Save"))
    assert (slack.receivers(slack.editingStarted), breaks.receivers(breaks.editingStarted)) == (1, 1)
    assert sorted(sync._records) == sorted([slack.id(), breaks.id()])

    sync.detach()
    sync.detach()
    assert (slack.receivers(slack.editingStarted), breaks.receivers(breaks.editingStarted)) == (0, 0)
    assert receivers() == before
    assert sync._records == {} and sync._record_slots == {}
    slack.rollBack()
    breaks.rollBack()


def test_no_link_keeping_runs_once_it_is_detached(project, monkeypatch):
    """A save dispatched after LinkSync.detach() runs none of its code, even if the dispatcher still lists it (new
    API; mutant: sweep without its attached check)."""
    from fiberq.core import cable_links
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.link_sync import LinkSync

    kept = []
    real = cable_links.keep_links_in_buffer

    def spy(layer, *args, **kwargs):
        kept.append(layer.name())
        return real(layer, *args, **kwargs)
    monkeypatch.setattr(cable_links, "keep_links_in_buffer", spy)
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(0.0), {"naziv": "C-1", "fiberq_uuid": "u-c1"})])
    slack = _memory(project, "Optical slack", "Point", SLACK_FIELDS)
    sync = LinkSync(project)
    sync.attach()
    dispatch = CommitDispatch(project, [sync])
    dispatch.attach()
    try:
        assert slack.startEditing()
        _add(slack, _point(5.0), cable_layer_id=cables.id(), cable_fid=1)
        _save(slack)
        assert kept == ["Optical slack"], "premise: a save runs link keeping"
        (row,) = list(slack.getFeatures())
        assert row["cable_uuid"] == "u-c1", "premise: link keeping gave the loop its cable's FiberQ ID"
        sync.detach()
        assert slack.startEditing()
        _add(slack, _point(50.0), cable_layer_id=cables.id(), cable_fid=1)
        _save(slack)
        assert kept == ["Optical slack"], "link keeping ran after detach"
    finally:
        dispatch.detach()


# ---------------------------------------------------------------------------
# Save all and auto-save: the writer numbers a memory layer's features again
# ---------------------------------------------------------------------------

class _Bar:
    def __init__(self):
        self.warnings = []
        self.successes = []
        self.notes = []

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
    """What Save all and auto-save ask of QGIS's iface, and of the plugin's core for auto-save's button."""

    def __init__(self):
        self.bar = _Bar()
        self.iface = self
        self.action_auto_gpkg = None

    def messageBar(self):
        return self.bar

    def mainWindow(self):
        return None


def _renumbered(project, loop_uuid=None, break_uuid=None, uuids=("u-c1", "u-c2", "u-c3", "u-c4"), break_fid=3):
    """Memory cables C-1, C-2, ... holding ``uuids``, 100 m each along y = 10, 20, ..., with C-2 deleted, so a
    save into a GeoPackage writes C-3, feature 3, as feature 2; a slack loop on C-3 and a fibre break on cable
    ``break_fid``, each with the Cable FiberQ UUID given. The three layers."""
    cables = _memory(project, "Underground cables", "LineString", CABLE_FIELDS,
                     [(_line(10.0 * number), {"naziv": "C-%d" % number, "duzina_m": 100.0, "slack_m": 0.0,
                                              "total_len_m": 100.0, "fiberq_uuid": value})
                      for number, value in enumerate(uuids, 1)])
    assert cables.dataProvider().deleteFeatures([2])
    slack = _memory(project, "Optical slack", "Point", SLACK_FIELDS,
                    [(_point(0.0, 30.0), _loop(cables.id(), 3, loop_uuid))])
    breaks = _memory(project, "Fiber break", "Point", BREAK_FIELDS,
                     [(_point(50.0, 10.0 * break_fid), {"naziv": "Fiber break", "cable_layer_id": cables.id(),
                                                        "cable_fid": break_fid, "cable_uuid": break_uuid,
                                                        "distance_m": 50.0, "fiberq_uuid": "b-1"})])
    return cables, slack, breaks


def _save_all(monkeypatch, target):
    """FiberQ's Save all layers to GeoPackage, the file dialog answered with ``target``; the message bar."""
    from fiberq.core import export_manager

    monkeypatch.setattr(export_manager.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *args, **kwargs: (str(target), "")))
    iface = _Iface()
    export_manager.ExportManager(iface).save_all_layers_to_gpkg()
    return iface.bar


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


def _reference(layer, fid=None):
    """``(cable layer id, cable fid, Cable FiberQ UUID)`` of the row ``fid`` of ``layer`` (its one row by default),
    as plain values."""
    feature = layer.getFeature(fid) if fid is not None else next(layer.getFeatures())
    return (_value(feature, "cable_layer_id"), _value(feature, "cable_fid"), _value(feature, "cable_uuid"))


def _numbered(cables, naziv):
    (fid,) = [feature.id() for feature in cables.getFeatures() if feature["naziv"] == naziv]
    return fid


def _tables(path):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_save_all_keeps_a_loop_and_a_break_on_a_cable_the_save_numbers_again(hooked, tmp_path, monkeypatch):
    """Save all writes the memory cables into the GeoPackage, and QGIS's writer numbers them from 1: with C-2
    deleted, C-3 (feature 3) becomes feature 2 and C-4 takes number 3. A loop and a break on C-3 with no Cable
    FiberQ UUID name C-3 afterwards, by its new number and by its FiberQ ID, and Validate finds nothing (before,
    their pair named C-4)."""
    cables, slack, breaks = _renumbered(hooked)

    bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    assert cables.providerType() == "ogr" and _numbered(cables, "C-3") == 2, "premise: C-3 was numbered again"
    assert _reference(slack) == (cables.id(), 2, "u-c3")
    assert _reference(breaks) == (cables.id(), 2, "u-c3")
    assert _validate(hooked) == []


@pytest.mark.parametrize("path", ["save_all", "auto_save_on", "one_layer"])
def test_a_loop_and_a_break_with_their_cable_s_id_keep_naming_it_by_number_through_a_save(path, hooked, tmp_path,
                                                                                          monkeypatch):
    """The same with the loop and the break holding C-3's FiberQ ID, through Save all, through ticking Auto save
    to GeoPackage (its memory layers move into the file) and through auto-save taking one layer, the cables: the
    stored pair is rewritten to C-3's new number, so the two references agree and Validate finds nothing (before,
    the pair named C-4, which B3 reported as a conflict)."""
    from fiberq.core.export_manager import export_one_layer_to_gpkg

    cables, slack, breaks = _renumbered(hooked, loop_uuid="u-c3", break_uuid="u-c3")
    target = tmp_path / "saved.gpkg"

    if path == "save_all":
        bar = _save_all(monkeypatch, target)
        assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    elif path == "auto_save_on":
        bar = _auto_save_on(monkeypatch, target)
        assert bar.successes == ["Autosave on GeoPackage."], (bar.successes, bar.warnings)
    else:
        iface = _Iface()
        assert export_one_layer_to_gpkg(cables, str(target), iface) is True
        bar = iface.bar
        assert slack.providerType() == "memory", "premise: auto-save took the cables alone"
    assert bar.warnings == []
    assert cables.providerType() == "ogr" and _numbered(cables, "C-3") == 2, "premise: C-3 was numbered again"
    assert _reference(slack) == (cables.id(), 2, "u-c3")
    assert _reference(breaks) == (cables.id(), 2, "u-c3")
    assert _validate(hooked) == []


def test_a_break_whose_pair_named_no_cable_takes_the_one_its_fiberq_id_names_through_a_save(hooked, tmp_path,
                                                                                            monkeypatch):
    """A break whose pair names feature 2, deleted (C-2), and whose Cable FiberQ UUID is C-4's: the pair named
    nothing before the save, so the save sets it from the one cable holding that ID, C-4 under its new number 3
    (before, it was left naming feature 2, which the save gave C-3)."""
    cables, slack, breaks = _renumbered(hooked, break_uuid="u-c4", break_fid=2)

    bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    assert (_numbered(cables, "C-3"), _numbered(cables, "C-4")) == (2, 3), "premise: the cables were numbered again"
    assert _reference(breaks) == (cables.id(), 3, "u-c4")
    assert _reference(slack) == (cables.id(), 2, "u-c3")


def test_save_all_keeps_the_references_when_it_builds_the_cable_layer_again(hooked, tmp_path, monkeypatch):
    """Save all builds a layer again from the GeoPackage when pointing it there leaves it invalid: the layer
    object is deleted, and below QGIS 3.36 the new one has another layer id. The cable layer's setDataSource is
    made to name a table the file does not have, which takes that path. The loop (no Cable FiberQ UUID) and the
    break (with one) on C-3 name C-3 afterwards, under the cable layer's id now and its new number, and by its
    FiberQ ID; Save all goes on to mark the project changed, write its metadata table and say what it did (before,
    it stopped at a RuntimeError about the deleted layer, and the pair named C-4)."""
    cables, slack, breaks = _renumbered(hooked, break_uuid="u-c3")
    old_id = cables.id()
    real = cables.setDataSource

    def missing_table(uri, name, provider, *rest):
        return real(uri.split("|")[0] + "|layername=no_such_table", name, provider, *rest)
    cables.setDataSource = missing_table
    hooked.setDirty(False)
    target = tmp_path / "saved.gpkg"

    with _warnings("fiberq.core.export_manager", "fiberq.core.cable_links", "fiberq.utils.errors") as lines:
        bar = _save_all(monkeypatch, target)

    (cables,) = [layer for layer in hooked.mapLayers().values() if layer.name() == "Underground cables"]
    assert cables.providerType() == "ogr" and cables.isValid(), "premise: the cable layer was built again"
    keeps_id = hasattr(cables, "setId")
    assert (cables.id() == old_id) is keeps_id, (cables.id(), old_id)
    assert not [line for line in bar.warnings + lines if "deleted" in line], (bar.warnings, lines)
    if keeps_id:
        assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    else:
        assert bar.successes == [] and len(bar.warnings) == 1, (bar.successes, bar.warnings)
        assert "could not keep its id" in bar.warnings[0], bar.warnings
    assert hooked.isDirty() and "_fiberq_metadata" in _tables(str(target))
    assert _numbered(cables, "C-3") == 2, "premise: C-3 was numbered again"
    assert _reference(slack) == (cables.id(), 2, "u-c3")
    assert _reference(breaks) == (cables.id(), 2, "u-c3")
    assert _validate(hooked) == []


def test_save_all_of_a_geopackage_project_reads_nothing_to_keep_the_references(hooked, tmp_path, monkeypatch):
    """GeoPackage to GeoPackage, QGIS's writer keeps the feature numbers, so Save all of a project whose cable and
    point layers are GeoPackage tables reads nothing for the cable references: not the pairs of the slack and break
    layers before the loop, not a cable layer before its move, not the rows or the cables after it (a guard: before
    1.8.0 nothing was read; mutant: the check that a layer is no GeoPackage table yet left out)."""
    from fiberq.core import cable_links

    a = str(tmp_path / "a.gpkg")
    cables = _cables(hooked, a)
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0), _loop(cables.id(), 1, "u-c1"))])
    _table(a, "Fiber_break", "Point", BREAK_FIELDS,
           [(_point(50.0), {"naziv": "Fiber break", "cable_layer_id": cables.id(), "cable_fid": 2,
                            "cable_uuid": None, "distance_m": 50.0, "fiberq_uuid": "b-1"})])
    slack = _open(hooked, a, "Optical_slack", "Optical slack")
    breaks = _open(hooked, a, "Fiber_break", "Fiber break")
    read = []
    index = cable_links.CableIndex

    def counted(*args, **kwargs):
        read.append("CableIndex")
        return index(*args, **kwargs)
    monkeypatch.setattr(cable_links, "CableIndex", counted)
    monkeypatch.setattr(cable_links, "_NAMING_READERS", [lambda project: read.append("pairs") or set()],
                        raising=False)
    for name in ("_uuids_by_fid", "_all_rows"):
        monkeypatch.setattr(cable_links, name, lambda *args, _name=name: read.append(_name) or {}, raising=False)

    bar = _save_all(monkeypatch, tmp_path / "b.gpkg")

    assert bar.successes == ["All layers saved to b.gpkg."], (bar.successes, bar.warnings)
    assert cables.source().startswith(str(tmp_path / "b.gpkg")), "premise: the layers moved into b.gpkg"
    assert read == []
    assert _reference(slack) == (cables.id(), 1, "u-c1")
    assert _reference(breaks) == (cables.id(), 2, None)


def test_the_loops_of_a_cable_with_a_blank_or_shared_fiberq_id_keep_their_pair_and_are_counted(hooked, tmp_path,
                                                                                               monkeypatch):
    """A cable whose FiberQ ID is blank, or held by another cable of its layer, cannot be followed through the save
    by its ID: the loop on C-3 (no ID) and the break on C-4 (an ID C-5 holds too) keep their pair as it was, and
    the save counts them, one line per layer in the log and one warning beside Save all's own message (before, they
    kept it without a word)."""
    cables, slack, breaks = _renumbered(hooked, uuids=("u-c1", "u-c2", "", "u-twice", "u-twice"), break_fid=4)

    with _warnings("fiberq.utils.errors") as lines:
        bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    assert _numbered(cables, "C-3") == 2, "premise: the cables were numbered again"
    assert _reference(slack) == (cables.id(), 3, None)
    assert _reference(breaks) == (cables.id(), 4, None)
    counted = ("1 feature(s) name a cable whose FiberQ ID is empty or held by another cable of its layer, so their "
               "cable reference was left as it was and may now name another cable")
    assert sorted(lines) == ["GPKG export: Fiber break: " + counted, "GPKG export: Optical slack: " + counted], lines
    assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)
    assert len(bar.warnings) == 1 and bar.warnings[0].startswith("Fiber break: " + counted), bar.warnings


def test_a_link_layer_whose_save_all_commit_failed_is_left_and_named(hooked, tmp_path, monkeypatch):
    """A slack layer whose commit Save all could not make (a UNIQUE index refuses the user's add) stays in edit
    mode with the user's edits, and is not written: the loop saved in it keeps its pair, and the save says so
    under the layer's name, while the memory cables it names are numbered again (before, nothing was said of its
    references)."""
    a = str(tmp_path / "a.gpkg")
    cables, _slack, breaks = _renumbered(hooked, break_uuid="u-c3")
    hooked.removeMapLayer(_slack.id())
    _table(a, "Optical_slack", "Point", SLACK_FIELDS, [(_point(0.0, 30.0), _loop(cables.id(), 3, "u-c3"))])
    with contextlib.closing(sqlite3.connect(a)) as db:
        db.execute('CREATE UNIQUE INDEX one_place ON "Optical_slack" (lokacija)')
        db.commit()
    slack = _open(hooked, a, "Optical_slack", "Optical slack")
    assert slack.startEditing()
    _add(slack, _point(5.0, 30.0), **_loop(cables.id(), 3, "u-c3", own="s-2"))     # lokacija Objekat again

    with _warnings("fiberq.utils.errors") as lines:
        bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    try:
        assert slack.isEditable() and slack.editBuffer().addedFeatures(), "premise: the commit failed"
        assert _numbered(cables, "C-3") == 2, "premise: the cables were numbered again"
        (saved,) = [feature.id() for feature in slack.dataProvider().getFeatures()]
        assert _reference(slack, saved) == (cables.id(), 3, "u-c3")
        assert _reference(breaks) == (cables.id(), 2, "u-c3")
        left = [line for line in lines if line.startswith("GPKG export: Optical slack: it stayed in edit mode after "
                                                          "its save failed, so the cable references of 2 feature(s)")]
        assert len(left) == 1, (lines, bar.warnings)
    finally:
        slack.rollBack()


def test_a_link_layer_that_will_not_start_editing_keeps_its_pair_and_is_named(hooked, tmp_path, monkeypatch):
    """The break layer is read-only, so the save can open no session in it: the break keeps its pair, now naming
    C-4, and the save says so under the layer's name, while the loop on C-3 follows it (before, nothing was said
    and the loop's pair named C-4 too)."""
    cables, slack, breaks = _renumbered(hooked, break_uuid="u-c3")
    breaks.setReadOnly(True)

    with _warnings("fiberq.utils.errors") as lines:
        bar = _save_all(monkeypatch, tmp_path / "saved.gpkg")

    assert _numbered(cables, "C-3") == 2, "premise: the cables were numbered again"
    assert breaks.readOnly() and breaks.providerType() == "ogr", "premise: the break layer moved, read-only"
    assert _reference(slack) == (cables.id(), 2, "u-c3")
    assert _reference(breaks) == (cables.id(), 3, "u-c3")
    assert lines == ["GPKG export: Fiber break: it would not start editing, so the cable references of 1 "
                     "feature(s) still use the cables' feature numbers from before this save"], lines
    assert bar.successes == ["All layers saved to saved.gpkg."], (bar.successes, bar.warnings)


def test_auto_save_writes_the_references_into_a_slack_layer_the_user_is_editing_unsaved(hooked, tmp_path,
                                                                                        monkeypatch):
    """Auto-save takes the memory cables into its GeoPackage while the user edits the slack layer: the rewritten
    reference goes into the user's open session, as one edit QGIS's Undo takes back, and nothing is saved for
    them; the break layer, not being edited, is rewritten in a session of FiberQ's own and saved (before, the
    loop's pair named C-4)."""
    from fiberq.core.export_manager import export_one_layer_to_gpkg

    cables, slack, breaks = _renumbered(hooked, loop_uuid="u-c3")
    assert slack.startEditing()
    (loop,) = [feature.id() for feature in slack.getFeatures()]
    try:
        assert export_one_layer_to_gpkg(cables, str(tmp_path / "auto.gpkg"), _Iface()) is True
        assert _numbered(cables, "C-3") == 2, "premise: C-3 was numbered again"
        assert slack.isEditable() and slack.isModified()
        assert _reference(slack) == (cables.id(), 2, "u-c3")
        provider = next(slack.dataProvider().getFeatures())
        assert (provider["cable_fid"], provider["cable_uuid"]) == (3, "u-c3"), "the user's session was saved"
        stack = slack.undoStack()
        assert [stack.text(index) for index in range(stack.count())] == ["Cable references"]
        stack.undo()
        assert _reference(slack, loop) == (cables.id(), 3, "u-c3")
        assert _reference(breaks) == (cables.id(), 2, "u-c3"), "the break layer, not being edited, was not saved"
    finally:
        slack.rollBack()


# ---------------------------------------------------------------------------
# In a child process: the plugin as QGIS starts it, transaction groups and undo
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
                       QgsGeometry, QgsLineString, QgsPoint, QgsPointXY, QgsProject, QgsVectorFileWriter,
                       QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

# No window is expected; one would wait for a click until the time limit.
for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils.errors import OperationErrors

CASE = @@CASE@@
SCENARIO, MODE = CASE.rsplit("_", 1)
PATH = os.path.join(os.getcwd(), "network.gpkg")
COPY = os.path.join(os.getcwd(), "copy.gpkg")
X, Y = 2437000.0, 5365000.0
LINES = []
WARNINGS = []
RESULT = {}


def say(*a):
    LINES.append(" ".join(str(x) for x in a))
    print(*a, flush=True)


class Warnings(logging.Handler):
    def emit(self, record):
        WARNINGS.append(record.getMessage())


for _name in ("fiberq.core.cable_links", "fiberq.core.link_sync", "fiberq.utils.errors", "fiberq.main_plugin"):
    with contextlib.suppress(ImportError):
        __import__(_name)
    logging.getLogger(_name).addHandler(Warnings(logging.WARNING))


def blank(value):
    return value is None or (hasattr(value, "isNull") and value.isNull()) or not str(value).strip()


def plain(value):
    if blank(value):
        return None
    return value if isinstance(value, (int, float)) else str(value)


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
if MODE in ("auto", "mixed"):
    if hasattr(project, "setTransactionMode"):
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
elif MODE == "buffered":
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)


def line(y, x0=0.0, length=400.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(X + x0, Y + y), QgsPointXY(X + x0 + length / 2.0, Y + y),
                                       QgsPointXY(X + x0 + length, Y + y)])


def point(x, y):
    return QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + y))


def table(path, name, geometry, fields, rows):
    """One table of a GeoPackage, written as QGIS writes one."""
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
    if os.path.exists(path):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


CABLE_FIELDS = ("field=naziv:string&field=duzina_m:double&field=slack_m:double&field=total_len_m:double"
                "&field=fiberq_uuid:string")
# The comparator case stores the slack's cable feature number in a REAL column and the break's in a text one.
SLACK_FID, BREAK_FID = ("double", "string") if SCENARIO == "spy" else ("integer", "integer")
SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                "&field=cable_layer_id:string&field=cable_fid:%s&field=fiberq_uuid:string" % SLACK_FID)
BREAK_FIELDS = ("field=naziv:string&field=cable_layer_id:string&field=cable_fid:%s&field=distance_m:double"
                "&field=fiberq_uuid:string" % BREAK_FID)
if SCENARIO != "open":
    # The column a 1.8.0 project open adds; the open case starts without it.
    SLACK_FIELDS += "&field=cable_uuid:string"
    BREAK_FIELDS += "&field=cable_uuid:string"
CABLES = [(line(0.0), {"naziv": "C-1", "duzina_m": 400.0, "slack_m": 0.0, "total_len_m": 400.0, "fiberq_uuid": "u-c1"}),
          (line(100.0), {"naziv": "C-2", "duzina_m": 400.0, "slack_m": 0.0, "total_len_m": 400.0,
                         "fiberq_uuid": "u-c2"})]
table(PATH, "Underground_cables", "LineString", CABLE_FIELDS, CABLES)
table(PATH, "Fiber_break", "Point", BREAK_FIELDS, [])
if MODE != "mixed":
    table(PATH, "Optical_slack", "Point", SLACK_FIELDS, [])
if SCENARIO == "cutpaste-copy":
    # The Preview Map's copy of the cables: another data source, the same layer name, every ID.
    table(COPY, "Underground_cables", "LineString", CABLE_FIELDS, CABLES[:1])

# The plugin as QGIS starts it. Its schema migration runs from a timer a second or two later, which never fires
# here; the open case runs it by hand, where QGIS would.
OPEN_PROJECT = FiberQPlugin._run_schema_migrations
FiberQPlugin._run_schema_migrations = lambda self: None
plugin = None


def start_plugin():
    global plugin
    plugin = FiberQPlugin(FakeIface())
    plugin.initGui()


if SCENARIO != "open":
    start_plugin()


def load(path, table_name, name):
    layer = QgsVectorLayer("%s|layername=%s" % (path, table_name), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer)
    return layer


cables = load(PATH, "Underground_cables", "Underground cables")
breaks = load(PATH, "Fiber_break", "Fiber break")
if MODE == "mixed":
    slack = QgsVectorLayer("Point?crs=EPSG:3857&" + SLACK_FIELDS, "Optical slack", "memory")
    project.addMapLayer(slack)
else:
    slack = load(PATH, "Optical_slack", "Optical slack")
copy = load(COPY, "Underground_cables", "Underground cables") if SCENARIO == "cutpaste-copy" else None
RESULT["cable_layer_id"] = cables.id()


def fid_of(layer, name):
    return next(f.id() for f in layer.getFeatures() if f["naziv"] == name)


def add(layer, geom, **attrs):
    """QGIS's Add Feature: one edit command around addFeature. Returns the new feature's fid."""
    feat = QgsFeature(layer.fields())
    feat.setGeometry(geom)
    for key, value in attrs.items():
        feat.setAttribute(key, value)
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(feat)
    layer.endEditCommand()
    return feat.id()


def change(layer, fid, field, value):
    """The attribute table's edit of one cell: one edit command."""
    layer.beginEditCommand("Attribute changed")
    assert layer.changeAttributeValue(fid, layer.fields().indexOf(field), value)
    layer.endEditCommand()


def loop_attrs(cable_layer_id=None, cable_fid=None, **more):
    attrs = {"tip": "Terminal", "duzina_m": 20.0, "lokacija": "Objekat", "strana": "od",
             "cable_layer_id": cable_layer_id, "cable_fid": cable_fid}
    attrs.update(more)
    return attrs


def place_slack(cable_fid, side="od"):
    """FiberQ's Place slack on one end of a cable, as its map tool does on a click there."""
    from fiberq.tools.slack_tool import SlackPlaceTool
    tool = SlackPlaceTool.__new__(SlackPlaceTool)
    tool.iface = plugin.iface
    tool.plugin = plugin
    tool.canvas = None
    tool.params = {"tip": "Terminal", "duzina_m": 20, "lokacija": "Objekat"}
    cable = cables.getFeature(cable_fid)
    polyline = cable.geometry().asPolyline()
    at = QgsPointXY(polyline[0] if side == "od" else polyline[-1])
    tool._resolve = lambda p: (cables, cable, side, at)
    tool._nearest_node = lambda p: (None, None, None)
    with OperationErrors("Place slack", plugin.iface) as errors:
        tool._place_slack(at, errors)
    say("place slack on", cable_fid, side, "problems", errors.problems)


def save_all():
    for layer in (cables, slack, breaks):
        if layer.isEditable():
            say("save", layer.name(), layer.commitChanges(), layer.commitErrors())


def cable_rows():
    return [{"fid": f.id(), "naziv": plain(f["naziv"]), "fiberq_uuid": plain(f["fiberq_uuid"]),
             "slack_m": plain(f["slack_m"])} for f in cables.dataProvider().getFeatures()]


def link_rows(layer):
    names = [name for name in ("cable_layer_id", "cable_fid", "cable_uuid", "fiberq_uuid", "duzina_m")
             if name in layer.fields().names()]
    rows = []
    for f in layer.dataProvider().getFeatures():
        row = {name: plain(f[name]) for name in names}
        row["fid"] = f.id()
        rows.append(row)
    return rows


def disk_columns(table_name):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
        return [row[1] for row in db.execute('PRAGMA table_info("%s")' % table_name)]


if SCENARIO == "place":
    # QGIS's Add Feature of a cable, its FiberQ ID blank, then FiberQ's Place slack on it before the cable is saved.
    assert cables.startEditing()
    new = add(cables, line(200.0, length=250.0), naziv="C-new", slack_m=0.0)
    say("cable added", new, "waiting", cables.editBuffer().isFeatureAdded(new))
    place_slack(new)
    save_all()
    saved = fid_of(cables, "C-new")
    with OperationErrors("Recompute slack", plugin.iface) as errors:
        plugin._recompute_slack_for_cable(cables.id(), saved, errors)
    say("recompute after the save", errors.problems)
    save_all()

elif SCENARIO == "split":
    # QGIS's Split Features of C-1, then Place slack on the new part before the cable layer is saved.
    assert cables.startEditing()
    cables.beginEditCommand("Features split")
    result = cables.splitFeatures(QgsLineString([QgsPoint(X + 100.0, Y - 50.0), QgsPoint(X + 100.0, Y + 50.0)]),
                                  False, False)
    cables.endEditCommand()
    parts = sorted(cables.editBuffer().addedFeatures())
    say("split", result, "new parts", parts)
    place_slack(parts[0])
    save_all()

elif SCENARIO == "record":
    # One session of an automatic group: a QGIS add of a loop naming C-1 by its pair, saved; its pair then edited
    # to C-2, saved again.
    assert slack.startEditing()
    loop = add(slack, point(0.0, 10.0), **loop_attrs(cables.id(), fid_of(cables, "C-1")))
    say("save 1", slack.commitChanges(False), slack.commitErrors())
    RESULT["after save 1"] = link_rows(slack)
    change(slack, loop, "cable_fid", fid_of(cables, "C-2"))
    say("save 2", slack.commitChanges(False), slack.commitErrors())
    RESULT["after save 2"] = link_rows(slack)
    save_all()

elif SCENARIO == "spy":
    # One session of an automatic group: a loop with no pair whose ID no cable holds (left as it is, its pair
    # NULL), a loop naming C-1 by 1.0 in a REAL column and by its ID, a break naming it by '1' in a text column and
    # by its ID, and a loop with the pair only, which the first save gives C-1's ID. The second save, after an
    # edit that leaves every reference alone, must write no reference.
    assert slack.startEditing()
    loops = [add(slack, point(0.0, 10.0), **loop_attrs(fiberq_uuid="s-null", cable_uuid="u-gone")),
             add(slack, point(10.0, 10.0), **loop_attrs(cables.id(), 1.0, fiberq_uuid="s-real", cable_uuid="u-c1")),
             add(slack, point(20.0, 10.0), **loop_attrs(cables.id(), 1.0, fiberq_uuid="s-pair"))]
    add(breaks, point(30.0, 0.0), naziv="Fiber break", cable_layer_id=cables.id(), cable_fid="1", distance_m=30.0,
        fiberq_uuid="b-text", cable_uuid="u-c1")
    say("save 1", slack.commitChanges(False), slack.commitErrors())
    RESULT["after save 1"] = link_rows(slack) + link_rows(breaks)
    change(slack, loops[1], "duzina_m", 25.0)
    WRITES = []
    for layer in (slack, breaks):
        def spy(fid, index, value, *rest, _layer=layer, _real=layer.changeAttributeValue):
            name = _layer.fields().at(index).name()
            if name in ("cable_layer_id", "cable_fid", "cable_uuid"):
                WRITES.append([_layer.name(), fid, name, str(value)])
            return _real(fid, index, value, *rest)
        layer.changeAttributeValue = spy
    say("save 2", slack.commitChanges(False), slack.commitErrors())
    RESULT["writes at save 2"] = WRITES
    save_all()

elif SCENARIO.startswith("cutpaste"):
    # QGIS's Cut of C-1 and Paste of it into the same layer, then Place slack on both ends of the paste.
    assert cables.startEditing()
    clipboard = QgsFeature(cables.getFeature(fid_of(cables, "C-1")))
    cables.beginEditCommand("Features cut")
    assert cables.deleteFeature(clipboard.id())
    cables.endEditCommand()
    paste = QgsFeature(cables.fields())
    paste.setGeometry(QgsGeometry(clipboard.geometry()))
    for name in cables.fields().names():
        if name != "fid":
            paste.setAttribute(name, clipboard[name])
    cables.beginEditCommand("Features pasted")
    assert cables.addFeature(paste)
    cables.endEditCommand()
    place_slack(paste.id(), "od")
    place_slack(paste.id(), "do")
    save_all()
    with contextlib.suppress(ImportError):
        from fiberq.core.cable_links import CableIndex
        index = CableIndex(project)
        RESULT["resolved"] = [[resolution.status, resolution.holder.layer_id if resolution.holder else None]
                              for resolution in (index.resolve(row["cable_uuid"], row["cable_layer_id"],
                                                               row["cable_fid"], slack)
                                                 for row in link_rows(slack))]
    RESULT["copy_layer_id"] = copy.id() if copy is not None else None

elif SCENARIO == "undo":
    # QGIS's Add Feature of a cable, Place slack on it, then QGIS's Undo on the cable layer, step by step, until
    # the FiberQ ID Place slack gave the cable is taken back; then the save.
    assert cables.startEditing()
    new = add(cables, line(200.0, length=250.0), naziv="C-new", slack_m=0.0)
    place_slack(new)
    stack = cables.undoStack()
    RESULT["stack"] = [stack.text(i) for i in range(stack.count())]
    given = plain(cables.getFeature(new)["fiberq_uuid"])
    undone = 0
    while stack.canUndo() and not blank(cables.getFeature(new)["fiberq_uuid"]):
        stack.undo()
        undone += 1
    RESULT["undo"] = {"given": given, "steps": undone, "cable still there": cables.getFeature(new).isValid()}
    save_all()

elif SCENARIO == "open":
    # The slack layer has an edit session open, with a QGIS add in it, when the plugin starts and the project
    # open runs; the column is added at the next open, once the session is saved.
    assert slack.startEditing()
    add(slack, point(0.0, 10.0), **loop_attrs(cables.id(), fid_of(cables, "C-1"), fiberq_uuid="s-1"))
    start_plugin()
    OPEN_PROJECT(plugin)
    RESULT["while editing"] = {"column": slack.dataProvider().fields().indexOf("cable_uuid") >= 0,
                               "on disk": "cable_uuid" in disk_columns("Optical_slack"),
                               "added": len(slack.editBuffer().addedFeatures()), "modified": slack.isModified()}
    save_all()
    OPEN_PROJECT(plugin)
    RESULT["next open"] = {"column": slack.fields().indexOf("cable_uuid") >= 0,
                           "on disk": disk_columns("Optical_slack")}

elif SCENARIO == "matrix":
    # A loop beside C-2 saved naming C-1 by both keys; then a QGIS add of a loop beside C-1 naming it by its pair,
    # the saved loop's pair edited from C-1 to C-2, and a QGIS add of a cable, then a save started from the cable
    # layer.
    assert slack.startEditing()
    add(slack, point(0.0, 98.0), **loop_attrs(cables.id(), fid_of(cables, "C-1"), fiberq_uuid="s-saved",
                                              cable_uuid="u-c1"))
    say("loop saved", slack.commitChanges(), slack.commitErrors())
    saved = next(f.id() for f in slack.getFeatures() if f["fiberq_uuid"] == "s-saved")
    assert cables.startEditing()
    if not slack.isEditable():
        assert slack.startEditing()
    add(cables, line(200.0, length=250.0), naziv="C-new", slack_m=0.0)
    add(slack, point(0.0, 2.0), **loop_attrs(cables.id(), fid_of(cables, "C-1")))
    change(slack, saved, "cable_fid", fid_of(cables, "C-2"))
    say("save started from", cables.name(), cables.commitChanges(), cables.commitErrors())
    save_all()

elif SCENARIO == "saveall":
    # Memory cables C-0, C-1 and C-2 with C-0 deleted, so Save all numbers C-1 and C-2 again, and a loop naming C-1
    # by both keys whose cable_fid is then set to C-2's: with QGIS in a buffered transaction group, where nothing
    # keeps the references at the save, or straight through the provider outside groups. Then Save all.
    for layer in (cables, breaks, slack):
        project.removeMapLayer(layer.id())
    cables = QgsVectorLayer("LineString?crs=EPSG:3857&" + CABLE_FIELDS, "Underground cables", "memory")
    slack = QgsVectorLayer("Point?crs=EPSG:3857&" + SLACK_FIELDS, "Optical slack", "memory")
    breaks = QgsVectorLayer("Point?crs=EPSG:3857&" + BREAK_FIELDS, "Fiber break", "memory")
    gone = QgsFeature(cables.fields())
    gone.setGeometry(line(-100.0))
    gone.setAttribute("naziv", "C-0")
    gone.setAttribute("fiberq_uuid", "u-c0")
    rows = [gone]
    for geom, attrs in CABLES:
        feat = QgsFeature(cables.fields())
        feat.setGeometry(geom)
        for key, value in attrs.items():
            feat.setAttribute(key, value)
        rows.append(feat)
    ok, rows = cables.dataProvider().addFeatures(rows)
    assert ok and cables.dataProvider().deleteFeatures([rows[0].id()])
    for layer in (cables, slack, breaks):
        project.addMapLayer(layer)
    loop = QgsFeature(slack.fields())
    loop.setGeometry(point(0.0, 10.0))
    for key, value in loop_attrs(cables.id(), fid_of(cables, "C-1"), fiberq_uuid="s-1", cable_uuid="u-c1").items():
        loop.setAttribute(key, value)
    ok, (loop,) = slack.dataProvider().addFeatures([loop])
    assert ok
    if MODE == "buffered":
        assert slack.startEditing()
        change(slack, loop.id(), "cable_fid", fid_of(cables, "C-2"))
        say("save", slack.commitChanges(), slack.commitErrors())
    else:
        assert slack.dataProvider().changeAttributeValues(
            {loop.id(): {slack.fields().indexOf("cable_fid"): fid_of(cables, "C-2")}})
    RESULT["before"] = link_rows(slack)
    from fiberq.core import export_manager
    export_manager.QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (os.path.join(os.getcwd(), "saved.gpkg"), ""))
    export_manager.ExportManager(plugin.iface, plugin).save_all_layers_to_gpkg()
    bar = plugin.iface.messageBar()
    RESULT["bar"] = {kind: [[str(part) for part in call.args] for call in getattr(bar, kind).call_args_list]
                     for kind in ("pushWarning", "pushSuccess")}
    RESULT["cable_layer_id"] = cables.id()

RESULT["cables"] = cable_rows()
RESULT["slacks"] = link_rows(slack)
RESULT["breaks"] = link_rows(breaks)
from fiberq.core import validation_manager as vm
from fiberq.core import validation_rules as vr
checked = vm.run_validation(project, rules=[rule for rule in vr.RULES if rule.id in ("B1", "B2", "B3")])
RESULT["issues"] = [[issue.rule_id, issue.layer_name, issue.feature_id, issue.message] for issue in checked.issues]
RESULT["rule_errors"] = [str(error) for error in checked.rule_errors]
RESULT["warnings"] = WARNINGS
RESULT["lines"] = LINES
print("RESULT " + json.dumps(RESULT), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _run(tmp_path, case):
    """Run one case in a child: its result, once it exited 0 and printed DONE after unload()."""
    script = tmp_path / ("links_%s.py" % case)
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CASE@@", repr(case)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "%s exited %s (-11 is SIGSEGV):\n%s" % (case, code, output)
    assert "DONE" in output, output
    assert result["rule_errors"] == [], output
    return result, output


def _cable(result, naziv):
    (row,) = [row for row in result["cables"] if row["naziv"] == naziv]
    return row


def _named(result, layer="Optical slack"):
    """``[(rule, fid)]`` of the B1-B3 issues on ``layer``."""
    return [(rule, fid) for rule, name, fid, _message in result["issues"] if name == layer]


def _grouped(mode):
    if mode == "buffered" and not hasattr(QgsProject, "setTransactionMode"):
        pytest.skip("transaction modes arrived in QGIS 3.26")


@pytest.mark.parametrize("mode", ["plain", "auto", "mixed"])
def test_a_loop_placed_on_a_cable_added_with_qgis_names_it_by_its_fiberq_id(mode, tmp_path):
    """QGIS's Add Feature leaves a new cable's FiberQ ID blank, and outside a transaction group its feature number
    is a temporary one until the cable layer is saved, after the loop. Place slack gives the waiting cable an ID of
    its own and stores it with the loop, which then names the cable once it is saved and counts in its total: in
    plain mode, in an automatic transaction group with the loops in the cables' GeoPackage, and with the loops in a
    memory layer beside the GeoPackage cables, which Place slack saves on its own (before 1.8.0 the loop held the
    pair only, in plain mode the temporary number)."""
    result, output = _run(tmp_path, "place_" + mode)
    new = _cable(result, "C-new")
    (loop,) = result["slacks"]
    assert new["fiberq_uuid"] is not None, output
    assert loop["cable_uuid"] == new["fiberq_uuid"], "the loop does not name its cable by its FiberQ ID\n" + output
    if mode != "plain":
        assert (loop["cable_layer_id"], loop["cable_fid"]) == (result["cable_layer_id"], new["fid"]), output
    assert _named(result) == [], output
    assert new["slack_m"] == 20.0, output


def test_a_loop_placed_on_the_new_part_of_a_split_names_that_part(tmp_path):
    """QGIS's Split Features gives the new part a copy of the original's FiberQ ID and a temporary feature number.
    Place slack on the part gives it an ID of its own, as the save would, and the loop names it; the original
    keeps its ID (before 1.8.0 the loop held the temporary number only, which B1 reports)."""
    result, output = _run(tmp_path, "split_plain")
    parts = [row for row in result["cables"] if row["naziv"] == "C-1"]
    (original,) = [row for row in parts if row["fid"] == 1]
    (part,) = [row for row in parts if row["fid"] != 1]
    (loop,) = result["slacks"]
    assert original["fiberq_uuid"] == "u-c1", output
    assert part["fiberq_uuid"] not in (None, "u-c1"), output
    assert loop["cable_uuid"] == part["fiberq_uuid"], "the loop does not name the part it was placed on\n" + output
    assert _named(result) == [], output


def test_in_an_automatic_group_a_loop_s_pair_edited_after_a_save_wins_at_the_next(tmp_path):
    """In an automatic transaction group every save of a session lists every add of the session again. A loop
    added with C-1's pair is saved, which gives it C-1's ID; its pair is then edited to C-2 and saved again: the
    edited pair wins and the loop gets C-2's ID, instead of C-1's ID taking the pair back (new API; mutant: no
    record of the rows the first save left)."""
    result, output = _run(tmp_path, "record_auto")
    (first,) = result["after save 1"]
    assert (first["cable_fid"], first["cable_uuid"]) == (_cable(result, "C-1")["fid"], "u-c1"), output
    (loop,) = result["after save 2"]
    expected = (result["cable_layer_id"], _cable(result, "C-2")["fid"], "u-c2")
    assert (loop["cable_layer_id"], loop["cable_fid"], loop["cable_uuid"]) == expected, output


def test_in_an_automatic_group_a_second_save_writes_no_reference_that_only_reads_differently(tmp_path):
    """The second save of an automatic group's session looks at the session's rows again, read as QGIS reads them:
    NULL for an empty pair (a NULL QVariant on QGIS 3), 1.0 from a REAL column, '1' from a text one. None of that
    is a change, so nothing is written; the first save gave the loop with the pair only its cable's ID (new API
    for the second save; mutant: the references compared as they are read, which blanks the ID of the loop with
    no pair)."""
    result, output = _run(tmp_path, "spy_auto")
    after = {row["fiberq_uuid"]: row for row in result["after save 1"]}
    assert after["s-pair"]["cable_uuid"] == "u-c1", "the loop with the pair only did not get its cable's ID\n" + output
    assert after["s-null"]["cable_uuid"] == "u-gone" and after["s-null"]["cable_fid"] is None, output
    assert result["writes at save 2"] == [], output


@pytest.mark.parametrize("copy", ["with_copy", "alone"])
def test_a_cable_moved_with_cut_and_paste_keeps_its_id_and_its_loops_name_it(copy, tmp_path):
    """QGIS's Cut and Paste of a saved cable into its own layer, then Place slack on both ends of the paste: the
    paste is the cable, so it keeps its FiberQ ID, and both loops name it, with the Preview Map's copy of the
    cables in the project or without it; neither loop names the copy (mutant: a holder in a namesake copy counted
    like a near one, which gives the paste another ID)."""
    result, output = _run(tmp_path, ("cutpaste-copy_plain" if copy == "with_copy" else "cutpaste-alone_plain"))
    assert _cable(result, "C-1")["fiberq_uuid"] == "u-c1", output
    assert [loop["cable_uuid"] for loop in result["slacks"]] == ["u-c1", "u-c1"], output
    assert result["resolved"] == [["ok", result["cable_layer_id"]]] * 2, output
    assert _named(result) == [], output


def test_qgis_undo_on_the_cable_layer_back_past_place_slack_s_id_leaves_the_loop_for_b1(tmp_path):
    """The stated limit of the ID Place slack gives a cable waiting in an edit session: it is an edit of that
    session, on the cable layer's undo stack, while the loop is already saved. QGIS's Undo on the cable layer back
    past it (Place slack's writes of the cable's slack total come after it, so the Undo that takes the ID back is
    not the first) takes the ID back, the save gives the cable another one, and the loop names a cable that is gone,
    which B1 reports, as before 1.8.0 (a pin of the limit; on the tree before 1.8.0 no ID is given, and the undo
    takes the cable itself away)."""
    result, output = _run(tmp_path, "undo_plain")
    undo = result["undo"]
    assert undo["given"] is not None and undo["cable still there"], output
    # The ID is the edit after the add; Place slack's writes of the cable's slack total come after it.
    assert result["stack"][:2] == ["Feature added", "FiberQ ID"], output
    assert undo["steps"] == len(result["stack"]) - 1, output
    new = _cable(result, "C-new")
    (loop,) = result["slacks"]
    assert loop["cable_uuid"] == undo["given"] and new["fiberq_uuid"] not in (None, undo["given"]), output
    assert [(rule, message) for rule, layer, _fid, message in result["issues"] if layer == "Optical slack"] == [
        ("B1", GONE.format(uuid=undo["given"]))], output


@pytest.mark.parametrize("mode", ["plain", "auto"])
def test_a_link_layer_being_edited_at_the_open_gets_the_column_at_the_next_open(mode, tmp_path):
    """The plugin starts, and the project open runs, while the slack layer has an edit session open with an add in
    it: the column is not added there, where it would join the user's session (in an automatic group, its open
    transaction), and the add stays in the session. After the save, the next open adds it (before 1.8.0 no open
    added it)."""
    result, output = _run(tmp_path, "open_" + mode)
    assert result["while editing"] == {"column": False, "on disk": False, "added": 1, "modified": True}, output
    assert [line for line in result["warnings"] if "is being edited" in line], output
    assert result["next open"]["column"] and "cable_uuid" in result["next open"]["on disk"], output
    (loop,) = result["slacks"]
    assert (loop["cable_layer_id"], loop["cable_fid"]) == (result["cable_layer_id"], _cable(result, "C-1")["fid"])


@pytest.mark.parametrize("mode", ["plain", "auto", "buffered"])
def test_saving_with_link_keeping_attached_does_not_crash_and_keeps_both_references(mode, tmp_path):
    """The commit dispatcher's three save modes with the cable reference keeping attached: a save started from the
    cable layer while the slack layer holds a QGIS add of a loop with C-1's pair and a saved loop whose pair was
    edited to C-2. Outside transaction groups and in an automatic one the added loop gets C-1's ID and the edited
    one C-2's. A buffered transaction group emits no pre-commit signal, so nothing is kept there, which the log
    says once for the slack layer, and the edited loop is the conflict B3 reports (before 1.8.0 no ID was kept, and
    nothing was said)."""
    _grouped(mode)
    result, output = _run(tmp_path, "matrix_" + mode)
    rows = {row["fiberq_uuid"]: row for row in result["slacks"]}
    edited = rows.pop("s-saved")
    (added,) = rows.values()
    c1, c2 = _cable(result, "C-1")["fid"], _cable(result, "C-2")["fid"]
    assert (added["cable_fid"], edited["cable_fid"]) == (c1, c2), output
    told = [line for line in result["warnings"] if "buffered transaction groups" in line]
    if mode == "buffered":
        assert (added["cable_uuid"], edited["cable_uuid"]) == (None, "u-c1"), output
        assert len([line for line in told if line.startswith("Optical slack:")]) == 1, output
        assert _named(result) == [("B3", edited["fid"])], output
    else:
        assert (added["cable_uuid"], edited["cable_uuid"]) == ("u-c1", "u-c2"), output
        assert told == [] and _named(result) == [], output


@pytest.mark.parametrize("mode", ["buffered", "plain", "auto"])
def test_save_all_keeps_a_conflict_row_on_the_cable_its_pair_names_and_counts_it(mode, tmp_path):
    """A loop whose cable_fid was set to C-2 while its Cable FiberQ UUID names C-1: edited with QGIS in a buffered
    transaction group, where nothing keeps the references at the save, or written outside FiberQ. Save all then
    numbers the memory cables again. The loop's pair still names C-2, under its new number, and its Cable FiberQ
    UUID still C-1: B3 names the conflict, and the save counts the row in its report (new API: before 1.8.0
    nothing kept the references through Save all; mutants: the stored ID taken first, which points the pair at
    C-1, and, outside groups, link keeping run on the keeper's own save, which gives the loop C-2's ID). In the
    project mode of automatic transaction groups the layers are still memory layers, which join no group: that
    case checks the branches that ask the project's mode only, not the keeping in a group's save (mutant: the
    keeper's own save left alone in plain edit mode only, which gives the loop C-2's ID there)."""
    _grouped(mode)
    result, output = _run(tmp_path, "saveall_" + mode)
    (before,) = result["before"]
    assert (before["cable_fid"], before["cable_uuid"]) == (3, "u-c1"), "premise: the conflict row\n" + output
    c1, c2 = _cable(result, "C-1")["fid"], _cable(result, "C-2")["fid"]
    assert (c1, c2) == (1, 2), "premise: Save all numbered the cables again\n" + output
    (loop,) = result["slacks"]
    assert (loop["cable_layer_id"], loop["cable_fid"], loop["cable_uuid"]) == (result["cable_layer_id"], c2, "u-c1"), \
        output
    assert _named(result) == [("B3", loop["fid"])], output
    counted = ("Optical slack: 1 feature(s) name one cable by their cable reference and another by their Cable "
               "FiberQ UUID; each reference still names its own cable, and Validate's rule B3 lists them")
    assert [line for line in result["warnings"] if counted in line] == ["GPKG export: " + counted], output
    assert [text for _title, text in result["bar"]["pushSuccess"]] == ["All layers saved to saved.gpkg."], output
