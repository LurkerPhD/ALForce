! gap_guarded_kind_arm_unsupported_value.F90
!
! Origin: benchmark/023-prima/prima/fortran/common/consts.F90, the module
!         every stem of the 023-prima corpus USEs.  Its kind parameter RP is
!         selected by a preprocessor chain whose controlling macros come from
!         ppf.h in the `#if !defined M / #define M 0 / #endif` idiom, so their
!         truth is proof-unknown to the converter:
!
!     ppf.h:  #if !defined PRIMA_HP_AVAILABLE
!             #define PRIMA_HP_AVAILABLE 0
!             #endif
!             #if !defined PRIMA_REAL_PRECISION
!             #define PRIMA_REAL_PRECISION 64
!             #endif
!     consts: integer, parameter :: RP_DFT = kind(0.0)
!             #if PRIMA_REAL_PRECISION == 0
!             integer, parameter :: RP = RP_DFT
!             #elif (PRIMA_REAL_PRECISION == 16 && PRIMA_HP_AVAILABLE == 1)
!             integer, parameter :: RP = HP      ! HP is REAL16 == -2 here
!             #elif PRIMA_REAL_PRECISION == 32
!             integer, parameter :: RP = SP
!             #elif PRIMA_REAL_PRECISION == 64
!             integer, parameter :: RP = DP
!             #else
!             integer, parameter :: RP = DP
!             #endif
!
! Converting consts.F90 alone at HEAD fails:
!
!     error[E_BOUND]: entity ... has uncovered type domain
!     error[E_LOWER]: bound-lowering requires validated BoundProgram
!
! so consts_mod emits no .cpp, every unit that USEs it cascades to
! [R3] unresolved module 'consts_mod', and all 71 corpus stems end with
! "no output from pipeline".  The stem the loop stopped on,
! c/bobyqa_c.f90, is such a cascade; this case pins the consts shape.
!
! Mechanism (measured on the current tree, same module + program):
!   The guard proof keeps the `#elif GAP_HP == 1` arm of a THREE-arm chain
!   POSSIBLE (its macro is proof-unknown, not known-false), so that arm's
!   kind value is a live case of RP's type.  When the arm assigns a kind
!   value this target does not support -- -2, the value gfortran gives
!   ISO_FORTRAN_ENV's REAL16 (see src/alforce/intrinsics.py
!   INTRINSIC_MODULE_CONSTANT_VALUES) -- the declaration `real(RP)` has a
!   type domain that includes an unsupported kind, and bound validation
!   rejects the whole unit.
!
! Discriminants (all measured on the current tree):
!     3 arms, unknown-valued macro, arm value -2        -> FAIL (this case)
!     3 arms, unknown-valued macro, arm value DP        -> PASS
!     2 arms (`#if M == 1 / #else`), same macro         -> PASS
!     3 arms, macro defined by a plain `#define M 0`    -> PASS
!   i.e. the axis is a third-or-later `#elif` arm, keyed on a macro whose
!   value is proof-unknown, that assigns a kind value the target lacks.
!
! Fortran: PASS -- GAP_HP defaults to 0, so the -2 arm is inactive; gfortran
!          and ifort print "ok RP=8" and exit 0 under i4/i8.
! alforce: FAIL -- E_BOUND uncovered type domain; no .cpp produced.

#if !defined GAP_HP
#define GAP_HP 0
#endif

module gap_kind_arm_mod
  use, intrinsic :: iso_fortran_env, only : DP => REAL64
  implicit none
  integer, parameter :: RP_DFT = kind(0.0d0)
  ! A kind value this target does not support.  -2 is the value gfortran
  ! assigns ISO_FORTRAN_ENV's REAL16, which the converter itself models
  ! as a plain INTEGER constant (src/alforce/intrinsics.py), so the arm is
  ! a live-but-unsupported kind case rather than a name-resolution error.
  integer, parameter :: UNSUPPORTED_KIND = -2
#if GAP_HP == 0
  integer, parameter :: RP = RP_DFT
#elif GAP_HP == 1
  integer, parameter :: RP = UNSUPPORTED_KIND
#else
  integer, parameter :: RP = RP_DFT
#endif
  real(RP), parameter :: ZERO = 0.0_RP
  real(RP), parameter :: HALF = 0.5_RP
end module gap_kind_arm_mod

program gap_guarded_kind_arm_unsupported_value
  use gap_kind_arm_mod, only : RP, ZERO, HALF
  implicit none
  if (HALF <= ZERO) stop 1
  print '(A,I0,A,F4.1)', 'ok RP=', RP, ' half=', HALF
end program gap_guarded_kind_arm_unsupported_value
