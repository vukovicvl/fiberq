# FiberQ 1.7.0 user guide

FiberQ is a free QGIS plugin for designing FTTH/GPON fibre networks. You place poles and manholes,
draw the routes between them, add ducts and optical elements, lay cables and slack loops, and then
check the design and produce its outputs: a validation report, a bill of materials, a schematic and
files for other tools.

This guide covers every toolbar button and menu entry of FiberQ 1.7.0, in the order you use them in
a design. Chapter 10 lists them all in one place.

New to FiberQ? Start with the [quickstart](quickstart.md): a first design in eleven steps.

Some topics have their own guides, which this one links instead of repeating:

- [Project versioning guide](project-versioning-guide.md): how FiberQ upgrades projects made with
  older versions, and the permanent identity every feature gets.
- [Validation guide](validation-guide.md) and [validation rules](validation-rules.md): the fifteen
  checks, the results panel and the report.
- [Interchange guide](interchange-guide.md): moving a design to another tool and back.
- [Schema reference](schema.md): every FiberQ layer and field.
- [Performance report](performance.md): what to expect on large projects.

**Contents**

1. Install and first start
2. Before you design
3. A design, step by step
4. Building the network
5. Checking the design
6. Outputs
7. Large projects, and when something fails
8. Pro features (optional)
9. Help and troubleshooting
10. Reference: every toolbar button and menu entry

---

## 1. Install and first start

### 1.1 What you need

QGIS 3.22 or later, including QGIS 4. FiberQ 1.7.0 is tested on QGIS 3.22, 3.40, 3.44, 4.0 and
4.2. On an older QGIS, FiberQ shows "FiberQ requires QGIS 3.22 or later" and does not load.

### 1.2 Installing

1. In QGIS, open **Plugins → Manage and Install Plugins…**.
2. Search for **FiberQ**, select it and click **Install Plugin**.

