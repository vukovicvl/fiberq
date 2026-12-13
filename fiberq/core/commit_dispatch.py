"""
FiberQ - One commit-time slot for every layer

FiberQ's commit-time hooks write into a layer's edit buffer just before QGIS
saves it: today :mod:`fiberq.core.length_sync` re-measures the geometries
edited in the layer. Each hook used to connect a ``beforeCommitChanges`` slot
of its own to the layers it followed, which fails in an "Automatic transaction
group" (Project Properties > Data Sources; ``autoTransaction`` on QGIS 3.22)
in two ways:

* QGIS saves the whole group from the ``beforeCommitChanges`` of the layer whose
  save started it, and then commits the group's other layers with the
  transaction already closed. A hook writing from one of those later slots
  crashed QGIS: v1.7.0's length hook died of a segmentation fault there on
  3.22, 3.40, 3.44, 4.0, 4.2 and 4.4 (measured).
* When the layer whose save starts it is one the hook does not follow -- a
  point layer, FiberQ's own Place slack, a table of another plugin in the same
  GeoPackage, or the first layer Save All Edits reaches -- no slot of the hook
  runs while the transaction is open.

So :class:`CommitDispatch` connects **one** slot to every vector layer, and
that slot decides at the commit:

1. :func:`~fiberq.utils.commit_window.commit_window` of the layer being saved;
2. no edit buffer, or the transaction already closed: nothing, since a write
   now would crash QGIS;
3. an ordinary edit buffer: the layer itself, when it is a FiberQ layer;
4. an open transaction: every FiberQ layer that writes into the same
   transaction (:func:`~fiberq.utils.commit_window.transaction_of`), the
   layer being saved first when it is one;
5. each hook is given those layers, in the order the hooks were given, inside
   its own :class:`~fiberq.utils.errors.OperationErrors` that absorbs, so a
   failing hook stops neither the next one nor the save, and nothing reaches
   QGIS's Python error dialog.

A commit that is already being dispatched is not dispatched again: one key per
transaction, or per layer outside one, guards the hooks against a save started
from inside their own writes.

A FiberQ layer is a vector layer whose name the schema resolves
(:func:`~fiberq.models.schema.canonical_layer_name`), judged at the commit, so
a layer renamed into a FiberQ name is followed from its next save. A hook is
an object with ``title()``, the operation its failures are reported under, and
``sweep(layers, errors)``, which writes only into those layers' edit buffers
and leaves alone a layer it has nothing to do with.

**After the save.** Every vector layer also gets one ``afterCommitChanges``
slot, which QGIS calls once the layer's save went through (never after a
refused one). It hands the layer to each hook that has ``after_commit(layer,
errors)``, in the same order and inside the same kind of collector; such a
hook returns at once for a layer it has nothing to do with.
:mod:`fiberq.core.link_sync` re-totals there the cables whose slack loops a
save of QGIS's own changed. A cable layer that re-total saves is another
layer, so its own save runs every hook.

**Why it works.** QGIS's transaction group connects its own
``beforeCommitChanges`` slot when editing starts. This slot is connected when
the layer is added to the project, so it runs first, while the transaction is
still open (measured on 3.22, 3.40, 3.44, 4.0, 4.2 and 4.4). A dispatcher
attached while layers are already being edited (a plugin reload in the middle
of an edit) runs after the group's slot instead. In a save that stops editing
it then sees the transaction closed and writes nothing. In a save that keeps
editing it sees the transaction QGIS has opened again, and what the hooks write
joins that one: it is saved at the next save, or dropped by Discard. QGIS does
not crash either way.

**Buffered transaction groups** (QGIS 3.26+) emit no ``beforeCommitChanges``
at all, so nothing runs there; each hook says once what that costs it.

The per-layer slots, two for each layer, are kept by layer id, dropped when a
layer is removed, and disconnected by ``detach()`` when the plugin unloads,
each by naming the slot.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import functools
from typing import Dict, Optional

from qgis.core import QgsVectorLayer

from ..models.schema import canonical_layer_name
from ..utils.commit_window import BUFFER, OPEN_TRANSACTION, commit_window, transaction_of
from ..utils.errors import OperationErrors
from ..utils.logger import get_logger

logger = get_logger(__name__)


def is_fiberq_layer(layer) -> bool:
    """True for a vector layer whose name the FiberQ schema resolves, judged now."""
    return isinstance(layer, QgsVectorLayer) and canonical_layer_name(layer.name()) is not None


def commit_targets(layer, project) -> list:
    """The FiberQ layers a hook may write into while ``layer`` commits, ``layer`` first.

    Empty when ``layer`` has no edit buffer, or its transaction is already
    closed. In an ordinary edit buffer, ``layer`` alone when it is a FiberQ
    layer. In an open transaction, every FiberQ layer of ``project`` that writes
    into it, whether ``layer`` is a FiberQ layer or not.
    """
    window = commit_window(layer)
    if window == BUFFER:
        return [layer] if is_fiberq_layer(layer) else []
    # The saved layer's transaction, read once for the whole scan below.
    transaction = transaction_of(layer) if window == OPEN_TRANSACTION else None
    if transaction is None:
        return []
    targets = [layer] if is_fiberq_layer(layer) else []
    for other in project.mapLayers().values():
        if other.id() != layer.id() and is_fiberq_layer(other) and transaction_of(other) == transaction:
            targets.append(other)
    return targets


def _guard_key(layer):
    """What one commit is known by while it is dispatched: its transaction, else its layer."""
    transaction = transaction_of(layer)
    if transaction is not None:
        return ("transaction", transaction)
    return ("layer", layer.id())


class CommitDispatch:
    """The one ``beforeCommitChanges`` and one ``afterCommitChanges`` slot of every vector layer, running FiberQ's
    hooks.

    One instance per plugin load. :meth:`attach` connects, :meth:`detach`
    disconnects, and both are safe to call twice.
    """

    def __init__(self, project=None, hooks=()):
        self._project = project
        #: The hooks, in the order they run at every commit.
        self._hooks = list(hooks)
        #: layer id -> the partials connected to that layer's beforeCommitChanges
        #: and afterCommitChanges, in that order (None for one not connected).
        #: Kept so that the disconnect names the same callables: a slot nobody
        #: can name is a slot nobody can disconnect, and a plugin reload would
        #: leave it running every hook twice per save.
        self._slots: Dict[str, tuple] = {}
        #: The project signals connected, as (name, slot), so that detach()
        #: disconnects exactly those.
        self._project_slots = []
        #: The commits being dispatched (see :func:`_guard_key`).
        self._running = set()

    @property
    def project(self):
        if self._project is None:
            from qgis.core import QgsProject
            self._project = QgsProject.instance()
        return self._project

    @property
    def hooks(self) -> list:
        """The hooks, in the order they run."""
        return list(self._hooks)

    # --- wiring -----------------------------------------------------------

    def attach(self):
        """Connect every vector layer of the project, now and as layers are added."""
        if self._project_slots:
            return
        project = self.project
        for name, slot in (("layersAdded", self._layers_added),
                           ("layersWillBeRemoved", self._layers_will_be_removed)):
            getattr(project, name).connect(slot)
            # Recorded as it is connected, so a second connect that raised
            # still leaves the first one where detach() finds it.
            self._project_slots.append((name, slot))
        self._layers_added(list(project.mapLayers().values()))

    def detach(self):
        """Disconnect everything attach() connected. Safe to call twice."""
        slots, self._slots = self._slots, {}
        for layer_id, pair in slots.items():
            self._disconnect_layer(layer_id, pair)
        connected, self._project_slots = self._project_slots, []
        for name, slot in connected:
            try:
                getattr(self.project, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"FiberQ's commit hooks could not leave the project's {name}: {e}")
        self._running.clear()

    def _layers_added(self, layers):
        for layer in layers or []:
            try:
                self._connect_layer(layer)
            except Exception as e:
                logger.warning(f"FiberQ's commit hooks will not run on a layer: {e}")

    def _connect_layer(self, layer):
        if not isinstance(layer, QgsVectorLayer):
            return
        layer_id = layer.id()
        if layer_id in self._slots:
            return  # connecting twice would run every hook twice per save
        before = functools.partial(self._before_commit, layer_id)
        layer.beforeCommitChanges.connect(before)
        # Recorded as each is connected, so a second connect that raised
        # still leaves the first one where detach() finds it.
        self._slots[layer_id] = (before, None)
        after = functools.partial(self._after_commit, layer_id)
        layer.afterCommitChanges.connect(after)
        self._slots[layer_id] = (before, after)

    def _layers_will_be_removed(self, payload):
        """``layersWillBeRemoved`` carries layer ids; its overload carries layers."""
        for item in payload or []:
            try:
                layer_id = item if isinstance(item, str) else item.id()
            except (AttributeError, RuntimeError) as e:
                logger.warning(f"FiberQ's commit hooks could not identify a layer being removed: {e}")
                continue
            pair = self._slots.pop(layer_id, None)
            if pair is not None:
                self._disconnect_layer(layer_id, pair)

    def _disconnect_layer(self, layer_id, pair):
        """Disconnect ``pair``, the layer's two partials as ``_slots`` holds them."""
        # Looked up by id rather than kept: the project hands back only a layer
        # that is still alive, and touching a deleted one would crash QGIS.
        try:
            layer = self.project.mapLayer(layer_id)
        except RuntimeError as e:
            logger.warning(f"FiberQ's commit hooks could not reach layer {layer_id}: {e}")
            return
        if layer is None:
            return  # deleted, and its connections with it
        for name, slot in zip(("beforeCommitChanges", "afterCommitChanges"), pair):
            if slot is None:
                continue
            try:
                getattr(layer, name).disconnect(slot)
            except (RuntimeError, TypeError) as e:
                logger.warning(f"FiberQ's commit hooks were not connected to {name} of layer {layer_id}: {e}")

    # --- the commit -------------------------------------------------------

    def _before_commit(self, layer_id, *_signal_extras):
        """Run every hook on the layers this commit may write into. Never raises."""
        if not self._hooks:
            return
        try:
            layer = self.project.mapLayer(layer_id)
            if layer is None:
                return
            targets = commit_targets(layer, self.project)
            if not targets:
                # Nothing to run, so no key to read: where the slots QGIS
                # calls after a group's commit end.
                return
            key = _guard_key(layer)
        except Exception as e:
            logger.warning(f"FiberQ's commit hooks could not read the layers being saved: {e}")
            return
        if key in self._running:
            return
        self._running.add(key)
        try:
            for hook in self._hooks:
                with OperationErrors(hook.title(), None, absorb=True) as errors:
                    hook.sweep(list(targets), errors)
        except Exception as e:
            # Only a hook that cannot even name itself gets here: everything
            # inside the block above is absorbed by its collector.
            logger.warning(f"FiberQ's commit hooks stopped before the save: {e}")
        finally:
            self._running.discard(key)

    def _after_commit(self, layer_id, *_signal_extras):
        """Hand the saved layer to every hook that follows a save once it went through. Never raises."""
        followers = [hook for hook in self._hooks if hasattr(hook, "after_commit")]
        if not followers:
            return
        try:
            layer = self.project.mapLayer(layer_id)
        except RuntimeError as e:
            logger.warning(f"FiberQ's commit hooks could not reach the saved layer {layer_id}: {e}")
            return
        if layer is None:
            return
        try:
            for hook in followers:
                with OperationErrors(hook.title(), None, absorb=True) as errors:
                    hook.after_commit(layer, errors)
        except Exception as e:
            # Only a hook that cannot even name itself gets here, as in _before_commit.
            logger.warning(f"FiberQ's commit hooks stopped after the save: {e}")


def install(project=None, hooks=()) -> Optional[CommitDispatch]:
    """Build and attach a :class:`CommitDispatch` running ``hooks``, or return None if it cannot.

    ``hooks`` run in the order given; a None among them (a hook that could not
    be installed) is left out.
    """
    try:
        dispatch = CommitDispatch(project, [hook for hook in hooks if hook is not None])
        dispatch.attach()
        return dispatch
    except Exception as e:
        logger.warning(f"FiberQ's commit-time hooks will not run this session: {e}")
        return None
