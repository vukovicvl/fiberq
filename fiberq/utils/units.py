"""
FiberQ - Lengths as display text

FiberQ stores every length in metres on the ground (``utils/measure.py``). This
module turns such a value into the text that is shown to the user, so that the
strings v1.8.0 adds (schematic labels, splicing reports, messages) all format a
length the same way.

In v1.8.0 every length is shown in metric units, whatever the project's
distance units are. The planned switch for US users is :func:`length_system`:
it will read ``QgsProject.distanceUnits()`` and answer "imperial" for feet,
yards and miles, and :func:`format_length` will convert. Callers pass metres
and never format a length themselves, so that switch changes this module only.

``QgsUnitTypes.formatDistance`` is not used: its text differs between QGIS
versions and locales ("0.0 mm" on 3.22 and "0.0e+00 m" on 3.40 for a length of
0, "1,25 km" in a Serbian locale).

The module imports nothing from QGIS, Qt or the plugin, so it can be loaded on
its own.

Copyright (C) Vladimir Vukovic
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.
"""

import math
import numbers

#: The only unit system of v1.8.0.
METRIC = "metric"

#: The values ``format_length`` accepts for ``unit``.
UNITS = ("auto", "m", "km")

#: From this many metres on, ``unit="auto"`` shows kilometres.
KM_FROM_METRES = 1000.0


def length_system(project=None):
    """The unit system lengths are shown in: always :data:`METRIC` in v1.8.0.

    ``project`` is accepted and ignored, so that no caller has to change when
    the answer comes from the project's distance units.
    """
    return METRIC


def format_length(metres, decimals=1, unit="auto", project=None):
    """A length stored in metres, as one display string.

    ``unit="m"`` gives metres with ``decimals`` decimals ("29.1 m"),
    ``unit="km"`` gives kilometres with two decimals ("1.25 km"), and
    ``unit="auto"`` gives metres until the value, rounded to ``decimals``,
    reaches 1000 m, then kilometres. Rounding is Python's, a result that rounds
    to zero is never negative, the decimal point is ".", there is no thousands
    grouping and the unit symbol is not translated.

    ``None``, a NULL attribute value, text, ``True``/``False``, NaN and
    infinity give "". Any other ``unit`` raises ``ValueError``: it is a mistake
    in the calling code. ``project`` is accepted and ignored for now (see the
    module docstring).
    """
    if unit not in UNITS:
        raise ValueError("unit must be one of %s, not %r" % (", ".join(UNITS), unit))
    value = _as_float(metres)
    if value is None:
        return ""
    places = max(0, int(decimals))
    in_metres = _fixed(value, places)
    if unit == "m":
        return in_metres + " m"
    shows_km = abs(float(in_metres)) >= KM_FROM_METRES
    if unit == "km" or shows_km:
        return _fixed(value / 1000.0, 2) + " km"
    return in_metres + " m"


def _as_float(value):
    """``value`` as a finite float, or ``None`` when it is not a number."""
    if isinstance(value, bool):
        return None
    if not isinstance(value, numbers.Real):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _fixed(value, places):
    """``value`` with ``places`` decimals, never "-0.0"."""
    text = "%.*f" % (places, value)
    if text.startswith("-") and float(text) == 0:
        return text[1:]
    return text
