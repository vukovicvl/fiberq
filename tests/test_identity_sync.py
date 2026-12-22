# SPDX-License-Identifier: GPL-3.0-or-later
"""Copies, split parts and new features get their own FiberQ ID when their layer is saved (WP5-FU-2).

QGIS's own tools copy a feature's ``fiberq_uuid``: Paste Features into the same layer or another FiberQ layer,
and the new part of Split Features, carry the original's; Add Feature leaves it blank. ``core/identity_sync.py``
settles it at the save: the feature that already had the identity keeps it, and every new feature with a copy,
or nothing, gets a new one, when the sweep can name the original; when it cannot, every holder keeps the identity
and Validate rule B4 reports them. FiberQ's own placements and moves keep theirs (the trust registry in
``utils/uuid_utils.py``, which binds the identity to the feature that carries it when the add can wait in an open
session, ranks that feature ahead of any QGIS copy of it, and lets a move stand only while the features it deleted
stay deleted, a feature brought back never given a new identity, also after the moved copy's save; a move from an
unsaved copy names no original); FiberQ Undo follows its own features by fid, through Change element type and the
saves, and never by a copied identity; a holder in a layer whose FiberQ name another data source of the project also
holds does not count when the layer's own data source holds the identity once; in an automatic transaction group the
sweep remembers which features an earlier save of the session settled, and only the ones it read; the features a
save leaves holding an identity beside each other are remembered through a refused save and a cut and paste; and a
feature added before its layer had the identity column is saved without one, which the log says. The bundle export
and import leave out, or keep unattached, the relations and path stops that name an identity two features share,
wherever the two are stored.

The edits run as QGIS's tools make them, each inside an edit command, on memory layers and GeoPackages in a local
project (in QgsProject.instance(), emptied around the test, where Change element type and FiberQ Undo read it); a
GeoPackage is read back from the file. Automatic transaction groups and undo/redo with the hook
attached run in a child process each, with the plugin started as QGIS starts it (``initGui`` with ``FakeIface``):
a crash there takes the process with it. QGIS's own Split stays out of the automatic groups: headless, it hangs
there on QGIS 3.40, 4.2 and 4.4 with no plugin code involved.
"""
import contextlib
import inspect
import json
import logging
import os
import sqlite3
import time

import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
                       QgsLineString, QgsPoint, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

POINT_FIELDS = "field=naziv:string&field=fiberq_uuid:string"
LINE_FIELDS = "field=naziv:string&field=fiberq_uuid:string"


# ---------------------------------------------------------------------------
# Fixtures and QGIS's gestures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def empty_registry(monkeypatch):
    """Every test starts with an empty trust registry, and empty indexes of it. The registry is module state: an ID
    another test left trusted, with its carrier or its check (u-jc1 is in many of them), would change what a move
    here vouches for."""
    from collections import OrderedDict

    from fiberq.utils import uuid_utils
    monkeypatch.setattr(uuid_utils, "_trusted", OrderedDict(), raising=False)
    monkeypatch.setattr(uuid_utils, "_sourced", set(), raising=False)
    monkeypatch.setattr(uuid_utils, "_bound", {}, raising=False)


@pytest.fixture
def project():
    """A local project with a CRS, never QgsProject.instance()."""
    prj = QgsProject()
    prj.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    prj.setEllipsoid("EPSG:7030")
    yield prj
    prj.removeAllMapLayers()


@pytest.fixture
def hooked(project):
    """The FiberQ ID sweep and the dispatcher that runs it at every save, attached as initGui wires them."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync

    sync = IdentitySync(project)
    sync.attach()
    dispatch = CommitDispatch(project, [sync])
    dispatch.attach()
    yield sync
    dispatch.detach()
    sync.detach()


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


def _memory(project, name, geometry, rows):
    """A memory layer named ``name`` holding ``rows`` = [(geometry, naziv, uuid)], added to ``project``."""
    layer = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, POINT_FIELDS), name, "memory")
    assert layer.dataProvider().addFeatures(
        [_feature(layer, geom, naziv=naziv, fiberq_uuid=uuid) for geom, naziv, uuid in rows])[0]
    project.addMapLayer(layer)
    return layer


def _gpkg(project, path, tables):
    """One GeoPackage at ``path`` with ``tables`` = {table: (layer name, geometry, rows)}; the layers, in order.

    Every table is written before any layer opens the file, as QGIS opens a saved one."""
    for table, (name, geometry, rows) in tables.items():
        mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, POINT_FIELDS), table, "memory")
        if rows:
            assert mem.dataProvider().addFeatures(
                [_feature(mem, geom, naziv=naziv, fiberq_uuid=uuid) for geom, naziv, uuid in rows])[0]
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = table
        if os.path.exists(path):
            options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
        written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
        assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    layers = []
    for table, (name, _geometry, _rows) in tables.items():
        layer = QgsVectorLayer("%s|layername=%s" % (path, table), name, "ogr")
        assert layer.isValid(), table
        project.addMapLayer(layer)
        layers.append(layer)
    return layers


def _layers(kind, project, tmp_path, specs):
    """``specs`` = [(name, geometry, rows)] as memory layers, or as tables of one GeoPackage."""
    if kind == "memory":
        return [_memory(project, name, geometry, rows) for name, geometry, rows in specs]
    tables = {name.replace(" ", "_"): (name, geometry, rows) for name, geometry, rows in specs}
    return _gpkg(project, str(tmp_path / "network.gpkg"), tables)


def _ids(layer):
    """``{naziv: fiberq_uuid}`` as saved: a GeoPackage read from its file, a memory layer from its provider."""
    if layer.providerType() == "ogr":
        path, _, table = layer.source().partition("|layername=")
        with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
            return dict(db.execute('SELECT naziv, fiberq_uuid FROM "%s"' % table).fetchall())
    return {f["naziv"]: _text(f["fiberq_uuid"]) for f in layer.dataProvider().getFeatures()}


def _blank(value):
    """No FiberQ ID: None, NULL (a NULL QVariant on QGIS 3) or an empty text. The test's own, so it runs on any
    tree."""
    return value is None or (hasattr(value, "isNull") and value.isNull()) or not str(value).strip()


def _text(value):
    return None if _blank(value) else str(value)


def _paste(source, fids, target):
    """QGIS's Paste Features: the copied attributes by name (never ``fid``), one edit command."""
    copies = []
    for fid in fids:
        original = source.getFeature(fid)
        copy = QgsFeature(target.fields())
        copy.setGeometry(QgsGeometry(original.geometry()))
        for name in target.fields().names():
            if name != "fid" and source.fields().indexOf(name) >= 0:
                copy.setAttribute(name, original[name])
        copies.append(copy)
    target.beginEditCommand("Features pasted")
    for copy in copies:
        assert target.addFeature(copy)
    target.endEditCommand()
    return copies


def _paste_copy(original, target):
    """QGIS's Paste Features of one feature on the clipboard, whose source a Cut may have deleted since."""
    copy = QgsFeature(target.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for name in target.fields().names():
        if name != "fid" and original.fields().indexOf(name) >= 0:
            copy.setAttribute(name, original[name])
    target.beginEditCommand("Features pasted")
    assert target.addFeature(copy)
    target.endEditCommand()
    return copy


def _add(layer, geometry, **attrs):
    """QGIS's Add Feature: one edit command around addFeature, the FiberQ ID left blank."""
    feature = _feature(layer, geometry, **attrs)
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(feature)
    layer.endEditCommand()
    return feature


def _fid(layer, naziv):
    return next(f.id() for f in layer.getFeatures() if f["naziv"] == naziv)


def _save(layer):
    assert layer.commitChanges(), layer.commitErrors()


def _distinct(*layers):
    """Every saved FiberQ ID of ``layers``: none blank, none twice."""
    values = [value for layer in layers for value in _ids(layer).values()]
    assert all(values), values
    assert len(values) == len(set(values)), values
    return values


KINDS = ["memory", "gpkg"]


# ---------------------------------------------------------------------------
# QGIS's own tools, in an ordinary edit buffer
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_a_feature_added_with_qgis_gets_its_own_id_at_the_save(kind, project, hooked, tmp_path):
    (poles,) = _layers(kind, project, tmp_path, [("Poles", "Point", [(_point(0), "P-1", "u-p1")])])
    assert poles.startEditing()
    _add(poles, _point(10), naziv="added")
    _save(poles)
    ids = _ids(poles)
    assert ids["added"], "the new feature was saved with no FiberQ ID"
    assert ids["P-1"] == "u-p1"
    _distinct(poles)


@pytest.mark.parametrize("kind", KINDS)
def test_a_paste_into_the_same_layer_gets_its_own_id(kind, project, hooked, tmp_path):
    (poles,) = _layers(kind, project, tmp_path, [("Poles", "Point", [(_point(0), "P-1", "u-p1")])])
    assert poles.startEditing()
    copy, = _paste(poles, [_fid(poles, "P-1")], poles)
    assert poles.changeAttributeValue(copy.id(), poles.fields().indexOf("naziv"), "copy")
    _save(poles)
    ids = _ids(poles)
    assert ids["P-1"] == "u-p1", "the original lost its FiberQ ID"
    assert ids["copy"] not in (None, "u-p1"), "the pasted copy kept the original's FiberQ ID"


@pytest.mark.parametrize("kind", KINDS)
def test_a_paste_into_another_fiberq_layer_gets_its_own_id(kind, project, hooked, tmp_path):
    poles, tb = _layers(kind, project, tmp_path, [("Poles", "Point", [(_point(0), "P-1", "u-p1")]),
                                                  ("TB", "Point", [(_point(50), "TB-1", "u-tb1")])])
    assert tb.startEditing()
    _paste(poles, [_fid(poles, "P-1")], tb)
    _save(tb)
    assert _ids(poles) == {"P-1": "u-p1"}
    ids = _ids(tb)
    assert ids["TB-1"] == "u-tb1"
    assert ids["P-1"] not in (None, "u-p1"), "the copy in TB kept the pole's FiberQ ID"


@pytest.mark.parametrize("kind", KINDS)
def test_the_new_part_of_a_split_gets_its_own_id(kind, project, hooked, tmp_path):
    """The original fid keeps its FiberQ ID; which geometric half that is differs between QGIS 3.22 and 3.40+."""
    (route,) = _layers(kind, project, tmp_path, [("Route", "LineString", [(_line(), "R-1", "u-r1")])])
    original = _fid(route, "R-1")
    assert route.startEditing()
    route.beginEditCommand("Features split")
    result = route.splitFeatures(QgsLineString([QgsPoint(30, -10), QgsPoint(30, 10)]), False, False)
    route.endEditCommand()
    # QGIS 4.4 answers (result, topology points), the older ones the result alone.
    assert int(result[0] if isinstance(result, tuple) else result) == 0, result
    _save(route)
    if route.providerType() == "ogr":
        reread = QgsVectorLayer(route.source(), "re", "ogr")
        rows = {f.id(): f["fiberq_uuid"] for f in reread.getFeatures()}
    else:
        rows = {f.id(): f["fiberq_uuid"] for f in route.getFeatures()}
    assert len(rows) == 2, rows
    assert rows[original] == "u-r1", "the feature that was there before lost its FiberQ ID"
    others = [value for fid, value in rows.items() if fid != original]
    assert others[0] and others[0] != "u-r1", "the new part kept the original's FiberQ ID"


@pytest.mark.parametrize("order", ["target_first", "source_first"])
def test_cut_and_paste_into_another_layer_keeps_the_id(order, project, hooked, tmp_path):
    """QGIS's Cut deletes the original: a feature deleted in an open session holds nothing."""
    poles, tb = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1"), (_point(5), "P-2", "u-p2")]),
        "TB": ("TB", "Point", [])})
    assert poles.startEditing() and tb.startEditing()
    fid = _fid(poles, "P-1")
    _paste(poles, [fid], tb)
    poles.beginEditCommand("Features cut")
    assert poles.deleteFeature(fid)
    poles.endEditCommand()
    for layer in ((tb, poles) if order == "target_first" else (poles, tb)):
        _save(layer)
    assert _ids(tb) == {"P-1": "u-p1"}, "the moved feature lost its FiberQ ID"
    assert _ids(poles) == {"P-2": "u-p2"}


def test_two_pastes_of_a_cut_feature_keep_its_id_for_rule_b4_to_report(project, hooked, tmp_path):
    """Cut deletes the feature, and each Paste adds a copy of it: no saved feature holds the ID then, neither paste
    is a feature brought back or one FiberQ bound the ID to, so nothing names either paste the original. The sweep
    does not guess: both keep the cut feature's ID, and Validate rule B4 reports the pair."""
    from fiberq.core.identity_sync import find_duplicates

    poles, tb = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")]), "TB": ("TB", "Point", [])})
    assert poles.startEditing() and tb.startEditing()
    fid = _fid(poles, "P-1")
    # Cut puts the feature on the clipboard and deletes it; each Paste then adds a copy of what was cut.
    _paste(poles, [fid], tb)
    _paste(poles, [fid], tb)
    poles.beginEditCommand("Features cut")
    assert poles.deleteFeature(fid)
    poles.endEditCommand()
    _save(poles)
    _save(tb)
    reread = QgsVectorLayer(tb.source(), "re", "ogr")
    values = sorted(str(f["fiberq_uuid"]) for f in reread.getFeatures())
    assert values == ["u-p1", "u-p1"], "the sweep named one of two pastes of a cut feature its original: %r" % values
    assert sorted(find_duplicates(project)) == ["u-p1"], "rule B4 does not see the pair"


def test_a_merge_done_as_the_app_does_keeps_the_id_it_took(project, hooked, tmp_path):
    """QGIS's Merge Selected Features deletes the selected features and adds one new feature with the chosen
    attributes (measured in the desktop on 3.22, 3.40 and 4.2); it never calls mergeFeatures()."""
    (route,) = _gpkg(project, str(tmp_path / "network.gpkg"), {"Route": ("Route", "LineString", [
        (_line(0, 0, 100), "R-1", "u-r1"), (_line(0, 100, 200), "R-2", "u-r2")])})
    one, two = _fid(route, "R-1"), _fid(route, "R-2")
    assert route.startEditing()
    route.beginEditCommand("Merged features")
    assert route.deleteFeatures([one, two])
    assert route.addFeature(_feature(route, _line(0, 0, 200), naziv="R-1", fiberq_uuid="u-r1"))
    route.endEditCommand()
    _save(route)
    assert _ids(route) == {"R-1": "u-r1"}


def test_a_fiberq_placement_keeps_its_id_and_looks_nowhere(project, hooked, tmp_path, monkeypatch):
    """FiberQ's own new identity is trusted: kept at the save with no holder query, and the trust is used up. The
    new feature's ID comes from the edit buffer, which holds it: the save reads nothing through the layer, whose
    first read after the session began cost about as much as the save itself."""
    from fiberq.core import identity_sync
    from fiberq.utils import uuid_utils

    (poles,) = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")])})
    asked = []
    real = identity_sync.holders_of
    monkeypatch.setattr(identity_sync, "holders_of", lambda *a, **k: asked.append(a[1]) or real(*a, **k))
    placed = _feature(poles, _point(20), naziv="placed")
    uuid_utils.set_feature_uuid(placed)
    value = placed["fiberq_uuid"]
    assert uuid_utils.is_trusted(value)
    assert poles.startEditing() and poles.addFeature(placed)
    reads = []
    real_read = poles.getFeatures
    poles.getFeatures = lambda *a, **k: reads.append(a) or real_read(*a, **k)     # this layer object only
    try:
        _save(poles)
    finally:
        del poles.getFeatures
    assert _ids(poles)["placed"] == value
    assert asked == [], "a FiberQ placement was looked for in the project"
    assert reads == [], "the save read the layer for a value its edit buffer holds"
    assert not uuid_utils.is_trusted(value), "the trust was not used up"


@pytest.mark.parametrize("order", ["original_first", "copy_first"])
def test_a_fiberq_add_bound_to_no_feature_and_its_copy_both_keep_the_id(order, project, hooked, tmp_path):
    """A FiberQ ID made for a feature added with no binding, left in the session, and a QGIS paste of that feature
    into another layer. FiberQ's own adds that can wait in a session all bind their ID (the next test), so FiberQ
    vouches here for an ID it cannot name a feature for: nothing tells the two new features apart, and both keep the
    ID, whichever layer is saved first. The one saved first is not named the original at the other's save, since
    that save left the other holding it; it took the ID from the placed feature when the copy was saved first."""
    from fiberq.core.identity_sync import find_duplicates
    from fiberq.utils import uuid_utils

    poles, tb = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")]), "TB": ("TB", "Point", [])})
    assert poles.startEditing() and tb.startEditing()
    placed = _feature(poles, _point(20), naziv="placed")
    uuid_utils.set_feature_uuid(placed)
    value = placed["fiberq_uuid"]
    assert poles.addFeature(placed)
    _paste(poles, [placed.id()], tb)
    for layer in ((poles, tb) if order == "original_first" else (tb, poles)):
        _save(layer)
    assert _ids(poles)["placed"] == value, "the placed feature lost its FiberQ ID to a copy"
    assert _ids(tb)["placed"] == value, "the sweep named the placed feature the original by a guess"
    assert sorted(find_duplicates(project)) == [value], "rule B4 does not see the pair"


def test_a_fiberq_add_left_in_the_session_keeps_its_trust_when_its_copy_is_saved_first(project, hooked, tmp_path,
                                                                                       monkeypatch):
    """``add_and_save(..., save_open_session=False)``, the Objects tools' add, leaves the new feature in the user's
    session, bound to the FiberQ ID it carries. A QGIS paste of it saved first gets its own ID; FiberQ still vouches
    for the original, so the original's own save keeps the ID with no holder query."""
    from fiberq.core import identity_sync
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    poles, tb = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")]), "TB": ("TB", "Point", [])})
    assert poles.startEditing() and tb.startEditing()
    placed = _feature(poles, _point(20), naziv="placed")
    uuid_utils.set_feature_uuid(placed)
    value = placed["fiberq_uuid"]
    errors = OperationErrors("test", None)
    assert add_and_save(poles, [placed], errors, save_open_session=False), errors.message()
    assert placed.id() < 0, "premise: the feature waits in the open session"
    _paste(poles, [placed.id()], tb)
    _save(tb)
    assert _ids(tb)["placed"] not in (None, value), "the copy kept the placed feature's FiberQ ID"
    asked = []
    real = identity_sync.holders_of
    monkeypatch.setattr(identity_sync, "holders_of", lambda *a, **k: asked.append(a[1]) or real(*a, **k))
    _save(poles)
    assert _ids(poles)["placed"] == value, "the placed feature lost its FiberQ ID"
    assert asked == [], "FiberQ stopped vouching for its own add when a copy of it was saved"


@pytest.mark.parametrize("order", ["original_first", "copy_first"])
def test_an_id_typed_into_a_new_feature_stays_on_it_and_on_its_copy(order, project, hooked, tmp_path):
    """An ID typed into a feature added with QGIS, and a QGIS paste of that feature into another layer, both waiting
    in their sessions: FiberQ does not vouch for the ID and no saved feature holds it, so nothing names either the
    original. Each keeps it at its own save, whichever is saved first, and rule B4 reports the pair: the one saved
    first is not named the original at the other's save. The earlier add kept it, and the copy got a new one."""
    from fiberq.core.identity_sync import find_duplicates

    poles, tb = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")]), "TB": ("TB", "Point", [])})
    assert poles.startEditing() and tb.startEditing()
    added = _add(poles, _point(20), naziv="typed", fiberq_uuid="u-typed")
    _paste(poles, [added.id()], tb)
    for layer in ((poles, tb) if order == "original_first" else (tb, poles)):
        _save(layer)
    assert _ids(poles)["typed"] == "u-typed", "the feature lost the ID typed into it to its copy"
    assert _ids(tb)["typed"] == "u-typed", "the sweep named the earlier add the original by a guess"
    assert sorted(find_duplicates(project)) == ["u-typed"], "rule B4 does not see the pair"


@pytest.mark.parametrize("kind", ["typed", "unbound"])
def test_a_save_refused_once_does_not_name_the_copy_saved_first(kind, project, hooked, tmp_path):
    """The two new features of the tests above, an ID typed into a QGIS add or a FiberQ ID bound to no feature, and
    a QGIS paste into TB, which is saved first: both keep the ID, and the sweep remembers the pole left beside the
    copy. The pole's save is refused once (a UNIQUE index: its name is taken), the cause cleared and the save made
    again. The pole keeps its ID at the second attempt too. The sweep dropped its record of the pole at the refused
    attempt, named the copy saved first the original at the second and gave the pole a new ID."""
    from fiberq.core.identity_sync import find_duplicates
    from fiberq.utils import uuid_utils

    path = str(tmp_path / "network.gpkg")
    poles, tb = _gpkg(project, path, {"Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")]),
                                      "TB": ("TB", "Point", [])})
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute('CREATE UNIQUE INDEX one_name ON "Poles"(naziv)')
        db.commit()
    assert poles.startEditing() and tb.startEditing()
    if kind == "typed":
        added = _add(poles, _point(20), naziv="P-1", fiberq_uuid="u-typed")
        value = "u-typed"
    else:
        added = _feature(poles, _point(20), naziv="P-1")
        uuid_utils.set_feature_uuid(added)
        value = added["fiberq_uuid"]
        assert poles.addFeature(added)
    _paste(poles, [added.id()], tb)
    _save(tb)
    assert not poles.commitChanges(), "premise: the UNIQUE index refuses the pole's save"
    fid, = [f for f, feature in poles.editBuffer().addedFeatures().items() if feature["naziv"] == "P-1"]
    assert poles.changeAttributeValue(fid, poles.fields().indexOf("naziv"), "pole")
    _save(poles)
    assert _ids(poles)["pole"] == value, "the pole lost its ID to its copy saved first, after a refused save"
    assert _ids(tb)["P-1"] == value and sorted(find_duplicates(project)) == [value], "rule B4 does not see the pair"


def test_a_save_refused_once_does_not_name_a_copy_saved_after_the_first_the_original(project, hooked, tmp_path):
    """An ID typed into a new pole, and QGIS pastes of the pole into TB and into OTB, saved in that order: nothing
    names an original, so all three keep the ID, and the sweep remembers the pole as left beside the copy in TB. The
    copy in OTB was saved beside a saved holder, so its save remembers nothing. The pole's save is refused once,
    then made again: the pole keeps its ID, and B4 reports the three. The record of the pole went at the refused
    attempt, so the second one named the copy in OTB the original and gave the pole a new ID."""
    from fiberq.core.identity_sync import find_duplicates

    path = str(tmp_path / "network.gpkg")
    poles, tb, otb = _gpkg(project, path, {"Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")]),
                                           "TB": ("TB", "Point", []), "OTB": ("OTB", "Point", [])})
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute('CREATE UNIQUE INDEX one_name ON "Poles"(naziv)')
        db.commit()
    assert poles.startEditing() and tb.startEditing() and otb.startEditing()
    added = _add(poles, _point(20), naziv="P-1", fiberq_uuid="u-typed")
    _paste(poles, [added.id()], tb)
    _paste(poles, [added.id()], otb)
    _save(tb)
    _save(otb)
    assert not poles.commitChanges(), "premise: the UNIQUE index refuses the pole's save"
    fid, = [f for f, feature in poles.editBuffer().addedFeatures().items() if feature["naziv"] == "P-1"]
    assert poles.changeAttributeValue(fid, poles.fields().indexOf("naziv"), "pole")
    _save(poles)
    assert _ids(poles)["pole"] == "u-typed", "the pole lost its ID to a copy saved after the first, after a refusal"
    assert sorted(find_duplicates(project)) == ["u-typed"], "rule B4 does not see the copies"


@pytest.mark.parametrize("into", ["another_layer", "the_same_layer"])
def test_a_feature_left_beside_its_copy_keeps_its_id_through_a_cut_and_paste(into, project, hooked, tmp_path):
    """An ID typed into a QGIS add in Joint Closures and a QGIS paste of it into TB, saved first: both keep the ID,
    and the sweep remembers the closure left beside the copy. The user then moves the closure with QGIS's Cut and
    Paste, into OTB or back into Joint Closures, which gives it another fid, and saves. The moved closure keeps the
    ID beside the copy, a pair rule B4 reports: the copy saved in between is not named the original. It was, since
    the sweep's record named the closure by its old fid, and the moved closure was given a new ID."""
    from fiberq.core.identity_sync import find_duplicates

    closures, tb, otb = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Joint_Closures": ("Joint Closures", "Point", [(_point(0), "JC-1", "u-jc1")]),
        "TB": ("TB", "Point", []), "OTB": ("OTB", "Point", [])})
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    added = _add(closures, _point(20), naziv="F", fiberq_uuid="u-typed")
    _paste(closures, [added.id()], tb)
    _save(tb)
    target = otb if into == "another_layer" else closures
    fid = _fid(closures, "F")
    clipboard = QgsFeature(closures.getFeature(fid))
    closures.beginEditCommand("Features cut")
    assert closures.deleteFeature(fid)
    closures.endEditCommand()
    moved = _paste_copy(clipboard, target)
    assert target.changeAttributeValue(moved.id(), target.fields().indexOf("naziv"), "moved")
    for layer in (closures, otb):
        if layer.isEditable():
            _save(layer)
    assert _ids(target)["moved"] == "u-typed", "the moved closure lost its ID to the copy saved in between"
    assert _ids(tb)["F"] == "u-typed" and sorted(find_duplicates(project)) == ["u-typed"], "rule B4 does not see it"


def test_a_changed_feature_keeps_the_id_typed_into_it(project, hooked, tmp_path):
    """Only new features and cleared IDs are given one: a value typed onto a saved feature stays, even a copy."""
    (poles,) = _gpkg(project, str(tmp_path / "network.gpkg"), {"Poles": ("Poles", "Point", [
        (_point(0), "P-1", "u-p1"), (_point(5), "P-2", "u-p2")])})
    assert poles.startEditing()
    assert poles.changeAttributeValue(_fid(poles, "P-2"), poles.fields().indexOf("fiberq_uuid"), "u-p1")
    _save(poles)
    assert _ids(poles) == {"P-1": "u-p1", "P-2": "u-p1"}


@pytest.mark.parametrize("cleared", [None, "", "   "])
@pytest.mark.parametrize("kind", KINDS)
def test_a_cleared_id_is_filled_at_the_save(kind, cleared, project, hooked, tmp_path):
    """Clearing the FiberQ UUID of one of two features that share it, then saving, is the remedy for a duplicate."""
    (poles,) = _layers(kind, project, tmp_path, [("Poles", "Point", [
        (_point(0), "P-1", "u-p1"), (_point(5), "P-2", "u-p1")])])
    assert poles.startEditing()
    assert poles.changeAttributeValue(_fid(poles, "P-2"), poles.fields().indexOf("fiberq_uuid"), cleared)
    _save(poles)
    ids = _ids(poles)
    assert ids["P-1"] == "u-p1"
    assert ids["P-2"] not in (None, "u-p1") and ids["P-2"].strip(), ids


def test_a_layer_fiberq_does_not_know_is_left_alone(project, hooked, tmp_path):
    (notes,) = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "notes": ("notes", "Point", [(_point(0), "N-1", "u-n1")])})
    assert notes.startEditing()
    _paste(notes, [_fid(notes, "N-1")], notes)
    _add(notes, _point(9), naziv="added")
    _save(notes)
    reread = QgsVectorLayer(notes.source(), "re", "ogr")
    assert sorted(_text(f["fiberq_uuid"]) or "" for f in reread.getFeatures()) == ["", "u-n1", "u-n1"]


def test_a_provider_level_add_is_left_alone(project, hooked):
    """The bundle import adds through the provider: no edit session, so no save to sweep."""
    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", "u-p1")])
    assert poles.dataProvider().addFeatures([_feature(poles, _point(1), naziv="imported", fiberq_uuid="u-p1")])[0]
    assert sorted(_ids(poles).values()) == ["u-p1", "u-p1"]


def test_a_refused_save_keeps_the_ids_given_for_the_next_one(project, hooked, tmp_path):
    """The IDs are written into the edit buffer: a refused commit keeps them, and the next save stores them
    without giving them again. The refusal comes from a UNIQUE index, never from file permissions."""
    path = str(tmp_path / "network.gpkg")
    (poles,) = _gpkg(project, path, {"Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")])})
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute('CREATE UNIQUE INDEX one_name ON "Poles"(naziv)')
        db.commit()
    assert poles.startEditing()
    _add(poles, _point(5), naziv="P-1")
    assert not poles.commitChanges(), "premise: the UNIQUE index refuses the save"
    given = _text(poles.getFeature(next(iter(poles.editBuffer().addedFeatures())))["fiberq_uuid"])
    assert given, "no FiberQ ID was given before the refusal"
    assert poles.changeAttributeValue(next(iter(poles.editBuffer().addedFeatures())),
                                      poles.fields().indexOf("naziv"), "P-2")
    _save(poles)
    assert _ids(poles) == {"P-1": "u-p1", "P-2": given}


def _poles_without_the_column(project, tmp_path, expression_field=False):
    """A GeoPackage layer of poles written before FiberQ had IDs: no fiberq_uuid column. With an expression field
    added to the layer, when asked."""
    path = str(tmp_path / "old.gpkg")
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string", "Poles", "memory")
    assert mem.dataProvider().addFeatures([_feature(mem, _point(0), naziv="P-1")])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "Poles"
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    layer = QgsVectorLayer(path + "|layername=Poles", "Poles", "ogr")
    assert layer.isValid()
    if expression_field:
        from qgis.core import QgsField
        layer.addExpressionField('upper("naziv")', QgsField("loud", mem.fields().field("naziv").type()))
    project.addMapLayer(layer)
    return layer


#: A line logged to find which signal of QGIS's message log delivers lines here.
_LOG_PROBE = "FiberQ ID tests: can the message log be watched here?"


def _line_signals(log):
    """The signals a logged line can arrive on: QGIS 4.0 and 4.2 deliver it on ``messageReceivedWithFormat`` alone,
    3.22 to 3.44 on the three-argument ``messageReceived`` (``messageReceived(bool)`` only says one arrived)."""
    from qgis.core import Qgis

    signals = []
    if hasattr(log, "messageReceivedWithFormat"):
        signals.append(log.messageReceivedWithFormat)
    try:
        signals.append(log.messageReceived[str, str, Qgis.MessageLevel])
    except (AttributeError, KeyError):
        pass  # no three-argument overload on this QGIS
    return signals


