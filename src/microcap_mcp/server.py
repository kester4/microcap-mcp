"""MCP server for Micro-Cap 12.

Tools cover the everyday workflow: build SPICE circuits (.ckt) and
schematics (.cir), run batch analyses (transient, AC, DC, harmonic /
intermodulation distortion, stability, worst-case), edit component
values, read existing circuits and numeric output, and inspect the
installed libraries / example circuits.

Batch mode is the only non-interactive execution path.  Every batch
line must end with an image command (see runner.py).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .analysis import cursors, numeric, runner, waveform
from .schematic import catalog, render, schematic
from .core import cirfile
from .core.config import (
    detect_install,
    ensure_workdir,
    repair_mcap_dat_paths,
    safe_output_path,
    workdir,
)
from .analysis.spice import (Component, _parse_eng, analysis_to_directives,
                    build_spice_text, parse_spice_text, source_dc_value,
                    validate_print_expressions)

mcp = FastMCP("microcap")


def _install():
    return detect_install()


def _normalize_wires(wires: list | None) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Accept wires as [[x1, y1], [x2, y2]] or flat [x1, y1, x2, y2]."""
    out: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for w in wires or []:
        try:
            if len(w) == 4 and all(isinstance(v, (int, float)) for v in w):
                a, b = (int(w[0]), int(w[1])), (int(w[2]), int(w[3]))
            else:
                (a, b) = ((int(w[0][0]), int(w[0][1])),
                          (int(w[1][0]), int(w[1][1])))
        except (TypeError, ValueError, IndexError) as exc:
            raise ValueError(
                f"wire {w!r} must be [[x1, y1], [x2, y2]] or [x1, y1, x2, y2]") from exc
        out.append((a, b))
    return out


_COMPONENT_KEYS = {"kind", "part", "nodes", "value", "model",
                   "source_type", "params", "raw", "ic"}
_IC_ALIASES = {"ic", "initial", "ic_value"}


def _component_from_dict(d: dict) -> Component:
    unknown = sorted(set(d) - _COMPONENT_KEYS)
    if unknown:
        raise ValueError(
            f"component {d.get('part', '?')}: unknown keys {unknown}; "
            f"accepted: {sorted(_COMPONENT_KEYS)} (initial conditions "
            "go in params: {'ic': 33} for capacitors/inductors)")
    params = dict(d.get("params", {}))
    if not isinstance(params, dict):
        raise ValueError(
            f"component {d.get('part', '?')}: params must be a dict, "
            f"got {type(params).__name__} (e.g. {params!r}); use "
            '{"voff": 0, "va": 66, "freq": 50} for SIN sources')
    # X* names are subckt calls in SPICE; a voltage/current source
    # named X5 becomes "X5 ... <model>" and batch fails with
    # "Can't find subckt".  Reject early instead of writing a bad file.
    part = str(d.get("part", ""))
    if part[:1].upper() == "X" and d.get("kind") in ("voltage_source", "current_source"):
        raise ValueError(
            f"component {part}: X* names are subckt calls in SPICE; "
            f"use a V* / I* name for a {d.get('kind')}")
    # Top-level ic/initial/ic_value become params.ic (C/L only).
    for alias in _IC_ALIASES:
        if alias in d and d[alias] is not None:
            params.setdefault("ic", d[alias])
    if set(params) - {"ic", "initial", "ic_value"} == set() and params and d.get("kind") not in ("capacitor", "inductor"):
        raise ValueError(
            f"component {d.get('part', '?')}: initial conditions are "
            "only for capacitors/inductors")
    return Component(
        kind=d.get("kind", "raw"),
        part=d.get("part", ""),
        nodes=list(d.get("nodes", [])),
        value=d.get("value"),
        model=d.get("model"),
        source_type=d.get("source_type"),
        params=params,
        raw=d.get("raw"),
    )


def _analyses_to_print_map(analyses: list[dict]) -> dict[str, list[str]]:
    """Default .PRINT expressions: plot every node voltage per analysis."""
    result: dict[str, list[str]] = {}
    for a in analyses:
        kind = a.get("type", "").lower()
        exprs = a.get("print_expressions")
        if exprs:
            key = {"transient": "TRAN", "ac": "AC", "dc": "DC"}.get(kind)
            if key:
                result[key] = list(exprs)
    return result


# ---------------------------------------------------------------- install

@mcp.tool()
def microcap_install_status() -> dict:
    """Detect the Micro-Cap 12 installation and report broken library paths."""
    inst = _install()
    return inst.to_dict()


@mcp.tool()
def microcap_repair_paths() -> dict:
    """Fix stale COMPONENT_FILE/SHAPE_FILE/TITLE_BLOCK_FILE paths in mcap.dat.

    A backup (mcap.dat.bak-agent) is written next to the original.
    Only use this when microcap_install_status reports broken_paths.
    """
    inst = _install()
    return repair_mcap_dat_paths(inst)


@mcp.tool()
def microcap_open_in_gui(path: str) -> dict:
    """Launch Micro-Cap 12 with the given circuit file (human inspection)."""
    inst = _install()
    if not inst.exe:
        return {"ok": False, "error": "Micro-Cap executable not found"}
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    subprocess.Popen([str(inst.exe), str(p)], cwd=str(inst.home or p.parent))
    return {"ok": True, "launched": str(inst.exe), "file": str(p)}


# ------------------------------------------------------------- browsing

@mcp.tool()
def microcap_list_examples(kind: str = "all", limit: int = 200) -> dict:
    """List example circuits from the Micro-Cap DATA folder.

    kind: "all" | "schematic" (.cir) | "spice" (.ckt/.cir)
    """
    inst = _install()
    return {"examples": catalog.list_examples(inst, kind, limit)}


@mcp.tool()
def microcap_list_libraries() -> dict:
    """List model/component library files in the Micro-Cap LIBRARY folder."""
    inst = _install()
    return {"libraries": catalog.list_libraries(inst)}


@mcp.tool()
def microcap_component_catalog(limit: int = 500) -> dict:
    """List schematic component types (compdefs) from Standard.cmp.

    When Standard.cmp is available it is the source (the GUI's own
    database, 45k+ entries, sorted by name); otherwise example .cir
    files in DATA are scanned.  Use microcap_primitive_catalog for
    the red Analog/Digital Primitives menus specifically.
    """
    inst = _install()
    return {"components": catalog.scan_compdefs(inst, limit)}


@mcp.tool()
def microcap_primitive_groups() -> dict:
    """Analog/Digital Primitives menu groups with leaf counts.

    Parsed from Standard.cmp, i.e. exactly the tree the GUI Browse
    pane shows (Analog Primitives 271, Digital Primitives 88).
    """
    inst = _install()
    return {"groups": catalog.list_primitive_groups(inst)}


@mcp.tool()
def microcap_primitive_catalog(category: str | None = None,
                               top: str | None = None) -> dict:
    """Red-category primitives: name, definition, shape, pins, groups.

    Covers the categories marked in the GUI screenshots (Analog:
    Passive/Active/Waveform/Function/Laplace/Z/Connectors/SMPS/
    Special Purpose/N-Port/Switched Capacitor/Stability; Digital:
    Standard/Tri-State gates, flip-flops, latches, pullups,
    delay, PLA, pin delay, AtoD/DtoA, stimulus, filter macros).
    Filter by *category* (e.g. "SMPS") or *top* ("Analog Primitives"
    / "Digital Primitives").
    """
    from .schematic import primitives as _prim
    inst = _install()
    prim = _prim.load_primitives(inst)
    if not prim.available():
        return {"ok": False, "error": "Standard.cmp not found in the Micro-Cap install"}
    out = []
    for cat, top_name, _subgroup, name in prim.red_names():
        if category and cat != category:
            continue
        if top and top_name != top:
            continue
        info = prim.info(name) or {}
        out.append({
            "category": cat, "top": top_name, "name": name,
            "definition": info.get("definition", ""),
            "shape": info.get("shape", ""),
            "memo": info.get("memo", ""),
            "pins": [{"name": p, "x": x, "y": y} for p, x, y in info.get("pins", [])],
            "label_offset": info.get("label_offset"),
            "digital": prim.is_digital(name),
        })
    return {"components": out, "count": len(out)}


