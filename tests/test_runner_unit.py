from microcap_mcp.runner import build_batch_lines


def test_batch_line_ends_with_image_command():
    lines = build_batch_lines("rc.ckt", ["transient", "ac"],
                              defs=[{"name": "IND", "value": "1"}], nof="rc_out")
    assert lines[0] == 'rc.ckt /DEF "IND 1" /NOF "rc_out" /T /IA Page="Main" Output="plot.jpg"'
    assert lines[1].endswith('/A /IA Page="Main" Output="plot.jpg"')


def test_wc_requires_output():
    try:
        build_batch_lines("x.cir", ["wc"])
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_unknown_analysis():
    try:
        build_batch_lines("x.cir", ["dynamic_ac"])
    except ValueError:
        return
    raise AssertionError("expected ValueError")