@pytest.fixture
def uuid_log():
    """``(warnings, lines)``: the warnings the fiberq loggers log while the test runs (get_logger sets
    propagate = False on each), and the lines of the "FiberQ UUID" log tab. The lines come from the first signal
    that delivers a line logged here first, and from that one only; the test skips where none does."""
    from qgis.core import Qgis, QgsApplication, QgsMessageLog

    warnings, connected = [], []

    class Keep(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                warnings.append(record.getMessage())

    def listener(lines, heard):
        def take(message, tag, _level, *_format):
            if tag == "FiberQ UUID":
                lines.append(message)
            elif tag == "FiberQ tests" and message == _LOG_PROBE:
                heard.append(True)
        return take

    handler = Keep()
    loggers = [logging.getLogger(name) for name in list(logging.root.manager.loggerDict) if name.startswith("fiberq")]
    for logger in loggers:
        logger.addHandler(handler)
    for signal in _line_signals(QgsApplication.messageLog()):
        lines, heard = [], []
        take = listener(lines, heard)
        signal.connect(take)
        connected.append((signal, take, lines, heard))
    try:
        QgsMessageLog.logMessage(_LOG_PROBE, "FiberQ tests", Qgis.MessageLevel.Info)
        listening = [entry for entry in connected if entry[3]]
        if not listening:
            pytest.skip("QGIS %s delivered no line logged through QgsMessageLog.logMessage" % Qgis.QGIS_VERSION)
        for entry in connected:
            if entry is not listening[0]:
                entry[0].disconnect(entry[1])
        connected = listening[:1]
        yield warnings, connected[0][2]
    finally:
        for signal, take, _lines, _heard in connected:
            signal.disconnect(take)
        for logger in loggers:
            logger.removeHandler(handler)


def test_an_add_made_before_the_column_arrived_does_not_stop_the_sweep(project, hooked, tmp_path, uuid_log):
    """A QGIS add waits in an ordinary edit buffer when a FiberQ tool adds the fiberq_uuid column to the data source
    (``ensure_uuid_field``): its edit-buffer copy has no slot for the column, and the sweep reads it through the
    layer. An add made after the column arrived still gets its ID, with no KeyError that stops the layer's sweep."""
    from fiberq.utils.uuid_utils import ensure_uuid_field

    poles = _poles_without_the_column(project, tmp_path)
    assert poles.startEditing()
    _add(poles, _point(10), naziv="before")
    assert ensure_uuid_field(poles), "premise: the column reaches the data source"
    _add(poles, _point(20), naziv="after")
    counts = sorted(feature.attributeCount() for feature in poles.editBuffer().addedFeatures().values())
    assert counts == [2, 3], "premise: the add made before the column has no slot for it"
    warnings, _lines = uuid_log
    _save(poles)
    assert not any("KeyError" in message for message in warnings), warnings
    assert _ids(poles)["after"], "the add made after the column arrived was saved with no FiberQ ID"


@pytest.mark.parametrize("layout", ["plain", "expression_field", "expression_field_removed"])
def test_the_log_counts_the_ids_stored_and_names_an_add_made_before_the_column(layout, project, hooked, tmp_path,
                                                                               uuid_log):
    """The add made before the column arrived is saved without an ID: QGIS takes a write into its edit-buffer copy
    and drops it. The "FiberQ UUID" log tab counts only the ID stored, and says the other gets one when the project
    is next opened; also when an expression field gives that copy as many slots as the column's index needs, and
    when that field is removed after the column arrived, which leaves the copy with as many attributes as the layer
    has fields. It said it gave both."""
    from fiberq.utils.uuid_utils import ensure_uuid_field

    poles = _poles_without_the_column(project, tmp_path, expression_field=layout != "plain")
    assert poles.startEditing()
    _add(poles, _point(10), naziv="before")
    assert ensure_uuid_field(poles)
    _add(poles, _point(20), naziv="after")
    if layout == "expression_field_removed":
        poles.removeExpressionField(poles.fields().indexOf("loud"))
        before = poles.editBuffer().addedFeatures()[_fid(poles, "before")]
        assert before.attributeCount() == poles.fields().count(), "premise: the add made before the column is as wide"
    _warnings, lines = uuid_log
    _save(poles)
    saved = _ids(poles)
    assert saved["after"] and not saved["before"] and saved["P-1"] is None, saved
    assert [line for line in lines if line.startswith("Poles: gave ")] == [
        "Poles: gave 1 feature(s) their own FiberQ ID (copies or split parts of existing features, features added "
        "without one, or IDs that were cleared)."], lines
    assert "Poles: 1 feature(s) added before the FiberQ ID column existed are saved without one; they get it when " \
           "the project is next opened." in lines, lines


@pytest.mark.parametrize("added", ["before", "after"])
def test_an_add_gets_its_id_beside_an_expression_field_added_before_or_after_it(added, project, hooked, tmp_path,
                                                                                uuid_log):
    """A layer with the fiberq_uuid column gets an expression field, before a QGIS add of the session or after it:
    the add's edit-buffer copy has a slot for the column either way, as wide as the layer or narrower, and gets its
    ID at the save, with no line about an add saved without one. Taken for an add with no slot because it is
    narrower than the layer, the add made before the expression field was saved without an ID."""
    from qgis.core import QgsField

    (poles,) = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")])})
    loud = QgsField("loud", poles.fields().field("naziv").type())
    if added == "before":
        poles.addExpressionField('upper("naziv")', loud)
    assert poles.startEditing()
    _add(poles, _point(20), naziv="P-new")
    if added == "after":
        poles.addExpressionField('upper("naziv")', loud)
    _warnings, lines = uuid_log
    _save(poles)
    saved = _ids(poles)
    assert saved["P-1"] == "u-p1" and saved["P-new"] not in (None, "u-p1"), saved
    assert not any("saved without one" in line for line in lines), lines


# ---------------------------------------------------------------------------
# Finding the holders of an ID (holders_of)
# ---------------------------------------------------------------------------

def test_holders_are_read_through_the_edit_buffers(project):
    from fiberq.core.identity_sync import holders_of

    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", "u-1"), (_point(5), "P-2", "u-2"),
                                                (_point(9), "P-3", "u-3")])
    assert poles.startEditing()
    assert poles.deleteFeature(_fid(poles, "P-1"))
    assert poles.changeAttributeValue(_fid(poles, "P-2"), poles.fields().indexOf("fiberq_uuid"), "u-x")
    added = _add(poles, _point(20), naziv="new", fiberq_uuid="u-3")
    found = holders_of(project, ["u-1", "u-2", "u-x", "u-3", None, ""])
    assert set(found) == {"u-1", "u-2", "u-x", "u-3"}, "a blank value was looked for"
    assert found["u-1"] == [], "a feature deleted in the open session still held its ID"
    assert found["u-2"] == [], "the value before the change was found"
    assert [h.fid for h in found["u-x"]] == [_fid(poles, "P-2")]
    assert sorted(h.fid for h in found["u-3"]) == sorted([_fid(poles, "P-3"), added.id()])
    poles.rollBack()


def test_a_paste_into_its_own_layer_reads_one_layer(project, hooked, tmp_path, monkeypatch):
    """The layer being saved is read first, and a saved holder there settles the copy: the other layers are not
    read (one IN query in all)."""
    from fiberq.core import identity_sync

    layers = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(x), "P-%d" % x, "u-p%d" % x) for x in range(5)]),
        "TB": ("TB", "Point", [(_point(50), "TB-1", "u-tb1")]),
        "Manholes": ("Manholes", "Point", [(_point(60), "M-1", "u-m1")])})
    poles = layers[0]
    read = []
    real = identity_sync._read_holders
    monkeypatch.setattr(identity_sync, "_read_holders",
                        lambda layer, index, values: read.append(layer.name()) or real(layer, index, values))
    assert poles.startEditing()
    _paste(poles, [_fid(poles, "P-%d" % x) for x in range(5)], poles)
    _save(poles)
    assert read == ["Poles"], read
    _distinct(poles)


def test_a_save_with_no_move_waiting_looks_up_no_feature_brought_back(project, hooked, tmp_path, monkeypatch):
    """While no FiberQ move waits on a feature it deleted, a save asks for no value whether a feature was brought
    back: fifty pastes into a memory layer cost no such lookup. Each cost one."""
    from fiberq.core.identity_sync import IdentitySync
    from fiberq.utils import uuid_utils

    rows = [(_point(10.0 * i), "P-%d" % i, "u-p%d" % i) for i in range(50)]
    (poles,) = _gpkg(project, str(tmp_path / "network.gpkg"), {"Poles": ("Poles", "Point", rows)})
    copies = _memory(project, "TB", "Point", [])
    looked = []
    real = IdentitySync._restored

    def restored(self, value, save):
        looked.append(value)
        return real(self, value, save)
    monkeypatch.setattr(IdentitySync, "_restored", restored)
    assert not uuid_utils.has_deleted_sources(), "premise: no move waits"
    assert copies.startEditing()
    _paste(poles, [f.id() for f in poles.getFeatures()], copies)
    _save(copies)
    assert looked == [], "%d lookups of a feature brought back" % len(looked)
    assert not set(_ids(copies).values()) & {"u-p%d" % i for i in range(50)}, "a paste kept a pole's FiberQ ID"


def test_a_paste_from_a_layer_with_unsaved_adds_copies_none_of_them(project, hooked, tmp_path, monkeypatch):
    """A QGIS paste of saved poles into TB while Poles is in edit mode with unsaved adds of its own: TB's save asks
    Poles' edit buffer about each pole it finds holding an ID, and converts no map of Poles' new features. It
    converted them all, which cost 6 to 9 ms per save with 10,000 unsaved adds there (QGIS 4.4)."""
    from fiberq.core import identity_sync

    rows = [(_point(10.0 * i), "P-%d" % i, "u-p%d" % i) for i in range(5)]
    poles, tb = _gpkg(project, str(tmp_path / "network.gpkg"), {"Poles": ("Poles", "Point", rows),
                                                                "TB": ("TB", "Point", [])})
    assert poles.startEditing() and tb.startEditing()
    for i in range(3):
        _add(poles, _point(100.0 + i), naziv="N-%d" % i, fiberq_uuid="u-n%d" % i)
    converted = []
    real = identity_sync._Save.maps

    def maps(self, layer):
        if layer.id() not in self._maps:
            converted.append(layer.name())
        return real(self, layer)
    monkeypatch.setattr(identity_sync._Save, "maps", maps)
    _paste(poles, [_fid(poles, "P-%d" % i) for i in range(5)], tb)
    _save(tb)
    assert not set(_ids(tb).values()) & {"u-p%d" % i for i in range(5)}, "a paste kept a pole's FiberQ ID"
    assert converted == ["TB"], "the save of TB converted the new features of %r" % converted
    poles.rollBack()


def test_the_memory_provider_reads_the_column_for_a_long_list(project):
    """An IN list of more than 16 values is slower on the memory provider than one read of the column."""
    from fiberq.core.identity_sync import _read_holders

    poles = _memory(project, "Poles", "Point", [(_point(x), "P-%d" % x, "u-%d" % x) for x in range(30)])
    requests = []

    class Watched:
        def providerType(self):
            return poles.providerType()

        def getFeatures(self, request):
            expression = request.filterExpression()
            requests.append(bool(expression is not None and expression.expression()))
            return poles.getFeatures(request)

    index = poles.fields().indexOf("fiberq_uuid")
    many = {"u-%d" % x for x in range(20)}
    assert sorted(value for _fid_, value in _read_holders(Watched(), index, many)) == sorted(many)
    assert requests == [False], "a long list was sent as an IN query"
    del requests[:]
    few = {"u-%d" % x for x in range(3)}
    assert sorted(value for _fid_, value in _read_holders(Watched(), index, few)) == sorted(few)
    assert requests == [True], "a short list was not sent as an IN query"


