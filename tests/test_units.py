from microcap_mcp.core.units import format_eng, norm_meg, parse_eng


def test_parse_eng_suffixes():
    assert parse_eng("1") == 1.0
    assert parse_eng("100k") == 100_000.0
    assert parse_eng("20M") == 20_000_000.0
    assert parse_eng("20Meg") == 20_000_000.0
    assert parse_eng("1m") == 0.001
    assert parse_eng("1u") == 1e-6
    assert parse_eng("1n") == 1e-9
    assert parse_eng("1p") == 1e-12
    assert parse_eng("1G") == 1e9
    assert parse_eng("10m") == 0.01
    assert parse_eng("-2k") == -2_000.0
    assert parse_eng(50) == 50.0
    assert parse_eng("bogus") is None
    assert parse_eng("1x") is None


def test_format_eng():
    assert format_eng(0.0001) == "100u"
    assert format_eng(0.003) == "3m"
    assert format_eng(1e-9) == "1n"
    assert format_eng(1e-12) == "1p"
    assert format_eng(5.0) == "5000m"


def test_norm_meg():
    assert norm_meg("20M") == "20Meg"
    assert norm_meg("20m") == "20Meg"
    assert norm_meg("100k") == "100k"
    assert norm_meg("20Meg") == "20Meg"
    assert norm_meg(1) == "1"
    assert norm_meg("-3M") == "-3Meg"
