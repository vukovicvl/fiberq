# FiberQ Development Roadmap

**Last updated:** 18 December 2026  
**Current release:** v1.7.0  
**Next planned release:** v1.8.0 — January 2027

This roadmap describes the planned development of the FiberQ QGIS plugin, including new functionality, data integrity, internationalization, testing and open interoperability.

## Release Overview

| Version | Target | Focus | Status |
|---|---|---|---|
| v1.7.0 | 2026 | Automated testing and reproducible builds | Released |
| v1.8.0 | January 2027 | Data integrity, Optical Schematic View, toolbar localization in 12 languages and conditional splicing preview | In development |
| v1.9.0 | TBA | Full localization in 12 languages, Smart Offset, Pole Inventory Panel, experimental shared routing and reliability improvements | Planned |
| Future | TBA | Advanced network engineering and interoperability | Proposed |

---

# FiberQ v1.8.0

## 1. Data Integrity and Project Safety

Improvements to preserve network identity, relationships and project data across editing and saving operations.

- Preserve slack loops, fibre breaks, optical relations (end-to-end links) and pass-through elements when using Save all layers to GeoPackage, Cut infrastructure or Change element type.
- Preserve cable identity and every part of multipart cable geometries when using Cut infrastructure.
- Improve FiberQ Undo to remove the intended feature rather than a neighbouring element.
- Prevent duplicate IDs when copying or splitting cables.
- Resolve QGIS crashes when saving projects with Automatic Transaction Groups enabled.
- Preserve features hidden by layer filters when using Save all layers to GeoPackage.

## 2. Optical Schematic View

Improvements to the integrated schematic window, generated directly from network elements placed on the map.

- Restore missing lines and poles.
- Resolve overlapping cables and labels.
- Improve schematic layout generation.
- Introduce dedicated symbols for infrastructure element types.
- Toggle visibility for individual pipe types.
- Allow the schematic window to be maximised.

## 3. Open Interchange Format 1.1

Extension of FiberQ's published open format for transferring complete network designs between tools.

- Extended joint-closure attributes and a dedicated joint-closure configuration dialog.
- Support for exchanging splice data.
- Updated interchange specification and example datasets.
- Import and export of supported network relationships.

## 4. Splicing Module — Preview

**Status:** In development  
**Target:** v1.8.0  
**Release readiness decision:** 10 January 2027

The Splicing Module introduces physical fibre-level connectivity into FiberQ projects. Its inclusion in v1.8.0 depends on successful completion of release-critical data integrity fixes, integration testing and manual QGIS desktop testing.

### Project Upgrade

- Upgrade existing FiberQ projects to support splicing.
- Propose cable types for existing cable features.
- Connect cable endpoints to nearby closures, cabinets and POPs within a 2-metre tolerance.
- Add dedicated splicing tables only to upgraded projects.

The FiberQ cable layers must be stored in a single GeoPackage before upgrading.

### Fibre Splicing

- Individual fibre-to-fibre splicing and bulk splicing.
- Tube-to-tube and cable-to-cable connections.
- Fibre range connections.
- Splitter and patch panel connections.
- Fibre pass-through management.
- Mid-span cable access at closures.

### Supported Equipment

- Joint closures.
- Optical splitters.
- Patch panels.
- Optical Line Terminals (OLTs).
- Optical Network Terminals (ONTs).
- Splice trays.

### Schematic Diagrams

- Closure diagrams.
- Fibre connectivity diagrams.
- End-to-end fibre-path diagrams.

Supported export formats: PDF, SVG and PNG.

### Fibre Tracing and Optical Budget

- Follow fibres through splices, splitters and patch panels.
- Calculate optical path length and optical attenuation.
- Check optical budgets against GPON Class B+ reference limits.

Example from the FiberQ development dataset:

| Parameter | Result |
|---|---|
| Optical path | ODF-01 to JC-05 |
| Total length | 1,963 m |
| Wavelength | 1310 nm |
| Calculated optical loss | 14.69 dB |
| Optical budget | Within Class B+ |

### Engineering Reports

- Closure report.
- Connectivity report.
- Fibre trace report.
- Optical budget report.
- Splice schedule.

Supported report formats: HTML, PDF, CSV and XLSX.

### Data Storage and Language

The v1.8.0 preview stores splice data in the project's GeoPackage database. PostGIS storage for splice data is not included in this initial preview.

Open Interchange Format 1.1 supports transferring splice data between compatible projects.

