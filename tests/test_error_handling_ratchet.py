"""A handler that writes nothing anywhere is not error handling.

``FIBERQ_LOG_LEVEL`` defaults to WARNING, so ``except Exception as e:
logger.debug(...)`` reaches no log panel, no message bar and no user. It is
``pass`` with a comment. There were 816 handlers of that shape when this gate
was written; that figure is history and does not move. The live count is
``SILENCE_CEILING`` below -- what test D asserts by equality, and the one place
the number is maintained.

WP4's reliability work does not pretend it will fix all of them. It hardens the
operations that **write, export, import or migrate data** -- where a swallowed
error costs the user work rather than a cosmetic glitch -- and leaves styling,
dialogs and the preview alone. That is a promise about a specific list of
functions, so this file is the list, written down and enforced.

Four things are checked, and the fourth is the one that stops the other three
being quietly outgrown:

**A.** No silent handler on a hardened path, beyond what ``ALLOWED_SILENT``
still permits.

**B.** No allowance is looser than the code needs. An entry saying 5 where only
3 remain fails here, so the lists can only ever shrink. This is the ratchet: a
branch that fixes two handlers must come here and lower the number, which is
also where it is forced to notice the ones it did not fix.

**C.** No write call on a hardened path throws away its result. QGIS answers
``commitChanges()``, ``addFeature()`` and friends with a bool that says whether
the data reached the provider; discarding it turns a failed save into a success
message.

**D.** Package-wide, the number of silent handlers tracks a pinned count exactly
and no bare ``except:`` ever appears. The handlers outside the hardened
functions are out of scope for 4.2, but out of scope is not a licence to add
more -- nor to bank the ones a branch removes as headroom for the next.

**E.** The scanner is run against a seeded module holding one of each defect,
one of each correct form, and one of each way a defect might try to leave the
gate, because a check that has never fired is not a check.

Keying. Allowances are keyed by ``(path, qualname)``, never by line number: a
branch that fixes one handler moves every line below it, and a line-keyed list
would have to be rewritten wholesale on every edit, which is how allowlists stop
being read. A qualname that disappears is a failure, not a free pass, so
renaming a hardened function cannot silently empty the list.

Attribution. A finding inside a nested ``def`` is charged to the nearest
enclosing hardened function. Moving a swallow into a closure is not a fix.

Swallow-and-return is **not** counted, and that is a real blind spot worth
knowing before you trust a green run. ``except Exception: return None`` responds
to the caller, so :func:`is_silent` scores it zero -- which is the build plan's
own census rule ("body only pass/debug/continue/break"), and widening it would
move about 107 handlers package-wide and re-open the claim arithmetic. The cost
today is eight handlers inside hardened functions that this gate reads as
already clean: ``data_manager.py:69, :138, :217``,
``relations_manager.py:68, :220``, ``color_manager.py:124`` -- every site R5's
row names -- plus ``routing.py:229, :350``, which are R8's. Those
two rows are carried by their own behaviour tests, not by this file. Do not read
an empty ALLOWED row for them as "nothing to do".

What this file cannot tell you. It proves nothing is silent; it cannot prove the
handling that replaced the silence is *right*. That is each branch's own
behaviour tests, which fail on v1.5.0 and pass after. A ratchet alone would be
satisfied by rewriting ``logger.debug`` as ``logger.warning`` and changing
nothing the user sees. Nor can it follow an arbitrary refactor: a body moved
into a *sibling* method leaves the gate, where a body moved into a nested
``def`` does not. A branch whose diff deletes allowance rows it did not
obviously fix is a branch to read twice.

Pure AST: no QGIS, no Qt, milliseconds.
"""
import ast
import pathlib

REPO = pathlib.Path(__file__).resolve().parent.parent
PACKAGE = REPO / "fiberq"

#: Logging that reaches nobody in a default install. ``FIBERQ_LOG_LEVEL``
#: defaults to WARNING and ``logger.py`` applies it to both the logger and the
#: QgsLogHandler, so DEBUG *and* INFO are filtered out before they reach the
#: panel: measured inside qgis/qgis:4.0-trixie, ``isEnabledFor(INFO)`` is False.
#: ``info`` is listed for that reason -- otherwise ``s/logger.debug/logger.info/``
#: would carry a handler out of this gate for the price of one word.
_DEBUG_CALLS = frozenset({"debug", "info", "log_debug", "log_info"})

#: QGIS writes that answer with a bool nobody is obliged to read. ``writeEntry``
#: is deliberately absent: it only edits the in-memory project and returns True
#: even for an empty key, so checking it would be noise rather than safety.
WRITE_CALLS = frozenset({
    "addAttributes",
    "addFeature",
    "addFeatures",
    "changeAttributeValue",
    "changeGeometry",
    "commitChanges",
    "deleteFeature",
    "deleteFeatures",
    "updateFeature",
})

#: FiberQ's own helpers that answer with a bool saying whether the write
#: happened. Section 2.3's R2 counts their discarded returns among the failures
#: the GeoPackage auto-save hides, and a rule keyed on QGIS method names alone
#: would never see them: the value thrown away is FiberQ's, not QGIS's.
FIBERQ_WRITE_CALLS = frozenset({
    "export_one_layer_to_gpkg",
    "save_all_layers_to_gpkg",
})

