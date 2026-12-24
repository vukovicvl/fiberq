# FiberQ 1.7.0 quickstart

A first FTTH design in eleven steps: four manholes in a row, the route through them, an ODF and an
OTB, one cable with its slack loops, then the check and the outputs. It takes about fifteen minutes.
The [user guide](user-guide.md) explains every tool in full.

**1. Install FiberQ.** In QGIS 3.22 or later, open **Plugins → Manage and Install Plugins…**, search
for **FiberQ** and click **Install Plugin**.
*You will see* the **FiberQ Toolbar** and the shorter **FiberQ Quick** toolbar.

![The FiberQ Toolbar](images/toolbar-fiberq.png)

![The FiberQ Quick toolbar](images/toolbar-quick.png)

**2. Start a project in metres.** Choose **Project → New**, then **Project → Properties…**. Under
**CRS**, pick a projected system in metres for your area (your national grid or a UTM zone). Under
**General**, choose an ellipsoid. Save the project in a new folder (**Project → Save**).
*You will see* the coordinate system's code in the bottom right corner of QGIS.

**3. Keep your layers.** Click **Auto save to GeoPackage** on the FiberQ Toolbar and accept the
suggested `Telecom.gpkg`.
*You will see* "Autosave on GeoPackage." in the message bar. Every layer FiberQ creates from now on
is saved in that file.

**4. Place four manholes.** Open **Ducting → Placing manholes**. Pick **Standard cable manhole** and
click OK. Type `1` as the **Manhole ID**, leave **Auto-increment** ticked and click OK. Click once
on the map. QGIS now zooms in close on this first manhole, because it is the first layer of the
project: zoom out with the mouse wheel until the map shows a few hundred metres again. Then click
three more times, in a row to the right of the first manhole, and press Esc.
*You will see* four manholes labelled MH 1 to MH 4, and "Manhole placed: …" after each click.

![Four manholes, MH 1 to MH 4](images/quickstart-manholes.png)

**5. Build the route.** Open **Selection → Smart selection (Multiple Layers)** and click the four
manholes, then press Esc. Open **Routing → Create route**, pick **Underground** and click OK.
*You will see* "Route has been created!" with the route's length, and a dashed line through the four
manholes. Click OK, then open **Selection → Clear selection**.

![The route through the four manholes](images/quickstart-route.png)

**6. Place an ODF and an OTB.** Open **Placing elements → Place ODF** and click on MH 1: the element
snaps onto it. Type the name `ODF 1`, click OK, click OK again on "Element placed!", then press Esc.
In the same way, use **Place OTB** on MH 4 with the name `OTB 1`.
*You will see* the ODF symbol on MH 1 and the OTB symbol on MH 4. Where two names would overlap,
QGIS shows only one of them.

![The ODF on MH 1 and the OTB on MH 4](images/quickstart-elements.png)

**7. Lay a cable.** Open **Selection → Clear selection**, then **Selection → Smart selection
(Multiple Layers)**, click ODF 1 and OTB 1, and press Esc. Open **Cable laying → Underground →
Distribution**. In **Cable parameters**, set **Number of tubes** to 2 and **Fibers per tube** to 12,
and click OK.
*You will see* "Cable has been laid along the route!" and a red dashed cable along the route.

![The cable from ODF 1 to OTB 1, 180 m long](images/quickstart-cable.png)

**8. Add the slack loops.** Open **Selection → Clear selection**. In the Layers panel, click
**Underground cables**, then choose QGIS's **Edit → Select → Select Feature(s)** and click the cable.
Open **Optical slacks → Generate terminal slacks at the ends of selected cables**.
*You will see* "Created 2 slacks." The cable's label now shows its length plus 40 m of slack.

![The Layers panel with Underground cables clicked](images/layers-panel.png)

![The cable with a slack loop at each end: 180 m of cable and 40 m of slack make 220 m](images/quickstart-slacks.png)

**9. Check the design.** Click **Validate project**.
*You will see* the **FiberQ validation** panel, and "Validation found no issues (15 rules, 6
layers)." in the message bar. FiberQ 1.7.0 runs 14 rules; rule D4 came in FiberQ 1.8.0. When a
design has findings, the panel lists them: double-click one to go to it, fix it, and click
**Re-run**. **Export report…** saves the result as an HTML report.

![The FiberQ validation panel: no issues found](images/quickstart-validation.png)

**10. Produce the outputs.** Click **BOM report (XLSX/CSV)** to see the bill of materials, and
**Export (.xlsx / .csv)** to save it. Click **Optical schematic view** to see the network as a
diagram, and **PNG** to save it as a picture.
*You will see* one row per layer in the bill of materials, and ODF 1 linked to OTB 1 in the
schematic.

![The bill of materials: one row per layer](images/bom.png)

![The optical schematic view: ODF 1 linked to OTB 1](images/schematic.png)

**11. Save.** Choose **Project → Save**.
*You will see* no question about unsaved layers when you close QGIS, because the layers are in
`Telecom.gpkg`.

What next: the [user guide](user-guide.md) covers poles and aerial cables, ducts, joint closures,
optical relations, buildings, service areas, and the interchange bundle that takes a design to
another tool.

---

*FiberQ is free software under the GPL-3.0-or-later licence. Source, issues and releases:
<https://github.com/vukovicvl/fiberq>.*

*This quickstart and its pictures © 2026 by Vladimir Vukovic are licensed under CC BY 4.0
(<https://creativecommons.org/licenses/by/4.0/>) or, at your option, under GPL-3.0-or-later
(<https://www.gnu.org/licenses/gpl-3.0.html>). Parts of the QGIS interface seen in the pictures
keep their own licences, and the FiberQ and QGIS names and logos are not covered.*

*This quickstart was developed with support from the [NLnet](https://nlnet.nl) NGI Zero Commons
Fund.*