@mcp.tool()
def microcap_create_primitive_gallery(category: str | None = None,
                                      top: str | None = None,
                                      cols: int = 6,
                                      render: bool = True,
                                      scale: int = 2) -> dict:
    """Build one .cir per red primitive category, components in a grid.

    No wires — a visual reference for comparing a GUI screenshot
    with ``microcap_render_schematic`` symbol by symbol.  With
    *render* (default) each .cir is also rendered to a PNG in the
    workdir.  Filter by *category* (e.g. "AtoD Converters") or
    *top*; unfiltered builds all 23 red categories (~280 parts).
    """
    inst = _install()
    if not inst.found:
        return {"ok": False, "error": "Micro-Cap installation not found"}
    try:
        result = schematic.build_primitive_gallery(inst, category, top, cols)
    except Exception as exc:  # noqa: BLE001 - report as tool error
        return {"ok": False, "error": str(exc)}
    files = []
    for f in result["files"]:
        dest = safe_output_path(f["filename"])
        dest.write_text(f["text"], encoding="utf-8")
        entry = {"category": f["category"], "path": str(dest),
                 "components": [c["name"] for c in f["components"]],
                 "warnings": f.get("warnings", [])}
        if render:
            from .schematic import render as _render
            try:
                data, info = _render.render_schematic(f["text"], scale=scale)
                png = safe_output_path(f["filename"].replace(".cir", ".png"))
                png.write_bytes(data)
                entry["render_path"] = str(png)
                entry["render"] = info
            except Exception as exc:  # noqa: BLE001 - keep the .cir, report the render
                entry["render_error"] = str(exc)
        files.append(entry)
    return {"ok": True, "files": files}


@mcp.tool()
def microcap_search_models(query: str, limit: int = 20) -> dict:
    """Search .lib/.mod/.mac/.lbr files for a .MODEL/.SUBCKT by name."""
    inst = _install()
    return {"models": catalog.search_models(inst, query, limit)}


@mcp.tool()
def microcap_read_circuit(path: str) -> dict:
    """Parse an existing .cir or .ckt circuit file into a structured summary.

    For .cir files the result also includes "nets": pin groups joined
    by wires (from microcap_schematic_nets), so waveform nodes can be
    identified by part/pin names instead of probing node numbers.
    """
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    text = p.read_text(errors="ignore")
    if p.suffix.lower() == ".cir":
        parsed = cirfile.parse_cir(text)
        return {"ok": True, "kind": "schematic", **parsed,
                "nets": schematic.compute_nets(parsed)}
    return {"ok": True, "kind": "spice", **parse_spice_text(text)}


@mcp.tool()
def microcap_schematic_nets(path: str) -> dict:
    """Group a .cir file's component pins into electrical nets.

    Pins joined by wires (or sharing a coordinate) form one net.
    Micro-Cap assigns node numbers only at run time, so nets carry
    part/pin names and pixel coordinates, not node numbers.  Ground
    nets are flagged.  Use this to see which pins share a node before
    choosing waveform expressions.
    """
    p = Path(path)
    if not p.is_file() or p.suffix.lower() != ".cir":
        return {"ok": False, "error": f"expected an existing .cir file: {path}"}
    parsed = cirfile.parse_cir(p.read_text(errors="ignore"))
    return {"ok": True, "path": str(p), **schematic.compute_nets(parsed)}


# ------------------------------------------------------------- creation

@mcp.tool()
def microcap_create_spice(
    title: str,
    components: list[dict],
    analyses: list[dict] | None = None,
    models: list[str] | None = None,
    params: list[dict] | None = None,
    defines: list[dict] | None = None,
    includes: list[str] | None = None,
    filename: str = "circuit.ckt",
    print_expressions: dict[str, list[str]] | None = None,
    measures: list[str] | None = None,
) -> dict:
    """Build a SPICE (.ckt) circuit file and save it in the workdir.

    Component example: {"kind": "resistor", "part": "R1",
    "nodes": ["IN", "OUT"], "value": "1k"}.  Kinds: resistor,
    capacitor, inductor, diode, bjt, mosfet, jfet, voltage_source,
    current_source, subckt, tline, raw.  Sources use source_type
    (DC/AC/SIN/PULSE/PWL/EXP/SFFM) and params.  SIN params:
    {"voff", "va", "freq", "delay", "phase", "damp"} (aliases
    amplitude/A, frequency/F, offset, damping); unknown keys are
    rejected.  AC sources: params {"ac": "<magnitude> <phase_deg>"}
    (magnitude is a peak value, phase in degrees).  Note: SIN
    phase is not honoured in transient batch runs — use AC
    sources for phase-shifted (e.g. three-phase) experiments.
    Analyses: transient,
    ac, dc, op, tf, noise, sens, step (see Reference Manual ch. 30).
    print_expressions maps TRAN/AC/DC to expressions for .PRINT.
    measures: verbatim .MEASURE lines (e.g. ".MEASURE TRAN PK MAX
    V(OUT) FROM=0 TO=10m") for GUI display only — batch .TNO/.ANO
    do not contain .MEASURE results; use microcap_peak_valley /
    microcap_go_to_y for batch numbers.
    """
    try:
        comps = [_component_from_dict(c) for c in components]
        pe = print_expressions or _analyses_to_print_map(analyses or [])
        text = build_spice_text(title, comps, analyses, models, params, defines, includes,
                                print_expressions=pe, measures=measures)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    dest = safe_output_path(filename)
    dest.write_text(text, encoding="ascii")
    warnings: list[str] = []
    for c in components:
        if c.get("kind") == "subckt" and c.get("model"):
            try:
                hits = catalog.search_models(_install(), c["model"], limit=5)
            except Exception:
                hits = []
            if hits and all(h.get("binary") for h in hits):
                warnings.append(
                    f"subckt model {c['model']!r} exists only in binary "
                    f".lbr libraries ({', '.join(h['file'] for h in hits)}); "
                    ".INCLUDE/.LIB of a .lbr does not resolve it in batch "
                    "('Can't find subckt ...'). Use a .cir schematic "
                    "(microcap_create_schematic_free) instead - the GUI "
                    "resolves binary-library models there.")
    return {"ok": True, "path": str(dest), "text": text, "warnings": warnings}


