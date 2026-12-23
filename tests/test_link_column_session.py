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
writing from the start, in WAL mode: none of this happened there, and the tests of it pass there before and after,
but for those of the counts the open keeps, which are skipped there: the open reads no layer again on that QGIS.

The transaction groups run in a child process each, as in tests/test_cable_links.py: QGIS's transaction groups
and the plugin started as QGIS starts it are kept out of the test process, and a crash takes the child alone.
"""
import contextlib
import logging
import os
import sqlite3

import pytest
from qgis.core import (QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY, QgsProject,
                       QgsProviderRegistry, QgsVectorFileWriter, QgsVectorLayer)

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


def _network(path, ids=("u-c1", "u-c2")):
    """Cables C-1 and C-2, a 1.7.0 slack layer with one loop and four transition pipes, in one GeoPackage written
    as QGIS writes one. The file keeps no count for the pipes (``gpkg_ogr_contents``), as a GeoPackage another
    program wrote can have: QGIS then counts them in the file each time it is asked. ``ids``: the cables' FiberQ
    IDs."""
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_line(y), {"naziv": naziv, "duzina_m": 100.0, "slack_m": 0.0, "total_len_m": 100.0,
                        "fiberq_uuid": uuid}) for naziv, uuid, y in (("C-1", ids[0], 0.0), ("C-2", ids[1], 100.0))])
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
    """What QGIS runs a second after it reads a project (main_plugin.py, ``_run_schema_migrations``); the plugin it
    ran on."""
    from support.core_env import CoreIface, wired_plugin

    iface = CoreIface(units_per_pixel=1.0)
    # FiberQ reports to QGIS's global iface when it is given none (utils/errors.py), so this one stands in for it.
    monkeypatch.setattr("qgis.utils.iface", iface)
    plugin = wired_plugin(iface)
    plugin._run_schema_migrations()
    return plugin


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
    monkeypatch.setattr(cable_links, "_add_column_apart", lambda layer, *_args: apart.append(layer.name()) or False)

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
# Counts QGIS read before the open, in this process
# ---------------------------------------------------------------------------

def _reads_again():
    from fiberq.core import cable_links

    return cable_links._read_without_locks()


#: The open reads the layers of a GeoPackage again only where QGIS reads it without locks; QGIS 3.22 opens it for
#: writing from the start (the module's docstring), and none of this runs there.
READS_AGAIN = pytest.mark.skipif(not _reads_again(), reason="QGIS opens a GeoPackage for writing from the start, "
                                                            "and the open reads no layer again")
LAYERS = (("Underground_cables", "Underground cables"), ("Optical_slack", "Optical slack"),
          ("Transition_pipes", "Transition pipes"))


def _counted(layers):
    """Each layer's count, beside the features it reads."""
    return {layer.name(): (layer.featureCount(), sum(1 for _ in layer.getFeatures())) for layer in layers}


def _unable_to_open(err, tables):
    """GDAL's "unable to open database file" errors in ``err`` that name one of ``tables``: GDAL writes each to
    stderr, from "ERROR", with the statement it ran and, on the next line, the reason."""
    return [error.strip() for error in err.split("ERROR")[1:]
            if "unable to open database file" in error and any(table in error for table in tables)]


#: What switches the file to WAL mode after the open read the layers again, and what counts next: Toggle Editing on
#: and off on the cables, then the layers' counts; the open's own FiberQ ID for a cable that had none, then the
#: counts; the same toggle, then Validate as the first count; Generate terminal slacks on C-1 right after the open.
AFTER_THE_OPEN = ("toggle", "backfill", "validate", "generate")


