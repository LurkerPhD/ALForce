"""DFTB+ dftbp/dftbplus/apicallback.f90 — keyword argument in MemberArrayRef lacks ReferenceID.

Provenance:
  - build_dftbplus/origin_release/build/src/dftbp/dftbplus/apicallback.f90:307
    (``status = this%set_s_callback(this%set_sAuxPtr, iKpoint, iSpin,
    blacsDescr=blacsDescr, dataBufReal=dataBuf)`` inside
    ``TAPICallback_invokeS_real``)
  - Note: ``build_dftbplus/pipeline.log`` crashed during ``bound-lowering`` on
    ``apicallback.f90`` line 307 and aborted the whole 337-file transpile step;
    ``build_dftbplus/f2c_log/pipeline_failed.txt`` therefore listed all 337
    files starting alphabetically with ``external/ddcosmo/ddcosmo_core.F90``.

Observed failure:
  ``lower_bound_expr`` raises
  ``ValueError: identifier node missing ReferenceID`` at
  ``src/alforce/lowering/bound_expr.py:390`` for the identifier inside
  ``MemberArrayRef.keyword_args``.  In
  ``src/alforce/passes/reference_inventory.py:690-708``, ``_visit_member_sub``
  walks ``MemberArrayRef`` ``indices`` and ``keyword_args`` handling only
  ``SourceChild``, ``SourceSequenceValue``, and ``SourceMappingValue``, while
  ``keyword_args`` holds ``SourceActual`` nodes wrapping ``ExpressionActual``.
  Consequently the actual-argument identifier receives no ``ReferenceID``.
  Both procedure-pointer components (matching ``apicallback.f90``) and
  type-bound function calls hit the same crash; the call-statement form
  (``call this%cb(x, b=y)``) does not.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_PPC_SOURCE = """\
module gap_ppc_kw_mod
   implicit none
   abstract interface
      integer function f_iface(a, b)
         integer, intent(in) :: a, b
      end function f_iface
   end interface
   type :: t
      procedure(f_iface), pointer, nopass :: cb => null()
   end type t
contains
   subroutine invoke_ppc(this, x, y, res)
      class(t), intent(in) :: this
      integer, intent(in) :: x, y
      integer, intent(out) :: res
      res = this%cb(x, b=y)
   end subroutine invoke_ppc
end module gap_ppc_kw_mod
"""

_TBP_SOURCE = """\
module gap_tbp_kw_mod
   implicit none
   type :: t
   contains
      procedure, nopass :: cb => f_impl
   end type t
contains
   integer function f_impl(a, b)
      integer, intent(in) :: a, b
      f_impl = a + b
   end function f_impl
   subroutine invoke_tbp(this, x, y, res)
      type(t), intent(in) :: this
      integer, intent(in) :: x, y
      integer, intent(out) :: res
      res = this%cb(x, b=y)
   end subroutine invoke_tbp
end module gap_tbp_kw_mod
"""


def _run_pipeline(tmp_path: Path, filename: str, source: str) -> None:
    src = tmp_path / filename
    src.write_text(source)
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


def test_member_array_ref_ppc_keyword_arg_has_reference(tmp_path: Path) -> None:
    _run_pipeline(tmp_path, "gap_ppc_kw.f90", _PPC_SOURCE)


def test_member_array_ref_tbp_keyword_arg_has_reference(tmp_path: Path) -> None:
    _run_pipeline(tmp_path, "gap_tbp_kw.f90", _TBP_SOURCE)
