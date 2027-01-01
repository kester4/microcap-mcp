"""Engineering-notation helpers shared by SPICE, schematic and server code."""

from __future__ import annotations

import re


def parse_eng(value) -> float | None:
    """Numeric value of an engineering string like '1', '100k', '20Meg'."""
    m = re.match(r"^\s*([+-]?[\d.]+)\s*(k|Meg|M|m|u|n|p|G)?\s*$", str(value))
    if not m:
        return None
    mult = {"k": 1e3, "Meg": 1e6, "M": 1e6, "m": 1e-3, "u": 1e-6,
            "n": 1e-9, "p": 1e-12, "G": 1e9}.get(m.group(2), 1.0)
    return float(m.group(1)) * mult


def format_eng(value: float) -> str:
    """Short engineering string for a time step, e.g. 0.0001 -> '100u'."""
    for suffix, scale in (("m", 1e-3), ("u", 1e-6), ("n", 1e-9), ("p", 1e-12)):
        if value >= scale:
            mant = value / scale
            return f"{mant:g}{suffix}" if mant >= 1 else f"{mant:g}"
    return f"{value:g}"


def norm_meg(value) -> str:
    """Micro-Cap rejects a bare ``M`` frequency suffix; use ``Meg``.

    The .cir Frequency Range rejects it the same way (``20M`` ->
    "high limit must be < 1e30"); ``Meg`` is accepted.
    """
    s = str(value)
    m = re.match(r"^([+-]?[\d.]+)[Mm]$", s)
    return f"{m.group(1)}Meg" if m else s
