"""
FiberQ - Which cable a slack loop or a fibre break belongs to

A slack loop (an Optical slack feature) and a fibre break (a Fiber break
feature) name their cable twice:

* by the cable's layer and feature number, ``cable_layer_id`` and ``cable_fid``
  (the pair, ``kabl_layer_id`` and ``kabl_fid`` on a project from before 1.0);
* by the cable's FiberQ ID, ``cable_uuid`` ("Cable FiberQ UUID"), a column the
  project-open step adds to file layers (GeoPackage, shapefile, GeoJSON and
  other files QGIS reads through OGR) and to memory layers, never to a
  database table, and FiberQ's own new layers carry (:func:`ensure_link_field`).

The pair is local to one project and one edit session: a layer removed and
added again, Save all, and a cable saved from an edit buffer give the cable
another layer id or feature number. The FiberQ ID stays with the cable.

**Whose column it is** (:func:`owns_link_column`). A slack or fibre break
layer can have a ``cable_uuid`` column of the user's own, made before FiberQ
used the name. Only a text column can be FiberQ's. It is FiberQ's when FiberQ
added it, made the layer with it or imported the layer, all of which mark the
layer (:data:`LINK_COLUMN_MARK`); else when it holds no value, and FiberQ then
marks it; else when a cable holds at least one of its values. Any other
column of that name is the user's: FiberQ neither reads nor writes it, gives
it no alias, and names the layer's cables by the pair, as before 1.8.0. The
log names such a column once per project open.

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

**Save all and auto-save** (:func:`keep_links_across_renumber`). QGIS's
writer numbers the features of a memory layer, or of another file's layer, from
1 when it writes them into a GeoPackage, and below QGIS 3.36 a layer Save all
has to build again from the GeoPackage gets another layer id, so a pair can
name another cable afterwards. Before a cable layer a pair names is written,
each of its features' FiberQ ID is read by feature number; once every layer has
moved, each moved layer is found by its id, or by its GeoPackage table when it
was built again, and the rows whose pair names a moved layer are read and
rewritten where they disagree:

* the pair names the cable it named before the move, under its number now,
  and a blank Cable FiberQ UUID gets that cable's ID where the ID names it
  alone;
* a pair that named no cable takes the one near cable holding the row's
  Cable FiberQ UUID;
* a pair whose cable does not hold the row's Cable FiberQ UUID, while
  another cable does, still names its own cable: the save counts the row, and
  Validate's rule B3 lists it;
* the rows of a cable whose FiberQ ID is blank or held twice in its layer keep
  their pair, and the save counts them.

FiberQ writes them in a session of its own on each slack and break layer, which
link keeping leaves alone, or, on a layer the user is editing, in the user's
session, unsaved. Nothing is read when every cable and FiberQ point layer the
save writes is already a GeoPackage table: such a move keeps the numbers.

**Slack totals** (:func:`slack_layers_of`, :func:`rows_of_cable`). A cable's
slack is the sum of the loops that name it in the slack layers of its own data
source, plus the layer the slack tools write to when it is there, when it is
not a namesake copy, or when that data source has no slack layer. Validate's
rule D4 counts the same loops toward the same cables
(:meth:`CableIndex.slack_cables`), reading each slack layer once, so a total
FiberQ wrote is a total D4 reads as right. When a slack
layer is saved, :func:`links_a_save_changes` gives the cable references whose
slack the save changes, which :mod:`fiberq.core.link_sync` re-totals once the
save went through. The rewrite of the cable references a save into a
GeoPackage makes runs inside :func:`fiberq.core.link_sync.relinking`: it names
each loop's cable again and changes no cable's slack.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import os
import re
import sqlite3
from collections import Counter, namedtuple
from contextlib import closing, contextmanager
from urllib.parse import quote

from qgis.core import (Qgis, QgsDataProvider, QgsDataSourceUri, QgsExpression, QgsFeatureRequest, QgsProject,
                       QgsProviderRegistry, QgsVectorLayer, QgsWkbTypes)
from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from ..i18n import safe_format
from ..models.schema import canonical_layer_name
from ..utils import steady_reads, uuid_utils
from ..utils.commit_window import is_passthrough, uses_buffered_groups
from ..utils.compat import FieldType, new_field
from ..utils.errors import OperationErrors, add_columns, check_commit
from ..utils.logger import get_logger
from . import interchange_fields as fm
from . import link_entries
from .gpkg_target import sqlite_fold, table_in_use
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

#: The columns a cable layer may keep its cables' slack total in, in the order the slack totals look for them.
SLACK_TOTAL_FIELDS = ("slack_m", "slack", "slacks_m")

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
#: The heading of what :func:`keep_links_across_renumber` reports when it has no caller's heading, and the name of
#: its edit in a session the user keeps open.
_REWRITE = QT_TRANSLATE_NOOP('FiberQLinks', "Cable references")
_CONFLICTS = QT_TRANSLATE_NOOP(
    'FiberQLinks',
    "{count} feature(s) name one cable by their cable reference and another by their Cable FiberQ UUID; each "
    "reference still names its own cable, and Validate's rule B3 lists them")
_NOT_FOLLOWED = QT_TRANSLATE_NOOP(
    'FiberQLinks',
    "{count} feature(s) name a cable whose FiberQ ID is empty or held by another cable of its layer, so their "
    "cable reference was left as it was and may now name another cable")
_LEFT_EDITING = QT_TRANSLATE_NOOP(
    'FiberQLinks',
    "it stayed in edit mode after its save failed, so the cable references of {count} feature(s) still use the "
    "cables' feature numbers from before this save")
_NO_SESSION = QT_TRANSLATE_NOOP(
    'FiberQLinks',
    "it would not start editing, so the cable references of {count} feature(s) still use the cables' feature "
    "numbers from before this save")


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


def is_cable_layer(layer) -> bool:
    """True for a valid line layer whose FiberQ name is Aerial cables or Underground cables, judged now."""
    return _fiberq_layer(layer, CABLE_LAYER_NAMES, _is_line)


def cable_layers(project) -> list:
    """The valid line layers of ``project`` whose FiberQ name is Aerial cables or Underground cables."""
    return [layer for layer in project.mapLayers().values() if is_cable_layer(layer)]


def is_link_layer(layer) -> bool:
    """True for a valid point layer whose FiberQ name is Optical slack or Fiber break, judged now."""
    return _fiberq_layer(layer, LINK_LAYER_NAMES, _is_point)


def link_layers(project) -> list:
    """The point layers of ``project`` whose FiberQ name is Optical slack or Fiber break."""
    return [layer for layer in project.mapLayers().values() if is_link_layer(layer)]


def is_slack_layer(layer) -> bool:
    """True for a valid point layer whose FiberQ name is Optical slack, judged now."""
    return _fiberq_layer(layer, (SLACK_LAYER_NAME,), _is_point)


#: The custom property FiberQ sets on a slack or fibre break layer whose ``cable_uuid`` column it made: added to
#: the data source, in a layer it made or imported, or found empty and taken. The column is then FiberQ's,
#: whatever it holds.
LINK_COLUMN_MARK = "fiberq/cable_uuid_column"

#: ``{layer id: True when its cable_uuid column is FiberQ's}``, judged by :func:`owns_link_column` on first use
#: and dropped at each project open and when layers are added (:func:`forget_link_columns`).
_OWNERS = {}

#: The layers whose ``cable_uuid`` column of the user's own the log has named since the project was opened.
_NAMED = set()

#: How many of a column's values one look among the cables takes (:func:`_judged`): a cable holds one of the
#: first values of FiberQ's own column, so a large column is not read whole against every cable layer.
_JUDGED_AT_ONCE = 500


def forget_link_columns(opened=False) -> None:
    """Drop what :func:`owns_link_column` judged: when layers are added, and at each project open (``opened``),
    after which the log names a column of the user's own again."""
    _OWNERS.clear()
    if opened:
        _NAMED.clear()


def mark_link_column(layer) -> None:
    """Mark ``layer``'s ``cable_uuid`` column as FiberQ's (:data:`LINK_COLUMN_MARK`): FiberQ made it."""
    layer.setCustomProperty(LINK_COLUMN_MARK, True)
    _OWNERS.pop(layer.id(), None)


def _marked(layer) -> bool:
    value = layer.customProperty(LINK_COLUMN_MARK)
    return value is True or str(value).strip().lower() in ("true", "1")


