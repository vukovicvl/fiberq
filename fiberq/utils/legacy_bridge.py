"""
Legacy bridge module (Phase 2.1).

This module centralizes legacy globals that were previously injected into
`extracted_classes` at runtime from `main_plugin.py`.

In Phase 2.1 we add this module without changing behavior elsewhere.
Later phases will switch `extracted_classes.py` to import from here directly.
"""
from __future__ import annotations

from qgis.PyQt.QtCore import QSettings
from .compat import FieldType, new_field
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QMessageBox

from qgis.core import (
    QgsFillSymbol,
    QgsLinePatternFillSymbolLayer,
    QgsPalLayerSettings,
    QgsProject,
    QgsSimpleFillSymbolLayer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsUnitTypes,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
    QgsWkbTypes,
)

# Phase 5.2: Logging
from ..core import feature_links
from .logger import get_logger
logger = get_logger(__name__)

_FIBERQ_LANG_KEY = "FiberQ/lang"


def _get_lang():
    try:
        if QSettings is None:
            return "en"
        return QSettings().value(_FIBERQ_LANG_KEY, "en")
    except Exception:
        return "en"


def _fiberq_translate(text: str, lang: str) -> str:
    if not isinstance(text, str):
        return text
    text = text.strip()
    # Static phrase map
    sr2en = {
        'Publish to PostGIS': 'Publish to PostGIS',
        'Završna rezerva (prečica)': 'End slack (shortcut)',
        'Razgrani cables (offset)': 'Separate cables (offset)',
        'Show shortcuts': 'Show shortcuts',
        'BOM report (XLSX/CSV)': 'BOM report (XLSX/CSV)',
        'Cable laying': 'Cable laying',
        'Underground': 'Underground',
        'Aerial': 'Aerial', 'Main': 'Main',
        'Distribution': 'Distribution',
        'Drop': 'Drop',

        'Place extension': 'Place extension',
        'Drawings': 'Drawings',
        'Attach drawing': 'Attach drawing',
        'Open drawing (by click)': 'Open drawing (by click)',
        'Open FiberQ web': 'Open FiberQ web',
        'Selection': 'Selection',
        'Delete selected': 'Delete selected',
        'Duct infrastructure': 'Duct infrastructure',
        'Place manholes': 'Place manholes',
        'Place PE duct': 'Place PE duct',
        'Place transition duct': 'Place transition duct',
        'Import points': 'Import points',
        'Locator': 'Locator',
        'Hide locator': 'Hide locator',
        'Relations': 'Relations',
        'Latent elements list': 'Latent elements list',
        'Cut infrastructure': 'Cut infrastructure',
        'Fiber break': 'Fiber break',
        'Color catalog': 'Color catalog',
        'Save all layers to GeoPackage': 'Save all layers to GeoPackage',
        'Auto-save to GeoPackage': 'Auto-save to GeoPackage',
        'Optical schematic view': 'Optical schematic view',
        'Optical slack': 'Optical slack',
        'Add end slack (interactive)': 'Add end slack (interactive)',
        'Add thru slack (interactive)': 'Add thru slack (interactive)',
        'End slack at ends of selected cables': 'End slack at ends of selected cables',
        'Preview and export per-layer and summary': 'Preview and export per-layer and summary',
        'Export (.xlsx / .csv)': 'Export (.xlsx / .csv)',
        'By Layers': 'By Layers',
        'Summary': 'Summary',
        'Move element': 'Move elements',
        'Import image to element': 'Attach image to element',
        'Open image (by click)': 'Open image (by click)',
        'Kreiranje Rejona': 'Create region',
        'Kreiraj rejon': 'Create region',
        'Rejon': 'Region',
        'Nacrtaj region ručno': 'Draw region (manual)',
        'Nacrtaj region rucno': 'Draw region (manual)',

    }
    en2sr = {v: k for k, v in sr2en.items()}
    # Simple prefix rules
    if lang == 'en':
        if text.startswith('Place '):
            return 'Place ' + text[len('Place '):]
        return sr2en.get(text, text)
    else:
        if text.startswith('Place '):
            return 'Place ' + text[len('Place '):]
        return en2sr.get(text, text)


