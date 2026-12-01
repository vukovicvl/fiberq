"""
FiberQ - Feature identity: the fiberq_uuid of every FiberQ feature

Every feature of a FiberQ layer carries a ``fiberq_uuid``: a stable identity that
stays with the feature through edits, saves, exports and imports, so that a
record that names a feature by it still finds that feature later. This module
adds the column, fills a blank value on demand (``set_feature_uuid``), and
backfills the features that have none when a project opens
(``migrate_project_uuids``).

It also keeps the registry of the identities FiberQ vouches for. A uuid made
with :func:`generate_uuid` is recorded as FiberQ's own, and so is one that
FiberQ is moving to another feature (:func:`trust_once`: Change element type,
FiberQ Undo putting a feature back). When the layer is saved,
:mod:`fiberq.core.identity_sync` keeps such a value on the feature that carries
it without looking anywhere else, and consumes the trust. Any other new value
is checked against the rest of the project first, so a feature copied, pasted
or split with QGIS's own tools gets an identity of its own. The registry is
capped (the oldest values go first) and empties when the plugin reloads; a
value that is no longer in it only costs a look at the project.

An add that can wait in an open edit session for a later save binds its value
to the feature that carries it (:func:`bind_carrier`, right after the add): a
QGIS copy of that feature made meanwhile carries the value too, and only the
carrier is vouched for. A move of a feature that was itself an unsaved copy is
vouched for with a check (``trust_once(..., check=True)``): the save still
looks for the feature the value was copied from, and the move names no
original. A move stands only while the features it deleted stay deleted
(:func:`deleted_sources`, which the sweep keeps past the save of the copy the
move adds): a feature whose delete the user takes back, with QGIS's Undo or a
roll-back, is the feature brought back. The save that finds it never gives it a
new identity, also when a saved feature holds the value too, the moved copy
among them (validation rule B4 then reports the pair), and ranks it ahead of
any other new feature that holds the value; the save that decides on it, or on
the feature the value is bound to, ends the trust
(:mod:`fiberq.core.identity_sync`).

``is_blank`` is the one test of "this feature has no identity": None, NULL, a
text that is empty once stripped, and QGIS's unset value (3.28+).

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import uuid
from collections import OrderedDict

from qgis.core import (
    QgsProject, QgsVectorLayer, QgsMessageLog,
    Qgis
)
from .compat import FieldType, new_field

from .errors import OperationErrors, add_columns
from .logger import get_logger

try:
    # QGIS 3.28 and later: what a field's split or duplicate policy "Unset
    # field" leaves in a new part's attribute until the commit stores NULL.
    from qgis.core import QgsUnsetAttributeValue
except ImportError:
    QgsUnsetAttributeValue = None

logger = get_logger(__name__)

# Field name constant — used everywhere
FIBERQ_UUID_FIELD = "fiberq_uuid"
# Canonical display alias for the identity field. Applied consistently on every
# FiberQ layer via ensure_uuid_field so the attribute table never shows the raw
# column name on some layers and the alias on others.
FIBERQ_UUID_ALIAS = "FiberQ UUID"

# FiberQ layer recognition — the single source of truth shared by the uuid
# backfill (which layers to touch) and the WP1b migration runner's
# "is this a FiberQ project?" guard (project_has_fiberq_layers). Names cover the
# English and Serbian-legacy variants; the field signatures also catch renamed or
# custom layers that carry characteristic FiberQ fields.
FIBERQ_LAYER_NAMES = frozenset({
    # Point layers
    "Poles", "Stubovi",
    "Manholes", "OKNA",
    "ODF", "TB", "Patch panel", "Patch Panel",
    "OTB", "Indoor OTB", "Outdoor OTB", "Pole OTB",
    "TO", "Indoor TO", "Outdoor TO", "Pole TO", "Joint Closure TO",
    "Joint Closures", "Nastavci",
    "Optical slacks", "Opticke_rezerve", "Optical slack",
    "Fiber break", "Prekid vlakna",
    # Line layers
    "Route", "Trasa",
    "Aerial cables", "Kablovi_vazdusni",
    "Underground cables", "Kablovi_podzemni",
    "PE pipes", "PE cevi",
    "Transition pipes", "Prelazne cevi",
    # Polygon layers
    "Objects", "Objekti",
    "Service Area", "Service area", "Rejon",
})

FIBERQ_FIELD_SIGNATURES = frozenset({
    "naziv", "broj_okna", "tip_trase", "tip_kabla",
    "cable_layer_id", "broj_cevcica", "kapacitet",
    "fibers_per_tube", "total_fibers", "color_standard",
})


def layer_is_fiberq(layer) -> bool:
    """True if ``layer`` is a FiberQ-managed vector layer.

    Recognised by its (English or Serbian-legacy) name or by carrying
    characteristic FiberQ fields -- the same test the uuid backfill uses to
    decide which layers to touch. Non-vector layers are never FiberQ.
    """
    if not isinstance(layer, QgsVectorLayer):
        return False
    try:
        if layer.name() in FIBERQ_LAYER_NAMES:
            return True
        field_names = {f.name() for f in layer.fields()}
        return bool(field_names & FIBERQ_FIELD_SIGNATURES)
    except Exception:
        return False


def project_has_fiberq_layers(project=None) -> bool:
    """True if ``project`` contains at least one FiberQ-managed layer.

    The WP1b migration runner uses this to avoid stamping / announcing on a blank
    or non-FiberQ project: an unmarked project with no FiberQ layers is left
    completely untouched (no marker written, no dirty flag, no message).
    """
    project = project if project is not None else QgsProject.instance()
    try:
        return any(layer_is_fiberq(lyr) for lyr in project.mapLayers().values())
    except Exception:
        return False


def _log(msg):
    """Log to both FiberQ logger and QGIS Message Log panel."""
    try:
        logger.debug(msg)
    except Exception:
        # best-effort logging; nothing to fall back to
        pass  # nosec B110
    try:
        QgsMessageLog.logMessage(msg, "FiberQ UUID", Qgis.MessageLevel.Info)
    except Exception:
        # best-effort logging; nothing to fall back to
        pass  # nosec B110


def is_blank(value) -> bool:
    """True when ``value`` is no identity: None, NULL, an empty text, or QGIS's unset value.

    NULL comes back as None on QGIS 4 and as a NULL QVariant on QGIS 3. A text
    counts as empty once stripped. QGIS's unset value (``QgsUnsetAttributeValue``,
    3.28+) is what a field's split or duplicate policy "Unset field" leaves in a
    new part until the commit stores NULL; its text is "<QgsUnsetAttributeValue>",
    which a test of the text alone took for an identity.
    """
    if value is None:
        return True
    if QgsUnsetAttributeValue is not None and isinstance(value, QgsUnsetAttributeValue):
        return True
    if hasattr(value, "isNull") and value.isNull():
        return True
    return str(value).strip() == ""


#: The most identities the registry holds; past it, the oldest go first. A value
#: that dropped out only costs its feature one look at the project when it is
#: saved.
TRUSTED_CAP = 50000


class _Trust:
    """What the registry knows about one value FiberQ vouches for."""

    __slots__ = ("moving_from", "carrier", "check", "source_goes", "origins")

    def __init__(self, moving_from=None, check=False, origins=()):
        #: The feature a FiberQ move takes the value from, as (layer id, fid), or None.
        self.moving_from = moving_from
        #: The feature that carries the value, as (layer id, fid), once its add has bound it; None before.
        self.carrier = None
        #: True when the save must still look for the feature the value was copied from.
        self.check = check
        #: True when the move deletes ``moving_from`` before the carrier's save (see bind_carrier).
        self.source_goes = False
        #: The sources of the earlier moves of the value, each deleted by its move, as (layer id, fid).
        self.origins = origins


#: value -> its :class:`_Trust`. Insertion-ordered, so the oldest entry is the
#: first one dropped, with its move, its carrier, its check and its sources.
_trusted = OrderedDict()

#: Two indexes of the registry, so that a save skips the lookups per value it
#: has no use for: the values with a deleted source (:func:`deleted_sources`),
#: and, by layer id, how many values are bound to a feature of that layer
#: (:func:`bind_carrier`). The functions below are the only ones that change the
#: registry, and each keeps them.
_sourced = set()
_bound = {}


def _index(key, trust) -> None:
    """Enter ``trust``, the registry's entry for ``key``, in the indexes."""
    if trust.origins or (trust.source_goes and trust.moving_from is not None):
        _sourced.add(key)
    if trust.carrier is not None:
        _bound[trust.carrier[0]] = _bound.get(trust.carrier[0], 0) + 1


