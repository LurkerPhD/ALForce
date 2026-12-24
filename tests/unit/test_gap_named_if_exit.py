"""DFTB+ dftbp/dftbplus/parser.f90 — EXIT from a named IF construct has no label.

Provenance:
  - build_dftbplus/origin_release/build/src/dftbp/dftbplus/parser.f90:5590-5602
    (``hamNeedsT: if (...) then`` with ``exit hamNeedsT`` and
    ``end if hamNeedsT`` inside ``readLaterHamiltonian``)
  - Failure reported for stem ``parser``:
    ``[transpile] error[V001]: goto f2c_exit_hamneedst has no matching label``

Observed failure:
  ``statement_kernel.py:1898-1900`` parses a named ``IF`` construct into
  ``IfConstructFrame(..., construct_name=frame.leaf_name)`` and consumes the
  matching name on ``END IF`` (line 3092). However, in
  ``IfConstructPhase.RETURN`` (lines 3079-3089, 3102-3112),
  ``construct_name`` is dropped when building ``SourceSyntaxClass.IFBLOCK``.
  Neither ``IfBlock`` (``src/alforce/ast_nodes.py:756``) nor
  ``SourceSyntaxClass.IFBLOCK`` (``src/alforce/hir/source_model.py:335``)
  carries a ``construct_name`` field, and ``_lower_if_block``
  (``src/alforce/lowering/_stmt_constructs.py:358-402``) never emits an
  ``f2c_exit_<cname>`` label.

  When ``EXIT <name>`` is lowered in ``src/alforce/lowering/bound_stmt.py:1921,1932``,
  it emits ``CppGoto(name=f"f2c_exit_{loop_name}")`` (with ``loop_name``
  lowercased). ``validate_translation_unit``
  (``src/alforce/cpp_ir/validation.py:442``) therefore rejects the dangling
  goto with ``V001: goto f2c_exit_<name> has no matching label``.

  Using an all-lowercase construct name (``outer_if``) confirms this failure
  is independent of the mixed-case ``EXIT`` bug fixed in
  ``test_gap_block_exit_name_case.py``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_NAMED_IF_EXIT_SOURCE = """\
program gap_named_if_exit
  implicit none
  logical :: do_work, skip_rest
  integer :: x
  do_work = .true.
  skip_rest = .true.
  x = 0
  outer_if: if (do_work) then
    if (skip_rest) then
      exit outer_if
    end if
    x = 1
  end if outer_if
  if (x /= 0) error stop 1
  print *, "OK", x
end program gap_named_if_exit
"""


def test_named_if_exit_has_matching_label(tmp_path: Path) -> None:
    src = tmp_path / "gap_named_if_exit.f90"
    src.write_text(_NAMED_IF_EXIT_SOURCE, encoding="utf-8")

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
