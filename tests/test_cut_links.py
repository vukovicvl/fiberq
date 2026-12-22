"""What names a cut cable follows its parts once the cut is saved.

Cut infrastructure cuts a cable in two inside the cable layer's edit session: the part that is not shorter keeps
the feature and its FiberQ ID, the other part is a new feature with an ID of its own. Until the cut is saved, what
names the cable keeps naming the part that kept it, since QGIS's Undo or a discard can still take the cut back. The
save moved nothing: a slack loop or fibre break lying along the new part still named the other part, so Validate
found it far from its cable (B3) and both parts' slack totals off their loops (D4); a relation listed one part of
its cable, and the pass-through elements along the new part stayed in the other part's record. Now, once the cable
layer's save went through, each loop and break goes to the part it lies nearest to, a break on a part that no
longer starts where the cable did is measured again from that part's start, in the CRS the cut was made in, each
new part joins the relations next to the part it was cut from, the pass-through elements along it move to a record
of its own, from the record set aside for the cable too when it came back since it was gone, and each part's slack
total is its own loops, a hand-typed remainder staying on the part that kept the feature at each cut, of the cable
or of a new part cut again.

The first part drives the tool on GeoPackage layers of QgsProject.instance(), which the tool reads, with the
commit-time hooks attached as initGui attaches them and the plugin's queue of cut cables made as the plugin makes
it; the event loop turns after each save, as it does in QGIS. The second part runs in a child process with the
plugin started as QGIS starts it, in each edit mode: ordinary edit buffers, automatic transaction groups
(``autoTransaction`` on QGIS 3.22) and buffered transaction groups (QGIS 3.26+), with another plugin running an
event loop inside the save, with a save that keeps editing, and at the plugin's unload. The third part, in a child
process too, checks the cut's count of the other cables holding the cable's FiberQ ID against what the saves leave
them, with ordinary edit buffers and in an automatic transaction group: an unsaved copy in another GeoPackage,
beside the Preview Map's same-named copy of the cables or not, and cables stored with Save Layer Edits.
"""
import contextlib
import json
import logging
import os
import sqlite3
import time

import pytest
from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature, QgsGeometry,
                       QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer, QgsVectorLayerUtils, QgsWkbTypes)
from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtWidgets import QMessageBox

from support.child import run_driver

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Niš latitude in EPSG:3857: C-1's 400 map units are 291.34 m on the ground.
X, Y = 2437000.0, 5365000.0
SCOPE = "StuboviPlugin"
RELATIONS = "Relacije/relations_v1"
LATENT = "LatentElements/latent_v1"

CABLE_FIELDS = ("field=naziv:string&field=od:string&field=do:string&field=duzina_m:double&field=slack_m:double"
                "&field=total_len_m:double&field=fiberq_uuid:string")
SLACK_FIELDS = ("field=tip:string&field=duzina_m:double&field=lokacija:string&field=strana:string"
                "&field=cable_layer_id:string&field=cable_fid:integer&field=fiberq_uuid:string"
                "&field=cable_uuid:string")
BREAK_FIELDS = ("field=naziv:string&field=cable_layer_id:string&field=cable_fid:integer&field=cable_uuid:string"
                "&field=distance_m:double&field=fiberq_uuid:string")
POLE_FIELDS = "field=naziv:string&field=fiberq_uuid:string"

#: C-1's slack loops: (map units from its start, metres), each 2 map units off the cable. The cut at ``CUT`` leaves
#: the first two along the new part, the first 160 map units, and the other two along the part that keeps C-1.
LOOPS = ((0.0, 20.0), (100.0, 5.0), (250.0, 30.0), (400.0, 10.0))
#: C-1's fibre breaks and its poles, the pass-through elements of its record: map units from its start.
BREAKS = (50.0, 300.0)
POLES = (50.0, 300.0)
CUT = 160.0


@pytest.fixture(autouse=True)
def empty_registry(monkeypatch):
    """Every test starts with an empty trust registry, as tests/test_infrastructure_cut.py's do."""
    from collections import OrderedDict

    from fiberq.utils import uuid_utils
    monkeypatch.setattr(uuid_utils, "_trusted", OrderedDict(), raising=False)
    monkeypatch.setattr(uuid_utils, "_sourced", set(), raising=False)
    monkeypatch.setattr(uuid_utils, "_bound", {}, raising=False)


@pytest.fixture(autouse=True)
def canvas_not_rendering(qgis_canvas):
    """pytest-qgis's canvas draws the layers of QgsProject.instance() in a worker thread; a draw of a GeoPackage
    a test has just written can leave the test's own connection unable to read it (tests/test_cable_links.py)."""
    qgis_canvas.setRenderFlag(False)
    yield
    qgis_canvas.setRenderFlag(True)


@pytest.fixture(autouse=True)
def quiet_dialogs(monkeypatch):
    """Generate terminal slacks ends with a modal, which would wait for a click."""
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))


@pytest.fixture
def instance(qgis_app):
    """QgsProject.instance(), which the tool reads, emptied around the test, in EPSG:3857 on a real ellipsoid."""
    from fiberq.utils.measure import clear_cache
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    project.setEllipsoid("EPSG:7030")
    clear_cache()
    yield project
    project.clear()
    clear_cache()


def _plugin():
    """The plugin as FiberQ's commands use it, without initGui: its slack manager, its Undo, and the canvas in the
    project's CRS. Its queue of cut cables is made on first use, as the plugin makes it."""
    from fiberq.core.slack_manager import SlackManager
    from fiberq.core.undo_manager import FiberQUndoManager
    from fiberq.main_plugin import FiberQPlugin
    from support.fake_iface import FakeIface

    iface = FakeIface()
    iface.mapCanvas().setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    plugin = FiberQPlugin.__new__(FiberQPlugin)
    plugin.iface = iface
    plugin.slack_manager = SlackManager(iface)
    plugin.undo_manager = FiberQUndoManager(iface)
    plugin.slack_manager.undo_manager = plugin.undo_manager
    return plugin


@pytest.fixture
def hooked(instance):
    """The commit-time hooks initGui installs, in its order, and the plugin, which keeps its FiberQ ID sweep and
    dispatcher as initGui keeps them; at the end the plugin's queue of cut cables is detached first, as its unload
    does."""
    from fiberq.core.commit_dispatch import CommitDispatch
    from fiberq.core.identity_sync import IdentitySync
    from fiberq.core.length_sync import LengthSync
    from fiberq.core.link_sync import LinkSync

    plugin = _plugin()
    plugin._link_sync = LinkSync(instance, slack_manager=lambda: plugin.slack_manager)
    hooks = [IdentitySync(instance), plugin._link_sync, LengthSync(instance)]
    for hook in hooks:
        hook.attach()
    dispatch = CommitDispatch(instance, hooks)
    dispatch.attach()
    plugin._identity_sync, plugin._commit_dispatch = hooks[0], dispatch
    yield plugin
    pending = getattr(plugin, "_pending_cuts", None)
    if pending is not None:
        pending.detach()
    dispatch.detach()
    for hook in reversed(hooks):
        hook.detach()


def _feature(layer, geometry, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in attrs.items():
        feature.setAttribute(name, value)
    return feature


def _table(path, table, geometry, fields, rows):
    """Write one table of the GeoPackage at ``path`` as QGIS writes one: ``rows`` = [(geometry, attributes)]."""
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), table, "memory")
    if rows:
        assert mem.dataProvider().addFeatures([_feature(mem, geom, **attrs) for geom, attrs in rows])[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = table
    if os.path.exists(path):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    written = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written


def _open(project, path, table, name):
    layer = QgsVectorLayer("%s|layername=%s" % (path, table), name, "ogr")
    assert layer.isValid(), name
    project.addMapLayer(layer)
    return layer


def _line(*xs, y=0.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(X + x, Y + y) for x in xs])


def _point(x, y=0.0):
    return QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + y))


def _metres(geometry, project):
    """Ground metres of a line in EPSG:3857, as FiberQ measures a cable."""
    from fiberq.utils.measure import ground_length
    return ground_length(geometry, crs=QgsCoordinateReferenceSystem("EPSG:3857"), project=project)


def _settle(seconds=0.5):
    """Let the event loop turn, as it does in QGIS once a save returns."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


class Network:
    """C-1, a 400 map unit cable with a bend at 200, and C-2 far from it, in one GeoPackage of
    QgsProject.instance(); C-1's slack loops, fibre breaks and poles; the relation R-1, C-2 then C-1, numbered as
    an import numbers it; and C-1's pass-through record, its two poles. ``stored`` is C-1's slack total, its loops'
    65 m and any metres typed beyond them."""

    def __init__(self, project, path, stored=65.0, slack=True, loops=LOOPS):
        self.project, self.path = project, path
        c1, c2 = _line(0.0, 200.0, 400.0), _line(0.0, 300.0, y=500.0)
        m1, m2 = _metres(c1, project), _metres(c2, project)
        _table(path, "Underground_cables", "LineString", CABLE_FIELDS, [
            (c1, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": m1, "slack_m": stored,
                  "total_len_m": m1 + stored, "fiberq_uuid": "u-c1"}),
            (c2, {"naziv": "C-2", "od": "P-3", "do": "P-4", "duzina_m": m2, "slack_m": 0.0, "total_len_m": m2,
                  "fiberq_uuid": "u-c2"})])
        self.cables = _open(project, path, "Underground_cables", "Underground cables")
        link = {"cable_layer_id": self.cables.id(), "cable_fid": 1, "cable_uuid": "u-c1"}
        self.slack = None
        if slack:
            _table(path, "Optical_slack", "Point", SLACK_FIELDS, [
                (_point(x, 2.0), dict(link, tip="Terminal", duzina_m=metres, lokacija="Objekat", strana="od",
                                      fiberq_uuid="s-%d" % x)) for x, metres in loops])
            self.slack = _open(project, path, "Optical_slack", "Optical slack")
        _table(path, "Fiber_break", "Point", BREAK_FIELDS, [
            (_point(x, 1.0), dict(link, naziv="Fiber break", distance_m=_metres(_line(0.0, x), project),
                                  fiberq_uuid="b-%d" % x)) for x in BREAKS])
        self.breaks = _open(project, path, "Fiber_break", "Fiber break")
        _table(path, "Poles", "Point", POLE_FIELDS,
               [(_point(x), {"naziv": "P-%d" % i, "fiberq_uuid": "p-%d" % x}) for i, x in enumerate(POLES, 1)])
        self.poles = _open(project, path, "Poles", "Poles")
        project.writeEntry(SCOPE, RELATIONS, json.dumps({"relations": [{"name": "R-1", "cables": [
            {"layer_id": self.cables.id(), "fid": 2, "member_uuid": "u-c2", "order_index": 1},
            {"layer_id": self.cables.id(), "fid": 1, "member_uuid": "u-c1", "order_index": 2}]}]}))
        project.writeEntry(SCOPE, LATENT, json.dumps({"cables": {"%s:1" % self.cables.id(): {
            "cable_uuid": "u-c1", "elements": [
                {"layer_id": self.poles.id(), "fid": i, "element_uuid": "p-%d" % x, "latent": True}
                for i, x in enumerate(POLES, 1)]}}}))

    def on_disk(self, table, columns):
        """``{fiberq_uuid: (columns...)}`` of ``table`` as saved."""
        with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % self.path, uri=True)) as db:
            return {row[0]: tuple(row[1:]) for row in db.execute(
                'SELECT fiberq_uuid, %s FROM "%s"' % (", ".join('"%s"' % c for c in columns), table))}

    def parts(self):
        """``{FiberQ ID: (fid, slack_m, total_len_m)}`` of the cables as saved."""
        return self.on_disk("Underground_cables", ("fid", "slack_m", "total_len_m"))

    def new_part(self):
        """``(FiberQ ID, fid)`` of the part the cut added, as saved."""
        new = [(uuid, row[0]) for uuid, row in self.parts().items() if uuid not in ("u-c1", "u-c2")]
        assert len(new) == 1, self.parts()
        return new[0]

    def loops(self):
        """``{loop: (cable layer id, cable fid, cable FiberQ ID)}`` as saved."""
        return self.on_disk("Optical_slack", ("cable_layer_id", "cable_fid", "cable_uuid"))

    def breaks_saved(self):
        """``{break: (cable fid, cable FiberQ ID, distance_m)}`` as saved."""
        return self.on_disk("Fiber_break", ("cable_fid", "cable_uuid", "distance_m"))

    def entry(self, key):
        return json.loads(self.project.readEntry(SCOPE, key, "")[0])

    def link(self, fid, uuid):
        return (self.cables.id(), fid, uuid)


@pytest.fixture
def network(hooked, tmp_path):
    return Network(QgsProject.instance(), str(tmp_path / "network.gpkg"))


def _tool(plugin):
    from fiberq.addons.infrastructure_cut import InfrastructureCutTool
    return InfrastructureCutTool(plugin.iface, plugin)


def _cut(tool, layer, x, fid=1):
    return tool._split_feature_at_point(layer, layer.getFeature(fid), QgsPointXY(X + x, Y))


def _save(layer):
    assert layer.commitChanges(), layer.commitErrors()


def _findings(project, *rule_ids):
    """``[(rule, layer, feature, message)]`` of a Validate run of the rules ``rule_ids``."""
    from fiberq.core.validation_manager import run_validation
    from fiberq.core.validation_rules import RULES

    result = run_validation(project, rules=[rule for rule in RULES if rule.id in rule_ids])
    assert not result.rule_errors, result.rule_errors
    return [(issue.rule_id, issue.layer_name, issue.feature_id, issue.message) for issue in result.issues]


@contextlib.contextmanager
def _warnings_of_the_pass():
    """The WARNING lines Cut infrastructure's pass logs inside the block; none on a tree without it."""
    lines = []

    class Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Lines(logging.WARNING)
    try:
        from fiberq.core import cut_links
    except ImportError:     # a tree without the pass after the save: nothing is logged, and the assertions say so
        cut_links = None
    if cut_links is not None:
        cut_links.logger.addHandler(handler)
    try:
        yield lines
    finally:
        if cut_links is not None:
            cut_links.logger.removeHandler(handler)


def _said(plugin, push):
    """The texts pushed through the plugin's message bar with its method ``push``."""
    return [str(call.args[-1]) for call in getattr(plugin.iface.messageBar(), push).call_args_list]


# ---------------------------------------------------------------------------
# The move, on a GeoPackage
# ---------------------------------------------------------------------------

def test_loops_breaks_relations_and_pass_through_elements_follow_the_parts_once_the_cut_is_saved(
        hooked, network, instance):
    """The cut at 160: the new part is the first 160 map units, before the part that keeps C-1. Once the save went
    through, the loops and the break along the new part name it by its layer, feature number and FiberQ ID; the
    break on the part that keeps C-1, which now starts at the cut, is measured again from there; the new part joins
    R-1 before C-1, each member after it numbered one up; the pole along the new part moves to a record of its
    own; each part's slack total is its own loops. Validate finds nothing for B1, B2, B3 or D4. Before, everything
    still named the part that kept C-1. The cut's message said they would follow."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    _save(network.cables)
    _settle()

    new_uuid, new_fid = network.new_part()
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    breaks = network.breaks_saved()
    assert breaks["b-50"][:2] == (new_fid, new_uuid)
    assert breaks["b-50"][2] == pytest.approx(_metres(_line(0.0, 50.0), instance)), "its part starts where C-1 did"
    assert breaks["b-300"][:2] == (1, "u-c1")
    assert breaks["b-300"][2] == pytest.approx(_metres(_line(CUT, 200.0, 300.0), instance), abs=1e-3), (
        "measured again from the cut, where the part that keeps C-1 starts now, to the millimetre as the tool")
    members = network.entry(RELATIONS)["relations"][0]["cables"]
    assert [(m["fid"], m.get("member_uuid"), m.get("order_index")) for m in members] == [
        (2, "u-c2", 1), (new_fid, new_uuid, 2), (1, "u-c1", 3)]
    records = network.entry(LATENT)["cables"]
    assert [e["element_uuid"] for e in records["%s:1" % network.cables.id()]["elements"]] == ["p-300"]
    moved = records["%s:%d" % (network.cables.id(), new_fid)]
    assert ([e["element_uuid"] for e in moved["elements"]], moved.get("cable_uuid")) == (["p-50"], new_uuid)
    parts = network.parts()
    assert parts["u-c1"][1] == pytest.approx(40.0) and parts[new_uuid][1] == pytest.approx(25.0)
    for uuid in ("u-c1", new_uuid):
        feature = next(f for f in network.cables.getFeatures() if f["fiberq_uuid"] == uuid)
        assert parts[uuid][2] == pytest.approx(_metres(feature.geometry(), instance) + parts[uuid][1])
    assert _findings(instance, "B1", "B2", "B3", "D4") == []
    assert _said(hooked, "pushSuccess")[0].endswith(
        " Save Underground cables to keep the cut, or take it back with QGIS's Undo. When you save, its slack loops,"
        " fibre breaks, relations and pass-through elements follow the two parts."), _said(hooked, "pushSuccess")


def _paste_layer(project, layer):
    """QGIS's Copy Layer then Paste Layer/Group of ``layer``, as QGIS makes them (a layer definition written, then read
    into the project): a second layer of the same name reading the same table."""
    from qgis.core import QgsLayerDefinition, QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument

    before = set(project.mapLayers())
    document = QDomDocument("qgis-layer-definition")
    context = QgsReadWriteContext()
    context.setPathResolver(project.pathResolver())
    written = QgsLayerDefinition.exportLayerDefinition(
        document, [project.layerTreeRoot().findLayer(layer.id())], context)
    assert written[0] if isinstance(written, tuple) else written
    read = QgsLayerDefinition.loadLayerDefinition(document, project, project.layerTreeRoot(), context)
    assert read[0] if isinstance(read, tuple) else read
    (pasted,) = [project.mapLayer(layer_id) for layer_id in set(project.mapLayers()) - before]
    assert (pasted.name(), pasted.source()) == (layer.name(), layer.source())
    return pasted


def test_slack_and_break_layers_pasted_again_move_and_count_each_row_once(hooked, network, instance):
    """The slack and fibre break layers copied and pasted with QGIS's Copy Layer and Paste Layer/Group, so that a second
    layer of each reads its table. The cut at 160, saved, moves each loop and break as with one layer of each, in
    one session per table, and each part's slack total is its own loops: 25 m on the new part, 40 m on the part
    that keeps C-1. Validate finds nothing for B1, B2, B3 or D4. Before, each loop counted once for each layer:
    the new part's total was 50 m and the other part's 80 m."""
    _paste_layer(instance, network.slack)
    _paste_layer(instance, network.breaks)
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    sessions = _sessions_of(*[layer for layer in instance.mapLayers().values()
                              if layer.name() in ("Optical slack", "Fiber break")])
    _save(network.cables)
    _settle()

    new_uuid, new_fid = network.new_part()
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    breaks = network.breaks_saved()
    assert {key: row[:2] for key, row in breaks.items()} == {"b-50": (new_fid, new_uuid), "b-300": (1, "u-c1")}
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == (pytest.approx(40.0), pytest.approx(25.0))
    assert sessions == {"Optical slack": 1, "Fiber break": 1}, sessions
    assert _findings(instance, "B1", "B2", "B3", "D4") == []


def test_nothing_moves_before_the_save_and_a_discarded_cut_leaves_nothing_queued(hooked, network):
    """Until the save, QGIS's Undo or a discard can still take the cut back: with the event loop turned, every loop,
    break, relation member and pass-through record still names C-1. Discarding the edits takes the cut back, and
    the plugin's queue keeps nothing of it, no family and no connection to the cable layer (new API: the queue;
    mutant: afterRollBack keeps the cut's family)."""
    receivers = network.cables.receivers(network.cables.afterCommitChanges)
    relations, latent = network.entry(RELATIONS), network.entry(LATENT)
    assert _cut(_tool(hooked), network.cables, CUT)
    _settle()
    root = network.link(1, "u-c1")
    assert {f["fiberq_uuid"]: (f["cable_layer_id"], f["cable_fid"], f["cable_uuid"])
            for f in network.slack.getFeatures()} == dict.fromkeys(("s-0", "s-100", "s-250", "s-400"), root)
    assert set(network.loops().values()) == {root}
    assert (network.entry(RELATIONS), network.entry(LATENT)) == (relations, latent)
    pending = hooked.pending_cuts()
    assert pending.family_of(network.cables, "u-c1") is not None, "premise: the cut is queued"

    assert network.cables.rollBack()
    _settle()

    assert pending.family_of(network.cables, "u-c1") is None
    assert network.cables.receivers(network.cables.afterCommitChanges) == receivers
    assert set(network.loops().values()) == {root}
    assert sorted(network.parts()) == ["u-c1", "u-c2"]


