"""
FiberQ v2 - Element Placement Tools

Map tools for placing and managing FiberQ elements (ODF, TB, OTB, etc.)
Phase 2.1: Extracted from extracted_classes.py
"""

from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from ..utils.compat import FieldType, new_field
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QMessageBox, QInputDialog, QDialog

from qgis.core import (
    QgsProject, QgsVectorLayer, QgsFeature, QgsGeometry,
    QgsWkbTypes, QgsMarkerSymbol,
    QgsSvgMarkerSymbolLayer, QgsUnitTypes, QgsSimpleMarkerSymbolLayer,
    QgsPalLayerSettings, QgsVectorLayerSimpleLabeling
)
from qgis.gui import QgsMapToolEmitPoint, QgsVertexMarker, QgsMapToolIdentify

from .base import (
    PlacementSnapper, SNAP_CABLE_LAYERS, SNAP_NODE_LAYERS, SNAP_ROUTE_LAYERS,
)
from ..models.schema import canonical_layer_name

# Import from legacy bridge for compatibility
from ..utils.legacy_bridge import (
    ELEMENT_DEFS,
    NASTAVAK_DEF,
    _apply_element_aliases,
    _apply_fixed_text_label,
    _default_fields_for,
    _normalize_name,
    find_layer_like,
    is_name_like,
)

# Import element dialog
from ..dialogs.element_dialog import PrePlaceAttributesDialog

# Phase 5.2: Logging
from ..utils.errors import OperationErrors, add_and_save, add_columns
from ..utils.logger import get_logger
from ..utils.uuid_utils import ensure_uuid_field
logger = get_logger(__name__)


def _place_element() -> str:
    """Title on the message-bar entries the element tool pushes."""
    src = QT_TRANSLATE_NOOP('FiberQTools', "Place element")
    return QCoreApplication.translate('FiberQTools', src)


