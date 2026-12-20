"""'Cut infrastructure' keeps the cable's identity and all its parts.

v1.7.0's Cut deleted the line and added two halves, each with a FiberQ ID of its own: every slack loop, fibre
break, relation and pass-through element named a feature that was gone. Each half also kept the line's whole slack
total (65 m of loops became 130 m), and a multipart line lost every part but the one with the most vertices.

Now the part that is not shorter keeps the feature: its feature number, its FiberQ ID and every attribute. The
other part is added as a new feature with every attribute, a FiberQ ID of its own bound to it, and a feature number
of its own at the save. Each part's slack total is its own loops, a hand-typed remainder staying on the part that
keeps the feature; a FiberQ ID another feature holds too leaves all of the slack there, while a copy of the cables
in another data source, such as the Preview Map's, does not count. A new part that would break a NOT NULL or UNIQUE
rule of the data source refuses the cut before anything is written. The cut is one edit command and never saves;
in an automatic transaction group, QGIS's Undo, Redo and Undo of it leave the cable as it was.

The tests drive the tool's own ``_split_feature_at_point`` on GeoPackage layers in QgsProject.instance(), which the
tool reads, and the automatic-group case and the cut in every transaction mode in child processes, with the plugin
started as QGIS starts it. The tests at the bottom cover the length fields a cut part is given. Those were measured
planar and then written into every length-ish field, so a 291 m route part stored 291.34 *kilometres* and a cut
cable's total lost its slack.
"""
import contextlib
import os
import sqlite3

import pytest
from qgis.core import (
    QgsVectorLayer, QgsField, QgsFeature, QgsGeometry, QgsPointXY,
    QgsVectorFileWriter, QgsCoordinateTransformContext,
    QgsCoordinateReferenceSystem, QgsProject,
)
from qgis.PyQt.QtCore import QVariant

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Niš latitude in EPSG:3857: a 400 map-unit line is 291.34 m on the ground.
X, Y = 2437000.0, 5365000.0

CABLE_FIELDS = ("field=naziv:string&field=od:string&field=do:string&field=duzina_m:double&field=slack_m:double"
                "&field=total_len_m:double&field=fiberq_uuid:string")
SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                "&field=cable_layer_id:string&field=cable_fid:integer&field=fiberq_uuid:string"
                "&field=cable_uuid:string")

#: The cable's slack loops: (distance from the cable's start in map units, metres). A cut at 160 leaves the first
#: two on the 40 % part, the new one, and the other two on the 60 % part, which keeps the cable.
LOOPS = ((0.0, 20.0), (100.0, 5.0), (250.0, 30.0), (400.0, 10.0))


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch):
    """Every test starts with an empty trust registry: an ID another test left trusted, or bound to a feature,
    would change what a save here keeps."""
    from collections import OrderedDict

    from fiberq.utils import uuid_utils
    monkeypatch.setattr(uuid_utils, "_trusted", OrderedDict(), raising=False)
    monkeypatch.setattr(uuid_utils, "_sourced", set(), raising=False)
    monkeypatch.setattr(uuid_utils, "_bound", {}, raising=False)


@pytest.fixture(autouse=True)
def canvas_not_rendering(qgis_canvas):
    """pytest-qgis's canvas draws the layers of QgsProject.instance() in a worker thread; a draw of a GeoPackage
    a test has just written can leave the test's own connection unable to read it (tests/test_cable_links.py)."""
    qgis_canvas.setRenderFlag(False)
    yield
    qgis_canvas.setRenderFlag(True)


class _Bar:
    def __init__(self):
        self.messages = []

    def pushInfo(self, *a):
        self.messages.append(str(a[-1]))

    pushWarning = pushSuccess = pushCritical = pushInfo


class _Iface:
    """What the tool reads of QGIS's iface: the canvas, the message bar and the active layer."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.bar = _Bar()

    def mapCanvas(self):
        return self.canvas

    def messageBar(self):
        return self.bar

    def activeLayer(self):
        return None


@pytest.fixture
def instance(qgis_app):
    """QgsProject.instance(), which the tool reads, emptied around the test, in EPSG:3857 on a real ellipsoid."""
    from fiberq.utils.measure import clear_cache
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    project.setEllipsoid("EPSG:7030")
    clear_cache()
    yield project
    project.clear()
    clear_cache()


@pytest.fixture
def tool(qgis_canvas):
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    return InfrastructureCutTool(_Iface(qgis_canvas))


def _feature(layer, geometry, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    return feature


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


def _street(x0=0.0, x1=400.0, y=0.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(X + x0, Y + y), QgsPointXY(X + x1, Y + y)])


def _cable_layer(project, path, name="Underground cables", uuid="u-c1", slack=0.0, geometry=None, kind="LineString"):
    """A cable table of the GeoPackage at ``path`` with the one cable C-1 (fid 1), from pole P-1 to pole P-2."""
    from fiberq.utils.measure import ground_length
    geometry = geometry or _street()
    probe = QgsVectorLayer("LineString?crs=EPSG:3857", "probe", "memory")
    metres = ground_length(geometry, probe, project=project)
    _table(path, name.replace(" ", "_"), kind, CABLE_FIELDS,
           [(geometry, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": metres, "slack_m": slack,
                        "total_len_m": metres + (slack or 0.0), "fiberq_uuid": uuid})])
    return _open(project, path, name.replace(" ", "_"), name)


def _loops(project, path, cables, loops=LOOPS):
    """The slack loops of C-1 in the slack table of the same GeoPackage, named by its pair and its FiberQ ID."""
    _table(path, "Optical_slack", "Point", SLACK_FIELDS,
           [(QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + 2.0)),
             {"tip": "Terminal", "duzina_m": metres, "lokacija": "Objekat", "strana": "od",
              "cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": "u-c1", "fiberq_uuid": "s-%d" % i})
            for i, (x, metres) in enumerate(loops)])
    return _open(project, path, "Optical_slack", "Optical slack")


def _cut(tool, layer, x, y=0.0, fid=1):
    return tool._split_feature_at_point(layer, layer.getFeature(fid), QgsPointXY(X + x, Y + y))


def _rows(layer):
    """{fid: feature} of the layer, read through its edit buffer."""
    return {feature.id(): feature for feature in layer.getFeatures()}


def _parts(rows, fid=1):
    """The part that kept feature ``fid``, and the new one."""
    assert fid in rows, "the cut deleted the line and added two new features: %s" % sorted(rows)
    others = [feature for key, feature in rows.items() if key != fid]
    assert len(others) == 1, sorted(rows)
    return rows[fid], others[0]


def _ground(layer, feature, project):
    from fiberq.utils.measure import ground_length
    return ground_length(feature.geometry(), layer, project=project)


# ---------------------------------------------------------------------------
# The line a click finds
# ---------------------------------------------------------------------------

def test_in_degrees_a_click_finds_the_nearer_of_two_cables_2_m_apart(instance, tool, monkeypatch):
    """Two cables along one street in EPSG:4326 at 44.81 N, 2 m apart, the farther one read first (fid 1): a click
    0.5 m from the nearer one finds the nearer one, and the cross sits on it. QGIS's closest-segment search counts a
    segment within 1e-4 map units as at distance 0 unless told otherwise, about 11 m north-south in degrees: both
    cables were 0 from the click, and the one read first, the farther, was found and cut."""
    instance.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    layer = QgsVectorLayer("LineString?crs=EPSG:4326&field=naziv:string", "Underground cables", "memory")
    rows = [(QgsGeometry.fromPolylineXY([QgsPointXY(20.0, y), QgsPointXY(20.002, y)]), {"naziv": name})
            for y, name in ((44.809982, "far"), (44.81, "near"))]
    assert layer.dataProvider().addFeatures([_feature(layer, geometry, **attrs) for geometry, attrs in rows])[0]
    instance.addMapLayer(layer)
    monkeypatch.setattr(tool, "_map_tol", lambda: 0.0005)
    assert layer.getFeature(1)["naziv"] == "far", "premise: the farther cable is read first"
    found = tool._find_nearest_on_layers(QgsPointXY(20.001, 44.8100045))
    assert found is not None
    _layer, feature, point, distance = found
    assert feature["naziv"] == "near", "the click found the cable 2.5 m away, not the one 0.5 m away"
    assert (round(point.x(), 9), round(point.y(), 9)) == (20.001, 44.81)
    assert distance == pytest.approx(0.0000045)


# ---------------------------------------------------------------------------
# The identity stays on the longer part
# ---------------------------------------------------------------------------

def _gpkg_line_layer(tmp_path):
    """A single-feature GeoPackage LineString layer with a fiberq_uuid value."""
    mem = QgsVectorLayer("LineString?crs=EPSG:3857", "cables", "memory")
    pr = mem.dataProvider()
    pr.addAttributes([QgsField("naziv", QVariant.String),
                      QgsField("fiberq_uuid", QVariant.String)])
    mem.updateFields()
    f = QgsFeature(mem.fields())
    f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, 0), QgsPointXY(10, 0)]))
    f["naziv"] = "c1"
    f["fiberq_uuid"] = "PARENT-UUID"
    pr.addFeature(f)

    path = str(tmp_path / "cables.gpkg")
    opts = QgsVectorFileWriter.SaveVectorOptions()
    opts.driverName = "GPKG"
    opts.layerName = "cables"
    QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), opts)
    uri = f"{path}|layername=cables"
    return QgsVectorLayer(uri, "cables", "ogr"), uri


def test_the_longer_part_keeps_the_feature_and_the_other_gets_a_new_fid_and_id_at_the_save(
        instance, tool, tmp_path):
    """The cut at 3 of a 10 long line: the 7 long part keeps fid 1, its FiberQ ID and its name; the 3 long part is
    saved under a new fid with a FiberQ ID of its own, and the name too: the fid it copied is left to the
    GeoPackage, so the save does not fail on it. The message gives both lengths and says which part kept the ID.
    Both parts used to be new features with new IDs, and the line's fid and ID were gone."""
    from fiberq.utils import uuid_utils

    layer, uri = _gpkg_line_layer(tmp_path)
    assert layer.isValid() and layer.featureCount() == 1
    feat = next(layer.getFeatures())
    assert feat.id() == 1, "premise: the line is feature 1"
    assert tool._split_feature_at_point(layer, feat, QgsPointXY(3, 0))
    assert layer.commitChanges(), f"commit failed (fid collision?): {layer.commitErrors()}"

    reread = QgsVectorLayer(uri, "cables", "ogr")
    feats = {f.id(): f for f in reread.getFeatures()}
    assert sorted(feats) == [1, 2], f"expected the line, fid 1, and a new part: {sorted(feats)}"
    kept, new = feats[1], feats[2]
    assert kept["fiberq_uuid"] == "PARENT-UUID", "the part that keeps the line lost its FiberQ ID"
    assert kept.geometry().length() == pytest.approx(7.0), "the shorter part kept the feature"
    assert new.geometry().length() == pytest.approx(3.0)
    assert new["fiberq_uuid"] != "PARENT-UUID" and not uuid_utils.is_blank(new["fiberq_uuid"])
    assert (kept["naziv"], new["naziv"]) == ("c1", "c1")
    assert tool.iface.bar.messages[-1] == (
        "cables 'c1' (ID 1) was cut: the 7.0 m part keeps its FiberQ ID and the 3.0 m part is a new feature."
        " Save cables to keep the cut, or take it back with QGIS's Undo."), tool.iface.bar.messages


