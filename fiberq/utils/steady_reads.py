"""
FiberQ - Reads that another read of the same layer cannot cut short

In an "Automatic transaction group" (Project Properties > Data Sources;
``autoTransaction`` on QGIS 3.22) whose edit session is open, the layers of a
GeoPackage read through the transaction's one connection, and every read of a
table goes through one reader that all reads of that table share. A read of the
table that starts while another is still open moves that reader: the first read
then ends early, or goes on with the rows of the other read's filter, or with
rows it already gave. QGIS reads the layers in threads of its own while FiberQ
reads them -- the map render that follows a save, the preview of the map's
surroundings, a snapping index, a feature count -- so a FiberQ read can lose
rows, or get rows it did not ask for, at any time in such a session. With the
transactions off, and in a buffered transaction group, every read has a reader
of its own.

A read by feature ID does not use that reader, and neither does a provider's
query of the distinct values of a column: :func:`features` reads a layer in an
open transaction that way, while a :func:`steady` block runs. The layer's
feature IDs come from one query of the distinct values of its key column, the
features of the request's filter are picked here (its expression, evaluated by
QGIS, and its rectangle), and the features are read by ID, in the order of
their IDs. That reads every feature of the layer: it costs more than a filtered
read, so it is kept to the steps that change features according to what they
read, and to reads of a whole table. Any other read, and any read outside such
a block, is the layer's own. A read by feature ID keeps its rows, but a row it
gives after a read of the same table that asks for fewer columns has started --
a render of a simple style, a snapping index -- can come with its attributes
blank: a reader that needs one reads such a row again, on its own.

A read of a whole table costs much more by feature ID than with the layer's own
read on QGIS 3.22. :func:`every_feature` reads such a table with the layer's
own read first, and when that read went wrong -- the feature IDs it gave are
then not those the provider holds -- with the layer's own read once more: the
read of the table that moved the first, a map render's say, has often ended by
then. Only when the second read went wrong too is the table read by feature
ID. Each of the layer's own reads is read to its end before anything else
reads the table: a read by feature ID that starts while a plain read of the
same table is still open makes that read give its first row again and again.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import functools
from contextlib import contextmanager

from qgis.core import (QgsExpression, QgsExpressionContext, QgsExpressionContextUtils, QgsFeatureRequest,
                       QgsGeometry)

#: How many :func:`steady` blocks are open: reads are steady while any is.
_OPEN = [0]

#: The filter types of a request by feature ID, read as QGIS numbers them, whatever its version.
_BY_ID = (QgsFeatureRequest(1).filterType(), QgsFeatureRequest().setFilterFids([1]).filterType())

#: The filter type of a request without a filter, whatever the QGIS version.
_NO_FILTER = QgsFeatureRequest().filterType()

#: How many times :func:`every_feature` reads a table with the layer's own read, at most, before it reads the
#: table by feature ID.
_OWN_READS = 2


@contextmanager
def steady():
    """While the block runs, :func:`features` reads a layer in an open transaction by feature ID."""
    _OPEN[0] += 1
    try:
        yield
    finally:
        _OPEN[0] -= 1


def steadily(function):
    """``function`` run inside a :func:`steady` block."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with steady():
            return function(*args, **kwargs)
    return wrapper


def is_steady() -> bool:
    """True inside a :func:`steady` block."""
    return _OPEN[0] > 0


def in_open_transaction(layer) -> bool:
    """True for a layer read through OGR, a GeoPackage say, whose edits go straight into a transaction of its
    data source: an automatic transaction group whose edit session is open."""
    if layer.providerType() != "ogr":
        return False
    provider = layer.dataProvider()
    return provider is not None and provider.transaction() is not None


def key_index(layer) -> int:
    """The index of ``layer``'s key column (the feature ID, ``fid`` in a GeoPackage), or -1 when it has none or
    several."""
    provider = layer.dataProvider()
    keys = list(provider.pkAttributeIndexes()) if provider is not None else []
    return keys[0] if len(keys) == 1 and 0 <= keys[0] < layer.fields().count() else -1


def steadily_read(layer) -> bool:
    """True when :func:`features` reads ``layer`` by feature ID now."""
    return is_steady() and in_open_transaction(layer) and key_index(layer) >= 0


def feature_ids(layer) -> list:
    """Every feature ID of ``layer``, ascending, from one query of the provider's own (the distinct values of the
    key column), which sees what the open transaction holds. The layer must have a key column, whose values are
    never NULL."""
    return sorted(int(value) for value in layer.uniqueValues(key_index(layer)))