@mcp.tool()
def microcap_create_schematic(
    title: str,
    chain: list[dict],
    shunts: list[dict] | None = None,
    analysis_limits: dict | None = None,
    model_lines: list[str] | None = None,
    stepping: dict | None = None,
    filename: str = "circuit.cir",
) -> dict:
    """Build a schematic (.cir) from a series chain of two-terminal parts.

    chain items: {"name": "Resistor", "part": "R1", "value": "1k"}.
    Supported names: Resistor, Capacitor, Inductor, Diode, Zener,
    Battery, Sine Source, Pulse Source, Voltage Source, Current
    Source, Switch (chain uses the output pair; control pins float).
    The first item should be a source; its origin pin is grounded
    automatically.  shunts are placed below the chain, grounded via
    their far pin.  model_lines: only custom models (e.g. SIN sources,
    $GENERIC).  Device .MODEL lines for library parts (2N2222,
    LF155A, ...) are dropped automatically — Micro-Cap resolves those
    from the binary .lbr libraries, and inlining a text .lib
    definition would override it with different parameters.  SIN/PULSE
    source models are always kept, including library names like 60HZ.
    analysis_limits: {"transient":
    {"tstop": "10m", "npts": 51}, "ac": {"fmin": 1, "fmax": "100k",
    "npts": 101}} — transient/ac/dc entries may carry "waveforms":
    a list of expressions for multi-curve plots.  "dynamicac" /
    "dynamicdc" set the GUI Dynamic analysis limits (Temp, FreqList,
    SliderPer, display modes) when the template has them.  stepping:
    {"name": "C1", "from": "1u", "to": "101u", "value": "10u"}.
    For arbitrary layouts (vertical parts, ground buses, multi-pin
    parts) use microcap_create_schematic_free instead.
    """
    inst = _install()
    if not inst.found:
        return {"ok": False, "error": "Micro-Cap installation not found"}
    try:
        result = schematic.build_schematic(inst, title, chain, shunts, analysis_limits, model_lines, stepping)
    except Exception as exc:  # noqa: BLE001 - report as tool error
        return {"ok": False, "error": str(exc)}
    dest = safe_output_path(filename)
    dest.write_text(result["text"], encoding="utf-8")
    return {"ok": True, "path": str(dest), "template": result["template"],
            "chain": chain, "shunts": shunts or [],
            "dropped_model_lines": result.get("dropped_model_lines", [])}


@mcp.tool()
def microcap_create_schematic_free(
    title: str,
    components: list[dict],
    wires: list[list] | None = None,
    analysis_limits: dict | None = None,
    model_lines: list[str] | None = None,
    plot_part: str = "R1",
    stepping: dict | None = None,
    filename: str = "circuit.cir",
    view: dict | None = None,
    annotations: list[dict] | None = None,
) -> dict:
    """Build a schematic (.cir) from explicit component placements.

    Use this for layouts that are not a horizontal chain (vertical
    sources, ground buses, multi-pin parts).  Component items:
    {"name": "Resistor", "part": "R1", "px": [x, y], "rot": 0,
    "value": "1k", "model": ..., "package": ...}.  Pullup has a
    single "Digital" pin at +40 px in y at rot 0 (its compdef is
    built in — DATA has none); wire to that pin, not to Px.
    Ground hangs down from the wire: use rot 7 (rot 0 is
    auto-corrected to 7 — at rot 0 the symbol runs sideways along
    the wire and overlaps it).
    Diagonal diodes: use the "D45" primitive (Definition=Diode,
    pins Anode at px and Cathode at px+(40,±40) depending on rot)
    for bridge diamonds instead of a horizontal Diode with a
    diagonal wire — rot 3 points up-right (L->T), rot 7 down-right
    (T->R), rot 7 at the left vertex points down-right (L->B),
    rot 3 at the bottom vertex points up-right (B->R).
    Digital items accept "timing_model"/"io_model" (model names,
    defaults D0_GATE/IO_STD) and numeric "mntymxdly"/"io_level"
    (default 0).  Stim1: pass "digital": True plus
    "attrs": [["FORMAT", "1"], ["COMMAND", "CLEAR1"]] and put the
    whole ".DEFINE CLEAR1" block (header + body lines) in
    model_lines.  "attrs" is a list of [key, value] pairs appended
    verbatim after the standard attributes.  Wires accept both
    [[x1, y1], [x2, y2]] and flat [x1, y1, x2, y2].  Pin positions
    for any component type come from microcap_component_pins; wire
    endpoints must land exactly on pin positions, and ground-bus
    segments should be split at every drop point (a wire ending in
    the interior of another wire is not reliably connected).  Items
    with "digital": true get the standard digital attribute set
    (TIMING MODEL / I/O MODEL / POWER NODE / GROUND NODE).  DClock is
    a Macro: pass "zerowidth"/"onewidth" (or "params") and the builder
    writes FILE=DClock + Param:ZEROWIDTH/ONEWIDTH automatically.
    Switch
    is 4-pin (Plus/Minus Output + Plus/Minus Input, VALUE like
    "V, 0, 1"); a Voltage Source accepts a full VALUE string,
    e.g. "DC 0 AC 10 0 Sin 0 5 50 0 0 120" for a phase-shifted
    three-phase source.  Dependent sources (VofV, IofV, EVOFV, ...)
    take "value" as the gain; function sources (NFV, NFI, NTVofV)
    as the expression/table; Laplace sources (LFVofV, ...) use
    "laplace"; Z-transform sources use "zexp" + "clock_frequency";
    macros use "file" + "params" (e.g. {"LOW": "-2"} -> Param:LOW);
    TLine uses "model" + "pcb"; K uses "inductors" + "coupling".
    VofV/IofV/LF*/Z* are 4-pin (output pair at +48 px, input pair
    at the origin, pairs 48 px apart vertically) — use
    microcap_component_pins for their wire endpoints.  model_lines:
    custom models; device .MODEL lines for library parts (2N2222,
    LF155A) are dropped in favour of the binary .lbr definitions,
    but SIN/PULSE source models are always kept, including library
    names like 60HZ, so ".MODEL MYHZ SIN (A=1 F=50)" overrides
    the library default.  analysis_limits
    transient may also carry "tstart" (default 0) and "tstep";
    transient/ac/dc may carry "waveforms": a list of expressions
    plotted as separate curves, e.g. ["v(V1)", "v(R1)"] or
    ["v(OUT)", "ph(v(OUT))"], and "yrng": "max,min" plot range
    (transient default "80,-80").  A "dc" entry needs "source" (the
    sweep variable, e.g. "V1") or the batch run fails with
    "Error Source not found".  "dynamicac"/"dynamicdc" set GUI
    Dynamic analysis limits.  After building, call
    microcap_schematic_nets on the result to see which pins share
    a node before choosing waveform node numbers.
    stepping: {"name": "C1", "from": "1u", "to": "101u", "value": "10u"}.
    Keep px coordinates >= 100 (0,0 triggers an "illegal coordinates"
    warning).  Wire interiors crossing each other are NOT connected
    (verified), but a wire endpoint in the interior of another wire
    is unreliable, so split trunks at every drop point.  Digital
    waveforms must use node numbers, e.g. ["d(1)", "d(13)"] from
    microcap_schematic_nets predicted_node — d(<part>) is illegal.
    Wires may be diagonal (e.g. star branches [[500, 450], [640, 530]]);
    crossings do not connect.  view: {"scale": 1.0} sets the GUI zoom
    on open (larger = further out; default {"fit": True} fits the
    whole layout).  annotations: [{"text": "A", "px": [x, y]}] free
    text labels ([Grid Text]) for phase/terminal letters like A, B,
    C, 0 — use them to reproduce a reference picture exactly.
    """
    inst = _install()
    if not inst.found:
        return {"ok": False, "error": "Micro-Cap installation not found"}
    try:
        wire_list = _normalize_wires(wires)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        result = schematic.build_schematic_free(
            inst, title, components, wire_list, analysis_limits, model_lines,
            plot_part, stepping, view=view, annotations=annotations)
    except Exception as exc:  # noqa: BLE001 - report as tool error
        return {"ok": False, "error": str(exc)}
    dest = safe_output_path(filename)
    dest.write_text(result["text"], encoding="utf-8")
    warnings = list(result.get("warnings", []))
    if any(isinstance(c, dict) and c.get("name") == "Switch" for c in components or []):
        warnings.append("Switch is 4-pin: its control (input) pins must be "
                        "wired to a control source and VALUE set like "
                        '"V, 0, 1" (control threshold); with floating '
                        "control pins the switch never conducts in batch runs")
    return {"ok": True, "path": str(dest), "template": result["template"],
            "components": components, "wires": wire_list,
            "dropped_model_lines": result.get("dropped_model_lines", []),
            "warnings": warnings}


