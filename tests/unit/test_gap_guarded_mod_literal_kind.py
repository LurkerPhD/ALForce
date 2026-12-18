"""Regression test for named literal kind from an unresolved guarded module.

In tblite (``src/tblite/io/hdf5.F90``), ``use hdf5, only: hid_t, ...`` is
guarded by ``#if TBLITE_HAS_HDF5`` (defaulting to 0 via ``#ifndef``/``#define``).
``association_closure`` treats the missing guarded module as an invalid
subdomain (``W_UNSUP``), but ``_solve_expr`` still resolves ``-1_hid_t`` inside
the same ``#if TBLITE_HAS_HDF5`` arm and emits ``E_UNBOUND`` ("named literal
kind 'hid_t' is unbound or non-constant").

That refuses the module in ``SemanticSealPass``, and the cross-file exclusion
closure drops all downstream units including ``app/driver.f90``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_guarded_unresolved_module_named_literal_kind(tmp_path: Path) -> None:
    source = """\
#ifndef HAS_EXT
#define HAS_EXT 0
#endif
module gap_mod
#if HAS_EXT
  use nonexistent_ext_mod, only : ext_kind
#endif
  implicit none
  private
  public :: sub
contains
  subroutine sub(x)
    integer, intent(out) :: x
#if HAS_EXT
    integer(ext_kind) :: k
    k = -1_ext_kind
    x = int(k)
#else
    x = 42
#endif
  end subroutine sub
end module gap_mod
program main
  use gap_mod, only : sub
  implicit none
  integer :: x
  call sub(x)
  print *, x
end program main
"""
    src_file = tmp_path / "guarded_mod_lit_kind.F90"
    src_file.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src_file)

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    unbound_errs = [
        d.message for d in res.diagnostics.errors()
        if d.code == "E_UNBOUND" and "ext_kind" in d.message
    ]
    assert not unbound_errs, f"unexpected E_UNBOUND for guarded unresolved module kind: {unbound_errs}"
    assert res.ok, res.diagnostics.errors()
    assert str(src_file) in getattr(ctx, "_emitted", {}), "expected emitted C++ translation unit"
