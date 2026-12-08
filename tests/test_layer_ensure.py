"""The functions that find or make a FiberQ layer or layer group, run on memory layers and GeoPackages.

Before they write, many of FiberQ's tools ask for their layer: ``LayerManager``'s ``ensure_*`` methods give the
poles, optical slacks, manholes and pipe layers and the pipe and drawing groups, and module functions give the
layers of Create Service Area, Draw region, the object tools and Change element type. Of the earlier tests that
check these functions, ``test_uuid_creation_invariant.py`` checks that some of them (and the managers' own
copies) give a new layer the identity column, ``test_schema_parity.py`` checks the field lists against the
schema, and ``test_service_area_measure.py`` measures what Create Service Area and Draw region write into a
Service Area layer already in the project. None of them runs a ``LayerManager`` method, hands a function a layer
under a legacy name or of another geometry, or calls one twice.
Over them this file adds what "ensure" promises:

- a first call makes one layer, with the identity column once, and a second call changes nothing;
- a layer under its current name or a legacy one ("Stubovi", "OKNA", "PE cevi", "Rejon", "Objekti", ...) is
  reused with its feature and values, and renamed where the code says so; a layer of another geometry under such
  a name is left alone;
- in a GeoPackage, a layer under a name the schema takes for the element's layer ("Nastavci", "Patch Panel") is the
  one Change element type and Place element write into, so the element stays in the project's file, and an Objects
  layer of polygons with Z or curves is reused;
- an element in a layer under such a name is an element: Smart selection takes it and Lay cable lays a cable from
  it, whether Place element put it there, Change element type moved it there or it was there already, Draw route
  snaps to it, and Change element type takes its layer and offers the element's own type first; an optical slack
  or fiber break layer is still none of them, and Draw route snaps to no other point layer either;
- beside a memory layer under the exact name, as a project saved after WP5-FU-37 keeps one, the layer saved in a
  file is the one Change element type and Place Joint Closure write into, also in a project read back from its
  file, and a layer whose provider cannot add features is never taken over the exact name;
- the legacy groups "CEVI" and "Crteži" are renamed, not doubled, and an empty group is found like a full one;
- the Manholes layer and the Pipes group go to the top of the layer tree, and the Manholes and pipe layers to the
  top of a custom rendering order;
- the two copies of the region function (Create Service Area's and Draw region's) and of the objects function
  reuse each other's layer and make the same one;
- a new layer takes the map canvas's CRS, the manholes style is applied once, and Change element type draws a
  new joint closure layer with a red diamond.

Never a roster: a field list is only compared with itself before and after a call, or with the layer the other
live copy makes.

The functions run as the tools call them, with ``CoreIface`` for QGIS's ``iface`` (a map canvas in EPSG:3857)
and no plugin object (the manholes style has its own test), in a project emptied before and after each test.
Change element type runs on a plugin whose managers are wired as the plugin wires them, and Place element on a map
canvas of its own, with its placement dialog answered at once. Smart selection and Lay cable run on such a plugin
with a map canvas of their own, and the cable picker is answered at once. So do Draw route, with its route type
answered at once, and Route correction, with its findings dialog replaced; Change element type's type dialog is
answered with the type it offers first, and Place Joint Closure's name dialog at once. One test writes the project
to a file and reads it back, and clears the project afterwards.
Both region copies end in a message box when they fail, and offscreen a message box waits for a click that never
comes: the boxes are answered at once, and the region cases assert that none came.

Known defects are expected failures, strict, each naming its follow-up; the fix removes the marker. Each marked
test raises its own exception for the defect alone, so a premise that fails is a plain failure, never the
expected one. QGIS 4.0's layer-tree nodes are false when they hold nothing, so five markers apply only where the
bindings say so (``NODES_CAN_BE_FALSE``).
"""
import gc
import os

import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
                       QgsLayerTree, QgsLayerTreeNode, QgsPointXY, QgsRectangle, QgsSimpleMarkerSymbolLayer,
                       QgsSimpleMarkerSymbolLayerBase, QgsSvgMarkerSymbolLayer, QgsVectorFileWriter, QgsVectorLayer)
from qgis.gui import QgsMapCanvas, QgsMapMouseEvent
from qgis.PyQt.QtCore import QEvent, QPoint, Qt
from qgis.PyQt.QtWidgets import QDialog

from support.core_env import (Core, CoreIface, canvas_not_rendering, clean_project, empty_project, memory_layer,
                              patch_cable_picker, record_message_boxes, sqlite_rows, tree_rows, wired_plugin)

from fiberq.core import layer_manager
from fiberq.models.schema import canonical_layer_name
from fiberq.tools import element_tool, extension_tool, route_tool
from fiberq.tools.select_tool import SmartMultiSelectTool
from fiberq.utils import legacy_bridge
from fiberq.utils.errors import OperationErrors, add_and_save
from fiberq.utils.uuid_utils import FIBERQ_UUID_ALIAS

UUID = "fiberq_uuid"

#: QGIS 4.0's bindings give layer-tree nodes ``__len__`` (their number of children) and no ``__bool__``, so there
#: an empty group and every layer node are false, and FiberQ's ``if not group`` takes them as missing. 3.22, 3.40
#: and 3.44 have neither, 4.2 has both (measured). Read from the bindings, not from a version number.
NODES_CAN_BE_FALSE = hasattr(QgsLayerTreeNode, "__len__") and not hasattr(QgsLayerTreeNode, "__bool__")

#: A polygon for the region and objects layers.
SQUARE = "POLYGON((0 0, 10 0, 10 10, 0 10, 0 0))"


class SecondCallChanged(AssertionError):
    """A second call of an ensure function changed the project, and no known defect accounts for the change."""


class AliasAddedOnSecondCall(AssertionError):
    """WP5-FU-36: Create Service Area's copy made the identity column without its alias, and its second call added
    the alias and changed nothing else."""


class LayerNotReused(AssertionError):
    """WP5-FU-37: a layer the plugin recognises elsewhere (one of three legacy spellings the schema declares, or
    an Objects layer whose polygons have Z or M alone, or curves) was not reused, and a second layer was made beside
    it."""


class EmptyGroupTakenAsMissing(AssertionError):
    """WP5-FU-35: on QGIS 4.0 an empty group was taken as missing, and another group was made beside it."""


class TwoPipesGroups(AssertionError):
    """WP5-FU-38: with both a "CEVI" and a "Pipes" group, "CEVI" was renamed to a second "Pipes"."""


class NotMovedToTop(AssertionError):
    """WP5-FU-35: the layer or group was not moved to the top of the layer tree."""


class CopiesDiffer(AssertionError):
    """WP5-FU-36: the two copies of the function gave the identity column different aliases."""


class CustomOrderNotUpdated(AssertionError):
    """WP5-FU-35: on QGIS 4.0 the Manholes layer did not go to the top of the custom rendering order."""


class JointClosureNotDiamond(AssertionError):
    """WP5-FU-5: Change element type drew a new joint closure layer as a red circle, not a red diamond."""


_REGION_ALIAS = pytest.mark.xfail(
    strict=True, raises=AliasAddedOnSecondCall,
    reason="WP5-FU-36: Create Service Area's copy makes fiberq_uuid without its alias, and the next call adds it; "
           "the v1.8.0 fix removes this marker")
_SUBGROUP_TWICE = pytest.mark.xfail(
    NODES_CAN_BE_FALSE, strict=True, raises=EmptyGroupTakenAsMissing,
    reason="WP5-FU-35: on QGIS 4.0 the empty Joint Closures subgroup is taken as missing, so a second call adds "
           "another; the v1.8.0 fix removes this marker")


@pytest.fixture
def project(qgis_app):
    with clean_project() as prj:
        yield prj


@pytest.fixture(autouse=True)
def said(monkeypatch):
    """The texts of the message boxes the code raised. Both region copies end in ``QMessageBox.critical`` when
    they fail (``core/layer_manager.py`` and ``utils/legacy_bridge.py``, ``_ensure_region_layer``)."""
    return record_message_boxes(monkeypatch)


def _ensure(key):
    """Call the function behind ``key`` as its tool calls it; return what it gives back."""
    manager = layer_manager.LayerManager(CoreIface(), None)
    core = Core(CoreIface())
    calls = {
        "poles": manager.ensure_poles_layer,
        "slack": manager.ensure_slack_layer,
        "manholes": manager.ensure_manholes_layer,
        "pe_pipes": lambda: manager.ensure_pipe_layer("PE cevi"),
        "transition_pipes": lambda: manager.ensure_pipe_layer("Prelazne cevi"),
        "pipes_group": manager.ensure_pipes_group,
        "drawings_group": lambda: manager.ensure_drawings_group("Joint Closures"),
        "region_lm": lambda: layer_manager._ensure_region_layer(core),
        "region_lb": lambda: legacy_bridge._ensure_region_layer(core),
        "objects_lm": lambda: layer_manager._ensure_objects_layer(core),
        "objects_lb": lambda: legacy_bridge._ensure_objects_layer(core),
        "element_odf": lambda: layer_manager._ensure_element_layer_with_style(core, "ODF"),
        "joint_closures": lambda: layer_manager._ensure_element_layer_with_style(core, "Joint Closures"),
        "patch_panel": lambda: layer_manager._ensure_element_layer_with_style(core, "Patch panel"),
    }
    return calls[key]()