@mcp.tool()
def microcap_component_pins(name: str, px: list[int], rot: int = 0) -> dict:
    """Absolute pixel positions of a component's pins at Px/Rot.

    Derived from the [compdef] Pin offsets in Standard.cmp (the
    GUI's database), falling back to built-ins and DATA examples
    (scale 8 px/unit, Rot transforms the offset).  Use the result
    to place [Wire] endpoints when building a schematic.
    Two-terminal parts are horizontal at rot 0/2 (far pin ±48 px in
    x) and vertical at rot 1/3 (far pin +48/-48 px in y); pass rot
    explicitly — the default rot 0 never gives vertical pins.
    """
    inst = _install()
    if not inst.found:
        return {"ok": False, "error": "Micro-Cap installation not found"}
    pins = schematic.lookup_pin_positions(inst, name, (px[0], px[1]), rot)
    if not pins:
        return {"ok": False, "error": f"no Pin entries for {name} in Standard.cmp or DATA"}
    return {"ok": True, "name": name, "px": px, "rot": rot,
            "pins": {k: list(v) for k, v in pins.items()},
            **_pin_polarity(pins)}


def _pin_polarity(pins: dict) -> dict:
    """Explicit Plus/Minus coordinates (two-terminal parts).

    Pin names are the source of truth: e.g. Battery Plus is at +48 px
    from Px at rot 0, so at rot 1 it is +48 px in y (down) and at
    rot 3 it is -48 px in y (up) — wire to ``plus``/``minus``, not to
    a guessed side.
    """
    out: dict = {}
    if "Plus" in pins:
        out["plus"] = list(pins["Plus"])
    if "Minus" in pins:
        out["minus"] = list(pins["Minus"])
    return out
@mcp.tool()
def microcap_render_schematic(
    path: str,
    filename: str | None = None,
    scale: int = 2,
    labels: list[dict] | None = None,
    show_nodes: bool = True,
    dynamic: dict | None = None,
    meter_values: dict | None = None,
) -> dict:
    """Render a .cir schematic to a PNG image for reports/protocols.

    Drawn from the .cir itself ([shapedef] primitives, wires, visible
    attributes, [Grid Text]) in the GUI [Page] colours, with node
    numbers — batch ``/ic`` hangs non-interactively, so this is the
    GUI-free way to get a schematic picture resembling a GUI
    screenshot.  For Dynamic DC use ``dynamic``
    ({"voltages": {node: value}, "currents": {PART: amps}}): node
    markers become ``n:value`` and blue current boxes appear beside
    two-terminal parts.  Add ``"mode": "ac"`` for Dynamic AC, where
    node boxes show the phasor magnitude only.  Animated Meter bodies are
    drawn from their attrs; ``meter_values`` ({PART: display
    string}) shows a measured reading.  Free-floating green
    ``labels`` ({"text", "px": [x, y]}) are a legacy fallback — do
    not use them for node voltages/currents.  Requires Pillow.
    """
    p = Path(path)
    if not p.is_file() or p.suffix.lower() != ".cir":
        return {"ok": False, "error": f"expected an existing .cir file: {path}"}
    try:
        data, info = render.render_schematic(
            p.read_text(errors="ignore"), scale=scale, labels=labels,
            show_nodes=show_nodes, dynamic=dynamic,
            meter_values=meter_values)
    except ImportError as exc:
        return {"ok": False, "error": f"Pillow is required to render schematics: {exc}"}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    dest = safe_output_path(filename or f"{p.stem}_schematic.png")
    dest.write_bytes(data)
    return {"ok": True, "path": str(dest), **info}


@mcp.tool()
def microcap_render_waveform(
    path: str,
    cir_path: str | None = None,
    columns: list[str] | None = None,
    markers: str = "peak_valley",
    prominence: float = 0.0,
    cursors_pair: list[float] | None = None,
    left_column: str | None = None,
    right_column: str | None = None,
    cursor_mode: str | None = None,
    y_range: list[float] | None = None,
    filename: str | None = None,
    width: int = 1520,
    log_x: bool = False,
    separate_panes: bool = False,
) -> dict:
    """Render a .TNO/.ANO/.DNO waveform table as a Micro-Cap Scope picture.

    Draws the plot area (dashed grid, blue axes, title), one curve per
    column and a legend footer.  Analog curves whose amplitudes
    differ by >=4x get separate stacked panes with their own Y scale
    (shared cursor pair); ``separate_panes=True`` gives every analog
    curve its own pane, like the GUI's per-expression Scope windows.
    Pass *cir_path* to take curve order,
    colours, visibility (``Enable=Hide``), XRng/YRng from the .cir
    ``[WaveForm]`` definitions.  All-``d(n)`` (0/1) tables get one
    lane per signal, like the GUI.  ``markers`` (default
    "peak_valley"): "none" | "high_low" | "peak_valley" — Left/Right
    cursors on the first two extrema of the plot (first peak of each
    of the first two curves; for a single curve, its first two peaks,
    or the peak and the first fall to peak/e for a decay), with
    yellow tags and a Left/Right/Delta/Slope footer, as in the
    protocols. Pass cursors_pair for other measurements.
    ``cursors_pair`` = [Left x, Right x] draws dashed cursor lines,
    yellow tags and a Left/Right/Delta/Slope footer.  ``y_range`` is
    [ymax, ymin] as in .cir YRng.  Requires a .PRINT table, i.e. a
    .ckt run — .cir batch runs write no waveform table.
    """
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    defs = None
    if cir_path:
        p = Path(cir_path)
        if not p.is_file():
            return {"ok": False, "error": f"cir file not found: {cir_path}"}
        defs = waveform.parse_waveform_defs(p.read_text(errors="ignore"))
    try:
        data, info = waveform.render_waveform(
            table, title=Path(path).name,
            columns=columns, defs=defs,
            y_range=tuple(y_range) if y_range else None,
            markers=markers, prominence=prominence,
            cursors_pair=tuple(cursors_pair) if cursors_pair else None,
            left_column=left_column, right_column=right_column,
            cursor_mode=cursor_mode,
            width=width, log_x=log_x, separate_panes=separate_panes)
    except ImportError as exc:
        return {"ok": False, "error": f"Pillow is required to render waveforms: {exc}"}
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}
    dest = safe_output_path(filename or f"{Path(path).stem}_waveform.png")
    dest.write_bytes(data)
    return {"ok": True, "path": str(dest), **info}


