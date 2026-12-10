! gap_intrinsic_module_real16_missing_entity.F90
!
! Origin: benchmark/023-prima/prima/fortran/common/consts.F90 (with ppf.h)
!
!     ppf.h:  #if !defined PRIMA_HP_AVAILABLE
!             #if (defined __NAG_COMPILER_BUILD && __NAG_COMPILER_BUILD > 7200)
!             #define PRIMA_HP_AVAILABLE 1
!             #else
!             #define PRIMA_HP_AVAILABLE 0
!             #endif
!             #endif
!     consts.F90:
!             #if PRIMA_HP_AVAILABLE == 1
!             use, intrinsic :: iso_fortran_env, only : HP => REAL16
!             #endif
!
! The 023-prima conversion at HEAD reports, for consts.F90:
!
!     error[E_UNSUP]: [R3] entity 'real16' not found in intrinsic module
!                     'iso_fortran_env'
!
! From that, consts_mod produces no .cpp, every consumer module fails with
! [R3] unresolved module 'consts_mod', and all 71 stems — including
! c/lincoa_c.f90, the stem the loop stopped on — end with "no output from
! pipeline".  Converting c/lincoa_c.f90 alone reproduces the cascade.
!
! Mechanism: PRIMA_HP_AVAILABLE is defined under a *symbolic* guard
! (__NAG_COMPILER_BUILD), so `#if PRIMA_HP_AVAILABLE == 1` cannot be folded
! to a single branch.  The preprocessor design keeps every branch, so the
! USE of REAL16 is kept alive and the entity is resolved — but the
! ISO_FORTRAN_ENV entity table in src/alforce/intrinsics.py lists
! REAL32/REAL64/REAL128 and no REAL16, and the whole unit fails with
!     E_UNSUP [R3] entity 'real16' not found in intrinsic module
!     'iso_fortran_env'.
!
! Discriminant (measured): the failure is on the entity, not on the guard —
! an unconditional `use, intrinsic :: iso_fortran_env, only : HP => REAL16`
! fails with the same R3.  The guard is kept in this case so that the
! FORTRAN reference is legal on every configuration: neither gfortran 15
! (ISO_FORTRAN_ENV REAL16 has a negative value here) nor ifort 2021.4
! provides REAL16, so the branch must stay inactive for the reference to
! pass.
!
! Fortran: PASS — both compilers take the #else (GAP_HP_AVAILABLE = 0),
!          print "ok=3" and exit 0.
! alforce: FAIL — [R3] entity 'real16' not found in intrinsic module
!          'iso_fortran_env'; no .cpp produced.
#if !defined GAP_HP_AVAILABLE
#if defined __NAG_COMPILER_BUILD
#define GAP_HP_AVAILABLE 1
#else
#define GAP_HP_AVAILABLE 0
#endif
#endif

module gap_r16_missing_mod
#if GAP_HP_AVAILABLE == 1
  use, intrinsic :: iso_fortran_env, only : HP => REAL16
#endif
  implicit none
  integer, parameter :: N = 3
end module gap_r16_missing_mod

program gap_intrinsic_module_real16_missing_entity
  use gap_r16_missing_mod, only : N
  implicit none
  if (N /= 3) stop 1
  print '(A,I0)', 'ok=', N
end program gap_intrinsic_module_real16_missing_entity
