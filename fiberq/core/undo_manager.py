"""
FiberQ v2 - Undo Manager

Independent undo/redo system for FiberQ toolbar operations.

This operates separately from QGIS's built-in undo (Ctrl+Z) to provide
reliable undo for plugin-created features across multiple layers.

FiberQ Undo follows its own features by fid, never by a copied FiberQ ID. An
operation names the layer, the fid and the ``fiberq_uuid`` of its feature, and
acts only on the feature at that fid while it still holds that ID; otherwise it
refuses and says so, and removes or changes nothing. FiberQ's own operations
that move or put back a feature give the operations that name it its new place:
Change element type (``follow``, from the source to the target and back), FiberQ
Undo's re-add of a deleted feature and Redo's re-add of an added one. The places
they moved it from stay with the operation, oldest first: when the user takes
such a move back with QGIS's Undo or a discard, the feature back at one of them,
still holding the ID, is the one the operation is about. Splitting a route and
merging routes replace a feature with new features that have IDs of their own:
an operation that named it then refuses. Cut infrastructure keeps the feature,
its fid and its ID on the longer part and adds the other part as a new feature
with an ID of its own (``cut``): while a feature of that layer holds the new
part's ID, an operation that names the feature refuses too, with a message of
its own, also after the project was read again, since the operation keeps the
note of the cut; nothing is removed by that ID. On a layer with no
``fiberq_uuid`` column, a cut that a save of the layer stored stands; until
then it stands while the Cut's own edit command is applied on the layer's undo
stack, or the part it added still waits in the edit session, and QGIS's Undo of
the cut, a discard of the session or an edit made after that Undo takes it
back, for good once the stack dropped that command: FiberQ follows the stack,
so a command QGIS makes later where the dropped one was is not taken for it. In
an automatic transaction group, where the part the Cut added has its
saved fid at once, such a cut stands until the feature has again the shape it
had before that cut or an earlier one. Once the cut is taken back, the operation
is about the whole feature again (FiberQ Undo of its add removes it). An add left
waiting in an edit session has a temporary fid until its layer is saved, and the
commit gives the operation the saved one (``committedFeaturesAdded``) when the
add there still holds the operation's ID and no other feature of that commit
holds it, in an ordinary edit buffer and in a buffered transaction group, also
after the project was read again, which gives its layers the ids the closed
project's layers had. Any other temporary fid of that layer, in an operation
that recorded an ID, names nothing from then on. In a buffered transaction group
the save can still fail once the commit has saved the adds, and the operation
waits: it takes the saved fid when the save goes through, which QGIS says with
the layer's afterCommitChanges inside the commit call, and, when the data source
refused the save, at the first look after the call returned; both times only
while the feature saved there then holds the ID. That look comes at the first
turn of the event loop after the call returned, unless code connected to the
save ran an event loop inside the commit call (processEvents, a modal dialog):
while the layer's data provider holds the group's transaction, which it does at
each signal QGIS emits for the layers' saved adds and changes, but not at the
checks before them, at afterCommitChanges, editingStopped, layerModified or a
refused save's dataChanged, which QGIS emits inside the call too, nor before or
after the call, or an add of the wait is still among the layer's edit buffer's
adds, the save is still running, so the wait is not decided then and is looked
at again a moment later, also once the call returned. A FiberQ Undo or Redo
pressed in such an event loop then leaves the wait open, undoes or redoes
nothing and says that the layer is still being saved; one pressed in an event
loop that code connected to a layer's afterCommitChanges or editingStopped runs
is handled as once the call returned (see the limits below). QGIS drops a
refused save's adds from its edit buffer and takes the file back, so their
temporary fids name nothing from then on, but a table also open in a second
layer can keep an add in the file, and FiberQ Undo then removes FiberQ's own
feature there. In a script that goes on before the event loop runs, a wait ends
at the layer's next save that adds features to it, at the next FiberQ Undo or
Redo once the call returned, at clear() or at detach(), and the wait's temporary
fids name nothing from then on, also where a second layer kept the add in the
file: FiberQ Undo then refuses FiberQ's own feature there. A wait whose layer
was deleted, removed from the project or with the project cleared, ends at the
next look at it, and its temporary fids name nothing. In an automatic
transaction group an add has its saved fid at once.

A place recorded in a GeoPackage layer, an SQLite file or a SpatiaLite layer
stays valid when the project is read again: the layer read again has the id it
had, and its features their fids. A place recorded in a layer of any other data
source names a feature only while the project holds the layer object it was
recorded in (``_token``): a memory layer read again with the project comes back
empty under the same id and hands its fids out again, so a place recorded before
the read names nothing after it. When FiberQ itself moves a layer into a
GeoPackage (Save all layers to GeoPackage, auto-save), the places recorded in it
under the mark it carried, or under none, outlive the layer object from then on,
as those of a GeoPackage layer do, only where the fids show that the move kept
them and only at a fid the layer held at the move: a GeoPackage layer read it,
or the memory, OGR or SpatiaLite provider did and its fids ran from 1 without a
gap; each feature held its own fid, or none, in a column named fid other than
the layer's key, where there is one; and it reads the same fids after the move.
QGIS's writer numbers the features from 1 in the order the layer hands them out,
which those three providers do by fid, except an OGR file whose features carry
ids of their own in another order, such as a GeoJSON file written elsewhere,
until QGIS saves an edit to it, and takes a column named fid, as a GeoPackage
table's key usually is, for the fids; so after a gap, from a shapefile, whose
fids start at 0, and from a column named fid that holds other fids, the features
get other fids, while a GeoPackage layer's features keep theirs, a gap included,
where its key column is named fid; a table keyed by a column of another name has
its features numbered from 1 too, so after a gap its places name nothing. A
place whose feature was deleted before the move or hidden by a filter, which the
writer leaves out, names nothing from then on: the GeoPackage hands a fid above
its highest out to the next feature saved there. Everywhere else those places
name nothing from then on too, and FiberQ Undo refuses them
(``moved_into_geopackage``). The move reads the layer's fids, and tells FiberQ
Undo, only for a layer one of its operations names (``names``).

An operation that recorded no FiberQ ID, or a place in a layer with no
``fiberq_uuid`` column, names the feature by its fid alone, and only while the
layer, read through its edit buffer, has a feature at that fid, and, below
QGIS 3.40, in a GeoJSON file no other one (``_exists``); FiberQ Undo never
compares the geometry there. Some files give their features other fids
at a save: a save that deletes features from a shapefile, a GeoJSON file or a
CSV file gives the features after the first deleted one lower fids, and a
FlatGeobuf file is written again in the order of its spatial index at a
save that adds or deletes features or changes a geometry. From such a save of
the layer on, each place named by its fid alone in it at the first deleted fid
or above, or at any fid of a FlatGeobuf file, names nothing, and so does one at
a temporary fid once a save stored the add there; FiberQ Undo then refuses it
with a message of its own, and removes nothing (``_fids_lost``). The features
of a GeoJSON file can carry "id" members, which QGIS reads as their fids:
unless its fids were 0, 1, 2 and so on, a save that deletes features there,
or changes an attribute or a geometry, can give a feature with no such member
another fid, and every place named by its fid alone in the file names nothing
from it on (``_fids_numbered``). A save with Save Layer Edits, which keeps the
layer in edit mode, leaves the records of the features it deleted in a
shapefile on QGIS 3.40 and 4.4, and the fids with them, until QGIS packs the
file once editing stops (QGIS 3.22 packs it at that save): such a place names
nothing from that pack on (``_fids_packed``). At FiberQ's
own save of its adds to a FlatGeobuf file, the fids the commit lists are the
ones from before the file was written again, and FiberQ does not take them
(``commit_and_take_ids``): it looks each add up by its FiberQ ID or, on a layer
with no such column, by its shape, as FiberQ 1.7.0 did.

Limits: in an automatic transaction group a GeoPackage can hand a recorded fid
out again after Rollback Edits, or after QGIS's Undo of an add, and a QGIS copy
holding the ID that takes that fid is then taken for the feature, as it is in a
table whose key has no AUTOINCREMENT, which hands the largest fid out again once
that row's delete is saved, in the session and after the project was read again.
A script that saves again before the event loop runs while a wait is still open,
in the buffered group or after switching the project to automatic transaction
groups, lets that save's afterCommitChanges give the wait the fid of a QGIS copy
holding the ID, and FiberQ Undo then removes that copy. A FiberQ Undo or Redo
pressed in an event loop that code connected to a layer's afterCommitChanges or
editingStopped runs inside a buffered save's commit call, once QGIS let the
group's transaction go, is handled as once the call returned: it ends the wait
as for a failed save and refuses the operation of a save that went through,
naming causes none of which holds (measured on 4.4), or undoes only in the edit
buffer, which QGIS then discards, and says that it did (measured on 3.40, 4.2
and 4.4; a redo likewise on 4.4), or says that the layer could not be opened for
editing and drops the operation (measured on 3.40, 4.2 and 4.4). A place
recorded in a PostGIS layer, or in one of another database provider, names
nothing once the project was read again, and so does a place recorded before
QGIS's Make Permanent or Change Data Source moved its layer into a GeoPackage:
FiberQ Undo refuses those, and removes nothing. QGIS's own Make Permanent of a
memory layer whose fids have a gap, done in the session, gives the features
above the gap new fids, and FiberQ is not told of that move: FiberQ Undo then
refuses an operation on such a feature that recorded an ID, as changed outside
FiberQ, and for one that recorded none it removes another feature, the one now
at the recorded fid (measured on 3.40 and 4.4). After FiberQ's own move of a
layer into a GeoPackage whose fids do not show that the move kept them, FiberQ
Undo refuses its own feature there, also in a layer of another provider, such as
a database's or a virtual layer, whose fids the move can keep too. A step that a
script recorded with no ID, in a file whose features carry ids of their own in
another order, such as a GeoJSON file written elsewhere, before QGIS saved an
edit to it, can name another feature once FiberQ moved the layer into a
GeoPackage, and FiberQ Undo then removes that feature (measured on 3.22, 3.40,
4.2 and 4.4).

Usage:
    # After placing a feature:
    undo_manager.record_add(layer, feature)

    # Before deleting a feature:
    undo_manager.record_delete(layer, feature)

    # Undo/Redo:
    undo_manager.undo()
    undo_manager.redo()
"""

import functools
import time
from collections import deque, namedtuple
from enum import Enum
from uuid import uuid4

from qgis.core import (
    Qgis, QgsExpression, QgsFeatureRequest, QgsProject, QgsRectangle, QgsVectorLayer, QgsFeature, QgsGeometry
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, QTimer

from ..i18n import safe_format
from ..utils.commit_window import uses_buffered_groups
from ..utils.errors import (
    OperationErrors, commit_and_take_ids, keeps_file_ids, pack_pending, packs_on_save, sorts_on_save
)
from ..utils.uuid_utils import FIBERQ_UUID_FIELD, bind_carrier, forget_trusted, is_blank, trust_once
from ..utils.logger import get_logger
from ..utils.spatial import indexable_box
from .identity_sync import holders_of
logger = get_logger(__name__)

#: WP4 4.2 item R7, the undo/redo half. Strings in the FiberQUndo context, with
#: QT_TRANSLATE_NOOP at the literal so pylupdate6 can read it.
_UNDO_TITLE = QT_TRANSLATE_NOOP('FiberQUndo', "FiberQ Undo")
_NOT_EDITABLE = QT_TRANSLATE_NOOP(
    'FiberQUndo', "the layer could not be opened for editing, so nothing was undone")
_HELD_BACK = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "this could not be saved to {layer} and has been left on the undo list, still showing on the"
    " map. Clear whatever is holding the file and undo again.")
_UNDO_SAVING = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "{layer} is still being saved, so nothing was undone and this has been left on the undo list. Undo"
    " again once the save is done.")
_REDO_SAVING = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "{layer} is still being saved, so nothing was redone and this has been left on the redo list. Redo"
    " again once the save is done.")
_GONE = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "FiberQ cannot tell which feature in {layer} it recorded, so nothing was removed: it is gone or was"
    " changed outside FiberQ, a save of it failed, another feature holds its FiberQ ID, FiberQ saved its"
    " layer to a GeoPackage, or the project was opened again")
_CUT = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "Cut infrastructure has cut the feature FiberQ recorded in {layer} in two since, so nothing was removed:"
    " take the cut back with QGIS's Undo before you save, or delete both parts yourself")
_RENUMBERED = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "FiberQ cannot tell which feature in {layer} it recorded, so nothing was removed: a save since then deleted,"
    " added or changed features in that layer, which can give its features new numbers")
_FIELDS_GONE = QT_TRANSLATE_NOOP(
    'FiberQUndo',
    "{layer} no longer has the column(s) {columns}, so what was restored is missing those values")
_GEOMETRY_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQUndo', "the layer would not take the earlier shape of this feature")
_ATTRIBUTES_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQUndo', "{count} of this feature's earlier values were refused by the layer")

#: How long, in milliseconds, FiberQUndoManager._ended waits before it looks
#: again at a buffered save that still saves the layers' changes.
_STILL_SAVING_MS = 50

#: A cut of a feature on a layer with no ``fiberq_uuid`` column, as an
#: operation notes it (``UndoOp.cuts``, FiberQUndoManager.cut): the feature's
#: fid and its shape before the cut as WKB; the temporary fid the Cut's edit
#: command gave the part it added, and that command on the layer's undo stack
#: (:func:`_top_command`; :data:`_DROPPED` once the stack dropped it), both
#: None in an automatic transaction group, where the part has its saved fid at
#: once; and whether a save of the layer stored the cut
#: (FiberQUndoManager._cut_saved).
_NoIdCut = namedtuple("_NoIdCut", "fid wkb added command saved")

#: The command a :class:`_NoIdCut` keeps once the layer's undo stack dropped
#: the Cut's edit command (FiberQUndoManager._stack_moved): no command has
#: address 0, so a command QGIS makes later at the address the dropped one had,
#: with the same text, is not taken for it (:func:`_command_state`).
_DROPPED = (0, "")


# =============================================================================
# Operation Types
# =============================================================================

