"""Say when an operation fails, instead of leaving the reason in the debug log.

A FiberQ operation -- save all layers, import a route, lay a cable -- touches
many features across many layers, and any one of them can fail on its own: a
GeoPackage held open by another program, a provider that refuses a geometry, a
coordinate that will not reproject. Nearly all of those failures currently land
in ``except Exception as e: logger.debug(...)``, which at the default log level
writes nothing, anywhere. The operation then reports success, and the user finds
the missing features much later, or never.

This module is the one place that decides what a failure looks like. Three
pieces, and they exist together on purpose -- plus :func:`add_columns` and
:func:`add_and_save`, which are :func:`check_commit` for a new column and for a
new feature:

:class:`OperationErrors`
    A collector for one operation. Each failing part calls
    :meth:`~OperationErrors.add`, which logs it at WARNING **with the
    traceback**; when the operation ends the collector pushes a **single**
    message-bar entry naming the first problem and counting the rest. One failed
    layer out of twelve is one line, not twelve pop-ups -- and twelve failed
    layers are still one line, because a message bar the user has to dismiss
    twelve times is a message bar the user learns to ignore.

:func:`report_error`
    The same thing for a failure that has no siblings.

:func:`check_commit`
    ``layer.commitChanges()`` answers with a bool that most of this plugin's
    call sites throw away. This wraps it and, on failure, adds the provider's
    own ``commitErrors()`` text -- usually the only place the real reason is
    written down.

**A failed commit is never rolled back here.** When QGIS refuses a commit it
keeps the edits in the layer's buffer, so the user can clear the cause -- close
the other program, fix the permission -- and save again. Calling ``rollBack()``
to tidy up would throw that work away, which is a worse outcome than the failure
the user is being told about.

**Nothing in here may be silent itself.** Every handler below logs at WARNING,
including the ones guarding the message bar. A module whose whole job is to stop
errors disappearing cannot be allowed to lose its own.

i18n: the user-facing strings here belong to the ``FiberQErrors`` context and use
the explicit inline form -- ``QT_TRANSLATE_NOOP('FiberQErrors', ...)`` at the
literal, ``QCoreApplication.translate('FiberQErrors', src)`` at the call site.
Never a module-level ``tr()`` helper and never a context held in a constant:
``pylupdate6`` reads the literal argument and can extract neither.
"""
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from .logger import get_logger

logger = get_logger(__name__)

#: Distinct provider lines carried into the message bar before it gives up and
#: counts the rest. A GeoPackage trigger that rejects 20,000 features answers
#: with 20,002 commitErrors() lines; the first few say what is wrong and the
#: rest say it again with a different feature id.
_MAX_REASONS = 3


def _safe_format(translated, source, **kwargs):
    """Interpolate into a translated message, falling back to the English source
    if a volunteer renamed a placeholder (see ``fiberq.i18n.safe_format``)."""
    from ..i18n import safe_format
    return safe_format(translated, source, **kwargs)


def describe(problem) -> str:
    """One readable line for an exception, or for a reason given as plain text.

    The exception's type is kept: "the file is open in another program" is the
    operating system's half of the story and ``PermissionError`` is ours, and
    the type alone is what makes a bug report actionable when the message is
    empty -- which, for several Qt and OGR errors, it is.
    """
    if isinstance(problem, BaseException):
        text = str(problem).strip()
        name = type(problem).__name__
        return f"{name}: {text}" if text else name
    text = str(problem).strip()
    return text if text else repr(problem)


def _line(what, reason) -> str:
    """``"Underground cables: ERROR: ..."``, or the bare reason when the failure
    belongs to the operation as a whole rather than to one of its parts."""
    return f"{what}: {reason}" if what else reason


