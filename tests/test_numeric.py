from microcap_mcp.analysis.numeric import parse_batch_doc, parse_numeric_output

TNO = """********************************************************************************
***                        Transient Analysis of RC                           ***
********************************************************************************
Limits
======
Maximum Run Time           10M
Number of Points           101

Temperature=27

Interpolated Waveform Values
============================
           T       V(IN)      V(OUT)
      (Secs)         (V)         (V)
   0.000E+00   0.000E+00   0.000E+00
   1.000E-04   5.797E-01   3.136E-02
   2.000E-04   9.191E-01   1.021E-01

DC Operating Point Voltages
===========================
Node         Voltage  Node         Voltage
IN            0.00   OUT           0.00
"""

DOC = """C:\\work\\batch.bat 28-Dec-26 18:15:09
RC.CKT    /T      2         208          0         104     0.140
Total Simulations		          1
Total runs with Error/Warnings 0
"""


def test_parse_numeric():
    parsed = parse_numeric_output(TNO)
    assert parsed["limits"]["Maximum Run Time"] == "10M"
    assert parsed["waveform_table"]["columns"] == ["T", "V(IN)", "V(OUT)"]
    assert parsed["waveform_table"]["count"] == 3
    assert parsed["waveform_table"]["rows"][1] == [0.0001, 0.5797, 0.03136]
    assert parsed["operating_point_voltages"] == {"IN": 0.0, "OUT": 0.0}


def test_parse_digital_states():
    text = """DC Operating Point Digital States
=================================
Node     State Node     State Node     State
1        0     2        1     3        0

"""
    assert parse_numeric_output(text)["operating_point_digital_states"] == {
        "1": 0, "2": 1, "3": 0}


DDNO = """********************************************************************************
***                         Dynamic DC of circuit1-1                         ***
********************************************************************************

Temperature=27

DC Operating Point Voltages
===========================
Node         Voltage  Node         Voltage  Node         Voltage
1           299.991u  2           -20.000   3            25.000


Operating Point for Devices of Type Resistor
============================================
Instance:                R1            R2      METER1.R
V                   20.000       -25.000       299.991u
Power DC Terms:
PD                   4.000        12.500
"""

DANO = """********************************************************************************
***                            Dynamic AC of 3-1                             ***
********************************************************************************

Temperature=27

AC Voltages at Frequency=50 (Mag)
=================================
Node         Voltage  Node         Voltage  Node         Voltage
1              537.4  2              537.4  3              537.4


AC values for Resistor (Mag)
============================
Instance:                R1            R2            R3

Power AC Terms:
PD                  962.663        2.888K       962.663

AC Pin Currents:
Ir                    3.583        10.748
"""


def test_parse_dynamic_dc_output():
    parsed = parse_numeric_output(DDNO)
    assert parsed["header"]["analysis"] == "Dynamic DC"
    assert parsed["header"]["circuit"] == "circuit1-1"
    assert parsed["operating_point_voltages"] == {"1": 299.991e-6, "2": -20.0, "3": 25.0}
    table = parsed["device_tables"][0]
    assert table["instances"] == ["R1", "R2", "METER1.R"]
    assert table["rows"]["V"]["R1"] == "20.000"
    assert table["rows"]["PD"]["R2"] == "12.500"


def test_parse_dynamic_ac_output():
    parsed = parse_numeric_output(DANO)
    assert parsed["header"]["analysis"] == "Dynamic AC"
    assert parsed["ac_voltages"][0]["frequency"] == "50"
    assert parsed["ac_voltages"][0]["voltages"] == {"1": "537.4", "2": "537.4", "3": "537.4"}
    tables = {t["heading"]: t for t in parsed["device_tables"]}
    assert tables["AC values for Resistor (Mag)"]["rows"]["PD"]["R2"] == "2.888K"
    assert tables["AC Pin Currents"]["rows"]["Ir"]["R1"] == "3.583"


def test_parse_digital_states_with_x():
    # Regression (task 04): floating nodes report X; they must not
    # truncate the rest of the line.
    text = """DC Operating Point Digital States
=================================
Node     State Node     State Node     State Node     State Node     State
1        X     2        X     3        0     4        1     5        0
6        0     7        1     8        1     9        1

"""
    assert parse_numeric_output(text)["operating_point_digital_states"] == {
        "1": None, "2": None, "3": 0, "4": 1, "5": 0,
        "6": 0, "7": 1, "8": 1, "9": 1}


def test_parse_batch_doc():
    doc = parse_batch_doc(DOC)
    assert doc["simulations"] == 1
    assert doc["runs"][0]["analysis"] == "/T"
    assert doc["runs"][0]["iterations"] == 208
    assert doc["errors"] == []
