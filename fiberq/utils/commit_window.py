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

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

from qgis.core import Qgis, QgsVectorLayerEditPassthrough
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
