#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the FiberQ tutorial neighbourhood, docs/tutorial-data/ (WP6 6.2).

The tutorial walks a reader through a small, invented fibre-to-the-home network: a central
office, a backbone cable to a joint closure, distribution cables, drops to the customers'
termination outlets, an aerial line on five poles, ducts, slack loops, a fibre break, three
service areas, one optical relation and one pass-through element. Every one of the 24 FiberQ
layer types holds features. The network is clean except for one planted fault, which the
tutorial finds and fixes: cable "JC 1 - OTB 1" stores the lengths of an older path, 40 m
longer, so Validate project reports exactly one D3 warning, and Recalculate lengths changes
exactly that cable and leaves the project clean.

Unlike the other generators in this directory, this one's output is committed:
docs/tutorial-data/tutorial.gpkg and tutorial.qgz. They are written once, by the pinned QGIS
3.44 image of ci/legs: a project saved by QGIS 4 loses FiberQ's project entries in QGIS 3, and
the fixed layer ids need QgsMapLayer.setId (3.36+). tests/test_tutorial_data.py rebuilds the
model below on every QGIS leg and compares it with the committed files, by content: each leg
measures with its own PROJ and GeographicLib, and the project's bytes change on every run
anyway, since QGIS records when it saved it, names the style database it packs into the .qgz
at random and gives the symbols random ids and the layers random elevation-profile colours,
among other things. The GeoPackage does come out byte for byte the same from the pinned image,
as its time stamps are fixed here. A change here, in the schema or in FiberQ's measures
therefore fails that test until the files are written again.

Usage, from the repository root (OUT is a new, empty directory outside docs/):

    docker run --rm --init --network none --pull=never --platform linux/amd64 \\
        --user "$(id -u):$(id -g)" -e HOME=/tmp/home -e QT_QPA_PLATFORM=offscreen \\
        -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/w:ro" -v "$OUT:/out" -w /w --entrypoint sh \\
        docker.io/qgis/qgis@sha256:<the digest on the 344 line of ci/legs> \\
        -c 'mkdir -p /tmp/home && python3 tests/fixtures/make_tutorial_project.py /out'
    cp "$OUT/tutorial.gpkg" "$OUT/tutorial.qgz" docs/tutorial-data/

    python3 tests/fixtures/make_tutorial_project.py --zip <path>.zip

The first writes the two files and then reads them back and checks them. It has to run in the
container: QGIS writes the login and the full name of whoever saves a project into the file
(saveUser, saveUserFull), the container's user has neither, and the generator refuses a
project that carries one. The second zips docs/tutorial-data/ for the website, to the same
bytes every time: sorted entries under one top folder, FiberQ-Tutorial-Data/, at fixed times.

Coordinates are whole metres, offsets from E 500000, N 4950000 in EPSG:32634 (WGS 84 / UTM
zone 34N), and invented: no OpenStreetMap, no basemap. Lengths, areas and perimeters are
measured with FiberQ's own measures (fiberq.utils.measure) on the WGS 84 ellipsoid and stored
to the millimetre. Stored values are FiberQ's own codes (podtip "distributivni", never
"Distribution"), and nothing reads the clock.

