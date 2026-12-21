# SPDX-License-Identifier: GPL-3.0-or-later
"""FiberQ Undo of an add removes that add, whatever else lies within 1 mm of it (WP5-FU-11).

``FiberQUndoManager.record_add`` named the feature to delete on undo by its shape: the feature with the highest
fid within 1 mm of the recorded geometry. Within 1 mm means touching: two cables meeting at a closure, a cable laid
along the same streets as another, two buildings sharing a wall. Whenever the new feature was not the highest fid
among those, FiberQ Undo deleted the other one:

* Lay cable into the cable layer's open edit session, and the Objects tool into the user's session, leave the new
  feature in that session under a temporary id, the lowest in the layer, so any saved feature touching it won;
* an undo of a delete puts a GeoPackage row back under its OLD fid, so a feature saved since that touches it won,
  and the redo deleted that feature (``test_undo_committed_fid.py``; no tool records a delete yet).

Now the commit says which fid each add was saved under (``utils.errors.commit_and_take_ids``, which
``add_and_save``, Lay cable, the slack tool and the undo manager save with), an add still in an open session is
recorded by its temporary id, which the session's save replaces with the saved fid (``committedFeaturesAdded``), and
at undo time the record's ``fiberq_uuid`` checks that the fid still names the feature recorded.

Driven through the plugin's own Lay cable (``CableManager.lay_cable``, the picker and the message boxes replaced),
on memory layers and GeoPackages in EPSG:3857; FiberQ's own move of a layer into a GeoPackage (Save all layers to
GeoPackage, its file dialog replaced) also from a shapefile, a SpatiaLite table, an SQLite file and a virtual
layer.

Cut infrastructure keeps a cable's fid and FiberQ ID on its longer part and adds the other part as a new feature
with an ID of its own: FiberQ Undo of Lay cable then removes nothing and says that the cable was cut in two while
the new part is there, also after the save and after the project was closed and opened again, and removes the
whole cable once the cut is taken back (driven through the tool's own cut). On a layer with no FiberQ ID column, a
shapefile or a memory layer, the same holds for one cut or several: a cut stands once saved, and until then while
its own edit command is applied in QGIS's undo list or the part it added is still there; a cut taken back stays
taken back once QGIS dropped that command, also when FiberQ Undo's or Redo's own edit dropped it, and when QGIS
makes a later command where it was.

A save that deletes features packs a shapefile, after the commit listed the fids of its adds, and the pack gives
every later feature another fid: an add saved with such a delete is looked up by its shape, as before the commit
said the fids (``utils.errors.packs_on_save``). A save with Save Layer Edits, which keeps the layer in edit mode,
leaves the records of the features it deleted in the file on QGIS 3.40 and 4.4, and QGIS packs it once editing stops:
an add a placement tool saves with that session takes the fid listed for it only where the feature read back there
has its geometry, and is looked up by its shape otherwise.

A later save gives fids to other features too: one that deletes features numbers a shapefile, a GeoJSON file and a
CSV file again from the first deleted feature on, and a FlatGeobuf file is written again in the order of its spatial
index at a save that adds or deletes features or changes a geometry, also at a placement tool's own save
(``utils.errors.sorts_on_save``). On a layer with no FiberQ ID column FiberQ Undo then removes nothing at a fid such
a save may have given another feature, and says so; so it does where the layer has no feature at the fid, and once a
save stored an add it recorded at a temporary fid. A GeoPackage, an SQLite file and a MapInfo file keep their fids.

The features of a GeoJSON file can carry "id" members, which QGIS reads as their fids, while the commit lists each add
at the number of features before it: an add there takes the fid listed for it only where the feature read back at
that fid is the add (``utils.errors.keeps_file_ids``). A save that deletes features, or changes an attribute or a
geometry, writes such a file again in the order of the fids, and QGIS reads a feature with no "id" member at its
place in the file: unless the fids are 0, 1, 2 and so on, FiberQ Undo then removes nothing at a fid alone, and says
so. QGIS 3.22 reads the adds to such a file at the fids 0, 1, 2 and so on, which can be another feature's: FiberQ
Undo removes nothing at a fid two features of a GeoJSON file have, and says so.
"""
import contextlib
import json
import os
import sqlite3
import struct

import pytest
from qgis.core import (NULL, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
                       QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)
from qgis.PyQt.QtWidgets import QDialog, QMessageBox

from fiberq.core.cable_manager import CableManager
from fiberq.core.undo_manager import FiberQUndoManager
from fiberq.utils.errors import OperationErrors, add_and_save, commit_and_take_ids

#: What the cable picker answers (the dialog is replaced): an underground backbone cable of 12 fibres.
PICKED = {
    "vrsta": "podzemni", "tip": "Distribucioni", "podtip": "Backbone", "color_code": "", "broj_cevcica": 1,
    "broj_vlakana": 12, "tip_kabla": "", "vrsta_vlakana": "", "vrsta_omotaca": "", "vrsta_armature": "",
    "talasno_podrucje": "", "naziv": "C-new", "slabljenje_dbkm": 0.0, "hrom_disp_ps_nmxkm": 0.0, "stanje_kabla": "",
    "cable_laying": "underground", "vrsta_mreze": "", "godina_ugradnje": 2026, "konstr_vlakna_u_cevcicama": 0,
    "konstr_sa_uzlepljenim_elementom": 0, "konstr_punjeni_kabl": 0, "konstr_sa_arm_vlaknima": 0,
    "konstr_bez_metalnih": 0, "fibers_per_tube": 12, "total_fibers": 12, "color_standard": "",
}

#: The street both cables run along, from pole A to pole B.
STREET = "LineString (0 0, 10 0, 20 0)"

CABLE_URI = ("LineString?crs=EPSG:3857&field=naziv:string&field=tip:string&field=duzina_m:double"
             "&field=slack_m:double&field=total_len_m:double&field=fiberq_uuid:string")

#: The project entry that holds the ellipsoid lengths are measured on.
_ELLIPSOID = ("Measure", "/Ellipsoid")


class _Bar:
    def __init__(self):
        self.messages = []

    def pushInfo(self, *a):
        self.messages.append(str(a[-1]))

    pushWarning = pushSuccess = pushCritical = pushInfo

    def pushMessage(self, title, text, *a, **k):
        self.messages.append(str(text))


class _Iface:
    def __init__(self):
        self.bar = _Bar()

    def messageBar(self):
        return self.bar

    def mainWindow(self):
        return None

    def mapCanvas(self):
        return self

    def mapUnitsPerPixel(self):
        return 1.0

    def mapSettings(self):
        return self

    def destinationCrs(self):
        """The canvas CRS Lay cable gives the cable layer it makes when the project has none."""
        return QgsCoordinateReferenceSystem("EPSG:3857")


@pytest.fixture
def project(qgis_app):
    """QGIS's project with its layers removed before and after the test, and no CRS and no ``Measure/Ellipsoid``
    entry during it; both are put back afterwards. This file's own fixture: a test file outside WP5's imports none
    of WP5's modules, ``support.core_env`` among them (docs/testing.md)."""
    prj = QgsProject.instance()
    prj.removeAllMapLayers()
    crs = prj.crs()
    ellipsoid, has_ellipsoid = prj.readEntry(*_ELLIPSOID)
    prj.setCrs(QgsCoordinateReferenceSystem())
    prj.removeEntry(*_ELLIPSOID)
    try:
        yield prj
    finally:
        prj.removeAllMapLayers()
        prj.setCrs(crs)
        if has_ellipsoid:
            prj.writeEntry(_ELLIPSOID[0], _ELLIPSOID[1], ellipsoid)
        else:
            prj.removeEntry(*_ELLIPSOID)


@pytest.fixture
def lay(monkeypatch):
    """Lay cable as the menu does, with the picker and message boxes replaced; returns (manager, undo, iface)."""
    class Picker:
        def __init__(self, *a, **k):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        @staticmethod
        def values():
            return dict(PICKED)

    import fiberq.dialogs.cable_dialog as cable_dialog
    monkeypatch.setattr(cable_dialog, "CablePickerDialog", Picker)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    iface = _Iface()
    monkeypatch.setattr("qgis.utils.iface", iface)
    manager = CableManager(iface)
    manager.selected_cable_type = "Distribucioni"
    manager.selected_cable_subtype = "Backbone"
    manager.undo_manager = FiberQUndoManager(iface)
    return manager, manager.undo_manager, iface


def _cable(layer, wkt, name, uuid):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt(wkt))
    feature["naziv"], feature["fiberq_uuid"] = name, uuid
    return feature


def _cables(project, tmp_path, storage, saved=()):
    """The cable layer Kablovi_podzemni holding ``saved`` [(wkt, name, uuid)], in memory, in a GeoPackage or in a
    shapefile, whose DBF keeps ten characters of a column's name: the shapefile has no ``fiberq_uuid`` column."""
    mem = QgsVectorLayer(CABLE_URI, "Kablovi_podzemni", "memory")
    assert mem.dataProvider().addFeatures([_cable(mem, *row) for row in saved])[0]
    layer = mem
    if storage in ("gpkg", "shapefile"):
        options = QgsVectorFileWriter.SaveVectorOptions()
        if storage == "gpkg":
            path = str(tmp_path / "cables.gpkg")
            options.driverName, options.layerName = "GPKG", "Kablovi_podzemni"
            source = f"{path}|layername=Kablovi_podzemni"
        else:
            path = source = str(tmp_path / "cables.shp")
            options.driverName = "ESRI Shapefile"
        written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
        assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
        layer = QgsVectorLayer(source, "Kablovi_podzemni", "ogr")
        assert layer.isValid()
    project.addMapLayer(layer)
    return layer


def _street_and_poles(project):
    route = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", "Route", "memory")
    feature = QgsFeature(route.fields())
    feature.setGeometry(QgsGeometry.fromWkt(STREET))
    assert route.dataProvider().addFeatures([feature])[0]
    project.addMapLayer(route)
    poles = QgsVectorLayer("Point?crs=EPSG:3857&field=tip:string", "Poles", "memory")
    for x, tip in ((0, "A"), (20, "B")):
        pole = QgsFeature(poles.fields())
        pole.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, 0)))
        pole["tip"] = tip
        assert poles.dataProvider().addFeatures([pole])[0]
    project.addMapLayer(poles)
    poles.selectByIds([f.id() for f in poles.getFeatures()])


def _names(layer):
    return sorted(str(f["naziv"]) for f in layer.getFeatures())


STORAGES = ["memory", "gpkg"]


# ---------------------------------------------------------------------------
# what the commit says
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("storage", STORAGES)
def test_each_new_feature_comes_back_carrying_the_fid_it_was_saved_under(project, tmp_path, storage):
    """The user's own adds are in the session first; the commit saves them with ours, and each of ours learns its
    fid. A feature object used to keep its temporary id after the commit."""
    layer = _cables(project, tmp_path, storage, [("LineString (0 9, 5 9)", "old", "u-old")])
    assert layer.startEditing()
    theirs = _cable(layer, "LineString (0 5, 5 5)", "theirs", "u-theirs")
    assert layer.addFeature(theirs)
    ours = [_cable(layer, "LineString (%d 0, %d 0)" % (x, x + 5), "ours%d" % x, "u-ours%d" % x) for x in (0, 10)]
    errors = OperationErrors("test", None)
    assert add_and_save(layer, ours, errors), errors.message()
    assert all(f.id() >= 0 for f in ours), [f.id() for f in ours]
    assert [layer.getFeature(f.id())["naziv"] for f in ours] == ["ours0", "ours10"]


def test_a_feature_the_commit_does_not_list_keeps_its_temporary_id(project, tmp_path):
    """A feature that was never added in this session is not given anyone's fid."""
    layer = _cables(project, tmp_path, "memory")
    assert layer.startEditing()
    added = _cable(layer, "LineString (0 0, 5 0)", "added", "u-added")
    assert layer.addFeature(added)
    stranger = _cable(layer, "LineString (0 0, 5 0)", "stranger", "u-stranger")
    stranger.setId(-999999)
    assert commit_and_take_ids(layer, [stranger, added], OperationErrors("test", None))
    assert stranger.id() == -999999
    assert layer.getFeature(added.id())["naziv"] == "added"


def test_a_feature_whose_uuid_the_commit_does_not_carry_keeps_its_temporary_id(project, tmp_path):
    """The temporary id matches but the saved row is not this feature: no fid is taken on trust."""
    layer = _cables(project, tmp_path, "memory")
    assert layer.startEditing()
    added = _cable(layer, "LineString (0 0, 5 0)", "added", "u-added")
    assert layer.addFeature(added)
    temporary = added.id()
    impostor = _cable(layer, "LineString (0 0, 5 0)", "impostor", "u-impostor")
    impostor.setId(temporary)
    assert commit_and_take_ids(layer, [impostor], OperationErrors("test", None))
    assert impostor.id() == temporary


