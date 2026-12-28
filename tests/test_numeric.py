from microcap_mcp.numeric import parse_batch_doc, parse_numeric_output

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


def test_parse_batch_doc():
    doc = parse_batch_doc(DOC)
    assert doc["simulations"] == 1
    assert doc["runs"][0]["analysis"] == "/T"
    assert doc["runs"][0]["iterations"] == 208
    assert doc["errors"] == []
