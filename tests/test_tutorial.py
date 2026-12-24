# SPDX-License-Identifier: GPL-3.0-or-later
"""The tutorial, docs/tutorial.md, done as its reader does it, on a copy of the tutorial dataset (WP6 6.2).

docs/tutorial.md takes a reader through docs/tutorial-data/: open the project and look at what it
holds, validate it, fix the one fault validation finds, lay a drop cable to a new customer and give
it its slack loops, validate again and export the report, read the bill of materials and the optical
schematic, export the design as an interchange bundle and import that into a new project. Each step
says what the reader will see. This file does the same steps in the same order and checks, step by
step, the messages of FiberQ's that the tutorial quotes, the counts, lengths and names it gives (the
streets and the new customer's address among them), and the name of each FiberQ window, button and
menu entry it uses, on each QGIS leg; QGIS's own menus and notices are not checked. The menu entries
and toolbar buttons are checked against the initGui golden file, tests/initgui_golden.json, which
records FiberQ's toolbars and menus.

How the steps run. The project is a copy of docs/tutorial-data/ in a temporary folder, read into
QGIS's project as Project > Open reads it, after which the plugin's own hooks run as they run on an
open: the one for added layers, the check for a project saved by QGIS 4, and the schema migrations.
Each command is the plugin method its button or menu entry calls, on a FiberQPlugin holding its
managers wired as main_plugin.py wires them. What the reader does in a window is done the same way
here: Smart selection is FiberQ's own map tool, started as its menu entry starts it and clicked on a
shown map canvas; the row's Edit button in List of latent elements is clicked; the cable dialog is
FiberQ's own CablePickerDialog, shown by QDialog.exec(), with Number of tubes set to 1 and Fibers per
tube to 2, then its OK button clicked; the validation panel's Re-run and Export report… are clicked,
and one hidden or greyed out fails the step; the confirmation of Recalculate lengths is answered Yes,
and in any other step a question fails it: QMessageBox.question, a QMessageBox opened with exec(), or
one of QInputDialog's get* functions; each save dialog keeps the name it suggests, in the project's
folder, and the import's open dialog is answered with the exported bundle;
Project > New is QgsProject.clear() with QGIS's default CRS and ellipsoid. A message box is answered OK
and its text kept, and a window that would wait for a click (Optical relations management, List of
latent elements and its editing window, the bill of materials) is read instead of shown. The Optical
schematic view opens in a child process (tests/support/child.py), as in tests/test_schematic_export.py:
under Python's own sys.excepthook, an exception escaping one of its Qt slots would end this process.
The child reads the project as the earlier steps left it on disk and calls the button's method on a
plugin of its own, wired the same way. A question there is kept and fails the step, as it would in
this process; the child answers it No or Cancel, where this process answers a message box Yes.

The steps run once, in a module fixture, each only while those before it passed; a test whose step
or an earlier one failed fails with that step's traceback (the pattern of
test_scenario_migrate_to_bundle.py). The fixture hands the tests plain values only.

WP6 does not import WP5's test helpers (tests/support/core_env.py: CONTRIBUTING.md, docs/testing.md).
The few this file needs are copied below, each saying which one it copies.

Record mode: with FIBERQ_TUTORIAL_RECORD set to a file path, the fixture writes everything the steps
saw to that file as JSON, before any test asserts. docs/tutorial.md is written from such a record.

It imports qgis at the top, so the fast stage leaves it out.
"""
import contextlib
import gc
import json
import os
import pathlib
import re
import shutil
import sqlite3
import time
import traceback
import xml.etree.ElementTree as ElementTree

import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsExpressionContext, QgsExpressionContextUtils, QgsGeometry,
                       QgsMapRendererCustomPainterJob, QgsMapSettings, QgsPointXY, QgsProject, QgsRectangle,
                       QgsVectorLayer)
from qgis.gui import QgsMapCanvas, QgsMapMouseEvent
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QPoint, QSettings, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QImage, QKeyEvent, QPainter
from qgis.PyQt.QtWidgets import QDialog, QFileDialog, QInputDialog, QLabel, QMessageBox, QPushButton

from support.child import run_driver

REPO = pathlib.Path(__file__).resolve().parent.parent
DATA = REPO / "docs" / "tutorial-data"
TUTORIAL = REPO / "docs" / "tutorial.md"
GOLDEN = REPO / "tests" / "initgui_golden.json"

#: The tutorial dataset's files, as the reader downloads them.
DATA_FILES = ("tutorial.gpkg", "tutorial.qgz")

#: The steps, in the order the tutorial gives them and the module fixture runs them.
STAGES = ("open", "look", "validate", "recalculate", "select", "lay", "slacks", "revalidate", "report", "bom",
          "schematic", "export", "new", "import", "imported")

#: Where the tutorial's neighbourhood lies: its origin (tests/fixtures/make_tutorial_project.py) and the two
#: elements the reader clicks with Smart selection, in local metres.
ORIGIN = (500000.0, 4950000.0)
OTB_1 = (480.0, 0.0)
TO_2 = (450.0, 12.0)

#: The reader's map canvas, 1000 x 700 pixels. Reading the project gives it the project's default view
#: (QgsMapCanvas.readProject), as it gives QGIS's own canvas on an open: the clicks land on that view.
CANVAS_SIZE = (1000, 700)

#: Where the reader's QGIS starts a new project (Project > New): QGIS's default CRS and its ellipsoid.
NEW_PROJECT_CRS = "EPSG:4326"
NEW_PROJECT_ELLIPSOID = "EPSG:7030"

#: What the reader types in the cable dialog (Cable parameters).
TUBES, FIBERS_PER_TUBE = 1, 2

#: The record mode's switch: the path of the JSON file to write.
RECORD_ENV = "FIBERQ_TUTORIAL_RECORD"

#: The steps that ask a question the tutorial answers (Recalculate lengths asks before it writes).
ASKING = ("recalculate",)

#: FiberQ's map icons, where the reader's QGIS finds them.
ICONS = REPO / "fiberq" / "resources" / "map_icons"

_ABSENT = object()


# ---------------------------------------------------------------------------
# Copies of WP5's helpers (tests/support/core_env.py), which WP6 does not import
# ---------------------------------------------------------------------------

class MessageBar:
    """A copy of core_env.MessageBar: keeps each ``push*`` call as ``(method, text)`` in ``messages``."""

    def __init__(self):
        self.messages = []

    def __getattr__(self, name):
        if not name.startswith("push"):
            raise AttributeError(name)

        def push(*args, **kwargs):
            texts = [arg for arg in args if isinstance(arg, str)]
            self.messages.append((name, texts[-1] if texts else ""))
        return push


class TutorialIface:
    """QGIS's ``iface`` as the plugin's commands read it, after core_env.CoreIface.

    Unlike CoreIface, its map canvas is a real one, shown offscreen: Smart selection is clicked on
    it, and the slack and selection tools are QgsMapTools, which need one. It adds ``addDockWidget``,
    which Validate project calls to show its panel, and keeps the docks added.
    """

    def __init__(self, canvas):
        self._canvas = canvas
        self._bar = MessageBar()
        self.docks = []

    def mapCanvas(self):
        return self._canvas

    def messageBar(self):
        return self._bar

    def mainWindow(self):
        return None

    def activeLayer(self):
        return None

    def addDockWidget(self, area, dock):
        self.docks.append(dock)


def fiberq_settings():
    """A copy of core_env.fiberq_settings: FiberQ's keys in QGIS's settings, with their values."""
    settings = QSettings()
    return {key: settings.value(key) for key in settings.allKeys() if key.startswith("FiberQ/")}


def undo_settings(before):
    """A copy of core_env.undo_settings: put FiberQ's settings back as ``before`` had them; return the keys that
    differed."""
    after = fiberq_settings()
    changed = sorted(key for key in set(before) | set(after) if before.get(key, _ABSENT) != after.get(key, _ABSENT))
    settings = QSettings()
    for key in changed:
        if key in before:
            settings.setValue(key, before[key])
        else:
            settings.remove(key)
    settings.sync()
    return changed


def wired_plugin(iface):
    """A copy of core_env.wired_plugin: a FiberQPlugin holding only its managers, built and wired as
    main_plugin.py builds them (``FiberQPlugin.__init__`` is not run). When the plugin's wiring changes, this
    changes with it."""
    from fiberq.core.cable_manager import CableManager
    from fiberq.core.color_manager import ColorManager
    from fiberq.core.data_manager import DataManager
    from fiberq.core.drawing_manager import DrawingManager
    from fiberq.core.export_manager import ExportManager
    from fiberq.core.layer_manager import LayerManager
    from fiberq.core.pipe_manager import PipeManager
    from fiberq.core.relations_manager import RelationsManager
    from fiberq.core.route_manager import RouteManager
    from fiberq.core.slack_manager import SlackManager
    from fiberq.core.style_manager import StyleManager
    from fiberq.main_plugin import FiberQPlugin

    plugin = FiberQPlugin.__new__(FiberQPlugin)
    plugin.iface = iface
    plugin.selected_cable_type = None
    plugin.selected_cable_subtype = None
    plugin.layer_manager = LayerManager(iface, plugin)
    plugin.style_manager = StyleManager(iface, plugin)
    plugin.data_manager = DataManager(iface, plugin)
    plugin.export_manager = ExportManager(iface, plugin)
    plugin.slack_manager = SlackManager(iface, plugin.layer_manager, plugin.style_manager)
    plugin.slack_manager.set_cable_style_callback(lambda lyr: plugin._stylize_cable_layer(lyr))
    plugin.route_manager = RouteManager(iface, plugin.style_manager)
    plugin.cable_manager = CableManager(iface, plugin.style_manager, plugin.data_manager, plugin.route_manager)
    plugin.relations_manager = RelationsManager(plugin.data_manager)
    plugin.drawing_manager = DrawingManager(iface, plugin.layer_manager)
    plugin.pipe_manager = PipeManager(iface, plugin.layer_manager, plugin.style_manager, plugin.data_manager)
    plugin.color_manager = ColorManager(iface, plugin.data_manager)
    return plugin


@contextlib.contextmanager
def canvas_not_rendering(canvas):
    """A copy of core_env.canvas_not_rendering: ``canvas`` with its rendering off in the block, a render job it
    scheduled before stopped, and its earlier flag put back afterwards."""
    previous = canvas.renderFlag()
    canvas.setRenderFlag(False)
    for _ in range(20):
        time.sleep(0.005)
        QCoreApplication.processEvents()
        if canvas.isDrawing():
            canvas.stopRendering()
    try:
        yield canvas
    finally:
        canvas.setRenderFlag(previous)


def is_null(value):
    """A copy of core_env.is_null: True for a NULL read from a layer, on Qt 5 (a null QVariant) and Qt 6 (None)."""
    return value is None or (hasattr(value, "isNull") and value.isNull())


# ---------------------------------------------------------------------------
# The reader's answers
# ---------------------------------------------------------------------------

