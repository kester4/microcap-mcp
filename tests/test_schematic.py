import pytest

from microcap_mcp.schematic import schematic
from microcap_mcp.core.config import detect_install


def test_build_rc_schematic():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic(
        inst,
        "RC lowpass",
        chain=[
            {"name": "Sine Source", "part": "V1", "model": "1MHZ"},
            {"name": "Resistor", "part": "R1", "value": "1k"},
            {"name": "Capacitor", "part": "C1", "value": "1u"},
        ],
        analysis_limits={"transient": {"tstop": "10m", "npts": 51}},
    )
    text = result["text"]
    assert text.count("[Comp]") >= 3
    assert "Name=Sine Source" in text
    assert "V=1k" in text
    assert "V=1u" in text
    assert "Attribute Text=Height=-12,FStyle=0,Color=#008000,Name=Verdana" in text
    assert "Component Color=#0000FF" in text
    assert "Node Number=Height=-11,FStyle=0,Color=#FF00FF,Name=Arial" in text
    assert "TMax=10m" in text
    assert "YExp=v(C1)" in text
    # chain wires: source far pin -> R1, R1 far pin -> C1 (64 px step)
    assert "Pxs=148,200,164,200" in text
    assert "Pxs=212,200,228,200" in text
    assert "[Object]" not in text
    assert "[Grid Text]" not in text


def test_set_limits_adds_missing_keys_and_dc_source():
    text = "[Limits]\nAnalysis=DynamicDC\nPlaceText=True\n\n[Limits]\nAnalysis=DC\nI1Range=1,0,1\nI1=NONE\nNPts=2\n"
    text = schematic._set_limits(text, "DynamicDC", {"Temp": "27", "SliderPer": "10"})
    assert "Temp=27" in text and "SliderPer=10" in text
    text = schematic._set_limits(text, "DC", {"I1": "V1"})
    assert "I1=V1" in text


def test_inject_missing_defs(tmp_path):
    from microcap_mcp.core.config import MicroCapInstall
    donor = tmp_path / "donor.cir"
    donor.write_text(
        "[shapedef]\nName=Nand.root\nLine=0,0,8,0\n\n"
        "[shapedef]\nName=Nand2\nRoot=\"Nand.root\",0,-4,0\n\n"
        "[compdef]\nName=Nand2\nShape=Nand2\nPin=\"Out\",6,1,-9,-1\n\n[Circuit]\n",
        encoding="utf-8")
    inst = MicroCapInstall(data_dir=tmp_path)
    out = schematic._inject_missing_defs("[Main]\n[Circuit]\n", ["Nand2"], inst)
    assert "[compdef]\nName=Nand2" in out
    assert "[shapedef]\nName=Nand.root" in out
    assert out.index("[compdef]") < out.index("[Circuit]")


def test_dclock_is_macro_with_param_attrs():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic_free(
        inst, "dclock",
        components=[{"name": "DClock", "part": "X1", "px": (200, 200), "rot": 0,
                     "digital": True, "zerowidth": "50m", "onewidth": "50m"}],
        wires=[],
    )
    text = result["text"]
    assert "V=DClock" in text
    assert "ON=11,11,Param:ZEROWIDTH\nV=50m" in text or "Param:ZEROWIDTH" in text
    assert "Param:ONEWIDTH" in text
    assert "TIMING MODEL" not in text.split("Name=DClock")[1].split("[Comp]")[0]


def test_filter_binary_models_drops_library_definitions(tmp_path):
    from microcap_mcp.core.config import MicroCapInstall
    (tmp_path / "on_semi.lbr").write_bytes(b"\x00\x01 2N2222 \x00 LF155A \x00 Generic")
    (tmp_path / "cs.lib").write_text(".MODEL 2N2222 NPN (IS=2.20f)\n")
    inst = MicroCapInstall(library_dir=tmp_path)
    kept, dropped = schematic._filter_binary_models(
        [".MODEL 2N2222 NPN (IS=2.20f)",
         ".MODEL V16SIN SIN (A=70 F=50)",
         ".MODEL $GENERIC D (BV=500)",
         ".MODEL Generic D (IS=1E-14 RS=0.5 N=1 BV=100 IBV=1U)"], inst)
    # 2N2222 is a text-library definition (would override the binary
    # one); $GENERIC and a user-defined Generic are custom - kept
    # even though "Generic" appears as bytes in the .lbr.
    assert kept == [".MODEL V16SIN SIN (A=70 F=50)", ".MODEL $GENERIC D (BV=500)",
                    ".MODEL Generic D (IS=1E-14 RS=0.5 N=1 BV=100 IBV=1U)"]
    assert dropped == [".MODEL 2N2222 NPN (IS=2.20f)"]


