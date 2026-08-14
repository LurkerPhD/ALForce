! gap_use_only_internal_module_var — USE ... ONLY of a mutable module variable
! from a module that is ALSO converted (present in the pipeline input), unlike
! the gap_use_only_external_var family where the defining module is absent
! from the converted set.
!
! Source: benchmarks/MYSTRAN/Source/ARPACK/ARPACK_INFO_MSG.f90
!   USE SCONTR,    ONLY : PROG_NAME, FATAL_ERR, NDOFL, WARN_ERR
!   USE IOUNT1,    ONLY : WRT_ERR, ERR, F06
!   USE PARAMS,    ONLY : DARPACK, SUPWARN
!   USE MODEL_STUF, ONLY : EIG_N2
!   (SCONTR / IOUNT1 / PARAMS / MODEL_STUF live in Source/Modules/ and ARE
!    passed to run_pipeline.py, so ModuleUsePass treats them as internal
!    "converted" modules, NOT external; their stems stay native Fortran.)
! Prod cycle: ARPACK/ARPACK_INFO_MSG  Failure: BUILD_FAIL
!   ARPACK_INFO_MSG.cpp: error: 'fatal_err' was not declared in this scope
!   ... (also err / f06 / warn_err / ndofl / supwarn)
!
! Root cause: ModuleUsePass only emits a mangled F2C_ABI_MODULE reference plus
! an extern declaration for USE-imported variables of modules NOT in the
! converted set (external).  When the defining module IS in the converted set
! (internal), the imported variable is referenced as a bare identifier with no
! extern declaration, so a mixed build (module compiled as native Fortran)
! fails to compile the referencing .cpp.
subroutine bump_fatal()
  use gap_use_only_internal_mod, only: fatal_err
  implicit none
  fatal_err = fatal_err + 1
  write(6, '(i4)') fatal_err
end subroutine bump_fatal