class OperationErrors:
    """Everything that went wrong in one operation, said once at the end.

    Typical use, with the collector handed to each part that can fail::

        with OperationErrors(self.tr("Save all layers"), self.iface) as errors:
            for layer in layers:
                if not check_commit(layer, errors):
                    continue
                ...
            if not errors.failed:
                self.iface.messageBar().pushSuccess(...)

    Args:
        operation: What the user asked for, already translated. It becomes the
            title of the message-bar entry, so keep it short: "Save all layers".
        iface: The QGIS interface. ``None`` falls back to ``qgis.utils.iface``,
            and where there is no interface at all -- tests, headless runs, a
            processing algorithm -- the problems are logged and nothing is
            pushed. Never a reason for the operation itself to fail.
        absorb: For a Qt slot, which must not raise. An exception leaving the
            block is then recorded and reported like any other problem instead
            of reaching QGIS's "unhandled Python error" dialog.
            ``KeyboardInterrupt`` and ``SystemExit`` are never absorbed.
    """

    def __init__(self, operation, iface=None, absorb=False):
        self.operation = operation
        self.iface = iface
        self.absorb = absorb
        #: ``[(what, reason)]`` in the order the failures happened.
        self.problems = []
        #: How many of them have already reached the message bar.
        self._reported = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        absorbed = False
        if isinstance(exc, Exception):
            # Not BaseException: Ctrl+C and interpreter shutdown are not ours
            # to report, and absorbing them would hang the host.
            self.add(None, exc)
            absorbed = self.absorb
        self.report()
        return absorbed

    def __len__(self):
        return len(self.problems)

    @property
    def failed(self) -> bool:
        """True once anything has been added, so the caller can hold back its
        success message without counting the list itself."""
        return bool(self.problems)

    def add(self, what, problem) -> None:
        """Record one failure, and log it at WARNING with the traceback.

        Args:
            what: The part that failed -- a layer name, a file path, a feature
                id. ``None`` when the operation as a whole failed and naming a
                part would be a guess.
            problem: The exception, or a string where there is no exception to
                carry: a provider that answered False and left its reason in a
                separate error list.
        """
        reason = describe(problem)
        self.problems.append((what, reason))
        logger.warning(
            f"{self.operation}: {_line(what, reason)}",
            exc_info=problem if isinstance(problem, BaseException) else False)

    def message(self) -> str:
        """The single line the user reads. Empty when nothing has failed."""
        return self._render(self.problems)

    def _render(self, problems) -> str:
        """That line, for any list of problems. Pure: it reads no state."""
        if not problems:
            return ""
        first = _line(*problems[0])
        others = len(problems) - 1
        if others:
            src = QT_TRANSLATE_NOOP(
                'FiberQErrors',
                "{problem} (+{count} more). See Log Messages > FiberQ for the details.")
            return _safe_format(
                QCoreApplication.translate('FiberQErrors', src), src,
                problem=first, count=others)
        src = QT_TRANSLATE_NOOP(
            'FiberQErrors', "{problem}. See Log Messages > FiberQ for the details.")
        return _safe_format(
            QCoreApplication.translate('FiberQErrors', src), src, problem=first)

    def report(self) -> bool:
        """Push the one message-bar entry. True when there was something to say.

        Called automatically on leaving the ``with`` block. Calling it by hand
        is for the rare operation that reports and then carries on; only the
        problems added since the last call are pushed, so doing both does not
        show the user the same failure twice.
        """
        fresh = self.problems[self._reported:]
        if not fresh:
            return False
        # Counted as said before it is said, so a message bar that throws does
        # not make the next call repeat what the user has already read.
        self._reported = len(self.problems)
        bar = self._message_bar()
        if bar is not None:
            try:
                bar.pushWarning(self.operation, self._render(fresh))
            except (AttributeError, RuntimeError) as exc:
                # The user still learns of it: every problem is already in the
                # log at WARNING, which is what the message points them at.
                logger.warning(f"Could not push the FiberQ message bar entry: {exc}")
        return True

    def _message_bar(self):
        """The message bar to push to, or None when running without a GUI."""
        iface = self.iface
        if iface is None:
            try:
                from qgis.utils import iface as qgis_iface
            except ImportError:  # pragma: no cover - outside QGIS
                return None
            iface = qgis_iface
        if iface is None:
            return None
        try:
            return iface.messageBar()
        except (AttributeError, RuntimeError) as exc:
            logger.warning(f"No message bar to report {self.operation!r} on: {exc}")
            return None


