# pyright: reportMissingImports=false, reportMissingModuleSource=false
"""FiberQ Cable Manager.

This module provides cable management functionality:
- Styling cable layers
- Laying cables along routes
- Branch offset visualization
- Listing all cables

Phase 5.2: Added logging infrastructure
"""

from typing import List, Dict, Any, Tuple

from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from ..utils.compat import FieldType, new_field
from qgis.PyQt.QtWidgets import QMessageBox, QDialog
from qgis.PyQt.QtGui import QColor

from qgis.core import (
    QgsProject,
    QgsVectorLayer,
    QgsFeature,
    QgsFeatureRequest,
    QgsGeometry,
    QgsPointXY,
    QgsWkbTypes,
    QgsSymbol,
    QgsSimpleLineSymbolLayer,
    QgsCategorizedSymbolRenderer,
    QgsRendererCategory,
    QgsUnitTypes,
    QgsVectorLayerSimpleLabeling,
    QgsPalLayerSettings,
    QgsTextFormat,
    QgsTextBufferSettings,
    QgsProperty,
    QgsSymbolLayer,
)

# Phase 5.2: Logging
from . import interchange_fields as fm
from . import link_entries
from ..i18n import safe_format
from ..models.schema import total_fibers_of
from ..utils.errors import OperationErrors, add_columns, check_commit, commit_and_take_ids, describe
from ..utils.geometry import line_parts
from ..utils.logger import get_logger
from ..utils.measure import ground_length
from ..utils.geopackage import rows_near, table_facts
from ..utils.spatial import box_around, indexable_box
logger = get_logger(__name__)

#: WP4 4.2 item R8. The cable-laying strings, in the FiberQCables context.
_LAY_TITLE = QT_TRANSLATE_NOOP('FiberQCables', "Lay cable")
_LAID = QT_TRANSLATE_NOOP('FiberQCables', "Cable has been laid along the route!")
_LAID_UNSAVED = QT_TRANSLATE_NOOP(
    'FiberQCables',
    "The cable layer was already in edit mode, so this cable is not saved yet. Use Layer > Save"
    " Layer Edits when you are ready.")
_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQCables', "the cable layer refused the new cable, so nothing was laid")
_NOT_EDITABLE = QT_TRANSLATE_NOOP(
    'FiberQCables', "the cable layer could not be opened for editing, so nothing was laid")
_NO_LENGTH = QT_TRANSLATE_NOOP(
    'FiberQCables',
    "the cable layer has no {columns} column, so this cable was laid without its length recorded")
_MISSING_COLUMNS = QT_TRANSLATE_NOOP(
    'FiberQCables',
    "Cable layer '{layer}' is missing fields ({columns}). Add them in the database schema.")
_BRANCH_TITLE = QT_TRANSLATE_NOOP('FiberQCables', "Branch cables")
_BRANCH_NOT_EDITABLE = QT_TRANSLATE_NOOP(
    'FiberQCables', "the cable layer could not be opened for editing, so no branch index was written")
_BRANCH_REFUSED = QT_TRANSLATE_NOOP(
    'FiberQCables', "{count} cable(s) would not take their branch index")

# Phase 0.1: UUID support for FiberQ Designer
from ..utils.uuid_utils import FIBERQ_UUID_FIELD, bind_carriers, generate_uuid  # noqa: E402