def _unindex(key, trust) -> None:
    """Take ``trust``, the registry's entry for ``key``, out of the indexes."""
    _sourced.discard(key)
    if trust.carrier is not None:
        left = _bound.get(trust.carrier[0], 0) - 1
        if left > 0:
            _bound[trust.carrier[0]] = left
        else:
            _bound.pop(trust.carrier[0], None)


def _drop(key):
    """Take ``key`` out of the registry and its indexes: its trust, or None."""
    trust = _trusted.pop(key, None)
    if trust is not None:
        _unindex(key, trust)
    return trust


def _trust(value, moving_from, check=False, origins=()) -> None:
    _drop(value)
    trust = _trusted[value] = _Trust(moving_from, check, origins)
    _index(value, trust)
    while len(_trusted) > TRUSTED_CAP:
        _drop(next(iter(_trusted)))


def generate_uuid() -> str:
    """A new UUID4 string for a feature FiberQ makes, recorded as one FiberQ vouches for."""
    value = str(uuid.uuid4())
    _trust(value, None)
    return value


def fresh_uuid() -> str:
    """A new UUID4 string, not recorded: for the backfill and the identities given at a save."""
    return str(uuid.uuid4())


def trust_once(value, moving_from=None, check=False) -> None:
    """Vouch for ``value`` until the next save of the feature FiberQ is about to add with it.

    For FiberQ's moves, which add a feature with an identity that already
    exists: Change element type, FiberQ Undo putting a feature back. Called
    immediately before the add, or the commit, that carries the copy.
    ``moving_from`` is the feature the move takes the value from, as
    ``(layer id, fid)``: that one feature is not counted as another holder of
    it, so a source still waiting in an edit session does not take the identity
    back. The exemption goes with the trust. ``check`` is True when that source
    is itself a new feature FiberQ does not vouch for -- a QGIS paste still
    waiting in its session -- so the value is a copied one: the save then looks
    for its other holders, the source excepted, before it keeps it. A carrier
    bound before is dropped, since the value is about to move: the add that
    carries it binds the new one. When the source is that carrier -- the copy
    an earlier move added, moved again -- the earlier moves' sources are kept
    (:func:`deleted_sources`): up to the new copy's save, each move stands only
    while they stay deleted. A blank value is ignored.
    """
    if is_blank(value):
        return
    key = str(value)
    source = tuple(moving_from) if moving_from is not None else None
    earlier = _trusted.get(key)
    origins = ()
    if earlier is not None and source is not None and earlier.carrier == source:
        origins = earlier.origins + ((earlier.moving_from,) if earlier.moving_from is not None else ())
    _trust(key, source, bool(check), origins)


