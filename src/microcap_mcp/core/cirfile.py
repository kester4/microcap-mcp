"""Read, summarise and edit Micro-Cap schematic files (.cir).

The .cir format is a sequence of ``[Section]`` blocks.  Components
are ``[Comp]`` blocks followed by ``[Attr]`` blocks, wires are
``[Wire]`` blocks (``Pxs=x1,y1,x2,y2`` in Micro-Cap 12, ``Grids=``
in older files), analysis defaults are ``[Limits]`` and plotted
expressions are ``[WaveForm]`` blocks.
"""

from __future__ import annotations

import re
from pathlib import Path

# Attributes drawn on the schematic (Style=8192): the part name and
# the primary value.  MODEL and PACKAGE stay in the file but hidden,
# as in hand-built .cir files.
_VISIBLE_ATTRS = {"PART", "RESISTANCE", "CAPACITANCE", "INDUCTANCE",
                  "VALUE", "LAPLACE", "ZEXP", "TABLE"}


def split_sections(text: str) -> list[tuple[str, list[str]]]:
    """Return [(section_name, lines)] preserving order."""
    sections: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        m = re.match(r"^\[([^\]]+)\]\s*$", line)
        if m:
            current = []
            sections.append((m.group(1), current))
        elif current is not None:
            current.append(line)
    return sections


def _kv(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in lines:
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_cir(text: str) -> dict:
    sections = split_sections(text)
    header = _kv(sections[0][1]) if sections else {}
    components: list[dict] = []
    wires: list[dict] = []
    limits: list[dict] = []
    waveforms: list[dict] = []
    text_areas: list[dict] = []
    compdefs: list[dict] = []
    shapedefs: list[str] = []
    stepping: list[dict] = []
    apages: list[dict] = []
    i = 0
    while i < len(sections):
        name, lines = sections[i]
        kv = _kv(lines)
        if name == "Comp":
            comp: dict = {"name": kv.get("Name"), "px": kv.get("Px"), "grid": kv.get("Grid"), "rot": kv.get("Rot"), "page": kv.get("Page")}
            attrs: list[dict] = {}
            j = i + 1
            while j < len(sections) and sections[j][0] == "Attr":
                akv = _kv(sections[j][1])
                on = akv.get("ON") or akv.get("ONV")
                key = on.rsplit(",", 1)[-1] if on else akv.get("V", "")
                if "V" in akv:
                    attrs[key] = akv["V"]
                j += 1
            comp["attrs"] = attrs
            components.append(comp)
            i = j
            continue
        if name == "Wire":
            wires.append(kv)
        elif name == "Limits":
            limits.append(kv)
        elif name == "WaveForm":
            waveforms.append(kv)
        elif name == "Text Area":
            text_areas.append(
                {"section": kv.get("Section"), "page": kv.get("Page"),
                 "lines": [line[5:].rstrip("\r") if line.startswith("Text=") else line for line in lines if line.startswith("Text=")]}
            )
        elif name == "compdef":
            pins = []
            for line in lines:
                if line.startswith('Pin="'):
                    pname, _, rest = line[5:].partition('",')
                    nums = [t.strip() for t in rest.split(",") if re.fullmatch(r"-?\d+", t.strip())]
                    if len(nums) >= 2:
                        pins.append({"name": pname, "x": int(nums[0]), "y": int(nums[1])})
            compdefs.append({"name": kv.get("Name"), "definition": kv.get("Definition"),
                             "shape": kv.get("Shape"), "pin_cnt": kv.get("PinCnt"), "pins": pins})
        elif name == "shapedef":
            shapedefs.append(kv.get("Name", ""))
        elif name == "Stepping":
            stepping.append(kv)
        elif name == "APage":
            apages.append(kv)
        i += 1
    return {
        "header": header,
        "components": components,
        "wires": wires,
        "limits": limits,
        "waveforms": waveforms,
        "text_areas": text_areas,
        "compdefs": compdefs,
        "shapedefs": shapedefs,
        "stepping": stepping,
        "apages": apages,
        "section_count": len(sections),
    }


def read_cir(path: str | Path) -> dict:
    p = Path(path)
    text = p.read_text(errors="ignore")
    result = parse_cir(text)
    result["path"] = str(p)
    return result


def set_component_attribute(text: str, part: str, key: str, value: str) -> tuple[str, bool]:
    """Set ``key`` (e.g. RESISTANCE) on the [Comp] whose PART == *part*.

    Returns (new_text, changed).  Only the first matching component is
    edited.  The attribute is updated in place if it exists, otherwise
    a new [Attr] block is appended after the component's attributes.
    """
    sections = split_sections(text)
    out: list[str] = []
    changed = False
    i = 0
    while i < len(sections):
        name, lines = sections[i]
        if name == "Comp" and not changed:
            # look ahead for PART
            j = i + 1
            found_part = False
            while j < len(sections) and sections[j][0] == "Attr":
                akv = _kv(sections[j][1])
                on = akv.get("ON") or akv.get("ONV")
                if on and on.rsplit(",", 1)[-1] == "PART" and akv.get("V") == part:
                    found_part = True
                j += 1
            if found_part:
                out.append(f"[{name}]")
                out.extend(lines)
                # copy attrs, editing or appending the key
                seen_key = False
                k = i + 1
                while k < len(sections) and sections[k][0] == "Attr":
                    alines = sections[k][1]
                    akv = _kv(alines)
                    on = akv.get("ON") or akv.get("ONV")
                    akey = on.rsplit(",", 1)[-1] if on else ""
                    if akey == key:
                        out.append("[Attr]")
                        for aline in alines:
                            out.append(f"V={value}" if aline.startswith("V=") else aline)
                        seen_key = True
                    else:
                        out.append("[Attr]")
                        out.extend(alines)
                    k += 1
                if not seen_key:
                    out.append("[Attr]")
                    out.append(f"ON=0,0,{key}")
                    out.append(f"V={value}")
                    if key in _VISIBLE_ATTRS:
                        out.append("Style=8192")
                changed = True
                i = k
                continue
        out.append(f"[{name}]")
        out.extend(lines)
        i += 1
    # LF only: callers write with newline translation, and a second
    # \r\n translation would produce \r\r\n (blank line per line),
    # which Micro-Cap rejects.
    return "\n".join(out) + "\n", changed


def append_component(text: str, comp: dict) -> str:
    """Append a [Comp] block before the [Schematic] section.

    ``comp``: {"name", "px": (x, y), "rot", "attrs": {key: value}}.
    Best effort: the caller is responsible for adding wires.
    """
    block = ["[Comp]", f"Name={comp['name']}", f"Px={comp['px'][0]},{comp['px'][1]}"]
    if comp.get("rot"):
        block.append(f"Rot={comp['rot']}")
    block.append("")
    for idx, (key, value) in enumerate((comp.get("attrs") or {}).items()):
        block += ["[Attr]", f"ON={idx * 11},{idx * 11},{key}", f"V={value}"]
        if key in _VISIBLE_ATTRS:
            block.append("Style=8192")
        block.append("")
    idx = text.find("[Schematic]")
    if idx < 0:
        return text + "\r\n".join(block) + "\r\n"
    return text[:idx] + "\r\n".join(block) + "\r\n" + text[idx:]