class CableManager:
    """Manager for cable operations."""

    def __init__(self, iface, style_manager=None, data_manager=None, route_manager=None):
        """
        Initialize CableManager.

        Args:
            iface: QGIS interface
            style_manager: Optional StyleManager instance
            data_manager: Optional DataManager instance
            route_manager: Optional RouteManager instance
        """
        self.iface = iface
        self.style_manager = style_manager
        self.data_manager = data_manager
        self.route_manager = route_manager

        # State for cable type selection
        self.selected_cable_type = None
        self.selected_cable_subtype = None

    # -------------------------------------------------------------------------
    # Layer alias methods
    # -------------------------------------------------------------------------

    def apply_cable_field_aliases(self, layer: QgsVectorLayer) -> None:
        """Apply English field aliases to a cable layer."""
        try:
            from ..utils.field_aliases import apply_cable_field_aliases
            apply_cable_field_aliases(layer, migrate_values=True)
        except Exception as e:
            logger.debug(f"Error in CableManager.apply_cable_field_aliases: {e}")

    def set_cable_layer_alias(self, layer: QgsVectorLayer) -> None:
        """Set English layer names for cable layers."""
        if layer is None:
            return
        try:
            name = layer.name() or ""
            if name in ("Kablovi_podzemni", "Underground cables"):
                layer.setName("Underground cables")
            elif name in ("Kablovi_vazdusni", "Aerial cables"):
                layer.setName("Aerial cables")
        except Exception as e:
            logger.debug(f"Error in CableManager.set_cable_layer_alias: {e}")

    # -------------------------------------------------------------------------
    # Cable Label Expression (Phase 1.4)
    # -------------------------------------------------------------------------

    def get_cable_label_expression(self) -> str:
        """
        Get the QGIS expression for cable labels.

        Returns a label showing:
        - Line 1: Length in meters (from total_len_m or duzina_m or geometry)
        - Line 2: Cable type (Optical/Copper) + fiber count

        Fiber count logic:
        - If tubes (broj_cevcica) > 0 OR fibers (broj_vlakana) > 0: Show "tubes×fibers"
        - Else if tip_kabla contains a number followed by 'F': Extract and show as "Xf"
        - Else: Show nothing

        Examples:
        - tubes=2, fibers=12 → "2x12"
        - tubes=0, fibers=0, tip_kabla="Optical – 48F" → "48f"
        - tubes=0, fibers=0, tip_kabla="" → ""

        Returns:
            QGIS expression string for cable labels
        """
        return (
            "concat("
            # Line 1: Length in meters
            "format_number(coalesce(\"total_len_m\", \"duzina_m\", length($geometry)), 0), ' m', '\\n', "
            # Line 2: Cable type
            "CASE "
            " WHEN lower(coalesce(\"tip\", '')) LIKE 'optick%' THEN 'Optical' "
            " WHEN lower(coalesce(\"tip\", '')) LIKE 'bakarn%' THEN 'Copper' "
            " WHEN coalesce(\"tip\", '') != '' THEN \"tip\" "
            " ELSE '' "
            "END, ' ', "
            # Fiber count - smart logic
            "CASE "
            # Priority 1: If tubes or fibers are explicitly set (non-zero), use tubes×fibers
            " WHEN coalesce(\"broj_cevcica\", 0) > 0 OR coalesce(\"broj_vlakana\", 0) > 0 "
            "  THEN concat(coalesce(\"broj_cevcica\", 0), 'x', coalesce(\"broj_vlakana\", 0)) "
            # Priority 2: Extract fiber count from tip_kabla (e.g., "Optical – 48F" → "48f")
            " WHEN coalesce(\"tip_kabla\", '') LIKE '%F' OR coalesce(\"tip_kabla\", '') LIKE '%f' "
            "  THEN concat(regexp_substr(coalesce(\"tip_kabla\", ''), '(\\\\d+)[Ff]'), 'f') "
            # Priority 3: Check for pattern like "48F" anywhere in tip_kabla
            " WHEN regexp_match(coalesce(\"tip_kabla\", ''), '\\\\d+[Ff]') "
            "  THEN concat(regexp_substr(coalesce(\"tip_kabla\", ''), '(\\\\d+)[Ff]'), 'f') "
            # Fallback: Empty string
            " ELSE '' "
            "END"
            ")"
        )

    def get_cable_fiber_label(self, feature) -> str:
        """
        Get fiber count label for a single cable feature (Python method).

        This is the Python equivalent of the expression logic, useful for
        programmatic access to cable labels.

        Args:
            feature: QgsFeature or dict-like object with cable attributes

        Returns:
            Fiber count label string (e.g., "2x12", "48f", or "")
        """
        import re

        # Get attribute values (handle both QgsFeature and dict)
        def get_attr(name, default=None):
            try:
                if hasattr(feature, 'attribute'):
                    val = feature.attribute(name)
                    return val if val is not None else default
                elif hasattr(feature, 'get'):
                    return feature.get(name, default)
                elif hasattr(feature, '__getitem__'):
                    try:
                        return feature[name] if feature[name] is not None else default
                    except (KeyError, IndexError):
                        return default
                return default
            except Exception:
                return default

        tubes = get_attr('broj_cevcica', 0) or 0
        fibers = get_attr('broj_vlakana', 0) or 0
        cable_type = get_attr('tip_kabla', '') or ''

        # Priority 1: Use explicit tube/fiber counts if set
        if tubes > 0 or fibers > 0:
            return f"{tubes}x{fibers}"

        # Priority 2: Extract fiber count from cable_type string
        if cable_type:
            match = re.search(r'(\d+)[Ff]', cable_type)
            if match:
                return f"{match.group(1)}f"

        return ""

    # -------------------------------------------------------------------------
    # Styling
    # -------------------------------------------------------------------------

    def stylize_cable_layer(self, cables_layer: QgsVectorLayer) -> None:
        """Apply cable layer style."""
        # Try StyleManager first
        if self.style_manager:
            try:
                self.style_manager.stylize_cable_layer(cables_layer)
                try:
                    self.apply_cable_field_aliases(cables_layer)
                    self.set_cable_layer_alias(cables_layer)
                except Exception as e:
                    logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")
                return
            except Exception as e:
                logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")

        # Fallback: inline implementation
        base_width = 0.8
        base_unit = QgsUnitTypes.RenderUnit.RenderMetersInMapUnits
        try:
            route_layer = next(
                (
                    lyr for lyr in QgsProject.instance().mapLayers().values()
                    if lyr.name().lower().strip() in ("trasa", "route")
                    and lyr.geometryType() == QgsWkbTypes.GeometryType.LineGeometry  # noqa: W503
                ),
                None
            )
            if route_layer and route_layer.renderer() and route_layer.renderer().symbol():
                sl = route_layer.renderer().symbol().symbolLayer(0)
                if hasattr(sl, "width"):
                    base_width = sl.width()
                if hasattr(sl, "widthUnit"):
                    base_unit = sl.widthUnit()
        except Exception as e:
            logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")
        cable_width = max(base_width * 1.6, base_width + 0.6)

        name_l = cables_layer.name().lower()
        is_podzemni = "podzem" in name_l or "underground" in name_l

        COLOR_GLAVNI = QColor(0, 51, 153)
        COLOR_DISTR = QColor(204, 0, 0)
        COLOR_RAZV = QColor(165, 42, 42)

        label_map = {
            "glavni": "Backbone",
            "distributivni": "Distribution",
            "razvodni": "Drop",
        }

        categories = []
        for value, color in [
            ("glavni", COLOR_GLAVNI),
            ("distributivni", COLOR_DISTR),
            ("razvodni", COLOR_RAZV),
        ]:
            sym = QgsSymbol.defaultSymbol(cables_layer.geometryType())
            try:
                if sym.symbolLayerCount() > 0:
                    sym.deleteSymbolLayer(0)
            except Exception as e:
                logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")

            ln = QgsSimpleLineSymbolLayer()
            ln.setColor(color)
            ln.setWidth(cable_width)
            ln.setWidthUnit(base_unit)
            ln.setPenStyle(Qt.PenStyle.DashLine if is_podzemni else Qt.PenStyle.SolidLine)
            sym.appendSymbolLayer(ln)

            label = label_map.get(value, value.capitalize())
            categories.append(QgsRendererCategory(value, sym, label))

        cables_layer.setRenderer(QgsCategorizedSymbolRenderer('podtip', categories))

        try:
            s = QgsPalLayerSettings()
            # Phase 1.4: Improved cable label logic
            # - Shows length in meters
            # - Shows cable type (Optical/Copper)
            # - Smart fiber count: tubes×fibers when set, or extract from tip_kabla (e.g., "48F" → "48f")
            s.fieldName = self.get_cable_label_expression()

            s.isExpression = True
            try:
                if hasattr(QgsPalLayerSettings, 'LinePlacement') and hasattr(QgsPalLayerSettings.LinePlacement, 'AboveLine'):
                    s.placement = QgsPalLayerSettings.LinePlacement.AboveLine
                elif hasattr(QgsPalLayerSettings, 'Line'):
                    s.placement = QgsPalLayerSettings.Placement.Line
            except Exception as e:
                logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")

            tf = QgsTextFormat()
            tf.setSize(9)
            tf.setColor(QColor(200, 0, 0))
            buf = QgsTextBufferSettings()
            buf.setEnabled(True)
            buf.setSize(0.8)
            buf.setColor(QColor(255, 255, 255))
            tf.setBuffer(buf)
            s.setFormat(tf)

            cables_layer.setLabeling(QgsVectorLayerSimpleLabeling(s))
            cables_layer.setLabelsEnabled(True)
        except Exception as e:
            logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")

        try:
            self.apply_cable_field_aliases(cables_layer)
            self.set_cable_layer_alias(cables_layer)
        except Exception as e:
            logger.debug(f"Error in CableManager.stylize_cable_layer: {e}")

        cables_layer.triggerRepaint()

    # -------------------------------------------------------------------------
    # Branch offset methods
    # -------------------------------------------------------------------------

    def ensure_branch_index_field(self, layer: QgsVectorLayer, errors=None) -> bool:
        """Ensure layer has INT field 'branch_index'. True when it has.

        Typed and straight to the provider (``utils.errors.add_columns``): the
        untyped add was refused by every PostgreSQL table, made a SpatiaLite
        column that read its numbers back as text, and its answer was thrown
        away -- so the indices were then written to a column that was not
        there. A refusal goes to ``errors``; ``None`` builds a collector of its
        own and reports before returning.
        """
        if layer.fields().indexFromName("branch_index") != -1:
            return True
        own_errors = errors is None
        if own_errors:
            errors = OperationErrors(
                QCoreApplication.translate('FiberQCables', _BRANCH_TITLE), self.iface)
        try:
            return add_columns(layer, [new_field("branch_index", FieldType.Int)], errors)
        finally:
            if own_errors:
                errors.report()

    def compute_branch_indices_for_layer(self, layer: QgsVectorLayer, tol_m: float = 0.3,
                                         errors=None) -> Tuple[int, int]:
        """
        Assign branch_index for cables with same endpoints (direction-independent).

        Args:
            layer: Cable layer
            tol_m: Tolerance for grouping in meters
            errors: The :class:`OperationErrors` to report into. ``None`` builds
                a collector of its own and reports before returning.

        Returns:
            Tuple of (groups_count, updated_count). ``updated_count`` counts
            only values that were saved: the edit session, every
            changeAttributeValue and the commit used to be unchecked, so a
            read-only layer came back "updated cables: 2" with nothing written.
        """
        own_errors = errors is None
        if own_errors:
            errors = OperationErrors(
                QCoreApplication.translate('FiberQCables', _BRANCH_TITLE), self.iface)
        try:
            return self._write_branch_indices(layer, tol_m, errors)
        finally:
            if own_errors:
                errors.report()

    def _write_branch_indices(self, layer, tol_m, errors) -> Tuple[int, int]:
        """The body of :meth:`compute_branch_indices_for_layer`, with a collector."""
        if layer is None or layer.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
            return 0, 0

        tol_units = float(tol_m)

        def round_key(pt):
            return (int(round(pt.x() / tol_units)),
                    int(round(pt.y() / tol_units)))

        groups = {}  # key = ((x1,y1),(x2,y2)), value = [fid,...]

        for f in layer.getFeatures():
            g = f.geometry()
            if g is None or g.isEmpty():
                continue

            try:
                if g.isMultipart():
                    line = g.asMultiPolyline()[0]
                else:
                    line = g.asPolyline()
            except Exception as e:
                # Left out of the branching, and so of the count it reports.
                logger.warning(f"Branch cables: cable {f.id()} in '{layer.name()}' was left out, its "
                               f"geometry could not be read: {e}")
                continue

            if len(line) < 2:
                continue

            p1 = line[0]
            p2 = line[-1]
            k1 = round_key(p1)
            k2 = round_key(p2)
            # Direction-independent key
            key = (k1, k2) if k1 <= k2 else (k2, k1)
            groups.setdefault(key, []).append(f.id())

        if not groups:
            return 0, 0

        # Write branch_index values
        self.ensure_branch_index_field(layer, errors)
        idx = layer.fields().indexFromName("branch_index")
        if idx == -1:
            return 0, 0

        # A session the user already had open is saved with the indices, as
        # this always has done; one that cannot be opened writes nothing.
        if not layer.isEditable() and not layer.startEditing():
            errors.add(layer.name(), QCoreApplication.translate('FiberQCables', _BRANCH_NOT_EDITABLE))
            return len(groups), 0
        updated = 0
        refused = 0

        for key, ids in groups.items():
            ids_sorted = sorted(ids)
            n = len(ids_sorted)
            # One cable between these nodes: no offset. Two or more: symmetric
            # values around zero.
            for i, fid in enumerate(ids_sorted):
                if layer.changeAttributeValue(fid, idx, int(i * 2 - (n - 1))):
                    updated += 1
                else:
                    refused += 1

        if refused:
            errors.add(layer.name(), safe_format(
                QCoreApplication.translate('FiberQCables', _BRANCH_REFUSED), _BRANCH_REFUSED,
                count=refused))
        if not check_commit(layer, errors):
            return len(groups), 0
        return len(groups), updated

    def apply_branch_offset_style(self, layer: QgsVectorLayer, offset_mm: float = 2.0) -> None:
        """Apply data-defined offset based on branch_index."""
        # Try StyleManager first
        if self.style_manager:
            try:
                self.style_manager.apply_branch_offset_style(layer, offset_mm)
                return
            except Exception as e:
                logger.debug(f"Error in CableManager.apply_branch_offset_style: {e}")

        # Fallback: inline implementation
        if layer is None or layer.renderer() is None:
            return
        if layer.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
            return

        renderer = layer.renderer()
        expr = f'coalesce("branch_index",0) * {float(offset_mm)}'

        def apply_on_symbol(sym):
            if sym is None:
                return
            try:
                for sl in sym.symbolLayers():
                    try:
                        if hasattr(sl, "setOffsetUnit"):
                            sl.setOffsetUnit(QgsUnitTypes.RenderUnit.RenderMillimeters)
                        if hasattr(sl, "setOffset"):
                            sl.setOffset(0.0)
                    except Exception as e:
                        logger.debug(f"Error in CableManager.apply_on_symbol: {e}")
                    try:
                        prop_enum = getattr(QgsSymbolLayer, "PropertyOffset", None)
                        if prop_enum is not None and hasattr(sl, "setDataDefinedProperty"):
                            sl.setDataDefinedProperty(
                                prop_enum,
                                QgsProperty.fromExpression(expr),
                            )
                    except Exception as e:
                        logger.debug(f"Error in CableManager.apply_on_symbol: {e}")
                    if hasattr(sl, "subSymbol") and callable(sl.subSymbol):
                        subsym = sl.subSymbol()
                        if subsym is not None:
                            apply_on_symbol(subsym)
            except Exception as e:
                logger.debug(f"Error in CableManager.apply_on_symbol: {e}")

        if not isinstance(renderer, QgsCategorizedSymbolRenderer):
            sym = None
            if hasattr(renderer, "symbol"):
                try:
                    sym = renderer.symbol()
                except Exception:
                    sym = None
            if sym is not None:
                apply_on_symbol(sym)
        else:
            cats = renderer.categories()
            for cat in cats:
                apply_on_symbol(cat.symbol())
            layer.setRenderer(renderer)

        try:
            layer.triggerRepaint()
        except Exception as e:
            logger.debug(f"Error in CableManager.apply_on_symbol: {e}")

    def branch_cables_offset(self) -> None:
        """
        Handler for 'Branch cables (offset)' button.
        Computes branch_index and applies offset for active line layer.
        """
        try:
            layer = self.iface.activeLayer()
        except Exception:
            layer = None

        if not (layer and isinstance(layer, QgsVectorLayer)
                and layer.geometryType() == QgsWkbTypes.GeometryType.LineGeometry):  # noqa: W503
            try:
                self.iface.messageBar().pushWarning(
                    "Branch cables",
                    "Activate a cable line layer first."
                )
            except Exception as e:
                logger.debug(f"Error in CableManager.branch_cables_offset: {e}")
            return

        with OperationErrors(QCoreApplication.translate('FiberQCables', _BRANCH_TITLE),
                             self.iface) as errors:
            groups, updated = self.compute_branch_indices_for_layer(layer, tol_m=1.3, errors=errors)
        self.apply_branch_offset_style(layer, offset_mm=2.0)

        # Only when the indices were saved: the collector has said why not, and
        # "Branching complete -- updated cables: 2" was said over a read-only
        # layer that took none of them.
        if not errors.failed:
            try:
                msg = (
                    f"Branching complete – groups: {groups}, "
                    f"updated cables: {updated}. "
                    "If you don't see separation, refresh view (Ctrl+R)."
                )
                self.iface.messageBar().pushInfo("Branch cables", msg)
            except Exception as e:
                logger.debug(f"Error in CableManager.branch_cables_offset: {e}")

        try:
            layer.triggerRepaint()
        except Exception as e:
            logger.debug(f"Error in CableManager.branch_cables_offset: {e}")

    # -------------------------------------------------------------------------
    # Cable listing
    # -------------------------------------------------------------------------

    def list_all_cables(self) -> List[Dict[str, Any]]:
        """List all cables from cable layers."""
        # Try DataManager first
        if self.data_manager:
            try:
                return self.data_manager.list_all_cables()
            except Exception as e:
                logger.debug(f"Error in CableManager.list_all_cables: {e}")

        # Fallback: inline implementation
        items = []
        candidate_names = {
            "Kablovi_podzemni",
            "Kablovi_vazdusni",
            "Underground cables",
            "Aerial cables",
        }

        for lyr in QgsProject.instance().mapLayers().values():
            try:
                if (
                    not isinstance(lyr, QgsVectorLayer)
                    or lyr.geometryType() != QgsWkbTypes.GeometryType.LineGeometry  # noqa: W503
                    or lyr.name() not in candidate_names  # noqa: W503
                ):
                    continue
            except Exception as e:
                logger.debug(f"Skipping layer; could not check cable layer type: {e}")
                continue

            fields = lyr.fields()
            for feat in lyr.getFeatures():
                attrs = {fld.name(): feat[fld.name()] for fld in fields}
                tip = attrs.get("tip") or ""
                podtip_code = attrs.get("podtip") or ""
                kap = attrs.get("kapacitet") or ""
                cc = attrs.get("color_code") or ""
                od = attrs.get("od") or ""
                do = attrs.get("do") or ""

                podtip_labels = {
                    "glavni": "Backbone",
                    "distributivni": "Distribution",
                    "razvodni": "Drop",
                    "Backbone": "Backbone",
                    "Distribution": "Distribution",
                    "Drop": "Drop",
                }
                podtip_label = podtip_labels.get(str(podtip_code), str(podtip_code))

                opis_parts = []
                if tip:
                    opis_parts.append(str(tip))
                if podtip_label:
                    opis_parts.append(str(podtip_label))
                if kap:
                    opis_parts.append(str(kap))

                opis = " ".join(opis_parts) if opis_parts else f"FID {int(feat.id())}"

                items.append({
                    "layer_id": lyr.id(),
                    "layer_name": lyr.name(),
                    "fid": int(feat.id()),
                    "opis": opis,
                    "tip": tip,
                    "podtip": podtip_code,
                    "kapacitet": kap,
                    "color_code": cc,
                    "od": od,
                    "do": do,
                    "fiberq_uuid": link_entries.uuid_text(attrs.get("fiberq_uuid")),
                })

        return items

    # -------------------------------------------------------------------------
    # Cable laying
    # -------------------------------------------------------------------------

    def lay_cable_type(self, tip: str, podtip: str) -> None:
        """Set cable type and subtype, then lay cable."""
        self.selected_cable_type = tip
        self.selected_cable_subtype = podtip
        self.lay_cable()

    def lay_cable(self, color_codes_callback=None, path_callback=None) -> None:
        """
        Lay a cable along a route between two selected elements.

        Args:
            color_codes_callback: Optional callable returning list of color codes
            path_callback: Optional callable (route_layer, pt1, pt2, tol) returning path points
        """
        from ..dialogs.cable_dialog import CablePickerDialog
        from ..models.element_defs import NASTAVAK_DEF, ELEMENT_DEFS
        from ..utils.legacy_bridge import is_name_like

        # Collect selections from all element layers (+ Poles + Manholes), also
        # under a name the schema takes for one of them, such as "Patch Panel"
        # or "Nastavci", where find_layer_like puts a new element (WP5-FU-37)
        relevant_names = [NASTAVAK_DEF['name']] + [d['name'] for d in ELEMENT_DEFS] + ['Poles', 'Stubovi', 'OKNA', 'Manholes']
        selected = []
        for lyr in QgsProject.instance().mapLayers().values():
            is_point = isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.GeometryType.PointGeometry
            if is_point and is_name_like(lyr.name(), relevant_names):
                feats = lyr.selectedFeatures()
                for f in feats:
                    selected.append((lyr, f))

        if len(selected) != 2:
            QMessageBox.warning(self.iface.mainWindow(), "Cable", "Select exactly 2 elements (of any type)!")
            return

        # Find route layer
        route_layer = None
        for lyr in QgsProject.instance().mapLayers().values():
            if lyr.name() in ('Route', 'Trasa') and lyr.geometryType() == QgsWkbTypes.GeometryType.LineGeometry:
                route_layer = lyr
                break
        if route_layer is None or route_layer.featureCount() == 0:
            QMessageBox.warning(self.iface.mainWindow(), "Cable", "Layer 'Route' not found or has no line!")
            return

        point1 = selected[0][1].geometry().asPoint()
        point2 = selected[1][1].geometry().asPoint()

        # Determine type/subtype
        tip = self.selected_cable_type
        podtip = self.selected_cable_subtype

        def _infer_vrsta(t):
            if not t:
                return None
            tl = str(t).lower()
            if "vazdu" in tl or "aerial" in tl:
                return "vazdusni"
            return "podzemni"

        default_vrsta = "vazdusni" if _infer_vrsta(tip) == "vazdusni" else "podzemni"

        # Get color codes
        color_codes = []
        if color_codes_callback:
            try:
                color_codes = color_codes_callback()
            except Exception as e:
                logger.debug(f"Error in CableManager._infer_vrsta: {e}")
        elif self.data_manager:
            try:
                color_codes = self.data_manager.list_color_codes()
            except Exception as e:
                logger.debug(f"Error in CableManager._infer_vrsta: {e}")

        dlg = CablePickerDialog(self.iface.mainWindow(), default_vrsta=default_vrsta, default_podtip=podtip, color_codes=color_codes)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        vals = dlg.values()
        vrsta = vals["vrsta"]
        tip = vals["tip"]
        podtip = vals["podtip"]
        color_code = vals["color_code"]
        broj_cevcica = vals["broj_cevcica"]
        broj_vlakana = vals["broj_vlakana"]
        tip_kabla = vals["tip_kabla"]
        vrsta_vlakana = vals["vrsta_vlakana"]
        vrsta_omotaca = vals["vrsta_omotaca"]
        vrsta_armature = vals["vrsta_armature"]
        talasno_podrucje = vals["talasno_podrucje"]
        naziv = vals["naziv"]
        slabljenje_dbkm = vals["slabljenje_dbkm"]
        hrom_disp_ps_nmxkm = vals["hrom_disp_ps_nmxkm"]
        stanje_kabla = vals["stanje_kabla"]
        cable_laying = vals["cable_laying"]
        vrsta_mreze = vals["vrsta_mreze"]
        godina_ugradnje = vals["godina_ugradnje"]
        konstr_vlakna_u_cevcicama = vals["konstr_vlakna_u_cevcicama"]
        konstr_sa_uzlepljenim_elementom = vals["konstr_sa_uzlepljenim_elementom"]
        konstr_punjeni_kabl = vals["konstr_punjeni_kabl"]
        konstr_sa_arm_vlaknima = vals["konstr_sa_arm_vlaknima"]
        konstr_bez_metalnih = vals["konstr_bez_metalnih"]
        # Phase 0.3: Fiber schema for FiberQ Designer
        fibers_per_tube = vals.get("fibers_per_tube", 0)
        # WP5-FU-57: tubes x fibers per tube, or Number of fibers when that is
        # 0, whatever the picker computed (the rule is the schema's).
        total_fibers = total_fibers_of(broj_cevcica, fibers_per_tube, broj_vlakana)
        color_standard = vals.get("color_standard", "")

        # Select cable layer
        layer_suffix = "vazdusni" if str(vrsta).lower().startswith("vazdu") else "podzemni"
        if layer_suffix == "vazdusni":
            candidate_names = ("Kablovi_vazdusni", "Aerial cables")
            default_name = "Aerial cables"
        else:
            candidate_names = ("Kablovi_podzemni", "Underground cables")
            default_name = "Underground cables"

        cables_layer = None
        for lyr in QgsProject.instance().mapLayers().values():
            try:
                if (
                    isinstance(lyr, QgsVectorLayer)
                    and lyr.geometryType() == QgsWkbTypes.GeometryType.LineGeometry  # noqa: W503
                    and lyr.name() in candidate_names  # noqa: W503
                ):
                    cables_layer = lyr
                    break
            except Exception as e:
                logger.debug(f"Error in CableManager._infer_vrsta: {e}")

        if cables_layer is None:
            crs = self.iface.mapCanvas().mapSettings().destinationCrs().authid()
            cables_layer = QgsVectorLayer(f"LineString?crs={crs}", default_name, "memory")
            pr = cables_layer.dataProvider()

            pr.addAttributes([
                new_field("tip", FieldType.String),
                new_field("podtip", FieldType.String),
                new_field("color_code", FieldType.String),
                new_field("broj_cevcica", FieldType.Int),
                new_field("broj_vlakana", FieldType.Int),
                new_field("tip_kabla", FieldType.String),
                new_field("vrsta_vlakana", FieldType.String),
                new_field("vrsta_omotaca", FieldType.String),
                new_field("vrsta_armature", FieldType.String),
                new_field("talasno_podrucje", FieldType.String),
                new_field("naziv", FieldType.String),
                new_field("slabljenje_dbkm", FieldType.Double),
                new_field("hrom_disp_ps_nmxkm", FieldType.Double),
                new_field("stanje_kabla", FieldType.String),
                new_field("cable_laying", FieldType.String),
                new_field("vrsta_mreze", FieldType.String),
                new_field("godina_ugradnje", FieldType.Int),
                new_field("konstr_vlakna_u_cevcicama", FieldType.Int),
                new_field("konstr_sa_uzlepljenim_elementom", FieldType.Int),
                new_field("konstr_punjeni_kabl", FieldType.Int),
                new_field("konstr_sa_arm_vlaknima", FieldType.Int),
                new_field("konstr_bez_metalnih", FieldType.Int),
                new_field("od", FieldType.String),
                new_field("do", FieldType.String),
                new_field("duzina_m", FieldType.Double),
                new_field("slack_m", FieldType.Double),
                new_field("total_len_m", FieldType.Double),
                new_field(FIBERQ_UUID_FIELD, FieldType.String),
                # Phase 0.3: Fiber schema for FiberQ Designer
                new_field("fibers_per_tube", FieldType.Int),
                new_field("total_fibers", FieldType.Int),
                new_field("color_standard", FieldType.String),
            ])

            cables_layer.updateFields()
            QgsProject.instance().addMapLayer(cables_layer)

        # Ensure layer has all needed fields
        needed_fields = {
            "tip": FieldType.String,
            "podtip": FieldType.String,
            "color_code": FieldType.String,
            "broj_cevcica": FieldType.Int,
            "broj_vlakana": FieldType.Int,
            "tip_kabla": FieldType.String,
            "vrsta_vlakana": FieldType.String,
            "vrsta_omotaca": FieldType.String,
            "vrsta_armature": FieldType.String,
            "talasno_podrucje": FieldType.String,
            "naziv": FieldType.String,
            "slabljenje_dbkm": FieldType.Double,
            "hrom_disp_ps_nmxkm": FieldType.Double,
            "stanje_kabla": FieldType.String,
            "cable_laying": FieldType.String,
            "vrsta_mreze": FieldType.String,
            "godina_ugradnje": FieldType.Int,
            "konstr_vlakna_u_cevcicama": FieldType.Int,
            "konstr_sa_uzlepljenim_elementom": FieldType.Int,
            "konstr_punjeni_kabl": FieldType.Int,
            "konstr_sa_arm_vlaknima": FieldType.Int,
            "konstr_bez_metalnih": FieldType.Int,
            "od": FieldType.String,
            "do": FieldType.String,
            "duzina_m": FieldType.Double,
            "slack_m": FieldType.Double,
            "total_len_m": FieldType.Double,
            FIBERQ_UUID_FIELD: FieldType.String,
            # Phase 0.3: Fiber schema for FiberQ Designer
            "fibers_per_tube": FieldType.Int,
            "total_fibers": FieldType.Int,
            "color_standard": FieldType.String,
        }
        # U4: a pre-1.0 cable layer calls cable_laying "polaganje_kabla".
        # Asking only for the modern name finds nothing, so v1.5.0 added a
        # SECOND column beside the one already holding the value -- and then
        # wrote the new cable's installation type into the new column, leaving
        # the layer with two half-filled columns meaning the same thing. The
        # bundle exporter then mapped both to installation_type, which is where
        # the fiberq_uuid overwrite came from (see _canonical_layer).
        existing_names = cables_layer.fields().names()
        to_add = []
        for fname, ftype in needed_fields.items():
            if not fm.actual_field(existing_names, fname):
                to_add.append(new_field(fname, ftype))
        if to_add:
            prov = (cables_layer.providerType() or "").lower()
            if prov in ("memory", "ogr", "spatialite"):
                # Typed, so a SpatiaLite layer stores numbers as numbers, and
                # with a refusal said instead of thrown away.
                with OperationErrors(QCoreApplication.translate('FiberQCables', _LAY_TITLE),
                                     self.iface) as column_errors:
                    add_columns(cables_layer, to_add, column_errors)
            else:
                # The columns this layer lacks. The warning used to name
                # slack_m/total_len_m whatever was missing -- measured live on
                # an Aerial cables table that has both, where the missing ones
                # were fiberq_uuid, fibers_per_tube, total_fibers and
                # color_standard.
                self.iface.messageBar().pushWarning("FiberQ", safe_format(
                    QCoreApplication.translate('FiberQCables', _MISSING_COLUMNS), _MISSING_COLUMNS,
                    layer=cables_layer.name(), columns=", ".join(field.name() for field in to_add)))

        self.stylize_cable_layer(cables_layer)

        def _disp_name(layer, feat):
            try:
                if layer.name() in ('OKNA', 'Manholes'):
                    if 'broj_okna' in layer.fields().names():
                        broj = feat['broj_okna']
                        if broj is not None and str(broj).strip():
                            return f"MH {str(broj).strip()}"  # Issue #9: KO -> MH
                idx = layer.fields().indexFromName('naziv')
                if idx != -1:
                    val = feat['naziv']
                    if val is not None and str(val).strip():
                        return str(val).strip()
                if layer.name() == 'Poles':
                    tip = str(feat['tip']) if 'tip' in layer.fields().names() and feat['tip'] is not None else ''
                    return ("Pole " + tip).strip() or f"Pole {int(feat.id())}"  # Stub -> Pole
            except Exception as e:
                logger.debug(f"Error in CableManager._disp_name: {e}")
            return f"{layer.name()}:{int(feat.id())}"

        od_naziv = _disp_name(selected[0][0], selected[0][1])
        do_naziv = _disp_name(selected[1][0], selected[1][1])

        # Find cable geometry along route
        #
        # WP4 4.2 item R8. This used to read `line = geom.asPolyline()` / `if
        # not line:` / `multi = geom.asMultiPolyline()` / `line = multi[0]`.
        # asPolyline() RAISES TypeError on any multipart geometry, so the
        # fallback below it was unreachable and the TypeError left this method
        # entirely -- into FiberQPlugin.lay_cable's `except Exception as e:
        # logger.debug(...)`, which at the default log level writes nothing
        # anywhere. "Lay cable" was a completely silent no-op: the user filled
        # in the whole cable picker, clicked OK, and got no cable, no dialog, no
        # message bar and no log line.
        #
        # An ESRI Shapefile line layer is multipart for EVERY feature,
        # single-part or not, so that was every shapefile Route layer. Each part
        # is now searched on its own, which is also what `multi[0]` got wrong
        # even when it was reachable: a cable could only ever be found along the
        # first piece of a route. See utils.geometry.line_parts.
        cable_geom = _along_one_route(route_layer, point1, point2)

        if cable_geom is None:
            # Try through joined route segments (virtual merge)
            tol_units = self.iface.mapCanvas().mapUnitsPerPixel() * 6
            path_pts = None

            # R8. Both of these logged at debug -- nothing, anywhere -- and the
            # method then said "Joint closures or elements are not at the ends
            # of the same route or connected routes", which blames the user's
            # data for the plugin's own failure. (The message in both handlers
            # also named _disp_name, a different method entirely, so even the
            # debug line pointed at the wrong place.)
            if path_callback:
                try:
                    path_pts = path_callback(route_layer, point1, point2, tol_units)
                except Exception as exc:  # noqa: BLE001 - a caller's callback
                    logger.warning("the path callback failed: %s", describe(exc))
            elif self.route_manager:
                try:
                    path_pts = self.route_manager.build_path_across_network(route_layer, QgsPointXY(point1), QgsPointXY(point2), tol_units)
                    if not path_pts:
                        path_pts = self.route_manager.build_path_across_joined_routes(route_layer, QgsPointXY(point1), QgsPointXY(point2), tol_units)
                except (AttributeError, IndexError, KeyError, RuntimeError, TypeError, ValueError) as exc:
                    logger.warning("could not search for a path across the routes: %s", describe(exc))

            if path_pts:
                cable_geom = QgsGeometry.fromPolylineXY(path_pts)

        if cable_geom is None:
            QMessageBox.warning(self.iface.mainWindow(), "FiberQ", "Joint closures or elements are not at the ends of the same route or connected routes.")
            return

        # Create cable feature
        feat = QgsFeature(cables_layer.fields())
        feat.setGeometry(cable_geom)
        feat.setAttribute("tip", tip)
        feat.setAttribute("podtip", podtip)
        feat.setAttribute("color_code", color_code)
        feat.setAttribute("broj_cevcica", broj_cevcica)
        feat.setAttribute("broj_vlakana", broj_vlakana)
        feat.setAttribute("tip_kabla", tip_kabla)
        feat.setAttribute("vrsta_vlakana", vrsta_vlakana)
        feat.setAttribute("vrsta_omotaca", vrsta_omotaca)
        feat.setAttribute("vrsta_armature", vrsta_armature)
        feat.setAttribute("talasno_podrucje", talasno_podrucje)
        feat.setAttribute("naziv", naziv)
        feat.setAttribute("slabljenje_dbkm", slabljenje_dbkm)
        feat.setAttribute("hrom_disp_ps_nmxkm", hrom_disp_ps_nmxkm)
        feat.setAttribute("stanje_kabla", stanje_kabla)
        # Whichever spelling this layer actually has. setAttribute() raises
        # KeyError for a name the layer does not carry -- measured on 3.44 and
        # 4.0, despite the C++ signature suggesting it answers False -- so the
        # name is resolved rather than assumed.
        laying_field = fm.actual_field(cables_layer.fields().names(), "cable_laying")
        if laying_field:
            feat.setAttribute(laying_field, cable_laying)
        feat.setAttribute("vrsta_mreze", vrsta_mreze)
        feat.setAttribute("godina_ugradnje", godina_ugradnje)
        feat.setAttribute("konstr_vlakna_u_cevcicama", konstr_vlakna_u_cevcicama)
        feat.setAttribute("konstr_sa_uzlepljenim_elementom", konstr_sa_uzlepljenim_elementom)
        feat.setAttribute("konstr_punjeni_kabl", konstr_punjeni_kabl)
        feat.setAttribute("konstr_sa_arm_vlaknima", konstr_sa_arm_vlaknima)
        feat.setAttribute("konstr_bez_metalnih", konstr_bez_metalnih)
        feat.setAttribute("od", od_naziv)
        feat.setAttribute("do", do_naziv)
        # Phase 0.3: Set fiber schema fields for FiberQ Designer
        try:
            if "fibers_per_tube" in cables_layer.fields().names():
                feat.setAttribute("fibers_per_tube", fibers_per_tube)
            if "total_fibers" in cables_layer.fields().names():
                feat.setAttribute("total_fibers", total_fibers)
            if "color_standard" in cables_layer.fields().names():
                feat.setAttribute("color_standard", color_standard)
        except Exception as e:
            logger.debug(f"Error setting fiber schema on cable: {e}")
        # Phase 0.1: Set UUID for FiberQ Designer
        try:
            if FIBERQ_UUID_FIELD in cables_layer.fields().names():
                feat.setAttribute(FIBERQ_UUID_FIELD, generate_uuid())
        except Exception as e:
            logger.debug(f"Error setting UUID on cable: {e}")
        with OperationErrors(QCoreApplication.translate('FiberQCables', _LAY_TITLE),
                             self.iface) as errors:
            # setAttribute RAISES KeyError for a column the layer does not have
            # -- it does not answer False -- so a cable layer missing one of
            # these used to end the whole operation here, silently, through the
            # caller's debug handler.
            cable_length = ground_length(cable_geom, cables_layer)
            missing = []
            for name, value in (("duzina_m", cable_length),
                                ("slack_m", 0.0),
                                ("total_len_m", cable_length)):
                if feat.fields().indexFromName(name) < 0:
                    missing.append(name)
                    continue
                feat.setAttribute(name, value)
            if missing:
                errors.add(cables_layer.name(), safe_format(
                    QCoreApplication.translate('FiberQCables', _NO_LENGTH), _NO_LENGTH,
                    columns=", ".join(missing)))

            # R7/R8: all three results used to be discarded, so a GeoPackage
            # that refused the insert still produced "Cable has been laid along
            # the route!" with zero rows on disk -- and startEditing() was
            # unguarded, so laying a cable committed whatever else the user had
            # unsaved on that layer.
            was_editing = cables_layer.isEditable()
            if not was_editing and not cables_layer.startEditing():
                errors.add(cables_layer.name(), QCoreApplication.translate(
                    'FiberQCables', _NOT_EDITABLE))
                return
            if not cables_layer.addFeature(feat):
                errors.add(cables_layer.name(), QCoreApplication.translate(
                    'FiberQCables', _REFUSED))
                if not was_editing:
                    cables_layer.rollBack()
                return
            # The cable carries its FiberQ ID from here on (utils/uuid_utils.py):
            # in the user's session it waits for their save, and a QGIS copy of it
            # made meanwhile is not vouched for.
            bind_carriers(cables_layer, [feat])
            # WP5-FU-11: feat comes back carrying the fid it was saved under.
            # In the user's own session it keeps its id there, which names it
            # for the undo record until that session is saved.
            if not was_editing and not commit_and_take_ids(cables_layer, [feat], errors, opened=True):
                return
            cables_layer.updateExtents()
            cables_layer.triggerRepaint()

            # Record for undo (v1.2 — Feature 2). Only now: an undo entry for a
            # cable that never reached the layer would undo somebody else's
            # work on the next press.
            undo_mgr = getattr(self, 'undo_manager', None)
            if undo_mgr:
                undo_mgr.record_add(cables_layer, feat)

            if errors.failed:
                return
            message = QCoreApplication.translate('FiberQCables', _LAID)
            if was_editing:
                message += "\n" + QCoreApplication.translate('FiberQCables', _LAID_UNSAVED)
            QMessageBox.information(self.iface.mainWindow(), "FiberQ", message)