def test_filter_binary_models_keeps_source_models_with_library_names(tmp_path):
    # Regression (task 01): 60HZ exists in utility.lbr, but a custom
    # SIN definition must override the library default, not be dropped.
    from microcap_mcp.core.config import MicroCapInstall
    (tmp_path / "utility.lbr").write_bytes(b"\x00 60HZ \x00 PULSE1 \x00 LF155A")
    (tmp_path / "ltopamp.lib").write_text(".MODEL LF155A OPA (GBW=1M)\n")
    inst = MicroCapInstall(library_dir=tmp_path)
    kept, dropped = schematic._filter_binary_models(
        [".MODEL 60HZ SIN (A=100m F=600)",
         ".MODEL 60hz SIN (A=1 F=50)",
         ".MODEL PULSE1 PULSE (V1=0 V2=5)",
         ".MODEL LF155A OPA (GBW=1M)"], inst)
    assert kept == [".MODEL 60HZ SIN (A=100m F=600)",
                    ".MODEL 60hz SIN (A=1 F=50)",
                    ".MODEL PULSE1 PULSE (V1=0 V2=5)"]
    assert dropped == [".MODEL LF155A OPA (GBW=1M)"]


def test_filter_binary_models_keeps_pul_type(tmp_path):
    # Regression (task 16): hand-built pulse sources use model type
    # PUL (".MODEL PULSE PUL (...)"), not PULSE; the line must be
    # kept even though "PULSE" is a library name.
    from microcap_mcp.core.config import MicroCapInstall
    (tmp_path / "utility.lbr").write_bytes(b"\x00 PULSE \x00")
    inst = MicroCapInstall(library_dir=tmp_path)
    kept, dropped = schematic._filter_binary_models(
        [".MODEL PULSE PUL (P1=1m P2=1.1m P3=1.12m P4=1.23m P5=5 VONE=33)"], inst)
    assert kept == [".MODEL PULSE PUL (P1=1m P2=1.1m P3=1.12m P4=1.23m P5=5 VONE=33)"]
    assert dropped == []


def test_finish_tmax_alias():
    text = ("[Limits]\nAnalysis=Transient\nTMax=10m\nNPts=51\n\n"
            "[WaveForm]\nAnalysis=Transient\nPlt=1\nAliasID=1\nXExp=T\n"
            "YExp=v(R1)\nXRng=10m,0\nYRng=80,-80\n")
    out = schematic._finish(text, {"transient": {"tmax": "150n"}}, None, "R1")
    assert "TMax=150n" in out and "XRng=150n,0" in out


def test_finish_tstart():
    text = ("[Limits]\nAnalysis=Transient\nTMax=10m\nNPts=51\n\n"
            "[WaveForm]\nAnalysis=Transient\nPlt=1\nAliasID=1\nXExp=T\n"
            "YExp=v(R1)\nXRng=10m,0\nYRng=80,-80\n")
    out = schematic._finish(text, {"transient": {"tstop": "150m", "tstart": "0.001m"}}, None, "R1")
    assert "TStart=0.001m" in out


def test_finish_white_graph_background():
    # Templates (Counter.cir) set the Transient page background to
    # black; batch /IA plots then come out black-backed.
    text = ("[AC]\nGraph Background=#000000\n\n"
            "[Limits]\nAnalysis=Transient\nTMax=10m\nNPts=51\n\n"
            "[WaveForm]\nAnalysis=Transient\nPlt=1\nAliasID=1\nXExp=T\n"
            "YExp=v(R1)\nXRng=10m,0\nYRng=80,-80\n")
    out = schematic._finish(text, {"transient": {"tmax": "150n"}}, None, "R1")
    assert "Graph Background=#FFFFFF" in out
    assert "#000000" not in out


def test_finish_enables_dynamic_display_flags():
    # Templates often ship Show Voltages/Show Current off; generated
    # .cir files must show Dynamic DC/AC annotations out of the box.
    text = ("[Circuit]\nShow Nodes=False\nShow Voltages=False\n"
            "Show Current=False\n\n"
            "[Limits]\nAnalysis=Transient\nTMax=10m\nNPts=51\n\n"
            "[WaveForm]\nAnalysis=Transient\nPlt=1\nAliasID=1\nXExp=T\n"
            "YExp=v(R1)\nXRng=10m,0\nYRng=80,-80\n")
    out = schematic._finish(text, {"transient": {"tmax": "150n"}}, None, "R1")
    assert "Show Nodes=True" in out
    assert "Show Voltages=True" in out
    assert "Show Current=True" in out
    assert "False" not in out.split("[Circuit]")[1].split("\n\n")[0]


def test_digital_attrs_non_numeric_fallback():
    attrs = dict(schematic._digital_attrs(
        {"mntymxdly": "D0_GATE", "io_level": "IO_STD"}))
    assert attrs["MNTYMXDLY"] == "0" and attrs["IO_LEVEL"] == "0"
    attrs = dict(schematic._digital_attrs({"mntymxdly": "5", "io_level": "1"}))
    assert attrs["MNTYMXDLY"] == "5" and attrs["IO_LEVEL"] == "1"


def test_pullup_attrs_match_reference():
    attrs = dict(schematic._digital_attrs({"name": "Pullup", "digital": True}))
    assert "TIMING MODEL" not in attrs and "MNTYMXDLY" not in attrs
    assert attrs["I/O MODEL"] == "IO_STD" and attrs["IO_LEVEL"] == "0"
    assert attrs["POWER NODE"] == "$G_DPWR"