def bind_carrier(value, layer_id, fid, source_goes=False) -> None:
    """Bind the trusted ``value`` to the feature that carries it, ``(layer_id, fid)``, right after its add.

    For an add that can wait in an open edit session for a later save: a QGIS
    copy of the feature made meanwhile carries the value too. From then on only
    the carrier is kept with no look at the project, and only the carrier's
    save may use the move's exemption (:mod:`fiberq.core.identity_sync`).
    ``source_goes`` is True for a move whose source is deleted before the
    carrier's save, Change element type into a layer already in edit mode: that
    save checks the source is still deleted. A value FiberQ does not vouch for,
    or no longer does, is left alone, and so is a blank one.
    """
    if is_blank(value):
        return
    key = str(value)
    trust = _trusted.get(key)
    if trust is not None:
        _unindex(key, trust)
        trust.carrier = (str(layer_id), int(fid))
        trust.source_goes = bool(source_goes)
        _index(key, trust)


def bind_carriers(layer, features) -> None:
    """:func:`bind_carrier` for each of ``features`` just added to ``layer``, by the FiberQ ID each carries."""
    index = layer.fields().indexOf(FIBERQ_UUID_FIELD)
    if index < 0:
        return
    for feature in features:
        if index < feature.attributeCount():
            bind_carrier(feature.attribute(index), layer.id(), feature.id())


