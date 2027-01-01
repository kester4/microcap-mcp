import pytest

from microcap_mcp.analysis import numeric, waveform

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
    assert info["size"][0] == 1520
    # Default markers="peak_valley": Left on the first peak of the
    # first curve, Right on the first peak of the second curve, with
    # yellow tags in the PNG (as in the protocol screenshots).
    assert info["cursors"]["left_x"] == 1e-4
    assert info["cursors"]["right_x"] == 2e-4
    assert info["cursors"]["left_column"] == "V(IN)"
    assert info["cursors"]["right_column"] == "V(OUT)"
    assert {m["kind"] for m in info["markers"]} >= {"High", "Low", "Peak", "Valley"}
    from io import BytesIO

    from PIL import Image
    img = Image.open(BytesIO(data)).convert("RGB")
    assert sum(1 for p in img.getdata() if p == (255, 255, 0)) > 100


def test_render_markers_none_has_no_cursors():
    _, info = waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                       markers="none")
    assert info["markers"] == []
    assert info["cursors"] is None


def test_render_single_curve_peak_valley_cursors():
    # One curve with several peaks: Left on the first peak, Right on
    # the second (period measurement, as in the lab_4 screenshots).
    _, info = waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                       columns=["V(IN)"])
    assert info["cursors"]["left_x"] == 1e-4
    assert info["cursors"]["right_x"] == 5e-4
    assert info["cursors"]["left_column"] == "V(IN)"
    assert info["cursors"]["right_column"] == "V(IN)"


def test_render_decay_cursors_peak_and_efold():
    # Single-peak decay (lab_4 RC): Left on the peak, Right on the
    # first falling crossing of peak/e, so Delta is tau.
    import math

    rows = [[0.0, 0.0], [1e-3, 33.0]]
    for k in range(2, 9):
        rows.append([k * 1e-3, 33.0 * math.exp(-(k - 1) * 1e-3 / 2e-3)])
    table = {"columns": ["T", "v(2)"], "units": ["(Secs)", "(V)"], "rows": rows}
    _, info = waveform.render_waveform(table)
    assert info["cursors"]["left_x"] == 1e-3
    assert abs(info["cursors"]["right_x"] - 3e-3) < 1.5e-4
    right = info["cursors"]["columns"][0]
    assert abs(right["right"] - 33.0 / math.e) < 0.05
    assert info["cursors"]["left_column"] == "v(2)"
    assert info["cursors"]["right_column"] == "v(2)"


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


def test_render_two_curves_coincident_peaks_right_at_end():
    # Rectifier plot (sem5_lab6): input sine and half-wave output peak
    # at the same x, so Right goes to the last sample, as in the GUI
    # screenshots, instead of collapsing onto the Left cursor.
    import math
    rows = []
    for i in range(401):
        t = i * 1e-4
        v1 = 70.0 * math.sin(2 * math.pi * 50 * t)
        v2 = 69.0 * math.sin(2 * math.pi * 50 * t) if t < 0.01 else 0.0
        rows.append([t, v1, v2])
    table = {"columns": ["T", "V(1)", "V(2)"],
             "units": ["(Secs)", "(V)", "(V)"], "rows": rows}
    _, info = waveform.render_waveform(table, width=1255)
    assert info["cursors"]["left_x"] == pytest.approx(0.005)
    assert info["cursors"]["right_x"] == pytest.approx(0.04)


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
    # XRng from the first visible definition; YRng 120,-80 is stale
    # for amplitude-1 data (span ratio < 10%) -> GUI Auto range.
    assert info["x_range"] == [0.0, 8e-4]
    assert info["y_range"] == [1.5, -1.0]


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


def test_render_multi_plt_groups():
    # Two Plt groups -> two stacked plots, each with its own Y range.
    defs = [
        {"plt": "1", "page": "AND", "yexp": "v(1)", "xrng": "0.15,1e-6",
         "yrng": "8,-2", "grid_x": "0.03", "grid_y": "2",
         "line_color": "#0000FF", "enable": "Enable"},
        {"plt": "2", "page": "AND", "yexp": "v(2)", "xrng": "0.15,1e-6",
         "yrng": "7.5", "grid_x": "0.03", "grid_y": "1.5",
         "line_color": "#FF0000", "enable": "Enable"},
    ]
    rows = [[i * 0.005, 5.0 if 0.05 <= i * 0.005 <= 0.1 else 0.0,
             1.0] for i in range(31)]
    table = {"columns": ["T", "v(1)", "v(2)"], "units": ["(Secs)", "(V)", "(V)"],
             "rows": rows}
    _, info = waveform.render_waveform(table, title="c.cir", defs=defs)
    assert info["groups"] == [
        {"page": "AND", "columns": ["v(1)"]},
        {"page": "AND", "columns": ["v(2)"]},
    ]
    assert info["x_range"] == [1e-6, 0.15]
    assert info["y_range"] == [8.0, -2.0]


