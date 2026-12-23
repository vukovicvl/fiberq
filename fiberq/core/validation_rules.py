"""FiberQ validation rule registry (WP2, task 2.1).

The rules that :func:`fiberq.core.validation_manager.run_validation` executes. The
registry mirrors WP1's ``MIGRATIONS`` list: a list of small dataclass entries,
each carrying a ``check`` callable. Unlike the migration chain (which stops on the
first failure), validation rules are independent — the runner ``continue``s past a
failing rule.

i18n (read before adding a rule)
--------------------------------
Rule ``title`` strings are **module-level data**, which is exactly the shape that
hits the ``tr()`` context trap. They are therefore marked with
``QT_TRANSLATE_NOOP('ValidationRules', ...)`` at definition (returns the literal
unchanged, so the table built at import time is not frozen to English) and
translated at *display* time with ``QCoreApplication.translate('ValidationRules',
title)``. Rule *messages* are built at run time and use the explicit inline form
``QCoreApplication.translate('ValidationRules', "literal")`` directly at the call
site — never a module-level ``tr()`` helper, which pylupdate6 cannot extract.

Not translated: ``rule_id``, ``category``, ``severity`` values, and stored
layer/field names (passed through ``{field}``/``{layer}`` placeholders as data).

This module has no QGIS import at top level, so the registry can be imported and
asserted in a pure unit test; QGIS types (``NULL``, feature/geometry access) are
imported lazily inside the checks, which only run under QGIS.
"""
from ..models import schema
from ..utils.logger import get_logger
from . import interchange_fields as fm
from .validation_manager import Severity, ValidationIssue, ValidationRule

logger = get_logger(__name__)

try:
    from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
except ImportError:  # pragma: no cover - keep importable without Qt (pure tests)
    def QT_TRANSLATE_NOOP(context, text):
        return text

    class _NoQtTranslate:
        @staticmethod
        def translate(context, text, *args):
            return text

    QCoreApplication = _NoQtTranslate


# Categories are stable identifiers (grouping keys in the report), not translated.
_CAT_IDENTITY = "identity"
_CAT_COMPLETENESS = "completeness"
_CAT_DOMAIN = "domain"
_CAT_TOPOLOGY = "topology"
_CAT_REFERENTIAL = "referential"

# Layer groupings used by the topology rules, by canonical name.
_CABLE_LAYERS = ("Aerial cables", "Underground cables")
# Everything a cable endpoint may legitimately terminate on.
_NODE_LAYERS = tuple(schema.ELEMENT_LAYER_NAMES) + (
    "Joint Closures", "Poles", "Manholes",
)
# Linear features an element is expected to sit on/near.
_LINEAR_LAYERS = _CABLE_LAYERS + ("Route",)
# Layers carrying a cable_layer_id + cable_fid foreign key.
_FK_LAYERS = ("Optical slack", "Fiber break")

# D2 numeric bounds: field -> (minimum, maximum, exclusive_min). ``None`` means
# unbounded on that side. Only applied to fields the schema declares int/double,
# which is why pipe ``kapacitet`` (text, as-built) is skipped rather than
# mis-parsed -- the same schema-driven approach D1 uses for enums.
_NUMERIC_BOUNDS = {
    "broj_vlakana": (0, 1152, True),    # a cable with zero fibres is not a cable
    "broj_cevcica": (0, None, False),
    "fi": (0, None, True),              # duct diameter in mm
    "visina": (0, None, True),          # pole height in m
    "kapacitet": (0, None, False),
    "slabljenje_dbkm": (0, 10, False),  # dB/km; typical single-mode is 0.2-0.4
    "duzina_m": (0, None, False),
    "duzina": (0, None, False),
    "duzina_km": (0, None, False),
    "total_len_m": (0, None, False),
    "slack_m": (0, None, False),
    "area_m2": (0, None, False),
    "perim_m": (0, None, False),
}

# D3: the field holding a line layer's stored length. Route is the odd one out --
# it stores ``duzina`` (m) plus ``duzina_km``, every other line layer uses
# ``duzina_m``.
_STORED_LENGTH_FIELD = {
    "Aerial cables": "duzina_m",
    "Underground cables": "duzina_m",
    "PE pipes": "duzina_m",
    "Transition pipes": "duzina_m",
    "Route": "duzina",
}

# Required, domain-meaningful fields per layer type (fiberq_uuid is B4's concern,
# not repeated here). Element layers share one set; the rest are keyed by
# canonical layer name.
_ELEMENT_REQUIRED = ("naziv", "kapacitet")
_REQUIRED_BY_LAYER = {
    "Aerial cables": ("tip", "broj_vlakana"),
    "Underground cables": ("tip", "broj_vlakana"),
    "Route": ("naziv",),
    "PE pipes": ("fi",),
    "Transition pipes": ("fi",),
}


# ---------------------------------------------------------------------------
# Small helpers (QGIS-aware, called only from checks)
# ---------------------------------------------------------------------------

#: Which column a pre-1.0 Serbian field name maps to. A rule that looks only
#: for the canonical name silently skips the whole layer, which for the B-rules
#: means an ERROR-severity check quietly never runs and the project is reported
#: clean.
#:
#: Both the map and this resolver live in :mod:`interchange_fields` rather than
#: here: WP3's exporter needs the same knowledge, and the slack, fibre-break and
#: cable-laying *write* paths need exactly the same answer. Two modules learning
#: it separately is how one of them ends up not knowing -- it already happened
#: once, when the exporter shipped without the map and dropped the cable
#: reference of every slack loop in a pre-1.0 project -- and a reader and a
#: writer disagreeing about which column holds the reference is how a project
#: validates clean and links nothing. R9 promoted the resolver out of here.
_actual_field = fm.actual_field


def _is_blank(value, null) -> bool:
    """True for a missing / null / whitespace-only attribute value."""
    if value is None or value == null:
        return True
    return isinstance(value, str) and value.strip() == ""


def _feature_xy(feat):
    """A representative (x, y) for navigation/zoom, or None."""
    geom = feat.geometry()
    if geom is None or geom.isNull() or geom.isEmpty():
        return None
    centroid = geom.centroid()
    if centroid.isNull() or centroid.isEmpty():
        return None
    point = centroid.asPoint()
    return (point.x(), point.y())


def _uuid_of(feat) -> str:
    from ..utils.uuid_utils import FIBERQ_UUID_FIELD
    idx = feat.fields().indexOf(FIBERQ_UUID_FIELD)
    if idx < 0:
        return ""
    value = feat.attribute(idx)
    return "" if value is None else str(value)


def _fmt(value, places: int = 2) -> str:
    """Compact number for a message: trims trailing zeros so a tolerance of 5.0
    reads as "5" and a distance of 7.25 keeps its precision. ``places`` is raised
    for small magnitudes (kilometres) where 2 decimals would print both sides of
    a mismatch identically."""
    try:
        text = f"{float(value):.{places}f}".rstrip("0").rstrip(".")
        return text or "0"
    except (TypeError, ValueError):
        return str(value)


def _half_ulp(value) -> float:
    """Half the precision the stored value appears to carry.

    ``0.03`` looks 2-decimal, so anything within 0.005 of it is consistent with
    that rounding and must not be reported as a mismatch.
    """
    try:
        text = f"{float(value)!r}"
    except (TypeError, ValueError):
        return 0.0
    if "." not in text or "e" in text.lower():
        return 0.0
    decimals = len(text.split(".", 1)[1].rstrip("0"))
    return 0.5 * (10 ** -decimals) if decimals else 0.0


def _safe_format(translated, source, **kwargs):
    """Interpolate into a translated message, falling back to the English source
    if a volunteer renamed a placeholder (see ``fiberq.i18n.safe_format``)."""
    from ..i18n import safe_format
    return safe_format(translated, source, **kwargs)


