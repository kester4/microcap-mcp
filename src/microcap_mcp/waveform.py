"""Render a waveform table (.TNO/.ANO/.DNO) as a Micro-Cap Scope picture.

Batch ``/IA`` produces a plot image for .cir runs, but it has no
Peak/Valley markers and no cursor readouts, and .cir batch runs write
no waveform table at all.  This module draws the same picture from a
parsed ``Interpolated Waveform Values`` table (from a .ckt .PRINT run):

* the plot area with dashed grid, blue axis labels and the circuit
  name on top, like the GUI Scope window;
* one curve per column, in the order/colours of the .cir ``[WaveForm]``
  definitions when a .cir is supplied (``Enable=Hide`` curves are
  dropped, ``YRng``/``XRng`` honoured), otherwise a default palette;
* digital ``d(n)`` signals (all values 0/1) get their own horizontal
  lane each, like the GUI logic-analyzer view;
* optional Peak/Valley markers (global High/Low and, with
  ``markers="peak_valley"``, local extrema from :mod:`cursors`) and
  optional Left/Right cursor pair with yellow tags and a
  Left/Right/Delta/Slope footer.
"""

from __future__ import annotations

import io
import math
import re

from . import cursors
from .cirfile import _kv, split_sections
from .render import _font

_AXIS = (0, 0, 255)        # axis / title text (blue, as in the GUI)
_GRID = (180, 180, 180)    # dashed grid
_BORDER = (120, 120, 120)  # plot frame
_CURSOR = (0, 0, 0)        # Left/Right cursor lines
_TAG_BG = (255, 255, 0)    # yellow cursor tags
_PALETTE = [
    (0, 0, 255),       # blue
    (255, 0, 0),       # red
    (54, 194, 92),     # green (GUI digital green)
    (255, 0, 255),     # magenta
    (0, 128, 128),     # teal
    (255, 128, 0),     # orange
    (128, 0, 128),     # purple
    (0, 0, 128),       # navy
]

_SI_PREFIX = {-12: "p", -9: "n", -6: "u", -3: "m", 0: "",
              3: "k", 6: "M", 9: "G", 12: "T"}


# ---------------------------------------------------------------- parsing

def parse_waveform_defs(text: str) -> list[dict]:
    """[WaveForm] plot definitions from a .cir, in file order."""
    out = []
    for name, lines in split_sections(text):
        if name != "WaveForm":
            continue
        kv = _kv(lines)
        if not kv.get("YExp"):
            continue
        out.append({
            "analysis": kv.get("Analysis", ""),
            "plt": kv.get("Plt", ""),
            "xexp": kv.get("XExp", ""),
            "yexp": kv.get("YExp", ""),
            "xrng": kv.get("XRng", ""),
            "yrng": kv.get("YRng", ""),
            "line_color": kv.get("Line Color", ""),
            "text_color": kv.get("Text Color", ""),
            "enable": kv.get("Enable", "Enable"),
            "options": kv.get("Options", ""),
        })
    return out


def _hex(value: str) -> tuple[int, int, int] | None:
    m = re.search(r"#([0-9A-Fa-f]{6})", value or "")
    if not m:
        return None
    h = m.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _parse_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_yrng(value: str) -> tuple[float, float] | None:
    """'120,-80' -> (ymax, ymin) — the .cir order is max,min."""
    if not value or value.strip().lower() == "auto":
        return None
    parts = value.split(",")
    if len(parts) != 2:
        return None
    hi, lo = _parse_float(parts[0]), _parse_float(parts[1])
    if hi is None or lo is None:
        return None
    return (hi, lo)


# ---------------------------------------------------------------- formatting