HOLDERS_DRIVER = r'''
import json
import os
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature, QgsFeatureRequest, QgsGeometry,
                       QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from fiberq.core.identity_sync import holders_of

CASE = @@CASE@@
PATH = os.path.join(os.getcwd(), "network.gpkg")
TABLES = {"Aerial_cables": ("Aerial cables", "LineString", [("C-%d" % i, "u-c%d" % i) for i in range(1, 6)]),
          "Poles": ("Poles", "Point", [("P-1", "u-p1"), ("P-2", "u-p2")])}
if CASE == "no_geometry":
    TABLES["Manholes"] = ("Manholes", "None", [("M-1", "u-m1"), ("M-2", "u-m2"), ("M-3", "u-m3")])
for table, (name, geometry, rows) in TABLES.items():
    if geometry == "None":
        mem = QgsVectorLayer("None?field=naziv:string&field=fiberq_uuid:string", table, "memory")
    else:
        mem = QgsVectorLayer("%s?crs=EPSG:3857&field=naziv:string&field=fiberq_uuid:string" % geometry, table,
                             "memory")
    features = []
    for i, (naziv, value) in enumerate(rows):
        feature = QgsFeature(mem.fields())
        if geometry == "Point":
            feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(10.0 * i, 0.0)))
        elif geometry == "LineString":
            feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(10.0 * i, 0.0), QgsPointXY(10.0 * i, 9.0)]))
        feature.setAttribute("naziv", naziv)
        feature.setAttribute("fiberq_uuid", value)
        features.append(feature)
    assert mem.dataProvider().addFeatures(features)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
project = QgsProject.instance()
if hasattr(project, "setTransactionMode"):
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
else:
    project.setAutoTransaction(True)
layers = {}
for table, (name, _geometry, _rows) in TABLES.items():
    layers[name] = QgsVectorLayer("%s|layername=%s" % (PATH, table), name, "ogr")
    assert layers[name].isValid(), table
project.addMapLayers(list(layers.values()))
cables, poles = layers["Aerial cables"], layers["Poles"]
assert poles.startEditing()
held = all(layer.dataProvider().transaction() is not None for layer in layers.values())
reads = {name: [] for name in layers}


class Recorded:
    """The layer, with each read it is asked for written down: its filter expression and whether it reads a box."""

    def __init__(self, layer):
        self._layer = layer

    def __getattr__(self, name):
        return getattr(self._layer, name)

    def getFeatures(self, request=None):
        request = QgsFeatureRequest() if request is None else request
        expression = request.filterExpression()
        reads[self._layer.name()].append([expression.expression() if expression is not None else "",
                                          not request.filterRect().isNull()])
        return self._layer.getFeatures(request)


seen = []


def stop(_value, _holder):
    seen.append({name: layer.featureCount() for name, layer in layers.items()})
    return False


def rows(layer):
    request = QgsFeatureRequest().setNoAttributes().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    return sum(1 for _feature in layer.getFeatures(request))


wanted = ["u-c2", "u-c4", "u-p1", "u-m2", "u-nobody"]
found = holders_of(project, wanted, layers=[Recorded(layer) for layer in layers.values()], stop=stop)
counts = {name: layer.featureCount() for name, layer in layers.items()}
result = {"held": held, "reads": reads, "seen": seen, "counts": counts,
          "rows": {name: rows(layer) for name, layer in layers.items()},
          "found": {value: sorted([holder.layer_name, holder.fid] for holder in found[value]) for value in wanted},
          "fids": {feature["naziv"]: [name, feature.id()] for name, layer in layers.items()
                   for feature in layer.getFeatures()}}
gone = [feature.id() for feature in cables.getFeatures() if feature["naziv"] == "C-5"]
result["deleted"] = cables.deleteFeature(gone[0])
result["count_after_delete"] = cables.featureCount()
result["rows_after_delete"] = rows(cables)
poles.rollBack()
print("RESULT " + json.dumps(result), flush=True)
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _holders_in_an_automatic_group(tmp_path, case="spatial"):
    """HOLDERS_DRIVER's result and output, after the checks every test of it shares: the group holds a transaction,
    and the holders found are the right ones."""
    script = tmp_path / "holders.py"
    script.write_text(HOLDERS_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CASE@@", repr(case)),
                      encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    assert result["held"], "premise: the data providers hold the group's transaction\n%s" % output
    fids = result["fids"]
    expected = {"u-c2": [fids["C-2"]], "u-c4": [fids["C-4"]], "u-p1": [fids["P-1"]], "u-nobody": [],
                "u-m2": [fids["M-2"]] if case == "no_geometry" else []}
    assert result["found"] == expected, result["found"]
    return result, output


def test_holders_in_an_open_automatic_group_are_found_by_an_in_query(tmp_path):
    """In a child process: cables and poles of one GeoPackage in an automatic transaction group whose edit session
    is open. holders_of reads each layer with an IN query for the FiberQ IDs, then once in a box no feature lies in
    (its filter taken off the layer); it reads no layer whole. A layer read whole reads every one of its features,
    however few of them hold one of the IDs."""
    result, output = _holders_in_an_automatic_group(tmp_path)
    for name, requests in result["reads"].items():
        assert requests and all(expression or box for expression, box in requests), \
            "'%s' was read whole in the open group: %r\n%s" % (name, requests, output)
        assert [box for _expression, box in requests] == [False] * (len(requests) - 1) + [True], \
            "'%s' was not read in the empty box last: %r" % (name, requests)
        assert all(" IN (" in expression for expression, _box in requests[:-1]), requests


def test_holders_found_in_an_open_automatic_group_leave_every_layer_counting_its_rows(tmp_path):
    """In a child process, as above: after holders_of, and at each holder it hands on, featureCount() of every layer
    is its number of rows, and a cable deleted in the open session leaves the cable layer counting the rest. The IN
    query alone left the cable layer counting the 2 cables it matched, and 1 of the 4 left after the delete (QGIS
    3.22, 3.40 and 4.4)."""
    result, output = _holders_in_an_automatic_group(tmp_path)
    assert result["counts"] == result["rows"] == {"Aerial cables": 5, "Poles": 2}, (result, output)
    assert result["seen"] and all(counts == result["rows"] for counts in result["seen"]), \
        "a layer counted other than its rows while its holders were handed on: %r" % result["seen"]
    assert result["deleted"] and result["count_after_delete"] == result["rows_after_delete"] == 4, result


def test_a_layer_with_no_geometry_in_an_open_automatic_group_is_read_whole(tmp_path):
    """In a child process, as above, with a Manholes table that has no geometry: holders_of reads that layer once,
    whole, for no box can be read there (GDAL logs "Cannot set spatial filter"), finds its holder, and every layer
    counts its rows."""
    result, output = _holders_in_an_automatic_group(tmp_path, "no_geometry")
    assert "spatial filter" not in output, output
    assert result["reads"]["Manholes"] == [["", False]], result["reads"]
    assert result["counts"] == result["rows"] == {"Aerial cables": 5, "Poles": 2, "Manholes": 3}, (result, output)


def test_find_duplicates_reports_a_shared_id_across_layers_and_no_blank(project):
    from fiberq.core.identity_sync import describe_holders, find_duplicates

    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", "u-1"), (_point(5), "P-2", None),
                                                (_point(9), "P-3", "")])
    tb = _memory(project, "TB", "Point", [(_point(0), "TB-1", "u-1"), (_point(5), "TB-2", None)])
    _memory(project, "notes", "Point", [(_point(0), "N-1", "u-1")])
    found = find_duplicates(project)
    assert list(found) == ["u-1"], found
    expected = [("Poles", _fid(poles, "P-1")), ("TB", _fid(tb, "TB-1"))]
    assert sorted((h.layer_name, h.fid) for h in found["u-1"]) == expected
    text = describe_holders(sorted(found["u-1"], key=lambda h: h.layer_name))
    assert text == "'Poles' feature %d and 'TB' feature %d" % (_fid(poles, "P-1"), _fid(tb, "TB-1")), text


def test_describe_holders_counts_the_rest():
    from fiberq.core.identity_sync import IdentityHolder, describe_holders

    holders = [IdentityHolder("l", "Poles", fid) for fid in range(1, 6)]
    assert describe_holders(holders[:1]) == "'Poles' feature 1"
    assert describe_holders(holders, limit=3) == "'Poles' feature 1, 'Poles' feature 2, 'Poles' feature 3 and 2 more"


# ---------------------------------------------------------------------------
# Another data source: a copy of the layers kept elsewhere under their FiberQ names holds every ID
# ---------------------------------------------------------------------------

def _with_a_copy_elsewhere(project, tmp_path):
    cables, aerial = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Underground_cables": ("Underground cables", "LineString", [(_line(0), "C-1", "u-c1")]),
        "Aerial_cables": ("Aerial cables", "LineString", [])})
    # The same cable in another data source under a FiberQ name, as the Preview Map's database copy is.
    elsewhere = _memory(project, "Kablovi_podzemni", "LineString", [(_line(0), "C-1", "u-c1")])
    return cables, aerial, elsewhere


def test_a_moved_feature_keeps_its_id_beside_a_copy_in_another_data_source(project, hooked, tmp_path):
    cables, aerial, elsewhere = _with_a_copy_elsewhere(project, tmp_path)
    assert cables.startEditing() and aerial.startEditing()
    fid = _fid(cables, "C-1")
    _paste(cables, [fid], aerial)
    assert cables.deleteFeature(fid)
    _save(aerial)
    _save(cables)
    assert _ids(aerial) == {"C-1": "u-c1"}, "the database copy took the moved cable's FiberQ ID"
    assert _ids(elsewhere) == {"C-1": "u-c1"}


def test_a_copy_within_its_data_source_gets_its_own_id_beside_a_copy_elsewhere(project, hooked, tmp_path):
    cables, aerial, _elsewhere = _with_a_copy_elsewhere(project, tmp_path)
    assert aerial.startEditing()
    _paste(cables, [_fid(cables, "C-1")], aerial)
    _save(aerial)
    assert _ids(cables) == {"C-1": "u-c1"}
    assert _ids(aerial)["C-1"] not in (None, "u-c1")


@pytest.mark.parametrize("target", ["memory", "another_file"])
def test_a_copy_into_another_data_source_gets_its_own_id(target, project, hooked, tmp_path):
    """A paste from a GeoPackage layer into a memory layer, or into a layer of another GeoPackage (what Make
    Permanent or an export of one layer leaves): the Poles layer has no namesake in another data source, so its
    pole counts wherever the copy goes."""
    poles, = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")])})
    if target == "memory":
        copies = _memory(project, "TB", "Point", [])
    else:
        copies, = _gpkg(project, str(tmp_path / "elements.gpkg"), {"TB": ("TB", "Point", [])})
    assert copies.startEditing()
    _paste(poles, [_fid(poles, "P-1")], copies)
    _save(copies)
    assert _ids(poles) == {"P-1": "u-p1"}
    assert _ids(copies)["P-1"] not in (None, "u-p1"), "the copy in another data source kept the pole's FiberQ ID"


@pytest.mark.parametrize("namesake", [False, True])
def test_only_a_layer_with_a_namesake_in_another_data_source_counts_as_a_copy(namesake, project, hooked, tmp_path):
    """The FiberQ name decides. A cable pasted from one GeoPackage into another gets its own ID, unless a third data
    source also holds a layer under the original layer's FiberQ name, as the Preview Map's database copy does
    ("Kablovi_vazdusni" is "Aerial cables"): the original's layer then counts as a copy, read only when the paste's
    own data source holds the ID more than once, and the paste keeps it (Validate rule B4 reports the pair)."""
    aerial, = _gpkg(project, str(tmp_path / "a.gpkg"), {"Aerial_cables": (
        "Aerial cables", "LineString", [(_line(0), "C-1", "u-c1")])})
    underground, = _gpkg(project, str(tmp_path / "b.gpkg"), {"Underground_cables": (
        "Underground cables", "LineString", [])})
    if namesake:
        _memory(project, "Kablovi_vazdusni", "LineString", [(_line(0), "C-1", "u-c1")])
    assert underground.startEditing()
    _paste(aerial, [_fid(aerial, "C-1")], underground)
    _save(underground)
    assert _ids(aerial) == {"C-1": "u-c1"}
    if namesake:
        assert _ids(underground) == {"C-1": "u-c1"}, "a holder in a copy of a layer counted against the paste"
    else:
        assert _ids(underground)["C-1"] not in (None, "u-c1"), "the paste into another file kept the cable's ID"


def test_two_pastes_of_a_cut_cable_keep_its_id_beside_a_copy_in_another_data_source(project, hooked, tmp_path):
    """A cable cut and pasted twice into the aerial cables of its GeoPackage, beside a copy of the layers in another
    data source under the cable layer's FiberQ name. Neither paste is named the original, and the copy elsewhere,
    read only when the layer's own data source holds the ID more than once, counts the two as one: it does not take
    the ID from both, which would leave it on the copy alone. Both pastes keep it, and rule B4 reports them."""
    cables, aerial, elsewhere = _with_a_copy_elsewhere(project, tmp_path)
    assert cables.startEditing() and aerial.startEditing()
    fid = _fid(cables, "C-1")
    _paste(cables, [fid], aerial)
    _paste(cables, [fid], aerial)
    cables.beginEditCommand("Features cut")
    assert cables.deleteFeature(fid)
    cables.endEditCommand()
    _save(cables)
    _save(aerial)
    reread = QgsVectorLayer(aerial.source(), "re", "ogr")
    values = sorted(str(f["fiberq_uuid"]) for f in reread.getFeatures())
    assert values == ["u-c1", "u-c1"], "the two pastes of the cut cable did not both keep its FiberQ ID: %r" % values
    assert _ids(elsewhere) == {"C-1": "u-c1"}


# ---------------------------------------------------------------------------
# FiberQ's moves: Change element type, FiberQ Undo
# ---------------------------------------------------------------------------

class _Bar:
    def __init__(self):
        self.warnings = []

    def pushWarning(self, title, text):
        self.warnings.append(text)

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _Iface:
    def __init__(self):
        self.bar = _Bar()

    def messageBar(self):
        return self.bar

    def mainWindow(self):
        return None


@pytest.fixture
def instance():
    """QgsProject.instance(), which Change element type and FiberQ Undo read, emptied around the test, with the
    FiberQ ID sweep and its dispatcher attached to it."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync

    prj = QgsProject.instance()
    prj.removeAllMapLayers()
    sync = IdentitySync(prj)
    sync.attach()
    dispatch = CommitDispatch(prj, [sync])
    dispatch.attach()
    yield prj
    dispatch.detach()
    sync.detach()
    prj.removeAllMapLayers()


def _elements(instance, tmp_path):
    return _gpkg(instance, str(tmp_path / "elements.gpkg"), {
        "Joint_Closures": ("Joint Closures", "Point", [(_point(0), "JC-1", "u-jc1")]),
        "TB": ("TB", "Point", []), "OTB": ("OTB", "Point", [])})


def _change_type(source, fid, target, monkeypatch, undo=None):
    """FiberQPlugin._change_element_type itself, with only the target layer's lookup stubbed; ``undo`` is the
    plugin's FiberQ Undo, which the move tells where the element went."""
    import fiberq.main_plugin as mp

    plugin = mp.FiberQPlugin.__new__(mp.FiberQPlugin)
    plugin.iface = _Iface()
    if undo is not None:
        plugin.undo_manager = undo
    monkeypatch.setattr(mp, "_ensure_element_layer_with_style", lambda plug, name: target)
    mp.FiberQPlugin._change_element_type(plugin, source, fid, target.name())
    return plugin


@pytest.mark.parametrize("editing", ["nobody", "source", "target", "both"])
def test_change_element_type_keeps_the_id(editing, instance, tmp_path, monkeypatch):
    closures, tb, _otb = _elements(instance, tmp_path)
    if editing in ("source", "both"):
        assert closures.startEditing()
    if editing in ("target", "both"):
        assert tb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    for layer in (closures, tb):
        if layer.isEditable():
            _save(layer)
    assert _ids(closures) == {}
    assert _ids(tb) == {"JC-1": "u-jc1"}, "the moved element lost its FiberQ ID"


def test_a_double_move_keeps_the_id(instance, tmp_path, monkeypatch):
    """A closure to TB while TB is in edit mode (the copy waits in TB's session), then that copy to OTB while OTB
    is not: the source of the second move still holds the ID when OTB is saved, and must not take it back."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert tb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    waiting = _fid(tb, "JC-1")
    assert waiting < 0, "premise: the copy waits in TB's open session"
    _change_type(tb, waiting, otb, monkeypatch)
    _save(tb)
    assert _ids(otb) == {"JC-1": "u-jc1"}, "the OTB copy lost the element's FiberQ ID"
    assert _ids(tb) == {} and _ids(closures) == {}


def test_a_move_whose_source_stays_takes_its_trust_back(instance, tmp_path, monkeypatch):
    """The copy waits in TB's open session and the closure refuses its delete: the element is in both layers,
    and FiberQ no longer vouches for its ID, so TB's save checks the copy against the closure."""
    from fiberq.utils import uuid_utils

    closures, tb, _otb = _elements(instance, tmp_path)
    path = tb.source().partition("|layername=")[0]
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER no_delete BEFORE DELETE ON "Joint_Closures"
                      BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
        db.commit()
    assert tb.startEditing()
    plugin = _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    assert any("both layers" in text for text in plugin.iface.bar.warnings), plugin.iface.bar.warnings
    assert not uuid_utils.is_trusted("u-jc1"), "the element is in both layers and its ID is still trusted"
    closures.rollBack()
    _save(tb)
    assert _ids(closures) == {"JC-1": "u-jc1"}
    assert _ids(tb)["JC-1"] not in (None, "u-jc1"), "the copy kept the ID the closure still holds"


def _rows(*layers):
    """Every ``(layer name, naziv, fiberq_uuid)`` saved in ``layers``' GeoPackage tables, read from the file."""
    rows = []
    for layer in layers:
        path, _, table = layer.source().partition("|layername=")
        with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
            rows += [(layer.name(),) + tuple(row) for row in db.execute('SELECT naziv, fiberq_uuid FROM "%s"' % table)]
    return sorted(rows, key=str)


@pytest.mark.parametrize("paste_into", ["source", "target"])
def test_a_paste_after_a_discarded_move_gets_its_own_id(paste_into, instance, tmp_path, monkeypatch):
    """Change element type with both layers editing, then both sessions discarded: the element stays where it was.
    FiberQ vouched for the copy the move added, which is gone, not for any feature carrying the element's ID, so a
    QGIS paste of the element afterwards, into its own layer or into the move's target, gets its own ID."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    assert closures.rollBack() and tb.rollBack()
    assert _ids(closures) == {"JC-1": "u-jc1"} and _ids(tb) == {}, "premise: both sessions were discarded"
    target = closures if paste_into == "source" else tb
    assert target.startEditing()
    _paste(closures, [_fid(closures, "JC-1")], target)
    _save(target)
    rows = _rows(closures, tb)
    values = [value for _layer, _naziv, value in rows]
    assert ("Joint Closures", "JC-1", "u-jc1") in rows, rows
    assert len(values) == 2 and all(values) and len(set(values)) == 2, "the paste kept the element's ID: %r" % rows


@pytest.mark.parametrize("order", ["target_not_editing", "target_saved_first", "source_saved_first"])
def test_a_moved_paste_gets_its_own_id(order, instance, tmp_path, monkeypatch):
    """Change element type run on a QGIS paste still waiting in its session: the move carries a copied ID, so the
    save looks for the feature it was copied from, and the saved original keeps it."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "JC-1")], closures)
    if order != "target_not_editing":
        assert tb.startEditing()
    _change_type(closures, copy.id(), tb, monkeypatch)
    for layer in ((closures, tb) if order == "source_saved_first" else (tb, closures)):
        if layer.isEditable():
            _save(layer)
    assert _ids(closures) == {"JC-1": "u-jc1"}, "the saved original lost its FiberQ ID"
    assert _ids(tb)["JC-1"] not in (None, "u-jc1"), "the moved paste kept the original's FiberQ ID"


def test_a_moved_paste_gets_its_own_id_after_a_discarded_move(instance, tmp_path, monkeypatch):
    """The discarded move leaves FiberQ vouching for the copy it made, which is gone. A paste of the element, then
    moved, is not that copy: the save still looks for the saved original, which keeps the ID."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    assert closures.rollBack() and tb.rollBack()
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "JC-1")], closures)
    _change_type(closures, copy.id(), tb, monkeypatch)
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1"}, "the saved original lost its FiberQ ID"
    assert _ids(tb)["JC-1"] not in (None, "u-jc1"), "the moved paste kept the original's FiberQ ID"


@pytest.mark.parametrize("trusted", [True, False])
def test_a_moved_fiberq_placement_keeps_its_id(trusted, instance, tmp_path, monkeypatch):
    """A FiberQ placement still waiting in its session, moved by Change element type, keeps its ID: while FiberQ
    vouches for it, and when it does not -- after a plugin reload, which empties the registry, the ID is one it
    never made -- because the move's exemption still keeps the source from counting."""
    from fiberq.utils import uuid_utils

    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    placed = _feature(closures, _point(30), naziv="placed", fiberq_uuid="u-placed")
    if trusted:
        uuid_utils.set_feature_uuid(placed, force_new=True)
    value = placed["fiberq_uuid"]
    assert closures.addFeature(placed)
    _change_type(closures, placed.id(), tb, monkeypatch)
    for layer in (tb, closures):
        if layer.isEditable():
            _save(layer)
    assert _ids(tb) == {"placed": value}, "the moved placement lost its FiberQ ID"
    assert _ids(closures) == {"JC-1": "u-jc1"}


@pytest.mark.parametrize("order", ["otb_first", "closures_first"])
def test_a_paste_moved_twice_gets_its_own_id(order, instance, tmp_path, monkeypatch):
    """Change element type run twice on a QGIS paste before any save, to TB and then to OTB, all three layers in
    edit mode: the second move carries the first one's check on, so the save still looks for the saved original,
    which keeps the ID. The second move took the first one's trust for FiberQ's own and kept the copied ID."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    copy, = _paste(closures, [_fid(closures, "JC-1")], closures)
    _change_type(closures, copy.id(), tb, monkeypatch)
    _change_type(tb, _fid(tb, "JC-1"), otb, monkeypatch)
    for layer in ((otb, tb, closures) if order == "otb_first" else (closures, tb, otb)):
        _save(layer)
    assert _ids(closures) == {"JC-1": "u-jc1"}, "the saved original lost its FiberQ ID"
    assert _ids(tb) == {}
    assert _ids(otb)["JC-1"] not in (None, "u-jc1"), "the paste moved twice kept the original's FiberQ ID"


@pytest.mark.parametrize("source, target, order", [
    ("saved", "otb", "copy_first"), ("saved", "otb", "move_first"), ("saved", "tb", None),
    ("placed", "otb", "copy_first"), ("placed", "otb", "move_first")])
def test_a_copy_made_before_a_move_leaves_the_id_on_the_moved_element(source, target, order, instance, tmp_path,
                                                                      monkeypatch):
    """A QGIS paste of an element into TB, then Change element type of the element, to OTB or to TB beside the
    paste, the three layers in edit mode: the moved element keeps its ID and the paste gets its own, in both save
    orders, for a saved closure and for a FiberQ placement still waiting in its session. The paste, the earlier add,
    kept the ID, and the moved element was given a new one or shared it."""
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    name, value = "JC-1", "u-jc1"
    if source == "placed":
        name = "placed"
        placed = _feature(closures, _point(30), naziv=name)
        uuid_utils.set_feature_uuid(placed)
        value = placed["fiberq_uuid"]
        errors = OperationErrors("test", None)
        assert add_and_save(closures, [placed], errors, save_open_session=False), errors.message()
    copy, = _paste(closures, [_fid(closures, name)], tb)
    assert tb.changeAttributeValue(copy.id(), tb.fields().indexOf("naziv"), "paste")
    moved_into = otb if target == "otb" else tb
    _change_type(closures, _fid(closures, name), moved_into, monkeypatch)
    for layer in ((otb, tb, closures) if order == "move_first" else (tb, otb, closures)):
        _save(layer)
    assert _ids(moved_into)[name] == value, "the moved element lost its FiberQ ID to a copy made before the move"
    assert _ids(tb)["paste"] not in (None, value), "the copy made before the move kept the element's FiberQ ID"
    assert name not in _ids(closures)


def test_a_copy_made_before_a_move_saved_at_once_leaves_the_id_on_the_moved_element(instance, tmp_path, monkeypatch):
    """A QGIS paste of JC-1 waits in OTB's session; then Change element type moves JC-1 into TB, which is not in edit
    mode, so the move is saved at once while the closure still holds the ID. The moved element keeps it: the move's
    source does not count against it, and the paste does not outrank it. The paste gets its own at its save."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert otb.startEditing()
    _paste(closures, [_fid(closures, "JC-1")], otb)
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    assert not tb.isEditable() and not closures.isEditable(), "premise: the move was saved at once"
    _save(otb)
    assert _ids(tb) == {"JC-1": "u-jc1"}, "the moved element lost its FiberQ ID"
    assert _ids(otb)["JC-1"] not in (None, "u-jc1"), "the paste kept the element's FiberQ ID"
    assert _ids(closures) == {}


def test_fiberq_undo_after_a_redo_removes_the_feature_it_put_back_and_keeps_a_copy(instance, tmp_path):
    """A FiberQ placement, saved; Joint Closures in edit mode, a QGIS paste of it within the layer, then FiberQ Undo
    and Redo, and the save: the feature Redo put back keeps the ID and the paste gets its own, so the next FiberQ
    Undo removes that feature and leaves the user's paste. The paste, the earlier add, kept the ID, and that Undo
    deleted it."""
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, _tb, _otb = _elements(instance, tmp_path)
    placed = _feature(closures, _point(30), naziv="placed")
    uuid_utils.set_feature_uuid(placed)
    value = placed["fiberq_uuid"]
    errors = OperationErrors("test", None)
    assert add_and_save(closures, [placed], errors), errors.message()
    undo = FiberQUndoManager(_Iface())
    undo.record_add(closures, placed)
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "placed")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    assert undo.undo() is True and undo.redo() is True
    _save(closures)
    ids = _ids(closures)
    assert ids["placed"] == value, "the feature FiberQ Redo put back lost its FiberQ ID to the paste"
    assert ids["paste"] not in (None, value), "the paste kept the placement's FiberQ ID"
    assert undo.undo() is True
    if closures.isEditable():
        _save(closures)
    assert sorted(_ids(closures)) == ["JC-1", "paste"], "FiberQ Undo removed the user's paste, not the placement"


def test_a_move_whose_delete_is_undone_leaves_the_id_on_the_original(instance, tmp_path, monkeypatch):
    """Change element type with both layers in edit mode, then QGIS's own Undo in Joint Closures takes the move's
    delete back: the element is in both layers, the closure keeps its ID and the copy in TB gets its own. FiberQ
    still vouched for the copy and kept the ID on it."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    assert closures.undoStack().count() == 1, "premise: the move's delete is Joint Closures' one command"
    closures.undoStack().undo()
    assert [f["naziv"] for f in closures.getFeatures()] == ["JC-1"], "premise: the delete was taken back"
    _save(tb)
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1"}
    assert _ids(tb)["JC-1"] not in (None, "u-jc1"), "the copy kept the ID of the closure whose delete was undone"


def test_a_double_move_whose_first_delete_is_rolled_back_leaves_the_id_on_the_original(instance, tmp_path,
                                                                                       monkeypatch):
    """JC-1 to TB, then that copy to OTB, the three layers in edit mode; then Joint Closures alone is rolled back,
    which brings JC-1 back: it keeps its ID and the copy in OTB gets its own. The second move's trust no longer
    knew the first move's source."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    _change_type(tb, _fid(tb, "JC-1"), otb, monkeypatch)
    assert closures.rollBack()
    _save(tb)
    _save(otb)
    assert _ids(closures) == {"JC-1": "u-jc1"}
    assert _ids(tb) == {}
    assert _ids(otb)["JC-1"] not in (None, "u-jc1"), "the copy kept the ID of the closure whose delete was rolled back"


def _placed(closures, leave_in_session=False):
    """A FiberQ placement named F in Joint Closures, as the element tools add it (``add_and_save``, then its undo
    record), saved, or left in the open session as the Objects tools leave it: its FiberQ ID and the undo manager."""
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    placed = _feature(closures, _point(30), naziv="F")
    uuid_utils.set_feature_uuid(placed)
    errors = OperationErrors("test", None)
    assert add_and_save(closures, [placed], errors, save_open_session=not leave_in_session), errors.message()
    undo = FiberQUndoManager(_Iface())
    undo.record_add(closures, placed)
    return str(placed["fiberq_uuid"]), undo


def _imported(closures):
    """Import points' add (``FiberQPlugin._add_one_point``) into Joint Closures' open session, named F: its ID."""
    import fiberq.main_plugin as mp
    from fiberq.utils.errors import OperationErrors

    plugin = mp.FiberQPlugin.__new__(mp.FiberQPlugin)
    plugin.iface = _Iface()
    with OperationErrors("import", None, absorb=True) as errors:
        closures.beginEditCommand("Import points")
        assert plugin._add_one_point(closures, QgsPointXY(30.0, 0.0), False, errors)
        closures.endEditCommand()
    fid = next(f.id() for f in closures.getFeatures() if f["naziv"] != "JC-1")
    assert closures.changeAttributeValue(fid, closures.fields().indexOf("naziv"), "F")
    return str(closures.getFeature(fid)["fiberq_uuid"])


def _undo_the_delete(layer, names):
    """QGIS's own Undo of ``layer``'s last command, a move's delete; ``names`` are the layer's features after it."""
    layer.undoStack().undo()
    assert sorted(f["naziv"] for f in layer.getFeatures()) == sorted(names), "premise: the move's delete was undone"


@pytest.mark.parametrize("order", ["tb_first", "closures_first"])
def test_an_imported_point_whose_move_is_undone_keeps_its_id(order, instance, tmp_path, monkeypatch):
    """Import points leaves its point in Joint Closures' open session, bound to its FiberQ ID; Change element type
    moves it to TB, also in edit mode, and QGIS's own Undo in Joint Closures takes the move's delete back. The point
    keeps its ID and the copy in TB gets its own, in both save orders. Saved from Joint Closures first, the copy,
    which FiberQ still vouched for, kept the ID, and the point was given a new one."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    value = _imported(closures)
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch)
    _undo_the_delete(closures, ["F", "JC-1"])
    for layer in ((tb, closures) if order == "tb_first" else (closures, tb)):
        _save(layer)
    assert _ids(closures)["F"] == value, "the imported point whose move was undone lost its FiberQ ID"
    assert _ids(tb)["F"] not in (None, value), "the move's copy kept the point's FiberQ ID"


@pytest.mark.parametrize("undone", ["first", "second"])
def test_an_imported_point_moved_twice_keeps_its_id_when_a_delete_is_undone(undone, instance, tmp_path, monkeypatch):
    """Import points' point moved to TB and on to OTB, the three layers in edit mode; QGIS's Undo in Joint Closures
    takes the first move's delete back, or in TB the second's; Joint Closures saved first. The feature brought back,
    the point or its first copy, keeps the point's ID, and the copy in OTB gets its own. The OTB copy, which FiberQ
    still vouched for, kept the ID."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    value = _imported(closures)
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch)
    _change_type(tb, _fid(tb, "F"), otb, monkeypatch)
    if undone == "first":
        _undo_the_delete(closures, ["F", "JC-1"])
    else:
        _undo_the_delete(tb, ["F"])
    for layer in (closures, tb, otb):
        _save(layer)
    back, gone = (closures, tb) if undone == "first" else (tb, closures)
    assert _ids(back)["F"] == value, "the feature whose delete was undone lost the point's FiberQ ID"
    assert _ids(otb)["F"] not in (None, value), "the second move's copy kept the point's FiberQ ID"
    assert "F" not in _ids(gone)


def test_an_imported_point_whose_move_is_undone_keeps_its_id_beside_its_paste(instance, tmp_path, monkeypatch):
    """An imported point, a QGIS paste of it within Joint Closures, the point moved to TB, and QGIS's Undo in Joint
    Closures takes the move's delete back; Joint Closures saved first. The point keeps its ID ahead of the paste and
    of the move's copy, which get their own. The copy, which FiberQ still vouched for, kept the ID."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    value = _imported(closures)
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch)
    _undo_the_delete(closures, ["F", "JC-1", "paste"])
    _save(closures)
    _save(tb)
    ids = _ids(closures)
    assert ids["F"] == value, "the imported point whose move was undone lost its FiberQ ID"
    assert ids["paste"] not in (None, value) and _ids(tb)["F"] not in (None, value, ids["paste"])


@pytest.mark.parametrize("order", ["tb_first", "closures_first"])
def test_a_placement_waiting_in_its_session_whose_move_is_undone_keeps_its_id(order, instance, tmp_path,
                                                                              monkeypatch):
    """The Objects tools' add waits in Joint Closures' session; Change element type moves it to TB, in edit mode,
    and QGIS's Undo in Joint Closures takes the move's delete back. The placement keeps its ID, the copy gets its
    own, and FiberQ Undo of the placement still removes it. Saved from Joint Closures first, the copy kept the ID,
    the placement was given a new one, and FiberQ Undo found nothing to remove."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch, undo)
    _undo_the_delete(closures, ["F", "JC-1"])
    for layer in ((tb, closures) if order == "tb_first" else (closures, tb)):
        _save(layer)
    assert _ids(closures)["F"] == value, "the placement whose move was undone lost its FiberQ ID"
    assert _ids(tb)["F"] not in (None, value), "the move's copy kept the placement's FiberQ ID"
    assert undo.undo() is True, "FiberQ Undo of the placement found nothing to remove"
    if closures.isEditable():
        _save(closures)
    assert "F" not in _ids(closures) and "F" in _ids(tb)


@pytest.mark.parametrize("order", ["closures_first", "tb_first"])
def test_an_id_typed_into_a_new_feature_stays_on_it_when_its_paste_is_moved(order, instance, tmp_path, monkeypatch):
    """An ID typed into a QGIS add in Joint Closures, as a feature pasted in from outside the project carries one,
    a QGIS paste of it within the layer, and the paste moved to TB with Change element type: a move from an unsaved
    copy, whose trust carries a check, names no original. The typed feature keeps its ID, and so does the moved
    paste, a pair rule B4 reports. The moved paste, the carrier of the checked trust, was named the original, and
    the typed feature was given a new ID."""
    from fiberq.core.identity_sync import find_duplicates

    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    _add(closures, _point(20), naziv="N", fiberq_uuid="u-typed")
    copy, = _paste(closures, [_fid(closures, "N")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "P")
    _change_type(closures, _fid(closures, "P"), tb, monkeypatch)
    for layer in ((closures, tb) if order == "closures_first" else (tb, closures)):
        _save(layer)
    assert _ids(closures)["N"] == "u-typed", "the typed original lost its ID to a moved copy of its paste"
    assert _ids(tb)["P"] == "u-typed" and sorted(find_duplicates(instance)) == ["u-typed"], "B4 does not see it"


def test_a_moved_paste_of_a_typed_id_is_not_named_the_original_in_its_new_layer(instance, tmp_path, monkeypatch):
    """As above, with a second QGIS paste of the typed feature made into TB, beside the moved paste. The move's
    trust carries a check, so the moved paste is not named the original in TB either: the typed feature, the moved
    paste and the second paste all keep the ID, and rule B4 reports the three. Step 3 named the moved paste the
    original in TB, as the carrier of the trust, and gave the second paste a new ID: a guess."""
    from fiberq.core.identity_sync import find_duplicates

    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    _add(closures, _point(20), naziv="N", fiberq_uuid="u-typed")
    copy, = _paste(closures, [_fid(closures, "N")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "P")
    _change_type(closures, _fid(closures, "P"), tb, monkeypatch)
    second, = _paste(closures, [_fid(closures, "N")], tb)
    assert tb.changeAttributeValue(second.id(), tb.fields().indexOf("naziv"), "Q")
    _save(tb)
    _save(closures)
    assert _ids(closures)["N"] == "u-typed", "the typed original lost its ID to a moved copy of its paste"
    assert _ids(tb) == {"P": "u-typed", "Q": "u-typed"}, "the sweep named the moved paste the original in TB"
    assert sorted(find_duplicates(instance)) == ["u-typed"], "rule B4 does not see the three"


@pytest.mark.parametrize("order", ["closures_first", "tb_first"])
def test_a_placement_whose_save_was_refused_keeps_its_id_when_its_paste_is_moved(order, instance, tmp_path,
                                                                                 monkeypatch):
    """A FiberQ placement whose save the data source refuses (a trigger rejects its name): it waits in the session,
    and that save used up FiberQ's trust in its ID. A QGIS paste of it within Joint Closures, moved to TB with
    Change element type (a checked trust); the cause cleared, and the saves. The placement keeps its ID, beside the
    moved paste (rule B4 reports the pair), and FiberQ Undo of the placement removes it. The moved paste was named
    the original and the placement was given a new ID."""
    closures, tb, _otb = _elements(instance, tmp_path)
    path = closures.source().partition("|layername=")[0]
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER refuse_bad BEFORE INSERT ON "Joint_Closures" WHEN NEW.naziv = 'BAD'
                      BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
        db.commit()
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    placed = _feature(closures, _point(30), naziv="BAD")
    uuid_utils.set_feature_uuid(placed)
    value = str(placed["fiberq_uuid"])
    assert not add_and_save(closures, [placed], OperationErrors("test", None)), "premise: the trigger refuses it"
    undo = FiberQUndoManager(_Iface())
    undo.record_add(closures, placed)
    assert tb.startEditing()
    copy, = _paste(closures, [_fid(closures, "BAD")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "P")
    _change_type(closures, _fid(closures, "P"), tb, monkeypatch, undo)
    assert closures.changeAttributeValue(_fid(closures, "BAD"), closures.fields().indexOf("naziv"), "F")
    for layer in ((closures, tb) if order == "closures_first" else (tb, closures)):
        _save(layer)
    assert _ids(closures)["F"] == value, "the placement lost its ID to the moved copy of its paste"
    assert undo.undo() is True, "FiberQ Undo did not remove the placement"
    if closures.isEditable():
        _save(closures)
    assert "F" not in _ids(closures) and "P" in _ids(tb)


@pytest.mark.parametrize("target", ["editing_saved_first", "saved_by_the_move"])
def test_an_imported_point_brought_back_after_its_moved_copy_was_saved_keeps_its_id(target, instance, tmp_path,
                                                                                    monkeypatch):
    """Import points' add waits in Joint Closures' session; Change element type moves it to TB, in edit mode and
    saved before anything else, or not in edit mode, which the move saves at once. QGIS's own Undo in Joint Closures
    then takes the move's delete back, and Joint Closures is saved. The point keeps its ID beside the moved copy
    saved before it, a pair rule B4 reports, as v1.7.0 leaves it. The copy's save had ended the move's record, so
    the point was not found brought back: the saved copy was named the original and the point given a new ID."""
    from fiberq.core.identity_sync import find_duplicates

    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    if target == "editing_saved_first":
        assert tb.startEditing()
    value = _imported(closures)
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch)
    if tb.isEditable():
        _save(tb)
    _undo_the_delete(closures, ["F", "JC-1"])
    _save(closures)
    assert _ids(closures)["F"] == value, "the point brought back lost its ID to its moved copy, saved before it"
    assert _ids(tb)["F"] == value and sorted(find_duplicates(instance)) == [value], "rule B4 does not see the pair"


def test_an_imported_point_brought_back_keeps_its_id_after_its_copy_was_saved_beside_a_paste(instance, tmp_path,
                                                                                             monkeypatch):
    """As above, TB in edit mode, with a QGIS paste of the moved copy made into OTB before TB's save: the copy's
    save finds the paste holding the ID too, and names the copy the original as the feature FiberQ bound the ID to.
    That save keeps the move's sources as well, so QGIS's Undo in Joint Closures still brings the point back with
    its ID. It ended the move's record, sources and all, and the point was given a new ID."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    value = _imported(closures)
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch)
    pasted, = _paste(tb, [_fid(tb, "F")], otb)
    assert otb.changeAttributeValue(pasted.id(), otb.fields().indexOf("naziv"), "P")
    _save(tb)
    _undo_the_delete(closures, ["F", "JC-1"])
    _save(closures)
    _save(otb)
    assert _ids(closures)["F"] == value, "the point brought back lost its ID to its moved copy, saved before it"
    assert _ids(tb)["F"] == value and _ids(otb)["P"] not in (None, value)


def test_fiberq_undo_removes_a_placement_brought_back_after_its_moved_copy_was_saved(instance, tmp_path,
                                                                                     monkeypatch):
    """The Objects tools' add waits in Joint Closures' session; Change element type moves it to TB, which is saved;
    QGIS's own Undo in Joint Closures brings the placement back, and Joint Closures is saved. The placement keeps
    its ID beside the copy (rule B4 reports the pair), and FiberQ Undo of the placement removes the placement: the
    first place FiberQ recorded for it whose feature still holds its ID. The placement was given a new ID, and
    FiberQ Undo found nothing to remove."""
    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch, undo)
    _save(tb)
    _undo_the_delete(closures, ["F", "JC-1"])
    _save(closures)
    assert _ids(closures)["F"] == value and _ids(tb)["F"] == value, "the placement brought back lost its ID"
    assert undo.undo() is True, "FiberQ Undo found nothing to remove"
    if closures.isEditable():
        _save(closures)
    assert "F" not in _ids(closures) and _ids(tb) == {"F": value}


@pytest.mark.parametrize("order", ["tb_first", "otb_first"])
def test_a_double_move_whose_second_delete_is_undone_leaves_the_id_on_the_first_copy(order, instance, tmp_path,
                                                                                     monkeypatch):
    """JC-1 to TB, then that copy to OTB, the three layers in edit mode; QGIS's Undo in TB takes the second move's
    delete back. The first move stands: the copy in TB keeps the ID and the one in OTB gets its own, in both save
    orders. Saved from TB first, the OTB copy, which FiberQ still vouched for, kept the ID."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    _change_type(tb, _fid(tb, "JC-1"), otb, monkeypatch)
    _undo_the_delete(tb, ["JC-1"])
    for layer in ((tb, otb, closures) if order == "tb_first" else (otb, tb, closures)):
        _save(layer)
    assert _ids(tb) == {"JC-1": "u-jc1"}, "the copy whose delete was undone lost its FiberQ ID"
    assert _ids(otb)["JC-1"] not in (None, "u-jc1"), "the second move's copy kept the FiberQ ID"
    assert _ids(closures) == {}


@pytest.mark.parametrize("order", ["tb_first", "closures_first"])
def test_fiberq_undo_after_a_redo_whose_move_is_undone_removes_the_feature(order, instance, tmp_path, monkeypatch):
    """A FiberQ placement, saved; Joint Closures and TB in edit mode; FiberQ Undo and Redo, which puts the feature
    back in the session bound to its ID; Change element type moves it to TB, and QGIS's Undo in Joint Closures takes
    the move's delete back. The feature Redo put back keeps its ID, the copy in TB gets its own, and the next FiberQ
    Undo removes that feature. Saved from Joint Closures first, the copy kept the ID and FiberQ Undo refused."""
    closures, tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing() and tb.startEditing()
    assert undo.undo() is True and undo.redo() is True
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch, undo)
    _undo_the_delete(closures, ["F", "JC-1"])
    for layer in ((tb, closures) if order == "tb_first" else (closures, tb)):
        _save(layer)
    assert _ids(closures)["F"] == value, "the feature FiberQ Redo put back lost its FiberQ ID to the move's copy"
    assert _ids(tb)["F"] not in (None, value), "the move's copy kept the FiberQ ID"
    assert undo.undo() is True, "FiberQ Undo refused"
    if closures.isEditable():
        _save(closures)
    assert "F" not in _ids(closures) and "F" in _ids(tb)


def test_fiberq_undo_after_a_redo_beside_a_paste_whose_move_is_undone_keeps_the_paste(instance, tmp_path,
                                                                                      monkeypatch):
    """As above, with a QGIS paste of the placement made within Joint Closures before the FiberQ Undo, and Joint
    Closures saved first: the feature Redo put back ranks ahead of the paste in its own layer too, so it keeps its
    ID, the paste and the copy get their own, and FiberQ Undo removes the feature and leaves the paste. The paste,
    the earlier add, kept the ID, and that Undo deleted the paste."""
    closures, tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing() and tb.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    assert undo.undo() is True and undo.redo() is True
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch, undo)
    _undo_the_delete(closures, ["F", "JC-1", "paste"])
    _save(closures)
    _save(tb)
    ids = _ids(closures)
    assert ids["F"] == value, "the feature FiberQ Redo put back lost its FiberQ ID to the paste"
    assert ids["paste"] not in (None, value) and _ids(tb)["F"] not in (None, value, ids["paste"])
    assert undo.undo() is True
    if closures.isEditable():
        _save(closures)
    assert sorted(_ids(closures)) == ["JC-1", "paste"], "FiberQ Undo removed the user's paste, not the feature"


def test_fiberq_undo_after_a_redo_beside_a_paste_elsewhere_whose_move_is_undone_keeps_the_paste(instance, tmp_path,
                                                                                                monkeypatch):
    """A FiberQ placement, saved; the three layers in edit mode, a QGIS paste of it into TB, then FiberQ Undo and
    Redo, the feature Redo put back moved to OTB, and QGIS's Undo in Joint Closures takes the move's delete back;
    Joint Closures saved first. That feature ranks ahead of the paste in TB, the earlier add, too: it keeps its ID,
    the paste and the copy get their own, and FiberQ Undo removes the feature and leaves the paste. The paste kept
    the ID, and the Undo refused."""
    closures, tb, otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], tb)
    assert tb.changeAttributeValue(copy.id(), tb.fields().indexOf("naziv"), "paste")
    assert undo.undo() is True and undo.redo() is True
    _change_type(closures, _fid(closures, "F"), otb, monkeypatch, undo)
    _undo_the_delete(closures, ["F", "JC-1"])
    for layer in (closures, tb, otb):
        _save(layer)
    assert _ids(closures)["F"] == value, "the feature FiberQ Redo put back lost its FiberQ ID to the paste"
    assert _ids(tb)["paste"] not in (None, value) and _ids(otb)["F"] not in (None, value, _ids(tb)["paste"])
    assert undo.undo() is True, "FiberQ Undo refused"
    if closures.isEditable():
        _save(closures)
    assert "F" not in _ids(closures) and "paste" in _ids(tb)


@pytest.mark.parametrize("order", ["tb_first", "closures_first"])
def test_a_moved_paste_whose_delete_is_undone_never_takes_the_id_from_the_saved_original(order, instance, tmp_path,
                                                                                         monkeypatch):
    """A QGIS paste of JC-1 within Joint Closures, moved to TB, both in edit mode, and QGIS's Undo in Joint Closures
    takes the move's delete back. The saved closure keeps its ID, and the move's copy gets its own. The paste is the
    feature brought back where a save finds it so: TB saved first ends the move's record with the trust, and at
    Joint Closures' save the paste is an ordinary copy of the saved closure and gets its own ID. Joint Closures saved
    first finds it brought back, and a feature brought back is never given a new ID, not even beside a saved
    feature: it keeps the closure's ID, and Validate rule B4 reports the pair."""
    from fiberq.core.identity_sync import find_duplicates

    closures, tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing()
    copy, = _paste(closures, [_fid(closures, "JC-1")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    _change_type(closures, copy.id(), tb, monkeypatch)
    _undo_the_delete(closures, ["JC-1", "paste"])
    for layer in ((tb, closures) if order == "tb_first" else (closures, tb)):
        _save(layer)
    ids = _ids(closures)
    assert ids["JC-1"] == "u-jc1", "the saved closure lost its FiberQ ID"
    assert _ids(tb)["paste"] not in (None, "u-jc1", ids["paste"]), "the move's copy kept a FiberQ ID it copied"
    if order == "tb_first":
        assert ids["paste"] not in (None, "u-jc1"), "the paste kept the closure's ID after the move's record ended"
        assert find_duplicates(instance) == {}
    else:
        assert ids["paste"] == "u-jc1", "the paste brought back was given a new FiberQ ID"
        assert sorted(find_duplicates(instance)) == ["u-jc1"], "rule B4 does not see the pair"


@pytest.mark.parametrize("order", ["tb_first", "otb_first"])
def test_a_deleted_feature_back_with_another_id_leaves_the_move_standing(order, instance, tmp_path, monkeypatch):
    """A QGIS paste of JC-1 waits in OTB; Change element type moves JC-1 to TB, both in edit mode; QGIS's Undo in
    Joint Closures brings JC-1 back, and the user types another FiberQ ID into it. The move's source is back but
    holds another ID: the move stands, so the copy in TB keeps u-jc1 and the paste, made before the move, gets its
    own. Taken for the source brought back, it ended the move's trust, and the paste, the earlier add, kept u-jc1."""
    closures, tb, otb = _elements(instance, tmp_path)
    assert closures.startEditing() and tb.startEditing() and otb.startEditing()
    _paste(closures, [_fid(closures, "JC-1")], otb)
    _change_type(closures, _fid(closures, "JC-1"), tb, monkeypatch)
    _undo_the_delete(closures, ["JC-1"])
    assert closures.changeAttributeValue(_fid(closures, "JC-1"), closures.fields().indexOf("fiberq_uuid"), "u-typed")
    for layer in ((tb, otb, closures) if order == "tb_first" else (otb, tb, closures)):
        _save(layer)
    assert _ids(tb) == {"JC-1": "u-jc1"}, "the moved element lost its FiberQ ID to the paste made before the move"
    assert _ids(otb)["JC-1"] not in (None, "u-jc1", "u-typed"), "the paste kept the element's FiberQ ID"
    assert _ids(closures) == {"JC-1": "u-typed"}


def _four(instance, tmp_path):
    return _gpkg(instance, str(tmp_path / "elements.gpkg"), {
        "Joint_Closures": ("Joint Closures", "Point", [(_point(0), "JC-1", "u-jc1")]),
        "TB": ("TB", "Point", []), "OTB": ("OTB", "Point", []), "Poles": ("Poles", "Point", [])})


@pytest.mark.parametrize("how", ["redo_otb_first", "redo_tb_first", "deleted_otb_first", "no_save_between"])
@pytest.mark.parametrize("source", ["saved", "imported"])
def test_a_move_whose_delete_is_undone_and_done_again_keeps_the_id_on_the_moved_element(source, how, instance,
                                                                                        tmp_path, monkeypatch):
    """A QGIS paste of the element into OTB (Q), the element moved to TB with Change element type (M), QGIS's Undo
    in Joint Closures (the element back), a QGIS paste of it into Poles saved while it is back, then the move's
    delete again (QGIS's Redo, or Delete), and the saves, OTB or TB first. The move stands: M keeps the element's
    ID, and the two pastes get their own. The Poles save, which decides on neither M nor the element brought back,
    leaves the move's trust standing; when it ended it, the paste made before the move took the ID from M. The
    element is the saved JC-1, or a point Import points left waiting in Joint Closures. ``no_save_between``: no
    Poles paste, the same outcome."""
    closures, tb, otb, poles = _four(instance, tmp_path)
    for layer in (closures, tb, otb, poles):
        assert layer.startEditing()
    if source == "imported":
        value, name = _imported(closures), "F"
    else:
        value, name = "u-jc1", "JC-1"
    _paste(closures, [_fid(closures, name)], otb)
    _change_type(closures, _fid(closures, name), tb, monkeypatch)
    stack = closures.undoStack()
    stack.undo()
    assert name in [f["naziv"] for f in closures.getFeatures()], "premise: the move's delete was undone"
    if how != "no_save_between":
        _paste(closures, [_fid(closures, name)], poles)
        _save(poles)
    if how.startswith("deleted"):
        closures.beginEditCommand("Delete feature")
        assert closures.deleteFeature(_fid(closures, name))
        closures.endEditCommand()
    else:
        stack.redo()
    assert name not in [f["naziv"] for f in closures.getFeatures()], "premise: the element is deleted again"
    for layer in ((tb, otb, closures, poles) if how == "redo_tb_first" else (otb, tb, closures, poles)):
        if layer.isEditable():
            _save(layer)
    assert _ids(tb) == {name: value}, "the moved element lost its FiberQ ID to a paste made before the move"
    assert _ids(otb)[name] not in (None, value), "the paste made before the move kept the element's FiberQ ID"
    if how != "no_save_between":
        assert _ids(poles)[name] not in (None, value), "the paste saved while the element was back kept its ID"


def test_a_feature_found_back_earlier_in_the_save_ranks_first_in_its_layer(project, hooked):
    """In an automatic group the layer a save starts from can find a feature whose delete by a FiberQ move was taken
    back, and end the move's trust, before that feature's own layer is swept in the same save. Step 3 still ranks
    the feature first there, ahead of an earlier copy in its layer, with no trust left to look at: on a provider that
    gives FiberQ Redo's re-add a new fid, the copy is the earlier add."""
    from fiberq.core.identity_sync import _Save

    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", "u-p1")])
    assert poles.startEditing()
    _add(poles, _point(10), naziv="copy", fiberq_uuid="u-x")
    back = _add(poles, _point(20), naziv="back", fiberq_uuid="u-x")
    save = _Save(hooked)
    save.restored = {"u-x": (poles.id(), back.id())}
    save.restored_in = {poles.id()}
    hooked._sweep(poles, save, None)
    values = {f["naziv"]: _text(f["fiberq_uuid"]) for f in poles.getFeatures()}
    assert values["back"] == "u-x", "the feature found back lost its FiberQ ID to an earlier copy in its layer"
    assert values["copy"] not in (None, "u-x")


def test_fiberq_undo_never_removes_an_unsaved_paste_of_a_feature_the_user_deleted(instance, tmp_path):
    """A FiberQ placement, saved; Joint Closures in edit mode, a QGIS paste of it within the layer, the placed
    feature deleted with QGIS, then FiberQ Undo of the placement, then the save. The feature FiberQ placed is gone,
    so the Undo has nothing to remove, and the user's paste stays. The Undo took the paste, the one feature holding
    the placement's FiberQ ID, for the placement and deleted it."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    closures.beginEditCommand("Delete feature")
    assert closures.deleteFeature(_fid(closures, "F"))
    closures.endEditCommand()
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert "paste" in _ids(closures), "FiberQ Undo removed the user's paste"
    assert undone is False, "FiberQ Undo answered for a feature the user had deleted"
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}


def test_fiberq_undo_after_the_placement_was_deleted_and_its_paste_saved_keeps_the_paste(instance, tmp_path):
    """As above, with the paste saved first, then the placed feature deleted and saved, then FiberQ Undo: the paste
    got its own FiberQ ID at its save and stays. Without the sweep it kept the placement's ID, and the Undo deleted
    it."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    _save(closures)
    assert closures.startEditing()
    closures.beginEditCommand("Delete feature")
    assert closures.deleteFeature(_fid(closures, "F"))
    closures.endEditCommand()
    _save(closures)
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    ids = _ids(closures)
    assert "paste" in ids, "FiberQ Undo removed the user's paste"
    assert ids["paste"] not in (None, value) and undone is False


def _placement_pasted_and_deleted(instance, tmp_path):
    """A FiberQ placement F, saved; Joint Closures in edit mode, a QGIS paste of F within it ("paste"), and F deleted
    with QGIS. The layer, F's FiberQ ID and the undo manager."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    closures.beginEditCommand("Delete feature")
    assert closures.deleteFeature(_fid(closures, "F"))
    closures.endEditCommand()
    return closures, value, undo


def test_fiberq_undo_pressed_again_after_the_save_keeps_the_users_paste(instance, tmp_path):
    """FiberQ Undo of a placement the user deleted refuses: the feature at the fid it recorded is gone. The user
    saves, and the paste keeps the placement's ID (a cut and paste); FiberQ Undo pressed again finds nothing at that
    fid either, and the paste stays. The second press followed the ID to the paste and deleted it."""
    closures, value, undo = _placement_pasted_and_deleted(instance, tmp_path)
    assert undo.undo() is False, "premise: FiberQ Undo refuses the user's unsaved paste"
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}, "premise: the saved paste keeps the placement's ID"
    undo.undo()
    if closures.isEditable():
        _save(closures)
    assert "paste" in _ids(closures), "FiberQ Undo removed the user's paste at the second press"


def test_fiberq_undo_says_it_cannot_tell_which_feature_it_recorded_when_it_refuses(instance, tmp_path):
    """The refusal says that FiberQ cannot tell which feature in the layer it recorded, so nothing was removed, and
    what may have happened to it: it is gone or was changed outside FiberQ, a save of it failed, another feature
    holds its FiberQ ID, FiberQ saved its layer to a GeoPackage, or the project was opened again. FiberQ Undo
    followed the ID to the user's paste and removed it."""
    closures, _value, undo = _placement_pasted_and_deleted(instance, tmp_path)
    assert undo.undo() is False
    said = undo.iface.messageBar().warnings
    assert said and ("FiberQ cannot tell which feature in Joint Closures it recorded, so nothing was removed: it is "
                     "gone or was changed outside FiberQ, a save of it failed, another feature holds its FiberQ "
                     "ID, FiberQ saved its layer to a GeoPackage, or the project was opened again") in said[-1], said
    assert not any("could not be saved" in text for text in said), said
    _save(closures)


def test_fiberq_undo_leaves_the_users_paste_moved_into_the_layer(instance, tmp_path, monkeypatch):
    """A FiberQ placement F, saved; a QGIS paste of it into TB; F deleted with QGIS; the paste changed into a Joint
    Closure with Change element type, which binds F's ID to the moved paste. FiberQ Undo of the placement finds
    nothing at the place it recorded and leaves the moved paste, the user's feature. It took the feature bound to
    the ID for FiberQ's own and deleted it."""
    closures, tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing() and tb.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], tb)
    assert tb.changeAttributeValue(copy.id(), tb.fields().indexOf("naziv"), "paste")
    closures.beginEditCommand("Delete feature")
    assert closures.deleteFeature(_fid(closures, "F"))
    closures.endEditCommand()
    _change_type(tb, _fid(tb, "paste"), closures, monkeypatch, undo)
    undone = undo.undo()
    for layer in (closures, tb):
        if layer.isEditable():
            _save(layer)
    assert "paste" in _ids(closures), "FiberQ Undo removed the user's paste moved into Joint Closures"
    assert undone is False


def test_fiberq_undo_after_a_saved_cut_and_paste_keeps_the_paste(instance, tmp_path):
    """A FiberQ placement F, saved; a QGIS paste of it within Joint Closures; F deleted with QGIS and the layer
    saved: the paste keeps F's ID (a cut and paste). FiberQ Undo of the placement, pressed for the first time now,
    finds nothing at the fid it recorded and leaves the paste, as v1.7.0 does. It followed the ID to the paste and
    deleted it."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing()
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    closures.beginEditCommand("Delete feature")
    assert closures.deleteFeature(_fid(closures, "F"))
    closures.endEditCommand()
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}, "premise: the saved paste keeps the placement's ID"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert "paste" in _ids(closures), "FiberQ Undo removed the user's saved paste at its first press"
    assert undone is False


def _waiting_placement_pasted_and_deleted(instance, tmp_path):
    """A FiberQ placement F left in Joint Closures' session (the Objects tools' add), a QGIS paste of it within the
    layer ("paste"), and F deleted with QGIS: the layer, F's FiberQ ID and the undo manager."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    closures.beginEditCommand("Delete feature")
    assert closures.deleteFeature(_fid(closures, "F"))
    closures.endEditCommand()
    return closures, value, undo


def test_fiberq_undo_removes_the_placement_the_user_brings_back_after_it_refused(instance, tmp_path):
    """The placement waits in the session, its paste is made and the placement deleted with QGIS: FiberQ Undo
    refuses, and keeps the operation while the session can still bring the placement back. QGIS's own Undo then
    takes the delete, the paste's rename and the paste back, and the user saves: the save tells FiberQ Undo the fid
    the placement was saved under, and FiberQ Undo pressed again removes it. The refusal marked the operation, which
    from then on tried the placement's temporary fid only, and refused it."""
    closures, value, undo = _waiting_placement_pasted_and_deleted(instance, tmp_path)
    assert undo.undo() is False and undo.can_undo(), "the refused operation was dropped"
    for _command in range(3):
        closures.undoStack().undo()
    assert sorted(f["naziv"] for f in closures.getFeatures()) == ["F", "JC-1"], "premise: F is back, the paste gone"
    _save(closures)
    assert undo.undo() is True, "FiberQ Undo refused the placement the user brought back"
    if closures.isEditable():
        _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1"}


def test_fiberq_undo_after_a_cut_and_paste_of_a_placement_waiting_in_its_session_keeps_the_paste(instance, tmp_path):
    """The placement waits in the session, its paste is made, the placement deleted with QGIS, and the user saves:
    the paste keeps the placement's ID (a cut and paste), the only feature of that save that holds it. The save does
    not give FiberQ Undo the paste's fid for the placement's temporary one, which named a feature deleted before the
    save: FiberQ Undo refuses and the paste stays. It followed the ID to the saved paste and deleted it."""
    closures, value, undo = _waiting_placement_pasted_and_deleted(instance, tmp_path)
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}, "premise: the saved paste keeps the placement's ID"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert "paste" in _ids(closures), "FiberQ Undo removed the user's saved paste for the placement"
    assert undone is False


def test_fiberq_undo_refuses_a_placement_whose_save_left_its_id_on_a_paste_too(instance, tmp_path):
    """A FiberQ placement whose save the data source refused waits in the session, FiberQ's trust in its ID used up
    by that save; a QGIS paste of it within the layer; the cause cleared and the save: nothing names either the
    original, so both keep the ID (rule B4 reports them). Two features of that commit hold the ID, so the commit
    gives FiberQ Undo neither's fid for the placement's temporary one: FiberQ Undo refuses and removes neither.
    It passes on a parent that looks the ID up, which finds two holders and refuses too: it pins the guard that
    maps a temporary fid only when exactly one saved feature holds the ID."""
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, _tb, _otb = _elements(instance, tmp_path)
    path = closures.source().partition("|layername=")[0]
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER refuse_bad BEFORE INSERT ON "Joint_Closures" WHEN NEW.naziv = 'BAD'
                      BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
        db.commit()
    placed = _feature(closures, _point(30), naziv="BAD")
    uuid_utils.set_feature_uuid(placed)
    value = str(placed["fiberq_uuid"])
    assert not add_and_save(closures, [placed], OperationErrors("test", None)), "premise: the trigger refuses it"
    undo = FiberQUndoManager(_Iface())
    undo.record_add(closures, placed)
    copy, = _paste(closures, [_fid(closures, "BAD")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    assert closures.changeAttributeValue(_fid(closures, "BAD"), closures.fields().indexOf("naziv"), "F")
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "F": value, "paste": value}, "premise: both keep the ID"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert sorted(_ids(closures)) == ["F", "JC-1", "paste"], "FiberQ Undo removed one of two holders of the ID"
    assert undone is False


def test_fiberq_undo_refuses_a_placement_whose_id_the_user_changed(instance, tmp_path):
    """A FiberQ placement, saved; the user types another FiberQ ID into it and saves. The feature at the fid FiberQ
    Undo recorded no longer holds the recorded ID, so FiberQ Undo refuses, says so, removes nothing, and drops the
    operation, which nothing unsaved can bring back. The ID the feature at a recorded fid must still hold also keeps
    a fid that came to name another feature from being followed. The refusal said nothing."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing()
    assert closures.changeAttributeValue(_fid(closures, "F"), closures.fields().indexOf("fiberq_uuid"), "u-typed")
    _save(closures)
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "F": "u-typed"}, "FiberQ Undo removed a feature with another ID"
    said = undo.iface.messageBar().warnings
    assert undone is False and said and "changed outside FiberQ" in said[-1], said
    assert not undo.can_undo(), "a refused undo that nothing can bring back stayed on the undo list"


@pytest.mark.parametrize("editing", ["neither", "both_saved"])
def test_fiberq_undo_removes_a_placement_change_element_type_moved(editing, instance, tmp_path, monkeypatch):
    """A FiberQ placement, saved, changed to TB with Change element type, which saves both layers at once, or with
    both in edit mode, saved after it: the move tells FiberQ Undo where the element went, and FiberQ Undo of the
    placement removes it from TB. It looked for the placement in Joint Closures only, and refused."""
    closures, tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    if editing == "both_saved":
        assert closures.startEditing() and tb.startEditing()
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch, undo)
    for layer in (closures, tb):
        if layer.isEditable():
            _save(layer)
    assert _ids(tb) == {"F": value}, "premise: the element moved to TB with its ID"
    assert undo.undo() is True, "FiberQ Undo did not follow the element FiberQ moved"
    for layer in (closures, tb):
        if layer.isEditable():
            _save(layer)
    assert _ids(tb) == {} and _ids(closures) == {"JC-1": "u-jc1"}


def test_fiberq_undo_connects_a_layers_saves_only_while_it_names_an_add_waiting_there(instance, tmp_path):
    """FiberQ Undo names an add waiting in an edit session by its temporary fid, and connects that layer's
    committedFeaturesAdded, once, to learn the fid the add is saved under; it disconnects when no operation names a
    feature there by a temporary fid any more: once the save gave both their saved fids, at clear() and at detach().
    It connected nothing, and looked the saved feature up by its ID."""
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, tb, _otb = _elements(instance, tmp_path)
    undo = FiberQUndoManager(_Iface())

    def place(name, x):
        placed = _feature(closures, _point(x), naziv=name, fiberq_uuid="u-" + name)
        assert add_and_save(closures, [placed], OperationErrors("test", None), save_open_session=False)
        undo.record_add(closures, placed)
        return placed

    assert closures.startEditing()
    place("A", 10)
    place("B", 20)
    assert closures.receivers(closures.committedFeaturesAdded) == 1, "the saves of the layer are not followed once"
    assert tb.receivers(tb.committedFeaturesAdded) == 0
    _save(closures)
    assert closures.receivers(closures.committedFeaturesAdded) == 0, "still connected with no add waiting"
    assert [closures.getFeature(op.feature_id)["naziv"] for op in undo._undo_stack] == ["A", "B"], \
        "the save did not give each operation its feature's saved fid"
    assert closures.startEditing()
    place("C", 30)
    undo.clear()
    assert closures.receivers(closures.committedFeaturesAdded) == 0, "clear() left the layer connected"
    place("D", 40)
    undo.detach()
    undo.detach()
    assert closures.receivers(closures.committedFeaturesAdded) == 0, "detach() left the layer connected"
    closures.rollBack()


def test_fiberq_undo_removes_a_placement_moved_away_and_back(instance, tmp_path, monkeypatch):
    """A FiberQ placement, saved, changed to TB and back to Joint Closures with Change element type, both layers in
    edit mode: each move tells FiberQ Undo where the element went, so FiberQ Undo of the placement removes the
    element now in Joint Closures, waiting for the save, at the first press."""
    closures, tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    assert closures.startEditing() and tb.startEditing()
    _change_type(closures, _fid(closures, "F"), tb, monkeypatch, undo)
    _change_type(tb, _fid(tb, "F"), closures, monkeypatch, undo)
    assert [f["fiberq_uuid"] for f in closures.getFeatures() if f["naziv"] == "F"] == [value], "premise"
    assert undo.undo() is True, "FiberQ Undo refused FiberQ's own moved-back element"
    for layer in (closures, tb):
        _save(layer)
    assert _ids(closures) == {"JC-1": "u-jc1"} and _ids(tb) == {}, (_ids(closures), _ids(tb))


def test_fiberq_undo_removes_its_placement_after_qgis_undo_takes_its_undo_and_redo_back(instance, tmp_path):
    """A FiberQ placement, saved; Joint Closures in edit mode; FiberQ Undo deletes the placement in the session and
    FiberQ Redo puts it back there under a temporary fid; QGIS's Undo, pressed twice in the layer, takes the re-add
    and the delete back, so the placement is at its saved fid again, with its ID. FiberQ Undo removes it. FiberQ
    Redo's re-add dropped the place it replaced, and FiberQ Undo refused."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    value, undo = _placed(closures)
    saved = _fid(closures, "F")
    assert closures.startEditing()
    assert undo.undo() is True and undo.redo() is True
    for _command in range(2):
        closures.undoStack().undo()
    names = sorted(f["naziv"] for f in closures.getFeatures())
    assert names == ["F", "JC-1"] and closures.getFeature(saved)["fiberq_uuid"] == value, "premise: F is back"
    assert undo.undo() is True, "FiberQ Undo refused the placement QGIS's Undo put back"
    if closures.isEditable():
        _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1"}


def test_fiberq_redo_beside_a_placement_qgis_undo_brought_back_in_its_session_leaves_both_the_id(instance, tmp_path):
    """A FiberQ placement F waits in Joint Closures' session, as the Objects tools leave it; FiberQ Undo deletes it
    there and QGIS's Undo takes that delete back, so F waits again holding its FiberQ ID; FiberQ Redo puts the
    feature back beside F and, F holding the ID, FiberQ vouches for neither; the user saves. Nothing names either
    the original, so both keep the ID (rule B4 reports them), and two features of that commit hold it, so it gives
    FiberQ Undo neither's fid: FiberQ Undo refuses and removes neither. FiberQ Redo vouched for its re-add against
    F: the save gave F a new ID, and FiberQ Undo removed the re-add, which left the recorded ID on no feature."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    assert undo.undo() is True
    closures.undoStack().undo()
    assert [f["fiberq_uuid"] for f in closures.getFeatures() if f["naziv"] == "F"] == [value], \
        "premise: QGIS's Undo brought F back in the session"
    assert undo.redo() is True
    _save(closures)

    def rows():
        path, _, table = closures.source().partition("|layername=")
        with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
            return sorted(db.execute('SELECT naziv, fiberq_uuid FROM "%s"' % table).fetchall())
    assert rows() == [("F", value), ("F", value), ("JC-1", "u-jc1")], "the save gave one of the two a new ID"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert rows() == [("F", value), ("F", value), ("JC-1", "u-jc1")], "FiberQ Undo removed one of the two holders"
    assert undone is False


def test_fiberq_redo_beside_an_earlier_re_add_still_waiting_leaves_both_re_adds_the_id(instance, tmp_path):
    """A FiberQ placement F waits in Joint Closures' session, as the Objects tools leave it; FiberQ Undo deletes it
    there and QGIS's Undo takes that delete back; FiberQ Redo puts the feature back beside F (the first re-add),
    vouching for neither; FiberQ Undo then deletes F, the operation's first place, which still holds the ID; FiberQ
    Redo puts the feature back again while the first re-add still waits there holding the ID, so FiberQ vouches for
    neither again; the user saves. Both re-adds keep the recorded ID (rule B4 reports them), two features of that
    commit hold it, so it gives FiberQ Undo neither's fid, and FiberQ Undo refuses and removes neither. The second
    FiberQ Redo vouched for its re-add, which the save named the original, and the first re-add was given a new
    ID."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    assert undo.undo() is True
    closures.undoStack().undo()
    assert [f["fiberq_uuid"] for f in closures.getFeatures() if f["naziv"] == "F"] == [value], \
        "premise: QGIS's Undo brought F back in the session"
    assert undo.redo() is True
    assert undo.undo() is True
    assert undo.redo() is True
    assert [f["fiberq_uuid"] for f in closures.getFeatures() if f["naziv"] == "F"] == [value, value], \
        "premise: F is gone and two re-adds of it wait in the session"
    _save(closures)

    def rows():
        path, _, table = closures.source().partition("|layername=")
        with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
            return sorted(db.execute('SELECT naziv, fiberq_uuid FROM "%s"' % table).fetchall())
    assert rows() == [("F", value), ("F", value), ("JC-1", "u-jc1")], "the save gave one of the re-adds a new ID"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert rows() == [("F", value), ("F", value), ("JC-1", "u-jc1")], "FiberQ Undo removed one of the re-adds"
    assert undone is False


def test_fiberq_undo_follows_the_save_of_a_placement_made_after_the_project_was_read_again(instance, tmp_path):
    """A FiberQ placement waits in Joint Closures' session; the user discards the session and the project is read
    again (opened anew, or Project > Revert), which gives the Joint Closures read again the id the closed project's
    had; a new placement waits there and the user saves. The save gives FiberQ Undo the new placement's saved fid,
    and FiberQ Undo removes it. The connection to the closed project's layer, deleted with it, stood for the new
    layer's, so nothing gave FiberQ Undo the saved fid, and it refused."""
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, _tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    _first, undo = _placed(closures, leave_in_session=True)
    first_id = closures.id()
    path = str(tmp_path / "network.qgs")
    assert instance.write(path)
    closures.rollBack()
    assert instance.read(path)
    again, = instance.mapLayersByName("Joint Closures")
    assert again.id() == first_id, "premise: the layer read again has the closed project's layer id"
    assert again.startEditing()
    placed = _feature(again, _point(60), naziv="G")
    uuid_utils.set_feature_uuid(placed)
    errors = OperationErrors("test", None)
    assert add_and_save(again, [placed], errors, save_open_session=False), errors.message()
    undo.record_add(again, placed)
    _save(again)
    assert undo.undo() is True, "FiberQ Undo refused the placement saved after the project was read again"
    if again.isEditable():
        _save(again)
    assert _ids(again) == {"JC-1": "u-jc1"}


def test_fiberq_undo_does_not_follow_a_move_out_of_a_memory_layer_read_again(instance, tmp_path, monkeypatch):
    """A FiberQ placement F is saved in Joint Closures, here a memory layer, at fid 1; the project is read again, and
    the memory layer comes back empty under the same id and hands its fids out again. The user pastes a copy of F
    taken before, which the save puts at fid 1 holding F's ID, and moves it to TB with Change element type. That
    move is not F's: FiberQ Undo refuses and the moved paste stays. FiberQ Undo took the move for F's and removed
    the moved paste."""
    closures = _memory(instance, "Joint Closures", "Point", [])
    tb = _memory(instance, "TB", "Point", [])
    value, undo = _placed(closures)
    assert _fid(closures, "F") == 1, "premise: F is saved at fid 1"
    copy = QgsFeature(closures.getFeature(1))
    ids = closures.id(), tb.id()
    path = str(tmp_path / "network.qgs")
    assert instance.write(path)
    assert instance.read(path)
    again, tb_again = (instance.mapLayer(layer_id) for layer_id in ids)
    assert again.featureCount() == 0, "premise: the memory layer read again is empty"
    assert again.startEditing()
    _paste_copy(copy, again)
    _save(again)
    assert _fid(again, "F") == 1 and _ids(again) == {"F": value}, "premise: the paste holds F's ID at fid 1"
    _change_type(again, 1, tb_again, monkeypatch, undo)
    for layer in (again, tb_again):
        if layer.isEditable():
            _save(layer)
    assert _ids(tb_again) == {"F": value} and _ids(again) == {}, "premise: the move kept the paste's ID"
    undone = undo.undo()
    if tb_again.isEditable():
        _save(tb_again)
    assert _ids(tb_again) == {"F": value}, "FiberQ Undo removed the moved paste"
    assert undone is False


def test_fiberq_undo_refuses_a_fid_of_a_memory_layer_with_no_id_column_read_again(instance, tmp_path):
    """FiberQ Undo records a feature saved at fid 1 of a memory layer that has no FiberQ ID column, so it names the
    feature by its fid only; the project is read again, the memory layer comes back empty under the same id, and
    the user adds a feature there, saved at fid 1. That is not the feature FiberQ recorded: FiberQ Undo refuses
    and the user's feature stays. FiberQ Undo removed the user's feature."""
    from fiberq.core.undo_manager import FiberQUndoManager

    notes = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string", "Survey points", "memory")
    instance.addMapLayer(notes)
    assert notes.startEditing()
    assert notes.addFeature(_feature(notes, _point(30), naziv="F"))
    _save(notes)
    undo = FiberQUndoManager(_Iface())
    undo.record_add(notes, notes.getFeature(1))
    layer_id = notes.id()
    path = str(tmp_path / "network.qgs")
    assert instance.write(path)
    assert instance.read(path)
    again = instance.mapLayer(layer_id)
    assert again.featureCount() == 0, "premise: the memory layer read again is empty"
    assert again.startEditing()
    assert again.addFeature(_feature(again, _point(60), naziv="user"))
    _save(again)
    assert [(f.id(), f["naziv"]) for f in again.getFeatures()] == [(1, "user")], "premise: the add took fid 1"
    undone = undo.undo()
    if again.isEditable():
        _save(again)
    assert [f["naziv"] for f in again.getFeatures()] == ["user"], "FiberQ Undo removed the user's feature"
    assert undone is False


def _sqlite_closures(instance, path, provider):
    """Joint Closures holding JC-1 in an SQLite file at ``path``: read through OGR, or written as a SpatiaLite
    database and read through the spatialite provider. Added to ``instance``."""
    from qgis.core import QgsDataSourceUri

    mem = QgsVectorLayer("Point?crs=EPSG:3857&%s" % POINT_FIELDS, "joint_closures", "memory")
    assert mem.dataProvider().addFeatures([_feature(mem, _point(0), naziv="JC-1", fiberq_uuid="u-jc1")])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "SQLite"
    options.layerName = "joint_closures"
    if provider == "spatialite":
        options.datasourceOptions = ["SPATIALITE=YES"]
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    if provider == "ogr":
        layer = QgsVectorLayer("%s|layername=joint_closures" % path, "Joint Closures", "ogr")
    else:
        uri = QgsDataSourceUri()
        uri.setDatabase(path)
        uri.setDataSource("", "joint_closures", "GEOMETRY")
        layer = QgsVectorLayer(uri.uri(), "Joint Closures", "spatialite")
    assert layer.isValid() and layer.providerType() == provider
    instance.addMapLayer(layer)
    return layer


@pytest.mark.parametrize("provider", ["ogr", "spatialite"])
def test_fiberq_undo_removes_a_placement_in_an_sqlite_file_read_again(provider, instance, tmp_path):
    """A FiberQ placement F is saved in Joint Closures, an SQLite file read through OGR, or a SpatiaLite database
    read through the spatialite provider; the project is written and read again, and the layer read again has the
    id it had and F its fid, holding its ID. FiberQ Undo removes F. A place in such a layer was held to the layer
    object it was recorded in, and FiberQ Undo refused F once the project was read again."""
    from qgis.core import QgsProviderRegistry

    if provider not in QgsProviderRegistry.instance().providerList():
        pytest.skip("this QGIS has no %s provider" % provider)
    closures = _sqlite_closures(instance, str(tmp_path / "elements.sqlite"), provider)
    value, undo = _placed(closures)
    fid = _fid(closures, "F")
    layer_id = closures.id()
    path = str(tmp_path / "network.qgs")
    assert instance.write(path)
    assert instance.read(path)
    again = instance.mapLayer(layer_id)
    assert again is not None and again.getFeature(fid)["fiberq_uuid"] == value, \
        "premise: the layer read again holds F at its fid"
    assert undo.undo() is True, "FiberQ Undo refused F in the layer read again"
    if again.isEditable():
        _save(again)
    assert [f["naziv"] for f in again.getFeatures()] == ["JC-1"]


def test_fiberq_undo_follows_the_save_of_a_placement_waiting_in_a_buffered_transaction_group(instance, tmp_path):
    """A buffered transaction group (QGIS 3.26+) edits the project's layers in one session, whatever their data
    source, and saves them together. A FiberQ placement waits there; at the save QGIS still lists it among the
    commit's adds, but the layer no longer reads it back by its temporary fid, so the add is read from the edit
    buffer: once the save has gone through the operation takes the saved fid, the layer's signals are let go, and
    FiberQ Undo removes the placement. The operation kept the temporary fid, which named nothing after the save, the
    connection stayed, and FiberQ Undo refused."""
    if not hasattr(instance, "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    from qgis.core import Qgis

    mode = instance.transactionMode()
    assert instance.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
    try:
        closures, _tb, _otb = _elements(instance, tmp_path)
        assert closures.startEditing()
        value, undo = _placed(closures, leave_in_session=True)
        op, = undo._undo_stack
        assert op.feature_id < 0 and closures.receivers(closures.committedFeaturesAdded) == 1, \
            "premise: the placement waits in the session under a temporary fid"
        _save(closures)
        assert op.feature_id is not None and op.feature_id >= 0, \
            "the save did not give the operation the placement's saved fid: %r" % op.feature_id
        assert closures.getFeature(op.feature_id)["fiberq_uuid"] == value
        assert closures.receivers(closures.committedFeaturesAdded) == 0, "still connected after the save"
        assert undo.undo() is True, "FiberQ Undo refused the placement saved in a buffered transaction group"
        if closures.isEditable():
            _save(closures)
        assert _ids(closures) == {"JC-1": "u-jc1"}
    finally:
        for layer in instance.mapLayers().values():
            if layer.isEditable():
                layer.rollBack()
        instance.setTransactionMode(mode)


@pytest.fixture
def buffered(instance):
    """``instance`` in a buffered transaction group (QGIS 3.26+); every session discarded and the mode put back
    after the test."""
    if not hasattr(instance, "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")
    from qgis.core import Qgis

    mode = instance.transactionMode()
    assert instance.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
    yield instance
    for layer in instance.mapLayers().values():
        if layer.isEditable():
            layer.rollBack()
    instance.setTransactionMode(mode)


def _refusing(instance, tmp_path):
    """Joint Closures (JC-1) and TB (TB-1) in one GeoPackage whose TB refuses a feature renamed BAD."""
    path = str(tmp_path / "elements.gpkg")
    closures, tb = _gpkg(instance, path, {
        "Joint_Closures": ("Joint Closures", "Point", [(_point(0), "JC-1", "u-jc1")]),
        "TB": ("TB", "Point", [(_point(100), "TB-1", "u-tb1")])})
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER refuse_bad BEFORE UPDATE OF naziv ON "TB" WHEN NEW.naziv = 'BAD'
                      BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
        db.commit()
    return closures, tb


def _refused_save(closures, tb):
    """The user renames TB-1 to a name the GeoPackage refuses and saves the group: QGIS saves the adds, then the
    rename fails, and QGIS takes the file back and drops the session's adds."""
    assert tb.changeAttributeValue(_fid(tb, "TB-1"), tb.fields().indexOf("naziv"), "BAD")
    assert not closures.commitChanges(), "premise: the data source refuses the save"


@pytest.mark.parametrize("pasted", ["before_the_next_save", "after_it"])
def test_fiberq_undo_keeps_the_users_paste_after_a_buffered_save_the_data_source_refused(pasted, buffered, tmp_path):
    """A buffered transaction group; a FiberQ placement F waits in Joint Closures; the user renames TB-1, which the
    GeoPackage refuses, and saves: QGIS saves F, the rename fails, and QGIS takes the file back and drops F from the
    session. The user pastes a copy of F taken before that save, takes the rename back with QGIS's Undo and saves,
    or saves and then pastes and saves: the GeoPackage gives the paste the fid F was given at the refused save. An
    operation takes the saved fid only once the save has gone through, and only while the feature saved there
    holds its ID, so FiberQ Undo refuses and keeps the paste. It took F's fid at the refused save, and removed the
    paste."""
    closures, tb = _refusing(buffered, tmp_path)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    copy = QgsFeature(closures.getFeature(_fid(closures, "F")))
    copy["naziv"] = "paste"
    given = []

    def note(_layer_id, features):
        given.extend(feature.id() for feature in features)
    closures.committedFeaturesAdded.connect(note)
    _refused_save(closures, tb)
    closures.committedFeaturesAdded.disconnect(note)
    assert given and "F" not in [f["naziv"] for f in closures.getFeatures()] and "F" not in _ids(closures), \
        "premise: QGIS saved F, then dropped it with the refused save"
    if pasted == "before_the_next_save":
        _paste_copy(copy, closures)
    tb.undoStack().undo()
    _save(closures)
    if pasted == "after_it":
        assert closures.startEditing()
        _paste_copy(copy, closures)
        _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value} and _fid(closures, "paste") in given, \
        "premise: the paste holds F's ID at the fid F was given at the refused save"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}, "FiberQ Undo removed the user's paste"
    assert undone is False


#: The project's signals FiberQ Undo connects nothing to.
_PROJECT_SIGNALS = ("cleared", "readProject", "layersAdded", "layerWasAdded", "layersWillBeRemoved",
                    "layerWillBeRemoved", "layersRemoved", "transactionGroupsChanged")


def _receivers(layer, project):
    """The slots of ``layer``'s committedFeaturesAdded and afterCommitChanges, and of ``project``'s signals."""
    return ((layer.receivers(layer.committedFeaturesAdded), layer.receivers(layer.afterCommitChanges)),
            {name: project.receivers(getattr(project, name)) for name in _PROJECT_SIGNALS if hasattr(project, name)})


@pytest.mark.parametrize("end", ["saved", "refused_then_saved", "refused_then_undo", "refused_then_redo",
                                 "refused_then_clear", "refused_then_detach"])
def test_fiberq_undo_follows_a_buffered_save_only_until_it_ends(end, buffered, tmp_path):
    """A FiberQ placement F waits in a buffered transaction group. When the group's save has saved the adds, FiberQ
    Undo keeps F's operation on its temporary fid and connects the layer's afterCommitChanges, which QGIS emits only
    when the save goes through, beside its committedFeaturesAdded. It lets both go when the save ends: at once when
    it went through, where the operation takes F's saved fid; after a save the data source refused, at the layer's
    next save (which saves a new placement G, whose operation takes G's saved fid), at the next FiberQ Undo or Redo
    and at detach(), called twice, where F's place names nothing, and at clear(), which drops the operation.
    Nothing of the project's is connected. The operation took the saved fid when the adds were saved, and no
    afterCommitChanges was connected."""
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, tb = _refusing(buffered, tmp_path)
    before = _receivers(closures, buffered)
    assert closures.startEditing()
    _value, undo = _placed(closures, leave_in_session=True)
    f_op, = undo._undo_stack
    temporary = f_op.feature_id
    seen = []

    def during(_layer_id, _features):
        seen.append((f_op.feature_id, closures.receivers(closures.afterCommitChanges)))
    closures.committedFeaturesAdded.connect(during)
    if end == "saved":
        _save(closures)
    else:
        _refused_save(closures, tb)
    closures.committedFeaturesAdded.disconnect(during)
    assert seen == [(temporary, before[0][1] + 1)], "the operation took a fid before the save went through"
    if end == "saved":
        assert closures.getFeature(f_op.feature_id)["naziv"] == "F", "the save did not give F its saved fid"
    else:
        assert _receivers(closures, buffered) == ((before[0][0] + 1, before[0][1] + 1), before[1]), \
            "the refused save's places are not waiting for its end"
        if end == "refused_then_saved":
            g = _feature(closures, _point(40), naziv="G")
            uuid_utils.set_feature_uuid(g)
            assert add_and_save(closures, [g], OperationErrors("test", None), save_open_session=False)
            undo.record_add(closures, g)
            tb.undoStack().undo()
            _save(closures)
            assert closures.getFeature(undo._undo_stack[-1].feature_id)["naziv"] == "G", \
                "the save did not give G its saved fid"
        elif end == "refused_then_undo":
            assert undo.undo() is False
        elif end == "refused_then_redo":
            assert undo.redo() is False
        elif end == "refused_then_clear":
            undo.clear()
        else:
            undo.detach()
            undo.detach()
        if end != "refused_then_clear":
            assert f_op.feature_id is None, "F's place names a fid of the save that failed"
    assert _receivers(closures, buffered) == before, "FiberQ Undo left a connection"


@pytest.mark.parametrize("first", ["went_through", "replaced", "refused"])
def test_fiberq_undo_decides_a_buffered_save_s_wait_once_the_save_s_call_returned(first, buffered, tmp_path):
    """A FiberQ placement waits in a buffered transaction group, and the group's save has saved the adds, so its
    operation waits for the save's end. At the first turn of the event loop after the save's call returned, a wait
    still there belongs to a save the data source refused, and is decided: the placement is not in the file, so
    its place names nothing, and the layer's committedFeaturesAdded and afterCommitChanges are back at the slots
    they had. Nothing is decided again after a save that went through, nor for a wait that another refused save of
    the layer, which saved a new placement, put in place of the first. Nothing of the project's is connected. The
    wait outlived the event loop, and its connections stayed until the next FiberQ Undo or Redo."""
    from qgis.PyQt.QtCore import QCoreApplication

    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures, tb = _refusing(buffered, tmp_path)
    before = _receivers(closures, buffered)
    layer_id = closures.id()
    assert closures.startEditing()
    _value, undo = _placed(closures, leave_in_session=True)
    last = undo._undo_stack[-1]

    def place(name, x):
        feature = _feature(closures, _point(x), naziv=name)
        uuid_utils.set_feature_uuid(feature)
        assert add_and_save(closures, [feature], OperationErrors("test", None), save_open_session=False)
        undo.record_add(closures, feature)
        return undo._undo_stack[-1]
    if first == "went_through":
        _save(closures)
        saved = last.feature_id
        assert saved is not None and saved >= 0, "premise: the save gave the placement its saved fid"
        QCoreApplication.processEvents()
        assert last.feature_id == saved and layer_id not in undo._pending, "a save that went through was decided again"
        assert closures.startEditing()
        last = place("G", 40)
        _refused_save(closures, tb)
    else:
        _refused_save(closures, tb)
        if first == "replaced":
            stale = undo._pending[layer_id][1]
            last = place("G", 40)
            assert not closures.commitChanges(), "premise: the data source refuses the save again"
            waiting = undo._pending[layer_id]
            assert waiting[1] is not stale, "premise: the second save's wait replaced the first's"
            undo._ended(layer_id, stale)
            assert undo._pending.get(layer_id) is waiting and last.feature_id < 0, "a replaced wait was decided"
    assert layer_id in undo._pending and last.feature_id < 0, "premise: the refused save's places wait"
    QCoreApplication.processEvents()
    assert last.feature_id is None and layer_id not in undo._pending, \
        "the refused save's wait was not decided once the event loop ran"
    assert _receivers(closures, buffered) == before, "FiberQ Undo left a connection once the event loop ran"


def _event_loop(seconds, until=lambda: False):
    """Turns of the event loop, a few milliseconds apart, for ``seconds`` or until ``until()`` holds; whether it
    holds then."""
    from qgis.PyQt.QtCore import QCoreApplication

    deadline = time.monotonic() + seconds
    while not until() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    return until()


@pytest.mark.parametrize("save", ["refused", "went_through"])
def test_fiberq_undo_decides_a_buffered_save_s_wait_only_once_its_commit_call_returned(save, buffered, tmp_path):
    """A FiberQ placement F waits in a buffered transaction group, and the slot of another plugin, connected to Joint
    Closures' committedFeaturesAdded after FiberQ Undo's, runs an event loop inside the save's commit call
    (processEvents, as a modal dialog does). F's add is still among the edit buffer's adds there, so the call is
    still running, and FiberQ Undo does not decide the wait: it looks again a moment later. When the data source
    refuses the save, QGIS drops F and hands its fid out again: once the call returned, F's place names nothing, the
    user's paste of F, saved at that fid, stays, and FiberQ Undo refuses. When the save goes through, F's operation
    takes F's saved fid when QGIS says so, and FiberQ Undo removes F. Either way the layer is back at the slots it
    had. The wait was decided inside the call on the fid the save had given F so far: after the refused save F's
    place named the fid QGIS handed out again, and FiberQ Undo removed the paste."""
    from qgis.PyQt.QtCore import QCoreApplication

    closures, tb = _refusing(buffered, tmp_path)
    before = _receivers(closures, buffered)
    layer_id = closures.id()
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    f_op = undo._undo_stack[-1]
    temporary = f_op.feature_id
    copy = QgsFeature(closures.getFeature(_fid(closures, "F")))
    copy["naziv"] = "paste"
    inside = []

    def modal(_layer_id, features):
        QCoreApplication.processEvents()
        inside.append((layer_id in undo._pending, f_op.feature_id, [feature.id() for feature in features]))
    closures.committedFeaturesAdded.connect(modal)
    if save == "refused":
        _refused_save(closures, tb)
    else:
        _save(closures)
    closures.committedFeaturesAdded.disconnect(modal)
    assert len(inside) == 1, "premise: the other plugin's slot ran once, inside the commit call"
    assert inside[0][:2] == (True, temporary), \
        "the wait was decided inside the commit call, before QGIS refused or kept the save: %r" % (inside,)
    if save == "refused":
        assert _event_loop(2.0, lambda: layer_id not in undo._pending), \
            "the refused save's wait was not decided once the commit call returned"
        assert f_op.feature_id is None, "F's place names a fid of the save QGIS refused"
        tb.undoStack().undo()
        _paste_copy(copy, closures)
        _save(closures)
        QCoreApplication.processEvents()
        assert _ids(closures) == {"JC-1": "u-jc1", "paste": value} and _fid(closures, "paste") in inside[0][2], \
            "premise: the paste holds F's ID at the fid F was given at the refused save"
        undone = undo.undo()
        if closures.isEditable():
            _save(closures)
        assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}, "FiberQ Undo removed the user's paste"
        assert undone is False
    else:
        assert layer_id not in undo._pending and closures.getFeature(f_op.feature_id)["naziv"] == "F", \
            "the save did not give F its saved fid"
        _event_loop(0.2)
        assert undo.undo() is True, "FiberQ Undo refused F"
        if closures.isEditable():
            _save(closures)
        assert _ids(closures) == {"JC-1": "u-jc1"}
    assert _receivers(closures, buffered) == before, "FiberQ Undo left a connection"


def _refusing_closures(instance, tmp_path):
    """Joint Closures (JC-1, JC-2) in a GeoPackage that refuses a closure renamed BAD."""
    path = str(tmp_path / "elements.gpkg")
    closures, = _gpkg(instance, path, {"Joint_Closures": (
        "Joint Closures", "Point", [(_point(0), "JC-1", "u-jc1"), (_point(10), "JC-2", "u-jc2")])})
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER refuse_bad BEFORE UPDATE OF naziv ON "Joint_Closures" WHEN NEW.naziv = 'BAD'
                      BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
        db.commit()
    return closures


def _moved_and_saved(closures, refused):
    """The user moves JC-1 and, for a save the data source refuses, renames JC-2 to BAD; then saves the group.
    QGIS saves a layer's adds, then its geometry changes, then its attribute changes."""
    assert closures.changeGeometry(_fid(closures, "JC-1"), _point(5))
    if refused:
        assert closures.changeAttributeValue(_fid(closures, "JC-2"), closures.fields().indexOf("naziv"), "BAD")
        assert not closures.commitChanges(), "premise: the data source refuses the save"
    else:
        _save(closures)


@pytest.mark.parametrize("save", ["refused", "went_through"])
def test_fiberq_undo_decides_a_buffered_save_s_wait_only_once_its_commit_call_returned_also_after_the_adds(
        save, buffered, tmp_path):
    """A FiberQ placement F waits in Joint Closures in a buffered transaction group; the user moves JC-1 and, for the
    refused save, renames JC-2 to a name the GeoPackage refuses, and saves. The slot of another plugin, connected to
    Joint Closures' committedGeometriesChanges, runs an event loop inside the save's commit call (processEvents, as
    a modal dialog does), after QGIS saved the layer's adds: F has left the edit buffer's adds there, but the
    layer's data provider still holds the group's transaction, so the call is still running, and FiberQ Undo does
    not decide the wait. When the data source refuses the rename, QGIS takes the file back and hands F's fid out
    again: once the call returned, F's place names nothing, the user's paste of F, saved at that fid, stays, and
    FiberQ Undo refuses. When the save goes through, FiberQ Undo removes F. The wait was decided inside the call on
    the fid the save had given F: after the refused save F's place named the fid QGIS handed out again, and FiberQ
    Undo removed the paste."""
    from qgis.PyQt.QtCore import QCoreApplication

    closures = _refusing_closures(buffered, tmp_path)
    before = _receivers(closures, buffered)
    layer_id = closures.id()
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    f_op = undo._undo_stack[-1]
    temporary = f_op.feature_id
    copy = QgsFeature(closures.getFeature(_fid(closures, "F")))
    copy["naziv"] = "paste"
    given, inside = [], []

    def note(_layer_id, features):
        given.extend(feature.id() for feature in features)

    def modal(*_args):
        QCoreApplication.processEvents()
        buffer = closures.editBuffer()
        inside.append((layer_id in undo._pending, f_op.feature_id, buffer.isFeatureAdded(temporary)))
    closures.committedFeaturesAdded.connect(note)
    closures.committedGeometriesChanges.connect(modal)
    _moved_and_saved(closures, refused=save == "refused")
    closures.committedGeometriesChanges.disconnect(modal)
    closures.committedFeaturesAdded.disconnect(note)
    assert len(inside) == 1 and inside[0][2] is False and len(given) == 1, \
        "premise: the other plugin's slot ran once, inside the commit call, after QGIS saved F: %r" % (inside,)
    assert inside[0][:2] == (True, temporary), \
        "the wait was decided inside the commit call, before QGIS refused or kept the save: %r" % (inside,)
    if save == "refused":
        assert _event_loop(2.0, lambda: layer_id not in undo._pending), \
            "the refused save's wait was not decided once the commit call returned"
        assert f_op.feature_id is None, "F's place names a fid of the save QGIS refused"
        closures.undoStack().undo()
        _paste_copy(copy, closures)
        _save(closures)
        QCoreApplication.processEvents()
        assert _ids(closures) == {"JC-1": "u-jc1", "JC-2": "u-jc2", "paste": value} and \
            _fid(closures, "paste") == given[0], "premise: the paste holds F's ID at the fid F was given"
        undone = undo.undo()
        if closures.isEditable():
            _save(closures)
        assert "paste" in _ids(closures), "FiberQ Undo removed the user's paste"
        assert undone is False
    else:
        assert layer_id not in undo._pending and closures.getFeature(f_op.feature_id)["naziv"] == "F", \
            "the save did not give F its saved fid"
        _event_loop(0.2)
        assert undo.undo() is True, "FiberQ Undo refused F"
        if closures.isEditable():
            _save(closures)
        assert _ids(closures) == {"JC-1": "u-jc1", "JC-2": "u-jc2"}
    assert _receivers(closures, buffered) == before, "FiberQ Undo left a connection"


@pytest.mark.parametrize("step", ["adds", "geometries"])
@pytest.mark.parametrize("save", ["went_through", "refused"])
def test_fiberq_undo_pressed_while_a_buffered_save_runs_leaves_its_wait_open_and_says_so(step, save, buffered,
                                                                                         tmp_path):
    """A FiberQ placement F waits in Joint Closures in a buffered transaction group; the user moves JC-1 (and, for the
    refused save, renames JC-2 to a name the GeoPackage refuses) and saves. The slot of another plugin, connected to
    Joint Closures' committedFeaturesAdded or, a step later, to its committedGeometriesChanges, runs an event loop
    inside the save's commit call, where the user presses FiberQ Undo. The save is still running, so FiberQ Undo
    leaves F's wait and its own list as they are, removes nothing and says that Joint Closures is still being saved.
    Once the save went through, the next press removes F. Once the data source refused it, QGIS took the file back
    and hands F's fid out again: the next press refuses, saying among the causes that a save of it failed, and the
    user's paste of F, saved at that fid, stays. Pressed at the adds, FiberQ Undo ended the wait, F's place then naming
    nothing, and refused F, saying among the causes that a save of it failed, also when the save went through;
    pressed at the geometry changes, it removed F inside the commit call, also when the save was then refused."""
    from qgis.PyQt.QtCore import QCoreApplication

    closures = _refusing_closures(buffered, tmp_path)
    layer_id = closures.id()
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    f_op = undo._undo_stack[-1]
    temporary = f_op.feature_id
    copy = QgsFeature(closures.getFeature(_fid(closures, "F")))
    copy["naziv"] = "paste"
    said = undo.iface.messageBar().warnings
    given, inside = [], []

    def note(_layer_id, features):
        given.extend(feature.id() for feature in features)

    def press(*_args):
        QCoreApplication.processEvents()
        inside.append((undo.undo(), said[-1:], layer_id in undo._pending, f_op.feature_id, list(undo._undo_stack)))
    signal = closures.committedFeaturesAdded if step == "adds" else closures.committedGeometriesChanges
    closures.committedFeaturesAdded.connect(note)
    signal.connect(press)
    _moved_and_saved(closures, refused=save == "refused")
    signal.disconnect(press)
    closures.committedFeaturesAdded.disconnect(note)
    assert len(inside) == 1 and len(given) == 1, "premise: the user pressed FiberQ Undo once, inside the commit call"
    undone, message, waiting, fid, stacked = inside[0]
    assert undone is False and message == [
        "Joint Closures is still being saved, so nothing was undone and this has been left on the undo list. Undo "
        "again once the save is done."], "FiberQ Undo did not say that the save still runs: %r" % (inside,)
    assert waiting and fid == temporary and stacked == [f_op], \
        "FiberQ Undo ended F's wait or took F's operation off its list inside the commit call: %r" % (inside,)
    if save == "went_through":
        assert closures.getFeature(f_op.feature_id)["naziv"] == "F", "the save did not give F its saved fid"
        _event_loop(0.2)
        assert undo.undo() is True, "FiberQ Undo refused F once the save went through: %r" % said
        if closures.isEditable():
            _save(closures)
        assert _ids(closures) == {"JC-1": "u-jc1", "JC-2": "u-jc2"}
    else:
        assert _event_loop(2.0, lambda: layer_id not in undo._pending), \
            "the refused save's wait was not decided once the commit call returned"
        assert f_op.feature_id is None, "F's place names a fid of the save QGIS refused"
        closures.undoStack().undo()
        _paste_copy(copy, closures)
        _save(closures)
        assert _ids(closures)["paste"] == value and _fid(closures, "paste") == given[0], \
            "premise: the paste holds F's ID at the fid F was given"
        undone = undo.undo()
        if closures.isEditable():
            _save(closures)
        assert "paste" in _ids(closures), "FiberQ Undo removed the user's paste"
        assert undone is False and "a save of it failed" in said[-1], said[-1:]


def test_fiberq_redo_pressed_while_a_buffered_save_runs_leaves_its_wait_open_and_says_so(buffered, tmp_path):
    """FiberQ placements F and G wait in Joint Closures in a buffered transaction group, and FiberQ Undo has taken G
    back; the user saves. The slot of another plugin, connected to Joint Closures' committedFeaturesAdded, runs an
    event loop inside the save's commit call, where the user presses FiberQ Redo. The save is still running, so
    FiberQ Redo leaves F's wait and its own list as they are, adds nothing and says that Joint Closures is still
    being saved. Once the save went through, FiberQ Redo puts G back, and FiberQ Undo removes G, then F. The press
    inside the call ended F's wait, F's place then naming nothing, and said it put G back, which the layer did not
    hold after the save; FiberQ Undo then refused, naming the causes."""
    from qgis.PyQt.QtCore import QCoreApplication

    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors, add_and_save

    closures = _refusing_closures(buffered, tmp_path)
    layer_id = closures.id()
    assert closures.startEditing()
    _value, undo = _placed(closures, leave_in_session=True)
    f_op = undo._undo_stack[-1]
    g = _feature(closures, _point(40), naziv="G")
    uuid_utils.set_feature_uuid(g)
    assert add_and_save(closures, [g], OperationErrors("test", None), save_open_session=False)
    undo.record_add(closures, g)
    assert undo.undo() is True and len(undo._redo_stack) == 1, "premise: FiberQ Undo took G back in the session"
    g_op = undo._redo_stack[-1]
    said = undo.iface.messageBar().warnings
    inside = []

    def press(*_args):
        QCoreApplication.processEvents()
        inside.append((undo.redo(), said[-1:], layer_id in undo._pending, list(undo._redo_stack)))
    closures.committedFeaturesAdded.connect(press)
    _save(closures)
    closures.committedFeaturesAdded.disconnect(press)
    assert len(inside) == 1, "premise: the user pressed FiberQ Redo once, inside the commit call"
    redone, message, waiting, stacked = inside[0]
    assert redone is False and message == [
        "Joint Closures is still being saved, so nothing was redone and this has been left on the redo list. Redo "
        "again once the save is done."], "FiberQ Redo did not say that the save still runs: %r" % (inside,)
    assert waiting and stacked == [g_op], \
        "FiberQ Redo ended F's wait or took G's operation off its list inside the commit call: %r" % (inside,)
    assert closures.getFeature(f_op.feature_id)["naziv"] == "F", "the save did not give F its saved fid"
    _event_loop(0.2)
    assert undo.redo() is True, "FiberQ Redo did not put G back once the save went through: %r" % said
    if closures.isEditable():
        _save(closures)
    assert sorted(_ids(closures)) == ["F", "G", "JC-1", "JC-2"]
    assert undo.undo() is True and undo.undo() is True, "FiberQ Undo refused G or F: %r" % said
    if closures.isEditable():
        _save(closures)
    assert sorted(_ids(closures)) == ["JC-1", "JC-2"]


LOOKS_DRIVER = r'''
import functools
import json
import os
import sys
import time

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY,
                       QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtCore import QCoreApplication, QTimer