def _labels(widget):
    """The text of every label in a window, in order: a form's field names end with a colon."""
    return [label.text() for label in widget.findChildren(QLabel) if label.text()]


def _buttons(widget):
    """The text of every push button in a window, each once, in order."""
    texts = [button.text() for button in widget.findChildren(QPushButton) if button.text()]
    return sorted(set(texts), key=texts.index)


class Answers:
    """What the reader answers, and what each window showed. Installed on a ``pytest.MonkeyPatch``.

    - A message box (information, warning, critical) is answered OK; its text goes to ``said``.
    - A QMessageBox opened with ``exec()`` (Recalculate lengths asks that way), or QMessageBox.question, is
      answered Yes; its title, text and informative text, and whether it has a Yes button, go to ``asked``.
      QInputDialog's getText, getMultiLineText, getItem, getInt and getDouble are answered Cancel, and go to
      ``asked`` too. Only the steps in ASKING may ask. (Another window opened with ``exec()`` would wait.)
    - The cable dialog is FiberQ's own, shown by QDialog.exec(), filled in as the tutorial says and its OK
      button clicked; what it showed, and whether OK accepted it, goes to ``picked``.
    - A save dialog keeps the file name it suggests, in ``folder``; an open dialog answers ``open_path``.
      Each call goes to ``dialogs``.
    - The bill of materials is read, not shown: its window title, rows, totals and summary go to ``bom``.
    """

    def __init__(self, mp, folder):
        self.folder = folder
        self.open_path = None
        self.said, self.asked, self.picked, self.dialogs, self.bom = [], [], [], [], []
        for name in ("information", "warning", "critical"):
            mp.setattr(QMessageBox, name, staticmethod(self._ok))
        mp.setattr(QMessageBox, "exec", lambda box: self._yes(box))
        mp.setattr(QMessageBox, "question", staticmethod(self._question))
        for name in ("getText", "getMultiLineText", "getItem", "getInt", "getDouble"):
            mp.setattr(QInputDialog, name, staticmethod(self._input))
        mp.setattr(QFileDialog, "getSaveFileName", staticmethod(self._save))
        mp.setattr(QFileDialog, "getOpenFileName", staticmethod(self._open))
        from fiberq.dialogs import bom_dialog, cable_dialog
        mp.setattr(bom_dialog._BOMDialog, "exec", lambda dialog: self._read_bom(dialog))
        mp.setattr(cable_dialog, "CablePickerDialog", self._picker(cable_dialog.CablePickerDialog))

    def _ok(self, *args, **kwargs):
        self.said.append(str(args[2] if len(args) > 2 else kwargs.get("text", "")))
        return QMessageBox.StandardButton.Ok

    def _yes(self, box):
        self.asked.append({"title": box.windowTitle(), "text": box.text(), "informative": box.informativeText(),
                           "yes": box.button(QMessageBox.StandardButton.Yes) is not None})
        return QMessageBox.StandardButton.Yes

    def _question(self, parent, title, text, *args, **kwargs):
        # Not shown: offscreen, a question would wait for a click that never comes.
        self.asked.append({"title": title, "text": text, "informative": "", "yes": True})
        return QMessageBox.StandardButton.Yes

    def _input(self, parent, title, label, *args, **kwargs):
        # An input dialog would wait as a question does: kept, and answered Cancel.
        self.asked.append({"title": title, "text": label, "informative": "", "yes": False})
        return "", False

    def _save(self, parent, caption, directory="", filters="", *args, **kwargs):
        path = os.path.join(self.folder, os.path.basename(directory))
        self.dialogs.append({"caption": caption, "suggested": os.path.basename(directory),
                             "suggested_folder": os.path.dirname(directory) == self.folder,
                             "types": (filters or "").split(";;"), "answer": path})
        return path, (filters or "").split(";;")[0]

    def _open(self, parent, caption, directory="", filters="", *args, **kwargs):
        self.dialogs.append({"caption": caption, "answer": self.open_path,
                             "home": os.path.abspath(directory or ".") == os.path.abspath(os.path.expanduser("~"))})
        return self.open_path, (filters or "").split(";;")[0]

    def _read_bom(self, dialog):
        self.bom.append({
            "title": dialog.windowTitle(),
            "tabs": [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())],
            "rows": [list(row) for row in dialog._rows],
            "totals": dict(dialog._totals),
            "notes": {key: list(value) if isinstance(value, (list, tuple)) else value
                      for key, value in dialog._notes.items()},
            "summary": dialog.lbl_summary.text(),
        })
        return 0

    def _picker(self, base):
        picked = self.picked

        class ReaderPicker(base):
            """FiberQ's cable dialog, shown by QDialog.exec() and filled in as the tutorial says (tubes, fibres per
            tube), then its OK button clicked; a window OK leaves open is rejected, as Cancel would."""

            def exec(self):
                shown = {}

                def reader():
                    try:
                        QCoreApplication.processEvents()            # what the window posted when it was shown
                        shown.update({"title": self.windowTitle(), "labels": _labels(self),
                                      "route_type": self.cb_vrsta.currentText(), "class": self.cb_podtip.currentText(),
                                      "type": self.cb_tip.currentText(), "color_code": self.cb_color.currentText(),
                                      "condition": self.cb_stanje.currentText(),
                                      "laying": self.cb_polaganje.currentText(), "year": self.sb_godina.value(),
                                      "buttons": [t.replace("&", "") for t in _buttons(self)]})
                        self.sb_cevcice.setValue(TUBES)
                        self.sb_fibers_per_tube.setValue(FIBERS_PER_TUBE)
                        shown.update(total_fibers=self.lbl_total_fibers.text(), fibers=self.sb_vlakna.value(),
                                     values=self.values())
                        for button in self.findChildren(QPushButton):
                            if button.text().replace("&", "") == "OK" and button.isVisible():
                                button.click()                      # "and click OK", as the reader clicks it
                                break
                    except Exception:
                        # Escaping this slot, an error would end the process under Python's own sys.excepthook,
                        # and under another one skip the close below: a window left open keeps exec() waiting.
                        shown["error"] = traceback.format_exc()
                    if self.isVisible():
                        self.reject()
                    if self.isVisible():                            # a reject() that refuses too: close it anyway
                        QDialog.done(self, QDialog.DialogCode.Rejected)

                QTimer.singleShot(0, reader)                        # once the window is shown, as the reader sees it
                code = super().exec()
                shown.update(accepted=code == QDialog.DialogCode.Accepted)
                picked.append(shown)
                return code

        return ReaderPicker


# ---------------------------------------------------------------------------
# The steps: each keeps plain values in the record, and QGIS objects only in ``held``
# ---------------------------------------------------------------------------

class Chain:
    """The tutorial's steps, run once and in order, and the plain values they keep (as in
    test_scenario_migrate_to_bundle.py). A step runs only while none has failed; a step that changed a
    FiberQ setting has failed too, and the setting is put back, and so has a step outside ASKING that
    asked a question (a message box's or an input dialog's, as Answers keeps them), which the tutorial does
    not tell the reader how to answer."""

    def __init__(self):
        self.record = {}
        self.failure = None

    def run(self, stage, step, *args):
        if self.failure is not None:
            return
        before = fiberq_settings()
        answers = next((arg for arg in args if isinstance(arg, Answers)), None)
        asked = len(answers.asked) if answers is not None else 0
        try:
            step(self.record, *args)
            if answers is not None:
                self.record.setdefault("questions", {})[stage] = answers.asked[asked:]
            # The tests read what record mode writes: tuples become lists, and a value JSON cannot hold fails here.
            self.record = json.loads(json.dumps(self.record))
        except Exception:
            self.failure = (stage, traceback.format_exc())
            # Record mode still writes the record: a value JSON cannot hold is written as its repr.
            self.record = json.loads(json.dumps(self.record, default=repr, skipkeys=True))
        if self.failure is None and stage not in ASKING and self.record.get("questions", {}).get(stage):
            self.failure = (stage, "the step asked a question the tutorial does not answer: %s"
                            % self.record["questions"][stage])
        changed = undo_settings(before)
        if changed and self.failure is None:
            self.failure = (stage, "FiberQ settings changed (now undone): %s" % changed)

    def reached(self, stage):
        if self.failure is not None and STAGES.index(self.failure[0]) <= STAGES.index(stage):
            pytest.fail("the tutorial stopped at its %s step:\n%s" % self.failure, pytrace=False)
        return self.record


def _plain(value):
    if is_null(value):
        return None
    if isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _layer(name):
    found = [layer for layer in QgsProject.instance().mapLayers().values() if layer.name() == name]
    assert len(found) == 1, "%d layers named %r" % (len(found), name)
    return found[0]


def _local(point):
    return (round(point.x() - ORIGIN[0], 3), round(point.y() - ORIGIN[1], 3))


def _pushed_since(held, mark):
    return [list(message) for message in held["iface"].messageBar().messages[mark:]]


def _marks(held, answers):
    return len(held["iface"].messageBar().messages), len(answers.said)


def _open(record, held, answers, paths):
    project = QgsProject.instance()
    plugin = held["plugin"]
    mark, shown = _marks(held, answers)
    loading = []

    def loaded(layer_name, messages):
        # What QGIS reports while it loads a layer, a missing font among them: on the desktop, a warning each.
        loading.append([layer_name, sorted(message.message() for message in messages)])

    project.loadingLayerMessageReceived.connect(loaded)
    try:
        assert project.read(paths["qgz"]), "QGIS could not read the tutorial project"
    finally:
        project.loadingLayerMessageReceived.disconnect(loaded)
    layers = list(project.mapLayers().values())
    plugin._on_layers_added(layers)                      # connected to layersAdded (main_plugin.py, initGui)
    plugin._warn_if_project_is_from_a_newer_qgis()       # connected to readProject
    plugin._run_schema_migrations()                      # a second after readProject
    from fiberq.core.schema_version import read_project_schema_version
    counts = {layer.name(): layer.featureCount() for layer in layers}
    # What the map shows: the canvas takes the project's default view as QGIS's own canvas does on an open.
    view, everything = held["iface"].mapCanvas().extent(), QgsRectangle()
    for layer in layers:
        everything.combineExtentWith(layer.extent())
    cables = _layer("Underground cables")
    record["open"] = {
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "loading": loading,
        "title": project.title(),
        "saved_by": project.lastSaveVersion().text(),
        "crs": project.crs().authid(),
        "ellipsoid": project.ellipsoid(),
        "schema_version": read_project_schema_version(project),
        "tree": [node.name() for node in project.layerTreeRoot().findLayers()],
        "counts": counts,
        "layers": len(counts),
        "features": sum(counts.values()),
        "invalid": sorted(layer.name() for layer in layers if not layer.isValid()),
        "objects": sorted(_plain(feature["naziv"]) for feature in _layer("Objects").getFeatures()),
        # The streets of step 2 and the ends of the drop of steps 6 and 7, in local metres: each route's vertices,
        # each building's bounds, where each OTB and TO stands, and the building TO 2 stands on.
        "routes": sorted([_plain(feature["naziv"]), [_local(QgsPointXY(v)) for v in feature.geometry().vertices()]]
                         for feature in _layer("Route").getFeatures()),
        "buildings": {_plain(feature["naziv"]): _offsets(feature.geometry().boundingBox())
                      for feature in _layer("Objects").getFeatures()},
        "elements": {_plain(feature["naziv"]): _local(feature.geometry().asPoint())
                     for name in ("OTB", "TO") for feature in _layer(name).getFeatures()},
        "to_2_building": sorted(_plain(feature["naziv"]) for feature in _layer("Objects").getFeatures()
                                if feature.geometry().distance(QgsGeometry.fromPointXY(
                                    QgsPointXY(ORIGIN[0] + TO_2[0], ORIGIN[1] + TO_2[1]))) < 0.001),
        "labelled": sorted(layer.name() for layer in layers
                           if isinstance(layer, QgsVectorLayer) and layer.labelsEnabled()),
        "cable_labels": {_plain(feature["naziv"]): _label(cables, feature) for feature in cables.getFeatures()},
        "view": _offsets(view),
        "everything": _offsets(everything),
        "view_shows_everything": view.contains(everything),
    }