@READS_AGAIN
@pytest.mark.parametrize("after", AFTER_THE_OPEN)
def test_counts_qgis_read_before_the_open_stay_right_once_the_file_is_in_wal_mode(
        after, instance, tmp_path, monkeypatch, capfd):
    """Every layer of the GeoPackage was counted before the open (the legend's feature counts, or FiberQ switched
    on with the project open after Validate or a tool counted them), and the open read the layers again to give the
    slack layer the column. Once something switches the file to WAL mode, each layer still counts its features, and
    GDAL logs no "unable to open database file" for a table the step left alone. Before, on QGIS 3.40, 4.2 and 4.4,
    the pipes counted -1 and their table was named in that error: the layers read again had forgotten their counts,
    and could not count again (mutant: no count after the layer is read again)."""
    from qgis.PyQt.QtWidgets import QMessageBox
    from support.core_env import CoreIface

    from fiberq.core import validation_manager as vm
    from fiberq.core.slack_manager import SlackManager

    path = str(tmp_path / "network.gpkg")
    _network(path, ("u-c1", None) if after == "backfill" else ("u-c1", "u-c2"))
    layers = [_open(instance, path, table, name) for table, name in LAYERS]
    before = _counted(layers)
    assert before == {"Underground cables": (2, 2), "Optical slack": (1, 1), "Transition pipes": (4, 4)}, before
    _open_project(monkeypatch)
    assert layers[1].fields().indexOf("cable_uuid") >= 0, "the open added no column"
    cables = layers[0]
    if after == "backfill":
        assert "" not in {str(f["fiberq_uuid"] or "") for f in cables.getFeatures()}, "the open gave C-2 no ID"
    capfd.readouterr()

    left_alone = ["Optical_slack", "Transition_pipes"]
    if after in ("toggle", "validate"):
        assert cables.startEditing()
        assert cables.rollBack()
    if after == "validate":
        assert sum(vm.run_validation(instance).feature_counts.values()) == 7
    if after == "generate":
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *args, **kwargs: None))
        cables.selectByIds([1])
        SlackManager(CoreIface()).generate_terminal_slack_for_selected()
        before["Optical slack"] = (3, 3)
        left_alone = ["Transition_pipes"]
    assert _counted(layers) == before
    err = capfd.readouterr().err
    assert _unable_to_open(err, left_alone) == [], err


@READS_AGAIN
def test_delete_selected_in_the_slack_layer_s_session_then_discard_leaves_the_other_counts_right(
        instance, tmp_path, monkeypatch, capfd):
    """Delete selected on a loop of the slack layer the user is editing, after the open read the layers again: the
    deletion joins the user's session, and Discard takes it back. The cables and the pipes count their features
    through both, and GDAL names neither table in an "unable to open database file". Before, on QGIS 3.40, 4.2 and
    4.4, both were named after the deletion, and the pipes counted -1. The slack layer's own count after Discard is
    left out: a layer that leaves edit mode forgets its count, and counting it then logs that error after a session
    with no deletion in it too, with FiberQ 1.7.0 as well."""
    from qgis.PyQt.QtWidgets import QMessageBox

    path = str(tmp_path / "network.gpkg")
    _network(path)
    layers = [_open(instance, path, table, name) for table, name in LAYERS]
    cables, slack, pipes = layers
    assert _counted(layers) == {"Underground cables": (2, 2), "Optical slack": (1, 1), "Transition pipes": (4, 4)}
    plugin = _open_project(monkeypatch)
    assert slack.fields().indexOf("cable_uuid") >= 0, "the open added no column"
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *args, **kwargs: None))
    capfd.readouterr()

    assert slack.startEditing()
    slack.selectByIds([1])
    plugin.delete_selected()
    assert (slack.isEditable(), sum(1 for _ in slack.getFeatures())) == (True, 0), "the deletion left the session"
    assert _counted([cables, pipes]) == {"Underground cables": (2, 2), "Transition pipes": (4, 4)}
    assert slack.rollBack()
    assert _counted([cables, pipes]) == {"Underground cables": (2, 2), "Transition pipes": (4, 4)}
    assert sum(1 for _ in slack.getFeatures()) == 1
    err = capfd.readouterr().err
    assert _unable_to_open(err, ["Underground_cables", "Transition_pipes"]) == [], err


# ---------------------------------------------------------------------------
# The rest of the session after the open, in this process
# ---------------------------------------------------------------------------