The new Splicing Module interface is English-only in v1.8.0. Its localization is planned as part of the complete interface translation in v1.9.0.

## 5. Splicing Integration and Release Blockers

Development testing identified an issue where cables and closures added after the initial project upgrade were not automatically connected to the splicing model.

The following improvements are planned before release.

### Automatic Synchronisation

- Automatically detect newly created cables and closures.
- Synchronise connectivity when opening the Splicing window, refreshing or selecting a closure.
- Refresh cable and closure names dynamically.
- Support pass-through detection for closures placed along existing cables.

### Mid-Span Access

Allow engineers to place a closure on an existing cable and access its fibres without unnecessarily splitting the cable geometry.

Expected workflow:

1. Place a closure on an existing cable.
2. Select the closure in the Splicing window.
3. Select Open cable here.
4. Perform the required splicing operations.

Cut infrastructure remains available for locations where the cable physically terminates or is divided.

### Preservation of Existing Splices

- Preserve endpoint splices when cutting a cable.
- Recalculate cable lengths after splitting.
- Connect newly created cable ends to the closure at the cut location.
- Detect orphaned splice records and report references to deleted cables and closures during project validation.
- Improve missing-connectivity messages.

### Data Integrity Review

Approximately 19 potential splice-data integrity scenarios identified during development are being addressed before the preview release. These include:

- Save all layers to GeoPackage.
- Interchange export and re-import.
- Undo operations.
- Cutting infrastructure.
- Deleting cables or closures.
- Copying and splitting infrastructure.
- Duplicate identifiers.
- Preservation of optical relationships.

The Splicing Module will only be included in v1.8.0 if the release-critical issues are resolved.

## 6. Additional Improvements

- Shortest-path cable routing across multiple routes.
- Route type and colour improvements.
- Corrected Service Area measurement units.
- Smart selection improvements.
- Additional workflow improvements and bug fixes.

## 7. Internationalization — 12 Languages

FiberQ v1.8.0 will introduce toolbar and menu localization in 12 languages.

- Translated toolbar buttons and menu entries.
- Consistent localization of the main toolbar and menu navigation.

Full translation of the plugin interface, including forms, dialogs and the Splicing Module interface, is scheduled for v1.9.0 in the same 12 languages.

## 8. Testing and Quality Assurance

The planned pre-release testing matrix includes:

| QGIS version | Qt framework |
|---|---|
| QGIS 3.22 | Qt5 |
| QGIS 3.40 | Qt5 |
| QGIS 3.44 | Qt5 |
| QGIS 4.0 | Qt6 |
| QGIS 4.2 | Qt6 |
| QGIS 4.4 | Qt6 |

Quality assurance includes:

- Automated regression testing.
- Manual QGIS desktop testing.
- Network topology and fibre connectivity verification.
- Splice-data integrity and GeoPackage persistence testing.
- Interchange export/import testing.
- Optical budget verification.
- Backward compatibility testing.

Final testing results will be published with the release.

---

# FiberQ v1.9.0

**Status:** Planned  
**Target date:** TBA

## 1. Complete Internationalization — 12 Languages

Building on the toolbar and menu localization introduced in v1.8.0, FiberQ v1.9.0 will make the complete plugin user interface available in the same 12 languages.

- Toolbar buttons and menu entries.
- Data entry forms and configuration dialogs.
- Tooltips, interface labels and user-facing messages.
- Optical Schematic View interface.
- Splicing Module interface, where included in the release.
- Other plugin windows and panels.

This will extend localization beyond the toolbar to the complete user-facing plugin interface.

## 2. Smart Offset and Pole Inventory Panel

**Status:** Planned — design concept

Dense FTTH/GPON networks often contain multiple cables, closures and slack loops associated with the same pole. The Smart Offset and Pole Inventory Panel aim to improve map readability while preserving accurate network data and connectivity.

### Smart Offset

When a user selects a pole, FiberQ will visually spread its associated network elements around the pole using short virtual route segments.

- Keep actual geographic coordinates and stored network geometries unchanged.
- Preserve cable connectivity, asset identity and network topology.
- Visually separate overlapping cables, closures and slack loops.
- Keep virtual offsets and their lengths separate from actual infrastructure geometry and engineering calculations.

### Pole Inventory Panel

Selecting a pole will open a docked inventory panel alongside the map visualization.

The panel is planned to provide:

- An overview of cables, joint closures, slack loops and other associated elements.
- Element IDs, cable types, fibre counts and other relevant attributes.
- Quick access to connectivity and topology information.
- A complementary view of the elements highlighted around the pole on the map.

