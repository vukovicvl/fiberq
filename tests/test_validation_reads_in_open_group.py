# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate's rule A3 (an element near no cable and no route) reads every element while QGIS reads the same table.

In an automatic transaction group (``autoTransaction`` on QGIS 3.22) whose edit session is open, every read of a
GeoPackage table goes through one reader the transaction's connection shares, and the map render reads the tables
while FiberQ reads them (tests/test_steady_reads.py). A3 read each element layer whole: a read cut short leaves out
the stranded elements it did not reach, and a read that gives a row twice reports that element twice.

Each case runs in a child process, as in tests/test_steady_reads.py, with a second read of the poles forced after
the first row of every read of them, the order that fails: a read of every column, and a read without attributes,
as a render of a simple style or a snapping index asks, which in such a group also blanks the columns of the rows a
read by feature ID gives after it. With the transactions off and in a buffered group every read has a reader of its
own: the same cases report every stranded pole there, as they did before.

A read by feature ID costs much more than the layer's own read on QGIS 3.22, so A3 takes the layer's own read first,
once more when it went wrong, and reads by feature ID only when the second went wrong too
(``steady_reads.every_feature``). The last cases note every read of the poles: with nothing else reading them, and
when the layer's own read gives a stranded pole twice but every pole, A3 does not read them by feature ID and reports
that pole once; when A3's first read gives a pole twice and leaves a stranded one out, as a read moved by another
read of the table does, and the second gives every pole, as when that other read has ended, A3 does not read them by
feature ID either; when every read of the layer's own goes wrong so, A3 reads the poles by feature ID; each time it
reports each stranded pole once.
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

from fiberq.core import validation_manager, validation_rules

PATH = os.path.join(os.getcwd(), "poles.gpkg")
N = 12


def write(mem, name):
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


# Poles p0 to p11, 100 m apart along a line; one aerial cable along the first six, so p6 to p11 are stranded.
poles = QgsVectorLayer("Point?crs=EPSG:3857&field=fiberq_uuid:string", "Poles", "memory")
feats = []
for i in range(N):
    feat = QgsFeature(poles.fields())
    feat.setAttributes(["p%d" % i])
    feat.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(100.0 * i, 0.0)))
    feats.append(feat)
assert poles.dataProvider().addFeatures(feats)[0]
write(poles, "Poles")
cables = QgsVectorLayer("LineString?crs=EPSG:3857&field=fiberq_uuid:string", "Aerial cables", "memory")
cable = QgsFeature(cables.fields())
cable.setAttributes(["c0"])
cable.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(-10.0, 0.0), QgsPointXY(510.0, 0.0)]))
assert cables.dataProvider().addFeatures([cable])[0]
write(cables, "Aerial cables")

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
pole_layer = QgsVectorLayer(PATH + "|layername=Poles", "Poles", "ogr")
cable_layer = QgsVectorLayer(PATH + "|layername=Aerial cables", "Aerial cables", "ogr")
assert pole_layer.isValid() and cable_layer.isValid()
project.addMapLayers([pole_layer, cable_layer])
assert pole_layer.startEditing()
if not MODE.startswith("auto"):
    assert cable_layer.isEditable() or cable_layer.startEditing()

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


def recorded(layer):
    """Each read of ``layer`` noted, by feature ID or not. The layer's own read gives its last row once more at its
    end in "auto_repeat", and gives its first row twice and leaves its last out in "auto_repeat_short": what a read
    that another read of the table moved gives. In "auto_short_once" only the first of the layer's own reads after
    the setup goes wrong so, as when the read that moved it has ended before the next."""
    def getFeatures(*args):
        request = args[0] if args else None
        by_id = isinstance(request, int) or (isinstance(request, QgsFeatureRequest) and request.filterType() in BY_ID)
        READS.append("id" if by_id else "own")
        rows = list(real(layer, *args))
        if rows and not by_id and MODE == "auto_repeat":
            rows = rows + rows[-1:]
        elif rows and not by_id and MODE == "auto_repeat_short":
            rows = rows[:1] + rows[:-1]
        elif rows and not by_id and MODE == "auto_short_once" and STAGE[0] != "setup" and not SHORTENED:
            SHORTENED.append(layer.name())
            rows = rows[:1] + rows[:-1]
        return iter(rows)
    return getFeatures


RESULT = {"mode": MODE}
if MODE in ("auto_quiet", "auto_repeat", "auto_repeat_short", "auto_short_once"):
    pole_layer.getFeatures = recorded(pole_layer)
else:
    # The premise: a plain read of the whole table goes wrong under the forced order (in an automatic group).
    pole_layer.getFeatures = forced(pole_layer)
