"""
FiberQ - Slack loops and fibre breaks keep naming their cable when they are saved

A slack loop or a fibre break names its cable by the cable's layer and feature
number and by its FiberQ ID (:mod:`fiberq.core.cable_links`). FiberQ's own
tools write both; a row added or edited with QGIS's own tools may carry only
one of them, or two that disagree. :class:`LinkSync` keeps them together when
the slack or fibre break layer is saved
(:func:`~fiberq.core.cable_links.keep_links_in_buffer`): an added row gets its
cable's FiberQ ID, an edited reference wins over the other one, and a row
already consistent is not written.

It is a hook of :mod:`fiberq.core.commit_dispatch`, which calls
:meth:`LinkSync.sweep` from the one ``beforeCommitChanges`` slot every layer
has, after the FiberQ ID sweep: a cable added in the same transaction has its
FiberQ ID by then. It looks only at the slack and fibre break layers among the
layers the dispatcher hands it.

In an automatic transaction group the edit buffer lists every add and edit of
the session at each save, so the hook keeps, for each slack or fibre break
layer, the rows as its last save left them, and treats such a row as saved at
the next save of the same session. A layer's record goes when its next edit
session starts (``editingStarted``, connected when the first row is recorded),
when the layer is removed, and at :meth:`LinkSync.detach`.

Buffered transaction groups emit no pre-commit signal, so nothing is kept
there; the hook says so once per slack or fibre break layer.

**Slack totals** (WP5-FU-18). A cable's ``slack_m`` and ``total_len_m``
follow the slack loops QGIS's own tools add, delete, measure again or move to
another cable. At the save of a slack layer, after link keeping,
:meth:`LinkSync.sweep` notes the cable references the save changes the slack
of (:func:`~fiberq.core.cable_links.links_a_save_changes`); a save that was
refused emits no ``afterCommitChanges``, and the next one notes them again.
Once the save went through, the dispatcher calls :meth:`LinkSync.after_commit`,
which re-totals those cables
(:meth:`~fiberq.core.slack_manager.SlackManager.retotal_cables`): into the
session the user keeps open on a cable layer, unsaved, or else in one session
of FiberQ's own per cable layer, committed. A cable whose figures are already
right is not written. Only where layers are edited and saved one by one: in a
transaction group a slack layer's save cannot be read that way and a cable
written after it would crash QGIS or be lost, so there the hook says once per
slack layer that slack totals do not follow QGIS's own edits, and Validate's
rule D4 reports a stale total. Buffered groups emit no pre-commit signal at
all, so nothing is noted there.

FiberQ's own slack commands re-total their cables themselves: Place slack,
Generate terminal slacks and Delete selected run inside
:func:`fiberq_retotals`, where a save notes its cables for later, and on
leaving it only those the command did not re-total
(:func:`note_retotalled`) are, such as a loop the user deleted earlier that
the command's save carried. Save all and the moves of layers into the
GeoPackage run inside it too, so their cables are re-totalled once every layer
has moved, on the cables the rows named before the move. FiberQ's own rewrite
of the cable references runs inside :func:`relinking`, where nothing is
noted: naming a loop's cable again changes no slack total.

**Relations and pass-through elements.** When the project is saved
(``writeProject``), :meth:`LinkSync._write_project` heals the two project
entries that name cables and elements by their pair
(:func:`~fiberq.core.link_entries.heal_entries`), before QGIS writes them to
the file. Only when they may be stale: the flag is set when the hook attaches,
when a project is cleared (as another one opens), when a cable or FiberQ point
layer is added or removed, at every save in which the dispatcher hands
:meth:`LinkSync.sweep` a cable or FiberQ point layer with changes (in an
automatic transaction group it hands every FiberQ layer of the group, changed
or not), and when FiberQ itself writes the entries or moves what they name
(:func:`~fiberq.core.link_entries.entries_changed`). A heal that ran to its
end clears it, except in buffered transaction groups, where no save reaches
the sweep: there the entries are healed at every save.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import functools
from contextlib import contextmanager
from typing import Dict, Optional

from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ..i18n import safe_format
from ..utils.commit_window import (BUFFER, NONE, OPEN_TRANSACTION, commit_window, is_passthrough, plain_edit_mode,
                                   uses_buffered_groups)
from ..utils.errors import OperationErrors
from ..utils.logger import get_logger
from ..utils.uuid_utils import is_blank
from . import cable_links, link_entries

logger = get_logger(__name__)

_TITLE = QT_TRANSLATE_NOOP('FiberQLinks', "Cable references")
_AMBIGUOUS = QT_TRANSLATE_NOOP(
    'FiberQLinks',
    "a slack loop names its cable by the FiberQ ID {uuid}, which more than one cable holds, so no cable total was "
    "updated for it")
_NOT_FOLLOWED = QT_TRANSLATE_NOOP(
    'FiberQLinks',
    "{count} cable(s) whose slack loops changed could not be found again after the save, which numbered them again, "
    "so their slack totals were not updated")

#: :func:`fiberq_retotals`, as one dict for the whole module: how deep it is open, the cable references a save
#: inside it noted, ``[(slack layer id, {(cable FiberQ ID, cable layer id, cable fid)})]``, the cables the command
#: re-totalled itself (:func:`note_retotalled`), and the moves of the saves made inside it (:func:`note_moves`).
_CALLER = {"depth": 0, "pending": [], "done": set(), "moved": []}

#: How deep :func:`relinking` is open.
_RELINKING = {"depth": 0}


class LinkSync:
    """Keeps the cable references of slack loops and fibre breaks when their layer is saved, and the cables'
    slack totals.

    One instance per plugin load, a hook of
    :class:`~fiberq.core.commit_dispatch.CommitDispatch`. :meth:`attach` and
    :meth:`detach` are safe to call twice. ``slack_manager`` is a callable
    giving the plugin's :class:`~fiberq.core.slack_manager.SlackManager`; with
    none, the cable references are kept and the slack totals are not followed.
    """

    #: The attached instance, which :func:`fiberq_retotals` re-totals through when it closes.
    current = None

    def __init__(self, project=None, slack_manager=None):
        self._project = project
        self._slack_manager = slack_manager
        self._attached = False
        #: The project signals connected, as (name, slot), so detach() disconnects exactly those.
        self._project_slots = []
        #: layer id -> {fid: (cable layer id, cable fid, cable FiberQ ID)}: the rows
        #: as the last save of the edit session left them (automatic groups).
        self._records: Dict[str, dict] = {}
        #: layer id -> [(signal name, partial)] connected when a row was first recorded there.
        self._record_slots: Dict[str, list] = {}
        #: Layer ids already told about buffered transaction groups.
        self._warned_buffered = set()
        #: True while the relations and pass-through entries may name a cable or an element by a pair that no
        #: longer holds it (the module docstring).
        self._stale = True
        #: slack layer id -> the cable references its save changes the slack of, set at every sweep of that
        #: layer and taken when its save went through.
        self._stash: Dict[str, set] = {}
        #: Slack layer ids already told that slack totals do not follow QGIS's edits in transaction groups.
        self._warned_groups = set()
        #: True while :meth:`_retotal` writes, so that nothing it sets off re-totals again.
        self._retotaling = False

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
                           ("cleared", self._project_cleared),
                           ("writeProject", self._write_project)):
            getattr(project, name).connect(slot)
            self._project_slots.append((name, slot))
        self._attached = True
        self._stale = True
        LinkSync.current = self
        link_entries.watch(self)
        self._layers_added(list(project.mapLayers().values()))

    def detach(self):
        """Disconnect everything; nothing is kept afterwards. Safe to call twice."""
        link_entries.unwatch(self)
        for layer_id in list(self._record_slots):
            self._forget_layer(layer_id)
        connected, self._project_slots = self._project_slots, []
        for name, slot in connected:
            try:
                getattr(self.project, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"Cable reference keeping could not leave the project's {name}: {e}")
        self._attached = False
        if LinkSync.current is self:
            LinkSync.current = None
        self._records.clear()
        self._warned_buffered.clear()
        self._stash.clear()
        self._warned_groups.clear()

    def _project_cleared(self, *_signal_extras):
        """The project was closed or another one opened: its rows' records mean nothing now."""
        try:
            self._stale = True
            for layer_id in list(self._record_slots):
                self._forget_layer(layer_id)
            self._records.clear()
            self._warned_buffered.clear()
            self._stash.clear()
            self._warned_groups.clear()
        except Exception as e:
            logger.warning(f"Cable reference keeping could not empty its records of the project: {e}")

    def _layers_added(self, layers):
        try:
            if any(_names_entries(layer) for layer in layers or []):
                self._stale = True
            if not uses_buffered_groups(self.project):
                return
            for layer in layers or []:
                if not cable_links.is_link_layer(layer) or layer.id() in self._warned_buffered:
                    continue
                self._warned_buffered.add(layer.id())
                logger.warning(
                    f"{layer.name()}: the project saves through buffered transaction groups, which emit no "
                    "pre-commit signal, so a slack loop or fibre break added or edited there with QGIS's own "
                    "tools keeps the cable references it was given: Validate's rules B1-B3 report one that "
                    "names no cable.")
        except Exception as e:
            logger.warning(f"Cable reference keeping could not look at the layers added: {e}")

    def _layers_will_be_removed(self, payload):
        """``layersWillBeRemoved`` carries layer ids; its overload carries layers."""
        for item in payload or []:
            try:
                layer_id = item if isinstance(item, str) else item.id()
                if _names_entries(self.project.mapLayer(layer_id)):
                    self._stale = True
            except (AttributeError, RuntimeError) as e:
                logger.warning(f"Cable reference keeping could not identify a layer being removed: {e}")
                continue
            self._forget_layer(layer_id)
            self._warned_buffered.discard(layer_id)
            self._stash.pop(layer_id, None)
            self._warned_groups.discard(layer_id)

    def _forget_layer(self, layer_id):
        """Drop a layer's record and disconnect what was connected for it."""
        self._records.pop(layer_id, None)
        slots = self._record_slots.pop(layer_id, [])
        if not slots:
            return
        try:
            layer = self.project.mapLayer(layer_id)
        except RuntimeError as e:
            logger.warning(f"Cable reference keeping could not reach layer {layer_id}: {e}")
            return
        if layer is None:
            return  # deleted, and its connections with it
        for name, slot in slots:
            try:
                getattr(layer, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"Cable reference keeping was not connected to {name} of layer {layer_id}: {e}")

    def _watch(self, layer):
        """Connect ``layer``'s ``editingStarted``, the one signal that starts its session over, once."""
        layer_id = layer.id()
        if layer_id in self._record_slots:
            return
        slot = functools.partial(self._editing_started, layer_id)
        layer.editingStarted.connect(slot)
        self._record_slots[layer_id] = [("editingStarted", slot)]

    def _editing_started(self, layer_id, *_signal_extras):
        """A new edit session: nothing in it is recorded yet."""
        try:
            self._forget_layer(layer_id)
        except Exception as e:
            logger.warning(f"Cable reference keeping could not start over on layer {layer_id}: {e}")

    # --- the sweep --------------------------------------------------------

    @staticmethod
    def title() -> str:
        """The operation a failed sweep is reported under, in the user's language."""
        return QCoreApplication.translate('FiberQLinks', _TITLE)

    def sweep(self, layers, errors=None) -> int:
        """Keep the cable references of the slack and fibre break layers among ``layers``; how many were written.

        Called by :mod:`fiberq.core.commit_dispatch` from inside the commit, with
        the FiberQ layers whose buffers may be written now. A refused write goes
        to ``errors``. Then, for each slack layer among them, note the cable
        references the save changes the slack of (the module docstring),
        replacing whatever an earlier save of that layer left.
        """
        if not self._attached:
            return 0
        # A layer this save changes: in an automatic transaction group every FiberQ layer of the group comes here,
        # and isModified() tells the ones the session changed since its last save from the others (an Undo leaves
        # it set), as measured on QGIS 3.22, 3.40 and 4.4, rows added and saved while editing went on included.
        if any(_names_entries(layer) and layer.isModified() for layer in layers):
            self._stale = True
        written = 0
        for layer in layers:
            if not cable_links.is_link_layer(layer):
                continue
            slack = cable_links.is_slack_layer(layer)
            if slack:
                # Never what a refused save of this layer noted: whatever happens below, it is replaced.
                self._stash[layer.id()] = set()
            if layer.editBuffer() is None:
                continue
            record = self._records.setdefault(layer.id(), {}) if is_passthrough(layer) else None
            try:
                written += cable_links.keep_links_in_buffer(layer, self.project, errors, record)
            finally:
                if record:
                    self._watch(layer)
                elif record is not None:
                    self._records.pop(layer.id(), None)
            if slack:
                self._stash[layer.id()] = self._collect(layer)
        return written

    def _collect(self, layer) -> set:
        """The cable references the pending save of slack layer ``layer`` changes the slack of; none outside an
        ordinary edit buffer, inside :func:`relinking`, or with no slack manager."""
        if self._slack_manager is None or _RELINKING["depth"]:
            return set()
        window = commit_window(layer)
        if window == OPEN_TRANSACTION:
            if layer.id() not in self._warned_groups:
                self._warned_groups.add(layer.id())
                logger.warning(
                    f"{layer.name()}: the project saves through transaction groups, so a cable's slack total does "
                    "not follow the slack loops added, deleted or changed there with QGIS's own tools: Validate's "
                    "rule D4 reports a stale total.")
            return set()
        if window != BUFFER or not plain_edit_mode(self.project):
            return set()
        return cable_links.links_a_save_changes(layer, self.project)

    def after_commit(self, layer, errors=None) -> int:
        """``layer``'s save went through: re-total the cables its sweep noted; how many were written.

        Called by :mod:`fiberq.core.commit_dispatch` from ``afterCommitChanges``.
        What the sweep noted is taken first, whatever comes next. Nothing is
        re-totalled unless ``layer`` is a slack layer now, the project edits
        and saves its layers one by one, and the save changed a loop. Inside
        :func:`fiberq_retotals` the references wait for it to close. The
        re-total reports under the slack heading (:meth:`retotal_noted`), not
        into ``errors``, the dispatcher's collector for this hook.
        """
        links = self._stash.pop(layer.id(), None)
        if not cable_links.is_slack_layer(layer) or not plain_edit_mode(self.project) or not links:
            return 0
        if _CALLER["depth"]:
            _CALLER["pending"].append((layer.id(), set(links)))
            return 0
        return self.retotal_noted([(layer.id(), links)])

    def retotal_noted(self, pending, done=frozenset(), moves=()) -> int:
        """Re-total the cables the references of ``pending``, ``[(slack layer id, references)]``, name now, less
        those in ``done``; how many were written. Under the slack heading, absorbing whatever goes wrong."""
        from .slack_manager import slack_operation
        written = 0
        with OperationErrors(slack_operation(), None, absorb=True) as errors:
            written = self._retotal(self._cables(pending, done, moves, errors), errors)
        return written

    def _cables(self, pending, done, moves, errors) -> set:
        """``{(cable layer id, cable fid)}`` the references of ``pending``, ``[(slack layer id, references)]``,
        name now, less those in ``done`` (:func:`note_retotalled`). A reference by feature number alone follows
        ``moves`` (:func:`note_moves`).

        A reference whose FiberQ ID is in ``done``, or one without an ID whose
        pair is, is left out before anything is resolved. Any other is
        resolved: one whose cable is gone is left out, one whose ID more than
        one cable holds is reported, and one whose cable is in ``done`` is left
        out, so a pair that has gone stale still leads to the cable the
        reference's ID names.
        """
        links, lost = {}, 0
        for layer_id, references in pending:
            for reference in sorted(references, key=str):
                followed = _followed(reference, moves)
                if followed is None:
                    lost += 1
                    continue
                if _named_done(followed, done):
                    continue
                links.setdefault(layer_id, set()).add(followed)
        if lost:
            errors.add(None, safe_format(QCoreApplication.translate('FiberQLinks', _NOT_FOLLOWED), _NOT_FOLLOWED,
                                         count=lost))
        cables = set()
        for layer_id, references in links.items():
            keyed = dict(enumerate(sorted(references, key=str)))
            resolved = cable_links.resolve_links(self.project, keyed, self.project.mapLayer(layer_id))
            for key, resolution in sorted(resolved.items()):
                value = keyed[key][0]
                if resolution.status == cable_links.AMBIGUOUS:
                    errors.add(None, safe_format(QCoreApplication.translate('FiberQLinks', _AMBIGUOUS), _AMBIGUOUS,
                                                 uuid=value))
                if resolution.status != cable_links.OK:
                    continue
                holder = resolution.holder
                if _key("pair", holder.layer_id, holder.fid) in done or (value and _key("uuid", value) in done):
                    continue
                cables.add((holder.layer_id, holder.fid))
        return cables

    def _retotal(self, cables, errors) -> int:
        """Re-total ``cables``, ``{(cable layer id, cable fid)}``; how many were written.

        Only on cable layers a write may reach now (not being edited, or in an
        ordinary edit buffer), only while layers are edited and saved one by
        one, and only through the plugin's slack manager, which counts every
        loop of each cable's slack layers and never creates a slack layer.
        """
        if self._retotaling or not cables or self._slack_manager is None or not plain_edit_mode(self.project):
            return 0
        manager = self._slack_manager()
        if manager is None:
            return 0
        windows = {}
        for layer_id in {layer_id for layer_id, _fid in cables}:
            cable_layer = self.project.mapLayer(layer_id)
            windows[layer_id] = commit_window(cable_layer) if cable_layer is not None else None
        writable = {(layer_id, fid) for layer_id, fid in cables if windows[layer_id] in (NONE, BUFFER)}
        if not writable:
            return 0
        self._retotaling = True
        try:
            return manager.retotal_cables(writable, errors)
        finally:
            self._retotaling = False

    # --- the relations and pass-through entries ----------------------------

    def entries_changed(self, project=None):
        """FiberQ wrote the entries of ``project`` (any project when None), or moved what they name."""
        if project is None or self._project is None or project is self._project:
            self._stale = True

    def _write_project(self, *_signal_extras):
        """``writeProject``: heal the entries before QGIS writes them, when they may be stale (the module
        docstring)."""
        try:
            if not self._attached or not self._stale:
                return
            if link_entries.heal_entries(self.project) and not uses_buffered_groups(self.project):
                self._stale = False
        except Exception as e:
            logger.warning(f"The relations and pass-through elements were saved as they were, without being "
                           f"checked against their cables and elements: {e}")


