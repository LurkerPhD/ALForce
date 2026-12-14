! gap_guarded_import_param_initializer_unbound.F90
!
! Origin: benchmark/023-prima/prima/fortran/common/consts.F90 (with ppf.h).
!         consts.F90 imports and then uses a kind parameter guarded by a
!         preprocessor condition:
!
!     ppf.h:      #if !defined PRIMA_HP_AVAILABLE
!                 #define PRIMA_HP_AVAILABLE 0
!                 #endif
!     consts.F90: use, intrinsic :: iso_fortran_env, only : SP => REAL32, DP => REAL64
!                 #if PRIMA_HP_AVAILABLE == 1
!                 use, intrinsic :: iso_fortran_env, only : HP => REAL16
!                 #endif
!                 ...
!                 #elif (PRIMA_REAL_PRECISION == 16 && PRIMA_HP_AVAILABLE == 1)
!                 integer, parameter :: RP = RP_DFT
!                 ...
!
! Converted alone at HEAD (2026-12-11), consts.F90 reports:
!
!     error[E_UNBOUND]: [proof_unknown] unbound reference 'hp':
!                       guard not covered by visible declaration
!     error[E_UNBOUND]: kind selector for '<param>' is not covered/constant
!                       across guard
!     error[E_UNSUP]: [R2] PARAMETER '<param>' initializer is not constant
!                     across its guard
!
! so consts_mod produces no .cpp, every module that USEs it fails with
! [R3] unresolved module 'consts_mod', and all 71 corpus stems (including
! c/cobyla_c.f90, the stem the loop stopped on) end with "no output from
! pipeline".  The stem's own source is not the cause: converting it alone
! gives the same missing-module cascade.
!
! Mechanism (measured, one file each on the current tree):
!   A USE-associated name imported inside one preprocessor group
!   (`#if M == 1 ... use ... #endif`) is referenced from a declaration in a
!   SEPARATE preprocessor group with the same controlling condition.  The
!   macro M is defined only inside the unfoldable idiom
!   `#if !defined M / #define M 0 / #endif`, so its truth is proof-unknown;
!   the reference's arm and the import's arm are not proven to coincide, and
!   collection validation reports the imported name unbound.
!
! Discriminant (all measured on the current tree, one file each):
!     import and use of the guarded name in ONE preprocessor group  -> PASS
!     import in one group, use in a SECOND group, same condition    -> FAIL
!     provider import and its reference both provably available
!       (M defined by a plain #define, use under the same M == 1)   -> PASS
!   i.e. the axis is a guarded USE provider referenced from a sibling
!   preprocessor group whose controlling macro has no provable value.
!
! Not a regression of the recent commits: at 5b6daf63a^ the same file fails
! identically, and the same failures reproduce on master, so this pins a
! pre-existing defect that the earlier guarded-macro fixes do not cover.
!
! Fortran: PASS — nothing defines the macro, so both compilers take the
!          #else arm; the program prints "ok RP=8" and exits 0 with empty
!          stderr under gfortran/ifort x i4/i8.
! alforce: FAIL — E_UNBOUND unbound reference 'hp'; no .cpp produced.

#if !defined GAP_HP_AVAILABLE
#define GAP_HP_AVAILABLE 0
#endif

module gap_gipiu_mod
  use, intrinsic :: iso_fortran_env, only : DP => REAL64
#if GAP_HP_AVAILABLE == 1
  use, intrinsic :: iso_fortran_env, only : HP => REAL16
#endif
  implicit none
  private
  public :: RP
#if GAP_HP_AVAILABLE == 1
  integer, parameter :: RP = HP
#else
  integer, parameter :: RP = DP
#endif
end module gap_gipiu_mod

program gap_guarded_import_param_initializer_unbound
  use gap_gipiu_mod, only : RP
  implicit none
  real(RP) :: x
  if (RP /= kind(0.0D0)) stop 1
  x = 1.0_RP
  if (x /= 1.0_RP) stop 2
  print '(A,I0)', 'ok RP=', RP
end program gap_guarded_import_param_initializer_unbound
