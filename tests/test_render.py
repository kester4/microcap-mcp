from microcap_mcp.schematic.render import render_schematic

CIR = """[Main]
Version=12.00

[shapedef]
Name=Resistor
PolyOpen=3
PolyLine=0,0
PolyLine=24,-4
PolyLine=48,0

[shapedef]
Name=Ground
Line=0,0,12,0
Line=12,-8,12,8

[compdef]
Name=Resistor
Shape=Resistor
PinCnt=2
Pin="Plus",6,0
Pin="Minus",0,0

[compdef]
Name=Ground
Shape=Ground
PinCnt=1
Pin="PinA",0,0

[Circuit]

[Comp]
Name=Resistor
Px=200,200
Rot=1

[Attr]
ON=-16,18,PART
V=R1
Style=8192

[Attr]
ON=-16,32,RESISTANCE
V=100
Style=8192

[Comp]
Name=Ground
Px=200,300
Rot=7

[Wire]
Pxs=200,248,200,300

[Grid Text]
Text="1"
Px=160,220

[Schematic]
"""


def test_render_resistor_ground():
    data, info = render_schematic(CIR)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["components"] == 2 and info["wires"] == 1
    assert info["warnings"] == []
    assert info["size"][0] > 100 and info["size"][1] > 100


def test_render_bad_label_warns():
    _data, info = render_schematic(CIR, labels=[{"text": "x"}])
    assert info["warnings"]