Like make_city_project.py, whose writer helpers it imports, this module does not touch
sys.path when it is imported; main() does.
"""
import argparse
import json
import os
import re
import sqlite3
import struct
import sys
import xml.etree.ElementTree as ElementTree
import zipfile

from make_city_project import (COLOR_CATALOGS_KEY, LATENT_KEY, LEGACY_SCOPE, RELATIONS_KEY, _OGR_GEOM, _OGR_TYPE,
                               _color_catalogs, _r, _wkt, _write_metadata, _write_project_entries, layer_names,
                               table_name)

# ---------------------------------------------------------------------------
# Where, and the fixed values
# ---------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
#: The committed dataset.
DATA_DIR = os.path.join(REPO_ROOT, "docs", "tutorial-data")
GPKG_NAME = "tutorial.gpkg"
QGZ_NAME = "tutorial.qgz"
#: What the folder holds, and so what the zip holds.
DATA_FILES = ("README.md", GPKG_NAME, QGZ_NAME)

#: WGS 84 / UTM zone 34N and the WGS 84 ellipsoid, as the quickstart sets them (tests/app/guide.py).
CRS = "EPSG:32634"
ELLIPSOID = "EPSG:7030"
#: Every coordinate in the tables below is an offset in metres from this point of EPSG:32634.
ORIGIN = (500000, 4950000)

#: The tutorial's identity prefix; make_demo_project uses fe1b0000 and make_city_project c1700000.
UUID_PREFIX = "e6200000"
#: Layer ids are this plus the GeoPackage table name, pinned with setId().
LAYER_ID_PREFIX = "fiberq_tutorial_"

#: The fixed moment every timestamp in the dataset names, in the form each writer of FiberQ stores it.
BREAK_TIME = "2026-12-07 09:00"                  # Fiber break vreme (addons/fiber_break.py)
AREA_TIME = "2026-12-07 09:00:00"                # Service Area created_at (tools/region_tool.py)
RELATION_TIME = "2026-12-07T09:00:00.000000Z"    # a relation's created (dialogs/relations_dialog.py)
CREATED = (2026, 12, 7, 9, 0, 0)                 # the project's creation date (UTC), and the zip's entry times
LAST_CHANGE = "%04d-%02d-%02dT%02d:%02d:%02d.000Z" % CREATED   # every table's gpkg_contents.last_change

#: The planted fault: what cable "JC 1 - OTB 1" stores is this many metres longer than its geometry.
STALE_EXTRA_M = 40.0

TITLE = "FiberQ tutorial neighbourhood"
AUTHOR = "Vladimir Vukovic"
TUTORIAL_URL = "https://github.com/vukovicvl/fiberq/blob/main/docs/tutorial.md"
ABSTRACT = (
    "An invented fibre-to-the-home neighbourhood for the FiberQ tutorial, " + TUTORIAL_URL + ". "
    f"Its coordinates are made up; no map data was used. The files of this dataset © {CREATED[0]} by {AUTHOR} "
    "are dedicated to the public domain under CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/) or, "
    "at your option, licensed under GPL-3.0-or-later (https://www.gnu.org/licenses/gpl-3.0.html).")

#: The zip's single top folder.
ZIP_TOP = "FiberQ-Tutorial-Data/"

#: Stored lengths and areas are compared to this many metres (or square metres): they are stored rounded to
#: the millimetre, and the QGIS legs measure with different PROJ and GeographicLib versions.
TOLERANCE = 1e-3

#: Canonical layer names in the order the model is built: it fixes the fids (from 1 in each layer) and the
#: fiberq_uuid sequence (one counter across all layers). All 24 layer types of fiberq.models.schema.
BUILD_ORDER = (
    "Objects", "Route", "Manholes", "Poles", "Joint Closures",
    "ODF", "Patch panel", "TB", "OTB", "Outdoor OTB", "Indoor OTB", "Pole OTB",
    "TO", "Indoor TO", "Outdoor TO", "Pole TO", "Joint Closure TO",
    "PE pipes", "Transition pipes", "Underground cables", "Aerial cables",
    "Optical slack", "Fiber break", "Service Area",
)

#: The Layers panel, top to bottom: points over lines over areas.
TREE_ORDER = (
    "Fiber break", "Optical slack",
    "ODF", "Patch panel", "TB", "OTB", "Outdoor OTB", "Indoor OTB", "Pole OTB",
    "TO", "Indoor TO", "Outdoor TO", "Pole TO", "Joint Closure TO",
    "Joint Closures", "Manholes", "Poles",
    "Aerial cables", "Underground cables", "Transition pipes", "PE pipes", "Route",
    "Service Area", "Objects",
)

# ---------------------------------------------------------------------------
# The neighbourhood (offsets in metres; docs/tutorial.md quotes these names)
# ---------------------------------------------------------------------------

#: Objects: name, ring, type, floors above and below ground, street, number.
BUILDINGS = (
    ("Central office", ((-40, -34), (-8, -34), (-8, -8), (-40, -8)), "Technical building", 2, 1, "Station Road", "1"),
    ("Linden Street 1", ((128, 38), (148, 38), (148, 62), (128, 62)), "House", 2, 0, "Linden Street", "1"),
    ("Linden Street 2", ((172, 38), (192, 38), (192, 62), (172, 62)), "House", 2, 0, "Linden Street", "2"),
    ("Linden Street 4", ((172, 118), (192, 118), (192, 142), (172, 142)), "House", 2, 0, "Linden Street", "4"),
    ("Linden Court", ((172, 170), (214, 170), (214, 196), (172, 196)), "Apartment block", 5, 1, "Linden Street", "6"),
    ("Mill Lane 3", ((334, 70), (354, 70), (354, 90), (334, 90)), "House", 2, 0, "Mill Lane", "3"),
    ("Station Road 20", ((400, 12), (420, 12), (420, 32), (400, 32)), "House", 2, 0, "Station Road", "20"),
    ("Station Road 24", ((440, 12), (460, 12), (460, 32), (440, 32)), "House", 2, 0, "Station Road", "24"),
)

#: Route: name, tip_trase (stored code), vertices.
ROUTES = (
    ("Central office entry", "kroz objekat", ((-24, -20), (0, 0))),
    ("Station Road", "podzemna", ((0, 0), (160, 0), (320, 0), (410, 0), (450, 0), (480, 0))),
    ("Linden Street", "podzemna", ((160, 0), (160, 50), (160, 100), (160, 130), (160, 180))),
    ("Mill Lane riser", "podzemna", ((320, 0), (320, 40))),
    ("Mill Lane", "vazdusna", ((320, 40), (320, 80), (320, 120), (320, 160), (320, 200))),
    ("Linden Street 1 entry", "podzemna", ((160, 50), (148, 50))),
    ("Linden Street 2 entry", "podzemna", ((160, 50), (172, 50))),
    ("Linden Street 4 entry", "podzemna", ((160, 130), (172, 130))),
    ("Linden Court entry", "podzemna", ((160, 180), (172, 180))),
    ("Linden Court riser", "kroz objekat", ((172, 180), (190, 180), (190, 190))),
    ("Mill Lane 3 drop", "vazdusna", ((320, 80), (334, 80))),
    ("Station Road 20 entry", "podzemna", ((410, 0), (410, 12))),
    ("Station Road 24 entry", "podzemna", ((450, 0), (450, 12))),
)

#: Manholes: broj_okna (FiberQ shows "MH <broj_okna>"), point, street.
MANHOLES = (
    ("1", (0, 0), "Station Road"),
    ("2", (160, 0), "Station Road"),
    ("3", (320, 0), "Station Road"),
    ("4", (160, 100), "Linden Street"),
    ("5", (160, 180), "Linden Street"),
)

#: Poles P 1 to P 5, south to north along Mill Lane.
POLES = ((320, 40), (320, 80), (320, 120), (320, 160), (320, 200))

JOINT_CLOSURES = (("JC 1", (160, 0)),)

#: Elements: layer, name, point, kapacitet (ports), building, street, number.
ELEMENTS = (
    ("ODF", "ODF 1", (-24, -20), 48, "Central office", "Station Road", "1"),
    ("Patch panel", "PP 1", (-20, -16), 48, "Central office", "Station Road", "1"),
    ("TB", "TB 1", (160, 100), 8, "", "Linden Street", ""),
    ("OTB", "OTB 1", (480, 0), 8, "", "Station Road", ""),
    ("Outdoor OTB", "Outdoor OTB 1", (160, 180), 12, "", "Linden Street", ""),
    ("Indoor OTB", "Indoor OTB 1", (190, 180), 12, "Linden Court", "Linden Street", "6"),
    ("Pole OTB", "Pole OTB 1", (320, 40), 8, "", "Mill Lane", ""),
    ("TO", "TO 1", (410, 12), 2, "Station Road 20", "Station Road", "20"),
    ("TO", "TO 2", (450, 12), 2, "Station Road 24", "Station Road", "24"),
    ("Indoor TO", "Indoor TO 1", (190, 190), 2, "Linden Court", "Linden Street", "6"),
    ("Outdoor TO", "Outdoor TO 1", (172, 50), 2, "Linden Street 2", "Linden Street", "2"),
    ("Outdoor TO", "Outdoor TO 2", (148, 50), 2, "Linden Street 1", "Linden Street", "1"),
    ("Outdoor TO", "Outdoor TO 3", (172, 130), 2, "Linden Street 4", "Linden Street", "4"),
    ("Outdoor TO", "Outdoor TO 4", (334, 80), 2, "Mill Lane 3", "Mill Lane", "3"),
    ("Pole TO", "Pole TO 1", (320, 160), 2, "", "Mill Lane", ""),
    ("Joint Closure TO", "JC TO 1", (320, 200), 2, "", "Mill Lane", ""),
)

#: Ducts: layer, from, to, vertices, material, capacity, diameter (mm) -- the presets of dialogs/pipe_dialog.py.
#: The pipe tool names a pole "Pole <tip>", and every pole's tip is "POLE".
PIPES = (
    ("PE pipes", "MH 1", "MH 2", ((0, 0), (160, 0)), "PE", "1x1", 40),
    ("PE pipes", "MH 2", "MH 3", ((160, 0), (320, 0)), "PE", "1x1", 40),
    ("PE pipes", "MH 3", "OTB 1", ((320, 0), (410, 0), (450, 0), (480, 0)), "PE", "1x1", 40),
    ("PE pipes", "MH 2", "MH 4", ((160, 0), (160, 50), (160, 100)), "PE", "1x1", 40),
    ("PE pipes", "MH 4", "MH 5", ((160, 100), (160, 130), (160, 180)), "PE", "1x1", 40),
    ("Transition pipes", "MH 3", "Pole POLE", ((320, 0), (320, 40)), "PE", "1x1", 110),
)

#: Cables: id (the tutorial's), layer, podtip (stored code), tubes, fibres per tube, from, to, vertices.
CABLES = (
    ("UC1", "Underground cables", "glavni", 4, 12, "ODF 1", "JC 1", ((-24, -20), (0, 0), (160, 0))),
    ("UC2", "Underground cables", "distributivni", 2, 12, "JC 1", "Outdoor OTB 1",
     ((160, 0), (160, 50), (160, 100), (160, 130), (160, 180))),
    ("UC3", "Underground cables", "distributivni", 1, 12, "JC 1", "Pole OTB 1", ((160, 0), (320, 0), (320, 40))),
    ("UC4", "Underground cables", "distributivni", 1, 12, "JC 1", "OTB 1",
     ((160, 0), (320, 0), (410, 0), (450, 0), (480, 0))),
    ("UC6", "Underground cables", "distributivni", 1, 12, "Outdoor OTB 1", "Indoor OTB 1",
     ((160, 180), (172, 180), (190, 180))),
    ("UD1", "Underground cables", "razvodni", 1, 2, "TB 1", "Outdoor TO 1", ((160, 100), (160, 50), (172, 50))),
    ("UD2", "Underground cables", "razvodni", 1, 2, "TB 1", "Outdoor TO 2", ((160, 100), (160, 50), (148, 50))),
    ("UD3", "Underground cables", "razvodni", 1, 2, "TB 1", "Outdoor TO 3", ((160, 100), (160, 130), (172, 130))),
    ("UD4", "Underground cables", "razvodni", 1, 2, "Indoor OTB 1", "Indoor TO 1", ((190, 180), (190, 190))),
    ("UD5", "Underground cables", "razvodni", 1, 2, "OTB 1", "TO 1", ((480, 0), (450, 0), (410, 0), (410, 12))),
    ("AD1", "Aerial cables", "razvodni", 1, 2, "Pole OTB 1", "Outdoor TO 4", ((320, 40), (320, 80), (334, 80))),
    ("AD2", "Aerial cables", "razvodni", 1, 2, "Pole OTB 1", "Pole TO 1",
     ((320, 40), (320, 80), (320, 120), (320, 160))),
    ("AD3", "Aerial cables", "razvodni", 1, 2, "Pole OTB 1", "JC TO 1",
     ((320, 40), (320, 80), (320, 120), (320, 160), (320, 200))),
)

#: The cable whose stored lengths are stale.
STALE_CABLE = "UC4"

#: Optical slack: cable, point, length (m), lokacija, strana, tip -- stored codes, as tools/slack_tool.py writes.
SLACKS = (
    ("UC1", (160, 0), 20.0, "OKNO", "do", "Terminal"),
    ("UC2", (160, 100), 15.0, "OKNO", "sredina", "Mid span"),
    ("UC3", (320, 40), 15.0, "Stub", "do", "Terminal"),
)

#: Fiber break: cable and point. distance_m is the ground length along the cable from its start.
BREAKS = (("UC4", (410, 0)),)

#: Service areas: name and ring.
SERVICE_AREAS = (
    ("Linden Street", ((120, 30), (220, 30), (220, 200), (120, 200))),
    ("Mill Lane", ((300, 30), (360, 30), (360, 210), (300, 210))),
    ("Station Road East", ((390, 5), (470, 5), (470, 40), (390, 40))),
)

#: The optical relation: name, category, its cables.
RELATIONS = (("Linden Street", "Local", ("UC2", "UC6")),)

#: The pass-through ("latent") element: the cable and the element it passes uncut.
LATENT = (("UC2", "TB", "TB 1"),)

#: What a cable stores beyond its route, ends and fibres, by podtip and by layer.
_CABLE_MODEL = {"glavni": "Loose tube", "distributivni": "Loose tube", "razvodni": "Drop"}
_LAYING = {"Underground cables": "Podzemno", "Aerial cables": "Vazdusno"}


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------

def _abs(point):
    """A tutorial offset as a coordinate of EPSG:32634."""
    return (ORIGIN[0] + point[0], ORIGIN[1] + point[1])


def _line(points):
    return tuple(_abs(p) for p in points)


def _ring(points):
    """A closed ring: the first vertex again at the end, as GDAL and QGIS store it."""
    ring = _line(points)
    return ring + (ring[0],)


def uuid_of(n):
    """The n-th identity of the dataset: one counter across every layer, so B4 sees no duplicate."""
    return f"{UUID_PREFIX}-0000-4000-8000-{n:012d}"


def layer_id_of(name):
    """The pinned QGIS layer id of a layer, from its name."""
    return LAYER_ID_PREFIX + table_name(name)


class _Measure:
    """Ground lengths, areas and perimeters, the way FiberQ measures what it stores.

    Through fiberq.utils.measure, on a project of its own whose CRS and ellipsoid are set (in that
    order: setEllipsoid does nothing before there is a CRS). The project is dropped by close(): one
    that outlives a test is destroyed at interpreter teardown, which segfaults on QGIS 4.0.
    """

    def __init__(self):
        from qgis.core import QgsCoordinateReferenceSystem, QgsProject

        self._crs = QgsCoordinateReferenceSystem(CRS)
        self._project = QgsProject()
        self._project.setCrs(self._crs)
        self._project.setEllipsoid(ELLIPSOID)

    def length(self, points):
        from qgis.core import QgsGeometry, QgsPointXY

        from fiberq.utils.measure import ground_length

        geometry = QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in points])
        return ground_length(geometry, crs=self._crs, project=self._project)

    def area_and_perimeter(self, ring):
        from qgis.core import QgsGeometry, QgsPointXY

        from fiberq.utils.measure import ground_area, ground_perimeter

        geometry = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring]])
        return (ground_area(geometry, crs=self._crs, project=self._project),
                ground_perimeter(geometry, crs=self._crs, project=self._project))

    def close(self):
        self._project = None


class _Builder:
    """Rows per canonical layer, each ``(fid, coords, attrs)`` with every stored field in ``attrs``."""

    def __init__(self):
        from fiberq.models import schema

        self.schema = schema
        self.rows = {canonical: [] for canonical in BUILD_ORDER}
        self.fields = {}
        for canonical in BUILD_ORDER:
            fields = schema.LAYER_SCHEMAS[canonical].fields
            # on_demand fields (a cable's branch_index) are added by the plugin when a feature needs one;
            # a freshly made layer does not carry them, so neither does this dataset.
            self.fields[canonical] = [f.key for f in fields if not f.on_demand]
        self.counter = 0
        self.fid_of = {}    # a cable's or a node's tutorial name ("UC4", "TB 1", "MH 3") -> (canonical, fid)

    def next_uuid(self):
        self.counter += 1
        return uuid_of(self.counter)

    def add(self, canonical, coords, key=None, **values):
        """Append a feature; returns its fid. A field the layer does not have is an error, not a no-op."""
        unknown = sorted(set(values) - set(self.fields[canonical]))
        if unknown:
            raise KeyError(f"{canonical} has no field(s) {', '.join(unknown)}")
        attrs = {name: values.get(name) for name in self.fields[canonical]}
        attrs[self.schema.IDENTITY_FIELD] = self.next_uuid()
        fid = len(self.rows[canonical]) + 1
        self.rows[canonical].append((fid, coords, attrs))
        if key is not None:
            self.fid_of[key] = (canonical, fid)
        return fid


def build_model():
    """The whole dataset as data: rows, layer names and ids, project entries, and what the tutorial quotes.

    Needs a running QgsApplication (the lengths are QGIS measurements) and writes nothing.
    """
    names = layer_names()
    layer_ids = {canonical: layer_id_of(names[canonical]) for canonical in BUILD_ORDER}
    build = _Builder()
    measure = _Measure()
    try:
        cables = _build_rows(build, measure, layer_ids)
    finally:
        measure.close()
    relation_id = build.next_uuid()
    entries = {
        "relations": [{
            "id": relation_id,
            "name": name,
            "category": category,
            "created": RELATION_TIME,
            "cables": [{"layer_id": layer_ids[build.fid_of[c][0]], "fid": build.fid_of[c][1]} for c in members],
        } for name, category, members in RELATIONS],
        "latent": {
            f"{layer_ids[build.fid_of[cable][0]]}:{build.fid_of[cable][1]}": {"elements": [{
                "layer_id": layer_ids[layer],
                "fid": build.fid_of[element][1],
                "naziv": element,
                "latent": True,
            }]} for cable, layer, element in LATENT},
        "catalogs": _color_catalogs(),
    }
    counts = {canonical: len(build.rows[canonical]) for canonical in BUILD_ORDER}
    return {
        "rows": build.rows,
        "fields": build.fields,
        "names": {canonical: names[canonical] for canonical in BUILD_ORDER},
        "layer_ids": layer_ids,
        "entries": entries,
        "counts": counts,
        "features": sum(counts.values()),
        "cables": cables,
        "fid_of": dict(build.fid_of),
    }


def _build_rows(build, measure, layer_ids):
    """Fill ``build`` in BUILD_ORDER. Returns the cables' lengths, for the summary and the tests."""
    for name, ring, tip, floors, below, street, number in BUILDINGS:
        build.add("Objects", _ring(ring), tip=tip, spratova=floors, podzemnih=below, ulica=street,
                  broj=number, naziv=name, napomena="")

    for name, tip_trase, points in ROUTES:
        length = measure.length(_line(points))
        build.add("Route", _line(points), naziv=name, duzina=_r(length),
                  duzina_km=round(length / 1000.0, 2), tip_trase=tip_trase)

    for number, point, street in MANHOLES:
        build.add("Manholes", _abs(point), key=f"MH {number}", broj_okna=number,
                  tip_okna="Standard octagonal 200x130x190", vrsta_okna="Standard", polozaj_okna="",
                  adresa=street, stanje="Planned", god_ugrad=2027, opis="", dimenzije="200x130x190",
                  mat_zida="Concrete", mat_poklop="Cast iron", odvodnj="", poklop_tes=True, poklop_lak=False,
                  br_nosaca=2, debl_zida=10.0, lestve="")

    for index, point in enumerate(POLES, start=1):
        build.add("Poles", _abs(point), key=f"P {index}", tip="POLE", visina=9.0, materijal="Wood")

    for name, point in JOINT_CLOSURES:
        build.add("Joint Closures", _abs(point), key=name, naziv=name)

    for canonical in [c for c in BUILD_ORDER if build.schema.is_element_layer(c)]:
        for layer, name, point, ports, building, street, number in ELEMENTS:
            if layer != canonical:
                continue
            build.add(layer, _abs(point), key=name, naziv=name, proizvodjac="", oznaka="", kapacitet=ports,
                      ukupno_kj=0, zahtev_kapaciteta=0, zahtev_rezerve=0, oznaka_izvoda="", numeracija="",
                      naziv_objekta=building, adresa_ulica=street, adresa_broj=number, address_id="",
                      stanje="Planned", godina_ugradnje=2027)

    for layer, start, end, points, material, capacity, diameter in PIPES:
        build.add(layer, _line(points), materijal=material, kapacitet=capacity, fi=diameter, od=start, do=end,
                  duzina_m=_r(measure.length(_line(points))))

    slack_of = {}
    for cable, _point, length, _where, _side, _kind in SLACKS:
        slack_of[cable] = slack_of.get(cable, 0.0) + length
    cables = []
    for key, layer, podtip, tubes, per_tube, start, end, points in CABLES:
        length = measure.length(_line(points))
        stored = _r(length + STALE_EXTRA_M) if key == STALE_CABLE else _r(length)
        slack = slack_of.get(key, 0.0)
        name = f"{start} - {end}"
        fid = build.add(
            layer, _line(points), key=key, tip="Optical", podtip=podtip, color_code="TIA-598-C",
            broj_cevcica=tubes, broj_vlakana=tubes * per_tube,
            tip_kabla=f"{_CABLE_MODEL[podtip]} {tubes}x{per_tube}", vrsta_vlakana="SM", vrsta_omotaca="PE",
            vrsta_armature="", talasno_podrucje="1310/1550 nm", naziv=name, slabljenje_dbkm=0.35,
            hrom_disp_ps_nmxkm=3.5, stanje_kabla="Projektovano", cable_laying=_LAYING[layer], vrsta_mreze="FTTH",
            godina_ugradnje=2027, konstr_vlakna_u_cevcicama=1, konstr_sa_uzlepljenim_elementom=0,
            konstr_punjeni_kabl=1 if podtip != "razvodni" else 0,
            konstr_sa_arm_vlaknima=1 if layer == "Aerial cables" else 0, konstr_bez_metalnih=1, od=start, do=end,
            duzina_m=stored, slack_m=_r(slack), total_len_m=_r(stored + slack), fibers_per_tube=per_tube,
            total_fibers=tubes * per_tube, color_standard="TIA-598-C")
        cables.append({"id": key, "layer": layer, "fid": fid, "naziv": name, "duzina_m": stored,
                       "slack_m": _r(slack), "total_len_m": _r(stored + slack), "ground_m": length})

    for cable, point, length, where, side, kind in SLACKS:
        canonical, fid = build.fid_of[cable]
        build.add("Optical slack", _abs(point), tip=kind, duzina_m=length, lokacija=where,
                  cable_layer_id=layer_ids[canonical], cable_fid=fid, strana=side)

    for cable, point in BREAKS:
        canonical, fid = build.fid_of[cable]
        points = next(c[7] for c in CABLES if c[0] == cable)
        upto = list(points[:points.index(point) + 1])
        build.add("Fiber break", _abs(point), naziv="Fiber break", cable_layer_id=layer_ids[canonical],
                  cable_fid=fid, distance_m=_r(measure.length(_line(upto))), segments_hit=1, vreme=BREAK_TIME)

    for name, ring in SERVICE_AREAS:
        area, perimeter = measure.area_and_perimeter(_ring(ring))
        build.add("Service Area", _ring(ring), name=name, created_at=AREA_TIME, area_m2=_r(area),
                  perim_m=_r(perimeter), count=0)
    return cables