from fiberq.core.undo_manager import FiberQUndoManager


class Bar:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class Iface:
    def messageBar(self):
        return Bar()

    def mainWindow(self):
        return None


project = QgsProject.instance()
if hasattr(project, "setTransactionMode"):
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
else:
    project.setAutoTransaction(True)
PATH = os.path.join(os.getcwd(), "elements.gpkg")
mem = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string&field=fiberq_uuid:string", "Joint_Closures", "memory")
feature = QgsFeature(mem.fields())
feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(0.0, 0.0)))
feature.setAttribute("naziv", "JC-1")
feature.setAttribute("fiberq_uuid", "u-jc1")
assert mem.dataProvider().addFeatures([feature])[0]
options = QgsVectorFileWriter.SaveVectorOptions()
options.driverName = "GPKG"
options.layerName = "Joint_Closures"
error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
closures = QgsVectorLayer(PATH + "|layername=Joint_Closures", "Joint Closures", "ogr")
assert closures.isValid()
project.addMapLayer(closures)
assert closures.startEditing()
held = closures.dataProvider().transaction() is not None
undo = FiberQUndoManager(Iface())
looks = []


def look(layer_id, slot):
    looks.append(time.monotonic())
    return FiberQUndoManager._ended(undo, layer_id, slot)


