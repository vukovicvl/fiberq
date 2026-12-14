"""Tests for the WP2 domain rules: D2 numeric ranges, D3 length coherence,
D4 slack totals, E1 CRS consistency, E2 geometry health.

Geometry is in EPSG:3857 (metres) unless a test is specifically about a
geographic CRS, so lengths in these fixtures are directly comparable to the
stored values.
"""
import os

import pytest
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsVectorLayer,
)

from fiberq.core import validation_manager as vm
from fiberq.core import validation_rules as vr

METRIC = "EPSG:3857"
GEOGRAPHIC = "EPSG:4326"


def _layer(name, geom_type, fields, rows, crs=METRIC):
    """rows: [(attrs, QgsGeometry|None)]"""
    uri = f"{geom_type}?crs={crs}"
    for spec in fields:
        uri += "&field=" + spec
    layer = QgsVectorLayer(uri, name, "memory")
    assert layer.isValid(), name
    feats = []
    for attrs, geom in rows:
        feat = QgsFeature(layer.fields())
        for key, value in attrs.items():
            feat.setAttribute(key, value)
        if geom is not None:
            feat.setGeometry(geom)
        feats.append(feat)
    layer.dataProvider().addFeatures(feats)
    layer.updateExtents()
    return layer


def _line(*xy):
    return QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in xy])


def _run(project, rule_ids, config=None):
    rules = [r for r in vr.RULES if r.id in rule_ids]
    assert len(rules) == len(rule_ids)
    result = vm.run_validation(project, rules=rules, config=config)
    assert not result.rule_errors, result.rule_errors
    return result


def _ids(result, rule_id):
    return [i for i in result.issues if i.rule_id == rule_id]


CABLE_FIELDS = (
    "fiberq_uuid:string", "broj_vlakana:integer", "broj_cevcica:integer",
    "slabljenje_dbkm:double", "duzina_m:double", "slack_m:double",
    "total_len_m:double",
)


# ---------------------------------------------------------------------------
# D2 -- numeric ranges
# ---------------------------------------------------------------------------

def test_d2_accepts_plausible_values(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "broj_vlakana": 24, "broj_cevcica": 4,
          "slabljenje_dbkm": 0.35}, _line((0, 0), (100, 0))),
    ]))
    assert _ids(_run(project, {"D2"}), "D2") == []


def test_d2_flags_zero_and_excessive_fibre_counts(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "broj_vlakana": 0}, _line((0, 0), (100, 0))),
        ({"fiberq_uuid": "c2", "broj_vlakana": 5000}, _line((0, 10), (100, 10))),
        ({"fiberq_uuid": "c3", "broj_vlakana": 1152}, _line((0, 20), (100, 20))),
    ]))
    issues = _ids(_run(project, {"D2"}), "D2")
    # 1152 is the documented maximum and must be accepted.
    assert len(issues) == 2
    assert {i.details["value"] for i in issues} == {0.0, 5000.0}
    assert all(i.severity == vm.Severity.WARNING for i in issues)


def test_d2_flags_a_negative_duct_count(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "broj_vlakana": 12, "broj_cevcica": -2},
         _line((0, 0), (100, 0))),
    ]))
    issues = _ids(_run(project, {"D2"}), "D2")
    assert [i.details["field"] for i in issues] == ["broj_cevcica"]


def test_d2_flags_implausible_attenuation(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "broj_vlakana": 12, "slabljenje_dbkm": 250.0},
         _line((0, 0), (100, 0))),
    ]))
    issues = _ids(_run(project, {"D2"}), "D2")
    assert [i.details["field"] for i in issues] == ["slabljenje_dbkm"]


def test_d2_skips_blank_values(qgis_app):
    """An unset number is incompleteness (C1), not an out-of-range value."""
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (100, 0))),
    ]))
    assert _ids(_run(project, {"D2"}), "D2") == []


def test_d2_ignores_text_capacity_on_pipes(qgis_app):
    """Pipe `kapacitet` is text as-built, so it must not be range-checked."""
    project = QgsProject()
    project.addMapLayer(_layer(
        "PE pipes", "LineString",
        ("fiberq_uuid:string", "kapacitet:string", "fi:integer", "duzina_m:double"),
        [({"fiberq_uuid": "p1", "kapacitet": "not a number", "fi": 40},
          _line((0, 0), (100, 0)))],
    ))
    assert _ids(_run(project, {"D2"}), "D2") == []


