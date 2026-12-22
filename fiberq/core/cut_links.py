"""
FiberQ - What names a cut cable follows its parts once the cut is saved

Cut infrastructure cuts a cable in two inside the cable layer's edit session
(:mod:`fiberq.addons.infrastructure_cut`): the part that is not shorter keeps
the feature and its FiberQ ID, the other part is a new feature with a FiberQ
ID of its own. Until the cut is saved, what names the cable keeps naming the
part that kept the feature, since QGIS's Undo or a discard can still take the
cut back: its slack loops and fibre breaks, by its layer and feature number
and by its FiberQ ID (:mod:`fiberq.core.cable_links`), and the optical
relations and the pass-through record that list it
(:mod:`fiberq.core.link_entries`). Once the save went through,
:class:`PendingCuts` moves each of them to the part it belongs to
(:func:`move_links`).

**Families.** A cut cable is a family: its root, the FiberQ ID the cable had,
which the part that kept the feature holds, and its new parts, each with the
part it was cut from and its side of that cut. Cutting a part of the family
again before the save adds the new part to the family, so every part counts
at the save. Families are kept per cable layer, by FiberQ ID, never by a
feature number, which the save changes; a cable whose FiberQ ID another
cable holds too, and will still hold once the layers are saved, is never
queued (Validate's rule B4; :func:`~fiberq.core.cable_links.other_holders`).

**When the pass runs.** The cable layer's ``afterCommitChanges`` marks its
families due and starts a single-shot timer the object owns: a write from the
signal itself crashes QGIS in an automatic transaction group, and a buffered
transaction group emits the signal for each of its layers in turn. Before it
writes anything, the timer's job looks at the project's layers, and while one
of these holds it writes nothing, opens no session, keeps the families due
and looks again ``_WAIT_MS`` later, as often as it takes:

* a layer of the project is an automatic group's buffer whose transaction
  was committed (:data:`~fiberq.utils.commit_window.CLOSED_TRANSACTION`): the
  group's save is still running, from that layer or another, and a write
  there crashes QGIS, while a session opened then starts the group again
  inside its save;
* a save of a buffered transaction group that stops editing is still running,
  as the cable layer or a slack or fibre break layer shows it
  (:func:`~fiberq.utils.commit_window.buffered_save_running`): QGIS clears a
  layer's edit buffer at its turn, so a write into a layer whose turn has not
  come is lost, and a session opened then saves the whole group again;
* the save may still be writing the cable layer
  (:func:`~fiberq.utils.commit_window.still_saving`, FiberQ Undo's rule), told
  the new parts' temporary feature numbers of an ordinary edit buffer: in an
  automatic group a new part has its saved number at once, and the group's
  buffer lists it as an add until the session ends.

Then the job takes the due families off its list first, since a group's save
emits the signal again, and moves them all in one pass. A cable layer's
``afterRollBack`` drops its families that are not due: a discarded cut leaves
nothing to move. What the job cannot see: in a buffered group's save that
keeps editing (Save Layer Edits), another plugin's event loop at a layer's
``afterCommitChanges`` can run it inside the save, and a slack or break layer
whose turn comes later loses the moves. Those rows stay on the part that kept
the cable, and Validate's rule D4 reports both parts' slack totals. In an
automatic group, such an event loop at the ``afterCommitChanges`` or
``editingStopped`` of the layer whose save it is runs the job there too, once
the group's transaction has ended, and its session starts the group's editing
again inside that save. The moves are saved there on QGIS 3.22, and on QGIS
3.40, 4.2 and 4.4 when that layer is the cable layer, a fibre break layer or
another layer of the group. When it is a slack layer whose save stops
editing, that slack layer refuses the moves of its loops on QGIS 3.40, 4.2
and 4.4: the loops stay on the part that kept the cable, and the message bar
says so, while the fibre breaks move and the slack totals stay as the cut
shared them.

**What moves** (:func:`move_cuts`; :func:`move_links` for one family). The
pass reads everything first, then writes each layer once for all its
families: into the session the user keeps open on a layer, unsaved, with one
message-bar line naming the layers to save, or else in a session of its own,
committed; in a transaction group, in one session for all of the group's
layers, saved once:

* each slack loop and fibre break of the root goes to the part it lies
  nearest to, the root included (a tie stays on the root), and each one that
  names a new part cut again before the save, to the nearest of that part and
  the parts cut from it (a tie stays on the part it names), with that part's
  layer and feature number and its FiberQ ID where the ID names it alone
  (:func:`~fiberq.core.cable_links.link_uuid`); FiberQ Undo follows the move
  (:meth:`~fiberq.core.undo_manager.FiberQUndoManager.relinked`). Only the
  slack and fibre break layers near the cable layer change
  (:func:`~fiberq.core.cable_links.near_link_layers`): a copy in another data
  source, such as the Preview Map's, is left as it is, and the log counts the
  rows of a layer left out although the cable layer's data source holds no
  layer of its name;
* a fibre break whose part does not start where the part it named started,
  the cable's start for the root and a new part's first point at its cut, is
  measured again from that part's start, with the fibre break tool's own
  measure (:func:`fiberq.addons.fiber_break.distance_along`), in the CRS the
  cut was made in;
* each new part joins every relation that lists the root, next to the part it
  was cut from, before it or after it
  (:func:`~fiberq.core.link_entries.add_member_next_to`);
* the pass-through elements along a new part move to a record of its own,
  their order kept (:func:`~fiberq.core.link_entries.split_latent_record`); an
  element at the cut, or one whose feature cannot be found, stays on the root.
  A record set aside while the cable was gone
  (:func:`~fiberq.core.link_entries.park_latent`) is split where it is;
* the slack totals: each part gets its own loops, counted in the cable
  layer's slack layers (:func:`~fiberq.core.cable_links.slack_layers_of`),
  and the root, and each new part cut again before the save, also the slack
  typed by hand beyond them, as the latest cut of it that could tell its
  loops left it. When a later cut could not tell them and the part's total
  read neither what its latest cut left on it, what it read before that cut,
  nor what FiberQ's slack tools wrote on it since
  (:func:`note_fiberq_total`, :mod:`fiberq.addons.infrastructure_cut`), that
  total was typed since: the cut left it on the part as typed
  (``Family.typed``), and the metres of it beyond the loops the cut counted,
  a loop that lies at least as near a copy as the part left out, as the
  slack typed beyond them. With no slack layer there, the totals the cut set
  stay, and no layer or column is added; they stay too when one of those
  layers refused the moves. A part whose total was typed after the cut keeps
  it: one that reads neither what the cut left, unless the cut left it as
  typed, nor the loops that name the part at the save, which is what
  FiberQ's slack tools write.

A layer that refuses the moves keeps its rows as they are, and the message
bar says so. A layer that refuses the moves of several cut cables together
takes each one's on its own, and when the pass's session of a transaction
group cannot be saved, each cut cable's moves are written again layer by
layer, each in a session of its own: one cut cable's refusal leaves the
others' moves. A session the pass did not open is never ended: a layer that
cannot be edited, a read-only one say, is refused before a session is asked
for (in a buffered transaction group, ending the session that leaves such a
layer out ends the whole group's, the user's unsaved edits with it).

A part undone before the save is not there, and is left out; nothing moves
when the root is not there. Nothing is guessed: a row, an entry or an element
that cannot be named is left as it is, and the log says so. One log line
gives the counts.

**A line with no FiberQ ID.** The Cut gives the part that keeps the feature of
a line with no FiberQ ID an ID of its own, in its edit. When the line was
added in the edit session before the FiberQ ID column reached the layer's data
source, its edit-buffer copy has no slot for the column: QGIS takes the write
and drops it, and the part would be saved without an ID.
:meth:`PendingCuts.late_id` then keeps the ID, with the part's shape as the
edit buffer holds it, which follows the part's edits until the save (the
layer's ``geometryChanged``: a vertex moved or added, the feature moved), and
once the layer's save went through (its ``afterCommitChanges``) writes it into
the layer's data source, on the one saved feature with no FiberQ ID that has
that shape, looked for in the shape's bounding box. While the line has its
shape from before the cut again, after QGIS's Undo of the cut, the shape kept
follows no edit and nothing is written for the part, until QGIS's Redo gives
it the shape the cut left again; QGIS's Undo of a later cut of the part gives
it the shape the earlier cut left, which it follows. A cut taken back by hand,
in edits of the user's, is followed, and so is one taken back by a script or
another plugin with no edit command, or taken back by hand and then undone and
redone with QGIS's Undo and Redo: the index of the layer's undo stack, which
QGIS's Undo lowers, tells QGIS's Undo from them. When no such feature has the
part's shape, or more than one, as beside another line of that shape with no
FiberQ ID, or when another part waiting matches the same feature, nothing is
written, and the part is saved without an ID. In an automatic transaction
group the Cut's write goes into the data source and is kept, and nothing
waits. A discard of the layer's edit session, the layer's removal, the
project's clear and :meth:`PendingCuts.detach` drop what waits. The FiberQ ID
sweep's line in the "FiberQ UUID" log tab leaves out the parts that wait
(:func:`given_after_save`; :mod:`fiberq.core.identity_sync`, step 6), and
after the save a line there says how many got their ID, and another how many
of the parts it left out are saved without one.

**When the project is cleared, a layer removed, and at unload.** When the
project is cleared (``aboutToBeCleared``, or on QGIS 3.22, which lacks it, a
``layersWillBeRemoved`` carrying every layer of the project), or a cable layer
with families is removed, its due families move their slack loops, fibre
breaks and slack totals at once, and leave the relations and pass-through
elements, which the project holds, as they are: the log names the cuts whose
entries did not move. A clear drops every edit session with the project, so
there the pass writes into a layer still being edited only when the session
holds nothing else and is in no transaction group, and commits it, the layer
left editing; any other such layer is left as it is, the log names the rows or
totals that stay, and the message bar says nothing. When only the cable layer
is removed, the project stays, and the moves join the open sessions as after
a save.
:meth:`PendingCuts.detach`, which the plugin's unload calls before it
detaches its commit-time hooks, moves the due families with every hook still
attached, then disconnects everything and stops the timer. Nothing is
connected until a cut is queued or a part waits for its FiberQ ID.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import functools
import math
import weakref
from collections import Counter

from qgis.core import (Qgis, QgsCoordinateTransform, QgsExpression, QgsFeatureRequest, QgsGeometry, QgsMessageLog,
                       QgsPointXY, QgsProject, QgsVectorLayer)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, QTimer

from ..i18n import safe_format
from ..models.schema import canonical_layer_name
from ..utils import steady_reads
from ..utils.commit_window import (CLOSED_TRANSACTION, buffered_save_running, commit_window, is_passthrough,
                                   plain_edit_mode, still_saving, uses_buffered_groups)
from ..utils.compat import geometries_equal
from ..utils.errors import OperationErrors, check_commit, describe
from ..utils.logger import get_logger
from ..utils.measure import ground_length
from ..utils.uuid_utils import FIBERQ_UUID_FIELD, is_blank
from . import interchange_fields as fm
from . import link_entries
from .cable_links import (link_fields, link_layers, link_uuid, near_link_layers, rows_of_cable, slack_layers_of,
                          slack_total_field, table_of)
from .identity_sync import LOG_TAG, data_source_key, holders_of, log_saved_without_id
from .link_sync import fiberq_retotals, note_retotalled
from .undo_manager import _STILL_SAVING_MS

logger = get_logger(__name__)

#: How long, in milliseconds, the job waits before it looks again at a save that still writes: FiberQ Undo's wait.
_WAIT_MS = _STILL_SAVING_MS

#: The title of the pass's messages and the name of its edit commands, as the Cut's own.
_TITLE = QT_TRANSLATE_NOOP('FiberQCut', "Cut infrastructure")
_OPEN = QT_TRANSLATE_NOOP(
    'FiberQCut',
    "The slack loops, fibre breaks and slack totals of the cut cable now follow its parts in your unsaved edits of"
    " {layers}: save {layers} to keep them.")
_NO_SESSION = QT_TRANSLATE_NOOP(
    'FiberQCut', "it would not start editing, so {count} slack loop(s) or fibre break(s) still name the cut cable")
_REFUSED = QT_TRANSLATE_NOOP('FiberQCut', "it refused the new cable reference of feature {fid}")
_TOTALS_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQCut', "it would not take the new slack totals of the parts of the cut cable")
_RELATIONS = QT_TRANSLATE_NOOP('FiberQStore', "Optical relations")
_LATENT = QT_TRANSLATE_NOOP('FiberQStore', "Pass-through elements")

#: The name of the fibre break layer, whose rows carry the distance along their cable.
_BREAK_LAYER = "Fiber break"
_DISTANCE_FIELD = "distance_m"

#: How much closer than the root another part must be to take a row: closer by float noise alone is a tie.
_TIE = 1e-9

#: What :func:`_write` answers when, as the project is cleared, it left a layer the user keeps editing as it is.
_LEFT = "left"


def _tr(text):
    return QCoreApplication.translate('FiberQCut', text)


def _text(value) -> str:
    """A FiberQ ID as stripped text; '' for a blank one."""
    return "" if is_blank(value) else str(value).strip()


class Family:
    """A cut cable and its new parts, from its first cut to the save that keeps them.

    ``root`` is the FiberQ ID the cable had, which the part that kept the
    feature holds; ``cuts`` lists each cut as ``(FiberQ ID of the part cut,
    FiberQ ID of the new part, True when the new part is the second)``, in
    the order they were made; ``temporary`` the new parts' feature numbers at
    the cut; ``original_start`` the point the cable started at before its
    first cut, and ``crs`` the canvas's CRS at that cut, in which a fibre
    break is measured again; ``remainder`` the metres of the cable's slack
    total no loop accounted for at its latest cut, which the root keeps;
    ``remainders`` the metres of the slack total of each new part cut again
    that no loop accounted for at its latest cut, by FiberQ ID, which that
    part keeps; ``left`` the slack total of each part as its
    latest cut left it, by FiberQ ID, which tells a total typed since
    (empty: none is told); ``typed`` the slack total typed on a part since
    its latest cut that a later cut, which could not tell the part's loops,
    left as typed on the part that keeps the part's FiberQ ID, by FiberQ ID,
    which the save keeps while the part reads it (:func:`_typed`; empty:
    none), and which a later cut of the part forgets unless it too leaves
    the part's total as typed; ``starts`` each new part's first point at its
    cut, by FiberQ ID, which tells whether a fibre break naming it is
    measured again. :func:`move_links` reads nothing else, so a caller that
    cuts a cable another way can build one. ``before``, the slack total of
    each part cut as it read before its latest cut, by FiberQ ID, the total
    QGIS's Undo of that cut brings back, is Cut infrastructure's own: it
    tells whether a later cut that cannot tell the part's loops keeps the
    part's remainder (:mod:`fiberq.addons.infrastructure_cut`). So is
    ``retotals``, the slack total FiberQ's slack tools last wrote on each
    part since its latest cut, as the column holds it, by FiberQ ID
    (:func:`note_fiberq_total`): a later cut of the part does not take it
    for a total typed. A cut of the part forgets its figure, unless the part
    read it then: the total the cut left on the part takes its place, and
    the total the part read goes to ``fiberq_before``, Cut infrastructure's
    own too, by FiberQ ID, which QGIS's Undo of the cut brings back, so that
    a cut made again does not take it for a total typed either. A cut
    forgets that one as well, and keeps both the same way when the part read
    it. The save of the cable layer forgets every figure.
    """

    def __init__(self, layer_id, root, original_start, crs, remainder=0.0):
        self.layer_id = layer_id
        self.root = _text(root)
        self.original_start = QgsPointXY(original_start)
        self.crs = crs
        self.remainder = float(remainder or 0.0)
        self.remainders = {}
        self.left = {}
        self.before = {}
        self.retotals = {}
        self.fiberq_before = {}
        self.typed = {}
        self.starts = {}
        self.cuts = []
        self.temporary = []
        #: What of 'relations' and 'pass-through elements' named the root when the family was made: what a flush
        #: names when the project holds neither entry any more (QGIS 3.22 clears them before it removes the layers).
        self.named = []
        #: True once the cable layer's save went through.
        self.due = False

    @property
    def members(self) -> list:
        """The new parts' FiberQ IDs, in the order they were cut."""
        return [child for _parent, child, _after in self.cuts]

    def holds(self, value) -> bool:
        """True when ``value`` is the root's FiberQ ID or a new part's."""
        value = _text(value)
        return bool(value) and (value == self.root or value in self.members)