def test_stim1_attrs_match_reference():
    attrs = dict(schematic._digital_attrs({"name": "Stim1", "digital": True}))
    assert "TIMING MODEL" not in attrs and "MNTYMXDLY" not in attrs
    assert attrs["I/O MODEL"] == "IO_STD" and attrs["TIMESTEP"] == "0"
    assert attrs["IO_LEVEL"] == "0" and attrs["POWER NODE"] == "$G_DPWR"


def test_comp_block_label_offset_and_show_pin_text():
    out = schematic._comp_block(
        "JKFF", (320, 256), 0,
        [("PART", "U1"), ("TIMING MODEL", "D0_EFF")],
        label_offset=(55, 9))
    assert "Style=ShowPinText" in out
    assert "ON=55,9,PART" in out and "ON=55,23,TIMING MODEL" in out
    out = schematic._comp_block("Resistor", (100, 200), 0,
                                [("PART", "R1"), ("RESISTANCE", "1k")])
    assert "ShowPinText" not in out
    assert "ON=0,0,PART" in out and "ON=0,14,RESISTANCE" in out


def test_comp_block_hides_long_source_value():
    # Voltage Source / Switch VALUE strings are long waveform
    # definitions; hand-built .cir files keep them hidden.
    out = schematic._comp_block("Voltage Source", (200, 200), 3,
                                [("PART", "V1"),
                                 ("VALUE", "DC 0 AC 537.4 0 Sin 0 169.7 50 0 0 0")])
    assert "V=V1\nStyle=8192" in out
    assert "V=DC 0 AC 537.4 0 Sin 0 169.7 50 0 0 0\n\n" in out
    out = schematic._comp_block("Battery", (200, 200), 3,
                                [("PART", "V1"), ("VALUE", "20")])
    assert "V=20\nStyle=8192" in out


def test_comp_block_transistor_model_visible():
    # BJT/FET model names (e.g. 2N2222) are drawn under the
    # designator in GUI screenshots; diode MODEL stays hidden.
    out = schematic._comp_block("NPN", (400, 200), 0,
                                [("PART", "Q1"), ("MODEL", "2N2222")])
    assert "V=2N2222\nStyle=8192" in out
    out = schematic._comp_block("Diode", (400, 200), 0,
                                [("PART", "D1"), ("MODEL", "$GENERIC")])
    assert "V=$GENERIC\n\n" in out


def test_comp_block_rotated_labels_stack_vertically():
    # Regression (tasks 15/17): the +14 px step must stay vertical
    # after rotation, not become a horizontal row ("C14u", "R1250").
    out = schematic._comp_block("Resistor", (600, 200), 3,
                                [("PART", "R1"), ("RESISTANCE", "250")],
                                label_offset=(18, 6))
    # label pushed clear of the vertical zigzag (x >= 16)
    assert "ON=16,-18,PART" in out and "ON=16,-4,RESISTANCE" in out


def test_ground_rot0_normalised_to_down():
    # Regression (task 22): Ground at rot 0 draws sideways along the
    # wire; it must hang down (rot 7, as in hand-built files).
    out = schematic._comp_block("Ground", (320, 500), 0, [("PART", "G1")])
    assert "Name=Ground\nPx=320,500\nRot=7" in out
    out = schematic._comp_block("Ground", (320, 500), 7, [("PART", "G1")])
    assert "Rot=7" in out


def test_two_terminal_labels_clear_of_shape():
    # Vertical Resistor rot 1: base offset (-6, 18) would sit on the
    # zigzag; push to x <= -16.
    out = schematic._comp_block("Resistor", (600, 280), 1,
                                [("PART", "R1"), ("RESISTANCE", "470")],
                                label_offset=(18, 6))
    assert "ON=-16,18,PART" in out and "ON=-16,32,RESISTANCE" in out
    # Horizontal Diode rot 2: base offset (-17, -10) would sit on the
    # triangle under node 2; push up to -16 and stack upwards.
    out = schematic._comp_block("Diode", (300, 200), 2,
                                [("PART", "D1"), ("MODEL", "$GENERIC")],
                                label_offset=(17, 10))
    assert "ON=-17,-16,PART" in out and "ON=-17,-30,MODEL" in out
    # Horizontal Resistor rot 0: push below the zigzag to y >= 16.
    out = schematic._comp_block("Resistor", (320, 200), 0,
                                [("PART", "R2"), ("RESISTANCE", "16")],
                                label_offset=(18, 6))
    assert "ON=18,16,PART" in out and "ON=18,30,RESISTANCE" in out


def test_set_view_sets_scale3_and_sb():
    text = ("[Schematic]\nScale=0.5\n\n[Page]\nIndex=0\nScale 0=1\n"
            "Scale 3=0.5\nPx=248,267\n\n[Page]\nIndex=1\nScale 3=9\n")
    out = schematic._set_view(text, 1.2215, (0, 188))
    assert "[Schematic]\nScale=0.5" in out  # not the view zoom
    assert "Index=0\nScale 0=1\nSB 3=0,188\nScale 3=1.2215" in out
    assert "Index=1\nScale 3=9" in out  # other pages untouched
    # Existing SB 3 is replaced, not duplicated.
    out2 = schematic._set_view(out, 0.5, (10, 20))
    assert out2.count("SB 3=") == 1 and "SB 3=10,20" in out2