def test_d2_flags_a_zero_pipe_diameter(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer(
        "PE pipes", "LineString",
        ("fiberq_uuid:string", "fi:integer", "duzina_m:double"),
        [({"fiberq_uuid": "p1", "fi": 0}, _line((0, 0), (100, 0)))],
    ))
    assert [i.details["field"] for i in _ids(_run(project, {"D2"}), "D2")] == ["fi"]


# ---------------------------------------------------------------------------
# D3 -- length coherence
# ---------------------------------------------------------------------------

def test_d3_accepts_a_matching_stored_length(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "duzina_m": 100.0}, _line((0, 0), (100, 0))),
    ]))
    assert _ids(_run(project, {"D3"}), "D3") == []


def test_d3_flags_a_stored_length_that_contradicts_geometry(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "duzina_m": 750.0}, _line((0, 0), (100, 0))),
    ]))
    issues = _ids(_run(project, {"D3"}), "D3")
    assert len(issues) == 1
    assert issues[0].details["stored"] == 750.0
    assert round(issues[0].details["computed"]) == 100


def test_d3_tolerates_small_rounding_differences(qgis_app):
    """100.4 vs 100.0 is inside the 1% / 0.5-unit allowance."""
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "duzina_m": 100.4}, _line((0, 0), (100, 0))),
    ]))
    assert _ids(_run(project, {"D3"}), "D3") == []


def test_d3_checks_total_equals_length_plus_slack(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "ok", "duzina_m": 100.0, "slack_m": 10.0,
          "total_len_m": 110.0}, _line((0, 0), (100, 0))),
        ({"fiberq_uuid": "bad", "duzina_m": 100.0, "slack_m": 10.0,
          "total_len_m": 999.0}, _line((0, 10), (100, 10))),
    ]))
    issues = _ids(_run(project, {"D3"}), "D3")
    assert len(issues) == 1
    assert issues[0].details["total_len_m"] == 999.0
    assert issues[0].details["expected"] == 110.0


def test_d3_checks_route_kilometres_against_metres(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer(
        "Route", "LineString",
        ("fiberq_uuid:string", "duzina:double", "duzina_km:double"),
        [({"fiberq_uuid": "r1", "duzina": 1000.0, "duzina_km": 7.5},
          _line((0, 0), (1000, 0)))],
    ))
    issues = _ids(_run(project, {"D3"}), "D3")
    km = [i for i in issues if "duzina_km" in i.details]
    assert len(km) == 1
    assert km[0].details["expected"] == 1.0


def test_d3_measures_a_geographic_crs_rather_than_skipping_it(qgis_app):
    """A geographic CRS is measurable -- the ellipsoid comes from the CRS itself.

    One degree of longitude at the equator is ~111 km, so a stored 100.0 m is a
    genuine mismatch and D3 should say so, not shrug.
    """
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "duzina_m": 100.0}, _line((0, 0), (1, 0))),
    ], crs=GEOGRAPHIC))
    issues = _ids(_run(project, {"D3"}), "D3")
    assert len(issues) == 1
    assert issues[0].severity == vm.Severity.WARNING
    assert not issues[0].details.get("skipped")
    assert issues[0].details["computed"] > 100_000


def test_d3_tolerance_is_configurable(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1", "duzina_m": 130.0}, _line((0, 0), (100, 0))),
    ]))
    assert len(_ids(_run(project, {"D3"}), "D3")) == 1
    loose = vm.ValidationConfig(length_rel_tol=0.5)
    assert _ids(_run(project, {"D3"}, config=loose), "D3") == []


# ---------------------------------------------------------------------------
# D4 -- slack totals
# ---------------------------------------------------------------------------

SLACK_FIELDS = ("fiberq_uuid:string", "tip:string", "duzina_m:double",
                "cable_layer_id:string", "cable_fid:integer", "cable_uuid:string")
#: A slack layer as a pre-1.0 project keeps it: the pair under its Serbian names, no Cable FiberQ UUID.
SLACK_LEGACY_PAIR_FIELDS = ("fiberq_uuid:string", "tip:string", "duzina_m:double",
                            "kabl_layer_id:string", "kabl_fid:integer")
#: D4's two messages.
D4_DIFFERS = "{field} ({stored}) should equal the {count} slack loop(s) that name this cable ({expected})"
D4_EMPTY = "{field} is empty but should equal the {count} slack loop(s) that name this cable ({expected})"


