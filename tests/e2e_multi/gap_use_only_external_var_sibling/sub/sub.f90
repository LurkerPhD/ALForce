! gap_use_only_external_var_sibling — USE ... ONLY imports a module variable
! from an external (unconverted) module that lives in a SIBLING directory of
! the converted unit's own directory.
!
! Source: benchmarks/MYSTRAN/Source/ARPACK/ARPACK_INFO_MSG.f90
!   USE SCONTR,    ONLY : PROG_NAME, FATAL_ERR, NDOFL, WARN_ERR
!   USE IOUNT1,    ONLY : WRT_ERR, ERR, F06
!   USE PARAMS,    ONLY : DARPACK, SUPWARN
!   USE MODEL_STUF, ONLY : EIG_N2
!   (SCONTR / IOUNT1 / PARAMS / MODEL_STUF live in Source/Modules/,
!    ARPACK_INFO_MSG.f90 lives in Source/ARPACK/ — SIBLING directories)
! Prod cycle: ARPACK/ARPACK_INFO_MSG  Failure: BUILD_FAIL
!   ARPACK_INFO_MSG.cpp: error: 'fatal_err' was not declared in this scope
!   ... (also err / f06 / warn_err / ndofl / supwarn)
!
! Root cause: ModuleUsePass._collect_external_module_vars resolves types for
! USE-imported variables of an external (native-Fortran) module by walking
! DOWN from each converted unit's own directory (os.walk(os.path.dirname(
! hu.source_file))).  When the defining module lives in a SIBLING directory
! (not a subdirectory of the converted unit), its variables are never found,
! so lowering emits a bare reference with no extern declaration → undeclared
! identifier → BUILD_FAIL.  The same-directory variant is covered by
! gap_use_only_external_var; the subdirectory variant by
! gap_use_only_external_var_crossdir; this is the sibling-directory variant.
subroutine bump_fatal()
  use sibling_mod, only: fatal_err
  implicit none
  fatal_err = fatal_err + 1
  write(6, '(i4)') fatal_err
end subroutine bump_fatal