# ---------------------------------------------------------------------------
# through Lay cable
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("storage", STORAGES)
def test_undoing_a_cable_laid_into_the_users_session_removes_that_cable(project, tmp_path, lay, storage):
    """A saved cable runs along the same street. The new cable waits in the user's session under a temporary id,
    and the undo record took the saved cable for it: FiberQ Undo deleted the saved cable and kept the new one."""
    manager, undo, _iface = lay
    cables = _cables(project, tmp_path, storage, [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    assert cables.startEditing()
    manager.lay_cable()
    assert _names(cables) == ["C-new", "C-saved"], "premise: the cable was laid into the session"
    assert undo.undo() is True
    assert _names(cables) == ["C-saved"]
    assert cables.isEditable(), "the user's session was closed for them"
    cables.rollBack()


@pytest.mark.parametrize("storage", STORAGES)
def test_undoing_a_cable_after_the_user_saved_their_session_removes_that_cable(project, tmp_path, lay, storage):
    """The user saves the session between Lay cable and FiberQ Undo: the temporary id names nothing any more, and
    the save gives the record the cable's saved fid."""
    manager, undo, _iface = lay
    cables = _cables(project, tmp_path, storage, [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    assert cables.startEditing()
    manager.lay_cable()
    assert cables.commitChanges(), cables.commitErrors()
    assert undo.undo() is True
    assert _names(cables) == ["C-saved"]


@pytest.mark.parametrize("storage", STORAGES)
def test_a_cable_laid_and_saved_is_recorded_by_its_saved_fid(project, tmp_path, lay, monkeypatch, storage):
    """No session of the user's: Lay cable saves, and the record carries the saved fid without looking it up by
    shape (the look-up is made to fail here), so the saved cable along the same street is never in question."""
    manager, undo, _iface = lay
    cables = _cables(project, tmp_path, storage, [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)

    def no_lookup(*_a, **_k):
        raise AssertionError("the undo record was looked up by shape")
    monkeypatch.setattr(FiberQUndoManager, "_find_committed_fid", no_lookup)
    manager.lay_cable()
    op = undo._undo_stack[-1]
    assert cables.getFeature(op.feature_id)["naziv"] == "C-new"
    assert undo.undo() is True
    assert _names(cables) == ["C-saved"]


@pytest.mark.parametrize("storage", STORAGES)
def test_undoing_a_cable_qgis_undo_brought_back_from_fiberq_undo_and_redo_removes_that_cable(
        project, tmp_path, lay, storage):
    """Lay cable into the user's session; FiberQ Undo removes the cable there and FiberQ Redo puts it back under a
    new temporary id; QGIS's Undo, pressed twice in the cable layer, takes the re-add and the removal back, so the
    cable is under its first temporary id again; the user saves. The save gives the record the cable's saved fid,
    and FiberQ Undo removes it; the re-add's temporary id, which the save did not keep, names nothing, so the layer's
    saves are no longer followed. FiberQ Redo's re-add dropped the place it replaced, and FiberQ Undo refused."""
    manager, undo, _iface = lay
    cables = _cables(project, tmp_path, storage, [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    assert cables.startEditing()
    manager.lay_cable()
    assert undo.undo() is True and undo.redo() is True
    for _command in range(2):
        cables.undoStack().undo()
    assert _names(cables) == ["C-new", "C-saved"], "premise: QGIS's Undo brought the cable back"
    assert cables.commitChanges(), cables.commitErrors()
    connected = cables.receivers(cables.committedFeaturesAdded)
    assert undo.undo() is True, "FiberQ Undo refused the cable QGIS's Undo brought back"
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _names(cables) == ["C-saved"]
    assert connected == 0, "the save left the layer's saves followed for the re-add it did not keep"


def test_undoing_a_cable_laid_after_the_project_was_read_again_removes_that_cable(project, tmp_path, lay):
    """Lay cable into the user's session; the user discards the session and the project is read again (opened anew,
    or Project > Revert), which gives the cable layer read again the id the closed project's had; Lay cable again,
    and the user saves. The save gives the record the new cable's saved fid, and FiberQ Undo removes it. The
    connection to the closed project's cable layer, deleted with it, stood for the new layer's, so nothing gave the
    record the saved fid, and FiberQ Undo refused. A GeoPackage only: a project file keeps no memory layer's
    features, so the street and the poles are drawn again after the read."""
    manager, undo, _iface = lay
    cables = _cables(project, tmp_path, "gpkg", [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    assert cables.startEditing()
    manager.lay_cable()
    first_id = cables.id()
    path = str(tmp_path / "network.qgs")
    assert project.write(path)
    cables.rollBack()
    assert project.read(path)
    again = project.mapLayer(first_id)
    assert again is not None, "premise: the cable layer read again has the closed project's layer id"
    project.removeMapLayers([layer.id() for layer in project.mapLayers().values() if layer.providerType() == "memory"])
    _street_and_poles(project)
    assert again.startEditing()
    manager.lay_cable()
    assert again.commitChanges(), again.commitErrors()
    assert undo.undo() is True, "FiberQ Undo refused the cable laid after the project was read again"
    assert _names(again) == ["C-saved"]


@pytest.mark.parametrize("copied", ["both_cables", "the_cable_twice"])
def test_fiberq_undo_keeps_the_cables_pasted_into_a_memory_layer_read_again(project, tmp_path, lay, copied):
    """Lay cable makes the memory layer 'Underground cables' and saves its first cable there, U; the user lays C into
    the layer's session and saves (fid 2), and FiberQ Undo and Redo put C back, saved again (fid 3), so C's place
    before the re-add stays with its operation. The user copies the two cables, or C twice; the project is read
    again, and the memory layer comes back empty under the same id and hands its fids out again; the copies are
    pasted back and saved (fids 1 and 2). FiberQ Undo of C refuses, and every paste stays: a place in a memory
    layer names a feature of the layer it was recorded in only. The place C had before the re-add named the paste
    at fid 2, and FiberQ Undo removed it."""
    manager, undo, _iface = lay
    _street_and_poles(project)
    manager.lay_cable()
    cables, = project.mapLayersByName("Underground cables")
    assert cables.providerType() == "memory" and cables.featureCount() == 1, "premise: Lay cable made the layer"
    assert cables.startEditing()
    manager.lay_cable()
    assert cables.commitChanges(), cables.commitErrors()
    assert cables.startEditing()
    assert undo.undo() is True and undo.redo() is True
    assert cables.commitChanges(), cables.commitErrors()
    first, second = sorted(cables.getFeatures(), key=lambda feature: feature.id())
    assert (first.id(), second.id()) == (1, 3), "premise: C's re-add was saved under a fid of its own"
    copies = [first, second] if copied == "both_cables" else [second, second]
    copies = [(QgsGeometry(feature.geometry()), {name: feature[name] for name in cables.fields().names()})
              for feature in copies]
    layer_id = cables.id()
    path = str(tmp_path / "network.qgs")
    assert project.write(path)
    assert project.read(path)
    again = project.mapLayer(layer_id)
    assert again is not None and again.featureCount() == 0, "premise: the memory layer read again is empty"
    assert again.startEditing()
    again.beginEditCommand("Features pasted")
    for number, (geometry, values) in enumerate(copies):
        paste = QgsFeature(again.fields())
        paste.setGeometry(geometry)
        for name, value in values.items():
            paste[name] = value
        paste["naziv"] = "paste %d" % number
        assert again.addFeature(paste)
    again.endEditCommand()
    assert again.commitChanges(), again.commitErrors()
    pasted = sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures())
    assert pasted == [(1, "paste 0"), (2, "paste 1")], "premise: the pastes took the fids the layer had"
    assert undo.undo() is False, "FiberQ Undo removed a feature of the layer read again"
    if again.isEditable():
        assert again.commitChanges(), again.commitErrors()
    assert sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures()) == pasted


def _save_all(undo, path, monkeypatch):
    """Save all layers to GeoPackage as the toolbar button runs it, the file dialog answering ``path``, with the
    plugin's FiberQ Undo ``undo``."""
    import types

    from fiberq.core import export_manager

    monkeypatch.setattr(export_manager, "save_file_name", lambda *a, **k: (str(path), ""))
    export_manager.save_all_layers_to_gpkg(_Iface(), types.SimpleNamespace(undo_manager=undo))


def test_fiberq_undo_follows_its_cables_into_the_geopackage_save_all_moved_them_to(project, tmp_path, lay,
                                                                                   monkeypatch):
    """Lay cable makes the memory layer 'Underground cables' and saves its first cable there, C1 (fid 1); Lay cable
    saves a second, C2 (fid 2). Save all layers to GeoPackage writes every layer into a GeoPackage and points it
    there, the cables under the same layer id and the same fids, and tells FiberQ Undo, so the places it recorded
    in the memory layer last as places in a GeoPackage layer do. FiberQ Undo removes C2; the project is written
    and read again, and FiberQ Undo removes C1 from the layer read again. The places stayed held to the memory
    layer object, and FiberQ Undo refused C1 once the project was read again."""
    manager, undo, _iface = lay
    _street_and_poles(project)
    manager.lay_cable()
    cables, = project.mapLayersByName("Underground cables")
    assert cables.providerType() == "memory", "premise: Lay cable made the layer"
    manager.lay_cable()
    assert sorted(feature.id() for feature in cables.getFeatures()) == [1, 2], "premise: two cables, fids 1 and 2"
    layer_id = cables.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    assert cables.providerType() == "ogr" and project.mapLayer(layer_id) is cables, \
        "premise: Save all pointed the cable layer at the GeoPackage"
    assert sorted(feature.id() for feature in cables.getFeatures()) == [1, 2], "premise: the cables kept their fids"
    assert undo.undo() is True, "FiberQ Undo refused C2 in the layer Save all moved"
    assert sorted(feature.id() for feature in cables.getFeatures()) == [1]
    path = str(tmp_path / "network.qgs")
    assert project.write(path)
    assert project.read(path)
    again = project.mapLayer(layer_id)
    assert again is not None and again.providerType() == "ogr", "premise: the cable layer read again"
    assert undo.undo() is True, "FiberQ Undo refused C1 in the layer read again"
    assert again.featureCount() == 0


def test_fiberq_undo_keeps_the_cables_pasted_into_a_memory_layer_read_again_and_saved_to_a_geopackage(
        project, tmp_path, lay, monkeypatch):
    """The steps of test_fiberq_undo_keeps_the_cables_pasted_into_a_memory_layer_read_again with both cables
    copied, and Save all layers to GeoPackage between the pastes' save and FiberQ Undo. Before the move, FiberQ
    records a cable N saved in the memory layer read again, which gives that layer object a mark of its own.
    The move makes N's place last, and none of the places recorded before the read, which carry the mark of the
    layer object the read replaced, so they never name the pastes. FiberQ Undo removes N, then refuses C, and every
    paste stays in the GeoPackage."""
    manager, undo, _iface = lay
    _street_and_poles(project)
    manager.lay_cable()
    cables, = project.mapLayersByName("Underground cables")
    assert cables.providerType() == "memory" and cables.featureCount() == 1, "premise: Lay cable made the layer"
    assert cables.startEditing()
    manager.lay_cable()
    assert cables.commitChanges(), cables.commitErrors()
    assert cables.startEditing()
    assert undo.undo() is True and undo.redo() is True
    assert cables.commitChanges(), cables.commitErrors()
    first, second = sorted(cables.getFeatures(), key=lambda feature: feature.id())
    assert (first.id(), second.id()) == (1, 3), "premise: C's re-add was saved under a fid of its own"
    copies = [(QgsGeometry(feature.geometry()), {name: feature[name] for name in cables.fields().names()})
              for feature in (first, second)]
    layer_id = cables.id()
    path = str(tmp_path / "network.qgs")
    assert project.write(path)
    assert project.read(path)
    again = project.mapLayer(layer_id)
    assert again is not None and again.featureCount() == 0, "premise: the memory layer read again is empty"
    assert again.startEditing()
    again.beginEditCommand("Features pasted")
    for number, (geometry, values) in enumerate(copies):
        paste = QgsFeature(again.fields())
        paste.setGeometry(geometry)
        for name, value in values.items():
            paste[name] = value
        paste["naziv"] = "paste %d" % number
        assert again.addFeature(paste)
    again.endEditCommand()
    assert again.commitChanges(), again.commitErrors()
    pasted = sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures())
    assert pasted == [(1, "paste 0"), (2, "paste 1")], "premise: the pastes took the fids the layer had"
    placed = QgsFeature(again.fields())
    placed.setGeometry(QgsGeometry.fromWkt("LineString (0 10, 20 10)"))
    placed["naziv"], placed["fiberq_uuid"] = "N", "u-n"
    assert again.startEditing() and again.addFeature(placed)
    assert again.commitChanges(), again.commitErrors()
    undo.record_add(again, next(feature for feature in again.getFeatures() if feature["naziv"] == "N"))
    assert sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures()) == pasted + [(3, "N")], \
        "premise: N was saved at fid 3"
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    assert again.providerType() == "ogr" and project.mapLayer(layer_id) is again, \
        "premise: Save all pointed the layer read again at the GeoPackage"
    assert sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures()) == pasted + [(3, "N")], \
        "premise: the pastes and N kept their fids"
    assert undo.undo() is True, "FiberQ Undo refused N in the layer Save all moved"
    if again.isEditable():
        assert again.commitChanges(), again.commitErrors()
    assert sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures()) == pasted
    assert undo.undo() is False, "FiberQ Undo removed a paste in the GeoPackage"
    if again.isEditable():
        assert again.commitChanges(), again.commitErrors()
    assert sorted((feature.id(), feature["naziv"]) for feature in again.getFeatures()) == pasted


def _fid_named(layer, name):
    return next(feature.id() for feature in layer.getFeatures() if feature["naziv"] == name)


def _rows(layer):
    return sorted((feature.id(), str(feature["naziv"])) for feature in layer.getFeatures())


#: The cause the refusal names for a place FiberQ's own move into a GeoPackage did not keep.
_MOVED = "FiberQ saved its layer to a GeoPackage"


def test_fiberq_undo_refuses_cables_save_all_moved_from_layers_with_a_gap_and_keeps_the_users_features(
        project, tmp_path, lay, monkeypatch):
    """Two memory cable layers, Kablovi_podzemni and Kablovi_vazdusni, each with a cable U at fid 1: Lay cable saves a
    cable into each (fid 2); the user adds a feature P to each with QGIS's Add Feature and saves (fid 3), types the
    laid cable's FiberQ ID into P and saves (rule B4 reports the two), then deletes U and saves, which leaves a gap.
    Save all layers to GeoPackage numbers each layer's features from 1 in the order of their fids (the cable 1, P 2),
    so the move did not keep the fids, and the places FiberQ Undo recorded in the two layers name nothing. FiberQ
    Undo refuses the second cable in the session, and the first once the project was read again, names the move
    among the causes, and every P stays. The places lasted at the fids the memory layers had, where the GeoPackage
    put P, which holds the cable's ID, and FiberQ Undo removed P."""
    manager, undo, iface = lay
    underground = _cables(project, tmp_path, "memory", [("LineString (0 50, 20 50)", "U", "u-u")])
    aerial = QgsVectorLayer(CABLE_URI, "Kablovi_vazdusni", "memory")
    assert aerial.dataProvider().addFeatures([_cable(aerial, "LineString (0 -50, 20 -50)", "U", "u-a")])[0]
    project.addMapLayer(aerial)
    _street_and_poles(project)
    manager.lay_cable()
    monkeypatch.setitem(PICKED, "vrsta", "vazdusni")
    manager.lay_cable()
    for layer in (underground, aerial):
        laid = layer.getFeature(_fid_named(layer, "C-new"))
        assert laid.id() == 2 and laid["fiberq_uuid"], "premise: Lay cable saved its cable at fid 2"
        assert layer.startEditing()
        layer.beginEditCommand("Feature added")
        assert layer.addFeature(_cable(layer, "LineString (0 5, 20 5)", "P", None))
        layer.endEditCommand()
        assert layer.commitChanges(), layer.commitErrors()
        assert layer.startEditing()
        assert layer.changeAttributeValue(_fid_named(layer, "P"), layer.fields().indexOf("fiberq_uuid"),
                                          laid["fiberq_uuid"])
        assert layer.commitChanges(), layer.commitErrors()
        assert layer.startEditing()
        layer.beginEditCommand("Features deleted")
        assert layer.deleteFeature(_fid_named(layer, "U"))
        layer.endEditCommand()
        assert layer.commitChanges(), layer.commitErrors()
        assert _rows(layer) == [(2, "C-new"), (3, "P")], "premise: the cable and P, after a gap"
    ids = [layer.id() for layer in (underground, aerial)]
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    for layer in (underground, aerial):
        assert layer.providerType() == "ogr" and _rows(layer) == [(1, "C-new"), (2, "P")], \
            "premise: Save all numbered the features from 1"
        assert layer.getFeature(2)["fiberq_uuid"] == layer.getFeature(1)["fiberq_uuid"], \
            "premise: P holds the cable's FiberQ ID"
    undone = undo.undo()
    assert _rows(aerial) == [(1, "C-new"), (2, "P")], "FiberQ Undo removed the user's feature in the session"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]
    path = str(tmp_path / "network.qgs")
    assert project.write(path)
    assert project.read(path)
    again = project.mapLayer(ids[0])
    assert again is not None and _rows(again) == [(1, "C-new"), (2, "P")], "premise: the layer read again"
    undone = undo.undo()
    if again.isEditable():
        assert again.commitChanges(), again.commitErrors()
    assert _rows(again) == [(1, "C-new"), (2, "P")], "FiberQ Undo removed the user's feature after the read"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def _four(project, tmp_path, source):
    """N1 to N4 with no FiberQ ID column in the project: a memory layer, a shapefile, or a SpatiaLite table GDAL
    writes. A shapefile's fids run from 0, the others' from 1."""
    mem = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", "Cables", "memory")
    features = []
    for number in range(4):
        feature = QgsFeature(mem.fields())
        feature.setGeometry(QgsGeometry.fromWkt("LineString (0 %d, 20 %d)" % (10 * number, 10 * number)))
        feature["naziv"] = "N%d" % (number + 1)
        features.append(feature)
    assert mem.dataProvider().addFeatures(features)[0]
    layer = mem
    if source != "memory":
        options = QgsVectorFileWriter.SaveVectorOptions()
        if source == "shapefile":
            path = str(tmp_path / "cables.shp")
            options.driverName = "ESRI Shapefile"
            uri, provider = path, "ogr"
        else:
            path = str(tmp_path / "cables.sqlite")
            options.driverName, options.layerName = "SQLite", "cables"
            options.datasourceOptions = ["SPATIALITE=YES"]
            uri, provider = "dbname='%s' table=\"cables\" (GEOMETRY)" % path, "spatialite"
        written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
        if written[0] != QgsVectorFileWriter.WriterError.NoError:
            pytest.skip("GDAL here cannot write the %s: %r" % (source, written))
        layer = QgsVectorLayer(uri, "Cables", provider)
        assert layer.isValid(), uri
    project.addMapLayer(layer)
    return layer


@pytest.mark.parametrize("when", ["in_the_session", "after_a_read"])
@pytest.mark.parametrize("source", ["memory", "shapefile", "spatialite"])
def test_fiberq_undo_refuses_an_add_it_recorded_with_no_id_once_save_all_gave_its_layer_other_fids(
        project, tmp_path, monkeypatch, source, when):
    """A layer of four features N1 to N4 with no FiberQ ID column, so FiberQ Undo records no ID: a memory layer and
    a SpatiaLite table whose N2 the user deleted (fids 1, 3 and 4), and a shapefile (fids 0 to 3). FiberQ Undo records
    the add of N3. Save all layers to GeoPackage numbers the features from 1 in the order of their fids, so N3 and
    the features after it change fids, and the place FiberQ Undo recorded names nothing. FiberQ Undo refuses, in the
    session and once the project was read again, names the move among the causes, and removes nothing. The place
    named the fid the GeoPackage gave another feature, the next one after the gap and the one before from the
    shapefile, and FiberQ Undo removed it."""
    layer = _four(project, tmp_path, source)
    if source != "shapefile":
        assert layer.startEditing() and layer.deleteFeature(_fid_named(layer, "N2"))
        assert layer.commitChanges(), layer.commitErrors()
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N3")))
    recorded = undo._undo_stack[-1]
    assert recorded.feature_id == (2 if source == "shapefile" else 3), "premise: FiberQ Undo recorded N3's fid"
    assert "fiberq_uuid" not in recorded.attributes, "premise: FiberQ Undo recorded no FiberQ ID"
    layer_id = layer.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    moved = project.mapLayer(layer_id)
    assert moved is layer and layer.providerType() == "ogr", "premise: Save all pointed the layer at the GeoPackage"
    assert _fid_named(layer, "N3") != recorded.feature_id, "premise: the GeoPackage gave N3 another fid"
    if when == "after_a_read":
        path = str(tmp_path / "network.qgs")
        assert project.write(path)
        assert project.read(path)
        moved = project.mapLayer(layer_id)
        assert moved is not None and moved.providerType() == "ogr", "premise: the layer read again"
    before = _rows(moved)
    undone = undo.undo()
    if moved.isEditable():
        assert moved.commitChanges(), moved.commitErrors()
    assert _rows(moved) == before, "FiberQ Undo removed a feature it did not record"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def test_fiberq_undo_refuses_an_add_in_a_layer_save_all_rebuilt_from_the_geopackage_after_a_gap(
        project, tmp_path, monkeypatch):
    """A memory layer of four features with no FiberQ ID column, whose N2 the user deleted (fids 1, 3 and 4); FiberQ
    Undo records the add of N3. Save all layers to GeoPackage writes the layer, and the layer will not read the file
    (its setDataSource is made to point at a missing one), so Save all builds the layer again from the GeoPackage
    under its id (QGIS 3.36 and later), and the GeoPackage numbered the features from 1. The place FiberQ Undo
    recorded names nothing: FiberQ Undo refuses, names the move among the causes, and removes nothing. The place
    named the fid the GeoPackage gave N4, and FiberQ Undo removed N4."""
    layer = _four(project, tmp_path, "memory")
    assert layer.startEditing() and layer.deleteFeature(_fid_named(layer, "N2"))
    assert layer.commitChanges(), layer.commitErrors()
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N3")))
    recorded = undo._undo_stack[-1]
    layer_id = layer.id()
    missing = str(tmp_path / "missing" / "none.gpkg") + "|layername=x"

    def unreadable(_uri, name, provider, *rest):
        return QgsVectorLayer.setDataSource(layer, missing, name, provider)
    layer.setDataSource = unreadable
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    rebuilt = project.mapLayer(layer_id)
    if rebuilt is None:
        pytest.skip("a layer built again keeps its id from QGIS 3.36 (QgsMapLayer.setId)")
    assert rebuilt.providerType() == "ogr" and _rows(rebuilt) == [(1, "N1"), (2, "N3"), (3, "N4")], \
        "premise: Save all built the layer again from the GeoPackage, its features numbered from 1"
    assert recorded.feature_id is None, "the place FiberQ Undo recorded names a fid the move did not keep"
    undone = undo.undo()
    if rebuilt.isEditable():
        assert rebuilt.commitChanges(), rebuilt.commitErrors()
    assert _rows(rebuilt) == [(1, "N1"), (2, "N3"), (3, "N4")], "FiberQ Undo removed a feature it did not record"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def test_fiberq_undo_refuses_an_add_once_the_geopackage_took_a_column_named_fid_for_the_fids(
        project, tmp_path, monkeypatch):
    """A memory layer of three features N1 to N3 (fids 1 to 3) with no FiberQ ID column and a column named fid
    holding 2, 3 and 4, as features copied out of a GeoPackage table can carry it; FiberQ Undo records the add of
    N2. Save all layers to GeoPackage writes the layer, and the GeoPackage takes that column for the fids, N1 at 2,
    so the place FiberQ Undo recorded names nothing: FiberQ Undo refuses, names the move among the causes, and
    removes nothing. The place lasted at fid 2, where the GeoPackage put N1, and FiberQ Undo removed N1."""
    layer = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string&field=fid:integer", "Cables", "memory")
    features = []
    for number in range(3):
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromWkt("LineString (0 %d, 20 %d)" % (10 * number, 10 * number)))
        feature["naziv"], feature["fid"] = "N%d" % (number + 1), number + 2
        features.append(feature)
    assert layer.dataProvider().addFeatures(features)[0]
    project.addMapLayer(layer)
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N2")))
    assert undo._undo_stack[-1].feature_id == 2, "premise: FiberQ Undo recorded N2 at fid 2"
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    if layer.providerType() == "memory":
        pytest.skip("GDAL here does not take a column named fid for the fids (UNIQUE constraint failed), so Save all "
                    "does not move the layer")
    assert layer.providerType() == "ogr" and _rows(layer) == [(2, "N1"), (3, "N2"), (4, "N3")], \
        "premise: the GeoPackage took the column named fid for the fids"
    undone = undo.undo()
    if layer.isEditable():
        assert layer.commitChanges(), layer.commitErrors()
    assert _rows(layer) == [(2, "N1"), (3, "N2"), (4, "N3")], "FiberQ Undo removed a feature it did not record"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def test_fiberq_undo_refuses_an_add_once_save_all_wrote_a_layer_that_hands_its_rows_out_in_an_order_of_its_own(
        project, tmp_path, monkeypatch):
    """A virtual layer, standing in for a database layer, whose features N1 to N4 take their fids 1 to 4 from a
    column and come out last first, as a database table can hand its rows out in an order of its own; it has no
    FiberQ ID column. FiberQ Undo records the add of N2. Save all layers to GeoPackage writes the features in the
    order the layer hands them out and numbers them from 1, N4 first, so the fids run from 1 to 4 again under other
    features, and the place FiberQ Undo recorded names nothing: FiberQ Undo refuses, names the move among the
    causes, and removes nothing. The place lasted at fid 2, where the GeoPackage put N3, and FiberQ Undo removed
    N3."""
    from qgis.core import QgsVirtualLayerDefinition, QgsWkbTypes

    rows = " UNION ALL ".join(
        "SELECT %d AS id, 'N%d' AS naziv, MakeLine(MakePoint(0, %d, 3857), MakePoint(20, %d, 3857)) AS geometry"
        % (number, number, 10 * number, 10 * number) for number in range(1, 5))
    definition = QgsVirtualLayerDefinition()
    definition.setQuery("SELECT * FROM (%s) ORDER BY id DESC" % rows)
    definition.setUid("id")
    definition.setGeometryField("geometry")
    definition.setGeometryWkbType(QgsWkbTypes.Type.LineString if hasattr(QgsWkbTypes, "Type")
                                  else QgsWkbTypes.LineString)
    definition.setGeometrySrid(3857)
    layer = QgsVectorLayer(definition.toString(), "Cables", "virtual")
    assert layer.isValid(), definition.toString()
    project.addMapLayer(layer)
    assert [feature["naziv"] for feature in layer.getFeatures()] == ["N4", "N3", "N2", "N1"] and \
        _rows(layer) == [(1, "N1"), (2, "N2"), (3, "N3"), (4, "N4")], "premise: fids 1 to 4, handed out last first"
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(2))
    layer_id = layer.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    moved = project.mapLayer(layer_id)
    shuffled = [(1, "N4"), (2, "N3"), (3, "N2"), (4, "N1")]
    assert moved is not None and moved.providerType() == "ogr" and _rows(moved) == shuffled, \
        "premise: the GeoPackage numbered the features from 1 in the order the layer handed them out"
    undone = undo.undo()
    if moved.isEditable():
        assert moved.commitChanges(), moved.commitErrors()
    assert _rows(moved) == shuffled, "FiberQ Undo removed a feature it did not record"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def test_fiberq_undo_refuses_adds_recorded_before_and_after_make_permanent_once_save_all_gave_them_other_fids(
        project, tmp_path, monkeypatch):
    """A memory layer N1 to N4 with no FiberQ ID column; FiberQ Undo records the add of N4, which gives the layer a
    mark of its own. QGIS's Make Permanent writes the layer into an SQLite file and points the same layer object at
    it, where FiberQ Undo records the add of N3 with no mark, as in any SQLite table. The user deletes N2 and saves
    (fids 1, 3 and 4). Save all layers to GeoPackage numbers the features from 1, so N3 and N4 change fids, and
    neither place names anything: FiberQ Undo refuses both, names the move among the causes, and removes nothing.
    N3's place, which carries no mark, lasted at fid 3, where the GeoPackage put N4, and FiberQ Undo removed N4."""
    layer = _four(project, tmp_path, "memory")
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N4")))
    mark = undo.mark_of(layer)
    assert mark, "premise: the memory layer carries a mark"
    path = str(tmp_path / "cables.sqlite")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName, options.layerName = "SQLite", "cables"
    options.datasourceOptions = ["SPATIALITE=YES"]
    written = QgsVectorFileWriter.writeAsVectorFormatV3(layer, path, QgsCoordinateTransformContext(), options)
    if written[0] != QgsVectorFileWriter.WriterError.NoError:
        pytest.skip("GDAL here cannot write the SQLite file: %r" % (written,))
    layer.setDataSource(path + "|layername=cables", layer.name(), "ogr")
    assert layer.isValid() and layer.dataProvider().storageType() == "SQLite" and undo.mark_of(layer) == mark, \
        "premise: Make Permanent pointed the same layer object, mark and all, at the SQLite file"
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N3")))
    assert [op.layer_token for op in undo._undo_stack] == [mark, None], "premise: N3's place carries no mark"
    assert layer.startEditing() and layer.deleteFeature(_fid_named(layer, "N2"))
    assert layer.commitChanges(), layer.commitErrors()
    assert _rows(layer) == [(1, "N1"), (3, "N3"), (4, "N4")], "premise: a gap after N1"
    layer_id = layer.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    renumbered = [(1, "N1"), (2, "N3"), (3, "N4")]
    assert project.mapLayer(layer_id) is layer and layer.providerType() == "ogr" and _rows(layer) == renumbered, \
        "premise: Save all numbered the features from 1"
    for _recorded in range(2):
        undone = undo.undo()
        if layer.isEditable():
            assert layer.commitChanges(), layer.commitErrors()
        assert _rows(layer) == renumbered, "FiberQ Undo removed a feature it did not record"
        assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def _paste_back(layer, copy, name="paste"):
    """QGIS's Paste Features of ``copy``, whose source a Cut deleted, into ``layer``, renamed ``name``; saved."""
    assert layer.startEditing()
    paste = QgsFeature(layer.fields())
    paste.setGeometry(QgsGeometry(copy.geometry()))
    for field in layer.fields().names():
        if field != "fid" and copy.fields().indexOf(field) >= 0:
            paste[field] = copy[field]
    paste["naziv"] = name
    layer.beginEditCommand("Features pasted")
    assert layer.addFeature(paste)
    layer.endEditCommand()
    assert layer.commitChanges(), layer.commitErrors()