def is_trusted(value) -> bool:
    """True while FiberQ vouches for ``value``."""
    return not is_blank(value) and str(value) in _trusted


def moving_from(value):
    """The feature a FiberQ move takes ``value`` from, as ``(layer id, fid)``, or None."""
    if is_blank(value):
        return None
    trust = _trusted.get(str(value))
    return trust.moving_from if trust is not None else None


def carrier(value):
    """The feature ``value`` is bound to, as ``(layer id, fid)``, or None: unbound, or not vouched for."""
    if is_blank(value):
        return None
    trust = _trusted.get(str(value))
    return trust.carrier if trust is not None else None


def needs_check(value) -> bool:
    """True when the save must still look for the feature ``value`` was copied from (see :func:`trust_once`)."""
    if is_blank(value):
        return False
    trust = _trusted.get(str(value))
    return trust is not None and trust.check


def deleted_sources(value) -> tuple:
    """The features FiberQ's moves of ``value`` deleted before the carrier's save, as ``(layer id, fid)``.

    The sources of the earlier moves of the value (:func:`trust_once`), and the
    move's own source when :func:`bind_carrier` was told it goes before that
    save. Up to that save the move stands only while each of them is still
    deleted: one that holds the value again had its delete rolled back or
    undone. Empty for a value FiberQ made, or does not vouch for.
    """
    if is_blank(value):
        return ()
    trust = _trusted.get(str(value))
    if trust is None:
        return ()
    if trust.source_goes and trust.moving_from is not None:
        return trust.origins + (trust.moving_from,)
    return trust.origins


def has_deleted_sources() -> bool:
    """True while some value FiberQ vouches for has a deleted source (:func:`deleted_sources`).

    False: no move waits on a feature it deleted, and a save looks up no value's
    sources.
    """
    return bool(_sourced)


def binds_in(layer_id) -> bool:
    """True while some value FiberQ vouches for is bound to a feature of the layer ``layer_id``.

    False: no new feature of that layer is a carrier (:func:`bind_carrier`), and
    its save ranks them with no carrier lookup per feature.
    """
    return str(layer_id) in _bound


def take_trusted(value) -> bool:
    """Consume the trust in ``value`` (its exemption, carrier, check and sources with it). True when it was trusted."""
    if is_blank(value):
        return False
    return _drop(str(value)) is not None


def forget_trusted(values) -> None:
    """Stop vouching for ``values``: one value, or several. Unknown ones are ignored."""
    if isinstance(values, str) or not hasattr(values, "__iter__"):
        values = [values]
    for value in values:
        if not is_blank(value):
            _drop(str(value))


