"""FiberQ interchange bundle reader — WP3 task 3.3.

The other direction of ``interchange_bundle``: reads a conformant bundle into a
QGIS project, as specified in ``docs/interchange-format.md``.

**It does not change the plugin's data model.** Features land in FiberQ's own
layers, with FiberQ's own field names and values, restored through the published
mapping. A bundle from another tool is *adapted into* FiberQ, not bolted beside
it.

The whole difficulty is rule 1 -- preserve, don't discard -- because this is the
side where discarding is tempting. Four cases, and only the first is easy:

* **A type the plugin has.** Mapped into its layer normally.
* **A type the plugin lacks** (a splitter, a patch cable, a micro duct). The
  feature is kept whole in the passthrough store and written out again
  unchanged. It is *never* reclassified to the nearest familiar type: a
  micro duct arriving as a pole cannot be turned back afterwards, and the
  import would look like it worked.
* **An attribute with no column here.** Kept against the feature's identity and
  re-emitted into its ``fq_extra_json`` on the way out.
* **A side-car table the plugin does not model** -- fibre splices, trays, duct
  occupancy. Kept verbatim, written back into the real table on export, so the
  data is still relational when it reaches a tool that does model it.

When the plugin later gains a real layer for something it passes through today,
the mapping is upgraded and those objects start importing properly. **Older
bundles still work**, because nothing was ever thrown away.
"""
import json
import os
import re
import sqlite3
from contextlib import closing

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureRequest,
    QgsGeometry, QgsProject, QgsVectorLayer,
)

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, QCoreApplication

from . import interchange as ic
from . import interchange_fields as fm
from . import link_entries
from .interchange_bundle import read_bundle_metadata
from .project_store import read_json_entry
from ..i18n import safe_format
from ..models import schema as fq_schema
from ..utils.compat import FieldType, new_field
from ..utils.geometry import transformed
from ..utils.logger import get_logger
from ..utils.uuid_utils import FIBERQ_UUID_FIELD

logger = get_logger(__name__)

#: A GeoPackage table name this reader is willing to interpolate into SQL.
#: Table names cannot be bound as parameters, and a bundle is a file from
#: somewhere else -- so the name is validated against this before it reaches a
#: query, rather than trusted because it came out of ``gpkg_contents``.
_SAFE_TABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_ .\-]{0,62}$")


def _safe_table(name):
    """Return ``name`` if it is a table name safe to quote into SQL, else ``None``."""
    return name if name and _SAFE_TABLE_NAME.fullmatch(str(name)) else None


def _quoted(identifier):
    """An SQL identifier in double quotes, with any quote inside doubled."""
    return '"' + str(identifier).replace('"', '""') + '"'


LATENT_ENTRY = ("StuboviPlugin", "LatentElements/latent_v1")

#: The columns of ``fq_relation`` and ``fq_relation_member`` this format version
#: defines; any other a row carries travels in the record's ``extra``.
_RELATION_COLUMNS = frozenset({"uuid", "name", "category"})
_MEMBER_COLUMNS = frozenset({"relation_uuid", "member_uuid", "order_index", "role"})

#: The columns of ``fq_path_stop`` this format version defines; any other a row
#: carries travels in the stop's ``extra``.
_PATH_STOP_COLUMNS = frozenset({"cable_uuid", "element_uuid", "order_index", "is_latent"})


def _unidentified(relations):
    """The project's relations with no identity of its own (a FiberQ 1.5.0 import's), by name."""
    by_name = {}
    for relation in relations:
        if relation.get("uuid") or ic.is_uuid(relation.get("id")):
            continue
        by_name.setdefault(relation.get("name") or "", []).append(relation)
    return by_name


def _is_null(value):
    """True for a NULL, however this QGIS hands one back: None (QGIS 4) or a NULL QVariant (QGIS 3)."""
    return value is None or (hasattr(value, "isNull") and value.isNull())


def _decoded(raw):
    """SQLite text as str, or as the bytes it is when it is not valid UTF-8.

    Another tool's text in another encoding -- "Optički" in CP1250 -- made
    sqlite3 raise "Could not decode to UTF-8" in the middle of an import, after
    features were added and before the store was saved, so all it kept was
    lost. As bytes it is kept byte for byte, and goes back as it came.
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return bytes(raw)


def _flag(value):
    """``is_latent`` as a bool. NULL is not latent: the column's own DEFAULT is 0."""
    try:
        return bool(int(value))
    except (TypeError, ValueError):
        return False


def _integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _agrees(project_elements, bundle_elements):
    """Whether every element the bundle lists is in the project's record, with its mark.

    Order is not compared, and neither are elements the project lists and the
    bundle does not: the dialog saves every candidate along the cable, an
    export may have left some out, and re-importing a project's own bundle
    must not warn about every cable.

    Two elements are one when their FiberQ IDs are, where both keep one, else
    when their pairs are (:func:`fiberq.core.link_entries.element_matches`):
    from 1.8.0 one side may keep the ID the other does not.
    """
    by_uuid, by_pair = {}, {}
    for element in project_elements:
        if not isinstance(element, dict):
            continue
        mark = bool(element.get("latent"))
        value = link_entries.element_uuid(element)
        if value:
            by_uuid.setdefault(value, mark)
        pair = link_entries.pair_of(element)
        if pair is not None:
            by_pair.setdefault(pair, []).append((value, mark))

    def mark_of(element):
        value = link_entries.element_uuid(element)
        if value in by_uuid:
            return by_uuid[value]
        pair = link_entries.pair_of(element)
        for stored, mark in by_pair.get(pair, []) if pair is not None else []:
            if not (value and stored):
                return mark
        return None

    return all(mark_of(e) == bool(e.get("latent")) for e in bundle_elements if isinstance(e, dict))


def _openable(name):
    """Whether OGR can open a table by this name through ``path|layername=``."""
    text = str(name or "")
    return bool(text) and "|" not in text and all(ord(ch) >= 32 for ch in text)


def _united_columns(before, columns):
    """``[name, declared type, pk position]`` lists of two imports, one per name.

    Compared regardless of case, as SQLite compares column names; the first
    declaration of a column wins.
    """
    united, seen = [], set()
    for column in list(before or []) + [list(c) for c in columns or []]:
        if not isinstance(column, (list, tuple)) or not column:
            continue
        folded = str(column[0]).lower()
        if folded not in seen:
            seen.add(folded)
            united.append(list(column))
    return united


#: An ``fq_*`` table this format version does not define, as FiberQ will carry it:
#: letters, digits and underscores, as every table the format does define.
_UNKNOWN_SIDECAR_NAME = re.compile(r"^fq_[A-Za-z0-9_]{1,60}$")

#: Columns a bundle adds that are not part of any FiberQ layer.
BUNDLE_COLUMNS = frozenset({"fq_type", "placement", "fq_extra_json", "fid"})

#: Logical schema type -> the type its field is built with.
_FIELD_TYPES = {
    "text": FieldType.String, "enum": FieldType.String, "int": FieldType.Int, "year": FieldType.Int,
    "double": FieldType.Double, "bool": FieldType.Bool,
}


def _field(name, logical_type="text"):
    """Build a :class:`QgsField` with :func:`fiberq.utils.compat.new_field`, which
    picks the constructor this QGIS accepts and a type name; an unknown type is text."""
    return new_field(name, _FIELD_TYPES.get(logical_type, FieldType.String))