def wkt_of(canonical, coords):
    """The WKT a row is written with (make_city_project's, so both fixtures spell it the same)."""
    return _wkt(_geometry_kind(canonical), coords)


def _geometry_kind(canonical):
    from fiberq.models import schema

    return schema.LAYER_SCHEMAS[canonical].geometry


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def write_gpkg(path, model):
    """Write the GeoPackage with GDAL, then the _fiberq_metadata marker. Refuses to overwrite."""
    from osgeo import gdal, ogr, osr

    from fiberq.models import schema

    if os.path.exists(path):
        raise FileExistsError(f"{path} exists; write into a new, empty directory")
    gdal.UseExceptions()
    ogr.UseExceptions()
    driver = ogr.GetDriverByName("GPKG")
    if driver is None:
        raise RuntimeError("GDAL's GPKG driver is unavailable")
    source = driver.CreateDataSource(path)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(int(CRS.split(":")[1]))
    for canonical in BUILD_ORDER:
        types = {f.key: f.field_type for f in schema.LAYER_SCHEMAS[canonical].fields}
        layer = source.CreateLayer(table_name(model["names"][canonical]), srs,
                                   getattr(ogr, _OGR_GEOM[_geometry_kind(canonical)]),
                                   options=["FID=fid", "GEOMETRY_NAME=geom"])
        for key in model["fields"][canonical]:
            definition = ogr.FieldDefn(key, getattr(ogr, _OGR_TYPE[types[key]]))
            if types[key] == "bool":
                definition.SetSubType(ogr.OFSTBoolean)   # what QGIS writes for the manholes' Bool fields
            layer.CreateField(definition)
        definition = layer.GetLayerDefn()
        layer.StartTransaction()
        for fid, coords, attrs in model["rows"][canonical]:
            feature = ogr.Feature(definition)
            # Explicit fids: slack and fibre-break rows, the relation and the pass-through element name
            # their cables and elements by fid.
            feature.SetFID(fid)
            for key, value in attrs.items():
                if value is not None:
                    feature.SetField(definition.GetFieldIndex(key), int(value) if isinstance(value, bool) else value)
            feature.SetGeometry(ogr.CreateGeometryFromWkt(wkt_of(canonical, coords)))
            layer.CreateFeature(feature)
            feature = None
        layer.CommitTransaction()
        layer = None
    source = None
    _write_metadata(path)
    # GDAL and SQLite stamp each table with the moment they wrote it; a fixed stamp makes the file repeat.
    connection = sqlite3.connect(path)
    try:
        with connection:
            connection.execute("UPDATE gpkg_contents SET last_change = ?", (LAST_CHANGE,))
    finally:
        connection.close()
    return path