def _names(project):
    return sorted(layer.name() for layer in project.mapLayers().values())


def _top_rows(project):
    """The top level of the layer tree, as ``tree_rows`` gives it."""
    return [row for row in tree_rows(project.layerTreeRoot()) if not row.startswith(" ")]


def _snapshot(project):
    """Everything a call may change: the layer tree (groups by name, layers by id, nested) and each layer."""
    return {"tree": _tree(project.layerTreeRoot()),
            "layers": {layer_id: _layer_snapshot(layer) for layer_id, layer in project.mapLayers().items()}}


def _tree(node):
    out = []
    for child in node.children():
        if QgsLayerTree.isGroup(child):
            out.append(("group", child.name(), _tree(child)))
        else:
            out.append(("layer", child.layerId()))
    return out


def _changes(before, after):
    """What differs between two snapshots: the tree, a layer added or removed, or a property of a layer."""
    changes = [] if before["tree"] == after["tree"] else ["tree %r -> %r" % (before["tree"], after["tree"])]
    for layer_id in sorted(set(before["layers"]) | set(after["layers"])):
        old, new = before["layers"].get(layer_id), after["layers"].get(layer_id)
        if old is None or new is None:
            changes.append("%s %s" % ((new or old)["name"], "added" if old is None else "removed"))
        else:
            changes.extend("%s %s %r -> %r" % (old["name"], name, old[name], new[name])
                           for name in old if old[name] != new[name])
    return changes


def _layer_snapshot(layer):
    """A layer's name, fields with their aliases, styles, renderer type, number of symbol layers, labels on or off
    and number of features; never a size or a unit."""
    renderer = layer.renderer()
    symbol = renderer.symbol() if renderer is not None and hasattr(renderer, "symbol") else None
    return {
        "name": layer.name(),
        "fields": [(field.name(), layer.attributeAlias(index)) for index, field in enumerate(layer.fields())],
        "styles": list(layer.styleManager().styles()),
        "renderer": renderer.type() if renderer is not None else None,
        "symbol_layers": symbol.symbolLayerCount() if symbol is not None else None,
        "labels": layer.labelsEnabled(),
        "features": layer.featureCount(),
    }


def _layer_build(layer):
    """What _layer_snapshot leaves out of a layer: each field's type, length and precision, the geometry type, the CRS
    and the symbol's opacity."""
    renderer = layer.renderer()
    symbol = renderer.symbol() if renderer is not None and hasattr(renderer, "symbol") else None
    return {
        "fields": [(field.name(), field.typeName(), field.length(), field.precision()) for field in layer.fields()],
        "geometry": layer.wkbType(),
        "crs": layer.crs().authid(),
        "opacity": symbol.opacity() if symbol is not None else None,
    }


def _rows(layer):
    """Each feature of a layer as (geometry WKT, attribute values)."""
    return [(feature.geometry().asWkt(), feature.attributes()) for feature in layer.getFeatures()]


# ---------------------------------------------------------------------------
# A first call, and a second one
# ---------------------------------------------------------------------------

#: What a first call makes in an empty project: the layer's name, or the layer tree for the two groups.
FIRST = {
    "poles": "Poles",
    "slack": "Optical slacks",
    "manholes": "Manholes",
    "pe_pipes": "PE pipes",
    "transition_pipes": "Transition pipes",
    "pipes_group": ["G:Pipes"],
    "drawings_group": ["G:Drawings", "  G:Joint Closures"],
    "region_lm": "Service Area",
    "region_lb": "Service Area",
    "objects_lm": "Objects",
    "objects_lb": "Objects",
    "element_odf": "ODF",
}

_SECOND_CALL_MARKS = {"region_lm": _REGION_ALIAS, "drawings_group": _SUBGROUP_TWICE}


@pytest.mark.parametrize("key", [pytest.param(key, marks=_SECOND_CALL_MARKS.get(key, ())) for key in FIRST])
def test_a_first_call_makes_one_layer_and_a_second_call_changes_nothing(project, said, key):
    first = _ensure(key)
    assert said == [], "a message box came up: %s" % said
    assert first is not None, "the first call made nothing"
    if isinstance(FIRST[key], list):
        assert tree_rows(project.layerTreeRoot()) == FIRST[key]
        assert _names(project) == []
    else:
        assert list(project.mapLayers()) == [first.id()]
        assert first.name() == FIRST[key]
        assert first.fields().names().count(UUID) == 1
    before = _snapshot(project)
    built = None if isinstance(FIRST[key], list) else _layer_build(first)
    second = _ensure(key)
    after = _snapshot(project)
    assert said == [], "a message box came up: %s" % said
    assert second is not None, "the second call gave nothing back"
    same = second.name() == first.name() if isinstance(FIRST[key], list) else second.id() == first.id()
    changes = _changes(before, after) if same else ["it gave back another one"] + _changes(before, after)
    if changes and key == "region_lm":
        # WP5-FU-36's change and nothing else: on the layer given back, the identity column gains its alias.
        assert same and after["tree"] == before["tree"] and list(after["layers"]) == [first.id()], changes
        old, new = before["layers"][first.id()], after["layers"][first.id()]
        assert [name for name in old if old[name] != new[name]] == ["fields"], changes
        assert [f for f in old["fields"] if f[0] != UUID] == [f for f in new["fields"] if f[0] != UUID], changes
        assert dict(old["fields"])[UUID] == "" and dict(new["fields"])[UUID] == FIBERQ_UUID_ALIAS, changes
        assert _layer_build(first) == built, "the second call also changed %s" % (_layer_build(first),)
        raise AliasAddedOnSecondCall("the second call gave %s the alias %r" % (UUID, dict(new["fields"])[UUID]))
    if changes and key == "drawings_group":
        # WP5-FU-35's change on QGIS 4.0 and nothing else: a second empty Joint Closures subgroup under Drawings.
        assert same and after["layers"] == before["layers"], changes
        assert after["tree"] == [("group", "Drawings", [("group", "Joint Closures", [])] * 2)], changes
        assert second is project.layerTreeRoot().children()[0].children()[1], "the second call gave back another group"
        raise EmptyGroupTakenAsMissing("the second call added another empty Joint Closures subgroup")
    if changes:
        raise SecondCallChanged("the second call of %s changed the project: %s" % (key, "; ".join(changes)))


# ---------------------------------------------------------------------------
# A layer the project already holds
# ---------------------------------------------------------------------------

#: A layer under a current or legacy name the function looks for: id -> (key, geometry, name, fields, row WKT,
#: row values, its name after the call). The region copies rename "Rejon", and the pipe layers take their English
#: names (``utils/field_aliases.set_pipe_layer_alias``); the others keep theirs.
REUSED = {
    "poles_stubovi": ("poles", "Point", "Stubovi", ("tip", "visina:double"), "POINT(10 20)",
                      {"tip": "drveni", "visina": 9.0}, "Stubovi"),
    "manholes_okna": ("manholes", "Point", "OKNA", ("broj_okna",), "POINT(30 40)", {"broj_okna": "O-1"}, "OKNA"),
    "manholes_okna_space": ("manholes", "Point", "OKNA ", ("broj_okna",), "POINT(30 40)", {"broj_okna": "O-1"},
                            "OKNA "),
    "slack_opticke_rezerve": ("slack", "Point", "Opticke_rezerve", ("duzina_m:double",), "POINT(1 1)",
                              {"duzina_m": 20.0}, "Opticke_rezerve"),
    "slack_singular": ("slack", "Point", "Optical slack", ("duzina_m:double",), "POINT(1 1)", {"duzina_m": 15.0},
                       "Optical slack"),
    "pe_cevi": ("pe_pipes", "LineString", "PE cevi", ("materijal",), "LINESTRING(0 0, 50 0)", {"materijal": "PE"},
                "PE pipes"),
    "prelazne_cevi": ("transition_pipes", "LineString", "Prelazne cevi", ("materijal",), "LINESTRING(0 0, 0 50)",
                      {"materijal": "PVC"}, "Transition pipes"),
    "rejon_lm": ("region_lm", "Polygon", "Rejon", ("name",), SQUARE, {"name": "R1"}, "Service Area"),
    "rejon_lb": ("region_lb", "Polygon", "Rejon", ("name",), SQUARE, {"name": "R1"}, "Service Area"),
    "objekti_lm": ("objects_lm", "Polygon", "Objekti", ("tip",), SQUARE, {"tip": "stambeni"}, "Objekti"),
    "objekti_lb": ("objects_lb", "Polygon", "Objekti", ("tip",), SQUARE, {"tip": "stambeni"}, "Objekti"),
    "objekti_multipolygon": ("objects_lm", "MultiPolygon", "Objekti", ("tip",),
                             "MULTIPOLYGON(((0 0, 10 0, 10 10, 0 10, 0 0)))", {"tip": "stambeni"}, "Objekti"),
    "element_odf": ("element_odf", "Point", "ODF", ("naziv",), "POINT(5 5)", {"naziv": "ODF-1"}, "ODF"),
}