@pytest.mark.parametrize("storage", STORAGES)
def test_fiberq_undo_refuses_a_cable_cut_before_save_all_and_keeps_the_paste_given_its_fid(
        project, tmp_path, lay, monkeypatch, storage):
    """A cable layer holding U at fid 1, in memory or in a GeoPackage; Lay cable saves a cable C at fid 2. The user
    cuts C (copies it, deletes it and saves), so the layer's fids run from 1 without a gap again, and Save all
    layers to GeoPackage moves the layer into another GeoPackage; then the user pastes C back and saves: that
    GeoPackage hands fid 2 out again, to the paste, which holds C's FiberQ ID. A place lasts the move only at a fid
    the layer held at the move, so C's place names nothing: FiberQ Undo refuses, names the move among the causes,
    and the paste stays. The place lasted at fid 2, and FiberQ Undo removed the paste."""
    manager, undo, iface = lay
    cables = _cables(project, tmp_path, storage, [("LineString (0 50, 20 50)", "U", "u-u")])
    _street_and_poles(project)
    manager.lay_cable()
    laid = QgsFeature(cables.getFeature(_fid_named(cables, "C-new")))
    assert laid.id() == 2 and laid["fiberq_uuid"], "premise: Lay cable saved C at fid 2"
    assert cables.startEditing()
    cables.beginEditCommand("Features cut")
    assert cables.deleteFeature(laid.id())
    cables.endEditCommand()
    assert cables.commitChanges(), cables.commitErrors()
    layer_id = cables.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    assert project.mapLayer(layer_id) is cables and "saved.gpkg" in cables.source() and _rows(cables) == [(1, "U")], \
        "premise: Save all moved the layer, U at fid 1"
    _paste_back(cables, laid)
    assert _rows(cables) == [(1, "U"), (2, "paste")] and cables.getFeature(2)["fiberq_uuid"] == laid["fiberq_uuid"], \
        "premise: the GeoPackage gave the paste C's fid, and the paste holds C's ID"
    undone = undo.undo()
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(1, "U"), (2, "paste")], "FiberQ Undo removed the user's paste"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


@pytest.mark.parametrize("gone", ["deleted", "filtered"])
def test_fiberq_undo_refuses_an_add_save_all_did_not_write_and_keeps_the_feature_given_its_fid(
        project, tmp_path, monkeypatch, gone):
    """A memory layer N1 to N4 with no FiberQ ID column, so FiberQ Undo records no ID; it records the add of N4 (fid
    4). The user deletes N4 and saves, or hides it with a filter, and Save all layers to GeoPackage moves the layer,
    writing N1 to N3 at fids 1 to 3; then the user adds a feature P and saves: the GeoPackage hands fid 4 out to P.
    A place lasts the move only at a fid the layer held at the move, so N4's place names nothing: FiberQ Undo
    refuses, names the move among the causes, and P stays. The place lasted at fid 4, and FiberQ Undo removed P."""
    layer = _four(project, tmp_path, "memory")
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N4")))
    assert undo._undo_stack[-1].feature_id == 4, "premise: FiberQ Undo recorded N4 at fid 4"
    if gone == "deleted":
        assert layer.startEditing() and layer.deleteFeature(4)
        assert layer.commitChanges(), layer.commitErrors()
    else:
        assert layer.setSubsetString("\"naziv\" <> 'N4'")
    layer_id = layer.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    written = [(1, "N1"), (2, "N2"), (3, "N3")]
    assert project.mapLayer(layer_id) is layer and layer.providerType() == "ogr" and _rows(layer) == written, \
        "premise: Save all wrote N1 to N3 at fids 1 to 3"
    assert layer.startEditing()
    added = QgsFeature(layer.fields())
    added.setGeometry(QgsGeometry.fromWkt("LineString (0 90, 20 90)"))
    added["naziv"] = "P"
    layer.beginEditCommand("Feature added")
    assert layer.addFeature(added)
    layer.endEditCommand()
    assert layer.commitChanges(), layer.commitErrors()
    assert _rows(layer) == written + [(4, "P")], "premise: the GeoPackage gave P fid 4"
    undone = undo.undo()
    if layer.isEditable():
        assert layer.commitChanges(), layer.commitErrors()
    assert _rows(layer) == written + [(4, "P")], "FiberQ Undo removed the user's feature"
    assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]


def _with_fid_column(project, values):
    """A memory layer Cables of N1, N2, N3 (fids 1 to 3) with no FiberQ ID column and a column named fid holding
    ``values``, as features copied out of a GeoPackage table can carry it; None leaves it empty, as a feature added
    since does."""
    layer = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string&field=fid:integer", "Cables", "memory")
    features = []
    for number, value in enumerate(values):
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromWkt("LineString (0 %d, 20 %d)" % (10 * number, 10 * number)))
        feature["naziv"] = "N%d" % (number + 1)
        if value is not None:
            feature["fid"] = value
        features.append(feature)
    assert layer.dataProvider().addFeatures(features)[0]
    project.addMapLayer(layer)
    return layer


@pytest.mark.parametrize("values", [(1, 3, 2), (1, 2, 3)], ids=["other_fids", "its_own_fids"])
def test_fiberq_undo_after_save_all_wrote_a_layer_whose_column_named_fid_the_geopackage_took_for_the_fids(
        project, tmp_path, monkeypatch, values):
    """A memory layer N1 to N3 (fids 1 to 3) with no FiberQ ID column and a column named fid holding 1, 3 and 2, or 1,
    2 and 3; FiberQ Undo records the add of N2. Save all layers to GeoPackage writes the layer, and the GeoPackage
    takes that column for the fids. Where it holds other values than the features' own fids, N2 goes to fid 3 and N3
    to fid 2, so the move did not keep the fids, though they still run from 1 to 3: N2's place names nothing, and
    FiberQ Undo refuses, names the move among the causes, and removes nothing. Where each feature holds its own fid
    there, the move kept the fids, and FiberQ Undo removes N2. The place lasted at fid 2 in both, where the
    GeoPackage put N3 in the first, and FiberQ Undo removed N3."""
    layer = _with_fid_column(project, values)
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    undo.record_add(layer, layer.getFeature(_fid_named(layer, "N2")))
    assert undo._undo_stack[-1].feature_id == 2, "premise: FiberQ Undo recorded N2 at fid 2"
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    if layer.providerType() == "memory":
        pytest.skip("GDAL here does not take a column named fid for the fids (UNIQUE constraint failed), so Save all "
                    "does not move the layer")
    written = sorted((value, "N%d" % (number + 1)) for number, value in enumerate(values))
    assert _rows(layer) == written, "premise: the GeoPackage took the column named fid for the fids"
    undone = undo.undo()
    if layer.isEditable():
        assert layer.commitChanges(), layer.commitErrors()
    if values == (1, 3, 2):
        assert _rows(layer) == written, "FiberQ Undo removed a feature it did not record"
        assert undone is False and _MOVED in iface.bar.messages[-1], iface.bar.messages[-1:]
    else:
        assert undone is True, "FiberQ Undo refused N2 in the layer Save all moved: %r" % iface.bar.messages[-1:]
        assert _rows(layer) == [(1, "N1"), (3, "N3")]


@pytest.mark.parametrize("values, mine", [((1, 2, None), "N3"), ((None, None, None), "N2"), ((1, 2, NULL), "N3")],
                         ids=["empty_at_the_add", "empty_everywhere", "null_as_read_from_a_geopackage"])
def test_fiberq_undo_removes_its_add_after_save_all_wrote_a_layer_whose_column_named_fid_is_empty_there(
        project, tmp_path, monkeypatch, values, mine):
    """A memory layer N1 to N3 (fids 1 to 3) with no FiberQ ID column and a column named fid that holds 1 and 2 and is
    empty at N3, whose add FiberQ Undo records, as features copied out of a GeoPackage table hold their fids there and
    a feature added since holds none; or that is empty in every feature, FiberQ Undo recording the add of N2. Save
    all layers to GeoPackage writes the layer, and the GeoPackage takes that column for the fids and gives a feature
    with none the next fid, its own here: the move kept the fids, and FiberQ Undo removes its add and nothing else.
    With an empty value counted as other than the feature's own fid, the move counted as one that did not keep the
    fids, and FiberQ Undo refused its add. QGIS 3 reads an empty value out of a GeoPackage as NULL, a null QVariant
    and not None (null_as_read_from_a_geopackage); QGIS 4 reads it as None."""
    layer = _with_fid_column(project, values)
    iface = _Iface()
    undo = FiberQUndoManager(iface)
    recorded = _fid_named(layer, mine)
    undo.record_add(layer, layer.getFeature(recorded))
    assert undo._undo_stack[-1].feature_id == recorded == int(mine[1:]), "premise: FiberQ Undo recorded %s" % mine
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    if layer.providerType() == "memory":
        pytest.skip("GDAL here does not take a column named fid for the fids (UNIQUE constraint failed), so Save all "
                    "does not move the layer")
    written = [(1, "N1"), (2, "N2"), (3, "N3")]
    assert _rows(layer) == written, "premise: the GeoPackage gave each feature its own fid"
    undone = undo.undo()
    if layer.isEditable():
        assert layer.commitChanges(), layer.commitErrors()
    assert undone is True, "FiberQ Undo refused its add in the layer Save all moved: %r" % iface.bar.messages[-1:]
    assert _rows(layer) == [row for row in written if row[1] != mine], "FiberQ Undo removed a feature it did not record"


@pytest.mark.parametrize("column", ["no_fid_column", "fid_column"])
@pytest.mark.parametrize("named", ["named", "not_named"])
def test_save_all_reads_a_layer_s_fids_only_where_fiberq_undo_names_it(project, tmp_path, monkeypatch, named,
                                                                       column):
    """A memory layer N1 to N3, with no column named fid or with one holding its fids, that an operation of FiberQ
    Undo names (it recorded the add of N2 there) or that none names (it recorded an add in another layer). Save all
    layers to GeoPackage reads the layer's fids, before its move and after it, and tells FiberQ Undo of the move,
    only for a layer an operation names, and reads the features' column named fid, once, only for such a layer that
    has one: a layer no operation names pays no read. Save all read every layer's fids twice and told FiberQ Undo of
    every move, and read no column named fid."""
    if column == "fid_column":
        layer = _with_fid_column(project, (1, 2, 3))
    else:
        layer = _four(project, tmp_path, "memory")
        assert layer.startEditing() and layer.deleteFeature(4) and layer.commitChanges(), layer.commitErrors()
    other = _cables(project, tmp_path, "memory", [("LineString (0 50, 20 50)", "O", "u-o")])
    undo = FiberQUndoManager(_Iface())
    if named == "named":
        undo.record_add(layer, layer.getFeature(_fid_named(layer, "N2")))
    else:
        undo.record_add(other, next(other.getFeatures()))
    reads, told = [], []

    def spy(name):
        real = getattr(layer, name)

        def read(*args):
            reads.append(name)
            return real(*args)
        return read
    for name in ("allFeatureIds", "getFeatures"):
        setattr(layer, name, spy(name))
    tell = undo.moved_into_geopackage

    def moved_into_geopackage(layer_id, *args):
        told.append(layer_id)
        return tell(layer_id, *args)
    undo.moved_into_geopackage = moved_into_geopackage
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    during = list(reads)
    if layer.providerType() == "memory":
        pytest.skip("GDAL here does not take a column named fid for the fids (UNIQUE constraint failed), so Save all "
                    "does not move the layer")
    assert _rows(layer) == [(1, "N1"), (2, "N2"), (3, "N3")], "premise: Save all moved the layer, fids kept"
    if named == "not_named":
        assert during == [] and layer.id() not in told, "Save all read a layer FiberQ Undo does not name: %r" % during
    else:
        fids = ["allFeatureIds", "getFeatures", "allFeatureIds"] if column == "fid_column" else ["allFeatureIds"] * 2
        assert during == fids and told.count(layer.id()) == 1, "Save all read %r and told %r" % (during, told)
        assert undo.undo() is True, "FiberQ Undo refused N2 in the layer Save all moved"
        assert _rows(layer) == [(1, "N1"), (3, "N3")]


def test_fiberq_undo_follows_its_cables_into_the_geopackage_save_all_moved_a_geopackage_table_with_a_gap_to(
        project, tmp_path, lay, monkeypatch):
    """A cable layer in a GeoPackage holding U1 and U2 (fids 1, 2); the user deletes U1 and saves, which leaves a gap,
    and Lay cable saves cables C1 and C2 at fids 3 and 4. Save all layers to GeoPackage writes the layer into
    another GeoPackage, which takes the table's fids, gap and all, and points the layer there, each cable at its fid
    with its FiberQ ID and its shape: the layer reads the fids it read before the move, so the move kept them.
    FiberQ Undo removes C2 in the session, and C1 once the project was read again. A GeoPackage table with a gap was
    held to fids running from 1, so the move counted as not keeping them, and FiberQ Undo refused both cables."""
    manager, undo, iface = lay
    cables = _cables(project, tmp_path, "gpkg", [("LineString (0 50, 20 50)", "U1", "u-1"),
                                                 ("LineString (0 60, 20 60)", "U2", "u-2")])
    _street_and_poles(project)
    assert cables.startEditing() and cables.deleteFeature(_fid_named(cables, "U1"))
    assert cables.commitChanges(), cables.commitErrors()
    manager.lay_cable()
    manager.lay_cable()

    def laid(layer):
        return {f.id(): (f["fiberq_uuid"], f.geometry().asWkt()) for f in layer.getFeatures() if f["naziv"] == "C-new"}
    before = laid(cables)
    assert sorted(before) == [3, 4], "premise: Lay cable saved two cables after a gap, at fids 3 and 4"
    layer_id = cables.id()
    _save_all(undo, tmp_path / "saved.gpkg", monkeypatch)
    assert project.mapLayer(layer_id) is cables and "saved.gpkg" in cables.source(), \
        "premise: Save all pointed the layer at the other GeoPackage"
    assert laid(cables) == before and sorted(f.id() for f in cables.getFeatures()) == [2, 3, 4], \
        "premise: each cable is at its fid, with its FiberQ ID and its shape, after the gap"
    assert undo.undo() is True, "FiberQ Undo refused C2 in the layer Save all moved: %r" % iface.bar.messages[-1:]
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert sorted(f.id() for f in cables.getFeatures()) == [2, 3]
    path = str(tmp_path / "network.qgs")
    assert project.write(path)
    assert project.read(path)
    again = project.mapLayer(layer_id)
    assert again is not None and again.providerType() == "ogr", "premise: the cable layer read again"
    assert undo.undo() is True, "FiberQ Undo refused C1 in the layer read again: %r" % iface.bar.messages[-1:]
    if again.isEditable():
        assert again.commitChanges(), again.commitErrors()
    assert _rows(again) == [(2, "U2")]


def test_fiberq_undo_names_a_layer_by_any_place_an_operation_holds_there(project, tmp_path):
    """FiberQ Undo names a layer when an operation on either of its lists holds a place there: the place it names
    now, an earlier place FiberQ moved its feature from (Change element type), or a place where FiberQ Redo re-added
    it. Save all layers to GeoPackage reads the fids of such a layer, and tells FiberQ Undo of its move; no other.
    The question did not exist: Save all read and told every layer."""
    layers = {name: _cables(project, tmp_path, "memory", [("LineString (0 50, 20 50)", name, "u-" + name)])
              for name in ("A", "B", "C", "D", "E")}
    for name, layer in layers.items():
        layer.setName(name)
    undo = FiberQUndoManager(_Iface())
    undo.record_add(layers["A"], next(layers["A"].getFeatures()))
    moved = undo._undo_stack[-1]
    undo.follow(layers["A"].id(), 1, layers["B"], 1, uuid="u-A")
    assert (moved.layer_id, [place[0] for place in moved.earlier]) == (layers["B"].id(), [layers["A"].id()]), \
        "premise: the operation names B and holds A as an earlier place"
    undo.record_add(layers["D"], next(layers["D"].getFeatures()))
    readd = undo._undo_stack[-1]
    readd.readds.append((layers["C"].id(), "C", -3, None))
    assert undo.undo() is True and list(undo._redo_stack) == [readd], \
        "premise: the second operation is on the redo list"
    assert [undo.names(layers[name].id()) for name in "ABCDE"] == [True, True, True, True, False]


# ---------------------------------------------------------------------------
# a cable Cut infrastructure has cut in two since
# ---------------------------------------------------------------------------

@pytest.fixture
def cut(qgis_canvas, lay):
    """Cut infrastructure as the plugin starts it, with ``lay``'s FiberQ Undo: ``cut(layer, fid, x)`` cuts the
    feature ``fid`` of ``layer`` at (x, 0), as a click there does. The canvas draws nothing meanwhile: a draw of a
    GeoPackage a test has just written can leave the test's own connection unable to read it
    (tests/test_infrastructure_cut.py)."""
    import types

    from fiberq.addons.infrastructure_cut import InfrastructureCutTool

    _manager, undo, iface = lay

    class CutIface:
        def mapCanvas(self):
            return qgis_canvas

        def messageBar(self):
            return iface.bar

        def activeLayer(self):
            return None

    tool = InfrastructureCutTool(CutIface(), types.SimpleNamespace(undo_manager=undo))

    def cut_at(layer, fid, x):
        return tool._split_feature_at_point(layer, layer.getFeature(fid), QgsPointXY(x, 0))

    qgis_canvas.setRenderFlag(False)
    try:
        yield cut_at
    finally:
        qgis_canvas.setRenderFlag(True)


def _cut_says(layer):
    """What FiberQ Undo says of a feature of ``layer`` that Cut infrastructure has cut in two since."""
    return ("Cut infrastructure has cut the feature FiberQ recorded in %s in two since, so nothing was removed: take"
            " the cut back with QGIS's Undo before you save, or delete both parts yourself" % layer.name())


@pytest.mark.parametrize("storage, when", [
    ("memory", "before the save"), ("gpkg", "before the save"), ("memory", "after the save"),
    ("gpkg", "after the save"), ("gpkg", "after Project > Close and Project > Open")])