def _allowed_domain(field_def):
    """Valid values for an enum field: **both** sides of ``value_map``, and its
    ``legacy_values``.

    ``value_map`` is declared ``{display: stored}``. Both sides pass, because a
    display label typed into the attribute table is not garbage, and older
    projects hold one or the other depending on how a feature was made.

    ``legacy_values`` are what older projects still store for a field whose
    stored value has since changed: a cable's ``opticki`` / ``bakarnI``, which
    FiberQ rewrites to ``Optical`` / ``Copper`` when it restyles the layer. Until
    1.6.0 the cable value map still named them, and the union of its two sides
    is what kept them passing here; they are declared on their own now, so D1
    accepts exactly what it accepted before. Narrowing either way would flood a
    real project with false positives on every cable.
    """
    allowed = set()
    if field_def.value_map:
        allowed |= set(field_def.value_map.values())
        allowed |= set(field_def.value_map.keys())
    if field_def.legacy_values:
        allowed |= set(field_def.legacy_values)
    if field_def.options:
        allowed |= set(field_def.options)
    return allowed


def _required_fields_for(canonical: str):
    if schema.is_element_layer(canonical):
        return _ELEMENT_REQUIRED
    return _REQUIRED_BY_LAYER.get(canonical, ())


# ---------------------------------------------------------------------------
# Geometry / spatial helpers (QGIS-aware, called only from checks)
# ---------------------------------------------------------------------------

def _first_point(geom):
    """First vertex of a point/multipoint geometry, or None. Avoids asPoint(),
    which raises on multipoint."""
    if geom is None or geom.isNull() or geom.isEmpty():
        return None
    from qgis.core import QgsPointXY
    for vertex in geom.vertices():
        return QgsPointXY(vertex)
    return None


def _line_parts(geom):
    """Vertex lists of every line part with at least two vertices.

    Guards on the *actual* geometry type rather than trusting the schema: a layer
    whose real geometry differs from its declared type would otherwise raise
    ("Point geometry cannot be converted to a polyline") instead of simply having
    no endpoints to check.
    """
    if geom is None or geom.isNull() or geom.isEmpty():
        return []
    from qgis.core import QgsWkbTypes
    if geom.type() != QgsWkbTypes.GeometryType.LineGeometry:
        return []
    if geom.isMultipart():
        return [part for part in geom.asMultiPolyline() if len(part) >= 2]
    points = geom.asPolyline()
    return [points] if len(points) >= 2 else []


def _line_endpoints(geom):
    """``[(label, QgsPointXY)]`` for both ends of every part.

    ``label`` ("start"/"end", suffixed with the part number when multipart) is a
    stable identifier carried in ``details`` -- it is never translated and never
    interpolated into a message.
    """
    out = []
    parts = _line_parts(geom)
    multipart = len(parts) > 1
    for i, part in enumerate(parts):
        suffix = f" part {i + 1}" if multipart else ""
        out.append((f"start{suffix}", part[0]))
        out.append((f"end{suffix}", part[-1]))
    return out


def _rect_around(point, radius):
    from qgis.core import QgsRectangle
    return QgsRectangle(point.x() - radius, point.y() - radius,
                        point.x() + radius, point.y() + radius)


def _node_index(ctx):
    """``(QgsSpatialIndex, {id: (layer_name, fid, QgsPointXY)})`` over every point
    a cable endpoint may legally connect to.

    One combined index rather than one per layer, so an endpoint costs a single
    query instead of ~15. Built once per run and shared by A1/A2/A3.
    """
    cached = ctx.cache.get("node_index")
    if cached is not None:
        return cached

    from qgis.core import QgsFeature, QgsGeometry, QgsSpatialIndex

    index = QgsSpatialIndex()
    records = {}
    next_id = 0
    for layer in ctx.layers_for(*_NODE_LAYERS):
        for feat in layer.getFeatures():
            point = _first_point(feat.geometry())
            if point is None:
                continue
            holder = QgsFeature(next_id)
            holder.setGeometry(QgsGeometry.fromPointXY(point))
            index.addFeature(holder)
            records[next_id] = (layer.name(), feat.id(), point)
            next_id += 1

    cached = (index, records)
    ctx.cache["node_index"] = cached
    return cached


def _cable_endpoint_index(ctx):
    """``(QgsSpatialIndex, {id: (layer_name, layer_id, fid, uuid, label, QgsPointXY)})``
    over every cable endpoint, so endpoint-to-endpoint joins can be detected.

    A plain index over cable features would index their bounding boxes, which says
    nothing about where the ends are -- hence a synthetic point index.
    """
    cached = ctx.cache.get("cable_endpoint_index")
    if cached is not None:
        return cached

    from qgis.core import QgsFeature, QgsGeometry, QgsSpatialIndex

    index = QgsSpatialIndex()
    records = {}
    next_id = 0
    for layer in ctx.layers_for(*_CABLE_LAYERS):
        for feat in layer.getFeatures():
            for label, point in _line_endpoints(feat.geometry()):
                holder = QgsFeature(next_id)
                holder.setGeometry(QgsGeometry.fromPointXY(point))
                index.addFeature(holder)
                records[next_id] = (layer.name(), layer.id(), feat.id(),
                                    _uuid_of(feat), label, point)
                next_id += 1

    cached = (index, records)
    ctx.cache["cable_endpoint_index"] = cached
    return cached


def _endpoint_scan(ctx):
    """Classify every cable endpoint by its distance to the nearest legal partner.

    Returns ``[{layer_name, layer_id, feature_id, fiberq_uuid, label, point,
    distance, target}]`` where ``distance`` is ``None`` when nothing at all lies
    within 2*tol.
    Shared by A1 and A2 so the scan runs once.
    """
    cached = ctx.cache.get("endpoint_scan")
    if cached is not None:
        return cached

    tol = ctx.config.tol
    reach = tol * 2.0
    node_index, node_records = _node_index(ctx)
    ep_index, ep_records = _cable_endpoint_index(ctx)

    findings = []
    for holder_id, (layer_name, layer_id, fid, uuid, label, point) in ep_records.items():
        rect = _rect_around(point, reach)
        best_distance = None
        best_target = None

        for candidate in node_index.intersects(rect):
            target_layer, target_fid, target_point = node_records[candidate]
            distance = point.distance(target_point)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                best_target = (target_layer, target_fid)

        for candidate in ep_index.intersects(rect):
            if candidate == holder_id:
                continue
            (other_layer, other_layer_id, other_fid,
             _uuid, _lbl, other_point) = ep_records[candidate]
            # An endpoint must join a *different* feature; its own other end does
            # not count as a connection.
            if other_layer_id == layer_id and other_fid == fid:
                continue
            distance = point.distance(other_point)
            if best_distance is None or distance < best_distance:
                best_distance = distance
                best_target = (other_layer, other_fid)

        findings.append({
            "layer_name": layer_name,
            "layer_id": layer_id,
            "feature_id": fid,
            "fiberq_uuid": uuid,
            "label": label,
            "point": point,
            "distance": best_distance,
            "target": best_target,
        })

    ctx.cache["endpoint_scan"] = findings
    return findings


# ---------------------------------------------------------------------------
# A1 -- cable dangles
# ---------------------------------------------------------------------------

def _check_cable_dangles(ctx):
    """Every cable endpoint should terminate on a node or another cable's end.

    Fires for *every* unconnected endpoint, including the near-misses that A2 also
    reports -- so the A1 count is a clean "number of unconnected endpoints". A2
    refines those, it does not partition them.
    """
    tol = ctx.config.tol
    for finding in _endpoint_scan(ctx):
        distance = finding["distance"]
        if distance is not None and distance <= tol:
            continue
        src = QT_TRANSLATE_NOOP(
            'ValidationRules', "Cable endpoint is not connected to any element or cable (tolerance {tol})")
        yield ValidationIssue(
            rule_id="A1", severity=Severity.WARNING, category=_CAT_TOPOLOGY,
            message=_safe_format(
                QCoreApplication.translate('ValidationRules', src), src, tol=_fmt(tol)),
            layer_name=finding["layer_name"], layer_id=finding["layer_id"],
            feature_id=finding["feature_id"], fiberq_uuid=finding["fiberq_uuid"],
            where=(finding["point"].x(), finding["point"].y()),
            details={
                "endpoint": finding["label"],
                "nearest_distance": distance,
                "nearest": finding["target"],
                "tolerance": tol,
            },
        )