def set_feature_uuid(feature, force_new=False):
    """
    Set fiberq_uuid on a feature if the field exists.

    Args:
        feature: QgsFeature to set UUID on
        force_new: If True, always generate new UUID (e.g. for copy/paste).
                   If False, only set if field is empty/NULL.
    """
    try:
        field_names = [f.name() for f in feature.fields()]
        if FIBERQ_UUID_FIELD not in field_names:
            return

        if force_new:
            feature.setAttribute(FIBERQ_UUID_FIELD, generate_uuid())
        else:
            if is_blank(feature.attribute(FIBERQ_UUID_FIELD)):
                feature.setAttribute(FIBERQ_UUID_FIELD, generate_uuid())
    except Exception as e:
        _log(f"Error in set_feature_uuid: {e}")


class UuidMigrationError(RuntimeError):
    """A FiberQ layer's fiberq_uuid field could not be added or persisted.

    Raised by :func:`migrate_project_uuids` (and :func:`migrate_layer_uuids`) so
    the WP1b migration runner can withhold the schema-version stamp and retry on
    the next project load, instead of marking a project migrated while some layer
    never actually received its identity field on disk (a routine GPKG lock /
    read-only / no-ALTER condition).
    """


def _set_uuid_alias(layer):
    """Apply the canonical 'FiberQ UUID' display alias to the identity column.

    Only writes when the alias actually differs, so re-running on an already
    aliased layer does not needlessly mark the project modified.
    """
    try:
        idx = layer.fields().indexOf(FIBERQ_UUID_FIELD)
        if idx >= 0 and layer.attributeAlias(idx) != FIBERQ_UUID_ALIAS:
            layer.setFieldAlias(idx, FIBERQ_UUID_ALIAS)
    except Exception as e:
        logger.debug(f"could not set fiberq_uuid display alias: {e}")


def ensure_uuid_field(layer):
    """True when ``layer``'s data source has the fiberq_uuid column, which is
    added if it can be.

    The answer is about the data source, not the layer: ``layer.fields()`` also
    lists a column only an edit buffer holds. Until 1.6.0 that counted, and on
    a PostgreSQL table it was the usual outcome. The field had no type name, so
    the provider sent ``ADD COLUMN "fiberq_uuid"`` with nothing after it and
    refused it; a fallback then added the column through an edit session, whose
    commit failed the same way and left the layer in edit mode with the column
    pending -- and the answer was True. Every later save on that layer failed
    with "1 new attribute(s) not added" while the tools said "placed", and the
    project-open migration counted UUIDs it never wrote (measured on 3.22.16,
    3.40.15 and 4.2.3, PostGIS 16, the table's owner). A locked GeoPackage got
    the same pending column, slipped into the user's own session when the layer
    was already in edit mode; a layer set read-only had the column written to
    its file regardless.

    Now the column is added typed (``compat.new_field``) and only through the
    provider (``errors.add_columns``): nothing is started, committed or rolled
    back here, so the user's session is never touched. False when the layer is
    read-only, when its data source does not allow new columns (a database
    login that does not own the table), when the add is refused (a locked file),
    when the data source is a shapefile -- DBF keeps ten characters of a column
    name, so the column arrived as ``fiberq_uui`` and every call added another
    copy -- and when the column is only in an edit buffer; the reason is logged
    at WARNING. A caller carries on without the column -- ``set_feature_uuid``
    does nothing where there is none and the feature is saved without an ID --
    and the project-open migration holds its schema marker back and tries again
    on the next load.
    """
    if not isinstance(layer, QgsVectorLayer):
        return False
    try:
        name = layer.name()
        provider = layer.dataProvider()
        if provider is None:
            logger.warning(f"'{name}' has no data source to add {FIBERQ_UUID_FIELD} to")
            return False
        if layer.fields().indexOf(FIBERQ_UUID_FIELD) < 0:
            # Logged at WARNING, never pushed: most callers are layer look-ups
            # that run on every placement. Project open says it once, through
            # the migration that fails on it (main_plugin._run_schema_migrations).
            log_only = OperationErrors(f"Adding the {FIBERQ_UUID_FIELD} column")
            if not add_columns(layer, [new_field(FIBERQ_UUID_FIELD, FieldType.String)], log_only):
                return False
        if provider.fields().indexOf(FIBERQ_UUID_FIELD) < 0:
            logger.warning(f"'{name}' has {FIBERQ_UUID_FIELD} only in its edit buffer; the column is "
                           f"not in the data source until that buffer is saved")
            return False
    except RuntimeError as exc:
        # A layer whose C++ object is already gone.
        logger.warning(f"could not check the {FIBERQ_UUID_FIELD} column: {exc}")
        return False
    _set_uuid_alias(layer)
    return True


