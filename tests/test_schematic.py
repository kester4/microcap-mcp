import pytest

from microcap_mcp import schematic
from microcap_mcp.config import detect_install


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
    assert "TMax=10m" in text
    assert "YExp=v(C1)" in text
    # chain wires: source far pin -> R1, R1 far pin -> C1 (64 px step)
    assert "Pxs=148,200,164,200" in text
    assert "Pxs=212,200,228,200" in text