undo._ended = look
layer_id = closures.id()
slot = functools.partial(undo._confirmed, layer_id)
closures.afterCommitChanges.connect(slot)
undo._pending[layer_id] = (closures, slot, {})
QTimer.singleShot(0, functools.partial(undo._ended, layer_id, slot))
deadline = time.monotonic() + 0.5
while time.monotonic() < deadline:
    QCoreApplication.processEvents()
    time.sleep(0.005)
result = {"held": held, "looks": len(looks), "waiting": layer_id in undo._pending}
closures.rollBack()
print("RESULT " + json.dumps(result), flush=True)
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def test_fiberq_undo_s_look_at_a_wait_ends_it_where_no_buffered_save_runs(tmp_path):
    """In a child process: an automatic transaction group (QGIS 3.22's automatic transactions), Joint Closures in
    its edit session, whose data provider holds the group's transaction for the whole session; a wait put in place
    as a buffered save leaves one, and a look at it queued for the event loop. FiberQ Undo looks again at a wait
    while a buffered save's commit call still runs, which it tells by the provider holding the buffered group's
    transaction; here that tells nothing, so the first look ends the wait, and it is the only one in half a second
    of the event loop. A look that took any transaction for a running save looked every 50 ms for as long as the
    session stayed open."""
    script = tmp_path / "undo_looks.py"
    script.write_text(LOOKS_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    assert result["held"], "premise: the provider holds the group's transaction in the edit session\n%s" % output
    assert result["looks"] == 1 and not result["waiting"], \
        "FiberQ Undo kept looking at the wait: %r\n%s" % (result, output)


@pytest.mark.parametrize("gone", ["layer_removed", "project_cleared"])
def test_fiberq_undo_ends_a_refused_buffered_save_s_wait_with_its_deleted_layer_and_logs_nothing(
        gone, buffered, tmp_path):
    """A FiberQ placement F waits in a buffered transaction group, and the data source refuses the save. Before the
    event loop runs, a script removes Joint Closures from the project, or discards the group's edits, as the desktop
    does before it clears a project, and clears the project; either deletes the layer. At the next turn of the
    event loop the wait ends with the layer: F's place names nothing, FiberQ Undo neither waits for that save nor
    follows the layer's saves any more, nothing of the project's is connected, and it writes nothing to the log. It
    read the deleted layer and logged a warning."""
    from qgis.PyQt import sip
    from qgis.PyQt.QtCore import QCoreApplication

    from fiberq.core import undo_manager

    def project_slots():
        return {name: buffered.receivers(getattr(buffered, name)) for name in _PROJECT_SIGNALS
                if hasattr(buffered, name)}
    closures, tb = _refusing(buffered, tmp_path)
    before = project_slots()
    layer_id = closures.id()
    assert closures.startEditing()
    _value, undo = _placed(closures, leave_in_session=True)
    f_op = undo._undo_stack[-1]
    _refused_save(closures, tb)
    assert layer_id in undo._pending and layer_id in undo._watched, "premise: the refused save's places wait"
    lines = []

    class Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Lines(logging.WARNING)
    undo_manager.logger.addHandler(handler)
    try:
        if gone == "layer_removed":
            buffered.removeMapLayer(layer_id)
        else:
            assert closures.rollBack(), "premise: the group's edits discarded"
            buffered.clear()
        assert sip.isdeleted(closures), "premise: the layer was deleted"
        QCoreApplication.processEvents()
        _event_loop(0.2)
    finally:
        undo_manager.logger.removeHandler(handler)
    assert not lines, "FiberQ Undo wrote to the log: %r" % lines
    assert not undo._pending and not undo._watched, "FiberQ Undo still waits for the save or follows the layer"
    assert f_op.feature_id is None, "F's place names a fid of the save QGIS refused"
    assert project_slots() == before, "FiberQ Undo connected something of the project's"


def _row_into_file(path, table, fid, naziv=None, value=None):
    """Put a row ``fid`` holding ``naziv`` and the FiberQ ID ``value``, with no geometry, into ``table`` of the
    GeoPackage ``path`` through a connection of its own, as a save that kept it leaves the file; with no ``naziv``,
    take the row ``fid`` out and the table's AUTOINCREMENT sequence back below it, as a save taken back leaves the
    file, so that the next add is given ``fid`` again. The table's R-tree triggers name functions plain SQLite
    lacks: with no geometry they call none of them, but SQLite looks them up."""
    with contextlib.closing(sqlite3.connect(path)) as db:
        for name in ("ST_IsEmpty", "ST_MinX", "ST_MaxX", "ST_MinY", "ST_MaxY"):
            db.create_function(name, 1, lambda _geometry: None)
        if naziv is None:
            db.execute('DELETE FROM "%s" WHERE fid = ?' % table, (fid,))
            db.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (fid - 1, table))
        else:
            db.execute('INSERT INTO "%s" (fid, naziv, fiberq_uuid) VALUES (?, ?, ?)' % table, (fid, naziv, value))
        db.commit()


def test_fiberq_undo_removes_its_placement_a_second_layer_kept_through_a_refused_buffered_save(buffered, tmp_path):
    """A buffered transaction group; Joint Closures is also open in a second layer (Duplicate Layer); a FiberQ
    placement F waits there. The user renames TB-1, which the GeoPackage refuses, and saves: QGIS saves F, the
    rename fails, and QGIS reports the save failed and drops F from its edit buffer, while the second layer of the
    table can keep F in the file at the fid the save gave it. It does not every time, so the test puts F's row
    there itself, through a connection of its own, when QGIS did not, before the event loop runs. At the first
    turn of the event loop after the save's call returned, F's operation takes that fid, F holding its ID there,
    and FiberQ Undo removes F. The operation waited for an end that never came, FiberQ Undo ended the wait as a
    failed save, and refused F."""
    from qgis.PyQt.QtCore import QCoreApplication

    closures, tb = _refusing(buffered, tmp_path)
    second = closures.clone()
    second.setName("Joint Closures copy")
    buffered.addMapLayer(second)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    given = []

    def note(_layer_id, features):
        given.extend(feature.id() for feature in features)
    closures.committedFeaturesAdded.connect(note)
    _refused_save(closures, tb)
    closures.committedFeaturesAdded.disconnect(note)
    assert len(given) == 1 and not closures.editBuffer().addedFeatures(), \
        "premise: QGIS saved F, then dropped it from its edit buffer: %r" % given
    if _ids(closures).get("F") != value:
        _row_into_file(str(tmp_path / "elements.gpkg"), "Joint_Closures", given[0], "F", value)
    assert closures.getFeature(given[0])["fiberq_uuid"] == value, "premise: the file holds F at its saved fid"
    QCoreApplication.processEvents()
    assert undo.undo() is True, "FiberQ Undo refused the placement the file kept"
    tb.undoStack().undo()
    _save(closures)
    assert _ids(closures) == {"JC-1": "u-jc1"}


