# SPDX-License-Identifier: GPL-3.0-or-later
"""utils/commit_window.py: when a commit-time hook may write into a layer, and which layers one transaction holds.

The four windows -- no edit buffer, an ordinary buffer, an automatic group's open transaction and the same after the
group committed -- are read from the layer's edit buffer and its provider's transaction. Which layers one open
transaction holds is told by the identity of that ``QgsTransaction`` object: the layers of one GeoPackage share it,
a second GeoPackage has its own. No connection string is parsed, and nothing is mocked: the transaction groups are
QGIS's own, on every leg (``autoTransaction`` on QGIS 3.22, which has no transaction modes); a counter on one
provider's ``transaction()`` calls through, to see that ``transaction_of`` asks it once.

The group cases run in a child process, as every transaction-group case in this suite does: a write in the wrong
window crashes QGIS, and a mistake here should cost one test, not the run.
"""
import os

import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
                       QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

from fiberq.utils.commit_window import (BUFFER, CLOSED_TRANSACTION, NONE, OPEN_TRANSACTION, commit_window,
                                        is_passthrough, plain_edit_mode, same_transaction, transaction_of,
                                        uses_buffered_groups)
from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _memory(name="Route"):
    layer = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", name, "memory")
    feat = QgsFeature(layer.fields())
    feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(100, 0)]))
    assert layer.dataProvider().addFeatures([feat])[0]
    return layer


def _geopackage(tmp_path, name="Route"):
    path = str(tmp_path / ("%s.gpkg" % name))
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    error = QgsVectorFileWriter.writeAsVectorFormatV3(_memory(name), path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    layer = QgsVectorLayer("%s|layername=%s" % (path, name), name, "ogr")
    assert layer.isValid()
    return layer


def test_a_layer_not_being_edited_has_no_window():
    layer = _memory()
    assert commit_window(layer) == NONE
    assert not is_passthrough(layer)
    assert transaction_of(layer) is None


def test_an_edit_buffer_is_a_buffer_on_memory_and_on_a_geopackage(tmp_path):
    project = QgsProject()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    memory, gpkg = _memory(), _geopackage(tmp_path)
    project.addMapLayers([memory, gpkg])
    try:
        for layer in (memory, gpkg):
            assert layer.startEditing()
            assert commit_window(layer) == BUFFER, layer.name()
            assert not is_passthrough(layer)
            assert transaction_of(layer) is None
            assert not same_transaction(layer, layer), "an ordinary buffer is no transaction"
            layer.rollBack()
            assert commit_window(layer) == NONE
    finally:
        project.removeAllMapLayers()


def test_the_project_modes():
    project = QgsProject()
    assert plain_edit_mode(project)
    assert not uses_buffered_groups(project)
    if not hasattr(project, "setTransactionMode"):
        project.setAutoTransaction(True)        # QGIS 3.22
        assert not plain_edit_mode(project)
        assert not uses_buffered_groups(project)
        return
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    assert (plain_edit_mode(project), uses_buffered_groups(project)) == (False, False)
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
    assert (plain_edit_mode(project), uses_buffered_groups(project)) == (False, True)


DRIVER = r'''
import json
import os
import sys

sys.path.insert(0, @@REPO@@)

from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY,
                       QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], False)
APP.initQgis()

from fiberq.utils.commit_window import (commit_window, is_passthrough, plain_edit_mode, same_transaction,
                                        transaction_of, uses_buffered_groups)

MODE = @@MODE@@


def table(path, name, first):
    mem = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", name, "memory")
    feat = QgsFeature(mem.fields())
    feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(100, 0)]))
    assert mem.dataProvider().addFeatures([feat])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if not first:
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    layer = QgsVectorLayer("%s|layername=%s" % (path, name), name, "ogr")
    assert layer.isValid()
    return layer


project = QgsProject()
if MODE == "automatic":
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
else:
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)

# Two tables in one GeoPackage, a third in another.
a = os.path.join(os.getcwd(), "a.gpkg")
b = os.path.join(os.getcwd(), "b.gpkg")
t1, t2, t3 = table(a, "t1", True), table(a, "t2", False), table(b, "t3", True)
LAYERS = (t1, t2, t3)
project.addMapLayers(list(LAYERS))
SEEN = []


def windows():
    return [commit_window(layer) for layer in LAYERS]


def probe(layer):
    # Read-only, connected before editing starts, as FiberQ's slot is.
    def slot(*_a):
        SEEN.append([layer.name(), windows(), same_transaction(t1, t2)])
    return slot


for layer in (t1, t2):
    layer.beforeCommitChanges.connect(probe(layer))

out = {"modes": [plain_edit_mode(project), uses_buffered_groups(project)], "before": windows()}
assert t1.startEditing()
out["t1_editing"] = windows()
if MODE == "automatic":
    assert t3.startEditing()
out["all_editing"] = windows()
out["passthrough"] = [is_passthrough(layer) for layer in LAYERS]
out["same"] = [same_transaction(t1, t2), same_transaction(t2, t1), same_transaction(t1, t3),
               same_transaction(t2, t3), same_transaction(t3, t3)]
ids = [transaction_of(layer) for layer in LAYERS]
out["has_id"] = [found is not None for found in ids]
out["id_equal"] = [ids[0] == ids[1], ids[0] == ids[2]]
# How often transaction_of asks the provider: a wrapper on t1's provider counts and calls through.
provider, READS = t1.dataProvider(), []
_transaction = provider.transaction
provider.transaction = lambda: READS.append(1) or _transaction()
out["reads"] = [transaction_of(t1) == ids[0], len(READS)]
del provider.transaction
if MODE == "automatic":
    out["commit"] = t1.commitChanges()
    out["seen"] = SEEN
    out["after"] = windows()
for layer in LAYERS:
    if layer.isEditable():
        layer.rollBack()
print("RESULT " + json.dumps(out), flush=True)
os._exit(0)
'''


def _run(tmp_path, mode):
    script = tmp_path / ("windows_%s.py" % mode)
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode)),
                      encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, output
    return result, output