@pytest.mark.parametrize("crs, line, kept, new", [
    ("EPSG:4326", [(20.46, 44.81), (20.4619, 44.81), (20.4619, 44.81162)], "180.0 m", "150.3 m"),
    ("EPSG:3857", [(X, Y), (X, Y + 401.0), (X + 400.0, Y + 401.0)], "291.3 m", "291.0 m"),
], ids=["degrees", "web-mercator"])
def test_the_part_longer_on_the_ground_keeps_the_cable(instance, tool, crs, line, kept, new):
    """An L cut at its corner. In EPSG:4326 at 44.81 N, the east leg is 0.0019 degrees, 150.3 m, and the north leg
    0.00162 degrees, 180.0 m. In EPSG:3857 the north leg is 401 map units, 291.0 m, and the east leg 400, 291.3 m:
    Web Mercator stretches north-south and east-west lengths differently on the ellipsoid. The leg longer on the
    ground keeps C-1's feature and FiberQ ID, and the message's lengths say so. The planar length chose the other
    leg: "the 150.3 m part keeps its FiberQ ID and the 180.0 m part is a new feature"."""
    instance.setCrs(QgsCoordinateReferenceSystem(crs))
    layer = QgsVectorLayer("LineString?crs=%s&%s" % (crs, CABLE_FIELDS), "Underground cables", "memory")
    geometry = QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in line])
    cable = _feature(layer, geometry, naziv="C-1", od="P-1", do="P-2", fiberq_uuid="u-c1")
    assert layer.dataProvider().addFeatures([cable])[0]
    instance.addMapLayer(layer)
    assert tool._split_feature_at_point(layer, layer.getFeature(1), QgsPointXY(*line[1]))
    keep, other = _parts(_rows(layer))
    assert keep["fiberq_uuid"] == "u-c1"
    assert [(round(p.x(), 9), round(p.y(), 9)) for p in keep.geometry().asPolyline()] == [line[1], line[2]]
    assert _ground(layer, keep, instance) > _ground(layer, other, instance)
    said = tool.iface.bar.messages[-1]
    assert "the %s part keeps its FiberQ ID and the %s part is a new feature" % (kept, new) in said, said


def test_a_multipart_cable_keeps_every_part(instance, tool, tmp_path):
    """v1.7.0 walked only the part with the most vertices: a click on the short part found no line, and a cut
    kept that one part. The cut on the two-vertex part keeps both parts, the long one with the feature."""
    geometry = QgsGeometry.fromWkt("MultiLineString ((%f %f, %f %f, %f %f), (%f %f, %f %f))" % (
        X, Y, X + 100.0, Y, X + 300.0, Y, X + 320.0, Y, X + 400.0, Y))
    cables = _cable_layer(instance, str(tmp_path / "multi.gpkg"), geometry=geometry, kind="MultiLineString")
    assert _cut(tool, cables, 360.0), "the click on the two-vertex part found no line to cut"
    kept, new = _parts(_rows(cables))
    assert kept.geometry().constGet().numGeometries() == 2, kept.geometry().asWkt()
    assert new.geometry().constGet().numGeometries() == 1, new.geometry().asWkt()
    assert kept.geometry().length() + new.geometry().length() == pytest.approx(380.0)
    assert new.geometry().length() == pytest.approx(40.0)


@pytest.mark.parametrize("stored, kept_slack", [(65.0, 40.0), (80.0, 55.0)])
def test_each_part_s_slack_total_is_its_own_loops(instance, tool, tmp_path, stored, kept_slack):
    """Loops of 20, 5, 30 and 10 m; the cut at 40 % leaves 25 m on the new part. Each half used to keep the whole
    total, 65 m becoming 130 m. A hand-typed 15 m beyond the loops stays on the part that keeps the cable. Both
    parts keep every attribute, ``od`` and ``do`` included, and each total is its length plus its slack."""
    path = str(tmp_path / "network.gpkg")
    cables = _cable_layer(instance, path, slack=stored)
    _loops(instance, path, cables)
    assert _cut(tool, cables, 160.0)
    rows = _rows(cables)
    assert sum(f["slack_m"] for f in rows.values()) == pytest.approx(stored), \
        "the parts' slack totals do not add up to the cable's"
    kept, new = _parts(rows)
    assert kept["slack_m"] == pytest.approx(kept_slack), "the part that keeps the cable"
    assert new["slack_m"] == pytest.approx(25.0), "the new part"
    for part in (kept, new):
        assert (part["naziv"], part["od"], part["do"]) == ("C-1", "P-1", "P-2")
        assert part["duzina_m"] == pytest.approx(_ground(cables, part, instance))
        assert part["total_len_m"] == pytest.approx(part["duzina_m"] + part["slack_m"])
    assert cables.commitChanges(), cables.commitErrors()
    saved = {f["fiberq_uuid"]: f["slack_m"] for f in cables.getFeatures()}
    assert sorted(saved.values()) == sorted([kept_slack, 25.0]) and saved["u-c1"] == pytest.approx(kept_slack)