def _names_entries(layer) -> bool:
    """True for a layer whose features the relations and pass-through entries name: a cable layer or a FiberQ
    point layer, judged now."""
    if layer is None:
        return False
    return cable_links.is_cable_layer(layer) or cable_links.is_fiberq_point_layer(layer)


def _text(value) -> str:
    """A layer id or a FiberQ ID as text, stripped; '' for a blank value."""
    return "" if is_blank(value) else str(value).strip()


def _key(kind, *parts) -> tuple:
    """A cable as :func:`note_retotalled` keeps it: ``("uuid", FiberQ ID)`` or ``("pair", layer id, fid)``."""
    if kind == "uuid":
        return ("uuid", _text(parts[0]))
    return ("pair", _text(parts[0]), int(parts[1]))


def _named_done(reference, done) -> bool:
    """True for ``reference``, ``(cable FiberQ ID, cable layer id, cable fid)``, when ``done`` holds its FiberQ ID,
    or, for a reference without one, its pair."""
    value, layer_id, number = reference
    if _text(value):
        return _key("uuid", value) in done
    return number is not None and _key("pair", layer_id, number) in done


def _followed(reference, moves):
    """``reference``, ``(cable FiberQ ID, cable layer id, cable fid)``, as it names its cable after the saves
    ``moves`` (:func:`note_moves`), in the order they ran; None when it cannot be followed. A reference with a
    FiberQ ID names its cable wherever the cable went; one by feature number alone takes the FiberQ ID its cable
    had before a move that numbered it again, or the layer's new id."""
    value, layer_id, number = reference
    if value:
        return reference
    for moved in moves:
        move = moved.get(layer_id)
        if move is None:
            continue
        new_id, renumbered, uuids, doubled = move
        if new_id is None:
            return None
        if renumbered:
            value = (uuids or {}).get(number, "") if number is not None else ""
            if not value or value in doubled:
                return None
            return (value, new_id, None)
        layer_id = new_id
    return (value, layer_id, number)