def test_an_automatic_group_is_one_open_transaction_per_geopackage(tmp_path):
    """One GeoPackage, one transaction; a second GeoPackage, its own; closed for the group's later slots."""
    result, output = _run(tmp_path, "automatic")
    assert result["modes"] == [False, False], output
    assert result["before"] == [NONE, NONE, NONE], output
    assert result["t1_editing"] == [OPEN_TRANSACTION, OPEN_TRANSACTION, NONE], "a GeoPackage edits as one\n" + output
    assert result["all_editing"] == [OPEN_TRANSACTION] * 3, output
    assert result["passthrough"] == [True, True, True], output
    assert result["same"] == [True, True, False, False, True], output
    assert result["has_id"] == [True, True, True] and result["id_equal"] == [True, False], output
    assert result["reads"] == [True, 1], "transaction_of asks the provider once\n" + output
    assert result["commit"] is True, output
    # The saved layer's slot runs before the group commits; the group then saves t2 with the transaction closed.
    assert result["seen"] == [
        ["t1", [OPEN_TRANSACTION, OPEN_TRANSACTION, OPEN_TRANSACTION], True],
        ["t2", [CLOSED_TRANSACTION, CLOSED_TRANSACTION, OPEN_TRANSACTION], False],
    ], output
    assert result["after"] == [NONE, NONE, OPEN_TRANSACTION], "the other GeoPackage is still editing\n" + output


def test_a_buffered_group_is_an_ordinary_buffer(tmp_path):
    """Buffered transaction groups (QGIS 3.26+) keep each layer's edits in a buffer of its own until the save."""
    if not hasattr(QgsProject(), "setTransactionMode"):
        pytest.skip("transaction modes arrived in QGIS 3.26")
    result, output = _run(tmp_path, "buffered")
    assert result["modes"] == [False, True], output
    assert result["all_editing"] == [BUFFER] * 3, "the project edits as one, each in a buffer\n" + output
    assert result["passthrough"] == [False, False, False], output
    assert result["same"] == [False] * 5, output
    assert result["has_id"] == [False, False, False], output


# ---------------------------------------------------------------------------
# A write queued for after a save waits while the save still writes
# ---------------------------------------------------------------------------

def test_still_saving_answers_as_fiberq_undo_s_wait_does():
    """Cut infrastructure's pass after the save waits by FiberQ Undo's rule, which ``still_saving`` states once
    more for any caller: on the same layer in the same state both answer alike. An add still in the edit buffer
    is being saved; so is a layer whose provider holds a transaction in buffered transaction groups, and not in
    automatic ones, where it holds one for the whole session (new API: ``still_saving``; mutant: without the
    buffered groups' clause)."""
    from fiberq.core.undo_manager import _still_saving
    from fiberq.utils.commit_window import still_saving

    layer = _memory()
    states = []

    def both(fids):
        moves = [((layer.id(), layer.name(), fid, None), "u-%d" % fid) for fid in fids]
        states.append((list(fids), still_saving(layer, fids), _still_saving(layer, moves)))

    both([-1])
    assert layer.startEditing()
    added = QgsFeature(layer.fields())
    added.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(5, 0)]))
    assert layer.addFeature(added)
    temporary = next(fid for fid in (f.id() for f in layer.getFeatures()) if fid < 0)
    both([temporary])
    both([temporary - 7])
    both([])
    project = QgsProject.instance()
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        provider = layer.dataProvider()
        provider.transaction = lambda: object()
        try:
            for mode in (Qgis.TransactionMode.BufferedGroups, Qgis.TransactionMode.AutomaticGroups):
                project.setTransactionMode(mode)
                both([])
        finally:
            project.setTransactionMode(Qgis.TransactionMode.Disabled)
            del provider.transaction
    assert layer.commitChanges()
    both([temporary])
    answers = [(fids, mine) for fids, mine, _undo in states]
    assert answers == [([-1], False), ([temporary], True), ([temporary - 7], False), ([], False)] + (
        [([], True), ([], False)] if hasattr(project, "setTransactionMode") else []) + [([temporary], False)]
    assert all(mine == undo for _fids, mine, undo in states), states


