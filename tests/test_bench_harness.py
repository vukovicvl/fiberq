"""The benchmark harness must refuse to produce a number it cannot stand behind.

``tools/bench/`` is dev-only tooling and CI never benchmarks anything -- a
timing taken on a shared runner is noise, and the plan says so. What CI can
check is the machinery that decides whether a timing is worth publishing:

* every scenario still runs on the XS dataset, holds its own post-condition and
  logs no error record. A scenario that quietly stopped doing the work would
  otherwise be published as a speed-up (`tools/bench/README.md`, fairness rule
  7). The post-conditions are the ``assert``s inside the scenario closures, so
  "the row came back ok" is the test for them.
* a dataset that is not the one the baseline was measured on is refused rather
  than measured (fairness rule 2).

Both go through a subprocess, deliberately. The harness replaces QMessageBox
for the life of the process and disables the logging module, and interpreter
teardown after the dialog scenarios is a reliable SIGSEGV on QGIS 4.0 -- which
is why the harness exits through ``os._exit``. A crash has to cost this test,
not the whole suite.

No timing is asserted anywhere here.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
BENCH = REPO_ROOT / "tools" / "bench"
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))

import bench_common as common  # noqa: E402

#: Wall-clock ceiling for one harness subprocess. The suite has no timeout
#: plugin, so without this a wedged worker would run until the CI job's own
#: limit. Generous: the whole smoke pass is about 47 s on the 3.40 and 4.2 images.
TIMEOUT_S = 900

#: Cables for the three ``slack_generate`` rows. The benchmark measures 50; two
#: are enough to show the post-condition ("two terminal slacks per selected
#: cable") holds per cable, and 50 would make every CI run longer.
SMOKE_K = 2


def _bench(script, arguments, tmp_path, timeout=TIMEOUT_S):
    """Run a harness script in its own process; returns ``(rc, output)``.

    ``TMPDIR`` and the working directory are pointed at ``tmp_path`` so a
    scenario that writes (``save_gpkg``, the dataset copies) cannot touch the
    repository, and ``QT_QPA_PLATFORM=offscreen`` because the stub iface shows a
    real window.
    """
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen",
                       TMPDIR=str(tmp_path), FIBERQ_LOG_FILE="false")
    done = subprocess.run([sys.executable, str(BENCH / script)] + arguments,
                          cwd=str(tmp_path), env=environment, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return done.returncode, done.stdout.decode("utf-8", "replace")


@pytest.mark.slow
def test_every_scenario_runs_once_on_the_xs_dataset(city_xs_dataset, tmp_path):
    """One cold call per registered row: ok, post-condition held, no errors.

    Marked slow for the sake of ``-m 'not slow'``, which is a developer's
    shortcut and not a CI setting: the suite runs plain ``pytest``, so this does
    run on both images. It is about 47 s of them (3.40 and 4.2 images), which is
    what one pass over 61 scenarios costs; ``--k 2`` is what keeps the slack
    rows short.
    """
    from bench_scenarios import REGISTRY

    out = tmp_path / "smoke.json"
    code, output = _bench("bench_smoke.py", [
        "--code", str(REPO_ROOT),
        "--data", os.path.dirname(city_xs_dataset["gpkg"]),
        "--out", str(out),
        "--scratch", str(tmp_path),
        "--k", str(SMOKE_K),
        "--expect-digest", city_xs_dataset["digest"],
    ], tmp_path)

    assert out.exists(), f"the harness wrote no result file:\n{output[-4000:]}"
    report = json.loads(out.read_text(encoding="utf-8"))
    rows = report["rows"]

    failed = [(row["scenario"], row.get("detail") or row.get("traceback"))
              for row in rows if row["status"] == "failed"]
    assert failed == [], f"{failed}\n\n{output[-2000:]}"
    skipped = [row["scenario"] for row in rows if row["status"] == "skipped"]
    assert skipped == [], (
        f"{skipped} found no layer to work on, but the XS dataset carries every "
        f"canonical layer -- the layer names or the aliases have drifted")

    noisy = [(row["scenario"], row["sanity"]["error_sample"])
             for row in rows if row["sanity"]["errors"]]
    assert noisy == [], (
        f"error records were logged while the scenario ran: {noisy}. A "
        f"swallowed failure makes the work look cheaper than it is, which is "
        f"what the sanity pass exists to stop.")
    assert sum(row["sanity"]["records"] for row in rows) > 0, (
        "the sanity pass counted no log record at all, anywhere. 'no errors' "
        "then means nothing: get_logger sets propagate = False on every module "
        "logger (fiberq/utils/logger.py), so a probe wired to a handler on the "
        "fiberq parent reports a confident zero for every row")

    assert sorted(row["scenario"] for row in rows) == sorted(REGISTRY), (
        "the smoke run did not cover every registered scenario")
    assert all(row["result_digest"] for row in rows)
    assert all(row["post_condition"] for row in rows), (
        "every scenario documents the post-condition it asserts")
    assert report["dataset"]["digest"] == city_xs_dataset["digest"]
    assert report["counts"]["errors"] == 0
    assert report["status"] == "ok"
    assert code == 0, output[-4000:]


def test_the_controls_are_the_four_rows_fairness_rule_10_names():
    """Fairness rule 10: ``save_gpkg``, ``bom_open``, ``branch_offset`` and ``plan_recalculation`` are the noise
    controls. ``run_validation`` and ``project_open`` were controls too, until FiberQ 1.8.0 changed what they run;
    they are measured rows since. Read from the scenarios' own decorators, so that no QGIS is needed."""
    import ast

    controls = []
    for node in ast.walk(ast.parse((BENCH / "bench_scenarios.py").read_text(encoding="utf-8"))):
        for decorator in getattr(node, "decorator_list", []):
            if not isinstance(decorator, ast.Call) or getattr(decorator.func, "id", None) != "scenario":
                continue
            flags = {keyword.arg: getattr(keyword.value, "value", None) for keyword in decorator.keywords}
            if flags.get("control") is True:
                controls.append(decorator.args[0].value)
    assert sorted(controls) == ["bom_open", "branch_offset", "plan_recalculation", "save_gpkg"]