@pytest.mark.parametrize("case", list(REUSED))
def test_a_layer_under_a_current_or_legacy_name_is_reused(project, said, case):
    key, geometry, name, fields, wkt, values, name_after = REUSED[case]
    held = memory_layer(project, geometry, name, [(wkt, values)], fields)
    got = _ensure(key)
    assert said == [], "a message box came up: %s" % said
    assert got is not None and got.id() == held.id(), "a second layer was made: %s" % _names(project)
    assert len(project.mapLayers()) == 1
    assert got.name() == name_after
    assert got.featureCount() == 1
    feature = next(got.getFeatures())
    assert {field: feature[field] for field in values} == values
    assert got.fields().names().count(UUID) == 1
    before = _snapshot(project)
    _ensure(key)
    changes = _changes(before, _snapshot(project))
    if changes:
        raise SecondCallChanged("the second call of %s changed the project: %s" % (key, "; ".join(changes)))


#: A layer under a name or geometry the plugin recognises elsewhere, which the function missed until v1.8.0
#: (WP5-FU-37): three of the schema's legacy spellings (``models/schema.LAYER_NAME_ALIASES``; Place Joint Closure
#: reuses "Nastavci") and Objects polygons with Z or M alone, or curved ones: id -> (key, geometry, name, fields,
#: row WKT, row values, the name of the layer the call made beside it).
RECOGNISED = {
    "service_area_lm": ("region_lm", "Polygon", "Service area", ("name",), SQUARE, {"name": "R1"}, "Service Area"),
    "service_area_lb": ("region_lb", "Polygon", "Service area", ("name",), SQUARE, {"name": "R1"}, "Service Area"),
    "objekti_polygonz": ("objects_lm", "PolygonZ", "Objekti", ("tip",),
                         "POLYGONZ((0 0 1, 10 0 1, 10 10 1, 0 10 1, 0 0 1))", {"tip": "stambeni"}, "Objects"),
    "objects_multipolygonz": ("objects_lb", "MultiPolygonZ", "Objects", ("tip",),
                              "MULTIPOLYGONZ(((0 0 1, 10 0 1, 10 10 1, 0 10 1, 0 0 1)))", {"tip": "stambeni"},
                              "Objects"),
    "objekti_polygonm": ("objects_lb", "PolygonM", "Objekti", ("tip",),
                         "POLYGONM((0 0 1, 10 0 1, 10 10 1, 0 10 1, 0 0 1))", {"tip": "stambeni"}, "Objects"),
    "objects_curvepolygon": ("objects_lm", "CurvePolygon", "Objects", ("tip",),
                             "CURVEPOLYGON(CIRCULARSTRING(0 0, 10 0, 10 10, 0 10, 0 0))", {"tip": "stambeni"},
                             "Objects"),
    "objekti_multisurface": ("objects_lb", "MultiSurface", "Objekti", ("tip",),
                             "MULTISURFACE(CURVEPOLYGON(CIRCULARSTRING(0 0, 10 0, 10 10, 0 10, 0 0)))",
                             {"tip": "stambeni"}, "Objects"),
    "nastavci": ("joint_closures", "Point", "Nastavci", ("naziv",), "POINT(5 5)", {"naziv": "N-1"}, "Joint Closures"),
    "patch_panel": ("patch_panel", "Point", "Patch Panel", ("naziv",), "POINT(5 5)", {"naziv": "PP-1"}, "Patch panel"),
}


@pytest.mark.parametrize("case", list(RECOGNISED))
def test_a_layer_under_a_name_or_geometry_the_plugin_recognises_is_reused(project, said, case):
    key, geometry, name, fields, wkt, values, made = RECOGNISED[case]
    assert canonical_layer_name(name) == made, "premise: the schema takes %r for the layer %r" % (name, made)
    held = memory_layer(project, geometry, name, [(wkt, values)], fields)
    held_before, held_rows = _layer_snapshot(held), _rows(held)
    got = _ensure(key)
    assert said == [], "a message box came up: %s" % said
    assert got is not None, "the call made nothing"
    if got.id() != held.id():
        # WP5-FU-37's change and nothing else: the held layer stays as it was, and one more is made beside it.
        assert sorted(project.mapLayers()) == sorted([held.id(), got.id()]), _names(project)
        assert (held.name(), held.featureCount(), got.name()) == (name, 1, made), _names(project)
        assert (_layer_snapshot(held), _rows(held)) == (held_before, held_rows), "the held layer changed: %s %s" % (
            _layer_snapshot(held), _rows(held))
        raise LayerNotReused("%r was not reused: the project holds %s" % (name, _names(project)))


#: A layer under a name the function looks for, but of another geometry: id -> (key, geometry, name, the name of
#: the layer the call makes).
OTHER_GEOMETRY = {
    "stubovi_as_line": ("poles", "LineString", "Stubovi", "Poles"),
    "okna_as_polygon": ("manholes", "Polygon", "OKNA", "Manholes"),
    "objekti_as_point": ("objects_lm", "Point", "Objekti", "Objects"),
    "rejon_as_line": ("region_lb", "LineString", "Rejon", "Service Area"),
    "pe_cevi_as_point": ("pe_pipes", "Point", "PE cevi", "PE pipes"),
}


@pytest.mark.parametrize("case", list(OTHER_GEOMETRY))
def test_a_layer_of_another_geometry_is_left_alone(project, said, case):
    key, geometry, name, made = OTHER_GEOMETRY[case]
    other = memory_layer(project, geometry, name, fields=("a",))
    got = _ensure(key)
    assert said == [], "a message box came up: %s" % said
    assert got is not None and got.id() != other.id()
    assert got.name() == made
    assert other.name() == name
    assert other.fields().names() == ["a"], "the other layer got a column"
    assert len(project.mapLayers()) == 2


# ---------------------------------------------------------------------------
# A layer the project holds in a GeoPackage
# ---------------------------------------------------------------------------

def _geopackage_layer(project, path, uri, table, rows, fields, name=None):
    """A table of the GeoPackage at ``path``, written from a memory layer and read back through OGR as the layer
    ``name`` (the table's name if none is given). It is added to the project: QGIS 3.22 crashes at exit when a
    failed test's traceback keeps a valid OGR layer alive that no project owns."""
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if path.exists():
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    source = memory_layer(None, uri, table, rows, fields)
    written = QgsVectorFileWriter.writeAsVectorFormatV3(source, str(path), QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    layer = QgsVectorLayer("%s|layername=%s" % (path, table), name or table, "ogr")
    assert layer.isValid(), "OGR cannot read the table %r of %s" % (table, path)
    assert project.addMapLayer(layer) is not None
    return layer


def _in_file(path, table):
    """The names in a table of the GeoPackage at ``path``, read with SQLite."""
    return sorted(row[0] for row in sqlite_rows(str(path), 'SELECT naziv FROM "%s"' % table))


def test_change_element_type_into_a_legacy_named_layer_keeps_the_element_in_the_file(
        project, said, qgis_canvas, tmp_path, monkeypatch):
    """WP5-FU-37: a GeoPackage keeps its joint closures in "Nastavci", a name the schema takes for Joint Closures,
    beside an ODF table. Change element type of the ODF to Joint Closures moves the element into "Nastavci" and
    makes no layer, so after the commit the row is in the file and the ODF table is empty. Until v1.8.0 it made a
    memory layer "Joint Closures" beside "Nastavci" and moved the element into it, out of the file: the element was
    lost when the project closed. The layers leave the project before the canvas may render again."""
    path = tmp_path / "network.gpkg"
    iface = CoreIface()
    monkeypatch.setattr("qgis.utils.iface", iface)
    with canvas_not_rendering(qgis_canvas):
        try:
            _geopackage_layer(project, path, "Point", "Nastavci", [("POINT(0 0)", {"naziv": "N-1", UUID: "u-n1"})],
                              ("naziv", UUID))
            odf = _geopackage_layer(project, path, "Point", "ODF",
                                    [("POINT(5 5)", {"naziv": "ODF-1", UUID: "u-odf1"})], ("naziv", UUID))
            wired_plugin(iface)._change_element_type(odf, next(odf.getFeatures()).id(), "Joint Closures")
            names = _names(project)
        finally:
            project.removeAllMapLayers()
    assert said == [] and iface.messageBar().messages == [], (said, iface.messageBar().messages)
    assert names == ["Nastavci", "ODF"], "a layer was made beside Nastavci: %s" % names
    assert (_in_file(path, "Nastavci"), _in_file(path, "ODF")) == (["N-1", "ODF-1"], [])


class _Named:
    """Place element's placement dialog, answered at once with the name PP-2."""

    def __init__(self, *args, **kwargs):
        pass

    def exec(self):
        return QDialog.DialogCode.Accepted

    def values(self):
        return {"naziv": "PP-2"}


def test_place_element_writes_into_a_legacy_named_layer_in_the_file(
        project, said, qgis_canvas, tmp_path, monkeypatch):
    """WP5-FU-37: a GeoPackage keeps its patch panels in a layer "Patch Panel", the name the schema takes for Patch
    panel. Place element "Patch panel" writes the new element into it, so the row is in the file, and makes no
    layer. Until v1.8.0 the element tool looked for "Patch panel" by its exact name, made a memory layer of that name
    and placed the element there. A map canvas and its tool hold each other, so they are collected while QGIS is
    still up."""
    monkeypatch.setattr(element_tool, "PrePlaceAttributesDialog", _Named)
    monkeypatch.setattr("qgis.utils.iface", CoreIface())
    path = tmp_path / "network.gpkg"
    canvas = QgsMapCanvas()
    with canvas_not_rendering(qgis_canvas):
        try:
            _geopackage_layer(project, path, "Point", "Patch_Panel", [("POINT(0 0)", {"naziv": "PP-1"})], ("naziv",),
                              name="Patch Panel")
            tool = element_tool.PlaceElementTool(canvas, "Patch panel")
            tool.canvasPressEvent(QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonPress, QPoint(5, 5),
                                                   Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                   Qt.KeyboardModifier.NoModifier))
            names = _names(project)
        finally:
            project.removeAllMapLayers()
            tool = canvas = None
            gc.collect()
    assert said == ["Element placed!"], said
    assert names == ["Patch Panel"], "a layer was made beside Patch Panel: %s" % names
    assert _in_file(path, "Patch_Panel") == ["PP-1", "PP-2"]


