"""GUI cursor measurements (Peak / Valley / High / Low / Go to X / Go to Y)
recomputed from a parsed ``Interpolated Waveform Values`` table.

Micro-Cap's Scope puts the Left/Right cursors on data points:
``Peak``/``Valley`` modes step to the next *local* extremum of the
selected curve, ``High``/``Low`` jump to the global maximum/minimum,
``Go to X`` / ``Go to Y`` place a cursor at a given coordinate.
Batch mode (``mc12 @batch.bat``) never shows those readouts, and
``.MEASURE`` results are not written to ``.TNO``/``.ANO`` (verified
2026-12-29), so the same numbers are computed here from the
``.PRINT`` table that :func:`microcap_mcp.numeric.parse_waveform_table`
already extracts.  This is the batch equivalent of pressing the
Peak/Valley/Go-to buttons in the GUI.

Tables are plain dicts: ``{"columns": [...], "units": [...],
"rows": [[x, y1, y2, ...], ...]}`` where column 0 is the independent
variable (T or F) and the rest are waveform expressions.
"""

from __future__ import annotations

import bisect
import math


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _column_index(table: dict, column: str | int) -> int:
    if isinstance(column, int):
        if not 0 <= column < len(table["columns"]):
            raise ValueError(f"column index {column} out of range")
        return column
    try:
        return table["columns"].index(column)
    except ValueError:
        raise ValueError(
            f"unknown column {column!r}; available: {table['columns']}") from None


def _numeric_rows(table: dict, col: int, x_min=None, x_max=None) -> list[tuple[int, float, float]]:
    """(row_index, x, y) for rows where both x and y are numeric, in x order."""
    out = []
    for i, row in enumerate(table["rows"]):
        if len(row) <= col or not _is_number(row[0]) or not _is_number(row[col]):
            continue
        x, y = float(row[0]), float(row[col])
        if x_min is not None and x < x_min:
            continue
        if x_max is not None and x > x_max:
            continue
        out.append((i, x, y))
    return out


def _require_rows(table: dict, col: int, x_min=None, x_max=None):
    rows = _numeric_rows(table, col, x_min, x_max)
    if not rows:
        raise ValueError(
            f"no numeric rows for column {table['columns'][col]!r}"
            + (f" in x range [{x_min}, {x_max}]" if x_min is not None or x_max is not None else ""))
    return rows


def _extremum(rows, want_max: bool) -> dict:
    best = max(rows, key=lambda r: r[2]) if want_max else min(rows, key=lambda r: r[2])
    return {"x": best[1], "y": best[2], "index": best[0]}


def global_extrema(table: dict, column: str | int, x_min=None, x_max=None) -> dict:
    """High/Low: global maximum and minimum of one column (GUI High/Low)."""
    col = _column_index(table, column)
    rows = _require_rows(table, col, x_min, x_max)
    high, low = _extremum(rows, True), _extremum(rows, False)
    return {
        "column": table["columns"][col],
        "high": high,          # Peak in the GUI sense of the largest value
        "low": low,            # Valley in the GUI sense of the smallest value
        "peak": high,          # aliases, matching the GUI button names
        "valley": low,
        "peak_to_peak": high["y"] - low["y"],
        "count": len(rows),
    }


def local_extrema(table: dict, column: str | int, kind: str = "peak",
                  x_min=None, x_max=None, prominence: float = 0.0) -> list[dict]:
    """All local peaks/valleys: strict neighbours on both sides.

    A plateau is reported once, at its first index.  Endpoints are
    not local extrema (the GUI Peak/Valley modes need a point on
    either side).  ``prominence`` drops rounding-level wiggles: a
    peak must stand ``prominence`` above the higher neighbour, a
    valley ``prominence`` below the lower neighbour (in y units).
    """
    if kind not in ("peak", "valley"):
        raise ValueError("kind must be 'peak' or 'valley'")
    if prominence < 0:
        raise ValueError("prominence must be >= 0")
    col = _column_index(table, column)
    rows = _require_rows(table, col, x_min, x_max)
    out = []
    # Scan runs of equal values: a flat top is one extremum (first
    # index), and prominence is measured against the neighbours
    # *outside* the run — otherwise a rounded plateau peak is
    # dropped as soon as prominence > 0.
    k = 1
    while k < len(rows) - 1:
        y = rows[k][2]
        j = k
        while j + 1 < len(rows) and rows[j + 1][2] == y:
            j += 1
        if j < len(rows) - 1:
            prev_y, next_y = rows[k - 1][2], rows[j + 1][2]
            if kind == "peak" and y > prev_y and y > next_y:
                if prominence == 0 or y - max(prev_y, next_y) > prominence:
                    out.append({"x": rows[k][1], "y": y, "index": rows[k][0]})
            elif kind == "valley" and y < prev_y and y < next_y:
                if prominence == 0 or min(prev_y, next_y) - y > prominence:
                    out.append({"x": rows[k][1], "y": y, "index": rows[k][0]})
        k = j + 1
    return out