def test_a_cut_saved_just_before_the_project_closes_still_moves_its_loops_and_breaks(hooked, network):
    """The cable layer saved, then the project closed before the event loop turned: the loops and breaks move as
    the project closes, and the log names the relations and pass-through elements that could not follow, which
    the closing project's entries keep."""
    layer_id = network.cables.id()
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), network.cables, CUT)
        _save(network.cables)
        QgsProject.instance().clear()
        _settle()
    new_uuid, new_fid = network.new_part()
    root, new = (layer_id, 1, "u-c1"), (layer_id, new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    assert {key: row[:2] for key, row in network.breaks_saved().items()} == {
        "b-50": (new_fid, new_uuid), "b-300": (1, "u-c1")}
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((40.0, 25.0))
    assert [line for line in lines if "relations and pass-through elements of the cut cable u-c1" in line], lines


def test_a_saved_cut_whose_layer_goes_after_the_project_s_entries_still_names_them_in_the_log(hooked, network):
    """The cable layer saved, then the relations and pass-through entries taken off the project and the cable
    layer removed before the event loop turned, the order in which QGIS 3.22 clears a project: the loops and
    breaks move as the layer goes, and the log names the relations and pass-through elements that listed the cable
    when it was cut (mutant: the log reads only the entries the project still holds)."""
    project = QgsProject.instance()
    layer_id = network.cables.id()
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), network.cables, CUT)
        _save(network.cables)
        for key in (RELATIONS, LATENT):
            assert project.removeEntry(SCOPE, key)
        project.removeMapLayer(layer_id)
        _settle()
    new_uuid, new_fid = network.new_part()
    root, new = (layer_id, 1, "u-c1"), (layer_id, new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    assert [line for line in lines if "relations and pass-through elements of the cut cable u-c1" in line], lines


def test_a_part_cut_again_before_the_save_takes_the_loops_nearest_to_it(hooked, network, instance):
    """The new part (0 to 160) cut again at 60 before the save: its longer piece keeps its FiberQ ID and the first
    60 map units are a third part. Each loop and break goes to the part nearest to it, R-1 lists the three parts in
    their order along the cable, and each part's slack total is its own loops: 20 m, 5 m and 40 m (before, the
    second cut found no loop naming the new part, and kept its 25 m and gave the third part none)."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    middle = next(f for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
    middle_uuid = middle["fiberq_uuid"]
    assert _cut(tool, network.cables, 60.0, fid=middle.id())
    in_edit = {f["fiberq_uuid"]: f["slack_m"] for f in network.cables.getFeatures()}
    first_uuid = next(uuid for uuid in in_edit if uuid not in ("u-c1", "u-c2", middle_uuid))
    assert (in_edit["u-c1"], in_edit[middle_uuid], in_edit[first_uuid]) == pytest.approx((40.0, 5.0, 20.0))
    _save(network.cables)
    _settle()

    parts = network.parts()
    first = network.link(parts[first_uuid][0], first_uuid)
    middle_part = network.link(parts[middle_uuid][0], middle_uuid)
    root = network.link(1, "u-c1")
    assert network.loops() == {"s-0": first, "s-100": middle_part, "s-250": root, "s-400": root}
    assert {key: row[:2] for key, row in network.breaks_saved().items()} == {
        "b-50": first[1:], "b-300": root[1:]}
    members = network.entry(RELATIONS)["relations"][0]["cables"]
    assert [(m.get("member_uuid"), m.get("order_index")) for m in members] == [
        ("u-c2", 1), (first_uuid, 2), (middle_uuid, 3), ("u-c1", 4)]
    assert (parts["u-c1"][1], parts[middle_uuid][1], parts[first_uuid][1]) == pytest.approx((40.0, 5.0, 20.0))
    assert _findings(instance, "B1", "B2", "B3", "D4") == []


def test_rows_naming_a_part_cut_again_before_the_save_go_to_the_nearest_of_it_and_the_parts_cut_from_it(
        hooked, network, instance):
    """The cut at 240 makes the new part 240 to 400. Before the save, rows name it by its FiberQ ID and its feature
    number then: loops of 7 m at 380 and of 3 m at 230, and fibre breaks at 260, its distance typed as 99 m, and at
    370; and it is cut again at 330, its piece 330 to 400 a third part. Once saved, the loop at 380 and the break
    at 370 name the third part, and the break is measured again from 330, where the third part starts; the break
    at 260 and the loop at 230 name the part they named by its saved feature number, and the break keeps its 99 m
    since that part still starts at 240 (mutant: measured again unless its part starts where the cable did); the
    loop at 230, nearer the part that keeps C-1, which was not cut from the part it names, stays there, and B3
    reports it (mutant: every part may take it). Each part's slack total is its loops. Before, all four kept
    naming the part they named by its old feature number, B3 found the loop at 380 and the break at 370 50 and 40
    map units from it, and the break at 370 kept its distance from 240."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, 240.0)
    new = next(f for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
    new_uuid = new["fiberq_uuid"]
    link = {"cable_layer_id": network.cables.id(), "cable_fid": new.id(), "cable_uuid": new_uuid}
    loops = [_feature(network.slack, _point(x, 2.0), **dict(link, tip="Terminal", duzina_m=metres, lokacija="Objekat",
                                                            strana="od", fiberq_uuid="m-%d" % x))
             for x, metres in ((380, 7.0), (230, 3.0))]
    assert network.slack.dataProvider().addFeatures(loops)[0]
    breaks = [_feature(network.breaks, _point(x, 1.0), **dict(link, naziv="Fiber break", distance_m=metres,
                                                              fiberq_uuid="mb-%d" % x))
              for x, metres in ((260, 99.0), (370, _metres(_line(240.0, 370.0), instance)))]
    assert network.breaks.dataProvider().addFeatures(breaks)[0]
    assert _cut(tool, network.cables, 330.0, fid=new.id())
    _save(network.cables)
    _settle()

    parts = network.parts()
    third_uuid = next(uuid for uuid in parts if uuid not in ("u-c1", "u-c2", new_uuid))
    third = network.link(parts[third_uuid][0], third_uuid)
    new_part = network.link(parts[new_uuid][0], new_uuid)
    root = network.link(1, "u-c1")
    assert network.loops() == {"s-0": root, "s-100": root, "s-250": new_part, "s-400": third, "m-380": third,
                               "m-230": new_part}
    saved = network.breaks_saved()
    assert {key: row[:2] for key, row in saved.items()} == {
        "b-50": root[1:], "b-300": new_part[1:], "mb-260": new_part[1:], "mb-370": third[1:]}
    assert saved["b-300"][2] == pytest.approx(_metres(_line(240.0, 300.0), instance), abs=1e-3)
    assert saved["mb-260"][2] == pytest.approx(99.0)
    assert saved["mb-370"][2] == pytest.approx(_metres(_line(330.0, 370.0), instance), abs=1e-3)
    assert (parts["u-c1"][1], parts[new_uuid][1], parts[third_uuid][1]) == pytest.approx((25.0, 33.0, 17.0))
    m230 = next(f.id() for f in network.slack.getFeatures() if f["fiberq_uuid"] == "m-230")
    found = [(rule, layer, fid) for rule, layer, fid, _message in _findings(instance, "B1", "B2", "B3", "D4")]
    assert found == [("B3", "Optical slack", m230)]


def test_a_part_taken_back_with_qgis_undo_before_the_save_is_left_out(hooked, network, instance):
    """The new part (0 to 160) cut again at 60, then QGIS's Undo takes that second cut back before the save: the
    queue still lists the third part, which is not in the layer. It is left out, and everything moves as after the
    first cut alone: the loops and the break along the new part go to it, R-1 lists C-2, the new part and C-1, and
    the slack totals are 25 m and 40 m (mutant: a listed part missing at the save stops the whole move)."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    middle = next(f for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
    assert _cut(tool, network.cables, 60.0, fid=middle.id())
    assert network.cables.featureCount() == 4, "premise: the second cut added a third part"
    network.cables.undoStack().undo()
    assert network.cables.featureCount() == 3, "premise: QGIS's Undo took the second cut back"
    _save(network.cables)
    _settle()

    new_uuid, new_fid = network.new_part()
    assert new_uuid == middle["fiberq_uuid"]
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    assert {key: row[:2] for key, row in network.breaks_saved().items()} == {"b-50": new[1:], "b-300": root[1:]}
    members = network.entry(RELATIONS)["relations"][0]["cables"]
    assert [(m.get("member_uuid"), m.get("order_index")) for m in members] == [
        ("u-c2", 1), (new_uuid, 2), ("u-c1", 3)]
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((40.0, 25.0))
    assert _findings(instance, "B1", "B2", "B3", "D4") == []


def _totals_along(network):
    """C-1's parts' slack totals as saved, in their order along the cable."""
    parts = network.parts()
    starts = {f["fiberq_uuid"]: f.geometry().boundingBox().xMinimum() for f in network.cables.getFeatures()
              if f["naziv"] == "C-1"}
    return tuple(parts[uuid][1] for uuid in sorted(starts, key=starts.get))


@pytest.mark.parametrize("again", [(60.0,), (60.0, 120.0)], ids=["cut again once", "cut again twice"])
def test_a_slack_total_typed_on_a_new_part_cut_again_before_the_save_stays_on_the_part_keeping_its_id(
        hooked, network, instance, again):
    """Cut at 160, then 50 m typed as the new part's slack total, 25 m beyond its two loops, and the new part cut
    again at 60 before the save (and once more at 120): the part 60 to 160 (60 to 120) keeps the new part's FiberQ
    ID, its 5 m loop and the 25 m typed beyond the loops, as the cut left them, so the save keeps 20, 30 and 40 m
    along the cable (20, 30, 0 and 40 m), and Validate's D4 reports that part alone. Before, the save counted that
    part again from its loop alone, 5 m: the 25 m typed were gone, and D4 found nothing to report."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    middle = next(f for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
    assert network.cables.changeAttributeValue(middle.id(), network.cables.fields().indexOf("slack_m"), 50.0)
    for x in again:
        assert _cut(tool, network.cables, x, fid=middle.id())
    _save(network.cables)
    _settle()

    expected = (20.0, 30.0, 40.0) if len(again) == 1 else (20.0, 30.0, 0.0, 40.0)
    assert _totals_along(network) == pytest.approx(expected)
    middle_fid = network.parts()[middle["fiberq_uuid"]][0]
    assert [(rule, fid) for rule, _layer, fid, _message in _findings(instance, "D4")] == [("D4", middle_fid)]


@pytest.mark.parametrize("typed", [None, 70.0], ids=["as Generate left it", "70 m typed after it"])
def test_terminal_slacks_generated_on_a_new_part_cut_again_before_the_save_count_once(
        hooked, network, instance, typed):
    """Cut at 160, Generate terminal slacks on the new part, a 20 m loop naming it at each of its ends, and the new
    part cut again at 60 before the save. That cut does not take the 40 m Generate wrote as the part's slack total
    for a total typed, so none of it is left over, and the save gives each part its loops, 40, 25 and 40 m along
    the cable; D4 finds nothing. With 70 m typed on the part after Generate, 5 m beyond the loops along it, the cut
    counts the two loops naming the part beside those still naming C-1, and the save gives the part 60 to 160 its
    loops and the 5 m, 30 m, which D4 reports (guard; mutant: the second cut counts only the loops naming C-1, and
    the 45 m it leaves beyond them stay on the part 60 to 160 as typed, 70 m; with Generate's 40 m also taken for a
    total typed, 15 m stay there, 40 m)."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    middle = next(f for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
    network.cables.selectByIds([middle.id()])
    hooked.slack_manager.generate_terminal_slack_for_selected()
    assert network.cables.isEditable(), "premise: Generate leaves the cable layer's edit session open"
    if typed is not None:
        assert network.cables.changeAttributeValue(middle.id(), network.cables.fields().indexOf("slack_m"), typed)
    assert _cut(tool, network.cables, 60.0, fid=middle.id())
    _save(network.cables)
    _settle()

    if typed is None:
        assert _totals_along(network) == pytest.approx((40.0, 25.0, 40.0))
        assert _findings(instance, "D4") == []
    else:
        assert _totals_along(network) == pytest.approx((40.0, 30.0, 40.0))
        middle_fid = network.parts()[middle["fiberq_uuid"]][0]
        assert [(rule, fid) for rule, _layer, fid, _message in _findings(instance, "D4")] == [("D4", middle_fid)]


#: A new part cut again beside a part of its cable that is copied, deleted or taken back. C-1 is cut at 160, 50 m
#: are typed as the slack total of its new part, the first 160 map units (25 m beyond its two loops), and the new
#: part is cut again at 60: the part 60 to 160 keeps the new part's FiberQ ID, its 5 m loop and the 25 m typed,
#: 30 m, and the part 0 to 60 has the 20 m loop. Then each case's steps, on "new", the part that keeps the new
#: part's FiberQ ID, "first", the part 0 to 60, or "root", the part that keeps C-1: a total typed, a copy pasted,
#: unsaved, a delete, unsaved, QGIS's Undo, a cut at a map unit. The figure is the new part's slack total as saved.
_BESIDE = {
    "retyped, pasted, cut again": ((("type", "new", 10.0), ("paste", "new"), ("cut", "new", 120.0)), 10.0),
    "retyped, the root pasted, cut again": ((("type", "new", 10.0), ("paste", "root"), ("cut", "new", 120.0)), 10.0),
    "pasted, cut again": ((("paste", "new"), ("cut", "new", 120.0)), 30.0),
    "retyped as the cut left it, pasted, cut again": (
        (("type", "new", 30.0), ("paste", "new"), ("cut", "new", 120.0)), 30.0),
    "the part 0 to 60 pasted, cut again": ((("paste", "first"), ("cut", "new", 120.0)), 30.0),
    "retyped, the part 0 to 60 pasted, cut again": (
        (("type", "new", 10.0), ("paste", "first"), ("cut", "new", 120.0)), 10.0),
    "retyped, cut again": ((("type", "new", 10.0), ("cut", "new", 120.0)), 10.0),
    "the part 0 to 60 deleted, cut again": ((("delete", "first"), ("cut", "new", 120.0)), 50.0),
    "the cut taken back, cut at 110": ((("undo",), ("cut", "new", 110.0)), 50.0),
    "the cut taken back, cut at 120": ((("undo",), ("cut", "new", 120.0)), 50.0),
    "the cut taken back, pasted, cut at 110": ((("undo",), ("paste", "new"), ("cut", "new", 110.0)), 50.0),
    "the cut taken back, cut at 60 again": ((("undo",), ("cut", "new", 60.0)), 30.0),
    "the cut taken back, pasted, cut at 60 again": ((("undo",), ("paste", "new"), ("cut", "new", 60.0)), 30.0),
    "the cut taken back, retyped, cut at 120": ((("undo",), ("type", "new", 40.0), ("cut", "new", 120.0)), 40.0),
    "the cut taken back, retyped, cut at 60 again": ((("undo",), ("type", "new", 40.0), ("cut", "new", 60.0)), 20.0),
}


def _beside(plugin, network, steps):
    """The flow of a case of ``_BESIDE`` on ``network``, saved: the new part's FiberQ ID."""
    tool = _tool(plugin)
    cables = network.cables
    index = cables.fields().indexOf("slack_m")
    assert _cut(tool, cables, CUT)
    new = next(f for f in cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))["fiberq_uuid"]
    assert cables.changeAttributeValue(next(f.id() for f in cables.getFeatures() if f["fiberq_uuid"] == new),
                                       index, 50.0)
    assert _cut(tool, cables, 60.0, fid=next(f.id() for f in cables.getFeatures() if f["fiberq_uuid"] == new))

    def part(name):
        uuid = {"new": new, "root": "u-c1"}.get(name)
        return next(f for f in cables.getFeatures() if f["naziv"] == "C-1" and (
            f["fiberq_uuid"] == uuid if uuid else f["fiberq_uuid"] not in ("u-c1", new)))

    for step in steps:
        if step[0] == "type":
            assert cables.changeAttributeValue(part(step[1]).id(), index, step[2]), step
        elif step[0] == "paste":
            _paste(cables, part(step[1]).id())
        elif step[0] == "delete":
            cables.beginEditCommand("Features deleted")
            assert cables.deleteFeature(part(step[1]).id()), step
            cables.endEditCommand()
        elif step[0] == "undo":
            cables.undoStack().undo()
        else:
            assert _cut(tool, cables, step[2], fid=part(step[1]).id()), step
    _save(cables)
    _settle()
    return new


@pytest.mark.parametrize("case", list(_BESIDE))
def test_a_new_part_cut_again_beside_a_copied_deleted_or_undone_part_keeps_the_slack_typed_on_it_and_no_more(
        hooked, network, instance, case):
    """``_BESIDE``. A copy of a part of the cable, or a part deleted, hides that part's loops from the count of the
    part cut again, which then cannot tell its own loops: the 25 m typed beyond them stay as the earlier cut left
    them while the part reads the total that cut left on it, 30 m, or the 50 m it read before that cut, which QGIS's
    Undo of the cut brings back, and the save gives the part its loops and the 25 m: 30 m, 50 m with the 20 m loop
    of the part 0 to 60 deleted, or 50 m on the part 0 to 110 after QGIS's Undo; a total typed since, 10 m, stays
    as typed (``_AS_TYPED``). With nothing hidden, a total typed since counts as typed, 10 m, or 40 m after QGIS's
    Undo, or is shared out from the loops when the cut at 60 is made again, 20 m on the part 60 to 160, and after
    QGIS's Undo each loop counts where it lies, 50 m on the part 0 to 110 or 0 to 120 and 30 m on the part 60 to
    160. Before, the 25 m came back on a total retyped to 10 m, 30 m; a copy of the part 0 to 60 lent its 20 m loop
    to the part cut, whose 25 m typed counted 5 m, 10 m; after the delete of the part 0 to 60 its loop counted as
    the part's own, and 20 of the 25 m typed were dropped with no message, 30 m; and a total retyped beside a copy
    counted the part's 5 m loop alone, 5 m. (New API: Family.before, which PendingCuts.add fills. Mutants: a part
    held by none taken for a deleted one whatever the part cut reads fails the total retyped after QGIS's Undo and
    cut at 60 again; no total from before a cut recorded fails the copy pasted after QGIS's Undo and cut at 60
    again, and both together the cut at 60 again with nothing else too; the earlier remainder always kept fails the
    totals retyped beside a copy; never kept, the delete and the copy pasted after QGIS's Undo and cut at 60 again;
    every part cut again taken for one whose loops cannot be told, the copies pasted with no total retyped and the
    three cuts at 60 again.)"""
    steps, expected = _BESIDE[case]
    new = _beside(hooked, network, steps)
    assert network.parts()[new][1] == pytest.approx(expected), _totals_along(network)


def _part_at(network, x):
    """The part of C-1 whose span holds map unit ``x``."""
    def spans(feature):
        box = feature.geometry().boundingBox()
        return box.xMinimum() - 1e-6 <= X + x <= box.xMaximum() + 1e-6

    found = [f for f in network.cables.getFeatures() if f["naziv"] == "C-1" and spans(f)]
    assert len(found) == 1, (x, [(f.id(), f["fiberq_uuid"]) for f in found])
    return found[0]


def _walk(plugin, network, steps):
    """``steps`` on the parts of C-1, each on the part whose span holds a map unit, then the cable layer's save:
    ("cut", x, at) cuts it at map unit ``at``, ("type", x, metres) types its slack total, ("paste", x) pastes a copy
    of it, unsaved, ("delete", x) deletes it, unsaved, ("delete copies",) deletes every copy pasted, unsaved,
    ("undo",) is QGIS's Undo, ("place", x, metres) is FiberQ's Place slack at map unit ``x``, ("place", x, metres,
    on) its Place slack there on the part holding map unit ``on``, ("generate", x) its Generate terminal slacks on
    the part, and ("fiberq undo",) its Undo. The event loop turns after each step."""
    tool = _tool(plugin)
    cables = network.cables
    index = cables.fields().indexOf("slack_m")
    for step in steps:
        if not cables.isEditable():
            assert cables.startEditing()
        if step[0] == "cut":
            assert _cut(tool, cables, step[2], fid=_part_at(network, step[1]).id()), step
        elif step[0] == "type":
            assert cables.changeAttributeValue(_part_at(network, step[1]).id(), index, step[2]), step
        elif step[0] == "paste":
            _paste(cables, _part_at(network, step[1]).id())
        elif step[0] == "delete":
            cables.beginEditCommand("Features deleted")
            assert cables.deleteFeature(_part_at(network, step[1]).id()), step
            cables.endEditCommand()
        elif step[0] == "delete copies":
            cables.beginEditCommand("Features deleted")
            assert cables.deleteFeatures([f.id() for f in cables.getFeatures() if f["naziv"] == "pasted"]), step
            cables.endEditCommand()
        elif step[0] == "place":
            _place_slack(plugin, network, step[1], step[2], cable=_part_at(network, step[-1 if len(step) > 3 else 1]))
        elif step[0] == "generate":
            cables.selectByIds([_part_at(network, step[1]).id()])
            plugin.slack_manager.generate_terminal_slack_for_selected()
            cables.removeSelection()
        elif step[0] == "fiberq undo":
            assert plugin.undo_manager.undo() is True, step
        else:
            cables.undoStack().undo()
        _settle(0.2)
    _save(cables)
    _settle()


#: A new part cut again beside a copy of a part of C-1 far from it. C-1 is cut at 160 and at 300, so its new parts
#: are the first 160 map units, with the loops of 20 and 5 m, and 300 to 400, with the 10 m loop; the steps, then
#: the save. The figure is the slack total of the part of C-1 holding a map unit, as saved.
_FAR = {
    "the part 300 to 400 pasted, then 50 m typed on the first part and that part cut at 60": (
        (("cut", 100, CUT), ("cut", 300, 300.0), ("paste", 350), ("type", 100, 50.0), ("cut", 100, 60.0)), 100, 30.0),
    "50 m typed on the first part and that part cut at 60, no copy": (
        (("cut", 100, CUT), ("cut", 300, 300.0), ("type", 100, 50.0), ("cut", 100, 60.0)), 100, 30.0),
    "the first part cut at 60, the part 300 to 400 pasted, 40 m typed, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("cut", 300, 300.0), ("paste", 350),
         ("type", 100, 40.0), ("cut", 100, 120.0)), 90, 40.0),
    "the first part cut at 60, 40 m typed, the part 300 to 400 pasted, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("type", 100, 40.0), ("cut", 300, 300.0),
         ("paste", 350), ("cut", 100, 120.0)), 90, 40.0),
}


@pytest.mark.parametrize("case", list(_FAR))
def test_a_new_part_cut_again_beside_a_copy_of_a_part_far_from_it_keeps_the_slack_typed_on_it(
        hooked, network, instance, case):
    """``_FAR``. A copy of the part 300 to 400 hides none of the loops of the parts 0 to 160: the cut tells them
    apart, and the slack typed on the part cut stays on the part that keeps its FiberQ ID. With 50 m typed on the
    first part (25 m beyond its loops) and that part cut at 60, the part 60 to 160 is saved with its 5 m loop and
    the 25 m, 30 m, with the copy or without it; with 40 m typed on the part 60 to 160 (35 m beyond its loop) and
    that part cut at 120, the part 60 to 120 keeps the 40 m. Before, any copy of a new part of the cable, wherever
    it lay, made the cut take the part's loops as untold, so a total typed since its latest cut was not counted and
    the save gave the part its 5 m loop alone, with no finding on it. (Mutant: a loop counted for the part taken as
    lying near a copy whether a copy is held or not fails the case without a copy too.)"""
    steps, check, expected = _FAR[case]
    _walk(hooked, network, steps)
    uuid = _part_at(network, check)["fiberq_uuid"]
    assert network.parts()[uuid][1] == pytest.approx(expected), _totals_along(network)


#: The part that keeps C-1 cut again. 100 m are typed as C-1's slack total, 35 m beyond its loops, and C-1 is cut at
#: 160: the part 160 to 400 keeps C-1 with 75 m, its loops of 30 and 10 m and the 35 m; then the steps, and the save.
#: The figure is the slack total of the part of C-1 holding a map unit, as saved.
_ROOT = {
    "cut at 300, its new part deleted, cut at 200": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("cut", 300, 300.0), ("delete", 350), ("cut", 250, 200.0)), 250,
        75.0),
    "cut at 300, its new part deleted, 65 m typed, cut at 200": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("cut", 300, 300.0), ("delete", 350), ("type", 250, 65.0),
         ("cut", 250, 200.0)), 250, 75.0),
    "cut at 300, its new part pasted, cut at 200": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("cut", 300, 300.0), ("paste", 350), ("cut", 250, 200.0)), 250,
        65.0),
    "the first part pasted, cut at 300": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("paste", 100), ("cut", 300, 300.0)), 200, 65.0),
    "itself pasted, cut at 300": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("paste", 300), ("cut", 300, 300.0)), 200, 65.0),
    "cut at 300, taken back, the first part pasted, cut at 200": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("cut", 300, 300.0), ("undo",), ("paste", 100),
         ("cut", 300, 200.0)), 300, 75.0),
    "cut at 300": ((("type", 300, 100.0), ("cut", 100, CUT), ("cut", 300, 300.0)), 200, 65.0),
    "cut at 300, taken back, cut at 200": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("cut", 300, 300.0), ("undo",), ("cut", 300, 200.0)), 300, 75.0),
}


@pytest.mark.parametrize("case", list(_ROOT))
def test_the_part_that_keeps_the_cable_cut_again_beside_a_copied_or_deleted_part_keeps_the_slack_typed_on_it(
        hooked, network, instance, case):
    """``_ROOT``. A copy of the part that keeps C-1 or of one of its new parts, or a new part deleted, hides loops
    from the count of the part that keeps C-1 when it is cut again, as it does for a new part: the cut keeps the 35
    m typed while the part reads the total its latest cut left on it, and the save gives the part its loops and the
    35 m: 65 m on the part 160 to 300, 75 m on the part 200 to 300 after the delete of the part 300 to 400, whose
    10 m loop the save gives it, or after 65 m typed there, what the cut at 300 left on it, 65 m on the part 200 to
    300 beside a copy of the part 300 to 400, and 75 m on the part 200 to 400 after QGIS's Undo of the cut at 300.
    Before, the cut counted the hidden loops as the part's own, and their metres came off the 35 m typed: the save
    gave 65, 65, 55, 40, 40 and 50 m, with nothing to say that typed metres were gone. Without a copy or a delete the
    figures were right already, 65 and 75 m. (Mutant: a cut of the part that keeps C-1 taken for one that cannot tell
    its loops, recording no metres, fails those two as well.)"""
    steps, check, expected = _ROOT[case]
    _walk(hooked, network, steps)
    uuid = _part_at(network, check)["fiberq_uuid"]
    assert network.parts()[uuid][1] == pytest.approx(expected), _totals_along(network)


#: A part of C-1 cut again before the save beside a copy of a part of the cable, pasted, unsaved, with a slack total
#: typed on the part since its latest cut. C-1 is cut at 160, 50 m are typed on its new part, the first 160 map
#: units, which is cut at 60, then 40 m on the part 60 to 160, 35 m beyond its 5 m loop, which is cut at 120; or
#: 100 m are typed on the part that keeps C-1 after the cut at 160, 60 m beyond its loops of 30 and 10 m, or 80 m
#: after 100 m typed on C-1 before that cut, and the part is cut at 300. The figures are the slack totals of the parts
#: of C-1 holding map units, as saved, the first that of the part that keeps the FiberQ ID of the part cut.
_AS_TYPED = {
    "the part 0 to 60 pasted, 40 m typed, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("paste", 30), ("type", 100, 40.0),
         ("cut", 100, 120.0)), {90: 40.0, 140: 0.0}),
    "40 m typed, the part pasted, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("type", 100, 40.0), ("paste", 100),
         ("cut", 100, 120.0)), {90: 40.0, 140: 0.0}),
    "the part 0 to 60 pasted, 40 m typed, cut at 120, then at 80": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("paste", 30), ("type", 100, 40.0),
         ("cut", 100, 120.0), ("cut", 100, 80.0)), {100: 40.0, 70: 0.0, 140: 0.0}),
    "the part 0 to 60 pasted, 40 m typed, cut at 120, taken back": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("paste", 30), ("type", 100, 40.0),
         ("cut", 100, 120.0), ("undo",)), {100: 40.0}),
    "100 m typed on the part that keeps C-1, the part pasted, cut at 300": (
        (("cut", 100, CUT), ("type", 300, 100.0), ("paste", 300), ("cut", 300, 300.0)), {200: 100.0, 350: 10.0}),
    "100 m typed on the part that keeps C-1, the first part pasted, cut at 300": (
        (("cut", 100, CUT), ("type", 300, 100.0), ("paste", 100), ("cut", 300, 300.0)), {200: 100.0, 350: 10.0}),
    "100 m typed on C-1, 80 m on the part that keeps it, the first part pasted, cut at 300": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("type", 300, 80.0), ("paste", 100), ("cut", 300, 300.0)),
        {200: 80.0, 350: 10.0}),
    "100 m typed on C-1, the part that keeps it pasted, 80 m typed, cut at 300": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("paste", 300), ("type", 300, 80.0), ("cut", 300, 300.0)),
        {200: 80.0, 350: 10.0}),
}