def test_fiberq_undo_of_a_cable_cut_in_two_since_removes_nothing_and_says_so(
        project, tmp_path, lay, cut, storage, when):
    """Lay cable saves C (fid 2) beside a saved cable along the same street; Cut infrastructure cuts C 12 m along
    its 20: the 12 m part keeps C's fid and FiberQ ID, and the 8 m part is a new feature with an ID of its own.
    FiberQ Undo of Lay cable, before the cut is saved, after the save, or after the project was closed and opened
    again, removes nothing and says that Cut infrastructure has cut the feature in two since. The operation stays on
    the list while the cut can still be taken back with QGIS's Undo, and goes once it is saved. Cut infrastructure
    deleted C and added two new features, and FiberQ Undo said it could not tell which feature it recorded."""
    manager, undo, iface = lay
    cables = _cables(project, tmp_path, storage, [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    manager.lay_cable()
    assert cut(cables, _fid_named(cables, "C-new"), 12.0), iface.bar.messages[-1:]
    if when != "before the save":
        assert cables.commitChanges(), cables.commitErrors()
    parts = _rows(cables)
    assert len(parts) == 3, "premise: the cut left the saved cable and two parts of C"
    if when == "after Project > Close and Project > Open":
        layer_id = cables.id()
        path = str(tmp_path / "network.qgs")
        assert project.write(path)
        project.clear()
        assert project.read(path)
        cables = project.mapLayer(layer_id)
        assert cables is not None and _rows(cables) == parts, "premise: the project opened again holds both parts"
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable it laid"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == parts
    assert len(undo._undo_stack) == (1 if when == "before the save" else 0)
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(1, "C-saved"), (2, "C-new"), (3, "C-new")]


@pytest.mark.parametrize("taken_back", ["QGIS's Undo", "a discard"])
def test_fiberq_undo_removes_the_whole_cable_once_its_cut_is_taken_back(project, tmp_path, lay, cut, taken_back):
    """Lay cable saves C; Cut infrastructure cuts it, and FiberQ Undo refuses and keeps the operation on its list,
    the cut being unsaved. QGIS's Undo takes the cut back, or the user discards the session holding it: C is whole
    again, under its fid and FiberQ ID, and FiberQ Undo removes it and nothing else."""
    manager, undo, iface = lay
    cables = _cables(project, tmp_path, "gpkg", [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    manager.lay_cable()
    laid = QgsFeature(cables.getFeature(_fid_named(cables, "C-new")))
    assert cut(cables, laid.id(), 12.0), iface.bar.messages[-1:]
    assert undo.undo() is False and len(undo._undo_stack) == 1, "premise: FiberQ Undo waits while the cut stands"
    if taken_back == "QGIS's Undo":
        cables.undoStack().undo()
    else:
        assert cables.rollBack()
    whole = cables.getFeature(laid.id())
    assert _rows(cables) == [(1, "C-saved"), (laid.id(), "C-new")], "premise: the cut was taken back"
    assert (whole.geometry().asWkt(), whole["fiberq_uuid"]) == (laid.geometry().asWkt(), laid["fiberq_uuid"]), \
        "premise: C is whole again"
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from"
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(1, "C-saved")]


def test_fiberq_undo_and_redo_after_a_saved_cut_leave_both_parts(project, tmp_path, lay, cut):
    """Lay cable saves C; Cut infrastructure cuts it, and the user saves. FiberQ Undo removes nothing, says that
    Cut infrastructure has cut the feature in two since, and drops the operation, since nothing left to take back
    can make C whole again; FiberQ Redo then has nothing to redo. Both parts stay, each with a FiberQ ID of its own.
    FiberQ Undo said it could not tell which feature it recorded."""
    manager, undo, iface = lay
    cables = _cables(project, tmp_path, "gpkg", [(STREET, "C-saved", "u-saved")])
    _street_and_poles(project)
    manager.lay_cable()
    assert cut(cables, _fid_named(cables, "C-new"), 12.0), iface.bar.messages[-1:]
    assert cables.commitChanges(), cables.commitErrors()
    parts = _rows(cables)
    assert undo.undo() is False
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert undo.redo() is False and iface.bar.messages[-1] == "Nothing to redo."
    assert _rows(cables) == parts and not undo._undo_stack and not undo._redo_stack
    ids = [feature["fiberq_uuid"] for feature in cables.getFeatures() if feature["naziv"] == "C-new"]
    assert len(ids) == 2 and len(set(ids)) == 2 and all(ids), ids


#: The cable layer with no FiberQ ID column, in memory.
NO_ID_URI = CABLE_URI.replace("&field=fiberq_uuid:string", "")


def _added_with_no_id(project, tmp_path, undo, storage="shapefile"):
    """A cable layer with no ``fiberq_uuid`` column, a shapefile, a memory layer or a GeoPackage table
    (``storage``), holding the saved cable C-saved and the cable C, which a placement tool adds and saves there and
    FiberQ Undo records (``add_and_save``, ``record_add``): (layer, C as saved). Lay cable stops on a shapefile: a
    DBF keeps ten characters of a column's name, and it writes ``broj_cevcica``."""
    if storage == "shapefile":
        cables = _cables(project, tmp_path, "shapefile", [(STREET, "C-saved", "u-saved")])
    else:
        cables = QgsVectorLayer(NO_ID_URI, "Kablovi_podzemni", "memory")
        saved = QgsFeature(cables.fields())
        saved.setGeometry(QgsGeometry.fromWkt(STREET))
        saved["naziv"] = "C-saved"
        assert cables.dataProvider().addFeatures([saved])[0]
        if storage == "gpkg":
            path = str(tmp_path / "cables.gpkg")
            options = QgsVectorFileWriter.SaveVectorOptions()
            options.driverName, options.layerName = "GPKG", "Kablovi_podzemni"
            written = QgsVectorFileWriter.writeAsVectorFormatV3(cables, path, QgsCoordinateTransformContext(),
                                                                options)
            assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
            cables = QgsVectorLayer(f"{path}|layername=Kablovi_podzemni", "Kablovi_podzemni", "ogr")
            assert cables.isValid()
        project.addMapLayer(cables)
    assert cables.fields().indexOf("fiberq_uuid") < 0, "premise: the layer has no FiberQ ID column"
    new = QgsFeature(cables.fields())
    new.setGeometry(QgsGeometry.fromWkt(STREET))
    new["naziv"] = "C-new"
    errors = OperationErrors("test", None)
    assert add_and_save(cables, [new], errors), errors.message()
    undo.record_add(cables, new)
    assert "fiberq_uuid" not in undo._undo_stack[-1].attributes, "premise: FiberQ Undo recorded no FiberQ ID"
    return cables, QgsFeature(cables.getFeature(new.id()))


@pytest.mark.parametrize("taken_back", ["QGIS's Undo", "a discard"])
def test_fiberq_undo_removes_the_whole_cable_once_its_cut_is_taken_back_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, taken_back):
    """On a shapefile with no FiberQ ID column the part Cut infrastructure adds has no FiberQ ID to look for. C is
    added and recorded; Cut infrastructure cuts it, and FiberQ Undo refuses and keeps the operation, the cut being
    unsaved. QGIS's Undo takes the cut back, or the user discards the session holding it: C is whole again under its
    fid, and FiberQ Undo removes it and nothing else. FiberQ Undo refused again and dropped the operation: a cut
    whose new part had no ID stood as long as the layer was in the project."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo)
    saved = _fid_named(cables, "C-saved")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    assert len(_rows(cables)) == 3, "premise: the cut left the saved cable and two parts of C"
    assert undo.undo() is False and len(undo._undo_stack) == 1, "premise: FiberQ Undo waits while the cut stands"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    if taken_back == "QGIS's Undo":
        cables.undoStack().undo()
    else:
        assert cables.rollBack()
    whole = cables.getFeature(added.id())
    assert _rows(cables) == sorted([(saved, "C-saved"), (added.id(), "C-new")]), "premise: the cut was taken back"
    assert whole.geometry().asWkt() == added.geometry().asWkt(), "premise: C is whole again"
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from: %s" % (
        iface.bar.messages[-1:],)
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(saved, "C-saved")]


def test_fiberq_undo_after_a_saved_cut_on_a_layer_with_no_id_column_leaves_both_parts(project, tmp_path, lay, cut):
    """The same shapefile; C is cut and the user saves. FiberQ Undo removes nothing, says that Cut infrastructure has
    cut the feature in two since, and drops the operation: the feature at C's fid is only the longer part."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo)
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    assert cables.commitChanges(), cables.commitErrors()
    parts = _rows(cables)
    assert len(parts) == 3, "premise: the cut left the saved cable and two parts of C"
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == parts and not undo._undo_stack and not undo._redo_stack


#: The two layers with no FiberQ ID column the next tests cut on.
NO_ID_STORAGES = ["shapefile", "memory"]


def _added_part(layer, fid):
    """The part of C that one cut of the feature ``fid`` added."""
    parts = [QgsFeature(feature) for feature in layer.getFeatures()
             if feature["naziv"] == "C-new" and feature.id() != fid]
    assert len(parts) == 1, "premise: one cut left one other part of C"
    return parts[0]


def _move_vertex(layer, fid, dy):
    """The Vertex tool moves the second vertex of the feature ``fid`` of ``layer`` by ``dy``, in an edit command."""
    shape = QgsGeometry(layer.getFeature(fid).geometry())
    vertex = shape.vertexAt(1)
    assert shape.moveVertex(vertex.x(), vertex.y() + dy, 1)
    layer.beginEditCommand("Vertex moved")
    assert layer.changeGeometry(fid, shape)
    layer.endEditCommand()


def _cut_and_paste(layer, part, into):
    """QGIS's Cut Features of ``part`` from ``layer``, then Paste Features into the layer ``into``: the copy."""
    layer.beginEditCommand("Features cut")
    assert layer.deleteFeature(part.id())
    layer.endEditCommand()
    copy = QgsFeature(into.fields())
    copy.setGeometry(QgsGeometry(part.geometry()))
    copy["naziv"] = part["naziv"]
    assert into.isEditable() or into.startEditing()
    into.beginEditCommand("Features pasted")
    assert into.addFeature(copy)
    into.endEditCommand()
    return copy


@pytest.mark.parametrize("taken_back", ["QGIS's Undo", "a discard"])
@pytest.mark.parametrize("cuts", [2, 3])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_removes_the_whole_cable_once_every_cut_of_it_is_taken_back_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, storage, cuts, taken_back):
    """C is added and recorded on a layer with no FiberQ ID column, a shapefile or a memory layer, and Cut
    infrastructure cuts it two or three times, each time the part that kept C's fid. QGIS's Undo, once per cut, or
    a discard takes every cut back: C is whole again under its fid, and FiberQ Undo removes it and nothing else.
    FiberQ Undo refused and dropped the operation: each cut was looked at alone, against the shape from before it,
    and C had the shape from before the first."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved = _fid_named(cables, "C-saved")
    for x in (12.0, 7.0, 3.0)[:cuts]:
        assert cut(cables, added.id(), x), iface.bar.messages[-1:]
    assert len(_rows(cables)) == cuts + 2, "premise: the cuts left the saved cable and the parts of C"
    if taken_back == "a discard":
        assert cables.rollBack()
    else:
        for _ in range(cuts):
            cables.undoStack().undo()
    assert _rows(cables) == sorted([(saved, "C-saved"), (added.id(), "C-new")]), "premise: the cuts were taken back"
    assert cables.getFeature(added.id()).geometry().asWkt() == added.geometry().asWkt(), "premise: C is whole again"
    assert undo.undo() is True, "FiberQ Undo refused the cable its cuts were taken back from: %s" % (
        iface.bar.messages[-1:],)
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(saved, "C-saved")]


@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_refuses_while_the_first_of_two_cuts_stands_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, storage):
    """C is cut twice on a layer with no FiberQ ID column, and QGIS's Undo takes the second cut back only: the first
    still stands, so FiberQ Undo removes nothing, says that Cut infrastructure has cut the feature in two since, and
    keeps the operation for a later try."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    assert cut(cables, added.id(), 12.0) and cut(cables, added.id(), 7.0), iface.bar.messages[-1:]
    cables.undoStack().undo()
    parts = _rows(cables)
    assert len(parts) == 3, "premise: the saved cable and the two parts of the first cut"
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == parts and len(undo._undo_stack) == 1


@pytest.mark.parametrize("saved_edit", [False, True], ids=["unsaved", "saved"])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_removes_the_whole_cable_whose_cut_was_taken_back_before_a_shape_edit_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, storage, saved_edit):
    """C is cut on a layer with no FiberQ ID column, QGIS's Undo takes the cut back, and the user then moves a vertex
    of C, and saves or not: the cut is gone with its edit command, so FiberQ Undo removes C, the moved vertex
    included, and nothing else. FiberQ Undo refused, as C no longer had the shape from before the cut."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved = _fid_named(cables, "C-saved")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    cables.undoStack().undo()
    _move_vertex(cables, added.id(), 3.0)
    if saved_edit:
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == sorted([(saved, "C-saved"), (added.id(), "C-new")]), "premise: one C, a vertex moved"
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from: %s" % (
        iface.bar.messages[-1:],)
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(saved, "C-saved")]


@pytest.mark.parametrize("saved", [False, True], ids=["unsaved", "saved"])
@pytest.mark.parametrize("edited", ["as pasted", "the pasted part edited", "both parts edited"])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_refuses_a_cut_whose_new_part_was_cut_and_pasted_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, storage, edited, saved):
    """C is cut on a layer with no FiberQ ID column; the user moves the part the Cut added with QGIS's Cut Features
    and Paste Features, moves a vertex of the pasted part and of the part that kept C's fid or not, and saves or
    not. The Cut's edit command still stands, so FiberQ Undo removes nothing (the part at C's fid is only the longer
    part of C) and says that Cut infrastructure has cut the feature in two since."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    pasted = _cut_and_paste(cables, _added_part(cables, added.id()), cables)
    if edited != "as pasted":
        _move_vertex(cables, pasted.id(), 2.0)
    if edited == "both parts edited":
        _move_vertex(cables, added.id(), 3.0)
    if saved:
        assert cables.commitChanges(), cables.commitErrors()
    parts = _rows(cables)
    assert len(parts) == 3, "premise: the saved cable and two parts of C"
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == parts


@pytest.mark.parametrize("asked", [False, True], ids=["FiberQ Undo after the save", "FiberQ Undo before it too"])
@pytest.mark.parametrize("gone", ["deleted", "moved to another layer"])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_refuses_a_cut_saved_without_the_part_it_added_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, storage, gone, asked):
    """C is cut on a layer with no FiberQ ID column; the user deletes the part the Cut added, or moves it with Cut
    Features and Paste Features into another line layer, presses FiberQ Undo or not, and saves the cable layer.
    That save stores the cut with no part added, and FiberQ Undo still removes nothing and says that Cut
    infrastructure has cut the feature in two since: the feature at C's fid is only the longer part of C."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    part = _added_part(cables, added.id())
    if gone == "deleted":
        cables.beginEditCommand("Features deleted")
        assert cables.deleteFeature(part.id())
        cables.endEditCommand()
    else:
        other = QgsVectorLayer("LineString?crs=EPSG:3857&field=naziv:string", "Other lines", "memory")
        project.addMapLayer(other)
        _cut_and_paste(cables, part, other)
    if asked:
        assert undo.undo() is False and len(undo._undo_stack) == 1, "premise: FiberQ Undo waits while the cut stands"
    assert cables.commitChanges(), cables.commitErrors()
    kept = _rows(cables)
    assert len(kept) == 2 and cables.getFeature(added.id()).geometry().length() == pytest.approx(12.0), \
        "premise: the saved cable and C's 12 m part"
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == kept


@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_refuses_a_cut_qgis_redid_and_removes_the_cable_once_it_is_undone_again(
        project, tmp_path, lay, cut, storage):
    """C is cut on a layer with no FiberQ ID column; QGIS's Undo takes the cut back and QGIS's Redo makes it again:
    FiberQ Undo removes nothing, says that Cut infrastructure has cut the feature in two since, and keeps the
    operation. QGIS's Undo takes the cut back once more, and FiberQ Undo then removes the whole of C."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved = _fid_named(cables, "C-saved")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    cables.undoStack().undo()
    cables.undoStack().redo()
    parts = _rows(cables)
    assert len(parts) == 3, "premise: the redo made the cut again"
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == parts and len(undo._undo_stack) == 1
    cables.undoStack().undo()
    assert undo.undo() is True, iface.bar.messages[-1:]
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert _rows(cables) == [(saved, "C-saved")]


def _cut_commands(undo):
    """The edit command each cut noted on FiberQ Undo's operations keeps, as (address, text)."""
    return [shape.command for op in undo._ops() for _layer_id, _new_uuid, shape in op.cuts]


def _top(layer):
    """The edit command on top of ``layer``'s undo stack, the one applied last, as (address, text)."""
    from qgis.PyQt import sip
    stack = layer.undoStack()
    command = stack.command(stack.index() - 1)
    return sip.unwrapinstance(command), command.text()


def _commands(layer):
    """Every edit command on ``layer``'s undo stack, as (address, text)."""
    from qgis.PyQt import sip
    stack = layer.undoStack()
    return [(sip.unwrapinstance(stack.command(i)), stack.command(i).text()) for i in range(stack.count())]


class _SameAddress:
    """``sip`` as FiberQ Undo reads edit commands through it, except that the command at the address ``later``
    reads as being at ``old``: QGIS made it where a command it dropped was, as its allocator may."""

    def __init__(self, later, old):
        from qgis.PyQt import sip
        self._sip, self._later, self._old = sip, later, old

    def unwrapinstance(self, obj):
        address = self._sip.unwrapinstance(obj)
        return self._old if address == self._later else address

    def __getattr__(self, name):
        return getattr(self._sip, name)


def _edit_attribute(layer, fid):
    """The attribute table changes the ``tip`` of the feature ``fid`` of ``layer``, in an edit command."""
    layer.beginEditCommand("Attribute changed")
    assert layer.changeAttributeValue(fid, layer.fields().indexOf("tip"), "edited")
    layer.endEditCommand()


