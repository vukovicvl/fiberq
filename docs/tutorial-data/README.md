# FiberQ tutorial data

The dataset of the FiberQ tutorial
(<https://github.com/vukovicvl/fiberq/blob/main/docs/tutorial.md>): a small, invented
fibre-to-the-home neighbourhood with a central office, a backbone cable to a joint closure,
distribution cables, drop cables to the customers' termination outlets, an aerial line on five
poles, ducts, slack loops, a fibre break, three service areas, one optical relation and one
pass-through element. All 24 FiberQ layer types hold features. It opens in QGIS 3.22 or later,
QGIS 4 included, with the FiberQ plugin 1.7.0.

## Files

| File | What it is |
|---|---|
| `tutorial.qgz` | The QGIS project: open this one. It holds FiberQ's styles, the relation, the pass-through element and the colour catalogue. |
| `tutorial.gpkg` | The GeoPackage with the 24 layers. The project reads it from the same folder, so keep the two files together. |
| `README.md` | This file. |

Copy the folder somewhere you can write before you open the project: the tutorial changes the
data. The project was saved by QGIS 3.44.15, and other versions of QGIS say so when they open
it: an older one warns that the file was created by a newer version of QGIS and could not be
completely loaded, and a newer one, QGIS 4 included, says that it will update the file when
you save it. Both are QGIS's own notices: in every QGIS from 3.22 on, the layers and FiberQ's
project settings load in full.

## What is in it

| Layer | Features |
|---|---|
| Objects | 8 |
| Route | 13 |
| Manholes | 5 |
| Poles | 5 |
| Joint Closures | 1 |
| ODF | 1 |
| Patch panel | 1 |
| TB | 1 |
| OTB | 1 |
| Outdoor OTB | 1 |
| Indoor OTB | 1 |
| Pole OTB | 1 |
| TO | 2 |
| Indoor TO | 1 |
| Outdoor TO | 4 |
| Pole TO | 1 |
| Joint Closure TO | 1 |
| PE pipes | 5 |
| Transition pipes | 1 |
| Underground cables | 10 |
| Aerial cables | 3 |
| Optical slacks | 3 |
| Fiber break | 1 |
| Service Area | 3 |
| **Total** | **74** |

The network is clean except for one fault, planted on purpose for the tutorial to find and
fix. Cable "JC 1 - OTB 1" (Underground cables, feature 4) stores 360.128 m, the length of an
older path 40 m longer than the one drawn, which measures 320.128 m. Validate project reports
it as the only finding (rule D3, a warning), and Recalculate lengths corrects it, after which
the project validates clean.

All coordinates are invented. They are whole metres in EPSG:32634 (WGS 84 / UTM zone 34N)
around E 500000, N 4950000; no OpenStreetMap or other map data was used, and the project has
no basemap. Lengths, areas and perimeters are measured on the WGS 84 ellipsoid, as FiberQ
measures them.

## How it was made

`tutorial.gpkg` and `tutorial.qgz` are written by
[`tests/fixtures/make_tutorial_project.py`](https://github.com/vukovicvl/fiberq/blob/main/tests/fixtures/make_tutorial_project.py),
run in the pinned QGIS 3.44 image of FiberQ's test pipeline.
[`tests/test_tutorial_data.py`](https://github.com/vukovicvl/fiberq/blob/main/tests/test_tutorial_data.py)
checks on every tested QGIS version, 3.22 to 4.2, that they still match what the generator
builds, and that this README gives their feature counts, the planted fault's stored and
measured lengths and the QGIS version that saved the project.

## Licence

The files in this folder © 2026 by Vladimir Vukovic are dedicated to the public domain under
CC0 1.0 (<https://creativecommons.org/publicdomain/zero/1.0/>) or, at your option, licensed
under GPL-3.0-or-later (<https://www.gnu.org/licenses/gpl-3.0.html>). The generator and the
tests are GPL-3.0-or-later.

This dataset was developed with support from the [NLnet](https://nlnet.nl) NGI Zero Commons
Fund.