def _journal(path):
    """Bytes 18 and 19 of the file's header: 1 and 1 in a rollback journal mode, 2 and 2 in WAL mode."""
    with open(path, "rb") as handle:
        return tuple(handle.read(20)[18:20])


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def _warnings():
    """The WARNING lines the column add's loggers write inside the block (FiberQ's loggers keep their lines to
    themselves: utils/logger.py)."""
    handler = _Lines()
    loggers = [logging.getLogger(name) for name in ("fiberq.core.cable_links", "fiberq.utils.errors")]
    for logger in loggers:
        logger.addHandler(handler)
    try:
        yield handler.lines
    finally:
        for logger in loggers:
            logger.removeHandler(handler)


#: QGIS's own edit sessions that write nothing: Toggle Editing on and off, Add Feature then Discard, and Save
#: Layer Edits with nothing to save.
SESSIONS = ("toggle", "discard", "save")


@pytest.mark.parametrize("session", SESSIONS)
def test_an_edit_session_that_writes_nothing_after_the_open_leaves_another_layer_as_it_was(
        session, instance, tmp_path, monkeypatch, capfd):
    """After the open gave the slack layer the column, QGIS's own edit session on the cables, one that writes
    nothing, leaves them as they were: they count their 2 features, read back their names and FiberQ IDs, and GDAL
    reads their table. Before, on QGIS 3.40, 4.2 and 4.4, they counted -1 and read every value as NULL ("unable to
    open database file" on their table's definition), so that Save all layers and the interchange bundle wrote
    NULLs and Delete selected could not write a cable's slack total. The pipes' count is not asserted: the file
    keeps none for them, and QGIS counts them -1 after such a session in FiberQ 1.7.0 too."""
    path = str(tmp_path / "network.gpkg")
    _network(path)
    cables = _open(instance, path, "Underground_cables", "Underground cables")
    slack = _open(instance, path, "Optical_slack", "Optical slack")
    _open(instance, path, "Transition_pipes", "Transition pipes")
    _open_project(monkeypatch)
    assert slack.fields().indexOf("cable_uuid") >= 0, "the open added no column"
    capfd.readouterr()

    assert cables.startEditing()
    if session == "discard":
        assert cables.addFeature(_feature(cables, _line(200.0), naziv="C-3", fiberq_uuid="u-c3"))
    if session == "save":
        assert cables.commitChanges(), cables.commitErrors()
    else:
        assert cables.rollBack()

    assert {"naziv", "fiberq_uuid"} <= set(cables.fields().names()), cables.fields().names()
    read = sorted((str(feature["naziv"]), str(feature["fiberq_uuid"])) for feature in cables.getFeatures())
    assert (cables.featureCount(), read) == (2, [("C-1", "u-c1"), ("C-2", "u-c2")])
    assert "table_xinfo('Underground_cables')" not in capfd.readouterr().err


def test_a_slack_table_the_project_holds_twice_gets_the_column_once(instance, tmp_path, monkeypatch, capfd):
    """The slack layer pasted into the project a second time (QGIS's Copy Layer and Paste Layer give a layer of the
    same name on the same table): the open adds the column once, both layers have it (on QGIS 3.22 the second from
    the next open), nothing is logged, the file keeps its journal mode and every layer counts its features. Before,
    the second add went on to the provider, which refused it with a warning in the log ("already exists" on QGIS
    4.2 and 4.4, "duplicate column name" on 3.22 and 3.40) and, on 4.2 and 4.4, switched the file to WAL mode and
    left the pipes counting -1."""
    from fiberq.core import cable_links

    path = str(tmp_path / "network.gpkg")
    _network(path)
    _open(instance, path, "Underground_cables", "Underground cables")
    slacks = [_open(instance, path, "Optical_slack", "Optical slack") for _ in range(2)]
    pipes = _open(instance, path, "Transition_pipes", "Transition pipes")
    journal = _journal(path)
    capfd.readouterr()

    with _warnings() as lines:
        _open_project(monkeypatch)
    assert lines == []
    # The open goes through the project's layers in the order of their ids.
    expected = [True, cable_links._read_without_locks()]
    assert [slack.fields().indexOf("cable_uuid") >= 0 for slack in sorted(slacks, key=lambda lyr: lyr.id())] == expected
    assert _columns(path, "Optical_slack").count("cable_uuid") == 1
    assert _journal(path) == journal
    assert pipes.featureCount() == 4
    err = capfd.readouterr().err
    assert not [t for t in ("unable to open database", "already exists", "duplicate column") if t in err], err