#: The queues of cut cables of the plugin loads alive, which :func:`note_fiberq_total` tells and
#: :func:`given_after_save` asks.
_QUEUES = weakref.WeakSet()


class _Late:
    """The FiberQ ID a cut gave the part that keeps the feature of a line with no FiberQ ID, which the edit buffer
    dropped, and the part's shape as the edit buffer holds it, which follows the part's edits
    (:meth:`PendingCuts.late_id`)."""

    __slots__ = ("value", "shape", "swept", "cuts", "before", "parked", "pending")

    def __init__(self, value, shape, before=None):
        self.value = value
        self.shape = QgsGeometry(shape)
        #: True once the FiberQ ID sweep left the part out of its line at a save (:func:`given_after_save`).
        self.swept = False
        #: The part's shape as each cut of it left it, the earliest first, and the line's before its first cut, or
        #: None: while the line has that shape again, after QGIS's Undo of the cut, the part waits parked, and
        #: nothing is written for it, until it has a shape a cut left again, after QGIS's Redo.
        self.cuts = [QgsGeometry(shape)]
        self.before = QgsGeometry(before) if before is not None else None
        self.parked = False
        #: The index of the layer's undo stack and the line's shape when the part, following its edits, got the
        #: line's shape from before its first cut outside an edit command, or None: the part waits parked until the
        #: stack's index next changes, and then follows that shape unless the index fell, as QGIS's Undo lowers it
        #: (:meth:`PendingCuts._stack_moved`).
        self.pending = None