def report_error(operation, what, problem, iface=None) -> None:
    """Report a single failure: :class:`OperationErrors` for one problem.

    For a handler that has nothing else to collect::

        except OSError as exc:
            report_error(self.tr("BOM export"), path, exc, self.iface)
            return
    """
    errors = OperationErrors(operation, iface=iface)
    errors.add(what, problem)
    errors.report()


def _folded(entries) -> str:
    """Provider messages folded onto one line, or ``""`` when there are none.

    Entries carry embedded newlines -- a summary line and then one per rejected
    feature, so a trigger that rejects twenty thousand features answers with
    twenty thousand near-identical lines. The message bar shows one line, so the
    first :data:`_MAX_REASONS` distinct ones are joined and the rest are
    counted. Membership is tested against a set, not the list being built: the
    list form was quadratic, and measured at 1.6 seconds on the UI thread for
    that twenty-thousand case.
    """
    reasons = []
    seen = set()
    extra = 0
    for entry in entries or []:
        for part in str(entry).splitlines():
            part = part.strip()
            if not part or part in seen:
                continue
            seen.add(part)
            if len(reasons) < _MAX_REASONS:
                reasons.append(part)
            else:
                extra += 1
    if not reasons:
        return ""
    folded = "; ".join(reasons)
    return f"{folded}; +{extra} more" if extra else folded


def _commit_reason(layer) -> str:
    """The provider's own account of a refused commit, folded onto one line."""
    if not layer.isEditable():
        # Asked first, because QGIS answers this case with its own untranslated
        # "ERROR: layer not editable" in commitErrors(); folding that would win
        # and the friendlier sentence would never be reached.
        src = QT_TRANSLATE_NOOP('FiberQErrors', "the layer was not in edit mode")
        return QCoreApplication.translate('FiberQErrors', src)

    folded = _folded(layer.commitErrors())
    if folded:
        return folded
    src = QT_TRANSLATE_NOOP('FiberQErrors', "QGIS refused the commit without saying why")
    return QCoreApplication.translate('FiberQErrors', src)


def check_commit(layer, errors, what=None) -> bool:
    """``layer.commitChanges()``, with the failure reported instead of discarded.

    Args:
        layer: The vector layer to commit.
        errors: The :class:`OperationErrors` collecting this operation.
        what: What to call the layer in the message. Defaults to its own name.

    Returns:
        True when the edits reached the provider.

    The layer is **not** rolled back on failure, and that is the point: QGIS
    keeps the rejected edits buffered, so the user can clear the cause and save
    again. See the module docstring.
    """
    # Resolved before the try, so a raster layer reaching a per-layer loop --
    # it has no commitChanges() at all -- is still reported BY NAME, which in a
    # loop over every project layer is the only useful part of the message.
    name = what
    try:
        name = what or layer.name()
        if layer.commitChanges():
            return True
        reason = _commit_reason(layer)
    except (AttributeError, RuntimeError) as exc:
        # Something that is not a vector layer, or one whose C++ object is
        # already gone. Both are worth saying out loud.
        errors.add(name, exc)
        return False
    errors.add(name, reason)
    return False


