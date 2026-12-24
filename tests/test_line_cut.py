# SPDX-License-Identifier: GPL-3.0-or-later
"""Where Cut infrastructure cuts a line, and into what (``fiberq/core/line_cut.py``).

v1.7.0's Cut walked only the part of a multipart line with the most vertices, cut it with straight segments of X
and Y alone, and kept that part only: every other part was lost, Z and M were dropped, and a curve came back as
straight segments. The plan works over every part: the part clicked is cut with ``curveSubstring``, the parts
before it go with the first half and the parts after it with the second, and each half is built in the layer's
geometry type. The half that is not shorter keeps the feature, the first on a tie, by the measure the caller gives
(Cut infrastructure gives the length on the ground), the planar length without one. A click at either end of the
whole line, beyond the tolerance, on no geometry or on halves the layer cannot hold is refused with a reason.

The module touches no layer, so each test builds geometries from WKT. All of it is new API: each test names the
mutant of ``line_cut`` it fails on.
"""
import pytest
from qgis.core import QgsGeometry, QgsPointXY, QgsWkbTypes

from fiberq.core import line_cut


def _plan(wkt, x, y=0.0, tolerance=1.0, wkb_type=None):
    return line_cut.plan_cut(QgsGeometry.fromWkt(wkt), QgsPointXY(x, y), tolerance, wkb_type)


def _type(name):
    """The WKB type of the geometry type ``name``, read from QGIS: its enum moved between QGIS 3 and 4."""
    return QgsGeometry.fromWkt("%s EMPTY" % name).wkbType()


def _xy(point):
    return round(point.x(), 9), round(point.y(), 9)


@pytest.mark.parametrize("x, kept_first", [(40.0, False), (70.0, True)])
def test_the_part_that_is_not_shorter_keeps_the_feature(x, kept_first):
    """A cut at 40 % keeps the second part, one at 70 % the first; the halves meet at the cut and their lengths
    add up to the line's (mutant: the shorter part keeps it)."""
    plan = _plan("LineString (0 0, 50 0, 100 0)", x)
    assert isinstance(plan, line_cut.CutPlan), plan
    assert plan.keep_is_first is kept_first
    assert plan.keep_geometry.length() == pytest.approx(max(x, 100.0 - x))
    assert plan.new_geometry.length() == pytest.approx(min(x, 100.0 - x))
    assert plan.first.length() + plan.second.length() == pytest.approx(100.0)
    assert _xy(plan.cut_point) == (x, 0.0)
    assert _xy(plan.original_start) == (0.0, 0.0)
    assert _xy(QgsPointXY(plan.first.constGet().endPoint())) == _xy(QgsPointXY(plan.second.constGet().startPoint()))


def test_a_tie_keeps_the_first_part():
    """Two halves of one length: the first keeps the feature, as QGIS's Split decides (mutant: the second)."""
    plan = _plan("LineString (0 0, 100 0)", 50.0)
    assert plan.keep_is_first is True
    assert plan.keep_geometry.asWkt() == plan.first.asWkt()


def test_the_measure_given_decides_which_part_is_not_shorter():
    """A cut at 40 % keeps the second part by planar length; with a measure that counts the first part's 40 as
    more than the second part's 60, the first keeps the feature. The halves are the same either way (new API:
    plan_cut's measure; mutant: the measure is not used)."""
    def weighed(half):
        return half.length() * (2.0 if half.constGet().startPoint().x() == 0.0 else 1.0)

    planar = _plan("LineString (0 0, 50 0, 100 0)", 40.0)
    plan = line_cut.plan_cut(QgsGeometry.fromWkt("LineString (0 0, 50 0, 100 0)"), QgsPointXY(40.0, 0.0), 1.0,
                             measure=weighed)
    assert planar.keep_is_first is False
    assert plan.keep_is_first is True
    assert (plan.first.asWkt(), plan.second.asWkt()) == (planar.first.asWkt(), planar.second.asWkt())


