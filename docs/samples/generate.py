#!/usr/bin/env python3
"""Regenerate everything in ``docs/samples/`` from the demo project.

Run inside a QGIS environment (the CI containers work):

    python docs/samples/generate.py
    python docs/samples/generate.py --reports-only

Writes the demo GeoPackage, the QGIS project, the three report formats of a
validation run over them, and the example interchange bundle in both profiles.
With ``--reports-only`` it writes the three reports alone, from the committed
demo project, and leaves the GeoPackage, the project and the bundles as they
are: the step of a version bump (RELEASE.md), as a report names the plugin
version that wrote it.
Everything here is committed, so the published sample matches what the plugin
actually produces -- but that only stays true if this is re-run whenever the
rules or the format change. ``tests/test_sample_report.py`` fails if the
committed HTML drifts from a fresh run, and ``tests/test_sample_bundle.py``
fails if the committed bundle stops round-tripping.

The timestamp is fixed rather than taken from the clock: a regenerated report
should differ only where the rules differ, so the diff is reviewable.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
for path in (REPO_ROOT, os.path.join(REPO_ROOT, "tests", "fixtures")):
    if path not in sys.path:
        sys.path.insert(0, path)

#: Fixed so regenerating produces a clean diff. Bump it when the demo changes
#: enough that "when was this generated" is a fair question.
TIMESTAMP = "2026-07-30T22:00:00"

GPKG = os.path.join(HERE, "demo_project.gpkg")
QGZ = os.path.join(HERE, "demo_project.qgz")
REPORT_STEM = os.path.join(HERE, "demo-validation")
BUNDLE = os.path.join(HERE, "demo-bundle.gpkg")
BUNDLE_GEOJSON = os.path.join(HERE, "demo-bundle-geojson")


def build(timestamp: str = TIMESTAMP):
    """Write the demo data and its reports. Returns the ValidationResult."""
    from qgis.core import QgsProject

    from make_demo_project import build_demo_gpkg, build_demo_project

    from fiberq.core.interchange_bundle import InterchangeBundleWriter

    build_demo_gpkg(GPKG)
    build_demo_project(GPKG, QGZ)

    project = QgsProject()
    project.read(QGZ)

    result = write_reports(project, timestamp)

    # The published example bundle (WP3). Written from the same demo project as
    # the reports, on purpose: a reader can open the project and the bundle side
    # by side and see what the format did with each layer, rather than taking a
    # separate synthetic file on trust.
    for stale in (BUNDLE,):
        if os.path.exists(stale):
            os.remove(stale)
    writer = InterchangeBundleWriter(project)
    bundle = writer.write(BUNDLE)
    if not bundle.ok:
        raise SystemExit(f"bundle export failed: {bundle.errors}")
    geojson = writer.write_geojson(BUNDLE_GEOJSON)
    if not geojson.ok:
        raise SystemExit(f"GeoJSON bundle export failed: {geojson.errors}")
    return result, bundle, geojson


def write_reports(project, timestamp: str = TIMESTAMP, stem: str = REPORT_STEM):
    """Validate ``project`` and write the run's report in its three formats, ``<stem>.html``, ``.json`` and
    ``.csv``, stamped with the plugin version that wrote them. Returns the ValidationResult."""
    from fiberq import __version__ as plugin_version
    from fiberq.core.validation_manager import run_validation
    from fiberq.core.validation_report import write_report

    result = run_validation(project=project, timestamp=timestamp,
                            plugin_version=plugin_version)
    result.project_name = "FiberQ demo project"
    for fmt in ("html", "json", "csv"):
        write_report(result, f"{stem}.{fmt}", fmt)
    return result


def reports_only(timestamp: str = TIMESTAMP, stem: str = REPORT_STEM):
    """The three reports of a validation run over the committed demo project, written as :func:`build` writes
    them; nothing else is written. QGIS reads a copy of the project and its GeoPackage in a temporary folder:
    in the QGIS 3.22 image a read of the project and its layers changes the GeoPackage's SQLite header, which
    would leave the committed file modified. Returns the ValidationResult."""
    import shutil
    import tempfile

    from qgis.core import QgsProject

    with tempfile.TemporaryDirectory(prefix="fiberq-samples-") as folder:
        for path in (GPKG, QGZ):
            shutil.copy(path, folder)
        project = QgsProject()
        if not project.read(os.path.join(folder, os.path.basename(QGZ))):
            raise SystemExit(f"cannot read a copy of the demo project {QGZ}")
        result = write_reports(project, timestamp, stem)
        project.clear()
    return result


def main(argv=None):
    import argparse

    from qgis.core import QgsApplication

    parser = argparse.ArgumentParser(description="Regenerate docs/samples/ from the demo project.")
    parser.add_argument("--reports-only", action="store_true",
                        help="write the three reports alone, from the committed demo project")
    args = parser.parse_args(argv)
    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        if args.reports_only:
            result = reports_only()
        else:
            result, bundle, geojson = build()
            print(f"Demo project: {GPKG}")
            print(f"QGIS project: {QGZ}")
        counts = result.counts_by_severity()
        print(f"Reports:      {REPORT_STEM}.{{html,json,csv}}")
        print(f"Result:       {counts['error']} error(s), "
              f"{counts['warning']} warning(s), {counts['info']} info")
        if not args.reports_only:
            print(f"Bundle:       {BUNDLE} -- {bundle.summary()}")
            print(f"GeoJSON:      {BUNDLE_GEOJSON} -- {geojson.summary()}")
    finally:
        app.exitQgis()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