@pytest.fixture
def hooked(instance):
    """The FiberQ ID sweep, the cable reference keeping and the dispatcher that runs them at every save, as
    initGui wires them."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync
    from fiberq.core.link_sync import LinkSync

    hooks = [IdentitySync(instance), LinkSync(instance)]
    for hook in hooks:
        hook.attach()
    dispatch = CommitDispatch(instance, hooks)
    dispatch.attach()
    yield instance
    dispatch.detach()
    for hook in hooks:
        hook.detach()


def _paste(layer, fid):
    """QGIS's Paste Features of one feature into its own layer: its attributes by name, never fid, one command."""
    original = layer.getFeature(fid)
    copy = QgsFeature(layer.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for name in layer.fields().names():
        if name != "fid":
            copy.setAttribute(name, original[name])
    copy.setAttribute("naziv", "pasted")
    layer.beginEditCommand("Features pasted")
    assert layer.addFeature(copy)
    layer.endEditCommand()
    return copy


def test_the_new_part_keeps_its_id_when_qgis_pastes_a_copy_of_it_before_the_save(hooked, tool, tmp_path):
    """The new part's FiberQ ID is bound to it: a QGIS copy of it pasted before the save gets an ID of its own at
    the save, and the new part keeps its own (guard; mutant: the new part's ID is not bound to it)."""
    cables = _cable_layer(hooked, str(tmp_path / "network.gpkg"))
    assert _cut(tool, cables, 160.0)
    _kept, new = _parts(_rows(cables))
    value = new["fiberq_uuid"]
    _paste(cables, new.id())
    assert cables.commitChanges(), cables.commitErrors()
    ids = {str(f["naziv"]) + "/" + str(f.id()): str(f["fiberq_uuid"]) for f in cables.getFeatures()}
    pasted = [uuid for key, uuid in ids.items() if key.startswith("pasted/")]
    assert value in ids.values(), "the new part lost its FiberQ ID to the paste: %s" % ids
    assert pasted and pasted[0] != value, "the paste kept the new part's FiberQ ID: %s" % ids
    assert "u-c1" in ids.values() and len(set(ids.values())) == 3, ids


def test_a_cable_with_no_fiberq_id_gets_one_of_its_own_on_the_part_that_keeps_it(instance, tool, tmp_path):
    """A blank FiberQ ID: the part that keeps the cable gets an ID in the same edit, one FiberQ does not vouch for
    (an existing feature's new ID is checked at its save like any other); the new part gets its own, bound to it.
    The message does not say the part kept an ID the cable did not have. Both parts used to be new features."""
    from fiberq.utils import uuid_utils

    cables = _cable_layer(instance, str(tmp_path / "network.gpkg"), uuid=None)
    assert _cut(tool, cables, 160.0)
    kept, new = _parts(_rows(cables))
    assert not uuid_utils.is_blank(kept["fiberq_uuid"]), "the part that keeps the cable has no FiberQ ID"
    assert not uuid_utils.is_trusted(kept["fiberq_uuid"]), "FiberQ vouches for the ID it gave an existing feature"
    assert new["fiberq_uuid"] != kept["fiberq_uuid"]
    assert uuid_utils.carrier(new["fiberq_uuid"]) == (cables.id(), new.id())
    assert cables.undoStack().count() == 1, "the ID was given in an edit of its own"
    said = tool.iface.bar.messages[-1]
    assert said.startswith("Underground cables 'C-1' (ID 1) was cut: the "), said
    assert " m part keeps the feature and the " in said and "FiberQ ID" not in said, said


@pytest.mark.parametrize("other", ["copy", "duplicate"])
def test_a_copy_in_another_data_source_does_not_hold_the_slack_back_but_a_real_duplicate_does(
        instance, tool, tmp_path, other):
    """The Preview Map's copy of the cables holds every FiberQ ID under the same layer name in another data source:
    the slack is shared out as without it. An Aerial cables feature holding the same ID is a real duplicate (B4):
    the part that keeps the ID keeps all of the slack, and the message names the other holder."""
    path = str(tmp_path / "network.gpkg")
    cables = _cable_layer(instance, path, slack=65.0)
    _loops(instance, path, cables)
    if other == "copy":
        _cable_layer(instance, str(tmp_path / "copy.gpkg"), slack=65.0)
    else:
        _cable_layer(instance, str(tmp_path / "aerial.gpkg"), name="Aerial cables", geometry=_street(y=500.0))
    assert _cut(tool, cables, 160.0)
    rows = _rows(cables)
    expected = (40.0, 25.0) if other == "copy" else (65.0, 0.0)
    assert sorted(f["slack_m"] for f in rows.values()) == pytest.approx(sorted(expected))
    kept, new = _parts(rows)
    assert (kept["slack_m"], new["slack_m"]) == pytest.approx(expected)
    named = [m for m in tool.iface.bar.messages if "also used by 'Aerial cables' feature 1" in m]
    assert bool(named) is (other == "duplicate"), tool.iface.bar.messages


def test_a_tool_built_without_the_plugin_cuts_and_promises_no_move_at_the_save(instance, tool, tmp_path):
    """Cut infrastructure built without the plugin, as a script can build it, has no queue of cut cables: the cut
    is made and the slack shared out, 40 and 25, the message says nothing of the loops following the parts, and
    the save leaves every loop naming C-1 (guard; mutant: a cut taken as queued without the queue)."""
    path = str(tmp_path / "network.gpkg")
    cables = _cable_layer(instance, path, slack=65.0)
    _loops(instance, path, cables)
    assert _cut(tool, cables, 160.0)
    kept, new = _parts(_rows(cables))
    assert (kept["slack_m"], new["slack_m"]) == pytest.approx((40.0, 25.0))
    said = tool.iface.bar.messages[-1]
    assert said.endswith(" Save Underground cables to keep the cut, or take it back with QGIS's Undo."), said
    assert cables.commitChanges(), cables.commitErrors()
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        named = set(db.execute('SELECT cable_layer_id, cable_fid, cable_uuid FROM "Optical_slack"'))
    assert named == {(cables.id(), 1, "u-c1")}, named


def test_a_tool_built_without_the_plugin_counts_a_pasted_copy_of_a_saved_cable(instance, tool, tmp_path):
    """Built without the plugin, the tool has no FiberQ ID sweep, and nothing gives a copy waiting in the session
    an ID of its own at the save: the cut of saved C-1 beside a pasted copy of it keeps all 65 m on the part that
    keeps the ID and names the copy, which the save leaves holding C-1's ID (guard; mutant: the copy left out with
    no sweep)."""
    path = str(tmp_path / "network.gpkg")
    cables = _cable_layer(instance, path, slack=65.0)
    assert cables.startEditing()
    _paste(cables, 1)
    copy = next(f.id() for f in cables.getFeatures() if f["naziv"] == "pasted")
    assert _cut(tool, cables, 160.0)
    said = tool.iface.bar.messages[-1]
    assert said.startswith("Underground cables 'C-1' (ID 1) was cut, but its FiberQ ID is also used by"
                           " 'Underground cables' feature %d, so all of its slack" % copy), said
    assert cables.commitChanges(), cables.commitErrors()
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        saved = sorted(db.execute('SELECT naziv, fiberq_uuid, slack_m FROM "Underground_cables"'))
    assert [(name, uuid) for name, uuid, _slack in saved if uuid == "u-c1"] == [("C-1", "u-c1"), ("pasted", "u-c1")]
    assert sorted(slack for name, _uuid, slack in saved if name == "C-1") == pytest.approx([0.0, 65.0])


def test_a_new_part_that_would_break_a_unique_column_is_refused_before_anything_is_written(
        instance, tool, tmp_path):
    """The GeoPackage keeps cable names unique: the new part would copy the name, and its save would fail. The
    cut is refused, nothing is written, and the message names the column. v1.7.0 cut, and its save deleted the
    cable and added neither half, leaving the table without it."""
    path = str(tmp_path / "network.gpkg")
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_street(), {"naziv": "C-1", "duzina_m": 291.34, "slack_m": 0.0, "total_len_m": 291.34,
                         "fiberq_uuid": "u-c1"})])
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute('CREATE UNIQUE INDEX cable_names ON "Underground_cables"(naziv)')
        db.commit()
    cables = _open(instance, path, "Underground_cables", "Underground cables")
    before = cables.getFeature(1).geometry().asWkt()
    assert not _cut(tool, cables, 160.0), "the cut went through"
    assert [f.id() for f in cables.getFeatures()] == [1]
    assert cables.getFeature(1).geometry().asWkt() == before
    assert not cables.isModified() and cables.undoStack().count() == 0
    assert any("would break a rule of Underground cables (naziv:" in m for m in tool.iface.bar.messages), (
        tool.iface.bar.messages)


# ---------------------------------------------------------------------------
# A line added in the edit session before a column was added to its layer's data source
# ---------------------------------------------------------------------------

def _added_before_a_column(project, name, fields, values, column=None):
    """The memory line layer ``name`` with the columns ``fields`` (its URI's ``field=`` list), holding the saved
    line R, in edit mode; ``column`` (a QgsField) added in the edit session, if given; the line N (0 0, 10 0, 20 0)
    added there with ``values`` and left unsaved: (layer, N)."""
    layer = QgsVectorLayer("LineString?crs=EPSG:3857&" + fields, name, "memory")
    saved = _feature(layer, QgsGeometry.fromWkt("LineString (0 50, 20 50)"))
    assert layer.dataProvider().addFeatures([saved])[0]
    project.addMapLayer(layer)
    assert layer.startEditing()
    if column is not None:
        assert layer.addAttribute(column)
    line = _feature(layer, QgsGeometry.fromWkt("LineString (0 0, 10 0, 20 0)"), **values)
    assert layer.addFeature(line)
    return layer, line


def _lengths(layer, name=None):
    """The length in map units of each line of ``layer``, or of each one named ``name``, sorted."""
    return sorted(round(f.geometry().length(), 3) for f in layer.getFeatures() if name is None or f["naziv"] == name)


def _cut_at_12(tool, layer, fid):
    """The cut of feature ``fid`` of ``layer`` at (12, 0), with a cross 1 map unit wide."""
    tool._map_tol = lambda: 1.0
    return tool._split_feature_at_point(layer, layer.getFeature(fid), QgsPointXY(12.0, 0.0))


@pytest.mark.parametrize("name, fields", [
    ("Lines", "field=naziv:string"),
    ("Underground cables", CABLE_FIELDS.replace("&field=fiberq_uuid:string", "")),
])
def test_a_line_added_before_its_layer_got_a_fiberq_id_column_is_cut(instance, tool, name, fields):
    """N is added in the edit session of a line layer with no FiberQ ID column, a cable layer or another, and left
    unsaved; FiberQ then adds the column to the layer's data source (``ensure_uuid_field``), and N is cut 12 m along
    its 20. N is cut: the 12 m part keeps the feature, the 8 m part is a new feature with a FiberQ ID of its own,
    the message says so, and the save keeps both parts. QGIS 3.22 hands out N's values one short then, and the Cut
    stopped with an error (KeyError); QGIS 3.40, 4.2 and 4.4 hand them out with a blank at the end."""
    from fiberq.utils.uuid_utils import ensure_uuid_field, is_blank
    layer, line = _added_before_a_column(instance, name, fields, {"naziv": "N"})
    assert ensure_uuid_field(layer) and layer.fields().indexOf("fiberq_uuid") >= 0, "premise: the column was added"
    assert _cut_at_12(tool, layer, line.id()), tool.iface.bar.messages[-1:]
    assert tool.iface.bar.messages[-1] == (
        "%s 'N' (ID %d) was cut: the 12.0 m part keeps the feature and the 8.0 m part is a new feature. Save %s to"
        " keep the cut, or take it back with QGIS's Undo." % (name, line.id(), name))
    assert (_lengths(layer), _lengths(layer, "N")) == ([8.0, 12.0, 20.0], [8.0, 12.0])
    new = [f for f in layer.getFeatures() if f.id() < 0 and f.id() != line.id()]
    assert len(new) == 1 and not is_blank(new[0]["fiberq_uuid"]), "the new part has no FiberQ ID of its own"
    assert layer.undoStack().count() == 2, "the add of N and the cut, one edit command each"
    assert layer.commitChanges(), layer.commitErrors()
    assert (_lengths(layer), _lengths(layer, "N")) == ([8.0, 12.0, 20.0], [8.0, 12.0])


def test_a_line_added_before_its_layer_got_a_name_column_is_cut(instance, tool):
    """N is added in the edit session of a line layer with a ``tip`` column only and left unsaved; a ``naziv``
    column, which names a line in the Cut's messages, is then added to the layer's data source, and N is cut 12 m
    along its 20. N is cut, and the message names it by its layer and fid, as a line with no name. QGIS 3.22 hands
    out N's values one short then, and the Cut stopped with an error (KeyError) as it looked for N's name."""
    from fiberq.utils.compat import FieldType, new_field
    layer, line = _added_before_a_column(instance, "Lines", "field=tip:string", {"tip": "t"})
    assert layer.dataProvider().addAttributes([new_field("naziv", FieldType.String)])
    layer.updateFields()
    assert layer.fields().names() == ["tip", "naziv"], "premise: the column was added"
    assert _cut_at_12(tool, layer, line.id()), tool.iface.bar.messages[-1:]
    assert tool.iface.bar.messages[-1] == (
        "Lines (ID %d) was cut: the 12.0 m part keeps the feature and the 8.0 m part is a new feature. Save Lines to"
        " keep the cut, or take it back with QGIS's Undo." % line.id())
    assert _lengths(layer) == [8.0, 12.0, 20.0]