@contextmanager
def relinking():
    """FiberQ names each loop's cable again (Save all's rewrite of the cable references): a save inside notes no
    slack edit, so it re-totals no cable."""
    _RELINKING["depth"] += 1
    try:
        yield
    finally:
        _RELINKING["depth"] -= 1


@contextmanager
def fiberq_retotals():
    """FiberQ's own slack command, or a save of its own, runs inside: what its saves change is re-totalled when
    the outermost one closes, less the cables the command re-totalled itself (:func:`note_retotalled`).

    Re-entrant, and usable as a decorator. Whatever the block raises, the
    depth goes back down and the outermost exit empties what was noted; the
    cables still to do are then re-totalled through the attached
    :class:`LinkSync`, if there is one, under the slack heading, absorbing
    whatever goes wrong.
    """
    _CALLER["depth"] += 1
    try:
        yield
    finally:
        _CALLER["depth"] -= 1
        if _CALLER["depth"] == 0:
            pending, done, moves = _CALLER["pending"], _CALLER["done"], _CALLER["moved"]
            _CALLER["pending"], _CALLER["done"], _CALLER["moved"] = [], set(), []
            sync = LinkSync.current
            if pending and sync is not None and sync._attached:
                sync.retotal_noted(pending, done, moves)


def note_retotalled(cable_layer_id, cable_fid, cable_uuid=None) -> None:
    """FiberQ's own command re-totalled this cable: closing :func:`fiberq_retotals` leaves it alone. Kept by its
    FiberQ ID, when it has one, and by its layer and feature number."""
    if not _CALLER["depth"]:
        return
    _CALLER["done"].add(_key("pair", cable_layer_id, cable_fid))
    if _text(cable_uuid):
        _CALLER["done"].add(_key("uuid", cable_uuid))


def note_moves(moves) -> None:
    """A save moved layers into a GeoPackage: ``{layer id: (its id afterwards or None, numbered again, {fid:
    FiberQ ID} before the move or None, FiberQ IDs held twice there)}``. Inside :func:`fiberq_retotals` a cable
    reference noted before the move is followed through it."""
    if _CALLER["depth"] and moves:
        _CALLER["moved"].append(dict(moves))


def install(project=None, slack_manager=None) -> Optional[LinkSync]:
    """Build and attach a :class:`LinkSync`, or return None if it cannot."""
    try:
        sync = LinkSync(project, slack_manager)
        sync.attach()
        return sync
    except Exception as e:
        logger.warning(f"Slack loops and fibre breaks will not keep their cable references this session: {e}")
        return None