#: A smoke run in which the hooked rows fail one after the other, each after it attached the commit-time hooks: the
#: placement's and the manhole click's setup find no route vertex (the SystemExit a factory raises on a dataset that
#: cannot support its row), the paste into another layer and the paste in an automatic group are refused while
#: their rows are built, and the slack click fails its post-condition after its call. The plain paste row before
#: them and the unhooked row after them run as usual. After each row the driver prints the row's status, the
#: receivers of the project's layersAdded, how many commits the dispatcher's slot saw during the row, and whether
#: the row recorded a failure of its after().
LEAK_DRIVER = '''\
import sys
sys.path.insert(0, {bench!r})
import bench_scenarios
import bench_smoke


def no_route_vertex():
    raise SystemExit("no route vertex to work from (raised by the test)")


bench_scenarios.a_route_vertex = no_route_vertex
_paste = bench_scenarios._paste


def paste_refused(source, target, count=bench_scenarios.PASTED):
    from qgis.core import Qgis, QgsProject
    project = QgsProject.instance()
    if hasattr(project, "transactionMode"):
        grouped = project.transactionMode() == Qgis.TransactionMode.AutomaticGroups
    else:
        grouped = project.autoTransaction()
    if target.id() != source.id() or grouped:
        raise SystemExit("this paste is refused (raised by the test)")
    return _paste(source, target, count)


bench_scenarios._paste = paste_refused
_slack_click = bench_scenarios.sc_slack_click


def fails_after_its_call(ctx):
    run = _slack_click(ctx)

    def failing():
        run()
        raise AssertionError("the post-condition failed (raised by the test)")
    return failing


bench_scenarios.sc_slack_click = fails_after_its_call
_run_row = bench_smoke.run_row
commits = []


def run_row(session, spec, keep):
    from qgis.core import QgsProject
    from fiberq.core.commit_dispatch import CommitDispatch
    if not commits:
        slot = CommitDispatch._before_commit

        def counted(self, *args, **kwargs):
            commits.append(1)
            return slot(self, *args, **kwargs)
        CommitDispatch._before_commit = counted
        commits.append(0)
    before = len(commits)
    row = _run_row(session, spec, keep)
    project = QgsProject.instance()
    print("ROW", spec.name, row["status"], project.receivers(project.layersAdded), len(commits) - before,
          "after_traceback" in row, flush=True)
    return row


bench_smoke.run_row = run_row
bench_smoke.main(sys.argv[1:])
'''


