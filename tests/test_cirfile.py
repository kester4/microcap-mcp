from microcap_mcp.cirfile import parse_cir, set_component_attribute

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


def test_edit_existing_attr():
    new, changed = set_component_attribute(SAMPLE, "R1", "RESISTANCE", "4.7k")
    assert changed
    assert "V=4.7k" in new
    assert "V=1k" not in new


def test_edit_missing_component():
    _, changed = set_component_attribute(SAMPLE, "R99", "RESISTANCE", "1k")
    assert not changed