def migrate_layer_uuids(layer):
    """
    Backfill fiberq_uuid for existing features that don't have one.

    Call this on project load to migrate v1.0–v1.2 projects.

    Args:
        layer: QgsVectorLayer to migrate

    Returns:
        int: Number of features that were assigned new UUIDs

    Raises:
        UuidMigrationError: if the backfill could not be committed to the layer
            (e.g. a locked / read-only GeoPackage). The caller must treat this as
            a failed layer so the migration is retried rather than stamped done.
    """
    if not isinstance(layer, QgsVectorLayer):
        return 0

    field_names = [f.name() for f in layer.fields()]
    if FIBERQ_UUID_FIELD not in field_names:
        return 0

    field_idx = layer.fields().indexFromName(FIBERQ_UUID_FIELD)
    if field_idx < 0:
        return 0

    # Scan for features missing a UUID. A scan error is non-fatal (return 0).
    try:
        count = 0
        features_to_update = {}
        for feat in layer.getFeatures():
            if is_blank(feat.attribute(field_idx)):
                # Not recorded as FiberQ's own: nothing adds these features, so
                # no save has a trust to consume for them.
                features_to_update[feat.id()] = fresh_uuid()
                count += 1
    except Exception as e:
        _log(f"Error scanning UUIDs in '{layer.name()}': {e}")
        return 0

    if count == 0:
        return 0

    # Apply + persist. A failure here MUST propagate (not be swallowed): otherwise
    # the runner would stamp the project migrated while the UUIDs never reached
    # disk, and the marker gate would stop it ever retrying.
    #
    # Only into a session of its own, and only counted once saved. A layer
    # already in edit mode -- the user's session, or one a refused save left
    # behind -- used to take the changes into its buffer and have them counted:
    # "Upgraded project schema 0 -> 1.0 (assigned 2 UUIDs across 1 layers)",
    # the project stamped 1.0 and never retried, nothing on disk (v1.6.0 QA,
    # finding Q14, measured on a locked GeoPackage). Its session is left alone
    # now and the layer fails, so the next load tries again.
    if layer.isEditable():
        raise UuidMigrationError(
            f"'{layer.name()}' was already in edit mode, so its features were not given FiberQ IDs")
    if not layer.startEditing():
        raise UuidMigrationError(f"'{layer.name()}' could not be opened for editing")
    try:
        refused = sum(1 for fid, new_uuid in features_to_update.items()
                      if not layer.changeAttributeValue(fid, field_idx, new_uuid))
        if refused:
            layer.rollBack()
            raise UuidMigrationError(
                f"{refused} feature(s) in '{layer.name()}' would not take a FiberQ ID")
        if not layer.commitChanges():
            errors = layer.commitErrors()
            # This session holds nothing but the IDs: the layer was not in edit
            # mode before, so there is no work of the user's to keep.
            layer.rollBack()
            raise UuidMigrationError(
                f"commit failed for '{layer.name()}': {errors}"
            )
    except UuidMigrationError:
        raise
    except Exception as e:
        _log(f"Error persisting UUIDs in '{layer.name()}': {e}")
        try:
            if layer.isEditable():
                layer.rollBack()
        except Exception as rollback_err:
            logger.warning(f"rollback after persist failure raised: {rollback_err}")
        raise UuidMigrationError(f"error persisting UUIDs in '{layer.name()}': {e}")

    _log(f"Migrated {count} features with UUID in layer '{layer.name()}'")
    return count