To install a downloaded release instead, take `fiberq-1.7.0.zip` from the
[release page](https://github.com/vukovicvl/fiberq/releases) and use **Install from ZIP** in the same
window.

### 1.3 What appears

- **FiberQ Toolbar**, the main toolbar, with every FiberQ tool. Several of its buttons are drop-down
  menus: Cable laying, Routing, Placing elements, Ducting, Selection, Optical slacks, Drawings,
  Drawing object and Export selected. On a narrow screen, the last buttons sit behind the toolbar's
  » arrow.
- **FiberQ Quick**, a short toolbar with the most used tools. Show or hide it with **Show Quick
  Toolbar** in FiberQ's **Settings** (2.4), or with **View → Toolbars → FiberQ Quick**.
- **Plugins → FiberQ**, a menu with Help / About, Publish to PostGIS, Cut infrastructure, Validate
  project, Recalculate lengths…, Export interchange bundle…, Import interchange bundle… and
  Settings. Recalculate lengths… and the two interchange commands are only in this menu.
- A FiberQ label in the status bar. After you have used a FiberQ tool, it names that tool
  ("Space×2 → …").

![The FiberQ Toolbar, with the window wide enough for every button](images/toolbar-fiberq.png)

![The FiberQ Quick toolbar](images/toolbar-quick.png)

FiberQ adds nothing to your project when it starts. Each FiberQ layer is created the first time a
tool needs it.

### 1.4 Interface language

The first button on the FiberQ Toolbar is the language button. Its caption is the language FiberQ
uses now, for example **English**.

1. Click it. The menu **Interface language** opens with **English** and **Srpski**; the language in
   use is ticked.
2. Click a language. FiberQ says "Language will change when QGIS restarts."
3. Restart QGIS.

If you never pick a language here, FiberQ follows the language of QGIS when it has a translation for
it, and English otherwise. The choice is stored in your QGIS user profile, not in the project.

In 1.7.0 the Serbian translation has only just begun: a few labels are translated and the rest is
in English. Translations are welcome; the [translator guide](TRANSLATING.md) explains how.

Next to the language button is the label **FiberQ**. It only marks where the toolbar starts.

---

## 2. Before you design

### 2.1 Use a projected coordinate system in metres

Before you place anything, set the project's coordinate system (**Project → Properties… → CRS**)
to a projected system in metres for your area, such as your national grid or the right UTM zone.
Also choose an ellipsoid (**Project → Properties… → General**): FiberQ measures stored lengths on it.

This matters because new FiberQ layers take the map's coordinate system, symbol sizes are given in
map units, and several tools use fixed distances in map units. Route correction, for example, counts
a route end as connected within 0.01 map units: 1 cm in a metric system, but about 1 km in degrees.
Keep every FiberQ layer in the project's coordinate system.

### 2.2 Keep your data: temporary layers and the GeoPackage

New FiberQ layers are **temporary**: they live only in memory until you save them to a file. Save
the project in its own folder first (**Project → Save**), then pick one of two ways to keep the
layers.

**Auto save to GeoPackage** (a toggle on the FiberQ Toolbar). Turn it on and FiberQ asks once for a
GeoPackage file (it suggests `Telecom.gpkg` in the project's folder, or in your home folder if the project
has never been saved). It writes every temporary
layer into that file, makes the layer read from it, and then does the same for every new temporary
layer the moment it appears. The message bar says "Autosave on GeoPackage."

- The toggle is off at every QGIS start, although the project remembers its file. Turn it on again
  when you start working.
- It writes *every* temporary layer of the project, not only FiberQ's, for example a temporary
  Processing result added while it is on.

**Save all layers to GeoPackage** (a button on the FiberQ Toolbar). It writes every vector layer of
the project into one GeoPackage you choose (it suggests `FiberQ_Project.gpkg`), makes each layer
read from its copy, and stores FiberQ's project information in the same file. The message bar says
"All layers saved to …".

- It saves only the layers that exist when you click it. A layer FiberQ creates afterwards is
  temporary again: click Save all again after new layers appear, or use Auto save.
- It copies *all* vector layers, including PostGIS, WFS or shapefile layers, which from then on read
  from the copy instead of their original source.
- If the file already has tables named like your layers that no layer of the project uses, FiberQ
  asks whether to **Replace** them, **Keep** them (your layers are saved beside them under a free
  name) or **Cancel**.

After either one, **save the QGIS project** (**Project → Save**): the project file holds the layers'
new sources. Neither command can be undone.

From FiberQ 1.8.0, both commands keep each slack loop and fibre break naming its cable. Writing a
temporary layer, or one read from another kind of file, into the GeoPackage can give its features new
numbers; FiberQ then writes each cable's new layer and feature number into the loops and breaks on it,
in the same save. The message bar counts the loops and breaks whose cable FiberQ cannot be sure of
(section 4.9).

Some FiberQ data lives in the QGIS project file itself: colour catalogues, optical relations,
latent elements, and picture and drawing links. Save the project to keep them. A project saved in
QGIS 4 should not be saved again in QGIS 3: FiberQ warns that these settings would be lost.

Both commands differ from **Export interchange bundle…** (section 6.4), which writes a separate
hand-over file and leaves your project as it is.

### 2.3 Opening projects made with older versions

When you open a project made with an older FiberQ, FiberQ upgrades it about a second after it
opens: every feature gets a permanent identity (the **FiberQ UUID** column) and the project gets a
schema version. The message bar says, for example, "FiberQ: Upgraded project schema 0 -> 1.0
(assigned 120 UUIDs across 9 layers)". Save the project to keep the schema version. The
[project versioning guide](project-versioning-guide.md) explains the details.

- FiberQ makes no backup, and it writes the identity column into the data files as the project
  opens. Copy the project file and its data before you open an important project in a new version.
- FiberQ finds its layers by name: the English names it uses today (Poles, Manholes, Route, Aerial
  cables, Underground cables, Joint Closures, Optical slacks, PE pipes, Transition pipes, Objects,
  Service Area, Fiber break and the element layers) and the older Serbian ones (Stubovi, OKNA, Trasa,
  Kablovi_vazdusni, Kablovi_podzemni, Nastavci, Opticke_rezerve, PE cevi, Prelazne cevi, Objekti,
  Prekid vlakna). Some old names are changed to English automatically.
- **Do not rename FiberQ's layers or groups.** A renamed layer is no longer found, and the next tool
  creates a new, empty layer under the standard name.
- The cable layers get FiberQ's style and labels again each time the project opens; a custom style
  on them is replaced.

### 2.4 Settings

**Settings** on the FiberQ Toolbar (or **Plugins → FiberQ → Settings**) opens **FiberQ Settings**.
The values are stored in your QGIS user profile. Click **Save Settings** to keep your changes; close
the window to discard them.

![The FiberQ Settings dialog](images/settings.png)

| Setting | What it does |
|---|---|
| Default Cable Type | Pre-fills **Cable type** in the cable dialog (Optical 12F to 144F). When you leave a cable's fibre and tube counts at 0, FiberQ fills them from this type. Saving the settings stores the type shown, even if you did not change it. |
| Default Snapping Distance (px) | The snap radius of Add pole and Place Pole when QGIS snapping is off. Until you save the settings once, the tool uses 20 px, although the field shows 15; saving stores the value shown. |
| Show Quick Toolbar | Shows or hides FiberQ Quick, at once and at every start. |
| Enable keyboard shortcuts | Off by default. Turns on single-letter keys for the FiberQ Quick tools (the letters in their tooltips). They can clash with QGIS's own keys and will change in a later version, so this guide uses the buttons. |
| Default Slack Length, Enable automatic labels, Default Semantic Diagram Style | Not used in FiberQ 1.7.0. |

### 2.5 Undo (FiberQ) and Redo (FiberQ)

FiberQ keeps its own history, separate from QGIS's **Edit → Undo**.

- **Undo (FiberQ)** removes the last feature that a FiberQ tool *added*: poles, manholes, routes made
  with Create route or Create a route manually, cables, joint closures and elements, slack loops
  (each generated loop counts as one step), pipes, buildings drawn with the three drawing tools, and
  service areas drawn by hand. The message bar says, for example, "Undone: Added 3 (Manholes)".
  FiberQ remembers up to 50 steps, for the current QGIS session.
- **Redo (FiberQ)** puts back what Undo removed, until you add something new.
- From FiberQ 1.8.0, when FiberQ cannot tell which feature it added, Undo (FiberQ) removes nothing
  and says so in the message bar: "FiberQ cannot tell which feature in Underground cables it
  recorded, so nothing was removed: it is gone or was changed outside FiberQ, a save of it failed,
  another feature holds its FiberQ ID, FiberQ saved its layer to a GeoPackage, or the project was
  opened again". The usual causes: the feature was deleted, or its FiberQ UUID changed, outside
  FiberQ; Add breakpoint or Merge selected routes replaced it with new features; saving it failed;
  another feature, for example a copy of it, holds its FiberQ UUID; Save all layers to GeoPackage
  or Auto save to GeoPackage moved its layer into a GeoPackage, which can give the layer's features
  new numbers; or you opened the project again since, and the layer is not stored in a GeoPackage
  or SQLite file. If the layer still has unsaved edits, the step stays in FiberQ's history: if you
  deleted the feature in this editing session, bring it back with QGIS's Undo and press Undo
  (FiberQ) again. Otherwise the step is dropped.
- From FiberQ 1.8.0, on a layer with no FiberQ UUID column (a shapefile cannot hold one), Undo (FiberQ)
  removes nothing after a save that may have given the feature FiberQ added another number, and says
  so: "FiberQ cannot tell which feature in Underground cables it recorded, so nothing was removed: a
  save since then deleted, added or changed features in that layer, which can give its features new
  numbers". Such a save deletes a feature stored before it in a shapefile, a GeoJSON file or a CSV
  file; deletes or changes any feature of a GeoJSON file whose features carry "id" members that are
  not 0, 1, 2 and so on; adds or deletes features in a FlatGeobuf file, FiberQ's own adds included,
  or changes their geometry; or saves a feature that FiberQ left in your editing session. FiberQ 1.7.0
  could remove a different feature there. As above, the step stays in FiberQ's history while the
  layer has unsaved edits, and is dropped otherwise. After Save Layer Edits, QGIS 3.40 and later can
  keep the numbers of a shapefile's features until you stop editing the layer, and until QGIS gives
  them new numbers, Undo (FiberQ) can still remove the feature FiberQ added.
- From FiberQ 1.8.0, when Cut infrastructure has cut a feature that FiberQ added, Undo (FiberQ)
  removes neither part and says so: "Cut infrastructure has cut the feature FiberQ recorded in
  Underground cables in two since, so nothing was removed: take the cut back with QGIS's Undo before
  you save, or delete both parts yourself". It does so also after you saved the cut and, for a layer
  stored in a file or a database, after you opened the project again. Once QGIS's Undo has taken the
  cut back, or you discarded the layer's edits, Undo (FiberQ) removes the whole feature. As above,
  the step stays in FiberQ's history while the layer has unsaved edits, and is dropped otherwise.
- FiberQ Undo reverses nothing else, additions included: Delete selected, Merge selected routes,
  Import route from file, Add breakpoint, Change route type, Route correction, Change element type,
  Move elements, Cut infrastructure, Fiber break, Import points, Create Service Area, Digitized
  object, Import interchange bundle…, Relations, List of latent elements, Color catalog, the picture
  and drawing commands, Recalculate lengths… and Save all layers to GeoPackage. Most of them save at
  once. Work carefully with them, or keep a copy of your data.
- Undoing a slack loop does not update its cable's total length; see section 4.9. From FiberQ
  1.8.0, it does once the removal is saved, except in a project that uses transaction groups.

Both buttons are on the FiberQ Toolbar; Undo (FiberQ) is also the last button of FiberQ Quick. Use
the buttons: their keys change in a later version.

### 2.6 Help / About

**Help / About** shows FiberQ's version, the author with an email link, a link to fiberq.net
(labelled "Preview map URL"), a link to sponsor FiberQ and a short description. It holds no user
help: this guide is the help.

---

## 3. A design, step by step

FiberQ connects things by **position**, not by links. A cable follows the vertices of the routes
between its two end elements, and a route end counts as connected when it lies on a pole, a
manhole, a joint closure, an element, or a vertex of another route. That decides the order of work:

1. Set a projected coordinate system in metres and decide how to keep your data (chapter 2).
2. Find your area (Locator) and bring in what you already have: surveyed points with Import points,
   existing alignments with Import route from file (4.1, 4.2).
3. Place the poles and manholes (4.3, 4.4).
4. Build the routes through them (4.5).
5. Lay the ducts along the routes, if any (4.6).
6. Place the optical elements on route vertices, each with a unique name (4.7), then run Route
   correction (4.5).
7. Lay the cables between pairs of elements (4.8), then add the slack loops (4.9).
8. Group the cables into optical relations and mark pass-through elements (4.10).
9. Draw the buildings and service areas (4.11, 4.12) and link pictures and drawings (4.13).
10. Validate the design and fix what it finds (chapter 5).
11. Produce the outputs: bill of materials, schematic, exports (chapter 6). Save the project.

---

## 4. Building the network

### 4.1 Finding your area: Locator and Hide locator

**Locator** finds an address on the map. It is FiberQ's own tool, not the QGIS search bar.

1. Click **Locator**. The window **Locator - Find Address on Map** opens.
2. Fill in Country, City, Municipality (optional), Street and Number, then click **Find on map**.
3. The map centres on the first match at scale 1:1500, marks it with a red cross, and the message bar
   says "Found: …".

The address is looked up with the public OpenStreetMap Nominatim service, so it needs an internet
connection and sends the address you type to that service. Only the first match is used, so check
that it is the right place.

**Hide locator** removes the red cross. It also removes the crosses that the validation panel and
Route correction drop on the map.

### 4.2 Bringing in survey data

**Import points** reads point positions from a file into a FiberQ point layer.

1. Click **Import points** and choose a file: KML, KMZ, SHP, GPX, GeoJSON, DXF or DWG.
2. Under **Select target layer for importing points:** pick an existing FiberQ point layer (Poles,
   Manholes, Joint Closures or an element layer) or **Create a new layer**.
3. FiberQ reports "Imported N points into layer '…'!".

- Only the positions are imported; names, numbers and types in the file are not. Fill them in
  afterwards in the attribute table.
- Points imported into Poles get the type POLE.
- With **Create a new layer**, type `Poles` to get FiberQ's Poles layer. Any other name makes a plain
  temporary layer without FiberQ's fields or style, so import into an existing FiberQ layer instead.
- Only the first layer of a file with several layers (for example one KML folder) is read.

**Import route from file** (in the **Routing** menu) reads lines into the Route layer.

1. Choose **Routing → Import route from file** and pick a file: KML, KMZ, SHP, GPX, GeoJSON, DXF or
   DWG.
2. Choose one route type for all the lines (see 4.5) and click OK.
3. FiberQ reports how many routes it imported. They are named "Imported route N", where N continues
   from the number of routes already in the layer.

Every line in the file becomes its own route, reprojected to the project's coordinate system; all
the folders of a KML are read. Only the geometry is imported. Imported lines are not attached to
poles or elements: run **Route correction** afterwards (4.5). Whether a DWG file opens depends on
the GDAL library of your QGIS installation.

### 4.3 Poles: Add pole and Place Pole

Poles carry aerial cable. **Routing → Add pole** and **Place Pole** on FiberQ Quick are the same
tool.

1. Start the tool and move over the map. A snap marker shows where the pole will go. With QGIS
   snapping off, FiberQ snaps to the nearest route vertex, or else to the nearest point on a route,
   within its snapping distance (2.4).
2. Left-click to place a pole. There is no dialog. Click again for more poles.
3. Right-click or press Esc to stop.

Each pole is saved at once in the **Poles** layer with the type POLE. Fill in its subtype, height and
material in the attribute table.

- Poles have no name. A cable that ends at a pole gets "Pole POLE" as its end name, and the
  schematic view (6.2) shows all poles of one type as a single node.
- To lay a cable to a pole, the pole must sit on a route vertex. Either place the poles first and
  build the route through them with Create route, or snap the poles onto existing route vertices. A
  pole snapped onto the middle of a route segment does not add a vertex to the route.

### 4.4 Manholes: Placing manholes and Place Manhole

Manholes are the underground chambers on a duct run. **Ducting → Placing manholes** and **Place
Manhole** on FiberQ Quick are the same tool.

1. Start the tool. **Choose manhole type** lists 17 types; pick one and click OK.
2. **Enter manhole details** opens. Fill in the **Manhole ID** and the other fields: manhole type,
   category, location, address, status, installation year, description, dimensions and the detailed
   construction fields. With **Auto-increment** ticked (the default), type the first ID and FiberQ
   numbers the following manholes for you. If that number or a higher one is already used, numbering
   starts after the highest existing number; the message bar shows where it starts.
3. Left-click on the map to place a manhole. Each click places one more, with the same details and
   the next number. The message bar says, for example, "Manhole placed: 1 — next: 2". In an empty
   project, Manholes is the first layer, and QGIS zooms in close on the first manhole: zoom out
   before you place the next one.
4. Right-click or press Esc to stop.

![Enter manhole details, with Manhole ID 1 and Auto-increment ticked](images/manhole-details.png)

- FiberQ writes "MH " in front of the ID in labels and end names. Type a plain number such as `1`,
  not `MH 1`, or you get "MH MH 1".
- With Auto-increment off, every manhole placed in one run gets the same ID.
- The installation year starts at 2025; change it when it differs.

### 4.5 Routes

A route is the physical path on the ground that cables and ducts follow. Routes live in the
**Route** layer, and each has a type:

- **Aerial**: overhead, on poles;
- **Underground**: in ducts or a trench;
- **Through the object**: through a building.

The type describes the route. It does not change the cable type, the style or the bill of materials.

The route commands are in the **Routing** menu; Create Route is also on FiberQ Quick.

**Create route** builds a route straight through the poles and manholes you have selected.

1. Select two or more poles and manholes, for example with **Selection → Smart selection (Multiple
   Layers)** (4.14).
2. Choose **Routing → Create route**, pick the route type and click OK.
3. FiberQ says "Route has been created!" with the length.

![The route type question of Create route](images/route-type.png)

- FiberQ orders the points itself: it starts at the westernmost point and goes each time to the
  nearest remaining one. It does not follow your selection order. An L-shaped or branching
  selection can zigzag, so build such a network as several routes or draw it by hand.
- Every selected pole and manhole is used, also those outside the view. Clear the selection first
  (Selection → Clear selection).
- In 1.7.0, **Cancel** in the route type dialog does not cancel, here and in Create a route
  manually, Merge selected routes and Import route from file: the command goes ahead with the type
  Aerial. Delete the result if you did not want it.
- **Create Route** on FiberQ Quick acts at once on the current selection: clicking it twice makes two
  routes.

**Create a route manually** draws a route by clicking its vertices.

1. Click the first vertex. Near a pole, manhole, joint closure, element, route vertex or route
   midpoint, a red dot shows where the click will snap.
2. Click the further vertices. Double-click on the last vertex, or right-click, to finish.
3. Pick the route type. FiberQ says "Manual route has been created!".

A misplaced vertex cannot be removed while you draw: finish the route and fix it afterwards.
Snapping to the midpoint of another route does not add a vertex to that route.

**Merge selected routes** asks for a route type, then joins the selected routes into one route named
"Merged route" and deletes the originals (Cancel in the type dialog does not stop it). Use it for routes that continue one another end to end. Routes that do not touch, or
that branch, are joined with invented straight segments, and the message names the largest gap. The
merged route gets a new identity, and cables laid along the old routes are not changed.

**Add breakpoint** splits a route in two at the point you click, then says "The route has been
split!" with the lengths of both parts. It adds no point feature. The halves are named "<name>_a" and
"<name>_b", keep the route type, get new identities and have their lengths stored at once. The split
falls on the nearest point of the route, not on a pole. A typical use: an element sits in the middle
of a route segment, and a cable must end there. The route must have a name: give an unnamed route
(for example one drawn with QGIS's own tools) a name in the attribute table before you split it.

QGIS's own **Split Features** tool splits a route differently: both parts keep the route's name and
type, and one of them keeps its identity. When you save the Route layer, FiberQ stores the lengths
of both and, from FiberQ 1.8.0, gives the other part an identity of its own; in 1.7.0 both parts
keep the route's identity, so split routes with Add breakpoint there. In a project that uses
buffered transaction groups (**Project → Properties… → Data Sources**), nothing happens at the save:
the new part keeps the route's identity, which Validate project reports, and a copied length, which
Recalculate lengths… corrects.

**Change route type** sets the type of the selected routes. The dialog does not show the current
type.

**Route correction** checks both ends of every route.

1. Choose **Routing → Route correction**. With nothing wrong, FiberQ says "No errors found!".
2. Otherwise the window **Route correction - found errors** lists one sentence per problem, with
   **Select on map** (selects the route and marks the end with a red cross) and, for an end that
   meets nothing, **Correct**.
3. **Correct** moves that end onto the nearest pole, manhole, joint closure or element up to 5 m away
   and saves the change at once.

- Only route ends are checked. Routes in several pieces, and ends that touch another route between
  two of its vertices, are reported but not fixed: add a vertex to the other route there.
- Correct refuses to move an end where a cable or duct has a vertex, because cables do not move with
  the route.
- The window keeps the map locked while it is open. Close it to continue working.

Every route command except Route correction gives the Route layer a dashed line in a new random
colour, so a custom style on that layer is lost.

### 4.6 Ducts: PE pipes and transition pipes

**Ducting → Place PE pipe** draws an ordinary buried polyethylene duct (Ø 40 mm), or a bank of
several, along the routes.

1. Pick the capacity in **Place PE duct**: from a single duct (1x1) up to a 3x3 duct bank. Click OK.
2. Click the start, for example a manhole, then the end. A green cross shows each snap point; in
   1.7.0 it appears only for the first pipe, but later clicks still snap.
3. The message bar says "Pipe has been laid." The tool stays on for the next pipe; press Esc to stop.

**Ducting → Place transition pipe** draws the large protective casing (Ø 110 mm) laid where the
route crosses under a road, a railway or water. Pick the material and capacity in **Place
transition duct** (PVC, PE, Oki or FeZn; 1x1 or 1x2), then click the start and end in the same way.

- A pipe follows the route network between the route vertices nearest your two clicks. If no route
  connects them, FiberQ draws a straight line without a warning.
- Each pipe's From and To are the names of the pole or manhole nearest its ends, for example "MH 4".
- Pipes are saved in **PE pipes** and **Transition pipes**, in the layer group **Pipes**. Their
  lengths are ground metres and follow geometry edits.

### 4.7 Optical elements: Placing elements

Each element type is its own point layer, named like the type:

| Element | What it is |
|---|---|
| Joint Closure | A sealed splice closure on a route, where cables are spliced. In 1.7.0 it records only a name. |
| ODF | Optical distribution frame: the head-end frame where the feeder fibres end. |
| Patch panel | A rack panel that holds patch connections. |
| TB | Terminal box. |
| OTB, Indoor OTB, Outdoor OTB, Pole OTB | Optical termination box, by where it is mounted. |
| TO, Indoor TO, Outdoor TO, Pole TO | Termination outlet, the subscriber-side outlet, by where it is mounted. |
| Joint Closure TO | A termination outlet housed inside a joint closure. It is a TO, saved in its own layer, not a joint closure. |

FiberQ does not check which element connects to which. ODF, then joint closures, then OTB or TB,
then TO is design practice, not a rule in the plugin. FiberQ 1.7.0 has no splitter, OLT or ONT
element.

**To place an element** of any of the twelve types:

1. Open **Placing elements** and choose **Place ODF** (or another type). Place ODF, Place OTB and
   Place TO are also on FiberQ Quick.
2. Move over the map. A snap marker shows where the element will go. With QGIS snapping off, FiberQ
   snaps to poles, manholes, routes and cables: a vertex first, otherwise a point along a line.
3. Left-click. The form **Element information — ODF** opens.
4. Type a **Name** (required) and any of the other values: manufacturer, label, capacity, totals and
   requirements, outlet label, numbering, object name, address, status and year of installation.
   Click OK. FiberQ says "Element placed!".
5. Click again for the next element. Right-click or press Esc to stop.

![The form Element information — ODF, with the name ODF 1](images/element-information.png)

**Place Joint Closure** works the same way, except that a click only asks "Enter joint closure
name:" and FiberQ then says "Joint closure placed!".

- Give every element a **unique name**. A cable copies the names of its two end elements into its
  From and To, and the schematic view draws one node per name.
- Place elements on route vertices, so that cables can reach them. If an element must sit in the
  middle of a route segment, split the route there with Add breakpoint.
- Pole OTB and Pole TO do not create a pole. Place the pole first, then snap the element onto it.
- The form starts from its defaults every time; the year of installation starts at 2025.

**Change element type** turns a placed element into another type, for example an OTB into a Pole
OTB. Click the element, choose the new type and click OK; the message bar says "Element changed
to: …". The point and its attributes, identity included, move into the new type's layer.

- The change is saved at once, and FiberQ Undo does not record it. To revert, change the type back.
- The element's pass-through marks (4.10) and its picture and drawing links (4.13) come loose; set
  them again. From FiberQ 1.8.0, its pass-through marks follow it into the new type's layer.
- The tool ends after each change: start it again for the next element. If you change nothing, leave
  it by choosing another map tool, for example Pan; Esc and right-click do not leave it.

**Move elements** moves one feature: click it, move the mouse while a blue copy follows, and click
again to drop it.

- It moves whatever is on top under the cursor, on any layer: a cable or a route as readily as an
  element. Check the blue copy before you drop.
- The drop point does not snap, and cables and routes do not follow the moved feature.
- The layer is left in edit mode. Save its edits (**Layer → Save Layer Edits**), or the move is not
  kept. Until then QGIS's own Undo can reverse it.
- Right-click or Esc cancels.

### 4.8 Cables: Cable laying

A cable runs along the routes between two end points, which can be elements, joint closures, poles
or manholes. Cables are saved in **Underground cables** or **Aerial cables**, coloured by class
(Backbone dark blue, Distribution red, Drop brown); underground cables are dashed.

1. **Selection → Clear selection**, so that no old selection counts.
2. **Selection → Smart selection (Multiple Layers)**, then click the two end elements. Both are
   highlighted.
3. Keep both ends and the routes between them on screen.
4. Open **Cable laying** and choose **Underground** or **Aerial**, then **Backbone**,
   **Distribution** or **Drop**. On FiberQ Quick, **Aerial Cable** and **Underground Cable** do the
   same with the class Backbone.
5. Fill in **Cable parameters** and click OK. FiberQ says "Cable has been laid along the route!".

The **Cable parameters** fields:

| Field | Meaning |
|---|---|
| Cable route type | Underground or Aerial: decides the cable layer. |
| Cable class | Backbone, Distribution or Drop. |
| Cable laying | How the cable is laid, stored with the cable. If you change Cable route type, change this too. |
| Type | Optical or Copper. |
| Color code | A colour catalogue of the project (4.15), or one of three fixed names FiberQ always adds: ANSI/EIA/TIA-598-A, IEC 60793-2-50 and ITU-T (generički). |
| Number of tubes, Fibers per tube | The cable's construction. |
| Total fibers | Calculated: tubes × fibres per tube. |
| Number of fibers | Follows Total fibers until you change it. Shown in the map label. |
| Color standard | TIA-598-C, IEC 60304 or Custom. |
| Cable type | Free text for the cable model, pre-filled from Settings (2.4). |

![Cable parameters for a distribution cable of 2 tubes of 12 fibres](images/cable-parameters.png)

**How FiberQ finds the path.** The cable is built from route vertices only: first along one route
that has vertices at both end points; otherwise across connected routes that share vertices, using
the fewest segments. If there is no path, FiberQ says "Joint closures or elements are not at the
ends of the same route or connected routes." The dialog comes before the search, so what you typed
in it is lost; fix the routes (Route correction, Add breakpoint) and lay the cable again.

- If the selection is not exactly two end points, FiberQ says "Select exactly 2 elements (of any
  type)!".
- The cable's From and To are the names of its end elements ("MH 4" for a manhole, "Pole POLE" for a
  pole). Their order follows how FiberQ reads the layers, not the order of your clicks.