def test_a_multipart_line_keeps_every_part_and_their_order():
    """v1.7.0 cut only the part with the most vertices and dropped the other. A cut on the two-vertex part keeps
    the long part with the first half, in order (mutant: only the part with the most vertices is kept)."""
    wkt = "MultiLineString ((0 0, 10 0, 20 0, 30 0), (40 0, 50 0))"
    plan = _plan(wkt, 45.0, wkb_type=_type("MultiLineString"))
    assert isinstance(plan, line_cut.CutPlan), plan
    assert plan.first.asWkt(0) == "MultiLineString ((0 0, 10 0, 20 0, 30 0),(40 0, 45 0))"
    assert plan.second.asWkt(0) == "MultiLineString ((45 0, 50 0))"
    assert plan.keep_is_first is True
    assert plan.first.length() + plan.second.length() == pytest.approx(40.0)


def test_a_click_where_two_parts_meet_only_shares_the_parts_out():
    """The end of one part: no part is cut, the parts before it and it go first (mutant: refused as an end)."""
    plan = _plan("MultiLineString ((0 0, 10 0), (20 0, 50 0))", 10.0, wkb_type=_type("MultiLineString"))
    assert isinstance(plan, line_cut.CutPlan), plan
    assert plan.first.asWkt(0) == "MultiLineString ((0 0, 10 0))"
    assert plan.second.asWkt(0) == "MultiLineString ((20 0, 50 0))"
    assert plan.keep_is_first is False


def test_z_and_m_are_kept_and_interpolated_at_the_cut():
    """v1.7.0 rebuilt each half from X and Y alone (mutant: the halves rebuilt from X and Y)."""
    plan = _plan("LineString ZM (0 0 0 0, 10 0 10 100)", 4.0)
    first, second = plan.first.constGet(), plan.second.constGet()
    for half in (first, second):
        assert QgsWkbTypes.hasZ(half.wkbType()) and QgsWkbTypes.hasM(half.wkbType()), half.asWkt()
    end, start = first.endPoint(), second.startPoint()
    assert (end.z(), end.m()) == pytest.approx((4.0, 40.0))
    assert (start.z(), start.m()) == pytest.approx((4.0, 40.0))


def test_a_curve_stays_a_curve():
    """An arc then a straight run, cut in the straight run: the first half keeps the arc, and the lengths add up
    (mutant: the halves rebuilt from X and Y, which straightens the arc). GEOS locates the click on the arc in
    straight segments, 0.0002 short of its 15.7, so the cut lands that far before the point clicked."""
    geometry = QgsGeometry.fromWkt("CompoundCurve (CircularString (0 0, 5 5, 10 0), (10 0, 20 0))")
    plan = line_cut.plan_cut(geometry, QgsPointXY(15.0, 0.0), 1.0, _type("CompoundCurve"))
    assert QgsWkbTypes.isCurvedType(plan.first.wkbType()), plan.first.asWkt()
    assert "CircularString" in plan.first.asWkt()
    assert plan.first.length() + plan.second.length() == pytest.approx(geometry.length())
    assert plan.new_geometry.length() == pytest.approx(5.0, abs=5e-4)
    assert plan.cut_point.distance(QgsPointXY(15.0, 0.0)) < 5e-4


def test_the_halves_take_the_layer_s_geometry_type():
    """A single line in a multi layer is cut into two multi lines (mutant: the halves keep the line's type)."""
    plan = _plan("LineString (0 0, 100 0)", 30.0, wkb_type=_type("MultiLineString"))
    assert QgsWkbTypes.isMultiType(plan.first.wkbType()) and QgsWkbTypes.isMultiType(plan.second.wkbType())


def test_a_click_on_the_end_of_an_arc_is_refused_as_an_end():
    """GEOS measures a curve in straight segments, 0.0002 short of this arc's length at its end (measured on
    3.22, 3.40 and 4.4): the end point itself still counts as the end (mutant: the point is not compared)."""
    assert _plan("CircularString (0 0, 5 5, 10 0)", 10.0) == line_cut.END
    assert _plan("CircularString (0 0, 5 5, 10 0)", 0.0) == line_cut.END


