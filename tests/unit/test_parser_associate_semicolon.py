"""Unit tests for semicolon termination after ASSOCIATE(...) header."""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_associate_header_terminated_by_semicolon(tmp_path: Path) -> None:
    """`associate(x => y); ...; end associate` parses and lowers cleanly."""
    src = tmp_path / "assoc_semi.f90"
    src.write_text(
        """\
program p
  implicit none
  integer :: a
  a = 10
  associate(x => a); x = x + 5; end associate
  associate(y => a); end associate
  print *, a
end program p
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "MAIN__" in cpp
