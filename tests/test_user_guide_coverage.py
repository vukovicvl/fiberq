# SPDX-License-Identifier: GPL-3.0-or-later
"""The user guide names every toolbar, menu and action FiberQ builds, and its links resolve (WP6 6.1).

FiberQ's user interface is recorded in ``tests/initgui_golden.json``, the initGui golden file (see
docs/testing.md, "The initGui golden file"). These tests read that file and the guides as text: when a
toolbar button or menu entry is added or renamed and the guide is not updated, the first test fails and
names the missing labels. They need no QGIS, so the fast stage runs them.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "initgui_golden.json"
GUIDES = (ROOT / "docs" / "user-guide.md", ROOT / "docs" / "quickstart.md")

# A Markdown link or image: [text](target) or ![alt](target); the target ends at a space or ")".
_LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def _normalise(text):
    """One space between words, no trailing ellipsis: "Add drawing…" and "Add drawing..." match."""
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"(\.\.\.|…)$", "", text).rstrip()


def _ui_labels():
    """Every toolbar and menu title, and the label of every action and submenu, as the golden file records."""
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    labels = set()
    for container in data["containers"]:
        if container.get("title"):
            labels.add(_normalise(container["title"]))
        for entry in container.get("entries", []):
            if entry.get("kind") not in ("action", "submenu"):
                continue
            # A submenu shown as an icon only has no text; its tooltip is the name the user sees on hover.
            label = (entry.get("text") or "").strip() or (entry.get("tooltip") or "").strip()
            if label:
                labels.add(_normalise(label))
    return labels


def test_the_golden_file_lists_the_user_interface():
    labels = _ui_labels()
    assert "FiberQ Toolbar" in labels and "FiberQ Quick" in labels
    assert len(labels) > 50, sorted(labels)


def test_the_user_guide_names_every_toolbar_menu_and_action():
    guide = _normalise(GUIDES[0].read_text(encoding="utf-8"))
    missing = sorted(label for label in _ui_labels() if label not in guide)
    assert not missing, "docs/user-guide.md does not name: " + "; ".join(missing)


def test_the_relative_links_of_the_guides_resolve():
    broken = []
    for guide in GUIDES:
        for target in _LINK.findall(guide.read_text(encoding="utf-8")):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                continue  # a web or mail link, or a link inside the page
            path = target.split("#", 1)[0]
            if path and not (guide.parent / path).exists():
                broken.append(f"{guide.name}: {target}")
    assert not broken, "links to missing files: " + "; ".join(broken)