@pytest.mark.parametrize("case", list(_AS_TYPED))
def test_a_part_cut_again_beside_a_copy_keeps_a_slack_total_typed_since_its_latest_cut_as_typed(
        hooked, network, instance, case):
    """``_AS_TYPED``. The copy hides loops from the cut, which cannot tell the part's loops, nor share out from them
    the slack total typed on the part since its latest cut: the part that keeps the FiberQ ID of the part cut, the
    longer, keeps that total as typed, and the other part gets the loops the cut counts on its side, none or the
    10 m loop at 400. The save keeps it as typed, also after a later cut of the part, which cannot tell its loops
    either, and after QGIS's Undo of the cut, and Validate's D4 reports that part, whose total is not its loops,
    and the copy, which the save gives a FiberQ ID of its own with no loop naming it. Before, the save gave the part
    its 5 m loop alone for the 40 m typed on the part 60 to 160, with D4 on the copy alone, and 65, 65, 45 and 45 m
    on the part 160 to 300 for the 100 and 80 m typed on the part that keeps C-1. (New API: Family.typed, which
    PendingCuts.add fills. Mutants: none recorded, or the save not reading it, fails every case; a cut that cannot
    tell the part's loops not reading it, the later cut at 80; the part that keeps C-1 taken for one whose loops
    the cut tells when its total reads none of the figures recorded for it, the four cuts at 300.)"""
    steps, checks = _AS_TYPED[case]
    _walk(hooked, network, steps)
    totals = {x: network.parts()[_part_at(network, x)["fiberq_uuid"]][1] for x in checks}
    assert totals == pytest.approx(checks), _totals_along(network)
    copy = next(f.id() for f in network.cables.getFeatures() if f["naziv"] == "pasted")
    reported = sorted(fid for _rule, _layer, fid, _message in _findings(instance, "D4"))
    assert reported == sorted([_part_at(network, next(iter(checks))).id(), copy])


#: Cases of ``_AS_TYPED`` followed by a FiberQ tool that writes the slack total of the part kept as typed, before the
#: save: Place slack of a 7 m loop on it, Generate terminal slacks on it (a 20 m loop at each of its ends), FiberQ's
#: Undo of the Place, or the Place and then a cut of the part at 200, or a delete of the copy. The figures are the
#: slack totals of the parts of C-1 holding map units, as saved, the first that of the part kept as typed.
_AS_TYPED_RETOTAL = {
    "the part 0 to 60 pasted, 40 m typed, cut at 120, Place slack": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("paste", 30), ("type", 100, 40.0),
         ("cut", 100, 120.0), ("place", 100, 7.0)), {90: 47.0, 140: 0.0}),
    "the part 0 to 60 pasted, 40 m typed, cut at 120, Generate terminal slacks": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("paste", 30), ("type", 100, 40.0),
         ("cut", 100, 120.0), ("generate", 90)), {90: 80.0, 140: 0.0}),
    "80 m typed on the part that keeps C-1, the first part pasted, cut at 300, Place slack": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("type", 300, 80.0), ("paste", 100), ("cut", 300, 300.0),
         ("place", 250, 7.0)), {200: 77.0, 350: 10.0}),
    "80 m typed on the part that keeps C-1, the first part pasted, cut at 300, Generate terminal slacks": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("type", 300, 80.0), ("paste", 100), ("cut", 300, 300.0),
         ("generate", 200)), {200: 110.0, 350: 10.0}),
    "80 m typed on the part that keeps C-1, the first part pasted, cut at 300, Place slack, FiberQ's Undo of it": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("type", 300, 80.0), ("paste", 100), ("cut", 300, 300.0),
         ("place", 250, 7.0), ("fiberq undo",)), {200: 70.0, 350: 10.0}),
    "80 m typed on the part that keeps C-1, the first part pasted, cut at 300, Place slack, cut at 200": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("type", 300, 80.0), ("paste", 100), ("cut", 300, 300.0),
         ("place", 250, 7.0), ("cut", 250, 200.0)), {250: 77.0, 180: 0.0, 350: 10.0}),
    "80 m typed on the part that keeps C-1, the first part pasted, cut at 300, Place slack, the copy deleted": (
        (("type", 300, 100.0), ("cut", 100, CUT), ("type", 300, 80.0), ("paste", 100), ("cut", 300, 300.0),
         ("place", 250, 7.0), ("delete copies",)), {200: 77.0, 350: 10.0}),
}


@pytest.mark.parametrize("case", list(_AS_TYPED_RETOTAL))
def test_a_slack_total_a_cut_beside_a_copy_kept_as_typed_keeps_its_typed_metres_when_fiberq_writes_the_part_s_total(
        hooked, network, instance, case):
    """``_AS_TYPED_RETOTAL``. The cut that keeps the part's total as typed also keeps, as the part's remainder, the
    metres typed beyond the loops it counts, the loops that lie at least as near the copy as the part left out:
    35 m on the part 60 to 120, beyond its 5 m loop, and 40 m on the part 160 to 300, beyond the loops of 30 and
    10 m. Once FiberQ's tool wrote the part's total, the loops naming it, the save gives the part its loops and
    those metres, as without the copy: 47, 80, 77, 110 and 70 m, and 77 m on the part 200 to 300 that keeps its
    FiberQ ID. Validate's D4 reports that part, whose total is not its loops, and the copy while it is there.
    Before, the cut kept no remainder, and the save gave the part its loops alone, 12, 45, 37, 70, 30, 37 and 37 m,
    with D4 on the copy alone, or nothing at all once the copy was deleted. (Mutants: the loops near the copy
    counted too, the part's earlier remainder kept in place of the cut's, or no remainder at all, as before, each
    fails the seven.)"""
    steps, checks = _AS_TYPED_RETOTAL[case]
    _walk(hooked, network, steps)
    totals = {x: network.parts()[_part_at(network, x)["fiberq_uuid"]][1] for x in checks}
    assert totals == pytest.approx(checks), _totals_along(network)
    copies = [f.id() for f in network.cables.getFeatures() if f["naziv"] == "pasted"]
    reported = sorted(fid for _rule, _layer, fid, _message in _findings(instance, "D4"))
    assert reported == sorted([_part_at(network, next(iter(checks))).id()] + copies)


#: A part of C-1 cut again before the save after FiberQ's slack tools wrote its slack total. 50 m are typed on the new
#: part of the cut at 160, 25 m beyond its two loops, and it is cut at 60: the part 60 to 160 keeps its FiberQ ID,
#: its 5 m loop and the 25 m, 30 m. Or 100 m are typed on C-1, 35 m beyond its loops, before the cut at 160, which
#: leaves the part that keeps C-1 75 m, or on that part after the cut. Then the steps, and the save. The figures are
#: the slack totals of the parts of C-1 holding map units, as saved.
_RETOTAL = {
    "Place slack on the part 60 to 160, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("cut", 100, 120.0)),
        {90: 30.0}),
    "Place slack on the part 60 to 160, no cut after it": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0)), {100: 37.0}),
    "Generate terminal slacks on the part 60 to 160, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("generate", 100), ("cut", 100, 120.0)),
        {90: 50.0}),
    "Place slack on the part 60 to 160, FiberQ's Undo of it, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("fiberq undo",),
         ("cut", 100, 120.0)), {90: 30.0}),
    "Place slack on the part that keeps C-1, cut at 200": (
        (("type", 100, 100.0), ("cut", 100, CUT), ("place", 300, 7.0), ("cut", 300, 200.0)), {300: 82.0}),
    "100 m typed on the part that keeps C-1 after the cut, Place slack on it, cut at 200": (
        (("cut", 100, CUT), ("type", 300, 100.0), ("place", 300, 7.0), ("cut", 300, 200.0)), {300: 47.0}),
    "Place slack on the part 60 to 160 at 70, cut at 120, then at 80": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 70, 7.0), ("cut", 100, 120.0),
         ("cut", 100, 80.0)), {100: 30.0}),
    "Place slack on the part 60 to 160, FiberQ's Undo, 50 m typed, cut at 120, 0 m typed, cut at 80": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("fiberq undo",),
         ("type", 100, 50.0), ("cut", 100, 120.0), ("type", 100, 0.0), ("cut", 100, 80.0)), {100: 5.0}),
    "65 m typed on the part that keeps C-1 after the cut, cut at 300": (
        (("cut", 100, CUT), ("type", 300, 65.0), ("cut", 300, 300.0)), {250: 55.0, 350: 10.0}),
    "0 m typed on the part 60 to 160, cut at 120": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("type", 100, 0.0), ("cut", 100, 120.0)),
        {90: 5.0}),
    "Place slack on the part 60 to 160, cut at 120, QGIS's Undo of the cut, cut at 120 again": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("cut", 100, 120.0),
         ("undo",), ("cut", 100, 120.0)), {90: 30.0}),
    "Generate terminal slacks on the part 60 to 160, cut at 120, QGIS's Undo of the cut, cut at 120 again": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("generate", 100), ("cut", 100, 120.0),
         ("undo",), ("cut", 100, 120.0)), {90: 50.0}),
    "Place slack on the part 60 to 160, cut at 120, QGIS's Undo of the cut, cut at 100": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("cut", 100, 120.0),
         ("undo",), ("cut", 100, 100.0)), {130: 37.0, 80: 0.0}),
    "Place slack on the part 60 to 160, cut at 120 three times, QGIS's Undo after the first two": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("cut", 100, 120.0),
         ("undo",), ("cut", 100, 120.0), ("undo",), ("cut", 100, 120.0)), {90: 30.0}),
}


@pytest.mark.parametrize("case", list(_RETOTAL))
def test_a_slack_total_fiberq_wrote_on_a_part_is_not_taken_for_one_typed_when_the_part_is_cut_again(
        hooked, network, instance, case):
    """``_RETOTAL``. FiberQ's Place slack, Generate terminal slacks and Undo of a loop write the slack total of the
    part they change, the loops naming it, into the cable layer's edit session: 7 m on the part 60 to 160, 40 m
    after Generate, 0 m after the Undo, and 72 m on the part that keeps C-1, whose loops all still name it. A cut of
    the part before the save does not take that total for one typed: it keeps the 25 m (35 m) typed before as the
    earlier cut left them, and the save gives the part its loops and those metres: 30 m on the part 60 to 120, 50 m
    with the 20 m terminal loop at 60, and 82 m on the part 200 to 400, or 47 m when Place slack replaced the total
    typed after the cut, as the save gives the part without the last cut (37 m on the part 60 to 160). Nor does a
    second cut take the total the first one left for one typed, 7 m on the part 60 to 120 with the 7 m loop at 70:
    30 m on the part 80 to 120. A total typed is still one typed, also when it reads the loops naming the part,
    65 m, or 0 m, as FiberQ wrote before a cut since: 55 and 10 m, and 5 m. QGIS's Undo of a cut that read FiberQ's
    total brings that total back, and a cut made again does not take it for one typed either, nor does one made
    after a second Undo: 30 m on the part 60 to 120 after Place slack, 50 m after Generate, and, with the cut made
    at 100 instead, 37 m on the part 100 to 160 and 0 m on the part 60 to 100. Before, the cut took FiberQ's total
    for one typed and shared it out again: the save gave 5, 25, 5, 72, 72 and 5 m, and after QGIS's Undo 5, 25,
    12 and 5 m. (New API: Family.retotals, which cut_links.note_fiberq_total fills, and Family.fiberq_before.
    Mutants: the total FiberQ wrote not read at the cut fails those six; not noted where Place slack and Generate
    write it, the five cases with them, and where the Undo writes it, the case with the Undo; the total the cut
    left not FiberQ's in its turn, the second cut; any total that reads the loops naming the part taken for
    FiberQ's, the 65 m and both 0 m typed; the total FiberQ wrote kept through a cut, the 0 m typed on the part 60
    to 120; and taken for one typed at the save, the case with no cut. The total a cut read not kept for after
    QGIS's Undo, or not read at the cut made again, fails the four cases with the Undo; not kept again by the cut
    made again, the case with two.)"""
    steps, checks = _RETOTAL[case]
    _walk(hooked, network, steps)
    totals = {x: network.parts()[_part_at(network, x)["fiberq_uuid"]][1] for x in checks}
    assert totals == pytest.approx(checks), _totals_along(network)


#: A loop placed on a part of C-1 cut again before the save, and that part cut once more. 50 m are typed on the new
#: part of the cut at 160, 25 m beyond its loops of 20 and 5 m, and it is cut at 60; Place slack puts a 7 m loop at
#: 130 on the part 60 to 160, and a cut at 120 leaves that loop on the part 120 to 160; then 9 m or 12 m are typed on
#: the part 60 to 120, 4 or 7 m beyond its 5 m loop at 100, and that part is cut at 90 or at 80. Or Place slack puts a
#: 7 m loop at 160, where the new part meets the part that keeps C-1, on the new part, 30 m are typed there, and it is
#: cut at 60. The figures are the slack totals of the parts of C-1 holding map units, as saved; then the map units of
#: the parts Validate's D4 reports.
_MOVED = {
    "the loop at 130 left on the part 120 to 160, 9 m typed on the part 60 to 120, cut at 90": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("cut", 100, 120.0),
         ("type", 100, 9.0), ("cut", 100, 90.0)), {75: 4.0, 105: 5.0, 140: 7.0}, [75]),
    "the loop at 130 left on the part 120 to 160, 12 m typed on the part 60 to 120, cut at 80": (
        (("cut", 100, CUT), ("type", 100, 50.0), ("cut", 100, 60.0), ("place", 130, 7.0), ("cut", 100, 120.0),
         ("type", 100, 12.0), ("cut", 100, 80.0)), {70: 0.0, 100: 12.0, 140: 7.0}, [100]),
    "a loop where the new part meets the part that keeps C-1, 30 m typed on the new part, cut at 60": (
        (("cut", 100, CUT), ("place", CUT, 7.0, 100), ("type", 100, 30.0), ("cut", 100, 60.0)),
        {30: 20.0, 100: 12.0}, []),
}


@pytest.mark.parametrize("case", list(_MOVED))
def test_a_loop_a_later_cut_left_on_another_part_counts_for_that_part_when_the_part_it_names_is_cut_again(
        hooked, network, instance, case):
    """``_MOVED``. The loop at 130 still names the part 60 to 120 when that part is cut again, but lies on the part 120
    to 160, cut from it since, where the save moves it: the cut counts it for the part 120 to 160 alone, and shares
    out the total typed on the part 60 to 120 from its 5 m loop. The save gives the part 90 to 120 its loop, 5 m, and
    the part 60 to 90 the 4 m typed beyond it, which Validate's D4 reports, as that total is not its loops; with 12 m
    typed and the cut at 80, the part 80 to 120, which keeps the FiberQ ID of the part cut, keeps the 12 m, with D4.
    A loop where two parts meet lies as near the part it names as the part that keeps C-1, and counts for the part
    it names, as the save leaves it there: the part 60 to 160 keeps its loops, 12 m. Before, the cut counted the loop
    at 130 for the part 60 to 120 too, 12 m of loops, more than the 9 m typed, and the save gave the part 60 to 90 0 m
    and the part 90 to 120 5 m, with no finding: the 4 m typed beyond the loop were gone; with 12 m typed, the part
    80 to 120 5 m. (Mutant: a loop that names the part counted where it lies nearest of all the cable's parts, a tie
    going to the part that keeps C-1, fails the loop where two parts meet: 17 m.)"""
    steps, checks, reported = _MOVED[case]
    _walk(hooked, network, steps)
    totals = {x: network.parts()[_part_at(network, x)["fiberq_uuid"]][1] for x in checks}
    assert totals == pytest.approx(checks), _totals_along(network)
    found = sorted(fid for _rule, _layer, fid, _message in _findings(instance, "D4"))
    assert found == sorted(_part_at(network, x).id() for x in reported), _totals_along(network)


@pytest.mark.parametrize("then", ["save", "discard"])
@pytest.mark.parametrize("mode", ["disabled", "auto"])
def test_the_slack_total_fiberq_wrote_on_a_cut_part_is_kept_as_its_column_holds_it_until_the_save(
        qgis_app, tmp_path, mode, then):
    """cut_links.note_fiberq_total, as FiberQ's slack tools call it once they wrote 7.5 m as a cable's slack total
    into an integer column, in the session open on its layer: for a part of a cut cable waiting for its save, the
    family keeps the figure as the column holds it, 7.5 in an edit buffer, which rounds it at the save, and 8 in an
    automatic transaction group (``autoTransaction`` on QGIS 3.22), which writes it at once; for another cable,
    nothing. The save forgets the figure, and a discard takes the family with it. (New API: note_fiberq_total and
    Family.retotals. Mutants: no figure kept fails all four; the figure read from the data source, as saved, fails
    the edit buffer; one kept through the save fails the saves.)"""
    from fiberq.core.cut_links import PendingCuts, note_fiberq_total

    project = QgsProject()
    if mode == "auto":
        if hasattr(project, "setTransactionMode"):
            from qgis.core import Qgis
            project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
        else:
            project.setAutoTransaction(True)
    path = str(tmp_path / "integer.gpkg")
    _table(path, "Cables", "LineString", "field=slack_m:integer&field=fiberq_uuid:string",
           [(_line(0.0, 100.0), {"slack_m": 65, "fiberq_uuid": "u-a"}),
            (_line(0.0, 100.0, y=50.0), {"slack_m": 0, "fiberq_uuid": "u-b"})])
    cables = _open(project, path, "Cables", "Cables")
    queue = PendingCuts(project=project)
    try:
        assert cables.startEditing()
        queue.add(cables, "u-a", "u-c", None, True, QgsPointXY(X, Y), QgsCoordinateReferenceSystem("EPSG:3857"),
                  named=[])
        family = queue.family_of(cables, "u-a")
        for feature in list(cables.getFeatures()):
            feature["slack_m"] = 7.5
            assert cables.updateFeature(feature)
            note_fiberq_total(cables, feature.id(), feature["fiberq_uuid"], "slack_m")
        assert family.retotals == {"u-a": 7.5 if mode == "disabled" else 8.0}
        if then == "save":
            assert cables.commitChanges(), cables.commitErrors()
            assert family.retotals == {}
        else:
            assert cables.rollBack()
            assert queue.family_of(cables, "u-a") is None
    finally:
        queue.detach()
        if cables.isEditable():
            cables.rollBack()
        project.removeAllMapLayers()


@pytest.mark.parametrize("stored, remainder", [(65.0, 0.0), (80.0, 15.0)])
def test_terminal_slacks_generated_on_both_parts_before_the_save_count_on_the_part_they_lie_on(
        hooked, instance, tmp_path, stored, remainder):
    """Cut, Generate terminal slacks on both parts, save: each part's slack total is the loops along it, its 20 m
    terminal loops included, plus, on the part that keeps C-1, the metres typed beyond C-1's loops. With none,
    Validate's D4 finds nothing (before, the part that keeps C-1 counted the loops along the new part too); with
    15 m typed, D4 reports that part alone, as it reported C-1 before the cut."""
    network = Network(instance, str(tmp_path / "network.gpkg"), stored=stored)
    assert _cut(_tool(hooked), network.cables, CUT)
    new_temp = next(f.id() for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
    network.cables.selectByIds([1, new_temp])
    hooked.slack_manager.generate_terminal_slack_for_selected()
    _save(network.cables)
    _settle()

    new_uuid, _new_fid = network.new_part()
    saved = network.on_disk("Optical_slack", ("duzina_m", "cable_uuid"))
    shapes = {f["fiberq_uuid"]: f.geometry() for f in network.cables.getFeatures()}
    along = {"u-c1": 0.0, new_uuid: 0.0}
    for loop in network.slack.getFeatures():
        metres, cable = saved[loop["fiberq_uuid"]]
        distances = {uuid: shape.distance(loop.geometry()) for uuid, shape in shapes.items()}
        assert distances[cable] <= min(distances.values()) + 1e-9, (
            "%s names a part it does not lie along" % loop["fiberq_uuid"], cable, distances)
        along[cable] += metres
    assert len(saved) == 8 and along == pytest.approx({"u-c1": 80.0, new_uuid: 65.0}), (
        "premise: a 20 m terminal loop at each end of each part", saved)
    parts = network.parts()
    assert parts["u-c1"][1] == pytest.approx(along["u-c1"] + remainder)
    assert parts[new_uuid][1] == pytest.approx(along[new_uuid])
    found = [(rule, fid) for rule, _layer, fid, _message in _findings(instance, "B3", "D4")]
    assert found == ([("D4", 1)] if remainder else []), found


@pytest.mark.parametrize("stored, typed, lengthened, totals", [
    (100.0, None, False, (75.0, 25.0)),
    (65.0, ("root", 100.0), False, (100.0, 25.0)),
    (65.0, ("new", 50.0), False, (40.0, 50.0)),
    (65.0, ("root", 0.0), False, (0.0, 25.0)),
    (65.0, None, True, (60.0, 25.0)),
    (65.0, ("new", 0.0), False, (40.0, 25.0)),
    (65.0, ("root", 65.0), False, (40.0, 25.0)),
], ids=["35 m typed before the cut", "100 m typed on the root", "50 m typed on the new part", "0 m typed on the root",
        "a loop lengthened, unsaved", "0 m typed on the new part, its loops", "65 m typed on the root, its loops"])
def test_a_slack_total_typed_after_the_cut_is_kept_at_the_save(
        hooked, instance, tmp_path, stored, typed, lengthened, totals):
    """Cut, then a slack total typed on one part before the save: the save keeps it, and the other part's total is
    its loops. A total the cut left is counted again at the save from the loops each part has then: the root's
    loops plus the metres typed beyond them before the cut (mutant: without those metres); with the loop s-250
    lengthened from 30 to 50 m in the slack layer's edit buffer, unsaved, the root counts it as the pass writes
    it, before the slack layer's save counts again (mutant: a total that reads otherwise than the loops naming the
    part before the move is kept). A total typed that is the sum of the loops naming the part until the save, 0 m
    on the new part or C-1's 65 m on the root, is counted again too, as the figure FiberQ's slack tools write
    (mutant: a total that reads as those loops is kept). Before, the save counted every total again: the typed
    100, 50 and 0 m became 40, 25 and 40 m."""
    network = Network(instance, str(tmp_path / "network.gpkg"), stored=stored)
    assert _cut(_tool(hooked), network.cables, CUT)
    if typed is not None:
        part, metres = typed
        fid = 1 if part == "root" else next(
            f.id() for f in network.cables.getFeatures() if f["fiberq_uuid"] not in ("u-c1", "u-c2"))
        assert network.cables.changeAttributeValue(fid, network.cables.fields().indexOf("slack_m"), metres)
    if lengthened:
        loop = next(f for f in network.slack.getFeatures() if f["fiberq_uuid"] == "s-250")
        assert network.slack.startEditing()
        assert network.slack.changeAttributeValue(loop.id(), network.slack.fields().indexOf("duzina_m"), 50.0)
    _save(network.cables)
    _settle()
    new_uuid, new_fid = network.new_part()
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx(totals)
    if lengthened:
        _save(network.slack)
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}


@pytest.mark.parametrize("then", ["pass", "close"])
def test_a_break_is_measured_again_in_the_crs_the_cut_was_made_in(hooked, network, instance, then):
    """The project's CRS switched to EPSG:4326 between the cut and the save: the break on the part that keeps C-1
    is measured again in EPSG:3857, the CRS of the click, by the pass after the save and by the one when the project
    closes alike (the distance read in EPSG:4326 would take the map units for degrees)."""
    assert _cut(_tool(hooked), network.cables, CUT)
    expected = _metres(_line(CUT, 200.0, 300.0), instance)
    geographic = QgsCoordinateReferenceSystem("EPSG:4326")
    instance.setCrs(geographic)
    hooked.iface.mapCanvas().setDestinationCrs(geographic)
    _save(network.cables)
    if then == "close":
        instance.clear()
    _settle()
    breaks = network.breaks_saved()
    assert breaks["b-300"][:2] == (1, "u-c1")
    assert breaks["b-300"][2] == pytest.approx(expected, abs=1e-3)


