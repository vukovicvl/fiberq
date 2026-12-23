# SPDX-License-Identifier: GPL-3.0-or-later
"""The cable index of Generate terminal slacks and the cable type migration keep every cable while QGIS reads the
same cable tables.

In an automatic transaction group (``autoTransaction`` on QGIS 3.22) whose edit session is open, every read of a
GeoPackage table goes through one reader the transaction's connection shares, and the map render that follows a
change of the selection reads the cable tables while FiberQ reads them (tests/test_steady_reads.py). Two of FiberQ's
reads of a whole cable table ran there: the index of every cable by its FiberQ ID that Generate terminal slacks and
Validate build (``CableIndex``), and the migration of the old cable type values that follows each restyle of a
cable layer (``_migrate_cable_type_values``). A cable the index misses gives the loops Generate writes on it no
Cable FiberQ UUID, which a later Redo (FiberQ) of such a loop can leave stored, and Validate, which builds the same
index, would report links to cables it did not read; a row the migration misses keeps its old value.

Each case runs in a child process, as in tests/test_steady_reads.py, with a second read of the cable table forced
after the first row of every read of it, the order that fails: a read of every column, and a read without
attributes, as a render of a simple style or a snapping index asks, which in such a group also blanks the columns of
the rows a read by feature ID gives after it. With the transactions off and in a buffered group every read has a
reader of its own: the same cases give every cable there, as they did before.

A read by feature ID costs much more than the layer's own read on QGIS 3.22, so both reads take the layer's own read
first, once more when it went wrong, and read by feature ID only when the second went wrong too
(``steady_reads.every_feature``). The last cases note every read of the cable tables: with nothing else reading
them, and when the layer's own read gives a cable twice but every cable, neither read reads by feature ID; when the
first read of a table gives a cable twice and leaves another out, as a read moved by another read of the table does,
and the second gives every cable, as when that other read has ended, neither reads by feature ID either; when every
read of the layer's own goes wrong so, both read by feature ID and still keep every cable. Either way each asks the
provider for a table's feature IDs once.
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
                       QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], False)
APP.initQgis()

from fiberq.core.cable_links import CableIndex
from fiberq.utils import field_aliases

PATH = os.path.join(os.getcwd(), "cables.gpkg")
N = 40


def table(name, prefix, tip):
    """``N`` cables 10 m long, FiberQ IDs ``<prefix>0`` to ``<prefix>39``, all of the type ``tip``."""
    mem = QgsVectorLayer("LineString?crs=EPSG:3857&field=fiberq_uuid:string&field=tip:string", name, "memory")
    feats = []
    for i in range(N):
        feat = QgsFeature(mem.fields())
        feat.setAttributes(["%s%d" % (prefix, i), tip])
        feat.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(float(i), 0.0), QgsPointXY(float(i), 10.0)]))
        feats.append(feat)
    assert mem.dataProvider().addFeatures(feats)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


table("Aerial cables", "a", "opticki")
table("Underground cables", "u", "Optical")
project = QgsProject.instance()
if MODE.startswith("auto"):
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
elif MODE == "buffered":
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
aerial = QgsVectorLayer(PATH + "|layername=Aerial cables", "Aerial cables", "ogr")
ug = QgsVectorLayer(PATH + "|layername=Underground cables", "Underground cables", "ogr")
assert aerial.isValid() and ug.isValid()
project.addMapLayers([aerial, ug])
assert aerial.startEditing()
if not MODE.startswith("auto"):
    assert ug.isEditable() or ug.startEditing()

OVERLAPS = []
real = QgsVectorLayer.getFeatures


def forced(layer):
    """Each read of ``layer`` gets a second read of it after its first row, read to its end before the first goes
    on: what the map render does when it reads the table at that moment (without attributes in "auto_noattr")."""
    def getFeatures(*args):
        def rows():
            for number, feature in enumerate(real(layer, *args)):
                yield feature
                if number == 0:
                    OVERLAPS.append(layer.name())
                    second = QgsFeatureRequest()
                    if MODE == "auto_noattr":
                        second.setNoAttributes()
                    for _other in real(layer, second):
                        pass
        return rows()
    return getFeatures


BY_ID = (QgsFeatureRequest(1).filterType(), QgsFeatureRequest().setFilterFids([1]).filterType())
READS = []
STAGE = ["setup"]
SHORTENED = []
ASKED = []
real_unique = QgsVectorLayer.uniqueValues


def recorded(layer):
    """Each read of ``layer`` noted, by feature ID or not. The layer's own read gives its last row once more at its
    end in "auto_repeat", and gives its first row twice and leaves its last out in "auto_repeat_short": what a read
    that another read of the table moved gives. In "auto_short_once" only the first of the layer's own reads in each
    stage after the setup goes wrong so, as when the read that moved it has ended before the next."""
    def getFeatures(*args):
        request = args[0] if args else None
        by_id = isinstance(request, int) or (isinstance(request, QgsFeatureRequest) and request.filterType() in BY_ID)
        READS.append([STAGE[0], layer.name(), "id" if by_id else "own"])
        rows = list(real(layer, *args))
        if rows and not by_id and MODE == "auto_repeat":
            rows = rows + rows[-1:]
        elif rows and not by_id and MODE == "auto_repeat_short":
            rows = rows[:1] + rows[:-1]
        elif rows and not by_id and MODE == "auto_short_once" and STAGE[0] != "setup" and \
                [STAGE[0], layer.name()] not in SHORTENED:
            SHORTENED.append([STAGE[0], layer.name()])
            rows = rows[:1] + rows[:-1]
        return iter(rows)
    return getFeatures


def asked(layer):
    """Each query of the distinct values of a column of ``layer`` noted, with the column's name."""
    def uniqueValues(*args):
        ASKED.append([STAGE[0], layer.name(), layer.fields().at(args[0]).name()])
        return real_unique(layer, *args)
    return uniqueValues


