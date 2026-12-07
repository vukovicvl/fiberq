# SPDX-License-Identifier: GPL-3.0-or-later
"""The tutorial dataset in docs/tutorial-data/ is what its generator builds (WP6 6.2).

docs/tutorial-data/ is a deliverable: readers download it, follow the tutorial and expect to see
what it says they will see. It is written once, by tests/fixtures/make_tutorial_project.py in
the pinned QGIS 3.44 image, and committed. These tests rebuild the generator's model on this QGIS
and compare it with the committed files, so a change to the generator, the schema or FiberQ's
measures fails here until the files are written again. They also check what the tutorial relies
on: every layer type holds features, only FiberQ's own codes are stored, every identity is
unique, validation finds exactly the one planted fault, which recalculating lengths fixes, the
README names the QGIS that saved the project, and the zip holds what the tutorial's first step
says it does.

By content, not by bytes: this QGIS measures with its own PROJ and GeographicLib, and a project's
bytes change every time it is written (QGIS records when it saved it, names its style database
at random and gives the symbols random ids and the layers random elevation-profile colours,
among other things). The GeoPackage is read with sqlite3 and the project's XML with zipfile,
from copies in a temporary folder. Only the validation fixture opens the project in QGIS, from a
copy of its own, since QGIS writes to a GeoPackage it opens; it also compares each layer's style,
as this QGIS reads it, with a new layer styled the generator's way. Reading a committed project
needs no setId(), so this runs on every QGIS leg, 3.22 included. It imports qgis at the top, so
the fast stage leaves it out.
"""
import copy
import pathlib
import re
import shutil
import sys
import zipfile

import pytest
from qgis.core import QgsProject

REPO = pathlib.Path(__file__).resolve().parent.parent
DATA = REPO / "docs" / "tutorial-data"
FIXTURES = REPO / "tests" / "fixtures"

if str(FIXTURES) not in sys.path:
    sys.path.insert(0, str(FIXTURES))

import make_tutorial_project as tutorial  # noqa: E402

#: Said when a committed file no longer matches the generator.
REGENERATE = ("no longer matches tests/fixtures/make_tutorial_project.py. Write the dataset again as the "
              "generator's docstring says (in the pinned 3.44 image) and commit both files:\n  ")


@pytest.fixture(scope="module")
def model(qgis_app):
    """The generator's model, built on this QGIS: its lengths are this QGIS's measurements."""
    return tutorial.build_model()


def _copy(tmp_path_factory, name):
    folder = tmp_path_factory.mktemp(name)
    for file_name in (tutorial.GPKG_NAME, tutorial.QGZ_NAME):
        shutil.copyfile(DATA / file_name, folder / file_name)
    return folder


@pytest.fixture(scope="module")
def copies(tmp_path_factory):
    """The committed files, copied: the comparisons read these, never the tree."""
    return _copy(tmp_path_factory, "tutorial_data")


@pytest.fixture(scope="module")
def opened(qgis_app, tmp_path_factory, model):
    """What opening a copy of the project in QGIS finds: the layers, a validation run, the length plan, the styles.

    Plain values only. No QgsProject leaves this fixture: one that outlives its test is destroyed at
    interpreter teardown, which segfaults on QGIS 4.0.
    """
    from fiberq.core.length_manager import plan_recalculation
    from fiberq.core.validation_manager import run_validation

    folder = _copy(tmp_path_factory, "tutorial_opened")
    project = QgsProject()
    try:
        read = project.read(str(folder / tutorial.QGZ_NAME))
        layers = {layer_id: (layer.name(), layer.isValid()) for layer_id, layer in project.mapLayers().items()}
        result = run_validation(project=project)
        plan = plan_recalculation(project)
        styles = tutorial.style_differences(project, model)
        # Last, as it changes the project: two deliberate changes to the cables' style, which the comparison
        # must name.
        cables = project.mapLayer(model["layer_ids"]["Underground cables"])
        cables.renderer().setClassAttribute("tip")
        cables.setFieldAlias(cables.fields().indexOf("podtip"), "Changed")
        style_bite = tutorial.style_differences(project, model, ("Underground cables",))
        return {
            "read": read,
            "crs": project.crs().authid(),
            "ellipsoid": project.ellipsoid(),
            "layers": layers,
            "issues": [(issue.rule_id, issue.severity.value, issue.layer_name, issue.feature_id,
                        dict(issue.details or {})) for issue in result.issues],
            "ran_rules": list(result.ran_rules),
            "rule_errors": list(result.rule_errors),
            "feature_counts": dict(result.feature_counts),
            "schema_version": result.schema_version,
            "changes": [(c.layer_name, c.feature_id, c.field_name, c.old_value, c.new_value) for c in plan.changes],
            "changed_features": plan.feature_count,
            "not_planned": list(plan.failed_layers) + list(plan.skipped_layers),
            "styles": styles,
            "style_bite": style_bite,
        }
    finally:
        project.clear()
        del project


