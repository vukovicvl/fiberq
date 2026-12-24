"""
FiberQ - Relations and pass-through elements follow their cables by FiberQ ID

Two project entries name cables and elements by their layer id and feature
number, the pair:

* ``StuboviPlugin/Relacije/relations_v1``: each optical relation lists its
  cables as members, ``{"layer_id", "fid"}``;
* ``StuboviPlugin/LatentElements/latent_v1``: each cable's pass-through
  elements, a record under the key ``"<layer id>:<fid>"`` listing the elements
  along the cable, each ``{"layer_id", "fid", ...}`` (v1.5.0's bundle import
  wrote a record as a plain list of elements, which keeps that shape).

A pair holds for one project and one edit session: Save all, a layer removed
and added again, a cable saved from an edit buffer and Change element type
give the cable or the element another layer id or feature number, and the
entry then names another feature or none. From FiberQ 1.8.0 each entry also
keeps the FiberQ ID of what it names: a member its cable's in ``member_uuid``,
a record its cable's in ``cable_uuid``, an element its own in
``element_uuid``. FiberQ stores an ID only where it names the feature alone,
as :mod:`fiberq.core.cable_links` says for a slack loop's cable: one holder
among the near layers, or an ID FiberQ made for that very feature. Otherwise
the entry keeps only its pair, as before 1.8.0.

**Reading.** A member, a record and an element name what their FiberQ ID
names first, and their pair only when they have no FiberQ ID, or when the
feature their pair names has none (:func:`member_matches`,
:func:`element_matches`, :func:`relation_names`). A record is found by the
FiberQ ID of its cable when exactly one record holds it, else under the
cable's key, unless the record there holds another cable's FiberQ ID
(:func:`latent_record_key`).

**A record whose cable is gone** leaves the cables' keys for the entry's
``detached`` part, ``{"<cable FiberQ ID>": record}``, once the key it was
under names another cable (:func:`park_latent`): there it blocks no cable,
and it is still found by its cable's FiberQ ID, so a cable that comes back
with that ID finds its record, and the next heal puts it back under that
cable's key. FiberQ 1.7.0 reads ``cables`` only.

**The heal** (:func:`heal_entries`, run when the project is saved by
:class:`fiberq.core.link_sync.LinkSync`, and by the keeping through Save all
and auto-save in :mod:`fiberq.core.cable_links`). Each pair is read first,
by feature number, with no geometry and one column; only an entry whose pair
is gone, holds another FiberQ ID or has none is looked up by its FiberQ ID,
and an element first on the layer its pair names:

* an entry with no FiberQ ID whose pair names a saved feature gets that
  feature's ID, where the ID names it alone;
* an entry whose FiberQ ID names one saved feature under another pair gets
  that pair; a record moves to that feature's key, all records' new keys
  worked out before any moves (two records wanting one key stay where they
  are, and the log says so), and a v1.5.0 list that has to move takes the
  dialog's shape, with its ``cable_uuid``;
* an ID no feature holds, or several do and the pair names none of them, an
  unsaved feature, and a feature number that is no whole number leave the
  entry as it is. Nothing is guessed;
* except a record keeping an ID no feature holds, saved or not, whose key
  names a feature holding another FiberQ ID, or, after a save that numbered
  the layer again, named no feature or such a feature before the save: it is
  set aside as above, first, so that the cable now at its key can have it. A
  key whose layer is not in the project, or is not a cable layer FiberQ reads
  (one renamed, say), or whose feature holds no FiberQ ID, keeps its record.

An entry's own data source, for the near layers, is that of the layer its
pair names, when that layer is in the project; otherwise every holder counts.
Pairs compare as :func:`fiberq.core.cable_links.same_link` compares them:
layer ids as stripped text, feature numbers as whole numbers (3, 3.0 and '3'
are one), so a heal of healed entries writes nothing.

**A cut cable** (:mod:`fiberq.core.cut_links`, once the cut is saved): each
new part joins the relations of the cable next to the part it was cut from
(:func:`add_member_next_to`), and the elements along it leave the cable's
record, or the record set aside for the cable, for one of its own
(:func:`split_latent_record`).

The rules are plain Python, with no QGIS import at module level, so the pure
test stage runs them; the functions after them read the project through QGIS
and import it inside.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import json
import weakref
from collections import Counter
from typing import Dict, Optional, Tuple

from ..utils.logger import get_logger
from .interchange import latent_records

logger = get_logger(__name__)

#: Where the two entries live in the project.
SCOPE = "StuboviPlugin"
RELATIONS_KEY = "Relacije/relations_v1"
LATENT_KEY = "LatentElements/latent_v1"

#: The FiberQ ID of what an entry names: a member's cable, a record's cable, an element.
MEMBER_UUID = "member_uuid"
RECORD_UUID = "cable_uuid"
ELEMENT_UUID = "element_uuid"
#: The FiberQ ID of a listed cable or a candidate element, as the dialogs list them.
LISTED_UUID = "fiberq_uuid"
#: The part of the pass-through entry that keeps the records of cables that are gone, by their cable's FiberQ ID.
DETACHED = "detached"

#: What a feature number that is no whole number reads as.
_REFUSED = object()

#: What heals the entries when the project is saved (:class:`fiberq.core.link_sync.LinkSync`), told through
#: :func:`entries_changed` when FiberQ writes the entries or moves what they name.
_WATCHERS = weakref.WeakSet()


def watch(watcher) -> None:
    """Tell ``watcher`` (its ``entries_changed(project)``) whenever :func:`entries_changed` is called."""
    _WATCHERS.add(watcher)


def unwatch(watcher) -> None:
    _WATCHERS.discard(watcher)


def entries_changed(project=None) -> None:
    """FiberQ wrote the relations or pass-through entries of ``project``, or moved what they name: what heals them
    does so at the project's next save."""
    for watcher in list(_WATCHERS):
        watcher.entries_changed(project)


