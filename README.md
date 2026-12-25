<div align="center">

# FiberQ - FTTH & GPON NETWORK DESIGN TOOL

**Free and open-source QGIS plugin for fiber optic network design.**

Design, document and validate FTTH, GPON and FTTx networks directly in QGIS.<br>
Built for telecommunications engineers, network planners and GIS professionals.

[![Python](https://img.shields.io/badge/written%20in-Python-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![QGIS](https://img.shields.io/badge/platform-QGIS-589632?logo=qgis&logoColor=white)](https://qgis.org/)
[![License](https://img.shields.io/badge/license-GPL--3.0--or--later-555555)](LICENSE)
[![Release](https://img.shields.io/github/v/release/vukovicvl/fiberq?label=release)](https://github.com/vukovicvl/fiberq/releases)
[![Tests](https://img.shields.io/badge/tests-2%2C554-238636)](docs/testing.md)
[![Coverage](https://img.shields.io/badge/core%20coverage-76.9%25-238636)](docs/testing.md)
[![NLnet](https://img.shields.io/badge/funded%20by-NLnet%20NGI0-555555)](https://www.fiberq.net/nlnetfiberq/)

[![Website](https://img.shields.io/badge/EXPLORE-WEBSITE-333333?style=for-the-badge&logo=googlechrome&logoColor=white)](https://www.fiberq.net/)
[![Download](https://img.shields.io/badge/DOWNLOAD-LATEST%20RELEASE-238636?style=for-the-badge&logo=github&logoColor=white)](https://github.com/vukovicvl/fiberq/releases/latest)
[![Documentation](https://img.shields.io/badge/READ-THE%20DOCS-555555?style=for-the-badge&logo=readthedocs&logoColor=white)](https://www.fiberq.net/documentation/)
[![Sponsor](https://img.shields.io/badge/SUPPORT-FIBERQ-333333?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/vukovicvl)

**Windows · Linux · macOS | QGIS desktop**

<!-- Replace the path below with an actual FiberQ application screenshot. -->
<img src="assets/tolbar_quick_toolbar.png" alt="FiberQ toolbar" width="100%" />

<table>
  <tr>
    <td width="50%"><img src="assets/fiberq-optical-schematic-ultrasharp-scaled.png" alt="FiberQ optical schematic" width="100%" /></td>
    <td width="50%"><img src="assets/fiberq_network_design_1.webp" alt="FiberQ network design in QGIS" width="100%" /></td>
  </tr>
  <tr>
    <td width="50%"><img src="assets/vaildation panel.png" alt="FiberQ validation panel" width="100%" /></td>
    <td width="50%"><img src="assets/bom report 1.png" alt="FiberQ BOM report by layers" width="100%" /></td>
  </tr>
  <tr>
    <td width="50%"><img src="assets/bom report 2.png" alt="FiberQ BOM report summary" width="100%" /></td>
    <td width="50%"><img src="assets/fiberq_network_design_2.webp" alt="FiberQ network design" width="100%" /></td>
  </tr>
</table>


</div>

## Overview

FiberQ brings fiber optic network design into the QGIS environment, combining geospatial workflows with tools for telecommunications infrastructure planning, documentation, validation and data interchange.

For the complete feature list and installation instructions, see the [plugin README](fiberq/README.md).

## Latest release — v1.7.0

**WP5 · Automated tests and continuous integration**

FiberQ's full test suite now runs across five QGIS versions before each release, using official Linux images. Installation from a ZIP package and a short workflow are also tested in the real QGIS desktop.

| Quality metric | v1.7.0 |
| :--- | :--- |
| Automated tests | 2,554 per QGIS version |
| QGIS test matrix | 3.22 · 3.40 · 3.44 · 4.0 · 4.2 |
| Real desktop testing | QGIS 3.40 and 4.2 |
| Core statement coverage | 76.9% (previously 71.8%) |
| Standalone Python tests | Under one minute, without QGIS or GDAL |
| Reproducible CI | Git + Docker or Podman |

Desktop testing includes installation from a ZIP, a short workflow and a reload. The pipeline consists of plain scripts in `ci/` and can be run independently of any Git hosting platform. It is tested on Linux x86-64 with Docker.

[View latest release →](https://github.com/vukovicvl/fiberq/releases/latest)

## Installation

Install or automatically update FiberQ through the QGIS Plugin Manager, or download the release package from GitHub for manual installation.

- [QGIS Plugin Manager and manual installation instructions](fiberq/README.md)
- [GitHub releases](https://github.com/vukovicvl/fiberq/releases)
- [User guides and quickstart documentation](https://www.fiberq.net/documentation/)

## Documentation

| Topic | Resource |
| :--- | :--- |
| Getting started | [User guides and quickstart](https://www.fiberq.net/documentation/) |
| Demo projects | [Sample data](docs/samples/) |
| Performance | [Working with large projects](docs/performance.md) |
| Quality assurance | [v1.6.0 re-check, replayed in QGIS](docs/qa/1.6.0/) |
| Data interchange | [Interchange guide](docs/interchange-guide.md) · [Specification](docs/interchange-format.md) · [Field mapping](docs/interchange-mapping.md) |
| Network validation | [Validation guide](docs/validation-guide.md) · [Rule reference](docs/validation-rules.md) |
| Project versioning | [Versioning guide](docs/project-versioning-guide.md) |
| Translation | [Translation guide](docs/TRANSLATING.md) |

## Tests and releases

FiberQ uses a reproducible testing pipeline that can run locally or on a continuous integration platform.

| Environment | Execution |
| :--- | :--- |
| GitHub | Three QGIS versions on every push; all five on release branches and tags |
| GitLab | Partial pipeline on `main`, release branches and tags |
| Local | Git and Docker or Podman, without requiring a forge |
| QGIS desktop | ZIP installation, workflow and reload on QGIS 3.40 and 4.2 |

The standalone tests that require neither QGIS nor GDAL run in a plain Python image in under one minute.

[Running the pipeline](ci/README.md) · [CI results](ci/README.md#where-to-see-the-runs) · [Release process](RELEASE.md) · [Test coverage and tiers](docs/testing.md)

## Community and contributions

| Get involved | Link |
| :--- | :--- |
| Feature requests and voting | [GitHub Discussions — Ideas](https://github.com/vukovicvl/fiberq/discussions/categories/ideas) |
| Bug reports | [GitHub Issues](https://github.com/vukovicvl/fiberq/issues) |
| Polls and priorities | [Community polls](https://github.com/vukovicvl/fiberq/discussions/categories/polls) |
| Security vulnerabilities | [Private reporting instructions](SECURITY.md) |
| Translate FiberQ | [Translation guide](docs/TRANSLATING.md) · [Claim a language](https://github.com/vukovicvl/fiberq/issues/new?template=translation.yml) |

Translation contributions require no programming, Git or terminal experience. Partial translations are welcome: every completed string ships, while untranslated strings remain in English.

Please report security vulnerabilities privately by email, following [SECURITY.md](SECURITY.md), rather than opening a public issue.

## Funding and support

FiberQ is open-source software developed with support from the **NLnet NGI0 Commons Fund**. Sponsorship helps maintain and develop FiberQ beyond the grant, independently of any single funder.

<div align="center">

[![GitHub Sponsors](https://img.shields.io/badge/SPONSOR-GITHUB%20SPONSORS-333333?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/vukovicvl)
[![Donate](https://img.shields.io/badge/SUPPORT-ONE--TIME%20DONATION-555555?style=for-the-badge)](https://www.fiberq.net/donate/)
[![NLnet](https://img.shields.io/badge/PROJECT-NLnet%20FUNDING-555555?style=for-the-badge)](https://www.fiberq.net/nlnetfiberq/)

</div>

## Use of generative AI

Parts of FiberQ are developed with assistance from generative AI tools (Anthropic's Claude), including code, tests, refactoring and documentation.

All AI-assisted changes are reviewed and tested by the maintainer before release. AI-assisted commits carry an `Assisted-by:` trailer. FiberQ remains human-authored and human-reviewed software, released under GPL-3.0-or-later.

## License

Unless a file states otherwise, the FiberQ plugin and the rest of this repository are licensed under [GPL-3.0-or-later](LICENSE).

| Material | License |
| :--- | :--- |
| Plugin and repository | GPL-3.0-or-later |
| User guide, quickstart, tutorial and pictures (`docs/user-guide.md`, `docs/quickstart.md`, `docs/tutorial.md`, `docs/images/`) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) or GPL-3.0-or-later, at your option |
| Tutorial dataset (`docs/tutorial-data/`) | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) or GPL-3.0-or-later, at your option |
| Interchange specification and field mapping (`docs/interchange-format.md`, `docs/interchange-mapping.md`) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

Parts of the QGIS interface shown in pictures retain their own licenses. The FiberQ and QGIS names and logos are not covered by these licenses.

---

<div align="center">

**FiberQ — Open-source fiber optic network design in QGIS.**

[Website](https://www.fiberq.net/) · [Documentation](https://www.fiberq.net/documentation/) · [Releases](https://github.com/vukovicvl/fiberq/releases) · [Community](https://github.com/vukovicvl/fiberq/discussions) · [Sponsor](https://github.com/sponsors/vukovicvl)

</div>