RESULT = {"mode": MODE}
RECORDED = ("auto_quiet", "auto_repeat", "auto_repeat_short", "auto_short_once")
if MODE in RECORDED:
    aerial.getFeatures = recorded(aerial)
    ug.getFeatures = recorded(ug)
    aerial.uniqueValues = asked(aerial)
    ug.uniqueValues = asked(ug)
else:
    # The premise: a plain read of the whole table loses rows under the forced order (in an automatic group).
    aerial.getFeatures = forced(aerial)
    ug.getFeatures = forced(ug)
RESULT["plain_ids"] = [feature.id() for feature in aerial.getFeatures()]
RESULT["plain"] = len(RESULT["plain_ids"])

STAGE[0] = "index"
index = CableIndex(project)
RESULT["indexed"] = sorted(value for value in ["a%d" % i for i in range(N)] + ["u%d" % i for i in range(N)]
                           if index.holders(value))
# A loop Generate writes at an end of the last aerial cable stores the cable's FiberQ ID only when the index
# vouches for it (cable_links.link_uuid through CableIndex.storable).
RESULT["storable"] = bool(index.storable("a%d" % (N - 1), aerial.id(), N))
RESULT["held_last"] = len(index.holders("a%d" % (N - 1)))

STAGE[0] = "migration"
field_aliases._migrate_cable_type_values(aerial)
STAGE[0] = "after"
del aerial.getFeatures
del ug.getFeatures
if MODE in RECORDED:
    del aerial.uniqueValues
    del ug.uniqueValues