def _judged(layer, field, index) -> bool:
    """Whose the ``cable_uuid`` column ``field`` (at ``index``) of ``layer`` is, judged now: True for FiberQ's.

    One read of the column's values, through the edit buffer, and, when it
    holds any, a look for them among the cable layers' FiberQ IDs, a part of
    the values at a time, which ends at the first part a cable holds a value
    of.
    """
    if field.type() != FieldType.String:
        return False
    if _marked(layer):
        return True
    values = sorted({_text(value) for value in layer.uniqueValues(index)} - {""})
    if not values:
        mark_link_column(layer)
        return True
    project = _project_of(layer)
    cables = cable_layers(project)
    for start in range(0, len(values), _JUDGED_AT_ONCE):
        found = holders_of(project, values[start:start + _JUDGED_AT_ONCE], layers=cables,
                           stop=lambda _value, _holder: True)
        if any(found.values()):
            return True
    return False


def owns_link_column(layer) -> bool:
    """True when the ``cable_uuid`` column of ``layer``, a slack or fibre break layer, is FiberQ's (the module
    docstring); False for a column of the user's own, or none.

    Only a text column can be FiberQ's. A marked one is; an unmarked one is
    when it holds no value (then it is marked), or when a cable holds at least
    one of its values. Any other is the user's: one WARNING in the log names
    the layer and the column. Judged once per layer, on first use;
    :func:`forget_link_columns` drops the judgements.
    """
    try:
        fields = layer.fields()
        index = fields.indexOf(CABLE_UUID_FIELD)
        if index < 0:
            return False
        layer_id = layer.id()
        owned = _OWNERS.get(layer_id)
        if owned is None:
            owned = _OWNERS[layer_id] = _judged(layer, fields.at(index), index)
            if not owned and layer_id not in _NAMED:
                _NAMED.add(layer_id)
                logger.warning(f"'{layer.name()}' has a {CABLE_UUID_FIELD} column of the user's own, so FiberQ "
                               f"leaves it as it is and names the layer's cables by their layer and feature number")
        return owned
    except RuntimeError as exc:
        # A layer whose C++ object is already gone.
        logger.warning(f"could not check the {CABLE_UUID_FIELD} column: {exc}")
        return False


def link_fields(layer) -> LinkFields:
    """The cable reference columns of ``layer``: '' for one it does not have; the pair both or neither. A
    ``cable_uuid`` column of the user's own (:func:`owns_link_column`) is one it does not have."""
    names = layer.fields().names()
    layer_id, fid = fm.cable_link_fields(names)
    own = CABLE_UUID_FIELD in names and owns_link_column(layer)
    return LinkFields(CABLE_UUID_FIELD if own else "", layer_id, fid)


def _source_file(layer) -> str:
    """The file on this computer that the OGR layer ``layer`` reads, or '': a database OGR reads ('PG:...'), a web
    service or a file inside an archive is none. A folder OGR reads as one data source, a File Geodatabase or a
    folder of shapefiles, is such a file too.

    OGR reads a file inside an archive through one of GDAL's virtual file systems, whose sources begin with
    /vsi: "/vsizip/<archive>/<file>" for a file inside a ZIP archive, /vsitar/ for one inside a tar archive,
    and others. The path QGIS decodes from such a source can be the archive itself, a file on this computer,
    though OGR cannot add a column to the file inside it: a source with a /vsi prefix is none."""
    source = layer.source()
    parts = QgsProviderRegistry.instance().decodeUri("ogr", source)
    if parts.get("vsiPrefix") or source.startswith("/vsi"):
        return ""
    path = parts.get("path") or ""
    return path if os.path.isfile(path) or os.path.isdir(path) else ""


def _alterable_at_open(layer) -> bool:
    """True for the layers the open may add the ``cable_uuid`` column to: a memory layer, and an OGR layer that
    reads a file on this computer (a GeoPackage, a shapefile, a GeoJSON file, ...) or a folder OGR reads as one
    data source (a File Geodatabase, a folder of shapefiles)."""
    if layer.providerType() == "memory":
        return True
    return layer.providerType() == "ogr" and bool(_source_file(layer))


