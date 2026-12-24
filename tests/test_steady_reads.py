# SPDX-License-Identifier: GPL-3.0-or-later
"""A read in a steady block gives every row it asks for, whatever reads the same layer beside it.

In an automatic transaction group (``autoTransaction`` on QGIS 3.22) every read of a GeoPackage table goes through
one reader that the transaction's connection shares. A second read of the table started while a read is still open
ends the first after the rows it gave, or goes on with the other read's rows: measured on QGIS 3.22, 3.34, 3.40,
4.2 and 4.4, with a second read in the same thread after the first row, and with a map render or a Python thread
reading the table while the read ran (rows missing, rows of other filters, rows given twice). A read by feature ID,
and a provider's query of a column's distinct values, keep their rows. ``fiberq.utils.steady_reads.features`` reads
a layer in an open transaction that way inside a ``steady`` block; outside one, with the transactions off and in a
buffered transaction group, it is the layer's own read.

Each case runs in a child process, as in tests/test_link_column_session.py: QGIS's transaction groups are kept out
of the test process. The second read is forced after the first row of every read of the table, the order that
fails.
"""
import os

import pytest
from qgis.core import QgsProject

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DRIVER = r'''
import json
import os
import sys

REPO = @@REPO@@
MODE = @@MODE@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature, QgsFeatureRequest, QgsGeometry,
                       QgsPointXY, QgsProject, QgsRectangle, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], False)
APP.initQgis()

from fiberq.utils import steady_reads

PATH = os.path.join(os.getcwd(), "reads.gpkg")
N = 40


def table(name, count):
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=k:integer&field=u:string&field=fiberq_uuid:string", name,
                         "memory")
    feats = []
    for i in range(count):
        feat = QgsFeature(mem.fields())
        feat.setAttributes([i % 4, "u%d" % i, "id%d" % i])
        feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(float(i), 0.0)))
        feats.append(feat)
    assert mem.dataProvider().addFeatures(feats)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


table("a", N)
table("b", 1)
project = QgsProject.instance()
if MODE == "auto":
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
elif MODE == "buffered":
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
a = QgsVectorLayer(PATH + "|layername=a", "a", "ogr")
b = QgsVectorLayer(PATH + "|layername=b", "b", "ogr")
assert a.isValid() and b.isValid()
project.addMapLayers([a, b])
assert a.startEditing()
# A feature the transaction holds and the file does not yet (with the transactions off, the edit buffer).
new = QgsFeature(a.fields())
new.setAttribute("k", 1)
new.setAttribute("u", "new")
new.setAttribute("fiberq_uuid", "id-new")
new.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(10.5, 0.0)))
assert a.addFeature(new)
NEW_ID = new.id()

OVERLAPS = []
real = QgsVectorLayer.getFeatures


def getFeatures(*args):
    """Each read of ``a`` gets a second read of ``a`` after its first row, read to its end before the first goes
    on."""
    def rows():
        for number, feature in enumerate(real(a, *args)):
            yield feature
            if number == 0:
                OVERLAPS.append(1)
                for _other in real(a):
                    pass
    return rows()



def plain(value):
    is_null = getattr(value, "isNull", None)
    return None if value is None or (callable(is_null) and is_null()) else value


def rows(features):
    return [[f.id(), plain(f["k"]), plain(f["u"]), f.hasGeometry()] for f in features]


REQUESTS = {
    "expression": lambda: QgsFeatureRequest().setFilterExpression('"k" = 1'),
    "expression QGIS evaluates": lambda: QgsFeatureRequest().setFilterExpression(
        "to_int(regexp_replace(to_string(\"k\"), 'x', '')) = 1"),
    "rectangle": lambda: QgsFeatureRequest().setFilterRect(QgsRectangle(4.5, -1.0, 12.5, 1.0)),
    "rectangle, exact": lambda: QgsFeatureRequest().setFilterRect(QgsRectangle(4.5, -1.0, 12.5, 1.0)).setFlags(
        QgsFeatureRequest.Flag.ExactIntersect),
    "expression, limit 3": lambda: QgsFeatureRequest().setFilterExpression('"k" = 1').setLimit(3),
    "expression, no geometry, one column": lambda: QgsFeatureRequest().setFilterExpression('"k" = 2').setFlags(
        QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(["u"], a.fields()),
    "expression reading every column, one column": lambda: QgsFeatureRequest().setFilterExpression(
        "attribute($currentfeature, 'k') = 2").setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(
        ["u"], a.fields()),
    "every row": lambda: QgsFeatureRequest(),
    "by feature ID": lambda: QgsFeatureRequest().setFilterFids([2, 5, NEW_ID]),
}
RESULT = {"mode": MODE, "new": NEW_ID, "steady": {}, "plain": {}, "kinds": {}}
# Each request as the layer reads it with no read beside it, before the second read is forced.
RESULT["own"] = {name: sorted(rows(real(a, request()))) for name, request in REQUESTS.items()}
a.getFeatures = getFeatures
if MODE == "buffered":
    RESULT["buffered"] = (project.transactionMode() == Qgis.TransactionMode.BufferedGroups
                          and a in project.editBufferGroup().layers())
with steady_reads.steady():
    RESULT["steadily_read"] = steady_reads.steadily_read(a)
    for name, request in REQUESTS.items():
        found = steady_reads.features(a, request())
        RESULT["kinds"][name] = type(found).__name__
        RESULT["steady"][name] = rows(found)
RESULT["outside"] = type(steady_reads.features(a, REQUESTS["expression"]())).__name__


def holders():
    """The holders of four FiberQ IDs in ``a``, one of them the feature the transaction holds, as ``[fid, ID]``."""
    from fiberq.core.identity_sync import holders_of
    found = holders_of(project, ["id1", "id5", "id9", "id-new"], layers=[a])
    return sorted([holder.fid, value] for value, held in found.items() for holder in held)


with steady_reads.steady():
    RESULT["holders"] = holders()
RESULT["holders outside"] = holders()
RESULT["plain"]["expression"] = rows(a.getFeatures(REQUESTS["expression"]()))
RESULT["overlaps"] = len(OVERLAPS)
a.rollBack()
print("RESULT " + json.dumps(RESULT, default=str), flush=True)
os._exit(0)
'''