- Each cable stores its ground length, its slack (the sum of its slack loops, 4.9) and its total
  length (length + slack). The map label shows the total.
- Cables between the same places lie exactly on top of each other. Use **Branch info** (4.15) to see
  how many pass a point.

### 4.9 Optical slacks

A slack loop is spare cable coiled up for later re-splicing. Its length counts in the cable's total
length. The slack commands are in the **Optical slacks** menu (the button shows an icon only).

**Generate terminal slacks at the ends of selected cables** adds a 20 m terminal loop at each end of
every selected cable, without clicking, and reports "Created N slacks." Running it twice adds two
more loops per cable, so run it once.

![A cable after Generate terminal slacks: its label shows 220 m, 180 m of cable and 40 m of slack](images/quickstart-slacks.png)

**Place terminal slack (interactive)** and **Place mid span slack (interactive)** place one loop
per click. **Optical Slack** on FiberQ Quick is the terminal version.

1. The dialog **Optical slack** asks for the **Type** (Terminal or Mid span), the **Length [m]**
   (whole metres, 1 to 200; it starts at 20) and the **Location** (Auto, Pole, Manhole or Object).
   Click OK.
2. Click on a cable. A click near a cable end puts the loop on the end; elsewhere it goes on the
   nearest point of the cable. The message bar says "Slack saved."
