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
    for mult in (1, 2, 2.5, 4, 5, 8, 10):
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

def _draw_tag(draw, px_x, py_y, text, font, x1):
    """Yellow cursor tag with black border, above the curve point."""
    bb = draw.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    tx = px_x + 4
    if tx + tw + 4 > x1:
        tx = x1 - tw - 4
    ty = max(0, py_y - th - 8)
    draw.rectangle([tx - 2, ty - 2, tx + tw + 2, ty + th + 2],
                   fill=_TAG_BG, outline=(0, 0, 0), width=1)
    draw.text((tx, ty), text, font=font, fill=(0, 0, 0), anchor="la")


def _legend_entry(draw, x, y, s, letter, font):
    """GUI legend box (L/R/B/empty) + underlined expression text."""
    draw.rectangle([x, y + 1, x + 14, y + 15], outline=s["color"], width=2)
    if letter:
        draw.text((x + 7, y + 2), letter, font=_font(11), fill=s["color"],
                  anchor="ma")
    label = s["name"]
    if s["unit"] and not re.match(r"^\s*d\(", s["name"], re.I):
        label = f"{label} {s['unit']}" if s["unit"].startswith("(") \
            else f"{label} ({s['unit']})"
    draw.text((x + 16, y), label, font=font, fill=s["color"], anchor="la")
    bb = draw.textbbox((0, 0), label, font=font)
    draw.line([(x + 16, y + bb[3] + 1), (x + 16 + bb[2] - bb[0], y + bb[3] + 1)],
              fill=s["color"], width=1)


def _draw_tabs(draw, width, y, title, analysis_label):
    """Bottom GUI chrome: navigation buttons + MAIN tab, file tabs."""
    nav = [("▼", 14), ("|◀", 16), ("◀", 14), ("▶", 14), ("▶|", 16)]
    x = 8
    for glyph, w in nav:
        draw.rectangle([x, y, x + w, y + 20], fill=(240, 240, 240),
                       outline=(128, 128, 128), width=1)
        draw.text((x + w / 2, y + 2), glyph, font=_font(11), fill=(0, 0, 0),
                  anchor="ma")
        x += w + 2
    draw.polygon([(x, y + 20), (x + 10, y), (x + 62, y), (x + 72, y + 20)],
                 fill=(255, 255, 255), outline=(128, 128, 128))
    draw.text((x + 34, y + 2), "MAIN", font=_font(13, style=2),
              fill=(0, 0, 0), anchor="ma")
    y2 = y + 24
    draw.rectangle([0, y2, width, y2 + 26], fill=(240, 240, 240),
                   outline=(128, 128, 128), width=1)
    tx = 6
    for label in (title or "circuit", analysis_label):
        w = draw.textbbox((0, 0), label, font=_font(13))[2] + 16
        draw.rectangle([tx, y2 + 1, tx + w, y2 + 25], fill=(255, 255, 255),
                       outline=(128, 128, 128), width=1)
        draw.text((tx + 8, y2 + 4), label, font=_font(13), fill=(0, 0, 0),
                  anchor="la")
        tx += w + 4