@pytest.mark.parametrize("dropped_by", ["an attribute edit", "a vertex moved", "Save Layer Edits", "a discard"])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_a_cut_taken_back_on_a_layer_with_no_id_column_keeps_no_command_once_qgis_dropped_its_own(
        project, tmp_path, lay, cut, storage, dropped_by):
    """C is cut on a layer with no FiberQ ID column and QGIS's Undo takes the cut back; an edit of C-saved, a save or
    a discard then drops the Cut's edit command from QGIS's undo list. The note of the cut keeps the command (0, ''),
    which no command has, from then on. It kept the address the dropped command had, where QGIS can make a later
    command."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved = _fid_named(cables, "C-saved")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    command = _top(cables)
    assert _cut_commands(undo) == [command], "premise: the note keeps the Cut's own edit command"
    cables.undoStack().undo()
    assert _cut_commands(undo) == [command], "QGIS's Undo alone dropped the command"
    if dropped_by == "an attribute edit":
        _edit_attribute(cables, saved)
    elif dropped_by == "a vertex moved":
        _move_vertex(cables, saved, 1.0)
    elif dropped_by == "Save Layer Edits":
        assert cables.commitChanges(), cables.commitErrors()
    else:
        assert cables.rollBack()
    assert command not in _commands(cables), "premise: QGIS dropped the Cut's edit command"
    assert _cut_commands(undo) == [(0, "")]


@pytest.mark.parametrize("saved", [False, True], ids=["unsaved", "saved"])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_removes_the_whole_cable_when_qgis_makes_a_later_cut_where_the_dropped_one_was(
        project, tmp_path, lay, cut, monkeypatch, storage, saved):
    """C is cut on a layer with no FiberQ ID column, QGIS's Undo takes the cut back, and an attribute edit of C-saved
    drops the Cut's edit command from QGIS's undo list. Cut infrastructure then cuts C-saved, and QGIS makes the edit
    command of that cut, with the same text, at the address the dropped command had (forced here, as QGIS's
    allocator may do it); the user saves, or not. FiberQ Undo removes the whole of C and nothing else. FiberQ Undo
    refused, saying that Cut infrastructure had cut C in two since, as the later command read as the dropped one,
    and once the save had stored that cut it dropped the operation."""
    import fiberq.core.undo_manager as undo_manager
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved_fid = _fid_named(cables, "C-saved")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    dropped = _top(cables)
    cables.undoStack().undo()
    _edit_attribute(cables, saved_fid)
    assert dropped not in _commands(cables), "premise: QGIS dropped the Cut's edit command"
    assert cut(cables, saved_fid, 5.0), iface.bar.messages[-1:]
    later = _top(cables)
    assert later[1] == dropped[1], "premise: the later cut's command has the same text"
    monkeypatch.setattr(undo_manager, "sip", _SameAddress(later[0], dropped[0]))
    if saved:
        assert cables.commitChanges(), cables.commitErrors()
    assert sorted(name for _fid, name in _rows(cables)) == ["C-new", "C-saved", "C-saved"], (
        "premise: C is whole, and C-saved in two parts")
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from: %s" % (
        iface.bar.messages[-1:],)
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert sorted(name for _fid, name in _rows(cables)) == ["C-saved", "C-saved"]


class _NewAt:
    """``sip`` as FiberQ Undo reads edit commands through it, except that each command made from now on, at an
    address not among ``seen``, with the text ``text``, reads as being at ``old``: QGIS made it where a command it
    dropped was, as its allocator may."""

    def __init__(self, seen, old, text):
        from qgis.PyQt import sip
        self._sip, self._seen, self._old, self._text = sip, set(seen), old, text

    def unwrapinstance(self, obj):
        address = self._sip.unwrapinstance(obj)
        return self._old if address not in self._seen and obj.text() == self._text else address

    def __getattr__(self, name):
        return getattr(self._sip, name)


#: Where FiberQ Redo puts C back: before the later cut of C-saved or after it; or C, removed by FiberQ Undo in the
#: user's session and brought back by QGIS's Undo, is cut there, the cut taken back, and FiberQ Redo adds C again.
OWN_EDITS = ["FiberQ Redo, then the later cut", "the later cut, then FiberQ Redo", "C cut after FiberQ Undo"]


@pytest.mark.parametrize("order", OWN_EDITS)
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_removes_the_whole_cable_when_its_own_edit_dropped_the_cut_and_qgis_makes_a_later_cut_there(
        project, tmp_path, lay, cut, monkeypatch, storage, order):
    """C is cut on a layer with no FiberQ ID column and QGIS's Undo takes the cut back. FiberQ Undo removes C, and
    its own delete drops the Cut's edit command from QGIS's undo list; or FiberQ Redo adds C again, and its own add
    drops it. Cut infrastructure then cuts C-saved, and QGIS makes the edit command of that cut, with the same
    text, at the address the dropped command had (forced here, as QGIS's allocator may do it). FiberQ Undo removes
    the C FiberQ added last, whole, and nothing else. FiberQ Undo refused, saying that Cut infrastructure had cut C
    in two since: the operation was off both of FiberQ Undo's lists while its own edit dropped the command, so the
    note of the cut kept the address, and the later command read as the dropped one."""
    import fiberq.core.undo_manager as undo_manager
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved_fid = _fid_named(cables, "C-saved")
    redone = order == "C cut after FiberQ Undo"
    if redone:
        assert cables.startEditing()
        assert undo.undo() is True, "premise: FiberQ Undo removes C in the user's session"
        cables.undoStack().undo()
        assert _fid_named(cables, "C-new") == added.id(), "premise: QGIS's Undo brought C back"
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    dropped = _top(cables)
    cables.undoStack().undo()
    if redone:
        assert undo.redo() is True, "premise: FiberQ Redo adds C again"
    else:
        assert undo.undo() is True, "premise: FiberQ Undo removes C once its cut is taken back"
    assert dropped not in _commands(cables), "premise: FiberQ's own edit dropped the Cut's edit command"
    if order == "FiberQ Redo, then the later cut":
        assert undo.redo() is True
    monkeypatch.setattr(undo_manager, "sip", _NewAt([address for address, _text in _commands(cables)], *dropped))
    assert cut(cables, saved_fid, 5.0), iface.bar.messages[-1:]
    if order == "the later cut, then FiberQ Redo":
        assert undo.redo() is True
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from: %s" % (
        iface.bar.messages[-1:],)
    if cables.isEditable():
        assert cables.commitChanges(), cables.commitErrors()
    assert sorted(name for _fid, name in _rows(cables)) == (["C-new"] if redone else []) + ["C-saved", "C-saved"]


def _refuse_deletes(layer, refuse):
    """Make the GeoPackage table of ``layer`` refuse every delete (``refuse``) or accept deletes again."""
    path, _, table = layer.source().partition("|layername=")
    with contextlib.closing(sqlite3.connect(path)) as db:
        if refuse:
            db.execute('CREATE TRIGGER refuse_delete BEFORE DELETE ON "%s" '
                       "BEGIN SELECT RAISE(ABORT, 'refused by the test'); END" % table)
        else:
            db.execute("DROP TRIGGER refuse_delete")
        db.commit()


@pytest.mark.parametrize("order", OWN_EDITS[:2])
def test_fiberq_undo_removes_the_whole_cable_when_its_own_save_stored_a_line_of_the_session_a_refused_save_left_open(
        project, tmp_path, lay, cut, monkeypatch, order):
    """A GeoPackage table with no FiberQ ID column refuses deletes: FiberQ Undo's save of its delete of C is
    refused, and the session it opened stays open, holding the delete. In that session QGIS's Undo brings C back,
    the user draws the line E, Cut infrastructure cuts C and QGIS's Undo takes the cut back. Once the table accepts
    deletes again, FiberQ Undo removes C, and its save stores E as well. FiberQ Redo adds C again, and Cut
    infrastructure cuts C-saved, QGIS making the edit command of that cut at the address the dropped command of the
    first cut had (forced here, as QGIS's allocator may do it). FiberQ Undo removes the C FiberQ Redo added, whole,
    and nothing else. FiberQ Undo refused, saying that Cut infrastructure had cut C in two since: the save of E let
    go of the table's undo list while the operation was off both of FiberQ Undo's lists, so the note of the cut
    kept the address."""
    import fiberq.core.undo_manager as undo_manager
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, "gpkg")
    saved_fid = _fid_named(cables, "C-saved")
    _refuse_deletes(cables, True)
    assert undo.undo() is False and cables.isEditable(), "premise: the save is refused and its session stays open"
    cables.undoStack().undo()
    assert _fid_named(cables, "C-new") == added.id(), "premise: QGIS's Undo brought C back"
    drawn = QgsFeature(cables.fields())
    drawn.setGeometry(QgsGeometry.fromWkt("LineString (0 50, 20 50)"))
    drawn["naziv"] = "E"
    cables.beginEditCommand("Add feature")
    assert cables.addFeature(drawn)
    cables.endEditCommand()
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    dropped = _top(cables)
    cables.undoStack().undo()
    _refuse_deletes(cables, False)
    assert undo.undo() is True and not cables.isEditable(), "premise: FiberQ Undo removes C and its save stores E"
    if order == "FiberQ Redo, then the later cut":
        assert undo.redo() is True
    monkeypatch.setattr(undo_manager, "sip", _NewAt([address for address, _text in _commands(cables)], *dropped))
    assert cut(cables, saved_fid, 5.0), iface.bar.messages[-1:]
    if order == "the later cut, then FiberQ Redo":
        assert undo.redo() is True
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from: %s" % (
        iface.bar.messages[-1:],)
    assert cables.commitChanges(), cables.commitErrors()
    assert sorted(name for _fid, name in _rows(cables)) == ["C-saved", "C-saved", "E"]


@pytest.fixture
def undo_warnings():
    """The warnings FiberQ Undo logs, read off its own logger: FiberQ's loggers do not propagate, so caplog never
    sees them (as tests/test_commit_dispatch.py reads them)."""
    import logging

    from fiberq.core import undo_manager
    lines = []

    class Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Lines(logging.WARNING)
    undo_manager.logger.addHandler(handler)
    yield lines
    undo_manager.logger.removeHandler(handler)


@pytest.mark.parametrize("closed_by", ["Project > Close", "the layer removed"])
@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_closing_the_project_or_removing_a_layer_while_a_cut_with_no_id_waits_raises_and_logs_nothing(
        project, tmp_path, lay, cut, undo_warnings, storage, closed_by):
    """C is cut on a layer with no FiberQ ID column and the cut is not saved, so FiberQ Undo follows the layer's undo
    list. Project > Close, or removing the layer, deletes the layer and its undo list, which takes its commands
    with it as it goes: FiberQ Undo does not read the layer being deleted, and logs nothing."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    assert len(_cut_commands(undo)) == 1 and cables.undoStack().count() == 1, "premise: the cut waits for its save"
    if closed_by == "Project > Close":
        project.clear()
    else:
        project.removeMapLayer(cables.id())
    assert not project.mapLayers(), "premise: the layer is gone"
    assert undo_warnings == []


@pytest.mark.parametrize("read_by", ["read again", "closed, then read again"])
def test_a_cut_taken_back_stays_taken_back_when_the_project_is_read_again_and_qgis_makes_a_later_cut_there(
        project, tmp_path, lay, cut, monkeypatch, undo_warnings, read_by):
    """C is cut on a GeoPackage table with no FiberQ ID column, QGIS's Undo takes the cut back, and the project is
    read again, or closed and read again: the layer read anew has the id the deleted one had. Cut infrastructure
    cuts C-saved there, and QGIS makes the edit command of that cut, with the same text, at the address the Cut's
    command had on the deleted layer's undo list (forced here, as QGIS's allocator may do it). FiberQ Undo removes
    C, whole, and nothing else, and logs nothing. FiberQ Undo refused, saying that Cut infrastructure had cut C in
    two since: the deleted layer's undo list took the command with it as it went, unread, so the note of the cut
    kept the address."""
    import fiberq.core.undo_manager as undo_manager
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo, "gpkg")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    dropped = _top(cables)
    cables.undoStack().undo()
    layer_id, path = cables.id(), str(tmp_path / "cables.qgz")
    assert project.write(path)
    if read_by == "closed, then read again":
        project.clear()
    assert project.read(path)
    cables = project.mapLayersByName("Kablovi_podzemni")[0]
    assert cables.id() == layer_id, "premise: the layer read anew has the id the deleted one had"
    monkeypatch.setattr(undo_manager, "sip", _NewAt([], *dropped))
    assert cut(cables, _fid_named(cables, "C-saved"), 5.0), iface.bar.messages[-1:]
    assert undo.undo() is True, "FiberQ Undo refused the cable its cut was taken back from: %s" % (
        iface.bar.messages[-1:],)
    assert cables.commitChanges(), cables.commitErrors()
    assert sorted(name for _fid, name in _rows(cables)) == ["C-saved", "C-saved"]
    assert undo_warnings == []


@pytest.mark.parametrize("storage", NO_ID_STORAGES)
def test_fiberq_undo_lets_go_of_the_undo_list_it_follows_when_it_is_cleared(
        project, tmp_path, lay, cut, monkeypatch, storage):
    """C is cut on a layer with no FiberQ ID column and the cut waits for its save, so FiberQ Undo follows the
    layer's undo list: an edit of C-saved reaches it. Clearing FiberQ Undo, as the plugin's unload does, lets go of
    the list: the next edit reaches it no more."""
    _manager, undo, iface = lay
    calls = []
    follow = getattr(undo, "_stack_moved", None)

    def counted(*args):
        calls.append(args)
        return follow(*args) if follow is not None else None

    monkeypatch.setattr(undo, "_stack_moved", counted, raising=False)
    cables, added = _added_with_no_id(project, tmp_path, undo, storage)
    saved = _fid_named(cables, "C-saved")
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    _edit_attribute(cables, saved)
    assert calls, "premise: FiberQ Undo follows the layer's undo list while the cut waits for its save"
    undo.clear()
    calls.clear()
    _move_vertex(cables, saved, 1.0)
    assert calls == []


def _automatic_groups(project, on):
    """Project Properties > Data Sources > Automatic transaction groups, on or off (QGIS 3.22's own switch there)."""
    from qgis.core import Qgis
    if hasattr(project, "setTransactionMode"):
        assert project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups if on
                                          else Qgis.TransactionMode.Disabled)
    else:
        project.setAutoTransaction(on)


@pytest.mark.parametrize("undone", [2, 1], ids=["both cuts taken back", "the first cut standing"])
def test_fiberq_undo_of_a_cable_cut_twice_in_an_automatic_transaction_group_on_a_layer_with_no_id_column(
        project, tmp_path, lay, cut, undone):
    """A GeoPackage table with no FiberQ ID column in an automatic transaction group, where the part each cut adds
    has its saved fid at once: C is added and recorded, and Cut infrastructure cuts it twice. QGIS's Undo takes both
    cuts back, and FiberQ Undo removes C and nothing else; or it takes the second back only, and FiberQ Undo removes
    nothing and says that Cut infrastructure has cut the feature in two since. FiberQ Undo refused also once both
    were taken back: each cut was looked at alone, against the shape from before it, and C had the shape from before
    the first."""
    _manager, undo, iface = lay
    _automatic_groups(project, True)
    try:
        cables, added = _added_with_no_id(project, tmp_path, undo, "gpkg")
        saved = _fid_named(cables, "C-saved")
        assert cut(cables, added.id(), 12.0) and cut(cables, added.id(), 7.0), iface.bar.messages[-1:]
        assert all(fid >= 0 for fid, _name in _rows(cables)), "premise: each part has its saved fid at once"
        for _ in range(undone):
            cables.undoStack().undo()
        parts = _rows(cables)
        assert len(parts) == 4 - undone, "premise: QGIS's Undo took %d cut(s) back" % undone
        if undone == 1:
            assert undo.undo() is False, "FiberQ Undo removed a part of the cable"
            assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
            assert _rows(cables) == parts
            return
        assert cables.getFeature(added.id()).geometry().asWkt() == added.geometry().asWkt(), "premise: C is whole"
        assert undo.undo() is True, "FiberQ Undo refused the cable its cuts were taken back from: %s" % (
            iface.bar.messages[-1:],)
        if cables.isEditable():
            assert cables.commitChanges(), cables.commitErrors()
        assert _rows(cables) == [(saved, "C-saved")]
    finally:
        for layer in project.mapLayers().values():
            if layer.isEditable():
                layer.rollBack()
        _automatic_groups(project, False)


def test_fiberq_undo_of_a_cable_cut_after_its_layer_got_a_fiberq_id_column_removes_nothing_and_says_so(
        project, lay, cut, undo_warnings):
    """A placement tool adds C to a memory cable layer with no FiberQ ID column and leaves it in the user's edit
    session (``add_and_save`` with ``save_open_session=False``); FiberQ then adds the column to the layer's data
    source (``ensure_uuid_field``), and Cut infrastructure cuts C 12 m along its 20. FiberQ Undo of the add removes
    nothing and says that Cut infrastructure has cut the feature in two since, and FiberQ Undo logs nothing. QGIS
    3.22 hands out C's values one short then, and the Cut stopped with an error (KeyError)."""
    from fiberq.utils.uuid_utils import ensure_uuid_field
    _manager, undo, iface = lay
    cables = QgsVectorLayer(NO_ID_URI, "Kablovi_podzemni", "memory")
    project.addMapLayer(cables)
    assert cables.startEditing()
    added = QgsFeature(cables.fields())
    added.setGeometry(QgsGeometry.fromWkt(STREET))
    added["naziv"] = "C"
    errors = OperationErrors("test", None)
    assert add_and_save(cables, [added], errors, save_open_session=False), errors.message()
    undo.record_add(cables, added)
    assert ensure_uuid_field(cables), "premise: the FiberQ ID column was added"
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    parts = _rows(cables)
    assert len(parts) == 2, "premise: C is in two parts"
    assert undo_warnings == []
    assert undo.undo() is False, "FiberQ Undo removed a part of the cable it added"
    assert iface.bar.messages[-1] == _cut_says(cables), iface.bar.messages[-1:]
    assert _rows(cables) == parts


# ---------------------------------------------------------------------------
# a shapefile, which a save that deletes packs
# ---------------------------------------------------------------------------

#: The transaction modes of Project Properties > Data Sources a shapefile is edited in: none, automatic transaction
#: groups, which leave a shapefile out of every group, and buffered transaction groups (QGIS 3.26 and later).
SHAPEFILE_MODES = ["disabled", "auto", "buffered"]


@contextlib.contextmanager
def _transaction_mode(project, mode):
    """The project's transaction mode is ``mode`` (:data:`SHAPEFILE_MODES`) during the test, and none afterwards."""
    from qgis.core import Qgis
    if mode == "buffered":
        if not hasattr(Qgis, "TransactionMode"):
            pytest.skip("buffered transaction groups came with QGIS 3.26")
        assert project.setTransactionMode(Qgis.TransactionMode.BufferedGroups)
    else:
        _automatic_groups(project, mode == "auto")
    try:
        yield
    finally:
        for layer in project.mapLayers().values():
            if layer.isEditable():
                layer.rollBack()
        _automatic_groups(project, False)


def _shapefile(project, tmp_path):
    """The cable layer as a shapefile holding the saved line Old at fid 0, with no FiberQ ID column: a DBF keeps ten
    characters of a column's name."""
    layer = _cables(project, tmp_path, "shapefile", [("LineString (0 50, 20 50)", "Old", "u-old")])
    assert layer.fields().indexOf("fiberq_uuid") < 0, "premise: the layer has no FiberQ ID column"
    assert _rows(layer) == [(0, "Old")], "premise: Old is saved at fid 0"
    return layer


def _placed(layer, undo, name, y):
    """A placement tool, the route tool say, adds the line ``name`` at height ``y`` to ``layer`` and saves it with
    the edit session the user has open there (``add_and_save``), and FiberQ Undo records it."""
    line = QgsFeature(layer.fields())
    line.setGeometry(QgsGeometry.fromWkt("LineString (0 %g, 10 %g, 20 %g)" % (y, y, y)))
    line["naziv"] = name
    errors = OperationErrors("test", None)
    assert add_and_save(layer, [line], errors), errors.message()
    undo.record_add(layer, line)


def _user_edit(layer, title, change):
    """An edit of the user's in ``layer``'s edit session, opened if need be, as one edit command."""
    assert layer.isEditable() or layer.startEditing()
    layer.beginEditCommand(title)
    assert change()
    layer.endEditCommand()


def _drawn(layer, name, y):
    """The user draws the line ``name`` at height ``y`` with QGIS's Add Line Feature."""
    line = QgsFeature(layer.fields())
    line.setGeometry(QgsGeometry.fromWkt("LineString (0 %g, 20 %g)" % (y, y)))
    line["naziv"] = name
    _user_edit(layer, "Feature added", lambda: layer.addFeature(line))


def _deleted(layer, name):
    """The user deletes the line ``name`` with QGIS's Delete Selected."""
    fid = _fid_named(layer, name)
    _user_edit(layer, "Features deleted", lambda: layer.deleteFeature(fid))


def _undone(undo, layer):
    """Undo (FiberQ) pressed until FiberQ's list is empty, five times at most, the layer saved after a press that
    left it in an edit session: what each press answered and said."""
    said = []
    for _press in range(5):
        if not undo._undo_stack:
            break
        before = len(undo.iface.bar.messages)
        said.append((undo.undo(), undo.iface.bar.messages[before:]))
        if layer.isEditable():
            assert layer.commitChanges(), layer.commitErrors()
    return said


@pytest.mark.parametrize("mode", SHAPEFILE_MODES)
def test_fiberq_undo_removes_the_lines_a_placement_tool_saved_with_a_delete_of_the_users_on_a_shapefile(
        project, tmp_path, lay, mode):
    """The user deletes Old, saved at fid 0 of a shapefile, and leaves the delete unsaved; a placement tool adds the
    line A, which saves the user's edit session with it, and then the line B. The save that deletes packs the
    shapefile, after the commit listed A at fid 1: A is at fid 0 then, and B is saved at fid 1. FiberQ Undo removes
    B, then A. It recorded A at fid 1, so once B was gone it found nothing there, said nothing and dropped the
    operation, and A stayed."""
    _manager, undo, iface = lay
    with _transaction_mode(project, mode):
        layer = _shapefile(project, tmp_path)
        _deleted(layer, "Old")
        _placed(layer, undo, "A", 0.0)
        _placed(layer, undo, "B", 10.0)
        assert _rows(layer) == [(0, "A"), (1, "B")], "premise: the pack moved A to fid 0, and B is at fid 1"
        said = _undone(undo, layer)
        assert [answer for answer, _messages in said] == [True, True], said
        assert _rows(layer) == []


@pytest.mark.parametrize("mode", SHAPEFILE_MODES)
def test_fiberq_undo_keeps_a_line_the_user_drew_after_a_save_that_packed_a_shapefile(project, tmp_path, lay, mode):
    """The user deletes Old (fid 0) and leaves the delete unsaved; a placement tool adds A, which saves that session
    with it, and the pack moves A to fid 0, where the commit had listed it at fid 1. The user then draws U with QGIS
    and saves: U is at fid 1. FiberQ Undo removes A, and U stays. It removed U, the user's own line, and A
    stayed."""
    _manager, undo, iface = lay
    with _transaction_mode(project, mode):
        layer = _shapefile(project, tmp_path)
        _deleted(layer, "Old")
        _placed(layer, undo, "A", 0.0)
        _drawn(layer, "U", -50.0)
        assert layer.commitChanges(), layer.commitErrors()
        assert _rows(layer) == [(0, "A"), (1, "U")], "premise: the pack moved A to fid 0, and U is at fid 1"
        said = _undone(undo, layer)
        assert [answer for answer, _messages in said] == [True], said
        assert _rows(layer) == [(0, "U")]


@pytest.mark.parametrize("after", ["nothing", "an attribute edit", "a vertex moved", "a later line deleted",
                                   "a second line placed"])
@pytest.mark.parametrize("mode", SHAPEFILE_MODES)
def test_fiberq_undo_removes_the_lines_a_placement_tool_saved_on_a_shapefile(project, tmp_path, lay, mode, after):
    """A placement tool adds A to a shapefile holding Old, with no delete in the user's edit session. Then nothing
    happens, the user changes an attribute of A or moves a vertex of it, or draws U, saves and deletes U, each
    saved, or the tool adds a second line B. FiberQ Undo removes the lines the tool added and nothing else, as
    FiberQ 1.7.0 did."""
    _manager, undo, iface = lay
    with _transaction_mode(project, mode):
        layer = _shapefile(project, tmp_path)
        _placed(layer, undo, "A", 0.0)
        a = _fid_named(layer, "A")
        if after == "an attribute edit":
            tip = layer.fields().indexOf("tip")
            _user_edit(layer, "Attribute changed", lambda: layer.changeAttributeValue(a, tip, "edited"))
        elif after == "a vertex moved":
            shape = QgsGeometry(layer.getFeature(a).geometry())
            assert shape.moveVertex(10.0, 7.0, 1)
            _user_edit(layer, "Vertex moved", lambda: layer.changeGeometry(a, shape))
        elif after == "a later line deleted":
            _drawn(layer, "U", -50.0)
            assert layer.commitChanges(), layer.commitErrors()
            _deleted(layer, "U")
        elif after == "a second line placed":
            _placed(layer, undo, "B", 10.0)
        if layer.isEditable():
            assert layer.commitChanges(), layer.commitErrors()
        said = _undone(undo, layer)
        assert said and all(answer for answer, _messages in said), said
        assert _rows(layer) == [(0, "Old")]


@pytest.mark.parametrize("storage", ["shapefile", "gpkg", "memory"])
def test_packs_on_save_names_a_shapefile_and_no_other_layer(project, tmp_path, storage):
    """A save that deletes features packs a shapefile, which gives its later features other fids; a GeoPackage and
    a memory layer keep every fid."""
    from fiberq.utils.errors import packs_on_save
    assert packs_on_save(_cables(project, tmp_path, storage)) is (storage == "shapefile")


# ---------------------------------------------------------------------------
# a file whose save can give its features new numbers
# ---------------------------------------------------------------------------

#: The files a save can give other fids (FiberQUndoManager._fids_lost): a save that deletes features numbers a
#: shapefile, a GeoJSON file and a CSV file again from the first deleted feature on, and a FlatGeobuf file is written
#: again in the order of its spatial index at a save that adds or deletes features or changes a geometry.
RENUMBERING = ["ESRI Shapefile", "GeoJSON", "CSV", "FlatGeobuf"]

#: Files whose saves keep every fid, and the memory layer.
KEEPING = ["GPKG", "SQLite", "MapInfo File"]

#: The file name each driver writes.
_FILE_NAME = {"ESRI Shapefile": "lines.shp", "GeoJSON": "lines.geojson", "CSV": "lines.csv", "FlatGeobuf": "lines.fgb",
              "GPKG": "lines.gpkg", "SQLite": "lines.sqlite", "MapInfo File": "lines.tab"}

#: The refusal for a place a save may have given another feature.
_RENUMBERED = ("FiberQ cannot tell which feature in Lines it recorded, so nothing was removed: a save since then "
               "deleted, added or changed features in that layer, which can give its features new numbers")

#: The refusal for a feature FiberQ cannot name for any other cause.
_GONE = ("FiberQ cannot tell which feature in Lines it recorded, so nothing was removed: it is gone or was changed "
         "outside FiberQ, a save of it failed, another feature holds its FiberQ ID, FiberQ saved its layer to a "
         "GeoPackage, or the project was opened again")


def _shape(geometry, y, x=0.0):
    """A line from (x, y) to (x + 20, y), or a point at (x + 10, y), in 2D."""
    if geometry.startswith("Point"):
        return "Point (%g %g)" % (x + 10.0, y)
    return "LineString (%g %g, %g %g, %g %g)" % (x, y, x + 10.0, y, x + 20.0, y)


