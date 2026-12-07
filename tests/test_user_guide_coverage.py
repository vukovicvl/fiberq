# SPDX-License-Identifier: GPL-3.0-or-later
"""The user guide names every toolbar and menu FiberQ builds and every action and submenu on them, the links of
the guides and the tutorial resolve, and each of their pictures can be taken again (WP6 6.1 and 6.2).

FiberQ's user interface is recorded in ``tests/initgui_golden.json``, the initGui golden file (see
docs/testing.md, "The initGui golden file"). These tests read that file and the guides as text: when a
toolbar button or menu entry is added or renamed and the guide is not updated, the second test fails and
names the missing labels. The pictures in docs/images/ are taken in the real QGIS app by
``tests/app/guide.py`` (``sh tools/guide-screenshots.sh``), which lists them in ``PICTURES``. The tests
need no QGIS, so the fast stage runs them.
"""

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "initgui_golden.json"
GUIDES = (ROOT / "docs" / "user-guide.md", ROOT / "docs" / "quickstart.md", ROOT / "docs" / "tutorial.md")
SCENARIO = ROOT / "tests" / "app" / "guide.py"
IMAGES = ROOT / "docs" / "images"

# A Markdown link or image: [text](target) or ![alt](target); the target ends at a space or ")".
_LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def _normalise(text):
    """One space between words, no trailing ellipsis: "Add drawing…" and "Add drawing..." match."""
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"(\.\.\.|…)$", "", text).rstrip()


def _ui_labels():
    """Every toolbar and menu title, and the label of every action and submenu on them, as the golden file records
    them; the hidden action and the keys it lists outside the toolbars and menus are left out."""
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


def _pictures():
    """``PICTURES`` of tests/app/guide.py, read without importing it: it needs QGIS."""
    for node in ast.parse(SCENARIO.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "PICTURES" for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("tests/app/guide.py has no PICTURES")


def test_every_picture_of_the_guides_can_be_taken_again():
    shown = set()
    for guide in GUIDES:
        for target in _LINK.findall(guide.read_text(encoding="utf-8")):
            if target.startswith("images/"):
                shown.add(target[len("images/"):])
    taken = {name + ".png" for name in _pictures()}
    held = {path.name for path in IMAGES.iterdir()}
    assert sorted(shown - taken) == [], "pictures the guides show that tests/app/guide.py does not take"
    assert sorted(taken - shown) == [], "pictures tests/app/guide.py takes that no guide shows"
    assert sorted(held ^ taken) == [], "docs/images/ does not hold exactly the pictures tests/app/guide.py takes"