def _place_slack(plugin, network, x, metres=20.0, cable=None):
    """FiberQ's Place slack on C-1, or on its part ``cable``, at ``x`` map units from its start, as a click there
    places it."""
    from fiberq.tools.slack_tool import SlackPlaceTool
    from fiberq.utils.errors import OperationErrors

    tool = SlackPlaceTool.__new__(SlackPlaceTool)
    tool.iface = plugin.iface
    tool.plugin = plugin
    tool.canvas = None
    tool.params = {"tip": "Terminal", "duzina_m": metres, "lokacija": "Objekat"}
    cable = cable if cable is not None else network.cables.getFeature(1)
    place = QgsPointXY(X + x, Y)
    tool._resolve = lambda point: (network.cables, cable, "od", place)
    tool._nearest_node = lambda point: (None, None, None)
    with OperationErrors("Place slack", plugin.iface) as errors:
        tool._place_slack(place, errors)
    assert errors.problems == []


@pytest.mark.parametrize("case", ["feature gone", "key held"])
def test_pass_through_elements_that_stay_on_the_part_that_kept_the_cable_are_named_in_the_log(
        hooked, instance, tmp_path, case):
    """A pass-through element whose feature is gone, or one along the new part when the part's key already holds
    a record (left from an earlier project), stays in the record of the part that kept C-1, and one WARNING line
    names it with the reason. Before, nothing was logged."""
    network = Network(instance, str(tmp_path / "network.gpkg"))
    latent = network.entry(LATENT)
    if case == "feature gone":
        latent["cables"]["%s:1" % network.cables.id()]["elements"].insert(0, {
            "layer_id": network.poles.id(), "fid": 99, "element_uuid": "p-gone", "latent": True})
    else:
        latent["cables"]["%s:3" % network.cables.id()] = {"elements": [
            {"layer_id": network.poles.id(), "fid": 98, "element_uuid": "p-stale", "latent": True}]}
    instance.writeEntry(SCOPE, LATENT, json.dumps(latent))
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), network.cables, CUT)
        _save(network.cables)
        _settle()

    _new_uuid, new_fid = network.new_part()
    assert new_fid == 3, "premise: the new part is saved as feature 3"
    records = network.entry(LATENT)["cables"]
    kept = [e["element_uuid"] for e in records["%s:1" % network.cables.id()]["elements"]]
    if case == "feature gone":
        assert kept == ["p-gone", "p-300"]
        reason = "p-gone (its feature was not found)"
    else:
        assert kept == ["p-50", "p-300"]
        reason = "p-50 (the part it lies along, feature 3, has a record of its own)"
    said = "Underground cables: 1 pass-through element(s) of the cut cable u-c1 stay on the part that kept it: %s"
    assert [line for line in lines if "pass-through element" in line] == [said % reason]


@pytest.mark.parametrize("case", ["split", "feature gone", "key held", "root's key held"])
def test_a_record_set_aside_for_a_cable_that_came_back_is_split_where_it_is(hooked, instance, tmp_path, case):
    """C-1's pass-through record is set aside under its FiberQ ID, as a heal leaves the record of a cable that was
    gone, and C-1 holds that ID again, as when it is pasted back. The cut splits the record where it is: p-50, along
    the new part, goes to a record of the new part's own, and p-300 stays set aside, where C-1 finds it, until the
    next Project > Save puts it under C-1's key. An element whose feature is gone, or one along the new part when
    the part's key holds a record already, stays set aside, and one WARNING line names it. A record under C-1's key
    keeping the FiberQ ID of a cable that is gone is left where it is, and the save sets it aside in its turn.
    Before, the cut left the set-aside record whole and logged nothing (mutants: the set-aside record not read,
    and its split not written back)."""
    network = Network(instance, str(tmp_path / "network.gpkg"))
    latent = network.entry(LATENT)
    key, new_key = "%s:1" % network.cables.id(), "%s:3" % network.cables.id()
    aside = latent["cables"].pop(key)
    stale = {"elements": [{"layer_id": network.poles.id(), "fid": 98, "element_uuid": "p-stale", "latent": True}]}
    if case == "feature gone":
        aside["elements"].insert(0, {"layer_id": network.poles.id(), "fid": 99, "element_uuid": "p-gone",
                                     "latent": True})
    elif case == "key held":
        latent["cables"][new_key] = stale
    elif case == "root's key held":
        latent["cables"][key] = dict(stale, cable_uuid="u-gone")
    latent["detached"] = {"u-c1": aside}
    instance.writeEntry(SCOPE, LATENT, json.dumps(latent))
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), network.cables, CUT)
        _save(network.cables)
        _settle()

    new_uuid, new_fid = network.new_part()
    assert new_fid == 3, "premise: the new part is saved as feature 3"

    def listed(record):
        return [element["element_uuid"] for element in record["elements"]]

    entry = network.entry(LATENT)
    stays = {"split": ["p-300"], "feature gone": ["p-gone", "p-300"], "key held": ["p-50", "p-300"],
             "root's key held": ["p-300"]}[case]
    assert listed(entry["detached"]["u-c1"]) == stays
    if case == "root's key held":
        assert entry["cables"][key] == dict(stale, cable_uuid="u-gone")
    if case == "key held":
        assert entry["cables"][new_key] == stale
    else:
        assert listed(entry["cables"][new_key]) == ["p-50"] and entry["cables"][new_key]["cable_uuid"] == new_uuid
    reason = {"feature gone": "p-gone (its feature was not found)",
              "key held": "p-50 (the part it lies along, feature 3, has a record of its own)"}.get(case)
    said = "Underground cables: 1 pass-through element(s) of the cut cable u-c1 stay on the part that kept it: %s"
    assert [line for line in lines if "pass-through element" in line] == ([said % reason] if reason else [])
    if case in ("split", "root's key held"):
        assert instance.write(str(tmp_path / "network.qgs"))
        entry = network.entry(LATENT)
        assert listed(entry["cables"][key]) == ["p-300"] and entry["cables"][key]["cable_uuid"] == "u-c1"
        assert entry.get("detached", {}) == ({"u-gone": dict(stale, cable_uuid="u-gone")}
                                             if case == "root's key held" else {})


TB_ROWS = (("TB 2", "u-tb2", 50.0, 201.0), ("TB 3a", "u-tb3a", 20.0, 301.0), ("TB 3b", "u-tb3b", 80.0, 301.0))


def _cables_and_boxes(project):
    """Memory cables C-1 to C-4 (u-c1 to u-c4), 100 map units each along y = 100 n, numbered 1 to 4, and terminal
    boxes beside them: TB 2 by C-2, TB 3a and TB 3b by C-3, 20 and 80 map units from its start."""
    cables = QgsVectorLayer("LineString?crs=EPSG:3857&" + CABLE_FIELDS, "Underground cables", "memory")
    assert cables.dataProvider().addFeatures([
        _feature(cables, _line(0.0, 100.0, y=100.0 * n), naziv="C-%d" % n, od="", do="", duzina_m=72.8, slack_m=0.0,
                 total_len_m=72.8, fiberq_uuid="u-c%d" % n) for n in (1, 2, 3, 4)])[0]
    boxes = QgsVectorLayer("Point?crs=EPSG:3857&" + POLE_FIELDS, "TB", "memory")
    assert boxes.dataProvider().addFeatures([_feature(boxes, _point(x, y), naziv=naziv, fiberq_uuid=value)
                                             for naziv, value, x, y in TB_ROWS])[0]
    project.addMapLayers([cables, boxes])
    return cables


def _with_windows(plugin):
    """The plugin with what the pass-through windows read through it: its data, relations and cable managers."""
    from fiberq.core.cable_manager import CableManager
    from fiberq.core.data_manager import DataManager
    from fiberq.core.relations_manager import RelationsManager

    plugin.data_manager = DataManager(plugin.iface, plugin)
    plugin.relations_manager = RelationsManager(plugin.data_manager)
    plugin.cable_manager = CableManager(plugin.iface, None, plugin.data_manager, None)
    return plugin


def _window(plugin, cables, feature, marks=(), save=False):
    """Latent elements - editing of ``feature``, opened as the list's Edit button opens it: ``{box: 'YES' or 'NO'}``
    as it shows them, then the boxes ``marks`` toggled and Save, when ``save``."""
    from fiberq.dialogs.latent_dialog import CablePitstopsDialog

    dialog = CablePitstopsDialog(plugin, cables, feature, {"layer_id": cables.id(), "fid": feature.id(),
                                                           "fiberq_uuid": feature["fiberq_uuid"]},
                                 plugin._load_latent())
    shown = {dialog.tbl.item(row, 1).text(): dialog.tbl.item(row, 2).text() for row in range(dialog.tbl.rowCount())}
    for row in range(dialog.tbl.rowCount()):
        if dialog.tbl.item(row, 1).text() in marks:
            dialog._toggle_row(dialog.tbl.item(row, 2))
    if save:
        dialog._on_save()
        assert dialog.result() == dialog.DialogCode.Accepted, "the window saved"
    return shown


def _by(cables, value):
    (found,) = [feature for feature in cables.getFeatures() if feature["fiberq_uuid"] == value]
    return found


def _the_cables(project, name="Underground cables"):
    (layer,) = [layer for layer in project.mapLayers().values() if layer.name() == name]
    return layer


def _delete(cables, value):
    """Cable ``value`` deleted with QGIS's own tools, and saved."""
    assert cables.startEditing() and cables.deleteFeature(_by(cables, value).id())
    _save(cables)


def _save_all(plugin, path, monkeypatch):
    """FiberQ's Save all into the GeoPackage ``path``: every layer written there and read from it, numbered again."""
    from fiberq.core import export_manager

    monkeypatch.setattr(export_manager.QFileDialog, "getSaveFileName",
                        staticmethod(lambda *args, **kwargs: (str(path), "")))
    export_manager.ExportManager(plugin.iface).save_all_layers_to_gpkg()


def _cut_c3_at_40(plugin, cables):
    """Cut infrastructure, as a click 40 map units along C-3 cuts it: the 60 map unit part keeps C-3, TB 3a lies
    along the new part. The cut saved; the new part, as saved."""
    assert cables.startEditing()
    tool = _tool(plugin)
    assert tool._split_feature_at_point(cables, _by(cables, "u-c3"), QgsPointXY(X + 40.0, Y + 300.0))
    _save(cables)
    _settle()
    parts = [feature for feature in cables.getFeatures() if feature["naziv"] == "C-3"]
    (new,) = [feature for feature in parts if feature["fiberq_uuid"] != "u-c3"]
    return new


def _marks_after_the_cut(plugin, instance, cables, new, tmp_path):
    """What the user sees once the cut is saved and the project saved: each part's window, the bundle's stops."""
    from fiberq.core.interchange_bundle import InterchangeBundleWriter

    assert instance.write(str(tmp_path / "project.qgs"))
    shown = {"new": _window(plugin, cables, new), "kept": _window(plugin, cables, _by(cables, "u-c3"))}
    path = tmp_path / "bundle.gpkg"
    layers = [layer for layer in instance.mapLayers().values() if isinstance(layer, QgsVectorLayer)]
    result = InterchangeBundleWriter(instance).write(str(path), layers=layers)
    assert result.ok, result.errors
    with contextlib.closing(sqlite3.connect(str(path))) as db:
        stops = sorted(db.execute("SELECT cable_uuid, element_uuid, is_latent FROM fq_path_stop").fetchall())
    return shown, stops


def test_a_cable_pasted_back_with_its_id_and_cut_before_a_project_save_keeps_its_marks_on_each_part(
        hooked, instance, tmp_path):
    """TB 3a and TB 3b are marked on C-3 in its window, and the project is saved. C-3 is copied, deleted and saved,
    the cables are moved into a GeoPackage, as Make Permanent moves them, numbering them again (C-4 takes C-3's
    number), and a Project > Save sets C-3's record aside. C-3 is pasted back with its FiberQ ID, as QGIS's Paste
    Features pastes it, saved, and cut 40 map units along before any Project > Save. The new part's record holds
    TB 3a, its window shows it marked, and the bundle names the new part at TB 3a and C-3 at TB 3b. Before, the cut
    left the set-aside record whole: the Project > Save put both marks on the part that kept C-3, the new part's
    window showed TB 3a unmarked, and the bundle named C-3 at both."""
    plugin = _with_windows(hooked)
    cables = _cables_and_boxes(instance)
    _window(plugin, cables, _by(cables, "u-c3"), marks=("TB 3a", "TB 3b"), save=True)
    assert instance.write(str(tmp_path / "project.qgs"))
    c3 = _by(cables, "u-c3")
    clip = (QgsGeometry(c3.geometry()), {name: c3[name] for name in cables.fields().names()})
    _delete(cables, "u-c3")
    path = str(tmp_path / "moved.gpkg")
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = "Underground_cables"
    written = QgsVectorFileWriter.writeAsVectorFormatV3(cables, path, QgsCoordinateTransformContext(), options)
    assert written[0] == QgsVectorFileWriter.WriterError.NoError, written
    cables.setDataSource("%s|layername=Underground_cables" % path, cables.name(), "ogr")
    assert _by(cables, "u-c4").id() == 3, "premise: C-4 takes C-3's number"
    assert instance.write(str(tmp_path / "project.qgs"))
    assert set(json.loads(instance.readEntry(SCOPE, LATENT, "")[0])["detached"]) == {"u-c3"}, \
        "premise: C-3's record is set aside"
    assert cables.startEditing()
    fields = cables.fields()
    made = QgsVectorLayerUtils.createFeatures(cables, [QgsVectorLayerUtils.QgsFeatureData(
        clip[0], {fields.indexOf(name): value for name, value in clip[1].items() if fields.indexOf(name) >= 0})],
        cables.createExpressionContext())
    cables.beginEditCommand("Features pasted")
    assert cables.addFeatures(made)
    cables.endEditCommand()
    _save(cables)
    assert _by(cables, "u-c3"), "premise: C-3 is back with its FiberQ ID"

    new = _cut_c3_at_40(hooked, cables)
    latent = json.loads(instance.readEntry(SCOPE, LATENT, "")[0])
    record = latent["cables"].get("%s:%d" % (cables.id(), new.id()))
    assert record is not None, "the new part has no pass-through record of its own: %s" % latent
    assert [(element["element_uuid"], element["latent"]) for element in record["elements"]] == [("u-tb3a", True)]
    assert record["cable_uuid"] == new["fiberq_uuid"]
    shown, stops = _marks_after_the_cut(plugin, instance, cables, new, tmp_path)
    assert shown == {"new": {"TB 3a": "YES"}, "kept": {"TB 3b": "YES"}}
    assert stops == [(new["fiberq_uuid"], "u-tb3a", 1), ("u-c3", "u-tb3b", 1)]


def test_a_cable_layer_renamed_while_save_all_numbers_it_again_keeps_its_records_and_the_cut_splits_them(
        hooked, instance, tmp_path, monkeypatch):
    """TB 2 is marked on C-2 and TB 3a and TB 3b on C-3, in their windows, and the project is saved. The cable
    layer is renamed, so FiberQ does not read it as a cable layer; C-2 is deleted, Save all numbers the cables
    again (C-3 takes C-2's number, C-4 C-3's), and the project is saved. C-3's record is not set aside: FiberQ
    does not know which cables a layer it does not read holds. The name is put back, and C-3 is cut 40 map units
    along. The new part's record holds TB 3a, its window shows it marked, and the bundle names the new part at TB 3a
    and C-3 at TB 3b. Before, Save all under the other name set C-3's record aside, and the cut left it whole: the
    new part's window showed TB 3a unmarked, and the bundle named C-3 at both (mutant: a key of a layer FiberQ does
    not read as a cable layer judged as any)."""
    plugin = _with_windows(hooked)
    cables = _cables_and_boxes(instance)
    _window(plugin, cables, _by(cables, "u-c2"), marks=("TB 2",), save=True)
    _window(plugin, cables, _by(cables, "u-c3"), marks=("TB 3a", "TB 3b"), save=True)
    assert instance.write(str(tmp_path / "project.qgs"))
    cables.setName("Cables renamed")
    _delete(cables, "u-c2")
    _save_all(hooked, tmp_path / "saved.gpkg", monkeypatch)
    cables = _the_cables(instance, "Cables renamed")
    assert [_by(cables, value).id() for value in ("u-c1", "u-c3", "u-c4")] == [1, 2, 3], "premise: numbered again"
    assert instance.write(str(tmp_path / "project.qgs"))
    latent = json.loads(instance.readEntry(SCOPE, LATENT, "")[0])
    assert "u-c3" not in latent.get("detached", {}), "C-3's record was set aside while its layer was renamed"
    cables.setName("Underground cables")

    new = _cut_c3_at_40(hooked, cables)
    latent = json.loads(instance.readEntry(SCOPE, LATENT, "")[0])
    record = latent["cables"].get("%s:%d" % (cables.id(), new.id()))
    assert record is not None, "the new part has no pass-through record of its own: %s" % latent
    assert [(element["element_uuid"], element["latent"]) for element in record["elements"]] == [("u-tb3a", True)]
    assert record["cable_uuid"] == new["fiberq_uuid"]
    shown, stops = _marks_after_the_cut(plugin, instance, cables, new, tmp_path)
    assert shown == {"new": {"TB 3a": "YES"}, "kept": {"TB 3b": "YES"}}
    assert stops == [(new["fiberq_uuid"], "u-tb3a", 1), ("u-c3", "u-tb3b", 1)]


def test_fiberq_redo_of_a_loop_placed_beyond_the_cut_names_the_part_it_lies_on(hooked, network, instance):
    """Place slack puts a 20 m loop at C-1's start, the cut leaves it on the new part, and the save moves it there.
    FiberQ's Undo of the placement then deletes it, and its Redo puts it back naming the new part by its layer,
    feature number and FiberQ ID: only the new part's slack total counts it, and Validate finds nothing for B3 or
    D4 (mutant: FiberQ Undo is not told of the move, and the Redo puts the loop back on the part that keeps C-1,
    80 map units away from it)."""
    _place_slack(hooked, network, 10.0)
    placed = next(f["fiberq_uuid"] for f in network.slack.getFeatures()
                  if f["fiberq_uuid"] not in ("s-0", "s-100", "s-250", "s-400"))
    assert network.parts()["u-c1"][1] == pytest.approx(85.0), "premise: Place slack re-totals C-1"
    assert network.cables.startEditing()
    assert _cut(_tool(hooked), network.cables, CUT)
    _save(network.cables)
    _settle()
    new_uuid, new_fid = network.new_part()
    new = network.link(new_fid, new_uuid)
    assert network.loops()[placed] == new

    assert hooked.undo_manager.undo() is True
    assert placed not in network.loops()
    assert hooked.undo_manager.redo() is True

    assert network.loops()[placed] == new
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((40.0, 45.0))
    assert _findings(instance, "B3", "D4") == []


def test_with_no_slack_layer_the_cut_adds_none_and_keeps_the_totals_it_set(hooked, instance, tmp_path):
    """A project with no slack layer: the break along the new part follows it at the save, no layer or column is
    added, and both parts keep the slack totals the cut gave them, all 65 m on the part that keeps C-1."""
    network = Network(instance, str(tmp_path / "network.gpkg"), slack=False)
    layers = sorted(layer.name() for layer in instance.mapLayers().values())
    columns = {layer.name(): layer.fields().names() for layer in instance.mapLayers().values()}
    assert _cut(_tool(hooked), network.cables, CUT)
    _save(network.cables)
    _settle()
    new_uuid, new_fid = network.new_part()
    assert network.breaks_saved()["b-50"][:2] == (new_fid, new_uuid)
    assert sorted(layer.name() for layer in instance.mapLayers().values()) == layers
    assert {layer.name(): layer.fields().names() for layer in instance.mapLayers().values()} == columns
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((65.0, 0.0))


def _links_file(project, path, cables, slack_name="Optical slack", cable_uuid=True):
    """Another GeoPackage holding a slack layer named ``slack_name`` and a Fiber break layer whose loops and breaks
    name C-1 of ``cables`` as Network's do, by the layer id, feature number 1 and (with ``cable_uuid``) the FiberQ
    ID: what a copy of the project's layers holds, or the Preview Map's layers sent to the project."""
    uuid_field = "&field=cable_uuid:string"
    slack_fields = SLACK_FIELDS if cable_uuid else SLACK_FIELDS.replace(uuid_field, "")
    break_fields = BREAK_FIELDS if cable_uuid else BREAK_FIELDS.replace(uuid_field, "")
    link = {"cable_layer_id": cables.id(), "cable_fid": 1}
    if cable_uuid:
        link["cable_uuid"] = "u-c1"
    _table(path, "Optical_slack", "Point", slack_fields, [
        (_point(x, 2.0), dict(link, tip="Terminal", duzina_m=metres, lokacija="Objekat", strana="od",
                              fiberq_uuid="s-%d" % x)) for x, metres in LOOPS])
    _table(path, "Fiber_break", "Point", break_fields, [
        (_point(x, 1.0), dict(link, naziv="Fiber break", distance_m=_metres(_line(0.0, x), project),
                              fiberq_uuid="b-%d" % x)) for x in BREAKS])
    return _open(project, path, "Optical_slack", slack_name), _open(project, path, "Fiber_break", "Fiber break")


def _rows_on_disk(path):
    """``{table: {fiberq_uuid: (the reference and distance columns)}}`` of the GeoPackage at ``path``."""
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        out = {}
        for table in ("Optical_slack", "Fiber_break"):
            columns = [row[1] for row in db.execute('PRAGMA table_info("%s")' % table)]
            wanted = [c for c in ("cable_layer_id", "cable_fid", "cable_uuid", "distance_m") if c in columns]
            out[table] = {row[0]: tuple(row[1:]) for row in db.execute(
                'SELECT fiberq_uuid, %s FROM "%s"' % (", ".join('"%s"' % c for c in wanted), table))}
        return out


@pytest.mark.parametrize("copy", ["full", "preview", "preview without cable_uuid", "read-only"])
def test_the_loops_and_breaks_of_a_copy_in_another_data_source_are_left_as_they_are(
        hooked, network, instance, tmp_path, copy):
    """A copy of the project's layers in another GeoPackage, its loops and breaks naming C-1 by the project's own
    cable layer, feature number and FiberQ ID: the cables and their slack and break layers (as a copy of the
    project holds them), the slack layer under its older name 'Optical slacks' and the Fiber break layer alone (as
    the Preview Map sends its database's layers to the project), with or without a cable_uuid column, or read-only.
    The save moves the project's own loops and breaks and leaves the copy's as they are: no session is opened on
    it, nothing is said about it, and Validate's D4 finds nothing. Before, the pass rewrote the copy's rows to the
    new part, blanked their cable_uuid and measured its breaks again, so D4 reported the copy's C-1; on a read-only
    copy it said the layer would not start editing."""
    path = str(tmp_path / "copy.gpkg")
    started = []
    if copy == "full":
        c1 = _line(0.0, 200.0, 400.0)
        _table(path, "Underground_cables", "LineString", CABLE_FIELDS, [
            (c1, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": _metres(c1, instance), "slack_m": 65.0,
                  "total_len_m": _metres(c1, instance) + 65.0, "fiberq_uuid": "u-c1"})])
        _open(instance, path, "Underground_cables", "Underground cables")
    layers = _links_file(instance, path, network.cables, "Optical slack" if copy in ("full", "read-only")
                         else "Optical slacks", cable_uuid=copy != "preview without cable_uuid")
    for layer in layers:
        layer.setReadOnly(copy == "read-only")
        layer.editingStarted.connect(lambda name=layer.name(): started.append(name))
    before = _rows_on_disk(path)
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), network.cables, CUT)
        _save(network.cables)
        _settle()

    assert _rows_on_disk(path) == before
    assert started == []
    new_uuid, new_fid = network.new_part()
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    assert {key: row[:2] for key, row in network.breaks_saved().items()} == {"b-50": new[1:], "b-300": root[1:]}
    assert lines == []
    assert (_said(hooked, "pushWarning"), _said(hooked, "pushCritical")) == ([], [])
    assert _findings(instance, "D4") == []


def test_a_cable_only_a_copy_s_loops_and_breaks_name_is_cut_without_the_promise_that_they_follow(
        hooked, instance, tmp_path):
    """C-1 with no loop, break, relation or pass-through record of its own, and a copy of the slack and break layers
    in another GeoPackage whose rows name it: the cut is not queued, and its message promises nothing at the save
    (before, the copy's rows queued it and the message said they would follow the two parts)."""
    network = Network(instance, str(tmp_path / "network.gpkg"), loops=())
    assert network.breaks.dataProvider().deleteFeatures([f.id() for f in network.breaks.getFeatures()])
    for key in (RELATIONS, LATENT):
        assert instance.removeEntry(SCOPE, key)
    _links_file(instance, str(tmp_path / "copy.gpkg"), network.cables)
    assert _cut(_tool(hooked), network.cables, CUT)
    assert hooked.pending_cuts().family_of(network.cables, "u-c1") is None
    said = _said(hooked, "pushSuccess")
    assert len(said) == 1 and "follow the two parts" not in said[0], said