def test_view_for_bbox_fits_star_at_full_hd():
    # Star bbox from the session-92792442 layout.  Drawing area
    # 1637x624 at 1920x1080 / 125%: only Scale 3=4/3 (k=0.9375)
    # covers the 690x590 bbox; non-ladder values are ignored.
    scale3, sb = schematic._view_for_bbox((220, 190, 910, 780), (1920, 1080),
                                          dpi_scale=1.25)
    assert scale3 == 4 / 3
    assert sb == (0, 152)
    # Same layout on a bigger screen fits at a smaller Scale 3 (zoomed in).
    scale3_big, _ = schematic._view_for_bbox((220, 190, 910, 780), (2560, 1440),
                                             dpi_scale=1.25)
    assert scale3_big < scale3
    # Non-ladder explicit scales snap down.
    snapped, _ = schematic._view_for_bbox((220, 190, 910, 780), (1920, 1080),
                                          scale3=1.5, dpi_scale=1.25)
    assert snapped == 4 / 3


def test_view_for_bbox_fits_star_at_full_hd_100pct():
    # Same screen at 100% scale: k = 1.0/Scale 3 and chrome
    # offsets shrink 1.25x, so Scale 3=1.0 already fits.
    scale3, sb = schematic._view_for_bbox((220, 190, 910, 780), (1920, 1080),
                                          dpi_scale=1.0)
    assert scale3 == 1.0
    assert sb == (0, 127)


def test_view_for_bbox_explicit_scale_centres_pan():
    scale3, sb = schematic._view_for_bbox((500, 500, 700, 600), (1920, 1080),
                                          scale3=1.0, dpi_scale=1.25)
    assert scale3 == 1.0
    # k = 1.25 px/unit: visible rect 1309.6x499.2; x0 clamps to 0.
    assert sb == (0, 300)


def test_layout_bbox_uses_component_extent():
    # Wide gallery parts must widen the fit-view bbox, not just ±48.
    bbox = schematic._layout_bbox(
        [{"px": (200, 200), "extent": (300, 200)}], [], None)
    assert bbox == (-100, 0, 500, 400)


def test_grid_text_block():
    out = schematic._grid_text_block({"text": "A", "px": (900, 190)})
    assert '[Grid Text]\nText="A"\nPx=900,190\nHeight=-16\nColor=#008000' in out


def test_free_diagonal_wire_annotations_and_fit_view():
    # Regression (session 92792442): a star drawn exactly like the
    # picture uses diagonal wires and A/B/C/0 text labels, and must
    # open zoomed to fit.
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic_free(
        inst, "star",
        components=[
            {"name": "Sine Source", "part": "EA", "px": (500, 330), "rot": 3, "model": "EA50"},
            {"name": "Ground", "part": "GND", "px": (500, 450), "rot": 7},
        ],
        wires=[((500, 330), (500, 450)), ((500, 450), (640, 530))],
        annotations=[{"text": "A", "px": (880, 190)},
                     {"text": "0", "px": (530, 460)}],
    )
    text = result["text"]
    assert "Pxs=500,450,640,530" in text  # diagonal wire kept
    assert '[Grid Text]\nText="A"\nPx=880,190' in text
    assert '[Grid Text]\nText="0"\nPx=530,460' in text
    assert "SB 3=" in text and "Scale 3=" in text  # view fit written
    # diagonal wire joins its endpoints in nets (EA Minus + Ground)
    from microcap_mcp.core.cirfile import parse_cir
    nets = schematic.compute_nets(parse_cir(text))
    ground = next(n for n in nets["nets"] if n["ground"])
    assert {p["part"] for p in ground["pins"]} == {"EA", "GND"}


def test_label_offset_parsed_from_compdef():
    text = ("[compdef]\nName=JKFF\nDefinition=JKFF\n"
            "Label Offset=55,9,-29,57\nPinCnt=7\n\n"
            "[compdef]\nName=Resistor\nLabel Offset=18,6,8,11\n")
    assert schematic._label_offset(text, "JKFF") == (55, 9)
    assert schematic._label_offset(text, "Resistor") == (18, 6)
    assert schematic._label_offset(text, "Nope") is None


def test_finish_yrng_override():
    text = ("[Limits]\nAnalysis=Transient\nTMax=10m\nNPts=51\n\n"
            "[WaveForm]\nAnalysis=Transient\nPlt=1\nAliasID=1\nXExp=T\n"
            "YExp=v(R1)\nXRng=10m,0\nYRng=80,-80\n")
    out = schematic._finish(text, {"transient": {"tstop": "10m", "yrng": "10,-10"}}, None, "R1")
    assert "YRng=10,-10" in out
    assert "XRng=10m,0" in out