# ---------------------------------------------------------------------------
# A2 -- near miss / overshoot
# ---------------------------------------------------------------------------

def _check_near_miss(ctx):
    """An unconnected endpoint with something just outside tolerance: almost
    certainly meant to be snapped to it."""
    tol = ctx.config.tol
    for finding in _endpoint_scan(ctx):
        distance = finding["distance"]
        if distance is None or distance <= tol or distance > tol * 2.0:
            continue
        target = finding["target"]
        src = (QT_TRANSLATE_NOOP(
            'ValidationRules', "Cable endpoint is {distance} from {target} -- just outside the {tol} snapping tolerance; it probably should connect"))
        yield ValidationIssue(
            rule_id="A2", severity=Severity.INFO, category=_CAT_TOPOLOGY,
            message=_safe_format(
                QCoreApplication.translate('ValidationRules', src), src,
                distance=_fmt(distance),
                target=target[0] if target else "",
                tol=_fmt(tol)),
            layer_name=finding["layer_name"], layer_id=finding["layer_id"],
            feature_id=finding["feature_id"], fiberq_uuid=finding["fiberq_uuid"],
            where=(finding["point"].x(), finding["point"].y()),
            details={
                "endpoint": finding["label"],
                "nearest_distance": distance,
                "nearest": target,
                "tolerance": tol,
            },
        )


# ---------------------------------------------------------------------------
# A3 -- orphan elements
# ---------------------------------------------------------------------------

def _check_orphan_elements(ctx):
    """A node that sits near no cable and no route is probably stranded.

    In an automatic transaction group whose edit session is open, every
    read of a table shares one reader with QGIS's own reads of it, the map
    render's among them, and a plain read of the poles gave a pole twice
    and left others out: there each node layer is read plainly, and when
    that read did not give every feature ID the provider holds, plainly once
    more, and by feature ID when the second read did not either
    (:func:`fiberq.utils.steady_reads.every_feature`). A node read so whose
    FiberQ ID came blank is read again, on its own, for its finding: a read
    of the table that asks for fewer columns and starts meanwhile blanks the
    columns of the rows read after it.
    """
    from qgis.core import QgsGeometry

    from ..utils import steady_reads
    from ..utils.uuid_utils import FIBERQ_UUID_FIELD, is_blank

    tol = ctx.config.tol
    linears = ctx.layers_for(*_LINEAR_LAYERS)
    if not linears:
        return  # nothing to be connected to; not a finding

    for layer in ctx.layers_for(*_NODE_LAYERS):
        with steady_reads.steady():
            nodes = steady_reads.every_feature(layer)
            steady = steady_reads.steadily_read(layer)
        for feat in nodes:
            point = _first_point(feat.geometry())
            if point is None:
                continue  # geometry health is E2's concern
            rect = _rect_around(point, tol)
            probe = QgsGeometry.fromPointXY(point)
            attached = False
            for linear in linears:
                index = ctx.spatial_index(linear)
                for candidate in index.intersects(rect):
                    other = linear.getFeature(candidate)
                    geom = other.geometry()
                    # Index hits are bbox-level; confirm with a real distance.
                    if geom is not None and not geom.isNull() and probe.distance(geom) <= tol:
                        attached = True
                        break
                if attached:
                    break
            if attached:
                continue
            fiberq_uuid = _uuid_of(feat)
            uuid_index = feat.fields().indexOf(FIBERQ_UUID_FIELD)
            if steady and uuid_index >= 0 and is_blank(feat.attribute(uuid_index)):
                fiberq_uuid = _uuid_of(layer.getFeature(feat.id()))
            src = QT_TRANSLATE_NOOP(
                'ValidationRules', "Element is not on or near any cable or route (tolerance {tol})")
            yield ValidationIssue(
                rule_id="A3", severity=Severity.WARNING, category=_CAT_TOPOLOGY,
                message=_safe_format(
                    QCoreApplication.translate('ValidationRules', src), src, tol=_fmt(tol)),
                layer_name=layer.name(), layer_id=layer.id(),
                feature_id=feat.id(), fiberq_uuid=fiberq_uuid,
                where=(point.x(), point.y()),
                details={"tolerance": tol},
            )


# ---------------------------------------------------------------------------
# B1 / B2 -- cable foreign keys, and B3 -- their spatial coherence
# ---------------------------------------------------------------------------

def _fk_rows(ctx, canonical):
    """Yield ``(layer, feat, cable_layer_id, cable_fid, cable_uuid)`` for features
    carrying a populated cable reference: the pair, or (on a layer with the
    ``cable_uuid`` column) the cable's FiberQ ID. Rows with no reference at all
    are skipped -- an unlinked slack is incomplete (C1's concern), not a broken
    link. A ``cable_uuid`` column of the user's own is not read
    (:func:`~fiberq.core.cable_links.owns_link_column`)."""
    from qgis.core import NULL

    from .cable_links import owns_link_column

    for layer in ctx.layers_for(canonical):
        names = set(layer.fields().names())
        layer_id_field = _actual_field(names, "cable_layer_id")
        fid_field = _actual_field(names, "cable_fid")
        if not (layer_id_field and fid_field):
            continue
        own = fm.CABLE_REFERENCE_FIELD in names and owns_link_column(layer)
        uuid_field = fm.CABLE_REFERENCE_FIELD if own else ""
        # Read whole first: the checks read the feature a row's pair names, in this layer when it names its own,
        # and in an automatic transaction group whose layers edit, that read started this one over, endlessly.
        for feat in list(layer.getFeatures()):
            raw_layer_id = feat.attribute(layer_id_field)
            raw_fid = feat.attribute(fid_field)
            raw_uuid = feat.attribute(uuid_field) if uuid_field else None
            if _is_blank(raw_uuid, NULL):
                raw_uuid = None
            if _is_blank(raw_layer_id, NULL) and _is_blank(raw_fid, NULL) and raw_uuid is None:
                continue
            yield layer, feat, raw_layer_id, raw_fid, raw_uuid


def _resolve_cable(ctx, raw_layer_id, raw_fid):
    """``(layer, feature)`` for a cable reference, or ``(layer_or_None, None)``."""
    from qgis.core import NULL, QgsVectorLayer

    if _is_blank(raw_layer_id, NULL):
        return None, None
    layer = ctx.project.mapLayer(str(raw_layer_id))
    if layer is None or not isinstance(layer, QgsVectorLayer):
        return None, None
    if _is_blank(raw_fid, NULL):
        return layer, None
    try:
        feat = layer.getFeature(int(raw_fid))
    except (TypeError, ValueError):
        return layer, None
    return layer, (feat if feat.isValid() else None)


def _cable_index(ctx):
    """Every cable of the project by its FiberQ ID, built once per run when a row carries one."""
    cached = ctx.cache.get("cable_index")
    if cached is None:
        from .cable_links import CableIndex
        cached = ctx.cache["cable_index"] = CableIndex(ctx.project)
    return cached


def _resolve_by_uuid(ctx, layer, raw_uuid, raw_layer_id, raw_fid):
    """The cable a row with a Cable FiberQ UUID names (:mod:`fiberq.core.cable_links`)."""
    return _cable_index(ctx).resolve(raw_uuid, raw_layer_id, raw_fid, layer)


