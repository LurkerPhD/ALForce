"""DFTB+ dftbp/io/tokenreader.f90 — mixed-case named BLOCK exit mismatches label.

Provenance:
  - build_dftbplus/origin_release/build/src/dftbp/io/tokenreader.f90:294-318
    (``processComplexToken: block`` with ``exit processComplexToken`` and
    ``end block processComplexToken`` inside ``getNextToken_complex``)
  - build_dftbplus/pipeline.log:
    ``[transpile] error[V001]: goto f2c_exit_processComplexToken has no matching label``

Observed failure:
  In ``src/alforce/lowering/bound_stmt.py:2018``, ``BlockConstruct`` lowers
  its construct name with ``.strip().lower()`` and emits
  ``CppLabel(name=f"f2c_exit_{blk_name}")`` (line 2045).
  In ``src/alforce/lowering/bound_stmt.py:1921,1932``, ``ASTNode`` for
  ``EXIT`` keeps ``loop_name = source_scalar_str(syntax, "loop_name").strip()``
  without lowercasing and emits ``CppGoto(name=f"f2c_exit_{loop_name}")``.
  For any mixed- or upper-case named ``BLOCK``, ``validate_translation_unit``
  (``src/alforce/cpp_ir/validation.py:442``) therefore rejects the mismatch
  with ``V001: goto f2c_exit_<Name> has no matching label``.
  (``tokenreader.f90`` uses the exact same mixed case ``processComplexToken``
  on the ``block`` header, every ``exit`` statement, and ``end block``.)
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_MIXED_CASE_BLOCK_EXIT_SOURCE = """\
program gap_block_exit_name_case
  implicit none
  integer :: x
  x = 0
  myBlock: block
    x = 1
    exit myBlock
    x = 2
  end block myBlock
  if (x /= 1) error stop 1
  print *, "OK", x
end program gap_block_exit_name_case
"""


def test_mixed_case_named_block_exit_matches_label(tmp_path: Path) -> None:
    src = tmp_path / "gap_block_exit_name_case.f90"
    src.write_text(_MIXED_CASE_BLOCK_EXIT_SOURCE, encoding="utf-8")

    parsed = parse_file_entry(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False
    )
    errors = [(d.code, d.message) for d in result.diagnostics.errors()]
    assert result.ok, errors