#: The style FiberQ gives each layer: a QML of fiberq/styles (its symbology and labels only; the QMLs' field
#: settings predate the schema), or None for the plugin's own stylers -- the cables' (English legend labels;
#: the QMLs label them in Serbian), the manholes' ("MH 1"; the QML says "KO 1") and the objects' (no QML).
_QML = {
    "ODF": "ODF.qml", "Patch panel": "Patch Panel.qml", "TB": "TB.qml", "OTB": "OTB.qml",
    "Outdoor OTB": "Outdoor OTB.qml", "Indoor OTB": "Indoor OTB.qml", "Pole OTB": "Pole OTB.qml", "TO": "TO.qml",
    "Indoor TO": "Indoor TO.qml", "Outdoor TO": "Outdoor TO.qml", "Pole TO": "Pole TO.qml",
    "Joint Closure TO": "Joint Closure TO.qml", "Joint Closures": "Joint Closures.qml", "Poles": "Poles.qml",
    "Route": "Route.qml", "Optical slack": "Optical slacks.qml", "PE pipes": "PE pipes.qml",
    "Transition pipes": "Transition pipes.qml", "Fiber break": "Fiber break.qml", "Service Area": "Service area.qml",
    "Underground cables": None, "Aerial cables": None, "Manholes": None, "Objects": None,
}