@mcp.tool()
def microcap_run_transient_plot(
    path: str,
    printstep: str | None = None,
    tstop: str = "10m",
    npts: int = 101,
    temp: float = 27,
    print_expressions: list[str] | None = None,
    tstep: str | None = None,
    nof: str | None = None,
    markers: str = "peak_valley",
    prominence: float = 0.0,
    cursors_pair: list[float] | None = None,
    left_column: str | None = None,
    right_column: str | None = None,
    cursor_mode: str | None = None,
    filename: str | None = None,
    width: int = 1520,
    separate_panes: bool = False,
) -> dict:
    """Run transient analysis and render the Scope picture in one call.

    For .ckt files the .TRAN/.PRINT directives are rewritten (as in
    microcap_run_transient) and the resulting .TNO table is drawn
    with microcap_render_waveform — by default with Peak/Valley
    markers (yellow tags, Left/Right/Delta/Slope footer), or with an
    explicit Left/Right cursor pair.  For .cir files the
    batch run writes no waveform table, so the batch ``/IA`` plot
    image is returned as ``plot`` (source "batch"); it has no left
    legend / Left-Right cursor readouts, unlike a GUI Scope
    screenshot or a .ckt render.
    """
    if printstep is None and Path(path).suffix.lower() == ".ckt":
        printstep = _default_printstep(path, tstop, npts)
    params: dict = {"printstep": printstep or "1u", "tstop": tstop,
                    "npts": npts, "temp": temp}
    if tstep is not None:
        params["tstep"] = tstep
    run = _run_spice_analysis(path, "transient", params,
                              print_expressions, "TRAN", nof=nof)
    if not run.get("ok"):
        return run
    out_file = (run.get("outputs", {}).get("transient") or {}).get("file")
    if not out_file:
        run["plot_error"] = "no transient numeric output produced"
        return run
    table, err = _load_waveform_table(out_file)
    if err:
        # .cir batch runs have no waveform table (operating point
        # only); fall back to the batch /IA plot image so the caller
        # still gets a usable graph instead of a bare error.
        image = run.get("image")
        if image and Path(image).is_file():
            run["plot"] = {"path": image, "source": "batch",
                           "note": ("batch /IA plot image; no waveform "
                                    "table for .cir runs, so no left "
                                    "legend / cursor readouts")}
            run["plot_error"] = err
        else:
            run["plot_error"] = err
        return run
    try:
        data, info = waveform.render_waveform(
            table, title=Path(path).name, markers=markers,
            prominence=prominence,
            cursors_pair=tuple(cursors_pair) if cursors_pair else None,
            left_column=left_column, right_column=right_column,
            cursor_mode=cursor_mode,
            width=width, separate_panes=separate_panes)
    except (ImportError, ValueError, IndexError) as exc:
        run["plot_error"] = str(exc)
        return run
    dest = safe_output_path(filename or f"{Path(path).stem}_transient.png")
    dest.write_bytes(data)
    run["plot"] = {"path": str(dest), **info}
    return run


@mcp.tool()
def microcap_convert_spice_to_schematic(
    source_path: str,
    filename: str = "converted.cir",
) -> dict:
    """Best-effort conversion of a .ckt with only two-terminal parts.

    Components are placed in file order on a horizontal chain.
    Returns an error listing the unsupported components if the file
    contains multi-pin devices.
    """
    p = Path(source_path)
    if not p.is_file():
        return {"ok": False, "error": f"file not found: {source_path}"}
    parsed = parse_spice_text(p.read_text(errors="ignore"))
    name_map = {"R": "Resistor", "C": "Capacitor", "L": "Inductor", "D": "Diode"}
    chain: list[dict] = []
    unsupported: list[str] = []
    for comp in parsed["components"]:
        letter = comp["part"][0].upper()
        if letter in name_map:
            tokens = comp["line"].split()
            value = tokens[-1] if len(tokens) > 3 else None
            chain.append({"name": name_map[letter], "part": comp["part"], "value": value})
        elif letter in ("V", "I"):
            chain.append({"name": "Voltage Source" if letter == "V" else "Current Source",
                          "part": comp["part"], "value": None})
        else:
            unsupported.append(comp["part"])
    if unsupported:
        return {"ok": False, "error": f"unsupported multi-pin components: {unsupported}"}
    if not chain:
        return {"ok": False, "error": "no two-terminal components found"}
    return microcap_create_schematic(p.stem, chain, filename=filename)


@mcp.tool()
def microcap_edit_component_value(path: str, part: str, key: str, value: str,
                                   output_path: str | None = None) -> dict:
    """Edit one attribute of a component in a .cir file.

    Example: key="RESISTANCE", value="4.7k" for part "R1".
    By default a new file ``<stem>_edited.cir`` is written in the
    workdir; pass output_path to choose the destination.
    """
    p = Path(path)
    if not p.is_file() or p.suffix.lower() != ".cir":
        return {"ok": False, "error": "expected an existing .cir file"}
    text = p.read_text(errors="ignore")
    new_text, changed = cirfile.set_component_attribute(text, part, key, value)
    if not changed:
        return {"ok": False, "error": f"component {part} not found in {path}"}
    dest = safe_output_path(output_path) if output_path else safe_output_path(f"{p.stem}_edited.cir")
    dest.write_text(new_text, encoding="utf-8", newline="\n")
    return {"ok": True, "path": str(dest), "part": part, "key": key, "value": value}


# ------------------------------------------------------------- analysis

@mcp.tool()
def microcap_run_analysis(
    path: str,
    analyses: list[str],
    defs: list[dict] | None = None,
    nof: str | None = None,
    save_analysis: bool = False,
    timeout: int = 120,
    wc_output: str | None = None,
) -> dict:
    """Run batch analyses on an existing .cir or .ckt file.

    analyses: transient, ac, dc, hd, id, stability, wc.
    defs: [{"name": "IND", "value": "1"}] for .DEFINE substitution.
    nof: numeric output base name; Micro-Cap ignores /NOF, so the
    generated file is renamed to <nof>.<ext> after a successful run.
    wc requires wc_output (an expression, e.g. "v(OUT)").
    Returns the batch log summary and parsed numeric output.
    """
    if any(a.lower() in ("op", "operating_point", "operating-point") for a in analyses):
        return {"ok": False,
                "error": "batch has no /OP flag (Micro-Cap rejects .OP in "
                         ".ckt); use microcap_run_operating_point, which "
                         "runs a DC LIST sweep at the source's current value"}
    inst = _install()
    try:
        return runner.run_batch(inst, Path(path), analyses, defs, nof,
                                save_analysis, timeout, wc_output)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


def _eng_str(value: float) -> str:
    """Short engineering string for a time step, e.g. 0.0001 -> '100u'."""
    for suffix, scale in (("m", 1e-3), ("u", 1e-6), ("n", 1e-9), ("p", 1e-12)):
        if value >= scale:
            mant = value / scale
            return f"{mant:g}{suffix}" if mant >= 1 else f"{mant:g}"
    return f"{value:g}"


def _default_printstep(path: str, tstop: str, npts: int) -> str:
    """printstep from npts/tstop (a fixed 1u over a long tstop writes
    a multi-MB .TNO and can flood the MCP stdout)."""
    stop = _parse_eng(tstop)
    return _eng_str(stop / (npts - 1)) if stop and npts > 1 else "1u"