def test_fiberq_undo_keeps_a_paste_saved_through_a_second_layer_after_a_refused_buffered_save(buffered, tmp_path):
    """A buffered transaction group; Joint Closures is also open in a second layer (Duplicate Layer); a FiberQ
    placement F waits in Joint Closures, and the user copies it. The user renames TB-1, which the GeoPackage
    refuses, and saves: QGIS saves F, the rename fails, and QGIS drops F and takes the file back. The second layer
    of the table can keep F in the file; it does not every time, so the test takes F's row out itself, through a
    connection of its own, when QGIS left it there, before the event loop runs. Then the user takes the rename back
    with QGIS's Undo, pastes the copy of F into the second layer and saves, which goes through: the GeoPackage gives
    the paste the fid F was given. F's operation was decided at the first turn of the event loop after the refused
    save's call returned, F not in the file, so its place names nothing, and FiberQ Undo refuses and keeps the
    paste. The operation still waited, the later save's afterCommitChanges gave it the paste's fid, and FiberQ Undo
    removed the paste."""
    from qgis.PyQt.QtCore import QCoreApplication

    closures, tb = _refusing(buffered, tmp_path)
    second = closures.clone()
    second.setName("Joint Closures copy")
    buffered.addMapLayer(second)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    copy = QgsFeature(closures.getFeature(_fid(closures, "F")))
    copy["naziv"] = "paste"
    given = []

    def note(_layer_id, features):
        given.extend(feature.id() for feature in features)
    closures.committedFeaturesAdded.connect(note)
    _refused_save(closures, tb)
    closures.committedFeaturesAdded.disconnect(note)
    assert len(given) == 1 and not closures.editBuffer().addedFeatures(), \
        "premise: QGIS saved F, then dropped it from its edit buffer: %r" % given
    if "F" in _ids(closures):
        _row_into_file(str(tmp_path / "elements.gpkg"), "Joint_Closures", given[0])
    assert "F" not in _ids(closures), "premise: the file does not hold F"
    QCoreApplication.processEvents()
    assert second.isEditable(), "premise: the second layer is in the group's session"
    tb.undoStack().undo()
    _paste_copy(copy, second)
    _save(second)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value} and _fid(closures, "paste") in given, \
        "premise: the paste holds F's ID at the fid F was given at the refused save"
    undone = undo.undo()
    for layer in (closures, second):
        if layer.isEditable():
            _save(layer)
    assert _ids(closures) == {"JC-1": "u-jc1", "paste": value}, "FiberQ Undo removed the user's paste"
    assert undone is False


UNLOAD_DRIVER = r'''
import contextlib
import json
import os
import sqlite3
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext,
                       QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from support.fake_iface import FakeIface
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils import uuid_utils
from fiberq.utils.errors import OperationErrors, add_and_save

project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
if not hasattr(project, "setTransactionMode"):
    print("RESULT " + json.dumps({"skip": "buffered transaction groups arrived in QGIS 3.26"}), flush=True)
    os._exit(0)
project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
PATH = os.path.join(os.getcwd(), "elements.gpkg")
for table, naziv, uuid, x in (("Joint_Closures", "JC-1", "u-jc1", 0.0), ("TB", "TB-1", "u-tb1", 100.0)):
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string&field=fiberq_uuid:string", table, "memory")
    feature = QgsFeature(mem.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, 0.0)))
    feature.setAttribute("naziv", naziv)
    feature.setAttribute("fiberq_uuid", uuid)
    assert mem.dataProvider().addFeatures([feature])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
with contextlib.closing(sqlite3.connect(PATH)) as db:
    db.execute("""CREATE TRIGGER refuse_bad BEFORE UPDATE OF naziv ON "TB" WHEN NEW.naziv = 'BAD'
                  BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
    db.commit()
closures = QgsVectorLayer(PATH + "|layername=Joint_Closures", "Joint Closures", "ogr")
tb = QgsVectorLayer(PATH + "|layername=TB", "TB", "ogr")
assert closures.isValid() and tb.isValid()

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()


def receivers():
    return [closures.receivers(closures.committedFeaturesAdded), closures.receivers(closures.afterCommitChanges)]


bare = receivers()
project.addMapLayers([closures, tb])
before = receivers()
assert closures.startEditing()
placed = QgsFeature(closures.fields())
placed.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(30.0, 0.0)))
placed.setAttribute("naziv", "F")
uuid_utils.set_feature_uuid(placed)
assert add_and_save(closures, [placed], OperationErrors("test", None), save_open_session=False)
plugin.undo_manager.record_add(closures, placed)
assert tb.changeAttributeValue(next(f.id() for f in tb.getFeatures()), tb.fields().indexOf("naziv"), "BAD")
saved = closures.commitChanges()
waiting = receivers()
plugin.unload()
after = receivers()
print("RESULT " + json.dumps({"saved": saved, "bare": bare, "before": before, "waiting": waiting, "after": after}),
      flush=True)
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def test_unload_lets_go_of_a_buffered_save_that_the_data_source_refused(tmp_path):
    """In a child process, with the plugin started by initGui: a FiberQ placement waits in a buffered transaction
    group, and the data source refuses the save after QGIS saved the adds, so FiberQ Undo's connections to the
    layer's committedFeaturesAdded and afterCommitChanges wait for an end that never comes. unload lets both go,
    with the slot the commit dispatcher keeps on each layer's afterCommitChanges from v1.8.0, and the layer is back
    at the slots it had before the project held it. No afterCommitChanges was connected."""
    script = tmp_path / "undo_unload.py"
    script.write_text(UNLOAD_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    if result.get("skip"):
        pytest.skip(result["skip"])
    assert "DONE" in output, output
    before = result["before"]
    assert result["saved"] is False, "premise: the data source refuses the save\n%s" % output
    assert result["waiting"] == [before[0] + 1, before[1] + 1], \
        "the refused save's places are not waiting for its end: %r\n%s" % (result, output)
    assert result["after"] == result["bare"], "unload left a connection: %r\n%s" % (result, output)


SWITCH_DRIVER = r'''
import contextlib
import json
import os
import sqlite3
import sys

REPO = @@REPO@@
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext,
                       QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtCore import QCoreApplication
from support.fake_iface import FakeIface
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils import uuid_utils
from fiberq.utils.errors import OperationErrors, add_and_save

project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
if not hasattr(project, "setTransactionMode"):
    print("RESULT " + json.dumps({"skip": "buffered transaction groups arrived in QGIS 3.26"}), flush=True)
    os._exit(0)
project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
PATH = os.path.join(os.getcwd(), "elements.gpkg")
for table, naziv, uuid, x in (("Joint_Closures", "JC-1", "u-jc1", 0.0), ("TB", "TB-1", "u-tb1", 100.0)):
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string&field=fiberq_uuid:string", table, "memory")
    feature = QgsFeature(mem.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, 0.0)))
    feature.setAttribute("naziv", naziv)
    feature.setAttribute("fiberq_uuid", uuid)
    assert mem.dataProvider().addFeatures([feature])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
with contextlib.closing(sqlite3.connect(PATH)) as db:
    db.execute("""CREATE TRIGGER refuse_bad BEFORE UPDATE OF naziv ON "TB" WHEN NEW.naziv = 'BAD'
                  BEGIN SELECT RAISE(ABORT, 'refused'); END;""")
    db.commit()
closures = QgsVectorLayer(PATH + "|layername=Joint_Closures", "Joint Closures", "ogr")
tb = QgsVectorLayer(PATH + "|layername=TB", "TB", "ogr")
assert closures.isValid() and tb.isValid()

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
project.addMapLayers([closures, tb])


def rows():
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
        return sorted(list(row) for row in db.execute('SELECT fid, naziv, fiberq_uuid FROM "Joint_Closures"'))


assert closures.startEditing()
placed = QgsFeature(closures.fields())
placed.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(30.0, 0.0)))
placed.setAttribute("naziv", "F")
uuid_utils.set_feature_uuid(placed)
assert add_and_save(closures, [placed], OperationErrors("test", None), save_open_session=False)
plugin.undo_manager.record_add(closures, placed)
value = str(placed["fiberq_uuid"])
copy = QgsFeature(closures.getFeature(placed.id()))
given = []
closures.committedFeaturesAdded.connect(lambda _layer_id, features: given.extend(f.id() for f in features))
assert tb.changeAttributeValue(next(f.id() for f in tb.getFeatures()), tb.fields().indexOf("naziv"), "BAD")
refused = not closures.commitChanges()
dropped = rows()
QCoreApplication.processEvents()
closures.rollBack()
switched = project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
assert closures.startEditing()
paste = QgsFeature(closures.fields())
paste.setGeometry(QgsGeometry(copy.geometry()))
for name in closures.fields().names():
    if name != "fid":
        paste.setAttribute(name, copy[name])
paste.setAttribute("naziv", "paste")
closures.beginEditCommand("Features pasted")
assert closures.addFeature(paste)
closures.endEditCommand()
saved = closures.commitChanges()
pasted = rows()
undone = plugin.undo_manager.undo()
if closures.isEditable():
    closures.commitChanges()
print("RESULT " + json.dumps({"value": value, "given": given, "refused": refused, "dropped": dropped,
                              "switched": switched, "saved": saved, "pasted": pasted, "undone": undone,
                              "after": rows()}), flush=True)
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def test_fiberq_undo_keeps_a_paste_saved_in_an_automatic_group_after_a_refused_buffered_save(tmp_path):
    """In a child process, with the plugin started by initGui: a buffered transaction group; a FiberQ placement F
    waits in Joint Closures, and the user copies it; the data source refuses the save after QGIS saved F, and QGIS
    drops F. The user discards the session (Rollback Edits), switches the project to automatic transaction groups,
    pastes the copy of F into Joint Closures and saves: the GeoPackage gives the paste the fid F was given. F's
    operation was decided at the first turn of the event loop after the refused save's call returned, F not in the
    file, so its place names nothing, and FiberQ Undo refuses and keeps the paste. The operation still waited, the
    automatic group's save gave it the paste's fid with its afterCommitChanges, and FiberQ Undo removed the
    paste."""
    script = tmp_path / "undo_switch.py"
    script.write_text(SWITCH_DRIVER.replace("@@REPO@@", repr(REPO_ROOT)), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    if result.get("skip"):
        pytest.skip(result["skip"])
    assert "DONE" in output, output
    value = result["value"]
    assert result["refused"] and len(result["given"]) == 1 and result["dropped"] == [[1, "JC-1", "u-jc1"]], \
        "premise: QGIS saved F, then dropped it with the refused save: %r\n%s" % (result, output)
    assert result["switched"] and result["saved"], "premise: the automatic group saved the paste\n%s" % output
    assert result["pasted"] == [[1, "JC-1", "u-jc1"], [result["given"][0], "paste", value]], \
        "premise: the paste holds F's ID at the fid F was given: %r\n%s" % (result, output)
    assert result["after"] == result["pasted"], "FiberQ Undo removed the user's paste: %r\n%s" % (result, output)
    assert result["undone"] is False


@pytest.mark.parametrize("changed", ["typed", "cleared"])
def test_fiberq_undo_refuses_a_placement_whose_id_the_user_changed_before_its_save_and_keeps_the_paste(
        changed, instance, tmp_path):
    """A FiberQ placement waits in the session; the user pastes it into its own layer with QGIS, then types another
    FiberQ ID into the placement, or clears its ID, and saves. The paste is then the one feature of that commit that
    holds the recorded ID, but the add at the placement's temporary fid no longer holds it, so the commit gives
    FiberQ Undo no fid for the operation: FiberQ Undo refuses, and the paste and the placement stay. Without that
    check FiberQ Undo took the paste's saved fid for the placement and removed the user's paste."""
    closures, _tb, _otb = _elements(instance, tmp_path)
    assert closures.startEditing()
    value, undo = _placed(closures, leave_in_session=True)
    copy, = _paste(closures, [_fid(closures, "F")], closures)
    assert closures.changeAttributeValue(copy.id(), closures.fields().indexOf("naziv"), "paste")
    assert closures.changeAttributeValue(_fid(closures, "F"), closures.fields().indexOf("fiberq_uuid"),
                                         "u-typed" if changed == "typed" else None)
    _save(closures)
    ids = _ids(closures)
    assert ids["paste"] == value and ids["F"] not in (None, value), "premise: only the paste holds the recorded ID"
    undone = undo.undo()
    if closures.isEditable():
        _save(closures)
    after = _ids(closures)
    assert "paste" in after, "FiberQ Undo removed the user's paste for the placement"
    assert after == ids and undone is False


#: Every FiberQ add whose feature can wait in an open edit session for a later save, by module and function: each
#: binds the FiberQ ID the new feature carries to it, right after the add.
CARRYING_ADDS = [
    ("fiberq.core.cable_manager", "CableManager.lay_cable"),
    ("fiberq.utils.errors", "add_and_save"),
    ("fiberq.main_plugin", "FiberQPlugin._change_element_type"),
    ("fiberq.core.undo_manager", "FiberQUndoManager._add_feature"),
    ("fiberq.tools.breakpoint_tool", "BreakpointTool._write_split"),
    ("fiberq.core.route_manager", "RouteManager._write_merged_route"),
    ("fiberq.core.route_manager", "RouteManager._add_one_route"),
    ("fiberq.main_plugin", "FiberQPlugin._add_one_point"),
    ("fiberq.addons.infrastructure_cut", "InfrastructureCutTool._split_feature_at_point"),
]


@pytest.mark.parametrize("module, qualname", CARRYING_ADDS)
def test_a_fiberq_add_that_can_wait_in_a_session_binds_its_id(module, qualname):
    """Read from the source, as the wiring tests read initGui: those adds need a live map tool or dialog. The
    behaviour of a bound ID is what the tests above and the automatic-group ones in a child process check."""
    import importlib

    target = importlib.import_module(module)
    for part in qualname.split("."):
        target = getattr(target, part)
    source = inspect.getsource(target)
    add = source.find("addFeature")
    assert add >= 0, "premise: %s adds a feature" % qualname
    assert "bind_carrier" in source[add:], "%s adds a feature and does not bind its FiberQ ID to it" % qualname


#: Every FiberQ write that gives a feature waiting in an open edit session a FiberQ ID of its own, by module and
#: function: each binds the ID it made to that feature, after making it.
STAMPING = [
    ("fiberq.core.cable_links", "_stamp_target"),
]


@pytest.mark.parametrize("module, qualname", STAMPING)
def test_a_fiberq_id_given_to_a_waiting_feature_is_bound_to_it(module, qualname):
    """Read from the source, as for the adds above: the ID Place slack gives a cable waiting in a session must stay
    with that cable at its save. The behaviour is what tests/test_cable_links.py checks."""
    import importlib

    target = importlib.import_module(module)
    for part in qualname.split("."):
        target = getattr(target, part)
    source = inspect.getsource(target)
    made = source.find("generate_uuid")
    assert made >= 0, "premise: %s makes a FiberQ ID" % qualname
    assert "bind_carrier" in source[made:], "%s gives a feature a FiberQ ID and does not bind it" % qualname


def test_fiberq_undo_puts_a_feature_back_with_its_id_beside_a_copy(instance, tmp_path):
    """An old duplicate holds the ID too: the feature FiberQ Undo puts back keeps it, so the undo record still
    names that feature."""
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils.errors import OperationErrors

    (poles,) = _gpkg(instance, str(tmp_path / "poles.gpkg"), {"Poles": ("Poles", "Point", [
        (_point(0), "P-1", "u-p1"), (_point(5), "P-1 copy", "u-p1")])})
    undo = FiberQUndoManager(_Iface())
    with OperationErrors("test") as errors:
        fid = undo._add_feature(poles, "Point (20 0)", {"naziv": "back", "fiberq_uuid": "u-p1"}, errors,
                                old_fid=7)
    assert fid is not None and not errors.failed, errors.problems
    assert _ids(poles)["back"] == "u-p1", "the feature FiberQ Undo put back lost its FiberQ ID"


def test_a_refused_undo_takes_its_trust_back(instance, tmp_path):
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.utils import uuid_utils
    from fiberq.utils.errors import OperationErrors

    (poles,) = _gpkg(instance, str(tmp_path / "poles.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")])})
    poles.setReadOnly(True)     # the add itself is refused: no save runs, so no sweep uses the trust up
    undo = FiberQUndoManager(_Iface())
    with OperationErrors("test") as errors:
        assert undo._add_feature(poles, "Point (20 0)", {"naziv": "back", "fiberq_uuid": "u-back"}, errors) is None
    assert errors.failed
    assert not uuid_utils.is_trusted("u-back"), "a refused undo left the ID trusted"


# ---------------------------------------------------------------------------
# The trust registry and the blank test (utils/uuid_utils.py)
# ---------------------------------------------------------------------------

def test_fiberq_vouches_for_the_ids_it_makes_once():
    from fiberq.utils import uuid_utils

    made = uuid_utils.generate_uuid()
    assert uuid_utils.is_trusted(made)
    assert uuid_utils.take_trusted(made) and not uuid_utils.is_trusted(made)
    assert not uuid_utils.take_trusted(made), "the trust was used twice"
    fresh = uuid_utils.fresh_uuid()
    assert fresh != made and not uuid_utils.is_trusted(fresh), "the backfill's IDs are not FiberQ's to vouch for"


def test_a_move_s_exemption_goes_with_its_trust():
    from fiberq.utils import uuid_utils

    uuid_utils.trust_once("u-moved", moving_from=("layer", 4))
    assert uuid_utils.is_trusted("u-moved") and uuid_utils.moving_from("u-moved") == ("layer", 4)
    uuid_utils.forget_trusted("u-moved")
    assert not uuid_utils.is_trusted("u-moved") and uuid_utils.moving_from("u-moved") is None
    uuid_utils.trust_once("u-a")
    uuid_utils.trust_once("u-b")
    uuid_utils.forget_trusted(["u-a", "u-b", None])
    assert not uuid_utils.is_trusted("u-a") and not uuid_utils.is_trusted("u-b")
    uuid_utils.trust_once(None)
    uuid_utils.trust_once("  ")
    assert not uuid_utils.is_trusted("  ")


def test_a_carrier_and_a_check_go_with_their_trust(monkeypatch):
    """The feature an ID is bound to, and a move's check, live and die with the trust: a move drops the carrier
    bound before it, a save that uses the trust up takes both, an ID FiberQ does not vouch for is never bound, and
    the cap takes them with the oldest value."""
    from fiberq.utils import uuid_utils

    made = uuid_utils.generate_uuid()
    assert (uuid_utils.carrier(made), uuid_utils.needs_check(made)) == (None, False)
    uuid_utils.bind_carrier(made, "poles", -3)
    assert uuid_utils.carrier(made) == ("poles", -3)
    uuid_utils.trust_once(made, moving_from=("poles", -3), check=True)
    assert uuid_utils.carrier(made) is None, "the move kept the carrier bound before it"
    assert uuid_utils.needs_check(made) and uuid_utils.moving_from(made) == ("poles", -3)
    uuid_utils.bind_carrier(made, "tb", -4)
    assert uuid_utils.carrier(made) == ("tb", -4)
    assert uuid_utils.take_trusted(made)
    assert (uuid_utils.carrier(made), uuid_utils.needs_check(made), uuid_utils.moving_from(made)) == (None, False, None)
    uuid_utils.bind_carrier("u-not-vouched-for", "poles", 1)
    assert uuid_utils.carrier("u-not-vouched-for") is None
    monkeypatch.setattr(uuid_utils, "TRUSTED_CAP", 2)
    uuid_utils.trust_once("u-oldest", moving_from=("poles", 1), check=True)
    uuid_utils.bind_carrier("u-oldest", "tb", -5)
    newer = [uuid_utils.generate_uuid() for _ in range(2)]
    assert not uuid_utils.is_trusted("u-oldest")
    assert (uuid_utils.carrier("u-oldest"), uuid_utils.needs_check("u-oldest")) == (None, False)
    uuid_utils.forget_trusted(newer)


def test_a_move_s_deleted_sources_go_with_its_trust():
    """A move into a layer in edit mode deletes its source before the copy's save, and a move of that copy carries
    the earlier move's source on: the save checks each is still deleted. A move saved at once is checked before its
    source goes, so it names none. A blank value, which a move of a copy of another feature's binding passes, is
    never recorded, bound or forgotten."""
    from fiberq.utils import uuid_utils

    uuid_utils.trust_once("u-moved", moving_from=("closures", 1))
    uuid_utils.bind_carrier("u-moved", "tb", -2)
    assert uuid_utils.deleted_sources("u-moved") == (), "a move saved at once named its source"
    uuid_utils.bind_carrier("u-moved", "tb", -2, source_goes=True)
    assert uuid_utils.deleted_sources("u-moved") == (("closures", 1),)
    uuid_utils.trust_once("u-moved", moving_from=("tb", -2))
    uuid_utils.bind_carrier("u-moved", "otb", -3, source_goes=True)
    assert uuid_utils.deleted_sources("u-moved") == (("closures", 1), ("tb", -2)), "the first move's source went"
    uuid_utils.trust_once("u-moved", moving_from=("poles", 7))
    assert uuid_utils.deleted_sources("u-moved") == (), "a move of another feature kept this move's sources"
    assert uuid_utils.take_trusted("u-moved") and uuid_utils.deleted_sources("u-moved") == ()
    uuid_utils.trust_once(None, moving_from=("tb", 1), check=True)
    uuid_utils.bind_carrier(None, "tb", -9, source_goes=True)
    uuid_utils.forget_trusted(None)
    assert uuid_utils.deleted_sources(None) == () and not uuid_utils.is_trusted(None)


def test_the_registry_knows_which_values_wait_on_a_deleted_source_and_which_layers_hold_a_carrier(monkeypatch):
    """A save looks up no value's deleted sources while no move waits on one, and orders a layer's new features
    with no carrier lookup while no value is bound to one of them: the registry keeps both answers through every
    change, its cap included."""
    from fiberq.utils import uuid_utils

    assert not uuid_utils.has_deleted_sources() and not uuid_utils.binds_in("tb")
    made = uuid_utils.generate_uuid()
    uuid_utils.bind_carrier(made, "tb", -1)
    assert uuid_utils.binds_in("tb") and not uuid_utils.has_deleted_sources()
    uuid_utils.trust_once("u-moved", moving_from=("closures", 1))
    uuid_utils.bind_carrier("u-moved", "tb", -2, source_goes=True)
    assert uuid_utils.has_deleted_sources()
    assert uuid_utils.take_trusted(made)
    assert uuid_utils.binds_in("tb"), "the carrier of another value is still bound in the layer"
    uuid_utils.trust_once("u-moved", moving_from=("tb", -2))
    assert uuid_utils.has_deleted_sources(), "the first move's source still waits"
    assert not uuid_utils.binds_in("tb"), "the carrier the second move took the value from is still counted"
    uuid_utils.bind_carrier("u-moved", "otb", -3)
    assert uuid_utils.binds_in("otb") and uuid_utils.has_deleted_sources()
    uuid_utils.forget_trusted("u-moved")
    assert not uuid_utils.has_deleted_sources() and not uuid_utils.binds_in("otb")
    monkeypatch.setattr(uuid_utils, "TRUSTED_CAP", 2)
    uuid_utils.trust_once("u-oldest", moving_from=("closures", 4))
    uuid_utils.bind_carrier("u-oldest", "tb", -5, source_goes=True)
    assert uuid_utils.has_deleted_sources() and uuid_utils.binds_in("tb")
    newer = [uuid_utils.generate_uuid() for _ in range(2)]
    assert not uuid_utils.has_deleted_sources() and not uuid_utils.binds_in("tb"), "the cap left the oldest indexed"
    uuid_utils.forget_trusted(newer)


def test_the_registry_lets_the_oldest_go_past_its_cap(monkeypatch):
    from fiberq.utils import uuid_utils

    monkeypatch.setattr(uuid_utils, "TRUSTED_CAP", 3)
    made = [uuid_utils.generate_uuid() for _ in range(5)]
    assert [uuid_utils.is_trusted(value) for value in made] == [False, False, True, True, True]
    uuid_utils.forget_trusted(made)


def _null():
    """A NULL attribute as this QGIS hands one back: None on QGIS 4, a NULL QVariant on QGIS 3."""
    layer = QgsVectorLayer("Point?crs=EPSG:3857&field=a:string", "n", "memory")
    feature = QgsFeature(layer.fields())
    feature.setAttribute("a", None)
    assert layer.dataProvider().addFeatures([feature])[0]
    return next(layer.getFeatures())["a"]


@pytest.mark.parametrize("value, blank", [(None, True), ("", True), ("   ", True), ("\t\n", True),
                                          ("u-1", False), (" u-1 ", False), ("NULL", False), (0, False)])
def test_is_blank(value, blank):
    from fiberq.utils.uuid_utils import is_blank
    assert is_blank(value) is blank


def test_a_null_attribute_is_blank():
    from fiberq.utils.uuid_utils import is_blank
    assert is_blank(_null())


def test_qgis_s_unset_value_is_blank():
    """What a field's split policy "Unset field" leaves in a new part (QGIS 3.28+); its text is not empty."""
    core = pytest.importorskip("qgis.core")
    if not hasattr(core, "QgsUnsetAttributeValue"):
        pytest.skip("QgsUnsetAttributeValue arrived in QGIS 3.28")
    from fiberq.utils.uuid_utils import is_blank
    unset = core.QgsUnsetAttributeValue()
    assert str(unset).strip(), "premise: its text is not empty"
    assert is_blank(unset)


def test_an_unset_value_in_a_new_part_gets_an_id(project, hooked, tmp_path):
    """The sweep's own blank test: a new feature holding QGIS's unset value is given an ID at the save. Taken for
    an ID, the value went to the GeoPackage as NULL."""
    core = pytest.importorskip("qgis.core")
    if not hasattr(core, "QgsUnsetAttributeValue"):
        pytest.skip("QgsUnsetAttributeValue arrived in QGIS 3.28")
    (poles,) = _gpkg(project, str(tmp_path / "network.gpkg"), {
        "Poles": ("Poles", "Point", [(_point(0), "P-1", "u-p1")])})
    assert poles.startEditing()
    feature = _feature(poles, _point(5), naziv="part")
    feature.setAttribute("fiberq_uuid", core.QgsUnsetAttributeValue())
    assert poles.addFeature(feature)
    _save(poles)
    assert _ids(poles)["part"] not in (None, "u-p1")


def test_the_backfill_s_ids_are_not_trusted(project):
    """The project-open backfill gives IDs nothing adds: they are not recorded as FiberQ's to vouch for."""
    from fiberq.utils import uuid_utils

    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", None)])
    assert uuid_utils.migrate_layer_uuids(poles) == 1
    value = _ids(poles)["P-1"]
    assert value and not uuid_utils.is_trusted(value)


# ---------------------------------------------------------------------------
# Wiring and teardown
# ---------------------------------------------------------------------------

def test_attaching_twice_connects_once_and_detach_disconnects(project):
    from fiberq.core.identity_sync import IdentitySync

    def receivers():
        return (project.receivers(project.layersAdded), project.receivers(project.layersWillBeRemoved),
                project.receivers(project.cleared))
    before = receivers()
    sync = IdentitySync(project)
    sync.attach()
    sync.attach()
    assert receivers() == (before[0] + 1, before[1] + 1, before[2] + 1)
    sync.detach()
    sync.detach()
    assert receivers() == before


def test_the_records_the_sweep_keeps_are_capped_and_go_with_the_project(project, monkeypatch):
    """Three records outlive a save: the new features a save left holding an ID beside others, the layers whose
    save did, and the features a FiberQ move deleted, kept past the save of its copy. Each lets its oldest values
    go past LEFT_CAP, and all three are emptied when the project is cleared (closed, or another one opened) and at
    detach. The first outlived its project; the other two did not exist."""
    from fiberq.core import identity_sync
    from fiberq.utils import uuid_utils

    monkeypatch.setattr(identity_sync, "LEFT_CAP", 2)
    sync = identity_sync.IdentitySync(project)
    sync.attach()
    sync._left["u-x"] = {("TB", -9)}
    project.clear()
    assert not sync._left, "the records outlived their project"

    def fill():
        for i in range(3):
            sync._remember_left("u-%d" % i, {("TB", -1 - i)}, "Poles")
            uuid_utils.trust_once("u-%d" % i, moving_from=("Poles", i))
            sync._remember_sources("u-%d" % i)
        assert list(sync._left) == list(sync._left_layers) == list(sync._gone) == ["u-1", "u-2"], (
            "a record kept more than LEFT_CAP values, or not the newest")
        assert sync._left["u-2"] == {("TB", -3)} and sync._left_layers["u-2"] == {"Poles"}
        assert sync._gone["u-2"] == (("Poles", 2),)
    fill()
    project.clear()
    assert not sync._left and not sync._left_layers and not sync._gone, "the records outlived their project"
    fill()
    sync.detach()
    assert not sync._left and not sync._left_layers and not sync._gone, "the records outlived detach"


def test_nothing_is_swept_after_detach(project, tmp_path):
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync

    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", "u-p1")])
    sync = IdentitySync(project)
    sync.attach()
    dispatch = CommitDispatch(project, [sync])
    dispatch.attach()
    sync.detach()
    assert poles.startEditing()
    _add(poles, _point(5), naziv="added")
    _save(poles)
    dispatch.detach()
    assert _ids(poles)["added"] is None


def test_settled_features_connect_their_layer_once_and_go_with_it(project):
    """The one slot that keeps an automatic group's settled features right, on editingStarted, is made when a layer
    first has one, once, and goes at detach, at the next edit session and when the layer is removed. A roll-back
    that keeps the layer editable has no slot: it settles nothing."""
    from fiberq.core.identity_sync import IdentitySync

    poles = _memory(project, "Poles", "Point", [(_point(0), "P-1", "u-p1")])
    tb = _memory(project, "TB", "Point", [])
    sync = IdentitySync(project)
    sync.attach()
    sync._settle(poles, {1})
    sync._settle(poles, {2})
    assert poles.receivers(poles.editingStarted) == 1 and poles.receivers(poles.afterRollBack) == 0
    assert sync._settled[poles.id()] == {1, 2}
    assert poles.startEditing(), "a new edit session"
    assert poles.id() not in sync._settled and poles.receivers(poles.editingStarted) == 0
    poles.rollBack()
    sync._settle(tb, {1})
    tb_id = tb.id()
    project.removeMapLayer(tb_id)
    assert tb_id not in sync._settled and tb_id not in sync._settled_slots
    sync._settle(poles, {3})
    sync.detach()
    assert poles.receivers(poles.editingStarted) == 0 and poles.receivers(poles.afterRollBack) == 0
    assert sync._settled == {} and sync._settled_slots == {}