#: The label priority of the element and closure layers: above the manholes' 5, which is QGIS's default and what
#: FiberQ's QMLs give every layer. JC 1, TB 1 and Outdoor OTB 1 sit in manholes, and at equal priority QGIS draws
#: one label of each pair, which one depending on the QGIS version and the size of the map. With this, the
#: element's is drawn.
ELEMENT_LABEL_PRIORITY = 8


def _raise_label_priority(layer):
    from qgis.core import QgsVectorLayerSimpleLabeling

    labeling = layer.labeling()
    if not layer.labelsEnabled() or labeling is None or labeling.type() != "simple":
        raise RuntimeError(f"{layer.name()}: its QML gave it no simple labels")
    settings = labeling.settings()
    settings.priority = ELEMENT_LABEL_PRIORITY
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))


def fiberq_label_font():
    """The font family FiberQ's own styles (fiberq/styles/*.qml) label in: one family, "Sans Serif"."""
    folder = os.path.join(REPO_ROOT, "fiberq", "styles")
    families = {node.get("fontFamily") for name in sorted(os.listdir(folder)) if name.endswith(".qml")
                for node in ElementTree.parse(os.path.join(folder, name)).iter("text-style")}
    if len(families) != 1:
        raise RuntimeError(f"FiberQ's styles label in {sorted(families, key=str)}, not in one font family")
    return families.pop()


def _label_in_fiberq_font(layer):
    """Label ``layer`` in the font family of FiberQ's own styles, keeping the size and the weight.

    FiberQ's cable and manhole stylers label in the default font of the machine they run on. In the pinned image
    that is DejaVu LGC Sans, which a reader's QGIS does not have: it would warn, once for each such layer, that the
    font is missing.
    """
    from qgis.core import QgsVectorLayerSimpleLabeling

    labeling = layer.labeling()
    if not layer.labelsEnabled() or labeling is None or labeling.type() != "simple":
        raise RuntimeError(f"{layer.name()}: FiberQ's styler gave it no simple labels")
    settings = labeling.settings()
    text_format = settings.format()
    font = text_format.font()
    font.setFamily(fiberq_label_font())
    text_format.setFont(font)
    settings.setFormat(text_format)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))


#: The fonts every label falls back to, in this order, where the reader's QGIS has no font of FiberQ's family.
#: "Sans Serif" is a name Qt gives a font itself on Linux; on Windows and macOS no font has it, and QGIS would
#: warn, once for each labelled layer, that the font is missing. When a label's font is missing, QGIS takes the
#: first of its fallback families it has (QgsTextFormat.families, QGIS 3.20 and later); Windows and macOS have
#: Arial, macOS has Helvetica too.
FALLBACK_FONTS = ("Arial", "Helvetica")


def _with_fallback_fonts(layer):
    """Give each label of ``layer``, if it has labels, the fallback fonts FALLBACK_FONTS."""
    from qgis.core import QgsVectorLayerSimpleLabeling

    labeling = layer.labeling()
    if not layer.labelsEnabled() or labeling is None:
        return
    if labeling.type() != "simple":
        raise RuntimeError(f"{layer.name()}: its labels are {labeling.type()!r}, not simple")
    settings = labeling.settings()
    text_format = settings.format()
    text_format.setFamilies(list(FALLBACK_FONTS))
    settings.setFormat(text_format)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))


def _style(canonical, layer):
    """Give ``layer`` FiberQ's style and field aliases. QGIS saves both into the project."""
    from qgis.core import QgsMapLayer

    from fiberq.core.style_manager import StyleManager, stylize_objects_layer
    from fiberq.models import schema
    from fiberq.utils import field_aliases as aliases

    qml = _QML[canonical]
    if qml is not None:
        categories = QgsMapLayer.StyleCategory.Symbology | QgsMapLayer.StyleCategory.Labeling
        message, ok = layer.loadNamedStyle(os.path.join(REPO_ROOT, "fiberq", "styles", qml), categories=categories)
        if not ok:
            raise RuntimeError(f"{qml} did not load: {message}")
        if canonical == "Joint Closures" or schema.is_element_layer(canonical):
            _raise_label_priority(layer)
    elif canonical in ("Underground cables", "Aerial cables"):
        StyleManager(None).stylize_cable_layer(layer)
        _label_in_fiberq_font(layer)
    elif canonical == "Manholes":
        StyleManager(None).stylize_manhole_layer(layer)
        _label_in_fiberq_font(layer)
    else:
        stylize_objects_layer(layer)
    _with_fallback_fonts(layer)

    if canonical in ("Underground cables", "Aerial cables"):
        aliases.apply_cable_field_aliases(layer, migrate_values=False)
    elif canonical == "Route":
        aliases.apply_route_field_aliases(layer)
    elif canonical == "Manholes":
        aliases.apply_manhole_field_aliases(layer)
    elif canonical == "Poles":
        aliases.apply_poles_field_aliases(layer)
    elif canonical == "Optical slack":
        aliases.apply_slack_field_aliases(layer)
    elif canonical in ("PE pipes", "Transition pipes"):
        aliases.apply_pipe_field_aliases(layer)
    elif canonical == "Joint Closures":
        aliases.apply_joint_closure_aliases(layer)
    elif canonical == "Fiber break":
        aliases.apply_fiber_break_aliases(layer)
    elif canonical == "Objects":
        aliases.apply_objects_field_aliases(layer)
    elif canonical != "Service Area":    # the schema gives Service Area no aliases
        aliases.apply_element_aliases(layer)


