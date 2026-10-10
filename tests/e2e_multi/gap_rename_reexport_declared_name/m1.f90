! gap_rename_reexport_declared_name — A1 (FINDINGS.md)
!
! The DECLARING spelling of a variable must survive a cross-file re-export
! chain.  m1 declares `v`; m2 reaches it through a renamed USE (`w => v`);
! main uses m2 and references `w`.  The C++ reference to the storage must
! name it by the spelling the DECLARING module uses (`v`), because that is
! the symbol the converted m1 defines (F2C_ABI_MODULE(gap_reexp_m1, v)).
!
! Current alforce: the cross-file branch of ModuleUsePass builds
! ext_var_entries WITHOUT a "declared" key (src/passes/module_use_pass.py,
! the two dicts that omit it), while the same-TU branch writes it.  The
! consumer (_record_external_module_imports) reads
!   name = entry.get("declared") or orig
! so the missing key falls back to the ACCESSIBLE name and emits
! F2C_ABI_MODULE(owner, <accessible name>) — a symbol no TU defines.
!
! Fortran: PASS (gfortran -std=f2018 -pedantic-errors, prints w=42 then w=7)
! alforce: expected FAIL (undefined symbol at C++ link)
!
! NOTE: the existing gap_module_use_rename_* cases are all SINGLE-FILE and
! take the same-TU branch, so none of them can reach this defect.
module gap_reexp_m1
  implicit none
  integer :: v = 42
end module gap_reexp_m1