def next_extremum(table: dict, column: str | int, kind: str = "peak",
                  start_x: float | None = None, direction: str = "forward",
                  x_min=None, x_max=None, prominence: float = 0.0) -> dict | None:
    """First local peak/valley strictly after (or before) ``start_x``.

    ``start_x=None`` starts at the first (forward) or last
    (backward) data point, matching the GUI behaviour where the
    cursor starts at the leftmost/rightmost point and steps in.
    Returns None when no such extremum exists in range.
    """
    if direction not in ("forward", "backward"):
        raise ValueError("direction must be 'forward' or 'backward'")
    found = local_extrema(table, column, kind, x_min, x_max, prominence)
    if start_x is None:
        return found[0] if direction == "forward" and found else (
            found[-1] if found else None)
    if direction == "forward":
        for item in found:
            if item["x"] > start_x:
                return item
    else:
        for item in reversed(found):
            if item["x"] < start_x:
                return item
    return None


def _interp_segment(x1, y1, x2, y2, x, log_x: bool) -> float:
    if log_x:
        if x1 <= 0 or x2 <= 0 or x <= 0:
            raise ValueError("log_x interpolation needs positive x values")
        t = (math.log(x) - math.log(x1)) / (math.log(x2) - math.log(x1))
    else:
        t = (x - x1) / (x2 - x1) if x2 != x1 else 0.0
    return y1 + t * (y2 - y1)


def go_to_x(table: dict, column: str | int, x: float, log_x: bool = False) -> dict:
    """Go to X: interpolated y of ``column`` at independent value ``x``."""
    col = _column_index(table, column)
    rows = _require_rows(table, col)
    xs = [r[1] for r in rows]
    if x < xs[0] or x > xs[-1]:
        raise ValueError(f"x={x} outside range [{xs[0]}, {xs[-1]}]")
    i = bisect.bisect_left(xs, x)
    if i < len(rows) and xs[i] == x:
        return {"column": table["columns"][col], "x": x, "y": rows[i][2],
                "exact": True, "index": rows[i][0]}
    # rows[i-1] < x < rows[i]
    _, x1, y1 = rows[i - 1]
    _, x2, y2 = rows[i]
    return {"column": table["columns"][col], "x": x,
            "y": _interp_segment(x1, y1, x2, y2, x, log_x),
            "exact": False, "bracket": [[x1, y1], [x2, y2]]}


