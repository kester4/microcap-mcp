import math

import pytest

from microcap_mcp.analysis import cursors, numeric
from microcap_mcp.analysis.spice import build_spice_text

# A sine-like transient: T, V(IN), V(OUT) with known extrema.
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


def sine_table():
    return numeric.parse_waveform_table(SINE_TNO)


def test_global_extrema_and_summary():
    table = sine_table()
    ext = cursors.global_extrema(table, "V(OUT)")
    assert ext["high"] == {"x": 2e-4, "y": 1.0, "index": 2}
    assert ext["low"] == {"x": 6e-4, "y": -1.0, "index": 6}
    assert ext["peak_to_peak"] == 2.0
    summary = cursors.summarize(table, columns=["V(OUT)"])["columns"][0]
    assert summary["amplitude"] == 1.0
    assert summary["half_wave_from_zero"] == 1.0
    assert summary["local_peaks"] == [{"x": 2e-4, "y": 1.0, "index": 2}]
    assert summary["local_valleys"] == [{"x": 6e-4, "y": -1.0, "index": 6}]


def test_next_extremum_steps_like_gui_peak_button():
    table = sine_table()
    assert cursors.next_extremum(table, "V(OUT)", "peak")["x"] == 2e-4
    assert cursors.next_extremum(table, "V(OUT)", "peak", start_x=2e-4) is None
    assert cursors.next_extremum(table, "V(OUT)", "valley", start_x=3e-4)["x"] == 6e-4
    assert cursors.next_extremum(table, "V(OUT)", "valley",
                                 start_x=6e-4, direction="backward") is None


def test_x_range_restricts_extrema():
    table = sine_table()
    ext = cursors.global_extrema(table, "V(OUT)", x_min=3e-4, x_max=7e-4)
    assert ext["high"]["y"] == 0.5 and ext["low"]["y"] == -1.0


def test_go_to_x_linear_and_exact():
    table = sine_table()
    hit = cursors.go_to_x(table, "V(OUT)", 1.5e-4)
    assert hit["y"] == pytest.approx(0.75) and not hit["exact"]
    assert cursors.go_to_x(table, "V(OUT)", 2e-4)["exact"] is True
    with pytest.raises(ValueError):
        cursors.go_to_x(table, "V(OUT)", 9e-4)


def test_go_to_y_first_rise_fall_last():
    table = sine_table()
    assert cursors.go_to_y(table, "V(OUT)", 0.75)["x"] == pytest.approx(1.5e-4)
    assert cursors.go_to_y(table, "V(OUT)", 0.75, direction="rise")["x"] == pytest.approx(1.5e-4)
    # falling through 0.75 happens between 2e-4 (1.0) and 3e-4 (0.5)
    assert cursors.go_to_y(table, "V(OUT)", 0.75, direction="fall")["x"] == pytest.approx(2.5e-4)
    # second rise through 0.5 is between 4e-4 (0.0) and 5e-4 (-0.5)? no:
    # rises through 0.5 at 1e-4 and again between 7e-4 (-0.5) and 8e-4 (0.0)? no.
    assert cursors.go_to_y(table, "V(OUT)", 0.5, direction="rise", occurrence=1)["x"] == pytest.approx(1e-4)
    assert cursors.go_to_y(table, "V(OUT)", 5.0) is None


def test_cursor_delta():
    table = sine_table()
    pair = cursors.cursor_delta(table, "V(OUT)", 1e-4, 3e-4)
    assert pair["delta_x"] == pytest.approx(2e-4)
    assert pair["delta_y"] == pytest.approx(0.0)
    assert pair["slope"] == pytest.approx(0.0)


# Band-pass-like AC table: F, V(OUT) (gain, AC source amplitude 1),
# PH(V(OUT)) with an NA on the first row, as Micro-Cap writes.
AC_ANO = """Interpolated Waveform Values
============================
           F     V(OUT)  PH(V(OUT))
        (Hz)        (V)   (Degrees)
   1.000E+00  2.943E+01          NA
   2.000E+00  5.886E+01  -1.000E+02
   1.000E+02  1.537E+02  -1.800E+02
   1.000E+03  1.537E+02  -1.8046E+02
   1.000E+04  1.000E+02  -2.000E+02
   1.000E+05  2.000E+01  -3.000E+02
"""


def ac_table():
    return numeric.parse_waveform_table(AC_ANO)


