import pytest

from microcap_mcp import numeric, waveform

SINE_TNO = """Interpolated Waveform Values
============================
           T       V(IN)      V(OUT)
      (Secs)         (V)         (V)
   0.000E+00   0.000E+00   0.000E+00
   1.000E-04   1.000E+00   0.500E+00
   2.000E-04   0.000E+00   1.000E+00
   3.000E-04  -1.000E+00   0.500E+00
   4.000E-04   0.000E+00   0.000E+00
   5.000E-04   1.000E+00  -0.500E+00
   6.000E-04   0.000E+00  -1.000E+00
   7.000E-04  -1.000E+00  -0.500E+00
   8.000E-04   0.000E+00   0.000E+00
"""

DIGITAL_TNO = """Interpolated Waveform Values
============================
           T       D(1)      D(2)
      (Secs)         (V)         (V)
   0.000E+00   0.000E+00   1.000E+00
   1.000E-08   1.000E+00   1.000E+00
   2.000E-08   1.000E+00   0.000E+00
   3.000E-08   0.000E+00   0.000E+00
   4.000E-08   0.000E+00   1.000E+00
"""

CIR_DEFS = """[WaveForm]
Analysis=Transient
Plt=1
XExp=T
YExp=V(OUT)
XRng=8e-4
YRng=120,-80
Enable=Enable
Line Color=#FF0000

[WaveForm]
Analysis=Transient
Plt=1
XExp=T
YExp=V(IN)
Enable=Hide
Line Color=#0000FF

[WaveForm]
Analysis=Transient
Plt=1
XExp=T
YExp=D(9)
Enable=Enable
Line Color=#00FF00
"""


def test_render_plain_analog():
    data, info = waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                          title="sine.cir")
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["columns"] == ["V(IN)", "V(OUT)"]
    assert info["digital"] is False
    assert info["x_range"] == [0.0, 8e-4]
    assert info["markers"] == []
    assert info["size"][0] == 1520


def test_render_peak_valley_markers():
    data, info = waveform.render_waveform(
        numeric.parse_waveform_table(SINE_TNO), markers="peak_valley")
    kinds = {(m["column"], m["kind"]) for m in info["markers"]}
    assert ("V(OUT)", "High") in kinds
    assert ("V(OUT)", "Low") in kinds
    # A local Peak/Valley coincident with the global High/Low is not
    # duplicated (one marker per point); V(IN)'s second peak (5e-4)
    # is still reported as Peak.
    assert ("V(IN)", "Peak") in kinds
    points = [(m["column"], m["x"], m["y"]) for m in info["markers"]]
    assert len(points) == len(set(points))
    assert len(data) > 0


def test_render_high_low_only():
    _, info = waveform.render_waveform(
        numeric.parse_waveform_table(SINE_TNO), markers="high_low")
    assert {m["kind"] for m in info["markers"]} == {"High", "Low"}


def test_render_cursors_footer():
    _, info = waveform.render_waveform(
        numeric.parse_waveform_table(SINE_TNO), cursors_pair=(0.0, 2e-4))
    assert info["cursors"]["left_x"] == 0.0
    row = info["cursors"]["columns"][0]
    assert row["column"] == "V(IN)"
    assert row["left"] == 0.0 and row["right"] == 0.0
    assert row["delta"] == 0.0
    assert info["cursors"]["columns"][1]["left"] == 0.0
    assert info["cursors"]["columns"][1]["right"] == 1.0
    assert info["cursors"]["columns"][1]["delta"] == 1.0


def test_render_digital_lanes():
    _, info = waveform.render_waveform(numeric.parse_waveform_table(DIGITAL_TNO),
                                       markers="high_low")
    assert info["digital"] is True
    assert info["y_range"] is None
    assert {m["column"] for m in info["markers"]} == {"D(1)", "D(2)"}


def test_render_with_cir_defs():
    defs = waveform.parse_waveform_defs(CIR_DEFS)
    assert len(defs) == 3
    _, info = waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                       defs=defs)
    # V(IN) is Hide, D(9) is not in the table: only V(OUT) remains.
    assert info["columns"] == ["V(OUT)"]
    # XRng / YRng from the first visible definition.
    assert info["x_range"] == [0.0, 8e-4]
    assert info["y_range"] == [120.0, -80.0]


def test_render_explicit_y_range():
    _, info = waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                       y_range=(120.0, -80.0))
    assert info["y_range"] == [120.0, -80.0]


def test_render_bad_markers_rejected():
    with pytest.raises(ValueError):
        waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                 markers="bogus")


def test_render_cursor_columns_and_mode():
    # Peak mode: Left on the first local peak, Right on the next.
    _, info = waveform.render_waveform(
        numeric.parse_waveform_table(SINE_TNO), columns=["V(OUT)"],
        cursor_mode="peak", left_column="V(OUT)", right_column="V(OUT)")
    assert info["cursors"]["left_x"] == 2e-4
    # V(OUT) has a single local peak: both cursors land on it.
    assert info["cursors"]["right_x"] == 2e-4
    assert info["cursors"]["left_column"] == "V(OUT)"
    # Explicit pair wins over cursor_mode.
    _, info = waveform.render_waveform(
        numeric.parse_waveform_table(SINE_TNO), cursor_mode="peak",
        cursors_pair=(0.0, 8e-4))
    assert info["cursors"]["left_x"] == 0.0


def test_render_missing_table_rejected():
    with pytest.raises(ValueError):
        waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                 columns=["NOPE"])