def test_render_empty():
    try:
        render_schematic("[Main]\n")
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def _red_blobs(data):
    from collections import deque
    from io import BytesIO

    from PIL import Image
    px = Image.open(BytesIO(data)).convert("RGB")
    w, h = px.size
    red = [[px.getpixel((x, y))[0] > 200 and px.getpixel((x, y))[1] < 80
            and px.getpixel((x, y))[2] < 80 for x in range(w)] for y in range(h)]
    seen = [[False] * w for _ in range(h)]
    blobs = 0
    for y in range(h):
        for x in range(w):
            if red[y][x] and not seen[y][x]:
                blobs += 1
                q = deque([(y, x)])
                seen[y][x] = True
                while q:
                    cy, cx = q.popleft()
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and red[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            q.append((ny, nx))
    return blobs


def test_arc_sweeps_the_long_way_for_nand():
    from microcap_mcp.schematic.shapes import _arc_points
    # Nand.root arc: (25,24) -> (24,-6) must bulge right through (40,8),
    # not through the left side of the ellipse.
    pts = _arc_points((11, -4, 40, 20), (25, 24), (24, -6))
    assert max(p[0] for p in pts) > 39
    assert min(p[0] for p in pts) > 23


def test_show_pin_text_draws_pin_names():
    from io import BytesIO

    from PIL import Image

    cir = CIR.replace("""[compdef]
Name=Ground""", """[compdef]
Name=JKFF
Shape=JKFF
PinCnt=2
Pin="J",0,0,13,7
Pin="Q",10,0,-20,7

[shapedef]
Name=JKFF
Rectangle=8,-8,72,56

[compdef]
Name=Ground""")
    cir = cir.replace("""[Comp]
Name=Ground""", """[Comp]
Name=JKFF
Style=ShowPinText
Px=200,200

[Comp]
Name=Ground""")
    data, info = render_schematic(cir, scale=2)
    assert info["warnings"] == []
    img = Image.open(BytesIO(data)).convert("RGB")
    red = sum(1 for x in range(img.width) for y in range(img.height)
              if img.getpixel((x, y)) == (255, 0, 0))
    assert red > 20  # pin names J / Q in red (pin-connection colour)


def test_mixed_digital_analog_net_gets_conversion_suffix():
    # Digital output -> analog input: GUI labels the digital pin
    # "1$DTOA" (circuit_pla_pindelay_add2).
    cir = """[Main]
Version=12.00

[shapedef]
Name=PLAND33
Line=0,0,72,0

[shapedef]
Name=Add2
Line=0,0,64,0

[compdef]
Name=PLAND33
Shape=PLAND33
Definition=PLAND
PinCnt=2
Pin="In0",0,0
Pin="Out0",9,0

[compdef]
Name=Add2
Shape=Add2
Definition=Macro
PinCnt=2
Pin="in1",a,0,0
Pin="out",a,8,0

[Circuit]

[Comp]
Name=PLAND33
Px=200,200

[Attr]
ON=0,0,PART
V=U1

[Comp]
Name=Add2
Px=400,200

[Attr]
ON=0,0,PART
V=A1

[Wire]
Pxs=272,200,400,200
"""
    _data, info = render_schematic(cir)
    assert info["warnings"] == []
    assert ("2$DTOA", (272, 200)) in info["node_markers"]
    # The analog pin gets a plain marker for the same net.
    assert ("2", (400, 200)) in info["node_markers"]


def test_mixed_net_passive_analog_pin_has_no_conversion_marker():
    # Digital output -> passive resistor (lab_3/circuit2 pullup):
    # GUI shows only the plain analog marker, no $DTOA on the
    # digital pin.
    cir = """[Main]
Version=12.00

[shapedef]
Name=PLAND33
Line=0,0,72,0

[shapedef]
Name=Resistor
Line=0,0,48,0

[compdef]
Name=PLAND33
Shape=PLAND33
Definition=PLAND
PinCnt=2
Pin="In0",0,0
Pin="Out0",9,0

[compdef]
Name=Resistor
Shape=Resistor
Definition=Resistor
PinCnt=2
Pin="Plus",0,0
Pin="Minus",6,0

[Circuit]

[Comp]
Name=PLAND33
Px=200,200

[Attr]
ON=0,0,PART
V=U1

[Comp]
Name=Resistor
Px=400,200

[Attr]
ON=0,0,PART
V=R1

[Wire]
Pxs=272,200,400,200
"""
    _data, info = render_schematic(cir)
    assert info["warnings"] == []
    assert ("2", (400, 200)) in info["node_markers"]
    assert all("$" not in label for label, _pos in info["node_markers"])


def test_page3_unconnected_pin_gets_no_node_marker():
    # An unconnected Page=3 component consumes a node number but
    # shows no marker on the main page (lab_2/circuit1 stray 5/6).
    cir = CIR.replace("""[Wire]
Pxs=200,248,200,300""", """[Comp]
Name=Resistor
Px=400,200
Page=3

[Attr]
ON=0,0,PART
V=R9

[Wire]
Pxs=200,248,200,300""")
    _data, info = render_schematic(cir)
    assert info["components"] == 2
    assert info["warnings"] == []
    assert all(pos[0] < 400 for _label, pos in info["node_markers"])


def test_show_nodes_false_hides_node_numbers():
    # [Circuit] Show Nodes=False: GUI shows no node-number boxes.
    from io import BytesIO

    from PIL import Image

    cir = CIR.replace("[Circuit]\n", "[Circuit]\nShow Nodes=False\n")
    data, info = render_schematic(cir)
    assert info["warnings"] == []
    img = Image.open(BytesIO(data)).convert("RGB")
    magenta = sum(1 for x in range(img.width) for y in range(img.height)
                  if img.getpixel((x, y)) == (255, 0, 255))
    assert magenta == 0


def test_page_objects_are_not_rendered():
    # A component on Page=3 (e.g. a power-supply page) is not on the
    # GUI main page, so it must not appear in the render.
    cir = CIR.replace("""[Comp]
Name=Ground
Px=200,300""", """[Comp]
Name=Ground
Px=200,300
Page=3""")
    _data, info = render_schematic(cir)
    assert info["components"] == 1
    assert info["warnings"] == []


def test_junction_dots_only_at_t_and_degree2_pins():
    # (224,300): 3 wires -> dot. (248,200): Plus pin, 2 wires -> dot.
    # (200,300): Ground pin, 2 wires -> dot.
    # (248,300), (224,200): corner / single end -> no dot.
    cir = CIR.replace("Rot=1", "Rot=0").replace("""[Wire]
Pxs=200,248,200,300""", """[Wire]
Pxs=200,200,200,300
[Wire]
Pxs=248,200,248,300
[Wire]
Pxs=248,200,300,200
[Wire]
Pxs=200,300,224,300
[Wire]
Pxs=224,300,248,300
[Wire]
Pxs=224,200,224,300""")
    data, _info = render_schematic(cir, scale=2)
    assert _red_blobs(data) == 3


def _single_ellipse_cir(bbox: str) -> str:
    return f"""[Main]
Version=12.00

[shapedef]
Name=Dot
Ellipse={bbox}

[compdef]
Name=Dot
Shape=Dot
PinCnt=0

[Circuit]

[Comp]
Name=Dot
Px=200,200

[Schematic]
"""


def test_closed_triangle_is_filled_pentagon_is_outline():
    # GUI fills PolyClosed triangles (ISource arrowhead, Arrow2)
    # but draws larger closed polygons (Input port) outline-only.
    from io import BytesIO

    from PIL import Image

    def _cir(shape_lines: str) -> str:
        return f"""[Main]
Version=12.00

[shapedef]
Name=Dot
{shape_lines}

[compdef]
Name=Dot
Shape=Dot
PinCnt=0

[Circuit]

[Comp]
Name=Dot
Px=200,200

[Schematic]
"""

    # Triangle centroid maps to image centre (symmetric bbox pad).
    tri = _cir("PolyClosed=3\nPolyLine=-4,24\nPolyLine=4,24\nPolyLine=0,32")
    data, info = render_schematic(tri, scale=2)
    assert info["warnings"] == []
    img = Image.open(BytesIO(data)).convert("RGB")
    assert img.getpixel((img.width // 2, img.height // 2)) == (0, 0, 255)

    # Convex pentagon: interior must stay white.
    pent = _cir("PolyClosed=5\nPolyLine=8,0\nPolyLine=16,-8\n"
                "PolyLine=48,-8\nPolyLine=48,8\nPolyLine=16,8")
    data, info = render_schematic(pent, scale=2)
    assert info["warnings"] == []
    img = Image.open(BytesIO(data)).convert("RGB")
    assert img.getpixel((img.width // 2, img.height // 2)) != (0, 0, 255)


def test_large_clock_triangle_is_outline():
    # Jnpc (JKFF) clock symbol: PolyClosed triangle 8 wide x 16
    # tall.  GUI screenshots show it hollow, unlike small filled
    # arrowheads; the centroid must stay white.
    from io import BytesIO

    from PIL import Image

    def _cir(shape_lines: str) -> str:
        return f"""[Main]
Version=12.00

[shapedef]
Name=Dot
{shape_lines}

[compdef]
Name=Dot
Shape=Dot
PinCnt=0

[Circuit]

[Comp]
Name=Dot
Px=200,200

[Schematic]
"""

    clock = _cir("PolyClosed=3\nPolyLine=8,16\nPolyLine=16,24\nPolyLine=8,32")
    data, info = render_schematic(clock, scale=2)
    assert info["warnings"] == []
    img = Image.open(BytesIO(data)).convert("RGB")
    assert img.getpixel((img.width // 2, img.height // 2)) != (0, 0, 255)


def test_diode_triangle_is_filled():
    # Diode.root / D45 triangles (8x16 / 12x12) are filled in the
    # GUI, unlike the same-size Jnpc clock triangle.  The fill must
    # follow the leaf shapedef through Root=, not the size.
    from io import BytesIO

    from PIL import Image

    def _cir(shapedefs: str, shape: str) -> str:
        return f"""[Main]
Version=12.00

{shapedefs}

[compdef]
Name=Part
Shape={shape}
PinCnt=0

[Circuit]

[Comp]
Name=Part
Px=200,200

[Schematic]
"""

    def _centre_is_blue(text: str) -> bool:
        data, info = render_schematic(text, scale=2)
        assert info["warnings"] == []
        img = Image.open(BytesIO(data)).convert("RGB")
        return img.getpixel((img.width // 2, img.height // 2)) == (0, 0, 255)

    # Diode via Root="Diode.root" (as in real .cir files).
    diode = _cir(
        "[shapedef]\nName=Diode\nRoot=\"Diode.root\",0,0,0\n\n"
        "[shapedef]\nName=Diode.root\nPolyClosed=3\n"
        "PolyLine=-4,0\nPolyLine=4,-8\nPolyLine=4,8",
        "Diode")
    assert _centre_is_blue(diode)

    # D45 diagonal diode, 12x12.
    d45 = _cir(
        "[shapedef]\nName=D45\nPolyClosed=3\n"
        "PolyLine=0,0\nPolyLine=12,-12\nPolyLine=12,12",
        "D45")
    assert _centre_is_blue(d45)

    # Same 12x12 geometry under a non-diode shape stays hollow.
    other = _cir(
        "[shapedef]\nName=Dot\nPolyClosed=3\n"
        "PolyLine=0,0\nPolyLine=12,-12\nPolyLine=12,12",
        "Dot")
    assert not _centre_is_blue(other)


def test_fmt_dyn_matches_gui_format():
    from microcap_mcp.schematic.render import _fmt_dyn
    assert _fmt_dyn(0.242857) == "242.857m"
    assert _fmt_dyn(4.286) == "4.286"
    assert _fmt_dyn(-20) == "-20"
    assert _fmt_dyn(25) == "25"
    assert _fmt_dyn(0.3) == "300m"
    assert _fmt_dyn(299.991e-6) == "299.991u"
    assert _fmt_dyn(0) == "0"


METER_CIR = """[Main]
Version=12.00

[shapedef]
Name=Animated Meter
Animated Meter=0,-16,128,96
BColor=#000000
FColor=#E4E4E4
Current=-16,64,0,64

[shapedef]
Name=Resistor
Line=0,0,48,0

[compdef]
Name=Animated Meter
Definition=ANIMATED METER
Shape=Animated Meter
PinCnt=2
Pin="Plus",0,9
Pin="Minus",0,11

[compdef]
Name=Resistor
Shape=Resistor
PinCnt=2
Pin="Plus",0,0
Pin="Minus",6,0

[Circuit]
Show Nodes=True
Show Voltages=True
Show Current=True

[Comp]
Name=Resistor
Px=200,200
Rot=0

[Attr]
ON=0,0,PART
V=R1
Style=8192

[Comp]
Name=Animated Meter
Px=400,200
Rot=0

[Attr]
ON=68,98,PART
V=Meter1
Style=8192

[Attr]
ON=0,0,ANALOG OR DIGITAL
V=Digital

[Attr]
ON=0,0,AMPS OR VOLTS
V=Amps

[Wire]
Pxs=248,200,400,272

[Schematic]
"""


def test_animated_meter_body_is_drawn():
    # The meter is one bbox primitive; without parsing it the
    # render lost the whole voltmeter (past4 lab_1/circuit1-1).
    from io import BytesIO

    from PIL import Image

    data, info = render_schematic(METER_CIR, scale=2,
                                  meter_values={"Meter1": "10.00"})
    assert info["warnings"] == []
    img = Image.open(BytesIO(data)).convert("RGB")
    grey = sum(1 for x in range(img.width) for y in range(img.height)
               if img.getpixel((x, y)) == (228, 228, 228))
    black = sum(1 for x in range(img.width) for y in range(img.height)
                if img.getpixel((x, y)) == (0, 0, 0))
    red = sum(1 for x in range(img.width) for y in range(img.height)
              if img.getpixel((x, y)) == (255, 0, 0))
    assert grey > 500 and black > 500 and red > 20


def test_dynamic_dc_node_voltages_and_current_boxes():
    data, info = render_schematic(
        METER_CIR, dynamic={"voltages": {1: 10, 2: -20},
                            "currents": {"R1": 0.242857}})
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    # Plus is unconnected: its marker stays on the pin (unconnected
    # path); the connected Minus marker moves away from the body.
    assert ("1:10", (200, 200)) in info["node_markers"]
    assert ("2:-20", (280.0, 200.0)) in info["node_markers"]
    # Current box sits below the horizontal resistor (midpoint + 30
    # south), not on the wire past the Minus pin.
    assert info["current_boxes"] == [("242.857m", (224.0, 242.0))]


def test_dynamic_ac_mode_shows_magnitude_only():
    # Dynamic AC (past4 lab_3): pink boxes carry the phasor magnitude
    # only, no "n:" prefix; DC keeps "n:value".
    _data, info = render_schematic(
        METER_CIR, dynamic={"mode": "ac",
                            "voltages": {1: 537.4, 2: -20},
                            "currents": {"R1": 0.242857}})
    labels = [label for label, _pos in info["node_markers"]]
    assert "537.4" in labels and "-20" in labels
    assert not any(":" in label for label in labels)
    assert info["current_boxes"] == [("242.857m", (224.0, 242.0))]


def test_dynamic_dc_off_without_dynamic():
    _data, info = render_schematic(METER_CIR)
    assert all(":" not in label for label, _pos in info["node_markers"])
    assert info["current_boxes"] == []


def test_banner_dc_grid_text_is_not_drawn():
    # BannerDC sections carry several Text= lines (PGT/PDT); GUI
    # screenshots do not show them, and only the last line would
    # otherwise leak through as a stray top-left inscription.
    cir = CIR.replace("[Grid Text]\nText=\"1\"", "[Grid Text]\nText=\"PDT = x\"\nText=\"PDT = y\"\nBannerDC=True")
    data, info = render_schematic(cir)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["warnings"] == []


def test_small_ellipse_is_filled_big_ellipse_is_outline():
    # GUI: Bubble2 (8x8 units) renders as a solid dot; a 24x24
    # source circle stays hollow.  Single-comp renders put the
    # ellipse centre at the image centre (bbox pad is symmetric).
    from io import BytesIO

    from PIL import Image

    for bbox, centre_blue in (("-4,-4,4,4", True), ("-12,12,12,36", False)):
        data, info = render_schematic(_single_ellipse_cir(bbox), scale=2)
        assert info["warnings"] == []
        img = Image.open(BytesIO(data)).convert("RGB")
        centre = img.getpixel((img.width // 2, img.height // 2))
        assert (centre == (0, 0, 255)) == centre_blue, (bbox, centre)