3. Click again for more loops with the same values. Press Esc to stop.

- **Auto** location takes the nearest pole or manhole, however far away it is.
- Each cable's slack is the sum of its loops, and its total length is its length plus that slack.
  Labels and the bill of materials use these values.
- To delete loops, use **Selection → Delete selected**: it updates the cable's totals. Deleting a loop
  or changing its length with QGIS's own tools, or removing it with Undo (FiberQ), leaves the cable's
  total out of date until you place another loop on that cable. From FiberQ 1.8.0, the totals follow
  when the slack layer is saved, except in a project that uses transaction groups (below).

From FiberQ 1.8.0:

- A slack loop, like a fibre break, also keeps its cable's FiberQ ID, in the column **Cable FiberQ
  UUID**, when that ID belongs to that cable alone. Opening a project adds the column to the slack
  and fibre break layers kept in a GeoPackage or another file, or in temporary layers; a layer that
  is being edited, or whose GeoPackage another program has locked, then gets it at the next open.
  A layer in a database such as PostgreSQL, or one that cannot be changed, keeps naming its cable by
  the cable's layer and feature number only, as in 1.7.0. For a GeoPackage that cannot be written,
  such as a read-only file, the **Log Messages** panel, tab **FiberQ**, says that the GeoPackage is
  read-only each time the project is opened.
