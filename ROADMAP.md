# FiberQ Development Roadmap

**Last updated:** December 2026  
**Current release:** v1.7.0  
**Next planned release:** v1.8.0 — January 2027

This roadmap describes the planned development of the
FiberQ QGIS plugin, including upcoming functionality,
data integrity improvements, testing and interoperability.

## Release Overview

| Version | Target | Focus | Status |
|---|---|---|---|
| v1.7.0 | 2026 | Automated testing and reproducible builds | Released |
| v1.8.0 | January 2027 | Data integrity, optical schematics and splicing preview | In development |
| v1.9.0 | TBA | Extended internationalization | Planned |
| Future | TBA | Advanced network engineering and interoperability | Proposed |

---

# FiberQ v1.8.0

## 1. Data Integrity and Project Safety

Improvements to preserve network identity, relationships
and project data across editing and saving operations.

- Preserve slack loops, fibre breaks, optical relations
  and pass-through elements when saving, cutting or
  changing infrastructure element types.
- Preserve cable identity and multipart geometries
  when using Cut infrastructure.
- Improve FiberQ Undo to remove the intended feature.
- Prevent duplicate IDs when copying or splitting cables.
- Resolve QGIS crashes when saving projects with
  Automatic Transaction Groups enabled.
- Preserve features hidden by layer filters when using
  Save all layers to GeoPackage.

## 2. Optical Schematic View

Improvements to the integrated schematic window,
generated directly from network elements on the map.

- Restore missing lines and poles.
- Resolve overlapping cables.
- Resolve overlapping labels.
- Improve schematic layout generation.
- Introduce dedicated symbols for infrastructure
  element types.
- Toggle visibility for individual pipe types.
- Allow the schematic window to be maximised.

## 3. Open Interchange Format 1.1

Extension of FiberQ's published open format for
transferring complete network designs between tools.

- Extended joint-closure attributes.
- Dedicated joint-closure configuration dialog.
- Support for exchanging splice data.
- Updated interchange specification.
- Updated example datasets and samples.
- Import and export of supported network relationships.

## 4. Splicing Module — Preview

**Status:** In development  
**Target:** v1.8.0  
**Release readiness decision:** 10 January 2027

The Splicing Module introduces physical fibre-level
connectivity into FiberQ projects.

Its inclusion in v1.8.0 depends on successful completion
of data integrity fixes, integration testing and manual
QGIS desktop testing.

### Project Upgrade

- Upgrade existing FiberQ projects to support splicing.
- Propose cable types for existing cable features.
- Connect cable endpoints to nearby closures,
  cabinets and POPs within a 2-metre tolerance.
- Add dedicated splicing tables only to upgraded projects.

The FiberQ cable layers must be stored in a single
GeoPackage before upgrading.

### Fibre Splicing

- Individual fibre-to-fibre splicing.
- Bulk splicing.
- Tube-to-tube connections.
- Cable-to-cable connections.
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

Supported export formats:

- PDF
- SVG
- PNG

### Fibre Tracing and Optical Budget

- End-to-end fibre tracing.
- Trace connectivity through splices, splitters
  and patch panels.
- Calculate optical path length.
- Calculate optical attenuation.
- Check optical budgets against the GPON Class B+
  reference limits.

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

Supported report formats:

- HTML
- PDF
- CSV
- XLSX

### Data Storage

The v1.8.0 preview stores splice data in the project's
GeoPackage database.

PostGIS storage for splice data is not included in
this initial preview.

Open Interchange Format 1.1 supports transferring
splice data between compatible projects.

The initial Splicing Module interface is available
in English only.

## 5. Splicing Integration and Release Blockers

Development testing identified an issue where cables
and closures added after the initial project upgrade
were not automatically connected to the splicing model.

The following improvements are planned before release.

### Automatic Synchronisation

- Automatically detect newly created cables and closures.
- Synchronise connectivity when opening the
  Splicing window.
- Synchronise connectivity when refreshing or
  selecting a closure.
- Refresh cable and closure names dynamically.
- Support pass-through detection for closures placed
  along existing cables.

### Mid-Span Access

Allow engineers to place a closure on an existing cable
and access its fibres without unnecessarily splitting
the cable geometry.

Expected workflow:

1. Place a closure on an existing cable.
2. Select the closure in the Splicing window.
3. Select Open cable here.
4. Perform the required splicing operations.

Cut infrastructure remains available for locations
where the cable physically terminates or is divided.

### Preservation of Existing Splices

- Preserve endpoint splices when cutting a cable.
- Recalculate cable lengths after splitting.
- Connect newly created cable ends to the closure
  at the cut location.
- Prevent orphaned splice records.
- Detect references to deleted cables and closures
  during project validation.
- Improve missing-connectivity messages.

### Data Integrity Review

Approximately 19 potential splice-data integrity
scenarios identified during development are being
addressed before the preview release.

These include:

- Save all layers to GeoPackage.
- Interchange export and re-import.
- Undo operations.
- Cutting infrastructure.
- Deleting cables or closures.
- Copying and splitting infrastructure.
- Duplicate identifiers.
- Preservation of optical relationships.

The Splicing Module will only be included in v1.8.0
if the release-critical issues are resolved.

## 6. Additional Improvements

- Shortest-path cable routing across multiple routes.
- Route type and colour improvements.
- Corrected Service Area measurement units.
- Smart selection improvements.
- Additional workflow improvements and bug fixes.

## 7. Internationalization

Previously planned for v1.8.0, subject to final
release scope confirmation:

- Multilingual FiberQ toolbar.
- Support for 12 languages.

The Splicing Module preview remains English-only.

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
- Network topology verification.
- Fibre connectivity verification.
- Splice-data integrity testing.
- GeoPackage persistence testing.
- Interchange export/import testing.
- Optical budget verification.
- Backward compatibility testing.

Final testing results will be published with the release.

---

# FiberQ v1.9.0

**Status:** Planned  
**Target date:** TBA

## Extended Internationalization

- Translation of data entry forms.
- Translation of configuration dialogs.
- Extended multilingual interface coverage.
- Support for the 12 languages planned for the
  FiberQ toolbar.

Additional functionality will be defined after
the v1.8.0 release and community feedback.

---

# Long-Term Development

Potential future development and research directions:

- Extended fibre splicing capabilities.
- PostGIS support for splice data.
- Advanced optical network analysis.
- Extended multilingual support.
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

This roadmap represents the current development
intentions of FiberQ.

Release dates, features and priorities may change
depending on development progress, available resources,
testing results and community feedback.

Preview functionality may have limitations and is
subject to further development.

FiberQ is a free and open-source project distributed
under the GPL-3.0-or-later licence.
