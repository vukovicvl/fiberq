"""
FiberQ - Which cable a slack loop or a fibre break belongs to

A slack loop (an Optical slack feature) and a fibre break (a Fiber break
feature) name their cable twice:

* by the cable's layer and feature number, ``cable_layer_id`` and ``cable_fid``
  (the pair, ``kabl_layer_id`` and ``kabl_fid`` on a project from before 1.0);
* by the cable's FiberQ ID, ``cable_uuid`` ("Cable FiberQ UUID"), a column the
  project-open step adds to GeoPackage and memory layers and FiberQ's own new
  layers carry (:func:`ensure_link_field`).

The pair is local to one project and one edit session: a layer removed and
added again, Save all, and a cable saved from an edit buffer give the cable
another layer id or feature number. The FiberQ ID stays with the cable.

**Which cable a row names** (:class:`CableIndex`, :func:`resolve_links`).
A row with a Cable FiberQ UUID names a cable that holds that ID, looked for in
the cable layers through their edit buffers:

1. Holders in "near" cable layers first, all holders only when near ones hold
   none. Near is a cable layer in the row's own data source, or one whose
   FiberQ name no other data source holds; the others are namesake copies,
   such as the copy of the cables the Preview Map sends into the project from
   a database (:func:`fiberq.core.identity_sync.namesake_names`). The row's
   own data source is its layer's, when a cable layer is stored there; else
   the data source of the cable layer its pair names (a memory slack layer
   beside GeoPackage cables), when that layer is in the project; else there is
   none, and every holder counts.
2. The holder the pair names, if the pair names one; else the one holder;
   else none: the ID is ambiguous, and the row is left as it is.
3. No holder at all: the cable is gone. The pair is not used instead, since
   after Save all or a re-added layer it can name another cable.

A row with no Cable FiberQ UUID names the cable its pair names, as before
1.8.0. Nothing guesses: a row whose cable cannot be named is left as it is,
and Validate's rules B1 and B2 report it.

**Writing a link** (:func:`write_link`). FiberQ's tools write the pair, and
the cable's FiberQ ID when that ID names the cable alone: one holder among the
near cable layers, or an ID FiberQ made for that very feature. A cable still
waiting in an edit session (an add not saved yet, or in an automatic
transaction group, an add of the open session) is looked at first:

* with no FiberQ ID, it gets one of its own (``generate_uuid``) in an edit
  command of the open session, bound to it (``bind_carrier``), and the link
  carries both;
* with an ID bound to it, or one no other feature holds (a cable moved with
  QGIS's Cut and Paste), the link carries both;
* with an ID a saved feature also holds (the new part of a Split), it gets an
  ID of its own as above, except in an automatic transaction group, where the
  FiberQ ID sweep decides at the save and the link carries only the pair;
* with an ID only other unsaved features hold, the link carries only the
  pair: no rule names the original.

A saved cable is never given another ID here. The ID given to a waiting cable
is an edit of the cable layer's open session: QGIS's Undo on that layer takes
it back once it reaches that edit (Place slack's writes of the cable's slack
total come after it), the cable then gets another ID at its save, and the loop
names a cable that is gone, as before 1.8.0 (B1).

**Keeping links** (:func:`keep_links_in_buffer`, run by
:class:`fiberq.core.link_sync.LinkSync` when a slack or break layer is saved).
The rows added or edited in the session are read through the layer and only a
row that disagrees with its cable is written:

* an added row with a pair and no Cable FiberQ UUID gets its cable's ID;
* an added row with a Cable FiberQ UUID whose pair is blank or names another
  feature gets the pair of the cable the ID names (a saved feature number
  only);
* a saved row whose pair was edited, and not its Cable FiberQ UUID, gets its
  new cable's ID, or a blank one where that cable cannot be named by its ID;
* a saved row whose Cable FiberQ UUID was edited gets the pair of the cable
  the ID names.

Values are compared through :func:`same_link`: blanks are equal, layer ids and
IDs compare as text, and feature numbers as integers (3, 3.0 and '3' are
one). A feature number that is no integer is reported and never overwritten.
In an automatic transaction group the edit buffer lists every add and edit of
the session at each save, so the hook keeps each row as it left it, and a row
unchanged since then is not looked at again.

**Slack totals** (:func:`slack_layers_of`, :func:`rows_of_cable`). A cable's
slack is the sum of the loops that name it in the slack layers of its own data
source, plus the layer the slack tools write to when it is there, when it is
not a namesake copy, or when that data source has no slack layer.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

from collections import namedtuple

from qgis.core import QgsExpression, QgsFeatureRequest, QgsProject, QgsVectorLayer, QgsWkbTypes
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ..i18n import safe_format
from ..models.schema import canonical_layer_name
from ..utils import uuid_utils
from ..utils.commit_window import is_passthrough
from ..utils.compat import FieldType, new_field
from ..utils.errors import OperationErrors, add_columns
from ..utils.logger import get_logger
from . import interchange_fields as fm
from .identity_sync import (IdentityHolder, data_source_key, followed_layers, holders_of,
                            namesake_names)

logger = get_logger(__name__)

#: The column a slack loop or a fibre break keeps its cable's FiberQ ID in, and its alias.
CABLE_UUID_FIELD = fm.CABLE_REFERENCE_FIELD
CABLE_UUID_ALIAS = "Cable FiberQ UUID"

UUID_FIELD = uuid_utils.FIBERQ_UUID_FIELD

#: The FiberQ names of the cable layers, and of the layers whose rows name a cable.
CABLE_LAYER_NAMES = ("Aerial cables", "Underground cables")
LINK_LAYER_NAMES = ("Optical slack", "Fiber break")
SLACK_LAYER_NAME = "Optical slack"

#: The columns of a link layer: ``uuid`` is ``cable_uuid`` or '', the pair its two columns or ''.
LinkFields = namedtuple("LinkFields", "uuid layer_id fid")

#: Which cable a row names. ``status`` is one of the names below; ``holder`` is the cable, as an
#: :class:`~fiberq.core.identity_sync.IdentityHolder`, when ``status`` is OK; ``holders`` the cables its
#: FiberQ ID was looked for among.
Resolution = namedtuple("Resolution", "status holder holders")

OK = "ok"
UNLINKED = "unlinked"
GONE = "gone"
AMBIGUOUS = "ambiguous"
NO_LAYER = "no_layer"
NO_FEATURE = "no_feature"
NOT_CABLE = "not_cable"

#: What ``_fid`` answers for a feature number that is no whole number.
_REFUSED = object()

_STAMP = QT_TRANSLATE_NOOP('FiberQLinks', "FiberQ ID")
_STAMP_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQLinks', "feature {fid} would not take a FiberQ ID of its own, so the link names it by its number only")
_NOT_A_NUMBER = QT_TRANSLATE_NOOP(
    'FiberQLinks', "feature {fid}: its cable feature number {value} is not a whole number, so it was left as it is")
_WRITE_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQLinks', "feature {fid} would not take its cable reference")


# --- values ------------------------------------------------------------------

def _text(value) -> str:
    """A layer id or a FiberQ ID as text, stripped; '' for a blank value."""
    if uuid_utils.is_blank(value):
        return ""
    return str(value).strip()


def _fid(value):
    """A feature number as an int: None for a blank value, ``_REFUSED`` for one that is no whole number."""
    if uuid_utils.is_blank(value):
        return None
    if isinstance(value, bool):
        return _REFUSED
    if isinstance(value, float):
        return int(value) if value.is_integer() else _REFUSED
    try:
        return int(value)
    except (TypeError, ValueError):
        text = str(value).strip()       # '3.0', or a float in a text column
    try:
        number = float(text)
    except (TypeError, ValueError):
        return _REFUSED
    return int(number) if number.is_integer() else _REFUSED


def same_link(a, b) -> bool:
    """True when two cable references, each ``(cable layer id, cable fid, cable FiberQ ID)``, are the same.

    Two blank values are equal; layer ids and FiberQ IDs compare as stripped
    text, feature numbers as whole numbers (3, 3.0, '3' and '3.0' are equal).
    A feature number that is no whole number (3.5, '3.5', 'x') equals nothing,
    not even itself: a caller reports such a row and leaves it as it is.
    """
    first, second = _fid(a[1]), _fid(b[1])
    if first is _REFUSED or second is _REFUSED:
        return False
    return _text(a[0]) == _text(b[0]) and first == second and _text(a[2]) == _text(b[2])


def _names(holder, layer_id, fid) -> bool:
    """True when the pair ``(layer_id, fid)`` names ``holder``; a blank pair names nothing."""
    return same_link((holder.layer_id, holder.fid, None), (layer_id, fid, None))


def _left(row) -> tuple:
    """``row``, a ``(cable layer id, cable fid, cable FiberQ ID)`` read through a layer, as plain values.

    A feature number that is no whole number is kept as its text, so a later
    save can tell that it did not change.
    """
    number = _fid(row[1])
    if number is _REFUSED:
        number = str(row[1]).strip()
    return (_text(row[0]), number, _text(row[2]))


def _unchanged(row, before) -> bool:
    """True when ``row`` is still as ``before``, a row as :func:`_left` gives it."""
    if same_link(row, before):
        return True
    if _fid(row[1]) is not _REFUSED or str(row[1]).strip() != before[1]:
        return False
    return same_link((row[0], None, row[2]), (before[0], None, before[2]))


# --- layers ------------------------------------------------------------------

def _is_line(layer) -> bool:
    return layer.geometryType() == QgsWkbTypes.GeometryType.LineGeometry


def _is_point(layer) -> bool:
    return layer.geometryType() == QgsWkbTypes.GeometryType.PointGeometry


def _fiberq_layer(layer, names, shape) -> bool:
    """True for a valid vector layer whose geometry ``shape`` accepts and whose FiberQ name is one of ``names``."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or not shape(layer):
        return False
    return canonical_layer_name(layer.name()) in names