def test_a_buffered_transaction_group_is_named_once_per_layer(project):
    if not hasattr(project, "setTransactionMode"):
        pytest.skip("transaction modes arrived in QGIS 3.26")
    from qgis.core import Qgis

    from fiberq.core import identity_sync

    lines = []

    class Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Lines(logging.WARNING)
    identity_sync.logger.addHandler(handler)
    try:
        project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
        sync = identity_sync.IdentitySync(project)
        sync.attach()
        poles = _memory(project, "Poles", "Point", [])
        _memory(project, "notes", "Point", [])
        sync._layers_added([poles])
        sync.detach()
    finally:
        identity_sync.logger.removeHandler(handler)
    named = [line for line in lines if "buffered transaction groups" in line]
    assert len(named) == 1 and named[0].startswith("Poles:"), lines


def test_the_plugin_installs_it_first_in_the_dispatcher_and_takes_it_down():
    """FiberQPlugin needs a live iface, so the wiring is read from the source, as test_length_sync does."""
    import fiberq.main_plugin as mp

    initgui = inspect.getsource(mp.FiberQPlugin.initGui)
    assert "install_identity_sync(" in initgui
    assert "hooks=[self._identity_sync, self._link_sync, self._length_sync]" in initgui
    assert initgui.index("install_identity_sync(") < initgui.index("install_commit_dispatch(")
    unload = inspect.getsource(mp.FiberQPlugin.unload)
    assert "identity.detach()" in unload and "self._identity_sync = None" in unload


# ---------------------------------------------------------------------------
# In a child process: automatic transaction groups, and undo/redo before the save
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
                       QgsGeometry, QgsLineString, QgsPoint, QgsPointXY, QgsProject, QgsVectorFileWriter,
                       QgsVectorLayer, QgsVectorLayerEditPassthrough)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
import fiberq.main_plugin as main_plugin
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils import uuid_utils

CASE = @@CASE@@


def blank(value):
    return value is None or (hasattr(value, "isNull") and value.isNull()) or not str(value).strip()


GROUPED = not CASE.startswith("plain")
MEMORY = CASE == "plain_memory"
PATH = os.path.join(os.getcwd(), "network.gpkg")
X, Y = 2437000.0, 5365000.0
LINES = []


def say(*a):
    LINES.append(" ".join(str(x) for x in a))
    print(*a, flush=True)


def line(y, x0=0.0, x1=300.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(X + x0, Y + y), QgsPointXY(X + (x0 + x1) / 2.0, Y + y),
                                       QgsPointXY(X + x1, Y + y)])


def point(x, y=0.0):
    return QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + y))


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
if GROUPED:
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)

FIELDS = "field=naziv:string&field=duzina:double&field=fiberq_uuid:string"
TABLES = (("Route", "Route", "LineString", [(line(0), "R-1", "u-r1"), (line(20), "R-2", "u-r2"),
                                            (line(40), "R-3", "u-r3")]),
          ("Underground_cables", "Underground cables", "LineString", [(line(60), "U-1", "u-u1")]),
          ("Aerial_cables", "Aerial cables", "LineString", [(line(70), "A-1", "u-a1")]),
          ("Poles", "Poles", "Point", [(point(0), "P-1", "u-p1")]),
          ("Joint_Closures", "Joint Closures", "Point", [(point(30), "JC-1", "u-jc1")]),
          ("TB", "TB", "Point", [(point(60), "TB-1", "u-tb1")]))
layers = {}
for table, name, geometry, rows in TABLES:
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, FIELDS), table, "memory")
    feats = []
    for geom, naziv, uuid in rows:
        feat = QgsFeature(mem.fields())
        feat.setGeometry(geom)
        feat.setAttribute("naziv", naziv)
        feat.setAttribute("fiberq_uuid", uuid)
        feats.append(feat)
    assert mem.dataProvider().addFeatures(feats)[0]
    if MEMORY:
        mem.setName(name)
        layers[table] = mem
        continue
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
if CASE == "plain_refused":
    with contextlib.closing(sqlite3.connect(PATH)) as db:
        db.execute('CREATE UNIQUE INDEX one_name ON "Poles"(naziv)')
        db.commit()
if not MEMORY:
    # Opened once every table is written, as QGIS opens a saved GeoPackage. A layer opened while the file was
    # still being written left QGIS 3.22's automatic group writing outside its transaction.
    for table, name, _geometry, _rows in TABLES:
        layers[table] = QgsVectorLayer("%s|layername=%s" % (PATH, table), name, "ogr")
        assert layers[table].isValid(), table

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
for layer in layers.values():
    project.addMapLayer(layer)
route, cables, poles = layers["Route"], layers["Underground_cables"], layers["Poles"]
aerial, closures, tb = layers["Aerial_cables"], layers["Joint_Closures"], layers["TB"]


def fid_of(layer, naziv):
    return next(f.id() for f in layer.getFeatures() if f["naziv"] == naziv)


def paste(source, naziv, target, new_name, required=True):
    """QGIS's Paste Features of one feature: its attributes by name, one edit command. Whether the layer took it."""
    original = source.getFeature(fid_of(source, naziv))
    copy = QgsFeature(target.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for name in target.fields().names():
        if name != "fid" and source.fields().indexOf(name) >= 0:
            copy.setAttribute(name, original[name])
    copy.setAttribute("naziv", new_name)
    target.beginEditCommand("Features pasted")
    ok = target.addFeature(copy)
    target.endEditCommand()
    say("paste", source.name(), naziv, "into", target.name(), "as", new_name, ok, "fid", copy.id())
    assert ok or not required
    return ok


def add(layer, geom, naziv, fiberq=False, required=True):
    """QGIS's Add Feature (no FiberQ ID), or a FiberQ placement (a FiberQ ID it vouches for)."""
    feat = QgsFeature(layer.fields())
    feat.setGeometry(geom)
    feat.setAttribute("naziv", naziv)
    if fiberq:
        uuid_utils.set_feature_uuid(feat)
    layer.beginEditCommand("Feature added")
    ok = layer.addFeature(feat)
    layer.endEditCommand()
    say("add", naziv, "to", layer.name(), ok, "fid", feat.id(), "uuid", feat["fiberq_uuid"])
    assert ok or not required
    return feat if ok else None


def window(layer):
    """Where a write into ``layer`` goes now: none, its own buffer, or its group's transaction, open or closed."""
    buffer = layer.editBuffer()
    if buffer is None:
        return "none"
    if not isinstance(buffer, QgsVectorLayerEditPassthrough):
        return "buffer"
    return "open" if layer.dataProvider().transaction() is not None else "closed"


def uuid_of(layer, naziv):
    value = layer.getFeature(fid_of(layer, naziv))["fiberq_uuid"]
    return None if blank(value) else str(value)


def save(layer, stop=True):
    ok = layer.commitChanges(stop)
    say("save", layer.name(), "stop" if stop else "keep editing", ok, layer.commitErrors() if not ok else "")
    return ok


def undo_redo(layer, rounds=3):
    stack = layer.undoStack()
    for _ in range(rounds):
        while stack.canUndo():
            stack.undo()
        while stack.canRedo():
            stack.redo()
    say("undo/redo", layer.name(), "stack", stack.count(), stack.index())


def on_disk():
    rows = {}
    for table, layer in layers.items():
        if MEMORY:
            rows[table] = sorted([f["naziv"], None if blank(f["fiberq_uuid"]) else str(f["fiberq_uuid"])]
                                 for f in layer.dataProvider().getFeatures())
        else:
            with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
                rows[table] = sorted(list(r) for r in db.execute('SELECT naziv, fiberq_uuid FROM "%s"' % table))
    return rows


EXPECT = {}
SKIP = None
assert route.startEditing()
for layer in (cables, poles):
    if not layer.isEditable():
        assert layer.startEditing()
say("buffers", type(route.editBuffer()).__name__)
# The premise of every case: the group formed and writes go through its transaction, or not at all in plain mode.
assert isinstance(route.editBuffer(), QgsVectorLayerEditPassthrough) == GROUPED, type(route.editBuffer()).__name__

if CASE == "cross_saved":
    # R-3 (fid 3) into the cables, where the copy gets fid 2: a lower fid than the original's.
    paste(route, "R-3", cables, "R-3 copy")
    save(cables, stop=False)
    assert route.changeAttributeValue(fid_of(route, "R-1"), route.fields().indexOf("naziv"), "R-1 renamed")
    EXPECT["R-3"] = "u-r3"
    save(route)
elif CASE in ("cross_added", "cross_added_route"):
    add(route, line(80), "X", fiberq=True)
    save(route, stop=False)
    EXPECT["X"] = uuid_of(route, "X")
    paste(route, "X", cables, "X copy")
    if CASE == "cross_added":
        save(cables, stop=False)
        assert route.changeAttributeValue(fid_of(route, "R-1"), route.fields().indexOf("naziv"), "R-1 renamed")
        save(route)
    else:
        # Started from Route, which the save sweeps first: the cables' sweep then finds X in Route's list.
        save(route, stop=False)
        assert cables.changeAttributeValue(fid_of(cables, "U-1"), cables.fields().indexOf("naziv"), "U-1 renamed")
        save(cables)
elif CASE == "rollback":
    add(route, line(80), "X", fiberq=True)
    save(route, stop=False)
    EXPECT["X"] = uuid_of(route, "X")
    add(route, line(100), "Y")
    say("rollBack keep editing", route.rollBack(False), "editable", route.isEditable(), cables.isEditable())
    if not cables.isEditable():
        assert cables.startEditing()
    paste(route, "X", cables, "X copy")
    save(cables)
elif CASE in ("laid_copy", "laid_poles"):
    # Lay cable into the cable layer's open session, as core/cable_manager.py adds it when the layer is already
    # editing (every layer of the file is, in an automatic group): a FiberQ ID it makes, the add, the ID bound to
    # the new cable, the undo record, no save. Then QGIS's Paste of it into the aerial cables.
    laid = QgsFeature(cables.fields())
    laid.setGeometry(line(100))
    laid.setAttribute("naziv", "LAID")
    laid.setAttribute("fiberq_uuid", uuid_utils.generate_uuid())
    assert cables.isEditable() and cables.addFeature(laid)
    uuid_utils.bind_carriers(cables, [laid])
    plugin.undo_manager.record_add(cables, laid)
    EXPECT["LAID"] = str(laid["fiberq_uuid"])
    say("laid", laid.id(), EXPECT["LAID"])
    paste(cables, "LAID", aerial, "LAID copy")
    if CASE == "laid_poles":
        # Poles is saved first, then the other layers by layer id: the aerial cables before the underground ones.
        assert poles.changeAttributeValue(fid_of(poles, "P-1"), poles.fields().indexOf("naziv"), "P-1 renamed")
    save(aerial if CASE == "laid_copy" else poles)
    EXPECT["saved"] = on_disk()
    EXPECT["undo"] = plugin.undo_manager.undo()
    say("FiberQ Undo of the laid cable", EXPECT["undo"])
elif CASE == "cet_paste":
    # Change element type run on a QGIS paste still waiting in its session.
    paste(closures, "JC-1", closures, "JC-1 copy")
    main_plugin._ensure_element_layer_with_style = lambda plug, name: tb
    plugin._change_element_type(closures, fid_of(closures, "JC-1 copy"), "TB")
    save(tb)
elif CASE.startswith("copy_of_moved_"):
    # Change element type of JC-1 into TB, where it waits in the session bound to u-jc1; a QGIS paste of it within
    # TB (P); Change element type of P to Poles. Saved from TB, Poles or Joint Closures.
    main_plugin._ensure_element_layer_with_style = lambda plug, name: {"TB": tb, "Poles": poles}[name]
    plugin._change_element_type(closures, fid_of(closures, "JC-1"), "TB")
    paste(tb, "JC-1", tb, "P")
    plugin._change_element_type(tb, fid_of(tb, "P"), "Poles")
    save({"tb": tb, "poles": poles, "closures": closures}[CASE[len("copy_of_moved_"):]])
elif CASE.startswith(("copy_of_placed_", "copy_of_imported")):
    # A FiberQ add waiting in Joint Closures' session, bound to the ID it carries: the Objects tools' add
    # (add_and_save with save_open_session=False, then its undo record), or Import points' add. A QGIS paste of it
    # within Joint Closures, then Change element type of the paste to TB. Saved from Joint Closures or TB; then
    # FiberQ Undo of the placement.
    from fiberq.utils.errors import OperationErrors, add_and_save
    main_plugin._ensure_element_layer_with_style = lambda plug, name: tb
    if CASE.startswith("copy_of_imported"):
        before = {f.id() for f in closures.getFeatures()}
        with OperationErrors("import", None, absorb=True) as errors:
            closures.beginEditCommand("Import points")
            assert plugin._add_one_point(closures, QgsPointXY(X + 90, Y), False, errors)
            closures.endEditCommand()
        imported = [f.id() for f in closures.getFeatures() if f.id() not in before]
        assert len(imported) == 1, imported
        assert closures.changeAttributeValue(imported[0], closures.fields().indexOf("naziv"), "F")
    else:
        placed = QgsFeature(closures.fields())
        placed.setGeometry(point(90))
        placed.setAttribute("naziv", "F")
        uuid_utils.set_feature_uuid(placed)
        with OperationErrors("place", None, absorb=True) as errors:
            assert add_and_save(closures, [placed], errors, save_open_session=False)
        plugin.undo_manager.record_add(closures, placed)
    EXPECT["F"] = uuid_of(closures, "F")
    paste(closures, "F", closures, "F copy")
    plugin._change_element_type(closures, fid_of(closures, "F copy"), "TB")
    save(tb if CASE.endswith("_tb") else closures)
    EXPECT["saved"] = on_disk()
    if not CASE.startswith("copy_of_imported"):
        EXPECT["undo"] = plugin.undo_manager.undo()
        say("FiberQ Undo of the placement", EXPECT["undo"])
elif CASE == "copy_before_move_same":
    # A QGIS paste of JC-1 into TB (P), then Change element type of JC-1 to TB beside it. Saved from TB.
    main_plugin._ensure_element_layer_with_style = lambda plug, name: tb
    paste(closures, "JC-1", tb, "P")
    plugin._change_element_type(closures, fid_of(closures, "JC-1"), "TB")
    save(tb)
elif CASE == "paste_moved_twice":
    # A QGIS paste of JC-1 within Joint Closures (P), moved to TB and then to Poles before any save. Saved from
    # Poles.
    main_plugin._ensure_element_layer_with_style = lambda plug, name: {"TB": tb, "Poles": poles}[name]
    paste(closures, "JC-1", closures, "P")
    plugin._change_element_type(closures, fid_of(closures, "P"), "TB")
    plugin._change_element_type(tb, fid_of(tb, "P"), "Poles")
    save(poles)
elif CASE in ("move_discarded", "move_rolled_back", "move_reopened"):
    # Change element type of JC-1 into TB with the group in edit mode: the copy gets TB's next fid, bound to u-jc1.
    # Then the move is taken back: Discard (rollBack() of TB, which ends the group's session), Rollback Edits that
    # keeps TB editable (rollBack(False), then Poles starts editing when that closed TB's transaction), or the
    # project closed without saving and read again. Then a QGIS paste of JC-1 into TB, which gets the fid the copy
    # had (the table is AUTOINCREMENT, and its sequence went back with the roll-back), and TB saved.
    qgs = os.path.join(os.getcwd(), "network.qgs")
    if CASE == "move_reopened":
        assert project.write(qgs)
    main_plugin._ensure_element_layer_with_style = lambda plug, name: tb
    plugin._change_element_type(closures, fid_of(closures, "JC-1"), "TB")
    EXPECT["moved_fid"] = fid_of(tb, "JC-1")
    if CASE == "move_discarded":
        say("rollBack", tb.rollBack(), "editable", tb.isEditable())
        assert tb.startEditing()
    elif CASE == "move_rolled_back":
        say("rollBack keep editing", tb.rollBack(False), "window", window(tb))
        if window(tb) != "open" and not poles.isEditable():
            say("Poles starts editing, which joins TB again", poles.startEditing(), "window", window(tb))
    else:
        for layer in layers.values():
            if layer.isEditable():
                layer.rollBack()
        project.clear()
        assert project.read(qgs)
        by_name = {layer.name(): layer for layer in project.mapLayers().values()}
        layers = {table: by_name[name] for table, name, _geometry, _rows in TABLES}
        route, cables, poles = layers["Route"], layers["Underground_cables"], layers["Poles"]
        aerial, closures, tb = layers["Aerial_cables"], layers["Joint_Closures"], layers["TB"]
        assert tb.startEditing()
    if window(tb) != "open":
        SKIP = "QGIS left TB's transaction closed after the roll-back; a write there crashes QGIS itself"
    elif not paste(closures, "JC-1", tb, "JC-1 paste", required=False):
        SKIP = "QGIS refused the paste after the roll-back"
    else:
        EXPECT["paste_fid"] = fid_of(tb, "JC-1 paste")
        save(tb)
elif CASE.startswith("restored_"):
    # A FiberQ move whose delete the user takes back with QGIS's own Undo in the group's open session, then the save
    # from the layer the case ends with. imported, placed: Import points' add, or the Objects tools' add with its
    # undo record, waiting in Joint Closures, moved to TB, the delete undone in Joint Closures; imported_paste: the
    # same with a QGIS paste of the point within Joint Closures made before the move; imported_twice: the point moved
    # to TB and that copy on to Poles, the second delete undone in TB, imported_twice_back the first delete undone
    # in Joint Closures. redo, redo_paste, redo_elsewhere: a placement
    # saved, the session started again (with a QGIS paste of it within Joint Closures for redo_paste, into TB for
    # redo_elsewhere), FiberQ Undo and Redo, the feature Redo put back moved to TB (to Poles for redo_elsewhere), the
    # delete undone in Joint Closures. double: JC-1 moved to TB, that copy moved on to Poles, the second delete
    # undone in TB. FiberQ Undo of a placement follows.
    from fiberq.utils.errors import OperationErrors, add_and_save
    main_plugin._ensure_element_layer_with_style = lambda plug, name: {"TB": tb, "Poles": poles}[name]
    kind, trigger = CASE[len("restored_"):].rsplit("_", 1)
    if kind.startswith("imported"):
        before = {f.id() for f in closures.getFeatures()}
        with OperationErrors("import", None, absorb=True) as errors:
            closures.beginEditCommand("Import points")
            assert plugin._add_one_point(closures, QgsPointXY(X + 90, Y), False, errors)
            closures.endEditCommand()
        imported = [f.id() for f in closures.getFeatures() if f.id() not in before]
        assert len(imported) == 1, imported
        assert closures.changeAttributeValue(imported[0], closures.fields().indexOf("naziv"), "F")
        if kind == "imported_paste":
            paste(closures, "F", closures, "P")
    elif kind != "double":
        placed = QgsFeature(closures.fields())
        placed.setGeometry(point(90))
        placed.setAttribute("naziv", "F")
        uuid_utils.set_feature_uuid(placed)
        with OperationErrors("place", None, absorb=True) as errors:
            assert add_and_save(closures, [placed], errors, save_open_session=kind != "placed")
        plugin.undo_manager.record_add(closures, placed)
        for layer in (closures, tb, poles):
            if not layer.isEditable():
                assert layer.startEditing()
        if kind == "redo_paste":
            paste(closures, "F", closures, "P")
        elif kind == "redo_elsewhere":
            paste(closures, "F", tb, "P")
        if kind != "placed":
            EXPECT["redo"] = [plugin.undo_manager.undo(), plugin.undo_manager.redo()]
    if kind == "double":
        plugin._change_element_type(closures, fid_of(closures, "JC-1"), "TB")
        plugin._change_element_type(tb, fid_of(tb, "JC-1"), "Poles")
        undone = tb
    elif kind in ("imported_twice", "imported_twice_back"):
        EXPECT["F"] = uuid_of(closures, "F")
        plugin._change_element_type(closures, fid_of(closures, "F"), "TB")
        plugin._change_element_type(tb, fid_of(tb, "F"), "Poles")
        undone = tb if kind == "imported_twice" else closures
    else:
        EXPECT["F"] = uuid_of(closures, "F")
        plugin._change_element_type(closures, fid_of(closures, "F"), "Poles" if kind == "redo_elsewhere" else "TB")
        undone = closures
    stack = undone.undoStack()
    say("QGIS Undo in", undone.name(), [stack.text(i) for i in range(stack.count())])
    stack.undo()
    say("after it", sorted((layer.name(), f["naziv"]) for layer in (closures, tb, poles) for f in layer.getFeatures()))
    save({"tb": tb, "closures": closures, "poles": poles}[trigger])
    EXPECT["saved"] = on_disk()
    if kind in ("placed", "redo", "redo_paste", "redo_elsewhere"):
        EXPECT["undo"] = plugin.undo_manager.undo()
        say("FiberQ Undo of the placement", EXPECT["undo"])
elif CASE in ("undo_paste", "undo_paste_again"):
    # A FiberQ placement saved, the session started again, a QGIS paste of it within Joint Closures, the placed
    # feature deleted with QGIS, then FiberQ Undo of the placement, and the save; undo_paste_again: then FiberQ Undo
    # pressed again.
    from fiberq.utils.errors import OperationErrors, add_and_save
    placed = QgsFeature(closures.fields())
    placed.setGeometry(point(90))
    placed.setAttribute("naziv", "F")
    uuid_utils.set_feature_uuid(placed)
    with OperationErrors("place", None, absorb=True) as errors:
        assert add_and_save(closures, [placed], errors)
    plugin.undo_manager.record_add(closures, placed)
    EXPECT["F"] = str(placed["fiberq_uuid"])
    if not closures.isEditable():
        assert closures.startEditing()
    paste(closures, "F", closures, "P")
    closures.beginEditCommand("Delete feature")
    say("QGIS deletes F", closures.deleteFeature(fid_of(closures, "F")))
    closures.endEditCommand()
    EXPECT["undo"] = plugin.undo_manager.undo()
    say("FiberQ Undo of the placement", EXPECT["undo"])
    save(closures)
    if CASE == "undo_paste_again":
        EXPECT["undo_again"] = plugin.undo_manager.undo()
        say("FiberQ Undo pressed again", EXPECT["undo_again"])
elif CASE == "moved_back":
    # A FiberQ placement saved, then changed to TB and back to Joint Closures with Change element type in the
    # group's session; FiberQ Undo of the placement, and the save.
    from fiberq.utils.errors import OperationErrors, add_and_save
    main_plugin._ensure_element_layer_with_style = lambda plug, name: {"TB": tb, "Joint Closures": closures}[name]
    placed = QgsFeature(closures.fields())
    placed.setGeometry(point(90))
    placed.setAttribute("naziv", "F")
    uuid_utils.set_feature_uuid(placed)
    with OperationErrors("place", None, absorb=True) as errors:
        assert add_and_save(closures, [placed], errors)
    plugin.undo_manager.record_add(closures, placed)
    EXPECT["F"] = str(placed["fiberq_uuid"])
    for layer in (closures, tb):
        if not layer.isEditable():
            assert layer.startEditing()
    plugin._change_element_type(closures, fid_of(closures, "F"), "TB")
    plugin._change_element_type(tb, fid_of(tb, "F"), "Joint Closures")
    say("after the moves", sorted((layer.name(), f["naziv"]) for layer in (closures, tb) for f in layer.getFeatures()))
    EXPECT["undo"] = plugin.undo_manager.undo()
    say("FiberQ Undo of the placement", EXPECT["undo"])
    save(closures)
elif CASE == "auto_typed":
    # An ID typed into a QGIS add in Route and a QGIS paste of it into the cables, in one edit session; the save
    # sweeps both layers.
    add(route, line(80), "T")
    assert route.changeAttributeValue(fid_of(route, "T"), route.fields().indexOf("fiberq_uuid"), "u-typed")
    paste(route, "T", cables, "T copy")
    save(route)
elif CASE == "column_arrives":
    # A GeoPackage of manholes written before FiberQ had IDs, in an automatic group of its own: a QGIS add made
    # before a FiberQ tool adds the fiberq_uuid column to the data source, and one after; then the save.
    old = os.path.join(os.getcwd(), "old.gpkg")
    mem = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string", "Manholes", "memory")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "Manholes"
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, old, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error
    manholes = QgsVectorLayer(old + "|layername=Manholes", "Manholes", "ogr")
    assert manholes.isValid()
    project.addMapLayer(manholes)
    assert manholes.startEditing()
    assert isinstance(manholes.editBuffer(), QgsVectorLayerEditPassthrough), type(manholes.editBuffer()).__name__
    for naziv, x in (("before", 5), ("after", 10)):
        if naziv == "after":
            assert uuid_utils.ensure_uuid_field(manholes)
        feat = QgsFeature(manholes.fields())
        feat.setGeometry(point(x))
        feat.setAttribute("naziv", naziv)
        manholes.beginEditCommand("Feature added")
        assert manholes.addFeature(feat)
        manholes.endEditCommand()
        say("add", naziv, "to Manholes, attributes", feat.attributeCount())
    save(manholes)
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % old, uri=True)) as db:
        EXPECT["old"] = dict(db.execute('SELECT naziv, fiberq_uuid FROM "Manholes"').fetchall())
elif CASE in ("reused_paste", "reused_add", "reused_saved"):
    # The roll-back of a GeoPackage table hands the fid of a rolled-back add out again (the table is AUTOINCREMENT
    # and its sequence rolls back with it): the next feature added to the layer gets it.
    paste(route, "R-1", route, "A")
    save(route, stop=False)
    EXPECT["Y_fid"] = add(route, line(100), "Y").id()
    say("rollBack keep editing", route.rollBack(False), "window", window(route))
    if window(route) != "open" and not cables.isEditable():
        say("cables start editing, which joins Route again", cables.startEditing(), "window", window(route))
    if window(route) == "open" and CASE == "reused_saved":
        # A keep-editing save between the roll-back and the paste: Y is still listed among the adds, gone.
        assert route.changeAttributeValue(fid_of(route, "R-2"), route.fields().indexOf("naziv"), "R-2 renamed")
        save(route, stop=False)
    if window(route) != "open":
        SKIP = "QGIS left Route's transaction closed after the roll-back; a write there crashes QGIS itself"
    elif CASE != "reused_add" and not paste(route, "R-1", route, "B", required=False):
        SKIP = "QGIS refused the paste after the roll-back"
    elif CASE == "reused_add" and add(route, line(140), "B", required=False) is None:
        SKIP = "QGIS refused the add after the roll-back"
    else:
        EXPECT["B_fid"] = fid_of(route, "B")
        save(route)
elif CASE == "reused_other":
    # QGIS 4.4 keeps the transaction open after a keep-editing roll-back, and rolls back an add of another layer
    # of the file too, which that layer's buffer still lists: a keep-editing save of that layer, then a paste.
    add(route, line(80), "X", fiberq=True)
    save(route, stop=False)
    add(cables, line(140), "C")
    add(route, line(100), "Y")
    say("rollBack keep editing", route.rollBack(False), "window", window(route), window(cables))
    save(cables, stop=False)
    if not paste(cables, "U-1", cables, "U-1 copy", required=False):
        SKIP = "QGIS refused the paste after the roll-back"
    else:
        save(cables)
elif CASE == "auto_mixed":
    add(route, line(80), "A")
    paste(route, "R-1", route, "R-1 copy")
    placed = add(route, line(100), "F", fiberq=True)
    EXPECT["F"] = str(placed["fiberq_uuid"])
    paste(route, "R-2", cables, "R-2 copy")
    add(poles, point(50), "P-new")
    save(route, stop=False)
    save(cables)
elif CASE in ("plain_gpkg", "plain_memory"):
    add(route, line(80), "A")
    route.beginEditCommand("Features split")
    result = route.splitFeatures(QgsLineString([QgsPoint(X + 100, Y - 10), QgsPoint(X + 100, Y + 10)]), False,
                                 False)
    route.endEditCommand()
    say("split R-1", result)
    paste(route, "R-2", route, "R-2 copy")
    paste(poles, "P-1", poles, "P-1 copy")
    undo_redo(route)
    undo_redo(poles)
    save(route)
    save(poles)
elif CASE == "plain_refused":
    add(poles, point(50), "dup")
    add(poles, point(60), "dup")
    if save(poles):
        raise SystemExit("premise: the UNIQUE index refuses the save")
    given = sorted("" if blank(f["fiberq_uuid"]) else str(f["fiberq_uuid"]) for f in poles.getFeatures()
                   if f.id() < 0)
    say("given before the refusal", given)
    undo_redo(poles, rounds=2)
    added = sorted(f.id() for f in poles.getFeatures() if f.id() < 0)
    assert poles.changeAttributeValue(added[0], poles.fields().indexOf("naziv"), "dup 2")
    save(poles)
    EXPECT["given"] = given
for layer in layers.values():
    if layer.isEditable():
        say("left editable, saved", layer.name(), layer.commitChanges())