def write_project(gpkg_path, qgz_path, model):
    """Write the .qgz over the GeoPackage beside it. Needs QGIS 3.36+ and a running QgsApplication."""
    from qgis.core import (QgsCoordinateReferenceSystem, QgsMapLayer, QgsProject, QgsRectangle,
                           QgsReferencedRectangle, QgsVectorLayer)
    from qgis.PyQt.QtCore import QDate, QDateTime, Qt, QTime

    from fiberq.core.schema_version import mark_project_current

    if not hasattr(QgsMapLayer, "setId"):
        raise RuntimeError("QgsMapLayer.setId() needs QGIS 3.36 or later; run in the pinned 3.44 image")
    if os.path.exists(qgz_path):
        raise FileExistsError(f"{qgz_path} exists; write into a new, empty directory")
    project = QgsProject()
    try:
        crs = QgsCoordinateReferenceSystem(CRS)
        project.setCrs(crs)
        project.setEllipsoid(ELLIPSOID)     # after the CRS: before it, setEllipsoid does nothing
        try:
            from qgis.core import Qgis
            project.setFilePathStorage(Qgis.FilePathType.Relative)
        except AttributeError:
            project.writeEntry("Paths", "/Absolute", False)
        # A symbol QGIS makes later in this project (a layer the reader adds) takes the default colour, not a
        # random one, so a run of the tutorial looks the same every time. QgsProjectStyleSettings is 3.26+.
        project.styleSettings().setRandomizeDefaultSymbolColor(False)
        metadata = project.metadata()
        metadata.setTitle(TITLE)
        metadata.setAuthor(AUTHOR)
        metadata.setAbstract(ABSTRACT)
        metadata.setCreationDateTime(QDateTime(QDate(*CREATED[:3]), QTime(*CREATED[3:]), Qt.TimeSpec.UTC))
        project.setMetadata(metadata)

        layers = {}
        for canonical in BUILD_ORDER:
            name = model["names"][canonical]
            layer = QgsVectorLayer(f"{gpkg_path}|layername={table_name(name)}", name, "ogr")
            if not layer.isValid():
                raise RuntimeError(f"{name} did not load from {gpkg_path}")
            # setId() only works before the layer is registered, and answers False rather than raising; a
            # duplicate id is accepted here and refused by addMapLayer. Both are checked, or every
            # cable_layer_id in the GeoPackage would silently dangle.
            if not layer.setId(model["layer_ids"][canonical]):
                raise RuntimeError(f"could not pin the layer id of {name}")
            if project.addMapLayer(layer, False) is not layer:
                raise RuntimeError(f"{name} was refused (duplicate layer id?)")
            _style(canonical, layer)
            layers[canonical] = layer
        root = project.layerTreeRoot()
        for canonical in TREE_ORDER:
            root.addLayer(layers[canonical])

        _write_project_entries(project, {"entry_rows": model["entries"]})
        mark_project_current(project)

        # Opens on the network: a project written without a canvas has no view. QgsRectangle.setNull() needs
        # 3.34, so the union starts from a default rectangle, which is null (make_city_project does the same).
        extent = QgsRectangle()
        for layer in layers.values():
            extent.combineExtentWith(layer.extent())
        extent.grow(40.0)
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, crs))

        if not project.write(qgz_path):
            raise RuntimeError(f"could not write {qgz_path}: {project.error()}")
    finally:
        # Let go of the GeoPackage: QGIS opens it in WAL mode and turns that off when it closes it.
        project.clear()
        project = None
    return qgz_path


# ---------------------------------------------------------------------------
# Reading back: what the staleness test compares
# ---------------------------------------------------------------------------

def _wkb_coords(wkb):
    """``(kind, coords)`` of a 2D Point, LineString or single-ring Polygon in WKB."""
    order = "<" if wkb[0] == 1 else ">"
    kind = struct.unpack(order + "I", wkb[1:5])[0]
    if kind == 1:
        return "Point", struct.unpack(order + "2d", wkb[5:21])
    if kind == 2:
        count = struct.unpack(order + "I", wkb[5:9])[0]
        values = struct.unpack(order + f"{2 * count}d", wkb[9:9 + 16 * count])
        return "LineString", tuple(zip(values[0::2], values[1::2]))
    if kind == 3:
        rings = struct.unpack(order + "I", wkb[5:9])[0]
        count = struct.unpack(order + "I", wkb[9:13])[0]
        values = struct.unpack(order + f"{2 * count}d", wkb[13:13 + 16 * count])
        return ("Polygon" if rings == 1 else f"Polygon with {rings} rings"), tuple(zip(values[0::2], values[1::2]))
    return f"WKB type {kind}", ()


def _gpkg_geometry(blob):
    """``(kind, coords)`` of a GeoPackage geometry blob: the "GP" header, an optional envelope, then WKB."""
    if blob is None:
        return None, None
    blob = bytes(blob)
    if blob[:2] != b"GP":
        return "not a GeoPackage geometry", ()
    envelope = (blob[3] >> 1) & 0x07
    return _wkb_coords(blob[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get(envelope, 0):])


def read_gpkg(path):
    """The GeoPackage as plain data, read with sqlite3 in read-only mode (no GDAL, no QGIS).

    ``{"contents": {table: (data_type, srs_id, last_change)}, "metadata": {key: value},
    "tables": {table: {"columns": [...], "types": [declared type of each column],
    "rows": [(fid, kind, coords, {column: value})]}}}``
    """
    connection = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
    try:
        contents = {row[0]: (row[1], row[2], row[3]) for row in connection.execute(
            "SELECT table_name, data_type, srs_id, last_change FROM gpkg_contents")}
        metadata = {}
        if "_fiberq_metadata" in contents:
            metadata = dict(connection.execute("SELECT key, value FROM _fiberq_metadata"))
        tables = {}
        for table, (data_type, _srs, _changed) in sorted(contents.items()):
            if data_type != "features":
                continue
            info = list(connection.execute(f'PRAGMA table_info("{table}")'))
            columns = [row[1] for row in info]
            rows = []
            for values in connection.execute(f'SELECT * FROM "{table}" ORDER BY fid'):
                record = dict(zip(columns, values))
                kind, coords = _gpkg_geometry(record.pop("geom"))
                rows.append((record.pop("fid"), kind, coords, record))
            tables[table] = {"columns": columns, "types": [row[2] for row in info], "rows": rows}
        return {"contents": contents, "metadata": metadata, "tables": tables}
    finally:
        connection.close()


def _same(expected, found):
    if isinstance(expected, bool):
        return found == int(expected)
    if isinstance(expected, float):
        return isinstance(found, (int, float)) and abs(found - expected) <= TOLERANCE + 1e-9
    return found == expected


#: The column type GDAL's GeoPackage driver declares for each OGR field type write_gpkg() uses; a bool field is
#: an OFTInteger with the OFSTBoolean subtype, declared BOOLEAN.
_DECLARED = {"OFTString": "TEXT", "OFTInteger": "MEDIUMINT", "OFTReal": "REAL"}


def column_types(canonical, model):
    """The declared types of a table's columns, as write_gpkg() makes them: the fid, the geometry, the fields."""
    from fiberq.models import schema

    types = {f.key: f.field_type for f in schema.LAYER_SCHEMAS[canonical].fields}
    declared = ["INTEGER", _geometry_kind(canonical).upper()]
    for key in model["fields"][canonical]:
        declared.append("BOOLEAN" if types[key] == "bool" else _DECLARED[_OGR_TYPE[types[key]]])
    return declared


def gpkg_differences(path, model):
    """Every way the GeoPackage at ``path`` differs from ``model``, one line each; [] when it holds the model."""
    from fiberq.models import schema

    found = read_gpkg(path)
    out = []
    epsg = int(CRS.split(":")[1])
    expected_tables = {table_name(model["names"][c]): c for c in BUILD_ORDER}
    if found["contents"].get("_fiberq_metadata", (None,))[0] != "attributes":
        out.append("_fiberq_metadata is not registered in gpkg_contents as 'attributes'")
    if found["metadata"] != {"schema_version": schema.SCHEMA_VERSION}:
        out.append(f"_fiberq_metadata holds {found['metadata']}, not schema_version {schema.SCHEMA_VERSION}")
    extra = sorted(set(found["contents"]) - set(expected_tables) - {"_fiberq_metadata"})
    if extra:
        out.append(f"tables nobody expects: {', '.join(extra)}")
    stamped = sorted(table for table, (_type, _srs, changed) in found["contents"].items() if changed != LAST_CHANGE)
    if stamped:
        out.append(f"gpkg_contents.last_change is not {LAST_CHANGE} for {', '.join(stamped)}")
    for table, canonical in sorted(expected_tables.items()):
        if table not in found["tables"]:
            out.append(f"{table}: missing")
            continue
        if found["contents"][table][1] != epsg:
            out.append(f"{table}: srs_id {found['contents'][table][1]}, not {epsg}")
        columns = ["fid", "geom"] + model["fields"][canonical]
        if found["tables"][table]["columns"] != columns:
            out.append(f"{table}: columns {found['tables'][table]['columns']}, not {columns}")
            continue
        types = column_types(canonical, model)
        if found["tables"][table]["types"] != types:
            out.append(f"{table}: column types {found['tables'][table]['types']}, not {types}")
        rows = found["tables"][table]["rows"]
        expected_rows = model["rows"][canonical]
        if [r[0] for r in rows] != [r[0] for r in expected_rows]:
            out.append(f"{table}: fids {[r[0] for r in rows]}, not {[r[0] for r in expected_rows]}")
            continue
        kind = _geometry_kind(canonical)
        for (fid, coords, attrs), (_fid, found_kind, found_coords, found_attrs) in zip(expected_rows, rows):
            if found_kind != kind or tuple(found_coords) != tuple(coords):
                out.append(f"{table} fid {fid}: geometry {found_kind} {found_coords}, not {kind} {coords}")
            for key, value in attrs.items():
                if not _same(value, found_attrs.get(key)):
                    out.append(f"{table} fid {fid}: {key} is {found_attrs.get(key)!r}, not {value!r}")
    return out