def render_waveform(table: dict, *, title: str | None = None,
                    columns: list[str] | None = None,
                    defs: list[dict] | None = None,
                    x_max: float | None = None,
                    y_range: tuple[float, float] | None = None,
                    markers: str = "none",
                    prominence: float = 0.0,
                    cursors_pair: tuple[float, float] | None = None,
                    left_column: str | None = None,
                    right_column: str | None = None,
                    cursor_mode: str | None = None,
                    width: int = 1520,
                    log_x: bool = False) -> tuple[bytes, dict]:
    """Render a waveform table as a Micro-Cap Scope picture.

    Layout follows the GUI (measured from lab report screenshots):
    plot 54..1483 x 25..868 at width 1520, dashed grid, blue axes,
    filename title.  Analog footer: per-curve Left/Right/Delta/Slope
    rows with an L/R/B legend box and a T row.  Digital signals get
    one fixed-height lane each from the top, with the legend inside
    the plot (expression, Left, Right values).  ``markers``:
    "none" | "high_low" | "peak_valley".  ``cursors_pair`` is
    (Left x, Right x); ``left_column``/``right_column`` say which
    curve each cursor tag belongs to (default: first column).
    ``cursor_mode`` ("peak", "valley", "high", "low") places the
    Left cursor on the first such extremum of the first column and
    the Right cursor on the next one, like the Scope toolbar
    Peak/Valley buttons; an explicit ``cursors_pair`` wins.
    """
    if markers not in ("none", "high_low", "peak_valley"):
        raise ValueError("markers must be 'none', 'high_low' or 'peak_valley'")
    if cursor_mode not in (None, "peak", "valley", "high", "low"):
        raise ValueError("cursor_mode must be 'peak', 'valley', 'high' or 'low'")
    series = _select_series(table, columns, defs)
    if not series or not any(s["points"] for s in series):
        raise ValueError("no plottable waveform columns")
    digital = all(s["digital"] for s in series)
    by_name = {s["name"]: s for s in series}

    xs = [p[0] for s in series for p in s["points"]]
    if x_max is not None:
        xmin, xmax = min(0.0, min(xs)), x_max
    else:
        xmin, xmax = min(xs), max(xs)
    if xmax <= xmin:
        xmax = xmin + 1.0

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

    # GUI Auto Y: pad 10%, align to nice ticks.  Digital: fixed
    # lanes from the top (89 px at width 1255 in the lab reports).
    lane_h = max(50, round(width * 89 / 1255))
    plot_h = round(width * 893 / 1255) if digital else round(width * 843 / 1520)
    if digital:
        ylo = yhi = None
    else:
        if y_range is None:
            ys = [p[1] for s in series for p in s["points"]]
            lo, hi = min(ys), max(ys)
            step = _nice_step(hi - lo, 5)
            lo = math.floor(lo / step) * step
            hi = lo + 5 * step  # GUI Auto: 5 intervals, 6 ticks
            y_range = (hi, lo)
        yhi, ylo = y_range
        if yhi <= ylo:
            yhi = ylo + 1.0

    # Resolve cursors (explicit pair, cursor_mode, or none).  In the
    # GUI Peak/Valley/High/Low are cursor modes, not drawn markers:
    # markers="peak_valley"/"high_low" place the cursors on extrema.
    if cursors_pair is None and cursor_mode is None and markers != "none":
        first = series[0]
        try:
            if markers == "high_low":
                ext = cursors.global_extrema(table, first["col"])
                cursors_pair = (ext["high"]["x"], ext["low"]["x"])
            else:
                peaks = cursors.local_extrema(table, first["col"], "peak",
                                              prominence=prominence)
                valleys = cursors.local_extrema(table, first["col"], "valley",
                                                prominence=prominence)
                if peaks and valleys:
                    cursors_pair = (peaks[0]["x"], valleys[0]["x"])
                elif peaks:
                    cursors_pair = (peaks[0]["x"], peaks[0]["x"])
                elif valleys:
                    cursors_pair = (valleys[0]["x"], valleys[0]["x"])
        except (ValueError, IndexError):
            cursors_pair = None
    if cursors_pair is None and cursor_mode:
        first = series[0]
        try:
            if cursor_mode in ("peak", "valley"):
                hits = cursors.local_extrema(
                    table, first["col"], cursor_mode, prominence=prominence)
            elif cursor_mode == "high":
                hits = [cursors.global_extrema(table, first["col"])["high"]]
            else:
                hits = [cursors.global_extrema(table, first["col"])["low"]]
            if hits:
                cursors_pair = (hits[0]["x"],
                                hits[1]["x"] if len(hits) > 1 else hits[0]["x"])
        except (ValueError, IndexError):
            cursors_pair = None
    left_col = by_name.get(left_column or series[0]["name"], series[0])
    right_col = by_name.get(right_column or series[0]["name"], series[0])

    from PIL import Image, ImageDraw
    scale = width / 1520.0
    if digital:
        dscale = width / 1255.0
        left, right, top = round(140 * dscale), round(26 * dscale), round(22 * dscale)
        footer_h = round(110 * dscale)
    else:
        left, right, top = round(54 * scale), round(37 * scale), round(25 * scale)
        footer_h = round(56 * scale) + (len(series) + 1) * round(20 * scale) \
            + round(46 * scale)
    font = _font(max(11, round(13 * scale)))
    bold = _font(max(11, round(13 * scale)), style=2)
    plot_w = width - left - right
    height = top + plot_h + footer_h
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    x0, y0 = left, top
    x1, y1 = left + plot_w, top + plot_h

    def px(x: float) -> float:
        if log_x:
            return x0 + (math.log10(x) - math.log10(xmin)) / (
                math.log10(xmax) - math.log10(xmin)) * plot_w
        return x0 + (x - xmin) / (xmax - xmin) * plot_w

    def py_analog(y: float) -> float:
        return y0 + (yhi - y) / (yhi - ylo) * plot_h

    def py_lane(si: int, y: float) -> float:
        return y0 + si * lane_h + (1 - y) * (lane_h - 12) + 10

    if title:
        draw.text((width / 2, 8), title, font=bold, fill=_AXIS, anchor="ma")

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
        draw.text((px(t), y1 + 4), _fmt(t, x_prefix), font=font, fill=_AXIS,
                  anchor=anchor)
    if digital:
        for si, s in enumerate(series):
            # Digital waveforms are steps: horizontal, then vertical
            # at the next sample's x (as in the GUI).
            pts: list[tuple[float, float]] = []
            for j, (x, y) in enumerate(s["points"]):
                if j:
                    pts.append((px(x), py_lane(si, s["points"][j - 1][1])))
                pts.append((px(x), py_lane(si, y)))
            draw.line(pts, fill=s["color"], width=max(1, round(2 * scale)))
    else:
        _, yticks = _ticks(ylo, yhi, 5)
        y_prefix = _si_prefix(max(abs(ylo), abs(yhi)))
        for t in yticks:
            _dashed_line(draw, (x0, py_analog(t)), (x1, py_analog(t)), _GRID)
            draw.text((x0 - 6, py_analog(t)), _fmt(t, y_prefix), font=font,
                      fill=_AXIS, anchor="ra")
        for s in series:
            draw.line([(px(x), py_analog(y)) for x, y in s["points"]],
                      fill=s["color"], width=max(1, round(2 * scale)))
    draw.rectangle([x0, y0, x1, y1], outline=_BORDER, width=1)

    # Peak/Valley extrema are reported in info (and drive the cursor
    # placement above); the GUI draws no circles or labels for them.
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
            seen: set[tuple[float, float]] = set()
            for kind, hit in entries:
                key = (hit["x"], hit["y"])
                if key in seen:
                    continue
                seen.add(key)
                marker_info.append({"column": s["name"], "kind": kind,
                                    "x": hit["x"], "y": hit["y"]})

    # Left/Right cursors: dashed lines, square handles on the
    # attached curve, yellow tags with that curve's value.
    cursor_info = None
    if cursors_pair:
        cx_left, cx_right = cursors_pair
        for cx in (cx_left, cx_right):
            _dashed_line(draw, (px(cx), y0), (px(cx), y1), _CURSOR, dash=8, gap=5)
        for cx, col in ((cx_left, left_col), (cx_right, right_col)):
            try:
                hit = cursors.go_to_x(table, col["col"], cx)
            except (ValueError, IndexError):
                continue
            py = py_lane(series.index(col), hit["y"]) if digital \
                else py_analog(hit["y"])
            draw.rectangle([px(cx) - 4, py - 4, px(cx) + 4, py + 4],
                           fill="white", outline=(0, 0, 0), width=1)
            _draw_tag(draw, px(cx), py,
                      f"{_fmt(cx, x_prefix, 3)},{_fmt(hit['y'], _si_prefix(abs(hit['y'])), 0 if digital else 3)}",
                      font, x1)
        cursor_info = {"left_x": cx_left, "right_x": cx_right,
                       "left_column": left_col["name"],
                       "right_column": right_col["name"],
                       "mode": cursor_mode, "columns": []}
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

    # Footer: x tick labels, then header row, then value rows.
    # Columns are right-aligned at major x ticks (GUI layout).
    row_h = round(20 * (width / 1255.0 if digital else scale))
    if digital:
        fy = y1 + round(40 * width / 1255.0)
        hdr_y = y1 + round(25 * width / 1255.0)
    else:
        fy = y1 + round(57 * scale)
        hdr_y = y1 + round(37 * scale)
    def _col_x(n: int) -> list[float]:
        if len(xticks) >= 2 + n:
            return [px(xticks[i]) for i in range(2, 2 + n)]
        frac = [0.40, 0.60, 0.80, 0.98][:n]
        return [x0 + f * plot_w for f in frac]
    if digital:
        dscale = width / 1255.0
        # Legend in the left margin, per lane: box, expr, Left, Right.
        for si, s in enumerate(series):
            ly = y0 + si * lane_h + round(lane_h * 0.66)
            letter = ""
            if left_col is s and right_col is s:
                letter = "B"
            elif left_col is s:
                letter = "L"
            elif right_col is s:
                letter = "R"
            _legend_entry(draw, round(8 * dscale), ly, s, letter, font)
            if si == 0:
                draw.text((round(84 * dscale), ly - round(18 * dscale)),
                          "Left", font=font, fill=_AXIS, anchor="ma")
                draw.text((round(120 * dscale), ly - round(18 * dscale)),
                          "Right", font=font, fill=_AXIS, anchor="ma")
            if cursor_info:
                for off, val in ((100, cursor_info["columns"][si]["left"]),
                                 (128, cursor_info["columns"][si]["right"])):
                    draw.text((round(off * dscale), ly),
                              _fmt(val, _si_prefix(abs(val)), 0)
                              if val in (0.0, 1.0) else
                              _fmt(val, _si_prefix(abs(val)), 3),
                              font=font, fill=s["color"], anchor="ma")
        # Footer: Left / Right / Delta of the x coordinate only.
        headers = ("Left", "Right", "Delta")
        col_x = _col_x(3)
        if cursor_info:
            for hx, h in zip(col_x, headers):
                draw.text((hx, hdr_y), h, font=font, fill=_AXIS, anchor="ra")
        _xu = table["units"][0] if table.get("units") else ""
        draw.text((x0, hdr_y),
                  f"{table['columns'][0]} {_xu}" if _xu.startswith("(")
                  else (f"{table['columns'][0]} ({_xu})" if _xu
                        else table["columns"][0]),
                  font=font, fill=_AXIS, anchor="la")
        if cursor_info:
            vals = (cx_left, cx_right, cx_right - cx_left)
            for hx, v in zip(col_x, vals):
                draw.text((hx, fy), _fmt(v, x_prefix, 3), font=font,
                          fill=_AXIS, anchor="ra")
    else:
        headers = ("Left", "Right", "Delta", "Slope")
        col_x = _col_x(4)
        if cursor_info:
            for hx, h in zip(col_x, headers):
                draw.text((hx, hdr_y), h, font=font, fill=_AXIS, anchor="ra")
        for ri, s in enumerate(series):
            letter = ""
            if left_col is s and right_col is s:
                letter = "B"
            elif left_col is s:
                letter = "L"
            elif right_col is s:
                letter = "R"
            _legend_entry(draw, x0, fy + ri * row_h, s, letter, font)
            if cursor_info:
                row = cursor_info["columns"][ri]
                for hx, v in zip(col_x, (row["left"], row["right"],
                                         row["delta"], row["slope"])):
                    if v is None:
                        continue
                    draw.text((hx, fy + ri * row_h),
                              _fmt(v, _si_prefix(abs(v)), 3),
                              font=font, fill=s["color"], anchor="ra")
        ty = fy + len(series) * row_h
        x_unit = table["units"][0] if table.get("units") else ""
        _tlabel = (f"{table['columns'][0]} {x_unit}" if x_unit.startswith("(")
                   else (f"{table['columns'][0]} ({x_unit})" if x_unit
                         else table["columns"][0]))
        if cursor_info:
            draw.text((x0, ty), _tlabel, font=font, fill=_AXIS, anchor="la")
            for hx, v in zip(col_x, (cx_left, cx_right, cx_right - cx_left, 1.0)):
                draw.text((hx, ty), _fmt(v, x_prefix, 3) if v != 1.0 else "1.000",
                          font=font, fill=_AXIS, anchor="ra")
        else:
            # No cursors: GUI centres the x-axis label under the plot.
            draw.text((width / 2, ty), _tlabel, font=font, fill=_AXIS,
                      anchor="ma")

    _draw_tabs(draw, width, height - round(50 * scale), title,
               "Transient Analysis" if table["columns"][0].upper() == "T"
               else "AC Analysis")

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
