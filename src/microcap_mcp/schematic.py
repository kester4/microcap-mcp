"""Generate a Micro-Cap schematic (.cir) from a chain specification.

Verified layout rules (Micro-Cap 12, Rot=0, 48 px two-terminal
shapes): a wire whose endpoint is at a component's ``Px`` touches
that pin, and a wire endpoint at ``Px+48`` touches the far pin.
Components are therefore placed on a horizontal chain with 16 px
gaps, connected by gap wires.  A source's origin pin is its
ground-side pin, so the source origin is grounded with a vertical
wire.  A shunt (last) component is grounded through its far pin.
Multi-pin parts (BJT, MOSFET, opamps, ...) have their pin geometry
embedded in shape files, so they are placed without auto-wires and
reported as ``experimental``.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import cirfile
from .config import MicroCapInstall

# schematic name -> (attribute key, SPICE kind)
TWO_TERMINAL = {
    "Resistor": "RESISTANCE",
    "Capacitor": "CAPACITANCE",
    "Inductor": "INDUCTANCE",
    "Diode": None,
    "Zener": None,
    "Battery": "VALUE",
    "Sine Source": "MODEL",
    "Pulse Source": "MODEL",
    "Voltage Source": "VALUE",
    "Current Source": "VALUE",
}
SHAPE_LEN = 48
GAP = 16


def _find_template(install: MicroCapInstall, needed_names: list[str]) -> Path | None:
    """Find a V12 .cir in DATA whose compdefs cover the needed names."""
    if not install.data_dir:
        return None
    best: Path | None = None
    best_score = -1
    for p in install.data_dir.rglob("*.cir"):
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        if "Version=12" not in text[:400]:
            continue
        have = set(re.findall(r"\[compdef\]\nName=([^\n]+)", text))
        score = len(set(needed_names) & have)
        if score > best_score:
            best, best_score = p, score
        if score == len(set(needed_names)):
            return p
    return best


def _strip_template_junk(text: str) -> str:
    """Remove decorative [Object] (rectangles/title block) and
    [Grid Text] blocks inherited from the template file."""
    text = re.sub(r"\n\[Object\]\n.*?(?=\n\[|\Z)", "", text, flags=re.S)
    text = re.sub(r"\n\[Grid Text\]\n.*?(?=\n\[|\Z)", "", text, flags=re.S)
    return text


def _comp_block(name: str, px: tuple[int, int], rot: int, attrs: list[tuple[str, str]]) -> str:
    s = f"[Comp]\nName={name}\nPx={px[0]},{px[1]}\n"
    if rot:
        s += f"Rot={rot}\n"
    s += "\n"
    for idx, (key, value) in enumerate(attrs):
        s += f"[Attr]\nON={idx * 11},{idx * 11},{key}\nV={value}\nStyle=8192\n\n"
    return s


def _wire(a: tuple[int, int], b: tuple[int, int]) -> str:
    return f"[Wire]\nPxs={a[0]},{a[1]},{b[0]},{b[1]}\n\n"


def _replace_first_waveform(text: str, analysis: str, xexp: str, yexp: str) -> str:
    """Replace XExp/YExp of the first [WaveForm] for *analysis*."""
    pattern = re.compile(
        r"(\[WaveForm\]\nAnalysis=" + re.escape(analysis) + r"\n.*?)(XExp=)[^\n]*\n(YExp=)[^\n]*",
        re.S,
    )
    def repl(m: re.Match) -> str:
        return f"{m.group(1)}{m.group(2)}{xexp}\n{m.group(3)}{yexp}"
    return pattern.sub(repl, text, count=1)


def _set_waveform_ranges(text: str, analysis: str, xrng: str, yrng: str) -> str:
    """Set XRng/YRng of the first [WaveForm] for *analysis*."""
    pattern = re.compile(
        r"(\[WaveForm\]\nAnalysis=" + re.escape(analysis) + r"\n.*?)(XRng=)[^\n]*\n(YRng=)[^\n]*",
        re.S,
    )
    def repl(m: re.Match) -> str:
        return f"{m.group(1)}{m.group(2)}{xrng}\n{m.group(3)}{yrng}"
    return pattern.sub(repl, text, count=1)


def _drop_extra_waveforms(text: str, analysis: str) -> str:
    """Keep only the first [WaveForm] for *analysis*.

    Templates carry waveforms for nodes that do not exist in the
    generated circuit; Micro-Cap aborts the run on the first stale
    expression, so extras are removed.
    """
    pattern = re.compile(
        r"\n\[WaveForm\]\nAnalysis=" + re.escape(analysis) + r"\n.*?(?=\n\[|\Z)",
        re.S,
    )
    matches = list(pattern.finditer(text))
    for m in reversed(matches[1:]):
        text = text[: m.start()] + text[m.end():]
    return text


def _set_limits(text: str, analysis: str, values: dict[str, str]) -> str:
    """Update key=value pairs inside the first [Limits] for *analysis*."""
    def repl_section(m: re.Match) -> str:
        body = m.group(1)
        for key, value in values.items():
            body = re.sub(rf"^{re.escape(key)}=.*$", f"{key}={value}", body, flags=re.M)
        return body
    pattern = re.compile(
        r"(\[Limits\]\nAnalysis=" + re.escape(analysis) + r"\n.*?)(?=\n\[|\Z)", re.S
    )
    return pattern.sub(repl_section, text, count=1)


def build_schematic(
    install: MicroCapInstall,
    title: str,
    chain: list[dict],
    shunts: list[dict] | None = None,
    analysis_limits: dict | None = None,
    model_lines: list[str] | None = None,
) -> dict:
    """Build a .cir from a series chain.

    ``chain`` items: {"name": schematic name, "part": "R1",
    "value": "1k", "model": "1MHZ"}.  The first item is expected to
    be a source.  ``shunts`` items have the same shape and are placed
    under the chain, grounded through their far pin.
    """
    needed = [c["name"] for c in chain] + [s["name"] for s in (shunts or [])]
    template = _find_template(install, needed)
    if template is None:
        raise RuntimeError("no V12 .cir template found in the Micro-Cap DATA folder")
    src = template.read_text(errors="ignore")
    start = re.search(r"\n\[(Comp|Wire)\]\n", src[src.find("[Circuit]"):])
    if not start:
        raise RuntimeError(f"template {template} has no component section")
    start = src.find("[Circuit]") + start.start() + 1
    end = src.find("[Schematic]")
    if end < 0:
        raise RuntimeError(f"template {template} has no [Schematic] section")

    y = 200
    x = 100
    parts = ""
    node_x: list[int] = []  # x of each chain component origin
    prev_far: tuple[int, int] | None = None
    for item in chain:
        px = (x, y)
        node_x.append(x)
        attrs: list[tuple[str, str]] = [("PART", item["part"])]
        key = TWO_TERMINAL.get(item["name"])
        if key and item.get("value"):
            attrs.append((key, item["value"]))
        if item.get("model"):
            attrs.append(("MODEL", item["model"]))
        parts += _comp_block(item["name"], px, item.get("rot", 0), attrs)
        # "reverse" swaps which pin the incoming/outgoing wires touch:
        # the incoming wire goes to the far pin and the outgoing wire
        # leaves from the origin pin.  Needed for diodes, whose anode
        # is the far pin (Rot does not affect pin mapping in batch mode).
        if item.get("reverse"):
            if prev_far is not None:
                parts += _wire(prev_far, (x + SHAPE_LEN, y))
            prev_far = (x, y)
        else:
            if prev_far is not None:
                parts += _wire(prev_far, px)
            prev_far = (x + SHAPE_LEN, y)
        x += SHAPE_LEN + GAP
    # ground the source origin pin (first component)
    parts += _comp_block("Ground", (node_x[0], y + 48), 0, [])
    parts += _wire((node_x[0], y), (node_x[0], y + 48))
    # ground the last chain component through its far pin
    if chain:
        parts += _comp_block("Ground", (node_x[-1] + SHAPE_LEN, y + 48), 0, [])
        parts += _wire((node_x[-1] + SHAPE_LEN, y), (node_x[-1] + SHAPE_LEN, y + 48))
    # shunts: placed below the chain at the node after each series part,
    # grounded through their far pin.  A shunt may name the chain
    # component it follows with "after" (default: its list index).
    for idx, shunt in enumerate(shunts or []):
        after = shunt.get("after", idx)
        sx = node_x[after] + SHAPE_LEN + GAP if after < len(node_x) else node_x[-1]
        attrs = [("PART", shunt["part"])]
        key = TWO_TERMINAL.get(shunt["name"])
        if key and shunt.get("value"):
            attrs.append((key, shunt["value"]))
        if shunt.get("model"):
            attrs.append(("MODEL", shunt["model"]))
        parts += _comp_block(shunt["name"], (sx, y + 64), shunt.get("rot", 0), attrs)
        parts += _wire((sx, y), (sx, y + 64))
        parts += _comp_block("Ground", (sx + SHAPE_LEN, y + 112), 0, [])
        parts += _wire((sx + SHAPE_LEN, y + 64), (sx + SHAPE_LEN, y + 112))
    out = src[:start] + parts + src[end:]
    last_part = chain[-1]["part"] if chain else "R1"
    out = _strip_template_junk(out)
    out = _finish(out, analysis_limits, model_lines, last_part)
    return {"text": out, "template": str(template), "chain": chain, "shunts": shunts or []}


def _finish(out: str, analysis_limits: dict | None, model_lines: list[str] | None,
            plot_part: str) -> str:
    """Fix waveforms/limits for requested analyses and write model lines."""
    # Fix the first waveform for each requested analysis so the batch
    # run does not abort on a stale expression from the template.
    if analysis_limits:
        if "transient" in analysis_limits:
            lim = analysis_limits["transient"]
            out = _set_limits(out, "Transient", {
                "TMax": str(lim.get("tstop", "10m")),
                "TStep": str(lim.get("tstep", 0)),
                "NPts": str(lim.get("npts", 51)),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _replace_first_waveform(out, "Transient", "T", f"v({plot_part})")
            out = _set_waveform_ranges(out, "Transient", f"{lim.get('tstop', '10m')},0", "80,-80")
            out = _drop_extra_waveforms(out, "Transient")
        if "ac" in analysis_limits:
            lim = analysis_limits["ac"]
            out = _set_limits(out, "AC", {
                "FRange": f"{lim.get('fmax', '100k')},{lim.get('fmin', 1)}",
                "NPts": str(lim.get("npts", 101)),
                "Sweep type": str(lim.get("sweep", "Log")),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _replace_first_waveform(out, "AC", "F", f"v({plot_part})")
            out = _drop_extra_waveforms(out, "AC")
        if "dc" in analysis_limits:
            lim = analysis_limits["dc"]
            out = _set_limits(out, "DC", {
                "I1Range": f"{lim.get('stop', 5)},{lim.get('start', 0)},{lim.get('step', 1)}",
                "NPts": str(lim.get("npts", 51)),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _replace_first_waveform(out, "DC", "DCINPUT1", f"v({plot_part})")
            out = _drop_extra_waveforms(out, "DC")
    if model_lines:
        # Write model lines into the first [Text Area] (Page=1)
        def repl_text_area(m: re.Match) -> str:
            body = m.group(0)
            lines = [l for l in body.splitlines() if not l.startswith("Text=")]
            for model in model_lines:
                lines.append(f"Text={model}")
            return "\n".join(lines)
        out = re.sub(r"\[Text Area\]\nSection=0\nPage=1\n.*?(?=\n\[|\Z)", repl_text_area, out, count=1, flags=re.S)
    return out


def build_schematic_free(
    install: MicroCapInstall,
    title: str,
    components: list[dict],
    wires: list[tuple[tuple[int, int], tuple[int, int]]],
    analysis_limits: dict | None = None,
    model_lines: list[str] | None = None,
    plot_part: str = "R1",
) -> dict:
    """Build a .cir from explicit placements.

    ``components`` items: {"name", "part", "px": (x, y), "rot": int,
    "value": ..., "model": ...} — ``rot`` rotates the drawn shape and
    moves the far pin (48 px from ``px``) accordingly; the origin pin
    stays at ``px``.  ``wires`` are axis-aligned segments whose
    endpoints must land exactly on pin positions.
    """
    needed = [c["name"] for c in components]
    template = _find_template(install, needed)
    if template is None:
        raise RuntimeError("no V12 .cir template found in the Micro-Cap DATA folder")
    src = template.read_text(errors="ignore")
    start = re.search(r"\n\[(Comp|Wire)\]\n", src[src.find("[Circuit]"):])
    if not start:
        raise RuntimeError(f"template {template} has no component section")
    start = src.find("[Circuit]") + start.start() + 1
    end = src.find("[Schematic]")
    if end < 0:
        raise RuntimeError(f"template {template} has no [Schematic] section")

    parts = ""
    for item in components:
        attrs: list[tuple[str, str]] = []
        if item.get("part"):
            attrs.append(("PART", item["part"]))
        key = TWO_TERMINAL.get(item["name"])
        if key and item.get("value"):
            attrs.append((key, item["value"]))
        if item.get("model"):
            attrs.append(("MODEL", item["model"]))
        if item.get("package"):
            attrs.append(("PACKAGE", item["package"]))
        parts += _comp_block(item["name"], tuple(item["px"]), item.get("rot", 0), attrs)
    for a, b in wires:
        parts += _wire(a, b)
    out = src[:start] + parts + src[end:]
    out = _strip_template_junk(out)
    out = _finish(out, analysis_limits, model_lines, plot_part)
    return {"text": out, "template": str(template), "components": components, "wires": wires}