class PlaceElementTool(QgsMapToolEmitPoint):
    """Generalized tool for placing point elements on the route.

    target_layer_name: name of the layer to write to (automatically created if doesn't exist)
    symbol_spec: dict for QgsMarkerSymbol.createSimple or {'svg_path': '/path/to/icon.svg'}
    """

    def __init__(self, canvas, target_layer_name, symbol_spec=None):
        super().__init__(canvas)
        self.canvas = canvas
        self.target_layer_name = target_layer_name
        self.symbol_spec = symbol_spec or {'name': 'diamond', 'color': 'red', 'size': '5', 'size_unit': 'MapUnit'}
        self.snapper = PlacementSnapper(
            canvas,
            point_layers=SNAP_NODE_LAYERS,
            line_layers=SNAP_ROUTE_LAYERS + SNAP_CABLE_LAYERS,
            pixels=10,
        )
        # The click reads the snapper, not this: it is the last move's result,
        # kept because the benchmark harness reads it as the proof a move
        # snapped. ``snapper.indicator.match()`` is the same answer.
        self._last_snap_point = None

    def _apply_prekid_style(self, layer):
        """Special style for fiber break points:
        - small black circle
        - fixed size in millimeters (doesn't change with zoom)
        - no labels
        """
        if layer is None:
            return

        try:
            simple = QgsSimpleMarkerSymbolLayer()
            simple.setShape(QgsSimpleMarkerSymbolLayer.Shape.Circle)
            simple.setSize(2.4)  # mm
            simple.setSizeUnit(QgsUnitTypes.RenderUnit.RenderMetersInMapUnits)
            simple.setColor(QColor(0, 0, 0))  # black fill
            simple.setOutlineColor(QColor(0, 0, 0))  # black outline
            simple.setOutlineWidth(0.2)
            simple.setOutlineWidthUnit(QgsUnitTypes.RenderUnit.RenderMetersInMapUnits)

            sym = QgsMarkerSymbol()
            sym.changeSymbolLayer(0, simple)
            layer.renderer().setSymbol(sym)
            layer.triggerRepaint()
        except Exception as e:
            logger.debug(f"Error in PlaceElementTool._apply_prekid_style: {e}")

    def canvasMoveEvent(self, event):
        """Show where the element will land: a node, or a point on a line."""
        point, match = self.snapper.snap(event)
        self._last_snap_point = point if match.isValid() else None

    def canvasPressEvent(self, event):
        # Right click – cancel command
        if event.button() == Qt.MouseButton.RightButton:
            self.snapper.clear()
            try:
                self.canvas.unsetMapTool(self)
            except Exception as e:
                logger.debug(f"Error in PlaceElementTool.canvasPressEvent: {e}")
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        # Snap the click itself. Reusing the last move's result let a click with
        # no mouse move before it place on whatever was hovered over last.
        final_point, _match = self.snapper.snap(event)

        # Pre-placement dialog (dynamic attributes). The layer is found as the
        # ensure functions find it: this name, or a name the schema takes for
        # it, such as "Patch Panel" for Patch panel (WP5-FU-37).
        existing_layer = find_layer_like(self.target_layer_name, QgsWkbTypes.GeometryType.PointGeometry)

        # If target is 'Prekid', automatically set name without dialog
        if 'prekid' in self.target_layer_name.lower():
            _attrs = {'naziv': 'Prekid'}
            ok = True
        else:
            try:
                dlg = PrePlaceAttributesDialog(self.target_layer_name, existing_layer)
                ok = (dlg.exec() == QDialog.DialogCode.Accepted)
                _attrs = dlg.values() if ok else {}
            except Exception:
                naziv, ok = QInputDialog.getText(None, "Placing elements", f"Name ({self.target_layer_name}):")
                _attrs = {'naziv': naziv} if ok and naziv else {}

        if not ok or not _attrs.get('naziv'):
            QMessageBox.warning(None, "Element", "Name not entered!")
            self.snapper.clear()
            return

        # Find or create layer
        elem_layer = find_layer_like(self.target_layer_name, QgsWkbTypes.GeometryType.PointGeometry)

        if elem_layer is None:
            crs = self.canvas.mapSettings().destinationCrs().authid()
            elem_layer = QgsVectorLayer(f"Point?crs={crs}", self.target_layer_name, "memory")
            pr = elem_layer.dataProvider()

            # Add fields based on dialog spec
            try:
                specs = _default_fields_for(self.target_layer_name)
            except Exception:
                specs = [("naziv", "Naziv", "text", "", None)]

            fields = []
            for (key, label, kind, default, opts) in specs:
                qt = FieldType.String
                if kind in ("int", "year"):
                    qt = FieldType.Int
                elif kind == "double":
                    qt = FieldType.Double
                elif kind == "enum":
                    qt = FieldType.String
                fields.append(new_field(key, qt))

            # Always ensure 'naziv' exists
            if not any(f.name() == "naziv" for f in fields):
                fields.insert(0, new_field("naziv", FieldType.String))

            pr.addAttributes(fields)
            elem_layer.updateFields()
            _apply_element_aliases(elem_layer)

            # Style
            spec = self.symbol_spec
            if isinstance(spec, dict) and 'svg_path' in spec:
                symbol = QgsMarkerSymbol.createSimple({'name': 'circle', 'size': '5', 'size_unit': 'MapUnit'})
                try:
                    svg_layer = QgsSvgMarkerSymbolLayer(spec['svg_path'])
                    try:
                        svg_layer.setSize(float(spec.get('size', 6)))
                    except Exception as e:
                        logger.debug(f"Error in PlaceElementTool.canvasPressEvent: {e}")
                    try:
                        svg_layer.setSizeUnit(QgsUnitTypes.RenderUnit.RenderMetersInMapUnits)
                    except Exception:
                        svg_layer.setSizeUnit(QgsUnitTypes.RenderUnit.RenderMapUnits)
                    symbol.changeSymbolLayer(0, svg_layer)
                except Exception as e:
                    logger.debug(f"Error in PlaceElementTool.canvasPressEvent: {e}")
            else:
                symbol = QgsMarkerSymbol.createSimple(spec)

            elem_layer.renderer().setSymbol(symbol)

            # Label
            label_settings = QgsPalLayerSettings()
            label_settings.fieldName = "naziv"
            label_settings.enabled = True
            labeling = QgsVectorLayerSimpleLabeling(label_settings)
            elem_layer.setLabeling(labeling)
            elem_layer.setLabelsEnabled(True)
            _apply_fixed_text_label(elem_layer, 'naziv', 8.0, 5.0)
            QgsProject.instance().addMapLayer(elem_layer)
        else:
            # Ensure all fields used by the dialog exist on the layer
            try:
                specs = _default_fields_for(self.target_layer_name)
            except Exception:
                specs = [("naziv", "Naziv", "text", "", None)]

            to_add = []
            for (key, label, kind, default, opts) in specs:
                if elem_layer.fields().indexFromName(key) == -1:
                    qt = FieldType.String
                    if kind in ("int", "year"):
                        qt = FieldType.Int
                    elif kind == "double":
                        qt = FieldType.Double
                    elif kind == "enum":
                        qt = FieldType.String
                    to_add.append(new_field(key, qt))

            if to_add:
                # Typed and straight to the provider (utils.errors.add_columns),
                # so a database table takes them and a refusal is said. There is
                # no edit session around it: addAttributes bypasses the buffer,
                # so the startEditing()/commitChanges() pair that was here
                # committed none of these columns -- only whatever else the
                # layer had unsaved, before the element was even built.
                with OperationErrors(_place_element(), None) as column_errors:
                    add_columns(elem_layer, to_add, column_errors)

            _apply_element_aliases(elem_layer)

        # If this is 'Prekid vlakna' layer, apply special style
        if 'prekid' in self.target_layer_name.lower():
            self._apply_prekid_style(elem_layer)

        # WP1b identity invariant: ensure the fiberq_uuid column exists on the
        # element layer (covers both the newly created and found-existing
        # branches above) before building the feature, so set_feature_uuid()
        # below actually stamps it instead of silently no-opping. Where the
        # column cannot be added -- a read-only layer, a database login that
        # does not own the table -- it answers False with the reason logged,
        # and the element is placed without an ID.
        ensure_uuid_field(elem_layer)

        # Write point
        feat = QgsFeature(elem_layer.fields())
        feat.setGeometry(QgsGeometry.fromPointXY(final_point))
        name_map = {_normalize_name(f.name()): f.name() for f in elem_layer.fields()}
        for k, v in _attrs.items():
            fname = name_map.get(k, k)
            try:
                feat.setAttribute(fname, v)
            except Exception as e:
                logger.debug(f"Error in PlaceElementTool.canvasPressEvent: {e}")

        # Phase 0.1: Set UUID for FiberQ Designer
        try:
            from ..utils.uuid_utils import set_feature_uuid
            set_feature_uuid(feat)
        except Exception as e:
            logger.debug(f"Error setting UUID on element: {e}")

        # Each answer checked (utils.errors.add_and_save): all three used to be
        # thrown away, so "Element placed!" was said over a locked file and over
        # a read-only database login that kept the element out entirely.
        placed = False
        with OperationErrors(_place_element(), None, absorb=True) as errors:
            placed = add_and_save(elem_layer, [feat], errors)

        elem_layer.triggerRepaint()
        self.snapper.clear()
        self._last_snap_point = None
        if not placed:
            return

        # Record for undo (v1.2 — Feature 2). Only now: an undo entry for an
        # element that never reached the layer would undo somebody else's work.
        try:
            _plugin = getattr(self, 'plugin', None)
            if _plugin and hasattr(_plugin, 'undo_manager') and _plugin.undo_manager:
                _plugin.undo_manager.record_add(elem_layer, feat)
        except Exception as e:
            logger.debug(f"Error recording undo for element: {e}")

        QMessageBox.information(None, "FiberQ", "Element placed!")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.snapper.clear()
            try:
                self.canvas.unsetMapTool(self)
            except Exception as e:
                logger.debug(f"Error in PlaceElementTool.keyPressEvent: {e}")

    def deactivate(self):
        """Clear the indicator, so it does not outlive the tool."""
        self.snapper.clear()
        self._last_snap_point = None
        super().deactivate()