def _fk_checker(canonical, rule_id):
    """Build the B1/B2 check for one layer -- both carry the identical FK shape.

    A row with a Cable FiberQ UUID is checked by that ID first: no cable holds
    it, or more than one does. A row without one by its pair, as before 1.8.0.
    """
    def check(ctx):
        from .cable_links import AMBIGUOUS, GONE

        for layer, feat, raw_layer_id, raw_fid, raw_uuid in _fk_rows(ctx, canonical):
            details = {"cable_layer_id": str(raw_layer_id), "cable_fid": raw_fid}
            if raw_uuid is not None:
                status = _resolve_by_uuid(ctx, layer, raw_uuid, raw_layer_id, raw_fid).status
                if status == GONE:
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules', "The referenced cable (FiberQ ID {uuid}) is not in the project")
                elif status == AMBIGUOUS:
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules',
                        "The referenced cable's FiberQ ID {uuid} belongs to more than one feature (see B4)")
                else:
                    continue
                message = _safe_format(
                    QCoreApplication.translate('ValidationRules', src), src, uuid=str(raw_uuid).strip())
                details["cable_uuid"] = str(raw_uuid).strip()
            else:
                cable_layer, cable_feat = _resolve_cable(ctx, raw_layer_id, raw_fid)
                if cable_layer is None:
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules', "Referenced cable layer {layer_id} is not in the project")
                    message = _safe_format(
                        QCoreApplication.translate('ValidationRules', src), src, layer_id=raw_layer_id)
                elif cable_feat is None:
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules', "Referenced cable feature {fid} does not exist in layer {layer}")
                    message = _safe_format(
                        QCoreApplication.translate('ValidationRules', src), src,
                        fid=raw_fid, layer=cable_layer.name())
                elif schema.canonical_layer_name(cable_layer.name()) not in _CABLE_LAYERS:
                    # Resolving is not enough: the reference must point at a *cable*.
                    # Found in the field -- a fiber break recorded against the Route
                    # layer, because the break tool searched every line layer. A
                    # break on a trench, or slack on a duct, is not a thing.
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules', "Referenced layer {layer} is not a cable layer")
                    message = _safe_format(
                        QCoreApplication.translate('ValidationRules', src), src,
                        layer=cable_layer.name())
                else:
                    continue
            yield ValidationIssue(
                rule_id=rule_id, severity=Severity.ERROR, category=_CAT_REFERENTIAL,
                message=message,
                layer_name=layer.name(), layer_id=layer.id(),
                feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                where=_feature_xy(feat),
                details=details,
            )
    return check


def _feature_named(layer_name, fid):
    """A feature as a user reads it: "'Aerial cables' feature 4"."""
    from .identity_sync import IdentityHolder, describe_holders
    return describe_holders([IdentityHolder("", layer_name, fid)])


def _other_cable(ctx, raw_layer_id, raw_fid, raw_uuid):
    """``(layer, feature)`` of the cable a row's pair names, when that cable does not hold the row's Cable FiberQ
    UUID; else None."""
    pair_layer, pair_feat = _resolve_cable(ctx, raw_layer_id, raw_fid)
    if pair_feat is None or schema.canonical_layer_name(pair_layer.name()) not in _CABLE_LAYERS:
        return None
    if _cable_index(ctx).uuid_of(pair_layer.id(), pair_feat.id()) == str(raw_uuid).strip():
        return None
    return pair_layer, pair_feat


def _check_fk_spatial(ctx):
    """A resolvable cable reference whose point sits far from that cable usually
    means the cable was re-routed after the slack/break was placed.

    A row with a Cable FiberQ UUID is measured against the cable that ID names.
    One whose pair names another existing cable, which does not hold that ID,
    is reported as a conflict instead: FiberQ follows the Cable FiberQ UUID.
    """
    from qgis.core import QgsGeometry

    from .cable_links import OK

    tol = ctx.config.tol
    for canonical in _FK_LAYERS:
        for layer, feat, raw_layer_id, raw_fid, raw_uuid in _fk_rows(ctx, canonical):
            if raw_uuid is not None:
                resolution = _resolve_by_uuid(ctx, layer, raw_uuid, raw_layer_id, raw_fid)
                if resolution.status != OK:
                    continue  # B1/B2's finding, not this one
                holder = resolution.holder
                other = _other_cable(ctx, raw_layer_id, raw_fid, raw_uuid)
                if other is not None:
                    pair_layer, pair_feat = other
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules',
                        "{feature}: its cable reference names {pair_cable} and its Cable FiberQ UUID names "
                        "{uuid_cable}; FiberQ follows the Cable FiberQ UUID")
                    yield ValidationIssue(
                        rule_id="B3", severity=Severity.WARNING, category=_CAT_REFERENTIAL,
                        message=_safe_format(
                            QCoreApplication.translate('ValidationRules', src), src,
                            feature=_feature_named(layer.name(), feat.id()),
                            pair_cable=_feature_named(pair_layer.name(), pair_feat.id()),
                            uuid_cable=_feature_named(holder.layer_name, holder.fid)),
                        layer_name=layer.name(), layer_id=layer.id(),
                        feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                        where=_feature_xy(feat),
                        details={"cable_uuid": str(raw_uuid).strip(), "cable_layer_id": str(raw_layer_id),
                                 "cable_fid": raw_fid},
                    )
                    continue
                cable_layer = ctx.project.mapLayer(holder.layer_id)
                cable_feat = cable_layer.getFeature(holder.fid) if cable_layer is not None else None
                if cable_feat is None or not cable_feat.isValid():
                    continue
            else:
                _cable_layer, cable_feat = _resolve_cable(ctx, raw_layer_id, raw_fid)
                if cable_feat is None:
                    continue  # broken links are B1/B2's finding, not this one
            point = _first_point(feat.geometry())
            cable_geom = cable_feat.geometry()
            if point is None or cable_geom is None or cable_geom.isNull():
                continue
            distance = QgsGeometry.fromPointXY(point).distance(cable_geom)
            if distance <= tol:
                continue
            src = (QT_TRANSLATE_NOOP(
                'ValidationRules', "Feature is {distance} from the cable it references (tolerance {tol}) -- the cable may have been re-routed"))
            yield ValidationIssue(
                rule_id="B3", severity=Severity.WARNING, category=_CAT_REFERENTIAL,
                message=_safe_format(
                    QCoreApplication.translate('ValidationRules', src), src,
                    distance=_fmt(distance), tol=_fmt(tol)),
                layer_name=layer.name(), layer_id=layer.id(),
                feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                where=(point.x(), point.y()),
                details={"distance": distance, "tolerance": tol,
                         "cable_fid": raw_fid},
            )


# ---------------------------------------------------------------------------
# B4 — identity invariant (validates the WP1 fiberq_uuid guarantee at rest)
# ---------------------------------------------------------------------------

def _check_identity(ctx):
    from qgis.core import NULL
    from ..utils.uuid_utils import FIBERQ_UUID_FIELD

    seen = {}  # uuid value -> (layer_name, feature_id) of its first occurrence
    for layers in ctx.layers_by_canonical.values():
        for layer in layers:
            idx = layer.fields().indexOf(FIBERQ_UUID_FIELD)
            if idx < 0:
                yield ValidationIssue(
                    rule_id="B4", severity=Severity.ERROR, category=_CAT_IDENTITY,
                    message=QCoreApplication.translate(
                        'ValidationRules', "Layer is missing the fiberq_uuid identity field"),
                    layer_name=layer.name(), layer_id=layer.id(),
                    fix_hint=QCoreApplication.translate(
                        'ValidationRules',
                        "Re-open the project so migration can add fiberq_uuid, "
                        "or re-create the layer."),
                )
                continue
            for feat in layer.getFeatures():
                value = feat.attribute(idx)
                if _is_blank(value, NULL):
                    yield ValidationIssue(
                        rule_id="B4", severity=Severity.ERROR, category=_CAT_IDENTITY,
                        message=QCoreApplication.translate(
                            'ValidationRules', "Feature has no fiberq_uuid value"),
                        layer_name=layer.name(), layer_id=layer.id(),
                        feature_id=feat.id(), where=_feature_xy(feat),
                    )
                    continue
                key = str(value)
                if key in seen:
                    prev_layer, prev_fid = seen[key]
                    src = (QT_TRANSLATE_NOOP(
                        'ValidationRules', "Duplicate fiberq_uuid — the same identity is already used by feature {fid} in layer {layer}"))
                    yield ValidationIssue(
                        rule_id="B4", severity=Severity.ERROR, category=_CAT_IDENTITY,
                        message=_safe_format(
                            QCoreApplication.translate('ValidationRules', src), src,
                            fid=prev_fid, layer=prev_layer),
                        layer_name=layer.name(), layer_id=layer.id(),
                        feature_id=feat.id(), fiberq_uuid=key, where=_feature_xy(feat),
                        details={"duplicate_of_layer": prev_layer,
                                 "duplicate_of_fid": prev_fid},
                    )
                else:
                    seen[key] = (layer.name(), feat.id())


