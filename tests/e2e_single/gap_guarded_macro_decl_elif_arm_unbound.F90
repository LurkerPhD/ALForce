! gap_guarded_macro_decl_elif_arm_unbound.F90
!
! Origin: benchmark/023-prima/prima/fortran/common/consts.F90 (with ppf.h).
!         The same shape occurs for IK and RP in that file:
!
!     ppf.h:      #if !defined PRIMA_INTEGER_KIND
!                 #define PRIMA_INTEGER_KIND 0
!                 #endif
!     consts.F90: #if PRIMA_INTEGER_KIND  == 0
!                 integer, parameter :: IK = IK_DFT
!                 #elif PRIMA_INTEGER_KIND == 16
!                 integer, parameter :: IK = INT16
!                 #elif PRIMA_INTEGER_KIND == 32
!                 integer, parameter :: IK = INT32
!                 #elif PRIMA_INTEGER_KIND == 64
!                 integer, parameter :: IK = INT64
!                 #else
!                 integer, parameter :: IK = IK_DFT
!                 #endif
!
! Converted alone at HEAD (2026-12-11), consts.F90 still reports:
!
!     error[E_UNBOUND]: [proof_unknown] unbound reference 'ik'/'rp'/'hp'/'qp':
!                       guard not covered by visible declaration
!     error[E_UNBOUND]: kind selector for '<param>' is not covered/constant
!                       across guard
!     error[E_CONFLICT]: conflicting PARAMETER values for 'ik' across
!                        overlapping guards
!     error[E_UNSUP]: [R2] PARAMETER '<param>' initializer is not constant
!                     across its guard
!
! so consts_mod produces no .cpp, every module that USEs it fails with
! [R3] unresolved module 'consts_mod', and all 71 corpus stems end with
! "no output from pipeline".
!
! Mechanism (measured, one file each on the current tree):
!   A PARAMETER whose declaration sits in a preprocessor choice of THREE or
!   more arms (`#if` / one or more `#elif` / `#else`) whose controlling macro
!   has no provable value — undefined, or defined only inside an unfoldable
!   `#if !defined M` guard, as ppf.h does — cannot be bound.  Each arm's guard
!   is symbolic, the arms disagree under proof-unknown, and collection
!   validation reports every reference to the parameter unbound.  No arm is
!   provably covered by the declaration's own guard.
!
! Discriminant (all measured on the current tree, same module + program):
!     #if M == 0 / #else  (TWO arms), M defined behind #if !defined M  -> PASS
!     #if M == 0 / #elif M == 32 / #else  (THREE arms), same preamble    -> FAIL
!     #if M == 0 / #elif M == 32, M defined plainly (#define M 0)       -> PASS
!   i.e. the axis is an `#elif` arm under a macro whose value is not a
!   constant the solver can prove — not the value itself and not the number
!   of source literals.  The two-arm variant of this exact shape is
!   gap_guarded_macro_decl_arm_unbound, which goes green at d27a1a609; this
!   case pins the remaining `#elif` arm, which that fix does not cover.
!
! Not a regression of the latest commits: at 5b6daf63a^ the same file fails
! identically, so this pins a pre-existing defect.
!
! Fortran: PASS — with the macro undefined, `#if M == 0` is true; gfortran
!          and ifort print "ok K=8" and exit 0 under i4/i8.
! alforce: FAIL — E_UNBOUND unbound reference 'k'; no .cpp produced.

#if !defined GAP_ELIF_KIND
#define GAP_ELIF_KIND 0
#endif

module gap_gmd_elif_mod
  implicit none
  integer, parameter :: K_DFT = 8
#if GAP_ELIF_KIND == 0
  integer, parameter :: K = K_DFT
#elif GAP_ELIF_KIND == 32
  integer, parameter :: K = 16
#else
  integer, parameter :: K = K_DFT
#endif
end module gap_gmd_elif_mod

program gap_guarded_macro_decl_elif_arm_unbound
  use gap_gmd_elif_mod, only : K
  implicit none
  integer(K) :: n
  n = 3
  if (n /= 3) stop 1
  print '(A,I0)', 'ok K=', K
end program gap_guarded_macro_decl_elif_arm_unbound
