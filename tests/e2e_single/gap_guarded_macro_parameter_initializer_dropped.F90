! gap_guarded_macro_parameter_initializer_dropped.F90
!
! Origin: benchmark/023-prima/prima/fortran/common/consts.F90 (with ppf.h)
!
!     #if !defined PRIMA_DEBUGGING
!     #define PRIMA_DEBUGGING 0
!     #endif
!     ...
!     logical, parameter :: DEBUGGING = (PRIMA_DEBUGGING == 1)
!
! The 023-prima conversion at HEAD reports, for consts.F90 itself:
!
!     error[E_UNSUP]: [R2] PARAMETER 'DEBUGGING' requires an initializer expression
!     error[E_UNSUP]: [R2] PARAMETER 'MHM' requires an initializer expression
!
! consts_mod then has no .cpp, every module that USEs it fails with
! [R3] unresolved module 'consts_mod', and every stem of the corpus —
! including c/lincoa_c.f90, the stem the loop stopped on — converts to
! "no output from pipeline".  The stem's own source is not the cause:
! converting c/lincoa_c.f90 alone gives the same missing-module cascade.
!
! Mechanism (measured, not inferred): a macro whose #define sits behind a
! preprocessor guard that is not constant-foldable has a *conditional*
! replacement value.  The parameter initializer references that macro, the
! declaration collector cannot obtain an initializer expression for it, and
! it reports
!     E_UNSUP [R2] PARAMETER '<name>' requires an initializer expression
! then drops the declaration; bound-validation / bound-lowering see no
! sealed program and no .cpp is produced.
!
! Discriminant (all measured on the current tree, one file each):
!     #define GAP_X 0                        -> converts, PASS
!     #if 1 == 1 / #define GAP_X 0 / #endif  -> converts, PASS
!     #ifndef GAP_X / #define GAP_X 0 / #endif        -> E_UNSUP [R2], FAIL
!     #if !defined GAP_X / #define GAP_X 0 / #endif   -> E_UNSUP [R2], FAIL
!     #ifdef __GFORTRAN__ / #define GAP_X 0 / #endif  -> E_UNSUP [R2], FAIL
!   i.e. the axis is the guard on the DEFINITION, not the macro's value and
!   not whether the initializer is a literal expression: `(0 == 1)` as a
!   plain literal converts fine.
!
! The same failure is present at 163958629 (the commit before the current
! tip), so this is a pre-existing defect, not a regression of the latest
! fixed-form sniff change.
!
! Fortran: PASS — gfortran and ifort both print "ok=F" and exit 0.
! alforce: FAIL — [R2] PARAMETER 'DEBUGGING' requires an initializer
!          expression; no .cpp produced.
#if !defined GAP_GMP_DEBUGGING
#define GAP_GMP_DEBUGGING 0
#endif

module gap_gmp_mod
  implicit none
  logical, parameter :: DEBUGGING = (GAP_GMP_DEBUGGING == 1)
end module gap_gmp_mod

program gap_guarded_macro_parameter_initializer_dropped
  use gap_gmp_mod, only : DEBUGGING
  implicit none
  if (DEBUGGING) stop 1
  print '(A,L1)', 'ok=', DEBUGGING
end program gap_guarded_macro_parameter_initializer_dropped