@pytest.mark.slow
def test_a_hooked_row_that_fails_takes_its_hooks_off_the_project(city_xs_dataset, tmp_path):
    """The one-process smoke run reports by name a hooked row that cannot be built, or that fails after its call,
    and the hooks that row attached are gone before the next row: the unhooked row after them runs no hook, and
    every row's after() runs once. Left attached, the hooks ran in every later row of the process, through the
    project's layersAdded."""
    driver = tmp_path / "leak_driver.py"
    driver.write_text(LEAK_DRIVER.format(bench=str(BENCH)), encoding="utf-8")
    rows = ["hooked_place_commit", "hooked_paste_commit", "hooked_paste_commit_cross_layer",
            "hooked_paste_commit_auto_keep", "hooked_manhole_click", "hooked_slack_click", "branch_offset"]
    arguments = ["--code", str(REPO_ROOT), "--data", os.path.dirname(city_xs_dataset["gpkg"]),
                 "--out", str(tmp_path / "smoke.json"), "--scratch", str(tmp_path), "--k", str(SMOKE_K),
                 "--expect-digest", city_xs_dataset["digest"]]
    for name in rows:
        arguments += ["--scenario", name]
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", TMPDIR=str(tmp_path), FIBERQ_LOG_FILE="false")
    done = subprocess.run([sys.executable, str(driver)] + arguments, cwd=str(tmp_path), env=environment,
                          timeout=TIMEOUT_S, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = done.stdout.decode("utf-8", "replace")
    seen = [line.split()[1:] for line in output.splitlines() if line.startswith("ROW ")]
    assert [row[0] for row in seen] == rows, "not every row was reported:\n" + output[-4000:]
    assert [row[1] for row in seen] == ["failed", "ok", "failed", "failed", "failed", "failed", "ok"], output[-4000:]
    assert len({row[2] for row in seen}) == 1, "a failed row left its hooks on the project's layersAdded: %s\n%s" % (
        seen, output[-4000:])
    assert seen[-1][3] == "0", "the unhooked row after the failed ones ran a commit-time hook\n" + output[-4000:]
    assert all(row[4] == "False" for row in seen), "a row's after() failed, or ran twice\n" + output[-4000:]


def test_the_harness_refuses_a_dataset_whose_digest_does_not_match(city_xs_dataset,
                                                                   tmp_path):
    """A mismatched dataset is not a slower or faster run. It is not a run."""
    out = tmp_path / "mismatch.json"
    code, output = _bench("bench_worker.py", [
        "--code", str(REPO_ROOT),
        "--data", os.path.dirname(city_xs_dataset["gpkg"]),
        "--scenario", "route_correction",
        "--size", "XS",
        "--out", str(out),
        "--scratch", str(tmp_path),
        "--expect-digest", "deadbeef",
    ], tmp_path, timeout=300)

    assert code == 1, output[-4000:]
    assert out.exists(), f"no result file:\n{output[-4000:]}"
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["status"] == "digest-mismatch"
    assert city_xs_dataset["digest"] in payload["detail"]
    assert "deadbeef" in payload["detail"]
    for key in ("timing", "result", "result_digest", "sanity"):
        assert key not in payload, f"it measured {key} anyway"


def test_an_incomplete_dataset_directory_is_refused(tmp_path):
    """The three shapes of half-generated dataset, each named in the message.

    Cheap: ``bench_common`` is the half of the harness that needs no QGIS.
    """
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit) as caught:
        common.read_manifest(str(empty))
    assert "manifest.json" in str(caught.value)

    with pytest.raises(SystemExit) as caught:
        common.read_manifest(str(tmp_path / "not-there"))
    assert "no dataset directory" in str(caught.value)

    two = tmp_path / "two"
    two.mkdir()
    (two / "manifest.json").write_text('{"digest": "x"}', encoding="utf-8")
    for name in ("city_XS.gpkg", "city_S.gpkg", "city_XS.qgz"):
        (two / name).write_text("", encoding="utf-8")
    with pytest.raises(SystemExit) as caught:
        common.read_manifest(str(two))
    assert "2 .gpkg files" in str(caught.value)


# --- the gates that decide whether a timing may be published ---------------
#: A driver that patches one thing in the harness and then runs the worker
#: normally. Written into the test's own ``tmp_path``, never into
#: ``tools/bench``: a production hook that exists so a test can inject a
#: failure is itself a way for a real run to be tampered with.
DRIVER = '''\
import sys
sys.path.insert(0, {bench!r})
import bench_scenarios
import bench_support
import bench_worker
{patch}
bench_worker.main(sys.argv[1:])
'''

