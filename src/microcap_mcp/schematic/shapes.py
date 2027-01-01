"""shapedef parsing and expansion for schematic rendering.

Pure geometry: parse [shapedef] sections into primitives, then expand
Root= sub-shapes into absolute draw ops.  Drawing itself lives in
render.py.
"""

from __future__ import annotations

import math
import re

from ..core.cirfile import split_sections, _kv
from .schematic import ROT_TRANSFORMS


# Leaf shapedefs whose PolyClosed triangle is a diode symbol: the GUI
# fills it (Diode.root 8x16, D45 12x12, DIAC/Triac).  The same 8x16
# geometry is the hollow clock triangle of Jnpc, so size alone
# cannot decide -- the shape that defined the poly must be tracked.
_DIODE_TRIANGLE_SHAPES = {"Diode", "Diode.root", "D45", "DIAC", "Triac"}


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