def _file_locked(path, asked) -> bool:
    """True when another program holds the SQLite file ``path`` (a GeoPackage) locked, so that a column added
    now would wait for it: OGR waits some seconds and fails. Asked without waiting, once per file (``asked``
    keeps the answers by the file's real path), by taking the lock the column needs and giving it back at once:
    an exclusive one, which a program reading the file in a transaction of its own holds up too, as one writing
    to it does (in a file in WAL mode, a writer alone)."""
    real = os.path.realpath(path)
    if real not in asked:
        asked[real] = False
        try:
            with closing(sqlite3.connect("file:%s?mode=rw" % quote(real), uri=True, timeout=0,
                                         isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                db.execute("ROLLBACK")
        except sqlite3.Error as exc:
            # Another refusal, a read-only file say, is the column's to report.
            asked[real] = isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc)
    return asked[real]


def _read_without_locks() -> bool:
    """True when QGIS reads a GeoPackage nobody edits through a connection opened read-only and without locks: QGIS
    3.24 and later with GDAL 3.4.2 and later, whose NOLOCK open option it uses ("OGR provider: only enable
    journal_mode = wal when editing", in QGIS's change log). Before, QGIS opens the file for writing from the
    start, as QGIS 3.22 does (measured on 3.22.16)."""
    try:
        from osgeo import gdal
    except ImportError:
        return False
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", getattr(gdal, "__version__", ""))
    return bool(found) and Qgis.QGIS_VERSION_INT >= 32400 and tuple(map(int, found.groups())) >= (3, 4, 2)


def _rollback_journal(path) -> bool:
    """True when ``path`` is an SQLite file in a rollback journal mode: byte 18 of its header, the file format's
    write version, is 1 (2 is WAL mode). Read from the file, not through a connection, so asking changes nothing."""
    try:
        with open(path, "rb") as handle:
            header = handle.read(20)
    except OSError:
        return False
    return header[:16] == b"SQLite format 3\x00" and header[18:19] == b"\x01"


#: Why the open adds no ``cable_uuid`` column to a GeoPackage SQLite could not write (:func:`_sqlite_can_write`).
_READ_ONLY_FILE = QT_TRANSLATE_NOOP('FiberQErrors', "the GeoPackage is read-only")


def _sqlite_can_write(path) -> bool:
    """False when SQLite could not write the GeoPackage ``path``: this user cannot write the file, or cannot write
    its folder, where a write in a rollback journal mode creates its journal, unless the file is in WAL mode and its
    -wal and -shm files are there and writable, which SQLite then writes through. Asked of the file system
    (``os.access``), without a connection. On Windows, where it reads only a file's read-only flag, a folder counts
    as writable."""
    real = os.path.realpath(path)
    if not os.access(real, os.W_OK):
        return False
    if os.access(os.path.dirname(real) or os.curdir, os.W_OK):
        return True
    return not _rollback_journal(real) and all(os.access(real + suffix, os.W_OK) for suffix in ("-wal", "-shm"))


def _table_of(layer) -> str:
    """The GeoPackage table ``layer`` reads: the one its source names, else, for a source that names it by its
    index ('<file>|layerid=N') or names none, the one table its provider lists; '' when it lists more."""
    table = QgsProviderRegistry.instance().decodeUri("ogr", layer.source()).get("layerName") or ""
    if table:
        return table
    tables = layer.dataProvider().subLayers()
    parts = tables[0].split(QgsDataProvider.SUBLAYER_SEPARATOR) if len(tables) == 1 else []
    return parts[1] if len(parts) > 1 else ""


def _has_column(path, table) -> bool:
    """True when the table ``table`` of the SQLite file ``path`` has the ``cable_uuid`` column on disk (SQLite
    compares column names without case), read through a connection that writes nothing."""
    try:
        with closing(sqlite3.connect("file:%s?mode=ro" % quote(os.path.realpath(path)), uri=True)) as db:
            columns = db.execute('PRAGMA table_info("%s")' % table.replace('"', '""')).fetchall()
    except sqlite3.Error:
        return False
    return CABLE_UUID_FIELD.lower() in {str(row[1]).lower() for row in columns}


def _read_by_another(layer, path, table) -> bool:
    """True when another valid OGR layer of ``layer``'s project reads the table ``table`` of the GeoPackage ``path``
    (:func:`_table_of`; names compared as SQLite compares them), as QGIS's Copy Layer and Paste Layer/Group leave
    one: only then can the table have the column, given through that layer, while ``layer`` lacks it."""
    folded = sqlite_fold(table)
    return any(other.id() != layer.id() and sqlite_fold(_table_of(other)) == folded
               for other in _file_layers(_project_of(layer), os.path.realpath(path)))


def _read_again(layers) -> None:
    """Read each of ``layers`` again (QgsVectorLayer.reload), keeping its selection, which QGIS clears when it reads
    a layer again: a column added changes no feature number. The edit buffer and the undo stack of a layer being
    edited are QGIS's own, and stay. Each layer is then counted at once, and QGIS keeps that count: a layer read
    again forgets the count it had, and in a file in a rollback journal mode the connection it then reads through,
    opened read-only and without locks, cannot count a table once an edit session has switched the file to WAL mode
    (-1 for a table whose count the file does not keep, and "unable to open database file" in GDAL's log)."""
    for layer in layers:
        selected = layer.selectedFeatureIds()
        layer.reload()
        if selected:
            layer.selectByIds(selected)
        layer.featureCount()


def _file_layers(project, real) -> list:
    """The valid OGR layers of ``project`` that read the file whose real path is ``real``."""
    found = []
    for layer in project.mapLayers().values():
        if isinstance(layer, QgsVectorLayer) and layer.providerType() == "ogr" and layer.isValid():
            source = _source_file(layer)
            if source and os.path.realpath(source) == real:
                found.append(layer)
    return found


def _read_files_again(project, changed) -> None:
    """Read again every layer of ``project`` on a GeoPackage the open changed through a connection of its own
    (``changed``: the file's real path, and the ids of the layers read since its last change).

    QGIS keeps the read-only connection it opened on a file for every layer that reads the file, and opens another
    one, for the layers read from then on, once the file has changed. A layer that ends an edit session takes the
    newer connection. In a file the session left in WAL mode, that connection could not read the table of a layer
    it had not read before the change: the layer counted -1 features and read every value as NULL ("unable to open
    database file" in GDAL's log), and Save all and the interchange bundle wrote those NULLs. Read again, every
    layer of the file reads it through the newer connection, as in the next session."""
    for real, done in changed.items():
        _read_again([layer for layer in _file_layers(project, real) if layer.id() not in done])


def _add_column_apart(layer, path, changed) -> bool:
    """Add the ``cable_uuid`` column to the GeoPackage table ``layer`` reads, through an SQLite connection of this
    function's own, closed before it returns, unless the table has it already (another layer of the same table, read
    before this one, gave it), and read the layer again so that it has the column. ``changed`` notes the file and
    the layers read since its last change, for :func:`_read_files_again`. False when the layer's source names no
    table, or SQLite refuses: the caller then asks the provider, which says why."""
    table = _table_of(layer)
    if not table:
        return False
    real = os.path.realpath(path)
    quoted = table.replace('"', '""')
    try:
        with closing(sqlite3.connect("file:%s?mode=rw" % quote(real), uri=True, timeout=0,
                                     isolation_level=None)) as db:
            columns = {str(row[1]).lower() for row in db.execute('PRAGMA table_info("%s")' % quoted)}
            if CABLE_UUID_FIELD.lower() not in columns:
                db.execute('ALTER TABLE "%s" ADD COLUMN "%s" TEXT' % (quoted, CABLE_UUID_FIELD))
                changed[real] = set()
    except sqlite3.Error:
        # A read-only file, say: the provider is asked next, and reports the refusal as it always has.
        return False
    _read_again([layer])
    changed.setdefault(real, set()).add(layer.id())
    return True


def _add_link_column(layer, provider, path, errors, changed) -> bool:
    """Add the ``cable_uuid`` column to the data source of ``layer``, leaving the rest of the session as it was.

    QGIS 3.24 and later read the layers of a GeoPackage nobody edits through one connection, opened read-only and
    without locks, in the file's rollback journal mode (:func:`_read_without_locks`). A column added through the
    provider opens a second connection, for writing, which switches the file to WAL mode and stays open for the rest
    of the session (measured on QGIS 3.40.15, 4.2.3 and 4.4.0). The first connection cannot read a file in WAL mode:
    from then on the other layers of the file fail to count their features ("unable to open database file" in the
    log, -1 for a table whose count the file does not keep, so a wrong total in Validate). And in an automatic
    transaction group the layer writes its next feature through the connection kept open, beside the group's, which
    holds the file's lock: "database is locked", and that feature is not saved.

    So a GeoPackage QGIS reads that way (:func:`_read_without_locks`), in a rollback journal mode, gets the
    column through an SQLite connection of its own (:func:`_add_column_apart`), with the statement GDAL runs for
    it, and keeps its journal mode; every layer of the file is then read again (:func:`_read_files_again`). Any
    other GeoPackage, and one SQLite refuses the column, gets it through the provider inside an update mode of
    its own, left at once, so that no connection stays open: a file in WAL mode, which QGIS reads with locks, and
    every GeoPackage of a QGIS that opens it for writing from the start, as 3.22 does, where the column added
    through a connection of FiberQ's own left the group's rollback unable to take back a cable (measured on
    3.22.16, the file in a rollback journal mode). A layer whose table already has the column, given through
    another layer of the same table, is read again instead, except on such a QGIS, where it has the column from the
    next open: a layer read again there left the rollback of an automatic transaction group, set before the open
    or after it, unable to take back a cable and its loop. Any other data source, a layer set read-only and a data
    source that takes no new columns go to :func:`add_columns` as before. A GeoPackage that SQLite could not write
    (:func:`_sqlite_can_write`) gets no column and one warning that says it is read-only, without asking the
    provider, whose refusal printed a GDAL error line at every open.
    """
    field = new_field(CABLE_UUID_FIELD, FieldType.String)
    takes_columns = bool(provider.capabilities() & provider.Capability.AddAttributes)
    if provider.storageType() != "GPKG" or layer.readOnly() or not takes_columns:
        return add_columns(layer, [field], errors)
    if path and not _sqlite_can_write(path):
        # SQLite and the provider would both refuse the column, and the provider's refusal prints a GDAL error line
        # at every open.
        errors.add(layer.name(), QCoreApplication.translate('FiberQErrors', _READ_ONLY_FILE))
        return False
    if _rollback_journal(path) and _read_without_locks() and _add_column_apart(layer, path, changed):
        return True
    table = _table_of(layer)
    if table and _read_by_another(layer, path, table) and _has_column(path, table):
        # Another layer of the same table, read before this one, gave the table the column: the provider would
        # refuse it a second time ("already exists"), so the layer is read again instead. A table no other layer
        # reads is not asked: the open opens no connection to the file beyond its lock's. Not on a QGIS that opens
        # the file for writing from the start: a layer read again there left the rollback of an automatic
        # transaction group, set before the open or after it, unable to take back a cable and its loop (measured
        # on 3.22.16). The layer has the column from the next open.
        if not _read_without_locks():
            return False
        _read_again([layer])
        return True
    entered = provider.enterUpdateMode()
    try:
        return add_columns(layer, [field], errors)
    finally:
        if entered:
            provider.leaveUpdateMode()


def ensure_link_field(layer, asked=None, changed=None) -> bool:
    """True when ``layer`` has FiberQ's ``cable_uuid`` column, added here when it can be.

    Only on a memory layer or a file layer, one OGR reads from a file or a
    folder on this computer (:func:`_alterable_at_open`): a database table,
    read through OGR or another provider, and a file inside an archive are
    never altered when a project is opened, and nothing is logged for them.
    Never through an edit session, so no session is started or committed, and
    in a way that leaves the rest of the session as it was
    (:func:`_add_link_column`), and marked as FiberQ's. A layer being
    edited is left for the next open: a column added there would join the
    user's open session. So is a layer in a GeoPackage or SQLite file that
    another program has locked (:func:`_file_locked`; ``asked`` keeps the
    answer for each file across the layers of one open). Each other
    refusal is one WARNING in the log, never a message: the layer keeps
    naming its cables by the pair alone. On a QGIS that opens a GeoPackage
    for writing from the start (3.22), a layer whose table another layer
    gave the column has it from the next open, and nothing is logged
    (:func:`_add_link_column`). A column of that name the user made
    (:func:`owns_link_column`) is left as it is, with no alias. A file the
    column changed has its other layers read again (:func:`_read_files_again`):
    here, or by the caller that passes ``changed`` and reads them once for
    all its layers.
    """
    if not isinstance(layer, QgsVectorLayer):
        return False
    alone = changed is None
    if alone:
        changed = {}
    try:
        provider = layer.dataProvider()
        if provider is None:
            return False
        if provider.fields().indexOf(CABLE_UUID_FIELD) < 0:
            if not _alterable_at_open(layer):
                return False
            if layer.editBuffer() is not None:
                logger.warning(f"'{layer.name()}' is being edited, so its {CABLE_UUID_FIELD} column is added "
                               f"when the project is next opened")
                return False
            path = _source_file(layer) if provider.storageType() in ("GPKG", "SQLite") else ""
            if path and _file_locked(path, asked if asked is not None else {}):
                logger.warning(f"'{layer.name()}' is in a file another program has locked, so its "
                               f"{CABLE_UUID_FIELD} column is added when the project is next opened")
                return False
            log_only = OperationErrors(f"Adding the {CABLE_UUID_FIELD} column")
            if not _add_link_column(layer, provider, path, log_only, changed):
                return False
            if provider.fields().indexOf(CABLE_UUID_FIELD) < 0:
                logger.warning(f"'{layer.name()}' did not keep its new {CABLE_UUID_FIELD} column")
                return False
            mark_link_column(layer)
        if not owns_link_column(layer):
            return False
        index = layer.fields().indexOf(CABLE_UUID_FIELD)
        if index >= 0 and layer.attributeAlias(index) != CABLE_UUID_ALIAS:
            layer.setFieldAlias(index, CABLE_UUID_ALIAS)
    except RuntimeError as exc:
        # A layer whose C++ object is already gone.
        logger.warning(f"could not check the {CABLE_UUID_FIELD} column: {exc}")
        return False
    finally:
        if alone and changed:
            _read_files_again(_project_of(layer), changed)
    return True


def ensure_link_fields(project) -> int:
    """:func:`ensure_link_field` for every slack and fibre break layer of ``project``; how many have FiberQ's
    column. Run at each project open, so whose column each layer has is judged again first, whether a file is
    locked is asked once, and the layers of a file the column changed are read again once, after the last."""
    forget_link_columns(opened=True)
    asked, changed = {}, {}
    added = sum(1 for layer in link_layers(project) if ensure_link_field(layer, asked, changed))
    _read_files_again(project, changed)
    return added


# --- which cable a row names -----------------------------------------------

class _Rules:
    """The cable layers of a project, their data sources and their namesake copies, read once.

    ``layers``, when given, are the layers to judge instead of the cable layers: the FiberQ point layers, for the
    elements a pass-through record lists (:mod:`fiberq.core.link_entries`).
    """

    def __init__(self, project, layers=None):
        self.project = project
        self.layers = cable_layers(project) if layers is None else list(layers)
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


#: How many times :func:`_read_blanks_again` reads the cables that came without a FiberQ ID again, at most.
_READS_AGAIN = 3


def _read_blanks_again(layer, index, values):
    """Read again, each on its own, the cables of ``values`` (``{fid: FiberQ ID}``, read in an open transaction)
    that came without a FiberQ ID, while the provider holds an ID none of the cables gave.

    A read of the same table that asks for fewer columns -- the map render's, a snapping index's -- and that starts
    while the cables are read blanks the columns of the cables read after it: their feature IDs come, their FiberQ
    IDs do not. The provider's distinct values of the column, one query no other read disturbs, tell whether an ID
    was lost; a cable read on its own asks for its column again.
    """
    blank = [fid for fid, value in values.items() if not value]
    if not blank:
        return
    held = {_text(value) for value in layer.uniqueValues(index)} - {""}
    for _attempt in range(_READS_AGAIN):
        if not blank or held <= set(values.values()):
            return
        for fid in blank:
            request = QgsFeatureRequest(fid).setFlags(QgsFeatureRequest.Flag.NoGeometry)
            request.setSubsetOfAttributes([index])
            for feature in layer.getFeatures(request):
                if index < feature.attributeCount():
                    values[fid] = _text(feature.attribute(index))
        blank = [fid for fid in blank if not values[fid]]


class CableIndex:
    """Every cable of the project by its FiberQ ID, from one read of each cable layer, for readers of many rows.

    The cable layers are read through their edit buffers, without geometry:
    a feature deleted in an open session holds nothing, one added there does.
    In an automatic transaction group whose edit session is open the map
    render that follows a change of the selection, the one Generate terminal
    slacks starts from, reads the same tables while the index is built, and a
    plain read then lost most of the cables (measured on a city-sized
    project): there each layer is read plainly, and when that read did not
    give every feature ID the provider holds, plainly once more, and by
    feature ID when the second read did not either
    (:func:`fiberq.utils.steady_reads.every_feature`).
    """

    def __init__(self, project=None):
        self.project = project if project is not None else QgsProject.instance()
        self._rules = _Rules(self.project)
        self._holders = {}
        self._uuids = {}
        self._fids = {}
        self._duplicates = None
        with steady_reads.steady():
            for layer in self._rules.layers:
                self._read(layer)

    def _read(self, layer):
        """Add the cables of ``layer`` to the index: one read of its FiberQ ID column."""
        index = layer.fields().indexOf(UUID_FIELD)
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        request.setSubsetOfAttributes([index] if index >= 0 else [])
        fids = self._fids[layer.id()] = set()
        values = {}
        for feature in steady_reads.every_feature(layer, request):
            fid = feature.id()
            if fid in fids:
                continue        # QGIS 3.22 lists a rolled-back add of an automatic group twice
            fids.add(fid)
            values[fid] = _text(feature.attribute(index)) if 0 <= index < feature.attributeCount() else ""
        if index >= 0 and steady_reads.steadily_read(layer):
            _read_blanks_again(layer, index, values)
        for fid, value in values.items():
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

    def slack_cables(self, cable_uuid, layer_id, fid, link_layer=None) -> set:
        """The cables ``{(cable layer id, cable fid)}`` whose slack total counts a row, as :func:`rows_of_cable`
        counts it: for a row with a Cable FiberQ UUID, the cable the row names (:meth:`resolve`) and a cable that
        holds that ID and that its pair names; for a row with none, the cable its pair names. Empty for a row
        whose cable cannot be named."""
        value = _text(cable_uuid)
        if not value:
            return {(_text(layer_id), _fid(fid))} if self.has_feature(layer_id, fid) else set()
        resolution = self.resolve(value, layer_id, fid, link_layer)
        cables = {(resolution.holder.layer_id, resolution.holder.fid)} if resolution.status == OK else set()
        cables.update((holder.layer_id, holder.fid) for holder in self._holders.get(value, ())
                      if _names(holder, layer_id, fid))
        return cables

    def shared_cables(self) -> set:
        """The cables ``{(cable layer id, cable fid)}`` that hold a FiberQ ID another cable holds too, in the
        cable's own data source or in a layer that is no namesake copy: duplicates Validate's rule B4 reports."""
        shared = set()
        for found in self.duplicates().values():
            for holder in found:
                own = self._rules.sources.get(holder.layer_id)
                if sum(1 for other in found if self._rules.is_near(other.layer_id, own)) > 1:
                    shared.add((holder.layer_id, holder.fid))
        return shared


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

    The slack layers stored where the cable layer is, plus the project's first
    slack layer (:func:`fiberq.core.layer_manager.find_slack_layer`) when it
    is stored there too, when no other data source holds a layer of its FiberQ
    name, or when the cable layer's data source holds no slack layer: then it
    is the layer every slack total read before 1.8.0. A copy of the slack layer
    in another data source, such as the Preview Map's, is left out. Each table
    once (:func:`one_per_table`): a second layer reading the same table, as
    QGIS's Copy Layer and Paste Layer/Group leave one, is left out; every row
    of each layer kept counts. The slack tools write a new loop into one of
    them, or into a layer reading the same table (:func:`slack_target`).
    """
    links = link_layers(project)
    return one_per_table(project, _slack_layers(project, cable_layer, links), links)


def _slack_layers(project, cable_layer, links=None) -> list:
    """:func:`slack_layers_of` with every layer that reads one of its tables; ``links`` = :func:`link_layers`."""
    from .layer_manager import find_slack_layer

    slack = [layer for layer in (link_layers(project) if links is None else links)
             if canonical_layer_name(layer.name()) == SLACK_LAYER_NAME]
    source = data_source_key(cable_layer)
    chosen = [layer for layer in slack if data_source_key(layer) == source]
    pick = find_slack_layer(project)
    if pick is not None and pick.id() not in {layer.id() for layer in chosen}:
        known = slack if pick.id() in {layer.id() for layer in slack} else slack + [pick]
        if not chosen or canonical_layer_name(pick.name()) not in namesake_names(known, data_source_key):
            chosen.append(pick)
    return chosen


def table_of(layer) -> tuple:
    """The table ``layer`` reads its rows from: its data source (:func:`data_source_key`) and the table's name
    there, folded as SQLite folds it in a file. A memory layer, or a layer whose table cannot be told, reads a
    table of its own."""
    if layer.providerType() == "memory":
        return ("layer", layer.id())
    table = QgsProviderRegistry.instance().decodeUri(layer.providerType(), layer.source()).get("layerName")
    if not table and layer.providerType() == "ogr" and layer.dataProvider() is not None:
        # A source that names its table by its number ('|layerid=7') or names none, such as a shapefile: the
        # provider lists the one table it reads, as for the column a project open adds (:func:`_table_of`).
        table = _table_of(layer)
    if not table and layer.providerType() != "ogr":
        table = QgsDataSourceUri(layer.source()).table()
    if not table:
        return ("layer", layer.id())
    source = data_source_key(layer)
    return (source, sqlite_fold(table) if source[0] == "file" else str(table))


def one_per_table(project, layers, links=None) -> list:
    """``layers``, each slack or fibre break table once: a layer is replaced by the one that stands for its table.

    Several layers of one FiberQ name can read one table: QGIS's Copy Layer
    and Paste Layer/Group give a second layer of the same name and source, and a
    table added again, under the other FiberQ name or through its number
    ('|layerid=7'), reads the same rows. Their loops are one set of loops.
    A layer without a filter (subset string) reads every row a filtered one
    reads, so it stands for them all; filtered layers alone stand for their
    own filters, a layer for each filter. Among the layers that may stand for
    a table: one whose edit session holds changes, else one in edit mode,
    else the layer the slack or fibre break tool writes to, else the first in
    the project. The project's layers are judged together, so every caller
    takes the same layer for a table, whichever of them it was given.
    ``links`` = :func:`link_layers`, when the caller has them.
    """
    from .layer_manager import find_break_layer, find_slack_layer

    known = link_layers(project) if links is None else links
    ids = {layer.id() for layer in known}
    named = {}
    for layer in known + [layer for layer in layers if layer.id() not in ids]:
        named.setdefault(canonical_layer_name(layer.name()), []).append(layer)
    groups = {}
    for name, alike in named.items():
        # A name only one layer holds needs no table told apart.
        for layer in alike:
            groups.setdefault((name, table_of(layer) if len(alike) > 1 else None), []).append(layer)
    standing = {group[0].id(): group[0] for group in groups.values() if len(group) == 1}
    shared = [group for group in groups.values() if len(group) > 1]
    tools = set()
    if shared:
        tools = {pick.id() for pick in (find_slack_layer(project), find_break_layer(project)) if pick is not None}

    def rank(layer):
        if layer.isEditable():
            return 0 if layer.isModified() else 1
        return 2 if layer.id() in tools else 3

    for group in shared:
        unfiltered = [layer for layer in group if not layer.subsetString()]
        for layer in group:
            peers = unfiltered or [other for other in group if other.subsetString() == layer.subsetString()]
            standing[layer.id()] = min(peers, key=rank)
    kept = []
    for layer in layers:
        chosen = standing[layer.id()]
        if all(other.id() != chosen.id() for other in kept):
            kept.append(chosen)
    return kept


def same_table(layer, other) -> bool:
    """True when ``layer`` and ``other`` read their rows from one table (:func:`table_of`), whatever their
    filters."""
    return table_of(layer) == table_of(other)


def slack_target(project, cable_layer):
    """The slack layer a new loop on one of ``cable_layer``'s cables goes into, one of S(cable)
    (:func:`slack_layers_of`) or a layer reading the same table, so that the cable's slack total counts it; None
    when S(cable) is empty, and the slack tools then make their layer.

    The project's first slack layer (:func:`fiberq.core.layer_manager.find_slack_layer`) when it is one of
    them, else the first of them stored where the cable layer is. A copy of the slack layer in another data
    source, such as the Preview Map's, that comes first in the project gets no loop for a cable layer whose
    data source holds a slack layer.
    """
    from .layer_manager import find_slack_layer

    layers = _slack_layers(project, cable_layer)
    pick = find_slack_layer(project)
    if pick is not None and pick.id() in {layer.id() for layer in layers}:
        return pick
    source = data_source_key(cable_layer)
    return next((layer for layer in layers if data_source_key(layer) == source), layers[0] if layers else None)


def near_link_layers(project, cable_layer) -> list:
    """The slack and fibre break layers whose rows FiberQ may change for ``cable_layer``'s cables.

    For each FiberQ name, Optical slack and Fiber break: the layers of that
    name stored where the cable layer is, and those whose name no other data
    source holds. When the cable layer's data source holds none of that name
    and several data sources do, the layer the tool of that name writes to
    (:func:`fiberq.core.layer_manager.find_slack_layer`,
    :func:`~fiberq.core.layer_manager.find_break_layer`), as
    :func:`slack_layers_of` takes it, and no other. A copy in another data
    source, such as the Preview Map's, is left out. Each table once
    (:func:`one_per_table`). Every layer :func:`slack_layers_of` gives is
    among them.
    """
    from .layer_manager import find_break_layer, find_slack_layer

    layers = link_layers(project)
    sources = {layer.id(): data_source_key(layer) for layer in layers}
    own = data_source_key(cable_layer)
    copies = namesake_names(layers, lambda layer: sources[layer.id()])
    near = [layer for layer in layers
            if sources[layer.id()] == own or canonical_layer_name(layer.name()) not in copies]
    held = {canonical_layer_name(layer.name()) for layer in near}
    for pick in (find_slack_layer(project), find_break_layer(project)):
        if pick is None or pick.id() not in sources or canonical_layer_name(pick.name()) in held:
            continue
        near.append(pick)
        held.add(canonical_layer_name(pick.name()))
    return one_per_table(project, near, layers)


def slack_total_field(cable_layer) -> str:
    """The column ``cable_layer`` keeps its cables' slack total in: the first of :data:`SLACK_TOTAL_FIELDS` it has,
    or '' when it has none."""
    names = cable_layer.fields().names()
    return next((name for name in SLACK_TOTAL_FIELDS if name in names), "")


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
    for feature in steady_reads.features(link_layer, query):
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


def other_holders(project, cable_layer, fid, value, standing=False, sweep=None) -> list:
    """The features other than cable ``fid`` that hold ``value``, as the FiberQ ID sweep counts them.

    Read through the edit buffers in the FiberQ layers of the cable layer's
    data source and in those no other data source shares a name with; the
    namesake copies of other data sources count only when those hold the
    value on a feature other than the cable and the other adds of its layer.
    A link to a waiting cable reads it.

    With ``standing``, as Cut infrastructure asks before it cuts a cable
    (:mod:`fiberq.addons.infrastructure_cut`): the cables among them that
    will still hold ``value`` once the layers are saved, read in the cable
    layers alone, the only features a slack loop, a fibre break or a
    relation names. An add waiting in its layer's edit session, which no
    save of the session stored (:func:`_unsaved`), is left out only when
    ``sweep``, the FiberQ ID sweep that runs at the saves
    (:class:`~fiberq.core.identity_sync.IdentitySync`), will name the cable
    its original (:func:`_named_original`) and the add's own save reads the
    cable's layer, or a saved feature holding ``value`` in the add's own data
    source, such as a copy of the cable's layer kept there
    (:func:`_read_at_its_save`), so that the add gets an ID of its own at that
    save. The namesake copies of other data sources are not read.
    """
    followed = [layer for layer in (cable_layers(project) if standing else followed_layers(project))
                if layer.fields().indexOf(UUID_FIELD) >= 0]
    sources = {layer.id(): data_source_key(layer) for layer in followed}
    own = data_source_key(cable_layer)
    copies = namesake_names(followed, lambda layer: sources[layer.id()])

    def near(layer):
        return sources[layer.id()] == own or canonical_layer_name(layer.name()) not in copies

    here = (cable_layer.id(), fid)
    found = holders_of(project, [value], first_layer=cable_layer,
                       layers=[layer for layer in followed if near(layer)]).get(value, [])
    others = [holder for holder in found if (holder.layer_id, holder.fid) != here]
    if standing:
        if _named_original(project, cable_layer, fid, value, sweep):
            read = _read_at_its_save(project, cable_layer, sources, own, value, sweep)
            others = [holder for holder in others if not (_waiting_holder(project, holder, sweep) and read(holder))]
        return others
    wider = [holder for holder in others
             if not (holder.layer_id == cable_layer.id() and _waiting(cable_layer, holder.fid))]
    far = [layer for layer in followed if not near(layer)]
    if wider and far:
        others += holders_of(project, [value], layers=far).get(value, [])
    return others


def _named_original(project, cable_layer, fid, value, sweep) -> bool:
    """True when the FiberQ ID sweep ``sweep`` will name cable ``fid`` the original of ``value`` against every add
    waiting in an edit session that holds it too.

    FiberQ bound ``value`` to the cable with no copy to check, or the cable is
    saved and FiberQ does not vouch for ``value``; and nothing the sweep keeps
    of earlier saves leaves ``value`` beside a saved feature
    (:meth:`~fiberq.core.identity_sync.IdentitySync.leaves_open`). Never with
    no sweep, when no save gives such an add an ID of its own, nor in a
    buffered transaction group, whose save the sweep does not see.
    """
    if sweep is None or uses_buffered_groups(project):
        return False
    if uuid_utils.carrier(value) == (cable_layer.id(), fid):
        named = not uuid_utils.needs_check(value)
    else:
        named = not _unsaved(cable_layer, fid, sweep) and not uuid_utils.is_trusted(value)
    return named and not sweep.leaves_open(value)


def _unsaved(layer, fid, sweep) -> bool:
    """True when ``fid`` is an add of ``layer``'s open edit session that no save of the session stored.

    In an automatic transaction group the edit buffer keeps listing an add
    that Save Layer Edits stored while the layer stays in its edit session;
    the FiberQ ID sweep ``sweep`` knows those
    (:meth:`~fiberq.core.identity_sync.IdentitySync.settled`). With no
    sweep every add the edit buffer lists counts.
    """
    return _waiting(layer, fid) and not (sweep is not None and sweep.settled(layer, fid))


def _waiting_holder(project, holder, sweep=None) -> bool:
    """True when ``holder`` is an add of its layer's open edit session that no save of the session stored."""
    layer = project.mapLayer(holder.layer_id)
    return isinstance(layer, QgsVectorLayer) and _unsaved(layer, holder.fid, sweep)


def _read_at_its_save(project, cable_layer, sources, own, value, sweep):
    """A test of a holder of the cable's FiberQ ID ``value`` in a cable layer: True when the FiberQ ID sweep
    ``sweep`` at the save of the holder's layer reads ``cable_layer``, or a saved feature holding ``value`` in the
    holder's own data source.

    The sweep reads the FiberQ layers of the saved layer's data source, and
    those of other data sources whose name no other data source holds
    (IdentitySync's near layers); a namesake of another data source only
    when the value is held more than once nearer. So the cable's layer is
    read when the holder's layer is in its data source ``own`` (``sources``
    maps the cable layers to theirs), or when no other data source holds a
    FiberQ layer of the cable layer's name, as the sweep counts them over
    the project's FiberQ layers with an ID column. The holder's own data
    source counts too: there a saved feature holding ``value``, such as one
    of a copy of the cable's layer kept in that data source, makes the
    holder the add that gets an ID of its own (:func:`_saved_holder_in`).
    Otherwise the save may leave the holder the ID, and the holder counts.
    """
    name = canonical_layer_name(cable_layer.name())
    shared = []
    held = {}       # data source -> a saved feature there holds value

    def read(holder) -> bool:
        source = sources.get(holder.layer_id)
        if source == own:
            return True
        if not shared:
            layers = [layer for layer in followed_layers(project) if layer.fields().indexOf(UUID_FIELD) >= 0]
            shared.append(name in namesake_names(layers, data_source_key))
        if not shared[0]:
            return True
        if source not in held:
            held[source] = _saved_holder_in(project, source, value, sweep)
        return held[source]

    return read


def _saved_holder_in(project, source, value, sweep) -> bool:
    """True when a feature of a FiberQ layer with an ID column in the data source ``source``
    (:func:`~fiberq.core.identity_sync.data_source_key`) holds ``value``, read through the edit buffers, and is not
    an add that no save of its edit session stored (:func:`_unsaved`)."""
    layers = [layer for layer in followed_layers(project)
              if layer.fields().indexOf(UUID_FIELD) >= 0 and data_source_key(layer) == source]
    for holder in holders_of(project, [value], layers=layers).get(value, []):
        layer = project.mapLayer(holder.layer_id)
        if isinstance(layer, QgsVectorLayer) and not _unsaved(layer, holder.fid, sweep):
            return True
    return False


def _uuid_for_waiting(project, cable_layer, fid, value, errors):
    """The FiberQ ID a link to the waiting cable ``fid`` stores, stamping it first where the rules say; or None."""
    if not value:
        return _stamp_target(cable_layer, fid, errors)
    here = (cable_layer.id(), fid)
    if _vouched(value, here):
        return value
    others = other_holders(project, cable_layer, fid, value)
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
    """``{fid: (cable layer id, cable fid, cable FiberQ ID)}`` of ``fids`` as they are now.

    A row the edit buffer adds is taken from the buffer, which holds it as it
    is now, as a read through the layer gives it too, in an ordinary buffer and
    in a transaction group's alike; the others are read through the layer, in
    one request, which opens the data source only when there are any.
    """
    names = layer.fields()
    indexes = [names.indexOf(name) if name else -1 for name in (fields.layer_id, fields.fid, fields.uuid)]
    buffer = layer.editBuffer()
    added = buffer.addedFeatures() if buffer is not None else {}
    rows, others = {}, []
    for fid in fids:
        feature = added.get(fid)
        if feature is None:
            others.append(fid)
        else:
            rows[fid] = _values(feature, indexes)
    if others:
        request = (QgsFeatureRequest().setFilterFids(sorted(others)).setFlags(QgsFeatureRequest.Flag.NoGeometry)
                   .setSubsetOfAttributes([index for index in indexes if index >= 0]))
        for feature in layer.getFeatures(request):
            rows.setdefault(feature.id(), _values(feature, indexes))
    return rows


def _values(feature, indexes) -> tuple:
    """The attributes of ``feature`` at ``indexes``; None for an index of -1."""
    attributes = feature.attributes()
    return tuple(attributes[index] if 0 <= index < len(attributes) else None for index in indexes)


def keep_links_in_buffer(layer, project, errors=None, record=None) -> int:
    """Keep the cable references of ``layer``'s rows added or edited in this session; how many values were written.

    Called at the layer's save, from inside the commit (the module docstring).
    It writes only into ``layer``'s edit buffer, and only a value that differs
    through :func:`same_link`. ``record`` is ``{fid: (cable layer id, cable fid,
    cable FiberQ ID)}`` of the rows as an earlier save of the same session left
    them (automatic transaction groups): such a row counts as saved, and one
    unchanged since is left alone. It is updated with the rows as this save
    leaves them. The save :func:`keep_links_across_renumber` makes of its own
    rewrite is left alone: it has already named each row's cable.
    """
    if layer.id() in _REWRITING:
        return 0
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


def _differing(fields, row, target) -> list:
    """``[(position, column, value)]`` that make ``row`` read as ``target``, each part compared through
    :func:`same_link`."""
    names = (fields.layer_id, fields.fid, fields.uuid)
    values = (_text(target[0]), _fid(target[1]), _text(target[2]) or None)
    changes = []
    for position in range(3):
        only_row = tuple(row[position] if index == position else None for index in range(3))
        only_target = tuple(target[position] if index == position else None for index in range(3))
        if not same_link(only_row, only_target):
            changes.append((position, names[position], values[position]))
    return changes


def _keep_row(keeper, fid, kind, row) -> tuple:
    """Keep one row of :func:`keep_links_in_buffer`; the row as it is left."""
    target = _target(keeper, kind, row)
    if target is None or same_link(row, target):
        return row
    left = list(row)
    for position, name, value in _differing(keeper.fields, row, target):
        if not keeper.write(fid, name, value):
            break
        left[position] = value
    return tuple(left)


# --- the cables whose slack a save changes ------------------------------------

def _link(row):
    """``row``, ``(cable layer id, cable fid, cable FiberQ ID)``, as the cable reference a slack total follows:
    ``(cable FiberQ ID, cable layer id, cable fid)`` in plain values, as :func:`resolve_links` takes it; None for a
    row that names no cable. A feature number that is no whole number counts as none."""
    if row is None:
        return None
    value, layer_id, number = _text(row[2]), _text(row[0]), _fid(row[1])
    if number is _REFUSED:
        number = None
    if not value and (not layer_id or number is None):
        return None
    return (value, layer_id, number)


def _saved_rows(layer, fields, fids) -> dict:
    """``{fid: (cable layer id, cable fid, cable FiberQ ID)}`` of ``fids`` as ``layer``'s data source holds them:
    no geometry, the reference columns only."""
    provider = layer.dataProvider()
    stored = provider.fields()
    names = [name if name and stored.indexOf(name) >= 0 else "" for name in (fields.layer_id, fields.fid, fields.uuid)]
    request = (QgsFeatureRequest().setFilterFids(sorted(fids)).setFlags(QgsFeatureRequest.Flag.NoGeometry)
               .setSubsetOfAttributes([name for name in names if name], stored))
    rows = {}
    for feature in provider.getFeatures(request):
        rows.setdefault(feature.id(), tuple(feature[name] if name else None for name in names))
    return rows


def _not_one_cable(project, layer, moved):
    """The ``(before, now)`` links of ``moved``, ``{fid: (before, now)}``, that do not both name one cable."""
    links = {}
    for fid, pair in moved.items():
        for position, link in enumerate(pair):
            if link is not None:
                links[(fid, position)] = link
    resolved = resolve_links(project, links, layer) if links else {}
    for fid, pair in sorted(moved.items()):
        named = [(resolution.holder.layer_id, resolution.holder.fid)
                 for resolution in (resolved.get((fid, 0)), resolved.get((fid, 1)))
                 if resolution is not None and resolution.status == OK]
        if len(named) == 2 and named[0] == named[1]:
            continue        # before and now name one and the same cable
        yield pair


def links_a_save_changes(layer, project) -> set:
    """The cable references whose slack the pending save of slack layer ``layer`` changes, each as
    ``(cable FiberQ ID, cable layer id, cable fid)``.

    Read from inside the commit, from an ordinary edit buffer, after link
    keeping, so the data source still holds every row as it was saved:

    * a deleted row: its reference as the data source holds it;
    * a saved row whose slack length changed: its reference as the data source
      holds it and as the layer holds it now;
    * a saved row whose reference alone changed: the same two, unless both name
      one and the same cable;
    * an added row: its reference as the layer holds it.

    A row's other columns and its point do not change a slack total.
    """
    fields = link_fields(layer)
    buffer = layer.editBuffer()
    if buffer is None or not (fields.layer_id or fields.uuid):
        return set()
    names = layer.fields()
    length = fm.actual_field(names.names(), "duzina_m")
    length_index = names.indexOf(length) if length else -1
    link_indexes = {names.indexOf(name) for name in fields if name} - {-1}
    added = set(buffer.addedFeatures())
    deleted = set(buffer.deletedFeatureIds()) - added
    measured, relinked = set(), set()
    for fid, attributes in buffer.changedAttributeValues().items():
        if fid in added or fid in deleted:
            continue
        if length_index >= 0 and length_index in attributes:
            measured.add(fid)
        elif link_indexes & set(attributes):
            relinked.add(fid)
    if not (added or deleted or measured or relinked):
        return set()
    before = _saved_rows(layer, fields, deleted | measured | relinked)
    now = _read_rows(layer, fields, added | measured | relinked)
    links = {_link(before.get(fid)) for fid in deleted | measured}
    links |= {_link(now.get(fid)) for fid in added | measured}
    moved = {fid: (_link(before.get(fid)), _link(now.get(fid))) for fid in relinked}
    for pair in _not_one_cable(project, layer, moved):
        links.update(pair)
    links.discard(None)
    return links


# --- keeping links when a save numbers the cables again -----------------------

#: Ids of the slack and break layers whose save :class:`_Renumbering` makes of its own rewrite: link keeping
#: (:func:`keep_links_in_buffer`) leaves them alone.
_REWRITING = set()

#: A layer a save moves into a GeoPackage, as :class:`_Renumbering` holds it: its id, name, the GeoPackage and
#: table it goes to, whether the move may number its features again (it is no GeoPackage table yet), and, for a
#: cable layer a pair names that it may number again, ``{fid: FiberQ ID}`` before the move ('' for none) and the
#: IDs held twice there; never the layer object, which the move may delete.
_Move = namedtuple("_Move", "layer_id name path table renumbered uuids doubled")


def _is_gpkg_table(layer) -> bool:
    """True for a layer QGIS's OGR provider reads from a GeoPackage table: a move into a GeoPackage keeps its fids."""
    if layer.providerType() != "ogr":
        return False
    provider = layer.dataProvider()
    return provider is not None and provider.storageType() == "GPKG"


def _is_fiberq_point_layer(layer) -> bool:
    if not (isinstance(layer, QgsVectorLayer) and layer.isValid() and _is_point(layer)):
        return False
    return canonical_layer_name(layer.name()) is not None


def is_fiberq_point_layer(layer) -> bool:
    """True for a valid point layer whose name the FiberQ schema resolves, judged now."""
    return _is_fiberq_point_layer(layer)


def _reads_table(layer, gpkg_path, folded_table) -> bool:
    """True for a valid layer QGIS's OGR provider reads from the table ``folded_table`` (see
    :func:`~fiberq.core.gpkg_target.sqlite_fold`) of the GeoPackage ``gpkg_path``."""
    if not (isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.providerType() == "ogr"):
        return False
    return sqlite_fold(table_in_use(layer.source(), gpkg_path) or "") == folded_table


def _may_renumber(layers, kept) -> bool:
    """True when a cable or FiberQ point layer among ``layers``, but for the positions ``kept`` the save does not
    write, is not already a GeoPackage table, so the move may give its features other numbers."""
    for position, layer in enumerate(layers):
        if position in kept:
            continue
        if not (_fiberq_layer(layer, CABLE_LAYER_NAMES, _is_line) or _is_fiberq_point_layer(layer)):
            continue
        if not _is_gpkg_table(layer):
            return True
    return False


def _named_by_link_rows(project) -> set:
    """The layer ids the pairs of the slack loops and fibre breaks name, read through the edit buffers."""
    named = set()
    for layer in link_layers(project):
        fields = link_fields(layer)
        if fields.layer_id:
            named.update(_text(value) for value in layer.uniqueValues(layer.fields().indexOf(fields.layer_id)))
    named.discard("")
    return named


def _named_by_entries(project) -> set:
    """The layer ids the relations and pass-through entries name (:mod:`fiberq.core.link_entries`)."""
    return link_entries.layers_named(project)


#: What names the features of a layer by their feature numbers: each ``reader(project)`` gives the ids of the
#: layers it names, read once before a save moves anything. Only a layer one of them names is read before its move.
_NAMING_READERS = [_named_by_link_rows, _named_by_entries]


def _uuids_by_fid(layer) -> dict:
    """``{fid: FiberQ ID}`` of every feature of ``layer``, '' for none: no geometry, one column."""
    index = layer.fields().indexOf(UUID_FIELD)
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    request.setSubsetOfAttributes([index] if index >= 0 else [])
    found = {}
    for feature in layer.getFeatures(request):
        found[feature.id()] = _text(feature.attribute(index)) if 0 <= index < feature.attributeCount() else ""
    return found


def _all_rows(layer, fields) -> dict:
    """``{fid: (cable layer id, cable fid, cable FiberQ ID)}`` of every row of ``layer``, read through the layer."""
    names = layer.fields()
    indexes = [names.indexOf(name) for name in (fields.layer_id, fields.fid, fields.uuid) if name]
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes(indexes)
    rows = {}
    for feature in layer.getFeatures(request):
        rows.setdefault(feature.id(), (feature[fields.layer_id], feature[fields.fid],
                                       feature[fields.uuid] if fields.uuid else None))
    return rows


class _Renumbering:
    """The keeper :func:`keep_links_across_renumber` yields: the layers a save moved, by id, and what their
    features held before the move."""

    def __init__(self, project, errors, layers, kept):
        self.project = project
        title = getattr(errors, "operation", None) or QCoreApplication.translate('FiberQLinks', _REWRITE)
        #: Its own collector: whatever the keeping meets, the save's own steps after the loop still run.
        self.errors = OperationErrors(title, getattr(errors, "iface", None), absorb=True)
        self.active = False
        self.committed = set()
        self.named = set()
        self.moves = {}
        #: layer id -> {fid: FiberQ ID} of a FiberQ point layer the entries name, before a move that may number it
        #: again: the elements of the pass-through records follow it (:mod:`fiberq.core.link_entries`).
        self.points = {}
        try:
            # The layers the save commits: one of them still in edit mode afterwards is one whose commit failed.
            self.committed = {layer.id() for layer in layers}
            self.active = _may_renumber(layers, kept)
            if self.active:
                for reader in _NAMING_READERS:
                    self.named |= reader(project)
        except Exception as exc:     # whatever it meets, the save goes on, without the keeping
            self.errors.add(None, exc)
            self.active = False

    def before_move(self, layer, gpkg_path, table):
        """``layer``, committed, is about to be written into ``table`` of ``gpkg_path``."""
        if not self.active:
            return
        try:
            layer_id = layer.id()
            if layer_id not in self.named:
                return
            renumbered = not _is_gpkg_table(layer)
            cable = _fiberq_layer(layer, CABLE_LAYER_NAMES, _is_line)
            uuids = _uuids_by_fid(layer) if renumbered and cable else None
            doubled = frozenset(value for value, count in Counter((uuids or {}).values()).items()
                                if value and count > 1)
            if renumbered and not cable and _is_fiberq_point_layer(layer):
                self.points[layer_id] = _uuids_by_fid(layer)
            self.moves[layer_id] = _Move(layer_id, layer.name(), gpkg_path, table, renumbered, uuids, doubled)
        except Exception as exc:     # whatever it meets, the save goes on, without the keeping
            self.errors.add(None, exc)
            self.active = False

    def finish(self):
        """Once every layer has moved: rewrite the rows that name a moved layer (the module docstring), then heal
        the relations and pass-through entries from what the moved layers held before the move.

        The rewrite only names each row's cable again, so it runs inside
        :func:`fiberq.core.link_sync.relinking` and re-totals no cable. The
        moves are handed to :func:`fiberq.core.link_sync.note_moves` first: a
        slack edit this save carried is re-totalled once the save is over, on
        the cable its row named before the move.
        """
        # Here and not at the top: link_sync imports this module.
        from .link_sync import note_moves, relinking

        with self.errors:
            if self.active and self.moves:
                found = {layer_id: self._found(move) for layer_id, move in self.moves.items()}
                note_moves({layer_id: (found[layer_id], move.renumbered, move.uuids, move.doubled)
                            for layer_id, move in self.moves.items()})
                with relinking():
                    self._rewrite(found)
                before = {layer_id: move.uuids for layer_id, move in self.moves.items() if move.uuids is not None}
                before.update(self.points)
                renamed = {layer_id: new_id for layer_id, new_id in found.items()
                           if new_id and new_id != layer_id and not self.moves[layer_id].renumbered}
                link_entries.heal_entries(self.project, before, renamed)
            link_entries.entries_changed(self.project)

    def _found(self, move):
        """The id ``move``'s layer has after the move, or None when the project does not have it."""
        layer = self.project.mapLayer(move.layer_id)
        if isinstance(layer, QgsVectorLayer) and layer.isValid():
            return move.layer_id
        # Built again from the GeoPackage, below QGIS 3.36 under another id: the one layer reading its table.
        wanted = sqlite_fold(move.table)
        found = [candidate.id() for candidate in self.project.mapLayers().values()
                 if _reads_table(candidate, move.path, wanted)]
        if len(found) == 1:
            return found[0]
        logger.warning(f"'{move.name}' is not in the project under its id after the save, and {len(found)} "
                       f"layers read its table {move.table}: the slack loops and fibre breaks that name it rely on "
                       f"their Cable FiberQ UUID")
        return None

    def _rewrite(self, found):
        index = CableIndex(self.project)
        for layer in link_layers(self.project):
            fields = link_fields(layer)
            if not fields.layer_id:
                continue
            writes, counted = {}, Counter()
            for fid, row in sorted(_all_rows(layer, fields).items()):
                if _text(row[0]) not in self.moves:
                    continue
                target, kind = self._target(layer, fields, row, found, index)
                counted[kind] += 1
                if target is not None and not same_link(row, target):
                    writes[fid] = _differing(fields, row, target)
            for kind, source in (("conflict", _CONFLICTS), ("not followed", _NOT_FOLLOWED)):
                if counted[kind]:
                    self.errors.add(layer.name(), safe_format(QCoreApplication.translate('FiberQLinks', source),
                                                              source, count=counted[kind]))
            if writes:
                self._write(layer, writes)

    def _target(self, link_layer, fields, row, found, index):
        """``(target, kind)``: what ``row``, whose pair names a moved layer, holds once kept, or None to leave it
        as it is; ``kind`` is 'conflict', 'not followed' or ''."""
        layer_id, cable_fid, value = row
        move = self.moves[_text(layer_id)]
        new_id = found[move.layer_id]
        number = _fid(cable_fid)
        if new_id is None or number is _REFUSED:
            return None, ""     # a layer not found again: the row relies on its ID; a number no integer: B1's
        holder = None
        before = ""
        if number is not None and move.renumbered and move.uuids is not None and number in move.uuids:
            before = move.uuids[number]
            if not before or before in move.doubled:
                return None, "not followed"
            holders = [found_holder for found_holder in index.holders(before) if found_holder.layer_id == new_id]
            if len(holders) != 1:
                return None, "not followed"
            holder = holders[0]
        elif number is not None and not move.renumbered and index.has_feature(new_id, number):
            holder = IdentityHolder(new_id, move.name, number)
            before = index.uuid_of(new_id, number)
        own = _text(value) if fields.uuid else ""
        if holder is None:
            return self._from_uuid(link_layer, row, own, index), ""
        if not fields.uuid:
            return (holder.layer_id, holder.fid, None), ""
        if not own:
            storable = before and index.storable(before, holder.layer_id, holder.fid, link_layer)
            return (holder.layer_id, holder.fid, before if storable else None), ""
        conflict = own != before and bool(index.holders(own))
        return (holder.layer_id, holder.fid, own), ("conflict" if conflict else "")

    @staticmethod
    def _from_uuid(link_layer, row, own, index):
        """The target of a row whose pair named no cable: the one near cable holding its ID, saved; or None."""
        if not own:
            return None
        rules = index.rules
        near_source = rules.own_source(link_layer, row[0])
        near = [holder for holder in index.holders(own) if rules.is_near(holder.layer_id, near_source)]
        if len(near) != 1 or near[0].fid < 0:
            return None
        return (near[0].layer_id, near[0].fid, own)

    def _write(self, layer, writes):
        """Write ``writes``, ``{fid: [(position, column, value)]}``, into ``layer``: in a session of FiberQ's own,
        committed, or in the session the user keeps open, unsaved."""
        if layer.isEditable():
            if layer.id() in self.committed:
                self.errors.add(layer.name(), safe_format(
                    QCoreApplication.translate('FiberQLinks', _LEFT_EDITING), _LEFT_EDITING, count=len(writes)))
                return
            layer.beginEditCommand(QCoreApplication.translate('FiberQLinks', _REWRITE))
            if self._changed(layer, writes):
                layer.endEditCommand()
            else:
                layer.destroyEditCommand()
            return
        if not layer.startEditing():
            self.errors.add(layer.name(), safe_format(
                QCoreApplication.translate('FiberQLinks', _NO_SESSION), _NO_SESSION, count=len(writes)))
            return
        _REWRITING.add(layer.id())
        try:
            saved = self._changed(layer, writes) and check_commit(layer, self.errors)
        finally:
            _REWRITING.discard(layer.id())
        if not saved and not layer.rollBack():
            logger.warning(f"{layer.name()}: the cable references FiberQ began to rewrite are still in its edit "
                           f"buffer")

    def _changed(self, layer, writes) -> bool:
        """Every change of ``writes`` made in ``layer``'s session; False at the first one refused, reported."""
        for fid, changes in sorted(writes.items()):
            for _position, name, value in changes:
                if not layer.changeAttributeValue(fid, layer.fields().indexOf(name), value):
                    _report(self.errors, layer, safe_format(
                        QCoreApplication.translate('FiberQLinks', _WRITE_REFUSED), _WRITE_REFUSED, fid=fid))
                    return False
        return True


@contextmanager
def keep_links_across_renumber(project, errors, layers, kept=()):
    """Keep the cable references of the slack loops and fibre breaks while a save moves ``layers`` into a
    GeoPackage (the module docstring); yields the keeper.

    The save calls the keeper's ``before_move(layer, gpkg_path, table)`` for
    each layer it writes, after the layer's commit and before the write;
    ``kept`` are the positions in ``layers`` of those it does not write (a
    table already living in that file). On leaving the block the rows are
    rewritten. The keeper holds layer ids, names and the GeoPackage tables,
    never a layer object, and reports through a collector of its own under
    the heading of ``errors``, the save's, so the save's own steps after the
    loop run whatever the keeping meets.
    """
    keeper = _Renumbering(project, errors, list(layers), kept)
    try:
        yield keeper
    finally:
        keeper.finish()


__all__ = [
    "CABLE_UUID_FIELD", "CABLE_UUID_ALIAS", "CableIndex", "LINK_COLUMN_MARK", "LinkFields", "Resolution",
    "cable_layers", "ensure_link_field", "ensure_link_fields", "forget_link_columns", "is_cable_layer",
    "is_fiberq_point_layer", "is_link_layer", "is_slack_layer", "keep_links_across_renumber", "keep_links_in_buffer",
    "link_fields", "link_layers", "link_uuid", "links_a_save_changes", "mark_link_column", "near_link_layers",
    "one_per_table", "owns_link_column", "resolve_links", "rows_of_cable", "same_link", "same_table",
    "slack_layers_of", "slack_target", "slack_total_field", "table_of", "write_link",
]
