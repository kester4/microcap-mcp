from microcap_mcp.server import (_cir_dc_source, _component_from_dict,
                                 _default_printstep, microcap_run_analysis,
                                 microcap_run_operating_point)
from microcap_mcp.analysis.spice import source_dc_value, validate_print_expressions

CKT = "* t\nV1 IN 0 DC 20\nV2 OUT 0 DC 25\nR1 IN OUT 100\nR3 OUT 0 25\nQ1 OUT IN 0 2N2222\n.END\n"


def test_validate_print_expressions():
    assert validate_print_expressions(CKT, ["I(R1)", "v(IN)"]) == []
    problems = validate_print_expressions(CKT, ["I(RSC)", "I(R1)"])
    assert len(problems) == 1 and "RSC" in problems[0]
    # v() may name nodes, not only parts
    assert validate_print_expressions(CKT, ["v(OUT)", "ph(v(OUT))"]) == []
    # Bare I(Q1) is illegal; a terminal is required.
    assert validate_print_expressions(CKT, ["I(Q1)"])
    assert validate_print_expressions(CKT, ["I(Q1,C)"]) == []


def test_source_dc_value():
    assert source_dc_value(CKT, "V1") == 20.0
    assert source_dc_value(CKT, "v2") == 25.0
    assert source_dc_value(CKT, "R1") is None


def test_cir_dc_source():
    assert _cir_dc_source("[Limits]\nAnalysis=DC\nI1=V1\nNPts=51\n") == "V1"
    assert _cir_dc_source("[Limits]\nAnalysis=Transient\nTMax=10m\n") is None
    # Template default: I1 present but unset.
    assert _cir_dc_source("[Limits]\nAnalysis=DC\nI1=NONE\n") is None


def test_run_analysis_op_rejected_with_guidance():
    result = microcap_run_analysis("nonexistent.ckt", ["op"])
    assert result["ok"] is False
    assert "microcap_run_operating_point" in result["error"]


def test_default_printstep_from_npts_tstop():
    assert _default_printstep("x.ckt", "10m", 101) == "100u"
    assert _default_printstep("x.ckt", "150m", 51) == "3m"
    assert _default_printstep("x.ckt", "10m", 1) == "1u"


def test_x_name_rejected_for_voltage_source():
    import pytest
    with pytest.raises(ValueError, match="X\\* names are subckt"):
        _component_from_dict({"kind": "voltage_source", "part": "X5",
                              "nodes": ["IN", "0"], "source_type": "SIN",
                              "params": {"va": 1, "freq": 50}})


def test_run_operating_point_cir_rejected(tmp_path):
    f = tmp_path / "x.cir"
    f.write_text("[Main]\n", encoding="utf-8")
    result = microcap_run_operating_point(str(f))
    assert result["ok"] is False and ".ckt" in result["error"]
