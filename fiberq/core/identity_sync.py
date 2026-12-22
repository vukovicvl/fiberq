"""
FiberQ - Every feature keeps a FiberQ ID of its own when its layer is saved

QGIS's own tools copy a feature's attributes, its ``fiberq_uuid`` with them:
Paste Features (into the same layer or another FiberQ layer) and the new part of
Split Features carry the original's identity, and Add Feature leaves it blank.
Validate rule B4 then reports two features sharing one identity, or one with
none, and anything that names a feature by its identity can no longer tell which
one it means. :class:`IdentitySync` settles it when the layer is saved: the
feature that already had the identity keeps it, and every new feature that
carries a copy, or nothing, gets a new one.

It is a hook of :mod:`fiberq.core.commit_dispatch`, which calls
:meth:`IdentitySync.sweep` from the one ``beforeCommitChanges`` slot every layer
has, with the FiberQ layers whose edit buffers may be written at that moment
(in an automatic transaction group, every FiberQ layer of the transaction). For
each layer, in this order:

1. The features added in this session (less those deleted again), and the saved
   features whose FiberQ ID the user cleared. Nothing else is looked at, so a
   save of attribute edits, of deletes or of the backfill costs nothing. Their
   IDs come from the edit buffer, which holds the current values; in an
   automatic group, where the transaction holds them, from a read of those
   features through the layer.
2. A blank ID, on a new feature or a cleared one, gets a new one.
3. New features of the layer that share one ID: a feature whose delete by a
   FiberQ move the user took back (step 4) keeps it, or else the feature FiberQ
   bound it to, while FiberQ still vouches for it, and the others get new ones.
   A move from an unsaved copy names neither (step 4). When neither is among
   them, step 3 names none of them the original: they keep the ID unless step 5
   finds the original elsewhere, and then they all get new ones.
4. An ID FiberQ vouches for (:func:`~fiberq.utils.uuid_utils.generate_uuid`, or
   a move: :func:`~fiberq.utils.uuid_utils.trust_once`) that no other edit buffer
   holds is kept with no further look, and the trust is used up. An add that can
   wait in an open session binds its ID to the feature that carries it
   (:func:`~fiberq.utils.uuid_utils.bind_carrier`): then only that feature is
   kept so, and only its save uses the move's exemption. A move of a feature
   that was itself an unsaved copy, whose ID FiberQ does not vouch for (the
   move's check), is looked for like any other ID and names no original: not
   the copy it adds, and not a feature its delete brought back. A move stands
   only while the features it deleted stay deleted: one of them that holds the
   ID again, because the user rolled its delete back or undid it, is the
   feature brought back. The sweep reads them while FiberQ vouches for the ID,
   and keeps them past the save of the move's copy, one record per ID that goes
   when a save decides on the feature brought back, so one brought back after
   that save is found too (at most one read of each per save). It is never
   given a new ID, not even beside a saved feature that holds the ID too, the
   moved copy saved before it among them, which rule B4 then reports, and it
   ranks ahead of every other new feature holding the ID. FiberQ stops vouching
   for the ID at the save that decides on the feature brought back or on the
   feature FiberQ bound the ID to; a save of any other new feature holding it
   leaves the trust standing.
5. Any other ID is looked for in the FiberQ layers, through their edit buffers
   (:func:`holders_of`): a feature deleted in an open session holds nothing, one
   added there does. The new feature gets a new ID only when the feature that
   holds it is named its original (below); otherwise it keeps it.
6. The IDs given are written into the layer's edit buffer, each write checked,
   and the layer's line in the "FiberQ UUID" log tab says how many. A new
   feature whose edit-buffer copy has no slot for the column, because the column
   reached the data source during the session, is saved without one, and
   another line there says so (:func:`log_saved_without_id`): the project-open
   backfill gives it one. That line leaves out such a feature when a Cut
   infrastructure cut gave it an ID that the plugin's queue of cut cables
   writes after the save, which says then what became of it
   (:func:`fiberq.core.cut_links.given_after_save`).

**Who is the original.** A saved feature is named the original of the ID it
holds, against any new feature but two: a new feature brought back (step 4) is
never given a new ID, and the feature a FiberQ Undo or Redo puts back is not
checked against the feature at the fid it had before (the move's exemption,
``trust_once``). So when QGIS's Undo brought that saved feature back before
FiberQ put it back again, as after a FiberQ Undo taken back with QGIS's Undo and
then a FiberQ Redo, both keep the ID until FiberQ Undo removes one of them. When
the feature QGIS's Undo brought back is an add still waiting in its session,
FiberQ Redo vouches for neither it nor the feature it puts back beside it:
neither is named the original at the next save, both keep the ID, and FiberQ
Undo, which cannot tell them apart once they are saved, removes neither. Nor
does a later FiberQ Redo vouch for the feature it adds while an earlier re-add
of it still waits there holding the ID: those two keep the ID too, and after the
save FiberQ Undo removes neither. Among new features, the feature brought back
(step 4) is, and then the feature FiberQ bound a still-trusted ID to, in their
own layer (step 3) and in any other: a QGIS copy made before a FiberQ move or
re-add does not take the ID from it. Within one save, a feature a rule named the
original stays named for the layers swept after it, though the trust the rule
used is used up by then. Nothing else names an original, so the sweep never
guesses: two or more new features that no rule tells apart all keep the ID,
whichever was added or saved first, and rule B4 reports them. Edits taken back
with QGIS's Undo or a roll-back in an order FiberQ cannot follow can leave such
a set. A save that leaves new features of other layers holding an ID beside the
one it decided on, with no saved feature holding it, remembers them and the
layer it swept: at their own save no feature saved in between is named the
original against them, and no saved feature of that layer is named the original
of the ID, since either can be the one left beside them. That holds at the next
attempt of a save the data source refused, and when the user has moved one of
them with Cut and Paste since, which gives it another fid. The records go when
the project is cleared, at detach, and past :data:`LEFT_CAP` values, the oldest
first. In an automatic group the new features already have their saved ids, and
the group's save lists every add of the edit session, also the ones an earlier
save of that session stored. So there the sweep keeps, per layer, the features
it settled at an earlier save of the session (from ``editingStarted`` until the
next ``editingStarted``): a settled feature is a saved one. Only a feature the
sweep read is settled. An add that a roll-back took away stays listed but reads
as nothing, and the GeoPackage hands its fid out again to the next new feature,
which is swept as the new feature it is. On QGIS 4.4, when the layer rolled back
is then saved keeping it editable, QGIS's own reads can miss the next new
feature of that layer that gets such a fid: it is saved with the ID it carries,
or with none. No rule goes by the order of fids.

**Another data source.** A holder in a layer of another data source counts as a
copy when layers of more than one data source of the project hold that layer's
FiberQ name: a copy of the layers kept in a database, which the Preview Map
sends into the project under the same names, holds every ID of them. Such a
holder does not count when the layer's own data source holds the ID only once,
the new features step 3 leaves holding it counting as one, so a feature moved
with QGIS's Cut and Paste keeps its ID beside the copy.
Every other layer counts wherever it is stored: a feature pasted into another
file, or into a layer not saved to a file yet, gets an ID of its own.

It never starts, commits or rolls back a session, never writes from any other
signal, and never changes an ID that is there on a feature that is not new.
Buffered transaction groups (QGIS 3.26+) emit no pre-commit signal, so nothing
runs there; it says so once per layer.

The same module holds what other code needs to find the holders of an ID
(:func:`holders_of`, :func:`find_duplicates`, :func:`describe_holders`): an ID
held by two features is ambiguous, and code that keys on IDs skips it and says
which features hold it (validation rule B4 reports them).

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import functools
import os
from collections import OrderedDict, namedtuple
from typing import Dict, List, Optional

from qgis.core import (Qgis, QgsDataSourceUri, QgsExpression, QgsFeatureRequest, QgsMessageLog,
                       QgsProviderRegistry, QgsRectangle, QgsVectorLayer)
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ..i18n import safe_format
from ..models.schema import canonical_layer_name
from ..utils import steady_reads, uuid_utils
from ..utils.commit_window import is_passthrough, uses_buffered_groups
from ..utils.logger import get_logger

logger = get_logger(__name__)

#: What a failed sweep is reported under.
_TITLE = QT_TRANSLATE_NOOP('FiberQIdentity', "FiberQ ID")
_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQIdentity', "feature {fid} kept a copied or blank FiberQ ID: the layer refused a new one")
_MORE = QT_TRANSLATE_NOOP('FiberQIdentity', "{holders} and {count} more")
_FEATURE = QT_TRANSLATE_NOOP('FiberQIdentity', "'{layer}' feature {fid}")

UUID_FIELD = uuid_utils.FIBERQ_UUID_FIELD

#: The log tab the identity backfill already writes to.
LOG_TAG = "FiberQ UUID"

#: Above this many values, the memory provider reads the whole column instead of
#: an IN list: an IN list of 100 cost it 1.4 s, a scan of the column a few ms.
MEMORY_IN_LIMIT = 16

#: Values per IN query on the other providers.
IN_CHUNK = 500

#: A box far from any data: a read of it finds no feature and ends at once.
NOWHERE = QgsRectangle(-1.0e12, -1.0e12, -1.0e12 + 1.0, -1.0e12 + 1.0)

#: One feature that holds an ID: its layer's id and name, and its feature id.
IdentityHolder = namedtuple("IdentityHolder", "layer_id layer_name fid")

#: The most values the sweep remembers new features for that a save left holding
#: one beside another new feature (IdentitySync._left); past it the oldest go.
LEFT_CAP = 10000


def _seniority(fid):
    """The order step 3 reads one edit buffer's new features in: saved ids first, then the earliest temporary id.

    Only an order: no rule of the sweep decides by it.
    """
    return (0, fid) if fid >= 0 else (1, -fid)


def log_saved_without_id(layer_name, count):
    """Say in the "FiberQ UUID" log tab that ``count`` new features of the layer ``layer_name`` are saved without a
    FiberQ ID, their edit-buffer copies having no slot for the column (step 6 of the module docstring)."""
    QgsMessageLog.logMessage(
        f"{layer_name}: {count} feature(s) added before the FiberQ ID column existed are saved without one; they get "
        f"it when the project is next opened.", LOG_TAG, Qgis.MessageLevel.Info)


def _no_slot(feature, index):
    """True when the edit-buffer copy of a new feature has no slot for the column at ``index`` of its layer.

    It has fewer attributes than that; or it was made with fields that lack the
    column (before the column reached the data source) and still has exactly
    those attributes: a column added through the edit buffer widens a new
    feature's attributes, not its fields. The fields are looked at for every
    add, whatever its attribute count: an add made before the column arrived
    can have as many attributes as the layer has fields once an expression field
    was removed from the layer.
    """
    count = feature.attributeCount()
    if index >= count:
        return True
    fields = feature.fields()
    return fields.count() == count and fields.indexOf(UUID_FIELD) < 0 < fields.count()


# --- finding who holds an ID -------------------------------------------------

def followed_layers(project) -> list:
    """The FiberQ layers of ``project``: vector layers whose name the schema resolves."""
    return [layer for layer in project.mapLayers().values()
            if isinstance(layer, QgsVectorLayer) and canonical_layer_name(layer.name()) is not None]


def data_source_key(layer) -> tuple:
    """Where ``layer``'s features are stored, to tell two data sources apart. Never shown.

    A file by its path (a GeoPackage, a shapefile, SQLite), a database by its
    connection and schema, and every memory layer of the session as one.
    """
    provider = layer.providerType()
    if provider == "memory":
        return ("memory",)
    source = layer.source()
    path = ""
    if provider == "ogr":
        path = str(QgsProviderRegistry.instance().decodeUri("ogr", source).get("path") or "")
    elif provider == "spatialite":
        path = QgsDataSourceUri(source).database()
    if path:
        return ("file", os.path.normcase(os.path.abspath(path)))
    if provider in ("postgres", "oracle", "mssql", "hana"):
        uri = QgsDataSourceUri(source)
        return (provider, uri.connectionInfo(False), uri.schema())
    return (provider, source)


def namesake_names(layers, source_of) -> set:
    """The FiberQ names that layers of more than one data source hold, among ``layers``.

    ``source_of(layer)`` tells the data sources apart (:func:`data_source_key`).
    A layer whose name is one of them is a namesake: the Preview Map sends a
    copy of the layers kept in a database into the project under the same
    names, and such a copy holds every ID of the layer it copies.
    """
    sources = {}
    for layer in layers:
        sources.setdefault(canonical_layer_name(layer.name()), set()).add(source_of(layer))
    return {name for name, held in sources.items() if len(held) > 1}


def _read_holders(layer, index, values):
    """``[(fid, value)]`` of each feature of ``layer`` holding one of ``values``, once each.

    In an open transaction (an automatic transaction group whose edit session
    is open) a layer read through OGR keeps the filter of its last read on its
    attributes and counts its features under it: after an IN query it counted
    only the rows the query matched (``featureCount()`` 1 for 3 cables on QGIS
    3.22, 3.40 and 4.4 until the group was saved or rolled back, and on 3.22
    after the rollback too; 1 for 2 cables after Delete selected of a slack
    loop), and a delete in the session did not put it right. So there, once
    the IN query is read and before any row is handed on, the layer is read
    once more with no filter on its attributes, in a box no feature lies in:
    that read finds nothing and takes the IN query's filter off (measured with
    QGIS alone on 3.22, 3.34, 3.40, 3.44, 4.0, 4.2 and 4.4). A layer with no
    geometry can be read in no box (GDAL logs an error), so there it is read
    whole and its values compared here. Inside a steady block
    (:mod:`fiberq.utils.steady_reads`) such a layer is read by feature ID
    instead (:func:`_read_holders_by_id`).
    """
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([index])
    if steady_reads.steadily_read(layer):
        return _read_holders_by_id(layer, index, values, request)
    shared = steady_reads.in_open_transaction(layer)
    if layer.providerType() == "memory":
        whole = len(values) > MEMORY_IN_LIMIT
    else:
        whole = shared and not layer.isSpatial()
    if whole:
        requests = [request]
    else:
        ordered = sorted(values)
        requests = []
        for start in range(0, len(ordered), IN_CHUNK):
            quoted = ", ".join(QgsExpression.quotedValue(v) for v in ordered[start:start + IN_CHUNK])
            requests.append(QgsFeatureRequest(request).setFilterExpression(
                "%s IN (%s)" % (QgsExpression.quotedColumnRef(UUID_FIELD), quoted)))
    seen = set()
    found = []
    for chunk in requests:
        for feature in layer.getFeatures(chunk):
            value = feature.attribute(index)
            if uuid_utils.is_blank(value) or feature.id() in seen:
                continue
            if str(value) in values:
                # Once: on QGIS 3.22 a layer whose automatic group was rolled
                # back lists an add from its file and from its buffer alike.
                seen.add(feature.id())
                found.append((feature.id(), str(value)))
    if shared and not whole:
        for _feature in layer.getFeatures(QgsFeatureRequest().setFilterRect(NOWHERE).setNoAttributes()
                                          .setFlags(QgsFeatureRequest.Flag.NoGeometry)):
            pass
    return found


def _read_holders_by_id(layer, index, values, request):
    """:func:`_read_holders` inside a steady block (:mod:`fiberq.utils.steady_reads`): the column's distinct
    values first, one query of the provider's own, and only when the layer holds one of ``values``, its features
    by ID."""
    held = {str(value) for value in layer.uniqueValues(index) if not uuid_utils.is_blank(value)}
    if not held & set(values):
        return []
    seen = set()
    found = []
    for feature in steady_reads.features(layer, request):
        value = feature.attribute(index)
        if uuid_utils.is_blank(value) or feature.id() in seen:
            continue
        if str(value) in values:
            seen.add(feature.id())
            found.append((feature.id(), str(value)))
    return found


def holders_of(project, uuids, first_layer=None, layers=None, stop=None) -> Dict[str, List[IdentityHolder]]:
    """Every feature that holds each of ``uuids``, read through the edit buffers.

    A feature deleted in an open edit session holds nothing; one added there
    does, with the value it has now. ``layers`` are the layers to read (the
    FiberQ layers of ``project`` by default), ``first_layer`` among them first.
    ``stop(value, holder)`` answering True for a holder found settles that
    value: it is not looked for in the layers after. Blank values are left out;
    a layer without the ``fiberq_uuid`` column holds nothing. One IN query per
    layer (in chunks of 500 values), or on the memory provider, above 16 values,
    one read of the column; through OGR in an open transaction, the IN query and
    one read that finds nothing, or a read of the column on a layer with no
    geometry (:func:`_read_holders`).
    """
    wanted = {str(value) for value in uuids if not uuid_utils.is_blank(value)}
    found = {value: [] for value in wanted}
    candidates = list(layers) if layers is not None else followed_layers(project)
    if first_layer is not None:
        candidates = [first_layer] + [layer for layer in candidates if layer.id() != first_layer.id()]
    open_values = set(wanted)
    for layer in candidates:
        if not open_values:
            break
        index = layer.fields().indexOf(UUID_FIELD)
        if index < 0 or not layer.isValid():
            continue
        settled = set()
        for fid, value in _read_holders(layer, index, open_values):
            holder = IdentityHolder(layer.id(), layer.name(), fid)
            found[value].append(holder)
            if stop is not None and value not in settled and stop(value, holder):
                settled.add(value)
        open_values -= settled
    return found


def find_duplicates(project=None, layers=None) -> Dict[str, List[IdentityHolder]]:
    """The IDs two or more features hold, with their holders: B4's rule, blanks left out.

    One read of the ``fiberq_uuid`` column per layer, through the edit buffers.
    """
    if project is None:
        from qgis.core import QgsProject
        project = QgsProject.instance()
    holders = {}
    for layer in (list(layers) if layers is not None else followed_layers(project)):
        index = layer.fields().indexOf(UUID_FIELD)
        if index < 0 or not layer.isValid():
            continue
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([index])
        seen = set()
        for feature in layer.getFeatures(request):
            value = feature.attribute(index)
            if uuid_utils.is_blank(value) or feature.id() in seen:
                continue
            seen.add(feature.id())
            holders.setdefault(str(value), []).append(IdentityHolder(layer.id(), layer.name(), feature.id()))
    return {value: found for value, found in holders.items() if len(found) > 1}


def describe_holders(holders, limit=3) -> str:
    """The holders of an ID, as a user reads them: "'Aerial cables' feature 1 and 'Aerial cables' feature 4"."""
    named = [safe_format(QCoreApplication.translate('FiberQIdentity', _FEATURE), _FEATURE,
                         layer=holder.layer_name, fid=holder.fid) for holder in holders]
    if len(named) <= limit:
        if len(named) < 2:
            return "".join(named)
        return safe_format(QCoreApplication.translate('FiberQIdentity', "{first} and {last}"),
                           "{first} and {last}", first=", ".join(named[:-1]), last=named[-1])
    return safe_format(QCoreApplication.translate('FiberQIdentity', _MORE), _MORE,
                       holders=", ".join(named[:limit]), count=len(named) - limit)


# --- the hook ------------------------------------------------------------------

class _Save:
    """What one save's sweep shares across the layers it is given."""

    def __init__(self, sync):
        self.sync = sync
        #: value -> (layer id, fid) of the new feature a rule named its original
        #: in this save: FiberQ's own add, kept with no look, the feature FiberQ
        #: bound it to, or the feature brought back. The trust such a decision
        #: used can be gone by the next layer of the save; this is not.
        self.named = {}
        #: value -> (layer id, fid) of a feature a FiberQ move of it deleted that
        #: holds it again, or None: looked up once per value and save
        #: (IdentitySync._restored); and the layer ids of those features.
        self.restored = {}
        self.restored_in = set()
        #: value -> True when a FiberQ move of it came from an unsaved copy and
        #: carries a check (is_checked), read once per value and save, before
        #: the save uses the trust up.
        self.checked = {}
        self._followed = None
        self._unsettled = {}
        self._pending = None
        self._sources = {}
        self._namesakes = None
        self._maps = {}
        #: layer id -> (edit buffer, settled fids) of a layer this save reads
        #: no list of (is_new), taken at its first holder; and (layer id, fid)
        #: -> is_new's answer for that holder.
        self._askers = {}
        self._asked = {}

    def followed(self) -> list:
        """The FiberQ layers with the identity column, read once per save."""
        if self._followed is None:
            self._followed = [layer for layer in followed_layers(self.sync.project)
                              if layer.fields().indexOf(UUID_FIELD) >= 0]
        return self._followed

    def source(self, layer) -> tuple:
        if layer.id() not in self._sources:
            self._sources[layer.id()] = data_source_key(layer)
        return self._sources[layer.id()]

    def is_copy(self, layer) -> bool:
        """True when ``layer``'s FiberQ name is held by layers of more than one data source of the project."""
        if self._namesakes is None:
            self._namesakes = namesake_names(self.followed(), self.source)
        return canonical_layer_name(layer.name()) in self._namesakes

    def maps(self, layer):
        """``(added, changed, deleted)`` of ``layer``'s edit buffer, converted once per save.

        The new features by fid, the changed attribute values by fid, and the
        deleted fids. Read before the sweep writes into that layer; a layer
        swept since then may hold other IDs than its maps say, which only makes
        :meth:`held_elsewhere` answer True more often.
        """
        if layer.id() not in self._maps:
            buffer = layer.editBuffer()
            if buffer is None:
                self._maps[layer.id()] = ({}, {}, set())
            else:
                self._maps[layer.id()] = (buffer.addedFeatures(), buffer.changedAttributeValues(),
                                          set(buffer.deletedFeatureIds()))
        return self._maps[layer.id()]

    def unsettled(self, layer) -> set:
        """The new features of ``layer``'s edit buffer that no earlier save of the session settled."""
        if layer.id() not in self._unsettled:
            self._unsettled[layer.id()] = self.sync._unsettled_adds(layer, self)
        return self._unsettled[layer.id()]

    def is_checked(self, value) -> bool:
        """True when a FiberQ move of ``value`` came from an unsaved copy (``trust_once(..., check=True)``).

        Such a move names no original: neither the copy it adds nor a feature
        its delete brought back. Read once per value and save, so that the
        answer outlives the trust the save uses up.
        """
        if value not in self.checked:
            self.checked[value] = uuid_utils.needs_check(value)
        return self.checked[value]

    def is_new(self, holder) -> bool:
        """True when ``holder`` is one of :meth:`unsettled`'s features; False for a saved or settled one.

        A layer this save sweeps, or read before, answers from its list. Any
        other layer's edit buffer is asked about that one feature
        (``isFeatureAdded``): is_new copies none of that layer's new features,
        though :func:`holders_of` still reads them. That layer's edit buffer and
        settled set are taken once per save, and each holder's answer is kept
        for the rest of the save.
        """
        unsettled = self._unsettled.get(holder.layer_id)
        if unsettled is not None:
            return holder.fid in unsettled
        key = (holder.layer_id, holder.fid)
        answer = self._asked.get(key)
        if answer is None:
            asker = self._askers.get(holder.layer_id)
            if asker is None:
                layer = self.sync.project.mapLayer(holder.layer_id)
                buffer = layer.editBuffer() if isinstance(layer, QgsVectorLayer) else None
                settled = (self.sync._settled.get(holder.layer_id, ())
                           if buffer is not None and is_passthrough(layer) else ())
                asker = self._askers[holder.layer_id] = (buffer, settled)
            buffer, settled = asker
            added = buffer is not None and buffer.isFeatureAdded(holder.fid)
            answer = self._asked[key] = added and holder.fid not in settled
        return answer

    def held_elsewhere(self, value, layer, fid, exempt) -> bool:
        """True when an edit buffer holds ``value`` on a feature other than ``(layer, fid)`` and ``exempt``.

        The buffers are read once per save, at the first call: new features not
        settled yet, and changed IDs. A layer swept since then may have given
        some of them new IDs, which only makes this answer True more often.
        """
        if self._pending is None:
            self._pending = {}
            for other in self.followed():
                if other.editBuffer() is None:
                    continue
                index = other.fields().indexOf(UUID_FIELD)
                _added, changed_values, deleted = self.maps(other)
                changed = {f for f, attributes in changed_values.items() if index in attributes}
                fids = (self.unsettled(other) | changed) - deleted
                for f, current in self.sync._current_values(other, index, fids, self).items():
                    if not uuid_utils.is_blank(current):
                        self._pending.setdefault(str(current), set()).add((other.id(), f))
        for holder in self._pending.get(value, ()):
            if holder == (layer.id(), fid) or (exempt is not None and holder == tuple(exempt)):
                continue
            return True
        return False