def _offsets(rectangle):
    """A rectangle of EPSG:32634 as offsets from ORIGIN, in metres: xmin, ymin, xmax, ymax."""
    return [round(rectangle.xMinimum() - ORIGIN[0], 3), round(rectangle.yMinimum() - ORIGIN[1], 3),
            round(rectangle.xMaximum() - ORIGIN[0], 3), round(rectangle.yMaximum() - ORIGIN[1], 3)]


def _pen(symbol):
    """"dash" or "solid": the pen of a line symbol's first layer."""
    layer = symbol.symbolLayer(0) if symbol.symbolLayerCount() else None
    style = layer.penStyle() if layer is not None and hasattr(layer, "penStyle") else None
    if style is None:
        return None
    return "dash" if style == Qt.PenStyle.DashLine else "solid" if style == Qt.PenStyle.SolidLine else str(style)


def _label(layer, feature):
    """The text of ``feature``'s label on the map: the layer's label expression, evaluated."""
    from qgis.core import QgsExpression, QgsExpressionContext, QgsExpressionContextUtils

    settings = layer.labeling().settings() if layer.labeling() is not None else None
    if settings is None or not layer.labelsEnabled():
        return None
    context = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))
    context.setFeature(feature)
    if not settings.isExpression:
        return _plain(feature[settings.fieldName])
    return _plain(QgsExpression(settings.fieldName).evaluate(context))


def _renderer_classes(layer):
    renderer = layer.renderer()
    kind = type(renderer).__name__
    if hasattr(renderer, "rootRule"):
        rules = [(rule.label(), rule.filterExpression(), rule.symbol().color().name() if rule.symbol() else None)
                 for rule in renderer.rootRule().children()]
    elif hasattr(renderer, "categories"):
        rules = [(category.label(), _plain(category.value()), category.symbol().color().name(),
                  _pen(category.symbol())) for category in renderer.categories()]
    else:
        rules = []
    return {"kind": kind, "classes": rules}


def _windows_read(open_windows, window_class, read):
    """Call ``open_windows`` (a plugin method, or a button's click) with ``window_class.exec`` reading each window it
    opens instead of showing it, then closing it: ``read(window)`` for each window, in a list. An error while
    reading fails here, where the plugin method would show it in its own error box."""
    read_back, errors = [], []

    def exec_(window):
        try:
            read_back.append(read(window))
        except Exception:
            errors.append(traceback.format_exc())
        return QDialog.DialogCode.Rejected

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(window_class, "exec", exec_)
        open_windows()
    assert errors == [], "reading %s failed:\n%s" % (window_class.__name__, errors[0])
    return read_back


def _look(record, held, answers):
    """Relations, then List of latent elements and the Edit button of its row with M 1: each window opened by the
    plugin method its toolbar button calls, read instead of shown, and closed."""
    from fiberq.dialogs.latent_dialog import CablePitstopsDialog, LatentElementsDialog
    from fiberq.dialogs.relations_dialog import RelationsDialog

    plugin = held["plugin"]
    mark, shown = _marks(held, answers)

    def read_relations(window):
        return {"title": window.windowTitle(),
                "headers": [window.tbl.horizontalHeaderItem(c).text() for c in range(window.tbl.columnCount())],
                "tree": [[window.tree.topLevelItem(i).text(c) for c in range(2)]
                         for i in range(window.tree.topLevelItemCount())],
                "cables": [[window.tbl.item(r, c).text() if window.tbl.item(r, c) else "" for c in range(3)]
                           for r in range(window.tbl.rowCount())]}

    def read_editing(window):
        """The window the row's Edit button opens, closed with Cancel."""
        return {"title": window.windowTitle(), "buttons": _buttons(window),
                "elements": [[window.tbl.item(r, c).text() if window.tbl.item(r, c) else "" for c in range(3)]
                             for r in range(window.tbl.rowCount())]}

    def read_latent(window):
        rows = [[window.tbl.item(r, c).text() if window.tbl.item(r, c) else "" for c in range(1, 5)]
                + [bool(window.tbl.cellWidget(r, 5) and window.tbl.cellWidget(r, 5).isEnabled())]  # noqa: W503
                for r in range(window.tbl.rowCount())]
        stops = []
        for row, cable in enumerate(window.cables):
            if rows[row][2] == "0":
                continue
            # The row's Edit button, clicked as the reader clicks it: clicked(bool) passes its checked flag into
            # open_edit (latent_dialog.py), as on the desktop.
            opened = _windows_read(window.tbl.cellWidget(row, 5).click, CablePitstopsDialog, read_editing)
            layer = QgsProject.instance().mapLayer(cable["layer_id"])
            feature = layer.getFeature(int(cable["fid"]))
            stops.append(dict(opened[-1] if opened else {}, row=row, windows=len(opened), layer=layer.name(),
                              od=_plain(feature["od"]), do=_plain(feature["do"])))
        return {"title": window.windowTitle(),
                "headers": [window.tbl.horizontalHeaderItem(c).text() for c in range(window.tbl.columnCount())],
                "buttons": _buttons(window), "rows": rows, "stops": stops}

    relations = _windows_read(plugin.open_relations_dialog, RelationsDialog, read_relations)
    assert len(relations) == 1, ("Relations opened %d windows" % len(relations), answers.said[shown:])
    latent = _windows_read(plugin.open_latent_elements_dialog, LatentElementsDialog, read_latent)
    assert len(latent) == 1, ("List of latent elements opened %d windows" % len(latent), answers.said[shown:])
    [relations], [latent] = relations, latent
    record["look"] = {
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "relations_title": relations["title"],
        "relations_headers": relations["headers"],
        "relations": relations["tree"],
        "relation_cables": [row for row in relations["cables"] if row[2]],
        "cables_listed": len(relations["cables"]),
        "latent_title": latent["title"],
        "latent_headers": latent["headers"],
        "latent_buttons": latent["buttons"],
        "latent": latent["rows"],
        "latent_edit": latent["stops"],
        "underground_style": _renderer_classes(_layer("Underground cables")),
        "aerial_style": _renderer_classes(_layer("Aerial cables")),
    }


def _press(button):
    """A button clicked as the reader clicks it, once processEvents() has delivered the events queued before (a
    deleteLater() can stay pending): one hidden or greyed out fails the step."""
    QCoreApplication.processEvents()
    assert button.isVisible() and button.isEnabled(), "%s can't be clicked" % button.text()
    button.click()


def _panel_rows(panel):
    tree = panel.tree
    return [[tree.topLevelItem(i).text(c) for c in range(5)] for i in range(tree.topLevelItemCount())]


def _validate(record, held, answers, key):
    plugin = held["plugin"]
    mark, shown = _marks(held, answers)
    if key == "revalidate":
        _press(plugin._validation_panel.btn_rerun)                       # "Click **Re-run** in the panel"
    else:
        plugin.run_validation()                                          # the Validate project button
    panel = plugin._validation_panel
    result = panel.result()
    record[key] = {
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "panel_title": panel.windowTitle(),
        "panel_buttons": _buttons(panel),
        "panel_summary": panel.lbl_summary.text(),
        "rows": _panel_rows(panel),
        "where": [[issue.rule_id, issue.where is not None] for issue in result.issues],
        "counts": dict(result.counts_by_severity()),
        "rules": len(result.ran_rules),
        "rule_errors": list(result.rule_errors),
        "layers": len(result.feature_counts or {}),
        "features": sum((result.feature_counts or {}).values()),
        "crs": result.crs,
    }


def _stale_cable():
    cables = _layer("Underground cables")
    found = [f for f in cables.getFeatures() if _plain(f["od"]) == "JC 1" and _plain(f["do"]) == "OTB 1"]
    assert len(found) == 1, found
    return found[0]


def _recalculate(record, held, answers):
    plugin = held["plugin"]
    before = _stale_cable()
    mark, shown = _marks(held, answers)
    asked = len(answers.asked)
    plugin.recalculate_lengths()
    after = _stale_cable()
    panel = plugin._validation_panel
    record["recalculate"] = {
        "asked": answers.asked[asked:],
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "cable": {"fid": after.id(), "naziv": _plain(after["naziv"]),
                  "before": {name: _plain(before[name]) for name in ("duzina_m", "slack_m", "total_len_m")},
                  "after": {name: _plain(after[name]) for name in ("duzina_m", "slack_m", "total_len_m")}},
        "panel_summary": panel.lbl_summary.text(),
        "rows": _panel_rows(panel),
    }


def _click(canvas, x, y):
    device = canvas.getCoordinateTransform().transform(QgsPointXY(ORIGIN[0] + x, ORIGIN[1] + y))
    return QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonRelease, QPoint(int(round(device.x())),
                            int(round(device.y()))), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)


def _selected():
    out = []
    for layer in QgsProject.instance().mapLayers().values():
        if isinstance(layer, QgsVectorLayer):
            for feature in layer.selectedFeatures():
                name = feature["naziv"] if layer.fields().indexOf("naziv") >= 0 else None
                out.append([layer.name(), feature.id(), _plain(name)])
    return sorted(out)


def _svg_icons(layer):
    """The SVG icons a single-symbol point layer draws its features with: each file's name, its anchor point
    (horizontal, vertical: "1,1" is the middle) and its offset."""
    symbol = layer.renderer().symbol()
    icons = []
    for index in range(symbol.symbolLayerCount()):
        icon = symbol.symbolLayer(index)
        if icon.layerType() == "SvgMarker":
            props = icon.properties()
            icons.append([os.path.basename(icon.path()),
                          "%s,%s" % (props.get("horizontal_anchor_point"), props.get("vertical_anchor_point")),
                          props.get("offset")])
    return icons