#: Log an ERROR record, in the fiberq namespace, from inside the measured call.
#: This is the shape of the thing the sanity pass exists for: on v1.5.0 a
#: failure on one of ~786 debug-only paths leaves the operation half done and
#: the row looking cheaper than it is.
INJECT_ERROR = '''
_original = bench_support.import_fiberq


def _noisy(code_dir):
    info = _original(code_dir)
    import logging
    from fiberq.main_plugin import FiberQPlugin
    inner = FiberQPlugin.check_consistency

    def wrapper(self, *a, **k):
        logging.getLogger("fiberq.injected").error("injected: a swallowed failure")
        return inner(self, *a, **k)
    FiberQPlugin.check_consistency = wrapper
    return info


bench_support.import_fiberq = _noisy
'''

#: Claim a mutating row does not mutate, which is how the fresh-copy rule gets
#: broken by accident -- `mutating` is a hand-written flag on each scenario.
UNMARK_MUTATING = '''
bench_scenarios.REGISTRY["slack_generate"].mutating = False
'''

#: Count the timed calls of a row and the runs of its after(), and print both
#: on the way out: bom_open opens a dialog per call and closes it in after().
COUNT_AFTER = '''
counts = {"timed": 0, "after": 0}
_timed = bench_worker.timed


def timed(run):
    counts["timed"] += 1
    return _timed(run)


bench_worker.timed = timed
_factory = bench_scenarios.REGISTRY["bom_open"].factory


def counted(ctx):
    run, after = _factory(ctx)

    def counted_after():
        counts["after"] += 1
        return after()
    return run, counted_after


bench_scenarios.REGISTRY["bom_open"].factory = counted
_exit = bench_worker.common.flush_and_exit


def flush_and_exit(code=0):
    print("CALLS %d %d" % (counts["timed"], counts["after"]), flush=True)
    return _exit(code)


bench_worker.common.flush_and_exit = flush_and_exit
'''


def _driver(tmp_path, patch, name="driver.py"):
    path = tmp_path / name
    path.write_text(DRIVER.format(bench=str(BENCH), patch=patch), encoding="utf-8")
    return path