def test_compute_nets_from_parse():
    from microcap_mcp.core.cirfile import parse_cir
    text = """[compdef]
Name=Resistor
PinCnt=2
Pin="Minus",0,0
Pin="Plus",6,0

[compdef]
Name=Capacitor
PinCnt=2
Pin="Minus",0,0
Pin="Plus",6,0

[Comp]
Name=Resistor
Px=100,200

[Attr]
ON=0,0,PART
V=R1

[Comp]
Name=Capacitor
Px=200,200

[Attr]
ON=0,0,PART
V=C1

[Comp]
Name=Ground
Px=100,248

[Wire]
Pxs=100,200,200,200

[Wire]
Pxs=100,200,100,248
"""
    nets = schematic.compute_nets(parse_cir(text))
    # Both wires meet at R1's origin pin, so R1 Minus, C1 Minus and
    # the Ground origin form one net.
    ground_net = [n for n in nets["nets"] if n["ground"]]
    assert ground_net and {p["part"] for p in ground_net[0]["pins"]} == {"R1", "C1", ""}
    # Far pins (148, 200) and (248, 200) have no wire endpoint.
    assert [p["part"] for p in nets["unconnected_pins"]] == ["R1", "C1"]


def test_pullup_builtin_compdef_injected(tmp_path):
    from microcap_mcp.core.config import MicroCapInstall
    inst = MicroCapInstall(data_dir=tmp_path)  # empty DATA: no Pullup anywhere
    out = schematic._inject_missing_defs("[Main]\n[Circuit]\n", ["Pullup"], inst)
    assert "[compdef]\nName=Pullup" in out
    assert 'Pin="Digital",0,5,5,0' in out
    assert "[shapedef]\nName=Pullup" in out
    # pin at +40 px in y at rot 0
    assert schematic.builtin_pin_positions("Pullup", (368, 192), 0) == {"Digital": (368, 232)}
    assert schematic.builtin_pin_positions("Resistor", (100, 200), 0) == {}


def test_or4_builtin_compdef_injected(tmp_path):
    # Regression (task 19): Or4 has no compdef in DATA; the builder
    # must inject the built-in definition and report its pins.
    from microcap_mcp.core.config import MicroCapInstall
    inst = MicroCapInstall(data_dir=tmp_path)  # empty DATA: no Or4 anywhere
    out = schematic._inject_missing_defs("[Main]\n[Circuit]\n", ["Or4"], inst)
    assert "[compdef]\nName=Or4" in out
    assert 'Pin="Out",6,2,-8,-2' in out
    assert "[shapedef]\nName=Or4" in out
    assert schematic.builtin_pin_positions("Or4", (488, 312), 0) == {
        "In0": (488, 312), "In1": (488, 320), "In2": (488, 336),
        "In3": (488, 344), "Out": (536, 328)}


def test_compute_nets_unconnected_pins_consume_node_numbers():
    from microcap_mcp.core.cirfile import parse_cir
    # JKFF-style: PREB and CLRB unconnected (no wires), then CLKB.
    text = """[compdef]
Name=JKFF
PinCnt=3
Pin="PREB",5,-3
Pin="CLRB",5,9
Pin="CLKB",0,3

[Comp]
Name=JKFF
Px=328,336

[Attr]
ON=0,0,PART
V=U1
"""
    parsed = parse_cir(text)
    nets = schematic.compute_nets(parsed)
    # All three pins unconnected (listed by coordinate).
    assert nets["unconnected_pins"] == [
        {"part": "U1", "name": "JKFF", "pin": "CLKB", "xy": [328, 360],
         "connector": False, "page": None, "predicted_node": 3},
        {"part": "U1", "name": "JKFF", "pin": "PREB", "xy": [368, 312],
         "connector": False, "page": None, "predicted_node": 1},
        {"part": "U1", "name": "JKFF", "pin": "CLRB", "xy": [368, 408],
         "connector": False, "page": None, "predicted_node": 2},
    ]
    # With a wire joining CLKB to another component the numbering
    # must still skip the two floating pins.
    text2 = text + """
[compdef]
Name=DClock
PinCnt=1
Pin="Out",9,0

[Comp]
Name=DClock
Px=256,360

[Attr]
ON=0,0,PART
V=X1

[Wire]
Pxs=328,360,328,360
"""
    # Wire is degenerate (same point) but touches CLKB's coordinate,
    # so CLKB is a net; PREB/CLRB remain unconnected.
    nets2 = schematic.compute_nets(parse_cir(text2))
    by_node = {n["predicted_node"]: n for n in nets2["nets"]}
    assert by_node[3]["pins"][0]["pin"] == "CLKB"
    # Floating PREB/CLRB carry their own predicted numbers (1, 2).
    assert {p["pin"]: p["predicted_node"] for p in nets2["unconnected_pins"]} == {
        "PREB": 1, "CLRB": 2}


def test_compute_nets_connector_pins_have_no_node_number():
    # Tie/Jumper/Short pins are wiring aids: no net, no number, and
    # they do not shift the numbering of real pins (GUI shows none).
    from microcap_mcp.core.cirfile import parse_cir
    text = """[compdef]
Name=Tie
Definition=Tie
PinCnt=1
Pin="PinA",0,0

[compdef]
Name=JKFF
PinCnt=1
Pin="CLKB",0,3

[Comp]
Name=Tie
Px=100,100

[Attr]
ON=0,0,PART
V=U1

[Comp]
Name=JKFF
Px=200,200

[Attr]
ON=0,0,PART
V=U2
"""
    nets = schematic.compute_nets(parse_cir(text))
    assert nets["unconnected_pins"] == [
        {"part": "U2", "name": "JKFF", "pin": "CLKB", "xy": [200, 224],
         "connector": False, "page": None, "predicted_node": 1}]