def commit_and_take_ids(layer, features, errors, what=None, opened=False) -> bool:
    """:func:`check_commit`, after which each of ``features`` carries the fid it was saved under.

    WP5-FU-11. ``addFeature`` gives a feature the id it has in the edit
    buffer, a temporary negative one, and the commit saves it under another
    that the feature object never learns. FiberQ Undo then looked the saved
    feature up by its shape -- the newest within 1 mm of it -- and that can be
    another feature: one that touches it and was saved later, a one-vertex
    line GEOS measures as -1 from everything, a row an undo put back under its
    old fid. Undoing the add then deleted that other feature.

    The commit says which fid each add went to: ``committedFeaturesAdded``
    lists the session's adds in the order they were added, which is their
    temporary ids from the highest down, each with its new fid (measured the
    same on QGIS 3.22, 3.40, 3.44, 4.0, 4.2 and 4.4, also when the user's own
    adds were in the session first, and in a buffered transaction group). The
    feature whose temporary id matches takes that fid, once its
    ``fiberq_uuid`` -- or, on a layer without one, its geometry -- agrees. A
    feature this cannot match keeps its temporary id, and the commit's answer
    is :func:`check_commit`'s either way. In an automatic transaction group
    ``addFeature`` writes at once and gives the saved fid itself, and nothing
    here changes it. A shapefile is packed at a save that deletes features
    (:func:`packs_on_save`), after the commit listed its adds, so the fids
    listed then are the ones before the pack: the features keep their
    temporary ids, and the undo record looks each one up by its shape, as it
    did before. A FlatGeobuf file is written again in the order of its
    spatial index at a save that adds features (:func:`sorts_on_save`), and
    the fids the commit lists are the ones before that (measured on 3.22,
    3.40 and 4.4): the same holds there at every save. The features of a
    GeoJSON file can carry "id" members, which QGIS reads as their fids
    (:func:`keeps_file_ids`), while the commit lists the first add at the
    number of features before it and each next add one higher: with ids 1,
    2 and 3 it lists the add at 3, which is the third feature's, and QGIS
    reads the add at 4 (measured on 4.4). There a feature takes the fid
    listed for it only when the feature read back at that fid agrees with it
    the same way; otherwise it keeps its temporary id, and the undo record
    looks it up by its shape.

    A save the user made with Save Layer Edits, which keeps the layer in edit
    mode, leaves the records of the features it deleted in a shapefile, and
    QGIS packs the file once editing stops (measured on 3.40 and 4.4; QGIS
    3.22 packs it at that save): a commit here that ends such a session
    packs the file after it listed its adds, so the fids listed are the ones
    before the pack. So when ``opened`` is False, a session the caller did
    not open itself, a feature takes the fid listed for it in a shapefile
    only when the feature read back at that fid has its geometry, once both
    are made multi and 2D (:func:`_same_saved`); otherwise it keeps its
    temporary id, and the undo record looks it up by its shape. A session
    the caller opened itself (``opened`` True) held no earlier save, so
    nothing waits to be packed, and nothing is read back.
    """
    try:
        buffer = layer.editBuffer()
        pending = sorted(buffer.addedFeatures(), reverse=True) if buffer is not None else []
        packed = bool(buffer is not None and buffer.deletedFeatureIds()) and packs_on_save(layer)
        packed = packed or sorts_on_save(layer)
        signal = layer.committedFeaturesAdded
    except (AttributeError, RuntimeError) as exc:
        # Not a vector layer, or its C++ object is gone: check_commit says so.
        logger.warning("could not watch the commit of %s for the saved ids: %s", what, describe(exc))
        return check_commit(layer, errors, what)
    saved = []

    def took(_layer_id, added):
        saved.extend(added)

    signal.connect(took)
    try:
        committed = check_commit(layer, errors, what)
    finally:
        signal.disconnect(took)
    if committed and not packed:
        waits = packs_on_save(layer) and not opened
        stored = _read_back(layer, saved, what) if waits or keeps_file_ids(layer) else None
        _take_saved_ids(features, pending, saved, stored, loose=waits)
    return committed


def packs_on_save(layer) -> bool:
    """True when a save that deletes features gives ``layer``'s later features other fids: an OGR shapefile, which
    the save packs then."""
    try:
        provider = layer.dataProvider()
        return provider is not None and provider.name() == "ogr" and provider.storageType() == "ESRI Shapefile"
    except (AttributeError, RuntimeError):
        return False