# --- values ------------------------------------------------------------------

def uuid_text(value) -> str:
    """A layer id or a FiberQ ID as stripped text; '' for a blank value.

    Blank is None, a NULL (a null QVariant on QGIS 3), QGIS's unset value of a
    new feature (3.28+), and text that is empty once stripped.
    """
    if type(value) is str:
        return value.strip()    # the common case, read first: the lists call this for every cable and element
    if value is None or type(value).__name__ == "QgsUnsetAttributeValue":
        return ""
    if hasattr(value, "isNull") and value.isNull():
        return ""
    return str(value).strip()


def _whole(value):
    """A feature number as an int: None for a blank one, ``_REFUSED`` for one that is no whole number."""
    if isinstance(value, bool):
        return _REFUSED
    if isinstance(value, int):
        return value
    if not uuid_text(value):
        return None
    if isinstance(value, float):
        return int(value) if value.is_integer() else _REFUSED
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return _REFUSED
    return int(number) if number.is_integer() else _REFUSED


def _pair(layer_id, fid):
    """``(layer id, fid)`` as entries are compared: None when either is blank, ``_REFUSED`` when the fid is no
    whole number."""
    number = _whole(fid)
    if number is _REFUSED:
        return _REFUSED
    text = uuid_text(layer_id)
    if not text or number is None:
        return None
    return (text, number)


def pair_of(entry) -> Optional[Tuple[str, int]]:
    """The pair a member or an element names, or None when it names none it can be compared by."""
    if not isinstance(entry, dict):
        return None
    found = _pair(entry.get("layer_id"), entry.get("fid"))
    return None if found is _REFUSED else found


def _settled(found):
    """A pair a resolver gave, as ``(layer id, fid)``, or None when it names nothing an entry can be compared by: a
    blank layer id, or a feature number that is blank or no whole number. Whether the feature is saved is the
    resolver's to judge."""
    if found is None:
        return None
    pair = _pair(*found)
    return None if pair is _REFUSED else pair


def same_pair(first, second) -> bool:
    """True when two pairs are one, compared as :func:`fiberq.core.cable_links.same_link` compares them.

    Layer ids as stripped text, feature numbers as whole numbers, two blank
    values equal; a feature number that is no whole number equals nothing,
    not even itself.
    """
    a, b = _whole(first[1]), _whole(second[1])
    if a is _REFUSED or b is _REFUSED:
        return False
    return uuid_text(first[0]) == uuid_text(second[0]) and a == b


def cable_key(layer_id, fid) -> str:
    """The key a cable's pass-through record is stored under: ``"<layer id>:<fid>"``."""
    return f"{layer_id}:{int(fid)}"


def key_pair(key) -> Optional[Tuple[str, int]]:
    """The pair a record's key names, or None."""
    layer_id, colon, fid = str(key).rpartition(":")
    if not colon:
        return None
    found = _pair(layer_id, fid)
    return None if found is _REFUSED else found


def member_uuid(member) -> str:
    """The cable FiberQ ID a relation member keeps; '' for none."""
    return uuid_text(member.get(MEMBER_UUID)) if isinstance(member, dict) else ""


def record_uuid(record) -> str:
    """The cable FiberQ ID a pass-through record keeps; '' for none, and for a v1.5.0 list, which has no place
    for one."""
    return uuid_text(record.get(RECORD_UUID)) if isinstance(record, dict) else ""


def element_uuid(element) -> str:
    """The FiberQ ID a pass-through element keeps; '' for none."""
    return uuid_text(element.get(ELEMENT_UUID)) if isinstance(element, dict) else ""


def _named_alike(own, other, stored, here) -> bool:
    """Two FiberQ IDs decide when both are there; else the pairs, a blank one naming nothing."""
    if own and other:
        return own == other
    return stored is not None and stored is not _REFUSED and stored == here


def cable_names(layer_id, fid, cable_uuid) -> tuple:
    """``(FiberQ ID, pair)`` of cable ``fid`` of ``layer_id``, whose FiberQ ID is ``cable_uuid``, as
    :func:`member_names` compares them: read once for a look through many members."""
    return uuid_text(cable_uuid), _pair(layer_id, fid)


def member_names(member, cable) -> bool:
    """:func:`member_matches` for the cable ``cable`` that :func:`cable_names` gives: the member's pair is read only
    when the two FiberQ IDs do not decide."""
    if not isinstance(member, dict):
        return False
    own = member_uuid(member)
    if own and cable[0]:
        return own == cable[0]
    stored = pair_of(member)
    return stored is not None and stored == cable[1]


def member_matches(member, layer_id, fid, cable_uuid) -> bool:
    """True when ``member`` names cable ``fid`` of ``layer_id``, whose FiberQ ID is ``cable_uuid``: by the FiberQ
    ID when both have one, else by the pair."""
    return member_names(member, cable_names(layer_id, fid, cable_uuid))


