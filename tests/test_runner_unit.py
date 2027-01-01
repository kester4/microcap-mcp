from pathlib import Path

from microcap_mcp.analysis.runner import _apage_names, build_batch_lines


def test_batch_line_ends_with_image_command():
    lines = build_batch_lines("rc.ckt", ["transient", "ac"],
                              defs=[{"name": "IND", "value": "1"}], nof="rc_out")
    # Micro-Cap ignores /NOF, so it is not emitted.
    assert lines[0] == 'rc.ckt /DEF "IND 1" /T /IA Page="MAIN" Output="plot.jpg"'
    assert lines[1].endswith('/A /IA Page="MAIN" Output="plot.jpg"')


def test_ac_range_single_frequency_expanded():
    from microcap_mcp.server import _ac_range
    lo, hi, npts, requested = _ac_range("50", "50", 1)
    assert requested == 50 and npts == 3 and lo != hi
    assert _ac_range("1", "100k", 101) == ("1", "100k", 101, None)


def test_batch_lines_per_analysis_image_output():
    lines = build_batch_lines(
        "lab.cir", ["transient", "ac"],
        image_output={"transient": "lab_transient_plot.jpg",
                      "ac": "lab_ac_plot.jpg"})
    assert 'Output="lab_transient_plot.jpg"' in lines[0]
    assert 'Output="lab_ac_plot.jpg"' in lines[1]


def test_normalize_wires_accepts_flat_and_pairs():
    from microcap_mcp.server import _normalize_wires
    assert _normalize_wires([[[100, 200], [148, 200]]]) == [((100, 200), (148, 200))]
    assert _normalize_wires([[100, 200, 148, 200]]) == [((100, 200), (148, 200))]
    try:
        _normalize_wires([[100, 200]])
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for malformed wire")


def test_wc_requires_output():
    try:
        build_batch_lines("x.cir", ["wc"])
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_apage_names_with_blank_lines(tmp_path):
    p = tmp_path / "x.cir"
    p.write_text(
        '[APage]\n\nAnalysis=Transient\n\nName="MAIN"\n\n\n'
        '[APage]\nAnalysis=AC\nName="MAIN"\n', encoding="utf-8")
    assert _apage_names(p) == {"transient": "MAIN", "ac": "MAIN"}
    lines = build_batch_lines("x.cir", ["transient"],
                              pages=_apage_names(p))
    assert 'Page="MAIN"' in lines[0]


def test_unknown_analysis():
    try:
        build_batch_lines("x.cir", ["dynamic_ac"])
    except ValueError:
        return
    raise AssertionError("expected ValueError")