def _si_prefix(max_abs: float) -> str:
    if max_abs <= 0 or not math.isfinite(max_abs):
        return ""
    exp = math.floor(math.log10(max_abs))
    prefix_exp = max(-12, min(12, (exp // 3) * 3))
    return _SI_PREFIX[prefix_exp]


def _fmt(value: float, prefix: str, decimals: int = 2) -> str:
    scale = 10 ** (-next(e for e, p in _SI_PREFIX.items() if p == prefix))
    return f"{value * scale:.{decimals}f}{prefix}"


def _nice_step(span: float, divisions: int = 5) -> float:
    if span <= 0:
        return 1.0
    raw = span / divisions
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 5, 10):
        if mult * mag >= raw:
            return mult * mag
    return 10 * mag


def _ticks(lo: float, hi: float, divisions: int = 5) -> tuple[float, list[float]]:
    step = _nice_step(hi - lo, divisions)
    start = math.ceil(lo / step - 1e-9) * step
    vals = []
    v = start
    while v <= hi + 1e-9 * max(1.0, abs(hi)):
        vals.append(round(v, 12))
        v += step
    return step, vals


def _log_ticks(lo: float, hi: float) -> list[float]:
    if lo <= 0 or hi <= lo:
        return []
    first = math.ceil(math.log10(lo))
    vals = []
    for e in range(first, math.floor(math.log10(hi)) + 1):
        vals.append(10.0 ** e)
    return vals


# ---------------------------------------------------------------- drawing

def _dashed_line(draw, p1, p2, fill, width=1, dash=6, gap=4):
    x1, y1, x2, y2 = p1[0], p1[1], p2[0], p2[1]
    length = math.hypot(x2 - x1, y2 - y1)
    if length == 0:
        return
    dx, dy = (x2 - x1) / length, (y2 - y1) / length
    pos = 0.0
    while pos < length:
        end = min(pos + dash, length)
        draw.line([(x1 + dx * pos, y1 + dy * pos), (x1 + dx * end, y1 + dy * end)],
                  fill=fill, width=width)
        pos = end + gap


def _text(draw, pos, text, font, fill, anchor="la"):
    draw.text(pos, text, font=font, fill=fill, anchor=anchor)


def _series_points(table: dict, col: int) -> list[tuple[float, float]]:
    pts = []
    for row in table["rows"]:
        if len(row) <= col:
            continue
        x, y = row[0], row[col]
        if isinstance(x, (int, float)) and isinstance(y, (int, float)) \
                and math.isfinite(x) and math.isfinite(y):
            pts.append((float(x), float(y)))
    pts.sort(key=lambda p: p[0])
    return pts


def _is_digital_column(table: dict, col: int) -> bool:
    if not re.match(r"^\s*d\(", table["columns"][col], re.I):
        return False
    pts = _series_points(table, col)
    return bool(pts) and all(y in (0.0, 1.0) for _, y in pts)


def _select_series(table: dict, columns, defs) -> list[dict]:
    """Ordered series: [{name, col, color, unit, points, digital}]."""
    by_name = {c: i for i, c in enumerate(table["columns"])}
    chosen: list[tuple[str, tuple | None]] = []  # (name, def or None)
    if defs:
        seen = set()
        for d in defs:
            if d.get("enable", "Enable").strip().lower() == "hide":
                continue
            if d["yexp"] in by_name and d["yexp"] not in seen:
                seen.add(d["yexp"])
                chosen.append((d["yexp"], d))
        if columns:
            for name in columns:
                if name in by_name and name not in seen:
                    chosen.append((name, None))
    elif columns:
        chosen = [(c, None) for c in columns if c in by_name]
    else:
        chosen = [(c, None) for c in table["columns"][1:]]
    series = []
    for idx, (name, d) in enumerate(chosen):
        col = by_name[name]
        color = _hex(d["line_color"]) if d and d.get("line_color") else None
        if color is None:
            color = _PALETTE[idx % len(_PALETTE)]
        series.append({
            "name": name,
            "col": col,
            "color": color,
            "unit": table["units"][col] if len(table.get("units", [])) > col else None,
            "points": _series_points(table, col),
            "digital": _is_digital_column(table, col),
        })
    return series


# ---------------------------------------------------------------- render

def render_waveform(table: dict, *, title: str | None = None,
                    columns: list[str] | None = None,
                    defs: list[dict] | None = None,
                    x_max: float | None = None,
                    y_range: tuple[float, float] | None = None,
                    markers: str = "none",
                    prominence: float = 0.0,
                    cursors_pair: tuple[float, float] | None = None,
                    width: int = 1200,
                    log_x: bool = False) -> tuple[bytes, dict]:
    """Render a waveform table to PNG bytes.  Returns (png, info).

    ``markers``: "none" | "high_low" | "peak_valley" (global High/Low
    plus local peaks/valleys).  ``cursors_pair`` is (Left x, Right x):
    vertical cursor lines, yellow tags and a Left/Right/Delta/Slope
    footer.  ``y_range`` is (ymax, ymin) as in .cir YRng.
    """
    if markers not in ("none", "high_low", "peak_valley"):
        raise ValueError("markers must be 'none', 'high_low' or 'peak_valley'")
    series = _select_series(table, columns, defs)
    if not series or not any(s["points"] for s in series):
        raise ValueError("no plottable waveform columns")
    digital = all(s["digital"] for s in series)

    xs = [p[0] for s in series for p in s["points"]]
    if x_max is not None:
        xmin, xmax = min(0.0, min(xs)), x_max
    else:
        xmin, xmax = min(xs), max(xs)
    if xmax <= xmin:
        xmax = xmin + 1.0

    # Fixed axis ranges from the first visible .cir definition.
    if defs:
        for d in defs:
            if d.get("enable", "Enable").strip().lower() == "hide":
                continue
            if x_max is None and d.get("xrng"):
                v = _parse_float(d["xrng"])
                if v is not None and v > xmin:
                    xmax = v
            if y_range is None and d.get("yrng"):
                y_range = _parse_yrng(d["yrng"])
            break

    if digital:
        lane_h = 130
        plot_h = lane_h * len(series) + 20
        ylo, yhi = None, None
    else:
        if y_range is None:
            ys = [p[1] for s in series for p in s["points"]]
            lo, hi = min(ys), max(ys)
            pad = (hi - lo) * 0.1 if hi > lo else max(abs(hi), 1.0) * 0.1
            lo, hi = lo - pad, hi + pad
            # Align the axis to nice ticks (GUI Auto behaviour).
            step = _nice_step(hi - lo, 5)
            lo = math.floor(lo / step) * step
            hi = math.ceil(hi / step) * step
            y_range = (hi, lo)
        yhi, ylo = y_range
        if yhi <= ylo:
            yhi = ylo + 1.0
        plot_h = 560

    from PIL import Image, ImageDraw
    left, right, top = 130, 40, 46
    x_label_h = 26
    footer_rows = max(len(series), 2) if cursors_pair else len(series)
    footer_h = 30 + footer_rows * 20 + 8
    plot_w = width - left - right
    height = top + plot_h + x_label_h + footer_h
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    font = _font(14)
    small = _font(13)
    bold = _font(14, style=2)

    x0, y0 = left, top
    x1, y1 = left + plot_w, top + plot_h

    def px(x: float) -> float:
        if log_x:
            return x0 + (math.log10(x) - math.log10(xmin)) / (
                math.log10(xmax) - math.log10(xmin)) * plot_w
        return x0 + (x - xmin) / (xmax - xmin) * plot_w

    def py_analog(y: float) -> float:
        return y0 + (yhi - y) / (yhi - ylo) * plot_h

    # Title (circuit filename, blue, centred — as in the GUI).
    if title:
        _text(draw, (width / 2, 8), title, bold, _AXIS, anchor="ma")

    # Grid + axis labels.
    if log_x and xmin > 0:
        xticks = _log_ticks(xmin, xmax)
    else:
        _, xticks = _ticks(xmin, xmax, 5)
    x_prefix = _si_prefix(max(abs(xmin), abs(xmax)))
    for ti, t in enumerate(xticks):
        if t < xmin - 1e-12 or t > xmax + 1e-12:
            continue
        _dashed_line(draw, (px(t), y0), (px(t), y1), _GRID)
        anchor = "la" if ti == 0 else ("ra" if ti == len(xticks) - 1 else "ma")
        _text(draw, (px(t), y1 + 4), _fmt(t, x_prefix), small, _AXIS, anchor=anchor)
    if digital:
        for i in range(len(series) + 1):
            yy = y0 + i * lane_h
            _dashed_line(draw, (x0, yy), (x1, yy), _GRID)
    else:
        _, yticks = _ticks(ylo, yhi, 5)
        y_prefix = _si_prefix(max(abs(ylo), abs(yhi)))
        for t in yticks:
            _dashed_line(draw, (x0, py_analog(t)), (x1, py_analog(t)), _GRID)
            _text(draw, (x0 - 6, py_analog(t)), _fmt(t, y_prefix), small,
                  _AXIS, anchor="ra")
    draw.rectangle([x0, y0, x1, y1], outline=_BORDER, width=1)

    # Curves.
    for si, s in enumerate(series):
        if digital:
            lane_top = y0 + si * lane_h
            def py(y, _top=lane_top):
                return _top + (1 - y) * (lane_h - 40) + 20
        else:
            py = py_analog
        draw.line([(px(x), py(y)) for x, y in s["points"]],
                  fill=s["color"], width=2)

    # Peak/Valley markers.
    marker_info: list[dict] = []
    if markers != "none":
        for s in series:
            entries: list[tuple[str, dict]] = []
            ext = cursors.global_extrema(table, s["col"])
            entries.append(("High", ext["high"]))
            entries.append(("Low", ext["low"]))
            if markers == "peak_valley":
                for p in cursors.local_extrema(table, s["col"], "peak", prominence=prominence):
                    entries.append(("Peak", p))
                for p in cursors.local_extrema(table, s["col"], "valley", prominence=prominence):
                    entries.append(("Valley", p))
            # High/Low win over a coincident local Peak/Valley.
            seen: set[tuple[float, float]] = set()
            for kind, hit in entries:
                key = (hit["x"], hit["y"])
                if key in seen:
                    continue
                seen.add(key)
                if digital:
                    lane_top = y0 + series.index(s) * lane_h
                    cy = lane_top + (1 - hit["y"]) * (lane_h - 40) + 20
                else:
                    cy = py_analog(hit["y"])
                cx = px(hit["x"])
                draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5],
                             outline=s["color"], fill="white", width=2)
                label = f"{kind} {_fmt(hit['y'], _si_prefix(abs(hit['y'])), 3)} @ {_fmt(hit['x'], x_prefix, 3)}"
                above = kind in ("High", "Peak") and not digital
                # Stagger labels of neighbouring series so they do not
                # overlap when peaks sit close together.
                shift = 16 * (series.index(s) % 3)
                ly = cy - 14 - shift if above else cy + 6 + shift
                bb = draw.textbbox((0, 0), label, font=small)
                if cx + 8 + bb[2] - bb[0] > x1:
                    _text(draw, (cx - 8, ly), label, small, s["color"], anchor="ra")
                else:
                    _text(draw, (cx + 8, ly), label, small, s["color"], anchor="la")
                marker_info.append({"column": s["name"], "kind": kind,
                                    "x": hit["x"], "y": hit["y"]})

    # Left/Right cursors.
    cursor_info = None
    if cursors_pair:
        cx_left, cx_right = cursors_pair
        for cx in (cx_left, cx_right):
            _dashed_line(draw, (px(cx), y0), (px(cx), y1), _CURSOR, dash=8, gap=5)
        try:
            first = cursors.go_to_x(table, series[0]["col"], cx_left)
            tag = f"{_fmt(cx_left, x_prefix, 3)},{_fmt(first['y'], _si_prefix(abs(first['y'])), 3)}"
            bb = draw.textbbox((0, 0), tag, font=small)
            tx, ty = px(cx_left) + 4, y0 + 4
            draw.rectangle([tx - 2, ty - 2, tx + bb[2] - bb[0] + 2, ty + bb[3] - bb[1] + 2],
                           fill=_TAG_BG)
            _text(draw, (tx, ty), tag, small, (0, 0, 0), anchor="la")
        except (ValueError, IndexError):
            pass
        cursor_info = {"left_x": cx_left, "right_x": cx_right, "columns": []}
        for s in series:
            try:
                a = cursors.go_to_x(table, s["col"], cx_left)
                b = cursors.go_to_x(table, s["col"], cx_right)
            except (ValueError, IndexError):
                continue
            cursor_info["columns"].append({
                "column": s["name"], "left": a["y"], "right": b["y"],
                "delta": b["y"] - a["y"],
                "slope": (b["y"] - a["y"]) / (cx_right - cx_left)
                if cx_right != cx_left else None,
            })

    # Footer: legend on the left, cursor readouts to the right.
    fy = y1 + x_label_h + 6
    x_label = table["columns"][0]
    unit = table["units"][0] if table.get("units") else ""
    _text(draw, (x0, fy - 4),
          f"{x_label} {unit}" if unit.startswith("(") else
          (f"{x_label} ({unit})" if unit else x_label),
          small, _AXIS, anchor="la")
    fy += 22
    for s in series:
        draw.rectangle([x0, fy + 2, x0 + 12, fy + 14], outline=s["color"], width=2)
        label = s["name"]
        if s["unit"]:
            label = f"{label} {s['unit']}" if s["unit"].startswith("(") \
                else f"{label} ({s['unit']})"
        _text(draw, (x0 + 18, fy), label, small, s["color"], anchor="la")
        fy += 20
    if cursor_info:
        cols = cursor_info["columns"]
        headers = ("Left", "Right", "Delta", "Slope")
        col_x = [x0 + 280 + i * 180 for i in range(4)]
        for hx, h in zip(col_x, headers):
            _text(draw, (hx, y1 + x_label_h + 6), h, small, _AXIS, anchor="la")
        for ri, row in enumerate(cols):
            ry = y1 + x_label_h + 6 + 20 + ri * 20
            for hx, val in zip(col_x, (row["left"], row["right"], row["delta"], row["slope"])):
                if val is None:
                    continue
                _text(draw, (hx, ry), _fmt(val, _si_prefix(abs(val)), 3),
                      small, _AXIS, anchor="la")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), {
        "columns": [s["name"] for s in series],
        "digital": digital,
        "x_range": [xmin, xmax],
        "y_range": None if digital else [yhi, ylo],
        "markers": marker_info,
        "cursors": cursor_info,
        "size": [width, height],
    }