def element_matches(element, candidate) -> bool:
    """True when the stored ``element`` is the ``candidate`` an editor lists, ``{layer_id, fid, fiberq_uuid}``: by
    the FiberQ ID when both have one, else by the pair."""
    if not isinstance(element, dict) or not isinstance(candidate, dict):
        return False
    return _named_alike(element_uuid(element), uuid_text(candidate.get(LISTED_UUID)), pair_of(element),
                        _pair(candidate.get("layer_id"), candidate.get("fid")))


# --- reading ------------------------------------------------------------------

def _relations(data) -> list:
    listed = data.get("relations") if isinstance(data, dict) else None
    return [relation for relation in listed if isinstance(relation, dict)] if isinstance(listed, list) else []


def _members(relation) -> list:
    listed = relation.get("cables")
    return [member for member in listed if isinstance(member, dict)] if isinstance(listed, list) else []


def _records(data) -> dict:
    cables = data.get("cables") if isinstance(data, dict) else None
    return cables if isinstance(cables, dict) else {}


def _detached(data) -> dict:
    """The records of cables that are gone, ``{cable FiberQ ID: record}``, as stored (the module docstring)."""
    found = data.get(DETACHED) if isinstance(data, dict) else None
    return found if isinstance(found, dict) else {}


def _all_records(data) -> list:
    """Every record of the pass-through entry ``data``, under a cable's key or set aside, as stored."""
    return list(_records(data).values()) + list(_detached(data).values())


def detached_key(value) -> tuple:
    """The key :func:`latent_keys_by_uuid` and :func:`latent_record_key` give the set-aside record stored under
    ``value``, its cable's FiberQ ID: ``("detached", value)``, never a key of the entry's ``cables``."""
    return (DETACHED, value)


def is_detached_key(key) -> bool:
    """True for a key :func:`detached_key` made."""
    return isinstance(key, tuple) and len(key) == 2 and key[0] == DETACHED


def latent_record(data, key):
    """The record ``key`` names in the pass-through entry ``data``, as stored: one under a cable's key or one set
    aside (:func:`detached_key`); None when there is none."""
    if key is None:
        return None
    if is_detached_key(key):
        return _detached(data).get(key[1])
    return _records(data).get(key)


def set_aside_elements(data) -> Dict[tuple, list]:
    """``{key: [elements]}`` of the records set aside in the pass-through entry ``data``, each under
    :func:`detached_key`, read as :func:`fiberq.core.interchange.latent_records` reads a record."""
    detached = _detached(data)
    if not detached:
        return {}
    return {detached_key(value): elements for value, elements in latent_records({"cables": detached}).items()}


def latent_elements(data) -> Dict[object, list]:
    """``{key: [elements]}`` of every record of the pass-through entry ``data``, read as
    :func:`fiberq.core.interchange.latent_records` reads them, a set-aside record's under :func:`detached_key`."""
    found = latent_records(data)
    found.update(set_aside_elements(data))
    return found


def _elements(record) -> list:
    """The elements of a record of either shape, as stored (not copies)."""
    listed = record.get("elements") if isinstance(record, dict) else record
    return [element for element in listed if isinstance(element, dict)] if isinstance(listed, list) else []


def listed_pair(cable) -> Optional[Tuple[str, int]]:
    """The pair of a cable the dialogs list, ``{layer_id, fid, fiberq_uuid}``, as :func:`member_targets` gives
    one, or None."""
    found = _pair(cable.get("layer_id"), cable.get("fid")) if isinstance(cable, dict) else None
    return None if found is _REFUSED else found


def _listed(cables) -> tuple:
    """``(holders, held)`` of the cables the dialogs list: ``{FiberQ ID: [pairs of the cables holding it]}`` and
    ``{pair: the FiberQ ID of the cable there}``."""
    holders, held = {}, {}
    for cable in cables or ():
        here = listed_pair(cable)
        if here is None:
            continue
        value = uuid_text(cable.get(LISTED_UUID))
        held[here] = value
        if value:
            holders.setdefault(value, []).append(here)
    return holders, held


def _named_cable(member, holders, held):
    """The pair of the listed cable ``member`` names, by the rule :func:`relation_names` gives, or None."""
    stored = pair_of(member)
    own = member_uuid(member)
    found = holders.get(own, []) if own else []
    if stored in found:
        return stored
    if len(found) == 1:
        return found[0]
    if own and stored is not None and held.get(stored):
        return None     # its pair names a cable that holds another FiberQ ID
    return stored


def member_targets(members, cables) -> list:
    """For each of ``members``, the pair of the cable it names among ``cables``, the cables the dialogs list,
    by the rule of :func:`relation_names`, or None: the cable whose row shows the member's relation."""
    holders, held = _listed(cables)
    return [_named_cable(member, holders, held) if isinstance(member, dict) else None for member in members]


def relation_names(relations_data, cables) -> Dict[Tuple[str, int], str]:
    """``{(layer id, fid): relation name}`` for the cables the relations list, each under its current pair.

    ``cables`` are the cables the dialogs list, ``{layer_id, fid, fiberq_uuid}``.
    A member names the listed cable holding its FiberQ ID: the one its pair
    names when several hold it, a copy of the cable, say, else the one. A
    member with no FiberQ ID, or one no listed cable holds, or several hold and
    its pair names none of them, keeps its stored pair, unless the cable listed
    there holds another FiberQ ID: then it names none of them. A cable two
    relations list is named by the later one, as before. The relations
    window's Add and Remove read a member by the same rule
    (:func:`member_targets`).
    """
    holders, held = _listed(cables)
    names = {}
    for relation in _relations(relations_data):
        name = relation.get("name", "")
        for member in _members(relation):
            key = _named_cable(member, holders, held)
            if key is not None:
                names[key] = name
    return names


