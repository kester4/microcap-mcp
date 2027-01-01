from microcap_mcp.core.cirfile import parse_cir, set_component_attribute

SAMPLE = """[Main]
FileType=CIR
Version=12.00

[Comp]
Name=Resistor
Px=200,200

[Attr]
ON=0,0,PART
V=R1
Style=8192

[Attr]
ON=11,11,RESISTANCE
V=1k
Style=8192

[Comp]
Name=Capacitor
Px=300,200

[Attr]
ON=0,0,PART
V=C1

[Attr]
ON=11,11,CAPACITANCE
V=1u

[Wire]
Pxs=200,200,300,200

[Limits]
Analysis=Transient
TMax=10m
NPts=51

[WaveForm]
Analysis=Transient
XExp=T
YExp=v(C1)
"""


def test_parse():
    parsed = parse_cir(SAMPLE)
    assert parsed["components"][0]["attrs"] == {"PART": "R1", "RESISTANCE": "1k"}
    assert parsed["components"][1]["name"] == "Capacitor"
    assert parsed["wires"] == [{"Pxs": "200,200,300,200"}]
    assert parsed["limits"][0]["Analysis"] == "Transient"
    assert parsed["waveforms"][0]["YExp"] == "v(C1)"


def test_parse_compdef_pins_stepping_apage():
    text = """[compdef]
Name=Nand2
PinCnt=3
Pin="In0",0,0,-8,-2
Pin="In1",0,2,-8,-1
Pin="Out",6,1,-9,-1

[APage]
Analysis=Transient
Name="MAIN"

[Stepping]
Analysis=Transient
Index=1
Status=On
Parameter Type=Component
Name=C5
Param=value
From=1u
To=101u
Value=20u
"""
    parsed = parse_cir(text)
    assert parsed["compdefs"][0]["pins"] == [
        {"name": "In0", "x": 0, "y": 0},
        {"name": "In1", "x": 0, "y": 2},
        {"name": "Out", "x": 6, "y": 1},
    ]
    assert parsed["apages"] == [{"Analysis": "Transient", "Name": '"MAIN"'}]
    assert parsed["stepping"][0]["Name"] == "C5"
    assert parsed["stepping"][0]["From"] == "1u"


def test_edit_existing_attr():
    new, changed = set_component_attribute(SAMPLE, "R1", "RESISTANCE", "4.7k")
    assert changed
    assert "V=4.7k" in new
    assert "V=1k" not in new
    # LF only: a second CRLF translation on write would break the file.
    assert "\r" not in new
    assert parse_cir(new)["components"][0]["attrs"]["RESISTANCE"] == "4.7k"


def test_edit_missing_component():
    _, changed = set_component_attribute(SAMPLE, "R99", "RESISTANCE", "1k")
    assert not changed