# ---------------------------------------------------------------------------
# C1 — required attributes present
# ---------------------------------------------------------------------------

def _check_project_has_layers(ctx):
    """A project with no FiberQ layers has not been validated, only skipped.

    Every other rule iterates layers, so an empty or non-FiberQ project sails
    through all fourteen and reports "no issues" -- which reads as a clean bill of
    health for a project nothing was ever checked in.
    """
    if ctx.layers_for():
        return
    src = QT_TRANSLATE_NOOP(
        'ValidationRules',
        "No FiberQ layers found in this project, so nothing was checked.")
    yield ValidationIssue(
        rule_id="C2", severity=Severity.WARNING, category=_CAT_COMPLETENESS,
        message=QCoreApplication.translate('ValidationRules', src),
        fix_hint=QCoreApplication.translate(
            'ValidationRules',
            "Open a FiberQ project, or create the layers with the FiberQ toolbar."),
        details={"layers_found": 0},
    )


def _check_required_fields(ctx):
    from qgis.core import NULL

    for canonical, layers in ctx.layers_by_canonical.items():
        required = _required_fields_for(canonical)
        if not required:
            continue
        for layer in layers:
            names = set(layer.fields().names())
            for feat in layer.getFeatures():
                missing = [
                    f for f in required
                    if f not in names or _is_blank(feat.attribute(f), NULL)
                ]
                if not missing:
                    continue
                src = QT_TRANSLATE_NOOP('ValidationRules', "Required field(s) missing or empty: {fields}")
                yield ValidationIssue(
                    rule_id="C1", severity=Severity.WARNING, category=_CAT_COMPLETENESS,
                    message=_safe_format(
                        QCoreApplication.translate('ValidationRules', src), src,
                        fields=", ".join(missing)),
                    layer_name=layer.name(), layer_id=layer.id(),
                    feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                    where=_feature_xy(feat), details={"missing": missing},
                )


# ---------------------------------------------------------------------------
# D1 — enum conformance (domains read from the schema, never hardcoded)
# ---------------------------------------------------------------------------

def _check_enum_conformance(ctx):
    from qgis.core import NULL

    for canonical, layers in ctx.layers_by_canonical.items():
        layer_schema = schema.get_layer_schema(canonical)
        if layer_schema is None:
            continue
        enum_fields = [
            (f.key, _allowed_domain(f)) for f in layer_schema.fields
            if f.value_map or f.options
        ]
        enum_fields = [(key, dom) for key, dom in enum_fields if dom]
        if not enum_fields:
            continue
        for layer in layers:
            names = set(layer.fields().names())
            # Resolve through the legacy aliases, or a pre-1.0 project's
            # polaganje_kabla is simply never checked.
            active = [(key, _actual_field(names, key), dom)
                      for key, dom in enum_fields]
            active = [(key, actual, dom) for key, actual, dom in active if actual]
            for feat in layer.getFeatures():
                for key, actual, allowed in active:
                    value = feat.attribute(actual)
                    if _is_blank(value, NULL):
                        continue  # emptiness is C1's concern, not D1's
                    if str(value) in allowed:
                        continue
                    src = (QT_TRANSLATE_NOOP(
                        'ValidationRules', "Field {field}: value {value} is not one of the allowed values ({allowed})"))
                    yield ValidationIssue(
                        rule_id="D1", severity=Severity.WARNING, category=_CAT_DOMAIN,
                        message=_safe_format(
                            QCoreApplication.translate('ValidationRules', src), src,
                            field=actual, value=value,
                            allowed=", ".join(sorted(allowed))),
                        layer_name=layer.name(), layer_id=layer.id(),
                        feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                        where=_feature_xy(feat),
                        details={"field": key, "value": str(value),
                                 "allowed": sorted(allowed)},
                    )


# ---------------------------------------------------------------------------
# D2 -- numeric ranges
# ---------------------------------------------------------------------------

def _as_number(value, null):
    """Coerce an attribute to float, or None when blank / not numeric."""
    if _is_blank(value, null):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bound_text(low, high, exclusive) -> str:
    """Human-readable bound, e.g. "> 0 and <= 1152". Not translated: it is a
    mathematical expression, and its pieces are numbers."""
    low_part = f"> {_fmt(low)}" if exclusive else f">= {_fmt(low)}"
    if high is None:
        return low_part
    return f"{low_part} and <= {_fmt(high)}"


def _check_numeric_ranges(ctx):
    from qgis.core import NULL

    for canonical, layers in ctx.layers_by_canonical.items():
        layer_schema = schema.get_layer_schema(canonical)
        if layer_schema is None:
            continue
        # Only fields the schema declares numeric. Pipe `kapacitet` is text
        # (as-built) and is skipped rather than mis-parsed -- the same
        # schema-driven approach D1 uses for enum domains.
        checks = [
            (fd.key, _NUMERIC_BOUNDS[fd.key], fd.units)
            for fd in layer_schema.fields
            if fd.key in _NUMERIC_BOUNDS and fd.field_type in ("int", "double")
        ]
        if not checks:
            continue
        for layer in layers:
            names = set(layer.fields().names())
            active = [c for c in checks if c[0] in names]
            for feat in layer.getFeatures():
                for key, (low, high, exclusive), units in active:
                    number = _as_number(feat.attribute(key), NULL)
                    if number is None:
                        continue  # emptiness is C1's concern
                    too_low = number <= low if exclusive else number < low
                    too_high = high is not None and number > high
                    if not (too_low or too_high):
                        continue
                    src = QT_TRANSLATE_NOOP(
                        'ValidationRules', "Field {field}: {value} is out of range (expected {bound})")
                    yield ValidationIssue(
                        rule_id="D2", severity=Severity.WARNING, category=_CAT_DOMAIN,
                        message=_safe_format(
                            QCoreApplication.translate('ValidationRules', src), src,
                            field=key, value=_fmt(number),
                            bound=_bound_text(low, high, exclusive)),
                        layer_name=layer.name(), layer_id=layer.id(),
                        feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                        where=_feature_xy(feat),
                        details={"field": key, "value": number, "units": units,
                                 "min": low, "max": high, "exclusive_min": exclusive},
                    )


# ---------------------------------------------------------------------------
# D3 -- length coherence (needs a projected CRS; see E1)
# ---------------------------------------------------------------------------

def _measures_metres(ctx, layer) -> bool:
    """Whether :func:`_measure_length` will return real metres for this layer.

    Delegates to :mod:`fiberq.utils.measure` so D3 and core.length_manager agree
    on which layers are measurable -- if they disagreed, "recalculate" would skip
    a layer the rule keeps reporting, or vice versa.
    """
    from ..utils.measure import measures_metres
    return measures_metres(layer, project=ctx.project)


