"""The pictures of the user guide and the quickstart: docs/quickstart.md, done in the real QGIS desktop app.

tools/guide-screenshots.sh starts the QGIS 4.2 desktop of ci/legs twice, in one fresh profile, as the app stages
start it (ci/app-smoke.sh): first the install start of tests/app/smoke.py, which installs the zip of the committed
fiberq/ with QGIS's own Install from ZIP code; then tests/app/guide_start.py, which runs ``guide``, the start here,
through the app runner (tests/app/runner.py).

``guide`` does steps 2 to 11 of docs/quickstart.md as a person does them, through FiberQ's own buttons, drop-downs,
map tools and dialogs and QGIS's own Select Features tool, and checks much of what each step's "You will see" says,
step 1's toolbars included: a check that fails means that the quickstart no longer tells the truth. It does three
things otherwise: QGIS's own parts, such as the project's CRS, the click in the Layers panel and Project > Save, go
through QGIS's API; step 10's two saves, Export and PNG, are left out; and what the pictures show but no check reads,
such as the labels, the dashed lines and the schematic's link from ODF 1 to OTB 1, is left to the pictures (the
"Manhole placed: …" message is noted, not checked). On the way it takes the pictures of the two guides: for
docs/quickstart.md, the two toolbars (the window wide enough for every button), the map after each of steps 4 to 8,
the Layers panel, the validation panel, the BOM report and the optical schematic view; for docs/user-guide.md, five of
those (the two toolbars, the map after step 8, the BOM report and the schematic view), one dialog of each of steps 4
to 7 (Enter manhole details, Route type, the ODF's Element information and Cable parameters) and the FiberQ Settings
dialog. Last, for chapter 5 of the user guide, it opens a copy of the demo project of docs/samples/ (the folder
``APP_SAMPLES`` names), validates it, checks the counts that docs/samples/README.md promises and takes the picture of
its panel.

``picture(r, name, ...)`` takes the picture ``docs/images/<name>.png``: a screenshot labelled ``name``, then the note
"picture" with its name and, when only a part of the screenshot is wanted, the rectangle to cut, in the screenshot's
logical pixels. tools/guide_images.py reads the start's report.json, cuts each picture that has a rectangle, reduces
every picture and writes it into docs/images/. ``PICTURES`` lists every name, in the order the start takes them:
tests/test_user_guide_coverage.py checks that the guides show no picture that is not listed here, so that each one
can be taken again for the next release.

The main window is 1366 x 768 pixels, a laptop's screen, with the Browser panel hidden, so that the map and the
Layers panel fill it. The project is in WGS 84 / UTM zone 34N (metres); the four manholes stand 60 m apart on a line
from west to east. No new layer gets a colour at random, and a new line layer gets ``ROUTE_COLOUR``, so that the
colours are the same in every retake. Each r.wait_until() has a time limit, and so do the waits in the helpers of
tests/app/smoke.py that it uses; the map's rendering is waited for with QgsMapCanvas.waitWhileRendering(), which has
none, and each r.wait() in this file is a fixed pause of 150 to 500 ms after a click, a key, a resize or a window
opening (r.click_map() itself pauses 60 ms between moving the mouse and the click).
"""
import os
import shutil

import qgis.utils
from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsLineSymbol, QgsProject, QgsRectangle, QgsWkbTypes
from qgis.PyQt.QtCore import QPoint, QRect, Qt
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import (QCheckBox, QComboBox, QDockWidget, QFileDialog, QInputDialog, QLineEdit,
                                 QListWidget, QTableView, QTableWidget, QToolBar, QToolButton, QTreeView)

from app import smoke
from app.runner import layer_named, message_box, title_starts

#: The project: WGS 84 / UTM zone 34N (metres) and the WGS 84 ellipsoid, as step 2 of the quickstart sets them.
CRS = "EPSG:32634"
ELLIPSOID = "EPSG:7030"

#: The route's colour, "r,g,b,a". By default QGIS gives a new layer's symbol a colour at random, and FiberQ's route
#: style replaces it with a new default symbol, which QGIS also colours at random and the style keeps in that colour,
#: so step 2 sets the project's styles as Project > Properties > Styles does: Assign random colors to symbols turned
#: off, and the default line symbol in this colour, which the Route layer then gets.
ROUTE_COLOUR = "225,89,137,255"

