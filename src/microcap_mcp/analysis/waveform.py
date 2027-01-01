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
from ..core.cirfile import _kv, split_sections
from ..schematic.render import _font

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
            "page": kv.get("Page", ""),
            "xexp": kv.get("XExp", ""),
            "yexp": kv.get("YExp", ""),
            "xrng": kv.get("XRng", ""),
            "yrng": kv.get("YRng", ""),
            "grid_x": kv.get("Range Grid X", ""),
            "grid_y": kv.get("Range Grid Y", ""),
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


def _parse_yrng(value: str, grid: float | None = None) -> tuple[float, float] | None:
    """'120,-80' -> (ymax, ymin) — the .cir order is max,min.  A
    single number is ymax; ymin = ymax - 5*grid (GUI default)."""
    if not value or value.strip().lower() == "auto":
        return None
    parts = value.split(",")
    hi = _parse_float(parts[0])
    if hi is None:
        return None
    if len(parts) == 2:
        lo = _parse_float(parts[1])
        return (hi, lo) if lo is not None else None
    if grid:
        return (hi, hi - 5 * grid)
    return None


def _parse_xrng(value: str) -> tuple[float, float] | None:
    """'0.15,1e-6' -> (xmax, xmin); a single number is xmax."""
    if not value or value.strip().lower() == "auto":
        return None
    parts = value.split(",")
    hi = _parse_float(parts[0])
    if hi is None:
        return None
    if len(parts) == 2:
        lo = _parse_float(parts[1])
        return (hi, lo) if lo is not None else None
    return (hi, 0.0)


# ---------------------------------------------------------------- formatting