def test_a_line_whose_values_do_not_line_up_with_the_columns_is_cut_only_once_saved(instance, tool):
    """The user adds the column ``note`` in the edit session of Lines, then N with a note, and leaves both unsaved;
    FiberQ then adds a FiberQ ID column to the layer's data source, which comes before ``note``. QGIS 3.22 hands out
    N's values as they were, two values for three columns, the note where the FiberQ ID column is: the Cut writes
    nothing and says why. Once Lines is saved, N's values line up with the columns, and N is cut with its note on
    both parts. The Cut stopped with an error (KeyError) halfway through its edit command, with its shape change
    made. QGIS 3.40, 4.2 and 4.4 hand out N's values with a blank at the end, and the test is skipped there."""
    from fiberq.utils.compat import FieldType, new_field
    from fiberq.utils.uuid_utils import ensure_uuid_field, is_blank
    layer, line = _added_before_a_column(instance, "Lines", "field=naziv:string", {"naziv": "N", "note": "kept"},
                                         column=new_field("note", FieldType.String))
    assert ensure_uuid_field(layer)
    assert layer.fields().names() == ["naziv", "fiberq_uuid", "note"], "premise: the column comes before note"
    if layer.getFeature(line.id()).attributeCount() == layer.fields().count():
        pytest.skip("this QGIS hands out N's values with a blank at the end")
    commands = layer.undoStack().count()
    assert not _cut_at_12(tool, layer, line.id()), "the cut went through"
    assert tool.iface.bar.messages[-1] == (
        "A column was added to Lines after Lines 'N' (ID %d), so its values do not line up with the columns until"
        " Lines is saved, and nothing was cut. Save Lines, then cut it." % line.id())
    assert layer.undoStack().count() == commands and _lengths(layer) == [20.0, 20.0]
    assert layer.commitChanges(), layer.commitErrors()
    saved = next(f for f in layer.getFeatures() if f["naziv"] == "N")
    assert (saved["note"], is_blank(saved["fiberq_uuid"])) == ("kept", True), "the save did not line N's values up"
    assert _cut_at_12(tool, layer, saved.id()), tool.iface.bar.messages[-1:]
    assert sorted((str(f["note"]), round(f.geometry().length(), 3)) for f in layer.getFeatures()
                  if f["naziv"] == "N") == [("kept", 8.0), ("kept", 12.0)]


class _Queuing:
    """What the tool reads of the plugin for a cut of a line with no FiberQ ID: its queue of cut cables; no FiberQ
    ID sweep and no FiberQ Undo."""

    def __init__(self, project):
        from fiberq.core.cut_links import PendingCuts
        self.queue = PendingCuts(project)
        self.undo_manager = None

    def pending_cuts(self):
        return self.queue

    def identity_sweep(self):
        return None


def test_a_saved_line_with_no_fiberq_id_takes_the_cut_s_id_in_its_edit_and_nothing_waits(instance, qgis_canvas):
    """R, saved before FiberQ added the FiberQ ID column to the data source of Lines, holds no FiberQ ID; cut, the
    part that keeps it takes the cut's ID in the edit buffer, and nothing waits for the save: the queue connects
    nothing. Guard (mutant: an ID that went into the edit buffer waits too). Only a line added in the edit session,
    a negative feature number, can lack the column's slot, so the cut does not hand R's ID to the queue, which read
    R once more and kept nothing before (mutant: every line with no FiberQ ID handed to the queue)."""
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    from fiberq.utils.uuid_utils import ensure_uuid_field, is_blank
    plugin = _Queuing(instance)
    tool = InfrastructureCutTool(_Iface(qgis_canvas), plugin)
    asked = []

    def late_id(layer, fid, value, before=None):
        asked.append(fid)
        return keep(layer, fid, value, before=before)

    keep, plugin.queue.late_id = plugin.queue.late_id, late_id
    layer, _line = _added_before_a_column(instance, "Lines", "field=naziv:string", {"naziv": "N"})
    assert ensure_uuid_field(layer), "premise: the column was added"
    saved = next(f for f in layer.getFeatures() if f.id() >= 0)
    assert is_blank(saved["fiberq_uuid"]), "premise: R has no FiberQ ID"
    tool._map_tol = lambda: 1.0
    assert tool._split_feature_at_point(layer, saved, QgsPointXY(12.0, 50.0)), tool.iface.bar.messages[-1:]
    assert not is_blank(layer.getFeature(saved.id())["fiberq_uuid"]), "the part that keeps R has no FiberQ ID"
    queue = plugin.queue
    assert (getattr(queue, "_late", {}), queue._layers, queue._project_slots) == ({}, {}, [])
    assert asked == [], "the cut handed the FiberQ ID of R, a saved line, to the queue"


@pytest.mark.parametrize("then", ["remove", "clear", "roll back", "unload"])
def test_the_id_a_cut_gave_a_line_added_before_the_column_waits_only_while_its_edits_can_be_saved(
        instance, qgis_canvas, then):
    """N is added to Lines before FiberQ adds the FiberQ ID column to its data source, and cut: the FiberQ ID the
    cut gave the part that keeps the feature waits for the save, Lines and the project connected. Removing Lines,
    clearing the project, rolling Lines' edits back (editing kept) or unloading FiberQ drops it and disconnects
    everything; after the roll-back a new line of the part's shape is saved with no FiberQ ID. New API (mutants:
    each of the four keeps the ID waiting)."""
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    from fiberq.utils.uuid_utils import ensure_uuid_field, is_blank
    plugin = _Queuing(instance)
    tool = InfrastructureCutTool(_Iface(qgis_canvas), plugin)
    layer, line = _added_before_a_column(instance, "Lines", "field=naziv:string", {"naziv": "N"})
    assert ensure_uuid_field(layer), "premise: the column was added"
    assert _cut_at_12(tool, layer, line.id()), tool.iface.bar.messages[-1:]
    queue = plugin.queue
    assert is_blank(layer.getFeature(line.id())["fiberq_uuid"]), "premise: the edit buffer dropped the cut's ID"
    assert (list(queue._late), list(queue._layers), bool(queue._project_slots)) == ([layer.id()], [layer.id()], True)
    if then == "remove":
        instance.removeMapLayer(layer.id())
    elif then == "clear":
        instance.clear()
    elif then == "roll back":
        assert layer.rollBack(False)
    else:
        queue.detach()
    assert (queue._late, queue._layers, queue._project_slots) == ({}, {}, []), then
    if then == "roll back":
        assert layer.addFeature(_feature(layer, QgsGeometry.fromWkt("LineString (0 0, 10 0, 12 0)"), naziv="N2"))
        assert layer.commitChanges(), layer.commitErrors()
        assert sorted((f["naziv"], is_blank(f["fiberq_uuid"])) for f in layer.getFeatures() if f["naziv"]) == [
            ("N2", True)], "the roll-back kept the cut's ID waiting"


# ---------------------------------------------------------------------------
# An automatic transaction group: QGIS's Undo, Redo and Undo of a cut
# ---------------------------------------------------------------------------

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

for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.addons.infrastructure_cut import InfrastructureCutTool
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils.measure import ground_length

PATH = os.path.join(os.getcwd(), "network.gpkg")
X, Y = 2437000.0, 5365000.0
LINES = []


def say(*a):
    LINES.append(" ".join(str(x) for x in a))
    print(*a, flush=True)


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
if hasattr(project, "setTransactionMode"):
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
else:
    project.setAutoTransaction(True)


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


CABLE_FIELDS = @@CABLE_FIELDS@@
SLACK_FIELDS = @@SLACK_FIELDS@@
LINE = QgsGeometry.fromPolylineXY([QgsPointXY(X, Y), QgsPointXY(X + 200.0, Y), QgsPointXY(X + 400.0, Y)])
METRES = ground_length(LINE, QgsVectorLayer("LineString?crs=EPSG:3857", "probe", "memory"), project=project)
table("Underground_cables", "LineString", CABLE_FIELDS,
      [(LINE, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": METRES, "slack_m": 65.0,
               "total_len_m": METRES + 65.0, "fiberq_uuid": "u-c1"})])
table("Optical_slack", "Point", SLACK_FIELDS,
      [(QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + 2.0)),
        {"tip": "Terminal", "duzina_m": metres, "lokacija": "Objekat", "strana": "od", "cable_fid": 1,
         "cable_uuid": "u-c1", "fiberq_uuid": "s-%d" % x})
       for x, metres in ((0, 20.0), (100, 5.0), (250, 30.0), (400, 10.0))])


def on_disk():
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
        return [list(row) for row in db.execute(
            'SELECT fid, naziv, od, "do", duzina_m, slack_m, total_len_m, fiberq_uuid FROM "Underground_cables" '
            'ORDER BY fid')]


BEFORE = on_disk()

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()

slack = QgsVectorLayer("%s|layername=Optical_slack" % PATH, "Optical slack", "ogr")
cables = QgsVectorLayer("%s|layername=Underground_cables" % PATH, "Underground cables", "ogr")
for layer in (slack, cables):
    assert layer.isValid(), layer.name()
    project.addMapLayer(layer)


def state():
    return sorted([f.id(), f["fiberq_uuid"], round(f.geometry().length(), 6), f["slack_m"]]
                  for f in cables.getFeatures())


assert cables.startEditing()
tool = InfrastructureCutTool(plugin.iface, plugin)
cut = tool._split_feature_at_point(cables, cables.getFeature(1), QgsPointXY(X + 160.0, Y))
CUT = state()
say("cut", cut, CUT)
stack = cables.undoStack()
say("stack", stack.count(), stack.index())
stack.undo()
UNDONE = state()
say("undo", UNDONE)
stack.redo()
REDONE = state()
say("redo", REDONE)
stack.undo()
say("undo", state(), "stack", stack.count(), stack.index())
saved = cables.commitChanges()
say("save", saved, cables.commitErrors())
for layer in (slack, cables):
    if layer.isEditable():
        layer.rollBack()