def read_qgs(qgz_path):
    """The project XML inside a .qgz, parsed (QGIS not needed)."""
    with zipfile.ZipFile(qgz_path) as archive:
        names = [n for n in archive.namelist() if n.endswith(".qgs")]
        if len(names) != 1:
            raise ValueError(f"{qgz_path} holds {len(names)} .qgs files, not one")
        data = archive.read(names[0])
    return ElementTree.fromstring(data), data.decode("utf-8")


def _entry(root, scope, key):
    """A project entry as QGIS 3 writes it: ``<properties><scope><a><b type=...>value``."""
    node = root.find("properties/" + scope + "/" + key)
    return None if node is None else (node.text or "")


def qgz_differences(qgz_path, model):
    """Every way the project at ``qgz_path`` differs from what write_project() writes for ``model``."""
    from fiberq.core.schema_version import SCHEMA_VERSION_KEY, SCHEMA_VERSION_SCOPE
    from fiberq.models import schema

    root, _text = read_qgs(qgz_path)
    out = []
    for attribute in ("saveUser", "saveUserFull"):
        if root.get(attribute):
            out.append(f"the project names a user: {attribute}={root.get(attribute)!r}")
    if root.findtext("projectCrs/spatialrefsys/authid") != CRS:
        out.append(f"project CRS {root.findtext('projectCrs/spatialrefsys/authid')!r}, not {CRS}")
    if _entry(root, "Measure", "Ellipsoid") != ELLIPSOID:
        out.append(f"ellipsoid {_entry(root, 'Measure', 'Ellipsoid')!r}, not {ELLIPSOID}")
    expected = {model["layer_ids"][c]: (model["names"][c], f"./{GPKG_NAME}|layername={table_name(model['names'][c])}")
                for c in BUILD_ORDER}
    layers = {node.findtext("id"): (node.findtext("layername"), node.findtext("datasource"))
              for node in root.findall("projectlayers/maplayer")}
    if layers != expected:
        for layer_id in sorted(set(layers) | set(expected)):
            if layers.get(layer_id) != expected.get(layer_id):
                out.append(f"layer {layer_id}: {layers.get(layer_id)}, not {expected.get(layer_id)}")
    order = [node.get("id") for node in root.findall("layer-tree-group/layer-tree-layer")]
    if order != [model["layer_ids"][c] for c in TREE_ORDER]:
        out.append(f"layer tree order {order}")
    entries = model["entries"]
    for key, wrapped in ((RELATIONS_KEY, {"relations": entries["relations"]}),
                         (LATENT_KEY, {"cables": entries["latent"]}),
                         (COLOR_CATALOGS_KEY, {"catalogs": entries["catalogs"]})):
        value = _entry(root, LEGACY_SCOPE, key)
        try:
            stored = json.loads(value) if value is not None else None
        except ValueError:
            stored = value
        if stored != wrapped:
            out.append(f"{LEGACY_SCOPE}/{key} holds {value!r}")
    if _entry(root, SCHEMA_VERSION_SCOPE, SCHEMA_VERSION_KEY) != schema.SCHEMA_VERSION:
        out.append(f"schema version {_entry(root, SCHEMA_VERSION_SCOPE, SCHEMA_VERSION_KEY)!r}")
    for tag, value in (("title", TITLE), ("author", AUTHOR), ("abstract", ABSTRACT)):
        if root.findtext("projectMetadata/" + tag) != value:
            out.append(f"metadata {tag} {root.findtext('projectMetadata/' + tag)!r}")
    creation = root.findtext("projectMetadata/creation") or ""
    if not creation.startswith("%04d-%02d-%02dT%02d:%02d:%02d" % CREATED):
        out.append(f"metadata creation {creation!r}")
    if root.find("ProjectViewSettings/DefaultViewExtent") is None:
        out.append("no default view extent")
    style = root.find("ProjectStyleSettings")
    if style is None or style.get("RandomizeDefaultSymbolColor") != "0":
        out.append("new symbols get random colours")
    # Every label in the font family of FiberQ's own styles, falling back to FALLBACK_FONTS: a font the machine that
    # wrote the project has and the reader's QGIS has not makes QGIS warn, once for each layer, that it is missing.
    font = fiberq_label_font()
    for node in root.findall("projectlayers/maplayer"):
        families = sorted({style.get("fontFamily") for style in node.iter("text-style")} - {font}, key=str)
        if families:
            out.append(f"{node.findtext('layername')} labels in {', '.join(map(repr, families))}, not {font!r}")
        for style in node.iter("text-style"):
            fallbacks = tuple(family.get("name") for family in style.findall("families/family"))
            if fallbacks != FALLBACK_FONTS:
                out.append(f"{node.findtext('layername')} labels fall back to {fallbacks}, not {FALLBACK_FONTS}")
    # Nothing of the machine that wrote it. Every layer reads the GeoPackage beside the project, every SVG is named
    # without a folder (QGIS looks it up in its SVG paths, where FiberQ puts its icons), and no value anywhere, the
    # symbols QGIS keeps as embedded XML documents included, is an absolute path or a file URL.
    sources = [node.findtext("datasource") or "" for node in root.findall("projectlayers/maplayer")]
    sources += [node.get("source") or "" for node in root.iter("layer-tree-layer")]
    for source in sources:
        if not source.startswith("./"):
            out.append(f"a layer reads {source!r}, not a file beside the project")
    for value in _strings(root):
        if value.lower().endswith(".svg") and ("/" in value or "\\" in value):
            out.append(f"an SVG is named with its folder: {value!r}")
        elif _ABSOLUTE.match(value) or "file:" in value.lower():
            out.append(f"the project names a path of the machine that wrote it: {value[:100]!r}")
    return out


#: The start of an absolute path: POSIX, Windows (a drive or a share) or a home folder.
_ABSOLUTE = re.compile(r"/|\\\\|[A-Za-z]:[\\/]|~[/\\]")


def _strings(element):
    """Every attribute value and text of an XML tree, and of the XML documents some of its values hold."""
    for node in element.iter():
        values = list(node.attrib.values())
        if node.text and node.text.strip():
            values.append(node.text.strip())
        for value in values:
            if value.startswith("<"):
                try:
                    embedded = ElementTree.fromstring(value)
                except ElementTree.ParseError:
                    pass
                else:
                    yield from _strings(embedded)
                    continue
            yield value


def _plain(value):
    """A category value as text, NULL as ''."""
    if value is None or (hasattr(value, "isNull") and value.isNull()):
        return ""
    return str(value)


def _symbol_kinds(symbol):
    """``[(symbol layer type, SVG file name or '')]`` of a symbol, top level only."""
    if symbol is None:
        return None
    kinds = []
    for index in range(symbol.symbolLayerCount()):
        layer = symbol.symbolLayer(index)
        svg = os.path.basename(layer.path()) if layer.layerType() == "SvgMarker" else ""
        kinds.append((layer.layerType(), svg))
    return kinds