RESULT["plain"] = [f.id() for f in pole_layer.getFeatures()]
del READS[:]
STAGE[0] = "a3"
rules = [rule for rule in validation_rules.RULES if rule.id == "A3"]
result = validation_manager.run_validation(project, rules=rules)
del pole_layer.getFeatures
RESULT["reads"] = READS
RESULT["shortened"] = SHORTENED
RESULT["errors"] = list(result.rule_errors)
RESULT["a3"] = sorted([issue.fiberq_uuid, issue.feature_id] for issue in result.issues if issue.rule_id == "A3")
RESULT["overlaps"] = len(OVERLAPS)
pole_layer.rollBack()
cable_layer.rollBack()
print("RESULT " + json.dumps(RESULT, default=str), flush=True)
os._exit(0)
'''

N = 12
#: The stranded poles, p6 to p11, with their feature IDs (the GeoPackage numbers the poles from 1).
STRANDED = sorted(["p%d" % i, i + 1] for i in range(6, N))


def _run(tmp_path, mode):
    script = tmp_path / "poles.py"
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    return result, output


@pytest.mark.parametrize("mode", [pytest.param("auto", id="second-read-of-every-column"),
                                  pytest.param("auto_noattr", id="second-read-without-attributes")])
def test_in_an_automatic_group_a3_reports_every_stranded_pole_once(tmp_path, mode):
    """In an automatic transaction group whose session is open, with a second read of the poles after the first
    row of every read of them: the plain read of the poles goes wrong (the premise), and A3 still reports each
    stranded pole once, with its FiberQ ID."""
    result, output = _run(tmp_path, mode)
    assert result["overlaps"], "premise: the reads were overlapped\n" + output
    assert result["plain"] != list(range(1, N + 1)), "premise: the plain read goes wrong\n" + output
    assert result["errors"] == [], output
    assert result["a3"] == STRANDED, "A3 misses stranded poles or reports one twice\n" + output


@pytest.mark.parametrize("mode", [pytest.param("auto_quiet", id="nothing-else-reads"),
                                  pytest.param("auto_repeat", id="a-stranded-pole-given-twice")])
def test_in_an_automatic_group_a3_keeps_a_plain_read_that_gives_every_pole(tmp_path, mode):
    """In an automatic transaction group whose session is open, A3 reads the poles with the layer's own read; when
    it gives every pole, also with a stranded one twice, A3 keeps that read, reports each stranded pole once and
    does not read the poles by feature ID."""
    result, output = _run(tmp_path, mode)
    every = list(range(1, N + 1))
    assert result["plain"] == (every + [N] if mode == "auto_repeat" else every), "premise: the read as asked\n" + output
    assert result["errors"] == [], output
    assert result["a3"] == STRANDED, "A3 misses stranded poles or reports one twice\n" + output
    assert "id" not in result["reads"], "A3 read the poles by feature ID after a read that gave every pole\n" + output


def test_in_an_automatic_group_a3_reads_the_poles_by_feature_id_when_the_plain_read_leaves_one_out(tmp_path):
    """The layer's own read gives the first pole twice and leaves the last, a stranded one, out, each time it reads
    the poles: A3 sees that the feature IDs it gave are not the table's, twice, reads the poles by feature ID, and
    reports each stranded pole once."""
    result, output = _run(tmp_path, "auto_repeat_short")
    assert result["plain"] == [1] + list(range(1, N)), "premise: the read gives a pole twice and leaves one out\n" + output
    assert result["errors"] == [], output
    assert result["a3"] == STRANDED, "A3 misses stranded poles or reports one twice\n" + output
    assert "id" in result["reads"], "A3 kept a read that left a pole out\n" + output


def test_in_an_automatic_group_a3_reads_the_poles_plainly_again_when_the_plain_read_goes_wrong_once(tmp_path):
    """A3's first read of the poles gives the first pole twice and leaves the last, a stranded one, out, and the
    next gives every pole, as when the read of the table that moved the first has ended: A3 reads the poles with the
    layer's own read once more, keeps that read, reports each stranded pole once and does not read the poles by
    feature ID."""
    result, output = _run(tmp_path, "auto_short_once")
    assert result["plain"] == list(range(1, N + 1)) and result["shortened"] == ["Poles"], \
        "premise: A3's first read of the poles goes wrong\n" + output
    assert result["errors"] == [], output
    assert result["a3"] == STRANDED, "A3 misses stranded poles or reports one twice\n" + output
    again = "A3 read the poles by feature ID where a second plain read gives every pole\n"
    assert "id" not in result["reads"], again + output
    assert result["reads"] == ["own", "own"], output


@pytest.mark.parametrize("mode", ["disabled", "buffered"])
def test_with_the_transactions_off_or_in_a_buffered_group_a3_reports_every_stranded_pole_once(tmp_path, mode):
    """With the transactions off, and in a buffered transaction group, each read has a reader of its own: the
    second read takes nothing from the first, and A3 reports each stranded pole once, as before."""
    if mode == "buffered" and not hasattr(QgsProject, "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    result, output = _run(tmp_path, mode)
    assert result["plain"] == list(range(1, N + 1)), output
    assert result["errors"] == [], output
    assert result["a3"] == STRANDED, output