@pytest.mark.parametrize("key, uri, wkt", [
    pytest.param("objects_lm", "PolygonZ", "POLYGONZ((0 0 1, 10 0 1, 10 10 1, 0 10 1, 0 0 1))", id="polygonz"),
    pytest.param("objects_lb", "CurvePolygon", "CURVEPOLYGON(CIRCULARSTRING(0 0, 10 0, 10 10, 0 10, 0 0))",
                 id="curvepolygon"),
])
def test_an_objects_layer_of_z_or_curved_polygons_in_a_geopackage_is_reused(
        project, said, qgis_canvas, tmp_path, key, uri, wkt):
    """WP5-FU-37: a GeoPackage table "Objekti" of polygons with Z, or of curved polygons, is the layer the objects
    function gives back, and a flat polygon added through it, as the object tools add one, reaches the file. Until
    v1.8.0 the objects functions took four polygon types alone and made a memory layer "Objects" beside it."""
    path = tmp_path / "objects.gpkg"
    added, problems = None, None
    with canvas_not_rendering(qgis_canvas):
        try:
            held = _geopackage_layer(project, path, uri, "Objekti", [(wkt, {"tip": "stambeni"})], ("tip",))
            got = _ensure(key)
            names = _names(project)
            if got is not None and got.id() == held.id():
                errors = OperationErrors("test", None)
                feature = QgsFeature(got.fields())
                feature.setGeometry(QgsGeometry.fromWkt("POLYGON((20 0, 30 0, 30 10, 20 10, 20 0))"))
                added = add_and_save(got, [feature], errors)
                problems = errors.message() if errors.failed else ""
        finally:
            project.removeAllMapLayers()
    assert said == [], "a message box came up: %s" % said
    assert names == ["Objekti"], "a layer was made beside Objekti: %s" % names
    assert (added, problems) == (True, "")
    assert sqlite_rows(str(path), 'SELECT COUNT(*) FROM "Objekti"') == [(2,)]


def test_change_element_type_in_a_project_saved_after_the_defect_writes_into_the_file(
        project, said, qgis_canvas, tmp_path, monkeypatch):
    """WP5-FU-37: a project saved after the defect keeps the memory layer "Joint Closures" that Change element type
    made, empty when the project is opened again, beside its GeoPackage layer "Nastavci". Change element type of the
    ODF to Joint Closures moves the element into "Nastavci", saved in the file, and not into the memory layer that has
    the exact name: the row is in the file, the ODF table is empty and the memory layer stays empty. Until v1.8.0 the
    element went into the memory layer, out of the file."""
    path = tmp_path / "network.gpkg"
    iface = CoreIface()
    monkeypatch.setattr("qgis.utils.iface", iface)
    with canvas_not_rendering(qgis_canvas):
        try:
            _geopackage_layer(project, path, "Point", "Nastavci", [("POINT(0 0)", {"naziv": "N-1", UUID: "u-n1"})],
                              ("naziv", UUID))
            odf = _geopackage_layer(project, path, "Point", "ODF",
                                    [("POINT(5 5)", {"naziv": "ODF-1", UUID: "u-odf1"})], ("naziv", UUID))
            left_over = memory_layer(project, "Point", "Joint Closures", (), ("naziv", UUID))
            wired_plugin(iface)._change_element_type(odf, next(odf.getFeatures()).id(), "Joint Closures")
            names, in_memory = _names(project), left_over.featureCount()
        finally:
            project.removeAllMapLayers()
    assert said == [] and iface.messageBar().messages == [], (said, iface.messageBar().messages)
    assert (_in_file(path, "Nastavci"), _in_file(path, "ODF"), in_memory) == (["N-1", "ODF-1"], [], 0)
    assert names == ["Joint Closures", "Nastavci", "ODF"], "a layer was made: %s" % names


def _counts(project):
    """Each layer's name, provider and number of features, in the project's order."""
    return [(layer.name(), layer.providerType(), layer.featureCount()) for layer in project.mapLayers().values()]


def test_place_joint_closure_in_a_project_saved_after_the_defect_writes_into_the_file(
        project, said, qgis_canvas, tmp_path, monkeypatch):
    """WP5-FU-37: a project saved after the defect, written to a project file and read back as a user opens it. It
    holds its GeoPackage layer "Nastavci" and the memory layer "Joint Closures" that Change element type made, which
    comes back empty and, by its id, first in the project's order. Place Joint Closure writes the new closure into
    "Nastavci", saved in the file, and makes no layer. It took the first layer of either name in the project's order,
    the empty memory layer, so the closure was lost when the project closed. A map canvas and its tool hold each
    other, so they are collected while QGIS is still up, and the project is cleared afterwards: read from a file, it
    keeps the file's name and settings."""
    path = tmp_path / "network.gpkg"
    saved = tmp_path / "saved.qgs"
    monkeypatch.setattr("qgis.utils.iface", CoreIface())
    monkeypatch.setattr(extension_tool.QInputDialog, "getText", staticmethod(lambda *args, **kwargs: ("JC-9", True)))
    canvas = QgsMapCanvas()
    tool = None
    with canvas_not_rendering(qgis_canvas):
        try:
            _geopackage_layer(project, path, "Point", "Nastavci", [("POINT(0 0)", {"naziv": "N-1", UUID: "u-n1"})],
                              ("naziv", UUID))
            memory_layer(project, "Point", "Joint Closures", [("POINT(5 5)", {"naziv": "ODF-1", UUID: "u-odf1"})],
                         ("naziv", UUID))
            assert project.write(str(saved)), "the project could not be written to %s" % saved
            project.removeAllMapLayers()
            assert project.read(str(saved)), "the project could not be read from %s" % saved
            opened = _counts(project)
            tool = extension_tool.ExtensionTool(canvas)
            tool.snapper.snap = _point_placer((20, 20))
            tool.canvasReleaseEvent(QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonRelease, QPoint(5, 5),
                                                     Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                     Qt.KeyboardModifier.NoModifier))
            placed = _counts(project)
        finally:
            project.removeAllMapLayers()
            project.clear()
            tool = canvas = None
            gc.collect()
    assert opened == [("Joint Closures", "memory", 0), ("Nastavci", "ogr", 1)], "opened as %s" % opened
    assert said == ["Joint closure placed!"], said
    assert (_in_file(path, "Nastavci"), placed) == (
        ["JC-9", "N-1"], [("Joint Closures", "memory", 0), ("Nastavci", "ogr", 2)])