The map and inventory panel are intended to work together. The panel will not replace the geographical visualization of infrastructure relationships.

### Underground Infrastructure

The same concept may later be applied to underground telecommunications nodes, particularly manholes and handholes.

The pole-focused implementation is planned for v1.9.0. Underground support remains a possible extension of the concept.

## 3. Experimental Shared Network Routing — NetworkX and SteinerPy

**Status:** Planned — community-proposed experimental feature

This feature explores route optimization for a shared access network rather than calculating a separate shortest path from the source to each endpoint.

### Proposed Workflow

1. The user selects one Optical Distribution Frame (ODF) and multiple endpoints in FiberQ.
2. FiberQ converts the relevant duct or street network into a NetworkX graph, with segment length or another selected cost as the edge weight.
3. The ODF and selected endpoints are supplied to SteinerPy as terminals.
4. SteinerPy computes a candidate low-cost shared network connecting all selected terminals.
5. FiberQ highlights the resulting edges as a route preview on the map.

Shared edges are counted once in the network cost, rather than separately for each endpoint.

### Experimental Validation

The first implementation will evaluate the approach on one representative FiberQ network graph.

- Compute independent shortest paths from the ODF to each endpoint.
- Combine those paths into a union of unique edges as the baseline.
- Compute the candidate shared network using SteinerPy.
- Compare the total length or selected cost of unique edges in both solutions.
- Verify that all required terminals are connected.
- Evaluate practical usability, computation time and integration with supported QGIS environments.

If the prototype provides a useful improvement, the approach may be integrated as an optional **Shared Route** feature.

SteinerPy will support the network design and route-selection stage only. Existing cable placement, engineering workflows, topology management and optical calculations will remain separate and unchanged by the experimental routing engine.

No specific route-length reduction or optimality guarantee is assumed before testing.

## 4. Splicing and Core Functionality Improvements

Following the v1.8.0 release, development will focus on resolving reported issues and improving the reliability of both new and existing functionality.

- Resolve confirmed bugs identified in the Splicing Module preview.
- Address regressions and issues in existing FiberQ features.
- Improve connectivity and data integrity where required.
- Extend automated regression tests for confirmed defects.
- Continue manual QGIS testing and community-driven workflow improvements.

The exact bug-fix scope will depend on development findings and user feedback following v1.8.0.

## 5. Metric and US Customary Measurement Units

**Status:** Proposed — subject to feasibility and release scope

An optional one-click measurement system switch is being considered for users working with US telecommunications engineering standards.

| Metric | US customary |
|---|---|
| Metres (m) | Feet (ft) |
| Kilometres (km) | Miles (mi) |

The planned concept is to:

- Switch between metric and US customary length units with one click.
- Display distances and cable lengths in the selected units.
- Assess consistent unit presentation in relevant forms, labels and engineering reports.
- Preserve stored coordinates, network geometry, topology and canonical engineering values.
- Avoid cumulative rounding errors when switching between measurement systems.

Final implementation scope and compatibility will be determined during development.

---

# Long-Term Development

Potential future development and research directions:

- Extended fibre splicing capabilities.
- PostGIS support for splice data.
- Advanced optical network analysis.
- Improved GIS, CAD and Web GIS interoperability.
- Canonical Intermediate Model (CIM).
- Vendor-independent network data exchange.
- Loss-aware conversion between engineering platforms.

---

## Community and Project Resources

- [Official Website](https://www.fiberq.net/)
- [Documentation](https://www.fiberq.net/documentation/)
- [QGIS Plugin Repository](https://plugins.qgis.org/plugins/fiberq/)
- [GitHub Issues](https://github.com/vukovicvl/fiberq/issues)
- [GitHub Milestones](https://github.com/vukovicvl/fiberq/milestones)
- [GitHub Discussions](https://github.com/vukovicvl/fiberq/discussions)
- [NLnet Foundation](https://nlnet.nl/project/FiberQ/)
- [Research](https://www.fiberq.net/research/)
- [GitHub Sponsors](https://github.com/sponsors/vukovicvl)

## Roadmap Disclaimer

This roadmap represents the current development intentions of FiberQ.

Release dates, features and priorities may change depending on development progress, available resources, testing results and community feedback.

Preview and experimental functionality may have limitations and is subject to further development. Proposed features are not guaranteed to be included in a particular release.

FiberQ is a free and open-source project distributed under the GPL-3.0-or-later licence.