class OpType(Enum):
    """Types of undoable operations."""
    ADD = "add"          # Feature was added — undo = delete it
    DELETE = "delete"    # Feature was deleted — undo = re-add it
    MODIFY = "modify"   # Feature was modified — undo = restore old state


# =============================================================================
# Undo Operation Record
# =============================================================================

class UndoOp:
    """
    A single undoable operation.

    Stores enough information to reverse or replay the operation.
    Geometries are stored as WKT strings to avoid holding references
    to QGIS objects that may become invalid.
    """

    __slots__ = (
        'op_type', 'layer_id', 'layer_name', 'feature_id', 'layer_token',
        'geometry_wkt', 'attributes', 'old_geometry_wkt', 'old_attributes',
        'timestamp', 'description', 'earlier', 'readds', 'cuts', 'renumbered'
    )

    def __init__(self, op_type, layer_id, layer_name, feature_id,
                 geometry_wkt=None, attributes=None,
                 old_geometry_wkt=None, old_attributes=None,
                 description='', layer_token=None):
        self.op_type = op_type
        self.layer_id = layer_id
        self.layer_name = layer_name
        self.feature_id = feature_id
        self.layer_token = layer_token
        self.geometry_wkt = geometry_wkt          # current/new geometry
        self.attributes = attributes              # current/new attributes dict
        self.old_geometry_wkt = old_geometry_wkt  # previous geometry (MODIFY only)
        self.old_attributes = old_attributes      # previous attributes (MODIFY only)
        self.timestamp = time.time()
        self.description = description
        # The places FiberQ's own operations moved the feature from, oldest
        # first, as (layer id, layer name, fid, token): Change element type's
        # sources and the places FiberQ Undo's and Redo's re-adds replaced. The
        # feature at one of them is the one this operation is about again when
        # the user takes the moves after it back (a QGIS Undo of the move's
        # delete, of the re-add, a discard). (layer_id, layer_name, feature_id,
        # layer_token) is the place the feature was moved to last, or recorded
        # at. A fid of None names nothing: no feature was found for it, or it
        # was a temporary fid its layer's save gave no saved fid: the add was
        # gone, held another ID, or shared its ID with another feature of that
        # save, or the save was one of a buffered transaction group that the
        # data source refused (_ended, _settle); or FiberQ moved its layer
        # into a GeoPackage, and its fids did not show that the move kept them
        # or the layer did not hold the fid at the move
        # (moved_into_geopackage). The token is None for a place recorded in a
        # GeoPackage layer, an SQLite file or a SpatiaLite layer, and for one
        # recorded under the mark a layer carried when FiberQ moved it into a
        # GeoPackage since, its fids showing that the move kept them
        # (moved_into_geopackage); for a place recorded in a layer of any
        # other data source it marks that layer object (_token), and the place
        # names nothing in another layer with that id, such as the same layer
        # read again with the project.
        self.earlier = []
        # The places of FiberQ Redo's re-adds of an added feature, appended
        # while each waits in its session under a temporary fid; _resolve
        # never cuts them back. Read only so that FiberQ Redo does not vouch
        # for a re-add beside an earlier one still waiting there with the ID
        # (_waits_holding); they never name a feature to remove. FiberQ's
        # move of the layer into a GeoPackage changes them as it changes the
        # other places (moved_into_geopackage).
        self.readds = []
        # The cuts Cut infrastructure has made of the feature since, one per
        # cut, as (layer id, the FiberQ ID of the part it added, the shape):
        # FiberQUndoManager.cut. The ID is None when the layer has no such
        # column, and the shape is then a _NoIdCut, None otherwise. While a
        # feature of that layer holds that ID, or, for a new part with none,
        # while the cut stands as _cut_off reads the _NoIdCut, FiberQ Undo and
        # Redo refuse the operation with the Cut's own message. Kept on the
        # operation itself, so the note lasts as long as the operation does,
        # also when the project is read again.
        self.cuts = []
        # True while the place the feature was put last names nothing because
        # a save may have given the features of its layer other fids, and the
        # place named the feature by its fid alone (FiberQUndoManager._fids_lost):
        # FiberQ Undo and Redo then refuse the operation with a message of its
        # own. A place with a fid given to the operation clears it (_set_places).
        self.renumbered = False

    def __repr__(self):
        return (f"UndoOp({self.op_type.value}, {self.layer_name}, "
                f"fid={self.feature_id}, '{self.description}')")


# =============================================================================
# Helper: snapshot a feature
# =============================================================================

def _snapshot_feature(feature):
    """
    Take a serializable snapshot of a QgsFeature.

    Returns:
        Tuple of (geometry_wkt, attributes_dict)
    """
    geom = feature.geometry()
    geom_wkt = geom.asWkt() if geom and not geom.isEmpty() else None

    attrs = {}
    for i, field in enumerate(feature.fields()):
        val = feature.attribute(i)
        # QVariant NULL → None
        if val is None or (hasattr(val, 'isNull') and val.isNull()):
            attrs[field.name()] = None
        else:
            attrs[field.name()] = val

    return geom_wkt, attrs


def _make_description(op_type, layer_name, feature):
    """Build a human-readable description for the message bar."""
    # Try to find a useful identifier from common FiberQ fields
    id_fields = ['broj_okna', 'naziv', 'oznaka', 'name', 'tip']
    label = ''
    for field_name in id_fields:
        try:
            val = feature.attribute(field_name)
            if val and str(val).strip():
                label = str(val).strip()
                break
        except Exception as e:
            logger.debug(f"Could not read field {field_name} for undo label: {e}")
            continue

    type_word = {
        OpType.ADD: 'Added',
        OpType.DELETE: 'Deleted',
        OpType.MODIFY: 'Modified',
    }.get(op_type, 'Changed')

    if label:
        return f"{type_word} {label} ({layer_name})"
    else:
        return f"{type_word} feature in {layer_name}"


# =============================================================================
# FiberQ Undo Manager
# =============================================================================