def latent_keys_by_uuid(data) -> Dict[str, object]:
    """``{cable FiberQ ID: key}`` for every ID exactly one pass-through record keeps, a set-aside one
    (:func:`detached_key`) included."""
    claims = {}
    for key, record in _records(data).items():
        value = record_uuid(record)
        if value:
            claims.setdefault(value, []).append(str(key))
    for value in _detached(data):
        if uuid_text(value):
            claims.setdefault(uuid_text(value), []).append(detached_key(value))
    return {value: keys[0] for value, keys in claims.items() if len(keys) == 1}


def latent_record_key(data, layer_id, fid, cable_uuid, by_uuid=None, held_at=None) -> Optional[object]:
    """The key of cable ``fid`` of ``layer_id``'s pass-through record, or None.

    The record keeping the cable's FiberQ ID ``cable_uuid``, when exactly one
    does, a set-aside one included (:func:`detached_key`; read it through
    :func:`latent_record`); else the record under the cable's own key, unless
    that record keeps another cable's FiberQ ID. ``by_uuid`` is
    :func:`latent_keys_by_uuid`, built once by a reader of many cables.
    ``held_at(layer_id, fid)``, when given, tells the FiberQ ID the cable at a
    pair holds: a record keeping the cable's ID under the key of another cable
    that holds it too, a copy of the layer, say, is that cable's, as
    :func:`relation_names` gives a member to the cable its pair names when
    several hold its ID.
    """
    own = uuid_text(cable_uuid)
    if by_uuid is None:
        by_uuid = latent_keys_by_uuid(data)
    here = _pair(layer_id, fid)
    if own and own in by_uuid:
        claimed = by_uuid[own]
        if is_detached_key(claimed):
            return claimed
        there = key_pair(claimed)
        if held_at is None or there is None or there == here or uuid_text(held_at(*there)) != own:
            return claimed
    if here is None or here is _REFUSED:
        return None
    key = cable_key(*here)
    records = _records(data)
    if key not in records:
        return None
    stored = record_uuid(records[key])
    return key if not stored or stored == own else None


def entries_naming(relations, latent, layer_id, fid, cable_uuid) -> list:
    """What of 'relations' and 'pass-through elements' names cable ``fid`` of ``layer_id``, whose FiberQ ID is
    ``cable_uuid``, in the two entries :func:`read_entries` gave: a member of a relation (:func:`member_matches`),
    and its record (:func:`latent_record_key`). The cable's FiberQ ID and pair are read once."""
    cable = cable_names(layer_id, fid, cable_uuid)
    named = []
    if relations is not None and any(member_names(member, cable)
                                     for relation in _relations(relations) for member in _members(relation)):
        named.append("relations")
    if latent is not None and latent_record_key(latent, layer_id, fid, cable_uuid) is not None:
        named.append("pass-through elements")
    return named


# --- the heal -------------------------------------------------------------------

def _heal(entry, uuid_key, resolve_pair, resolve_uuid) -> bool:
    """Heal one member or element in place (the module docstring); True when it changed."""
    stored = _pair(entry.get("layer_id"), entry.get("fid"))
    if stored is None or stored is _REFUSED:
        return False        # nothing to fill from or to refresh; a number that is no whole number is left
    own = uuid_text(entry.get(uuid_key))
    changed = False
    if not own:
        own = uuid_text(resolve_pair(*stored))
        if not own:
            return False
        entry[uuid_key] = own
        changed = True
    target = _settled(resolve_uuid(own, *stored))
    if target is not None and not same_pair(target, stored):
        entry["layer_id"], entry["fid"] = target
        changed = True
    return changed


def heal_relations(data, resolve_pair, resolve_uuid) -> bool:
    """Heal every relation member of ``data`` in place; True when one changed.

    ``resolve_pair(layer_id, fid)`` gives the FiberQ ID a member with no ID of
    its own may keep: the ID of the saved cable the pair names, when it names
    that cable alone, else None. ``resolve_uuid(value, layer_id, fid)`` gives
    the saved cable ``value`` names, as ``(layer id, fid)``, or None.
    """
    changed = False
    for relation in _relations(data):
        for member in _members(relation):
            changed |= _heal(member, MEMBER_UUID, resolve_pair, resolve_uuid)
    return changed


def park_latent(data, dead) -> int:
    """Set aside the pass-through records of ``data`` whose cable is gone while their key names another cable
    (the module docstring); how many were set aside.

    ``dead(layer_id, fid, value)`` is True when the record under the key of
    cable ``fid`` of ``layer_id``, keeping the cable FiberQ ID ``value``, is
    such a record. Each one leaves ``cables`` for ``detached``, under that ID.
    A record whose ID ``detached`` already keeps stays where it is: two records
    of one cable are not merged.
    """
    records = _records(data)
    detached = _detached(data)
    parked = 0
    for key in list(records):
        here = key_pair(key)
        value = record_uuid(records[key])
        if here is None or not value or any(uuid_text(kept) == value for kept in detached) or not dead(*here, value):
            continue
        detached[value] = records.pop(key)
        parked += 1
    if parked:
        data[DETACHED] = detached
    return parked