def test_render_dec_lane():
    rows = [[i * 1e-8, 1.0 if i % 2 else 0.0, i % 16] for i in range(33)]
    table = {"columns": ["T", "d(1)", "dec(17,13,9,5)"],
             "units": ["(Secs)", "(V)", "(V)"], "rows": rows}
    data, info = waveform.render_waveform(table, width=1255)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["digital"] is True


def test_render_dec_lane_five_bit():
    # 5-bit counter: dec reaches 16; repeated samples must still be
    # one diamond lane, not an analog bar (sem5_lab5 K=17).
    rows = [[i * 1e-9, float(i % 2), min(i // 20, 16)]
            for i in range(400)]
    table = {"columns": ["T", "d(1)", "dec(21,17,13,9,5)"],
             "units": ["(Secs)", "(V)", "(V)"], "rows": rows}
    data, info = waveform.render_waveform(table, width=1255)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["digital"] is True


def test_render_digital_cursor_snaps_to_sample():
    # Cursors between samples: digital readouts snap to the nearest
    # data point (GUI shows 0/1, never an interpolated 0.5).
    _, info = waveform.render_waveform(
        numeric.parse_waveform_table(DIGITAL_TNO), width=1255,
        cursors_pair=(2.5e-8, 3.5e-8), left_column="D(1)",
        right_column="D(1)")
    cols = {c["column"]: c for c in info["cursors"]["columns"]}
    assert (cols["D(1)"]["left"], cols["D(1)"]["right"]) == (1.0, 0.0)
    assert (cols["D(2)"]["left"], cols["D(2)"]["right"]) == (0.0, 1.0)


def test_render_disparate_scales_split_into_panes():
    # Input +/-1 vs output +/-28 (sem5_lab1 transient): separate
    # stacked panes, each with its own Y range, shared cursor pair
    # (first peak of each curve).
    import math

    rows = []
    for i in range(25):
        t = i * 4e-4
        rows.append([t, math.sin(2 * math.pi * t / 1.6e-3),
                     28.0 * math.sin(2 * math.pi * t / 1.6e-3 + math.pi)])
    table = {"columns": ["T", "V(IN)", "V(OUT)"],
             "units": ["(Secs)", "(V)", "(V)"], "rows": rows}
    _, info = waveform.render_waveform(table)
    assert info["groups"] == [
        {"page": "", "columns": ["V(IN)"]},
        {"page": "", "columns": ["V(OUT)"]},
    ]
    assert info["cursors"]["left_x"] == pytest.approx(4e-4)
    assert info["cursors"]["right_x"] == pytest.approx(1.2e-3)


def test_render_log_single_peak_cursors_on_peak():
    # AC magnitude with one maximum: both cursors on the peak
    # (no peak/e fall — that is a time-domain tau measurement).
    import math

    rows = [[10.0 ** (i / 20.0), 10.0 * math.exp(-((i - 20) ** 2) / 40.0)]
            for i in range(41)]
    table = {"columns": ["F", "V(OUT)"], "units": ["(Hz)", "(V)"],
             "rows": rows}
    _, info = waveform.render_waveform(table, log_x=True)
    assert info["cursors"]["left_x"] == info["cursors"]["right_x"] == 10.0 ** 1.0


def test_render_separate_panes_option():
    # Same amplitudes: combined by default, one pane per curve with
    # separate_panes=True (per-expression Scope windows).
    table = numeric.parse_waveform_table(SINE_TNO)
    _, info = waveform.render_waveform(table)
    assert info["groups"] == [{"page": "", "columns": ["V(IN)", "V(OUT)"]}]
    _, info = waveform.render_waveform(table, separate_panes=True)
    assert info["groups"] == [
        {"page": "", "columns": ["V(IN)"]},
        {"page": "", "columns": ["V(OUT)"]},
    ]
    assert info["cursors"]["left_x"] == 1e-4
    assert info["cursors"]["right_x"] == 2e-4


def test_render_na_first_row_no_crash():
    # AC tables start PH(...) with 'NA' (undefined phase at F=1).
    # peak_valley cursors land on x=1, outside PH's numeric range;
    # the footer must skip that series instead of IndexError.
    rows = [[1.0, 1.0, 17.0, "NA"], [1.017, 1.0, 17.0, 180.0],
            [1.1, 1.0, 16.0, 175.0], [1.5, 1.0, 10.0, 120.0],
            [2.0, 1.0, 1.0, 0.0]]
    table = {"columns": ["F", "V(IN)", "V(OUT)", "PH(V(OUT))"],
             "units": ["(Hz)", "(V)", "(V)", "(Degrees)"], "rows": rows}
    data, info = waveform.render_waveform(table, log_x=True)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert info["cursors"] is not None
    assert [c["column"] for c in info["cursors"]["columns"]] == ["V(IN)", "V(OUT)"]


def test_render_missing_table_rejected():
    with pytest.raises(ValueError):
        waveform.render_waveform(numeric.parse_waveform_table(SINE_TNO),
                                 columns=["NOPE"])