def _cables(project, slacks, name="Underground cables", fields=CABLE_FIELDS, slack_field="slack_m"):
    """A memory cable layer: ``slacks`` = [(FiberQ ID, stored slack total)], a 100 m cable each, fids 1, 2, ..."""
    layer = _layer(name, "LineString", fields, [
        ({"fiberq_uuid": uuid, slack_field: slack}, _line((0, 10 * row), (100, 10 * row)))
        for row, (uuid, slack) in enumerate(slacks)])
    project.addMapLayer(layer)
    return layer


def _loops(project, rows, name="Optical slack"):
    """A memory slack layer: ``rows`` = [(cable layer id, cable fid, Cable FiberQ UUID, metres, own FiberQ ID)]."""
    layer = _layer(name, "Point", SLACK_FIELDS, [
        ({"fiberq_uuid": own, "tip": "Terminal", "duzina_m": metres, "cable_layer_id": layer_id,
          "cable_fid": fid, "cable_uuid": uuid}, QgsGeometry.fromPointXY(QgsPointXY(0, 0)))
        for layer_id, fid, uuid, metres, own in rows])
    project.addMapLayer(layer)
    return layer


def _d4(project):
    """D4's findings: ``[(layer, fid, message)]``."""
    return [(i.layer_name, i.feature_id, i.message) for i in _ids(_run(project, {"D4"}), "D4")]


def test_d4_accepts_slack_totals_that_equal_their_loops(qgis_app):
    """Each cable's slack_m is the sum of the loops that name it, to within the length tolerance, and a cable
    with no loop stores 0 (new API; mutant: the totals compared exactly, which reports the 15.3 m cable)."""
    project = QgsProject()
    cables = _cables(project, [("u-c1", 30.0), ("u-c2", 15.3), ("u-c3", 0.0)])
    _loops(project, [(cables.id(), 1, "u-c1", 10.0, "s-1"), (cables.id(), 1, "u-c1", 20.0, "s-2"),
                     (cables.id(), 2, "u-c2", 15.0, "s-3")])
    assert _d4(project) == []


def test_d4_flags_a_slack_total_its_loops_disagree_with(qgis_app):
    """A cable storing 0 m of slack while two 15 m loops name it: one warning on the cable, with both numbers,
    the loops counted and a fix hint, in the column its layer keeps the total in (new API)."""
    project = QgsProject()
    cables = _cables(project, [("u-c1", 0.0), ("u-c2", 15.0)])
    aerial = _cables(project, [("u-a1", 5.0)], name="Aerial cables",
                     fields=("fiberq_uuid:string", "duzina_m:double", "slack:double"), slack_field="slack")
    _loops(project, [(cables.id(), 1, "u-c1", 15.0, "s-1"), (cables.id(), 1, "u-c1", 15.0, "s-2"),
                     (cables.id(), 2, "u-c2", 15.0, "s-3"), (aerial.id(), 1, "u-a1", 12.5, "s-4")])

    issues = _ids(_run(project, {"D4"}), "D4")
    assert [(i.layer_name, i.feature_id) for i in issues] == [("Aerial cables", 1), ("Underground cables", 1)]
    legacy, found = issues
    assert (found.severity, found.category) == (vm.Severity.WARNING, "domain")
    assert found.message == D4_DIFFERS.format(field="slack_m", stored="0", count=2, expected="30")
    assert found.details == {"field": "slack_m", "stored": 0.0, "expected": 30.0, "loops": 2}
    assert (found.fiberq_uuid, found.where) == ("u-c1", (50.0, 0.0))
    assert "slack_m" in found.fix_hint
    assert legacy.message == D4_DIFFERS.format(field="slack", stored="5", count=1, expected="12.5")


def test_d4_counts_loops_named_by_the_pre_1_0_pair_and_by_fiberq_id(qgis_app):
    """A pre-1.0 slack layer names its cable by kabl_layer_id and kabl_fid; a 1.8.0 one by the Cable FiberQ UUID
    first, whatever a stale pair says, and by the pair where the row holds no ID. Every such loop counts toward
    the cable it names (new API; mutants: the pair alone, or the ID alone)."""
    project = QgsProject()
    cables = _cables(project, [("u-c1", 0.0), ("u-c2", 0.0)])
    project.addMapLayer(_layer("Opticke_rezerve", "Point", SLACK_LEGACY_PAIR_FIELDS, [
        ({"fiberq_uuid": "s-1", "tip": "Terminal", "duzina_m": 10.0, "kabl_layer_id": cables.id(), "kabl_fid": 1},
         QgsGeometry.fromPointXY(QgsPointXY(0, 0)))]))
    _loops(project, [(cables.id(), 1, None, 5.0, "s-2"), (cables.id(), 2, "u-c1", 20.0, "s-3")])

    assert _d4(project) == [
        ("Underground cables", 1, D4_DIFFERS.format(field="slack_m", stored="0", count=3, expected="35"))]


