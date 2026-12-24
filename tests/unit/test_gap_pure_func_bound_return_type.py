"""DFTB+ dftbp/dftb/nonscc.f90 — pure function call as array bound lacks return type.

Provenance:
  - Trigger stem: ``test/src/dftbp/api/testers/test_ehrenfest`` was isolated by
    ``[transpile-bisect]`` because all error diagnostics in
    ``build_dftbplus/cpp_candidates/.f2c_work/generate.json`` had empty
    ``file``/``line`` attribution.
  - Across the 56 failed files in ``build_dftbplus/f2c_log/pipeline_failed.txt``,
    the full-file ``USE`` graph collapses to a single root missing file:
    ``build_dftbplus/origin_release/build/src/dftbp/dftb/nonscc.f90``.
    ``test_ehrenfest`` reaches ``nonscc`` via
    ``test_ehrenfest -> dftbplus -> api -> perturb -> nonscc``.
  - ``nonscc.f90`` lines 403, 459, 520, 637 declare
    ``real(dp) :: interSK(getMIntegrals(skCont))`` (and ``linrespgrad.f90:4070``
    declares ``real(dp) :: interSKOver(getMIntegrals(skOverCont))``), where
    ``getMIntegrals`` is a generic interface wrapping the pure function
    ``SlakoCont_getMIntegrals(this) result(mInt)`` in ``slakocont.f90:131``.
    This fails with:
    ``error[E_UNSUP]: [R3] array dimension bound for 'intersk' is not a constant INTEGER expression in M5.d``.

Observed failure:
  In ``src/alforce/passes/_solve_decls.py:743``, automatic array dimension
  bounds call ``evaluator.infer_expr_type_under_guard(...)``.  In
  ``src/alforce/passes/_const_types.py:715-747``, ``FunctionCall`` is not
  yet in ``solved_expr`` and a generic interface or module procedure is not in
  ``self.decls_by_key``, so execution falls through to
  ``infer_call_type_cases`` (lines 1307-1312), which blindly falls back to
  inferring the type of ``actuals[0]`` instead of the callee's declared return
  type.
  - When ``actuals[0]`` is a derived type (``type(TSlakoCont)``),
    ``infer_expr_type_under_guard`` returns ``[]``, causing ``_solve_decls.py``
    to emit ``E_UNSUP`` even inside a ``PROCEDURE`` scope.
  - When ``actuals[0]`` is ``REAL`` while the function returns ``INTEGER``,
    ``infer_call_type_cases`` falsely returns ``REAL``, causing ``E_TYPE``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_GENERIC_DERIVED_SOURCE = """\
module gap_slakocont_mod
  implicit none
  type :: t_cont
    integer :: m_int
  end type t_cont
  interface get_m_int
    module procedure t_cont_get_m_int
  end interface get_m_int
contains
  pure function t_cont_get_m_int(this) result(m_int)
    type(t_cont), intent(in) :: this
    integer :: m_int
    m_int = this%m_int
  end function t_cont_get_m_int
end module gap_slakocont_mod

module gap_nonscc_mod
  use gap_slakocont_mod, only : get_m_int, t_cont
  implicit none
contains
  subroutine sub(sk_cont, total)
    type(t_cont), intent(in) :: sk_cont
    integer, intent(out) :: total
    real :: inter_sk(get_m_int(sk_cont))
    inter_sk = 1.0
    total = size(inter_sk)
  end subroutine sub
end module gap_nonscc_mod
"""

_REAL_ARG_SOURCE = """\
module gap_real_arg_bound_mod
  implicit none
contains
  pure function get_len(val) result(res)
    real, intent(in) :: val
    integer :: res
    res = int(val)
  end function get_len
  subroutine sub(val, total)
    real, intent(in) :: val
    integer, intent(out) :: total
    real :: buf(get_len(val))
    buf = 1.0
    total = size(buf)
  end subroutine sub
end module gap_real_arg_bound_mod
"""


def _run_pipeline(tmp_path: Path, filename: str, source: str) -> None:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")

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


def test_generic_pure_func_derived_arg_array_bound(tmp_path: Path) -> None:
    _run_pipeline(
        tmp_path,
        "gap_pure_func_bound_derived.f90",
        _GENERIC_DERIVED_SOURCE,
    )


def test_pure_func_real_arg_int_result_array_bound(tmp_path: Path) -> None:
    _run_pipeline(
        tmp_path,
        "gap_pure_func_bound_real.f90",
        _REAL_ARG_SOURCE,
    )