def heal_latent(data, resolve_pair, resolve_uuid, resolve_element_pair, resolve_element_uuid,
                notes=None) -> bool:
    """Heal every pass-through record and element of ``data`` in place; True when one changed.

    The resolvers are :func:`heal_relations`'s, for the cables, and the same
    two for the elements. Each record's new key is worked out first, from its
    cable's FiberQ ID, and the records are moved after: a key two records want,
    or one whose record stays, keeps the records that wanted it where they
    are. ``notes``, a :class:`collections.Counter`, counts them as ``kept``. A
    set-aside record (:func:`park_latent`) whose cable's FiberQ ID names one
    saved feature again, ``resolve_uuid(value, None, None)``, wants that
    feature's key in the same way, and its elements are healed as any.
    """
    records = _records(data)
    detached = _detached(data)
    changed = False
    for record in _all_records(data):
        for element in _elements(record):
            changed |= _heal(element, ELEMENT_UUID, resolve_element_pair, resolve_element_uuid)
    targets, owners = {}, {}
    for key, record in records.items():
        here = key_pair(key)
        targets[key] = key
        if here is None:
            continue
        own = record_uuid(record)
        if not own:
            own = uuid_text(resolve_pair(*here))
            if own and isinstance(record, dict):
                record[RECORD_UUID] = own
                changed = True
        if not own:
            continue
        owners[key] = own
        found = _settled(resolve_uuid(own, *here))
        if found is not None and not same_pair(found, here):
            targets[key] = cable_key(*found)
    for value in detached:
        address = detached_key(value)
        targets[address] = address
        found = _settled(resolve_uuid(uuid_text(value), None, None)) if uuid_text(value) else None
        if found is not None:
            targets[address] = cable_key(*found)
    kept = set()
    while True:
        claims = {}
        for key, target in targets.items():
            claims.setdefault(target, []).append(key)
        back = [key for keys in claims.values() if len(keys) > 1 for key in keys if targets[key] != key]
        if not back:
            break
        for key in back:
            targets[key] = key
            kept.add(key)
    if kept and notes is not None:
        notes["kept"] += len(kept)
    if all(target == key for key, target in targets.items()):
        return changed
    rebuilt = {}
    for key, record in records.items():
        target = targets[key]
        if target != key and isinstance(record, list):
            # A v1.5.0 list that has to move takes the dialog's shape, ordered and marked as it was read.
            record = {"elements": latent_records({"cables": {key: record}}).get(str(key), []),
                      RECORD_UUID: owners[key]}
        rebuilt[target] = record
    still = {}
    for value, record in detached.items():
        target = targets[detached_key(value)]
        if is_detached_key(target):
            still[value] = record
            continue
        if isinstance(record, list):
            record = {"elements": latent_records({"cables": {"record": record}}).get("record", []),
                      RECORD_UUID: uuid_text(value)}
        rebuilt[target] = record
    records.clear()
    records.update(rebuilt)
    if still:
        data[DETACHED] = still
    elif detached:
        data.pop(DETACHED, None)
    return True


def rename_layers(relations_data, latent_data, renamed) -> bool:
    """Give every member, record and element naming a layer of ``renamed``, ``{old id: new id}``, the layer's new
    id, its feature number kept; True when one changed. A record whose new key another record holds stays."""
    if not renamed:
        return False
    changed = False
    for relation in _relations(relations_data):
        for member in _members(relation):
            new = renamed.get(uuid_text(member.get("layer_id")))
            if new:
                member["layer_id"] = new
                changed = True
    records = _records(latent_data)
    for record in _all_records(latent_data):
        for element in _elements(record):
            new = renamed.get(uuid_text(element.get("layer_id")))
            if new:
                element["layer_id"] = new
                changed = True
    moves = {}
    for key in records:
        here = key_pair(key)
        if here is not None and renamed.get(here[0]):
            target = cable_key(renamed[here[0]], here[1])
            if target not in records:
                moves[key] = target
    if moves:
        rebuilt = {moves.get(key, key): record for key, record in records.items()}
        records.clear()
        records.update(rebuilt)
        changed = True
    return changed


def add_member_next_to(relation, anchor, member, after) -> bool:
    """Put ``member``, a new member of ``relation``, next to ``anchor``, one of its members: after it when
    ``after``, else before it; True when it was put there.

    Cut infrastructure adds the parts of a cut cable to the relations the
    cable is in, each beside the part that kept the cable, in their order
    along it. In a relation whose anchor carries an ``order_index`` (a
    relation an import numbered), ``member`` takes the anchor's index when it
    goes before it and the next one when it goes after it, and every member
    numbered from there on, kept members included, moves one up. In any other
    relation no index is written: the members' order is the list's.
    ``member`` also takes the anchor's ``role`` where the anchor has one.
    """
    members = relation.get("cables") if isinstance(relation, dict) else None
    if not isinstance(members, list) or not isinstance(member, dict):
        return False
    position = next((index for index, found in enumerate(members) if found is anchor), None)
    if position is None:
        return False
    number = _whole(anchor.get("order_index"))
    if isinstance(number, int):
        taken = number + 1 if after else number
        kept = relation.get("kept_members")
        for other in members + (kept if isinstance(kept, list) else []):
            if not isinstance(other, dict):
                continue
            found = _whole(other.get("order_index"))
            if isinstance(found, int) and found >= taken:
                other["order_index"] = found + 1
        member["order_index"] = taken
    if "role" in anchor and "role" not in member:
        member["role"] = anchor["role"]
    members.insert(position + 1 if after else position, member)
    return True