class FiberQUndoManager:
    """
    Independent undo/redo system for FiberQ operations.

    Maintains its own undo and redo stacks (max 50 entries each).
    All recording methods are safe to call — they silently handle errors
    so they never break the tool that's calling them.
    """

    MAX_STACK = 50

    def __init__(self, iface):
        self.iface = iface
        self._undo_stack = deque(maxlen=self.MAX_STACK)
        self._redo_stack = deque(maxlen=self.MAX_STACK)
        #: Layers whose commit THIS manager asked for and did not get. A refused
        #: commit leaves the layer editable, and `_ensure_editable` used to read
        #: that as "somebody else owns this session, do not commit" -- so after
        #: one failure no later undo in the session ever committed again.
        #: Measured on 3.44.15: undo 1 refused by a DELETE trigger; the trigger
        #: then dropped so the provider would accept it; undo 2 reported success
        #: and never attempted a commit, and both rows were still on disk.
        self._unsaved = set()
        #: layer id -> (layer, slot) connected to the layer's
        #: committedFeaturesAdded while an operation names a feature of it by a
        #: temporary fid, an add still waiting in an edit session: the commit
        #: says the fid it was saved under (_committed). Only those layers.
        self._watched = {}
        #: layer id -> (layer, slot, places) for a commit of a buffered
        #: transaction group that has saved the layer's adds and may still fail:
        #: ``places`` maps (place, ID) to the place the commit gave it, and
        #: ``slot`` is connected to the layer's afterCommitChanges, which QGIS
        #: emits inside the commit call when the save goes through (_confirmed).
        #: A wait still there with that slot at the first turn of the event loop
        #: after the call returned belongs to a save QGIS refused, and is
        #: decided the same way (_ended), which looks again a moment later while
        #: the call still saves the layers' changes (_still_saving), when FiberQ
        #: Undo and Redo leave it open too (_saving), and ends a wait whose
        #: layer was deleted. In a script that goes on before the event loop
        #: runs, a wait is ended by the layer's next commit that adds features
        #: to it, a FiberQ Undo or Redo once the call returned, and the layer
        #: let go (_unwatch: clear(), detach()) (_settle).
        self._pending = {}
        #: layer id -> (layer, rule, connections) for a layer whose save can
        #: give its features other fids (:func:`_renumbering` gives ``rule``)
        #: while an operation names a feature of it by its fid alone
        #: (:func:`_by_fid_alone`): ``connections`` lists the (signal name,
        #: slot) pairs connected to :meth:`_fids_saved`. Kept to those layers by
        #: :meth:`_watch_fids`.
        self._fid_watch = {}
        #: layer id -> True for a GeoJSON file in :attr:`_fid_watch` whose
        #: saved features had the fids 0, 1, 2 and so on when it was connected
        #: or at the end of its last save (:meth:`_fids_numbered`), as the next
        #: save that deletes features, or changes an attribute or a geometry,
        #: reads them (:meth:`_fids_saved`).
        self._fid_order = {}
        #: layer id -> the lowest fid a save deleted from a shapefile in
        #: :attr:`_fid_watch` that QGIS has not packed yet (:func:`pack_pending`):
        #: the places at that fid or above name nothing once it has
        #: (:meth:`_fids_packed`, :meth:`_settle_packs`).
        self._pack_low = {}

    # -----------------------------------------------------------------
    # Recording operations
    # -----------------------------------------------------------------

    def record_add(self, layer, feature):
        """
        Record that a feature was added to a layer.

        Call this AFTER layer.addFeature() + layer.commitChanges().
        The feature must have a valid id() at this point.

        Args:
            layer:   QgsVectorLayer the feature was added to
            feature: QgsFeature that was added
        """
        try:
            geom_wkt, attrs = _snapshot_feature(feature)
            fid = feature.id()

            # WP5-FU-11. The callers save with utils.errors.commit_and_take_ids
            # (add_and_save does), so a saved feature carries its saved fid. A
            # negative id is either an add still in an open edit session --
            # Lay cable and the Objects tool leave theirs in the user's session
            # -- where that id names it, or one whose saved fid the commit did
            # not give, which is looked up by its fiberq_uuid. Only a layer
            # without identities falls back to the shape, as before.
            if fid < 0 and not _still_buffered(layer, fid):
                fid = _fid_of_uuid(layer, attrs)
                if fid is None:
                    fid = self._find_committed_fid(layer, geom_wkt)

            op = UndoOp(
                op_type=OpType.ADD,
                layer_id=layer.id(),
                layer_name=layer.name(),
                feature_id=fid,
                geometry_wkt=geom_wkt,
                attributes=attrs,
                description=_make_description(OpType.ADD, layer.name(), feature),
                layer_token=_token(layer)
            )
            self._undo_stack.append(op)
            self._redo_stack.clear()
            # An add waiting in the session is named by its temporary fid until
            # the commit of its layer says the saved one.
            if fid is not None and fid < 0:
                self._watch(layer)
            self._prune()
            logger.debug(f"Undo recorded: {op}")
        except Exception as e:
            logger.debug(f"Error recording add for undo: {e}")

    def record_delete(self, layer, feature):
        """
        Record that a feature is about to be deleted from a layer.

        Call this BEFORE layer.deleteFeature().

        Args:
            layer:   QgsVectorLayer the feature will be deleted from
            feature: QgsFeature that will be deleted
        """
        try:
            geom_wkt, attrs = _snapshot_feature(feature)
            op = UndoOp(
                op_type=OpType.DELETE,
                layer_id=layer.id(),
                layer_name=layer.name(),
                feature_id=feature.id(),
                geometry_wkt=geom_wkt,
                attributes=attrs,
                description=_make_description(OpType.DELETE, layer.name(), feature),
                layer_token=_token(layer)
            )
            self._undo_stack.append(op)
            self._redo_stack.clear()
            self._prune()
            logger.debug(f"Undo recorded: {op}")
        except Exception as e:
            logger.debug(f"Error recording delete for undo: {e}")

    def record_modify(self, layer, feature, old_feature):
        """
        Record that a feature was modified.

        Call this AFTER the modification and commitChanges.

        Args:
            layer:       QgsVectorLayer
            feature:     QgsFeature with new state
            old_feature: QgsFeature with previous state
        """
        try:
            geom_wkt, attrs = _snapshot_feature(feature)
            old_geom_wkt, old_attrs = _snapshot_feature(old_feature)
            op = UndoOp(
                op_type=OpType.MODIFY,
                layer_id=layer.id(),
                layer_name=layer.name(),
                feature_id=feature.id(),
                geometry_wkt=geom_wkt,
                attributes=attrs,
                old_geometry_wkt=old_geom_wkt,
                old_attributes=old_attrs,
                description=_make_description(OpType.MODIFY, layer.name(), feature),
                layer_token=_token(layer)
            )
            self._undo_stack.append(op)
            self._redo_stack.clear()
            if feature.id() < 0:
                self._watch(layer)
            self._prune()
            logger.debug(f"Undo recorded: {op}")
        except Exception as e:
            logger.debug(f"Error recording modify for undo: {e}")

    # -----------------------------------------------------------------
    # Undo / Redo
    # -----------------------------------------------------------------

    def undo(self):
        """
        Undo the last FiberQ operation.

        Returns:
            True if the undo was successful, False otherwise.
        """
        # A buffered group's save that has not gone through by now never will,
        # unless it still holds the group's transaction or an add of the wait:
        # then the save decides. (Pressed in an event loop that code runs at a
        # layer's afterCommitChanges inside the commit call, after the
        # transaction, this ends the wait of a save that went through too.)
        saving = self._saving()
        if saving is None:
            self._settle_all()
        self._settle_packs()
        if not self._undo_stack:
            self.iface.messageBar().pushInfo("FiberQ Undo", "Nothing to undo.")
            return False
        if saving is not None:
            self.iface.messageBar().pushWarning(
                "FiberQ Undo",
                safe_format(QCoreApplication.translate('FiberQUndo', _UNDO_SAVING), _UNDO_SAVING, layer=saving))
            return False

        op = self._undo_stack.pop()
        layer = QgsProject.instance().mapLayer(op.layer_id)

        if not layer or not isinstance(layer, QgsVectorLayer):
            self.iface.messageBar().pushWarning(
                "FiberQ Undo",
                f"Cannot undo — layer '{op.layer_name}' no longer exists."
            )
            self._prune()
            return False

        success = False
        refused = False
        cut = False

        # absorb=True because this is reached from a Qt slot: an exception
        # leaving here is QGIS's "unhandled Python error" dialog.
        with OperationErrors(QCoreApplication.translate('FiberQUndo', _UNDO_TITLE),
                             self.iface, absorb=True) as errors:
            if op.op_type == OpType.ADD:
                # Undo add = delete the feature, unless Cut infrastructure has
                # cut it in two since and the part it added is there (cut).
                cut = _cut_off(op)
                target = None if cut else _resolve(op)
                refused = target is None
                if target is not None:
                    layer = target[0]
                    success = self._delete_feature(layer, target[1], errors)

            elif op.op_type == OpType.DELETE:
                # Undo delete = re-add the feature
                new_fid = self._add_feature(layer, op.geometry_wkt, op.attributes, errors,
                                            old_fid=op.feature_id)
                if new_fid is not None:
                    # The op, and any other that named the feature, name the
                    # feature put back, for redo.
                    self._replaced(op, layer, new_fid)
                    success = True

            elif op.op_type == OpType.MODIFY:
                # Undo modify = restore old geometry/attributes
                cut = _cut_off(op)
                target = None if cut else _resolve(op)
                refused = target is None
                if target is not None:
                    layer = target[0]
                    success = self._restore_feature(
                        layer, target[1],
                        op.old_geometry_wkt, op.old_attributes, errors
                    )

        if success:
            # Hoisted out of the three arms, which pushed the identical text.
            self.iface.messageBar().pushInfo(
                "FiberQ Undo", f"Undone: {op.description}"
            )
            self._redo_stack.append(op)
            layer.triggerRepaint()
        elif refused:
            self._refuse(op, layer, self._undo_stack, text=_refusal(op, cut))
        else:
            self._stack_back(op, layer, errors)
        self._rescan()
        self._prune()

        return success

    def _stack_back(self, op, layer, errors):
        """Decide what happens to an operation whose undo did not go through.

        It used to be dropped from BOTH stacks with nothing said: ``op`` was
        popped before the write, ``success`` stayed False, and the only message
        bar push sat inside the success branch. Measured -- remove the feature
        behind the top entry outside FiberQ, press undo, and ``undo()`` answers
        False with an empty message bar and the entry gone. Press undo again
        expecting that same operation and you undo the one BEFORE it instead.
        Two presses, one visible effect, no explanation.

        ``isModified()`` is the discriminator, and it is measured: True after a
        refused commit, because the edit is still buffered and a retry has
        something to save; False when the target feature was simply not there.
        So a recoverable operation goes back on the undo stack and says so, and
        a hopeless one is still dropped rather than blocking the stack forever.
        An operation whose feature FiberQ cannot name goes to :meth:`_refuse`
        instead: nothing is held back by the file there.
        """
        try:
            recoverable = layer.isModified()
        except (AttributeError, RuntimeError):
            recoverable = False
        if not recoverable:
            return
        self._undo_stack.append(op)
        self.iface.messageBar().pushWarning(
            "FiberQ Undo",
            safe_format(QCoreApplication.translate('FiberQUndo', _HELD_BACK), _HELD_BACK,
                        layer=layer.name()))

    def _refuse(self, op, layer, stack, text=_GONE):
        """Say why FiberQ leaves the feature ``op`` is about alone, and decide whether ``op`` stays on ``stack``.

        ``text`` is what the message says (:func:`_refusal` picks it).
        :data:`_GONE`: FiberQ cannot name the feature. No place FiberQ
        recorded for it holds it with the recorded FiberQ ID, or, where the
        place names it by its fid alone, the place names no fid or the layer
        has no feature there: the user
        deleted it, or changed it, outside FiberQ; Split route or the merge of
        routes replaced it; QGIS dropped it at a save of a buffered transaction
        group the data source refused, or, in a script that went on before the
        event loop ran, reported it dropped while a second layer of the same
        table kept it in the file; the save that gave it a fid also saved
        another feature holding the ID, so FiberQ cannot tell which one it
        added; FiberQ saved its layer to a GeoPackage, and its fids did not show
        that the move kept them, or the layer did not hold its fid at the move
        (moved_into_geopackage); or its layer was read again with the project
        while the places recorded in it were held to the layer object FiberQ
        recorded them in (a memory layer, PostGIS, also one QGIS's Make
        Permanent moved into a GeoPackage since: _same_layer). The message names
        these causes. Nothing is removed or changed on a guess (_resolve).
        :data:`_RENUMBERED`: the place named the feature by its fid alone, and
        a save of its layer since may have given the feature another fid
        (FiberQUndoManager._fids_lost): the message says that a save that
        deleted, added or changed features in the layer can give its features
        new numbers.
        :data:`_CUT`: Cut infrastructure has cut the feature in two since, and
        the part it added is still there (_cut_off): the feature at the place
        is only the longer part of what FiberQ recorded. The message says to
        take the cut back with QGIS's Undo, or to delete both parts. Either
        way the operation goes back on ``stack`` while a layer of its places
        holds unsaved edits, which the user may still take back with QGIS's
        Undo or a discard, so that the next press tries again; otherwise it is
        dropped, since nothing left to take back can bring the feature back.
        """
        self.iface.messageBar().pushWarning(
            "FiberQ Undo",
            safe_format(QCoreApplication.translate('FiberQUndo', text), text, layer=layer.name()))
        project = QgsProject.instance()
        for layer_id, _name, _fid, _token in _places(op):
            other = project.mapLayer(layer_id)
            try:
                if other is not None and other.isModified():
                    stack.append(op)
                    return
            except (AttributeError, RuntimeError) as exc:
                logger.warning("could not read whether %s holds unsaved edits: %s", layer_id, exc)

    def redo(self):
        """
        Redo the last undone FiberQ operation.

        Returns:
            True if the redo was successful, False otherwise.
        """
        saving = self._saving()
        if saving is None:
            self._settle_all()
        self._settle_packs()
        if not self._redo_stack:
            self.iface.messageBar().pushInfo("FiberQ Undo", "Nothing to redo.")
            return False
        if saving is not None:
            self.iface.messageBar().pushWarning(
                "FiberQ Undo",
                safe_format(QCoreApplication.translate('FiberQUndo', _REDO_SAVING), _REDO_SAVING, layer=saving))
            return False

        op = self._redo_stack.pop()
        layer = QgsProject.instance().mapLayer(op.layer_id)

        if not layer or not isinstance(layer, QgsVectorLayer):
            self.iface.messageBar().pushWarning(
                "FiberQ Undo",
                f"Cannot redo — layer '{op.layer_name}' no longer exists."
            )
            self._prune()
            return False

        success = False
        refused = False
        cut = False

        with OperationErrors(QCoreApplication.translate('FiberQUndo', _UNDO_TITLE),
                             self.iface, absorb=True) as errors:
            if op.op_type == OpType.ADD:
                # Redo add = re-add the feature. When the add it starts from, or
                # an earlier re-add of it, still waits in its session holding the
                # ID, as after QGIS's Undo took FiberQ Undo's delete of it back,
                # FiberQ does not vouch for the re-add against it (_add_feature).
                new_fid = self._add_feature(layer, op.geometry_wkt, op.attributes, errors,
                                            old_fid=op.feature_id, vouch=not _waits_holding(op, layer))
                if new_fid is not None:
                    self._replaced(op, layer, new_fid)
                    success = True

            elif op.op_type == OpType.DELETE:
                # Redo delete = delete the feature again
                cut = _cut_off(op)
                target = None if cut else _resolve(op)
                refused = target is None
                if target is not None:
                    layer = target[0]
                    success = self._delete_feature(layer, target[1], errors)

            elif op.op_type == OpType.MODIFY:
                # Redo modify = apply the new state again
                cut = _cut_off(op)
                target = None if cut else _resolve(op)
                refused = target is None
                if target is not None:
                    layer = target[0]
                    success = self._restore_feature(
                        layer, target[1],
                        op.geometry_wkt, op.attributes, errors
                    )

        if success:
            self.iface.messageBar().pushInfo(
                "FiberQ Undo", f"Redone: {op.description}"
            )
            self._undo_stack.append(op)
            layer.triggerRepaint()
        elif refused:
            self._refuse(op, layer, self._redo_stack, text=_refusal(op, cut))
        else:
            # Same reasoning as undo's, onto the stack this came off.
            try:
                recoverable = layer.isModified()
            except (AttributeError, RuntimeError):
                recoverable = False
            if recoverable:
                self._redo_stack.append(op)
                self.iface.messageBar().pushWarning(
                    "FiberQ Undo",
                    safe_format(QCoreApplication.translate('FiberQUndo', _HELD_BACK), _HELD_BACK,
                                layer=layer.name()))
        self._rescan()
        self._prune()

        return success

    # -----------------------------------------------------------------
    # Stack state queries
    # -----------------------------------------------------------------

    def can_undo(self):
        """Return True if there are operations to undo."""
        return len(self._undo_stack) > 0

    def can_redo(self):
        """Return True if there are operations to redo."""
        return len(self._redo_stack) > 0

    def undo_description(self):
        """Get the description of the next undo operation, or empty string."""
        if self._undo_stack:
            return self._undo_stack[-1].description
        return ''

    def redo_description(self):
        """Get the description of the next redo operation, or empty string."""
        if self._redo_stack:
            return self._redo_stack[-1].description
        return ''

    def clear(self):
        """Clear both undo and redo stacks.

        ``_unsaved`` goes with them: it records which layers THIS manager left
        with a refused commit, and that is only meaningful while the operations
        it belongs to are still on a stack.
        """
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._unsaved.clear()
        self.detach()
        logger.debug("Undo stacks cleared")

    def detach(self):
        """Disconnect every layer signal this manager connected. Safe to call twice.

        A buffered group's save still waiting for its end has failed by now:
        letting its layer go ends the wait (_unwatch).
        """
        for layer_id in list(self._watched):
            self._unwatch(layer_id)
        for layer_id in list(self._fid_watch):
            self._unwatch_fids(layer_id)

    # -----------------------------------------------------------------
    # Following FiberQ's own features (by fid, never by a copied ID)
    # -----------------------------------------------------------------

    def follow(self, source_layer_id, source_fid, target_layer, target_fid, uuid=None):
        """FiberQ moved the feature ``source_fid`` of ``source_layer_id`` to ``target_fid`` of ``target_layer``.

        Change element type calls it once the copy is added and the source
        deleted in its edit buffer, before the source's save, which in a
        shapefile, a GeoJSON or a CSV file gives up every place it may give
        another fid, the source's among them (:meth:`_fids_saved`). Every
        operation that names the source, and carries ``uuid`` when one is
        given, names the copy from then on; the source stays among its earlier
        places, for a user who takes the move back (_resolve). A place the
        operation had after the source is dropped: the user took the moves
        that made it back, since the source was there to be moved again. A
        place recorded in another layer under the source's layer id, as before
        a memory layer was read again with the project, is not the source
        (:func:`_same_layer`).
        """
        try:
            self._settle_packs()
            source = (str(source_layer_id), int(source_fid))
            source_layer = QgsProject.instance().mapLayer(str(source_layer_id))
            target = (target_layer.id(), target_layer.name(), int(target_fid), _token(target_layer))
            for op in self._ops():
                if uuid and _uuid_of(op) not in (None, str(uuid)):
                    continue
                places = _places(op)
                for i, (layer_id, _name, fid, token) in enumerate(places):
                    here = fid is not None and (str(layer_id), int(fid)) == source
                    if here and _same_layer(source_layer, token):
                        _set_places(op, places[:i + 1] + [target])
                        break
            if int(target_fid) < 0:
                self._watch(target_layer)
            self._prune()
        except Exception as e:
            logger.warning(f"FiberQ Undo could not follow a moved element to {source_layer_id}: {e}")

    def cut(self, layer_id, fid, new_uuid, before=None, added=None):
        """Cut infrastructure cut the feature ``fid`` of the layer ``layer_id`` in two; its new part holds ``new_uuid``.

        The Cut calls it once its edit command is done. The feature keeps its
        fid and its FiberQ ID on the longer part, and the other part is a new
        feature holding ``new_uuid`` (None on a layer with no ``fiberq_uuid``
        column). ``before`` is the feature's shape as the Cut read it before
        its edit command, and ``added`` the fid that command gave the new part.
        Every operation on either stack with a place that names the feature,
        and that recorded the feature's FiberQ ID or none, notes the cut on
        itself (``UndoOp.cuts``), never in a record of its own here, so the
        note lasts as long as the operation, also when the project is read
        again. FiberQ Undo and Redo then refuse the operation with the Cut's
        own message while a feature of that layer holds ``new_uuid``, or, for a
        new part with no ID, while the cut stands, and remove nothing by that
        ID (:func:`_cut_off`). Such a note keeps ``before``, and, where
        ``added`` is a temporary fid, that fid and the Cut's edit command, the
        one on top of the layer's undo stack now; the layer is watched, so
        that its saves mark the note saved (:meth:`_cut_saved`). A place
        recorded in another layer under the same layer id is not the feature
        (:func:`_same_layer`).
        """
        try:
            layer = QgsProject.instance().mapLayer(str(layer_id))
            if not isinstance(layer, QgsVectorLayer):
                return
            here = (layer.id(), int(fid))
            index = layer.fields().indexOf(FIBERQ_UUID_FIELD)
            feature = layer.getFeature(int(fid))
            uuid = feature.attribute(index) if feature.isValid() and 0 <= index < feature.attributeCount() else None
            uuid = None if is_blank(uuid) else str(uuid)
            new_uuid = None if is_blank(new_uuid) else str(new_uuid)
            shape = None
            if new_uuid is None and before is not None and not before.isNull():
                temporary = int(added) if added is not None and int(added) < 0 else None
                command = _top_command(layer) if temporary is not None else None
                shape = _NoIdCut(int(fid), bytes(before.asWkb()), temporary if command else None, command, False)
            note = (layer.id(), new_uuid, shape)
            noted = False
            for op in self._ops():
                if uuid is not None and _uuid_of(op) not in (None, uuid):
                    continue
                for place_layer_id, _name, place_fid, token in _places(op):
                    named = place_fid is not None and (str(place_layer_id), int(place_fid)) == here
                    if named and _same_layer(layer, token):
                        op.cuts.append(note)
                        noted = True
                        break
            if noted and shape is not None and shape.command is not None:
                self._watch(layer)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not note a cut in {layer_id}: {e}")

    def relinked(self, link_layer_id, row_uuid, link):
        """Cut infrastructure moved the slack loop or fibre break holding ``row_uuid`` in the layer
        ``link_layer_id`` to a part of a cut cable: ``link`` is its cable reference now, ``{column: value}``.

        The Cut's pass after the save calls it for each row it moves
        (:func:`fiberq.core.cut_links.move_links`). Every operation on either
        stack that recorded that FiberQ ID for a feature of that layer takes
        the new values, in the attributes it puts back and in the attributes
        it puts back on Undo, wherever it recorded the column: FiberQ Redo of
        the row's add then names the part the row lies on, not the cable it
        was cut from. A row that is not in the layer when the cut is saved,
        such as one deleted and waiting on the stack to be put back, is not
        moved, and keeps the reference it was recorded with.
        """
        try:
            if is_blank(row_uuid) or not link:
                return
            value = str(row_uuid)
            for op in self._ops():
                if _uuid_of(op) != value or str(op.layer_id) != str(link_layer_id):
                    continue
                for recorded in (op.attributes, op.old_attributes):
                    if not isinstance(recorded, dict):
                        continue
                    for column, new in link.items():
                        if column in recorded:
                            recorded[column] = new
        except Exception as e:
            logger.warning(f"FiberQ Undo could not follow a slack loop or fibre break moved to a part of a cut "
                           f"cable in {link_layer_id}: {e}")

    def mark_of(self, layer):
        """The mark ``layer`` carries for the places recorded in it (:func:`_token`), or None. It gives none.

        Read by FiberQ's own move of a layer into a GeoPackage before the move
        (:meth:`moved_into_geopackage`).
        """
        try:
            return layer.property(_LAYER_MARK) or None
        except (AttributeError, RuntimeError) as e:
            logger.warning(f"FiberQ Undo could not read the mark of a layer: {e}")
            return None

    def names(self, layer_id):
        """True when an operation on either stack names the layer ``layer_id``: a place, an earlier place or a re-add.

        FiberQ's own move of a layer into a GeoPackage reads the layer's fids,
        and tells :meth:`moved_into_geopackage`, only for such a layer
        (``ExportManager._repoint``): no other layer holds a place to keep or
        let go. True when the stacks cannot be read, so that the move reads the
        fids then, as it did for every layer before.
        """
        try:
            return any(place[0] == layer_id for op in self._ops() for place in _places(op) + list(op.readds))
        except Exception as e:
            logger.warning(f"FiberQ Undo could not read whether it names layer {layer_id}: {e}")
            return True

    def moved_into_geopackage(self, layer_id, mark, kept, held=None):
        """FiberQ moved the layer ``layer_id``, which carried ``mark`` (:meth:`mark_of`), into a GeoPackage.

        Save all layers to GeoPackage and auto-save call it once the move took
        (``ExportManager._repoint``), with the layer reading the file under the
        same id, for a layer an operation names (:meth:`names`). ``kept`` says
        whether the fids show that the move kept them: a GeoPackage layer read
        the layer, or the memory, OGR or SpatiaLite provider did and its fids
        ran from 1 without a gap; each feature held its own fid, or none, in a
        column named fid other than the layer's key, where there is one; and the
        layer reads the same fids after the move. QGIS's writer numbers the
        features from 1 in the order the layer hands them out, which those three
        providers do by fid (measured on 3.22, 3.40, 4.2 and 4.4), except an OGR
        file whose features carry ids of their own in another order, such as a
        GeoJSON file written elsewhere, which hands them out in its own order
        until QGIS saves an edit to it (measured on 4.4), and takes a column
        named fid, as a GeoPackage table's key usually is, for the fids, so
        after a gap, from a shapefile, whose fids start at 0, and from a column
        named fid that holds other fids, the features get other fids, while a
        GeoPackage layer's features keep theirs, a gap included, where its key
        column is named fid; a table keyed by a column of another name has its
        features numbered from 1 too (measured on 3.22, 3.40, 4.2 and 4.4).
        ``held`` holds the fids the layer held at the move (None: any fid).
        Where ``kept`` is true, every place recorded under that id with
        ``mark``, or with none, at a fid in ``held`` lasts from then on (token
        None), as a place recorded in a GeoPackage layer does: the layer read
        again with the project names the features by the fids the GeoPackage
        gave them. Every other such place, and each such re-add place of an
        operation, names nothing from then on (fid None), and FiberQ Undo
        refuses it, in the session and after the project is read again
        (_resolve): so does a place whose feature was deleted before the move or
        hidden by a filter, which the writer leaves out, since the GeoPackage
        hands a fid above its highest out to the next feature saved there. A
        place with another mark keeps it, such as one recorded before a memory
        layer was read again with the project, whose fids the layer has handed
        out again since. The layers no place names by a temporary fid any more
        are let go (_prune).
        """
        try:
            def moved(place):
                if place[0] != layer_id or place[3] not in (None, mark):
                    return place
                if kept and (held is None or place[2] in held):
                    return place[:3] + (None,)
                return place[:2] + (None,) + place[3:]
            for op in self._ops():
                _set_places(op, [moved(place) for place in _places(op)])
                op.readds = [moved(place) for place in op.readds]
        except Exception as e:
            logger.warning(f"FiberQ Undo could not keep the places of layer {layer_id} moved into a GeoPackage: {e}")
        self._prune()

    def _replaced(self, op, layer, fid):
        """FiberQ put the feature ``op`` is about back as ``fid`` of ``layer`` (its re-add, for Undo or Redo).

        ``op``, and every other operation that named the feature where it was,
        with the same FiberQ ID, name the feature put back. The places they had
        stay among their earlier places, oldest first, as Change element type's
        sources do (:meth:`follow`): when the user takes the re-add, and the
        delete before it, back with QGIS's Undo, the feature back at one of them
        is the one they are about (_resolve). FiberQ Redo's re-add of an added
        feature that waits in its session is also kept among ``op``'s re-adds,
        which only stop a later FiberQ Redo from vouching beside it
        (_waits_holding). A place with no fid names nothing: when ``op``'s
        place has none, no other operation is taken to name the feature.
        """
        old = (op.layer_id, op.feature_id, op.layer_token)
        uuid = _uuid_of(op)
        new = (layer.id(), layer.name(), fid, _token(layer))
        for other in [op] + [o for o in self._ops() if o is not op]:
            here = (other.layer_id, other.feature_id, other.layer_token) == old
            named = old[1] is not None and here and _uuid_of(other) == uuid
            if other is op or named:
                _set_places(other, _places(other) + [new])
        if fid is not None and fid < 0:
            if op.op_type == OpType.ADD:
                op.readds.append(new)
            self._watch(layer)

    def _ops(self):
        """Every operation on both stacks."""
        return list(self._undo_stack) + list(self._redo_stack)

    def _watch(self, layer):
        """Connect ``layer``'s committedFeaturesAdded to :meth:`_committed`, its committedGeometriesChanges to
        :meth:`_cut_saved` and its undo stack's indexChanged to :meth:`_stack_moved`, once.

        A project read again (opened anew, or Project > Revert) gives its layers
        the ids the closed project's layers had, and the undo stacks outlive it:
        an entry whose layer was deleted since, or is another layer object than
        ``layer``, is let go and ``layer`` is connected in its place.
        """
        entry = self._watched.get(layer.id())
        if entry is not None:
            if entry[0] is layer and not sip.isdeleted(entry[0]):
                return
            self._unwatch(layer.id())
        slot = functools.partial(self._committed)
        layer.committedFeaturesAdded.connect(slot)
        shapes = functools.partial(self._cut_saved)
        layer.committedGeometriesChanges.connect(shapes)
        moved = functools.partial(self._stack_moved, layer.id())
        layer.undoStack().indexChanged.connect(moved)
        self._watched[layer.id()] = (layer, slot, shapes, moved)

    def _unwatch(self, layer_id):
        """Disconnect what :meth:`_watch` connected to the layer ``layer_id``.

        A save of it still waiting for its end goes first: its layer is let go
        (_settle).
        """
        self._settle(layer_id)
        layer, slot, shapes, moved = self._watched.pop(layer_id)
        if sip.isdeleted(layer):
            return      # a layer deleted since took its connections with it
        try:
            layer.committedFeaturesAdded.disconnect(slot)
            layer.committedGeometriesChanges.disconnect(shapes)
            layer.undoStack().indexChanged.disconnect(moved)
        except (RuntimeError, TypeError) as e:
            logger.warning(f"FiberQ Undo was not connected to the saves or the undo stack of layer {layer_id}: {e}")

    def _prune(self):
        """Disconnect each layer no operation names by a temporary fid any more, and in which no cut that a note
        with no FiberQ ID keeps an edit command of (:class:`_NoIdCut`) waits for its save; then
        :meth:`_watch_fids`."""
        try:
            wanted = {str(layer_id) for op in self._ops() for layer_id, _name, fid, _token in _places(op)
                      if fid is not None and fid < 0}
            wanted |= {str(layer_id) for op in self._ops() for layer_id, _new_uuid, shape in op.cuts
                       if isinstance(shape, _NoIdCut) and shape.command is not None and not shape.saved}
            for layer_id in [key for key in self._watched if key not in wanted]:
                self._unwatch(layer_id)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not leave the saves of a layer: {e}")
        self._watch_fids()

    def _watch_fids(self):
        """Connect the saves of each layer whose save can give its features other fids (:func:`_renumbering`), and
        that an operation names a feature of by its fid alone (:func:`_by_fid_alone`), to :meth:`_fids_saved`;
        let every other layer go.

        Only the signals the layer's rule needs are connected: committedFeaturesRemoved for a file that a save
        that deletes features numbers again, and also committedFeaturesAdded and committedGeometriesChanges for
        a FlatGeobuf file, committedGeometriesChanges, committedAttributeValuesChanges and
        afterCommitChanges (:meth:`_fids_numbered`) for a GeoJSON file, and editingStopped, afterCommitChanges
        and its data provider's dataChanged (:meth:`_fids_packed`) for a shapefile. A layer read again with the
        project, or given another data source, is connected anew.
        """
        try:
            project = QgsProject.instance()
            wanted = {}
            for op in self._ops():
                for layer_id, _name, fid, token in _places(op):
                    if fid is None or layer_id in wanted:
                        continue
                    layer = project.mapLayer(layer_id)
                    rule = _renumbering(layer) if isinstance(layer, QgsVectorLayer) else None
                    if rule is not None and _same_layer(layer, token) and _by_fid_alone(op, layer):
                        wanted[layer_id] = (layer, rule)
            for layer_id, entry in list(self._fid_watch.items()):
                if wanted.get(layer_id) != entry[:2]:
                    self._unwatch_fids(layer_id)
            for layer_id, (layer, rule) in wanted.items():
                if layer_id in self._fid_watch:
                    continue
                names = ("committedFeaturesRemoved",)
                numbered = rule == "deletes" and keeps_file_ids(layer)
                if rule == "saves":
                    names += ("committedFeaturesAdded", "committedGeometriesChanges")
                elif numbered:
                    names += ("committedGeometriesChanges", "committedAttributeValuesChanges")
                connections = []
                for name in names:
                    slot = functools.partial(self._fids_saved, name == "committedFeaturesRemoved")
                    getattr(layer, name).connect(slot)
                    connections.append((name, slot))
                if numbered:
                    slot = functools.partial(self._fids_numbered, layer_id)
                    layer.afterCommitChanges.connect(slot)
                    connections.append(("afterCommitChanges", slot))
                    self._fid_order[layer_id] = _numbered_in_order(layer)
                if rule == "deletes" and packs_on_save(layer):
                    for name, after in (("editingStopped", False), ("afterCommitChanges", True)):
                        slot = functools.partial(self._fids_packed, layer_id, after)
                        getattr(layer, name).connect(slot)
                        connections.append((name, slot))
                    provider = layer.dataProvider()
                    slot = functools.partial(self._fids_packed, layer_id, True)
                    provider.dataChanged.connect(slot)
                    connections.append((provider, slot))
                self._fid_watch[layer_id] = (layer, rule, connections)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not follow the saves of a layer it names features of by fid: {e}")

    def _unwatch_fids(self, layer_id):
        """Disconnect what :meth:`_watch_fids` connected to the layer ``layer_id`` and its data provider."""
        layer, _rule, connections = self._fid_watch.pop(layer_id)
        self._fid_order.pop(layer_id, None)
        self._pack_low.pop(layer_id, None)
        if sip.isdeleted(layer):
            return      # a layer deleted since took its connections with it
        for name, slot in connections:
            try:
                if not isinstance(name, str):
                    if not sip.isdeleted(name):
                        name.dataChanged.disconnect(slot)
                    continue
                getattr(layer, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"FiberQ Undo was not connected to the saves of layer {layer_id}: {e}")

    def _fids_saved(self, removing, layer_id, changes=None):
        """A save of a layer :meth:`_watch_fids` connected: the places that may have lost their feature name nothing.

        ``removing`` is True for committedFeaturesRemoved, whose ``changes``
        are the fids the save deleted. A save that deletes features from a
        shapefile, a GeoJSON file or a CSV file gives the features after the
        first deleted one lower fids, and a GeoJSON file can give a feature
        the save adds a deleted fid (measured on 3.22, 3.40 and 4.4): each
        place named by its fid alone at the lowest of those fids or above
        names nothing from then on, in a shapefile from when QGIS packs the
        file, which a save with Save Layer Edits leaves until editing stops on
        QGIS 3.40 and 4.4 (:meth:`_fids_packed`). The features of a GeoJSON
        file can carry "id" members, which QGIS reads as their fids: such a
        save, and one that changes an attribute or a geometry there, writes
        the file again in the order of the fids, and QGIS reads a feature with
        no "id" member at the fid after the one before it in the file, so it
        can take a lower fid that was another feature's (measured on 3.40 and
        4.4). Unless the saved features had the fids 0, 1, 2 and so on before
        the save (:meth:`_fids_numbered`), every place named by its fid alone
        there names nothing from then on. A FlatGeobuf file is written again
        in the order of its spatial index at a save that adds or deletes
        features or changes a geometry, which QGIS says with any of the three
        signals: every place named by its fid alone there names nothing from
        then on (:meth:`_fids_lost`). A layer that no longer has such a data
        source is left alone.
        """
        try:
            entry = self._fid_watch.get(layer_id)
            if entry is None or sip.isdeleted(entry[0]):
                return
            layer = entry[0]
            rule = _renumbering(layer)
            if rule == "saves":
                self._fids_lost(layer, lambda _fid: True)
            elif rule == "deletes" and removing:
                deleted = {int(fid) for fid in changes or () if int(fid) >= 0}
                in_order = self._fid_order.pop(layer_id, False) if keeps_file_ids(layer) else True
                if deleted and not in_order:
                    self._fids_lost(layer, lambda _fid: True)
                elif deleted and packs_on_save(layer):
                    low = min(deleted)
                    self._pack_low[layer_id] = min(low, self._pack_low.get(layer_id, low))
                elif deleted:
                    low = min(deleted)
                    self._fids_lost(layer, lambda fid: fid >= low)
            elif rule == "deletes" and keeps_file_ids(layer) and not self._fid_order.get(layer_id, False):
                self._fids_lost(layer, lambda _fid: True)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not follow a save of layer {layer_id}: {e}")

    def _fids_packed(self, layer_id, after_commit=False):
        """editingStopped, afterCommitChanges or the data provider's dataChanged of a shapefile
        :meth:`_watch_fids` connected: once QGIS has packed the file, each place named by its fid alone at the
        lowest fid a save deleted (:attr:`_pack_low`) or above names nothing (:meth:`_fids_lost`).

        A save that deletes features from a shapefile packs it, which gives
        the features after the first deleted one lower fids. A save with Save
        Layer Edits, which keeps the layer in edit mode, leaves the deleted
        records in the file (:func:`pack_pending`) until QGIS packs it after
        editingStopped, at a save that stops editing or a roll-back (measured
        on 3.40 and 4.4); a save that stops editing and fails packs it too,
        with neither afterCommitChanges nor editingStopped, and the layer
        stays in edit mode. QGIS 3.22 packs the file inside the save itself,
        after its afterCommitChanges. The data provider emits dataChanged at
        each of these packs, and at none on a layer with a filter (measured on
        3.22, 3.40 and 4.4). So the places go at editingStopped, and at
        afterCommitChanges or dataChanged (``after_commit``) once the file no
        longer holds the deleted records, which :func:`pack_pending` reads
        from the DBF's mark of the record of the lowest fid deleted alone; a
        pack no signal told of is seen by :meth:`_settle_packs`.
        """
        try:
            entry = self._fid_watch.get(layer_id)
            if entry is None or sip.isdeleted(entry[0]):
                self._pack_low.pop(layer_id, None)
                return
            if layer_id not in self._pack_low or (after_commit and pack_pending(entry[0], self._pack_low[layer_id])):
                return
            low = self._pack_low.pop(layer_id)
            self._fids_lost(entry[0], lambda fid: fid >= low)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not follow the pack of layer {layer_id}: {e}")

    def _settle_packs(self):
        """Before FiberQ Undo or Redo reads a place, and before Change element type moves one (:meth:`follow`):
        the places of each shapefile that QGIS has packed since a save deleted features, with no signal
        :meth:`_fids_packed` heard, name nothing from now on, as there."""
        for layer_id in list(self._pack_low):
            self._fids_packed(layer_id, True)

    def _fids_numbered(self, layer_id):
        """afterCommitChanges of a GeoJSON file :meth:`_watch_fids` connected: note whether its saved features have
        the fids 0, 1, 2 and so on now (:func:`_numbered_in_order`), as the next save that deletes features, or
        changes an attribute or a geometry, finds them (:meth:`_fids_saved`).

        Such a save reads the fids of the file again before QGIS emits
        committedGeometriesChanges, committedAttributeValuesChanges or
        committedFeaturesRemoved, which come in that order in a save of the
        layer alone (measured on 4.4), so that save cannot tell what they were
        before it. :meth:`_fids_saved` reads the note at the first two and
        takes it away at the last: a save that fails after its deletes leaves
        none, which counts as fids out of order, and one that fails after it
        changed only attributes or geometries leaves the note, since such a
        save gives no feature of a file whose fids are 0, 1, 2 and so on
        another fid. A save of a buffered transaction group emits
        committedFeaturesRemoved first (measured on 4.4), so there the other
        two find no note and count the fids as out of order.
        """
        try:
            entry = self._fid_watch.get(layer_id)
            if entry is not None and not sip.isdeleted(entry[0]):
                self._fid_order[layer_id] = _numbered_in_order(entry[0])
        except Exception as e:
            logger.warning(f"FiberQ Undo could not read the fids of layer {layer_id} after a save: {e}")

    def _fids_lost(self, layer, lost):
        """Each place in ``layer`` named by its fid alone (:func:`_by_fid_alone`) at a fid that ``lost`` accepts
        names nothing from now on; an operation whose last place it was is :attr:`UndoOp.renumbered`.

        Only places recorded in ``layer`` itself (:func:`_same_layer`): one
        recorded in another layer object with its id names nothing already.
        FiberQ Undo and Redo refuse such an operation with :data:`_RENUMBERED`.
        """
        column = layer.fields().indexOf(FIBERQ_UUID_FIELD) != -1
        for op in self._ops():
            if column and _uuid_of(op) is not None:
                continue
            places = _places(op)
            kept = [_without_fid(place, layer, lost) for place in places]
            if kept != places:
                _set_places(op, kept)
                if places[-1][2] is not None and kept[-1][2] is None:
                    op.renumbered = True

    def _committed(self, layer_id, features):
        """committedFeaturesAdded of a layer an operation names by a temporary fid: the saved fids take their place.

        QGIS emits it while the commit saves the session's adds, and still lists
        them in the layer's edit buffer then, also in a buffered transaction
        group (:class:`_CommitAdds`). A place of an operation in that layer
        named by a temporary fid takes the fid of the one feature of this commit
        that holds the operation's FiberQ ID, when exactly one does and the
        temporary fid is among the commit's adds, the add there holding the ID.
        Every other temporary fid of the layer names nothing from now on: the
        feature was deleted before the save, given another ID, or saved beside
        another feature of this commit that holds the same ID, and QGIS never
        hands a temporary fid out again. Such a place keeps its layer and loses
        its fid. A place named by its fid alone (an operation that recorded no
        FiberQ ID, or a layer with no such column: :func:`_by_fid_alone`) at
        a temporary fid among the commit's adds names nothing from now on, and
        FiberQ Undo and Redo refuse it with :data:`_RENUMBERED`
        (:meth:`_fids_lost`); at any other temporary fid it names no feature
        once the commit is done (:func:`_resolve`).

        In a buffered transaction group the save can still fail after this
        signal: QGIS then drops the session's adds from its edit buffer, emits
        no afterCommitChanges and takes the data source back to where it was
        (measured on 3.40, 4.2 and 4.4), though a table also open in a second
        layer can keep the adds (measured on 3.40 and 4.4). There the places
        wait for afterCommitChanges, which QGIS emits inside the commit call
        when the save goes through (:meth:`_confirmed`), and a wait still there
        at the first turn of the event loop after the call returned is decided
        the same way (:meth:`_ended`, which looks again a moment later while the
        call still saves the layers' changes: code connected to the save runs an
        event loop inside it). In a script that goes on before the event loop runs, a wait
        still open at the layer's next commit that adds features to it, a
        FiberQ Undo or Redo once the call returned, clear() or detach()
        belonged to a save QGIS reported failed (:meth:`_settle`).
        The connection goes when no operation names a temporary fid of the
        layer any more (_prune). In an automatic transaction group an add has
        its saved fid at once, and nothing is connected. A cut noted with no
        FiberQ ID that this commit stores is marked saved first
        (:meth:`_cut_saved`).
        """
        try:
            self._settle(layer_id)
            self._cut_saved(layer_id)
            layer = self._watched.get(layer_id, (None,))[0]
            buffer = layer.editBuffer() if layer is not None else None
            if buffer is not None:
                # The save gives each of its adds a fid of the data source.
                self._fids_lost(layer, lambda fid: fid < 0 and buffer.isFeatureAdded(fid))
            index = layer.fields().indexOf(FIBERQ_UUID_FIELD) if buffer is not None else -1
            if index >= 0:
                saved = {}
                for feature in features:
                    value = feature.attribute(index) if index < feature.attributeCount() else None
                    if isinstance(value, str) and value:
                        saved.setdefault(value, []).append(feature.id())
                adds = _CommitAdds(layer, buffer, index)
                moves = {}
                for op in self._ops():
                    uuid = _uuid_of(op)
                    if uuid is None:
                        continue
                    hits = saved.get(uuid, [])
                    saved_fid = hits[0] if len(hits) == 1 else None
                    for place in _places(op):
                        moved = adds.saved_as(place, uuid, saved_fid)
                        if moved != place:
                            moves[(place, uuid)] = moved
                if adds.listed is None:
                    self._move(moves)
                elif moves:
                    # A buffered transaction group: the layer read none of its
                    # adds back (_CommitAdds), and the save may still fail.
                    slot = functools.partial(self._confirmed, layer_id)
                    layer.afterCommitChanges.connect(slot)
                    self._pending[layer_id] = (layer, slot, moves)
                    QTimer.singleShot(0, functools.partial(self._ended, layer_id, slot))
        except Exception as e:
            logger.warning(f"FiberQ Undo could not read the fids a save of {layer_id} gave: {e}")
        self._prune()

    def _stack_moved(self, layer_id, _index=None):
        """indexChanged of a watched layer's undo stack: each cut noted there with no FiberQ ID that waits for its
        save, and whose edit command the stack no longer holds (:func:`_commands`), keeps :data:`_DROPPED` from
        now on, so it stays taken back.

        QGIS's undo stack drops commands when a save or a discard empties it,
        and drops the commands QGIS's Undo took back when a new edit comes; it
        emits indexChanged after that, before a later command can stand on it
        at the address a dropped one had. FiberQ Undo's and Redo's own edits
        are such edits too, made while the operation they are for is off both
        stacks: :meth:`_rescan` looks at its notes once it is back on one. A
        layer being deleted, at Project > Close, when the project is read again
        or when the layer is removed, emits it as its stack goes, and the stack
        takes every command on it along: the notes of that layer keep
        :data:`_DROPPED`, and the layer is not read. The layer the project
        reads anew has the id the deleted one had, and QGIS may make a command
        on its stack where a dropped one was.
        """
        try:
            layer = self._watched.get(layer_id, (None,))[0]
            if layer is None:
                return
            # The stack's commands, read once for every note; none on a layer being deleted.
            held = set() if sip.isdeleted(layer) else None
            for op in self._ops():
                if not op.cuts:
                    continue
                notes = []
                for note in op.cuts:
                    note_layer_id, new_uuid, shape = note
                    waiting = isinstance(shape, _NoIdCut) and shape.command not in (None, _DROPPED) and not shape.saved
                    if waiting and str(note_layer_id) == layer_id:
                        held = _commands(layer) if held is None else held
                        if shape.command not in held:
                            note = (note_layer_id, new_uuid, shape._replace(command=_DROPPED))
                    notes.append(note)
                op.cuts = notes
        except Exception as e:
            logger.warning(f"FiberQ Undo could not follow the undo stack of {layer_id}: {e}")

    def _rescan(self):
        """:meth:`_stack_moved` for each watched layer, once FiberQ Undo or Redo has put its operation back on a stack.

        FiberQ Undo's or Redo's own edit drops the commands QGIS's Undo took
        back from the layer's undo stack, the Cut's among them, while the
        operation the edit is for is off both stacks, where
        :meth:`_stack_moved` does not see its notes. They are looked at once
        it is back, before a later command can be where a dropped one was.
        Each layer such a note waits in is watched again first: a save made
        while the operation was off both stacks may have let the layer go
        (:meth:`_committed`'s :meth:`_prune`), as FiberQ Undo's own save does
        when it also stores a feature the user added in the session a save
        FiberQ was refused left open.
        """
        try:
            project = QgsProject.instance()
            waiting = {str(layer_id) for op in self._ops() for layer_id, _new_uuid, shape in op.cuts
                       if isinstance(shape, _NoIdCut) and shape.command not in (None, _DROPPED) and not shape.saved}
            for layer in (project.mapLayer(layer_id) for layer_id in waiting):
                if isinstance(layer, QgsVectorLayer):
                    self._watch(layer)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not watch the undo stack of a layer again: {e}")
        for layer_id in list(self._watched):
            self._stack_moved(layer_id)

    def _cut_saved(self, layer_id, _geometries=None):
        """committedGeometriesChanges of a watched layer, and its committedFeaturesAdded (:meth:`_committed`): each
        cut noted there with no FiberQ ID that still stands (:func:`_standing`) is saved from now on.

        A cut changes the kept part's shape and adds the other part, so a save
        that stores a standing cut emits one or both of the two signals: the
        first alone once the user deleted the added part, or moved it to
        another layer. QGIS emits them while it stores the layer's changes,
        before it empties the layer's undo stack, in an ordinary edit buffer
        and in a buffered transaction group, whose save emits no
        beforeCommitChanges (measured on 3.22, 3.40 and 4.4, the groups on
        3.40 and 4.4: 3.22 has none). A cut taken back before the save is not
        marked, and once the save emptied the undo stack it counts as taken
        back (:func:`_cut_off`).
        """
        try:
            layer = self._watched.get(layer_id, (None,))[0]
            if layer is None or sip.isdeleted(layer):
                return
            for op in self._ops():
                if op.cuts:
                    op.cuts = [_saved_if_standing(note, layer) for note in op.cuts]
        except Exception as e:
            logger.warning(f"FiberQ Undo could not note a save of a cut in {layer_id}: {e}")

    def _confirmed(self, layer_id):
        """afterCommitChanges of a layer whose places wait for their save's end (_committed): a save went through.

        Each place takes the fid the commit gave it while the feature saved
        there holds the operation's FiberQ ID; otherwise it names nothing, as
        after a save that failed. :meth:`_ended` decides a refused save's wait
        the same way at its first look after the commit call returned, at the
        first turn of the event loop or, when code connected to the save ran an
        event loop inside the call, a moment later, so in the desktop no later
        save's afterCommitChanges reaches a wait. A script that saves again
        before the event loop runs can still feed it one: QGIS emits the signal
        for every layer of the group whose save went through, including a later
        save that added nothing to this layer and a save made after the project
        was switched to automatic transaction groups, and a QGIS copy holding
        the ID that such a save, or a second layer of the same table, put at
        the fid then takes the place.
        """
        try:
            entry = self._pending.pop(layer_id, None)
            if entry is not None:
                layer, slot, moves = entry
                _disconnect(layer, layer_id, slot)
                index = layer.fields().indexOf(FIBERQ_UUID_FIELD)
                for (place, uuid), moved in moves.items():
                    if moved[2] is None:
                        continue
                    there = layer.getFeature(moved[2])
                    if not there.isValid() or index < 0 or there.attribute(index) != uuid:
                        moves[(place, uuid)] = moved[:2] + (None,) + moved[3:]
                self._move(moves)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not read the fids a save of {layer_id} gave: {e}")
        self._prune()

    def _ended(self, layer_id, slot):
        """A turn of the event loop after the commit that left the layer ``layer_id``'s places waiting with ``slot``.

        _committed queues it for the first turn of an event loop: in the desktop
        the main loop's, once the commit call returned. QGIS emits
        afterCommitChanges inside the call when the save goes through
        (:meth:`_confirmed`), so a wait still there with ``slot`` then belongs
        to a save QGIS refused, and it is decided as :meth:`_confirmed` decides:
        a place takes the fid that save gave its add only while the feature
        there holds the operation's FiberQ ID, as when a second layer of the
        same table kept the add in the file, and names nothing otherwise. Code
        connected to the save can run an event loop inside the call
        (processEvents, a modal dialog), at the layer's adds or at any later
        step of the save, which brings that turn before QGIS has refused or kept
        the save: while the call still saves the layers' changes
        (:func:`_still_saving`: the layer's data provider holds the group's
        transaction, or an add of the wait is still among the layer's edit
        buffer's adds), the wait is looked at again ``_STILL_SAVING_MS`` later,
        as often as it takes, and FiberQ Undo and Redo leave it open
        (:meth:`_saving`); the layer's next commit that adds features to it,
        FiberQ Undo and Redo once the call returned, clear(), detach() and
        unload end it too (_settle). A wait whose layer was deleted since,
        removed from the project or with the project cleared, ends with nothing
        to read: its places name nothing and the layer is let go, with nothing
        logged. A wait that is gone, or that another commit's wait replaced, is
        left alone.
        """
        entry = self._pending.get(layer_id)
        if entry is None or entry[1] is not slot:
            return
        layer, _slot, moves = entry
        if sip.isdeleted(layer):
            self._settle(layer_id)
            self._prune()
            return
        if _still_saving(layer, moves):
            QTimer.singleShot(_STILL_SAVING_MS, functools.partial(self._ended, layer_id, slot))
            return
        self._confirmed(layer_id)

    def _settle(self, layer_id):
        """End the wait of the layer ``layer_id``'s places for their save (_committed), as for a save that failed.

        A wait is still there when no event loop ran since that save's commit
        call returned (a script; in the desktop :meth:`_ended` has decided it by
        then), while code connected to the save runs an event loop inside the
        call (:meth:`_ended` looks again then, and FiberQ Undo and Redo leave
        the wait open: :meth:`_saving`) and until its next look once such a call
        returned, when FiberQ Undo or Redo is pressed in an event loop that code
        connected to a layer's afterCommitChanges or editingStopped runs once
        the save let the group's transaction go, where the save may have gone
        through, or when :meth:`_ended` finds its layer deleted. A save that
        failed dropped its adds from the edit buffer, and each temporary fid the
        save would have replaced names nothing from now on, also when a second
        layer of the same table kept the add in the data source.
        """
        entry = self._pending.pop(layer_id, None)
        if entry is None:
            return
        layer, slot, moves = entry
        _disconnect(layer, layer_id, slot)
        self._move({key: moved[:2] + (None,) + moved[3:] for key, moved in moves.items()})

    def _settle_all(self):
        """:meth:`_settle` for every layer whose places wait for their save; then the layers no place needs go."""
        if not self._pending:
            return
        try:
            for layer_id in list(self._pending):
                self._settle(layer_id)
        except Exception as e:
            logger.warning(f"FiberQ Undo could not end the wait for a save: {e}")
        self._prune()

    def _saving(self):
        """The name of a layer whose places wait for a save that still saves the layers' changes, or None.

        FiberQ Undo and Redo ask it first: code connected to a buffered save
        can run an event loop inside the commit call (processEvents, a modal
        dialog), and a press handled there while the save holds the group's
        transaction, or an add of the wait, leaves the wait open (no _settle)
        and undoes or redoes nothing, so the save decides the wait as it ends
        (:func:`_still_saving`). Pressed in an event loop that code connected
        to a layer's afterCommitChanges or editingStopped runs, later in the
        call, it finds None, and the press ends any wait still open as for a
        failed save.
        """
        try:
            for layer, _slot, moves in list(self._pending.values()):
                if not sip.isdeleted(layer) and _still_saving(layer, moves):
                    return layer.name()
        except (AttributeError, RuntimeError) as e:
            logger.warning(f"FiberQ Undo could not read whether a save is still running: {e}")
        return None

    def _move(self, moves):
        """Give the operations' places the places ``moves`` maps them to, by (place, the operation's ID)."""
        if not moves:
            return
        for op in self._ops():
            uuid = _uuid_of(op)
            if uuid is not None:
                _set_places(op, [moves.get((place, uuid), place) for place in _places(op)])

    # -----------------------------------------------------------------
    # Internal layer-editing helpers
    # -----------------------------------------------------------------

    def _ensure_editable(self, layer, errors=None):
        """Put the layer in edit mode. True when this manager must commit it.

        WP4 4.2 item R7. The old version read ``isEditable()`` as "somebody else
        owns this session, do not commit" -- which is right for a session the
        USER opened, and wrong for one this manager's own refused commit left
        open. ``startEditing()``'s result was discarded too, so a layer that
        would not open for editing looked exactly like one that had.

        Measured on 3.44.15 and repeated on the floor:

            undo 1, with a DELETE trigger refusing the commit
                deleteFeature -> True, commitChanges -> False,
                the helper answered True, the layer was left editable,
                the row was still on disk
            the trigger is then dropped, so the provider would accept a delete
            undo 2
                answered True, attempted NO commit at all, row still on disk

        One failure stopped every later undo in the session from ever
        committing, long after the cause was gone. ``_unsaved`` is what tells
        the two kinds of open session apart.
        """
        if layer.isEditable():
            return layer.id() in self._unsaved
        if not layer.startEditing():
            if errors is not None:
                errors.add(layer.name(), QCoreApplication.translate('FiberQUndo', _NOT_EDITABLE))
            return False
        return True

    def _commit(self, layer, errors, added=()):
        """Commit what this manager buffered, and remember if it was refused.

        No ``rollBack()``: QGIS keeps a refused commit's edits buffered, so the
        user can clear the cause and undo again and the work is still there.
        That is ``fiberq.utils.errors``' rule and the reason ``_unsaved``
        exists -- the retry needs both the buffered edit and the knowledge that
        this manager owns it.

        ``added``: the features this manager added in the session; each comes
        back carrying the fid it was saved under (WP5-FU-11).
        """
        if commit_and_take_ids(layer, list(added), errors, what=layer.name()):
            self._unsaved.discard(layer.id())
            return True
        self._unsaved.add(layer.id())
        return False

    def _delete_feature(self, layer, fid, errors):
        """Delete a feature by FID. True when the deletion reached the file.

        It used to answer ``ok`` -- the result of ``deleteFeature``, which is
        the BUFFER write. Measured with a BEFORE DELETE trigger:
        ``deleteFeature`` answered True, ``commitChanges`` answered False, and
        this answered True, so ``undo()`` pushed "Undone: Added p1 (poles)" and
        repainted the canvas while the GeoPackage still held the row. It came
        back on the next project open.
        """
        # Verify the feature exists (None: _resolve found no feature it is sure of)
        feat = layer.getFeature(fid) if fid is not None else QgsFeature()
        if not feat.isValid():
            logger.warning("Feature %s not found in %s", fid, layer.name())
            return False

        we_started = self._ensure_editable(layer, errors)
        ok = layer.deleteFeature(fid)
        if not ok:
            if we_started:
                # Nothing of ours is buffered, so closing the session we opened
                # costs nobody anything.
                layer.rollBack()
            errors.add(layer.name(), QCoreApplication.translate('FiberQUndo', _NOT_EDITABLE)
                       if not layer.isEditable() else
                       QCoreApplication.translate('FiberQUndo', _GEOMETRY_REFUSED))
            return False
        if we_started:
            return self._commit(layer, errors)
        return True

    def _add_feature(self, layer, geom_wkt, attributes, errors, old_fid=None, vouch=True):
        """
        Add a feature to a layer from WKT geometry and attributes dict.

        ``old_fid`` is the fid the feature had when it was recorded: a holder of
        its FiberQ ID there is not counted against it at the save. With
        ``vouch`` False FiberQ does not vouch for the ID the feature comes back
        with (FiberQ Redo of an add still waiting at ``old_fid``, see redo).

        Returns:
            The new feature ID, or None when nothing reached the file.
        """
        f = QgsFeature(layer.fields())

        if geom_wkt:
            geom = QgsGeometry.fromWkt(geom_wkt)
            if geom and not geom.isEmpty():
                f.setGeometry(geom)

        if attributes:
            field_names = layer.fields().names()
            missing = []
            for name, value in attributes.items():
                if name in field_names:
                    # No handler here: setAttribute raises only KeyError, for a
                    # name the feature's fields do not have, and `field_names`
                    # comes from the same QgsFields the feature was built from
                    # (measured on all three legs -- object(), list, dict, float
                    # and None are all accepted). The handler that used to sit
                    # here could not fire. The real loss is the other arm.
                    f.setAttribute(name, value)
                else:
                    missing.append(name)
            if missing:
                # Undoing a delete after a schema change brought the feature
                # back with values missing and named none of them.
                errors.add(layer.name(), safe_format(
                    QCoreApplication.translate('FiberQUndo', _FIELDS_GONE), _FIELDS_GONE,
                    layer=layer.name(), columns=", ".join(sorted(missing))))

        we_started = self._ensure_editable(layer, errors)
        # The feature comes back with its recorded FiberQ ID: FiberQ vouches for
        # it until the save that carries it (core/identity_sync.py), so a copy
        # of it elsewhere does not take it. A failure takes the trust back.
        moved_uuid = (attributes or {}).get("fiberq_uuid")
        if vouch:
            trust_once(moved_uuid, moving_from=(layer.id(), old_fid) if old_fid is not None else None)
        else:
            # The add at old_fid holds the ID too, and an earlier FiberQ add may
            # have bound it there: FiberQ vouches for neither, so the save names
            # neither the original and both keep the ID (identity_sync).
            forget_trusted(moved_uuid)
        ok = layer.addFeature(f)
        if not ok:
            if vouch:
                forget_trusted(moved_uuid)
            if we_started:
                layer.rollBack()
            errors.add(layer.name(), QCoreApplication.translate('FiberQUndo', _NOT_EDITABLE))
            return None
        # The feature carries the ID from here on: in the user's session it waits
        # for their save, and a QGIS copy of it made meanwhile is not vouched for.
        if vouch:
            bind_carrier(moved_uuid, layer.id(), f.id())
        if we_started and not self._commit(layer, errors, [f]):
            if vouch:
                forget_trusted(moved_uuid)
            # Measured: without this, _find_committed_fid runs anyway and reads
            # THROUGH the edit buffer, so it answered -2 -- a buffer-only id.
            # undo()'s `if new_fid is not None` was satisfied, it set
            # op.feature_id = -2, said "Undone: Deleted p1 (poles)" and pushed
            # the op onto the redo stack. The GeoPackage never got the row, and
            # a later redo then operated on fid -2.
            return None

        # WP5-FU-11: the fid the commit saved it under, or, in a session the
        # user owns, its id in that session. Looked up by shape, a GeoPackage
        # row put back under its OLD fid lost to any feature saved after it
        # within 1 mm, and the redo then deleted that feature.
        if f.id() >= 0 or _still_buffered(layer, f.id()):
            return f.id()
        found = _fid_of_uuid(layer, attributes or {})
        return found if found is not None else self._find_committed_fid(layer, geom_wkt)

    def _restore_feature(self, layer, fid, geom_wkt, attributes, errors):
        """
        Restore a feature's geometry and attributes.

        Returns True only when every write that was attempted was accepted AND
        reached the file.

        This was the sharpest of the three. It discarded ``changeGeometry``,
        discarded every ``changeAttributeValue``, discarded ``commitChanges``,
        and then ``return True`` unconditionally, whatever had happened above.
        Measured on all three legs with a BEFORE UPDATE trigger: it answered
        True, ``undo()`` said "Undone: Modified CHANGED (poles)" and pushed the
        op to the redo stack, and the GeoPackage row still read CHANGED. The
        stack then believed the feature was in its OLD state while the file held
        the NEW one, so the next undo of that feature worked from a baseline
        that had never existed.
        """
        feat = layer.getFeature(fid) if fid is not None else QgsFeature()
        if not feat.isValid():
            logger.warning("Feature %s not found in %s for restore", fid, layer.name())
            return False

        we_started = self._ensure_editable(layer, errors)
        restored = True

        if geom_wkt:
            geom = QgsGeometry.fromWkt(geom_wkt)
            if geom and not geom.isEmpty():
                # Measured: changeGeometry answers False when the layer is not
                # editable -- which is how a failed startEditing used to become
                # invisible here -- and True for an absent fid.
                if not layer.changeGeometry(fid, geom):
                    errors.add(layer.name(), QCoreApplication.translate(
                        'FiberQUndo', _GEOMETRY_REFUSED))
                    restored = False

        if attributes:
            field_names = layer.fields().names()
            missing = []
            refused = 0
            for name, value in attributes.items():
                if name not in field_names:
                    missing.append(name)
                    continue
                idx = layer.fields().indexFromName(name)
                if idx < 0:
                    missing.append(name)
                    continue
                if not layer.changeAttributeValue(fid, idx, value):
                    refused += 1
            # One line for all of them, not one per attribute: a feature with
            # thirty columns must not become thirty message-bar entries.
            if missing:
                errors.add(layer.name(), safe_format(
                    QCoreApplication.translate('FiberQUndo', _FIELDS_GONE), _FIELDS_GONE,
                    layer=layer.name(), columns=", ".join(sorted(missing))))
                restored = False
            if refused:
                errors.add(layer.name(), safe_format(
                    QCoreApplication.translate('FiberQUndo', _ATTRIBUTES_REFUSED),
                    _ATTRIBUTES_REFUSED, count=refused))
                restored = False

        if we_started and not self._commit(layer, errors):
            return False
        return restored

    def _find_committed_fid(self, layer, geom_wkt):
        """
        Find the FID of the most recently added feature matching a geometry.

        After commitChanges(), feature IDs are reassigned. This scans
        backwards through the layer to find the matching feature.
        """
        if not geom_wkt:
            # Fallback: return the highest FID
            max_fid = -1
            for f in layer.getFeatures():
                if f.id() > max_fid:
                    max_fid = f.id()
            return max_fid if max_fid >= 0 else None

        target_geom = QgsGeometry.fromWkt(geom_wkt)
        if not target_geom or target_geom.isEmpty():
            return None

        newest = _newest_match_near(layer, target_geom)
        if newest is not None:
            return newest

        best_fid = None
        best_dist = float('inf')

        for f in layer.getFeatures():
            fg = f.geometry()
            if fg and not fg.isEmpty():
                # Use distance for tolerance — exact WKT match may fail
                # due to coordinate precision differences
                d = target_geom.distance(fg)
                if d < 0.001:  # within 1mm
                    # Prefer the highest FID (most recently added)
                    if best_fid is None or f.id() > best_fid:
                        best_fid = f.id()
                        best_dist = d  # noqa: F841

        return best_fid