SAVE_DRIVER = r'''
import json
import os
import sys

sys.path.insert(0, @@REPO@@)

from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY,
                       QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], False)
APP.initQgis()

from qgis.core import Qgis
from fiberq.utils.commit_window import buffered_save_running

MODE, STOP = @@MODE@@, @@STOP@@


def table(path, name, first):
    mem = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", name, "memory")
    feat = QgsFeature(mem.fields())
    feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(100, 0)]))
    assert mem.dataProvider().addFeatures([feat])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if not first:
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    layer = QgsVectorLayer("%s|layername=%s" % (path, name), name, "ogr")
    assert layer.isValid()
    return layer


project = QgsProject.instance()
project.setTransactionMode(Qgis.TransactionMode.BufferedGroups if MODE == "buffered"
                           else Qgis.TransactionMode.AutomaticGroups)
a = os.path.join(os.getcwd(), "a.gpkg")
t1, t2 = table(a, "t1", True), table(a, "t2", False)
project.addMapLayers([t1, t2])
SEEN = []


def probe(layer, signal):
    def slot(*_a):
        SEEN.append([layer.name(), signal, buffered_save_running(project, [layer]),
                     buffered_save_running(project, [t1, t2])])
    return slot


for layer in (t1, t2):
    layer.afterCommitChanges.connect(probe(layer, "afterCommitChanges"))
    layer.editingStopped.connect(probe(layer, "editingStopped"))

out = {"before": buffered_save_running(project, [t1, t2])}
assert t1.startEditing()
for layer in (t1, t2):
    if not layer.isEditable():
        assert layer.startEditing()
    assert layer.changeAttributeValue(1, layer.fields().indexOf("naziv"), "changed")
out["editing"] = buffered_save_running(project, [t1, t2])
out["saved"] = t1.commitChanges(STOP)
out["seen"] = SEEN
out["after"] = buffered_save_running(project, [t1, t2])
for layer in (t1, t2):
    if layer.isEditable():
        layer.rollBack()
print("RESULT " + json.dumps(out), flush=True)
os._exit(0)
'''


@pytest.mark.parametrize("mode, stop", [("buffered", True), ("buffered", False), ("automatic", True)])
def test_a_buffered_save_that_stops_editing_runs_until_its_last_layer_is_done(tmp_path, mode, stop):
    """In a buffered group's save that stops editing, QGIS stops each layer in turn, emitting its
    afterCommitChanges and editingStopped, while the group itself still edits: at each of them a layer of the
    group is no longer editable, and a write queued for after the save waits. A save that keeps editing (Save
    Layer Edits) leaves every layer editable at its afterCommitChanges, where ``buffered_save_running`` cannot
    see it; where QGIS stops a layer's editing for a moment, at its editingStopped, it sees it too. Before and
    after the save, and in an automatic group, it sees nothing (new API: ``buffered_save_running``; mutants:
    without the group's editing state, without the layers' own)."""
    if not hasattr(QgsProject(), "setTransactionMode"):
        pytest.skip("transaction modes arrived in QGIS 3.26")
    script = tmp_path / ("saving_%s_%s.py" % (mode, stop))
    script.write_text(SAVE_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode))
                      .replace("@@STOP@@", repr(stop)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, output
    assert result["saved"] is True, output
    assert (result["before"], result["editing"], result["after"]) == (False, False, False), output
    seen = result["seen"]
    assert {(name, signal) for name, signal, _own, _both in seen} >= (
        {("t1", "afterCommitChanges"), ("t2", "afterCommitChanges")}), output
    for _name, signal, own, both in seen:
        running = mode == "buffered" and (stop or signal == "editingStopped")
        assert (own, both) == (running, running), output