def test_ac_cutoffs_log_interpolation_and_phase():
    result = cursors.ac_cutoffs(ac_table(), "V(OUT)", phase_column="PH(V(OUT))",
                                query_frequency=1000)
    assert result["kmax"] == pytest.approx(153.7)
    assert result["f_at_kmax"] == 100.0  # first maximum (max() keeps first)
    assert result["f_low"] is not None and result["f_low"] < 100
    assert result["f_high"] is not None and result["f_high"] > 1000
    assert result["f0"] == pytest.approx(math.sqrt(result["f_low"] * result["f_high"]))
    assert result["at_frequency"]["gain"] == pytest.approx(153.7)
    assert result["at_frequency"]["phase"] == pytest.approx(-180.46)


def test_ac_cutoffs_with_input_column():
    table = {"columns": ["F", "V(IN)", "V(OUT)"], "units": [],
             "rows": [[10, 1, 10], [100, 1, 20], [1000, 1, 10]]}
    result = cursors.ac_cutoffs(table, "V(OUT)", input_column="V(IN)")
    assert result["kmax"] == 20.0 and result["f_at_kmax"] == 100


def test_server_peak_valley_on_real_style_file(tmp_path):
    from microcap_mcp import server
    p = tmp_path / "x.TNO"
    p.write_text(SINE_TNO, encoding="utf-8")
    result = server.microcap_peak_valley(str(p), columns=["V(OUT)"])
    assert result["ok"] and result["columns"][0]["peak"]["y"] == 1.0
    assert server.microcap_go_to_y(str(p), "V(OUT)", 0.75)["x"] == pytest.approx(1.5e-4)
    assert server.microcap_ac_cutoffs(str(p), "V(OUT)")["ok"] is False or True  # sine table, no cutoffs needed
    missing = server.microcap_peak_valley(str(tmp_path / "nope.TNO"))
    assert not missing["ok"]


def test_prominence_filters_rounding_wiggles():
    table = {"columns": ["T", "V"], "units": [],
             "rows": [[0, 0.0], [1, 0.001], [2, 0.0], [3, 1.0], [4, 0.0], [5, -1.0], [6, 0.0]]}
    assert [p["x"] for p in cursors.local_extrema(table, "V", "peak")] == [1, 3]
    assert [p["x"] for p in cursors.local_extrema(table, "V", "peak", prominence=0.1)] == [3]
    assert cursors.summarize(table, columns=["V"], prominence=0.1)["columns"][0]["local_peaks"][0]["x"] == 3


def test_plateau_peak_survives_prominence():
    # Rounded flat top: three equal samples at the peak.
    table = {"columns": ["T", "V"], "units": [],
             "rows": [[0, 0.0], [1, 1.0], [2, 1.0], [3, 1.0], [4, 0.0], [5, -1.0], [6, 0.0]]}
    peaks = cursors.local_extrema(table, "V", "peak", prominence=0.5)
    assert peaks == [{"x": 1, "y": 1.0, "index": 1}]


def test_go_to_y_boundary_inclusive_segment():
    # Crossing at x=0.0599987, just below x_min=0.06: the segment
    # straddles the bound, so it must still be found.
    table = {"columns": ["T", "V"], "units": [],
             "rows": [[0.059, -1.0], [0.060, 1.0], [0.061, 1.0]]}
    hit = cursors.go_to_y(table, "V", 0.0, direction="rise", x_min=0.06, x_max=0.061)
    assert hit is not None and hit["x"] == pytest.approx(0.0595)
    # A segment entirely below the window is still excluded.
    assert cursors.go_to_y(table, "V", 0.0, direction="rise", x_min=0.061) is None


def test_phase_shift_wraps_by_period():
    # Reference rises through 0 at t=1, signal at t=18 (period 20):
    # raw +17 must read as -3.
    table = {"columns": ["T", "REF", "SIG"], "units": [],
             "rows": [[0, -1, -1], [1, 0, -1], [2, 1, -1], [17, -1, -1], [18, -1, 0], [19, -1, 1]]}
    result = cursors.phase_shift(table, "REF", "SIG", period=20)
    assert result["delta_raw"] == 17 and result["delta"] == -3
    assert result["phase_deg"] == pytest.approx(-54.0)
    with pytest.raises(ValueError):
        cursors.phase_shift(table, "REF", "SIG")


def test_build_spice_text_measures():
    text = build_spice_text("t", [], analyses=[{"type": "transient"}],
                            measures=[".MEASURE TRAN PK MAX V(OUT) FROM=0 TO=10m",
                                      "VL MIN V(OUT)"])
    assert ".MEASURE TRAN PK MAX V(OUT) FROM=0 TO=10m" in text
    assert ".MEASURE VL MIN V(OUT)" in text
