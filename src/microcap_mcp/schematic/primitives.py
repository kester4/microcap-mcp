"""Catalogue of Micro-Cap ``Standard.cmp`` / ``standard.shp`` primitives.

The GUI ``Component`` menus are not a database of their own: they are
the ``[group]``/``[compdef]`` hierarchy of ``<home>/Standard.cmp``
(45 456 compdefs, CRLF text) and the ``[shapedef]`` blocks of
``<home>/standard.shp``.  Many primitives (all of SMPS, the
three-phase transformers, AtoD/DtoA, tri-state gates, ...) have no
``[compdef]`` in any ``DATA/*.cir`` example, so the schematic builder
cannot inject them from examples alone.  This module parses the two
files once (cached by path + mtime) and gives the builder, the pin
tool and the catalog tool the same definitions the GUI uses.

Red categories: the user marked, in the GUI screenshots, the
Analog Primitives / Digital Primitives sub-menus whose components
must be supported.  ``ANALOG_RED`` / ``DIGITAL_RED`` below are those
menus; ``red_component_names()`` expands them to leaf compdef names
(in ``.cmp`` order, de-duplicated).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from ..core.config import MicroCapInstall

ANALOG_RED = [
    "Passive Components",
    "Active Devices",
    "Waveform Sources",
    "Function Sources",
    "Laplace Sources",
    "Z Transform Sources",
    "Connectors",
    "SMPS",
    "Special Purpose",
    "N-Port",
    "Switched Capacitor",
    "Stability",
]

DIGITAL_RED = [
    "Standard Gates",
    "Tri-State Gates",
    "Edge-Triggered Flip-Flops",
    "Gated Flip-Flops/Latches",
    "Pullups/Pulldowns",
    "Delay Line",
    "Programmable Logic Arrays",
    "Pin Delay",
    "AtoD Converters",
    "DtoA Converters",
    "Stimulus Generators",
    "Digital Filter Macros",
]

# Definitions that carry the standard digital attribute set
# (TIMING MODEL / I/O MODEL / MNTYMXDLY / IO_LEVEL / POWER NODE /
# GROUND NODE) in hand-built files.  Tri-state gates are listed by
# name rather than Definition: in Standard.cmp And2_T has
# Definition=AND3 (a data quirk), so definition alone would mislead.
DIGITAL_DEFINITIONS = {
    "AND", "OR", "NAND", "NOR", "INV", "BUF", "XOR", "XNOR",
    "JKFF", "DFF", "DLTCH", "SRFF", "DLYLINE", "PLAND", "PLOR",
    "PLANDC", "PINDLY", "ADC", "DAC", "O", "N",
}

# Names whose digital attribute set differs from the standard one.
# _digital_attrs() in schematic.py special-cases these.
SPECIAL_DIGITAL_NAMES = {
    "Pullup", "Pulldown", "Stim1", "Stim2", "Stim4", "Stim8", "Stim16",
    "FStim1", "FStim2", "FStim4", "FStim8", "FStim16", "Fixed Digital",
}


def _read_lf(path: Path) -> str:
    return path.read_text(errors="ignore").replace("\r\n", "\n").replace("\r", "\n")


def _kv_lines(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in block.splitlines():
        if "=" in line and not line.strip().startswith("["):
            key, _, value = line.partition("=")
            out[key.strip()] = value.strip()
    return out


@lru_cache(maxsize=4)
def _cmp_mtime(path_str: str) -> float:
    try:
        return Path(path_str).stat().st_mtime
    except OSError:
        return 0.0


def _parse_cmp(path: Path) -> tuple[dict[str, dict], list[tuple[tuple[str, ...], str]]]:
    """Return (name -> info, ordered (group path, name) list).

    Group hierarchy is a stack: ``[group] Name=...`` pushes,
    ``[group] End=...`` pops.  Only the first occurrence of a name
    wins (the .cmp contains the same compdef under several library
    groups; the primitives occurrence is first for red categories).
    """
    text = _read_lf(path)
    by_name: dict[str, dict] = {}
    ordered: list[tuple[tuple[str, ...], str]] = []
    stack: list[str] = []
    for sec in re.split(r"(?=\[(?:group|compdef)\]\n)", text):
        if sec.startswith("[group]"):
            m = re.search(r'Name="([^"]+)"', sec)
            if m:
                stack.append(m.group(1))
            elif re.search(r'End="([^"]+)"', sec) and stack:
                stack.pop()
        elif sec.startswith("[compdef]"):
            m = re.search(r"\nName=([^\n]+)", sec)
            if not m:
                continue
            name = m.group(1).strip()
            if name in by_name:
                continue
            kv = _kv_lines(sec)
            pins: list[tuple[str, int, int]] = []
            for pm in re.finditer(r'Pin="([^"]+)",([^\n]*)', sec):
                nums = [t for t in (s.strip() for s in pm.group(2).split(","))
                        if re.fullmatch(r"-?\d+", t)]
                if len(nums) >= 2:
                    pins.append((pm.group(1), int(nums[0]), int(nums[1])))
            lo = re.search(r"Label Offset=(-?\d+),(-?\d+)", sec)
            by_name[name] = {
                "name": name,
                "definition": kv.get("Definition", ""),
                "shape": kv.get("Shape", ""),
                "memo": kv.get("memo", ""),
                "pin_cnt": kv.get("PinCnt", ""),
                "pins": pins,
                "label_offset": (int(lo.group(1)), int(lo.group(2))) if lo else None,
                "group_path": tuple(stack),
                "block": sec.rstrip("\n") + "\n",
            }
            ordered.append((tuple(stack), name))
    return by_name, ordered


def _parse_shp(path: Path) -> dict[str, str]:
    """name -> [shapedef] block (LF, FColor lines dropped).

    ``standard.shp`` stores shape text as a bare ``Text="..."`` line
    followed by a ``TextInfo=...`` line; V12 ``.cir`` files keep the
    same two-line form (V9 files merge them).  Keeping the two-line
    form verbatim is therefore GUI-native and renderable.
    """
    text = _read_lf(path)
    out: dict[str, str] = {}
    for m in re.finditer(r"\[shapedef\]\nName=([^\n]+)\n(.*?)(?=\n\[shapedef\]|\Z)",
                         text, re.S):
        lines = ["[shapedef]", f"Name={m.group(1)}"]
        lines.extend(line for line in m.group(2).splitlines() if not line.startswith("FColor="))
        out[m.group(1)] = "\n".join(lines).rstrip("\n") + "\n"
    return out


class Primitives:
    """Parsed Standard.cmp + standard.shp for one install."""

    def __init__(self, install: MicroCapInstall):
        self.home = install.home
        self.cmp_path = (install.home / "Standard.cmp") if install.home else None
        self.shp_path = (install.home / "standard.shp") if install.home else None
        self.by_name: dict[str, dict] = {}
        self.ordered: list[tuple[tuple[str, ...], str]] = []
        self.shapes: dict[str, str] = {}
        if self.cmp_path and self.cmp_path.is_file():
            self.by_name, self.ordered = _parse_cmp(self.cmp_path)
        if self.shp_path and self.shp_path.is_file():
            self.shapes = _parse_shp(self.shp_path)

    def available(self) -> bool:
        return bool(self.by_name)

    def info(self, name: str) -> dict | None:
        return self.by_name.get(name)

    def compdef_block(self, name: str) -> str | None:
        info = self.by_name.get(name)
        return info["block"] if info else None

    def shape_block(self, name: str) -> str | None:
        return self.shapes.get(name)

    def label_offset(self, name: str) -> tuple[int, int] | None:
        info = self.by_name.get(name)
        return info["label_offset"] if info else None

    def pins(self, name: str) -> list[tuple[str, int, int]]:
        info = self.by_name.get(name)
        return list(info["pins"]) if info else []

    def definition(self, name: str) -> str:
        info = self.by_name.get(name)
        return info["definition"] if info else ""

    def is_digital(self, name: str) -> bool:
        """True for Digital Primitives components (incl. red ones).

        Digital Filter Macros (Add2/Multi/Z) are Definition=Macro and
        are handled by the macro rule before this is consulted.
        """
        info = self.by_name.get(name)
        if not info:
            return False
        path = info["group_path"]
        if path and path[0] == "Digital Primitives":
            return True
        return info["definition"] in DIGITAL_DEFINITIONS

    def red_names(self) -> list[tuple[str, str, str, str]]:
        """(category, top, subgroup, name) for every red-category leaf.

        A category is matched by its second path element under either
        top group; nested sub-groups (e.g. Passive/Transformers,
        SMPS/Current Mode) are included, as they are part of the same
        menu.  ``subgroup`` falls back to the category name when the
        leaf sits directly in the category.
        """
        wanted = {(("Analog Primitives", c)) for c in ANALOG_RED} | \
                 {(("Digital Primitives", c)) for c in DIGITAL_RED}
        out: list[tuple[str, str, str, str]] = []
        seen: set[str] = set()
        for path, name in self.ordered:
            if len(path) >= 2 and (path[0], path[1]) in wanted and name not in seen:
                seen.add(name)
                out.append((path[1], path[0], path[2] if len(path) > 2 else path[1], name))
        return out

    def groups(self) -> list[dict]:
        """Primitive groups (top two levels) with leaf counts."""
        counts: dict[tuple[str, str], list[str]] = {}
        order: list[tuple[str, str]] = []
        for path, name in self.ordered:
            if len(path) >= 2 and path[0] in ("Analog Primitives", "Digital Primitives"):
                key = (path[0], path[1])
                if key not in counts:
                    counts[key] = []
                    order.append(key)
                if name not in counts[key]:
                    counts[key].append(name)
        return [{"top": top, "group": group, "count": len(counts[(top, group)]),
                 "components": counts[(top, group)]}
                for top, group in order]


def load_primitives(install: MicroCapInstall) -> Primitives:
    """Parse Standard.cmp/standard.shp (cached by path + mtime)."""
    if not install.home:
        return Primitives(install)
    key = (str(install.home), _cmp_mtime(str(install.home / "Standard.cmp")),
           _cmp_mtime(str(install.home / "standard.shp")))
    cached = _CACHE.get(key)
    if cached is None:
        cached = Primitives(install)
        _CACHE.clear()
        _CACHE[key] = cached
    return cached


_CACHE: dict = {}


def red_component_names(install: MicroCapInstall) -> list[tuple[str, str, str, str]]:
    return load_primitives(install).red_names()