- A column named `cable_uuid` that a slack or fibre break layer already has is FiberQ's Cable FiberQ
  UUID when FiberQ made it, or when it is a text column that is empty or holds the FiberQ ID of a
  cable in the project. Any other, such as a column of your own made before 1.8.0, stays as it is:
  FiberQ neither reads nor writes it and gives it no alias, the layer keeps naming its cables by
  their layer and feature number, as in 1.7.0, and the interchange bundle keeps its values in
  `fq_extra_json`. The **Log Messages** panel, tab **FiberQ**, says so once each time the project is
  opened.
- The cable's slack total, Validate project and the interchange bundle follow that FiberQ ID first.
  A loop keeps naming its cable when the cable layer is removed and added again, and when the cable
  was drawn with QGIS's own tools and saved after the loop was placed on it.
- **Place terminal slack (interactive)**, **Place mid span slack (interactive)** and **Generate
  terminal slacks at the ends of selected cables** put each loop into a slack layer that its cable's
  slack total counts: the one stored with the cable layer (in the same GeoPackage, say) when there is
  one, even when a copy of the slack layer in another data source, such as the Preview Map's, comes
  first in the project.
- When a loop's cable layer and feature number name another cable than its Cable FiberQ UUID does,
  Validate project warns under rule B3, for example "'Optical slacks' feature 7: its cable reference
  names 'Underground cables' feature 2 and its Cable FiberQ UUID names 'Underground cables' feature
  1; FiberQ follows the Cable FiberQ UUID".
- A cable drawn with QGIS's own tools and not saved yet gets its FiberQ ID when you place a loop on
  it, as an edit of the cable layer. QGIS's **Edit → Undo** on that layer takes the ID back when it
  reaches that edit, after it has undone the cable's slack and total length, which Place slack
  writes after it. The cable then gets another FiberQ ID when it is saved, and the loop names a
  cable that is gone, which Validate project reports under rule B1, as in 1.7.0.
- **Save all layers to GeoPackage** and **Auto save to GeoPackage** (section 2.2) can give a cable a
  new feature number. FiberQ then writes the cable's new layer and feature number into its loops and
  fibre breaks, and its FiberQ ID into an empty Cable FiberQ UUID when that ID belongs to that cable
  alone. Each of them saves the layers it moves before it moves the first one, so a loop or fibre
  break that you added or changed with QGIS's own tools, and had not saved, keeps naming the cable
  its feature number named before the save, and that cable's slack total counts the loop. A slack
  or fibre break layer that the save itself could not save keeps the old numbers, and the message
  bar names it. With Auto save, a slack or fibre break layer you are editing at that moment takes
  the change into your editing session, to be saved with it.
- When a loop's cable layer and feature number name another cable than its Cable FiberQ UUID does,
  such a save keeps them naming their own cable, under the number the save gives it, and the
  message bar counts the loop; Validate project lists it under rule B3. A loop on a cable whose
  FiberQ ID is empty, or held by another cable of the same layer, keeps its layer and feature
  number, which may then name another cable, and the message bar counts it too.
- A cable's slack and total length follow the loops you add, delete, change or move to another
  cable with QGIS's own tools, and a loop that Undo (FiberQ) removes: FiberQ updates the cable when
  the slack layer is saved. If you are editing the cable layer at that moment, the new values join
  your editing session, to be saved with it. **Delete selected** on a slack layer you are editing
  leaves the update to that save as well, so **Discard** leaves the cable as it was.
- In a project that uses transaction groups (**Project → Properties… → Data Sources**), none of this
  applies: Delete selected updates the cable at once, as in 1.7.0, while the loops that QGIS's own
  tools or Undo (FiberQ) change leave it as it is. Validate project reports a cable whose total no
  longer matches its loops under rule D4.

### 4.10 Optical relations and latent elements

**Relations** manages optical relations: named end-to-end links, such as a main link between two
sites, to which you assign cables. They are not QGIS layer relations.

1. Click **Relations**. The window **Optical relations management** opens.
2. **New relation**: type a Name, choose a Category (Main, Local, International, Metro network or
   Regional) and click OK.
3. Select a relation in the upper list, then one or more cables in the table below it, and click
   **Add to selected relation**. The map selection is not used, and the table names cables only by
   type and class, so cables of the same kind look alike. **Remove from relation** takes the selected
   cables out of it. **Delete relation** deletes the relation; the
   cables stay.
4. Close the window. Every action is stored at once, in the project file: save the project.

A cable can belong to several relations, but the lists show only the last one. A relation cannot be
renamed.

**List of latent elements** records, for each cable, the elements it passes through **without being
cut**: pass-through stops, for example a joint closure where only one tube is opened. It is data
only; nothing is drawn on the map.

1. Click **List of latent elements**. Each row is a cable: its ID, the relation it belongs to (Name),
   and the number of elements marked latent (M) and not marked (SM).
2. Tick a cable's box: it is selected and the map zooms to it.
3. Click **Edit**. The elements along the cable are listed from its start. Double-click a row to switch
   it between YES (passes through uncut) and NO.
4. Click **Save**, then **Close**.

- The marks are stored in the project file: save the project.
- They are tied to the layer and feature number of the cable and of each element, so they come loose
  when an element changes type or when its cable is cut (Cut infrastructure). Check them after such
  changes.
- From FiberQ 1.8.0, the marks stay on their cable after Save all, a re-added layer and Change
  element type, and a relation keeps its cables after Save all and a re-added layer. For a re-added
  layer, save the project once with FiberQ 1.8.0 before you remove the layer: the marks and the
  relations then keep the FiberQ ID of each cable and element they name, when that ID belongs to it
  alone.
- From FiberQ 1.8.0, the marks of a cable you delete are not given to the cable that takes its feature
  number, after Save all for example: FiberQ keeps them with the deleted cable's FiberQ ID.
- From FiberQ 1.8.0, when Cut infrastructure cuts a cable and you save the cable layer, the new part
  joins the cable's relations next to the part it was cut from, and the marks of the elements along
  the new part move to it (section 4.15). Save the project to keep them.
- Elements count as "along the cable" within 5 map units of it.

### 4.11 Buildings: Drawing object

Buildings and premises are polygons in the **Objects** layer. The tools are in the **Drawing object**
menu (the button shows an icon only).

- **Object in 3 points**: click two corners (one side), then a third point for the width. Good for
  rectangular buildings at any angle.
- **Object in N points**: click each corner, then right-click to finish (at least three corners).
- **Object in N points (90°)**: like N points, but every new side is made horizontal or vertical. The
  right angles follow the map's axes, so use Object in 3 points for a building that is turned on the
  map.
- **Digitized object (from selection)**: copies a polygon you have selected in another layer, such as a
  cadastre or OpenStreetMap buildings layer, into Objects. Make that layer active and select the
  polygon first; only the first selected polygon is copied. The outline is copied without
  reprojection, so the source layer must use the project's coordinate system (2.1); reproject it
  first if needed.

