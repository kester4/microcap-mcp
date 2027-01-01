"""Parse Micro-Cap numeric output (.TNO/.ANO/.DNO) and batch logs (.DOC)."""

from __future__ import annotations

import re


def _num(token: str):
    try:
        return float(token)
    except ValueError:
        return token


def parse_waveform_table(text: str) -> dict | None:
    """Extract the 'Interpolated Waveform Values' table, if present."""
    marker = "Interpolated Waveform Values"
    if marker not in text:
        return None
    tail = text.split(marker, 1)[1]
    lines = tail.splitlines()
    # header: first line after the marker that is not empty / underline
    idx = 0
    while idx < len(lines) and (not lines[idx].strip() or set(lines[idx].strip()) <= {"=", "-"}):
        idx += 1
    if idx >= len(lines):
        return None
    header = lines[idx].split()
    if idx + 1 < len(lines) and "(" in lines[idx + 1]:
        units = lines[idx + 1].split()
    else:
        units = []
    rows: list[list] = []
    for line in lines[idx + 2:]:
        line = line.strip()
        if not line or not re.match(r"^-?[\d.]", line):
            if rows:
                break
            continue
        parts = line.split()
        if len(parts) >= len(header):
            rows.append([_num(p) for p in parts[: len(header)]])
    if not rows:
        return None
    return {
        "columns": header,
        "units": units,
        "rows": rows,
        "count": len(rows),
    }