def _still_buffered(layer, fid):
    """True when ``fid`` is an add still waiting in ``layer``'s open edit session (WP5-FU-11)."""
    try:
        buffer = layer.editBuffer() if layer.isEditable() else None
        return buffer is not None and buffer.isFeatureAdded(fid)
    except (AttributeError, RuntimeError, TypeError) as exc:
        logger.warning("could not read a layer's edit session: %s", exc)
        return False


def _still_saving(layer, moves):
    """True while the commit call that left ``moves`` waiting in ``layer`` still saves the layers' changes.

    In a buffered transaction group the layer's data provider holds the
    group's transaction while the commit call saves the layers' adds and
    changes, at each signal QGIS emits for them, also while the layer stays in
    its edit session, but not at the checks before them, at
    afterCommitChanges, editingStopped and layerModified once the save went
    through, or at dataChanged once it was refused, which QGIS emits inside
    the call too, nor before or after the call (measured on 3.40, 4.2 and
    4.4); and an add of the wait still among the layer's edit buffer's adds
    has been neither saved nor dropped yet. In an automatic transaction
    group the provider holds a transaction for the whole edit session, and
    QGIS 3.22 has no buffered groups: there only the adds count
    (:func:`~fiberq.utils.commit_window.uses_buffered_groups`).
    """
    provider = layer.dataProvider()
    if provider is not None and provider.transaction() is not None and uses_buffered_groups(QgsProject.instance()):
        return True
    buffer = layer.editBuffer()
    return buffer is not None and any(buffer.isFeatureAdded(place[2]) for place, _uuid in moves)