print("RESULT " + json.dumps({"rows": on_disk(), "expect": EXPECT, "skip": SKIP, "lines": LINES}), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _child(tmp_path, case):
    """Run one case in a child: the rows on disk, ``{table: [[naziv, fiberq_uuid]]}``, and what to expect."""
    script = tmp_path / ("identity_%s.py" % case)
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CASE@@", repr(case)),
                      encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "%s exited %s (-11 is SIGSEGV):\n%s" % (case, code, output)
    assert "DONE" in output, output
    return result, output


def _no_duplicate(result, output):
    """Every row of every table has a FiberQ ID, and no two rows share one."""
    values = [uuid for rows in result["rows"].values() for _naziv, uuid in rows]
    assert all(values), "a feature was saved with no FiberQ ID: %r\n%s" % (result["rows"], output)
    shared = sorted({value for value in values if values.count(value) > 1})
    assert not shared, "FiberQ IDs saved twice: %r in %r\n%s" % (shared, result["rows"], output)


def _row(result, table, naziv):
    return dict(map(tuple, result["rows"][table]))[naziv]


@pytest.mark.parametrize("original", ["saved", "added", "added_route"])
def test_a_cross_layer_paste_saved_twice_leaves_no_duplicate(tmp_path, original):
    """Automatic group: a Route feature pasted into the cables, then two saves. ``saved``: R-3 from the file, its
    copy's fid lower than its own. ``added``: X placed and saved earlier in the session, so every later save of
    the session still lists it among the adds; the copy's save is started from the cables. ``added_route``: the
    same, started from Route, so the save reads Route's new features before the cables': X is settled there."""
    result, output = _child(tmp_path, "cross_%s" % original)
    _no_duplicate(result, output)
    name = "R-3" if original == "saved" else "X"
    assert result["expect"][name], output
    assert _row(result, "Route", name) == result["expect"][name], "the original lost its FiberQ ID\n" + output


def test_a_keep_editing_roll_back_then_a_save_leaves_no_duplicate(tmp_path):
    """Automatic group: X placed and saved keeping the layer editable, Y added and rolled back keeping it
    editable, X pasted into the cables, saved. The roll-back still lists X among the adds."""
    result, output = _child(tmp_path, "rollback")
    _no_duplicate(result, output)
    assert result["expect"]["X"], output
    assert _row(result, "Route", "X") == result["expect"]["X"], "the original lost its FiberQ ID\n" + output
    assert "Y" not in dict(map(tuple, result["rows"]["Route"])), output


def _qgis_version():
    from qgis.core import Qgis
    return Qgis.QGIS_VERSION_INT


@pytest.mark.parametrize("write", ["paste", "add", "saved"])
def test_a_fid_a_keep_editing_roll_back_hands_out_again_is_swept(tmp_path, write):
    """Automatic group: A pasted into Route and saved keeping it editable, Y added and rolled back keeping it
    editable, the cables started again, which joins Route to a new transaction, then R-1 pasted into Route as B, or
    B drawn with QGIS's Add, or R-1 pasted after a keep-editing save of Route, and saved. B gets Y's fid again. Only
    an add the sweep read is settled -- not at the roll-back, nor at a save while it is listed but gone -- so B is
    swept: a settled rolled-back fid left B with R-1's ID, or with none."""
    if not 34000 <= _qgis_version() < 40400:
        pytest.skip("QGIS 3.40 to 4.2: 3.22 leaves Route's transaction closed, where the write crashes QGIS itself, "
                    "and 4.4 refuses it (test_an_add_another_layer_s_roll_back_took_away_is_not_settled)")
    result, output = _child(tmp_path, "reused_%s" % write)
    if result["skip"]:
        pytest.skip(result["skip"])
    assert result["expect"]["B_fid"] == result["expect"]["Y_fid"], "premise: B gets Y's fid again\n" + output
    _no_duplicate(result, output)
    assert _row(result, "Route", "R-1") == "u-r1", "R-1 lost its FiberQ ID\n" + output


def test_an_add_another_layer_s_roll_back_took_away_is_not_settled(tmp_path):
    """QGIS 4.4, automatic group: a keep-editing roll-back of Route also takes away C, added to the cables, which the
    cables' buffer still lists. A keep-editing save of the cables, then a paste of U-1 into them, which gets C's fid,
    then the save: the paste gets its own ID. Settled at the first save, C's fid left the paste with U-1's."""
    if _qgis_version() < 40400:
        pytest.skip("QGIS 4.4: the older ones close the group's transaction at the roll-back")
    result, output = _child(tmp_path, "reused_other")
    if result["skip"]:
        pytest.skip(result["skip"])
    _no_duplicate(result, output)
    assert _row(result, "Underground_cables", "U-1") == "u-u1", "U-1 lost its FiberQ ID\n" + output


@pytest.mark.parametrize("trigger", ["copy", "poles"])
def test_a_fiberq_add_waiting_in_an_automatic_group_keeps_its_id_beside_its_copy(tmp_path, trigger):
    """Automatic group: Lay cable leaves its cable in the open session, and a QGIS paste puts a copy of it into the
    aerial cables. Saved from the copy's layer, or from Poles, which comes before both cable layers: the cable keeps
    the ID FiberQ gave it, the copy gets its own, and FiberQ Undo of Lay cable still removes the cable. The first
    of the two kept in the save used to win, and that was the copy."""
    result, output = _child(tmp_path, "laid_%s" % trigger)
    laid = result["expect"]["LAID"]
    saved = {table: dict(map(tuple, rows)) for table, rows in result["expect"]["saved"].items()}
    assert saved["Underground_cables"]["LAID"] == laid, "the laid cable lost its FiberQ ID\n" + output
    assert saved["Aerial_cables"]["LAID copy"] not in (None, laid), "the copy kept the laid cable's ID\n" + output
    assert result["expect"]["undo"] is True, "FiberQ Undo of Lay cable did not find the cable\n" + output
    assert "LAID" not in dict(map(tuple, result["rows"]["Underground_cables"])), output
    _no_duplicate(result, output)


def test_a_moved_paste_gets_its_own_id_in_an_automatic_group(tmp_path):
    """Automatic group: JC-1 pasted into Joint Closures, then Change element type of the paste to TB, then saved:
    the saved JC-1 keeps its ID and the moved paste gets its own."""
    result, output = _child(tmp_path, "cet_paste")
    _no_duplicate(result, output)
    assert _row(result, "Joint_Closures", "JC-1") == "u-jc1", "JC-1 lost its FiberQ ID\n" + output
    assert "JC-1 copy" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output
    assert _row(result, "TB", "JC-1 copy"), output


@pytest.mark.parametrize("trigger", ["tb", "poles", "closures"])
def test_moving_a_copy_of_a_moved_element_leaves_the_element_its_id(tmp_path, trigger):
    """Automatic group: Change element type of JC-1 into TB, where it waits in the session bound to u-jc1; a QGIS
    paste of it within TB; Change element type of that paste to Poles. Saved from TB, Poles or Joint Closures: the
    moved element keeps u-jc1 and the moved paste gets its own. The second move took the element's binding, so the
    element was given a new ID and the paste kept u-jc1."""
    result, output = _child(tmp_path, "copy_of_moved_%s" % trigger)
    _no_duplicate(result, output)
    assert _row(result, "TB", "JC-1") == "u-jc1", "the moved element lost its FiberQ ID\n" + output
    assert "JC-1" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output
    assert _row(result, "Poles", "P") != "u-jc1", output


@pytest.mark.parametrize("case", ["copy_of_placed_closures", "copy_of_placed_tb", "copy_of_imported"])
def test_moving_a_copy_of_a_fiberq_add_waiting_in_its_session_leaves_the_add_its_id(tmp_path, case):
    """Automatic group: a FiberQ add waiting in Joint Closures' session (the Objects tools' add, or Import points'),
    a QGIS paste of it within the layer, and Change element type of the paste to TB, saved from Joint Closures or TB:
    the add keeps its FiberQ ID and the moved paste gets its own, and FiberQ Undo of the placement still removes
    the add. The move took the add's binding: the add was given a new ID, and the Undo found nothing to remove."""
    result, output = _child(tmp_path, case)
    placed = result["expect"]["F"]
    saved = {table: dict(map(tuple, rows)) for table, rows in result["expect"]["saved"].items()}
    assert placed and saved["Joint_Closures"]["F"] == placed, "the FiberQ add lost its ID\n" + output
    assert saved["TB"]["F copy"] not in (None, placed), "the moved paste kept the add's ID\n" + output
    if case != "copy_of_imported":
        assert result["expect"]["undo"] is True, "FiberQ Undo of the placement did not find it\n" + output
        assert "F" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output
    _no_duplicate(result, output)


def test_a_copy_made_before_a_move_into_its_layer_leaves_the_id_on_the_moved_element(tmp_path):
    """Automatic group: a QGIS paste of JC-1 into TB, then Change element type of JC-1 to TB beside it, saved from
    TB: the moved element keeps u-jc1 and the paste gets its own. The paste, the earlier add, kept it."""
    result, output = _child(tmp_path, "copy_before_move_same")
    _no_duplicate(result, output)
    assert _row(result, "TB", "JC-1") == "u-jc1", "the moved element lost its FiberQ ID to the paste\n" + output
    assert _row(result, "TB", "P") != "u-jc1", output


def test_a_paste_moved_twice_gets_its_own_id_in_an_automatic_group(tmp_path):
    """Automatic group: a QGIS paste of JC-1 within Joint Closures, moved to TB and then to Poles before any save,
    saved from Poles: JC-1 keeps its ID and the moved paste gets its own. The second move dropped the check."""
    result, output = _child(tmp_path, "paste_moved_twice")
    _no_duplicate(result, output)
    assert _row(result, "Joint_Closures", "JC-1") == "u-jc1", "JC-1 lost its FiberQ ID\n" + output
    assert _row(result, "Poles", "P") != "u-jc1", output


@pytest.mark.parametrize("taken_back", ["discarded", "rolled_back", "reopened"])
def test_a_paste_after_a_move_taken_back_gets_its_own_id_in_an_automatic_group(tmp_path, taken_back):
    """Automatic group: Change element type of JC-1 into TB, then the move taken back -- Discard, Rollback Edits that
    keeps TB editable, or the project closed without saving and read again -- then a QGIS paste of JC-1 into TB,
    which gets the fid the moved copy had, and TB saved: JC-1 keeps its ID and the paste gets its own. FiberQ still
    vouched for the copy at that fid, and the paste kept u-jc1."""
    if taken_back == "rolled_back" and _qgis_version() < 34000:
        pytest.skip("QGIS 3.22 leaves TB's transaction closed after a keep-editing roll-back, where a write crashes "
                    "QGIS itself")
    result, output = _child(tmp_path, "move_%s" % taken_back)
    if result["skip"]:
        pytest.skip(result["skip"])
    assert result["expect"]["paste_fid"] == result["expect"]["moved_fid"], (
        "premise: the paste gets the fid the moved copy had\n" + output)
    _no_duplicate(result, output)
    assert _row(result, "Joint_Closures", "JC-1") == "u-jc1", "JC-1 lost its FiberQ ID\n" + output


@pytest.mark.parametrize("case", ["imported_tb", "imported_closures", "placed_tb", "placed_closures"])
def test_a_fiberq_add_whose_move_is_undone_keeps_its_id_in_an_automatic_group(tmp_path, case):
    """Automatic group: Import points' add, or the Objects tools' add, waits in Joint Closures' session; Change
    element type moves it to TB, and QGIS's Undo in Joint Closures takes the move's delete back; saved from TB or
    from Joint Closures. The add keeps its FiberQ ID, the move's copy gets its own, and FiberQ Undo of the
    placement still removes it. The copy, which FiberQ still vouched for, kept the ID, the add was given a new one,
    and the Undo found nothing to remove."""
    result, output = _child(tmp_path, "restored_%s" % case)
    value = result["expect"]["F"]
    saved = {table: dict(map(tuple, rows)) for table, rows in result["expect"]["saved"].items()}
    assert value and saved["Joint_Closures"]["F"] == value, "the add whose move was undone lost its ID\n" + output
    assert saved["TB"]["F"] not in (None, value), "the move's copy kept the add's ID\n" + output
    if case.startswith("placed"):
        assert result["expect"]["undo"] is True, "FiberQ Undo of the placement did not find it\n" + output
        assert "F" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output
    _no_duplicate(result, output)


@pytest.mark.parametrize("trigger", ["tb", "closures"])
def test_an_imported_point_whose_move_is_undone_keeps_its_id_beside_its_paste_in_an_automatic_group(
        tmp_path, trigger):
    """Automatic group: an imported point, a QGIS paste of it within Joint Closures, the point moved to TB, and
    QGIS's Undo in Joint Closures takes the move's delete back; saved from TB or from Joint Closures. The point keeps
    its ID ahead of the paste and of the move's copy, which get their own. The copy, which FiberQ still vouched for,
    kept the ID, and the point was given a new one."""
    result, output = _child(tmp_path, "restored_imported_paste_%s" % trigger)
    value = result["expect"]["F"]
    saved = {table: dict(map(tuple, rows)) for table, rows in result["expect"]["saved"].items()}
    assert value and saved["Joint_Closures"]["F"] == value, (
        "the imported point whose move was undone lost its ID\n" + output)
    assert saved["Joint_Closures"]["P"] not in (None, value), "the paste kept the point's ID\n" + output
    assert saved["TB"]["F"] not in (None, value), "the move's copy kept the point's ID\n" + output
    _no_duplicate(result, output)


@pytest.mark.parametrize("trigger", ["tb", "poles"])
def test_a_double_move_whose_second_delete_is_undone_leaves_the_id_on_the_first_copy_in_an_automatic_group(
        tmp_path, trigger):
    """Automatic group: JC-1 moved to TB, that copy moved on to Poles, and QGIS's Undo in TB takes the second
    move's delete back; saved from TB or from Poles. The first move stands: the copy in TB keeps u-jc1 and the one
    in Poles gets its own. The Poles copy, which FiberQ still vouched for, kept u-jc1."""
    result, output = _child(tmp_path, "restored_double_%s" % trigger)
    _no_duplicate(result, output)
    assert _row(result, "TB", "JC-1") == "u-jc1", "the copy whose delete was undone lost its FiberQ ID\n" + output
    assert _row(result, "Poles", "JC-1") != "u-jc1", output
    assert "JC-1" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output


@pytest.mark.parametrize("trigger", ["tb", "poles", "closures"])
def test_an_imported_point_moved_twice_keeps_its_id_on_its_first_copy_in_an_automatic_group(tmp_path, trigger):
    """Automatic group: an imported point moved to TB, that copy moved on to Poles, and QGIS's Undo in TB takes the
    second move's delete back; saved from TB, Poles or Joint Closures. The first move stands: the copy in TB keeps
    the point's ID and the one in Poles gets its own. The Poles copy, which FiberQ still vouched for, kept the ID."""
    result, output = _child(tmp_path, "restored_imported_twice_%s" % trigger)
    value = result["expect"]["F"]
    _no_duplicate(result, output)
    assert value and _row(result, "TB", "F") == value, (
        "the copy whose delete was undone lost the point's FiberQ ID\n" + output)
    assert _row(result, "Poles", "F") != value, "the second move's copy kept the point's ID\n" + output
    assert "F" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output


@pytest.mark.parametrize("case", ["redo_tb", "redo_closures", "redo_paste_tb", "redo_paste_closures"])
def test_fiberq_undo_after_a_redo_whose_move_is_undone_removes_the_feature_in_an_automatic_group(tmp_path, case):
    """Automatic group: a FiberQ placement, saved; the session started again, with a QGIS paste of the placement
    within Joint Closures when asked; FiberQ Undo and Redo; Change element type moves the feature Redo put back to
    TB, and QGIS's Undo in Joint Closures takes the move's delete back; saved from TB or from Joint Closures. That
    feature keeps its FiberQ ID, the copy and the paste get their own, and the next FiberQ Undo removes the feature
    and leaves the paste. The copy kept the ID, and the Undo refused."""
    result, output = _child(tmp_path, "restored_%s" % case)
    assert result["expect"]["redo"] == [True, True], "premise: FiberQ Undo and Redo ran\n" + output
    value = result["expect"]["F"]
    saved = {table: dict(map(tuple, rows)) for table, rows in result["expect"]["saved"].items()}
    assert value and saved["Joint_Closures"]["F"] == value, "the feature Redo put back lost its ID\n" + output
    assert saved["TB"]["F"] not in (None, value), "the move's copy kept the ID\n" + output
    left = dict(map(tuple, result["rows"]["Joint_Closures"]))
    if case.startswith("redo_paste"):
        assert saved["Joint_Closures"]["P"] not in (None, value), "the paste kept the ID\n" + output
        assert "P" in left, "FiberQ Undo removed the user's paste\n" + output
    assert result["expect"]["undo"] is True, "FiberQ Undo refused\n" + output
    assert "F" not in left, output
    _no_duplicate(result, output)


@pytest.mark.parametrize("trigger", ["closures", "tb"])
def test_fiberq_undo_after_a_redo_beside_a_paste_elsewhere_whose_move_is_undone_keeps_the_paste_in_an_automatic_group(
        tmp_path, trigger):
    """Automatic group: a FiberQ placement, saved; the session started again, a QGIS paste of the placement into
    TB, FiberQ Undo and Redo; Change element type moves the feature Redo put back to Poles, and QGIS's Undo in Joint
    Closures takes the move's delete back; saved from Joint Closures or from TB. That feature keeps its FiberQ ID
    ahead of the paste and of the move's copy, which get their own, and the next FiberQ Undo removes the feature and
    leaves the paste. The copy kept the ID, and the Undo refused."""
    result, output = _child(tmp_path, "restored_redo_elsewhere_%s" % trigger)
    assert result["expect"]["redo"] == [True, True], "premise: FiberQ Undo and Redo ran\n" + output
    value = result["expect"]["F"]
    saved = {table: dict(map(tuple, rows)) for table, rows in result["expect"]["saved"].items()}
    assert value and saved["Joint_Closures"]["F"] == value, "the feature Redo put back lost its ID\n" + output
    assert saved["TB"]["P"] not in (None, value), "the paste kept the ID\n" + output
    assert saved["Poles"]["F"] not in (None, value), "the move's copy kept the ID\n" + output
    assert result["expect"]["undo"] is True, "FiberQ Undo refused\n" + output
    assert "F" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output
    assert "P" in dict(map(tuple, result["rows"]["TB"])), "FiberQ Undo removed the user's paste\n" + output
    _no_duplicate(result, output)


def test_fiberq_undo_never_removes_an_unsaved_paste_of_a_feature_the_user_deleted_in_an_automatic_group(tmp_path):
    """Automatic group: a FiberQ placement, saved; a QGIS paste of it within Joint Closures, the placed feature
    deleted with QGIS, then FiberQ Undo of the placement, and the save. The paste stays, with the ID of the feature
    that is gone, and FiberQ Undo answers that it did nothing. The Undo took the paste for the placement and
    deleted it."""
    result, output = _child(tmp_path, "undo_paste")
    left = dict(map(tuple, result["rows"]["Joint_Closures"]))
    assert "P" in left, "FiberQ Undo removed the user's paste\n" + output
    assert result["expect"]["undo"] is False, output
    assert left["P"] == result["expect"]["F"] and "F" not in left, output
    _no_duplicate(result, output)


def test_fiberq_undo_pressed_again_after_the_save_keeps_the_users_paste_in_an_automatic_group(tmp_path):
    """Automatic group: as above, then FiberQ Undo pressed again after the save. The paste kept the ID of the feature
    that is gone, and the second press tries the placement's own fid only: the paste stays. The second press
    followed the ID to the paste and deleted it."""
    result, output = _child(tmp_path, "undo_paste_again")
    left = dict(map(tuple, result["rows"]["Joint_Closures"]))
    assert result["expect"]["undo"] is False, output
    assert "P" in left, "FiberQ Undo removed the user's paste at the second press\n" + output
    assert result["expect"]["undo_again"] is False and left["P"] == result["expect"]["F"], output
    _no_duplicate(result, output)


def test_fiberq_undo_removes_a_placement_moved_away_and_back_in_an_automatic_group(tmp_path):
    """Automatic group: a FiberQ placement, saved, changed to TB and back to Joint Closures with Change element
    type. The feature in Joint Closures is FiberQ's own, bound to the placement's ID: FiberQ Undo removes it at the
    first press, and nothing of it is saved. It was refused as a user's copy."""
    result, output = _child(tmp_path, "moved_back")
    assert result["expect"]["undo"] is True, "FiberQ Undo refused FiberQ's own moved-back element\n" + output
    assert "F" not in dict(map(tuple, result["rows"]["Joint_Closures"])), output
    assert "F" not in dict(map(tuple, result["rows"]["TB"])), output
    _no_duplicate(result, output)


def test_an_id_typed_into_a_new_feature_stays_on_it_and_on_its_copy_in_an_automatic_group(tmp_path):
    """Automatic group: an ID typed into a QGIS add in Route and a QGIS paste of it into the cables, one save. Nothing
    names either the original, so both keep the ID, and rule B4 reports them. The one the save swept first kept it,
    and the other got a new one."""
    result, output = _child(tmp_path, "auto_typed")
    assert _row(result, "Route", "T") == "u-typed", "the add lost the ID typed into it\n" + output
    assert _row(result, "Underground_cables", "T copy") == "u-typed", (
        "the sweep named the feature it kept first the original\n" + output)


@pytest.mark.parametrize("trigger", ["tb", "poles", "closures"])
def test_an_imported_point_moved_twice_and_brought_back_keeps_its_id_in_an_automatic_group(tmp_path, trigger):
    """Automatic group: a point Import points left in Joint Closures, moved to TB and that copy on to Poles, then
    QGIS's Undo in Joint Closures. It rolls the group's transaction back past the later edits of TB and Poles, whose
    edit buffers stay as they were: the point is back, and so is its first copy, which TB's buffer no longer lists,
    so it reads as a saved feature. The point brought back is never given a new ID: it keeps it beside that copy,
    and rule B4 reports the pair. The point was given a new one."""
    result, output = _child(tmp_path, "restored_imported_twice_back_%s" % trigger)
    value = result["expect"]["F"]
    assert value and _row(result, "Joint_Closures", "F") == value, (
        "the point brought back was given a new FiberQ ID\n" + output)
    holders = sorted((table, naziv) for table, rows in result["rows"].items() for naziv, uuid in rows if uuid == value)
    assert holders == [("Joint_Closures", "F"), ("TB", "F")], output


def test_an_add_made_before_the_column_arrived_gets_its_id_in_an_automatic_group(tmp_path):
    """Automatic group: a QGIS add waits in the group when a FiberQ tool adds the fiberq_uuid column to the data
    source, then another add, then the save. The group writes the ID into the data source, where the column is, so
    both adds get one: an add with no slot for the column in its edit-buffer copy is left out only of an ordinary
    edit buffer, which drops the write."""
    result, output = _child(tmp_path, "column_arrives")
    saved = result["expect"]["old"]
    assert saved["before"] and saved["after"] and saved["before"] != saved["after"], output


def test_copies_and_new_features_get_their_own_id_in_an_automatic_group(tmp_path):
    """QGIS's Add Feature, a paste into the same layer and into another layer of the group, and a FiberQ
    placement, saved keeping the layers editable, then saved again from another layer."""
    result, output = _child(tmp_path, "auto_mixed")
    _no_duplicate(result, output)
    assert _row(result, "Route", "R-1") == "u-r1" and _row(result, "Route", "R-2") == "u-r2", output
    assert _row(result, "Route", "F") == result["expect"]["F"], "the FiberQ placement lost its ID\n" + output


@pytest.mark.parametrize("case", ["plain_gpkg", "plain_memory"])
def test_copies_split_parts_and_new_features_get_their_own_id_after_undo_and_redo(tmp_path, case):
    """An ordinary edit buffer: Add Feature, Split, two pastes, each undone and redone three times, then saved."""
    result, output = _child(tmp_path, case)
    _no_duplicate(result, output)
    for table, naziv, uuid in (("Route", "R-1", "u-r1"), ("Route", "R-2", "u-r2"), ("Poles", "P-1", "u-p1")):
        names = [row for row in result["rows"][table] if row[1] == uuid]
        assert len(names) == 1 and names[0][0] == naziv, "%s lost its FiberQ ID\n%s" % (naziv, output)


def test_a_refused_save_keeps_the_ids_given_through_undo_and_redo(tmp_path):
    """A UNIQUE index refuses the first save; the IDs given stay as undo steps, survive undo and redo twice, and
    the next save stores them once."""
    result, output = _child(tmp_path, "plain_refused")
    _no_duplicate(result, output)
    given = result["expect"]["given"]
    assert len(given) == 2 and all(given), "no FiberQ ID was given before the refusal\n" + output
    stored = sorted(uuid for naziv, uuid in result["rows"]["Poles"] if naziv.startswith("dup"))
    assert stored == given, "the IDs given before the refusal were not the ones saved\n" + output


# ---------------------------------------------------------------------------
# The interchange bundle: IDs that two features share
# ---------------------------------------------------------------------------

ENTRY_LATENT = ("StuboviPlugin", "LatentElements/latent_v1")
ENTRY_RELATIONS = ("StuboviPlugin", "Relacije/relations_v1")


def _shared_network(project):
    """Cables A and B share one FiberQ ID (B was pasted before v1.8.0), C has its own; a manhole on each, one
    pass-through stop per cable and one relation holding all three."""
    cables = _memory(project, "Underground cables", "LineString", [
        (_line(0), "A", "u-dup"), (_line(10), "B", "u-dup"), (_line(20), "C", "u-ok")])
    holders = [(cables, "A"), (cables, "B"), (cables, "C")]
    manholes = _memory(project, "Manholes", "Point", [(_point(50, y), "MH-%s" % n, "u-mh-%s" % n)
                                                      for n, y in (("A", 0), ("B", 10), ("C", 20))])
    stops = {}
    for layer, name in holders:
        stops["%s:%d" % (layer.id(), _fid(layer, name))] = {"elements": [
            {"layer_id": manholes.id(), "fid": _fid(manholes, "MH-%s" % name), "naziv": "", "latent": True}]}
    project.writeEntry(*ENTRY_LATENT, json.dumps({"cables": stops}))
    project.writeEntry(*ENTRY_RELATIONS, json.dumps({"relations": [{
        "id": "rel-1", "uuid": "11111111-2222-3333-4444-555555555555", "name": "Ring", "category": "ring",
        "cables": [{"layer_id": layer.id(), "fid": _fid(layer, name)} for layer, name in holders]}]}))
    return [layer for layer in {layer.id(): layer for layer, _n in holders}.values()] + [manholes]


def _export(project, layers, path):
    from fiberq.core.interchange_bundle import InterchangeBundleWriter

    result = InterchangeBundleWriter(project).write(str(path), layers=layers)
    assert result.ok, result.errors
    return result


def _sidecar(path):
    with contextlib.closing(sqlite3.connect(str(path))) as db:
        stops = sorted(db.execute("SELECT cable_uuid, element_uuid FROM fq_path_stop").fetchall())
        members = sorted(r[0] for r in db.execute("SELECT member_uuid FROM fq_relation_member"))
    return stops, members


def test_the_export_leaves_out_what_names_a_shared_id_and_says_so(project, tmp_path):
    """Before, one of the two cables was kept by chance: B's stop deleted A's, and B's member replaced A's."""
    layers = _shared_network(project)
    path = tmp_path / "bundle.gpkg"
    result = _export(project, layers, path)
    stops, members = _sidecar(path)
    assert stops == [("u-ok", "u-mh-C")], stops
    assert members == ["u-ok"], members
    warned = [w for w in result.warnings if "used by more than one feature" in w]
    assert len(warned) == 1 and warned[0].startswith("1 FiberQ ID(s)"), result.warnings


def test_an_id_two_data_sources_hold_is_ambiguous_in_the_bundle_and_back(project, tmp_path):
    """C-1 in the GeoPackage's "Aerial cables", its copy with the same ID in a memory "Underground cables", and a
    relation and a pass-through stop naming C-1. A bundle is one data source: the export leaves the member and the
    stop out and says so, where it used to write them, and the import of a bundle that carries them, as FiberQ
    1.7.0 wrote one, attaches them to neither cable. Both used to end up on the copy, the table imported last."""
    from fiberq.core.interchange_import import InterchangeBundleReader

    cables, = _gpkg(project, str(tmp_path / "net.gpkg"), {"Aerial_cables": (
        "Aerial cables", "LineString", [(_line(0), "C-1", "u-c1")])})
    copy = _memory(project, "Underground cables", "LineString", [(_line(0), "C-1 copy", "u-c1")])
    manholes = _memory(project, "Manholes", "Point", [(_point(50), "MH-1", "u-mh-1")])
    project.writeEntry(*ENTRY_LATENT, json.dumps({"cables": {"%s:%d" % (cables.id(), _fid(cables, "C-1")): {
        "elements": [{"layer_id": manholes.id(), "fid": _fid(manholes, "MH-1"), "naziv": "", "latent": True}]}}}))
    project.writeEntry(*ENTRY_RELATIONS, json.dumps({"relations": [{
        "id": "rel-1", "uuid": "11111111-2222-3333-4444-555555555555", "name": "Ring", "category": "ring",
        "cables": [{"layer_id": cables.id(), "fid": _fid(cables, "C-1")}]}]}))
    path = tmp_path / "bundle.gpkg"
    result = _export(project, [cables, copy, manholes], path)
    assert _sidecar(path) == ([], []), "the bundle names an ID two exported cables hold"
    warned = [w for w in result.warnings if "used by more than one feature" in w]
    assert len(warned) == 1 and warned[0].startswith("1 FiberQ ID(s)"), result.warnings

    with contextlib.closing(sqlite3.connect(str(path))) as db:
        db.execute("INSERT OR IGNORE INTO fq_path_stop (cable_uuid, element_uuid, order_index, is_latent) "
                   "VALUES ('u-c1', 'u-mh-1', 0, 1)")
        relation = db.execute("SELECT uuid FROM fq_relation").fetchone()[0]
        db.execute("INSERT OR IGNORE INTO fq_relation_member (relation_uuid, member_uuid, order_index, role) "
                   "VALUES (?, 'u-c1', 0, 'cable')", (relation,))
        db.commit()
    target = QgsProject()
    target.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    try:
        imported = InterchangeBundleReader(target).read(str(path))
        assert imported.ok, imported.errors
        holders = {"%s:%d" % (layer.id(), f.id()) for layer in target.mapLayers().values()
                   if layer.fields().indexOf("fiberq_uuid") >= 0 for f in layer.getFeatures()
                   if f["fiberq_uuid"] == "u-c1"}
        assert len(holders) == 2, "premise: both cables are imported, into two layers"
        stops = json.loads(target.readEntry(*ENTRY_LATENT, "")[0] or "{}").get("cables", {})
        assert not set(stops) & holders, "a stop was attached to one of the two cables"
        (ring,) = json.loads(target.readEntry(*ENTRY_RELATIONS, "")[0])["relations"]
        assert ring["cables"] == [], "a member was attached to one of the two cables: %r" % ring
        assert [m.get("member_uuid") for m in ring.get("kept_members", [])] == ["u-c1"], ring
        warned = [w for w in imported.warnings if "used by more than one feature this import added" in w]
        assert len(warned) == 1 and warned[0].startswith("1 FiberQ ID(s)"), imported.warnings
    finally:
        target.removeAllMapLayers()


def _bundle_with_a_shared_id(project, tmp_path):
    """A bundle as FiberQ 1.7.0 wrote one from a project whose cables A and B share an ID: both cables, and
    the stop and relation member of one of them, naming the shared ID."""
    layers = _shared_network(project)
    path = tmp_path / "bundle.gpkg"
    _export(project, layers, path)
    with contextlib.closing(sqlite3.connect(str(path))) as db:
        db.execute("INSERT OR IGNORE INTO fq_path_stop (cable_uuid, element_uuid, order_index, is_latent) "
                   "VALUES ('u-dup', 'u-mh-B', 0, 1)")
        relation = db.execute("SELECT uuid FROM fq_relation").fetchone()[0]
        db.execute("INSERT OR IGNORE INTO fq_relation_member (relation_uuid, member_uuid, order_index, role) "
                   "VALUES (?, 'u-dup', 5, 'cable')", (relation,))
        db.commit()
    return path


def test_the_import_attaches_nothing_to_an_id_it_added_twice_and_says_so(project, tmp_path):
    from fiberq.core.interchange_import import InterchangeBundleReader

    path = _bundle_with_a_shared_id(project, tmp_path)
    target = QgsProject()
    target.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    try:
        result = InterchangeBundleReader(target).read(str(path))
        assert result.ok, result.errors
        cables = [layer for layer in target.mapLayers().values() if layer.name() == "Underground cables"][0]
        dup_keys = {"%s:%d" % (cables.id(), f.id()) for f in cables.getFeatures() if f["fiberq_uuid"] == "u-dup"}
        assert len(dup_keys) == 2, "premise: both cables are imported"
        stops = json.loads(target.readEntry(*ENTRY_LATENT, "")[0])["cables"]
        assert not set(stops) & dup_keys, "a stop was attached to one of the two cables"
        (ring,) = json.loads(target.readEntry(*ENTRY_RELATIONS, "")[0])["relations"]
        assert len(ring["cables"]) == 1, "a member was attached to one of the two cables: %r" % ring
        assert [m.get("member_uuid") for m in ring.get("kept_members", [])] == ["u-dup"], ring
        warned = [w for w in result.warnings if "used by more than one feature this import added" in w]
        assert len(warned) == 1 and warned[0].startswith("1 FiberQ ID(s)"), result.warnings
    finally:
        target.removeAllMapLayers()