def cable_layers(project) -> list:
    """The valid line layers of ``project`` whose FiberQ name is Aerial cables or Underground cables."""
    return [layer for layer in project.mapLayers().values() if _fiberq_layer(layer, CABLE_LAYER_NAMES, _is_line)]


def is_link_layer(layer) -> bool:
    """True for a valid point layer whose FiberQ name is Optical slack or Fiber break, judged now."""
    return _fiberq_layer(layer, LINK_LAYER_NAMES, _is_point)


def link_layers(project) -> list:
    """The point layers of ``project`` whose FiberQ name is Optical slack or Fiber break."""
    return [layer for layer in project.mapLayers().values() if is_link_layer(layer)]


def link_fields(layer) -> LinkFields:
    """The cable reference columns of ``layer``: '' for one it does not have; the pair both or neither."""
    names = layer.fields().names()
    layer_id, fid = fm.cable_link_fields(names)
    return LinkFields(CABLE_UUID_FIELD if CABLE_UUID_FIELD in names else "", layer_id, fid)


def ensure_link_field(layer) -> bool:
    """True when ``layer``'s data source has the ``cable_uuid`` column, added here when it can be.

    Only on a file or a memory layer: a database table is never altered when a
    project is opened. Straight to the provider, as
    :func:`~fiberq.utils.uuid_utils.ensure_uuid_field` adds its column, so no
    session is started or committed. A layer being edited is left for the next
    open: a column added there would join the user's open session. Each
    refusal is one WARNING in the log, never a message: the layer keeps naming
    its cables by the pair alone.
    """
    if not isinstance(layer, QgsVectorLayer):
        return False
    try:
        provider = layer.dataProvider()
        if provider is None:
            return False
        if provider.fields().indexOf(CABLE_UUID_FIELD) < 0:
            if layer.providerType() not in ("ogr", "memory"):
                return False
            if layer.editBuffer() is not None:
                logger.warning(f"'{layer.name()}' is being edited, so its {CABLE_UUID_FIELD} column is added "
                               f"when the project is next opened")
                return False
            log_only = OperationErrors(f"Adding the {CABLE_UUID_FIELD} column")
            if not add_columns(layer, [new_field(CABLE_UUID_FIELD, FieldType.String)], log_only):
                return False
            if provider.fields().indexOf(CABLE_UUID_FIELD) < 0:
                logger.warning(f"'{layer.name()}' did not keep its new {CABLE_UUID_FIELD} column")
                return False
        index = layer.fields().indexOf(CABLE_UUID_FIELD)
        if index >= 0 and layer.attributeAlias(index) != CABLE_UUID_ALIAS:
            layer.setFieldAlias(index, CABLE_UUID_ALIAS)
    except RuntimeError as exc:
        # A layer whose C++ object is already gone.
        logger.warning(f"could not check the {CABLE_UUID_FIELD} column: {exc}")
        return False
    return True


