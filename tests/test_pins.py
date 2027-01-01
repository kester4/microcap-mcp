"""Pin geometry: compdef Pin offsets (scale 8 px/unit) transformed by Rot.

Expected positions are taken from wire endpoints in hand-built lab
schematics (NPN, Opamp, JKFF, Nand2, Stim1, Pullup, DClock).
"""
from microcap_mcp.schematic.schematic import (parse_compdef_pins, pin_position,
                                    pin_positions, _wire_warnings)

TEMPLATE = """[compdef]
Name=NPN
PinCnt=3
Pin="Collector",3,-3,4,14
Pin="Base",0,0,-18,-3
Pin="Emitter",3,3,5,1

[compdef]
Name=Opamp
PinCnt=5
Pin="Plus input",0,0,-31,-7
Pin="Minus input",0,6,-33,20
Pin="VEE",4,7,3,-5
Pin="Output",9,3,-13,-4
Pin="VCC",4,-1,5,14

[compdef]
Name=JKFF
PinCnt=7
Pin="PREB",5,-3,-14,31
Pin="CLRB",5,9,-16,-18
Pin="CLKB",0,3,19,7
Pin="J",0,0,13,7
Pin="K",0,6,12,6
Pin="Q",10,0,-20,7
Pin="QB",10,6,-27,6

[compdef]
Name=Nand2
PinCnt=3
Pin="In0",0,0,-8,-2
Pin="In1",0,2,-8,-1
Pin="Out",6,1,-9,-1

[compdef]
Name=Stim1
PinCnt=1
Pin="Out0",9,0,-5,-3

[compdef]
Name=Pullup
PinCnt=1
Pin="Digital",0,5,5,0

[compdef]
Name=DClock
PinCnt=1
Pin="Out",d,9,0

[compdef]
Name=Resistor
PinCnt=2
Pin="Pin1",0,0,0,0
Pin="Pin2",6,0,0,0

[Circuit]
"""


def test_parse_compdef_pins_skips_digital_marker():
    assert parse_compdef_pins(TEMPLATE, "DClock") == [("Out", 9, 0)]
    assert parse_compdef_pins(TEMPLATE, "NPN") == [
        ("Collector", 3, -3), ("Base", 0, 0), ("Emitter", 3, 3)]


def test_npn_rot0():
    # 1.cir: NPN Px=456,320; wires end at (456,320) Base, (480,296)
    # Collector, (480,344) Emitter.
    pins = pin_positions(TEMPLATE, "NPN", (456, 320), 0)
    assert pins["Base"] == (456, 320)
    assert pins["Collector"] == (480, 296)
    assert pins["Emitter"] == (480, 344)


def test_opamp_rot4():
    # circuit2.cir: Opamp Px=272,360 Rot=4; wires end at (272,312)
    # Minus input and (344,336) Output.
    pins = pin_positions(TEMPLATE, "Opamp", (272, 360), 4)
    assert pins["Minus input"] == (272, 312)
    assert pins["Output"] == (344, 336)
    assert pins["Plus input"] == (272, 360)


def test_jkff_rot0():
    # 6-12-a.cir: JKFF Px=328,336; J (328,336), CLKB (328,360),
    # K (328,384), PREB (368,312), CLRB (368,408).
    pins = pin_positions(TEMPLATE, "JKFF", (328, 336), 0)
    assert pins["J"] == (328, 336)
    assert pins["CLKB"] == (328, 360)
    assert pins["K"] == (328, 384)
    assert pins["PREB"] == (368, 312)
    assert pins["CLRB"] == (368, 408)


def test_nand2_rot4():
    # and-not.cir: Nand2 Px=384,176 Rot=4; In1 (384,160), Out (432,168).
    pins = pin_positions(TEMPLATE, "Nand2", (384, 176), 4)
    assert pins["In1"] == (384, 160)
    assert pins["Out"] == (432, 168)


def test_stim1_and_pullup():
    # 7-10.cir: Stim1 Px=48,424 Rot=4 -> Out0 (120,424);
    # Pullup Px=160,240 Rot=6 -> Digital (160,280).
    assert pin_positions(TEMPLATE, "Stim1", (48, 424), 4)["Out0"] == (120, 424)
    assert pin_positions(TEMPLATE, "Pullup", (160, 240), 6)["Digital"] == (160, 280)


def test_rot_transform_table():
    # far-pin direction for a (6,0) pin: 0/4 right, 1/7 down,
    # 2/6 left, 3/5 up (48 px from origin).
    expected = {0: (148, 200), 1: (100, 248), 2: (52, 200), 3: (100, 152),
                4: (148, 200), 5: (100, 152), 6: (52, 200), 7: (100, 248)}
    for rot, pos in expected.items():
        assert pin_position((100, 200), rot, (6, 0)) == pos


def test_wire_warnings_short_and_interior_pin():
    comps = [{"name": "Resistor", "part": "R1", "px": (100, 200), "rot": 0},
             {"name": "Resistor", "part": "R2", "px": (100, 300), "rot": 0}]
    # R1 pins: (100,200) and (148,200); wire joining both shorts R1.
    w = _wire_warnings(comps, [((100, 200), (148, 200))], TEMPLATE)
    assert any("short circuit" in s and "R1" in s for s in w)
    # Pin of R2 in the interior of a horizontal wire.
    w = _wire_warnings(comps, [((100, 300), (200, 300))], TEMPLATE)
    assert any("interior" in s for s in w)
    # Elbow junction (endpoint on no pin) is legitimate: no warning.
    assert _wire_warnings(comps, [((100, 200), (110, 200))], TEMPLATE) == []
