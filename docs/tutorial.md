# FiberQ 1.7.0 tutorial

A finished FTTH design to explore, check and extend, in thirteen steps: open a small
neighbourhood network and look at what it holds, find and fix the one fault in it, connect a new
customer with a drop cable and its slack loops, then produce the outputs and hand the design over.
It takes about twenty minutes. You need QGIS 3.22 or later with FiberQ 1.7.0 installed (step 1 of
the [quickstart](quickstart.md)). The [user guide](user-guide.md) explains every tool in full.

**Relations**, **List of latent elements**, **Validate project**, **BOM report (XLSX/CSV)** and
**Optical schematic view** are buttons on the **FiberQ Toolbar**; **Selection**, **Cable laying**
and **Optical slacks** are buttons there that open menus. After the language button and the label
FiberQ, the toolbar shows icons only: hold the mouse over a button to see its name, which for
**BOM report (XLSX/CSV)** reads BOM report, without (XLSX/CSV). On a narrow screen the last buttons
sit behind the toolbar's » arrow (user guide, 1.3).

**1. Get the data.** Download `FiberQ-Tutorial-Data.zip` from the FiberQ documentation page,
<https://www.fiberq.net/documentation/#tutorial>, and unzip it into a folder where you can write.
*You will see* a folder, `FiberQ-Tutorial-Data`, with `tutorial.qgz`, `tutorial.gpkg` and
`README.md` in it. The [tutorial-data](tutorial-data/) folder of the FiberQ repository holds the
same three files. Keep `tutorial.qgz` and `tutorial.gpkg` together: the project reads its layers
from the GeoPackage. The steps below change the GeoPackage, so keep the zip to start again.

**2. Open the project.** Choose **Project → Open…** and open `tutorial.qgz`.
*You will see* a small neighbourhood: a central office on the left, Station Road running east
near the bottom of the map, two streets branching off it to the north, Linden Street on the left
and Mill Lane on the right, and seven buildings with their customers. The map labels the network,
not the streets. The Layers panel lists 24 layers, which hold 74 features: every kind of layer
FiberQ has. The bottom right corner of QGIS shows EPSG:32634, the project's coordinate system. The
project file was saved by QGIS 3.44.15, and other versions of QGIS say so in the message bar: an
older one warns that the file was created by a newer version of QGIS and could not be completely
loaded, and a newer one, QGIS 4 included, says that it will update the file when you save it.
These are QGIS's own notices, and you can close them: the layers and FiberQ's project settings
load in full.

**3. Look around.** The cables are drawn by class: backbone in dark blue, distribution in red and
drop in brown, dashed where they run underground. Click **Relations**. The window **Optical
relations management** lists one optical relation, Linden Street, of category Local, and in the
table below it two cables show Linden Street in the column Relation. Close the window. Click
**List of latent elements**. The row with ID 2, Name Linden Street and M 1 is the cable from JC 1
to Outdoor OTB 1: click its **Edit**.
*You will see* the window **Latent elements - editing** with the elements along the cable: its two
ends, JC 1 and Outdoor OTB 1, marked NO, and between them TB 1, marked YES: the cable passes this
terminal box without being cut. From FiberQ 1.8.0 the window leaves out the cable's own two ends.
Click **Cancel**, then **Close**.

**4. Check the design.** Click **Validate project**.
*You will see* the **FiberQ validation** panel with one finding: Warning, rule D3, layer
Underground cables, feature 4, "Stored duzina_m (360.13) does not match the drawn geometry
(320.13)". The message bar says "0 error(s), 1 warning(s), 0 info". The cable from JC 1 to OTB 1
still stores the length of an older, longer path. Double-click the finding to go to the cable.

**5. Fix the length.** Open **Plugins → FiberQ → Recalculate lengths…**.
*You will see* "Recalculate stored lengths?", with "1 feature(s) will have their stored length
rewritten from the drawn geometry.", "Underground cables: 1" and "Largest change: duzina_m 360.13
-> 320.13 on Underground cables". Click **Yes**.
*You will see* "Recalculated lengths on 1 feature(s)." FiberQ then validates again, because you
validated in step 4: "Validation found no issues (15 rules, 24 layers)." FiberQ 1.7.0 runs 14 rules;
rule D4 came in FiberQ 1.8.0.

**6. Pick the ends of a new drop.** A new customer at Station Road 24 is waiting for service: its
termination outlet, TO 2, has no cable yet (a label "82 m" near it, if your map shows one, belongs
to the drop to TO 1). The drop comes from OTB 1, at the east end of Station Road. Open
**Selection → Clear selection**, then **Selection → Smart selection (Multiple Layers)**. Click the
middle of OTB 1's blue circle, then TO 2's green triangle halfway between its tip and its base:
each click turns what it selects yellow and leaves a small blue cross over the spot. In a small
window the cross can hide that yellow: OTB 1's shows when you click TO 2. If you cannot see TO 2
turn yellow, or its building, its service area or the short route below it turns yellow instead,
click the same spot again to clear what it selected, then, without moving the mouse, zoom out two
steps with the mouse wheel, click again and zoom back in two steps. Press Esc.
*You will see* OTB 1 and TO 2 selected.