def test_with_no_link_layer_beside_the_cable_layer_only_the_tools_layers_change_and_the_log_names_the_others(
        hooked, instance, tmp_path):
    """C-1 in a GeoPackage of its own, its loops and breaks in two others, each with a slack and a Fiber break layer
    naming it: the move changes the layers the slack and fibre break tools write to, as the slack totals read the
    slack tools' layer, and leaves the other two as they are, the log counting their rows (before, it rewrote all
    four)."""
    from fiberq.core.layer_manager import find_slack_layer

    path = str(tmp_path / "cables.gpkg")
    c1 = _line(0.0, 200.0, 400.0)
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS, [
        (c1, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": _metres(c1, instance), "slack_m": 65.0,
              "total_len_m": _metres(c1, instance) + 65.0, "fiberq_uuid": "u-c1"})])
    cables = _open(instance, path, "Underground_cables", "Underground cables")
    files = {str(tmp_path / name): _links_file(instance, str(tmp_path / name), cables)
             for name in ("links-a.gpkg", "links-b.gpkg")}
    slack_tool = find_slack_layer(instance)
    points = [layer for layer in instance.mapLayers().values()
              if layer.geometryType() == QgsWkbTypes.GeometryType.PointGeometry]
    break_tool = next(layer for layer in points if layer.name() in ("Prekid vlakna", "Fiber break"))
    before = {name: _rows_on_disk(name) for name in files}
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), cables, CUT)
        _save(cables)
        _settle()

    new = next(f.id() for f in cables.getFeatures() if f["fiberq_uuid"] != "u-c1")
    moved = {"Optical_slack": {"s-0": new, "s-100": new, "s-250": 1, "s-400": 1},
             "Fiber_break": {"b-50": new, "b-300": 1}}
    for name, (slack, breaks) in files.items():
        after = _rows_on_disk(name)
        for layer, table in ((slack, "Optical_slack"), (breaks, "Fiber_break")):
            if layer.id() in (slack_tool.id(), break_tool.id()):
                assert {key: row[1] for key, row in after[table].items()} == moved[table], (name, table)
            else:
                assert after[table] == before[name][table], (name, table)
    left = [line for line in lines if "still name the part that kept it" in line]
    assert len(left) == 2 and all(" 4 slack loop(s) or fibre break(s) " in line or " 2 slack loop(s) or fibre "
                                  "break(s) " in line for line in left), lines


def test_pasted_copies_of_the_tools_layers_are_not_logged_as_left_out(hooked, instance, tmp_path):
    """C-1 in a GeoPackage of its own, its loops and breaks in two others, and the slack and fibre break layers the
    tools write to copied and pasted with QGIS's Copy Layer and Paste Layer/Group: the copies read the tables the move
    changes, so the log counts the rows of the other GeoPackage's two layers only. Before, it counted the copies'
    rows as left out too: four lines."""
    from fiberq.core.layer_manager import find_slack_layer

    path = str(tmp_path / "cables.gpkg")
    c1 = _line(0.0, 200.0, 400.0)
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS, [
        (c1, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": _metres(c1, instance), "slack_m": 65.0,
              "total_len_m": _metres(c1, instance) + 65.0, "fiberq_uuid": "u-c1"})])
    cables = _open(instance, path, "Underground_cables", "Underground cables")
    for name in ("links-a.gpkg", "links-b.gpkg"):
        _links_file(instance, str(tmp_path / name), cables)
    points = [layer for layer in instance.mapLayers().values()
              if layer.geometryType() == QgsWkbTypes.GeometryType.PointGeometry]
    _paste_layer(instance, find_slack_layer(instance))
    _paste_layer(instance, next(layer for layer in points if layer.name() in ("Prekid vlakna", "Fiber break")))
    with _warnings_of_the_pass() as lines:
        assert _cut(_tool(hooked), cables, CUT)
        _save(cables)
        _settle()

    left = [line for line in lines if "still name the part that kept it" in line]
    assert len(left) == 2 and all(" 4 slack loop(s) or fibre break(s) " in line or " 2 slack loop(s) or fibre "
                                  "break(s) " in line for line in left), lines


#: C-2's slack loops, once a test names it, 2 map units off it: (map units from its start, metres, FiberQ ID); its
#: fibre break, 1 map unit off it; and the cut, which leaves the first 100 map units to a new part.
C2_LOOPS = ((20.0, 7.0, "s2-20"), (280.0, 3.0, "s2-280"))
C2_BREAK = (250.0, "b2-250")
C2_CUT = 100.0


def _name_c2(network, instance):
    """C-2 gets the loops and the break of ``C2_LOOPS`` and ``C2_BREAK``, saved: its slack total is their 10 m."""
    link = {"cable_layer_id": network.cables.id(), "cable_fid": 2, "cable_uuid": "u-c2"}
    assert network.slack.startEditing()
    for x, metres, uuid in C2_LOOPS:
        assert network.slack.addFeature(_feature(network.slack, _point(x, 502.0), tip="Terminal", duzina_m=metres,
                                                 lokacija="Objekat", strana="od", fiberq_uuid=uuid, **link))
    _save(network.slack)
    x, uuid = C2_BREAK
    assert network.breaks.startEditing()
    assert network.breaks.addFeature(_feature(network.breaks, _point(x, 501.0), naziv="Fiber break",
                                              distance_m=_metres(_line(0.0, x, y=500.0), instance), fiberq_uuid=uuid,
                                              **link))
    _save(network.breaks)
    _settle()
    assert network.parts()["u-c2"][1] == pytest.approx(10.0), "premise: C-2's slack total is its loops"


def _cut_both(tool, network):
    """C-1 cut at ``CUT`` and C-2 at ``C2_CUT``, in one edit session: ``{cable: (new part's FiberQ ID, fid)}`` once
    saved, read with ``_new_parts``."""
    assert _cut(tool, network.cables, CUT)
    assert tool._split_feature_at_point(network.cables, network.cables.getFeature(2), QgsPointXY(X + C2_CUT, Y + 500.0))


def _new_parts(network):
    """``{"C-1": (FiberQ ID, fid), "C-2": (FiberQ ID, fid)}`` of the parts the two cuts added, as saved."""
    found = {}
    for feature in network.cables.getFeatures():
        if feature["fiberq_uuid"] not in ("u-c1", "u-c2"):
            cable = "C-2" if feature.geometry().boundingBox().yMinimum() > Y + 400.0 else "C-1"
            assert cable not in found, "premise: one new part per cable"
            found[cable] = (feature["fiberq_uuid"], network.parts()[feature["fiberq_uuid"]][0])
    assert sorted(found) == ["C-1", "C-2"], found
    return found


def _sessions_of(*layers):
    """``{layer name: editingStarted count}``, counted from now on."""
    counts = dict.fromkeys((layer.name() for layer in layers), 0)
    for layer in layers:
        layer.editingStarted.connect(lambda name=layer.name(): counts.__setitem__(name, counts[name] + 1))
    return counts


def test_two_cut_cables_saved_together_move_their_rows_in_one_session_per_layer(hooked, network, instance):
    """C-1 and C-2 cut in one edit session and saved together. Once the save went through, one pass moves both
    cut cables' loops and breaks, each layer saved once: the slack layer and the fibre break layer each start
    editing once, where they started once per cut cable. Each part's loops and breaks name it, C-2's break on the
    part that keeps it is measured again from its cut, and each part's slack total is its own loops."""
    _name_c2(network, instance)
    tool = _tool(hooked)
    _cut_both(tool, network)
    sessions = _sessions_of(network.slack, network.breaks)
    _save(network.cables)
    _settle()

    new = _new_parts(network)
    (c1_uuid, c1_fid), (c2_uuid, c2_fid) = new["C-1"], new["C-2"]
    c1, c2 = network.link(c1_fid, c1_uuid), network.link(c2_fid, c2_uuid)
    root1, root2 = network.link(1, "u-c1"), network.link(2, "u-c2")
    assert network.loops() == {"s-0": c1, "s-100": c1, "s-250": root1, "s-400": root1, "s2-20": c2,
                               "s2-280": root2}
    breaks = network.breaks_saved()
    assert {key: row[:2] for key, row in breaks.items()} == {
        "b-50": (c1_fid, c1_uuid), "b-300": (1, "u-c1"), "b2-250": (2, "u-c2")}
    assert breaks["b2-250"][2] == pytest.approx(_metres(_line(C2_CUT, 250.0, y=500.0), instance), abs=1e-3)
    parts = network.parts()
    assert [parts[uuid][1] for uuid in ("u-c1", c1_uuid, "u-c2", c2_uuid)] == pytest.approx([40.0, 25.0, 3.0, 7.0])
    assert sessions == {"Optical slack": 1, "Fiber break": 1}, sessions
    assert _findings(instance, "B1", "B2", "B3", "D4") == []


def test_a_layer_that_refuses_one_cut_cable_s_rows_still_takes_the_other_s(hooked, network, instance, monkeypatch):
    """C-1 and C-2 cut and saved together, and the slack layer's GeoPackage refuses any change of C-2's loop at 20
    (a trigger), so the slack layer refuses the two cut cables' loops together. Each cut cable's are then written on
    their own: C-1's loops move and its parts are totalled; C-2's loops stay on the part that keeps it, with its
    totals as the cut set them, and the message names the slack layer once. Every break moves (mutant: no write of
    each cut cable's own after a refusal together)."""
    _name_c2(network, instance)
    with contextlib.closing(sqlite3.connect(network.path)) as db:
        db.execute("CREATE TRIGGER refuse_s2_20 BEFORE UPDATE ON \"Optical_slack\" WHEN OLD.fiberq_uuid = 's2-20' "
                   "BEGIN SELECT RAISE(ABORT, 'refused by the test'); END")
        db.commit()
    tool = _tool(hooked)
    _cut_both(tool, network)
    _save(network.cables)
    with _warnings_of_the_pass() as lines:
        _settle()

    new = _new_parts(network)
    (c1_uuid, c1_fid), c2_uuid = new["C-1"], new["C-2"][0]
    c1, root1, root2 = network.link(c1_fid, c1_uuid), network.link(1, "u-c1"), network.link(2, "u-c2")
    assert network.loops() == {"s-0": c1, "s-100": c1, "s-250": root1, "s-400": root1, "s2-20": root2,
                               "s2-280": root2}
    assert {key: row[:2] for key, row in network.breaks_saved().items()} == {
        "b-50": (c1_fid, c1_uuid), "b-300": (1, "u-c1"), "b2-250": (2, "u-c2")}
    parts = network.parts()
    assert [parts[uuid][1] for uuid in ("u-c1", c1_uuid)] == pytest.approx([40.0, 25.0])
    assert [parts[uuid][1] for uuid in ("u-c2", c2_uuid)] == pytest.approx([3.0, 7.0]), (
        "C-2's totals stay as the cut set them, not every loop's on the part that keeps it")
    assert [line for line in lines if "slack loops of the cut cable u-c2 did not follow" in line], lines
    said = _said(hooked, "pushWarning") + _said(hooked, "pushCritical")
    assert sum(text.count("Optical slack") for text in said) == 1, said


def test_an_error_writing_one_layer_still_tells_fiberq_undo_of_the_rows_another_layer_took(
        hooked, network, monkeypatch):
    """C-1 cut and saved, and the pass's write of the second layer it writes stops with an error: the first layer
    keeps the rows it took, FiberQ Undo is told of each of them, and the message bar says what failed (mutant:
    FiberQ Undo is told of the rows only once every layer is written)."""
    from fiberq.core import cut_links

    written, told = [], []
    real_write, real_relinked = cut_links._write, hooked.undo_manager.relinked

    def write(project, layer, *args, **kwargs):
        written.append(layer.name())
        if len(written) == 2:
            raise RuntimeError("the test's error")
        return real_write(project, layer, *args, **kwargs)

    monkeypatch.setattr(cut_links, "_write", write)
    monkeypatch.setattr(hooked.undo_manager, "relinked",
                        lambda layer_id, value, link: told.append(value) or real_relinked(layer_id, value, link))
    assert network.cables.startEditing()
    assert _cut(_tool(hooked), network.cables, CUT)
    _save(network.cables)
    _settle()

    assert len(written) == 2 and written[0] in ("Optical slack", "Fiber break"), written
    new_uuid, new_fid = network.new_part()
    new = network.link(new_fid, new_uuid)
    if written[0] == "Optical slack":
        took = {key: link for key, link in network.loops().items() if link == new}
    else:
        took = {key: row[:2] for key, row in network.breaks_saved().items() if row[:2] == (new_fid, new_uuid)}
    assert sorted(took) == (["s-0", "s-100"] if written[0] == "Optical slack" else ["b-50"]), took
    assert sorted(told) == sorted(took), told
    said = _said(hooked, "pushWarning") + _said(hooked, "pushCritical")
    assert [text for text in said if "the test's error" in text], said


def test_the_cut_reads_what_names_the_cable_once(hooked, network, monkeypatch):
    """C-2, which only R-1 names, cut: the project's relations and pass-through entries are read once, and the
    queued family takes what names the cable from that read, without reading the cable layer again (new API:
    PendingCuts.add's ``named``; mutant: the queue reads them again). Before, the queue read the entries and the
    cable layer once more for each cable it queued."""
    from fiberq.core import cut_links, link_entries

    reads = []
    real_read, real_parts = link_entries.read_entries, cut_links._parts
    monkeypatch.setattr(link_entries, "read_entries", lambda *a, **k: reads.append("entries") or real_read(*a, **k))
    monkeypatch.setattr(cut_links, "_parts", lambda *a, **k: reads.append("parts") or real_parts(*a, **k))
    assert _tool(hooked)._split_feature_at_point(network.cables, network.cables.getFeature(2),
                                                 QgsPointXY(X + C2_CUT, Y + 500.0))

    family = hooked.pending_cuts().family_of(network.cables, "u-c2")
    assert family is not None, "premise: R-1 names C-2, so its cut is queued"
    assert family.named == ["relations"]
    assert reads == ["entries"], reads


# ---------------------------------------------------------------------------
# Other features holding the cable's FiberQ ID
# ---------------------------------------------------------------------------

