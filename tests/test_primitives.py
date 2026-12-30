import pytest

from microcap_mcp import primitives, schematic
from microcap_mcp.config import MicroCapInstall, detect_install

CMP = """[group]
Name="Analog Primitives"

[group]
Name="Passive Components"

[compdef]
Name=Resistor
Definition=R
Shape=Resistor
Label Offset=0,0,0,0
PinCnt=2
Pin="Plus",6,0
Pin="Minus",0,0

[group]
Name="Transformers"

[compdef]
Name=Three_Phase_Y_to_Y
Definition=Subckt
Shape=Three_Phase_Y_to_Y
Pin="A",0,0
Pin="B",0,32

[group]
End="Transformers"

[group]
End="Passive Components"

[group]
Name="SMPS"

[group]
Name="Controller"

[compdef]
Name=TL494
Definition=Subckt
Shape=TL494
Pin="PinA",0,0
Pin="PinB",1,0

[group]
End="Controller"
[group]
End="SMPS"
[group]
End="Analog Primitives"

[group]
Name="Digital Primitives"

[group]
Name="Standard Gates"

[compdef]
Name=And2
Definition=AND
Shape=And.root
Pin="In1",0,0
Pin="In2",0,16
Pin="Out",10,0

[group]
End="Standard Gates"

[group]
Name="AtoD Converters"

[compdef]
Name=AtoD4
Definition=ADC
Shape=ATOD04
Pin="PinA",-2,4

[group]
End="AtoD Converters"
[group]
End="Digital Primitives"

[group]
Name="Digital Primitives"

[group]
Name="Digital Filter Macros"

[compdef]
Name=Add2
Definition=Macro
Shape=Add2
Pin="In1",0,0
Pin="Out",10,0

[group]
End="Digital Filter Macros"
[group]
End="Digital Primitives"
"""

SHP = """[shapedef]
Name=Resistor
Line=0,0,48,0

[shapedef]
Name=Three_Phase_Y_to_Y
Block=16,-16,128,112,0,8
BlockLine="Line",0,0
BlockLine="Line",0,32
BlockLine="Line",144,96
FColor=None
Text="Three Phase \\n    Y to Y"
TextInfo=40,25,111,53 , -11,0,"Arial"

[shapedef]
Name=ATOD04
Block=0,24,64,136,0,14
BlockLine="None",-16,32
BlockLine="Line",-16,64
BlockLine="Line",80,32
FColor=None
Line=32,137,32,153
"""


def _install(tmp_path):
    (tmp_path / "Standard.cmp").write_text(CMP, encoding="utf-8", newline="\n")
    (tmp_path / "standard.shp").write_text(SHP, encoding="utf-8", newline="\n")
    return MicroCapInstall(home=tmp_path)


def test_parse_cmp_groups_pins_and_shapes(tmp_path):
    prim = primitives.Primitives(_install(tmp_path))
    assert prim.available()
    assert prim.info("Resistor")["group_path"] == ("Analog Primitives", "Passive Components")
    assert prim.pins("And2")[0] == ("In1", 0, 0)
    assert prim.label_offset("Resistor") == (0, 0)
    # Text/TextInfo kept verbatim, FColor dropped
    block = prim.shape_block("Three_Phase_Y_to_Y")
    assert 'Text="Three Phase \\n    Y to Y"' in block
    assert "TextInfo=40,25" in block
    assert "FColor" not in block


def test_red_names_use_second_path_level(tmp_path):
    prim = primitives.Primitives(_install(tmp_path))
    names = [(cat, sub, name) for cat, _top, sub, name in prim.red_names()]
    assert ("Passive Components", "Passive Components", "Resistor") in names
    assert ("Passive Components", "Transformers", "Three_Phase_Y_to_Y") in names
    assert ("SMPS", "Controller", "TL494") in names
    assert ("AtoD Converters", "AtoD Converters", "AtoD4") in names
    assert ("Digital Filter Macros", "Digital Filter Macros", "Add2") in names


def test_is_digital_by_group_and_definition(tmp_path):
    prim = primitives.Primitives(_install(tmp_path))
    assert prim.is_digital("And2")
    assert prim.is_digital("AtoD4")
    assert not prim.is_digital("Resistor")
    assert not prim.is_digital("NoSuchPart")


def test_inject_missing_defs_from_standard(tmp_path):
    inst = _install(tmp_path)
    out = schematic._inject_missing_defs(
        "[Main]\n[Circuit]\n", ["Three_Phase_Y_to_Y", "AtoD4"], inst)
    assert "[compdef]\nName=Three_Phase_Y_to_Y" in out
    assert "[compdef]\nName=AtoD4" in out
    assert "[shapedef]\nName=Three_Phase_Y_to_Y" in out
    assert "[shapedef]\nName=ATOD04" in out
    assert "TextInfo=40,25" in out
    assert out.index("[Circuit]") > out.index("[compdef]")


def test_lookup_pin_positions_uses_standard_cmp(tmp_path):
    inst = _install(tmp_path)
    pins = schematic.lookup_pin_positions(inst, "AtoD4", (200, 200), 0)
    assert pins == {"PinA": (184, 232)}  # -2,4 units * 8 px


def test_render_block_shape_and_textinfo():
    from microcap_mcp.render import render_schematic

    cir = """[Main]
Version=12.00

[shapedef]
Name=ATOD04
Block=0,24,64,136,0,14
BlockLine="None",-16,32
BlockLine="Line",-16,64
BlockLine="Line",80,32
FColor=None
Line=32,137,32,153

[compdef]
Name=AtoD4
Shape=ATOD04
Pin="PinA",-2,4

[Circuit]

[Comp]
Name=AtoD4
Px=300,300

[Attr]
ON=0,0,PART
V=U1
Style=8192

[Schematic]
"""
    data, info = render_schematic(cir, scale=2)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["components"] == 1 and info["warnings"] == []


def test_real_install_gallery_and_digital_defaults():
    inst = detect_install()
    if not inst.found or not inst.data_dir or not (inst.home / "Standard.cmp").is_file():
        pytest.skip("Micro-Cap installation not found")
    prim = primitives.load_primitives(inst)
    red = prim.red_names()
    assert len(red) >= 270  # 280 leaves across the 23 red categories
    assert {r[0] for r in red} >= {"SMPS", "AtoD Converters", "Connectors"}
    # And2 placed without "digital": True still gets the digital set
    result = schematic.build_schematic_free(
        inst, "auto digital",
        components=[{"name": "And2", "part": "U1", "px": (200, 200), "rot": 0}],
        wires=[])
    block = result["text"].split("[Comp]\nName=And2")[1].split("[Comp]")[0]
    assert "TIMING MODEL" in block and "IO_LEVEL" in block
    # Add2 (Definition=Macro) gets FILE=<name> by default
    result = schematic.build_schematic_free(
        inst, "macro default",
        components=[{"name": "Add2", "part": "U1", "px": (200, 200), "rot": 0}],
        wires=[])
    block = result["text"].split("[Comp]\nName=Add2")[1].split("[Comp]")[0]
    assert "ON=0,0,FILE" in block or "FILE" in block
    assert "V=Add2" in block