def test_a_layer_that_cannot_be_written_to_is_not_taken_over_the_exact_name(project, tmp_path):
    """A layer under a name the schema takes for Joint Closures whose provider cannot add features, here a CSV file
    read by QGIS's delimited text provider, ranks with a memory layer, so the layer named "Joint Closures" is the one
    an element is written into. A guard of the order WP5-FU-37's fix gives: it passes where the exact name always
    came first, and fails if "saved in a file" ever comes to mean only "not a memory layer"."""
    csv = tmp_path / "nastavci.csv"
    csv.write_text("naziv,wkt\nN-1,POINT(0 0)\n", encoding="utf-8")
    read_only = QgsVectorLayer("%s?type=csv&wktField=wkt&crs=EPSG:3857&geomType=point" % csv.as_uri(), "Nastavci",
                               "delimitedtext")
    assert read_only.isValid() and read_only.featureCount() == 1, "QGIS cannot read %s" % csv
    assert project.addMapLayer(read_only) is not None
    named = memory_layer(project, "Point", "Joint Closures", (), ("naziv",))
    got = legacy_bridge.find_layer_like("Joint Closures", named.geometryType())
    assert got is not None and got.id() == named.id(), "took %r (%s)" % (got and got.name(), got and got.providerType())


# ---------------------------------------------------------------------------
# An element in a layer under a name the schema takes for an element layer
# ---------------------------------------------------------------------------

#: What the cable picker answers: an underground cable of 12 fibres.
PICKED = {
    "vrsta": "podzemni", "tip": "Distribucioni", "podtip": "Backbone", "color_code": "", "broj_cevcica": 1,
    "broj_vlakana": 12, "tip_kabla": "", "vrsta_vlakana": "", "vrsta_omotaca": "", "vrsta_armature": "",
    "talasno_podrucje": "", "naziv": "C-1", "slabljenje_dbkm": 0.0, "hrom_disp_ps_nmxkm": 0.0, "stanje_kabla": "",
    "cable_laying": "underground", "vrsta_mreze": "", "godina_ugradnje": 2026, "konstr_vlakna_u_cevcicama": 0,
    "konstr_sa_uzlepljenim_elementom": 0, "konstr_punjeni_kabl": 0, "konstr_sa_arm_vlaknima": 0,
    "konstr_bez_metalnih": 0, "fibers_per_tube": 12, "total_fibers": 12, "color_standard": "",
}

LAID = "Cable has been laid along the route!"


class _MapIface(CoreIface):
    """``CoreIface`` with a real map canvas: Smart selection and Change element type are map tools, and QGIS makes a
    map tool on a ``QgsMapCanvas`` only."""

    def __init__(self, canvas):
        super().__init__()
        self._canvas = canvas


def _map_canvas():
    """A map canvas in EPSG:3857 showing the street of ``_street`` with room around it; it is never shown."""
    canvas = QgsMapCanvas()
    canvas.resize(800, 600)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    canvas.setExtent(QgsRectangle(-100, -100, 200, 100))
    return canvas


def _street(project):
    """A route from (0, 0) to (100, 0), and a TB, TB-1, at its end: the other end of the cable."""
    memory_layer(project, "LineString", "Route", [("LINESTRING(0 0, 50 0, 100 0)", {})])
    return memory_layer(project, "Point", "TB", [("POINT(100 0)", {"naziv": "TB-1"})], ("naziv",))


def _smart_select(plugin, points):
    """Selection > Smart selection (Multiple Layers), as the menu runs it, then a click at each map point. The tool
    reads a click's map point with ``toMapCoordinates``, which is given the point, so no pixel of a canvas that was
    never shown is converted."""
    plugin.activate_smart_select_tool()
    tool = plugin._smart_select_tool
    canvas = plugin.iface.mapCanvas()
    for x, y in points:
        tool.toMapCoordinates = lambda _pos, x=x, y=y: QgsPointXY(x, y)
        tool.canvasReleaseEvent(QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonRelease, QPoint(1, 1),
                                                 Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                 Qt.KeyboardModifier.NoModifier))


def _selected(project):
    """The selected features by layer name, each by its name (``naziv``), or by its fid in a layer without names."""
    out = {}
    for layer in project.mapLayers().values():
        if isinstance(layer, QgsVectorLayer) and layer.selectedFeatureCount():
            named = "naziv" in layer.fields().names()
            out[layer.name()] = sorted(str(f["naziv"]) if named else str(f.id()) for f in layer.selectedFeatures())
    return out


def _cables(project):
    """The two ends' names (``od`` and ``do``, sorted) of each cable in the layer Lay cable makes."""
    return [sorted([str(f["od"]), str(f["do"])]) for layer in project.mapLayers().values()
            if layer.name() == "Underground cables" for f in layer.getFeatures()]


def _point_placer(point):
    """A stand-in for Place element's snapper: every click lands on ``point``, snapped to nothing."""
    class _NoMatch:
        def isValid(self):
            return False

    return lambda _event: (QgsPointXY(*point), _NoMatch())


def test_a_patch_panel_placed_into_a_legacy_named_layer_is_a_cable_end(
        project, said, qgis_canvas, tmp_path, monkeypatch):
    """WP5-FU-37: Place element "Patch panel" writes PP-2 into the project's GeoPackage layer "Patch Panel", the name
    the schema takes for Patch panel. Smart selection then takes PP-2 and a TB, Lay cable lays the cable between them
    along the route, and Change element type takes "Patch Panel" for an element layer. Lay cable and Change element
    type matched element layers by exact name, so an element in "Patch Panel" was no cable end: "Select exactly 2
    elements (of any type)!". v1.7.0 laid this cable, from a memory layer "Patch panel" it put PP-2 into and that was
    lost when the project closed. A map canvas and its tools hold each other, so they are collected while QGIS is
    still up."""
    monkeypatch.setattr(element_tool, "PrePlaceAttributesDialog", _Named)
    patch_cable_picker(monkeypatch, PICKED)
    path = tmp_path / "network.gpkg"
    canvas = _map_canvas()
    iface = _MapIface(canvas)
    monkeypatch.setattr("qgis.utils.iface", iface)
    placer = plugin = None
    with canvas_not_rendering(qgis_canvas):
        try:
            panels = _geopackage_layer(project, path, "Point", "Patch_Panel", [("POINT(-50 -50)", {"naziv": "PP-1"})],
                                       ("naziv",), name="Patch Panel")
            _street(project)
            placer = element_tool.PlaceElementTool(canvas, "Patch panel")
            placer.snapper.snap = _point_placer((0, 0))
            placer.canvasPressEvent(QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonPress, QPoint(5, 5),
                                                     Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                     Qt.KeyboardModifier.NoModifier))
            plugin = wired_plugin(iface)
            _smart_select(plugin, [(0, 0), (100, 0)])
            selected = _selected(project)
            plugin.lay_cable_type("podzemni", "glavni")
            cables, names = _cables(project), _names(project)
            takes = element_tool.ChangeElementTypeTool(iface, plugin)._is_element_layer(panels)
        finally:
            project.removeAllMapLayers()
            placer = plugin = iface = canvas = None
            gc.collect()
    assert said == ["Element placed!", LAID], "%s; selected %s" % (said, selected)
    assert selected == {"Patch Panel": ["PP-2"], "TB": ["TB-1"]}
    assert cables == [["PP-2", "TB-1"]]
    assert takes is True, "Change element type does not take Patch Panel for an element layer"
    assert names == ["Patch Panel", "Route", "TB", "Underground cables"], "a layer was made: %s" % names
    assert _in_file(path, "Patch_Panel") == ["PP-1", "PP-2"]


def test_an_element_moved_into_a_legacy_named_layer_is_a_cable_end(
        project, said, qgis_canvas, tmp_path, monkeypatch):
    """WP5-FU-37: Change element type moves ODF-1 into the project's GeoPackage layer "Nastavci", the name the schema
    takes for Joint Closures. Smart selection then takes the moved element and a TB, and Lay cable lays the cable
    between them. Smart selection read no "Nastavci" layer, so the click took the route under the element, and Lay
    cable, matching by exact name, answered "Select exactly 2 elements (of any type)!". v1.7.0 laid this cable, from
    a memory layer "Joint Closures" it moved the element into and that was lost when the project closed."""
    patch_cable_picker(monkeypatch, PICKED)
    path = tmp_path / "network.gpkg"
    canvas = _map_canvas()
    iface = _MapIface(canvas)
    monkeypatch.setattr("qgis.utils.iface", iface)
    plugin = None
    with canvas_not_rendering(qgis_canvas):
        try:
            _geopackage_layer(project, path, "Point", "Nastavci", [("POINT(-50 -50)", {"naziv": "N-1", UUID: "u-n1"})],
                              ("naziv", UUID))
            odf = _geopackage_layer(project, path, "Point", "ODF",
                                    [("POINT(0 0)", {"naziv": "ODF-1", UUID: "u-odf1"})], ("naziv", UUID))
            _street(project)
            plugin = wired_plugin(iface)
            plugin._change_element_type(odf, next(odf.getFeatures()).id(), "Joint Closures")
            moved = (_in_file(path, "Nastavci"), _in_file(path, "ODF"))
            _smart_select(plugin, [(0, 0), (100, 0)])
            selected = _selected(project)
            plugin.lay_cable_type("podzemni", "glavni")
            cables, names = _cables(project), _names(project)
        finally:
            project.removeAllMapLayers()
            plugin = iface = canvas = None
            gc.collect()
    assert said == [LAID], "%s; selected %s" % (said, selected)
    assert selected == {"Nastavci": ["ODF-1"], "TB": ["TB-1"]}
    assert cables == [["ODF-1", "TB-1"]]
    assert moved == (["N-1", "ODF-1"], []), "the element is not in the file's Nastavci: %s" % (moved,)
    assert names == ["Nastavci", "ODF", "Route", "TB", "Underground cables"], "a layer was made: %s" % names


