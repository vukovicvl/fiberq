# SPDX-License-Identifier: GPL-3.0-or-later
"""The Cable FiberQ UUID column a project open adds leaves the rest of the session as it was.

A project open gives the slack and fibre break layers of a GeoPackage FiberQ's ``cable_uuid`` column
(``core/cable_links.py``). QGIS 3.24 and later, with GDAL 3.4.2 and later, read every layer of a GeoPackage
nobody edits through one connection, opened read-only and without locks, in the file's rollback journal mode
(measured on QGIS 3.40, 4.2 and 4.4). A column added through the layer's provider opened a second connection, for
writing, which switched the file to WAL mode and stayed open for the rest of the session. The first connection
cannot read a file in WAL mode: the other layers of the GeoPackage failed their next count ("unable to open database
file" in the log, and -1 for a table whose count the file does not keep, which Validate added to its total). And in
a transaction group the slack layer wrote its next feature through the connection kept open, beside the group's,
which held the file's lock: "database is locked", and the loop was not saved. QGIS 3.22 opens a GeoPackage for
writing from the start, in WAL mode: none of this happened there, and the tests of it pass there before and after.

The transaction groups run in a child process each, as in tests/test_cable_links.py: QGIS's transaction groups
and the plugin started as QGIS starts it are kept out of the test process, and a crash takes the child alone.
"""
import contextlib
import os
import sqlite3

import pytest
from qgis.core import (QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY, QgsProject,
                       QgsVectorFileWriter, QgsVectorLayer)

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CABLE_FIELDS = ("field=naziv:string&field=duzina_m:double&field=slack_m:double&field=total_len_m:double"
                "&field=fiberq_uuid:string")
#: A slack layer as 1.7.0 made it: no cable_uuid column.
OLD_SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                    "&field=cable_layer_id:string&field=cable_fid:integer&field=fiberq_uuid:string")
PIPE_FIELDS = "field=materijal:string&field=fiberq_uuid:string"


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch):
    """Every test starts with an empty FiberQ ID trust registry, as in tests/test_cable_links.py."""
    from collections import OrderedDict

    from fiberq.utils import uuid_utils
    monkeypatch.setattr(uuid_utils, "_trusted", OrderedDict(), raising=False)
    monkeypatch.setattr(uuid_utils, "_sourced", set(), raising=False)
    monkeypatch.setattr(uuid_utils, "_bound", {}, raising=False)


@pytest.fixture(autouse=True)
def canvas_not_rendering(qgis_canvas):
    """pytest-qgis's canvas draws the layers of QgsProject.instance() in a worker thread, which reads the
    GeoPackage beside the test (tests/test_cable_links.py says what that did); no test here needs it."""
    qgis_canvas.setRenderFlag(False)
    yield
    qgis_canvas.setRenderFlag(True)


@pytest.fixture
def instance(qgis_app):
    """QgsProject.instance(), which a project open reads, emptied around the test."""
    prj = QgsProject.instance()
    prj.clear()
    yield prj
    prj.clear()


def _feature(layer, geometry, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    return feature


def _line(y=0.0, x0=0.0, x1=100.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(x0, y), QgsPointXY(x1, y)])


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


def _network(path):
    """Cables C-1 and C-2, a 1.7.0 slack layer with one loop and four transition pipes, in one GeoPackage written
    as QGIS writes one. The file keeps no count for the pipes (``gpkg_ogr_contents``), as a GeoPackage another
    program wrote can have: QGIS then counts them in the file each time it is asked."""
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_line(y), {"naziv": naziv, "duzina_m": 100.0, "slack_m": 0.0, "total_len_m": 100.0,
                        "fiberq_uuid": uuid}) for naziv, uuid, y in (("C-1", "u-c1", 0.0), ("C-2", "u-c2", 100.0))])
    _table(path, "Optical_slack", "Point", OLD_SLACK_FIELDS,
           [(QgsGeometry.fromPointXY(QgsPointXY(0.0, 0.0)), {"tip": "Terminal", "duzina_m": 20.0, "cable_fid": 1,
                                                             "fiberq_uuid": "s-1"})])
    _table(path, "Transition_pipes", "LineString", PIPE_FIELDS,
           [(_line(y, 0.0, 10.0), {"materijal": "PE", "fiberq_uuid": "p-%d" % y}) for y in range(4)])
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("UPDATE gpkg_ogr_contents SET feature_count = NULL WHERE table_name = 'Transition_pipes'")


