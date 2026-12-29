from microcap_mcp.render import render_schematic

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