def test_a_qgis_that_reads_with_locks_reads_no_layer_again_for_a_table_another_layer_gave_the_column(
        instance, tmp_path, monkeypatch):
    """Where QGIS opens a GeoPackage for writing from the start (QGIS 3.22), the slack layer the project holds twice
    gets the column once, through the provider, and the second layer of the table is not read again: it has the
    column from the next open, and nothing is logged. Read again there, a layer left the rollback of an automatic
    transaction group unable to take back a cable and its loop (the group tests below). Mutants: the second layer
    read again on every QGIS, or unless the project is in transaction groups at the open."""
    from fiberq.core import cable_links

    path = str(tmp_path / "network.gpkg")
    _network(path)
    slacks = [_open(instance, path, "Optical_slack", "Optical slack") for _ in range(2)]
    read = []
    monkeypatch.setattr(cable_links, "_read_without_locks", lambda: False)
    monkeypatch.setattr(cable_links, "_read_again", lambda layers: read.extend(lyr.id() for lyr in layers),
                        raising=False)

    with _warnings() as lines:
        _open_project(monkeypatch)
    assert (read, lines) == ([], [])
    assert _columns(path, "Optical_slack").count("cable_uuid") == 1
    first, second = sorted(slacks, key=lambda lyr: lyr.id())
    assert (first.fields().indexOf("cable_uuid") >= 0, second.fields().indexOf("cable_uuid") >= 0) == (True, False)


def test_a_slack_source_that_names_its_table_by_its_index_gets_the_column_apart(
        instance, tmp_path, monkeypatch, capfd):
    """A slack layer whose source names its table by its index ('<file>|layerid=N') gets the column as one that
    names it by its name does: the file keeps its journal mode and every layer counts its features. Before, the
    add went through the provider, which switched the file to WAL mode (QGIS 3.40, 4.2 and 4.4) and left the
    pipes counting -1 (4.2 and 4.4)."""
    path = str(tmp_path / "network.gpkg")
    _network(path)
    _open(instance, path, "Underground_cables", "Underground cables")
    index = [detail.layerNumber() for detail in QgsProviderRegistry.instance().querySublayers(path)
             if detail.name() == "Optical_slack"]
    slack = QgsVectorLayer("%s|layerid=%d" % (path, index[0]), "Optical slack", "ogr")
    assert slack.isValid()
    instance.addMapLayer(slack)
    pipes = _open(instance, path, "Transition_pipes", "Transition pipes")
    journal = _journal(path)
    capfd.readouterr()

    _open_project(monkeypatch)
    assert "cable_uuid" in _columns(path, "Optical_slack"), "the open added no column"
    assert slack.fields().indexOf("cable_uuid") >= 0
    assert _journal(path) == journal
    assert pipes.featureCount() == 4
    assert "unable to open database file" not in capfd.readouterr().err


def test_the_open_keeps_the_selection_of_each_layer_it_reads_again(instance, tmp_path, monkeypatch):
    """The open reads the layers of the GeoPackage again once it gave the slack layer the column, and each keeps
    what the user selected, as when nothing is added (a selection made before the open: the plugin enabled with
    the project open, or a click within the second before the open). Before, the slack layer's selection was
    cleared (QGIS 3.40, 4.2 and 4.4)."""
    path = str(tmp_path / "network.gpkg")
    _network(path)
    cables = _open(instance, path, "Underground_cables", "Underground cables")
    slack = _open(instance, path, "Optical_slack", "Optical slack")
    _open(instance, path, "Transition_pipes", "Transition pipes")
    cables.selectByIds([2])
    slack.selectByIds([1])

    _open_project(monkeypatch)
    assert slack.fields().indexOf("cable_uuid") >= 0, "the open added no column"
    assert (sorted(cables.selectedFeatureIds()), sorted(slack.selectedFeatureIds())) == ([2], [1])