**7. Lay the drop.** Open **Cable laying → Underground → Drop**. In **Cable parameters**, **Cable
class** already says Drop. Set **Number of tubes** to 1 and **Fibers per tube** to 2, so that
**Total fibers** shows 2, and click OK.
*You will see* "Cable has been laid along the route!" and a brown dashed cable from OTB 1, 30 m
west along Station Road and 12 m north to Station Road 24, labelled "42 m" and "Optical 2f".

**8. Add its slack loops.** Open **Selection → Clear selection**. In the Layers panel, click
**Underground cables**, then choose QGIS's **Edit → Select → Select Feature(s)** and click the new
cable on its short stretch north to TO 2: along Station Road it lies on two other cables. Open
**Optical slacks → Generate terminal slacks at the ends of selected cables**.
*You will see* "Created 2 slacks." The cable's label now says "82 m": 42 m of cable and 40 m of
slack, a 20 m loop at each end.

**9. Check again and save the report.** Click **Re-run** in the panel.
*You will see* "Validation found no issues (15 rules, 24 layers)." and, in the panel, "No issues
found — 15 rules ran over 24 layers, 77 features." Click **Export report…**, save
`tutorial-validation.html` in the tutorial folder and open it in a web browser.
*You will see* "Saved HTML report to tutorial-validation.html" in the message bar, and at the top
of the report its verdict: "No errors — project is structurally sound".

**10. Read the bill of materials.** Click **BOM report (XLSX/CSV)**.
*You will see* one row per point and line layer on **By Layers**: Underground cables now counts 11
elements, 1221.731 m of cable and 90.000 m of slack. **Summary** says "Total length of lines:
3261.790 m", "Total slack (reserves): 90.000 m", "Line + slack: 3351.790 m" and "Total number of
point elements: 33". The total of lines adds routes, ducts and cables together (user guide, 6.1).
Close the window.

**11. See the schematic.** Click **Optical schematic view**.
*You will see* the network as a diagram of 24 named nodes and 20 lines: 14 cables, each labelled
with its length, and 6 ducts, dashed. Your drop links OTB 1 and TO 2, labelled 42.0 m. The five
poles have no names of their own, so they are drawn as one node, Pole POLE (user guide, 4.3).
Close the window.

**12. Hand the design over.** Open **Plugins → FiberQ → Export interchange bundle…**, keep the
name `FiberQ_bundle.gpkg` in the tutorial folder and the type **GeoPackage bundle**, and click
Save.
*You will see* "Wrote FiberQ_bundle.gpkg — 24 layer(s), 77 feature(s), 4 side-car row(s)". The
four side-car rows carry the optical relation, its two cables and the pass-through element.

**13. Open the bundle in a new project.** Choose **Project → New**. If QGIS asks whether to save the
project, click **Discard** (on macOS, **Don't Save**): the changes are already saved in
`tutorial.gpkg`. Open **Plugins → FiberQ → Import interchange bundle…**, go to the tutorial
folder (the window opens in your home folder) and open `FiberQ_bundle.gpkg`.
*You will see* "Imported FiberQ_bundle.gpkg — 24 layer(s), 77 feature(s)" and the design's
features again, in EPSG:32634. The bundle carries the data, not the project's styles: the cables
come back in FiberQ's colours and with their labels, the other layers in QGIS's default colours
and without labels. The import draws the service areas above most other layers, so they cover the
customers' buildings, the poles, the aerial cables and most other elements inside them: untick
**Service Area** in the Layers panel to see the poles and the aerial cables. Click **Validate
project**: "Validation found no issues (15 rules, 24 layers)." The layers an import creates are
temporary: save them to keep them (user guide, 2.2).

What next: the [user guide](user-guide.md) covers every tool used here and the ones this
tutorial leaves out, such as placing poles and manholes, routes, ducts, buildings and service
areas.

---

*FiberQ is free software under the GPL-3.0-or-later licence. Source, issues and releases:
<https://github.com/vukovicvl/fiberq>.*

*This tutorial © 2026 by Vladimir Vukovic is licensed under CC BY 4.0
(<https://creativecommons.org/licenses/by/4.0/>) or, at your option, under GPL-3.0-or-later
(<https://www.gnu.org/licenses/gpl-3.0.html>). Its dataset, in [tutorial-data](tutorial-data/),
is dedicated to the public domain under CC0 1.0
(<https://creativecommons.org/publicdomain/zero/1.0/>) or, at your option, licensed under
GPL-3.0-or-later. The FiberQ and QGIS names and logos are not covered.*

*This tutorial was developed with support from the [NLnet](https://nlnet.nl) NGI Zero Commons
Fund.*