#: Below this many routes the whole read costs about what the narrowed read's
#: fixed work does -- the schema read after each write to the file, the R-tree
#: query and the pass over the table's rows: on the XS city's 250 routes the
#: narrowed search was slower than the whole read for every pair (round-5
#: review). The count is QGIS's, which can lag the file: it only picks the read.
_FEWEST_ROUTES = 500


def _routes_near(route_layer, point):
    """The routes that can pass within 2 of ``point``, read from the GeoPackage, in scan order; None: read every route.

    WP4 4.1 item PF-7. Only a GeoPackage layer nobody is editing is asked:
    for the rows its own R-tree stores within 2 of the point, and every row
    that is not one line (``utils.geopackage.rows_near``, read-only SQL). OGR's
    box request would drop rows ``_along_one_route`` can still lay a cable
    along, and GDAL's box of a multi-part row with a NaN starting a part can
    leave out the part the cable runs along (code reviews, 3.22.16 to 4.2.3);
    a table declared LINESTRING can hold such rows -- ogr2ogr writes a
    shapefile's multi-part lines into one -- so the declared type proves
    nothing. A row of one line is boxed in full: every vertex after a finite
    first one is in its box, and the search never takes a line starting at
    NaN (its ``min()`` is NaN).

    The routes come in fid order, which is the order of a whole read only
    where the key is SQLite's rowid (``_in_fid_order``). Where the rows to
    read -- those near the point and every row that is not one line -- would
    be more than a quarter of the table, every route is read instead
    (``rows_near``). The fixed work -- about 4 ms to read the file's schema
    again after each write to it, 15-21 ms for the R-tree query and the pass
    over the rows at the L city's 11,619 routes (round-5 review) -- makes the
    search slower than the whole read, which stops at its route, for a pair
    on one of the first several hundred routes in fid order (about #800 at L)
    of a table of single lines, and on a table of multi-part routes for a pair
    within a block of them read regardless, or for an early pair where a
    quarter is passed and the whole read follows the fixed work (round-6
    review: up to about 4 times on the first routes). Every later pair on a
    table of single lines is faster, the last ones about ten times.

    Read whole, as before: a layer being edited (its buffer is QGIS's, not the
    file's), a filter, a view, a table with arcs or another key, fewer than
    ``_FEWEST_ROUTES`` routes, any other provider.
    """
    if route_layer.isEditable() or route_layer.subsetString():
        return None
    provider = route_layer.dataProvider()
    if provider is None or provider.name() != "ogr" or provider.storageType() != "GPKG":
        return None
    if route_layer.featureCount() < _FEWEST_ROUTES:
        return None
    facts = table_facts(route_layer)
    if facts is None or facts.view or facts.curves or not facts.keyed:
        return None
    box = box_around(QgsPointXY(point), 2.0)
    if not indexable_box(box):
        return None
    near = rows_near(route_layer, box)
    if near is None or any(fid < 0 for fid in near.ids):
        return None
    return _in_fid_order(route_layer, sorted(near.ids), near.first)