def ensure_link_fields(project) -> int:
    """:func:`ensure_link_field` for every slack and fibre break layer of ``project``; how many have the column."""
    return sum(1 for layer in link_layers(project) if ensure_link_field(layer))


# --- which cable a row names -----------------------------------------------

class _Rules:
    """The cable layers of a project, their data sources and their namesake copies, read once."""

    def __init__(self, project):
        self.project = project
        self.layers = cable_layers(project)
        self.by_id = {layer.id(): layer for layer in self.layers}
        self.sources = {layer.id(): data_source_key(layer) for layer in self.layers}
        self.copies = namesake_names(self.layers, lambda layer: self.sources[layer.id()])

    def is_copy(self, layer_id) -> bool:
        layer = self.by_id.get(layer_id)
        return layer is not None and canonical_layer_name(layer.name()) in self.copies

    def own_source(self, link_layer, pair_layer_id):
        """The row's own data source (the module docstring), or None when there is none."""
        if link_layer is not None:
            source = data_source_key(link_layer)
            if source in self.sources.values():
                return source
        return self.sources.get(_text(pair_layer_id))

    def is_near(self, layer_id, own) -> bool:
        return own is None or self.sources.get(layer_id) == own or not self.is_copy(layer_id)

    def near_layers(self, own) -> list:
        return [layer for layer in self.layers if self.is_near(layer.id(), own)]

    def pick(self, holders, own) -> list:
        """The holders that count: the near ones, or all of them when the near layers hold none."""
        near = [holder for holder in holders if self.is_near(holder.layer_id, own)]
        return near or list(holders)


def _by_uuid(rules, holders, layer_id, fid, own) -> Resolution:
    """Resolve a row by its FiberQ ID, whose holders among the cable layers are ``holders``."""
    if not holders:
        return Resolution(GONE, None, ())
    chosen = rules.pick(holders, own)
    for holder in chosen:
        if _names(holder, layer_id, fid):
            return Resolution(OK, holder, tuple(chosen))
    if len(chosen) == 1:
        return Resolution(OK, chosen[0], tuple(chosen))
    return Resolution(AMBIGUOUS, None, tuple(chosen))