class PendingCuts:
    """The cut cables of a project waiting for their save, and the pass that moves what names them; the parts of
    cut lines waiting for the save to get their FiberQ ID (the module docstring).

    One instance per plugin load, made on first use by
    ``FiberQPlugin.pending_cuts()``; :meth:`detach` is safe to call twice.
    ``plugin`` is read for its FiberQ Undo when a pass runs.
    """

    def __init__(self, project=None, iface=None, plugin=None):
        self._project = project
        self.iface = iface
        self.plugin = plugin
        #: layer id -> {root FiberQ ID: Family}
        self._families = {}
        #: layer id -> {fid: _Late}, the parts waiting for the layer's save to get their FiberQ ID.
        self._late = {}
        #: layer id -> (layer, [(signal name, slot)]), for the cable layers with families and the layers with
        #: parts waiting for their FiberQ ID.
        self._layers = {}
        #: layer id -> (undo stack, slot), for the layers whose undo stack's indexChanged is connected
        #: (:meth:`_undo_stack`).
        self._stacks = {}
        #: The project signals connected, as (name, slot).
        self._project_slots = []
        self._timer = None
        #: True while the job runs, so that an event loop inside one of its saves cannot run it again.
        self._running = False
        _QUEUES.add(self)

    @property
    def project(self):
        if self._project is None:
            self._project = QgsProject.instance()
        return self._project

    # --- the families -----------------------------------------------------

    def family_of(self, layer, value):
        """The family of ``layer`` whose root or new part holds the FiberQ ID ``value``, or None."""
        for family in self._families.get(layer.id(), {}).values():
            if family.holds(value):
                return family
        return None

    def add(self, layer, parent, child, child_fid, after, original_start, crs, remainder=None, left=None,
            child_start=None, named=None, before=None, typed=None):
        """Cut infrastructure cut the feature of ``layer`` holding the FiberQ ID ``parent`` in two.

        ``child`` is the FiberQ ID of the new part and ``child_fid`` its feature
        number now; ``after`` is True when the new part is the second part of
        the cut. A part of a family already queued joins that family;
        otherwise ``parent`` is the root of a new one, which takes
        ``original_start``, the point the cable starts at, and ``crs``, the
        canvas's CRS at the cut. ``remainder`` is the metres of the slack
        total of the part cut that no loop accounted for, which the part
        keeping ``parent`` keeps: the family's ``remainder`` when ``parent``
        is the root, else its ``remainders`` under ``parent``; None leaves
        what the family holds. ``left`` is ``{FiberQ ID: slack total}`` of
        the two parts as the cut left them, ``before`` that of the part cut
        as it read before the cut, ``typed`` that of the part that keeps
        ``parent`` when the cut left the slack total typed on it as typed
        (``Family.typed``; the cut forgets an earlier one), and
        ``child_start`` the new part's first point.
        ``named`` is what of 'relations' and 'pass-through elements' names
        the cable, as the caller read it from the feature it cut
        (:func:`~fiberq.core.link_entries.entries_naming`): None, and a new
        family reads it here.
        """
        parent, child = _text(parent), _text(child)
        if not parent or not child:
            return
        family = self.family_of(layer, parent)
        if family is None:
            family = Family(layer.id(), parent, original_start, crs, remainder)
            family.named = list(named) if named is not None else _entries_naming(self.project, layer, family)
            self._families.setdefault(layer.id(), {})[parent] = family
            self._connect(layer)
        elif parent == family.root and remainder is not None:
            family.remainder = float(remainder)
        elif remainder is not None:
            family.remainders[parent] = float(remainder)
        family.left.update({_text(value): total for value, total in (left or {}).items() if _text(value)})
        family.before.update({_text(value): total for value, total in (before or {}).items() if _text(value)})
        family.typed.pop(parent, None)
        family.typed.update({_text(value): total for value, total in (typed or {}).items() if _text(value)})
        if child_start is not None:
            family.starts[child] = QgsPointXY(child_start)
        family.cuts.append((parent, child, bool(after)))
        if child_fid is not None:
            family.temporary.append(int(child_fid))

    # --- a FiberQ ID the edit buffer dropped ----------------------------------

    def late_id(self, layer, fid, value, before=None) -> bool:
        """A cut gave the feature ``fid`` of ``layer``, the part that keeps the feature of a line with no FiberQ
        ID, the FiberQ ID ``value``: when the edit buffer dropped it, it waits for the layer's save, with the
        part's shape as the edit buffer holds it, which follows the part's edits, and ``before``, the line's shape
        before the cut, which tells QGIS's Undo of the cut; a later cut of the part takes its place (the module
        docstring), and while the part follows its edits, the later cut keeps the line's shape before the first cut
        and the shapes the earlier cuts left, so that QGIS's Undo of the later cut, which gives the part the shape an
        earlier cut left, leaves it following. True when it waits."""
        index = layer.fields().indexOf(FIBERQ_UUID_FIELD)
        if index < 0 or not _text(value) or is_passthrough(layer):
            return False
        feature = layer.getFeature(fid)
        values = feature.attributes()
        if not feature.isValid() or (index < len(values) and not is_blank(values[index])):
            return False
        waiting = self._late.setdefault(layer.id(), {})
        earlier = waiting.get(fid)
        late = _Late(_text(value), feature.geometry(), before)
        if earlier is not None and earlier.before is not None and not earlier.parked:
            late.before = QgsGeometry(earlier.before)
            late.cuts = earlier.cuts + late.cuts
        waiting[fid] = late
        self._connect(layer)
        return True

    def swept(self, layer_id, fids) -> set:
        """The fids among ``fids`` of the layer ``layer_id`` whose FiberQ ID waits for the save (:meth:`late_id`),
        each marked as left out of the FiberQ ID sweep's line (:func:`given_after_save`)."""
        waiting = self._late.get(layer_id, {})
        found = {fid for fid in fids if fid in waiting}
        for fid in found:
            waiting[fid].swept = True
        return found

    def _give_late(self, layer_id):
        """Write the FiberQ ID of each part of the saved layer ``layer_id`` that waits for it into the layer's data
        source, on the one saved feature with no FiberQ ID that has the part's shape; say in the "FiberQ UUID" log
        tab how many got theirs, and how many of the parts the FiberQ ID sweep left out of its line are saved
        without one (the module docstring)."""
        waiting = self._late.pop(layer_id, None)
        if not waiting:
            return
        name = layer_id
        try:
            layer = self._layer(layer_id)
            if layer is None:
                return
            name = layer.name()
            provider = layer.dataProvider()
            index = provider.fields().indexOf(FIBERQ_UUID_FIELD)
            found = {fid: _blank_with_shape(provider, index, late.shape) if index >= 0 and not late.parked else []
                     for fid, late in waiting.items()}
            claims = Counter(hits[0] for hits in found.values() if len(hits) == 1)
            given = {fid: hits[0] for fid, hits in found.items() if len(hits) == 1 and claims[hits[0]] == 1}
            changes = {saved: {index: waiting[fid].value} for fid, saved in given.items()}
            if changes and not provider.changeAttributeValues(changes):
                logger.warning(f"{name}: the data source refused the FiberQ ID of {len(changes)} cut line(s) after "
                               f"the save, so they are saved without one")
                given = {}
            if given:
                QgsMessageLog.logMessage(
                    f"{name}: gave {len(given)} feature(s) their own FiberQ ID after the save (the part a cut kept of "
                    f"a line added before the FiberQ ID column existed).", LOG_TAG, Qgis.MessageLevel.Info)
            unsaid = sum(1 for fid, late in waiting.items() if late.swept and fid not in given)
            if unsaid:
                log_saved_without_id(name, unsaid)
        except Exception as e:
            logger.warning(f"{name}: Cut infrastructure could not give {len(waiting)} cut line(s) the FiberQ ID of "
                           f"the cut after the save, so they are saved without one: {e}")

    def _take(self, layer_id, family):
        """``family`` off the list: once its pass starts, or when it is dropped."""
        families = self._families.get(layer_id, {})
        if families.get(family.root) is family:
            del families[family.root]
        if not families:
            self._families.pop(layer_id, None)

    # --- the connections, made on demand ------------------------------------

    def _connect(self, layer):
        """Connect ``layer``'s save, discard and shape changes, and the project's clear and layer removal, once each:
        for a cable layer with families, or a layer with a part waiting for its FiberQ ID."""
        layer_id = layer.id()
        if layer_id not in self._layers:
            slots = []
            for name, method in (("afterCommitChanges", self._committed), ("afterRollBack", self._rolled_back),
                                 ("geometryChanged", self._reshaped)):
                slot = functools.partial(method, layer_id)
                getattr(layer, name).connect(slot)
                slots.append((name, slot))
            self._layers[layer_id] = (layer, slots)
        if not self._project_slots:
            project = self.project
            wanted = [("layersWillBeRemoved", self._layers_will_be_removed)]
            if hasattr(project, "aboutToBeCleared"):
                wanted.append(("aboutToBeCleared", self._cleared))
            for name, slot in wanted:
                getattr(project, name).connect(slot)
                self._project_slots.append((name, slot))

    def _disconnect(self, layer_id):
        """Disconnect what :meth:`_connect` connected to the layer ``layer_id``, and its undo stack's indexChanged
        where :meth:`_undo_stack` connected it."""
        stack, moved = self._stacks.pop(layer_id, (None, None))
        if stack is not None and not sip.isdeleted(stack):
            try:
                stack.indexChanged.disconnect(moved)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"Cut infrastructure was not connected to the undo stack of layer {layer_id}: {e}")
        layer, slots = self._layers.pop(layer_id, (None, []))
        if layer is None or sip.isdeleted(layer):
            return      # a deleted layer took its connections with it
        for name, slot in slots:
            try:
                getattr(layer, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"Cut infrastructure was not connected to {name} of layer {layer_id}: {e}")

    def _tidy(self):
        """Disconnect each layer with no family and no part waiting for its FiberQ ID left, and the project once
        neither is left at all."""
        for layer_id in [layer_id for layer_id in self._layers
                         if layer_id not in self._families and layer_id not in self._late]:
            self._disconnect(layer_id)
        if self._families or self._late or not self._project_slots:
            return
        connected, self._project_slots = self._project_slots, []
        for name, slot in connected:
            try:
                getattr(self.project, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"Cut infrastructure could not leave the project's {name}: {e}")

    # --- the slots --------------------------------------------------------

    def _committed(self, layer_id, *_signal_extras):
        """``afterCommitChanges`` of a cable layer with families, or of a layer with parts waiting for their FiberQ
        ID: those parts get it (:meth:`_give_late`); the families are due, and forget the slack totals FiberQ's
        slack tools wrote, which the save kept; the job runs once the event loop turns."""
        self._give_late(layer_id)
        try:
            families = self._families.get(layer_id)
            if not families:
                self._tidy()
                return
            for family in families.values():
                family.due = True
                family.retotals.clear()
                family.fiberq_before.clear()
            self._start(0)
        except Exception as e:
            logger.warning(f"Cut infrastructure could not queue the cable references of a saved cut: {e}")

    def _reshaped(self, layer_id, fid, geometry, *_signal_extras):
        """``geometryChanged``: the shape of a part waiting for its FiberQ ID (:meth:`late_id`) follows its edits, a
        vertex moved or added or the feature moved, so that the save finds it. While the line has its shape from
        before its first cut again, after QGIS's Undo of the cut, the part waits parked, and once it has a shape a
        cut of it left again, after QGIS's Redo, it follows again; QGIS's Undo of a later cut of the part, which
        gives it the shape the earlier cut left, leaves it following. The user's edits run inside an edit command of
        the layer (:meth:`_editing`): a cut taken back by hand, the part's end moved back onto the line's end and the
        new part deleted, is followed, and the save gives the line the cut's ID. QGIS's Undo and Redo run outside
        one, as do the edits of a script or another plugin that opens none, and an edit made inside a command after a
        nested one ended in it reads as outside one too, as does every edit in a QGIS with no
        ``isEditCommandActive``: when such a change gives a part that follows its edits the line's shape from before
        the cut, the part waits parked until the layer's undo stack next moves (:meth:`_stack_moved`), and stays
        parked if its index fell, as QGIS's Undo lowers it, or else follows that shape. So a cut taken back by a
        script, or by hand and then undone and redone with QGIS's Undo and Redo, is followed too. Each change of the
        part's shape decides anew, and a part already parked that gets the line's shape from before the cut again,
        whatever gives it, stays parked."""
        late = self._late.get(layer_id, {}).get(fid)
        if late is None:
            return
        late.pending = None
        if late.before is not None and geometries_equal(geometry, late.before) and not self._editing(layer_id):
            if not late.parked:
                stack = self._undo_stack(layer_id)
                late.pending = (stack.index(), QgsGeometry(geometry)) if stack is not None else None
            late.parked = True
        elif not late.parked:
            late.shape = QgsGeometry(geometry)
        elif any(geometries_equal(geometry, shape) for shape in late.cuts):
            late.parked = False
            late.shape = QgsGeometry(geometry)

    def _undo_stack(self, layer_id):
        """The undo stack of the layer ``layer_id``, its indexChanged connected to :meth:`_stack_moved` once, until
        :meth:`_disconnect`; None for a layer gone."""
        layer = self._layers.get(layer_id, (None, []))[0]
        if layer is None or sip.isdeleted(layer):
            return None
        stack = layer.undoStack()
        if stack is not None and layer_id not in self._stacks:
            moved = functools.partial(self._stack_moved, layer_id)
            stack.indexChanged.connect(moved)
            self._stacks[layer_id] = (stack, moved)
        return stack

    def _stack_moved(self, layer_id, index, *_signal_extras):
        """indexChanged of the undo stack of the layer ``layer_id``, which Qt emits once the change the stack records
        ran: a part that got the line's shape from before its first cut outside an edit command (:meth:`_reshaped`)
        stays parked where the index fell, as QGIS's Undo lowers it, and else follows that shape, which an edit made
        outside an edit command, or QGIS's Redo, gave it."""
        for late in self._late.get(layer_id, {}).values():
            if late.pending is None:
                continue
            was, shape = late.pending
            late.pending = None
            if index >= was:
                late.parked = False
                late.shape = shape

    def _editing(self, layer_id):
        """True while an edit command of the layer ``layer_id`` runs: an edit of the user's (a vertex moved, the
        feature moved or deleted), never QGIS's Undo or Redo, which Qt refuses in the middle of a command. False
        for a layer gone, or a QGIS with no ``isEditCommandActive``."""
        layer = self._layers.get(layer_id, (None, []))[0]
        active = getattr(layer, "isEditCommandActive", None) if layer is not None and not sip.isdeleted(layer) else None
        return bool(active()) if active is not None else False

    def _rolled_back(self, layer_id, *_signal_extras):
        """``afterRollBack``: the cuts not saved yet were discarded with the rest of the session, the parts waiting
        for their FiberQ ID with them."""
        try:
            for family in [family for family in self._families.get(layer_id, {}).values() if not family.due]:
                self._take(layer_id, family)
            self._late.pop(layer_id, None)
            self._tidy()
        except Exception as e:
            logger.warning(f"Cut infrastructure could not forget a discarded cut: {e}")

    def _layers_will_be_removed(self, payload):
        """``layersWillBeRemoved`` carries layer ids, or layers: a removed cable layer's due families move their
        rows now (the module docstring), and its families go, as do a removed layer's parts waiting for their
        FiberQ ID."""
        try:
            removed = set()
            for item in payload or []:
                removed.add(item if isinstance(item, str) else item.id())
            # QGIS 3.22 has no aboutToBeCleared: its clear removes every layer at once.
            clearing = not hasattr(self.project, "aboutToBeCleared") and removed >= set(self.project.mapLayers())
            for layer_id in [layer_id for layer_id in self._families if layer_id in removed]:
                self._flush(layer_id, clearing)
            for layer_id in removed:
                self._late.pop(layer_id, None)
            self._tidy()
        except Exception as e:
            logger.warning(f"Cut infrastructure could not move the cable references of a removed layer's cuts: {e}")

    def _cleared(self, *_signal_extras):
        """``aboutToBeCleared``: every due family moves its rows now (the module docstring), and every family
        goes."""
        try:
            for layer_id in list(self._families):
                self._flush(layer_id, clearing=True)
            self._tidy()
        except Exception as e:
            logger.warning(f"Cut infrastructure could not move the cable references of the cuts as the project "
                           f"closed: {e}")

    # --- the job ------------------------------------------------------------

    def _start(self, msec):
        """Start the job's timer, made the first time it is needed, to fire in ``msec`` milliseconds."""
        if self._timer is None:
            self._timer = QTimer()
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._run)
        self._timer.start(msec)

    def _run(self):
        """The timer's job (the module docstring)."""
        if self._running:
            self._start(_WAIT_MS)
            return
        self._running = True
        try:
            wait = False
            ready = []
            for layer_id in list(self._families):
                due = [family for family in self._families.get(layer_id, {}).values() if family.due]
                if not due:
                    continue
                layer = self._layer(layer_id)
                if layer is None:
                    for family in due:
                        self._take(layer_id, family)
                    continue
                if self.saving(layer, due):
                    wait = True
                    continue
                for family in due:
                    self._take(layer_id, family)
                ready.extend((layer, family) for family in due)
            if ready:
                self._move(ready, entries=True)
            if wait:
                self._start(_WAIT_MS)
            self._tidy()
        except Exception as e:
            logger.warning(f"Cut infrastructure could not move the cable references of a saved cut: {e}")
        finally:
            self._running = False

    def saving(self, layer, families) -> str:
        """Why the pass for ``families`` of the cable layer ``layer`` must wait for a save that still writes, or
        '' when it need not (the module docstring)."""
        project = self.project
        if any(commit_window(other) == CLOSED_TRANSACTION for other in project.mapLayers().values()
               if isinstance(other, QgsVectorLayer)):
            return "closed transaction"
        layers = [layer] + [other for other in link_layers(project) if other.id() != layer.id()]
        if buffered_save_running(project, layers):
            return "buffered save"
        temporary = [fid for family in families for fid in family.temporary if fid < 0]
        if still_saving(layer, temporary):
            return "still saving"
        return ""

    def _layer(self, layer_id):
        """The cable layer ``layer_id``, or None when it is gone."""
        entry = self._layers.get(layer_id)
        layer = entry[0] if entry is not None else None
        if layer is None or sip.isdeleted(layer):
            layer = self.project.mapLayer(layer_id)
        return layer if isinstance(layer, QgsVectorLayer) and layer.isValid() else None

    def _move(self, cuts, entries, clearing=False):
        """:func:`move_cuts` for ``cuts``, ``[(cable layer, family)]``, in one pass, reported under the Cut's title;
        one message-bar line when it wrote into a session the user keeps open."""
        undo = getattr(self.plugin, "undo_manager", None) if self.plugin is not None else None
        done = {}
        with OperationErrors(_tr(_TITLE), self.iface, absorb=True) as errors:
            done = move_cuts(self.project, cuts, errors, undo=undo, entries=entries, clearing=clearing)
        opened = done.get("open") or []
        if opened:
            names = ", ".join(opened)
            text = safe_format(_tr(_OPEN), _OPEN, layers=names)
            try:
                self.iface.messageBar().pushWarning(_tr(_TITLE), text)
            except (AttributeError, RuntimeError) as e:
                logger.warning(f"Cut infrastructure: {text} ({e})")
        return done

    def _flush(self, layer_id, clearing=False):
        """The project is cleared (``clearing``) or the cable layer ``layer_id`` removed: its due families move
        their rows now, not their entries, unless a save still writes; every family of the layer goes. The log
        names the entries that still name a root, as the project holds them, or as they were when the family was
        made once the project holds neither entry (QGIS 3.22 clears them before it removes the layers)."""
        families = list(self._families.get(layer_id, {}).values())
        for family in families:
            self._take(layer_id, family)
        layer = self._layer(layer_id)
        due = [family for family in families if family.due]
        if not due or layer is None:
            return
        reason = self.saving(layer, due)
        if reason:
            for family in due:
                logger.warning(f"{layer.name()}: the cut of the cable {family.root} was saved, but its save was "
                               f"still writing ({reason}) when the layer left the project, so its slack loops, fibre "
                               f"breaks, relations and pass-through elements still name the part that kept it")
            return
        self._move([(layer, family) for family in due], entries=False, clearing=clearing)
        for family in due:
            left = _entries_naming(self.project, layer, family)
            if not left and link_entries.read_entries(self.project) == (None, None):
                left = family.named
            if left:
                logger.warning(f"{layer.name()}: the layer left the project before the {' and '.join(left)} of the "
                               f"cut cable {family.root} could follow its parts; they still name the part that kept it")

    def detach(self):
        """Move the due families (unless a save still writes), drop the parts waiting for their FiberQ ID, then
        disconnect everything and stop the timer. Safe to call twice."""
        try:
            ready = []
            for layer_id in list(self._families):
                layer = self._layer(layer_id)
                due = [family for family in self._families.get(layer_id, {}).values() if family.due]
                for family in list(self._families.get(layer_id, {}).values()):
                    self._take(layer_id, family)
                if layer is None or not due:
                    continue
                reason = self.saving(layer, due)
                if not reason:
                    ready.extend((layer, family) for family in due)
                    continue
                for family in due:
                    logger.warning(f"{layer.name()}: FiberQ was unloaded while the save of the cut of the cable "
                                   f"{family.root} was still writing ({reason}), so its slack loops, fibre breaks, "
                                   f"relations and pass-through elements still name the part that kept it")
            if ready:
                self._move(ready, entries=True)
        except Exception as e:
            logger.warning(f"Cut infrastructure could not move the cable references of a saved cut at unload: {e}")
        finally:
            self._families.clear()
            self._late.clear()
            _QUEUES.discard(self)
            timer, self._timer = self._timer, None
            if timer is not None:
                timer.stop()
                try:
                    timer.timeout.disconnect(self._run)
                except (RuntimeError, TypeError) as e:
                    logger.warning(f"Cut infrastructure's timer was not connected: {e}")
            self._tidy()