def _in_fid_order(layer, fids, first):
    """The features ``fids`` (sorted) of ``layer``, in that order, so a search stops reading at the route it takes.

    Read by fid, 64 at first and twice as many each time after; but once they
    crowd the table's start -- more than a quarter of the fids from the table's
    lowest, ``first``, to the next chunk's last -- by a plain read of the layer
    from there, which costs a third to a quarter as much a row (round-5 review:
    a table whose first rows were all multi-part made a pair after them up to
    1.7 times slower than the whole read; round 6: measured from fid 1, a table
    written again, its fids counting on from the old ones, never switched).
    The plain read runs in fid order, as a table keyed by SQLite's rowid is
    read.
    """
    size, done = 64, 0
    while done < len(fids):
        chunk = fids[done:done + size]
        if 4 * (done + len(chunk)) > chunk[-1] - first + 1:
            wanted = set(fids[done:])
            yield from (feature for feature in layer.getFeatures() if feature.id() in wanted)
            return
        found = list(layer.getFeatures(QgsFeatureRequest().setFilterFids(chunk)))
        found.sort(key=lambda feature: feature.id())
        yield from found
        done += len(chunk)
        size = min(size * 2, 4096)


def _along_one_route(route_layer, point1, point2):
    """The cable between two points that one route passes within 1 of, or None.

    The first route, in the order the layer hands them out, with a part whose
    nearest vertex to each point is under 1 away and at a different index:
    the stretch of that part between the two, turned to run from ``point1``.
    A route nearer than 1 to ``point1`` has its box within 2 of it, so the
    routes ``_routes_near`` hands out hold every one that can be taken, in the
    same order (WP4 4.1 item PF-7); elsewhere every route is read, as before.
    """
    near = _routes_near(route_layer, point1)
    for feat in (route_layer.getFeatures() if near is None else near):
        for line in line_parts(feat.geometry()):
            dists1 = [QgsPointXY(point1).distance(QgsPointXY(p)) for p in line]
            dists2 = [QgsPointXY(point2).distance(QgsPointXY(p)) for p in line]
            min_dist1 = min(dists1)
            min_dist2 = min(dists2)
            idx1 = dists1.index(min_dist1)
            idx2 = dists2.index(min_dist2)
            if min_dist1 < 1 and min_dist2 < 1 and idx1 != idx2:
                if idx1 < idx2:
                    return QgsGeometry.fromPolylineXY(line[idx1:idx2 + 1])
                return QgsGeometry.fromPolylineXY(list(reversed(line[idx2:idx1 + 1])))
    return None


__all__ = ['CableManager']