#: The four manholes, MH 1 to MH 4 from west to east, 60 m apart; the extent the map is zoomed to, as (x min,
#: y min, x max, y max).
MANHOLES = ((500000.0, 4950050.0), (500060.0, 4950050.0), (500120.0, 4950050.0), (500180.0, 4950050.0))
VIEW = (499955.0, 4950000.0, 500225.0, 4950100.0)

#: The main window's place and size, and its width while the two toolbars are taken: the FiberQ Toolbar does not
#: fit in 1366 pixels. tools/guide-screenshots.sh gives Xvfb a screen of 2560 x 1440.
WINDOW = (0, 0, 1366, 768)
WIDE = 2500

#: The object names of FiberQ's two toolbars.
TOOLBAR = smoke.TOOLBAR
QUICK = "FiberQQuickToolbar"

#: Every picture the start takes, in order: docs/images/<name>.png.
PICTURES = (
    "toolbar-fiberq", "toolbar-quick", "manhole-details", "quickstart-manholes", "route-type", "quickstart-route",
    "element-information", "quickstart-elements", "cable-parameters", "quickstart-cable", "layers-panel",
    "quickstart-slacks", "quickstart-validation", "bom", "schematic", "settings", "validation-demo")

#: How many pixels of the map a map picture shows above and below the line of the four manholes.
BAND = 120

#: What validating docs/samples/demo_project.qgz finds, as docs/samples/README.md says.
DEMO_COUNTS = {"error": 4, "warning": 10, "info": 1}

#: The checks of the start, in the order it records them.
IDS = (
    "load.loaded", "load.from_zip", "load.deferred_migration_ran",
    "toolbars.whole", "toolbars.quick_shown",
    "project.saved", "project.crs", "project.ellipsoid", "project.extent",
    "auto_save.suggested", "auto_save.message",
    "manholes.auto_increment", "manholes.first", "manholes.zoomed_in", "manholes.features", "manholes.ids",
    "manholes.positions", "manholes.in_geopackage",
    "route.selected", "route.message", "route.features", "route.type", "route.vertices", "route.cleared",
    "place_odf.features", "place_odf.on_manhole", "place_odf.name",
    "place_otb.features", "place_otb.on_manhole", "place_otb.name",
    "cable.selected", "cable.message", "cable.features", "cable.ends", "cable.class",
    "slacks.selected", "slacks.message", "slacks.features", "slacks.lengths",
    "validate.ran", "validate.message", "validate.panel_shown",
    "bom.shown", "bom.rows", "schematic.shown", "settings.shown",
    "save.saved", "save.no_temporary_layers",
    "demo.opened", "demo.counts",
    "end.pictures", "end.no_python_lines", "end.windows")


# ---- helpers ------------------------------------------------------------------------------------------------------
def window(r, width=WINDOW[2]):
    """Put QGIS's main window where ``WINDOW`` says, ``width`` pixels wide, and wait until it is."""
    main_window = r.iface.mainWindow()
    main_window.move(WINDOW[0], WINDOW[1])
    main_window.resize(width, WINDOW[3])
    r.wait_until(lambda: main_window.width() == width, 3000, what="the main window %d px wide" % width)
    r.wait(300)


def cover(main_window, widgets):
    """The rectangle of the main window that the visible ``widgets`` cover, as [x, y, width, height]."""
    rect = QRect()
    for widget in widgets:
        if widget is None or not widget.isVisible():
            continue
        rect = rect.united(QRect(widget.mapTo(main_window, QPoint(0, 0)), widget.size()))
    return [rect.x(), rect.y(), rect.width(), rect.height()]


def picture(r, name, widget=None, region=(), crop=None):
    """Take the picture docs/images/<name>.png: ``widget`` alone (cut to ``crop``, [x, y, width, height] in the
    widget, when it is given), else the part of the main window that the visible widgets of ``region`` cover, else
    the whole main window with its dialogs."""
    if name not in PICTURES:
        raise ValueError("the picture %r is not in PICTURES" % name)
    if widget is not None:
        r.screenshot(name, widget=widget)
    else:
        if region:
            crop = cover(r.iface.mainWindow(), region)
        r.screenshot(name)
    r.note("picture", name=name, crop=crop)


def buttons_width(bar):
    """The width of what a toolbar shows, its handle to its last button: the last toolbar of a row is as wide as
    the room the row leaves it."""
    right = 0
    for button in bar.findChildren(QToolButton):
        if button.isVisible() and button.objectName() != "qt_toolbar_ext_button":
            right = max(right, button.geometry().right())
    return right + 4