@mcp.tool()
def microcap_run_transient(
    path: str,
    printstep: str | None = None,
    tstop: str = "10m",
    npts: int = 101,
    temp: float = 27,
    print_expressions: list[str] | None = None,
    tstep: str | None = None,
    nof: str | None = None,
    compact: bool = False,
) -> dict:
    """Run transient analysis on a .ckt (sets .TRAN/.PRINT) or a .cir.

    For .ckt files the .TRAN/.PRINT directives are appended to a
    copy in the workdir before running.  For .cir files the stored
    [Limits] are used and print_expressions is ignored; waveform
    data for .cir runs is plot-only (.TNO has no waveform table),
    so read values from the returned plot image / operating point.
    ``tstep`` is the maximum time step (fixed-step-like sampling;
    requires .TRAN's 4th argument).  ``nof`` names the numeric
    output base (Micro-Cap adds .TNO/.ANO/.DNO) instead of the
    circuit stem, so repeated runs don't overwrite each other.
    """
    if printstep is None and Path(path).suffix.lower() == ".ckt":
        printstep = _default_printstep(path, tstop, npts)
    params: dict = {"printstep": printstep or "1u", "tstop": tstop,
                    "npts": npts, "temp": temp}
    if tstep is not None:
        params["tstep"] = tstep
    result = _run_spice_analysis(path, "transient", params,
                                 print_expressions, "TRAN", nof=nof)
    if compact and result.get("ok"):
        # Drop the full row dump (thousands of tokens for long runs);
        # the .TNO file path stays for microcap_peak_valley etc.
        for entry in result.get("outputs", {}).values():
            parsed = entry.get("parsed") or {}
            table = parsed.get("waveform_table")
            if table and "rows" in table:
                parsed["waveform_table"] = {
                    **{k: v for k, v in table.items() if k != "rows"},
                    "row_count": len(table["rows"]),
                    "rows_omitted": True,
                }
    return result


def _parse_freq(value) -> float | None:
    """Numeric frequency from a value like '50', '100k', '1Meg'."""
    m = re.match(r"^\s*([+-]?[\d.]+)\s*(k|Meg|M|m|u)?\s*$", str(value))
    if not m:
        return None
    mult = {"k": 1e3, "Meg": 1e6, "M": 1e6, "m": 1e-3, "u": 1e-6}.get(m.group(2), 1.0)
    return float(m.group(1)) * mult


def _ac_range(fmin: str, fmax: str, npts: int) -> tuple[str, str, int, float | None]:
    """Expand a single-frequency AC request to a ±1% sweep.

    Micro-Cap writes no waveform table for fmin == fmax, so a
    one-frequency run is widened and the caller picks the row at
    the requested frequency (microcap_go_to_x).  Returns
    (fmin, fmax, npts, requested_frequency_or_None).
    """
    lo, hi = _parse_freq(fmin), _parse_freq(fmax)
    if lo is None or hi is None or lo != hi or lo <= 0:
        return fmin, fmax, npts, None
    return str(lo * 0.99), str(lo * 1.01), max(npts, 3), lo


@mcp.tool()
def microcap_run_ac(
    path: str,
    sweep: str = "LIN",
    npts: int = 101,
    fmin: str = "1",
    fmax: str = "100k",
    temp: float = 27,
    print_expressions: list[str] | None = None,
    nof: str | None = None,
) -> dict:
    """Run AC analysis on a .ckt (sets .AC/.PRINT) or a .cir.

    A single frequency (fmin == fmax) is run as a ±1% sweep and the
    result carries ``requested_frequency``; read the row at that
    frequency with microcap_go_to_x.
    """
    fmin, fmax, npts, requested = _ac_range(fmin, fmax, npts)
    result = _run_spice_analysis(path, "ac", {"sweep": sweep, "npts": npts, "fmin": fmin,
                                              "fmax": fmax, "temp": temp},
                                 print_expressions, "AC", nof=nof)
    if requested is not None:
        result["requested_frequency"] = requested
        result["actual_range"] = [fmin, fmax]
    return result


@mcp.tool()
def microcap_run_dc(
    path: str,
    var: str = "V1",
    sweep: str = "LIN",
    start: str = "0",
    stop: str = "5",
    step: str = "0.1",
    temp: float = 27,
    print_expressions: list[str] | None = None,
    values: list | None = None,
    nof: str | None = None,
) -> dict:
    """Run DC analysis on a .ckt (sets .DC/.PRINT) or a .cir.

    For sweep="LIST", pass ``values`` (e.g. [20]); a LIN sweep with
    start == stop is rejected (zero points) — use LIST for one point.
    LIST *replaces* the source's value (the result carries a
    "warning" if it differs from the current value); for an
    operating-point run use microcap_run_operating_point.
    """
    params = {"sweep": sweep, "var": var, "start": start,
              "stop": stop, "step": step, "temp": temp}
    if values is not None:
        params["values"] = values
    return _run_spice_analysis(path, "dc", params, print_expressions, "DC", nof=nof)


def _cir_dc_source(text: str) -> str | None:
    """Sweep-variable name from a .cir [Limits] DC block (I1), if any."""
    for section in re.finditer(r"\[Limits\]\nAnalysis=DC\n(.*?)(?=\n\[|\Z)", text, re.S):
        m = re.search(r"^I1=(.+)$", section.group(1), re.M)
        if m and m.group(1).strip().upper() not in ("NONE", ""):
            return m.group(1).strip()
    return None


def _run_spice_analysis(path: str, kind: str, params: dict,
                        print_expressions: list[str] | None, print_key: str,
                        nof: str | None = None) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    if p.suffix.lower() == ".cir" and kind == "dc":
        # .cir runs use the stored [Limits]; var/start/stop are ignored.
        # Without a DC sweep variable Micro-Cap fails with the cryptic
        # "Error Source not found" — fail early with the fix instead.
        if _cir_dc_source(p.read_text(errors="ignore")) is None:
            return {"ok": False,
                    "error": ("this .cir has no DC [Limits] sweep variable (I1); "
                              "rebuild it with analysis_limits.dc.source (e.g. "
                              f"\"{params.get('var', 'V1')}\") or run the equivalent "
                              ".ckt with microcap_run_dc. The var/start/stop "
                              "arguments are ignored for .cir files.")}
    if p.suffix.lower() == ".ckt":
        text0 = p.read_text(errors="ignore")
        problems = validate_print_expressions(text0, print_expressions)
        if problems:
            return {"ok": False,
                    "error": "invalid print_expressions (one bad I(part) "
                             "would abort the whole batch): " + "; ".join(problems)}
        # Rewrite the file in the workdir with the requested analysis
        # directives (replace existing same-type directives).
        text = text0
        lines = [l for l in text.splitlines()
                 if not l.strip().upper().startswith((".TRAN", ".AC", ".DC", ".PRINT", ".PLOT"))]
        analysis = {"type": kind, **params}
        directives = analysis_to_directives(analysis)
        if print_expressions:
            directives.append(f".PRINT {print_key} {' '.join(print_expressions)}")
            # Plot all requested curves, not just the first: without
            # .PLOT the /IA image shows only the default curve.
            directives.append(f".PLOT {print_key} {' '.join(print_expressions)}")
        if ".END" in text.upper():
            idx = next(i for i, l in enumerate(lines) if l.strip().upper() == ".END")
            lines[idx:idx] = directives
        else:
            lines.extend(directives + [".END"])
        # Keep the rewritten copy next to the original file instead of
        # always dropping it in the workdir root.
        subdir = None
        try:
            rel = p.resolve().relative_to(workdir().resolve())
            if rel.parent != Path("."):
                subdir = str(rel.parent)
        except ValueError:
            pass
        dest = safe_output_path(f"{p.stem}_{kind}.ckt", subdir=subdir)
        dest.write_text("\r\n".join(lines) + "\r\n", encoding="ascii", newline="")
        inst = _install()
        result = runner.run_batch(inst, dest, [kind], nof=nof)
        if kind == "dc" and str(params.get("sweep", "")).upper() == "LIST" \
                and params.get("values") and result.get("ok"):
            current = source_dc_value(text, str(params.get("var", "V1")))
            if current is not None and float(params["values"][0]) != current:
                # A LIST sweep *replaces* the source value (unlike LIN,
                # which only sweeps from it): a run with values=[0] on a
                # 20 V source silently simulates a different circuit.
                result["warning"] = (
                    f"DC LIST replaced {params.get('var')} from its current "
                    f"value {current} with {params['values'][0]}; the "
                    "operating point is for the LIST value, not the "
                    "original source value. Use values=[<current value>] "
                    "for an operating-point run.")
        return result
    inst = _install()
    return runner.run_batch(inst, p, [kind], nof=nof)