def _stale(model):
    return next(cable for cable in model["cables"] if cable["id"] == tutorial.STALE_CABLE)


# ---------------------------------------------------------------------------
# The committed files are the generator's
# ---------------------------------------------------------------------------

def test_the_folder_holds_the_published_files_and_nothing_else():
    held = sorted(path.name for path in DATA.iterdir())
    assert held == sorted(tutorial.DATA_FILES), (
        f"docs/tutorial-data/ holds {held}. A -wal or -shm file there means the GeoPackage was opened in "
        f"place; open a copy instead.")


def test_the_geopackage_is_what_the_generator_builds(model, copies):
    differences = tutorial.gpkg_differences(str(copies / tutorial.GPKG_NAME), model)
    assert differences == [], "docs/tutorial-data/tutorial.gpkg " + REGENERATE + "\n  ".join(differences)


def test_the_project_is_what_the_generator_writes(model, copies):
    differences = tutorial.qgz_differences(str(copies / tutorial.QGZ_NAME), model)
    assert differences == [], "docs/tutorial-data/tutorial.qgz " + REGENERATE + "\n  ".join(differences)


def test_the_comparison_finds_one_changed_value(model, copies):
    """The comparison bites: one stored length moved by a centimetre is one difference, and it is named."""
    changed = copy.deepcopy(model)
    canonical, fid = model["fid_of"]["UC1"]
    attrs = changed["rows"][canonical][fid - 1][2]
    attrs["duzina_m"] = attrs["duzina_m"] + 0.01
    differences = tutorial.gpkg_differences(str(copies / tutorial.GPKG_NAME), changed)
    assert len(differences) == 1 and f"fid {fid}: duzina_m" in differences[0], differences


def test_the_comparison_finds_what_the_writing_machine_left(model, copies, tmp_path):
    """An SVG named with its folder, a layer read from an absolute path, a label in the writing machine's
    default font and a label without the fallback fonts are each named."""
    font = tutorial.fiberq_label_font()
    changed = tmp_path / tutorial.QGZ_NAME
    with zipfile.ZipFile(copies / tutorial.QGZ_NAME) as archive:
        items = [(info, archive.read(info.filename)) for info in archive.infolist()]
    with zipfile.ZipFile(changed, "x", zipfile.ZIP_DEFLATED) as archive:
        for info, data in items:
            if info.filename.endswith(".qgs"):
                text = data.decode("utf-8")
                edited = text.replace('value="map_odf.svg"', 'value="C:\\icons\\map_odf.svg"')
                edited = edited.replace("<datasource>./tutorial.gpkg|layername=ODF<",
                                        "<datasource>/Users/someone/tutorial.gpkg|layername=ODF<")
                edited = edited.replace(f'fontFamily="{font}"', 'fontFamily="DejaVu LGC Sans"', 1)
                edited, emptied = re.subn(r"<families>.*?</families>", "<families/>", edited, count=1, flags=re.S)
                assert edited.count("C:\\icons") == 1 and edited.count("/Users/someone") == 1
                assert edited.count('fontFamily="DejaVu LGC Sans"') == 1 and emptied == 1
                data = edited.encode("utf-8")
            archive.writestr(info, data)
    differences = tutorial.qgz_differences(str(changed), model)
    assert any(line.startswith("an SVG is named with its folder: 'C:") for line in differences), differences
    assert any(line.startswith("a layer reads '/Users/someone/") for line in differences), differences
    fonts = [line for line in differences if line.endswith(f"labels in 'DejaVu LGC Sans', not {font!r}")]
    assert len(fonts) == 1, differences
    unfallen = f"labels fall back to (), not {tutorial.FALLBACK_FONTS}"
    assert len([line for line in differences if line.endswith(unfallen)]) == 1, differences