def test_compute_nets_jumper_merges_pins_short_keeps_separate():
    # GUI (circuit_rotations_connectors): V1 -> Jumper -> R1 is one
    # node (1); a Short diagonal's two pins are separate nodes.
    from microcap_mcp.core.cirfile import parse_cir
    text = """[compdef]
Name=Jumper
Definition=Jumper
PinCnt=2
Pin="PinA",0,0
Pin="PinB",6,0

[compdef]
Name=Short diagonal
Definition=Short
PinCnt=2
Pin="PinA",0,0
Pin="PinB",3,3

[compdef]
Name=Resistor
PinCnt=2
Pin="Plus",6,0
Pin="Minus",0,0

[Comp]
Name=Jumper
Px=100,100

[Attr]
ON=0,0,PART
V=J1

[Comp]
Name=Resistor
Px=196,100

[Attr]
ON=0,0,PART
V=R1

[Comp]
Name=Short diagonal
Px=300,100

[Attr]
ON=0,0,PART
V=SD1

[Wire]
Pxs=148,100,244,100
"""
    nets = schematic.compute_nets(parse_cir(text))
    by_node = {n["predicted_node"]: n for n in nets["nets"]}
    # Jumper PinB + Resistor Plus are one net (node 1); Resistor
    # Minus is node 2; Short diagonal pins stay unconnected/separate.
    assert {p["pin"] for p in by_node[1]["pins"]} == {"PinA", "PinB", "Plus"}
    unconn = {(p["name"], p["pin"]) for p in nets["unconnected_pins"]}
    # Resistor Minus is unconnected but still consumes node 2.
    assert ("Resistor", "Minus") in unconn
    assert {p["pin"]: p["predicted_node"] for p in nets["unconnected_pins"]}["Minus"] == 2
    # Short diagonal pins are connector-only groups: dropped, not
    # joined into one net and given no node number.
    assert not any(p["name"] == "Short diagonal"
                   for n in nets["nets"] for p in n["pins"])
    assert ("Short diagonal", "PinA") not in unconn


def test_compute_nets_predicted_node_numbers():
    from microcap_mcp.core.cirfile import parse_cir
    text = """[compdef]
Name=Sine Source
PinCnt=2
Pin="Plus",6,0
Pin="Minus",0,0

[compdef]
Name=Resistor
PinCnt=2
Pin="Plus",6,0
Pin="Minus",0,0

[Comp]
Name=Sine Source
Px=100,200

[Attr]
ON=0,0,PART
V=V1

[Comp]
Name=Resistor
Px=200,200

[Attr]
ON=0,0,PART
V=R1

[Comp]
Name=Capacitor
Px=300,200

[Attr]
ON=0,0,PART
V=C1

[Comp]
Name=Ground
Px=100,248

[Wire]
Pxs=148,200,200,200

[Wire]
Pxs=100,200,100,248

[Wire]
Pxs=248,200,300,200
"""
    nets = schematic.compute_nets(parse_cir(text))
    by_node = {n["predicted_node"]: n for n in nets["nets"]}
    # File order V1 then R1: V1 Plus net first (node 1), R1 Plus (node 2),
    # ground net node 0.  (Capacitor needs a compdef-less fallback:
    # without Pin entries it uses its origin as a pseudo-pin.)
    assert by_node[1]["pins"][0]["part"] == "V1"
    assert {p["part"] for p in by_node[2]["pins"]} == {"R1", "C1"}
    assert by_node[0]["ground"] is True


def test_dclock_template_has_no_embedded_macro_sections():
    # Regression: templates with embedded Type=Macro sections (e.g.
    # BASEBAND's Section=1 DClock definition) lose the macro
    # definition when the component region is replaced, causing
    # "Error Pin 'Out' not defined".  The builder must pick a
    # single-section template and inject the DClock compdef instead.
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic_free(
        inst, "dclock with load",
        components=[
            {"name": "DClock", "part": "X1", "px": (200, 200), "rot": 0,
             "zerowidth": "50m", "onewidth": "50m"},
            {"name": "Resistor", "part": "R1", "px": (400, 200), "rot": 0, "value": "1k"},
            {"name": "Ground", "px": (448, 248), "rot": 0},
        ],
        wires=[((272, 200), (400, 200)), ((448, 200), (448, 248))],
        analysis_limits={"transient": {"tstop": "150m", "npts": 51, "waveforms": ["v(R1)"]}},
    )
    text = result["text"]
    assert "Type=Macro" not in text
    assert "[compdef]\nName=DClock" in text
    assert "Pin=\"Out\",d,9,0" in text
    assert "V=DClock" in text
    assert "Param:ZEROWIDTH" in text


