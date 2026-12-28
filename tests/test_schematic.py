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
    assert "[Object]" not in text
    assert "[Grid Text]" not in text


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
    assert "ON=22,22,PACKAGE\nV=DO-203AA" in text
    # no decorative rectangles or title text from the template
    assert "[Object]" not in text
    assert "[Grid Text]" not in text