def _by_pair(project, layer_id, fid, known=None) -> Resolution:
    """Resolve a row with no Cable FiberQ UUID by its pair, as before 1.8.0.

    ``known`` is ``{layer id: fids}`` of layers already read; any other layer
    is asked for the one feature.
    """
    if uuid_utils.is_blank(layer_id) and uuid_utils.is_blank(fid):
        return Resolution(UNLINKED, None, ())
    layer = project.mapLayer(_text(layer_id)) if _text(layer_id) else None
    if not isinstance(layer, QgsVectorLayer):
        return Resolution(NO_LAYER, None, ())
    number = _fid(fid)
    if number is None or number is _REFUSED:
        return Resolution(NO_FEATURE, None, ())
    if known is not None and layer.id() in known:
        found = number in known[layer.id()]
    else:
        request = (QgsFeatureRequest(number).setFlags(QgsFeatureRequest.Flag.NoGeometry).setNoAttributes())
        found = any(True for _feature in layer.getFeatures(request))
    if not found:
        return Resolution(NO_FEATURE, None, ())
    holder = IdentityHolder(layer.id(), layer.name(), number)
    if canonical_layer_name(layer.name()) not in CABLE_LAYER_NAMES:
        return Resolution(NOT_CABLE, holder, ())
    return Resolution(OK, holder, (holder,))


class CableIndex:
    """Every cable of the project by its FiberQ ID, from one read of each cable layer, for readers of many rows.

    The cable layers are read through their edit buffers, without geometry:
    a feature deleted in an open session holds nothing, one added there does.
    """

    def __init__(self, project=None):
        self.project = project if project is not None else QgsProject.instance()
        self._rules = _Rules(self.project)
        self._holders = {}
        self._uuids = {}
        self._fids = {}
        self._duplicates = None
        for layer in self._rules.layers:
            index = layer.fields().indexOf(UUID_FIELD)
            request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
            request.setSubsetOfAttributes([index] if index >= 0 else [])
            fids = self._fids[layer.id()] = set()
            for feature in layer.getFeatures(request):
                fid = feature.id()
                if fid in fids:
                    continue        # QGIS 3.22 lists a rolled-back add of an automatic group twice
                fids.add(fid)
                value = _text(feature.attribute(index)) if 0 <= index < feature.attributeCount() else ""
                if value:
                    self._uuids[(layer.id(), fid)] = value
                    self._holders.setdefault(value, []).append(IdentityHolder(layer.id(), layer.name(), fid))

    @property
    def rules(self):
        return self._rules

    def holders(self, cable_uuid) -> list:
        """The cables that hold ``cable_uuid``, in every cable layer."""
        return list(self._holders.get(_text(cable_uuid), ()))

    def uuid_of(self, layer_id, fid) -> str:
        """The FiberQ ID of cable ``fid`` of layer ``layer_id``; '' when it has none or is not a cable."""
        number = _fid(fid)
        if number is None or number is _REFUSED:
            return ""
        return self._uuids.get((_text(layer_id), number), "")

    def has_feature(self, layer_id, fid) -> bool:
        number = _fid(fid)
        return number is not None and number is not _REFUSED and number in self._fids.get(_text(layer_id), ())

    def duplicates(self) -> dict:
        """``{FiberQ ID: holders}`` for every ID two or more cables hold."""
        if self._duplicates is None:
            self._duplicates = {value: list(found) for value, found in self._holders.items() if len(found) > 1}
        return self._duplicates

    def resolve(self, cable_uuid, layer_id, fid, link_layer=None) -> Resolution:
        """The cable a row names (the module docstring); ``link_layer`` is the row's layer, when there is one."""
        value = _text(cable_uuid)
        if value:
            own = self._rules.own_source(link_layer, layer_id)
            return _by_uuid(self._rules, self._holders.get(value, ()), layer_id, fid, own)
        return _by_pair(self.project, layer_id, fid, self._fids)

    def storable(self, value, layer_id, fid, link_layer=None) -> bool:
        """True when a new link to cable ``fid`` of ``layer_id`` may store ``value``: no near cable but it holds it."""
        value = _text(value)
        here = (_text(layer_id), _fid(fid))
        if not value:
            return False
        if _vouched(value, here):
            return True
        found = self.duplicates().get(value)
        if found is None:
            return self._uuids.get(here) == value
        own = self._rules.own_source(link_layer, layer_id)
        near = [holder for holder in found if self._rules.is_near(holder.layer_id, own)]
        return [(holder.layer_id, holder.fid) for holder in near] == [here]


def resolve_links(project, links, link_layer=None) -> dict:
    """``{key: Resolution}`` for ``links``, ``{key: (cable FiberQ ID, cable layer id, cable fid)}``.

    For a few rows: one IN query per cable layer for the FiberQ IDs, and one
    read of a feature for each row that has none.
    """
    rules = _Rules(project)
    wanted = {_text(value) for value, _layer_id, _fid_value in links.values()} - {""}
    found = holders_of(project, wanted, layers=rules.layers) if wanted else {}
    resolved = {}
    for key, (value, layer_id, fid) in links.items():
        value = _text(value)
        if value:
            own = rules.own_source(link_layer, layer_id)
            resolved[key] = _by_uuid(rules, found.get(value, []), layer_id, fid, own)
        else:
            resolved[key] = _by_pair(project, layer_id, fid)
    return resolved


