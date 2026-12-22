"""DFTB+ dftbp/common/memman.f90 — assigning c_null_ptr to a type(c_ptr) component fails.

Provenance:
  - Trigger stem: ``test/src/dftbp/api/testers/test_ehrenfest`` was isolated by
    ``[transpile-bisect]`` because all 76 error diagnostics in
    ``build_dftbplus/cpp_candidates/.f2c_work/generate.json`` had empty
    ``file``/``line`` attribution.
  - Across the 101 failed files in ``build_dftbplus/f2c_log/pipeline_failed.txt``,
    the full-file ``USE`` graph collapses to 3 independent root failures:
    ``src/dftbp/common/memman`` (blocks 97/101, incl. ``test_ehrenfest``),
    ``src/dftbp/dftb/nonscc`` (blocks 56/101), and
    ``src/dftbp/dftbplus/oldcompat`` (blocks 21/101).
  - ``build_dftbplus/origin_release/build/src/dftbp/common/memman.f90:174``
    (``this%memoryPointer_ = c_null_ptr`` inside ``TAlignedArray_finalize``)
    fails with:
    ``error[E_TYPE]: incompatible assignment types``
    ``error[E_CONFLICT]: incompatible assignment types``

Observed failure:
  ``src/alforce/hir/associations.py:243`` registers ``ISO_C_BINDING``'s
  ``c_null_ptr`` with type ``int_default`` instead of ``TYPE(C_PTR)``.
  When assigning ``c_null_ptr`` to a derived-type ``type(c_ptr)`` component,
  the LHS carries ``guarded_type`` in ``_solve_stmts.py:432`` and the guarded
  type check at ``_solve_stmts.py:479-495`` rejects assigning
  ``IntrinsicTypeExpr(INTEGER)`` to ``DerivedTypeExpr(c_ptr)``.
  (By contrast, assigning ``c_null_ptr`` to a plain local ``type(c_ptr)``
  currently bypasses line 432 and emits ``p = nullptr;``.)
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_SOURCE = """\
module gap_c_null_ptr_comp_mod
  use, intrinsic :: iso_c_binding, only : c_ptr, c_null_ptr
  implicit none
  type :: TArr
    type(c_ptr) :: p = c_null_ptr
  end type TArr
contains
  subroutine reset(a)
    type(TArr), intent(inout) :: a
    a%p = c_null_ptr
  end subroutine reset
end module gap_c_null_ptr_comp_mod
"""


def test_c_null_ptr_component_assignment(tmp_path: Path) -> None:
    src = tmp_path / "gap_c_null_ptr_component_assign.f90"
    src.write_text(_SOURCE, encoding="utf-8")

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