class ImportResult:
    """What an import actually did, in enough detail to assert on."""

    def __init__(self, path=""):
        self.path = path
        self.layers = {}            # canonical layer name -> features added
        self.created = []           # layers this import had to create
        self.unsupported = {}       # fq_type -> features kept in passthrough
        self.extra_attributes = 0   # features carrying attributes with no column
        self.sidecar_kept = {}      # side-car table -> rows kept in passthrough
        self.already_present = 0    # features whose identity was already in the project
        self.relations = 0
        self.path_stops = 0
        self.passthrough = 0        # total rows in the store after the import
        self.metadata = {}
        self.foreign_metadata = {}  # keys another tool wrote, kept for the next bundle
        self.warnings = []
        self.errors = []

    @property
    def ok(self):
        return not self.errors

    @property
    def feature_count(self):
        return sum(self.layers.values())

    def summary(self):
        parts = [f"{len(self.layers)} layer(s), {self.feature_count} feature(s)"]
        if self.already_present:
            # An import adds and never updates. Saying how many it left alone
            # is what tells a re-import from a bundle with nothing in it.
            parts.append(f"{self.already_present} already in the project, left as they are")
        carried = sum(self.unsupported.values())
        if carried:
            parts.append(f"{carried} unsupported element(s) carried through")
        if self.extra_attributes:
            parts.append(f"{self.extra_attributes} feature(s) with extra attributes kept")
        if self.sidecar_kept:
            rows = sum(self.sidecar_kept.values())
            parts.append(f"{rows} side-car row(s) kept")
        return ", ".join(parts)