def given_after_save(layer, fids) -> set:
    """The fids among ``fids``, new features of ``layer`` whose edit-buffer copies have no slot for the FiberQ ID
    column, whose FiberQ ID a cut gave and a queue of cut cables writes after the save
    (:meth:`PendingCuts.late_id`): the FiberQ ID sweep leaves them out of its line, and the write after the save
    says what became of them (the module docstring)."""
    found = set()
    for queue in list(_QUEUES):
        found |= queue.swept(layer.id(), fids)
    return found


def _blank_with_shape(provider, index, shape) -> list:
    """The ids of the features ``provider`` holds with no value in its column ``index`` whose shape is ``shape``,
    vertex for vertex, read in the shape's bounding box."""
    box = shape.boundingBox()
    box.grow(max(box.width(), box.height()) / 100.0)
    request = QgsFeatureRequest().setFilterRect(box).setSubsetOfAttributes([index])
    found = []
    for feature in provider.getFeatures(request):
        values = feature.attributes()
        if (index >= len(values) or is_blank(values[index])) and geometries_equal(feature.geometry(), shape):
            found.append(feature.id())
    return found


def note_fiberq_total(cable_layer, fid, value, field) -> None:
    """FiberQ's slack tools wrote a slack total into the column ``field`` of the feature ``fid`` of
    ``cable_layer``, which holds the FiberQ ID ``value``, in the edit session open on the layer.

    For a part of a cut cable waiting for its save, the family keeps the
    figure as the column holds it now (``Family.retotals``), read back from
    the layer: an integer column rounds it at once in an automatic
    transaction group, and at the save otherwise. It keeps it until the
    part's next cut, the save or a discard, so that the cut does not take
    it for a total typed (:mod:`fiberq.addons.infrastructure_cut`). Nothing
    is read for another cable.
    """
    value = _text(value)
    if cable_layer is None or not value or not field:
        return
    families = [family for family in (queue.family_of(cable_layer, value) for queue in list(_QUEUES))
                if family is not None]
    if not families:
        return
    feature = cable_layer.getFeature(int(fid))
    index = feature.fields().indexOf(field) if feature.isValid() else -1
    held = feature.attribute(index) if index >= 0 else None
    try:
        figure = None if is_blank(held) else float(held)
    except (TypeError, ValueError):
        figure = None
    for family in families:
        if figure is None:
            family.retotals.pop(value, None)
        else:
            family.retotals[value] = figure


