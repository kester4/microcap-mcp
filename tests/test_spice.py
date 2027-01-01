from microcap_mcp.analysis.spice import (Component, analysis_to_directives,
                                build_spice_text, parse_spice_text)


def test_parse_spice_source_nodes():
    parsed = parse_spice_text(
        "V1 IN 0 SIN(0 5m 600 0 0 0)\nV2 VCC 0 DC 15\nR1 VCC COL 900k\n")
    by_part = {c["part"]: c for c in parsed["components"]}
    assert by_part["V1"]["nodes"] == ["IN", "0"]
    assert by_part["V1"]["value"] == "SIN(0 5m 600 0 0 0)"
    assert by_part["V2"]["nodes"] == ["VCC", "0"]
    assert by_part["R1"]["nodes"] == ["VCC", "COL"]


def test_rc_lowpass_text():
    comps = [
        Component("voltage_source", "V1", ["IN", "0"], source_type="SIN",
                  params={"voff": 0, "va": 1, "freq": 1000}),
        Component("resistor", "R1", ["IN", "OUT"], value="1k"),
        Component("capacitor", "C1", ["OUT", "0"], value="1u"),
    ]
    text = build_spice_text(
        "RC lowpass", comps,
        analyses=[{"type": "transient", "printstep": "100u", "tstop": "10m"},
                  {"type": "ac", "sweep": "LIN", "npts": 101, "fmin": 1, "fmax": "100k"}],
        print_expressions={"TRAN": ["V(IN)", "V(OUT)"], "AC": ["V(OUT)"]},
    )
    assert "V1 IN 0 SIN(0 1 1000)" in text
    assert "R1 IN OUT 1k" in text
    assert ".TRAN 100u 10m" in text
    assert ".AC LIN 101 1 100k" in text
    assert ".PRINT TRAN V(IN) V(OUT)" in text
    assert text.rstrip().endswith(".END")


def test_dc_list_and_op():
    assert analysis_to_directives({"type": "dc", "var": "V1", "sweep": "LIST",
                                   "values": [4.0, 4.5, 5.0]}) == [".DC V1 LIST 4 4.5 5"]
    assert analysis_to_directives({"type": "op"}) == [".OP"]
    assert analysis_to_directives({"type": "tf", "output": "OUT", "input": "V1"}) == [".TF OUT V1"]


def test_pulse_source():
    c = Component("voltage_source", "V1", ["IN", "0"], source_type="PULSE",
                  params={"v1": 0, "v2": 5, "td": 0, "tr": "10n", "tf": "10n", "pw": "1u", "per": "10u"})
    assert c.to_spice_line() == "V1 IN 0 PULSE(0 5 0 10n 10n 1u 10u)"


def test_sin_source_ac_and_ac_sweep_normalization():
    # SIN sources take no trailing AC component (batch: "Extra text
    # 'AC' found."); AC analysis needs a DC source with an ac param.
    import pytest
    with pytest.raises(ValueError):
        Component("voltage_source", "V1", ["IN", "0"], source_type="SIN",
                  params={"voff": 0, "va": 1, "freq": 50, "ac": 1}).to_spice_line()
    assert Component("voltage_source", "V1", ["IN", "0"], source_type="DC",
                     params={"dc": 0, "ac": "1 0"}).to_spice_line() == \
        "V1 IN 0 DC 0 AC 1 0"
    # LOG -> DEC, points per decade: 1001 total over 7.3 decades.
    assert analysis_to_directives(
        {"type": "ac", "sweep": "LOG", "npts": 1001, "fmin": 1, "fmax": "20M"}
    ) == [".AC DEC 138 1 20Meg"]


def test_dc_list_empty_and_lin_single_point_rejected():
    import pytest
    with pytest.raises(ValueError):
        analysis_to_directives({"type": "dc", "var": "V1", "sweep": "LIST"})
    with pytest.raises(ValueError):
        analysis_to_directives({"type": "dc", "var": "V1", "sweep": "LIN",
                                "start": "20", "stop": "20"})


def test_sin_aliases_and_unknown_keys_rejected():
    import pytest
    c = Component("voltage_source", "V1", ["IN", "0"], source_type="SIN",
                  params={"offset": 0, "amplitude": 66, "frequency": 50})
    assert c.to_spice_line() == "V1 IN 0 SIN(0 66 50)"
    with pytest.raises(ValueError):
        Component("voltage_source", "V1", ["IN", "0"], source_type="SIN",
                  params={"vo": 0, "value": 66, "freq": 50, "bogus": 1}).to_spice_line()


def test_sin_delay_before_phase():
    # Micro-Cap order: SIN(voff va freq delay phase damp).
    c = Component("voltage_source", "V1", ["IN", "0"], source_type="SIN",
                  params={"voff": 0, "va": 1, "freq": 50, "phase": 240})
    assert c.to_spice_line() == "V1 IN 0 SIN(0 1 50 0 240 0)"
    c2 = Component("voltage_source", "V1", ["IN", "0"], source_type="SIN",
                   params={"voff": 0, "va": 1, "freq": 50, "delay": "1m", "phase": 90, "damp": 0.1})
    assert c2.to_spice_line() == "V1 IN 0 SIN(0 1 50 1m 90 0.1)"


def test_transient_tstep_and_plot_from_print_expressions():
    assert analysis_to_directives(
        {"type": "transient", "printstep": "10u", "tstop": "80m", "tstep": "10u"}
    ) == [".TRAN 10u 80m 0 10u"]
    text = build_spice_text("t", [], analyses=[{"type": "transient"}],
                            print_expressions={"TRAN": ["V(1)", "V(2)"]})
    assert ".PLOT TRAN V(1) V(2)" in text


def test_capacitor_inductor_initial_conditions():
    c = Component("capacitor", "C1", ["OUT", "0"], value="4u", params={"ic": 33})
    assert c.to_spice_line() == "C1 OUT 0 4u IC=33"
    ind = Component("inductor", "L1", ["IN", "OUT"], value="400m", params={"initial": 0})
    assert ind.to_spice_line() == "L1 IN OUT 400m IC=0"
    # IC already embedded in the value is not duplicated.
    c2 = Component("capacitor", "C1", ["OUT", "0"], value="4u IC=33")
    assert c2.to_spice_line() == "C1 OUT 0 4u IC=33"


def test_node_count_validation():
    try:
        Component("resistor", "R1", ["IN"], value="1k").to_spice_line()
    except ValueError:
        return
    raise AssertionError("expected ValueError")