def _access(**answers):
    """``os.access`` as it answers, except for writing to the real paths given: ``answers`` maps each path to the
    answer, as a file or folder this user may or may not write. The cases below set the permissions up so, without
    changing one: the test containers run as root, which may write anything."""
    real_access = os.access
    given = {os.path.realpath(path): answer for path, answer in answers.values()}

    def access(path, mode, *args, **kwargs):
        real = os.path.realpath(path)
        if mode & os.W_OK and real in given:
            return given[real]
        return real_access(path, mode, *args, **kwargs)
    return access


@pytest.mark.parametrize("where", ["file", "folder"])
def test_a_geopackage_sqlite_could_not_write_gets_no_column_and_one_warning_that_says_it_is_read_only(
        where, instance, tmp_path, monkeypatch, capfd):
    """The GeoPackage, or its folder with no -wal and -shm files beside the file that they may write, is one this
    user may not write, so SQLite could not write the file: the open asks neither SQLite nor the provider for the
    column, one warning in the log says the GeoPackage is read-only, GDAL prints nothing, the file keeps its journal
    mode and every layer counts its features. Before, the provider's refusal printed "attempt to write a readonly
    database" at every open, and the warning gave the provider's reason."""
    path = str(tmp_path / "network.gpkg")
    _network(path)
    layers = [_open(instance, path, "Underground_cables", "Underground cables"),
              _open(instance, path, "Optical_slack", "Optical slack"),
              _open(instance, path, "Transition_pipes", "Transition pipes")]
    journal = _journal(path)
    if where == "file":
        monkeypatch.setattr(os, "access", _access(file=(path, False)))
    else:
        monkeypatch.setattr(os, "access", _access(folder=(str(tmp_path), False), wal=(path + "-wal", False),
                                                  shm=(path + "-shm", False)))
    capfd.readouterr()

    with _warnings() as lines:
        _open_project(monkeypatch)
    assert "cable_uuid" not in _columns(path, "Optical_slack"), "the open asked for the column"
    assert lines == ["Adding the cable_uuid column: Optical slack: the GeoPackage is read-only"], lines
    err = capfd.readouterr().err
    assert "readonly database" not in err and "ADD COLUMN" not in err, err
    assert _journal(path) == journal
    assert [layer.featureCount() for layer in layers] == [2, 1, 4]


def test_a_geopackage_in_wal_mode_whose_folder_sqlite_could_not_write_gets_the_column(
        instance, tmp_path, monkeypatch):
    """A GeoPackage in WAL mode, in a folder this user may not write, whose -wal and -shm files they may write:
    SQLite writes through those files, and the open adds the column as before, with nothing in the log."""
    from fiberq.core import cable_links

    path = str(tmp_path / "network.gpkg")
    _network(path)
    slack = _open(instance, path, "Optical_slack", "Optical slack")
    # The file in WAL mode, given here: QGIS can set a GeoPackage it reads back to a rollback journal mode where
    # the folder lets it (QGIS 4.4 does).
    monkeypatch.setattr(cable_links, "_rollback_journal", lambda _path: False)
    monkeypatch.setattr(os, "access", _access(folder=(str(tmp_path), False), wal=(path + "-wal", True),
                                              shm=(path + "-shm", True)))

    with _warnings() as lines:
        _open_project(monkeypatch)
    assert lines == []
    assert "cable_uuid" in _columns(path, "Optical_slack"), "the open added no column"
    assert slack.fields().indexOf("cable_uuid") >= 0


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="root may write a read-only file: the CI containers run as root")
def test_a_read_only_geopackage_gets_no_column_and_gdal_prints_nothing(instance, tmp_path, monkeypatch, capfd):
    """The GeoPackage made read-only (mode 444): the open adds no column, one warning in the log says the
    GeoPackage is read-only, GDAL prints nothing and every layer counts its features. Before, GDAL printed
    "attempt to write a readonly database" at every open."""
    path = str(tmp_path / "network.gpkg")
    _network(path)
    layers = [_open(instance, path, "Underground_cables", "Underground cables"),
              _open(instance, path, "Optical_slack", "Optical slack"),
              _open(instance, path, "Transition_pipes", "Transition pipes")]
    os.chmod(path, 0o444)
    try:
        capfd.readouterr()
        with _warnings() as lines:
            _open_project(monkeypatch)
        err = capfd.readouterr().err
    finally:
        os.chmod(path, 0o644)
    assert "cable_uuid" not in _columns(path, "Optical_slack")
    assert lines == ["Adding the cable_uuid column: Optical slack: the GeoPackage is read-only"], lines
    assert "readonly database" not in err, err
    assert [layer.featureCount() for layer in layers] == [2, 1, 4]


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