def _uuid_of(op):
    """The FiberQ ID ``op`` recorded for its feature, or None."""
    value = (op.attributes or {}).get(FIBERQ_UUID_FIELD)
    return value if isinstance(value, str) and value else None


def _places(op):
    """Where ``op``'s feature was put by FiberQ, oldest first, as (layer id, layer name, fid, token).

    The last is the current place.
    """
    return list(op.earlier) + [(op.layer_id, op.layer_name, op.feature_id, op.layer_token)]


def _set_places(op, places):
    """Give ``op`` the ``places`` :func:`_places` lists: all but the last are its earlier ones.

    A last place with a fid clears :attr:`UndoOp.renumbered`.
    """
    op.earlier = list(places[:-1])
    op.layer_id, op.layer_name, op.feature_id, op.layer_token = places[-1]
    if op.feature_id is not None:
        op.renumbered = False


def _refusal(op, cut):
    """The message FiberQ Undo and Redo refuse ``op`` with: :data:`_CUT` when a cut of its feature stands
    (``cut``), :data:`_RENUMBERED` when a save took its place's fid (:attr:`UndoOp.renumbered`), else
    :data:`_GONE`."""
    if cut:
        return _CUT
    return _RENUMBERED if op.renumbered else _GONE


def _by_fid_alone(op, layer):
    """True when a place of ``op`` in ``layer`` names the feature by its fid alone, as :func:`_resolve` reads it:
    ``op`` recorded no FiberQ ID, or ``layer`` has no ``fiberq_uuid`` column."""
    return _uuid_of(op) is None or layer.fields().indexOf(FIBERQ_UUID_FIELD) == -1