def rows_bottom(panel):
    """How far down a panel shows anything: to the last row of its table or tree, and a margin below it."""
    views = [v for v in panel.findChildren(QTableView) + panel.findChildren(QTreeView) if v.isVisible()]
    if not views:
        return panel.height()
    view, model = views[0], views[0].model()
    if isinstance(view, QTreeView):
        index, last = model.index(0, 0), None
        while index.isValid():
            last, index = index, view.indexBelow(index)
    else:
        last = model.index(model.rowCount() - 1, 0) if model.rowCount() else None
    if last is None:
        return panel.height()
    bottom = view.viewport().mapTo(panel, QPoint(0, view.visualRect(last).bottom())).y()
    return min(panel.height(), bottom + 12)


def header_bottom(panel):
    """How far down a panel shows its table's column headers, and a strip of the table below them."""
    views = [v for v in panel.findChildren(QTableView) + panel.findChildren(QTreeView) if v.isVisible()]
    if not views:
        return panel.height()
    header = views[0].horizontalHeader() if isinstance(views[0], QTableView) else views[0].header()
    return min(panel.height(), header.mapTo(panel, QPoint(0, header.height())).y() + 30)


def map_band(r):
    """The band of the map around the line of the four manholes, ``BAND`` pixels above and below it, as the
    rectangle of the main window to cut: the rest of the map is empty."""
    viewport = r.iface.mapCanvas().viewport()
    line = r.map_to_pixel(MANHOLES[0]).y()
    top = viewport.mapTo(r.iface.mainWindow(), QPoint(0, max(0, line - BAND)))
    return [top.x(), top.y(), viewport.width(), min(2 * BAND, viewport.height())]


def escape(r):
    """Press Esc on the map, as a person does to end a map tool."""
    r.note("Esc on the map")
    QTest.keyClick(r.iface.mapCanvas(), Qt.Key.Key_Escape)
    r.wait(150)


def bar_text(r):
    """The text of the message bar's current message, or None."""
    item = r.iface.messageBar().currentItem()
    return item.text() if item is not None else None


def wait_bar(r, starts, timeout_ms=5000):
    """Wait until the message bar's current message starts with ``starts``; return its text."""
    r.wait_until(lambda: (bar_text(r) or "").startswith(starts), timeout_ms,
                 what="the message bar says %r" % starts)
    return bar_text(r)


def selected(names):
    """The number of selected features of each layer in ``names``, None for a layer that is not there."""
    counts = {}
    for name in names:
        layer = layer_named(name)
        counts[name] = layer.selectedFeatureCount() if layer is not None else None
    return counts


def answered(r, store, key):
    """An answer for ``r.expect()`` that keeps a message box's text in ``store[key]`` and clicks its OK."""
    def answer(w):
        store[key] = w.text()
        r.press_ok(w)
    return answer


def zoom(r):
    """The map zoomed to ``VIEW`` once its output size is the canvas's; return the map units per pixel."""
    canvas = r.iface.mapCanvas()
    r.wait_until(lambda: abs(canvas.mapSettings().outputSize().width() - canvas.viewport().width()) <= 2, 5000,
                 what="the map's output width the canvas's, within 2 px")
    canvas.setExtent(QgsRectangle(*VIEW))
    canvas.refresh()
    canvas.waitWhileRendering()
    return canvas.mapUnitsPerPixel()


# ---- the start ----------------------------------------------------------------------------------------------------
def guide(r):
    """The guide start: the quickstart, step by step, and the pictures of the two guides."""
    r.expect_checks(IDS)
    window(r)
    work = os.path.join(r.out, "project")
    os.makedirs(work)
    load(r)
    toolbars(r)
    mupp = project(r, work)
    auto_save(r, work)
    at = manholes(r)
    route(r, at)
    place(r, "place_odf", "ODF", "ODF 1", at[0], "MH 1", mupp, "element-information")
    place(r, "place_otb", "OTB", "OTB 1", at[-1], "MH 4", mupp, None)
    picture(r, "quickstart-elements", crop=map_band(r))
    cable(r)
    slacks(r)
    validate(r)
    bom(r)
    schematic(r)
    settings(r)
    save(r)
    demo(r)
    r.step("end", "The whole session")
    taken = [note["name"] for note in r.report["notes"] if note["text"] == "picture"]
    r.check("pictures", list(PICTURES), taken, what="every picture of PICTURES, in its order")
    r.check("no_python_lines", [], smoke.python_lines(r, 0), what="no line on QGIS's Python tags since QGIS started")
    r.check("windows", [], r.expected_left(), what="every window the start expected came")