def style_summary(layer):
    """What the styling of ``layer`` decides, as plain values read through the QGIS API.

    The renderer, its categories and the kinds of its symbol layers with their SVG names; the labels: on or off,
    the field or expression and the priority; each field's alias and editor widget. Not the sizes, colours or
    label placement, which differ between QGIS versions: FiberQ's manhole labels are placed one way on 3.22 and
    another on 3.44.
    """
    renderer = layer.renderer()
    summary = {"renderer": None if renderer is None else renderer.type()}
    if renderer is not None and renderer.type() == "categorizedSymbol":
        summary["classified by"] = renderer.classAttribute()
        summary["categories"] = [(_plain(c.value()), c.label(), _symbol_kinds(c.symbol()))
                                 for c in renderer.categories()]
    elif renderer is not None and renderer.type() == "singleSymbol":
        summary["symbol"] = _symbol_kinds(renderer.symbol())
    summary["labels on"] = layer.labelsEnabled()
    labeling = layer.labeling()
    if labeling is not None and labeling.type() == "simple":
        settings = labeling.settings()
        summary["label text"] = (settings.fieldName, bool(settings.isExpression))
        summary["label priority"] = settings.priority
    else:
        summary["labeling"] = None if labeling is None else labeling.type()
    fields = layer.fields()
    summary["aliases"] = {fields.at(i).name(): layer.attributeAlias(i) for i in range(fields.count())}
    summary["editor widgets"] = {fields.at(i).name(): layer.editorWidgetSetup(i).type() for i in range(fields.count())}
    return summary


def style_differences(project, model, canonicals=BUILD_ORDER):
    """Every way the layers of ``project`` (the tutorial project, read) are styled other than write_project() does.

    Styles a new layer over each layer's source as write_project() does and compares the two style_summary()s,
    both taken on this QGIS. Needs a running QgsApplication; changes nothing in ``project``.
    """
    from qgis.core import QgsVectorLayer

    out = []
    for canonical in canonicals:
        name = model["names"][canonical]
        saved = project.mapLayer(model["layer_ids"][canonical])
        if saved is None:
            out.append(f"{name}: not in the project")
            continue
        fresh = QgsVectorLayer(saved.source(), name, saved.providerType())
        if not fresh.isValid():
            out.append(f"{name}: {saved.source()} does not load")
            continue
        _style(canonical, fresh)
        have, want = style_summary(saved), style_summary(fresh)
        del fresh
        for key in sorted(set(have) | set(want)):
            old, new = have.get(key), want.get(key)
            if isinstance(old, dict) and isinstance(new, dict):
                for field in sorted(set(old) | set(new)):
                    if old.get(field) != new.get(field):
                        out.append(f"{name}: {key}, {field}: {old.get(field)!r}, not {new.get(field)!r}")
            elif old != new:
                out.append(f"{name}: {key} {old!r}, not {new!r}")
    return out


# ---------------------------------------------------------------------------
# The files, end to end
# ---------------------------------------------------------------------------

def _journal_mode(path):
    """1 for a rollback journal, 2 for WAL: bytes 18 and 19 of an SQLite file."""
    with open(path, "rb") as handle:
        header = handle.read(20)
    return header[18], header[19]


def generate(out_dir):
    """Write tutorial.gpkg and tutorial.qgz into ``out_dir`` (new or empty, outside docs/), then check them.

    Returns the model. Raises if the directory is unsuitable or a check fails.
    """
    out_dir = os.path.abspath(out_dir)
    docs = os.path.realpath(os.path.join(REPO_ROOT, "docs"))
    if os.path.realpath(out_dir) == docs or os.path.realpath(out_dir).startswith(docs + os.sep):
        raise ValueError(f"{out_dir} is inside docs/: write into a new directory and copy the files")
    os.makedirs(out_dir, exist_ok=True)
    if os.listdir(out_dir):
        raise FileExistsError(f"{out_dir} is not empty")
    gpkg_path = os.path.join(out_dir, GPKG_NAME)
    qgz_path = os.path.join(out_dir, QGZ_NAME)

    model = build_model()
    write_gpkg(gpkg_path, model)
    write_project(gpkg_path, qgz_path, model)

    problems = []
    if _journal_mode(gpkg_path) != (1, 1):
        problems.append(f"{GPKG_NAME} is left in journal mode {_journal_mode(gpkg_path)}, not (1, 1)")
    leftovers = sorted(set(os.listdir(out_dir)) - {GPKG_NAME, QGZ_NAME})
    if leftovers:
        problems.append(f"files beside the dataset: {', '.join(leftovers)}")
    problems += gpkg_differences(gpkg_path, model)
    problems += qgz_differences(qgz_path, model)
    if problems:
        raise RuntimeError("the written dataset is not the model:\n  " + "\n  ".join(problems))
    return model


def write_zip(zip_path, folder=DATA_DIR):
    """Zip ``folder`` (docs/tutorial-data/) to the same bytes every time. Refuses to overwrite."""
    present = sorted(os.listdir(folder))
    if present != sorted(DATA_FILES):
        raise ValueError(f"{folder} holds {present}, not {sorted(DATA_FILES)}: a -wal or -shm file means the "
                         f"GeoPackage was opened in place")
    entries = [zipfile.ZipInfo(ZIP_TOP, CREATED)]
    entries[0].external_attr = (0o40755 << 16) | 0x10
    for name in sorted(DATA_FILES):
        info = zipfile.ZipInfo(ZIP_TOP + name, CREATED)
        info.external_attr = 0o100644 << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        entries.append(info)
    with zipfile.ZipFile(zip_path, "x") as archive:
        for info in entries:
            info.create_system = 3
            if info.filename == ZIP_TOP:
                archive.writestr(info, b"")
                continue
            with open(os.path.join(folder, info.filename[len(ZIP_TOP):]), "rb") as handle:
                archive.writestr(info, handle.read(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return zip_path


def _report(model, out_dir):
    print(f"Wrote {os.path.join(out_dir, GPKG_NAME)}")
    print(f"Wrote {os.path.join(out_dir, QGZ_NAME)}")
    print(f"  layers    {len(model['counts'])}")
    print(f"  features  {model['features']}")
    for canonical in BUILD_ORDER:
        print(f"    {model['names'][canonical]:<20} {model['counts'][canonical]}")
    print("  cables (duzina_m, slack_m, total_len_m; ground length)")
    for cable in model["cables"]:
        print(f"    {cable['id']} {cable['naziv']:<30} {cable['duzina_m']:>9.3f} {cable['slack_m']:>6.1f} "
              f"{cable['total_len_m']:>9.3f}  {cable['ground_m']:.4f}")


def main(argv=None):
    """Command-line entry point."""
    if REPO_ROOT not in sys.path:
        sys.path.insert(0, REPO_ROOT)     # in main() only: an importer keeps control of sys.path
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out_dir", nargs="?", help="a new or empty directory for tutorial.gpkg and tutorial.qgz")
    parser.add_argument("--zip", metavar="ZIP", help="zip docs/tutorial-data/ to this new file instead")
    args = parser.parse_args(argv)
    if bool(args.out_dir) == bool(args.zip):
        parser.error("give either an output directory or --zip <path>")
    if args.zip:
        print(f"Wrote {write_zip(args.zip)}")
        return 0

    from qgis.core import QgsApplication

    app = None
    if QgsApplication.instance() is None:
        QgsApplication.setPrefixPath("/usr", True)
        app = QgsApplication([], False)
        app.initQgis()
    try:
        model = generate(args.out_dir)
    finally:
        if app is not None:
            app.exitQgis()
    _report(model, os.path.abspath(args.out_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
