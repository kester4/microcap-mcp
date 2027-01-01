"""Analysis helpers extracted from server.py.

Thin, non-tool helpers used by the MCP tools: wire/component
normalisation, print-expression mapping, AC/printstep defaults and
running a SPICE analysis (.ckt rewrite + batch, or .cir as stored).
"""

from __future__ import annotations

import re
from pathlib import Path

from . import runner
from .spice import (Component, analysis_to_directives, source_dc_value,
                    validate_print_expressions)
from ..core.config import detect_install, safe_output_path, workdir
from ..core.units import format_eng, parse_eng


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


def _default_printstep(path: str, tstop: str, npts: int) -> str:
    """printstep from npts/tstop (a fixed 1u over a long tstop writes
    a multi-MB .TNO and can flood the MCP stdout)."""
    stop = parse_eng(tstop)
    return format_eng(stop / (npts - 1)) if stop and npts > 1 else "1u"


def _ac_range(fmin: str, fmax: str, npts: int) -> tuple[str, str, int, float | None]:
    """Expand a single-frequency AC request to a ±1% sweep.

    Micro-Cap writes no waveform table for fmin == fmax, so a
    one-frequency run is widened and the caller picks the row at
    the requested frequency (microcap_go_to_x).  Returns
    (fmin, fmax, npts, requested_frequency_or_None).
    """
    lo, hi = parse_eng(fmin), parse_eng(fmax)
    if lo is None or hi is None or lo != hi or lo <= 0:
        return fmin, fmax, npts, None
    return str(lo * 0.99), str(lo * 1.01), max(npts, 3), lo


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
        lines = [line for line in text.splitlines()
                 if not line.strip().upper().startswith((".TRAN", ".AC", ".DC", ".PRINT", ".PLOT"))]
        analysis = {"type": kind, **params}
        directives = analysis_to_directives(analysis)
        if print_expressions:
            directives.append(f".PRINT {print_key} {' '.join(print_expressions)}")
            # Plot all requested curves, not just the first: without
            # .PLOT the /IA image shows only the default curve.
            directives.append(f".PLOT {print_key} {' '.join(print_expressions)}")
        if ".END" in text.upper():
            idx = next(i for i, line in enumerate(lines) if line.strip().upper() == ".END")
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