def _lines(project, tmp_path, driver, geometry="LineString", saved=(("Old", 50.0),)):
    """The layer Lines of ``geometry`` in a file the OGR ``driver`` writes, or in memory, holding ``saved``
    [(name, height)], with z 0 where ``geometry`` has z values, and no FiberQ ID column. QGIS 3.22 crashes at a
    save that only adds features to a FlatGeobuf file, with FiberQ or without: a test on such a file is skipped
    below QGIS 3.40, the next version the tests run on."""
    from qgis.core import Qgis
    if driver == "FlatGeobuf" and Qgis.QGIS_VERSION_INT < 34000:
        pytest.skip("QGIS 3.22 crashes at a save that only adds features to a FlatGeobuf file")
    mem = QgsVectorLayer("%s?crs=EPSG:3857&field=naziv:string(20)&field=tip:string(20)" % geometry, "Lines", "memory")
    rows = []
    for name, y in saved:
        row = QgsFeature(mem.fields())
        shape = QgsGeometry.fromWkt(_shape(geometry, y))
        if geometry.endswith("Z"):
            shape.get().addZValue(0.0)
        row.setGeometry(shape)
        row["naziv"] = name
        rows.append(row)
    assert mem.dataProvider().addFeatures(rows)[0]
    layer = mem
    if driver != "memory":
        path = str(tmp_path / _FILE_NAME[driver])
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = driver
        if driver == "CSV":
            options.layerOptions = ["GEOMETRY=AS_WKT"]
        written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
        assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
        layer = QgsVectorLayer(path, "Lines", "ogr")
        assert layer.isValid() and layer.dataProvider().storageType() == driver, path
    project.addMapLayer(layer)
    assert layer.fields().indexOf("fiberq_uuid") < 0, "premise: the layer has no FiberQ ID column"
    return layer


def _placed_as(layer, undo, name, wkt):
    """A placement tool adds the feature ``name`` of shape ``wkt`` to ``layer`` and saves it with the edit session
    the user has open there (``add_and_save``), and FiberQ Undo records it."""
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt(wkt))
    feature["naziv"] = name
    errors = OperationErrors("test", None)
    assert add_and_save(layer, [feature], errors), errors.message()
    undo.record_add(layer, feature)


def _drawn_as(layer, name, wkt):
    """The user adds the feature ``name`` of shape ``wkt`` with QGIS's Add Feature."""
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt(wkt))
    feature["naziv"] = name
    _user_edit(layer, "Feature added", lambda: layer.addFeature(feature))


def _saved(layer):
    """The user saves the layer's edits."""
    assert layer.commitChanges(), layer.commitErrors()


@pytest.mark.parametrize("geometry", ["LineString", "Point"])
@pytest.mark.parametrize("driver", RENUMBERING)
def test_fiberq_undo_refuses_a_feature_whose_fid_a_later_save_may_have_given_another_and_keeps_the_users_features(
        project, tmp_path, lay, driver, geometry):
    """A placement tool adds A to a file with no FiberQ ID column holding Old; the user adds U with QGIS and saves,
    then deletes Old and saves. A shapefile, a GeoJSON file and a CSV file number the features after Old again then,
    and U takes A's fid; a FlatGeobuf file is written again in the order of its spatial index at both saves. FiberQ
    Undo removes nothing, says that a save can give the layer's features new numbers, and drops the operation. It
    removed the feature at A's fid, U from the first three."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver, geometry)
    _placed_as(layer, undo, "A", _shape(geometry, 0.0))
    _drawn_as(layer, "U", _shape(geometry, -40.0))
    _saved(layer)
    _deleted(layer, "Old")
    _saved(layer)
    assert _names(layer) == ["A", "U"], "premise: Old was deleted and saved"
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "U"], said
    assert said == [(False, [_RENUMBERED])] and not undo._undo_stack and not undo._redo_stack, said


@pytest.mark.parametrize("mode", ["auto", "buffered"])
def test_fiberq_undo_refuses_a_line_whose_fid_a_later_save_gave_another_in_a_transaction_group_on_a_shapefile(
        project, tmp_path, lay, mode):
    """The same on a shapefile in a project with automatic transaction groups, which leave a shapefile out of
    every group, or with buffered transaction groups (QGIS 3.26 and later): FiberQ Undo removes nothing and says so.
    It removed U."""
    _manager, undo, iface = lay
    with _transaction_mode(project, mode):
        layer = _lines(project, tmp_path, "ESRI Shapefile")
        _placed_as(layer, undo, "A", _shape("LineString", 0.0))
        _drawn_as(layer, "U", _shape("LineString", -40.0))
        _saved(layer)
        _deleted(layer, "Old")
        _saved(layer)
        said = _undone(undo, layer)
        assert _names(layer) == ["A", "U"], said
        assert said == [(False, [_RENUMBERED])], said


@pytest.mark.parametrize("first", ["FiberQ Undo", "FiberQ Redo"])
@pytest.mark.parametrize("driver", ["ESRI Shapefile", "GeoJSON", "CSV"])
def test_fiberq_redo_beside_a_refusal_puts_back_the_line_it_took_away_and_fiberq_undo_removes_it_again(
        project, tmp_path, lay, driver, first):
    """A placement tool adds A, then B, to a file with no FiberQ ID column holding Old; FiberQ Undo removes B. The
    user deletes Old and saves, which numbers A again. FiberQ Undo of A removes nothing and says that a save can give
    the layer's features new numbers, before or after FiberQ Redo puts B back and FiberQ Undo removes it again; A
    stays. FiberQ Undo found no feature at A's old fid, and said nothing."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _placed_as(layer, undo, "B", _shape("LineString", -20.0))
    assert undo.undo() is True and _names(layer) == ["A", "Old"], "premise: FiberQ Undo removed B"
    _deleted(layer, "Old")
    _saved(layer)
    if first == "FiberQ Redo":
        assert undo.redo() is True and _names(layer) == ["A", "B"], iface.bar.messages[-1:]
        assert undo.undo() is True and _names(layer) == ["A"], iface.bar.messages[-1:]
    before = len(iface.bar.messages)
    assert undo.undo() is False and _names(layer) == ["A"], iface.bar.messages[-1:]
    assert iface.bar.messages[before:] == [_RENUMBERED]
    if first == "FiberQ Undo":
        assert undo.redo() is True and _names(layer) == ["A", "B"], iface.bar.messages[-1:]
        assert undo.undo() is True and _names(layer) == ["A"], iface.bar.messages[-1:]
    assert not undo._undo_stack


@pytest.mark.parametrize("driver", ["ESRI Shapefile", "GeoJSON", "CSV"])
def test_fiberq_redo_of_two_lines_after_a_save_that_numbered_the_file_again_puts_back_each_and_undo_removes_each(
        project, tmp_path, lay, driver):
    """A placement tool adds A, then B, to a file with no FiberQ ID column holding Old and K1; FiberQ Undo removes B,
    then A. The user deletes Old and saves, which numbers the file again: the places FiberQ recorded for A and B name
    nothing. FiberQ Redo puts A back, then B, each at a place of its own, and FiberQ Undo removes B, then A."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver, saved=(("Old", 50.0), ("K1", 60.0)))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _placed_as(layer, undo, "B", _shape("LineString", -20.0))
    assert undo.undo() is True and undo.undo() is True and _names(layer) == ["K1", "Old"], iface.bar.messages[-2:]
    _deleted(layer, "Old")
    _saved(layer)
    assert undo.redo() is True and undo.redo() is True, iface.bar.messages[-2:]
    assert _names(layer) == ["A", "B", "K1"]
    said = _undone(undo, layer)
    assert _names(layer) == ["K1"], said
    assert said == [(True, ["Undone: Added B (Lines)"]), (True, ["Undone: Added A (Lines)"])], said


@pytest.mark.parametrize("storage", ["ESRI Shapefile", "GPKG", "memory"])
@pytest.mark.parametrize("left", ["put back by FiberQ Redo", "added by a tool"])
def test_fiberq_undo_refuses_a_feature_left_in_the_users_session_once_the_user_saved_it_with_no_id_column(
        project, tmp_path, lay, storage, left):
    """A layer with no FiberQ ID column holds Old. A is left in the user's edit session: FiberQ Redo put it back
    there after FiberQ Undo removed it, or a tool added it there, as Lay cable does, and FiberQ Undo recorded its
    temporary fid. The user saves, which gives A a fid of the file. FiberQ Undo removes nothing and says that a save
    can give the layer's features new numbers. It found no feature at the temporary fid, and said nothing."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, storage)
    if left == "put back by FiberQ Redo":
        _placed_as(layer, undo, "A", _shape("LineString", 0.0))
        assert undo.undo() is True, "premise: FiberQ Undo removed A"
        assert layer.startEditing()
        assert undo.redo() is True, iface.bar.messages[-1:]
    else:
        assert layer.startEditing()
        added = QgsFeature(layer.fields())
        added.setGeometry(QgsGeometry.fromWkt(_shape("LineString", 0.0)))
        added["naziv"] = "A"
        assert layer.addFeature(added)
        undo.record_add(layer, added)
    assert undo._undo_stack[-1].feature_id < 0, "premise: FiberQ Undo names A by its temporary fid"
    _saved(layer)
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "Old"], said
    assert said == [(False, [_RENUMBERED])], said


@pytest.mark.parametrize("saved", [False, True], ids=["unsaved", "saved"])
@pytest.mark.parametrize("storage", ["GPKG", "memory"])
def test_fiberq_undo_of_a_line_the_user_deleted_on_a_layer_with_no_id_column_removes_nothing_and_says_so(
        project, tmp_path, lay, storage, saved):
    """A placement tool adds A to a layer with no FiberQ ID column whose saves keep every fid, and the user deletes
    A, and saves or not. FiberQ Undo removes nothing and says that it cannot tell which feature it recorded, as it
    does where a FiberQ ID was recorded; while the delete is unsaved it keeps the operation, and once QGIS's Undo
    brought A back, FiberQ Undo removes it. Unsaved, FiberQ Undo said that A could not be saved and to clear whatever
    holds the file; saved, it said nothing."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, storage)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _deleted(layer, "A")
    if saved:
        _saved(layer)
    before = len(iface.bar.messages)
    assert undo.undo() is False and _names(layer) == ["Old"]
    assert iface.bar.messages[before:] == [_GONE], iface.bar.messages[before:]
    assert len(undo._undo_stack) == (0 if saved else 1)
    if not saved:
        layer.undoStack().undo()
        assert _names(layer) == ["A", "Old"], "premise: QGIS's Undo brought A back"
        assert undo.undo() is True, iface.bar.messages[-1:]
        _saved(layer)
        assert _names(layer) == ["Old"]


def test_fiberq_undo_removes_the_line_a_placement_tool_saved_inside_a_flatgeobuf_files_extent(project, tmp_path, lay):
    """A placement tool adds A between Old and K1 of a FlatGeobuf file with no FiberQ ID column. The save writes the
    file again in the order of its spatial index, and the fid the commit listed for A is Old's after it. FiberQ Undo
    removes A, and Old and K1 stay. It removed Old, and A stayed."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "FlatGeobuf", saved=(("Old", 50.0), ("K1", 60.0)))
    _placed_as(layer, undo, "A", _shape("LineString", 55.0, 1.0))
    assert undo.undo() is True, iface.bar.messages[-1:]
    assert _names(layer) == ["K1", "Old"]


def test_fiberq_undo_of_two_lines_placed_inside_a_flatgeobuf_files_extent_removes_the_second_and_refuses_the_first(
        project, tmp_path, lay):
    """A placement tool adds A, then B, between the saved lines of a FlatGeobuf file with no FiberQ ID column. B's
    save writes the file again, so FiberQ Undo removes B, then removes nothing for A and says so; Old and K1 stay.
    It removed Old, then K1, and A and B stayed."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "FlatGeobuf", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    _placed_as(layer, undo, "A", _shape("LineString", 55.0, 1.0))
    _placed_as(layer, undo, "B", _shape("LineString", 65.0, 1.0))
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "K2", "Old"], said
    assert [answer for answer, _messages in said] == [True, False] and said[1][1] == [_RENUMBERED], said


#: The files and the edits after which the next test's line keeps its fid: a save that adds or deletes features
#: writes a FlatGeobuf file again (the test after it).
_KEEPS_FID = [(driver, after) for driver in ["GeoJSON", "CSV", "FlatGeobuf"] + KEEPING
              for after in ("nothing", "an attribute edit", "a later line deleted")
              if (driver, after) != ("FlatGeobuf", "a later line deleted")]


@pytest.mark.parametrize("driver, after", _KEEPS_FID)
def test_fiberq_undo_removes_the_line_a_placement_tool_saved_while_later_saves_keep_its_fid(
        project, tmp_path, lay, driver, after):
    """A placement tool adds A to a file with no FiberQ ID column holding Old. Then nothing happens, the user changes
    an attribute of A and saves, or adds U with QGIS, saves, deletes U and saves; a GeoPackage, an SQLite file and a
    MapInfo file keep every fid, a GeoJSON or CSV file the fids before the first deleted feature. FiberQ Undo removes
    A and nothing else, as FiberQ 1.7.0 did. A FlatGeobuf file keeps its fids at a save of an attribute only."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    if after == "an attribute edit":
        a = _fid_named(layer, "A")
        tip = layer.fields().indexOf("tip")
        _user_edit(layer, "Attribute changed", lambda: layer.changeAttributeValue(a, tip, "edited"))
        _saved(layer)
    elif after == "a later line deleted":
        _drawn_as(layer, "U", _shape("LineString", -40.0))
        _saved(layer)
        _deleted(layer, "U")
        _saved(layer)
    said = _undone(undo, layer)
    assert said == [(True, ["Undone: Added A (Lines)"])], said
    assert _names(layer) == ["Old"]


@pytest.mark.parametrize("after", ["a vertex moved", "a later line deleted"])
def test_fiberq_undo_refuses_a_line_of_a_flatgeobuf_file_after_a_save_that_may_have_written_it_again(
        project, tmp_path, lay, after):
    """A placement tool adds A to a FlatGeobuf file with no FiberQ ID column holding Old; the user moves a vertex of
    A, or adds U, saves, deletes U, and saves. Such a save can write the file again in another order, and FiberQ
    cannot tell whether it did: FiberQ Undo removes nothing and says so. FiberQ 1.7.0 removed A, at the fid the
    small move or the delete left it."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "FlatGeobuf")
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    if after == "a vertex moved":
        assert layer.startEditing()
        _move_vertex(layer, _fid_named(layer, "A"), 3.0)
    else:
        _drawn_as(layer, "U", _shape("LineString", -40.0))
        _saved(layer)
        _deleted(layer, "U")
    _saved(layer)
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "Old"], said
    assert said == [(False, [_RENUMBERED])], said


@pytest.mark.parametrize("cut_back", [True, False], ids=["the cut taken back", "the cut saved"])
def test_fiberq_undo_of_a_cut_line_after_a_save_that_numbers_a_shapefile_again(
        project, tmp_path, lay, cut, cut_back):
    """C is added and recorded on a shapefile with no FiberQ ID column after C-saved, and the user adds U after it
    and saves. Cut infrastructure cuts C, and QGIS's Undo takes the cut back, or not; the user deletes C-saved and
    saves, which numbers C and U again. With the cut taken back FiberQ Undo removes nothing and says that a save can
    give the layer's features new numbers; with the cut saved it says that Cut infrastructure has cut the feature in
    two since. Both parts, C and U stay. With the cut taken back it removed U, now at C's fid."""
    _manager, undo, iface = lay
    cables, added = _added_with_no_id(project, tmp_path, undo)
    line = QgsFeature(cables.fields())
    line.setGeometry(QgsGeometry.fromWkt("LineString (0 -40, 20 -40)"))
    line["naziv"] = "U"
    _user_edit(cables, "Feature added", lambda: cables.addFeature(line))
    _saved(cables)
    assert cut(cables, added.id(), 12.0), iface.bar.messages[-1:]
    if cut_back:
        cables.undoStack().undo()
    _deleted(cables, "C-saved")
    _saved(cables)
    kept = _names(cables)
    assert kept == (["C-new", "U"] if cut_back else ["C-new", "C-new", "U"]), "premise: C-saved was deleted"
    said = _undone(undo, cables)
    assert _names(cables) == kept, said
    says = _RENUMBERED.replace("Lines", "Kablovi_podzemni") if cut_back else _cut_says(cables)
    assert said == [(False, [says])], said


#: The saves of a layer FiberQ Undo follows while an operation names a feature of it by its fid alone.
_SAVE_SIGNALS = ("committedFeaturesRemoved", "committedFeaturesAdded", "committedGeometriesChanges")


@pytest.mark.parametrize("driver, followed", [("ESRI Shapefile", (1, 0, 0)), ("FlatGeobuf", (1, 1, 1)),
                                              ("GPKG", (0, 0, 0))], ids=["ESRI Shapefile", "FlatGeobuf", "GPKG"])
def test_fiberq_undo_follows_the_saves_of_a_file_it_names_a_feature_of_by_fid_until_it_is_cleared(
        project, tmp_path, lay, driver, followed):
    """A placement tool adds A to a file with no FiberQ ID column. FiberQ Undo follows the saves of a shapefile that
    delete features, and every save of a FlatGeobuf file that adds or deletes features or changes a geometry, while
    an operation on its lists names A, after FiberQ Undo of A too; a GeoPackage keeps its fids, and nothing of it is
    followed. Once the lists are cleared, nothing is."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver)
    before = [layer.receivers(getattr(layer, name)) for name in _SAVE_SIGNALS]

    def followed_now():
        return tuple(layer.receivers(getattr(layer, name)) - was for name, was in zip(_SAVE_SIGNALS, before))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    assert followed_now() == followed
    assert undo.undo() is True and _names(layer) == ["Old"], iface.bar.messages[-1:]
    assert followed_now() == followed, "FiberQ Redo of A names it"
    undo.clear()
    assert followed_now() == (0, 0, 0)


@pytest.mark.parametrize("driver", ["FlatGeobuf", "ESRI Shapefile", "GeoJSON", "GPKG", "memory"])
def test_sorts_on_save_names_a_flatgeobuf_file_and_no_other_layer(project, tmp_path, driver):
    """A FlatGeobuf file is written again in the order of its spatial index at a save that adds or deletes features
    or changes a geometry; a shapefile and a GeoJSON file are numbered again only from a deleted feature on, and a
    GeoPackage and a memory layer keep every fid."""
    from fiberq.utils.errors import sorts_on_save
    assert sorts_on_save(_lines(project, tmp_path, driver)) is (driver == "FlatGeobuf")


# ---------------------------------------------------------------------------
# a GeoJSON file whose features carry ids
# ---------------------------------------------------------------------------

def _lines_with_ids(project, tmp_path, ids, below_340=False):
    """The layer Lines in a GeoJSON file whose lines Old, K1 and K2 carry the "id" members ``ids``, which QGIS reads
    as their fids, with no FiberQ ID column. QGIS 3.22 cannot delete a feature it added to such a file ("OGR error
    deleting feature"): a test on such a file is skipped below QGIS 3.40, the next version the tests run on, unless
    it asks for those versions (``below_340``)."""
    from qgis.core import Qgis
    if Qgis.QGIS_VERSION_INT < 34000 and not below_340:
        pytest.skip("QGIS 3.22 cannot delete a feature it added to a GeoJSON file whose features carry ids")
    rows = [{"type": "Feature", "id": fid, "properties": {"naziv": name},
             "geometry": {"type": "LineString", "coordinates": [[0, y], [10, y], [20, y]]}}
            for fid, (name, y) in zip(ids, (("Old", 50), ("K1", 60), ("K2", 70)))]
    path = tmp_path / "lines_ids.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": rows}))
    layer = QgsVectorLayer(str(path), "Lines", "ogr")
    assert layer.isValid() and layer.dataProvider().storageType() == "GeoJSON", path
    project.addMapLayer(layer)
    assert sorted(feature.id() for feature in layer.getFeatures()) == sorted(ids), "premise: QGIS reads the ids"
    assert layer.fields().indexOf("fiberq_uuid") < 0, "premise: the layer has no FiberQ ID column"
    return layer


@pytest.mark.parametrize("ids", [(1, 2, 3), (0, 1, 2), (10, 20, 30)], ids=["1, 2 and 3", "0, 1 and 2", "10, 20 and 30"])
def test_fiberq_undo_removes_the_line_a_placement_tool_saved_to_a_geojson_file_whose_features_carry_ids(
        project, tmp_path, lay, ids):
    """A placement tool adds A to a GeoJSON file whose lines Old, K1 and K2 carry "id" members. The commit lists A
    at 3, the number of features before it, which with ids 1, 2 and 3 is K2's, and QGIS reads A at 4. FiberQ Undo
    removes A, and Old, K1 and K2 stay. With ids 1, 2 and 3 it removed K2."""
    _manager, undo, iface = lay
    layer = _lines_with_ids(project, tmp_path, ids)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    said = _undone(undo, layer)
    assert _names(layer) == ["K1", "K2", "Old"], said
    assert said == [(True, ["Undone: Added A (Lines)"])], said


def test_fiberq_undo_refuses_a_line_of_a_geojson_file_that_qgis_reads_at_the_fid_of_another(project, tmp_path, lay):
    """A placement tool adds A to a GeoJSON file whose lines Old, K1 and K2 carry the ids 0, 1 and 2. QGIS 3.22 reads
    A at 0, Old's fid, and a delete at 0 removes Old; QGIS 3.40 and later read A at 3 (above), and the test is
    skipped there. FiberQ Undo of A removes nothing and says so, and Old stays. It said nothing."""
    _manager, undo, iface = lay
    layer = _lines_with_ids(project, tmp_path, (0, 1, 2), below_340=True)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    fid = _fid_named(layer, "A")
    if [feature.id() for feature in layer.getFeatures()].count(fid) == 1:
        pytest.skip("this QGIS reads A at a fid of its own")
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "K2", "Old"], said
    assert said == [(False, [_GONE])], said


def test_fiberq_undo_of_two_lines_a_placement_tool_saved_to_a_geojson_file_whose_ids_the_commit_misnames(
        project, tmp_path, lay):
    """A placement tool adds A, then B, to a GeoJSON file whose lines Old, K1 and K2 carry the ids 1, 2 and 3. The
    commit lists A at 3, K2's, and B at 4, A's, while QGIS reads A at 4 and B at 5. FiberQ Undo removes B; the save
    of that removal writes the file again, after which FiberQ cannot tell where A is, so FiberQ Undo of A removes
    nothing and says so. Old, K1 and K2 stay. It removed A for B, then K2 for A."""
    _manager, undo, iface = lay
    layer = _lines_with_ids(project, tmp_path, (1, 2, 3))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _placed_as(layer, undo, "B", _shape("LineString", -20.0))
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "K2", "Old"], said
    assert said == [(True, ["Undone: Added B (Lines)"]), (False, [_RENUMBERED])], said


def test_fiberq_undo_refuses_a_line_of_a_geojson_file_whose_ids_a_later_delete_may_have_moved_it_from(
        project, tmp_path, lay):
    """A placement tool adds A to a GeoJSON file whose lines Old, K1 and K2 carry the ids 10, 20 and 30, and QGIS
    reads A at 3. The user adds U1, U2 and U3 and saves, adds U4 and saves, deletes U4 and saves: the save writes the
    file again in the order of the fids, A and the user's lines first, and QGIS reads A at 0 and U3 at 3. FiberQ Undo
    of A removes nothing and says so, and the user's lines stay. It removed U3."""
    _manager, undo, iface = lay
    layer = _lines_with_ids(project, tmp_path, (10, 20, 30))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    for n in (1, 2, 3):
        _drawn_as(layer, "U%d" % n, _shape("LineString", -10.0 * n))
    _saved(layer)
    _drawn_as(layer, "U4", _shape("LineString", -40.0))
    _saved(layer)
    _deleted(layer, "U4")
    _saved(layer)
    assert _fid_named(layer, "U3") == 3, "premise: the save gave U3 the fid A had"
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "K2", "Old", "U1", "U2", "U3"], said
    assert said == [(False, [_RENUMBERED])], said