def load(r):
    """FiberQ as QGIS loaded it at startup; the Browser panel hidden."""
    r.step("load", "Start QGIS with FiberQ installed and enabled; hide the Browser panel")
    r.require("loaded", True, smoke.PLUGIN in qgis.utils.active_plugins, what="FiberQ is among QGIS's active plugins")
    smoke.from_zip(r, required=True)
    r.check("deferred_migration_ran", True, smoke.settled(r, 0),
            what="FiberQ's deferred migration logged %r since QGIS started" % smoke.SETTLED_LINE)
    for dock in r.iface.mainWindow().findChildren(QDockWidget):
        if dock.objectName() == "Browser" or dock.windowTitle() == "Browser":
            dock.hide()


def toolbars(r):
    """Step 1's "You will see": the FiberQ Toolbar and the FiberQ Quick toolbar, every button shown."""
    r.step("toolbars", "The FiberQ Toolbar and the FiberQ Quick toolbar, the window %d px wide" % WIDE)
    window(r, WIDE)
    main_window = r.iface.mainWindow()
    bar = main_window.findChild(QToolBar, TOOLBAR)
    quick = main_window.findChild(QToolBar, QUICK)
    more = bar.findChild(QToolButton, "qt_toolbar_ext_button")
    r.check("whole", False, more is not None and more.isVisible(),
            what="the FiberQ Toolbar shows every button: its >> button is hidden")
    r.check("quick_shown", True, quick is not None and quick.isVisible(), what="the FiberQ Quick toolbar is shown")
    r.note("toolbars", fiberq=[bar.width(), bar.height()], quick=[quick.width(), quick.height()] if quick else None)
    picture(r, "toolbar-fiberq", widget=bar)
    picture(r, "toolbar-quick", widget=quick, crop=[0, 0, buttons_width(quick), quick.height()])
    window(r)


def project(r, work):
    """Step 2: a new project in metres, with an ellipsoid, saved in a new folder; return the map units per pixel."""
    r.step("project", "Project > New; Project > Properties: WGS 84 / UTM zone 34N, ellipsoid WGS 84, Styles: no random "
                      "colours, lines %s; Project > Save" % ROUTE_COLOUR)
    canvas = r.iface.mapCanvas()
    r.iface.actionNewProject().trigger()
    r.wait_until(lambda: canvas.isVisible() and canvas.width() > 600, 5000, what="the map shown")
    prj = QgsProject.instance()
    prj.setCrs(QgsCoordinateReferenceSystem(CRS))
    prj.setEllipsoid(ELLIPSOID)
    style = prj.styleSettings()
    style.setRandomizeDefaultSymbolColor(False)
    style.setDefaultSymbol(Qgis.SymbolType.Line, QgsLineSymbol.createSimple({"line_color": ROUTE_COLOUR}))
    path = os.path.join(work, "quickstart.qgz")
    r.require("saved", True, prj.write(path), what="Project > Save writes %s" % path)
    mupp = zoom(r)
    r.check("crs", CRS, canvas.mapSettings().destinationCrs().authid(), what="the map's CRS")
    r.check("ellipsoid", ELLIPSOID, prj.ellipsoid(), what="the project's ellipsoid")
    extent = canvas.extent()
    seen = [round(v, 3) for v in (extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum())]
    inside = seen[0] <= VIEW[0] and seen[1] <= VIEW[1] and seen[2] >= VIEW[2] and seen[3] >= VIEW[3]
    r.check("extent", list(VIEW), seen, ok=inside, what="the map shows the whole work area")
    r.note("canvas", size=[canvas.width(), canvas.height()], units_per_pixel=mupp)
    return mupp


def auto_save(r, work):
    """Step 3: Auto save to GeoPackage, the suggested Telecom.gpkg accepted."""
    r.step("auto_save", "Auto save to GeoPackage: accept the suggested Telecom.gpkg")
    target = os.path.join(work, "Telecom.gpkg")

    def file_window(w):
        name = w.findChild(QLineEdit, "fileNameEdit")
        r.check("suggested", [work, "Telecom.gpkg"],
                [os.path.realpath(w.directory().absolutePath()), name.text() if name is not None else None],
                what="the file window suggests Telecom.gpkg in the project's folder")
        r.save_file_as(w, target)
    r.expect(lambda w: isinstance(w, QFileDialog), file_window, "file window")
    r.trigger(r.entry(TOOLBAR, "Auto save to GeoPackage"))
    text = wait_bar(r, "Autosave on GeoPackage.")
    r.check("message", "Autosave on GeoPackage.", text, ok=(text or "").startswith("Autosave on GeoPackage."),
            what="the message bar says it")