def _renumbering(layer):
    """How a save can give the features of ``layer`` other fids: "deletes", "saves" or None.

    "deletes" for an OGR shapefile, GeoJSON file or CSV file: a save that
    deletes features gives the features after the first deleted one lower fids
    (measured on 3.22, 3.40 and 4.4). "saves" for an OGR FlatGeobuf file,
    written again in the order of its spatial index at a save that adds or
    deletes features or changes a geometry (measured on 3.40 and 4.4, and on
    3.22, where a save that only adds features to such a file crashes QGIS)
    (:func:`~fiberq.utils.errors.sorts_on_save`). None for every other data
    source: a GeoPackage, an SQLite file and a MapInfo file keep the fids at
    such saves (measured on 3.22, 3.40 and 4.4), and an ODS or XLSX table,
    which a save that deletes rows numbers again, holds no geometry, so no
    FiberQ tool adds a feature to it.
    """
    provider = layer.dataProvider()
    if provider is None or provider.name() != "ogr":
        return None
    if provider.storageType() in ("ESRI Shapefile", "GeoJSON", "CSV"):
        return "deletes"
    return "saves" if sorts_on_save(layer) else None


def _numbered_in_order(layer):
    """True when the saved features of ``layer`` have the fids 0, 1, 2 and so on, as a GeoJSON file numbers the
    features that carry no "id" member, in their order in the file; False when they do not, or cannot be read.

    Then a save that deletes features gives only the features after the
    first deleted one other fids, as in a shapefile, and a save that changes
    an attribute or a geometry gives none of them other fids.
    """
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setNoAttributes()
    try:
        fids = {feature.id() for feature in layer.dataProvider().getFeatures(request)}
    except (AttributeError, RuntimeError) as e:
        logger.warning(f"FiberQ Undo could not read the fids of layer {layer.id()}: {e}")
        return False
    return fids == set(range(len(fids)))