reread = QgsVectorLayer("%s|layername=Underground_cables" % PATH, "reread", "ogr")
GEOMETRIES = [f.geometry().asWkt(3) for f in reread.getFeatures()]
print("RESULT " + json.dumps({"cut": cut, "after_cut": CUT, "undone": UNDONE, "redone": REDONE, "saved": saved,
                              "before": BEFORE, "after": on_disk(), "geometries": GEOMETRIES,
                              "line": LINE.asWkt(3), "lines": LINES}), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def test_qgis_undo_redo_undo_of_a_cut_in_an_automatic_group_saves_the_cable_as_it_was(tmp_path):
    """In an automatic transaction group, with the plugin started as QGIS starts it: cut, then QGIS's Undo, Redo
    and Undo, then save. The file holds the cable as it was, every value the same; the redo gave the new part
    back with the FiberQ ID the cut gave it (guard; mutant: the length update's live path writes in an automatic
    group, which QGIS's Undo after the Redo then does not take back)."""
    script = tmp_path / "cut_undo.py"
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CABLE_FIELDS@@", repr(CABLE_FIELDS))
                      .replace("@@SLACK_FIELDS@@", repr(SLACK_FIELDS)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    assert result["cut"] is True and len(result["after_cut"]) == 2, output
    assert result["redone"] == result["after_cut"], "the redo did not give the cut back as it was\n" + output
    assert len(result["undone"]) == 1, output
    assert result["saved"] is True, output
    before, after = result["before"], result["after"]
    assert len(after) == 1, "the cut was saved\n" + output
    assert after[0][:4] == before[0][:4] and after[0][7] == before[0][7], output
    assert after[0][4:7] == pytest.approx(before[0][4:7], rel=1e-9), (
        "the cable's lengths or slack changed\n" + output)
    assert result["geometries"] == [result["line"]], output


# ---------------------------------------------------------------------------
# Every transaction mode, with the plugin started as QGIS starts it
# ---------------------------------------------------------------------------

#: Ordinary edit buffers, an automatic transaction group (``autoTransaction`` on QGIS 3.22) and a buffered one
#: (QGIS 3.26 on).
MODES = ["plain", "auto", "buffered"]

MODES_DRIVER = r'''
import contextlib
import json
import os
import sqlite3
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]
MODE = @@MODE@@
CASES = @@CASES@@

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsField, QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer,
                       QgsVectorLayerJoinInfo)
from qgis.PyQt.QtCore import QVariant

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.addons.infrastructure_cut import InfrastructureCutTool
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils.errors import OperationErrors, commit_and_take_ids
from fiberq.utils.uuid_utils import bind_carriers, generate_uuid

X, Y = 2437000.0, 5365000.0
CABLE_FIELDS = @@CABLE_FIELDS@@
CABLE = {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": 291.34, "slack_m": 0.0, "total_len_m": 291.34,
         "fiberq_uuid": "u-c1"}
LINE = QgsGeometry.fromPolylineXY([QgsPointXY(X, Y), QgsPointXY(X + 200.0, Y), QgsPointXY(X + 400.0, Y)])

project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
if MODE == "auto":
    if hasattr(project, "setTransactionMode"):
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
elif MODE == "buffered":
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
SAID = []
bar = plugin.iface.messageBar()
for _kind in ("pushWarning", "pushSuccess", "pushInfo", "pushCritical", "pushMessage"):
    setattr(bar, _kind, lambda *a, **k: SAID.append(str(a[-1]) if a else ""))
tool = InfrastructureCutTool(plugin.iface, plugin)


def table(path, name, geometry, fields, rows):
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields) if geometry != "None" else "None?" + fields,
                         name, "memory")
    feats = []
    for geom, attrs in rows:
        feat = QgsFeature(mem.fields())
        if geom is not None:
            feat.setGeometry(geom)
        for key, value in attrs.items():
            feat.setAttribute(key, value)
        feats.append(feat)
    assert mem.dataProvider().addFeatures(feats)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(path):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    layer = QgsVectorLayer("%s|layername=%s" % (path, name), name.replace("_", " "), "ogr")
    assert layer.isValid(), name
    return layer


def on_disk(path):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return [list(row) for row in db.execute(
            'SELECT fid, naziv, fiberq_uuid FROM "Underground_cables" ORDER BY fid')]


def shapes(path):
    """The cables' geometries as the GeoPackage holds them, in hex, by fid."""
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return {str(fid): shape for fid, shape in db.execute('SELECT fid, hex(geom) FROM "Underground_cables"')}


def lay(cables):
    """C-L, 400 map units along y = 300, added, saved and recorded as Lay cable adds a cable: a FiberQ ID FiberQ
    makes, bound to the cable, the save that gives it its fid, then FiberQ Undo's record."""
    laid = QgsFeature(cables.fields())
    laid.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(X, Y + 300.0), QgsPointXY(X + 400.0, Y + 300.0)]))
    for key, value in CABLE.items():
        laid.setAttribute(key, value)
    laid.setAttribute("naziv", "C-L")
    laid.setAttribute("fiberq_uuid", generate_uuid())
    assert cables.startEditing(), "the lay's session"
    assert cables.addFeature(laid), "the lay's add"
    bind_carriers(cables, [laid])
    errors = OperationErrors("Lay cable")
    assert commit_and_take_ids(cables, [laid], errors), errors.message()
    plugin.undo_manager.record_add(cables, laid)
    return laid


RESULTS = {}
for case in CASES:
    folder = os.path.join(os.getcwd(), case)
    os.makedirs(folder)
    path = os.path.join(folder, "network.gpkg")
    cables = table(path, "Underground_cables", "LineString", CABLE_FIELDS, [(LINE, CABLE)])
    layers = [cables]
    if case == "join":
        layers.append(table(path, "cable_types", "None", "field=code:string&field=name:string",
                            [(None, {"code": "C-1", "name": "G.652D"})]))
    project.addMapLayers(layers)
    if case == "length":
        assert cables.addExpressionField("$length", QgsField("len_v", QVariant.Double)) >= 0
    elif case == "on_length":
        assert cables.addExpressionField('"duzina_m" * 2', QgsField("twice", QVariant.Double)) >= 0
    elif case == "join":
        join = QgsVectorLayerJoinInfo()
        join.setJoinLayer(layers[1])
        join.setJoinFieldName("code")
        join.setTargetFieldName("naziv")
        assert cables.addJoin(join)
    target, at = 1, QgsPointXY(X + 160.0, Y)
    if case in ("undo", "undo_taken_back"):
        target, at = lay(cables).id(), QgsPointXY(X + 160.0, Y + 300.0)
    elif case == "trigger":
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TRIGGER no_new_cable BEFORE INSERT ON "Underground_cables" '
                       "BEGIN SELECT RAISE(ABORT, 'no new cable'); END")
            db.commit()
    shape = shapes(path)
    before = len(SAID)
    assert cables.startEditing()
    cut = tool._split_feature_at_point(cables, cables.getFeature(target), at)
    undone = None
    if case == "undo":
        undone = plugin.undo_manager.undo()
    elif case == "undo_taken_back":
        cables.undoStack().undo()
        undone = plugin.undo_manager.undo()
    saved = cables.commitChanges()
    errors = list(cables.commitErrors())
    held = sorted(f["naziv"] for f in cables.getFeatures())
    buffer = cables.editBuffer()
    waiting = len(buffer.addedFeatures()) if buffer is not None else 0
    for layer in layers:
        if layer.isEditable():
            layer.rollBack()
    RESULTS[case] = {"cut": cut, "undone": undone, "saved": saved, "errors": errors, "said": SAID[before:],
                     "held": held, "waiting": waiting, "disk": on_disk(path),
                     "shape_kept": shapes(path).get(str(target)) == shape[str(target)]}
    project.removeMapLayers([layer.id() for layer in layers])
print("RESULT " + json.dumps(RESULTS), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _in_mode(tmp_path, mode, cases):
    """Run ``cases`` of MODES_DRIVER in one child process in the transaction mode ``mode``, each on a GeoPackage
    of its own: ``({case: what it saw}, the child's output)``."""
    if mode == "buffered" and not hasattr(QgsProject(), "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    script = tmp_path / "cut_in_mode.py"
    script.write_text(MODES_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode))
                      .replace("@@CASES@@", repr(list(cases))).replace("@@CABLE_FIELDS@@", repr(CABLE_FIELDS)),
                      encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    return result, output


@pytest.mark.parametrize("mode", MODES)
def test_a_layer_with_a_column_qgis_works_out_is_cut_and_saved_in_every_mode(tmp_path, mode):
    """A virtual field on the line's length (``$length``), one on ``duzina_m``, which the length update rewrites at
    the shape change, and a join to a table of the same GeoPackage with all its fields: the cut is made and saved,
    both parts are on disk, the part that keeps the cable with its FiberQ ID and the new part with an ID of its own.
    The Cut wrote every value that changed, a column QGIS works out itself too, and QGIS refused the write: "the
    layer refused the change (the new value of len_v)". The joined table's own key, unique there, read as a rule of
    the cable layer: "The new part would break a rule of Underground cables (cable types_fid: value is not
    unique)". v1.7.0 cut all three."""
    result, output = _in_mode(tmp_path, mode, ["length", "on_length", "join"])
    refused = {case: seen["said"] for case, seen in sorted(result.items()) if seen["cut"] is not True}
    assert not refused, "%s\n%s" % (refused, output)
    for case, seen in sorted(result.items()):
        assert seen["saved"] is True, "%s: %s\n%s" % (case, seen["errors"], output)
        disk = seen["disk"]
        assert [row[:2] for row in disk] == [[1, "C-1"], [2, "C-1"]], "%s: %s" % (case, disk)
        assert disk[0][2] == "u-c1" and disk[1][2] not in (None, "", "u-c1"), "%s: %s" % (case, disk)


@pytest.mark.parametrize("mode", MODES)
def test_every_mode_saves_a_cut_keeps_a_cable_whose_new_part_is_refused_and_answers_fiberq_undo(tmp_path, mode):
    """Each case on a GeoPackage of its own, in one child process with the plugin started as QGIS starts it. A cut
    is made and saved: the part that keeps C-1 under its fid and FiberQ ID, the new part with an ID of its own. A
    trigger of the GeoPackage refuses every INSERT into the cable table, with ordinary edit buffers and in an
    automatic transaction group: in the group the insert of the new part reaches the file at the cut, which says
    that the layer refused the new part and takes the whole edit back, the cable unchanged in the file; with
    ordinary edit buffers the cut is made in the edit buffer, and the save is refused with the new part still
    waiting there. C-L, added and recorded as Lay cable does it, then cut: FiberQ Undo removes nothing and says that
    the feature was cut in two, and the save keeps both parts; once QGIS's Undo took the cut back, FiberQ Undo
    removes the whole of C-L, and the save leaves C-1 alone. Guards (mutants: the refused cut's edit kept, the cut
    note not written, the cut taken as standing once QGIS's Undo took it back)."""
    cases = ["cut_save", "undo", "undo_taken_back"] + (["trigger"] if mode != "buffered" else [])
    result, output = _in_mode(tmp_path, mode, cases)
    cut_save = result["cut_save"]
    assert (cut_save["cut"], cut_save["saved"]) == (True, True), output
    assert [row[:2] for row in cut_save["disk"]] == [[1, "C-1"], [2, "C-1"]], output
    assert cut_save["disk"][0][2] == "u-c1" and cut_save["disk"][1][2] not in (None, "", "u-c1"), output

    trigger = result.get("trigger")
    if mode == "auto":
        assert (trigger["cut"], trigger["saved"], trigger["shape_kept"]) == (False, True, True), output
        assert trigger["said"] == ["Cutting failed: the layer refused the change (the new part)."], output
        assert (trigger["held"], trigger["disk"]) == (["C-1"], [[1, "C-1", "u-c1"]]), output
    elif mode == "plain":
        assert (trigger["cut"], trigger["saved"]) == (True, False), output
        assert any("no new cable" in error for error in trigger["errors"]), output
        assert (trigger["held"], trigger["waiting"]) == (["C-1", "C-1"], 1), output

    undo = result["undo"]
    assert (undo["cut"], undo["undone"], undo["saved"]) == (True, False, True), output
    assert undo["said"][-1] == (
        "Cut infrastructure has cut the feature FiberQ recorded in Underground cables in two since, so nothing was"
        " removed: take the cut back with QGIS's Undo before you save, or delete both parts yourself"), output
    assert [row[1] for row in undo["disk"]] == ["C-1", "C-L", "C-L"], output

    taken_back = result["undo_taken_back"]
    assert (taken_back["cut"], taken_back["undone"], taken_back["saved"]) == (True, True, True), output
    assert taken_back["disk"] == [[1, "C-1", "u-c1"]], output


#: The cases of LATE_DRIVER, "<memory|gpkg>-<cables|lines>-<what is done>": N, added before the layer's data source
#: got the FiberQ ID column, then cut 12 m along its 20 (cut), and the part that kept the feature cut again 5 m along
#: (recut), the cut taken back with QGIS's Undo (undocut), not cut (nocut), cut beside D, another such line of the
#: shape of the part the cut keeps (dup), cut after M, a copy of N cut the same, and the part that kept N deleted
#: (twins), or cut, the edits rolled back (editing kept) and a new line of that shape added (rollback); or cut, and
#: then the part that kept the feature edited before the save: its first vertex moved 3 m back (reshape), a vertex
#: added at 11 m (addvertex), or the part moved 5 m aside (movefeat); or the cut taken back with QGIS's Undo and
#: made again with its Redo (undoredo), or cut beside D and taken back with QGIS's Undo (undodup); or the cut taken
#: back by hand, the part's end moved back onto N's end and the new part deleted, each in an edit command, as QGIS's
#: tools make them (back); or the part that kept the feature cut again 5 m along and that later cut taken back with
#: QGIS's Undo (againundone), then the first cut too (bothundone), and the first cut made again with QGIS's Redo
#: (firstredone); or the cut taken back by hand with the part's end moved back inside an edit command after a nested
#: one ended in it (afterinner), or by a script, the line's shape set back and the new part deleted with no edit
#: command (nocommand), or with the part's end moved back with no edit command and the new part deleted in one
#: (baremove), or taken back by hand and then both edits undone and redone with QGIS's Undo and Redo (handredone);
#: or, in one edit command, the part's end moved back onto N's end, a vertex of R moved and the part's end moved back
#: to the cut, and that command undone and redone with QGIS's Undo and Redo (toandfro); or the cut taken back with
#: QGIS's Undo and then N moved 3 m aside and back with no edit command (undoshift), or a vertex of R moved, so that
#: the cut cannot be made again, and N's end moved 5 m on and back by hand (undothenhand); or a vertex of N moved
#: before the cut, and then the Undo panel's jump two steps back and two forward (paneljump), or QGIS's Undo twice
#: and Redo once (undoundoredo). A memory layer is in no transaction group.
LATE_CASES = {
    "plain": ["memory-cables-cut", "gpkg-cables-cut", "memory-lines-cut", "gpkg-lines-cut", "memory-cables-recut",
              "gpkg-lines-recut", "memory-cables-nocut", "memory-cables-undocut", "gpkg-cables-undocut",
              "memory-cables-dup", "gpkg-cables-dup", "memory-cables-twins", "memory-lines-rollback",
              "gpkg-lines-rollback", "memory-cables-reshape", "gpkg-cables-addvertex", "gpkg-lines-movefeat",
              "memory-lines-reshape", "memory-cables-undoredo", "gpkg-lines-undoredo", "memory-cables-undodup",
              "memory-cables-back", "gpkg-lines-back", "memory-cables-againundone", "memory-cables-bothundone",
              "memory-cables-firstredone", "memory-cables-afterinner", "gpkg-lines-nocommand", "memory-cables-baremove",
              "memory-cables-handredone", "gpkg-lines-handredone", "memory-cables-toandfro",
              "memory-cables-undoshift", "memory-cables-undothenhand", "memory-cables-paneljump",
              "gpkg-lines-undoundoredo"],
    "auto": ["memory-cables-cut", "gpkg-cables-cut", "gpkg-lines-cut", "memory-cables-addvertex",
             "gpkg-cables-reshape"],
    "buffered": ["memory-cables-cut", "gpkg-cables-cut", "gpkg-lines-cut", "memory-cables-undocut",
                 "gpkg-cables-dup", "memory-lines-rollback", "gpkg-lines-rollback", "memory-cables-movefeat",
                 "gpkg-cables-reshape", "gpkg-lines-addvertex", "gpkg-cables-undoredo", "gpkg-cables-undodup",
                 "gpkg-cables-back", "gpkg-cables-againundone", "gpkg-cables-bothundone", "gpkg-cables-firstredone",
                 "gpkg-cables-afterinner", "gpkg-cables-nocommand", "gpkg-cables-baremove", "gpkg-cables-handredone",
                 "gpkg-cables-toandfro", "gpkg-cables-undoshift", "gpkg-cables-undothenhand",
                 "gpkg-cables-paneljump", "gpkg-cables-undoundoredo"],
}

LATE_DRIVER = r'''
import json
import os
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]
MODE = @@MODE@@
CASES = @@CASES@@

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsMessageLog, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
import fiberq.addons.infrastructure_cut as cut_module
import fiberq.core.cut_links as cut_links
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils.uuid_utils import ensure_uuid_field, is_blank

# Each call of the queue's slot for a layer's undo stack, where the queue has one.
MOVED = []
if hasattr(cut_links.PendingCuts, "_stack_moved"):
    _stack_moved = cut_links.PendingCuts._stack_moved

    def stack_moved(self, *args):
        MOVED.append(args)
        return _stack_moved(self, *args)

    cut_links.PendingCuts._stack_moved = stack_moved

project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
if MODE == "auto":
    if hasattr(project, "setTransactionMode"):
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)
elif MODE == "buffered":
    project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