def manholes(r):
    """Step 4: four manholes, MH 1 to MH 4, from west to east."""
    r.step("manholes", "Ducting > Placing manholes: Standard cable manhole, OK; Manhole ID 1, Auto-increment "
                       "ticked, OK; a click for MH 1; QGIS zooms in on it, so zoom back out; three clicks to the "
                       "east; Esc")

    def manhole_type(w):
        items = w.findChild(QListWidget).findItems("Standard cable manhole", Qt.MatchFlag.MatchExactly)
        w.findChild(QListWidget).setCurrentItem(items[0])
        r.press_ok(w)

    def manhole_details(w):
        edit = next(e for e in w.findChildren(QLineEdit) if e.placeholderText().startswith("e.g. MH 1"))
        r.type_into(edit, "1")
        box = next(c for c in w.findChildren(QCheckBox) if c.text() == "Auto-increment")
        r.check("auto_increment", True, box.isChecked(), what="Auto-increment is ticked")
        picture(r, "manhole-details", widget=w)
        r.press_ok(w)
    r.expect(title_starts("Choose manhole type"), manhole_type, "manhole type")
    r.expect(title_starts("Enter manhole details"), manhole_details, "manhole details")
    r.trigger(r.entry(TOOLBAR, "Ducting", "Placing manholes"))
    canvas = r.iface.mapCanvas()
    mupp = canvas.mapUnitsPerPixel()
    r.click_map(MANHOLES[0])
    r.require("first", 1, smoke.features_within(r, "Manholes", 1), what='MH 1 on the layer "Manholes"')
    # QGIS zooms to the first layer that a project gets, here a single point: the reader sees MH 1 close up and
    # zooms back out before the next click. docs/quickstart.md, step 4, says so.
    zoomed = r.wait_until(lambda: canvas.mapUnitsPerPixel() < mupp / 10, 5000, what="the map zoomed in on MH 1")
    r.check("zoomed_in", True, zoomed, what="QGIS zooms in on MH 1, the project's first layer: %.5f m per pixel, "
                                            "was %.5f" % (canvas.mapUnitsPerPixel(), mupp))
    r.note("the map after the first manhole", units_per_pixel=canvas.mapUnitsPerPixel(), scale=canvas.scale())
    zoom(r)
    for point in MANHOLES[1:]:
        r.click_map(point)
        r.wait(200)
    r.require("features", 4, smoke.features_within(r, "Manholes", 4), what='features on the layer "Manholes"')
    layer = layer_named("Manholes")
    placed = sorted(layer.getFeatures(), key=lambda f: f.geometry().asPoint().x())
    r.check("ids", ["1", "2", "3", "4"], [f["broj_okna"] for f in placed],
            what="the manholes' IDs from west to east, labelled MH 1 to MH 4")
    at = [(f.geometry().asPoint().x(), f.geometry().asPoint().y()) for f in placed]
    r.check("positions", [smoke.xy(p) for p in MANHOLES], [smoke.xy(p) for p in at],
            ok=all(smoke.distance(a, b) <= 1.5 * mupp for a, b in zip(at, MANHOLES)),
            what="each manhole within 1.5 px (%.3f m) of its click" % (1.5 * mupp))
    r.check("in_geopackage", True, layer.providerType() == "ogr" and "Telecom.gpkg" in layer.source(),
            what="the Manholes layer is in Telecom.gpkg, not temporary: %s %s" % (layer.providerType(),
                                                                                  layer.source()))
    r.note("message bar", bar=bar_text(r))
    picture(r, "quickstart-manholes", crop=map_band(r))
    escape(r)
    return at