def test_the_project_styles_its_layers_as_the_generator_does(opened):
    """Renderers, categories, symbol kinds and SVGs, labels and their priority, aliases and editor widgets."""
    assert opened["styles"] == [], "docs/tutorial-data/tutorial.qgz " + REGENERATE + "\n  ".join(opened["styles"])


def test_the_style_comparison_finds_two_changes(opened):
    bite = opened["style_bite"]
    assert len(bite) == 2, bite
    assert any("classified by 'tip', not 'podtip'" in line for line in bite), bite
    assert any("aliases, podtip: 'Changed', not 'Segment type'" in line for line in bite), bite


def test_the_model_is_the_same_every_time(model, qgis_app):
    again = tutorial.build_model()
    assert again["rows"] == model["rows"]
    assert again["entries"] == model["entries"]


# ---------------------------------------------------------------------------
# What the tutorial relies on
# ---------------------------------------------------------------------------

def test_every_layer_type_holds_features(copies):
    from fiberq.models import schema

    assert sorted(tutorial.BUILD_ORDER) == sorted(schema.LAYER_SCHEMAS)
    tables = tutorial.read_gpkg(str(copies / tutorial.GPKG_NAME))["tables"]
    names = tutorial.layer_names()
    empty = [canonical for canonical in schema.LAYER_SCHEMAS
             if not tables.get(tutorial.table_name(names[canonical]), {}).get("rows")]
    assert empty == [], f"layer types with no feature: {empty}"


def test_only_fiberq_codes_are_stored(copies):
    """A constrained field holds FiberQ's stored code, never the English label the form shows.

    Stricter than rule D1, which accepts both: the tutorial shows what FiberQ's own tools store.
    """
    from fiberq.models import schema

    tables = tutorial.read_gpkg(str(copies / tutorial.GPKG_NAME))["tables"]
    names = tutorial.layer_names()
    wrong, expected, checked = [], set(), set()
    for canonical, layer_schema in schema.LAYER_SCHEMAS.items():
        rows = tables[tutorial.table_name(names[canonical])]["rows"]
        for field in layer_schema.fields:
            allowed = set(field.value_map.values()) if field.value_map else set(field.options or ())
            if not allowed:
                continue
            expected.add((canonical, field.key))
            for fid, _kind, _coords, attrs in rows:
                checked.add((canonical, field.key))
                if attrs.get(field.key) not in allowed:
                    wrong.append(f"{canonical} fid {fid}: {field.key} = {attrs.get(field.key)!r}")
    assert wrong == []
    assert checked == expected, f"constrained fields with no value to check: {sorted(expected - checked)}"


def test_every_identity_is_present_and_unique(copies):
    tables = tutorial.read_gpkg(str(copies / tutorial.GPKG_NAME))["tables"]
    seen, problems = {}, []
    for table, data in sorted(tables.items()):
        for fid, _kind, _coords, attrs in data["rows"]:
            value = attrs.get("fiberq_uuid")
            if not value or not value.startswith(tutorial.UUID_PREFIX + "-"):
                problems.append(f"{table} fid {fid}: fiberq_uuid {value!r}")
            elif value in seen:
                problems.append(f"{table} fid {fid}: fiberq_uuid {value} is also {seen[value]}")
            seen[value] = (table, fid)
    assert problems == []
    assert len(seen) == sum(len(data["rows"]) for data in tables.values())