class IdentitySync:
    """Gives each new feature of a FiberQ layer its own FiberQ ID when the layer is saved.

    One instance per plugin load, a hook of
    :class:`~fiberq.core.commit_dispatch.CommitDispatch`. :meth:`attach` and
    :meth:`detach` are safe to call twice.
    """

    def __init__(self, project=None):
        self._project = project
        self._attached = False
        #: The project signals connected, as (name, slot), so detach() disconnects exactly those.
        self._project_slots = []
        #: layer id -> the fids of new features settled at an earlier save of the
        #: edit session, in an automatic group (see the module docstring).
        self._settled: Dict[str, set] = {}
        #: layer id -> [(signal name, partial)] connected when a fid was first settled there.
        self._settled_slots: Dict[str, list] = {}
        #: Layer ids already told about buffered transaction groups.
        self._warned_buffered = set()
        #: value -> {(layer id, fid)}: new features a save left holding the value
        #: beside the new feature it decided on, with no rule naming the
        #: original. At their own save a holder saved in between is not named
        #: the original against them (see _senior). Kept past that save, which
        #: the data source can refuse. Oldest values go first past LEFT_CAP.
        self._left = OrderedDict()
        #: value -> the ids of the layers whose save left the value on a new
        #: feature beside those: a saved holder in such a layer is never named
        #: the original of the value, whatever fid the features left beside it
        #: have by now (a cut and paste gives one another). Capped as _left.
        self._left_layers = OrderedDict()
        #: value -> the features a FiberQ move of it deleted, as (layer id,
        #: fid), kept when the save of the move's copy uses the trust up: one
        #: of them that holds the value again later (the user took its delete
        #: back) is still the feature brought back. Dropped when a save decides
        #: on that feature; capped as _left.
        self._gone = OrderedDict()

    @property
    def project(self):
        if self._project is None:
            from qgis.core import QgsProject
            self._project = QgsProject.instance()
        return self._project

    # --- wiring -----------------------------------------------------------

    def attach(self):
        """Watch the project's layers. The commits themselves reach :meth:`sweep` through the dispatcher."""
        if self._attached:
            return
        project = self.project
        for name, slot in (("layersAdded", self._layers_added),
                           ("layersWillBeRemoved", self._layers_will_be_removed),
                           ("cleared", self._project_cleared)):
            getattr(project, name).connect(slot)
            self._project_slots.append((name, slot))
        self._attached = True
        self._layers_added(list(project.mapLayers().values()))

    def detach(self):
        """Disconnect everything; nothing is swept afterwards. Safe to call twice."""
        for layer_id in list(self._settled_slots):
            self._forget_layer(layer_id)
        connected, self._project_slots = self._project_slots, []
        for name, slot in connected:
            try:
                getattr(self.project, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"The FiberQ ID sweep could not leave the project's {name}: {e}")
        self._attached = False
        self._settled.clear()
        self._warned_buffered.clear()
        self._forget_records()

    def _forget_records(self):
        """Empty the records the sweep keeps across saves of a project: _left, _left_layers and _gone."""
        self._left.clear()
        self._left_layers.clear()
        self._gone.clear()

    def _project_cleared(self, *_signal_extras):
        """The project was closed or another one opened: its features' records mean nothing now."""
        try:
            self._forget_records()
        except Exception as e:
            logger.warning(f"The FiberQ ID sweep could not empty its records of the project: {e}")

    def _layers_added(self, layers):
        try:
            if not uses_buffered_groups(self.project):
                return
            for layer in layers or []:
                if not isinstance(layer, QgsVectorLayer) or canonical_layer_name(layer.name()) is None:
                    continue
                if layer.id() in self._warned_buffered:
                    continue
                self._warned_buffered.add(layer.id())
                logger.warning(
                    f"{layer.name()}: the project saves through buffered transaction groups, which emit no "
                    "pre-commit signal, so a feature copied, split or added there keeps the copied or blank "
                    "FiberQ ID it has: a blank one is filled when the project is next opened, and Validate "
                    "rule B4 reports a copied one.")
        except Exception as e:
            logger.warning(f"The FiberQ ID sweep could not look at the layers added: {e}")

    def _layers_will_be_removed(self, payload):
        """``layersWillBeRemoved`` carries layer ids; its overload carries layers."""
        for item in payload or []:
            try:
                layer_id = item if isinstance(item, str) else item.id()
            except (AttributeError, RuntimeError) as e:
                logger.warning(f"The FiberQ ID sweep could not identify a layer being removed: {e}")
                continue
            self._forget_layer(layer_id)
            self._warned_buffered.discard(layer_id)

    def _forget_layer(self, layer_id):
        """Drop a layer's settled features and disconnect what was connected for them."""
        self._settled.pop(layer_id, None)
        slots = self._settled_slots.pop(layer_id, [])
        if not slots:
            return
        try:
            layer = self.project.mapLayer(layer_id)
        except RuntimeError as e:
            logger.warning(f"The FiberQ ID sweep could not reach layer {layer_id}: {e}")
            return
        if layer is None:
            return  # deleted, and its connections with it
        for name, slot in slots:
            try:
                getattr(layer, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"The FiberQ ID sweep was not connected to {name} of layer {layer_id}: {e}")

    def _settle(self, layer, fids):
        """Record ``fids`` as settled for the rest of ``layer``'s edit session (automatic groups).

        The first fid settled in a layer connects its ``editingStarted``, the
        one signal that starts the session over. A roll-back that keeps the
        layer editable is not one: it fires ``editingStopped`` all the same
        (measured), and what it leaves listed is not settled by it either (the
        module docstring says why).
        """
        if not fids:
            return
        layer_id = layer.id()
        self._settled.setdefault(layer_id, set()).update(fids)
        if layer_id in self._settled_slots:
            return
        slot = functools.partial(self._editing_started, layer_id)
        layer.editingStarted.connect(slot)
        self._settled_slots[layer_id] = [("editingStarted", slot)]

    def _editing_started(self, layer_id, *_signal_extras):
        """A new edit session: nothing in it is settled yet."""
        try:
            self._forget_layer(layer_id)
        except Exception as e:
            logger.warning(f"The FiberQ ID sweep could not start over on layer {layer_id}: {e}")

    # --- the sweep --------------------------------------------------------

    @staticmethod
    def title() -> str:
        """The operation a failed sweep is reported under, in the user's language."""
        return QCoreApplication.translate('FiberQIdentity', _TITLE)

    def sweep(self, layers, errors=None) -> int:
        """Give each new feature of ``layers`` its own FiberQ ID; how many were given.

        Called by :mod:`fiberq.core.commit_dispatch` from inside the commit, with
        the FiberQ layers whose buffers may be written now. A layer without the
        ``fiberq_uuid`` column is left alone. A refused write goes to ``errors``.
        """
        if not self._attached:
            return 0
        save = _Save(self)
        stamped = 0
        for layer in layers:
            if layer.fields().indexOf(UUID_FIELD) >= 0:
                stamped += self._sweep(layer, save, errors)
        return stamped

    def _unsettled_adds(self, layer, save) -> set:
        """The fids of ``layer``'s new features, less the deleted and, in an automatic group, the settled ones."""
        if layer.editBuffer() is None:
            return set()
        added, _changed, deleted = save.maps(layer)
        adds = set(added.keys()) - deleted
        if is_passthrough(layer):
            adds -= self._settled.get(layer.id(), set())
        return adds

    @staticmethod
    def _current_values(layer, index, fids, save=None) -> dict:
        """``{fid: value}`` of ``fids`` as they are now; a fid that no longer resolves is left out.

        An ordinary edit buffer holds the current value of each new feature and
        of each changed one, so they are taken from its maps (``save``'s): a
        FiberQ placement costs no read of the layer. In an automatic group the
        transaction holds the current values, and the buffer lists adds a
        roll-back took away, so those fids are read through the layer; and so is
        a fid the maps do not hold, or whose feature has fewer attributes than
        ``index`` (a column added to the data source during the session). Such a
        feature reads as blank where the read still has no slot for the column
        (QGIS 3.22 hands it back as the edit buffer holds it).
        """
        if not fids:
            return {}
        values, rest = {}, sorted(fids)
        if save is not None and not is_passthrough(layer):
            added, changed, _deleted = save.maps(layer)
            rest = []
            for fid in fids:
                feature = added.get(fid)
                if feature is not None and index < feature.attributeCount():
                    values[fid] = feature.attribute(index)
                elif fid in changed and index in changed[fid]:
                    values[fid] = changed[fid][index]
                else:
                    rest.append(fid)
            if not rest:
                return values
        request = (QgsFeatureRequest().setFilterFids(sorted(rest))
                   .setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([index]))
        values.update({feature.id(): feature.attribute(index) if index < feature.attributeCount() else None
                       for feature in layer.getFeatures(request)})
        return values

    def _sweep(self, layer, save, errors) -> int:
        """One layer of the sweep (steps 1 to 6 of the module docstring)."""
        buffer = layer.editBuffer()
        if buffer is None:
            return 0
        index = layer.fields().indexOf(UUID_FIELD)
        passthrough = is_passthrough(layer)
        adds = save.unsettled(layer)
        added, changed, deleted = save.maps(layer)
        # A cleared ID on a feature that is not new: the edit buffer's own value
        # first, so that a save of attribute edits reads nothing.
        cleared = {fid for fid, attributes in changed.items()
                   if index in attributes and uuid_utils.is_blank(attributes[index])}
        cleared -= adds | deleted
        if not adds and not cleared:
            return 0
        values = self._current_values(layer, index, adds | cleared, save)
        new = sum(1 for fid in values if fid in adds)
        # A new feature whose edit-buffer copy has no slot for the column (it
        # reached the data source during the session): QGIS takes a write there
        # and drops it, so the feature is saved without an ID this time. In an
        # automatic group the write goes to the data source and is kept.
        short = set() if passthrough else {fid for fid in adds if fid in added and _no_slot(added[fid], index)}

        # Steps 2 and 3: blanks, and the copies among this layer's own new
        # features. A feature whose delete by a FiberQ move the user took back
        # (step 4) keeps a shared ID, or else the feature FiberQ bound a
        # still-trusted ID to, and the others get new ones: a QGIS copy made
        # before a FiberQ move or re-add into this layer does not take the ID
        # from the feature FiberQ added with it, nor from the one brought back.
        # With neither among them, the others ("twins") share the first one's
        # fate in step 5. A move from an unsaved copy (its check) names neither.
        # A key in which no feature of this layer can differ is left constant:
        # sources kept past a move's save count only for the IDs they are kept
        # for, so a save after the move asks the features of other IDs nothing.
        kept = bool(self._gone) and any(str(value) in self._gone for value in values.values())
        restoring = uuid_utils.has_deleted_sources() or layer.id() in save.restored_in or kept
        binding = uuid_utils.binds_in(layer.id())
        named = {}

        def rank(fid):
            """Step 3's order of the new feature ``fid``: 0 brought back, 1 the carrier, 2 neither."""
            value, here = values[fid], (layer.id(), fid)
            named[fid] = 2
            if not uuid_utils.is_blank(value) and not save.is_checked(str(value)):
                if restoring and self._restored(str(value), save) == here:
                    named[fid] = 0
                elif binding and uuid_utils.carrier(value) == here:
                    named[fid] = 1
            return (named[fid],) + _seniority(fid)

        order = sorted(values, key=rank if restoring or binding else _seniority)
        stamps = {}
        candidates = {}
        twins = {}
        for fid in order:
            if fid in short:
                continue
            value = values[fid]
            if uuid_utils.is_blank(value):
                stamps[fid] = uuid_utils.fresh_uuid()
            elif fid in adds:
                key = str(value)
                first = candidates.get(key)
                if first is None:
                    candidates[key] = fid
                elif named.get(first, 2) < 2:
                    stamps[fid] = uuid_utils.fresh_uuid()
                else:
                    twins.setdefault(key, []).append(fid)
        written = self._stamp(layer, index, stamps, errors)

        # Steps 4 and 5: each remaining value against the rest of the project.
        # A value whose original is named elsewhere is lost by its twins too.
        restamps = {}
        for value in self._losers(layer, candidates, save):
            for fid in [candidates[value]] + twins.get(value, []):
                restamps[fid] = uuid_utils.fresh_uuid()
        written += self._stamp(layer, index, restamps, errors)

        if passthrough:
            # Only the adds read now: one a roll-back took away reads as
            # nothing, and its fid may come back on the next new feature.
            self._settle(layer, {fid for fid in adds if fid in values})
        if short:
            # The part a cut kept of such a line gets the ID the cut gave it after the save, and the Cut's queue
            # says then what became of it. Imported here: cut_links imports this module.
            from .cut_links import given_after_save
            short = short - given_after_save(layer, short)
        if short:
            log_saved_without_id(layer.name(), len(short))
        if written:
            QgsMessageLog.logMessage(
                f"{layer.name()}: gave {written} feature(s) their own FiberQ ID (copies or split parts of "
                f"existing features, features added without one, or IDs that were cleared).",
                LOG_TAG, Qgis.MessageLevel.Info)
        logger.debug(f"FiberQ ID sweep of {layer.name()}: {new} new feature(s), "
                     f"{len(cleared)} cleared, {written} given")
        return written

    def _stamp(self, layer, index, stamps, errors) -> int:
        """Write each new ID into ``layer``'s edit buffer; how many it took. A refusal goes to ``errors``."""
        written = 0
        for fid, value in sorted(stamps.items()):
            if layer.changeAttributeValue(fid, index, value):
                written += 1
                continue
            problem = safe_format(QCoreApplication.translate('FiberQIdentity', _REFUSED), _REFUSED, fid=fid)
            if errors is not None:
                errors.add(layer.name(), problem)
            else:
                logger.warning(f"{layer.name()}: {problem}")
        return written

    def _losers(self, layer, candidates, save) -> set:
        """The values of ``candidates`` ({value: fid}) whose original a feature elsewhere is named (:meth:`_senior`)."""
        open_values = {}
        # The values a feature brought back or a trust bears on. For the others
        # _senior needs no look at the registry.
        ruled = set()
        # Whether a value can have a feature brought back in this save; when
        # none can, _restored is not called for it: a value with no deleted
        # source has none unless sources were kept for it, or it was looked up.
        deleted = uuid_utils.has_deleted_sources()
        restoring = deleted or bool(self._gone) or bool(save.restored)
        layer_id = layer.id()
        for value, fid in candidates.items():
            here = (layer_id, fid)
            # FiberQ vouches only for the feature it bound the value to, when it
            # bound one: a QGIS copy of that feature carries the value too.
            bound = uuid_utils.carrier(value)
            mine = bound is None or bound == here
            # Read before anything below forgets the trust, which carries it.
            checked = save.is_checked(value)
            looked = restoring and (deleted or value in self._gone or value in save.restored)
            restored = self._restored(value, save) if looked else None
            if restored is not None and (mine or restored == here):
                # A feature a move of the ID deleted holds it again: the user
                # took the delete back (a roll-back, QGIS's Undo), so the move
                # did not happen. When this save decides on the feature FiberQ
                # bound the ID to, or on the feature brought back itself, FiberQ
                # stops vouching for the ID. A save of another new feature
                # holding it leaves the trust to those two: the user may still
                # redo the delete, and the move stands again. In this save the
                # feature brought back ranks first among the new features
                # holding the ID either way (_senior).
                uuid_utils.forget_trusted(value)
            exempt = uuid_utils.moving_from(value) if mine else None
            trusted = uuid_utils.is_trusted(value)
            vouched = mine and trusted and not uuid_utils.needs_check(value)
            if vouched and not save.held_elsewhere(value, layer, fid, exempt):
                # Step 4: FiberQ's own, held nowhere else. The move's sources
                # outlive the trust, for a later save that finds one back.
                self._remember_sources(value)
                uuid_utils.take_trusted(value)
                save.named[value] = here
                continue
            # A rule names the new feature itself the original: it is the
            # feature brought back, or the one FiberQ bound the ID to. A move
            # from an unsaved copy (its check) names neither.
            own = (restored == here or (bound == here and trusted)) and not checked
            open_values[value] = (fid, exempt, mine, own, restored == here)
            if restored is not None or trusted:
                ruled.add(value)
        if not open_values:
            return set()

        def counted(value, holder):
            fid, exempt = open_values[value][:2]
            if holder.layer_id == layer_id and holder.fid == fid:
                return False                            # the new feature itself
            return exempt is None or (holder.layer_id, holder.fid) != tuple(exempt)

        def senior(value, holder):
            return counted(value, holder) and self._senior(holder, (layer_id, open_values[value][0]), value,
                                                           save, value in ruled)

        def twin(holder):
            """Another new feature of this layer: step 3 left it the value's fate (a twin)."""
            return holder.layer_id == layer_id and save.is_new(holder)

        # A layer of another data source whose FiberQ name another data source
        # also holds is a copy (the module docstring): read only when the
        # layer's own data source holds the value more than once.
        own_source = save.source(layer)
        near = [other for other in save.followed() if save.source(other) == own_source or not save.is_copy(other)]
        far = [other for other in save.followed() if save.source(other) != own_source and save.is_copy(other)]
        losers = set()
        wider = []
        found = holders_of(self.project, list(open_values), first_layer=layer, layers=near, stop=senior)
        holders = {value: [holder for holder in found.get(value, []) if counted(value, holder)]
                   for value in open_values}
        for value in open_values:
            if any(senior(value, holder) for holder in holders[value]):
                losers.add(value)
            elif any(not twin(holder) for holder in holders[value]):
                # Its own data source holds it more than once, so the holders
                # in the copies count too. The twins count as one with the new
                # feature: a copy elsewhere does not take the ID from all of
                # them.
                wider.append(value)
        if wider and far:
            found = holders_of(self.project, wider, layers=far, stop=senior)
            for value in wider:
                elsewhere = [holder for holder in found.get(value, []) if counted(value, holder)]
                holders[value].extend(elsewhere)
                if any(senior(value, holder) for holder in elsewhere):
                    losers.add(value)
        for value, (fid, _exempt, _mine, own, back) in open_values.items():
            if value in losers:
                continue
            here = (layer_id, fid)
            if own:
                save.named[value] = here
                if back:
                    self._gone.pop(value, None)         # decided on the feature brought back
                else:
                    self._remember_sources(value)       # the carrier's save
                continue
            # No rule named the original: the other new features holding the
            # value keep it too, also at their own save after this one, which
            # cannot tell a feature saved in between from them. A saved holder
            # among them can still be named the original there: no record.
            others = {(holder.layer_id, holder.fid) for holder in holders[value]
                      if holder.layer_id != layer_id and save.is_new(holder)}
            if others and all(save.is_new(holder) for holder in holders[value]):
                self._remember_left(value, others, layer_id)
        # Step 6 of the design: an ID decided here for the feature FiberQ bound
        # it to, or for any feature when it bound it to none, is no longer
        # FiberQ's to vouch for. One decided for a copy stays vouched for until
        # the save of the feature that carries it.
        uuid_utils.forget_trusted([value for value, entry in open_values.items() if entry[2]])
        return losers

    def _remember_left(self, value, features, layer_id):
        """Record ``features`` ({(layer id, fid)}) as left holding ``value`` beside the new feature of ``layer_id``.

        With no original named (``_left``, ``_left_layers``). The records go
        only past LEFT_CAP, at detach and when the project is cleared: a save
        the data source refuses is tried again with them.
        """
        _capped(self._left, value, set).update(features)
        _capped(self._left_layers, value, set).add(layer_id)

    def _remember_sources(self, value):
        """Keep the features FiberQ's move of ``value`` deleted (``_gone``) before its save uses up the trust.

        Its deleted sources and the feature the move took the value from, if
        any: a value FiberQ made has none and records nothing.
        """
        sources = tuple(tuple(source) for source in uuid_utils.deleted_sources(value))
        moved = uuid_utils.moving_from(value)
        if moved is not None and tuple(moved) not in sources:
            sources += (tuple(moved),)
        if sources:
            _capped(self._gone, value, tuple)
            self._gone[value] = sources

    def settled(self, layer, fid) -> bool:
        """True when a save of ``layer``'s open edit session in an automatic transaction group stored its add
        ``fid``: the session's edit buffer still lists the add, but the feature is a saved one (:meth:`_settle`)."""
        return is_passthrough(layer) and fid in self._settled.get(layer.id(), ())

    def leaves_open(self, value) -> bool:
        """True when what the sweep keeps of earlier saves can leave ``value`` on a new feature beside a saved one.

        An earlier save left the value on new features beside one another with
        no original named (``_left_layers``), or a feature a FiberQ move of it
        deleted holds it again, the feature brought back (the sources
        :meth:`_restored` reads, each read once). A saved feature holding the
        value is then not always named its original at the next save. A value
        the sweep keeps nothing of, and no move waits on, costs no read.
        """
        value = str(value)
        if value in self._left_layers:
            return True
        sources = tuple(uuid_utils.deleted_sources(value)) + self._gone.get(value, ())
        return any(self._source_holds(value, source) for source in dict.fromkeys(tuple(s) for s in sources))

    def _restored(self, value, save):
        """The feature a FiberQ move of ``value`` deleted that holds it again, as ``(layer id, fid)``, or None.

        Its delete was rolled back or undone, so the move did not happen. Looked
        up for any new feature that holds the value, once per value and save,
        with at most one read per such feature: the move's sources while
        FiberQ vouches for the value
        (:func:`~fiberq.utils.uuid_utils.deleted_sources`), and the ones kept
        past the save of the move's copy (``_gone``). The save of an unsaved
        one's own layer looks it up before its commit gives it its saved fid.
        A value FiberQ made costs nothing, and so does every value while no
        move waits on a deleted feature and none was kept.
        """
        if value in save.restored:
            return save.restored[value]
        if not uuid_utils.has_deleted_sources() and not self._gone:
            return None
        found = None
        sources = tuple(uuid_utils.deleted_sources(value)) + self._gone.get(value, ())
        for source in dict.fromkeys(tuple(source) for source in sources):
            if self._source_holds(value, source):
                found = (str(source[0]), int(source[1]))
                save.restored_in.add(found[0])
                break
        save.restored[value] = found
        return found

    def _source_holds(self, value, source) -> bool:
        """True when the feature ``source``, as ``(layer id, fid)``, holds ``value`` now, read through its layer."""
        other = self.project.mapLayer(source[0])
        if not isinstance(other, QgsVectorLayer) or not other.isValid():
            return False
        index = other.fields().indexOf(UUID_FIELD)
        if index < 0:
            return False
        request = (QgsFeatureRequest(int(source[1])).setFlags(QgsFeatureRequest.Flag.NoGeometry)
                   .setSubsetOfAttributes([index]))
        for feature in other.getFeatures(request):
            current = feature.attribute(index)
            return not uuid_utils.is_blank(current) and str(current) == str(value)
        return False

    def _senior(self, holder, here, value, save, ruled=True) -> bool:
        """True when ``holder`` is named the original of ``value`` against the new feature ``here`` = (layer id, fid).

        A saved feature is (or one an earlier save of the session settled),
        unless an earlier save left new features holding the value beside one
        another with no original named: then a holder saved in between is not
        named the original against ``here`` when ``here`` is one of them
        (``_left``), or when the holder's layer is the one that save swept
        (``_left_layers``): the holder can be one of them, saved since, and a
        cut and paste can have given ``here`` another fid. Among new features,
        the one a rule named the original earlier in this save is
        (``save.named``), and so are the feature brought back and the feature
        FiberQ bound a still-trusted ID to, unless the move came from an
        unsaved copy (its check). The feature brought back is never given a new
        ID: against it nothing is the original, not even a saved feature, and
        rule B4 reports the pair. Between new features that no rule tells
        apart this answers False both ways, so each keeps the ID: the sweep
        does not guess. ``ruled`` is False when no feature brought back and no
        trust bears on ``value``; the registry is then not read.
        """
        new = save.is_new(holder)
        if new and holder.layer_id == here[0]:
            return False      # another new feature of this layer: step 3 named the original, or none
        restored = save.restored.get(value) if ruled else None
        if restored == here:
            return False      # the new feature is the one brought back
        if not new:
            # A saved feature, unless this save cannot tell it from a new
            # feature left beside this one, saved since.
            left = self._left.get(value)
            if left is not None and here in left:
                return False
            return holder.layer_id not in self._left_layers.get(value, ())
        holder_key = (holder.layer_id, holder.fid)
        if save.named.get(value) == holder_key:
            return True       # named the original by a rule earlier in this save
        if not ruled or save.is_checked(value):
            return False      # no rule bears on the value, or the move came from an unsaved copy
        if restored == holder_key:
            return True       # the feature brought back, against any other new feature
        # In both modes the feature FiberQ bound a still-trusted ID to is the
        # original against any other new feature, whichever was added first: a
        # QGIS copy made before a FiberQ move or re-add does not take the ID.
        return uuid_utils.carrier(value) == holder_key


def _capped(record, value, make):
    """``record[value]``, made with ``make()`` when missing; the oldest values of ``record`` go past LEFT_CAP."""
    entry = record.get(value)
    if entry is None:
        entry = record[value] = make()
        while len(record) > LEFT_CAP:
            record.popitem(last=False)
    return entry


def install(project=None) -> Optional[IdentitySync]:
    """Build and attach an :class:`IdentitySync`, or return None if it cannot."""
    try:
        sync = IdentitySync(project)
        sync.attach()
        return sync
    except Exception as e:
        logger.warning(f"Copies and new features will not get their own FiberQ ID this session: {e}")
        return None