Each tool then opens **Object data**: Type, Number of floors, Number of underground floors, Street,
Number, Name/Description and Note. Corners land exactly where you click; there is no snapping.
Buildings travel in interchange bundles.

### 4.12 Service areas

A service area is a polygon around the part of the network that serves one area. Service areas are
saved in the **Service Area** layer with their name, area and perimeter.

**Create Service Area** builds one from a selection.

1. Clear the selection, then select the features of the area, for example its drop cables and
   termination outlets.
2. Click **Create Service Area**, type a **Service Area Name**, set the **Margin (buffer)** and click
   OK.
3. FiberQ buffers every selected feature by the margin, merges the buffers, and reports "Created: N
   polygon(s) in "Service Area" layer."

- The margin is applied in map units. In a projected system in metres (2.1) that is metres.
- Every selected feature on every layer is used, hidden layers included. Clear old selections first.

**Draw Service Area Manually** draws one by hand: click each corner (Backspace removes the last
one), right-click to finish, then type a name.

The area and perimeter are measured when the polygon is made. Recalculate lengths… does not update
them.

### 4.13 Pictures and drawings

You can link a picture (a site photo, for example) or a CAD drawing to any feature.

These commands use the selection of the **active layer**: click the element's layer in the Layers
panel, then select the elements with QGIS's selection tools. Smart selection does not change the
active layer.

- **Import picture to element**: choose an image file (JPG, PNG or GIF). FiberQ says "Image linked to
  N element(s)." From then on, clicking such an element with most map tools opens its picture in a
  window. Right after linking, a picture viewer tool is active; choose another tool, such as Pan, to
  leave it.
- **Clear picture from element** removes the link. The image file is not deleted.
- **Drawings → Add drawing…**: choose a DWG or DXF file, then a sub-layer of the **Drawings** group
  (Joint Closures, Customers, TB, OTB, ODF or Other). FiberQ says "Drawing is associated with N
  feature(s)." In 1.7.0 only the link is stored: the drawing is not shown on the QGIS map.
- **Drawings → Open drawing (by click)**: click an element to open its drawing in your computer's
  default program for that file type. Press Esc to stop.
- **Drawings → Clear drawing from element** removes the link.

The links are the files' full paths, stored in the project file: save the project. A link breaks
when the file moves, on another computer, and when its feature is replaced: Change element type
moves it to another layer, and Cut infrastructure replaces a line with two new ones. From FiberQ
1.8.0, Cut infrastructure keeps the line as its longer part, so the line's pictures and drawings
stay with that part, which keeps the feature number.

### 4.14 Selection tools

The **Selection** menu has three commands.

- **Smart selection (Multiple Layers)** selects features on several FiberQ layers with one tool,
  without changing the active layer. Each click selects or deselects the nearest feature and marks it
  with a small blue cross. Where features lie close together, elements and joint closures win over
  poles and manholes, then lines, then polygons. Right-click or press Esc to stop; the selection
  stays. It cannot select slack loops or fibre breaks (use QGIS's Select Features for those), and it
  does not skip hidden layers. Where a cable lies exactly on a route, a click may pick either line: to
  be sure of a cable, click its layer in the Layers panel and use QGIS's Select Features.
- **Clear selection** deselects everything, on every vector layer.
- **Delete selected** deletes the selected features from **every** layer that has a selection, FiberQ's
  or not, hidden or not. It asks no question. On a layer that is not in edit mode it saves at once and
  cannot be undone; on a layer already in edit mode, the deletion is saved when you save that
  layer's edits. Run Clear
  selection first, then select only what should go. Deleting a cable, route or element does not delete
  what refers to it, such as the cables at a deleted element.

### 4.15 More tools

**Cut infrastructure** (also in **Plugins → FiberQ**) splits a line in two at the point you click: a
route, a duct or a cable.

1. In the Layers panel, click the layer you want to cut. For a cable this is required: otherwise the
   click cuts the route under the cable.
2. Click **Cut infrastructure** and move along the line; a red cross shows the cut point.
3. Left-click. The message bar says what was cut: from FiberQ 1.8.0 it names the line, for example
   "Underground cables 'C-12' (ID 7) was cut: …"; in 1.7.0 it says "Cut in layer: …". Right-click or
   press Esc to stop.
4. Save the layer's edits (**Layer → Save Layer Edits**). Until then QGIS's own Undo can reverse the
  cut.

Both halves copy every attribute of the original, get new identities and have their lengths
recalculated. Slack loops, fibre breaks, relations and pass-through marks tied to a cut cable come
loose, and the cut cable's slack is counted on both halves; check them after a cut.

From FiberQ 1.8.0 the longer part keeps the cable's FiberQ ID, the shorter part gets a new one, and
each part's slack is its own loops; slack typed by hand beyond the loops stays on the longer part.
The longer part stays the same feature and keeps its feature number. The shorter part is a new
feature with every attribute of the line, and gets its feature number when you save. Both have their
lengths recalculated. A line of several parts keeps all of them, and curves and Z and M values are
kept. The message bar gives the length of each part, for example "Underground cables 'C-12' (ID 7)
was cut: the 120.0 m part keeps its FiberQ ID and the 80.0 m part is a new feature. Save Underground
cables to keep the cut, or take it back with QGIS's Undo." Nothing is cut when you click at an end
of the line, when the layer cannot be edited, or when the new part would break a NOT NULL or UNIQUE
rule of the layer's data source. In QGIS 3.22 nothing is cut either when a column was added to the
layer's data source after the line, while the line was not saved yet, and the layer already had a
column added in that edit session: until you save the layer, the line's values do not line up with
the layer's columns. The message bar says why.

From FiberQ 1.8.0 the slack loops, fibre breaks, relations and pass-through marks tied to a cut
cable follow its parts when you save the cable layer; until then they stay tied to the longer part,
so QGIS's Undo can still take the cut back. When something is tied to the cable, the message bar
adds "When you save, its slack loops, fibre breaks, relations and pass-through elements follow the
two parts." At the save, each slack loop and fibre break moves to the part it lies on (one at the
cut stays on the longer part), and a fibre break on a part that no longer starts where the cable
started is measured again from that part's start. The new part joins each relation of the cable,
next to the part it was cut from, and the pass-through marks along it move with it. Each part's
slack is then its own loops, the slack typed by hand before the cut staying on the longer part. A
slack total you type on a part after its last cut stays as you typed it, unless it is the total the
cut gave that part or the sum of the loops tied to it until the save (for the new part, 0 m unless
you placed loops on it after the cut): that part is then counted as above. When FiberQ cannot tell
the loops of a part you cut again before saving from those of the cable's other parts, as next to a
copy of a part of the cable that you pasted and have not saved, a slack total you typed on that part
since its last cut stays as you typed it on the longer part, the shorter part gets its own loops,
and Validate project reports the longer part under rule D4 when its slack is not the sum of its
loops (while the copy still holds that part's FiberQ ID, as in a project that uses buffered
transaction groups, rule B4 reports the copy instead). The slack total FiberQ itself writes on a
part, as Place slack and Generate terminal slacks do, is not one you type, also when you cut that
part again before saving. A part you cut again before saving counts as a part of the same cable. If
you are still editing the cable, slack or
fibre break layer at that moment (Save Layer Edits keeps editing), the changes join your edits, and
the message bar names the layers to save. When the save happens as the project closes, the slack
loops and fibre breaks still move, also in a layer you are still editing, unless that layer has
unsaved changes or is in a transaction group: then they stay with the longer part, as the relations
and pass-through marks do, and FiberQ's log says so. When another
cable also holds the cable's FiberQ ID, and will still hold it once you save, all of its slack, and
its slack loops, fibre breaks, relations and pass-through marks, stay on the longer part, and the
message bar names the other cable.

**Fiber break** marks a fibre fault. Click at the fault: FiberQ adds a point on the nearest cable,
in the **Fiber break** layer, and reports the cable and the distance along it from its start (the
From end), without slack. The cable itself is not changed. There is no search radius: the click
always lands on the nearest cable, however far away.