def _map_icon_path(filename: str) -> str:
    import os as _os_mod2
    try:
        base = _os_mod2.path.dirname(_os_mod2.path.dirname(__file__))  # plugin root
        return _os_mod2.path.join(base, 'resources', 'map_icons', filename)
    except Exception:
        return filename


def _normalize_name(s: str) -> str:
    try:
        import unicodedata
        import re
        s = unicodedata.normalize("NFD", s)
        s = "".join(c for c in s if unicodedata.category(c) != "Mn")
        s = s.lower()
        s = re.sub(r"[^a-z0-9_]+", "_", s)
        return s.strip("_")
    except Exception:
        return s


def _default_fields_for(layer_name: str):
    """Return a list of (key, label, kind, default, options) for the dialog.
    kind: 'text' | 'int' | 'double' | 'enum' | 'year'
    """
    # Delegates to the canonical schema (single source of truth, WP1a).
    from ..models.schema import get_default_fields_for_layer as _schema_fields
    return _schema_fields(layer_name)


def _apply_element_aliases(layer):
    """Apply English field aliases to element layers (ODF, OTB, TB, etc.).

    Delegates to utils.field_aliases module.
    """
    from .field_aliases import apply_element_aliases
    apply_element_aliases(layer)


def _apply_fixed_text_label(layer, field_name='naziv', size_mu=8.0, yoff_mu=5.0):
    # Make labels fixed-size in screen millimeters, with a small offset above the point.
    # Similar to the OKNA style to avoid labels growing when zooming out.
    try:
        s = QgsPalLayerSettings()
        s.fieldName = field_name
        s.enabled = True
        # Prefer OverPoint with a small mm offset (robust for various QGIS versions)
        try:
            s.placement = getattr(QgsPalLayerSettings, 'OverPoint', s.placement)
        except Exception as e:
            logger.debug(f"Error in _apply_fixed_text_label: {e}")
        try:
            s.xOffset = 0.0
            s.yOffset = float(yoff_mu)
            s.offsetUnits = QgsUnitTypes.RenderUnit.RenderMapUnits
        except Exception as e:
            logger.debug(f"Error in _apply_fixed_text_label: {e}")

        tf = QgsTextFormat()
        try:
            tf.setSize(float(size_mu))
            tf.setSizeUnit(QgsUnitTypes.RenderUnit.RenderMapUnits)
        except Exception as e:
            logger.debug(f"Error in _apply_fixed_text_label: {e}")

        try:
            buf = QgsTextBufferSettings()
            buf.setEnabled(True)
            buf.setSize(0.8)
            buf.setColor(QColor(255, 255, 255))
            tf.setBuffer(buf)
        except Exception as e:
            logger.debug(f"Error in _apply_fixed_text_label: {e}")

        try:
            s.setFormat(tf)
        except Exception as e:
            logger.debug(f"Error in _apply_fixed_text_label: {e}")

        layer.setLabeling(QgsVectorLayerSimpleLabeling(s))
        layer.setLabelsEnabled(True)
        layer.triggerRepaint()
    except Exception as e:
        # Do not crash the plugin if labeling fails on some older QGIS.
        logger.debug(f"Could not apply fixed text label: {e}")


