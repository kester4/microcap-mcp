"""Generate a Micro-Cap schematic (.cir) from a chain specification.

Verified layout rules (Micro-Cap 12, Rot=0, 48 px two-terminal
shapes): a wire whose endpoint is at a component's ``Px`` touches
that pin, and a wire endpoint at ``Px+48`` touches the far pin.
Components are therefore placed on a horizontal chain with 16 px
gaps, connected by gap wires.  A source's origin pin is its
ground-side pin, so the source origin is grounded with a vertical
wire.  A shunt (last) component is grounded through its far pin.
Multi-pin parts (BJT, MOSFET, opamps, ...) have their pin geometry
embedded in shape files, so they are placed without auto-wires and
reported as ``experimental``.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import catalog, primitives
from ..core import cirfile
from ..core.config import MicroCapInstall

# schematic name -> (attribute key, SPICE kind)
TWO_TERMINAL = {
    "Resistor": "RESISTANCE",
    "Capacitor": "CAPACITANCE",
    "Inductor": "INDUCTANCE",
    "Diode": None,
    "Zener": None,
    "Battery": "VALUE",
    "Sine Source": "MODEL",
    "Pulse Source": "MODEL",
    "Voltage Source": "VALUE",
    "Current Source": "VALUE",
    "Switch": "VALUE",  # 4-pin; chain uses the output pair (origin/+48 px)
}
# Schematic names whose "value" item field maps to an attribute other
# than the two-terminal keys above.  Verified against [Comp] blocks in
# C:\MC12\DATA examples (SYSTEM1, F2, ...).
VALUE_ATTR = {
    # Dependent sources: VALUE is the gain / transfer expression.
    "VofV": "VALUE", "IofV": "VALUE", "VofI": "VALUE", "IofI": "VALUE",
    "EVOFV": "VALUE", "GIOFV": "VALUE", "HVOFI": "VALUE", "FIOFI": "VALUE",
    # Function sources: VALUE is the expression (NTVofV uses TABLE).
    # (Names are the Standard.cmp ones: NTIofI/NTIofV/NTVofI/NTVofV;
    # the old LFlofl-style spellings are kept as harmless aliases.)
    "NFV": "VALUE", "NFI": "VALUE", "NTIofI": "VALUE",
    "NTIofV": "VALUE", "NTVofI": "VALUE", "NTVofV": "VALUE",
    "NTlofl": "VALUE", "NTlofV": "VALUE", "NTVofl": "VALUE",
    # Laplace sources: LAPLACE is the transfer function.
    "LFIofI": "LAPLACE", "LFIofV": "LAPLACE", "LFVofI": "LAPLACE",
    "LFVofV": "LAPLACE", "LTIofI": "LAPLACE", "LTIofV": "LAPLACE",
    "LTVofI": "LAPLACE", "LTVofV": "LAPLACE",
    "LFlofl": "LAPLACE", "LFlovV": "LAPLACE", "LFVofl": "LAPLACE",
    # Z-transform sources: ZEXP is the Z expression.
    "ZIofI": "ZEXP", "ZIofV": "ZEXP", "ZVofI": "ZEXP", "ZVofV": "ZEXP",
    # Remaining waveform / passive sources.
    "ISource": "VALUE", "Transformer": "VALUE",
    "Fixed Analog": "VALUE", "Fixed Digital": "VALUE",
    "Current Meter": "VALUE",
}
# Free-builder item keys -> [Attr] key, for multi-attribute parts
# (macros, function/Laplace/Z sources, TLine, K, ...).
EXTRA_ATTRS = {
    "file": "FILE", "params": None,  # params: dict -> Param:<key>
    "table": "TABLE", "laplace": "LAPLACE", "zexp": "ZEXP",
    "clock_frequency": "CLOCK FREQUENCY", "freq": "FREQ",
    "expression": "EXPRESSION", "channel": "CHANNEL",
    "scale": "SCALE", "inductors": "INDUCTORS",
    "coupling": "COUPLING", "pcb": "PCB",
    "number_of_datapoints": "NUMBER_OF_DATAPOINTS",
}


def _value_key(name: str) -> str | None:
    return TWO_TERMINAL.get(name) or VALUE_ATTR.get(name)


def _extra_attrs(item: dict) -> list[tuple[str, str]]:
    """Translate free-builder extras (file/params/table/...) to attrs."""
    out: list[tuple[str, str]] = []
    for key, attr_key in EXTRA_ATTRS.items():
        if key not in item or item[key] is None:
            continue
        if key == "params":
            for pname, pvalue in item["params"].items():
                out.append((f"Param:{pname}", str(pvalue)))
        elif attr_key:
            out.append((attr_key, str(item[key])))
    return out
SHAPE_LEN = 48
GAP = 16
PIN_SCALE = 8  # compdef Pin x,y units -> pixels (6 units = 48 px)

# Rot -> transform of a compdef Pin (x, y) offset.  Rot 0..3 are
# rotations (0 identity, 1 = 90 deg CW, 2 = 180, 3 = 270 CW);
# Rot 4..7 are reflections (4 flip y, 5 anti-diagonal, 6 flip x,
# 7 main diagonal).  Verified against wire endpoints in hand-built
# .cir files for NPN, Opamp, JKFF, Nand2, Stim1, Pullup, DClock.
ROT_TRANSFORMS = {
    0: lambda x, y: (x, y),
    1: lambda x, y: (-y, x),
    2: lambda x, y: (-x, -y),
    3: lambda x, y: (y, -x),
    4: lambda x, y: (x, -y),
    5: lambda x, y: (-y, -x),
    6: lambda x, y: (-x, y),
    7: lambda x, y: (y, x),
}


def parse_compdef_pins(template_text: str, name: str) -> list[tuple[str, int, int]]:
    """Return [(pin_name, x, y)] from a [compdef] block (Pin= lines).

    The first two numeric tokens after the quoted name are the pin
    coordinates; a leading bare ``d`` token (digital pin marker,
    e.g. ``Pin="Out",d,9,0``) is skipped.
    """
    m = re.search(
        r"\[compdef\]\nName=" + re.escape(name) + r"\n.*?(?=\n\[compdef\]|\n\[Circuit\]|\Z)",
        template_text, re.S,
    )
    if not m:
        return []
    pins: list[tuple[str, int, int]] = []
    for pm in re.finditer(r'Pin="([^"]+)",([^\n]*)', m.group(0)):
        tokens = [t.strip() for t in pm.group(2).split(",")]
        nums = [t for t in tokens if re.fullmatch(r"-?\d+", t)]
        if len(nums) >= 2:
            pins.append((pm.group(1), int(nums[0]), int(nums[1])))
    return pins


def pin_position(px: tuple[int, int], rot: int, pin_xy: tuple[int, int]) -> tuple[int, int]:
    """Absolute pixel position of a pin at compdef offset *pin_xy*."""
    transform = ROT_TRANSFORMS.get(rot % 8, ROT_TRANSFORMS[0])
    dx, dy = transform(pin_xy[0], pin_xy[1])
    return (px[0] + PIN_SCALE * dx, px[1] + PIN_SCALE * dy)


def pin_positions(template_text: str, name: str, px: tuple[int, int], rot: int = 0) -> dict[str, tuple[int, int]]:
    """{pin_name: (x, y)} for a component placed at *px* with *rot*."""
    return {pin: pin_position(px, rot, (x, y))
            for pin, x, y in parse_compdef_pins(template_text, name)}


def _numeric_attr(item: dict, key: str) -> str:
    """Numeric digital attribute (e.g. MNTYMXDLY, IO_LEVEL, default 0).

    Non-numeric values (a common slip: passing the timing/io model
    name here) are meaningless to Micro-Cap, so fall back to 0.
    """
    value = str(item.get(key, "0"))
    return value if re.fullmatch(r"[+-]?[\d.]+", value) else "0"


def _digital_attrs(item: dict) -> list[tuple[str, str]]:
    """Standard digital-component attributes (as in hand-built files).

    Pullup is a power rail, not a gate: hand-built files give it only
    I/O MODEL / IO_LEVEL / POWER NODE / GROUND NODE.
    """
    if item.get("name") in ("Pullup", "Pulldown"):
        return [
            ("I/O MODEL", item.get("io_model", "IO_STD")),
            ("IO_LEVEL", _numeric_attr(item, "io_level")),
            ("POWER NODE", "$G_DPWR"),
            ("GROUND NODE", "$G_DGND"),
        ]
    if item.get("name", "").startswith(("Stim", "FStim")):
        # Stimulus sources are digital sources, not gates: hand-built
        # files give them I/O MODEL / TIMESTEP / IO_LEVEL / POWER /
        # GROUND, plus FORMAT and COMMAND (via "attrs" for Stim*).
        return [
            ("I/O MODEL", item.get("io_model", "IO_STD")),
            ("TIMESTEP", _numeric_attr(item, "timestep")),
            ("IO_LEVEL", _numeric_attr(item, "io_level")),
            ("POWER NODE", "$G_DPWR"),
            ("GROUND NODE", "$G_DGND"),
        ]
    if item.get("name") == "Fixed Digital":
        return [
            ("I/O MODEL", item.get("io_model", "IO_STD")),
            ("IO_LEVEL", _numeric_attr(item, "io_level")),
            ("POWER NODE", "$G_DPWR"),
            ("GROUND NODE", "$G_DGND"),
        ]
    return [
        ("TIMING MODEL", item.get("timing_model", "D0_GATE")),
        ("I/O MODEL", item.get("io_model", "IO_STD")),
        ("MNTYMXDLY", _numeric_attr(item, "mntymxdly")),
        ("IO_LEVEL", _numeric_attr(item, "io_level")),
        ("POWER NODE", "$G_DPWR"),
        ("GROUND NODE", "$G_DGND"),
    ]


# Compdefs/shapedefs that exist in hand-built files but in no
# C:\MC12\DATA example, so template injection cannot find them.
# Pullup's single pin "Digital" sits at (0, 5) grid units (+40 px
# in y at Rot 0); wires must land on that pin, not on Px.
BUILTIN_COMPDEFS: dict[str, tuple[str, str]] = {
    "Pullup": (
        "[compdef]\n"
        "Name=Pullup\n"
        "Definition=PULLUP\n"
        "Shape=Pullup\n"
        "Mask=4608\n"
        "Used=6\n"
        "memo=Digital Pullup Resistor\n"
        "Label Offset=7,6,-24,4\n"
        "PinCnt=1\n"
        'Pin="Digital",0,5,5,0\n',
        "[shapedef]\n"
        "Name=Pullup\n"
        "PolyOpen=11\n"
        "PolyLine=0,0\n"
        "PolyLine=0,0\n"
        "PolyLine=0,6\n"
        "PolyLine=4,8\n"
        "PolyLine=-4,12\n"
        "PolyLine=4,16\n"
        "PolyLine=-4,20\n"
        "PolyLine=4,24\n"
        "PolyLine=-4,28\n"
        "PolyLine=0,30\n"
        "PolyLine=0,40\n"
        "Line=8,0,-8,0\n"
        "Line=-4,-8,4,-8\n"
        "Line=0,-12,0,-4\n",
    ),
    # Or4 has no compdef in C:\MC12\DATA (only in hand-built files);
    # verbatim copy of the hand-built [compdef]/[shapedef] blocks.
    "Or4": (
        "[compdef]\n"
        "Name=Or4\n"
        "Definition=OR\n"
        "Shape=Or4\n"
        "Mask=4096\n"
        "Used=1\n"
        "Data1=4\n"
        "memo=4 Input Generic OR Gate\n"
        "Label Offset=14,12,-1,14\n"
        "PinCnt=5\n"
        'Pin="In0",0,0,-7,-1\n'
        'Pin="In1",0,1,-18,8\n'
        'Pin="In2",0,3,-18,7\n'
        'Pin="In3",0,4,-7,15\n'
        'Pin="Out",6,2,-8,-2\n',
        "[shapedef]\n"
        "Name=Or4\n"
        'Root="Bigor.root",0,-8,0\n'
        "Line=0,0,10,0\n"
        "Line=0,32,10,32\n",
    ),
}


def builtin_pin_positions(name: str, px: tuple[int, int], rot: int = 0) -> dict[str, tuple[int, int]]:
    """Pin positions for a built-in compdef (e.g. Pullup), if any."""
    if name not in BUILTIN_COMPDEFS:
        return {}
    compdef_text = BUILTIN_COMPDEFS[name][0]
    return {pin: pin_position(px, rot, (x, y))
            for pin, x, y in parse_compdef_pins(compdef_text, name)}


def _find_template(install: MicroCapInstall, needed_names: list[str]) -> Path | None:
    """Find a V12 .cir in DATA whose compdefs cover the needed names.

    Templates with embedded macro sections (``Type=Macro``) are
    deprioritized: build_* replaces everything from the first
    ``[Comp]`` to ``[Schematic]``, which would delete the macro
    definition sections (e.g. BASEBAND's Section=1 DClock Stim1 +
    pin label), orphaning macro instances with
    ``Error Pin 'Out' not defined``.  Hand-built files use a single
    Main section and load macros from LIBRARY/*.mac at runtime.
    """
    if not install.data_dir:
        return None
    best: Path | None = None
    best_key: tuple[int, int] | None = None
    for p in install.data_dir.rglob("*.cir"):
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        if "Version=12" not in text[:400]:
            continue
        # Usable templates must have a component region to replace:
        # title-block-only files (e.g. 3d1.CIR) have [Circuit] and
        # [Schematic] but no [Comp]/[Wire] between them.
        circ = text.find("[Circuit]")
        if circ < 0 or text.find("[Schematic]", circ) < 0 \
                or not re.search(r"\n\[(Comp|Wire)\]\n", text[circ:]):
            continue
        have = set(re.findall(r"\[compdef\]\nName=([^\n]+)", text))
        score = len(set(needed_names) & have)
        # Prefer full coverage, then single-section templates.
        key = (score, 0 if "Type=Macro" in text else 1)
        if best_key is None or key > best_key:
            best, best_key = p, key
        if score == len(set(needed_names)) and "Type=Macro" not in text:
            return p
    return best


def _norm_freq_value(value) -> str:
    """Micro-Cap's .cir Frequency Range rejects a bare ``M`` suffix
    (``20M`` -> "high limit must be < 1e30"); ``Meg`` is accepted."""
    s = str(value)
    m = re.match(r"^([+-]?[\d.]+)[Mm]$", s)
    return f"{m.group(1)}Meg" if m else s


def _block_by_name(text: str, header: str, name: str) -> str | None:
    m = re.search(rf"\[{header}\]\nName={re.escape(name)}\n.*?(?=\n\[|\Z)", text, re.S)
    return m.group(0) if m else None


def _shape_name_of(comp_block: str) -> str | None:
    m = re.search(r"^Shape=([^\n]+)", comp_block, re.M)
    return m.group(1) if m else None


def _inject_missing_defs(src: str, needed: list[str], install: MicroCapInstall) -> str:
    """Copy [compdef]/[shapedef] blocks for names the template lacks.

    Sources, in order: DATA example .cir files (old V9 files hold
    e.g. Nand2/Nor2), then ``Standard.cmp``/``standard.shp`` (the
    GUI's own database — the only source for most red primitives:
    SMPS, three-phase transformers, AtoD/DtoA, tri-state gates),
    then the built-in Pullup/Or4 blocks.  Injecting the definitions
    into the header (before [Circuit]) lets Micro-Cap load the
    generated file.
    """
    present_comp = set(re.findall(r"\[compdef\]\nName=([^\n]+)", src))
    present_shape = set(re.findall(r"\[shapedef\]\nName=([^\n]+)", src))
    missing = [n for n in needed if n not in present_comp]
    if not missing:
        return src
    comp_blocks: dict[str, str] = {}
    shape_blocks: dict[str, str] = {}
    prim = primitives.load_primitives(install)

    def data_block(header: str, name: str) -> str | None:
        if not install.data_dir:
            return None
        for p in install.data_dir.rglob("*.cir"):
            try:
                text = p.read_text(errors="ignore").replace("\r\n", "\n")
            except OSError:
                continue
            found = _block_by_name(text, header, name)
            if found:
                return found
        return None

    def shape_from_anywhere(name: str) -> str | None:
        if name in present_shape or name in shape_blocks:
            return None
        # standard.shp is the GUI's own database and covers every
        # red primitive; DATA examples are the fallback.
        found = prim.shape_block(name)
        if found:
            return found
        return data_block("shapedef", name)

    for name in missing:
        block = prim.compdef_block(name)
        if not block and install.data_dir:
            block = data_block("compdef", name)
        if block:
            comp_blocks[name] = block
        if name not in comp_blocks and name in BUILTIN_COMPDEFS:
            comp_blocks[name], shape_blocks[name] = BUILTIN_COMPDEFS[name]
    for block in comp_blocks.values():
        shape = _shape_name_of(block)
        if shape and shape not in present_shape and shape not in shape_blocks:
            found = shape_from_anywhere(shape)
            if found:
                shape_blocks[shape] = found
    # follow all Root= references of collected shapes (a shape may
    # reference several sub-shapes, e.g. NFV: TextN.Root + TextF.Root)
    queue = list(shape_blocks)
    while queue:
        block = shape_blocks[queue.pop()]
        for root in re.finditer(r'^Root="([^"]+)"', block, re.M):
            sub = root.group(1)
            if sub not in present_shape and sub not in shape_blocks:
                found = shape_from_anywhere(sub)
                if found:
                    shape_blocks[sub] = found
                    queue.append(sub)
    if not comp_blocks:
        return src
    insert = "".join(b.rstrip() + "\n\n" for b in
                     list(shape_blocks.values()) + list(comp_blocks.values()))
    idx = src.find("[Circuit]")
    if idx < 0:
        return src
    return src[:idx] + insert + src[idx:]


def _is_source_model_line(line: str) -> bool:
    """True for .MODEL lines defining a source waveform (SIN/PULSE).

    Source models carry the user-intended waveform parameters
    (A/F, period, ...); the library default for a name like 60HZ is
    only a placeholder, so a custom definition must override it.
    Device models (NPN, D, ...) are different: inlining a text .lib
    copy would override the binary library's parameters.
    """
    return bool(re.match(
        r"\s*\.MODEL\s+\S+(?:\s+AKO:\S+)?\s+(?:SIN|PULSE|PUL)\b", line, re.I))


def _filter_binary_models(model_lines: list[str] | None,
                          install: MicroCapInstall) -> tuple[list[str] | None, list[str]]:
    """Drop .MODEL lines whose name lives in a binary (.lbr) library.

    In a .cir, a MODEL attribute alone resolves against the binary
    libraries (e.g. 2N2222, LF155A).  Inlining a .MODEL copied from a
    text .lib (e.g. cs.lib 2N2222, IS=2.2f) overrides it with
    different parameters.  Custom models ($GENERIC) are kept, and
    SIN/PULSE source models are always kept even when their name
    (e.g. 60HZ) exists in a binary library, because the custom
    A/F parameters are the point of the line.
    """
    if not model_lines:
        return model_lines, []
    kept, dropped = [], []
    for line in model_lines:
        m = re.match(r"\s*\.MODEL\s+(\S+)", line, re.I)
        # Drop only .MODEL lines copied from a *text* library (they
        # would override the binary library's parameters).  A byte
        # search of .lbr files is not enough: short names like
        # "Generic" appear in binary libraries as part of $GENERIC
        # etc., yet a user-defined .MODEL Generic must be kept.
        # Names starting with $ are custom by definition.
        drop = False
        if m and not _is_source_model_line(line) and not m.group(1).startswith("$"):
            hits = catalog.search_models(install, m.group(1), limit=5)
            drop = any(h.get("kind") for h in hits)
        (dropped if drop else kept).append(line)
    return (kept or None), dropped


def _strip_template_junk(text: str) -> str:
    """Remove decorative [Object] (rectangles/title block) and
    [Grid Text] blocks inherited from the template file."""
    text = re.sub(r"\n\[Object\]\n.*?(?=\n\[|\Z)", "", text, flags=re.S)
    text = re.sub(r"\n\[Grid Text\]\n.*?(?=\n\[|\Z)", "", text, flags=re.S)
    return text


def find_template_with_pins(install: MicroCapInstall, name: str) -> Path | None:
    """First .cir in DATA whose [compdef] *name* has Pin= entries.

    Any Micro-Cap version is accepted: compdef Pin geometry is
    identical across versions (the digital examples in DATA are V9).
    """
    if not install.data_dir:
        return None
    for p in install.data_dir.rglob("*.cir"):
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        if parse_compdef_pins(text, name):
            return p
    return None


def lookup_pin_positions(install: MicroCapInstall, name: str,
                         px: tuple[int, int], rot: int = 0) -> dict[str, tuple[int, int]] | None:
    """Pin positions from built-ins, Standard.cmp, then DATA examples.

    Returns None when no source has Pin entries for *name*.  The
    Standard.cmp path covers every red primitive (SMPS, AtoD/DtoA,
    tri-state gates, ...), which have no DATA example with pins.
    """
    builtin = builtin_pin_positions(name, px, rot)
    if builtin:
        return builtin
    prim_pins = primitives.load_primitives(install).pins(name)
    if prim_pins:
        return {pin: pin_position(px, rot, (x, y)) for pin, x, y in prim_pins}
    template = find_template_with_pins(install, name)
    if template is None:
        return None
    pins = pin_positions(template.read_text(errors="ignore"), name, px, rot)
    return pins or None


# Attributes drawn on the schematic (Style=8192): the part name and
# the primary value (resistance/capacitance/inductance, source VALUE,
# transfer function).  MODEL and PACKAGE stay in the file but hidden,
# as in hand-built .cir files (e.g. no "$GENERIC" under a diode) —
# except transistors (BJT/FET), whose model name (e.g. 2N2222) is
# drawn under the designator in GUI screenshots.
# Exception: long waveform VALUE strings (Voltage/Current Source,
# Switch, ISource) stay hidden too — hand-built .cir files place them
# far off or without Style=8192; only Battery's short VALUE is drawn.
_VISIBLE_ATTRS = {"PART", "RESISTANCE", "CAPACITANCE", "INDUCTANCE",
                  "VALUE", "LAPLACE", "ZEXP", "TABLE"}
_HIDDEN_VALUE_NAMES = {"Voltage Source", "Current Source", "Switch",
                       "ISource"}


def _label_offset(template_text: str, name: str) -> tuple[int, int] | None:
    """First two numbers of the compdef ``Label Offset`` for *name*."""
    m = re.search(
        r"\[compdef\]\nName=" + re.escape(name) + r"\n.*?(?=\n\[compdef\]|\n\[Circuit\]|\Z)",
        template_text, re.S,
    )
    if not m:
        return None
    lo = re.search(r"Label Offset=(-?\d+),(-?\d+)", m.group(0))
    return (int(lo.group(1)), int(lo.group(2))) if lo else None


def _comp_block(name: str, px: tuple[int, int], rot: int,
                attrs: list[tuple[str, str]],
                label_offset: tuple[int, int] | None = None) -> str:
    # Ground's shape extends in +x at rot 0, i.e. sideways along a
    # horizontal wire (overlapping it).  Hand-built files use rot 7,
    # which hangs the symbol down from the wire; the pin stays at Px
    # for any rot, so normalising rot 0 -> 7 is always safe.
    if name == "Ground" and rot == 0:
        rot = 7
    s = f"[Comp]\nName={name}\n"
    # Flip-flops/latches draw their pin names inside the box only
    # with this style (as in hand-built .cir files).
    if name.endswith("FF") or name in ("LATCH",):
        s += "Style=ShowPinText\n"
    s += f"Px={px[0]},{px[1]}\n"
    if rot:
        s += f"Rot={rot}\n"
    s += "\n"
    transform = ROT_TRANSFORMS.get(rot % 8, ROT_TRANSFORMS[0])
    x0, y0 = label_offset if label_offset else (0, 0)
    # Step along the screen vertical *after* rotating the base offset:
    # stepping pre-transform y would turn into a horizontal row for
    # rot 1/3, making PART and value run together ("C14u").
    bx, by = transform(x0, y0)
    step = 14
    if label_offset is not None and (name in TWO_TERMINAL
                                     or name in ("Pullup", "Pulldown")):
        # Keep labels off the drawn shape: the compdef Label Offset
        # (e.g. Resistor 18,6 / Diode 17,10) lands within the
        # zigzag/triangle once rotated (rot 1/3 -> label on the
        # zigzag, rot 2 -> label on the diode triangle, under the
        # node number).  Push the perpendicular coordinate to at
        # least 16 px from the shape axis; text starts at ON and
        # runs right, so a left-side label needs the same clearance.
        # Pullup/Pulldown shapes are vertical at rot 0/2 (unlike the
        # horizontal two-terminal shapes), so their vertical/horizontal
        # cases are swapped: rot 2 flipped the offset onto the ground
        # "+" terminal instead of beside the resistor.
        vertical = (rot % 8 in (1, 3, 5, 7)
                    if name not in ("Pullup", "Pulldown")
                    else rot % 8 in (0, 2, 4, 6))
        if vertical:  # shape axis vertical
            bx = -16 if bx < 0 else max(bx, 16)
        else:  # shape axis horizontal
            if by >= 0:
                by = max(by, 16)
            else:
                by = min(by, -16)
                # Stack away from the shape (upwards), not onto it.
                step = -14
    upper = name.upper()
    model_visible = upper in {"NPN", "PNP", "NMOS", "PMOS"} \
        or "FET" in upper or "BJT" in upper
    for idx, (key, value) in enumerate(attrs):
        ox, oy = bx, by + step * idx
        s += f"[Attr]\nON={ox},{oy},{key}\nV={value}\n"
        if (key in _VISIBLE_ATTRS
                or (key == "MODEL" and model_visible)) and not (
                key == "VALUE" and name in _HIDDEN_VALUE_NAMES):
            s += "Style=8192\n"
        s += "\n"
    return s


def _wire(a: tuple[int, int], b: tuple[int, int]) -> str:
    return f"[Wire]\nPxs={a[0]},{a[1]},{b[0]},{b[1]}\n\n"


WAVEFORM_COLORS = ["#0000FF", "#FF0000", "#008000", "#FF00FF", "#FF8000", "#00FFFF"]


def _set_waveforms(text: str, analysis: str, xexp: str, yexprs: list[str],
                   xrng: str | None = None, yrng: str | None = None) -> str:
    """Replace all [WaveForm] blocks for *analysis* with one per expression.

    The first template block is cloned for each expression (AliasID
    1..n, colors cycle blue/red/green/...), matching the multi-curve
    plots used in lab work (e.g. v(V1) + v(R1), v(out) + ph(v(out))).
    """
    pattern = re.compile(
        r"\[WaveForm\]\nAnalysis=" + re.escape(analysis) + r"\n.*?(?=\n\[|\Z)", re.S
    )
    first = pattern.search(text)
    if not first:
        return text

    def make(idx: int, yexp: str) -> str:
        body = first.group(0)
        body = re.sub(r"^AliasID=.*$", f"AliasID={idx + 1}", body, flags=re.M)
        body = re.sub(r"^XExp=.*$", f"XExp={xexp}", body, flags=re.M)
        body = re.sub(r"^YExp=.*$", f"YExp={yexp}", body, flags=re.M)
        if xrng:
            body = re.sub(r"^XRng=.*$", f"XRng={xrng}", body, flags=re.M)
        if yrng:
            body = re.sub(r"^YRng=.*$", f"YRng={yrng}", body, flags=re.M)
        color = WAVEFORM_COLORS[idx % len(WAVEFORM_COLORS)]
        body = re.sub(r"^Line Color=.*$", f"Line Color={color}", body, flags=re.M)
        body = re.sub(r"^Text Color=.*$", f"Text Color={color}", body, flags=re.M)
        return body

    blocks = "\n".join(make(i, y) for i, y in enumerate(yexprs))
    state = {"done": False}

    def repl(m: re.Match) -> str:
        if state["done"]:
            return ""
        state["done"] = True
        return blocks

    return pattern.sub(repl, text)


def _insert_stepping(text: str, stepping: dict) -> str:
    """Insert a [Stepping] block before the first [Limits]."""
    block = (
        "[Stepping]\n"
        f"Analysis={stepping.get('analysis', 'Transient')}\n"
        "Index=1\nStatus=On\n"
        f"Parameter Type={stepping.get('parameter_type', 'Component')}\n"
        f"Name={stepping['name']}\n"
        f"Param={stepping.get('param', 'value')}\n"
        f"From={stepping['from']}\n"
        f"To={stepping['to']}\n"
        f"Value={stepping.get('value', stepping['from'])}\n\n"
    )
    idx = text.find("[Limits]")
    if idx < 0:
        return text
    return text[:idx] + block + text[idx:]


def _set_limits(text: str, analysis: str, values: dict[str, str]) -> str:
    """Update key=value pairs inside the first [Limits] for *analysis*."""
    def repl_section(m: re.Match) -> str:
        body = m.group(1)
        for key, value in values.items():
            if re.search(rf"^{re.escape(key)}=.*$", body, flags=re.M):
                body = re.sub(rf"^{re.escape(key)}=.*$", f"{key}={value}", body, flags=re.M)
            else:
                # Templates often carry only a subset (e.g. DynamicDC
                # has just PlaceText); add the missing keys.
                body = body.rstrip("\n") + f"\n{key}={value}\n"
        return body
    pattern = re.compile(
        r"(\[Limits\]\nAnalysis=" + re.escape(analysis) + r"\n.*?)(?=\n\[|\Z)", re.S
    )
    return pattern.sub(repl_section, text, count=1)


def build_schematic(
    install: MicroCapInstall,
    title: str,
    chain: list[dict],
    shunts: list[dict] | None = None,
    analysis_limits: dict | None = None,
    model_lines: list[str] | None = None,
    stepping: dict | None = None,
) -> dict:
    """Build a .cir from a series chain.

    ``chain`` items: {"name": schematic name, "part": "R1",
    "value": "1k", "model": "1MHZ"}.  The first item is expected to
    be a source.  ``shunts`` items have the same shape and are placed
    under the chain, grounded through their far pin.
    """
    needed = [c["name"] for c in chain] + [s["name"] for s in (shunts or [])]
    template = _find_template(install, needed)
    if template is None:
        raise RuntimeError("no V12 .cir template found in the Micro-Cap DATA folder")
    src = _inject_missing_defs(template.read_text(errors="ignore"), needed, install)
    start = re.search(r"\n\[(Comp|Wire)\]\n", src[src.find("[Circuit]"):])
    if not start:
        raise RuntimeError(f"template {template} has no component section")
    start = src.find("[Circuit]") + start.start() + 1
    end = src.find("[Schematic]")
    if end < 0:
        raise RuntimeError(f"template {template} has no [Schematic] section")

    y = 200
    x = 100
    parts = ""
    node_x: list[int] = []  # x of each chain component origin
    prev_far: tuple[int, int] | None = None
    for item in chain:
        px = (x, y)
        node_x.append(x)
        attrs: list[tuple[str, str]] = [("PART", item["part"])]
        key = _value_key(item["name"])
        if key and item.get("value"):
            attrs.append((key, item["value"]))
        if item.get("model"):
            attrs.append(("MODEL", item["model"]))
        parts += _comp_block(item["name"], px, item.get("rot", 0), attrs,
                             _label_offset(src, item["name"]))
        # "reverse" swaps which pin the incoming/outgoing wires touch:
        # the incoming wire goes to the far pin and the outgoing wire
        # leaves from the origin pin.  Needed for diodes, whose anode
        # is the far pin (Rot does not affect pin mapping in batch mode).
        if item.get("reverse"):
            if prev_far is not None:
                parts += _wire(prev_far, (x + SHAPE_LEN, y))
            prev_far = (x, y)
        else:
            if prev_far is not None:
                parts += _wire(prev_far, px)
            prev_far = (x + SHAPE_LEN, y)
        x += SHAPE_LEN + GAP
    # ground the source origin pin (first component)
    parts += _comp_block("Ground", (node_x[0], y + 48), 0, [])
    parts += _wire((node_x[0], y), (node_x[0], y + 48))
    # ground the last chain component through its far pin
    if chain:
        parts += _comp_block("Ground", (node_x[-1] + SHAPE_LEN, y + 48), 0, [])
        parts += _wire((node_x[-1] + SHAPE_LEN, y), (node_x[-1] + SHAPE_LEN, y + 48))
    # shunts: placed below the chain at the node after each series part,
    # grounded through their far pin.  A shunt may name the chain
    # component it follows with "after" (default: its list index).
    for idx, shunt in enumerate(shunts or []):
        after = shunt.get("after", idx)
        sx = node_x[after] + SHAPE_LEN + GAP if after < len(node_x) else node_x[-1]
        attrs = [("PART", shunt["part"])]
        key = _value_key(shunt["name"])
        if key and shunt.get("value"):
            attrs.append((key, shunt["value"]))
        if shunt.get("model"):
            attrs.append(("MODEL", shunt["model"]))
        parts += _comp_block(shunt["name"], (sx, y + 64), shunt.get("rot", 0), attrs,
                             _label_offset(src, shunt["name"]))
        parts += _wire((sx, y), (sx, y + 64))
        parts += _comp_block("Ground", (sx + SHAPE_LEN, y + 112), 0, [])
        parts += _wire((sx + SHAPE_LEN, y + 64), (sx + SHAPE_LEN, y + 112))
    out = src[:start] + parts + src[end:]
    last_part = chain[-1]["part"] if chain else "R1"
    out = _strip_template_junk(out)
    model_lines, dropped = _filter_binary_models(model_lines, install)
    out = _finish(out, analysis_limits, model_lines, last_part, stepping)
    return {"text": out, "template": str(template), "chain": chain,
            "shunts": shunts or [], "dropped_model_lines": dropped}


def _normalize_page_colors(text: str) -> str:
    """Use the hand-built-file display colors in the first [Page].

    Templates often carry red attribute text (#FF0000); the user's
    own .cir files use green attribute text, blue components and
    magenta node numbers.
    """
    page = re.compile(r"(\[Page\]\nIndex=0\n.*?)(?=\n\[Page\]|\n\[Text Area\]|\Z)", re.S)
    replacements = {
        "Attribute Text": "Height=-12,FStyle=0,Color=#008000,Name=Verdana",
        "Component Color": "#0000FF",
        "Grid Text Color": "Height=-12,FStyle=0,Color=#0000FF,Name=Verdana",
        "Node Number": "Height=-11,FStyle=0,Color=#FF00FF,Name=Arial",
    }

    def repl(m: re.Match) -> str:
        body = m.group(1)
        for key, value in replacements.items():
            body = re.sub(rf"^{re.escape(key)}=.*$", f"{key}={value}", body, flags=re.M)
        return body

    return page.sub(repl, text, count=1)


def _finish(out: str, analysis_limits: dict | None, model_lines: list[str] | None,
            plot_part: str, stepping: dict | None = None) -> str:
    """Fix waveforms/limits for requested analyses and write model lines."""
    out = _normalize_page_colors(out)
    # Hand-built files show node numbers by default; templates hide them.
    out = re.sub(r"^Show Nodes=False$", "Show Nodes=True", out, flags=re.M)
    # Likewise Dynamic DC/AC annotations: render_schematic only draws
    # node-voltage / current boxes when Show Voltages / Show Current
    # are on, and templates often have them off (past4 lab_3: the
    # generated .cir rendered without any dynamic values).
    out = re.sub(r"^Show Voltages=False$", "Show Voltages=True", out, flags=re.M)
    out = re.sub(r"^Show Current=False$", "Show Current=True", out, flags=re.M)
    # Analysis window background: some templates (Counter.cir etc.)
    # set the Transient page to black (#000000), so batch /IA plots
    # come out black-backed; hand-built files use white everywhere.
    out = re.sub(r"^Graph Background=.*$", "Graph Background=#FFFFFF",
                 out, flags=re.M)
    # Fix the waveforms for each requested analysis so the batch
    # run does not abort on a stale expression from the template.
    if analysis_limits:
        if "transient" in analysis_limits:
            lim = analysis_limits["transient"]
            tstop = lim.get("tstop", lim.get("tmax", "10m"))
            out = _set_limits(out, "Transient", {
                "TMax": str(tstop),
                "TStart": str(lim.get("tstart", 0)),
                "TStep": str(lim.get("tstep", 0)),
                "NPts": str(lim.get("npts", 51)),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _set_waveforms(
                out, "Transient", "T",
                lim.get("waveforms") or [f"v({plot_part})"],
                f"{tstop},0",
                lim.get("yrng", "80,-80"),
            )
        if "ac" in analysis_limits:
            lim = analysis_limits["ac"]
            fmax, fmin = _norm_freq_value(lim.get("fmax", "100k")), _norm_freq_value(lim.get("fmin", 1))
            out = _set_limits(out, "AC", {
                "FRange": f"{fmax},{fmin}",
                "NPts": str(lim.get("npts", 101)),
                "Sweep type": str(lim.get("sweep", "Log")),
                "Temp": str(lim.get("temp", 27)),
            })
            out = _set_waveforms(
                out, "AC", "F",
                lim.get("waveforms") or [f"v({plot_part})"],
                xrng=f"{fmax},{fmin}",
                yrng=lim.get("yrng"),
            )
        if "dc" in analysis_limits:
            lim = analysis_limits["dc"]
            dc_values: dict[str, str] = {
                "I1Range": f"{lim.get('stop', 5)},{lim.get('start', 0)},{lim.get('step', 1)}",
                "NPts": str(lim.get("npts", 51)),
                "Temp": str(lim.get("temp", 27)),
            }
            # Without a sweep variable the batch run fails with
            # "Error Source not found. For Limit Field: Variable 1 Name".
            source = lim.get("source") or lim.get("variable1") or lim.get("var")
            if source:
                dc_values["I1"] = str(source)
            out = _set_limits(out, "DC", dc_values)
            out = _set_waveforms(
                out, "DC", "DCINPUT1",
                lim.get("waveforms") or [f"v({plot_part})"],
                xrng=f"{lim.get('stop', 5)},{lim.get('start', 0)}",
                yrng=lim.get("yrng"),
            )
        if "dynamicac" in analysis_limits:
            lim = analysis_limits["dynamicac"]
            out = _set_limits(out, "DynamicAC", {
                "Temp": str(lim.get("temp", 27)),
                "FreqList": str(lim.get("freq", 50)),
                "SliderPer": str(lim.get("slider_per", 10)),
                "FirstValueDisplay": str(lim.get("first_display", "Mag")),
                "SecondValueDisplay": str(lim.get("second_display", "PhaseDeg")),
            })
        if "dynamicdc" in analysis_limits:
            lim = analysis_limits["dynamicdc"]
            out = _set_limits(out, "DynamicDC", {
                "Temp": str(lim.get("temp", 27)),
                "SliderPer": str(lim.get("slider_per", 10)),
            })
    if model_lines:
        # Write model lines into the first [Text Area] (Page=1)
        def repl_text_area(m: re.Match) -> str:
            body = m.group(0)
            lines = [l for l in body.splitlines() if not l.startswith("Text=")]
            for model in model_lines:
                lines.append(f"Text={model}")
            return "\n".join(lines)
        out = re.sub(r"\[Text Area\]\nSection=0\nPage=1\n.*?(?=\n\[|\Z)", repl_text_area, out, count=1, flags=re.S)
    # Drop template [Stepping] blocks (they reference components of
    # the template circuit, e.g. THY2's RT, and abort the run).
    out = re.sub(r"\n\[Stepping\]\n.*?(?=\n\[|\Z)", "", out, flags=re.S)
    if stepping:
        out = _insert_stepping(out, stepping)
    return out


# The GUI view on open is controlled by [Page] Index=0 "Scale 3"
# (zoom; screen px per schematic unit = dpi_scale / Scale 3,
# measured from wire positions) and "SB 3=x,y" (the schematic
# coords at the drawing area's top-left corner; absent means (0,0)).
# [Schematic] Scale does not affect the view.  Only ladder values of
# Scale 3 are honoured on load (other values fall back to 1.0), so
# fits and explicit scales are snapped down to the ladder.
# dpi_scale = system DPI / 96 (1.0 at 100%, 1.25 at 125%): both the
# px-per-unit factor and the chrome offsets scale with it.
ZOOM_LADDER = (0.25, 1 / 3, 0.5, 2 / 3, 1.0, 4 / 3, 2.0, 3.0)
_CHROME_REF = 1.25  # dpi_scale at which chrome offsets were measured


def _set_view(text: str, scale3: float, sb: tuple[int, int]) -> str:
    """Set the GUI zoom/pan for the schematic page."""
    def repl(m: "re.Match[str]") -> str:
        block = m.group(1)
        block = re.sub(r"^Scale 3=[^\n]*$", f"Scale 3={scale3!r}",
                       block, count=1, flags=re.M)
        if re.search(r"^SB 3=", block, flags=re.M):
            block = re.sub(r"^SB 3=[^\n]*$", f"SB 3={sb[0]},{sb[1]}",
                           block, count=1, flags=re.M)
        else:
            block = block.replace("Scale 3=", f"SB 3={sb[0]},{sb[1]}\nScale 3=",
                                  1)
        return block

    page = re.compile(r"(\[Page\]\nIndex=0\n.*?)(?=\n\[Page\]|\n\[Text Area\]|\Z)", re.S)
    return page.sub(repl, text, count=1)


def _screen_size() -> tuple[int, int]:
    """Primary display size in physical px (Windows); fallback 2560x1440.

    GetSystemMetrics returns the DPI-scaled logical size (e.g. 1536x864
    at 125% scaling), so read dmPelsWidth/dmPelsHeight from the raw
    DEVMODE buffer of the current mode instead (offsets verified by
    dumping the mode on this machine).
    """
    try:
        import ctypes
        import struct
        buf = ctypes.create_string_buffer(256)
        if ctypes.windll.user32.EnumDisplaySettingsW(None, -1, buf):
            w, h = struct.unpack_from("<II", buf, 172)
            if w and h:
                return (w, h)
    except Exception:  # noqa: BLE001 - non-Windows / no display
        pass
    return (2560, 1440)


def _dpi_scale() -> float:
    """System display scale factor (physical / logical size).

    GetDpiForSystem / GetDpiForMonitor report 96 on this machine
    even at 125% scale, so use the ratio of the physical mode
    (EnumDisplaySettingsW) to the logical size (GetSystemMetrics):
    2560/2048 = 1.25 at 125%, 1920/1920 = 1.0 at 100%.
    Fallback 1.25.
    """
    try:
        import ctypes
        logical = int(ctypes.windll.user32.GetSystemMetrics(0))
        physical = _screen_size()[0]
        if logical and physical:
            return physical / logical
    except Exception:  # noqa: BLE001 - non-Windows / no display
        pass
    return _CHROME_REF


def _layout_bbox(components: list[dict],
                 wires: list[tuple[tuple[int, int], tuple[int, int]]],
                 annotations: list[dict] | None) -> tuple[int, int, int, int] | None:
    """Bounding box of the layout, including component extents."""
    xs: list[int] = []
    ys: list[int] = []
    for c in components:
        x, y = (int(v) for v in c["px"])
        # "extent" (half width/height in px) when the caller knows the
        # real pin/shape span; otherwise fall back to a nominal 48.
        ex, ey = c.get("extent", (48, 48))
        xs += [x - ex, x + ex]
        ys += [y - ey, y + ey]
    for a, b in wires:
        xs += [a[0], b[0]]
        ys += [a[1], b[1]]
    for a in annotations or []:
        x, y = (int(v) for v in a["px"])
        xs += [x, x + 20]
        ys += [y, y + 20]
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _view_for_bbox(bbox: tuple[int, int, int, int],
                   screen: tuple[int, int],
                   scale3: float | None = None,
                   dpi_scale: float | None = None) -> tuple[float, tuple[int, int]]:
    """(Scale 3, SB 3) that shows the bbox in the drawing area.

    Drawing area measured maximized at 1920x1080 / 125%: origin
    (253, 214), size 1637x624 (screen minus 283 / 456 px).  Both
    the px-per-unit factor and the chrome offsets scale with
    dpi_scale (1.0 at 100%, 1.25 at 125%).  The zoom is snapped
    down to ZOOM_LADDER (the only values the GUI honours) so the
    whole bbox stays visible; an explicit scale3 is snapped down
    the same way.  The pan centres the bbox in the visible
    schematic rect, clamped to >= 0.
    """
    if dpi_scale is None:
        dpi_scale = _dpi_scale()
    min_x, min_y, max_x, max_y = bbox
    width, height = max_x - min_x, max_y - min_y
    chrome = dpi_scale / _CHROME_REF
    draw_w, draw_h = screen[0] - 283 * chrome, screen[1] - 456 * chrome
    if scale3 is None:
        # Smallest ladder step whose visible rect covers the bbox.
        scale3 = ZOOM_LADDER[-1]
        for step in ZOOM_LADDER:
            visible_w = draw_w / (dpi_scale / step)
            visible_h = draw_h / (dpi_scale / step)
            if visible_w >= width and visible_h >= height:
                scale3 = step
                break
    else:
        snapped = ZOOM_LADDER[0]
        for step in ZOOM_LADDER:
            if step <= scale3:
                snapped = step
        scale3 = snapped
    k = dpi_scale / scale3
    x0 = min_x - (draw_w / k - width) / 2
    y0 = min_y - (draw_h / k - height) / 2
    return scale3, (max(0, int(round(x0))), max(0, int(round(y0))))


def _grid_text_block(annotation: dict) -> str:
    """A [Grid Text] label (e.g. "A", "B", "0") at schematic px."""
    text = str(annotation["text"]).replace('"', "'")
    x, y = (int(v) for v in annotation["px"])
    return (f'[Grid Text]\nText="{text}"\nPx={x},{y}\n'
            f'Height={annotation.get("height", -16)}\n'
            f'Color={annotation.get("color", "#008000")}\n\n')


def _wire_warnings(components, wires, src: str) -> list[str]:
    """Catch silent shorts: a wire joining both pins of a 2-pin part,
    a pin lying in the interior of a wire (unreliable connection),
    or a wire endpoint landing on no pin at all."""
    pins_by_part: dict[str, dict[str, tuple[int, int]]] = {}
    all_pins: dict[tuple[int, int], str] = {}
    for item in components:
        try:
            pins = pin_positions(src, item["name"], tuple(item["px"]),
                                 item.get("rot", 0))
        except Exception:
            continue
        if not pins:
            continue
        pins_by_part[item.get("part", item["name"])] = pins
        for pin, pos in pins.items():
            all_pins[pos] = f"{item.get('part', item['name'])}.{pin}"
    out: list[str] = []
    for a, b in wires or []:
        a, b = tuple(a), tuple(b)
        for part, pins in pins_by_part.items():
            if len(pins) == 2 and {a, b} == set(pins.values()):
                out.append(
                    f"wire {a}-{b} joins both pins of two-terminal part "
                    f"{part} (short circuit) - check pin positions")
        # (Endpoints not on a pin are legitimate elbow junctions, so
        # they are not flagged - only shorts and pin-in-interior,
        # which silently merge nets, are reported.)
        # pin in the interior of this segment (not at an endpoint)
        for pos, label in all_pins.items():
            if pos in (a, b):
                continue
            if (a[0] == b[0] and pos[0] == a[0]
                    and min(a[1], b[1]) < pos[1] < max(a[1], b[1])) or \
               (a[1] == b[1] and pos[1] == a[1]
                    and min(a[0], b[0]) < pos[0] < max(a[0], b[0])):
                out.append(
                    f"pin {label} at {pos} lies in the interior of wire "
                    f"{a}-{b}; split the wire at that point")
    return out


def build_schematic_free(
    install: MicroCapInstall,
    title: str,
    components: list[dict],
    wires: list[tuple[tuple[int, int], tuple[int, int]]],
    analysis_limits: dict | None = None,
    model_lines: list[str] | None = None,
    plot_part: str = "R1",
    stepping: dict | None = None,
    view: dict | None = None,
    annotations: list[dict] | None = None,
) -> dict:
    """Build a .cir from explicit placements.

    ``components`` items: {"name", "part", "px": (x, y), "rot": int,
    "value": ..., "model": ..., "package": ..., "attrs": [(key, value)],
    "digital": True, "timing_model": ..., "io_model": ...,
    "file": ..., "params": {key: value}, "table": ..., "laplace": ...,
    "zexp": ..., "clock_frequency": ..., "freq": ..., "expression": ...,
    "channel": ..., "scale": ..., "inductors": ..., "coupling": ...,
    "pcb": ..., "number_of_datapoints": ...} — ``rot``
    rotates the drawn shape and moves pins accordingly (see
    ``pin_positions``); the origin pin stays at ``px``.  ``digital``
    adds the standard TIMING MODEL / I/O MODEL / POWER NODE /
    GROUND NODE attribute set.  ``wires`` are segments (axis-aligned
    or diagonal) whose endpoints must land exactly on pin positions.
    ``view``: {"scale": float} sets the GUI zoom on open (stored as
    [Page] Scale 3 + SB 3 pan), or {"fit": True} (default) picks the
    zoom/pan that fits the layout; {"screen": [w, h]} overrides the
    detected display size for the fit.
    ``annotations``: [{"text": "A", "px": (x, y), ...}] free labels
    drawn as [Grid Text] (phase/terminal letters like A, B, C, 0).
    """
    needed = [c["name"] for c in components]
    warnings: list[str] = []
    # Digital timing / I/O model names shipped with MC12.  Methods
    # often print "DO_EFF"/"DO_GATE" (letter O); batch fails with
    # "Missing model statement 'DO_EFF'." - flag the typo at build
    # time instead of after a run.
    _KNOWN_TIMING = {"D0_EFF", "D0_GATE", "DSTOP", "DSTOP1",
                     "DLY_EFF", "DLY_TTL", "T1"}
    _KNOWN_IO = {"IO_STD", "IO_STM"}
    for c in components:
        tm = str(c.get("timing_model", ""))
        if tm and tm not in _KNOWN_TIMING:
            hint = f" (did you mean {tm.replace('DO_', 'D0_')}?)" \
                if tm.startswith("DO_") else ""
            warnings.append(
                f"component {c.get('part', c.get('name'))}: unknown "
                f"timing_model {tm!r}{hint}; known: "
                f"{', '.join(sorted(_KNOWN_TIMING))}")
        io = str(c.get("io_model", ""))
        if io and io not in _KNOWN_IO:
            warnings.append(
                f"component {c.get('part', c.get('name'))}: unknown "
                f"io_model {io!r}; known: {', '.join(sorted(_KNOWN_IO))}")
    template = _find_template(install, needed)
    if template is None:
        raise RuntimeError("no V12 .cir template found in the Micro-Cap DATA folder")
    src = _inject_missing_defs(template.read_text(errors="ignore"), needed, install)
    warnings.extend(_wire_warnings(components, wires, src))
    present_defs = set(re.findall(r"\[compdef\]\nName=([^\n]+)", src))
    for name in dict.fromkeys(needed):
        if name not in present_defs:
            warnings.append(
                f"component {name} has no compdef/shape in template, DATA "
                "or Standard.cmp; Micro-Cap may ignore it")
    start = re.search(r"\n\[(Comp|Wire)\]\n", src[src.find("[Circuit]"):])
    if not start:
        raise RuntimeError(f"template {template} has no component section")
    start = src.find("[Circuit]") + start.start() + 1
    end = src.find("[Schematic]")
    if end < 0:
        raise RuntimeError(f"template {template} has no [Schematic] section")

    parts = ""
    for item in components:
        px_tuple = tuple(item["px"])
        if px_tuple[0] < 100 or px_tuple[1] < 100:
            warnings.append(
                f"component {item.get('part', item.get('name'))} at "
                f"Px={px_tuple} (< 100) may trigger 'illegal coordinates'")
        attrs: list[tuple[str, str]] = []
        if item.get("part"):
            attrs.append(("PART", item["part"]))
        key = _value_key(item["name"])
        if key and item.get("value"):
            attrs.append((key, item["value"]))
        if item.get("model"):
            attrs.append(("MODEL", item["model"]))
        if item.get("package"):
            attrs.append(("PACKAGE", item["package"]))
        extra = list(item.get("attrs") or [])
        if item.get("name") == "DClock":
            # DClock is a Macro (Definition=Macro, Shape=StimClock):
            # it needs FILE=DClock and Param:ZEROWIDTH/ONEWIDTH, not the
            # plain digital attribute set.  Without FILE the batch run
            # fails with "Pin 'Out' not defined. Part: <part>".
            params = dict(item.get("params") or {})
            for key in ("zerowidth", "onewidth"):
                if item.get(key):
                    params[key.upper()] = str(item[key])
            for k, v in list(extra):
                if k.upper() in ("ZEROWIDTH", "ONEWIDTH"):
                    params[k.upper()] = v
                    extra.remove((k, v))
            if not item.get("file") and not item.get("model"):
                attrs.append(("FILE", "DClock"))
            for k, v in params.items():
                attrs.append((f"Param:{k}", str(v)))
            attrs.extend(_extra_attrs({**item, "params": {}}))
        else:
            prim = primitives.load_primitives(install)
            definition = prim.definition(item["name"])
            # Macro primitives (Definition=Macro, e.g. Abs, Centap,
            # SwitchCap, Add2) need FILE=<name> + Param:* in
            # hand-built files; default FILE to the component name
            # when the caller gave neither "file" nor "model".
            if definition == "Macro" and not item.get("file") and not item.get("model") \
                    and not any(k.upper() == "FILE" for k, _v in extra):
                attrs.append(("FILE", item["name"]))
            # Digital primitives get the standard digital attribute
            # set automatically (by Standard.cmp group / definition),
            # so callers do not have to repeat "digital": True for
            # every gate, flip-flop, converter or stimulus source.
            # An explicit "digital": False opts out.
            if definition != "Macro" and item.get("digital") is not False and (
                    item.get("digital") or prim.is_digital(item["name"])):
                attrs.extend(_digital_attrs(item))
            attrs.extend(_extra_attrs(item))
        attrs.extend(extra)
        parts += _comp_block(item["name"], tuple(item["px"]), item.get("rot", 0), attrs,
                             _label_offset(src, item["name"]))
    for a, b in wires:
        parts += _wire(a, b)
    out = src[:start] + parts + src[end:]
    out = _strip_template_junk(out)
    # Annotations go in after the strip, which removes template
    # [Grid Text] blocks (it would remove ours too).
    if annotations:
        idx = out.find("[Schematic]")
        out = (out[:idx] + "".join(_grid_text_block(a) for a in annotations)
               + out[idx:])
    model_lines, dropped = _filter_binary_models(model_lines, install)
    out = _finish(out, analysis_limits, model_lines, plot_part, stepping)
    bbox = _layout_bbox(components, wires, annotations)
    if bbox:
        screen = tuple(view["screen"]) if view and view.get("screen") else _screen_size()
        scale3 = float(view["scale"]) if view and view.get("scale") is not None else None
        # Default: open with the whole layout in view (templates
        # open zoomed in on the first component otherwise).
        out = _set_view(out, *_view_for_bbox(bbox, screen, scale3))
    return {"text": out, "template": str(template), "components": components,
            "wires": wires, "dropped_model_lines": dropped,
            "warnings": warnings}


def build_primitive_gallery(install: MicroCapInstall,
                            category: str | None = None,
                            top: str | None = None,
                            cols: int = 6,
                            split_rows: bool = False) -> dict:
    """One .cir per leaf menu group of a (red) primitive category.

    No wires: the point is a visual reference — every component of
    the group placed side by side so a GUI screenshot and
    ``microcap_render_schematic`` can be compared symbol by symbol.
    Spacing follows the component's pin/shape extent
    (``Standard.cmp``/``standard.shp``), so wide boxes (TL494,
    AtoD16) do not overlap neighbours.  When *category* is given
    only that category is built; otherwise all red categories
    (optionally restricted to one *top* group).  With
    *split_rows*, each row of *cols* components becomes its own
    file (``gallery_<slug>_r1.cir`` ...), so a GUI fit-view shows
    the components large enough to compare text and colours.
    """
    prim = primitives.load_primitives(install)
    entries = prim.red_names()
    if category:
        entries = [e for e in entries if e[0] == category]
    if top:
        entries = [e for e in entries if e[1] == top]
    # Split by leaf menu group (e.g. SMPS/Current Mode) so no file
    # is too tall for a readable GUI screenshot (step 5 of the task).
    by_group: dict[tuple[str, str], list[tuple[str, str, str, str]]] = {}
    for entry in entries:
        by_group.setdefault((entry[0], entry[2]), []).append(entry)
    files: list[dict] = []
    for (cat, subgroup), all_items in by_group.items():
        chunks = ([all_items[i:i + cols] for i in range(0, len(all_items), cols)]
                  if split_rows else [all_items])
        for chunk_no, items in enumerate(chunks):
            _build_gallery_chunk(install, prim, cat, subgroup, items,
                                 cols, chunk_no, split_rows, files)
    return {"files": files}


def _build_gallery_chunk(install, prim, cat, subgroup, items, cols,
                         chunk_no, split_rows, files):
    # Per-component extents from pin coordinates; the row height
    # and column width are the maxima of that row/column only,
    # so one tall part (TL494) does not stretch the whole grid.
    extents: list[tuple[int, int]] = []
    for _cat, _top, _sub, name in items:
        pins = prim.pins(name)
        pin_x = max((abs(x) for _p, x, _y in pins), default=6) * PIN_SCALE
        pin_y = max((abs(y) for _p, _x, y in pins), default=6) * PIN_SCALE
        # Shape geometry can be much bigger than the pin span
        # (AtoD16's box is 328 units tall, pins span 19).
        shape_x = shape_y = 48
        block = prim.shape_block(prim.info(name)["shape"]) if prim.info(name) else None
        if block:
            for line in block.splitlines():
                if "=" in line and line.split("=", 1)[0].strip() in (
                        "Line", "PolyLine", "Rectangle", "Ellipse", "Arc", "Block"):
                    nums = [float(t) for t in line.split("=", 1)[1].replace('"', " ").split(",")
                            if t.strip() and re.fullmatch(r"-?\d+(?:\.\d+)?", t.strip())]
                    if nums:
                        shape_x = max(shape_x, max((abs(v) for v in nums[0::2]), default=0))
                        shape_y = max(shape_y, max((abs(v) for v in nums[1::2]), default=0))
        extents.append((max(180, pin_x + 120, shape_x + 80),
                        max(180, pin_y + 120, shape_y + 80)))
    col_w = [max(extents[i][0] for i in range(r, len(items), cols))
             for r in range(min(cols, len(items)))]
    row_h = [max(extents[i][1] for i in range(r, len(items), cols))
             for r in range(0, len(items), cols)]
    components: list[dict] = []
    for idx, (_cat, _top, _sub, name) in enumerate(items):
        x = 200 + sum(col_w[: idx % cols])
        y = 200 + sum(row_h[: idx // cols])
        components.append({"name": name, "part": f"U{chunk_no * cols + idx + 1}",
                           "px": (x, y), "extent": extents[idx]})
    result = build_schematic_free(install, f"Gallery: {subgroup}", components, [])
    slug = subgroup.replace(" ", "_").replace("/", "_").lower()
    if split_rows:
        slug += f"_r{chunk_no + 1}"
    files.append({"category": cat, "subgroup": subgroup,
                  "filename": f"gallery_{slug}.cir",
                  "text": result["text"], "components": components,
                  "warnings": result.get("warnings", [])})


def compute_nets(parsed: dict) -> dict:
    """Group component pins into electrical nets from wires + compdefs.

    *parsed* is cirfile.parse_cir() output.  Pin positions come from
    the file's own [compdef] Pin entries (same geometry as
    pin_positions).  Two pins share a net when a wire endpoint lands
    on both coordinates, or when they share a coordinate directly.
    Components without a compdef (Ground, ...) use their Px origin
    as a single pseudo-pin.  Micro-Cap assigns node numbers at run
    time, so nets are returned without numbers; use the pin/part
    names to pick waveforms (e.g. v(<part>) or a node found from
    operating-point voltages).
    """
    # Connector definitions (Tie/Jumper/Short) are pure wiring
    # aids: the GUI shows no node number on their pins and they do
    # not consume a number in the scan below.  Ground is handled
    # separately (ground nets, predicted_node 0).
    CONNECTOR_DEFS = {"Tie", "Jumper", "Short"}
    defs: dict[str, list[tuple[str, int, int]]] = {}
    definition_by_name: dict[str, str] = {}
    for cd in parsed.get("compdefs", []):
        if cd.get("name"):
            defs[cd["name"]] = [(p["name"], p["x"], p["y"]) for p in cd.get("pins", [])]
            definition_by_name[cd["name"]] = cd.get("definition") or ""

    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]
            p = parent[p]
        return p

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    pin_by_coord: dict[tuple[int, int], list[dict]] = {}
    for comp in parsed.get("components", []):
        px_raw = comp.get("px") or ""
        try:
            px = tuple(int(v) for v in px_raw.split(",")[:2])  # type: ignore[assignment]
        except (ValueError, TypeError):
            continue
        if len(px) != 2:
            continue
        rot = 0
        try:
            rot = int(comp.get("rot") or 0)
        except (TypeError, ValueError):
            rot = 0
        part = (comp.get("attrs") or {}).get("PART", "")
        entries = defs.get(comp.get("name") or "", [])
        if not entries:
            entries = [("origin", 0, 0)]
        is_connector = definition_by_name.get(comp.get("name") or "", "") in CONNECTOR_DEFS
        comp_positions: list[tuple[int, int]] = []
        for pin_name, x, y in entries:
            pos = pin_position(px, rot, (x, y))
            comp_positions.append(pos)
            try:
                page = int(comp.get("page")) if comp.get("page") not in (None, "") else None
            except (TypeError, ValueError):
                page = None
            pin_by_coord.setdefault(pos, []).append(
                {"part": part, "name": comp.get("name"), "pin": pin_name,
                 "xy": list(pos), "connector": is_connector, "page": page})
        # A Jumper is a piece of wire: its two pins are one net even
        # though no wire joins them (GUI: V1 -> Jumper -> R1 is node
        # 1).  Short diagonal pins stay separate nets (GUI shows a
        # new number at the far pin), and Tie has a single pin.
        if definition_by_name.get(comp.get("name") or "", "") == "Jumper" \
                and len(comp_positions) > 1:
            for pos in comp_positions[1:]:
                union(comp_positions[0], pos)

    wire_endpoints: set[tuple[int, int]] = set()
    for wire in parsed.get("wires", []):
        raw = wire.get("Pxs") or wire.get("Grids") or ""
        try:
            nums = [int(v) for v in raw.split(",") if v.strip() != ""]
        except ValueError:
            continue
        if len(nums) >= 4:
            union((nums[0], nums[1]), (nums[2], nums[3]))
            wire_endpoints.update(((nums[0], nums[1]), (nums[2], nums[3])))

    # Pins at the same coordinate belong to the same net.
    for pos in pin_by_coord:
        find(pos)

    grouped: dict[tuple[int, int], list[dict]] = {}
    for pos, pins in pin_by_coord.items():
        grouped.setdefault(find(pos), []).extend(pins)

    nets: list[dict] = []
    unconnected: list[dict] = []
    for root in sorted(grouped, key=lambda r: min(p["xy"] for p in grouped[r])):
        pins = sorted(grouped[root], key=lambda p: (p["xy"], p["part"], p["pin"]))
        if all(p.get("connector") for p in pins):
            continue  # connector-only group: no net, no node number
        is_ground = any(p["name"] == "Ground" for p in pins)
        # A lone pin no wire endpoint touches is unconnected.
        if len(pins) == 1 and not is_ground and root not in wire_endpoints:
            unconnected.extend(pins)
            continue
        nets.append({"ground": is_ground, "pins": pins})

    # Predict Micro-Cap node numbers: scan [Comp] blocks in file
    # order, pins in compdef order; the first non-ground net seen
    # gets 1, the next 2, ...  Verified against hand-built files
    # (lab 1: input=1, output=5; lab 2: opamp output=3) and against
    # .TNO operating-point voltages.  It is a heuristic — wire-only
    # junctions can shift later numbers — so verify with the run's
    # operating point before trusting a waveform node.
    root_to_net: dict[tuple[int, int], dict] = {}
    for n in nets:
        for p in n["pins"]:
            root_to_net[find(tuple(p["xy"]))] = n
    next_node = 1
    seen_positions: set[tuple[int, int]] = set()
    unconnected_node: dict[tuple[int, int], int] = {}
    for comp in parsed.get("components", []):
        px_raw = comp.get("px") or ""
        try:
            px = tuple(int(v) for v in px_raw.split(",")[:2])  # type: ignore[assignment]
        except (ValueError, TypeError):
            continue
        if len(px) != 2:
            continue
        try:
            rot = int(comp.get("rot") or 0)
        except (TypeError, ValueError):
            rot = 0
        if definition_by_name.get(comp.get("name") or "", "") in CONNECTOR_DEFS:
            continue  # connector pins consume no node number
        for pin_name, x, y in defs.get(comp.get("name") or "", []):
            pos = pin_position(px, rot, (x, y))
            if pos in seen_positions:
                continue
            seen_positions.add(pos)
            net = root_to_net.get(find(pos))
            if net is None:
                # Unconnected pin: still occupies a node number in
                # pin order (e.g. floating PREB/CLRB before CLKB).
                unconnected_node[pos] = next_node
                next_node += 1
            elif net.get("predicted_node") is None:
                if net["ground"]:
                    net["predicted_node"] = 0
                else:
                    net["predicted_node"] = next_node
                    next_node += 1
    for n in nets:
        n.setdefault("predicted_node", None)
    for pin in unconnected:
        pin["predicted_node"] = unconnected_node.get(tuple(pin["xy"]))
    return {"nets": nets, "unconnected_pins": unconnected,
            "node_numbering": "predicted by first-appearance scan of "
            "components/pins; verify against the run's DC operating "
            "point voltages before trusting a waveform node"}