def test_d4_is_skipped_where_no_slack_layer_is_found_and_adds_no_layer(qgis_app):
    """With no slack layer in the project there is nothing to sum: the 10 m a cable stores is left alone, and the
    run adds no slack layer and no column (new API; mutant: the slack layer FiberQ's tools make, made for the
    run)."""
    project = QgsProject()
    cables = _cables(project, [("u-c1", 10.0)])
    layers, columns = sorted(project.mapLayers()), cables.fields().names()
    assert _d4(project) == []
    assert (sorted(project.mapLayers()), cables.fields().names()) == (layers, columns)


def test_d4_leaves_a_cable_layer_alone_when_a_slack_layer_cannot_be_summed(qgis_app):
    """A slack layer with no length column, or no cable reference columns: FiberQ's slack totals refuse to sum
    such a layer, so D4 does not report its cables either (new API; mutant: the layer summed all the same)."""
    no_length = ("fiberq_uuid:string", "cable_layer_id:string", "cable_fid:integer", "cable_uuid:string")
    no_pair = ("fiberq_uuid:string", "duzina_m:double", "cable_uuid:string")
    for fields in (no_length, no_pair):
        project = QgsProject()
        cables = _cables(project, [("u-c1", 30.0)])
        values = {"fiberq_uuid": "s-1", "cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": "u-c1",
                  "duzina_m": 5.0}
        names = [spec.split(":")[0] for spec in fields]
        project.addMapLayer(_layer("Optical slack", "Point", fields, [
            ({name: values[name] for name in names}, QgsGeometry.fromPointXY(QgsPointXY(0, 0)))]))
        assert _d4(project) == [], fields


def test_d4_reads_an_empty_slack_total(qgis_app):
    """An empty slack_m is fine on a cable no loop names, and wrong on one that loops name; a value that is no
    number never equals the loops (new API; mutants: an empty total read as 0; a value that is no number
    compared as one)."""
    project = QgsProject()
    cables = _cables(project, [("u-c1", None), ("u-c2", None)])
    _cables(project, [("u-a1", "abc")], name="Aerial cables",
            fields=("fiberq_uuid:string", "duzina_m:double", "slack_m:string"))
    _loops(project, [(cables.id(), 2, "u-c2", 15.0, "s-1")])

    issues = _ids(_run(project, {"D4"}), "D4")
    assert [(i.layer_name, i.feature_id, i.message) for i in issues] == [
        ("Aerial cables", 1, D4_DIFFERS.format(field="slack_m", stored="abc", count=0, expected="0")),
        ("Underground cables", 2, D4_EMPTY.format(field="slack_m", count=1, expected="15"))]
    assert issues[1].details == {"field": "slack_m", "stored": None, "expected": 15.0, "loops": 1}


def test_d4_counts_every_loop_even_two_that_share_a_fiberq_id(qgis_app):
    """A loop copied and pasted with QGIS keeps the FiberQ ID of the one it copies: two loops, both counted, as
    FiberQ's slack totals count them (new API; mutant: loops counted once by their own FiberQ ID)."""
    project = QgsProject()
    cables = _cables(project, [("u-c1", 30.0), ("u-c2", 15.0)])
    _loops(project, [(cables.id(), 1, "u-c1", 15.0, "s-1"), (cables.id(), 1, "u-c1", 15.0, "s-1"),
                     (cables.id(), 2, "u-c2", 15.0, "s-2"), (cables.id(), 2, "u-c2", 15.0, "s-2")])
    assert _d4(project) == [
        ("Underground cables", 2, D4_DIFFERS.format(field="slack_m", stored="15", count=2, expected="30"))]


def test_d4_leaves_a_cable_whose_fiberq_id_another_cable_holds_to_b4(qgis_app):
    """Two cables holding one FiberQ ID are B4's finding, and which of them a loop's ID names is not D4's to
    guess: both are left alone, and a cable beside them is still checked (new API; mutant: such cables
    checked)."""
    project = QgsProject()
    cables = _cables(project, [("u-dup", 20.0), ("u-dup", 50.0), ("u-c3", 5.0)])
    _loops(project, [(cables.id(), 1, "u-dup", 20.0, "s-1")])
    assert _d4(project) == [
        ("Underground cables", 3, D4_DIFFERS.format(field="slack_m", stored="5", count=0, expected="0"))]