def _select(record, held, answers):
    """Selection > Clear selection, then Selection > Smart selection (Multiple Layers): click OTB 1 and TO 2, each on
    the point its icon is centred on, the middle of OTB 1's circle and TO 2's triangle halfway between its tip and
    its base; then press Esc."""
    from fiberq.tools.select_tool import SmartMultiSelectTool

    plugin, canvas = held["plugin"], held["iface"].mapCanvas()
    plugin.clear_all_selections()
    mark, shown = _marks(held, answers)
    plugin.activate_smart_select_tool()                  # what the menu entry calls
    tool = canvas.mapTool()
    assert isinstance(tool, SmartMultiSelectTool), tool
    for point in (OTB_1, TO_2):
        tool.canvasReleaseEvent(_click(canvas, *point))
    tool.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Escape), Qt.KeyboardModifier.NoModifier))
    record["select"] = {"selected": _selected(), "units_per_pixel": canvas.mapUnitsPerPixel(),
                        "tool_left": canvas.mapTool() is not None,
                        "pushed": _pushed_since(held, mark), "said": answers.said[shown:],
                        "icons": {name: _svg_icons(_layer(name)) for name in ("OTB", "TO")}}


def _cable_values(feature, names):
    return {name: _plain(feature[name]) for name in names if feature.fields().indexOf(name) >= 0}


CABLE_FIELDS = ("od", "do", "naziv", "tip", "podtip", "broj_cevcica", "broj_vlakana", "fibers_per_tube",
                "total_fibers", "color_code", "color_standard", "stanje_kabla", "cable_laying", "godina_ugradnje",
                "duzina_m", "slack_m", "total_len_m")


def _lay(record, held, answers):
    """Cable laying > Underground > Drop, the dialog filled in with 1 tube of 2 fibres."""
    from fiberq.utils.measure import ground_length

    plugin = held["plugin"]
    cables = _layer("Underground cables")
    known = {feature.id() for feature in cables.getFeatures()}
    mark, shown = _marks(held, answers)
    picked = len(answers.picked)
    plugin.lay_cable_type("podzemni", "razvodni")
    new = [feature for feature in cables.getFeatures() if feature.id() not in known]
    held["new_cable"] = [feature.id() for feature in new]

    def lying_on(points):
        """The other cables that share some of the stretch through ``points`` (local metres)."""
        stretch = QgsGeometry.fromPolylineXY([QgsPointXY(ORIGIN[0] + x, ORIGIN[1] + y) for x, y in points])
        return sorted(_plain(feature["naziv"]) for feature in cables.getFeatures()
                      if feature.id() not in held["new_cable"]
                      and feature.geometry().intersection(stretch).length() > 0.001)  # noqa: W503

    record["lay"] = {
        "said": answers.said[shown:],
        "pushed": _pushed_since(held, mark),
        "picked": answers.picked[picked:],
        "count": cables.featureCount(),
        # along Station Road, then north to TO 2
        "lying_on": [lying_on(DROP_VERTICES[:2]), lying_on(DROP_VERTICES[1:])],
        "new": [dict(_cable_values(feature, CABLE_FIELDS), fid=feature.id(),
                     vertices=[_local(QgsPointXY(v)) for v in feature.geometry().vertices()],
                     ground=ground_length(feature.geometry(), cables), label=_label(cables, feature),
                     style=_renderer_classes(cables)) for feature in new],
    }


def _slacks(record, held, answers):
    """Selection > Clear selection, the new cable selected with QGIS's Select Feature(s), then Optical slacks >
    Generate terminal slacks at the ends of selected cables."""
    plugin = held["plugin"]
    plugin.clear_all_selections()
    cables = _layer("Underground cables")
    cables.selectByIds(held["new_cable"])
    slacks = _layer("Optical slacks")
    known = {feature.id() for feature in slacks.getFeatures()}
    mark, shown = _marks(held, answers)
    plugin.generate_terminal_slack_for_selected()
    cable = cables.getFeature(held["new_cable"][0])
    record["slacks"] = {
        "said": answers.said[shown:],
        "pushed": _pushed_since(held, mark),
        "count": slacks.featureCount(),
        "new": sorted([[_plain(f["strana"]), _plain(f["tip"]), _plain(f["duzina_m"]), _plain(f["lokacija"]),
                        _local(f.geometry().asPoint())] for f in slacks.getFeatures() if f.id() not in known]),
        "cable": dict(_cable_values(cable, ("duzina_m", "slack_m", "total_len_m")), label=_label(cables, cable)),
    }
    plugin.clear_all_selections()


def _report(record, held, answers, paths):
    """Export report… clicked in the validation panel, keeping the suggested name."""
    plugin = held["plugin"]
    mark, shown = _marks(held, answers)
    asked = len(answers.dialogs)
    _press(plugin._validation_panel.btn_export)                          # "Click **Export report…**"
    dialogs = answers.dialogs[asked:]
    written = dialogs[-1]["answer"] if dialogs else None
    text = pathlib.Path(written).read_text(encoding="utf-8") if written and os.path.exists(written) else ""
    record["report"] = {
        "dialogs": [{k: v for k, v in d.items() if k != "answer"} for d in dialogs],
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "written": os.path.basename(written) if written else None,
        "exists": bool(text),
        "html_title": text.split("<title>", 1)[1].split("</title>", 1)[0] if "<title>" in text else None,
        "verdict": text.split('<p class="verdict', 1)[1].split(">", 1)[1].split("</p>", 1)[0]
        if '<p class="verdict' in text else None,
    }


def _bom(record, held, answers):
    plugin = held["plugin"]
    mark, shown = _marks(held, answers)
    read = len(answers.bom)
    plugin.open_bom_dialog()
    record["bom"] = {"pushed": _pushed_since(held, mark), "said": answers.said[shown:],
                     "windows": answers.bom[read:]}


#: The child that opens the Optical schematic view on the project the earlier steps left on disk. It reads the
#: project, builds a plugin of its own as the parent builds one (wired_plugin, on a TutorialIface and a shown map
#: canvas of its own), calls the method the toolbar button calls, and prints what the window drew. A question is
#: kept as Answers keeps it, and answered No or Cancel: _schematic hands it to the Chain, which fails the step.
SCHEMATIC_DRIVER = r'''
import json, os, sys, time, traceback
sys.path[:0] = [{repo!r}, {tests!r}]
os.environ["FIBERQ_LOG_FILE"] = "false"
from qgis.core import QgsApplication, QgsProject
QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtCore import QPointF, Qt
from qgis.PyQt.QtWidgets import (QApplication, QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsTextItem,
                                 QInputDialog, QMessageBox)

ERRORS, SAID, ASKED = [], [], []


def excepthook(kind, value, tb):
    ERRORS.append("%s: %s" % (kind.__name__, value))
    traceback.print_exception(kind, value, tb)       # an error outside a slot ends the child: its output names it


sys.excepthook = excepthook
for name in ("information", "warning", "critical"):
    setattr(QMessageBox, name, staticmethod(lambda *a, **k: SAID.append(str(a[2] if len(a) > 2 else ""))))
setattr(QMessageBox, "question", staticmethod(lambda parent, title, text, *a, **k: ASKED.append(
    {{"title": title, "text": text, "informative": "", "yes": True}}) or QMessageBox.StandardButton.No))
setattr(QMessageBox, "exec", lambda box: ASKED.append(
    {{"title": box.windowTitle(), "text": box.text(), "informative": box.informativeText(),
     "yes": box.button(QMessageBox.StandardButton.Yes) is not None}}) or QMessageBox.StandardButton.No)
for name in ("getText", "getMultiLineText", "getItem", "getInt", "getDouble"):
    setattr(QInputDialog, name, staticmethod(lambda parent, title, label, *a, **k: ASKED.append(
        {{"title": title, "text": label, "informative": "", "yes": False}}) or ("", False)))

from fiberq.dialogs.schematic_dialog import OpticalSchematicDialog
from test_tutorial import TutorialIface, wired_plugin

# Each layout the window draws: its edges, in the order it draws their lines.
LAYOUTS = []
_build_layout = OpticalSchematicDialog._build_layout
OpticalSchematicDialog._build_layout = lambda self, *a: LAYOUTS.append(_build_layout(self, *a)) or LAYOUTS[-1]

project = QgsProject.instance()
ok = project.read({qgz!r})
canvas = QgsMapCanvas()
canvas.show()
plugin = wired_plugin(TutorialIface(canvas))
plugin.open_optical_schematic()                      # what the toolbar button calls
dlg = getattr(plugin, "_schematic_dlg", None)
if dlg is None:
    print("RESULT " + json.dumps({{"read": ok, "opened": False, "said": SAID, "asked": ASKED, "errors": ERRORS}}),
          flush=True)
    os._exit(0)
end = time.time() + 0.5
while time.time() < end:
    QApplication.processEvents()
    time.sleep(0.01)
items = dlg.scene.items()
# The lines and texts in the order the window drew them: each line, then its label (whose white box is drawn
# below it, at its z - 1).
DRAWN = [i for i in dlg.scene.items(Qt.SortOrder.AscendingOrder)
         if isinstance(i, (QGraphicsPathItem, QGraphicsTextItem))]


def label_after(k, path):
    """The text drawn right after DRAWN[k], if it lies by path[len(path) // 2], the vertex the window anchors the
    line's label to (its corner at most 22 px across and 12 px up or down from it); "" when a line comes next (a
    line drawn without its label) or the text lies elsewhere. In the window's default layout, that vertex lies
    between halfway along the line and its end. A label the window moved along its own line, or drew after or
    above all the lines, fails here, though the schematic would still be right."""
    text = DRAWN[k + 1] if k + 1 < len(DRAWN) else None
    if not isinstance(text, QGraphicsTextItem):
        return ""
    box = text.mapRectToScene(text.boundingRect()).adjusted(-25, -25, 25, 25)
    return text.toPlainText() if box.contains(QPointF(*path[len(path) // 2])) else ""


def edge_labels():
    """Each cable's ends and its label, as label_after finds it."""
    lines = [k for k, i in enumerate(DRAWN) if isinstance(i, QGraphicsPathItem)]
    return sorted([e.get("from"), e.get("to"), label_after(k, path)]
                  for (e, path), k in zip(LAYOUTS[-1][1], lines) if not e.get("is_pipe"))


out = {{
    "read": ok,
    "opened": True,
    "shown": dlg.isVisible(),
    "title": dlg.windowTitle(),
    "nodes": sorted(dlg._collect_nodes()),
    "edges": sorted([[e.get("from"), e.get("to"), round(float(e.get("length") or 0.0), 3),
                      (e.get("podtip") or ""), bool(e.get("is_pipe"))] for e in dlg._collect_edges()]),
    "texts": sorted(i.toPlainText() for i in items if isinstance(i, QGraphicsTextItem)),
    "ellipses": sum(1 for i in items if isinstance(i, QGraphicsEllipseItem)),
    "paths": sum(1 for i in items if isinstance(i, QGraphicsPathItem)),
    "dashed": sum(1 for i in items if isinstance(i, QGraphicsPathItem) and i.pen().style() == Qt.PenStyle.DashLine),
    "edge_labels": edge_labels(),
    "positions": len(dlg._last_positions),
    "said": SAID,
    "asked": ASKED,
    "errors": ERRORS,
}}
dlg.teardown()
print("RESULT " + json.dumps(out), flush=True)
os._exit(0)
'''