N = 40
NEW = "new"


def _expected(new_id):
    """The rows each request gives with the transactions off and no second read: ``[fid, k, u, has geometry]``,
    fids 1 to 40 for x = 0 to 39 with k = x % 4, and the added feature at x = 10.5 with k = 1."""
    saved = [[i + 1, i % 4, "u%d" % i, True] for i in range(N)]
    added = [new_id, 1, NEW, True]
    every = saved + [added]
    k1 = [row for row in every if row[1] == 1]
    in_box = [row for row in saved if 4.5 <= row[0] - 1 <= 12.5] + [added]
    return {
        "expression": k1,
        "expression QGIS evaluates": k1,
        "rectangle": sorted(in_box),
        "rectangle, exact": sorted(in_box),
        "expression, limit 3": k1[:3],
        "expression, no geometry, one column": [[row[0], 2, row[2], False] for row in every if row[1] == 2],
        "expression reading every column, one column": [[row[0], 2, row[2], False] for row in every if row[1] == 2],
        "every row": every,
        "by feature ID": [row for row in every if row[0] in (2, 5, new_id)],
    }


def _holders(new_id):
    """The holders of id1, id5, id9 and id-new: fids 2, 6, 10 and the added feature."""
    return sorted([[2, "id1"], [6, "id5"], [10, "id9"], [new_id, "id-new"]])


def _run(tmp_path, mode):
    script = tmp_path / "reads.py"
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    return result, output


def test_in_an_automatic_group_a_steady_read_gives_every_row_a_second_read_beside_it_would_end(tmp_path):
    """In an automatic transaction group, with a second read of the layer after the first row of each read: the
    layer's own read of ``"k" = 1`` ends after its first row (the premise), and inside a steady block each request
    gives the rows it gives with the transactions off, the feature the transaction holds among them, by ID, in the
    order of their IDs: an expression (compiled to SQL, or evaluated by QGIS), a rectangle (its bounding boxes, or
    the geometries with ``ExactIntersect``), a limit, no geometry and one column (with the columns the expression
    reads, as the layer's own read gives them: one, or all of them), every row, and a request by feature ID, which
    the layer reads as asked. Outside the block the read is the layer's own. FiberQ's look-up of the features that
    hold an ID (``holders_of``) finds each holder inside the block, the added feature among them, and misses some
    outside it."""
    result, output = _run(tmp_path, "auto")
    expected = _expected(result["new"])
    assert result["overlaps"], "premise: the reads were overlapped\n" + output
    assert len(result["plain"]["expression"]) < len(expected["expression"]), (
        "premise: the layer's own read loses rows\n" + output)
    assert result["steadily_read"] is True, output
    for name, rows in expected.items():
        # As the layer reads the request with no read beside it, and as it reads it with the transactions off.
        assert result["steady"][name] == result["own"][name] == rows, name + "\n" + output
    # Read by ID into a list, but a request by ID, which the layer reads as asked; outside the block, the same.
    assert {name for name, kind in result["kinds"].items() if kind != "list"} == {"by feature ID"}, output
    assert result["outside"] != "list", output
    # FiberQ's look-up of the features holding an ID: whole inside the block, short of holders outside it.
    assert result["holders"] == _holders(result["new"]), output
    assert result["holders outside"] != _holders(result["new"]), "premise: the look-up loses holders\n" + output


@pytest.mark.parametrize("mode", ["disabled", "buffered"])
def test_with_the_transactions_off_or_in_a_buffered_group_a_steady_read_is_the_layers_own(tmp_path, mode):
    """With the transactions off, and in a buffered transaction group, each read has a reader of its own: the
    second read takes no row from the first, and inside a steady block the layer is read as asked, by its own
    read; the look-up of the features that hold an ID finds each holder, inside the block and outside it."""
    if mode == "buffered" and not hasattr(QgsProject, "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    result, output = _run(tmp_path, mode)
    expected = _expected(result["new"])
    if mode == "buffered":
        assert result["buffered"] is True, "premise: the layer is in a buffered group\n" + output
    assert result["steadily_read"] is False, output
    assert "list" not in result["kinds"].values(), output
    assert sorted(result["plain"]["expression"]) == sorted(expected["expression"]), output
    for name in ("expression", "expression QGIS evaluates", "every row"):
        assert sorted(result["steady"][name]) == sorted(expected[name]), name + "\n" + output
    assert result["holders"] == result["holders outside"] == _holders(result["new"]), output
