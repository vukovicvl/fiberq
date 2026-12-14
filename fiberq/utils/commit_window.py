"""
FiberQ - When a commit-time hook may write into a layer

A hook that writes from ``beforeCommitChanges`` -- the stored length today --
writes into the committing layer's edit buffer, and in an "Automatic
transaction group" (Project Properties > Data Sources; ``autoTransaction`` on
QGIS 3.22) that buffer writes straight into the database transaction. QGIS
commits that transaction inside the ``beforeCommitChanges`` of the layer whose
save started it, and only then commits the group's other layers, with the
transaction already closed. A write from one of those later slots crashes QGIS
(a segmentation fault, measured on 3.22, 3.40, 3.44, 4.0, 4.2 and 4.4). So a
hook asks :func:`commit_window` first, and writes only in a ``BUFFER`` or an
``OPEN_TRANSACTION``.

``same_transaction`` tells which layers that one open transaction holds: the
layers of one GeoPackage share one ``QgsTransaction`` object, and a second file
has its own. It compares the objects themselves, so no connection string is
parsed.

``still_saving`` tells a write queued for after a save that the save may still
be writing the layer, so the write waits: what FiberQ Undo waits for, and Cut
infrastructure's pass after the save of a cut cable, which also waits while
``buffered_save_running`` sees a buffered group's save that stops editing.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

from qgis.core import Qgis, QgsProject, QgsVectorLayerEditPassthrough
from qgis.PyQt import sip

#: The layer has no edit buffer: it is not being edited.
NONE = "none"
#: An ordinary edit buffer: what is written stays in it until the commit.
BUFFER = "buffer"
#: An automatic group's buffer, with the group's transaction open: a write goes
#: into the transaction and is saved with it.
OPEN_TRANSACTION = "open_transaction"
#: An automatic group's buffer after the group's transaction was committed. A
#: write now crashes QGIS.
CLOSED_TRANSACTION = "closed_transaction"


def commit_window(layer) -> str:
    """What a write into ``layer`` would do right now: one of the four names above."""
    buffer = layer.editBuffer()
    if buffer is None:
        return NONE
    if not isinstance(buffer, QgsVectorLayerEditPassthrough):
        return BUFFER
    if layer.dataProvider().transaction() is None:
        return CLOSED_TRANSACTION
    return OPEN_TRANSACTION


def is_passthrough(layer) -> bool:
    """True when ``layer``'s edits go straight to its data source (an automatic group)."""
    return isinstance(layer.editBuffer(), QgsVectorLayerEditPassthrough)


def transaction_of(layer):
    """An id of the transaction ``layer`` writes into while it is open, else None.

    The address of the provider's ``QgsTransaction``, which every layer of one
    automatic group shares while the group's transaction is open. The provider
    is asked once: a group's save asks this of every FiberQ layer it holds.
    """
    if not is_passthrough(layer):
        return None
    transaction = layer.dataProvider().transaction()
    return None if transaction is None else sip.unwrapinstance(transaction)


def same_transaction(a, b) -> bool:
    """True when ``a`` and ``b`` both write into one open transaction."""
    first = transaction_of(a)
    return first is not None and first == transaction_of(b)


def plain_edit_mode(project) -> bool:
    """True when the project's layers are edited and saved one by one.

    "Disabled" transaction mode; on QGIS 3.22, which has no transaction modes,
    ``autoTransaction()`` off.
    """
    if hasattr(project, "transactionMode"):
        return project.transactionMode() == Qgis.TransactionMode.Disabled
    return not project.autoTransaction()


def uses_buffered_groups(project) -> bool:
    """True in "Buffered transaction groups" (QGIS 3.26+), which emit no pre-commit signal."""
    if not hasattr(project, "transactionMode"):
        return False  # QGIS 3.22 has no transaction modes, buffered or otherwise
    return project.transactionMode() == Qgis.TransactionMode.BufferedGroups


def still_saving(layer, fids) -> bool:
    """True while a save of ``layer`` may still be writing it: a write queued for after the save waits.

    In buffered transaction groups, while ``layer``'s provider holds the
    group's transaction: the save is writing the edit buffers through it. And
    while one of ``fids``, temporary feature numbers of adds, is still an add
    in ``layer``'s edit buffer: the save has not written the adds yet. Code
    that runs an event loop inside a save can run a queued write there. The
    rule FiberQ Undo waits by (``fiberq.core.undo_manager``).
    """
    provider = layer.dataProvider()
    if provider is not None and provider.transaction() is not None and uses_buffered_groups(QgsProject.instance()):
        return True
    buffer = layer.editBuffer()
    return buffer is not None and any(buffer.isFeatureAdded(fid) for fid in fids)


def buffered_save_running(project, layers) -> bool:
    """True while a save of ``project``'s buffered transaction group that stops editing is still running, as
    one of ``layers`` shows it: a write into one of them now would be lost or would save the group again.

    In buffered groups QGIS releases the group's transaction first and then,
    layer by layer in no fixed order, clears each layer's edit buffer and
    emits its ``afterCommitChanges``; a save that stops editing deletes the
    buffer and emits ``editingStopped`` too. The edit buffer group stays
    editing until the last layer is done (measured on QGIS 3.40, 4.2 and
    4.4), so a layer of the group that is no longer editable while the group
    still edits is one this save has already stopped. Code that runs an event
    loop at one of those signals can run a write queued for after the save
    before the save has finished: a write into a layer whose turn has not
    come is cleared at its turn, and a session opened then starts and saves
    the whole group again. A layer added to the project while the group edits
    is a member that stays out of editing until the group's session ends
    (measured on 4.4): a write waits for that end too, as it could not open
    that layer before it. A read-only layer is no member.

    What it cannot see: a save that keeps editing (Save Layer Edits) leaves
    every layer editable when it emits their ``afterCommitChanges``, so there
    such a save looks like no save at all. False outside buffered groups, and
    on QGIS 3.22, which has none.
    """
    if not uses_buffered_groups(project):
        return False
    group = project.editBufferGroup()
    if group is None or not group.isEditing():
        return False
    members = {member.id() for member in group.layers()}
    return any(layer.id() in members and not layer.isEditable() for layer in layers)