def pack_pending(layer, low) -> bool:
    """True when ``layer`` is a shapefile that still holds the records of features a save deleted, which QGIS packs
    only once editing stops after a save with Save Layer Edits (measured on 3.40 and 4.4). ``low`` is the lowest fid
    such a save deleted: the file's DBF marks its record ``low`` deleted until the pack, which gives that record to a
    later feature or ends the file before it, so the DBF's header and that record's first byte are read
    (:func:`_dbf_record_deleted`). Where that DBF cannot be read, the data provider counts more features than it
    reads, or, with a filter on the layer, where it counts only the features that pass it, the mark of every record
    is read (:func:`_dbf_marks_deleted`). A shapefile in a zip file (.shz, .shp.zip) has no DBF file to read, and
    QGIS 3.40 and 4.4 read it as it was before such a save until editing stops, the features the save deleted
    included: there the answer is False at the save that deleted features, so the places FiberQ Undo recorded at
    the lowest fid deleted or above are dropped at that save, and FiberQ Undo refuses them rather than guess which
    feature holds them now."""
    if not packs_on_save(layer):
        return False
    try:
        from qgis.core import QgsFeatureRequest
        provider = layer.dataProvider()
        uri = provider.dataSourceUri()
        marked = _dbf_record_deleted(uri, low, provider)
        if marked is not None:
            return marked
        if provider.subsetString():
            return _dbf_marks_deleted(uri)
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setNoAttributes()
        return int(provider.featureCount()) > sum(1 for _feature in provider.getFeatures(request))
    except (AttributeError, RuntimeError) as exc:
        logger.warning("could not read whether %s waits for its pack: %s", layer, describe(exc))
        return False


def _dbf_file(uri, provider=None):
    """The DBF file of the shapefile ``uri``: beside its .shp file, or, for a shapefile opened through its folder,
    the one of the layer's name in that folder; None when there is none. A folder opened by a layer's index
    ("<folder>|layerid=N"), or alone, which opens its layer of index 0, names no layer: there the entry of that
    index in the list of layers of ``provider``, the layer's data provider, gives the name, every field between the
    index and the last four, as QGIS writes a name that holds the list's separator as it is."""
    import os
    from qgis.core import QgsProviderRegistry
    parts = QgsProviderRegistry.instance().decodeUri("ogr", str(uri))
    path = parts.get("path") or str(uri).split("|")[0]
    layer_name = parts.get("layerName")
    if os.path.isdir(path) and not layer_name and provider is not None:
        from qgis.core import QgsDataProvider
        try:
            index = str(int(parts.get("layerId")))
        except (TypeError, ValueError):
            index = "0"
        separator = QgsDataProvider.sublayerSeparator()
        for entry in provider.subLayers():
            # index, name, feature count, geometry type, geometry column, driver: a name may hold the separator
            fields = entry.split(separator)
            if len(fields) >= 6 and fields[0] == index:
                layer_name = separator.join(fields[1:-4])
                break
    if os.path.isdir(path) and layer_name:
        stem = os.path.join(path, layer_name)
    elif path.lower().endswith(".shp"):
        stem = path[:-4]
    else:
        return None
    names = [name for name in (stem + ".dbf", stem + ".DBF") if os.path.isfile(name)]
    return names[0] if names else None


def _dbf_record_deleted(uri, fid, provider=None):
    """True when the DBF file of the shapefile ``uri`` marks its record ``fid`` deleted, False when it marks it a
    feature's or holds no such record: its header and that record's first byte read. None when there is no such
    file to read (:func:`_dbf_file`, which ``provider``, the layer's data provider, helps find)."""
    import struct
    name = _dbf_file(uri, provider)
    if name is None:
        return None
    try:
        with open(name, "rb") as handle:
            head = handle.read(12)
            if len(head) < 12:
                return None
            records, start, size = struct.unpack("<IHH", head[4:12])
            if fid < 0 or fid >= records or size <= 0:
                return False
            handle.seek(start + fid * size)
            return handle.read(1) == b"*"
    except OSError as exc:
        logger.warning("could not read whether %s waits for its pack: %s", name, describe(exc))
        return None