def test_validation_finds_only_the_planted_stale_length(opened, model):
    from fiberq.core.validation_rules import RULES

    assert opened["read"]
    assert (opened["crs"], opened["ellipsoid"]) == (tutorial.CRS, tutorial.ELLIPSOID)
    assert opened["layers"] == {model["layer_ids"][c]: (model["names"][c], True) for c in tutorial.BUILD_ORDER}
    assert opened["schema_version"] == "1.0"
    assert opened["rule_errors"] == []
    assert sorted(opened["ran_rules"]) == sorted(rule.id for rule in RULES) and len(opened["ran_rules"]) == 14
    assert opened["feature_counts"] == model["counts"]

    canonical, fid = model["fid_of"][tutorial.STALE_CABLE]
    found = [issue[:4] for issue in opened["issues"]]
    assert found == [("D3", "warning", model["names"][canonical], fid)], opened["issues"]
    details = opened["issues"][0][4]
    stale = _stale(model)
    assert details["field"] == "duzina_m"
    assert details["stored"] == pytest.approx(stale["duzina_m"], abs=1e-3)
    assert details["computed"] == pytest.approx(stale["ground_m"], abs=1e-3)
    assert details["stored"] - details["computed"] == pytest.approx(tutorial.STALE_EXTRA_M, abs=2e-3)


def test_recalculating_lengths_changes_only_that_cable(opened, model):
    canonical, fid = model["fid_of"][tutorial.STALE_CABLE]
    stale = _stale(model)
    assert opened["not_planned"] == []
    assert opened["changed_features"] == 1
    assert sorted(change[2] for change in opened["changes"]) == ["duzina_m", "total_len_m"]
    for layer, feature, _field, old, new in opened["changes"]:
        assert (layer, feature) == (model["names"][canonical], fid)
        assert old == pytest.approx(stale["duzina_m"], abs=1e-3)     # no slack on it: total = length
        assert new == pytest.approx(stale["ground_m"], abs=1e-3)


def test_the_readme_says_what_the_dataset_holds(model, copies):
    text = (DATA / "README.md").read_text(encoding="utf-8")
    counts = {name: int(number) for name, number in re.findall(r"^\| ([^|*]+?) \| (\d+) \|$", text, re.M)}
    assert counts == {model["names"][c]: model["counts"][c] for c in tutorial.BUILD_ORDER}
    assert re.findall(r"^\| \*\*Total\*\* \| \*\*(\d+)\*\* \|$", text, re.M) == [str(model["features"])]
    flat = " ".join(text.split())
    stale = _stale(model)
    for phrase in ('"' + stale["naziv"] + '"', f"{stale['layer']}, feature {stale['fid']}",
                   f"stores {stale['duzina_m']:.3f} m", f"measures {stale['ground_m']:.3f} m"):
        assert phrase in flat, f"the README no longer says {phrase!r}"
    # The QGIS that saved the project, which the README names (as the tutorial's step 2 does): the only QGIS
    # version it gives to the patch release.
    saved = tutorial.read_qgs(str(copies / tutorial.QGZ_NAME))[0].get("version").split("-")[0]
    named = re.findall(r"(?<![\d.])[34]\.\d+\.\d+(?!\.?\d)", flat)
    assert named and set(named) == {saved}, f"the README names QGIS {sorted(set(named))}; {saved} saved the project"


def test_the_zip_comes_out_the_same_every_time(tmp_path):
    first = pathlib.Path(tutorial.write_zip(str(tmp_path / "first.zip")))
    second = pathlib.Path(tutorial.write_zip(str(tmp_path / "second.zip")))
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        assert archive.namelist() == [tutorial.ZIP_TOP] + [tutorial.ZIP_TOP + n for n in sorted(tutorial.DATA_FILES)]
        assert {info.date_time for info in archive.infolist()} == {tutorial.CREATED}
        for name in tutorial.DATA_FILES:
            assert archive.read(tutorial.ZIP_TOP + name) == (DATA / name).read_bytes()
    # Step 1 of docs/tutorial.md says what the reader finds in the zip: its folder and the files in it.
    text = " ".join((REPO / "docs" / "tutorial.md").read_text(encoding="utf-8").split())
    step_1 = text.split("**1. ", 1)[1].split("**2. ", 1)[0]
    for name in (tutorial.ZIP_TOP.rstrip("/"),) + tuple(tutorial.DATA_FILES):
        assert f"`{name}`" in step_1, f"step 1 of docs/tutorial.md no longer names `{name}`, which the zip holds"
    assert len(tutorial.DATA_FILES) == 3 and "the same three files" in step_1, "step 1 no longer counts the files"