# --- the pass ---------------------------------------------------------------

#: What :func:`_write` answers for writes put into one of the pass's own sessions of a transaction group
#: (:class:`_Sessions`): they are saved when the pass saves that session, once it has written every layer.
_HELD = "held"


def move_links(project, cable_layer, family, errors, undo=None, entries=True, clearing=False) -> dict:
    """:func:`move_cuts` for ``family`` of ``cable_layer`` alone."""
    return move_cuts(project, [(cable_layer, family)], errors, undo=undo, entries=entries, clearing=clearing)


@steady_reads.steadily
def move_cuts(project, cuts, errors, undo=None, entries=True, clearing=False) -> dict:
    """Move what names each cut cable of ``cuts``, ``[(cable layer, family)]``, to its parts, once the cuts are
    saved (the module docstring), in one pass.

    Everything is read first: each family's parts, the rows that move and
    the slack totals they leave (:func:`_plan`). Then each layer is written
    once for all the families (:func:`_write_plans`). ``errors`` collects
    what could not be moved; ``undo`` is FiberQ Undo, told of each row
    moved; with ``entries`` False the relations and pass-through elements
    are left as they are; ``clearing``: the project is being cleared, with
    every edit session (the module docstring). Runs inside
    :func:`~fiberq.core.link_sync.fiberq_retotals`: a save of its own notes
    the cables it changes, and the parts, re-totalled here, are left alone
    when it closes. A family whose reading fails is reported and left out,
    the others still move. The answer counts what moved: ``loops``,
    ``breaks``, ``measured`` (breaks measured again), ``relations``
    (memberships added), ``elements``, ``totals``, and ``open``, the names
    of the layers written into a session the user keeps open.
    """
    done = Counter()
    opened = []
    plans = []
    with fiberq_retotals():
        for cable_layer, family in cuts:
            try:
                plan = _plan(project, cable_layer, family, errors)
            except Exception as exc:    # one cut cable's surprise leaves the other cut cables' moves
                errors.add(cable_layer.name(), exc)
                continue
            if plan is None:
                continue
            plans.append(plan)
            if entries:
                try:
                    _move_entries(project, cable_layer, plan.parts, family, plan.done)
                except Exception as exc:    # its loops, breaks and slack totals still move
                    errors.add(cable_layer.name(), exc)
        if plans:
            _write_plans(project, plans, errors, undo, opened, clearing)
    for plan in plans:
        moved = plan.done
        logger.info(f"{plan.cable_layer.name()}: the cut cable {plan.family.root} saved in {len(plan.parts)} parts: "
                    f"{moved['loops']} slack loop(s), {moved['breaks']} fibre break(s) ({moved['measured']} measured "
                    f"again), {moved['relations']} relation membership(s) and {moved['elements']} pass-through "
                    f"element(s) moved, {moved['totals']} slack total(s) written")
        done.update(moved)
    result = dict(done)
    result["open"] = opened
    return result


class _Rows:
    """One family's moves in one slack or fibre break layer, read before the pass writes anything: ``writes``,
    ``{fid: {column: value}}``, and what :func:`_write` answered for them (``answer``; None until written)."""

    def __init__(self, plan, layer, is_break):
        self.plan = plan
        self.layer = layer
        self.is_break = is_break
        self.writes = {}
        #: {part index: [row]}: the rows read, by the part they named
        self.read = {}
        #: {fid: part index}: the part each row read names once the moves are written
        self.final = {}
        #: [(the row's FiberQ ID, {column: value})]: what FiberQ Undo is told once the rows are written
        self.relinked = []
        self.moved = 0
        self.measured = 0
        self.answer = None


class _Totals:
    """One family's slack totals, ``writes`` into its cable layer, and what :func:`_write` answered for them."""

    def __init__(self, plan):
        self.plan = plan
        self.layer = plan.cable_layer
        self.writes = {}
        self.answer = None


class _Plan:
    """One family's moves, read whole before the pass writes anything (:func:`_plan`)."""

    def __init__(self, cable_layer, family, parts):
        self.cable_layer = cable_layer
        self.family = family
        self.parts = parts
        self.done = Counter()
        #: [_Rows], one per slack or fibre break layer near the cable layer that names cables
        self.rows = []
        #: The ids of the slack layers the slack totals count; empty when the cable layer keeps no slack total or
        #: has no slack layer.
        self.counted = set()
        #: The name of a counted slack layer without the cable reference or slack length columns: the totals stay.
        self.lacking = ""
        self.totals = _Totals(self)

    def refused(self) -> bool:
        """True when a slack layer the totals count refused the moves, or was left as it was as the project is
        cleared: counted from the loops left on the root, the totals would put every loop on it."""
        return any(rows.layer.id() in self.counted and rows.answer in ("", _LEFT) for rows in self.rows)


def _plan(project, cable_layer, family, errors):
    """What the pass writes for ``family`` of ``cable_layer``, every row read whole before the pass opens a session:
    in an automatic transaction group a read inside an open transaction can end another read of the same layer.
    None when nothing moves: the part that kept the cable is not saved in the layer once, or no other part is."""
    parts = _parts(cable_layer, family)
    if len(parts) < 2:
        if not parts:
            logger.warning(f"{cable_layer.name()}: the part of the cut cable {family.root} that kept it is not "
                           f"in the layer once, so nothing that names it was moved to its parts")
        return None
    plan = _Plan(cable_layer, family, parts)
    for part in parts:
        note_retotalled(cable_layer.id(), part.id(), _text(part.attribute(FIBERQ_UUID_FIELD)))
    near = near_link_layers(project, cable_layer)
    for link_layer in near:
        rows = _plan_rows(project, plan, link_layer, errors)
        if rows is not None:
            plan.rows.append(rows)
    _left_elsewhere(project, cable_layer, near, parts[0], family)
    _plan_totals(project, plan, errors)
    return plan


def _parts(cable_layer, family) -> list:
    """``[root, new part, ...]``, the family's parts as saved, read in one query by FiberQ ID: [] when the root is
    not held once by a saved feature; a new part not held once by one is left out."""
    index = cable_layer.fields().indexOf(FIBERQ_UUID_FIELD)
    if index < 0:
        return []
    wanted = [family.root] + family.members
    expression = "%s IN (%s)" % (QgsExpression.quotedColumnRef(FIBERQ_UUID_FIELD),
                                 ", ".join(QgsExpression.quotedString(value) for value in wanted))
    found = {}
    for feature in steady_reads.features(cable_layer, QgsFeatureRequest().setFilterExpression(expression)):
        found.setdefault(_text(feature.attribute(index)), []).append(feature)
    root = found.get(family.root, [])
    if len(root) != 1 or root[0].id() < 0:
        return []
    parts = [root[0]]
    for value in family.members:
        held = found.get(value, [])
        if len(held) == 1 and held[0].id() >= 0:
            parts.append(held[0])
        elif held:
            logger.warning(f"{cable_layer.name()}: the part {value} of the cut cable {family.root} is held "
                           f"{len(held)} times or not saved, so nothing moves to it")
    return parts


def _transform(source_layer, cable_layer, project):
    """A transform from ``source_layer``'s CRS to the cable layer's, or None when they are the same."""
    if source_layer.crs() == cable_layer.crs():
        return None
    return QgsCoordinateTransform(source_layer.crs(), cable_layer.crs(), project)


def _in_cable_crs(geometry, transform):
    """``geometry`` in the cable layer's CRS: a copy, transformed when ``transform`` is given."""
    copy = QgsGeometry(geometry)
    if transform is not None:
        copy.transform(transform)
    return copy