def route(r, manholes_at):
    """Step 5: the route through the four manholes, Underground; then the selection cleared."""
    r.step("route", "Selection > Smart selection (Multiple Layers): click the four manholes, Esc; Routing > Create "
                    "route: Underground, OK; Selection > Clear selection")
    r.trigger(r.entry(TOOLBAR, "Selection", "Smart selection (Multiple Layers)"))
    for point in MANHOLES:
        r.click_map(point)
        r.wait(150)
    r.wait_until(lambda: selected(["Manholes"]) == {"Manholes": 4}, 5000, what="the four manholes selected")
    r.require("selected", {"Manholes": 4}, selected(["Manholes"]), what="the manholes selected")
    escape(r)
    said = {}

    def route_type(w):
        r.choose(w.findChild(QComboBox), "Underground")
        picture(r, "route-type", widget=w)
        r.press_ok(w)
    r.expect(lambda w: isinstance(w, QInputDialog) and w.windowTitle() == "Route type", route_type, "route type")
    r.expect(message_box("FiberQ", "Route has been created!"), answered(r, said, "route"), "route created")
    r.trigger(r.entry(TOOLBAR, "Routing", "Create route"))
    r.check("message", True, said.get("route", "").startswith("Route has been created!\nLength: "),
            what='"Route has been created!" with the length: %r' % said.get("route"))
    r.require("features", 1, smoke.features_within(r, "Route", 1), what='features on the layer "Route"')
    feature = smoke.first_feature("Route")
    r.check("type", "podzemna", feature["tip_trase"], what="the route type, tip_trase (Underground)")
    vertices = [(v.x(), v.y()) for v in feature.geometry().vertices()]
    r.check("vertices", [smoke.xy(p) for p in manholes_at], [smoke.xy(v) for v in vertices],
            ok=len(vertices) == 4 and all(smoke.distance(v, p) <= 0.001 for v, p in zip(vertices, manholes_at)),
            what="the route goes through the four manholes, from west to east, within 1 mm")
    r.trigger(r.entry(TOOLBAR, "Selection", "Clear selection"))
    r.check("cleared", {"Manholes": 0}, selected(["Manholes"]), what="no manhole selected")
    picture(r, "quickstart-route", crop=map_band(r))


def place(r, step, kind, name, point, manhole, mupp, shot):
    """Step 6: an element of ``kind`` placed with a click 2 px off the manhole at ``point``, named ``name``."""
    r.step(step, "Placing elements > Place %s: click on %s; Name %s, OK; OK on \"Element placed!\"; Esc"
           % (kind, manhole, name))

    def element_information(w):
        r.type_into(r.field(w, "Name"), name)
        if shot:
            picture(r, shot, widget=w)
        r.press_ok(w)
    r.expect(title_starts("Element information"), element_information, "element information")
    r.expect(message_box("FiberQ", "Element placed!"), r.press_ok, "element placed")
    r.trigger(r.entry(TOOLBAR, "Placing elements", "Place " + kind))
    r.click_map((point[0] + 2 * mupp, point[1] + 2 * mupp))
    r.require("features", 1, smoke.features_within(r, kind, 1), what='features on the layer "%s"' % kind)
    feature = smoke.first_feature(kind)
    at = feature.geometry().asPoint()
    at = (at.x(), at.y())
    r.check("on_manhole", smoke.xy(point), smoke.xy(at), ok=smoke.distance(at, point) <= 0.001,
            what="the element snapped onto %s, within 1 mm" % manhole)
    r.check("name", name, feature["naziv"], what="the element's name, naziv")
    escape(r)


def cable(r):
    """Step 7: a distribution cable, 2 tubes of 12 fibres, from ODF 1 to OTB 1."""
    r.step("cable", "Selection > Clear selection; Smart selection: click ODF 1 and OTB 1, Esc; Cable laying > "
                    "Underground > Distribution: Number of tubes 2, Fibers per tube 12, OK")
    r.trigger(r.entry(TOOLBAR, "Selection", "Clear selection"))
    r.trigger(r.entry(TOOLBAR, "Selection", "Smart selection (Multiple Layers)"))
    r.click_map(MANHOLES[0])
    r.wait(150)
    r.click_map(MANHOLES[-1])
    want = {"ODF": 1, "OTB": 1, "Manholes": 0}
    r.wait_until(lambda: selected(want) == want, 5000, what="ODF 1 and OTB 1 selected, no manhole")
    r.require("selected", want, selected(want), what="ODF 1 and OTB 1 selected, and no manhole")
    escape(r)
    said = {}

    def cable_parameters(w):
        r.type_into(r.field(w, "Number of tubes"), 2)
        r.type_into(r.field(w, "Fibers per tube"), 12)
        picture(r, "cable-parameters", widget=w)
        r.press_ok(w)
    r.expect(title_starts("Cable parameters"), cable_parameters, "cable parameters")
    r.expect(message_box("FiberQ", "Cable has been laid along the route!"), answered(r, said, "cable"), "cable laid")
    r.trigger(r.entry(TOOLBAR, "Cable laying", "Underground", "Distribution"))
    r.check("message", "Cable has been laid along the route!", said.get("cable"),
            ok=(said.get("cable") or "").startswith("Cable has been laid along the route!"), what="what FiberQ says")
    r.require("features", 1, smoke.features_within(r, "Underground cables", 1),
              what='features on the layer "Underground cables"')
    feature = smoke.first_feature("Underground cables")
    r.check("ends", ["ODF 1", "OTB 1"], [feature["od"], feature["do"]], what="the cable's ends, od and do")
    r.check("class", "distributivni", feature["podtip"], what="the cable class, podtip (Distribution)")
    r.note("cable", attributes={field.name(): feature[field.name()] for field in feature.fields()})
    picture(r, "quickstart-cable", crop=map_band(r))


