# pyright: reportMissingImports=false, reportMissingModuleSource=false
from types import SimpleNamespace

from qgis.PyQt.QtCore import QT_TRANSLATE_NOOP, Qt, QCoreApplication
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import (
    QAction, QMessageBox, QInputDialog, QDialog, QVBoxLayout, QLabel, QDialogButtonBox,
    QFileDialog)
from qgis.core import (
    QgsVectorLayer,
    QgsProject, QgsFeature, QgsFeatureRequest,
    QgsGeometry, QgsPointXY, QgsWkbTypes,
    QgsSymbol, QgsUnitTypes, QgsCoordinateTransform
)
from qgis.PyQt.QtGui import QIcon, QColor

# =============================================================================
# Phase 1.1: Icon and Translation helpers moved to utils/helpers.py
# =============================================================================
from .utils.helpers import (
    # Icon loading functions
    _load_icon,
    # Language/i18n functions
    _get_lang,
    _set_lang,
)

# =============================================================================
# WP1: Qt translation catalogues (self-contained, no plugin-internal imports)
# =============================================================================
from .i18n import (
    available_languages,
    effective_language,
    forget_unpicked_language,
    install_translator,
    language_name,
    mark_language_picked,
    remove_translator,
    safe_format,
)
# R9: a pre-1.0 project stores the slack->cable reference under its Serbian
# name, and reading the modern one raises KeyError instead of missing quietly.
from .core import feature_links, link_entries
from .core import interchange_fields as fm
# WP5-FU-18: FiberQ's own slack commands re-total their cables themselves.
from .core.link_sync import fiberq_retotals
# Q21: what a route end may sit on, for Route correction's check and Correct.
from .core import route_ends
from .utils import file_filters
from .utils.geometry import line_endpoint, line_part_count, transformed
from .utils.spatial import box_around
from .models.schema import canonical_layer_name
from .utils.commit_window import plain_edit_mode
from .utils.errors import OperationErrors, check_commit, commit_and_take_ids, describe, report_error
from .utils.uuid_utils import (FIBERQ_UUID_FIELD, bind_carrier, bind_carriers, carrier, forget_trusted, is_trusted,
                               needs_check, trust_once)

# =============================================================================
# Phase 5.1: Logging infrastructure
# =============================================================================
from .utils.logger import get_logger

# Module logger
logger = get_logger(__name__)

# For backward compatibility with QSettings import
try:
    from qgis.PyQt.QtCore import QSettings
except Exception:
    QSettings = None

# =============================================================================
# Phase 1.2: Pro License functions moved to core/license_manager.py
# =============================================================================
from .core.license_manager import (  # noqa: E402
    _fiberq_check_pro,
)

# =============================================================================
# Phase 1.3: Layer utility functions moved to core/layer_manager.py
# =============================================================================
from .core.layer_manager import (  # noqa: E402
    # Element definitions
    ELEMENT_DEFS,
    NASTAVAK_DEF,
    # Element layer functions
    _ensure_element_layer_with_style,
    _copy_attributes_between_layers,
    # Service area functions
    _create_region_from_selection,
)

# GeoPackage export (WP4 R1). The inline copy that used to live in
# layer_manager is gone: it ran silently whenever delegation to this function
# raised, opened a SECOND save dialog with no explanation, and -- if the user
# cancelled that one -- reported nothing at all. What it wrote carried no
# _fiberq_metadata table, which is the table FiberQ Designer reads, and it said
# "All layers saved to..." in green regardless.
from .core.export_manager import save_all_layers_to_gpkg  # noqa: E402

# Re-exported for ui/ (objects_ui, routing_ui); pending WP2 extraction
from .core.layer_manager import (  # noqa: E402, F401
    _ensure_objects_layer,
    _stylize_objects_layer,
)

# =============================================================================
# Phase 1.1: The following functions were moved to utils/helpers.py:
# - _fiberq_translate, _apply_text_and_tooltip, _apply_menu_language, _element_icon_for
# =============================================================================

from qgis.gui import QgsVertexMarker  # noqa: E402
from .utils.compat import FieldType, new_field  # noqa: E402
from qgis.PyQt import sip  # noqa: E402
import os  # noqa: E402

# === FIXED LABEL UTILITY (screen-fixed text in mm) ===
# =============================================================================
# Phase 1.3: The following functions/constants were moved to core/layer_manager.py:
# - _apply_fixed_text_label, _normalize_name, _default_fields_for
# - ELEMENT_DEFS, NASTAVAK_DEF
# =============================================================================


def _apply_element_aliases(layer):
    """Apply English field aliases to element layers (ODF, OTB, TB, etc.).

    Delegates to utils.field_aliases module.
    """
    from .utils.field_aliases import apply_element_aliases
    apply_element_aliases(layer)


# ============================================================================
# FiberQ v2.0 - Refactored Main Plugin
# ============================================================================
# This file has been refactored from v1 with the following changes:
# - Serbian identifiers translated to English
# - Constants extracted to utils/constants.py
# - Element definitions extracted to models/element_defs.py
# - Color catalogs extracted to models/color_catalogs.py
# - Configuration management in core/config_manager.py
# - Improved code organization and documentation
# ============================================================================

# PrePlaceAttributesDialog moved to dialogs/element_dialog.py (Phase 4)
pass
# === UI GROUPS (modular menus/buttons) ===
# RoutingUI moved to ui/routing_ui.py (Phase 5)
from .ui.routing_ui import RoutingUI  # noqa: E402


# DrawingsUI moved to ui/drawings_ui.py (Phase 5)
from .ui.drawings_ui import DrawingsUI  # noqa: E402

# CableLayingUI moved to ui/cable_ui.py (Phase 5)
from .ui.cable_ui import CableLayingUI  # noqa: E402

# ElementPlacementUI moved to ui/elements_ui.py (Phase 5)
from .ui.elements_ui import ElementPlacementUI  # noqa: E402

# DuctingUI moved to ui/ducting_ui.py (Phase 5)
from .ui.ducting_ui import DuctingUI  # noqa: E402

# SelectionUI moved to ui/selection_ui.py (Phase 5)
from .ui.selection_ui import SelectionUI  # noqa: E402

# Internal values written to field "tip_trase"
TRASA_TYPE_OPTIONS = ["vazdusna", "podzemna", "kroz objekat"]

# Labels for dialog display (user view)
TRASA_TYPE_LABELS = {
    "vazdusna": "Aerial",
    "podzemna": "Underground",
    "kroz objekat": "Through the object",
}

# Reverse mapping: EN labela -> SR kod
TRASA_LABEL_TO_CODE = {v: k for k, v in TRASA_TYPE_LABELS.items()}


# === BOM Report dialog ===