#: The functions behind the operations WP4 4.2 hardens, from section 2.3 of the
#: build plan. Every entry was resolved from that plan's line references and
#: must keep resolving: see ``test_the_hardened_set_still_names_real_code``.
CRITICAL = {
    # R9
    "fiberq/addons/fiber_break.py": frozenset({
        "FiberBreakTool._record_break",
        "FiberBreakTool.canvasReleaseEvent",
        # v1.8.0, unclaimed: the measure _record_break made itself, a function
        # of its own now, which Cut infrastructure's pass after the save uses
        # to measure a break on a cut part again.
        "distance_along",
    }),
    # U9: the link storage R12 depends on -- a picture QGIS 4 can finally open
    # is no use if the QGIS 3 save dropped the link. Same precedent as U6's
    # gpkg_target: an unclaimed module a claimed path rests on.
    "fiberq/core/feature_links.py": frozenset({
        "_read_all",
        "_read_legacy",
        "_write_all",
        "link_clear",
        "link_get",
        "link_set",
    }),
    # R11
    "fiberq/dialogs/schematic_dialog.py": frozenset({
        "OpticalSchematicDialog._center_on",
        "OpticalSchematicDialog._drop_highlight",
    }),
    # R12
    "fiberq/utils/image_watcher.py": frozenset({
        "CanvasImageClickWatcher._show_picture_under",
        "CanvasImageClickWatcher.eventFilter",
    }),
    # R5. save_color_catalogs held TWO swallows -- one on the delegation, one
    # on the duplicate write it fell through to -- and the gate watched neither.
    "fiberq/core/color_manager.py": frozenset({
        "ColorManager.load_color_catalogs",
        "ColorManager.save_color_catalogs",
    }),
    # R5. save_latent and save_color_catalogs were never in here, so half the
    # defect was never watched: the gate saw the relations save and neither of
    # the other two, although all three had the identical swallow.
    "fiberq/core/data_manager.py": frozenset({
        "DataManager.load_color_catalogs",
        "DataManager.load_latent",
        "DataManager.load_relations",
        "DataManager.save_color_catalogs",
        "DataManager.save_latent",
        "DataManager.save_relations",
    }),
    # U6: the pure pre-flight and naming rules both export paths depend on;
    # and Q18 (v1.6.0 QA, a follow-up of U6): the plan both make before they
    # write -- the allow-list of what a layer reads (another file by the
    # driver that opens it) and of the file a table may be offered from, which
    # unused tables are offered, what the file holds, whether it changed while
    # the question was open, a path read two ways, and what a failed overwrite
    # left of the old table.
    "fiberq/core/gpkg_target.py": frozenset({
        "TablePlan",
        "_ambiguous",
        "_gdal_reads",
        "_modules",
        "_names_sql",
        "_offerable",
        "_ogr_reads",
        "_other_file",
        "_plain_local_file",
        "_read_only",
        "_reads_only_itself",
        "_sqlite_reads_only_itself",
        "_uri",
        "_virtual_modules",
        "_web_only",
        "existing_tables",
        "file_identity",
        "flatten_name",
        "free_name",
        "gpkg_target_problem",
        "is_geopackage",
        "is_reserved",
        "plan_tables",
        "read_contents",
        "same_file",
        "sqlite_fold",
        "styled_tables",
        "table_in_use",
        "table_name_for",
        "table_state",
        "tables_read",
        "unambiguous",
        "understood",
        "used_tables",
    }),
    # R1, R2, R3. export_active_layer and _do_export are THE export path now
    # that main_plugin's duplicate is deleted; neither was named here before,
    # so the one that actually ran was the one the gate did not watch.
    "fiberq/core/export_manager.py": frozenset({
        "ExportManager._do_export",
        "ExportManager.export_active_layer",
        "ExportManager._ask_where_to_save",
        "ExportManager._export_one_layer",
        "ExportManager._project_entry",
        "ExportManager._project_is_unreadable",
        "ExportManager._replace_with_fresh_layer",
        "ExportManager._repoint",
        # v1.8.0, unclaimed (WP5-FU-2): whether the move into a GeoPackage
        # keeps the fids FiberQ Undo's places in the layer go by.
        "_written_as_read",
        "ExportManager._save_style",
        "ExportManager._write_layer",
        "ExportManager._write_metadata",
        "ExportManager._write_metadata_table",
        "ExportManager.export_one_layer_to_gpkg",
        "ExportManager.save_all_layers_to_gpkg",
        "_writer_result",
        # Q18: the plan, the question about unused tables, the old styles of a
        # replaced table, the stored path and what the success message says;
        # the file read before the plan, and the overwrite that says what a
        # failed write left of the old table; the file and the project looked
        # at again after the answer, the project's layers as the plan reads
        # them and the GDAL driver of another file one reads, and auto-save's
        # hook held while a save plans, asks and writes.
        "ExportManager._auto_save_moves",
        "ExportManager._clear_styles",
        "ExportManager._plan",
        "ExportManager._remember_target",
        "ExportManager._run_writer",
        "ExportManager._table_state",
        "ExportManager._target_contents",
        "ExportManager._unchanged",
        "ExportManager._write_over",
        "_AutoSaveHold",
        "_identify",
        "_listed",
        "_project_state",
        "_reader",
        "_release_held",
        # v1.8.0, unclaimed: the commit of every layer a save may move, before
        # the first one moves (Save all and export_planned_layers).
        "_saved_first",
        "action_title",
        "ask_about_unused_tables",
        "auto_save_held",
        "defer_auto_save",
        "export_planned_layers",
        "hold_auto_save",
        "plan_gpkg_tables",
        "push_saved",
        "saved_report",
        "unused_tables_question",
    }),
    # R1, R2, R7
    "fiberq/core/layer_manager.py": frozenset({
        # _copy_attributes holds the body; the public name is now the wrapper
        # that owns the error collector. Both are named so the split cannot
        # carry the handlers out of this gate's sight.
        "_copy_attributes",
        "_copy_attributes_between_layers",
    }),
    # R5: the one module in core/ that is allowed to touch QgsProject, because
    # the store IS the project. It owns the whole read-parse-default policy that
    # used to be written out four times, so a silent handler here would put the
    # defect back in all twelve places at once.
    "fiberq/core/project_store.py": frozenset({
        "quarantine_unreadable",
        "read_json_entry",
        "write_json_entry",
        "_report",
        "_report_write",
    }),
    # R5. Same gap on the save side as data_manager's.
    "fiberq/core/relations_manager.py": frozenset({
        "RelationsManager.load_latent",
        "RelationsManager.load_relations",
        "RelationsManager.save_latent",
        "RelationsManager.save_relations",
    }),
    # R8. CableManager.lay_cable holds the whole cable-laying write path and was
    # never named here, so the gate watched the two main_plugin wrappers that
    # swallowed its failures and not the code producing them. Q13/Q14,
    # unclaimed (v1.6.0 QA): Branch cables' column, its writes and its commit.
    "fiberq/core/cable_manager.py": frozenset({
        "CableManager.lay_cable",
        "CableManager.ensure_branch_index_field",
        "CableManager.compute_branch_indices_for_layer",
        "CableManager._write_branch_indices",
    }),
    # R6, R7; and Q13, unclaimed: the Route columns every route path adds.
    "fiberq/core/route_manager.py": frozenset({
        "RouteManager._ensure_route_fields",
        "RouteManager._add_imported_routes",
        "RouteManager._add_one_route",
        # The three the merge was split into. A new sibling method is a new
        # qualname, so without these rows an extract-a-helper refactor would
        # quietly carry its handlers out of this gate's sight.
        "RouteManager._chain_selected_routes",
        "RouteManager._set_merged_attributes",
        "RouteManager._write_merged_route",
        "RouteManager._route_parts",
        "RouteManager.change_route_type",
        "RouteManager.import_route_from_file",
        "RouteManager.merge_all_routes",
        # Q24, unclaimed: Import route reads every layer of the file, listed
        # by the first and reported on by the second.
        "RouteManager._import_sources",
        "RouteManager._say_left_out",
    }),
    # R9
    "fiberq/core/slack_manager.py": frozenset({
        "SlackManager._add_one_terminal_slack",
        "SlackManager._batch_allowed",
        # v1.8.0, unclaimed (WP5-FU-20.8): the refusal of a slack layer that
        # cannot be summed, moved here from _total_slack_onto_cable.
        "SlackManager._can_total",
        "SlackManager._endpoints_of",
        "SlackManager._generate_in_one_session",
        "SlackManager._generate_terminal_slacks",
        "SlackManager._ground_length",
        "SlackManager._location_at",
        "SlackManager._recompute_in_one_session",
        "SlackManager._record_slack_undo",
        "SlackManager._say_slacks_created",
        "SlackManager._slack_total",
        "SlackManager._stamp_uuid",
        "SlackManager._take_saved_ids",
        "SlackManager._terminal_slack",
        "SlackManager._total_slack_onto_cable",
        "SlackManager.generate_terminal_slack_for_selected",
        "SlackManager.recompute_slack_for_cable",
        # v1.8.0, unclaimed (WP5-FU-18): the re-total of the cables a save of
        # QGIS's own changed the slack loops of, one write per cable layer.
        "SlackManager.retotal_cables",
        "SlackManager._retotal_layer",
    }),
    # R7
    # R7. undo/redo, _ensure_editable, _commit, _stack_back and clear were never
    # named here, although that is where the decision to commit is actually
    # made: the gate watched the three helpers and not the state machine
    # driving them, and _unsaved lives in the state machine.
    "fiberq/core/undo_manager.py": frozenset({
        "FiberQUndoManager._commit",
        "FiberQUndoManager._ensure_editable",
        "FiberQUndoManager._stack_back",
        "FiberQUndoManager.clear",
        "FiberQUndoManager.redo",
        "FiberQUndoManager.undo",
        "FiberQUndoManager._add_feature",
        "FiberQUndoManager._delete_feature",
        "FiberQUndoManager._restore_feature",
        # v1.8.0, unclaimed (WP5-FU-2): FiberQ Undo follows its own features by
        # fid, through Change element type and the commits that save them, and
        # says when it cannot name one.
        "FiberQUndoManager.follow",
        "FiberQUndoManager._committed",
        "FiberQUndoManager._prune",
        "FiberQUndoManager._unwatch",
        "FiberQUndoManager._refuse",
        # ... a buffered transaction group's save only once it went through, or
        # once its call returned, leaving its wait open while the call runs,
        "FiberQUndoManager._confirmed",
        "FiberQUndoManager._ended",
        "_still_saving",
        "FiberQUndoManager._saving",
        "FiberQUndoManager._settle",
        "FiberQUndoManager._settle_all",
        "FiberQUndoManager._move",
        "_disconnect",
        # ... a place only in the layer it was recorded in, unless FiberQ moved
        # that layer into a GeoPackage,
        "_token",
        "_same_layer",
        "FiberQUndoManager.mark_of",
        "FiberQUndoManager.names",
        "FiberQUndoManager.moved_into_geopackage",
        # ... and does not vouch for a re-add beside the add it starts from.
        "_waits_holding",
        # v1.8.0, unclaimed: what it puts back of a slack loop or fibre break
        # follows the row to the part of a cut cable it was moved to.
        "FiberQUndoManager.relinked",
    }),
    # R4
    # R4. _export picks the writer and _measured_length / _note_lines are where
    # the counting lives, so a silent handler in any of them would put the
    # under-count straight back. _export_csv and _export_xlsx were already here.
    "fiberq/dialogs/bom_dialog.py": frozenset({
        "_BOMDialog._export",
        "_BOMDialog._measured_length",
        "_BOMDialog._note_lines",
        "_BOMDialog._remove_partial",
        "_BOMDialog._write_xlsx",
        "_BOMDialog._build",
        "_BOMDialog._export_csv",
        "_BOMDialog._export_xlsx",
        # Q25, unclaimed (v1.6.0 QA): the one place either export now touches
        # its target, and the only caller of _remove_partial.
        "_BOMDialog._write_file",
    }),
    # R10, R6: the geometry primitives Route correction and the importers rest on
    "fiberq/utils/geometry.py": frozenset({
        "geometry_point",
        "is_finite",
        "line_vertices",
        "transformed",
        # Q30, unclaimed (v1.6.0 QA): the bundle export's check of each
        # reprojected feature, which transformed() made before.
        "transform_in_place",
    }),
    # Q21, unclaimed (v1.6.0 QA): what a route end may sit on, read by Route
    # correction's check and by Correct, which writes the route -- the node
    # layers and their grid, the tests for a node and for another route, the
    # nearest node within 5 m on the ground, the cables and ducts at an end,
    # and the labels the messages name them by.
    "fiberq/core/route_ends.py": frozenset({
        "_PointGrid",
        "_cell",
        "_name_of",
        "_reach",
        "feature_label",
        "lines_at",
        "meets_a_node",
        "nearest_node",
        "node_index",
        "node_layers",
        "on_a_node",
        "route_index",
        "route_label",
        "routes_near",
        "touching_route",
    }),
    # R3, R5, R6, R7, R8, R10
    "fiberq/main_plugin.py": frozenset({
        "FiberQPlugin._add_imported_points",
        "FiberQPlugin._add_one_point",
        "FiberQPlugin._cables_behind",
        "FiberQPlugin.check_consistency",
        "FiberQPlugin.fix_route_to_pole",
        # Q21, unclaimed: Route correction's Select on map.
        "FiberQPlugin._show_route_finding",
        "FiberQPlugin._change_element_type",
        # v1.8.0, unclaimed: its pass-through marks, moved to the new element.
        "FiberQPlugin._retarget_latent_element",
        "FiberQPlugin._save_color_catalogs",
        "FiberQPlugin.delete_selected",
        "FiberQPlugin.export_all_features",
        "FiberQPlugin.export_selected_features",
        "FiberQPlugin.import_points",
        "FiberQPlugin.lay_cable",
        "FiberQPlugin.lay_cable_type",
    }),
    # R9
    "fiberq/tools/slack_tool.py": frozenset({
        "SlackPlaceTool._place_slack",
        "SlackPlaceTool._recompute",
        "SlackPlaceTool._slack_layer",
        "SlackPlaceTool.canvasReleaseEvent",
    }),
    # Q13, unclaimed (v1.6.0 QA): the identity column every placement and the
    # project-open migration ask for. It answered True for a column only an
    # edit buffer held, so it is gated from here so nothing in it goes quiet.
    # Q14, unclaimed: the backfill counted IDs that only an edit buffer held.
    "fiberq/utils/uuid_utils.py": frozenset({
        "ensure_uuid_field",
        "migrate_layer_uuids",
        "migrate_project_uuids",
    }),
    # Q13/Q14, unclaimed: the shared writes every placement tool, Split route
    # and the column adds go through. Nothing in here may be silent, by the
    # module's own rule; now the gate says so too.
    "fiberq/utils/errors.py": frozenset({
        "add_and_save",
        "add_columns",
        "check_commit",
        # WP5-FU-11, unclaimed: the commit that hands each new feature the fid
        # it was saved under, which FiberQ Undo records instead of a guess.
        "commit_and_take_ids",
        "_take_saved_ids",
        "_same_feature",
    }),
    # Q14, unclaimed: the restyle's rewrite of the old cable types.
    "fiberq/utils/field_aliases.py": frozenset({
        "_migrate_cable_type_values",
    }),
    # Q14, unclaimed: Split route's two-phase write.
    "fiberq/tools/breakpoint_tool.py": frozenset({
        "BreakpointTool._write_split",
    }),
    # R2
    "fiberq/ui/routing_ui.py": frozenset({
        "RoutingUI._added_while_held",
        "RoutingUI._ask_for_auto_gpkg",
        "RoutingUI._project_gpkg_path",
        "RoutingUI._set_project_gpkg_path",
        "RoutingUI._target_problem_text",
        "RoutingUI._on_layer_added_auto_gpkg",
        "RoutingUI._stop_watching_for_new_layers",
        "RoutingUI._toggle_auto_gpkg",
        "RoutingUI._untick",
        "RoutingUI.on_project_target_changed",
        "RoutingUI.settle_auto_gpkg",
    }),
    # R8. build_network_graph joins the two path builders: it held the same
    # dead asPolyline()/asMultiPolyline() fallback, so the graph build died on
    # the first multipart route and the two builders above it could only ever
    # answer "no path".
    "fiberq/utils/routing.py": frozenset({
        "build_network_graph",
        "build_path_across_joined_routes",
        "build_path_across_network",
    }),
    # v1.8.0, unclaimed: the one commit-time slot every vector layer has, and
    # its choice of the layers a save may write into. Every commit-time hook
    # writes from here, so nothing in it may go quiet.
    "fiberq/core/commit_dispatch.py": frozenset({
        "CommitDispatch._before_commit",
        "commit_targets",
        # v1.8.0, unclaimed (WP5-FU-18): the slot after a save, from which the
        # slack totals are written.
        "CommitDispatch._after_commit",
    }),
    # v1.8.0, unclaimed (WP5-FU-2): the commit-time hook that gives copies, split
    # parts and new features their own FiberQ ID, and its write. It writes into
    # the user's edit buffer from inside the save, so nothing in it may go quiet.
    "fiberq/core/identity_sync.py": frozenset({
        "IdentitySync.sweep",
        "IdentitySync._sweep",
        "IdentitySync._stamp",
        "IdentitySync._project_cleared",
    }),
    # v1.8.0, unclaimed (WP5-FU-20.8): the commit-time hook that keeps the cable
    # references of slack loops and fibre breaks, and what it and the slack and
    # break tools write: a row's references, a waiting cable's own FiberQ ID,
    # and the column a project open adds. They write into the user's edit
    # buffers, or the data source at open, so nothing in them may go quiet.
    "fiberq/core/link_sync.py": frozenset({
        "LinkSync.sweep",
        "LinkSync._project_cleared",
        "LinkSync._editing_started",
        # The heal of the relations and pass-through entries as the project is
        # saved: it writes them into the project being saved.
        "LinkSync._write_project",
        # v1.8.0, unclaimed (WP5-FU-18): a cable's slack total following the
        # slack loops QGIS's own tools change. What a save changes is noted
        # inside it, the cables are found again and re-totalled once it went
        # through, and fiberq_retotals holds that back until FiberQ's own slack
        # command is over.
        "LinkSync._collect",
        "LinkSync.after_commit",
        "LinkSync.retotal_noted",
        "LinkSync._cables",
        "LinkSync._retotal",
        "fiberq_retotals",
    }),
    # v1.8.0, unclaimed: the heal itself, which rewrites the relation and
    # pass-through entries the user made, keyed by the cables they name.
    "fiberq/core/link_entries.py": frozenset({
        "heal_entries",
    }),
    "fiberq/core/cable_links.py": frozenset({
        "ensure_link_field",
        # v1.8.0, unclaimed: the add of that column itself, through an SQLite
        # connection of its own or the provider in an update mode of its own.
        "_add_link_column",
        "_add_column_apart",
        "keep_links_in_buffer",
        "_keep_row",
        "_Keeper.write",
        "_stamp_target",
        "write_link",
        # The keeping through Save all and auto-save: it rewrites the rows a
        # move into a GeoPackage would leave naming another cable.
        "keep_links_across_renumber",
        "_Renumbering.__init__",
        "_Renumbering.before_move",
        "_Renumbering.finish",
        "_Renumbering._rewrite",
        "_Renumbering._write",
        "_Renumbering._changed",
        # v1.8.0, unclaimed (WP5-FU-18): the cables whose slack a save of a
        # slack layer changes, read from inside that save.
        "links_a_save_changes",
    }),
    # v1.8.0, unclaimed: Cut infrastructure's pass once a cut is saved, which
    # rewrites the slack loops, fibre breaks, relations, pass-through records
    # and slack totals that named the cut cable, and its queue's slots, timer,
    # flush and detach, from which that pass runs.
    "fiberq/core/cut_links.py": frozenset({
        "PendingCuts._committed",
        "PendingCuts._rolled_back",
        "PendingCuts._layers_will_be_removed",
        "PendingCuts._cleared",
        "PendingCuts._run",
        "PendingCuts._move",
        "PendingCuts._flush",
        "PendingCuts.detach",
        "move_links",
        "move_cuts",
        "_plan_rows",
        "_write_plans",
        "_write_jobs",
        "_write",
        "_commanded",
        "_changed",
        "_Sessions.save",
        "_Sessions.end",
        "_counted_up",
        "_move_entries",
        "_plan_totals",
        "_counted",
        # v1.8.0, unclaimed: the write, once the layer is saved, of the FiberQ ID a cut gave the part that keeps
        # the feature of a line added before its layer's data source got the column, into that data source.
        "PendingCuts._give_late",
    }),
}