def _row(tmp_path, driver, arguments, timeout=TIMEOUT_S):
    """Run ``bench_worker`` through a driver; returns ``(rc, payload, output)``."""
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen",
                       TMPDIR=str(tmp_path), FIBERQ_LOG_FILE="false")
    done = subprocess.run([sys.executable, str(driver)] + arguments,
                          cwd=str(tmp_path), env=environment, timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = done.stdout.decode("utf-8", "replace")
    out = tmp_path / "row.json"
    payload = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
    return done.returncode, payload, output


def _arguments(city_xs_dataset, tmp_path, scenario, *extra):
    return ["--code", str(REPO_ROOT),
            "--data", os.path.dirname(city_xs_dataset["gpkg"]),
            "--scenario", scenario, "--size", "XS",
            "--out", str(tmp_path / "row.json"),
            "--scratch", str(tmp_path)] + list(extra)


@pytest.mark.slow
def test_a_row_that_logged_an_error_record_is_not_a_measurement(city_xs_dataset,
                                                                tmp_path):
    """Fairness rule 7 says ``errors`` is the number to gate on. So gate on it.

    Before this gate the count was only *reported*: an injected ERROR record
    during the measured call came back ``status: ok`` with a published median
    (measured on XS: median 0.1228 s, ``errors: 1``), and the orchestrator's
    exit code stayed 0 because it only looks at ``status``.
    """
    driver = _driver(tmp_path, INJECT_ERROR)
    code, payload, output = _row(tmp_path, driver,
                                 _arguments(city_xs_dataset, tmp_path,
                                            "route_correction"))
    assert payload is not None, output[-3000:]
    assert payload["status"] == "errors-logged", output[-3000:]
    assert payload["sanity"]["errors"] == 1
    assert "injected" in payload["detail"]
    assert "median_s" not in payload["timing"], "it published a median anyway"
    assert code == 1

    # And the escape hatch, so the gate can be worked around deliberately and
    # never by accident.
    code, payload, output = _row(tmp_path, driver,
                                 _arguments(city_xs_dataset, tmp_path,
                                            "route_correction",
                                            "--allow-error-records"))
    assert payload["status"] == "ok", output[-3000:]
    assert payload["sanity"]["errors"] == 1
    assert payload["timing"]["median_s"] > 0
    assert code == 0


@pytest.mark.slow
def test_a_mutating_row_that_claims_it_is_not_fails_instead_of_being_measured(
        city_xs_dataset, tmp_path):
    """The fresh-copy rule rests on a hand-written flag, so it is checked.

    With ``slack_generate`` marked ``mutating=False`` the repetitions ran on
    top of each other: the slack layer climbed 156 -> 236 features over seven
    calls, each doing more work than the last. The post-condition ("+2 per
    selected cable") still held and the result digest was *identical* to the
    correctly reset run, so nothing in the harness noticed until the pre-call
    state fingerprint existed.
    """
    driver = _driver(tmp_path, UNMARK_MUTATING)
    code, payload, output = _row(tmp_path, driver,
                                 _arguments(city_xs_dataset, tmp_path,
                                            "slack_generate", "--k", "2"))
    assert payload is not None, output[-3000:]
    assert payload["status"] == "unstable-state", output[-3000:]
    assert "Optical slack" in payload["detail"], payload["detail"]
    assert "median_s" not in payload["timing"]
    assert code == 1


@pytest.mark.slow
def test_the_same_row_left_as_registered_is_measured_normally(city_xs_dataset,
                                                              tmp_path):
    """The partner of the test above: the check must not fire on a sound row.

    Without this, ``unstable-state`` could be failing every repetition of
    every row and the suite would still be green.
    """
    code, payload, output = _row(
        tmp_path, BENCH / "bench_worker.py",
        _arguments(city_xs_dataset, tmp_path, "slack_generate", "--k", "2"))
    assert payload is not None, output[-3000:]
    assert payload["status"] == "ok", (payload.get("detail"), output[-3000:])
    assert payload["timing"]["prepares"] == payload["timing"]["n"] + 2, (
        "one dataset copy for the cold call, one for the warm-up and one per "
        "repetition")
    assert payload["state"]["layers"] == len(city_xs_dataset["counts"])
    assert code == 0


@pytest.mark.slow
def test_a_row_s_after_runs_after_each_timed_call(city_xs_dataset, tmp_path):
    """A row that does not mutate is built once and called many times: cold, once to warm up, then once per
    repetition. Its ``after()`` closes what each call opened, outside the timed region, so it runs after every
    timed call; ``bench_smoke.py``'s once per row is that script's own rule. It ran after the cold call alone, and
    the dialogs of the other calls stayed open."""
    driver = _driver(tmp_path, COUNT_AFTER)
    code, payload, output = _row(tmp_path, driver,
                                 _arguments(city_xs_dataset, tmp_path, "bom_open"))
    assert payload is not None and payload["status"] == "ok", output[-3000:]
    calls = [line.split()[1:] for line in output.splitlines() if line.startswith("CALLS ")]
    assert calls, output[-3000:]
    timed, after = (int(count) for count in calls[-1])
    assert timed == payload["timing"]["n"] + 2, (
        "premise: the cold call, the warm-up and each repetition are timed\n" + output[-3000:])
    assert after == timed, "the row's after() ran %d time(s) for %d timed call(s)" % (after, timed)
    assert code == 0


@pytest.mark.slow
def test_a_tree_measured_under_the_wrong_name_is_refused(city_xs_dataset, tmp_path):
    """``--label`` is free text; the tree's own ``metadata.txt`` is not.

    The sha256 in the result file proves *which* tree was measured, but only to
    somebody who already knows which one was meant. A run labelled ``v1.5.0``
    against a 1.6.0 tree used to produce a median quite happily.
    """
    code, payload, output = _row(
        tmp_path, BENCH / "bench_worker.py",
        _arguments(city_xs_dataset, tmp_path, "route_correction",
                   "--label", "v9.9.9"))
    assert payload is not None, output[-3000:]
    assert payload["status"] == "label-mismatch", output[-3000:]
    assert "metadata.txt" in payload["detail"]
    assert "timing" not in payload
    assert code == 1


@pytest.mark.slow
def test_a_code_tree_whose_digest_does_not_match_is_refused(city_xs_dataset,
                                                            tmp_path):
    """The code half of fairness rule 2, so an A/B/A session can pin both sides."""
    code, payload, output = _row(
        tmp_path, BENCH / "bench_worker.py",
        _arguments(city_xs_dataset, tmp_path, "route_correction",
                   "--expect-code-sha256", "deadbeef"))
    assert payload is not None, output[-3000:]
    assert payload["status"] == "code-digest-mismatch", output[-3000:]
    assert "deadbeef" in payload["detail"]
    assert payload["code"]["sha256"] in payload["detail"]
    assert "timing" not in payload
    assert code == 1


def test_the_harness_refuses_to_run_with_assertions_disabled(tmp_path):
    """Every post-condition in ``bench_scenarios`` is an ``assert``.

    Under ``-O`` they all vanish. Measured before the refusal existed: a
    ``generate_terminal_slack_for_selected`` patched to a no-op came back
    ``status: ok``, median 0.0012 s against the real 0.4438 s, ``errors: 0`` --
    a 383x speed-up out of nothing. Cheap test: ``--list`` touches no dataset.
    """
    environment = dict(os.environ, PYTHONOPTIMIZE="1", QT_QPA_PLATFORM="offscreen")
    for script in ("bench.py", "bench_worker.py", "bench_smoke.py"):
        done = subprocess.run([sys.executable, str(BENCH / script), "--list"],
                              cwd=str(tmp_path), env=environment, timeout=300,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = done.stdout.decode("utf-8", "replace")
        assert done.returncode != 0, f"{script} ran under -O:\n{output}"
        assert "assertions disabled" in output, f"{script}:\n{output}"


def test_the_state_fingerprint_notices_one_added_feature(qgis_app, city_xs_dataset,
                                                         tmp_path):
    """In-process, so the subprocess tests above are not the only evidence.

    On a copy: the fixture is session-scoped and two other tests read the same
    GeoPackage, so committing a feature into it would be this test rewriting
    the dataset whose digest the suite pins.
    """
    import shutil

    from qgis.core import QgsFeature, QgsProject

    import bench_support as support

    for key in ("gpkg", "qgz"):
        shutil.copy(city_xs_dataset[key], tmp_path)
    project = QgsProject.instance()
    project.clear()
    assert project.read(str(tmp_path / os.path.basename(city_xs_dataset["qgz"])))
    try:
        before = support.state_fingerprint()
        # Keyed by the *project* layer name, which is not always the canonical
        # schema name the manifest counts by ("Optical slacks" on the map,
        # "Optical slack" in the schema), so the lengths are what match.
        assert len(before) == len(city_xs_dataset["counts"]) > 0
        assert support.state_difference(before, before) == {}

        layer = [lyr for lyr in project.mapLayers().values()
                 if lyr.name() == "Poles"][0]
        assert layer.startEditing()
        assert layer.addFeature(QgsFeature(layer.fields()))
        assert layer.commitChanges(), layer.commitErrors()

        difference = support.state_difference(before, support.state_fingerprint())
        assert list(difference) == ["Poles"]
        assert difference["Poles"] == [before["Poles"], before["Poles"] + 1]
    finally:
        project.clear()


#: Two QgisLogProbes in a child of their own, so neither stays connected to the
#: suite's message log: one that hears a line logged after it, and one whose
#: hook-time line never goes out -- its bench_support.QgsMessageLog is a stub
#: while it is made -- followed by a line it must not hear.
LOG_PROBE_CHILD = '''
import json
import os
import sys
import types

sys.path.insert(0, {bench!r})

from qgis.core import QgsApplication

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], False)
APP.initQgis()

from qgis.core import Qgis, QgsMessageLog

import bench_support as support

heard = support.QgisLogProbe()
QgsMessageLog.logMessage("a C++ complaint", "Bench test", Qgis.MessageLevel.Warning)
heard_report = heard.report()

support.QgsMessageLog = types.SimpleNamespace(logMessage=lambda *args, **kwargs: None)
deaf = support.QgisLogProbe()
support.QgsMessageLog = QgsMessageLog
QgsMessageLog.logMessage("a line after it", "Bench test", Qgis.MessageLevel.Warning)

print("RESULT " + json.dumps({{
    "heard": heard_report, "deaf": deaf.report(),
    "with_format": hasattr(QgsApplication.messageLog(), "messageReceivedWithFormat")}}), flush=True)
sys.stdout.flush()
os._exit(0)
'''


@pytest.fixture(scope="module")
def log_probes(tmp_path_factory):
    folder = tmp_path_factory.mktemp("log_probe")
    script = folder / "log_probe.py"
    script.write_text(LOG_PROBE_CHILD.format(bench=str(BENCH)), encoding="utf-8")
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", TMPDIR=str(folder))
    done = subprocess.run([sys.executable, str(script)], cwd=str(folder), env=environment,
                          timeout=120, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = done.stdout.decode("utf-8", "replace")
    lines = [ln for ln in output.splitlines() if ln.startswith("RESULT ")]
    assert done.returncode == 0 and lines, f"returncode {done.returncode}\n{output}"
    return json.loads(lines[-1][len("RESULT "):])


def test_the_qgis_log_probe_counts_what_qgis_logs(log_probes):
    """QGIS 4.0 and 4.2 log on messageReceivedWithFormat. The probe listened on
    the three-argument messageReceived alone, which they no longer emit, and
    reported hooked with nothing counted: every QGIS 4 run looked clean."""
    heard = log_probes["heard"]
    assert heard["hooked"] is True, heard
    assert heard["counts"] == {"Bench test/1": 1}, heard
    assert heard["samples"] == ["Bench test: a C++ complaint"], heard


def test_the_qgis_log_probe_says_which_signal_it_heard_on(log_probes):
    expected = "messageReceivedWithFormat" if log_probes["with_format"] else "messageReceived"
    assert log_probes["heard"].get("signal") == expected, log_probes["heard"]


def test_a_qgis_log_probe_that_hears_nothing_is_not_hooked(log_probes):
    """Empty counts mean a clean run only from a probe that could hear a line."""
    deaf = log_probes["deaf"]
    assert deaf["hooked"] is False, deaf
    assert deaf["counts"] == {}, f"it listens although it is not hooked: {deaf}"


class _Signal:
    """Stands in for a Qt signal: what is connected, and a way to fire it."""

    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def disconnect(self, slot):
        self.slots.remove(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _WithoutTheThreeArgumentOverload:
    """``messageReceived`` on a QGIS that keeps only ``messageReceived(bool)``."""

    def __getitem__(self, signature):
        raise KeyError("there is no matching overloaded signal")


def test_a_qgis_without_the_three_argument_messagereceived_still_hooks(qgis_app, monkeypatch):
    """The overload is looked up defensively, and messageReceivedWithFormat is
    preferred: a QGIS that drops the old signature costs nothing."""
    import types

    from qgis.core import Qgis

    import bench_support as support

    with_format = _Signal()
    log = types.SimpleNamespace(messageReceived=_WithoutTheThreeArgumentOverload(),
                                messageReceivedWithFormat=with_format)
    monkeypatch.setattr(support.QgsApplication, "messageLog", staticmethod(lambda: log))
    monkeypatch.setattr(support, "QgsMessageLog", types.SimpleNamespace(
        logMessage=lambda message, tag, level: with_format.emit(message, tag, level, 0)),
        raising=False)

    probe = support.QgisLogProbe()
    with_format.emit("a C++ complaint", "Bench test", Qgis.MessageLevel.Warning, 0)

    report = probe.report()
    assert report["hooked"] is True, report
    assert report.get("signal") == "messageReceivedWithFormat", report
    assert report["counts"] == {"Bench test/1": 1}, report


def test_the_redactor_drops_a_hostname_that_starts_with_the_username(monkeypatch,
                                                                     tmp_path):
    """Longest token first, or the username eats the start of the hostname.

    Measured on the author's machine, whose hostname is
    ``<user>-Precision-7510``: replacing the username first left
    ``<redacted>-Precision-7510`` in a file about to be published, and the
    "prove nothing is left" check then passed, because no whole token remained.
    """
    import getpass
    import socket

    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setattr(socket, "gethostname", lambda: "alice-Precision-7510")
    monkeypatch.setenv("HOME", "/home/alice")

    redactor = common.Redactor({"out": str(tmp_path)})
    scrubbed = redactor.scrub_text("alice ran this on alice-Precision-7510")
    assert "Precision" not in scrubbed, scrubbed
    assert redactor.leaks(scrubbed) == []


def test_the_redactor_drops_a_whole_home_directory(monkeypatch, tmp_path):
    """The home *pattern* has to be applied before the username token.

    Otherwise ``/home/alice/Documents/big.gpkg`` becomes
    ``/home/<redacted>/Documents/big.gpkg`` -- which the pattern can no longer
    match, so half a user path reaches the published file.
    """
    import getpass
    import socket

    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setattr(socket, "gethostname", lambda: "box")
    monkeypatch.setenv("HOME", "/home/alice")

    redactor = common.Redactor({"out": str(tmp_path)})
    scrubbed = redactor.scrub_text("could not open /home/alice/Documents/big.gpkg")
    assert scrubbed == "could not open <redacted>/Documents/big.gpkg", scrubbed
    assert redactor.leaks(scrubbed) == []


def test_write_json_refuses_a_payload_it_cannot_clean(monkeypatch, tmp_path):
    """The last line of defence: redact, prove, then write.

    Blanking a leaking field and recording its name is the first response; this
    checks the second, for a field the blanking cannot reach.
    """
    import getpass
    import socket

    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setattr(socket, "gethostname", lambda: "box")
    monkeypatch.setenv("HOME", "/home/alice")

    redactor = common.Redactor({"out": str(tmp_path)})
    target = tmp_path / "leaky.json"
    common.write_json(str(target), {"detail": "/home/alice/x"}, redactor)
    assert "alice" not in target.read_text(encoding="utf-8")

    with pytest.raises(SystemExit) as caught:
        common.write_text(str(tmp_path / "leaky.txt"), "ran as alice",
                          _BrokenRedactor({"out": str(tmp_path)}))
    assert "refusing to write" in str(caught.value)


class _BrokenRedactor(common.Redactor):
    """A redactor that forgets to redact, to prove the proof step works."""

    def scrub_text(self, value):
        return value


def test_a_second_run_on_the_same_machine_is_refused(tmp_path):
    """Two benchmark runs at once measure each other, so the lock refuses.

    This is a regression test for a real incident, not a hypothetical: a second
    sequence (size L) was launched while the first (sizes S and M) was still
    going, both pinned to the same five cores. Every row of the first sequence
    then timed a machine running two QGIS processes. The numbers looked
    plausible and nothing objected -- the only hint was the performance governor
    coming out slower than powersave. Contention is a property of the machine,
    so no amount of per-process checking can see it.
    """
    lock = tmp_path / "bench.lock"
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, %r); import bench_common; "
         "bench_common.acquire_lock(%r); print('held', flush=True); "
         "sys.stdin.readline()" % (str(BENCH), str(lock))],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert holder.stdout.readline().strip() == b"held"
        second = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, %r); import bench_common; "
             "bench_common.acquire_lock(%r)" % (str(BENCH), str(lock))],
            timeout=60, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert second.returncode != 0
        assert b"another benchmark run holds" in second.stdout
    finally:
        holder.stdin.close()
        holder.wait(timeout=60)

    # ... and the lock is released with the process, so the next run may start.
    after = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, %r); import bench_common; "
         "bench_common.acquire_lock(%r); print('ok')" % (str(BENCH), str(lock))],
        timeout=60, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert after.returncode == 0, after.stdout
    assert b"ok" in after.stdout