class InterchangeBundleReader:
    """Reads a FiberQ interchange bundle into a QGIS project."""

    def __init__(self, project=None):
        self.project = project or QgsProject.instance()

    # -- bundle inspection -------------------------------------------------

    @staticmethod
    def _feature_tables(gpkg_path, result):
        """The bundle's feature layers, from the GeoPackage's own contents table.

        Any name OGR can open: a feature table's name reaches the
        ``path|layername=`` URI, and SQL only quoted (the raw date text, by
        _stored_dates), and the element type comes from each
        feature's ``fq_type``, not from the name. The SQL-safe pattern this used
        silently skipped "Optički kablovi", "Kabelschächte" and "Poles (2024)".
        A name with ``|`` or a control character cannot be opened that way and
        is named in a warning instead.
        """
        with closing(sqlite3.connect(gpkg_path)) as conn:
            names = [
                row[0] for row in conn.execute(
                    "SELECT table_name FROM gpkg_contents WHERE data_type = 'features' "
                    "ORDER BY table_name")
            ]
        usable = [name for name in names if _openable(name)]
        skipped = [str(name) for name in names if name not in usable]
        if skipped:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} table(s) of the bundle could not be opened by name and were not "
                "imported: {names}")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src,
                count=len(skipped), names=", ".join(repr(n) for n in skipped)))
        return usable

    @staticmethod
    def _table_info(gpkg_path, table):
        """``(name as stored, [(column, declared type, pk position)])``, or ``(None, [])``.

        Looked up regardless of case, as SQLite itself resolves table names: a
        tool that wrote ``FQ_Splice_Point`` wrote the same table, and looking for
        the exact spelling left its rows behind.
        """
        if _safe_table(table) is None:
            return None, []
        with closing(sqlite3.connect(gpkg_path)) as conn:
            found = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND lower(name)=lower(?)",
                (table,)).fetchone()
            if found is None:
                return None, []
            # Differs from `table` (validated by _safe_table) only in case, and
            # exists in sqlite_master.
            columns = [(row[1], row[2] or "", int(row[5] or 0))
                       for row in conn.execute(f'PRAGMA table_info("{found[0]}")')]  # nosec B608
        return found[0], columns

    @staticmethod
    def _stored_dates(gpkg_path, table):
        """``{fid: {column: text}}``: what each DATE and DATETIME column of a table stored.

        A value carried to the next bundle -- in a feature's extras, or in a
        whole unsupported feature -- used to be QGIS's reading of the column,
        formatted again: 3.22 reads a GeoPackage DATETIME as local time and
        loses its Z, and every version rewrites text another tool stored in a
        form of its own (``2026-01-02 03:04:05``). The text the column holds is
        read here instead and carried as it is. Keyed by the feature id OGR
        reports: the table's integer primary key, or its rowid when it has none
        -- a REAL or TEXT key is not the feature id, and keyed by it the dates
        went to the wrong features.
        """
        try:
            with closing(sqlite3.connect(gpkg_path)) as conn:
                conn.text_factory = _decoded
                # The name came from gpkg_contents and passed _openable (no
                # control character), and is quoted, so it is only ever a name.
                info = list(conn.execute(f"PRAGMA table_info({_quoted(table)})"))  # nosec B608
                keys = [row for row in info if row[5]]
                dated = [row[1] for row in info if str(row[2] or "").upper() in ("DATE", "DATETIME")]
                if not dated:
                    return {}
                integer_key = len(keys) == 1 and "INT" in str(keys[0][2] or "").upper()
                key = _quoted(keys[0][1]) if integer_key else "rowid"
                columns = ", ".join([key] + [_quoted(name) for name in dated])
                rows = conn.execute(f"SELECT {columns} FROM {_quoted(table)}").fetchall()  # nosec B608
        except (sqlite3.Error, sqlite3.Warning) as e:
            logger.debug(f"Stored dates of '{table}' not read; QGIS's reading is carried: {e}")
            return {}
        return {row[0]: {name: value for name, value in zip(dated, row[1:]) if isinstance(value, str)}
                for row in rows}

    @classmethod
    def _table_rows(cls, gpkg_path, table):
        """Every row of a side-car table as JSON-safe dicts, or ``[]`` if it is not there.

        Through :func:`interchange.json_safe`: a BLOB comes back from sqlite3 as
        ``bytes``, and ``json.dumps`` raised on it mid-import -- after features
        had been added and before the passthrough store was saved.
        """
        name, _columns = cls._table_info(gpkg_path, table)
        if name is None:
            return []
        with closing(sqlite3.connect(gpkg_path)) as conn:
            conn.text_factory = _decoded
            # Validated and present: see _table_info.
            cursor = conn.execute(f'SELECT * FROM "{name}"')  # nosec B608
            columns = [d[0] for d in cursor.description]
            return [{column: ic.json_safe(value) for column, value in zip(columns, row)}
                    for row in cursor.fetchall()]

    # -- target layers -----------------------------------------------------

    def _find_layer(self, canonical):
        """An existing layer in the project for this canonical name, or ``None``."""
        for layer in self.project.mapLayers().values():
            if not isinstance(layer, QgsVectorLayer):
                continue
            if fq_schema.canonical_layer_name(layer.name()) == canonical:
                return layer
        return None

    def _ensure_layer(self, canonical, result):
        """The project's layer for a canonical name, created from the schema if absent.

        Built from ``models/schema.py`` rather than duplicated here, so an
        imported layer has exactly the fields FiberQ would have made itself.
        """
        existing = self._find_layer(canonical)
        if existing is not None:
            return existing

        layer_schema = fq_schema.get_layer_schema(canonical)
        if layer_schema is None:
            result.errors.append(f"No FiberQ schema for layer '{canonical}'.")
            return None

        crs = self.project.crs()
        authid = crs.authid() if crs.isValid() else "EPSG:3857"
        layer = QgsVectorLayer(
            f"{layer_schema.geometry}?crs={authid}", canonical, "memory")
        if not layer.isValid():
            result.errors.append(f"Could not create layer '{canonical}'.")
            return None

        provider = layer.dataProvider()
        provider.addAttributes([
            _field(f.key, f.field_type) for f in layer_schema.fields
        ])
        layer.updateFields()
        if layer.fields().indexOf(fm.CABLE_REFERENCE_FIELD) >= 0:
            # A slack or fibre break layer made here: its cable_uuid column is
            # FiberQ's, whatever the bundle puts in it (cable_links).
            from .cable_links import mark_link_column
            mark_link_column(layer)
        self.project.addMapLayer(layer)
        result.created.append(canonical)
        return layer

    # -- feature import ----------------------------------------------------

    def _restore_attributes(self, roster, bundle_feature, target_fields, stored_text=None):
        """Bundle attributes -> FiberQ's stored names and values.

        Returns ``(attributes, extras)``. *extras* holds canonical fields this
        plugin has no column for; they are kept against the feature's identity
        rather than dropped. ``stored_text`` is the feature's DATE and DATETIME
        text as the bundle holds it (:meth:`_stored_dates`), carried instead of
        QGIS's reading of it.
        """
        stored_text = stored_text or {}
        attributes = {}
        extras = {}
        for field in bundle_feature.fields():
            name = field.name()
            if name in BUNDLE_COLUMNS:
                continue
            value = bundle_feature.attribute(name)
            if name == FIBERQ_UUID_FIELD:
                attributes[FIBERQ_UUID_FIELD] = value
                continue
            if name.lower() == fm.CABLE_REFERENCE_FIELD:
                if fm.cable_link_fields(target_fields.names())[0]:
                    # Resolved to the project-local pair in a second pass, once
                    # every feature exists and has somewhere to point.
                    continue
                # An element FiberQ does not link to a cable (an outlet, say):
                # the reference is its data, kept like any other extra column.
                # It used to be dropped for every type.
            stored = fm.stored_field(roster, name) if roster else None
            # Through the pre-1.0 names: an old cable layer's installation type
            # lives in polaganje_kabla, and asking only for cable_laying found
            # nothing -- so the value took the "column the format does not
            # model" path into fq_extra_json instead of reaching the column
            # that was sitting right there holding the old value.
            actual = fm.actual_field(target_fields.names(), stored) if stored else ""
            if not actual:
                if name in stored_text:
                    # The text itself: one QGIS could not read as a date at all
                    # came back NULL, and was dropped with the rest.
                    extras[name] = stored_text[name]
                    continue
                # An empty string is a value, not an absence: only NULL is left
                # out -- None on QGIS 4, a NULL QVariant on QGIS 3, which was
                # kept as {"column": null} for every feature.
                if not _is_null(value):
                    # U19 / FU-9. The raw provider value used to go in here and
                    # json.dumps raised on a QDate, ending the import halfway.
                    extras[name] = ic.json_safe(value)
                continue
            attributes[actual] = fm.stored_value(roster, name, value)
        return attributes, extras

    def _import_feature(self, bundle_feature, target, roster, transform, stored_text=None):
        """Copy one bundle feature into a FiberQ layer, or answer ``(None, None)``.

        ``None`` means the feature could not be reprojected into the project's
        CRS. U13: ``transform()`` does not raise for an out-of-domain
        coordinate, it answers Success and leaves ``inf``, so the handler that
        used to sit here caught nothing and the feature was imported with
        infinite coordinates. The caller skips and counts those; importing a
        feature nobody can draw, snap to or measure is worse than leaving it
        out and saying so.
        """
        feature = QgsFeature(target.fields())
        geometry = QgsGeometry(bundle_feature.geometry())
        # isEmpty() as well as isNull() -- see the matching note in
        # interchange_bundle._canonical_layer. A `Point EMPTY` is not null and
        # has nothing to reproject.
        if transform is not None and not geometry.isNull() and not geometry.isEmpty():
            moved = transformed(geometry, transform)
            if moved is None:
                return None, None
            geometry = moved
        feature.setGeometry(geometry)

        attributes, extras = self._restore_attributes(
            roster, bundle_feature, target.fields(), stored_text)
        for name, value in attributes.items():
            index = target.fields().indexFromName(name)
            if index >= 0:
                feature.setAttribute(index, value)
        return feature, extras

    # -- the whole thing ---------------------------------------------------

    def read(self, gpkg_path):
        """Import a bundle into the project and report exactly what happened."""
        result = ImportResult(gpkg_path)
        if not gpkg_path or not os.path.isfile(gpkg_path):
            result.errors.append(f"No bundle at {gpkg_path}.")
            return result

        metadata = read_bundle_metadata(gpkg_path)
        result.metadata = metadata
        if metadata.get("format") != ic.FORMAT:
            result.errors.append(
                "This is not a FiberQ interchange bundle: its metadata does not "
                f"declare format '{ic.FORMAT}'. Open it as ordinary layers instead."
            )
            return result
        declared = metadata.get("format_version", "")
        if not ic.can_read_format_version(declared):
            # Spec section 9: refuse rather than import a bundle partially.
            result.errors.append(
                f"This bundle declares interchange format {declared or 'an unknown version'}; "
                f"this plugin implements {ic.FORMAT_VERSION}. Importing it partially "
                "would silently drop whatever the newer version added, so it is "
                "refused. Update FiberQ to read it."
            )
            return result

        self._restore_project_crs(metadata, result)

        storage_crs = QgsCoordinateReferenceSystem.fromEpsgId(ic.STORAGE_EPSG)
        passthrough = self._load_passthrough()
        uuid_index = {}
        # Per import: each feature's cable_uuid by its identity, the identities
        # this import added, and the slack/break rows with no cable_uuid column.
        self._cable_refs, self._added, self._detached = {}, set(), {}
        # How often this import added each identity to each layer, and the
        # identities it added more than once, to one layer or to several
        # (ambiguous); the slack and break rows naming one of those, held back
        # in a layer with the cable_uuid column and in one without it.
        self._added_per_layer, self._ambiguous = {}, set()
        self._held_back = self._held_back_kept = 0
        # Features whose attributes with no FiberQ column could not be kept,
        # and features with no identity at all.
        self._unusable_extras = self._unkeyed_extras = self._unidentified = 0
        self._extras_rows = None

        for table in self._feature_tables(gpkg_path, result):
            self._import_table(
                gpkg_path, table, storage_crs, passthrough, uuid_index, result)

        self._index_project(uuid_index)
        totals = {}
        for counts in self._added_per_layer.values():
            for identity, count in counts.items():
                totals[identity] = totals.get(identity, 0) + count
        self._ambiguous = {identity for identity, count in totals.items() if count > 1}
        self._restore_cable_references(gpkg_path, uuid_index, result, passthrough)
        self._restore_relations(gpkg_path, uuid_index, result)
        self._restore_path_stops(gpkg_path, uuid_index, result, passthrough)
        if self._ambiguous:
            # Unclaimed, v1.8.0. The features are imported as the bundle has
            # them (nothing is repaired); what names them is attached to none
            # of them. It used to be bound to whichever was added last.
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} FiberQ ID(s) are each used by more than one feature this import added (Validate "
                "rule B4 reports them); the relation members and pass-through elements that name them "
                "were attached to none of those features, and are kept and written out again with the "
                "next bundle.")
            warning = safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src, count=len(self._ambiguous))
            if self._held_back:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{rows} slack loop(s) and fibre break(s) that name them keep that FiberQ ID as their Cable "
                    "FiberQ UUID and no cable layer or feature number; Validate's rules B1 and B2 report them.")
                warning += " " + safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src, rows=self._held_back)
            if self._held_back_kept:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{rows} slack loop(s) and fibre break(s) that name them are in a layer with no Cable FiberQ "
                    "UUID column: they were attached to no cable, and that FiberQ ID is kept and written out "
                    "again with the next bundle.")
                warning += " " + safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src, rows=self._held_back_kept)
            result.warnings.append(warning)
        self._keep_unmodelled_sidecar(gpkg_path, passthrough, result)
        self._keep_foreign_metadata(metadata, passthrough, result)

        self._report_unkept_extras(result)
        result.passthrough = self._save_passthrough(passthrough)
        return result

    def _restore_project_crs(self, metadata, result):
        """Put the design back in the CRS it was authored in (spec section 5).

        A project that already holds vector layers keeps its own CRS: an import
        adds to somebody's work and does not get to reproject it. An empty
        project has no such claim -- its CRS is a QGIS default nobody chose, and
        honouring it lands the whole design in a geographic CRS, which FiberQ's
        own validation rule E1 objects to for good reason.
        """
        if self.project.crs().isValid() and self._holds_vector_layers():
            return
        epsg = (metadata.get("crs_epsg") or "").strip()
        if not epsg:
            return
        crs = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
        if crs.isValid():
            self.project.setCrs(crs)
        else:
            result.warnings.append(
                f"The bundle names EPSG:{epsg} as its authoring CRS, which this "
                "QGIS does not recognise. Set the project CRS yourself.")

    def _holds_vector_layers(self):
        """Does this project already contain work of its own?"""
        return any(isinstance(layer, QgsVectorLayer)
                   for layer in self.project.mapLayers().values())

    def _import_table(self, gpkg_path, table, storage_crs, passthrough,
                      uuid_index, result):
        """Import one bundle feature table, splitting it by element type.

        Grouped per feature, not per table: a bundle may legitimately carry more
        than one type in a table, and passthrough features certainly do.
        """
        source = QgsVectorLayer(f"{gpkg_path}|layername={table}", table, "ogr")
        if not source.isValid():
            result.errors.append(f"Could not read bundle layer '{table}'.")
            return

        dates = self._stored_dates(gpkg_path, table)
        by_target = {}
        for feature in source.getFeatures():
            fq_type = self._text(feature, "fq_type")
            placement = self._text(feature, "placement") or None
            canonical = ic.layer_for_type(fq_type, placement) if fq_type else None
            if canonical is None:
                self._keep_unsupported(feature, fq_type, placement, passthrough, result,
                                       dates.get(feature.id()))
                continue
            # U19. layer_for_type falls back to the placement-less layer when it
            # does not model this exact placement -- right, but the value is
            # still the user's data (spec 6.1: placement is an attribute, not a
            # type). Carried in the feature's extras so it survives the round
            # trip instead of vanishing into a NULL column.
            kept = None if ic.placement_is_modelled(fq_type, placement) else placement
            by_target.setdefault(canonical, []).append((feature, kept))
            if canonical in ("Optical slack", "Fiber break"):
                self._note_cable_reference(feature, canonical)

        for canonical, features in by_target.items():
            target = self._ensure_layer(canonical, result)
            if target is None:
                continue
            fq_type, _placement = ic.type_for_layer(canonical)
            roster = fm.roster_for_type(fq_type)
            transform = None
            if target.crs().isValid() and target.crs() != storage_crs:
                transform = QgsCoordinateTransform(
                    storage_crs, target.crs(), self.project)

            # Identity is permanent (spec section 4), so a feature whose uuid is
            # already in the layer is the *same* feature, not a second one.
            # Adding it again would put a duplicate identity in the project --
            # which validation rule B4 reports as an error, correctly.
            present = self._existing_identities(target)
            # Index what the project already holds, not only what this import
            # adds. Without it a second import resolves nothing, and the
            # restores below rewrite the project's relations and path stops as
            # empty -- an import that quietly demolishes what the first one
            # put back.
            for identity, fid in present.items():
                uuid_index.setdefault(identity, (target.id(), fid))
            pending = []
            extras_by_uuid = {}
            unreprojectable = 0
            for feature, kept_placement in features:
                identity = self._text(feature, FIBERQ_UUID_FIELD)
                if identity and identity in present:
                    result.already_present += 1
                    continue
                built, extras = self._import_feature(
                    feature, target, roster, transform, dates.get(feature.id()))
                if built is None:
                    # Nothing is recorded for a skipped feature -- not its
                    # extras, not its fq_extension rows. An fq_extension row
                    # whose owner_uuid names a feature that is not in the
                    # project would be re-emitted as an orphan by the next
                    # export.
                    unreprojectable += 1
                    continue
                pending.append(built)
                if kept_placement:
                    extras = dict(extras or {})
                    extras.setdefault("placement", kept_placement)
                if extras and identity:
                    extras_by_uuid[identity] = extras
                if self._absorb_extra_json(feature, identity, extras_by_uuid):
                    self._unusable_extras += 1
                elif not identity and (extras or self._text(feature, "fq_extra_json")):
                    # Kept against the feature's identity, and it has none.
                    self._unkeyed_extras += 1
                if not identity:
                    self._unidentified += 1

            if unreprojectable:
                result.warnings.append(
                    f"{unreprojectable} {canonical} feature(s) could not be reprojected into the "
                    "project CRS and were left out rather than imported with infinite coordinates."
                )

            ok, added = self._add_features(target, pending)
            if not ok:
                result.errors.append(f"Could not add features to '{canonical}'.")
                continue
            result.layers[canonical] = result.layers.get(canonical, 0) + len(added)
            counts = self._added_per_layer.setdefault(target.id(), {})
            for feature in added:
                identity = feature.attribute(FIBERQ_UUID_FIELD)
                if identity:
                    uuid_index[str(identity)] = (target.id(), int(feature.id()))
                    self._added.add(str(identity))
                    counts[str(identity)] = counts.get(str(identity), 0) + 1

            for identity, extras in extras_by_uuid.items():
                passthrough.append({
                    "uuid": ic.stable_uuid("extras", identity),
                    "owner_uuid": identity,
                    "kind": ic.EXTENSION_KIND_ATTRIBUTES,
                    "namespace": ic.EXTENSION_NAMESPACE,
                    "payload_json": json.dumps(extras, ensure_ascii=False, sort_keys=True),
                    "produced_by": self._producer(result),
                })
                result.extra_attributes += 1

    def _report_unkept_extras(self, result):
        """Say how many features' attributes with no FiberQ column were not kept, and why."""
        if self._unusable_extras:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} feature(s) carried an fq_extra_json that is not a JSON object; it "
                "was not imported, because it holds no attributes to keep.")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src,
                count=self._unusable_extras))
        if self._unidentified:
            # Identity is how an import knows a feature it has seen (spec 4):
            # without one it cannot, and a second import adds them again.
            if self._unkeyed_extras:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{count} feature(s) have no fiberq_uuid, so FiberQ cannot recognise them: "
                    "importing this bundle again adds them again. The attributes FiberQ has no "
                    "column for on {extras} of them could not be kept, since they are kept "
                    "against a feature's identity.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    count=self._unidentified, extras=self._unkeyed_extras))
            else:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{count} feature(s) have no fiberq_uuid, so FiberQ cannot recognise them: "
                    "importing this bundle again adds them again.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    count=self._unidentified))

    @staticmethod
    def _absorb_extra_json(feature, identity, extras_by_uuid):
        """Merge a feature's own ``fq_extra_json`` into what we keep for it.

        A bundle that already carried extras for this feature -- because some
        other tool could not model them either -- must not lose them here.

        Returns True when the feature had an ``fq_extra_json`` that could not
        be kept: not a JSON object, so there are no attributes in it to keep.
        It used to go with nothing but a debug line. Unclaimed (WP3 code, found
        in the v1.6.0 review); the caller counts it into a warning.
        """
        if feature.fields().indexFromName("fq_extra_json") < 0:
            return False
        value = feature.attribute("fq_extra_json")
        if isinstance(value, dict):
            # A JSON-typed column (GDAL's application/json subtype): QGIS hands
            # it over parsed. Through str() it was a Python repr, not JSON.
            carried = value
        elif isinstance(value, list):
            return True
        else:
            # A NULL is a NULL QVariant, not None, on QGIS 3: through _text, or it
            # reads as the text "NULL".
            raw = InterchangeBundleReader._text(feature, "fq_extra_json")
            if not raw:
                return False
            try:
                carried = json.loads(raw)
            except ValueError as e:
                logger.debug(f"fq_extra_json on {identity} is not valid JSON: {e}")
                return True
        if not isinstance(carried, dict):
            return True
        if identity:
            merged = dict(carried)
            merged.update(extras_by_uuid.get(identity, {}))
            extras_by_uuid[identity] = merged
        return False

    def _keep_unsupported(self, feature, fq_type, placement, passthrough, result,
                          stored_text=None):
        """Keep a whole feature this plugin has no layer for (spec section 8).

        Never reclassified to the nearest familiar type: that is irreversible,
        and the import would look like it worked. ``stored_text`` is as for
        :meth:`_restore_attributes`.
        """
        identity = self._text(feature, FIBERQ_UUID_FIELD)
        stored_text = stored_text or {}
        attributes = {}
        for field in feature.fields():
            name = field.name()
            if name in ("fid",):
                continue
            if name in stored_text:
                attributes[name] = stored_text[name]
                continue
            value = feature.attribute(name)
            if _is_null(value):
                continue
            # Was `str(value)` for anything non-primitive, which did not crash
            # but wrote 'PyQt5.QtCore.QDate(2025, 3, 17)' into the payload --
            # text no consumer of the format could read back. Same helper as
            # the attribute path, so a type added later is handled in one place.
            kept = ic.json_safe(value)
            if kept is None:
                continue
            attributes[name] = kept
        geometry = feature.geometry()
        payload = {
            "fq_type": fq_type,
            "placement": placement,
            "geometry_wkt": "" if geometry.isNull() else geometry.asWkt(),
            "attributes": attributes,
        }
        passthrough.append({
            "uuid": ic.stable_uuid("feature", identity or repr(sorted(attributes.items()))),
            "owner_uuid": identity,
            "kind": ic.EXTENSION_KIND_FEATURE,
            "namespace": ic.EXTENSION_NAMESPACE,
            "payload_json": json.dumps(payload, ensure_ascii=False, sort_keys=True),
            "produced_by": self._producer(result),
        })
        key = fq_type or "(no fq_type)"
        result.unsupported[key] = result.unsupported.get(key, 0) + 1

    # -- side-car ----------------------------------------------------------

    def _restore_cable_references(self, gpkg_path, uuid_index, result, passthrough):
        """Point slack loops and fibre breaks back at their cable.

        The bundle carries ``cable_uuid``; the plugin wants the local
        ``(cable_layer_id, cable_fid)`` pair. Done after every feature exists,
        because before that there is nothing to point at.

        From each feature's own ``cable_uuid``, recorded as the feature was read
        (``self._cable_refs``), whatever table it came from: this used to read
        the column only from a bundle table named exactly "Optical slack" or
        "Fiber break", so a bundle keeping its loops in any other table
        imported them unattached and said nothing. A reference is set only on a
        feature this import added -- re-importing a bundle used to re-point a
        loop the user had moved since, and to re-attach one the user had
        detached. A reference to a cable the project does not have is kept, not
        dropped, and written out again.

        From 1.8.0 the row also gets the cable's FiberQ ID in its own
        ``cable_uuid`` column, where the layer has one, when no other cable
        holds that ID (:meth:`~fiberq.core.cable_links.CableIndex.storable`).
        A reference to an ID this import added more than once names no cable:
        the row keeps that ID in its ``cable_uuid`` and no pair, where it used
        to be bound to the feature added last, and Validate's B1 and B2 name
        it. Without the column it is kept as an unresolved reference is, and
        the warning counts it apart: B1 and B2 cannot see it there.
        """
        for canonical in ("Optical slack", "Fiber break"):
            layer = self._find_layer(canonical)
            if layer is None:
                continue
            names = layer.fields().names()
            layer_id_field, fid_field = fm.cable_link_fields(names)
            layer_idx = layer.fields().indexFromName(layer_id_field) if layer_id_field else -1
            fid_idx = layer.fields().indexFromName(fid_field) if fid_field else -1
            uuid_idx = layer.fields().indexFromName(FIBERQ_UUID_FIELD)
            detached = sum(1 for identity in self._detached.get(canonical, [])
                           if not identity or identity in self._added)
            if detached:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{count} {layer} row(s) in the bundle carry no cable_uuid column, so they "
                    "were imported without being attached to a cable.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    count=detached, layer=canonical))
            if uuid_idx < 0:
                continue
            referenced = []
            for feature in layer.getFeatures():
                identity = feature.attribute(uuid_idx)
                cable_uuid = self._cable_refs.get(str(identity)) if identity else None
                if cable_uuid:
                    referenced.append((feature, str(identity), cable_uuid))
            if not referenced:
                continue
            if min(layer_idx, fid_idx) < 0:
                # On a pre-1.0 project the pair is kabl_layer_id / kabl_fid, so
                # this used to leave every imported loop detached -- with no
                # warning, which is the part that made it hard to notice.
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "'{layer}' has no cable reference columns, so the imported {kind} loops "
                    "were left unattached to a cable; their cable_uuid is kept and written out "
                    "again.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    layer=layer.name(), kind=canonical))
                for _feature, identity, cable_uuid in referenced:
                    self._keep_extra(passthrough, identity, {fm.CABLE_REFERENCE_FIELD: cable_uuid}, result)
                continue
            changes = {}
            unresolved = 0
            # FiberQ's column only: one of the user's own is left as it is.
            from .cable_links import link_fields
            own = link_fields(layer).uuid
            cable_uuid_idx = layer.fields().indexFromName(own) if own else -1
            cables = None
            for feature, identity, cable_uuid in referenced:
                # Only a feature this import added. One already in the project is
                # as the project has it: a loop the user detached stays detached,
                # and one an earlier import could not attach keeps its kept
                # reference, which the next bundle writes out again.
                if identity not in self._added:
                    continue
                if cable_uuid in self._ambiguous:
                    if cable_uuid_idx >= 0:
                        self._held_back += 1
                        changes[feature.id()] = {cable_uuid_idx: cable_uuid}
                    else:
                        self._held_back_kept += 1
                        self._keep_extra(passthrough, identity, {fm.CABLE_REFERENCE_FIELD: cable_uuid}, result)
                    continue
                target = uuid_index.get(cable_uuid)
                if target is None:
                    unresolved += 1
                    self._keep_extra(passthrough, identity, {fm.CABLE_REFERENCE_FIELD: cable_uuid}, result)
                    continue
                changes[feature.id()] = {layer_idx: target[0], fid_idx: target[1]}
                if cable_uuid_idx >= 0:
                    if cables is None:
                        from .cable_links import CableIndex
                        cables = CableIndex(self.project)
                    if cables.storable(cable_uuid, target[0], target[1], layer):
                        changes[feature.id()][cable_uuid_idx] = cable_uuid
            if changes:
                layer.dataProvider().changeAttributeValues(changes)
            if unresolved:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{count} {layer} reference(s) name a cable that is not in this project; they "
                    "were left empty rather than pointed at another cable, and are kept and "
                    "written out again.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    count=unresolved, layer=canonical))

    def _note_cable_reference(self, feature, canonical):
        """Record a slack loop's or fibre break's ``cable_uuid`` by its identity."""
        identity = self._text(feature, FIBERQ_UUID_FIELD)
        index = feature.fields().lookupField(fm.CABLE_REFERENCE_FIELD)
        if index < 0:
            # Counted once the import knows whether it added the row.
            self._detached.setdefault(canonical, []).append(identity)
            return
        value = feature.attribute(index)
        if identity and not self._blank(value):
            self._cable_refs[identity] = str(value).strip()

    def _keep_extra(self, passthrough, identity, values, result):
        """Add ``values`` to what the store keeps for one feature's extra attributes.

        Into the row the store will keep: when one uuid is there twice -- the
        earlier import's row and this one's, for a feature added again -- saving
        keeps the last, and the first is the one this used to update, so a kept
        cable reference was lost. Found through an index built once per import,
        not a scan of the whole store per call, which was quadratic.
        """
        if self._extras_rows is None:
            self._extras_rows = {row.get("uuid"): row for row in passthrough
                                 if row.get("kind") == ic.EXTENSION_KIND_ATTRIBUTES}
        uuid = ic.stable_uuid("extras", identity)
        row = self._extras_rows.get(uuid)
        if row is not None:
            payload = ic.json_object(row.get("payload_json") or "{}") or {}
            payload.update(values)
            row["payload_json"] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            return
        row = {
            "uuid": uuid,
            "owner_uuid": identity,
            "kind": ic.EXTENSION_KIND_ATTRIBUTES,
            "namespace": ic.EXTENSION_NAMESPACE,
            "payload_json": json.dumps(values, ensure_ascii=False, sort_keys=True),
            "produced_by": self._producer(result),
        }
        passthrough.append(row)
        self._extras_rows[uuid] = row

    @staticmethod
    def _blank(value):
        if value is None:
            return True
        if hasattr(value, "isNull") and value.isNull():
            return True
        return str(value).strip() == ""

    def _restore_relations(self, gpkg_path, uuid_index, result):
        """Add the bundle's relations to the project's.

        This used to write the bundle's relations over the project's entry, so
        an import replaced every relation the user had, and it dropped what it
        could not use: each relation's uuid and category, every member's role
        and order, and a member the project cannot draw. Now a relation the
        project already has -- by its identity (``interchange.relation_identity``),
        or, for a relation with none of its own, by the same name and the same
        members -- is left as the project has it (a warning counts those that
        differ), and a new one is appended with its uuid as its id, its
        category, its members' roles and order, the members kept by uuid, and
        any column a later 1.x version added.

        From 1.8.0 a member the project draws also keeps its cable's FiberQ ID,
        ``member_uuid``, where no other cable holds it
        (:func:`fiberq.core.link_entries.storable_uuids`).
        """
        bundle_relations = self._table_rows(gpkg_path, "fq_relation")
        members = {}
        for row in self._table_rows(gpkg_path, "fq_relation_member"):
            folded = {str(k).lower(): v for k, v in row.items()}
            members.setdefault(str(folded.get("relation_uuid")), []).append(row)
        # A member naming no relation of the bundle -- or a relation with no
        # uuid, which cannot be named -- belongs to nothing it could join. It
        # was left out without a word.
        named = {str({str(k).lower(): v for k, v in row.items()}.get("uuid") or "").strip()
                 for row in bundle_relations} - {""}
        stray = sum(len(rows) for key, rows in members.items() if key not in named)
        if stray:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} relation member row(s) name no relation in the bundle, so they were "
                "not imported.")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src, count=stray))
        if not bundle_relations:
            return

        data = read_json_entry(
            "StuboviPlugin", "Relacije/relations_v1", {"relations": []},
            QCoreApplication.translate('FiberQStore', "Optical relations"),
            expect="relations", project=self.project)
        relations = [r for r in data.get("relations") or [] if isinstance(r, dict)]
        located = {value: key for key, value in uuid_index.items()}
        project_key = self.project.fileName() or self.project.title() or ""

        def member_uuids(relation):
            found = {link_entries.member_uuid(c) or located.get((c.get("layer_id"), _integer(c.get("fid"))))
                     for c in relation.get("cables") or [] if isinstance(c, dict)}
            found |= {k.get("member_uuid") for k in relation.get("kept_members") or []
                      if isinstance(k, dict)}
            return {m for m in found if m}

        by_identity = {}
        for relation in relations:
            by_identity.setdefault(ic.relation_identity(relation, project_key), relation)
        # Built once: matching each bundle relation against every project
        # relation, members and all, was quadratic (2,000 took 10 s on 3.22).
        unidentified = _unidentified(relations)

        differing = kept = 0
        ambiguous = self._ambiguous
        drawn = []
        for row in bundle_relations:
            folded = {str(k).lower(): v for k, v in row.items()}
            # A relation with no uuid gets one derived from what it is, not a new
            # random one: re-importing its bundle added it again each time.
            relation_uuid = str(folded.get("uuid") or "").strip() or ic.stable_uuid(
                "relation", "unidentified", folded.get("name") or "", folded.get("category") or "")
            incoming = sorted(members.get(relation_uuid, []),
                              key=lambda m: _integer({str(k).lower(): v for k, v in m.items()}
                                                     .get("order_index")) or 0)
            wanted = {str({str(k).lower(): v for k, v in m.items()}.get("member_uuid"))
                      for m in incoming}
            match = by_identity.get(relation_uuid)
            if match is None:
                # A relation with no identity of its own (a 1.5.0 import's integer
                # id) saved somewhere else since: by name when only one has it,
                # else by name and members -- its members may have changed since.
                named = unidentified.get(folded.get("name") or "", [])
                if len(named) == 1:
                    match = named[0]
                elif wanted:
                    match = next((r for r in named if member_uuids(r) == wanted), None)
            if match is not None:
                if not match.get("uuid") and not ic.is_uuid(match.get("id")):
                    match["uuid"] = relation_uuid
                    for group in unidentified.values():
                        if match in group:
                            group.remove(match)
                by_identity[relation_uuid] = match
                # A partial export of the same project lists fewer members; only
                # one the project's relation lacks is a difference worth saying.
                if not wanted <= member_uuids(match):
                    differing += 1
                continue

            relation = {"id": relation_uuid, "uuid": relation_uuid,
                        "name": folded.get("name"), "category": folded.get("category"),
                        "cables": [], "kept_members": []}
            extra = {k: v for k, v in row.items() if str(k).lower() not in _RELATION_COLUMNS}
            if extra:
                relation["extra"] = extra
            for member in incoming:
                fields = {str(k).lower(): v for k, v in member.items()}
                entry = {"order_index": _integer(fields.get("order_index")),
                         "role": fields.get("role")}
                extra = {k: v for k, v in member.items() if str(k).lower() not in _MEMBER_COLUMNS}
                if extra:
                    entry["extra"] = extra
                member_uuid = str(fields.get("member_uuid"))
                target = None if member_uuid in ambiguous else uuid_index.get(member_uuid)
                if target is None:
                    entry["member_uuid"] = member_uuid
                    relation["kept_members"].append(entry)
                    if member_uuid not in ambiguous:
                        kept += 1    # one this import added twice: read() says so
                else:
                    entry.update({"layer_id": target[0], "fid": target[1]})
                    relation["cables"].append(entry)
                    drawn.append((entry, member_uuid))
            if not relation["kept_members"]:
                del relation["kept_members"]
            relations.append(relation)
            by_identity[relation_uuid] = relation

        storable = link_entries.storable_uuids(
            self.project, [(value, entry["layer_id"], entry["fid"]) for entry, value in drawn])
        for entry, value in drawn:
            if (value, entry["layer_id"], entry["fid"]) in storable:
                entry[link_entries.MEMBER_UUID] = value
        data["relations"] = relations
        self.project.writeEntry(
            "StuboviPlugin", "Relacije/relations_v1", json.dumps(data, ensure_ascii=False))
        link_entries.entries_changed(self.project)
        result.relations = len(bundle_relations)
        if differing:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} relation(s) already in this project were left as they are; the "
                "bundle's version of them has other members.")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src, count=differing))
        if kept:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} relation member(s) name a feature FiberQ does not draw; they are kept "
                "and written out again with the next bundle.")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src, count=kept))

    def _restore_path_stops(self, gpkg_path, uuid_index, result, passthrough):
        """Add the bundle's pass-through elements to the project's, as the dialog stores them.

        Three things went wrong here before FiberQ 1.6.0:
        - the entry was written as a list per cable, a shape the pass-through
          dialog could not open, and over the project's own entry, so an import
          replaced every cable's elements with the bundle's;
        - ``is_latent`` was not read, so a stop the cable terminates at came
          back as one it passes through;
        - a stop that did not resolve was dropped, even when the bundle
          carried its element as a type FiberQ keeps but does not draw.

        Now a cable the project already records keeps its own elements (a
        warning counts the cables where the bundle's differ), and a new one gets
        the bundle's, in order, each with its mark and any column a later 1.x
        version added. A stop on an element FiberQ does not draw is kept by its
        uuid; a stop whose cable is not in the project is kept as the row it
        was. Both go out again on export.

        From 1.8.0 a new record also keeps its cable's FiberQ ID,
        ``cable_uuid``, and an element the project draws its own,
        ``element_uuid``, where no other feature holds it
        (:func:`fiberq.core.link_entries.storable_uuids`); the project's record
        of a cable is found by that ID first, then under its key.
        """
        _name, columns = self._table_info(gpkg_path, "fq_path_stop")
        rows = self._table_rows(gpkg_path, "fq_path_stop")
        if not rows:
            return
        incoming, orphans, by_uuid = {}, [], {}
        owners, drawn = {}, []
        ambiguous = self._ambiguous
        held_back = []
        for row in rows:
            folded = {str(k).lower(): v for k, v in row.items()}
            if str(folded.get("cable_uuid")) in ambiguous:
                held_back.append(row)    # kept as a row, like an orphan; read() says why
                continue
            cable = uuid_index.get(str(folded.get("cable_uuid")))
            if cable is None:
                orphans.append(row)
                continue
            entry = {"latent": _flag(folded.get("is_latent")),
                     "order_index": _integer(folded.get("order_index"))}
            extra = {k: v for k, v in row.items() if str(k).lower() not in _PATH_STOP_COLUMNS}
            if extra:
                entry["extra"] = extra
            element_uuid = str(folded.get("element_uuid"))
            element = None if element_uuid in ambiguous else uuid_index.get(element_uuid)
            key = f"{cable[0]}:{cable[1]}"
            owners[key] = (str(folded.get("cable_uuid")), cable[0], cable[1])
            if element is None:
                entry["element_uuid"] = element_uuid
                if element_uuid not in ambiguous:
                    by_uuid[key] = by_uuid.get(key, 0) + 1
            else:
                entry.update({"layer_id": element[0], "fid": element[1], "naziv": ""})
                drawn.append((entry, element_uuid))
            incoming.setdefault(key, []).append(entry)
            result.path_stops += 1
        for elements in incoming.values():
            elements.sort(key=lambda e: (e["order_index"] is None, e["order_index"] or 0))
        newly_kept = 0
        if orphans:
            newly_kept = self._keep_rows(passthrough, "fq_path_stop", columns, orphans, result)
        if held_back:
            self._keep_rows(passthrough, "fq_path_stop", columns, held_back, result)

        data = read_json_entry(
            *LATENT_ENTRY, {"cables": {}},
            QCoreApplication.translate('FiberQStore', "Pass-through elements"),
            expect="cables", project=self.project)
        cables = data.get("cables") if isinstance(data.get("cables"), dict) else {}
        # A record set aside because its cable was gone is that cable's too (core/link_entries.py).
        existing = link_entries.latent_elements(data)
        claimed = link_entries.latent_keys_by_uuid(data)
        storable = link_entries.storable_uuids(self.project, list(owners.values()))
        storable |= link_entries.storable_uuids(
            self.project, [(value, entry["layer_id"], entry["fid"]) for entry, value in drawn], kind="element")
        for entry, value in drawn:
            if (value, entry["layer_id"], entry["fid"]) in storable:
                entry[link_entries.ELEMENT_UUID] = value
        differing = kept_by_uuid = 0
        for key, elements in incoming.items():
            # The cable's record: the one keeping its FiberQ ID, else the one
            # under its key, which an import never writes over.
            found = link_entries.latent_record_key(data, owners[key][1], owners[key][2], owners[key][0], claimed)
            if not existing.get(found):
                found = key
            if existing.get(found):
                if not _agrees(existing[found], elements):
                    differing += 1
                continue
            cables[key] = {"elements": elements}
            if owners[key] in storable:
                cables[key][link_entries.RECORD_UUID] = owners[key][0]
            kept_by_uuid += by_uuid.get(key, 0)
        data["cables"] = cables
        self.project.writeEntry(*LATENT_ENTRY, json.dumps(data, ensure_ascii=False))
        link_entries.entries_changed(self.project)

        if differing:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} cable(s) already had pass-through elements in this project; the "
                "bundle's for them were not used.")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src, count=differing))
        # What this import newly kept: re-importing the project's own bundle
        # said it all again.
        if kept_by_uuid or newly_kept:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange',
                "{count} path stop(s) name a cable or element FiberQ does not draw; they are "
                "kept and written out again with the next bundle.")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src,
                count=kept_by_uuid + newly_kept))

    def _keep_unmodelled_sidecar(self, gpkg_path, passthrough, result):
        """Keep the side-car tables this plugin has no model for, verbatim.

        Fibre splices, trays and duct occupancy are exactly the data the format
        exists to carry and the plugin does not yet hold. Kept whole and written
        back into the real table on export, so it is still relational when it
        reaches a tool that does model it.

        A table that cannot be read -- SQLite refusing something in another
        tool's file -- costs that table and a warning; it used to raise out of
        the import after the features were added and before the store was
        saved, which lost everything the import had kept.
        """
        tables = [t for t in ic.SIDECAR_TABLES
                  if t not in ic.MODELLED_SIDECAR_TABLES and t != "fq_extension"]
        try:
            # A table a later 1.x version of the format adds: rule 4 says a 1.0
            # reader carries it, and it used to be left behind unread.
            tables += self._unknown_sidecar_tables(gpkg_path, result)
        except (sqlite3.Error, sqlite3.Warning) as e:
            src = QT_TRANSLATE_NOOP(
                'FiberQInterchange', "The bundle's own tables could not be listed: {details}")
            result.warnings.append(safe_format(
                QCoreApplication.translate('FiberQInterchange', src), src, details=e))
        for table in tables:
            try:
                _name, columns = self._table_info(gpkg_path, table)
                rows = self._table_rows(gpkg_path, table)
            except (sqlite3.Error, sqlite3.Warning) as e:
                self._unreadable_table(result, table, e)
                continue
            if not rows:
                continue
            self._keep_rows(passthrough, table, columns, rows, result)
            result.sidecar_kept[table] = len(rows)

        # Whatever the bundle itself was already carrying for other tools --
        # every column, including one a later version adds to fq_extension.
        try:
            extensions = self._table_rows(gpkg_path, "fq_extension")
        except (sqlite3.Error, sqlite3.Warning) as e:
            self._unreadable_table(result, "fq_extension", e)
            extensions = []
        for row in extensions:
            passthrough.append(dict(row))

    @staticmethod
    def _unreadable_table(result, table, error):
        src = QT_TRANSLATE_NOOP(
            'FiberQInterchange',
            "The bundle's table {table} could not be read, so it is not kept: {details}")
        result.warnings.append(safe_format(
            QCoreApplication.translate('FiberQInterchange', src), src,
            table=table, details=error))

    @staticmethod
    def _unknown_sidecar_tables(gpkg_path, result):
        """The bundle's ``fq_*`` attribute tables this format version does not define.

        Not every ``fq_*`` table is one: a FEATURE table so named is imported as
        features (if registered as such), and a virtual table -- full-text
        search, an R*Tree -- or one of the shadow tables SQLite keeps for it is
        machinery, not data. A name that cannot be quoted back into SQL safely
        is reported, not carried.
        """
        found = []
        with closing(sqlite3.connect(gpkg_path)) as conn:
            registered = {str(name).lower(): kind for name, kind in conn.execute(
                "SELECT table_name, data_type FROM gpkg_contents")}
            try:
                geometry = {str(r[0]).lower() for r in conn.execute(
                    "SELECT table_name FROM gpkg_geometry_columns")}
            except sqlite3.Error:
                geometry = set()
            # A virtual table is visible by its CREATE statement, and its shadow
            # tables by its name as their prefix, on any SQLite. table_list says
            # it outright from 3.37; before that an unknown PRAGMA is not an
            # error but an empty answer, so the statement is always read too.
            virtual = set()
            for name, sql in conn.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='table'"):
                if (sql or "").upper().startswith("CREATE VIRTUAL"):
                    virtual.add(str(name).lower())
            if sqlite3.sqlite_version_info >= (3, 37, 0):
                for row in conn.execute("PRAGMA table_list"):
                    if row[2] in ("virtual", "shadow"):
                        virtual.add(str(row[1]).lower())
            for (name,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND lower(name) LIKE 'fq\\_%' ESCAPE '\\' ORDER BY name"):
                folded = str(name).lower()
                if folded in ic.SIDECAR_TABLES or folded in geometry:
                    continue
                if folded in virtual or any(folded.startswith(v + "_") for v in virtual):
                    continue
                if registered.get(folded, "attributes") != "attributes":
                    continue
                if not _UNKNOWN_SIDECAR_NAME.fullmatch(str(name)):
                    src = QT_TRANSLATE_NOOP(
                        'FiberQInterchange',
                        "The bundle's table '{table}' has a name FiberQ cannot carry safely, so "
                        "it is not in the next bundle.")
                    result.warnings.append(safe_format(
                        QCoreApplication.translate('FiberQInterchange', src), src, table=name))
                    continue
                found.append(str(name))
        return found

    def _keep_rows(self, passthrough, table, columns, rows, result):
        """Add one table's rows to what the store keeps for it.

        One store row per table, whose uuid is derived from the table's name,
        so a second import used to *replace* the first one's rows: importing a
        second bundle dropped the fibre splices the first had brought, and
        nothing said so. The rows are now added together, keyed by the table's
        primary key (``interchange.merge_kept_rows``).
        """
        uuid = ic.stable_uuid("sidecar", table)
        keys = [name for name, _type, position in sorted(columns, key=lambda c: c[2]) if position]
        for kept in passthrough:
            if kept.get("uuid") != uuid:
                continue
            try:
                before = json.loads(kept.get("payload_json") or "{}")
            except ValueError as e:
                logger.warning(f"Kept rows of {table} are not readable JSON and are replaced: {e}")
                before = {}
            merged, added, differing = ic.merge_kept_rows_counted(before.get("rows"), rows, keys)
            payload = {
                "table": table,
                "columns": _united_columns(before.get("columns"), columns),
                "rows": merged,
            }
            kept["payload_json"] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            kept["produced_by"] = self._producer(result)
            if differing:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "{count} row(s) of {table} in this bundle have the key of a row an earlier "
                    "import kept, with other values; the earlier row is kept.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    count=differing, table=table))
            return added
        passthrough.append({
            "uuid": uuid,
            "owner_uuid": None,
            "kind": ic.EXTENSION_KIND_SIDECAR,
            "namespace": ic.EXTENSION_NAMESPACE,
            "payload_json": json.dumps(
                {"table": table, "columns": [list(c) for c in columns], "rows": rows},
                ensure_ascii=False, sort_keys=True),
            "produced_by": self._producer(result),
        })
        return len(rows)

    def _keep_foreign_metadata(self, metadata, passthrough, result):
        """Keep the metadata keys another tool wrote, so the next bundle has them.

        Merging them back into the same file is spec section 7. Carrying them
        into a *different* file -- which is what a round trip through this plugin
        produces -- needs somewhere to hold them in between, and the project is
        the only place there is.

        The colour standard and catalogue are kept the same way, in a row of
        their own. They are keys the format owns, not another tool's, but they
        say what the bundle's fibre colours are, and the next bundle carries
        them while the project has no colour catalogue of its own. They were
        dropped, and that bundle said TIA-598-C. Unclaimed (WP3 code, found in
        the v1.6.0 review).
        """
        colour = {key: metadata[key] for key in ic.COLOUR_METADATA_KEYS if metadata.get(key)}
        # TIA-598-C with no catalogue is what every writer says when it has
        # nothing else to say -- FiberQ's own default. It must not erase the
        # pair an earlier import brought: that one says something.
        if colour and colour != {"color_standard": ic.DEFAULT_COLOR_STANDARD}:
            row_uuid = ic.stable_uuid("metadata", "colour")
            earlier = next((row for row in passthrough if row.get("uuid") == row_uuid), None)
            before = ic.json_object(earlier.get("payload_json")) if earlier else None
            if before and before != colour:
                src = QT_TRANSLATE_NOOP(
                    'FiberQInterchange',
                    "This bundle's colour standard, {new}, replaces {old}, which an earlier "
                    "import brought; the next bundle says {new}.")
                result.warnings.append(safe_format(
                    QCoreApplication.translate('FiberQInterchange', src), src,
                    new=colour.get("color_standard", "?"), old=before.get("color_standard", "?")))
            passthrough.append({
                "uuid": row_uuid,
                "owner_uuid": None,
                "kind": ic.EXTENSION_KIND_METADATA,
                "namespace": ic.EXTENSION_NAMESPACE,
                "payload_json": json.dumps(colour, ensure_ascii=False, sort_keys=True),
                "produced_by": self._producer(result),
            })
        foreign = ic.foreign_keys(metadata)
        if not foreign:
            return
        passthrough.append({
            "uuid": ic.stable_uuid("metadata", *sorted(foreign)),
            "owner_uuid": None,
            "kind": ic.EXTENSION_KIND_METADATA,
            "namespace": ic.EXTENSION_NAMESPACE,
            "payload_json": json.dumps(foreign, ensure_ascii=False, sort_keys=True),
            "produced_by": self._producer(result),
        })
        result.foreign_metadata = dict(foreign)

    # -- passthrough store -------------------------------------------------

    def _load_passthrough(self):
        raw = self.project.readEntry(*ic.PASSTHROUGH_ENTRY, "")[0]
        if not raw:
            return []
        try:
            stored = json.loads(raw)
        except ValueError as e:
            logger.debug(f"Passthrough store is not valid JSON, starting fresh: {e}")
            return []
        return stored if isinstance(stored, list) else []

    def _save_passthrough(self, rows):
        """Write the store back, de-duplicated by uuid, and return its size.

        Importing the same bundle twice must not make the store grow. The row
        uuids are derived deterministically from what they describe, so the
        second import overwrites the first rather than stacking beside it.
        """
        seen = {}
        for row in rows:
            seen[row.get("uuid") or repr(sorted(row.items()))] = row
        self.project.writeEntry(
            *ic.PASSTHROUGH_ENTRY,
            json.dumps(list(seen.values()), ensure_ascii=False))
        return len(seen)

    # -- small helpers -----------------------------------------------------

    @staticmethod
    def _producer(result):
        return result.metadata.get("produced_by") or "unknown"

    def _index_project(self, uuid_index):
        """Add every identity the project holds, in any layer, to the index.

        A relation member, a path stop or a cable reference may name a feature
        that is in the project but in no table of this bundle -- a closure the
        project has, on a cable the bundle brings. The index covered only the
        layers this import wrote into, so such references were dropped.
        """
        for layer in self.project.mapLayers().values():
            if isinstance(layer, QgsVectorLayer) and layer.isValid():
                for identity, fid in self._existing_identities(layer).items():
                    uuid_index.setdefault(identity, (layer.id(), fid))

    @staticmethod
    def _existing_identities(layer):
        """``fiberq_uuid -> fid`` for what this layer already holds.

        The fids matter as much as the identities. A feature that is already in
        the project is still a legitimate target for a relation, a path stop or
        a cable reference carried by the bundle being imported, and the restores
        below can only reach it through this index.
        """
        index = layer.fields().indexFromName(FIBERQ_UUID_FIELD)
        if index < 0:
            return {}
        found = {}
        request = QgsFeatureRequest().setFlags(
            QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([index])
        for feature in layer.getFeatures(request):
            value = feature.attribute(index)
            # A NULL is no identity; on QGIS 3 str() of one is the text "NULL".
            if not _is_null(value) and str(value).strip():
                found[str(value).strip()] = int(feature.id())
        return found

    @staticmethod
    def _text(feature, name):
        if feature.fields().indexFromName(name) < 0:
            return ""
        value = feature.attribute(name)
        if value is None:
            return ""
        if hasattr(value, "isNull") and value.isNull():
            return ""
        return str(value).strip()

    @staticmethod
    def _add_features(layer, features):
        outcome = layer.dataProvider().addFeatures(features)
        if isinstance(outcome, tuple):
            ok, added = outcome
            return ok, added
        return outcome, features


def read_bundle(gpkg_path, project=None):
    """Convenience wrapper: import a bundle and return its :class:`ImportResult`."""
    return InterchangeBundleReader(project=project).read(gpkg_path)


__all__ = ["ImportResult", "InterchangeBundleReader", "read_bundle"]