def _columns(path, table):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return [row[1] for row in db.execute('PRAGMA table_info("%s")' % table)]


def _open_project(monkeypatch):
    """What QGIS runs a second after it reads a project (main_plugin.py, ``_run_schema_migrations``)."""
    from support.core_env import CoreIface, wired_plugin

    iface = CoreIface(units_per_pixel=1.0)
    # FiberQ reports to QGIS's global iface when it is given none (utils/errors.py), so this one stands in for it.
    monkeypatch.setattr("qgis.utils.iface", iface)
    wired_plugin(iface)._run_schema_migrations()


# ---------------------------------------------------------------------------
# Counting, in this process
# ---------------------------------------------------------------------------

def test_after_the_open_every_layer_of_the_geopackage_still_counts_its_features(
        instance, tmp_path, monkeypatch, capfd):
    """The open adds the column to the slack layer, and every layer of its GeoPackage still counts its features as
    it did: the pipes, whose count the file does not keep, among them, and Validate's total is the features' (7).
    GDAL writes no "unable to open database file". Before, on QGIS 3.40, 4.2 and 4.4, the pipes counted -1 and
    Validate's total was 2 (mutant: the column added through the provider, as before)."""
    from fiberq.core import validation_manager as vm

    path = str(tmp_path / "network.gpkg")
    _network(path)
    layers = [_open(instance, path, "Underground_cables", "Underground cables"),
              _open(instance, path, "Optical_slack", "Optical slack"),
              _open(instance, path, "Transition_pipes", "Transition pipes")]
    capfd.readouterr()

    _open_project(monkeypatch)
    assert "cable_uuid" in _columns(path, "Optical_slack"), "the open added no column"
    assert layers[1].fields().indexOf("cable_uuid") >= 0
    counted = {layer.name(): (layer.featureCount(), sum(1 for _ in layer.getFeatures())) for layer in layers}
    assert counted == {"Underground cables": (2, 2), "Optical slack": (1, 1), "Transition pipes": (4, 4)}, counted
    assert sum(vm.run_validation(instance).feature_counts.values()) == 7
    assert "unable to open database file" not in capfd.readouterr().err


def test_a_qgis_that_reads_with_locks_gets_the_column_through_the_provider(instance, tmp_path, monkeypatch):
    """Where QGIS does not read a GeoPackage without locks (before QGIS 3.24, or with GDAL before 3.4.2), a file in
    a rollback journal mode gets the column through the provider, in an update mode of its own, and never through
    an SQLite connection of FiberQ's own: QGIS 3.22 opens the file for writing as it reads it, and the layer read
    again after such a connection's add left its transaction group (measured on 3.22.16, the file in a rollback
    journal mode). Mutant: the QGIS and GDAL version check left out."""
    from fiberq.core import cable_links

    path = str(tmp_path / "network.gpkg")
    _network(path)
    slack = _open(instance, path, "Optical_slack", "Optical slack")
    apart = []
    monkeypatch.setattr(cable_links, "_rollback_journal", lambda _path: True)
    monkeypatch.setattr(cable_links, "_read_without_locks", lambda: False)
    monkeypatch.setattr(cable_links, "_add_column_apart", lambda layer, _path: apart.append(layer.name()) or False)

    _open_project(monkeypatch)
    assert apart == [], "the column went through an SQLite connection of FiberQ's own"
    assert "cable_uuid" in _columns(path, "Optical_slack"), "the open added no column"
    assert slack.fields().indexOf("cable_uuid") >= 0