tool = cut_module.InfrastructureCutTool(plugin.iface, plugin)
tool._map_tol = lambda: 1.0

# The FiberQ ID each cut gives the part that keeps the feature of a line with none.
GIVEN = []
_fresh = cut_module.fresh_uuid


def fresh():
    GIVEN.append(_fresh())
    return GIVEN[-1]


cut_module.fresh_uuid = fresh
SAID = []
PROBE = "FiberQ test: can the message log be watched here?"


def listen():
    # The lines of the "FiberQ UUID" log tab, on the first signal that delivers a line logged here: QGIS 4.0 and
    # 4.2 deliver one on messageReceivedWithFormat alone, 3.22 to 3.44 on the three-argument messageReceived (the
    # qgis_log fixture of tests/test_feature_links.py).
    log = QgsApplication.messageLog()
    signals = [log.messageReceivedWithFormat] if hasattr(log, "messageReceivedWithFormat") else []
    try:
        signals.append(log.messageReceived[str, str, Qgis.MessageLevel])
    except (AttributeError, KeyError):
        pass
    for signal in signals:
        heard = []

        def probe(message, tag, level, *_format):
            heard.append(message)

        signal.connect(probe)
        QgsMessageLog.logMessage(PROBE, "FiberQ tests", Qgis.MessageLevel.Info)
        signal.disconnect(probe)
        if PROBE in heard:
            signal.connect(lambda message, tag, level, *_format: SAID.append(message)
                           if "FiberQ ID column existed" in message else None)
            return True
    return False


