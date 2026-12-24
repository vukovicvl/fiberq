"""
FiberQ - Where Cut infrastructure cuts a line, and into what

Cut infrastructure (:mod:`fiberq.addons.infrastructure_cut`) cuts one line
feature in two at the point clicked. This module plans the cut and touches no
layer:

* :func:`nearest_on` gives the point of a line nearest a click, over all its
  parts: the preview cross and the click use it;
* :func:`plan_cut` gives the two halves (:class:`CutPlan`), or the reason it
  cannot cut there.

The part clicked is cut with ``curveSubstring``, so each half keeps the Z and M
values of the line, interpolated at the cut, and its curves. The parts before
the part clicked go with the first half and the parts after it with the
second, so a multipart line keeps every part; a click where two parts meet only
shares the parts out. A click at either end of the whole line is refused, since
one half would be empty. Each half is built in the layer's geometry type.

The half that is not shorter keeps the feature, its feature number and its
FiberQ ID, the first half on a tie; the other half becomes a new feature.
Cut infrastructure measures the halves on the ground, as its message gives
their lengths and the user guide speaks of the longer part: in degrees, the
planar length ``QgsGeometry.length()`` can take the shorter part on the ground
for the longer one. :func:`plan_cut` compares planar lengths when it is given
no measure.

On a curve, the point clicked is located along the line as GEOS measures it, in
straight segments, so the cut can land about a hundred-thousandth of the length
of the arcs before it from the point clicked (measured on QGIS 3.22, 3.40 and
4.4: 0.0002 map units on a line that starts with an arc 15.7 long), and a click
at the end of an arc measures that much short of the arc's length: a click on a
part's first or last point counts as there whatever the distance says. Both
halves meet at the cut all the same, and their lengths add up to the line's.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import math
from dataclasses import dataclass
from typing import Optional, Tuple, Union

from qgis.core import QgsGeometry, QgsMultiCurve, QgsMultiLineString, QgsPointXY, QgsWkbTypes

#: :func:`plan_cut`'s refusals: the click is beyond the tolerance from the line, at either end of the whole line,
#: on no geometry, or on one it cannot cut (not a line, or halves the layer's geometry type cannot hold).
FAR = "far"
END = "end"
EMPTY = "empty"
UNSUPPORTED = "unsupported"

#: How close to an end of a part, as a share of the part's length (and never under that many map units), a cut
#: counts as at that end.
_AT_END = 1e-9

#: The half a geometry is nearer, for :meth:`CutPlan.side_of`.
KEEP = "keep"
NEW = "new"


@dataclass
class CutPlan:
    """The two halves of a cut line, and which of them keeps the feature."""

    #: The half that holds the line's first vertex.
    first: QgsGeometry
    #: The half that holds the line's last vertex.
    second: QgsGeometry
    #: True when the first half is not shorter than the second, as :func:`plan_cut`'s measure gives their lengths:
    #: it keeps the feature, its feature number and its FiberQ ID.
    keep_is_first: bool
    #: Where the halves meet.
    cut_point: QgsPointXY
    #: The line's first vertex.
    original_start: QgsPointXY

    @property
    def keep_geometry(self) -> QgsGeometry:
        """The half that keeps the feature."""
        return self.first if self.keep_is_first else self.second

    @property
    def new_geometry(self) -> QgsGeometry:
        """The half that becomes a new feature."""
        return self.second if self.keep_is_first else self.first

    def side_of(self, geometry) -> str:
        """:data:`NEW` when ``geometry`` is nearer the new half, else :data:`KEEP` (a tie, or a distance that
        cannot be measured, keeps it with the half that keeps the feature)."""
        keep = self.keep_geometry.distance(geometry)
        new = self.new_geometry.distance(geometry)
        return NEW if 0 <= new < keep else KEEP


def _closest(geometry, point):
    """``(distance, closest point, the number of the vertex after it)`` on ``geometry``, or None.

    The search takes no segment as touching the point unless it does: QGIS's
    default counts every segment within 1e-4 map units as at distance 0, which
    in degrees is about 11 m north-south, so the first of two lines or parts
    that close was taken whichever was nearer."""
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return None
    squared, closest, after, _left = geometry.closestSegmentWithContext(QgsPointXY(point), 0.0)
    if squared < 0 or after < 0:
        return None
    return math.sqrt(squared), QgsPointXY(closest), after


def nearest_on(geometry, point, tolerance) -> Optional[Tuple[QgsPointXY, float]]:
    """The point of the line ``geometry`` nearest ``point``, over all its parts, and its distance; None beyond
    ``tolerance`` (map units) or on no line."""
    found = _closest(geometry, point)
    if found is None or found[0] > tolerance:
        return None
    return found[1], found[0]


def _parts(whole):
    """The parts of the abstract geometry ``whole``, each a copy, and whether it is a multi geometry."""
    if QgsWkbTypes.isMultiType(whole.wkbType()):
        return [whole.geometryN(i).clone() for i in range(whole.numGeometries())], True
    return [whole.clone()], False


def _build(parts, wkb_type):
    """One half of the cut, from ``parts``, in the geometry type ``wkb_type``; None when that type cannot hold
    them."""
    if QgsWkbTypes.isMultiType(wkb_type):
        collection = QgsMultiCurve() if QgsWkbTypes.isCurvedType(wkb_type) else QgsMultiLineString()
        for part in parts:
            if not collection.addGeometry(part.clone()):
                return None
        return QgsGeometry(collection)
    if len(parts) != 1:
        return None
    return QgsGeometry(parts[0].clone())


def plan_cut(geometry, point, tolerance, wkb_type=None, measure=None) -> Union[CutPlan, str]:
    """The cut of the line ``geometry`` at the point of it nearest ``point``, or the reason it cannot cut there.

    ``tolerance`` is how far from the line, in map units, the click may be
    (:data:`FAR` beyond it). ``wkb_type`` is the geometry type of the layer
    the line is in; the halves are built in it (the line's own type when it
    is not given, or is no line type). ``measure`` gives the length of a
    half (a :class:`QgsGeometry`) by which the one that is not shorter keeps
    the feature; the planar ``QgsGeometry.length`` when it is not given. The
    answer is a :class:`CutPlan`, or one of :data:`FAR`, :data:`END`,
    :data:`EMPTY` and :data:`UNSUPPORTED`.
    """
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return EMPTY
    if QgsWkbTypes.geometryType(geometry.wkbType()) != QgsWkbTypes.GeometryType.LineGeometry:
        return UNSUPPORTED
    found = _closest(geometry, point)
    if found is None:
        return EMPTY
    distance, closest, after = found
    if distance > tolerance:
        return FAR
    known, vertex = geometry.vertexIdFromVertexNr(after)
    if not known:
        return UNSUPPORTED
    whole = geometry.constGet()
    parts, multi = _parts(whole)
    hit = vertex.part if multi else 0
    if not 0 <= hit < len(parts):
        return UNSUPPORTED
    part = parts[hit]
    total = part.length()
    along = QgsGeometry(part.clone()).lineLocatePoint(QgsGeometry.fromPointXY(closest))
    if along < 0:
        return UNSUPPORTED
    margin = _AT_END * max(total, 1.0)
    start, end = QgsPointXY(part.startPoint()), QgsPointXY(part.endPoint())
    # The point itself, too: on a curve the distance along it falls short of
    # its length at its end (the module docstring).
    if along <= margin or closest.compare(start, margin):
        if hit == 0:
            return END
        first, second, cut_point = parts[:hit], parts[hit:], start
    elif along >= total - margin or closest.compare(end, margin):
        if hit == len(parts) - 1:
            return END
        first, second, cut_point = parts[:hit + 1], parts[hit + 1:], end
    else:
        head = part.curveSubstring(0.0, along)
        tail = part.curveSubstring(along, total)
        first, second, cut_point = parts[:hit] + [head], [tail] + parts[hit + 1:], QgsPointXY(head.endPoint())
    if wkb_type is None or QgsWkbTypes.geometryType(wkb_type) != QgsWkbTypes.GeometryType.LineGeometry:
        wkb_type = whole.wkbType()
    first_half, second_half = _build(first, wkb_type), _build(second, wkb_type)
    if first_half is None or second_half is None:
        return UNSUPPORTED
    if measure is None:
        measure = QgsGeometry.length
    return CutPlan(first=first_half, second=second_half,
                   keep_is_first=not measure(second_half) > measure(first_half),
                   cut_point=cut_point, original_start=QgsPointXY(parts[0].startPoint()))
