# -*- coding: utf-8 -*-
"""
FiberQ - Cut infrastructure: cut a line feature in two where it is clicked

The tool cuts a line of any line layer whose name suggests a cable, a pipe or
a route, and prefers the active line layer. A cross shows the point of the
nearest line a click would cut; the cut is planned by
:mod:`fiberq.core.line_cut`, over every part of the line, keeping its Z and M
values and its curves.

**The part that is not shorter on the ground keeps the feature**: its feature
number, its FiberQ ID and every attribute. The other part is added as a new
feature with every attribute of the line, ``od`` and ``do`` included, the key
its data source numbers left to the data source, and a FiberQ ID of its own
(``generate_uuid``), bound to it (``bind_carriers``) so that a QGIS copy of it
made before the save does not take it. A line with no FiberQ ID gets an ID of
its own on the part that keeps the feature (``fresh_uuid``), in the same edit.
When the line was added in the edit session before the FiberQ ID column
reached the layer's data source, an edit buffer outside an automatic
transaction group drops that write, and the plugin's queue of cut cables
writes the ID into the data source once the layer is saved, on the one saved
feature with no FiberQ ID that has the part's shape, as the part's edits left
it (:meth:`fiberq.core.cut_links.PendingCuts.late_id`).
Each part's lengths are measured as before (``_update_length_fields``).

**Checks before any write.** The layer must be editable, and the new part must
keep the rules of the layer's data source (a NOT NULL or UNIQUE column, read
by ``QgsVectorLayerUtils.validateAttribute``; the key aside): otherwise
nothing is cut and the message says why. A column QGIS works out itself, a
virtual field or a joined column, is neither written nor checked. A line
added in the edit session before a column was added to the layer's data
source reads blank in that column (:func:`_every_value`); when a column added
in the edit session comes after its values, they do not line up with the
columns until the save, and nothing is cut. On a cable
layer, a FiberQ ID that another cable holds too, and will still hold once the
layers are saved (:func:`fiberq.core.cable_links.other_holders`, standing: a
copy of the cables in another data source, such as the Preview Map's, does
not count, and neither does a copy waiting in an edit session that the
plugin's FiberQ ID sweep gives an ID of its own at its save), leaves all the
slack on the part that keeps the ID, and the message names the other cables.

**Slack.** On a cable layer that keeps a slack total, each loop that names the
cable (:func:`fiberq.core.cable_links.rows_of_cable`, over the slack layers
:func:`fiberq.core.cable_links.slack_layers_of` gives; no layer is created)
counts toward the part it is nearer. The new part's slack total is its loops;
the part that keeps the feature keeps the rest of the stored total, a
hand-typed remainder included, or its own loops when the stored total is
smaller than the new part's loops. A part of a cable cut earlier and not saved
since counts the loops that still name the cable and lie nearer to it than to
the cable's other parts, and, for a new part, the loops that name it, placed
on it since its cut, but for those nearer a part cut from it since, where the
save moves them. The hand-typed remainder a cut leaves on the part that
keeps the feature stays there at the save, whichever part of the cable was
cut (:mod:`fiberq.core.cut_links`). A cut of such a part, a new part or the
part that keeps the cable's FiberQ ID, cannot tell its loops from those of
the cable's other parts when the part, or the part that keeps the cable's
FiberQ ID, is held by more than one feature, a pasted copy say, or the part
that keeps the cable's FiberQ ID by none; when a loop it counts for the part
lies at least as near a feature holding the FiberQ ID of another new part
that more than one feature holds as the part itself (a copy far from the
part hides none of its loops); or when another new part is held by none
while the part cut still reads the slack total its latest cut left on it, as
after a delete (QGIS's Undo of a cut brings back the total from before it).
That cut keeps the part's earlier remainder while the part reads that total,
or the total it read before that cut. So does any cut of such a part while
the part reads the slack total FiberQ's slack tools wrote on it since its
latest cut, Place slack's say
(:func:`fiberq.core.cut_links.note_fiberq_total`): that total is not one
typed, nor is the total such a cut leaves on the part, those metres less
the new part's loops, nor the total of FiberQ's that such a cut read, which
QGIS's Undo of that cut brings back. Otherwise the part's slack total was
typed since its latest cut, and the cut cannot share it out from the loops:
the part that keeps the feature keeps it as typed, and the new part gets the
loops the cut counts on its side. The save keeps that total as typed while
the part reads it, and so does a later cut of the part that cannot tell its
loops either. Validate's D4 reports the part when that total is not its
loops; while a copy still holds the part's FiberQ ID, as in a buffered
transaction group, rule B4 reports the copy instead and D4 leaves the part
alone. The cut keeps, as the part's remainder, the metres of that total
beyond the loops it counts, leaving out a loop that lies at least as near a
copy as the part, which may be the copy's. Once FiberQ's slack tools write
the part's total, Place slack's say, the save gives the part its loops and
that remainder. A slack total typed on a part after the cut is kept at the
save.

**One edit command**, "Cut infrastructure": the feature's new shape and its
changed values, then the new part. A refusal of any write takes the whole
command back and says what was refused. The tool never saves: the layer stays
in edit mode, QGIS's Undo takes the cut back in one step, and saving the layer
keeps it. FiberQ Undo is told of the cut (``FiberQUndoManager.cut``).

**What names the cable follows at the save.** Until then the slack loops,
fibre breaks, relations and pass-through elements keep naming the part that
keeps the feature. A cable that something names is queued with the plugin's
:class:`fiberq.core.cut_links.PendingCuts`, which moves each of them to its
part once the cable layer's save went through; the message says so. The rows
of a copy of the slack or fibre break layer in another data source do not
count (:func:`fiberq.core.cable_links.near_link_layers`). A cable
whose FiberQ ID another cable holds too, as above, is not queued. A tool
built without the plugin has no sweep, so a waiting copy counts there, and
it cuts without moving anything.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import re
import unicodedata

from qgis.core import (Qgis, QgsExpression, QgsFeature, QgsFeatureRequest, QgsFieldConstraints, QgsFields, QgsGeometry,
                       QgsPointXY, QgsProject, QgsRectangle, QgsVectorLayer, QgsVectorLayerUtils, QgsWkbTypes)
from qgis.gui import QgsMapTool, QgsVertexMarker
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from qgis.PyQt.QtGui import QColor, QCursor

from ..core import interchange_fields as fm
from ..core import line_cut, link_entries
from ..core.cable_links import (is_cable_layer, link_fields, near_link_layers, other_holders, rows_of_cable,
                                slack_layers_of, slack_total_field)
from ..core.cut_links import nearest_part
from ..core.identity_sync import describe_holders
from ..core.route_ends import feature_label
from ..i18n import safe_format
from ..utils import steady_reads
from ..utils.logger import get_logger
from ..utils.measure import ground_length
from ..utils.units import format_length
from ..utils.uuid_utils import FIBERQ_UUID_FIELD, bind_carriers, forget_trusted, fresh_uuid, generate_uuid, is_blank

logger = get_logger(__name__)


ELIGIBLE_HINTS = (
    'kabl', 'kabel', 'fiber', 'fo', 'trasa', 'route', 'duct', 'cev', 'cevi', 'pipe',
)

#: The title of the tool's messages, and the name of its edit command.
_TITLE = QT_TRANSLATE_NOOP('FiberQCut', "Cut infrastructure")
_HINT = QT_TRANSLATE_NOOP('FiberQCut', "Click on the line (left click) to cut it; right click/ESC aborts.")
_NO_LINE = QT_TRANSLATE_NOOP('FiberQCut', "No line found nearby. Please zoom in or get closer.")
_NOT_A_LINE = QT_TRANSLATE_NOOP('FiberQCut', "Active layer is not a line layer.")
_DONE = QT_TRANSLATE_NOOP(
    'FiberQCut',
    "{what} was cut: the {kept} part keeps its FiberQ ID and the {new} part is a new feature. Save {layer} to keep"
    " the cut, or take it back with QGIS's Undo.")
_DONE_PLAIN = QT_TRANSLATE_NOOP(
    'FiberQCut',
    "{what} was cut: the {kept} part keeps the feature and the {new} part is a new feature. Save {layer} to keep"
    " the cut, or take it back with QGIS's Undo.")
_FOLLOW = QT_TRANSLATE_NOOP(
    'FiberQCut', "When you save, its slack loops, fibre breaks, relations and pass-through elements follow the two"
    " parts.")
_SHARED = QT_TRANSLATE_NOOP(
    'FiberQCut',
    "{what} was cut, but its FiberQ ID is also used by {holders}, so all of its slack, and its slack loops,"
    " fibre breaks, relations and pass-through elements, stay on the part that keeps the ID. See Validate rule"
    " B4.")
_AT_END = QT_TRANSLATE_NOOP('FiberQCut', "Click away from the ends of the line to cut it.")
_GONE = QT_TRANSLATE_NOOP('FiberQCut', "{what} is no longer in {layer}, so nothing was cut.")
_UNALIGNED = QT_TRANSLATE_NOOP(
    'FiberQCut',
    "A column was added to {layer} after {what}, so its values do not line up with the columns until {layer} is"
    " saved, and nothing was cut. Save {layer}, then cut it.")
_EMPTY = QT_TRANSLATE_NOOP('FiberQCut', "{what} has no shape to cut, so nothing was cut.")
_UNSUPPORTED = QT_TRANSLATE_NOOP('FiberQCut', "{layer} cannot hold the two parts of {what}, so nothing was cut.")
_NOT_EDITABLE = QT_TRANSLATE_NOOP('FiberQCut', "{layer} cannot be edited, so nothing was cut.")
_BREAKS_RULE = QT_TRANSLATE_NOOP(
    'FiberQCut', "The new part would break a rule of {layer} ({reason}), so nothing was cut.")
_RULE = QT_TRANSLATE_NOOP('FiberQCut', "{field}: {problem}")
_REFUSED = QT_TRANSLATE_NOOP('FiberQCut', "Cutting failed: the layer refused the change ({reason}).")
_REFUSED_SHAPE = QT_TRANSLATE_NOOP('FiberQCut', "the new shape of the feature")
_REFUSED_VALUE = QT_TRANSLATE_NOOP('FiberQCut', "the new value of {field}")
_REFUSED_ADD = QT_TRANSLATE_NOOP('FiberQCut', "the new part")

#: How far below zero the stored slack total less the new part's loops may come out from float rounding alone.
_ROUNDING = 1e-9
#: How far apart two slack totals may read and still be the same figure.
_SAME_TOTAL = 1e-6


def _tr(text):
    return QCoreApplication.translate('FiberQCut', text)


def _number(value):
    """``value`` as a float; None for a blank one or one no number reads from."""
    if is_blank(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stored(fields, index) -> bool:
    """False for a column QGIS works out itself, a virtual field (an expression) or a joined one: it refuses a
    write to it, and a joined column's rules are those of the joined layer, not of the layer's data source."""
    kinds = getattr(Qgis, "FieldOrigin", None)
    if kinds is not None and hasattr(kinds, "Expression"):
        computed = (kinds.Expression, kinds.Join)
    else:   # QGIS 3.22 has them on QgsFields only
        computed = (QgsFields.FieldOrigin.OriginExpression, QgsFields.FieldOrigin.OriginJoin)
    return fields.fieldOrigin(index) not in computed


def _of_data_source(fields, index) -> bool:
    """True for a column of the layer's data source: not one added in the edit session, a joined one or a virtual
    field."""
    kinds = getattr(Qgis, "FieldOrigin", None)
    if kinds is not None and hasattr(kinds, "Provider"):
        return fields.fieldOrigin(index) == kinds.Provider
    return fields.fieldOrigin(index) == QgsFields.FieldOrigin.OriginProvider   # QGIS 3.22 has it on QgsFields only


def _every_value(layer, feature):
    """``feature``'s values, one for each column of ``layer``; None when they do not line up with the columns.

    QGIS 3.22 hands out a feature added in the edit session before a column
    was added to the layer's data source with the values it had then, one
    short for each such column; QGIS 3.40, 4.2 and 4.4 add a blank for each
    at the end. A column added to the data source comes after the data
    source's other columns and before the columns added in the edit session:
    a blank at the end is such a column's value when every column after the
    feature's values is one of the data source's. Otherwise the values line
    up with the columns only once the layer is saved.
    """
    values = feature.attributes()
    fields = layer.fields()
    missing = range(len(values), fields.count())
    if not all(_of_data_source(fields, index) for index in missing):
        return None
    return values + [None] * len(missing)


def _same(a, b) -> bool:
    """True when ``a`` and ``b`` are the same stored value: both blank, or equal."""
    if is_blank(a) or is_blank(b):
        return is_blank(a) and is_blank(b)
    return a == b


def _same_total(a, b) -> bool:
    """True when the slack totals ``a`` and ``b`` read as the same figure (:func:`_number`): both blank, or equal to
    within ``_SAME_TOTAL``."""
    a, b = _number(a), _number(b)
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= _SAME_TOTAL


class InfrastructureCutTool(QgsMapTool):
    def __init__(self, iface, plugin=None):
        super().__init__(iface.mapCanvas())
        self.iface = iface
        self.plugin = plugin
        self.canvas = iface.mapCanvas()
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))

        self._tol_px = 12  # pixel tolerance for picking / preview
        # Marker for live snap preview
        self._marker = QgsVertexMarker(self.canvas)
        self._marker.setColor(QColor(255, 0, 0))
        self._marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        self._marker.setPenWidth(2)
        self._marker.setIconSize(12)
        self._marker.hide()

        # cache
        self._last_preview_ok = False
        self._last_preview_layer = None
        self._last_preview_point = None
        self._last_preview_feat = None

    # ------------- Utility helpers -------------
    def _map_tol(self):
        try:
            return self._tol_px * self.canvas.mapSettings().mapUnitsPerPixel()
        except (AttributeError, RuntimeError):
            return 1.0

    def _candidate_layers(self):
        """Yield eligible line layers, preferring active layer first if valid."""
        layers = []
        al = self.iface.activeLayer()
        if isinstance(al, QgsVectorLayer) and al.geometryType() == QgsWkbTypes.GeometryType.LineGeometry:
            layers.append(al)
        for lyr in QgsProject.instance().mapLayers().values():
            if not isinstance(lyr, QgsVectorLayer):
                continue
            if lyr.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
                continue
            if lyr is al:
                continue
            name_l = lyr.name().lower()
            if any(h in name_l for h in ELIGIBLE_HINTS):
                layers.append(lyr)
        # Fallback: include all other line layers if nothing matched hints
        if not layers:
            for lyr in QgsProject.instance().mapLayers().values():
                if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.GeometryType.LineGeometry:
                    layers.append(lyr)
        return layers

    def _find_nearest_on_layers(self, map_pt):
        """The line nearest ``map_pt`` within the tolerance, as ``(layer, feature, the point of it, distance)``;
        None when there is none."""
        tol = self._map_tol()
        rect = QgsRectangle(map_pt.x() - tol, map_pt.y() - tol, map_pt.x() + tol, map_pt.y() + tol)
        best = None
        for lyr in self._candidate_layers():
            if not lyr.isValid():
                continue
            req = QgsFeatureRequest().setFilterRect(rect).setFlags(QgsFeatureRequest.Flag.ExactIntersect)
            for f in lyr.getFeatures(req):
                found = line_cut.nearest_on(f.geometry(), map_pt, tol)
                if found is not None and (best is None or found[1] < best[3]):
                    best = (lyr, f, found[0], found[1])
        return best

    # ------------- Map tool events -------------
    def activate(self):
        self._say(_tr(_HINT), "pushInfo")

    def deactivate(self):
        try:
            self._marker.hide()
        except RuntimeError as e:    # the canvas, and the cross with it, is gone
            logger.warning(f"Cut infrastructure could not hide its cross: {e}")

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Escape,):
            self._finish()

    def canvasMoveEvent(self, e):
        try:
            map_pt = self.toMapCoordinates(e.pos())
            found = self._find_nearest_on_layers(map_pt)
            if found is None:
                self._marker.hide()
                self._last_preview_ok = False
                return
            layer, feat, cp, _ = found
            self._marker.setCenter(cp)
            self._marker.show()
            self._last_preview_ok = True
            self._last_preview_layer = layer
            self._last_preview_point = cp
            self._last_preview_feat = feat
        except Exception as ex:
            self._flash(f'Error in move event: {ex}')
            self._marker.hide()
            self._last_preview_ok = False
            self._last_preview_layer = None
            self._last_preview_point = None
            self._last_preview_feat = None

    def canvasReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self._finish()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return

        if not self._last_preview_ok:
            # Try one-off detection at the click point
            found = self._find_nearest_on_layers(self.toMapCoordinates(e.pos()))
            if found is None:
                self._flash(_tr(_NO_LINE))
                return
            layer, feat, cp, _ = found
        else:
            layer, feat, cp = self._last_preview_layer, self._last_preview_feat, self._last_preview_point

        if not isinstance(layer, QgsVectorLayer) or layer.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
            self._flash(_tr(_NOT_A_LINE))
            return
        self._split_feature_at_point(layer, feat, cp)

    # ------------- The cut -------------
    @steady_reads.steadily
    def _split_feature_at_point(self, layer: QgsVectorLayer, feat: QgsFeature, cut_pt: QgsPointXY) -> bool:
        """Cut ``feat`` of ``layer`` in two at the point of it nearest ``cut_pt``: True when it was cut.

        The module docstring gives the rules. Every refusal is said on the
        message bar, and nothing is written then.
        """
        current = layer.getFeature(feat.id())
        if not current.isValid():
            self._flash(safe_format(_tr(_GONE), _GONE, what=feature_label(layer, feat), layer=layer.name()))
            return False
        what = feature_label(layer, current)
        values = _every_value(layer, current)
        if values is None:
            self._flash(safe_format(_tr(_UNALIGNED), _UNALIGNED, what=what, layer=layer.name()))
            return False
        current.setAttributes(values)
        plan = line_cut.plan_cut(current.geometry(), cut_pt, self._map_tol(), layer.wkbType(),
                                 measure=lambda half: self._metres(half, layer))
        if isinstance(plan, str):
            self._flash(self._refusal(plan, layer, what))
            return False
        if not layer.isEditable() and not layer.startEditing():
            self._flash(safe_format(_tr(_NOT_EDITABLE), _NOT_EDITABLE, layer=layer.name()))
            return False

        project = QgsProject.instance()
        fields = layer.fields()
        uuid_index = fields.indexOf(FIBERQ_UUID_FIELD)
        parent_uuid = current.attribute(uuid_index) if uuid_index >= 0 else None
        others = []
        if is_cable_layer(layer) and not is_blank(parent_uuid):
            others = other_holders(project, layer, current.id(), str(parent_uuid), standing=True,
                                   sweep=self._sweep())

        keep = QgsFeature(current)
        keep.setGeometry(plan.keep_geometry)
        if uuid_index >= 0 and is_blank(parent_uuid):
            keep.setAttribute(uuid_index, fresh_uuid())
        new = QgsFeature(fields)
        new.setAttributes(current.attributes())
        new.setGeometry(plan.new_geometry)
        # The parent's key would collide on insert ("UNIQUE constraint failed:
        # <layer>.fid"): the data source numbers the new part itself.
        numbered = self._numbered(layer)
        if numbered:
            new.setAttribute(numbered[0], None)
        remainder, as_typed = self._share_slack(project, layer, current, plan, keep, new, shared=bool(others))
        self._update_length_fields(layer, keep)
        self._update_length_fields(layer, new)
        new_uuid = generate_uuid() if uuid_index >= 0 else None
        if new_uuid is not None:
            new.setAttribute(uuid_index, new_uuid)

        broken = self._broken_rules(layer, new, numbered)
        if broken:
            forget_trusted(new_uuid)
            self._flash(safe_format(_tr(_BREAKS_RULE), _BREAKS_RULE, layer=layer.name(), reason=broken))
            return False

        # One edit command: the feature's new shape and values, then the new
        # part. A refusal takes the whole command back.
        layer.beginEditCommand(_tr(_TITLE))
        refused = self._change(layer, current.id(), keep)
        if refused is None and not layer.addFeature(new):
            refused = _tr(_REFUSED_ADD)
        if refused is not None:
            layer.destroyEditCommand()
            forget_trusted(new_uuid)
            self._flash(safe_format(_tr(_REFUSED), _REFUSED, reason=refused))
            return False
        layer.endEditCommand()
        bind_carriers(layer, [new])
        # Only a line added in this edit session, a negative feature number, can lack the column's slot.
        late = uuid_index >= 0 and is_blank(parent_uuid) and current.id() < 0
        pending = self._pending() if late else None
        if pending is not None:
            pending.late_id(layer, current.id(), keep.attribute(uuid_index), before=current.geometry())
        self._pass_on(layer, current, keep)
        undo = getattr(self.plugin, "undo_manager", None)
        if undo is not None:
            undo.cut(layer.id(), current.id(), new_uuid, before=current.geometry(), added=new.id())
        queued = False
        if not others and uuid_index >= 0:
            queued = self._queue(project, layer, current, keep, new, plan, remainder, as_typed)
        layer.triggerRepaint()
        self._say_cut(layer, what, plan, others, kept_id=uuid_index >= 0 and not is_blank(parent_uuid),
                      queued=queued)
        return True

    @staticmethod
    def _refusal(reason, layer, what):
        """What the message bar says for :func:`~fiberq.core.line_cut.plan_cut`'s refusal ``reason``."""
        if reason == line_cut.END:
            return _tr(_AT_END)
        if reason == line_cut.EMPTY:
            return safe_format(_tr(_EMPTY), _EMPTY, what=what)
        if reason == line_cut.UNSUPPORTED:
            return safe_format(_tr(_UNSUPPORTED), _UNSUPPORTED, layer=layer.name(), what=what)
        return _tr(_NO_LINE)

    @staticmethod
    def _numbered(layer):
        """The columns ``layer``'s data source numbers itself: its key columns, else a column named fid. The
        first is the one a new part leaves blank."""
        provider = layer.dataProvider()
        keys = list(provider.pkAttributeIndexes()) if provider is not None else []
        if not keys:
            index = layer.fields().indexOf('fid')
            keys = [index] if index >= 0 else []
        return keys

    @staticmethod
    def _broken_rules(layer, feature, numbered):
        """The rules of ``layer``'s data source that ``feature`` would break, as text; '' for none.

        A NOT NULL or UNIQUE column, as ``QgsVectorLayerUtils.validateAttribute``
        reads it from the data source. A rule set only in the layer's form is
        not checked: QGIS's save does not check it either. The columns the data
        source numbers itself (``numbered``) are left to it.
        """
        hard = QgsFieldConstraints.ConstraintStrength.ConstraintStrengthHard
        source = QgsFieldConstraints.ConstraintOrigin.ConstraintOriginProvider
        fields = layer.fields()
        problems = []
        for index in range(fields.count()):
            if index in numbered or not _stored(fields, index):
                continue
            ok, errors = QgsVectorLayerUtils.validateAttribute(layer, feature, index, hard, source)
            if not ok:
                problems.append(safe_format(_tr(_RULE), _RULE, field=fields.at(index).name(),
                                            problem="; ".join(errors)))
        return ", ".join(problems)

    def _share_slack(self, project, layer, current, plan, keep, new, shared):
        """Give ``keep`` and ``new`` their slack totals (the module docstring), on a cable layer that keeps one:
        ``(remainder, as_typed)``. ``remainder`` is the metres of the stored total no loop accounts for, which the
        part that keeps the feature keeps, or None when there is no slack total to share; for a part of a cable cut
        earlier whose loops cannot be told (:meth:`_loops_by_side`), None, which keeps the part's earlier remainder,
        when :meth:`_untold` gives None. ``as_typed`` is True when ``keep`` keeps the stored total as it reads, a
        total typed on the part since its latest cut that such a cut cannot share out: ``new`` gets the metres of
        the loops the cut counts on its side, and ``remainder`` is the metres of that total beyond the loops the cut
        counts on both sides, those that lie at least as near a copy as the part left out, or 0, which the save adds
        to the part's loops once FiberQ's slack tools wrote its total.

        ``shared``: another feature holds the cable's FiberQ ID, so the part
        that keeps it keeps the stored total and the new part gets 0. So it
        does when a slack layer has no cable reference or length columns, which
        the slack totals refuse too. A blank stored total stays blank on both
        parts while the new part has no loops.
        """
        field = slack_total_field(layer) if is_cable_layer(layer) else ""
        if not field:
            return None, False
        index = layer.fields().indexOf(field)
        column = layer.fields()[index]
        stored = _number(current.attribute(index))
        loops = None if shared else self._loops_by_side(project, layer, current, plan, stored)
        if loops is None:
            if stored is not None:
                new.setAttribute(index, self._fitted(column, 0.0))
            return None, False
        keep_loops, new_loops, told, near = loops
        untold = None if told else self._untold(layer, current, stored)
        if untold is not None:
            if stored is not None or new_loops:
                new.setAttribute(index, self._fitted(column, new_loops))
            return max((stored or 0.0) - (keep_loops + new_loops - near), 0.0), True
        if stored is None and not new_loops:
            return (0.0 if told else None), False
        rest = (stored or 0.0) - new_loops
        kept = max(rest, 0.0) if rest > -_ROUNDING else keep_loops
        keep.setAttribute(index, self._fitted(column, kept))
        new.setAttribute(index, self._fitted(column, new_loops))
        return (max(kept - keep_loops, 0.0) if told else None), False

    def _pass_on(self, layer, current, keep):
        """After a cut of ``current``, a part of a cable cut earlier and not saved since: the cut set the part's slack
        total, so the one FiberQ's slack tools wrote on it (``Family.retotals``) is forgotten, and so is the total
        of FiberQ's its latest cut read (``Family.fiberq_before``); unless ``current`` read either, when the total
        the cut left on ``keep``, those metres less the new part's loops, is FiberQ's in its turn, and the total
        ``current`` read, which QGIS's Undo of the cut brings back, stays FiberQ's."""
        family = self._family(layer, current)
        if family is None:
            return
        value = link_entries.uuid_text(current.attribute(FIBERQ_UUID_FIELD))
        figures = [figure for figure in (family.retotals.pop(value, None), family.fiberq_before.pop(value, None))
                   if figure is not None]
        field = slack_total_field(layer) if figures else ""
        index = layer.fields().indexOf(field) if field else -1
        stored = current.attribute(index) if index >= 0 else None
        if index >= 0 and any(_same_total(stored, figure) for figure in figures):
            family.fiberq_before[value] = _number(stored)
            kept = _number(keep.attribute(index))
            if kept is not None:
                family.retotals[value] = kept

    def _untold(self, layer, current, stored):
        """The metres no loop accounts for that a cut of ``current``, a part of a cable cut earlier whose loops it
        cannot tell (:meth:`_loops_by_side`), records: None, which keeps the part's earlier remainder, while its
        slack total ``stored`` reads what its latest cut left on it, what it read before that cut, which QGIS's
        Undo of the cut brings back, or what FiberQ's slack tools wrote on it since (``Family.retotals``,
        :meth:`_pass_on`); else 0.0, none: the total was typed since, or it is the one an earlier such cut left
        as typed (``Family.typed``), and it stays as typed on the part that keeps the feature, which the save
        keeps. Two blank totals read the same."""
        family = self._family(layer, current)
        if family is None:
            return None
        value = link_entries.uuid_text(current.attribute(FIBERQ_UUID_FIELD))
        if value in family.typed and _same_total(stored, family.typed[value]):
            return 0.0
        figures = [totals[value] for totals in (family.left, family.before, family.retotals) if value in totals]
        return None if any(_same_total(stored, figure) for figure in figures) else 0.0

    def _loops_by_side(self, project, layer, current, plan, stored=None):
        """``(metres of the loops nearer the part that keeps the feature, metres nearer the new part, told, metres
        of those loops that lie at least as near a copy)``, of the loops that name ``current``; None when a slack
        layer has no cable reference or length columns.

        For a part of a cable cut earlier and not saved since (a family of the
        plugin's queue), the loops still name the cable: those that lie
        nearer to ``current`` than to the cable's other parts count, and, for
        a new part, so do the loops that name ``current`` itself, which
        FiberQ's slack tools wrote on it since its cut, but for those that
        lie nearer to a part cut from ``current`` since, to which the save
        moves them (:meth:`_own_pool`). ``told`` is False for
        a part of such a cable, a new part or the part that keeps the cable's
        FiberQ ID, when a part of the cable that may hold loops is left out of
        that count: when ``current`` or the part that keeps the cable's
        FiberQ ID is not held once, and only the loops that name ``current``
        count then; or when a loop counted for ``current`` lies at least as
        near a feature holding the FiberQ ID of another new part held by more
        than one feature, a pasted copy say, as ``current`` itself; or when
        another new part is held by none while ``stored``, ``current``'s
        slack total, still reads what its latest cut left on it
        (:meth:`_hidden`). It is False too while ``stored`` reads the total
        FiberQ's slack tools wrote on ``current`` since its latest cut, or the
        one a cut that read it left (``Family.retotals``, :meth:`_pass_on`),
        or the one that cut read, which QGIS's Undo of the cut brings back
        (``Family.fiberq_before``): it is not a total typed.
        A loop whose length is blank counts 0; one no number reads from is
        left out, as the slack totals leave it out.
        """
        source, parts, told, copies = current, None, True, []
        family = self._family(layer, current)
        if family is not None:
            found, held, copies = self._family_parts(layer, family)
            if found and any(part.id() == current.id() for part in found):
                source, parts = found[0], found
                told = not self._hidden(family, held, current, stored)
            else:
                told = False
        keep_metres = new_metres = near_metres = 0.0
        pool = self._own_pool(family, current, parts)
        for slack_layer in slack_layers_of(project, layer):
            length = fm.actual_field(slack_layer.fields().names(), "duzina_m")
            if not length or not link_fields(slack_layer).layer_id:
                return None
            near = []
            for loop in self._counted_loops(slack_layer, layer, current, source, parts, copies, near, pool):
                value = loop.attribute(length)
                metres = _number(value)
                if metres is None and not is_blank(value):
                    continue
                if plan.side_of(loop.geometry()) == line_cut.NEW:
                    new_metres += metres or 0.0
                else:
                    keep_metres += metres or 0.0
                if loop.id() in near:
                    near_metres += metres or 0.0
            if near:
                told = False
        if family is not None:
            value = link_entries.uuid_text(current.attribute(FIBERQ_UUID_FIELD))
            figures = [totals[value] for totals in (family.retotals, family.fiberq_before) if value in totals]
            if any(_same_total(stored, figure) for figure in figures):
                told = False
        return keep_metres, new_metres, told, near_metres

    @staticmethod
    def _own_pool(family, current, parts):
        """``current`` and the parts of ``parts``, its family's parts, cut from it since, directly or not
        (``Family.cuts``): the parts the save may move a loop that names ``current`` to, the nearest of them, a tie
        staying with ``current`` (``cut_links._pools``); None for a part of no family."""
        if family is None or parts is None:
            return None
        by_value = {link_entries.uuid_text(part.attribute(FIBERQ_UUID_FIELD)): part for part in parts}
        children = {}
        for parent, child, _after in family.cuts:
            children.setdefault(parent, []).append(child)
        found, waiting = [], list(children.get(link_entries.uuid_text(current.attribute(FIBERQ_UUID_FIELD)), []))
        while waiting:
            child = waiting.pop()
            if child in by_value:
                found.append(by_value[child])
            waiting.extend(children.get(child, []))
        return [current] + found

    @staticmethod
    def _counted_loops(slack_layer, layer, current, source, parts, copies=(), near=None, pool=None):
        """The loops of ``slack_layer`` that count for ``current`` (:meth:`_loops_by_side`): those that name
        ``source``, the root of its family or ``current`` itself, and lie nearer to ``current`` than to the other
        ``parts``, its family's parts (None: every one); then, for a part other than the root, those that name it
        itself and lie no farther from it than from the parts cut from it since, the rest of ``pool``
        (:meth:`_own_pool`), as the save moves them; each loop once (compared by feature number). ``copies``: the
        shapes of the features holding the FiberQ ID of a new part held by more than one; a counted loop that lies
        at least as near one of them as ``current`` may be that part's, and its feature number goes to ``near``."""
        loops = list(rows_of_cable(slack_layer, layer, source))
        if parts is None:
            return loops
        counted = [loop for loop in loops if parts[nearest_part(loop.geometry(), parts)].id() == current.id()]
        if near is not None and copies:
            shape = current.geometry()
            for loop in counted:
                where = loop.geometry()
                if any(copy.distance(where) <= shape.distance(where) for copy in copies):
                    near.append(loop.id())
        if source.id() == current.id():
            return counted
        seen = {loop.id() for loop in loops}
        own = [loop for loop in rows_of_cable(slack_layer, layer, current) if loop.id() not in seen]
        return counted + [loop for loop in own if not pool or nearest_part(loop.geometry(), pool) == 0]

    def _pending(self):
        """The plugin's queue of cut cables waiting for their save, or None for a tool built without the plugin."""
        make = getattr(self.plugin, "pending_cuts", None)
        return make() if callable(make) else None

    def _sweep(self):
        """The plugin's FiberQ ID sweep, which runs at every save, or None: for a tool built without the plugin, or
        when no sweep runs this session."""
        make = getattr(self.plugin, "identity_sweep", None)
        return make() if callable(make) else None

    def _family(self, layer, feature):
        """The queued family ``feature`` of ``layer`` belongs to, as its root or a new part; or None."""
        index = layer.fields().indexOf(FIBERQ_UUID_FIELD)
        if index < 0 or is_blank(feature.attribute(index)) or not is_cable_layer(layer):
            return None
        pending = self._pending()
        return pending.family_of(layer, str(feature.attribute(index))) if pending is not None else None

    @staticmethod
    def _hidden(family, held, current, stored) -> bool:
        """True when a deleted new part of ``family`` may hide loops from the count of ``current``'s, a part of the
        family held once, a new part or the part that keeps the cable's FiberQ ID: when a new part is held by none
        (``held``: how many hold each of the family's FiberQ IDs) while ``stored``, ``current``'s slack total, still
        reads what its latest cut left on it, as after a delete. QGIS's Undo of a cut of ``current`` brings back the
        total from before it. A copy is judged by where its loops lie (:meth:`_counted_loops`)."""
        counts = [held.get(member, 0) for member in family.members]
        value = link_entries.uuid_text(current.attribute(FIBERQ_UUID_FIELD))
        return 0 in counts and value in family.left and _same_total(stored, family.left[value])

    @staticmethod
    def _family_parts(layer, family):
        """``(parts, held, copies)``: ``parts``, [root, part, ...], the parts of ``family`` as ``layer`` holds them
        now, its edit buffer included, the root first, each held once; [] when the root is not held once. ``held``:
        how many features of ``layer`` hold each of the family's FiberQ IDs, by FiberQ ID, from the same read;
        ``copies``: the shapes of every feature holding the FiberQ ID of a new part held by more than one."""
        values = [family.root] + family.members
        expression = "%s IN (%s)" % (QgsExpression.quotedColumnRef(FIBERQ_UUID_FIELD),
                                     ", ".join(QgsExpression.quotedString(value) for value in values))
        found = {}
        for feature in steady_reads.features(layer, QgsFeatureRequest().setFilterExpression(expression)):
            found.setdefault(str(feature[FIBERQ_UUID_FIELD]), []).append(feature)
        held = {value: len(holding) for value, holding in found.items()}
        copies = [QgsGeometry(feature.geometry()) for value in family.members if held.get(value, 0) > 1
                  for feature in found[value]]
        if held.get(family.root) != 1:
            return [], held, copies
        return [found[family.root][0]] + [found[value][0] for value in family.members
                                          if held.get(value) == 1], held, copies

    def _queue(self, project, layer, current, keep, new, plan, remainder, as_typed=False) -> bool:
        """Queue the cut with the plugin's :class:`~fiberq.core.cut_links.PendingCuts` when something names the
        cable, or it is a part of a cable queued already: True when queued.

        ``keep`` is the part that keeps the feature and ``new`` the new part,
        as the cut wrote them; the family keeps the point the cable starts at
        and the canvas's CRS now, the CRS a fibre break is measured in again,
        ``remainder``, the slack no loop accounts for, the two parts' slack
        totals, which tell a total typed before the save, the slack total of
        the part cut as ``current`` read before the cut, which QGIS's Undo of
        the cut brings back, the new part's first point, which tells whether a
        fibre break naming it is measured again once it is cut too, and the
        relations and pass-through record that name the cable, as
        :meth:`_named` read them. ``as_typed``: ``keep`` kept the slack total
        typed on the part cut, which the family keeps as typed
        (:meth:`_share_slack`).
        """
        root, new_uuid = keep.attribute(FIBERQ_UUID_FIELD), new.attribute(FIBERQ_UUID_FIELD)
        if not is_cable_layer(layer) or is_blank(root) or is_blank(new_uuid):
            return False
        pending = self._pending()
        if pending is None:
            return False
        named = None
        if pending.family_of(layer, str(root)) is None:
            rows, named = self._named(project, layer, current)
            if not rows and not named:
                return False
            if current.id() < 0 or link_entries.uuid_text(current.attribute(FIBERQ_UUID_FIELD)) != str(root).strip():
                # A cable the cut gave a FiberQ ID, or one not saved yet: the queue reads what names it itself.
                named = None
        field = slack_total_field(layer)
        left = {str(part.attribute(FIBERQ_UUID_FIELD)): part.attribute(field) for part in (keep, new)} if field else {}
        before = {str(root): current.attribute(field)} if field else {}
        typed = {str(root): keep.attribute(field)} if field and as_typed else {}
        vertices = new.geometry().vertices()
        first = vertices.next() if vertices.hasNext() else None
        pending.add(layer, str(root), str(new_uuid), new.id(), plan.keep_is_first, plan.original_start,
                    self.canvas.mapSettings().destinationCrs(), remainder, left,
                    QgsPointXY(first.x(), first.y()) if first is not None else None, named=named, before=before,
                    typed=typed)
        return True

    @staticmethod
    def _named(project, layer, feature):
        """``(rows, entries)``: ``rows`` True when a slack loop or fibre break of a layer the move after the save
        may change (:func:`~fiberq.core.cable_links.near_link_layers`) names ``feature`` of ``layer``, and
        ``entries`` what of 'relations' and 'pass-through elements' names it
        (:func:`~fiberq.core.link_entries.entries_naming`), the entries read once."""
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        rows = any(next(rows_of_cable(link_layer, layer, feature, request), None) is not None
                   for link_layer in near_link_layers(project, layer))
        index = layer.fields().indexOf(FIBERQ_UUID_FIELD)
        value = feature.attribute(index) if index >= 0 else None
        relations, latent = link_entries.read_entries(project)
        return rows, link_entries.entries_naming(relations, latent, layer.id(), feature.id(), value)

    @staticmethod
    def _change(layer, fid, keep):
        """Give feature ``fid`` of ``layer`` ``keep``'s shape and every value of ``keep`` that differs, inside the
        open edit command: None, or what the layer refused.

        A length the length update wrote at the shape change is read back and
        compared, and overwritten inside the command. A column the feature has
        no value in yet (:func:`_every_value`) reads blank.
        """
        if not layer.changeGeometry(fid, keep.geometry()):
            return _tr(_REFUSED_SHAPE)
        now = layer.getFeature(fid)
        held = now.attributeCount()
        fields = layer.fields()
        for index in range(fields.count()):
            value, old = keep.attribute(index), now.attribute(index) if index < held else None
            if _same(value, old) or not _stored(fields, index):
                continue
            if not layer.changeAttributeValue(fid, index, value, old):
                return safe_format(_tr(_REFUSED_VALUE), _REFUSED_VALUE, field=fields.at(index).name())
        return None

    def _say_cut(self, layer, what, plan, others, kept_id, queued=False):
        """Say the cut was made, with the lengths of its parts; name the other holders of a shared FiberQ ID.

        ``kept_id``: the part that keeps the feature keeps the FiberQ ID the
        line had; ``queued``: what names the cable follows the parts at the
        save.
        """
        if others:
            self._flash(safe_format(_tr(_SHARED), _SHARED, what=what, holders=describe_holders(others)))
            return
        kept = format_length(self._metres(plan.keep_geometry, layer))
        new = format_length(self._metres(plan.new_geometry, layer))
        if kept_id:
            text = safe_format(_tr(_DONE), _DONE, what=what, kept=kept, new=new, layer=layer.name())
        else:
            text = safe_format(_tr(_DONE_PLAIN), _DONE_PLAIN, what=what, kept=kept, new=new, layer=layer.name())
        if queued:
            text = text + " " + _tr(_FOLLOW)
        self._say(text, "pushSuccess")

    @staticmethod
    def _metres(geometry, layer):
        """The length of ``geometry`` on the ground, in metres."""
        return ground_length(geometry, layer)

    def _update_length_fields(self, layer: QgsVectorLayer, feat: QgsFeature):
        """Set the length fields of a cut part, before it is added to the layer.

        Computing here rather than reacting to the add afterwards is deliberate:
        a hook that writes from ``featureAdded`` segfaults QGIS on redo, so the
        creator is the only safe place (``core/length_sync.py`` explains why).

        On a FiberQ layer the per-field rules come from
        ``core.length_manager.length_values``, because this method used to get
        them wrong in two ways at once:

        * it built its own ``QgsDistanceArea`` and fed it ``QgsProject.ellipsoid()``
          raw. A new project leaves that on the literal string ``'NONE'``, so the
          measurement silently fell back to map units -- 37% long in Web Mercator
          at Serbian latitudes (measured: a 400 m line came back as 400.0 where
          the ground length is 291.3);
        * it then wrote that metre value into *every* field whose name contained
          ``duzina``, ``length`` or ``len``. ``duzina_km`` therefore got metres
          (291.34 instead of 0.29), and a cut cable's ``total_len_m`` was reset
          to the bare length, throwing away its slack.
        """
        try:
            from ..core.length_manager import length_field_for, length_values
            values = length_values(feat, layer)
            if not values and length_field_for(layer) is None:
                # Not a FiberQ layer at all: the tool cuts any line layer, so
                # fall back to reading the field names. A FiberQ layer that
                # returned nothing is left alone instead -- its geometry or its
                # schema is the problem, and a guessed zero would hide it.
                values = self._guessed_length_fields(layer, feat)
        except Exception as e:
            logger.warning(f"Could not measure a cut part: {e}")
            return

        fields = layer.fields()
        for name, value in values.items():
            idx = fields.indexOf(name)
            if idx < 0:
                continue
            try:
                feat.setAttribute(idx, self._fitted(fields[idx], value))
            except Exception as e:
                logger.warning(f"Could not store {name} on a cut part: {e}")

    def _guessed_length_fields(self, layer: QgsVectorLayer, feat: QgsFeature):
        """Length fields of a layer FiberQ does not own, guessed from the names.

        Matches the Serbian/English names this tool has always matched (duzina,
        dužina, duzina_m, length, len_m, duzina_cevi), diacritics and separators
        ignored. Two rules keep the old bug from coming back on these layers
        too: a name ending in ``km`` gets kilometres, and a name containing
        ``total`` is left alone, because on a foreign layer there is no way to
        know what it is a total *of*.
        """
        def _norm(s: str) -> str:
            s = (s or '').lower()
            s = ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')
            s = s.replace('đ', 'dj')
            s = re.sub(r'[^a-z]+', '', s)
            return s

        candidates = {}
        for fdef in layer.fields():
            norm = _norm(fdef.name())
            if 'total' in norm:
                continue
            if not any(tok in norm for tok in ('duzina', 'length', 'len')):
                continue
            candidates[fdef.name()] = norm
        if not candidates:
            return {}

        metres = ground_length(feat.geometry(), layer)
        return {name: (round(metres / 1000.0, 2) if norm.endswith('km') else round(metres, 3))
                for name, norm in candidates.items()}

    @staticmethod
    def _fitted(field, value):
        """``value`` as the column can hold it: whole numbers for an int field."""
        tname = (field.typeName() or '').lower()
        if any(k in tname for k in ('int', 'integer', 'whole', 'int4', 'int8')):
            return int(round(value))
        return value

    # ------------- Misc UI helpers -------------
    def _say(self, text, push):
        """``text`` on the message bar, through its ``push`` method; logged when there is no message bar."""
        try:
            getattr(self.iface.messageBar(), push)(_tr(_TITLE), text)
        except (AttributeError, RuntimeError) as e:
            logger.warning(f"Cut infrastructure: {text} ({e})")

    def _flash(self, msg: str):
        self._say(msg, "pushWarning")

    def _finish(self):
        """Hide the cross and leave the tool (right click, Esc)."""
        try:
            self._marker.hide()
            self.canvas.unsetMapTool(self)
        except RuntimeError as e:    # the canvas went with QGIS's main window
            logger.warning(f"Cut infrastructure could not leave the map tool: {e}")