@pytest.mark.parametrize("layer_name", ["Nastavci", "Patch Panel"])
def test_an_element_already_in_a_legacy_named_layer_is_a_cable_end(project, said, monkeypatch, layer_name):
    """An older project keeps an element under a name the schema takes for an element layer: a joint closure in
    "Nastavci", a patch panel in "Patch Panel". Smart selection takes it and a TB, and Lay cable lays the cable
    between them. Until v1.8.0 neither was a cable end: Smart selection read no "Nastavci" layer, and Lay cable,
    matching by exact name, read neither, so it answered "Select exactly 2 elements (of any type)!"."""
    patch_cable_picker(monkeypatch, PICKED)
    canvas = _map_canvas()
    iface = _MapIface(canvas)
    monkeypatch.setattr("qgis.utils.iface", iface)
    plugin = None
    try:
        memory_layer(project, "Point", layer_name, [("POINT(0 0)", {"naziv": "E-1"})], ("naziv",))
        _street(project)
        plugin = wired_plugin(iface)
        _smart_select(plugin, [(0, 0), (100, 0)])
        selected = _selected(project)
        plugin.lay_cable_type("podzemni", "glavni")
        cables = _cables(project)
    finally:
        project.removeAllMapLayers()
        plugin = iface = canvas = None
        gc.collect()
    assert said == [LAID], "%s; selected %s" % (said, selected)
    assert selected == {layer_name: ["E-1"], "TB": ["TB-1"]}
    assert cables == [["E-1", "TB-1"]]


@pytest.mark.parametrize("other", ["Optical slack", "Opticke_rezerve", "Fiber break", "Prekid vlakna"])
def test_an_optical_slack_or_fiber_break_point_is_still_no_cable_end(project, said, monkeypatch, other):
    """The schema takes "Optical slack" and "Opticke_rezerve" for the optical slack layer, and "Fiber break" and
    "Prekid vlakna" for the fiber break layer, and neither holds elements. With a joint closure in "Nastavci", a TB
    and a point of that layer selected, Lay cable counts the closure and the TB alone and lays the cable between
    them; Smart selection and Change element type take "Nastavci" and not that layer. Until v1.8.0 Lay cable did not
    count the closure in "Nastavci" either, and answered "Select exactly 2 elements (of any type)!"."""
    patch_cable_picker(monkeypatch, PICKED)
    canvas = _map_canvas()
    iface = _MapIface(canvas)
    monkeypatch.setattr("qgis.utils.iface", iface)
    plugin = None
    try:
        closure = memory_layer(project, "Point", "Nastavci", [("POINT(0 0)", {"naziv": "N-1"})], ("naziv",))
        tb = _street(project)
        point = memory_layer(project, "Point", other, [("POINT(50 0)", {"naziv": "X-1"})], ("naziv",))
        for layer in (closure, tb, point):
            layer.selectByIds([feature.id() for feature in layer.getFeatures()])
        plugin = wired_plugin(iface)
        candidates = sorted(layer.name() for layer in SmartMultiSelectTool(iface, plugin)._candidate_layers())
        change = element_tool.ChangeElementTypeTool(iface, plugin)
        takes = (change._is_element_layer(closure), change._is_element_layer(point))
        plugin.lay_cable_type("podzemni", "glavni")
        cables = _cables(project)
    finally:
        project.removeAllMapLayers()
        plugin = change = iface = canvas = None
        gc.collect()
    assert said == [LAID], said
    assert cables == [["N-1", "TB-1"]]
    assert candidates == ["Nastavci", "Route", "TB"], candidates
    assert takes == (True, False)


def _press(tool, canvas, point, button=Qt.MouseButton.LeftButton):
    """A press of ``button`` at the map point ``point``. Draw route reads a press's map point with
    ``toMapCoordinates``, which is given the point, so no pixel of a canvas that was never shown is converted."""
    tool.toMapCoordinates = lambda _pos, point=point: QgsPointXY(*point)
    tool.canvasPressEvent(QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonPress, QPoint(1, 1), button, button,
                                           Qt.KeyboardModifier.NoModifier))


def _polylines(project, layer_name):
    """The vertices of each line in the layers named ``layer_name``, as ``(x, y)``."""
    return [[(point.x(), point.y()) for point in feature.geometry().asPolyline()]
            for layer in project.mapLayers().values() if layer.name() == layer_name
            for feature in layer.getFeatures()]


def _route_correction(plugin, monkeypatch):
    """Route correction (``check_consistency``) as the menu runs it, with its findings dialog replaced: the findings
    the dialog would list. With none, Route correction says "No errors found!" in a message box instead."""
    import fiberq.main_plugin as mp
    findings = []

    class Findings:
        def __init__(self, errors, *args, **kwargs):
            findings.extend(str(error.get("msg")) for error in errors)

        def exec(self):
            return 0

    monkeypatch.setattr(mp, "CorrectionDialog", Findings)
    plugin.check_consistency()
    return findings


#: What Draw route says for a route of 100 m drawn as an underground route.
ROUTE_MADE = "Manual route has been created!\nLength: 100.00 m (0.10 km)\nType: Underground"


@pytest.mark.parametrize("layer_name", ["Patch Panel", "Nastavci"])
def test_draw_route_snaps_to_an_element_in_a_legacy_named_layer(
        project, said, qgis_canvas, tmp_path, monkeypatch, layer_name):
    """WP5-FU-37: an element E-1 in the project's GeoPackage layer "Patch Panel" or "Nastavci", where Place element
    puts a patch panel and Change element type moves a joint closure, a TB at the other end of the street and a Poles
    layer. Draw route clicked 8 pixels from E-1, within its 15, and then on the TB starts the route at E-1; the cable
    Lay cable lays along it between E-1 and the TB starts there too, and Route correction finds no error. Draw route
    matched the layers it snaps to by exact name, so the route started where the user clicked, and so did the
    cable, and Route correction found the route's start not connected; v1.7.0's memory layer under the exact name
    was snapped to. A map canvas and its tools hold each other, so they are collected while QGIS is still up."""
    patch_cable_picker(monkeypatch, PICKED)
    monkeypatch.setattr(route_tool.QInputDialog, "getItem",
                        staticmethod(lambda *args, **kwargs: ("Underground", True)))
    path = tmp_path / "network.gpkg"
    canvas = _map_canvas()
    iface = _MapIface(canvas)
    monkeypatch.setattr("qgis.utils.iface", iface)
    tool = plugin = None
    with canvas_not_rendering(qgis_canvas):
        try:
            element = _geopackage_layer(project, path, "Point", layer_name.replace(" ", "_"),
                                        [("POINT(0 0)", {"naziv": "E-1", UUID: "u-e1"})], ("naziv", UUID),
                                        name=layer_name)
            tb = memory_layer(project, "Point", "TB", [("POINT(100 0)", {"naziv": "TB-1"})], ("naziv",))
            memory_layer(project, "Point", "Poles", [("POINT(-80 80)", {})])
            plugin = wired_plugin(iface)
            tool = route_tool.ManualRouteTool(iface, plugin)
            _press(tool, canvas, (8 * canvas.mapUnitsPerPixel(), 0.0))
            _press(tool, canvas, (100.0, 0.0))
            _press(tool, canvas, (100.0, 0.0), Qt.MouseButton.RightButton)
            route = _polylines(project, "Route")
            for layer in (element, tb):
                layer.selectByIds([feature.id() for feature in layer.getFeatures()])
            plugin.lay_cable_type("podzemni", "glavni")
            cables = _polylines(project, "Underground cables")
            findings = _route_correction(plugin, monkeypatch)
            bar = list(iface.messageBar().messages)
        finally:
            project.removeAllMapLayers()
            tool = plugin = iface = canvas = None
            gc.collect()
    assert route == [[(0.0, 0.0), (100.0, 0.0)]], "the route does not start at E-1: %s" % route
    assert cables in ([[(0.0, 0.0), (100.0, 0.0)]], [[(100.0, 0.0), (0.0, 0.0)]]), cables
    assert (findings, said, bar) == ([], [ROUTE_MADE, LAID, "No errors found!"], [])