assert listen(), "no signal delivered a line logged through QgsMessageLog.logMessage"
FIELDS = {"cables": ("Underground cables", @@CABLE_FIELDS@@), "lines": ("Lines", "field=naziv:string")}


def layer_of(folder, kind, which):
    name, fields = FIELDS[which]
    mem = QgsVectorLayer("LineString?crs=EPSG:3857&" + fields, name, "memory")
    saved = QgsFeature(mem.fields())
    saved.setGeometry(QgsGeometry.fromWkt("LineString (0 50, 20 50)"))
    saved.setAttribute("naziv", "R")
    assert mem.dataProvider().addFeatures([saved])[0]
    if kind == "memory":
        return mem
    path = os.path.join(folder, "lines.gpkg")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "lines"
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    layer = QgsVectorLayer(path + "|layername=lines", name, "ogr")
    assert layer.isValid()
    return layer


def add(layer, name, wkt):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt(wkt))
    feature.setAttribute("naziv", name)
    assert layer.addFeature(feature)
    return feature


def lines(layer, given):
    # Each line but R: [name, length, its FiberQ ID: "given" (the cut's), "blank" or "own"].
    found = []
    for feature in layer.getFeatures():
        if feature["naziv"] != "R":
            value = feature["fiberq_uuid"]
            held = "blank" if is_blank(value) else ("given" if str(value) == given else "own")
            found.append([str(feature["naziv"]), round(feature.geometry().length(), 3), held])
    return sorted(found)


RESULTS = {}
for case in CASES:
    kind, which, action = case.split("-")
    folder = os.path.join(os.getcwd(), case)
    os.makedirs(folder)
    layer = layer_of(folder, kind, which)
    project.addMapLayer(layer)
    assert layer.startEditing()
    line = add(layer, "N", "LineString (0 0, 10 0, 20 0)")
    if action in ("dup", "undodup"):
        add(layer, "D", "LineString (0 0, 10 0, 12 0)")
    elif action == "twins":
        twin = add(layer, "M", "LineString (0 0, 10 0, 20 0)")
    assert ensure_uuid_field(layer) and layer.fields().indexOf("fiberq_uuid") >= 0, "premise: the column was added"
    if action in ("paneljump", "undoundoredo"):
        layer.beginEditCommand("Vertex moved")
        assert layer.moveVertex(0.0, 1.0, line.id(), 0)
        layer.endEditCommand()
    cut, given = None, None
    if action == "twins":
        assert tool._split_feature_at_point(layer, layer.getFeature(twin.id()), QgsPointXY(12.0, 0.0))
    if action != "nocut":
        cut = tool._split_feature_at_point(layer, layer.getFeature(line.id()), QgsPointXY(12.0, 0.0))
        given = GIVEN[-1]
    if action in ("recut", "againundone", "bothundone", "firstredone"):
        cut = tool._split_feature_at_point(layer, layer.getFeature(line.id()), QgsPointXY(5.0, 0.0))
        given = GIVEN[-1]
        for _undone in range({"recut": 0, "againundone": 1, "bothundone": 2, "firstredone": 2}[action]):
            layer.undoStack().undo()
        if action == "firstredone":
            layer.undoStack().redo()
    elif action == "twins":
        assert layer.deleteFeature(line.id())
    elif action in ("undocut", "undoredo", "undodup", "undoshift", "undothenhand"):
        layer.undoStack().undo()
        if action == "undoredo":
            layer.undoStack().redo()
        elif action == "undoshift":
            for dy in (3.0, -3.0):
                moved = layer.translateFeature(line.id(), 0.0, dy)
                assert int(getattr(moved, "value", moved)) == 0, moved
        elif action == "undothenhand":
            layer.beginEditCommand("Vertex moved")
            assert layer.moveVertex(0.0, 51.0, [f.id() for f in layer.getFeatures() if f["naziv"] == "R"][0], 0)
            layer.endEditCommand()
            for x in (25.0, 20.0):
                layer.beginEditCommand("Vertex moved")
                assert layer.moveVertex(x, 0.0, line.id(), 2)
                layer.endEditCommand()
    elif action == "paneljump":
        index = layer.undoStack().index()
        layer.undoStack().setIndex(index - 2)
        layer.undoStack().setIndex(index)
    elif action == "undoundoredo":
        for step in ("undo", "undo", "redo"):
            getattr(layer.undoStack(), step)()
    elif action in ("reshape", "addvertex", "movefeat"):
        layer.beginEditCommand(action)
        if action == "reshape":
            assert layer.moveVertex(-3.0, 0.0, line.id(), 0)
        elif action == "addvertex":
            assert layer.insertVertex(11.0, 0.0, line.id(), 2)
        else:
            moved = layer.translateFeature(line.id(), 0.0, 5.0)
            assert int(getattr(moved, "value", moved)) == 0, moved
        layer.endEditCommand()
    elif action in ("back", "handredone", "afterinner", "baremove"):
        if action != "baremove":
            layer.beginEditCommand("outer" if action == "afterinner" else "Vertex moved")
        if action == "afterinner":
            layer.beginEditCommand("inner")
            layer.endEditCommand()
        assert layer.moveVertex(20.0, 0.0, line.id(), 2)
        if action != "baremove":
            layer.endEditCommand()
        layer.beginEditCommand("Features deleted")
        assert layer.deleteFeatures([f.id() for f in layer.getFeatures() if f["naziv"] == "N" and f.id() != line.id()])
        layer.endEditCommand()
        if action == "handredone":
            for step in ("undo", "undo", "redo", "redo"):
                getattr(layer.undoStack(), step)()
    elif action == "toandfro":
        layer.beginEditCommand("Vertex moved")
        assert layer.moveVertex(20.0, 0.0, line.id(), 2)
        assert layer.moveVertex(0.0, 51.0, [f.id() for f in layer.getFeatures() if f["naziv"] == "R"][0], 0)
        assert layer.moveVertex(12.0, 0.0, line.id(), 2)
        layer.endEditCommand()
        layer.undoStack().undo()
        layer.undoStack().redo()
    elif action == "nocommand":
        assert layer.changeGeometry(line.id(), QgsGeometry.fromWkt("LineString (0 0, 10 0, 20 0)"))
        assert layer.deleteFeatures([f.id() for f in layer.getFeatures() if f["naziv"] == "N" and f.id() != line.id()])
    elif action == "rollback":
        assert layer.rollBack(False)
        add(layer, "N2", "LineString (0 0, 10 0, 12 0)")
    before = len(SAID)
    saved = layer.commitChanges()
    pending = plugin.pending_cuts()
    seen = {"cut": cut, "saved": saved, "errors": list(layer.commitErrors()), "said": SAID[before:],
            "lines": lines(layer, given), "held": [bool(getattr(pending, "_late", None)), bool(pending._layers),
                                                    bool(pending._project_slots)]}
    if kind == "gpkg":
        seen["disk"] = lines(QgsVectorLayer(layer.source(), "disk", "ogr"), given)
    # An edit after the save moves the layer's undo stack: the queue no longer hears it.
    calls = len(MOVED)
    if layer.isEditable() or layer.startEditing():
        add(layer, "Z", "LineString (0 90, 5 90)")
        layer.rollBack()
    seen["held"].append(len(MOVED) > calls)
    RESULTS[case] = seen
    project.removeMapLayer(layer.id())