# --- the rows of one cable -----------------------------------------------

def slack_layers_of(project, cable_layer) -> list:
    """The slack layers whose loops count toward ``cable_layer``'s cables' slack: S(cable).

    The slack layers stored where the cable layer is, plus the layer the slack
    tools write to (:func:`fiberq.core.layer_manager.find_slack_layer`) when it
    is stored there too, when no other data source holds a layer of its FiberQ
    name, or when the cable layer's data source holds no slack layer: then it
    is the layer every slack total read before 1.8.0. A copy of the slack layer
    in another data source, such as the Preview Map's, is left out. Each layer
    once; every row of each counts.
    """
    from .layer_manager import find_slack_layer

    slack = [layer for layer in link_layers(project) if canonical_layer_name(layer.name()) == SLACK_LAYER_NAME]
    source = data_source_key(cable_layer)
    chosen = [layer for layer in slack if data_source_key(layer) == source]
    pick = find_slack_layer(project)
    if pick is not None and pick.id() not in {layer.id() for layer in chosen}:
        known = slack if pick.id() in {layer.id() for layer in slack} else slack + [pick]
        if not chosen or canonical_layer_name(pick.name()) not in namesake_names(known, data_source_key):
            chosen.append(pick)
    return chosen


def _read_uuid(cable_layer, fid) -> str:
    """The FiberQ ID feature ``fid`` of ``cable_layer`` holds, read through the layer; '' for none."""
    index = cable_layer.fields().indexOf(UUID_FIELD)
    if index < 0:
        return ""
    request = (QgsFeatureRequest(int(fid)).setFlags(QgsFeatureRequest.Flag.NoGeometry)
               .setSubsetOfAttributes([index]))
    for feature in cable_layer.getFeatures(request):
        return _text(feature.attribute(index)) if index < feature.attributeCount() else ""
    return ""


def _cable_uuid_of(cable_layer, cable_feature) -> str:
    """The FiberQ ID ``cable_feature`` holds, '' for none: from the feature, else read through its layer."""
    index = cable_feature.fields().indexOf(UUID_FIELD)
    if 0 <= index < cable_feature.attributeCount():
        return _text(cable_feature.attribute(index))
    return _read_uuid(cable_layer, cable_feature.id())


def _project_of(layer):
    owner = getattr(layer, "project", None)
    project = owner() if callable(owner) else None
    return project if project is not None else QgsProject.instance()


def rows_of_cable(link_layer, cable_layer, cable_feature, request=None):
    """The rows of ``link_layer`` that name ``cable_feature`` of ``cable_layer``, one by one.

    One filtered read of the layer: the rows holding the cable's FiberQ ID or
    naming it by the pair (on a layer without the ``cable_uuid`` column, the
    pair alone, the read used before 1.8.0). Each row is then checked as the
    module docstring resolves it: one holding the ID counts unless its pair
    names another cable that holds it too, or the ID is ambiguous; a row with
    another FiberQ ID does not count, whatever its pair says; one with none
    counts when its pair names the cable. ``request`` is a request to start
    from (the attributes to read, say).
    """
    fields = link_fields(link_layer)
    if not fields.layer_id and not fields.uuid:
        return
    cable_id = cable_layer.id()
    cable_fid = int(cable_feature.id())
    value = _cable_uuid_of(cable_layer, cable_feature)
    parts = []
    if fields.layer_id:
        parts.append("(%s = %s AND %s = %d)" % (
            QgsExpression.quotedColumnRef(fields.layer_id), QgsExpression.quotedString(cable_id),
            QgsExpression.quotedColumnRef(fields.fid), cable_fid))
    if fields.uuid and value:
        parts.append("%s = %s" % (QgsExpression.quotedColumnRef(fields.uuid), QgsExpression.quotedString(value)))
    if not parts:
        return
    expression = " OR ".join(parts)
    query = QgsFeatureRequest(request) if request is not None else QgsFeatureRequest()
    if QgsExpression(expression).isValid():
        query.setFilterExpression(expression)
    holders = None
    for feature in link_layer.getFeatures(query):
        row_uuid = _text(feature[fields.uuid]) if fields.uuid else ""
        pair = (feature[fields.layer_id], feature[fields.fid]) if fields.layer_id else (None, None)
        names_it = _names(IdentityHolder(cable_id, cable_layer.name(), cable_fid), *pair)
        if not row_uuid:
            if names_it:
                yield feature
            continue
        if row_uuid != value:
            continue
        if names_it:
            yield feature
            continue
        if holders is None:
            project = _project_of(cable_layer)
            rules = _Rules(project)
            holders = (rules, holders_of(project, [value], layers=rules.layers).get(value, []))
        rules, found = holders
        resolution = _by_uuid(rules, found, pair[0], pair[1], rules.own_source(link_layer, pair[0]))
        if resolution.status == OK and (resolution.holder.layer_id, resolution.holder.fid) == (cable_id, cable_fid):
            yield feature