def _paste(layer, fid):
    """QGIS's Paste Features of the feature ``fid`` into its own layer, unsaved: its attributes by name, never the
    fid, in one edit command, named 'pasted'."""
    original = layer.getFeature(fid)
    copy = QgsFeature(layer.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for name in layer.fields().names():
        if name != "fid":
            copy.setAttribute(name, original[name])
    copy.setAttribute("naziv", "pasted")
    layer.beginEditCommand("Features pasted")
    assert layer.addFeature(copy)
    layer.endEditCommand()


def _new_part(network):
    """``(FiberQ ID, fid)`` of the part the cut added, as saved, a pasted copy of C-1 aside."""
    new = [(f["fiberq_uuid"], f.id()) for f in network.cables.getFeatures()
           if f["naziv"] == "C-1" and f["fiberq_uuid"] != "u-c1"]
    assert len(new) == 1, [(f["naziv"], f["fiberq_uuid"]) for f in network.cables.getFeatures()]
    return new[0]


def test_a_copy_of_the_cable_pasted_before_the_cut_keeps_neither_the_slack_nor_the_rows_on_one_part(
        hooked, network, instance):
    """QGIS's Paste Features of C-1 into its own layer, unsaved, then the cut at 160, then the save, which gives the
    copy a FiberQ ID of its own. The cut shares the slack out, 40 and 25, and says that the rows follow; once the
    save went through, the loops and the break along the new part name it, and Validate finds nothing for B1, B3
    or B4. The cut said that the ID was also used by the copy, kept all 65 m on the part that keeps C-1 and queued
    nothing, so the loops along the new part still named the other part."""
    assert network.cables.startEditing()
    _paste(network.cables, 1)
    assert _cut(_tool(hooked), network.cables, CUT)
    said = _said(hooked, "pushSuccess")
    assert len(said) == 1 and said[0].endswith(" follow the two parts."), (said, _said(hooked, "pushWarning"))
    assert hooked.pending_cuts().family_of(network.cables, "u-c1") is not None
    _save(network.cables)
    _settle()

    new_uuid, new_fid = _new_part(network)
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    assert {key: row[:2] for key, row in network.breaks_saved().items()} == {"b-50": new[1:], "b-300": root[1:]}
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((40.0, 25.0))
    pasted = [f["fiberq_uuid"] for f in network.cables.getFeatures() if f["naziv"] == "pasted"]
    assert len(pasted) == 1 and pasted[0] not in ("u-c1", new_uuid), pasted
    assert _findings(instance, "B1", "B3", "B4") == []


def test_a_new_part_cut_again_beside_a_pasted_copy_of_it_names_no_other_holder_and_its_loops_follow(
        hooked, network, instance):
    """C-1 cut at 160, the new part pasted, unsaved, and the new part cut again at 50: its FiberQ ID is bound to
    it, so the save gives the copy an ID of its own, and the second cut names no other holder and says that the
    rows follow. Once the save went through, each loop names the part it lies on and each part's slack total is
    its own loops: 40 m, 5 m on the new part's longer half, which keeps its ID, and 20 m on its first 50 map
    units. The second cut said that the copy held the ID too, and the new part's 25 m and both of its loops stayed
    on its longer half."""
    tool = _tool(hooked)
    assert _cut(tool, network.cables, CUT)
    new_fid = next(f.id() for f in network.cables.getFeatures() if f.id() < 0)
    new_uuid = network.cables.getFeature(new_fid)["fiberq_uuid"]
    _paste(network.cables, new_fid)
    assert _cut(tool, network.cables, 50.0, fid=new_fid)
    said = _said(hooked, "pushSuccess")
    assert len(said) == 2 and said[1].endswith(" follow the two parts."), (said, _said(hooked, "pushWarning"))
    _save(network.cables)
    _settle()

    parts = network.parts()
    pasted = [f["fiberq_uuid"] for f in network.cables.getFeatures() if f["naziv"] == "pasted"]
    assert len(parts) == 5 and len(pasted) == 1 and pasted[0] not in ("u-c1", new_uuid), parts
    first = next(uuid for uuid in parts if uuid not in ("u-c1", "u-c2", new_uuid, pasted[0]))
    links = {uuid: network.link(parts[uuid][0], uuid) for uuid in ("u-c1", new_uuid, first)}
    assert network.loops() == {"s-0": links[first], "s-100": links[new_uuid], "s-250": links["u-c1"],
                               "s-400": links["u-c1"]}
    assert (parts["u-c1"][1], parts[new_uuid][1], parts[first][1]) == pytest.approx((40.0, 5.0, 20.0))


def test_a_pole_holding_the_cable_s_fiberq_id_keeps_neither_the_slack_nor_the_rows_on_one_part(
        hooked, network, instance):
    """A saved pole holding C-1's FiberQ ID: a slack loop, a fibre break or a relation names a cable, never a pole,
    so the cut at 160 shares the slack out, 40 and 25, says that the rows follow, and once the save went through
    the loops along the new part name it. Validate still finds the pole and C-1 sharing the ID (B4). The cut said
    that the ID was also used by the pole and kept all 65 m on the part that keeps C-1."""
    pole = _feature(network.poles, _point(600.0), naziv="P-x", fiberq_uuid="u-c1")
    assert network.poles.dataProvider().addFeatures([pole])[0]
    assert _cut(_tool(hooked), network.cables, CUT)
    said = _said(hooked, "pushSuccess")
    assert len(said) == 1 and said[0].endswith(" follow the two parts."), (said, _said(hooked, "pushWarning"))
    _save(network.cables)
    _settle()

    new_uuid, new_fid = network.new_part()
    root, new = network.link(1, "u-c1"), network.link(new_fid, new_uuid)
    assert network.loops() == {"s-0": new, "s-100": new, "s-250": root, "s-400": root}
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((40.0, 25.0))
    assert _findings(instance, "B4") == [("B4", "Underground cables", 1, "Duplicate fiberq_uuid \u2014 the same"
                                          " identity is already used by feature 3 in layer Poles")]


def test_a_cable_whose_fiberq_id_another_cable_holds_keeps_its_slack_and_rows_and_names_that_cable_alone(
        hooked, network, instance, tmp_path):
    """An aerial cable in another GeoPackage holding C-1's FiberQ ID, and beside it the Preview Map's copy of the
    cables, which holds every ID under the same layer name. The cut keeps all 65 m of slack on the part that keeps
    C-1, says that the ID is also used by the aerial cable, and queues nothing, so at the save every loop and break
    still names C-1. The message also named the copy's 'Underground cables' feature 1, which reads as the cut
    cable."""
    path = str(tmp_path / "aerial.gpkg")
    _table(path, "Aerial_cables", "LineString", CABLE_FIELDS,
           [(_line(0.0, 300.0, y=900.0), {"naziv": "A-1", "slack_m": 0.0, "fiberq_uuid": "u-c1"})])
    _open(instance, path, "Aerial_cables", "Aerial cables")
    path = str(tmp_path / "copy.gpkg")
    _table(path, "Underground_cables", "LineString", CABLE_FIELDS,
           [(_line(0.0, 200.0, 400.0), {"naziv": "C-1", "slack_m": 65.0, "fiberq_uuid": "u-c1"})])
    _open(instance, path, "Underground_cables", "Underground cables")
    assert _cut(_tool(hooked), network.cables, CUT)
    assert _said(hooked, "pushWarning") == [
        "Underground cables 'C-1' (ID 1) was cut, but its FiberQ ID is also used by 'Aerial cables' feature 1, so all"
        " of its slack, and its slack loops, fibre breaks, relations and pass-through elements, stay on the part"
        " that keeps the ID. See Validate rule B4."]
    assert hooked.pending_cuts().family_of(network.cables, "u-c1") is None
    _save(network.cables)
    _settle()

    root = network.link(1, "u-c1")
    assert set(network.loops().values()) == {root}
    assert {row[:2] for row in network.breaks_saved().values()} == {root[1:]}
    new_uuid, _new_fid = network.new_part()
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((65.0, 0.0))


def test_a_cable_moved_with_cut_and_paste_beside_an_unsaved_aerial_copy_keeps_its_slack_and_rows(
        hooked, network, instance, tmp_path):
    """QGIS's Cut Features of C-1, pasted into the aerial cables of another GeoPackage and back into its own layer,
    and the cable layer saved: no saved feature held C-1's FiberQ ID then, so that save named no original and left
    the aerial copy, still unsaved, holding the ID beside the cable. The cut of the cable as saved keeps all 65 m
    on the part that keeps the ID, says that the aerial copy uses it too and queues nothing, and the save of the
    aerial cables keeps the ID on the copy, as the cut said (guard; mutant: what the sweep keeps of earlier saves
    not read)."""
    path = str(tmp_path / "aerial.gpkg")
    _table(path, "Aerial_cables", "LineString", CABLE_FIELDS, [])
    aerial = _open(instance, path, "Aerial_cables", "Aerial cables")
    cables = network.cables
    assert cables.startEditing() and aerial.startEditing()
    original = cables.getFeature(1)
    cables.beginEditCommand("Features cut")
    assert cables.deleteFeature(1)
    cables.endEditCommand()
    for layer, name in ((aerial, "A-copy"), (cables, "C-1")):
        copy = QgsFeature(layer.fields())
        copy.setGeometry(QgsGeometry(original.geometry()))
        for field in layer.fields().names():
            if field != "fid":
                copy.setAttribute(field, original[field])
        copy.setAttribute("naziv", name)
        layer.beginEditCommand("Features pasted")
        assert layer.addFeature(copy)
        layer.endEditCommand()
    _save(cables)
    _settle()
    moved = next(f.id() for f in cables.getFeatures() if f["fiberq_uuid"] == "u-c1")
    waiting = next(f.id() for f in aerial.getFeatures())

    assert _cut(_tool(hooked), cables, CUT, fid=moved)
    assert _said(hooked, "pushWarning") == [
        "Underground cables 'C-1' (ID %d) was cut, but its FiberQ ID is also used by 'Aerial cables' feature %d, so"
        " all of its slack, and its slack loops, fibre breaks, relations and pass-through elements, stay on the part"
        " that keeps the ID. See Validate rule B4." % (moved, waiting)]
    assert hooked.pending_cuts().family_of(cables, "u-c1") is None
    _save(cables)
    _settle()
    _save(aerial)
    _settle()

    assert [(f["naziv"], f["fiberq_uuid"]) for f in aerial.getFeatures()] == [("A-copy", "u-c1")]
    new_uuid, _new_fid = network.new_part()
    parts = network.parts()
    assert (parts["u-c1"][1], parts[new_uuid][1]) == pytest.approx((65.0, 0.0))


def test_an_unsaved_cable_beside_an_unsaved_copy_of_it_keeps_all_its_slack(hooked, network):
    """A cable added in the open session with a FiberQ ID FiberQ did not make, 30 m of slack typed on it, then
    pasted: the save names neither of the two the original, and both keep the ID, so the cut of the first keeps all
    30 m on the part that keeps the ID and names the copy, and the save leaves the ID on both (guard; mutant: an
    unsaved cable taken as named the original)."""
    cables = network.cables
    assert cables.startEditing()
    assert cables.addFeature(_feature(cables, _line(0.0, 400.0, y=900.0), naziv="W-1", slack_m=30.0,
                                      fiberq_uuid="u-w1"))
    waiting = next(f.id() for f in cables.getFeatures() if f["naziv"] == "W-1")
    _paste(cables, waiting)
    copy = next(f.id() for f in cables.getFeatures() if f["naziv"] == "pasted")
    assert _tool(hooked)._split_feature_at_point(cables, cables.getFeature(waiting), QgsPointXY(X + CUT, Y + 900.0))
    assert _said(hooked, "pushWarning") == [
        "Underground cables 'W-1' (ID %d) was cut, but its FiberQ ID is also used by 'Underground cables' feature %d,"
        " so all of its slack, and its slack loops, fibre breaks, relations and pass-through elements, stay on the"
        " part that keeps the ID. See Validate rule B4." % (waiting, copy)]
    assert sorted((f["slack_m"] for f in cables.getFeatures() if f["naziv"] == "W-1"), reverse=True) == \
        pytest.approx([30.0, 0.0])
    _save(cables)
    _settle()
    assert sorted(f["naziv"] for f in cables.getFeatures() if f["fiberq_uuid"] == "u-w1") == ["W-1", "pasted"]


def test_a_saved_cable_whose_id_fiberq_vouches_for_on_another_cable_counts_that_cable(hooked, network, instance):
    """C-1 saved, and an unsaved cable that FiberQ put back with C-1's FiberQ ID, as its Undo puts a deleted cable
    back, bound to it: the save keeps the ID on the cable FiberQ vouches for with no look at the saved one, so both
    hold it, and the holder check of C-1 counts the cable put back (guard; mutant: the trust not read)."""
    from fiberq.core.cable_links import other_holders
    from fiberq.utils import uuid_utils

    cables = network.cables
    assert cables.startEditing()
    assert cables.addFeature(_feature(cables, _line(0.0, 400.0, y=900.0), naziv="C-1 back", slack_m=0.0,
                                      fiberq_uuid="u-c1"))
    back = next(f.id() for f in cables.getFeatures() if f["naziv"] == "C-1 back")
    uuid_utils.trust_once("u-c1")
    uuid_utils.bind_carrier("u-c1", cables.id(), back)
    holders = other_holders(instance, cables, 1, "u-c1", standing=True, sweep=hooked.identity_sweep())
    assert [(holder.layer_id, holder.fid) for holder in holders] == [(cables.id(), back)]
    _save(cables)
    _settle()
    assert sorted(f["naziv"] for f in cables.getFeatures() if f["fiberq_uuid"] == "u-c1") == ["C-1", "C-1 back"]


def test_a_cable_whose_id_came_from_an_unsaved_copy_counts_a_pasted_copy_of_it(hooked, network, instance):
    """An unsaved cable FiberQ bound its FiberQ ID to, beside a pasted copy of it: the sweep names the cable the
    original at the save, so the holder check leaves the copy out. When FiberQ's move gave the cable the ID of an
    unsaved copy, the move carries a check: the sweep names no original among the new features holding it, both
    keep the ID at the save, and the copy counts (guard; mutant: the check not read)."""
    from fiberq.core.cable_links import other_holders
    from fiberq.utils import uuid_utils

    cables = network.cables
    assert cables.startEditing()
    assert cables.addFeature(_feature(cables, _line(0.0, 300.0, y=900.0), naziv="K-1", slack_m=0.0,
                                      fiberq_uuid="u-k1"))
    k1 = next(f.id() for f in cables.getFeatures() if f["naziv"] == "K-1")
    _paste(cables, k1)
    copy = next(f.id() for f in cables.getFeatures() if f["naziv"] == "pasted")
    sweep = hooked.identity_sweep()

    uuid_utils.trust_once("u-k1")
    uuid_utils.bind_carrier("u-k1", cables.id(), k1)
    assert other_holders(instance, cables, k1, "u-k1", standing=True, sweep=sweep) == []
    uuid_utils.trust_once("u-k1", moving_from=(cables.id(), copy), check=True)
    uuid_utils.bind_carrier("u-k1", cables.id(), k1)
    holders = other_holders(instance, cables, k1, "u-k1", standing=True, sweep=sweep)
    assert [(holder.layer_id, holder.fid) for holder in holders] == [(cables.id(), copy)]
    _save(cables)
    _settle()
    assert sorted(f["naziv"] for f in cables.getFeatures() if f["fiberq_uuid"] == "u-k1") == ["K-1", "pasted"]


def test_the_sweep_leaves_an_id_open_while_a_feature_a_move_of_it_deleted_holds_it_again(hooked, network):
    """IdentitySync.leaves_open (new API; mutants: each of its three reads dropped): False for an ID it keeps
    nothing of, and for one whose moved-from features hold it no more; True while one of them holds it, read
    through its layer, both for a source the sweep kept past the save of the move's copy and for one FiberQ still
    vouches for. The save that leaves an ID on new features beside one another is the test above."""
    from fiberq.utils import uuid_utils

    sweep, layer_id = hooked.identity_sweep(), network.cables.id()
    assert not sweep.leaves_open("u-c1")
    sweep._gone["u-c1"] = ((layer_id, 2),)
    assert not sweep.leaves_open("u-c1")
    sweep._gone["u-c1"] = ((layer_id, 2), (layer_id, 1))
    assert sweep.leaves_open("u-c1")
    sweep._gone.clear()
    uuid_utils.trust_once("u-c1", moving_from=(layer_id, 1))
    uuid_utils.bind_carrier("u-c1", layer_id, 2, source_goes=True)
    assert uuid_utils.deleted_sources("u-c1") == ((layer_id, 1),)
    assert sweep.leaves_open("u-c1")


def test_the_plugin_gives_its_sweep_only_while_the_commit_time_hooks_run():
    """FiberQPlugin.identity_sweep (new API; mutant: the dispatcher not asked for): None before initGui made the
    sweep, and when the commit-time dispatcher that runs it is missing; the sweep once both are there."""
    from fiberq.main_plugin import FiberQPlugin

    plugin = FiberQPlugin.__new__(FiberQPlugin)
    assert plugin.identity_sweep() is None
    plugin._identity_sync = sweep = object()
    plugin._commit_dispatch = None
    assert plugin.identity_sweep() is None
    plugin._commit_dispatch = object()
    assert plugin.identity_sweep() is sweep


# ---------------------------------------------------------------------------
# Each edit mode, in a child process, with the plugin started as QGIS starts it
# ---------------------------------------------------------------------------

DRIVER = r'''
import contextlib
import gc
import json
import os
import sqlite3
import sys
import time

REPO = @@REPO@@
CFG = json.loads(@@CFG@@)
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, QTimer
from qgis.PyQt.QtWidgets import QMessageBox

for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.addons.infrastructure_cut import InfrastructureCutTool
from fiberq.main_plugin import FiberQPlugin
from fiberq.utils.commit_window import CLOSED_TRANSACTION, commit_window
from fiberq.utils.measure import ground_length

try:
    from fiberq.core import cut_links
except ImportError:     # a tree without the pass after the save: nothing moves, and the test's assertions say so
    cut_links = None

PATH = os.path.join(os.getcwd(), "network.gpkg")
X, Y = 2437000.0, 5365000.0
STATE = {"in_save": 0, "started_in_save": 0, "looks_in_save": 0, "in_pass": 0, "in_cut": 0, "in_recut": 0}
PASSES, ORDER, FOREIGN, WARNINGS, OVERLAPS = [], [], [], [], []
CABLE_FIELDS, SLACK_FIELDS, BREAK_FIELDS, POLE_FIELDS = @@FIELDS@@


def table(name, geometry, fields, rows):
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    feats = []
    for geom, attrs in rows:
        feat = QgsFeature(mem.fields())
        feat.setGeometry(geom)
        for key, value in attrs.items():
            feat.setAttribute(key, value)
        feats.append(feat)
    if feats:
        assert mem.dataProvider().addFeatures(feats)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(PATH):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, PATH, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


def point(x, y=0.0):
    return QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + y))


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
MODE = CFG["mode"]
if MODE != "disabled":
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups if MODE == "auto"
                                   else Qgis.TransactionMode.BufferedGroups)
    else:
        assert MODE == "auto", "QGIS 3.22 has automatic groups only"
        project.setAutoTransaction(True)

LINE = QgsGeometry.fromPolylineXY([QgsPointXY(X, Y), QgsPointXY(X + 200.0, Y), QgsPointXY(X + 400.0, Y)])
METRES = ground_length(LINE, QgsVectorLayer("LineString?crs=EPSG:3857", "probe", "memory"), project=project)
STORED = float(CFG.get("stored", 65.0))
table("Underground_cables", "LineString", CABLE_FIELDS,
      [(LINE, {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": METRES, "slack_m": STORED,
               "total_len_m": METRES + STORED, "fiberq_uuid": "u-c1"})])
cables = QgsVectorLayer("%s|layername=Underground_cables" % PATH, "Underground cables", "ogr")
LINK = {"cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": "u-c1"}
table("Optical_slack", "Point", SLACK_FIELDS,
      [(point(x, 2.0), dict(LINK, tip="Terminal", duzina_m=metres, lokacija="Objekat", strana="od",
                            fiberq_uuid="s-%d" % x))
       for x, metres in ((0, 20.0), (100, 5.0), (250, 30.0), (400, 10.0))])
table("Fiber_break", "Point", BREAK_FIELDS,
      [(point(x, 1.0), dict(LINK, naziv="Fiber break", distance_m=float(x), fiberq_uuid="b-%d" % x))
       for x in (50, 300)])
table("Poles", "Point", POLE_FIELDS, [(point(x), {"naziv": "P-%d" % x, "fiberq_uuid": "p-%d" % x}) for x in (50, 300)])
if CFG.get("refuse_update"):
    # The slack layer's GeoPackage refuses any change of one loop, whenever the change reaches it.
    with contextlib.closing(sqlite3.connect(PATH)) as db:
        db.execute('CREATE TRIGGER refuse_update BEFORE UPDATE ON "Optical_slack" WHEN OLD.fiberq_uuid = \'%s\' '
                   "BEGIN SELECT RAISE(ABORT, 'refused by the test'); END" % CFG["refuse_update"])
        db.commit()
# The cable layer reads its GeoPackage again, now that every table is written, as the layers of a project read from
# the file do: opened before the other tables were written, it left QGIS 3.22 holding the file twice, and in an
# automatic transaction group the writes to the slack and fibre break layers were then refused ("database is locked").
cables.setDataSource("%s|layername=Underground_cables" % PATH, "Underground cables", "ogr")
slack = QgsVectorLayer("%s|layername=Optical_slack" % PATH, "Optical slack", "ogr")
breaks = QgsVectorLayer("%s|layername=Fiber_break" % PATH, "Fiber break", "ogr")
poles = QgsVectorLayer("%s|layername=Poles" % PATH, "Poles", "ogr")
LAYERS = {"cable": cables, "slack": slack, "breaks": breaks, "poles": poles}
for layer in LAYERS.values():
    assert layer.isValid(), layer.name()
for key in CFG.get("readonly", []):
    LAYERS[key].setReadOnly(True)
project.addMapLayers(list(LAYERS.values()))
for key in CFG.get("writable_after_add", []):
    LAYERS[key].setReadOnly(False)
project.writeEntry("StuboviPlugin", "Relacije/relations_v1", json.dumps({"relations": [{"name": "R-1", "cables": [
    {"layer_id": cables.id(), "fid": 1, "member_uuid": "u-c1"}]}]}))
project.writeEntry("StuboviPlugin", "LatentElements/latent_v1", json.dumps({"cables": {"%s:1" % cables.id(): {
    "cable_uuid": "u-c1", "elements": [{"layer_id": poles.id(), "fid": 1, "element_uuid": "p-50", "latent": True},
                                       {"layer_id": poles.id(), "fid": 2, "element_uuid": "p-300", "latent": True}]}}}))


def receivers():
    out = {"cable_saved": cables.receivers(cables.afterCommitChanges),
           "cable_discarded": cables.receivers(cables.afterRollBack),
           "project_removed": project.receivers(project.layersWillBeRemoved)}
    if hasattr(project, "aboutToBeCleared"):
        out["project_cleared"] = project.receivers(project.aboutToBeCleared)
    return out


def python_timers_active():
    return sum(1 for obj in gc.get_objects()
               if isinstance(obj, QTimer) and not sip.isdeleted(obj) and obj.isActive())


PLAIN = receivers()
PLAIN_TIMERS = python_timers_active()

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
plugin.iface.mapCanvas().setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))


def windows():
    return {key: commit_window(layer) for key, layer in LAYERS.items() if not sip.isdeleted(layer)}


if cut_links is not None:
    # A pass enters through move_cuts, once for all its cut cables; a tree without it, through move_links, once
    # for each cut cable.
    _ENTRY = "move_cuts" if hasattr(cut_links, "move_cuts") else "move_links"
    _move_links = getattr(cut_links, _ENTRY)

    def counted(*args, **kwargs):
        closed = sorted(key for key, window in windows().items() if window == CLOSED_TRANSACTION)
        PASSES.append({"in_save": STATE["in_save"], "closed": closed, "entries": kwargs.get("entries", True)})
        ORDER.append("pass")
        STATE["in_pass"] += 1
        try:
            return _move_links(*args, **kwargs)
        finally:
            STATE["in_pass"] -= 1

    setattr(cut_links, _ENTRY, counted)
    _detach = cut_links.PendingCuts.detach

    def detach(self):
        ORDER.append("PendingCuts")
        return _detach(self)

    cut_links.PendingCuts.detach = detach
    _saving = cut_links.PendingCuts.saving

    def saving(self, layer, families):
        if STATE["in_save"]:
            STATE["looks_in_save"] += 1
        return _saving(self, layer, families)

    cut_links.PendingCuts.saving = saving
    if CFG.get("raise_at_save"):
        # The pass's first save stops with an error.
        _check_commit = cut_links.check_commit

        def check_commit(*args, **kwargs):
            if not STATE.get("raised"):
                STATE["raised"] = True
                raise RuntimeError("the test's error")
            return _check_commit(*args, **kwargs)

        cut_links.check_commit = check_commit

    import logging

    class Warnings(logging.Handler):
        def emit(self, record):
            WARNINGS.append(record.getMessage())

    cut_links.logger.addHandler(Warnings(logging.WARNING))

from fiberq.core import commit_dispatch, identity_sync, length_sync, link_sync  # noqa: E402
for _cls in (length_sync.LengthSync, identity_sync.IdentitySync, link_sync.LinkSync, commit_dispatch.CommitDispatch):
    def _wrap(cls, real):
        def detach(self):
            ORDER.append(cls.__name__)
            return real(self)
        return detach
    _cls.detach = _wrap(_cls, _cls.detach)


def started(*_a):
    if STATE["in_save"]:
        STATE["started_in_save"] += 1


for layer in LAYERS.values():
    layer.editingStarted.connect(started)

def overlapping(key, layer):
    """While the step ``CFG["overlap"][key]`` runs ("cut" or "pass"), each read of ``layer`` gets a second read of
    the same layer after its first row, read to its end before the first goes on: what QGIS's map render, the
    preview of the map's surroundings or a snapping index does in a thread of its own while FiberQ reads the layer,
    here in the order that fails."""
    real = QgsVectorLayer.getFeatures

    def getFeatures(*args):
        step = CFG["overlap"][key]
        if not STATE["in_" + step]:
            return real(layer, *args)

        def rows():
            for number, feature in enumerate(real(layer, *args)):
                yield feature
                if number == 0:
                    OVERLAPS.append([key, step])
                    for _other in real(layer):
                        pass
        return rows()

    layer.getFeatures = getFeatures


for key in CFG.get("overlap", {}):
    overlapping(key, LAYERS[key])

EDIT = ["cable"] + (["slack", "poles"] if CFG.get("edit_others") else [])
for key in EDIT:
    if not LAYERS[key].isEditable():
        assert LAYERS[key].startEditing(), key
tool = InfrastructureCutTool(plugin.iface, plugin)
def paste(original):
    """QGIS's Paste Features of ``original`` into its own layer: its attributes by name, never the fid, in one edit
    command."""
    copy = QgsFeature(cables.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for name in cables.fields().names():
        if name != "fid":
            copy.setAttribute(name, original[name])
    copy.setAttribute("naziv", "pasted")
    cables.beginEditCommand("Features pasted")
    assert cables.addFeature(copy), "the paste"
    cables.endEditCommand()


if CFG.get("paste"):
    paste(cables.getFeature(1))
STATE["in_cut"] += 1
CUT = tool._split_feature_at_point(cables, cables.getFeature(1), QgsPointXY(X + 160.0, Y))
STATE["in_cut"] -= 1
CUT_SAID = {push: [str(call.args[-1]) for call in getattr(plugin.iface.messageBar(), push).call_args_list]
            for push in ("pushSuccess", "pushWarning")}
NEW = [f["fiberq_uuid"] for f in cables.getFeatures() if f["fiberq_uuid"] != "u-c1"]
RECUT = None
if CFG.get("recut"):
    # The new part, 50 m typed as its slack total or a copy of it pasted, cut again at 60 before the save.
    middle = next(f for f in cables.getFeatures() if f["fiberq_uuid"] == NEW[0])
    if CFG["recut"] == "typed":
        cables.beginEditCommand("typed")
        assert cables.changeAttributeValue(middle.id(), cables.fields().indexOf("slack_m"), 50.0), "the total"
        cables.endEditCommand()
    else:
        paste(middle)
    STATE["in_recut"] += 1
    RECUT = tool._split_feature_at_point(cables, cables.getFeature(middle.id()), QgsPointXY(X + 60.0, Y))
    STATE["in_recut"] -= 1


def part(name):
    """The part of C-1 named by a step: "new", the new part of the first cut, "root", or "first", the other part."""
    uuid = {"new": NEW[0], "root": "u-c1"}.get(name)
    return next(f for f in cables.getFeatures() if f["naziv"] == "C-1" and (
        f["fiberq_uuid"] == uuid if uuid else f["fiberq_uuid"] not in ("u-c1", NEW[0])))


STEPS = []
for step in CFG.get("steps", []):
    # A case's steps after the second cut, as tests/test_cut_links.py's _beside takes them.
    if step[0] == "type":
        cables.beginEditCommand("typed")
        STEPS.append(cables.changeAttributeValue(part(step[1]).id(), cables.fields().indexOf("slack_m"), step[2]))
        cables.endEditCommand()
    elif step[0] == "paste":
        paste(part(step[1]))
        STEPS.append(True)
    elif step[0] == "delete":
        cables.beginEditCommand("Features deleted")
        STEPS.append(cables.deleteFeature(part(step[1]).id()))
        cables.endEditCommand()
    elif step[0] == "undo":
        cables.undoStack().undo()
        STEPS.append(True)
    else:
        STEPS.append(tool._split_feature_at_point(cables, part(step[1]), QgsPointXY(X + step[2], Y)))
if CFG.get("edit_others"):
    poles.changeAttributeValue(1, poles.fields().indexOf("naziv"), "P-50 moved")
if CFG.get("edit_slack"):
    assert slack.changeAttributeValue(4, slack.fields().indexOf("lokacija"), "Stub"), "the edit of s-400"
AFTER_CUT = receivers()

SIGNALS = {"before": "beforeCommitChanges", "after": "afterCommitChanges", "stopped": "editingStopped"}


def foreign(where):
    def slot(*_a):
        FOREIGN.append(where)
        if CFG.get("foreign_kind", "loop") == "loop":
            loop = QEventLoop()
            QTimer.singleShot(200, loop.quit)
            (getattr(loop, "exec", None) or loop.exec_)()
        else:
            end = time.time() + 0.2
            while time.time() < end:
                APP.processEvents()
                time.sleep(0.005)
    return slot


for where in CFG.get("foreign", []):
    key, signal = where.split(".")
    getattr(LAYERS[key], SIGNALS[signal]).connect(foreign(where))


def spin(seconds=1.0):
    end = time.time() + seconds
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.005)


def on_disk():
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % PATH, uri=True)) as db:
        return {
            "cables": {r[0]: [r[1], r[2]] for r in db.execute(
                'SELECT fiberq_uuid, fid, slack_m FROM "Underground_cables"')},
            "cable_rows": [list(r) for r in db.execute(
                'SELECT fid, naziv, fiberq_uuid, slack_m FROM "Underground_cables" ORDER BY fid')],
            "slack": {r[0]: [r[1], r[2], r[3]] for r in db.execute(
                'SELECT fiberq_uuid, cable_layer_id, cable_fid, cable_uuid FROM "Optical_slack"')},
            "breaks": {r[0]: [r[1], r[2]] for r in db.execute(
                'SELECT fiberq_uuid, cable_fid, cable_uuid FROM "Fiber_break"')},
            "distances": {r[0]: r[1] for r in db.execute('SELECT fiberq_uuid, distance_m FROM "Fiber_break"')},
            "poles": {r[0]: r[1] for r in db.execute('SELECT fiberq_uuid, naziv FROM "Poles"')}}


TRIGGER = LAYERS[CFG.get("trigger", "cable")]
STATE["in_save"] += 1
SAVED = TRIGGER.commitChanges(CFG.get("stop", True))
STATE["in_save"] -= 1
ERRORS = TRIGGER.commitErrors()
STARTS = dict.fromkeys(LAYERS, 0)


def count_start(key):
    def slot(*_a):
        STARTS[key] += 1
    return slot


for key, layer in LAYERS.items():
    layer.editingStarted.connect(count_start(key))
if CFG.get("edit_after_save"):
    assert poles.isEditable() or poles.startEditing(), "poles"
    assert poles.changeAttributeValue(2, poles.fields().indexOf("naziv"), "P-300 after"), "the edit of P-300"
THEN = CFG.get("then", "spin")
pushes = []
EDITING = {}
pending = getattr(plugin, "_pending_cuts", None)
if THEN in ("clear", "remove"):
    if THEN == "clear":
        project.clear()
    else:
        project.removeMapLayer(cables.id())
    spin()
    EDITING = {key: layer.isEditable() for key, layer in LAYERS.items() if not sip.isdeleted(layer)}
    pushes = [str(call.args[-1]) for call in plugin.iface.messageBar().pushWarning.call_args_list]
elif THEN == "unload":
    timer = getattr(pending, "_timer", None)
    plugin.unload()
    spin()
else:
    spin()
    EDITING = {key: layer.isEditable() for key, layer in LAYERS.items()}
    pushes = [str(call.args[-1]) for call in plugin.iface.messageBar().pushWarning.call_args_list]
    if THEN == "rollback":
        for layer in LAYERS.values():
            if layer.isEditable():
                layer.rollBack()
        spin()
    elif THEN == "save":
        for layer in LAYERS.values():
            if layer.isEditable():
                STATE["in_save"] += 1
                layer.commitChanges()
                STATE["in_save"] -= 1
        spin()
RESULT = {"cut": CUT, "cut_said": CUT_SAID, "new": NEW, "saved": SAVED, "errors": ERRORS, "passes": PASSES,
          "foreign": FOREIGN,
          "started_in_save": STATE["started_in_save"], "looks_in_save": STATE["looks_in_save"], "warnings": WARNINGS,
          "pushes": pushes, "editing": EDITING, "starts": STARTS,
          "disk": on_disk(), "cable_layer": cables.id() if not sip.isdeleted(cables) else None, "order": ORDER,
          "has_pass": cut_links is not None, "overlaps": OVERLAPS}
if CFG.get("recut"):
    from fiberq.core.validation_manager import run_validation
    from fiberq.core.validation_rules import RULES
    RESULT["recut"] = RECUT
    RESULT["steps"] = STEPS
    RESULT["d4"] = [[issue.feature_id, issue.message] for issue in run_validation(
        project, rules=[rule for rule in RULES if rule.id == "D4"]).issues]
if THEN != "clear":
    RESULT["relations"] = json.loads(project.readEntry("StuboviPlugin", "Relacije/relations_v1", "")[0])
    RESULT["latent"] = json.loads(project.readEntry("StuboviPlugin", "LatentElements/latent_v1", "")[0])
if THEN == "unload":
    RESULT["receivers"] = {"plain": PLAIN, "cut": AFTER_CUT, "unloaded": receivers()}
    RESULT["timers"] = {"plain": PLAIN_TIMERS, "unloaded": python_timers_active(),
                        "queue_timer_active": bool(timer is not None and not sip.isdeleted(timer)
                                                   and timer.isActive())}
    RESULT["queue_left"] = repr(getattr(plugin, "_pending_cuts", "absent"))
    if pending is not None:
        RESULT["queue_holds"] = [bool(pending._families), bool(pending._layers), bool(pending._project_slots),
                                 pending._timer is not None]
print("RESULT " + json.dumps(RESULT, default=str), flush=True)
if THEN != "unload":
    plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _drive(tmp_path, **cfg):
    script = tmp_path / "cut_pass.py"
    script.write_text(DRIVER.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CFG@@", repr(json.dumps(cfg)))
                      .replace("@@FIELDS@@", repr((CABLE_FIELDS, SLACK_FIELDS, BREAK_FIELDS, POLE_FIELDS))),
                      encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    assert result["cut"] is True and result["saved"] is True, output
    return result, output


def _skip_without(mode):
    if mode == "buffered" and not hasattr(QgsProject(), "setTransactionMode"):
        pytest.skip("buffered transaction groups arrived in QGIS 3.26")


def _rows(result):
    """``{table: (rows as the cut's move leaves them, rows still naming C-1)}`` of the loops and breaks on disk; None
    for both when the cut added no part."""
    disk = result["disk"]
    pasted = {row[2] for row in disk["cable_rows"] if row[1] == "pasted"}
    new = [uuid for uuid in disk["cables"] if uuid not in pasted | {"u-c1"}]
    if len(new) != 1:
        return None
    new_fid = disk["cables"][new[0]][0]
    layer = result["cable_layer"] or next(iter(disk["slack"].values()))[0]
    root, part = [layer, 1, "u-c1"], [layer, new_fid, new[0]]
    return {"slack": ({"s-0": part, "s-100": part, "s-250": root, "s-400": root}, dict.fromkeys(disk["slack"], root)),
            "breaks": ({"b-50": part[1:], "b-300": root[1:]}, dict.fromkeys(disk["breaks"], root[1:]))}


def _moved(result):
    """True when the loops and breaks along the new part name it on disk and the others still name C-1."""
    rows = _rows(result)
    return rows is not None and all(result["disk"][table] == moved for table, (moved, _kept) in rows.items())


def _on_the_kept_part(result):
    """True when every loop and break still names C-1 on disk."""
    rows = _rows(result)
    return rows is not None and all(result["disk"][table] == kept for table, (_moved, kept) in rows.items())


MODES = ["disabled", "auto", "buffered"]


@pytest.mark.parametrize("then", ["spin", "clear"])
@pytest.mark.parametrize("mode", MODES)
def test_every_edit_mode_moves_a_saved_cut_once(tmp_path, mode, then):
    """Ordinary edit buffers, an automatic transaction group and a buffered one, with every commit-time hook
    attached: the cable layer saved, then the event loop turned or the project closed at once. One pass moves the
    loops and breaks along the new part to it, and the child exits normally; after the event loop turned, the new
    part is in R-1 and has its pole in a record of its own, and each part's total is its own loops."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, then=then)
    assert len(result["passes"]) == 1, output
    assert _moved(result), output
    assert result["passes"][0]["closed"] == [], "the pass wrote while a transaction was closed\n" + output
    cables = result["disk"]["cables"]
    new_uuid = next(uuid for uuid in cables if uuid != "u-c1")
    assert (cables["u-c1"][1], cables[new_uuid][1]) == pytest.approx((40.0, 25.0)), output
    if then == "spin":
        members = result["relations"]["relations"][0]["cables"]
        assert [m.get("member_uuid") for m in members] == [new_uuid, "u-c1"], output
        records = result["latent"]["cables"]
        new_key = "%s:%d" % (result["cable_layer"], cables[new_uuid][0])
        assert [e["element_uuid"] for e in records[new_key]["elements"]] == ["p-50"], output


@pytest.mark.parametrize("mode", MODES)
def test_a_copy_of_the_cable_pasted_before_the_cut_gives_way_at_the_save_except_in_a_buffered_group(tmp_path, mode):
    """QGIS's Paste Features of C-1 into its own layer, unsaved, then the cut, then the save. With ordinary edit
    buffers and in an automatic group the save gives the copy a FiberQ ID of its own: the cut shares the slack out,
    40 and 25, says that the rows follow, and one pass moves the loops and breaks along the new part to it. The
    save of a buffered group leaves the copy C-1's ID: the cut keeps all the slack on the part that keeps C-1, says
    that the copy holds the ID too, and nothing moves (guard; mutant: the copy left out in a buffered group too).
    The cut said that the copy held the ID in every mode, and nothing moved."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, paste=True)
    said, cables = result["cut_said"], result["disk"]["cable_rows"]
    pasted = [row[2] for row in cables if row[1] == "pasted"]
    if mode == "buffered":
        assert said["pushSuccess"] == [], output
        assert len(said["pushWarning"]) == 1 and said["pushWarning"][0].startswith(
            "Underground cables 'C-1' (ID 1) was cut, but its FiberQ ID is also used by 'Underground cables'"
            " feature "), output
        assert result["passes"] == [] and _on_the_kept_part(result), output
        assert pasted == ["u-c1"], output
        return
    assert said["pushWarning"] == [] and len(said["pushSuccess"]) == 1, output
    assert said["pushSuccess"][0].endswith(" follow the two parts."), output
    assert len(result["passes"]) == 1 and _moved(result), output
    new_uuid = next(row[2] for row in cables if row[1] == "C-1" and row[2] != "u-c1")
    totals = {row[2]: row[3] for row in cables}
    assert (totals["u-c1"], totals[new_uuid]) == pytest.approx((40.0, 25.0)), output
    assert len(pasted) == 1 and pasted[0] not in ("u-c1", new_uuid), output


_FOREIGN = [("slack.after", "loop", "cable"), ("cable.after", "loop", "cable"), ("cable.stopped", "events", "cable"),
            ("cable.after", "loop", "poles")]
_FOREIGN_CASES = [*(("auto",) + case for case in _FOREIGN), ("auto", "poles.before", "loop", "poles"),
                  *(("buffered",) + case for case in _FOREIGN)]
#: The cases whose event loop runs the queue's job inside the save on every leg, so that it looks at the save from
#: there at least once.
_LOOKS_INSIDE = {("auto", "cable.after", "poles"), ("auto", "poles.before", "poles"),
                 ("buffered", "cable.after", "cable"), ("buffered", "cable.stopped", "cable"),
                 ("buffered", "cable.after", "poles")}


@pytest.mark.parametrize("mode, where, kind, trigger", _FOREIGN_CASES)
def test_another_plugin_s_event_loop_inside_the_save_does_not_run_the_pass_too_soon(
        tmp_path, mode, where, kind, trigger):
    """Another plugin runs an event loop, or processes events, inside the save: at a group layer's
    afterCommitChanges, at the cable layer's own after the queue's slot, or at its editingStopped, the save
    started from the cable layer or from another layer of the group; in an automatic group also at the
    beforeCommitChanges of the layer the save started from, after the group committed the others. The pass runs
    once, never while a transaction of the group is closed (a write then crashes QGIS in an automatic group), and
    moves the loops and breaks. It runs after the call returned and opens no session inside the save, which would
    start or save the whole group again: in a buffered group, and in an automatic group unless the event loop
    runs at the afterCommitChanges or editingStopped of the layer whose save it is, once the group's
    transaction has ended (mutants: no wait while a transaction is closed, or only while one of the layers it
    writes is; no wait while a buffered save that stops editing runs; no new look after a wait). Where the event
    loop runs the job inside the save on every leg (``_LOOKS_INSIDE``), the job looks at the save from there at
    least once (mutant: the job starts too late for that event loop). The case at the slack layer's
    afterCommitChanges in an automatic group is a smoke case: the job does not run inside that save."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, foreign=[where], foreign_kind=kind, edit_others=True,
                            trigger=trigger)
    assert result["foreign"], "premise: the other plugin's slot ran\n" + output
    if (mode, where, trigger) in _LOOKS_INSIDE:
        assert result["looks_in_save"] >= 1, "premise: the job looked at the save from inside it\n" + output
    assert len(result["passes"]) == 1, output
    assert result["passes"][0]["closed"] == [], "the pass ran while a transaction was closed\n" + output
    assert _moved(result), output
    assert result["disk"]["poles"]["p-50"] == "P-50 moved", "the user's edit was not saved\n" + output
    layer, signal = where.split(".")
    if mode == "buffered" or layer != trigger or signal not in ("after", "stopped"):
        assert result["passes"][0]["in_save"] == 0, "the pass ran inside the save\n" + output
        assert result["started_in_save"] == 0, "a session was opened inside the save\n" + output


@pytest.mark.parametrize("where", ["slack.after", "breaks.after", "cable.after"])
def test_a_buffered_save_that_keeps_editing_moves_once_and_loses_none_of_the_user_s_edits(tmp_path, where):
    """Save Layer Edits in a buffered transaction group, another plugin running an event loop at a layer's
    afterCommitChanges, then the user saves again: the pass runs once and opens no session inside the save, and
    the user's edits are saved. In each layer the loops or breaks follow the new part, or, when the pass ran inside
    the first save and that layer's turn came later, all still name C-1, which Validate's D4 then reports; never a
    cable that is not there."""
    _skip_without("buffered")
    result, output = _drive(tmp_path, mode="buffered", stop=False, then="save", foreign=[where],
                            edit_others=True)
    assert result["foreign"], "premise: the other plugin's slot ran\n" + output
    assert len(result["passes"]) == 1, output
    assert result["started_in_save"] == 0, "a session was opened inside a save\n" + output
    assert sorted(result["disk"]["cables"]) == sorted(["u-c1"] + result["new"]), output
    assert result["disk"]["poles"]["p-50"] == "P-50 moved", output
    for table, (moved, kept) in _rows(result).items():
        assert result["disk"][table] in (moved, kept), table + "\n" + output


@pytest.mark.parametrize("stored, totals", [(65.0, (40.0, 25.0)), (80.0, (55.0, 25.0))])
def test_save_layer_edits_in_an_automatic_group_moves_every_loop_and_break_and_measures_again(
        tmp_path, stored, totals):
    """Save Layer Edits in an automatic transaction group (``autoTransaction`` on QGIS 3.22) keeps the layers
    editing, then the user saves: both loops and the break along the new part follow it, the break on the part that
    keeps C-1 is measured again from the cut, and each part's slack total is its own loops, 15 m typed beyond them
    staying on the part that keeps C-1. Before, the pass's look at the project's FiberQ IDs for the first row going
    to the new part ended its read of that layer: s-100 stayed on C-1, b-300 kept its 300 m, and the totals were
    45 and 20 m, or 60 and 20 m."""
    result, output = _drive(tmp_path, mode="auto", stop=False, then="save", stored=stored)
    assert len(result["passes"]) == 1, output
    assert _moved(result), output
    assert result["disk"]["distances"]["b-300"] == pytest.approx(101.970, abs=1e-3), output
    cables = result["disk"]["cables"]
    new_uuid = next(uuid for uuid in cables if uuid != "u-c1")
    assert (cables["u-c1"][1], cables[new_uuid][1]) == pytest.approx(totals), output


@pytest.mark.parametrize("mode, overlap, stop", [
    ("auto", {"slack": "pass"}, False), ("auto", {"breaks": "pass"}, False), ("auto", {"cable": "pass"}, False),
    ("auto", {"slack": "cut"}, False), ("auto", {"slack": "cut"}, True),
    ("disabled", {"slack": "pass"}, False), ("disabled", {"slack": "cut"}, False)], ids=[
    "automatic group, slack read by the pass", "automatic group, breaks read by the pass",
    "automatic group, cables read by the pass", "automatic group, slack read by the cut",
    "automatic group, slack read by the cut, the save stops editing", "transactions off, slack read by the pass",
    "transactions off, slack read by the cut"])
def test_a_read_of_the_same_layer_beside_the_cut_and_its_pass_leaves_their_rows_whole(tmp_path, mode, overlap, stop):
    """In an automatic transaction group (``autoTransaction`` on QGIS 3.22) every read of a GeoPackage table goes
    through one reader that the transaction's connection shares, and QGIS reads the layers in threads of its own
    while FiberQ reads them: the render after a save, the preview of the map's surroundings, a snapping index. Here
    a second read of the same layer starts after the first row of each read that the cut, or the pass after its
    save, makes of that layer, and runs to its end first: the order that fails. Both loops and the break along the
    new part still follow it, the break on the part that keeps C-1 is measured again, and the slack totals are 40
    and 25 m, as with the transactions off. Before, in the automatic group the read ended after its first row: a
    loop or the break stayed on C-1, or the new part was not found and nothing followed, and the totals were
    counted from the rows read."""
    result, output = _drive(tmp_path, mode=mode, stop=stop, then="save", overlap=overlap)
    assert result["overlaps"], "premise: a read of the layer overlapped another\n" + output
    assert len(result["passes"]) == 1, output
    assert _moved(result), output
    assert result["disk"]["distances"]["b-300"] == pytest.approx(101.970, abs=1e-3), output
    cables = result["disk"]["cables"]
    new_uuid = next(uuid for uuid in cables if uuid != "u-c1")
    assert (cables["u-c1"][1], cables[new_uuid][1]) == pytest.approx((40.0, 25.0)), output


@pytest.mark.parametrize("recut", ["typed", "pasted"])
def test_in_an_automatic_group_a_new_part_cut_again_keeps_the_slack_typed_on_it_and_no_more(tmp_path, recut):
    """In an automatic transaction group (``autoTransaction`` on QGIS 3.22), the new part of the cut at 160, the
    first 160 map units, is cut again at 60 before the save. With 50 m typed as its slack total, 25 m beyond its two
    loops, the part 60 to 160 keeps its FiberQ ID, its 5 m loop and the 25 m, so the save keeps 20, 30 and 40 m
    along the cable, and Validate's D4 reports that part alone (before, the save counted it again from its loop:
    5 m). With a copy of it pasted, unsaved, the second cut cannot tell its loops from the copy's: the save gives
    the part its loop alone, 5 m, and the copy, which the save gives a FiberQ ID of its own, keeps the 25 m (guard;
    mutant: the 25 m no loop accounts for at the second cut kept on the part 60 to 160 as typed, 30 m)."""
    result, output = _drive(tmp_path, mode="auto", recut=recut)
    assert result["recut"] is True, output
    rows = result["disk"]["cable_rows"]
    middle = result["new"][0]
    first = next(row for row in rows if row[1] == "C-1" and row[2] not in ("u-c1", middle))
    totals = {row[2]: row[3] for row in rows if row[1] == "C-1"}
    assert len(totals) == 3, output
    pasted = [row for row in rows if row[1] == "pasted"]
    fids = {row[2]: row[0] for row in rows}
    if recut == "typed":
        assert (totals[first[2]], totals[middle], totals["u-c1"]) == pytest.approx((20.0, 30.0, 40.0)), output
        assert [fid for fid, _message in result["d4"]] == [fids[middle]], output
    else:
        assert (totals[first[2]], totals[middle], totals["u-c1"]) == pytest.approx((20.0, 5.0, 40.0)), output
        assert len(pasted) == 1 and pasted[0][2] not in totals and pasted[0][3] == pytest.approx(25.0), output
        assert [fid for fid, _message in result["d4"]] == [pasted[0][0]], output


@pytest.mark.parametrize("mode", ["auto", "disabled"])
def test_a_read_of_the_cable_layer_beside_a_second_cut_before_the_save_leaves_its_rows_whole(tmp_path, mode):
    """The new part of the cut at 160, 50 m typed as its slack total, is cut again at 60 before the save, as in the
    test above, while a second read of the cable layer starts after the first row of each read the second cut
    makes of that layer and runs to its end first. The save keeps 20, 30 and 40 m along the cable, as without that
    read. Before, in the automatic group the second cut's read of the cable's parts ended after its first row: the
    part cut again was not found among them and kept the 50 m typed on it, 110 m along the cable in all."""
    result, output = _drive(tmp_path, mode=mode, recut="typed", overlap={"cable": "recut"})
    assert result["overlaps"], "premise: a read of the layer overlapped another\n" + output
    assert result["recut"] is True, output
    rows = result["disk"]["cable_rows"]
    middle = result["new"][0]
    first = next(row for row in rows if row[1] == "C-1" and row[2] not in ("u-c1", middle))
    totals = {row[2]: row[3] for row in rows if row[1] == "C-1"}
    assert len(totals) == 3, output
    assert (totals[first[2]], totals[middle], totals["u-c1"]) == pytest.approx((20.0, 30.0, 40.0)), output


@pytest.mark.parametrize("case", list(_BESIDE))
def test_in_an_automatic_group_a_new_part_cut_again_beside_a_copied_deleted_or_undone_part_keeps_its_slack(
        tmp_path, case):
    """``_BESIDE`` in an automatic transaction group (``autoTransaction`` on QGIS 3.22), each step in an edit
    command of its own: the new part's slack total as saved is the case's figure, as with ordinary edit buffers
    (the mutants of the test of those)."""
    steps, expected = _BESIDE[case]
    result, output = _drive(tmp_path, mode="auto", recut="typed", steps=steps)
    assert result["recut"] is True and all(result["steps"]), output
    totals = {row[2]: row[3] for row in result["disk"]["cable_rows"] if row[1] == "C-1"}
    assert totals[result["new"][0]] == pytest.approx(expected), output


@pytest.mark.parametrize("mode", ["disabled", "buffered"])
def test_a_read_only_slack_layer_leaves_your_session_and_edits_alone_and_the_totals_as_the_cut_set_them(
        tmp_path, mode):
    """The slack layer is read-only, which a buffered transaction group does not hold. The cut is saved with Save
    Layer Edits, which keeps editing, and a pole is renamed before the pass runs. The slack layer is refused before
    a session is asked for, and the message bar says so; the user's session and the pole's new name survive the
    pass and are saved with the fibre breaks it moved, and the slack totals stay as the cut set them, 40 and 25 m,
    since the loops did not follow. Before, in the buffered group the refusal ended the group's session, the
    pole's new name and the fibre breaks' moves with it, and both modes counted the totals from the loops left on
    C-1, 65 and 0 m."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, stop=False, then="save", readonly=["slack"], edit_after_save=True)
    assert len(result["passes"]) == 1, output
    assert any(text.startswith("Optical slack: it would not start editing, so 2 slack loop(s) or fibre break(s) "
                               "still name the cut cable") for text in result["pushes"]), output
    assert result["editing"]["cable"] and result["editing"]["poles"], output
    disk = result["disk"]
    assert disk["poles"]["p-300"] == "P-300 after", output
    rows = _rows(result)
    assert disk["slack"] == rows["slack"][1], output
    assert disk["breaks"] == rows["breaks"][0], output
    assert disk["distances"]["b-300"] == pytest.approx(101.970, abs=1e-3), output
    new_uuid = next(uuid for uuid in disk["cables"] if uuid != "u-c1")
    assert (disk["cables"]["u-c1"][1], disk["cables"][new_uuid][1]) == pytest.approx((40.0, 25.0)), output


@pytest.mark.parametrize("case", ["read-only, the save stops editing", "made writable, Save Layer Edits"])
def test_in_a_buffered_group_a_slack_layer_it_does_not_hold_is_refused_and_no_session_is_opened_or_ended_for_it(
        tmp_path, case):
    """In a buffered transaction group, asking a layer the group does not hold to start editing starts the group's
    session, or answers yes while one runs, and ending the session then ends the whole group's. A read-only slack
    layer, when the save stops editing: it is refused before a session is asked for, so only the fibre breaks'
    session starts the group's editing (mutant: refused once a session was asked for, which starts it twice). A
    slack layer made writable once the project held it, which the group still leaves out, when Save Layer Edits
    keeps editing and a pole is renamed: refused once the session answered yes, and the user's session is left as
    it is, the pole's new name and the fibre breaks' moves saved with it (mutant: that session is ended). Either
    way the loops stay on C-1 and the totals as the cut set them, 40 and 25 m."""
    _skip_without("buffered")
    if case.startswith("read-only"):
        result, output = _drive(tmp_path, mode="buffered", readonly=["slack"])
        assert result["starts"]["cable"] == 1, output
    else:
        result, output = _drive(tmp_path, mode="buffered", stop=False, then="save", readonly=["slack"],
                                writable_after_add=["slack"], edit_after_save=True)
        assert result["editing"]["cable"] and result["editing"]["poles"], output
        assert result["disk"]["poles"]["p-300"] == "P-300 after", output
    assert len(result["passes"]) == 1, output
    assert any(text.startswith("Optical slack: it would not start editing, so 2 slack loop(s) or fibre break(s) "
                               "still name the cut cable") for text in result["pushes"]), output
    disk = result["disk"]
    rows = _rows(result)
    assert disk["slack"] == rows["slack"][1], output
    assert disk["breaks"] == rows["breaks"][0], output
    new_uuid = next(uuid for uuid in disk["cables"] if uuid != "u-c1")
    assert (disk["cables"]["u-c1"][1], disk["cables"][new_uuid][1]) == pytest.approx((40.0, 25.0)), output


_CLOSING = {
    "clear, slack layer editing": dict(mode="disabled", then="clear"),
    "clear, slack layer edited": dict(mode="disabled", then="clear", edit_slack=True),
    "clear, automatic group editing": dict(mode="auto", then="clear", stop=False),
    "cable layer removed": dict(mode="disabled", then="remove"),
}


@pytest.mark.parametrize("case", list(_CLOSING))
def test_closing_the_project_right_after_the_save_writes_only_into_a_session_it_can_save_alone(tmp_path, case):
    """The cut saved, then the project cleared at once, before the event loop turns, with the slack layer and the
    poles still being edited (the poles changed). A clear drops every edit session: the slack layer, its session
    holding nothing else, takes the moves in an edit command that is committed, the layer left editing; with the
    slack layer edited too, or in an automatic group whose save kept every layer editing, nothing is written into
    those sessions, and the log names what stays on the part that kept C-1. The message bar says nothing. When
    only the cable layer is removed, the project stays: the moves join the slack layer's open session and the
    message bar names it (mutant: every removal counts as a clear). Before, the clear wrote into the slack
    layer's session, which it then dropped, and the message bar named layers about to be gone."""
    cfg = _CLOSING[case]
    result, output = _drive(tmp_path, edit_others=True, **cfg)
    assert len(result["passes"]) == 1, output
    disk, rows = result["disk"], _rows(result)
    new_uuid = next(uuid for uuid in disk["cables"] if uuid != "u-c1")
    totals = (disk["cables"]["u-c1"][1], disk["cables"][new_uuid][1])
    assert totals == pytest.approx((40.0, 25.0)), output
    opened = [text for text in result["pushes"] if text.startswith("The slack loops, fibre breaks and slack totals")]
    left = [line for line in result["warnings"] if "the project closed while this layer was still being edited" in line]
    if case == "clear, slack layer editing":
        assert disk["slack"] == rows["slack"][0] and disk["breaks"] == rows["breaks"][0], output
        assert result["pushes"] == [] and left == [], output
    elif case == "clear, slack layer edited":
        assert disk["slack"] == rows["slack"][1] and disk["breaks"] == rows["breaks"][0], output
        assert result["pushes"] == [], output
        assert [line.split(":")[0] for line in left] == ["Optical slack"], output
    elif case == "clear, automatic group editing":
        assert disk["slack"] == rows["slack"][1] and disk["breaks"] == rows["breaks"][1], output
        assert result["pushes"] == [], output
        assert sorted(line.split(":")[0] for line in left) == ["Fiber break", "Optical slack"], output
    else:
        assert disk["slack"] == rows["slack"][1] and disk["breaks"] == rows["breaks"][0], output
        assert result["editing"]["slack"], output
        assert opened == ["The slack loops, fibre breaks and slack totals of the cut cable now follow its parts in "
                          "your unsaved edits of Optical slack: save Optical slack to keep them."], output


@pytest.mark.parametrize("mode", ["auto", "buffered"])
def test_save_layer_edits_then_rollback_leaves_the_rows_on_the_part_that_kept_the_cable_and_says_so(tmp_path, mode):
    """Save Layer Edits in a transaction group keeps the layers editing: the pass writes into the user's sessions
    at once and the message bar names the layers to save. Their Rollback then takes the moves back with their
    other edits, and on disk every loop and break still names C-1 (mutant: the pass waits for every new part's
    feature number, which an automatic group lists as an add until the session ends)."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, stop=False, then="rollback", edit_others=True)
    assert len(result["passes"]) == 1, output
    assert any(text.startswith("The slack loops, fibre breaks and slack totals of the cut cable now follow its parts"
                               " in your unsaved edits of ") for text in result["pushes"]), output
    assert _on_the_kept_part(result), output
    assert sorted(result["disk"]["cables"]) == sorted(["u-c1"] + result["new"]), "the cut was saved\n" + output


def test_unload_moves_a_saved_cut_first_and_leaves_no_connection_or_timer(tmp_path):
    """The plugin unloaded right after the save, before the event loop turned: the queue is detached first, and
    its pass moves the loops, breaks, relation and pass-through record while every commit-time hook is still
    attached; afterwards the cable layer and the project have the receivers they had before initGui, and no
    timer of the queue runs."""
    result, output = _drive(tmp_path, mode="disabled", then="unload")
    assert _moved(result), output
    assert result["order"][:2] == ["PendingCuts", "pass"], output
    assert result["order"].index("pass") < min(result["order"].index(name) for name in (
        "LengthSync", "IdentitySync", "LinkSync", "CommitDispatch")), output
    cables = result["disk"]["cables"]
    new_uuid = next(uuid for uuid in cables if uuid != "u-c1")
    assert [m.get("member_uuid") for m in result["relations"]["relations"][0]["cables"]] == [new_uuid, "u-c1"], (
        output)
    receivers = result["receivers"]
    assert receivers["cut"]["cable_saved"] > receivers["plain"]["cable_saved"], "premise: the queue connected"
    assert receivers["unloaded"] == receivers["plain"], output
    assert result["timers"]["unloaded"] <= result["timers"]["plain"], output
    assert result["timers"]["queue_timer_active"] is False, output
    assert result["queue_left"] == "None" and result["queue_holds"] == [False, False, False, False], output


@pytest.mark.parametrize("mode", ["auto", "buffered"])
def test_in_a_transaction_group_the_pass_saves_the_group_once(tmp_path, mode):
    """An automatic and a buffered transaction group, the cable layer saved: one pass moves the loops and breaks
    in one session of the group, which starts editing once (the poles, which nothing writes, start with it), where
    the group started for each layer the pass wrote, twice; each part's slack total is its own loops."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode)
    assert len(result["passes"]) == 1, output
    assert _moved(result), output
    cables = result["disk"]["cables"]
    new_uuid = next(uuid for uuid in cables if uuid != "u-c1")
    assert (cables["u-c1"][1], cables[new_uuid][1]) == pytest.approx((40.0, 25.0)), output
    assert result["starts"]["poles"] == 1, output


@pytest.mark.parametrize("mode", ["auto", "buffered"])
def test_an_error_as_the_pass_saves_its_session_of_a_group_ends_the_session(tmp_path, mode):
    """An automatic and a buffered transaction group, the cable layer saved, and the save of the pass's session of
    the group stops with an error: the session ends, so no layer is left editing and every loop and break still
    names C-1; the message bar says what failed, and the log that the parts' slack totals stay as the cut set them
    (mutants: a session whose save stopped with an error is left open; its moves are not taken as refused, and the
    log says nothing of the totals)."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, raise_at_save=True)
    assert not any(result["editing"].values()), output
    assert _on_the_kept_part(result), output
    assert [text for text in result["pushes"] if "the test's error" in text], output
    assert [line for line in result["warnings"] if "did not follow its parts" in line], output


@pytest.mark.parametrize("mode", MODES)
def test_a_slack_layer_whose_data_source_refuses_the_move_keeps_its_loops_and_the_breaks_still_move(tmp_path, mode):
    """The slack layer's GeoPackage refuses any change of the loop at 0 (a trigger), at once in an automatic group,
    which writes each change through, and at the save otherwise: every loop stays on C-1, the parts' slack totals
    stay as the cut set them, not every loop's on C-1, the message names the slack layer, and the breaks still move
    (mutant: when the pass's session of the group cannot be saved, nothing is written again layer by layer)."""
    _skip_without(mode)
    result, output = _drive(tmp_path, mode=mode, refuse_update="s-0")
    rows = _rows(result)
    assert result["disk"]["slack"] == rows["slack"][1], output
    assert result["disk"]["breaks"] == rows["breaks"][0], output
    cables = result["disk"]["cables"]
    new_uuid = next(uuid for uuid in cables if uuid != "u-c1")
    assert (cables["u-c1"][1], cables[new_uuid][1]) == pytest.approx((40.0, 25.0)), output
    assert [text for text in result["pushes"] if "Optical slack" in text], output


# ---------------------------------------------------------------------------
# Who still holds the cable's FiberQ ID after the saves, in a child process, in each edit mode
# ---------------------------------------------------------------------------

HOLDERS = r'''
import contextlib
import json
import os
import sqlite3
import sys
import time

REPO = @@REPO@@
CFG = json.loads(@@CFG@@)
sys.path[:0] = [REPO, os.path.join(REPO, "tests")]

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsFeature,
                       QgsGeometry, QgsPointXY, QgsProject, QgsVectorFileWriter, QgsVectorLayer)