def nearest_part(geometry, parts) -> int:
    """The index in ``parts``, the root first, of the part ``geometry`` lies nearest to; a tie, or a geometry no
    distance is measured to, stays with the root (0)."""
    if geometry is None or geometry.isEmpty():
        return 0
    distances = [part.geometry().distance(geometry) for part in parts]
    if any(distance < 0 for distance in distances):
        return 0
    best = min(distances)
    if distances[0] <= best + _TIE:
        return 0
    return distances.index(best)


def _starts_at(part, point) -> bool:
    """True when the first vertex of ``part`` is ``point``."""
    vertices = part.geometry().vertices()
    if not vertices.hasNext():
        return False
    first = vertices.next()
    return QgsPointXY(first.x(), first.y()).compare(point, 1e-9 * max(1.0, abs(point.x()), abs(point.y())))


def _point_of(geometry):
    """A row's point, or None for a geometry with none."""
    if geometry is None or geometry.isEmpty():
        return None
    point = geometry.asPoint() if not geometry.isMultipart() else geometry.centroid().asPoint()
    return QgsPointXY(point)


def _same_value(old, new) -> bool:
    """True when the stored ``old`` already reads ``new``: blanks alike, numbers to the micrometre, text as text."""
    if is_blank(old) or is_blank(new):
        return is_blank(old) and is_blank(new)
    if isinstance(new, float):
        try:
            return math.isclose(float(old), new, rel_tol=0.0, abs_tol=1e-6)
        except (TypeError, ValueError):
            return False
    return str(old).strip() == str(new).strip()


def _pools(family, parts) -> list:
    """``[(index, [index, ...])]``: for the root and each new part cut again before the save, its index in
    ``parts`` and the indices of the parts a row naming it may go to, itself and the parts cut from it, directly or
    not, in the order of ``parts``."""
    index_of = {_text(part.attribute(FIBERQ_UUID_FIELD)): index for index, part in enumerate(parts)}
    children = {}
    for parent, child, _after in family.cuts:
        children.setdefault(parent, []).append(child)
    pools = []
    for value, index in sorted(index_of.items(), key=lambda item: item[1]):
        found, waiting = set(), list(children.get(value, []))
        while waiting:
            child = waiting.pop()
            if child in index_of:
                found.add(index_of[child])
            waiting.extend(children.get(child, []))
        if index == 0 or found:
            pools.append((index, [index] + sorted(found)))
    return pools


def _plan_rows(project, plan, link_layer, errors):
    """The moves in ``link_layer`` of the slack loops or fibre breaks that name the root, each to its nearest part,
    and of those that name a part cut again, each to the nearest of that part and the parts cut from it; a break
    measured again where its part does not start where the part it named started. None for a layer without cable
    reference columns."""
    from ..addons.fiber_break import distance_along

    fields = link_fields(link_layer)
    if not fields.layer_id and not fields.uuid:
        return None
    cable_layer, parts, family = plan.cable_layer, plan.parts, plan.family
    names = link_layer.fields()
    rows = _Rows(plan, link_layer, canonical_layer_name(link_layer.name()) == _BREAK_LAYER)
    distance = _DISTANCE_FIELD if rows.is_break and names.indexOf(_DISTANCE_FIELD) >= 0 else ""
    keeps_uuid = names.indexOf(FIBERQ_UUID_FIELD) >= 0
    transform = _transform(link_layer, cable_layer, project)
    links, kept_start = {}, {}
    for named, pool in _pools(family, parts):
        start = family.original_start if named == 0 else family.starts.get(
            _text(parts[named].attribute(FIBERQ_UUID_FIELD)))
        reach = [parts[index] for index in pool]
        # The rows are read whole first: link_uuid reads the project's FiberQ layers, this one included, and in an
        # automatic transaction group a second read of a layer ends a read of it still open.
        rows.read[named] = list(rows_of_cable(link_layer, cable_layer, parts[named]))
        for row in rows.read[named]:
            if row.id() in rows.final:
                continue
            geometry = _in_cable_crs(row.geometry(), transform)
            target = pool[nearest_part(geometry, reach)]
            rows.final[row.id()] = target
            part = parts[target]
            changes = {}
            if target:
                if target not in links:
                    value = link_uuid(cable_layer, part, link_layer, errors=errors) if fields.uuid else None
                    links[target] = [(name, wanted) for name, wanted in (
                        (fields.layer_id, cable_layer.id()), (fields.fid, int(part.id())), (fields.uuid, value))
                        if name]
                changes.update(links[target])
            if distance and start is not None:
                if (target, named) not in kept_start:
                    kept_start[(target, named)] = _starts_at(part, start)
                point = None if kept_start[(target, named)] else _point_of(geometry)
                metres = distance_along(part.geometry(), point, cable_layer, family.crs, errors)[0] if point else None
                if metres is not None:
                    changes[distance] = round(metres, 3)
            changes = {name: value for name, value in changes.items() if not _same_value(row[name], value)}
            if not changes:
                continue
            rows.writes[row.id()] = changes
            if target and any(name in changes for name, _wanted in links[target]):
                rows.relinked.append((row[FIBERQ_UUID_FIELD] if keeps_uuid else None, dict(links[target])))
                if target != named:
                    rows.moved += 1
            if distance in changes:
                rows.measured += 1
    return rows


def _left_elsewhere(project, cable_layer, near, root, family):
    """Log the rows naming the root in each slack or fibre break layer the move leaves out although no layer of its
    FiberQ name is stored where the cable layer is: one of several data sources' layers of that name that the
    tools do not write to (:func:`~fiberq.core.cable_links.near_link_layers`). A copy of a layer the cable layer's
    data source holds, and a layer reading the table of a layer the move takes, are left out without a word."""
    own = data_source_key(cable_layer)
    chosen = {layer.id() for layer in near}
    tables = {table_of(layer) for layer in near}
    layers = link_layers(project)
    here = {canonical_layer_name(layer.name()) for layer in layers if data_source_key(layer) == own}
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    for layer in layers:
        if layer.id() in chosen or table_of(layer) in tables or canonical_layer_name(layer.name()) in here:
            continue
        count = sum(1 for _row in rows_of_cable(layer, cable_layer, root, request))
        if count:
            logger.warning(f"{layer.name()}: {count} slack loop(s) or fibre break(s) name the cut cable {family.root}, "
                           f"but this layer is one of several of its name stored apart from {cable_layer.name()} and "
                           f"not the one FiberQ's tools use, so they still name the part that kept it")


def _in_group(project, layer) -> bool:
    """True when a save of ``layer`` saves other layers too: it edits in an automatic transaction group, or is a
    member of the project's buffered one."""
    if is_passthrough(layer):
        return True
    group = project.editBufferGroup() if uses_buffered_groups(project) else None
    return group is not None and any(member.id() == layer.id() for member in group.layers())


class _Refusals:
    """What a write of several families together was refused for, kept for the log line: each family's own write
    then says what it is refused for (:func:`_write_jobs`)."""

    def __init__(self):
        self.problems = []

    def add(self, what, problem):
        self.problems.append(f"{what}: {describe(problem)}" if what else describe(problem))

    def __str__(self):
        return "; ".join(self.problems)


class _Session:
    """A session the pass opened in a transaction group: the layer it opened it on, the ids of the layers that
    began editing with it, and the jobs (:class:`_Rows`, :class:`_Totals`) written into it."""

    def __init__(self, layer, members):
        self.layer = layer
        self.members = members
        self.jobs = []


class _Sessions:
    """The pass's own sessions in transaction groups, each saved once, when the pass has written every layer
    (:func:`_write`): a group's session holds every layer that began editing with it."""

    def __init__(self, project):
        self.project = project
        #: [_Session], in the order they were opened
        self.open = []

    def editing(self) -> set:
        """The ids of the project's layers being edited."""
        return {layer.id() for layer in self.project.mapLayers().values()
                if isinstance(layer, QgsVectorLayer) and layer.isEditable()}

    def of(self, layer):
        """The open session of the pass that holds ``layer``, or None."""
        return next((session for session in self.open if layer.id() in session.members), None)

    def save(self, session, errors, clearing):
        """Save ``session``, its jobs then 'saved'. One that cannot be saved ends, and each of its jobs is written
        again in a session of its own (:func:`_write`), in the order they were written: the slack totals of a family
        whose slack layer then refused stay as the cut set them. An error as it is saved leaves it to :meth:`end`."""
        together = _Refusals()
        saved = bool(session.jobs) and check_commit(session.layer, together)
        self.open.remove(session)
        if saved:
            for job in session.jobs:
                job.answer = "saved"
            return
        if not session.layer.rollBack():
            logger.warning(f"{session.layer.name()}: the session Cut infrastructure began for it is still open")
        if not session.jobs:
            return
        logger.info(f"{session.layer.name()}: the session Cut infrastructure began for the cut cables was not saved "
                    f"({together}), so each cut cable's writes are made in a session of their own")
        for job in session.jobs:
            if isinstance(job, _Totals) and job.plan.refused():
                job.answer = None
                continue
            job.answer = _write(self.project, job.layer, job.writes, errors, clearing)

    def save_all(self, errors, clearing):
        """Save every open session, in the order they were opened."""
        for session in list(self.open):
            self.save(session, errors, clearing)

    def end(self):
        """End the sessions still open, which only an error leaves, their jobs refused: nothing the pass began
        stays half written."""
        for session in self.open:
            for job in session.jobs:
                job.answer = ""
            if not session.layer.rollBack():
                logger.warning(f"{session.layer.name()}: the session Cut infrastructure began for it is still open")
        self.open = []