# --- writing a link ---------------------------------------------------------

def _vouched(value, here) -> bool:
    """True for an ID FiberQ made or moved for the feature ``here``, which no look at the project has to confirm."""
    if uuid_utils.carrier(value) != here:
        return False
    return uuid_utils.is_trusted(value) and not uuid_utils.needs_check(value)


def _stamp_target(cable_layer, fid, errors=None):
    """Give the waiting cable ``fid`` of ``cable_layer`` a FiberQ ID of its own; the ID, or None if it was refused.

    Written in an edit command of the session that holds the cable, and bound
    to it, so its save keeps it. Never called for a saved feature.
    """
    index = cable_layer.fields().indexOf(UUID_FIELD)
    if index < 0:
        return None
    value = uuid_utils.generate_uuid()
    cable_layer.beginEditCommand(QCoreApplication.translate('FiberQLinks', _STAMP))
    if not cable_layer.changeAttributeValue(fid, index, value):
        cable_layer.destroyEditCommand()
        uuid_utils.forget_trusted(value)
        problem = safe_format(QCoreApplication.translate('FiberQLinks', _STAMP_REFUSED), _STAMP_REFUSED, fid=fid)
        if errors is not None:
            errors.add(cable_layer.name(), problem)
        else:
            logger.warning(f"{cable_layer.name()}: {problem}")
        return None
    cable_layer.endEditCommand()
    uuid_utils.bind_carrier(value, cable_layer.id(), fid)
    return value


def _waiting(layer, fid) -> bool:
    """True when ``fid`` is an add of ``layer``'s open edit session."""
    buffer = layer.editBuffer()
    return buffer is not None and buffer.isFeatureAdded(fid)


def _other_holders(project, cable_layer, fid, value) -> list:
    """The features other than cable ``fid`` that hold ``value``, as the FiberQ ID sweep counts them.

    Read through the edit buffers in the FiberQ layers of the cable layer's
    data source and in those no other data source shares a name with; the
    namesake copies of other data sources count only when those hold the
    value on a feature other than the cable and the other adds of its layer.
    """
    followed = [layer for layer in followed_layers(project) if layer.fields().indexOf(UUID_FIELD) >= 0]
    sources = {layer.id(): data_source_key(layer) for layer in followed}
    own = data_source_key(cable_layer)
    copies = namesake_names(followed, lambda layer: sources[layer.id()])

    def near(layer):
        return sources[layer.id()] == own or canonical_layer_name(layer.name()) not in copies

    here = (cable_layer.id(), fid)
    found = holders_of(project, [value], first_layer=cable_layer,
                       layers=[layer for layer in followed if near(layer)]).get(value, [])
    others = [holder for holder in found if (holder.layer_id, holder.fid) != here]
    wider = [holder for holder in others
             if not (holder.layer_id == cable_layer.id() and _waiting(cable_layer, holder.fid))]
    far = [layer for layer in followed if not near(layer)]
    if wider and far:
        others += holders_of(project, [value], layers=far).get(value, [])
    return others


def _uuid_for_waiting(project, cable_layer, fid, value, errors):
    """The FiberQ ID a link to the waiting cable ``fid`` stores, stamping it first where the rules say; or None."""
    if not value:
        return _stamp_target(cable_layer, fid, errors)
    here = (cable_layer.id(), fid)
    if _vouched(value, here):
        return value
    others = _other_holders(project, cable_layer, fid, value)
    if not others:
        return value
    if is_passthrough(cable_layer):
        return None
    saved = False
    for holder in others:
        layer = project.mapLayer(holder.layer_id)
        if not isinstance(layer, QgsVectorLayer) or not _waiting(layer, holder.fid):
            saved = True
            break
    return _stamp_target(cable_layer, fid, errors) if saved else None


def _uuid_for_saved(project, cable_layer, fid, value, link_layer=None, index=None):
    """The FiberQ ID a link to the saved cable ``fid`` stores: its own when no other near cable holds it, else None."""
    if not value:
        return None
    if index is not None:
        return value if index.storable(value, cable_layer.id(), fid, link_layer) else None
    here = (cable_layer.id(), fid)
    if _vouched(value, here):
        return value
    rules = _Rules(project)
    own = rules.own_source(link_layer, cable_layer.id())
    seen = []

    def second(_value, _holder):
        seen.append(1)
        return len(seen) >= 2

    first = rules.by_id.get(cable_layer.id()) if rules.is_near(cable_layer.id(), own) else None
    found = holders_of(project, [value], first_layer=first, layers=rules.near_layers(own),
                       stop=second).get(value, [])
    return value if [(holder.layer_id, holder.fid) for holder in found] == [here] else None