def _dbf_marks_deleted(uri) -> bool:
    """True when the DBF file of the shapefile ``uri`` marks a record deleted, as it marks each record a save deleted
    until QGIS packs the file (measured on 3.22, 3.40 and 4.4): read from the file itself, its header and the first
    byte of each record. False, with a warning, when there is no such file to read."""
    import os
    import struct
    path = str(uri).split("|")[0]
    stem = path[:-4] if path.lower().endswith(".shp") else path
    names = [name for name in (stem + ".dbf", stem + ".DBF") if os.path.isfile(name)]
    if not names:
        logger.warning("found no DBF file beside %s to read whether it waits for its pack", path)
        return False
    try:
        with open(names[0], "rb") as handle:
            head = handle.read(12)
            records, start, size = struct.unpack("<IHH", head[4:12]) if len(head) == 12 else (0, 0, 0)
            handle.seek(start)
            while records > 0 and size > 0:
                chunk = handle.read(size * min(records, 4096))
                if b"*" in chunk[::size]:
                    return True
                if len(chunk) < size:
                    break
                records -= len(chunk) // size
            return False
    except OSError as exc:
        logger.warning("could not read whether %s waits for its pack: %s", names[0], describe(exc))
        return False


def sorts_on_save(layer) -> bool:
    """True when a save that adds or deletes features, or changes a geometry, can give ``layer``'s features other
    fids, whatever else it holds: an OGR FlatGeobuf file, written again in the order of its spatial index then."""
    try:
        provider = layer.dataProvider()
        return provider is not None and provider.name() == "ogr" and provider.storageType() == "FlatGeobuf"
    except (AttributeError, RuntimeError):
        return False


def keeps_file_ids(layer) -> bool:
    """True when ``layer``'s features can be read under ids its file gives them, which the fids a commit lists for
    its adds need not follow: an OGR GeoJSON file, whose features can carry "id" members."""
    try:
        provider = layer.dataProvider()
        return provider is not None and provider.name() == "ogr" and provider.storageType() == "GeoJSON"
    except (AttributeError, RuntimeError):
        return False


def _read_back(layer, saved, what):
    """The features ``layer`` holds at the fids ``saved`` lists, by fid; none when it cannot read them."""
    from qgis.core import QgsFeatureRequest
    try:
        request = QgsFeatureRequest().setFilterFids([row.id() for row in saved])
        return {feature.id(): feature for feature in layer.getFeatures(request)}
    except (AttributeError, RuntimeError) as exc:
        logger.warning("could not read back the features %s saved; the undo record looks them up: %s", what,
                       describe(exc))
        return {}


def _take_saved_ids(features, pending, saved, stored=None, loose=False) -> None:
    """Give each of ``features`` the fid ``saved`` lists at its temporary id's place in ``pending``; when ``stored``
    holds the features read back at those fids, only where the one read back agrees with it too: with ``loose``,
    a shapefile's, by :func:`_same_saved`."""
    if len(saved) != len(pending):
        # In an automatic transaction group nothing is listed, and each
        # feature already carries its saved fid: nothing to say then.
        if any(feature.id() < 0 for feature in features):
            logger.warning("a commit saved %d new features where its session held %d; the undo record looks "
                           "them up", len(saved), len(pending))
        return
    by_temporary_id = dict(zip(pending, saved))
    for feature in features:
        row = by_temporary_id.get(feature.id())
        if row is None or not _same_feature(feature, row):
            continue
        same = _same_saved if loose else _same_feature
        if stored is not None and (row.id() not in stored or not same(feature, stored[row.id()])):
            continue
        feature.setId(row.id())


def _same_saved(feature, row) -> bool:
    """True when ``row``, read back from a shapefile at the fid the commit listed for ``feature``, has its geometry
    once both are made multi and 2D: a shapefile reads a line back as a multi line, and one with z values stores a
    2D add with z 0 (z and m values are dropped)."""
    from qgis.core import QgsGeometry
    from .compat import geometries_equal
    mine, theirs = QgsGeometry(feature.geometry()), QgsGeometry(row.geometry())
    for geometry in (mine, theirs):
        geometry.convertToMultiType()
        if not geometry.isEmpty():
            geometry.get().dropZValue()
            geometry.get().dropMValue()
    return geometries_equal(mine, theirs)