def test_build_schematic_free_rotated():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic_free(
        inst,
        "free layout",
        components=[
            {"name": "Sine Source", "part": "V1", "px": (100, 248), "rot": 3, "model": "V16SIN"},
            {"name": "Diode", "part": "D1", "px": (212, 200), "rot": 2, "model": "DGEN"},
            {"name": "Resistor", "part": "R1", "px": (340, 248), "rot": 3, "value": "470"},
            {"name": "Zener", "part": "D2", "px": (276, 200), "rot": 1,
             "model": "1N3879", "package": "DO-203AA"},
            {"name": "Ground", "px": (100, 248), "rot": 0},
        ],
        wires=[((100, 200), (164, 200)), ((276, 200), (340, 200))],
        analysis_limits={"transient": {"tstop": "100m", "npts": 1001}},
        model_lines=[".MODEL V16SIN SIN(F=50 A=70)"],
        plot_part="R1",
    )
    text = result["text"]
    # rotated components keep their Rot and explicit Px
    assert "Name=Sine Source\nPx=100,248\nRot=3" in text
    assert "Name=Diode\nPx=212,200\nRot=2" in text
    assert "Name=Resistor\nPx=340,248\nRot=3" in text
    assert "V=470" in text
    assert "Pxs=100,200,164,200" in text
    assert "Pxs=276,200,340,200" in text
    assert "Text=.MODEL V16SIN SIN(F=50 A=70)" in text
    assert "YExp=v(R1)" in text
    assert "XRng=100m,0" in text
    assert "YRng=80,-80" in text
    # zener uses MODEL + PACKAGE attributes
    assert "Name=Zener\nPx=276,200\nRot=1" in text
    assert "V=1N3879" in text
    assert "PACKAGE\nV=DO-203AA" in text
    # MODEL/PACKAGE stay hidden (no Style=8192); primary values visible
    assert "MODEL\nV=DGEN\n\n" in text
    assert "RESISTANCE\nV=470\nStyle=8192" in text
    # node numbers shown by default, as in hand-built files
    assert "Show Nodes=True" in text
    # no decorative rectangles or title text from the template
    assert "[Object]" not in text
    assert "[Grid Text]" not in text


def test_build_schematic_free_digital_and_waveforms():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic_free(
        inst,
        "digital demo",
        components=[
            {"name": "Nand2", "part": "U1", "px": (384, 176), "rot": 4,
             "digital": True},
            {"name": "JKFF", "part": "U2", "px": (328, 336), "rot": 0,
             "digital": True, "timing_model": "D0_EFF"},
            {"name": "Resistor", "part": "R1", "px": (340, 248), "rot": 3, "value": "470"},
            {"name": "Ground", "px": (100, 248), "rot": 0},
        ],
        wires=[((384, 160), (384, 176))],
        analysis_limits={"transient": {"tstop": "300m", "npts": 51,
                                       "waveforms": ["d(1)", "d(2)", "v(R1)"]}},
        stepping={"name": "R1", "from": "1k", "to": "10k", "value": "4.7k"},
    )
    text = result["text"]
    # digital defaults: TIMING MODEL / I/O MODEL / power+ground nodes
    assert "TIMING MODEL\nV=D0_GATE" in text
    assert "I/O MODEL\nV=IO_STD" in text
    assert "V=$G_DPWR" in text
    assert "V=$G_DGND" in text
    # JKFF uses its own timing model
    assert "V=D0_EFF" in text
    # three waveforms, AliasID 1..3, first two digital expressions
    assert text.count("[WaveForm]") >= 3
    assert "YExp=d(1)" in text
    assert "YExp=d(2)" in text
    assert "AliasID=3" in text
    # stepping block
    assert "[Stepping]\nAnalysis=Transient\nIndex=1\nStatus=On" in text
    assert "Name=R1\nParam=value\nFrom=1k\nTo=10k\nValue=4.7k" in text
    assert not any("unknown timing_model" in w for w in result["warnings"])


def test_unknown_timing_model_warns_do_typo(tmp_path, monkeypatch):
    # DO_EFF (letter O, as printed in some methods) is not a model;
    # warn with the D0_EFF correction instead of failing at batch.
    from microcap_mcp.core.config import MicroCapInstall
    fake = tmp_path / "tpl.cir"
    fake.write_text("[Main]\n[Circuit]\n[Comp]\nName=X\n[Wire]\n"
                    "[Schematic]\n", encoding="utf-8")
    monkeypatch.setattr(schematic, "_find_template", lambda inst, needed: fake)
    monkeypatch.setattr(schematic, "_inject_missing_defs", lambda src, needed, inst: src)
    monkeypatch.setattr(schematic, "_wire_warnings", lambda *a, **k: [])
    inst = MicroCapInstall(data_dir=tmp_path)
    result = schematic.build_schematic_free(
        inst, "t",
        [{"name": "JKFF", "part": "U1", "px": (200, 200), "rot": 0,
          "digital": True, "timing_model": "DO_EFF"}],
        [])
    assert any("unknown timing_model 'DO_EFF'" in w and "D0_EFF" in w
               for w in result["warnings"])