def split_latent_record(record, part_of) -> Tuple[object, Dict[object, list]]:
    """Share the pass-through elements of ``record`` out among the parts of a cut cable.

    ``part_of(element)`` names the part an element goes to, or None for the
    part that kept the cable: an element at the cut, and one whose feature
    cannot be named, stay there. Each part's elements keep their order. The
    answer is ``(record, {part: [elements]})``: ``record`` with the elements
    that stay, in its own shape (a v1.5.0 list stays a list), and the
    elements of each other part, as stored (not copies). An element that is
    not a feature's entry, as the readers skip it, stays.
    """
    listed = record.get("elements") if isinstance(record, dict) else record
    if not isinstance(listed, list):
        return record, {}
    staying, moving = [], {}
    for element in listed:
        part = part_of(element) if isinstance(element, dict) else None
        if part is None:
            staying.append(element)
        else:
            moving.setdefault(part, []).append(element)
    if not moving:
        return record, {}
    if isinstance(record, dict):
        kept = dict(record)
        kept["elements"] = staying
        return kept, moving
    return staying, moving


def retarget_element(data, old_pair, new_pair, element_uuid, store=True) -> bool:
    """Point the pass-through elements that name the element at ``old_pair`` at its new place; True when one
    changed.

    Change element type moved the element, holding the FiberQ ID
    ``element_uuid``, from ``old_pair`` to ``new_pair``; ``new_pair`` is None
    when the copy's feature number is not saved yet. An element of the entry
    names it when it keeps that FiberQ ID, or keeps none and names
    ``old_pair``. Each gets ``new_pair``, and, with ``store``, the FiberQ ID
    where it keeps none.
    """
    new = _settled(new_pair)
    value = uuid_text(element_uuid)
    changed = False
    for record in _all_records(data):
        for element in _elements(record):
            here = (element.get("layer_id"), element.get("fid"))
            own = uuid_text(element.get(ELEMENT_UUID))
            if own:
                ours = bool(value) and own == value
            else:
                ours = pair_of(element) is not None and same_pair(here, old_pair)
            if not ours:
                continue
            if store and value and not own:
                element[ELEMENT_UUID] = value
                changed = True
            if new is not None and not same_pair(here, new):
                element["layer_id"], element["fid"] = new
                changed = True
    return changed


# --- QGIS: the project's entries -------------------------------------------------

def _read(project, key, expect):
    """One entry, parsed, or None when it is absent, unreadable or of another shape: the heal leaves such an entry
    to the reader that reports it."""
    raw = project.readEntry(SCOPE, key, "")[0]
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or expect not in data:
        return None
    return data


