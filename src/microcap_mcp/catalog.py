"""Scan the installed Micro-Cap DATA/LIBRARY folders."""

from __future__ import annotations

import re
from pathlib import Path

from .config import MicroCapInstall


def list_examples(install: MicroCapInstall, kind: str = "all", limit: int = 200) -> list[dict]:
    if not install.data_dir:
        return []
    out: list[dict] = []
    for p in sorted(install.data_dir.rglob("*")):
        if not p.is_file():
            continue
        suffix = p.suffix.lower()
        if kind == "schematic" and suffix != ".cir":
            continue
        if kind == "spice" and suffix not in (".ckt", ".cir"):
            continue
        if kind == "all" and suffix not in (".cir", ".ckt"):
            continue
        out.append({"name": p.name, "path": str(p), "kind": "schematic" if suffix == ".cir" else "spice"})
        if len(out) >= limit:
            break
    return out


def list_libraries(install: MicroCapInstall) -> list[dict]:
    if not install.library_dir:
        return []
    out = []
    for p in sorted(install.library_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in (".lib", ".lbr", ".mac", ".tlib", ".dlib", ".cmp", ".pkg", ".shp"):
            out.append({"name": p.name, "path": str(p), "size": p.stat().st_size})
    return out


def scan_compdefs(install: MicroCapInstall, limit: int = 500) -> list[dict]:
    """Collect unique [compdef] entries from all example .cir files."""
    if not install.data_dir:
        return []
    seen: dict[str, dict] = {}
    for p in install.data_dir.rglob("*.cir"):
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for m in re.finditer(
            r"\[compdef\]\nName=([^\n]+)\nDefinition=([^\n]+)\nShape=([^\n]+)\n.*?PinCnt=(\d+)",
            text, re.S,
        ):
            seen.setdefault(m.group(1), {
                "name": m.group(1),
                "definition": m.group(2),
                "shape": m.group(3),
                "pin_cnt": int(m.group(4)),
                "example": str(p),
            })
        if len(seen) >= limit:
            break
    return sorted(seen.values(), key=lambda d: d["name"].lower())


def _definition_block(lines: list[str], start: int) -> str:
    """Join a .MODEL/.SUBCKT definition with its '+' continuation lines."""
    parts = [lines[start].strip()]
    j = start + 1
    while j < len(lines) and lines[j].lstrip().startswith("+"):
        parts.append(lines[j].strip()[1:].strip())
        j += 1
    return " ".join(parts)


def model_in_binary_library(install: MicroCapInstall, name: str) -> bool:
    """True if *name* appears in any binary (.lbr) library.

    Binary libraries hold the parameter sets Micro-Cap resolves when a
    .cir component carries only a MODEL attribute.  Inlining a .MODEL
    line from a text .lib overrides that definition, so builders drop
    such lines for names found here.
    """
    if not install.library_dir or not name:
        return False
    needle = name.encode()
    needle_upper = name.upper().encode()
    for p in install.library_dir.glob("*.lbr"):
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if needle in data or needle_upper in data.upper():
            return True
    return False


def search_models(install: MicroCapInstall, query: str, limit: int = 20) -> list[dict]:
    """Search library files for a .MODEL/.SUBCKT definition by name.

    Text libraries (.lib/.mod/.mac) are parsed line by line with
    continuation lines joined.  Binary libraries (.lbr) are matched
    by raw byte search and reported without a definition text.
    """
    if not install.library_dir or not query:
        return []
    out: list[dict] = []
    for p in sorted(install.library_dir.iterdir()):
        if not p.is_file():
            continue
        suffix = p.suffix.lower()
        if suffix == ".lbr":
            try:
                data = p.read_bytes()
            except OSError:
                continue
            if query.encode() in data:
                out.append({"file": str(p), "model": None, "binary": True,
                            "note": "name found in binary library; definition not text-extractable"})
            continue
        if suffix not in (".lib", ".mod", ".mac"):
            continue
        try:
            lines = p.read_text(errors="ignore").splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines):
            m = re.match(r"^\s*\.(MODEL|SUBCKT)\s+(\S+)", line, re.I)
            if m and m.group(2).upper() == query.upper():
                out.append({"file": str(p), "kind": m.group(1).upper(),
                            "model": _definition_block(lines, i)})
                if len(out) >= limit:
                    return out
    return out