ELEMENT_DEFS = [
    {"name": "ODF", "symbol": {"svg_path": _map_icon_path("map_odf.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "TB", "symbol": {"svg_path": _map_icon_path("map_tb.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Patch panel", "symbol": {"svg_path": _map_icon_path("map_patch_panel.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "OTB", "symbol": {"svg_path": _map_icon_path("map_otb.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Indoor OTB", "symbol": {"svg_path": _map_icon_path("map_place_otb_indoor.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Outdoor OTB", "symbol": {"svg_path": _map_icon_path("map_place_otb_outdoor.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Pole OTB", "symbol": {"svg_path": _map_icon_path("map_place_otb_pole.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "TO", "symbol": {"svg_path": _map_icon_path("map_place_to.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Indoor TO", "symbol": {"svg_path": _map_icon_path("map_place_to_indoor.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Outdoor TO", "symbol": {"svg_path": _map_icon_path("map_place_to_outdoor.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Pole TO", "symbol": {"svg_path": _map_icon_path("map_place_to_pole.svg"), "size": "10", "size_unit": "MapUnit"}},
    {"name": "Joint Closure TO", "symbol": {"svg_path": _map_icon_path("map_place_to_joint_closure.svg"), "size": "10", "size_unit": "MapUnit"}},
]

NASTAVAK_DEF = {"name": "Joint Closures", "symbol": {"name": "diamond", "color": "red", "size": "5", "size_unit": "MapUnit"}}
# === UI GROUPS (modular menus/buttons) ===


def _img_key(layer, fid):
    """The pre-1.6.0 per-feature key. Kept for the tests that pin the fallback."""
    return f"image_map/{layer.id()}/{int(fid)}"


def _img_get(layer, fid):
    """The picture attached to one feature, or ``''``.

    U9: through core.feature_links, which stores the links in one JSON entry.
    The old per-feature key ended in the feature id, and QGIS 3 cannot write a
    key segment that starts with a digit -- so every picture link was dropped
    at save. feature_links still reads the old key (both scopes) and migrates
    what it finds.
    """
    try:
        return feature_links.link_get(feature_links.IMAGES, layer.id(), fid)
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning(f"Could not read the picture link: {exc}")
        return ""


def _img_set(layer, fid, path):
    """Attach a picture to one feature, or clear it when ``path`` is empty."""
    try:
        feature_links.link_set(feature_links.IMAGES, layer.id(), fid, path or "")
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning(f"Could not store the picture link: {exc}")


def _set_objects_layer_alias(layer):
    """Set the objects layer display name to 'Objects'.

    Delegates to utils.field_aliases module.
    """
    # QGIS has no API for a layer-tree label that differs from the layer
    # name; see utils/field_aliases. Kept as a no-op for the legacy bridge's
    # callers, which are generated code paths.
    return None


def _apply_objects_field_aliases(layer):
    """Apply English field aliases to an objects layer.

    Delegates to utils.field_aliases module.
    """
    from .field_aliases import apply_objects_field_aliases
    apply_objects_field_aliases(layer)


def is_name_like(name, names) -> bool:
    """True when ``name`` is one of ``names``, or a name the schema takes for
    the same layer as one of them (``models.schema.canonical_layer_name``:
    "Nastavci" for Joint Closures, "Patch Panel" for Patch panel).

    WP5-FU-37. :func:`find_layer_like` puts a new or moved element into a
    layer under such a name, so the checks that ask whether a layer holds
    elements (Lay cable's two ends, Change element type, Smart selection,
    Draw route's snapping) take it as well. A name the schema takes for a
    layer outside ``names`` (an optical slack or fiber break layer) is still
    refused.
    """
    if name in names:
        return True
    from ..models.schema import canonical_layer_name
    canonical = canonical_layer_name(name)
    return canonical is not None and any(canonical_layer_name(other) == canonical for other in names)


def _keeps_its_features(layer) -> bool:
    """True when ``layer`` is saved in a file or a database whose provider can
    add features: not a memory layer, and not one its provider cannot write
    (delimited text, a file without write permission). A layer the project
    only flags read-only still counts: writing into it is refused with a
    message, so nothing is lost."""
    if layer.providerType() == "memory":
        return False
    provider = layer.dataProvider()
    return provider is not None and bool(provider.capabilities() & provider.Capability.AddFeatures)


def find_layer_like(name: str, geometry_type):
    """The project's layer of ``geometry_type`` that holds what ``name`` names, or None.

    WP5-FU-37. The layer named ``name``, or one under a name the schema takes
    for the same layer (``models.schema.canonical_layer_name``: "Nastavci" for
    Joint Closures, "Patch Panel" for Patch panel, "Service area" and "Rejon"
    for Service Area, "Objekti" for Objects). The geometry is matched by type,
    as every other ensure function matches it, so polygons with Z or M, or
    curved ones, are polygons too. When several qualify, a layer saved in a
    file or a database whose provider can add features comes first, then the
    layer named ``name``, then the order of ``QgsProject.mapLayers()``.

    The ensure functions and the placement tool looked for exact names (and
    the Objects functions for four polygon types), although Place Joint
    Closure, validation and the interchange format read these layers through
    the schema. A project holding the type under such a name got a second,
    memory layer beside it; Change element type then moved the element into
    that memory layer, out of the project's file. A project saved after that
    keeps the memory layer, empty, beside its own: an exact name alone would
    keep choosing it.
    """
    from ..models.schema import canonical_layer_name
    canonical = canonical_layer_name(name)
    best, best_rank = None, None
    for layer in QgsProject.instance().mapLayers().values():
        if not isinstance(layer, QgsVectorLayer) or layer.geometryType() != geometry_type:
            continue
        exact = layer.name() == name
        if not exact and (canonical is None or canonical_layer_name(layer.name()) != canonical):
            continue
        rank = (not _keeps_its_features(layer), not exact)
        if best is None or rank < best_rank:
            best, best_rank = layer, rank
    return best


def _ensure_region_layer(core):
    """
    Ensure a polygon layer for service areas exists.

    Interno smo ranije koristili ime 'Rejon', ali korisniku prikazujemo 'Service Area'.
    """
    try:
        proj = QgsProject.instance()

        # 1) Find existing layer: 'Service Area', or a name the schema takes
        #    for it ('Service area', 'Rejon'), as a polygon layer (WP5-FU-37)
        lyr = find_layer_like('Service Area', QgsWkbTypes.GeometryType.PolygonGeometry)
        if lyr is not None:
            # If old name 'Rejon', rename so user sees 'Service Area'
            if lyr.name() == 'Rejon':
                try:
                    lyr.setName('Service Area')
                except Exception as e:
                    logger.debug(f"Error in _ensure_region_layer: {e}")
            # False where the column cannot be added (reason logged).
            from .uuid_utils import ensure_uuid_field
            ensure_uuid_field(lyr)
            return lyr

        # 2) If doesn't exist – create new layer named 'Service Area'
        crs = proj.crs().authid() if proj and proj.crs().isValid() else 'EPSG:3857'
        region = QgsVectorLayer(f'Polygon?crs={crs}', 'Service Area', 'memory')
        pr = region.dataProvider()
        pr.addAttributes([
            new_field('name', FieldType.String),
            new_field('created_at', FieldType.String),
            new_field('area_m2', FieldType.Double),
            new_field('perim_m', FieldType.Double),
            new_field('count', FieldType.Int),
        ])
        region.updateFields()

        # WP1b identity invariant: ensure the fiberq_uuid column exists on the
        # freshly created Service Area layer.
        from .uuid_utils import ensure_uuid_field
        ensure_uuid_field(region)

        # Simple semi-transparent style
        try:
            sym = region.renderer().symbol()
            sym.setOpacity(0.25)
        except Exception as e:
            logger.debug(f"Error in _ensure_region_layer: {e}")

        proj.addMapLayer(region)
        return region

    except Exception as e:
        try:
            QMessageBox.critical(core.iface.mainWindow(), 'Service Area', f'Error creating layer: {e}')
        except Exception as e:
            logger.debug(f"Error in _ensure_region_layer: {e}")
        return None


def _ensure_objects_layer(core):
    """Create / return polygon layer 'Objects' with standard fields."""
    try:
        prj = QgsProject.instance()

        # 1) If layer exists - "Objects", or a name the schema takes for it
        #    ("Objekti"), with polygons of any kind (WP5-FU-37)
        lyr = find_layer_like("Objects", QgsWkbTypes.GeometryType.PolygonGeometry)
        if lyr is not None:
            _apply_objects_field_aliases(lyr)
            _set_objects_layer_alias(lyr)
            # False where the column cannot be added (reason logged).
            from .uuid_utils import ensure_uuid_field
            ensure_uuid_field(lyr)
            return lyr

        # 2) If doesn't exist – create new layer named "Objects"
        crs = core.iface.mapCanvas().mapSettings().destinationCrs().authid()
        layer = QgsVectorLayer(f"Polygon?crs={crs}", "Objects", "memory")
        pr = layer.dataProvider()
        pr.addAttributes([
            new_field("tip", FieldType.String),
            new_field("spratova", FieldType.Int),
            new_field("podzemnih", FieldType.Int),
            new_field("ulica", FieldType.String),
            new_field("broj", FieldType.String),
            new_field("naziv", FieldType.String),
            new_field("napomena", FieldType.String),
        ])
        layer.updateFields()

        # WP1b identity invariant: ensure the fiberq_uuid column exists on the
        # freshly created Objects layer.
        from .uuid_utils import ensure_uuid_field
        ensure_uuid_field(layer)

        prj.addMapLayer(layer)
        _stylize_objects_layer(layer)

        # English aliases + layer name display
        _apply_objects_field_aliases(layer)
        _set_objects_layer_alias(layer)

        return layer
    except Exception:
        return None


def _stylize_objects_layer(layer):
    """Apply black solid outline + diagonal hatch inside (DWG-like). Delegates to StyleManager."""
    # Phase 7: Delegate to StyleManager
    try:
        from .core.style_manager import stylize_objects_layer as sm_stylize
        sm_stylize(layer)
        return
    except Exception as e:
        logger.debug(f"Error in _stylize_objects_layer: {e}")

    # Fallback: inline implementation
    try:
        simple = QgsSimpleFillSymbolLayer()
        simple.setFillColor(QColor(0, 0, 0, 0))
        simple.setStrokeColor(QColor(0, 0, 0))
        simple.setStrokeWidth(0.8)
        simple.setStrokeWidthUnit(QgsUnitTypes.RenderUnit.RenderMillimeters)

        hatch = QgsLinePatternFillSymbolLayer()
        try:
            try:
                hatch.setLineAngle(60.0)
            except Exception:
                try:
                    hatch.setAngle(60.0)
                except Exception as e:
                    logger.debug(f"Error in _stylize_objects_layer: {e}")
        except Exception as e:
            logger.debug(f"Error in _stylize_objects_layer: {e}")
        hatch.setDistance(2.2)
        hatch.setDistanceUnit(QgsUnitTypes.RenderUnit.RenderMillimeters)
        try:
            sub = hatch.subSymbol()
            if sub and sub.symbolLayerCount() > 0:
                sl = sub.symbolLayer(0)
                try:
                    sl.setColor(QColor(0, 0, 0))
                except Exception as e:
                    logger.debug(f"Could not set hatch color: {e}")
                try:
                    sl.setWidth(0.3)
                    sl.setWidthUnit(QgsUnitTypes.RenderUnit.RenderMillimeters)
                except Exception as e:
                    logger.debug(f"Error in _stylize_objects_layer: {e}")
        except Exception as e:
            logger.debug(f"Error in _stylize_objects_layer: {e}")

        sym = QgsFillSymbol()
        try:
            sym.deleteSymbolLayer(0)
        except Exception as e:
            logger.debug(f"Could not delete symbol layer: {e}")
        sym.appendSymbolLayer(hatch)
        sym.appendSymbolLayer(simple)

        from qgis.core import QgsSingleSymbolRenderer
        renderer = QgsSingleSymbolRenderer(sym)
        layer.setRenderer(renderer)
        layer.triggerRepaint()
    except Exception as e:
        logger.debug(f"Error in _stylize_objects_layer: {e}")


RELACIJE_KATEGORIJE = [
    "Main",
    "Local",
    "International",
    "Metro network",
    "Regional",
]