QgsApplication.setPrefixPath("/usr", True)
APP = QgsApplication([], True)
APP.initQgis()

from qgis.PyQt.QtWidgets import QMessageBox

for _kind in ("critical", "warning", "information", "question"):
    setattr(QMessageBox, _kind, staticmethod(lambda *a, _k=_kind, **k: print("DIALOG", _k, a[1:3], flush=True)))

from support.fake_iface import FakeIface
from fiberq.addons.infrastructure_cut import InfrastructureCutTool
from fiberq.main_plugin import FiberQPlugin

X, Y = 2437000.0, 5365000.0
CABLE_FIELDS, SLACK_FIELDS, BREAK_FIELDS = @@FIELDS@@
HERE = os.getcwd()
NET = os.path.join(HERE, "network.gpkg")
AERIAL = os.path.join(HERE, "aerial.gpkg")
COPY = os.path.join(HERE, "copy.gpkg")


def table(path, name, geometry, fields, rows):
    mem = QgsVectorLayer("%s?crs=EPSG:3857&%s" % (geometry, fields), name, "memory")
    feats = []
    for geom, attrs in rows:
        feat = QgsFeature(mem.fields())
        feat.setGeometry(geom)
        for key, value in attrs.items():
            feat.setAttribute(key, value)
        feats.append(feat)
    if feats:
        assert mem.dataProvider().addFeatures(feats)[0]
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    if os.path.exists(path):
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    error = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsCoordinateTransformContext(), options)
    assert error[0] == QgsVectorFileWriter.WriterError.NoError, error