**Branch info** shows what passes a point. Click on a cable: the message bar lists the number of
cables there by type and fibre count, for example "Cables at click: 3 | 2× Optical 12f; 1× Optical
48f", with the summed length of those cables (each whole cable, not only the piece at the click). Right-click or Esc stops it.

**Recalculate lengths…** (only in **Plugins → FiberQ**) rewrites the stored lengths of routes,
cables (length and total) and pipes from their drawn geometry. It first shows how many features will
change and the largest change, and asks. It needs a project ellipsoid (2.1), skips layers that are in
edit mode, and cannot be undone. Since FiberQ 1.6.0, lengths follow geometry edits by themselves, so
this is mainly for older projects, imports and edits made outside QGIS.

**Color catalog** manages the project's colour codes: named, ordered lists of fibre and tube colours,
such as TIA-598-C. Their names, and three fixed names FiberQ always adds, are offered as **Color code** when you
lay a cable.

- **+** makes a new catalogue from the 12 standard colours, which you can remove or reorder. **✎**
  edits the selected catalogue, and **-** deletes it without asking.
- **Import** and **Export** read and write a catalogue as a JSON file. Colours beyond the 12 standard
  ones can only come in through Import.
- Editing a catalogue (✎, then OK) resets each colour to the standard shade of the same name, and
  turns grey any colour whose name is not one of the 12 standard ones: imported colours, and Pink in
  the built-in TIA-598-C. To change an imported catalogue, edit its JSON file and import it again.
- **Save** stores the catalogues in the project (save the project to keep them); **Close** discards
  the changes.

---

## 5. Checking the design: Validate project

**Validate project** (on the FiberQ Toolbar and in **Plugins → FiberQ**) runs fifteen checks
(fourteen before FiberQ 1.8.0) over the whole project: topology, references between features,
feature identity, required attributes, allowed values, length coherence, coordinate systems and
geometry health. It only reads your project, so it is safe to run at any time.

1. Click **Validate project**. The **FiberQ validation** panel opens on the right, and the message bar
   gives the headline, for example "2 error(s), 5 warning(s), 1 info", or "Validation found no issues (15 rules,
   5 layers)."
2. Each row is one finding: Severity, Rule, Layer, Feature and Message. Filter by severity, layer or
   rule. Double-click a row to centre the map on the finding.
3. Fix what it finds, then click **Re-run**. The panel does not refresh by itself.
4. **Export report…** saves the result as HTML (for a hand-over), JSON (for tools) or CSV (for
   spreadsheets).

![The FiberQ validation panel after validating the demo project: 4 errors, 10 warnings and 1 info](images/validation-demo.png)

The [demo project](samples/README.md) has faults planted on purpose; validating it gives the panel
above.

When rule D3 reports stored lengths that differ from the drawn geometry, run **Plugins → FiberQ →
Recalculate lengths…** (4.15); if you ran Validate project earlier in this session, it validates again and shows the panel. After **Project → New**,
the panel still shows the previous project's result until you run it again.

The [validation guide](validation-guide.md) explains every check and what to do about each finding;
the [validation rules](validation-rules.md) give the detail of each rule.

---

## 6. Outputs

### 6.1 BOM report (XLSX/CSV)

**BOM report (XLSX/CSV)** counts the features of every point and line layer and totals the line
lengths and slack.

1. Click **BOM report (XLSX/CSV)**. A window opens with two tabs.
2. **By Layers** has one row per layer: Layer, Type (Line or Point), Number of elements, Length [m],
   Slack [m] and Total [m].
3. **Summary** gives the total length of lines, the total slack, the two together and the number of
   point elements, followed by a note for anything the report could not use.
4. **Export (.xlsx / .csv)** saves the report. Excel output needs the Python module `xlsxwriter`;
   without it, FiberQ offers CSV only.