def features(layer, request=None):
    """The features ``layer.getFeatures(request)`` gives, as a list when they are read by feature ID
    (:func:`steadily_read`), else the layer's own iterator.

    By feature ID, the request's expression and rectangle (with ``ExactIntersect``, the geometry itself) are
    checked here, its limit is kept, and the features come in the order of their IDs; an order the request asks
    for is not followed. Its flags are kept as asked: a request without geometry gets none, where the layer's own
    read adds the geometry an expression needs. A request by feature ID is read as asked.
    """
    request = QgsFeatureRequest(request) if request is not None else QgsFeatureRequest()
    if request.filterType() in _BY_ID or not steadily_read(layer):
        return layer.getFeatures(request)
    return _read_by_id(layer, request, feature_ids(layer))


def _read_by_id(layer, request, ids) -> list:
    """The features among ``ids``, feature IDs of ``layer``, that ``request`` gives, read by feature ID as
    :func:`features` reads them. ``request`` asks for no feature IDs of its own."""
    expression = request.filterExpression()
    rect = request.filterRect()
    rect = None if rect is None or rect.isNull() else rect
    if expression is not None or rect is not None:
        ids = _matching(layer, request, ids, expression, rect)
    limit = request.limit()
    if limit is not None and limit >= 0:
        ids = ids[:limit]
    if not ids:
        return []
    read = QgsFeatureRequest().setFilterFids(ids).setFlags(request.flags())
    if request.flags() & QgsFeatureRequest.Flag.SubsetOfAttributes:
        # As the layer's own read does, the columns the expression reads are read too.
        names = {layer.fields().at(index).name() for index in request.subsetOfAttributes()
                 if 0 <= index < layer.fields().count()}
        if expression is not None:
            names |= set(QgsExpression(expression.expression()).referencedColumns())
        if QgsFeatureRequest.ALL_ATTRIBUTES in names:
            read.setSubsetOfAttributes(list(range(layer.fields().count())))
        else:
            read.setSubsetOfAttributes(sorted(names), layer.fields())
    return sorted(layer.getFeatures(read), key=lambda feature: feature.id())


def every_feature(layer, request=None):
    """Every feature of ``layer`` with what ``request`` asks of each (its flags and columns), as a list of each
    feature once when it is read steadily (:func:`steadily_read`), else the layer's own iterator.

    Steadily, the layer's own read comes first, read to its end. When the feature IDs it gave are those of
    :func:`feature_ids`, its features are kept, a feature it gave twice as it came first; when they are not -- a
    read of the same table cut it short or moved it -- the layer's own read runs once more, and is kept on the
    same terms. Only when that read went wrong too are the features read by feature ID, as :func:`features` reads
    them. The provider is asked for the feature IDs once, whichever read is kept. A request with a filter, a
    rectangle or a limit is read by :func:`features` at once.
    """
    request = QgsFeatureRequest(request) if request is not None else QgsFeatureRequest()
    if not steadily_read(layer):
        return layer.getFeatures(request)
    rect = request.filterRect()
    if request.filterType() != _NO_FILTER or not (rect is None or rect.isNull()) or request.limit() >= 0:
        return features(layer, request)
    ids = None
    for _read in range(_OWN_READS):
        plain = _once(layer.getFeatures(QgsFeatureRequest(request)))
        if ids is None:
            ids = feature_ids(layer)
        if [feature.id() for feature in plain] == ids:
            return plain
    return _once(_read_by_id(layer, request, ids))


def _once(rows) -> list:
    """``rows``, read to their end, each feature ID once, in the order of their IDs."""
    kept = {}
    for feature in rows:
        kept.setdefault(feature.id(), feature)
    return [kept[fid] for fid in sorted(kept)]


def _matching(layer, request, ids, expression, rect) -> list:
    """The IDs among ``ids`` of the features of ``layer`` that pass ``expression`` and lie in ``rect``, read by ID
    with only what the checks need."""
    check = None
    context = None
    names = set()
    if expression is not None:
        check = QgsExpression(expression.expression())
        context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
        check.prepare(context)
        names = set(check.referencedColumns())
    geometry = rect is not None or (check is not None and check.needsGeometry())
    read = QgsFeatureRequest().setFilterFids(ids)
    if not geometry:
        read.setFlags(QgsFeatureRequest.Flag.NoGeometry)
    if QgsFeatureRequest.ALL_ATTRIBUTES not in names:
        read.setSubsetOfAttributes(sorted(names), layer.fields())
    exact = bool(request.flags() & QgsFeatureRequest.Flag.ExactIntersect)
    box = QgsGeometry.fromRect(rect) if rect is not None and exact else None
    found = []
    for feature in layer.getFeatures(read):
        if rect is not None:
            shape = feature.geometry()
            if shape is None or shape.isEmpty() or not shape.boundingBox().intersects(rect):
                continue
            if box is not None and not shape.intersects(box):
                continue
        if check is not None:
            context.setFeature(feature)
            if not _true(check.evaluate(context)):
                continue
        found.append(feature.id())
    return sorted(found)


def _true(value) -> bool:
    """A filter's result as QGIS takes it: NULL and false are false."""
    if value is None:
        return False
    is_null = getattr(value, "isNull", None)
    if callable(is_null) and is_null():
        return False
    return bool(value)