def line(*xs, y=0.0):
    return QgsGeometry.fromPolylineXY([QgsPointXY(X + x, Y + y) for x in xs])


def point(x, y=0.0):
    return QgsGeometry.fromPointXY(QgsPointXY(X + x, Y + y))


def spin(seconds=1.0):
    end = time.time() + seconds
    while time.time() < end:
        APP.processEvents()
        time.sleep(0.005)


project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
project.setEllipsoid("EPSG:7030")
if CFG["mode"] == "auto":
    if hasattr(project, "setTransactionMode"):
        from qgis.core import Qgis
        project.setTransactionMode(Qgis.TransactionMode.AutomaticGroups)
    else:
        project.setAutoTransaction(True)

table(NET, "Underground_cables", "LineString", CABLE_FIELDS, [
    (line(0, 200, 400), {"naziv": "C-1", "od": "P-1", "do": "P-2", "duzina_m": 291.34, "slack_m": 65.0,
                         "total_len_m": 356.34, "fiberq_uuid": "u-c1"}),
    (line(0, 300, y=500), {"naziv": "C-2", "od": "P-3", "do": "P-4", "duzina_m": 218.5, "slack_m": 0.0,
                           "total_len_m": 218.5, "fiberq_uuid": "u-c2"})])
cables = QgsVectorLayer("%s|layername=Underground_cables" % NET, "Underground cables", "ogr")
LINK = {"cable_layer_id": cables.id(), "cable_fid": 1, "cable_uuid": "u-c1"}
table(NET, "Optical_slack", "Point", SLACK_FIELDS,
      [(point(x, 2.0), dict(LINK, tip="Terminal", duzina_m=metres, lokacija="Objekat", strana="od",
                            fiberq_uuid="s-%d" % x))
       for x, metres in ((0, 20.0), (100, 5.0), (250, 30.0), (400, 10.0))])
table(NET, "Fiber_break", "Point", BREAK_FIELDS,
      [(point(x, 1.0), dict(LINK, naziv="Fiber break", distance_m=float(x), fiberq_uuid="b-%d" % x))
       for x in (50, 300)])
if CFG.get("aerial") is True:
    table(AERIAL, "Aerial_cables", "LineString", CABLE_FIELDS, [])
COPIED = [(line(0, 200, 400), {"naziv": "C-1", "slack_m": 65.0, "fiberq_uuid": "u-c1"})]
if CFG.get("namesake") is True:
    # The Preview Map's copy of the cables: another data source, the same layer name, every ID.
    table(COPY, "Underground_cables", "LineString", CABLE_FIELDS, COPIED)
if CFG.get("backup"):
    # A copy of the cable table kept in the aerial cables' GeoPackage (a backup of the project's, say).
    table(AERIAL, "Underground_cables", "LineString", CABLE_FIELDS, COPIED)


def memory(name):
    """A memory layer ``name`` of cables, ``COPIED`` in it for the copy of the cables."""
    layer = QgsVectorLayer("LineString?crs=EPSG:3857&%s" % CABLE_FIELDS, name, "memory")
    if name == "Underground cables":
        feature = QgsFeature(layer.fields())
        feature.setGeometry(COPIED[0][0])
        for key, value in COPIED[0][1].items():
            feature.setAttribute(key, value)
        assert layer.dataProvider().addFeatures([feature])[0]
    return layer


# The cable layer reads its GeoPackage again, now that every table is written, as in the child above.
cables.setDataSource("%s|layername=Underground_cables" % NET, "Underground cables", "ogr")
slack = QgsVectorLayer("%s|layername=Optical_slack" % NET, "Optical slack", "ogr")
breaks = QgsVectorLayer("%s|layername=Fiber_break" % NET, "Fiber break", "ogr")
layers = [cables, slack, breaks]
aerial = None
if CFG.get("aerial") == "memory":
    aerial = memory("Aerial cables")
    layers.append(aerial)
elif CFG.get("aerial"):
    aerial = QgsVectorLayer("%s|layername=Aerial_cables" % AERIAL, "Aerial cables", "ogr")
    layers.append(aerial)
if CFG.get("namesake") == "memory":
    layers.append(memory("Underground cables"))
elif CFG.get("namesake"):
    layers.append(QgsVectorLayer("%s|layername=Underground_cables" % COPY, "Underground cables", "ogr"))
if CFG.get("backup"):
    layers.append(QgsVectorLayer("%s|layername=Underground_cables" % AERIAL, "Underground cables", "ogr"))
for layer in layers:
    assert layer.isValid(), layer.name()
project.addMapLayers(layers)

FiberQPlugin._run_schema_migrations = lambda self: None
plugin = FiberQPlugin(FakeIface())
plugin.initGui()
plugin.iface.mapCanvas().setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
SAVES = []


def save(layer, stop=True):
    SAVES.append([layer.name(), layer.commitChanges(stop), list(layer.commitErrors())[:4]])
    spin(0.5)


def edit(layer):
    assert layer.isEditable() or layer.startEditing(), layer.name()


def paste(target, original, name):
    """QGIS's Paste Features of ``original`` into ``target``: its attributes by name, never the fid."""
    copy = QgsFeature(target.fields())
    copy.setGeometry(QgsGeometry(original.geometry()))
    for field in target.fields().names():
        if field != "fid" and field in original.fields().names():
            copy.setAttribute(field, original[field])
    copy.setAttribute("naziv", name)
    target.beginEditCommand("Features pasted")
    assert target.addFeature(copy), "the paste"
    target.endEditCommand()
    return copy.id()


def add(layer, geometry, **attrs):
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for key, value in attrs.items():
        feature.setAttribute(key, value)
    assert layer.addFeature(feature), "the add"
    return feature


CASE = CFG["case"]
target, y = 1, 0.0
HOLDER = None
if CASE == "paste":
    # An unsaved paste of C-1 in Aerial cables, in another GeoPackage.
    edit(aerial)
    HOLDER = paste(aerial, cables.getFeature(1), "A-copy")
elif CASE == "settled":
    # W, with an ID typed on it and a loop of its own, added and stored with Save Layer Edits, which keeps the
    # layers editing; then pasted, and W cut.
    edit(cables)
    add(cables, line(0, 200, 400, y=900), naziv="W-1", slack_m=30.0, fiberq_uuid="u-w1")
    save(cables, stop=False)
    target = next(f.id() for f in cables.getFeatures() if f["naziv"] == "W-1")
    edit(slack)
    add(slack, point(50, 902), tip="Terminal", duzina_m=30.0, lokacija="Objekat", strana="od",
        cable_layer_id=cables.id(), cable_fid=target, cable_uuid="u-w1", fiberq_uuid="s-w")
    save(slack, stop=False)
    edit(cables)
    HOLDER = paste(cables, cables.getFeature(target), "pasted")
    y = 900.0
elif CASE == "typed":
    # S added with no ID and stored with Save Layer Edits, which gives it one; then C-1's ID typed on it.
    edit(cables)
    add(cables, line(0, 300, y=900), naziv="S", slack_m=0.0)
    save(cables, stop=False)
    HOLDER = next(f.id() for f in cables.getFeatures() if f["naziv"] == "S")
    edit(cables)
    cables.beginEditCommand("typed")
    assert cables.changeAttributeValue(HOLDER, cables.fields().indexOf("fiberq_uuid"), "u-c1"), "the typed ID"
    cables.endEditCommand()
edit(cables)
tool = InfrastructureCutTool(plugin.iface, plugin)
CUT = tool._split_feature_at_point(cables, cables.getFeature(target), QgsPointXY(X + 160.0, Y + y))
SAID = {push: [str(call.args[-1]) for call in getattr(plugin.iface.messageBar(), push).call_args_list]
        for push in ("pushSuccess", "pushWarning")}
for layer in [cables] + [layer for layer in layers if layer is not cables]:
    if layer.isEditable():
        save(layer)
spin()


def on_disk(path, name, columns):
    with contextlib.closing(sqlite3.connect("file:%s?mode=ro" % path, uri=True)) as db:
        return [list(row) for row in db.execute(
            'SELECT %s FROM "%s" ORDER BY fid' % (", ".join('"%s"' % c for c in columns), name))]


RESULT = {"cut": bool(CUT), "said": SAID, "holder": HOLDER, "target": target, "saves": SAVES,
          "cables": on_disk(NET, "Underground_cables", ("fid", "naziv", "fiberq_uuid", "slack_m")),
          "slack": {r[0]: r[1:] for r in on_disk(NET, "Optical_slack", ("fiberq_uuid", "cable_fid", "cable_uuid"))},
          "breaks": {r[0]: r[1:] for r in on_disk(NET, "Fiber_break", ("fiberq_uuid", "cable_fid", "cable_uuid"))},
          "aerial": [] if aerial is None else (
              [[f.id(), f["naziv"], f["fiberq_uuid"]] for f in aerial.getFeatures()] if CFG["aerial"] == "memory"
              else on_disk(AERIAL, "Aerial_cables", ("fid", "naziv", "fiberq_uuid")))}
print("RESULT " + json.dumps(RESULT, default=str), flush=True)
plugin.unload()
print("DONE", flush=True)
sys.stdout.flush()
os._exit(0)
'''


def _holders(tmp_path, **cfg):
    script = tmp_path / "holders.py"
    script.write_text(HOLDERS.replace("@@REPO@@", repr(REPO_ROOT)).replace("@@CFG@@", repr(json.dumps(cfg)))
                      .replace("@@FIELDS@@", repr((CABLE_FIELDS, SLACK_FIELDS, BREAK_FIELDS))), encoding="utf-8")
    code, result, output = run_driver(tmp_path, script)
    assert code == 0 and result is not None, "the child exited %s (-11 is SIGSEGV):\n%s" % (code, output)
    assert "DONE" in output, output
    assert result["cut"] is True and all(ok for _name, ok, _errors in result["saves"]), output
    return result, output


def _shared_with(result, layer, fid):
    """True when the cut said that the cable's FiberQ ID is also used by the feature ``fid`` of ``layer`` alone,
    and promised nothing."""
    warned = result["said"]["pushWarning"]
    if result["said"]["pushSuccess"] or len(warned) != 1:
        return False
    return warned[0].partition(" used by ")[2].partition(", so ")[0] == "'%s' feature %d" % (layer, fid)


def _followed(result):
    """True when the cut said that the rows follow the two parts, and said nothing else."""
    said = result["said"]
    if said["pushWarning"] or len(said["pushSuccess"]) != 1:
        return False
    return said["pushSuccess"][0].endswith(" follow the two parts.")


HOLDER_MODES = ["plain", "auto"]


@pytest.mark.parametrize("mode", HOLDER_MODES)
def test_an_unsaved_copy_in_a_third_data_source_beside_a_namesake_copy_keeps_the_slack_and_rows_on_one_part(
        tmp_path, mode):
    """C-1 pasted, unsaved, into Aerial cables of another GeoPackage, and the Preview Map's same-named copy of
    the cables loaded from a third: the save of the aerial cables reads only the copy's layers of that name in the
    data sources it does not share, never C-1's own layer, so the paste keeps C-1's FiberQ ID. The cut keeps all
    65 m on the part that keeps C-1, says that the ID is also used by the aerial copy alone, and queues nothing,
    so after both saves every loop and break still names C-1. In both edit modes; in an automatic group the paste
    has its saved fid at once. The cut said that the rows follow and shared the slack out, 40 and 25, and the save
    moved the rows to the new part beside a copy still holding C-1's ID."""
    result, output = _holders(tmp_path, mode=mode, case="paste", aerial=True, namesake=True)
    assert _shared_with(result, "Aerial cables", result["holder"]), output
    assert result["aerial"] == [[1, "A-copy", "u-c1"]], output
    totals = {row[2]: row[3] for row in result["cables"] if row[1] == "C-1"}
    assert sorted(totals.values()) == pytest.approx([0.0, 65.0]) and totals["u-c1"] == pytest.approx(65.0), output
    assert {key: row[1] for key, row in {**result["slack"], **result["breaks"]}.items()} == dict.fromkeys(
        ("s-0", "s-100", "s-250", "s-400", "b-50", "b-300"), "u-c1"), output


@pytest.mark.parametrize("mode", HOLDER_MODES)
def test_an_unsaved_copy_in_a_third_data_source_with_no_namesake_gives_way_at_its_save(tmp_path, mode):
    """The same paste with no same-named copy loaded: the save of the aerial cables reads C-1's layer, names C-1
    the original and gives the paste an ID of its own, so the cut shares the slack out, 40 and 25, says that the
    rows follow, and the loops and the break along the new part name it once the cable layer is saved (guard;
    mutant: a waiting copy in another data source always counts)."""
    result, output = _holders(tmp_path, mode=mode, case="paste", aerial=True)
    assert _followed(result), output
    pasted = [row[2] for row in result["aerial"]]
    new = [row for row in result["cables"] if row[1] == "C-1" and row[2] != "u-c1"]
    assert len(pasted) == 1 and len(new) == 1 and pasted[0] not in ("u-c1", new[0][2]), output
    totals = {row[2]: row[3] for row in result["cables"] if row[1] == "C-1"}
    assert (totals["u-c1"], totals[new[0][2]]) == pytest.approx((40.0, 25.0)), output
    named = {key: row[1] for key, row in {**result["slack"], **result["breaks"]}.items()}
    assert named == {"s-0": new[0][2], "s-100": new[0][2], "b-50": new[0][2], "s-250": "u-c1", "s-400": "u-c1",
                     "b-300": "u-c1"}, output


def _gave_way(result, output):
    """The cut said that the rows follow; the paste in Aerial cables got an ID of its own at its save; the parts of
    C-1 hold 40 and 25 m, and the loops and the break along the new part name it."""
    assert _followed(result), output
    pasted = [row[2] for row in result["aerial"]]
    new = [row for row in result["cables"] if row[1] == "C-1" and row[2] != "u-c1"]
    assert len(pasted) == 1 and len(new) == 1 and pasted[0] not in ("u-c1", new[0][2]), output
    totals = {row[2]: row[3] for row in result["cables"] if row[1] == "C-1"}
    assert (totals["u-c1"], totals[new[0][2]]) == pytest.approx((40.0, 25.0)), output
    named = {key: row[1] for key, row in {**result["slack"], **result["breaks"]}.items()}
    assert named == {"s-0": new[0][2], "s-100": new[0][2], "b-50": new[0][2], "s-250": "u-c1", "s-400": "u-c1",
                     "b-300": "u-c1"}, output


@pytest.mark.parametrize("mode", HOLDER_MODES)
def test_an_unsaved_copy_in_a_geopackage_that_keeps_a_copy_of_the_cable_layer_gives_way_at_its_save(tmp_path, mode):
    """C-1 pasted, unsaved, into Aerial cables of another GeoPackage, which also keeps a copy of the cable table,
    loaded beside it under the cable layer's name (a backup of the project's GeoPackage, say). The save of the aerial
    cables reads the layers of its own GeoPackage, where the copy of C-1 holds the ID, and gives the paste an ID of
    its own: the cut shares the slack out, 40 and 25, says that the rows follow, and the loops and the break along
    the new part name it once the cable layer is saved. The cut said that the ID was also used by the aerial copy,
    kept the 65 m on the part that keeps C-1's ID and moved no row, though the paste had an ID of its own once
    saved."""
    result, output = _holders(tmp_path, mode=mode, case="paste", aerial=True, backup=True)
    _gave_way(result, output)


@pytest.mark.parametrize("mode", HOLDER_MODES)
def test_an_unsaved_copy_in_a_memory_layer_beside_a_memory_copy_of_the_cables_gives_way_at_its_save(tmp_path, mode):
    """C-1 pasted, unsaved, into Aerial cables held in memory, beside a copy of the cables held in memory under
    the cable layer's name. Every memory layer of the session is one data source: the save of the aerial cables
    reads the copy, which holds C-1's ID, and gives the paste an ID of its own, so the cut shares the slack out,
    40 and 25, and says that the rows follow. The cut said that the ID was also used by the aerial copy, kept the
    65 m on the part that keeps C-1's ID and moved no row."""
    result, output = _holders(tmp_path, mode=mode, case="paste", aerial="memory", namesake="memory")
    _gave_way(result, output)


@pytest.mark.parametrize("mode", HOLDER_MODES)
def test_a_cable_stored_by_save_layer_edits_and_pasted_gives_its_loop_to_the_part_it_lies_on(tmp_path, mode):
    """W, a cable with an ID typed on it and a 30 m loop of its own, added and stored with Save Layer Edits, which
    keeps the layers editing; then pasted, unsaved, and W cut: the save names W the original and gives the paste an
    ID of its own, so the cut says that the rows follow, and once saved the loop names the new part it lies on, which
    holds the 30 m. In an automatic group the edit buffer still lists W among its adds after that save; the cut
    took W for unsaved there, said that the paste uses the ID too and kept the 30 m on the part that keeps W's ID,
    away from the loop (Validate B3)."""
    result, output = _holders(tmp_path, mode=mode, case="settled")
    assert _followed(result), output
    parts = {row[2]: (row[0], row[3]) for row in result["cables"] if row[1] == "W-1"}
    pasted = [row[2] for row in result["cables"] if row[1] == "pasted"]
    assert len(parts) == 2 and len(pasted) == 1 and pasted[0] not in parts, output
    new_uuid = next(uuid for uuid in parts if uuid != "u-w1")
    assert (parts["u-w1"][1], parts[new_uuid][1]) == pytest.approx((0.0, 30.0)), output
    assert result["slack"]["s-w"] == [parts[new_uuid][0], new_uuid], output


@pytest.mark.parametrize("mode", HOLDER_MODES)
def test_a_cable_whose_id_was_typed_on_a_cable_stored_by_save_layer_edits_keeps_its_slack_and_rows(tmp_path, mode):
    """S added with no ID and stored with Save Layer Edits, which gives it one and keeps the layers editing; then
    C-1's FiberQ ID typed on S, and C-1 cut: S is a saved cable, which the save leaves holding the ID, so the cut
    keeps all 65 m on the part that keeps C-1, says that the ID is also used by S, and every loop and break still
    names C-1. In an automatic group the edit buffer still lists S among its adds after that save; the cut took S
    for unsaved there, shared the slack out, 40 and 25, and said that the rows follow, which the save did not do."""
    result, output = _holders(tmp_path, mode=mode, case="typed")
    assert _shared_with(result, "Underground cables", result["holder"]), output
    totals = {(row[1], row[2]): row[3] for row in result["cables"]}
    assert totals[("S", "u-c1")] == pytest.approx(0.0) and totals[("C-1", "u-c1")] == pytest.approx(65.0), output
    assert {key: row[1] for key, row in {**result["slack"], **result["breaks"]}.items()} == dict.fromkeys(
        ("s-0", "s-100", "s-250", "s-400", "b-50", "b-300"), "u-c1"), output