def go_to_y(table: dict, column: str | int, target: float,
            direction: str = "first", occurrence: int = 1,
            log_x: bool = False, x_min=None, x_max=None) -> dict | None:
    """Go to Y: first x where ``column`` crosses ``target``.

    direction: "first" (any crossing), "rise" (y goes from below to
    above target), "fall" (above to below), "last" (last crossing).
    ``occurrence`` counts matching crossings from the left (ignored
    for "last").  The crossing x is interpolated (logarithmically
    when ``log_x`` is set, e.g. for frequency sweeps).
    """
    if direction not in ("first", "rise", "fall", "last"):
        raise ValueError("direction must be 'first', 'rise', 'fall' or 'last'")
    if occurrence < 1:
        raise ValueError("occurrence must be >= 1")
    col = _column_index(table, column)
    all_rows = _require_rows(table, col)
    # Keep one bracketing row outside each bound so a segment
    # straddling x_min/x_max is still examined; interpolated hits
    # whose segment intersects the window are kept even when the
    # interpolated x lands a fraction of a step outside it.
    lo = 0
    if x_min is not None:
        lo = next((i for i, r in enumerate(all_rows) if r[1] >= x_min), len(all_rows))
        lo = max(0, lo - 1)
    hi = len(all_rows)
    if x_max is not None:
        hi = next((i for i, r in enumerate(all_rows) if r[1] > x_max), len(all_rows))
        hi = min(len(all_rows), hi + 1)
    rows = all_rows[lo:hi]
    if not rows:
        raise ValueError(f"no numeric rows for column {table['columns'][col]!r} "
                         f"in x range [{x_min}, {x_max}]")
    hits = []
    seen_x: set[float] = set()

    def _add(x, y, kind, index=None, bracket=None):
        if x in seen_x:
            return
        seen_x.add(x)
        if direction in ("first", "last", kind):
            hits.append({"x": x, "y": y, "direction": kind,
                         **({"index": index} if index is not None else {}),
                         **({"bracket": bracket} if bracket else {})})

    for pos, ((i1, x1, y1), (i2, x2, y2)) in enumerate(zip(rows, rows[1:])):
        if y1 == target:
            # Direction comes from the segment arriving at this point
            # (or the outgoing segment for the very first point).
            kind = ("rise" if y2 > y1 else "fall" if y2 < y1 else "exact") if pos == 0 \
                else ("rise" if y1 > rows[pos - 1][2] else "fall" if y1 < rows[pos - 1][2] else "exact")
            _add(x1, y1, kind, index=i1)
        elif y2 == target:
            _add(x2, y2, "rise" if y2 > y1 else "fall", index=i2)
        elif (y1 < target < y2) or (y1 > target > y2):
            kind = "rise" if y2 > y1 else "fall"
            # invert interpolation: find x for y == target
            if log_x:
                if x1 <= 0 or x2 <= 0:
                    raise ValueError("log_x interpolation needs positive x values")
                t = (target - y1) / (y2 - y1) if y2 != y1 else 0.0
                cx = math.exp(math.log(x1) + t * (math.log(x2) - math.log(x1)))
            else:
                t = (target - y1) / (y2 - y1) if y2 != y1 else 0.0
                cx = x1 + t * (x2 - x1)
            _add(cx, target, kind, bracket=[[x1, y1], [x2, y2]])
    def _in_window(hit: dict) -> bool:
        bracket = hit.get("bracket")
        if bracket:  # interpolated: segment intersects the window
            if x_min is not None and bracket[1][0] < x_min:
                return False
            if x_max is not None and bracket[0][0] > x_max:
                return False
            return True
        return (x_min is None or hit["x"] >= x_min) and (x_max is None or hit["x"] <= x_max)

    hits = [h for h in hits if _in_window(h)]
    if not hits:
        return None
    if direction == "last":
        return hits[-1]
    if occurrence > len(hits):
        return None
    return hits[occurrence - 1]


def cursor_delta(table: dict, column: str | int, x1: float, x2: float,
                 log_x: bool = False) -> dict:
    """Left/Right cursor pair: Delta and Slope of one column between x1 and x2."""
    col = _column_index(table, column)
    a, b = go_to_x(table, column, x1, log_x), go_to_x(table, column, x2, log_x)
    dx, dy = b["x"] - a["x"], b["y"] - a["y"]
    return {"column": table["columns"][col], "left": a, "right": b,
            "delta_x": dx, "delta_y": dy,
            "slope": (dy / dx if dx else None)}


def phase_shift(table: dict, reference_column: str | int, column: str | int,
                period: float | None = None, frequency: float | None = None,
                target: float = 0.0, direction: str = "rise",
                occurrence: int = 1, x_min=None, x_max=None) -> dict | None:
    """Phase shift of ``column`` relative to ``reference_column``.

    Both columns are located with :func:`go_to_y` at the same target
    (default: rising zero crossing) and the raw difference is wrapped
    into (-period/2, period/2], so a signal one period "behind" reads
    as a small negative shift instead of a near-period positive one.
    Give ``period`` (same x units as the table) or ``frequency``
    (period = 1/frequency).  Returns None when either crossing is
    missing in the window.
    """
    if (period is None) == (frequency is None):
        raise ValueError("give exactly one of period or frequency")
    if period is None:
        if frequency <= 0:
            raise ValueError("frequency must be > 0")
        period = 1.0 / frequency
    if period <= 0:
        raise ValueError("period must be > 0")
    ref = go_to_y(table, reference_column, target, direction, occurrence,
                  x_min=x_min, x_max=x_max)
    sig = go_to_y(table, column, target, direction, occurrence,
                  x_min=x_min, x_max=x_max)
    if ref is None or sig is None:
        return None
    raw = sig["x"] - ref["x"]
    wrapped = (raw + period / 2) % period - period / 2
    return {
        "reference_column": table["columns"][_column_index(table, reference_column)],
        "column": table["columns"][_column_index(table, column)],
        "target": target, "direction": direction,
        "reference_x": ref["x"], "x": sig["x"],
        "delta_raw": raw, "delta": wrapped, "period": period,
        "phase_deg": wrapped / period * 360.0,
        "phase_rad": wrapped / period * 2 * math.pi,
    }