def slacks(r):
    """Step 8: terminal slacks at both ends of the cable, which QGIS's Select Features tool selected."""
    r.step("slacks", "Selection > Clear selection; Layers panel: Underground cables; Edit > Select > Select "
                     "Feature(s): click the cable; Optical slacks > Generate terminal slacks at the ends of selected "
                     "cables")
    r.trigger(r.entry(TOOLBAR, "Selection", "Clear selection"))
    cables = layer_named("Underground cables")
    r.iface.setActiveLayer(cables)
    r.trigger(r.iface.actionSelect())
    between = ((MANHOLES[1][0] + MANHOLES[2][0]) / 2.0, MANHOLES[1][1])
    r.click_map(between)
    r.wait_until(lambda: cables.selectedFeatureCount() == 1, 5000, what="the cable selected")
    r.require("selected", 1, cables.selectedFeatureCount(), what="the cable selected")
    layers = next((d for d in r.iface.mainWindow().findChildren(QDockWidget) if d.objectName() == "Layers"), None)
    picture(r, "layers-panel", widget=layers, crop=[0, 0, layers.width(), rows_bottom(layers)])
    said = {}
    r.expect(message_box(None, "Created "), answered(r, said, "slacks"), "slacks created")
    r.trigger(r.entry(TOOLBAR, "Optical slacks", "Generate terminal slacks at the ends of selected cables"))
    r.check("message", "Created 2 slacks.", said.get("slacks"), what="what FiberQ says")
    r.check("features", 2, smoke.features_within(r, "Optical slacks", 2), what='features on the layer "Optical slacks"')
    feature = smoke.first_feature("Underground cables")
    r.note("cable after the slacks", attributes={field.name(): feature[field.name()] for field in feature.fields()})
    lengths = [feature["slack_m"], round(feature["total_len_m"] - feature["duzina_m"], 3)]
    r.check("lengths", [40.0, 40.0], lengths,
            what="the cable's slack, slack_m, is 40 m, and its total length, which its label shows, is 40 m more")
    cables.removeSelection()
    picture(r, "quickstart-slacks", crop=map_band(r))


def validate(r):
    """Step 9: Validate project, and its panel."""
    r.step("validate", "Validate project (the toolbar button)")
    plugin = smoke.fiberq()
    r.trigger(plugin.action_validate)

    def result():
        panel = getattr(plugin, "_validation_panel", None)
        return panel.result() if panel is not None else None
    r.wait_until(lambda: result() is not None, 10000, what="a result in FiberQ's validation panel")
    found = result()
    r.note("validation", issues=[str(issue) for issue in found.issues][:40] if found is not None else None,
           counts=found.counts_by_severity() if found is not None else None, message_bar=bar_text(r))
    r.check("ran", [], found.rule_errors if found is not None else ["no validation result"],
            what="every rule ran (the result's rule errors), within 10 s")
    r.check("message", "Validation found no issues (15 rules, 6 layers).", bar_text(r),
            what="the headline on the message bar, as step 9 of the quickstart quotes it")
    panel = getattr(plugin, "_validation_panel", None)
    r.check("panel_shown", True, panel is not None and panel.isVisible(), what="the FiberQ validation panel is shown")
    picture(r, "quickstart-validation", widget=panel, crop=[0, 0, panel.width(), header_bottom(panel)])