#: Silent handlers still standing on a hardened path, with the branch that
#: clears them. Seeded at R0 so the gate lands green; each later branch deletes
#: or lowers its own rows, and test B makes sure it does.
#:
#: A row may also survive as a deliberate allowance -- a toast that fails inside
#: an error path is cosmetic, and reporting a reporting failure helps nobody --
#: but then its reason must say so instead of naming a branch.
ALLOWED_SILENT = {
    # Not branch 9's to clear, and deliberately not presented as if they were.
    # R8's row is the multipart break, the two wrapper swallows and the
    # path-finding ones -- all fixed. These six are the colour-code lookup, the
    # cables-layer search, the display-name helper and the two attribute
    # setters: separate pre-award defects in the same long function. The
    # function is gated from here so the number can only fall, which is better
    # than leaving the whole write path unwatched because part of it is out of
    # scope. Recorded in docs/private/FiberQ-WP4-followups.md.
    ("fiberq/core/cable_manager.py",
     "CableManager.lay_cable"): (6, "pre-award swallows in the same function, not in R8's row"),
}

#: Write calls whose result is still discarded on a hardened path. Kept apart
#: from ALLOWED_SILENT because they are a different defect with a different fix:
#: one hides an exception, the other ignores an answer. Sharing one counter
#: would let a branch "fix" a swallowed exception by checking a return value.
ALLOWED_WRITES = {
    # As above: the dataProvider().addAttributes() call that builds a NEW
    # memory cable layer's schema, not R8's row. Gated so it cannot grow. Its
    # sibling, the add to an existing cable layer, is checked since Q13.
    ("fiberq/core/cable_manager.py",
     "CableManager.lay_cable"): (1, "pre-award schema write in the same function, not in R8's row"),
}