#: Validate on one GeoPackage in an automatic transaction group whose layers edit, in a child process: a check that
#: never returns fails its test there and leaves the run going.
GROUP_DRIVER = r'''
import json
import os
import sys

sys.path[:0] = [@@REPO@@]
from qgis.core import (QgsApplication, QgsCoordinateTransformContext, QgsFeature, QgsGeometry, QgsPointXY,
                       QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], False)
APP.initQgis()
PATH = os.path.join(os.getcwd(), "group.gpkg")


def table(name, geometry, fields):
    layer = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    assert QgsVectorFileWriter.writeAsVectorFormatV3(layer, PATH, QgsCoordinateTransformContext(), options)[0] == 0
    return QgsVectorLayer("%s|layername=%s" % (PATH, name), name.replace("_", " "), "ogr")


def add(layer, rows):
    features = []
    for xy, values in rows:
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(0, xy), QgsPointXY(100, xy)])
                            if layer.name() == "Underground cables" else QgsGeometry.fromPointXY(QgsPointXY(*xy)))
        for name, value in values.items():
            feature.setAttribute(name, value)
        features.append(feature)
    assert layer.dataProvider().addFeatures(features)[0]


link = "&field=cable_layer_id:string&field=cable_fid:integer&field=cable_uuid:string&field=fiberq_uuid:string"
cables = table("Underground_cables", "LineString", "field=naziv:string&field=slack_m:double&field=fiberq_uuid:string")
slack = table("Optical_slack", "Point", "field=duzina_m:double" + link)
breaks = table("Fiber_break", "Point", "field=distance_m:double" + link)
project = QgsProject.instance()
if hasattr(project, "setTransactionMode"):
    from qgis.core import Qgis
    project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
else:
    project.setAutoTransaction(True)
project.addMapLayers([cables, slack, breaks])
add(cables, [(100.0 * i, {"naziv": "C-%d" % i, "slack_m": 99.0 if i < 4 else 20.0, "fiberq_uuid": "u-c%d" % i})
             for i in range(1, 5)])
add(slack, [((50.0, 100.0 * i + 2), {"duzina_m": 20.0, "cable_layer_id": cables.id(), "cable_fid": i,
                                     "cable_uuid": "u-c%d" % i, "fiberq_uuid": "s-%d" % i}) for i in range(1, 5)]
    + [((10.0 * i, 900.0), {"duzina_m": 5.0, "cable_layer_id": cables.id(), "cable_fid": 998,
                            "fiberq_uuid": "s-x%d" % i}) for i in (1, 2)])
add(breaks, [((5.0, 1.0), {"cable_layer_id": breaks.id(), "cable_fid": 1, "fiberq_uuid": "b-self"})]
    + [((10.0 * i, 1.0), {"cable_layer_id": cables.id(), "cable_fid": 999, "fiberq_uuid": "b-x%d" % i})
       for i in (1, 2, 3)])
assert cables.startEditing()
from fiberq.core.validation_manager import run_validation
from fiberq.core.validation_rules import RULES

checked = run_validation(project, rules=[rule for rule in RULES if rule.id in ("B1", "B2", "B3", "D4")])
print("RESULT " + json.dumps({
    "editing": [layer.isEditable() for layer in (cables, slack, breaks)],
    "issues": sorted([issue.rule_id, issue.layer_name, issue.feature_id] for issue in checked.issues),
    "rule_errors": [str(error) for error in checked.rule_errors]}), flush=True)
cables.rollBack()
os._exit(0)
'''


