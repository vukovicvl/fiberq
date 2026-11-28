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
recorded by its temporary id, and at undo time the record's ``fiberq_uuid`` checks that the fid still names the
feature recorded, and finds it when the session was saved in between.

Driven through the plugin's own Lay cable (``CableManager.lay_cable``, the picker and the message boxes replaced),
on memory layers and GeoPackages in EPSG:3857.
"""
import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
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
    """The cable layer Kablovi_podzemni holding ``saved`` [(wkt, name, uuid)], in memory or in a GeoPackage."""
    mem = QgsVectorLayer(CABLE_URI, "Kablovi_podzemni", "memory")
    assert mem.dataProvider().addFeatures([_cable(mem, *row) for row in saved])[0]
    layer = mem
    if storage == "gpkg":
        path = str(tmp_path / "cables.gpkg")
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName, options.layerName = "GPKG", "Kablovi_podzemni"
        written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
        assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
        layer = QgsVectorLayer(f"{path}|layername=Kablovi_podzemni", "Kablovi_podzemni", "ogr")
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
    the record's fiberq_uuid finds the cable under its saved fid."""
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