def _without_fid(place, layer, lost):
    """``place`` with no fid when it was recorded in ``layer`` (:func:`_same_layer`) at a fid ``lost`` accepts;
    ``place`` itself otherwise."""
    layer_id, name, fid, token = place
    if layer_id != layer.id() or fid is None or not lost(fid) or not _same_layer(layer, token):
        return place
    return (layer_id, name, None, token)


#: Whether this QGIS can read a feature added to a GeoJSON file whose
#: features carry "id" members at a fid that another feature's id gives it:
#: QGIS 3.22 does, QGIS 3.40 and 4.4 do not (measured), and the versions
#: between them, not measured, are treated as if they did (:func:`_exists`).
_GEOJSON_SHARES_FIDS = Qgis.QGIS_VERSION_INT < 34000


def _exists(layer, fid):
    """True when ``layer``, read through its edit buffer, has a feature at ``fid``, and, below QGIS 3.40, only one in a
    GeoJSON file.

    QGIS 3.22 reads the features added to a GeoJSON file whose features carry
    "id" members at the fids 0, 1, 2 and so on, which can be another
    feature's id, and a delete at such a fid removes that other feature
    (measured in the QGIS 3.22 image) (:func:`~fiberq.utils.errors.keeps_file_ids`).
    QGIS 3.40 and 4.4 read the adds at fids of their own, and the check reads
    every feature of the file (about 5 ms a thousand features on 4.4), so it
    runs only where QGIS can share a fid there (:data:`_GEOJSON_SHARES_FIDS`).
    """
    if not layer.getFeature(int(fid)).isValid():
        return False
    if not _GEOJSON_SHARES_FIDS or not keeps_file_ids(layer):
        return True
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setNoAttributes()
    return sum(1 for feature in layer.getFeatures(request) if feature.id() == fid) == 1


#: The Qt property of a layer that marks it for the places recorded in it
#: (:func:`_token`). A property of the layer object only: the project does not
#: save it, so a layer read again has none.
_LAYER_MARK = "fiberqUndoLayer"


def _token(layer):
    """What a place recorded in ``layer`` keeps to know the layer again: None where the place lasts.

    A GeoPackage layer, an SQLite file read through OGR or a SpatiaLite layer
    read again with the project has the id it had, and its features their fids
    (measured on 3.22, 3.40, 4.2 and 4.4), so its places outlive the layer
    object. A table whose key has no AUTOINCREMENT (GDAL's SQLite and
    GeoPackage drivers always add it, other tools may not) hands the largest
    fid out again once that row's delete is saved, and a QGIS copy holding the
    recorded ID that takes it is then taken for the feature, in the session and
    after the read. Any other layer gets a mark of its own the first time a
    place is recorded in it, and a place names nothing in a layer that does not
    carry the mark it was recorded with (:func:`_same_layer`): a memory layer
    read again comes back empty under the same id and hands its fids out again.
    Every other data source gets a mark too: a shapefile, delimited text, a
    virtual layer, WFS, and on purpose PostGIS and the other database
    providers, so FiberQ Undo refuses a place recorded in a PostGIS layer once
    the project was read again. A place recorded before QGIS's Make Permanent
    or Change Data Source moved its layer into a GeoPackage keeps the layer's
    mark, and FiberQ Undo refuses it after a read too; FiberQ's own move of a
    layer into a GeoPackage makes the places recorded under its mark, or under
    none, last where the fids show that the move kept them and the layer held
    the place's fid, and name nothing elsewhere
    (FiberQUndoManager.moved_into_geopackage).
    """
    provider = layer.dataProvider()
    kind = provider.name() if provider is not None else None
    if kind == "spatialite" or (kind == "ogr" and provider.storageType() in ("GPKG", "SQLite")):
        return None
    token = layer.property(_LAYER_MARK)
    if not token:
        token = uuid4().hex
        layer.setProperty(_LAYER_MARK, token)
    return token


def _same_layer(layer, token):
    """True when a place recorded with ``token`` (:func:`_token`) can name a feature of ``layer``."""
    if token is None:
        return True
    return layer is not None and not sip.isdeleted(layer) and layer.property(_LAYER_MARK) == token


def _waits_holding(op, layer):
    """True when an add of ``op``'s feature still waits in ``layer``'s session, holding ``op``'s FiberQ ID.

    For FiberQ Redo of an add: FiberQ Undo deleted the add in its session and
    QGIS's Undo took that delete back, or an earlier FiberQ Redo's re-add of it
    still waits there. The re-add is then not vouched for against it
    (``_add_feature``): neither is named the original at the save, both keep
    the ID, and FiberQ Undo after that save, which cannot tell them apart,
    removes neither. Read at the place ``op`` names and at its re-adds
    (``op.readds``), which only stop a vouch and never name a feature to
    remove.
    """
    uuid = _uuid_of(op)
    if uuid is None or layer.fields().indexOf(FIBERQ_UUID_FIELD) < 0:
        return False
    here = (op.layer_id, op.layer_name, op.feature_id, op.layer_token)
    for layer_id, _name, fid, token in [here] + list(op.readds):
        if layer_id != layer.id() or fid is None or fid >= 0 or not _same_layer(layer, token):
            continue
        if not _still_buffered(layer, fid):
            continue
        there = layer.getFeature(fid)
        if there.isValid() and there[FIBERQ_UUID_FIELD] == uuid:
            return True
    return False


def _disconnect(layer, layer_id, slot):
    """Disconnect ``slot`` from ``layer``'s afterCommitChanges (FiberQUndoManager._committed connected it)."""
    if sip.isdeleted(layer):
        return      # a layer deleted since took its connections with it
    try:
        layer.afterCommitChanges.disconnect(slot)
    except (RuntimeError, TypeError) as e:
        logger.warning(f"FiberQ Undo was not connected to the end of the saves of layer {layer_id}: {e}")