def test_validate_counts_the_features_of_a_table_qgis_no_longer_counts_while_a_layer_is_edited(instance, tmp_path):
    """QGIS's own edit session on one layer of a GeoPackage leaves QGIS 3.40, 4.2 and 4.4 unable to count a table
    of the file whose count the file does not keep (-1), as the column did: Validate's total counts that table's
    features one by one, and every other count is taken as QGIS gives it (7 in all). Before, and in 1.7.0, the total
    was 2 there (mutant: the count QGIS gives added as it is)."""
    from fiberq.core import validation_manager as vm

    path = str(tmp_path / "network.gpkg")
    _network(path)
    layers = [_open(instance, path, "Underground_cables", "Underground cables"),
              _open(instance, path, "Optical_slack", "Optical slack"),
              _open(instance, path, "Transition_pipes", "Transition pipes")]
    assert layers[0].startEditing()
    try:
        counts = vm.run_validation(instance).feature_counts
    finally:
        layers[0].rollBack()
    assert {name: counts.get(name) for name in ("Underground cables", "Optical slack", "Transition pipes")} == {
        "Underground cables": 2, "Optical slack": 1, "Transition pipes": 4}, counts


# ---------------------------------------------------------------------------
# Transaction groups, in a child process
# ---------------------------------------------------------------------------