def summarize(table: dict, columns: list[str] | None = None,
              x_min=None, x_max=None, include_local: bool = True,
              prominence: float = 0.0) -> dict:
    """Peak/Valley summary for every (or the given) waveform column."""
    names = columns or [c for c in table["columns"][1:]]
    out = []
    for name in names:
        col = _column_index(table, name)
        rows = _require_rows(table, col, x_min, x_max)
        vals = [r[2] for r in rows]
        mean = sum(vals) / len(vals)
        high, low = _extremum(rows, True), _extremum(rows, False)
        entry = {
            "column": name,
            "unit": table["units"][col] if len(table.get("units", [])) > col else None,
            "count": len(rows),
            "x_range": [rows[0][1], rows[-1][1]],
            "high": high, "low": low, "peak": high, "valley": low,
            "peak_to_peak": high["y"] - low["y"],
            "mean": mean,
            "rms": math.sqrt(sum(v * v for v in vals) / len(vals)),
            "amplitude": (high["y"] - low["y"]) / 2,
            # Limiting half-wave relative to the mean and to zero;
            # for a zero-mean sinusoid both agree with min(peak, |valley|).
            "half_wave_from_mean": min(high["y"] - mean, mean - low["y"]),
            "half_wave_from_zero": (
                min(high["y"], -low["y"]) if high["y"] > 0 and low["y"] < 0 else None),
        }
        if include_local:
            entry["local_peaks"] = local_extrema(table, name, "peak", x_min, x_max, prominence)
            entry["local_valleys"] = local_extrema(table, name, "valley", x_min, x_max, prominence)
        entry["prominence"] = prominence
        out.append(entry)
    return {"x_column": table["columns"][0],
            "x_unit": table["units"][0] if table.get("units") else None,
            "columns": out}


def ac_cutoffs(table: dict, gain_column: str | int, input_column: str | int | None = None,
               phase_column: str | int | None = None, query_frequency: float | None = None,
               level_factor: float = 1 / math.sqrt(2)) -> dict:
    """Cutoff frequencies of an AC response, as read with Go to Y in the GUI.

    Gain is ``gain_column`` alone (when the AC source amplitude is 1)
    or ``gain_column / input_column`` per row when ``input_column``
    is given.  ``kmax`` is the global maximum gain; ``f_low``/``f_high``
    are the first upward / last downward crossings of
    ``kmax * level_factor`` (default kmax/sqrt(2)); ``f0`` is their
    geometric mean.  ``query_frequency`` is answered with Go to X
    (log interpolation) for both gain and, when given, phase.
    """
    gcol = _column_index(table, gain_column)
    icol = _column_index(table, input_column) if input_column is not None else None
    pcol = _column_index(table, phase_column) if phase_column is not None else None
    points = []  # (x, gain)
    for row in table["rows"]:
        if len(row) <= gcol or not _is_number(row[0]) or not _is_number(row[gcol]):
            continue
        if icol is not None:
            if len(row) <= icol or not _is_number(row[icol]) or row[icol] == 0:
                continue
            gain = float(row[gcol]) / float(row[icol])
        else:
            gain = float(row[gcol])
        points.append((float(row[0]), gain))
    if not points:
        raise ValueError(f"no numeric rows for gain column {table['columns'][gcol]!r}")
    peak_x, kmax = max(points, key=lambda p: p[1])
    target = kmax * level_factor
    # Build a gain-only view for the crossing finder.
    gain_table = {"columns": ["F", "GAIN"], "units": ["(Hz)", ""],
                  "rows": [[x, g] for x, g in points]}
    f_low_hit = go_to_y(gain_table, 1, target, direction="rise", log_x=True)
    f_high_hit = go_to_y(gain_table, 1, target, direction="fall", log_x=True)
    result = {
        "gain_column": table["columns"][gcol],
        "input_column": table["columns"][icol] if icol is not None else None,
        "kmax": kmax, "f_at_kmax": peak_x,
        "level": target, "level_factor": level_factor,
        "f_low": f_low_hit["x"] if f_low_hit else None,
        "f_high": f_high_hit["x"] if f_high_hit else None,
        "f0": (math.sqrt(f_low_hit["x"] * f_high_hit["x"])
               if f_low_hit and f_high_hit else None),
        "bandwidth": (f_high_hit["x"] - f_low_hit["x"]
                      if f_low_hit and f_high_hit else None),
    }
    if query_frequency is not None:
        result["at_frequency"] = {
            "frequency": query_frequency,
            "gain": go_to_x(gain_table, 1, query_frequency, log_x=True)["y"],
            "phase": (go_to_x(table, pcol, query_frequency, log_x=True)["y"]
                      if pcol is not None else None),
        }
    return result