@mcp.tool()
def microcap_run_operating_point(
    path: str,
    var: str | None = None,
    print_expressions: list[str] | None = None,
) -> dict:
    """Operating point of a .ckt at the source's current DC value.

    Micro-Cap batch has no /OP flag and ``.OP`` in a .ckt is rejected
    ("Illegal analysis type OP"), so this is a DC LIST sweep with the
    single value the source already has — the result is the same
    operating point, via a supported path.  ``var`` defaults to the
    first voltage source in the file.  For .cir files use a .ckt
    equivalent (stored [Limits] DC needs a sweep variable).
    """
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    if p.suffix.lower() != ".ckt":
        return {"ok": False,
                "error": "operating point via microcap_run_operating_point "
                         "needs a .ckt file; for .cir, build a .ckt "
                         "equivalent or set analysis_limits.dc.source"}
    text = p.read_text(errors="ignore")
    if not var:
        for line in text.splitlines():
            tokens = line.strip().split()
            if len(tokens) >= 2 and tokens[0][0].upper() == "V" \
                    and tokens[0].upper() not in ("VALUE",):
                var = tokens[0]
                break
    if not var:
        return {"ok": False, "error": "no voltage source found in .ckt"}
    current = source_dc_value(text, var)
    if current is None:
        # Distinguish a non-DC source (SIN/PULSE/...) from a missing
        # one: the fix is to pass var=<supply source>, not to edit it.
        line = next((l for l in text.splitlines()
                     if l.strip().split()[:1] == [var]), "")
        kind = line.split()[3] if len(line.split()) > 3 else "?"
        return {"ok": False,
                "error": (f"source {var} has no DC value to hold constant "
                          f"(line: {line.strip() or 'not found'}); "
                          f"pass var=<DC supply source> - SIN/PULSE sources "
                          f"have no DC value")}
    # A plain DC LIST run writes no operating-point block for
    # transistor circuits (empty .DNO); the ".OP" directive makes
    # Micro-Cap emit "DC Operating Point Voltages" + device tables
    # (verified: BASE 0.521 / COL 6.905 for the lab-1 CE stage).
    # No .PRINT either: a single-point LIST writes an empty
    # waveform table, so print_expressions would throw away the
    # values this tool exists to return.
    op_text = text
    if not any(l.strip().upper() == ".OP" for l in op_text.splitlines()):
        op_text = op_text.replace(".END", ".OP\n.END", 1) \
            if ".END" in op_text.upper() else op_text + "\n.OP\n.END\n"
    op_path = p.with_name(f"{p.stem}_op.ckt")
    op_path.write_text(op_text, encoding="ascii", newline="")
    result = _run_spice_analysis(
        str(op_path), "dc",
        {"sweep": "LIST", "var": var, "values": [current], "temp": 27},
        None, "DC")
    if print_expressions:
        result["warning"] = ("print_expressions ignored: this tool runs "
                             "with .OP and no .PRINT so the operating-point "
                             "block is emitted; use microcap_run_dc with "
                             "sweep=LIST for printed expressions")
    return result


@mcp.tool()
def microcap_run_hd(path: str, timeout: int = 120) -> dict:
    """Run harmonic-distortion analysis (requires a sine source)."""
    return microcap_run_analysis(path, ["hd"], timeout=timeout)


@mcp.tool()
def microcap_run_id(path: str, timeout: int = 120) -> dict:
    """Run intermodulation-distortion analysis (requires two sine sources)."""
    return microcap_run_analysis(path, ["id"], timeout=timeout)


@mcp.tool()
def microcap_run_stability(path: str, timeout: int = 120) -> dict:
    """Run stability analysis (requires a Loop Gain Probe component)."""
    return microcap_run_analysis(path, ["stability"], timeout=timeout)


@mcp.tool()
def microcap_run_worst_case(path: str, output_expression: str,
                             rss_low: dict | None = None, timeout: int = 120) -> dict:
    """Run worst-case analysis for an expression.

    rss_low: {"value": ..., "error_tol": ...} for the RSS_LOW bound.
    Full WC runs use the BEGIN_COMMAND syntax with /RSS_LOW,
    /RSS_HIGH, /MCA_LOW, /MCA_HIGH, /EVA_LOW, /EVA_HIGH.
    """
    inst = _install()
    return runner.run_batch(inst, Path(path), ["wc"], wc_output=output_expression, timeout=timeout)


@mcp.tool()
def microcap_parse_numeric(path: str) -> dict:
    """Parse an existing .TNO/.ANO/.DNO/.DDNO/.DANO numeric output file.

    "has_waveform_table" is False for .cir batch runs (operating
    point only); waveform values then come from the plot image.
    """
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"file not found: {path}"}
    return {"ok": True, "path": str(p),
            **numeric.parse_numeric_output(p.read_text(errors="ignore"))}


def _load_waveform_table(path: str) -> tuple[dict | None, str | None]:
    """Load a numeric file and return its waveform table (or an error)."""
    p = Path(path)
    if not p.is_file():
        return None, f"file not found: {path}"
    table = numeric.parse_waveform_table(p.read_text(errors="ignore"))
    if table is None:
        return None, (
            f"no 'Interpolated Waveform Values' table in {path} "
            "(.cir batch runs only write the operating point). "
            "Run a .ckt with .PRINT (microcap_run_transient / "
            "microcap_run_transient_peak_valley) instead.")
    return table, None


# ------------------------------------------------------------- cursors
# Batch equivalents of the Scope cursor buttons (Peak, Valley, High,
# Low, Go to X, Go to Y, Delta/Slope) computed from the .PRINT table.
# See microcap_mcp.cursors for the semantics.

@mcp.tool()
def microcap_peak_valley(path: str, columns: list[str] | None = None,
                         x_min: float | None = None, x_max: float | None = None,
                         include_local: bool = True, prominence: float = 0.0) -> dict:
    """Peak/Valley (High/Low) for waveform columns of a .TNO/.ANO/.DNO file.

    Per column: global high/low with the x where they occur, peak to
    peak, mean, RMS, amplitude and limiting half-wave, plus every
    local peak/valley when include_local is set.  ``prominence``
    (y units) drops rounding-level local extrema.  This is the
    batch equivalent of the GUI Peak/Valley/High/Low buttons.
    """
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    try:
        result = {"ok": True, "path": str(path),
                  **cursors.summarize(table, columns, x_min, x_max, include_local, prominence)}
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}
    if table.get("units") and "Hz" in str(table["units"][0]):
        result["warning"] = ("x-axis is frequency, not time: high/low "
                             "over a frequency sweep are not amplitude "
                             "values; use the row at the frequency of "
                             "interest (microcap_go_to_x)")
    return result