def test_fiberq_undo_refuses_a_line_of_a_geojson_file_whose_ids_leave_a_gap_below_it(project, tmp_path, lay):
    """A placement tool adds A to a GeoJSON file whose lines Old, K1 and K2 carry the ids 0, 1 and 5, and QGIS reads
    A at 3, after the free 2. The user adds U and W and saves, deletes K2 and saves: the save writes the file again
    in the order of the fids, QGIS reads A at 2 and U at 3, and the fids are 0 to 4 after it as if no line had
    moved. FiberQ Undo of A removes nothing and says so, and U stays. It removed U."""
    _manager, undo, iface = lay
    layer = _lines_with_ids(project, tmp_path, (0, 1, 5))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    assert _fid_named(layer, "A") == 3, "premise: QGIS reads A at 3"
    _drawn_as(layer, "U", _shape("LineString", -10.0))
    _drawn_as(layer, "W", _shape("LineString", -20.0))
    _saved(layer)
    _deleted(layer, "K2")
    _saved(layer)
    assert _fid_named(layer, "U") == 3, "premise: the save gave U the fid A had"
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "Old", "U", "W"], said
    assert said == [(False, [_RENUMBERED])], said


@pytest.mark.parametrize("change", ["an attribute", "a vertex"])
def test_fiberq_undo_refuses_a_line_of_a_geojson_file_whose_ids_a_later_change_may_have_moved_it_from(
        project, tmp_path, lay, change):
    """A placement tool adds A to a GeoJSON file whose lines Old, K1 and K2 carry the ids 10, 20 and 30, and QGIS
    reads A at 3. The user adds U1, U2 and U3 and saves, then changes an attribute of Old, or moves a vertex of it,
    and saves: that save too writes the file again in the order of the fids, and QGIS reads A at 0 and U3 at 3.
    FiberQ Undo of A removes nothing and says so, and the user's lines stay. It removed U3."""
    _manager, undo, iface = lay
    layer = _lines_with_ids(project, tmp_path, (10, 20, 30))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    for n in (1, 2, 3):
        _drawn_as(layer, "U%d" % n, _shape("LineString", -10.0 * n))
    _saved(layer)
    old = _fid_named(layer, "Old")
    if change == "an attribute":
        naziv = layer.fields().indexOf("naziv")
        _user_edit(layer, "Attribute changed", lambda: layer.changeAttributeValue(old, naziv, "Old2"))
    else:
        shape = QgsGeometry(layer.getFeature(old).geometry())
        assert shape.moveVertex(10.0, 55.0, 1)
        _user_edit(layer, "Vertex moved", lambda: layer.changeGeometry(old, shape))
    _saved(layer)
    assert _fid_named(layer, "U3") == 3, "premise: the save gave U3 the fid A had"
    said = _undone(undo, layer)
    kept = "Old2" if change == "an attribute" else "Old"
    assert _names(layer) == ["A", "K1", "K2", kept, "U1", "U2", "U3"], said
    assert said == [(False, [_RENUMBERED])], said


def test_fiberq_undo_removes_the_line_of_a_geojson_file_after_one_save_changed_an_attribute_and_deleted_a_later_line(
        project, tmp_path, lay):
    """A placement tool adds A to a GeoJSON file whose line Old carries no id, and the user adds U and saves. One
    save changes an attribute of Old and deletes U: it numbers again only the lines after A, and FiberQ reads
    whether the fids were 0, 1, 2 and so on before it at each of its two signals. FiberQ Undo removes A and nothing
    else, as FiberQ 1.7.0 did."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "GeoJSON")
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _drawn_as(layer, "U", _shape("LineString", -10.0))
    _saved(layer)
    old, tip = _fid_named(layer, "Old"), layer.fields().indexOf("tip")
    _user_edit(layer, "Attribute changed", lambda: layer.changeAttributeValue(old, tip, "edited"))
    _deleted(layer, "U")
    _saved(layer)
    said = _undone(undo, layer)
    assert said == [(True, ["Undone: Added A (Lines)"])], said
    assert _names(layer) == ["Old"]


def test_fiberq_undo_removes_the_line_a_placement_tool_saved_to_a_geojson_file_after_two_saves_that_deleted_later_lines(
        project, tmp_path, lay):
    """A placement tool adds A to a GeoJSON file whose line Old carries no id. The user adds U1 and U2 and saves,
    deletes U2 and saves, deletes U1 and saves: each save numbers again only the lines after A. FiberQ Undo removes
    A and nothing else, as FiberQ 1.7.0 did."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "GeoJSON")
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _drawn_as(layer, "U1", _shape("LineString", -10.0))
    _drawn_as(layer, "U2", _shape("LineString", -20.0))
    _saved(layer)
    for name in ("U2", "U1"):
        _deleted(layer, name)
        _saved(layer)
    said = _undone(undo, layer)
    assert said == [(True, ["Undone: Added A (Lines)"])], said
    assert _names(layer) == ["Old"]


def test_fiberq_undo_refuses_a_line_of_a_geojson_file_once_a_save_stopped_after_its_deletes(project, tmp_path, lay):
    """A placement tool adds A to a GeoJSON file whose line Old carries no id, and the user adds U1 and U2 and saves.
    A save deletes U2 and stops before its end (here QGIS's signal of the deletes alone), so FiberQ does not read the
    fids the file has after it. The user deletes U1 and saves. FiberQ Undo of A removes nothing and says so: it
    cannot tell which fids the file had before that save."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "GeoJSON")
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _drawn_as(layer, "U1", _shape("LineString", -10.0))
    _drawn_as(layer, "U2", _shape("LineString", -20.0))
    _saved(layer)
    layer.committedFeaturesRemoved.emit(layer.id(), [_fid_named(layer, "U2")])
    _deleted(layer, "U1")
    _saved(layer)
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "Old", "U2"], said
    assert said == [(False, [_RENUMBERED])], said


def test_fiberq_undo_removes_two_touching_lines_a_placement_tool_saved_together_to_a_geojson_file(
        project, tmp_path, lay):
    """A placement tool adds A and B, which starts where A ends, to a GeoJSON file in one save, and FiberQ Undo
    records each. Each takes the fid the commit listed for it, since the line read back there is that line: FiberQ
    Undo removes B, then A. Looked up by its shape, A would be B, the newest line within 1 mm of it."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "GeoJSON")
    a, b = QgsFeature(layer.fields()), QgsFeature(layer.fields())
    a.setGeometry(QgsGeometry.fromWkt(_shape("LineString", 0.0)))
    a["naziv"] = "A"
    b.setGeometry(QgsGeometry.fromWkt("LineString (20 0, 30 -10)"))
    b["naziv"] = "B"
    errors = OperationErrors("test", None)
    assert add_and_save(layer, [a, b], errors), errors.message()
    undo.record_add(layer, a)
    undo.record_add(layer, b)
    said = _undone(undo, layer)
    assert _names(layer) == ["Old"], said
    assert said == [(True, ["Undone: Added B (Lines)"]), (True, ["Undone: Added A (Lines)"])], said


@pytest.mark.parametrize("driver", ["GeoJSON", "ESRI Shapefile", "CSV", "GPKG", "memory"])
def test_keeps_file_ids_names_a_geojson_file_and_no_other_layer(project, tmp_path, driver):
    """The features of a GeoJSON file can carry "id" members, which QGIS reads as their fids; a shapefile, a CSV file,
    a GeoPackage and a memory layer number their features themselves."""
    from fiberq.utils.errors import keeps_file_ids
    assert keeps_file_ids(_lines(project, tmp_path, driver)) is (driver == "GeoJSON")


# ---------------------------------------------------------------------------
# a shapefile saved with Save Layer Edits, which keeps the layer in edit mode
# ---------------------------------------------------------------------------

def _kept_editing(layer):
    """The user saves the layer's edits with Save Layer Edits, which keeps the layer in edit mode."""
    assert layer.commitChanges(False), layer.commitErrors()
    assert layer.isEditable(), "premise: the layer is still in edit mode"


@pytest.mark.parametrize("variant", ["LineString", "Point", "subset filter"])
def test_fiberq_undo_removes_a_line_placed_on_a_shapefile_after_a_save_that_kept_editing_and_keeps_the_users_line(
        project, tmp_path, lay, variant):
    """The user deletes Old, the first of Old and K1 saved in a shapefile with no FiberQ ID column, and saves with
    Save Layer Edits, which keeps the layer in edit mode and, on QGIS 3.40 and 4.4, Old's record in the file. A
    placement tool adds B, lines or points, also on a layer with a filter, and its save, which ends the edit
    session, lists B at the fid after Old's record before QGIS packs the file. The user then adds U and saves: U
    takes that fid. FiberQ Undo removes B, and U stays. It recorded B at the fid listed, and removed U."""
    _manager, undo, iface = lay
    geometry = "Point" if variant == "Point" else "LineString"
    layer = _lines(project, tmp_path, "ESRI Shapefile", geometry, saved=(("Old", 50.0), ("K1", 60.0)))
    if variant == "subset filter":
        assert layer.setSubsetString('"naziv" IS NOT NULL')
    _deleted(layer, "Old")
    _kept_editing(layer)
    _placed_as(layer, undo, "B", _shape(geometry, -20.0))
    assert not layer.isEditable(), "premise: the placement's save ended the edit session"
    _drawn_as(layer, "U", _shape(geometry, -40.0))
    _saved(layer)
    assert _names(layer) == ["B", "K1", "U"], "premise: Old's delete was saved"
    said = _undone(undo, layer)
    assert _names(layer) == ["K1", "U"], said
    assert [answer for answer, _messages in said] == [True], said


@pytest.mark.parametrize("geometry", ["LineString", "Point"])
def test_fiberq_undo_after_a_save_that_kept_editing_removes_the_later_placement_and_refuses_the_earlier(
        project, tmp_path, lay, geometry):
    """A placement tool adds A to a shapefile holding Old and K1; the user deletes Old and saves with Save Layer
    Edits; the tool adds B, whose save ends the edit session, and QGIS packs the file, which gives A and B other
    fids; the user adds U and saves. FiberQ Undo removes B, then refuses A and says why, and U stays. It removed U
    for B."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", geometry, saved=(("Old", 50.0), ("K1", 60.0)))
    _placed_as(layer, undo, "A", _shape(geometry, 0.0))
    _deleted(layer, "Old")
    _kept_editing(layer)
    _placed_as(layer, undo, "B", _shape(geometry, -20.0))
    _drawn_as(layer, "U", _shape(geometry, -40.0))
    _saved(layer)
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "U"], said
    assert [answer for answer, _messages in said] == [True, False] and said[1][1] == [_RENUMBERED], said


def test_fiberq_undo_removes_two_lines_placed_in_one_save_on_a_shapefile_after_a_save_that_kept_editing(
        project, tmp_path, lay):
    """The user deletes Old, the first of Old and K1 saved in a shapefile, and saves with Save Layer Edits; a
    placement tool adds B1 and B2 in one save, which ends the edit session, and QGIS packs the file after the commit
    listed them: B2 is then at B1's listed fid. FiberQ Undo removes B2, then B1. It refused B2, whose listed fid no
    feature had, and removed B2 for B1."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0)))
    _deleted(layer, "Old")
    _kept_editing(layer)
    placed = []
    for name, y in (("B1", -20.0), ("B2", -30.0)):
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromWkt(_shape("LineString", y)))
        feature["naziv"] = name
        placed.append(feature)
    errors = OperationErrors("test", None)
    assert add_and_save(layer, placed, errors), errors.message()
    for feature in placed:
        undo.record_add(layer, feature)
    said = _undone(undo, layer)
    assert _names(layer) == ["K1"], said
    assert said == [(True, ["Undone: Added B2 (Lines)"]), (True, ["Undone: Added B1 (Lines)"])], said


@pytest.mark.parametrize("geometry", ["LineStringZ", "PointZ"])
def test_a_feature_a_placement_saves_with_the_users_session_on_a_shapefile_with_z_values_takes_its_saved_fid(
        project, tmp_path, geometry):
    """A placement tool saves its add, in 2D, with the edit session the user has open on a shapefile with z values,
    which stores it with z 0, and no save waits to be packed: the add carries the fid it was saved under, as on a
    2D shapefile."""
    from qgis.core import QgsWkbTypes
    layer = _lines(project, tmp_path, "ESRI Shapefile", geometry)
    assert QgsWkbTypes.hasZ(layer.wkbType()), "premise: the shapefile has z values"
    assert layer.startEditing()
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt(_shape(geometry, 0.0)))
    feature["naziv"] = "A"
    errors = OperationErrors("test", None)
    assert add_and_save(layer, [feature], errors), errors.message()
    assert feature.id() == _fid_named(layer, "A") == 1


@pytest.mark.parametrize("editing", [False, True])
def test_a_placement_reads_its_add_back_from_a_shapefile_only_when_it_saves_the_session_the_user_had_open(
        project, tmp_path, monkeypatch, editing):
    """A session a placement opens itself on a shapefile held no earlier save, so nothing waits to be packed, and
    its save reads nothing back; saving the edit session the user has open, it reads its add back once. The add
    carries the fid it was saved under either way."""
    import fiberq.utils.errors as errors_module
    reads = []
    read_back = errors_module._read_back
    monkeypatch.setattr(errors_module, "_read_back", lambda *args: reads.append(args) or read_back(*args))
    layer = _lines(project, tmp_path, "ESRI Shapefile")
    if editing:
        assert layer.startEditing()
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt(_shape("LineString", 0.0)))
    feature["naziv"] = "A"
    errors = OperationErrors("test", None)
    assert add_and_save(layer, [feature], errors), errors.message()
    assert len(reads) == (1 if editing else 0), reads
    assert feature.id() == _fid_named(layer, "A") == 1


def _dbf_records(layer, dbf=None):
    """How many records the DBF of ``layer``'s shapefile, or the DBF file ``dbf``, holds, the deleted ones a save
    left there included, as its header says: read from the file, not through QGIS."""
    if dbf is None:
        path = layer.dataProvider().dataSourceUri().split("|")[0]
        dbf = path[:-4] + ".dbf"
    with open(dbf, "rb") as handle:
        return struct.unpack("<I", handle.read(8)[4:8])[0]


@pytest.mark.parametrize("geometry, mode, then", [
    ("LineString", "disabled", "nothing"), ("Point", "disabled", "nothing"),
    ("LineString", "disabled", "U added"), ("Point", "disabled", "U added"),
    ("LineString", "disabled", "K1 deleted"),
    ("LineString", "buffered", "nothing"), ("LineString", "buffered", "U added")])
def test_fiberq_undo_removes_its_line_after_the_user_saved_a_delete_with_save_layer_edits_on_a_shapefile(
        project, tmp_path, lay, geometry, mode, then):
    """A placement tool adds A to a shapefile holding Old, K1 and K2; the user deletes Old and saves with Save Layer
    Edits, which keeps the layer in edit mode, and then nothing, or adds U, or deletes K1, again with Save Layer
    Edits; lines and points, also in a buffered transaction group. While the file still holds Old's record, as QGIS
    3.40 and 4.4 leave it until editing stops, A keeps its fid, and FiberQ Undo removes A. Where QGIS packed the
    file at Save Layer Edits, as QGIS 3.22 does, A has another fid, and FiberQ Undo refuses it and says why. It
    refused A in both."""
    _manager, undo, iface = lay
    with _transaction_mode(project, mode):
        layer = _lines(project, tmp_path, "ESRI Shapefile", geometry, saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
        _placed_as(layer, undo, "A", _shape(geometry, 0.0))
        _deleted(layer, "Old")
        _kept_editing(layer)
        if then == "U added":
            _drawn_as(layer, "U", _shape(geometry, -40.0))
            _kept_editing(layer)
        elif then == "K1 deleted":
            _deleted(layer, "K1")
            _kept_editing(layer)
        kept = sorted(_names(layer))
        held = _dbf_records(layer) > len(kept)
        said = _undone(undo, layer)
        if held:
            assert said == [(True, ["Undone: Added A (Lines)"])], said
            kept.remove("A")
        else:
            assert said == [(False, [_RENUMBERED])], said
        assert _names(layer) == kept, said


def _failed_save(layer, wkt, signals=True):
    """The user adds a feature of the shape ``wkt``, which ``layer`` cannot store, and saves: the save fails and
    leaves the layer in edit mode, and the user deletes that feature again. With ``signals`` False the data provider
    says nothing during the save."""
    bad = QgsFeature(layer.fields())
    bad.setGeometry(QgsGeometry.fromWkt(wkt))
    bad["naziv"] = "Bad"
    layer.addFeature(bad)
    provider = layer.dataProvider()
    provider.blockSignals(not signals)
    try:
        assert not layer.commitChanges() and layer.isEditable(), "premise: the save failed"
    finally:
        provider.blockSignals(False)
    _deleted(layer, "Bad")


@pytest.mark.parametrize("then", ["a save that stops editing", "Rollback Edits", "a save that fails",
                                  "a save that fails, with no signal"])
def test_fiberq_undo_refuses_its_line_once_qgis_packed_a_shapefile_after_save_layer_edits_and_keeps_the_users_line(
        project, tmp_path, lay, then):
    """A placement tool adds A to a shapefile holding Old, K1 and K2; the user adds U and saves, deletes Old and
    saves with Save Layer Edits, and then saves again, which stops editing, or rolls the session back, or saves and
    the save fails, which leaves the layer in edit mode: QGIS packs the file each time, and U takes A's fid. From
    that pack on FiberQ Undo's operation names nothing, and FiberQ Undo refuses A, says why, and U stays; with the
    layer in edit mode the step stays for a press after the save, as every refused step does. A pack the data
    provider does not signal is seen when FiberQ Undo is pressed."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    a = _fid_named(layer, "A")
    _drawn_as(layer, "U", _shape("LineString", -40.0))
    _saved(layer)
    _deleted(layer, "Old")
    _kept_editing(layer)
    if then == "a save that stops editing":
        _saved(layer)
    elif then == "Rollback Edits":
        assert layer.rollBack()
    else:
        _failed_save(layer, "Point (5 5)", signals=then == "a save that fails")
    assert _fid_named(layer, "U") == a, "premise: the pack gave U A's fid"
    if then != "a save that fails, with no signal":
        assert undo._undo_stack[-1].renumbered, "FiberQ Undo's operation still names A's fid after the pack"
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "K2", "U"], said
    assert said == [(False, [_RENUMBERED])] * (2 if then.startswith("a save that fails") else 1), said


def test_fiberq_undo_refuses_both_lines_once_qgis_packed_a_shapefile_after_two_saves_with_save_layer_edits(
        project, tmp_path, lay):
    """A placement tool adds A to a shapefile holding K0; the user adds K2 and saves, and a placement tool adds B.
    The user deletes K0 and saves with Save Layer Edits, deletes K2 and saves with Save Layer Edits again, and then
    saves, which stops editing: QGIS packs the file, and B takes A's fid. FiberQ Undo refuses B and A, says why for
    each, and removes nothing."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("K0", 50.0),))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    a = _fid_named(layer, "A")
    _drawn_as(layer, "K2", _shape("LineString", 60.0))
    _saved(layer)
    _placed_as(layer, undo, "B", _shape("LineString", 10.0))
    _deleted(layer, "K0")
    _kept_editing(layer)
    _deleted(layer, "K2")
    _kept_editing(layer)
    _saved(layer)
    assert _fid_named(layer, "B") == a, "premise: the pack gave B A's fid"
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "B"], said
    assert said == [(False, [_RENUMBERED])] * 2, said


#: A filter that every named feature passes: the data provider then counts the features that pass it alone.
_FILTER = '"naziv" IS NOT NULL'