def _eng_float(token: str) -> float:
    """Parse a Micro-Cap engineering value like '299.991u' or '2.888K'."""
    m = re.fullmatch(r"([-+]?[\d.]+(?:[Ee][-+]?\d+)?)(MEG|G|K|k|M|m|u|n|p|f)?", token)
    if not m:
        raise ValueError(token)
    scale = {"MEG": 1e6, "G": 1e9, "K": 1e3, "k": 1e3, "M": 1e6, "m": 1e-3,
             "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}.get(m.group(2) or "", 1.0)
    return float(m.group(1)) * scale


def parse_operating_point_voltages(text: str) -> dict:
    """Parse the 'DC Operating Point Voltages' block: {node: voltage}."""
    out: dict[str, float] = {}
    marker = "DC Operating Point Voltages"
    if marker not in text:
        return out
    tail = text.split(marker, 1)[1]
    for line in tail.splitlines():
        if line.strip() == "":
            if out:
                break
            continue
        # pairs: NAME value NAME value ...
        tokens = line.split()
        i = 0
        while i + 1 < len(tokens):
            try:
                out[tokens[i]] = _eng_float(tokens[i + 1])
            except ValueError:
                break
            i += 2
        if i == 0 and out:
            break
    return out


def parse_limits(text: str) -> dict:
    """Parse the 'Limits' header block into key/value pairs."""
    if "Limits" not in text:
        return {}
    tail = text.split("Limits", 1)[1]
    out: dict[str, str] = {}
    for line in tail.splitlines()[1:]:
        if line.strip() == "" and out:
            break
        if line.strip().startswith("=") or set(line.strip()) <= {"*"}:
            continue
        parts = line.rsplit(None, 1)
        if len(parts) == 2 and parts[1].strip():
            out[parts[0].strip()] = parts[1].strip()
    return out


def parse_digital_states(text: str) -> dict:
    """Parse 'DC Operating Point Digital States': {node: 0/1/None}.

    Micro-Cap reports floating/unresolved digital nodes as ``X``;
    record those as None instead of dropping the rest of the line.
    """
    out: dict[str, int | None] = {}
    marker = "DC Operating Point Digital States"
    if marker not in text:
        return out
    tail = text.split(marker, 1)[1]
    for line in tail.splitlines():
        if line.strip() == "":
            if out:
                break
            continue
        tokens = line.split()
        if tokens and tokens[0] == "Node":
            continue  # header row
        i = 0
        while i + 1 < len(tokens):
            try:
                out[tokens[i]] = int(tokens[i + 1])
            except ValueError:
                out[tokens[i]] = None
            i += 2
    return out


def parse_header(text: str) -> dict:
    """Parse the banner line, e.g. 'Dynamic DC of circuit1-1'."""
    m = re.search(r"\*\*\* +(.+? of [^\n]+?)\s+\*\*\*", text)
    if not m:
        return {}
    analysis, _, circuit = m.group(1).partition(" of ")
    return {"title": m.group(1).strip(), "analysis": analysis.strip(),
            "circuit": circuit.strip()}


def parse_ac_voltages(text: str) -> list[dict]:
    """Parse 'AC Voltages at Frequency=... (Mag|PhaseDeg)' tables."""
    out: list[dict] = []
    for m in re.finditer(r"AC Voltages at Frequency=(\S+) \(([^)]+)\)\n=+\n(.*?)(?=\n\n|\Z)",
                         text, re.S):
        voltages: dict[str, str] = {}
        for line in m.group(3).splitlines():
            tokens = line.split()
            if tokens[:2] == ["Node", "Voltage"]:
                continue
            i = 0
            while i + 1 < len(tokens):
                voltages[tokens[i]] = tokens[i + 1]
                i += 2
        out.append({"frequency": m.group(1), "display": m.group(2),
                    "voltages": voltages})
    return out


def parse_device_tables(text: str) -> list[dict]:
    """Parse device operating-point tables (fixed-width Instance columns).

    Covers 'Operating Point for Devices of Type X', 'AC values for X
    (Mag)' and 'AC Pin Currents:' blocks: rows are parameter names
    with one value per instance column, assigned by column position
    (missing values leave gaps).
    """
    out: list[dict] = []
    lines = text.splitlines()
    last_cols: list[tuple[str, int]] | None = None
    i = 0
    while i < len(lines):
        if not re.match(r"^(Operating Point for Devices of Type|AC values for|AC Pin Currents|DC Pin Currents)", lines[i]):
            i += 1
            continue
        heading = lines[i].strip().rstrip(":")
        j = i + 1
        # skip the ===== underline
        while j < len(lines) and set(lines[j].strip()) <= {"="}:
            j += 1
        if j < len(lines) and lines[j].strip().startswith("Instance:"):
            header = lines[j]
            cols = [(m.group(0), m.start()) for m in re.finditer(r"\S+", header)
                    if m.group(0) != "Instance:"]
            last_cols = cols
            j += 1
        elif last_cols and "Pin Currents" in heading:
            # Pin Currents tables reuse the previous table's columns
            cols = last_cols
        else:
            i = j
            continue
        rows: dict[str, dict[str, str]] = {}
        while j < len(lines):
            line = lines[j]
            if re.match(r"^(Operating Point for Devices of Type|AC values for|AC Pin Currents|DC Pin Currents)", line):
                break
            if not line.strip():
                j += 1
                continue
            if line.strip().endswith(":"):
                j += 1
                continue
            tokens = [(m.group(0), m.start()) for m in re.finditer(r"\S+", line)]
            if not tokens:
                j += 1
                continue
            param = tokens[0][0]
            row: dict[str, str] = {}
            # values are right-aligned just past their instance name
            for tok, pos in tokens[1:]:
                for name, start in cols:
                    if pos <= start + len(name) + 2 and pos + len(tok) >= start:
                        row[name] = tok
                        break
            if row:
                rows[param] = row
            j += 1
        out.append({"heading": heading,
                    "instances": [name for name, _ in cols], "rows": rows})
        i = j
    return out


def parse_numeric_output(text: str) -> dict:
    # .cir batch runs write only operating-point data to .TNO/.ANO;
    # the interpolated waveform table appears only for .ckt .PRINT
    # runs, so waveform_table is None for schematics (use the plot).
    waveform = parse_waveform_table(text)
    return {
        "header": parse_header(text),
        "limits": parse_limits(text),
        "waveform_table": waveform,
        "has_waveform_table": waveform is not None,
        "operating_point_voltages": parse_operating_point_voltages(text),
        "operating_point_digital_states": parse_digital_states(text),
        "ac_voltages": parse_ac_voltages(text),
        "device_tables": parse_device_tables(text),
        "text_length": len(text),
    }


def parse_batch_doc(text: str) -> dict:
    """Parse a batch.DOC log produced by ``mc12 @batch.bat``."""
    result: dict = {"simulations": 0, "errors": [], "warnings": [], "runs": []}
    for line in text.splitlines():
        if "Total Simulations" in line:
            m = re.search(r"(\d+)\s*$", line.strip())
            if m:
                result["simulations"] = int(m.group(1))
        if "Error" in line and "Total runs" not in line:
            result["errors"].append(line.strip())
        if "Warning" in line:
            result["warnings"].append(line.strip())
        # per-run summary lines look like: RC.CKT   /T   2  208  0  104 ...
        m = re.match(r"^(\S+\.(?:CIR|CKT))\s+(/[A-Z]+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", line.strip(), re.I)
        if m:
            result["runs"].append(
                {
                    "circuit": m.group(1),
                    "analysis": m.group(2),
                    "nodes": int(m.group(3)),
                    "iterations": int(m.group(4)),
                    "rejected": int(m.group(5)),
                    "solutions": int(m.group(6)),
                }
            )
    return result