@mcp.tool()
def microcap_go_to_x(path: str, column: str, x: float, log_x: bool = False) -> dict:
    """Go to X: interpolated y of ``column`` at independent value ``x``.

    Use log_x=True for frequency sweeps (interpolation in log(f)).
    """
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    try:
        return {"ok": True, "path": str(path), **cursors.go_to_x(table, column, x, log_x)}
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def microcap_go_to_y(path: str, column: str, target: float,
                     direction: str = "first", occurrence: int = 1,
                     log_x: bool = False,
                     x_min: float | None = None, x_max: float | None = None) -> dict:
    """Go to Y: first x where ``column`` crosses ``target``.

    direction: "first" (any crossing), "rise", "fall", "last".
    occurrence: n-th matching crossing from the left (ignored for
    "last").  log_x=True interpolates in log(x), e.g. for AC sweeps.
    """
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    try:
        hit = cursors.go_to_y(table, column, target, direction, occurrence,
                              log_x, x_min, x_max)
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}
    if hit is None:
        return {"ok": False, "error": f"no crossing of {target} for {column}"}
    return {"ok": True, "path": str(path), **hit}


@mcp.tool()
def microcap_phase_shift(path: str, reference_column: str, column: str,
                         period: float | None = None, frequency: float | None = None,
                         target: float = 0.0, direction: str = "rise",
                         occurrence: int = 1,
                         x_min: float | None = None, x_max: float | None = None) -> dict:
    """Phase shift of ``column`` relative to ``reference_column``.

    Finds the same crossing (default: rising zero) in both columns
    with Go to Y and wraps the difference into (-period/2, period/2],
    so a lag of one period reads as a small negative shift.  Give
    ``period`` in the table's x units or ``frequency``.
    """
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    try:
        hit = cursors.phase_shift(table, reference_column, column, period,
                                  frequency, target, direction, occurrence,
                                  x_min, x_max)
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}
    if hit is None:
        return {"ok": False,
                "error": f"no {direction} crossing of {target} for "
                         f"{reference_column} or {column}"}
    return {"ok": True, "path": str(path), **hit}


@mcp.tool()
def microcap_cursor_delta(path: str, column: str, x1: float, x2: float,
                          log_x: bool = False) -> dict:
    """Left/Right cursor pair: Delta (dx, dy) and Slope between x1 and x2."""
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    try:
        return {"ok": True, "path": str(path),
                **cursors.cursor_delta(table, column, x1, x2, log_x)}
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def microcap_ac_cutoffs(path: str, gain_column: str, input_column: str | None = None,
                        phase_column: str | None = None,
                        query_frequency: float | None = None) -> dict:
    """Cutoff frequencies from an .ANO file, as read with Go to Y in the GUI.

    Returns kmax, f_at_kmax, f_low, f_high, f0 (geometric mean),
    bandwidth and the kmax/sqrt(2) level.  Gain is ``gain_column``
    alone, or gain_column/input_column per row when input_column is
    given.  With query_frequency, also returns gain and phase there
    (Go to X, log interpolation).
    """
    table, err = _load_waveform_table(path)
    if err:
        return {"ok": False, "error": err}
    try:
        return {"ok": True, "path": str(path),
                **cursors.ac_cutoffs(table, gain_column, input_column,
                                     phase_column, query_frequency)}
    except (ValueError, IndexError) as exc:
        return {"ok": False, "error": str(exc)}


def _peak_valley_from_run(run: dict, kind: str, columns=None,
                          x_min=None, x_max=None, include_local: bool = True,
                          prominence: float = 0.0) -> dict:
    """Attach a Peak/Valley summary to a run_batch result."""
    out_file = (run.get("outputs", {}).get(kind) or {}).get("file")
    if not out_file:
        run["peak_valley"] = None
        run["peak_valley_error"] = f"no {kind} numeric output produced"
        return run
    table, err = _load_waveform_table(out_file)
    if err:
        run["peak_valley"] = None
        run["peak_valley_error"] = err
        return run
    try:
        run["peak_valley"] = cursors.summarize(table, columns, x_min, x_max,
                                               include_local, prominence)
    except (ValueError, IndexError) as exc:
        run["peak_valley"] = None
        run["peak_valley_error"] = str(exc)
    return run


@mcp.tool()
def microcap_run_transient_peak_valley(
    path: str,
    printstep: str | None = None,
    tstop: str = "10m",
    npts: int = 101,
    temp: float = 27,
    print_expressions: list[str] | None = None,
    columns: list[str] | None = None,
    x_min: float | None = None,
    x_max: float | None = None,
    tstep: str | None = None,
    nof: str | None = None,
    include_local: bool = True,
    prominence: float = 0.0,
) -> dict:
    """Run transient analysis and report Peak/Valley in one call.

    For .ckt files the .TRAN/.PRINT directives are rewritten (as in
    microcap_run_transient) and the returned dict gains a
    "peak_valley" summary computed from the .TNO table.  For .cir
    files only the operating point is available, so "peak_valley"
    is None — use the equivalent .ckt for cursor measurements.
    ``tstep`` is the maximum time step, ``nof`` the numeric output
    base name, ``prominence`` filters rounding-level local extrema.
    """
    if printstep is None and Path(path).suffix.lower() == ".ckt":
        printstep = _default_printstep(path, tstop, npts)
    params: dict = {"printstep": printstep or "1u", "tstop": tstop,
                    "npts": npts, "temp": temp}
    if tstep is not None:
        params["tstep"] = tstep
    run = _run_spice_analysis(path, "transient", params,
                              print_expressions, "TRAN", nof=nof)
    if not run.get("ok"):
        return run
    return _peak_valley_from_run(run, "transient", columns, x_min, x_max,
                                 include_local, prominence)


@mcp.tool()
def microcap_run_ac_cutoffs(
    path: str,
    sweep: str = "LIN",
    npts: int = 101,
    fmin: str = "1",
    fmax: str = "100k",
    temp: float = 27,
    print_expressions: list[str] | None = None,
    gain_column: str = "V(OUT)",
    input_column: str | None = None,
    phase_column: str | None = None,
    query_frequency: float | None = None,
) -> dict:
    """Run AC analysis and report kmax / f_low / f_high / f0 / phase.

    For .ckt files the .AC/.PRINT directives are rewritten (as in
    microcap_run_ac); the returned dict gains an "ac_cutoffs"
    summary computed from the .ANO table.
    """
    run = _run_spice_analysis(path, "ac",
                              {"sweep": sweep, "npts": npts, "fmin": fmin,
                               "fmax": fmax, "temp": temp},
                              print_expressions, "AC")
    if not run.get("ok"):
        return run
    out_file = (run.get("outputs", {}).get("ac") or {}).get("file")
    if not out_file:
        run["ac_cutoffs"] = None
        run["ac_cutoffs_error"] = "no ac numeric output produced"
        return run
    table, err = _load_waveform_table(out_file)
    if err:
        run["ac_cutoffs"] = None
        run["ac_cutoffs_error"] = err
        return run
    try:
        run["ac_cutoffs"] = cursors.ac_cutoffs(
            table, gain_column, input_column, phase_column, query_frequency)
    except (ValueError, IndexError) as exc:
        run["ac_cutoffs"] = None
        run["ac_cutoffs_error"] = str(exc)
    return run


@mcp.tool()
def microcap_batch_script(path: str, analyses: list[str],
                          defs: list[dict] | None = None, nof: str | None = None) -> dict:
    """Generate (but do not run) a batch file for the given analyses."""
    return {"batch_lines": runner.build_batch_lines(Path(path).name, analyses, defs, nof)}


@mcp.tool()
def microcap_workdir() -> dict:
    """Return the default workdir for generated circuits and output."""
    return {"workdir": str(ensure_workdir())}


def main() -> None:  # pragma: no cover - entry point
    mcp.run()


if __name__ == "__main__":  # pragma: no cover
    main()