def _distance_area(ctx, layer):
    """The one measurer, shared with :mod:`fiberq.utils.measure`.

    D3 asks "is the stored length the real length?", so it has to measure the real
    one: ground metres, not ``QgsGeometry.length()`` in map units. The two differ
    by the local scale factor -- 1/cos(latitude) in Web Mercator, 1.37x at Serbian
    latitudes.

    Configuring a second QgsDistanceArea here is how this rule once ended up
    measuring planar while :func:`measures_metres` reported metres: the helper
    resolves an ellipsoid from the CRS when the project has none, and a private
    copy did not. Delegating keeps the rule and the fix that clears it in step.
    """
    key = f"distance_area:{layer.id()}"
    cached = ctx.cache.get(key)
    if cached is None:
        from ..utils.measure import distance_area
        cached = distance_area(layer.crs(), ctx.project)
        ctx.cache[key] = cached
    return cached


def _measure_length(ctx, layer, geom) -> float:
    """Ground length of ``geom``, measured the same way the plugin stores it."""
    try:
        return float(_distance_area(ctx, layer).measureLength(geom))
    except Exception as e:
        logger.debug(f"Falling back to planar length on {layer.name()}: {e}")
        return float(geom.length())


def _disagrees(stored, computed, cfg) -> bool:
    """Whether two lengths differ by more than the configured tolerance."""
    allowed = max(cfg.length_abs_tol, abs(computed) * cfg.length_rel_tol)
    return abs(stored - computed) > allowed


def _check_length_coherence(ctx):
    """Stored lengths should agree with the geometry, and with each other.

    Length comparisons are meaningless in a geographic CRS -- geometry length
    comes out in degrees while the stored value is metres -- so the check is
    skipped there and *says so*, rather than emitting a page of false warnings.
    """
    from qgis.core import NULL

    cfg = ctx.config
    for canonical, stored_field in _STORED_LENGTH_FIELD.items():
        for layer in ctx.layers_for(canonical):
            names = set(layer.fields().names())

            if not _measures_metres(ctx, layer):
                src = (QT_TRANSLATE_NOOP(
                    'ValidationRules', "Length checks skipped: they need either a projected CRS or a project ellipsoid, but this layer uses {crs} with none set"))
                yield ValidationIssue(
                    rule_id="D3", severity=Severity.INFO, category=_CAT_DOMAIN,
                    message=_safe_format(
                        QCoreApplication.translate('ValidationRules', src), src,
                        crs=layer.crs().authid() or "?"),
                    layer_name=layer.name(), layer_id=layer.id(),
                    details={"skipped": True, "crs": layer.crs().authid()},
                )
                continue

            for feat in layer.getFeatures():
                geom = feat.geometry()
                if geom is None or geom.isNull() or geom.isEmpty():
                    continue  # E2's concern
                computed = _measure_length(ctx, layer, geom)

                # 1. stored length vs the geometry it describes
                if stored_field in names:
                    stored = _as_number(feat.attribute(stored_field), NULL)
                    # A stored 0 is the schema default, i.e. a length that was
                    # never written -- the most common wrong length there is, and
                    # exactly what a bill of materials reads as "order nothing".
                    if stored is not None and _disagrees(stored, computed, cfg):
                        src = (QT_TRANSLATE_NOOP(
                            'ValidationRules', "Stored {field} ({stored}) does not match the drawn geometry ({computed})"))
                        yield ValidationIssue(
                            rule_id="D3", severity=Severity.WARNING, category=_CAT_DOMAIN,
                            message=_safe_format(
                                QCoreApplication.translate('ValidationRules', src), src,
                                field=stored_field, stored=_fmt(stored),
                                computed=_fmt(computed)),
                            layer_name=layer.name(), layer_id=layer.id(),
                            feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                            where=_feature_xy(feat),
                            details={"field": stored_field, "stored": stored,
                                     "computed": computed},
                        )

                # 2. cable total = laid length + slack
                if {"total_len_m", "duzina_m", "slack_m"} <= names:
                    total = _as_number(feat.attribute("total_len_m"), NULL)
                    base = _as_number(feat.attribute("duzina_m"), NULL)
                    slack = _as_number(feat.attribute("slack_m"), NULL)
                    if None not in (total, base, slack) and total > 0:
                        expected = base + slack
                        if _disagrees(total, expected, cfg):
                            src = (QT_TRANSLATE_NOOP(
                                'ValidationRules', "total_len_m ({total}) should equal duzina_m + slack_m ({expected})"))
                            yield ValidationIssue(
                                rule_id="D3", severity=Severity.WARNING,
                                category=_CAT_DOMAIN,
                                message=_safe_format(
                                    QCoreApplication.translate('ValidationRules', src), src,
                                    total=_fmt(total), expected=_fmt(expected)),
                                layer_name=layer.name(), layer_id=layer.id(),
                                feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                                where=_feature_xy(feat),
                                details={"total_len_m": total, "expected": expected},
                            )

                # 3. route kilometres agree with metres
                if {"duzina", "duzina_km"} <= names:
                    metres = _as_number(feat.attribute("duzina"), NULL)
                    km = _as_number(feat.attribute("duzina_km"), NULL)
                    if None not in (metres, km) and km > 0:
                        expected = metres / 1000.0
                        # duzina_km is stored rounded (typically 2 decimals), so a
                        # 34.5 m route legitimately reads 0.03 km. Allow half of
                        # the stored value's own precision, otherwise every route
                        # in a real project reports a mismatch whose two numbers
                        # then print identically.
                        allowed = max(_half_ulp(km),
                                      cfg.length_abs_tol / 1000.0,
                                      abs(expected) * cfg.length_rel_tol)
                        if abs(km - expected) > allowed:
                            src = (QT_TRANSLATE_NOOP(
                                'ValidationRules', "duzina_km ({km}) does not match duzina/1000 ({expected})"))
                            yield ValidationIssue(
                                rule_id="D3", severity=Severity.WARNING,
                                category=_CAT_DOMAIN,
                                message=_safe_format(
                                    QCoreApplication.translate('ValidationRules', src), src,
                                    km=_fmt(km, 4), expected=_fmt(expected, 4)),
                                layer_name=layer.name(), layer_id=layer.id(),
                                feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                                where=_feature_xy(feat),
                                details={"duzina_km": km, "expected": expected},
                            )


# ---------------------------------------------------------------------------
# D4 -- a cable's slack total agrees with its slack loops
# ---------------------------------------------------------------------------

def _summable(slack_layer) -> bool:
    """True when the loops of ``slack_layer`` can be summed: it has its cable reference columns and its length
    column. FiberQ's slack totals refuse a cable whose slack layers lack one, so D4 leaves its cables alone."""
    from .cable_links import link_fields

    return bool(link_fields(slack_layer).layer_id and _actual_field(slack_layer.fields().names(), "duzina_m"))


def _loop_metres(value, null):
    """A loop's length as a slack total adds it: 0 for a blank one, None for one no number reads from (the slack
    totals leave such a loop out, and say so)."""
    if _is_blank(value, null):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _slack_sums(index, slack_of):
    """``{(cable layer id, cable fid): [metres, loops]}`` from one read of each slack layer of ``slack_of``,
    ``{cable layer id: [its slack layers]}``.

    Each loop counts toward the cables whose slack total counts it
    (:meth:`fiberq.core.cable_links.CableIndex.slack_cables`), on a cable
    layer whose slack layers it is in. Every loop counts: two loops that share
    a FiberQ ID, as a QGIS paste leaves them, are two loops.
    """
    from qgis.core import NULL, QgsFeatureRequest

    from .cable_links import link_fields

    holding = {}
    for cable_layer_id, slack_layers in slack_of.items():
        for slack_layer in slack_layers:
            holding.setdefault(slack_layer.id(), (slack_layer, set()))[1].add(cable_layer_id)
    sums = {}
    for slack_layer, cable_layer_ids in holding.values():
        fields = link_fields(slack_layer)
        length = _actual_field(slack_layer.fields().names(), "duzina_m")
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        request.setSubsetOfAttributes([name for name in (fields.uuid, fields.layer_id, fields.fid, length) if name],
                                      slack_layer.fields())
        for feat in slack_layer.getFeatures(request):
            metres = _loop_metres(feat.attribute(length), NULL)
            if metres is None:
                continue
            value = feat.attribute(fields.uuid) if fields.uuid else None
            for cable in index.slack_cables(value, feat.attribute(fields.layer_id), feat.attribute(fields.fid),
                                            slack_layer):
                if cable[0] in cable_layer_ids:
                    found = sums.setdefault(cable, [0.0, 0])
                    found[0] += metres
                    found[1] += 1
    return sums