def test_validate_reads_each_row_once_in_an_automatic_group_whose_layers_edit(tmp_path):
    """Validate run while the layers of an automatic transaction group edit (``autoTransaction`` on QGIS 3.22):
    D4 reports each of the three cables whose slack total its loop disagrees with, and B1 and B2 each slack loop
    and fibre break naming no cable, a fibre break naming its own layer included. Before, on QGIS 3.40, 4.2 and
    4.4, a D4 finding read its cable again inside D4's read of the cable layer, and B2 read the fibre break that
    the break naming its own layer names inside its read of that layer: in such a group that read started the
    layer's read over, and Validate never returned."""
    import subprocess

    from support.child import run_driver

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = tmp_path / "validate_in_group.py"
    script.write_text(GROUP_DRIVER.replace("@@REPO@@", repr(repo)), encoding="utf-8")
    try:
        code, result, output = run_driver(tmp_path, script, timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail("Validate did not return within 60 seconds")
    assert code == 0 and result is not None, output
    assert result["editing"] == [True, True, True], "premise: the group's layers edit\n" + output
    assert result["rule_errors"] == [], output
    expected = [["B1", "Optical slack", fid] for fid in (5, 6)]
    expected += [["B2", "Fiber break", fid] for fid in (1, 2, 3, 4)]
    expected += [["D4", "Underground cables", fid] for fid in (1, 2, 3)]
    assert result["issues"] == sorted(expected), output


# ---------------------------------------------------------------------------
# E1 -- CRS consistency
# ---------------------------------------------------------------------------

def test_e1_is_clean_for_one_projected_crs(qgis_app):
    from qgis.core import QgsCoordinateReferenceSystem

    project = QgsProject()
    project.setCrs(QgsCoordinateReferenceSystem(METRIC))
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (100, 0))),
    ]))
    project.addMapLayer(_layer(
        "ODF", "Point", ("fiberq_uuid:string",),
        [({"fiberq_uuid": "n1"}, QgsGeometry.fromPointXY(QgsPointXY(0, 0)))]))
    assert _ids(_run(project, {"E1"}), "E1") == []


def test_e1_flags_a_project_with_no_crs(qgis_app):
    """An unset project CRS costs the existing data nothing -- every rule reads
    the layer CRS -- but the canvas has no projection, so the next feature drawn
    is placed in an undefined system.

    From the field: QGIS 3.40 opening a project saved by QGIS 4.2 drops the
    project CRS, and the layers keep theirs. Nothing reported it.
    """
    project = QgsProject()  # deliberately no setCrs
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (100, 0))),
    ]))

    unset = [i for i in _ids(_run(project, {"E1"}), "E1")
             if i.details.get("unset")]
    assert len(unset) == 1
    assert unset[0].severity == vm.Severity.WARNING
    assert unset[0].fix_hint


def test_e1_flags_mixed_crs(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (100, 0))),
    ]))
    project.addMapLayer(_layer(
        "ODF", "Point", ("fiberq_uuid:string",),
        [({"fiberq_uuid": "n1"}, QgsGeometry.fromPointXY(QgsPointXY(0, 0)))],
        crs=GEOGRAPHIC))
    mixed = [i for i in _ids(_run(project, {"E1"}), "E1") if "crs_list" in i.details]
    assert len(mixed) == 1
    assert set(mixed[0].details["crs_list"]) == {METRIC, GEOGRAPHIC}


def test_e1_flags_a_geographic_crs_because_tolerances_are_in_degrees(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (1, 0))),
    ], crs=GEOGRAPHIC))
    geographic = [i for i in _ids(_run(project, {"E1"}), "E1")
                  if i.details.get("geographic")]
    assert len(geographic) == 1
    assert geographic[0].severity == vm.Severity.WARNING
    # The hint must name the fix that works: no dialog changes the tolerance
    # (it can be set from the Python console, docs/validation-rules.md,
    # "Configuring the rules"), and a tolerance in degrees is no fix for
    # working in degrees.
    assert "tolerance" not in geographic[0].fix_hint.lower()
    assert "projected CRS" in geographic[0].fix_hint


# ---------------------------------------------------------------------------
# E2 -- geometry health
# ---------------------------------------------------------------------------

def test_e2_flags_missing_geometry_as_an_error(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer(
        "ODF", "Point", ("fiberq_uuid:string",),
        [({"fiberq_uuid": "n1"}, None)]))
    issues = _ids(_run(project, {"E2"}), "E2")
    assert len(issues) == 1
    assert issues[0].severity == vm.Severity.ERROR


def test_e2_flags_a_zero_length_line(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((5, 5), (5, 5))),
    ]))
    issues = _ids(_run(project, {"E2"}), "E2")
    assert len(issues) == 1
    assert issues[0].severity == vm.Severity.WARNING


def test_e2_flags_a_self_crossing_line(qgis_app):
    """A self-crossing LineString is OGC-valid, so this needs isSimple()."""
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (100, 100), (0, 100), (100, 0))),
    ]))
    issues = _ids(_run(project, {"E2"}), "E2")
    assert len(issues) == 1
    assert issues[0].details["expected_geometry"] == "LineString"


def test_e2_accepts_a_normal_line(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((0, 0), (100, 0), (200, 50))),
    ]))
    assert _ids(_run(project, {"E2"}), "E2") == []