def _schematic(record, held, answers, paths):
    """Optical schematic view, in a child process, on the project as the earlier steps saved it."""
    folder = paths["child"]
    os.makedirs(folder, exist_ok=True)
    script = os.path.join(folder, "schematic_driver.py")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(SCHEMATIC_DRIVER.format(repo=str(REPO), tests=str(REPO / "tests"), qgz=paths["qgz"]))
    code, result, output = run_driver(folder, script)
    if result is not None:
        answers.asked.extend(result["asked"])         # the child's questions, for the Chain to check
    assert code == 0 and result is not None, "the schematic child ended with %s:\n%s" % (code, output)
    record["schematic"] = result


def _export(record, held, answers, paths):
    """Plugins > FiberQ > Export interchange bundle…, keeping the suggested name."""
    from fiberq.core.interchange_bundle import read_bundle_metadata

    plugin = held["plugin"]
    mark, shown = _marks(held, answers)
    asked = len(answers.dialogs)
    plugin.export_interchange_bundle()
    dialogs = answers.dialogs[asked:]
    written = dialogs[-1]["answer"] if dialogs else None
    paths["bundle"] = written
    metadata = read_bundle_metadata(written) if written and os.path.exists(written) else {}
    sidecar = {}
    if metadata:
        from fiberq.core.interchange import SIDECAR_TABLES
        with contextlib.closing(sqlite3.connect(written)) as conn:
            tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            sidecar = {name: conn.execute('SELECT count(*) FROM "%s"' % name).fetchone()[0]
                       for name in SIDECAR_TABLES if name in tables}
    record["export"] = {
        "dialogs": [{k: v for k, v in d.items() if k != "answer"} for d in dialogs],
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "written": os.path.basename(written) if written else None,
        "crs_epsg": metadata.get("crs_epsg"),
        "sidecar": sidecar,
        "schema_version": metadata.get("schema_version"),
    }