RESULT["reads"] = READS
RESULT["shortened"] = SHORTENED
RESULT["asked"] = ASKED
RESULT["tips"] = sorted({str(f["tip"]) for f in aerial.getFeatures()})
RESULT["optical"] = sum(1 for f in aerial.getFeatures() if f["tip"] == "Optical")
RESULT["overlaps"] = len(OVERLAPS)
aerial.rollBack()
ug.rollBack()
print("RESULT " + json.dumps(RESULT, default=str), flush=True)
os._exit(0)
'''

N = 40
ALL = sorted(["a%d" % i for i in range(N)] + ["u%d" % i for i in range(N)])


def _run(tmp_path, mode):
    script = tmp_path / "cables.py"
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    return result, output


SECOND_READS = [pytest.param("auto", id="second-read-of-every-column"),
                pytest.param("auto_noattr", id="second-read-without-attributes")]


@pytest.mark.parametrize("mode", SECOND_READS)
def test_in_an_automatic_group_the_cable_index_keeps_every_cable(tmp_path, mode):
    """In an automatic transaction group whose session is open, with a second read of each cable table after the
    first row of every read of it: the plain read of the table loses cables (the premise), and the index of the
    cables by their FiberQ IDs still holds every cable of both tables, so a loop at the end of the last cable
    stores that cable's ID."""
    result, output = _run(tmp_path, mode)
    assert result["overlaps"], "premise: the reads were overlapped\n" + output
    assert result["plain"] < N, "premise: the plain read loses cables\n" + output
    assert result["indexed"] == ALL, "the index misses cables\n" + output
    assert result["storable"] is True, "a loop on the last cable would store no Cable FiberQ UUID\n" + output


@pytest.mark.parametrize("mode", SECOND_READS)
def test_in_an_automatic_group_the_type_migration_changes_every_old_value(tmp_path, mode):
    """The same overlapped reads: the migration that follows a restyle of a cable layer still turns every
    'opticki' into 'Optical'."""
    result, output = _run(tmp_path, mode)
    assert result["overlaps"], "premise: the reads were overlapped\n" + output
    assert result["plain"] < N, "premise: the plain read loses cables\n" + output
    assert result["tips"] == ["Optical"] and result["optical"] == N, "the migration misses rows\n" + output


def _by_id(result, stage):
    return [read for read in result["reads"] if read[0] == stage and read[2] == "id"]


@pytest.mark.parametrize("mode", [pytest.param("auto_quiet", id="nothing-else-reads"),
                                  pytest.param("auto_repeat", id="a-cable-given-twice")])
def test_in_an_automatic_group_a_plain_read_that_gives_every_cable_is_kept(tmp_path, mode):
    """In an automatic transaction group whose session is open, the index and the migration read each cable table
    with the layer's own read; when it gives every cable, also with one of them twice, that read is kept, each
    cable once, and neither reads by feature ID."""
    result, output = _run(tmp_path, mode)
    assert result["plain"] == (N + 1 if mode == "auto_repeat" else N), "premise: the read as asked\n" + output
    assert result["indexed"] == ALL, "the index misses cables\n" + output
    assert result["held_last"] == 1 and result["storable"] is True, "the index holds a cable twice\n" + output
    assert result["tips"] == ["Optical"] and result["optical"] == N, "the migration misses rows\n" + output
    assert _by_id(result, "index") == [], "the index read by feature ID after a read that gave every cable\n" + output
    assert _by_id(result, "migration") == [], \
        "the migration read by feature ID after a read that gave every cable\n" + output


def _own(result, stage):
    """``{layer name: the layer's own reads of it}`` in ``stage``."""
    found = {}
    for read in result["reads"]:
        if read[0] == stage and read[2] == "own":
            found[read[1]] = found.get(read[1], 0) + 1
    return found


def _asked_ids(result, stage):
    """``{layer name: queries of the distinct values of its key column}`` in ``stage``."""
    found = {}
    for query in result["asked"]:
        if query[0] == stage and query[2] == "fid":
            found[query[1]] = found.get(query[1], 0) + 1
    return found


def test_in_an_automatic_group_a_plain_read_that_leaves_a_cable_out_is_read_again_by_feature_id(tmp_path):
    """The layer's own read gives the first cable twice and leaves the last out, each time it reads a table: the
    index and the migration see that the feature IDs it gave are not the table's, twice, read the table by feature
    ID, and keep every cable; each asks the provider for a table's feature IDs once."""
    result, output = _run(tmp_path, "auto_repeat_short")
    assert result["plain"] == N and len(set(result["plain_ids"])) == N - 1, \
        "premise: the read gives a cable twice and leaves one out\n" + output
    assert result["indexed"] == ALL, "the index misses cables\n" + output
    assert result["held_last"] == 1 and result["storable"] is True, output
    assert result["tips"] == ["Optical"] and result["optical"] == N, "the migration misses rows\n" + output
    assert _by_id(result, "index"), "the index kept a read that left a cable out\n" + output
    assert _by_id(result, "migration"), "the migration kept a read that left a cable out\n" + output
    assert _own(result, "index") == {"Aerial cables": 2, "Underground cables": 2}, \
        "the index did not read each table plainly twice before it read it by feature ID\n" + output
    assert _own(result, "migration") == {"Aerial cables": 2}, \
        "the migration did not read the table plainly twice before it read it by feature ID\n" + output
    assert _asked_ids(result, "index") == {"Aerial cables": 1, "Underground cables": 1}, \
        "the index asked the provider for a table's feature IDs more than once\n" + output
    assert _asked_ids(result, "migration") == {"Aerial cables": 1}, \
        "the migration asked the provider for the table's feature IDs more than once\n" + output


def test_in_an_automatic_group_a_plain_read_that_goes_wrong_once_is_read_plainly_again(tmp_path):
    """The first of the layer's own reads of each table gives the first cable twice and leaves the last out, and
    the next gives every cable, as when the read of the table that moved the first has ended: the index and the
    migration read each table with the layer's own read once more, keep that read and do not read by feature ID;
    each asks the provider for a table's feature IDs once."""
    result, output = _run(tmp_path, "auto_short_once")
    assert result["shortened"] == [["index", "Aerial cables"], ["index", "Underground cables"],
                                   ["migration", "Aerial cables"]], \
        "premise: the first read of each table goes wrong\n" + output
    assert result["indexed"] == ALL, "the index misses cables\n" + output
    assert result["held_last"] == 1 and result["storable"] is True, "the index holds a cable twice\n" + output
    assert result["tips"] == ["Optical"] and result["optical"] == N, "the migration misses rows\n" + output
    assert _by_id(result, "index") == [], \
        "the index read by feature ID where a second plain read gives every cable\n" + output
    assert _by_id(result, "migration") == [], \
        "the migration read by feature ID where a second plain read gives every cable\n" + output
    assert _own(result, "index") == {"Aerial cables": 2, "Underground cables": 2}, output
    assert _own(result, "migration") == {"Aerial cables": 2}, output
    assert _asked_ids(result, "index") == {"Aerial cables": 1, "Underground cables": 1}, \
        "the index asked the provider for a table's feature IDs more than once\n" + output
    assert _asked_ids(result, "migration") == {"Aerial cables": 1}, \
        "the migration asked the provider for the table's feature IDs more than once\n" + output


@pytest.mark.parametrize("mode", ["disabled", "buffered"])
def test_with_the_transactions_off_or_in_a_buffered_group_every_read_keeps_every_cable(tmp_path, mode):
    """With the transactions off, and in a buffered transaction group, each read has a reader of its own: the
    second read takes nothing from the first, the index holds every cable and the migration changes every row,
    as before."""
    if mode == "buffered" and not hasattr(QgsProject, "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    result, output = _run(tmp_path, mode)
    assert result["plain"] == N, output
    assert result["indexed"] == ALL, output
    assert result["storable"] is True, output
    assert result["tips"] == ["Optical"] and result["optical"] == N, output