def test_e2_flags_a_bowtie_polygon(qgis_app):
    project = QgsProject()
    bowtie = QgsGeometry.fromPolygonXY([[
        QgsPointXY(0, 0), QgsPointXY(100, 100),
        QgsPointXY(100, 0), QgsPointXY(0, 100), QgsPointXY(0, 0),
    ]])
    project.addMapLayer(_layer(
        "Service Area", "Polygon",
        ("fiberq_uuid:string", "area_m2:double", "perim_m:double"),
        [({"fiberq_uuid": "a1"}, bowtie)]))
    issues = _ids(_run(project, {"E2"}), "E2")
    assert len(issues) == 1
    assert issues[0].details["expected_geometry"] == "Polygon"


# ---------------------------------------------------------------------------
# Regressions found by running against real projects (QGIS 4.2, EPSG:3857)
# ---------------------------------------------------------------------------

def test_d1_accepts_the_english_labels_the_plugin_actually_stores(qgis_app):
    """FiberQ stores "Optical"/"Copper"; older projects hold opticki / bakarnI until
    the layer is restyled (schema.py ``legacy_values``). All four must pass, or
    every cable in one project or the other is flagged."""
    project = QgsProject()
    project.addMapLayer(_layer(
        "Underground cables", "LineString",
        ("fiberq_uuid:string", "tip:string"),
        [({"fiberq_uuid": "c1", "tip": "Optical"}, _line((0, 0), (100, 0))),
         ({"fiberq_uuid": "c2", "tip": "opticki"}, _line((0, 10), (100, 10))),
         ({"fiberq_uuid": "c3", "tip": "bakarnI"}, _line((0, 20), (100, 20))),
         ({"fiberq_uuid": "c4", "tip": "Copper"}, _line((0, 30), (100, 30)))],
    ))
    assert _ids(_run(project, {"D1"}), "D1") == []


def test_d1_still_catches_genuine_garbage(qgis_app):
    """Widening the domain must not blunt the rule."""
    project = QgsProject()
    project.addMapLayer(_layer(
        "Underground cables", "LineString",
        ("fiberq_uuid:string", "tip:string"),
        [({"fiberq_uuid": "c1", "tip": "banana"}, _line((0, 0), (100, 0)))],
    ))
    assert len(_ids(_run(project, {"D1"}), "D1")) == 1


def test_d3_measures_ground_length_not_projected_length(qgis_app):
    """The Web Mercator regression.

    The plugin writes duzina_m with QgsDistanceArea + the project ellipsoid, i.e.
    true ground metres. Comparing that to a raw geometry length in EPSG:3857 is
    off by 1/cos(latitude) -- about 1.41x at 45 degrees -- so every length in a
    normal project looked ~41% wrong.

    This line spans 100 projected units at a realistic Serbian northing; its true
    ground length is ~71 m. Storing the ground length must validate cleanly.
    """
    project = QgsProject()
    # setEllipsoid() is a silent no-op while the project CRS is unset -- it leaves
    # the ellipsoid at "NONE". The CRS has to be set first.
    project.setCrs(QgsCoordinateReferenceSystem(METRIC))
    project.setEllipsoid("EPSG:7030")  # WGS 84
    assert project.ellipsoid() == "EPSG:7030"
    northing = 5589866  # ~44.8 N, from the reported project
    layer = _layer("Underground cables", "LineString", CABLE_FIELDS, [
        ({"fiberq_uuid": "c1"}, _line((2344313, northing), (2344413, northing))),
    ])
    project.addMapLayer(layer)

    from qgis.core import QgsDistanceArea
    da = QgsDistanceArea()
    da.setSourceCrs(layer.crs(), project.transformContext())
    da.setEllipsoid(project.ellipsoid())
    ground = da.measureLength(next(layer.getFeatures()).geometry())

    # Sanity: the projection really does inflate by ~1.41 here.
    assert 1.35 < 100.0 / ground < 1.45, ground

    layer.startEditing()
    for feat in layer.getFeatures():
        layer.changeAttributeValue(
            feat.id(), layer.fields().indexOf("duzina_m"), round(ground, 2))
    layer.commitChanges()

    assert _ids(_run(project, {"D3"}), "D3") == []


def test_d3_tolerates_rounded_kilometres(qgis_app):
    """duzina_km is stored rounded, so a 34.5 m route legitimately reads 0.03."""
    project = QgsProject()
    project.addMapLayer(_layer(
        "Route", "LineString",
        ("fiberq_uuid:string", "duzina:double", "duzina_km:double"),
        [({"fiberq_uuid": "r1", "duzina": 34.5, "duzina_km": 0.03},
          _line((0, 0), (34.5, 0)))],
    ))
    km = [i for i in _ids(_run(project, {"D3"}), "D3") if "duzina_km" in i.details]
    assert km == []