class ChangeElementTypeTool(QgsMapToolIdentify):
    """Click on element (from 'Placing elements'), choose new type and move to appropriate layer with style."""

    def __init__(self, iface, core):
        super().__init__(iface.mapCanvas())
        self.iface = iface
        self.core = core
        self.canvas = iface.mapCanvas()
        try:
            self.snap_marker = QgsVertexMarker(self.canvas)
            self.snap_marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
            self.snap_marker.setPenWidth(3)
            self.snap_marker.setIconSize(14)
            self.snap_marker.setColor(QColor(0, 200, 0))
            self.snap_marker.hide()
        except Exception:
            self.snap_marker = None

    def activate(self):
        try:
            if self.snap_marker:
                self.snap_marker.show()
            self.iface.messageBar().pushInfo("Change element type", "Click on an element and choose a new type.")
        except Exception as e:
            logger.debug(f"Error in ChangeElementTypeTool.activate: {e}")
        super().activate()

    def deactivate(self):
        try:
            if self.snap_marker:
                self.snap_marker.hide()
        except Exception as e:
            logger.debug(f"Error in ChangeElementTypeTool.deactivate: {e}")
        super().deactivate()

    def _element_names(self):
        """Element types offered in combo - English names only (same as Placing elements list)."""
        names = []
        try:
            for edef in ELEMENT_DEFS:
                nm = edef.get("name")
                if nm and nm not in names:
                    names.append(nm)
        except Exception as e:
            logger.debug(f"Error in ChangeElementTypeTool._element_names: {e}")

        # Add Joint Closures if defined
        try:
            if NASTAVAK_DEF:
                jc_name = NASTAVAK_DEF.get("name", "Joint Closures")
                if jc_name and jc_name not in names:
                    names.append(jc_name)
        except Exception as e:
            logger.debug(f"Error in ChangeElementTypeTool._element_names: {e}")

        return names

    def _is_element_layer(self, lyr):
        try:
            if not (isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.GeometryType.PointGeometry):
                return False

            name = (lyr.name() or "").strip()

            # English names (Placing elements), or a name the schema takes for
            # one of them, such as "Patch Panel", where find_layer_like puts a
            # new element (WP5-FU-37)
            if is_name_like(name, self._element_names()):
                return True

            # Legacy Serbian names for old projects
            return name in ("Nastavci", "Nastavak")
        except Exception:
            return False

    def canvasReleaseEvent(self, e):
        # Identify hit on point layers that match element names
        res = self.identify(e.pos().x(), e.pos().y(), self.TopDownAll, self.VectorLayer)
        if not res:
            try:
                QMessageBox.information(self.iface.mainWindow(), "Change element type", "You did not click on any element.")
            except Exception as e:
                logger.debug(f"Error in ChangeElementTypeTool.canvasReleaseEvent: {e}")
            return

        hit_layer, hit_fid = None, None
        for hit in res:
            layer = getattr(hit, "mLayer", None) or getattr(hit, "layer", None)
            feature = getattr(hit, "mFeature", None) or getattr(hit, "feature", None)
            if layer is not None and feature is not None and self._is_element_layer(layer):
                hit_layer = layer
                try:
                    hit_fid = int(feature.id())
                except Exception:
                    hit_fid = feature.id()
                break

        if hit_layer is None or hit_fid is None:
            try:
                QMessageBox.information(self.iface.mainWindow(), "Change element type", "Click exactly on a point element from the placement list.")
            except Exception as e:
                logger.debug(f"Error in ChangeElementTypeTool.canvasReleaseEvent: {e}")
            return

        # Ask for new type (combo)
        names = self._element_names()
        try:
            current = hit_layer.name()
        except Exception:
            current = ""
        # An element in "Patch Panel" or "Nastavci" is of the type the schema
        # takes that name for: offered first, and OK on it changes nothing, as
        # on an element in a layer of the type's own name (WP5-FU-37)
        if current not in names and canonical_layer_name(current) in names:
            current = canonical_layer_name(current)
        try:
            new_name, ok = QInputDialog.getItem(
                self.iface.mainWindow(), "Change element type", "New type:",
                names, max(0, names.index(current)) if current in names else 0, False
            )
        except Exception:
            new_name, ok = (names[0] if names else "", True)

        if not ok or not new_name or new_name == current:
            return

        try:
            self.core._change_element_type(hit_layer, hit_fid, new_name)
            try:
                self.iface.messageBar().pushSuccess("Change element type", f"Element changed to: {new_name}")
            except Exception as e:
                logger.debug(f"Error in ChangeElementTypeTool.canvasReleaseEvent: {e}")
        except Exception as e:
            try:
                QMessageBox.critical(self.iface.mainWindow(), "Change element type", f"Error: {e}")
            except Exception as e:
                logger.debug(f"Error in ChangeElementTypeTool.canvasReleaseEvent: {e}")
        finally:
            try:
                self.canvas.unsetMapTool(self)
            except Exception as e:
                logger.debug(f"Error in ChangeElementTypeTool.canvasReleaseEvent: {e}")


__all__ = ['PlaceElementTool', 'ChangeElementTypeTool']