@pytest.mark.parametrize("then", ["nothing", "U added"])
def test_fiberq_undo_removes_its_line_after_save_layer_edits_on_a_shapefile_with_a_filter(project, tmp_path, lay, then):
    """A placement tool adds A to a shapefile layer with a filter, holding Old, K1 and K2; the user deletes Old and
    saves with Save Layer Edits, and then nothing, or adds U and saves so again. While the file still holds Old's
    record, A keeps its fid, and FiberQ Undo removes A; where QGIS packed the file at Save Layer Edits, it refuses A
    and says why. It refused A in both, as the data provider, which counts the features that pass the filter only,
    did not count Old's record."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    assert layer.setSubsetString(_FILTER)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _deleted(layer, "Old")
    _kept_editing(layer)
    if then == "U added":
        _drawn_as(layer, "U", _shape("LineString", -40.0))
        _kept_editing(layer)
    kept = sorted(_names(layer))
    held = _dbf_records(layer) > len(kept)
    said = _undone(undo, layer)
    if held:
        assert said == [(True, ["Undone: Added A (Lines)"])], said
        kept.remove("A")
    else:
        assert said == [(False, [_RENUMBERED])], said
    assert _names(layer) == kept, said


@pytest.mark.parametrize("then", ["a save that stops editing", "Rollback Edits", "a save that fails"])
def test_fiberq_undo_refuses_its_line_once_qgis_packed_a_shapefile_with_a_filter_and_keeps_the_users_line(
        project, tmp_path, lay, then):
    """As above on a shapefile layer with a filter, whose data provider says nothing when QGIS packs the file: the
    user adds U and saves, deletes Old and saves with Save Layer Edits, and then saves again, which stops editing,
    or rolls the session back, or saves and the save fails, which leaves the layer in edit mode. QGIS packs the
    file each time, and U takes A's fid; FiberQ Undo refuses A, says why, and U stays. editingStopped tells FiberQ
    Undo of the first two packs; the third, which no signal tells, it sees when it is pressed."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    assert layer.setSubsetString(_FILTER)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    a = _fid_named(layer, "A")
    _drawn_as(layer, "U", _shape("LineString", -40.0))
    _saved(layer)
    _deleted(layer, "Old")
    _kept_editing(layer)
    if then == "a save that stops editing":
        _saved(layer)
    elif then == "Rollback Edits":
        assert layer.rollBack()
    else:
        _failed_save(layer, "Point (5 5)")
    assert _fid_named(layer, "U") == a, "premise: the pack gave U A's fid"
    said = _undone(undo, layer)
    assert _names(layer) == ["A", "K1", "K2", "U"], said
    assert said == [(False, [_RENUMBERED])] * (2 if then == "a save that fails" else 1), said


def _through_folder(project, tmp_path, layer):
    """``layer``'s shapefile opened again through its folder, as '<folder>|layername=lines', in its place."""
    project.removeMapLayer(layer.id())
    folder = QgsVectorLayer("%s|layername=lines" % tmp_path, "Lines", "ogr")
    assert folder.isValid() and folder.dataProvider().storageType() == "ESRI Shapefile", "premise: the folder opens"
    project.addMapLayer(folder)
    return folder


def _by_index(project, tmp_path, layer, how):
    """``layer``'s shapefile lines.shp opened again through its folder with no layer name, in its place: the folder
    alone, which opens its layer of index 0 ("the folder alone"), or '<folder>|layerid=0' ("its folder by index");
    or, once two copies of the file are written beside it, '<folder>|layerid=2', whichever of the three files has
    that index ("a folder of three by index"); or, once the file is renamed so that its name holds the separator of
    the fields of the folder's list of layers, 'li!!::!!nes', with a DBF file named as the part before it, 'li.dbf',
    written beside it, '<folder>|layerid=N' of the renamed file ("a name holding the separator"), also where that
    DBF file marks its record 1 deleted ("a name holding the separator, beside a deleted record"). The layer, and the
    DBF file of that index, as the folder opened alone lists its layers."""
    import shutil
    from qgis.core import QgsDataProvider
    project.removeMapLayer(layer.id())
    index = 0
    if how == "a folder of three by index":
        for copy in ("lines_b", "lines_c"):
            for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                if (tmp_path / ("lines" + suffix)).exists():
                    shutil.copy(str(tmp_path / ("lines" + suffix)), str(tmp_path / (copy + suffix)))
        index = 2
    separator = QgsDataProvider.sublayerSeparator()
    if how.startswith("a name holding the separator"):
        odd = "li" + separator + "nes"
        for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
            if (tmp_path / ("lines" + suffix)).exists():
                shutil.move(str(tmp_path / ("lines" + suffix)), str(tmp_path / (odd + suffix)))
        # a table named as the part of that name before the separator, whose records are all features', or whose
        # record 1 is marked deleted
        shutil.copy(str(tmp_path / (odd + ".dbf")), str(tmp_path / "li.dbf"))
        if how.endswith("a deleted record"):
            with open(str(tmp_path / "li.dbf"), "r+b") as table:
                _records, start, size = struct.unpack("<IHH", table.read(12)[4:12])
                table.seek(start + size)
                table.write(b"*")
    listing = QgsVectorLayer(str(tmp_path), "all", "ogr")
    names = {}
    for entry in listing.dataProvider().subLayers():
        fields = entry.split(separator)
        names[fields[0]] = separator.join(fields[1:-4])
    if how.startswith("a name holding the separator"):
        index = int([number for number, name in names.items() if name == odd][0])
    source = str(tmp_path) if how == "the folder alone" else "%s|layerid=%d" % (tmp_path, index)
    opened = QgsVectorLayer(source, "Lines", "ogr")
    assert opened.isValid() and opened.dataProvider().storageType() == "ESRI Shapefile", "premise: the folder opens"
    project.addMapLayer(opened)
    return opened, str(tmp_path / (names[str(index)] + ".dbf"))


class _CountedReads:
    """A file opened by the code under test, which notes the length of each of its reads in ``reads``."""

    def __init__(self, handle, reads):
        self.handle, self.reads = handle, reads

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.handle.close()

    def read(self, size=-1):
        data = self.handle.read(size)
        self.reads.append(len(data))
        return data

    def seek(self, *args):
        return self.handle.seek(*args)


@pytest.mark.parametrize("opened", ["its .shp file", "its folder", "a filter", "the folder alone",
                                    "its folder by index", "a folder of three by index",
                                    pytest.param("a name holding the separator", marks=pytest.mark.skipif(
                                        os.name == "nt", reason="no such file name on Windows"))])
def test_pack_pending_reads_the_deletion_mark_of_the_lowest_deleted_record_of_a_shapefile_alone(
        project, tmp_path, monkeypatch, opened):
    """New API: pack_pending(layer, low). The user deletes K1, the second of Old, K1 and K2 saved in a shapefile
    opened through its .shp file, through its folder, or with a filter, and saves with Save Layer Edits. While the
    file's DBF still marks K1's record deleted, as QGIS 3.40 and 4.4 leave it until editing stops, a pack waits for
    the lowest fid deleted, 1, read from the DBF's header and that record's first byte alone, with no feature read;
    record 0, Old's, is a feature's. Once the save that stops editing packs the file, K2's record is at fid 1, and
    nothing waits. QGIS 3.22 packs the file at Save Layer Edits. So too through the folder with no layer name: the
    folder alone, which opens its layer of index 0, and the folder by the layer's index, also the layer of index 2
    of a folder holding two copies of the file (_by_index), where the data provider's list of layers gives the
    name of the layer of that index; before, pack_pending found no DBF there and read the data provider. So too for
    a file whose name holds the separator of that list's fields, beside a DBF file named as the part of the name
    before it, whose records are all features': the name is every field of the entry between its index and its
    last four, where pack_pending took the field after the index alone and read that other file."""
    import fiberq.utils.errors as errors_module
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    dbf = str(tmp_path / "lines.dbf")
    if opened == "its folder":
        layer = _through_folder(project, tmp_path, layer)
    elif opened == "a filter":
        assert layer.setSubsetString(_FILTER)
    elif opened != "its .shp file":
        layer, dbf = _by_index(project, tmp_path, layer, opened)
    _deleted(layer, "K1")
    _kept_editing(layer)
    reads = []
    monkeypatch.setattr(errors_module, "open", lambda *args: _CountedReads(open(*args), reads), raising=False)
    if _dbf_records(layer, dbf) == 3:
        assert errors_module.pack_pending(layer, 1) is True
        assert reads == [12, 1], reads
        assert errors_module.pack_pending(layer, 0) is False
    _saved(layer)
    assert _dbf_records(layer, dbf) == 2, "premise: QGIS packed the file"
    assert errors_module.pack_pending(layer, 1) is False
    assert errors_module.pack_pending(layer, 2) is False


def test_pack_pending_reads_the_data_provider_where_it_finds_no_dbf_file_to_read(project, tmp_path, monkeypatch):
    """New API: pack_pending(layer, low). Where pack_pending finds no DBF file for a shapefile, a zipped one say, the
    data provider says whether a pack waits, as it counts more features than it reads while the file still holds the
    record of a feature a save deleted: it waits after the user deleted K1 and saved with Save Layer Edits, where
    QGIS 3.40 and 4.4 leave K1's record in the file until editing stops, and no longer once the file is packed."""
    import fiberq.utils.errors as errors_module
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    monkeypatch.setattr(errors_module, "_dbf_file", lambda *_args: None)
    _deleted(layer, "K1")
    _kept_editing(layer)
    assert errors_module.pack_pending(layer, 1) is (_dbf_records(layer) == 3)
    _saved(layer)
    assert errors_module.pack_pending(layer, 1) is False


def test_fiberq_undo_removes_its_line_after_save_layer_edits_on_a_shapefile_opened_through_its_folder(
        project, tmp_path, lay):
    """A placement tool adds A to a shapefile opened through its folder, holding Old, K1 and K2; the user deletes K1
    and saves with Save Layer Edits. While the file still holds K1's record, as QGIS 3.40 and 4.4 leave it until
    editing stops, A keeps its fid, and FiberQ Undo removes A; where QGIS packed the file at Save Layer Edits, as
    QGIS 3.22 does, it refuses A and says why."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    layer = _through_folder(project, tmp_path, layer)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _deleted(layer, "K1")
    _kept_editing(layer)
    kept = sorted(_names(layer))
    held = _dbf_records(layer, str(tmp_path / "lines.dbf")) > len(kept)
    said = _undone(undo, layer)
    if held:
        assert said == [(True, ["Undone: Added A (Lines)"])], said
        kept.remove("A")
    else:
        assert said == [(False, [_RENUMBERED])], said
    assert _names(layer) == kept, said


@pytest.fixture
def pack_warnings():
    """The warnings logged as FiberQ reads whether a shapefile waits for its pack, read off the logger of
    fiberq.utils.errors: FiberQ's loggers do not propagate, so caplog never sees them."""
    import logging

    from fiberq.utils import errors
    lines = []

    class Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Lines(logging.WARNING)
    errors.logger.addHandler(handler)
    yield lines
    errors.logger.removeHandler(handler)


@pytest.mark.parametrize("filtered", [False, True], ids=["no filter", "a filter"])
@pytest.mark.parametrize("opened", ["the folder alone", "its folder by index", "a folder of three by index",
                                    pytest.param("a name holding the separator", marks=pytest.mark.skipif(
                                        os.name == "nt", reason="no such file name on Windows")),
                                    pytest.param("a name holding the separator, beside a deleted record",
                                                 marks=pytest.mark.skipif(
                                                     os.name == "nt", reason="no such file name on Windows"))])
def test_fiberq_undo_removes_its_line_after_save_layer_edits_on_a_shapefile_opened_through_its_folder_by_index(
        project, tmp_path, lay, pack_warnings, undo_warnings, opened, filtered):
    """As above, on the shapefile opened through its folder with no layer name: the folder alone, which opens its
    layer of index 0, or the folder by the layer's index, also the layer of index 2 of a folder holding two copies
    of the file (_by_index); with a filter on the layer or none. While the file still holds K1's record, FiberQ Undo
    removes A, and nothing is logged; where QGIS packed the file at Save Layer Edits, as QGIS 3.22 does, it refuses
    A and says why. Before, FiberQ found no DBF file for such a source: it read the whole file at each save and
    FiberQ Undo while the pack waited, and with a filter it took the file for packed, so that FiberQ Undo refused A,
    and logged that it found no DBF file beside the folder. So too for a file whose name holds the separator of the
    fields of the folder's list of layers, beside a DBF file named as the part of the name before it, whose records
    are all features', or whose record 1 is marked deleted (_by_index). pack_pending read that other file: where
    its records are all features', FiberQ Undo refused A while the file still held K1's record, and where it marks
    record 1 deleted and QGIS packed the file at Save Layer Edits, pack_pending took the file for one still waiting
    for its pack."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", saved=(("Old", 50.0), ("K1", 60.0), ("K2", 70.0)))
    layer, dbf = _by_index(project, tmp_path, layer, opened)
    if filtered:
        assert layer.setSubsetString(_FILTER)
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    _deleted(layer, "K1")
    _kept_editing(layer)
    kept = sorted(_names(layer))
    held = _dbf_records(layer, dbf) > len(kept)
    said = _undone(undo, layer)
    if held:
        assert said == [(True, ["Undone: Added A (Lines)"])], said
        kept.remove("A")
    else:
        assert said == [(False, [_RENUMBERED])], said
    assert _names(layer) == kept, said
    assert pack_warnings == [] and undo_warnings == [], (pack_warnings, undo_warnings)


def _change_type(layer, fid, target, monkeypatch, undo):
    """Change element type moves the feature ``fid`` of ``layer`` to ``target``: FiberQPlugin._change_element_type
    itself, with only the target layer's lookup replaced, telling ``undo`` where the feature went."""
    import fiberq.main_plugin as mp
    plugin = mp.FiberQPlugin.__new__(mp.FiberQPlugin)
    plugin.iface = undo.iface
    plugin.undo_manager = undo
    monkeypatch.setattr(mp, "_ensure_element_layer_with_style", lambda _plugin, _name: target)
    mp.FiberQPlugin._change_element_type(plugin, layer, fid, target.name())


def _tb(project):
    """The element layer TB, in memory."""
    target = QgsVectorLayer("Point?crs=EPSG:3857&field=naziv:string(20)&field=tip:string(20)", "TB", "memory")
    project.addMapLayer(target)
    return target


@pytest.mark.parametrize("then", ["a save that fails", "a save that fails, with no signal", "kept editing"])
def test_fiberq_undo_keeps_the_users_point_change_element_type_moved_after_save_layer_edits_on_a_shapefile(
        project, tmp_path, lay, monkeypatch, then):
    """A placement tool adds E to a point shapefile holding O-1 and O-2; the user adds U and saves, deletes O-1 and
    saves with Save Layer Edits, and then saves and the save fails, which packs the file and leaves the layer in edit
    mode, also with no signal from the data provider, or keeps editing (QGIS 3.22 packed the file at Save Layer
    Edits); U then has E's fid. Change element type moves U to TB, and the user saves. FiberQ Undo refuses E, which
    the pack gave another fid, says why, and U stays in TB."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, "ESRI Shapefile", "Point", saved=(("O-1", 50.0), ("O-2", 60.0)))
    target = _tb(project)
    _placed_as(layer, undo, "E", _shape("Point", 0.0))
    _drawn_as(layer, "U", _shape("Point", -40.0))
    _saved(layer)
    _deleted(layer, "O-1")
    _kept_editing(layer)
    if then != "kept editing":
        _failed_save(layer, "LineString (0 0, 1 1)", signals=then == "a save that fails")
    _change_type(layer, _fid_named(layer, "U"), target, monkeypatch, undo)
    _saved(layer)
    assert _names(target) == ["U"], "premise: Change element type moved U to TB"
    said = _undone(undo, layer)
    assert _names(target) == ["U"] and _names(layer) == ["E", "O-2"], said
    assert said == [(False, [_RENUMBERED])], said


def _pack_receivers(layer):
    """How many slots ``layer``'s editingStopped and afterCommitChanges, and its data provider's dataChanged, have:
    what FiberQ Undo connects to follow the pack of a shapefile."""
    provider = layer.dataProvider()
    return (layer.receivers(layer.editingStopped), layer.receivers(layer.afterCommitChanges),
            provider.receivers(provider.dataChanged))


@pytest.mark.parametrize("driver, followed", [("ESRI Shapefile", (1, 1, 1)), ("CSV", (0, 0, 0)), ("GPKG", (0, 0, 0))],
                         ids=["ESRI Shapefile", "CSV", "GPKG"])
def test_fiberq_undo_follows_the_pack_of_a_shapefile_it_names_a_feature_of_by_fid_until_it_is_cleared(
        project, tmp_path, lay, driver, followed):
    """A placement tool adds A to a file with no FiberQ ID column. FiberQ Undo follows when QGIS packs a shapefile
    while an operation on its lists names A; a CSV file and a GeoPackage are not packed, and nothing of that is
    followed there. Once the lists are cleared, nothing is."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver)
    before = _pack_receivers(layer)

    def followed_now():
        return tuple(now - was for now, was in zip(_pack_receivers(layer), before))
    _placed_as(layer, undo, "A", _shape("LineString", 0.0))
    assert followed_now() == followed
    undo.clear()
    assert followed_now() == (0, 0, 0)


@pytest.mark.parametrize("driver", ["ESRI Shapefile", "GeoJSON", "CSV", "GPKG", "memory"])
def test_fiberq_undo_removes_a_point_change_element_type_moved_out_of_a_layer_with_no_fiberq_id_column(
        project, tmp_path, lay, monkeypatch, driver):
    """A placement tool adds E to a point layer holding O-1 and O-2, with no FiberQ ID column and not in edit mode;
    Change element type moves E to TB and saves the delete of E: FiberQ Undo removes E from TB. In a shapefile, a
    GeoJSON or a CSV file that save gives up every place at E's fid or above, and it gave E's up before Change
    element type told FiberQ Undo where E went, so FiberQ Undo refused E. A GeoPackage and a memory layer keep their
    fids at such a save."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver, "Point", saved=(("O-1", 50.0), ("O-2", 60.0)))
    target = _tb(project)
    _placed_as(layer, undo, "E", _shape("Point", 0.0))
    _change_type(layer, _fid_named(layer, "E"), target, monkeypatch, undo)
    assert not layer.isEditable() and _names(target) == ["E"], "premise: Change element type moved E to TB"
    said = _undone(undo, layer)
    assert said == [(True, ["Undone: Added E (Lines)"])], said
    assert _names(target) == [] and _names(layer) == ["O-1", "O-2"], said


@pytest.mark.parametrize("driver", ["ESRI Shapefile", "GeoJSON", "CSV"])
def test_fiberq_undo_refuses_the_point_placed_after_one_change_element_type_moved_and_removes_the_moved_one(
        project, tmp_path, lay, monkeypatch, driver):
    """A placement tool adds E and then E2 to a point layer with no FiberQ ID column; Change element type moves E to
    TB, and the save of E's delete gives E2 E's fid. FiberQ Undo refuses E2, says why, and then removes E from TB.
    It refused E too."""
    _manager, undo, iface = lay
    layer = _lines(project, tmp_path, driver, "Point", saved=(("O-1", 50.0), ("O-2", 60.0)))
    target = _tb(project)
    _placed_as(layer, undo, "E", _shape("Point", 0.0))
    _placed_as(layer, undo, "E2", _shape("Point", 10.0))
    _change_type(layer, _fid_named(layer, "E"), target, monkeypatch, undo)
    said = _undone(undo, layer)
    assert said == [(False, [_RENUMBERED]), (True, ["Undone: Added E (Lines)"])], said
    assert _names(target) == [] and _names(layer) == ["E2", "O-1", "O-2"], said


# ---------------------------------------------------------------------------
# the Objects tools
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("storage", STORAGES)
def test_undoing_an_object_left_in_the_users_session_removes_that_object(project, tmp_path, storage):
    """The Objects tools add into the user's open session and leave it unsaved (``add_and_save`` with
    ``save_open_session=False``), then record the add (``tools/object_tools.py``). A saved building that shares a
    wall with the new one is 0 from it, and FiberQ Undo deleted the saved building."""
    mem = QgsVectorLayer("Polygon?crs=EPSG:3857&field=naziv:string&field=fiberq_uuid:string", "Objects", "memory")
    saved = QgsFeature(mem.fields())
    saved.setGeometry(QgsGeometry.fromWkt("Polygon ((0 0, 10 0, 10 10, 0 10, 0 0))"))
    saved["naziv"], saved["fiberq_uuid"] = "B-saved", "u-saved"
    assert mem.dataProvider().addFeatures([saved])[0]
    layer = mem
    if storage == "gpkg":
        path = str(tmp_path / "objects.gpkg")
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName, options.layerName = "GPKG", "Objects"
        written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
        assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
        layer = QgsVectorLayer(f"{path}|layername=Objects", "Objects", "ogr")
        assert layer.isValid()
    project.addMapLayer(layer)
    assert layer.startEditing()
    new = QgsFeature(layer.fields())
    new.setGeometry(QgsGeometry.fromWkt("Polygon ((10 0, 20 0, 20 10, 10 10, 10 0))"))
    new["naziv"], new["fiberq_uuid"] = "B-new", "u-new"
    errors = OperationErrors("test", None)
    assert add_and_save(layer, [new], errors, save_open_session=False), errors.message()
    undo = FiberQUndoManager(_Iface())
    undo.record_add(layer, new)
    assert undo.undo() is True
    assert _names(layer) == ["B-saved"]
    assert layer.isEditable(), "the user's session was closed for them"
    layer.rollBack()
