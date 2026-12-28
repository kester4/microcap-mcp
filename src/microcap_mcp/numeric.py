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
                out[tokens[i]] = float(tokens[i + 1])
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
    """Parse 'DC Operating Point Digital States': {node: 0/1}."""
    out: dict[str, int] = {}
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
        i = 0
        while i + 1 < len(tokens):
            try:
                out[tokens[i]] = int(tokens[i + 1])
            except ValueError:
                break
            i += 2
        if i == 0 and out:
            break
    return out


def parse_numeric_output(text: str) -> dict:
    return {
        "limits": parse_limits(text),
        "waveform_table": parse_waveform_table(text),
        "operating_point_voltages": parse_operating_point_voltages(text),
        "operating_point_digital_states": parse_digital_states(text),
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