![The BOM report of the quickstart's design, tab By Layers](images/bom.png)

- The report has one row per layer, with no breakdown by cable type or fibre count and no prices.
- Every point and line layer counts, FiberQ's or not. Polygon layers, such as Objects and Service
  Area, are left out.
- "Total length of lines" adds routes, pipes and cables together. Read the cable lengths from the
  cable layers' rows.
- The report trusts stored lengths, so validate first and run Recalculate lengths… if rule D3
  reports differences. The window does not refresh: close it and open it again after edits.

### 6.2 Optical schematic view

**Optical schematic view** opens a separate window that draws the network as a diagram: named
elements as nodes, and cables and pipes as coloured lines between them. It changes nothing in the
project.

![The optical schematic view of the quickstart's design](images/schematic.png)

- **Pan** (on by default), the mouse wheel, **Zoom +**, **Zoom −** and **Fit** move around the
  drawing.
- **Find element…** with **Center** finds a node by name.
- The second row filters what is drawn: **Match map styling** (real positions instead of the
  schematic layout), **Backbone**, **Distributive**, **Drop**, **Underground**, **Aerial**, **Show
  labels**, **Cap ≥**, **Cap ≤** and **Relation contains…**. Click **Apply** to redraw with them.
- **PNG**, **JPG** and **SVG** export the whole drawing.
- The window can stay open while you edit: it redraws itself after each saved change.

The drawing is built from names. One node is drawn per element name, so unnamed elements are not
drawn and two elements with the same name become one node. A cable or pipe is drawn between the
nodes named in its From and To. Give every element a unique name (4.7). FiberQ's cables store a
fibre count rather than a capacity, so leave **Cap ≥** and **Cap ≤** at 0 to see them.

### 6.3 Export selected and Export all

The **Export selected** button writes one layer, the active one, to a new file for another program,
such as Google Earth, a GPS device or another GIS. Open its arrow to choose:

- **Export selected...**: only the selected features of the active layer;
- **Export all...**: every feature of the active layer.

1. Click the layer in the Layers panel (and, for Export selected, select features on it).
2. Choose the command, then the format in **Select output format:**: GeoPackage, KML/KMZ or GPX.
3. Choose the file name. FiberQ confirms the export.

- The KML/KMZ choice always writes a KML file, never KMZ.
- Export into a new file. Never export into the project's own GeoPackage: the file would be
  overwritten.

### 6.4 Interchange bundle: Export and Import

**Plugins → FiberQ → Export interchange bundle…** writes the whole design as an open interchange
bundle: a GeoPackage (complete), or a folder of GeoJSON files (without the relations and the
pass-through elements). Features are keyed by their FiberQ identity and keep their links: which
cable a slack loop belongs to, the pass-through elements, the optical relations. From FiberQ 1.8.0,
when two features share a FiberQ identity (Validate project reports it), their relations and
pass-through elements are left out, and the export says how many identities are shared. Your project
is not changed. Use it to hand a design to another tool or to archive it.

**Plugins → FiberQ → Import interchange bundle…** reads a GeoPackage bundle into the open project.
An import adds features and never updates them: a feature that is already in the project (with the
same identity) is left as it is. To see a colleague's version exactly as they sent it, import it into
a new project. Layers the import creates are temporary: save them (2.2).

The [interchange guide](interchange-guide.md) explains what a bundle carries and what survives the
trip.

---

## 7. Large projects, and when something fails

FiberQ 1.6.0 made the operations that were slow on large projects fast: on a generated test city of
88,622 features, opening the Optical schematic view went from 16 min 39 s to 11.3 s. The
[performance report](performance.md) has every measurement.

When FiberQ cannot finish something, for example because a file is locked or a GeoPackage is
read-only, it says so in the message bar and tells you what to do. More detail goes to the **Log
Messages** panel (**View → Panels → Log Messages**), tab **FiberQ**. For still more detail, start
QGIS with the environment variable `FIBERQ_LOG_LEVEL=DEBUG`.

---

## 8. Pro features (optional)

Two buttons belong to **FiberQ Pro**, a separate paid edition that is not part of the
NLnet-funded work. Everything else in FiberQ is free and never asks for a key.

- **Publish to PostGIS** copies one layer, with all of its features, into a new table of a
  PostgreSQL/PostGIS database. It never overwrites or appends to an existing table.
- **Preview Map** opens a window that shows the FiberQ layers of a shared PostGIS database over a
  basemap, to look at a shared network and load its layers into your project.

The first time you click either one, FiberQ asks for a licence key ("Preview Map and Publish to
PostGIS are part of FiberQ Pro."). Both read the database connection from `config.ini` in the
FiberQ plugin folder. A plugin update replaces that file, so keep a copy of your settings, and note
that a password written there is stored as plain text. In 1.7.0, a layer published with Publish to
PostGIS does not appear in the Preview Map.

---

## 9. Help and troubleshooting

| Problem | What to do |
|---|---|
| "Select exactly 2 elements (of any type)!" when laying a cable | An old selection is still active. Use Selection → Clear selection, then select only the two ends. |
| "Joint closures or elements are not at the ends of the same route or connected routes." | An end element is not on a route vertex, or the routes do not meet at a vertex. Run Route correction, split the route under the element with Add breakpoint, then lay the cable again. Keep the whole path on screen. |
| My layers are gone after closing QGIS | They were temporary. Turn on Auto save to GeoPackage, or use Save all layers to GeoPackage, and save the project (2.2). |
| A tool made a new, empty layer | A FiberQ layer was renamed. Give it its standard name back (2.3). |
| Distances and tolerances behave oddly | The project uses degrees. Switch to a projected system in metres (2.1). |
| Undo (FiberQ) does not reverse a change | It reverses only the additions of the tools listed in 2.5. |
| A cable's total length is wrong after deleting a slack loop | Delete loops with Selection → Delete selected, or place another loop on that cable to update it (4.9). From FiberQ 1.8.0, it is updated when the slack layer is saved; in a project that uses transaction groups, Validate project reports it under rule D4 (4.9). |

**Show shortcuts** on the FiberQ Toolbar opens a small window about keyboard shortcuts. Its text is
out of date in 1.7.0, and the button will be removed in a later version; use the toolbar buttons.

Questions and problems: open an issue at <https://github.com/vukovicvl/fiberq/issues>. Please
include your QGIS version, the FiberQ version (Help / About) and what the message bar or the FiberQ
log said.

---

## 10. Reference: every toolbar button and menu entry

### FiberQ Toolbar

From the language button to Export selected:

| Button | What it does | See |
|---|---|---|
| English (the language button, menu Interface language: English, Srpski) | Chooses FiberQ's language | 1.4 |
| FiberQ | A label that marks the toolbar | 1.4 |
| Undo (FiberQ) | Removes the last feature a FiberQ tool added | 2.5 |
| Redo (FiberQ) | Puts back what Undo removed | 2.5 |
| Help / About | Version, contact and links | 2.6 |
| Publish to PostGIS | Copies a layer into a PostGIS table (Pro) | 8 |
| Cable laying | Menu: Underground and Aerial, each with Backbone, Distribution and Drop | 4.8 |
| Routing | Menu of the route tools and Add pole | 4.3, 4.5 |
| Placing elements | Menu of the joint closure and the twelve element types | 4.7 |
| Ducting | Menu: manholes and pipes | 4.4, 4.6 |
| Selection | Menu: Smart selection, Clear selection, Delete selected | 4.14 |
| Optical slacks | Menu of the slack tools (icon only) | 4.9 |
| Drawings | Menu: link, open and clear CAD drawings | 4.13 |
| Drawing object | Menu of the building tools (icon only) | 4.11 |
| Optical schematic view | The network as a diagram | 6.2 |
| Import points | Point positions from a file | 4.2 |
| Export selected | Menu: Export selected..., Export all... | 6.3 |

From Locator to the end of the toolbar:

| Button | What it does | See |
|---|---|---|
| Locator | Finds an address on the map | 4.1 |
| Hide locator | Removes the red cross | 4.1 |
| Relations | Optical relations | 4.10 |
| List of latent elements | Pass-through elements per cable | 4.10 |
| Cut infrastructure | Splits a line in two | 4.15 |
| Fiber break | Marks a fibre fault on a cable | 4.15 |
| Color catalog | The project's colour codes | 4.15 |
| Save all layers to GeoPackage | Copies every vector layer into one GeoPackage | 2.2 |
| Auto save to GeoPackage | Writes temporary layers into the project's GeoPackage as they appear | 2.2 |
| Preview Map | A shared PostGIS network over a basemap (Pro) | 8 |
| Create Service Area | A service area around the selection | 4.12 |
| Draw Service Area Manually | A service area drawn by hand | 4.12 |
| Branch info | What passes a point | 4.15 |
| Show shortcuts | Out of date in 1.7.0; use the buttons | 9 |
| BOM report (XLSX/CSV) | Bill of materials | 6.1 |
| Validate project | The fifteen checks | 5 |
| Settings | FiberQ's settings | 2.4 |
| Change element type | Turns an element into another type | 4.7 |
| Move elements | Moves one feature | 4.7 |
| Import picture to element | Links a picture | 4.13 |
| Clear picture from element | Removes a picture link | 4.13 |

### The menus of the FiberQ Toolbar

| Menu | Entries | See |
|---|---|---|
| Cable laying | Underground: Backbone, Distribution, Drop. Aerial: Backbone, Distribution, Drop | 4.8 |
| Routing | Add pole, Create route, Merge selected routes, Import route from file, Add breakpoint, Create a route manually, Change route type, Route correction | 4.2, 4.3, 4.5 |
| Placing elements | Place Joint Closure, Place ODF, Place TB, Place Patch panel, Place OTB, Place Indoor OTB, Place Outdoor OTB, Place Pole OTB, Place TO, Place Indoor TO, Place Outdoor TO, Place Pole TO, Place Joint Closure TO | 4.7 |
| Ducting | Placing manholes, Place PE pipe, Place transition pipe | 4.4, 4.6 |
| Selection | Smart selection (Multiple Layers), Clear selection, Delete selected | 4.14 |
| Optical slacks | Place terminal slack (interactive), Place mid span slack (interactive), Generate terminal slacks at the ends of selected cables | 4.9 |
| Drawings | Add drawing…, Open drawing (by click), Clear drawing from element | 4.13 |
| Drawing object | Object in 3 points, Object in N points, Object in N points (90°), Digitized object (from selection) | 4.11 |
| Export selected (menu title Export) | Export selected..., Export all... | 6.3 |

### FiberQ Quick

| Button | Same as | See |
|---|---|---|
| Place Pole | Routing → Add pole | 4.3 |
| Place Manhole | Ducting → Placing manholes | 4.4 |
| Create Route | Routing → Create route | 4.5 |
| Aerial Cable | Cable laying → Aerial → Backbone | 4.8 |
| Underground Cable | Cable laying → Underground → Backbone | 4.8 |
| Place ODF | Placing elements → Place ODF | 4.7 |
| Place OTB | Placing elements → Place OTB | 4.7 |
| Place TO | Placing elements → Place TO | 4.7 |
| Optical Slack | Optical slacks → Place terminal slack (interactive) | 4.9 |
| Undo (FiberQ) | Undo (FiberQ) on the FiberQ Toolbar | 2.5 |

### Plugins → FiberQ

| Entry | See |
|---|---|
| Help / About | 2.6 |
| Publish to PostGIS | 8 |
| Cut infrastructure | 4.15 |
| Validate project | 5 |
| Recalculate lengths… | 4.15 |
| Export interchange bundle… | 6.4 |
| Import interchange bundle… | 6.4 |
| Settings | 2.4 |

---

*FiberQ is free software under the GPL-3.0-or-later licence. Source, issues and releases:
<https://github.com/vukovicvl/fiberq>.*

*This user guide and its pictures © 2026 by Vladimir Vukovic are licensed under CC BY 4.0
(<https://creativecommons.org/licenses/by/4.0/>) or, at your option, under GPL-3.0-or-later
(<https://www.gnu.org/licenses/gpl-3.0.html>). Parts of the QGIS interface seen in the pictures
keep their own licences, and the FiberQ and QGIS names and logos are not covered.*

*This user guide and the quickstart were developed with support from the [NLnet](https://nlnet.nl)
NGI Zero Commons Fund.*