def link_uuid(cable_layer, cable_feature, link_layer=None, index=None, errors=None):
    """The cable FiberQ ID a new link to ``cable_feature`` of ``cable_layer`` stores, or None (the module docstring).

    ``index`` is a :class:`CableIndex` a writer of many links built once. A
    layer that is no FiberQ cable layer, or has no FiberQ ID column, gives
    None: the pair alone names the feature, as before 1.8.0.
    """
    if canonical_layer_name(cable_layer.name()) not in CABLE_LAYER_NAMES:
        return None
    if cable_layer.fields().indexOf(UUID_FIELD) < 0:
        return None
    fid = int(cable_feature.id())
    project = _project_of(cable_layer)
    if _waiting(cable_layer, fid):
        # Read through the layer: an earlier link of the same gesture may have
        # given it its ID since ``cable_feature`` was read.
        return _uuid_for_waiting(project, cable_layer, fid, _read_uuid(cable_layer, fid), errors)
    return _uuid_for_saved(project, cable_layer, fid, _cable_uuid_of(cable_layer, cable_feature), link_layer, index)


def write_link(feature, fields, cable_layer, cable_feature, link_layer=None, index=None, errors=None) -> None:
    """Point ``feature``, a slack loop or fibre break not added yet, at ``cable_feature`` of ``cable_layer``.

    The pair always, with the cable's feature number as it is now (a number of
    the edit buffer for a cable not saved yet, as before 1.8.0), and the
    cable's FiberQ ID in ``fields.uuid`` when :func:`link_uuid` gives one;
    otherwise that column is left NULL.
    """
    feature[fields.layer_id] = cable_layer.id()
    feature[fields.fid] = int(cable_feature.id())
    if fields.uuid:
        feature[fields.uuid] = link_uuid(cable_layer, cable_feature, link_layer, index, errors)


# --- keeping links at the save ------------------------------------------------

def _report(errors, layer, problem):
    if errors is not None:
        errors.add(layer.name(), problem)
    else:
        logger.warning(f"{layer.name()}: {problem}")


class _Keeper:
    """One save of one link layer: the rows to look at, how to resolve them, and the writes."""

    def __init__(self, layer, project, errors):
        self.layer = layer
        self.project = project
        self.errors = errors
        self.fields = link_fields(layer)
        self.rules = _Rules(project)
        self.holders = {}
        self.written = 0

    def look_up(self, values):
        """Read the holders of ``values`` among the cable layers, once for the whole save."""
        values = {value for value in values if value and value not in self.holders}
        if values:
            found = holders_of(self.project, values, layers=self.rules.layers)
            for value in values:
                self.holders[value] = found.get(value, [])

    def by_uuid(self, value, layer_id, fid) -> Resolution:
        own = self.rules.own_source(self.layer, layer_id)
        return _by_uuid(self.rules, self.holders.get(value, []), layer_id, fid, own)

    def storable(self, value, holder) -> bool:
        """True when a link to ``holder`` may keep ``value``: one near holder, and it is ``holder``."""
        here = (holder.layer_id, holder.fid)
        if _vouched(value, here):
            return True
        own = self.rules.own_source(self.layer, holder.layer_id)
        near = [found for found in self.holders.get(value, []) if self.rules.is_near(found.layer_id, own)]
        return [(found.layer_id, found.fid) for found in near] == [here]

    def uuid_of(self, holder) -> str:
        layer = self.rules.by_id.get(holder.layer_id)
        if layer is None:
            return ""
        index = layer.fields().indexOf(UUID_FIELD)
        if index < 0:
            return ""
        request = (QgsFeatureRequest(holder.fid).setFlags(QgsFeatureRequest.Flag.NoGeometry)
                   .setSubsetOfAttributes([index]))
        for feature in layer.getFeatures(request):
            return _text(feature.attribute(index)) if index < feature.attributeCount() else ""
        return ""

    def cable_uuid_for_pair(self, layer_id, fid):
        """The FiberQ ID a row whose pair names this cable keeps: its cable's, when storable; '' otherwise."""
        resolution = _by_pair(self.project, layer_id, fid)
        if resolution.status != OK:
            return ""
        value = self.uuid_of(resolution.holder)
        if not value:
            return ""
        self.look_up([value])
        return value if self.storable(value, resolution.holder) else ""

    def write(self, fid, name, value) -> bool:
        index = self.layer.fields().indexOf(name)
        if index >= 0 and self.layer.changeAttributeValue(fid, index, value):
            self.written += 1
            return True
        _report(self.errors, self.layer, safe_format(
            QCoreApplication.translate('FiberQLinks', _WRITE_REFUSED), _WRITE_REFUSED, fid=fid))
        return False


def _touched(layer, fields, record):
    """``{fid: kind}`` of the rows this save looks at: 'added', 'pair', 'uuid' (that column edited) or 'recorded'."""
    buffer = layer.editBuffer()
    if buffer is None:
        return {}
    deleted = set(buffer.deletedFeatureIds())
    names = layer.fields()
    uuid_index = names.indexOf(fields.uuid) if fields.uuid else -1
    pair_indexes = {names.indexOf(fields.layer_id), names.indexOf(fields.fid)} - {-1}
    kinds = {}
    for fid in buffer.addedFeatures():
        if fid not in deleted:
            kinds[fid] = "added"
    for fid, attributes in buffer.changedAttributeValues().items():
        if fid in deleted or fid in kinds:
            continue
        if uuid_index >= 0 and uuid_index in attributes:
            kinds[fid] = "uuid"
        elif pair_indexes & set(attributes):
            kinds[fid] = "pair"
    if record:
        for fid in kinds:
            if fid in record:
                kinds[fid] = "recorded"
    return kinds


