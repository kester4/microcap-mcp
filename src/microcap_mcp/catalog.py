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


def search_models(install: MicroCapInstall, query: str, limit: int = 20) -> list[dict]:
    if not install.library_dir or not query:
        return []
    pattern = re.compile(rf"^\s*\.MODEL\s+{re.escape(query)}\b", re.I | re.M)
    out: list[dict] = []
    for p in sorted(install.library_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".lib", ".lbr"):
            continue
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for m in pattern.finditer(text):
            line = text[m.start():].splitlines()[0].strip()
            out.append({"file": str(p), "model": line})
            if len(out) >= limit:
                return out
    return out