def _copied_cable(index, layer, fid, slack_of, named) -> bool:
    """True for a cable of a copy of the cables, such as the Preview Map's or a backup GeoPackage's, which D4
    leaves alone: one that no loop counts toward (the caller asks only then), whose FiberQ ID a cable of another
    data source holds, as a copy holds every ID of the cables it copies, and whose layer no loop of its slack
    layers names by its layer id. ``named`` keeps that last answer for each layer, read once, and only for such a
    cable: a project with no copy reads nothing more. A cable layer its loops name is judged whole, a loop-less
    cable of it too."""
    value = index.uuid_of(layer.id(), fid)
    if not value:
        return False
    sources = index.rules.sources
    own = sources.get(layer.id())
    if all(sources.get(holder.layer_id) == own for holder in index.holders(value)):
        return False
    if layer.id() not in named:
        named[layer.id()] = _names_layer(slack_of[layer.id()], layer.id())
    return not named[layer.id()]


def _names_layer(slack_layers, layer_id) -> bool:
    """True when a loop of ``slack_layers`` names the cable layer ``layer_id`` by its layer id (the pair)."""
    from qgis.core import QgsExpression, QgsFeatureRequest

    from .cable_links import link_fields

    for slack_layer in slack_layers:
        field = link_fields(slack_layer).layer_id
        if not field:
            continue
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        request.setFilterExpression("%s = %s" % (QgsExpression.quotedColumnRef(field),
                                                 QgsExpression.quotedValue(layer_id)))
        request.setSubsetOfAttributes([field], slack_layer.fields())
        if any(str(feat.attribute(field)) == layer_id for feat in slack_layer.getFeatures(request)):
            return True
    return False


def _check_slack_totals(ctx):
    """A cable's stored slack total should be the sum of the slack loops that name it.

    The loops are counted as FiberQ's slack totals count them
    (:mod:`fiberq.core.cable_links`): those of the cable layer's slack layers
    (:func:`~fiberq.core.cable_links.slack_layers_of`), found without making
    one, each toward the cable it names, by its Cable FiberQ UUID first. A
    cable layer with no slack layer, or with one the slack totals cannot sum,
    is skipped, and the run adds no layer and no column. A cable whose FiberQ
    ID another cable holds too is B4's finding, and a loop whose cable cannot
    be named is B1's. A copy's cable is left alone (:func:`_copied_cable`).
    Only a finding's cable is read with its geometry.
    """
    from qgis.core import NULL, QgsFeatureRequest

    from .cable_links import is_cable_layer, slack_layers_of, slack_total_field

    cfg = ctx.config
    slack_of = {}
    cable_layers = []
    for layer in ctx.layers_for(*_CABLE_LAYERS):
        if not is_cable_layer(layer) or not slack_total_field(layer):
            continue
        slack_layers = slack_layers_of(ctx.project, layer)
        if slack_layers and all(_summable(slack_layer) for slack_layer in slack_layers):
            slack_of[layer.id()] = slack_layers
            cable_layers.append(layer)
    if not slack_of:
        return
    index = _cable_index(ctx)
    sums = _slack_sums(index, slack_of)
    shared = index.shared_cables()
    named = {}
    for layer in cable_layers:
        field = slack_total_field(layer)
        request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
        request.setSubsetOfAttributes([field], layer.fields())
        # Read whole first: a finding reads its cable again, and in an automatic transaction group whose layers
        # edit, that read started this one over, endlessly.
        for feat in list(layer.getFeatures(request)):
            if (layer.id(), feat.id()) in shared:
                continue  # B4's finding
            if (layer.id(), feat.id()) not in sums and _copied_cable(index, layer, feat.id(), slack_of, named):
                continue  # a copy's cable
            metres, loops = sums.get((layer.id(), feat.id()), (0.0, 0))
            raw = feat.attribute(field)
            stored = _as_number(raw, NULL)
            if _is_blank(raw, NULL):
                if not loops:
                    continue
                src = QT_TRANSLATE_NOOP(
                    'ValidationRules',
                    "{field} is empty but should equal the {count} slack loop(s) that name this cable ({expected})")
            elif stored is None or _disagrees(stored, metres, cfg):
                src = QT_TRANSLATE_NOOP(
                    'ValidationRules',
                    "{field} ({stored}) should equal the {count} slack loop(s) that name this cable ({expected})")
            else:
                continue
            hint = QT_TRANSLATE_NOOP(
                'ValidationRules',
                "FiberQ totals the cable again when one of its slack loops is added, deleted, given another length "
                "or moved to another cable and the slack layer is saved, except in a project that uses transaction "
                "groups. Or type the sum into {field}, and update total_len_m to match.")
            cable = layer.getFeature(feat.id())
            yield ValidationIssue(
                rule_id="D4", severity=Severity.WARNING, category=_CAT_DOMAIN,
                message=_safe_format(
                    QCoreApplication.translate('ValidationRules', src), src,
                    field=field, stored=_fmt(raw if stored is None else stored), count=loops,
                    expected=_fmt(metres)),
                layer_name=layer.name(), layer_id=layer.id(),
                feature_id=feat.id(), fiberq_uuid=_uuid_of(cable),
                where=_feature_xy(cable),
                details={"field": field, "stored": stored, "expected": metres, "loops": loops},
                fix_hint=_safe_format(QCoreApplication.translate('ValidationRules', hint), hint, field=field),
            )


# ---------------------------------------------------------------------------
# E1 -- CRS consistency
# ---------------------------------------------------------------------------

def _check_crs_consistency(ctx):
    """FiberQ layers should share one CRS, and a metric one where lengths matter."""
    # The project's own CRS, before the per-layer checks. Every rule here reads
    # the *layer* CRS, so an unset project CRS costs the existing data nothing --
    # but the canvas has no projection, so the next feature drawn is placed in an
    # undefined system and a basemap cannot line up with anything. Seen in the
    # field: QGIS 3.40 opening a project saved by QGIS 4.2 silently drops the
    # project CRS ("could not be completely loaded"), and nothing said so.
    # Only when there is something to place: a project with no FiberQ layers is
    # C2's finding, and adding a CRS warning to it is noise.
    project_crs = ctx.project.crs()
    if ctx.layers_for() and not (project_crs and project_crs.isValid()):
        src = QT_TRANSLATE_NOOP(
            'ValidationRules', "The project has no coordinate reference system set")
        yield ValidationIssue(
            rule_id="E1", severity=Severity.WARNING, category=_CAT_DOMAIN,
            message=QCoreApplication.translate('ValidationRules', src),
            fix_hint=QCoreApplication.translate(
                'ValidationRules',
                "Set it in Project -> Properties -> CRS, to the same system the "
                "layers use. Features drawn without one cannot be placed reliably."),
            details={"project_crs": "", "unset": True},
        )

    seen = {}
    for canonical, layers in ctx.layers_by_canonical.items():
        for layer in layers:
            crs = layer.crs()
            authid = (crs.authid() if crs and crs.isValid() else "") or "?"
            seen.setdefault(authid, []).append(layer.name())

            # Lengths are safe in a geographic CRS -- they are measured on the
            # ellipsoid. The snap tolerances are not: they are in map units, and
            # in a geographic CRS a map unit is a degree, so the default 5 reads
            # as roughly 550 km and A1/A2/A3 stop meaning anything.
            if crs and crs.isValid() and crs.isGeographic():
                src = QT_TRANSLATE_NOOP(
                    'ValidationRules',
                    "Layer uses a geographic CRS ({crs}), where the connectivity "
                    "tolerance is measured in degrees rather than metres")
                yield ValidationIssue(
                    rule_id="E1", severity=Severity.WARNING, category=_CAT_DOMAIN,
                    message=_safe_format(
                        QCoreApplication.translate('ValidationRules', src), src, crs=authid),
                    # The tolerance is not adjustable from the interface, so the
                    # hint names the one fix a user can actually make.
                    fix_hint=QCoreApplication.translate(
                        'ValidationRules',
                        "Reproject the project and its layers to a projected CRS, "
                        "ideally your national grid."),
                    layer_name=layer.name(), layer_id=layer.id(),
                    details={"crs": authid, "geographic": True},
                )

            if canonical in _STORED_LENGTH_FIELD and not _measures_metres(ctx, layer):
                src = QT_TRANSLATE_NOOP(
                    'ValidationRules',
                    "No ellipsoid could be resolved for {crs}, so lengths cannot be checked")
                yield ValidationIssue(
                    rule_id="E1", severity=Severity.WARNING, category=_CAT_DOMAIN,
                    message=_safe_format(
                        QCoreApplication.translate('ValidationRules', src), src, crs=authid),
                    layer_name=layer.name(), layer_id=layer.id(),
                    details={"crs": authid, "unmeasurable": True},
                )

    if len(seen) > 1:
        src = QT_TRANSLATE_NOOP('ValidationRules', "FiberQ layers do not all share one CRS: {list}")
        yield ValidationIssue(
            rule_id="E1", severity=Severity.WARNING, category=_CAT_DOMAIN,
            message=_safe_format(
                QCoreApplication.translate('ValidationRules', src), src,
                list=", ".join(sorted(seen))),
            details={"crs_list": sorted(seen), "layers_by_crs": seen},
        )