#: What test D pins the package-wide silent-handler count to. Test D asserts
#: equality, not ``<=`` as the build plan's section 2.2 wrote it, so the number
#: follows the code down as well as up. The plan's wording ("<= 817, lowered by
#: each PR") leaves the lowering to whoever remembers: a branch that removes ten
#: handlers and does not touch this line banks ten as headroom, and the next
#: branch can spend them. Measured, not argued -- rewriting eighteen handlers in
#: `element_tool.py` to `logger.warning` and then adding eighteen fresh silent
#: ones elsewhere left a `<=` gate green throughout.
#:
#: The cost is that a PR which changes the count must change this line too. The
#: failure message gives the number to paste.
#:
#: Why 816 and not the build plan's 817. The plan counted only handlers written
#: ``except Exception``; that rule gives exactly 817 on v1.5.0 and 795 here, so
#: it is the plan's rule and the number is right. This gate counts every handler
#: type instead, because ``except ValueError: pass`` is every bit as silent and
#: a narrow rule would leave a free lane open. On the same two trees the wider
#: rule gives 830 and 816, and this branch took it to 786:
#: R1, R2 and U6 between them hardened nineteen and deleted twelve along with
#: the two duplicate GeoPackage exports. Branch 9 then took it down one commit
#: at a time, each in the commit that hardened the handler, and the figure is
#: always read off this gate's own failure message rather than computed in
#: advance -- six concurrent plans for this branch each predicted a number from
#: the 753 baseline and all six were wrong by the time they were written. The
#: fall of 14
#: from v1.5.0 is what branches 3 and 4 left behind
#: when they rewrote the placement tools: handlers deleted with the code around
#: them, less the few that ``length_sync.py`` brought in. U17 took one more:
#: ``unload()``'s schematic block logged its failures at debug level and now
#: names them at warning. U12 took nineteen, none of them hardened: the
#: eighteen in ``addons/reserve_hook.py`` went with the module, and the one
#: around its wiring with the wiring. U3 took eight, deleted with the health
#: check: ``run_health_check``'s three and its toolbar action's five. The
#: language fix took one: ``_fiberq_apply_language`` no longer stores the
#: language at start-up, and the handler around that write went with it. The
#: Service Area fix took two: the ellipsoid set-up both region tools wrote out
#: by hand, each in a handler that logged at debug level, is
#: ``utils.measure`` now. The snap commit before Q13 took one and left this
#: number at 684 (the placement indicator's setMatch handler now resets what
#: it shows). Q13 took fourteen: ensure_uuid_field's rollback swallow went
#: with the edit-session fallback it guarded, ensure_branch_index_field and
#: the pipe tool's column add report through utils.errors.add_columns, and
#: the eleven ``except Exception: logger.debug`` wrappers around
#: ensure_uuid_field calls went, because it no longer raises. Q14 took seven:
#: the branch-index writes check their answers instead of guarding them with
#: two debug handlers, and a cable it cannot read, the Service Area rollback,
#: the cable-type rewrite, the FiberQ ID backfill's rollback and the
#: project-open identity backfill are logged at warning or gone. Q19 took
#: one: initGui's handler around its call to ``_ensure_global_shortcuts``, a
#: method gone since v1.2.2 that raised at every start, went with the call.
#: WP5-FU-37 took five: the per-layer handlers of the five loops that looked
#: for a layer by exact name (the element, region and objects lookups of
#: layer_manager, and legacy_bridge's region and objects copies), which went
#: with the loops when legacy_bridge.find_layer_like replaced them.
#: WP5-FU-20.8 took two: the per-layer handlers of the two loops that looked
#: for the slack layer (layer_manager's and slack_manager's
#: ``ensure_slack_layer``), which went when layer_manager.find_slack_layer
#: replaced them. The rewrite of Cut infrastructure took eight: the handlers
#: that logged at debug level around its hint, the hide of its cross, the
#: edit-session start and the success message of a click, the FiberQ IDs of
#: the cut parts, its message helper's fallback and the two of its exit are
#: gone or log at warning now. The fibre break tool's measure took two, moved
#: into fiber_break.distance_along: the handlers that logged at debug level
#: around the CRS and the ellipsoid of the canvas went with _measure_line.
SILENCE_CEILING = 644