print("RESULT " + json.dumps(RESULTS), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _late_in_mode(tmp_path, mode):
    """Run LATE_CASES[mode] in one child process in the transaction mode ``mode``, with the plugin started as QGIS
    starts it: ``({case: what it saw}, the child's output)``."""
    if mode == "buffered" and not hasattr(QgsProject(), "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    script = tmp_path / "late_id.py"
    script.write_text(LATE_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@MODE@@", repr(mode))
                      .replace("@@CASES@@", repr(LATE_CASES[mode])).replace("@@CABLE_FIELDS@@", repr(
                          CABLE_FIELDS.replace("&field=fiberq_uuid:string", ""))), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    return result, output


_WITHOUT = ("{layer}: {count} feature(s) added before the FiberQ ID column existed are saved without one; they get it"
            " when the project is next opened.")
_GAVE = ("{layer}: gave 1 feature(s) their own FiberQ ID after the save (the part a cut kept of a line added before"
         " the FiberQ ID column existed).")


@pytest.mark.parametrize("mode", MODES)
def test_a_line_added_before_the_fiberq_id_column_keeps_the_cut_s_id_on_the_part_that_keeps_it(tmp_path, mode):
    """N is added to a cable layer, or to Lines, in memory or in a GeoPackage, in an edit session before FiberQ adds
    the FiberQ ID column to the layer's data source (``ensure_uuid_field``), and cut 12 m along its 20
    (LATE_CASES). The part that keeps the feature gets the FiberQ ID the cut gave it, on disk too, and the new part
    its own; cut again, it gets the ID of its latest cut. The edit buffer dropped the cut's write, and the save left
    the part with none (the 12 m part blank); on a cable layer with ordinary edit buffers the FiberQ ID sweep said in
    the "FiberQ UUID" log tab that it was saved without one, where a line now says that it got its ID after the
    save. A GeoPackage in an automatic transaction group takes the cut's write at once. Nothing is written when the cut
    was taken back with QGIS's Undo, when another line of the part's shape has no FiberQ ID either, when the part
    another cut kept of a copy of the line has its shape while the part this cut kept was deleted, or when the edits
    were rolled back and a new line of that shape added; the log's counts of lines saved without one stay true then.
    The queue lets go of every layer and of the project. Guards: the cases of the cut taken back, of D, of M and of
    the roll-back pass on the commit before (mutants: the part's shape not compared, one of several such lines
    written, a line two parts waiting match written, a roll-back that keeps the ID waiting, the parts the sweep left
    out not said); so do the GeoPackage in an automatic transaction group and the line not cut. The part gets its ID
    too when a vertex of it was moved or added, or the part moved, before the save: the shape that waits follows the
    part's edits. Before, the save left it blank then (reshape, addvertex, movefeat). While the line has its shape
    from before the cut again, after QGIS's Undo of the cut, nothing is written for the part, also beside D, which
    has the shape the cut left, and once QGIS's Redo gives it the cut's shape again, it gets its ID. Before, the
    save wrote the cut's ID on D then (undodup; mutant: the shape of a part that waits parked looked for at the
    save). Guards: the cut taken back and made again passes on the commit before (mutant: a part that waits once
    the cut was taken back never follows again); the cut taken back fails when the part follows every edit (mutant:
    the restored line gets the cut's ID). Mutant: no edit followed, the cases of the edits fail. A cut taken back by
    hand, the part's end moved back onto N's end and the new part deleted, is no Undo of QGIS's, which runs outside
    an edit command: the part follows, and the line N is saved with the cut's ID, where before it waited parked as
    after QGIS's Undo, and N was saved blank (back; mutant: a part parked whether an edit command runs or not, as
    before; the cut taken back with QGIS's Undo fails when the part is never parked). The part that kept N cut again
    and that later cut taken back with QGIS's Undo has the shape the first cut left: it follows it, and the save
    gives it its ID, where before the later cut had taken that shape for the line's shape before a cut, the part
    waited parked, and N's 12 m part was saved blank (againundone; mutants: a later cut keeps neither the shape before
    the first cut nor the shapes the earlier cuts left, as before, or keeps those shapes alone). With the first cut
    taken back too, N is saved blank (bothundone; mutant: a part never parked), and once QGIS's Redo makes the first
    cut again, the part follows the shape that cut left and gets its ID (firstredone; mutant: a later cut keeps the
    shape before the first cut alone, as before for the shapes the earlier cuts left). A cut taken back outside an edit
    command waits parked only until the layer's undo stack next moves, and then the part follows unless the stack's
    index fell, as QGIS's Undo lowers it (``PendingCuts._stack_moved``, new). So N is saved with the cut's ID, where
    before it waited parked and N was saved blank, when the part's end was moved back inside an edit command after a
    nested one ended in it (afterinner), when a script set the line's shape back with no edit command (nocommand), when
    the part's end was moved back with no edit command (baremove), and when the cut taken back by hand was then undone
    and redone with QGIS's Undo and Redo (handredone). Mutant: a part parked outside an edit command never follows, as
    before: these four fail. N is saved blank, as after QGIS's Undo of the cut alone, when after that Undo N was moved
    aside and back with no edit command (undoshift), or a vertex of R was moved, so that the cut cannot be made again,
    and N's end moved on and back by hand (undothenhand), and when QGIS's Undo took back the cut and a vertex of N moved
    before it, and its Redo made that move again (undoundoredo) (mutants: a part parked outside an edit command always
    follows; one already parked waits for the stack too). The Undo panel's jump back over the cut and forward again
    gives the part its ID (paneljump), and so does a command that moves the part's end onto N's end and back, undone and
    redone (toandfro; mutant: an edit of the part leaves the wait of an earlier edit in place). Guards: these five pass
    on the commit before. After the save the queue no longer hears the layer's undo stack (mutant: the stack's slot
    never disconnected)."""
    result, output = _late_in_mode(tmp_path, mode)
    for case, seen in sorted(result.items()):
        kind, which, action = case.split("-")
        layer = "Lines" if which == "lines" else "Underground cables"
        where = "%s in %s mode: %s\n%s" % (case, mode, seen, output)
        assert (seen["saved"], seen["cut"]) == (True, None if action == "nocut" else True), where
        swept = mode == "plain" and which == "cables"
        if action in ("cut", "recut", "reshape", "addvertex", "movefeat", "undoredo", "againundone", "firstredone",
                      "paneljump", "toandfro"):
            parts = [["N", 5.0, "own"], ["N", 7.0, "given"], ["N", 8.0, "own"]] if action == "recut" else [
                ["N", 8.0, "own"], ["N", {"reshape": 15.0, "paneljump": 12.05}.get(action, 12.0), "given"]]
            assert seen["lines"] == sorted(parts), where
            waited = not (mode == "auto" and kind == "gpkg")
            assert seen["said"] == ([_GAVE.format(layer=layer)] if waited else []), where
        elif action in ("nocut", "undocut", "bothundone", "undoshift", "undothenhand", "undoundoredo"):
            assert seen["lines"] == [["N", 20.05 if action == "undoundoredo" else 20.0, "blank"]], where
            assert seen["said"] == ([_WITHOUT.format(layer=layer, count=1)] if swept else []), where
        elif action in ("back", "afterinner", "nocommand", "baremove", "handredone"):
            assert seen["lines"] == [["N", 20.0, "given"]], where
            assert seen["said"] == [_GAVE.format(layer=layer)], where
        elif action == "twins":
            assert seen["lines"] == [["M", 8.0, "own"], ["M", 12.0, "blank"], ["N", 8.0, "own"]], where
            assert seen["said"] == [_WITHOUT.format(layer=layer, count=1)], where
        elif action in ("dup", "undodup"):
            assert seen["lines"] == ([["D", 12.0, "blank"], ["N", 8.0, "own"], ["N", 12.0, "blank"]]
                                     if action == "dup" else [["D", 12.0, "blank"], ["N", 20.0, "blank"]]), where
            counts = [int(said.split(": ")[1].split(" ")[0]) for said in seen["said"]]
            assert sum(counts) == (2 if swept else 0), where
            assert seen["said"] == [_WITHOUT.format(layer=layer, count=count) for count in counts], where
        else:
            assert seen["lines"] == [["N2", 12.0, "blank"]] and seen["said"] == [], where
        assert seen.get("disk", seen["lines"]) == seen["lines"], where
        assert seen["held"] == [False, False, False, False], where


# ---------------------------------------------------------------------------
# The length fields of a cut part
# ---------------------------------------------------------------------------

def _fiberq_project():
    """QgsProject.instance() configured the way the cut tool reads it.

    The tool resolves the project itself, so this one test has to use the
    singleton. The ellipsoid matters: the cut used to measure with
    ``QgsProject.ellipsoid()`` raw, which on a fresh project is the string
    'NONE' and silently means map units -- 37% long in Web Mercator here.
    """
    from fiberq.utils.measure import clear_cache
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    project.setEllipsoid("EPSG:7030")
    clear_cache()
    return project


def _line_layer(project, name, fields, attrs):
    """A one-feature line layer at Niš latitude, 400 map units long."""
    layer = QgsVectorLayer("LineString?crs=EPSG:3857", name, "memory")
    layer.dataProvider().addAttributes([QgsField(f, QVariant.Double) for f in fields])
    layer.updateFields()
    feat = QgsFeature(layer.fields())
    feat.setGeometry(QgsGeometry.fromPolylineXY(
        [QgsPointXY(2437000, 5365000), QgsPointXY(2437400, 5365000)]))
    for key, value in attrs.items():
        feat.setAttribute(key, value)
    layer.dataProvider().addFeatures([feat])
    project.addMapLayer(layer)
    return layer, feat


def test_a_cut_route_part_stores_kilometres_in_the_kilometre_field(qgis_app, qgis_iface):
    """The second half of the old bug: metres were written into ``duzina_km``.

    ``_norm`` strips non-letters, so 'duzina_km' matched the 'duzina' token and
    a 291 m part was stored as 291.34 km. Manual QA step 10 is this assertion.
    """
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    from fiberq.utils.measure import clear_cache, ground_length

    project = _fiberq_project()
    layer, feat = _line_layer(project, "Route", ["duzina", "duzina_km"],
                              {"duzina": 999.0, "duzina_km": 999.0})
    try:
        InfrastructureCutTool(qgis_iface)._update_length_fields(layer, feat)

        metres = ground_length(feat.geometry(), layer, project=project)
        assert metres == pytest.approx(291.3, abs=0.5), "ellipsoidal, not planar"
        assert feat["duzina"] == pytest.approx(metres)
        assert feat["duzina_km"] == pytest.approx(round(metres / 1000.0, 2))
    finally:
        project.clear()
        clear_cache()


def test_a_cut_cable_part_keeps_its_slack_in_the_total(qgis_app, qgis_iface):
    """The first half: 'total_len_m' matched the 'len' token and was clobbered.

    The part's total is its own length *plus* the slack it carries, and the
    slack itself is the user's number -- never rewritten.
    """
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    from fiberq.utils.measure import clear_cache, ground_length

    project = _fiberq_project()
    layer, feat = _line_layer(project, "Underground cables",
                              ["duzina_m", "slack_m", "total_len_m"],
                              {"duzina_m": 999.0, "slack_m": 20.0, "total_len_m": 999.0})
    try:
        InfrastructureCutTool(qgis_iface)._update_length_fields(layer, feat)

        metres = ground_length(feat.geometry(), layer, project=project)
        assert feat["duzina_m"] == pytest.approx(metres)
        assert feat["slack_m"] == pytest.approx(20.0)
        assert feat["total_len_m"] == pytest.approx(metres + 20.0)
    finally:
        project.clear()
        clear_cache()


def test_a_cut_part_of_a_foreign_layer_still_gets_metres(qgis_app, qgis_iface):
    """The tool cuts any line layer, and those are measured too -- correctly.

    FiberQ has no schema for someone else's table, so the field names are the
    only clue: a name ending in 'km' gets kilometres, everything else metres,
    and the measurement is ellipsoidal either way.
    """
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    from fiberq.utils.measure import clear_cache, ground_length

    project = _fiberq_project()
    layer, feat = _line_layer(project, "my_ducts", ["length_m", "duzina_km"],
                              {"length_m": 999.0, "duzina_km": 999.0})
    try:
        InfrastructureCutTool(qgis_iface)._update_length_fields(layer, feat)

        metres = ground_length(feat.geometry(), layer, project=project)
        assert feat["length_m"] == pytest.approx(round(metres, 3))
        assert feat["duzina_km"] == pytest.approx(round(metres / 1000.0, 2))
    finally:
        project.clear()
        clear_cache()