class FiberQPlugin:
    def _ensure_plugin_svg_search_path(self):
        """Ensure plugin SVG icons resolve (styles may reference only filenames)."""
        try:
            from qgis.core import QgsApplication
            import os
            svg_dir = os.path.join(os.path.dirname(__file__), 'resources', 'map_icons')
            paths = list(QgsApplication.svgPaths() or [])
            if svg_dir and os.path.isdir(svg_dir) and svg_dir not in paths:
                QgsApplication.setSvgPaths(paths + [svg_dir])
        except Exception as e:
            logger.debug(f"Could not set SVG search path: {e}")

    def _fiberq_apply_language(self, lang):
        """Apply language to toolbar actions, drop-down menus, and common dialogs."""
        try:
            self._fiberq_lang = lang
        except Exception as e:
            logger.debug(f"Could not set language attribute: {e}")

        # Widget text is NOT rewritten here. Translation is done by the QTranslator
        # installed at plugin construction, so every label is already in the right
        # language by the time it is built.
        #
        # The old code walked self.actions calling _apply_text_and_tooltip(), which
        # routed through the legacy English<->Serbian map in utils/helpers.py. That
        # map dispatches on `lang == 'en'` and sends EVERY other language down the
        # English->Serbian branch -- so with a real language selector, choosing
        # French relabelled the toolbar in Serbian. Rewriting live also fought the
        # QTranslator for ownership of the same strings.

        # Update the language selector check-states and caption. Nothing is
        # stored here: this also runs at every start, and storing what was
        # merely shown wrote "English" on the first start, after which FiberQ's
        # own choice outranked QGIS's language for good (i18n.current_locale).
        # Only an explicit pick, _fiberq_set_language, stores a choice.
        try:
            self._fiberq_sync_language_selector(lang)
        except Exception as e:
            logger.warning(f"Could not update language selector: {e}")

    def _fiberq_sync_language_selector(self, lang):
        """Reflect ``lang`` in the toolbar language button and its menu."""
        actions = getattr(self, '_fiberq_lang_actions', None) or {}
        for code, action in actions.items():
            try:
                action.setChecked(code == lang)
            except RuntimeError as e:
                logger.warning(f"Language menu action for '{code}' is gone: {e}")

        button = getattr(self, '_fiberq_lang_button', None)
        if button is not None:
            try:
                button.setText(language_name(lang))
                button.setToolTip(self.tr("Interface language"))
            except RuntimeError as e:
                logger.warning(f"Language button is gone: {e}")

    def _fiberq_set_language(self, code):
        """Store the chosen UI language and tell the user a restart is needed.

        The QTranslator is installed once, at plugin construction, so switching
        language cannot take effect until QGIS reloads the plugin.
        """
        if not code:
            return
        _set_lang(code)
        mark_language_picked()
        self._fiberq_apply_language(code)
        QMessageBox.information(
            self.iface.mainWindow(),
            self.tr("Interface language"),
            self.tr("Language set to {language}.\n\n"
                    "Language will change when QGIS restarts.").format(language=language_name(code))
        )
    # === BOM: otvori dijalog ===

    def open_bom_dialog(self):
        try:
            dlg = _BOMDialog(self.iface, parent=self.iface.mainWindow())
            try:
                dlg.apply_language(_get_lang())
            except Exception as e:
                logger.debug(f"Could not apply language to BOM dialog: {e}")
            dlg.exec()
        except Exception as e:
            #: Error-dialog title. "BOM" = Bill of Materials (costed list of
            #: materials for the design), NOT the Unicode byte-order mark.
            QMessageBox.critical(self.iface.mainWindow(), self.tr("BOM report"),
                                 self.tr("Error: {details}").format(details=e))

    # === LOCATOR: helper methods ===
    def open_locator_dialog(self):
        # Otvori dijalog za unos adrese i centriranje mape.
        try:
            dlg = LocatorDialog(self)
            dlg.exec()
        except Exception as e:
            #: Title of an error box. FiberQ's OWN address-finder dialog
            #: (the "Locator" toolbar button), NOT the QGIS "Locator" search
            #: bar - do not reuse the QGIS translation. Sense: address finder.
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Locator"),
                                 self.tr("Error opening locator: {details}").format(details=e))

    def _center_and_mark_wgs84(self, lon, lat, label=None):
        # Pomeri mapu na zadate WGS84 koordinate (lon, lat) i postavi marker.
        canvas = self.iface.mapCanvas()
        try:
            from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject
            # The integer constructor is deprecated in QGIS 4 (it warns on every
            # call); the authid string works on 3.22 and 4 alike.
            wgs84 = QgsCoordinateReferenceSystem('EPSG:4326')
            dest = canvas.mapSettings().destinationCrs()
            xform = QgsCoordinateTransform(wgs84, dest, QgsProject.instance())
            pt = xform.transform(QgsPointXY(lon, lat))
        except Exception as e:
            logger.debug(f"Coordinate transform failed, using raw coordinates: {e}")
            pt = QgsPointXY(lon, lat)

        # Center and zoom
        try:
            canvas.setCenter(pt)
            canvas.zoomScale(1500)
            canvas.refresh()
        except Exception as e:
            logger.warning(f"Could not center map: {e}")

        # Mark with marker (remove previous if exists)
        try:
            if hasattr(self, "_locator_marker") and self._locator_marker is not None:
                try:
                    self.iface.mapCanvas().scene().removeItem(self._locator_marker)
                except Exception as e:
                    logger.debug(f"Could not remove marker from scene: {e}")
                    try:
                        self._locator_marker.hide()
                    except Exception as e2:
                        logger.debug(f"Could not hide old marker: {e2}")
                self._locator_marker = None

            m = QgsVertexMarker(canvas)
            m.setCenter(pt)
            m.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
            m.setIconSize(18)
            m.setPenWidth(3)
            try:
                m.setColor(QColor(255, 0, 0))
            except Exception as e:
                logger.debug(f"Could not set marker color: {e}")
            m.show()
            self._locator_marker = m
        except Exception as e:
            logger.warning(f"Could not create locator marker: {e}")

        if label:
            try:
                self.iface.messageBar().pushInfo("Locator", f"Found: {label}")
            except Exception as e:
                logger.debug(f"Could not show message bar info: {e}")

    # ------------------------------------------------------------------
    # WP2 - project validation
    # ------------------------------------------------------------------

    def _ensure_validation_panel(self):
        """Create the results dock on first use and keep a reference to it."""
        panel = getattr(self, '_validation_panel', None)
        if panel is not None:
            return panel

        from qgis.PyQt.QtCore import Qt as _Qt
        from .ui.validation_panel import ValidationPanel

        panel = ValidationPanel(self.iface.mainWindow())
        panel.rerunRequested.connect(self.run_validation)
        panel.issueActivated.connect(self._zoom_to_issue)
        panel.exportRequested.connect(self.export_validation_report)
        self.iface.addDockWidget(_Qt.DockWidgetArea.RightDockWidgetArea, panel)
        self._validation_panel = panel
        return panel

    def run_validation(self):
        """Run the WP2 validation engine and show the results.

        Deliberately thin: every rule lives in core.validation_manager /
        validation_rules, so this only wires the engine to the UI.
        """
        from datetime import datetime

        from . import __version__ as _plugin_version
        from .core.validation_manager import run_validation as _run
        from .i18n import safe_format

        panel = self._ensure_validation_panel()
        panel.set_busy(True)
        try:
            result = _run(
                timestamp=datetime.now().isoformat(timespec='seconds'),
                plugin_version=_plugin_version,
            )
        except Exception as e:
            # The runner is documented never to raise; if it somehow does, say so
            # rather than leaving the panel stuck on "Validating...".
            logger.warning(f"Validation failed: {e}")
            panel.set_busy(False)
            panel.set_result(None)
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Validation could not run: {details}')
            self.iface.messageBar().pushWarning(
                'FiberQ', safe_format(self.tr(src), src, details=e))
            return
        panel.set_busy(False)
        panel.set_result(result)
        panel.show()
        panel.raise_()

        counts = result.counts_by_severity()
        summary = ', '.join([
            self.tr('%n error(s)', '', counts['error']),
            self.tr('%n warning(s)', '', counts['warning']),
            self.tr('%n info', '', counts['info']),
        ])
        bar = self.iface.messageBar()
        if counts['error']:
            bar.pushWarning('FiberQ', summary)
        elif result.issues:
            bar.pushInfo('FiberQ', summary)
        elif result.rule_errors:
            # No issues, but not a clean project: some rules never got to look.
            bar.pushWarning('FiberQ', self.tr(
                '%n rule(s) failed to run; the rules that did found no issues',
                '', len(result.rule_errors)))
        else:
            # Name the scope: "no issues" from fifteen rules and "no issues"
            # from a project the rules found nothing to check in read alike.
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin', 'Validation found no issues ({rules} rules, {layers} layers).')
            bar.pushSuccess('FiberQ', safe_format(
                self.tr(src), src,
                rules=len(result.ran_rules), layers=len(result.feature_counts or {})))

        # Pushed after the summary, so it is the message the bar shows: the bar
        # shows the newest and counts the rest as "1 more", and a summary of
        # errors is a warning, which never times out to let an older one through.
        if result.config_problems:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Some of this project's validation settings could not be used, and the "
                "defaults stood in for them: {details}")
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src, details='; '.join(result.config_problems)))

    def export_validation_report(self):
        """Save the current validation result as HTML, JSON or CSV.

        The format follows the extension the user picks, so the selected filter
        and a hand-typed name can never disagree about what gets written.
        """
        import os

        from qgis.PyQt.QtWidgets import QFileDialog

        from .core.validation_report import FORMATS, format_for_path, write_report
        from .i18n import safe_format

        panel = getattr(self, '_validation_panel', None)
        result = panel.result() if panel is not None else None
        if result is None:
            self.iface.messageBar().pushInfo(
                'FiberQ', self.tr('Run a validation before exporting a report.'))
            return

        filters = ';;'.join(
            f'{label} (*.{ext})' for ext, (label, _) in FORMATS.items())
        suggested = (result.project_name or 'fiberq').strip() or 'fiberq'
        suggested = ''.join(c if c.isalnum() or c in '-_' else '_' for c in suggested)

        path, chosen = QFileDialog.getSaveFileName(
            self.iface.mainWindow(), self.tr('Export validation report'),
            f'{suggested}-validation.html', filters)
        if not path:
            return

        # A name typed without an extension would otherwise be written as HTML
        # regardless of the filter picked in the dialog.
        if not os.path.splitext(path)[1]:
            for ext, (label, _) in FORMATS.items():
                if chosen.startswith(label):
                    path = f'{path}.{ext}'
                    break

        try:
            fmt = write_report(result, path, format_for_path(path))
        except OSError as e:
            logger.warning(f"Could not write validation report: {e}")
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Could not save the report: {details}')
            self.iface.messageBar().pushWarning(
                'FiberQ', safe_format(self.tr(src), src, details=e))
            return

        src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Saved {format} report to {path}')
        self.iface.messageBar().pushSuccess('FiberQ', safe_format(
            self.tr(src), src, format=fmt.upper(), path=os.path.basename(path)))

    def recalculate_lengths(self):
        """Rewrite stored lengths that disagree with their geometry.

        Shows the user what is about to change before writing anything: this
        touches their data, and the numbers it replaces may have been in the
        project for years. Re-runs validation afterwards so the D3 findings it
        was invoked to clear visibly disappear.
        """
        from qgis.PyQt.QtWidgets import QMessageBox

        from .core.length_manager import apply_recalculation, plan_recalculation
        from .i18n import safe_format

        bar = self.iface.messageBar()
        try:
            plan = plan_recalculation()
        except Exception as e:
            logger.warning(f"Length recalculation could not be planned: {e}")
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Could not check lengths: {details}')
            bar.pushWarning('FiberQ', safe_format(self.tr(src), src, details=e))
            return

        if plan.config_problems:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Some of this project's validation settings could not be used, and the "
                "defaults stood in for them: {details}")
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src, details='; '.join(plan.config_problems)))

        if plan.skipped_layers:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                'Skipped {layers}: lengths cannot be measured without an ellipsoid. '
                'Set one in Project Properties > General.')
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src, layers=', '.join(sorted(set(plan.skipped_layers)))))

        if plan.failed_layers:
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Could not check {layers}.')
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src,
                layers=', '.join(sorted(set(plan.failed_layers))[:3])))

        if not plan:
            # Only a clean bill of health when something was actually measured;
            # "everything matches" after skipping every layer is a lie.
            if plan.skipped_layers or plan.failed_layers:
                bar.pushInfo('FiberQ', self.tr(
                    'No lengths were checked. See the warnings above.'))
            elif not plan.layers_seen:
                bar.pushInfo('FiberQ', self.tr(
                    'No FiberQ layers with stored lengths in this project.'))
            else:
                bar.pushSuccess('FiberQ', self.tr(
                    'All stored lengths already match the geometry.'))
            return

        lines = [
            self.tr('%n feature(s) will have their stored length rewritten '
                    'from the drawn geometry.', '', plan.feature_count),
            '',
        ]
        for layer_name, count in sorted(plan.counts_by_layer().items()):
            lines.append(f'  {layer_name}: {count}')

        biggest = plan.largest_change()
        if biggest is not None:
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Largest change: {field} {old} -> {new} on {layer}')
            lines += ['', safe_format(
                self.tr(src), src, field=biggest.field_name,
                old=f'{biggest.old_value:.2f}', new=f'{biggest.new_value:.2f}',
                layer=biggest.layer_name)]

        confirm = QMessageBox(self.iface.mainWindow())
        confirm.setIcon(QMessageBox.Icon.Question)
        confirm.setWindowTitle(self.tr('Recalculate lengths'))
        confirm.setText(self.tr('Recalculate stored lengths?'))
        confirm.setInformativeText('\n'.join(lines))
        confirm.setDetailedText(self.tr(
            'Lengths are measured on the project ellipsoid, the same way the '
            'QGIS measure tool does. Slack values are read but never changed.'))
        confirm.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        confirm.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if confirm.exec() != QMessageBox.StandardButton.Yes:
            return

        outcome = apply_recalculation(plan)

        if outcome.applied:
            bar.pushSuccess('FiberQ', self.tr(
                'Recalculated lengths on %n feature(s).', '', outcome.feature_count))
        if outcome.blocked_by_edits:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                '{layers} left unchanged: save or discard the open edits there, '
                'then run this again.')
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src,
                layers=', '.join(sorted(set(outcome.blocked_by_edits)))))
        if outcome.failures:
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Some layers could not be updated: {details}')
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src, details='; '.join(outcome.failures[:3])))

        # Re-run only if the panel is already open; do not open it unbidden.
        if getattr(self, '_validation_panel', None) is not None:
            self.run_validation()

    def export_interchange_bundle(self):
        """Write the project as a FiberQ interchange bundle (WP3).

        Separate from "Save all layers to GeoPackage" on purpose. That command
        moves where the project lives -- it repoints every layer at the file it
        writes. This one produces a handover artefact and leaves the project
        exactly where it was.

        The format is specified in docs/interchange-format.md.
        """
        import os

        from .core.interchange_bundle import InterchangeBundleWriter
        from .i18n import safe_format
        from .utils.compat import save_file_name

        bar = self.iface.messageBar()
        prj = QgsProject.instance()
        default_dir = os.path.dirname(prj.fileName()) if prj.fileName() else os.path.expanduser('~')

        gpkg_filter = file_filters.named(
            self.tr('GeoPackage bundle'), file_filters.BUNDLE)
        json_filter = file_filters.named(
            self.tr('GeoJSON bundle — a folder, no relations'), file_filters.ANY)
        #: The overwrite prompt is ours, not the file dialog's. A native "file
        #: exists, replace?" can *delete* the target before it hands the path
        #: back, and a deleted bundle has no metadata left to merge -- so
        #: whatever another tool recorded in it is destroyed by the act of
        #: re-exporting, which is the exact defect this format exists to fix.
        #: save_file_name passes DontConfirmOverwrite, which keeps the file
        #: intact and the decision here.
        path, chosen = save_file_name(
            self.iface.mainWindow(),
            self.tr('Export FiberQ interchange bundle'),
            os.path.join(default_dir, 'FiberQ_bundle.gpkg'),
            f'{gpkg_filter};;{json_filter}',
        )
        if not path:
            return
        if not self._confirm_bundle_overwrite(path, chosen == json_filter):
            return

        writer = InterchangeBundleWriter(prj)
        try:
            if chosen == json_filter:
                # GeoJSON is one file per element type, so the target is a
                # folder. The .gpkg the dialog suggested is not one.
                if path.lower().endswith('.gpkg'):
                    path = path[:-5]
                result = writer.write_geojson(path)
            else:
                result = writer.write(path)
        except Exception as e:
            logger.warning(f"Interchange bundle export failed: {e}")
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Could not write the bundle: {details}')
            bar.pushWarning('FiberQ', safe_format(self.tr(src), src, details=e))
            return

        # Every vector layer left out is counted, never implied: the summary below
        # says how many are not part of the bundle (other layer kinds, a raster
        # basemap say, are not looked at). A bundle that quietly dropped a layer and
        # one that had nothing to drop look identical from a success message alone.
        # Which layers, and why, goes only to the debug log.
        for name, reason in result.skipped:
            logger.debug(f"Bundle: not including '{name}' ({reason})")
        for warning in result.warnings:
            bar.pushWarning('FiberQ', warning)

        if not result.ok:
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Bundle export failed: {details}')
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src, details='; '.join(result.errors[:3])))
            return

        src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Wrote {path} — {summary}')
        bar.pushSuccess('FiberQ', safe_format(
            self.tr(src), src,
            path=os.path.basename(result.path), summary=result.summary()))

    def _confirm_bundle_overwrite(self, path, is_geojson):
        """Ask before overwriting, and say what overwriting actually does.

        Worth spelling out rather than a bare "replace?": a bundle can hold data
        this plugin does not model, written by whatever tool the user is
        exchanging with. FiberQ rewrites its own layers and keeps the rest -- but
        only a reader of this dialog would know that, so it says so.
        """
        import os

        from qgis.PyQt.QtWidgets import QMessageBox

        from .i18n import safe_format

        if is_geojson:
            # The dialog suggests a .gpkg name; the GeoJSON profile is a folder.
            target = path[:-5] if path.lower().endswith('.gpkg') else path
            if not os.path.isdir(target):
                return True
            question = QT_TRANSLATE_NOOP(
                'FiberQPlugin', 'The folder {name} already exists. Write the bundle into it?')
            detail = self.tr(
                'The GeoJSON files of the element types this export writes are replaced, '
                'whoever wrote them, and one FiberQ wrote there before for an element type '
                'the project no longer has is removed. _fiberq_metadata.json is rewritten, '
                'keeping the keys other tools stored in it. Other files in the folder are '
                'left alone.')
        else:
            target = path if path.lower().endswith('.gpkg') else path + '.gpkg'
            if not os.path.isfile(target):
                return True
            question = QT_TRANSLATE_NOOP(
                'FiberQPlugin', 'Replace the bundle {name}?')
            detail = self.tr(
                "Its FiberQ layers, and the members and pass-through elements of FiberQ's "
                'own relations and cables, are rewritten from this project -- import the '
                'file first to keep what another tool added to them -- and what FiberQ wrote '
                'there for a layer, relation or cable the project no longer has is removed. '
                'Everything else another tool stored in the file -- its own metadata keys, '
                'tables and rows -- is kept.')

        confirm = QMessageBox(self.iface.mainWindow())
        confirm.setIcon(QMessageBox.Icon.Question)
        confirm.setWindowTitle(self.tr('Export interchange bundle'))
        confirm.setText(safe_format(
            self.tr(question), question, name=os.path.basename(target)))
        confirm.setInformativeText(detail)
        confirm.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        confirm.setDefaultButton(QMessageBox.StandardButton.Yes)
        return confirm.exec() == QMessageBox.StandardButton.Yes

    def import_interchange_bundle(self):
        """Read a FiberQ interchange bundle into this project (WP3).

        Foreign data is adapted *into* FiberQ: features land in FiberQ's own
        layers, with FiberQ's own field names and values. Nothing about the
        plugin's data model changes to accommodate a bundle.

        What FiberQ has no model for -- an element type it lacks, an attribute
        with no column, a side-car table it does not implement -- is kept whole
        and written out again unchanged, rather than being reclassified to the
        nearest thing that fits.
        """
        import os

        from qgis.PyQt.QtWidgets import QFileDialog

        from .core.interchange_import import InterchangeBundleReader
        from .i18n import safe_format

        bar = self.iface.messageBar()
        prj = QgsProject.instance()
        default_dir = os.path.dirname(prj.fileName()) if prj.fileName() else os.path.expanduser('~')

        path, _ = QFileDialog.getOpenFileName(
            self.iface.mainWindow(),
            self.tr('Import FiberQ interchange bundle'),
            default_dir,
            file_filters.named(self.tr('GeoPackage bundle'), file_filters.BUNDLE))
        if not path:
            return

        try:
            result = InterchangeBundleReader(prj).read(path)
        except Exception as e:
            logger.warning(f"Interchange bundle import failed: {e}")
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Could not read the bundle: {details}')
            bar.pushWarning('FiberQ', safe_format(self.tr(src), src, details=e))
            return

        for warning in result.warnings:
            bar.pushWarning('FiberQ', warning)

        if not result.ok:
            src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Import failed: {details}')
            bar.pushWarning('FiberQ', safe_format(
                self.tr(src), src, details='; '.join(result.errors[:3])))
            return

        # Say what was carried rather than imported. An element type FiberQ
        # cannot draw is still in the project and still leaves in the next
        # export, and the user should know it is there.
        if result.unsupported:
            kinds = ', '.join(f'{k} ({n})' for k, n in sorted(result.unsupported.items()))
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                'Carried through unchanged, with no FiberQ layer to draw them in: '
                '{kinds}. They survive the next export.')
            bar.pushInfo('FiberQ', safe_format(self.tr(src), src, kinds=kinds))

        prj.setDirty(True)
        src = QT_TRANSLATE_NOOP('FiberQPlugin', 'Imported {path} — {summary}')
        bar.pushSuccess('FiberQ', safe_format(
            self.tr(src), src,
            path=os.path.basename(path), summary=result.summary()))

    def _zoom_to_issue(self, issue):
        """Centre the canvas on an issue and mark it.

        ``issue.where`` is in the *layer's* CRS, which need not be the canvas
        CRS, so the point is transformed before use -- otherwise a project whose
        layers differ from the canvas would jump somewhere arbitrary.
        """
        where = getattr(issue, 'where', None)
        if not where:
            # Layer-level findings (E1, a layer missing its uuid field) have no
            # coordinate to go to.
            self.iface.messageBar().pushInfo(
                'FiberQ', self.tr('This issue is not tied to a map location.'))
            return

        try:
            canvas = self.iface.mapCanvas()
            point = QgsPointXY(float(where[0]), float(where[1]))

            source = None
            layer = QgsProject.instance().mapLayer(getattr(issue, 'layer_id', '') or '')
            if layer is not None:
                source = layer.crs()
            dest = canvas.mapSettings().destinationCrs()
            if source is not None and source.isValid() and dest.isValid() and source != dest:
                xform = QgsCoordinateTransform(source, dest, QgsProject.instance())
                point = xform.transform(point)

            canvas.setCenter(point)
            canvas.refresh()
            self._mark_point(point)
        except Exception as e:
            logger.warning(f"Could not zoom to issue: {e}")

    def _mark_point(self, point):
        """Drop the shared locator marker on a canvas-CRS point."""
        try:
            self.clear_locator_marker()
        except Exception as e:
            logger.debug(f"Could not clear previous marker: {e}")
        try:
            marker = QgsVertexMarker(self.iface.mapCanvas())
            marker.setCenter(point)
            marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
            marker.setIconSize(18)
            marker.setPenWidth(3)
            marker.setColor(QColor(255, 0, 0))
            marker.show()
            self._locator_marker = marker
        except Exception as e:
            logger.warning(f"Could not create marker: {e}")

    def clear_locator_marker(self):
        if hasattr(self, "_locator_marker") and self._locator_marker:
            try:
                self.iface.mapCanvas().scene().removeItem(self._locator_marker)
            except Exception as e:
                logger.debug(f"Could not remove marker from scene, hiding instead: {e}")
                self._locator_marker.hide()
            self._locator_marker = None
            self.iface.mapCanvas().refresh()

    def tr(self, message, disambiguation=None, n=-1):
        """Translate ``message`` using the 'FiberQPlugin' catalogue context.

        The context string must stay exactly equal to the class name: pylupdate
        derives the .ts <context> from the enclosing class, so any other value
        produces entries that never resolve at runtime.

        ``n`` enables Qt's plural handling: pass a count and use the ``%n``
        placeholder in ``message`` (``self.tr('%n item(s)', '', count)``).
        pylupdate then emits a ``numerus="yes"`` entry and the translator gets
        one field per plural form of the target language -- French splits at
        n<=1 vs n>1, Serbian has three forms. The default n=-1 is Qt's
        "not a plural" sentinel, so existing single-argument calls are
        unaffected.
        """
        return QCoreApplication.translate('FiberQPlugin', message, disambiguation, n)

    def __init__(self, iface):
        self.iface = iface
        self.layer = None
        self.toolbar = None
        self.point_tool = None
        self.actions = []
        self.plugin_dir = os.path.dirname(os.path.abspath(__file__))

        # WP1: install the Qt translation catalogue for the current QGIS locale.
        # Keep the reference on self -- a garbage-collected QTranslator stops
        # translating without any error being raised.
        self.translator = None
        try:
            # Before the lookup: an "en" that a pre-1.6.0 start stored, rather
            # than the user, would otherwise outrank QGIS's language for good.
            forget_unpicked_language()
            self.translator = install_translator(self.plugin_dir)
        except (OSError, RuntimeError) as e:
            logger.warning(f"Could not install FiberQ translator: {e}")

        # Language selector state (built in initGui)
        self._fiberq_lang_button = None
        self._fiberq_lang_actions = {}
        self._fiberq_lang_widget_action = None
        self._hk_shortcuts = []
        self.breakpoint_tool = None  # === DODATO ===
        self.selected_cable_type = None
        self.selected_cable_subtype = None

        # Phase 6: Initialize LayerManager
        try:
            from .core.layer_manager import LayerManager
            self.layer_manager = LayerManager(iface, self)
        except Exception as e:
            logger.warning(f"Could not initialize LayerManager: {e}")
            self.layer_manager = None

        # Phase 7: Initialize StyleManager
        try:
            from .core.style_manager import StyleManager
            self.style_manager = StyleManager(iface, self)
        except Exception as e:
            logger.warning(f"Could not initialize StyleManager: {e}")
            self.style_manager = None

        # Phase 8: Initialize DataManager and ExportManager
        try:
            from .core.data_manager import DataManager
            self.data_manager = DataManager(iface, self)
        except Exception as e:
            logger.warning(f"Could not initialize DataManager: {e}")
            self.data_manager = None

        try:
            from .core.export_manager import ExportManager
            self.export_manager = ExportManager(iface, self)
        except Exception as e:
            logger.warning(f"Could not initialize ExportManager: {e}")
            self.export_manager = None

        # Phase 3.1: Initialize SlackManager
        try:
            from .core.slack_manager import SlackManager
            self.slack_manager = SlackManager(iface, self.layer_manager, self.style_manager)
            # Set callback for cable styling
            self.slack_manager.set_cable_style_callback(lambda lyr: self._stylize_cable_layer(lyr))
        except Exception as e:
            logger.warning(f"Could not initialize SlackManager: {e}")
            self.slack_manager = None

        # Phase 3.2: Initialize RouteManager
        try:
            from .core.route_manager import RouteManager
            self.route_manager = RouteManager(iface, self.style_manager)
        except Exception as e:
            logger.warning(f"Could not initialize RouteManager: {e}")
            self.route_manager = None

        # Phase 3.3: Initialize CableManager
        try:
            from .core.cable_manager import CableManager
            self.cable_manager = CableManager(iface, self.style_manager, self.data_manager, self.route_manager)
        except Exception as e:
            logger.warning(f"Could not initialize CableManager: {e}")
            self.cable_manager = None

        # Phase 3.4: Initialize RelationsManager
        try:
            from .core.relations_manager import RelationsManager
            self.relations_manager = RelationsManager(self.data_manager)
        except Exception as e:
            logger.warning(f"Could not initialize RelationsManager: {e}")
            self.relations_manager = None

        # Phase 3.5: Initialize DrawingManager
        try:
            from .core.drawing_manager import DrawingManager
            self.drawing_manager = DrawingManager(iface, self.layer_manager)
        except Exception as e:
            logger.warning(f"Could not initialize DrawingManager: {e}")
            self.drawing_manager = None

        # Phase 3.6: Initialize PipeManager
        try:
            from .core.pipe_manager import PipeManager
            self.pipe_manager = PipeManager(iface, self.layer_manager, self.style_manager, self.data_manager)
        except Exception as e:
            logger.warning(f"Could not initialize PipeManager: {e}")
            self.pipe_manager = None

        # Phase 3.7: Initialize ColorManager
        try:
            from .core.color_manager import ColorManager
            self.color_manager = ColorManager(iface, self.data_manager)
        except Exception as e:
            logger.warning(f"Could not initialize ColorManager: {e}")
            self.color_manager = None

        # Undo Manager (v1.2 — Feature 2)
        try:
            from .core.undo_manager import FiberQUndoManager
            self.undo_manager = FiberQUndoManager(iface)
        except Exception as e:
            logger.warning(f"Could not initialize UndoManager: {e}")
            self.undo_manager = None

        # Wire undo_manager into core managers that don't have a plugin ref
        if self.undo_manager:
            for mgr_name in ('cable_manager', 'route_manager', 'slack_manager'):
                mgr = getattr(self, mgr_name, None)
                if mgr:
                    mgr.undo_manager = self.undo_manager

        # Command Manager — repeat last command (v1.2 — Feature 3)
        try:
            from .tools.command_manager import CommandManager
            self.command_manager = CommandManager(self)
        except Exception as e:
            logger.warning(f"Could not initialize CommandManager: {e}")
            self.command_manager = None

    # --- FiberQ Pro gating ---

    def check_pro(self) -> bool:
        try:
            return _fiberq_check_pro(self.iface)
        except Exception as e:
            logger.debug(f"Pro check failed: {e}")
            return False

    # --- Publish to PostGIS ---

    def open_publish_dialog(self):
        try:
            try:
                if hasattr(self, "check_pro") and not self.check_pro():
                    return
            except Exception as e:
                logger.debug(f"check_pro method failed, using fallback: {e}")
                if not _fiberq_check_pro(self.iface):
                    return
            from .addons.publish_pg import open_publish_dialog as _open
            _open(self.iface)
        except Exception as e:
            try:
                from qgis.PyQt.QtWidgets import QMessageBox
                QMessageBox.critical(
                    self.iface.mainWindow(),
                    self.tr("Publish to PostGIS"),
                    self.tr("Error: {details}").format(details=e)
                )
            except Exception as e2:
                logger.error(f"Could not show error dialog: {e2}")

    # --- Change element type ---
    def _change_element_type(self, src_layer, src_fid, new_name: str):
        """Move feature from src_layer to target layer `new_name`.
        Safe against PK/UNIQUE constraints (won't copy fid; won't delete source if insert fails).
        """
        from qgis.core import QgsFeature, QgsGeometry

        # get source feature
        f = None
        for feat in src_layer.getFeatures():
            if int(feat.id()) == int(src_fid):
                f = feat
                break
        if f is None:
            raise RuntimeError("Selected element was not found.")

        # ensure target layer
        dst_layer = _ensure_element_layer_with_style(self, new_name)

        # R7. The collector is threaded into the attribute copy so its findings
        # -- a primary key it could not read, a column it could not add -- land
        # in the same message-bar entry as everything else here, instead of the
        # helper pushing a second one of its own.
        errors = OperationErrors(self.tr("Change element type"), self.iface)

        # copy attributes (without PK fields)
        vals = _copy_attributes_between_layers(f, dst_layer, errors)

        # create new feature
        new_f = QgsFeature(dst_layer.fields())
        try:
            new_f.setGeometry(QgsGeometry(f.geometry()))
        except (RuntimeError, TypeError, ValueError) as exc:
            logger.warning("Could not copy the geometry, using the original: %s", describe(exc))
            new_f.setGeometry(f.geometry())

        refused = []
        for k, v in vals.items():
            try:
                new_f.setAttribute(k, v)
            except (KeyError, TypeError, ValueError):
                # setAttribute RAISES KeyError for a column the destination does
                # not have; it does not answer False. A value dropped here is a
                # value the moved element loses for good, because the source is
                # deleted next.
                refused.append(k)
        if refused:
            errors.add(dst_layer.name(), safe_format(QCoreApplication.translate(
                'FiberQPlugin',
                "{columns} could not be written to the moved element, so those values are lost"),
                "{columns} could not be written to the moved element, so those values are lost",
                columns=", ".join(sorted(refused))))

        # INSERT into destination (check success!)
        dst_was_editing = dst_layer.isEditable()
        if not dst_was_editing and not dst_layer.startEditing():
            errors.report()
            raise RuntimeError("The target layer could not be opened for editing.")
        # The moved element keeps its FiberQ ID (core/identity_sync.py): FiberQ
        # vouches for it until the save that carries the copy, and the source,
        # which still holds it until it is deleted below, is not counted as
        # another holder. Every failure from here on takes the trust back, so a
        # later copy of the element cannot keep the ID by mistake. A source that
        # is itself a new feature FiberQ does not vouch for -- a QGIS paste still
        # waiting in its session -- carries a copied ID: the save then still
        # looks for the feature it was copied from. FiberQ vouches for the source
        # when it trusts the ID, bound it to that feature or to none, and has no
        # check pending on it (a paste moved twice keeps its check).
        moved_uuid = vals.get(FIBERQ_UUID_FIELD)
        source = (src_layer.id(), int(src_fid))
        bound = carrier(moved_uuid)
        vouched = is_trusted(moved_uuid) and bound in (None, source) and not needs_check(moved_uuid)
        src_buffer = src_layer.editBuffer()
        copied = src_buffer is not None and int(src_fid) in src_buffer.addedFeatures() and not vouched
        # The ID this move vouches for, or None when it leaves the registry
        # alone: a QGIS copy of a feature FiberQ bound the ID to, still waiting
        # for its save, keeps that binding, so the moved copy is an ordinary copy
        # at its save and no failure below takes anything from that feature.
        vouch = moved_uuid
        if copied and is_trusted(moved_uuid) and bound not in (None, source):
            vouch = None
        trust_once(vouch, moving_from=source, check=copied)
        if not dst_layer.addFeature(new_f):
            forget_trusted(vouch)
            # Only a session THIS call opened may be rolled back. The old code
            # rolled back unconditionally, which threw away whatever else the
            # user had unsaved on the destination layer -- the same defect as
            # f006, and the reason the source is still intact afterwards is the
            # only thing that made it survivable.
            if not dst_was_editing:
                dst_layer.rollBack()
            errors.report()
            raise RuntimeError("Failed to insert into target layer (constraint/PK conflict).")
        # The copy carries the ID from here on: in the user's session it waits
        # for their save, and a QGIS copy of it made meanwhile is not vouched for.
        # In a layer already in edit mode the source is deleted below before
        # that save, which then checks it still is (a Discard or QGIS's Undo
        # takes the delete back, and the move with it).
        bind_carrier(vouch, dst_layer.id(), new_f.id(), source_goes=dst_was_editing)

        # A commit this call makes gives the copy its saved fid, which FiberQ
        # Undo follows the element to below.
        if not dst_was_editing and not commit_and_take_ids(dst_layer, [new_f], errors, opened=True):
            forget_trusted(vouch)
            errors.report()
            raise RuntimeError("Failed to commit changes to target layer.")

        dst_layer.triggerRepaint()

        # Delete the original only after the copy is safely in the file. The
        # result of all three of these used to be discarded inside one silent
        # handler, so a refused delete left the element in BOTH layers with the
        # tool reporting "Element changed to: ...". Reported, not raised: the
        # move itself succeeded, and raising here would tell the user the
        # opposite of what happened.
        src_was_editing = src_layer.isEditable()
        removed = False
        if not src_was_editing and not src_layer.startEditing():
            forget_trusted(vouch)
            errors.add(src_layer.name(), QCoreApplication.translate(
                'FiberQPlugin', "this layer could not be opened for editing"))
        elif not src_layer.deleteFeature(int(src_fid)):
            forget_trusted(vouch)
            errors.add(src_layer.name(), QCoreApplication.translate(
                'FiberQPlugin',
                "the element was copied but the original could not be removed, so it is now in"
                " both layers"))
            if not src_was_editing:
                src_layer.rollBack()
        else:
            removed = True
        deleted = removed
        if removed and getattr(self, "undo_manager", None) is not None:
            # FiberQ Undo of the element's placement follows it here: the
            # element moved, it was not copied (core/undo_manager.py). Before
            # the source's save: in a shapefile, a GeoJSON or a CSV file that
            # save gives up every place it may give another fid, the moved
            # element's among them.
            self.undo_manager.follow(src_layer.id(), int(src_fid), dst_layer, new_f.id(), uuid=moved_uuid)
        if removed and not src_was_editing:
            # The CONSEQUENCE goes in check_commit's `what`, not in a second
            # add(). OperationErrors renders its first few distinct reasons and
            # COUNTS the rest, and the provider's own text is several lines, so
            # a separate line saying "it is now in both layers" was exactly the
            # one being counted. As `what` it leads the entry and the provider's
            # reason follows it.
            if not check_commit(src_layer, errors, what=QCoreApplication.translate(
                    'FiberQPlugin',
                    "the element was copied but the original could not be removed, so it is now in"
                    " both layers")):
                forget_trusted(vouch)
                deleted = False
        if deleted and getattr(self, "relations_manager", None) is not None:
            # Its pass-through marks too, once the original is gone: an element
            # left in both layers keeps them where they are.
            self._retarget_latent_element(source, dst_layer, new_f.id(), moved_uuid)
        src_layer.triggerRepaint()
        errors.report()

    def _retarget_latent_element(self, source, dst_layer, new_fid, moved_uuid):
        """The pass-through marks of the element Change element type moved from ``source`` follow it to its copy,
        ``new_fid`` of ``dst_layer`` (core/link_entries.py): its new pair once that is saved, and its FiberQ ID
        where the ID names the copy alone."""
        data = self._load_latent()
        if not data.get("cables") and not data.get(link_entries.DETACHED):
            return
        buffer = dst_layer.editBuffer()
        saved = new_fid >= 0 and (buffer is None or not buffer.isFeatureAdded(new_fid))
        value = link_entries.uuid_text(moved_uuid)
        store = bool(value) and bool(link_entries.storable_uuids(
            QgsProject.instance(), [(value, dst_layer.id(), new_fid)], kind="element"))
        if not link_entries.retarget_element(data, source, (dst_layer.id(), new_fid) if saved else None, value,
                                             store=store):
            return
        if not self._save_latent(data):
            logger.warning("The pass-through marks of the element changed to %s still name its old place",
                           dst_layer.name())

    def activate_change_element_type_tool(self):
        try:
            self._change_elem_tool = ChangeElementTypeTool(self.iface, self)
            self.iface.mapCanvas().setMapTool(self._change_elem_tool)
        except Exception as e:
            try:
                from qgis.PyQt.QtWidgets import QMessageBox
                QMessageBox.critical(
                    self.iface.mainWindow(),
                    self.tr("Change element type"),
                    self.tr("Error: {details}").format(details=e)
                )
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.activate_change_element_type_tool: {e}")

    # --- Infrastructure cut tool ---

    def open_fiberq_web(self):
        # Open FiberQ web app (URL from config.ini)
        return _open_fiberq_web(self.iface)

    def save_all_layers_to_gpkg(self):
        # Save all layers to GeoPackage. The plugin goes along so the save can
        # tell whether auto-save is on, and say so when it moves auto-save.
        return save_all_layers_to_gpkg(self.iface, self)

    def run_create_service_area(self):
        try:
            dlg = CreateRegionDialog(self, parent=self.iface.mainWindow())
            if dlg.exec() == QDialog.DialogCode.Accepted:
                return _create_region_from_selection(self, dlg.region_name(), dlg.buffer_value())
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.run_create_service_area: {e}")
        return False

    def activate_draw_service_area_manual(self):
        try:
            if not hasattr(self, '_draw_region_tool') or self._draw_region_tool is None:
                self._draw_region_tool = DrawRegionPolygonTool(self.iface, self)
            self.iface.mapCanvas().setMapTool(self._draw_region_tool)
            self._record_cmd('draw_service_area')
            return True
        except Exception as e:
            logger.warning(f"Could not activate service area tool: {e}")
            return False

    def ui_import_image(self):
        # 1) require selection
        try:
            from qgis.PyQt.QtWidgets import QFileDialog, QMessageBox
        except Exception as e:
            logger.error(f"Could not import Qt widgets: {e}")
            return
        layer = self.iface.activeLayer()
        if not layer or layer.selectedFeatureCount() == 0:
            QMessageBox.information(self.iface.mainWindow(), 'FiberQ',
                                    self.tr('Select one or more elements and try again.'))
            return
        feats = layer.selectedFeatures()

        # 2) choose image
        path, _ = QFileDialog.getOpenFileName(
            self.iface.mainWindow(),
            self.tr('Choose image'),
            '',
            file_filters.with_any(self.tr('Images'), file_filters.IMAGES,
                                  self.tr('All files'))
        )
        if not path:
            return

        # 3) store the mapping for the whole selection in one project write
        _img_set_many(layer, [f.id() for f in feats], path)

        QMessageBox.information(self.iface.mainWindow(), 'FiberQ',
                                #: Confirmation after attaching one photo to the selected
                                #: map elements. %n is how many elements now point at that image;
                                #: Qt substitutes it, so keep %n and do not turn it into {count}.
                                self.tr('Image linked to %n element(s).', '', len(feats)))

        # 4) switch to click-to-open tool
        try:
            self._open_img_tool
        except AttributeError:
            try:
                self._open_img_tool = OpenImageMapTool(self)
            except Exception as e:
                logger.warning(f"Could not create image tool: {e}")
                self._open_img_tool = None
        if self._open_img_tool is not None:
            try:
                self.iface.mapCanvas().setMapTool(self._open_img_tool)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.ui_import_image: {e}")
            try:
                self.iface.messageBar().pushInfo(self.tr('Image'),
                                                 self.tr('Click on an element to open its image (ESC to exit).'))
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.ui_import_image: {e}")

    def ui_clear_image(self):
        try:
            from qgis.PyQt.QtWidgets import QMessageBox
        except Exception as e:
            logger.error(f"Could not import Qt widgets: {e}")
            return
        layer = self.iface.activeLayer()
        if not layer or layer.selectedFeatureCount() == 0:
            QMessageBox.information(self.iface.mainWindow(), 'FiberQ',
                                    self.tr('Select one or more elements and try again.'))
            return
        feats = layer.selectedFeatures()
        _img_set_many(layer, [f.id() for f in feats], '')
        QMessageBox.information(self.iface.mainWindow(), 'FiberQ',
                                #: Confirmation after detaching the photo from the selected
                                #: map elements. Only the link is cleared - the image file itself
                                #: is not deleted. %n is how many elements were unlinked; keep %n.
                                self.tr('Image link removed for %n element(s).', '', len(feats)))

    def ui_move_elements(self):
        try:
            if not hasattr(self, '_move_tool') or self._move_tool is None:
                self._move_tool = MoveFeatureTool(self.iface)
            self.iface.mapCanvas().setMapTool(self._move_tool)
            self.iface.messageBar().pushInfo('Move', 'Click on an element, move the mouse and confirm with left click (right click to cancel).')
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.ui_move_elements: {e}")

    def pending_cuts(self):
        """Cut infrastructure's queue of cut cables waiting for their save (core/cut_links.py), made on first use:
        what names a cut cable follows its parts once the cut is saved. unload() detaches it."""
        if getattr(self, "_pending_cuts", None) is None:
            from .core.cut_links import PendingCuts
            self._pending_cuts = PendingCuts(QgsProject.instance(), self.iface, self)
        return self._pending_cuts

    def identity_sweep(self):
        """The FiberQ ID sweep that runs at every save (core/identity_sync.py), or None when none runs this session:
        its install failed, or the commit-time dispatcher's. Cut infrastructure reads it."""
        if getattr(self, "_commit_dispatch", None) is None:
            return None
        return getattr(self, "_identity_sync", None)

    def activate_infrastructure_cut_tool(self):
        try:
            from .addons.infrastructure_cut import InfrastructureCutTool
            self._infra_cut_tool = InfrastructureCutTool(self.iface, self)
            try:
                self._infra_cut_tool.setAction(self.action_infra_cut)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.activate_infrastructure_cut_tool: {e}")
            self.iface.mapCanvas().setMapTool(self._infra_cut_tool)
            try:
                self.iface.messageBar().pushInfo(
                    #: Message-bar heading for the geometry-splitting tool.
                    #: "Cutting" = the act of splitting a line feature in two, NOT a
                    #: cable fault/outage. Verbal noun; keep it short (banner title).
                    #: The body text below belongs to the same tool.
                    self.tr("Cutting"),
                    self.tr("Tool activated. Move mouse over line (red cross), left click to cut, right/ESC exit."),
                )
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.activate_infrastructure_cut_tool: {e}")
        except Exception as e:
            try:
                from qgis.PyQt.QtWidgets import QMessageBox
                #: Error-dialog title for the geometry-splitting tool.
                #: "cutting" = splitting a line feature at a clicked point, NOT a
                #: cable fault. Same tool as the "Cut infrastructure" button.
                QMessageBox.critical(self.iface.mainWindow(), self.tr("Infrastructure cutting"),
                                     self.tr("Error: {details}").format(details=e))
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.activate_infrastructure_cut_tool: {e}")
# --- Help/About ---

    def _fiberq_read_metadata(self) -> dict:
        """Read metadata.txt.

        ``interpolation=None`` is not optional. ConfigParser's default
        BasicInterpolation treats ``%`` as a directive, and ``dict(cp.items(...))``
        interpolates *every* value in the section -- so a single percent sign
        anywhere in the changelog raises InterpolationSyntaxError, this returns
        ``{}``, and the About dialog quietly falls back to "Version: 1.0" with no
        author or email. metadata.txt is plain data, never a template.
        """
        import os
        import configparser
        md = {}
        try:
            md_path = os.path.join(os.path.dirname(__file__), 'metadata.txt')
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(md_path, encoding='utf-8')
            if cp.has_section('general'):
                md = dict(cp.items('general'))
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin._fiberq_read_metadata: {e}")
        return md

    def _fiberq_read_config_value(self, section: str, key: str, default: str = "") -> str:
        import os
        import configparser
        try:
            cfg_path = os.path.join(os.path.dirname(__file__), 'config.ini')
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(cfg_path, encoding='utf-8')
            if cp.has_section(section) and cp.has_option(section, key):
                return cp.get(section, key)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin._fiberq_read_config_value: {e}")
        return default

    def show_about_dialog(self):
        try:
            md = self._fiberq_read_metadata()
            name = (md.get('name') or 'FiberQ').strip()
            version = (md.get('version') or '1.0').strip()
            author = (md.get('author') or '').strip()
            email = (md.get('email') or '').strip()
            about = (md.get('about') or '').strip()
            viewer_url = (self._fiberq_read_config_value('web', 'viewer_url', '') or '').strip()
            support_url = (self._fiberq_read_config_value('web', 'support_url', '') or '').strip()

            dlg = QDialog(self.iface.mainWindow())
            dlg.setWindowTitle(self.tr("{name} – About").format(name=name))
            layout = QVBoxLayout(dlg)

            # Rich text body
            parts = [
                f"<h3 style='margin:0 0 6px 0'>{name}</h3>",
                f"<b>Version:</b> {version}<br>",
            ]
            if author:
                parts.append(f"<b>Author:</b> {author}<br>")
            if email:
                parts.append(f"<b>Email:</b> <a href='mailto:{email}'>{email}</a><br>")
            if viewer_url:
                parts.append(f"<b>Preview map URL:</b> <a href='{viewer_url}'>{viewer_url}</a><br>")
            if support_url:
                parts.append(
                    "<b>&#10084; Support FiberQ:</b> "
                    f"<a href='{support_url}'>sponsor its ongoing development</a><br>"
                )
            # NEW: call-to-action text
            parts.append("<hr style='margin:10px 0'>")
            parts.append(
                "<div style='margin-top:6px'>"
                "<b>Get involved:</b> Want to help shape the next FiberQ release? "
                "Report bugs and share ideas at fiberq.net or email me."
                "</div>"
            )

            if about:
                parts.append("<hr style='margin:10px 0'>")
                parts.append(f"<div style='white-space:pre-wrap'>{about}</div>")

            lbl = QLabel(''.join(parts))
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setOpenExternalLinks(True)
            lbl.setWordWrap(True)
            layout.addWidget(lbl)

            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
            bb.accepted.connect(dlg.accept)
            layout.addWidget(bb)

            dlg.resize(520, 280)
            dlg.exec()
        except Exception as e:
            try:
                QMessageBox.information(self.iface.mainWindow(), 'FiberQ',
                                        self.tr('About dialog error: {details}').format(details=e))
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.show_about_dialog: {e}")

    # === OPTICAL SLACK: layer and logic ===

    def _apply_slack_field_aliases(self, layer):
        """Apply English field aliases to optical slack layer."""
        if self.slack_manager:
            self.slack_manager.apply_slack_field_aliases(layer)

    def _ensure_slack_layer(self, prefer=None):
        """Create or return the Optical slack layer: ``prefer``, an existing one, when given."""
        # Phase 3.1: Delegate to SlackManager
        if self.slack_manager:
            return self.slack_manager.ensure_slack_layer(prefer)
        return None

    def _stylize_slack_layer(self, vl):
        """Apply simple red circle style to slack layer."""
        # Phase 3.1: Delegate to SlackManager
        if self.slack_manager:
            self.slack_manager.stylize_slack_layer(vl)

    def _recompute_slack_for_cable(self, cable_layer_id: str, cable_fid: int, errors=None) -> bool:
        """Re-total one cable's slack and write it back.

        Args:
            cable_layer_id: Layer ID of the cable.
            cable_fid: Feature ID of the cable.
            errors: An :class:`~fiberq.utils.errors.OperationErrors` to report
                into, so one gesture touching a dozen cables still produces one
                message. Left out, the manager reports on its own.

        Returns:
            True when the cable was updated.
        """
        # Phase 3.1: Delegate to SlackManager
        if not self.slack_manager:
            return False
        return self.slack_manager.recompute_slack_for_cable(cable_layer_id, cable_fid, errors)

    def _start_slack_interactive(self, default_tip="Terminal"):
        """Start map tool for interactive slack placement."""
        # Phase 3.1: Delegate to SlackManager
        if self.slack_manager:
            self.slack_manager.start_slack_interactive(default_tip)
            self._record_cmd('place_slack', default_tip=default_tip)
            return

        # Minimal fallback
        try:
            dlg = SlackDialog(self.iface.mainWindow(), default_tip=default_tip)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            params = dlg.values()
            self._reserve_tool = SlackPlaceTool(self.iface, self, params)
            self.iface.mapCanvas().setMapTool(self._reserve_tool)
            self._record_cmd('place_slack', default_tip=default_tip)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin._start_slack_interactive: {e}")

    def generate_terminal_slack_for_selected(self):
        """For selected cables, create terminal slack at both endpoints."""
        # Phase 3.1: Delegate to SlackManager
        if self.slack_manager:
            self.slack_manager.generate_terminal_slack_for_selected()

    def stylize_route_layer(self, route_layer):
        """Apply route layer style."""
        # Phase 3.2: Delegate to RouteManager
        if self.route_manager:
            self.route_manager.stylize_route_layer(route_layer)
            return

        # Minimal fallback
        if self.style_manager:
            try:
                self.style_manager.stylize_route_layer(route_layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.stylize_route_layer: {e}")

    # === Helper functions for 'virtual merge' of routes when laying cables ===

    def _round_key(self, pt: QgsPointXY, tol: float):
        """Round point coordinates for use as dict key."""
        if self.route_manager:
            return self.route_manager.round_key(pt, tol)
        from .utils.geometry import round_key
        return round_key(pt, tol)

    def _first_last_points_of_geom(self, geom: QgsGeometry):
        """Get first and last points of a geometry."""
        if self.route_manager:
            return self.route_manager.first_last_points_of_geom(geom)
        from .utils.geometry import get_first_last_points
        return get_first_last_points(geom)

    def _build_path_across_network(self, route_layer, start_pt: QgsPointXY, end_pt: QgsPointXY, tol_units: float):
        """Route through ALL vertices without physically merging features."""
        if self.route_manager:
            return self.route_manager.build_path_across_network(route_layer, start_pt, end_pt, tol_units)
        from .utils.routing import build_path_across_network
        return build_path_across_network(route_layer, start_pt, end_pt, tol_units)

    def _build_path_across_joined_trasa(self, route_layer, start_pt: QgsPointXY, end_pt: QgsPointXY, tol_units: float):
        """Find path across joined routes at feature level."""
        if self.route_manager:
            return self.route_manager.build_path_across_joined_routes(route_layer, start_pt, end_pt, tol_units)
        from .utils.routing import build_path_across_joined_routes
        return build_path_across_joined_routes(route_layer, start_pt, end_pt, tol_units)

    def initGui(self):
        # Toolbar
        self.toolbar = self.iface.addToolBar('FiberQ Toolbar')
        self.toolbar.setObjectName('FiberQToolbar')

        # Make sure SVGs in styles resolve on every machine
        self._ensure_plugin_svg_search_path()

        # --- Language selector (one entry per shipped .qm catalogue) ---
        from qgis.PyQt.QtWidgets import QToolButton, QMenu

        # The language the interface is actually in: FiberQ's own choice if one
        # was made, otherwise QGIS's, and English when no catalogue exists for it.
        current_lang = effective_language(self.plugin_dir)

        self.menu_language = QMenu(self.tr("Interface language"), self.iface.mainWindow())
        self._fiberq_lang_actions = {}
        for code in available_languages(self.plugin_dir):
            act_lang = QAction(language_name(code), self.iface.mainWindow())
            act_lang.setCheckable(True)
            act_lang.setChecked(code == current_lang)
            # default arg binds the loop variable per iteration
            act_lang.triggered.connect(lambda _checked=False, c=code: self._fiberq_set_language(c))
            self.menu_language.addAction(act_lang)
            self._fiberq_lang_actions[code] = act_lang

        self._fiberq_lang_button = QToolButton(self.toolbar)
        self._fiberq_lang_button.setMenu(self.menu_language)
        self._fiberq_lang_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._fiberq_lang_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._fiberq_lang_button.setText(language_name(current_lang))
        self._fiberq_lang_button.setToolTip(self.tr("Interface language"))
        # addWidget returns the QAction that owns the widget; keep it so unload()
        # can remove the button instead of duplicating it on every plugin reload.
        self._fiberq_lang_widget_action = self.toolbar.addWidget(self._fiberq_lang_button)

        try:
            from qgis.PyQt.QtCore import QTimer
            # Apply stored language after UI is ready
            QTimer.singleShot(0, lambda: self._fiberq_apply_language(current_lang))
        except ImportError as e:
            logger.warning(f"Could not schedule deferred language apply: {e}")

        # Label "FiberQ" at the start of toolbar
        try:
            _lbl_fiberq = QLabel("FiberQ")
            _lbl_fiberq.setStyleSheet("color:#334155; font-weight:600; padding-right:6px;")
            self.toolbar.addWidget(_lbl_fiberq)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Undo / Redo buttons (v1.2 — Feature 2) ---
        try:
            pass

            # Undo button
            self.action_undo = QAction(
                _load_icon('ic_undo.svg'), self.tr('Undo (FiberQ)'), self.iface.mainWindow()
            )
            self.action_undo.setToolTip(self.tr('Undo last FiberQ action (Ctrl+Shift+Z)'))
            self.action_undo.setShortcut(QKeySequence('Ctrl+Shift+Z'))
            self.action_undo.triggered.connect(self._on_undo)
            self.toolbar.addAction(self.action_undo)
            self.actions.append(self.action_undo)

            # Redo button
            self.action_redo = QAction(
                _load_icon('ic_redo.svg'), self.tr('Redo (FiberQ)'), self.iface.mainWindow()
            )
            self.action_redo.setToolTip(self.tr('Redo last undone FiberQ action (Ctrl+Shift+Y)'))
            self.action_redo.setShortcut(QKeySequence('Ctrl+Shift+Y'))
            self.action_redo.triggered.connect(self._on_redo)
            self.toolbar.addAction(self.action_redo)
            self.actions.append(self.action_redo)

            # Separator after undo/redo
            self.toolbar.addSeparator()
        except Exception as e:
            logger.debug(f"Error adding Undo/Redo buttons: {e}")

        # Help/About (minimal popup)
        try:
            if not hasattr(self, 'action_help_about') or self.action_help_about is None:
                try:
                    icon_help = _load_icon('ic_help.svg')
                except Exception as e:
                    logger.debug(f"Could not load help icon: {e}")
                    try:
                        icon_help = QIcon.fromTheme('help-about')
                    except Exception as e2:
                        logger.debug(f"Could not load theme icon: {e2}")
                        icon_help = QIcon()
                self.action_help_about = QAction(icon_help, self.tr('Help / About'), self.iface.mainWindow())
                self.action_help_about.setToolTip(self.tr('Help and information about FiberQ'))
                try:
                    self.action_help_about.triggered.connect(self.show_about_dialog)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")

                try:
                    self.toolbar.addAction(self.action_help_about)
                except Exception as e:
                    logger.debug(f"Could not add to toolbar, trying iface: {e}")
                    try:
                        self.iface.addToolBarIcon(self.action_help_about)
                    except Exception as e2:
                        logger.debug(f"Could not add toolbar icon: {e2}")

                try:
                    self.iface.addPluginToMenu('FiberQ', self.action_help_about)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")

                try:
                    self.actions.append(self.action_help_about)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Publish to PostGIS

        try:

            self.action_publish_pg = QAction(self.tr('Publish to PostGIS'), self.iface.mainWindow())

            try:
                self.action_publish_pg.setIcon(_load_icon('ic_publish_pg.svg'))
            except Exception as e:
                logger.debug(f"Could not load publish_pg icon: {e}")
            self.action_publish_pg.setToolTip(self.tr('Publish the active (or selected) layer to PostGIS'))

            self.action_publish_pg.triggered.connect(self.open_publish_dialog)

            self.actions.append(self.action_publish_pg)

            try:

                self.toolbar.addAction(self.action_publish_pg)

            except Exception as e:

                logger.debug(f"Error in FiberQPlugin.initGui: {e}")

            try:

                self.iface.addPluginToMenu('FiberQ', self.action_publish_pg)

            except Exception as e:

                logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        except Exception as e:

            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Drop-down grupe
        self.ui_cable_laying_menu = CableLayingUI(self)
        self.ui_routing = RoutingUI(self)
        self.ui_cable_laying = ElementPlacementUI(self)
        self.ui_ducting = DuctingUI(self)
        self.ui_selection = SelectionUI(self)
        self.ui_slack = SlackUI(self)

        # Quick shortcut: 'R' opens interactive terminal slack
        try:
            #: Label of a HIDDEN action that only exists to bind the "R" key;
            #: it shows up in the QGIS keyboard-shortcuts list, not on a toolbar.
            #: "Slack" = spare cable length coiled at a point for later re-splicing
            #: (fr "love"/"reserve"); TERMINAL slack is the type that sits at a
            #: cable END - keep it distinct from "mid span" slack. "(shortcut)"
            #: refers to the key binding, not to a Windows shortcut file.
            self.action_slack_quick = QAction(self.tr("Terminal slack (shortcut)"), self.iface.mainWindow())
            self.action_slack_quick.setShortcut(QKeySequence('R'))
            self.action_slack_quick.setVisible(False)  # 'skrivena' akcija
            self.action_slack_quick.triggered.connect(lambda: self._start_slack_interactive("Terminal"))
            self.iface.mainWindow().addAction(self.action_slack_quick)
            self.actions.append(self.action_slack_quick)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        self.ui_drawings = DrawingsUI(self)
        self.ui_objects = ObjectsUI(self)
        # — NEW — Optical schematic view
        self.action_schematic = QAction(_load_icon('ic_optical_schematic_view.svg'), self.tr("Optical schematic view"), self.iface.mainWindow())
        self.action_schematic.triggered.connect(self.open_optical_schematic)
        self.toolbar.addAction(self.action_schematic)

        # Dodatna dugmad koja ostaju van grupa (ako treba)
        # Import points remains as standalone button, per original behavior
        icon_import_points = _load_icon('ic_import_points.svg')
        self.action_import_points = QAction(icon_import_points, self.tr("Import points"), self.iface.mainWindow())
        self.action_import_points.triggered.connect(self.import_points)
        self.toolbar.addAction(self.action_import_points)
        self.actions.append(self.action_import_points)

        # Export – active layer to GPX / KML/KMZ / GeoPackage
        try:
            from qgis.PyQt.QtWidgets import QToolButton, QMenu

            export_icon = _load_icon('ic_export_features.svg')

            self.menu_export = QMenu(self.tr("Export"), self.iface.mainWindow())
            self.menu_export.setToolTipsVisible(True)

            self.action_export_selected = QAction(
                export_icon,
                self.tr("Export selected..."),
                self.iface.mainWindow()
            )
            self.action_export_selected.setToolTip(
                self.tr("Export selected features of the active layer to GPX / KML / KMZ / GeoPackage")
            )
            self.action_export_selected.triggered.connect(
                self.export_selected_features
            )
            self.menu_export.addAction(self.action_export_selected)
            self.actions.append(self.action_export_selected)

            self.action_export_all = QAction(
                export_icon,
                self.tr("Export all..."),
                self.iface.mainWindow()
            )
            self.action_export_all.setToolTip(
                self.tr("Export all features of the active layer to GPX / KML / KMZ / GeoPackage")
            )
            self.action_export_all.triggered.connect(
                self.export_all_features
            )
            self.menu_export.addAction(self.action_export_all)
            self.actions.append(self.action_export_all)

            self.btn_export = QToolButton(self.toolbar)
            self.btn_export.setMenu(self.menu_export)
            self.btn_export.setDefaultAction(self.action_export_selected)
            self.btn_export.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            self.btn_export.setToolTip(self.tr("Export active layer"))
            self.toolbar.addWidget(self.btn_export)
        except Exception as e:
            # Failing to build export UI should not break plugin loading
            logger.debug(f"Could not build export UI: {e}")

        # Lokator
        icon_locator = _load_icon('ic_locator.svg')
        #: Toolbar button opening FiberQ's OWN address-finder dialog
        #: (country/city/street/number, geocoded via OpenStreetMap Nominatim,
        #: then marked on the map). NOT the QGIS "Locator" search bar - do not
        #: reuse the QGIS translation of that term. Sense: address finder.
        self.action_locator = QAction(icon_locator, self.tr("Locator"), self.iface.mainWindow())
        self.action_locator.triggered.connect(self.open_locator_dialog)
        self.toolbar.addAction(self.action_locator)
        self.actions.append(self.action_locator)

        #: Toolbar button that removes the address marker the Locator
        #: dropped on the map. "Hide" is a VERB (imperative); "locator" is the
        #: same address-finder feature as the "Locator" button above.
        self.action_clear_locator = QAction(_load_icon('ic_hide_locator.svg'), self.tr("Hide locator"), self.iface.mainWindow())
        self.action_clear_locator.triggered.connect(self.clear_locator_marker)
        self.toolbar.addAction(self.action_clear_locator)
        self.actions.append(self.action_clear_locator)

        # Relacije
        icon_rel = _load_icon('ic_relations.svg')
        #: Toolbar button opening "Optical relations management". A FiberQ
        #: "relation" is a named end-to-end optical link (a logical route between
        #: two sites) that cables get assigned to - telecom domain sense, plural
        #: NOUN. NOT QGIS layer relations (foreign keys between tables), and not
        #: "relationship" in the general sense.
        self.action_relations = QAction(icon_rel, self.tr("Relations"), self.iface.mainWindow())
        self.action_relations.triggered.connect(self.open_relations_dialog)
        self.toolbar.addAction(self.action_relations)
        self.actions.append(self.action_relations)
        # Lista latentnih elemenata
        #: Toolbar button opening a table of "latent" elements. In FiberQ a
        #: latent element is a passive optical element (joint closure, ODF, OTB,
        #: termination box) that sits ON a cable's path at a recorded distance
        #: along it, between the cable's two endpoints - recorded as data, not
        #: drawn as a separate map feature. "latent" = intermediate/pass-through,
        #: NOT "faulty", "hidden bug" or "dormant".
        self.action_latent_list = QAction(_load_icon('ic_list_of_latent_elements.svg'), self.tr("List of latent elements"), self.iface.mainWindow())
        self.action_latent_list.triggered.connect(self.open_latent_elements_dialog)
        self.toolbar.addAction(self.action_latent_list)
        self.actions.append(self.action_latent_list)
        # Fiber break (new tool)
        icon_prekid = _load_icon('ic_fiber_break.svg')  # can later replace with QIcon(':/path/to/icon.svg')

        # Cut infrastructure (new tool)
        try:
            icon_sec = _load_icon('ic_infrastructure_cut.svg')
        except Exception:
            try:
                from qgis.PyQt.QtGui import QIcon as _QIconTmp
                icon_sec = _QIconTmp()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
                icon_sec = None
        try:
            #: Toolbar button. "Cut" is a VERB, imperative, in the GEOMETRY
            #: -EDITING sense: the tool splits one line feature into two at the point
            #: you click (see addons/infrastructure_cut.py, _split_feature_at_point).
            #: It is NOT a cable fault/break - French "decouper"/"scinder", never
            #: "coupure". The separate fault tool is "Fiber break".
            self.action_infra_cut = QAction(icon_sec, self.tr("Cut infrastructure"), self.iface.mainWindow())
        except Exception:
            self.action_infra_cut = QAction(self.tr("Cut infrastructure"))
        try:
            self.action_infra_cut.setObjectName("action_infrastructure_cut")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.action_infra_cut.setShortcut(QKeySequence('Ctrl+Shift+X'))
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.action_infra_cut.triggered.connect(self.activate_infrastructure_cut_tool)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        # robustly add to toolbar and menu
        _added_ok = False
        try:
            self.toolbar.addAction(self.action_infra_cut)
            _added_ok = True
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        if not _added_ok:
            try:
                self.iface.addToolBarIcon(self.action_infra_cut)
                _added_ok = True
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.iface.addPluginToMenu('FiberQ', self.action_infra_cut)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.actions.append(self.action_infra_cut)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        #: Toolbar button. NOUN: a fault - the point where a fibre is broken
        #: or severed (fr "coupure"/"rupture"). This IS the fault concept, unlike
        #: "Cut infrastructure" above, which is geometry editing. The tool marks a
        #: break location on the map. "break" is not a pause and not a rest.
        self.action_fiber_break = QAction(icon_prekid, self.tr("Fiber break"), self.iface.mainWindow())
        try:
            self.action_fiber_break.setShortcut(QKeySequence('Ctrl+F'))
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        self.action_fiber_break.triggered.connect(self.activate_fiber_break_tool)
        self.toolbar.addAction(self.action_fiber_break)
        self.actions.append(self.action_fiber_break)

        # Color catalog (menu for fiber/tube color standards)
        #: Toolbar entry opening the FIBRE COLOUR CODE: the standard sequence of
        #: colours identifying each tube and each fibre within a cable (e.g. the
        #: TIA-598 or IEC ordering). This is industry cable terminology - it is NOT
        #: a QGIS symbology palette or a map-styling colour picker.
        self.action_color_catalog = QAction(_load_icon('ic_color_catalog.svg'), self.tr("Color catalog"), self.iface.mainWindow())
        self.action_color_catalog.triggered.connect(self.open_color_catalog_manager)
        self.toolbar.addAction(self.action_color_catalog)
        self.actions.append(self.action_color_catalog)

        # === Auto-added button: Save all layers to GeoPackage ===
        try:
            icon_save_gpkg = _load_icon('ic_save_gpkg.svg')
        except Exception:
            from qgis.PyQt.QtGui import QIcon as _QIconTmp
            icon_save_gpkg = _QIconTmp()
        self.action_save_gpkg = QAction(icon_save_gpkg, self.tr("Save all layers to GeoPackage"), self.iface.mainWindow())
        self.action_save_gpkg.setToolTip(self.tr("Export all vector layers (including Temporary scratch) to a single .gpkg and redirect the project to it"))
        self.action_save_gpkg.triggered.connect(self.save_all_layers_to_gpkg)
        # Add to toolbar and list for clean removal
        try:
            self.toolbar.addAction(self.action_save_gpkg)
        except Exception:
            # Ako plugin nema svoju toolbar promenljivu
            self.iface.addToolBarIcon(self.action_save_gpkg)
        try:
            self.actions.append(self.action_save_gpkg)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # === Auto-save to GeoPackage (toggle) ===
        try:
            icon_auto_gpkg = _load_icon('ic_auto_gpkg.svg')
        except Exception as e:
            logger.debug(f"Could not load auto_gpkg icon: {e}")
            from qgis.PyQt.QtGui import QIcon as _QIconTmp
            icon_auto_gpkg = _QIconTmp()
        self.action_auto_gpkg = QAction(icon_auto_gpkg, self.tr("Auto save to GeoPackage"), self.iface.mainWindow())
        self.action_auto_gpkg.setCheckable(True)
        self.action_auto_gpkg.setToolTip(self.tr("When enabled: every new or memory layer is automatically written to the selected .gpkg and redirected to it"))
        self.action_auto_gpkg.toggled.connect(self.ui_routing._toggle_auto_gpkg)
        # Untick auto-save when the project in front of us has no target. Both
        # signals, because neither alone covers what a user can do: `cleared`
        # fires first on every open -- and on File > New, which never emits
        # `readProject` at all -- while `readProject` is the only moment the new
        # project's entries can actually be read. Connected here rather than in
        # RoutingUI.__init__ because the slot reads action_auto_gpkg, which is
        # built on this line's predecessor, not before the UI group.
        QgsProject.instance().cleared.connect(self.ui_routing.on_project_target_changed)
        QgsProject.instance().readProject.connect(self.ui_routing.on_project_target_changed)
        QgsProject.instance().readProject.connect(self._warn_if_project_is_from_a_newer_qgis)
        try:
            self.toolbar.addAction(self.action_auto_gpkg)
        except Exception as e:
            logger.debug(f"Could not add to toolbar, using iface: {e}")
            self.iface.addToolBarIcon(self.action_auto_gpkg)
        try:
            self.actions.append(self.action_auto_gpkg)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # === Dugme: Otvori FiberQ web ===
        try:
            icon_fiberq = _load_icon('ic_fiberq_web.svg')
        except Exception as e:
            logger.debug(f"Could not load fiberq_web icon: {e}")
            icon_fiberq = QIcon()
        self.action_open_fiberq_web = QAction(icon_fiberq, self.tr("Preview Map"), self.iface.mainWindow())
        self.action_open_fiberq_web.setToolTip(self.tr("Open the FiberQ Preview Map (PostGIS connection from config.ini)"))
        self.action_open_fiberq_web.triggered.connect(self.open_fiberq_web)
        try:
            self.toolbar.addAction(self.action_open_fiberq_web)
        except Exception:
            self.iface.addToolBarIcon(self.action_open_fiberq_web)
        try:
            self.actions.append(self.action_open_fiberq_web)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Service Area tools
        try:
            icon_sa = _load_icon('ic_service_area.svg') if 'ic_service_area.svg' else QIcon()
            self.action_create_region = QAction(icon_sa, self.tr('Create Service Area'), self.iface.mainWindow())
            self.action_create_region.setToolTip(self.tr('Create Service Area from selection (buffer around selected cables/elements)'))
            self.action_create_region.triggered.connect(self.run_create_service_area)
            try:
                self.toolbar.addAction(self.action_create_region)
            except Exception:
                self.iface.addToolBarIcon(self.action_create_region)
            try:
                self.actions.append(self.action_create_region)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        try:
            icon_draw = _load_icon('ic_draw_service_area.svg') if 'ic_draw_service_area.svg' else QIcon()
            self.action_draw_region = QAction(icon_draw, self.tr('Draw Service Area Manually'), self.iface.mainWindow())
            self.action_draw_region.setToolTip(self.tr('Manual Service Area drawing (like Google Earth) and entry into Service Area layer'))
            self.action_draw_region.triggered.connect(self.activate_draw_service_area_manual)
            try:
                self.toolbar.addAction(self.action_draw_region)
            except Exception as e:
                logger.debug(f"Could not add to toolbar, using iface: {e}")
                self.iface.addToolBarIcon(self.action_draw_region)
            try:
                self.actions.append(self.action_draw_region)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Razgrani cables (offset)
        try:
            icon_branch = _load_icon('ic_branch.svg')
        except Exception as e:
            logger.debug(f"Could not load branch icon: {e}")
            icon_branch = QIcon()
        try:
            #: Toolbar button. "Branch" is a NOUN in the cable-network sense -
            #: a branching/junction point where cables split off (French
            #: "derivation"). Click a cable to see how many cables, of which types
            #: and capacities, meet at that point. Not a tree branch, not a company
            #: branch office, not a version-control branch.
            self.action_branch = QAction(icon_branch, self.tr("Branch info"), self.iface.mainWindow())
        except Exception as e:
            logger.debug(f"Could not create action with parent: {e}")
            self.action_branch = QAction(self.tr("Branch info"))
        try:
            self.action_branch.setShortcut("Ctrl+G")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        self.action_branch.setToolTip(self.tr("Click on cable to show number of cables/types/capacities at that point"))
        try:
            self.action_branch.triggered.connect(self.activate_branch_info_tool)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.toolbar.addAction(self.action_branch)
        except Exception as e:
            logger.debug(f"Could not add to toolbar, using iface: {e}")
            self.iface.addToolBarIcon(self.action_branch)
        try:
            self.actions.append(self.action_branch)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Show shortcuts (overlay)
        try:
            self.action_hotkeys = QAction(self.tr("Show shortcuts"), self.iface.mainWindow())
        except Exception as e:
            logger.debug(f"Could not create action with parent: {e}")
            self.action_hotkeys = QAction(self.tr("Show shortcuts"))
        try:
            self.action_hotkeys.setIcon(_load_icon('ic_hotkeys.svg'))
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.action_hotkeys.setShortcut("F1")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.action_hotkeys.triggered.connect(self.toggle_hotkeys_overlay)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.toolbar.addAction(self.action_hotkeys)
        except Exception:
            try:
                self.iface.addToolBarIcon(self.action_hotkeys)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.actions.append(self.action_hotkeys)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # === BOM report (XLSX/CSV) ===
        try:
            #: Toolbar button. "BOM" = Bill of Materials, the costed list of
            #: cables/closures/poles a design consumes (fr "nomenclature" /
            #: "liste de materiel"). It is NOT the Unicode byte-order mark. XLSX/CSV
            #: are file formats and stay untranslated. Expand or keep "BOM" per the
            #: convention of your language's telecom/engineering usage.
            self.action_bom = QAction(self.tr("BOM report (XLSX/CSV)"), self.iface.mainWindow())
            try:
                self.action_bom.setIcon(_load_icon('ic_bom.svg'))
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception:
            # fallback if QAction construction with parent fails
            self.action_bom = QAction(self.tr("BOM report (XLSX/CSV)"))

        try:
            self.action_bom.setShortcut("Ctrl+B")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        self.action_bom.setToolTip(self.tr("BOM report"))
        try:
            self.action_bom.triggered.connect(self.open_bom_dialog)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            self.toolbar.addAction(self.action_bom)
        except Exception:
            self.iface.addToolBarIcon(self.action_bom)
        try:
            self.actions.append(self.action_bom)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Re-apply cable style/aliases when layer added to project (npr. export iz Preview Map)
        try:
            QgsProject.instance().layersAdded.disconnect(self._on_layers_added)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        try:
            QgsProject.instance().layersAdded.connect(self._on_layers_added)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Hotkeys (addons/hotkeys.py) ---
        try:
            from .addons.hotkeys import register_hotkeys
            if not hasattr(self, '_hk_shortcuts'):
                self._hk_shortcuts = []
            register_hotkeys(self)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Validate project (WP2) ---
        try:
            #: Toolbar action running the WP2 validation engine (topology,
            #: referential integrity, required attributes, value domains,
            #: geometry health) and opening the results panel. Imperative verb;
            #: this is the plugin's data-quality audit.
            self.action_validate = QAction(
                self.tr('Validate project'), self.iface.mainWindow())
            try:
                # Its own icon: no two toolbar buttons may share one
                # (tests/test_toolbar_icons.py).
                self.action_validate.setIcon(_load_icon('ic_validate.svg'))
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
            self.action_validate.triggered.connect(self.run_validation)
            try:
                self.actions.append(self.action_validate)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
            try:
                self.toolbar.addAction(self.action_validate)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
            try:
                self.iface.addPluginToMenu('FiberQ', self.action_validate)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Recalculate lengths (WP2 companion to the D3 rule) ---
        try:
            #: Menu-only on purpose: this rewrites the user's attributes, so it
            #: should be a deliberate trip to the menu rather than a click away
            #: on an already-crowded toolbar.
            self.action_recalc_lengths = QAction(
                self.tr('Recalculate lengths…'), self.iface.mainWindow())
            self.action_recalc_lengths.setToolTip(self.tr(
                'Rewrite stored lengths that disagree with the drawn geometry'))
            self.action_recalc_lengths.triggered.connect(self.recalculate_lengths)
            try:
                self.actions.append(self.action_recalc_lengths)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
            try:
                self.iface.addPluginToMenu('FiberQ', self.action_recalc_lengths)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Export interchange bundle (WP3 task 3.2) ---
        try:
            #: Menu-only, and deliberately not next to "Save all layers to
            #: GeoPackage": that command repoints the project at the file it
            #: writes, this one only produces a handover artefact.
            self.action_export_bundle = QAction(
                self.tr('Export interchange bundle…'), self.iface.mainWindow())
            self.action_export_bundle.setToolTip(self.tr(
                'Write the design as an open FiberQ interchange bundle (.gpkg)'))
            self.action_export_bundle.triggered.connect(self.export_interchange_bundle)
            try:
                self.actions.append(self.action_export_bundle)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
            try:
                self.iface.addPluginToMenu('FiberQ', self.action_export_bundle)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Import interchange bundle (WP3 task 3.3) ---
        try:
            self.action_import_bundle = QAction(
                self.tr('Import interchange bundle…'), self.iface.mainWindow())
            self.action_import_bundle.setToolTip(self.tr(
                'Read an open FiberQ interchange bundle into this project'))
            self.action_import_bundle.triggered.connect(self.import_interchange_bundle)
            try:
                self.actions.append(self.action_import_bundle)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
            try:
                self.iface.addPluginToMenu('FiberQ', self.action_import_bundle)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Stored lengths follow geometry edits (core/length_sync.py) ---
        # Idempotent re-init: an initGui() that ran without a clean unload must
        # not leave a second LengthSync connected, or one vertex move would be
        # written twice. Read that module before changing its guards -- the
        # naive version of this hook segfaults QGIS on redo.
        try:
            previous = getattr(self, "_length_sync", None)
            if previous is not None:
                previous.detach()
            from .core.length_sync import install as install_length_sync
            self._length_sync = install_length_sync(QgsProject.instance())
        except Exception as e:
            logger.warning(f"Stored lengths will not follow edits this session: {e}")
            self._length_sync = None

        # --- Each new feature gets a FiberQ ID of its own at the save (core/identity_sync.py) ---
        # Copies, split parts and features added with QGIS's own tools; the
        # dispatcher below runs it first at every save. Idempotent re-init, as
        # above.
        try:
            previous = getattr(self, "_identity_sync", None)
            if previous is not None:
                previous.detach()
            from .core.identity_sync import install as install_identity_sync
            self._identity_sync = install_identity_sync(QgsProject.instance())
        except Exception as e:
            logger.warning(f"Copies and new features will not get their own FiberQ ID this session: {e}")
            self._identity_sync = None

        # --- Slack loops and fibre breaks keep naming their cable (core/link_sync.py) ---
        # The dispatcher below runs it after the identity sweep, so a cable
        # added in the same transaction has its FiberQ ID by then. It also
        # re-totals a cable once a save of QGIS's own changed its slack loops,
        # through the plugin's slack manager, read when it does. Idempotent
        # re-init, as above.
        try:
            previous = getattr(self, "_link_sync", None)
            if previous is not None:
                previous.detach()
            from .core.link_sync import install as install_link_sync
            self._link_sync = install_link_sync(QgsProject.instance(), slack_manager=lambda: self.slack_manager)
        except Exception as e:
            logger.warning(f"Slack loops and fibre breaks will not keep their cable references this session: {e}")
            self._link_sync = None

        # --- One commit-time slot for every layer (core/commit_dispatch.py) ---
        # It runs the identity sweep, the cable reference keeping and the
        # length sweep above, in that order, when a layer is saved. In
        # "Automatic transaction groups" a hook writing from any layer's slot
        # but the one whose save started the group's commit crashes QGIS; that
        # module says why. Idempotent re-init, as above.
        try:
            previous = getattr(self, "_commit_dispatch", None)
            if previous is not None:
                previous.detach()
            from .core.commit_dispatch import install as install_commit_dispatch
            self._commit_dispatch = install_commit_dispatch(
                QgsProject.instance(), hooks=[self._identity_sync, self._link_sync, self._length_sync])
        except Exception as e:
            logger.warning(f"FiberQ's commit-time hooks will not run this session: {e}")
            self._commit_dispatch = None

        # --- FiberQ Settings button (toolbar + menu) ---
        try:
            import os
            from qgis.PyQt.QtGui import QIcon
            if not hasattr(self, 'action_settings'):
                icon_path_settings = os.path.join(os.path.dirname(__file__), 'icons', 'ic_settings.svg')
                icon_settings = QIcon(icon_path_settings) if os.path.exists(icon_path_settings) else QIcon()
                self.action_settings = QAction(icon_settings, self.tr('Settings'), self.iface.mainWindow())
                self.action_settings.triggered.connect(self.open_fiberq_settings)
                try:
                    if self.toolbar is not None:
                        self.toolbar.addAction(self.action_settings)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")
                try:
                    self.iface.addPluginToMenu('FiberQ', self.action_settings)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")
                try:
                    self.actions.append(self.action_settings)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Change element type (toolbar) ---
        try:
            if not hasattr(self, 'action_change_element_type'):
                icon = _load_icon('ic_change_element_type.svg')
                self.action_change_element_type = QAction(icon, self.tr('Change element type'), self.iface.mainWindow())
                self.action_change_element_type.setToolTip(self.tr('Smart selection + change element type (visual style)'))
                self.action_change_element_type.triggered.connect(self.activate_change_element_type_tool)
                try:
                    self.toolbar.addAction(self.action_change_element_type)
                except Exception:
                    try:
                        self.iface.addToolBarIcon(self.action_change_element_type)
                    except Exception as e:
                        logger.debug(f"Error in FiberQPlugin.initGui: {e}")
                try:
                    self.actions.append(self.action_change_element_type)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # --- Move elements + link images to elements ---
        try:
            # Move elements
            self.action_move_elements = QAction(_load_icon('ic_move_elements.svg'), self.tr('Move elements'), self.iface.mainWindow())
            self.action_move_elements.setToolTip(self.tr('Move elements on the map (click-move-click)'))
            self.action_move_elements.triggered.connect(self.ui_move_elements)

            # Import picture
            self.action_import_image = QAction(_load_icon('ic_import_picture.svg'), self.tr('Import picture to element'), self.iface.mainWindow())
            #: Toolbar tooltip. Static text built once at startup, so there
            #: is no count to plug in: "(s)" here just means "one or more".
            #: Render it with whatever generic/plural form reads naturally.
            self.action_import_image.setToolTip(self.tr('Link a .jpg/.png picture to selected element(s)'))
            self.action_import_image.triggered.connect(self.ui_import_image)

            # Clear picture
            self.action_clear_image = QAction(_load_icon('ic_clear_picture.svg'), self.tr('Clear picture from element'), self.iface.mainWindow())
            #: Toolbar tooltip. "Unlink" = detach the picture reference from
            #: the element; the image file on disk is NOT deleted. Static text, so
            #: "(s)" just means "one or more" - no count is substituted.
            self.action_clear_image.setToolTip(self.tr('Unlink picture from selected element(s)'))
            self.action_clear_image.triggered.connect(self.ui_clear_image)

            # Add actions to toolbar
            try:
                self.toolbar.addAction(self.action_move_elements)
                self.toolbar.addAction(self.action_import_image)
                self.toolbar.addAction(self.action_clear_image)
            except Exception:
                try:
                    self.iface.addToolBarIcon(self.action_move_elements)
                    self.iface.addToolBarIcon(self.action_import_image)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")

            # Keep for language toggling (match legacy behavior)
            try:
                self.actions.append(self.action_move_elements)
                self.actions.append(self.action_import_image)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Install image click watcher (once)
        try:
            if not hasattr(self, '_img_click_watcher'):
                self._img_click_watcher = CanvasImageClickWatcher(self)
                try:
                    self.iface.mapCanvas().viewport().installEventFilter(self._img_click_watcher)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.initGui: {e}")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.initGui: {e}")

        # Quick Toolbar (v1.2 — Feature 4)
        try:
            from .ui.quick_toolbar import QuickToolbar
            self.quick_toolbar = QuickToolbar(self)
        except Exception as e:
            logger.debug(f"Error creating Quick Toolbar: {e}")
            self.quick_toolbar = None

        # WP1b: run the versioned schema-migration runner on project load.
        # Deferred (~1s) so all layersAdded handlers (alias / name
        # canonicalisation) finish first. The slot is stored on self so unload()
        # can disconnect the *same* callable -- the previous code connected an
        # inline lambda but disconnected a bound method, so it never disconnected.
        # The one-shot at init covers a project already open when the plugin loads.
        try:
            from qgis.PyQt.QtCore import QTimer
            # Idempotent re-init: drop any slot from a previous initGui that ran
            # without a clean unload, so we never accumulate connections.
            prev_slot = getattr(self, "_schema_migration_slot", None)
            if prev_slot is not None:
                try:
                    QgsProject.instance().readProject.disconnect(prev_slot)
                except Exception as e:
                    logger.debug(f"Could not disconnect previous schema migration slot: {e}")
            self._schema_migration_slot = (
                lambda *args: QTimer.singleShot(1000, self._run_schema_migrations)
            )
            QgsProject.instance().readProject.connect(self._schema_migration_slot)
            QTimer.singleShot(2000, self._run_schema_migrations)
        except Exception as e:
            logger.debug(f"Error scheduling schema migration: {e}")

    def _color_catalogs_key(self):
        """Get color catalogs storage key."""
        # Phase 3.7: Delegate to ColorManager
        if self.color_manager:
            return self.color_manager.color_catalogs_key()
        return "ColorCatalogs/catalogs_v1"

    def _default_color_sets(self):
        """Get default color sets."""
        # Phase 3.7: Delegate to ColorManager
        if self.color_manager:
            try:
                return self.color_manager.get_default_color_sets()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._default_color_sets: {e}")
        return []

    def _load_color_catalogs(self):
        """Load color catalogs. See :mod:`fiberq.core.project_store` (R5).

        The handler that used to be here had its own default of
        ``{"catalogs": []}`` -- EMPTY, where the layer below falls back to the
        built-in TIA-598-C list. So the two disagreed about what a failure looks
        like, and this is the method the colour dialog actually calls: the
        dialog opened with an empty list and its Save then wrote
        ``{"catalogs": []}`` over whatever was there.
        """
        if self.color_manager:
            return self.color_manager.load_color_catalogs()
        return {"catalogs": []}

    def _save_color_catalogs(self, data):
        """Save color catalogs. True when the entry reached the project.

        The colour dialog calls this immediately before ``accept()``, so the
        discarded result meant the dialog closed as though the catalogue the
        user had just built were saved.
        """
        if self.color_manager:
            return self.color_manager.save_color_catalogs(data)
        return False

    def _list_color_codes(self):
        """List color codes."""
        if self.color_manager:
            try:
                return self.color_manager.list_color_codes()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._list_color_codes: {e}")
        return []

    def open_color_catalog_manager(self):
        """Open the color catalog manager dialog."""
        if self.color_manager:
            try:
                self.color_manager.open_color_catalog_manager(self)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.open_color_catalog_manager: {e}")

    def activate_breakpoint_tool(self):
        """Aktivira alat za dodavanje tačke na lom trase (BreakpointTool).

        No init_layer() here: BreakpointTool.__init__(canvas, iface, plugin) never
        receives or reads the Poles layer, so creating one only added an empty
        "Poles" entry to the Layers panel on Split route.
        """
        self.breakpoint_tool = BreakpointTool(self.iface.mapCanvas(), self.iface, self)
        self.iface.mapCanvas().setMapTool(self.breakpoint_tool)
        self._record_cmd('split_route')

    def activate_manual_route_tool(self):
        self.manual_route_tool = ManualRouteTool(self.iface, self)
        self.iface.mapCanvas().setMapTool(self.manual_route_tool)
        self._record_cmd('manual_route')

    def activate_extension_tool(self):
        """Activate the Joint Closure placement tool.

        No init_layer() here: ExtensionTool writes only to the Joint Closures
        layer, which it resolves or creates itself on each click. Creating the
        Poles layer only added an empty "Poles" entry to the Layers panel before
        the user had clicked anything.
        """
        self.extension_tool = ExtensionTool(self.iface.mapCanvas())
        self.extension_tool.plugin = self  # v1.2: for undo_manager access
        self.iface.mapCanvas().setMapTool(self.extension_tool)
        self._record_cmd('place_joint_closure')

    def activate_place_element_tool(self, layer_name, symbol_spec=None):
        try:
            self._place_element_tool = PlaceElementTool(self.iface.mapCanvas(), layer_name, symbol_spec)
            self._place_element_tool.plugin = self  # v1.2: for undo_manager access
            self.iface.mapCanvas().setMapTool(self._place_element_tool)
            self._record_cmd('place_element', layer_name=layer_name, symbol_spec=symbol_spec)
        except Exception as e:
            #: Error-dialog title. "Placing elements" is FiberQ's name for the
            #: CATEGORY of passive optical elements you drop on the map (ODF, TB,
            #: OTB, TO, patch panel, joint closures) - it is the layer-group label,
            #: not the -ing action of placing. Treat as a noun phrase.
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Placing elements"),
                                 self.tr("Error: {details}").format(details=e))

    def activate_fiber_break_tool(self):
        """Activate the fiber-break map tool. Falls back to simple point placement if import fails."""
        try:
            # Prefer the dedicated FiberBreakTool from addons
            from .addons.fiber_break import FiberBreakTool
            self._fiber_break_tool = FiberBreakTool(self.iface)
            self.iface.mapCanvas().setMapTool(self._fiber_break_tool)
        except Exception:
            try:
                # fallback keeps previous behavior (compatibility)
                symbol_spec = {
                    'name': 'circle',
                    'color': 'black',
                    'size': '4',
                    'size_unit': 'MM',   # bitno: ekran, ne map units
                }
                self._place_element_tool = PlaceElementTool(self.iface.mapCanvas(), "Fiber break", symbol_spec)
                self._place_element_tool.plugin = self  # v1.2: for undo_manager access
                self.iface.mapCanvas().setMapTool(self._place_element_tool)
            except Exception as e:
                QMessageBox.critical(self.iface.mainWindow(), self.tr("Fiber break"),
                                     self.tr("Error activating: {details}").format(details=e))
                return

        # After activating tool, find all break layers and apply fixed style
        try:
            from qgis.core import QgsProject, QgsVectorLayer, QgsWkbTypes

            for lyr in QgsProject.instance().mapLayers().values():
                if not isinstance(lyr, QgsVectorLayer):
                    continue
                if lyr.geometryType() != QgsWkbTypes.GeometryType.PointGeometry:
                    continue

                name = (lyr.name() or "").lower()
                # cover both English and Serbian names
                if "fiber break" in name or "prekid" in name:
                    self._apply_prekid_style(lyr)

                    # Field aliases (EN) - user view, field names ostaju isti radi kompatibilnosti koda
                    try:
                        fields = lyr.fields()
                        alias_map = {
                            "naziv": "Name",
                            "cable_layer_id": "Cable layer ID",
                            "cable_fid": "Cable feature ID",
                            "distance_m": "Distance (m)",
                            "segments_hit": "Segments hit",
                            "vreme": "Time",
                        }

                        for fn, al in alias_map.items():
                            idx = fields.indexOf(fn)
                            if idx != -1:
                                lyr.setFieldAlias(idx, al)

                        try:
                            lyr.updateFields()
                        except Exception as e:
                            logger.debug(f"Error in FiberQPlugin.activate_fiber_break_tool: {e}")
                        try:
                            lyr.triggerRepaint()
                        except Exception as e:
                            logger.debug(f"Error in FiberQPlugin.activate_fiber_break_tool: {e}")
                    except Exception as e:
                        logger.debug(f"Error in FiberQPlugin.activate_fiber_break_tool: {e}")

        except Exception as e:
            # if something fails, do not crash tool - just skip style
            logger.debug(f"Could not apply fiber break style: {e}")

        self._record_cmd('fiber_break')

    def activate_smart_select_tool(self):
        """Uključi pametnu višeslojnu selekciju (bez promene aktivnog sloja)."""
        try:
            self._smart_select_tool = SmartMultiSelectTool(self.iface, self)
            self.iface.mapCanvas().setMapTool(self._smart_select_tool)
            # create selection memory if doesn't exist
            if not hasattr(self, 'smart_selection'):
                self.smart_selection = []
            # informacija korisniku
            try:
                self.iface.messageBar().pushInfo(self.tr("Smart selection"),
                                                 self.tr("Click on the elements to select/deselect them. Selections on other layers are not touched."))
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.activate_smart_select_tool: {e}")
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Smart selection"),
                                 self.tr("Error: {details}").format(details=e))

    def activate_branch_info_tool(self):
        """Aktiviraj alat: klik na cable → info o grananju u message baru."""
        try:
            self._branch_info_tool = BranchInfoTool(self)
            self.iface.mapCanvas().setMapTool(self._branch_info_tool)
            try:
                self.iface.messageBar().pushInfo(
                    self.tr("Branch info"),
                    self.tr("Click on cable to show number of cables/types/capacities at that point "
                            "(right click or ESC to exit).")
                )
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.activate_branch_info_tool: {e}")
        except Exception as e:
            from qgis.PyQt.QtWidgets import QMessageBox
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Branch info"),
                                 self.tr("Error: {details}").format(details=e))

    def clear_all_selections(self):
        """Skloni selekciju sa svih slojeva (ne briše objekte)."""
        for lyr in QgsProject.instance().mapLayers().values():
            try:
                if isinstance(lyr, QgsVectorLayer):
                    lyr.removeSelection()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.clear_all_selections: {e}")
        # clear internal list too
        try:
            self.smart_selection = []
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.clear_all_selections: {e}")

    def open_optical_schematic(self):
        try:
            # keep reference so dialog is not collected by GC
            if not hasattr(self, "_schematic_dlg") or self._schematic_dlg is None:
                self._schematic_dlg = OpticalSchematicDialog(self)
            self._schematic_dlg.show()
            self._schematic_dlg.raise_()
            self._schematic_dlg.activateWindow()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Optical schematic"),
                                 self.tr("Error: {details}").format(details=e))

