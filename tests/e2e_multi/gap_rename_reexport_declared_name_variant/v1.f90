! gap_rename_reexport_declared_name_variant — discriminating variant
!
! The base case (gap_rename_reexport_declared_name) reaches the declaring
! spelling through ONE renamed re-export hop (m2: ``use m1, only: w => v``).
! This variant makes the chain TWO renamed hops (m2: ``w => v``,
! m3: ``x => w``) so the reference site spells the storage a third way.
!
! It discriminates the root-cause fix (the export-set entry carries the
! DECLARING spelling from the module that declares it, propagated
! transitively by ``_build_converted_module_exports``) from any proxy fix
! that re-derives the spelling one hop at a time — e.g. scanning the
! immediately used module's own USE-rename pairs in the cross-file producer
! branch.  A one-hop fix yields ``F2C_ABI_MODULE(gap_reexp_var_m1, w)``,
! a symbol no translation unit defines; only the transitive declaring
! spelling ``(gap_reexp_var_m1, v)`` links.
!
! Fortran: PASS (gfortran -std=f2018 -pedantic-errors, prints x=42 then x=7)
! alforce (before the fix): FAIL — undefined symbol at C++ link.
module gap_reexp_var_m1
  implicit none
  integer :: v = 42
end module gap_reexp_var_m1
