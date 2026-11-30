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
