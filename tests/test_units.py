# SPDX-License-Identifier: GPL-3.0-or-later
"""The length text of ``fiberq/utils/units.py``.

Pure tests: the module is loaded from its file, on its own, so the pure stage
runs them with no QGIS, Qt or plugin package. They pin the one length format
that the strings v1.8.0 adds share, and that the format is metric whatever the
project says, until the planned switch for US users.
"""
import ast
import fractions
import importlib.util
import math
import os

import pytest

_UNITS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "fiberq", "utils", "units.py",
)
_spec = importlib.util.spec_from_file_location("fiberq_units_under_test", _UNITS_PATH)
units = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(units)


@pytest.mark.parametrize("metres, kwargs, expected", [
    (29.14, {}, "29.1 m"),
    # 29.15 is 29.149999... in binary: Python rounds it down, as today's strings do.
    (29.15, {}, "29.1 m"),
    (0, {}, "0.0 m"),
    (5, {}, "5.0 m"),
    (1250, {"unit": "km"}, "1.25 km"),
    (1250, {}, "1.25 km"),
    (999.94, {}, "999.9 m"),
    # Rounded to one decimal it is 1000.0, so "auto" never shows "1000.0 m".
    (999.96, {}, "1.00 km"),
    (999.4, {"decimals": 0}, "999 m"),
    (999.6, {"decimals": 0}, "1.00 km"),
    (1250, {"decimals": 0, "unit": "m"}, "1250 m"),
    (12345678.9, {"unit": "m"}, "12345678.9 m"),
    (12.3456, {"decimals": 3}, "12.346 m"),
    (12.4, {"decimals": -2, "unit": "m"}, "12 m"),
    (-1500, {}, "-1.50 km"),
    (-12.26, {"unit": "m"}, "-12.3 m"),
    (fractions.Fraction(1, 4), {"decimals": 2}, "0.25 m"),
])
def test_format_length_examples(metres, kwargs, expected):
    assert units.format_length(metres, **kwargs) == expected


@pytest.mark.parametrize("metres, kwargs", [
    (-0.04, {}),
    (-0.0, {}),
    (-0.4, {"decimals": 0}),
    (-0.004, {"unit": "km"}),
])
def test_a_length_that_rounds_to_zero_is_never_negative(metres, kwargs):
    text = units.format_length(metres, **kwargs)
    assert not text.startswith("-")
    assert float(text.split()[0]) == 0


@pytest.mark.parametrize("value", [
    None, math.nan, math.inf, -math.inf, "12.5", b"12", True, False, object(), [1.0],
])
def test_what_is_not_a_number_gives_empty_text(value):
    assert units.format_length(value) == ""


def test_no_thousands_grouping_and_a_point_for_decimals():
    assert units.format_length(1234.5, unit="m") == "1234.5 m"
    assert units.format_length(1234567.891, unit="km") == "1234.57 km"


@pytest.mark.parametrize("unit", ["ft", "mi", "M", "", None])
def test_another_unit_is_a_mistake_in_the_caller(unit):
    with pytest.raises(ValueError):
        units.format_length(10, unit=unit)


def test_lengths_are_metric_whatever_the_project_says():
    assert units.length_system() == units.METRIC == "metric"
    project = object()
    assert units.length_system(project) == "metric"
    assert units.format_length(304.8, project=project) == "304.8 m"


def test_the_module_needs_no_qgis_qt_or_plugin_package():
    with open(_UNITS_PATH, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add("." * node.level + (node.module or ""))
    assert imported == {"math", "numbers"}