# ---------------------------------------------------------------------------
# the scanner
# ---------------------------------------------------------------------------

def _is_debug_only(statement):
    """True for ``logger.debug(...)`` and friends used as a whole statement."""
    if not isinstance(statement, ast.Expr):
        return False
    call = statement.value
    if not isinstance(call, ast.Call):
        return False
    name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
    return name in _DEBUG_CALLS


def _is_filler(statement):
    """A docstring or a bare ``...``: shaped like code, does nothing."""
    return isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)


def is_silent(handler):
    """True when nothing in this handler reaches a log, a panel or a caller.

    ``raise``, ``return``, a message-bar push, a ``logger.warning`` -- any of
    them is a response, and none of them is counted here. Only the handlers
    that do nothing at all are.
    """
    inert = (ast.Pass, ast.Continue, ast.Break)
    return all(isinstance(node, inert) or _is_debug_only(node) or _is_filler(node) for node in handler.body)


def _unchecked_write(statement):
    """The method name when a write's result is thrown away, else None.

    A call used as a whole statement discards what it returned. Anything else --
    assigned, tested in an ``if``, returned, passed on -- is somebody's problem,
    and that is enough for this gate.
    """
    if not isinstance(statement, ast.Expr):
        return None
    # The whole expression is searched, not just its outermost call, so
    # ``bool(layer.commitChanges())`` is still a discarded result rather than a
    # way out of this gate.
    for node in ast.walk(statement.value):
        if not isinstance(node, ast.Call):
            continue
        # QGIS writes are always called on a layer or a provider, so only an
        # attribute access can be one. FiberQ's helpers are module-level and
        # are called by bare name, so those are matched either way.
        attribute = getattr(node.func, "attr", None)
        if attribute in WRITE_CALLS or attribute in FIBERQ_WRITE_CALLS:
            return attribute
        bare = getattr(node.func, "id", None)
        if bare in FIBERQ_WRITE_CALLS:
            return bare
    return None