def _entries_unreadable(project) -> bool:
    """True when the project's entries were saved by a newer QGIS than this one can read (QGIS 4 in QGIS 3)."""
    from ..utils.compat import QGIS_VERSION_INT
    from .project_compat import opened_a_newer_project

    return opened_a_newer_project(project.lastSaveVersion().majorVersion(), QGIS_VERSION_INT // 10000, True)


def read_entries(project):
    """``(relations, pass-through)``: the two entries of ``project``, parsed, each None when it is absent,
    unreadable or of another shape, both None when a newer QGIS than this one saved them. What Cut
    infrastructure's pass after the save changes and writes back."""
    if _entries_unreadable(project):
        return None, None
    return _read(project, RELATIONS_KEY, "relations"), _read(project, LATENT_KEY, "cables")


def point_layers(project) -> list:
    """The valid point layers of ``project`` whose name the FiberQ schema resolves."""
    from .cable_links import is_fiberq_point_layer

    return [layer for layer in project.mapLayers().values() if is_fiberq_point_layer(layer)]


def _saved(project, layer_id, fid) -> bool:
    """True for a feature number a save gave: not temporary, not an add waiting in an open edit session."""
    if fid < 0:
        return False
    layer = project.mapLayer(layer_id)
    buffer = layer.editBuffer() if layer is not None and hasattr(layer, "editBuffer") else None
    return buffer is None or not buffer.isFeatureAdded(fid)


class _Lookup:
    """What one heal reads of the project: each stored pair by feature number, then the holders of the FiberQ IDs
    whose pair does not hold them.

    ``before`` is ``{layer id: {fid: FiberQ ID}}`` of layers a save numbered
    again, as they were before it: a pair naming one of them is read there.
    """

    def __init__(self, project, before=None):
        from .cable_links import _Rules

        self.project = project
        self.before = dict(before or {})
        self.doubled = {layer_id: {value for value, count in Counter(uuids.values()).items() if value and count > 1}
                        for layer_id, uuids in self.before.items()}
        self.rules = {"cable": _Rules(project), "element": _Rules(project, point_layers(project))}
        self.at = {}
        self.holders = {"cable": {}, "element": {}}
        self.ambiguous = 0

    def read(self, refs):
        """Read ``refs``, ``{kind: [(pair, FiberQ ID)]}``, as the module docstring says."""
        from qgis.core import QgsFeatureRequest, QgsVectorLayer

        from .identity_sync import holders_of
        from ..utils import uuid_utils

        wanted = {}
        for found in refs.values():
            for pair, _value in found:
                if pair is not None and pair[0] not in self.before:
                    wanted.setdefault(pair[0], set()).add(pair[1])
        for layer_id, fids in wanted.items():
            layer = self.project.mapLayer(layer_id)
            if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
                continue
            index = layer.fields().indexOf(uuid_utils.FIBERQ_UUID_FIELD)
            request = QgsFeatureRequest().setFilterFids(sorted(fids)).setFlags(QgsFeatureRequest.Flag.NoGeometry)
            request.setSubsetOfAttributes([index] if index >= 0 else [])
            for feature in layer.getFeatures(request):
                value = feature.attribute(index) if 0 <= index < feature.attributeCount() else None
                self.at.setdefault((layer_id, feature.id()), uuid_text(value))
        for kind, found in refs.items():
            rules = self.rules[kind]
            full, first = set(), {}
            for pair, value in found:
                if not value:
                    filled = self._before(pair) if pair is not None else ""
                    filled = filled or (self.at.get(pair, "") if pair is not None else "")
                    if filled:
                        full.add(filled)
                elif pair is None or self.at.get(pair) != value:
                    layer = rules.by_id.get(pair[0]) if pair is not None else None
                    if layer is not None and kind == "element":
                        first.setdefault(layer.id(), set()).add(value)
                    else:
                        full.add(value)
            holders = self.holders[kind]
            if full:
                holders.update(holders_of(self.project, full, layers=rules.layers))
            for layer_id, values in first.items():
                values = values - set(holders)
                if values:
                    holders.update(holders_of(self.project, values, first_layer=rules.by_id[layer_id],
                                              layers=rules.layers,
                                              stop=lambda _value, holder, here=layer_id: holder.layer_id == here))

    def _before(self, pair) -> str:
        uuids = self.before.get(pair[0])
        return uuids.get(pair[1], "") if uuids is not None else ""

    def dead(self, layer_id, fid, value) -> bool:
        """The ``dead`` of :func:`park_latent`: no cable holds ``value``, saved or not, and the key's feature holds
        another FiberQ ID; in a layer a save numbered again, the key named no feature before the save, or one
        holding another FiberQ ID. False when the key's layer is not in the project, or is not a cable layer FiberQ
        reads (one renamed, say: the holders are looked up in those layers alone), or its feature holds no FiberQ
        ID."""
        if not value or self.holders["cable"].get(value) or self.project.mapLayer(layer_id) is None:
            return False
        if layer_id not in self.rules["cable"].by_id:
            return False
        if layer_id in self.before:
            uuids = self.before[layer_id]
            if fid not in uuids:
                return True
            held = uuids[fid]
        else:
            held = self.at.get((layer_id, fid), "")
        return bool(held) and held != value

    def _near(self, kind, value, layer_id) -> list:
        rules = self.rules[kind]
        own = rules.own_source(None, layer_id)
        return [holder for holder in self.holders[kind].get(value, []) if rules.is_near(holder.layer_id, own)]

    def fill(self, kind):
        """The ``resolve_pair`` of the heal, for ``kind``: the FiberQ ID an entry with none may keep, or None."""
        from .cable_links import _vouched

        def resolve(layer_id, fid):
            if layer_id in self.before:
                value = self._before((layer_id, fid))
                if not value or value in self.doubled[layer_id]:
                    return None
                return value if len(self._near(kind, value, layer_id)) == 1 else None
            value = self.at.get((layer_id, fid), "")
            if not value or not _saved(self.project, layer_id, fid):
                return None
            if _vouched(value, (layer_id, fid)):
                return value
            near = [(holder.layer_id, holder.fid) for holder in self._near(kind, value, layer_id)]
            return value if near == [(layer_id, fid)] else None
        return resolve

    def follow(self, kind):
        """The ``resolve_uuid`` of the heal, for ``kind``: the saved feature ``value`` names, or None."""
        from .cable_links import AMBIGUOUS, OK, _by_uuid

        def resolve(value, layer_id, fid):
            if layer_id not in self.before and self.at.get((layer_id, fid)) == value:
                return (layer_id, fid)
            rules = self.rules[kind]
            own = rules.own_source(None, layer_id)
            resolution = _by_uuid(rules, self.holders[kind].get(value, []), layer_id, fid, own)
            if resolution.status == AMBIGUOUS:
                self.ambiguous += 1
            if resolution.status != OK:
                return None
            holder = resolution.holder
            if not _saved(self.project, holder.layer_id, holder.fid):
                return None
            return (holder.layer_id, holder.fid)
        return resolve


def _references(relations, latent) -> dict:
    """``{kind: [(pair, FiberQ ID)]}`` of everything the entries name."""
    cables, elements = [], []
    for relation in _relations(relations):
        for member in _members(relation):
            cables.append((pair_of(member), member_uuid(member)))
    for key, record in _records(latent).items():
        cables.append((key_pair(key), record_uuid(record)))
        for element in _elements(record):
            elements.append((pair_of(element), element_uuid(element)))
    for value, record in _detached(latent).items():
        cables.append((None, uuid_text(value)))
        for element in _elements(record):
            elements.append((pair_of(element), element_uuid(element)))
    return {"cable": cables, "element": elements}


def heal_entries(project, before=None, renamed=None) -> bool:
    """Heal the relations and pass-through entries of ``project`` (the module docstring); True when it ran to its
    end, False when the entries were saved by a newer QGIS than this one reads.

    ``before`` is ``{layer id: {fid: FiberQ ID}}`` of the layers a save
    numbered again, as they were before it, and ``renamed`` ``{old id: new id}``
    of those it built again under another id with their numbers kept: the
    keeping through Save all gives them. An entry is written only when it
    changed.
    """
    from qgis.PyQt.QtCore import QCoreApplication

    from .project_store import write_json_entry

    if _entries_unreadable(project):
        return False
    relations = _read(project, RELATIONS_KEY, "relations")
    latent = _read(project, LATENT_KEY, "cables")
    if not _relations(relations) and not _records(latent) and not _detached(latent):
        return True
    renamed_now = rename_layers(relations, latent, renamed)
    lookup = _Lookup(project, before)
    lookup.read(_references(relations, latent))
    notes = Counter()
    healed_relations = heal_relations(relations, lookup.fill("cable"), lookup.follow("cable")) if relations else False
    healed_latent = False
    if latent:
        # First, so that the cable now at the key of a record set aside can have it.
        parked = park_latent(latent, lookup.dead)
        if parked:
            logger.info(f"{parked} pass-through record(s) of cables that are gone were set aside under their "
                        f"cable's FiberQ ID: the cables now at their keys can have records of their own")
        healed_latent = heal_latent(latent, lookup.fill("cable"), lookup.follow("cable"), lookup.fill("element"),
                                    lookup.follow("element"), notes) or bool(parked)
    written = []
    if relations and (healed_relations or renamed_now):
        what = QCoreApplication.translate('FiberQStore', "Optical relations")
        if write_json_entry(SCOPE, RELATIONS_KEY, relations, what, project=project):
            written.append("relations")
    if latent and (healed_latent or renamed_now):
        what = QCoreApplication.translate('FiberQStore', "Pass-through elements")
        if write_json_entry(SCOPE, LATENT_KEY, latent, what, project=project):
            written.append("pass-through elements")
    if written:
        logger.info(f"The {' and '.join(written)} now name their cables and elements as they are now")
    if lookup.ambiguous or notes["kept"]:
        logger.warning(f"{lookup.ambiguous} relation member(s) or pass-through record(s) or element(s) name a FiberQ "
                       f"ID that several features hold, and {notes['kept']} pass-through record(s) could not take "
                       f"their cable's key, which another record holds: they were left as they are")
    return True


def storable_uuids(project, items, kind="cable") -> set:
    """The ``(FiberQ ID, layer id, fid)`` of ``items`` that may be stored: each ID names its feature alone.

    One look at the project for all of them: an ID FiberQ made for that very
    feature needs none, otherwise the near layers' holders of the ID must be
    that feature alone. ``kind`` is 'cable' (members and records) or 'element'.
    """
    from .cable_links import _Rules, _vouched
    from .identity_sync import holders_of

    items = [(uuid_text(value), uuid_text(layer_id), _whole(fid)) for value, layer_id, fid in items]
    items = [item for item in items if item[0] and item[1] and isinstance(item[2], int)]
    if not items:
        return set()
    rules = _Rules(project) if kind == "cable" else _Rules(project, point_layers(project))
    looked = {value for value, layer_id, fid in items if not _vouched(value, (layer_id, fid))}
    found = holders_of(project, looked, layers=rules.layers) if looked else {}
    storable = set()
    for value, layer_id, fid in items:
        if _vouched(value, (layer_id, fid)):
            storable.add((value, layer_id, fid))
            continue
        own = rules.own_source(None, layer_id)
        near = [(holder.layer_id, holder.fid) for holder in found.get(value, []) if rules.is_near(holder.layer_id, own)]
        if near == [(layer_id, fid)]:
            storable.add((value, layer_id, fid))
    return storable


#: The cable layers the dialogs list, by the names they have been given (list_all_cables).
LISTED_CABLE_LAYERS = ("Kablovi_podzemni", "Kablovi_vazdusni", "Underground cables", "Aerial cables")


def listed_cables(project=None) -> list:
    """``[{layer_id, fid, fiberq_uuid}]`` of the cables the dialogs list: no geometry, one column."""
    from qgis.core import QgsFeatureRequest, QgsProject, QgsVectorLayer, QgsWkbTypes

    from ..utils import uuid_utils

    project = project if project is not None else QgsProject.instance()
    items = []
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer) or layer.name() not in LISTED_CABLE_LAYERS:
            continue
        if layer.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
            continue
        index = layer.fields().indexOf(uuid_utils.FIBERQ_UUID_FIELD)
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        request.setSubsetOfAttributes([index] if index >= 0 else [])
        for feature in layer.getFeatures(request):
            value = feature.attribute(index) if 0 <= index < feature.attributeCount() else None
            items.append({"layer_id": layer.id(), "fid": int(feature.id()), LISTED_UUID: uuid_text(value)})
    return items


def layers_named(project) -> set:
    """The layer ids the relations and pass-through entries name, read as they are stored."""
    relations = _read(project, RELATIONS_KEY, "relations")
    latent = _read(project, LATENT_KEY, "cables")
    named = set()
    for found in _references(relations, latent).values():
        named.update(pair[0] for pair, _value in found if pair is not None)
    return named


__all__ = [
    "DETACHED", "ELEMENT_UUID", "LATENT_KEY", "LISTED_UUID", "MEMBER_UUID", "RECORD_UUID", "RELATIONS_KEY", "SCOPE",
    "add_member_next_to", "cable_key", "cable_names", "detached_key", "element_matches", "element_uuid",
    "entries_changed", "entries_naming", "heal_entries", "heal_latent", "heal_relations", "is_detached_key",
    "key_pair", "latent_elements", "latent_keys_by_uuid", "latent_record", "latent_record_key", "layers_named",
    "listed_cables", "listed_pair", "member_matches", "member_names", "member_targets", "member_uuid", "pair_of",
    "park_latent", "point_layers",
    "read_entries", "record_uuid", "relation_names", "rename_layers", "retarget_element", "same_pair",
    "set_aside_elements", "split_latent_record", "storable_uuids", "unwatch", "uuid_text", "watch",
]
