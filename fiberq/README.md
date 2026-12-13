# FiberQ v1.7

A QGIS plugin for fiber optic network design and documentation.

## What's New in v1.7.0 — Automated Tests & CI

- **Tested on five QGIS versions** — before each release, the whole test suite
  runs on QGIS 3.22, 3.40, 3.44, 4.0 and 4.2, in the official Linux images, and
  the plugin is installed from a zip and used in the real QGIS desktop on 3.40
  and 4.2. The pipeline is plain scripts that anyone with git and docker or
  podman can run, with or without a forge (tested on Linux x86-64 with Docker);
  see [ci/README.md](https://github.com/vukovicvl/fiberq/blob/main/ci/README.md).
- **New tests** of the core logic, of what FiberQ builds at start-up and leaves
  behind when it unloads, and of one project taken from before 1.0 to a
  re-imported interchange bundle. What each tier covers:
  [docs/testing.md](https://github.com/vukovicvl/fiberq/blob/main/docs/testing.md).
- **Fixed** — between two elements nearest the same route vertex, Lay cable
  wrote a cable of one point, 0 m long, and FiberQ Undo could then delete the
  newest saved cable instead of it. Lay cable now searches the joined routes
  there, and warns when they give no path.
- **Security** —
  [SECURITY.md](https://github.com/vukovicvl/fiberq/blob/main/SECURITY.md) says
  how to report a security problem.

The full list is in the changelog (Plugin Manager > FiberQ).

## What's New in v1.6.0 — Performance & Reliability

- **Fast on large projects** — the Optical Schematic View, the list of latent
  elements, the route correction check, Generate terminal slacks, placing a
  slack, FiberQ's own snapping, the undo record after every placement and Lay
  cable use spatial indexes and batched reads instead of scanning every feature.
  The before/after benchmark, on generated test cities of 13,800 to 88,600
  features, is in
  [docs/performance.md](https://github.com/vukovicvl/fiberq/blob/main/docs/performance.md).
- **Failures you can see** — saving to GeoPackage, auto-save, exports, the BOM,
  the importers, the route and cable tools and Undo/Redo now report what went
  wrong, and why, instead of failing silently or reporting success. One message
  per operation; the details are in *Log Messages > FiberQ*.
- **Crash fixes** — route correction, the schematic view's Center button,
  Import route and Import points on geometry or coordinates they cannot use, the
  BOM export to a locked file, and slacks on pre-1.0 projects. On QGIS 4,
  clicking an element with a picture now opens the picture.
- **Lengths follow your edits**, the **placement tools follow QGIS's snapping
  settings**, and **validation settings are stored in the project**.
- **Interchange bundles** — an import adds and never replaces what you have,
  more of what another tool wrote travels through, and an export refuses or
  warns instead of writing something other than the project.
- **Route correction** no longer reports a route end that meets a joint
  closure, an element or a vertex of another route, the
  **Optical Schematic View** opens fitted and its exports show the whole
  drawing, and **Import route** reads every folder of a KML and the tracks and
  routes of a GPX.
- **Saves** — the placement tools say when the layer refused a save instead
  of reporting success, Add breakpoint no longer loses the route when that
  happens, FiberQ adds its own columns with a type PostGIS accepts, and
  saving to GeoPackage asks before writing over a table no layer uses.
- **Removed** — the "Check (health check)" button (Validate project covers it),
  and Publish to PostGIS's "Delete existing table and recreate" box, which
  never took effect.

The full list, including what changed behaviour, is in the changelog
(Plugin Manager > FiberQ).

## What's New in v1.5.0 — An Open Interchange Format

**Export interchange bundle** writes the whole design in an open, documented
format — a GeoPackage any GIS tool can open, or a folder of GeoJSON files — and
**Import interchange bundle** reads one back. Cable references, the elements a
cable passes through and named cable groupings travel with it, keyed by stable
feature identity, and data FiberQ does not model survives a round trip. See the
[interchange guide](https://github.com/vukovicvl/fiberq/blob/main/docs/interchange-guide.md)
and the [specification](https://github.com/vukovicvl/fiberq/blob/main/docs/interchange-format.md).

## What's New in v1.4.0 — Project Validation

**Validate project** runs fifteen checks (fourteen before FiberQ 1.8.0) over the
whole design and lists what it finds in a dockable panel — filter by severity,
layer or rule, and double-click any issue to jump straight to it on the map.

- **Fifteen rules** — topology and connectivity, referential integrity, feature
  identity, required attributes, value domains, length coherence, CRS consistency
  and geometry health. Every rule is documented in
  [docs/validation-rules.md](https://github.com/vukovicvl/fiberq/blob/main/docs/validation-rules.md),
  and the [user guide](https://github.com/vukovicvl/fiberq/blob/main/docs/validation-guide.md)
  walks through running a validation, reading the panel and repairing stored lengths.
- **Audit-ready reports** — export a run as self-contained HTML (for handover and
  audit files), JSON (machine-readable, stable keys) or CSV (for spreadsheets and
  issue trackers).
- **Recalculate lengths** — rewrites stored lengths that disagree with the drawn
  geometry. Shows exactly what will change before writing anything, and never
  touches your slack values.
- **True ground metres, everywhere** — lengths are now measured on the project
  ellipsoid. Routes and cables previously stored the length in *map units*, which
  in Web Mercator is inflated by 1/cos(latitude): about 41% at Serbian latitudes,
  62% in the Netherlands, 100% in southern Finland. Pipes were already correct, so a trench
  and the duct inside it could disagree by that margin in the same project — and a
  bill of materials over-ordered cable to match. New features are measured
  correctly; run **Recalculate lengths** to repair existing ones.
- **Try it** — [docs/samples/](https://github.com/vukovicvl/fiberq/tree/main/docs/samples)
  ships a small demo project with deliberate faults, and the report it produces.
- **Fix** — placing an extension or a fiber break no longer creates an empty
  "Poles" layer as a side effect.
- **Translatable** — the plugin now carries an English source catalogue and the
  tooling to build translations. Contributions welcome.

## What's New in v1.3.0 — Schema Versioning & Stable IDs

Every FiberQ project now carries a **schema-version marker** (mirrored into the
GeoPackage) so future releases can recognise and safely upgrade older projects.

- **Safe automatic migrations** — a versioned migration runner upgrades older
  projects on load, losslessly and idempotently (e.g. schema 0 → 1.0), and reports
  a summary in the QGIS log. Blank or non-FiberQ projects are left untouched.
- **Stable feature identity (`fiberq_uuid`)** — every FiberQ feature carries a
  stable, cross-system UUID. Loading an older project assigns UUIDs to all existing
  features; new features receive one on creation across every tool.
- **QGIS 4 / Qt6 compatibility** — all QGIS enum accesses are scoped for PyQt6,
  with unchanged behaviour on QGIS 3 / Qt5.
- **Fixes** — cable "Number of fibers" now follows the computed total; the Objects
  draw tools no longer raise an ImportError after the module split; "Cut
  infrastructure" no longer fails on a duplicate primary key; the Optical Schematic
  View draws pipes orange in the legend for English-named layers; the "FiberQ web
  browser" action is renamed to "Preview Map".

*This release was developed with support from the NLnet NGI0 Commons Fund.*

## Previously in v1.2 — Productivity Release

### Feature 1: Manhole ID Auto-Increment

Place 20+ manholes without retyping the ID. Enter a starting ID like `MH 1` or `OKNO-001`, check "Auto-increment", and each click places the next number in sequence. Handles zero-padding (`001` → `002` → `003`), custom prefixes, and skips existing IDs in the layer.

### Feature 2: FiberQ Undo System

Independent undo/redo that works reliably across all FiberQ layers — unlike QGIS's built-in Ctrl+Z which can struggle with plugin-created features.

- **Ctrl+Shift+Z** — Undo the last feature a FiberQ tool placed
- **Ctrl+Shift+Y** — Redo
- Toolbar buttons with icons in the main FiberQ toolbar
- Records what the placement tools add: manholes, poles, elements, routes, cables, slacks, pipes, objects, regions. Deletions and edits (Delete selected, Merge routes, Change route type, Change element type, Route correction) are not recorded
- Message bar shows what was undone: *"Undone: Added MH 3 (Manholes)"*
- Stack depth: 50 operations

### Feature 3: Repeat Last Command (Double-Space)

Double-tap the Space key to repeat the last FiberQ tool. No need to find the toolbar button again after a tool deactivates.

- Works with all placement tools: poles, manholes, elements, routes, cables, slacks, pipes
- Status bar shows what will repeat: `Space×2 → Place ODF`
- Manhole repeat is smart — skips the dialog and continues auto-incrementing IDs
- Single Space still works for QGIS panning (no conflict)

### Feature 4: Quick Toolbar

A compact second toolbar ("FiberQ Quick") with the 10 most-used design actions:

| Tool | Icon | Shortcut |
|------|------|----------|
| Place Pole | 🔵 | P |
| Place Manhole | 🟦 | M |
| Create Route | 📐 | R |
| Aerial Cable | 📡 | A |
| Underground Cable | 🔌 | U |
| Place ODF | ◆ | O |
| Place OTB | ◆ | T |
| Place TO | ◆ | — |
| Optical Slack | ➰ | S |
| Undo (FiberQ) | ↩ | Ctrl+Shift+Z |

- Available in **View → Toolbars → FiberQ Quick**
- Keyboard shortcuts are **off by default** (enable in FiberQ Settings to avoid conflicts)
- Toggleable in **FiberQ Settings → Quick Toolbar**

## Module Structure

```
fiberq/
├── main_plugin.py           # Main plugin class
├── core/
│   ├── config_manager.py    # Configuration handling
│   ├── layer_manager.py     # Layer creation and management
│   ├── style_manager.py     # Layer styling
│   ├── data_manager.py      # Data persistence
│   ├── export_manager.py    # Export functionality
│   └── undo_manager.py      # FiberQ undo/redo system (v1.2)
├── ui/
│   ├── quick_toolbar.py     # Quick Toolbar (v1.2)
│   └── ...                  # Toolbar UI groups
├── dialogs/                 # Dialog classes
├── tools/
│   ├── command_manager.py   # Repeat last command (v1.2)
│   └── ...                  # Map tools
├── utils/
│   ├── compat.py            # QGIS version compatibility
│   └── ...                  # Other utilities
├── models/                  # Data models
├── addons/                  # Advanced features
├── icons/                   # Toolbar icons
├── styles/                  # QML style files
└── resources/               # Map icons
```

## Features

### Core Features (Free)

- Create routes and place poles
- Lay aerial and underground cables (backbone, distribution, drop)
- Place network elements (ODF, OTB, TB, TO, Patch Panel, Joint Closures)
- Add optical slack/reserves
- Place manholes and ducting infrastructure
- Draw service areas
- Export to GeoPackage, GPX, KML/KMZ
- BOM (Bill of Materials) report generation
- Relations management
- Fiber break tracking
- Infrastructure cut tools
- Validate project (fifteen checks) and Recalculate lengths
- Export and import interchange bundles (an open format)

### Productivity Features (v1.2)

- Manhole ID auto-increment
- Independent undo/redo system
- Repeat last command (double-space)
- Quick Toolbar with optional keyboard shortcuts

### Advanced Features (Pro License)

- Preview Map integration
- Publish to PostGIS

Only these two ask for a licence key. Everything else in FiberQ is free.

## Installation

### From QGIS Plugin Repository

1. Open QGIS → Plugins → Manage and Install Plugins
2. Search for: **FiberQ**
3. Click Install

### Manual Installation

1. Download the plugin ZIP
2. Extract to your QGIS plugins directory:
   - Windows: `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
   - Linux: `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`
   - macOS: `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/`

   On QGIS 4 the folder is `QGIS4` instead of `QGIS3` (for example
   `~/.local/share/QGIS/QGIS4/profiles/default/python/plugins/`).
3. Restart QGIS
4. Enable the plugin in Plugins → Manage and Install Plugins

## Requirements

- **QGIS**: 3.22 LTR through QGIS 4 / Qt6 (all versions supported)
- **Operating System**: Windows / macOS / Linux

## Backward Compatibility

v1.7 opens projects made with any earlier version, from v1.0 on.
Older projects are migrated automatically on load (see *What's New in v1.3.0*):

- All layer names work in both Serbian and English
- Database field names unchanged
- Existing QML styles work without modification
- Pro license status preserved

## Support

- Website: https://www.fiberq.net/
- Repository: https://github.com/vukovicvl/fiberq
- Issues: https://github.com/vukovicvl/fiberq/issues

## Use of Generative AI

Parts of FiberQ are developed with the help of generative AI tools (Anthropic's
Claude) — for example code, tests, refactoring, and documentation. All AI-assisted
changes are reviewed and tested by the maintainer before release, and AI-assisted
commits carry an `Assisted-by:` trailer. FiberQ remains human-authored and
human-reviewed software, released under GPL-3.0-or-later.

## License

GPL-3.0-or-later