def _charge_to(qualname, hardened):
    """The hardened function a finding in ``qualname`` belongs to, or None.

    A nested ``def`` is charged to its enclosing hardened function, so moving a
    swallow into a closure does not move it out of the gate.
    """
    parts = qualname.split(".")
    while parts:
        candidate = ".".join(parts)
        if candidate in hardened:
            return candidate
        parts.pop()
    return None


def _own_statements(scope):
    """Nodes belonging to ``scope`` itself, excluding nested function bodies."""
    nested = set()
    for node in ast.walk(scope):
        if node is scope:
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            nested.update(id(inner) for inner in ast.walk(node))
    return [node for node in ast.walk(scope) if id(node) not in nested]


def _nested_definitions(node):
    """Every def and class ``node`` encloses, however deeply it is indented.

    ``ast.iter_child_nodes`` alone would only see a ``def`` written directly in
    a body, and miss one inside an ``if``, a ``try``, a ``with`` or a loop.
    ``_own_statements`` excludes nested defs at any depth, so anything in that
    gap would belong to nobody at all -- findings would vanish rather than move,
    and an ordinary extract-a-helper refactor would silently empty a row.
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield child
        else:
            # A block statement: keep descending, but do not cross into a def.
            for found in _nested_definitions(child):
                yield found


def _definitions(tree):
    """``qualname -> own nodes`` for every def and class in a parsed module."""
    found = {}

    def walk(node, prefix):
        for child in _nested_definitions(node):
            qualname = prefix + child.name
            found[qualname] = _own_statements(child)
            walk(child, qualname + ".")

    walk(tree, "")
    return found


def scan(path, hardened):
    """``{qualname: (silent_lines, write_sites)}`` for the hardened functions.

    ``path`` is a real file; ``hardened`` is the set of qualnames to charge
    findings to. Functions with nothing to report are left out.
    """
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    found = {}
    for qualname, nodes in _definitions(tree).items():
        owner = _charge_to(qualname, hardened)
        if owner is None:
            continue
        silent, writes = found.setdefault(owner, ([], []))
        for node in nodes:
            if isinstance(node, ast.ExceptHandler) and is_silent(node):
                silent.append(node.lineno)
            write = _unchecked_write(node)
            if write is not None:
                writes.append((node.lineno, write))
    for silent, writes in found.values():
        silent.sort()
        writes.sort()
    return {name: value for name, value in found.items() if any(value)}


def _found(table, index):
    """``{(path, qualname): findings}`` across the whole hardened set."""
    out = {}
    for path, hardened in table.items():
        for qualname, value in scan(REPO / path, hardened).items():
            if value[index]:
                out[(path, qualname)] = value[index]
    return out


def _why(headline, problems):
    """The assertion message: the rule first, then every place it was broken."""
    return headline + "\n" + "\n".join(problems)


def _report(key, findings, budget, what):
    path, qualname = key
    places = ", ".join(str(item) for item in findings)
    return (f"{path}::{qualname} has {len(findings)} {what} "
            f"(allowed {budget}) at {places}")


# ---------------------------------------------------------------------------
# A -- nothing silent on a hardened path
# ---------------------------------------------------------------------------

def test_a_no_silent_handler_on_a_hardened_path():
    problems = []
    for key, lines in sorted(_found(CRITICAL, 0).items()):
        budget = ALLOWED_SILENT.get(key, (0, ""))[0]
        if len(lines) > budget:
            problems.append(_report(key, lines, budget, "silent handler(s)"))
    assert not problems, _why(
        "A handler that only writes to the debug log tells the user nothing. "
        "Report it through fiberq.utils.errors, or add a row to ALLOWED_SILENT "
        "with a reason.", problems)


# ---------------------------------------------------------------------------
# B -- the allowances may only shrink
# ---------------------------------------------------------------------------

def test_b_no_allowance_is_looser_than_the_code_needs():
    problems = []
    tables = ((ALLOWED_SILENT, 0, "silent handler(s)"),
              (ALLOWED_WRITES, 1, "unchecked write(s)"))
    for table, index, what in tables:
        actual = _found(CRITICAL, index)
        for key, (budget, reason) in sorted(table.items()):
            path, qualname = key
            if qualname not in CRITICAL.get(path, frozenset()):
                problems.append(f"{path}::{qualname} is allowed for but is not "
                                f"in CRITICAL; delete the row or harden it")
                continue
            if not reason.strip():
                problems.append(f"{path}::{qualname} has an allowance with no reason")
            left = len(actual.get(key, []))
            if budget > left:
                instead = " or delete the row" if left == 0 else ""
                problems.append(f"{path}::{qualname} allows {budget} {what} but only "
                                f"{left} remain; lower it to {left}{instead}")
    assert not problems, _why(
        "The allowance lists may only shrink -- that is the whole mechanism.",
        problems)


# ---------------------------------------------------------------------------
# C -- no write result discarded on a hardened path
# ---------------------------------------------------------------------------

def test_c_no_unchecked_write_on_a_hardened_path():
    problems = []
    for key, sites in sorted(_found(CRITICAL, 1).items()):
        budget = ALLOWED_WRITES.get(key, (0, ""))[0]
        if len(sites) > budget:
            problems.append(_report(key, sites, budget, "unchecked write(s)"))
    assert not problems, _why(
        "QGIS answers these calls with a bool saying whether the data reached "
        "the provider. Discarding it turns a failed save into a success "
        "message. Use fiberq.utils.errors.check_commit, or test the result.",
        problems)


# ---------------------------------------------------------------------------
# D -- the package as a whole does not get quieter
# ---------------------------------------------------------------------------

def test_d_package_wide_silence_does_not_grow():
    silent = []
    bare = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            where = f"{path.relative_to(REPO)}:{node.lineno}"
            if node.type is None:
                bare.append(where)
            if is_silent(node):
                silent.append(where)

    assert not bare, _why(
        "A bare `except:` also catches KeyboardInterrupt and SystemExit, so it "
        "can wedge QGIS on shutdown. Name the exceptions you mean.", bare)
    assert len(silent) == SILENCE_CEILING, (
        f"{len(silent)} silent handlers, against SILENCE_CEILING = "
        f"{SILENCE_CEILING}. Set SILENCE_CEILING = {len(silent)}.\n"
        f"Equality, not <=, so the number follows the code down as well as up. "
        f"A branch that removes handlers would otherwise bank the difference as "
        f"headroom for the next one to spend, and the ratchet would stop being "
        f"one. If the count went UP, say in the commit why that was necessary.")


#: How many functions CRITICAL names, across how many files. Pinned because
#: deleting a line from CRITICAL removes a whole operation from this gate with
#: nothing in fiberq/ changing -- and that diff looks exactly like the one
#: section 2.2 sanctions, where a branch deletes its own allowance rows.
#: 110 in 20 files after branch 9, and every one of the fourteen is a WIDENING.
#: Four came from splitting two hardened functions and naming every piece
#: (RouteManager._chain_selected_routes, ._set_merged_attributes,
#: ._write_merged_route; layer_manager._copy_attributes). Five are the new
#: core/project_store.py, which owns the whole read-parse-default policy R5
#: used to have written out four times -- a silent handler there would put the
#: defect back in all twelve places at once. The other five close a hole this
#: gate had from the start: DataManager.save_latent, .save_color_catalogs,
#: RelationsManager.save_latent, .save_relations and
#: ColorManager.save_color_catalogs were never named, although each held the
#: same swallow as the one save the gate did watch. The last six are
#: FiberQUndoManager's undo, redo, clear, _ensure_editable, _commit and
#: _stack_back -- the state machine that decides whether to commit at all,
#: which this gate watched not at all while watching the three helpers it
#: calls. The last two are CableManager.lay_cable -- the whole cable-laying
#: write path, which this gate watched not at all while watching the two
#: main_plugin wrappers that swallowed its failures -- and
#: routing.build_network_graph, and the last five are the BOM dialog's
#: _export, _measured_length, _note_lines, _remove_partial and _write_xlsx --
#: where R4's counting and reporting now live. The last two are
#: ExportManager.export_active_layer and ._do_export, which R3 made THE
#: export path by deleting main_plugin's duplicate -- the one that actually
#: ran was the one this gate did not watch. No R-row moved. The last five are
#: SlackManager's _batch_allowed, _generate_in_one_session, _take_saved_ids,
#: _recompute_in_one_session and _terminal_slack: WP4 4.1's PF-4 moved part of
#: R9's Generate terminal slacks into them, so R9 widens with them. The last
#: one is uuid_utils.ensure_uuid_field (Q13, unclaimed), in a file of its own.
#: Then eleven, all unclaimed (Q13/Q14): the shared writes in utils/errors.py,
#: the two FiberQ ID backfills, the cable-type rewrite, Split route's write,
#: Branch cables' column, writes and wrapper, and the Route columns.
#: Then seventeen (Q18, a follow-up of U6): Save all and auto-save plan their
#: tables before writing and ask about unused ones -- nine in gpkg_target.py
#: (the plan and what a layer reads) and eight in export_manager.py (the
#: question, the old styles of a replaced table, the stored path, the report).
#: Then thirteen more for Q18's second round: six in gpkg_target.py (the file
#: read before the plan, a table's state, and the parts of a source a reader is
#: judged by) and eight in export_manager.py (the pre-flight before the plan,
#: the overwrite and what it left, and the message-bar lines), with
#: plan_report gone into saved_report. Then twenty-four more for its third
#: round, an allow-list where the second searched for readers: sixteen in
#: gpkg_target.py (what a layer reads, by provider and by file; the file a
#: table may be offered from; its identity while the question is open; a free
#: name at its write; a path read two ways), with three of the second round's
#: gone into them; ten in export_manager.py (the re-check after the answer,
#: the free name at its write, the project's layers as the plan reads them,
#: auto-save's hook held meanwhile, auto-save's planned writes); and the
#: hook's own taking of a layer it was held from, in routing_ui.py. Then two
#: more for its fourth round, another file judged by the GDAL driver that
#: opens it: the SQLite file's own check in gpkg_target.py, and the driver
#: GDAL names in export_manager.py. Then sixteen, unclaimed (Q21): the
#: fifteen in core/route_ends.py, a file of its own, that Route correction's
#: check and Correct now share, and main_plugin's _show_route_finding, which
#: Select on map calls. Then two, unclaimed (Q24): RouteManager._import_sources
#: and ._say_left_out, which list the layers of a file Import route reads and
#: say what it left out. Then one, unclaimed (Q25): the BOM dialog's
#: _write_file, where both exports now write their target. Then one,
#: unclaimed (Q30): utils.geometry.transform_in_place, the bundle export's
#: check of each reprojected feature, which transformed() made before. Then two
#: fewer, Q18's third round: gpkg_target.free_at_write and
#: ExportManager._free_at_write, the free name looked at again before each
#: layer's write, gone because that read of the file's whole schema, once a
#: layer, made Save all 2% slower than v1.5.0 (the final benchmark's save_gpkg
#: row). No R-row moved: Q18 is unclaimed. Then three, unclaimed (WP5-FU-11):
#: utils.errors.commit_and_take_ids and its _take_saved_ids and _same_feature,
#: the commit that hands each new feature the fid it was saved under. No R-row
#: moved. Then two, unclaimed (v1.8.0), in a file of their own:
#: core/commit_dispatch.py's slot, from which every commit-time hook writes,
#: and commit_targets, which picks the layers a save may write into. No R-row
#: moved. Then three, unclaimed (v1.8.0, WP5-FU-2), in a file of their own:
#: core/identity_sync.py's sweep, its per-layer step and the write that gives a
#: feature its own FiberQ ID. No R-row moved. Then twenty-one, unclaimed
#: (v1.8.0, WP5-FU-2), in files already here: the slot that empties the sweep's
#: records when the project is cleared, and FiberQ Undo's following of its
#: features by fid (follow, _committed, _prune, _unwatch), through a buffered
#: transaction group's save only once it went through or its call returned
#: (_confirmed, _ended, _still_saving, _settle, _settle_all, _move,
#: _disconnect), with its wait left open by a press while the call runs
#: (_saving), in the layer a place was recorded in only (_token, _same_layer)
#: unless FiberQ moved that layer into a GeoPackage (mark_of, names,
#: moved_into_geopackage, and export_manager's _written_as_read), its re-add
#: that does not vouch for an ID beside an add of it still waiting
#: (_waits_holding), and its refusal (_refuse). No R-row moved. Then ten,
#: unclaimed (v1.8.0, WP5-FU-20.8): three in core/link_sync.py, a file of its
#: own (the cable reference keeping's sweep, and its slots that empty its
#: records), six in core/cable_links.py, another (the column a project open
#: adds, the keeping of a saved session's rows and of one row, its write, the
#: FiberQ ID it gives a waiting cable, and the link a tool writes), and the
#: slack manager's refusal of a slack layer it cannot sum, moved out of
#: _total_slack_onto_cable into _can_total. No R-row moved. Then seven,
#: unclaimed (v1.8.0, WP5-FU-20.8), in core/cable_links.py: the keeping of the
#: cable references through Save all and auto-save (keep_links_across_renumber,
#: and its keeper's set-up, its step before each move, its finish, its rewrite,
#: its write and its changes). No R-row moved. Then three, unclaimed
#: (v1.8.0): the heal of the relation and pass-through entries, in
#: core/link_entries.py, a file of its own, LinkSync's slot that runs it as the
#: project is saved, and Change element type's move of an element's
#: pass-through marks to the new element. No R-row moved. Then ten, unclaimed
#: (v1.8.0, WP5-FU-18), in files already here: core/commit_dispatch.py's slot
#: after a save; in core/link_sync.py, the steps that note at a slack layer's
#: save the cables whose slack it changes (_collect), take them once the save
#: went through (after_commit), find those cables again and re-total them
#: (retotal_noted, _cables, _retotal), and fiberq_retotals, which holds that
#: back until FiberQ's own slack command is over; the slack manager's re-total
#: of those cables, one write per cable layer (retotal_cables, _retotal_layer);
#: and core/cable_links.py's reading of what a slack layer's save changes
#: (links_a_save_changes). No R-row moved. Then sixteen, unclaimed (v1.8.0):
#: fiber_break.distance_along, the measure _record_break made itself, which
#: Cut infrastructure's pass after the save uses too; that pass, in
#: core/cut_links.py, a file of its own (move_links, its moves of the slack
#: loops and fibre breaks, its write and its changes, its moves of the
#: relations and pass-through records, its re-total of the parts), with its
#: queue's slots for the cable layer's save and discard, the project's clear
#: and a layer's removal, its timer's job, its move, its flush and its detach;
#: and FiberQ Undo's following of a row the pass moved (relinked). No R-row
#: moved. Then eight, unclaimed (v1.8.0), in core/cut_links.py: the pass
#: reads every cut cable's moves first, its moves of the slack loops and fibre
#: breaks and its re-total of the parts now _plan_rows and _plan_totals, with
#: the loops counted once (_counted); then it writes each layer once for all
#: of them (move_cuts, _write_plans, _write_jobs, and its edit command,
#: _commanded), saves or ends its own sessions of transaction groups
#: (_Sessions.save, _Sessions.end), and counts what each layer took
#: (_counted_up). No R-row moved. Then one, unclaimed (v1.8.0), in
#: core/export_manager.py: the commit of every layer Save all or
#: export_planned_layers may move, taken out of their loops so that it runs
#: before the first move (_saved_first). No R-row moved. Then one, unclaimed
#: (v1.8.0), in core/cut_links.py: the write, once the layer is saved, of the
#: FiberQ ID a cut gave the part that keeps the feature of a line added before
#: its layer's data source got the column, which the edit buffer dropped
#: (PendingCuts._give_late). No R-row moved. Then two, unclaimed (v1.8.0), in
#: core/cable_links.py: the add of the column a project open gives a slack or
#: fibre break layer, through an SQLite connection of its own or the provider
#: in an update mode of its own (_add_link_column, _add_column_apart). No
#: R-row moved.
HARDENED_FUNCTIONS = 303
HARDENED_FILES = 32


def test_the_hardened_set_is_not_quietly_narrowed():
    """Shrinking the scope has to be a deliberate edit to a number."""
    functions = sum(len(names) for names in CRITICAL.values())
    assert (functions, len(CRITICAL)) == (HARDENED_FUNCTIONS, HARDENED_FILES), (
        f"CRITICAL now names {functions} functions in {len(CRITICAL)} files, "
        f"not {HARDENED_FUNCTIONS} in {HARDENED_FILES}. Widening it is welcome; "
        f"narrowing it drops an operation from sections 2.3's claim, so raise "
        f"or lower these two numbers in the same diff and say which R-row moved.")


def test_the_hardened_set_still_names_real_code():
    """A qualname that no longer exists is a hole, not a pass.

    Rename ``save_all_layers_to_gpkg`` and every row pointing at it would stop
    matching -- silently, because an empty scan finds no problems.
    """
    missing = []
    for path, hardened in sorted(CRITICAL.items()):
        full = REPO / path
        if not full.exists():
            missing.append(f"{path} no longer exists")
            continue
        known = set(_definitions(ast.parse(full.read_text(encoding="utf-8"))))
        missing += [f"{path}::{name}" for name in sorted(hardened - known)]
    assert not missing, _why(
        "CRITICAL names code that is not there any more. If it moved, move the "
        "row; if it went, delete the row and its allowances.", missing)


# ---------------------------------------------------------------------------
# E -- the scanner itself
# ---------------------------------------------------------------------------

SEEDED = '''
class Manager:
    def hardened(self, layer, errors):
        try:
            layer.startEditing()
        except Exception:
            pass                             # silent 1
        try:
            layer.reload()
        except Exception as exc:
            logger.debug(f"never seen: {exc}")   # silent 2
        try:
            layer.reload()
        except Exception as exc:
            logger.info(f"also never seen: {exc}")   # silent 3

        layer.commitChanges()                # write 1
        layer.addFeature(feature)            # write 2
        bool(layer.updateFeature(feature))   # write 3, wrapped

        def helper():
            try:
                layer.deleteFeature(1)       # write 4
            except Exception:
                pass                         # silent 4

        if layer.isEditable():
            def deeper():
                try:
                    layer.changeGeometry(1, geom)   # write 5
                except Exception:
                    pass                     # silent 5

            deeper()

        helper()

    def proper(self, layer, errors):
        """Everything here is correct and must not be reported."""
        try:
            layer.startEditing()
        except RuntimeError as exc:
            errors.add(layer.name(), exc)
        if not layer.commitChanges():
            errors.add(layer.name(), "refused")
        ok = layer.addFeature(feature)
        return ok

    def elsewhere(self, layer):
        try:
            layer.commitChanges()
        except Exception:
            pass
'''


def test_e_the_scan_finds_a_seeded_regression(tmp_path):
    """A check that has never fired is not a check.

    Guards both halves: the defects are found and charged to the right
    function, and the correct forms beside them are left alone -- including the
    identical code in ``elsewhere``, which is not on a hardened path.
    """
    module = tmp_path / "seeded.py"
    module.write_text(SEEDED, encoding="utf-8")

    found = scan(module, {"Manager.hardened", "Manager.proper"})

    assert sorted(found) == ["Manager.hardened"], found
    silent, writes = found["Manager.hardened"]

    # Five silent handlers and five unchecked writes, all charged to hardened().
    # The last two of each are the evasions: one pair inside a closure written
    # at body level, one pair inside a closure written under an ``if``. The
    # second shape was invisible until the traversal in _nested_definitions was
    # fixed -- the findings did not move to the closure, they vanished.
    assert len(silent) == 5, silent
    assert [name for _line, name in writes] == [
        "commitChanges", "addFeature", "updateFeature",
        "deleteFeature", "changeGeometry"], writes

    # ``bool(...)`` around a write is still a discarded result; ``logger.info``
    # is as silent as ``logger.debug`` at the default log level. Both are in the
    # counts above, and both are one-word edits away from a false green.
    assert "updateFeature" in [name for _line, name in writes]

    assert not scan(module, {"Manager.proper"}), "a correct handler was reported"
    assert scan(module, {"Manager.elsewhere"}), "the seed itself is wrong"