def _same_feature(feature, row) -> bool:
    """True when ``row``, as the commit saved it, is ``feature``: the same uuid, else the same geometry."""
    from .compat import geometries_equal
    name = "fiberq_uuid"
    if feature.fields().indexOf(name) != -1 and row.fields().indexOf(name) != -1:
        mine = feature[name]
        if isinstance(mine, str) and mine:
            return row[name] == mine
    return geometries_equal(feature.geometry(), row.geometry())


#: The sentence for columns that could not be added. Held as a constant
#: because it is used twice: as the source pylupdate6 extracts and as
#: safe_format's fallback if a translator renames a placeholder.
_COLUMNS_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQErrors', "could not add the column(s) {columns}: {reason}")


#: The longest column name a shapefile keeps: its DBF table stores ten
#: characters, and OGR shortens a longer name to fit.
_SHAPEFILE_NAME_LIMIT = 10


def _adding_attributes(provider) -> bool:
    """Whether the provider may add columns, spelled the way every supported
    QGIS accepts (measured on 3.22.16, 3.40.15 and 4.2.3)."""
    return bool(provider.capabilities() & provider.Capability.AddAttributes)


def _split_by_name_length(provider, fields):
    """``(fields, too_long)``: on a shapefile, ``too_long`` holds the fields
    whose names DBF would store shortened and ``fields`` the rest; on any other
    data source every field is kept."""
    if provider.storageType() != "ESRI Shapefile":
        return fields, []
    return ([field for field in fields if len(field.name()) <= _SHAPEFILE_NAME_LIMIT],
            [field for field in fields if len(field.name()) > _SHAPEFILE_NAME_LIMIT])


def _columns_refused(errors, name, fields, reason) -> None:
    """Add the one line naming the ``fields`` that were not added, and why."""
    errors.add(name, _safe_format(
        QCoreApplication.translate('FiberQErrors', _COLUMNS_REFUSED), _COLUMNS_REFUSED,
        columns=", ".join(field.name() for field in fields), reason=reason))


def add_columns(layer, fields, errors, what=None) -> bool:
    """Add ``fields`` to ``layer``'s data source, with a refusal reported.

    The ``addAttributes()`` counterpart of :func:`check_commit`: the provider
    answers with a bool most call sites threw away, and its reason goes into a
    separate error list nobody read. On a PostgreSQL table every column FiberQ
    added was refused that way until 1.6.0 -- see ``compat.new_field``, which
    is what ``fields`` should be built with.

    Straight to the provider, never through an edit session: a column needs
    none -- it reaches the data source with ``isEditable()`` False throughout
    (measured on 3.22.16, 3.44.15 and 4.0.3) -- and a ``startEditing()`` /
    ``commitChanges()`` pair around it only ever committed whatever else was in
    the layer's buffer, which is the user's own work. Nothing is started,
    committed or rolled back here.

    Asked before the provider: a layer set read-only, whose provider would add
    the column anyway (measured), and a data source that does not allow new
    columns -- on PostgreSQL, a login that does not own the table.

    And, before anything is added, a shapefile column whose name is longer
    than ten characters, which is refused: DBF keeps ten, so OGR added
    ``fiberq_uuid`` as ``fiberq_uui``, the next look-up by the full name did
    not find it, and every call added another copy -- ``fiberq_u_1``,
    ``fiberq_u_2`` and on, at every placement and every project open
    (measured on 3.22.16 and 4.2.3). The shorter names in the same call are
    still added, as they always were.

    Args:
        layer: The vector layer whose data source gets the columns.
        fields: The :class:`QgsField` objects to add.
        errors: The :class:`OperationErrors` collecting this operation.
        what: What to call the layer in the message. Defaults to its own name.

    Returns:
        True when every field was added.
    """
    fields = list(fields)
    if not fields:
        return True
    name = what
    try:
        name = what or layer.name()
        provider = layer.dataProvider()
        if layer.readOnly():
            src = QT_TRANSLATE_NOOP('FiberQErrors', "the layer is read-only")
            reason = QCoreApplication.translate('FiberQErrors', src)
        elif not _adding_attributes(provider):
            src = QT_TRANSLATE_NOOP(
                'FiberQErrors',
                "its data source does not allow new columns; on a database, only the table's owner can add them")
            reason = QCoreApplication.translate('FiberQErrors', src)
        else:
            fields, too_long = _split_by_name_length(provider, fields)
            if too_long:
                src = QT_TRANSLATE_NOOP('FiberQErrors', "a shapefile keeps only 10 characters of a column name")
                _columns_refused(errors, name, too_long, QCoreApplication.translate('FiberQErrors', src))
                if not fields:
                    return False
            already = len(provider.errors())
            added = provider.addAttributes(fields)
            # Either way: a provider that added some of the columns before it
            # failed has them now, and the layer should show them.
            layer.updateFields()
            if added:
                return not too_long
            reason = _folded(provider.errors()[already:])
            if not reason:
                src = QT_TRANSLATE_NOOP('FiberQErrors', "the data source refused them without saying why")
                reason = QCoreApplication.translate('FiberQErrors', src)
    except (AttributeError, RuntimeError) as exc:
        # Not a vector layer, or one whose C++ object is already gone.
        errors.add(name, exc)
        return False
    _columns_refused(errors, name, fields, reason)
    return False