def _si_prefix(max_abs: float) -> str:
    if max_abs <= 0 or not math.isfinite(max_abs):
        return ""
    exp = math.floor(math.log10(max_abs))
    prefix_exp = max(-12, min(12, (exp // 3) * 3))
    return _SI_PREFIX[prefix_exp]


def _fmt(value: float, prefix: str, decimals: int = 2) -> str:
    scale = 10 ** (-next(e for e, p in _SI_PREFIX.items() if p == prefix))
    scaled = value * scale
    # GUI switches to scientific notation when the scaled mantissa
    # drops below 0.01 (e.g. 1.00E-03m, but 0.50m stays decimal).
    if value != 0 and abs(scaled) < 0.01:
        return f"{scaled:.{decimals}E}{prefix}"
    return f"{scaled:.{decimals}f}{prefix}"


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


def _auto_y_range(lo: float, hi: float) -> tuple[float, float]:
    """GUI Auto Y: smallest nice step (5 intervals) whose aligned
    range still covers the data: lo=floor(min/step)*step,
    hi=lo+5*step, hi >= data max."""
    if hi <= lo:
        hi = lo + 1.0
    mag = 10 ** math.floor(math.log10((hi - lo) / 5))
    for mult in (1, 2, 2.5, 4, 5, 8, 10):
        step = mult * mag
        lo_a = math.floor(lo / step) * step
        if lo_a + 5 * step >= hi - 1e-12 * max(1.0, abs(hi)):
            return (lo_a + 5 * step, lo_a)
    step = 10 * mag
    lo_a = math.floor(lo / step) * step
    return (lo_a + 5 * step, lo_a)


def _log_ticks(lo: float, hi: float) -> list[float]:
    if lo <= 0 or hi <= lo:
        return []
    first = math.ceil(math.log10(lo))
    vals = []
    for e in range(first, math.floor(math.log10(hi)) + 1):
        vals.append(10.0 ** e)
    return vals


def _log_label(t: float) -> str:
    """Decade tick label as in the GUI: 1, 10, 100, ..., 1M, 10M
    (never ``1.00E-06M``)."""
    if t >= 1e6:
        return f"{t / 1e6:g}M"
    if t >= 1:
        return f"{t:g}"
    return _fmt(t, _si_prefix(t), 0)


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
    name = table["columns"][col]
    if re.match(r"^\s*dec\(", name, re.I):
        # Any non-negative integer: a 4-bit counter tops out at 15,
        # a 5-bit one at 16 (31 for 5 bits is the max in general).
        pts = _series_points(table, col)
        return bool(pts) and all(float(y).is_integer() and y >= 0
                                 for _, y in pts)
    if not re.match(r"^\s*d\(", name, re.I):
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
            "dec": bool(re.match(r"^\s*dec\(", name, re.I)),
            "def": d,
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
    if s["unit"] and not re.match(r"^\s*d\(", s["name"], re.I) \
            and not s.get("dec"):
        label = f"{label} {s['unit']}" if s["unit"].startswith("(") \
            else f"{label} ({s['unit']})"
    draw.text((x + 16, y), label, font=font, fill=s["color"], anchor="la")
    bb = draw.textbbox((0, 0), label, font=font)
    draw.line([(x + 16, y + bb[3] + 1), (x + 16 + bb[2] - bb[0], y + bb[3] + 1)],
              fill=s["color"], width=1)


def _draw_tabs(draw, width, y, title, analysis_label):
    """Bottom GUI chrome: navigation buttons + MAIN tab, file tabs.

    Triangles are drawn as polygons: the default font (Arial) has no
    ◀/▶ glyphs and would render tofu boxes."""
    nav = [("down", 14), ("first", 16), ("left", 14), ("right", 14), ("last", 16)]
    x = 8
    for kind, w in nav:
        draw.rectangle([x, y, x + w, y + 20], fill=(240, 240, 240),
                       outline=(128, 128, 128), width=1)
        cx, _cy = x + w / 2, y + 10
        if kind == "down":
            draw.polygon([(cx - 4, y + 6), (cx + 4, y + 6), (cx, y + 15)],
                         fill=(0, 0, 0))
        elif kind in ("left", "first"):
            if kind == "first":
                draw.line([(x + 3, y + 5), (x + 3, y + 15)], fill=(0, 0, 0), width=2)
            draw.polygon([(x + w - 5 if kind == "first" else cx + 4, y + 6),
                          (x + w - 5 if kind == "first" else cx + 4, y + 14),
                          (cx - 3 if kind == "first" else cx - 4, y + 10)],
                         fill=(0, 0, 0))
        else:
            if kind == "last":
                draw.line([(x + w - 3, y + 5), (x + w - 3, y + 15)],
                          fill=(0, 0, 0), width=2)
            draw.polygon([(x + 4 if kind == "last" else cx - 4, y + 6),
                          (x + 4 if kind == "last" else cx - 4, y + 14),
                          (cx + 3 if kind == "last" else cx + 4, y + 10)],
                         fill=(0, 0, 0))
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
                    markers: str = "peak_valley",
                    prominence: float = 0.0,
                    cursors_pair: tuple[float, float] | None = None,
                    left_column: str | None = None,
                    right_column: str | None = None,
                    cursor_mode: str | None = None,
                    width: int = 1520,
                    log_x: bool = False,
                    separate_panes: bool = False) -> tuple[bytes, dict]:
    """Render a waveform table as a Micro-Cap Scope picture.

    Series are grouped by the .cir ``[WaveForm]`` ``Plt`` field: one
    plot (with its own footer) per group, stacked like the GUI.
    Without defs everything goes to a single plot.  Analog curves
    whose amplitudes differ by >=4x are split into one pane each
    (own Y scale, shared cursor pair), so a small curve is not
    squashed flat by a large one; ``separate_panes=True`` splits
    every analog group into one pane per curve.  ``XRng``/``YRng``
    and ``Range Grid X/Y`` from the first def of a group set the
    ranges and tick steps; otherwise GUI Auto scaling is used.
    Digital ``d(n)`` signals get fixed-height lanes; ``dec(...)``
    columns get diamond lanes with the value printed.  ``markers``
    (default ``peak_valley``): "none" | "high_low" | "peak_valley".
    With ``peak_valley`` the cursors sit on the first two extrema
    of the plot, as in the protocols (not the last ones): two
    curves — first peak of each; one curve with several peaks —
    its first two peaks (period); one curve with a single peak —
    the peak and the first falling crossing of peak/e (the τ
    measurement of lab_4).  Pass an explicit ``cursors_pair`` for
    any other measurement, e.g. Go-to-Y points.  The yellow tags
    and the Left/Right/Delta/Slope footer are always present.
    ``cursors_pair`` is (Left x, Right x);
    ``left_column``/``right_column`` pick the attached curve per
    plot (default: first / second series of the plot).
    ``cursor_mode`` ("peak", "valley", "high", "low") places the Left
    cursor on the first such extremum of the left column and the
    Right cursor on the next one, like the Scope toolbar buttons.
    """
    if markers not in ("none", "high_low", "peak_valley"):
        raise ValueError("markers must be 'none', 'high_low' or 'peak_valley'")
    if cursor_mode not in (None, "peak", "valley", "high", "low"):
        raise ValueError("cursor_mode must be 'peak', 'valley', 'high' or 'low'")
    series = _select_series(table, columns, defs)
    if not series or not any(s["points"] for s in series):
        raise ValueError("no plottable waveform columns")

    groups: list[dict] = []
    index: dict[str, int] = {}
    for s in series:
        d = s["def"] or {}
        key = (d.get("page", ""), d.get("plt") or "")
        if key in index:
            groups[index[key]]["series"].append(s)
        else:
            index[key] = len(groups)
            groups.append({
                "page": d.get("page", ""),
                "series": [s],
            })

    # Analog curves whose amplitudes differ by >=4x get their own
    # stacked pane (own Y scale), as in the protocol screenshots
    # (input +/-1 mV vs output +/-28 mV in one combined plot would
    # squash the small curve flat).  Comparable curves stay in one
    # pane unless separate_panes=True, which splits every analog
    # group into one pane per curve (like the GUI's per-expression
    # Scope windows in the digital-logic protocols).  Split panes
    # share one cursor pair (first peak of each source curve), so
    # the vertical cursor lines line up across panes.
    def _span(s: dict) -> float:
        ys = [y for _, y in s["points"]]
        return max(ys) - min(ys) if ys else 0.0

    split_groups: list[dict] = []
    for g in groups:
        gs = g["series"]
        spans = [_span(s) for s in gs]
        if (len(gs) >= 2 and not any(s["digital"] for s in gs)
                and (separate_panes
                     or (spans and min(spans) > 0
                         and max(spans) / min(spans) >= 4))):
            for s in gs:
                split_groups.append({"page": g["page"], "series": [s],
                                     "split_from": gs})
        else:
            split_groups.append(g)
    groups = split_groups

    def _peak_hits_series(s: dict) -> list[dict]:
        try:
            peaks = cursors.local_extrema(table, s["col"], "peak",
                                          prominence=prominence)
        except (ValueError, IndexError):
            return []
        if len(peaks) < 2:
            return peaks
        try:
            ext = cursors.global_extrema(table, s["col"])
            thresh = 0.05 * (ext["high"]["y"] - ext["low"]["y"])
        except (ValueError, IndexError):
            return peaks
        kept = [peaks[0]]
        for p in peaks[1:]:
            between = [y for x, y in s["points"]
                       if kept[-1]["x"] < x < p["x"]]
            if between and min(between) <= min(kept[-1]["y"], p["y"]) - thresh:
                kept.append(p)
        return kept

    def _first_peak_x(s: dict):
        hits = _peak_hits_series(s)
        if hits:
            return hits[0]["x"]
        try:
            return cursors.global_extrema(table, s["col"])["high"]["x"]
        except (ValueError, IndexError):
            return None

    if markers == "peak_valley" and cursors_pair is None and cursor_mode is None:
        for g in groups:
            src = g.get("split_from")
            if src and len(src) >= 2:
                lx, rx = _first_peak_x(src[0]), _first_peak_x(src[1])
                if lx is not None and rx is not None:
                    g["shared_pair"] = (lx, rx)

    # Cursor placement is resolved per plot group inside _draw_group:
    # markers-derived cursors belong to that group's curves (Left on
    # the first curve's peak, Right on the second curve's peak), not
    # to the globally first series.  Split panes use their shared pair.
    # Peak/Valley extrema are reported in info; the GUI draws no
    # circles or labels for them, only the cursor tags.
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

    from PIL import Image, ImageDraw
    scale = width / 1520.0
    font = _font(max(11, round(13 * scale)))
    bold = _font(max(11, round(13 * scale)), style=2)

    def _group_geometry(g: dict) -> dict:
        gs = g["series"]
        digital = all(s["digital"] for s in gs)
        d0 = gs[0].get("def") or {}
        if digital:
            dscale = width / 1255.0
            left, right = round(140 * dscale), round(26 * dscale)
            plot_h = round(893 * dscale)
            lane_h = max(50, round(89 * dscale))
            footer_h = round(110 * dscale)
        else:
            left, right = round(54 * scale), round(37 * scale)
            plot_h = round(843 * scale)
            lane_h = 0
            footer_h = round(56 * scale) + (len(gs) + 1) * round(20 * scale) \
                + round(46 * scale)
        xs = [p[0] for s in gs for p in s["points"]]
        xr = _parse_xrng(d0.get("xrng", "")) if d0 else None
        if xr:
            xmax, xmin = xr
        elif x_max is not None:
            xmin, xmax = min(0.0, min(xs)), x_max
        else:
            xmin, xmax = min(xs), max(xs)
        if xmax <= xmin:
            xmax = xmin + 1.0
        grid_x = _parse_float(d0.get("grid_x", "")) if d0 else None
        grid_y = _parse_float(d0.get("grid_y", "")) if d0 else None
        yr = _parse_yrng(d0.get("yrng", ""), grid_y) if d0 else None
        yr_from_param = False
        if yr is None and y_range is not None:
            yr = y_range
            yr_from_param = True
        if digital:
            yhi = ylo = None
        else:
            yr_from_def = yr is not None and not yr_from_param
            if yr is not None and not yr_from_param:
                # Stale .cir defs (e.g. saved before a GUI Auto-Scale
                # run) can exclude most of the data; then fall back
                # to GUI Auto scaling, as in the protocol screenshots.
                ys = [p[1] for s in gs for p in s["points"]]
                if ys and (sum(1 for v in ys if v < yr[1] or v > yr[0])
                           > 0.3 * len(ys)
                           or max(ys) - min(ys) < 0.1 * (yr[0] - yr[1])):
                    yr = None
                    yr_from_def = False
            if yr is None:
                ys = [p[1] for s in gs for p in s["points"]]
                yr = _auto_y_range(min(ys), max(ys))
            yhi, ylo = yr
            if yhi <= ylo:
                yhi = ylo + 1.0
        return {"digital": digital, "left": left, "right": right,
                "plot_h": plot_h, "lane_h": lane_h, "footer_h": footer_h,
                "xmin": xmin, "xmax": xmax, "yhi": yhi, "ylo": ylo,
                "grid_x": grid_x, "grid_y": grid_y,
                "yr_from_def": yr_from_def if not digital else False}

    geos = [_group_geometry(g) for g in groups]
    first_digital = geos[0]["digital"]
    top0 = round(22 * width / 1255.0) if first_digital else round(25 * scale)
    height = top0 + sum(ge["plot_h"] + ge["footer_h"] for ge in geos) + 50
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)

    def _draw_group(g: dict, ge: dict, y0: int, first_group: bool) -> tuple[int, dict | None]:
        gs = g["series"]
        digital = ge["digital"]
        x0 = ge["left"]
        plot_w = width - ge["left"] - ge["right"]
        x1, y1 = x0 + plot_w, y0 + ge["plot_h"]
        xmin, xmax, yhi, ylo = ge["xmin"], ge["xmax"], ge["yhi"], ge["ylo"]
        lane_h = ge["lane_h"]

        def px(x: float) -> float:
            if log_x and xmin > 0:
                return x0 + (math.log10(x) - math.log10(xmin)) / (
                    math.log10(xmax) - math.log10(xmin)) * plot_w
            return x0 + (x - xmin) / (xmax - xmin) * plot_w

        def py_analog(y: float) -> float:
            return y0 + (yhi - y) / (yhi - ylo) * ge["plot_h"]

        def py_lane(si: int, y: float) -> float:
            return y0 + si * lane_h + (1 - y) * (lane_h - 12) + 10

        if first_group and title:
            t = f"{title} {g['page']}" if g["page"] else title
            draw.text((width / 2, 8), t, font=bold, fill=_AXIS, anchor="ma")

        if log_x and xmin > 0:
            xticks = _log_ticks(xmin, xmax)
            # Minor log grid at 2..9 x 10^e, as in the GUI.
            for e in range(math.ceil(math.log10(xmin)),
                           math.floor(math.log10(xmax)) + 1):
                for m in range(2, 10):
                    t = m * 10.0 ** e
                    if xmin <= t <= xmax:
                        _dashed_line(draw, (px(t), y0), (px(t), y1), _GRID)
        elif ge["grid_x"]:
            xticks = []
            v = xmin
            while v <= xmax + 1e-9 * max(1.0, abs(xmax)):
                xticks.append(round(v, 12))
                v += ge["grid_x"]
        else:
            _, xticks = _ticks(xmin, xmax, 5)
        x_prefix = _si_prefix(max(abs(xmin), abs(xmax)))
        for ti, t in enumerate(xticks):
            if t < xmin - 1e-12 or t > xmax + 1e-12:
                continue
            _dashed_line(draw, (px(t), y0), (px(t), y1), _GRID)
            anchor = "la" if ti == 0 else ("ra" if ti == len(xticks) - 1 else "ma")
            draw.text((px(t), y1 + 4),
                      _log_label(t) if log_x and xmin > 0 else _fmt(t, x_prefix),
                      font=font, fill=_AXIS, anchor=anchor)
        if digital:
            for si, s in enumerate(gs):
                if s.get("dec"):
                    # One diamond per constant-value run (from the
                    # first sample of the run to the first sample of
                    # the next), as in the GUI.  Drawing one per
                    # adjacent sample pair floods the lane with
                    # overlapping diamonds on dense (1 ns) tables.
                    pts = s["points"]
                    cy = y0 + si * lane_h + lane_h / 2
                    runs = []
                    for x, y in pts:
                        if runs and runs[-1][1] == y:
                            continue
                        runs.append([x, y])
                    for j, (x0_, y) in enumerate(runs):
                        x1_ = runs[j + 1][0] if j + 1 < len(runs) else pts[-1][0]
                        if x1_ <= x0_:
                            continue
                        mx = (px(x0_) + px(x1_)) / 2
                        draw.polygon(
                            [(px(x0_), cy), (mx, cy - lane_h * 0.35),
                             (px(x1_), cy), (mx, cy + lane_h * 0.35)],
                            outline=s["color"], width=max(1, round(2 * scale)))
                        draw.text((mx, cy), str(int(y)), font=font,
                                  fill=s["color"], anchor="ma")
                else:
                    pts: list[tuple[float, float]] = []
                    for j, (x, y) in enumerate(s["points"]):
                        if j:
                            pts.append((px(x), py_lane(si, s["points"][j - 1][1])))
                        pts.append((px(x), py_lane(si, y)))
                    draw.line(pts, fill=s["color"], width=max(1, round(2 * scale)))
        else:
            if ge["grid_y"] and ge["yr_from_def"]:
                yticks = []
                v = ylo
                while v <= yhi + 1e-9 * max(1.0, abs(yhi)):
                    yticks.append(round(v, 12))
                    v += ge["grid_y"]
            else:
                _, yticks = _ticks(ylo, yhi, 5)
            y_prefix = _si_prefix(max(abs(ylo), abs(yhi)))
            for t in yticks:
                _dashed_line(draw, (x0, py_analog(t)), (x1, py_analog(t)), _GRID)
                draw.text((x0 - 6, py_analog(t)), _fmt(t, y_prefix), font=font,
                          fill=_AXIS, anchor="ra")
            for s in gs:
                draw.line([(px(x), py_analog(y)) for x, y in s["points"]],
                          fill=s["color"], width=max(1, round(2 * scale)))
        draw.rectangle([x0, y0, x1, y1], outline=_BORDER, width=1)

        by_name = {s["name"]: s for s in gs}
        left_col = by_name.get(left_column, gs[0]) if left_column else gs[0]
        if right_column:
            right_col = by_name.get(right_column, gs[0])
        elif markers == "peak_valley" and len(gs) >= 2:
            right_col = gs[1]
        else:
            right_col = left_col

        # Resolve this plot's cursor pair: split-pane shared pair,
        # explicit pair, cursor_mode, or markers on this group's curves.
        pair = g.get("shared_pair", cursors_pair)
        if pair is None and cursor_mode:
            try:
                if cursor_mode in ("peak", "valley"):
                    hits = cursors.local_extrema(
                        table, left_col["col"], cursor_mode,
                        prominence=prominence)
                elif cursor_mode == "high":
                    hits = [cursors.global_extrema(table, left_col["col"])["high"]]
                else:
                    hits = [cursors.global_extrema(table, left_col["col"])["low"]]
                if hits:
                    pair = (hits[0]["x"],
                            hits[1]["x"] if len(hits) > 1 else hits[0]["x"])
            except (ValueError, IndexError):
                pair = None
        elif pair is None and markers != "none":
            def _hits(kind: str, s) -> list[dict]:
                try:
                    return cursors.local_extrema(table, s["col"], kind,
                                                 prominence=prominence)
                except (ValueError, IndexError):
                    return []

            def _peak_hits(s) -> list[dict]:
                # Drop rounding-level wiggles on a flat top (the
                # initial pulse of lab_4 RLC yields two "peaks" 0.1 ms
                # apart): a peak counts only if the valley between it
                # and the previous kept peak dips at least 5% of the
                # global span below both.
                peaks = _hits("peak", s)
                if len(peaks) < 2:
                    return peaks
                try:
                    ext = cursors.global_extrema(table, s["col"])
                    thresh = 0.05 * (ext["high"]["y"] - ext["low"]["y"])
                except (ValueError, IndexError):
                    return peaks
                kept = [peaks[0]]
                for p in peaks[1:]:
                    between = [y for x, y in s["points"]
                               if kept[-1]["x"] < x < p["x"]]
                    if between and min(between) <= min(kept[-1]["y"], p["y"]) - thresh:
                        kept.append(p)
                return kept

            def _global(want_high: bool, s):
                try:
                    return cursors.global_extrema(table, s["col"])[
                        "high" if want_high else "low"]["x"]
                except (ValueError, IndexError):
                    return None

            def _efold_x(s, start_x: float, peak_y: float):
                # First falling crossing of peak/e after start_x
                # (Go to Y, as in the lab_4 τ screenshots: Delta is τ).
                try:
                    hit = cursors.go_to_y(table, s["col"], peak_y / math.e,
                                          direction="fall", x_min=start_x)
                except (ValueError, IndexError):
                    return None
                return hit["x"] if hit else None

            if markers == "high_low":
                lx, rx = _global(True, left_col), _global(False, right_col)
            elif right_col is left_col:
                peaks = _peak_hits(left_col)
                if len(peaks) >= 2:
                    lx, rx = peaks[0]["x"], peaks[1]["x"]
                elif peaks and log_x:
                    # Frequency response with a single maximum (AC
                    # magnitude): both cursors on the peak, as in the
                    # GUI screenshot; the peak/e fall is a time-domain
                    # (tau) measurement only.
                    lx = rx = peaks[0]["x"]
                elif peaks:
                    lx = peaks[0]["x"]
                    rx = _efold_x(left_col, lx, peaks[0]["y"])
                    if rx is None:
                        valleys = [v for v in _hits("valley", left_col)
                                   if v["x"] > lx]
                        rx = valleys[0]["x"] if valleys else lx
                else:
                    lx, rx = _global(True, left_col), _global(False, left_col)
            else:  # two curves: first peak of each (phase shift)
                lp, rp = _peak_hits(left_col), _peak_hits(right_col)
                lx = lp[0]["x"] if lp else _global(True, left_col)
                rx = rp[0]["x"] if rp else _global(True, right_col)
                if lx is not None and rx is not None and abs(rx - lx) <= 0.01 * (xmax - xmin):
                    # Peaks (nearly) coincide: no phase to measure, so
                    # the GUI screenshots put Right on the last sample
                    # (sem5_lab6 rectifier plots: Left on the peak,
                    # Right at the end of the trace).
                    rx = max(p[0] for s in gs for p in s["points"])
            pair = (lx, rx) if lx is not None and rx is not None else None

        def _hit(s, cx):
            """Cursor value: analog interpolates, digital snaps to the
            nearest data point (GUI shows integer 0/1 or dec values,
            never a fractional 0.5 -> '500.000m')."""
            if digital and s["digital"] and s["points"]:
                return {"y": min(s["points"], key=lambda p: abs(p[0] - cx))[1]}
            return cursors.go_to_x(table, s["col"], cx)

        cursor_info = None
        if pair:
            cx_left, cx_right = pair
            for cx in (cx_left, cx_right):
                _dashed_line(draw, (px(cx), y0), (px(cx), y1), _CURSOR, dash=8, gap=5)
            for cx, col in ((cx_left, left_col), (cx_right, right_col)):
                try:
                    hit = _hit(col, cx)
                except (ValueError, IndexError):
                    continue
                if digital and col.get("dec"):
                    py = y0 + gs.index(col) * lane_h + lane_h / 2
                elif digital:
                    py = py_lane(gs.index(col), hit["y"])
                else:
                    py = py_analog(hit["y"])
                draw.rectangle([px(cx) - 4, py - 4, px(cx) + 4, py + 4],
                               fill="white", outline=(0, 0, 0), width=1)
                _draw_tag(draw, px(cx), py,
                          f"{_fmt(cx, _si_prefix(abs(cx)), 3)},"
                          f"{_fmt(hit['y'], _si_prefix(abs(hit['y'])), 0 if digital else 3)}",
                          font, x1)
            cursor_info = {"left_x": cx_left, "right_x": cx_right,
                           "left_column": left_col["name"],
                           "right_column": right_col["name"],
                           "mode": cursor_mode, "columns": []}
            for s in gs:
                try:
                    a = _hit(s, cx_left)
                    b = _hit(s, cx_right)
                except (ValueError, IndexError):
                    continue
                cursor_info["columns"].append({
                    "column": s["name"], "left": a["y"], "right": b["y"],
                    "delta": b["y"] - a["y"],
                    "slope": (b["y"] - a["y"]) / (cx_right - cx_left)
                    if cx_right != cx_left else None,
                })

        # Footer for this plot.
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

        def _letter(s) -> str:
            if left_col is s and right_col is s:
                return "B"
            if left_col is s:
                return "L"
            if right_col is s:
                return "R"
            return ""

        if digital:
            dscale = width / 1255.0
            for si, s in enumerate(gs):
                ly = y0 + si * lane_h + round(lane_h * 0.66)
                _legend_entry(draw, round(8 * dscale), ly, s, _letter(s), font)
                if si == 0 and cursor_info:
                    # Headers sit over the Left/Right value columns
                    # (x=100/128 at GUI width), as in the GUI Scope
                    # window; without cursors there are no values,
                    # so no orphan headers either.
                    draw.text((round(100 * dscale), ly - round(18 * dscale)),
                              "Left", font=font, fill=_AXIS, anchor="ma")
                    draw.text((round(128 * dscale), ly - round(18 * dscale)),
                              "Right", font=font, fill=_AXIS, anchor="ma")
                if cursor_info:
                    # Look up by name: a series whose cursor value is
                    # unavailable (e.g. 'NA' at the first row) is
                    # absent from cursor_info["columns"].
                    row = next((c for c in cursor_info["columns"]
                                if c["column"] == s["name"]), None)
                    if row:
                        for off, val in ((100, row["left"]), (128, row["right"])):
                            draw.text((round(off * dscale), ly),
                                      _fmt(val, _si_prefix(abs(val)), 0)
                                      if float(val).is_integer() else
                                      _fmt(val, _si_prefix(abs(val)), 3),
                                      font=font, fill=s["color"], anchor="ma")
            if cursor_info:
                col_x = _col_x(3)
                for hx, h in zip(col_x, ("Left", "Right", "Delta")):
                    draw.text((hx, hdr_y), h, font=font, fill=_AXIS, anchor="ra")
                for hx, v in zip(col_x, (cx_left, cx_right, cx_right - cx_left)):
                    draw.text((hx, fy), _fmt(v, _si_prefix(abs(v)), 3), font=font,
                              fill=_AXIS, anchor="ra")
            _xu = table["units"][0] if table.get("units") else ""
            draw.text((x0, hdr_y),
                      f"{table['columns'][0]} {_xu}" if _xu.startswith("(")
                      else (f"{table['columns'][0]} ({_xu})" if _xu
                            else table["columns"][0]),
                      font=font, fill=_AXIS, anchor="la")
        else:
            if cursor_info:
                col_x = _col_x(4)
                for hx, h in zip(col_x, ("Left", "Right", "Delta", "Slope")):
                    draw.text((hx, hdr_y), h, font=font, fill=_AXIS, anchor="ra")
            for ri, s in enumerate(gs):
                _legend_entry(draw, x0, fy + ri * row_h, s, _letter(s), font)
                if cursor_info:
                    # Look up by name, not position: a series whose
                    # cursor value is unavailable (e.g. 'NA' at the
                    # first row, cursor x outside its numeric range)
                    # is absent from cursor_info["columns"].
                    row = next((c for c in cursor_info["columns"]
                                if c["column"] == s["name"]), None)
                    if row:
                        for hx, v in zip(col_x, (row["left"], row["right"],
                                                 row["delta"], row["slope"])):
                            if v is None:
                                continue
                            draw.text((hx, fy + ri * row_h),
                                      _fmt(v, _si_prefix(abs(v)), 3),
                                      font=font, fill=s["color"], anchor="ra")
            ty = fy + len(gs) * row_h
            x_unit = table["units"][0] if table.get("units") else ""
            _tlabel = (f"{table['columns'][0]} {x_unit}" if x_unit.startswith("(")
                       else (f"{table['columns'][0]} ({x_unit})" if x_unit
                             else table["columns"][0]))
            if cursor_info:
                draw.text((x0, ty), _tlabel, font=font, fill=_AXIS, anchor="la")
                for hx, v in zip(col_x, (cx_left, cx_right, cx_right - cx_left, 1.0)):
                    draw.text((hx, ty),
                              _fmt(v, _si_prefix(abs(v)), 3) if v != 1.0 else "1.000",
                              font=font, fill=_AXIS, anchor="ra")
            else:
                draw.text((width / 2, ty), _tlabel, font=font, fill=_AXIS,
                          anchor="ma")
        return y1 + ge["footer_h"], cursor_info

    y_cursor = top0
    first_cursor_info = None
    for gi, (g, ge) in enumerate(zip(groups, geos)):
        y_cursor, ci = _draw_group(g, ge, y_cursor, gi == 0)
        if gi == 0:
            first_cursor_info = ci

    _draw_tabs(draw, width, height - round(50 * scale), title,
               "Transient Analysis" if table["columns"][0].upper() == "T"
               else "AC Analysis")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), {
        "columns": [s["name"] for s in series],
        "digital": all(ge["digital"] for ge in geos),
        "x_range": [geos[0]["xmin"], geos[0]["xmax"]],
        "y_range": None if geos[0]["digital"] else [geos[0]["yhi"], geos[0]["ylo"]],
        "markers": marker_info,
        "cursors": first_cursor_info,
        "groups": [{"page": g["page"], "columns": [s["name"] for s in g["series"]]}
                   for g in groups],
        "size": [width, height],
    }
