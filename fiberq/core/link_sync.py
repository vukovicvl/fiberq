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

**Relations and pass-through elements.** When the project is saved
(``writeProject``), :meth:`LinkSync._write_project` heals the two project
entries that name cables and elements by their pair
(:func:`~fiberq.core.link_entries.heal_entries`), before QGIS writes them to
the file. Only when they may be stale: the flag is set when the hook attaches,
when a project is cleared (as another one opens), when a cable or FiberQ point
layer is added or removed, at every save the dispatcher hands a cable or
FiberQ point layer to :meth:`LinkSync.sweep` (in an automatic transaction
group, every save of a group that holds one), and when FiberQ itself writes
the entries or moves what they name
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
from typing import Dict, Optional

from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ..utils.commit_window import is_passthrough, uses_buffered_groups
from ..utils.logger import get_logger
from . import cable_links, link_entries

logger = get_logger(__name__)

_TITLE = QT_TRANSLATE_NOOP('FiberQLinks', "Cable references")


class LinkSync:
    """Keeps the cable references of slack loops and fibre breaks when their layer is saved.

    One instance per plugin load, a hook of
    :class:`~fiberq.core.commit_dispatch.CommitDispatch`. :meth:`attach` and
    :meth:`detach` are safe to call twice.
    """

    def __init__(self, project=None):
        self._project = project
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
        self._records.clear()
        self._warned_buffered.clear()

    def _project_cleared(self, *_signal_extras):
        """The project was closed or another one opened: its rows' records mean nothing now."""
        try:
            self._stale = True
            for layer_id in list(self._record_slots):
                self._forget_layer(layer_id)
            self._records.clear()
            self._warned_buffered.clear()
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
        to ``errors``.
        """
        if not self._attached:
            return 0
        if any(_names_entries(layer) for layer in layers):
            self._stale = True
        written = 0
        for layer in layers:
            if not cable_links.is_link_layer(layer) or layer.editBuffer() is None:
                continue
            record = self._records.setdefault(layer.id(), {}) if is_passthrough(layer) else None
            try:
                written += cable_links.keep_links_in_buffer(layer, self.project, errors, record)
            finally:
                if record:
                    self._watch(layer)
                elif record is not None:
                    self._records.pop(layer.id(), None)
        return written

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


def install(project=None) -> Optional[LinkSync]:
    """Build and attach a :class:`LinkSync`, or return None if it cannot."""
    try:
        sync = LinkSync(project)
        sync.attach()
        return sync
    except Exception as e:
        logger.warning(f"Slack loops and fibre breaks will not keep their cable references this session: {e}")
        return None