class _CommitAdds:
    """The adds one commit of ``layer`` saves, as its committedFeaturesAdded finds them in the edit buffer.

    QGIS still lists them there while the signal runs (``isFeatureAdded``,
    measured on QGIS 3.22, 3.40, 4.2 and 4.4). In an ordinary edit buffer the
    layer reads an add back by its temporary fid. In a buffered transaction
    group (QGIS 3.26+) a GeoPackage layer does not (measured on 3.40, 4.2 and
    4.4), while a memory layer of the group does (measured on 3.40 and 4.4): an
    add the layer does not read back is taken from the edit buffer's adds,
    which are read once for the commit, and only then.
    """

    def __init__(self, layer, buffer, index):
        self.layer = layer
        self.layer_id = layer.id()
        self.buffer = buffer
        self.index = index
        self.listed = None

    def saved_as(self, place, uuid, saved_fid):
        """``place`` after the commit.

        A temporary fid of the layer becomes ``saved_fid`` when it is among the
        commit's adds and the add there holds ``uuid``; any other temporary fid
        of the layer names nothing from now on (None), also one recorded in
        another layer with this id (:func:`_same_layer`). Every other place
        stays.
        """
        layer_id, name, fid, token = place
        if layer_id != self.layer_id or fid is None or fid >= 0:
            return place
        feature = self.added(fid) if saved_fid is not None and _same_layer(self.layer, token) else None
        if feature is None or self.index >= feature.attributeCount() or feature.attribute(self.index) != uuid:
            return (layer_id, name, None, token)
        return (layer_id, name, saved_fid, token)

    def added(self, fid):
        """The add at the temporary ``fid`` this commit saves, or None when the commit saves no add there."""
        if not self.buffer.isFeatureAdded(fid):
            return None
        feature = self.layer.getFeature(fid)
        if feature.isValid():
            return feature
        if self.listed is None:
            self.listed = self.buffer.addedFeatures()
        return self.listed.get(fid)


def _resolve(op):
    """The feature ``op`` is about, now, as ``(layer, fid)``; None when FiberQ cannot name it.

    FiberQ Undo follows its own features by fid, never by a copied ID. ``op``
    names the place it recorded the feature at; FiberQ's own operations that
    move or put the feature back (Change element type, FiberQ Undo and Redo)
    and the commit that saves an add waiting in an edit session give it the
    feature's new place (:meth:`FiberQUndoManager.follow`, ``_replaced``,
    ``_committed``). The feature is the one at the first of those places,
    oldest first, that still holds the recorded ``fiberq_uuid``: a place a
    Change element type moved it from, or a FiberQ re-add replaced, holds it
    again when the user took that move back. In an automatic transaction group
    a GeoPackage can hand a recorded fid out again after Rollback Edits, or
    QGIS's Undo of an add, and a QGIS copy holding the ID that takes that fid
    is then the feature; in a script that saves again before the event loop
    runs, so is one that a later save listing no add of the layer (one adding
    nothing to it, one through a second layer of the table, or one after the
    project was switched to automatic transaction groups) put at the fid a
    refused save gave the add (:meth:`FiberQUndoManager._confirmed`). A place
    with no fid names nothing, and
    so does a place held to the layer object it was recorded in once the
    project holds another layer object under its id (:func:`_same_layer`).
    ``op`` is about that place from then on. None when none does: the feature
    was deleted, or its ID changed, outside FiberQ, or the save of its waiting
    add also saved a copy of it holding that ID, or was a save of a buffered
    transaction group that the data source refused
    (:meth:`FiberQUndoManager._ended`, ``_settle``), or FiberQ saved its layer
    to a GeoPackage and its fids did not show that the move kept them or the
    layer did not hold its fid at the move
    (:meth:`FiberQUndoManager.moved_into_geopackage`), or its layer was read
    again with the project while the place was held to the layer object it was
    recorded in (a memory layer, PostGIS, also one QGIS's Make Permanent moved
    into a GeoPackage since), and nothing is deleted or rewritten on a guess,
    also not a QGIS copy of the feature that holds the ID. With no ID recorded,
    or none on the layer, the recorded fid, as before identities existed, while
    the place still names its layer and a fid and the layer, read through its
    edit buffer, has a feature at that fid, and, below QGIS 3.40, in a GeoJSON
    file no other one (:func:`_exists`); the geometry is never compared. A
    save that can have given the features of the layer other fids took the
    fid of such a place (:meth:`FiberQUndoManager._fids_lost`).
    """
    project = QgsProject.instance()
    uuid = _uuid_of(op)
    if uuid is None:
        layer = project.mapLayer(op.layer_id)
        if op.feature_id is None or not isinstance(layer, QgsVectorLayer) or not _same_layer(layer, op.layer_token):
            return None
        return (layer, op.feature_id) if _exists(layer, op.feature_id) else None
    places = _places(op)
    for i, place in enumerate(places):
        layer_id, _name, fid, token = place
        layer = project.mapLayer(layer_id)
        if not isinstance(layer, QgsVectorLayer) or fid is None or not _same_layer(layer, token):
            continue
        if layer.fields().indexOf(FIBERQ_UUID_FIELD) == -1:
            if i == len(places) - 1:
                return (layer, fid) if _exists(layer, fid) else None
            continue
        there = layer.getFeature(fid)
        if there.isValid() and there[FIBERQ_UUID_FIELD] == uuid:
            _set_places(op, places[:i + 1])
            return layer, fid
    return None


def _cut_off(op):
    """True while a cut Cut infrastructure made of ``op``'s feature since stands (:meth:`FiberQUndoManager.cut`).

    One look per cut noted on ``op``, in the layer the cut was made in,
    through its edit buffer: a cut stands while a feature there holds the
    FiberQ ID of the part the cut added. QGIS's Undo of the cut, a discard of
    the session that holds it, or a delete of the new part takes it back, and
    the operation is about the whole feature again. Nothing is ever removed by
    that ID. For a new part with no ID to look for (a layer with no
    ``fiberq_uuid`` column, :class:`_NoIdCut`), a cut a save of its layer
    stored stands (FiberQUndoManager._cut_saved). Until then it stands while
    the Cut's own edit command is applied on the layer's undo stack, or the
    part it added still waits in the layer's edit session (:func:`_standing`):
    QGIS's Undo of the cut, a discard of the session, and an edit made after
    that Undo, which drops the command from the stack, take it back, whatever
    shape the feature has then. In an automatic transaction group the note
    keeps no command, and the cut stands until the feature at the cut's fid
    has again exactly the shape it had before that cut, or before an earlier
    cut of it noted on ``op``, as QGIS's Undo takes the later cut back first;
    while that feature is gone or has any other shape, as once the cut is
    saved, the cut stands. There a discard of the session that holds the cut
    brings that shape back only when the session had not changed the
    feature's shape before the cut; otherwise the cut still stands, and
    FiberQ Undo refuses. A note with no shape stands as long as its layer is
    in the project.
    """
    if not op.cuts:
        return False
    project = QgsProject.instance()
    before = {}
    for layer_id, new_uuid, shape in op.cuts:
        layer = project.mapLayer(layer_id)
        if not isinstance(layer, QgsVectorLayer):
            continue
        if new_uuid is not None:
            if holders_of(project, [new_uuid], layers=[layer]).get(new_uuid):
                return True
            continue
        if shape is None or shape.saved:
            return True
        shapes = before.setdefault((layer_id, shape.fid), [])
        shapes.append(shape.wkb)
        if shape.command is not None:
            if _standing(layer, shape):
                return True
        elif not any(_has_shape(layer, shape.fid, wkb) for wkb in shapes):
            return True
    return False


def _top_command(layer):
    """The edit command on top of ``layer``'s undo stack, the one applied last, as (address, text); None for none."""
    stack = layer.undoStack()
    if stack is None or stack.index() < 1:
        return None
    command = stack.command(stack.index() - 1)
    return None if command is None else (sip.unwrapinstance(command), command.text())


def _commands(layer) -> set:
    """Every edit command on ``layer``'s undo stack, as (address, text) (:func:`_top_command`): a command is
    :func:`_command_state`'s 'applied' or 'undone' while it is among them, and 'gone' otherwise."""
    stack = layer.undoStack()
    if stack is None:
        return set()
    commands = (stack.command(index) for index in range(stack.count()))
    return {(sip.unwrapinstance(command), command.text()) for command in commands if command is not None}


def _command_state(layer, mark) -> str:
    """'applied' or 'undone' while the edit command ``mark`` (:func:`_top_command`) is on ``layer``'s undo stack;
    'gone' once the stack dropped it: a save or a discard empties the stack, and a new edit drops the commands
    QGIS's Undo took back. A command QGIS makes later at the address a dropped one had, with the same text, would
    read as that one, and a cut taken back would stand again: a watched layer's notes keep :data:`_DROPPED` once
    their command is gone (FiberQUndoManager._stack_moved)."""
    stack = layer.undoStack()
    if stack is not None:
        for index in range(stack.count()):
            command = stack.command(index)
            if command is not None and sip.unwrapinstance(command) == mark[0] and command.text() == mark[1]:
                return "applied" if index < stack.index() else "undone"
    return "gone"


def _standing(layer, shape) -> bool:
    """True while the cut ``shape`` (a :class:`_NoIdCut` with a command) of ``layer`` is not taken back: its edit
    command is applied on the layer's undo stack, or the part it added still waits in the edit session."""
    return _command_state(layer, shape.command) == "applied" or _still_buffered(layer, shape.added)


def _saved_if_standing(note, layer):
    """``note`` (one of ``UndoOp.cuts``), marked saved when it is a cut of ``layer`` with no FiberQ ID whose edit
    command it keeps and that stands now (:func:`_standing`): a save of the layer stores it."""
    layer_id, new_uuid, shape = note
    waiting = isinstance(shape, _NoIdCut) and shape.command is not None and not shape.saved
    if not waiting or str(layer_id) != layer.id() or not _standing(layer, shape):
        return note
    return (layer_id, new_uuid, shape._replace(saved=True))


def _has_shape(layer, fid, wkb) -> bool:
    """True when the feature ``fid`` of ``layer``, read through its edit buffer, has exactly the shape ``wkb``."""
    feature = layer.getFeature(int(fid))
    return feature.isValid() and feature.hasGeometry() and bytes(feature.geometry().asWkb()) == wkb


def _fid_of_uuid(layer, attributes):
    """The fid of the one feature of ``layer`` whose ``fiberq_uuid`` is the recorded one, or None (WP5-FU-11).

    None when the record has no uuid, the layer no such column, or the uuid
    names no feature or more than one: the caller then looks the feature up as
    it did before identities existed.
    """
    uuid = attributes.get("fiberq_uuid")
    if not isinstance(uuid, str) or not uuid or layer.fields().indexOf("fiberq_uuid") == -1:
        return None
    request = (QgsFeatureRequest()
               .setFilterExpression(QgsExpression.createFieldEqualityExpression("fiberq_uuid", uuid))
               .setFlags(QgsFeatureRequest.Flag.NoGeometry).setNoAttributes().setLimit(2))
    fids = [feature.id() for feature in layer.getFeatures(request)]
    return fids[0] if len(fids) == 1 else None


def _newest_match_near(layer, target_geom):
    """``_find_committed_fid``'s answer, read near the target, or None (WP4 4.1, PF-6).

    The scan keeps the highest fid among the features within 1 mm of the
    target, wherever they are. This reads only the features whose box meets
    the target's box grown by 2 mm, takes the highest of them that passes the
    scan's own test, W, and then asks the layer once whether it holds any
    feature at all above W. When it holds none, no match can be above W
    either, so W is the scan's answer -- whatever lies outside the box: a
    one-vertex line GEOS measures as -1 from everywhere, a NaN row an R-tree
    leaves out, a curve. Right after a placement, the new feature is both the
    near match and the newest feature, so that is the usual outcome.

    None sends the caller to the whole scan, as before: no match near, a
    feature above W (an undo of a delete on a GeoPackage re-adds the row at
    its OLD fid), a layer being edited (its buffered adds carry temporary
    negative ids), a provider other than memory or a GeoPackage, a memory
    layer with a filter, or a box no provider can be asked for (NaN,
    infinite, huge). On a GeoPackage both reads are index lookups, the
    R-tree and the primary key; a memory layer has neither in v1.6.0, and
    both reads are C++ passes there, without the GEOS distance per feature.
    A filter on a memory layer is evaluated feature by feature in the second
    pass, as in the scan itself, which made the two passes slower than the
    one scan (design review, 3.22.16 to 4.2.3).
    """
    if layer.isEditable():
        return None
    provider = layer.dataProvider()
    if provider is None or not (provider.name() == "memory" or (
            provider.name() == "ogr" and provider.storageType() == "GPKG")):
        return None
    if provider.name() == "memory" and layer.subsetString():
        return None
    bounds = target_geom.boundingBox()
    box = QgsRectangle(bounds.xMinimum() - 0.002, bounds.yMinimum() - 0.002,
                       bounds.xMaximum() + 0.002, bounds.yMaximum() + 0.002)
    if not indexable_box(box):
        return None
    near = layer.getFeatures(QgsFeatureRequest().setFilterRect(box).setNoAttributes())
    for f in sorted(near, key=lambda feature: feature.id(), reverse=True):
        fg = f.geometry()
        # The scan's own test, so W is one of the scan's matches.
        if fg and not fg.isEmpty() and target_geom.distance(fg) < 0.001:
            return None if _holds_a_feature_above(layer, f.id()) else f.id()
    return None


def _holds_a_feature_above(layer, fid):
    """True when ``layer`` holds a feature whose id is above ``fid``.

    On a GeoPackage it is one query on the primary key, the ``fid`` column,
    which SQLite answers from the key; ``$id`` does not compile there and
    reads every row (0.14 ms against 1.5 ms for 1,579 points, 3.44.15). A
    memory layer has no key column and would evaluate ``$id > fid`` feature
    by feature, so its ids are listed in C++ instead (10.8 ms against 16 ms
    for 25,249 points).
    """
    keys = layer.dataProvider().pkAttributeIndexes()
    if layer.dataProvider().name() == "ogr" and len(keys) == 1:
        column = QgsExpression.quotedColumnRef(layer.fields().at(keys[0]).name())
        request = (QgsFeatureRequest().setFilterExpression(f"{column} > {int(fid)}")
                   .setFlags(QgsFeatureRequest.Flag.NoGeometry).setNoAttributes().setLimit(1))
        return any(True for _feature in layer.getFeatures(request))
    return max(layer.allFeatureIds(), default=fid) > fid


__all__ = ['FiberQUndoManager', 'OpType']
