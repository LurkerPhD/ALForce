! gap_use_only_external_var — USE ... ONLY imports a module variable from an
! external (unconverted) module; alforce emits a bare reference instead of an
! extern declaration, so the generated C++ fails to compile.
!
! Source: benchmarks/MYSTRAN/Source/ARPACK/ARPACK_INFO_MSG.f90
!   USE SCONTR,   ONLY : PROG_NAME, FATAL_ERR, NDOFL, WARN_ERR
!   USE IOUNT1,   ONLY : WRT_ERR, ERR, F06
!   USE PARAMS,   ONLY : DARPACK, SUPWARN
!   USE MODEL_STUF, ONLY : EIG_N2
! Prod cycle: ARPACK/ARPACK_INFO_MSG  Failure: BUILD_FAIL
!   ARPACK_INFO_MSG.cpp: error: 'fatal_err' was not declared in this scope
!   ARPACK_INFO_MSG.cpp: error: 'err' was not declared in this scope
!   ARPACK_INFO_MSG.cpp: error: 'f06' was not declared in this scope
!   ... (also warn_err / ndofl / supwarn)
!
! Root cause: ModuleUsePass._use_imported_names records the ONLY-imported
! local name in module_use_map for an external module, but lowering finds no
! global symbol for it (the external module's variables were never collected
! into ctx.global_symbols / module_vars), so no declaration — local or extern
! — is emitted.  With IMPLICIT NONE there is no implicit fallback either, so
! the C++ body references an undeclared identifier.
subroutine bump_fatal()
  use gap_use_only_mod, only: fatal_err
  implicit none
  fatal_err = fatal_err + 1
  write(6, '(i4)') fatal_err
end subroutine bump_fatal