@pytest.mark.parametrize("other", ["Optical slack", "Opticke_rezerve", "Fiber break", "Prekid vlakna", "Other points"])
def test_draw_route_still_does_not_snap_to_an_optical_slack_fiber_break_or_other_point(project, said, other):
    """The schema takes "Optical slack" and "Opticke_rezerve" for the optical slack layer, and "Fiber break" and
    "Prekid vlakna" for the fiber break layer, and neither holds elements; "Other points" is no FiberQ layer at all.
    Draw route clicked 8 pixels from a point of such a layer, within its 15, puts the route's first vertex where it
    was clicked: it snaps only to a layer whose name is, or is taken for, that of a pole, manhole, joint closure or
    element layer. A guard of the names WP5-FU-37's fix takes; it passes before the fix too."""
    canvas = _map_canvas()
    tool = None
    try:
        memory_layer(project, "Point", other, [("POINT(0 0)", {"naziv": "X-1"})], ("naziv",))
        tool = route_tool.ManualRouteTool(_MapIface(canvas), None)
        clicked = (8 * canvas.mapUnitsPerPixel(), 0.0)
        _press(tool, canvas, clicked)
        first = [(point.x(), point.y()) for point in tool.points]
    finally:
        project.removeAllMapLayers()
        tool = canvas = None
        gc.collect()
    assert first == [clicked], "Draw route snapped to %r: %s" % (other, first)
    assert said == [], said


class _Hit:
    """What Change element type's ``identify`` answers for a click on ``feature`` of ``layer``."""

    def __init__(self, layer, feature):
        self.mLayer = layer
        self.mFeature = feature


@pytest.mark.parametrize("layer_name, own_type", [("Patch Panel", "Patch panel"), ("Nastavci", "Joint Closures")])
def test_change_element_type_preselects_the_type_of_a_legacy_named_layer(
        project, said, qgis_canvas, tmp_path, monkeypatch, layer_name, own_type):
    """WP5-FU-37: Change element type clicked on an element in the project's GeoPackage layer "Patch Panel" or
    "Nastavci" opens its type dialog on the element's own type, Patch panel or Joint Closures, as it does for an
    element in a layer of the type's own name, and OK on that default changes nothing: the element keeps its fid in
    the file, no layer is made and nothing is said. The dialog opened on its first type, ODF, so OK moved the element
    out of the file into a new memory layer "ODF", and choosing the element's own type deleted it and added it again
    under a new fid. The click's hit is given to the tool, and the dialog is answered at once with its default."""
    path = tmp_path / "network.gpkg"
    table = layer_name.replace(" ", "_")
    canvas = _map_canvas()
    iface = _MapIface(canvas)
    monkeypatch.setattr("qgis.utils.iface", iface)
    offered = []

    def default(parent, title, label, items, current, editable):
        offered.append(items[current])
        return items[current], True

    monkeypatch.setattr(element_tool.QInputDialog, "getItem", staticmethod(default))
    tool = plugin = None
    with canvas_not_rendering(qgis_canvas):
        try:
            layer = _geopackage_layer(project, path, "Point", table, [("POINT(0 0)", {"naziv": "E-1", UUID: "u-e1"})],
                                      ("naziv", UUID), name=layer_name)
            hit = _Hit(layer, next(layer.getFeatures()))
            plugin = wired_plugin(iface)
            tool = element_tool.ChangeElementTypeTool(iface, plugin)
            tool.identify = lambda *args, **kwargs: [hit]
            tool.canvasReleaseEvent(QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonRelease, QPoint(5, 5),
                                                     Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                     Qt.KeyboardModifier.NoModifier))
            fids, names, bar = [f.id() for f in layer.getFeatures()], _names(project), list(iface.messageBar().messages)
        finally:
            project.removeAllMapLayers()
            hit = tool = plugin = iface = canvas = None
            gc.collect()
    assert offered == [own_type], "the type dialog opened on %s" % offered
    assert (fids, names, _in_file(path, table)) == ([1], [layer_name], ["E-1"])
    assert (said, bar) == ([], [])


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------

def test_a_legacy_pipes_group_is_renamed_not_doubled(project):
    root = project.layerTreeRoot()
    memory_layer(project, "LineString", "in CEVI", fields=("a",), group=root.addGroup("CEVI"))
    _ensure("pipes_group")
    _ensure("pipes_group")
    assert tree_rows(root) == ["G:Pipes", "  L:in CEVI"]


def test_a_legacy_drawings_group_is_renamed_and_holds_the_subgroup(project):
    root = project.layerTreeRoot()
    memory_layer(project, "Point", "in Crteži", fields=("a",), group=root.addGroup("Crteži"))
    sub = _ensure("drawings_group")
    assert tree_rows(root) == ["G:Drawings", "  L:in Crteži", "  G:Joint Closures"]
    assert (sub.name(), sub.parent().name()) == ("Joint Closures", "Drawings")


def test_a_drawings_subgroup_that_holds_a_layer_is_reused(project):
    sub = _ensure("drawings_group")
    memory_layer(project, "Point", "dwg", fields=("a",), group=sub)
    again = _ensure("drawings_group")
    assert again.name() == "Joint Closures"
    assert tree_rows(project.layerTreeRoot()) == ["G:Drawings", "  G:Joint Closures", "    L:dwg"]


@pytest.mark.xfail(NODES_CAN_BE_FALSE, strict=True, raises=EmptyGroupTakenAsMissing,
                   reason="WP5-FU-35: on QGIS 4.0 an empty group is taken as missing, and another is made beside "
                          "it; the v1.8.0 fix removes this marker")
@pytest.mark.parametrize("group,key,rows,defect", [
    pytest.param("CEVI", "pipes_group", ["G:Pipes"], ["G:Pipes", "G:CEVI"], id="CEVI"),
    pytest.param("Crteži", "drawings_group", ["G:Drawings", "  G:Joint Closures"],
                 ["G:Crteži", "G:Drawings", "  G:Joint Closures"], id="Crtezi"),
    pytest.param("Drawings", "drawings_group", ["G:Drawings", "  G:Joint Closures"],
                 ["G:Drawings", "G:Drawings", "  G:Joint Closures"], id="Drawings"),
])
def test_an_empty_group_is_found_like_a_full_one(project, group, key, rows, defect):
    root = project.layerTreeRoot()
    root.addGroup(group)
    given = _ensure(key)
    got = tree_rows(root)
    if got != rows:
        # WP5-FU-35's change on QGIS 4.0 and nothing else: the empty group stays, and another is made beside it.
        assert got == defect, got
        made = root.children()[0] if key == "pipes_group" else root.children()[1].children()[0]
        assert given is made, "the call gave back %r" % (None if given is None else given.name(),)
        raise EmptyGroupTakenAsMissing("an empty %r gave %s, not %s" % (group, got, rows))


@pytest.mark.xfail(strict=True, raises=TwoPipesGroups,
                   reason="WP5-FU-38: with both a CEVI and a Pipes group, CEVI is renamed to a second Pipes; the "
                          "v1.8.0 fix removes this marker")
def test_cevi_and_pipes_together_give_one_pipes_group(project):
    root = project.layerTreeRoot()
    for name in ("CEVI", "Pipes"):
        memory_layer(project, "LineString", "in " + name, fields=("a",), group=root.addGroup(name))
    given = _ensure("pipes_group")
    layers = sorted(row.strip() for row in tree_rows(root) if row.strip().startswith("L:"))
    assert layers == ["L:in CEVI", "L:in Pipes"], "premise: both layers stay in the tree: %s" % tree_rows(root)
    if _top_rows(project).count("G:Pipes") != 1:
        # WP5-FU-38's change and nothing else: CEVI renamed to Pipes beside the Pipes group, each with its layer.
        assert tree_rows(root) == ["G:Pipes", "  L:in CEVI", "G:Pipes", "  L:in Pipes"], tree_rows(root)
        assert given is root.children()[0], "the call gave back %r" % (None if given is None else given.name(),)
        raise TwoPipesGroups("the top of the layer tree reads %s" % _top_rows(project))


# ---------------------------------------------------------------------------
# To the top of the layer tree
# ---------------------------------------------------------------------------

def test_the_manholes_layer_keeps_one_tree_node(project):
    manholes = memory_layer(project, "Point", "Manholes", fields=("broj_okna",))
    memory_layer(project, "Point", "Other", fields=("a",))
    got = [_ensure("manholes"), _ensure("manholes")]
    assert [None if layer is None else layer.id() for layer in got] == [manholes.id()] * 2
    nodes = [node for node in project.layerTreeRoot().findLayers() if node.layerId() == manholes.id()]
    assert len(nodes) == 1


@pytest.mark.xfail(strict=True, raises=NotMovedToTop,
                   reason="WP5-FU-35: move_layer_to_top hands takeChild an index, so it never moves a node, and on "
                          "QGIS 4.0 it stops before that; the v1.8.0 fix removes this marker")
