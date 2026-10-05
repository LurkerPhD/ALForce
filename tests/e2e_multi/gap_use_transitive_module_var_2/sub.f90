! gap_use_transitive_module_var_2 — bare `use a_mod` (NO `only:` list) of a
! variable that is NOT declared in the used module itself, but is re-exported
! transitively from a module that a_mod USEs (`x` is declared in b_mod,
! re-exported via a_mod).
!
! Sibling test gap_use_transitive_module_var covers the `use a_mod, only: x`
! form and is now PASS.  This case uses the bare `use a_mod` form — the
! no-ONLY USE path — which still fails: alforce resolves an imported
! variable's type by re-parsing the defining module's OWN declarations only
! (ModuleUsePass._collect_external_module_vars -> _scan_module_vars_in_file
! collects _ASTDeclaration entries).  a_mod has no `x` declaration — it only
! USEs b_mod — so a_mod's exported-variable set is empty and `x` cannot be
! resolved.  With IMPLICIT NONE there is no implicit-typing fallback either,
! so sub.cpp references `x` as a bare identifier with no extern declaration →
! BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK.f03
!   USE ARPACK_LANCZOS_EIG        ! no ONLY list
!   ... WRITE(SC1,...)            ! SC1 re-exported via ARPACK_LANCZOS_EIG
!                                 !   (which does `USE IOUNT1, ONLY: ERR, F06, SC1`)
! Prod cycle: EIG_LANCZOS_ARPACK  Failure: BUILD_FAIL
!   EIG_LANCZOS_ARPACK.cpp:176: error: 'sc1' was not declared in this scope
!
! Fortran reference prints 7 (transitive use-association works).
subroutine bump()
  use a_mod
  implicit none
  write(6, '(i4)') x
end subroutine bump