def _write_plans(project, plans, errors, undo, opened, clearing):
    """Write every plan: each slack and fibre break layer once for all of them, then each cable layer's slack totals
    once, for the plans whose counted slack layers took their loops; then the pass's sessions of transaction groups
    are saved, but first one that holds such a slack layer and not the cable layer whose totals count it. Then
    each plan counts what its layers took (:func:`_counted_up`), also when an error stopped the writes."""
    sessions = _Sessions(project)
    try:
        for layer, jobs in _by_layer(rows for plan in plans for rows in plan.rows if rows.writes):
            _write_jobs(project, layer, jobs, errors, clearing, sessions)
        due = []
        for plan in plans:
            if not plan.totals.writes or plan.lacking:
                continue
            for rows in plan.rows:
                session = sessions.of(rows.layer) if rows.layer.id() in plan.counted else None
                if session is not None and plan.cable_layer.id() not in session.members:
                    sessions.save(session, errors, clearing)
            if not plan.refused():
                due.append(plan.totals)
        for layer, jobs in _by_layer(due):
            _write_jobs(project, layer, jobs, errors, clearing, sessions)
        sessions.save_all(errors, clearing)
    finally:
        sessions.end()
        for plan in plans:
            _counted_up(plan, undo, opened, errors)


def _by_layer(jobs) -> list:
    """``[(layer, [job, ...])]``: ``jobs`` by the layer they write, the layers in the order they first come."""
    grouped = {}
    for job in jobs:
        grouped.setdefault(job.layer.id(), (job.layer, []))[1].append(job)
    return list(grouped.values())


def _write_jobs(project, layer, jobs, errors, clearing, sessions):
    """Write the writes of ``jobs``, each one family's for ``layer``, together (:func:`_write`), and set each job's
    ``answer``; when the layer refuses them together, each job's are written on their own, so that one family's
    refusal leaves the others' writes."""
    if len(jobs) == 1:
        answers = [_write(project, layer, jobs[0].writes, errors, clearing, sessions)]
    else:
        merged = {}
        for job in jobs:
            for fid, changes in job.writes.items():
                merged.setdefault(fid, {}).update(changes)
        together = _Refusals()
        answer = _write(project, layer, merged, together, clearing, sessions)
        if answer:
            answers = [answer] * len(jobs)
        else:
            logger.info(f"{layer.name()}: it refused the writes of {len(jobs)} cut cables together ({together}), so "
                        f"each cut cable's are written on their own")
            answers = [_write(project, layer, job.writes, errors, clearing, sessions) for job in jobs]
    for job, answer in zip(jobs, answers):
        job.answer = answer
        if answer == _HELD:
            sessions.of(layer).jobs.append(job)


def _write(project, layer, writes, errors, clearing=False, sessions=None) -> str:
    """Write ``writes``, ``{fid: {column: value}}``, into ``layer``: into the session the user keeps open, unsaved,
    in one edit command ('open'), or else in a session of its own, committed ('saved'); '' when it was refused,
    which ``errors`` says, with nothing left in the layer's edit buffer that this began. As the project is cleared
    (``clearing``), which drops every session, a layer the user keeps editing takes the writes only when its
    session holds nothing else and saves no other layer: in one edit command, committed with the layer left
    editing ('saved'); otherwise nothing is written (``_LEFT``), and the caller logs what stays.

    ``sessions`` are the pass's own sessions of transaction groups (:class:`_Sessions`): a layer one of them holds
    takes the writes in one edit command, saved with that session (``_HELD``), and a session this opens in a
    transaction group, which other layers begin editing with, becomes one of them, so that the pass saves the
    group once. Without them, or with transaction groups off, a session of its own is committed at once.

    A session this did not open is never ended. A layer that cannot be edited, a read-only one say, is refused
    before a session is asked for: in a buffered transaction group, which does not hold such a layer, asking
    starts the group's session, or answers yes while the user's runs, and ending the session that leaves the layer
    out ends the whole group's, the user's edits with it."""
    if sessions is not None and sessions.of(layer) is not None:
        return _HELD if _commanded(layer, writes, errors) else ""
    if layer.isEditable():
        if clearing and (layer.isModified() or _in_group(project, layer)):
            return _LEFT
        if not _commanded(layer, writes, errors):
            return ""
        if not clearing:
            return "open"
        if layer.commitChanges(False):
            return "saved"
        errors.add(layer.name(), "; ".join(layer.commitErrors()))
        return ""
    refused = safe_format(_tr(_NO_SESSION), _NO_SESSION, count=len(writes))
    if not layer.supportsEditing():
        errors.add(layer.name(), refused)
        return ""
    group = project.editBufferGroup() if uses_buffered_groups(project) else None
    theirs = group is not None and group.isEditing()
    grouped = sessions is not None and not plain_edit_mode(project)
    editing = sessions.editing() if grouped else set()
    if not layer.startEditing():
        errors.add(layer.name(), refused)
        return ""
    if not layer.isEditable():
        # A buffered group's session that does not hold the layer: the user's is left as it is, one this began ends.
        errors.add(layer.name(), refused)
        if not theirs and not layer.rollBack():
            logger.warning(f"{layer.name()}: the session Cut infrastructure began for it is still open")
        return ""
    began = sessions.editing() - editing if grouped else set()
    if began - {layer.id()}:
        # A transaction group's session, which the group's other layers began editing with: saved once the pass has
        # written them all.
        sessions.open.append(_Session(layer, began | {layer.id()}))
        return _HELD if _commanded(layer, writes, errors) else ""
    if _changed(layer, writes, errors) and check_commit(layer, errors):
        return "saved"
    if not layer.rollBack():
        logger.warning(f"{layer.name()}: what Cut infrastructure began to write is still in its edit buffer")
    return ""


def _commanded(layer, writes, errors) -> bool:
    """``writes`` made in ``layer``'s session in one edit command; False, the command taken back, when a change was
    refused, which ``errors`` says."""
    layer.beginEditCommand(_tr(_TITLE))
    if not _changed(layer, writes, errors):
        layer.destroyEditCommand()
        return False
    layer.endEditCommand()
    return True


def _changed(layer, writes, errors) -> bool:
    """Every change of ``writes`` made in ``layer``'s session; False at the first one refused, said."""
    fields = layer.fields()
    for fid, changes in sorted(writes.items()):
        for name, value in changes.items():
            if not layer.changeAttributeValue(fid, fields.indexOf(name), value):
                errors.add(layer.name(), safe_format(_tr(_REFUSED), _REFUSED, fid=fid))
                return False
    return True


def _counted_up(plan, undo, opened, errors):
    """Count what ``plan``'s layers took, tell FiberQ Undo of each row moved, add to ``opened`` each layer written
    into a session the user keeps open, and say what stays."""
    family, cable_layer = plan.family, plan.cable_layer
    for rows in plan.rows:
        if rows.answer in ("open", "saved"):
            plan.done["breaks" if rows.is_break else "loops"] += rows.moved
            plan.done["measured"] += rows.measured
            if rows.answer == "open" and rows.layer.name() not in opened:
                opened.append(rows.layer.name())
            if undo is not None:
                for value, link in rows.relinked:
                    undo.relinked(rows.layer.id(), value, link)
        elif rows.answer == _LEFT:
            logger.warning(f"{rows.layer.name()}: the project closed while this layer was still being edited, so "
                           f"{len(rows.writes)} slack loop(s) or fibre break(s) of the cut cable {family.root} still "
                           f"name the part that kept it")
    if not plan.counted:
        return
    if plan.refused():
        logger.warning(f"{cable_layer.name()}: the slack loops of the cut cable {family.root} did not follow its "
                       f"parts, so the parts' slack totals stay as the cut set them")
        return
    if plan.lacking:
        logger.warning(f"{plan.lacking} has no cable reference or slack length columns, so the slack totals of the "
                       f"parts of the cut cable {family.root} stay as the cut left them")
        return
    totals = plan.totals
    if not totals.writes or totals.answer is None:
        return
    if totals.answer == _LEFT:
        logger.warning(f"{cable_layer.name()}: the project closed while this layer was still being edited, so the "
                       f"slack totals of the parts of the cut cable {family.root} stay as the cut set them")
        return
    if not totals.answer:
        errors.add(cable_layer.name(), _tr(_TOTALS_REFUSED))
        return
    plan.done["totals"] += len(totals.writes)
    if totals.answer == "open" and cable_layer.name() not in opened:
        opened.append(cable_layer.name())
    cable_layer.triggerRepaint()


# --- the relations and pass-through elements ------------------------------------

def _storable(project, cable_layer, parts) -> dict:
    """``{part index: FiberQ ID}`` of the new parts whose ID an entry may keep: it names the part alone."""
    items = [(_text(part.attribute(FIBERQ_UUID_FIELD)), cable_layer.id(), part.id()) for part in parts[1:]]
    allowed = link_entries.storable_uuids(project, items)
    return {index: item[0] for index, item in enumerate(items, start=1) if item in allowed}


def _move_entries(project, cable_layer, parts, family, done):
    """Add each new part to the relations listing the root, and move the pass-through elements along it to a
    record of its own; each entry written once, when it changed."""
    from .project_store import write_json_entry

    relations, latent = link_entries.read_entries(project)
    if relations is None and latent is None:
        return
    root = parts[0]
    storable = _storable(project, cable_layer, parts)
    index_of = {_text(part.attribute(FIBERQ_UUID_FIELD)): index for index, part in enumerate(parts)}
    written = []
    if relations is not None and _follow_relations(relations, cable_layer, parts, family, index_of, storable, done):
        if write_json_entry(link_entries.SCOPE, link_entries.RELATIONS_KEY, relations,
                            QCoreApplication.translate('FiberQStore', _RELATIONS), project=project):
            written.append("relations")
    if latent is not None and _follow_latent(project, latent, cable_layer, parts, storable, done):
        if write_json_entry(link_entries.SCOPE, link_entries.LATENT_KEY, latent,
                            QCoreApplication.translate('FiberQStore', _LATENT), project=project):
            written.append("pass-through elements")
    if written:
        link_entries.entries_changed(project)
        logger.info(f"{cable_layer.name()}: the {' and '.join(written)} name the parts of the cut cable "
                    f"{_text(root.attribute(FIBERQ_UUID_FIELD))}")


def _member(cable_layer, part, value) -> dict:
    """A relation member naming ``part``: its pair, and its FiberQ ID ``value`` when it may be kept."""
    member = {"layer_id": cable_layer.id(), "fid": int(part.id())}
    if value:
        member[link_entries.MEMBER_UUID] = value
    return member