def migrate_project_uuids(project=None):
    """
    Run UUID migration on all FiberQ-managed layers in a project.

    This should be called once on project load. It:
    1. Identifies all vector layers that are FiberQ-managed
    2. Adds fiberq_uuid field if missing
    3. Backfills UUIDs for features that don't have one

    Args:
        project: the QgsProject to migrate; defaults to the current instance.
                 Explicit projects let the WP1b migration runner (and tests)
                 target a project other than the singleton.

    Returns:
        dict: {layer_name: count_migrated} for layers that were updated
    """
    project = project if project is not None else QgsProject.instance()
    results = {}
    field_added_layers = []
    failed_layers = []

    all_vector_layers = []
    for layer in project.mapLayers().values():
        try:
            if not isinstance(layer, QgsVectorLayer):
                continue

            layer_name = layer.name()
            field_names = {f.name() for f in layer.fields()}
            all_vector_layers.append(layer_name)

            # Match by name OR by FiberQ-characteristic fields -- shared
            # recognition, see layer_is_fiberq / FIBERQ_LAYER_NAMES above.
            if not layer_is_fiberq(layer):
                _log(f"UUID migration: SKIPPING '{layer_name}' (not recognized as FiberQ layer)")
                continue

            _log(f"UUID migration: processing '{layer_name}' (fields: {sorted(field_names)})")

            # Ensure the field exists (idempotent) and stamp the display alias.
            # Run unconditionally so layers that already have the column still get
            # the 'FiberQ UUID' alias applied on load, not only at first creation.
            had_field = FIBERQ_UUID_FIELD in field_names
            added = ensure_uuid_field(layer)
            if not added:
                _log(f"UUID migration: FAILED to add field to '{layer_name}'")
                failed_layers.append(layer_name)
                continue
            if not had_field:
                field_added_layers.append(layer_name)
                _log(f"UUID migration: added field to '{layer_name}'")

            # Backfill missing UUIDs (raises UuidMigrationError if it can't persist)
            count = migrate_layer_uuids(layer)
            if count > 0:
                results[layer_name] = count
        except Exception as e:
            try:
                failed_layers.append(layer.name())
            except Exception:
                failed_layers.append("<unknown>")
            _log(f"Error migrating layer: {e}")
            # The reason, where the project-open message sends the user to look.
            logger.warning(f"FiberQ IDs were not saved: {e}")

    if field_added_layers:
        _log(f"UUID migration: added fiberq_uuid field to {len(field_added_layers)} layers: {', '.join(field_added_layers)}")

    _log(f"UUID migration summary: {len(all_vector_layers)} vector layers in project: {all_vector_layers}")

    if results:
        total = sum(results.values())
        _log(f"UUID migration complete: {total} features across {len(results)} layers")

    if failed_layers:
        # Surface partial failure so the migration runner does NOT stamp the
        # project as migrated (it would otherwise never retry these layers).
        raise UuidMigrationError(
            "could not add/persist fiberq_uuid on %d layer(s): %s"
            % (len(failed_layers), ", ".join(failed_layers))
        )

    return results


__all__ = [
    'FIBERQ_UUID_FIELD',
    'FIBERQ_UUID_ALIAS',
    'FIBERQ_LAYER_NAMES',
    'FIBERQ_FIELD_SIGNATURES',
    'layer_is_fiberq',
    'project_has_fiberq_layers',
    'TRUSTED_CAP',
    'is_blank',
    'generate_uuid',
    'fresh_uuid',
    'trust_once',
    'bind_carrier',
    'bind_carriers',
    'is_trusted',
    'moving_from',
    'carrier',
    'needs_check',
    'deleted_sources',
    'has_deleted_sources',
    'binds_in',
    'take_trusted',
    'forget_trusted',
    'set_feature_uuid',
    'ensure_uuid_field',
    'migrate_layer_uuids',
    'migrate_project_uuids',
]
