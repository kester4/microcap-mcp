import pytest

from microcap_mcp.schematic import schematic
from microcap_mcp.core.config import detect_install


def test_d45_diagonal_pins():
    inst = detect_install()
    if not inst.found:
        pytest.skip("Micro-Cap installation not found")
    from microcap_mcp.schematic import primitives
    prim = primitives.load_primitives(inst)
    block = prim.compdef_block("D45")
    assert block and 'Pin="Anode",0,0' in block and 'Pin="Cathode",5,5' in block
    # rot 3: cathode up-right; rot 7: down-right
    assert schematic.pin_positions(block, "D45", (300, 300), 3)["Cathode"] == (340, 260)
    assert schematic.pin_positions(block, "D45", (300, 300), 7)["Cathode"] == (340, 340)