def test_build_schematic_free_new_primitives():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    result = schematic.build_schematic_free(
        inst, "dependent + macro primitives",
        components=[
            {"name": "VofV", "part": "E1", "px": (100, 200), "rot": 0, "value": "2"},
            {"name": "NFV", "part": "F1", "px": (200, 200), "rot": 0, "value": "5*V(X1)"},
            {"name": "LFVofV", "part": "E2", "px": (300, 200), "rot": 0,
             "laplace": "1/(1+1E-6*S)"},
            {"name": "ZVofV", "part": "E3", "px": (400, 200), "rot": 0,
             "zexp": "ZFILTER", "clock_frequency": "24K"},
            {"name": "NTVofV", "part": "E4", "px": (500, 200), "rot": 0,
             "table": "(0,0) (2,2) (5,3)"},
            {"name": "Abs", "part": "X1", "px": (600, 200), "rot": 0, "file": "ABS"},
            {"name": "Clip", "part": "X2", "px": (700, 200), "rot": 0,
             "file": "CLIP", "params": {"LOW": "-2", "HIGH": "2"}},
            {"name": "K", "part": "K1", "px": (800, 200), "rot": 0,
             "inductors": "L1 L2", "coupling": "1"},
            {"name": "TLine", "part": "T1", "px": (900, 200), "rot": 0,
             "model": "20cm50Ohm", "pcb": "20cm"},
            {"name": "User Source", "part": "U1", "px": (100, 300), "rot": 0,
             "file": "USER2.USR", "expression": "V(OUT1)"},
        ],
        wires=[],
    )
    text = result["text"]
    assert "VALUE\nV=2" in text          # VofV gain
    assert "VALUE\nV=5*V(X1)" in text    # NFV expression
    assert "LAPLACE\nV=1/(1+1E-6*S)" in text
    assert "ZEXP\nV=ZFILTER" in text
    assert "CLOCK FREQUENCY\nV=24K" in text
    assert "TABLE\nV=(0,0) (2,2) (5,3)" in text
    assert "FILE\nV=ABS" in text
    assert "Param:LOW\nV=-2" in text
    assert "Param:HIGH\nV=2" in text
    assert "INDUCTORS\nV=L1 L2" in text
    assert "COUPLING\nV=1" in text
    assert "PCB\nV=20cm" in text
    assert "EXPRESSION\nV=V(OUT1)" in text


def test_build_schematic_free_switch_and_voltage_source():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    # three-phase style Voltage Source value + 4-pin Switch (lab 3/4)
    result = schematic.build_schematic_free(
        inst,
        "three phase + switch",
        components=[
            {"name": "Voltage Source", "part": "V1", "px": (84, 336), "rot": 3,
             "value": "DC 0 AC 537.4 0 Sin 0 169.7 50 0 0 0"},
            {"name": "Switch", "part": "SW1", "px": (328, 88), "rot": 3,
             "value": "V, 32.99, 33"},
            {"name": "Resistor", "part": "R1", "px": (616, 208), "rot": 3, "value": "150"},
            {"name": "Ground", "px": (376, 240), "rot": 7},
        ],
        wires=[((328, 88), (328, 40))],
        analysis_limits={"dynamicac": {"freq": 50, "first_display": "Mag",
                                       "second_display": "PhaseDeg"},
                         "dynamicdc": {"slider_per": 10}},
    )
    text = result["text"]
    assert "Name=Voltage Source\nPx=84,336\nRot=3" in text
    assert "V=DC 0 AC 537.4 0 Sin 0 169.7 50 0 0 0" in text
    assert "Name=Switch\nPx=328,88\nRot=3" in text
    assert "V=V, 32.99, 33" in text
    assert "Pxs=328,88,328,40" in text


def test_build_schematic_free_d45_bridge():
    inst = detect_install()
    if not inst.found or not inst.data_dir:
        pytest.skip("Micro-Cap installation not found")
    # Diamond bridge from a hand-built file: D45 pins are (0,0) and
    # (5,5) grid units, so Rot=3 puts the cathode at (+40,-40) px
    # and Rot=7 at (+40,+40) px from Px.
    result = schematic.build_schematic_free(
        inst, "D45 bridge",
        components=[
            {"name": "Sine Source", "part": "V1", "px": (224, 288), "rot": 3,
             "model": "60HZ"},
            {"name": "D45", "part": "D1", "px": (344, 224), "rot": 3,
             "model": "$GENERIC", "package": "DO-203AA"},
            {"name": "D45", "part": "D2", "px": (384, 184), "rot": 7,
             "model": "$GENERIC", "package": "DO-203AA"},
            {"name": "Resistor", "part": "R1", "px": (520, 304), "rot": 5,
             "value": "470"},
            {"name": "Ground", "px": (296, 304), "rot": 7},
        ],
        wires=[((344, 224), (384, 184))],
        analysis_limits={"transient": {"tstop": "0.04", "tstep": "0.00001",
                                       "npts": 51, "waveforms": ["v(R1)", "i(R1)"]}},
        model_lines=[".MODEL 60HZ SIN (A=2.828 F=50)",
                     ".MODEL $GENERIC D (BV=500)"],
        plot_part="R1",
    )
    text = result["text"]
    assert "Name=D45\nPx=344,224\nRot=3" in text
    assert "MODEL\nV=$GENERIC\n\n" in text  # hidden, like hand-built
    assert "Show Nodes=True" in text
    assert "[Stepping]" not in text  # template stepping blocks stripped
    template_text = open(result["template"], errors="ignore").read()
    assert schematic.pin_positions(template_text, "D45", (344, 224), 3) == {
        "Anode": (344, 224), "Cathode": (384, 184)}
    assert schematic.pin_positions(template_text, "D45", (384, 184), 7) == {
        "Anode": (384, 184), "Cathode": (424, 224)}