def _follow_relations(relations, cable_layer, parts, family, index_of, storable, done) -> bool:
    """Each new part joins every relation listing the root, next to the part it was cut from, in the order the
    cuts were made; True when a relation changed."""
    cable = link_entries.cable_names(cable_layer.id(), parts[0].id(), family.root)
    changed = False
    for relation in relations.get("relations") or []:
        if not isinstance(relation, dict) or not isinstance(relation.get("cables"), list):
            continue
        anchors = {}
        for member in relation["cables"]:
            if link_entries.member_names(member, cable):
                anchors[family.root] = member
                break
        if not anchors:
            continue
        for parent, child, after in family.cuts:
            index = index_of.get(child)
            if index is None:
                continue        # undone before the save
            anchor = anchors.get(parent)
            if anchor is None:
                logger.warning(f"{cable_layer.name()}: the part {child} of the cut cable {family.root} was not "
                               f"added to the relation {relation.get('name', '')!r}: the part it was cut from is "
                               f"not there")
                continue
            entry = _member(cable_layer, parts[index], storable.get(index))
            if link_entries.add_member_next_to(relation, anchor, entry, after):
                anchors[child] = entry
                done["relations"] += 1
                changed = True
    return changed


def _element_points(project, cable_layer, elements) -> dict:
    """``{id(element): geometry in the cable layer's CRS}`` of the pass-through elements whose feature is found:
    by its FiberQ ID, the holder its pair names among several; by its pair when it has none."""
    from .cable_links import is_fiberq_point_layer

    layers = [layer for layer in project.mapLayers().values() if is_fiberq_point_layer(layer)]
    values = {link_entries.element_uuid(element) for element in elements} - {""}
    holders = holders_of(project, values, layers=layers) if values else {}
    points = {}
    for element in elements:
        own = link_entries.element_uuid(element)
        pair = link_entries.pair_of(element)
        place = None
        if own:
            found = [(holder.layer_id, holder.fid) for holder in holders.get(own, [])]
            if pair in found:
                place = pair
            elif len(found) == 1:
                place = found[0]
        elif pair is not None:
            place = pair
        if place is None:
            continue
        layer = project.mapLayer(place[0])
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
            continue
        feature = layer.getFeature(int(place[1]))
        if not feature.isValid() or not feature.hasGeometry():
            continue
        points[id(element)] = _in_cable_crs(feature.geometry(), _transform(layer, cable_layer, project))
    return points


def _follow_latent(project, latent, cable_layer, parts, storable, done) -> bool:
    """The pass-through elements along a new part go to a record of its own, under its key, with its FiberQ ID;
    True when the entry changed. A part whose key another record holds keeps none: they stay on the root, as an
    element whose feature cannot be found does, and one log line per cut names them. A record set aside while
    the cable was gone (:func:`~fiberq.core.link_entries.park_latent`), which the root holding the cable's FiberQ
    ID again finds, is split where it is: the root's elements stay set aside, under that ID, until a heal puts
    them under the root's key (:func:`~fiberq.core.link_entries.heal_latent`)."""
    records = latent.get("cables")
    if not isinstance(records, dict):
        return False
    root = parts[0]
    key = link_entries.latent_record_key(latent, cable_layer.id(), root.id(), root.attribute(FIBERQ_UUID_FIELD))
    record = link_entries.latent_record(latent, key)
    if record is None:
        return False
    listed = record.get("elements") if isinstance(record, dict) else record
    if not isinstance(listed, list):
        return False
    points = _element_points(project, cable_layer, [element for element in listed if isinstance(element, dict)])
    free = {index for index in range(1, len(parts))
            if link_entries.cable_key(cable_layer.id(), parts[index].id()) not in records}
    stay = []

    def part_of(element):
        geometry = points.get(id(element))
        if geometry is None:
            stay.append((element, "its feature was not found"))
            return None
        index = nearest_part(geometry, parts)
        if index and index not in free:
            stay.append((element, f"the part it lies along, feature {parts[index].id()}, has a record of its own"))
            return None
        return index or None

    kept, moving = link_entries.split_latent_record(record, part_of)
    if stay:
        names = "; ".join("%s (%s)" % (link_entries.element_uuid(element) or link_entries.pair_of(element), reason)
                          for element, reason in stay)
        logger.warning(f"{cable_layer.name()}: {len(stay)} pass-through element(s) of the cut cable "
                       f"{_text(root.attribute(FIBERQ_UUID_FIELD))} stay on the part that kept it: {names}")
    if not moving:
        return False
    if link_entries.is_detached_key(key):
        latent[link_entries.DETACHED][key[1]] = kept
    else:
        records[key] = kept
    for index, elements in sorted(moving.items()):
        entry = {"elements": elements}
        if storable.get(index):
            entry[link_entries.RECORD_UUID] = storable[index]
        records[link_entries.cable_key(cable_layer.id(), parts[index].id())] = entry
        done["elements"] += len(elements)
    return True


def _entries_naming(project, cable_layer, family) -> list:
    """What of 'relations' and 'pass-through elements' names the root of ``family``: what a flush left behind."""
    root = _parts(cable_layer, family)[:1]
    if not root:
        return []
    relations, latent = link_entries.read_entries(project)
    return link_entries.entries_naming(relations, latent, cable_layer.id(), root[0].id(), family.root)


# --- the slack totals ---------------------------------------------------------

def _plan_totals(project, plan, errors):
    """Each part's slack total once the moves are written, counted from the loops read before them
    (:func:`_counted`): its loops, plus the family's remainder on the root and, on a new part cut again, the
    remainder its cuts left (``family.remainders``); only a figure that differs is kept (``plan.totals``),
    and a part whose total was typed after the cut, or that a cut left as typed, keeps its own (:func:`_typed`).
    With no slack layer there, or one without the cable reference and slack length columns, nothing is kept, and
    no layer or column is added."""
    cable_layer, parts, family = plan.cable_layer, plan.parts, plan.family
    field = slack_total_field(cable_layer)
    slack_layers = slack_layers_of(project, cable_layer)
    if not field or not slack_layers:
        return
    plan.counted = {slack_layer.id() for slack_layer in slack_layers}
    for slack_layer in slack_layers:
        if not link_fields(slack_layer).layer_id or not fm.actual_field(slack_layer.fields().names(), "duzina_m"):
            plan.lacking = slack_layer.name()
            return
    before, after = _counted(plan, slack_layers, errors)
    typed = _typed(plan, field, before)
    fields = cable_layer.fields()
    has_total = fields.indexOf("total_len_m") >= 0
    for index, part in enumerate(parts):
        if part.id() in typed or after[index] is None:
            continue
        beyond = family.remainders.get(_text(part.attribute(FIBERQ_UUID_FIELD)), 0.0)
        metres = after[index] + (family.remainder if index == 0 else beyond)
        changes = {field: _fitted(fields.field(field), metres)}
        if has_total:
            changes["total_len_m"] = float(ground_length(part.geometry(), cable_layer, project=project)) + metres
        changes = {name: value for name, value in changes.items() if not _same_value(part[name], value)}
        if changes:
            plan.totals.writes[part.id()] = changes


def _counted(plan, slack_layers, errors):
    """``(before, after)``: the metres of the loops in ``slack_layers`` that name each part, by its index in
    ``plan.parts``, before the moves and once they are written, as the slack totals count them (a blank length is
    none); None for a part with a loop whose length cannot be read, which ``errors`` says. The rows the moves read
    are counted as they read them; each other part's are read here."""
    count = len(plan.parts)
    before, after = [0.0] * count, [0.0] * count
    unread_before, unread_after = set(), set()
    moves = {rows.layer.id(): rows for rows in plan.rows}
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    for slack_layer in slack_layers:
        length = fm.actual_field(slack_layer.fields().names(), "duzina_m")
        rows = moves.get(slack_layer.id())
        seen = set()
        for index, part in enumerate(plan.parts):
            if rows is not None and index in rows.read:
                loops = rows.read[index]
            else:
                loops = list(rows_of_cable(slack_layer, plan.cable_layer, part, request))
            for loop in loops:
                if loop.id() in seen:
                    continue
                seen.add(loop.id())
                final = rows.final.get(loop.id(), index) if rows is not None else index
                value = loop[length]
                if is_blank(value):
                    continue
                try:
                    metres = float(value)
                except (TypeError, ValueError) as exc:
                    errors.add(slack_layer.name(), f"slack feature {loop.id()}: {describe(exc)}")
                    unread_before.add(index)
                    unread_after.add(final)
                    continue
                before[index] += metres
                after[final] += metres
    for index in unread_before:
        before[index] = None
    for index in unread_after:
        after[index] = None
    return before, after


def _typed(plan, field, before) -> set:
    """The feature numbers of the parts whose slack total, as saved, was typed after the cut: it reads neither what
    the cut left (``family.left``) nor ``before``, the metres of the loops that named the part before the moves,
    which is what FiberQ's slack tools write, or it reads what a cut that could not tell the part's loops left on
    it as typed (``family.typed``) and not ``before``; and of the parts whose loops cannot be counted (None)."""
    family, cable_layer = plan.family, plan.cable_layer
    if not family.left:
        return set()
    column = cable_layer.fields().field(field)
    typed = set()
    for index, part in enumerate(plan.parts):
        value = _text(part.attribute(FIBERQ_UUID_FIELD))
        kept = value in family.typed and _same_value(part[field], family.typed[value])
        if value not in family.left or (not kept and _same_value(part[field], family.left[value])):
            continue
        if before[index] is not None and _same_value(part[field], _fitted(column, before[index])):
            continue
        typed.add(part.id())
        if before[index] is not None:
            logger.info(f"{cable_layer.name()}: the slack total of the part {value} of the cut cable {family.root} "
                        f"was typed after the cut, so it stays {part[field]}")
    return typed


def _fitted(field, value):
    """``value`` as the column can hold it: a whole number for an integer column."""
    name = (field.typeName() or "").lower()
    if any(kind in name for kind in ("int", "integer", "whole")):
        return int(round(value))
    return value


__all__ = ["Family", "PendingCuts", "move_cuts", "move_links", "nearest_part", "note_fiberq_total"]