# ---------------------------------------------------------------------------
# E2 -- geometry health
# ---------------------------------------------------------------------------

def _check_geometry_validity(ctx):
    """Missing geometry is an error; degenerate or self-crossing shapes warn.

    Dispatches on the feature's *actual* geometry type, not the schema's declared
    one. Trusting the schema would call ``length()`` on a point (always 0) and
    report a phantom zero-length line whenever a layer's real geometry differs
    from its declaration.
    """
    from qgis.core import QgsWkbTypes

    for canonical, layers in ctx.layers_by_canonical.items():
        layer_schema = schema.get_layer_schema(canonical)
        expected = layer_schema.geometry if layer_schema else ""
        for layer in layers:
            for feat in layer.getFeatures():
                geom = feat.geometry()

                if geom is None or geom.isNull() or geom.isEmpty():
                    src = QT_TRANSLATE_NOOP('ValidationRules', "Feature has no geometry")
                    yield ValidationIssue(
                        rule_id="E2", severity=Severity.ERROR, category=_CAT_DOMAIN,
                        message=QCoreApplication.translate('ValidationRules', src),
                        layer_name=layer.name(), layer_id=layer.id(),
                        feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                        details={"expected_geometry": expected},
                    )
                    continue

                gtype = geom.type()
                if gtype == QgsWkbTypes.GeometryType.LineGeometry:
                    if geom.length() <= 0:
                        src = QT_TRANSLATE_NOOP('ValidationRules', "Line has zero length")
                    elif not geom.isSimple():
                        # A self-crossing LineString is OGC-valid, so
                        # isGeosValid() will not catch it -- isSimple() does.
                        src = QT_TRANSLATE_NOOP('ValidationRules', "Line crosses itself")
                    else:
                        continue
                elif gtype == QgsWkbTypes.GeometryType.PolygonGeometry:
                    if geom.area() <= 0:
                        src = QT_TRANSLATE_NOOP('ValidationRules', "Polygon has zero area")
                    elif not geom.isGeosValid():
                        src = QT_TRANSLATE_NOOP('ValidationRules', "Polygon boundary is self-intersecting")
                    else:
                        continue
                else:
                    continue

                yield ValidationIssue(
                    rule_id="E2", severity=Severity.WARNING, category=_CAT_DOMAIN,
                    message=QCoreApplication.translate('ValidationRules', src),
                    layer_name=layer.name(), layer_id=layer.id(),
                    feature_id=feat.id(), fiberq_uuid=_uuid_of(feat),
                    where=_feature_xy(feat),
                    details={"expected_geometry": expected},
                )


# ---------------------------------------------------------------------------
# Registry — [core] rules shipping in v1.4.0. Append as the engine grows;
# keep each rule independent (the runner continues past a failing one).
# ---------------------------------------------------------------------------

RULES = [
    ValidationRule(
        id="A1",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Cable endpoints are connected"),
        category=_CAT_TOPOLOGY,
        default_severity=Severity.WARNING,
        check=_check_cable_dangles,
        applies_to=_CABLE_LAYERS,
    ),
    ValidationRule(
        id="A2",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Cable endpoints are not near-misses"),
        category=_CAT_TOPOLOGY,
        default_severity=Severity.INFO,
        check=_check_near_miss,
        applies_to=_CABLE_LAYERS,
    ),
    ValidationRule(
        id="A3",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Elements are attached to the network"),
        category=_CAT_TOPOLOGY,
        default_severity=Severity.WARNING,
        check=_check_orphan_elements,
        applies_to=_NODE_LAYERS,
    ),
    ValidationRule(
        id="B1",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Optical slack references an existing cable"),
        category=_CAT_REFERENTIAL,
        default_severity=Severity.ERROR,
        check=_fk_checker("Optical slack", "B1"),
        applies_to=("Optical slack",),
    ),
    ValidationRule(
        id="B2",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Fiber break references an existing cable"),
        category=_CAT_REFERENTIAL,
        default_severity=Severity.ERROR,
        check=_fk_checker("Fiber break", "B2"),
        applies_to=("Fiber break",),
    ),
    ValidationRule(
        id="B3",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Cable references are spatially coherent"),
        category=_CAT_REFERENTIAL,
        default_severity=Severity.WARNING,
        check=_check_fk_spatial,
        applies_to=_FK_LAYERS,
    ),
    ValidationRule(
        id="B4",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Feature identity present and unique"),
        category=_CAT_IDENTITY,
        default_severity=Severity.ERROR,
        check=_check_identity,
    ),
    ValidationRule(
        id="C1",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Required attributes present"),
        category=_CAT_COMPLETENESS,
        default_severity=Severity.WARNING,
        check=_check_required_fields,
    ),
    ValidationRule(
        id="C2",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Project contains FiberQ layers"),
        category=_CAT_COMPLETENESS,
        default_severity=Severity.WARNING,
        check=_check_project_has_layers,
    ),
    ValidationRule(
        id="D1",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Attribute values within allowed domain"),
        category=_CAT_DOMAIN,
        default_severity=Severity.WARNING,
        check=_check_enum_conformance,
    ),
    ValidationRule(
        id="D2",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Numeric attributes within plausible ranges"),
        category=_CAT_DOMAIN,
        default_severity=Severity.WARNING,
        check=_check_numeric_ranges,
    ),
    ValidationRule(
        id="D3",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Stored lengths agree with geometry"),
        category=_CAT_DOMAIN,
        default_severity=Severity.WARNING,
        check=_check_length_coherence,
        applies_to=tuple(_STORED_LENGTH_FIELD),
    ),
    ValidationRule(
        id="D4",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Cable slack totals agree with their slack loops"),
        category=_CAT_DOMAIN,
        default_severity=Severity.WARNING,
        check=_check_slack_totals,
        applies_to=_CABLE_LAYERS,
    ),
    ValidationRule(
        id="E1",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Coordinate reference systems are consistent"),
        category=_CAT_DOMAIN,
        default_severity=Severity.WARNING,
        check=_check_crs_consistency,
    ),
    ValidationRule(
        id="E2",
        title=QT_TRANSLATE_NOOP('ValidationRules', "Geometries are present and well formed"),
        category=_CAT_DOMAIN,
        default_severity=Severity.ERROR,
        check=_check_geometry_validity,
    ),
]
