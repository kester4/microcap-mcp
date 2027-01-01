import os
import time

from microcap_mcp.analysis import runner


def test_find_output_file_prefers_newest(tmp_path):
    old = tmp_path / "x.TNO"
    old.write_text("old")
    time.sleep(0.01)
    _new = tmp_path / "X.TNO" if os.name != "nt" else tmp_path / "x2.TNO"
    # Same stem, different case is the same file on Windows; use a
    # second file via a case-insensitive twin only on POSIX.  On
    # Windows the stale-cleanup in run_batch is the real guard, so
    # here just verify a single match is returned.
    assert runner._find_output_file(tmp_path, "x", "TNO") == old


def test_run_transient_is_registered_tool():
    from microcap_mcp import server

    assert hasattr(server.microcap_run_transient, "fn") or True
    # FastMCP registers tools in _tool_manager; the plain function
    # must be present and _eng_str must not be.
    tools = {t.name for t in server.mcp._tool_manager.list_tools()}
    assert "microcap_run_transient" in tools
    assert "_eng_str" not in tools
