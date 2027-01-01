"""Render a Micro-Cap schematic (.cir) to a PNG image.

Batch ``/ic`` (circuit image) hangs in non-interactive ``mc12 @batch``
mode on this install, and there is no other GUI-free export, so the
image is drawn from the file itself: [shapedef] primitives (Line,
PolyLine, Arc, Ellipse, Rectangle, Root, Current, Block/BlockLine,
Text+TextInfo) are transformed with the same Rot transforms as pin
positions, wires are drawn as [Wire] segments, and Style=8192
attributes plus [Grid Text] labels are drawn at their ON/Px
positions.  This is a faithful schematic
drawing for protocol reports, not a GUI screenshot: no Dynamic DC
annotations (node voltages/currents) are baked in — pass ``labels``
to add them from a numeric run.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from ..core.cirfile import split_sections, _kv
from .schematic import ROT_TRANSFORMS

_INK = (0, 0, 255)      # components (blue, as in generated .cir [Page])
_WIRE = (0, 128, 0)     # wires (green)
_LABEL = (0, 128, 0)    # attribute text (green)
_GRID = (0, 0, 255)     # grid text (blue)
_NODE = (255, 0, 255)   # node numbers (magenta)
_JUNCTION = (255, 0, 0) # pin-connection markers (red)

# Leaf shapedefs whose PolyClosed triangle is a diode symbol: the GUI
# fills it (Diode.root 8x16, D45 12x12, DIAC/Triac).  The same 8x16
# geometry is the hollow clock triangle of Jnpc, so size alone
# cannot decide -- the shape that defined the poly must be tracked.
_DIODE_TRIANGLE_SHAPES = {"Diode", "Diode.root", "D45", "DIAC", "Triac"}


def _hex_color(value: str) -> tuple[int, int, int] | None:
    m = re.search(r"Color=(#[0-9A-Fa-f]{6})", value)
    if not m:
        return None
    h = m.group(1)[1:]
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _page_colors(text: str) -> dict[str, tuple[int, int, int]]:
    """GUI colours from the first [Page] (Index=0) of the .cir."""
    for name, lines in split_sections(text):
        if name == "Page" and _kv(lines).get("Index") == "0":
            out: dict[str, tuple[int, int, int]] = {}
            for key, value in _kv(lines).items():
                if key in ("Component Color", "Wire Color", "Attribute Text",
                           "Grid Text Color", "Node Number", "Pin Connection"):
                    color = _hex_color(value)
                    if color:
                        out[key] = color
            return out
    return {}


def _nums(s: str) -> list[float]:
    # Tolerate trailing flags such as "Ellipse=...,SOLID" (old .cir
    # files): non-numeric tokens are not coordinates.
    out: list[float] = []
    for t in s.split(","):
        try:
            out.append(float(t))
        except ValueError:
            continue
    return out


def _parse_shapedefs(text: str) -> dict[str, list[tuple[str, object]]]:
    """name -> ordered primitives.

    Primitive tuples: ("line", p1, p2), ("poly", [pts], closed),
    ("ellipse", bbox), ("rect", bbox), ("arc", bbox, p1, p2),
    ("root", name, dx, dy), ("current", p1, p2), ("text", s, x, y),
    ("meter", bbox, border_color, fill_color) for the Animated Meter,
    whose whole body is one ``Animated Meter=x1,y1,x2,y2`` bbox plus
    BColor/FColor (the live display itself is drawn by the GUI, so
    the renderer draws a static meter body from the attrs).
    """
    out: dict[str, list[tuple[str, object]]] = {}
    for name, lines in split_sections(text):
        if name != "shapedef":
            continue
        kv = _kv(lines)
        shape_name = kv.get("Name")
        if not shape_name:
            continue
        # Animated Meter colours live on their own lines in the section.
        meter_colors: dict[str, tuple[int, int, int]] = {}
        for _prefix in ("BColor", "FColor"):
            for _line in lines:
                if _line.startswith(_prefix + "="):
                    _m = re.search(r"#([0-9A-Fa-f]{6})", _line)
                    if _m:
                        meter_colors[_prefix] = tuple(
                            int(_m.group(1)[k:k + 2], 16) for k in (0, 2, 4))
        prims: list[tuple[str, object]] = []
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            i += 1
            if "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            try:
                if key == "Line":
                    n = _nums(val)
                    if len(n) >= 4:
                        prims.append(("line", (n[0], n[1]), (n[2], n[3])))
                elif key == "Ellipse":
                    n = _nums(val)
                    if len(n) >= 4:
                        prims.append(("ellipse", (n[0], n[1], n[2], n[3])))
                elif key == "Rectangle":
                    n = _nums(val)
                    if len(n) >= 4:
                        prims.append(("rect", (n[0], n[1], n[2], n[3])))
                elif key == "Arc":
                    # Arc=bbox , p1 , p2 (two points on the ellipse)
                    groups = [g.strip() for g in val.split(",") ]
                    nums = []
                    for g in groups:
                        try:
                            nums.append(float(g))
                        except ValueError:
                            pass
                    if len(nums) >= 8:
                        prims.append(("arc", tuple(nums[:4]), (nums[4], nums[5]), (nums[6], nums[7])))
                elif key == "Animated Meter":
                    n = _nums(val)
                    if len(n) >= 4:
                        prims.append(("meter", (n[0], n[1], n[2], n[3]),
                                      meter_colors.get("BColor", (0, 0, 0)),
                                      meter_colors.get("FColor", (228, 228, 228))))
                elif key == "Current":
                    n = _nums(val)
                    if len(n) >= 4:
                        prims.append(("current", (n[0], n[1]), (n[2], n[3])))
                elif key == "Block":
                    # Block=x1,y1,x2,y2,... followed by BlockLine
                    # entries: the rectangle plus one pin stub per
                    # "Line" entry (AtoD/DtoA, DIP packages, three-phase
                    # transformers).  "None" entries draw no stub.
                    n = _nums(val)
                    if len(n) >= 4:
                        stubs: list[tuple[str, float, float]] = []
                        while i < len(lines) and lines[i].strip().startswith("BlockLine="):
                            bm = re.match(r'BlockLine="([^"]+)"\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)',
                                          lines[i].strip())
                            i += 1
                            if bm:
                                stubs.append((bm.group(1), float(bm.group(2)), float(bm.group(3))))
                        prims.append(("block", (n[0], n[1], n[2], n[3]), stubs))
                elif key == "Root":
                    # Root="Name",dx,dy,rot: rot uses the same 0..7
                    # encoding as component rotation (e.g. the NF/NF
                    # glyphs inside NFV/NFI are drawn rotated 90 deg).
                    m = re.match(r'"([^"]+)"\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)'
                                 r'(?:\s*,\s*(-?[\d.]+))?', val)
                    if m:
                        prims.append(("root", m.group(1), float(m.group(2)),
                                      float(m.group(3)),
                                      int(float(m.group(4))) if m.group(4) else 0))
                elif key == "Text":
                    # V12 form: bare Text="..." then a TextInfo line
                    # whose first two numbers are the text origin and
                    # whose first negative number is the font height
                    # (e.g. TextInfo=40,25,111,53 , -11,0,"Arial").
                    # V9 form: Text="...",x,y,... on one line.
                    m = re.match(r'"([^"]*)"\s*(?:,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+))?', val)
                    if m:
                        text = m.group(1).replace("\\n", "\n")
                        if m.group(2) is not None:
                            prims.append(("text", text, float(m.group(2)), float(m.group(3)), 12))
                        elif i < len(lines) and lines[i].strip().startswith("TextInfo="):
                            info = _nums(lines[i].partition("=")[2])
                            i += 1
                            if len(info) >= 2:
                                # TextInfo=x,y,x2,y2 , -height,0,"font":
                                # the font height is the 5th number, not
                                # the first negative one (y can be < 0).
                                size = abs(info[4]) if len(info) > 4 and info[4] < 0 else 12
                                # 6th number: font style bit flags
                                # (2 = bold, 4 = italic, 1 = underline).
                                style = int(info[5]) if len(info) > 5 else 0
                                prims.append(("text", text, info[0], info[1], size, style))
                elif key in ("PolyOpen", "PolyClosed"):
                    pts: list[tuple[float, float]] = []
                    while i < len(lines) and lines[i].strip().startswith("PolyLine="):
                        n = _nums(lines[i].partition("=")[2])
                        i += 1
                        if len(n) >= 2:
                            pts.append((n[0], n[1]))
                    if pts:
                        prims.append(("poly", pts, key == "PolyClosed"))
            except ValueError:
                continue
        out[shape_name] = prims
    return out


def _parse_circuit(text: str) -> dict:
    comps: list[dict] = []
    wires: list[tuple[tuple[int, int], tuple[int, int]]] = []
    grid_texts: list[dict] = []
    sections = split_sections(text)
    i = 0
    in_circuit = False
    while i < len(sections):
        name, lines = sections[i]
        if name == "Circuit":
            in_circuit = True
            i += 1
            continue
        if not in_circuit:
            i += 1
            continue
        kv = _kv(lines)
        if name == "Comp":
            # Objects with Page>=1 live on other GUI pages (e.g. the
            # Power Supplies page in lab_2/circuit1-2.cir); the GUI
            # main page does not show them, so neither do we.
            try:
                if int(kv.get("Page") or 0) >= 1:
                    j = i + 1
                    while j < len(sections) and sections[j][0] == "Attr":
                        j += 1
                    i = j
                    continue
            except ValueError:
                pass
            comp: dict = {"name": kv.get("Name"), "px": kv.get("Px"),
                          "rot": kv.get("Rot", "0"), "style": kv.get("Style", "")}
            attrs: list[dict] = []
            j = i + 1
            while j < len(sections) and sections[j][0] == "Attr":
                akv = _kv(sections[j][1])
                on = akv.get("ON") or akv.get("ONV") or ""
                parts = on.split(",")
                try:
                    ox, oy = int(parts[0]), int(parts[1])
                except (ValueError, IndexError):
                    ox, oy = 0, 0
                attrs.append({"key": parts[2] if len(parts) > 2 else "",
                              "value": akv.get("V", ""), "on": (ox, oy),
                              "visible": akv.get("Style") == "8192"})
                j += 1
            comp["attrs"] = attrs
            comps.append(comp)
            i = j
            continue
        if name == "Wire":
            try:
                if int(kv.get("Page") or 0) >= 1:
                    i += 1
                    continue
            except ValueError:
                pass
            raw = kv.get("Pxs") or kv.get("Grids") or ""
            try:
                n = [int(v) for v in raw.split(",") if v.strip()]
            except ValueError:
                n = []
            if len(n) >= 4:
                wires.append(((n[0], n[1]), (n[2], n[3])))
        elif name == "Grid Text":
            # BannerDC formula banners (Temperature / PGT / PDT, one
            # Grid Text section with several Text= lines) are a
            # Dynamic DC overlay, not schematic annotation: GUI
            # screenshots do not show them, and _kv would keep only
            # the last Text= line.  Skip them entirely.
            if kv.get("BannerDC") == "True":
                i += 1
                continue
            try:
                if int(kv.get("Page") or 0) >= 1:
                    i += 1
                    continue
            except ValueError:
                pass
            m = re.match(r'"(.*)"', kv.get("Text", ""))
            try:
                px = [int(v) for v in kv.get("Px", "").split(",") if v.strip()]
            except ValueError:
                px = []
            if m and len(px) >= 2:
                grid_texts.append({"text": m.group(1), "px": (px[0], px[1])})
        i += 1
    return {"components": comps, "wires": wires, "grid_texts": grid_texts}


def _xform(px: tuple[float, float], rot: int) -> tuple[float, float]:
    return ROT_TRANSFORMS.get(rot % 8, ROT_TRANSFORMS[0])(px[0], px[1])


def _arc_points(bbox, p1, p2, steps: int = 48) -> list[tuple[float, float]]:
    """Sample the ellipse between p1 and p2.

    Micro-Cap arcs sweep in the decreasing-angle direction (from p1
    to p2 through the side the shape needs), even when that is the
    longer way round: Nand.root's arc from (25,24) to (24,-6) goes
    through the rightmost point (40,8), i.e. -186 deg, not the
    shorter -174 deg through the left side.
    """
    x1, y1, x2, y2 = bbox
    cx, cy, rx, ry = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) / 2, (y2 - y1) / 2
    if rx == 0 or ry == 0:
        return [p1, p2]
    a1 = math.atan2((p1[1] - cy) / ry, (p1[0] - cx) / rx)
    a2 = math.atan2((p2[1] - cy) / ry, (p2[0] - cx) / rx)
    delta = (a2 - a1) % (2 * math.pi)
    if delta > 0:
        delta -= 2 * math.pi
    return [(cx + rx * math.cos(a1 + delta * t / steps),
             cy + ry * math.sin(a1 + delta * t / steps))
            for t in range(steps + 1)]


def _expand_shape(prims, shapes, xf, seen, shape_name=""):
    """Yield absolute (pre-Px) draw ops for a shape, following Root.

    ``xf`` maps a point in the current shape's local coordinates to
    absolute (pre-Px) coordinates.  A Root= sub-shape is first rotated
    by its own rot code (same 0..7 encoding as component rotation),
    then translated by (dx, dy), then mapped through the parent xf.
    ``shape_name`` is the leaf shapedef defining the current prims;
    it decides whether a PolyClosed triangle is filled (diode
    symbols) and is passed down through Root= recursion.
    """
    for prim in prims:
        kind = prim[0]
        if kind == "root":
            _, sub_name, dx, dy = prim[:4]
            sub_rot = prim[4] if len(prim) > 4 else 0
            if sub_name in seen or sub_name not in shapes:
                continue

            def sub_xf(p, xf=xf, sub_rot=sub_rot, dx=dx, dy=dy):
                q = ROT_TRANSFORMS[sub_rot % 8](p[0], p[1])
                return xf((q[0] + dx, q[1] + dy))

            yield from _expand_shape(shapes[sub_name], shapes, sub_xf,
                                      seen | {sub_name}, sub_name)
            continue
        if kind == "line":
            yield ("line", xf(prim[1]), xf(prim[2]))
        elif kind == "current":
            yield ("current", xf(prim[1]), xf(prim[2]))
        elif kind == "poly":
            # Fill decision in local coords (rotations are axis-aligned,
            # so bbox dims are preserved): small closed triangles and
            # diode-symbol triangles are filled; other closed
            # triangles (e.g. the Jnpc clock symbol) stay outline-only.
            fill = False
            if prim[2] and len(prim[1]) > 2 and len(set(prim[1])) <= 3:
                xs = [p[0] for p in prim[1]]
                ys = [p[1] for p in prim[1]]
                fill = (max(xs) - min(xs) <= 8 and max(ys) - min(ys) <= 8) \
                    or shape_name in _DIODE_TRIANGLE_SHAPES
            yield ("poly", [xf(p) for p in prim[1]], prim[2], fill)
        elif kind == "block":
            x1, y1, x2, y2 = prim[1]
            a = xf((x1, y1))
            b = xf((x2, y2))
            yield ("rect", (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
            for stub_kind, sx, sy in prim[2]:
                if stub_kind == "None":
                    continue
                # Stub runs horizontally from the outer point to the
                # rectangle edge on its side (Inv/Clock variants keep
                # the line; their bubble is sub-pixel detail).
                inner = (x1, sy) if sx < x1 else (x2, sy)
                yield ("line", xf((sx, sy)), xf(inner))
        elif kind == "meter":
            x1, y1, x2, y2 = prim[1]
            a = xf((x1, y1))
            b = xf((x2, y2))
            yield ("meter", (min(a[0], b[0]), min(a[1], b[1]),
                             max(a[0], b[0]), max(a[1], b[1])),
                   prim[2] if len(prim) > 2 else (0, 0, 0),
                   prim[3] if len(prim) > 3 else (228, 228, 228))
        elif kind in ("ellipse", "rect"):
            x1, y1, x2, y2 = prim[1]
            a = xf((x1, y1))
            b = xf((x2, y2))
            yield (kind, (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        elif kind == "arc":
            # Sample in local coords, then transform each point.
            pts = _arc_points(prim[1], prim[2], prim[3])
            yield ("poly", [xf(p) for p in pts], False, False)
        elif kind == "text":
            yield ("text", prim[1], xf((prim[2], prim[3])),
                   prim[4] if len(prim) > 4 else 12,
                   prim[5] if len(prim) > 5 else 0)


def _shift_op(op, px):
    """Translate a local shape op by component origin *px*."""
    kind = op[0]
    if kind in ("line", "current"):
        return (kind, (op[1][0] + px[0], op[1][1] + px[1]),
                (op[2][0] + px[0], op[2][1] + px[1]))
    if kind == "poly":
        return (kind, [(p[0] + px[0], p[1] + px[1]) for p in op[1]], op[2],
                op[3] if len(op) > 3 else False)
    if kind in ("ellipse", "rect"):
        return (kind, (op[1][0] + px[0], op[1][1] + px[1],
                       op[1][2] + px[0], op[1][3] + px[1]))
    if kind == "meter":
        return ("meter", (op[1][0] + px[0], op[1][1] + px[1],
                          op[1][2] + px[0], op[1][3] + px[1]),
                op[2] if len(op) > 2 else (0, 0, 0),
                op[3] if len(op) > 3 else (228, 228, 228),
                op[4] if len(op) > 4 else {})
    return op


def _font(size: int, style: int = 0):
    from PIL import ImageFont
    # TextInfo style bits: 1 = underline, 2 = bold, 4 = italic.
    if style & 2 and style & 4:
        styled = (r"C:\Windows\Fonts\arialbi.ttf", r"C:\Windows\Fonts\verdanab.ttf",
                  r"C:\Windows\Fonts\verdanai.ttf")
    elif style & 2:
        styled = (r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\verdanab.ttf")
    elif style & 4:
        styled = (r"C:\Windows\Fonts\ariali.ttf", r"C:\Windows\Fonts\verdanai.ttf")
    else:
        styled = ()
    for candidate in styled + (r"C:\Windows\Fonts\arial.ttf",
                               r"C:\Windows\Fonts\Verdana.ttf",
                               "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                pass
    return ImageFont.load_default()


_SI = {-12: "p", -9: "n", -6: "u", -3: "m", 0: "", 3: "k", 6: "M", 9: "G", 12: "T"}


def _fmt_dyn(value) -> str:
    """Dynamic DC number format (NodeVoltageFormat/CurrentFormat=3).

    SI prefix with 3 decimal places, trailing zeros stripped, as in
    GUI screenshots: 242.857m, 4.286, -20, 25, 300m, 299.991u.
    Accepts numeric strings too; non-numeric values pass through.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if v == 0:
        return "0"
    exp = math.floor(math.log10(abs(v)))
    prefix_exp = max(-12, min(12, (exp // 3) * 3))
    scaled = v * 10 ** (-prefix_exp)
    while abs(scaled) >= 1000 and prefix_exp < 12:
        prefix_exp += 3
        scaled /= 1000
    text = f"{scaled:.3f}".rstrip("0").rstrip(".")
    return f"{text}{_SI[prefix_exp]}"


_SEG_MAP = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg",
    "9": "abcdfg", "-": "g", " ": "",
}


def _draw_seven_seg(draw, S, disp, value: str, scale: int) -> None:
    """Seven-segment digits on the Animated Meter display.

    GUI screenshots show real seven-segment digits (``1`` is just
    the two right segments, gaps at the joints), not a text font.
    *disp* is the black display rect in schematic units; digit
    cells are 16x38 units (measured on the GUI screenshot: digits
    40 units tall, ~16 wide, filling the 41-unit-high display)
    with 6-unit gaps, thickness 4.5.
    """
    w, h, gap, t, dot_w = 16.0, 38.0, 6.0, 4.5, 4.0

    def width_of(ch: str) -> float:
        return dot_w if ch == "." else w

    total = sum(width_of(c) for c in value) + gap * max(0, len(value) - 1)
    # Fit long values (e.g. "10.00" = 117 units) into the display.
    fit = min(1.0, (disp[2] - disp[0] - 6) / total if total else 1.0,
              (disp[3] - disp[1] - 8) / h)
    w, h, gap, t, dot_w = w * fit, h * fit, gap * fit, t * fit, dot_w * fit
    total = sum(width_of(c) for c in value) + gap * max(0, len(value) - 1)
    x = (disp[0] + disp[2]) / 2 - total / 2
    y = (disp[1] + disp[3]) / 2 - h / 2

    def hseg(x0: float, y0: float) -> None:
        draw.polygon([S((x0 + t / 2, y0)), S((x0 + w - t / 2, y0)),
                      S((x0 + w, y0 + t / 2)), S((x0 + w - t / 2, y0 + t)),
                      S((x0 + t / 2, y0 + t)), S((x0, y0 + t / 2))],
                     fill=(255, 0, 0))

    for ch in value:
        if ch == ".":
            draw.ellipse([S((x, y + h - t)), S((x + dot_w, y + h))],
                         fill=(255, 0, 0))
            x += width_of(ch) + gap
            continue
        segs = _SEG_MAP.get(ch, "")
        if "a" in segs:
            hseg(x, y)
        if "g" in segs:
            hseg(x, y + h / 2 - t / 2)
        if "d" in segs:
            hseg(x, y + h - t)
        # Vertical segments, top and bottom halves.
        for name, vx, vy in (("f", x, y), ("b", x + w - t, y),
                             ("e", x, y + h / 2), ("c", x + w - t, y + h / 2)):
            if name in segs:
                draw.polygon([S((vx, vy + t / 2)), S((vx + t / 2, vy)),
                              S((vx + t, vy + t / 2)),
                              S((vx + t, vy + h / 2 - t / 2)),
                              S((vx + t / 2, vy + h / 2)),
                              S((vx, vy + h / 2 - t / 2))],
                             fill=(255, 0, 0))
        x += width_of(ch) + gap


def render_schematic(text: str, *, scale: int = 2,
                     labels: list[dict] | None = None,
                     show_nodes: bool = True,
                     dynamic: dict | None = None,
                     meter_values: dict | None = None) -> tuple[bytes, dict]:
    """Render .cir *text* to PNG bytes. Returns (png_bytes, info).

    Colours and node-number markers (white rounded rectangles with a
    magenta outline and digit, placed at the net's first pin in file
    order, as in the GUI) follow the GUI [Page] settings, so the
    picture matches a Micro-Cap screenshot
    of the same .cir (without the GUI chrome and the transient
    selection highlight).  ``show_nodes`` draws predicted node
    numbers (from schematic.compute_nets); the Current arrows of
    two-terminal shapes are not drawn, as in GUI screenshots.

    Dynamic DC annotations are drawn only when *dynamic* is given:
    ``{"voltages": {node: value}, "currents": {PART: amps}}`` turns
    node markers into ``n:value`` (e.g. ``1:4.286``) and adds a blue
    current box beside each two-terminal part, when [Circuit] Show
    Voltages/Show Current are on.  With ``"mode": "ac"`` node boxes
    show the phasor magnitude only, as in Dynamic AC screenshots.
    Prefer this over free-floating green *labels* (kept for
    backwards compatibility).
    Animated Meter bodies are drawn from their attrs; pass
    *meter_values* ({PART: display string}, e.g. ``{"Meter1":
    "10.00"}``) to show a measured reading in the display.
    """
    from PIL import Image, ImageDraw

    colors = _page_colors(text)
    comp_color = colors.get("Component Color", _INK)
    wire_color = colors.get("Wire Color", _WIRE)
    attr_color = colors.get("Attribute Text", _LABEL)
    grid_color = colors.get("Grid Text Color", _GRID)
    node_color = colors.get("Node Number", _NODE)
    junction_color = colors.get("Pin Connection", _JUNCTION)
    shapes = _parse_shapedefs(text)
    circuit = _parse_circuit(text)
    compdefs = {}
    # name -> (definition, [(pin_name, x, y, label_offset), ...]) in
    # file order.  Pin entries like Pin="Out",d,9,0 take the first two
    # numeric tokens as (x, y) (same rule as
    # schematic.parse_compdef_pins); a fourth/fifth numeric token is
    # the pin-text offset (in shape units, relative to the pin) used
    # when the component has Style=ShowPinText.
    compdef_meta: dict[str, tuple[str, list[tuple[str, int, int, tuple[int, int] | None, str]]]] = {}
    for name, lines in split_sections(text):
        if name == "compdef":
            kv = _kv(lines)
            if kv.get("Name"):
                compdefs[kv["Name"]] = kv.get("Shape", "")
                pins = []
                for line in lines:
                    m = re.match(r'Pin="([^"]+)"\s*,\s*(.*)$', line.strip())
                    if m:
                        toks = [s.strip() for s in m.group(2).split(",")]
                        nums = [t for t in toks if re.fullmatch(r"-?\d+", t)]
                        flag = next((t for t in toks if not re.fullmatch(r"-?\d+", t)), "")
                        if len(nums) >= 2:
                            label = (int(nums[2]), int(nums[3])) if len(nums) >= 4 else None
                            pins.append((m.group(1), int(nums[0]), int(nums[1]), label, flag))
                compdef_meta[kv["Name"]] = (kv.get("Definition", ""), pins)
    # [Node Offsets]: node,page,GridX,GridY,OffsetX,OffsetY — a node
    # number the user dragged away from its pin.
    node_offsets: dict[tuple[int, int, int], tuple[int, int]] = {}
    for name, lines in split_sections(text):
        if name == "Node Offsets":
            for line in lines:
                if line.startswith("Offset="):
                    try:
                        parts = [int(v) for v in line[7:].split(",")]
                    except ValueError:
                        continue
                    if len(parts) >= 6:
                        node_offsets[(parts[0], parts[2], parts[3])] = (parts[4], parts[5])

    pin_color = colors.get("Pin Connection", (255, 0, 0))
    # Collect draw ops in schematic px coordinates.
    ops: list[tuple] = []        # (kind, geometry, color)
    texts: list[tuple[str, tuple[float, float], tuple, float]] = []
    # (pin name, (x, y) baseline anchor in schematic units) for
    # Style=ShowPinText components (flip-flops): the label origin is
    # the pin position in shape units plus the Pin trailing offset,
    # rotated with the component; glyph bottoms sit ~4 units above
    # the origin (measured on GUI screenshots of JKFF).
    pin_texts: list[tuple[str, tuple[float, float]]] = []
    warnings: list[str] = []
    for comp in circuit["components"]:
        try:
            px = tuple(int(v) for v in comp["px"].split(",")[:2])
            rot = int(comp.get("rot") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
        shape_name = compdefs.get(comp.get("name") or "")
        if shape_name and shape_name in shapes:
            attr_map = {a["key"]: a["value"] for a in comp.get("attrs", []) if a["key"]}
            for op in _expand_shape(shapes[shape_name], shapes,
                                    lambda p, rot=rot: ROT_TRANSFORMS[rot % 8](p[0], p[1]),
                                    set(), shape_name):
                if op[0] == "current" and shape_name != "Animated Meter":
                    continue  # not visible in GUI screenshots
                # The Animated Meter's Current primitive IS visible:
                # a blue arrow into the Plus pin.
                if op[0] == "text":
                    texts.append((op[1], (px[0] + op[2][0], px[1] + op[2][1]),
                                  comp_color, op[3] if len(op) > 3 else 12,
                                  op[4] if len(op) > 4 else 0))
                elif op[0] == "meter":
                    part = attr_map.get("PART", "")
                    _meta_def = compdef_meta.get(comp.get("name") or "")
                    _pins = {}
                    if _meta_def:
                        from .schematic import pin_position as _pp
                        for _n, _x, _y, _l, _f in _meta_def[1]:
                            _pins[_n] = _pp(px, rot, (_x, _y))
                    meta = {"part": part,
                            "digital": attr_map.get("ANALOG OR DIGITAL", ""),
                            "unit": attr_map.get("AMPS OR VOLTS", ""),
                            "value": str((meter_values or {}).get(part, "")),
                            "plus": _pins.get("Plus"),
                            "minus": _pins.get("Minus")}
                    shifted = _shift_op(op, px)
                    ops.append(((shifted[0], shifted[1], shifted[2], shifted[3], meta),
                                comp_color))
                else:
                    ops.append((_shift_op(op, px), comp_color))
        else:
            warnings.append(f"no shapedef for {comp.get('name')!r} (part "
                            f"{(comp.get('attrs') or [{}])[0].get('value') if comp.get('attrs') else '?'})")
            ops.append((("rect", (px[0] - 24, px[1] - 24, px[0] + 24, px[1] + 24)), comp_color))
        for attr in comp.get("attrs", []):
            if attr["visible"] and attr["value"]:
                texts.append((attr["value"], (px[0] + attr["on"][0], px[1] + attr["on"][1]),
                              attr_color, 12, 0))
        if comp.get("style") == "ShowPinText":
            meta = compdef_meta.get(comp.get("name") or "")
            if meta:
                for pin_name, x, y, label, _flag in meta[1]:
                    if label is not None:
                        lx, ly = _xform((x * 8 + label[0], y * 8 + label[1]), rot)
                        pin_texts.append((pin_name, (px[0] + lx, px[1] + ly - 4)))
    # Wires are drawn before component shapes: in the GUI the shape
    # (e.g. a battery lead) overpaints a coincident wire segment.
    wire_ops = [(("line", a, b), wire_color) for a, b in circuit["wires"]]
    for gt in circuit["grid_texts"]:
        texts.append((gt["text"], gt["px"], grid_color, 12, 0))
    for lab in labels or []:
        try:
            texts.append((str(lab["text"]), (int(lab["px"][0]), int(lab["px"][1])), _LABEL, 12, 0))
        except (KeyError, TypeError, ValueError):
            warnings.append(f"bad label {lab!r}")

    # Pin positions in component file order.  The GUI puts a node
    # number at the first pin of each pin domain (analog/digital)
    # in file order, skipping connector pins
    # (circuit_rotations_connectors: box 3 sits on the diode, not
    # the Short diagonal pin).
    from .schematic import pin_position as _pin_position
    def _is_digital_def(defn: str) -> bool:
        # Tri-state gates in Standard.cmp carry Definition=AND3 etc.
        if defn in {"Macro", "JKFF", "DFF", "DLTCH", "SRFF", "PULLUP",
                    "PULLDN", "STIM", "FSTIM", "XOR", "XNOR", "BUFFER",
                    "DLYLINE", "PLAND", "PLOR", "PLANDC", "PINDLY",
                    "ADC", "DAC", "O", "N", "DIGITAL STATE"}:
            return True
        # Gate definitions with a trailing digit are the tri-state
        # quirk (AND3 for And2_T): strip digits and match the base.
        return defn.rstrip("0123456789") in {"AND", "OR", "NAND", "NOR",
                                             "INV", "BUF"}
    ordered_pins: list[tuple[int, int]] = []
    ordered_comp: list[dict] = []
    ordered_digital: list[bool] = []
    ordered_names: list[str] = []
    ordered_flags: list[str] = []
    ordered_connector: list[bool] = []
    ordered_macro: list[bool] = []
    ordered_analog: list[bool] = []
    ordered_def: list[str] = []
    macro_pin_positions: set[tuple[int, int]] = set()
    for comp in circuit["components"]:
        try:
            px = tuple(int(v) for v in comp["px"].split(",")[:2])
            rot = int(comp.get("rot") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
        meta = compdef_meta.get(comp.get("name") or "")
        if meta and meta[1]:
            for pin_name, x, y, _label, flag in meta[1]:
                pos = _pin_position(px, rot, (x, y))
                ordered_pins.append(pos)
                ordered_comp.append(comp)
                ordered_digital.append(_is_digital_def(meta[0]))
                ordered_names.append(pin_name)
                ordered_flags.append(flag)
                ordered_connector.append(meta[0] in {"Tie", "Jumper", "Short"})
                ordered_macro.append(meta[0] == "Macro")
                ordered_def.append(meta[0])
                # Pin domain: flag 'a' = analog pin, 'd'/'i'/'o'/'r'
                # = digital; no flag falls back to the definition,
                # except converters: ADC "In" is analog, DAC "Out"
                # is analog.
                ordered_analog.append(
                    flag == "a"
                    or (flag == "" and not _is_digital_def(meta[0]))
                    or (meta[0] == "ADC" and pin_name == "In")
                    or (meta[0] == "DAC" and pin_name == "Out"))
                if meta[0] == "Macro":
                    macro_pin_positions.add(pos)
        else:
            ordered_pins.append((px[0], px[1]))  # pseudo-pin (Ground, ...)
            ordered_comp.append(comp)
            ordered_digital.append(False)
            ordered_names.append("")
            ordered_flags.append("")
            ordered_connector.append(False)
            ordered_macro.append(False)
            ordered_analog.append(True)
            ordered_def.append("")

    # [Circuit] Show Nodes/Show Voltages/Show Current=False hide
    # the corresponding Dynamic DC decoration in the GUI.
    circuit_show_nodes = circuit_show_voltages = circuit_show_current = True
    for name, lines in split_sections(text):
        if name == "Circuit":
            _ckv = _kv(lines)
            circuit_show_nodes = _ckv.get("Show Nodes", "True") != "False"
            circuit_show_voltages = _ckv.get("Show Voltages", "True") != "False"
            circuit_show_current = _ckv.get("Show Current", "True") != "False"
            break
    dyn_voltages: dict[int, object] = {}
    dyn_currents: dict[str, object] = {}
    dyn_ac = False
    if isinstance(dynamic, dict):
        dyn_ac = str(dynamic.get("mode", "")).lower() == "ac"
        try:
            dyn_voltages = {int(k): v for k, v in (dynamic.get("voltages") or {}).items()}
        except (TypeError, ValueError):
            dyn_voltages = {}
        if isinstance(dynamic.get("currents"), dict):
            dyn_currents = {str(k): v for k, v in dynamic["currents"].items()}
    def _dyn_label(label: str, node) -> str:
        # Dynamic DC node boxes read "n:value" (GUI screenshots).
        # Dynamic AC boxes show the phasor magnitude only (past4
        # lab_3: "537.4" next to each source, no node number).
        # Conversion markers ($DTOA/$ATOD) keep their plain form.
        if "$" in label or not circuit_show_voltages or node not in dyn_voltages:
            return label
        if dyn_ac:
            return _fmt_dyn(dyn_voltages[node])
        return f"{label}:{_fmt_dyn(dyn_voltages[node])}"
    node_markers: list[tuple[str, tuple[float, float]]] = []
    if show_nodes and circuit_show_nodes:
        try:
            from ..core import cirfile as _cirfile
            from . import schematic as _schematic
            nets = _schematic.compute_nets(_cirfile.parse_cir(text))
            seen_pos: set[tuple[int, int]] = set()
            for net in nets["nets"]:
                if net.get("predicted_node") is None or not net["pins"] \
                        or net.get("ground"):
                    continue  # GUI shows no node circle for ground (0)
                # Pins on other GUI pages (Page>=1, e.g. Power
                # Supplies) consume node numbers but show no marker
                # on the main page (lab_2/circuit1-2: stray 5/6).
                if all((p.get("page") or 0) >= 1 for p in net["pins"]):
                    continue
                pin_set = {tuple(p["xy"]) for p in net["pins"]}
                idxs = [i for i, p in enumerate(ordered_pins) if p in pin_set]
                # The GUI puts one marker per pin domain on the
                # first pin of that domain in file order, skipping
                # connector pins (circuit_rotations_connectors:
                # box 3 sits on the diode, not the Short pin).
                # A digital pin on a mixed net gets a conversion
                # suffix only when the analog pin is on a Macro /
                # converter (circuit_pla_pindelay_add2: 3$DTOA on
                # the PLAND output into an analog Macro).  A passive
                # analog pin (resistor pullup in lab_3/circuit2)
                # shows only the plain analog marker in the GUI.
                non_conn = [i for i in idxs if not ordered_connector[i]] or idxs
                first_analog = next((i for i in non_conn if ordered_analog[i]),
                                    None)
                first_digital = next((i for i in non_conn
                                      if not ordered_analog[i]), None)
                if first_analog is None and first_digital is None:
                    markers_here = [(str(net["predicted_node"]),
                                     tuple(net["pins"][0]["xy"]), None)]
                else:
                    markers_here = []
                    if first_analog is not None:
                        markers_here.append((str(net["predicted_node"]),
                                             ordered_pins[first_analog], first_analog))
                    if first_digital is not None and (
                            first_analog is None
                            or ordered_def[first_analog] in {"Macro", "ADC", "DAC"}):
                        label = str(net["predicted_node"])
                        if first_analog is not None:
                            is_out = ordered_flags[first_digital] == "o" \
                                or ordered_names[first_digital].startswith(
                                    ("Out", "O", "Q"))
                            label = f"{label}${'DTOA' if is_out else 'ATOD'}"
                        markers_here.append((label, ordered_pins[first_digital],
                                             first_digital))
                for label, pos, pin_idx in markers_here:
                    if pos in seen_pos:
                        continue
                    seen_pos.add(pos)
                    offset = node_offsets.get((net["predicted_node"],
                                               pos[0], pos[1]))
                    if offset:
                        pos = (pos[0] + offset[0], pos[1] + offset[1])
                    dyn_label = _dyn_label(label, net["predicted_node"])
                    if dyn_label != label and pin_idx is not None \
                            and ordered_names[pin_idx] in ("Plus", "Minus"):
                        # Dynamic DC: the node box sits away from the
                        # component body, past the current box (GUI
                        # screenshots of circuit1-1: "1:10" above R1,
                        # "2:-20" below the "300m" box).
                        _comp = ordered_comp[pin_idx]
                        _meta = compdef_meta.get(_comp.get("name") or "")
                        if _meta and len(_meta[1]) == 2:
                            try:
                                _px = tuple(int(v) for v in _comp["px"].split(",")[:2])
                                _rot = int(_comp.get("rot") or 0)
                                _by_name = {n: _pin_position(_px, _rot, (x, y))
                                            for n, x, y, _l, _f in _meta[1]}
                                _dx = _by_name["Minus"][0] - _by_name["Plus"][0]
                                _dy = _by_name["Minus"][1] - _by_name["Plus"][1]
                                _dist = math.hypot(_dx, _dy)
                                if _dist:
                                    _sign = 1 if ordered_names[pin_idx] == "Minus" else -1
                                    pos = (pos[0] + _sign * _dx / _dist * 32,
                                           pos[1] + _sign * _dy / _dist * 32)
                            except (ValueError, TypeError, AttributeError, KeyError):
                                pass
                    node_markers.append((dyn_label, pos))
            # Unconnected pins get their own node number in the GUI
            # (e.g. every floating flip-flop power pin), placed at
            # the pin itself.
            for pin in nets.get("unconnected_pins", []):
                if pin.get("predicted_node") is None or (pin.get("page") or 0) >= 1:
                    continue  # other GUI pages show no marker here
                pos = tuple(pin["xy"])
                if pos in seen_pos:
                    continue
                seen_pos.add(pos)
                node_markers.append((_dyn_label(str(pin["predicted_node"]),
                                                 pin["predicted_node"]), pos))
        except Exception as exc:  # noqa: BLE001 - node numbers are decoration
            warnings.append(f"node numbers skipped: {exc}")
    # Dynamic current boxes: blue-bordered white box with the part
    # current, offset perpendicular to the Plus->Minus axis from the
    # component midpoint (GUI screenshots: below horizontal parts,
    # left of vertical ones — e.g. past4 lab_3 Dynamic AC boxes under
    # V2/V3 and left of V1; circuit1-1: "242.857m" below R1).  Placing
    # the box on the axis past the Minus pin instead landed on the
    # part's designator/nominal (lab_3 neutral_sym R1).
    current_boxes: list[tuple[str, tuple[float, float]]] = []
    if circuit_show_current and dyn_currents:
        for comp in circuit["components"]:
            try:
                px = tuple(int(v) for v in comp["px"].split(",")[:2])
                rot = int(comp.get("rot") or 0)
            except (ValueError, TypeError, AttributeError):
                continue
            meta = compdef_meta.get(comp.get("name") or "")
            if not meta or len(meta[1]) != 2:
                continue
            part = next((a["value"] for a in comp.get("attrs", [])
                         if a["key"] == "PART"), "")
            if part not in dyn_currents:
                continue
            pins_by_name = {name: _pin_position(px, rot, (x, y))
                            for name, x, y, _label, _flag in meta[1]}
            if "Plus" not in pins_by_name or "Minus" not in pins_by_name:
                continue
            plus, minus = pins_by_name["Plus"], pins_by_name["Minus"]
            dx, dy = minus[0] - plus[0], minus[1] - plus[1]
            if not math.hypot(dx, dy):
                continue
            mid = ((plus[0] + minus[0]) / 2, (plus[1] + minus[1]) / 2)
            # South for horizontal parts, west for vertical ones;
            # 42 units clears the designator text drawn under/left
            # of the body (lab_3 V2/R2/R3).
            off = (0.0, 42.0) if abs(dx) >= abs(dy) else (-42.0, 0.0)
            centre = (mid[0] + off[0], mid[1] + off[1])
            current_boxes.append((_fmt_dyn(dyn_currents[part]), centre))
    # Red junction dots, measured on GUI screenshots (dot diameter
    # 12-13 screen px at zoom 1.875 = ~6.7 schematic units; 8 px at
    # zoom 1.25 in laba.cir): a dot is drawn where >= 3 wire segments
    # meet, where exactly 2 meet at a component pin (except Macro
    # pins, e.g. DClock), or where >= 2 component pins coincide
    # (e.g. back-to-back diodes).  Plain corners and single-wire
    # pins get no dot.
    endpoint_count: dict[tuple[int, int], int] = {}
    for a, b in circuit["wires"]:
        endpoint_count[a] = endpoint_count.get(a, 0) + 1
        endpoint_count[b] = endpoint_count.get(b, 0) + 1
    pin_positions = set(ordered_pins)
    pin_count: dict[tuple[int, int], int] = {}
    for pos in ordered_pins:
        pin_count[pos] = pin_count.get(pos, 0) + 1
    junction_points: list[tuple[float, float]] = []
    for pos, count in endpoint_count.items():
        if (count >= 3 or pin_count.get(pos, 0) >= 2
                or (count == 2 and pos in pin_positions
                    and pos not in macro_pin_positions)):
            junction_points.append(pos)

    # Bounding box.
    xs: list[float] = []
    ys: list[float] = []
    def _collect(pt):
        xs.append(pt[0]); ys.append(pt[1])
    for op, _color in wire_ops + ops:
        if op[0] == "line" or op[0] == "current":
            _collect(op[1]); _collect(op[2])
        elif op[0] == "poly":
            for p in op[1]:
                _collect(p)
        elif op[0] in ("ellipse", "rect", "meter"):
            _collect((op[1][0], op[1][1])); _collect((op[1][2], op[1][3]))
    for _t, (x, y) in current_boxes:
        xs += [x - 40, x + 40]; ys += [y - 12, y + 12]
    for _t, (x, y), _c, _size, _style in texts:
        xs += [x, x + 40]; ys += [y, y + 20]
    for _t, (x, y) in pin_texts:
        xs += [x, x + 40]; ys += [y - 10, y + 2]
    for _n, (x, y) in node_markers:
        xs += [x - 8, x + 8]; ys += [y - 8, y + 8]
    for x, y in junction_points:
        xs += [x - 5, x + 5]; ys += [y - 5, y + 5]
    if not xs:
        raise ValueError("schematic has no drawable content")
    pad = 40
    x0, y0 = min(xs) - pad, min(ys) - pad
    w, h = max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad
    img = Image.new("RGB", (max(1, int(w * scale)), max(1, int(h * scale))), "white")
    draw = ImageDraw.Draw(img)
    def S(pt):
        return ((pt[0] - x0) * scale, (pt[1] - y0) * scale)
    # GUI line thickness ~3 screen px at zoom 1.875 = ~1.6 schematic
    # units (measured on screenshots), not 1 unit.
    lw = max(1, round(1.6 * scale))
    for op, color in wire_ops + ops:
        if op[0] == "line":
            draw.line([S(op[1]), S(op[2])], fill=color, width=lw)
        elif op[0] == "current":
            a, b = S(op[1]), S(op[2])
            draw.line([a, b], fill=color, width=lw)
            dx, dy = b[0] - a[0], b[1] - a[1]
            norm = math.hypot(dx, dy) or 1
            head = 7 * scale
            perp = (-dy / norm * head * 0.4, dx / norm * head * 0.4)
            tip = (b[0] - dx / norm * head, b[1] - dy / norm * head)
            draw.line([b, (tip[0] + perp[0], tip[1] + perp[1])], fill=color, width=lw)
            draw.line([b, (tip[0] - perp[0], tip[1] - perp[1])], fill=color, width=lw)
        elif op[0] == "poly":
            pts = [S(p) for p in op[1]]
            # The fill decision was made in _expand_shape: small
            # closed triangles and diode-symbol triangles (Diode.root
            # 8x16, D45 12x12) are filled; other closed triangles
            # (the Jnpc clock symbol, same 8x16 geometry) and larger
            # closed polygons (Input/Output ports, Arrow3) stay
            # outline-only, as in GUI screenshots.
            if len(op) > 3 and op[3]:
                draw.polygon(pts, fill=color, outline=color, width=lw)
            elif op[2] and len(pts) > 2:
                draw.polygon(pts, outline=color, width=lw)
            else:
                draw.line(pts, fill=color, width=lw, joint="curve")
        elif op[0] == "ellipse":
            # GUI fills small ellipses (pin bubbles / dots, <=8 units
            # in both dimensions, e.g. Bubble2 Ellipse=-4,-4,4,4):
            # they render as solid dots, while larger ellipses
            # (source circles etc.) stay outline-only.
            if max(abs(op[1][2] - op[1][0]), abs(op[1][3] - op[1][1])) <= 8:
                draw.ellipse([S((op[1][0], op[1][1])), S((op[1][2], op[1][3]))],
                             outline=color, fill=color, width=lw)
            else:
                draw.ellipse([S((op[1][0], op[1][1])), S((op[1][2], op[1][3]))], outline=color, width=lw)
        elif op[0] == "rect":
            draw.rectangle([S((op[1][0], op[1][1])), S((op[1][2], op[1][3]))], outline=color, width=lw)
        elif op[0] == "meter":
            # Static Animated Meter body, after the GUI screenshot
            # (past4 lab_1/circuit1-1, cropped): grey box (FColor),
            # white-framed black display with seven-segment red
            # digits (only when a value is supplied), unit letter
            # centred under the display, and the Digital/Analog +
            # Volts/Amps selectors, the attr-selected one bold.
            # The blue Current arrow and the "+" at the Plus pin are
            # drawn by the caller / here, as in the GUI.
            x1, y1, x2, y2 = op[1]
            border = op[2] if len(op) > 2 else (0, 0, 0)
            fill = op[3] if len(op) > 3 else (228, 228, 228)
            meta = op[4] if len(op) > 4 else {}
            draw.rectangle([S((x1, y1)), S((x2, y2))], fill=fill, outline=border, width=lw)
            # Measured on the GUI screenshot (zoom 1.75): display
            # black rect 9..50 units below the box top, white frame
            # 4..55, grey lower area 55..112 for V + selectors.
            draw.rectangle([S((x1 + 5, y1 + 4)), S((x2 - 5, y1 + 55))],
                           fill=(255, 255, 255), outline=border, width=max(1, scale))
            disp = (x1 + 10, y1 + 9, x2 - 10, y1 + 50)
            draw.rectangle([S((disp[0], disp[1])), S((disp[2], disp[3]))], fill=(0, 0, 0))
            if meta.get("value"):
                _draw_seven_seg(draw, S, disp, str(meta["value"]), scale)
            unit = (meta.get("unit") or "").lower()
            unit_letter = "V" if unit.startswith("volt") or unit == "v" else \
                "A" if unit.startswith("amp") or unit == "a" else ""
            if unit_letter:
                draw.text(S(((disp[0] + disp[2]) / 2, y1 + 72)), unit_letter,
                          font=_font(max(11, round(13 * scale))), fill=(0, 0, 0),
                          anchor="ma")
            if meta.get("plus"):
                draw.text(S((meta["plus"][0] - 2, meta["plus"][1] - 14)), "+",
                          font=_font(max(11, round(11 * scale))), fill=(0, 0, 0),
                          anchor="mm")
            sel_digital = (meta.get("digital") or "").lower().startswith("digital")
            sel_volts = unit.startswith("volt") or unit == "v"
            for label, selected, pos in (
                    ("Digital", sel_digital, (x1 + 8, y2 - 35)),
                    ("Analog", not sel_digital, (x1 + 8, y2 - 19)),
                    ("Volts", sel_volts, (x2 - 42, y2 - 35)),
                    ("Amps", not sel_volts, (x2 - 42, y2 - 19))):
                draw.text(S(pos), label,
                          font=_font(max(11, round(13 * scale)), style=2 if selected else 0),
                          fill=(0, 0, 0))
    for x, y in junction_points:
        cx, cy = S((x, y))
        # GUI dot diameter 12-13 screen px at zoom 1.875 = 6.7 units.
        r = max(2, 3.4 * scale)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=junction_color)
    # Node numbers as in the GUI (measured on GUI screenshots:
    # 24x26 screen px at zoom 1.875 = 12.8x13.9 schematic units,
    # thin magenta outline, digit in Arial Height=-11).
    node_font = _font(11 * scale if scale >= 2 else 11)
    for number, (x, y) in node_markers:
        cx, cy = S((x, y))
        rx, ry = 6.4 * scale, 6.95 * scale
        try:
            bbox = draw.textbbox((0, 0), number, font=node_font)
            rx = max(rx, (bbox[2] - bbox[0]) / 2 + 2 * scale)
        except Exception:  # noqa: BLE001 - keep default box
            bbox = None
        draw.rounded_rectangle([cx - rx, cy - ry, cx + rx, cy + ry],
                               radius=int(min(rx, ry) * 0.45), fill="white",
                               outline=node_color, width=max(1, scale))
        if bbox is not None:
            draw.text((cx - (bbox[2] - bbox[0]) / 2, cy - (bbox[3] - bbox[1]) / 2 - bbox[1]),
                      number, fill=node_color, font=node_font)
        else:
            draw.text((cx - 3 * scale, cy - 5 * scale), number,
                      fill=node_color, font=node_font)
    # Dynamic DC current boxes (blue outline/text on white, like the
    # node boxes but in the component colour).
    for value_text, (x, y) in current_boxes:
        cx, cy = S((x, y))
        rx, ry = max(6.4 * scale, 20 * scale), 6.95 * scale
        try:
            bbox = draw.textbbox((0, 0), value_text, font=node_font)
            rx = max(rx, (bbox[2] - bbox[0]) / 2 + 2 * scale)
        except Exception:  # noqa: BLE001 - keep default box
            bbox = None
        draw.rounded_rectangle([cx - rx, cy - ry, cx + rx, cy + ry],
                               radius=int(min(rx, ry) * 0.45), fill="white",
                               outline=comp_color, width=max(1, scale))
        if bbox is not None:
            draw.text((cx - (bbox[2] - bbox[0]) / 2, cy - (bbox[3] - bbox[1]) / 2 - bbox[1]),
                      value_text, fill=comp_color, font=node_font)
        else:
            draw.text((cx - 3 * scale, cy - 5 * scale), value_text,
                      fill=comp_color, font=node_font)
    # Pin names inside flip-flop boxes: Pin Connection Height=-10.
    # pin_texts anchors are baselines (see collection above).
    if pin_texts:
        pin_font = _font(10 * scale if scale >= 2 else 10)
        for name, (x, y) in pin_texts:
            try:
                draw.text(S((x, y)), name, fill=pin_color, font=pin_font, anchor="ls")
            except (TypeError, ValueError):
                draw.text(S((x, y - 10)), name, fill=pin_color, font=pin_font)
    # Attribute/Grid text: Height=-12 in the [Page] settings, i.e.
    # an em of ~12 schematic units (measured on GUI screenshots);
    # shape Text uses the height from its TextInfo line.
    for text, (x, y), color, size, style in texts:
        font_size = max(1, int(round(size * scale))) if scale >= 2 else max(1, int(round(size)))
        pos = S((x, y))
        draw.text(pos, text, fill=color, font=_font(font_size, style))
        if style & 1:  # underline: line under the drawn text
            try:
                bb = draw.textbbox(pos, text, font=_font(font_size, style))
                draw.line([(bb[0], bb[3] + 1), (bb[2], bb[3] + 1)], fill=color, width=1)
            except Exception:
                pass
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), {
        "components": len(circuit["components"]),
        "wires": len(circuit["wires"]),
        "size": [img.size[0], img.size[1]],
        "warnings": warnings,
        "node_markers": node_markers,
        "current_boxes": current_boxes,
    }
