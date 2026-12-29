"""Render a Micro-Cap schematic (.cir) to a PNG image.

Batch ``/ic`` (circuit image) hangs in non-interactive ``mc12 @batch``
mode on this install, and there is no other GUI-free export, so the
image is drawn from the file itself: [shapedef] primitives (Line,
PolyLine, Arc, Ellipse, Rectangle, Root, Current) are transformed
with the same Rot transforms as pin positions, wires are drawn as
[Wire] segments, and Style=8192 attributes plus [Grid Text] labels
are drawn at their ON/Px positions.  This is a faithful schematic
drawing for protocol reports, not a GUI screenshot: no Dynamic DC
annotations (node voltages/currents) are baked in — pass ``labels``
to add them from a numeric run.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from .cirfile import split_sections, _kv
from .schematic import ROT_TRANSFORMS

_INK = (0, 0, 128)      # components (blue, as in generated .cir [Page])
_WIRE = (0, 0, 0)
_LABEL = (0, 0, 0)
_GRID = (0, 128, 0)


def _nums(s: str) -> list[float]:
    return [float(t) for t in s.split(",") if t.strip() != ""]


def _parse_shapedefs(text: str) -> dict[str, list[tuple[str, object]]]:
    """name -> ordered primitives.

    Primitive tuples: ("line", p1, p2), ("poly", [pts], closed),
    ("ellipse", bbox), ("rect", bbox), ("arc", bbox, p1, p2),
    ("root", name, dx, dy), ("current", p1, p2), ("text", s, x, y).
    """
    out: dict[str, list[tuple[str, object]]] = {}
    for name, lines in split_sections(text):
        if name != "shapedef":
            continue
        kv = _kv(lines)
        shape_name = kv.get("Name")
        if not shape_name:
            continue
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
                elif key == "Current":
                    n = _nums(val)
                    if len(n) >= 4:
                        prims.append(("current", (n[0], n[1]), (n[2], n[3])))
                elif key == "Root":
                    m = re.match(r'"([^"]+)"\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)', val)
                    if m:
                        prims.append(("root", m.group(1), float(m.group(2)), float(m.group(3))))
                elif key == "Text":
                    m = re.match(r'"([^"]*)"\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)', val)
                    if m:
                        prims.append(("text", m.group(1), float(m.group(2)), float(m.group(3))))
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
            comp: dict = {"name": kv.get("Name"), "px": kv.get("Px"), "rot": kv.get("Rot", "0")}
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
            raw = kv.get("Pxs") or kv.get("Grids") or ""
            try:
                n = [int(v) for v in raw.split(",") if v.strip()]
            except ValueError:
                n = []
            if len(n) >= 4:
                wires.append(((n[0], n[1]), (n[2], n[3])))
        elif name == "Grid Text":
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


def _arc_points(bbox, p1, p2, steps: int = 20) -> list[tuple[float, float]]:
    """Sample the ellipse between p1 and p2 along the shorter arc."""
    x1, y1, x2, y2 = bbox
    cx, cy, rx, ry = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) / 2, (y2 - y1) / 2
    if rx == 0 or ry == 0:
        return [p1, p2]
    a1 = math.atan2((p1[1] - cy) / ry, (p1[0] - cx) / rx)
    a2 = math.atan2((p2[1] - cy) / ry, (p2[0] - cx) / rx)
    delta = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
    return [(cx + rx * math.cos(a1 + delta * t / steps),
             cy + ry * math.sin(a1 + delta * t / steps))
            for t in range(steps + 1)]


def _expand_shape(prims, shapes, rot, offset, seen):
    """Yield absolute (pre-Px) draw ops for a shape, following Root."""
    for prim in prims:
        kind = prim[0]
        if kind == "root":
            _, sub_name, dx, dy = prim
            if sub_name in seen or sub_name not in shapes:
                continue
            yield from _expand_shape(shapes[sub_name], shapes, rot,
                                     (offset[0] + dx, offset[1] + dy), seen | {sub_name})
            continue
        if kind == "line":
            yield ("line", _xform((prim[1][0] + offset[0], prim[1][1] + offset[1]), rot),
                   _xform((prim[2][0] + offset[0], prim[2][1] + offset[1]), rot))
        elif kind == "current":
            yield ("current", _xform((prim[1][0] + offset[0], prim[1][1] + offset[1]), rot),
                   _xform((prim[2][0] + offset[0], prim[2][1] + offset[1]), rot))
        elif kind == "poly":
            yield ("poly", [_xform((p[0] + offset[0], p[1] + offset[1]), rot) for p in prim[1]], prim[2])
        elif kind in ("ellipse", "rect"):
            x1, y1, x2, y2 = prim[1]
            a = _xform((x1 + offset[0], y1 + offset[1]), rot)
            b = _xform((x2 + offset[0], y2 + offset[1]), rot)
            yield (kind, (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        elif kind == "arc":
            # Sample in local coords, then transform each point.
            pts = _arc_points(prim[1], prim[2], prim[3])
            yield ("poly", [_xform((p[0] + offset[0], p[1] + offset[1]), rot) for p in pts], False)
        elif kind == "text":
            yield ("text", prim[1], _xform((prim[2] + offset[0], prim[3] + offset[1]), rot))


def _shift_op(op, px):
    """Translate a local shape op by component origin *px*."""
    kind = op[0]
    if kind in ("line", "current"):
        return (kind, (op[1][0] + px[0], op[1][1] + px[1]),
                (op[2][0] + px[0], op[2][1] + px[1]))
    if kind == "poly":
        return (kind, [(p[0] + px[0], p[1] + px[1]) for p in op[1]], op[2])
    if kind in ("ellipse", "rect"):
        return (kind, (op[1][0] + px[0], op[1][1] + px[1],
                       op[1][2] + px[0], op[1][3] + px[1]))
    return op


def _font(size: int):
    from PIL import ImageFont
    for candidate in (r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\Verdana.ttf",
                      "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                pass
    return ImageFont.load_default()


def render_schematic(text: str, *, scale: int = 2,
                     labels: list[dict] | None = None) -> tuple[bytes, dict]:
    """Render .cir *text* to PNG bytes. Returns (png_bytes, info)."""
    from PIL import Image, ImageDraw

    shapes = _parse_shapedefs(text)
    circuit = _parse_circuit(text)
    compdefs = {}
    for name, lines in split_sections(text):
        if name == "compdef":
            kv = _kv(lines)
            if kv.get("Name"):
                compdefs[kv["Name"]] = kv.get("Shape", "")

    # Collect draw ops in schematic px coordinates.
    ops: list[tuple] = []        # (kind, geometry, color)
    texts: list[tuple[str, tuple[float, float], tuple]] = []
    warnings: list[str] = []
    for comp in circuit["components"]:
        try:
            px = tuple(int(v) for v in comp["px"].split(",")[:2])
            rot = int(comp.get("rot") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
        shape_name = compdefs.get(comp.get("name") or "")
        if shape_name and shape_name in shapes:
            for op in _expand_shape(shapes[shape_name], shapes, rot, (0, 0), set()):
                if op[0] == "text":
                    texts.append((op[1], (px[0] + op[2][0], px[1] + op[2][1]), _INK))
                else:
                    ops.append((_shift_op(op, px), _INK))
        else:
            warnings.append(f"no shapedef for {comp.get('name')!r} (part "
                            f"{(comp.get('attrs') or [{}])[0].get('value') if comp.get('attrs') else '?'})")
            ops.append((("rect", (px[0] - 24, px[1] - 24, px[0] + 24, px[1] + 24)), _INK))
        for attr in comp.get("attrs", []):
            if attr["visible"] and attr["value"]:
                texts.append((attr["value"], (px[0] + attr["on"][0], px[1] + attr["on"][1]), _LABEL))
    for a, b in circuit["wires"]:
        ops.append((("line", a, b), _WIRE))
    for gt in circuit["grid_texts"]:
        texts.append((gt["text"], gt["px"], _GRID))
    for lab in labels or []:
        try:
            texts.append((str(lab["text"]), (int(lab["px"][0]), int(lab["px"][1])), _LABEL))
        except (KeyError, TypeError, ValueError):
            warnings.append(f"bad label {lab!r}")

    # Bounding box.
    xs: list[float] = []
    ys: list[float] = []
    def _collect(pt):
        xs.append(pt[0]); ys.append(pt[1])
    for op, _color in ops:
        if op[0] == "line" or op[0] == "current":
            _collect(op[1]); _collect(op[2])
        elif op[0] == "poly":
            for p in op[1]:
                _collect(p)
        elif op[0] in ("ellipse", "rect"):
            _collect((op[1][0], op[1][1])); _collect((op[1][2], op[1][3]))
    for _t, (x, y), _c in texts:
        xs += [x, x + 40]; ys += [y, y + 20]
    if not xs:
        raise ValueError("schematic has no drawable content")
    pad = 40
    x0, y0 = min(xs) - pad, min(ys) - pad
    w, h = max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad
    img = Image.new("RGB", (max(1, int(w * scale)), max(1, int(h * scale))), "white")
    draw = ImageDraw.Draw(img)
    def S(pt):
        return ((pt[0] - x0) * scale, (pt[1] - y0) * scale)
    for op, color in ops:
        if op[0] == "line":
            draw.line([S(op[1]), S(op[2])], fill=color, width=max(1, scale))
        elif op[0] == "current":
            a, b = S(op[1]), S(op[2])
            draw.line([a, b], fill=color, width=max(1, scale))
            dx, dy = b[0] - a[0], b[1] - a[1]
            norm = math.hypot(dx, dy) or 1
            head = 7 * scale
            perp = (-dy / norm * head * 0.4, dx / norm * head * 0.4)
            tip = (b[0] - dx / norm * head, b[1] - dy / norm * head)
            draw.line([b, (tip[0] + perp[0], tip[1] + perp[1])], fill=color, width=max(1, scale))
            draw.line([b, (tip[0] - perp[0], tip[1] - perp[1])], fill=color, width=max(1, scale))
        elif op[0] == "poly":
            pts = [S(p) for p in op[1]]
            if op[2] and len(pts) > 2:
                draw.polygon(pts, outline=color, width=max(1, scale))
            else:
                draw.line(pts, fill=color, width=max(1, scale), joint="curve")
        elif op[0] == "ellipse":
            draw.ellipse([S((op[1][0], op[1][1])), S((op[1][2], op[1][3]))], outline=color, width=max(1, scale))
        elif op[0] == "rect":
            draw.rectangle([S((op[1][0], op[1][1])), S((op[1][2], op[1][3]))], outline=color, width=max(1, scale))
    font = _font(16 * scale if scale >= 2 else 16)
    for text, (x, y), color in texts:
        draw.text(S((x, y)), text, fill=color, font=font)
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), {
        "components": len(circuit["components"]),
        "wires": len(circuit["wires"]),
        "size": [img.size[0], img.size[1]],
        "warnings": warnings,
    }