@pytest.mark.parametrize("wkt, x, y, layer_type, reason", [
    ("LineString (0 0, 100 0)", 0.0, 0.0, None, line_cut.END),
    ("LineString (0 0, 100 0)", 100.0, 0.0, None, line_cut.END),
    ("LineString (0 0, 100 0)", 120.0, 0.0, None, line_cut.FAR),
    ("LineString (0 0, 100 0)", 50.0, 5.0, None, line_cut.FAR),
    ("LineString EMPTY", 0.0, 0.0, None, line_cut.EMPTY),
    ("Point (0 0)", 0.0, 0.0, None, line_cut.UNSUPPORTED),
    ("MultiLineString ((0 0, 10 0), (20 0, 30 0))", 25.0, 0.0, "LineString", line_cut.UNSUPPORTED),
    ("CircularString (0 0, 5 5, 10 0)", 5.0, 5.0, "MultiLineString", line_cut.UNSUPPORTED),
])
def test_what_cannot_be_cut_is_refused_with_its_reason(wkt, x, y, layer_type, reason):
    """Either end of the whole line, beyond the tolerance, no geometry, no line, and halves the layer cannot hold:
    two parts in a single-line layer, an arc in a straight-line one (mutant: no check of the layer's type)."""
    assert _plan(wkt, x, y, wkb_type=_type(layer_type) if layer_type else None) == reason


def test_the_preview_finds_the_nearest_point_over_every_part():
    """The cross and the click use the nearest point of any part, with its distance; none beyond the tolerance
    (mutant: only the first part is looked at)."""
    geometry = QgsGeometry.fromWkt("MultiLineString ((0 0, 10 0), (0 10, 10 10))")
    point, distance = line_cut.nearest_on(geometry, QgsPointXY(5.0, 9.0), 2.0)
    assert _xy(point) == (5.0, 10.0) and distance == pytest.approx(1.0)
    assert line_cut.nearest_on(geometry, QgsPointXY(5.0, 5.0), 2.0) is None
    assert line_cut.nearest_on(QgsGeometry(), QgsPointXY(0.0, 0.0), 2.0) is None


#: Two parts of a cable in EPSG:4326 degrees at 44.81 N, along one street 2 m apart (1.8e-5 degrees north-south).
TWO_PARTS_IN_DEGREES = "MultiLineString ((20 44.809982, 20.002 44.809982), (20 44.81, 20.002 44.81))"


def test_in_degrees_the_part_clicked_is_cut_not_another_within_11_m():
    """A click on the second of two parts 2 m apart cuts the second part, at the click, and keeps both; the cross
    sits on it too. QGIS's closest-segment search counts a segment within 1e-4 map units as at distance 0 unless
    told otherwise, about 11 m north-south in degrees, so the first part was taken: the cut fell on it, 2 m from
    the click (mutant: the default epsilon)."""
    plan = _plan(TWO_PARTS_IN_DEGREES, 20.0015, 44.81, tolerance=0.0005, wkb_type=_type("MultiLineString"))
    assert isinstance(plan, line_cut.CutPlan), plan
    assert _xy(plan.cut_point) == (20.0015, 44.81)
    assert plan.first.constGet().numGeometries() == 2 and plan.second.constGet().numGeometries() == 1
    assert _xy(QgsPointXY(plan.first.constGet().geometryN(0).endPoint())) == (20.002, 44.809982)
    assert plan.first.length() + plan.second.length() == pytest.approx(0.004)
    point, distance = line_cut.nearest_on(QgsGeometry.fromWkt(TWO_PARTS_IN_DEGREES), QgsPointXY(20.001, 44.8100045),
                                          0.0005)
    assert _xy(point) == (20.001, 44.81) and distance == pytest.approx(0.0000045)


def test_a_point_counts_toward_the_half_it_is_nearer():
    """Slack loops are given to the half they are nearer; a tie stays with the half that keeps the feature (mutant:
    a tie goes to the new half)."""
    plan = _plan("LineString (0 0, 100 0)", 40.0)
    assert plan.side_of(QgsGeometry.fromPointXY(QgsPointXY(10.0, 3.0))) == line_cut.NEW
    assert plan.side_of(QgsGeometry.fromPointXY(QgsPointXY(90.0, 3.0))) == line_cut.KEEP
    assert plan.side_of(QgsGeometry.fromPointXY(QgsPointXY(40.0, 3.0))) == line_cut.KEEP
