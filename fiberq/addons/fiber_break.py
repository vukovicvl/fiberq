from datetime import datetime

from qgis.PyQt.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from ..utils.compat import FieldType, new_field
from qgis.PyQt.QtWidgets import QMessageBox
from qgis.core import (
    QgsDistanceArea,
    QgsFeature,
    QgsGeometry,
    QgsMarkerSymbol,
    QgsPointXY,
    QgsProject,
    QgsSimpleMarkerSymbolLayer,
    QgsSingleSymbolRenderer,
    QgsUnitTypes,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.gui import QgsMapTool, QgsVertexMarker

from ..core.cable_links import LINK_COLUMN_MARK, link_fields, mark_link_column, owns_link_column, write_link
from ..i18n import safe_format
from ..utils.errors import OperationErrors, check_commit, describe
from ..utils.logger import get_logger

logger = get_logger(__name__)


def _break_operation() -> str:
    """Title on the message-bar entries this module pushes."""
    src = QT_TRANSLATE_NOOP('FiberQBreak', "Fiber break")
    return QCoreApplication.translate('FiberQBreak', src)


def _first_part(geometry):
    """The vertices of ``geometry``'s first line part, as QgsPointXY; [] when it has none."""
    try:
        if geometry.isMultipart():
            multi = geometry.asMultiPolyline()
            return [QgsPointXY(p) for p in multi[0]] if multi else []
        polyline = geometry.asPolyline()
        return [QgsPointXY(p) for p in polyline] if polyline else []
    except (RuntimeError, TypeError, ValueError):
        return []


def _measurer(crs):
    """What measures a break's distance: metres on the ellipsoid of ``crs``, the CRS the click was made in."""
    da = QgsDistanceArea()
    da.setSourceCrs(crs, QgsProject.instance().transformContext())
    da.setEllipsoid(crs.ellipsoidAcronym())
    return da


def distance_along(geometry, point, layer, crs, errors):
    """How far along the cable ``geometry`` of ``layer`` the point of it nearest ``point`` lies.

    ``(metres, that point)``: from the start of the cable's first part, walking
    its segments up to the one the point is on, in metres on the ellipsoid of
    ``crs``, the CRS the click was made in (the canvas's at the click). A
    point that cannot be located on the cable is measured from the start,
    and ``errors`` says so; ``(None, point)`` when the cable has no line part.
    The fibre break tool records what it gives, and Cut infrastructure
    measures a break again with it once the break lies on a cut part that
    does not start where the cable did.
    """
    # U16: the call answers (sqrDist, closestPoint, indexOfClosestVertexAfter,
    # leftOf), and v1.5.0 unpacked the FOURTH value as the segment index:
    # leftOf, -1 or +1 depending on which SIDE of the cable the user clicked
    # (measured on 3.44.15 and 4.0.3 against a four-vertex line), so the
    # distance was measured from the wrong vertex for every click except one
    # on the first segment, and changed with the side clicked for the same
    # break. The value is what a splicing crew drives to.
    try:
        _, snapped, index_after, _left_of = geometry.closestSegmentWithContext(point)
        # The closest segment runs from vertex index_after - 1 to vertex
        # index_after, so the segment's own index is one less.
        seg_index = int(index_after) - 1
    except (AttributeError, TypeError, ValueError) as exc:
        # Measuring from the start is the safe fallback, and it is said out
        # loud: a silently wrong break distance is the defect above.
        errors.add(layer.name(), f"could not locate the break along the cable: {describe(exc)}")
        snapped, seg_index = point, 0
    pts = _first_part(geometry)
    if not pts:
        return None, snapped
    da = _measurer(crs)
    seg_index = min(max(seg_index, 0), max(0, len(pts) - 2))
    total = 0.0
    for i in range(1, seg_index + 1):
        total += da.measureLine(pts[i - 1], pts[i])
    try:
        partial = da.measureLine(pts[seg_index], snapped)
    except (IndexError, TypeError, ValueError) as exc:
        errors.add(layer.name(), f"could not measure the last stretch to the break: {describe(exc)}")
        partial = 0.0
    return float(total + partial), snapped


class FiberBreakTool(QgsMapTool):
    """
    Klik na kabl upisuje tačku u sloj 'Fiber break' sa atributima:
    - cable_layer_id (str)
    - cable_fid (int)
    - distance_m (float)  udaljenost duž polilinije do mesta prekida
    - segments_hit (int)  heuristika (=1)
    - vreme (str, 'YYYY-MM-DD HH:MM')

    Zadržava kompatibilnost sa postojećim stilom (polje 'naziv' za label).
    """

    def __init__(self, iface):
        super().__init__(iface.mapCanvas())
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.snap_marker = QgsVertexMarker(self.canvas)
        self.snap_marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        self.snap_marker.setPenWidth(2)
        self.snap_marker.setIconSize(12)
        self.snap_marker.hide()

    def _apply_break_field_aliases(self, layer: QgsVectorLayer):
        """Set English field aliases for the Fiber break layer (user view)."""
        if layer is None:
            return

        try:
            alias_map = {
                "naziv": "Name",
                "cable_layer_id": "Cable layer ID",
                "cable_fid": "Cable feature ID",
                "cable_uuid": "Cable FiberQ UUID",
                "distance_m": "Distance (m)",
                "segments_hit": "Segments hit",
                "vreme": "Time",
            }
            fields = layer.fields()
            if fields.indexOf("cable_uuid") != -1 and not owns_link_column(layer):
                # A column of the user's own (core/cable_links.py): left as it is.
                del alias_map["cable_uuid"]
            for field_name, alias in alias_map.items():
                idx = fields.indexOf(field_name)
                if idx != -1:
                    layer.setFieldAlias(idx, alias)

            try:
                layer.updateFields()
            except Exception as exc:
                logger.debug(f"Error in FiberBreakTool._apply_break_field_aliases: {exc}")

            try:
                layer.triggerRepaint()
            except Exception as exc:
                logger.debug(f"Error in FiberBreakTool._apply_break_field_aliases: {exc}")
        except Exception as exc:
            logger.debug(f"Error in FiberBreakTool._apply_break_field_aliases: {exc}")

    def _apply_break_style(self, layer: QgsVectorLayer):
        """
        Stil za 'Fiber break':

        1) Prvo probamo da učitamo QML stil iz styles/Fiber break.qml
           – isti onaj koji koristi Preview Map.
        2) Ako to omane iz bilo kog razloga, padamo na stari "mali crni krug" u mm.
        """
        if layer is None:
            return

        try:
            import os

            plugin_dir = os.path.dirname(os.path.dirname(__file__))
            qml_path = os.path.join(plugin_dir, "styles", "Fiber break.qml")
            if os.path.exists(qml_path):
                # The QML's custom properties replace the layer's: FiberQ's
                # mark on its cable_uuid column (core/cable_links.py) is kept.
                mark = layer.customProperty(LINK_COLUMN_MARK)
                layer.loadNamedStyle(qml_path)
                if mark is not None:
                    layer.setCustomProperty(LINK_COLUMN_MARK, mark)
                layer.triggerRepaint()
                return
        except Exception as e:
            logger.debug(f"could not load Fiber break QML style: {e}")

        try:
            from qgis.PyQt.QtGui import QColor
        except Exception:
            return

        try:
            marker = QgsSimpleMarkerSymbolLayer()
            marker.setShape(QgsSimpleMarkerSymbolLayer.Shape.Circle)
            marker.setSize(2.4)
            marker.setSizeUnit(QgsUnitTypes.RenderUnit.RenderMillimeters)
            marker.setColor(QColor(0, 0, 0))
            marker.setOutlineColor(QColor(0, 0, 0))
            marker.setOutlineWidth(0.2)
            marker.setOutlineWidthUnit(QgsUnitTypes.RenderUnit.RenderMillimeters)

            sym = QgsMarkerSymbol()
            sym.changeSymbolLayer(0, marker)

            layer.setRenderer(QgsSingleSymbolRenderer(sym))
            layer.setLabelsEnabled(False)
            layer.triggerRepaint()
        except Exception as exc:
            logger.debug(f"Error in FiberBreakTool._apply_break_style: {exc}")

    def _on_scale_changed(self):
        """
        Više nam ne treba dinamičko skaliranje.
        Stil je već u ekranskim jedinicama (milimetri),
        tako da ovde namerno ne radimo ništa.
        """
        return

    def _ensure_break_layer(self) -> QgsVectorLayer:
        """
        Return existing Fiber break layer or create it.

        Backward compatible with old name 'Prekid vlakna'.
        """
        proj = QgsProject.instance()

        for lyr in proj.mapLayers().values():
            try:
                is_break_layer = (
                    isinstance(lyr, QgsVectorLayer)
                    and lyr.geometryType() == QgsWkbTypes.GeometryType.PointGeometry  # noqa: W503
                    and lyr.name() in ("Prekid vlakna", "Fiber break")  # noqa: W503
                )
                if not is_break_layer:
                    continue

                if lyr.name() == "Prekid vlakna":
                    try:
                        lyr.setName("Fiber break")
                    except Exception as exc:
                        logger.debug(f"Error in FiberBreakTool._ensure_break_layer: {exc}")

                self._apply_break_style(lyr)
                self._apply_break_field_aliases(lyr)

                # False where the column cannot be added (reason logged); the
                # break is then recorded without an ID.
                from ..utils.uuid_utils import ensure_uuid_field

                ensure_uuid_field(lyr)

                return lyr
            except Exception as e:
                logger.debug(f"skipping layer while locating Fiber break layer: {e}")
                continue

        crs_authid = self.canvas.mapSettings().destinationCrs().authid()
        vl = QgsVectorLayer(f"Point?crs={crs_authid}", "Fiber break", "memory")
        pr = vl.dataProvider()
        pr.addAttributes(
            [
                new_field("naziv", FieldType.String),
                new_field("cable_layer_id", FieldType.String),
                new_field("cable_fid", FieldType.Int),
                new_field("cable_uuid", FieldType.String),
                new_field("distance_m", FieldType.Double),
                new_field("segments_hit", FieldType.Int),
                new_field("vreme", FieldType.String),
                new_field("fiberq_uuid", FieldType.String),
            ]
        )
        vl.updateFields()
        mark_link_column(vl)

        proj.addMapLayer(vl)
        self._apply_break_style(vl)
        self._apply_break_field_aliases(vl)
        return vl

    def _iter_line_layers(self):
        """Cable layers only.

        This used to yield every line layer in the project, so a click near a
        trench recorded the break against Route (or a duct) in cable_layer_id --
        seen in a real project. A fiber break is a break in a fibre; nothing else
        is a legitimate target, and the reference is written as a cable id.
        """
        from ..utils.helpers import is_cable_layer

        for lyr in QgsProject.instance().mapLayers().values():
            try:
                if (
                    isinstance(lyr, QgsVectorLayer)
                    and lyr.geometryType() == QgsWkbTypes.GeometryType.LineGeometry  # noqa: W503
                    and lyr.isValid()  # noqa: W503
                    and is_cable_layer(lyr)  # noqa: W503
                ):
                    yield lyr
            except Exception as e:
                logger.debug(f"skipping layer while iterating line layers: {e}")
                continue

    def canvasMoveEvent(self, event):
        point = self.toMapCoordinates(event.pos())
        self.snap_marker.setCenter(point)
        self.snap_marker.show()

    def canvasReleaseEvent(self, event):
        """Record a fibre break where the user clicked.

        A Qt slot, so it must not raise: anything escaping reaches QGIS's
        "unhandled Python error" dialog, which tells the user about a traceback
        instead of about their cable.
        """
        if event.button() != Qt.MouseButton.LeftButton:
            return
        with OperationErrors(_break_operation(), self.iface, absorb=True) as errors:
            self._record_break(self.toMapCoordinates(event.pos()), errors)

    def _record_break(self, map_pt, errors) -> None:
        """The body of :meth:`canvasReleaseEvent`, free to raise.

        Hardened as its caller is: splitting a slot into "must not raise" and
        "may raise" only helps if the half that may raise is still watched.
        """
        map_pt_geom = QgsGeometry.fromPointXY(map_pt)

        nearest = None
        nearest_dist = None
        for lyr in self._iter_line_layers():
            for feat in lyr.getFeatures():
                try:
                    geom = feat.geometry()
                    if geom is None:
                        continue
                    dist = geom.distance(map_pt_geom)
                except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
                    # Skipping in silence changes which cable the break is
                    # recorded against, and the user has no way to notice.
                    errors.add(lyr.name(), f"feature {feat.id()}: {describe(exc)}")
                    continue

                if nearest_dist is None or (dist is not None and dist < nearest_dist):
                    nearest = (lyr, feat)
                    nearest_dist = dist

        if not nearest:
            QMessageBox.warning(self.iface.mainWindow(), "Fiber break", "No cable found nearby.")
            return

        lyr, feat = nearest
        geom = feat.geometry()

        # The distance along the cable, measured in the canvas's CRS as the
        # click is: Cut infrastructure measures a break again with the same
        # function, in the CRS its own click was made in.
        distance_m, snapped_pt = distance_along(geom, map_pt, lyr, self.canvas.mapSettings().destinationCrs(), errors)
        if distance_m is None:
            QMessageBox.warning(
                self.iface.mainWindow(),
                "Fiber break",
                "Cable geometry is not a line.",
            )
            return

        ev_layer = self._ensure_break_layer()
        if ev_layer is None:
            errors.add(None, QCoreApplication.translate(
                'FiberQBreak', "there is no fibre break layer to write to"))
            return

        # R9: a pre-1.0 break layer calls the pair kabl_layer_id / kabl_fid,
        # and writing the modern name into it raises KeyError rather than
        # missing quietly. No such layer has been found in the wild, which is
        # exactly why it is worth resolving here instead of waiting for one.
        fields = link_fields(ev_layer)
        if not fields.layer_id:
            src = QT_TRANSLATE_NOOP(
                'FiberQBreak',
                "'{layer}' has no cable reference columns, so the break was not recorded")
            errors.add(ev_layer.name(), safe_format(
                QCoreApplication.translate('FiberQBreak', src), src, layer=ev_layer.name()))
            return

        ev = QgsFeature(ev_layer.fields())
        ev.setGeometry(QgsGeometry.fromPointXY(snapped_pt if snapped_pt else map_pt))
        ev["naziv"] = "Fiber break"

        try:
            # The pair, and the cable's FiberQ ID where the layer has the
            # column and the ID names that cable (core/cable_links.py).
            write_link(ev, fields, lyr, feat, link_layer=ev_layer, errors=errors)
        except (TypeError, ValueError) as exc:
            # -1 is this layer's "the feature id did not survive", and a break
            # that cannot name its cable is worth saying out loud.
            ev[fields.layer_id] = lyr.id()
            ev[fields.fid] = -1
            errors.add(lyr.name(), f"could not record which cable broke: {describe(exc)}")

        ev["distance_m"] = round(distance_m, 3)
        ev["segments_hit"] = 1
        ev["vreme"] = datetime.now().strftime("%Y-%m-%d %H:%M")

        try:
            from ..utils.uuid_utils import set_feature_uuid

            set_feature_uuid(ev)
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError) as exc:
            # Without an identity the break does not travel into a bundle and
            # cannot be matched on the way back.
            errors.add(None, f"could not give the break an identity: {describe(exc)}")

        ev_layer.startEditing()
        if not ev_layer.addFeature(ev):
            errors.add(ev_layer.name(), QCoreApplication.translate(
                'FiberQBreak', "the break point was rejected by the layer"))
            return
        if not check_commit(ev_layer, errors):
            return
        ev_layer.triggerRepaint()

        seg_count = max(0, len(_first_part(geom)) - 1)
        msg = (
            f"Cable layer: {lyr.name()} • "
            f"Feature #{int(feat.id())} • "
            f"Distance: {round(distance_m, 2)} m • "
            f"Segments: {seg_count}"
        )
        if not errors.failed:
            # No cheerful summary on top of a reported failure: a user who
            # reads both learns to read neither.
            try:
                self.iface.messageBar().pushInfo(_break_operation(), msg)
            except (AttributeError, RuntimeError, TypeError):
                QMessageBox.information(self.iface.mainWindow(), _break_operation(), msg)

        self.snap_marker.setCenter(snapped_pt if snapped_pt else map_pt)
        self.snap_marker.show()

    def canvasPressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.canvas.unsetMapTool(self)
            try:
                self.iface.actionPan().trigger()
            except Exception as exc:
                logger.debug(f"Error in FiberBreakTool.canvasPressEvent: {exc}")
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.canvas.unsetMapTool(self)
            try:
                self.iface.actionPan().trigger()
            except Exception as exc:
                logger.debug(f"Error in FiberBreakTool.keyPressEvent: {exc}")

    def deactivate(self):
        """
        Poziva se automatski kada korisnik promeni alat.
        Ovde sakrivamo krstić da ne ostaje na mapi.
        """
        try:
            if self.snap_marker is not None:
                self.snap_marker.hide()
        except Exception as exc:
            logger.debug(f"Error in FiberBreakTool.deactivate: {exc}")

        super().deactivate()