def bom(r):
    """Step 10, first half: the BOM report."""
    r.step("bom", "BOM report (XLSX/CSV) (the toolbar button); close it")
    shown = {}

    def report(w):
        r.wait(300)
        rows = []
        for table in w.findChildren(QTableWidget):
            for row in range(table.rowCount()):
                rows.append([table.item(row, col).text() if table.item(row, col) is not None else ""
                             for col in range(table.columnCount())])
        shown["rows"] = rows
        w.resize(820, 340)   # room for the six rows and the Export button, not for an empty table
        r.wait(300)
        picture(r, "bom", widget=w)
        w.reject()
    r.expect(title_starts("BOM report"), report, "bom report")
    r.trigger(r.entry(TOOLBAR, "BOM report (XLSX/CSV)"))
    r.note("bom", rows=shown.get("rows"))
    r.check("shown", True, "rows" in shown, what="the BOM report opened")
    kinds = (QgsWkbTypes.GeometryType.PointGeometry, QgsWkbTypes.GeometryType.LineGeometry)
    layers = sorted(layer.name() for layer in QgsProject.instance().mapLayers().values()
                    if hasattr(layer, "geometryType") and layer.geometryType() in kinds)
    r.check("rows", layers, sorted(row[0] for row in shown.get("rows", [])),
            what="one row per point and line layer, under the layer's name")


def schematic(r):
    """Step 10, second half: the optical schematic view."""
    r.step("schematic", "Optical schematic view (the toolbar button): Fit; close it")
    plugin = smoke.fiberq()
    r.trigger(r.entry(TOOLBAR, "Optical schematic view"))

    def view():
        return getattr(plugin, "_schematic_dlg", None)
    shown = r.wait_until(lambda: view() is not None and view().isVisible(), 5000,
                         what="the optical schematic view shown")
    r.check("shown", True, shown, what="the optical schematic view opened")
    if shown:
        dialog = view()
        dialog.resize(1000, 440)
        r.wait(300)
        r.press_button(dialog, "Fit")
        r.wait(500)
        picture(r, "schematic", widget=dialog)
        dialog.close()


def settings(r):
    """The FiberQ Settings dialog, for chapter 2 of the user guide."""
    r.step("settings", "Settings (the toolbar button); Cancel")
    shown = {}

    def dialog(w):
        shown["title"] = w.windowTitle()
        picture(r, "settings", widget=w)
        w.reject()
    r.expect(title_starts("FiberQ Settings"), dialog, "settings")
    r.trigger(r.entry(TOOLBAR, "Settings"))
    r.check("shown", "FiberQ Settings", shown.get("title"), what="the FiberQ Settings dialog opened")


def save(r):
    """Step 11: Project > Save, with no temporary layer left."""
    r.step("save", "Project > Save")
    prj = QgsProject.instance()
    r.check("saved", True, prj.write(), what="Project > Save")
    temporary = sorted(layer.name() for layer in prj.mapLayers().values() if layer.providerType() == "memory")
    r.check("no_temporary_layers", [], temporary,
            what="every layer is in Telecom.gpkg, so QGIS asks nothing about temporary layers when it closes")


def demo(r):
    """For chapter 5 of the user guide: a copy of docs/samples/demo_project.qgz opened and validated."""
    r.step("demo", "Project > Open: a copy of docs/samples/demo_project.qgz; Validate project")
    folder = os.path.join(r.out, "demo")
    os.makedirs(folder)
    for name in ("demo_project.qgz", "demo_project.gpkg"):
        shutil.copy2(os.path.join(os.environ["APP_SAMPLES"], name), folder)
    mark = r.log_mark()
    r.require("opened", True, QgsProject.instance().read(os.path.join(folder, "demo_project.qgz")),
              what="the copy of the demo project opens")
    if not smoke.settled(r, mark):
        r.note("no deferred migration line after the demo project opened")
    plugin = smoke.fiberq()
    r.trigger(plugin.action_validate)
    panel = getattr(plugin, "_validation_panel", None)

    def counts():
        found = panel.result() if panel is not None else None
        return found.counts_by_severity() if found is not None else None
    r.wait_until(lambda: counts() == DEMO_COUNTS, 10000, what="the demo project's findings in the panel")
    r.check("counts", DEMO_COUNTS, counts(), what="the findings by severity, as docs/samples/README.md says")
    r.iface.mainWindow().resizeDocks([panel], [760], Qt.Orientation.Horizontal)
    r.wait(300)
    picture(r, "validation-demo", widget=panel, crop=[0, 0, panel.width(), rows_bottom(panel)])