MODE, ENDING, WAL, TWIN = @@CASE@@
PATH = os.path.join(os.getcwd(), "network.gpkg")
RESULT = {}

project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))


def automatic_groups():
    if hasattr(project, "setTransactionMode"):
        assert project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)


if MODE == "buffered":
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
elif MODE == "auto":
    automatic_groups()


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
if TWIN:
    # The slack layer pasted into the project a second time, as QGIS's Copy Layer and Paste Layer give it: a layer
    # of the same name on the same table, with an id of its own. The open goes through the project's layers in the
    # order of their ids: TWIN says whether the copy's comes first. QGIS's session below edits the slack layer.
    twin = QgsVectorLayer(slack.source(), "A copy" if TWIN == "first" else "Z copy", "ogr")
    assert twin.isValid()
    twin.setName(slack.name())
    project.addMapLayer(twin)
    assert (twin.id() < slack.id()) == (TWIN == "first"), (twin.id(), slack.id())

# The plugin as QGIS starts it, then what QGIS runs from a timer a second after it reads a project.
OPEN_PROJECT = FiberQPlugin._run_schema_migrations
FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
OPEN_PROJECT(plugin)
if MODE == "after":
    # Automatic transaction groups switched on after the open (Project Properties, Data Sources).
    automatic_groups()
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


def _run(tmp_path, mode, ending, wal, twin=""):
    """Run one case in a child: its result and output, once it exited 0 and printed DONE after unload()."""
    script = tmp_path / ("column_%s_%s%s%s.py" % (mode, ending, "_wal" if wal else "", twin and "_" + twin))
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT))
                      .replace("@@CASE@@", repr((mode, ending, wal, twin)))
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


#: When the project's automatic transaction groups start, before the open ("auto") or after it ("after"), and
#: whether the id of the slack layer's copy comes before the slack layer's or after it.
TWINS = [("auto", "first"), ("after", "last")]


@pytest.mark.parametrize("mode, twin", TWINS, ids=["groups-before-copy-first", "groups-after-copy-last"])
def test_a_transaction_group_takes_back_a_loop_on_a_slack_table_the_project_holds_twice(mode, twin, tmp_path):
    """The slack layer pasted into the project a second time, the project in automatic transaction groups from
    before the open or from after it: after the open, QGIS adds an unsaved cable and a loop on the slack layer, and
    the group's rollback leaves the file with the rows it had. Whether the group takes the loop is not asserted: on a
    table the project holds twice it refuses it at times ("database is locked"), in FiberQ 1.7.0 too. Mutants, on
    QGIS 3.22.16: the second layer of the table read again there too, which left the cable in the file after the
    rollback, and the loop as well with the copy's id last; read again unless the project was in transaction groups
    at the open, which failed the groups switched on after it."""
    result, output = _run(tmp_path, mode, "rollback", False, twin)
    assert result["cable added"], output
    assert result["ended"], output
    assert result["still editing"] == [False, False], output
    assert result["rows"] == {"cables": 1, "slack": 0}, output
