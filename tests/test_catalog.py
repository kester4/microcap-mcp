from microcap_mcp.schematic import catalog
from microcap_mcp.core.config import MicroCapInstall


def _stub(tmp_path):
    lib = tmp_path / "LIBRARY"
    lib.mkdir()
    (lib / "diode.lib").write_text(
        ".MODEL 1N3879 D (BV=50 CJO=107.82p IS=4.642f M=313.66m\n"
        "+ RL=6.045MEG RS=12.029m TT=369.946n VJ=1.27)\n"
        ".MODEL 1N4148 D (IS=2.52E-14)\n",
        encoding="ascii",
    )
    (lib / "opamp.mod").write_text(
        ".MODEL LF155A OPA (LEVEL=3 GBW=2.5MEG IBIAS=30p\n"
        "+ SRN=7MEG SRP=7MEG TYPE=3 VNS=-12.4 VPS=12.4)\n",
        encoding="ascii",
    )
    (lib / "linear.lib").write_text(
        ".SUBCKT LF155A_LT 3 2 7 4 6\n* body\n.ENDS LF155A_LT\n",
        encoding="ascii",
    )
    (lib / "utility.lbr").write_bytes(b"\x00\x01binary 60HZ model data\x02\x03")
    return MicroCapInstall(library_dir=lib)


def test_search_model_joins_continuation_lines(tmp_path):
    results = catalog.search_models(_stub(tmp_path), "1N3879")
    assert len(results) == 1
    assert results[0]["kind"] == "MODEL"
    assert "RL=6.045MEG" in results[0]["model"]
    assert "\n" not in results[0]["model"]


def test_search_model_in_mod_file(tmp_path):
    results = catalog.search_models(_stub(tmp_path), "LF155A")
    assert len(results) == 1
    assert results[0]["kind"] == "MODEL"
    assert "SRN=7MEG" in results[0]["model"]


def test_search_subckt(tmp_path):
    results = catalog.search_models(_stub(tmp_path), "LF155A_LT")
    assert len(results) == 1
    assert results[0]["kind"] == "SUBCKT"


def test_search_binary_library(tmp_path):
    results = catalog.search_models(_stub(tmp_path), "60HZ")
    assert len(results) == 1
    assert results[0]["binary"] is True
    assert results[0]["model"] is None


def test_search_missing(tmp_path):
    assert catalog.search_models(_stub(tmp_path), "NO_SUCH_MODEL") == []