def _new(record, held, answers, paths):
    """Project > New: QGIS empties its project and gives it the default CRS and that CRS's ellipsoid.

    Before that, what the tutorial says there: no layer is in edit mode or holds unsaved changes, so the
    design is already in tutorial.gpkg, as the file read once the project is empty shows.
    """
    project = QgsProject.instance()
    unsaved = sorted(layer.name() for layer in project.mapLayers().values()
                     if isinstance(layer, QgsVectorLayer) and (layer.isEditable() or layer.isModified()))
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem(NEW_PROJECT_CRS))
    project.setEllipsoid(NEW_PROJECT_ELLIPSOID)
    with contextlib.closing(sqlite3.connect(paths["gpkg"])) as conn:
        tables = [name for (name,) in conn.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features'")]
        stored = {name: conn.execute('SELECT count(*) FROM "%s"' % name).fetchone()[0] for name in tables}
    record["new"] = {"layers": len(project.mapLayers()), "crs": project.crs().authid(),
                     "ellipsoid": project.ellipsoid(), "unsaved": unsaved,
                     "stored": {"tables": len(stored), "features": sum(stored.values())}}


def _drawn(point, layers, view):
    """What QGIS draws of ``layers`` (the first on top) in 41 x 41 pixels around ``point``, at the scale of ``view``,
    a map canvas's settings: its map units a pixel and its dpi. A style reads the global and project variables and
    the window's own map variables: @map_scale is the canvas's, but @map_extent and the other extent variables are
    the window's, and @map_layers and is_layer_visible() see only ``layers``. So a style that depends on the map's
    extent or on the layers drawn (a centroid fill, a label on a polygon's visible part) may be drawn otherwise
    than on the canvas. The window is drawn in the calling thread, the main one: on QGIS 4.4 a style that names a
    layer, as is_layer_visible() and layer_property() do, can look it up in the main thread, which would hang a
    render thread that the main thread waits for."""
    half = 20.5 * view.mapUnitsPerPixel()
    settings = QgsMapSettings()
    settings.setLayers(layers)
    settings.setDestinationCrs(QgsProject.instance().crs())
    settings.setOutputDpi(view.outputDpi())
    settings.setExtent(QgsRectangle(point.x() - half, point.y() - half, point.x() + half, point.y() + half))
    settings.setOutputSize(QSize(41, 41))
    context = QgsExpressionContext()
    context.appendScope(QgsExpressionContextUtils.globalScope())
    context.appendScope(QgsExpressionContextUtils.projectScope(QgsProject.instance()))
    context.appendScope(QgsExpressionContextUtils.mapSettingsScope(settings))      # its scale, once set above
    settings.setExpressionContext(context)
    # The image QgsMapRendererSequentialJob makes, drawn into in this thread.
    image = QImage(settings.deviceOutputSize(), settings.outputImageFormat())
    image.setDevicePixelRatio(settings.devicePixelRatio())
    image.setDotsPerMeterX(int(1000 * settings.outputDpi() / 25.4))
    image.setDotsPerMeterY(int(1000 * settings.outputDpi() / 25.4))
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        QgsMapRendererCustomPainterJob(settings, painter).renderSynchronously()
    finally:
        painter.end()
    return image


def _hides(drawn, above, below, point, view):
    """Whether ``above`` hides ``below`` at ``point`` on the map, which draws ``drawn`` (top first): ``below`` shows
    there on its own, and drawn with ``above`` in the map's order it changes nothing."""
    pair = [layer for layer in drawn if layer.id() in (above.id(), below.id())]
    shows = _drawn(point, [below], view) != _drawn(point, [], view)
    return len(pair) == 2 and shows and _drawn(point, pair, view) == _drawn(point, [above], view)


def _ticked(root, layer):
    """Whether the Layers panel ticks ``layer`` and every group above it, so that QGIS draws it."""
    node = root.findLayer(layer.id())
    return node is not None and node.isVisible()


def _import(record, held, answers, paths):
    """Plugins > FiberQ > Import interchange bundle…, the bundle just written."""
    project = QgsProject.instance()
    plugin = held["plugin"]
    answers.open_path = paths["bundle"]
    known = set(project.mapLayers())
    mark, shown = _marks(held, answers)
    asked = len(answers.dialogs)
    plugin.import_interchange_bundle()
    added = [layer for layer_id, layer in project.mapLayers().items() if layer_id not in known]
    plugin._on_layers_added(added)                       # connected to layersAdded
    layers = [layer for layer in project.mapLayers().values() if isinstance(layer, QgsVectorLayer)]
    counts = {layer.name(): layer.featureCount() for layer in project.mapLayers().values()}
    # What the map draws, top first: the ticked layers, in QGIS's drawing order (a custom layer order, if one is set).
    root = project.layerTreeRoot()
    drawn = [layer for layer in root.layerOrder() if _ticked(root, layer)]
    order = [layer.name() for layer in drawn]
    areas = QgsGeometry.unaryUnion([feature.geometry() for feature in _layer("Service Area").getFeatures()])
    point = _layer("TO").geometryType()
    area_layer, poles = _layer("Service Area"), _layer("Poles")
    fill = area_layer.renderer().symbol()
    record["import"] = {
        "dialogs": [{k: v for k, v in d.items() if k != "answer"} for d in answers.dialogs[asked:]],
        "pushed": _pushed_since(held, mark),
        "said": answers.said[shown:],
        "crs": project.crs().authid(),
        "ellipsoid": project.ellipsoid(),
        "counts": counts,
        "layers": len(counts),
        "features": sum(counts.values()),
        "providers": sorted({layer.providerType() for layer in project.mapLayers().values()}),
        # What the map shows: FiberQ's categories and labels, and which layer QGIS draws above which.
        "categorized": sorted(layer.name() for layer in layers
                              if layer.renderer() is not None and layer.renderer().type() == "categorizedSymbol"),
        "labelled": sorted(layer.name() for layer in layers if layer.labelsEnabled()),
        # What the service areas cover: the layers QGIS draws below them, their fill (the layer's opacity, the
        # symbol's, its colour's alpha and whether its brush is solid), for each other layer how many of its features
        # lie inside them, of how many, and the poles they hide at the canvas's scale, each judged in a small window
        # around it (see _drawn): each pole shows on its own and, drawn with them in the map's order, changes nothing.
        "below_service_areas": order[order.index("Service Area") + 1:] if "Service Area" in order else [],
        "service_area_fill": [_layer("Service Area").opacity(), fill.opacity(), fill.color().alpha(),
                              fill.symbolLayer(0).brushStyle() == Qt.BrushStyle.SolidPattern],
        "inside_service_areas": {layer.name(): [sum(1 for f in layer.getFeatures() if areas.contains(f.geometry())),
                                                layer.featureCount()]
                                 for layer in layers if layer.name() != "Service Area"},
        "point_layers": sorted(layer.name() for layer in layers if layer.geometryType() == point),
        "poles_hidden": sum(_hides(drawn, area_layer, poles, f.geometry().asPoint(),
                                   held["iface"].mapCanvas().mapSettings()) for f in poles.getFeatures()),
    }


@pytest.fixture(scope="module")
def tutorial(qgis_app, qgis_canvas, tmp_path_factory):
    """The tutorial, done once for the module: the ``Chain`` with its record.

    QGIS's project is emptied after the last step whatever failed; the validation panel and the map canvas
    are deleted; the patched dialogs and QGIS's global iface are put back. Only then is the chain handed over.
    In record mode the record is written first.
    """
    import qgis.utils

    folder = tmp_path_factory.mktemp("tutorial")
    for name in DATA_FILES:
        shutil.copyfile(DATA / name, folder / name)
    paths = {"qgz": str(folder / "tutorial.qgz"), "gpkg": str(folder / "tutorial.gpkg"),
             "child": str(tmp_path_factory.mktemp("tutorial_child"))}
    walk = Chain()
    canvas = QgsMapCanvas()
    held = {}
    try:
        with canvas_not_rendering(qgis_canvas), pytest.MonkeyPatch.context() as mp:
            canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:32634"))
            canvas.resize(*CANVAS_SIZE)
            canvas.show()
            iface = held["iface"] = TutorialIface(canvas)
            mp.setattr(qgis.utils, "iface", iface)
            answers = Answers(mp, str(folder))
            held["plugin"] = wired_plugin(iface)
            try:
                walk.run("open", _open, held, answers, paths)
                walk.run("look", _look, held, answers)
                walk.run("validate", _validate, held, answers, "validate")
                walk.run("recalculate", _recalculate, held, answers)
                walk.run("select", _select, held, answers)
                walk.run("lay", _lay, held, answers)
                walk.run("slacks", _slacks, held, answers)
                walk.run("revalidate", _validate, held, answers, "revalidate")
                walk.run("report", _report, held, answers, paths)
                walk.run("bom", _bom, held, answers)
                walk.run("schematic", _schematic, held, answers, paths)
                walk.run("export", _export, held, answers, paths)
                walk.run("new", _new, held, answers, paths)
                walk.run("import", _import, held, answers, paths)
                walk.run("imported", _validate, held, answers, "imported")
            finally:
                for dock in held["iface"].docks:
                    dock.close()
                    dock.deleteLater()
                QgsProject.instance().clear()
    finally:
        canvas.hide()
        canvas.deleteLater()
        held.clear()
        gc.collect()                                     # the cable dialog FiberQ built sits in a reference cycle
        QCoreApplication.processEvents()
        # Outside an event loop, processEvents() leaves what deleteLater() scheduled: deliver it here.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    target = os.environ.get(RECORD_ENV)
    if target:
        # The whole text first: a failure while writing leaves no half a file.
        written = json.dumps({"record": walk.record, "failure": walk.failure}, indent=2, sort_keys=True,
                             ensure_ascii=False)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(written)
    yield walk


# ---------------------------------------------------------------------------
# What the tutorial says the reader will see. Each quoted text is in docs/tutorial.md too.
# ---------------------------------------------------------------------------

#: The neighbourhood as it opens: the 24 layers and their features (the README's table).
COUNTS = {
    "Objects": 8, "Route": 13, "Manholes": 5, "Poles": 5, "Joint Closures": 1, "ODF": 1, "Patch panel": 1, "TB": 1,
    "OTB": 1, "Outdoor OTB": 1, "Indoor OTB": 1, "Pole OTB": 1, "TO": 2, "Indoor TO": 1, "Outdoor TO": 4,
    "Pole TO": 1, "Joint Closure TO": 1, "PE pipes": 5, "Transition pipes": 1, "Underground cables": 10,
    "Aerial cables": 3, "Optical slacks": 3, "Fiber break": 1, "Service Area": 3,
}
CLASSES = [["Backbone", "glavni", "#003399"], ["Distribution", "distributivni", "#cc0000"],
           ["Drop", "razvodni", "#a52a2a"]]

FOUND = "0 error(s), 1 warning(s), 0 info"
D3_MESSAGE = "Stored duzina_m (360.13) does not match the drawn geometry (320.13)"
ASK_TITLE, ASK_TEXT = "Recalculate lengths", "Recalculate stored lengths?"
ASK_COUNT = "1 feature(s) will have their stored length rewritten from the drawn geometry."
ASK_LAYERS = "Underground cables: 1"
ASK_LARGEST = "Largest change: duzina_m 360.13 -> 320.13 on Underground cables"
RECALCULATED = "Recalculated lengths on 1 feature(s)."
CLEAN = "Validation found no issues (15 rules, 24 layers)."
LAID = "Cable has been laid along the route!"
SLACKS = "Created 2 slacks."
PANEL_CLEAN = "No issues found — 15 rules ran over 24 layers, 77 features."
REPORT_NAME = "tutorial-validation.html"
SAVED = "Saved HTML report to tutorial-validation.html"
VERDICT = "No errors — project is structurally sound"
BOM_SUMMARY = ("Total length of lines: 3261.790 m", "Total slack (reserves): 90.000 m", "Line + slack: 3351.790 m",
               "Total number of point elements: 33")
BUNDLE_NAME = "FiberQ_bundle.gpkg"
WROTE = "Wrote FiberQ_bundle.gpkg — 24 layer(s), 77 feature(s), 4 side-car row(s)"
IMPORTED = "Imported FiberQ_bundle.gpkg — 24 layer(s), 77 feature(s)"

#: The new drop: its route in local metres, and its length on the ground, 42 m of grid over UTM's scale factor.
DROP_VERTICES = [[480.0, 0.0], [450.0, 0.0], [450.0, 12.0]]
DROP_M = 42.016807

#: The QGIS that saved the project, and the hint the message bar shows when Smart selection starts.
SAVED_BY = "3.44.15"
SMART_HINT = "Click on the elements to select/deselect them. Selections on other layers are not touched."

#: What each step of docs/tutorial.md says, by step: the texts above that it quotes, and the counts, lengths and
#: names it gives in its own words. Each must be in its own step, so a step that says something else fails even
#: while another step still says the right thing.
QUOTED = {
    2: ("open `tutorial.qgz`", "a central office on the left", "Station Road running east near the bottom of the map",
        "two streets branching off it to the north, Linden Street on the left and Mill Lane on the right",
        "seven buildings", "The map labels the network, not the streets",
        "24 layers, which hold 74 features", "EPSG:32634", "saved by QGIS %s" % SAVED_BY),
    3: ("**Optical relations management**", "one optical relation, Linden Street, of category Local",
        "two cables show Linden Street in the column Relation", "ID 2, Name Linden Street and M 1",
        "the cable from JC 1 to Outdoor OTB 1", "its **Edit**", "**Latent elements - editing**",
        "its two ends, JC 1 and Outdoor OTB 1, marked NO", "between them TB 1, marked YES",
        "From FiberQ 1.8.0 the window leaves out the cable's own two ends.", "**Cancel**, then **Close**"),
    4: ("**FiberQ validation**", "with one finding: Warning, rule D3, layer Underground cables, feature 4",
        D3_MESSAGE, FOUND, "The cable from JC 1 to OTB 1"),
    5: (ASK_TEXT, ASK_COUNT, ASK_LAYERS, ASK_LARGEST, "Click **Yes**", RECALCULATED, CLEAN),
    6: ("A new customer at Station Road 24", "its termination outlet, TO 2, has no cable yet",
        'a label "82 m" near it, if your map shows one, belongs to the drop to TO 1',
        "OTB 1, at the east end of Station Road", "the middle of OTB 1's blue circle",
        "TO 2's green triangle halfway between its tip and its base", "OTB 1 and TO 2 selected"),
    7: ("**Cable parameters**", "**Cable class**", "**Number of tubes** to 1 and **Fibers per tube** to 2",
        "Total fibers** shows 2, and click OK", LAID, "30 m west along Station Road and 12 m north to Station Road 24",
        '"42 m"', '"Optical 2f"'),
    8: ("along Station Road it lies on two other cables", SLACKS, '"82 m"', "42 m of cable and 40 m of slack",
        "a 20 m loop at each end"),
    9: ("**Re-run**", CLEAN, PANEL_CLEAN, "**Export report…**", "`%s`" % REPORT_NAME, SAVED, VERDICT),
    10: ("**By Layers**", "11 elements, 1221.731 m of cable and 90.000 m of slack", "**Summary**", *BOM_SUMMARY),
    11: ("24 named nodes and 20 lines: 14 cables", "6 ducts, dashed", "labelled 42.0 m", "The five poles",
         "Pole POLE"),
    12: ("`%s`" % BUNDLE_NAME, "**GeoPackage bundle**", WROTE,
         "The four side-car rows carry the optical relation, its two cables and the pass-through element"),
    13: ("already saved in `tutorial.gpkg`", "the window opens in your home folder", "`%s`" % BUNDLE_NAME, IMPORTED,
         "EPSG:32634", "the cables come back in FiberQ's colours and with their labels",
         "the other layers in QGIS's default colours and without labels",
         "The import draws the service areas above most other layers",
         "they cover the customers' buildings, the poles, the aerial cables and most other elements inside them",
         "untick **Service Area** in the Layers panel to see the poles and the aerial cables", CLEAN),
}

#: The toolbar buttons and menu entries the tutorial names: where the initGui golden file has each, and the steps
#: that name it.
CONTROLS = (
    ("FiberQ Toolbar", "Relations", (3,)),
    ("FiberQ Toolbar", "List of latent elements", (3,)),
    ("FiberQ Toolbar", "Validate project", (4, 13)),
    ("Plugins > FiberQ", "Recalculate lengths…", (5,)),
    ("FiberQ Toolbar > Selection", "Clear selection", (6, 8)),
    ("FiberQ Toolbar > Selection", "Smart selection (Multiple Layers)", (6,)),
    ("FiberQ Toolbar > Cable laying > Underground", "Drop", (7,)),
    ("FiberQ Toolbar > Optical slacks", "Generate terminal slacks at the ends of selected cables", (8,)),
    ("FiberQ Toolbar", "BOM report (XLSX/CSV)", (10,)),
    ("FiberQ Toolbar", "Optical schematic view", (11,)),
    ("Plugins > FiberQ", "Export interchange bundle…", (12,)),
    ("Plugins > FiberQ", "Import interchange bundle…", (13,)),
)

#: The user guide's sections the tutorial cites, "(user guide, 6.1)": the step that cites each one (0 is the
#: introduction) and a word of its heading.
CITED = {"1.3": (0, "What appears"), "2.2": (13, "temporary layers"), "4.3": (11, "Poles"), "6.1": (10, "BOM report")}


def test_the_project_opens_as_the_tutorial_says(tutorial):
    seen = tutorial.reached("open")["open"]
    assert seen["counts"] == COUNTS
    assert (seen["layers"], seen["features"], seen["invalid"]) == (24, 74, [])
    assert (seen["crs"], seen["ellipsoid"], seen["schema_version"]) == ("EPSG:32634", "EPSG:7030", "1.0")
    assert seen["title"] == "FiberQ tutorial neighbourhood"
    assert seen["saved_by"].startswith(SAVED_BY + "-"), seen["saved_by"]
    # What QGIS reports while loading the layers: a missing font, say (on the desktop, a warning for each layer).
    # QGIS reports a missing label font here on every leg, except a label in the application font, which it does
    # not check: offscreen that is DejaVu LGC Sans on the QGIS 3 legs and Sans Serif on the QGIS 4 legs.
    assert seen["loading"] == [], seen["loading"]
    # "a central office ... and seven buildings with their customers"
    assert "Central office" in seen["objects"] and len(seen["objects"]) == 8, seen["objects"]
    # "a central office on the left": west of every other building, in the left quarter of the map
    view, buildings = seen["view"], dict(seen["buildings"])
    west = buildings.pop("Central office")[2]
    assert west < min(box[0] for box in buildings.values()) and west < view[0] + (view[2] - view[0]) / 4
    # "Station Road running east near the bottom of the map, two streets branching off it to the north, Linden
    # Street on the left and Mill Lane on the right": the routes that are not a building's entry or drop, or a
    # riser, are the three streets; Linden Street leaves Station Road northwards, and so does Mill Lane, by its riser.
    # Each route from its west end, or from its south end where it runs north, whichever way it was drawn.
    routes = {name: min(vertices, vertices[::-1]) for name, vertices in seen["routes"]}
    assert sorted(name for name in routes if not name.endswith((" entry", " riser", " drop"))) == [
        "Linden Street", "Mill Lane", "Station Road"], sorted(routes)
    road = routes["Station Road"]
    assert {y for _x, y in road} == {0.0} and [x for x, _y in road] == sorted(x for x, _y in road), road
    assert 0.0 - view[1] < (view[3] - view[1]) / 3, view                 # in the bottom third of the map
    for street, start in (("Linden Street", routes["Linden Street"][0]), ("Mill Lane", routes["Mill Lane riser"][0])):
        vertices = ([] if street == "Linden Street" else routes["Mill Lane riser"][:-1]) + routes[street]
        joined = street == "Linden Street" or routes["Mill Lane riser"][-1] == routes[street][0]
        assert start in road and joined, (street, routes["Mill Lane riser"], vertices)
        assert {x for x, _y in vertices} == {start[0]} and [y for _x, y in vertices] == sorted(
            {y for _x, y in vertices}), (street, vertices)                # straight north, each vertex once
    assert routes["Linden Street"][0][0] < routes["Mill Lane"][0][0]
    # step 6: "OTB 1, at the east end of Station Road"; "A new customer at Station Road 24 ...: its termination
    # outlet, TO 2"; step 7: "... and 12 m north to Station Road 24"
    assert seen["elements"]["OTB 1"] == road[-1] == list(OTB_1), (seen["elements"], road)
    assert seen["elements"]["TO 2"] == list(TO_2), seen["elements"]
    assert seen["to_2_building"] == ["Station Road 24"], seen["to_2_building"]
    # "The map labels the network, not the streets"
    assert "Route" not in seen["labelled"] and {"Underground cables", "TO", "OTB"} <= set(seen["labelled"])
    # step 6: 'a label "82 m" near it, if your map shows one, belongs to the drop to TO 1'
    assert seen["cable_labels"]["OTB 1 - TO 1"] == "82 m\nOptical 2f"
    # "You will see a small neighbourhood": the map opens on the project's default view, which holds every feature.
    # The canvas keeps that view's width, from 80 m west of the origin to 520 m east of it.
    assert seen["view_shows_everything"], (seen["view"], seen["everything"])
    assert seen["view"][0::2] == [-80.0, 520.0], seen["view"]
    assert (seen["pushed"], seen["said"]) == ([], []), "opening the project says something the tutorial does not"


def test_looking_around_shows_the_relation_and_the_pass_through_element(tutorial):
    seen = tutorial.reached("look")["look"]
    for style in (seen["underground_style"], seen["aerial_style"]):
        assert style["kind"] == "QgsCategorizedSymbolRenderer"
        assert [row[:3] for row in style["classes"]] == CLASSES
    assert {row[3] for row in seen["underground_style"]["classes"]} == {"dash"}
    assert {row[3] for row in seen["aerial_style"]["classes"]} == {"solid"}
    assert seen["relations_title"] == "Optical relations management"
    assert seen["relations_headers"] == ["Cable", "Layer", "Relation"]
    assert seen["relations"] == [["Linden Street", "Local"]]
    assert seen["relation_cables"] == [["Optical Distribution", "Underground cables", "Linden Street"]] * 2
    assert seen["latent_title"] == "List of latent elements"
    assert seen["latent_headers"] == ["", "ID", "Name", "M", "SM", "Edit"]
    assert seen["latent_buttons"] == ["Edit", "Close"]
    assert [row for row in seen["latent"] if row[2] != "0"] == [["2", "Linden Street", "1", "0", True]]
    assert [row[:2] for row in seen["latent"] if row[1]] == [["2", "Linden Street"], ["5", "Linden Street"]]
    # The row's Edit button opens one window: the elements along the cable, without its own two ends (FiberQ 1.7.0
    # listed them, marked NO), and the terminal box it passes uncut marked YES.
    assert [(e["windows"], e["title"], e["od"], e["do"], e["elements"], e["buttons"]) for e in seen["latent_edit"]] == [
        (1, "Latent elements - editing", "JC 1", "Outdoor OTB 1", [["1", "TB 1", "YES"]], ["Save", "Cancel"])]
    assert (seen["pushed"], seen["said"]) == ([], [])


def test_validation_finds_the_planted_fault(tutorial):
    seen = tutorial.reached("validate")["validate"]
    assert seen["pushed"] == [["pushInfo", FOUND]]
    assert (seen["panel_title"], seen["panel_buttons"]) == ("FiberQ validation", ["Re-run", "Export report…"])
    assert seen["panel_summary"] == FOUND
    assert seen["rows"] == [["Warning", "D3", "Underground cables", "4", D3_MESSAGE]]
    assert seen["where"] == [["D3", True]], "a double-click on the finding has nowhere to go"
    assert (seen["rules"], seen["layers"], seen["features"], seen["rule_errors"]) == (15, 24, 74, [])


def test_recalculating_lengths_fixes_it_and_validates_again(tutorial):
    seen = tutorial.reached("recalculate")["recalculate"]
    # "Click **Yes**": the question has a Yes button
    assert seen["asked"] == [{"title": ASK_TITLE, "text": ASK_TEXT,
                              "informative": "\n".join([ASK_COUNT, "", "  " + ASK_LAYERS, "", ASK_LARGEST]),
                              "yes": True}]
    assert seen["pushed"] == [["pushSuccess", RECALCULATED], ["pushSuccess", CLEAN]]
    assert seen["said"] == []
    cable = seen["cable"]
    assert (cable["fid"], cable["naziv"]) == (4, "JC 1 - OTB 1")
    assert cable["before"] == {"duzina_m": 360.128, "slack_m": 0.0, "total_len_m": 360.128}
    for field in ("duzina_m", "total_len_m"):
        assert cable["after"][field] == pytest.approx(320.128, abs=1e-3)
    assert seen["rows"] == []
    assert seen["panel_summary"] == "No issues found — 15 rules ran over 24 layers, 74 features."


def test_smart_selection_picks_the_two_ends(tutorial):
    seen = tutorial.reached("select")["select"]
    assert seen["selected"] == [["OTB", 1, "OTB 1"], ["TO", 2, "TO 2"]]
    assert seen["tool_left"] is False, "Esc does not end Smart selection"
    assert (seen["pushed"], seen["said"]) == ([["pushInfo", SMART_HINT]], [])
    # "the middle of OTB 1's blue circle", "TO 2's green triangle halfway between its tip and its base": FiberQ's
    # icons, each centred on its element's point, where the clicks above land.
    assert seen["icons"] == {"OTB": [["map_otb.svg", "1,1", "0,0"]], "TO": [["map_place_to.svg", "1,1", "0,0"]]}
    shape, fill, points, centre = _first_shape(ICONS / "map_otb.svg")
    assert (shape, fill, points) == ("circle", "#2563eb", [centre])                      # blue, centred
    shape, fill, points, centre = _first_shape(ICONS / "map_place_to.svg")
    assert (shape, fill, len(points)) == ("polygon", "#16a34a", 3)                        # a green triangle
    heights = [y for _x, y in points]
    widths = [x for x, _y in points]
    # its point: halfway between its tip and its base, halfway across it, and on the line through its tip
    assert ((min(widths) + max(widths)) / 2, (min(heights) + max(heights)) / 2) == centre, (points, centre)
    tip = min(points, key=lambda point: point[1])                                         # it points up
    assert tip[0] == centre[0], (points, centre)


def test_the_drop_is_laid_along_the_route(tutorial):
    record = tutorial.reached("lay")
    seen = record["lay"]
    assert len(seen["picked"]) == 1, ("Cable parameters opened %d times" % len(seen["picked"]), seen["said"],
                                      seen["pushed"])
    [shown] = seen["picked"]
    assert "error" not in shown, shown.get("error")                                      # the reader's own error
    assert "OK" in shown["buttons"], shown["buttons"]                                    # "and click OK"
    assert shown["accepted"], "clicking OK does not accept Cable parameters: %s" % shown["buttons"]
    assert seen["said"] == [LAID]
    assert seen["pushed"] == []
    assert (shown["title"], shown["route_type"], shown["class"], shown["type"]) == (
        "Cable parameters", "Underground", "Drop", "Optical")
    assert (shown["total_fibers"], shown["fibers"]) == ("2", 2)
    named = ["Cable class:", "Number of tubes:", "Fibers per tube:", "Total fibers:"]
    assert [label for label in shown["labels"] if label in named] == named
    assert seen["count"] == 11
    # step 8: "along Station Road it lies on two other cables", and none lies on its stretch north to TO 2
    assert [len(names) for names in seen["lying_on"]] == [2, 0], seen["lying_on"]
    [drop] = seen["new"]
    assert (drop["od"], drop["do"], drop["vertices"]) == ("OTB 1", "TO 2", DROP_VERTICES)
    # step 7: "30 m west along Station Road": its first stretch joins two neighbouring vertices of Station Road
    road = dict(record["open"]["routes"])["Station Road"]
    assert abs(road.index(DROP_VERTICES[0]) - road.index(DROP_VERTICES[1])) == 1, road
    assert (drop["tip"], drop["podtip"], drop["cable_laying"], drop["stanje_kabla"]) == (
        "Optical", "razvodni", "Podzemno", "Projektovano")
    assert (drop["broj_cevcica"], drop["fibers_per_tube"], drop["broj_vlakana"], drop["total_fibers"]) == (1, 2, 2, 2)
    assert drop["duzina_m"] == pytest.approx(DROP_M, abs=1e-6)
    assert drop["ground"] == pytest.approx(DROP_M, abs=1e-6)
    assert (drop["slack_m"], drop["total_len_m"]) == (0.0, drop["duzina_m"])
    assert drop["label"] == "42 m\nOptical 2f"
    drawn = {row[1]: row[2:] for row in drop["style"]["classes"]}
    assert drawn["razvodni"] == ["#a52a2a", "dash"], "the drop is not drawn brown and dashed"


def test_terminal_slacks_add_a_loop_at_each_end(tutorial):
    seen = tutorial.reached("slacks")["slacks"]
    assert seen["said"] == [SLACKS]
    assert seen["pushed"] == []
    assert seen["count"] == 5
    assert seen["new"] == [["do", "Terminal", 20.0, "OKNO", [450.0, 12.0]],
                           ["od", "Terminal", 20.0, "OKNO", [480.0, 0.0]]]
    cable = seen["cable"]
    assert cable["slack_m"] == 40.0
    assert cable["total_len_m"] == pytest.approx(DROP_M + 40.0, abs=1e-6)
    assert cable["label"] == "82 m\nOptical 2f"


def test_the_design_validates_clean_and_the_report_says_so(tutorial):
    seen = tutorial.reached("report")
    again = seen["revalidate"]
    assert again["pushed"] == [["pushSuccess", CLEAN]]
    assert (again["panel_summary"], again["rows"]) == (PANEL_CLEAN, [])
    report = seen["report"]
    assert [(d["caption"], d["suggested"], d["types"][0]) for d in report["dialogs"]] == [
        ("Export validation report", REPORT_NAME, "HTML (*.html)")]
    assert report["pushed"] == [["pushSuccess", SAVED]]
    assert (report["written"], report["exists"]) == (REPORT_NAME, True)
    assert report["verdict"] == VERDICT


def test_the_bill_of_materials(tutorial):
    seen = tutorial.reached("bom")["bom"]
    [window] = seen["windows"]
    assert (window["title"], window["tabs"]) == ("BOM report (XLSX/CSV)", ["By Layers", "Summary"])
    lines = [line.replace("<b>", "").replace("</b>", "").strip() for line in window["summary"].split("<br>")]
    assert lines == ["Total"] + list(BOM_SUMMARY)
    rows = {row[0]: row[1:] for row in window["rows"]}
    kind, number, length, slack, total = rows["Underground cables"]
    assert (kind, number, "%.3f" % length, "%.3f" % slack, "%.3f" % total) == (
        "Line", 11, "1221.731", "90.000", "1311.731")
    assert sorted(rows) == sorted(name for name in COUNTS if name not in ("Objects", "Service Area"))
    assert window["notes"] == {"skipped_layers": [], "unmeasured": 0, "unreadable_slack": 0}


def test_the_schematic_draws_the_drop(tutorial):
    seen = tutorial.reached("schematic")["schematic"]
    assert (seen["read"], seen["opened"], seen["errors"], seen["said"]) == (True, True, [], []), seen
    assert seen["shown"] is True
    assert (len(seen["nodes"]), seen["ellipses"], seen["paths"], seen["dashed"]) == (24, 24, 20, 6)
    cables = [edge for edge in seen["edges"] if not edge[4]]
    assert len(cables) == 14 and len(seen["edges"]) == 20
    assert ["OTB 1", "TO 2", round(DROP_M, 3), "razvodni", False] in seen["edges"]
    # "14 cables, each labelled with its length": each its own (TB 1 - Outdoor TO 3 also measures 42.0 m)
    lengths = sorted(text for text in seen["texts"] if text.endswith(" m") and not text.startswith("Ø"))
    assert lengths == sorted("%s m" % round(edge[2], 1) for edge in cables), (
        "not every cable is labelled with its own length")
    # ... and each length by its own cable's line, at the vertex its label is anchored to: "Your drop links OTB 1
    # and TO 2, labelled 42.0 m"
    assert seen["edge_labels"] == sorted([e[0], e[1], "%s m" % round(e[2], 1)] for e in cables), seen["edge_labels"]
    assert seen["nodes"].count("Pole POLE") == 1 and not [n for n in seen["nodes"] if n.startswith("P ")]


def test_the_bundle_carries_the_whole_design(tutorial):
    seen = tutorial.reached("export")["export"]
    assert [(d["caption"], d["suggested"], d["suggested_folder"], d["types"][0]) for d in seen["dialogs"]] == [
        ("Export FiberQ interchange bundle", BUNDLE_NAME, True, "GeoPackage bundle (*.gpkg)")]
    assert seen["pushed"] == [["pushSuccess", WROTE]]
    assert (seen["crs_epsg"], seen["schema_version"]) == ("32634", "1.0")
    assert {name: count for name, count in seen["sidecar"].items() if count} == {
        "fq_relation": 1, "fq_relation_member": 2, "fq_path_stop": 1}


def test_the_bundle_opens_in_a_new_project_and_validates_clean(tutorial):
    seen = tutorial.reached("imported")
    # "the changes are already saved in tutorial.gpkg": 74 features, the drop and its two slacks
    assert seen["new"] == {"layers": 0, "crs": NEW_PROJECT_CRS, "ellipsoid": NEW_PROJECT_ELLIPSOID, "unsaved": [],
                           "stored": {"tables": 24, "features": 77}}
    imported = seen["import"]
    # "go to the tutorial folder (the window opens in your home folder)": the new project has no file yet
    assert [(d["caption"], d["home"]) for d in imported["dialogs"]] == [("Import FiberQ interchange bundle", True)]
    assert imported["pushed"] == [["pushSuccess", IMPORTED]]
    assert (imported["crs"], imported["layers"], imported["features"], imported["providers"]) == (
        "EPSG:32634", 24, 77, ["memory"])
    # "the cables come back in FiberQ's colours and with their labels, the other layers in QGIS's default colours
    # and without labels"
    assert imported["categorized"] == imported["labelled"] == ["Aerial cables", "Underground cables"]
    # "The import draws the service areas above most other layers, so they cover the customers' buildings, the
    # poles, the aerial cables and most other elements inside them": an opaque fill, above more than half of the
    # other layers, these three among them; every building but the central office, every pole and every aerial
    # cable inside them, every pole hidden at the canvas's scale; and of the other elements inside them, more on
    # the layers below them than above.
    below, inside = imported["below_service_areas"], imported["inside_service_areas"]
    assert imported["service_area_fill"] == [1.0, 1.0, 255, True], imported["service_area_fill"]
    assert len(below) > (imported["layers"] - 1) / 2 and {"Objects", "Poles", "Aerial cables"} <= set(below), below
    assert (inside["Objects"], inside["Poles"], inside["Aerial cables"]) == ([7, 8], [5, 5], [3, 3]), inside
    assert imported["poles_hidden"] == 5, imported["poles_hidden"]
    elements = [name for name in imported["point_layers"] if name != "Poles"]
    hidden = sum(inside[name][0] for name in elements if name in below)
    assert hidden > sum(inside[name][0] for name in elements if name not in below), (below, inside)
    after = seen["imported"]
    assert after["pushed"] == [["pushSuccess", CLEAN]]
    assert after["rows"] == []


def _first_shape(path):
    """An SVG icon's first shape: its kind, its fill, its points (a polygon's corners, a circle's centre) and the
    icon's middle."""
    root = ElementTree.parse(str(path)).getroot()
    shape = next(iter(root))
    points = [tuple(float(v) for v in pair.split(",")) for pair in (shape.get("points") or "").split()]
    if shape.get("cx") is not None:                                     # a circle: its centre
        points = [(float(shape.get("cx")), float(shape.get("cy")))]
    left, top, width, height = (float(v) for v in root.get("viewBox").split())
    return shape.tag.rsplit("}", 1)[-1], shape.get("fill"), points, (left + width / 2, top + height / 2)


def _flat(text):
    return " ".join(text.split())


def _steps(text):
    """docs/tutorial.md's numbered steps, by number, each flattened: from its "**n. " to the next step's. The text
    before step 1 is step 0."""
    parts = re.split(r"\*\*(\d+)\. ", _flat(text))
    steps = {int(number): body for number, body in zip(parts[1::2], parts[2::2])}
    steps[0] = parts[0]
    return steps


def test_the_tutorial_quotes_what_the_steps_show():
    """Each step of docs/tutorial.md says the texts above that belong to it, as the steps show them (whitespace
    aside), and cites the user guide's sections CITED gives it, each the section it means."""
    steps = _steps(TUTORIAL.read_text(encoding="utf-8"))
    missing = ["step %d: %s" % (number, quote) for number, quotes in QUOTED.items() for quote in quotes
               if _flat(quote) not in steps.get(number, "")]
    assert missing == [], "docs/tutorial.md no longer says: %s" % missing
    cites = {number: re.findall(r"\(user guide, (\d+\.\d+)\)", body) for number, body in steps.items()}
    expected = {number: [] for number in steps}
    for section, (number, _word) in CITED.items():
        expected[number].append(section)
    assert cites == expected, "docs/tutorial.md cites the user guide's sections in these steps: %s" % {
        number: found for number, found in cites.items() if found}
    headings = dict(re.findall(r"^### (\d+\.\d+) (.+)$", (REPO / "docs" / "user-guide.md").read_text(encoding="utf-8"),
                               re.M))
    wrong = {section: headings.get(section) for section, (_number, word) in CITED.items()
             if word not in (headings.get(section) or "")}
    assert wrong == {}, "the user guide's sections are now: %s" % wrong


def _way(path, label):
    """How the tutorial writes the way to a control: **Selection → Clear selection**, **Relations**."""
    parts = path.split(" > ")
    return "**" + " → ".join((parts[1:] if parts[0] == "FiberQ Toolbar" else parts) + [label]) + "**"


def test_the_tutorial_names_fiberq_s_controls_where_the_plugin_has_them():
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    containers = {container["path"]: container for container in golden["containers"]}
    missing = [f"{path} > {label}" for path, label, _ in CONTROLS
               if label not in {entry.get("text") for entry in containers.get(path, {}).get("entries", [])}]
    assert missing == [], "the initGui golden file has no " + "; ".join(missing)
    steps = _steps(TUTORIAL.read_text(encoding="utf-8"))
    unsaid = ["step %d: %s" % (number, _way(path, label)) for path, label, numbers in CONTROLS
              for number in numbers if _way(path, label) not in steps.get(number, "")]
    assert unsaid == [], "docs/tutorial.md no longer says: " + "; ".join(unsaid)
    # "After the language button and the label FiberQ, the toolbar shows icons only": the toolbar's first two entries
    # are those two and have no icon, and every other entry has one.
    entries = [entry for entry in containers["FiberQ Toolbar"]["entries"] if entry["kind"] != "separator"]
    assert [(entry["kind"], entry.get("tooltip") or entry.get("text")) for entry in entries
            if not entry.get("icon")] == [("submenu", "Interface language"), ("widget", "FiberQ")], entries[:3]
    assert [entry.get("icon") for entry in entries[:2]] == [None, None], entries[:2]
    assert "After the language button and the label FiberQ, the toolbar shows icons only" in steps[0]
    # The introduction names each toolbar button the steps use, and the name a button shows when the mouse is
    # held over it where that is not its text ("BOM report", after a restart in bold and with its shortcut).
    buttons = {path.split(" > ")[1] if " > " in path else label for path, label, _ in CONTROLS
               if path.startswith("FiberQ Toolbar")}
    toolbar = {entry.get("text") or entry.get("tooltip"): entry for entry in containers["FiberQ Toolbar"]["entries"]}
    unnamed = [button for button in sorted(buttons) if "**%s**" % button not in steps[0]]
    unnamed += ["%s (shows %s)" % (button, toolbar[button]["tooltip"]) for button in sorted(buttons)
                if toolbar[button].get("text") and toolbar[button]["tooltip"] != toolbar[button]["text"]
                and "reads %s, without" % toolbar[button]["tooltip"] not in steps[0]]  # noqa: W503
    assert unnamed == [], "the tutorial's introduction no longer names " + "; ".join(unnamed)


def test_the_tutorial_has_thirteen_steps():
    steps = [line.split(".", 1)[0] for line in TUTORIAL.read_text(encoding="utf-8").splitlines()
             if line.startswith("**") and line[2:3].isdigit()]
    assert steps == ["**%d" % n for n in range(1, 14)]
