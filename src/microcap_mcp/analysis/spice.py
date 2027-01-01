"""SPICE (.ckt) circuit model -> Micro-Cap SPICE text.

Micro-Cap accepts plain SPICE text files (.ckt, any extension except
.cir).  Analysis directives follow the Micro-Cap dialect documented in
the Reference Manual, Chapter 30 (note in particular that .TRAN takes
``<printstep> <run stop time> [<print start time> [<max time step>]]``,
unlike some SPICE flavours).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

LETTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
# Device first letters that Micro-Cap recognises as SPICE devices.
DEVICE_LETTERS = set("RCLVDIMJQXSW")


@dataclass
class Component:
    kind: str  # resistor, capacitor, inductor, voltage_source, ...
    part: str
    nodes: list[str] = field(default_factory=list)
    value: str | None = None
    model: str | None = None
    source_type: str | None = None  # DC, AC, SIN, PULSE, PWL, EXP, ...
    params: dict = field(default_factory=dict)
    raw: str | None = None  # for kind == "raw"

    def to_spice_line(self) -> str:
        if self.kind == "raw" and self.raw:
            return self.raw
        if self.kind == "resistor":
            return _two_terminal(self.part, "R", self.nodes, self.value)
        if self.kind == "capacitor":
            return _two_terminal(self.part, "C", self.nodes, self.value,
                                 ic=_initial_condition(self.params))
        if self.kind == "inductor":
            return _two_terminal(self.part, "L", self.nodes, self.value,
                                 ic=_initial_condition(self.params))
        if self.kind == "diode":
            _require(self.nodes, 2, self.part)
            extra = _params_suffix(self.params)
            return f"{self.part} {' '.join(self.nodes)} {self.model or ''}{extra}".rstrip()
        if self.kind == "bjt":
            _require(self.nodes, 3, self.part)
            return f"{self.part} {' '.join(self.nodes)} {self.model or ''}".rstrip()
        if self.kind == "mosfet":
            _require(self.nodes, 4, self.part)
            return f"{self.part} {' '.join(self.nodes)} {self.model or ''}".rstrip()
        if self.kind == "jfet":
            _require(self.nodes, 3, self.part)
            return f"{self.part} {' '.join(self.nodes)} {self.model or ''}".rstrip()
        if self.kind == "voltage_source":
            return _source_line(self.part, "V", self.nodes, self.source_type, self.params, self.value)
        if self.kind == "current_source":
            return _source_line(self.part, "I", self.nodes, self.source_type, self.params, self.value)
        if self.kind == "subckt":
            return f"{self.part} {' '.join(self.nodes)} {self.model or ''}".rstrip()
        if self.kind == "tline":
            _require(self.nodes, 4, self.part)
            return f"{self.part} {' '.join(self.nodes)} {self.value or ''}".rstrip()
        raise ValueError(f"unknown component kind: {self.kind}")


def _require(nodes: list[str], n: int, part: str) -> None:
    if len(nodes) != n:
        raise ValueError(f"{part}: expected {n} nodes, got {len(nodes)}")


def _initial_condition(params: dict) -> str | None:
    """IC value from params (aliases ic/initial/ic_value), if given."""
    for key in ("ic", "initial", "ic_value"):
        if key in params and params[key] is not None:
            return str(params[key])
    return None


def _two_terminal(part: str, letter: str, nodes: list[str], value: str | None,
                  ic: str | None = None) -> str:
    _require(nodes, 2, part)
    line = f"{part} {' '.join(nodes)} {value or ''}".rstrip()
    if ic is not None and "IC=" not in line.upper():
        line += f" IC={ic}"
    return line


def _params_suffix(params: dict) -> str:
    if not params:
        return ""
    return " " + " ".join(f"{k}={v}" for k, v in params.items())


# Source params accepted per source type (after alias normalisation).
# Unknown keys raise instead of silently falling back to defaults:
# a typo like amplitude=66 must not quietly become SIN(0 1 1000).
_SOURCE_PARAM_ALIASES = {
    "amplitude": "va", "a": "va", "frequency": "freq", "f": "freq",
    "offset": "voff", "damping": "damp",
}
_SOURCE_PARAMS = {
    "DC": {"dc", "value", "ac"},
    "AC": {"ac", "value"},
    # Only DC/AC sources take a trailing "AC ..." component: batch
    # rejects "SIN(...) AC ..." with "Extra text 'AC' found."  For AC
    # analysis use source_type DC with params {"dc": 0, "ac": ...}.
    "SIN": {"voff", "va", "value", "freq", "delay", "phase", "damp"},
    "PULSE": {"v1", "v2", "td", "tr", "tf", "pw", "per"},
    "PWL": {"points", "pwl"},
    "EXP": {"v1", "v2", "td1", "tc1", "td2", "tc2"},
    "SFFM": {"voff", "va", "fc", "mdi", "fm"},
}


def _normalise_source_params(st: str, params: dict) -> dict:
    if not isinstance(params, dict):
        raise ValueError(f"source params must be a dict, got {type(params).__name__}")
    norm = {_SOURCE_PARAM_ALIASES.get(k, k): v for k, v in params.items()}
    unknown = sorted(set(norm) - _SOURCE_PARAMS.get(st, set()))
    if unknown:
        raise ValueError(
            f"{st} source: unknown params {unknown}; accepted: "
            f"{sorted(_SOURCE_PARAMS.get(st, set()))} "
            "(aliases: amplitude/A -> va, frequency/F -> freq, "
            "offset -> voff, damping -> damp)")
    return norm


def _source_line(part: str, letter: str, nodes: list[str], stype: str | None, params: dict, value: str | None) -> str:
    _require(nodes, 2, part)
    st = (stype or "DC").upper()
    params = _normalise_source_params(st, params or {})
    if st == "DC":
        dc = params.get("dc", params.get("value", value or "0"))
        ac = params.get("ac")
        return f"{part} {' '.join(nodes)} DC {dc}" + (f" AC {ac}" if ac is not None else "")
    if st == "AC":
        return f"{part} {' '.join(nodes)} AC {params.get('ac', params.get('value', value or '1'))}"
    if st == "SIN":
        # Micro-Cap order is SIN(voff va freq delay phase damp) —
        # the 4th argument is a delay in seconds, not the phase
        # (verified: phase in the 4th slot zeroes the source).
        # Phase is not honoured by transient batch runs (all phases
        # give the same plain sine); use AC sources for phase work.
        extra = ""
        if any(k in params for k in ("delay", "phase", "damp")):
            extra = (f" {params.get('delay', 0)} {params.get('phase', 0)} "
                     f"{params.get('damp', 0)}")
        return (
            f"{part} {' '.join(nodes)} SIN({params.get('voff', 0)} "
            f"{params.get('va', params.get('value', 1))} {params.get('freq', 1000)}"
            f"{extra})"
        )
    if st == "PULSE":
        return (
            f"{part} {' '.join(nodes)} PULSE({params.get('v1', 0)} {params.get('v2', 1)} "
            f"{params.get('td', 0)} {params.get('tr', 0)} {params.get('tf', 0)} "
            f"{params.get('pw', 1)} {params.get('per', 2)})"
        )
    if st == "PWL":
        pts = params.get("points") or params.get("pwl")
        if not pts:
            raise ValueError(f"{part}: PWL source needs params.points")
        flat = " ".join(str(x) for pair in pts for x in pair)
        return f"{part} {' '.join(nodes)} PWL({flat})"
    if st == "EXP":
        return (
            f"{part} {' '.join(nodes)} EXP({params.get('v1', 0)} {params.get('v2', 1)} "
            f"{params.get('td1', 0)} {params.get('tc1', 1)} {params.get('td2', 1)} {params.get('tc2', 1)})"
        )
    if st == "SFFM":
        return (
            f"{part} {' '.join(nodes)} SFFM({params.get('voff', 0)} {params.get('va', 1)} "
            f"{params.get('fc', 1000)} {params.get('mdi', 1)} {params.get('fm', 100)})"
        )
    raise ValueError(f"{part}: unsupported source type {stype}")


def _norm_freq(value) -> str:
    """Micro-Cap rejects a bare ``M`` frequency suffix; use ``Meg``."""
    s = str(value)
    m = re.match(r"^([+-]?[\d.]+)[Mm]$", s)
    return f"{m.group(1)}Meg" if m else s


def _parse_eng(value) -> float | None:
    """Numeric value of an engineering string like '1', '100k', '20Meg'."""
    m = re.match(r"^\s*([+-]?[\d.]+)\s*(k|Meg|M|m|u|n|p)?\s*$", str(value))
    if not m:
        return None
    mult = {"k": 1e3, "Meg": 1e6, "M": 1e6, "m": 1e-3, "u": 1e-6,
            "n": 1e-9, "p": 1e-12}.get(m.group(2), 1.0)
    return float(m.group(1)) * mult


def _fmt_num(x) -> str:
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def analysis_to_directives(analysis: dict) -> list[str]:
    """Convert one analysis spec into .TRAN/.AC/.DC/... directive lines."""
    kind = (analysis.get("type") or "").lower()
    out: list[str] = []
    if kind == "transient":
        printstep = analysis.get("printstep", "1u")
        tstop = analysis.get("tstop", "10m")
        line = f".TRAN {printstep} {tstop}"
        if "tstart" in analysis or "tstep" in analysis:
            # .TRAN syntax is <printstep> <tstop> [<tstart> [<tstep>]]:
            # tstep only takes effect after an explicit tstart.
            line += f" {_fmt_num(analysis.get('tstart', 0))}"
            if "tstep" in analysis:
                line += f" {_fmt_num(analysis['tstep'])}"
        if analysis.get("uic"):
            line += " UIC"
        out.append(line)
    elif kind == "ac":
        sweep = (analysis.get("sweep") or "LIN").upper()
        npts = analysis.get("npts", 101)
        if sweep == "LOG":  # Micro-Cap only accepts DEC/OCT/LIN; DEC
            # counts points per decade, so convert a total-point
            # request to per-decade (1..20Meg, 1001 pts -> 138/decade).
            sweep = "DEC"
            lo, hi = _parse_eng(analysis.get("fmin", 1)), _parse_eng(analysis.get("fmax", "100k"))
            if lo and hi and hi > lo:
                npts = max(2, math.ceil(npts / math.log10(hi / lo)))
        out.append(f".AC {sweep} {npts} "
                   f"{_norm_freq(analysis.get('fmin', 1))} {_norm_freq(analysis.get('fmax', '100k'))}")
    elif kind == "dc":
        sweep = (analysis.get("sweep") or "LIN").upper()
        var = analysis.get("var", "V1")
        if sweep == "LIST":
            if not analysis.get("values"):
                raise ValueError("dc LIST sweep needs a non-empty 'values' list")
            vals = " ".join(_fmt_num(v) for v in analysis["values"])
            out.append(f".DC {var} LIST {vals}")
        elif sweep in ("DEC", "OCT"):
            out.append(f".DC {sweep} {var} {analysis.get('start', 0)} {analysis.get('stop', 1)} {analysis.get('points', 10)}")
        else:
            if str(analysis.get("start", 0)) == str(analysis.get("stop", 1)):
                raise ValueError("dc LIN sweep with start == stop produces zero "
                                 "points; use sweep LIST for a single point")
            out.append(f".DC {var} {analysis.get('start', 0)} {analysis.get('stop', 1)} {analysis.get('step', 0.1)}")
        if analysis.get("var2"):
            # second sweep appended as a second .DC line is not valid SPICE;
            # Micro-Cap accepts two sweeps on one .DC line only via the GUI.
            raise ValueError("dc var2 is only supported through the GUI limits dialog; use a single sweep")
    elif kind == "op":
        out.append(".OP")
    elif kind == "tf":
        out.append(f".TF {analysis.get('output', 'OUT')} {analysis.get('input', 'V1')}")
    elif kind == "noise":
        out.append(f".NOISE V({analysis.get('output', 'OUT')}) {analysis.get('source', 'V1')}")
    elif kind == "sens":
        exprs = " ".join(analysis.get("expressions", ["V(OUT)"]))
        out.append(f".SENS {exprs}")
    elif kind == "step":
        name = analysis.get("name", "R1")
        if analysis.get("sweep", "LIN").upper() == "LIST":
            out.append(f".STEP {name} LIST {' '.join(_fmt_num(v) for v in analysis.get('values', []))}")
        else:
            out.append(f".STEP LIN {name} {analysis.get('start', 0)} {analysis.get('stop', 1)} {analysis.get('step', 0.1)}")
    else:
        raise ValueError(f"unsupported analysis type: {kind}")
    if "temp" in analysis:
        out.append(f".TEMP {analysis['temp']}")
    return out


def build_spice_text(
    title: str,
    components: list[Component],
    analyses: list[dict] | None = None,
    models: list[str] | None = None,
    params: list[dict] | None = None,
    defines: list[dict] | None = None,
    includes: list[str] | None = None,
    options: list[str] | None = None,
    plot_expressions: list[str] | None = None,
    print_expressions: dict[str, list[str]] | None = None,
    measures: list[str] | None = None,
) -> str:
    """Assemble a .ckt text.

    ``print_expressions`` maps an analysis type (TRAN/AC/DC) to the
    expressions that should appear in the numeric output table
    (.PRINT).  Without .PRINT the .TNO/.ANO/.DNO files contain only
    operating-point data, no sweep table.
    """
    lines = [f"* {title}"]
    for inc in includes or []:
        lines.append(f".INCLUDE {inc}")
    for d in defines or []:
        lines.append(f".DEFINE {d['name']} {d['value']}")
    for p in params or []:
        lines.append(f".PARAM {p['name']}={p['value']}")
    for comp in components:
        lines.append(comp.to_spice_line())
    for model in models or []:
        lines.append(model if model.startswith(".") else f".MODEL {model}")
    for opt in options or []:
        lines.append(f".OPTIONS {opt}")
    for analysis in analyses or []:
        lines.extend(analysis_to_directives(analysis))
    for key, exprs in (print_expressions or {}).items():
        lines.append(f".PRINT {key.upper()} {' '.join(exprs)}")
        # Plot every printed curve, not just the first: without
        # .PLOT the batch image shows only the default curve.
        lines.append(f".PLOT {key.upper()} {' '.join(exprs)}")
    for m in measures or []:
        # Verbatim .MEASURE lines, e.g. ".MEASURE TRAN PK MAX V(OUT)".
        # Results are shown in the GUI only: batch .TNO/.ANO do not
        # contain them (verified), use microcap_peak_valley instead.
        lines.append(m if m.strip().upper().startswith(".MEASURE") else f".MEASURE {m}")
    if plot_expressions:
        # .PLOT needs an analysis type; default to TRAN
        lines.append(f".PLOT TRAN {' '.join(plot_expressions)}")
    lines.append(".END")
    return "\r\n".join(lines) + "\r\n"


def _spice_parts(text: str) -> set[str]:
    parts: set[str] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("*", ".")):
            continue
        token = line.split()[0]
        if token and token[0].upper() in DEVICE_LETTERS:
            parts.add(token)
    return parts


def validate_print_expressions(text: str, expressions: list[str] | None) -> list[str]:
    """Check I(<part>) references in .PRINT expressions against the circuit.

    Micro-Cap aborts the whole batch with "Can't find label 'X' in
    I(...)" if one expression names a part that is not in the file
    (e.g. a shared expression list reused for a different circuit).
    ``v(...)``/``ph(...)`` accept node names as well as parts, so only
    I() is validated. Returns a list of problems (empty = OK).
    """
    if not expressions:
        return []
    parts = _spice_parts(text)
    problems: list[str] = []
    for expr in expressions:
        for m in re.finditer(r"\bI\(\s*([A-Za-z][A-Za-z0-9_]*)\s*(,)?", expr):
            name = m.group(1)
            if name not in parts:
                problems.append(
                    f"{expr!r}: I({name}) names a part that is not in "
                    f"the circuit (parts: {', '.join(sorted(parts))})")
            elif name[0].upper() in "QJ" and not m.group(2):
                # Bare I(Q1) is illegal in Micro-Cap; a terminal is
                # required, e.g. I(Q1,C) / I(Q1,B) / I(Q1,E).
                problems.append(
                    f"{expr!r}: I({name}) needs a terminal, e.g. "
                    f"I({name},C) (bare I(<transistor>) is illegal)")
    return problems


def source_dc_value(text: str, var: str) -> float | None:
    """Current DC value of source *var* in a .ckt, or None if unknown."""
    for line in text.splitlines():
        tokens = line.strip().split()
        if len(tokens) >= 5 and tokens[0].upper() == var.upper() \
                and tokens[3].upper() == "DC":
            try:
                return float(tokens[4])
            except ValueError:
                return None
    return None


def parse_spice_text(text: str) -> dict:
    """Best-effort parse of a .ckt file into components/directives."""
    components: list[dict] = []
    directives: list[str] = []
    models: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("."):
            if line.upper().startswith(".MODEL"):
                models.append(line)
            else:
                directives.append(line)
            continue
        parts = line.split()
        if parts and parts[0] and parts[0][0].upper() in DEVICE_LETTERS:
            if parts[0][0].upper() in "VI" and len(parts) >= 3:
                # Sources: first two tokens are nodes, the rest is the
                # value/model (SIN(...), DC 15, AC 1 0, ...) - never nodes.
                components.append({"line": line, "part": parts[0],
                                   "nodes": parts[1:3],
                                   "value": " ".join(parts[3:])})
            else:
                components.append({"line": line, "part": parts[0],
                                   "nodes": parts[1:-1] if len(parts) > 2 else parts[1:]})
    return {"components": components, "directives": directives, "models": models}