def test_d3_still_catches_a_wrong_kilometre_value(qgis_app):
    project = QgsProject()
    project.addMapLayer(_layer(
        "Route", "LineString",
        ("fiberq_uuid:string", "duzina:double", "duzina_km:double"),
        [({"fiberq_uuid": "r1", "duzina": 1000.0, "duzina_km": 7.5},
          _line((0, 0), (1000, 0)))],
    ))
    km = [i for i in _ids(_run(project, {"D3"}), "D3") if "duzina_km" in i.details]
    assert len(km) == 1


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def test_registry_holds_the_full_v140_core_set(qgis_app):
    ids = [r.id for r in vr.RULES]
    assert ids == ["A1", "A2", "A3", "B1", "B2", "B3", "B4",
                   "C1", "C2", "D1", "D2", "D3", "D4", "E1", "E2"]
    assert len(ids) == len(set(ids))
    for rule in vr.RULES:
        assert rule.title and rule.category and callable(rule.check)
        assert isinstance(rule.default_severity, vm.Severity)


def test_a_clean_project_passes_every_rule(qgis_app):
    """End-to-end: a small, correct project produces no issues at all."""
    from qgis.core import QgsCoordinateReferenceSystem

    project = QgsProject()
    project.setCrs(QgsCoordinateReferenceSystem(METRIC))
    cables = _layer("Underground cables", "LineString", CABLE_FIELDS + (
        "tip:string", "naziv:string"), [
        ({"fiberq_uuid": "c1", "tip": "opticki", "broj_vlakana": 24,
          "broj_cevcica": 2, "slabljenje_dbkm": 0.35, "duzina_m": 100.0,
          "slack_m": 10.0, "total_len_m": 110.0}, _line((0, 0), (100, 0))),
    ])
    project.addMapLayer(cables)
    project.addMapLayer(_layer(
        "ODF", "Point", ("fiberq_uuid:string", "naziv:string",
                         "kapacitet:integer", "stanje:string"),
        [({"fiberq_uuid": "n1", "naziv": "ODF-1", "kapacitet": 48,
           "stanje": "Planned"}, QgsGeometry.fromPointXY(QgsPointXY(0, 0))),
         ({"fiberq_uuid": "n2", "naziv": "ODF-2", "kapacitet": 48,
           "stanje": "Built"}, QgsGeometry.fromPointXY(QgsPointXY(100, 0)))]))

    result = vm.run_validation(project)
    assert not result.rule_errors, result.rule_errors
    assert result.issues == [], [(i.rule_id, i.message) for i in result.issues]
    assert len(result.ran_rules) == len(vr.RULES)


# ---------------------------------------------------------------------------
# Legacy field names (pre-1.0 projects)
# ---------------------------------------------------------------------------

SLACK_LEGACY_FIELDS = ("fiberq_uuid:string", "kabl_layer_id:string",
                       "kabl_fid:integer", "duzina_m:double")


def test_b1_sees_through_the_legacy_serbian_fk_field_names(qgis_app):
    """A real QGIS 3.40 project's Optical slack carries kabl_fid / kabl_layer_id.

    The identity migration renames nothing but fiberq_uuid, so those names survive
    forever. Looking only for cable_fid skipped the layer outright -- an
    ERROR-severity rule that silently never ran, on a project reported clean.
    """
    project = QgsProject()
    project.addMapLayer(_layer("Optical slack", "Point", SLACK_LEGACY_FIELDS, [
        ({"fiberq_uuid": "s1", "kabl_layer_id": "no-such-layer", "kabl_fid": 1},
         QgsGeometry.fromPointXY(QgsPointXY(0, 0))),
    ]))
    issues = _ids(_run(project, {"B1"}), "B1")
    assert len(issues) == 1
    assert issues[0].severity == vm.Severity.ERROR


def test_d1_checks_a_legacy_named_enum_field(qgis_app):
    """polaganje_kabla is the pre-rename cable_laying; it must still be checked."""
    project = QgsProject()
    project.addMapLayer(_layer(
        "Underground cables", "LineString",
        ("fiberq_uuid:string", "polaganje_kabla:string"), [
            ({"fiberq_uuid": "c1", "polaganje_kabla": "Sideways"},
             _line((0, 0), (1, 0))),
        ]))
    issues = _ids(_run(project, {"D1"}), "D1")
    assert len(issues) == 1
    assert "polaganje_kabla" in issues[0].message