DRIVER = r'''
import contextlib
import json
import os
import sqlite3
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsPointXY, QgsProject, QgsRelation, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

# No window is expected; one would wait for a click until the time limit.
for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.main_plugin import FiberQPlugin

MODE, ENDING, WAL = @@CASE@@
PATH = os.path.join(os.getcwd(), "network.gpkg")
RESULT = {}

project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
if MODE == "buffered":
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
elif hasattr(project, "setTransactionMode"):
    project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
else:
    project.setAutoTransaction(True)


def feature(layer, geometry, **attrs):
    feat = QgsFeature(layer.fields())
    feat.setGeometry(geometry)
    for key, value in attrs.items():
        feat.setAttribute(key, value)
    return feat


def table(name, geometry, fields, rows):
    """One table of the GeoPackage, written as QGIS writes one."""
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    if rows:
        assert mem.dataProvider().addFeatures([feature(mem, geom, **attrs) for geom, attrs in rows])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


def line(y):
    return QgsGeometry.fromPolylineXY([QgsPointXY(0.0, y), QgsPointXY(400.0, y)])


def rows(name):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
        return db.execute('SELECT count(*) FROM "%s"' % name).fetchone()[0]


table("Underground_cables", "LineString", @@CABLE_FIELDS@@,
      [(line(0.0), {"naziv": "C-1", "duzina_m": 400.0, "slack_m": 0.0, "total_len_m": 400.0, "fiberq_uuid": "u-c1"})])
table("Optical_slack", "Point", @@OLD_SLACK_FIELDS@@, [])
if WAL:
    # Another program's connection, open to the end: it set the file to WAL mode and read it, so the file stays in
    # that mode, which QGIS reads with locks.
    OTHER = sqlite3.connect(PATH, isolation_level=None)
    assert OTHER.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    OTHER.execute("SELECT count(*) FROM gpkg_contents").fetchone()
layers = []
for name, title in (("Underground_cables", "Underground cables"), ("Optical_slack", "Optical slack")):
    layer = QgsVectorLayer("%s|layername=%s" % (PATH, name), title, "ogr")
    assert layer.isValid(), title
    project.addMapLayer(layer)
    layers.append(layer)
cables, slack = layers

# The plugin as QGIS starts it, then what QGIS runs from a timer a second after it reads a project.
OPEN_PROJECT = FiberQPlugin._run_schema_migrations
FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
OPEN_PROJECT(plugin)
RESULT["column"] = slack.fields().indexOf("cable_uuid") >= 0
if MODE == "buffered":
    # QGIS saves a buffered group's layers parents first, by the project's relations, and otherwise in an order
    # of its own: this one has it save the cables first, then the loop.
    relation = QgsRelation()
    relation.setId("loop_cable")
    relation.setName("loop_cable")
    relation.setReferencingLayer(slack.id())
    relation.setReferencedLayer(cables.id())
    relation.addFieldPair("cable_fid", "fid")
    assert relation.isValid(), relation.validationError()
    project.relationManager().addRelation(relation)

# QGIS's Add Feature of a cable, unsaved, then of a loop on the slack layer, the group editing both; then the save
# or the group's rollback, started from the cable layer.
assert cables.startEditing()
if not slack.isEditable():
    assert slack.startEditing()
cables.beginEditCommand("Feature added")
RESULT["cable added"] = cables.addFeature(feature(cables, line(100.0), naziv="C-2", fiberq_uuid="u-c2"))
cables.endEditCommand()
slack.beginEditCommand("Feature added")
RESULT["loop added"] = slack.addFeature(feature(slack, QgsGeometry.fromPointXY(QgsPointXY(0.0, 100.0)),
                                                tip="Terminal", duzina_m=20.0, fiberq_uuid="s-1"))
slack.endEditCommand()
if ENDING == "save":
    RESULT["ended"] = cables.commitChanges()
    RESULT["errors"] = [str(error) for error in cables.commitErrors()]
else:
    RESULT["ended"] = cables.rollBack()
RESULT["still editing"] = [cables.isEditable(), slack.isEditable()]
RESULT["rows"] = {"cables": rows("Underground_cables"), "slack": rows("Optical_slack")}
print("RESULT " + json.dumps(RESULT), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _run(tmp_path, mode, ending, wal):
    """Run one case in a child: its result and output, once it exited 0 and printed DONE after unload()."""
    script = tmp_path / ("column_%s_%s%s.py" % (mode, ending, "_wal" if wal else ""))
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CASE@@", repr((mode, ending, wal)))
                      .replace("@@CABLE_FIELDS@@", repr(CABLE_FIELDS))
                      .replace("@@OLD_SLACK_FIELDS@@", repr(OLD_SLACK_FIELDS)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "%s %s exited %s (-11 is SIGSEGV):\n%s" % (mode, ending, code, output)
    assert "DONE" in output, output
    return result, output


#: The transaction groups, how their edit session ends, and whether the file is in WAL mode, another program's
#: connection open on it. A buffered group's rollback writes nothing, before or now.
GROUPS = [("auto", "save", False), ("auto", "rollback", False), ("buffered", "save", False), ("auto", "save", True)]


@pytest.mark.parametrize("mode, ending, wal", GROUPS,
                         ids=["-".join(case[:2]) + ("-wal" if case[2] else "") for case in GROUPS])
def test_a_transaction_group_saves_or_takes_back_a_loop_added_after_the_open(mode, ending, wal, tmp_path):
    """With the project in automatic or buffered transaction groups, the open adds the column, then QGIS adds an
    unsaved cable and a loop on the slack layer: the save keeps both, and the rollback of an automatic group takes
    back both, with no "database is locked"; so does an automatic group's save on a file in WAL mode that another
    program keeps open. Before, on QGIS 3.40, 4.2 and 4.4, the loop was refused in an automatic group, on either
    file ("database is locked"; the save kept the cable alone), and the save of a buffered group failed on the loop
    ("database is locked") whenever QGIS saved the cables before the loop, which a relation from the loops to the
    cables makes it do (without one, in about half the runs on 4.4): 3.40 and 4.2 said the save was done and the
    file kept the cable alone, 4.4 said it failed and kept both in the edit session. Mutants: the column added
    through the provider, as before; added through the provider outside an update mode of its own, which failed
    the file in WAL mode alone, the loop refused; and added beside the provider on every QGIS and in every journal
    mode, which on 3.22 logged "database is locked" at the save and left the cable in the file after the
    rollback."""
    if mode == "buffered" and not hasattr(QgsProject, "setTransactionMode"):
        pytest.skip("transaction modes arrived in QGIS 3.26")
    result, output = _run(tmp_path, mode, ending, wal)
    assert result["column"], output
    assert result["cable added"] and result["loop added"], output
    assert result["ended"], output
    assert "database is locked" not in output, output
    assert result["still editing"] == [False, False], output
    expected = {"cables": 2, "slack": 1} if ending == "save" else {"cables": 1, "slack": 0}
    assert result["rows"] == expected, output