#: add_and_save's two refusals before the commit, said the way lay_cable's are.
_NOT_EDITABLE = QT_TRANSLATE_NOOP(
    'FiberQErrors', "the layer could not be opened for editing, so nothing was saved")
_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQErrors', "the layer refused the new feature, so nothing was saved")


def add_and_save(layer, features, errors, what=None, save_open_session=True) -> bool:
    """Add ``features`` to ``layer`` and save them, with every refusal reported.

    The placement tools' ``startEditing()`` / ``addFeature()`` /
    ``commitChanges()`` threw all three answers away, and then said "Element
    placed!" -- also when a locked GeoPackage, a read-only layer or a database
    login without the right to insert kept every feature out of the file
    (v1.6.0 QA, finding Q14). Each step is checked here, the reason is added to
    ``errors``, and the caller says its success only when this answers True.

    The session: one this call opens is rolled back when the layer refuses a
    feature -- it holds nothing else -- and kept when the commit is refused, as
    :func:`check_commit` keeps every refused commit, so the user can clear the
    cause and save. A session the user already had open is saved with the
    features, which is what every placement tool has always done; with
    ``save_open_session=False`` the features join that session unsaved instead,
    which is what the Objects tool has always done.

    Args:
        layer: The vector layer the features go into.
        features: The new :class:`QgsFeature` objects. Each carries the fid it
            was saved under when the commit says (:func:`commit_and_take_ids`),
            else its id in the edit buffer; the undo manager reads it.
        errors: The :class:`OperationErrors` collecting this operation.
        what: What to call the layer in the message. Defaults to its own name.
        save_open_session: See above.

    Returns:
        True when the features reached the data source -- or, with
        ``save_open_session=False``, the user's open session.
    """
    name = what
    try:
        name = what or layer.name()
        was_editing = layer.isEditable()
        if not was_editing and not layer.startEditing():
            errors.add(name, QCoreApplication.translate('FiberQErrors', _NOT_EDITABLE))
            return False
        for feature in features:
            if not layer.addFeature(feature):
                errors.add(name, QCoreApplication.translate('FiberQErrors', _REFUSED))
                if not was_editing:
                    layer.rollBack()
                return False
        # Each FiberQ ID the features carry is bound to the feature that carries
        # it (utils/uuid_utils.py): with save_open_session=False they wait in the
        # user's session, where a QGIS copy of one is not vouched for. Imported
        # here, because uuid_utils imports this module.
        from .uuid_utils import bind_carriers
        bind_carriers(layer, features)
    except (AttributeError, RuntimeError) as exc:
        # Not a vector layer, or one whose C++ object is already gone.
        errors.add(name, exc)
        return False
    if was_editing and not save_open_session:
        return True
    return commit_and_take_ids(layer, features, errors, what, opened=not was_editing)


__all__ = ['OperationErrors', 'add_and_save', 'add_columns', 'check_commit', 'commit_and_take_ids', 'describe',
           'pack_pending', 'packs_on_save', 'report_error', 'sorts_on_save']