def _read_rows(layer, fields, fids) -> dict:
    """``{fid: (cable layer id, cable fid, cable FiberQ ID)}`` of ``fids`` as they are now, read through the layer."""
    names = layer.fields()
    indexes = [names.indexOf(name) for name in (fields.layer_id, fields.fid, fields.uuid) if name]
    request = (QgsFeatureRequest().setFilterFids(sorted(fids)).setFlags(QgsFeatureRequest.Flag.NoGeometry)
               .setSubsetOfAttributes(indexes))
    rows = {}
    for feature in layer.getFeatures(request):
        if feature.id() in rows:
            continue
        rows[feature.id()] = (feature[fields.layer_id] if fields.layer_id else None,
                              feature[fields.fid] if fields.fid else None,
                              feature[fields.uuid] if fields.uuid else None)
    return rows


def keep_links_in_buffer(layer, project, errors=None, record=None) -> int:
    """Keep the cable references of ``layer``'s rows added or edited in this session; how many values were written.

    Called at the layer's save, from inside the commit (the module docstring).
    It writes only into ``layer``'s edit buffer, and only a value that differs
    through :func:`same_link`. ``record`` is ``{fid: (cable layer id, cable fid,
    cable FiberQ ID)}`` of the rows as an earlier save of the same session left
    them (automatic transaction groups): such a row counts as saved, and one
    unchanged since is left alone. It is updated with the rows as this save
    leaves them.
    """
    fields = link_fields(layer)
    if not fields.layer_id:
        return 0
    kinds = _touched(layer, fields, record)
    if not kinds:
        return 0
    rows = _read_rows(layer, fields, kinds)
    keeper = _Keeper(layer, project, errors)
    keeper.look_up({_text(row[2]) for row in rows.values()})
    for fid in sorted(rows):
        row = rows[fid]
        kind = kinds[fid]
        if kind == "recorded":
            before = record[fid]
            if _unchanged(row, before):
                continue
            kind = "pair" if same_link((None, None, row[2]), (None, None, before[2])) else "uuid"
        if _fid(row[1]) is _REFUSED:
            _report(errors, layer, safe_format(QCoreApplication.translate('FiberQLinks', _NOT_A_NUMBER),
                                               _NOT_A_NUMBER, fid=fid, value=row[1]))
            left = row
        else:
            left = _keep_row(keeper, fid, kind, row)
        if record is not None:
            record[fid] = _left(left)
    return keeper.written


def _target(keeper, kind, row):
    """What ``row`` holds once kept (the module docstring's table), or None to leave it as it is."""
    layer_id, cable_fid, value = row
    if kind == "pair" or (kind == "added" and uuid_utils.is_blank(value)):
        if not keeper.fields.uuid:
            return None
        if kind == "added" and uuid_utils.is_blank(layer_id) and uuid_utils.is_blank(cable_fid):
            return None     # a row that names no cable
        wanted = keeper.cable_uuid_for_pair(layer_id, cable_fid)
        if kind == "added" and not wanted:
            return None     # nothing to add: the pair alone names the cable, as before 1.8.0
        return (layer_id, cable_fid, wanted)
    if uuid_utils.is_blank(value):
        return None         # a saved row whose Cable FiberQ UUID was cleared: its pair names its cable
    resolution = keeper.by_uuid(_text(value), layer_id, cable_fid)
    if resolution.status != OK:
        return None         # gone or ambiguous: the row is left as it is, and B1 or B2 reports it
    if resolution.holder.fid < 0:
        return None         # a cable not saved yet: no saved number to write
    return (resolution.holder.layer_id, resolution.holder.fid, value)


def _keep_row(keeper, fid, kind, row) -> tuple:
    """Keep one row of :func:`keep_links_in_buffer`; the row as it is left."""
    target = _target(keeper, kind, row)
    if target is None or same_link(row, target):
        return row
    left = list(row)
    names = (keeper.fields.layer_id, keeper.fields.fid, keeper.fields.uuid)
    for position in range(3):
        only_row = tuple(row[position] if index == position else None for index in range(3))
        only_target = tuple(target[position] if index == position else None for index in range(3))
        if same_link(only_row, only_target):
            continue
        value = (_text(target[0]), _fid(target[1]), _text(target[2]) or None)[position]
        if not keeper.write(fid, names[position], value):
            break
        left[position] = value
    return tuple(left)


__all__ = [
    "CABLE_UUID_FIELD", "CABLE_UUID_ALIAS", "CableIndex", "LinkFields", "Resolution",
    "cable_layers", "ensure_link_field", "ensure_link_fields", "is_link_layer", "keep_links_in_buffer", "link_fields",
    "link_layers", "link_uuid", "resolve_links", "rows_of_cable", "same_link", "slack_layers_of", "write_link",
]