# === RELACIJE ===
    def open_relations_dialog(self):
        try:
            dlg = RelationsDialog(self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Relations"),
                                 self.tr("Error opening dialog: {details}").format(details=e))

    def _relations_storage_key(self):
        """Get relations storage key."""
        # Phase 3.4: Delegate to RelationsManager
        if self.relations_manager:
            return self.relations_manager.relations_storage_key()
        return "Relacije/relations_v1"

    def _load_relations(self):
        """Load relations. See :mod:`fiberq.core.project_store` (R5)."""
        if self.relations_manager:
            return self.relations_manager.load_relations()
        return {"relations": []}

    def _save_relations(self, data):
        """Save relations. True when the entry reached the project.

        The relations dialog calls this from four separate user actions -- new
        relation, deleted relation, cables assigned, cables removed -- and
        refreshes from its own in-memory copy either way, so all four could
        fail with no message and no sign in the dialog.
        """
        if self.relations_manager:
            return self.relations_manager.save_relations(data)
        return False

    def _relation_by_id(self, data, rid):
        """Get relation by ID."""
        if self.relations_manager:
            try:
                return self.relations_manager.get_relation_by_id(data, rid)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._relation_by_id: {e}")
        return None

    def list_all_cables(self):
        """List all cables."""
        if self.cable_manager:
            try:
                return self.cable_manager.list_all_cables()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.list_all_cables: {e}")
        return []

    # === LATENT ELEMENTS (pass-through points) ===

    def _latent_storage_key(self):
        """Get latent storage key."""
        # Phase 3.4: Delegate to RelationsManager
        if self.relations_manager:
            return self.relations_manager.latent_storage_key()
        return "LatentElements/latent_v1"

    def _load_latent(self):
        """Load latent elements. See :mod:`fiberq.core.project_store` (R5)."""
        if self.relations_manager:
            return self.relations_manager.load_latent()
        return {"cables": {}}

    def _save_latent(self, data):
        """Save latent elements. True when the entry reached the project."""
        if self.relations_manager:
            return self.relations_manager.save_latent(data)
        return False

    def _cable_key(self, layer_id, fid):
        """Generate cable key."""
        if self.relations_manager:
            try:
                return self.relations_manager.cable_key(layer_id, fid)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._cable_key: {e}")
        return f"{layer_id}:{int(fid)}"

    def _relation_name_by_cable(self, cables=None):
        """Get relation name by cable: ``{(layer_id, fid): name}``, each cable under its current pair. ``cables``
        are the listed cables, when the caller has them already."""
        if self.relations_manager:
            try:
                return self.relations_manager.get_relation_name_by_cable(cables)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._relation_name_by_cable: {e}")
        return {}

    def list_all_pipes(self):
        """List all pipes."""
        if self.pipe_manager:
            try:
                return self.pipe_manager.list_all_pipes()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.list_all_pipes: {e}")
        return []

    def _find_candidate_elements_for_cable(self, cable_layer, cable_feature, tol=5.0,
                                           elements=None, first=False):
        """Find candidate elements for cable. See DataManager.find_candidate_elements_for_cable."""
        if self.relations_manager:
            try:
                return self.relations_manager.find_candidate_elements_for_cable(
                    cable_layer, cable_feature, tol, elements=elements, first=first)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._find_candidate_elements_for_cable: {e}")
        return []

    def open_latent_elements_dialog(self):
        try:
            dlg = LatentElementsDialog(self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), self.tr("List of latent elements"),
                                 self.tr("Error: {details}").format(details=e))

    # =========================================================================
    # PHASE 0.1: UUID MIGRATION FOR FIBERQ DESIGNER
    # =========================================================================

    def _migrate_uuids(self):
        """
        Run UUID migration on all FiberQ layers in the current project.

        Called once after plugin loads (via QTimer) and on every project open.
        Adds fiberq_uuid field to layers that don't have it and backfills
        UUIDs for existing features.
        """
        try:
            from .utils.uuid_utils import migrate_project_uuids
            results = migrate_project_uuids()
            if results:
                total = sum(results.values())
                layers_str = ", ".join(f"{name} ({count})" for name, count in results.items())
                self.iface.messageBar().pushInfo(
                    "FiberQ",
                    f"UUID migration: assigned {total} UUIDs across {len(results)} layers ({layers_str})"
                )
                logger.debug(f"UUID migration results: {results}")
        except Exception as e:
            logger.debug(f"Error in UUID migration: {e}")

    def _warn_if_project_is_from_a_newer_qgis(self):
        """Say once, on open, when QGIS 4 wrote settings this QGIS cannot read.

        QGIS 4 serialises project properties in a form QGIS 3 does not
        understand, so opening a QGIS 4 project here loses **every** FiberQ
        project entry -- relations, colour catalogues, latent elements, picture
        and drawing links, the auto-save path, the validation settings, and
        WP3's interchange passthrough store, which the warning did not name
        before 1.6.0. Two of them fail quietly: the colour catalogues
        fall back to built-in defaults, so the user sees plausible colours
        rather than an absence, and the passthrough store holds another tool's
        data carried through an import.

        QGIS logs its own generic "saved with a newer version" line to the log
        panel, which says nothing about FiberQ and is not where anyone is
        looking.
        """
        from .core.project_compat import opened_a_newer_project
        from .utils.compat import QGIS_VERSION_INT
        from .utils.uuid_utils import FIBERQ_UUID_FIELD

        project = QgsProject.instance()
        try:
            saved_major = project.lastSaveVersion().majorVersion()
        except (AttributeError, RuntimeError) as exc:
            logger.warning(f"Could not read the version this project was saved with: {exc}")
            return

        ours = any(
            isinstance(layer, QgsVectorLayer) and FIBERQ_UUID_FIELD in layer.fields().names()
            for layer in project.mapLayers().values())
        if not opened_a_newer_project(saved_major, QGIS_VERSION_INT // 10000, ours):
            return

        #: Shown once when a project saved in QGIS 4 is opened in QGIS 3. The
        #: settings cannot be read here, and saving would remove them for good.
        src = QT_TRANSLATE_NOOP(
            'FiberQPlugin',
            "This project was saved in QGIS 4. Its FiberQ settings -- relations, colour "
            "catalogues, pass-through elements, picture and drawing links, the auto-save "
            "path, validation settings, and what an interchange import kept for other "
            "tools -- cannot be read in QGIS 3. Do not save it here: that removes them "
            "permanently.")
        # No placeholders, so no safe_format: there is nothing for a renamed
        # one to break.
        self.iface.messageBar().pushWarning(
            'FiberQ', QCoreApplication.translate('FiberQPlugin', src))

    def _run_schema_migrations(self):
        """Run the versioned schema-migration runner (WP1b) on the current project.

        Two responsibilities on every project load:
        1. The version-gated migration runner: reads the stored schema marker,
           upgrades an older project to the current version, and stamps the
           marker (only on success -- a failed step is retried on the next load).
        2. The fiberq_uuid identity invariant: an idempotent backfill that runs
           regardless of the marker, because imports / external edits can add
           NULL-uuid features to an already-migrated project. This keeps the old
           always-on healing behaviour that the version gate would otherwise drop.
        """
        prj = QgsProject.instance()

        # Standing step, at every open: the column a slack loop or fibre break
        # keeps its cable's FiberQ ID in (core/cable_links.py), added to file
        # layers (GeoPackage, shapefile, GeoJSON and other files QGIS reads
        # through OGR) and to memory layers, never to a database table, and
        # never to a layer being edited or in a file another program has
        # locked.
        # A refusal is one WARNING in the log, never a message: the layer then
        # names its cables by the pair alone, as before 1.8.0. So does a layer
        # with a column of that name the user made, which is left as it is.
        try:
            from .core.cable_links import ensure_link_fields
            ensure_link_fields(prj)
        except Exception as e:
            logger.warning(f"The Cable FiberQ UUID column could not be checked: {e}")

        steps_done = []
        failed_step = ""
        try:
            from .core.migrations import run_migrations
            report = run_migrations(prj)
            steps_done = report.steps
            failed_step = report.failed_step
            if report.ran:
                self.iface.messageBar().pushInfo("FiberQ", report.summary())
                logger.debug(f"Schema migration: {report}")
            elif failed_step:
                # Said once per open. It used to be logged at debug level, so a
                # project whose FiberQ IDs could not be added or saved -- a
                # locked or read-only GeoPackage, a database login that does not
                # own the table -- was retried at every open with nothing said.
                src = QT_TRANSLATE_NOOP(
                    'FiberQPlugin',
                    "FiberQ could not finish upgrading this project, and tries again the next time it"
                    " is opened: {details}")
                report_error(self.tr("Project upgrade"), None,
                             safe_format(self.tr(src), src, details="; ".join(report.errors)),
                             self.iface)
            elif report.errors:
                logger.debug(f"Schema migration not applied: {report.summary()}")
        except Exception as e:
            logger.debug(f"Error running schema migrations: {e}")

        # Standing identity invariant -- heal any features still lacking a UUID.
        # Skipped when the migration above ran the uuid step this load, saved or
        # not: after a refusal the same backfill would only be refused again,
        # after another wait on the same locked file.
        try:
            from .utils.uuid_utils import migrate_project_uuids
            if "uuid-identity" not in steps_done and failed_step != "uuid-identity":
                healed = migrate_project_uuids(prj)
                if healed:
                    total = sum(healed.values())
                    logger.debug(f"UUID invariant backfilled {total} features: {healed}")
        except Exception as e:
            logger.warning(f"The FiberQ ID backfill did not finish: {e}")

    def unload(self):
        # WP1b: disconnect the schema-migration slot -- the same callable we
        # connected, so the disconnect actually succeeds.
        try:
            slot = getattr(self, "_schema_migration_slot", None)
            if slot is not None:
                QgsProject.instance().readProject.disconnect(slot)
        except Exception as e:
            logger.debug(f"Could not disconnect schema migration slot: {e}")

        # Cut infrastructure's queue of cut cables first (core/cut_links.py): a
        # cut saved before the unload moves its slack loops, fibre breaks,
        # relations and pass-through elements now, with every commit-time hook
        # below still attached; then it leaves no connection or timer behind.
        try:
            pending = getattr(self, "_pending_cuts", None)
            if pending is not None:
                pending.detach()
            self._pending_cuts = None
        except Exception as e:
            logger.warning(f"Could not stop Cut infrastructure's queue of saved cuts: {e}")

        # Stop following geometry edits, and disconnect every per-layer slot it
        # holds -- a live connection surviving a plugin reload would write the
        # length twice per gesture, and point at a dead Python object.
        try:
            sync = getattr(self, "_length_sync", None)
            if sync is not None:
                sync.detach()
            self._length_sync = None
        except Exception as e:
            logger.warning(f"Could not stop the length sync: {e}")

        # And the FiberQ ID sweep, with the per-layer slots it connected.
        try:
            identity = getattr(self, "_identity_sync", None)
            if identity is not None:
                identity.detach()
            self._identity_sync = None
        except Exception as e:
            logger.warning(f"Could not stop the FiberQ ID sweep: {e}")

        # And the cable reference keeping, with the per-layer slots it connected.
        try:
            links = getattr(self, "_link_sync", None)
            if links is not None:
                links.detach()
            self._link_sync = None
        except Exception as e:
            logger.warning(f"Could not stop the cable reference keeping: {e}")

        # The same for the commit-time slot every layer has: one surviving a
        # reload would run every hook twice per save, on a dead plugin's hooks.
        try:
            dispatch = getattr(self, "_commit_dispatch", None)
            if dispatch is not None:
                dispatch.detach()
            self._commit_dispatch = None
        except Exception as e:
            logger.warning(f"Could not stop FiberQ's commit-time hooks: {e}")

        # Clear undo stacks (v1.2 — Feature 2)
        try:
            if hasattr(self, 'undo_manager') and self.undo_manager:
                self.undo_manager.clear()
        except Exception as e:
            logger.debug(f"Error clearing undo stacks: {e}")

        # Cleanup Command Manager (v1.2 — Feature 3)
        try:
            if hasattr(self, 'command_manager') and self.command_manager:
                self.command_manager.unload()
        except Exception as e:
            logger.debug(f"Error unloading command manager: {e}")

        # Cleanup Quick Toolbar (v1.2 — Feature 4)
        try:
            if hasattr(self, 'quick_toolbar') and self.quick_toolbar:
                self.quick_toolbar.unload()
        except Exception as e:
            logger.debug(f"Error unloading quick toolbar: {e}")

        # Cleanup hotkeys
        try:
            for sc in getattr(self, '_hk_shortcuts', []):
                try:
                    sc.activated.disconnect()
                    sc.setParent(None)
                    sc.deleteLater()
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.unload: {e}")
            self._hk_shortcuts = []
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")

        # Auto cleanup for auto gpkg toggle
        try:
            self.iface.removeToolBarIcon(self.action_auto_gpkg)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")
        try:
            self.action_auto_gpkg.setChecked(False)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")
        # Disconnect project signal for auto GPKG if connected
        try:
            QgsProject.instance().layerWasAdded.disconnect(self.ui_routing._on_layer_added_auto_gpkg)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")

        # The two project hooks that untick auto-save. A live connection
        # surviving a plugin reload would point at a dead Python object.
        try:
            QgsProject.instance().readProject.disconnect(self._warn_if_project_is_from_a_newer_qgis)
        except TypeError as e:
            logger.warning(f"newer-project warning hook was not connected: {e}")

        for signal in ("cleared", "readProject"):
            try:
                getattr(QgsProject.instance(), signal).disconnect(
                    self.ui_routing.on_project_target_changed)
            except TypeError as e:
                # Connected unconditionally in initGui, so this only fires on a
                # second unload -- worth a line rather than a shrug.
                logger.warning(f"auto-save {signal} hook was not connected: {e}")

        try:
            QgsProject.instance().layersAdded.disconnect(self._on_layers_added)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")
        # The watch _on_layers_added put on each layer's style loads: deleting
        # it drops every one of its connections.
        watch = getattr(self, "_fid_alias_watch", None)
        self._fid_alias_watch = None
        if watch is not None and not sip.isdeleted(watch):
            sip.delete(watch)

        # WP2: take the validation dock back down. It is added with
        # iface.addDockWidget(), so it is NOT covered by the self.actions loop
        # below and would survive a plugin reload as a dead panel.
        try:
            panel = getattr(self, '_validation_panel', None)
            if panel is not None:
                self.iface.removeDockWidget(panel)
                panel.deleteLater()
        except Exception as e:
            logger.debug(f"Could not remove validation panel: {e}")
        self._validation_panel = None

        # Auto-cleanup for save_gpkg action (safety)
        try:
            self.iface.removeToolBarIcon(self.action_save_gpkg)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")
        for action in self.actions:
            self.iface.removePluginMenu('FiberQ', action)
            self.iface.removeToolBarIcon(action)

        # WP1: drop the language selector widget action, otherwise the button is
        # duplicated on the toolbar every time the plugin is reloaded.
        # initGui() added it with self.toolbar.addWidget(), i.e. to FiberQ's OWN
        # toolbar, so it has to come off with self.toolbar.removeAction().
        # iface.removeToolBarIcon() only touches the shared QGIS plugin toolbar
        # and was a silent no-op here. Must run BEFORE 'del self.toolbar' below.
        try:
            _lang_action = getattr(self, '_fiberq_lang_widget_action', None)
            _lang_toolbar = getattr(self, 'toolbar', None)
            if _lang_action is not None and _lang_toolbar is not None:
                _lang_toolbar.removeAction(_lang_action)
        except Exception as e:
            logger.debug(f"Error removing language selector: {e}")
        self._fiberq_lang_widget_action = None
        self._fiberq_lang_button = None
        self._fiberq_lang_actions = {}

        del self.toolbar
        self.layer = None
        # Schematic view – clear
        try:
            if hasattr(self, 'action_schematic') and self.action_schematic:
                self.iface.removeToolBarIcon(self.action_schematic)
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.unload: {e}")

        # WP1: uninstall the translation catalogue
        try:
            remove_translator(getattr(self, 'translator', None))
        except Exception as e:
            logger.debug(f"Error removing translator: {e}")
        self.translator = None
        # U17: take the schematic view down with the plugin. close() only hides
        # it, and it is parented to the main window, so dropping the reference
        # left it -- and this whole plugin, through dlg.core -- connected and
        # rebuilding for the rest of the session, one more copy per reload.
        dlg = getattr(self, '_schematic_dlg', None)
        self._schematic_dlg = None
        if dlg is not None and not sip.isdeleted(dlg):
            try:
                dlg.teardown()
            except (RuntimeError, TypeError) as e:
                logger.warning(f"Could not disconnect the schematic view: {e}")
            dlg.close()
            dlg.deleteLater()

    def _apply_poles_field_aliases(self, layer):
        """Apply English field aliases to the poles layer.

        Delegates to utils.field_aliases module.
        """
        from .utils.field_aliases import apply_poles_field_aliases
        apply_poles_field_aliases(layer)

    def _apply_route_field_aliases(self, layer):
        """Apply English field aliases and value map to a route layer.

        Delegates to utils.field_aliases module.
        """
        from .utils.field_aliases import apply_route_field_aliases
        apply_route_field_aliases(layer)

    def _apply_manhole_field_aliases(self, layer: QgsVectorLayer) -> None:
        """Apply English field aliases to a manhole layer.

        Delegates to utils.field_aliases module.
        """
        from .utils.field_aliases import apply_manhole_field_aliases
        apply_manhole_field_aliases(layer)

    def _apply_cable_field_aliases(self, layer):
        """Apply English field aliases to a cable layer.

        Delegates to utils.field_aliases module.
        """
        from .utils.field_aliases import apply_cable_field_aliases
        apply_cable_field_aliases(layer, migrate_values=True)

    def _set_cable_layer_alias(self, layer):
        """Set English layer names for cable layers.

        Converts:
        - 'Kablovi_podzemni' -> 'Underground cables'
        - 'Kablovi_vazdusni' -> 'Aerial cables'
        """
        if layer is None:
            return
        try:
            name = layer.name() or ""
            if name in ("Kablovi_podzemni", "Underground cables"):
                layer.setName("Underground cables")
            elif name in ("Kablovi_vazdusni", "Aerial cables"):
                layer.setName("Aerial cables")
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin._set_cable_layer_alias: {e}")

    def _on_layers_added(self, layers):
        from qgis.core import QgsVectorLayer, QgsWkbTypes

        from .utils.field_aliases import WrongFidAliasWatch, clear_wrong_fid_alias

        cable_names = {"Aerial cables", "Underground cables", "Kablovi_vazdusni", "Kablovi_podzemni"}

        # Whose cable_uuid column each slack and fibre break layer has is
        # judged again at its next use: a layer added may hold the cables its
        # values name, or be such a layer itself (core/cable_links.py).
        from .core.cable_links import forget_link_columns
        forget_link_columns()

        # QGIS's own Add Layer loads the default style only after this hook has
        # run, so the clear below is repeated on each style load (unload deletes it).
        watch = getattr(self, "_fid_alias_watch", None)
        if watch is None:
            watch = self._fid_alias_watch = WrongFidAliasWatch()

        for layer in layers:
            if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
                continue

            # Ahead of the branches, which each end in `continue`, so it reaches
            # every layer: the fid alias branch 3 gave up to 1.5.0 is kept in
            # saved projects and in GeoPackage default styles.
            clear_wrong_fid_alias(layer)
            watch.follow(layer)

            lname = (layer.name() or "")
            lname_l = lname.lower().strip()
            gtype = layer.geometryType()
            fset = {f.name() for f in layer.fields()}

            # 1) CABLES (Line)
            if gtype == QgsWkbTypes.GeometryType.LineGeometry and lname in cable_names:
                self._stylize_cable_layer(layer)      # EN legend labels
                self._apply_cable_field_aliases(layer)   # EN user view
                self._set_cable_layer_alias(layer)       # EN layer name
                layer.triggerRepaint()
                continue

            # 2) FIBER BREAK (Point)
            if gtype == QgsWkbTypes.GeometryType.PointGeometry and {
                "cable_layer_id", "cable_fid", "distance_m", "segments_hit", "vreme"
            }.issubset(fset):
                alias_map = {
                    "naziv": "Name",
                    "cable_layer_id": "Cable layer ID",
                    "cable_fid": "Cable feature ID",
                    "distance_m": "Distance (m)",
                    "segments_hit": "Segments hit",
                    "vreme": "Time",
                }
                fields = layer.fields()
                for fn, al in alias_map.items():
                    idx = fields.indexFromName(fn)
                    if idx != -1:
                        layer.setFieldAlias(idx, al)
                layer.triggerRepaint()
                continue

            # 3) JOINT CLOSURES (Point) - filtered to not catch ODF/TB/OTB/TO...
            # Dozvoli:
            # - by layer name (Joint Closures) even with suffixes
            # - or if layer actually has only id,fid,naziv fields
            if gtype == QgsWkbTypes.GeometryType.PointGeometry and (
                lname_l.startswith("joint closures")
                or lname_l.startswith("nastav")  # noqa: W503
                or fset.issubset({"id", "fid", "naziv"})  # noqa: W503
            ):
                # No alias for fid: in a GeoPackage it is the table's key, not a
                # cable (utils.field_aliases.WRONG_FID_ALIAS).
                alias_map = {
                    "id": "ID",
                    "naziv": "Name",
                }
                fields = layer.fields()
                for fn, al in alias_map.items():
                    idx = fields.indexFromName(fn)
                    if idx != -1:
                        layer.setFieldAlias(idx, al)
                layer.triggerRepaint()
                continue

            # 3.5) ROUTE (Line) – EN field aliases + EN layer name (posle export/import iz Preview Map)
            if gtype == QgsWkbTypes.GeometryType.LineGeometry and (
                lname_l.startswith("route")
                or lname_l.startswith("trasa")  # noqa: W503
                or {"naziv", "duzina", "tip_trase"}.issubset(fset)  # noqa: W503
            ):
                try:
                    self._apply_route_field_aliases(layer)   # EN user view (aliases + valuemap)
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin._on_layers_added: {e}")
                layer.triggerRepaint()
                continue

            # 3.6) POLES (Point) – EN field aliases + EN layer name
            if gtype == QgsWkbTypes.GeometryType.PointGeometry and (
                lname_l.startswith("poles")
                or lname_l.startswith("stubov")  # noqa: W503
                or {"tip", "podtip", "visina", "materijal"}.issubset(fset)  # noqa: W503
            ):
                try:
                    self._apply_poles_field_aliases(layer)   # EN user view
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin._on_layers_added: {e}")
                layer.triggerRepaint()
                continue

            # 3.7) MANHOLES / OKNA (Point) – EN field aliases + EN layer name
            if gtype == QgsWkbTypes.GeometryType.PointGeometry and (
                lname_l.startswith("manholes")
                or lname_l.startswith("okna")  # noqa: W503
                or {"broj_okna", "tip_okna"}.issubset(fset)  # noqa: W503
            ):
                try:
                    self._apply_manhole_field_aliases(layer)    # EN user view
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin._on_layers_added: {e}")
                layer.triggerRepaint()
                continue

            # 4) GENERIC “Placing elements” (ODF/TB/OTB/TO/Patch panel/Optical slacks…)
            if (
                gtype in (QgsWkbTypes.GeometryType.PointGeometry, QgsWkbTypes.GeometryType.PolygonGeometry)
                and (  # noqa: W503
                    "proizvodjac" in fset
                    or "kapacitet" in fset  # noqa: W503
                    or "oznaka" in fset  # noqa: W503
                    or "address_id" in fset  # noqa: W503
                    or "naziv_objekta" in fset  # noqa: W503
                    or "adresa_ulica" in fset  # noqa: W503
                    or "stanje" in fset  # noqa: W503
                )
            ):
                # SR->EN field aliases (user view)
                _apply_element_aliases(layer)

                layer.triggerRepaint()
                continue

    def init_layer(self):
        """Create or return the Poles layer."""
        if self.layer_manager:
            try:
                self.layer = self.layer_manager.ensure_poles_layer()
                if self.layer:
                    self._apply_poles_field_aliases(self.layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.init_layer: {e}")

    def create_route(self):
        """Create a route from selected poles/manholes."""
        if self.route_manager:
            self.route_manager.create_route()
            self._record_cmd('create_route')

    def _record_cmd(self, name, **params):
        """Record a command for repeat-last-command (v1.2 Feature 3)."""
        if hasattr(self, 'command_manager') and self.command_manager:
            self.command_manager.record(name, **params)

    def activate_point_tool(self):
        if self.layer is None or sip.isdeleted(self.layer) or not self.layer.isValid():
            self.init_layer()
        self.point_tool = PointTool(self.iface.mapCanvas(), self.layer)
        self.point_tool.plugin = self  # v1.2: for undo_manager access
        self.iface.mapCanvas().setMapTool(self.point_tool)
        self._record_cmd('place_pole')

    def _cables_behind(self, layer, feats, errors):
        """``{(cable layer id, cable fid)}`` for the slack features given.

        Resolved through the pre-1.0 names. On an old project the pair is
        ``kabl_layer_id`` / ``kabl_fid``, so reading the modern name raised
        ``KeyError`` -- and the handler that caught it logged at debug, which
        at the default level writes nothing. Deleting a 30 m loop therefore
        left the cable still claiming 30 m of slack: the one number the user
        deleted the loop in order to change.

        From 1.8.0 a loop with a Cable FiberQ UUID names the cable that ID
        names (core/cable_links.py), whatever its pair says: after Save all or
        a re-added layer the pair can name another cable. One whose ID no cable
        holds, or more than one does, re-totals none, and says so. A loop with
        no Cable FiberQ UUID is read by its pair, as before.
        """
        from .core.cable_links import AMBIGUOUS, GONE, OK, link_fields, resolve_links
        from .utils.uuid_utils import is_blank

        layer_id_field, fid_field = fm.cable_link_fields(layer.fields().names())
        if not layer_id_field:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "'{layer}' has no cable reference columns, so no cable total was updated")
            errors.add(layer.name(), safe_format(self.tr(src), src, layer=layer.name()))
            return set()

        uuid_field = link_fields(layer).uuid
        found = set()
        by_uuid = {}
        for f in feats:
            raw_layer_id = f[layer_id_field]
            raw_fid = f[fid_field]
            if uuid_field and not is_blank(f[uuid_field]):
                by_uuid[f.id()] = (f[uuid_field], raw_layer_id, raw_fid)
                continue
            if not raw_layer_id or raw_fid is None or str(raw_fid).strip() in ("", "NULL"):
                continue  # an unlinked slack: there is no cable to re-total
            try:
                found.add((str(raw_layer_id), int(raw_fid)))
            except (TypeError, ValueError) as exc:
                errors.add(layer.name(), f"slack feature {f.id()}: {describe(exc)}")
        for fid, resolution in sorted(resolve_links(QgsProject.instance(), by_uuid, layer).items()):
            if resolution.status == OK:
                found.add((resolution.holder.layer_id, resolution.holder.fid))
                continue
            if resolution.status == GONE:
                src = QT_TRANSLATE_NOOP(
                    'FiberQPlugin',
                    "slack feature {fid}: no cable holds its Cable FiberQ UUID {uuid}, so no cable total was updated")
            elif resolution.status == AMBIGUOUS:
                src = QT_TRANSLATE_NOOP(
                    'FiberQPlugin',
                    "slack feature {fid}: its Cable FiberQ UUID {uuid} belongs to more than one cable, so no cable "
                    "total was updated")
            else:
                continue
            errors.add(layer.name(), safe_format(self.tr(src), src, fid=fid, uuid=str(by_uuid[fid][0]).strip()))
        return found

    @fiberq_retotals()
    def delete_selected(self):
        """Delete the selection from every layer that will allow it.

        Deleting a slack loop also changes the cable it belonged to, so the
        cables behind the deleted features are re-totalled afterwards, once
        each (inside :func:`~fiberq.core.link_sync.fiberq_retotals`). From
        1.8.0, a slack layer the user already had in edit mode is the
        exception where layers are edited and saved one by one: the deletion
        joins their session, and its cables are re-totalled when they save it
        (core/link_sync.py), so Discard leaves each total as the saved loops
        make it. In a transaction group the total is still written at once:
        the group's Discard takes the cable's total back with the loop.

        What it says is what happened (v1.6.0 QA, finding Q14). "Deleted N"
        counts only the deletions saved to the data source. Deletions that went
        into an edit session already open -- the user's own, or the one a
        refused placement left behind -- are counted apart and called not saved
        yet. A layer whose data source does not allow deleting is named, with
        that reason, instead of passed over, and "No selected features to
        delete." is said only when there was nothing to delete.
        """
        from qgis.core import QgsProject, QgsVectorLayer, QgsVectorDataProvider

        errors = OperationErrors(self.tr("Delete"), self.iface)
        obrisano = 0   # deletions saved to the data source
        pending = 0    # deletions left in a session the user already had open
        # set of cables affected by deleted slack
        affected_cables = set()   # (cable_layer_id, cable_fid)

        for lyr in QgsProject.instance().mapLayers().values():
            # THIS IS A CHECK THAT USES capabilities()
            if isinstance(lyr, QgsVectorLayer) and (
                lyr.isEditable()
                or lyr.dataProvider().capabilities() & QgsVectorDataProvider.Capability.DeleteFeatures  # noqa: W503
            ):
                selected_feats = list(lyr.selectedFeatures())

                # If deleting from the optical slack layer, remember which
                # cables it affected so their totals can be re-computed.
                #
                # U5: through canonical_layer_name, because this list left out
                # "Optical slacks" -- the PLURAL, which is the name the plugin
                # itself creates the layer with (layer_manager, slack_manager).
                # So on every project FiberQ has made since that rename,
                # deleting a slack loop updated no cable at all: the layer the
                # user was deleting from was not one this line recognised.
                #
                # A slack layer already in edit mode, while layers are edited
                # and saved one by one, is left to its save (the docstring).
                if canonical_layer_name(lyr.name()) == "Optical slack" and not (
                        lyr.isEditable() and plain_edit_mode(QgsProject.instance())):
                    affected_cables.update(self._cables_behind(lyr, selected_feats, errors))

                selected_ids = [f.id() for f in selected_feats]
                if selected_ids:
                    # R7. Every one of these three results used to be thrown
                    # away and `obrisano` counted the loop, not the deletions:
                    # measured with a BEFORE DELETE trigger, the dialog said
                    # "Deleted 2 selected features from all layers." with both
                    # rows still in the file.
                    was_editing = lyr.isEditable()
                    if not was_editing and not lyr.startEditing():
                        errors.add(lyr.name(), QCoreApplication.translate(
                            'FiberQPlugin', "this layer could not be opened for editing"))
                        lyr.removeSelection()
                        continue
                    buffered = 0
                    for fid in selected_ids:
                        if lyr.deleteFeature(fid):
                            buffered += 1
                        else:
                            errors.add(lyr.name(), QCoreApplication.translate(
                                'FiberQPlugin', "the layer refused to delete one of the features"))
                    # A layer the user already had open is theirs to save: the
                    # deletion joins their edit session instead of committing
                    # their other unsaved work for them. It is not saved, so it
                    # is not counted with the deletions that were: after a
                    # placement the file refused, that session holds the refused
                    # feature and the dialog said "Deleted 2" with the row still
                    # in the file.
                    if was_editing:
                        pending += buffered
                    elif check_commit(lyr, errors):
                        obrisano += buffered
                    lyr.triggerRepaint()
                lyr.removeSelection()
            elif isinstance(lyr, QgsVectorLayer) and lyr.selectedFeatureCount():
                # Passed over without a word, and the dialog then said there was
                # nothing to delete: measured live with a database login that
                # may only read. Its selection is left as it was.
                src = QT_TRANSLATE_NOOP(
                    'FiberQPlugin',
                    "its data source does not allow deleting features; on a database, the login needs the"
                    " right to delete from the table")
                errors.add(lyr.name(), self.tr(src))

        # AFTER deleting slack – recalculate slack for affected cables
        for cable_layer_id, cable_fid in sorted(affected_cables):
            self._recompute_slack_for_cable(cable_layer_id, cable_fid, errors)

        # One entry naming the first problem, before the count dialog, so the
        # user does not read "Deleted 1 selected features" and assume the cable
        # followed.
        errors.report()

        if not (obrisano or pending):
            # After a refusal the warning has said why; "nothing to delete"
            # would contradict it.
            if not errors.failed:
                QMessageBox.information(self.iface.mainWindow(), self.tr("Delete"),
                                        self.tr("No selected features to delete."))
            return
        lines = []
        if obrisano:
            src = QT_TRANSLATE_NOOP('FiberQPlugin', "Deleted {count} selected features from all layers.")
            lines.append(safe_format(self.tr(src), src, count=obrisano))
        if pending:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "{count} of the selected features were in layers that were already in edit mode, so their"
                " deletion is not saved yet. Use Layer > Save Layer Edits when you are ready.")
            lines.append(safe_format(self.tr(src), src, count=pending))
        QMessageBox.information(self.iface.mainWindow(), self.tr("Delete"), "\n".join(lines))

    def _stylize_cable_layer(self, cables_layer):
        """Apply cable layer style."""
        if self.cable_manager:
            try:
                self.cable_manager.stylize_cable_layer(cables_layer)
                return
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._stylize_cable_layer: {e}")
        if self.style_manager:
            try:
                self.style_manager.stylize_cable_layer(cables_layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._stylize_cable_layer: {e}")

    # === Grananje/offset preko branch_index ===

    def _ensure_branch_index_field(self, layer):
        """Ensure layer has branch_index field."""
        if self.cable_manager:
            try:
                self.cable_manager.ensure_branch_index_field(layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_branch_index_field: {e}")

    def _compute_branch_indices_for_layer(self, layer, tol_m=0.3):
        """Compute branch indices for cables with same endpoints."""
        if self.cable_manager:
            try:
                return self.cable_manager.compute_branch_indices_for_layer(layer, tol_m)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._compute_branch_indices_for_layer: {e}")
        return 0, 0

    def _apply_branch_offset_style(self, layer, offset_mm=2.0):
        """Apply data-defined offset based on branch_index."""
        if self.cable_manager:
            try:
                self.cable_manager.apply_branch_offset_style(layer, offset_mm)
                return
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._apply_branch_offset_style: {e}")
        if self.style_manager:
            try:
                self.style_manager.apply_branch_offset_style(layer, offset_mm)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._apply_branch_offset_style: {e}")

    def apply_cable_offset(self):
        """Handler for 'Branch cables (offset)' button."""
        if self.cable_manager:
            try:
                self.cable_manager.branch_cables_offset()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.apply_cable_offset: {e}")

    def toggle_hotkeys_overlay(self):
        from qgis.PyQt.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton
        from qgis.PyQt.QtCore import Qt
        try:
            if getattr(self, '_hotkeys_dlg', None) and self._hotkeys_dlg.isVisible():
                self._hotkeys_dlg.hide()
                return
            self._hotkeys_dlg = QDialog(self.iface.mainWindow(), Qt.WindowType.Tool)
            self._hotkeys_dlg.setWindowTitle(self.tr('Shortcuts'))
            self._hotkeys_dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self._hotkeys_dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
            lay = QVBoxLayout(self._hotkeys_dlg)
            lbl = QLabel(
                "<b>Shortcuts</b><br>"
                "Keyboard shortcuts are currently disabled in this version.<br>"
                "<br>"
                "Use the toolbar buttons for:<br>"
                "• BOM report<br>"
                "• Branch cables (offset)<br>"
                "• Publish (PostGIS)<br>"
                "• Fiber break<br>"
                "• Optical slack (interactive)"
            )
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lay.addWidget(lbl)
            btn = QPushButton("Close")
            btn.clicked.connect(self._hotkeys_dlg.hide)
            lay.addWidget(btn, alignment=Qt.AlignmentFlag.AlignRight)
            self._hotkeys_dlg.resize(300, 180)
            self._hotkeys_dlg.show()
        except Exception as e:
            logger.debug(f"Error in FiberQPlugin.toggle_hotkeys_overlay: {e}")

    def merge_all_routes(self):
        """Merge selected routes into one."""
        if self.route_manager:
            self.route_manager.merge_all_routes()
        # Minimal fallback - needs RouteManager

    def lay_cable_type(self, tip, podtip):
        """Set cable type and subtype, then lay cable.

        R8. The handler here used to be ``logger.debug``, which at the default
        log level writes nothing anywhere, so every way laying a cable could
        fail came out as nothing happening at all.
        """
        if self.cable_manager:
            try:
                self.cable_manager.lay_cable_type(tip, podtip)
                self._record_cmd('lay_cable', tip=tip, podtip=podtip)
            except Exception as exc:  # noqa: BLE001 - Qt slot boundary
                report_error(self.tr("Lay cable"), None, exc, self.iface)

    def lay_cable(self):
        """Lay a cable along a route between two selected elements."""
        if self.cable_manager:
            try:
                self.cable_manager.selected_cable_type = getattr(self, 'selected_cable_type', None)
                self.cable_manager.selected_cable_subtype = getattr(self, 'selected_cable_subtype', None)
                self.cable_manager.lay_cable(
                    color_codes_callback=self._list_color_codes,
                    path_callback=lambda tl, p1, p2, tol: self._build_path_across_network(tl, p1, p2, tol) or self._build_path_across_joined_trasa(tl, p1, p2, tol)
                )
            except Exception as exc:  # noqa: BLE001 - Qt slot boundary
                # R8. Measured on a shapefile Route layer: CableManager.lay_cable
                # raised TypeError out of asPolyline(), this swallowed it at
                # debug, and the user -- having filled in the whole cable picker
                # and clicked OK -- got no cable, no dialog, no message bar and
                # no log line. The multipart cause is fixed in cable_manager;
                # this is the handler that made it invisible.
                report_error(self.tr("Lay cable"), None, exc, self.iface)

    def import_route_from_file(self):
        """Import routes from external file."""
        if self.route_manager:
            self.route_manager.import_route_from_file()

    def change_route_type(self):
        """Change the type of selected routes."""
        if self.route_manager:
            self.route_manager.change_route_type()

    def import_points(self):
        filename, _ = QFileDialog.getOpenFileName(
            self.iface.mainWindow(),
            self.tr("Choose a file with points"),
            "",
            file_filters.with_any(self.tr("GIS files"), file_filters.GIS,
                                  self.tr("All files"))
        )
        if not filename:
            return

        imported_layer = QgsVectorLayer(filename, "Uvezi_tacke_tmp", "ogr")
        if not imported_layer.isValid():
            QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                self.tr("Unable to load or invalid file!"))
            return

        if imported_layer.geometryType() != QgsWkbTypes.GeometryType.PointGeometry:
            QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                self.tr("The selected file does not contain points!"))
            return
        # Find all existing point layers relevant to plugin:
        # Poles, Manholes + all elements from Placing elements (+ Joint Closures)
        node_layer_names = ['Poles', 'Poles', 'OKNA', 'Manholes']
        try:
            # Joint Closures / Nastavci
            try:
                nm = NASTAVAK_DEF.get("name", "Joint Closures")
                if nm and nm not in node_layer_names:
                    node_layer_names.append(nm)
            except Exception:
                if 'Nastavci' not in node_layer_names:
                    node_layer_names.append('Nastavci')
            # all elements from Placing elements (ELEMENT_DEFS)
            for d in ELEMENT_DEFS:
                nm = d.get("name")
                if nm and nm not in node_layer_names:
                    node_layer_names.append(nm)
        except (AttributeError, ImportError, KeyError, TypeError, ValueError) as exc:
            # The roster of layers the user may import into. A failure here
            # silently shortens the list offered, which reads as "that layer
            # does not exist" -- so it is said out loud.
            report_error(self.tr("Import points"), None, exc, self.iface)

        existing_layers = [
            lyr for lyr in QgsProject.instance().mapLayers().values()
            if isinstance(lyr, QgsVectorLayer)
            and lyr.geometryType() == QgsWkbTypes.GeometryType.PointGeometry  # noqa: W503
            and lyr.name() in node_layer_names  # noqa: W503
        ]
        layer_names = [lyr.name() for lyr in existing_layers]

        # Add option for creating new layer
        NEW_LAYER_OPTION_EN = "Create a new layer"
        NEW_LAYER_OPTION_SR = "Kreiraj novi sloj"  # for backward compatibility with old projects
        layer_names.append(NEW_LAYER_OPTION_EN)

        # Dialog for layer selection
        selected_layer_name, ok = QInputDialog.getItem(
            self.iface.mainWindow(),
            "Import points",
            "Select target layer for importing points:",
            layer_names,
            0, False
        )
        if not ok or not selected_layer_name:
            return

        # 1) If new layer option selected (Serbian or English)
        if selected_layer_name in (NEW_LAYER_OPTION_EN, NEW_LAYER_OPTION_SR):
            new_layer_name, ok2 = QInputDialog.getText(
                self.iface.mainWindow(),
                "New layer",
                "Enter the name of the new layer (e.g., Poles, Joint Closures, OTB):"
            )
            if not ok2:
                return
            new_layer_name = (new_layer_name or "").strip()
            if not new_layer_name:
                return

            # If user requests Poles - use standard Poles layer iz FiberQPlugin.init_layer
            if new_layer_name in ("Poles", "Poles"):
                try:
                    # init_layer creates or finds Poles layer with correct fields and style
                    self.init_layer()
                    layer = self.layer
                    if layer is None:
                        QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                            self.tr("Unable to create or find the Poles layer!"))
                        return
                except Exception:
                    QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                        self.tr("Unable to create or find the Poles layer!"))
                    return

            else:
                # Create new point layer for other types (Joint Closures, etc.)
                crs = self.iface.mapCanvas().mapSettings().destinationCrs().authid()
                layer = QgsVectorLayer(f"Point?crs={crs}", new_layer_name, "memory")
                # R6: all three branches added the same single 'naziv'
                # field, and all three discarded the result -- so a provider
                # that refused it left a layer with no attributes at all, and
                # the import then wrote points into it and reported success.
                if not layer.dataProvider().addAttributes(
                        [new_field("naziv", FieldType.String)]):
                    report_error(self.tr("Import points"), new_layer_name,
                                 QCoreApplication.translate(
                                     'FiberQPlugin',
                                     "the new layer would not take its 'naziv' field"),
                                 self.iface)
                    return

                layer.updateFields()
                QgsProject.instance().addMapLayer(layer, True)

                # jednostavan simbol – ovde ne diramo Poles stil
                symbol = QgsSymbol.defaultSymbol(layer.geometryType())
                symbol_layer = symbol.symbolLayer(0)
                if symbol_layer is not None:
                    symbol_layer.setSize(10)
                    symbol_layer.setSizeUnit(QgsUnitTypes.RenderUnit.RenderMetersInMapUnits)
                layer.renderer().setSymbol(symbol)
                layer.triggerRepaint()

        else:

            # Find layer by name
            layer = next((l for l in existing_layers if l.name() == selected_layer_name), None)  # noqa: E741
            if layer is None:
                QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                    self.tr("Unable to find the target layer!"))
                return

        # Extra protection: if target is Poles, ensure 'tip' field exists.
        # R6: this swallowed its failure at debug level and discarded both
        # write results, so a Poles layer that could not take the field was
        # imported into anyway -- every new pole silently without a type.
        if (canonical_layer_name(layer.name()) == "Poles"
                and "tip" not in layer.fields().names()):  # noqa: W503
            # was_editing: see fix_route_to_pole. rollBack() here would throw
            # away whatever the user had digitised into the Poles layer and not
            # yet saved, to tidy up after a field that could not be added.
            field_was_editing = layer.isEditable()
            with OperationErrors(self.tr("Import points"), self.iface) as field_errors:
                if not field_was_editing:
                    layer.startEditing()
                if not layer.dataProvider().addAttributes([new_field("tip", FieldType.String)]):
                    field_errors.add(layer.name(), QCoreApplication.translate(
                        'FiberQPlugin', "the layer would not take its 'tip' field"))
                    if not field_was_editing:
                        layer.rollBack()
                else:
                    layer.updateFields()
                    if not field_was_editing:
                        check_commit(layer, field_errors)

        # Transformacija koordinata ako je potrebno
        src_crs = imported_layer.crs()
        dst_crs = layer.crs()
        transform = QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance())

        with OperationErrors(self.tr("Import points"), self.iface) as errors:
            broj_dodatih, skipped = self._add_imported_points(
                imported_layer, layer, src_crs, dst_crs, transform, errors)
        layer.triggerRepaint()

        if skipped:
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "{count} point(s) in the file could not be placed and were skipped.")
            self.iface.messageBar().pushInfo(
                self.tr("Import points"),
                safe_format(self.tr(src), src, count=skipped))

        if not errors.failed:
            QMessageBox.information(self.iface.mainWindow(), "FiberQ",
                                    self.tr("Imported {count} points into layer '{layer}'!").format(count=broj_dodatih, layer=layer.name()))

    def _add_imported_points(self, imported_layer, layer, src_crs, dst_crs,
                             transform, errors):
        """Copy every point in ``imported_layer`` into ``layer``.

        Returns ``(added, skipped)``.

        R6. The loop this replaces reprojected in place with
        ``geom.transform(transform)`` and ignored the answer. A reprojection
        that cannot work does NOT raise -- measured on 3.44.15 and 4.0.3, it
        returns ``Success`` and leaves ``inf inf`` behind -- so an
        out-of-domain coordinate was written into the layer as an infinite
        point, and ``addFeature`` and ``commitChanges`` both discarded their
        result on top of that. The import announced how many points it had
        added without knowing whether any of them had arrived.

        Scoped in an **edit command**, and committed only if this call opened
        the editing session: a user who already had unsaved edits keeps them,
        and the import joins their undo stack rather than committing their
        buffer for them.
        """
        was_editing = layer.isEditable()
        if not was_editing:
            layer.startEditing()
        layer.beginEditCommand(self.tr("Import points"))

        added = 0
        skipped = 0
        set_tip = (canonical_layer_name(layer.name()) == "Poles"
                   and "tip" in layer.fields().names())  # noqa: W503
        try:
            for feat in imported_layer.getFeatures():
                geom = feat.geometry()
                if geom is None or geom.isNull() or geom.isEmpty():
                    skipped += 1
                    continue
                if src_crs != dst_crs:
                    geom = transformed(geom, transform)
                    if geom is None:
                        skipped += 1
                        continue
                if geom.type() != QgsWkbTypes.GeometryType.PointGeometry:
                    skipped += 1  # a line or polygon in a point import
                    continue
                for point in (geom.asMultiPoint() if geom.isMultipart() else [geom.asPoint()]):
                    if point is None:
                        skipped += 1
                        continue
                    if self._add_one_point(layer, point, set_tip, errors):
                        added += 1
                    else:
                        skipped += 1
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            errors.add(None, exc)
            layer.destroyEditCommand()
            if not was_editing:
                layer.rollBack()
            return 0, skipped

        layer.endEditCommand()
        if not was_editing and not check_commit(layer, errors):
            return 0, skipped
        return added, skipped

    def _add_one_point(self, layer, point, set_tip, errors) -> bool:
        """One imported point. True when it reached the layer."""
        new_feat = QgsFeature(layer.fields())
        new_feat.setGeometry(QgsGeometry.fromPointXY(point))
        if set_tip:
            new_feat["tip"] = "POLE"
        # U16: imported points carried no fiberq_uuid, so WP2's B4 rule
        # reported every one of them as missing its identity until the project
        # was closed and reopened -- the uuid migration runs on project load,
        # which is why it looked like it fixed itself.
        try:
            from .utils.uuid_utils import set_feature_uuid
            set_feature_uuid(new_feat)
        except (AttributeError, ImportError, KeyError, RuntimeError, TypeError, ValueError) as exc:
            errors.add(None, f"could not give an imported point an identity: {describe(exc)}")
        if not layer.addFeature(new_feat):
            errors.add(layer.name(), QCoreApplication.translate(
                'FiberQPlugin', "a point was rejected by the layer"))
            return False
        # Into the user's open session it waits for their save, carrying its
        # FiberQ ID (utils/uuid_utils.py).
        bind_carriers(layer, [new_feat])
        return True

    def export_all_features(self):
        """Export all features of the active layer. Delegates to ExportManager.

        WP4 4.2 item R3. A failure used to be swallowed at debug level -- which
        writes nothing, anywhere -- and then the whole export was re-run through
        _export_active_layer, a 198-line near-identical second copy. Measured on
        3.22, 3.44 and 4.0 through this entry point: the user was asked for a
        format and a filename a SECOND time; the one success message described
        only the second write, so the file the manager had already written sat
        on disk unmentioned; cancelling the second dialog said nothing at all
        although that first file was complete; and when the cause was shared the
        copy hit the same wall and the exception escaped the slot anyway.

        The two writers produced structurally identical GeoPackages and
        byte-identical KML, so the retry never could have rescued the first
        attempt. All it did was cost the user the knowledge that the export had
        failed, plus a stray file and two extra dialogs. The copy is deleted.
        """
        if self.export_manager:
            try:
                self.export_manager.export_all_features()
            except Exception as exc:  # noqa: BLE001 - Qt slot boundary
                report_error(self.tr("Export"), None, exc, self.iface)

    def export_selected_features(self):
        """Export only selected features of the active layer.

        See :meth:`export_all_features` for what R3 changed and why the second
        copy of the export is gone.
        """
        if self.export_manager:
            try:
                self.export_manager.export_selected_features()
            except Exception as exc:  # noqa: BLE001 - Qt slot boundary
                report_error(self.tr("Export"), None, exc, self.iface)

    def _route_layer(self):
        """The project's Route layer, under any of its names, or None.

        U15: the lookup this replaces was `lyr.name() in ('Route', 'Route')`,
        so a project whose layer is called Trasa had no Route layer as far as
        Correct was concerned, and the correction stopped with "Route layer
        'Route' not found!".
        """
        for lyr in QgsProject.instance().mapLayers().values():
            if not isinstance(lyr, QgsVectorLayer) or not lyr.isValid():
                continue
            if lyr.geometryType() != QgsWkbTypes.GeometryType.LineGeometry:
                continue
            if canonical_layer_name(lyr.name()) == "Route":
                return lyr
        return None

    def check_consistency(self):
        self.popravljive_greske = []
        # U15: this read
        #     route_layer = layers.get("Route") or layers.get("Route")
        #     poles_layer = layers.get("Poles") or layers.get("Poles")
        # -- the SAME key twice, under a comment promising "support both
        # Serbian and English names". Someone English-ified both halves of each
        # pair, so the Serbian fallback it was written for was gone: on a
        # project whose layers are called Trasa and Stubovi, route_layer came
        # back None, the whole check was skipped, and Route correction
        # announced "No errors found!". canonical_layer_name knows every
        # spelling, and is the same resolver Delete selected uses.
        #
        # Q21: and the lookup that replaced it still took the FIRST layer of
        # each name, of any geometry. A project holding both Poles and a
        # pre-1.0 Stubovi had the second one's poles ignored, and a polygon
        # layer called Manholes stopped the check with "TypeError: Polygon
        # geometry cannot be converted to a point". The Route layer is now the
        # one Correct edits (_route_layer: the first LINE layer of that name),
        # so the check and Correct always look at the same routes; and what a
        # route may end on is every point layer of the fifteen FiberQ itself
        # ends routes and cables on -- Poles, Manholes, Joint Closures and the
        # twelve element layers -- not Poles and Manholes alone. Why those
        # fifteen is in core/route_ends.py.
        route_layer = self._route_layer()
        node_layers = route_ends.node_layers(QgsProject.instance())
        has_poles_or_manholes = any(
            canonical_layer_name(lyr.name()) in ("Poles", "Manholes") for lyr in node_layers)

        # U15: and it said "No errors found!" when it had checked nothing at
        # all, which is the one answer a consistency check must never give.
        if route_layer is None:
            QMessageBox.information(
                self.iface.mainWindow(), self.tr("Route correction"),
                self.tr("This project has no Route layer, so nothing was checked."))
            return
        if not has_poles_or_manholes:
            QMessageBox.information(
                self.iface.mainWindow(), self.tr("Route correction"),
                self.tr("This project has no Poles or Manholes layer, so route "
                        "ends could not be checked."))
            return

        # Counted outside the block below, because it is read outside it. That
        # was load-bearing when R10 wrote it: a project with no Route layer, or
        # none of Poles and Manholes, skipped the whole body, and assigning this
        # only inside raised UnboundLocalError on exactly those projects.
        #
        # U15's early returns above now answer both of those projects before
        # this line is reached, so the guard below can no longer be false and
        # this assignment is belt and braces -- kept because it costs nothing,
        # and because it is what keeps the read at the end of this function safe
        # if either early return is ever relaxed to warn-and-continue. It is NOT
        # pinned by a test any more and cannot be: no reachable project makes
        # the guard false. The two tests that claimed to pin it passed with the
        # regression reinstated (proved by mutation) and duplicated the pair
        # that checks the messages, so they were deleted rather than left to
        # look like protection.
        without_geometry = 0

        if route_layer and node_layers:
            # R10: a feature with no geometry answers asPoint() with
            # "ValueError: Null geometry cannot be converted to a point."
            # (measured on both stacks), and QGIS creates one whenever a row is
            # added without digitising. One such pole used to end the whole
            # check, so the user got a traceback instead of their route errors.
            #
            # WP4 PF-3: indexed, because every route end below used to be
            # measured against every one of these points -- 5.1 million
            # distances at size S, growing with the square of the project. The
            # test itself is unchanged and still decides; the index only hands
            # it the points inside a 1 cm box, which are all it could accept.
            #
            # Q21: the same test, over the fifteen layers' points, which on
            # the S city are 4,880 where Poles and Manholes were 2,660. They
            # are filed in a grid of 2 cm cells rather than a ScanOrderIndex,
            # which took 52 ms to fill with them where the grid takes 2.4
            # (route_ends._PointGrid says why that is enough). node_index
            # skips and counts a feature with no position, as R10 did here.
            nodes, without_geometry = route_ends.node_index(node_layers)
            routes = list(route_layer.getFeatures())
            # Q21: the other routes, by bounding box, built when the first end
            # that is on no point is met. A project whose route ends all sit on
            # points never builds it.
            other_routes = None

            for feat in routes:
                # R10: and asPolyline() RAISES on a multipart route rather than
                # answering an empty list, so `if not poly: continue` never
                # saw one. line_endpoint goes through line_vertices, which
                # tests the multipart case first.
                #
                # A route's ends are its FIRST vertex and its LAST one, across
                # every part. Reading them off the first part alone reported a
                # 2-part route's real end as unattached (it looked at where
                # part 1 stops, which is the near side of the gap) and then
                # offered to drag that mid-route vertex onto a pole. It also
                # has to agree with fix_route_to_pole below, or correcting an
                # end would not clear the error that asked for it.
                start, _ = line_endpoint(feat.geometry())
                end, _ = line_endpoint(feat.geometry(), last=True)
                if start is None:
                    continue

                # Being in pieces is a defect in its own right, and reading
                # only the outer two ends cannot see it. Part order is storage
                # order -- whatever a merge, a shapefile or the provider
                # produced, invisible to the user and not the direction of
                # travel. So a route stored as ((10 0, 20 0),(0 0, 10 0)) has
                # the junction at BOTH outer positions: without this, two bare
                # ends at (0 0) and (20 0) would be answered with "No errors
                # found!" -- measured. There is deliberately no 'popravka':
                # dragging the end of a gap onto a pole makes the geometry
                # worse, and what such a route needs is merging, not moving.
                pieces = line_part_count(feat.geometry())
                if pieces > 1:
                    #: Route correction finding. {route} is the route's name and
                    #: ID, e.g. 'Route 7' (ID 15), or just (ID 15) when it has no
                    #: name; {pieces} is a number, 2 or more.
                    src = QT_TRANSLATE_NOOP(
                        'FiberQPlugin',
                        "Route {route} is in {pieces} separate pieces. Only its two outer ends were checked.")
                    self.popravljive_greske.append({
                        'msg': safe_format(self.tr(src), src, route=route_ends.route_label(feat), pieces=pieces),
                        'feat': feat,
                        'layer': route_layer,
                    })

                for must_start, point in ((True, start), (False, end)):
                    # Q21: an end is connected, and so not reported, when it
                    # is within 1 cm of a point on one of the fifteen layers,
                    # or of any vertex of another route: a junction, which Lay
                    # cable routes through. Before, only Poles and Manholes
                    # counted, so every drop ending at an OTB or a TO, every
                    # branch drawn from another route and both halves of a
                    # split route were "NOT on a pole" -- all 86 findings on
                    # the benchmark's XS city, and 598 of S's 602 -- and
                    # Correct then pulled them off what they were connected to.
                    if route_ends.on_a_node(point, nodes):
                        continue
                    if other_routes is None:
                        other_routes = route_ends.route_index(routes)
                    how, other = route_ends.touching_route(
                        point, feat.id(), other_routes.candidates(box_around(point, route_ends.ON)))
                    if how == 'vertex':
                        continue
                    route = route_ends.route_label(feat)
                    # 'where' is the end itself, for Select on map.
                    finding = {'feat': feat, 'layer': route_layer, 'where': point}
                    if how == 'segment':
                        # Q21: on another route, but between two of its
                        # vertices, which Lay cable cannot cross. Reported, and
                        # deliberately no 'popravka': the cure is a vertex on
                        # the other route at that point, and moving this end
                        # anywhere would only disconnect it.
                        if must_start:
                            #: Route correction finding. {route} and {other} are a
                            #: route's name and ID, e.g. 'Route 7' (ID 15), or just
                            #: (ID 15). A vertex is a corner point of a line.
                            src = QT_TRANSLATE_NOOP(
                                'FiberQPlugin',
                                "Start of route {route} touches route {other} between two of its vertices, "
                                "so the two are not connected. Add a vertex to route {other} at that point.")
                        else:
                            #: Route correction finding. {route} and {other} are a
                            #: route's name and ID, e.g. 'Route 7' (ID 15), or just
                            #: (ID 15). A vertex is a corner point of a line.
                            src = QT_TRANSLATE_NOOP(
                                'FiberQPlugin',
                                "End of route {route} touches route {other} between two of its vertices, "
                                "so the two are not connected. Add a vertex to route {other} at that point.")
                        finding['msg'] = safe_format(self.tr(src), src, route=route,
                                                     other=route_ends.route_label(other))
                    else:
                        if must_start:
                            #: Route correction finding. {route} is the route's name
                            #: and ID, e.g. 'Route 7' (ID 15), or just (ID 15).
                            #: "Element" = any FiberQ network element: ODF, OTB, TO...
                            src = QT_TRANSLATE_NOOP(
                                'FiberQPlugin',
                                "Start of route {route} is not connected to a pole, manhole, joint closure, "
                                "element or another route.")
                        else:
                            #: Route correction finding. {route} is the route's name
                            #: and ID, e.g. 'Route 7' (ID 15), or just (ID 15).
                            #: "Element" = any FiberQ network element: ODF, OTB, TO...
                            src = QT_TRANSLATE_NOOP(
                                'FiberQPlugin',
                                "End of route {route} is not connected to a pole, manhole, joint closure, "
                                "element or another route.")
                        finding['msg'] = safe_format(self.tr(src), src, route=route)
                        # U15: by ID, not by this feature object. The
                        # object holds the geometry as it was when the check
                        # ran, so correcting the start and then the end wrote
                        # the stale geometry back and REVERTED the start --
                        # measured: ends (1, 99) -> (0, 99) -> (1, 100).
                        finding['popravka'] = (lambda fid=feat.id(), first=must_start:
                                               self.fix_route_to_pole(fid, must_start=first))
                    self.popravljive_greske.append(finding)

        if without_geometry:
            #: Route correction, message bar. {count} is a number. "Element" =
            #: any FiberQ network element: ODF, OTB, TO...
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Poles, manholes, joint closures or elements with no position yet were left out of the check: "
                "{count}")
            self.iface.messageBar().pushWarning(
                self.tr("Route correction"),
                safe_format(self.tr(src), src, count=without_geometry))

        if not self.popravljive_greske:
            #: Dialog title for the results of the route-consistency check
            #: (e.g. route lines whose ends meet no pole, manhole, element or
            #: other route). "Route" = the
            #: physical cable route/trench on the map, not a road and not a network
            #: route. "Correction" is a NOUN: the fixing-up of those defects.
            QMessageBox.information(self.iface.mainWindow(), self.tr("Route correction"),
                                    self.tr("No errors found!"))
        else:
            dlg = CorrectionDialog(self.popravljive_greske, self.iface.mainWindow(),
                                   show=self._show_route_finding)
            dlg.exec()

        # Automatska korekcija

    def fix_route_to_pole(self, route_feature, must_start=True):
        """Move one end of a route onto the nearest pole, manhole, joint closure or element.

        Answers True when the end was moved, and the dialog then greys out the
        Correct button that asked for it.

        Args:
            route_feature: The route's feature **id**, or the feature itself.
                An id is what the check now passes: a captured feature carries
                the geometry as it was when the check ran, so correcting the
                start and then the end wrote the stale shape back and undid the
                first correction. Measured: ends at x = (1, 99) became (0, 99)
                and then (1, 100). A feature is still accepted, because that is
                what the tests and any external caller hand over.
            must_start: Correct the first vertex rather than the last.

        Q21: it moves an end only while that end is still loose -- on no pole,
        manhole, joint closure, element or other route, by the check's own test
        -- only onto the nearest of those points within ``route_ends.MAX_MOVE_M``
        (5 m) on the ground, and never away from a cable or duct with a vertex
        there. Anything else leaves the route as it is and says why in the
        message bar. v1.5.0 and the 1.6.0 test build dragged every flagged end
        onto the nearest pole or manhole at any distance and saved it: on the
        maintainer's project, 20.66 m onto pole 4, off the route and the
        transition pipe the end met.
        """
        # R10: isinstance FIRST. mapLayers() is keyed by layer id, which
        # starts with the layer name, so iteration is roughly name order -- and
        # a raster basemap called anything before "Poles" was reached first.
        # QgsRasterLayer has no geometryType(), so Correct died with
        # "AttributeError: 'QgsRasterLayer' object has no attribute
        # 'geometryType'" (measured on both stacks) on any project with a
        # basemap, which is most of them.
        #
        # U15: and it looked only at a layer literally named 'Poles'
        # (`lyr.name() in ('Poles', 'Poles')` -- the same name twice again),
        # while the CHECK counts manholes as a valid route end. So an end
        # sitting correctly on a manhole was reported as an error and then
        # "corrected" by dragging it to a distant pole, or not corrected at all
        # when the project has no Poles layer. Both layers are candidates here
        # now, resolved the same canonical way as the check.
        #
        # Q21: and so are the other thirteen layers the check now counts as a
        # place a route may end, through the one list both share
        # (route_ends.node_layers, which makes the same isinstance and
        # geometry-type tests first).
        project = QgsProject.instance()
        candidates = route_ends.node_layers(project)

        if not candidates:
            QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                self.tr("Layer 'Poles' not found!"))
            return False

        route_layer = self._route_layer()
        if route_layer is None:
            QMessageBox.warning(self.iface.mainWindow(), "FiberQ",
                                self.tr("Route layer 'Route' not found!"))
            return False

        # U15: re-read the feature, so the geometry is whatever it is NOW.
        feature_id = route_feature if isinstance(route_feature, int) else route_feature.id()
        fresh = next(iter(route_layer.getFeatures(QgsFeatureRequest(int(feature_id)))), None)
        if fresh is None:
            return False

        # R10: multipart again -- asPolyline() raises rather than answering
        # empty, so this guard never ran on the geometry it was written for.
        #
        # The end being corrected is identified by its GLOBAL vertex index, and
        # the geometry is edited through moveVertex below rather than rebuilt.
        # The first cut of this fix read the first part's vertices and wrote
        # back QgsGeometry.fromPolylineXY(poly), which is single-part: on a
        # 2-part route that DESTROYED part 2 and still reported "Route has been
        # automatically attached to a pole." Measured on 3.44.15 -- a 2-part,
        # 20 m route came back as 1 part, 11 m, and on a GeoPackage layer the
        # loss commits to disk, because OGR accepts a LineString into a
        # MultiLineString column and answers SUCCESS.
        route_point, idx = line_endpoint(fresh.geometry(), last=not must_start)
        if route_point is None:
            return False

        title = self.tr("Route correction")
        bar = self.iface.messageBar()
        route = route_ends.route_label(fresh)

        # Q21: the check's own test, on the route as it is now. An end that is
        # already on a point of the fifteen layers, or on another route -- at a
        # vertex or between two -- is never moved: the data may have changed
        # since the check, and pulling such an end away is what disconnected
        # routes from what they met. v1.5.0's "min_dist > 1e-2" asked the same
        # of Poles and Manholes alone.
        if (route_ends.meets_a_node(route_point, candidates)
                or route_ends.touching_route(  # noqa: W503
                    route_point, fresh.id(), route_ends.routes_near(route_layer, route_point))[0] is not None):
            #: Route correction, message bar. {route} is the route's name and
            #: ID, e.g. 'Route 7' (ID 15), or just (ID 15).
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Route {route} was not changed: that end already meets a pole, manhole, joint closure, "
                "element or another route.")
            bar.pushWarning(title, safe_format(self.tr(src), src, route=route))
            return False

        # Q21: the nearest point of the fifteen layers within MAX_MOVE_M on the
        # ground, measured the way stored lengths are. There was no limit:
        # v1.5.0 and the test build moved an end 5.1 m, 30 m, 2 km, and 0.02
        # degrees (1.6 km) in EPSG:4326 as readily as 0.5 m.
        target = route_ends.nearest_node(route_point, route_layer.crs(), candidates)
        if target is None:
            #: Route correction, message bar. {route} is the route's name and
            #: ID, e.g. 'Route 7' (ID 15), or just (ID 15); {limit} is a
            #: number of metres. "Element" = any FiberQ network element.
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Route {route} was not changed: no pole, manhole, joint closure or element is within "
                "{limit} m of that end. If it belongs to one further away, move the end by hand.")
            bar.pushWarning(title, safe_format(self.tr(src), src, route=route,
                                               limit=f"{route_ends.MAX_MOVE_M:g}"))
            return False
        node_layer, node_fid, nearest_stub, metres = target
        node_name = route_ends.feature_label(node_layer, node_layer.getFeature(node_fid))

        # On a copy, and in place: moveVertex keeps the part structure and
        # the wkbType, so a multipart route keeps every part and a
        # MultiLineString layer still gets a geometry it can store.
        # It answers False for an index it does not hold rather than
        # raising, and leaves the geometry alone (measured on both stacks),
        # so the result is checked.
        new_geom = QgsGeometry(fresh.geometry())
        if not new_geom.moveVertex(nearest_stub.x(), nearest_stub.y(), idx):
            with OperationErrors(title, self.iface) as errors:
                errors.add(route_layer.name(), QCoreApplication.translate(
                    'FiberQPlugin', "the end of this route could not be moved"))
            return False

        # f011: and refuse to flatten the route onto itself. There was no
        # maximum snap distance here before Q21, so the "nearest pole" could be
        # the pole this route's OTHER end already sits on -- which is the
        # ordinary shape of an FTTH drop, one pole and one house. Measured on
        # 3.22.16, 3.44.15 and 4.0.3: a 1 km route with poles at (0 0) and
        # (5000 0) came back as LineString (0 0, 0 0), length 0, announced
        # as "Route has been automatically attached to a pole." The 5 m limit
        # makes that rarer, not impossible: a drop shorter than 5 m still meets
        # its own pole.
        #
        # The test is the moved end's own NEIGHBOUR vertex, because that is
        # what the defect actually is: a segment becomes zero-length when
        # its two ends meet. The tempting version -- "refuse the pole the
        # route's OTHER end is already on" -- was measured against this and
        # misses two real cases:
        #
        #   route (0 0, 50 0, 100 0), pole on the bend at (50 0): the far
        #       end is 50 m away, so it allows the last segment to collapse
        #   a 2-part route with the pole where part 2 starts: the far end is
        #       in part 1 and cannot see part 2 collapsing. 20 m became
        #       10 m, reported as a success.
        #
        # Both are covered by tests that fail against that version. A closed
        # loop is unaffected either way -- its ends share a position, but a
        # pole close enough to matter is also within the min_dist guard
        # above (the "already meets" guard since Q21) -- so rings are not the
        # reason, though it is pinned too.
        #
        # adjacentVertices() answers -1 on the outer side of an end AND
        # across a part boundary, and indexes the stored coordinates, the
        # same basis as line_endpoint -- so curves and multiparts both
        # work. Moving a vertex does not change adjacency, so reading it
        # from the already-moved copy is the same answer.
        before_idx, after_idx = new_geom.adjacentVertices(idx)
        neighbour_idx = after_idx if must_start else before_idx
        if neighbour_idx >= 0 and QgsPointXY(new_geom.vertexAt(neighbour_idx)).distance(nearest_stub) < route_ends.ON:
            #: Route correction, message bar. {route} is the route's name and
            #: ID, e.g. 'Route 7' (ID 15); {target} names a point on the map
            #: the same way, e.g. Manholes '12312' (ID 4).
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Route {route} was not changed: the nearest pole, manhole, joint closure or element, {target}, "
                "is where the route's next vertex already is, so attaching the end to it would collapse the "
                "route.")
            bar.pushWarning(title, safe_format(self.tr(src), src, route=route, target=node_name))
            return False

        # Q21: nor away from a cable or duct. Neither keeps a link to its
        # route -- a laid cable stores its from/to names and a copy of the
        # route's points -- so the route would move and they would stay where
        # the end was. Moving them as well is a cross-layer edit, with their
        # lengths, the slack totals and undo; until FiberQ does that, Correct
        # refuses, which is the safe way round.
        lines = route_ends.lines_at(route_point, project)
        if lines:
            #: Route correction, message bar. {route} is the route's name and
            #: ID, e.g. 'Route 7' (ID 15); {lines} is a list of cables and
            #: ducts named the same way, e.g. Aerial cables 'K1' (ID 3).
            src = QT_TRANSLATE_NOOP(
                'FiberQPlugin',
                "Route {route} was not changed, because these would be left behind at that end: {lines}. "
                "Move them together by hand.")
            bar.pushWarning(title, safe_format(self.tr(src), src, route=route, lines=", ".join(lines)))
            return False

        # R10: both results used to be discarded, so a Correct that the
        # provider refused still announced "Route has been automatically
        # attached to a pole." -- and the user went looking for a route
        # that had not moved.
        #
        # was_editing, because this must not touch an edit session it did
        # not open. The first cut of the R10 fix called startEditing() and
        # rollBack() unconditionally, and both ends of that were wrong:
        # running Correct while the user had unsaved routes digitised
        # SAVED them and closed the session on the way out, and a refused
        # write rolled the whole buffer back and DESTROYED them, saying
        # only "the route would not take its new shape" (both measured on
        # 3.44.15 against a GeoPackage). utils/errors.py states the policy
        # this file imports from it: a failed write is never tidied up by
        # throwing the user's work away. Same guard as
        # route_manager._add_imported_routes.
        moved = False
        was_editing = route_layer.isEditable()
        with OperationErrors(title, self.iface) as errors:
            if not was_editing:
                route_layer.startEditing()
            if not route_layer.changeGeometry(int(feature_id), new_geom):
                errors.add(route_layer.name(), QCoreApplication.translate(
                    'FiberQPlugin', "the route would not take its new shape"))
                if not was_editing:
                    route_layer.rollBack()
            elif was_editing or check_commit(route_layer, errors):
                # Left uncommitted on purpose when the user was already
                # editing: the correction joins their edit session and they
                # save it with the rest of their work.
                route_layer.triggerRepaint()
                moved = True
                # Q21: what it was attached to, and how far it moved, which
                # "Route has been automatically attached to a pole." never said.
                #: Route correction, after a move. {route} is the route's name
                #: and ID, e.g. 'Route 7' (ID 15); {target} names a point the
                #: same way, e.g. Manholes '12312' (ID 4); {distance} is a
                #: number of metres, e.g. 2.1.
                src = QT_TRANSLATE_NOOP('FiberQPlugin', "Route {route} was attached to {target}, {distance} m away.")
                QMessageBox.information(
                    self.iface.mainWindow(),
                    "FiberQ",
                    safe_format(self.tr(src), src, route=route, target=node_name, distance=f"{metres:.1f}")
                )
        return moved

    def _show_route_finding(self, finding):
        """Select on map: select the route, and centre the map on the end the finding is about.

        Q21. The dialog's own handler received Qt's ``checked`` flag as the
        feature id, so it selected feature 0, and it looked for ``iface`` on
        the main window, which has none, so it never moved the map -- since
        v1.1, measured on 3.22.16, 3.40.15 and 4.2.3. A route's whole extent
        says little about which end is loose -- route 15 on the maintainer's
        project is 582 m long and 238 m across -- so the map is centred on the
        end itself, with the red cross Validate's "go to issue" drops. A finding
        about a route in pieces is about all of it, so that one zooms to the
        route.
        """
        layer, feat = finding.get('layer'), finding.get('feat')
        if layer is None or feat is None:
            return
        # Clear selection on all layers, as the dialog always did.
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer):
                lyr.removeSelection()
        layer.selectByIds([feat.id()])
        where = finding.get('where')
        if where is None:
            self.iface.mapCanvas().zoomToSelected(layer)
            return
        self._zoom_to_issue(SimpleNamespace(where=(where.x(), where.y()), layer_id=layer.id()))

    # === DRAWINGS / ATTACHMENTS (DWG/DXF) ===
    def _drawing_key(self, layer, fid):
        """Get drawing storage key."""
        # Phase 3.5: Delegate to DrawingManager
        if self.drawing_manager:
            return self.drawing_manager.drawing_key(layer, fid)
        return f"drawing_map/{layer.id()}/{int(fid)}"

    def _drawing_layers_key(self, layer, fid):
        """Get drawing layers storage key."""
        # Phase 3.5: Delegate to DrawingManager
        if self.drawing_manager:
            return self.drawing_manager.drawing_layers_key(layer, fid)
        return f"drawing_layers/{layer.id()}/{int(fid)}"

    def _drawing_layers_get(self, layer, fid):
        """Get drawing layer IDs."""
        # Phase 3.5: Delegate to DrawingManager
        if self.drawing_manager:
            try:
                return self.drawing_manager.drawing_layers_get(layer, fid)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._drawing_layers_get: {e}")
        stored = feature_links.link_get(
            feature_links.DRAWING_LAYERS, layer.id(), fid, default=[])
        if isinstance(stored, str):
            stored = stored.split(",")
        return [str(x) for x in stored if x]

    def _drawing_layers_set(self, layer, fid, layer_ids):
        """Set drawing layer IDs."""
        # Phase 3.5: Delegate to DrawingManager
        if self.drawing_manager:
            try:
                self.drawing_manager.drawing_layers_set(layer, fid, layer_ids)
                return
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._drawing_layers_set: {e}")
        feature_links.link_set(
            feature_links.DRAWING_LAYERS, layer.id(), fid,
            [str(x) for x in (layer_ids or [])])

    def _drawing_get(self, layer, fid):
        """Get drawing path."""
        # Phase 3.5: Delegate to DrawingManager
        if self.drawing_manager:
            try:
                return self.drawing_manager.drawing_get(layer, fid)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._drawing_get: {e}")
        return feature_links.link_get(feature_links.DRAWINGS, layer.id(), fid)

    def _drawing_set(self, layer, fid, path):
        """Set drawing path."""
        # Phase 3.5: Delegate to DrawingManager
        if self.drawing_manager:
            try:
                self.drawing_manager.drawing_set(layer, fid, path)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._drawing_set: {e}")

    def _ensure_drawings_group(self, subgroup_name):
        """Create or return a drawings subgroup."""
        if self.drawing_manager:
            try:
                return self.drawing_manager.ensure_drawings_group(subgroup_name)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_drawings_group: {e}")
        return None

    def _guess_category_for_layer(self, layer):
        """Guess the drawing category for a layer."""
        if self.drawing_manager:
            try:
                return self.drawing_manager.guess_category_for_layer(layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._guess_category_for_layer: {e}")
        return "Other"

    def _is_drawing_loaded(self, path: str) -> bool:
        """Check if a drawing is already loaded."""
        if self.drawing_manager:
            try:
                return self.drawing_manager.is_drawing_loaded(path)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._is_drawing_loaded: {e}")
        return False

    def _open_drawing_path(self, path):
        """Open a drawing file."""
        if self.drawing_manager:
            try:
                self.drawing_manager.open_drawing_path(path)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._open_drawing_path: {e}")

    def _try_add_dwg_to_group(self, path, subgroup):
        """Try to add DWG/DXF to a group."""
        if self.drawing_manager:
            try:
                return self.drawing_manager.try_add_dwg_to_group(path, subgroup)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._try_add_dwg_to_group: {e}")
        return []

    def ui_add_drawing(self):
        """UI handler for adding a drawing."""
        if self.drawing_manager:
            try:
                self.drawing_manager.add_drawing()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.ui_add_drawing: {e}")

    def ui_open_drawing_click(self):
        """UI handler for opening a drawing by click."""
        try:
            self._open_tool
        except AttributeError:
            self._open_tool = OpenDrawingMapTool(self)
        self.iface.mapCanvas().setMapTool(self._open_tool)
        self.iface.messageBar().pushInfo("Drawing", "Click on a feature to open its drawing (ESC or right click to exit).")

    def ui_clear_drawing(self):
        """UI handler for clearing/unlinking a drawing from selected features.

        Issue #7: Added missing unlink drawing functionality.
        """
        try:
            from qgis.PyQt.QtWidgets import QMessageBox
        except Exception as e:
            logger.error(f"Could not import Qt widgets: {e}")
            return

        layer = self.iface.activeLayer()
        if not layer or layer.selectedFeatureCount() == 0:
            QMessageBox.information(
                self.iface.mainWindow(),
                'FiberQ',
                self.tr('Select one or more elements and try again.')
            )
            return

        feats = layer.selectedFeatures()
        count = 0
        for f in feats:
            if self.drawing_manager:
                try:
                    self.drawing_manager.clear_drawing(layer, f.id())
                    count += 1
                except Exception as e:
                    logger.debug(f"Error in FiberQPlugin.ui_clear_drawing: {e}")

        QMessageBox.information(
            self.iface.mainWindow(),
            'FiberQ',
            #: Confirmation after detaching a drawing (a CAD/PDF document
            #: attached to an element) from the selected map elements. Only the link
            #: is cleared - the drawing file is not deleted. %n is how many elements
            #: were actually unlinked; keep %n.
            self.tr('Drawing link removed for %n element(s).', '', count)
        )

    # === UNDO / REDO (v1.2 — Feature 2) ===

    def _on_undo(self):
        """Handle Undo toolbar button / Ctrl+Shift+Z."""
        if self.undo_manager:
            self.undo_manager.undo()
        else:
            self.iface.messageBar().pushWarning("FiberQ", "Undo system not available.")

    def _on_redo(self):
        """Handle Redo toolbar button / Ctrl+Shift+Y."""
        if self.undo_manager:
            self.undo_manager.redo()
        else:
            self.iface.messageBar().pushWarning("FiberQ", "Undo system not available.")

    # === OKNA (Kanalizacija) ===
    def open_manhole_workflow(self):
        """Sekvenca: 1) izbor tipa okna -> 2) unos podataka -> 3) klik na mapu i laying."""
        try:
            # 1) type selection
            dlg1 = ManholeTypeDialog(self)
            if dlg1.exec() != QDialog.DialogCode.Accepted:
                return
            manhole_type = dlg1.selected_type()

            # 2) detalji
            dlg2 = ManholeDetailsDialog(self, prefill_type=manhole_type)
            if dlg2.exec() != QDialog.DialogCode.Accepted:
                return
            attrs = dlg2.values()  # dict sa vrednostima polja

            # Extract auto-increment flag (not a layer attribute)
            auto_increment = attrs.pop('_auto_increment', False)
            initial_id = attrs.get('broj_okna', '') or ''

            # 3) aktiviraj map alat za klik
            self._manhole_pending_attrs = attrs
            self._manhole_place_tool = ManholePlaceTool(self.iface, self)

            # Configure auto-increment if enabled
            if auto_increment:
                self._manhole_place_tool.set_auto_increment(True, initial_id)
                # Update the message to show auto-increment info
                first_id = self._manhole_place_tool._get_current_id()
                self.iface.mapCanvas().setMapTool(self._manhole_place_tool)
                self.iface.messageBar().pushInfo(
                    "Placing manholes",
                    f"Auto-incrementing from {first_id} — click to place (ESC to exit)."
                )
                # Record with auto-increment state for repeat (v1.2 Feature 3)
                self._record_cmd('place_manhole',
                                 auto_increment=True,
                                 last_counter=self._manhole_place_tool._id_counter,
                                 id_prefix=self._manhole_place_tool._id_prefix,
                                 id_pad_width=self._manhole_place_tool._id_pad_width)
            else:
                self.iface.mapCanvas().setMapTool(self._manhole_place_tool)
                self.iface.messageBar().pushInfo(self.tr("Placing manhole"),
                                                 self.tr("Click on the map to place the manhole (ESC to exit)."))
                self._record_cmd('place_manhole')
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), self.tr("Manhole"),
                                 self.tr("Error: {details}").format(details=e))

    def _ensure_okna_layer(self):
        """Create or return the Manholes layer."""
        # Phase 6: Delegate to LayerManager
        if self.layer_manager:
            try:
                lyr = self.layer_manager.ensure_manholes_layer()
                if lyr:
                    try:
                        self._apply_manhole_style(lyr)
                        self._apply_manhole_field_aliases(lyr)
                        self._move_layer_to_top(lyr)
                    except Exception as e:
                        logger.debug(f"Error in FiberQPlugin._ensure_okna_layer: {e}")
                    return lyr
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_okna_layer: {e}")
        return None

    def _move_layer_to_top(self, layer):
        """Move layer to top of layer tree."""
        if self.layer_manager:
            try:
                self.layer_manager.move_layer_to_top(layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._move_layer_to_top: {e}")

    def _apply_manhole_style(self, layer):
        """Apply manhole layer style."""
        if not layer or not layer.isValid():
            return

        if self.style_manager:
            try:
                self.style_manager.stylize_manhole_layer(layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._apply_manhole_style: {e}")

    # === PIPES: layer and style utilities ===

    def _move_group_to_top(self, group_name="CEVI"):
        """Move group to top of layer tree."""
        if self.pipe_manager:
            try:
                self.pipe_manager.move_group_to_top(group_name)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._move_group_to_top: {e}")

    def _ensure_pipes_group(self):
        """Create or return the Pipes group."""
        if self.pipe_manager:
            try:
                return self.pipe_manager.ensure_pipes_group()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_pipes_group: {e}")
        return None

    def _apply_pipe_field_aliases(self, layer):
        """Apply English field aliases to a pipe layer."""
        if self.pipe_manager:
            try:
                self.pipe_manager.apply_pipe_field_aliases(layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._apply_pipe_field_aliases: {e}")

    def _set_pipe_layer_alias(self, layer):
        """Set English layer names for pipe layers."""
        if self.pipe_manager:
            try:
                self.pipe_manager.set_pipe_layer_alias(layer)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._set_pipe_layer_alias: {e}")

    def _ensure_pipe_layer(self, name):
        """Create or return a pipe layer."""
        if self.pipe_manager:
            try:
                return self.pipe_manager.ensure_pipe_layer(name)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_pipe_layer: {e}")
        return None

    def _ensure_pe_cev_layer(self):
        """Create or return the PE pipes layer."""
        if self.pipe_manager:
            try:
                return self.pipe_manager.ensure_pe_pipe_layer()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_pe_cev_layer: {e}")
        return None

    def _ensure_transition_duct_layer(self):
        """Create or return the Transition pipes layer."""
        if self.pipe_manager:
            try:
                return self.pipe_manager.ensure_transition_pipe_layer()
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._ensure_transition_duct_layer: {e}")
        return None

    def _apply_pipe_style(self, layer, color_hex, width_mm):
        """Apply pipe layer style."""
        if self.pipe_manager:
            try:
                self.pipe_manager.apply_pipe_style(layer, color_hex, width_mm)
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin._apply_pipe_style: {e}")

    # === CEVI: workflow-i ===
    def open_pe_cev_workflow(self):
        """Open PE duct placement workflow."""
        if self.pipe_manager:
            try:
                self.pipe_manager.open_pe_duct_workflow(self)
                self._record_cmd('place_pe_duct')
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.open_pe_cev_workflow: {e}")

    def open_transition_duct_workflow(self):
        """Open transition duct placement workflow."""
        if self.pipe_manager:
            try:
                self.pipe_manager.open_transition_duct_workflow(self)
                self._record_cmd('place_transition_duct')
            except Exception as e:
                logger.debug(f"Error in FiberQPlugin.open_transition_duct_workflow: {e}")

    def open_fiberq_settings(self):
        dlg = FiberQSettingsDialog(self.iface.mainWindow(), plugin=self)
        dlg.exec()


# ManholeTypeDialog and ManholeDetailsDialog moved to dialogs/manhole_dialog.py (Phase 4)
from .dialogs.manhole_dialog import ManholeTypeDialog, ManholeDetailsDialog  # noqa: E402


# CablePickerDialog moved to dialogs/cable_dialog.py (Phase 4)
pass


# === DODATO: BreakpointTool za split linije ===
# BreakpointTool moved to tools/breakpoint_tool.py (Phase 3)
from .tools.breakpoint_tool import BreakpointTool  # noqa: E402


# === NEW: SmartMultiSelectTool — multi-layer smart selection ===


# Automatska korekcija trase


# === RELACIJE DIALOGI ===


# === NEW: Optical schematic view ===


RELACIJE_KATEGORIJE = [
    "Main",
    "Local",
    "International",
    "Metro network",
    "Regional",
]


# === DIALOG: Lista latentnih elemenata (overview) ===


# === DIALOG: Editing pitstops for one cable ===


# ===================== KATALOG BOJA – DIALOGI =====================


# PEDuctDialog and TransitionDuctDialog moved to dialogs/pipe_dialog.py (Phase 4)
pass

# === MAP TOOL: laying cevi po trasi (klik start + kraj sa 'snap on') ===


# === AUTO-ADDED: Save all layers to GeoPackage ===


def _open_fiberq_web(iface):
    """
    Umesto otvaranja web browsera, sada otvara FiberQ preglednu mapu
    kao QDialog sa QgsMapCanvas-om i slojevima iz PostGIS baze.
    Parametri konekcije se čitaju iz [postgis] sekcije u config.ini.
    """
    try:
        if not _fiberq_check_pro(iface):
            return
        from .addons import fiberq_preview
        fiberq_preview.open_preview_dialog(iface)
    except Exception as e:
        try:
            from qgis.PyQt.QtWidgets import QMessageBox
            # Module level: no enclosing class, so use the explicit two-argument
            # form -- a module-level tr() helper would be extracted under the
            # wrong context and never resolve at runtime.
            QMessageBox.critical(
                iface.mainWindow(),
                QCoreApplication.translate('FiberQ', "FiberQ – Preview Map"),
                QCoreApplication.translate(
                    'FiberQ', "Error opening the preview map:\n{details}"
                ).format(details=e)
            )
        except Exception as e:
            # if even QMessageBox fails, just ignore
            logger.debug(f"Could not show preview error dialog: {e}")


# =============================================================================
# Phase 1.3: The following GPKG export functions were moved to core/layer_manager.py:
# =============================================================================


# (Removed: dead activate/deactivate map-tool fragment mis-pasted here during
#  the monolith split; never called.)


# SlackUI moved to ui/slack_ui.py (Phase 5)
from .ui.slack_ui import SlackUI  # noqa: E402

# SlackDialog moved to dialogs/slack_dialog.py (Phase 4)
from .dialogs.slack_dialog import SlackDialog  # noqa: E402


# === Map alat za laying rezerve ===


# === MAP TOOL: Change element type (Izmena tipa elementa) ===


# =============================================================================
# Phase 1.3: The following layer utility functions were moved to core/layer_manager.py:
# - _element_def_by_name, _ensure_element_layer_with_style, _copy_attributes_between_layers
# - _ensure_region_layer, _collect_selected_geometries, _create_region_from_selection
# - _set_objects_layer_alias, _apply_objects_field_aliases, _ensure_objects_layer, _stylize_objects_layer
# =============================================================================


# === Draw Region (manual polygon) ==============================================


# === Crtanje objekta (polygon tools + dialog) ==================================


# =============================================================================
# Phase 1.3: Objects layer functions moved to core/layer_manager.py:
# - _set_objects_layer_alias, _apply_objects_field_aliases, _ensure_objects_layer, _stylize_objects_layer
# =============================================================================

# ObjectsUI moved to ui/objects_ui.py (Phase 5)
from .ui.objects_ui import ObjectsUI  # noqa: E402


# U9: these were a SECOND implementation of the picture link. Import picture
# and Clear picture wrote through here, while image_tool and image_watcher read
# through utils.legacy_bridge -- and only the reader knew about the pre-1.0
# StuboviPlugin scope. Both now go through core.feature_links, which is the one
# place that knows the storage shape, so a write and a read cannot disagree.


def _img_key(layer, fid):
    """The pre-1.6.0 per-feature key. Kept so the fallback can be tested."""
    return f"image_map/{layer.id()}/{int(fid)}"


def _img_get(layer, fid):
    try:
        return feature_links.link_get(feature_links.IMAGES, layer.id(), fid)
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning(f"Could not read the picture link: {exc}")
        return ""


def _img_set(layer, fid, path):
    try:
        feature_links.link_set(feature_links.IMAGES, layer.id(), fid, path or "")
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning(f"Could not store the picture link: {exc}")


def _img_set_many(layer, fids, path):
    """One project write for a whole selection, instead of one per feature.

    Attach picture and Clear picture both run over the selection, and one JSON
    entry holds every picture link of the project -- so writing it per feature
    re-parses and re-serialises a growing blob each time. Measured on 3.44.15 it
    is cleanly quadratic: 0.33 ms per feature at 1,000, 0.94 ms at 4,000. This
    project's own largest benchmark city has 10,083 poles.
    """
    try:
        feature_links.link_set_many(
            feature_links.IMAGES, layer.id(), {fid: path or "" for fid in fids})
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning(f"Could not store the picture links: {exc}")


# ============================================================================
# Extracted classes (moved out of this file)
# ============================================================================
# The original v1.x monolith kept many QDialog/QgsMapTool classes inline.
# In v1.0.1 refactor, those classes live in fiberq/extracted_classes.py, while
# main_plugin.py keeps FiberQPlugin + shared helpers.
# Tools already modularized elsewhere
from .tools.manhole_tool import ManholePlaceTool  # noqa: E402
from .tools.route_tool import ManualRouteTool  # noqa: E402
pass
from .tools.slack_tool import SlackPlaceTool  # noqa: E402

# Remaining dialogs/tools extracted from the legacy monolith
# Phase 4.2: Import from dedicated packages instead of extracted_classes
from .tools import (  # noqa: E402
    OpenDrawingMapTool,
    PointTool,
    PlaceElementTool,
    ExtensionTool,
    SmartMultiSelectTool,
    ChangeElementTypeTool,
    DrawRegionPolygonTool,
    BranchInfoTool,
    OpenImageMapTool,
    MoveFeatureTool,
)

from .dialogs import (  # noqa: E402
    _BOMDialog,
    CorrectionDialog,
    LocatorDialog,
    OpticalSchematicDialog,
    RelationsDialog,
    LatentElementsDialog,
    CreateRegionDialog,
    FiberQSettingsDialog,
)

from .utils.image_watcher import CanvasImageClickWatcher  # noqa: E402


# ---------------------------------------------------------------------------
# Legacy bridge
# extracted_classes.py now imports needed helpers/constants from utils/legacy_bridge.py.
# (No runtime patching required.)
# ---------------------------------------------------------------------------