def test_the_manholes_layer_is_moved_to_the_top(project):
    manholes = memory_layer(project, "Point", "Manholes", fields=("broj_okna",))
    memory_layer(project, "Point", "Other", fields=("a",))
    root = project.layerTreeRoot()
    assert tree_rows(root) == ["L:Other", "L:Manholes"]
    got = _ensure("manholes")
    assert got is not None and got.id() == manholes.id()
    if tree_rows(root)[0] != "L:Manholes":
        # WP5-FU-35's effect and nothing else: the tree as it was.
        assert tree_rows(root) == ["L:Other", "L:Manholes"], tree_rows(root)
        raise NotMovedToTop("the layer tree reads %s" % tree_rows(root))


@pytest.mark.xfail(strict=True, raises=NotMovedToTop,
                   reason="WP5-FU-35: move_group_to_top hands takeChild an index, so it never moves a node; the "
                          "v1.8.0 fix removes this marker")
def test_the_pipes_group_is_moved_to_the_top(project):
    root = project.layerTreeRoot()
    for name in ("Other", "Pipes"):
        memory_layer(project, "Point", "in " + name, fields=("a",), group=root.addGroup(name))
    assert _top_rows(project) == ["G:Other", "G:Pipes"]
    got = _ensure("pipes_group")
    # The pipe tool adds its new layer to the group this call gives back, so it must be the group in the tree.
    assert got is not None and got is root.findGroup("Pipes"), "premise: the call gives back the tree's Pipes group"
    if _top_rows(project) != ["G:Pipes", "G:Other"]:
        # WP5-FU-35's effect and nothing else: the tree as it was.
        assert tree_rows(root) == ["G:Other", "  L:in Other", "G:Pipes", "  L:in Pipes"], tree_rows(root)
        raise NotMovedToTop("the top of the layer tree reads %s" % _top_rows(project))


# ---------------------------------------------------------------------------
# The two copies of the region and objects functions
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("pair", [
    pytest.param(("region_lm", "region_lb"), id="region", marks=pytest.mark.xfail(
        strict=True, raises=CopiesDiffer,
        reason="WP5-FU-36: Create Service Area's copy makes fiberq_uuid without the alias Draw region's copy "
               "gives it; the v1.8.0 fix removes this marker")),
    pytest.param(("objects_lm", "objects_lb"), id="objects"),
])
def test_the_two_copies_reuse_each_others_layer_and_make_the_same_one(project, said, pair):
    for maker, user in (pair, pair[::-1]):
        empty_project(project)
        made = _ensure(maker)
        got = _ensure(user)
        assert said == [], "a message box came up: %s" % said
        assert made is not None and got is not None and got.id() == made.id(), "%s made a second layer" % user
        assert list(project.mapLayers()) == [made.id()]
    alone, built = [], []
    for key in pair:
        empty_project(project)
        layer = _ensure(key)
        alone.append(_layer_snapshot(layer))
        built.append(_layer_build(layer))
    assert said == [], "a message box came up: %s" % said
    differ = {name: (alone[0][name], alone[1][name]) for name in alone[0] if alone[0][name] != alone[1][name]}
    fields = differ.pop("fields", None)
    assert not differ, "%s and %s make different layers: %s" % (pair[0], pair[1], differ)
    if fields is not None:
        assert [name for name, _ in fields[0]] == [name for name, _ in fields[1]], fields
        aliased = sorted(name for (name, one), (_, other) in zip(*fields) if one != other)
        assert aliased == [UUID], "only the identity column's alias may differ: %s" % (fields,)
        # WP5-FU-36's difference and nothing else: Create Service Area's copy leaves out Draw region's alias.
        assert (dict(fields[0])[UUID], dict(fields[1])[UUID]) == ("", FIBERQ_UUID_ALIAS), fields
        assert built[0] == built[1], "%s and %s also build different layers: %s" % (pair[0], pair[1], built)
        raise CopiesDiffer("%s and %s give %s different aliases: %s" % (pair[0], pair[1], UUID, fields))


# ---------------------------------------------------------------------------
# A custom rendering order (Layers panel > Control rendering order)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(NODES_CAN_BE_FALSE, strict=True, raises=CustomOrderNotUpdated,
                   reason="WP5-FU-35: on QGIS 4.0 a layer node is taken as missing, so move_layer_to_top stops "
                          "before the custom order; the v1.8.0 fix removes this marker")
def test_the_manholes_layer_draws_on_top_in_a_custom_order(project):
    other = memory_layer(project, "Point", "Other", fields=("a",))
    manholes = memory_layer(project, "Point", "Manholes", fields=("broj_okna",))
    root = project.layerTreeRoot()
    root.setHasCustomLayerOrder(True)
    root.setCustomLayerOrder([other, manholes])
    assert [layer.id() for layer in root.customLayerOrder()] == [other.id(), manholes.id()]
    for call in (1, 2):
        got = _ensure("manholes")
        assert got is not None and got.id() == manholes.id()
        order = [layer.name() for layer in root.customLayerOrder()]
        if call == 1 and order != ["Manholes", "Other"]:
            # WP5-FU-35's effect on QGIS 4.0 and nothing else: the order as it was.
            assert order == ["Other", "Manholes"], "after call 1 the custom order reads %s" % order
            raise CustomOrderNotUpdated("after call 1 the custom order reads %s" % order)
        assert order == ["Manholes", "Other"], "after call %d the custom order reads %s" % (call, order)


def test_a_new_pipe_layer_draws_on_top_in_a_custom_order(project):
    other = memory_layer(project, "Point", "Other", fields=("a",))
    root = project.layerTreeRoot()
    root.setHasCustomLayerOrder(True)
    assert [layer.id() for layer in root.customLayerOrder()] == [other.id()]
    pipes = _ensure("pe_pipes")
    assert [layer.id() for layer in root.customLayerOrder()] == [pipes.id(), other.id()]


# ---------------------------------------------------------------------------
# The manholes style, the canvas CRS and Change element type's joint closure
# ---------------------------------------------------------------------------

class _ManholeStyle:
    """The plugin's manholes styler (``FiberQPlugin._apply_manhole_style``), keeping the ids it is handed."""

    def __init__(self):
        self.styled = []

    def _apply_manhole_style(self, layer):
        self.styled.append(layer.id())


def test_a_new_manholes_layer_is_styled_once(project):
    plugin = _ManholeStyle()
    manager = layer_manager.LayerManager(CoreIface(), plugin)
    first = manager.ensure_manholes_layer()
    manager.ensure_manholes_layer()
    assert plugin.styled == [first.id()]


def test_a_new_layer_takes_the_canvas_crs(project):
    """EPSG:32634, so that the EPSG:3857 the code falls back on cannot pass for it."""
    manager = layer_manager.LayerManager(CoreIface(crs="EPSG:32634"), None)
    made = [manager.ensure_poles_layer(), manager.ensure_slack_layer(), manager.ensure_manholes_layer(),
            manager.ensure_pipe_layer("PE cevi")]
    assert {layer.name(): layer.crs().authid() for layer in made} == {
        "Poles": "EPSG:32634", "Optical slacks": "EPSG:32634", "Manholes": "EPSG:32634", "PE pipes": "EPSG:32634"}


#: The two red diamonds a joint closure may be drawn with: the simple marker of the joint closure's own definition
#: (``NASTAVAK_DEF``), or the icon Place Joint Closure draws (``tools/extension_tool.py``).
RED_DIAMONDS = (("diamond", (255, 0, 0)), "map_joint_closure.svg")


def _drawn_as(marker):
    """What a symbol layer draws: (shape, colour) for a simple marker, the file name for an SVG marker, else its
    type. Never a size."""
    if isinstance(marker, QgsSimpleMarkerSymbolLayer):
        colour = marker.color()
        return (QgsSimpleMarkerSymbolLayerBase.encodeShape(marker.shape()),
                (colour.red(), colour.green(), colour.blue()))
    if isinstance(marker, QgsSvgMarkerSymbolLayer):
        return os.path.basename(marker.path())
    return marker.layerType()


@pytest.mark.xfail(strict=True, raises=JointClosureNotDiamond,
                   reason="WP5-FU-5: Change element type draws a new Joint Closures layer with a circle, not a red "
                          "diamond; the v1.8.0 fix removes this marker")
def test_change_element_type_draws_a_new_joint_closures_layer_as_a_red_diamond(project):
    layer = _ensure("joint_closures")
    assert _names(project) == ["Joint Closures"]
    renderer = layer.renderer()
    assert renderer is not None and renderer.type() == "singleSymbol"
    symbol = renderer.symbol()
    assert symbol.symbolLayerCount() == 1
    drawn = _drawn_as(symbol.symbolLayer(0))
    if drawn not in RED_DIAMONDS:
        # WP5-FU-5's effect and nothing else: a red circle.
        assert drawn == ("circle", (255, 0, 0)), drawn
        raise JointClosureNotDiamond("a new Joint Closures layer draws %r, not one of %r" % (drawn, RED_DIAMONDS))