def test_a_busy_machine_is_refused(city_xs_dataset, tmp_path):
    """``--max-load`` stops a run that would measure someone else's work."""
    if common.load_average() is None:
        pytest.skip("no load average on this platform")
    code, output = _bench("bench.py", [
        "--code", str(REPO_ROOT), "--data", "XS=" + str(pathlib.Path(
            city_xs_dataset["manifest"]).parent),
        "--out", str(tmp_path / "out"), "--scratch", str(tmp_path),
        "--scenario", "record_add", "--max-load", "0.0001",
    ], tmp_path)
    assert code != 0
    assert "the machine is busy" in output


def test_the_budget_survives_a_swallowing_handler(tmp_path):
    """The did-not-finish timer must beat `except Exception: logger.debug(...)`.

    Found during the size-L baseline: SIGALRM fired at 1800 s inside the
    latent-elements dialog, whose per-row loop catches Exception and logs at
    debug, so the timeout was swallowed and the row ran on. 817 handlers in the
    package are shaped like that, which is what WP4.2 is funded to change -- so
    anything the harness raises inside measured code has to be invisible to
    them. BudgetExceeded derives from BaseException for exactly this test.
    """
    assert not issubclass(common.BudgetExceeded, Exception), (
        "BudgetExceeded must not be catchable by `except Exception` -- see the "
        "class docstring")

    swallowed = []

    def plugin_shaped_loop():
        """A loop written the way fiberq writes them."""
        for _ in range(10_000_000):
            try:
                _ = sum(i * i for i in range(50))
            except Exception as exc:               # noqa: BLE001 - the point
                swallowed.append(exc)

    disarm = common.budget(0.25)
    try:
        with pytest.raises(common.BudgetExceeded):
            plugin_shaped_loop()
    finally:
        disarm()
    assert not swallowed, "the handler caught the budget signal"
